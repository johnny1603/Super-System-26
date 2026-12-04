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
MAX_AUDIENCES = 6
SEEDS_PER_AUDIENCE = 8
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

    def business():
        from core import organic_plan
        return organic_plan._business(client_id)

    def channels():
        from agents.client_agent import get_accounts
        return sorted({a.get("platform") for a in get_accounts(client_id) or [] if a.get("status") == "active" and a.get("platform")})

    for name, read in (("business", business), ("store", store), ("client_file", knowledge), ("brand_brief", brief), ("channels", channels)):
        take(name, read)
    out["not_read"] = missing
    return out


BUSINESS_SYSTEM = f"""You are a senior SEO strategist studying ONE business before any keyword work. You are given what we hold:
its catalogue and categories, AGGREGATES of its real orders (what sold, when, order sizes, peak days), its client file,
its brand brief and its connected channels. Some sources may be missing (not_read): work from what is there and say so.

Produce:
1. picture: at most 90 words - what the business sells, to whom it visibly sells, what the order data shows.
2. audiences: up to {MAX_AUDIENCES} audience HYPOTHESES, ranked by how strongly the DATA supports them (rank 1 = strongest).
   Think like a professional: who buys and why - for themselves or as a gift, for which occasions (look at peak days
   and months against the calendar), which communities or fandoms the products speak to, repeat or bulk buyers,
   businesses buying for staff or customers, and any other pattern the data shows.
   Each: key (short latin slug), who (at most 12 words), why (at most 18 words: why they buy THIS business's products),
   evidence (ONE line quoting the data that supports it: a product name, a count, a date, a share), strength
   (strong | some | weak). An audience with no line of evidence in the data is not listed.
Never invent a product, a number or a date. Never use knowledge of the business that is not in the data.
Write who / why / picture in the language given as `language`; evidence may quote the data as it is.
Return JSON only: {{"picture": "", "audiences": [{{"key": "", "who": "", "why": "", "evidence": "", "strength": ""}}]}}"""

DEMAND_SYSTEM = f"""You are a senior SEO strategist. For each audience of ONE business, list how THAT audience searches Google
in Israel, in Hebrew, BEYOND the product's name: the need, the occasion, the recipient, the comparison, the question.
Per audience: intents (up to 4, each at most 10 words: what they are trying to do) and seeds (up to {SEEDS_PER_AUDIENCE}
search phrases, 1-5 words, the way people type). Seeds must be things this business's catalogue can answer.
No competitor brand names. No phrase that only restates one product's exact name.
Return JSON only: {{"audiences": [{{"key": "", "intents": [""], "seeds": [""]}}]}}"""

TOPICS_SYSTEM = f"""You are a senior SEO strategist. Group the measured search phrases of ONE business into TOPICS: phrases that
one page could answer belong to one topic. At most {MAX_TOPICS} topics. Use ONLY the phrases given, each in exactly one topic.
Per topic: topic (at most 6 words, the language of the phrases), intent - exactly one of buy | compare | learn | brand
(brand = looking for one specific brand or shop), audience (the key of the audience it serves best, from the list given,
or "" when none), fit (high | medium | low: how directly the catalogue answers it), phrases (the phrases, as given).
Return JSON only: {{"topics": [{{"topic": "", "intent": "", "audience": "", "fit": "", "phrases": [""]}}]}}"""


def _ask(system: str, payload: dict, client_id: int, max_tokens: int) -> dict:
    """ONE thinking call, on the top model, metered under the client. The seam the tests replace."""
    from core import claude_json
    from core.model_routing import TIER_MODELS
    return claude_json.safe_claude_json_call(system, json.dumps(payload, ensure_ascii=False, default=str), max_tokens=max_tokens,
                                             model=TIER_MODELS["heavy"], client_id=client_id, cost_category="claude_seo_report") or {}


def _text(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def clean_audiences(raw: dict) -> list:
    """Ranked hypotheses. One without a line of evidence is dropped: a hypothesis is a claim about data, not a guess."""
    out, seen = [], set()
    for item in (raw or {}).get("audiences") or []:
        if not isinstance(item, dict):
            continue
        key = re.sub(r"[^a-z0-9_]+", "_", str(item.get("key") or "").lower()).strip("_")[:40]
        evidence = _text(item.get("evidence"), 220)
        if not key or key in seen or not evidence or not _text(item.get("who"), 120):
            continue
        seen.add(key)
        out.append({"key": key, "who": _text(item["who"], 120), "why": _text(item.get("why"), 180), "evidence": evidence,
                    "strength": item.get("strength") if item.get("strength") in ("strong", "some", "weak") else "some",
                    "status": HYPOTHESIS})
    out = out[:MAX_AUDIENCES]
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


def measure_demand(client_id: int, lang: str, seeds: list) -> dict:
    """Seeds -> Google's own ideas -> the 12 monthly values and the paid click range for what is kept."""
    from core import seo_audit
    at, ideas, states = _now(), {}, []
    for start in range(0, len(seeds), 10):
        got = _ideas(client_id, seeds[start:start + 10])
        states.append(got.get("state"))
        for idea in got.get("ideas") or []:
            phrase = _text(idea.get("keyword"), 80)
            if phrase and phrase not in ideas:
                ideas[phrase] = idea.get("monthly_searches")
    for seed in seeds:
        ideas.setdefault(seed, None)
    measured = sorted((p for p, v in ideas.items() if isinstance(v, int) and v > 0), key=lambda p: -ideas[p])[:150]
    detail, vol_state, vol_detail, source, _ = seo_audit._volumes(client_id, lang, measured) if measured else ({}, NOT_MEASURED, "", "keyword_planner", {})
    rows, dropped = [], []
    for phrase, volume in ideas.items():
        row = detail.get(seo_audit._norm(phrase)) or {}
        volume = row.get("volume") if isinstance(row.get("volume"), int) else volume
        if not isinstance(volume, int) or volume <= 0:
            dropped.append({"phrase": phrase, "why": "no measured monthly volume"})
            continue
        rows.append({"phrase": phrase, "volume": volume, "monthly": row.get("monthly") or [], "low_bid": row.get("low_bid"),
                     "high_bid": row.get("high_bid"), "state": MEASURED, "source": "keyword_planner", "at": at, "at_israel": _israel(at)})
    before = len(rows)
    rows = merge_variants(sorted(rows, key=lambda r: -r["volume"]))
    return {"state": MEASURED if rows else NOT_MEASURED, "source": "keyword_planner", "at": at, "at_israel": _israel(at),
            "market": "Israel, Hebrew, Google Search", "ideas_states": sorted({str(s) for s in states}),
            "volumes_state": vol_state, "volumes_detail": vol_detail, "rows": rows, "dropped": dropped,
            "merged_variants": before - len(rows)}


def clean_topics(raw: dict, rows: list, audiences: list) -> list:
    """Topics as the model grouped them, held to the measured phrases: one phrase, one topic; an unknown phrase is ignored;
    a phrase the model left out becomes a topic of its own (nothing measured disappears)."""
    by_phrase = {r["phrase"]: r for r in rows}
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
                       "fit": item.get("fit") if item.get("fit") in ("high", "medium", "low") else "medium", "phrases": phrases})
    for phrase in by_phrase:
        if phrase not in used:
            topics.append({"topic": phrase, "intent": "learn", "audience": "", "fit": "medium", "phrases": [phrase], "grouped_by": "code"})
    for topic in topics:
        ranked = sorted(topic["phrases"], key=lambda p: -by_phrase[p]["volume"])
        topic["phrases"], topic["lead"] = ranked, ranked[0]
        topic["volume"] = sum(by_phrase[p]["volume"] for p in ranked)
    return sorted(topics, key=lambda t: -t["volume"])[:MAX_TOPICS]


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


def build_strategy(topics: list, arenas: dict, inventory: dict, audit: dict, caps: dict, audiences: list) -> dict:
    rank_of = {a["key"]: a["rank"] for a in audiences or []}
    rows = []
    for topic in topics:
        arena = arenas.get(topic["topic"]) or {}
        position = arena.get("client_position")
        group = ("defend" if isinstance(position, int) and position <= DEFEND_TO else
                 "quick_wins" if isinstance(position, int) and position <= QUICK_TO else "new_territory")
        hard = (arena.get("difficulty") or {}).get("score")
        value = topic["volume"] * INTENT_WEIGHT[topic["intent"]] * FIT_WEIGHT[topic["fit"]] * (1.15 if rank_of.get(topic["audience"]) == 1 else 1)
        effort = (hard or 3) * (1.5 if group == "new_territory" else 1)
        page = responsible_page(topic, arena, inventory, audit)
        rows.append({"topic": topic["topic"], "lead": topic["lead"], "group": group, "volume": topic["volume"], "intent": topic["intent"],
                     "audience": topic["audience"], "position": position if position is not None else NOT_MEASURED,
                     "difficulty": hard if hard is not None else NOT_MEASURED, "priority": round(value / effort, 1),
                     "priority_basis": "volume x buying intent x fit, divided by difficulty (new territory x1.5 effort); "
                                       "profitability is not in it: not known", "page": page,
                     "who_does": who_does(page["action"], caps)})
    rows.sort(key=lambda r: -r["priority"])
    plan, order = [], 0
    # FIRST: another host of the client standing above its main domain. Nothing else is worth doing before it.
    technical = (audit or {}).get("technical")
    two = (technical.get("two_hosts") if isinstance(technical, dict) else None) or {}
    for host in sorted({o["host"] for o in two.get("outranks_main") or []}):
        over = [o for o in two["outranks_main"] if o["host"] == host]
        order += 1
        plan.append({"order": order, "weeks": "1", "action": "redirect_host", "priority": "top",
                     "what": f"redirect {host} to the main domain: it stands above the main domain for {len(over)} phrase(s)",
                     "evidence": over, "who_does": who_does("redirect_host", caps)})
    for clash in (inventory or {}).get("cannibalisation") or []:
        order += 1
        plan.append({"order": order, "weeks": "1-2", "action": "fix_cannibalisation", "what": f"decide the one page for \"{clash['topic']}\"",
                     "pages": [p["url"] for p in clash["pages"]], "who_does": who_does("fix_cannibalisation", caps)})
    for weeks, group in (("1-4", "defend"), ("2-8", "quick_wins"), ("6-13", "new_territory")):
        for row in [r for r in rows if r["group"] == group][:6 if group != "new_territory" else 4]:
            order += 1
            plan.append({"order": order, "weeks": weeks, "action": row["page"]["action"], "topic": row["topic"],
                         "what": (f"strengthen {row['page']['url']}" if row["page"]["action"] == "strengthen_page"
                                  else f"build a new {row['page']['page_type']} page"), "who_does": row["who_does"]})
    goals = []
    for row in rows:
        if row["group"] == "quick_wins" and isinstance(row["position"], int):
            aim = max(3, row["position"] - max(2, row["position"] // 3))
            goals.append({"topic": row["topic"], "from": row["position"], "internal_target": aim,
                          "with_buffer": min(row["position"], round(aim * (1 + INTERNAL_BUFFER))), "basis": "a third of the way up from a measured position"})
        elif row["group"] == "defend":
            goals.append({"topic": row["topic"], "from": row["position"], "internal_target": row["position"], "with_buffer": DEFEND_TO,
                          "basis": "hold the measured position"})
    return {"map": rows, "plan_90_days": plan,
            "groups": {g: [r["topic"] for r in rows if r["group"] == g] for g in ("defend", "quick_wins", "new_territory")},
            # INTERNAL: a proposal for the owner. No client view reads this key; the buffer never leaves it.
            "internal": {"goals_3_months": goals, "buffer": INTERNAL_BUFFER, "for": "owner_only"}}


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


def research(client_id: int, lang: str = None) -> dict:
    """The whole method for one client, from what is stored + Keyword Planner + the thinking calls. No paid search read.
    Stored as `proposed`; it becomes `ready` only when the reviewer signs it (core/seo_review)."""
    from core import seo_audit, seo_review
    from core.cost_tracker import cost_action
    started, lang = time.time(), lang or "he"
    stored_audit = seo_audit.stored(client_id) or {}
    # a HELD audit (measurement unreliable) is not read: the arena then says "not measured" by name
    audit = {} if seo_audit.held_reason(stored_audit) else (stored_audit.get("latest") or {})
    domain = audit.get("domain") or seo_audit._domain(client_id)
    out = {"client_id": client_id, "language": lang, "domain": domain, "started_at": _now(), "method": "docs/SEO-METHOD.md",
           "audit_used": audit.get("built_at") or NOT_MEASURED}
    with cost_action("seo_research", f"seo-research-{client_id}"):
        pages = ((audit.get("site_crawl") or {}).get("pages")) or []
        out["hosts"] = read_hosts(domain, _known_hosts(client_id), [p.get("url") for p in pages])
        out["inventory"] = build_inventory(pages)
        out["capabilities"] = capabilities(_platform(client_id))
        inputs = _business_inputs(client_id)
        business = _ask(BUSINESS_SYSTEM, {"language": lang, **inputs}, client_id, 2500)
        out["business"] = {"picture": _text(business.get("picture"), 700), "sources_read": sorted(k for k in inputs if k != "not_read"),
                           "not_read": inputs["not_read"], "at": _now()}
        confirmed = {a["key"]: a for a in (stored(client_id).get("audiences") or []) if a.get("status") == CONFIRMED}
        out["audiences"] = [confirmed.get(a["key"], a) for a in clean_audiences(business)]
        asked = _ask(DEMAND_SYSTEM, {"language": lang, "audiences": out["audiences"], "catalog": (inputs.get("store") or {}).get("catalog"),
                                     "business": inputs.get("business")}, client_id, 2500)
        seeds, by_audience = [], {}
        for item in asked.get("audiences") or []:
            if isinstance(item, dict) and any(a["key"] == item.get("key") for a in out["audiences"]):
                mine = [_text(s, 80) for s in (item.get("seeds") or [])[:SEEDS_PER_AUDIENCE] if _text(s, 80)]
                by_audience[item["key"]] = {"intents": [_text(i, 90) for i in (item.get("intents") or [])[:4]], "seeds": mine}
                seeds += mine
        out["demand_seeds"] = by_audience
        out["demand"] = measure_demand(client_id, lang, list(dict.fromkeys(seeds)))
        rows = out["demand"]["rows"]
        grouped = _ask(TOPICS_SYSTEM, {"audiences": [{"key": a["key"], "who": a["who"]} for a in out["audiences"]],
                                       "phrases": [{"phrase": r["phrase"], "volume": r["volume"]} for r in rows]}, client_id, 4000) if rows else {}
        out["topics"] = clean_topics(grouped, rows, out["audiences"])
        out["arena"] = {t["topic"]: read_arena(t, audit, out["hosts"]) for t in out["topics"]}
        out["strategy"] = build_strategy(out["topics"], out["arena"], out["inventory"], audit, out["capabilities"], out["audiences"])
    out["built_at"] = _now()
    out["built_at_israel"] = _israel(out["built_at"])
    out["seconds"] = round(time.time() - started, 1)
    out["review"] = seo_review.review("strategy", client_id, research=out, audit=audit)
    out["status"] = "ready" if out["review"]["passed"] else "held_by_review"
    _store(client_id, out)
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
    """What the owner approves before any audit is paid for: the picture, the hypotheses with their evidence, the topics
    with volume and intent, the phrase list in three groups, what was dropped, and the reviewer's word."""
    value = stored(client_id)
    if not value:
        return {}
    strategy = value.get("strategy") or {}
    by_topic = {t["topic"]: t for t in value.get("topics") or []}
    groups = {g: [{"topic": name, "lead": by_topic[name]["lead"], "volume": by_topic[name]["volume"], "intent": by_topic[name]["intent"],
                   "phrases": by_topic[name]["phrases"]} for name in names if name in by_topic]
              for g, names in (strategy.get("groups") or {}).items()}
    return {"client_id": client_id, "status": value.get("status"), "built_at_israel": value.get("built_at_israel") or value.get("built_at"),
            "audit_used": value.get("audit_used"), "business": value.get("business"), "audiences": value.get("audiences"),
            "topics": [{k: t[k] for k in ("topic", "intent", "audience", "fit", "volume", "lead", "phrases")} for t in value.get("topics") or []],
            "phrase_groups": groups, "dropped": (value.get("demand") or {}).get("dropped"),
            "merged_variants": (value.get("demand") or {}).get("merged_variants"),
            "not_measured_arena": [name for name, a in (value.get("arena") or {}).items() if a.get("state") != MEASURED],
            "hosts": value.get("hosts"), "inventory_summary": {k: (value.get("inventory") or {}).get(k) for k in ("by_role", "cannibalisation", "state")},
            "capabilities": value.get("capabilities"), "plan_90_days": strategy.get("plan_90_days"),
            "internal": strategy.get("internal"), "review": value.get("review"), "seconds": value.get("seconds")}
