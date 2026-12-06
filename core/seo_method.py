"""How Uri works - the understanding layers behind the SEO audit (docs/SEO-METHOD.md IS the method;
when this file and that document disagree, the document wins and this file is fixed).

Stages, in order: the ASSET (hosts, page inventory, cannibalisation, what we can change on the site) ->
the BUSINESS (a short picture + ranked audience HYPOTHESES, each with its evidence) -> the DEMAND (seeds per
audience, Keyword Planner, variants merged, topics with an intent, the unmeasured dropped and listed) ->
the ARENA (what Google shows for a topic's leading phrase, who is comparable, how hard, what page can win) ->
the STRATEGY (one topic, one page; defend / quick wins / new territory; a 90-day plan marked by who can do it).

RULES THAT STAND. Every figure is `{state, value, source, at, at_israel}` and has a value only when measured.
Nothing here is written for one client: trades, audiences and phrases come from the client's own data.
Nothing here publishes or changes a site. Nothing here calls the paid search-data connector: the arena reads
the STORED audit; the demand is Google Keyword Planner through the client's own account.
The proposed numeric goals and their buffer are INTERNAL (`internal`): no client view may read them.

Store: app_settings `seo_research:<client_id>` (deletion clears it, the deletion guard covers it).
A research is `ready` only after the reviewer (core/seo_review) signed it.
"""
import json
import re
import statistics
import time
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse

SERVICE_NAME = "seo_method"
PREFIX = "seo_research:"
MEASURED, NOT_MEASURED = "measured", "not_measured"
HYPOTHESIS, CONFIRMED = "hypothesis", "confirmed"
STATED = "stated_by_owner"        # an audience the OWNER stated in the client file: it sets the rank, it is no hypothesis
MAX_AUDIENCES = 6
SEEDS_PER_AUDIENCE = 10
IDEAS_SEEDS = 5                   # Keyword Planner's ideas call is handed this many seeds at a time (google_ads_agent.KEYWORD_IDEAS_SEEDS)
VOLUME_BATCH = 100                # exact phrases in one volumes call
MIN_VOLUME = 10                   # a candidate is DROPPED only when its volume was MEASURED and is below this
MAX_CARRIED = 60                  # not-measured candidates of the last run that are asked again in the next
RUN_STALE_MINUTES = 15            # a run that has not finished in this long no longer blocks a new one
WORK_CALL_TIMEOUT_S = 330
HELD_SAFE = ("domain", "built_at", "site_crawl", "phrases", "technical")   # what a HELD audit may still give: no position read
MAX_TOPICS = 25
ORDERS_DAYS = 365
INTENTS = ("buy", "compare", "learn", "brand")
INTERNAL_BUFFER = 0.15            # the internal buffer on a proposed goal - never shown to a client
DEFEND_TO, QUICK_TO = 3, 20       # ranking 1-3 = defend, 4-20 = quick wins, the rest = new territory

# Hosts that are a platform's or a staging address of a site, never a business of their own
STAGING_SUFFIXES = ("instawp.xyz", "instawp.site", "instawp.co", "wpengine.com", "wpenginepowered.com", "myshopify.com",
                    "wixsite.com", "wordpress.com", "pantheonsite.io", "kinsta.cloud", "netlify.app", "vercel.app",
                    "webflow.io", "cloudwaysapps.com", "sg-host.com", "elementor.cloud", "mymvn.app")
# Kinds of result by the domain that holds it (the rest are ordinary sites)
MARKETPLACES = ("amazon.com", "ebay.com", "aliexpress.com", "etsy.com", "temu.com", "shein.com", "zap.co.il", "ksp.co.il",
                "walmart.com", "alibaba.com")
VIDEO, SOCIAL, REFERENCE = ("youtube.com", "tiktok.com", "vimeo.com"), ("facebook.com", "instagram.com", "linkedin.com",
                                                                        "twitter.com", "x.com", "pinterest.com"), ("wikipedia.org",)

# ─── What the system can change on a site TODAY, by platform ────────────────
# Written from the code (agents/website_agent, core/wordpress_service), not from a run on a client's site.
# can: True | False | "partial". Every row needs the site CONNECTED with an application password first.
CAPABILITIES = {
    "wordpress": {
        "titles": {"can": "partial", "how": "website_agent.update_content (field title)",
                   "note": "the page's own title (its H1 in most themes). A separate search title set in an SEO plugin is not written."},
        "meta_descriptions": {"can": "partial", "how": "website_agent.update_content (field excerpt)",
                              "note": "the excerpt only - the description an SEO plugin stores in its own field is not written."},
        "headings": {"can": "partial", "how": "inside the page content (update_content, field content)",
                     "note": "only where the page body is ordinary content; a page built in a page builder keeps its layout elsewhere."},
        "page_content": {"can": True, "how": "website_agent.update_content (field content)", "note": "posts and pages; same page-builder limit."},
        "new_pages": {"can": True, "how": "website_agent.publish_content / seo_agent.write_article", "note": "created as a draft for approval."},
        "internal_links": {"can": "partial", "how": "inside content we write or edit (agents/seo_article)",
                           "note": "not menus, footers or widgets as a site-wide change."},
        "image_attributes": {"can": "partial", "how": "website_agent.update_alt_text", "note": "alt text only; not file names or titles."},
        "schema_markup": {"can": False, "how": "", "note": "no function writes structured data."},
        "redirects": {"can": False, "how": "", "note": "no function creates a redirect; a changed address would break its old one."},
        "canonical_tags": {"can": False, "how": "", "note": "no function writes a canonical tag."},
        "sitemap": {"can": False, "how": "", "note": "read only; the site generates its own."},
    },
}
CHANGES = tuple(CAPABILITIES["wordpress"])
# Which change each kind of plan action needs
ACTION_NEEDS = {"redirect_host": "redirects", "strengthen_page": "page_content", "new_page": "new_pages", "retitle": "titles", "describe": "meta_descriptions",
                "link_internally": "internal_links", "fix_cannibalisation": "redirects", "add_schema": "schema_markup",
                "image_alt": "image_attributes"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _israel(at: str) -> str:
    from core import seo_audit
    return seo_audit.israel_time(at)


def fig(state: str, value=None, source: str = "", at: str = "", **extra) -> dict:
    at = at or _now()
    out = {"state": state, "value": value if state == MEASURED else None, "source": source, "at": at, "at_israel": _israel(at)}
    out.update({k: v for k, v in extra.items() if v not in (None, "")})
    return out


def host_of(value: str) -> str:
    text = re.sub(r"^[a-z]+://", "", str(value or "").strip().lower()).split("/")[0].split(":")[0]
    return text[4:] if text.startswith("www.") else text


def _under(host: str, parent: str) -> bool:
    return bool(host and parent) and (host == parent or host.endswith("." + parent))


def registrable(host: str) -> str:
    """The site a host belongs to, for merging subdomains: the last two labels, three under a two-part suffix (co.il)."""
    parts = host_of(host).split(".")
    if len(parts) <= 2:
        return ".".join(parts)
    return ".".join(parts[-3:] if parts[-2] in ("co", "org", "net", "ac", "gov", "com", "muni") and len(parts[-1]) == 2 else parts[-2:])


def result_kind(domain: str) -> str:
    host = host_of(domain)
    for kind, table in (("marketplace", MARKETPLACES), ("video", VIDEO), ("social", SOCIAL), ("reference", REFERENCE)):
        if any(_under(host, d) for d in table):
            return kind
    return "site"


# ─── Stage 2: the asset ──────────────────────────────────────────────────────

def _fetch_host(url: str) -> tuple:
    """(status, final url, html) of ONE anonymous GET. The seam the tests replace."""
    import httpx
    response = httpx.get(url, timeout=8, follow_redirects=True, headers={"User-Agent": "uallak-site-check"})
    return response.status_code, str(response.url), response.text[:200000]


CANONICAL = re.compile(r"<link[^>]+rel=[\"']canonical[\"'][^>]*href=[\"']([^\"']+)", re.IGNORECASE)


def same_name(domain: str, seen: list) -> list:
    """Hosts in a results page that carry the client's own name on another domain (name.platform.app beside
    name.co.il). CANDIDATES only: one is the client's only when a real visit ties it to the main domain."""
    label = host_of(domain).split(".")[0]
    return sorted({host_of(d) for d in seen or [] if host_of(d) and not _under(host_of(d), registrable(domain))
                   and len(label) >= 4 and label in host_of(d).split(".")[:2]})


def read_hosts(domain: str, known: list = None, crawled: list = None, candidates: list = None) -> dict:
    """Every host that is the client's: the main domain, the hosts we hold for their site and store, the hosts the
    crawl walked - each visited once: where it redirects, what canonical it declares. A host that could not be
    visited is listed as not measured, never dropped."""
    main = host_of(domain)
    same_named, candidates = list(candidates or []), {}
    for value, why in ([(main, "main")] + [(k, "connected") for k in known or []] + [(c, "crawl") for c in crawled or []]
                       + [(c, "same_name") for c in same_named]):
        host = host_of(value)
        if host and (why != "crawl" or _under(host, registrable(main)) or any(_under(host, s) for s in STAGING_SUFFIXES)):
            candidates.setdefault(host, why)
    rows, at = [], _now()
    for host, why in sorted(candidates.items(), key=lambda kv: (kv[0] != main, kv[0])):
        row = {"host": host, "seen_in": why, "at": at, "at_israel": _israel(at), "source": "site_visit",
               "kind": ("main" if host == main else "platform_or_staging" if any(_under(host, s) for s in STAGING_SUFFIXES)
                        else "subdomain" if _under(host, registrable(main)) else "other_domain")}
        try:
            status, final, html = _fetch_host(f"https://{host}/")
            found = CANONICAL.search(html or "")
            row.update(state=MEASURED, status_code=status, redirects_to=host_of(final) if host_of(final) != host else "",
                       canonical_host=host_of(found.group(1)) if found else "",
                       names_main=bool(main and host != main and main in str(html or "").lower()))
        except Exception as e:
            row.update(state=NOT_MEASURED, detail=type(e).__name__)
        # a host that only shares the name is the client's ONLY when the visit ties it to the main domain
        # ...or when it stands on a known site-platform address (the client's name on a platform's own domain)
        row["own"] = why != "same_name" or any(_under(host, s) for s in STAGING_SUFFIXES) or bool(row.get("state") == MEASURED and (
            _under(row.get("redirects_to") or "\x00", main) or _under(row.get("canonical_host") or "\x00", main) or row.get("names_main")))
        rows.append(row)
    own = sorted({r["host"] for r in rows if r["own"]} | {r["redirects_to"] for r in rows if r["own"] and r.get("redirects_to")})
    return {"main": main, "rows": rows, "own": own, "at": at, "at_israel": _israel(at), "source": "site_visit"}


def is_own(domain: str, hosts: dict) -> bool:
    host = host_of(domain)
    return any(_under(host, own) for own in (hosts or {}).get("own") or []) or \
        _under(host, registrable((hosts or {}).get("main") or "\x00"))


ROLE_RULES = (("product", re.compile(r"/(product|products|shop/[^/]+|item|p)/[^/]+/?$|/מוצר/", re.IGNORECASE)),
              ("category", re.compile(r"/(product-category|category|collections?|shop|store|קטגוריה|חנות)(/|$)", re.IGNORECASE)),
              ("article", re.compile(r"/(blog|article|articles|news|post|magazine|מאמר|בלוג)(/|$)|/20\d\d/\d\d/", re.IGNORECASE)),
              ("info", re.compile(r"/(about|contact|terms|privacy|shipping|returns|faq|accessibility|cart|checkout|my-account|"
                                  r"אודות|צור-קשר|תקנון|משלוחים|שאלות|נגישות)(/|$)", re.IGNORECASE)))


def page_role(url: str) -> str:
    path = unquote(urlparse(url if "://" in str(url) else "https://" + str(url)).path or "/")
    if path.strip("/") == "":
        return "home"
    for role, rule in ROLE_RULES:
        if rule.search(path):
            return role
    return "info" if path.count("/") <= 2 and len(path) < 25 else "article"


def _tokens(text: str) -> list:
    words = re.findall(r"[\w֐-׿]+", unquote(str(text or "")).lower().replace("-", " ").replace("_", " "))
    return [w for w in words if len(w) > 1 and not w.isdigit()]


def page_topic(page: dict) -> tuple:
    """(the one topic a page is responsible for, where we read it): its title when the crawl kept one, else its address."""
    title = str(page.get("title") or page.get("h1") or "").split("|")[0].split(" - ")[0].strip()
    if title:
        return title[:90], "title"
    slug = [s for s in unquote(urlparse(str(page.get("url") or "")).path).split("/") if s]
    return (" ".join(_tokens(slug[-1])) if slug else "home")[:90], "address"


def build_inventory(pages: list) -> dict:
    """Every indexable page with its role and its ONE topic, and the topics more than one page claims."""
    at, rows = _now(), []
    for page in pages or []:
        status = page.get("status_code")
        indexable = page.get("indexable") if page.get("indexable") is not None else (status == 200 if isinstance(status, int) else None)
        if indexable is False:
            continue
        topic, read_from = page_topic(page)
        rows.append({"url": page.get("url"), "role": page_role(page.get("url") or ""), "topic": topic, "topic_from": read_from,
                     "indexable": {True: "yes", None: "not_measured"}[indexable]})
    claims = {}
    for row in rows:
        if row["role"] in ("home", "info"):
            continue
        key = " ".join(sorted(_stem(w) for w in _tokens(row["topic"])))
        if key:
            claims.setdefault(key, []).append(row)
    clashes = [{"topic": group[0]["topic"], "pages": [{"url": r["url"], "role": r["role"]} for r in group]}
               for group in claims.values() if len(group) > 1]
    by_role = {}
    for row in rows:
        by_role[row["role"]] = by_role.get(row["role"], 0) + 1
    return {"state": MEASURED if rows else NOT_MEASURED, "source": "site_crawl", "at": at, "at_israel": _israel(at),
            "pages": rows, "by_role": by_role, "cannibalisation": clashes,
            "limit": "roles are read from the address; a topic read from the address (not a title) is marked so"}


def capabilities(platform: str) -> dict:
    """What the system can change on this kind of site today. An unknown platform = nothing can be changed."""
    table = CAPABILITIES.get(str(platform or "").lower())
    if not table:
        return {"platform": platform or "unknown", "known": False,
                "changes": {c: {"can": False, "how": "", "note": "no write path for this platform"} for c in CHANGES}}
    return {"platform": platform, "known": True, "changes": table,
            "basis": "read from the code; needs the site connected with an application password; not run on this site"}


def who_does(action: str, caps: dict) -> str:
    """system | needs_approval | cannot - for one plan action on THIS site."""
    change = ACTION_NEEDS.get(action)
    can = ((caps or {}).get("changes") or {}).get(change, {}).get("can") if change else False
    if can is False or can is None:
        return "cannot"
    # everything the system writes on a client's site goes through the client's approval; a partial path says why
    return "needs_approval"


# ─── Stage 3: the business ───────────────────────────────────────────────────

def store_facts(orders: list, products: list = None, categories: list = None) -> dict:
    """Aggregates only, from orders already stripped of every personal field: what sold, when, how big."""
    units, revenue, by_month, by_day, sizes, values = {}, {}, {}, {}, [], []
    for order in orders or []:
        day = str(order.get("date") or order.get("date_created") or "")[:10]
        items = order.get("items") or order.get("line_items") or []
        if day:
            by_month[day[:7]] = by_month.get(day[:7], 0) + 1
            by_day[day] = by_day.get(day, 0) + 1
        sizes.append(sum(int(i.get("quantity") or 1) for i in items))
        try:
            values.append(float(order.get("total") or 0))
        except (TypeError, ValueError):
            pass
        for item in items:
            name = str(item.get("name") or "").strip()
            if name:
                units[name] = units.get(name, 0) + int(item.get("quantity") or 1)
                try:
                    revenue[name] = round(revenue.get(name, 0) + float(item.get("total") or 0), 2)
                except (TypeError, ValueError):
                    pass
    top = sorted(units.items(), key=lambda kv: -kv[1])[:20]
    # a peak day: at least 3 orders and at least twice the median of the OTHER days that had orders
    def others(day):
        rest = [n for d, n in by_day.items() if d != day]
        return statistics.median(rest) if rest else 0
    peaks = sorted(((d, n) for d, n in by_day.items() if n >= max(3, 2 * others(d))), key=lambda kv: -kv[1])[:10]
    return {"orders": len(orders or []), "days_read": ORDERS_DAYS,
            "top_products": [{"name": n, "units": u, "revenue": revenue.get(n)} for n, u in top],
            "orders_by_month": dict(sorted(by_month.items())),
            "peak_days": [{"date": d, "orders": n} for d, n in peaks],
            "order_size": {"median_items": statistics.median(sizes) if sizes else None,
                           "multi_item_share": round(sum(1 for s in sizes if s > 1) / len(sizes), 2) if sizes else None,
                           "median_value": statistics.median(values) if values else None},
            "top_share": round(sum(u for _, u in top[:3]) / sum(units.values()), 2) if units else None,
            "catalog": {"products": [str(p.get("name") or "")[:80] for p in (products or [])[:120]],
                        "categories": [str(c.get("name") or "")[:60] for c in (categories or [])[:60]]}}


def _business_inputs(client_id: int) -> dict:
    """Everything Uri reads about the business. Each source alone: a failed one is listed in `not_read`."""
    out, missing = {}, []

    def take(name, read):
        try:
            value = read()
            if value:
                out[name] = value
            else:
                missing.append(name)
        except Exception as e:
            missing.append(f"{name} ({type(e).__name__})")

    def store():
        from agents import store_agent
        from core import woocommerce_service as wc
        creds = store_agent.credentials(client_id)
        if not creds:
            return None
        fields = "id,date_created,total,status,line_items"         # never a name, an address, a phone or an e-mail
        from datetime import timedelta
        end = datetime.now(timezone.utc)
        got = wc.get_all(creds["site"], wc.API_PREFIX + "orders", creds["auth"], {
            "after": store_agent._gmt(end - timedelta(days=ORDERS_DAYS)), "before": store_agent._gmt(end), "dates_are_gmt": "true",
            "orderby": "date", "order": "desc", "_fields": fields})
        orders = [{"date": o.get("date_created"), "total": o.get("total"),
                   "items": [{"name": i.get("name"), "quantity": i.get("quantity"), "total": i.get("total")} for i in o.get("line_items") or []]}
                  for o in got.get("items") or [] if o.get("status") in wc.SALE_STATUSES]
        products = wc.get_all(creds["site"], wc.API_PREFIX + "products", creds["auth"], {"_fields": "name", "status": "publish"})
        cats = wc.get_all(creds["site"], wc.API_PREFIX + "products/categories", creds["auth"], {"_fields": "name"})
        facts = store_facts(orders, products.get("items") or [], cats.get("items") or [])
        facts["orders_truncated"] = bool(got.get("truncated"))       # the list was cut by our page cap: said, never hidden
        return facts

    def knowledge():
        from core import client_knowledge
        return client_knowledge.profile(client_id, "website")

    def brief():
        from core import brand_brief
        return str(brand_brief.text(client_id) or "")[:6000]

    def characterization():
        # THE DEEP CHARACTERIZATION: each field in the owner's own words, with its basis (agents/interview_agent)
        from agents import interview_agent
        fields = (interview_agent.captured_facts(client_id) or {}).get("fields") or {}
        return {k: {"words": _text(v.get("words"), 600), "basis": v.get("basis")} for k, v in fields.items() if _text(v.get("words"), 600)} or None

    def business():
        from core import organic_plan
        return organic_plan._business(client_id)

    def channels():
        from agents.client_agent import get_accounts
        return sorted({a.get("platform") for a in get_accounts(client_id) or [] if a.get("status") == "active" and a.get("platform")})

    def reported():
        from core import reported_sales
        got = reported_sales.summary(client_id, ORDERS_DAYS)
        return {k: got.get(k) for k in ("days", "reported_count", "reported_revenue", "channels", "unknown")}

    for name, read in (("business", business), ("store", store), ("reported_sales", reported), ("client_file", knowledge),
                       ("brand_brief", brief), ("characterization", characterization), ("channels", channels)):
        take(name, read)
    out["not_read"] = missing
    return out


def stated_lines(brief: str) -> list:
    """The lines of the brand brief the OWNER stated (marked [stated]), as written. Only a marked line counts."""
    out = []
    for line in str(brief or "").splitlines():
        if "[stated]" in line:
            text = _text(line.replace("[stated]", "").strip(" -*\t"), 300)
            if text and text not in out:
                out.append(text)
    return out[:60]


CHARACTERIZATION_ORDER = ("to_whom", "what_is_sold", "different", "strong_weak", "area_served", "price_range", "site_role",
                          "past_advertising", "social_goal")


def characterization_lines(fields: dict) -> list:
    """The characterization as lines the OWNER stated ("to_whom: ..."), who buys first. Every basis the conversation
    keeps is the owner's: what he said, what he wrote in the sales chat, a finding of ours he confirmed."""
    out = []
    for key in CHARACTERIZATION_ORDER:
        words = _text(((fields or {}).get(key) or {}).get("words"), 300)
        if words:
            out.append(f"{key}: {words}")
    return out


def sales_seen(store: dict, reported: dict) -> dict:
    """WHICH PART OF THE SALES WE SAW. The site's orders are never the whole business: a sale closed in a chat or in
    person is in none of them. The share of all sales that we see is not known unless the owner states it."""
    site = ({"state": MEASURED, "orders": store.get("orders"), "days": store.get("days_read") or ORDERS_DAYS, "source": "site_store"}
            if isinstance(store, dict) and store.get("orders") is not None else {"state": NOT_MEASURED, "why": "the site's orders were not read"})
    off = ({"state": MEASURED, "sales": reported.get("reported_count") or 0, "revenue": reported.get("reported_revenue"),
            "days": reported.get("days"), "channels": reported.get("channels") or [], "source": "owner_reported"}
           if isinstance(reported, dict) and "reported_count" in reported else {"state": NOT_MEASURED, "why": "the sales reported outside the site were not read"})
    said_site = f"{site['orders']} orders on the site in {site['days']} days" if site["state"] == MEASURED else "the site's orders: not read"
    said_off = (f"{off['sales']} sale(s) the owner reported from outside the site" if off["state"] == MEASURED
                else "sales outside the site: not read")
    return {"site_orders": site, "reported_off_site": off, "visible_share": "unknown",
            "line": f"Sales seen: {said_site}; {said_off}. What share of ALL the business's sales this is: not known. "
                    "The audiences are not ranked as if the site's orders were the whole business."}


BUSINESS_SYSTEM = f"""You are a senior SEO strategist studying ONE business before any keyword work. You are given what we hold:
its catalogue and categories, AGGREGATES of the orders placed ON ITS SITE (what sold, when, order sizes, peak days), the
sales its owner reported from OUTSIDE the site, its client file, its brand brief, its CHARACTERIZATION (the deep
conversation with the owner: each field in his own words), the lines the OWNER STATED in the brief and in the
characterization (stated_by_owner, numbered) and its connected channels. Some sources may be missing (not_read): work
from what is there and say so.

TWO RULES OF EVIDENCE.
A. WHAT THE OWNER STATED OUTRANKS WHAT YOU INFER. An audience that a line of stated_by_owner names is not a hypothesis:
   give it stated_line = that line's number and quote the line as its evidence. Stated audiences are listed FIRST, in the
   order of value the owner's own lines give them. What you infer from the data comes after them, never above.
B. THE SITE'S ORDERS ARE NOT ALL THE SALES. sales_seen says which sales we saw. A business may close most of its sales in
   a chat or in person, and none of those is in the order data. Never rank audiences as if the site's orders were the
   whole business. The picture must say which part of the sales was seen, and when sales_seen.visible_share is
   "unknown" it must say that the share of all sales is not known.
C. THE BUYER IS NOT ALWAYS THE USER. When the owner's words or the data say people buy this as a GIFT or for someone
   else, the audience is the BUYER - named by who they buy for and for which occasion - and not the person who will
   wear or use it. Who buys and who uses are two different people with two different searches. The characterization's
   `to_whom` is the owner's own answer to "who buys": an audience it names is stated, and is never replaced by the
   product's literal user.

Produce:
1. picture: at most 110 words - what the business sells, to whom it visibly sells, what the order data shows, and which
   part of the sales that data is.
2. audiences: up to {MAX_AUDIENCES} audiences. Stated ones first (rule A), then HYPOTHESES ranked by how strongly the DATA supports them.
   Think like a professional: who buys and why - for themselves or as a gift, for which occasions (look at peak days
   and months against the calendar), which communities or fandoms the products speak to, repeat or bulk buyers,
   businesses buying for staff or customers, and any other pattern the data shows.
   Each: key (short latin slug), who (at most 12 words), why (at most 18 words: why they buy THIS business's products),
   evidence (ONE line quoting what supports it: the owner's line, a product name, a count, a date, a share), strength
   (strong | some | weak), stated_line (the number of the owner's line that names this audience, or null), buys_for
   (at most 10 words: who the product is FOR - "themselves", or the person it is bought for; "" when not known).
   An audience with neither an owner's line nor a line of evidence in the data is not listed.
Never invent a product, a number or a date. Never use knowledge of the business that is not in the data.
Write who / why / picture in the language given as `language`; evidence may quote the data as it is.
Return JSON only: {{"picture": "", "audiences": [{{"key": "", "who": "", "why": "", "evidence": "", "strength": "", "stated_line": null, "buys_for": ""}}]}}"""

DEMAND_SYSTEM = f"""You are a senior SEO strategist. For each audience of ONE business, list how THAT audience searches Google
in Israel, in Hebrew, BEYOND the product's name. Work audience by audience, and for each cover every one of these kinds:
- occasion: the occasions this audience buys for (for a gift buyer: every occasion people buy a gift for);
- recipient: who it buys for (age, relation, role);
- intent: the way it asks for what it wants ("original gift", "personal gift", "custom ...");
- need: the problem or wish behind the purchase;
- product: the kind of product, in the words a buyer who does not know the business would use.
An audience with `buys_for` buys for someone else: its seeds are how the BUYER searches (the gift, the occasion, the
recipient), never how the person who will use the product would search for it.
Per audience: intents (up to 4, each at most 10 words: what they are trying to do) and seeds (up to {SEEDS_PER_AUDIENCE},
each a search phrase of 1-5 words the way people type, with its kind). Seeds must be things this business's catalogue
can answer. No competitor brand names. No phrase that only restates one product's exact name.
Return JSON only: {{"audiences": [{{"key": "", "intents": [""], "seeds": [{{"seed": "", "kind": ""}}]}}]}}"""

TOPICS_SYSTEM = f"""You are a senior SEO strategist. Group the measured search phrases of ONE business into TOPICS: phrases that
one page could answer belong to one topic. At most {MAX_TOPICS} topics. Use ONLY the phrases given. Each phrase goes in
exactly one topic, or - when nothing this business sells answers it - in not_fitting with the reason.
A phrase given with "known": true is one the business already agreed on or already appears for: it is ALWAYS in a topic,
never in not_fitting.
Per topic: topic (at most 6 words, the language of the phrases), intent - exactly one of buy | compare | learn | brand
(brand = looking for one specific brand or shop), audience (the key of the audience it serves best, from the list given,
or "" when none), fit (high | medium | low: how directly the catalogue answers it), fit_reason (at most 14 words: what
in the catalogue answers it), phrases (the phrases, as given).
Return JSON only: {{"topics": [{{"topic": "", "intent": "", "audience": "", "fit": "", "fit_reason": "", "phrases": [""]}}],
"not_fitting": [{{"phrase": "", "why": ""}}]}}"""


def _ask(system: str, payload: dict, client_id: int, max_tokens: int) -> dict:
    """ONE thinking call, on the top model, metered under the client. The seam the tests replace."""
    from core import claude_json
    from core.model_routing import TIER_MODELS
    return claude_json.safe_claude_json_call(system, json.dumps(payload, ensure_ascii=False, default=str), max_tokens=max_tokens,
                                             model=TIER_MODELS["heavy"], client_id=client_id, cost_category="claude_seo_report") or {}


def _text(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def clean_audiences(raw: dict, stated: list = None) -> list:
    """The audiences, ranked. WHAT THE OWNER STATED SETS THE RANK: an audience tied to a real stated line of the client
    file (`stated_line` = its number in `stated`) is `stated_by_owner`, not a hypothesis, and stands above every
    inferred one whatever order the model wrote them in. A hypothesis without a line of evidence is dropped."""
    stated, out, seen = list(stated or []), [], set()
    for item in (raw or {}).get("audiences") or []:
        if not isinstance(item, dict):
            continue
        key = re.sub(r"[^a-z0-9_]+", "_", str(item.get("key") or "").lower()).strip("_")[:40]
        line = item.get("stated_line")
        line = line if isinstance(line, int) and not isinstance(line, bool) and 1 <= line <= len(stated) else None
        evidence = _text(item.get("evidence"), 220) or (stated[line - 1][:220] if line else "")
        if not key or key in seen or not evidence or not _text(item.get("who"), 120):
            continue
        seen.add(key)
        row = {"key": key, "who": _text(item["who"], 120), "why": _text(item.get("why"), 180), "evidence": evidence,
               "strength": item.get("strength") if item.get("strength") in ("strong", "some", "weak") else "some",
               "status": STATED if line else HYPOTHESIS}
        if _text(item.get("buys_for"), 90):
            row["buys_for"] = _text(item.get("buys_for"), 90)
        if line:
            row.update(stated_text=stated[line - 1], shown_as="stated by the owner", strength="strong")
        out.append(row)
    out = ([a for a in out if a["status"] == STATED] + [a for a in out if a["status"] != STATED])[:MAX_AUDIENCES]
    for rank, item in enumerate(out, 1):
        item["rank"] = rank
    return out


# ─── Stage 4: the demand ─────────────────────────────────────────────────────

def _stem(word: str) -> str:
    """A word's shape for comparing close variants only: a leading article / preposition letter and a plural ending go."""
    w = word
    if len(w) > 3 and w[0] == "ה":            # the article only: other leading letters are too often part of the word
        w = w[1:]
    for end in ("ים", "ות"):
        if len(w) > 4 and w.endswith(end):
            return w[:-2]
    if len(w) > 3 and w.endswith("ה"):
        return w[:-1]
    return w.rstrip("s") if re.fullmatch(r"[a-z]+", w) and len(w) > 3 else w


def variant_key(phrase: str) -> str:
    return " ".join(sorted(_stem(w) for w in _tokens(phrase)))


def merge_variants(rows: list) -> list:
    """Close variants that SHARE a volume become one row (the first seen leads, the rest are its `variants`).
    Google reports one figure for a group of close variants; two rows would count the same searches twice."""
    merged, index = [], {}
    for row in rows or []:
        key = (variant_key(row.get("phrase")), row.get("volume"))
        if key[0] and key in index:
            index[key].setdefault("variants", []).append(row["phrase"])
            continue
        kept = dict(row)
        index[key] = kept
        merged.append(kept)
    return merged


def _ideas(client_id: int, seeds: list) -> dict:
    """Google's own ideas around the seeds, through the client's account. The seam the tests replace."""
    from agents import google_ads_agent
    return google_ads_agent.keyword_ideas(client_id, seeds)


# What Keyword Planner did with ONE candidate. Only `number` and `zero` are measurements.
#   number             a row with a monthly count
#   zero               a row whose count is 0
#   no_count           Google answered and gave this phrase no count (a row without a number, or no row)
#   idea_without_count an idea Google returned itself, with no monthly count beside it
#   refused / error    the call failed: Google's refusal, or anything else
#   not_sent           OUR daily ceiling stopped the call before Google was asked
#   not_asked          no call carried this phrase
PLANNER_FAILED = {"refused": "refused", "not_sent": "not_sent", "not_connected": "not_connected"}


def _exact_volumes(client_id: int, phrases: list) -> dict:
    """Keyword Planner's answer for EXACTLY these phrases, as it came. The seam the tests replace."""
    from agents import google_ads_agent
    return google_ads_agent.keyword_volumes(client_id, phrases) or {}


def known_phrases(client_id: int, audit: dict) -> list:
    """The phrases the business ALREADY HAS: the ones agreed with the client, and the ones the stored audit holds as
    agreed or as found for the site - each with the volume Keyword Planner measured for it there, when it did.
    Every one of them is a seed and stands in a topic: the core of the business can never fall out of the research."""
    from core import seo_audit
    out, index = [], {}

    def add(phrase, origin, volume=None):
        phrase = _text(phrase, 80)
        key = seo_audit._norm(phrase)
        if not key:
            return
        if key not in index:
            index[key] = {"phrase": phrase, "origin": origin}
            out.append(index[key])
        if isinstance(volume, dict) and volume.get("state") == MEASURED and isinstance(volume.get("value"), int):
            index[key].update(volume=volume["value"], volume_at=volume.get("at") or "", volume_source=volume.get("source") or "keyword_planner")

    try:
        for phrase in seo_audit._agreed(client_id) or []:
            add(phrase, "agreed")
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: agreed phrases unreadable ({type(e).__name__})")
    phrases = (audit or {}).get("phrases")
    for row in (phrases.get("rows") if isinstance(phrases, dict) else None) or []:
        if row.get("origin") in ("agreed", "found"):
            add(row.get("phrase"), row["origin"], row.get("volume"))
    return out


def measure_demand(client_id: int, lang: str, seeds: list, known: list = None, by_audience: dict = None, carried: list = None) -> dict:
    """Seeds -> Google's own ideas -> an EXACT read of every candidate that matters.

    THE RULE (the owner, 2026-12-05): a candidate is DROPPED only when a volume was MEASURED and is below MIN_VOLUME.
    Not returned, failed, or not sent because of our own ceiling = NOT MEASURED: it stays a candidate, it is listed
    with what Keyword Planner did with it, and the next run asks for it again. Not measured is never zero.

    Seeds go to the ideas call IDEAS_SEEDS at a time, per audience (so an audience's ideas are known as its own);
    every seed, every known phrase and every idea with a count is then read EXACTLY, with its months and its bids."""
    from core import seo_audit
    at, cand, calls = _now(), {}, []

    def note(phrase, origin, audience=""):
        phrase = _text(phrase, 80)
        if not phrase:
            return None
        row = cand.setdefault(phrase, {"phrase": phrase, "origin": origin, "audiences": [], "planner": "not_asked", "volume": None})
        if audience and audience not in row["audiences"]:
            row["audiences"].append(audience)
        return row

    for item in known or []:
        row = note(item.get("phrase"), item.get("origin") or "known")
        if row:
            row["known"] = True
    for phrase in carried or []:
        note(phrase, "carried")
    groups = {k: list(dict.fromkeys(_text(s, 80) for s in v if _text(s, 80))) for k, v in (by_audience or {}).items()}
    loose = [s for s in dict.fromkeys(_text(s, 80) for s in seeds or []) if s and not any(s in v for v in groups.values())]
    if loose:
        groups[""] = loose
    tried = {key: {"seeds_tried": list(mine), "ideas_returned": 0, "calls": []} for key, mine in groups.items()}
    for key, mine in groups.items():
        for seed in mine:
            note(seed, "seed", key)
        for start in range(0, len(mine), IDEAS_SEEDS):
            chunk = mine[start:start + IDEAS_SEEDS]
            got = _ideas(client_id, chunk) or {}
            state = str(got.get("state") or "error")
            ideas = got.get("ideas") or []
            calls.append({"kind": "ideas", "audience": key, "seeds": chunk, "state": state, "error": _text(got.get("error"), 200),
                          "ideas": len(ideas), "at": _now()})
            tried[key]["calls"].append(state)
            if state != "answered":
                for seed in chunk:
                    if cand[seed]["planner"] == "not_asked":
                        cand[seed].update(planner=PLANNER_FAILED.get(state, "error"), detail=_text(got.get("error"), 200))
                continue
            tried[key]["ideas_returned"] += len(ideas)
            for idea in ideas:
                row = note(idea.get("keyword"), "idea", key)
                if not row:
                    continue
                volume = idea.get("monthly_searches")
                if isinstance(volume, int) and not isinstance(volume, bool) and volume > 0:
                    row.update(volume=volume, planner="number")
                elif row["planner"] == "not_asked":
                    row["planner"] = "idea_without_count"
            for seed in chunk:
                if cand[seed]["planner"] == "not_asked":
                    cand[seed]["planner"] = "no_count"
    # THE EXACT READ: everything with a count (its months and bids), and every seed / known / carried phrase without
    # one - a phrase the ideas call did not return a number for is asked for BY NAME before anything is said of it
    numbered = sorted((r for r in cand.values() if isinstance(r["volume"], int)), key=lambda r: -r["volume"])[:150]
    unread = [r for r in cand.values() if not isinstance(r["volume"], int) and r["origin"] != "idea"]
    exact, detail = [r["phrase"] for r in numbered + unread], {}
    for start in range(0, len(exact), VOLUME_BATCH):
        chunk = exact[start:start + VOLUME_BATCH]
        rows, state, said, _source, _record = seo_audit._volumes(client_id, lang, chunk)
        calls.append({"kind": "volumes", "phrases": len(chunk), "state": state, "error": _text(said, 200), "measured": len(rows or {}), "at": _now()})
        for phrase in chunk:
            row, got = cand[phrase], (rows or {}).get(seo_audit._norm(phrase))
            if state != MEASURED:
                if not isinstance(row["volume"], int):
                    row.update(planner={seo_audit.NOT_SENT: "not_sent", seo_audit.REFUSED: "refused"}.get(state, "error"), detail=_text(said, 200))
                continue
            if isinstance(got, dict) and isinstance(got.get("volume"), int) and not isinstance(got.get("volume"), bool):
                row.update(volume=got["volume"], planner="number" if got["volume"] > 0 else "zero")
                detail[phrase] = got
            elif not isinstance(row["volume"], int):
                row["planner"] = "no_count"
    # a known phrase this run could not measure keeps the volume the stored audit measured for it, said as such
    for item in known or []:
        row = cand.get(_text(item.get("phrase"), 80))
        if row and not isinstance(row["volume"], int) and isinstance(item.get("volume"), int):
            row.update(volume=item["volume"], planner_now=row["planner"], planner="number", from_audit=True,
                       at=item.get("volume_at") or at)
    rows, dropped, unmeasured = [], [], []
    for row in cand.values():
        volume = row["volume"]
        if not isinstance(volume, int):
            unmeasured.append({k: row[k] for k in ("phrase", "origin", "audiences", "planner", "detail", "known") if row.get(k) not in (None, "", [])})
        elif volume < MIN_VOLUME:
            dropped.append({"phrase": row["phrase"], "volume": volume, "planner": row["planner"],
                            "why": f"measured: {volume} searches a month, below {MIN_VOLUME}"})
        else:
            got, when = detail.get(row["phrase"]) or {}, row.get("at") or at
            rows.append({"phrase": row["phrase"], "volume": volume, "monthly": got.get("monthly") or [], "low_bid": got.get("low_bid"),
                         "high_bid": got.get("high_bid"), "state": MEASURED, "source": "keyword_planner", "at": when, "at_israel": _israel(when),
                         "origin": row["origin"], "audiences": row["audiences"],
                         **({"known": True} if row.get("known") else {}), **({"from_audit": True} if row.get("from_audit") else {})})
    before = len(rows)
    # a known phrase leads its group of close variants, so it is never the one folded away
    rows = merge_variants(sorted(rows, key=lambda r: (not r.get("known"), -r["volume"])))
    rows.sort(key=lambda r: -r["volume"])
    measured_of = {}
    for row in rows:
        for key in row["audiences"]:
            measured_of.setdefault(key, []).append(row["phrase"])
    for key, entry in tried.items():
        entry["measured"] = measured_of.get(key, [])
    failed = [c for c in calls if c["state"] not in ("answered", MEASURED)]
    return {"state": MEASURED if rows else NOT_MEASURED, "source": "keyword_planner", "at": at, "at_israel": _israel(at),
            "market": "Israel, Hebrew, Google Search", "ideas_states": sorted({c["state"] for c in calls if c["kind"] == "ideas"}),
            "volumes_state": next((c["state"] for c in reversed(calls) if c["kind"] == "volumes"), NOT_MEASURED),
            "rows": rows, "dropped": dropped, "not_measured": unmeasured, "merged_variants": before - len(rows),
            "min_volume": MIN_VOLUME, "calls": calls, "by_audience": tried,
            "planner_calls": {"made": len(calls), "failed": len(failed), "stopped_by_our_ceiling": sum(1 for c in calls if c["state"] in ("not_sent", seo_audit.NOT_SENT)),
                              "cut_short": bool(failed)}}


def not_fitting(raw: dict, rows: list) -> list:
    """The measured phrases the grouping call left out because nothing the business sells answers them, with the
    reason. A KNOWN phrase is never left out, whatever the model wrote."""
    by_phrase, out = {r["phrase"]: r for r in rows or []}, []
    for item in (raw or {}).get("not_fitting") or []:
        phrase = item.get("phrase") if isinstance(item, dict) else None
        if phrase in by_phrase and not by_phrase[phrase].get("known") and phrase not in [o["phrase"] for o in out]:
            out.append({"phrase": phrase, "volume": by_phrase[phrase]["volume"], "why": _text(item.get("why"), 160) or "does not fit what the business sells"})
    return out


def clean_topics(raw: dict, rows: list, audiences: list, left_out: list = None, unmeasured_known: list = None) -> list:
    """Topics as the model grouped them, held to the measured phrases: one phrase, one topic; an unknown phrase is ignored;
    a phrase the model left out becomes a topic of its own (nothing measured disappears) unless it is in `left_out`
    (does not fit what the business sells - listed, with the reason). A KNOWN phrase always stands in a topic: a topic
    that holds one is never cut by the cap, and a known phrase with no measured volume gets a topic that says so."""
    skip = {o["phrase"] for o in left_out or []}
    by_phrase = {r["phrase"]: r for r in rows if r["phrase"] not in skip}
    keys, used, topics = {a["key"] for a in audiences or []}, set(), []
    for item in (raw or {}).get("topics") or []:
        if not isinstance(item, dict):
            continue
        phrases = [p for p in dict.fromkeys(item.get("phrases") or []) if p in by_phrase and p not in used]
        if not phrases:
            continue
        used.update(phrases)
        topics.append({"topic": _text(item.get("topic"), 60) or phrases[0], "intent": item.get("intent") if item.get("intent") in INTENTS else "learn",
                       "audience": item.get("audience") if item.get("audience") in keys else "",
                       "fit": item.get("fit") if item.get("fit") in ("high", "medium", "low") else "medium",
                       "fit_reason": _text(item.get("fit_reason"), 140), "phrases": phrases})
    for phrase, row in by_phrase.items():
        if phrase not in used:
            mine = [a for a in row.get("audiences") or [] if a in keys]
            topics.append({"topic": phrase, "intent": "learn", "audience": mine[0] if len(mine) == 1 else "", "fit": "medium",
                           "fit_reason": "", "phrases": [phrase], "grouped_by": "code"})
    for topic in topics:
        ranked = sorted(topic["phrases"], key=lambda p: -by_phrase[p]["volume"])
        topic["phrases"], topic["lead"] = ranked, ranked[0]
        topic["volume"] = sum(by_phrase[p]["volume"] for p in ranked)
        known = [p for p in ranked if by_phrase[p].get("known")]
        if known:
            topic["known"], topic["known_phrases"] = True, known
    topics.sort(key=lambda t: -t["volume"])
    kept = [t for t in topics if t.get("known")]
    kept += [t for t in topics if not t.get("known")][:max(0, MAX_TOPICS - len(kept))]
    kept.sort(key=lambda t: -t["volume"])
    for item in unmeasured_known or []:
        kept.append({"topic": item["phrase"], "intent": "buy", "audience": "", "fit": "high", "fit_reason": "a phrase the business already has",
                     "phrases": [item["phrase"]], "lead": item["phrase"], "volume": 0, "volume_state": NOT_MEASURED,
                     "volume_why": f"Keyword Planner: {item.get('planner') or 'not_asked'}", "known": True, "known_phrases": [item["phrase"]],
                     "grouped_by": "code"})
    return kept


def audience_demand(audiences: list, demand: dict, topics: list, seeds: dict) -> dict:
    """Per audience: what was tried and what came of it. An audience that ends with no phrase is REPORTED as
    "no demand found" with everything that was tried - never silently emptied."""
    out = {}
    for audience in audiences or []:
        key = audience["key"]
        tried = (demand.get("by_audience") or {}).get(key) or {}
        mine = [t for t in topics or [] if t.get("audience") == key]
        failed = [s for s in tried.get("calls") or [] if s != "answered"]
        out[key] = {"seeds_tried": (seeds.get(key) or {}).get("seeds") or tried.get("seeds_tried") or [],
                    "ideas_returned": tried.get("ideas_returned", 0), "measured_phrases": len(tried.get("measured") or []),
                    "topics": [t["topic"] for t in mine], "monthly_searches": sum(t["volume"] for t in mine),
                    "result": ("found" if mine else "not_measured" if failed and not tried.get("measured")
                               else "no_demand_found"),
                    **({"calls_failed": failed} if failed else {})}
    return out


# ─── Stage 5: the arena (read from the STORED audit; no new search is bought) ─

def read_arena(topic: dict, audit: dict, hosts: dict) -> dict:
    """What the stored results page for the topic's leading phrase shows. A phrase the audit did not read = not measured."""
    from core import seo_audit
    positions = {seo_audit._norm(r.get("phrase")): r for r in (audit or {}).get("positions") or []}
    row = next((positions[seo_audit._norm(p)] for p in topic["phrases"] if seo_audit._norm(p) in positions and "page_one" in positions[seo_audit._norm(p)]), None)
    if not row:
        return {"state": NOT_MEASURED, "why": "no stored results page for this topic's phrases: the next audit must read its leading phrase",
                "needs_phrase": topic["lead"]}
    at, hits = row.get("at") or _now(), row.get("page_one") or []
    serp = row.get("serp") or {}
    kinds, sites, platforms = {}, {}, []
    for hit in hits:
        if is_own(hit["domain"], hosts):
            continue
        kind = result_kind(hit["domain"])
        kinds[kind] = kinds.get(kind, 0) + 1
        if kind == "site":
            site = registrable(hit["domain"])                       # subdomains of one site are one competitor
            sites.setdefault(site, {"domain": site, "position": hit["position"], "title": hit.get("title") or "",
                                    "url": (serp.get("urls") or {}).get(str(hit["position"]), "")})
        else:
            platforms.append({"domain": hit["domain"], "kind": kind, "position": hit["position"]})
    strength = {registrable(r["domain"]): r.get("linking_sites") for r in ((audit or {}).get("backlinks") or {}).get("ranking_above") or []}
    top = []
    for site in sorted(sites.values(), key=lambda s: s["position"])[:3]:
        role = page_role(site["url"]) if site["url"] else None
        top.append({"domain": site["domain"], "position": site["position"], "title_pattern": title_pattern(site["title"], topic["lead"]),
                    "page_type": role or NOT_MEASURED, "content_depth": NOT_MEASURED,
                    "link_strength": strength.get(site["domain"]) or fig(NOT_MEASURED, source="links", at=at)})
    dominant = max(kinds, key=kinds.get) if kinds else ""
    features = {k: v for k, v in (serp.get("types") or {}).items() if k != "organic"}
    own_position = row.get("position") if row.get("state") == "ranking" else None
    score, reasons = difficulty(kinds, top, own_position, strength_of_client(audit))
    types = [t["page_type"] for t in top if t["page_type"] != NOT_MEASURED]
    winner = max(set(types), key=types.count) if types else ({"buy": "category", "compare": "article", "learn": "article",
                                                               "brand": "home"}[topic["intent"]])
    return {"state": MEASURED, "source": "search_results", "at": at, "at_israel": _israel(at), "phrase": row["phrase"],
            "result_kinds": kinds, "dominant": dominant,
            "other_features": features if serp else NOT_MEASURED,     # videos, images, local results: stored from the next audit on
            "comparable": top, "platforms": platforms, "client_position": own_position,
            "difficulty": {"score": score, "reasons": reasons},
            "winning_page_type": winner, "winning_page_type_from": "top results" if types else "the topic's intent (page types not stored yet)"}


def title_pattern(title: str, phrase: str) -> str:
    title, parts = str(title or ""), []
    if not title:
        return NOT_MEASURED
    if phrase and all(w in title.lower() for w in _tokens(phrase)):
        parts.append("carries the phrase" + (" first" if title.lower().startswith(_tokens(phrase)[0]) else ""))
    else:
        parts.append("does not carry the whole phrase")
    if re.search(r"\d", title):
        parts.append("a number")
    if re.search(r"[|\-–—]", title):
        parts.append("brand after a separator")
    return ", ".join(parts)


def strength_of_client(audit: dict):
    own = ((audit or {}).get("backlinks") or {}).get("own") or {}
    value = (own.get("linking_sites") or {}).get("value") if isinstance(own.get("linking_sites"), dict) else None
    return value if isinstance(value, int) else None


def difficulty(kinds: dict, top: list, own_position, own_links) -> tuple:
    """(1-5, reasons in words). Built only from what was measured; what was not is said in the reasons."""
    score, reasons, total = 3, [], sum(kinds.values()) or 1
    big = (kinds.get("marketplace", 0) + kinds.get("reference", 0)) / total
    if big >= 0.4:
        score += 1
        reasons.append(f"{round(big * 100)}% of the first page is marketplaces or reference sites")
    if kinds.get("social", 0) + kinds.get("video", 0) >= 3:
        score -= 1
        reasons.append("social and video results hold much of the page: Google has few strong pages to show")
    links = [t["link_strength"].get("value") for t in top if isinstance(t.get("link_strength"), dict) and isinstance(t["link_strength"].get("value"), int)]
    if links and isinstance(own_links, int):
        middle = statistics.median(links)
        if middle > 5 * max(own_links, 1):
            score += 1
            reasons.append(f"the top comparable sites have about {int(middle)} linking sites against the client's {own_links}")
        elif middle <= max(own_links, 1):
            score -= 1
            reasons.append(f"the client's {own_links} linking sites match or exceed the top comparable sites (about {int(middle)})")
    else:
        reasons.append("link strength of the top results or of the client was not measured, so it is not in the score")
    if isinstance(own_position, int):
        if own_position <= 10:
            score -= 1
            reasons.append(f"the client already stands at {own_position}")
        else:
            reasons.append(f"the client stands at {own_position}")
    else:
        reasons.append("the client was not found for this phrase")
    if len(top) < 3:
        score -= 1 if kinds else 0
        reasons.append(f"only {len(top)} comparable site(s) on the first page")
    return max(1, min(5, score)), reasons


# ─── Stage 6: the strategy ───────────────────────────────────────────────────

INTENT_WEIGHT = {"buy": 1.0, "brand": 0.9, "compare": 0.7, "learn": 0.4}
FIT_WEIGHT = {"high": 1.0, "medium": 0.6, "low": 0.25}


def responsible_page(topic: dict, arena: dict, inventory: dict, audit: dict) -> dict:
    """One topic, one page: the page that already ranks, else the inventory page whose topic it is, else a new page."""
    from core import seo_audit
    for row in (audit or {}).get("positions") or []:
        if row.get("state") == "ranking" and seo_audit._norm(row.get("phrase")) in {seo_audit._norm(p) for p in topic["phrases"]} and row.get("url"):
            return {"action": "strengthen_page", "url": row["url"], "why": f"already ranks at {row['position']} for \"{row['phrase']}\""}
    want = {_stem(w) for w in _tokens(topic["lead"])}
    best = None
    for page in (inventory or {}).get("pages") or []:
        have = {_stem(w) for w in _tokens(page["topic"])}
        if want and want <= have and page["role"] not in ("info",):
            if best is None or len(have) < best[0]:
                best = (len(have), page)
    if best:
        return {"action": "strengthen_page", "url": best[1]["url"], "why": f"the existing {best[1]['role']} page on this topic"}
    return {"action": "new_page", "page_type": (arena or {}).get("winning_page_type") or "article",
            "why": "no existing page is responsible for this topic"}


def technical_actions(hosts: dict, audit: dict, inventory: dict, caps: dict, positions_known: bool) -> list:
    """The technical fixes the host check and the audit FOUND, for weeks 1-5 - each marked by what the system can do
    on this site. Nothing is listed that was not found."""
    main, out = (hosts or {}).get("main") or "", []
    technical = (audit or {}).get("technical")
    technical = technical if isinstance(technical, dict) else {}
    above = {}
    for row in ((technical.get("two_hosts") or {}).get("outranks_main") or []) if positions_known else []:
        above.setdefault(row["host"], []).append(row)
    listed = set()
    for row in (hosts or {}).get("rows") or []:
        host = row.get("host")
        if not row.get("own") or host == main or row.get("state") != MEASURED or _under(row.get("redirects_to") or "\x00", main):
            continue
        canonical = row.get("canonical_host") or ""
        said = ("declares itself as the canonical address" if canonical == host else
                "declares no canonical address" if not canonical else
                f"declares {canonical} as canonical" if not _under(canonical, main) else "declares the main domain as canonical, with no redirect")
        over = above.get(host) or []
        listed.add(host)
        out.append({"weeks": "1-2", "action": "redirect_host", "section": "technical", "topic": "the whole site", "target_page": f"https://{main}/",
                    "what": f"redirect every address of {host} to {main}: it answers {row.get('status_code')} with no redirect and {said}"
                            + (f"; it stands above the main domain for {len(over)} phrase(s)" if over else ""),
                    "found_by": "host check", "found_at_israel": row.get("at_israel"), **({"priority": "top", "evidence": over} if over else {}),
                    "who_does": who_does("redirect_host", caps)})
    for host, over in sorted(above.items()):
        if host not in listed:
            out.append({"weeks": "1-2", "action": "redirect_host", "section": "technical", "priority": "top", "topic": "the whole site",
                        "target_page": f"https://{main}/", "evidence": over, "found_by": "audit",
                        "what": f"redirect {host} to the main domain: it stands above the main domain for {len(over)} phrase(s)",
                        "who_does": who_does("redirect_host", caps)})
    out.sort(key=lambda a: a.get("priority") != "top")
    schema = (technical.get("summary") or {}).get("no_structured_data") or {}
    if schema.get("pages"):
        pages = [p["url"] for p in technical.get("pages") or [] if (p.get("issues") or {}).get("no_structured_data")]
        out.append({"weeks": "2-5", "action": "add_schema", "section": "technical", "topic": "structured data",
                    "target_page": pages[0] if len(pages) == 1 else f"{len(pages) or schema['pages']} page(s)", "pages": pages[:20],
                    "what": f"add structured data (product, price, business) to {schema['pages']} of the {schema.get('of')} pages checked: they carry none",
                    "found_by": "audit page checks", "who_does": who_does("add_schema", caps)})
    for clash in (inventory or {}).get("cannibalisation") or []:
        out.append({"weeks": "2-4", "action": "fix_cannibalisation", "section": "technical", "topic": clash["topic"],
                    "target_page": clash["pages"][0]["url"], "pages": [p["url"] for p in clash["pages"]],
                    "what": f"decide the one page for \"{clash['topic']}\": {len(clash['pages'])} pages claim it", "found_by": "page inventory",
                    "who_does": who_does("fix_cannibalisation", caps)})
    return out


def build_strategy(topics: list, arenas: dict, inventory: dict, audit: dict, caps: dict, audiences: list,
                   hosts: dict = None, audit_state: dict = None) -> dict:
    """One topic, one page; the three groups; a 90-day plan in which every action names its topic and its page.
    A HELD AUDIT IS NOT TRUTH: with one, no topic is put in "defend" or "quick wins" - the groups are "not determined,
    the audit is held", never an empty list read as zero."""
    held = bool((audit_state or {}).get("held"))
    no_audit = (audit_state or {}).get("state") == "none"
    why_unknown = ("the audit is held (" + str((audit_state or {}).get("reason") or "") + ")" if held
                   else "no audit is stored" if no_audit else "")
    rank_of = {a["key"]: a["rank"] for a in audiences or []}
    stated = {a["key"] for a in audiences or [] if a.get("status") == STATED}
    rows = []
    for topic in topics:
        arena = arenas.get(topic["topic"]) or {}
        position = arena.get("client_position")
        group = ("not_determined" if why_unknown else
                 "defend" if isinstance(position, int) and position <= DEFEND_TO else
                 "quick_wins" if isinstance(position, int) and position <= QUICK_TO else "new_territory")
        hard = (arena.get("difficulty") or {}).get("score")
        unmeasured = topic.get("volume_state") == NOT_MEASURED
        weight = 1.25 if topic["audience"] in stated else 1.15 if rank_of.get(topic["audience"]) == 1 else 1
        value = topic["volume"] * INTENT_WEIGHT[topic["intent"]] * FIT_WEIGHT[topic["fit"]] * weight
        effort = (hard or 3) * (1.5 if group == "new_territory" else 1)
        page = responsible_page(topic, arena, inventory, audit)
        rows.append({"topic": topic["topic"], "lead": topic["lead"], "group": group, "volume": topic["volume"] if not unmeasured else NOT_MEASURED,
                     "intent": topic["intent"],
                     "audience": topic["audience"], "position": position if position is not None else NOT_MEASURED,
                     "difficulty": hard if hard is not None else NOT_MEASURED, "priority": NOT_MEASURED if unmeasured else round(value / effort, 1),
                     "priority_basis": "volume x buying intent x fit (x1.25 for an audience the owner stated), divided by difficulty "
                                       "(new territory x1.5 effort); profitability is not in it: not known", "page": page,
                     "target_page": page.get("url") or f"a new {page.get('page_type')} page for \"{topic['lead']}\"",
                     **({"known": True} if topic.get("known") else {}),
                     "who_does": who_does(page["action"], caps)})
    number = lambda r: r["priority"] if isinstance(r["priority"], (int, float)) else -1      # noqa: E731
    rows.sort(key=lambda r: -number(r))
    plan = technical_actions(hosts, audit, inventory, caps, not why_unknown)
    notes = {}
    if not plan:
        notes["technical"] = ("the host check found no other host of the client without a redirect, the audit's page checks found no page "
                              "without structured data" + ("" if (audit or {}).get("technical") else " (no page checks are stored)")
                              + ", and the inventory found no two pages on one topic")

    def content(row, weeks, section):
        return {"weeks": weeks, "action": row["page"]["action"], "section": section, "topic": row["topic"], "lead": row["lead"],
                "target_page": row["target_page"],
                "what": (f"strengthen {row['page']['url']} for \"{row['lead']}\"" if row["page"]["action"] == "strengthen_page"
                         else f"build a new {row['page']['page_type']} page for \"{row['lead']}\""),
                "why": row["page"].get("why"), "who_does": row["who_does"]}

    if why_unknown:
        chosen = [r for r in rows if r.get("known")] + [r for r in rows if not r.get("known")]
        for row in chosen[:10]:
            plan.append(content(row, "3-13", "content"))
        notes["defend"] = notes["quick_wins"] = f"not determined: {why_unknown}. No position is read from it."
        if not chosen:
            notes["content"] = "no topic has a measured volume yet"
    else:
        for weeks, group in (("1-4", "defend"), ("2-8", "quick_wins"), ("6-13", "new_territory")):
            mine = [r for r in rows if r["group"] == group][:6 if group != "new_territory" else 4]
            for row in mine:
                plan.append(content(row, weeks, group))
            if not mine:
                notes[group] = {"defend": f"no topic stands in the first {DEFEND_TO} places", "quick_wins": f"no topic stands at {DEFEND_TO + 1}-{QUICK_TO}",
                                "new_territory": "every topic already has a measured position"}[group]
    for order, step in enumerate(plan, 1):
        step["order"] = order
    goals = []
    for row in rows:
        if row["group"] == "quick_wins" and isinstance(row["position"], int):
            aim = max(3, row["position"] - max(2, row["position"] // 3))
            goals.append({"topic": row["topic"], "from": row["position"], "internal_target": aim,
                          "with_buffer": min(row["position"], round(aim * (1 + INTERNAL_BUFFER))), "basis": "a third of the way up from a measured position"})
        elif row["group"] == "defend":
            goals.append({"topic": row["topic"], "from": row["position"], "internal_target": row["position"], "with_buffer": DEFEND_TO,
                          "basis": "hold the measured position"})
    missing = ""
    if not goals:
        missing = (f"a goal is a move from a MEASURED position, and none is usable: {why_unknown}. A new audit that is not held gives the positions."
                   if why_unknown else "no topic has a measured position in the first 20 places: there is nothing to defend or to move up yet")
    groups = {g: [r["topic"] for r in rows if r["group"] == g] for g in ("defend", "quick_wins", "new_territory")}
    out = {"map": rows, "plan_90_days": plan, "plan_notes": notes, "groups": groups,
           # INTERNAL: a proposal for the owner. No client view reads this key; the buffer never leaves it.
           "internal": {"goals_3_months": goals, "buffer": INTERNAL_BUFFER, "for": "owner_only", **({"missing": missing} if missing else {})}}
    if why_unknown:
        out["groups"]["not_determined"] = [r["topic"] for r in rows]
        out["groups_state"] = {"defend": f"not determined: {why_unknown}", "quick_wins": f"not determined: {why_unknown}",
                               "new_territory": f"not determined: {why_unknown}"}
    return out


# ─── The store, the run, the one question ────────────────────────────────────

def _db():
    from agents.client_agent import _db as db
    return db()


def stored(client_id: int) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", f"{PREFIX}{int(client_id)}").limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _store(client_id: int, value: dict):
    _db().table("app_settings").upsert({"key": f"{PREFIX}{int(client_id)}", "value": value, "updated_at": _now()}, on_conflict="key").execute()


def _known_hosts(client_id: int) -> list:
    from agents.client_agent import get_accounts
    return [a.get("account_id") for a in get_accounts(client_id) or [] if a.get("platform") in ("wordpress", "woocommerce", "store") and a.get("account_id")]


def _platform(client_id: int) -> str:
    from agents.client_agent import get_accounts
    return "wordpress" if any(a.get("platform") == "wordpress" and a.get("status") == "active" for a in get_accounts(client_id) or []) else ""


class RunReplaced(RuntimeError):
    """Another run took this client's place: this one stops and stores nothing."""


def _minutes_ago(at: str) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(at)).total_seconds() / 60
    except (ValueError, TypeError):
        return float(RUN_STALE_MINUTES)


def in_flight(run: dict) -> bool:
    return bool(run) and run.get("state") == "running" and _minutes_ago(run.get("started_at")) < RUN_STALE_MINUTES


def run_status(client_id: int) -> dict:
    """FREE: the stored row only. Where the run stands, stage by stage."""
    run = dict((stored(client_id) or {}).get("run") or {})
    partial = run.pop("partial", None) or {}
    return {"client_id": client_id, "run": run, "in_flight": in_flight(run), "stored_so_far": sorted(partial),
            "stale": run.get("state") == "running" and not in_flight(run)}


def start_run(client_id: int, lang: str = None) -> dict:
    """Open a run and answer AT ONCE with its id. A second run while one is in flight is REFUSED."""
    import uuid
    value = stored(client_id) or {}
    run = value.get("run") or {}
    if in_flight(run):
        return {"started": False, "code": "run_in_flight", "run": {k: v for k, v in run.items() if k != "partial"}}
    at = _now()
    run = {"id": uuid.uuid4().hex[:12], "state": "running", "stage": "queued", "started_at": at, "started_at_israel": _israel(at),
           "language": lang or "he", "stages": []}
    value["run"] = run
    _store(client_id, value)
    return {"started": True, "run": run}


def _stage(client_id: int, run_id: str, name: str, partial: dict = None):
    """Store where the run stands and what it has so far. A run that was replaced stops here."""
    if not run_id:
        return
    value = stored(client_id) or {}
    run = value.get("run") or {}
    if run.get("id") != run_id:
        raise RunReplaced(run_id)
    at = _now()
    run["stage"] = name
    run.setdefault("stages", []).append({"stage": name, "at": at, "at_israel": _israel(at)})
    if partial:
        run.setdefault("partial", {}).update(partial)
    value["run"] = run
    _store(client_id, value)


def work(client_id: int, run_id: str) -> dict:
    """The run itself, inside a request of its own. Taken once: a second delivery of the same call does nothing."""
    run = (stored(client_id) or {}).get("run") or {}
    if run.get("id") != run_id or run.get("state") != "running" or run.get("stage") != "queued":
        return {"ran": False, "code": "not_this_run"}
    try:
        out = research(client_id, run.get("language") or "he", run_id=run_id)
        return {"ran": True, "status": out.get("status")}
    except RunReplaced:
        return {"ran": False, "code": "replaced"}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: research run {run_id} failed ({type(e).__name__}: {str(e)[:200]})")
        value = stored(client_id) or {}
        if (value.get("run") or {}).get("id") == run_id:
            at = _now()
            value["run"].update(state="failed", failed_at=at, failed_at_israel=_israel(at), error=type(e).__name__)
            _store(client_id, value)
        return {"ran": False, "code": "failed", "error": type(e).__name__}


def _hand_over(client_id: int, run_id: str):
    """Give the run a request of its own (work after a response only moves while a request is in flight): the service
    calls itself. Refused or unreachable = the run happens on this thread instead. The seam the tests replace."""
    import os
    import threading

    def call():
        key = os.environ.get("ADMIN_KEY", "")
        if key:
            try:
                import httpx
                from core import agent_actions
                answer = httpx.post(f"{agent_actions._self_url()}/api/admin/seo-research/{int(client_id)}/work", params={"run": run_id},
                                    headers={"X-Admin-Key": key}, timeout=WORK_CALL_TIMEOUT_S)
                if answer.status_code == 200:
                    return
            except Exception as e:
                if type(e).__name__ in ("ReadTimeout", "RemoteProtocolError"):
                    return                                   # it arrived and is running in that request
        work(client_id, run_id)

    threading.Thread(target=call, name="seo-research-work", daemon=True).start()


def run(client_id: int, lang: str = None) -> dict:
    """What the owner's "run" does: open the run, hand it over, answer at once."""
    opened = start_run(client_id, lang)
    if opened["started"]:
        _hand_over(client_id, opened["run"]["id"])
    return opened


def audit_facts(client_id: int) -> tuple:
    """(what the stored audit may give this research, the state of that audit). A HELD audit is not truth: none of its
    position reads is used - not the positions, not the results pages, not who stood above. What it measured WITHOUT
    a results read (the crawl, the page checks, the phrases' Keyword Planner volumes) is still used, and said."""
    from core import seo_audit
    value = seo_audit.stored(client_id) or {}
    latest = value.get("latest") or {}
    if not latest:
        return {}, {"state": "none", "held": False}
    reason = seo_audit.held_reason(value)
    if not reason:
        return latest, {"state": "used", "held": False, "built_at": latest.get("built_at")}
    safe = {k: latest[k] for k in HELD_SAFE if k in latest}
    if isinstance(safe.get("technical"), dict):
        safe["technical"] = {k: v for k, v in safe["technical"].items() if k != "two_hosts"}
    return safe, {"state": "held", "held": True, "reason": reason, "built_at": latest.get("built_at"), "used": sorted(k for k in safe if k != "built_at"),
                  "not_used": ["positions", "page_one", "above", "backlinks", "technical.two_hosts"]}


def seen_in_results(client_id: int) -> list:
    """Domains that stood in the results pages we hold for this client (the stored audit, held or not, and the owner's
    comparison). CANDIDATES for the host list only: a visit decides whether one is the client's."""
    seen = set()
    try:
        from core import seo_audit
        seen.update(seo_audit._seen_domains(((seo_audit.stored(client_id) or {}).get("latest") or {}).get("positions")))
    except Exception:
        pass
    try:
        from core import serp_compare
        for entry in (serp_compare._load(client_id) or {}).get("phrases") or []:
            for read in entry.values():
                if isinstance(read, dict):
                    seen.update(i.get("domain") for i in read.get("items") or [] if isinstance(i, dict) and i.get("domain"))
    except Exception:
        pass
    return sorted(d for d in seen if d)


def client_hosts(client_id: int, domain: str, pages: list = None, seen: list = None) -> dict:
    """THE host list of a client, one rule for the audit, the comparison and the research: the main domain, the hosts
    we hold for its site and store, the hosts the crawl walked, and every host in a results page that carries its name."""
    return read_hosts(domain, _known_hosts(client_id), [p.get("url") for p in pages or []],
                      same_name(domain, sorted(set(seen or []) | set(seen_in_results(client_id)))))


def research(client_id: int, lang: str = None, run_id: str = None) -> dict:
    """The whole method for one client, from what is stored + Keyword Planner + the thinking calls. No paid search read.
    Stored as `proposed`; it becomes `ready` only when the reviewer signs it (core/seo_review). With `run_id` it stores
    where it stands after every stage (`_stage`)."""
    from core import seo_audit, seo_review
    from core.cost_tracker import cost_action
    started, lang = time.time(), lang or "he"
    audit, audit_state = audit_facts(client_id)
    before = stored(client_id) or {}
    domain = audit.get("domain") or seo_audit._domain(client_id)
    out = {"client_id": client_id, "language": lang, "domain": domain, "started_at": _now(), "method": "docs/SEO-METHOD.md",
           "audit_used": audit.get("built_at") if audit_state["state"] == "used" else NOT_MEASURED, "audit_state": audit_state}
    with cost_action("seo_research", f"seo-research-{client_id}-{run_id or int(started)}"):
        _stage(client_id, run_id, "asset")
        pages = ((audit.get("site_crawl") or {}).get("pages")) or []
        out["hosts"] = client_hosts(client_id, domain, pages)
        out["inventory"] = build_inventory(pages)
        out["capabilities"] = capabilities(_platform(client_id))
        _stage(client_id, run_id, "business", {"hosts": out["hosts"]})
        inputs = _business_inputs(client_id)
        stated = stated_lines(inputs.get("brand_brief"))
        from_talk = [line for line in characterization_lines(inputs.get("characterization")) if line not in stated]
        stated = (stated + from_talk)[:60]
        seen = sales_seen(inputs.get("store"), inputs.get("reported_sales"))
        business = _ask(BUSINESS_SYSTEM, {"language": lang, **inputs, "sales_seen": seen,
                                          "stated_by_owner": [{"line": n, "text": t} for n, t in enumerate(stated, 1)]}, client_id, 2800)
        out["business"] = {"picture": _text(business.get("picture"), 800), "sales_seen": seen, "stated_lines_read": len(stated),
                           "characterization_lines_read": len(from_talk),
                           "sources_read": sorted(k for k in inputs if k != "not_read"), "not_read": inputs["not_read"], "at": _now()}
        confirmed = {a["key"]: a for a in (before.get("audiences") or []) if a.get("status") == CONFIRMED}
        out["audiences"] = [({**a, "status": CONFIRMED, **{k: confirmed[a["key"]][k] for k in ("confirmed_by", "confirmed_at", "confirmed_at_israel")
                                                             if k in confirmed[a["key"]]}} if a["key"] in confirmed and a["status"] != STATED else a)
                            for a in clean_audiences(business, stated)]
        _stage(client_id, run_id, "demand_seeds", {"business": out["business"], "audiences": out["audiences"]})
        known = known_phrases(client_id, audit)
        asked = _ask(DEMAND_SYSTEM, {"language": lang, "audiences": out["audiences"], "catalog": (inputs.get("store") or {}).get("catalog"),
                                     "business": inputs.get("business"), "already_known_phrases": [k["phrase"] for k in known]}, client_id, 3500)
        by_audience = {}
        for item in asked.get("audiences") or []:
            if isinstance(item, dict) and any(a["key"] == item.get("key") for a in out["audiences"]):
                mine = []
                for seed in (item.get("seeds") or [])[:SEEDS_PER_AUDIENCE]:
                    text, kind = (_text(seed.get("seed"), 80), _text(seed.get("kind"), 20)) if isinstance(seed, dict) else (_text(seed, 80), "")
                    if text and text not in [m["seed"] for m in mine]:
                        mine.append({"seed": text, "kind": kind if kind in ("occasion", "recipient", "intent", "need", "product") else ""})
                by_audience[item["key"]] = {"intents": [_text(i, 90) for i in (item.get("intents") or [])[:4]],
                                            "seeds": [m["seed"] for m in mine], "seed_kinds": {m["seed"]: m["kind"] for m in mine}}
        out["demand_seeds"] = by_audience
        out["known_phrases"] = known
        carried = [c["phrase"] for c in ((before.get("demand") or {}).get("not_measured") or []) if c.get("origin") != "idea"][:MAX_CARRIED]
        _stage(client_id, run_id, "demand", {"demand_seeds": by_audience})
        out["demand"] = measure_demand(client_id, lang, [], known, {k: v["seeds"] for k, v in by_audience.items()}, carried)
        rows = out["demand"]["rows"]
        _stage(client_id, run_id, "topics", {"demand": {k: out["demand"][k] for k in ("planner_calls", "calls", "dropped", "not_measured")}})
        grouped = _ask(TOPICS_SYSTEM, {"audiences": [{"key": a["key"], "who": a["who"]} for a in out["audiences"]],
                                       "catalog": (inputs.get("store") or {}).get("catalog"),
                                       "phrases": [{"phrase": r["phrase"], "volume": r["volume"], **({"known": True} if r.get("known") else {})}
                                                   for r in rows]}, client_id, 5000) if rows else {}
        out["not_fitting"] = not_fitting(grouped, rows)
        in_rows = {seo_audit._norm(p) for r in rows for p in [r["phrase"]] + (r.get("variants") or [])}
        unmeasured_known = [c for c in out["demand"]["not_measured"] if c.get("known") and seo_audit._norm(c["phrase"]) not in in_rows]
        out["topics"] = clean_topics(grouped, rows, out["audiences"], out["not_fitting"], unmeasured_known)
        out["demand_by_audience"] = audience_demand(out["audiences"], out["demand"], out["topics"], by_audience)
        _stage(client_id, run_id, "arena_and_strategy", {"topics": [t["topic"] for t in out["topics"]]})
        held_why = (f"the stored audit is held ({audit_state.get('reason')}): its results pages are not read" if audit_state["held"]
                    else "no audit is stored" if audit_state["state"] == "none" else "")
        out["arena"] = {t["topic"]: ({"state": NOT_MEASURED, "why": held_why, "audit_held": audit_state["held"], "needs_phrase": t["lead"]}
                                     if held_why else read_arena(t, audit, out["hosts"])) for t in out["topics"]}
        out["strategy"] = build_strategy(out["topics"], out["arena"], out["inventory"], audit, out["capabilities"], out["audiences"],
                                         out["hosts"], audit_state)
    out["built_at"] = _now()
    out["built_at_israel"] = _israel(out["built_at"])
    out["seconds"] = round(time.time() - started, 1)
    _stage(client_id, run_id, "review")
    out["review"] = seo_review.review("strategy", client_id, research=out, audit=audit)
    out["status"] = "ready" if out["review"]["passed"] else "held_by_review"
    if run_id:
        now = stored(client_id) or {}
        current = now.get("run") or {}
        if current.get("id") != run_id:
            raise RunReplaced(run_id)
        at = _now()
        out["run"] = {**{k: v for k, v in current.items() if k != "partial"}, "state": "done", "stage": "done", "finished_at": at,
                      "finished_at_israel": _israel(at), "seconds": out["seconds"]}
    _store(client_id, out)
    return out


def dropped_report(client_id: int, ask: bool = False) -> dict:
    """READ ONLY, for the owner: what Keyword Planner did with every candidate of the stored run that is not in a
    topic. A run stored with its calls says it candidate by candidate. An older run did not keep that: then what the
    stored run CAN say is said, and `ask` asks Keyword Planner NOW for exactly those phrases (no money; it counts in
    the client's daily planner calls) and prints what comes back for each: a number, zero, a row without a number,
    no row, an error, or not sent because of our ceiling."""
    value = stored(client_id) or {}
    demand = value.get("demand") or {}
    listed = [dict(d, list="dropped") for d in demand.get("dropped") or []] + [dict(d, list="not_measured") for d in demand.get("not_measured") or []]
    kept_calls = "calls" in demand
    seeds = [s for v in (value.get("demand_seeds") or {}).values() for s in (v.get("seeds") or [])]
    unique = list(dict.fromkeys(seeds))
    out = {"client_id": client_id, "built_at_israel": value.get("built_at_israel"), "run_kept_per_candidate": kept_calls,
           "ideas_states": demand.get("ideas_states"), "volumes_state": demand.get("volumes_state"), "volumes_detail": demand.get("volumes_detail"),
           "planner_calls": demand.get("planner_calls"), "candidates": []}
    if not kept_calls:
        # the run of before 2026-12-05: seeds were handed to the ideas call ten at a time and the call takes five, so
        # half of every ten were never sent; and a phrase the ideas call gave no number for was never asked for by name
        sent = sum(min(IDEAS_SEEDS, len(unique[i:i + 10])) for i in range(0, len(unique), 10))
        out["old_run"] = {"seeds": len(unique), "seeds_sent_to_keyword_planner": sent, "seeds_never_sent": len(unique) - sent,
                          "why": "the code handed the ideas call ten seeds at a time and that call takes the first five; "
                                 "which seeds were cut cannot be told from the stored run (the stored order is not the order sent)",
                          "exact_read_of_dropped": "never made: only phrases that already had a number were read by name"}
    for item in listed:
        phrase = item.get("phrase")
        if kept_calls:
            said = item.get("planner") or ("number" if isinstance(item.get("volume"), int) else "not_asked")
        elif phrase in unique:
            said = "a seed: EITHER never sent (cut by our code) OR sent and returned without a count - the stored run cannot tell which"
        else:
            said = "an idea Keyword Planner returned itself, with no monthly count beside it; never asked for by name"
        out["candidates"].append({"phrase": phrase, "list": item["list"], "stored_run_says": said, "volume": item.get("volume"),
                                  "detail": item.get("detail") or item.get("why") or ""})
    if ask and listed:
        now = {}
        phrases = [c["phrase"] for c in out["candidates"] if c["phrase"]]
        for start in range(0, len(phrases), VOLUME_BATCH):
            chunk = phrases[start:start + VOLUME_BATCH]
            got = _exact_volumes(client_id, chunk)
            state = str(got.get("state") or "error")
            for phrase in chunk:
                row = (got.get("rows") or {}).get(phrase)
                now[phrase] = ({"returned": "a row with a number" if row["volume"] > 0 else "a row with zero", "volume": row["volume"]}
                               if isinstance(row, dict) and isinstance(row.get("volume"), int) else
                               {"returned": "a row with no number (null)"} if state == "answered" and phrase in (got.get("null_rows") or []) else
                               {"returned": "no row"} if state == "answered" else
                               {"returned": "not sent: our own daily ceiling stopped the call", "detail": _text(got.get("error"), 200)} if state == "not_sent" else
                               {"returned": f"error ({state})", "detail": _text(got.get("error"), 200)})
        at = _now()
        out["asked_now"] = {"at": at, "at_israel": _israel(at), "source": "keyword_planner, exact phrases, Israel, Hebrew"}
        for item in out["candidates"]:
            item["keyword_planner_now"] = now.get(item["phrase"])
    return out


QUESTION = {
    "he": "לפני שאני בונה את תוכנית הקידום: כך נראים הקונים שלכם לפי הנתונים, מהחזק לחלש. האם אלה באמת מי שקונים אצלכם?",
    "en": "Before I build the plan: this is who buys from you according to the data, strongest first. Is this really who buys from you?",
    "fr": "Avant de construire le plan : voici qui achète chez vous d'après les données, du plus net au moins net. Est-ce bien eux ?",
    "ar": "قبل أن أبني الخطة: هؤلاء هم من يشترون منكم بحسب البيانات، من الأقوى إلى الأضعف. هل هؤلاء فعلًا زبائنكم؟",
    "ru": "Прежде чем строить план: вот кто покупает у вас по данным, от самого явного. Это действительно ваши покупатели?",
}


def audiences_question(client_id: int, lang: str = "he") -> dict:
    """ONE question, not a form: the audiences in Uri's ranked order, each with its evidence and the monthly searches
    of its topics. {} when there is nothing reviewed to ask about."""
    value = stored(client_id)
    if value.get("status") != "ready" or not value.get("audiences"):
        return {}
    searches = {}
    for topic in value.get("topics") or []:
        searches[topic.get("audience")] = searches.get(topic.get("audience"), 0) + int(topic.get("volume") or 0)
    return {"question": QUESTION.get(lang, QUESTION["en"]),
            "audiences": [{"key": a["key"], "who": a["who"], "why": a["why"], "evidence": a["evidence"], "rank": a["rank"],
                           "monthly_searches": searches.get(a["key"]) or None, "status": a["status"]} for a in value["audiences"]]}


def confirm_audiences(client_id: int, confirmed: list, rejected: list = None, by: str = "client") -> dict:
    """The client's answer. A confirmed audience stops being a hypothesis; a rejected one is kept, marked, never used."""
    value = stored(client_id)
    if not value.get("audiences"):
        return {"success": False, "code": "nothing_to_confirm"}
    at = _now()
    for item in value["audiences"]:
        if item["key"] in (confirmed or []):
            item.update(status=CONFIRMED, confirmed_by=by, confirmed_at=at, confirmed_at_israel=_israel(at))
        elif item["key"] in (rejected or []):
            item.update(status="rejected", confirmed_by=by, confirmed_at=at, confirmed_at_israel=_israel(at))
    _store(client_id, value)
    return {"success": True, "confirmed": [a["key"] for a in value["audiences"] if a["status"] == CONFIRMED]}


def confirmed_audiences(client_id: int) -> list:
    """For the other agents (data crosses, roles do not): ONLY what the client confirmed. Never a hypothesis."""
    try:
        return [{"who": a["who"], "why": a["why"]} for a in stored(client_id).get("audiences") or [] if a.get("status") == CONFIRMED]
    except Exception:
        return []


def owner_view(client_id: int) -> dict:
    """What the owner approves before any audit is paid for: the picture, the audiences with their evidence, the topics
    with volume and intent, the phrase list in three groups, what was dropped, and the reviewer's word."""
    value = stored(client_id)
    if not value:
        return {}
    strategy = value.get("strategy") or {}
    by_topic = {t["topic"]: t for t in value.get("topics") or []}
    groups = {g: [{"topic": name, "lead": by_topic[name]["lead"], "volume": by_topic[name]["volume"], "intent": by_topic[name]["intent"],
                   "volume_state": by_topic[name].get("volume_state") or MEASURED, "known": bool(by_topic[name].get("known")),
                   "phrases": by_topic[name]["phrases"]} for name in names if name in by_topic]
              for g, names in (strategy.get("groups") or {}).items()}
    demand = value.get("demand") or {}
    return {"client_id": client_id, "status": value.get("status"), "built_at_israel": value.get("built_at_israel") or value.get("built_at"),
            "audit_used": value.get("audit_used"), "audit_state": value.get("audit_state"),
            "business": value.get("business"), "audiences": value.get("audiences"),
            "topics": [{k: t.get(k) for k in ("topic", "intent", "audience", "fit", "fit_reason", "volume", "volume_state", "known", "lead", "phrases")}
                       for t in value.get("topics") or []],
            "phrase_groups": groups, "groups_state": strategy.get("groups_state"),
            "known_phrases": value.get("known_phrases"), "demand_by_audience": value.get("demand_by_audience"),
            "dropped": demand.get("dropped"), "not_measured": demand.get("not_measured"), "not_fitting": value.get("not_fitting"),
            "planner_calls": demand.get("planner_calls"), "min_volume": demand.get("min_volume"),
            "merged_variants": demand.get("merged_variants"),
            "not_measured_arena": [name for name, a in (value.get("arena") or {}).items() if a.get("state") != MEASURED],
            "hosts": value.get("hosts"), "inventory_summary": {k: (value.get("inventory") or {}).get(k) for k in ("by_role", "cannibalisation", "state")},
            "capabilities": value.get("capabilities"), "plan_90_days": strategy.get("plan_90_days"), "plan_notes": strategy.get("plan_notes"),
            "internal": strategy.get("internal"), "review": value.get("review"), "seconds": value.get("seconds"),
            "run": {k: v for k, v in (value.get("run") or {}).items() if k != "partial"}}
