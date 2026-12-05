"""Uri's method for a client who has NO SITE, or a site too new to be measured (docs/SEO-METHOD.md, "The four starting
points"). The existing method (core/seo_method) assumes a site: positions, a crawl, orders, links. This module makes
the method whole for any starting point:

    A  no site                          the track below: the market is mapped and the site is PLANNED
    B  a site the system can write to   the existing method, unchanged
    C  a site the system cannot write   measured by the existing method; execution = an instruction document per page
    D  a site that exists but is new    researched and planned as A, measured as B
    unknown                             Uri asks ONE plain question in the chat (a rule; his prompts are not wired)

The state is DECIDED BY THE SYSTEM from what it knows, stored with its evidence, and re-checked on every run.

Stages of the track (A and D): the characterization gate -> the presence inventory -> audiences and demand (with the
owner's areas) -> the arena read for a newcomer -> what the competitors built -> the field picture -> the build plan
(page map, waves, linking skeleton) -> the strategy sized to the package -> goals a new site may have -> the reviewer.

RULES THAT STAND HERE
- Read only. Nothing is published, nothing changes on any site, nothing is said to a client.
- A paid read (a results page, link counts, a crawl) goes through core/dataforseo_connector: behind the owner's switch
  and the ceilings. Not sent = NOT MEASURED, said by name. Not measured is never zero.
- Every results page is read with the poisoned-results protection and passes seo_audit.suspect_reason; a suspect page
  is kept and never used.
- No position of the client is ever written in this track: there is no site to stand anywhere.
- A price is never Uri's. A site is never promised to a client whose package does not cover one.
- `internal` keys are the owner's: no client view reads them.

Stores: `seo_newsite:<client_id>` (the track) and `seo_newsite_dry:<client_id>` (the owner's dry run "as new").
Nothing here has run against production.
"""
import re
import statistics
import time
from datetime import datetime, timezone

SERVICE_NAME = "seo_newsite"
PREFIX = "seo_newsite:"
DRY_PREFIX = "seo_newsite_dry:"
MEASURED, NOT_MEASURED = "measured", "not_measured"
NO_SITE, WRITABLE, NOT_WRITABLE, NEW_SITE, UNKNOWN = "A", "B", "C", "D", "unknown"
TRACK_STATES = (NO_SITE, NEW_SITE)
NEW_SITE_TOP = 30                 # D: no measured ranking inside this for any phrase
ONLINE_STORE, SERVICE_PROVIDER, LOCAL_BUSINESS = "online_store", "service_provider", "local_business"
CHARACTERIZATION = ("what_is_sold", "to_whom", "area_served", "price_range", "different", "competitors_named")
# THE OWNER'S RULING (2026-12-05): the research STARTS on the first three. The other three help: when one is missing the
# research runs, lists it as missing, and it is asked for later (Uri finds comparable competitors himself in the arena).
REQUIRED = CHARACTERIZATION[:3]
HELPFUL = CHARACTERIZATION[3:]
MAX_ARENA_READS = 12              # live results pages one run may ask for (the leading phrase of the biggest topics)
COMPETITOR_SITES = 3              # comparable sites whose structure is read
COMPETITOR_CRAWL_PAGES = 50       # the cap of ONE competitor crawl (also its spending cap); a run may pass another
CRAWL_WAIT_SECONDS = 150          # a run waits this long for its crawls; one not finished is read by the next run
AREA_SEEDS = 3                    # seeds of an audience that are also asked with each area name
MAX_AREAS = 8
MAX_AREA_PHRASES = 40
STRONG_LINKS, WEAK_LINKS = 100, 15     # OUR thresholds on the median linking sites of the top comparable results
LAUNCH_PAGES = 6                  # topic pages in the launch set
LOCAL_TYPES = ("local_pack", "map")                      # the vendor's element types for a local results block
PROFILE_TYPES = ("knowledge_graph", "local_pack", "map")    # where a business profile shows in a brand-name read
SOCIAL_PLATFORMS = ("meta", "facebook", "instagram", "tiktok", "youtube", "linkedin", "pinterest")
GOAL_KINDS = ("site_live", "pages_indexed", "brand_first", "first_appearances", "top_30")
FIRST_PAGE = 10
LOW_ENTRY = 2                     # entry difficulty at or under this = a specific, winnable topic
INTERNAL_TOP = 20                 # the internal aim behind a "top 30" goal - never shown to a client
RUN_STALE_MINUTES = 20
WORK_CALL_TIMEOUT_S = 330
PRICE = re.compile(r"[₪$€£]|\b\d[\d,.]*\s*(ש\"?ח|שקל|שקלים|nis|ils|usd|eur|dollars?|euros?|шек|руб|شيكل)\b", re.IGNORECASE)
URL_IN_TEXT = re.compile(r"\b((?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s,;]*)?)", re.IGNORECASE)
SCHEMA_BY_TYPE = {"category": "CollectionPage", "product": "Product", "service": "Service", "local": "LocalBusiness",
                  "guide": "Article", "comparison": "Article"}
NEEDS_BY_TYPE = {"category": ["photos of the products", "prices"], "product": ["photos of the product", "price"],
                 "service": ["prices or a price range", "examples of work", "texts only the owner has (how the service is given)"],
                 "local": ["the service areas, confirmed", "address and opening hours", "photos of the place or of the work"],
                 "guide": ["details only the owner knows on this subject"], "comparison": ["what the owner offers against the alternatives"]}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _israel(at: str) -> str:
    from core import seo_audit
    return seo_audit.israel_time(at)


def _text(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _flat(text) -> str:
    return " ".join(str(text or "").lower().split())


def fig(state: str, value=None, source: str = "", at: str = "", **extra) -> dict:
    from core import seo_method
    return seo_method.fig(state, value, source, at, **extra)


# ─── The store ───────────────────────────────────────────────────────────────

def _db():
    from agents.client_agent import _db as db
    return db()


def _key(client_id: int, as_new: bool = False) -> str:
    return f"{DRY_PREFIX if as_new else PREFIX}{int(client_id)}"


def stored(client_id: int, as_new: bool = False) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", _key(client_id, as_new)).limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _store(client_id: int, value: dict, as_new: bool = False):
    _db().table("app_settings").upsert({"key": _key(client_id, as_new), "value": value, "updated_at": _now()}, on_conflict="key").execute()


# ─── Item 1: the starting point, decided by the system ───────────────────────

def _accounts(client_id: int) -> list:
    from agents.client_agent import get_accounts
    return get_accounts(client_id) or []


def _detect(url: str) -> dict:
    """A real fetch of the address, anonymous and read-only. The seam the tests replace."""
    from core import wordpress_service
    return wordpress_service.detect_wordpress(url)


def _audit_value(client_id: int) -> dict:
    from core import seo_audit
    return seo_audit.stored(client_id) or {}


def _package_new_site(client_id: int) -> bool:
    from agents import website_agent
    return bool(website_agent._package_includes_hosting(client_id))


def named_address(inputs: dict) -> str:
    """A site address the client NAMED in the sales chat, when one stands there. Social profiles are not a site."""
    from core import seo_method
    told = (((inputs or {}).get("client_file") or {}).get("business") or {}).get("what_they_told_us_in_the_sales_chat") or {}
    for value in told.values():
        for match in URL_IN_TEXT.findall(str(value or "")):
            host = seo_method.host_of(match)
            if "." in host and "@" not in match and seo_method.result_kind(host) == "site":
                return match if "://" in match else "https://" + match
    return ""


def audit_newness(value: dict) -> dict:
    """What the stored audit says about how NEW the site is. A held audit is not truth and says nothing."""
    from core import seo_audit
    latest = (value or {}).get("latest") or {}
    if not latest:
        return {"new": None, "why": "no audit is stored: whether the site ranks is not measured"}
    held = seo_audit.held_reason(value)
    if held:
        return {"new": None, "why": f"the stored audit is held ({held}): its position reads are not used"}
    at = latest.get("built_at") or ""
    crawl = latest.get("site_crawl") or {}
    if crawl.get("state") == MEASURED and not (crawl.get("pages") or []):
        return {"new": True, "why": "the crawl of the site found no page", "at": at}
    found, read = [], 0
    for row in latest.get("positions") or []:
        place = row.get("position") if row.get("state") == "ranking" else ((row.get("approximate") or {}).get("position")
                                                                           if row.get("state") == seo_audit.APPROXIMATE else None)
        if row.get("state") in ("ranking", "not_ranking", seo_audit.APPROXIMATE):
            read += 1
        if isinstance(place, int) and place <= NEW_SITE_TOP:
            found.append({"phrase": row.get("phrase"), "position": place})
    if not read:
        return {"new": None, "why": "the stored audit decided no position: whether the site ranks is not measured", "at": at}
    if found:
        return {"new": False, "why": f"the audit found the site inside the first {NEW_SITE_TOP} for {len(found)} of {read} phrase(s)", "at": at}
    return {"new": True, "why": f"no measured ranking inside the first {NEW_SITE_TOP} for any of the {read} phrase(s) the audit read", "at": at}


def site_facts(client_id: int, inputs: dict = None, as_new: bool = False, answer: dict = None) -> dict:
    """Everything the classification stands on. Each source alone: one that failed is said, never guessed."""
    if as_new:
        return {"as_new": True}
    facts, failed = {"site_answer": answer or {}}, []
    try:
        accounts = _accounts(client_id)
        site = next((a for a in accounts if a.get("platform") == "wordpress" and a.get("status") == "active" and a.get("account_id")), None)
        other = next((a for a in accounts if a.get("platform") in ("woocommerce", "store", "wordpress") and a.get("account_id")), None)
        if site:
            facts["connected"] = {"platform": "wordpress", "url": site["account_id"], "writable": True}
        elif other:
            facts["connected"] = {"platform": other.get("platform"), "url": other["account_id"], "writable": False,
                                  "status": other.get("status") or ""}
    except Exception as e:
        failed.append(f"connected accounts ({type(e).__name__})")
    facts["named"] = named_address(inputs)
    address = (facts.get("connected") or {}).get("url") or (facts["site_answer"].get("address") or "") or facts["named"]
    facts["address"] = address
    if address:
        try:
            got = _detect(address)
            facts["fetch"] = {k: got.get(k) for k in ("reachable", "is_wordpress", "confidence", "site_title")}
        except Exception as e:
            failed.append(f"fetch of {address} ({type(e).__name__})")
    else:
        try:
            facts["package_new_site"] = _package_new_site(client_id)
        except Exception as e:
            failed.append(f"package ({type(e).__name__})")
    try:
        facts["audit"] = audit_newness(_audit_value(client_id))
    except Exception as e:
        failed.append(f"stored audit ({type(e).__name__})")
    facts["not_read"] = failed
    return facts


def classify_state(facts: dict) -> dict:
    """A / B / C / D / unknown with the evidence, from `site_facts`. Never asked of the client as a form."""
    at = _now()

    def out(state, *evidence, **more):
        return {"state": state, "evidence": [e for e in evidence if e], "at": at, "at_israel": _israel(at), **more}

    facts = facts or {}
    if facts.get("as_new"):
        return out(NO_SITE, "DRY RUN: the client is treated as having no site; its site, its positions and its orders are ignored", dry=True)
    answer, connected, address = facts.get("site_answer") or {}, facts.get("connected") or {}, facts.get("address") or ""
    failed = "; ".join(facts.get("not_read") or [])
    if not address:
        if answer.get("has_site") is False:
            return out(NO_SITE, f"the client said there is no site (recorded {answer.get('at') or ''} by {answer.get('by') or 'the chat'})")
        if facts.get("package_new_site"):
            return out(NO_SITE, "the purchased package holds the new-site line", "no site is connected and no address is named in the client file")
        return out(UNKNOWN, "no site is connected, the client file names no address, and nobody said there is none",
                   failed and f"not read: {failed}", question="site_address")
    fetch = facts.get("fetch") or {}
    writable = bool(connected.get("writable"))
    where = ("connected" if connected else "named by the client" if answer.get("address") else "named in the sales chat")
    if not writable and not fetch.get("reachable"):
        return out(UNKNOWN, f"the address {address} ({where}) could not be loaded: that is not the same as no site",
                   failed and f"not read: {failed}", question="site_address", address=address)
    platform = ("WordPress, connected with write access" if writable else
                "WordPress, not connected: the system holds no write access" if fetch.get("is_wordpress") else
                "another platform or one that could not be identified: the system has no write path")
    newness = facts.get("audit") or {"new": None, "why": "the stored audit was not read"}
    base = (f"a site answers at {address} ({where})" if fetch.get("reachable") else f"a site is connected at {address}", platform, newness["why"])
    if newness.get("new") is True:
        return out(NEW_SITE, *base, address=address, writable=writable)
    return out(WRITABLE if writable else NOT_WRITABLE, *base, address=address, writable=writable,
               **({"newness": NOT_MEASURED} if newness.get("new") is None else {}))


def business_type(inputs: dict, characterization: dict = None) -> dict:
    """Online store / local business that serves named places, from what the client file SHOWS. What decided it is
    said. A TYPE IS NEVER INFERRED FROM ABSENCE: no store connected and no place named = unknown, not a service
    provider. `inputs` is the REAL client file, in a dry run too (the dry run ignores the site, never the business)."""
    inputs, character = inputs or {}, characterization or {}
    fields, channels = character.get("fields") or {}, inputs.get("channels") or []
    if inputs.get("store") or any(c in ("woocommerce", "store") for c in channels):
        return {"type": ONLINE_STORE, "basis": "measured", "evidence": "a store is connected"}
    if fields.get("area_served") and character.get("areas"):
        return {"type": LOCAL_BUSINESS, "basis": "stated_by_owner", "evidence": fields["area_served"]["quote"]}
    return {"type": UNKNOWN, "basis": "",
            "evidence": "nothing in the client file shows the type: no store is connected and the owner named no place served. "
                        "Absence is not evidence, so no type is assumed"}


def record_site_answer(client_id: int, has_site: bool, address: str = "", by: str = "chat") -> dict:
    """What the client answered to Uri's ONE question. Stored with the track; the next run classifies from it."""
    value = stored(client_id)
    value["site_answer"] = {"has_site": bool(has_site), "address": _text(address, 200) if has_site else "", "by": by, "at": _now()}
    _store(client_id, value)
    return value["site_answer"]


# ─── Item 2: the characterization is the gate ────────────────────────────────

CONFIRMED_SOURCE = "characterization field, our finding which the owner confirmed"
CHARACTERIZATION_SYSTEM = """You read the client file of ONE business and find where the OWNER stated six things. You are given numbered
passages (each with its source). For each field return the passage number, a VERBATIM quote from that passage (copied
character by character, at most 200 characters) and a short value in English. A field the owner did not state is left
out: never infer one, never fill one from general knowledge.
Fields: what_is_sold (the products or services), to_whom (who buys), area_served (where the business serves or ships
to, as the owner said it: named places, or a statement such as "we ship to the whole country" - both are an answer),
price_range (a price or a range the owner gave), different (what makes the business different, in the owner's words).
For area_served also return `areas`: the place names exactly as written in the quote (none when the owner named no
place, as in "the whole country").
Return JSON only: {"fields": {"what_is_sold": {"passage": 1, "quote": "", "value": ""}}, "areas": [""]}"""


def passages(inputs: dict) -> list:
    """The client file as numbered passages: what the client said in the sales chat, what the account manager's
    interview kept in their words, and the lines the owner stated in the brand brief."""
    from core import seo_method
    file, out = (inputs or {}).get("client_file") or {}, []
    business = file.get("business") or {}
    if business.get("summary"):
        out.append(("sales proposal summary (written by us from the sales chat)", business["summary"]))
    for key, value in (business.get("what_they_told_us_in_the_sales_chat") or {}).items():
        if "budget" not in str(key).lower():
            out.append((f"sales chat: {key}", value))
    for key, value in (file.get("in_their_words") or {}).items():
        out.append((f"interview note: {key}", value))
    for key, value in (file.get("characterization") or {}).items():
        out.append((f"characterization field, the owner's own words: {key}", value))
    for key, value in (file.get("characterization_confirmed") or {}).items():
        out.append((f"{CONFIRMED_SOURCE}: {key}", value))
    for line in seo_method.stated_lines((inputs or {}).get("brand_brief")):
        out.append(("brand brief, stated by the owner", line))
    return [{"n": n, "source": source, "text": _text(text, 900)} for n, (source, text) in enumerate(out, 1) if _text(text, 900)]


def _named_competitors(client_id: int) -> list:
    """The competitors the OWNER named (never research of ours). The seam the tests replace."""
    from core import seo_audit
    return seo_audit._believed(client_id) or []


def clean_characterization(raw: dict, given: list, competitors: list = None) -> dict:
    """The six fields, each held to the owner's own words: a field stays only when its quote stands, verbatim, in the
    passage it names. A summary WE wrote is not the owner's statement."""
    by_n, fields = {p["n"]: p for p in given or []}, {}
    for name in CHARACTERIZATION[:-1]:
        item = ((raw or {}).get("fields") or {}).get(name)
        if not isinstance(item, dict):
            continue
        passage, quote = by_n.get(item.get("passage")), _text(item.get("quote"), 200)
        if not passage or len(quote) < 3 or _flat(quote) not in _flat(passage["text"]) or passage["source"].startswith("sales proposal summary"):
            continue
        fields[name] = {"value": _text(item.get("value"), 200) or quote, "quote": quote, "source": passage["source"],
                        # a finding of ours the owner confirmed counts as stated, and is marked for what it is
                        "basis": "confirmed_by_owner" if passage["source"].startswith(CONFIRMED_SOURCE) else "stated_by_owner"}
    named = [{"name": _text(c.get("name"), 80), "domain": _text(c.get("domain"), 120)} for c in competitors or []
             if isinstance(c, dict) and (c.get("name") or c.get("domain"))]
    if named:
        fields["competitors_named"] = {"value": named, "quote": ", ".join(c["name"] or c["domain"] for c in named)[:200],
                                       "source": "named by the owner (interview / client file)", "basis": "stated_by_owner"}
    areas = []
    if fields.get("area_served"):
        for area in (raw or {}).get("areas") or []:
            area = _text(area, 40)
            if area and _flat(area) in _flat(fields["area_served"]["quote"]) and area not in areas:
                areas.append(area)
    missing = [name for name in CHARACTERIZATION if name not in fields]
    required = [name for name in missing if name in REQUIRED]
    return {"fields": fields, "areas": areas[:MAX_AREAS], "missing": missing, "missing_required": required,
            "missing_helpful": [name for name in missing if name in HELPFUL], "passed": not required, "passages_read": len(given or [])}


def characterize(client_id: int, inputs: dict, lang: str = "he") -> dict:
    from core import seo_method
    given = passages(inputs)
    raw = seo_method._ask(CHARACTERIZATION_SYSTEM, {"language": lang, "passages": given}, client_id, 1600) if given else {}
    try:
        named = _named_competitors(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: named competitors unreadable ({type(e).__name__})")
        named = []
    out = clean_characterization(raw, given, named)
    out["at"] = _now()
    return out


# ─── Item 3: the presence inventory (read only) ──────────────────────────────

def _live_page(phrase: str, lang: str, client_id: int) -> dict:
    """ONE paid live read of a results page (behind the owner's switch and the ceilings). The seam the tests replace."""
    from core import dataforseo_connector as dfs
    return dfs.live_positions(phrase, lang, client_id)


def read_page(phrase: str, lang: str, client_id: int) -> dict:
    """One results page, protected and plausibility-checked. measured | suspect | not_sent | refused | not_read."""
    from core import dataforseo_budget, dataforseo_connector as dfs, seo_audit
    at = _now()
    base = {"phrase": phrase, "at": at, "at_israel": _israel(at), "source": "search_results"}
    try:
        got = _live_page(phrase, lang, client_id) or {}
    except dataforseo_budget.NotSent as e:
        return {**base, "state": "not_sent", "why": f"our own ceiling stopped the read ({e.reason})"}
    except dfs.Refused as e:
        return {**base, "state": "refused", "why": _text(e.said, 200)}
    except Exception as e:
        return {**base, "state": "not_read", "why": f"{type(e).__name__}: {_text(e, 160)}"}
    rows = [r for r in got.get("rows") or [] if isinstance(r, dict)]
    suspect = seo_audit.suspect_reason(rows, phrase)
    if suspect:
        return {**base, "state": "suspect", "why": suspect.get("reason"), "suspect": suspect, "cost": got.get("cost")}
    if not rows:
        return {**base, "state": "not_read", "why": "the read came back with no element", "cost": got.get("cost")}
    return {**base, "state": MEASURED, "rows": rows, "cost": got.get("cost")}


def _organic(rows: list) -> list:
    from core import seo_method
    hits = [{"position": int(r["position"]), "domain": seo_method.host_of(r.get("domain") or r.get("url")), "url": r.get("url") or "",
             "title": r.get("title") or ""} for r in rows or []
            if r.get("type") == "organic" and r.get("position") and not r.get("unresolved") and seo_method.host_of(r.get("domain") or r.get("url"))]
    return sorted(hits, key=lambda h: h["position"])[:FIRST_PAGE]


def _carries_name(text: str, name: str) -> bool:
    from core import seo_method
    words = seo_method._tokens(name)
    return bool(words) and all(w in _flat(text) for w in words)


NOT_BOUGHT = "this run was asked to buy no paid read"


def presence(client_id: int, name: str, inputs: dict, lang: str = "he", own_address: str = "", as_new: bool = False, paid: bool = True) -> dict:
    """What exists WITHOUT a site: the social profiles connected or named, what Google shows for the business name
    (one live read), the listings in that read, and whether a domain is known to be owned."""
    from core import seo_method
    inputs = inputs or {}
    connected = sorted({c for c in inputs.get("channels") or [] if c in SOCIAL_PLATFORMS})
    named = []
    for item in passages(inputs):
        for match in URL_IN_TEXT.findall(item["text"]):
            host = seo_method.host_of(match)
            if seo_method.result_kind(host) in ("social", "video") and match not in named:
                named.append(match)
    out = {"social": {"connected": connected, "named": named[:10], "basis": "the connected accounts and the addresses named in the client file"}}
    if not _text(name, 80):
        out["brand_read"] = {"state": NOT_MEASURED, "why": "the business name is not in the client file"}
    elif not paid:
        out["brand_read"] = {"state": NOT_MEASURED, "why": NOT_BOUGHT}
    else:
        read = read_page(_text(name, 80), lang, client_id)
        brand = {k: read[k] for k in ("phrase", "state", "at", "at_israel", "source", "why", "cost") if k in read}
        if read["state"] == MEASURED:
            rows, listings, mentions = read["rows"], [], []
            for hit in _organic(rows):
                kind = seo_method.result_kind(hit["domain"])
                row = {"position": hit["position"], "domain": hit["domain"], "kind": kind, "title": _text(hit["title"], 120),
                       "carries_the_name": _carries_name(hit["title"], name)}
                (listings if kind != "site" else mentions).append(row)
            block = [r for r in rows if r.get("type") in PROFILE_TYPES and _carries_name(r.get("title") or "", name)]
            brand.update(state=MEASURED, value=len(listings) + len(mentions), listings=listings, other_sites=mentions,
                         element_types=sorted({str(r.get("type")) for r in rows if r.get("type")}),
                         profile_block={"seen": bool(block), "types": sorted({r.get("type") for r in block}),
                                        "means": "an element of the page that carries the business name; not a check of who owns the profile"})
        out["brand_read"] = brand
    host = "" if as_new else seo_method.host_of(own_address)
    out["domain"] = ({"state": "known", "host": host, "basis": "the address the system holds for this client"} if host else
                     {"state": "not_known", "why": "no address is held; domain ownership is not looked up anywhere (no registry read is built)"})
    return out


# ─── Item 4: audiences and demand, with the owner's areas ────────────────────

AUDIENCE_SYSTEM = """You are a senior SEO strategist studying ONE business that has NO WEBSITE yet. There are no orders and no catalog:
the only source is what the owner stated (`stated_by_owner`, numbered) and the characterization fields. List the
audiences that buy from this business.
- An audience the owner stated comes first and carries `stated_line`: the number of the line that states it.
- Any other audience is a HYPOTHESIS and needs `evidence`: the exact field or line it rests on. No evidence = leave it out.
- At most 6. `key` is a short English identifier. `who` and `why` are written in the given language.
Return JSON only: {"picture": "", "audiences": [{"key": "", "who": "", "why": "", "evidence": "", "strength": "strong|some|weak", "stated_line": 0}]}"""


def area_phrases(seeds: dict, areas: list) -> dict:
    """{phrase: area} - the first seeds of each audience asked again with each place the OWNER named. Code, no model."""
    out = {}
    for mine in (seeds or {}).values():
        for seed in list(mine or [])[:AREA_SEEDS]:
            for area in list(areas or [])[:MAX_AREAS]:
                if _flat(area) not in _flat(seed) and len(out) < MAX_AREA_PHRASES:
                    out.setdefault(f"{seed} {area}", area)
    return out


def demand_by_area(rows: list, not_measured: list, areas: list) -> dict:
    """Per area the owner named: the measured phrases that carry its name, or NOT MEASURED. Never zero by silence."""
    out = {}
    for area in areas or []:
        mine = [{"phrase": r["phrase"], "volume": r["volume"]} for r in rows or [] if _flat(area) in _flat(r["phrase"])]
        waiting = [c["phrase"] for c in not_measured or [] if _flat(area) in _flat(c.get("phrase"))]
        out[area] = ({"state": MEASURED, "monthly_searches": sum(m["volume"] for m in mine), "phrases": mine, "source": "keyword_planner"} if mine
                     else {"state": NOT_MEASURED, "why": "Keyword Planner returned no count for a phrase with this place name", "asked": waiting[:10]})
    return out


# ─── Item 5: the arena, read for a newcomer ──────────────────────────────────

def _link_counts(domains: list, client_id: int) -> dict:
    """{domain: {"referring_domains", "backlinks"}} - TWO paid requests whatever the number. The seam the tests replace."""
    from core import dataforseo_connector as dfs
    return dfs.bulk_link_counts(domains, client_id)


def link_strength(domains: list, client_id: int) -> dict:
    from core import dataforseo_budget, dataforseo_connector as dfs
    at = _now()
    if not domains:
        return {"state": NOT_MEASURED, "why": "no comparable site to ask about", "by_domain": {}}
    try:
        got = _link_counts(sorted(set(domains))[:20], client_id) or {}
    except dataforseo_budget.NotSent as e:
        return {"state": NOT_MEASURED, "why": f"not sent: our own ceiling ({e.reason})", "by_domain": {}}
    except dfs.Refused as e:
        return {"state": NOT_MEASURED, "why": f"refused: {_text(e.said, 160)}", "by_domain": {}}
    except Exception as e:
        return {"state": NOT_MEASURED, "why": f"not read ({type(e).__name__})", "by_domain": {}}
    by = {d: fig(MEASURED, v.get("referring_domains"), "links", at) for d, v in got.items()
          if isinstance(v, dict) and isinstance(v.get("referring_domains"), int)}
    return {"state": MEASURED if by else NOT_MEASURED, "by_domain": by, "at": at, **({} if by else {"why": "the answer carried no count"})}


def page_difficulty(kinds: dict, top: list) -> tuple:
    """(1-5, reasons): how hard the first page of this phrase is, from what was measured and nothing else."""
    score, reasons, total = 3, [], sum(kinds.values()) or 1
    big = (kinds.get("marketplace", 0) + kinds.get("reference", 0)) / total
    if big >= 0.4:
        score += 1
        reasons.append(f"{round(big * 100)}% of the first page is marketplaces or reference sites")
    if kinds.get("social", 0) + kinds.get("video", 0) >= 3:
        score -= 1
        reasons.append("social and video results hold much of the page: Google has few strong pages to show")
    links = [t["link_strength"]["value"] for t in top if (t.get("link_strength") or {}).get("state") == MEASURED]
    if links:
        middle = int(statistics.median(links))
        if middle >= STRONG_LINKS:
            score += 1
            reasons.append(f"the top comparable sites have about {middle} linking sites (our line for strong: {STRONG_LINKS})")
        elif middle <= WEAK_LINKS:
            score -= 1
            reasons.append(f"the top comparable sites have about {middle} linking sites (our line for weak: {WEAK_LINKS})")
        else:
            reasons.append(f"the top comparable sites have about {middle} linking sites")
    else:
        reasons.append("link strength of the top results was not measured, so it is not in the score")
    if len(top) < 3:
        score -= 1 if kinds else 0
        reasons.append(f"only {len(top)} comparable site(s) on the first page")
    return max(1, min(5, score)), reasons


def entry_difficulty(kinds: dict, top: list, phrase: str, local_block: bool, areas: list = None) -> dict:
    """CAN A NEW DOMAIN REACH THE FIRST PAGE FOR THIS TOPIC WITHIN A YEAR? 1-5 with the reasons: who holds the page, how
    strong they are, how specific the phrase is. Unmeasured link strength never makes a topic look winnable: without
    it the score is not allowed under 3."""
    from core import seo_method
    score, reasons = page_difficulty(kinds, top)
    words = seo_method._tokens(phrase)
    specific = len(words) >= 3 or any(_flat(a) in _flat(phrase) for a in areas or [])
    if specific:
        score -= 1
        reasons.append("the phrase is specific (three words or more, or it names a place)")
    else:
        reasons.append("the phrase is broad")
    measured = any((t.get("link_strength") or {}).get("state") == MEASURED for t in top)
    if not measured and score < 3:
        score = 3
        reasons.append("held at 3: the strength of the sites that hold the page is not known")
    if local_block:
        reasons.append("a local results block appears: a local business can show there through its business profile, apart from the site")
    score = max(1, min(5, score))
    verdict = "realistic" if score <= LOW_ENTRY else "uncertain" if score == 3 else "not_realistic"
    return {"score": score, "first_page_within_a_year": verdict, "reasons": reasons,
            "holders": [{"domain": t["domain"], "position": t["position"]} for t in top],
            "basis": "our reading of the measured page; no promise of a position and no date"}


def newcomer_arena(topic: dict, read: dict, links: dict = None, areas: list = None) -> dict:
    """What the live page of the topic's leading phrase shows to someone who is not on it yet."""
    from core import seo_method
    if (read or {}).get("state") != MEASURED:
        why = {"suspect": "the page read is suspect and is not used", "not_sent": "the read was not sent",
               "refused": "the read was refused"}.get((read or {}).get("state"), "no page was read")
        return {"state": NOT_MEASURED, "why": f"{why}: {(read or {}).get('why') or 'not asked in this run'}", "needs_phrase": topic["lead"]}
    at, rows = read["at"], read["rows"]
    kinds, sites, platforms = {}, {}, []
    for hit in _organic(rows):
        kind = seo_method.result_kind(hit["domain"])
        kinds[kind] = kinds.get(kind, 0) + 1
        if kind == "site":
            sites.setdefault(seo_method.registrable(hit["domain"]), {**hit, "domain": seo_method.registrable(hit["domain"])})
        else:
            platforms.append({"domain": hit["domain"], "kind": kind, "position": hit["position"]})
    by = (links or {}).get("by_domain") or {}
    top = [{"domain": s["domain"], "position": s["position"], "title_pattern": seo_method.title_pattern(s["title"], topic["lead"]),
            "page_type": seo_method.page_role(s["url"]) if s["url"] else NOT_MEASURED,
            "link_strength": by.get(s["domain"]) or fig(NOT_MEASURED, source="links", at=at)}
           for s in sorted(sites.values(), key=lambda s: s["position"])[:3]]
    features = sorted({str(r.get("type")) for r in rows if r.get("type") and r.get("type") != "organic"})
    local = any(t in LOCAL_TYPES for t in features)
    score, reasons = page_difficulty(kinds, top)
    return {"state": MEASURED, "source": "search_results", "at": at, "at_israel": _israel(at), "phrase": read["phrase"],
            "result_kinds": kinds, "dominant": max(kinds, key=kinds.get) if kinds else "", "other_features": features,
            "sites": sorted(sites), "comparable": top, "platforms": platforms, "local_block": local,
            "difficulty": {"score": score, "reasons": reasons},
            "entry": entry_difficulty(kinds, top, topic["lead"], local, areas)}


# ─── Item 6: what the competitors built ──────────────────────────────────────

def top_competitors(arenas: dict, count: int = COMPETITOR_SITES) -> list:
    """The comparable sites that stand on the most first pages across the topics: [{"domain", "topics"}]."""
    seen = {}
    for name, arena in (arenas or {}).items():
        for site in (arena or {}).get("sites") or []:
            seen.setdefault(site, []).append(name)
    ranked = sorted(seen.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:count]
    return [{"domain": d, "topics": t, "appears_in": len(t)} for d, t in ranked]


def _crawl(domain: str, client_id: int, max_pages: int, task_id: str = "") -> dict:
    """ONE bounded crawl of a competitor's site: posted (paid, capped at `max_pages`), then read when it finishes.
    {"finished", "id", "pages", "cost"}. The seam the tests replace."""
    from core import dataforseo_connector as dfs
    cost = None
    if not task_id:
        posted = dfs.queue_crawl(domain, client_id, max_pages)
        task_id, cost = posted["id"], posted.get("cost")
    until = time.monotonic() + CRAWL_WAIT_SECONDS / COMPETITOR_SITES
    while True:
        state = dfs.crawl_state(task_id, client_id)
        if state.get("finished"):
            return {"finished": True, "id": task_id, "cost": cost, "pages": dfs.crawl_pages(task_id, client_id, max_pages)}
        if time.monotonic() >= until:
            return {"finished": False, "id": task_id, "cost": cost, "pages": []}
        time.sleep(10)


def read_competitor(domain: str, client_id: int, max_pages: int = COMPETITOR_CRAWL_PAGES, task_id: str = "") -> dict:
    from core import dataforseo_budget, dataforseo_connector as dfs
    at = _now()
    base = {"domain": domain, "cap": max_pages, "at": at, "at_israel": _israel(at), "source": "site_crawl"}
    try:
        got = _crawl(domain, client_id, max_pages, task_id)
    except dataforseo_budget.NotSent as e:
        return {**base, "state": NOT_MEASURED, "why": f"not sent: our own ceiling ({e.reason})"}
    except dfs.Refused as e:
        return {**base, "state": NOT_MEASURED, "why": f"refused: {_text(e.said, 160)}"}
    except Exception as e:
        return {**base, "state": NOT_MEASURED, "why": f"not read ({type(e).__name__}: {_text(e, 120)})"}
    if not got.get("finished"):
        return {**base, "state": "pending", "task_id": got.get("id"), "cost": got.get("cost"),
                "why": "the crawl was posted and had not finished when the run ended: the next run reads it, without posting again"}
    return {**base, "state": MEASURED, "cost": got.get("cost"), **site_structure(got.get("pages") or [], max_pages)}


def site_structure(pages: list, cap: int = COMPETITOR_CRAWL_PAGES) -> dict:
    from core import seo_method
    rows, by_role = [], {}
    for page in (pages or [])[:cap]:
        status = page.get("status_code")
        if isinstance(status, int) and status != 200:
            continue
        topic, _ = seo_method.page_topic(page)
        role = seo_method.page_role(page.get("url") or "")
        by_role[role] = by_role.get(role, 0) + 1
        rows.append({"url": page.get("url") or "", "role": role, "topic": topic})
    return {"value": len(rows), "pages": rows, "by_role": by_role, "categories": [r["topic"] for r in rows if r["role"] == "category"][:25],
            "limit": f"the first {cap} pages the crawl reached; a page beyond them is not seen"}


def dedicated_page(topic: dict, pages: list):
    """The competitor's page that answers this topic by itself: one whose title or address carries every word of one
    of the topic's phrases. The home page is nobody's dedicated page."""
    from core import seo_method
    for page in pages or []:
        if page.get("role") == "home":
            continue
        have = {seo_method._stem(w) for w in seo_method._tokens(page.get("topic")) + seo_method._tokens(page.get("url", "").split("/", 3)[-1])}
        for phrase in topic.get("phrases") or [topic.get("lead")]:
            want = {seo_method._stem(w) for w in seo_method._tokens(phrase)}
            if want and want <= have:
                return page.get("url")
    return None


def competitor_gaps(topics: list, crawls: list) -> dict:
    """Topics with MEASURED demand that no crawled competitor answers with a dedicated page. Without a finished crawl
    there is no gap to claim: the answer is `not_measured`."""
    read = [c for c in crawls or [] if c.get("state") == MEASURED]
    if not read:
        return {"state": NOT_MEASURED, "why": "no competitor crawl finished", "coverage": [], "gaps": []}
    coverage, gaps = [], []
    for topic in topics or []:
        if topic.get("volume_state") == NOT_MEASURED or not topic.get("volume"):
            continue
        holders = [{"domain": c["domain"], "url": url} for c in read for url in [dedicated_page(topic, c.get("pages"))] if url]
        coverage.append({"topic": topic["topic"], "volume": topic["volume"], "covered_by": holders})
        if not holders:
            gaps.append({"topic": topic["topic"], "lead": topic["lead"], "volume": topic["volume"]})
    at = _now()
    return {"state": MEASURED, "source": "site_crawl", "at": at, "at_israel": _israel(at), "value": len(gaps), "coverage": coverage, "gaps": gaps,
            "competitors_read": [c["domain"] for c in read],
            "limit": f"read from at most {max(c.get('cap') or 0 for c in read)} pages of each site: a gap means no dedicated page was found "
                     f"in what was crawled"}


# ─── Addition A: the field picture ───────────────────────────────────────────

FIELD_QUESTIONS = ("search_by", "decide", "buying_cycle", "weak_spots", "careful")
FIELD_SYSTEM = """You are a senior SEO strategist describing how ONE trade works in Google, for a business entering it. You are given the
MEASURED data (topics and phrases with monthly searches, who holds each first page, what the comparable sites built)
and what the OWNER stated. Write short lines, each answering one question:
- search_by: how people look for a provider here (by product, by problem, by occasion, by area, by brand).
- decide: what the leading sites show first and what most of them lack, read from their page types and titles.
- buying_cycle: a quick purchase or a long decision, one-off or repeat.
- weak_spots: where the comparable sites are weak.
- careful: ONLY something the owner said one must be careful with in this field. Never a rule of your own.
Every line needs `evidence`: strings copied EXACTLY from the data (a phrase, a domain, an address, a page type) or, for
basis "stated", a verbatim quote of the owner. `basis` is "reading" (your reading of the measured data) or "stated".
A line you cannot give evidence for is NOT written. No prices, no promises, no positions.
Return JSON only: {"lines": [{"question": "", "text": "", "basis": "reading|stated", "evidence": [""]}]}"""


def measured_field_lines(rows: list, topics: list, arenas: dict, competitors: list, areas: list, links: dict) -> list:
    """The lines of the field picture that are MEASUREMENTS, built in code."""
    from core import organic_report
    out, by_phrase = [], {r["phrase"]: r for r in rows or []}
    months = organic_report._months(list(by_phrase), by_phrase)
    if len(months) >= 12:
        peaks = organic_report.peak_months(months)
        out.append({"question": "seasonality", "basis": MEASURED, "source": "keyword_planner",
                    "text": (f"searches peak in month(s) {', '.join(str(m) for m in peaks)}" if peaks else "searches are spread evenly over the year"),
                    "evidence": [f"{m['year']}-{m['month']:02d}: {m['searches']}" for m in months[-12:]], **({"peak_months": peaks} if peaks else {})})
    if rows and areas:
        local = [r["phrase"] for r in rows if any(_flat(a) in _flat(r["phrase"]) for a in areas)]
        out.append({"question": "search_by", "basis": MEASURED, "source": "keyword_planner",
                    "text": f"{len(local)} of {len(rows)} measured phrases carry a place name the owner serves", "evidence": local[:8] or ["none"]})
    types, features = {}, {}
    for arena in (arenas or {}).values():
        if (arena or {}).get("state") != MEASURED:
            continue
        for site in arena.get("comparable") or []:
            if site.get("page_type") not in (None, NOT_MEASURED):
                types[site["page_type"]] = types.get(site["page_type"], 0) + 1
        for feature in arena.get("other_features") or []:
            features[feature] = features.get(feature, 0) + 1
    if types:
        ranked = sorted(types.items(), key=lambda kv: -kv[1])
        out.append({"question": "content_rewarded", "basis": MEASURED, "source": "search_results",
                    "text": "page types of the top comparable results: " + ", ".join(f"{k} x{v}" for k, v in ranked),
                    "evidence": [f"{k}: {v}" for k, v in ranked]})
    if features:
        out.append({"question": "content_rewarded", "basis": MEASURED, "source": "search_results",
                    "text": "beside the ordinary results the pages show: " + ", ".join(f"{k} (in {v} page(s))" for k, v in sorted(features.items())),
                    "evidence": sorted(features)})
    by = (links or {}).get("by_domain") or {}
    for site in competitors or []:
        strength = (by.get(site["domain"]) or {}).get("value")
        out.append({"question": "players", "basis": MEASURED, "source": "search_results",
                    "text": f"{site['domain']} stands on the first page of {site['appears_in']} topic(s)"
                            + (f" and has {strength} linking sites" if isinstance(strength, int) else "; its link strength was not measured"),
                    "evidence": site["topics"][:6]})
    return out


def clean_field_lines(raw: dict, known: set, owner_text: str) -> list:
    """Uri's own lines, held to their evidence: a "stated" line must quote the owner verbatim; a "reading" line must
    cite strings that stand in the measured data; `careful` is only ever the owner's. No evidence = not written.
    A line that names a price is dropped."""
    out, flat_known, flat_owner = [], {_flat(k) for k in known or set() if k}, _flat(owner_text)
    for item in (raw or {}).get("lines") or []:
        if not isinstance(item, dict) or item.get("question") not in FIELD_QUESTIONS:
            continue
        text = _text(item.get("text"), 260)
        evidence = [_text(e, 200) for e in item.get("evidence") or [] if _text(e, 200)][:6]
        stated = item.get("basis") == "stated" or item["question"] == "careful"
        good = ([e for e in evidence if len(e) >= 3 and _flat(e) in flat_owner] if stated
                else [e for e in evidence if _flat(e) in flat_known])
        if not text or not good or PRICE.search(text):
            continue
        out.append({"question": item["question"], "text": text, "basis": "stated_by_owner" if stated else "uri_reading", "evidence": good})
    return out


def field_picture(client_id: int, lang: str, rows: list, topics: list, arenas: dict, competitors: list, crawls: list, gaps: dict,
                  characterization: dict, areas: list, links: dict, given: list) -> dict:
    from core import seo_method
    lines = measured_field_lines(rows, topics, arenas, competitors, areas, links)
    known = {r["phrase"] for r in rows or []} | {t["topic"] for t in topics or []} | {c["domain"] for c in competitors or []}
    known |= {p["url"] for c in crawls or [] for p in c.get("pages") or []} | {"home", "category", "product", "article", "info"}
    owner_text = " \n ".join(p["text"] for p in given or [])
    payload = {"language": lang, "stated_by_owner": {k: v.get("quote") for k, v in ((characterization or {}).get("fields") or {}).items()
                                                     if k != "competitors_named"},
               "owner_passages": [p["text"] for p in given or []][:30],
               "topics": [{"topic": t["topic"], "intent": t.get("intent"), "volume": t.get("volume"), "phrases": t.get("phrases")[:6]} for t in topics or []],
               "first_pages": {n: {k: a.get(k) for k in ("result_kinds", "comparable", "other_features", "local_block")}
                               for n, a in (arenas or {}).items() if (a or {}).get("state") == MEASURED},
               "competitor_sites": [{"domain": c["domain"], "by_role": c.get("by_role"), "categories": c.get("categories")}
                                    for c in crawls or [] if c.get("state") == MEASURED],
               "gaps": [g["topic"] for g in (gaps or {}).get("gaps") or []]}
    raw = seo_method._ask(FIELD_SYSTEM, payload, client_id, 2400) if topics else {}
    lines += clean_field_lines(raw, known, owner_text)
    answered = {l["question"] for l in lines}
    wanted = ("search_by", "decide", "buying_cycle", "seasonality", "content_rewarded", "players", "careful")
    not_written = {q: "no evidence for it in this run" for q in wanted if q not in answered}
    not_written["players_age"] = "how old the competing sites are is not measured by anything the system reads"
    at = _now()
    return {"lines": lines, "not_written": not_written, "at": at, "at_israel": _israel(at),
            "marks": "every line is measured, stated_by_owner, or uri_reading; a line with no evidence is not written"}


# ─── Addition B: the frame the client pays for ───────────────────────────────

def _package(client_id: int) -> dict:
    from core import package_services
    return package_services.view(client_id)


def package_frame(client_id: int, inputs: dict = None) -> dict:
    """The package, the services it covers and the budget the client stated at intake. The budget is INTERNAL: it
    sizes the plan and is never said back to the client."""
    from core import package_services
    try:
        seen = _package(client_id) or {}
    except Exception as e:
        return {"readable": False, "why": f"the package could not be read ({type(e).__name__})", "covers": {"organic": False, "website": False}}
    effective = seen.get("effective") or []
    told = ((((inputs or {}).get("client_file") or {}).get("business") or {}).get("what_they_told_us_in_the_sales_chat") or {})
    gates = seen.get("gates") or {}
    organic = bool(gates["organic"]) if "organic" in gates else package_services.has("organic", effective)
    return {"readable": bool(seen.get("readable")), "source": seen.get("source"),
            "services": [o["key"] for o in seen.get("options") or [] if o.get("on")] or [str(s) for s in effective],
            "covers": {"organic": organic, "website": package_services.has("website", effective)},
            "internal": {"marketing_budget_as_stated": _text(told.get("marketing_budget"), 200) or NOT_MEASURED, "for": "owner_only"}}


# ─── Item 7: the strategy for A and D is a build plan ────────────────────────

def page_type(topic: dict, business: str, areas: list) -> str:
    if any(_flat(a) in _flat(topic.get("lead")) for a in areas or []):
        return "local"
    if topic.get("intent") == "compare":
        return "comparison"
    if topic.get("intent") == "learn":
        return "guide"
    return "category" if business == ONLINE_STORE else "service"


def _slug(phrase: str) -> str:
    from core import seo_method
    return "/" + "-".join(seo_method._tokens(phrase))[:70] + "/"


def build_plan(topics: list, arenas: dict, gaps: dict, business: dict, areas: list, name: str, frame: dict, local: dict = None) -> dict:
    """THE BUILD PLAN: one topic, one page. Every page: its type, the topic it owns, its phrases with volumes, a proposed
    address and title, the structured data it should carry, what is needed from the client, who can do it. Then the
    waves (ordered by entry difficulty, then volume) and the internal linking skeleton.
    A topic with no measured volume gets NO page: it waits (`waiting_for_volume`)."""
    from core import seo_method
    caps = seo_method.capabilities("wordpress")              # a site the system builds is WordPress (website_agent.provision_site)
    site_covered = bool(((frame or {}).get("covers") or {}).get("website"))
    gap_topics = {g["topic"] for g in (gaps or {}).get("gaps") or []}

    def who(action):
        return seo_method.who_does(action, caps) if site_covered else "cannot"

    pages, waiting = [], []
    for topic in topics or []:
        if topic.get("volume_state") == NOT_MEASURED or not topic.get("volume"):
            waiting.append({"topic": topic.get("topic"), "why": "no measured volume: no page is planned on a number nobody measured"})
            continue
        arena = (arenas or {}).get(topic["topic"]) or {}
        entry = (arena.get("entry") or {}).get("score")
        kind = page_type(topic, (business or {}).get("type"), areas)
        pages.append({"topic": topic["topic"], "lead": topic["lead"], "type": kind, "intent": topic.get("intent"), "audience": topic.get("audience") or "",
                      "phrases": [{"phrase": p} for p in topic["phrases"][:8]], "volume": topic["volume"],
                      "address": _slug(topic["lead"]), "title": _text(f"{topic['lead']} | {name}" if name else topic["lead"], 65),
                      "schema_type": SCHEMA_BY_TYPE[kind], "needs_from_client": NEEDS_BY_TYPE[kind],
                      "entry_difficulty": entry if isinstance(entry, int) else NOT_MEASURED,
                      "gap": topic["topic"] in gap_topics, "action": "new_page", "who_does": who("new_page"),
                      **({} if site_covered else {"blocked_by": "requires_a_site_service"})})
    order = lambda p: (p["entry_difficulty"] if isinstance(p["entry_difficulty"], int) else 9, -p["volume"])       # noqa: E731
    winnable = sorted((p for p in pages if isinstance(p["entry_difficulty"], int) and p["entry_difficulty"] <= LOW_ENTRY), key=order)
    launch = winnable[:LAUNCH_PAGES]
    launch_basis = "the specific, winnable topics (entry difficulty 1-2), the biggest first"
    if not launch and pages:
        launch = sorted(pages, key=order)[:3]
        launch_basis = ("no topic has a measured entry difficulty of 1-2: the launch set is the three easiest measured topics, or the "
                        "three biggest where the arena was not read")
    chosen = {p["topic"] for p in launch}
    rest = sorted((p for p in pages if p["topic"] not in chosen), key=order)
    later = [p for p in rest if isinstance(p["entry_difficulty"], int) and p["entry_difficulty"] >= 4]
    middle = [p for p in rest if p not in later]
    for wave, group in (("launch", launch), ("months_2_3", middle), ("later", later)):
        for page in group:
            page["wave"] = wave
            if wave == "later":
                page["long_term"] = True
    structure = [{"page": "home", "owns": "the business name", "address": "/", "schema_type": "Organization" if (business or {}).get("type") != LOCAL_BUSINESS else "LocalBusiness",
                  "needs_from_client": ["logo", "one paragraph on the business in the owner's words"]},
                 {"page": "about", "owns": "trust: who stands behind the business", "address": "/about/", "needs_from_client": ["the story, in the owner's words", "a photo"]},
                 {"page": "contact", "owns": "how to reach the business", "address": "/contact/", "needs_from_client": ["phone, hours, address where there is one"]}]
    links = []
    for page in launch:
        links.append({"from": "/", "to": page["address"], "why": "the home page leads to every page of the launch set"})
    money = {p["audience"]: p for p in reversed(sorted(pages, key=order)) if p["type"] in ("category", "service", "local")}
    for page in pages:
        hub = money.get(page["audience"])
        if page["type"] in ("guide", "comparison") and hub and hub is not page:
            links.append({"from": page["address"], "to": hub["address"], "why": "a guide leads to the page that sells for the same audience"})
        elif hub and hub is not page and page["wave"] != "launch":
            links.append({"from": hub["address"], "to": page["address"], "why": "pages for the same audience link to each other"})
    items = [{"what": f"build the {p['type']} page for \"{p['lead']}\"", "action": "new_page", "topic": p["topic"], "wave": p["wave"],
              "who_does": p["who_does"], **({"blocked_by": p["blocked_by"]} if p.get("blocked_by") else {})} for p in pages]
    if pages:
        items.append({"what": "add the structured data each page should carry", "action": "add_schema", "who_does": seo_method.who_does("add_schema", caps),
                      "why": "no function of the system writes structured data"})
        items.append({"what": "the internal links between the pages", "action": "link_internally", "who_does": who("link_internally"),
                      "why": "inside the content the system writes; not menus or footers",
                      **({} if site_covered else {"blocked_by": "requires_a_site_service"})})
    if (local or {}).get("local_intent"):
        items.append({"what": "create or claim the Google Business Profile", "action": "business_profile", "who_does": "cannot",
                      "why": "the system does not manage business profiles (docs/SEO-METHOD.md, design note)"})
    return {"pages": pages, "structure": structure, "waiting_for_volume": waiting,
            "waves": {"launch": [p["topic"] for p in launch], "months_2_3": [p["topic"] for p in middle], "later": [p["topic"] for p in later],
                      "launch_basis": launch_basis, "later_means": "big, competitive topics: long-term, never a three-month goal"},
            "linking": links, "items": items, "rule": "one topic, one page",
            "site_service": {"covered": site_covered, **({} if site_covered else {
                "mark": "requires a site service", "how": "the account manager offers it (core/manager_initiative); Uri never promises a site and never states a price"})}}


def sized_strategy(plan: dict, frame: dict, local: dict = None) -> dict:
    """The strategy INSIDE what the client pays for: what gets done in the first three months with what is covered, in
    order; what stays out, said plainly; and what a larger investment would open (the three tracks) - never a price."""
    covers = (frame or {}).get("covers") or {}
    pages = (plan or {}).get("pages") or []
    launch = [p for p in pages if p.get("wave") == "launch"]
    middle = [p for p in pages if p.get("wave") == "months_2_3"]
    later = [p for p in pages if p.get("wave") == "later"]
    first, out_of = [], []
    if not (frame or {}).get("readable"):
        return {"state": NOT_MEASURED, "why": (frame or {}).get("why") or "the package could not be read: nothing is said to be included",
                "first_three_months": [], "out_of_package": [], "tracks": []}
    if covers.get("organic"):
        first.append({"order": 1, "what": "the market map and the page map, agreed with the client", "covered_by": "organic"})
        first.append({"order": 2, "what": "collect what only the client has (photos, prices, areas, texts)", "covered_by": "organic",
                      "needs": sorted({n for p in launch for n in p["needs_from_client"]})})
    else:
        out_of.append({"what": "the organic work itself (research, page map, content)", "needs_service": "organic"})
    if covers.get("website") and covers.get("organic"):
        first.append({"order": 3, "what": f"build the launch set: {len(launch)} topic page(s) and the home, about and contact pages",
                      "covered_by": "website", "topics": [p["topic"] for p in launch]})
        if middle:
            first.append({"order": 4, "what": f"months 2 to 3: {len(middle)} more page(s)", "covered_by": "website", "topics": [p["topic"] for p in middle]})
    elif pages:
        out_of.append({"what": "building the site and its pages", "needs_service": "website", "mark": "requires a site service",
                       "topics": [p["topic"] for p in launch + middle]})
    if pages:
        out_of.append({"what": "structured data on the pages", "needs_service": None, "why": "nothing in the system writes it today"})
    if (local or {}).get("local_intent"):
        out_of.append({"what": "the Google Business Profile", "needs_service": None, "why": "the system does not manage business profiles; the owner creates or claims it"})
    tracks = [{"key": "launch", "opens": {"pages": len(launch), "topics": [p["topic"] for p in launch]},
               "takes": "the launch set and the pages every site needs"},
              {"key": "launch_and_growth", "opens": {"pages": len(launch) + len(middle), "topics": [p["topic"] for p in launch + middle]},
               "takes": "the launch set, then the pages of months 2 to 3 and regular content"},
              {"key": "full_field", "opens": {"pages": len(pages), "topics": [p["topic"] for p in pages], "long_term": [p["topic"] for p in later]},
               "takes": "all of it, plus the long work on the big competitive topics"}]
    return {"state": MEASURED if pages else NOT_MEASURED, "first_three_months": first, "out_of_package": out_of, "tracks": tracks,
            "price": "never stated here: a price comes from the account manager"}


# ─── Item 9: goals a new site may have, enforced in code ─────────────────────

def check_goal(goal: dict, entry_by_topic: dict) -> str:
    """"" when a 3-month goal is allowed for a new site, else the reason it is REJECTED. The company refunds management
    fees when agreed goals are missed, so a new site is never given a goal it cannot reach in three months:
    - only the kinds in GOAL_KINDS;
    - a first-page position (10 or better) for a topic with entry difficulty 3 or higher, or not measured, is rejected;
    - a "top 30" goal names a topic whose entry difficulty is measured at 1-2."""
    kind, topic, place = (goal or {}).get("kind"), (goal or {}).get("topic"), (goal or {}).get("target_position")
    if kind not in GOAL_KINDS:
        return f"\"{kind}\" is not a kind of goal a new site may have"
    entry = (entry_by_topic or {}).get(topic)
    if isinstance(place, int) and not isinstance(place, bool) and place <= FIRST_PAGE and not (kind == "brand_first" and not topic):
        if not isinstance(entry, int) or entry >= 3:
            return (f"a first-page position ({place}) for \"{topic}\" whose entry difficulty is "
                    f"{entry if isinstance(entry, int) else 'not measured'}: a new site is not given that as a three-month goal")
    if kind == "top_30":
        if not topic:
            return "a top-30 goal names no topic"
        if not isinstance(entry, int) or entry > LOW_ENTRY:
            return f"a top-30 goal for \"{topic}\" whose entry difficulty is {entry if isinstance(entry, int) else 'not measured'}: only 1-2 is allowed"
        if not isinstance(place, int) or place > NEW_SITE_TOP:
            return f"a top-30 goal for \"{topic}\" without a position inside the first {NEW_SITE_TOP}"
    return ""


def enforce_goals(goals: list, entry_by_topic: dict) -> tuple:
    kept, rejected = [], []
    for goal in goals or []:
        reason = check_goal(goal, entry_by_topic)
        (rejected.append({**goal, "rejected": reason}) if reason else kept.append(goal))
    return kept, rejected


def entries(arenas: dict) -> dict:
    return {name: (arena.get("entry") or {}).get("score") for name, arena in (arenas or {}).items()
            if isinstance(((arena or {}).get("entry") or {}).get("score"), int)}


def propose_goals(plan: dict, arenas: dict, name: str = "") -> dict:
    """The proposed 3-month goals of a new site and, apart from them, the DIRECTIONS watched beyond the period (never
    goals). The internal aim stays under `internal`."""
    launch = [p for p in (plan or {}).get("pages") or [] if p.get("wave") == "launch"]
    entry = entries(arenas)
    goals, internal = [], []
    if launch:
        goals.append({"kind": "site_live", "what": f"the launch set is live: {len(launch)} topic page(s) with the home, about and contact pages"})
        goals.append({"kind": "pages_indexed", "what": "the pages of the launch set are indexed", "pages": len(launch)})
        if name:
            goals.append({"kind": "brand_first", "what": "the business appears first for its own name", "target_position": 1})
        goals.append({"kind": "first_appearances", "what": "first appearances in search for the topics of the launch set", "topics": [p["topic"] for p in launch]})
        for page in launch:
            if isinstance(entry.get(page["topic"]), int) and entry[page["topic"]] <= LOW_ENTRY:
                goals.append({"kind": "top_30", "topic": page["topic"], "target_position": NEW_SITE_TOP,
                              "what": f"a measured position inside the first {NEW_SITE_TOP} for \"{page['lead']}\""})
                internal.append({"topic": page["topic"], "internal_target": INTERNAL_TOP, "committed": NEW_SITE_TOP})
    kept, rejected = enforce_goals(goals, entry)
    directions = [{"topic": p["topic"], "direction": "the first page, as a long-term direction", "is_goal": False}
                  for p in (plan or {}).get("pages") or [] if p.get("wave") in ("months_2_3", "later")][:8]
    return {"goals_3_months": kept, "rejected": rejected, "directions_beyond": directions, "allowed_kinds": list(GOAL_KINDS),
            "internal": {"aims": internal, "for": "owner_only"},
            **({} if kept else {"missing": "no page is planned yet: there is nothing to set a goal on"})}


# ─── Item 11: local business - detect and report ─────────────────────────────

def local_findings(arenas: dict, characterization: dict, seen: dict) -> dict:
    blocks = sorted(name for name, arena in (arenas or {}).items() if (arena or {}).get("local_block"))
    areas = (characterization or {}).get("areas") or []
    read = any((a or {}).get("state") == MEASURED for a in (arenas or {}).values())
    brand = (seen or {}).get("brand_read") or {}
    profile = ({"state": MEASURED, "seen": bool((brand.get("profile_block") or {}).get("seen")), "source": "search_results", "at": brand.get("at"),
                "at_israel": brand.get("at_israel"), "means": (brand.get("profile_block") or {}).get("means")} if brand.get("state") == MEASURED
               else {"state": NOT_MEASURED, "why": brand.get("why") or "the brand-name read did not happen"})
    return {"local_intent": bool(blocks or areas),
            "evidence": ([f"a local results block appears for: {', '.join(blocks)}"] if blocks else
                         ["no local results block in the pages read"] if read else ["no results page was read"])
                        + ([f"the owner serves: {', '.join(areas)}"] if areas else ["the owner named no area"]),
            "local_blocks": blocks, "areas": areas, "business_profile": profile,
            "plan_item": "create or claim the Google Business Profile - the system cannot do it"}


# ─── Item 10: state C - an instruction document per page ─────────────────────

def instruction_document(research: dict) -> dict:
    """For a site the system cannot write to: what whoever maintains the site should do, page by page, from the SIGNED
    research of the existing method. Stored for the owner. Nothing in it is marked as the system's."""
    research = research or {}
    if not (research.get("review") or {}).get("passed"):
        return {"state": NOT_MEASURED, "why": "no research signed by the reviewer is stored for this client: run the existing method first", "pages": []}
    by_topic = {t["topic"]: t for t in research.get("topics") or []}
    volumes = {r["phrase"]: r["volume"] for r in (research.get("demand") or {}).get("rows") or []}
    pages = []
    for row in (research.get("strategy") or {}).get("map") or []:
        topic, page = by_topic.get(row.get("topic")) or {}, row.get("page") or {}
        if row.get("volume") == NOT_MEASURED:
            continue
        new = page.get("action") == "new_page"
        pages.append({"page": page.get("url") or f"NEW {page.get('page_type')} page", "topic": row["topic"],
                      "phrases": [{"phrase": p, "volume": volumes.get(p, NOT_MEASURED)} for p in (topic.get("phrases") or [row.get("lead")])[:8]],
                      "instructions": [("create the page; it alone answers this topic" if new else "this page alone answers this topic; no other page targets it"),
                                       f"the title carries \"{row.get('lead')}\" first, then the brand",
                                       "one H1 that says the topic in the visitor's words",
                                       f"structured data: {SCHEMA_BY_TYPE.get({'article': 'guide'}.get(page.get('page_type'), page.get('page_type')), 'the type that fits the page')}",
                                       "link to it from the pages for the same audience"],
                      "who_does": "site_maintainer", "priority": row.get("priority")})
    at = _now()
    return {"state": MEASURED if pages else NOT_MEASURED, "pages": pages, "at": at, "at_israel": _israel(at), "for": "owner",
            "from_research_built_at": research.get("built_at"),
            "offer": "a client whose site the system cannot write to can be offered a new site or a landing page: through the account manager only",
            **({} if pages else {"why": "the research holds no topic with a measured volume"})}


# ─── Item 8: the stored input for whatever builds the site ───────────────────

def build_input(client_id: int) -> dict:
    """THE PAGE MAP AS INPUT for a builder (agents/landing_page_agent.create_page reads it): only from a real run (never
    the dry run) that the reviewer SIGNED. {} otherwise - a builder then works as it did before."""
    try:
        value = stored(client_id)
    except Exception:
        return {}
    if value.get("status") != "ready" or not (value.get("review") or {}).get("passed"):
        return {}
    plan = value.get("plan") or {}
    return {"pages": plan.get("pages") or [], "structure": plan.get("structure") or [], "linking": plan.get("linking") or [],
            "built_at": value.get("built_at")}


def page_brief(client_id: int, title: str) -> str:
    """One line for a builder about the page it is asked to write, when Uri's plan holds a page for it: the topic the
    page owns, its phrases, its type. "" when the plan has no such page."""
    from core import seo_method
    want = {seo_method._stem(w) for w in seo_method._tokens(title)}
    for page in build_input(client_id).get("pages") or []:
        have = {seo_method._stem(w) for w in seo_method._tokens(page.get("lead"))}
        if have and (have <= want or want <= have and want):
            phrases = ", ".join(p["phrase"] for p in page.get("phrases") or [])
            return (f"SEO plan for this page: it alone owns the topic \"{page['topic']}\"; page type {page['type']}; "
                    f"phrases people search: {phrases}; proposed title: {page['title']}.")
    return ""


# ─── The run ─────────────────────────────────────────────────────────────────

class RunReplaced(RuntimeError):
    """Another run took this client's place: this one stops and stores nothing."""


def _minutes_ago(at: str) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(at)).total_seconds() / 60
    except (ValueError, TypeError):
        return float(RUN_STALE_MINUTES)


def in_flight(run: dict) -> bool:
    return bool(run) and run.get("state") == "running" and _minutes_ago(run.get("started_at")) < RUN_STALE_MINUTES


def start_run(client_id: int, lang: str = None, as_new: bool = False, crawl_pages: int = None, paid: bool = True) -> dict:
    import uuid
    value = stored(client_id, as_new) or {}
    run = value.get("run") or {}
    if in_flight(run):
        return {"started": False, "code": "run_in_flight", "run": run}
    at = _now()
    run = {"id": uuid.uuid4().hex[:12], "state": "running", "stage": "queued", "started_at": at, "started_at_israel": _israel(at),
           "language": lang or "he", "as_new": bool(as_new), "paid": bool(paid), "stages": [],
           "crawl_pages": max(1, min(int(crawl_pages or COMPETITOR_CRAWL_PAGES), 300))}
    value["run"] = run
    _store(client_id, value, as_new)
    return {"started": True, "run": run}


def _stage(client_id: int, run_id: str, name: str, as_new: bool):
    if not run_id:
        return
    value = stored(client_id, as_new) or {}
    run = value.get("run") or {}
    if run.get("id") != run_id:
        raise RunReplaced(run_id)
    at = _now()
    run["stage"] = name
    run.setdefault("stages", []).append({"stage": name, "at": at, "at_israel": _israel(at)})
    value["run"] = run
    _store(client_id, value, as_new)


def run_status(client_id: int, as_new: bool = False) -> dict:
    run = dict((stored(client_id, as_new) or {}).get("run") or {})
    return {"client_id": client_id, "as_new": bool(as_new), "run": run, "in_flight": in_flight(run),
            "stale": run.get("state") == "running" and not in_flight(run)}


def work(client_id: int, run_id: str, as_new: bool = False) -> dict:
    """The run itself, inside a request of its own. Taken once."""
    run = (stored(client_id, as_new) or {}).get("run") or {}
    if run.get("id") != run_id or run.get("state") != "running" or run.get("stage") != "queued":
        return {"ran": False, "code": "not_this_run"}
    try:
        out = run_track(client_id, run.get("language") or "he", as_new=as_new, run_id=run_id, crawl_pages=run.get("crawl_pages"),
                        paid=run.get("paid") is not False)
        return {"ran": True, "status": out.get("status")}
    except RunReplaced:
        return {"ran": False, "code": "replaced"}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: run {run_id} failed ({type(e).__name__}: {str(e)[:200]})")
        value = stored(client_id, as_new) or {}
        if (value.get("run") or {}).get("id") == run_id:
            at = _now()
            value["run"].update(state="failed", failed_at=at, failed_at_israel=_israel(at), error=type(e).__name__)
            _store(client_id, value, as_new)
        return {"ran": False, "code": "failed", "error": type(e).__name__}


def _hand_over(client_id: int, run_id: str, as_new: bool):
    """Give the run a request of its own (the service calls itself); unreachable = it runs on this thread. A test seam."""
    import os
    import threading

    def call():
        key = os.environ.get("ADMIN_KEY", "")
        if key:
            try:
                import httpx
                from core import agent_actions
                answer = httpx.post(f"{agent_actions._self_url()}/api/admin/seo-newsite/{int(client_id)}/work",
                                    params={"run": run_id, "as_new": "true" if as_new else "false"},
                                    headers={"X-Admin-Key": key}, timeout=WORK_CALL_TIMEOUT_S)
                if answer.status_code == 200:
                    return
            except Exception as e:
                if type(e).__name__ in ("ReadTimeout", "RemoteProtocolError"):
                    return
        work(client_id, run_id, as_new)

    threading.Thread(target=call, name="seo-newsite-work", daemon=True).start()


def run(client_id: int, lang: str = None, as_new: bool = False, crawl_pages: int = None, paid: bool = True) -> dict:
    """`paid=False`: the run buys NO paid read (the results pages, the link counts and the crawls are stored as not
    measured). A run nobody started by hand - the end-of-period re-run of core/seo_cycle - always passes False: a
    paid call is never sent without the owner."""
    opened = start_run(client_id, lang, as_new, crawl_pages, paid)
    if opened["started"]:
        _hand_over(client_id, opened["run"]["id"], as_new)
    return opened


def _business_name(client_id: int, inputs: dict) -> str:
    name = ((((inputs or {}).get("client_file") or {}).get("business") or {}).get("business_name")) or ""
    if not name:
        try:
            from agents.client_agent import get_client
            name = (get_client(client_id) or {}).get("business_name") or ""
        except Exception:
            name = ""
    return _text(name, 80)


def _owed(client_id: int, missing: list, opens: bool = True) -> dict:
    """The characterization is missing (core/manager_initiative). `opens`: the research was STOPPED, so the account
    manager opens it with the client himself, tracked as a promise. Otherwise it is asked in their next conversation."""
    try:
        from core import manager_initiative
        return manager_initiative.characterization_owed(client_id, "website", missing, opens=opens)
    except Exception as e:
        return {"recorded": False, "why": f"{type(e).__name__}"}


def run_track(client_id: int, lang: str = "he", as_new: bool = False, run_id: str = None, crawl_pages: int = None,
              max_reads: int = MAX_ARENA_READS, paid: bool = True) -> dict:
    """One run for one client. It classifies first; only A and D go through the track. `as_new` = the owner's dry run:
    the client is treated as having no site, the result is stored apart, and nothing is recorded anywhere else."""
    from core import seo_audit, seo_method, seo_review
    from core.cost_tracker import cost_action
    started, lang = time.time(), lang or "he"
    crawl_pages = max(1, min(int(crawl_pages or COMPETITOR_CRAWL_PAGES), 300))
    before = stored(client_id, as_new) or {}
    out = {"client_id": client_id, "language": lang, "started_at": _now(), "method": "docs/SEO-METHOD.md", "dry_run": bool(as_new), "paid_reads": bool(paid),
           **({"site_answer": before["site_answer"]} if before.get("site_answer") else {})}

    def finish(status):
        out["status"], out["built_at"] = status, _now()
        out["built_at_israel"], out["seconds"] = _israel(out["built_at"]), round(time.time() - started, 1)
        if run_id:
            current = (stored(client_id, as_new) or {}).get("run") or {}
            if current.get("id") != run_id:
                raise RunReplaced(run_id)
            out["run"] = {**current, "state": "done", "stage": "done", "finished_at": out["built_at"], "finished_at_israel": out["built_at_israel"]}
        _store(client_id, out, as_new)
        return out

    with cost_action("seo_newsite", f"seo-newsite-{client_id}-{run_id or int(started)}"):
        _stage(client_id, run_id, "starting_point", as_new)
        inputs = seo_method._business_inputs(client_id)
        real_inputs = inputs                          # the business is never ignored, only its site
        if as_new:
            ignored = [k for k in ("store", "reported_sales") if k in inputs]
            inputs = {k: v for k, v in inputs.items() if k not in ("store", "reported_sales")}
            inputs["channels"] = [c for c in inputs.get("channels") or [] if c not in ("wordpress", "woocommerce", "store")]
            out["ignored_in_dry_run"] = ignored + ["the site", "the stored audit and its positions"]
        out["state"] = classify_state(site_facts(client_id, inputs, as_new, before.get("site_answer")))
        state = out["state"]["state"]
        name = _business_name(client_id, inputs)
        out["business_name"] = name
        if state == UNKNOWN:
            out["question"] = {"ask": "one plain question in the chat: whether they have a site and what its address is", "wired": False}
            return finish("needs_site_answer")
        if state == WRITABLE:
            out["track"] = "the existing method, unchanged (core/seo_method)"
            return finish("existing_method")
        if state == NOT_WRITABLE:
            out["track"] = "measured by the existing method; execution is an instruction document for whoever maintains the site"
            out["instructions"] = instruction_document(seo_method.stored(client_id))
            return finish("instructions")
        # ── A and D ──
        _stage(client_id, run_id, "characterization", as_new)
        out["characterization"] = characterize(client_id, inputs, lang)
        out["business_type"] = business_type(real_inputs, out["characterization"])
        given, areas = passages(inputs), out["characterization"]["areas"]
        missing, helpful = out["characterization"]["missing"], out["characterization"]["missing_helpful"]
        dry = {"recorded": False, "why": "dry run: nothing is recorded and nobody is asked"}
        if not out["characterization"]["passed"]:
            out["gate"] = {"passed": False, "missing": out["characterization"]["missing_required"], "missing_helpful": helpful,
                           "then": "Uri asks no form: he promises, and the account manager opens the characterization with the client "
                                   "himself (the owner is alerted when that did not happen within 24 hours)",
                           "owed": dry if as_new else _owed(client_id, missing, True)}
            return finish("waiting_for_characterization")
        out["gate"] = {"passed": True, "missing": [], "missing_helpful": helpful}
        if helpful:
            out["missing_from_owner"] = {"fields": helpful, "effect": {
                "price_range": "no price range is known: nothing in the plan rests on one",
                "different": "what sets the business apart is not known: the page briefs carry no such line",
                "competitors_named": "the owner named no competitor: the comparable competitors are the ones Uri found in the arena reads"},
                "then": "asked by the account manager in the client's next conversation with him; the research does not wait",
                "owed": dry if as_new else _owed(client_id, helpful, False)}
            out["missing_from_owner"]["effect"] = {k: v for k, v in out["missing_from_owner"]["effect"].items() if k in helpful}
        elif not as_new:
            try:
                from core import manager_initiative
                manager_initiative.characterization_done(client_id)
            except Exception as e:
                print(f"[{SERVICE_NAME}] client {client_id}: the characterization item was not closed ({type(e).__name__})")
        _stage(client_id, run_id, "presence", as_new)
        out["presence"] = presence(client_id, name, inputs, lang, out["state"].get("address") or "", as_new, paid)
        _stage(client_id, run_id, "audiences", as_new)
        fields = out["characterization"]["fields"]
        stated = [fields["to_whom"]["quote"]] + [l for l in seo_method.stated_lines(inputs.get("brand_brief")) if l != fields["to_whom"]["quote"]]
        business = seo_method._ask(AUDIENCE_SYSTEM, {"language": lang, "characterization": {k: v.get("value") for k, v in fields.items()},
                                                      "stated_by_owner": [{"line": n, "text": t} for n, t in enumerate(stated, 1)],
                                                      "named_competitors": (fields.get("competitors_named") or {}).get("value") or [],
                                                      "social_presence": out["presence"]["social"]}, client_id, 2400)
        out["business"] = {"picture": _text(business.get("picture"), 800), "sources": "the characterization and the owner's stated lines only",
                           "at": _now()}
        out["audiences"] = seo_method.clean_audiences(business, stated)
        _stage(client_id, run_id, "demand", as_new)
        asked = seo_method._ask(seo_method.DEMAND_SYSTEM, {"language": lang, "audiences": out["audiences"], "catalog": None,
                                                           "business": {k: v.get("value") for k, v in fields.items()},
                                                           "already_known_phrases": []}, client_id, 3500)
        seeds = {}
        for item in asked.get("audiences") or []:
            if isinstance(item, dict) and any(a["key"] == item.get("key") for a in out["audiences"]):
                mine = [_text(s.get("seed") if isinstance(s, dict) else s, 80) for s in (item.get("seeds") or [])[:seo_method.SEEDS_PER_AUDIENCE]]
                seeds[item["key"]] = list(dict.fromkeys(s for s in mine if s))
        with_area = area_phrases(seeds, areas) if areas else {}       # the places the OWNER named, whatever the type
        carried = [c["phrase"] for c in ((before.get("demand") or {}).get("not_measured") or []) if c.get("origin") != "idea"][:seo_method.MAX_CARRIED]
        out["demand_seeds"] = {"by_audience": seeds, "with_area": with_area}
        out["demand"] = seo_method.measure_demand(client_id, lang, [], [], seeds, list(dict.fromkeys(list(with_area) + carried)))
        rows = out["demand"]["rows"]
        out["demand_by_area"] = demand_by_area(rows, out["demand"]["not_measured"], areas)
        _stage(client_id, run_id, "topics", as_new)
        grouped = seo_method._ask(seo_method.TOPICS_SYSTEM, {"audiences": [{"key": a["key"], "who": a["who"]} for a in out["audiences"]], "catalog": None,
                                                             "phrases": [{"phrase": r["phrase"], "volume": r["volume"]} for r in rows]},
                                  client_id, 5000) if rows else {}
        out["not_fitting"] = seo_method.not_fitting(grouped, rows)
        out["topics"] = seo_method.clean_topics(grouped, rows, out["audiences"], out["not_fitting"], [])
        out["demand_by_audience"] = seo_method.audience_demand(out["audiences"], out["demand"], out["topics"], {k: {"seeds": v} for k, v in seeds.items()})
        _stage(client_id, run_id, "arena", as_new)
        reads = {}
        for topic in out["topics"][:max(0, int(max_reads))]:
            reads[topic["topic"]] = (read_page(topic["lead"], lang, client_id) if paid else
                                     {"state": "not_sent", "why": NOT_BOUGHT, "phrase": topic["lead"], "at": _now()})
        first = {t["topic"]: newcomer_arena(t, reads.get(t["topic"]), None, areas) for t in out["topics"]}
        links = (link_strength([s for a in first.values() for s in a.get("sites") or []], client_id) if paid
                 else {"state": NOT_MEASURED, "why": NOT_BOUGHT, "by_domain": {}})
        out["links"] = {k: v for k, v in links.items() if k != "by_domain"}
        out["arena"] = {t["topic"]: (newcomer_arena(t, reads.get(t["topic"]), links, areas) if t["topic"] in reads else
                                     {"state": NOT_MEASURED, "why": f"over the cap of {max_reads} page reads a run", "needs_phrase": t["lead"]})
                        for t in out["topics"]}
        out["arena_reads"] = {"asked": len(reads), "measured": sum(1 for r in reads.values() if r["state"] == MEASURED),
                              "suspect": sorted(n for n, r in reads.items() if r["state"] == "suspect"),
                              "not_measured": sorted(n for n, r in reads.items() if r["state"] not in (MEASURED, "suspect"))}
        _stage(client_id, run_id, "competitors", as_new)
        out["competitors"] = top_competitors(out["arena"])
        out["competitors_basis"] = ("found by Uri in the arena reads (the sites standing on the measured first pages)"
                                    + ("" if fields.get("competitors_named") else "; the owner named none"))
        pending = {c["domain"]: c.get("task_id") for c in before.get("competitor_sites") or [] if c.get("state") == "pending" and c.get("task_id")}
        out["competitor_sites"] = [read_competitor(c["domain"], client_id, crawl_pages, pending.get(c["domain"]) or "") if paid else
                                   {"domain": c["domain"], "state": NOT_MEASURED, "why": NOT_BOUGHT} for c in out["competitors"]]
        out["gaps"] = competitor_gaps(out["topics"], out["competitor_sites"])
        _stage(client_id, run_id, "field_picture", as_new)
        out["local"] = local_findings(out["arena"], out["characterization"], out["presence"])
        out["field_picture"] = field_picture(client_id, lang, rows, out["topics"], out["arena"], out["competitors"], out["competitor_sites"],
                                             out["gaps"], out["characterization"], areas, links, given)
        _stage(client_id, run_id, "plan", as_new)
        out["frame"] = package_frame(client_id, inputs)
        out["plan"] = build_plan(out["topics"], out["arena"], out["gaps"], out["business_type"], areas, name, out["frame"], out["local"])
        out["strategy"] = sized_strategy(out["plan"], out["frame"], out["local"])
        out["goals"] = propose_goals(out["plan"], out["arena"], name)
        if state == NEW_SITE:
            out["measurement"] = "as for a site the system knows: the existing audit; the first audit after launch is the baseline"
    _stage(client_id, run_id, "review", as_new)
    out["review"] = seo_review.review_track(client_id, out, alert=not as_new)
    return finish("ready" if out["review"]["passed"] else "held_by_review")


def owner_view(client_id: int, as_new: bool = False) -> dict:
    """READ ONLY: the stored track for the owner (the crawled page lists are counted, not dumped)."""
    value = dict(stored(client_id, as_new) or {})
    value["competitor_sites"] = [{k: v for k, v in c.items() if k != "pages"} for c in value.get("competitor_sites") or []]
    if isinstance(value.get("demand"), dict):
        value["demand"] = {k: v for k, v in value["demand"].items() if k not in ("calls", "by_audience")}
    if value.get("status") in ("ready", "held_by_review"):
        from core import organic_report
        value["proposal"] = organic_report.proposal_view(client_id, stored(client_id, as_new), load=False, include_unsigned=True)
    return value
