"""DataForSEO — the paid SEO-data connector (docs/DATAFORSEO.md,
docs/SEO-REPORT.md §DataForSEO, docs/ORGANIC-PLAN.md §Real data).

OFF BY DEFAULT. It spends real money from a prepaid balance: turning it on is
the owner's call. ON for client work = BOTH:
1. the admin setting `dataforseo_enabled` (admin_service.DEFAULT_SETTINGS, default False), AND
2. the login in the env vars DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD (Secret Manager → Cloud Run;
   not registered in keys_agent so startup never nags about them).
While off, every client-work function raises `Disabled` BEFORE building a
request (no HTTP, no cost), and core/seo_report and core/organic_plan check
`enabled()` first and label their work "judgment-based".

WHAT IT IS FOR — AND WHAT IT IS NOT (the owner's ruling, 2026-12-03):
- FOR: live search-result positions (`serp_positions`), an on-page crawl of
  one page (`page_check`), competitor analysis (`ranked_keywords`), backlinks
  (`summary`, `referring_domains`, `link_gap`).
- NOT FOR HEBREW SEARCH VOLUMES. Those stay with Google Keyword Planner, read
  through the client's own account (organic_plan._planner_volumes).
  `PLANNER_LANGUAGES` is that split: `keyword_volumes` raises `WrongSource` for
  a language in it, and `ranked_keywords` returns no volume at all.
  tests/test_dataforseo.py fails if a Hebrew volume starts coming from here.

EVERY PAID CALL PASSES core/dataforseo_budget FIRST (`_send`): a call past our
own ceiling raises `NotSent` before anything goes out, and the money is
metered from the response's own `cost`. A refusal by the vendor is `Refused`,
carrying the vendor's code and words verbatim — the two are never mixed.

THE SANDBOX (`HOSTS["sandbox"]`) returns DUMMY data free of charge. It is
reachable ONLY through `probe_call` (the owner's own check,
core/dataforseo_probe): no client-work function can be pointed at it, so dummy
data can never enter a client's report.
"""
import os
import re

SERVICE_NAME = "dataforseo"
SETTING = "dataforseo_enabled"
LOGIN_ENV, PASSWORD_ENV = "DATAFORSEO_LOGIN", "DATAFORSEO_PASSWORD"
HOSTS = {"live": "https://api.dataforseo.com/v3", "sandbox": "https://sandbox.dataforseo.com/v3"}
BASE_URL = HOSTS["live"]
ENDPOINTS = {
    "summary": "/backlinks/summary/live",
    "referring_domains": "/backlinks/referring_domains/live",
    "domain_intersection": "/backlinks/domain_intersection/live",
    "search_volume": "/keywords_data/google_ads/search_volume/live",
    "serp": "/serp/google/organic/live/regular",
    "onpage": "/on_page/instant_pages",
    "ranked_keywords": "/dataforseo_labs/google/ranked_keywords/live",
    "coverage": "/dataforseo_labs/locations_and_languages",      # GET, not charged
    "user_data": "/appendix/user_data",                          # GET, not charged
    # THE QUEUE (the vendor's standard method): a task is posted, its results are collected later. Billed on posting.
    "serp_post": "/serp/google/organic/task_post",
    "serp_get": "/serp/google/organic/task_get/regular/{id}",    # GET, not charged
    # EVERY element of the page with its type (images, video, products, questions, local...): the owner's controlled
    # comparison only (core/serp_compare). Vendor docs read 2026-12-05; NOT YET RUN LIVE.
    "serp_advanced": "/serp/google/organic/live/advanced",
    "serp_get_advanced": "/serp/google/organic/task_get/advanced/{id}",   # GET, not charged
    # THE SITE CRAWL (vendor docs read 2026-12-04; NOT YET RUN LIVE): a task is posted with a page cap, the vendor
    # crawls on its own time, the results are read later. Billed per crawled page, on the posted task only.
    "crawl_post": "/on_page/task_post",
    "crawl_summary": "/on_page/summary/{id}",                    # GET, not charged
    "crawl_pages": "/on_page/pages",                             # POST, not charged
    "crawl_links": "/on_page/links",                             # POST, not charged
    # link totals for SEVERAL domains in one request each (docs read 2026-12-04; not yet run live)
    "bulk_backlinks": "/backlinks/bulk_backlinks/live",
    "bulk_referring_domains": "/backlinks/bulk_referring_domains/live",
}
# Google wraps result links in its own redirect (google.<tld>/goto?url=<opaque token>). A wrapped row comes back
# with Google as its `domain`, so who really holds the position is unreadable (measured live 2026-12-03: every row
# of a live results page). The vendor's QUEUE resolves these links itself at normal priority; a live call does not.
# THE RULE, whatever the method: a row that is still wrapped is never reported as Google's and never guessed —
# it keeps its position and title and gets url None, domain None and `unresolved` (`mark_wrapped`).
GOTO = re.compile(r"^https?://(?:www\.)?google\.[a-z.]+/goto\?", re.IGNORECASE)
GET_KINDS = ("coverage", "user_data", "serp_get", "serp_get_advanced", "crawl_summary")
# the vendor's docs say these are not charged; a cost that comes back anyway is counted and said
UNBILLED = GET_KINDS + ("crawl_pages", "crawl_links")
# The vendor's pricing page, read 2026-12-04: a basic crawl (no JavaScript, no resources) is billed per crawled page.
# Used ONLY to keep the page cap inside what one call holds in reserve; the money itself is metered from the answer.
CRAWL_USD_PER_PAGE_LISTED = 0.00015
CRAWL_PAGES_DEFAULT = 300
CRAWL_PAGES_MAX = 600                    # 600 pages at the listed price = $0.09, inside the $0.10 one call reserves
CRAWL_ROWS_PER_READ = 1000               # the vendor's maximum `limit` for the pages / links reads
BROKEN_LINKS_KEPT = 100
OK = 20000                               # the vendor's success status_code
CREATED = (20000, 20100)                 # a posted task was accepted
QUEUE_WAITING = (40601, 40602)           # the vendor's "task handed" / "task in queue": not ready yet
ROW_LIMIT = 100
ISRAEL = 2376          # DataForSEO location_code
MAX_KEYWORDS_PER_CALL = 50
SERP_DEPTH = 10        # one results page: a deeper read is billed per page
# SENT EXPLICITLY IN EVERY RESULTS READ, live and queued alike (2026-12-05), so no read stands on a default. Per the
# vendor's docs the default device is desktop, and the search-engine domain is otherwise chosen by the vendor from
# the location and the language.
SERP_DEVICE = "desktop"
# A LIVE read asks the vendor to resolve Google's redirect wrapper links (`resolve_goto_urls`). Verified in the
# vendor's documentation 2026-12-05, before it was used in a paid call: a boolean of the live endpoints, default
# false, no charge, "adds up to 40 seconds to the turnaround time, with a maximum turnaround time of 260 seconds".
# So a live read gets a longer disconnect of our own than the other calls. In the standard queue the vendor resolves
# them by default; a high-priority task must ask.
RESOLVE_WRAPPED = "resolve_goto_urls"
# POISONED RESULT PAGES (the vendor's support, 2026-12-05): Google answers automated requests with normal-looking
# pages in which most organic results are replaced by unrelated ones - by the vendor's word roughly 20 to 30 percent
# of read pages since 2026-09-26. The vendor's fix is this request parameter. Read in its documentation 2026-12-05
# (Google Organic live advanced, live regular and task_post): a boolean, default false; "if set to true, the cost of
# the task is increased by the price of one SERP page"; "cannot be used together with udm=web or udm=14 in the url
# or search_param fields" (we send neither field); "restored organic results are marked with the from_web value in
# the checks array" (that sentence is on the advanced and task_post pages, not on the regular one).
# SENT IN EVERY RESULTS READ. It does not replace the three reads or the plausibility check: the vendor itself says a
# share of pages stays poisoned after its own retries.
RESOLVE_POISONED = "resolve_poisoned_results"
RESTORED_MARK = "from_web"
LIVE_TIMEOUT_SECONDS = 150
SERP_SE_DOMAIN = "google.co.il"
TIMEOUT_SECONDS = 60
# Search volumes in these languages are Google Keyword Planner's (the client's own account), never this vendor's.
PLANNER_LANGUAGES = ("he",)


class Disabled(RuntimeError):
    """Raised by every call while the connector is off."""


class WrongSource(RuntimeError):
    """A search volume was asked here for a language whose volumes are Google Keyword Planner's."""


class Refused(RuntimeError):
    """THE VENDOR refused or failed the call. `.code` and `.said` are its own
    status_code and status_message, verbatim; `.http` the HTTP status."""

    def __init__(self, code, said: str, http: int = 0):
        self.code, self.said, self.http = code, str(said or ""), int(http or 0)
        super().__init__(f"DataForSEO answered {code}: {self.said}" + (f" (HTTP {http})" if http and http != 200 else ""))


def _setting_on() -> bool:
    try:
        from core.admin_service import get_setting
        value = get_setting(SETTING, False)
    except Exception:
        return False
    return value is True or str(value).strip().lower() in ("true", "1", "on", "yes")


def _login() -> tuple:
    return os.environ.get(LOGIN_ENV, "").strip(), os.environ.get(PASSWORD_ENV, "").strip()


def enabled() -> bool:
    """The setting is on AND the owner's login is there. Anything else = off."""
    login, password = _login()
    return bool(login and password) and _setting_on()


def status() -> dict:
    """For the admin page and the reports: never a secret, only whether each half is there."""
    login, password = _login()
    return {"setting_on": _setting_on(), "login_present": bool(login and password), "enabled": enabled()}


def _require_enabled():
    if not enabled():
        raise Disabled("the DataForSEO connector is off (admin setting dataforseo_enabled + login)")


def _http(method: str, url: str, task, auth: tuple, timeout: int = None) -> tuple:
    """(body, http status). The body is {} when it is not JSON. THE one place a request leaves."""
    import httpx
    response = httpx.request(method, url, json=[task] if method == "POST" else None, auth=auth, timeout=timeout or TIMEOUT_SECONDS)
    # TIMEOUT_SECONDS is OUR OWN disconnect: a call that passes it raises here and is reported as our error, never as the vendor refusing
    try:
        body = response.json()
    except Exception:
        body = {}
    return (body if isinstance(body, dict) else {}), response.status_code


def cost_of(body: dict):
    """The vendor's own cost of the call in USD, or None when the answer carries none."""
    value = (body or {}).get("cost")
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _check(body: dict, http: int):
    """Raise Refused with the vendor's own words unless the call AND its task succeeded."""
    if http != 200 or (body or {}).get("status_code") != OK:
        raise Refused((body or {}).get("status_code"), (body or {}).get("status_message") or "no readable answer", http)
    tasks = body.get("tasks") or []
    if tasks and tasks[0].get("status_code") != OK:
        raise Refused(tasks[0].get("status_code"), tasks[0].get("status_message"), http)


def _send(host: str, kind: str, task, client_id=None, path: str = None, check: bool = True, timeout: int = None) -> dict:
    """ONE request. A paid one (the live host, a billed endpoint) is reserved
    in core/dataforseo_budget BEFORE it goes out — NotSent means nothing went —
    and settled with the response's own cost after. Raises Disabled without a
    login, Refused with the vendor's words."""
    from core import dataforseo_budget
    login = _login()
    if not (login[0] and login[1]):
        raise Disabled("no DataForSEO login in this environment")
    path = path or ENDPOINTS[kind]
    paid = host == "live" and kind not in UNBILLED
    held = dataforseo_budget.reserve(client_id) if paid else None       # NotSent: before anything is sent
    body, http, cost = {}, 0, None
    try:
        body, http = _http("GET" if kind in GET_KINDS else "POST", HOSTS[host] + path, task, login,
                           **({"timeout": timeout} if timeout else {}))
        cost = cost_of(body)
    finally:
        if paid:
            # A crawl is billed per page AS IT IS CRAWLED: an answer that carries no cost (or zero) at posting does
            # not mean it is free. The call's reserve then stays counted — it covers the whole page cap.
            dataforseo_budget.settle(held, None if kind == "crawl_post" and not cost else cost, kind)
        elif host == "live":
            # an unbilled read that was charged anyway. The sandbox is never metered: its cost field is dummy data too.
            dataforseo_budget.unexpected(dataforseo_budget.owner(client_id), cost, kind)
    if paid:
        _note_balance()
    if check:
        _check(body, http)
    elif http != 200:
        raise Refused((body or {}).get("status_code"), (body or {}).get("status_message") or "no readable answer", http)
    return body


def _note_balance():
    """After a paid call, at most once an hour: the free balance read, so the owner hears when it runs low."""
    try:
        from core import dataforseo_budget
        if dataforseo_budget.balance_due():
            dataforseo_budget.note_balance(balance().get("balance"))
    except Exception as e:
        print(f"[{SERVICE_NAME}] balance not read ({type(e).__name__})")


def _post(path: str, task: dict, client_id=None) -> dict:
    """A paid live call for client work, by path."""
    _require_enabled()
    kind = next((k for k, p in ENDPOINTS.items() if p == path), path)
    return _send("live", kind, task, client_id, path=path)


def _results(body: dict) -> list:
    tasks = (body or {}).get("tasks") or []
    return (tasks[0].get("result") or []) if tasks else []


def _rows(body: dict) -> list:
    result = _results(body)
    return (result[0].get("items") or []) if result else []


# ─── The request each kind sends, and what we keep of its answer ─────────────

def _task(kind: str, **p) -> dict:
    language = p.get("language") or "he"
    if kind == "summary":
        return {"target": p["domain"], "include_subdomains": True}
    if kind == "referring_domains":
        return {"target": p["domain"], "limit": max(1, min(1000, int(p.get("limit") or ROW_LIMIT))), "order_by": ["rank,desc"]}
    if kind in ("bulk_backlinks", "bulk_referring_domains"):
        return {"targets": [str(d) for d in (p.get("domains") or [])][:20]}
    if kind == "crawl_post":
        # nothing that costs extra is switched on (no JavaScript, no resources, no rendering);
        # respect_sitemap is what lets the crawl say a page is one no other page links to
        return {"target": p["domain"], "max_crawl_pages": max(1, min(CRAWL_PAGES_MAX, int(p.get("max_pages") or CRAWL_PAGES_DEFAULT))),
                "respect_sitemap": True}
    if kind == "crawl_pages":
        return {"id": p["id"], "limit": CRAWL_ROWS_PER_READ, "offset": int(p.get("offset") or 0),
                "filters": ["resource_type", "=", "html"]}
    if kind == "crawl_links":
        return {"id": p["id"], "limit": BROKEN_LINKS_KEPT,
                "filters": [["direction", "=", "internal"], "and", ["is_broken", "=", True]]}
    if kind == "domain_intersection":
        return {"targets": {str(i + 1): c for i, c in enumerate((p.get("competitors") or [])[:5])},
                "exclude_targets": [p["domain"]], "limit": ROW_LIMIT}
    if kind == "search_volume":
        return {"keywords": p["keywords"], "location_code": ISRAEL, "language_code": language}
    if kind == "serp":
        return {"keyword": str(p["keyword"])[:700], "location_code": ISRAEL, "language_code": language,
                "device": SERP_DEVICE, "se_domain": SERP_SE_DOMAIN, "depth": int(p.get("depth") or SERP_DEPTH),
                RESOLVE_POISONED: True}
    if kind == "onpage":
        return {"url": p["url"]}
    if kind == "ranked_keywords":
        return {"target": p["domain"], "location_code": ISRAEL, "language_code": language, "limit": int(p.get("limit") or 10)}
    raise ValueError(kind)


def _parse(kind: str, body: dict):
    if kind == "summary":
        result = _results(body)
        first = result[0] if result else {}
        return {"backlinks": first.get("backlinks"), "referring_domains": first.get("referring_domains")}
    if kind == "referring_domains":
        return [{"domain": r.get("domain"), "rank": r.get("rank"), "backlinks": r.get("backlinks"),
                 "spam_score": r.get("backlinks_spam_score")} for r in _rows(body)]
    if kind == "bulk_backlinks":
        return {str(r.get("target")): r.get("backlinks") for r in _rows(body) if r.get("target")}
    if kind == "bulk_referring_domains":
        return {str(r.get("target")): r.get("referring_domains") for r in _rows(body) if r.get("target")}
    if kind == "crawl_pages":
        # a key the crawl did not return stays None: the audit then says "not measured", never zero
        out = []
        for r in _rows(body):
            meta, checks = r.get("meta") or {}, r.get("checks") or {}
            out.append({"url": r.get("url"), "status_code": r.get("status_code"), "click_depth": r.get("click_depth"),
                        "links_in": meta.get("inbound_links_count"), "links_out": meta.get("internal_links_count"),
                        "links_out_external": meta.get("external_links_count"), "orphan": checks.get("is_orphan_page"),
                        "broken_links": r.get("broken_links")})
        return out
    if kind == "crawl_links":
        return [{"from": r.get("link_from"), "to": r.get("link_to"), "status_code": r.get("page_to_status_code")}
                for r in _rows(body)]
    if kind == "domain_intersection":
        return [{"domain": (r.get("domain_intersection") or {}).get("1", {}).get("target_domain") or r.get("domain")}
                for r in _rows(body)]
    if kind == "search_volume":
        return {str(i.get("keyword")): {"volume": i.get("search_volume"), "competition": i.get("competition")}
                for i in _results(body) if i.get("keyword")}
    if kind == "serp":
        # POSITION = the place among the results of the same type (the vendor's rank_group): for an organic result,
        # its place among the organic results. `absolute` = its place among ALL the elements of the page
        # (rank_absolute), kept beside it. Until 2026-12-05 the absolute one was stored as the position, which is why
        # stored lists had holes (the elements between were not organic). docs/SEO-METHOD.md.
        return [{"position": r.get("rank_group") if isinstance(r.get("rank_group"), int) else r.get("rank_absolute"),
                 "absolute": r.get("rank_absolute"), "page": r.get("page"), "type": r.get("type"), "domain": r.get("domain"),
                 "url": r.get("url"), "title": r.get("title"), **_restored(r)} for r in _rows(body)]
    if kind == "onpage":
        rows = _rows(body)
        first = rows[0] if rows else {}
        meta = first.get("meta") or {}
        return {"url": first.get("url"), "status_code": first.get("status_code"), "onpage_score": first.get("onpage_score"),
                "title": meta.get("title"), "description": meta.get("description"), "canonical": meta.get("canonical"),
                "h1": (meta.get("htags") or {}).get("h1") or [], "checks": first.get("checks") or {},
                "page_timing": first.get("page_timing") or {}}
    if kind == "ranked_keywords":
        # NO VOLUME is kept, on purpose: this is "which phrases a domain ranks for and where" (competitor analysis).
        out = []
        for r in _rows(body):
            item = ((r.get("ranked_serp_element") or {}).get("serp_item") or {})
            out.append({"keyword": (r.get("keyword_data") or {}).get("keyword"), "position": item.get("rank_absolute"),
                        "url": item.get("url")})
        return out
    raise ValueError(kind)


# Where an element keeps the sites it refers to, by the vendor's documented names (docs read 2026-12-05): an
# ai_overview holds `references` (on the element itself, on its `items`, and on the `components` of an expanded item)
# and `links`; images and video hold `items`. Each referred site is a `url`, with a `domain` beside it where documented.
NESTED_KEYS = ("items", "references", "links", "components")
INSIDE_KEPT = 80


def _bare(domain) -> str:
    host = str(domain or "").strip().lower()
    return host[4:] if host.startswith("www.") else host


def _address(r: dict) -> dict:
    """The host and the full address of ONE element or of one thing inside it. The vendor's documented fields are
    `url` (the full address) and `domain` (the host, with its www). A link Google still wraps is nobody's address:
    then the DISPLAYED address (`breadcrumb`, which starts with the site) names the host, and the row says so."""
    url = str(r.get("url") or "")
    if GOTO.match(url):
        shown = _site_of(str(r.get("breadcrumb") or "").split(" ")[0]) if str(r.get("breadcrumb") or "").startswith("http") else ""
        return ({"domain": shown, "url": None, "host_from": "displayed_address"} if shown
                else {"domain": None, "url": None, "unresolved": "no_address"})
    host = _site_of(url) or _bare(r.get("domain"))
    return {"domain": host or None, "url": url[:600] or None}


def _inside(node: dict, out: list, depth: int = 0) -> list:
    for key in NESTED_KEYS:
        for child in node.get(key) or [] if isinstance(node.get(key), list) else []:
            if not isinstance(child, dict) or len(out) >= INSIDE_KEPT:
                continue
            if child.get("url") or child.get("domain"):
                out.append({"type": child.get("type"), "in": key, **_address(child),
                            "title": str(child.get("title") or child.get("source") or child.get("alt") or "")[:120]})
            if depth < 3:
                _inside(child, out, depth + 1)
    return out


def _restored(r: dict) -> dict:
    """{"from_web": True} for a result the vendor RESTORED from a poisoned page (its `checks` array carries the mark).
    Nothing when the mark is absent: the "regular" result form documents no `checks` at all, so absence there says
    nothing either way."""
    checks = r.get("checks")
    return {RESTORED_MARK: True} if isinstance(checks, (list, tuple)) and RESTORED_MARK in checks else {}


def _element(r: dict) -> dict:
    """One element of a results page as the comparison stores it: type, both rank fields, page, host, full address;
    and for an element that is not an organic result, every site it refers to (`inside`)."""
    out = {"type": r.get("type"), "position": r.get("rank_group"), "absolute": r.get("rank_absolute"), "page": r.get("page"),
           **_address(r), "title": str(r.get("title") or "")[:160], **_restored(r)}
    if isinstance(r.get("checks"), (list, tuple)):
        out["checks"] = [str(c) for c in r["checks"]][:12]
    if r.get("type") != "organic":
        inside = _inside(r, [])
        if inside:
            out["inside"] = inside
    return out


def full_items(body: dict) -> dict:
    """EVERYTHING a results answer holds: the answer's own description of the read (search-engine domain, location,
    language, the address it checked, pages read) and every element, whatever its type, with what is inside it."""
    result = _results(body)
    first = result[0] if result else {}
    return {"meta": {k: first.get(k) for k in ("keyword", "se_domain", "location_code", "language_code", "check_url", "datetime",
                                               "item_types", "se_results_count", "pages_count", "items_count")},
            "items": [_element(r) for r in first.get("items") or [] if isinstance(r, dict)]}


def compare_live(keyword: str, language: str = "he") -> dict:
    """The owner's comparison: ONE live read of the first page with every element. {"cost", "meta", "items"}."""
    body = _send("live", "serp_advanced", _live_task(keyword, language, SERP_DEPTH), None, timeout=LIVE_TIMEOUT_SECONDS)
    return {"cost": cost_of(body), "raw": body, **full_items(body)}


def _live_task(keyword: str, language: str, depth: int) -> dict:
    return {**_task("serp", keyword=keyword, language=language, depth=depth), RESOLVE_WRAPPED: True}


def live_positions(keyword: str, language: str = "he", client_id=None, depth: int = SERP_DEPTH) -> dict:
    """THE AUDIT'S LIVE READ of one phrase in Israel (client work: behind the switch and the ceilings):
    {"cost", "rows", "meta"}. Every element of the page, read exactly as the owner's comparison reads it: the vendor
    is asked to resolve the wrapped links, and a link that stays wrapped is named by its displayed address."""
    _require_enabled()
    body = _send("live", "serp_advanced", _live_task(keyword, language, depth), client_id, timeout=LIVE_TIMEOUT_SECONDS)
    got = full_items(body)
    return {"cost": cost_of(body), "rows": got["items"], "meta": got["meta"]}


def compare_collect(task_id: str) -> dict:
    """The owner's comparison: one look (not charged) at a queued read, every element of it."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", str(task_id or "")):
        raise ValueError("not a task id")
    body = _send("live", "serp_get_advanced", None, None, path=ENDPOINTS["serp_get_advanced"].format(id=task_id), check=False)
    first = ((body or {}).get("tasks") or [{}])[0]
    code = first.get("status_code") or (body or {}).get("status_code")
    if (body or {}).get("status_code") == OK and first.get("status_code") == OK:
        return {"ready": True, "raw": body, **full_items(body)}
    return {"ready": False, "code": code, "waiting": code in QUEUE_WAITING,
            "said": str(first.get("status_message") or (body or {}).get("status_message") or "no readable answer")}


def _work(kind: str, client_id, **p):
    _require_enabled()
    return _parse(kind, _send("live", kind, _task(kind, **p), client_id))


def _site_of(url: str) -> str:
    from urllib.parse import urlparse
    try:
        host = (urlparse(str(url)).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def mark_wrapped(rows: list) -> list:
    """Results rows as they may be reported. A row whose link is still
    Google's redirect keeps its position and title and gets url None, domain
    None and `unresolved`; it is never left reading as Google's own page. A
    row with a real address takes its domain from that address."""
    for row in rows or []:
        url = str(row.get("url") or "")
        if GOTO.match(url):
            row.update(url=None, domain=None, unresolved="no_address")
        elif _site_of(url):
            row["domain"] = _site_of(url)
    return rows


# ─── The queue: post now, collect later (no `enabled` check here: the callers decide) ───

def _queue(keyword: str, language: str, client_id, depth: int, priority: int = 1) -> dict:
    """Post ONE results task to the vendor's queue at normal priority (which
    resolves Google's redirect links itself). {"id", "cost"}; billed now."""
    task = {**_task("serp", keyword=keyword, language=language, depth=depth), "priority": 2 if priority == 2 else 1}
    if priority == 2:
        task[RESOLVE_WRAPPED] = True          # a high-priority task does not resolve the wrapped links unless asked
    body = _send("live", "serp_post", task, client_id, check=False)
    first = ((body or {}).get("tasks") or [{}])[0]
    if (body or {}).get("status_code") != OK:
        raise Refused((body or {}).get("status_code"), (body or {}).get("status_message") or "no readable answer", 200)
    if first.get("status_code") not in CREATED or not first.get("id"):
        raise Refused(first.get("status_code"), first.get("status_message") or "the task was not created", 200)
    return {"id": str(first["id"]), "cost": cost_of(body)}


def _collected(task_id: str, client_id) -> dict:
    """One look at a queued task (not charged). {"ready": True, "rows"} when
    its results are there; otherwise {"ready": False, "code", "said",
    "waiting"} with the vendor's own status — `waiting` True while that status
    is one of its not-ready-yet codes."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", str(task_id or "")):
        raise ValueError("not a task id")
    body = _send("live", "serp_get", None, client_id, path=ENDPOINTS["serp_get"].format(id=task_id), check=False)
    first = ((body or {}).get("tasks") or [{}])[0]
    code = first.get("status_code") or (body or {}).get("status_code")
    if (body or {}).get("status_code") == OK and first.get("status_code") == OK:
        return {"ready": True, "rows": mark_wrapped(_parse("serp", body))}
    return {"ready": False, "code": code, "waiting": code in QUEUE_WAITING,
            "said": str(first.get("status_message") or (body or {}).get("status_message") or "no readable answer")}


# ─── The site crawl: post now, read later ────────────────────────────────────

def queue_crawl(domain: str, client_id=None, max_pages: int = CRAWL_PAGES_DEFAULT) -> dict:
    """Post ONE crawl of the client's own site, at most `max_pages` pages (the
    cap is also the spending cap of the task). {"id", "cost", "max_pages"}.
    The cost is the answer's own; when the answer carries none (the vendor
    bills as it crawls) the call's reserve stays counted in its place."""
    _require_enabled()
    task = _task("crawl_post", domain=domain, max_pages=max_pages)
    body = _send("live", "crawl_post", task, client_id, check=False)
    first = ((body or {}).get("tasks") or [{}])[0]
    if (body or {}).get("status_code") != OK:
        raise Refused((body or {}).get("status_code"), (body or {}).get("status_message") or "no readable answer", 200)
    if first.get("status_code") not in CREATED or not first.get("id"):
        raise Refused(first.get("status_code"), first.get("status_message") or "the task was not created", 200)
    return {"id": str(first["id"]), "cost": cost_of(body), "max_pages": task["max_crawl_pages"]}


def _task_id(task_id: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", str(task_id or "")):
        raise ValueError("not a task id")
    return str(task_id)


def crawl_state(task_id: str, client_id=None) -> dict:
    """One look at a posted crawl (not charged): {"finished", "pages_crawled",
    "pages_in_queue", "max_pages"} — or {"finished": False, "code", "said"}
    with the vendor's own status while it has nothing to show."""
    _require_enabled()
    body = _send("live", "crawl_summary", None, client_id, path=ENDPOINTS["crawl_summary"].format(id=_task_id(task_id)), check=False)
    first = ((body or {}).get("tasks") or [{}])[0]
    result = (first.get("result") or [{}])[0] if first.get("result") else {}
    if (body or {}).get("status_code") != OK or first.get("status_code") != OK or not result:
        return {"finished": False, "code": first.get("status_code") or (body or {}).get("status_code"),
                "said": str(first.get("status_message") or (body or {}).get("status_message") or "no readable answer")}
    status = result.get("crawl_status") or {}
    return {"finished": result.get("crawl_progress") == "finished", "progress": result.get("crawl_progress"),
            "pages_crawled": status.get("pages_crawled"), "pages_in_queue": status.get("pages_in_queue"),
            "max_pages": status.get("max_crawl_pages")}


def crawl_pages(task_id: str, client_id=None, max_pages: int = CRAWL_PAGES_DEFAULT) -> list:
    """The crawled pages of a posted crawl (not charged): url, status, click
    depth, internal links in and out, and whether the crawl marks the page as
    one no other page links to. A figure the crawl did not return is None."""
    _require_enabled()
    rows, offset = [], 0
    while len(rows) < max_pages:
        got = _parse("crawl_pages", _send("live", "crawl_pages", _task("crawl_pages", id=_task_id(task_id), offset=offset), client_id))
        rows += got
        if len(got) < CRAWL_ROWS_PER_READ:
            break
        offset += CRAWL_ROWS_PER_READ
    return rows[:max_pages]


def crawl_broken_links(task_id: str, client_id=None) -> list:
    """The broken INTERNAL links the crawl found (not charged): [{"from", "to", "status_code"}]."""
    _require_enabled()
    return _parse("crawl_links", _send("live", "crawl_links", _task("crawl_links", id=_task_id(task_id)), client_id))


# ─── Client work (live only; every one refuses while off) ────────────────────

def summary(domain: str, client_id=None) -> dict:
    """Totals for one domain: backlinks, referring domains."""
    return _work("summary", client_id, domain=domain)


def referring_domains(domain: str, client_id=None, limit: int = ROW_LIMIT) -> list:
    """The domains that link to `domain`, strongest first: domain, the vendor's
    rank, links, and the vendor's spam score of those links. Billed per row."""
    return _work("referring_domains", client_id, domain=domain, limit=limit)


def bulk_link_counts(domains: list, client_id=None) -> dict:
    """{domain: {"backlinks", "referring_domains"}} for several domains: TWO
    paid requests whatever their number. A domain the vendor did not answer
    for is absent; a figure it did not give is None."""
    domains = [str(d) for d in dict.fromkeys(domains or []) if d][:20]
    if not domains:
        return {}
    links = _work("bulk_backlinks", client_id, domains=domains)
    sites = _work("bulk_referring_domains", client_id, domains=domains)
    return {d: {"backlinks": links.get(d), "referring_domains": sites.get(d)} for d in domains if d in links or d in sites}


def link_gap(domain: str, competitors: list, client_id=None) -> list:
    """Domains that link to the competitors and not to `domain`."""
    return _work("domain_intersection", client_id, domain=domain, competitors=competitors)


def serp_positions(keyword: str, language: str = "he", client_id=None, depth: int = SERP_DEPTH) -> list:
    """The live results for one phrase in Israel, `depth` results deep (a
    deeper read is billed per results page): position, type, domain, url, title.
    A LIVE read leaves Google's redirect links wrapped: such a row carries
    `unresolved` and no domain (`mark_wrapped`). The audit reads through the
    queue instead (`queue_positions`), which resolves them."""
    return mark_wrapped(_work("serp", client_id, keyword=keyword, language=language, depth=depth))


def queue_positions(keyword: str, language: str = "he", client_id=None, depth: int = SERP_DEPTH) -> dict:
    """Post the results read for one phrase in Israel to the vendor's queue:
    {"id", "cost"}. The results come later through `collect_positions`."""
    _require_enabled()
    return _queue(keyword, language, client_id, depth)


def collect_positions(task_id: str, client_id=None) -> dict:
    """The results of a queued read, when they are ready (see `_collected`)."""
    _require_enabled()
    return _collected(task_id, client_id)


def page_check(url: str, client_id=None) -> dict:
    """An on-page crawl of ONE page: its score, title, checks and timings."""
    return _work("onpage", client_id, url=url)


def ranked_keywords(domain: str, language: str = "he", client_id=None, limit: int = 10) -> list:
    """Which phrases a domain ranks for in Israel, and where — never a volume."""
    return _work("ranked_keywords", client_id, domain=domain, language=language, limit=limit)


def keyword_volumes(keywords: list, language: str = "he", client_id=None) -> dict:
    """keyword → {"volume", "competition"} for a language that is NOT in
    PLANNER_LANGUAGES. Hebrew volumes are Google Keyword Planner's: WrongSource."""
    _require_enabled()
    if language in PLANNER_LANGUAGES:
        raise WrongSource(f"search volumes in '{language}' come from Google Keyword Planner, never from this connector")
    words = [str(k) for k in (keywords or []) if str(k).strip()][:MAX_KEYWORDS_PER_CALL]
    if not words:
        return {}
    return _work("search_volume", client_id, keywords=words, language=language)


# ─── The two unbilled reads (need the login, not the setting) ────────────────

def balance() -> dict:
    """{"balance", "total"} in USD, as the vendor reports them."""
    result = _results(_send("live", "user_data", None))
    money = (result[0].get("money") or {}) if result else {}
    return {"balance": money.get("balance"), "total": money.get("total")}


def coverage(location_code: int = ISRAEL) -> dict:
    """What the vendor's Labs database holds for one country: each language
    with its keyword count and results-page count. {"found": False} when the
    country is not in the list."""
    for row in _results(_send("live", "coverage", None)):
        if row.get("location_code") == location_code:
            languages = [{"code": lang.get("language_code"), "name": lang.get("language_name"), "keywords": lang.get("keywords"),
                          "serps": lang.get("serps"), "sources": lang.get("available_sources") or []}
                         for lang in row.get("available_languages") or []]
            return {"found": True, "location_code": location_code, "location": row.get("location_name"), "languages": languages}
    return {"found": False, "location_code": location_code, "languages": []}


# ─── The owner's own check (core/dataforseo_probe) ───────────────────────────

def probe_call(kind: str, host: str = "sandbox", **p) -> dict:
    """ONE call on behalf of the owner, not of a client: needs the login, not
    the setting. `host` "sandbox" = dummy data, free; "live" = real money, and
    it passes the same ceiling as everything else (counted as internal).
    {"data", "cost", "items"}; raises NotSent / Refused / Disabled."""
    if host not in HOSTS or kind in UNBILLED or kind not in ENDPOINTS or kind in ("serp_advanced", "serp_post"):
        raise ValueError(f"{kind} on {host}")
    if kind == "search_volume" and (p.get("language") or "he") in PLANNER_LANGUAGES:
        raise WrongSource("Hebrew search volumes are never read here, not even to try it")
    import time
    started = time.monotonic()
    body = _send(host, kind, _task(kind, **p), None)
    data = _parse(kind, body)
    if kind == "serp":
        data = mark_wrapped(data)
    return {"cost": cost_of(body), "seconds": round(time.monotonic() - started, 2), "data": data,
            "items": len(data) if isinstance(data, list) else None}


def probe_queue(keyword: str, language: str = "he", depth: int = SERP_DEPTH, priority: int = 1) -> dict:
    """The owner's ONE queued task (needs the login, not the setting): {"id", "cost"}."""
    return _queue(keyword, language, None, depth, priority)


def probe_collect(task_id: str) -> dict:
    """The owner's look at his queued task (not charged)."""
    return _collected(task_id, None)
