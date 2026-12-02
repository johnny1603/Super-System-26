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
}
# Google wraps result links in its own redirect (google.<tld>/goto?url=<opaque token>). A wrapped row comes back
# with Google as its `domain`, so who really holds the position is unreadable (measured live 2026-12-03: every row
# of a live results page). The vendor's QUEUE resolves these links itself at normal priority; a live call does not.
# THE RULE, whatever the method: a row that is still wrapped is never reported as Google's and never guessed —
# it keeps its position and title and gets url None, domain None and `unresolved` (`mark_wrapped`).
GOTO = re.compile(r"^https?://(?:www\.)?google\.[a-z.]+/goto\?", re.IGNORECASE)
UNBILLED = ("coverage", "user_data", "serp_get")     # the vendor's docs say these are not charged; a cost that comes back anyway is counted and said
OK = 20000                               # the vendor's success status_code
CREATED = (20000, 20100)                 # a posted task was accepted
QUEUE_WAITING = (40601, 40602)           # the vendor's "task handed" / "task in queue": not ready yet
ROW_LIMIT = 100
ISRAEL = 2376          # DataForSEO location_code
MAX_KEYWORDS_PER_CALL = 50
SERP_DEPTH = 10        # one results page: a deeper read is billed per page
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


def _http(method: str, url: str, task, auth: tuple) -> tuple:
    """(body, http status). The body is {} when it is not JSON. THE one place a request leaves."""
    import httpx
    response = httpx.request(method, url, json=[task] if method == "POST" else None, auth=auth, timeout=TIMEOUT_SECONDS)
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


def _send(host: str, kind: str, task, client_id=None, path: str = None, check: bool = True) -> dict:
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
        body, http = _http("GET" if kind in UNBILLED else "POST", HOSTS[host] + path, task, login)
        cost = cost_of(body)
    finally:
        if paid:
            dataforseo_budget.settle(held, cost, kind)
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
        return {"target": p["domain"], "limit": ROW_LIMIT, "order_by": ["rank,desc"]}
    if kind == "domain_intersection":
        return {"targets": {str(i + 1): c for i, c in enumerate((p.get("competitors") or [])[:5])},
                "exclude_targets": [p["domain"]], "limit": ROW_LIMIT}
    if kind == "search_volume":
        return {"keywords": p["keywords"], "location_code": ISRAEL, "language_code": language}
    if kind == "serp":
        return {"keyword": str(p["keyword"])[:700], "location_code": ISRAEL, "language_code": language,
                "depth": int(p.get("depth") or SERP_DEPTH)}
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
        return [{"domain": r.get("domain"), "rank": r.get("rank"), "backlinks": r.get("backlinks")} for r in _rows(body)]
    if kind == "domain_intersection":
        return [{"domain": (r.get("domain_intersection") or {}).get("1", {}).get("target_domain") or r.get("domain")}
                for r in _rows(body)]
    if kind == "search_volume":
        return {str(i.get("keyword")): {"volume": i.get("search_volume"), "competition": i.get("competition")}
                for i in _results(body) if i.get("keyword")}
    if kind == "serp":
        return [{"position": r.get("rank_absolute"), "type": r.get("type"), "domain": r.get("domain"), "url": r.get("url"),
                 "title": r.get("title")} for r in _rows(body)]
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

def _queue(keyword: str, language: str, client_id, depth: int) -> dict:
    """Post ONE results task to the vendor's queue at normal priority (which
    resolves Google's redirect links itself). {"id", "cost"}; billed now."""
    task = {**_task("serp", keyword=keyword, language=language, depth=depth), "priority": 1}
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


# ─── Client work (live only; every one refuses while off) ────────────────────

def summary(domain: str, client_id=None) -> dict:
    """Totals for one domain: backlinks, referring domains."""
    return _work("summary", client_id, domain=domain)


def referring_domains(domain: str, client_id=None) -> list:
    """The domains that link to `domain`, strongest first."""
    return _work("referring_domains", client_id, domain=domain)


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
    if host not in HOSTS or kind in UNBILLED or kind not in ENDPOINTS:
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


def probe_queue(keyword: str, language: str = "he", depth: int = SERP_DEPTH) -> dict:
    """The owner's ONE queued task (needs the login, not the setting): {"id", "cost"}."""
    return _queue(keyword, language, None, depth)


def probe_collect(task_id: str) -> dict:
    """The owner's look at his queued task (not charged)."""
    return _collected(task_id, None)
