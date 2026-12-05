"""The SEO audit: where a business stands in organic search today
(2026-12-03, docs/SEO-AUDIT.md). אורי's report; the only input is the client id.

It runs BEFORE organic targets are set (core/organic_plan stage "audit"),
because the targets depend on what it finds, and it re-runs on a schedule so
the client sees movement, not one snapshot. Six parts, each stored with what
really happened:

1. phrases     the agreed target phrases + phrases derived from what we know
               of the business. Volumes: Google Keyword Planner for Hebrew
               (dataforseo_connector.PLANNER_LANGUAGES) — never the paid vendor.
2. positions   the site's live position in Israel for every phrase. A phrase
               the site was not found for is "not_ranking" within the depth we
               read — never a made-up position.
3. page_one    who really occupies the first page for those phrases, beside
               who the client NAMED as competitors — and where the two differ.
4. technical   an on-page crawl of up to MAX_PAGES pages, the site's own
               robots / sitemap files, and Google's speed test of the homepage.
5. backlinks   the site's own link profile and who links to the page-one
               occupants but not to it: an outreach list. Links are never bought.
6. strategy    which phrases are winnable and in what order, which are not
               worth chasing and why, an abandon condition WITH A REAL DATE
               (refused without one), and the time estimate: internal and
               committed (= internal + 15%). The internal one never leaves here.

SOURCE DISCIPLINE. Every figure is `{"state", "value", "source", "at"}`:
- `measured`      a real reading, with its source and the moment it was read;
- `no_data`       the source answered and had nothing — said as that;
- `not_sent`      OUR OWN spend ceiling stopped the call (dataforseo_budget);
- `refused`       the VENDOR refused: its own words, verbatim;
- `not_connected` the source is not connected (Search Console: impressions,
                  clicks and indexation are not estimated in its place);
- `not_run` / `error`.
Nothing is ever filled in for a figure that is not `measured`. Every figure
also carries `at_israel`: the same moment in Israel time.

WHAT THE REPORT WILL SHOW IS MEASURED HERE FIRST (the owner, 2026-12-04). Added
for the redesigned report, stored beside the six parts and read by NO client
view yet:
- phrases[].monthly / .paid_click   the last twelve months, month by month, and
                the paid click price range — Keyword Planner, the same call.
- site_crawl    the WHOLE site, up to the client's page cap (client_settings
                `seo_audit_crawl_max_pages`, 300): pages no other page links
                to, click depth, internal links in and out per page, broken
                internal links. Posted with the position reads, read at the end.
- technical.speed_pages   mobile speed of the home page and up to five landing
                pages: score, LCP, CLS, and INP when real-visitor data exists.
- above         every domain that stands above the site across the audited
                phrases; for the five strongest COMPARABLE ones their link
                totals. A platform (PLATFORMS) stays in the list and is never
                compared.
- backlinks.gap up to OUTREACH_ROWS sites that link to those domains and not
                to the client, each with a quality signal.

WHERE THE PHRASES COME FROM — the client's business and nothing else:
`agreed` (the phrases agreed in the quarter goals, the approved organic plan,
or given in the sales chat), `found` (phrases the client's OWN site already
appears for) and `derived` (written from the client's file). No test phrase
and no probe can reach this list: the probe stores no phrase anywhere.

OWNERSHIP. The website specialist owns this report and everything a client
reads about organic. The Google Ads agent supplies volumes as a service
(organic_plan._planner_volumes) and nothing else.

NOT A PLUMBING TEST. scripts/dataforseo_probe.sh takes a keyword and a domain;
nothing here does. A client is never asked for a keyword, a domain or a
competitor: `run(client_id)` derives all of it.
"""
import html
import json
import re
import time
from datetime import date, datetime, timedelta, timezone

SERVICE_NAME = "seo_audit"
PREFIX = "seo_audit:"
LANGS = ("he", "en", "fr", "ar", "ru")
VIEW_PATH = "/api/client/seo-audit/view"
MAX_PHRASES = 20
MAX_DERIVED = 12
MAX_FOUND = 6                  # phrases the site ALREADY appears for, taken into the audit
MAX_PAGES = 10
MAX_COMPETITORS = 5            # the domains standing above the client whose links are read and compared
OWN_LINKING_SITES_READ = 1000  # the client's own linking sites are read this deep, so a site that already links is not listed
ABOVE_KEPT = 30                # domains kept in the "who stands above" list
SPEED_PAGES = 5                # landing pages measured for mobile speed, beside the home page
ORPHANS_LISTED = 50
# NOT COMPARABLE SITES (the owner, 2026-12-04): platforms. They stay visible in the ranking list and are never part
# of the link comparison or of the list of sites to approach.
PLATFORMS = ("youtube.com", "facebook.com", "instagram.com", "wikipedia.org", "tiktok.com", "linkedin.com", "twitter.com",
             "x.com", "pinterest.com", "google.com", "google.co.il", "waze.com", "apple.com", "amazon.com", "aliexpress.com")
# Results read per phrase. 100, the owner's decision (2026-12-03): a small business starts outside the first page on
# nearly every phrase, and at 10 a move from 80 to 25 would read "not found" twice — no movement for months.
POSITION_DEPTH = 100
OUTREACH_ROWS = 30
HISTORY_KEPT = 26              # snapshots kept for movement over time
RERUN_DAYS = 30                # audits run monthly (the owner, 2026-12-03)
MAX_DAYS_TO_ABANDON = 180
TIME_BUDGET_SECONDS = 240      # the FINISHING stage (pages, links, strategy) lives inside one request
# TWO STAGES (the owner, 2026-12-03 — a live read 100 deep took 33 s a phrase, measured): the position reads are
# POSTED to the vendor's queue and COLLECTED later by the scheduler job `seo-audit-collect` (every 5 minutes).
# An audit never hangs open: this long after sending, it is finished with what came back and the rest is
# "not checked in this run". The owner sees the bound (run_facts); the client never sees an audit in flight.
COLLECT_BOUND_MINUTES = 180
FINISH_ATTEMPTS = 2            # a finishing stage that keeps failing is dropped and said, not retried forever (it spends)
PENDING_PREFIX = "seo_audit_pending:"
# A client who was told an audit is coming holds a PROMISE. If nothing reached them this long after that line,
# the owner hears it exactly as he hears a broken price promise (core/manager_initiative). The client is not told.
TOLD_PROMISE_HOURS = 24
PROMISE_TOPIC = "seo_audit_report"
AUTO_START_SETTING = "seo_audit_auto_start"     # admin setting, default OFF: until on, the first run is the owner's
# HOW POSITIONS ARE READ is a setting: "live" or "queued". LIVE IS THE DEFAULT (the owner, 2026-12-05). NEITHER WAY IS
# PROVEN RELIABLE: for one phrase both ways returned eight country subdomains of one platform where the real page
# showed Israeli sites; for another the live read looked right and the queued audit was wrong (the documented case,
# docs/SEO-METHOD.md). So every read passes a plausibility check (`suspect_reason`) before it gives a position.
POSITION_MODE_SETTING, POSITION_MODES = "seo_audit_position_mode", ("live", "queued")
LIVE_DEPTH_SETTING, LIVE_DEPTHS = "seo_audit_live_depth", (10, 20, 30, 100)
# THE DEPTH OF A LIVE READ (the owner, 2026-12-05): a client's FIRST audit is the baseline and reads 100 deep; every
# later audit reads 30 deep. The setting is "auto" (that rule) unless the owner sets one of LIVE_DEPTHS, which then
# holds for every audit until he sets it back. "First" = no audit of this client that may be shown: a held one
# (measurement unreliable) is no baseline, so the audit that replaces it is one.
BASELINE_DEPTH, LATER_DEPTH = 100, 30
# Live reads are background work, STAGE BY STAGE: each look of the scheduler (`seo-audit-collect`, every 5 minutes)
# starts reads for this long, always at least one, and the finishing stage runs in a LATER look, never the same one.
LIVE_STAGE_SECONDS = 100
# A SINGLE READ OF A PHRASE CANNOT BE TRUSTED (the owner, 2026-12-05: the same checked address, at the same time,
# returned two different pages, whatever the way of reading). So EVERY phrase is read this many times, spread over
# the run, and its position is decided from the reads that agree (`decide`). This replaced the two-phrase agreement
# check between the two ways of reading.
READS_PER_PHRASE = 3
READ_GAP_MINUTES = 5       # a phrase is not read again sooner than this after its last read
AGREE_TOP = 5              # reads agree when the same hosts hold this many first organic places
UNSTABLE = "unstable"      # no two reads agreed: no position is reported
# THE SHAPE OF A LIVE AUDIT (the owner, 2026-12-05): the three reads that DECIDE are AGREE_DEPTH deep. Only a phrase
# they decide the client is NOT in, gets ONE deeper read (the audit's depth: 100 for a baseline, 30 later). What that
# one read finds is APPROXIMATE - a single read - stored and shown as such, never as a decided position.
AGREE_DEPTH = 10
APPROXIMATE = "approximate"
UNRELIABLE = "measurement_unreliable"
# A READ THAT DOES NOT LOOK LIKE THE PAGE IT CLAIMS TO BE is "suspect": it gives no position, no first-page table and
# no "who stands above", it does not count toward the agreement of the reads, and it reaches the owner in the run
# report with its reason. (It is not read again on the spot: the phrase's other reads, later in the run, are its retry.)
SUSPECT = "suspect"
SUSPECT_TOP = 10           # the first organic results looked at
SUSPECT_MIN_ROWS = 4       # fewer results than this say nothing either way
SUSPECT_SUBDOMAINS = 3     # this many different subdomains of ONE site holding most of them
SCRIPTS = {"hebrew": ("\u0590", "\u05ff"), "arabic": ("\u0600", "\u06ff"), "cyrillic": ("\u0400", "\u04ff")}
MEASURED, NO_DATA, NOT_SENT, REFUSED, NOT_CONNECTED, NOT_RUN, ERROR = (
    "measured", "no_data", "not_sent", "refused", "not_connected", "not_run", "error")
# on-page checks we report, and only when the crawl really returned the key
ISSUES = ("is_broken", "is_4xx_code", "is_5xx_code", "is_redirect", "broken_links", "broken_resources", "no_title",
          "no_description", "no_h1_tag", "duplicate_title", "duplicate_description", "is_http", "high_loading_time",
          # two we derive: the crawl's own has_micromarkup turned round, and the page against the sitemap WE read
          "no_structured_data", "not_in_sitemap")


class AuditError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}{': ' + detail if detail else ''}")
        self.code, self.detail = code, detail


def _five(he, en, fr, ar, ru):
    return {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _db():
    from agents.client_agent import _db as db
    return db()


# ─── Storage ─────────────────────────────────────────────────────────────────

def stored(client_id: int) -> dict:
    """{"latest": the last audit, "history": [snapshots]} — {} when there is none."""
    rows = (_db().table("app_settings").select("value").eq("key", f"{PREFIX}{int(client_id)}").limit(1).execute().data or [])
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) and value.get("latest") else {}


def _store(client_id: int, value: dict):
    _db().table("app_settings").upsert({"key": f"{PREFIX}{int(client_id)}", "value": value,
                                        "updated_at": _now().isoformat()}, on_conflict="key").execute()


def held_reason(value: dict) -> str:
    """Why a stored audit may NOT be shown to the client or quoted by an agent, "" when it may.
    HELD = the owner held it (`hold`), or it was read before positions had a recorded way of reading: every audit
    until 2026-12-05, read through the vendor's standard queue with no plausibility check, and wrong for an unknown
    part of its phrases. It stays held
    until a new audit replaces it."""
    if not value:
        return ""
    if isinstance(value.get("held"), dict):
        return str(value["held"].get("reason") or UNRELIABLE)
    return "" if (value.get("latest") or {}).get("position_mode") in POSITION_MODES else UNRELIABLE


def hold(client_id: int, note: str = "", release: bool = False) -> dict:
    """OWNER ONLY: hold the stored audit ("held, measurement unreliable") or lift a hold he set. Nothing is deleted."""
    value = stored(client_id)
    if not value:
        return {"has_audit": False}
    if release:
        value.pop("held", None)
    else:
        at = _now().isoformat()
        value["held"] = {"reason": UNRELIABLE, "note": str(note or "")[:300], "at": at, "at_israel": israel_time(at)}
    _store(client_id, value)
    return {"has_audit": True, "held": bool(held_reason(value)), "reason": held_reason(value),
            "built_at_israel": (value.get("latest") or {}).get("built_at_israel")}


def _position_mode() -> str:
    """The admin setting; anything unreadable or unknown = live. The seam the tests replace."""
    try:
        from core import admin_service
        value = admin_service.get_setting(POSITION_MODE_SETTING, "live")
    except Exception:
        value = "live"
    return value if value in POSITION_MODES else "live"


def _live_depth(client_id: int) -> int:
    """How deep this client's live reads go: the owner's setting when it is one of LIVE_DEPTHS, otherwise the rule
    (baseline 100, later 30)."""
    try:
        from core import admin_service
        value = int(admin_service.get_setting(LIVE_DEPTH_SETTING, "auto"))
    except Exception:
        value = None
    if value in LIVE_DEPTHS:
        return value
    try:
        before = stored(client_id)
    except Exception:
        before = {}
    return LATER_DEPTH if before and not held_reason(before) else BASELINE_DEPTH


def has_audit(client_id: int) -> bool:
    try:
        return bool(stored(client_id))
    except Exception:
        return False


def _pending(client_id: int) -> dict:
    """The audit IN FLIGHT for this client (sent, not yet finished), {} when none. Never a client's to read."""
    rows = (_db().table("app_settings").select("value").eq("key", f"{PENDING_PREFIX}{int(client_id)}").limit(1).execute().data or [])
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) and value.get("tasks") is not None else {}


def _store_pending(client_id: int, value):
    """Keep the audit in flight; None removes it."""
    key = f"{PENDING_PREFIX}{int(client_id)}"
    if value is None:
        _db().table("app_settings").delete().eq("key", key).execute()
    else:
        _db().table("app_settings").upsert({"key": key, "value": value, "updated_at": _now().isoformat()}, on_conflict="key").execute()


def _pending_clients() -> list:
    rows = (_db().table("app_settings").select("key").like("key", f"{PENDING_PREFIX}%").execute().data or [])
    return sorted(int(str(r["key"])[len(PENDING_PREFIX):]) for r in rows if str(r.get("key", ""))[len(PENDING_PREFIX):].isdigit())


# ─── Small pure helpers ──────────────────────────────────────────────────────

def _norm(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def _host(value: str) -> str:
    text = re.sub(r"^[a-z]+://", "", str(value or "").strip().lower()).split("/")[0].split(":")[0]
    return text[4:] if text.startswith("www.") else text


def same_site(candidate: str, domain: str) -> bool:
    a, b = _host(candidate), _host(domain)
    return bool(a and b) and (a == b or a.endswith("." + b))


def israel_time(at: str) -> str:
    """The same moment in Israel time, or "" when this machine cannot say (no zone database)."""
    try:
        from core import clock
        moment, used = clock.in_zone(at, clock.DEFAULT_ZONE)
        return moment.isoformat(timespec="seconds") if moment is not None and used == clock.DEFAULT_ZONE else ""
    except Exception:
        return ""


def stamp_israel(node):
    """Every stored record that carries a measurement time (`at`) also carries
    the same moment in Israel time. One pass over the finished audit, so a
    record built anywhere in this file cannot miss it."""
    if isinstance(node, dict):
        if isinstance(node.get("at"), str) and node["at"] and "at_israel" not in node:
            node["at_israel"] = israel_time(node["at"])
        for value in list(node.values()):
            stamp_israel(value)
    elif isinstance(node, list):
        for value in node:
            stamp_israel(value)
    return node


def comparable(domain: str) -> bool:
    """A site of its own. Platforms, marketplaces, video and reference sites are listed, never compared (docs/SEO-METHOD.md)."""
    from core import seo_method
    return not any(same_site(domain, platform) for platform in PLATFORMS) and seo_method.result_kind(domain) == "site"


def fig(state: str, value=None, source: str = "", at: str = "", **extra) -> dict:
    """ONE figure. A value exists only when the state is `measured`."""
    at = at or _now().isoformat()
    out = {"state": state, "value": value if state == MEASURED else None, "source": source, "at": at, "at_israel": israel_time(at)}
    out.update({k: v for k, v in extra.items() if v not in (None, "")})
    return out


def _guarded(call):
    """(result, state, detail). OUR ceiling and THE VENDOR's refusal are told apart here, once."""
    from core import dataforseo_budget, dataforseo_connector as dfs
    try:
        return call(), MEASURED, ""
    except dataforseo_budget.NotSent as e:
        return None, NOT_SENT, e.reason
    except dfs.Refused as e:
        return None, REFUSED, e.said
    except dfs.Disabled:
        return None, NOT_RUN, "connector_off"
    except Exception as e:
        return None, ERROR, f"{type(e).__name__}"


# ─── What we know about the client (each a seam the tests replace) ───────────

def _domain(client_id: int) -> str:
    from agents import seo_agent
    return _host(seo_agent._client_domain(client_id) or "")


def _grounding(client_id: int) -> dict:
    """What the business sells, where, and how it talks — from what we hold. Never the client's budget."""
    from core import organic_plan
    out = {"business": organic_plan._business(client_id)}
    try:
        from core import client_knowledge
        out["knowledge"] = client_knowledge.profile(client_id, "website")
    except Exception:
        pass
    return out


def _agreed(client_id: int) -> list:
    """The target phrases already agreed or given by the client, in that order."""
    from core import organic_plan, quarter_goals
    words, seen = [], set()
    for source in (lambda: (quarter_goals.agreed(client_id) or {}).get("keywords") or [],
                   lambda: organic_plan.approved_keywords(client_id),
                   lambda: quarter_goals.suggested_keywords(client_id)):
        try:
            found = source()
        except Exception:
            found = []
        for word in found:
            if _norm(word) and _norm(word) not in seen:
                seen.add(_norm(word))
                words.append(str(word).strip())
    return words


def _believed(client_id: int) -> list:
    """The competitors the CLIENT named (never research of ours): [{"name", "domain"}]."""
    try:
        from core import client_knowledge
        listed = (client_knowledge.profile(client_id, "website") or {}).get("competitors") or []
    except Exception:
        return []
    return [{"name": str(c.get("name") or ""), "domain": _host(c.get("url") or "")}
            for c in listed if isinstance(c, dict) and c.get("source") == "named by the client"]


def _zone(client_id: int) -> str:
    from core import clock
    try:
        from agents.client_agent import get_client
        return clock.zone_of(get_client(client_id) or {})
    except Exception:
        return clock.DEFAULT_ZONE


def _fetch(url: str) -> tuple:
    """(status, text) of ONE anonymous GET to the client's own site."""
    import httpx
    response = httpx.get(url, timeout=10, follow_redirects=True, headers={"User-Agent": "uallak-site-check"})
    return response.status_code, response.text[:400000]


# ─── Part 1: the phrases ─────────────────────────────────────────────────────

PHRASE_SYSTEM = f"""You are a senior SEO consultant. From what we know about ONE small business in Israel, list the search
phrases its real customers would type into Google, in the client's language.
Use ONLY what the data says the business sells and where it operates. Never invent a service, a product or a city.
Mix: what it sells, what it sells + where it operates (only places the data names), and how a customer who does not know
the business would describe the need. Each phrase: at most 6 words, the way people type, no brand names of others.
Do not repeat a phrase in already_agreed. At most {MAX_DERIVED} phrases; fewer when the data supports fewer.
For each, why: at most 12 words, why a customer of THIS business would type it.
Return JSON only: {{"phrases": [{{"phrase": "", "why": ""}}]}}"""


def _derive(client_id: int, lang: str, agreed: list) -> list:
    from core import claude_json
    from core.model_routing import TIER_MODELS
    payload = {"language": lang, "already_agreed": agreed, **_grounding(client_id)}
    raw = claude_json.safe_claude_json_call(PHRASE_SYSTEM, json.dumps(payload, ensure_ascii=False, default=str), max_tokens=1500,
                                            model=TIER_MODELS["standard"], client_id=client_id, cost_category="claude_seo_report")
    out = []
    for item in (raw or {}).get("phrases") or []:
        if isinstance(item, dict) and 2 <= len(_norm(item.get("phrase"))) <= 70:
            out.append({"phrase": re.sub(r"\s+", " ", str(item["phrase"])).strip(), "why": _clean(item.get("why"), 120)})
    return out[:MAX_DERIVED]


def _volumes(client_id: int, lang: str, words: list) -> tuple:
    """({normalised phrase: Keyword Planner's row}, the state of the read, its
    detail, the source, the planner's own record). A row: {"volume", "monthly":
    [{"year", "month", "searches"}], "low_bid", "high_bid"} — the months and
    the bids exist only where Keyword Planner is the source."""
    from core import dataforseo_connector as dfs, organic_plan
    if lang in dfs.PLANNER_LANGUAGES:
        rows, record = organic_plan._planner_volumes(client_id, words, with_bids=True)
        state = record.get("state") or ERROR
        failed = state in organic_plan.VOLUME_STATES_FAILED
        return ({_norm(k): v for k, v in (rows or {}).items() if isinstance(v, dict)},
                ({"refused": REFUSED, "not_sent": NOT_SENT}.get(state, ERROR) if failed else MEASURED),
                str(record.get("error") or "")[:300], "keyword_planner", record)
    rows, state, detail = _guarded(lambda: dfs.keyword_volumes(words, lang, client_id=client_id))
    return ({_norm(k): {"volume": v.get("volume")} for k, v in (rows or {}).items()}, state, detail, "search_data", {})


def _ranking_now(client_id: int, domain: str, lang: str) -> tuple:
    """(phrases the site already appears for, best first; the state of the read).
    Only the PHRASE is taken: its position is measured live with the others."""
    from core import dataforseo_connector as dfs
    got, state, _ = _guarded(lambda: dfs.ranked_keywords(domain, lang, client_id=client_id, limit=20))
    rows = sorted((r for r in got or [] if r.get("keyword") and isinstance(r.get("position"), int)), key=lambda r: r["position"])
    return [str(r["keyword"]).strip() for r in rows][:MAX_FOUND], state


def build_phrases(client_id: int, lang: str, domain: str = "") -> dict:
    agreed = _agreed(client_id)
    found, found_state = _ranking_now(client_id, domain, lang) if domain else ([], NOT_RUN)
    try:
        derived = _derive(client_id, lang, agreed + [w for w in found if w not in agreed])
        derive_state = MEASURED
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: phrases not derived ({type(e).__name__})")
        derived, derive_state = [], ERROR
    rows, seen = [], set()
    for origin, items in (("agreed", [{"phrase": w, "why": ""} for w in agreed]),
                          ("found", [{"phrase": w, "why": ""} for w in found]), ("derived", derived)):
        for item in items:
            if _norm(item["phrase"]) not in seen and len(rows) < MAX_PHRASES:
                seen.add(_norm(item["phrase"]))
                rows.append({"phrase": item["phrase"], "origin": origin, "why": item["why"]})
    at = _now().isoformat()
    volumes, state, detail, source, record = (_volumes(client_id, lang, [r["phrase"] for r in rows]) if rows
                                              else ({}, NO_DATA, "", "", {}))
    planner = source == "keyword_planner"
    for row in rows:
        got = volumes.get(_norm(row["phrase"])) or {}
        value = got.get("volume")
        if state != MEASURED:
            row["volume"] = fig(state, source=source, at=at, said=detail)
        elif value is None:
            row["volume"] = fig(NO_DATA, source=source, at=at)
        else:
            row["volume"] = fig(MEASURED, int(value), source, at)
        # The last twelve months, month by month, and the paid click price range: Keyword Planner's, the same call.
        months = [m for m in got.get("monthly") or [] if isinstance(m, dict)][-12:]
        if not planner:
            row["monthly"] = fig(NOT_RUN, source=source, at=at, said="monthly volumes are read from Keyword Planner only")
            row["paid_click"] = fig(NOT_RUN, source=source, at=at, said="click prices are read from Keyword Planner only")
            continue
        if state != MEASURED:
            row["monthly"] = fig(state, source=source, at=at, said=detail)
            row["paid_click"] = fig(state, source=source, at=at, said=detail)
            continue
        row["monthly"] = fig(MEASURED, months, source, at) if months else fig(NO_DATA, source=source, at=at)
        low, high = got.get("low_bid"), got.get("high_bid")
        if low is not None or high is not None:
            row["paid_click"] = fig(MEASURED, {"low": low, "high": high, "currency": record.get("currency") or ""}, source, at)
        else:
            row["paid_click"] = fig(NO_DATA, source=source, at=at, said=record.get("bids_reason") or "")
    return {"rows": rows, "derive_state": derive_state, "found_state": found_state, "volume_source": source}


# ─── Part 2: where the site stands ───────────────────────────────────────────

def _script(text: str) -> str:
    """The script a phrase is written in, when it is one whose absence from the titles means something."""
    counts = {name: sum(1 for ch in str(text or "") if low <= ch <= high) for name, (low, high) in SCRIPTS.items()}
    best = max(counts, key=counts.get)
    return best if counts[best] else ""


def suspect_reason(rows: list, phrase: str) -> dict:
    """THE PLAUSIBILITY CHECK, run on every position read (no call, no cost). {} when the read looks like a results
    page for this phrase; otherwise the reason:
    - `one_site_many_subdomains`: most of the first organic results are different subdomains of ONE site (the
      documented case: eight country subdomains of one platform for a Hebrew phrase searched from Israel);
    - `titles_not_in_query_language`: the phrase is written in Hebrew, Arabic or Cyrillic and most of the first
      organic titles hold no letter of that script. (A phrase in Latin letters is not checked this way: the script
      does not tell English from French.)"""
    from core import seo_method
    organic = sorted((r for r in rows or [] if isinstance(r, dict) and r.get("type") == "organic" and r.get("position")
                      and not r.get("unresolved") and _host(r.get("domain") or r.get("url"))), key=lambda r: int(r["position"]))[:SUSPECT_TOP]
    if len(organic) < SUSPECT_MIN_ROWS:
        return {}
    top = [_host(r.get("domain") or r.get("url")) for r in organic]
    sites = {}
    for host in top:
        sites.setdefault(seo_method.registrable(host), []).append(host)
    for site, hosts in sites.items():
        if len(hosts) * 2 > len(top) and len(set(hosts)) >= SUSPECT_SUBDOMAINS:
            return {"reason": "one_site_many_subdomains", "site": site, "hosts": sorted(set(hosts)), "share": f"{len(hosts)} of {len(top)}", "top": top}
    script = _script(phrase)
    titles = [str(r.get("title") or "") for r in organic if str(r.get("title") or "").strip()]
    if script and len(titles) >= SUSPECT_MIN_ROWS:
        low, high = SCRIPTS[script]
        matching = sum(1 for title in titles if any(low <= ch <= high for ch in title))
        if matching * 2 < len(titles):
            return {"reason": "titles_not_in_query_language", "script": script, "share": f"{matching} of {len(titles)} titles in {script}", "top": top}
    return {}


def locate(items: list, domain: str, hosts: dict = None) -> dict:
    """THE ONE MATCHER: where the client stands in one results page, for the queued audit, the live check and the
    owner's comparison alike (docs/SEO-METHOD.md, "What position means").
    `organic` = the client's organic results, best first; `position` is the place AMONG THE ORGANIC RESULTS.
    `elsewhere` = the client inside another element (images, products, video, an ad...): noted, never a position.
    With `hosts` every host of the client counts; without, the main domain and what is under it."""
    def ours(value) -> bool:
        return bool(_host(value)) and (same_site(value, domain) or _is_own(value, hosts))
    organic, elsewhere = [], []
    for r in items or []:
        if not isinstance(r, dict) or r.get("unresolved"):
            continue
        target = r.get("domain") or r.get("url")
        if r.get("type") == "organic":
            if r.get("position") and ours(target):
                organic.append({"position": int(r["position"]), "absolute": r.get("absolute"), "host": _host(target), "url": r.get("url") or "",
                                **({"host_from": r["host_from"]} if r.get("host_from") else {})})
            continue
        for inner in [r] + [i for i in r.get("inside") or [] if isinstance(i, dict)]:
            if ours(inner.get("domain") or inner.get("url")):
                elsewhere.append({"type": r.get("type"), "absolute": r.get("absolute"), "as": inner.get("in") or "the element itself",
                                  "host": _host(inner.get("domain") or inner.get("url")), "url": inner.get("url") or ""})
    return {"organic": sorted(organic, key=lambda o: o["position"]), "elsewhere": elsewhere}


def _position_row(phrase: str, got: list, domain: str, at: str, depth: int = POSITION_DEPTH) -> dict:
    """One phrase's results page → where the site stands and who is on page one."""
    from core import dataforseo_connector as dfs
    row = {"phrase": phrase, "at": at, "source": "search_results", "depth": depth}
    organic = [r for r in got or [] if r.get("type") == "organic" and r.get("position")]
    # A row whose real address did not come back (Google's redirect link, unresolved) is nobody's: never the
    # client's, never a competitor's, never Google's.
    blind = [r for r in organic if r.get("unresolved") or dfs.GOTO.match(str(r.get("url") or ""))
             or not _host(r.get("domain") or r.get("url"))]
    readable = [r for r in organic if r not in blind]
    doubt = suspect_reason(readable, phrase)
    if doubt:
        # not used for a position: no place, no first-page table, nobody "above" comes from a read like this
        row.update(state=SUSPECT, detail=doubt["reason"], suspect=doubt,
                   read={"items": len(got or []), "organic": len(organic), "hidden": len(blind),
                         "restored": sum(1 for r in organic if r.get("from_web"))})
        return row
    found = locate([r for r in got or [] if r not in blind], domain)
    own = found["organic"][0] if found["organic"] else None
    if found["elsewhere"]:
        row["in_other_elements"] = found["elsewhere"]           # a note beside the position, never a position
    if own:
        row.update(state="ranking", position=int(own["position"]), url=own.get("url") or "")
    elif blind:
        # the site may be behind one of the unreadable rows: "not found" would be a claim we cannot make
        row.update(state=NO_DATA, detail="addresses_hidden", hidden=len(blind))
    else:
        row["state"] = "not_ranking"
    row["page_one"] = [{"position": int(r["position"]), "domain": _host(r.get("domain") or r.get("url")),
                        "title": str(r.get("title") or "")[:120], **({"from_web": True} if r.get("from_web") else {})}
                       for r in readable if int(r["position"]) <= 10]
    row["page_one_hidden"] = sum(1 for r in blind if int(r["position"]) <= 10)
    # What KIND of results the page shows (every type the read returned, counted) and the address of each first-page
    # result: the arena reading (core/seo_method) needs both. Stored beside the page, never replacing it.
    kinds = {}
    for r in got or []:
        if r.get("type"):
            kinds[str(r["type"])] = kinds.get(str(r["type"]), 0) + 1
    # `restored` = organic results the vendor marked as restored from a poisoned page (`from_web`). The result form
    # the audit reads documents no such mark: 0 here does not say the page was clean.
    row["read"] = {"items": len(got or []), "organic": len(organic), "hidden": len(blind),
                   "restored": sum(1 for r in organic if r.get("from_web"))}
    row["serp"] = {"types": kinds, "urls": {str(int(r["position"])): str(r.get("url") or "")[:300] for r in readable
                                           if int(r["position"]) <= 10 and r.get("url")}}
    # WHO STANDS ABOVE THE SITE for this phrase: every readable domain placed better than it — all of the results we
    # read when the site was not found in them. Not said at all when an address was hidden (the site may be behind it).
    if row["state"] in ("ranking", "not_ranking"):
        limit = row.get("position") or depth + 1
        best = {}
        for r in readable:
            site = _host(r.get("domain") or r.get("url"))
            if int(r["position"]) < limit and not same_site(site, domain):
                best[site] = min(best.get(site, int(r["position"])), int(r["position"]))
        row["above"] = [{"domain": d, "position": p} for d, p in sorted(best.items(), key=lambda kv: kv[1])]
    return row


def queue_positions(client_id: int, lang: str, phrases: list) -> list:
    """STAGE 1. Post one position read per phrase to the vendor's queue. A
    phrase that could not be posted gets its final row now (not sent = our
    ceiling; refused = the vendor's words); the others carry the task id."""
    from core import dataforseo_connector as dfs
    tasks = []
    for phrase in phrases:
        at = _now().isoformat()
        got, state, detail = _guarded(lambda p=phrase: dfs.queue_positions(p, lang, client_id=client_id, depth=POSITION_DEPTH))
        # the request as it was sent (never the phrase twice): what a later "why does this differ" needs
        sent = {k: v for k, v in dfs._task("serp", keyword=phrase, language=lang, depth=POSITION_DEPTH).items() if k != "keyword"}
        task = {"phrase": phrase, "sent_at": at, "sent": {**sent, "method": "queue", "priority": 1}}
        if state == MEASURED and (got or {}).get("id"):
            task.update(id=got["id"], cost=got.get("cost"))
        else:
            task["row"] = {"phrase": phrase, "state": ERROR if state == MEASURED else state, "detail": detail, "at": at,
                           "source": "search_results", "depth": POSITION_DEPTH}
        tasks.append(task)
    return tasks


def live_tasks(lang: str, phrases: list, depth: int) -> list:
    """LIVE MODE, stage 1: nothing is sent yet. One task a phrase; `read_live` reads them look by look."""
    from core import dataforseo_connector as dfs
    at = _now().isoformat()
    return [{"phrase": phrase, "sent_at": at, "mode": "live", "reads": [],
             "sent": {**{k: v for k, v in dfs._live_task(phrase, lang, depth).items() if k != "keyword"}, "method": "live"}}
            for phrase in phrases]


def _top_set(read: dict) -> frozenset:
    """The hosts holding the first AGREE_TOP organic places of one read, as a set."""
    return frozenset(p["domain"] for p in sorted(read.get("page_one") or [], key=lambda p: p["position"])[:AGREE_TOP])


def _read_summary(read: dict) -> dict:
    return {"at": read.get("at"), "state": read.get("state"), "position": read.get("position"), "detail": read.get("detail") or "",
            "top": [p["domain"] for p in sorted(read.get("page_one") or [], key=lambda p: p["position"])[:AGREE_TOP]]
                   or ((read.get("suspect") or {}).get("top") or [])[:AGREE_TOP]}


def decide(phrase: str, reads: list, depth: int, wanted: int = None) -> dict:
    """THE POSITION OF ONE PHRASE, DECIDED FROM ITS READS (the owner, 2026-12-05: one read cannot be trusted - the
    same checked address returned different pages at the same moment).
    - A read counts only when it gave a page (found or not found). A suspect read, a refused one, one whose addresses
      were hidden: kept, never counted.
    - When at least TWO counted reads show the same hosts in the first AGREE_TOP organic places (as a set), the phrase
      is decided from those reads: found when at least half of them found the client, at the MEDIAN of the places
      they found it (of two, the worse one); otherwise not found.
    - When no two agree the phrase is UNSTABLE: no position, the reads are kept, the owner's run report lists it.
    Every read is stored on the row (`reads`), whole."""
    wanted = READS_PER_PHRASE if wanted is None else wanted
    if wanted <= 1 and reads:
        return dict(reads[0])
    counted = [r for r in reads if r.get("state") in ("ranking", "not_ranking") and "page_one" in r]
    groups = {}
    for read in counted:
        groups.setdefault(_top_set(read), []).append(read)
    best = max(groups.values(), key=len) if groups else []
    summary = [_read_summary(r) for r in reads]
    if len(best) >= 2:
        found = sorted(int(r["position"]) for r in best if r["state"] == "ranking")
        if found and len(found) * 2 >= len(best):
            median = found[len(found) // 2]                       # of two the worse one, of three the middle one
            base = min((r for r in best if r["state"] == "ranking"), key=lambda r: abs(int(r["position"]) - median))
            row = {**base, "position": median}
        else:
            row = dict(next(r for r in best if r["state"] == "not_ranking"))
        row.update(reads=reads, decided={"agreeing": len(best), "of": len(reads), "found_in": len(found), "positions": found,
                                         "top": sorted(_top_set(best[0])), "reads": summary})
        return row
    last = reads[-1] if reads else {}
    row = {"phrase": phrase, "at": last.get("at") or _now().isoformat(), "source": "search_results", "depth": depth, "reads": reads,
           "decided": {"agreeing": len(best), "of": len(reads), "reads": summary}}
    suspects = [r for r in reads if r.get("state") == SUSPECT]
    failures = [r for r in reads if r.get("state") not in ("ranking", "not_ranking", SUSPECT)]
    if not counted and suspects:
        row.update(state=SUSPECT, detail=suspects[0].get("detail"), suspect=suspects[0].get("suspect"))
    elif not counted and failures:
        row.update({k: v for k, v in failures[-1].items() if k in ("state", "detail", "hidden", "vendor_last")})
    else:
        row.update(state=UNSTABLE, detail="no_two_reads_agree")
    return row


def _take(task: dict, read: dict, depth: int):
    """One more read of a phrase; when it has them all, its row is decided."""
    read["sent"] = task.get("sent") or {}
    task.setdefault("reads", []).append(read)
    if len(task["reads"]) >= READS_PER_PHRASE:
        task["row"] = decide(task["phrase"], task["reads"], depth)
        if READS_PER_PHRASE > 1:
            task["row"]["sent"] = task.get("sent") or {}


def _with_deep(decided: dict, deep: dict, depth: int) -> dict:
    """The row of a phrase the three reads decided the client is not in the first AGREE_DEPTH for, after its ONE deeper
    read. A place that read found is `approximate` (state APPROXIMATE, no `position`): one read is not a decision.
    A deeper read that contradicts the decision (it shows the client inside the first AGREE_DEPTH), is suspect or
    could not be made changes nothing: the decided row stands and the read is kept beside it."""
    row = dict(decided)
    place = int(deep["position"]) if deep.get("state") == "ranking" and deep.get("position") else None
    row["deep_read"] = {"at": deep.get("at"), "depth": depth, "state": deep.get("state"), "detail": deep.get("detail") or "",
                        "position": place, "single_read": True, "read": deep}
    if place and place > AGREE_DEPTH:
        row.update(state=APPROXIMATE, depth=depth,
                   approximate={"position": place, "depth": depth, "at": deep.get("at"), "single_read": True,
                                "url": deep.get("url"), "host": deep.get("host")})
    elif place:
        row["deep_read"]["contradicts_decision"] = True
    elif deep.get("state") == "not_ranking":
        row.update(depth=depth)                      # not found that deep either - by one read, kept in `deep_read`
    return row


def _minutes_since(at: str) -> float:
    try:
        return (_now() - datetime.fromisoformat(at)).total_seconds() / 60
    except (ValueError, TypeError):
        return float(READ_GAP_MINUTES)


def read_live(client_id: int, lang: str, domain: str, tasks: list, depth: int) -> bool:
    """LIVE MODE, one look. Every phrase is read READS_PER_PHRASE times, SPREAD OVER THE RUN: the phrase with the
    fewest reads goes first, and a phrase is not read again before READ_GAP_MINUTES have passed since its last read.
    A look reads for LIVE_STAGE_SECONDS at most, and at least one read when one is due. Each read passes the plausibility
    check and the same ceilings as every paid call; a read that could not be made is kept as a read that does not
    count, and is not sent again. The deciding reads are AGREE_DEPTH deep; `depth` is the ONE deeper read of a phrase
    they decided the client is not in (`_with_deep`). True when every phrase has its row."""
    from core import dataforseo_connector as dfs
    started, made = time.time(), 0
    deep_depth, depth = int(depth or AGREE_DEPTH), AGREE_DEPTH
    while True:
        due = [t for t in tasks if not t.get("row") and (not t.get("reads") or _minutes_since(t["reads"][-1].get("at")) >= READ_GAP_MINUTES)]
        if not due or (made and time.time() - started > LIVE_STAGE_SECONDS):
            break
        task = min(due, key=lambda t: len(t.get("reads") or []))
        at = _now().isoformat()
        if task.get("decided"):
            got, state, detail = _guarded(lambda t=task: dfs.live_positions(t["phrase"], lang, client_id=client_id, depth=deep_depth))
            if state == MEASURED:
                deep = _position_row(task["phrase"], got.get("rows"), domain, at, deep_depth)
                task["cost"] = round(float(task.get("cost") or 0) + float(got.get("cost") or 0), 6)
            else:
                deep = {"phrase": task["phrase"], "state": state, "detail": detail, "at": at, "source": "search_results", "depth": deep_depth}
            task["row"] = _with_deep(task.pop("decided"), deep, deep_depth)
            task["collected_at"] = at
            made += 1
            continue
        got, state, detail = _guarded(lambda t=task: dfs.live_positions(t["phrase"], lang, client_id=client_id, depth=depth))
        if state == MEASURED:
            read = _position_row(task["phrase"], got.get("rows"), domain, at, depth)
            task["cost"] = round(float(task.get("cost") or 0) + float(got.get("cost") or 0), 6)
        else:
            read = {"phrase": task["phrase"], "state": state, "detail": detail, "at": at, "source": "search_results", "depth": depth}
        _take(task, read, depth)
        if deep_depth > AGREE_DEPTH and (task.get("row") or {}).get("state") == "not_ranking":
            task["decided"] = task.pop("row")          # decided: not in the first ten. One deeper read is due.
        task["collected_at"] = at
        made += 1
    return all(t.get("row") for t in tasks)


def collect_positions(client_id: int, domain: str, tasks: list, final: bool, lang: str = None) -> bool:
    """QUEUED MODE, one look. Fills what is ready. A phrase is read READS_PER_PHRASE times here too: when one read
    comes back the next is posted (so they are spread over the run, never back to back). With `final` (the bound has
    passed) a phrase is decided from the reads it has; with none it is closed: "not checked in this run" while the
    vendor only says it is waiting, its own words when it says anything else. True when every task has its row."""
    from core import dataforseo_connector as dfs
    for task in tasks:
        if task.get("row"):
            continue
        at = _now().isoformat()
        got, state, detail = _guarded(lambda t=task: dfs.collect_positions(t["id"], client_id=client_id))
        if state == MEASURED and got.get("ready"):
            _take(task, _position_row(task["phrase"], got.get("rows"), domain, at), POSITION_DEPTH)
            task["collected_at"] = at
            if task.get("row"):
                continue
            again, again_state, again_detail = (_guarded(lambda t=task: dfs.queue_positions(t["phrase"], lang, client_id=client_id, depth=POSITION_DEPTH))
                                                if lang and not final else (None, NOT_RUN, "queue_bound"))
            if again_state == MEASURED and (again or {}).get("id"):
                task.update(id=again["id"], cost=round(float(task.get("cost") or 0) + float(again.get("cost") or 0), 6))
            else:
                # the next read could not be posted: the phrase is decided from what it has
                task["reads"].append({"phrase": task["phrase"], "state": ERROR if again_state == MEASURED else again_state,
                                      "detail": again_detail, "at": at, "source": "search_results", "depth": POSITION_DEPTH})
                task["row"] = decide(task["phrase"], task["reads"], POSITION_DEPTH)
            continue
        waiting = state == MEASURED and (got.get("waiting") or got.get("code") is None)
        task["last"] = {"state": NOT_RUN if state == MEASURED else state, "at": at, "waiting": bool(waiting),
                        "said": (f'{got.get("code")}: {got.get("said")}' if state == MEASURED else detail)}
        if final:
            if task.get("reads"):
                task["row"] = decide(task["phrase"], task["reads"], POSITION_DEPTH)
                continue
            closed = {"phrase": task["phrase"], "at": at, "source": "search_results", "depth": POSITION_DEPTH}
            if state == MEASURED and not waiting:
                closed.update(state=REFUSED, detail=str(got.get("said") or ""))        # the vendor's own words about the task
            elif state == MEASURED:
                closed.update(state=NOT_RUN, detail="queue_bound", vendor_last=task["last"]["said"])
            else:
                closed.update(state=state, detail=detail)
            task["row"] = closed
    return all(task.get("row") for task in tasks)


# ─── Part 3: who is on page one ──────────────────────────────────────────────

def apply_hosts(positions: list, hosts: dict, domain: str) -> list:
    """THE MATCHER LOOKS FOR EVERY HOST OF THE CLIENT, not the main domain alone (client 27, 2026-12-04: the site was
    indexed under its platform address, so the audit stored "not found in the first 100" for phrases it ranks 2nd
    for, and listed its own platform address as another site). A row that did not find the main domain but found
    another host of the client IS RANKING, under that host, and says so. The client's hosts leave the lists of
    others. Returns what was seen of the client's other hosts: [{"host", "phrase", "position"}]."""
    seen = []
    for row in positions or []:
        if "page_one" not in row:
            continue
        hits = sorted((h for h in (row.get("above") or []) + [{"domain": p["domain"], "position": p["position"]} for p in row["page_one"]]
                       if h.get("domain") and not same_site(h["domain"], domain) and _is_own(h["domain"], hosts)),
                      key=lambda h: h["position"])
        for hit in {h["domain"]: h for h in reversed(hits)}.values():
            seen.append({"host": hit["domain"], "phrase": row["phrase"], "position": hit["position"]})
        if hits and (row.get("state") == "not_ranking" or (row.get("state") == "ranking" and hits[0]["position"] < row["position"])):
            best = hits[0]
            if row.get("state") == "ranking":
                row["main_host_position"] = row["position"]
            row.update(state="ranking", position=int(best["position"]), host=best["domain"], via_other_host=True,
                       url=((row.get("serp") or {}).get("urls") or {}).get(str(best["position"]), ""))
        elif row.get("state") == "ranking":
            row.setdefault("host", _host(domain))
        row["page_one"] = [p for p in row["page_one"] if not _is_own(p["domain"], hosts) or same_site(p["domain"], domain)]
        if "above" in row:
            limit = row.get("position") or POSITION_DEPTH + 1
            row["above"] = [h for h in row["above"] if not _is_own(h["domain"], hosts) and h["position"] < limit]
    return seen


def build_two_hosts(domain: str, hosts: dict, positions: list, seen: list) -> dict:
    """A TECHNICAL ISSUE when the client's pages show in the results under two hosts: which host ranks for what, and
    whether the other host redirects or declares a canonical to the main domain - from the real visit in `hosts`."""
    at = _now().isoformat()
    ranking = {}
    for row in positions or []:
        if row.get("state") == "ranking":
            entry = ranking.setdefault(row.get("host") or _host(domain), {"host": row.get("host") or _host(domain), "phrases": [], "best": row["position"]})
            entry["phrases"].append(row["phrase"])
            entry["best"] = min(entry["best"], row["position"])
    others = sorted({s["host"] for s in seen})
    visits = {r["host"]: r for r in (hosts or {}).get("rows") or []}
    main = _host(domain)
    main_at = {r["phrase"]: (r.get("main_host_position") if r.get("via_other_host") else r.get("position"))
               for r in positions or [] if r.get("state") == "ranking"}
    outranks = [{"phrase": s["phrase"], "host": s["host"], "position": s["position"], "main_position": main_at.get(s["phrase"])}
                for s in seen if main_at.get(s["phrase"]) is None or s["position"] < main_at[s["phrase"]]]
    return {"state": MEASURED, "source": "search_results", "at": at, "at_israel": israel_time(at), "issue": bool(others),
            # another host of the client standing ABOVE its main domain: the top technical issue (the strategy reads it)
            "priority": "top" if outranks else "normal", "outranks_main": outranks,
            "ranking_hosts": sorted(ranking.values(), key=lambda e: e["best"]),
            "seen_under_other_hosts": seen,
            "other_hosts": [{"host": h, "visited": (visits.get(h) or {}).get("state") == MEASURED,
                             "redirects_to_main": same_site((visits.get(h) or {}).get("redirects_to") or "-", main) if (visits.get(h) or {}).get("state") == MEASURED else None,
                             "canonical_to_main": same_site((visits.get(h) or {}).get("canonical_host") or "-", main) if (visits.get(h) or {}).get("state") == MEASURED else None,
                             "self_canonical": ((visits.get(h) or {}).get("canonical_host") == h) if (visits.get(h) or {}).get("state") == MEASURED else None,
                             "source": "site_visit", "at": (visits.get(h) or {}).get("at") or at,
                             "at_israel": (visits.get(h) or {}).get("at_israel") or israel_time(at)} for h in others],
            "unconfirmed_same_name": [r["host"] for r in (hosts or {}).get("rows") or [] if r.get("seen_in") == "same_name" and not r.get("own")]}


def _is_own(candidate: str, hosts: dict) -> bool:
    from core import seo_method
    return bool(hosts) and seo_method.is_own(candidate, hosts)


def build_page_one(client_id: int, domain: str, positions: list, hosts: dict = None, phrases: list = None) -> dict:
    checked = [r for r in positions if "page_one" in r]          # every phrase whose results page was really read
    read = checked
    if phrases is not None:
        # a domain's count stands only on phrases people are MEASURED to search (a phrase with no measured volume
        # would let a site "hold the first page" of searches nobody makes)
        measured = {_norm(p["phrase"]) for p in phrases if (p.get("volume") or {}).get("state") == MEASURED and (p["volume"].get("value") or 0) > 0}
        checked = [r for r in checked if _norm(r["phrase"]) in measured]
    tally = {}
    for row in checked:
        for hit in row.get("page_one") or []:
            # the client's OTHER hosts (a platform or staging address of the same site) are never a competitor
            if hit["domain"] and not same_site(hit["domain"], domain) and not _is_own(hit["domain"], hosts):
                entry = tally.setdefault(hit["domain"], {"domain": hit["domain"], "phrases": set(), "best": hit["position"]})
                entry["phrases"].add(row["phrase"])
                entry["best"] = min(entry["best"], hit["position"])
    actual = sorted(({"domain": e["domain"], "phrases": len(e["phrases"]), "of": len(checked), "best": e["best"]}
                     for e in tally.values() if comparable(e["domain"])), key=lambda e: (-e["phrases"], e["best"], e["domain"]))[:8]
    believed = _believed(client_id)
    on_page_one = set(tally)
    named = [b for b in believed if b["domain"]]
    return {"state": MEASURED if read else NO_DATA, "at": _now().isoformat(), "source": "search_results",
            "phrases_checked": len(read), "phrases_counted": len(checked), "actual": actual, "believed": believed,
            # platforms and marketplaces on the first page: listed here, never among the competitors
            "platforms": _platform_rows(tally, len(checked)),
            "counted_over": "phrases with a measured search volume" if phrases is not None else "every phrase read",
            "hidden": sum(r.get("page_one_hidden") or 0 for r in read),         # first-page rows with no readable address
            "believed_not_on_page_one": [b for b in named if not any(same_site(d, b["domain"]) for d in on_page_one)],
            "actual_not_named": [a for a in actual if not any(same_site(a["domain"], b["domain"]) for b in named)]}


def _platform_rows(tally: dict, of: int) -> list:
    """Platforms on the first page, the subdomains of one platform as ONE row (fr.pinterest.com + ar.pinterest.com)."""
    from core import seo_method
    merged = {}
    for name, entry in tally.items():
        if comparable(name):
            continue
        site = seo_method.registrable(name)
        row = merged.setdefault(site, {"domain": site, "phrases": set(), "best": entry["best"], "hosts": set(),
                                       "kind": seo_method.result_kind(name)})
        row["phrases"] |= entry["phrases"]
        row["hosts"].add(name)
        row["best"] = min(row["best"], entry["best"])
    return sorted(({"domain": r["domain"], "kind": r["kind"], "phrases": len(r["phrases"]), "of": of, "best": r["best"],
                    "hosts": sorted(r["hosts"])} for r in merged.values()), key=lambda r: (-r["phrases"], r["best"], r["domain"]))


def build_above(domain: str, positions: list) -> dict:
    """Every domain standing above the site across the audited phrases, the
    most phrases first. Platforms stay in the list, marked not comparable."""
    checked = [r for r in positions if "above" in r]
    tally = {}
    for row in checked:
        for hit in row["above"]:
            entry = tally.setdefault(hit["domain"], {"domain": hit["domain"], "phrases": 0, "best": hit["position"]})
            entry["phrases"] += 1
            entry["best"] = min(entry["best"], hit["position"])
    rows = sorted(tally.values(), key=lambda e: (-e["phrases"], e["best"], e["domain"]))
    at = _now().isoformat()
    return {"state": MEASURED if checked else NO_DATA, "at": at, "at_israel": israel_time(at), "source": "search_results",
            "phrases_checked": len(checked), "depth": POSITION_DEPTH, "domains": len(rows),
            "rows": [{**e, "of": len(checked), "comparable": comparable(e["domain"])} for e in rows[:ABOVE_KEPT]],
            "not_comparable": "platforms: listed, never part of the link comparison"}


# ─── The whole site: internal links ──────────────────────────────────────────

def _crawl_cap(client_id: int) -> int:
    from core import dataforseo_connector as dfs
    try:
        from core import client_settings
        return int(client_settings.get(client_id)["seo_audit_crawl_max_pages"])
    except Exception:
        return dfs.CRAWL_PAGES_DEFAULT


def queue_crawl(client_id: int, domain: str) -> dict:
    """STAGE 1. Post the crawl of the whole site, bounded by the client's page
    cap. {"id", "cost", "max_pages", "sent_at"}, or {"state", "detail"} when it
    was not posted (not sent = our ceiling; refused = the vendor's words)."""
    from core import dataforseo_connector as dfs
    at, cap = _now().isoformat(), _crawl_cap(client_id)
    got, state, detail = _guarded(lambda: dfs.queue_crawl(domain, client_id=client_id, max_pages=cap))
    if state == MEASURED and (got or {}).get("id"):
        return {"id": got["id"], "cost": got.get("cost"), "max_pages": got.get("max_pages") or cap, "sent_at": at}
    return {"state": ERROR if state == MEASURED else state, "detail": detail, "sent_at": at, "max_pages": cap}


def crawl_look(client_id: int, pending: dict, final: bool) -> bool:
    """STAGE 2, one free look at the posted crawl. True when there is nothing
    more to wait for: no crawl was posted, it finished, or the bound passed
    (then what was crawled so far is read, and said to be partial)."""
    from core import dataforseo_connector as dfs
    crawl = pending.get("crawl") or {}
    if not crawl.get("id") or crawl.get("finished"):
        return True
    at = _now().isoformat()
    got, state, detail = _guarded(lambda: dfs.crawl_state(crawl["id"], client_id=client_id))
    if state == MEASURED:
        crawl["last"] = {**got, "at": at}
        if got.get("finished"):
            crawl.update(finished=True, finished_at=at)
    else:
        crawl["last"] = {"state": state, "said": detail, "at": at}
    if final and not crawl.get("finished"):
        crawl["closed_by_bound"] = True
        return True
    return bool(crawl.get("finished"))


def build_site_crawl(client_id: int, domain: str, crawl: dict) -> dict:
    """What the whole-site crawl found about the site's INTERNAL links. Every
    figure says how many pages it stands on; a check the crawl did not return
    is `no_data`, never a zero."""
    from core import dataforseo_connector as dfs
    at = _now().isoformat()
    crawl = crawl or {}
    out = {"source": "site_crawl", "at": at, "at_israel": israel_time(at), "page_cap": crawl.get("max_pages"),
           "sent_at": crawl.get("sent_at"), "finished": bool(crawl.get("finished")),
           "closed_by_bound": bool(crawl.get("closed_by_bound")), "pages": []}
    if not crawl.get("id"):
        # an audit sent before the crawl existed carries none: said as not run, never as a site without problems
        out.update(state=crawl.get("state") or NOT_RUN, detail=crawl.get("detail") or ("" if crawl else "not_part_of_this_run"))
        return out
    cap = int(crawl.get("max_pages") or dfs.CRAWL_PAGES_DEFAULT)
    got, state, detail = _guarded(lambda: dfs.crawl_pages(crawl["id"], client_id=client_id, max_pages=cap))
    out.update(state=state, detail=detail)
    if state != MEASURED:
        return out
    home = _page_key(f"https://{domain}/")
    pages = []
    for r in got or []:
        if not r.get("url") or not same_site(r["url"], domain):
            continue
        links_in, orphan = r.get("links_in"), r.get("orphan")
        if _page_key(r["url"]) == home:
            orphan = False                                   # the home page is where a visit starts
        elif orphan is None and isinstance(links_in, int):
            orphan = links_in == 0
        pages.append({"url": r["url"], "status_code": r.get("status_code"), "click_depth": r.get("click_depth"),
                      "links_in": links_in, "links_out": r.get("links_out"), "orphan": orphan})
    out["pages"] = pages
    out["pages_crawled"] = fig(MEASURED, len(pages), "site_crawl", at)
    # the cap reached = the site may hold more pages than were read; a crawl closed by our bound was not finished
    out["partial"] = len(pages) >= cap or out["closed_by_bound"] or not out["finished"]
    known = [p for p in pages if p["orphan"] is not None]
    orphans = [p["url"] for p in known if p["orphan"]]
    out["orphan_pages"] = (fig(MEASURED, len(orphans), "site_crawl", at, of=len(known), urls=orphans[:ORPHANS_LISTED]) if known
                           else fig(NO_DATA, source="site_crawl", at=at, said="the crawl did not say which pages are linked to"))
    depths = [p["click_depth"] for p in pages if isinstance(p["click_depth"], int)]
    if depths:
        by_depth = {}
        for d in depths:
            by_depth[str(d)] = by_depth.get(str(d), 0) + 1
        out["click_depth"] = fig(MEASURED, {"deepest": max(depths), "by_depth": by_depth,
                                            "deeper_than_3": sum(1 for d in depths if d > 3)}, "site_crawl", at, of=len(depths))
    else:
        out["click_depth"] = fig(NO_DATA, source="site_crawl", at=at, said="the crawl returned no click depth")
    for key in ("links_in", "links_out"):
        values = [p[key] for p in pages if isinstance(p[key], int)]
        out[f"internal_{key}"] = (fig(MEASURED, {"total": sum(values), "least": min(values), "most": max(values)}, "site_crawl", at,
                                      of=len(values)) if values
                                  else fig(NO_DATA, source="site_crawl", at=at, said="the crawl returned no link counts"))
    links, state, detail = _guarded(lambda: dfs.crawl_broken_links(crawl["id"], client_id=client_id))
    rows = [{"from": str(r.get("from") or ""), "to": str(r.get("to") or ""), "status_code": r.get("status_code")}
            for r in links or [] if r.get("to")]
    out["broken_internal_links"] = fig(state, len(rows), "site_crawl", at, said=detail, rows=rows,
                                       limit=f"the first {dfs.BROKEN_LINKS_KEPT} are read")
    return out


# ─── Part 4: the technical crawl ─────────────────────────────────────────────

def _site_files(domain: str) -> dict:
    """robots and sitemap, read straight from the site. present = True / False / None (could not be read)."""
    at = _now().isoformat()
    out = {"robots": fig(ERROR, source="site_files", at=at), "sitemap": fig(ERROR, source="site_files", at=at), "urls": [],
           "listed": None}      # every page address the sitemap lists, or None when we cannot say we read all of it
    sitemap_url = f"https://{domain}/sitemap.xml"
    try:
        status, text = _fetch(f"https://{domain}/robots.txt")
        present = status == 200 and "user-agent" in text.lower()
        out["robots"] = fig(MEASURED, present, "site_files", at)
        listed = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", text) if present else []
        if listed and same_site(listed[0], domain):
            sitemap_url = listed[0]
    except Exception as e:
        out["robots"]["said"] = type(e).__name__
    try:
        status, text = _fetch(sitemap_url)
        present = status == 200 and "<loc>" in text.lower()
        out["sitemap"] = fig(MEASURED, present, "site_files", at)
        if present:
            every = re.findall(r"(?i)<loc>\s*([^<\s]+)\s*</loc>", text)
            own = [u for u in every if same_site(u, domain) and not u.lower().endswith(".xml")]
            out["urls"] = own[:50]
            # a sitemap that points at further sitemaps, or one cut short, was not read whole: no page is called missing
            if len(text) < 400000 and not any(u.lower().endswith(".xml") for u in every):
                out["listed"] = {_page_key(u) for u in own}
    except Exception as e:
        out["sitemap"]["said"] = type(e).__name__
    return out


def _page_key(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", str(url or "").strip().lower()).split("#")[0].rstrip("/")


def _speed_of(url: str, role: str) -> dict:
    """Mobile speed of ONE page, as Google's speed test reported it, or the
    reason it was not measured. Never a number of ours."""
    from core import pagespeed
    at = _now().isoformat()
    row = {"url": url, "role": role, "at": at, "at_israel": israel_time(at), "source": "page_speed", "device": "mobile"}
    try:
        got = pagespeed.measure(url, "mobile")
    except pagespeed.NotMeasured as e:
        return {**row, "state": REFUSED if e.said else ERROR, "said": e.said}
    except Exception as e:
        return {**row, "state": ERROR, "said": type(e).__name__}
    field = got.get("field") or {}
    row.update(state=MEASURED, score=got.get("score"), lcp_ms=got.get("lcp_ms"), cls=got.get("cls"),
               # INP exists only as real-visitor data: a page with too few visits has none, and that is said
               inp=(field.get("inp") or {"state": NO_DATA, "said": "no real-visitor data for this page"}),
               real_visitors={k: v for k, v in field.items() if k != "inp"} or None)
    return row


def build_speed(domain: str, positions: list, crawled: list) -> list:
    """Mobile speed of the home page and up to SPEED_PAGES landing pages: the
    pages the site ranks with (best position first), then the pages the site
    itself links to most. Measured side by side."""
    from concurrent.futures import ThreadPoolExecutor
    home = f"https://{domain}/"
    ranked = [r["url"] for r in sorted((r for r in positions if r.get("state") == "ranking" and r.get("url")),
                                       key=lambda r: r["position"])]
    linked = [p["url"] for p in sorted((p for p in crawled or [] if isinstance(p.get("links_in"), int)
                                        and p.get("status_code") in (None, 200)), key=lambda p: -p["links_in"])]
    urls, seen = [], {_page_key(home)}
    for url in ranked + linked:
        if _page_key(url) not in seen and same_site(url, domain) and len(urls) < SPEED_PAGES:
            seen.add(_page_key(url))
            urls.append(url)
    jobs = [(home, "home")] + [(u, "landing") for u in urls]
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(lambda job: _speed_of(*job), jobs))


def build_technical(client_id: int, domain: str, positions: list, deadline: float, crawled: list = None) -> dict:
    from core import dataforseo_connector as dfs
    home = f"https://{domain}/"
    files = _site_files(domain)
    listed = files.pop("listed")
    urls, seen = [], set()
    for url in [home] + [r.get("url") for r in positions if r.get("url")] + files.pop("urls"):
        key = str(url or "").rstrip("/").lower()
        if url and key not in seen and same_site(url, domain) and len(urls) < MAX_PAGES:
            seen.add(key)
            urls.append(url)
    pages = []
    for url in urls:
        at = _now().isoformat()
        if time.time() > deadline:
            pages.append({"url": url, "state": NOT_RUN, "detail": "time_budget", "at": at, "source": "page_crawl"})
            continue
        got, state, detail = _guarded(lambda u=url: dfs.page_check(u, client_id=client_id))
        page = {"url": url, "state": state, "at": at, "source": "page_crawl"}
        if state == MEASURED:
            checks = got.get("checks") or {}
            issues = {k: bool(checks[k]) for k in ISSUES if k in checks}
            if "has_micromarkup" in checks:
                issues["no_structured_data"] = not checks["has_micromarkup"]
            if listed is not None:
                # against the sitemap we read ourselves: a one-page crawl does not read the site's sitemap
                issues["not_in_sitemap"] = _page_key(url) not in listed
            page.update(status_code=got.get("status_code"), title=str(got.get("title") or "")[:160],
                        description=str(got.get("description") or "")[:300], canonical=str(got.get("canonical") or ""),
                        h1_count=len(got.get("h1") or []), issues=issues,
                        # the data source's own on-page score of the page (0-100), as given: the new report's score
                        onpage_score=got.get("onpage_score"))
        else:
            page["detail"] = detail
        pages.append(page)
    at = _now().isoformat()
    speeds = build_speed(domain, positions, crawled)
    first = speeds[0]                                   # the home page: the one figure the report shows today
    mobile = (fig(MEASURED, first["score"], "page_speed", first["at"], lcp_ms=first.get("lcp_ms"), cls=first.get("cls"))
              if first["state"] == MEASURED else fig(first["state"], source="page_speed", at=first["at"], said=first.get("said")))
    crawled = [p for p in pages if p["state"] == MEASURED]
    summary = {key: {"pages": sum(1 for p in crawled if p["issues"].get(key)), "of": sum(1 for p in crawled if key in p["issues"])}
               for key in ISSUES}
    return {"pages": pages, "pages_crawled": len(crawled), "summary": {k: v for k, v in summary.items() if v["of"]},
            "robots": files["robots"], "sitemap": files["sitemap"], "mobile_speed": mobile, "speed_pages": speeds,
            # Whether Google has a page in its index is Search Console's to say; nothing stands in for it.
            "indexation": fig(NOT_CONNECTED, source="search_console", at=at),
            "scope": "the pages listed, not the whole site"}


# ─── Part 5: the link gap ────────────────────────────────────────────────────

def build_backlinks(client_id: int, domain: str, page_one: dict, above: dict = None) -> dict:
    """The site's own links, the link totals of the domains standing above it,
    and the sites that link to them and not to it: a list for ONE approved
    approach per site. Nothing is sent from here and a link is never bought."""
    from core import dataforseo_connector as dfs
    at = _now().isoformat()
    own, state, detail = _guarded(lambda: dfs.summary(domain, client_id=client_id))
    out = {"at": at, "at_israel": israel_time(at), "source": "links",
           "own": {"links": fig(state, (own or {}).get("backlinks"), "links", at, said=detail),
                   "linking_sites": fig(state, (own or {}).get("referring_domains"), "links", at, said=detail)}}
    # The domains compared: the ones standing above the site on the most phrases, platforms left out. An audit
    # without that list (its positions were read before it existed) falls back to the first-page occupants.
    ranked = [r for r in (above or {}).get("rows") or [] if r.get("comparable")]
    if not ranked:
        ranked = [{"domain": a["domain"], "phrases": a["phrases"], "of": a["of"]} for a in page_one.get("actual") or []
                  if comparable(a["domain"])]
    top = ranked[:MAX_COMPETITORS]
    counts, count_state, count_detail = (_guarded(lambda: dfs.bulk_link_counts([r["domain"] for r in top], client_id=client_id))
                                         if top else ({}, NO_DATA, ""))
    out["ranking_above"] = []
    for r in top:
        got = (counts or {}).get(r["domain"]) or {}

        def total(key, row_state=count_state, got=got):
            if row_state != MEASURED:
                return fig(row_state, source="links", at=at, said=count_detail)
            return fig(MEASURED, got[key], "links", at) if got.get(key) is not None else fig(NO_DATA, source="links", at=at)
        out["ranking_above"].append({"domain": r["domain"], "phrases": r.get("phrases"), "of": r.get("of"),
                                     "links": total("backlinks"), "linking_sites": total("referring_domains")})
    refs, state, detail = _guarded(lambda: dfs.referring_domains(domain, client_id=client_id, limit=OWN_LINKING_SITES_READ))
    out["gap_state"], out["gap_detail"], out["gap"], out["compared_with"] = state, detail, [], []
    if state != MEASURED:
        return out
    ours = {_host(r.get("domain")) for r in refs or []}
    gap = {}
    for competitor in [r["domain"] for r in top]:
        theirs, their_state, their_detail = _guarded(lambda c=competitor: dfs.referring_domains(c, client_id=client_id))
        out["compared_with"].append({"domain": competitor, "state": their_state, "detail": their_detail,
                                     "linking_sites_read": len(theirs or [])})
        for row in theirs or []:
            site = _host(row.get("domain"))
            if (site and site not in ours and comparable(site) and not same_site(site, domain)
                    and not any(same_site(site, r["domain"]) for r in top)):
                entry = gap.setdefault(site, {"domain": site, "links_to": [], "rank": row.get("rank") or 0,
                                              "spam_score": row.get("spam_score")})
                entry["links_to"].append(competitor)
                entry["rank"] = max(entry["rank"], row.get("rank") or 0)
    out["gap"] = sorted(gap.values(), key=lambda e: (-len(e["links_to"]), -e["rank"], e["domain"]))[:OUTREACH_ROWS]
    for entry in out["gap"]:
        # THE QUALITY SIGNAL: the data source's own two figures for that site, as given. Not a judgment of ours.
        entry["quality"] = {"rank": entry["rank"] or None, "spam_score": entry.get("spam_score"), "source": "links",
                            "at": at, "at_israel": israel_time(at)}
    if not any(c["state"] == MEASURED for c in out["compared_with"]):
        out["gap_state"] = NO_DATA if not out["compared_with"] else out["compared_with"][0]["state"]
    out["limit"] = (f"the {dfs.ROW_LIMIT} strongest linking sites of each compared domain were read, "
                    f"and the client's own {OWN_LINKING_SITES_READ} strongest")
    out["rule"] = "a list for one approved approach per site; nothing is sent from the audit; links are never bought"
    return out


def outreach_list(client_id: int) -> list:
    """The sites worth approaching for an earned link, for the outreach flow
    (which still needs the client's approval per e-mail). Links are never bought."""
    try:
        latest = (stored(client_id) or {}).get("latest") or {}
    except Exception:
        return []
    return [{"site": g["domain"], "links_to": g["links_to"]} for g in (latest.get("backlinks") or {}).get("gap") or []]


# ─── Part 6: the strategy ────────────────────────────────────────────────────

STRATEGY_SYSTEM = f"""You are a senior SEO consultant writing the organic strategy for ONE small Israeli business, in the client's
language, from a measured audit. Use ONLY the phrases and facts in the data. A figure whose state is not "measured" does
not exist for you: never fill it in, never estimate it.
Decide:
- winnable: the phrases worth working on, IN THE ORDER we work on them. Each: phrase (exactly as given), why (<= 25 words:
  the measured position, who holds page one, the searches a month when measured).
  TWO KINDS OF WINNABLE PHRASE, BOTH FIRST-CLASS:
  * ALREADY RANKING (position state "ranking"): the work is to MOVE IT UP, or to hold it when it is first. A phrase
    already on the first page (2-10) is usually the nearest gain and normally comes before any phrase the site is not
    found for; say who stands above it. A phrase at 11-{POSITION_DEPTH} is a climb: say what it is missing.
  * NOT FOUND (position state "not_ranking"): the work is to get in.
  Never write about a site that already ranks as if it starts from zero.
- not_worth: phrases NOT worth chasing now. Each: phrase, why (<= 25 words).
- steps: up to 6 things we do, in order. Each: what (<= 18 words), why (<= 25 words).
- internal_months: your honest estimate, 1-12, until the winnable phrases show clear movement.
- abandon: the condition under which we stop and change course, and the DATE we check it: {{"condition": <= 30 words, measurable
  from this audit's own figures, "by": "YYYY-MM-DD"}} — a real date, after today and within {MAX_DAYS_TO_ABANDON} days.
Never promise a ranking, a position or a result. Never suggest buying links or exchanging them. Never name an SEO tool.
Plain words a business owner reads: no jargon, no abbreviations.
Return JSON only: {{"winnable": [{{"phrase": "", "why": ""}}], "not_worth": [{{"phrase": "", "why": ""}}],
"steps": [{{"what": "", "why": ""}}], "internal_months": 4, "abandon": {{"condition": "", "by": ""}}}}"""


# A PROMISE is dropped; a measured position said as a fact ("the site is first for this phrase") is not one.
PROMISE = re.compile(r"(guarantee|we promise|מבטיח|נבטיח|מתחייב|הבטחה ל|garanti|promet|гарант|обеща|نضمن|نعد(?:كم)? ب)", re.IGNORECASE)


def _clean(value, limit: int) -> str:
    from core import seo_report
    text = re.sub(r"\s+", " ", seo_report.VENDORS.sub("", str(value or ""))).strip()[:limit]
    return "" if PROMISE.search(text) else text


def clean_strategy(raw: dict, phrases: list, today: date = None) -> dict:
    """The model's strategy → what is kept. Raises AuditError("abandon_date")
    without a real, future, near date; ("no_strategy") without a winnable phrase."""
    from core import organic_plan
    today = today or _now().date()
    known = {_norm(p): p for p in phrases}

    def rows(key):
        out, seen = [], set()
        for item in (raw or {}).get(key) or []:
            phrase = known.get(_norm(item.get("phrase"))) if isinstance(item, dict) else None
            if phrase and phrase not in seen and _clean(item.get("why"), 200):
                seen.add(phrase)
                out.append({"phrase": phrase, "why": _clean(item.get("why"), 200)})
        return out
    winnable = rows("winnable")
    not_worth = [r for r in rows("not_worth") if r["phrase"] not in {w["phrase"] for w in winnable}]
    if not winnable:
        raise AuditError("no_strategy")
    abandon = (raw or {}).get("abandon") if isinstance((raw or {}).get("abandon"), dict) else {}
    condition = _clean(abandon.get("condition"), 240)
    try:
        by = date.fromisoformat(str(abandon.get("by") or "")[:10])
    except ValueError:
        raise AuditError("abandon_date", "a condition without a real date")
    if not condition or not today < by <= today + timedelta(days=MAX_DAYS_TO_ABANDON):
        raise AuditError("abandon_date", f"{by.isoformat()} is not after today and within {MAX_DAYS_TO_ABANDON} days")
    steps = [{"what": _clean(s.get("what"), 140), "why": _clean(s.get("why"), 200)}
             for s in (raw or {}).get("steps") or [] if isinstance(s, dict)]
    try:
        internal = max(1.0, min(12.0, float((raw or {}).get("internal_months"))))
    except (TypeError, ValueError):
        internal = 4.0
    return {"winnable": winnable, "not_worth": not_worth, "steps": [s for s in steps if s["what"]][:6],
            "abandon": {"condition": condition, "by": by.isoformat()},
            "committed_months": organic_plan.committed_months(internal),
            # INTERNAL ONLY: never in a client view, an agent's data or a card.
            "internal": {"months": internal, "buffer": organic_plan.BUFFER}}


def _digest(audit: dict) -> dict:
    """What the strategy is written from: every figure with its state, nothing filled in."""
    positions = {r["phrase"]: r for r in audit.get("positions") or []}
    return {"domain": audit.get("domain"), "today": _now().date().isoformat(),
            "phrases": [{"phrase": r["phrase"], "origin": r["origin"],
                         "searches_a_month": {"state": r["volume"]["state"], "value": r["volume"]["value"]},
                         "position": {"state": (positions.get(r["phrase"]) or {}).get("state", NOT_RUN),
                                      "value": (positions.get(r["phrase"]) or {}).get("position"),
                                      "read_depth": POSITION_DEPTH},
                         "page_one": [h["domain"] for h in (positions.get(r["phrase"]) or {}).get("page_one") or []][:5]}
                        for r in (audit.get("phrases") or {}).get("rows") or []],
            "page_one_occupants": (audit.get("page_one") or {}).get("actual") or [],
            "technical": {"pages_crawled": (audit.get("technical") or {}).get("pages_crawled"),
                          "issues": (audit.get("technical") or {}).get("summary"),
                          "mobile_speed": {k: (audit.get("technical") or {}).get("mobile_speed", {}).get(k) for k in ("state", "value")}},
            "links": {"own": {k: {"state": v["state"], "value": v["value"]}
                              for k, v in ((audit.get("backlinks") or {}).get("own") or {}).items()},
                      "sites_linking_to_page_one_and_not_to_us": len((audit.get("backlinks") or {}).get("gap") or [])}}


def build_strategy(client_id: int, lang: str, audit: dict) -> dict:
    from core import claude_json
    from core.model_routing import TIER_MODELS
    phrases = [r["phrase"] for r in (audit.get("phrases") or {}).get("rows") or []]
    at = _now().isoformat()
    try:
        raw = claude_json.safe_claude_json_call(
            STRATEGY_SYSTEM, json.dumps({"language": lang, **_digest(audit)}, ensure_ascii=False, default=str), max_tokens=2500,
            model=TIER_MODELS["heavy"], client_id=client_id, cost_category="claude_seo_report")
        kept = clean_strategy(raw, phrases)
        measured = {r["phrase"]: r for r in audit.get("positions") or []}
        for item in kept["winnable"]:
            # the kind of work is the MEASURED position's to say, not the model's
            now = measured.get(item["phrase"]) or {}
            if now.get("state") == "ranking":
                item.update(work="hold" if now["position"] == 1 else "move_up", position=now["position"])
            elif now.get("state") == "not_ranking":
                item["work"] = "enter"
        return {"state": MEASURED, "at": at, "basis": "judgment", **kept}
    except AuditError as e:
        _alert(f"client {client_id}: the SEO audit's strategy was refused ({e.code}: {e.detail}) — the audit is stored "
               f"without a strategy; nothing was shown in its place")
        return {"state": REFUSED, "at": at, "reason": e.code}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: strategy not written ({type(e).__name__})")
        return {"state": ERROR, "at": at, "reason": type(e).__name__}


def _say(client_id: int, text: str) -> bool:
    """ONE line in the website specialist's own chat (he owns everything a
    client reads about organic). Never raises: a line that could not be
    posted never stops an audit."""
    try:
        from agents.client_agent import log_communication
        from agents.support_agent import persona_channel
        return bool(log_communication(client_id, "outbound", persona_channel("website"), text))
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: chat line not posted ({type(e).__name__})")
        return False


def _promise(client_id: int, made: bool):
    """The line at sending is a promise: recorded when it is said, closed when
    the report line reaches the client — through the one mechanism that
    watches promises. Never raises; a promise that could not be RECORDED is
    said to the owner now, because nothing would watch it."""
    try:
        from core import manager_initiative
        if made:
            manager_initiative.promise_made(
                client_id, PROMISE_TOPIC, "website",
                "that we are going over their site and will update them the moment the organic report is ready",
                TOLD_PROMISE_HOURS * 3600,
                remedy=f"Run the audit again (bash scripts/seo_audit_run.sh {int(client_id)}) or write to the client by hand.")
        else:
            manager_initiative.promise_kept(client_id, PROMISE_TOPIC)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: promise {'not recorded' if made else 'not closed'} ({type(e).__name__})")
        if made:
            _alert(f"client {client_id}: the client was told an organic report is coming and the promise could NOT be "
                   f"recorded ({type(e).__name__}) — nothing will escalate it by itself; watch this audit by hand")


def _alert(text: str):
    try:
        from core.agent_base import agent_alert
        agent_alert(SERVICE_NAME, [text])
    except Exception as e:
        print(f"[{SERVICE_NAME}] alert not sent ({type(e).__name__})")


# ─── The run ─────────────────────────────────────────────────────────────────

def refusal(client_id: int) -> str:
    """Why an audit cannot run for this client now, or "" when it can."""
    from core import dataforseo_connector as dfs, seo_report
    cover = seo_report.coverage(client_id)
    if not cover["covered"]:
        return "not_covered" if cover["readable"] else "package_unreadable"
    if not dfs.enabled():
        return "connector_off"
    try:
        return "" if _domain(client_id) else "no_site"
    except Exception:
        return "no_site"


def start(client_id: int, lang: str = None) -> dict:
    """STAGE 1 of the audit for one client — the ONLY input is the client id:
    derive the phrases, read their volumes, post the position reads to the
    queue, keep the audit in flight. Nothing the client reads changes."""
    from core import client_language
    from core.cost_tracker import cost_action
    client_id = int(client_id)
    why = refusal(client_id)
    if why:
        raise AuditError(why)
    if _pending(client_id):
        raise AuditError("in_flight")
    lang = client_language.resolve(client_id, lang)
    domain, started, clock_start = _domain(client_id), _now(), time.time()
    with cost_action("seo_audit", f"seo-audit-{client_id}"):
        phrases = build_phrases(client_id, lang, domain)
        words = [r["phrase"] for r in phrases["rows"]]
        if not words:
            raise AuditError("no_phrases")
        mode = _position_mode()
        depth = _live_depth(client_id) if mode == "live" else POSITION_DEPTH
        # live: nothing is sent here; the reads are made look by look in the background (`read_live`)
        tasks = live_tasks(lang, words, AGREE_DEPTH) if mode == "live" else queue_positions(client_id, lang, words)
        crawl = queue_crawl(client_id, domain)              # the whole site, crawled while the position reads are out
    pending = {"client_id": client_id, "domain": domain, "language": lang, "started_at": started.isoformat(),
               "phrases": phrases, "tasks": tasks, "crawl": crawl, "position_mode": mode, "read_depth": depth,
               "reads_per_phrase": READS_PER_PHRASE,
               "seconds_start": round(time.time() - clock_start, 1), "finish_attempts": 0}
    first = not has_audit(client_id)
    if first:
        # THE ONE THING A CLIENT IS TOLD WHILE AN AUDIT IS IN FLIGHT (the owner, 2026-12-03): once, at sending, that
        # it started and that it takes time. No number, no progress, never repeated — then silence until it is ready.
        # A re-run says nothing here: the client already holds a whole report.
        pending["told_at"] = _now().isoformat() if _say(client_id, t("told_sent", lang)) else ""
        if pending["told_at"]:
            _promise(client_id, made=True)
    _store_pending(client_id, pending)
    return pending


def _age_minutes(pending: dict) -> float:
    try:
        return (_now() - datetime.fromisoformat(pending["started_at"])).total_seconds() / 60
    except (KeyError, ValueError, TypeError):
        return float(COLLECT_BOUND_MINUTES)          # an unreadable start time is treated as past the bound


def collect(client_id: int, finish: bool = True) -> dict:
    """STAGE 2, one look: collect what the queue has ready; when everything is
    in, or COLLECT_BOUND_MINUTES have passed, finish the audit (pages, links,
    strategy) and store it. {"state": "none" | "waiting" | "complete"}.
    `finish` False = only collect in this look (the scheduler finishes one audit a call)."""
    client_id = int(client_id)
    pending = _pending(client_id)
    if not pending:
        return {"state": "none"}
    final = _age_minutes(pending) >= COLLECT_BOUND_MINUTES
    read_now = 0
    if pending.get("position_mode") == "live":
        had = sum(len(t.get("reads") or []) for t in pending["tasks"])
        done = read_live(client_id, pending["language"], pending["domain"], pending["tasks"],
                         int(pending.get("read_depth") or 10))
        read_now = sum(len(t.get("reads") or []) for t in pending["tasks"]) - had
    else:
        done = collect_positions(client_id, pending["domain"], pending["tasks"], final, pending.get("language"))
    done = crawl_look(client_id, pending, final) and done
    pending["looked_at"] = _now().isoformat()
    # a look that made live reads does not also run the finishing stage: that is the next look's work
    if not done or not finish or read_now:
        _store_pending(client_id, pending)
        return {"state": "waiting", "run": pending_facts(pending)}
    if int(pending.get("finish_attempts") or 0) >= FINISH_ATTEMPTS:
        _store_pending(client_id, None)
        _alert(f"client {client_id}: the SEO audit sent {pending.get('started_at')} could not be finished after "
               f"{FINISH_ATTEMPTS} tries and was dropped — nothing changed for the client; run it again when the cause is known")
        return {"state": "none", "dropped": True}
    pending["finish_attempts"] = int(pending.get("finish_attempts") or 0) + 1
    _store_pending(client_id, pending)                # counted BEFORE the paid finishing stage, so a crash cannot loop
    audit = _finish(client_id, pending)
    return {"state": "complete", "audit": audit, "run": run_facts(audit)}


HELD_PREFIX = "seo_audit_held:"


def _store_held(client_id: int, audit: dict):
    """An audit the reviewer did not sign: kept for the owner, read by NO client view (those read `stored`)."""
    _db().table("app_settings").upsert({"key": f"{HELD_PREFIX}{int(client_id)}", "value": audit,
                                        "updated_at": _now().isoformat()}, on_conflict="key").execute()


def _review(client_id: int, audit: dict) -> dict:
    """The second agent's review (core/seo_review). The seam the tests replace."""
    from core import seo_review
    return seo_review.review("audit", client_id, audit=audit)


def _own_hosts(client_id: int, domain: str, pages: list) -> dict:
    """Every host that is the client's (core/seo_method.read_hosts). The seam the tests replace."""
    from core import seo_method
    try:
        return seo_method.client_hosts(client_id, domain, pages, _results_seen)
    except Exception:
        return seo_method.read_hosts(domain, [], [p.get("url") for p in pages or []], seo_method.same_name(domain, _results_seen))


_results_seen = []      # the domains of the results pages being finished (set by _finish for the hosts read)


def _seen_domains(positions: list) -> list:
    return sorted({h["domain"] for r in positions or [] for h in (r.get("above") or []) + (r.get("page_one") or []) if h.get("domain")})


def _finish(client_id: int, pending: dict) -> dict:
    """Everything after the positions, in one request, then the audit is stored whole."""
    from core.cost_tracker import cost_action
    domain, lang, clock_start = pending["domain"], pending["language"], time.time()
    deadline = clock_start + TIME_BUDGET_SECONDS
    audit = {"client_id": client_id, "domain": domain, "language": lang, "started_at": pending["started_at"],
             "phrases": pending["phrases"], "positions": [task["row"] for task in pending["tasks"]],
             "position_mode": pending.get("position_mode") or "queued", "read_depth": pending.get("read_depth") or POSITION_DEPTH}
    audit["reads_per_phrase"] = pending.get("reads_per_phrase") or 1
    # OWNER ONLY, THE RUN REPORT: every single read that did not look like the page it claims to be...
    audit["suspect_reads"] = [{"phrase": row["phrase"], "reason": r.get("detail"), "share": (r.get("suspect") or {}).get("share"),
                               "top": (r.get("suspect") or {}).get("top"), "at": r.get("at"), "phrase_state": row.get("state")}
                              for row in audit["positions"] for r in (row.get("reads") or [row]) if r.get("state") == SUSPECT]
    # ...and every phrase whose reads did not agree: no position was reported for it, its reads are kept
    audit["unstable_phrases"] = [{"phrase": row["phrase"], "reads": (row.get("decided") or {}).get("reads") or []}
                                 for row in audit["positions"] if row.get("state") == UNSTABLE]
    if audit["unstable_phrases"]:
        _alert(f"client {client_id}: {len(audit['unstable_phrases'])} phrase(s) of the SEO audit are UNSTABLE (no two reads agreed) and "
               "have no position: " + " ; ".join(
                   f"\"{u['phrase']}\" - " + " | ".join(f"{r.get('state')}{' ' + str(r['position']) if r.get('position') else ''}: "
                                                            f"{', '.join(r.get('top') or [])}" for r in u["reads"])
                   for u in audit["unstable_phrases"]))
    if audit["suspect_reads"]:
        _alert(f"client {client_id}: {len(audit['suspect_reads'])} position read(s) of the SEO audit are SUSPECT and did not count: "
               + " ; ".join(f"\"{s['phrase']}\" - {s['reason']} ({s['share']}): {', '.join((s['top'] or [])[:5])}" for s in audit["suspect_reads"]))
    with cost_action("seo_audit", f"seo-audit-{client_id}"):
        audit["site_crawl"] = build_site_crawl(client_id, domain, pending.get("crawl"))
        try:
            _results_seen[:] = _seen_domains(audit["positions"])
            audit["hosts"] = _own_hosts(client_id, domain, audit["site_crawl"]["pages"])
        except Exception as e:
            audit["hosts"] = {"main": domain, "own": [domain], "rows": [], "state": ERROR, "detail": type(e).__name__}
        other_hosts_seen = apply_hosts(audit["positions"], audit["hosts"], domain)
        audit["page_one"] = build_page_one(client_id, domain, audit["positions"], audit["hosts"], (audit["phrases"] or {}).get("rows"))
        audit["above"] = build_above(domain, audit["positions"])
        audit["above"]["rows"] = [r for r in audit["above"]["rows"] if not _is_own(r["domain"], audit["hosts"])]
        audit["technical"] = build_technical(client_id, domain, audit["positions"], deadline, audit["site_crawl"]["pages"])
        audit["technical"]["two_hosts"] = build_two_hosts(domain, audit["hosts"], audit["positions"], other_hosts_seen)
        audit["backlinks"] = build_backlinks(client_id, domain, audit["page_one"], audit["above"])
        # Real impressions and clicks are Search Console's. Until it is connected this says so and estimates nothing.
        audit["search_console"] = fig(NOT_CONNECTED, source="search_console")
        audit["strategy"] = build_strategy(client_id, lang, audit)
    audit["built_at"] = _now().isoformat()
    audit["built_at_israel"], audit["started_at_israel"] = israel_time(audit["built_at"]), israel_time(audit["started_at"])
    # OWNER ONLY: what the vendor charged when the two queued jobs were posted (its own cost field)
    audit["posted_cost_usd"] = _posted_cost(pending)
    stamp_israel(audit)
    # OWNER ONLY: our own working time in the two stages, and how long the queue was waited for
    audit["seconds"] = round(float(pending.get("seconds_start") or 0) + (time.time() - clock_start), 1)
    audit["queue"] = {"waited_minutes": round(_age_minutes(pending), 1), "bound_minutes": COLLECT_BOUND_MINUTES,
                      "closed_by_bound": sum(1 for r in audit["positions"] if r.get("detail") == "queue_bound"),
                      **_returns(pending)}
    # BEFORE a client may see it: the second agent reads it against the method (docs/SEO-METHOD.md). Not signed =
    # not released: kept for the owner, who was told why; the client's view keeps showing what it showed.
    audit["review"] = _review(client_id, audit)
    if not audit["review"].get("passed"):
        _store_held(client_id, audit)
        _store_pending(client_id, None)
        return audit
    try:
        before = stored(client_id)
    except Exception:
        before = {}
    history = list(before.get("history") or [])
    if held_reason(before):
        # the audit this one replaces was held: its positions are no baseline to measure movement from
        history = history[:-1] if before.get("held") else []
    history.append({"at": audit["built_at"],
                    "positions": {r["phrase"]: (r.get("position") if r["state"] == "ranking" else r["state"])
                                  for r in audit["positions"]}})
    _store(client_id, {"latest": audit, "history": history[-HISTORY_KEPT:]})
    _store_pending(client_id, None)
    # the notification: one line when the report is there to read — after it is stored, never before
    # the line carries the way to the report itself (core/destinations): a button, and the place by its on-screen name
    from core import destinations
    if _say(client_id, t("told_ready" if len(history) <= 1 else "told_updated", lang) + destinations.mark("organic_report")):
        _promise(client_id, made=False)              # kept only when the line really reached the chat
    return audit


def _posted_cost(pending: dict) -> dict:
    """OWNER ONLY: the vendor's own cost of what was posted. A crawl whose
    answer carried no cost is None (it is billed as it crawls; the ledger
    holds the call's reserve for it) — never a figure of ours."""
    tasks = pending.get("tasks") or []
    return {"position_reads": round(sum(float(t.get("cost") or 0) for t in tasks), 6),
            "site_crawl": (pending.get("crawl") or {}).get("cost")}


def _ledger_today(client_id: int):
    """Today's metered spend for this client on the paid data source (UTC day), or None when unreadable. A read."""
    try:
        from core import dataforseo_budget
        status = dataforseo_budget.status()
        return {"day_utc": status.get("day"), "usd": (status.get("by_client") or {}).get(str(int(client_id)), 0.0) if status.get("known") else None,
                "cap_usd": status.get("per_client_per_day_usd")}
    except Exception:
        return None


def flight_status(client_id: int) -> dict:
    """READ ONLY — the owner's status of this client's audit. It reads what is
    STORED and nothing else: no call to the data source, no look at the queue,
    nothing sent, nothing charged, nothing finished. The counts of an audit in
    flight are therefore as of the scheduler's last look (`last_look_at`)."""
    client_id = int(client_id)
    pending = _pending(client_id)
    out = {"client_id": client_id, "read_only": True, "spent_today": _ledger_today(client_id)}
    if pending:
        tasks = pending.get("tasks") or []
        rows = [t.get("row") or {} for t in tasks]
        crawl = pending.get("crawl") or {}
        out.update(state="in_flight", sent_at=pending.get("started_at"), sent_at_israel=israel_time(pending.get("started_at") or ""),
                   minutes_in_flight=round(_age_minutes(pending), 1), bound_minutes=COLLECT_BOUND_MINUTES,
                   last_look_at=pending.get("looked_at"), last_look_at_israel=israel_time(pending.get("looked_at") or ""),
                   position_reads={"total": len(tasks), "collected": sum(1 for t in tasks if t.get("collected_at")),
                                   "waiting": sum(1 for t in tasks if not t.get("row")),
                                   "refused": sum(1 for r in rows if r.get("state") == REFUSED),
                                   "not_sent": sum(1 for r in rows if r.get("state") == NOT_SENT),
                                   "other": sum(1 for t, r in zip(tasks, rows) if r and not t.get("collected_at")
                                                and r.get("state") not in (REFUSED, NOT_SENT))},
                   site_crawl=({"posted": True, "page_cap": crawl.get("max_pages"), "finished": bool(crawl.get("finished")),
                                "last": crawl.get("last")} if crawl.get("id")
                               else {"posted": False, "why": crawl.get("state") or "not_part_of_this_run", "detail": crawl.get("detail")}),
                   posted_cost_usd=_posted_cost(pending),
                   phrases=[{"phrase": r["phrase"], "origin": r["origin"]} for r in (pending.get("phrases") or {}).get("rows") or []])
        return out
    value = stored(client_id)
    if not value:
        return {**out, "state": "none"}
    audit = value["latest"]
    try:
        minutes = round((datetime.fromisoformat(audit["built_at"]) - datetime.fromisoformat(audit["started_at"])).total_seconds() / 60, 1)
    except (KeyError, ValueError, TypeError):
        minutes = None
    positions = audit.get("positions") or []
    out.update(state="closed", sent_at=audit.get("started_at"), sent_at_israel=israel_time(audit.get("started_at") or ""),
               closed_at=audit.get("built_at"), closed_at_israel=israel_time(audit.get("built_at") or ""), run_minutes=minutes,
               position_reads={"total": len(positions), "collected": sum(1 for r in positions if r.get("state") in ("ranking", "not_ranking", NO_DATA)),
                               "waiting": 0, "refused": sum(1 for r in positions if r.get("state") == REFUSED),
                               "not_sent": sum(1 for r in positions if r.get("state") == NOT_SENT),
                               "closed_by_bound": sum(1 for r in positions if r.get("detail") == "queue_bound")},
               site_crawl={k: (audit.get("site_crawl") or {}).get(k) for k in ("state", "detail", "finished", "closed_by_bound", "page_cap")}
               if audit.get("site_crawl") else {"state": NOT_RUN, "detail": "not_part_of_this_run"},
               posted_cost_usd=audit.get("posted_cost_usd"),          # None for an audit sent before this was kept
               phrases=[{"phrase": r["phrase"], "origin": r["origin"]} for r in (audit.get("phrases") or {}).get("rows") or []],
               next="a new run is a NEW paid audit: bash scripts/seo_audit_run.sh " + str(client_id))
    return out


def _returns(pending: dict) -> dict:
    """OWNER ONLY: when the queued reads were SEEN back, in minutes after
    sending — the first and the last. Each is an upper bound: a read is seen
    at the look that found it ready, and the looks are minutes apart."""
    try:
        sent = datetime.fromisoformat(pending["started_at"])
        seen = sorted((datetime.fromisoformat(t["collected_at"]) - sent).total_seconds() / 60
                      for t in pending.get("tasks") or [] if t.get("collected_at"))
    except (KeyError, ValueError, TypeError):
        return {}
    return {"reads_returned": len(seen), "first_returned_minutes": round(seen[0], 1) if seen else None,
            "last_returned_minutes": round(seen[-1], 1) if seen else None}


def run(client_id: int, lang: str = None) -> dict:
    """Start the audit and take one look at the queue straight away. Returns
    the finished audit when everything was already there (the tests' queue
    answers at once); otherwise {"state": "waiting", "run": ...} — the
    scheduler collects and finishes it."""
    start(client_id, lang)
    out = collect(client_id)
    return out["audit"] if out["state"] == "complete" else out


def _count(rows, done) -> dict:
    rows = rows or []
    return {"total": len(rows), "checked": sum(1 for r in rows if r.get("state") in done),
            "not_checked_in_this_run": sum(1 for r in rows if r.get("state") == NOT_RUN),
            "other": sum(1 for r in rows if r.get("state") not in done and r.get("state") != NOT_RUN)}


def run_facts(audit: dict) -> dict:
    """OWNER ONLY: how the run went against its bounds and what it did not get
    to. Never part of a client view."""
    return {"state": "complete", "seconds": audit.get("seconds"), "finish_time_budget_seconds": TIME_BUDGET_SECONDS,
            "read_depth": audit.get("read_depth") or POSITION_DEPTH, "position_mode": audit.get("position_mode") or "queued",
            "reads_per_phrase": audit.get("reads_per_phrase") or 1, "suspect_reads": audit.get("suspect_reads") or [],
            "unstable_phrases": audit.get("unstable_phrases") or [],
            "approximate_phrases": [{"phrase": r["phrase"], **{k: v for k, v in (r.get("approximate") or {}).items() if k in ("position", "depth", "at")}}
                                    for r in audit.get("positions") or [] if r.get("state") == APPROXIMATE],
            "queue": audit.get("queue") or {},
            "phrases": _count(audit.get("positions"), ("ranking", "not_ranking")),
            "pages": _count((audit.get("technical") or {}).get("pages"), (MEASURED,))}


def pending_facts(pending: dict) -> dict:
    """OWNER ONLY: an audit in flight — how long, how much has come back, what the vendor last said."""
    tasks = pending.get("tasks") or []
    waiting = [t for t in tasks if not t.get("row")]
    return {"state": "waiting", "sent_at": pending.get("started_at"), "minutes_in_flight": round(_age_minutes(pending), 1),
            "bound_minutes": COLLECT_BOUND_MINUTES, "read_depth": pending.get("read_depth") or POSITION_DEPTH,
            "position_mode": pending.get("position_mode") or "queued",
            "reads": {"made": sum(len(t.get("reads") or []) for t in tasks), "wanted": len(tasks) * int(pending.get("reads_per_phrase") or 1)},
            "phrases": {"total": len(tasks), "collected": sum(1 for t in tasks if t.get("collected_at")),
                        "waiting": len(waiting), "not_queued": sum(1 for t in tasks if t.get("row") and not t.get("id"))},
            "queue_cost_usd": round(sum(float(t.get("cost") or 0) for t in tasks), 6),
            "vendor_last_said": sorted({str((t.get("last") or {}).get("said")) for t in waiting if t.get("last")})[:3]}


def collect_due() -> dict:
    """The scheduler's job `seo-audit-collect`, every 5 minutes: one look at
    every audit in flight; at most ONE is finished per call (the finishing
    stage is the long one). Nothing in flight = one small read."""
    out, finished = {"complete": [], "waiting": [], "failed": []}, False
    for client_id in _pending_clients():
        try:
            got = collect(client_id, finish=not finished)
        except Exception as e:
            out["failed"].append({"client_id": client_id, "why": type(e).__name__})
            print(f"[{SERVICE_NAME}] client {client_id}: collect failed ({type(e).__name__})")
            continue
        if got["state"] == "complete":
            finished = True
            out["complete"].append(client_id)
        elif got["state"] == "waiting":
            out["waiting"].append(client_id)
    return out


def run_due(limit: int = 1) -> dict:
    """The schedule: re-run audits older than RERUN_DAYS — for clients that
    ALREADY have one. A first audit is never started here, and neither is a
    second one while one is in flight."""
    rows = (_db().table("app_settings").select("key,value").like("key", f"{PREFIX}%").execute().data or [])
    cutoff, ran, failed = (_now() - timedelta(days=RERUN_DAYS)).isoformat(), [], []
    due = sorted((str((r.get("value") or {}).get("latest", {}).get("built_at") or ""), int(str(r["key"])[len(PREFIX):]))
                 for r in rows if str(r.get("key", ""))[len(PREFIX):].isdigit() and (r.get("value") or {}).get("latest"))
    for built_at, client_id in due:
        if built_at >= cutoff or len(ran) + len(failed) >= max(1, int(limit)):
            continue
        try:
            run(client_id)
            ran.append(client_id)
        except AuditError as e:
            failed.append({"client_id": client_id, "why": e.code})
        except Exception as e:
            failed.append({"client_id": client_id, "why": type(e).__name__})
            _alert(f"client {client_id}: the scheduled SEO audit did not run ({type(e).__name__})")
    return {"ran": ran, "failed": failed, "waiting": sum(1 for b, _ in due if b < cutoff) - len(ran) - len(failed)}


def start_if_due(client_id: int) -> dict:
    """Onboarding's entry: the FIRST audit of an organic client, only when the
    owner switched automatic starts on. {"started": bool, "why"} — started
    means SENT; the audit exists for the client only when it is finished."""
    try:
        from core.admin_service import get_setting
        on = get_setting(AUTO_START_SETTING, False) is True
    except Exception:
        on = False
    if has_audit(client_id):
        return {"started": False, "why": "exists"}
    try:
        if _pending(client_id):
            return {"started": False, "why": "in_flight"}
    except Exception:
        return {"started": False, "why": "unreadable"}
    if not on:
        return {"started": False, "why": "waits_for_owner"}
    why = refusal(client_id)
    if why:
        return {"started": False, "why": why}
    run(client_id)
    return {"started": True, "why": ""}


# ─── What the client reads ───────────────────────────────────────────────────

T = {
    "title": _five("דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל", "Status report and action plan — your presence on Google",
                   "État des lieux et plan d'action — votre présence sur Google", "تقرير الوضع وخطة العمل — حضوركم في Google",
                   "Отчёт о состоянии и план действий — ваше присутствие в Google"),
    "by": _five("הכין: אורי · נמדד ב-{at}", "Prepared by Uri · measured {at}", "Préparé par Uri · mesuré le {at}",
                "أعدّه أوري · تم القياس في {at}", "Подготовил Ури · измерено {at}"),
    "s_phrases": _five("הביטויים שבדקנו", "The phrases we checked", "Les expressions vérifiées", "العبارات التي فحصناها", "Проверенные фразы"),
    "s_positions": _five("איפה האתר מופיע היום", "Where the site appears today", "Où le site apparaît aujourd'hui", "أين يظهر الموقع اليوم",
                         "Где сайт появляется сегодня"),
    "s_page_one": _five("מי באמת מופיע בעמוד הראשון", "Who really appears on the first page", "Qui apparaît vraiment en première page",
                        "من يظهر فعلًا في الصفحة الأولى", "Кто на самом деле на первой странице"),
    "s_technical": _five("מצב האתר עצמו", "The state of the site itself", "L'état du site lui-même", "حالة الموقع نفسه", "Состояние самого сайта"),
    "s_links": _five("קישורים מאתרים אחרים", "Links from other sites", "Liens depuis d'autres sites", "روابط من مواقع أخرى", "Ссылки с других сайтов"),
    "s_real": _five("כמה אנשים ראו ולחצו בפועל", "How many people really saw and clicked", "Combien de personnes ont vraiment vu et cliqué",
                    "كم شخصًا شاهد ونقر فعلًا", "Сколько людей реально увидели и нажали"),
    "s_strategy": _five("מה עושים, ובאיזה סדר", "What we do, and in what order", "Ce que nous faisons, et dans quel ordre", "ماذا نفعل وبأي ترتيب",
                        "Что делаем и в каком порядке"),
    "c_phrase": _five("ביטוי", "Phrase", "Expression", "العبارة", "Фраза"),
    "c_origin": _five("מאיפה", "From", "Origine", "المصدر", "Откуда"),
    "c_volume": _five("חיפושים בחודש בישראל", "Searches a month in Israel", "Recherches par mois en Israël", "عمليات بحث شهريًا في إسرائيل",
                      "Поисков в месяц в Израиле"),
    "c_position": _five("מיקום היום", "Position today", "Position aujourd'hui", "الترتيب اليوم", "Позиция сегодня"),
    "c_before": _five("בבדיקה הקודמת", "At the previous check", "Au contrôle précédent", "في الفحص السابق", "В прошлой проверке"),
    "c_site": _five("אתר", "Site", "Site", "الموقع", "Сайт"),
    "c_seen": _five("מופיע בעמוד הראשון ב-", "On the first page for", "En première page pour", "في الصفحة الأولى لـ", "На первой странице по"),
    "c_links_to": _five("מקשר אל", "Links to", "Renvoie vers", "يربط إلى", "Ссылается на"),
    "origin_agreed": _five("ביטוי יעד שסיכמנו", "an agreed target phrase", "expression cible convenue", "عبارة مستهدفة متفق عليها",
                           "согласованная целевая фраза"),
    "origin_derived": _five("נגזר ממה שהעסק מוכר", "derived from what the business sells", "déduit de ce que vend l'entreprise",
                            "مستنتج مما يبيعه النشاط", "выведено из того, что продаёт бизнес"),
    "origin_found": _five("האתר כבר מופיע בו בגוגל", "the site already appears for it on Google", "le site y apparaît déjà sur Google",
                          "الموقع يظهر فيها بالفعل على جوجل", "сайт уже появляется по ней в Google"),
    "hidden_row": _five("לא ניתן לקבוע: {n} תוצאות הגיעו בלי כתובת האתר שלהן", "cannot be determined: {n} results came back without their site address",
                        "indéterminable : {n} résultats sont arrivés sans l'adresse de leur site", "تعذّر التحديد: {n} نتائج وصلت بلا عنوان موقعها",
                        "определить нельзя: {n} результатов пришли без адреса сайта"),
    "page_one_hidden": _five("{n} תוצאות בעמוד הראשון הגיעו בלי כתובת האתר שלהן ולא נספרו.",
                             "{n} first-page results came back without their site address and were not counted.",
                             "{n} résultats de première page sont arrivés sans l'adresse de leur site et n'ont pas été comptés.",
                             "{n} نتائج في الصفحة الأولى وصلت بلا عنوان موقعها ولم تُحتسب.",
                             "{n} результатов первой страницы пришли без адреса сайта и не учтены."),
    "work_move_up": _five("היום במקום {a}: העבודה היא להעלות אותו", "at {a} today: the work is to move it up",
                          "en position {a} aujourd'hui : le travail est de le faire monter", "في المركز {a} اليوم: العمل هو رفعه",
                          "сегодня на {a} месте: задача — поднять выше"),
    "work_hold": _five("היום במקום הראשון: העבודה היא לשמור עליו", "first today: the work is to keep it there",
                       "premier aujourd'hui : le travail est de l'y maintenir", "الأول اليوم: العمل هو الحفاظ عليه",
                       "сегодня первое место: задача — удержать"),
    "work_enter": _five("היום לא ב-{n} התוצאות הראשונות: העבודה היא להיכנס אליהן", "not in the first {n} results today: the work is to get in",
                        "absent des {n} premiers résultats aujourd'hui : le travail est d'y entrer",
                        "ليس ضمن أول {n} نتائج اليوم: العمل هو الدخول إليها", "сегодня нет в первых {n} результатах: задача — войти в них"),
    "i_no_structured_data": _five("דף בלי הסימון שמסביר לגוגל מה יש בו (מוצר, מחיר, עסק)",
                                  "a page without the marking that tells Google what is on it (product, price, business)",
                                  "page sans le marquage qui explique à Google son contenu (produit, prix, entreprise)",
                                  "صفحة بلا العلامات التي تشرح لجوجل محتواها (منتج، سعر، نشاط)",
                                  "страница без разметки, объясняющей Google её содержание (товар, цена, компания)"),
    "i_not_in_sitemap": _five("דף שלא מופיע במפת האתר", "a page that is not in the site map", "page absente du plan du site",
                              "صفحة غير مدرجة في خريطة الموقع", "страница отсутствует в карте сайта"),
    "n_of": _five("{n} מתוך {t} ביטויים", "{n} of {t} phrases", "{n} expressions sur {t}", "{n} من {t} عبارات", "{n} из {t} фраз"),
    "not_ranking": _five("לא נמצא ב-{n} התוצאות הראשונות", "not found in the first {n} results", "absent des {n} premiers résultats",
                         "غير موجود في أول {n} نتائج", "не найден в первых {n} результатах"),
    "st_no_data": _five("אין נתון", "no data", "pas de donnée", "لا توجد بيانات", "нет данных"),
    "st_not_sent": _five("לא נשלח: עצרנו בתקרת ההוצאה היומית שלנו", "not sent: we stopped at our own daily spending limit",
                         "non envoyé : arrêté à notre propre plafond de dépense quotidien", "لم يُرسل: توقفنا عند حدّ إنفاقنا اليومي",
                         "не отправлено: мы остановились на собственном дневном лимите расходов"),
    "st_refused": _five("המקור סירב לבקשה: «{said}»", "the source refused the request: “{said}”", "la source a refusé la demande : « {said} »",
                        "رفض المصدر الطلب: «{said}»", "источник отклонил запрос: «{said}»"),
    "st_not_connected": _five("עוד לא מחובר", "not connected yet", "pas encore connecté", "غير متصل بعد", "ещё не подключено"),
    "st_not_run": _five("לא נבדק בריצה הזו", "not checked in this run", "non vérifié lors de cette exécution", "لم يُفحص في هذا التشغيل",
                        "не проверено в этом запуске"),
    "approx_row": _five("בערך מקום {n} (קריאה אחת, לא מיקום מוכרע)", "about place {n} (approximate, single read)",
                        "environ {n}e place (approximatif, une seule lecture)", "تقريبًا المركز {n} (قراءة واحدة، غير مؤكد)",
                        "примерно {n}-е место (приблизительно, одно чтение)"),
    "st_error": _five("הבדיקה לא הצליחה", "the check did not succeed", "la vérification n'a pas abouti", "لم ينجح الفحص", "проверка не удалась"),
    "src_keyword_planner": _five("נתוני החיפוש של גוגל, דרך החשבון שלכם", "Google's own search data, through your account",
                                 "les données de recherche de Google, via votre compte", "بيانات بحث جوجل عبر حسابكم",
                                 "данные поиска Google через ваш аккаунт"),
    "src_search_data": _five("מאגר נתוני חיפוש", "a search-data source", "une source de données de recherche", "مصدر لبيانات البحث",
                             "источник поисковых данных"),
    "src_search_results": _five("בדיקה חיה של תוצאות החיפוש בגוגל בישראל", "a live check of Google's search results in Israel",
                                "une vérification en direct des résultats Google en Israël", "فحص مباشر لنتائج بحث جوجل في إسرائيل",
                                "живая проверка результатов поиска Google в Израиле"),
    "src_page_crawl": _five("סריקה של דפי האתר", "a crawl of the site's pages", "une exploration des pages du site", "فحص لصفحات الموقع",
                            "обход страниц сайта"),
    "src_page_speed": _five("בדיקת המהירות של גוגל", "Google's speed test", "le test de vitesse de Google", "اختبار السرعة من جوجل",
                            "тест скорости Google"),
    "src_links": _five("בדיקת הקישורים אל האתר", "a check of the links to the site", "une vérification des liens vers le site",
                       "فحص للروابط إلى الموقع", "проверка ссылок на сайт"),
    "src_site_files": _five("קריאה ישירה מהאתר", "read straight from the site", "lu directement sur le site", "قراءة مباشرة من الموقع",
                            "прочитано прямо с сайта"),
    "src_search_console": _five("הנתונים של גוגל על האתר שלכם", "Google's own data about your site", "les données de Google sur votre site",
                                "بيانات جوجل عن موقعكم", "данные Google о вашем сайте"),
    "source_line": _five("מקור: {source} · נמדד ב-{at}", "Source: {source} · measured {at}", "Source : {source} · mesuré le {at}",
                         "المصدر: {source} · تم القياس في {at}", "Источник: {source} · измерено {at}"),
    "named_none": _five("לא ציינתם מתחרים, אז אין מה להשוות אליו: זו הרשימה של מי שמופיע בפועל.",
                        "You named no competitors, so there is nothing to compare with: this is who really appears.",
                        "Vous n'avez nommé aucun concurrent, il n'y a donc rien à comparer : voici qui apparaît réellement.",
                        "لم تذكروا منافسين، فلا يوجد ما نقارن به: هذه قائمة من يظهر فعلًا.",
                        "Вы не назвали конкурентов, сравнивать не с чем: вот кто появляется на деле."),
    "named_missing": _five("מתחרים שציינתם ולא מופיעים בעמוד הראשון באף ביטוי שבדקנו: {names}.",
                           "Competitors you named that are not on the first page for any phrase we checked: {names}.",
                           "Concurrents que vous avez nommés et absents de la première page pour toutes les expressions vérifiées : {names}.",
                           "منافسون ذكرتموهم ولا يظهرون في الصفحة الأولى لأي عبارة فحصناها: {names}.",
                           "Названные вами конкуренты, которых нет на первой странице ни по одной проверенной фразе: {names}."),
    "unnamed_present": _five("אתרים שכן מופיעים שם ולא ציינתם אותם כמתחרים: {names}.",
                             "Sites that do appear there and that you did not name as competitors: {names}.",
                             "Sites qui y apparaissent et que vous n'avez pas nommés comme concurrents : {names}.",
                             "مواقع تظهر هناك ولم تذكروها كمنافسين: {names}.",
                             "Сайты, которые там есть и которых вы не называли конкурентами: {names}."),
    "named_match": _five("המתחרים שציינתם הם גם אלה שמופיעים בעמוד הראשון.", "The competitors you named are also the ones on the first page.",
                         "Les concurrents que vous avez nommés sont aussi ceux de la première page.",
                         "المنافسون الذين ذكرتموهم هم أنفسهم من يظهر في الصفحة الأولى.",
                         "Названные вами конкуренты — те же, кто на первой странице."),
    "pages_scope": _five("נסרקו {n} דפים (לא כל האתר).", "{n} pages were crawled (not the whole site).",
                         "{n} pages ont été explorées (pas tout le site).", "تم فحص {n} صفحات (ليس الموقع كله).",
                         "Проверено страниц: {n} (не весь сайт)."),
    "issue_line": _five("{what}: ב-{n} מתוך {t} דפים", "{what}: on {n} of {t} pages", "{what} : sur {n} pages sur {t}",
                        "{what}: في {n} من {t} صفحات", "{what}: на {n} из {t} страниц"),
    "i_is_broken": _five("דף שלא נטען", "a page that does not load", "page qui ne se charge pas", "صفحة لا تُحمَّل", "страница не загружается"),
    "i_is_4xx_code": _five("דף שמחזיר «לא נמצא»", "a page that answers “not found”", "page qui répond « introuvable »",
                           "صفحة تعيد «غير موجود»", "страница отвечает «не найдено»"),
    "i_is_5xx_code": _five("דף שמחזיר שגיאת שרת", "a page that answers with a server error", "page qui répond par une erreur serveur",
                           "صفحة تعيد خطأ خادم", "страница отвечает ошибкой сервера"),
    "i_is_redirect": _five("דף שמפנה לכתובת אחרת", "a page that sends visitors to another address", "page qui renvoie vers une autre adresse",
                           "صفحة تحوّل إلى عنوان آخر", "страница перенаправляет на другой адрес"),
    "i_broken_links": _five("קישורים שבורים בדף", "broken links on the page", "liens cassés sur la page", "روابط معطلة في الصفحة",
                            "битые ссылки на странице"),
    "i_broken_resources": _five("תמונות או קבצים שלא נטענים", "images or files that do not load", "images ou fichiers qui ne se chargent pas",
                                "صور أو ملفات لا تُحمَّل", "изображения или файлы не загружаются"),
    "i_no_title": _five("דף בלי כותרת לגוגל", "a page with no title for Google", "page sans titre pour Google", "صفحة بلا عنوان لجوجل",
                        "страница без заголовка для Google"),
    "i_no_description": _five("דף בלי התיאור שמופיע מתחת לכותרת בגוגל", "a page without the description shown under the title on Google",
                              "page sans la description affichée sous le titre dans Google", "صفحة بلا الوصف الذي يظهر تحت العنوان في جوجل",
                              "страница без описания, которое Google показывает под заголовком"),
    "i_no_h1_tag": _five("דף בלי כותרת ראשית", "a page with no main heading", "page sans titre principal", "صفحة بلا عنوان رئيسي",
                         "страница без главного заголовка"),
    "i_duplicate_title": _five("אותה כותרת ביותר מדף אחד", "the same title on more than one page", "le même titre sur plusieurs pages",
                               "العنوان نفسه في أكثر من صفحة", "один и тот же заголовок на нескольких страницах"),
    "i_duplicate_description": _five("אותו תיאור ביותר מדף אחד", "the same description on more than one page",
                                     "la même description sur plusieurs pages", "الوصف نفسه في أكثر من صفحة",
                                     "одно и то же описание на нескольких страницах"),
    "i_is_http": _five("דף בכתובת לא מאובטחת", "a page on an unsecured address", "page sur une adresse non sécurisée", "صفحة على عنوان غير آمن",
                       "страница на незащищённом адресе"),
    "i_high_loading_time": _five("דף שנטען לאט", "a page that loads slowly", "page lente à charger", "صفحة بطيئة التحميل",
                                 "страница загружается медленно"),
    "robots_yes": _five("קובץ ההנחיות למנועי החיפוש: קיים", "The instructions file for search engines: present",
                        "Le fichier d'instructions pour les moteurs de recherche : présent", "ملف التعليمات لمحركات البحث: موجود",
                        "Файл инструкций для поисковиков: есть"),
    "robots_no": _five("קובץ ההנחיות למנועי החיפוש: לא נמצא", "The instructions file for search engines: not found",
                       "Le fichier d'instructions pour les moteurs de recherche : introuvable", "ملف التعليمات لمحركات البحث: غير موجود",
                       "Файл инструкций для поисковиков: не найден"),
    "sitemap_yes": _five("מפת האתר: קיימת", "The site map: present", "Le plan du site : présent", "خريطة الموقع: موجودة", "Карта сайта: есть"),
    "sitemap_no": _five("מפת האתר: לא נמצאה", "The site map: not found", "Le plan du site : introuvable", "خريطة الموقع: غير موجودة",
                        "Карта сайта: не найдена"),
    "files_unknown": _five("{what}: {state}", "{what}: {state}", "{what} : {state}", "{what}: {state}", "{what}: {state}"),
    "w_robots": _five("קובץ ההנחיות למנועי החיפוש", "The instructions file for search engines", "Le fichier d'instructions pour les moteurs",
                      "ملف التعليمات لمحركات البحث", "Файл инструкций для поисковиков"),
    "w_sitemap": _five("מפת האתר", "The site map", "Le plan du site", "خريطة الموقع", "Карта сайта"),
    "speed": _five("מהירות בטלפון נייד: ציון {n} מתוך 100", "Speed on a mobile phone: {n} out of 100", "Vitesse sur mobile : {n} sur 100",
                   "السرعة على الهاتف المحمول: {n} من 100", "Скорость на телефоне: {n} из 100"),
    "speed_none": _five("מהירות בטלפון נייד: {state}", "Speed on a mobile phone: {state}", "Vitesse sur mobile : {state}",
                        "السرعة على الهاتف المحمول: {state}", "Скорость на телефоне: {state}"),
    "indexation": _five("האם גוגל מכיר את כל הדפים: {state}. את זה רק הנתונים של גוגל על האתר יכולים לומר, ואנחנו לא מעריכים במקומם.",
                        "Whether Google knows all the pages: {state}. Only Google's own data about the site can say, and we do not estimate in its place.",
                        "Google connaît-il toutes les pages : {state}. Seules les données de Google sur le site peuvent le dire ; nous n'estimons pas à leur place.",
                        "هل يعرف جوجل كل الصفحات: {state}. بيانات جوجل عن الموقع وحدها تجيب، ولا نقدّر بدلًا منها.",
                        "Знает ли Google все страницы: {state}. Это могут сказать только данные Google о сайте, и мы не оцениваем вместо них."),
    "links_own": _five("אל האתר שלכם מקשרים {sites} אתרים, ב-{links} קישורים.", "{sites} sites link to your site, with {links} links.",
                       "{sites} sites renvoient vers le vôtre, avec {links} liens.", "{sites} مواقع تربط إلى موقعكم بـ {links} روابط.",
                       "На ваш сайт ссылаются {sites} сайтов, всего {links} ссылок."),
    "links_own_none": _five("הקישורים אל האתר שלכם: {state}", "Links to your site: {state}", "Liens vers votre site : {state}",
                            "الروابط إلى موقعكم: {state}", "Ссылки на ваш сайт: {state}"),
    "gap_intro": _five("אתרים שמקשרים אל מי שמופיע בעמוד הראשון ולא אליכם. זו רשימת פנייה: מבקשים קישור כשיש סיבה אמיתית. אנחנו לא קונים קישורים.",
                       "Sites that link to those on the first page and not to you. This is a list to approach: we ask for a link where there is a real reason. We never buy links.",
                       "Sites qui renvoient vers ceux de la première page et pas vers vous. C'est une liste de contacts : on demande un lien quand il y a une vraie raison. Nous n'achetons jamais de liens.",
                       "مواقع تربط إلى من يظهر في الصفحة الأولى ولا تربط إليكم. هذه قائمة للتواصل: نطلب رابطًا عند وجود سبب حقيقي. لا نشتري روابط أبدًا.",
                       "Сайты, которые ссылаются на тех, кто на первой странице, но не на вас. Это список для обращения: мы просим ссылку, когда есть настоящая причина. Ссылки мы не покупаем."),
    "gap_none": _five("רשימת הפנייה: {state}", "The list to approach: {state}", "La liste de contacts : {state}", "قائمة التواصل: {state}",
                      "Список для обращения: {state}"),
    "gap_empty": _five("לא נמצאו אתרים שמקשרים אליהם ולא אליכם, מתוך מה שנקרא.", "No site was found that links to them and not to you, in what was read.",
                       "Aucun site trouvé qui renvoie vers eux et pas vers vous, dans ce qui a été lu.",
                       "لم يُعثر على مواقع تربط إليهم ولا تربط إليكم ضمن ما قُرئ.", "В прочитанном не нашлось сайтов, ссылающихся на них, но не на вас."),
    "real_none": _five("כמה פעמים האתר הוצג בגוגל וכמה לחצו עליו: {state}. המספרים האלה מגיעים רק מהנתונים של גוגל על האתר שלכם, ועד שהם מחוברים אנחנו לא מעריכים אותם.",
                       "How often the site was shown on Google and how many clicked: {state}. These numbers come only from Google's own data about your site, and until that is connected we do not estimate them.",
                       "Combien de fois le site a été affiché dans Google et combien ont cliqué : {state}. Ces chiffres viennent uniquement des données de Google sur votre site ; tant qu'elles ne sont pas connectées, nous ne les estimons pas.",
                       "كم مرة عُرض الموقع في جوجل وكم نقروا عليه: {state}. هذه الأرقام تأتي فقط من بيانات جوجل عن موقعكم، وحتى تُربط لا نقدّرها.",
                       "Сколько раз сайт показывался в Google и сколько нажали: {state}. Эти цифры приходят только из данных Google о вашем сайте; пока они не подключены, мы их не оцениваем."),
    "h_winnable": _five("ביטויים ששווה לעבוד עליהם, לפי הסדר", "Phrases worth working on, in order", "Expressions à travailler, dans l'ordre",
                        "عبارات تستحق العمل عليها بالترتيب", "Фразы, над которыми стоит работать, по порядку"),
    "h_not_worth": _five("ביטויים שלא שווה לרדוף אחריהם עכשיו", "Phrases not worth chasing now", "Expressions à ne pas poursuivre pour l'instant",
                         "عبارات لا تستحق الملاحقة الآن", "Фразы, за которыми сейчас не стоит гнаться"),
    "h_steps": _five("מה עושים", "What we do", "Ce que nous faisons", "ماذا نفعل", "Что делаем"),
    "abandon": _five("מתי עוצרים ומשנים כיוון: {condition} בודקים את זה ב-{by}.", "When we stop and change course: {condition} We check it on {by}.",
                     "Quand nous arrêtons et changeons de cap : {condition} Nous le vérifions le {by}.",
                     "متى نتوقف ونغيّر الاتجاه: {condition} نفحص ذلك في {by}.", "Когда останавливаемся и меняем курс: {condition} Проверяем {by}."),
    "months": _five("הערכת זמן עד תזוזה ברורה בביטויים האלה: כ-{n} חודשים. זו הערכה שלנו, לא מספר שנמדד ולא הבטחה למיקום.",
                    "Estimated time to clear movement on these phrases: about {n} months. This is our estimate, not a measured figure and not a promise of a position.",
                    "Délai estimé avant un mouvement net sur ces expressions : environ {n} mois. C'est notre estimation, pas un chiffre mesuré ni une promesse de position.",
                    "الوقت المقدَّر حتى تحرك واضح في هذه العبارات: نحو {n} أشهر. هذا تقديرنا، وليس رقمًا مقيسًا ولا وعدًا بترتيب.",
                    "Оценка времени до заметного движения по этим фразам: около {n} мес. Это наша оценка, не измеренная цифра и не обещание позиции."),
    "strategy_none": _five("האסטרטגיה עוד לא נכתבה לדוח הזה.", "The strategy has not been written for this report yet.",
                           "La stratégie n'a pas encore été rédigée pour ce rapport.", "لم تُكتب الاستراتيجية لهذا التقرير بعد.",
                           "Стратегия для этого отчёта ещё не написана."),
    "judgment": _five("זה שיקול דעת מקצועי שלנו על סמך המדידות שלמעלה, לא מדידה בפני עצמה.",
                      "This is our professional judgment based on the measurements above, not a measurement in itself.",
                      "C'est notre jugement professionnel fondé sur les mesures ci-dessus, pas une mesure en soi.",
                      "هذا تقديرنا المهني استنادًا إلى القياسات أعلاه، وليس قياسًا بحد ذاته.",
                      "Это наше профессиональное суждение на основе измерений выше, а не измерение само по себе."),
    "move_up": _five("עלה מ-{a} ל-{b}", "up from {a} to {b}", "monté de {a} à {b}", "صعد من {a} إلى {b}", "поднялся с {a} до {b}"),
    "move_down": _five("ירד מ-{a} ל-{b}", "down from {a} to {b}", "descendu de {a} à {b}", "نزل من {a} إلى {b}", "опустился с {a} до {b}"),
    "move_same": _five("בלי שינוי ({a})", "unchanged ({a})", "inchangé ({a})", "دون تغيير ({a})", "без изменений ({a})"),
    "move_in": _five("נכנס לתוצאות, במקום {b}", "entered the results, at {b}", "entré dans les résultats, en {b}", "دخل النتائج في المركز {b}",
                     "вошёл в результаты, место {b}"),
    "move_out": _five("היה במקום {a}, עכשיו לא בתוצאות שנקראו", "was at {a}, now not in the results read", "était en {a}, absent des résultats lus",
                      "كان في المركز {a}، والآن خارج النتائج المقروءة", "был на {a}, сейчас вне прочитанных результатов"),
    "move_first": _five("בדיקה ראשונה", "first check", "premier contrôle", "أول فحص", "первая проверка"),
    "summary": _five("{r} מתוך {t} הביטויים שנבדקו מופיעים ב-{d} התוצאות הראשונות. נמדד ב-{at}.",
                     "{r} of the {t} phrases checked appear in the first {d} results. Measured {at}.",
                     "{r} des {t} expressions vérifiées apparaissent dans les {d} premiers résultats. Mesuré le {at}.",
                     "{r} من {t} عبارات مفحوصة تظهر في أول {d} نتائج. تم القياس في {at}.",
                     "{r} из {t} проверенных фраз есть в первых {d} результатах. Измерено {at}."),
    # The only two moments the specialist speaks about an audit by himself. `told_sent` carries NO NUMBER: the wait is
    # minutes or hours, and any figure would be wrong one way or the other (a test holds it).
    "told_sent": _five("אנחנו עוברים עכשיו על האתר שלכם ועל מה שקורה סביבו בחיפוש. זה לוקח זמן — נעדכן ברגע שזה מוכן.",
                       "We are now going over your site and what happens around it in search. It takes time — we will update you the moment it is ready.",
                       "Nous passons maintenant en revue votre site et ce qui se passe autour de lui dans la recherche. Cela prend du temps — nous vous prévenons dès que c'est prêt.",
                       "نراجع الآن موقعكم وما يحدث حوله في البحث. هذا يستغرق وقتًا — سنبلغكم فور جاهزيته.",
                       "Сейчас мы изучаем ваш сайт и то, что происходит вокруг него в поиске. Это требует времени — сообщим, как только всё будет готово."),
    # No place is named in words here: the line carries the destination itself (core/destinations), drawn under it as a
    # button and the place's on-screen name. ("the organic area" was a place no screen had - client 27, 2026-12-04.)
    "told_ready": _five("דוח המצב ותכנית הפעולה על הנוכחות שלכם בגוגל מוכן. אפשר לפתוח אותו מכאן, ולשאול אותי עליו כאן.",
                        "Your status report and action plan for your presence on Google is ready. You can open it from here, and ask me about it here.",
                        "Votre état des lieux et plan d'action pour votre présence sur Google est prêt. Vous pouvez l'ouvrir d'ici, et m'interroger à son sujet ici.",
                        "تقرير الوضع وخطة العمل لحضوركم في Google جاهز. يمكنكم فتحه من هنا، وسؤالي عنه هنا.",
                        "Ваш отчёт о состоянии и план действий по присутствию в Google готов. Его можно открыть отсюда и здесь же задать мне вопросы о нём."),
    "told_updated": _five("דוח המצב ותכנית הפעולה על הנוכחות שלכם בגוגל עודכן במדידה חדשה, כולל מה שזז מאז הבדיקה הקודמת. אפשר לפתוח אותו מכאן.",
                          "Your status report and action plan for your presence on Google has been updated with a new measurement, including what moved since the previous check. You can open it from here.",
                          "Votre état des lieux et plan d'action pour votre présence sur Google a été mis à jour avec une nouvelle mesure, avec ce qui a bougé depuis le contrôle précédent. Vous pouvez l'ouvrir d'ici.",
                          "تم تحديث تقرير الوضع وخطة العمل لحضوركم في Google بقياس جديد، مع ما تغيّر منذ الفحص السابق. يمكنكم فتحه من هنا.",
                          "Ваш отчёт о состоянии и план действий по присутствию в Google обновлён новым измерением, вместе с тем, что изменилось с прошлой проверки. Его можно открыть отсюда."),
    "open": _five("לפתוח את הדוח", "Open the report", "Ouvrir le rapport", "فتح التقرير", "Открыть отчёт"),
}


def t(key: str, lang: str, **values) -> str:
    table = T[key]
    text = table.get(lang) or table["en"]
    return text.format(**values) if values else text


def _state_words(item: dict, lang: str) -> str:
    """The words for a figure that is NOT measured. The vendor's refusal is quoted; our own stop is said as ours."""
    state = (item or {}).get("state") or ERROR
    if state == REFUSED:
        from core import vendor_names
        said = str(item.get("said") or item.get("detail") or "").strip()
        try:
            said = vendor_names.scrub(said, lang)
        except Exception:
            pass
        return t("st_refused", lang, said=said) if said else t("st_error", lang)
    return t({NO_DATA: "st_no_data", NOT_SENT: "st_not_sent", NOT_CONNECTED: "st_not_connected", NOT_RUN: "st_not_run"}.get(state, "st_error"), lang)


def _stamp(at: str, lang: str, zone: str) -> str:
    from core import clock
    return clock.stamp(at, lang, zone) or ""


def _source(source: str, at: str, lang: str, zone: str) -> str:
    return t("source_line", lang, source=t(f"src_{source}", lang), at=_stamp(at, lang, zone))


def _movement(before, now_row: dict, lang: str) -> str:
    """`before`: None = this is the first audit; an int = the position then;
    "not_ranking" = read then and not found; anything else = no reading then."""
    if before is None:
        return t("move_first", lang)
    if now_row.get("state") not in ("ranking", "not_ranking") or not (isinstance(before, int) or before == "not_ranking"):
        return ""                                    # one of the two is not a reading: no movement is claimed
    now = now_row.get("position") if now_row.get("state") == "ranking" else None
    was = before if isinstance(before, int) else None
    if was is None and now is None:
        return ""
    if was is None:
        return t("move_in", lang, b=now)
    if now is None:
        return t("move_out", lang, a=was)
    return t("move_same", lang, a=was) if was == now else t("move_up" if now < was else "move_down", lang, a=was, b=now)


def client_view(client_id: int, lang: str = None, value: dict = None) -> dict:
    """The report as the client reads it: sections of lines and tables, every
    figure with its source and the time it was measured (the client's zone).
    Nothing internal: no buffer, no internal estimate, no cost, no vendor."""
    from core import client_language
    own_read = value is None
    value = stored(client_id) if value is None else value
    if not value:
        return {"has_audit": False}
    if own_read and held_reason(value):
        # HELD: not shown to the client and not handed to an agent (status, prompt_block and the page all read here).
        # The owner's route passes the stored value itself and still sees it.
        return {"has_audit": False, "held": True, "held_reason": held_reason(value)}
    audit, history = value["latest"], value.get("history") or []
    lang = lang if lang in LANGS else (audit.get("language") if audit.get("language") in LANGS else client_language.resolve(client_id, None))
    zone = _zone(client_id)
    previous = (history[-2].get("positions") or {}) if len(history) > 1 else {}
    first = len(history) <= 1
    positions = {r["phrase"]: r for r in audit.get("positions") or []}
    sections = []

    # 1 + 2: the phrases and where the site stands, agreed target phrases first
    rows = []
    for row in (audit.get("phrases") or {}).get("rows") or []:
        pos = positions.get(row["phrase"]) or {"state": NOT_RUN}
        volume = row["volume"]
        where = (str(pos["position"]) if pos["state"] == "ranking"
                 else t("approx_row", lang, n=(pos.get("approximate") or {}).get("position")) if pos["state"] == APPROXIMATE
                 else t("not_ranking", lang, n=pos.get("depth") or POSITION_DEPTH)
                 if pos["state"] == "not_ranking" else t("hidden_row", lang, n=pos.get("hidden") or 0)
                 if pos.get("detail") == "addresses_hidden" else _state_words(pos, lang))
        rows.append({"cells": [row["phrase"], t(f"origin_{row['origin']}", lang),
                               str(volume["value"]) if volume["state"] == MEASURED else _state_words(volume, lang), where,
                               _movement(None if first else previous.get(row["phrase"], "unknown"), pos, lang)],
                     "agreed": row["origin"] == "agreed"})
    checked = [p for p in positions.values() if p["state"] in ("ranking", "not_ranking")]
    notes = []
    if (audit.get("phrases") or {}).get("volume_source") and (audit["phrases"]["rows"]):
        notes.append(f'{t("c_volume", lang)} — ' + _source(audit["phrases"]["volume_source"], audit["phrases"]["rows"][0]["volume"]["at"], lang, zone))
    if positions:
        notes.append(f'{t("c_position", lang)} — ' + _source("search_results", next(iter(positions.values()))["at"], lang, zone))
    sections.append({"key": "positions", "title": t("s_positions", lang),
                     "columns": [t("c_phrase", lang), t("c_origin", lang), t("c_volume", lang), t("c_position", lang), t("c_before", lang)],
                     "rows": rows, "lines": [], "notes": notes})

    # 3: who is on page one
    one, lines = audit.get("page_one") or {}, []
    if one.get("state") != MEASURED:
        lines.append(_state_words(one if one else {"state": NOT_RUN}, lang))
    elif not one.get("believed"):
        lines.append(t("named_none", lang))
    else:
        if one.get("believed_not_on_page_one"):
            lines.append(t("named_missing", lang, names=", ".join(b["name"] or b["domain"] for b in one["believed_not_on_page_one"])))
        if one.get("actual_not_named"):
            lines.append(t("unnamed_present", lang, names=", ".join(a["domain"] for a in one["actual_not_named"])))
        if not one.get("believed_not_on_page_one") and not one.get("actual_not_named"):
            lines.append(t("named_match", lang))
    if one.get("hidden"):
        lines.append(t("page_one_hidden", lang, n=one["hidden"]))
    sections.append({"key": "page_one", "title": t("s_page_one", lang), "columns": [t("c_site", lang), t("c_seen", lang)],
                     "rows": [{"cells": [a["domain"], t("n_of", lang, n=a["phrases"], t=a["of"])]} for a in one.get("actual") or []],
                     "lines": lines,
                     "notes": [_source("search_results", one.get("at", ""), lang, zone)] if one.get("state") == MEASURED else []})

    # 4: the site itself
    tech, lines = audit.get("technical") or {}, []
    lines.append(t("pages_scope", lang, n=tech.get("pages_crawled") or 0))
    for key, count in (tech.get("summary") or {}).items():
        if count["pages"]:
            lines.append(t("issue_line", lang, what=t(f"i_{key}", lang), n=count["pages"], t=count["of"]))
    for name in ("robots", "sitemap"):
        item = tech.get(name) or {"state": NOT_RUN}
        lines.append(t(f"{name}_{'yes' if item['value'] else 'no'}", lang) if item["state"] == MEASURED
                     else t("files_unknown", lang, what=t(f"w_{name}", lang), state=_state_words(item, lang)))
    speed = tech.get("mobile_speed") or {"state": NOT_RUN}
    lines.append(t("speed", lang, n=speed["value"]) if speed["state"] == MEASURED else t("speed_none", lang, state=_state_words(speed, lang)))
    lines.append(t("indexation", lang, state=_state_words(tech.get("indexation") or {"state": NOT_CONNECTED}, lang)))
    notes = []
    crawled = [p for p in tech.get("pages") or [] if p["state"] == MEASURED]
    if crawled:
        notes.append(_source("page_crawl", crawled[0]["at"], lang, zone))
    for item in [p for p in tech.get("pages") or [] if p["state"] != MEASURED][:1]:
        lines.append(f'{t("src_page_crawl", lang)}: {_state_words(item, lang)}')
    if speed["state"] == MEASURED:
        notes.append(_source("page_speed", speed["at"], lang, zone))
    sections.append({"key": "technical", "title": t("s_technical", lang), "columns": [], "rows": [], "lines": lines, "notes": notes})

    # 5: links from other sites
    links, lines = audit.get("backlinks") or {}, []
    own = links.get("own") or {}
    if own and all(v["state"] == MEASURED for v in own.values()):
        lines.append(t("links_own", lang, sites=own["linking_sites"]["value"], links=own["links"]["value"]))
    else:
        lines.append(t("links_own_none", lang, state=_state_words(next(iter(own.values()), {"state": NOT_RUN}), lang)))
    gap_rows = [{"cells": [g["domain"], ", ".join(g["links_to"])]} for g in links.get("gap") or []]
    if links.get("gap_state") != MEASURED:
        lines.append(t("gap_none", lang, state=_state_words({"state": links.get("gap_state") or NOT_RUN, "said": links.get("gap_detail")}, lang)))
    else:
        lines.append(t("gap_intro", lang) if gap_rows else t("gap_empty", lang))
    sections.append({"key": "links", "title": t("s_links", lang), "columns": [t("c_site", lang), t("c_links_to", lang)] if gap_rows else [],
                     "rows": gap_rows, "lines": lines, "notes": [_source("links", links.get("at", ""), lang, zone)] if links.get("at") else []})

    # real impressions and clicks: Search Console's, never an estimate
    sections.append({"key": "real", "title": t("s_real", lang), "columns": [], "rows": [],
                     "lines": [t("real_none", lang, state=_state_words(audit.get("search_console") or {"state": NOT_CONNECTED}, lang))], "notes": []})

    # 6: the strategy — committed figures only
    strategy, lines, blocks = audit.get("strategy") or {}, [], []
    if strategy.get("state") != MEASURED:
        lines.append(t("strategy_none", lang))
    else:
        from core import client_speech
        say = lambda text: client_speech.plain(text, lang)        # noqa: E731 — the model's words, through the terms table
        def work(w):
            if w.get("work") in ("move_up", "hold"):
                return f' ({t("work_" + w["work"], lang, a=w.get("position"))})'
            return f' ({t("work_enter", lang, n=POSITION_DEPTH)})' if w.get("work") == "enter" else ""
        blocks.append({"title": t("h_winnable", lang),
                       "items": [f'{n}. {w["phrase"]}{work(w)} — {say(w["why"])}' for n, w in enumerate(strategy["winnable"], 1)]})
        if strategy.get("not_worth"):
            blocks.append({"title": t("h_not_worth", lang), "items": [f'{w["phrase"]} — {say(w["why"])}' for w in strategy["not_worth"]]})
        if strategy.get("steps"):
            blocks.append({"title": t("h_steps", lang), "items": [f'{n}. {say(s["what"])} — {say(s["why"])}' for n, s in enumerate(strategy["steps"], 1)]})
        lines.append(t("abandon", lang, condition=say(strategy["abandon"]["condition"]), by=_day(strategy["abandon"]["by"], lang)))
        lines.append(t("months", lang, n=_num(strategy["committed_months"])))
        lines.append(t("judgment", lang))
    sections.append({"key": "strategy", "title": t("s_strategy", lang), "columns": [], "rows": [], "lines": lines, "blocks": blocks, "notes": []})

    built = _stamp(audit.get("built_at", ""), lang, zone)
    return {"has_audit": True, "language": lang, "title": t("title", lang), "by": t("by", lang, at=built), "built_at": audit.get("built_at"),
            "summary": t("summary", lang, r=sum(1 for p in checked if p["state"] == "ranking"), t=len(checked), d=POSITION_DEPTH, at=built),
            "sections": sections, "view_url": VIEW_PATH, "open_label": t("open", lang)}


def _num(value) -> str:
    return str(int(value)) if float(value) == int(value) else str(value)


def _day(iso: str, lang: str) -> str:
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return str(iso)
    sep = "." if lang == "ru" else "/"
    return f"{d.day:02d}{sep}{d.month:02d}{sep}{d.year}"


def _held(client_id: int) -> dict:
    rows = (_db().table("app_settings").select("value").eq("key", f"{HELD_PREFIX}{int(client_id)}").limit(1).execute().data or [])
    return rows[0].get("value") if rows and isinstance(rows[0].get("value"), dict) else {}


def raw_view(client_id: int) -> dict:
    """OWNER ONLY, READS ONLY (scripts/seo_audit_raw.sh): what each audited phrase's stored results hold - how many
    results came back, the first ten hosts, every result under ANY host of the client with its position, and the
    request that was sent beside the request the live probe sends. No vendor call; the hosts are visited once each."""
    from core import dataforseo_connector as dfs, seo_method
    out = {"client_id": client_id, "audits": []}
    for name, audit in (("released", (stored(client_id) or {}).get("latest") or {}), ("held_by_review", _held(client_id))):
        if not audit:
            continue
        domain, lang = audit.get("domain") or "", audit.get("language") or "he"
        try:
            hosts = seo_method.read_hosts(domain, seo_method._known_hosts(client_id), [],
                                          seo_method.same_name(domain, _seen_domains(audit.get("positions"))))
        except Exception as e:
            hosts = {"main": domain, "own": [domain], "rows": [], "detail": type(e).__name__}
        origin = {_norm(p["phrase"]): p for p in (audit.get("phrases") or {}).get("rows") or []}
        named = set(seo_method.same_name(domain, _seen_domains(audit.get("positions"))))
        rows = []
        for row in audit.get("positions") or []:
            phrase = row.get("phrase")
            urls = (row.get("serp") or {}).get("urls") or {}
            everything = (row.get("above") or []) + [{"domain": p["domain"], "position": p["position"]} for p in row.get("page_one") or []]
            own = sorted({(h["position"], h["domain"]) for h in everything if seo_method.is_own(h["domain"], hosts)}
                         | ({(row["position"], row.get("host") or _host(domain))} if row.get("state") == "ranking" else set()))
            as_queue = {k: v for k, v in dfs._task("serp", keyword=phrase, language=lang, depth=POSITION_DEPTH).items() if k != "keyword"}
            as_live = {k: v for k, v in dfs._task("serp", keyword=phrase, language=lang).items() if k != "keyword"}
            rows.append({"phrase": phrase, "origin": (origin.get(_norm(phrase)) or {}).get("origin"),
                         "volume": ((origin.get(_norm(phrase)) or {}).get("volume") or {}).get("value"),
                         "state": row.get("state"), "position": row.get("position"), "detail": row.get("detail"),
                         "read": row.get("read") or "not stored for this audit (stored from 2026-12-05 on)",
                         "domains_above_stored": len(row.get("above") or []),
                         "first_ten": [{"position": p["position"], "host": p["domain"], "url": urls.get(str(p["position"]), "not stored")}
                                       for p in row.get("page_one") or []],
                         "client_hosts_found": [{"position": p, "host": h} for p, h in own],
                         # a host that carries the client's name on another domain, whether or not the visit tied it
                         "same_name_hosts_found": sorted(({"position": h["position"], "host": h["domain"]} for h in everything
                                                          if h["domain"] in named), key=lambda h: h["position"]),
                         "sent": row.get("sent") or "not stored for this audit (stored from 2026-12-05 on)",
                         "queue_request_now": {**as_queue, "method": "queue (task_post, priority 1)"},
                         "live_probe_request_now": {**as_live, "method": "live"},
                         "not_sent_by_either": "from 2026-12-05 device and search-engine domain are sent in both; before it neither was, "
                                               "and the vendor's defaults applied. The operating system is still the vendor's default."})
        out["audits"].append({"which": name, "built_at_israel": audit.get("built_at_israel") or audit.get("built_at"), "domain": domain,
                              "language": lang, "hosts": hosts, "phrases": rows})
    return out


def status(client_id: int) -> dict:
    """The dashboard's organic box: is there an audit, its one-line summary, where to open it. Never raises."""
    try:
        view = client_view(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: stored audit unreadable ({type(e).__name__})")
        return {"available": False, "has_audit": False}
    if not view.get("has_audit"):
        return {"available": True, "has_audit": False, **({"held": True} if view.get("held") else {})}
    return {"available": True, "has_audit": True, "summary": view["summary"], "built_at": view["built_at"],
            "view_url": VIEW_PATH, "open_label": view["open_label"]}


def prompt_block(client_id: int) -> dict:
    """What the website specialist knows of the audit when he answers: the
    client's own view (no internal figure) plus the list to approach."""
    try:
        view = client_view(client_id)
    except Exception:
        return {}
    if not view.get("has_audit"):
        return {}
    return {"summary": view["summary"], "measured_at": view["by"], "view_url": VIEW_PATH,
            "sections": [{"title": s["title"], "lines": s["lines"][:8], "rows": [r["cells"] for r in s["rows"][:12]],
                          "blocks": s.get("blocks") or []} for s in view["sections"]],
            "sites_to_approach": outreach_list(client_id)[:10],
            "rule": "Say only what this report says. A figure it reports as missing is missing: never estimate it."}


# ─── The page ────────────────────────────────────────────────────────────────

def _e(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def page_html(view: dict) -> str:
    """The client's view as one printable page (served under seo_report.page_headers: no script)."""
    lang = view.get("language") if view.get("language") in LANGS else "he"
    direction = "rtl" if lang in ("he", "ar") else "ltr"
    parts = [f'<p class="lead">{_e(view.get("summary"))}</p>']
    for section in view.get("sections") or []:
        parts.append(f'<h2>{_e(section["title"])}</h2>')
        parts += [f"<p>{_e(line)}</p>" for line in section.get("lines") or []]
        for block in section.get("blocks") or []:
            parts.append(f'<h3>{_e(block["title"])}</h3><ul>' + "".join(f"<li>{_e(i)}</li>" for i in block["items"]) + "</ul>")
        if section.get("rows"):
            head = "".join(f"<th>{_e(c)}</th>" for c in section.get("columns") or [])
            body = "".join("<tr" + (' class="agreed"' if row.get("agreed") else "") + ">"
                           + "".join(f"<td>{_e(c)}</td>" for c in row["cells"]) + "</tr>" for row in section["rows"])
            parts.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")
        parts += [f'<p class="src">{_e(note)}</p>' for note in section.get("notes") or []]
    return (f'<!doctype html><html lang="{lang}" dir="{direction}"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_e(view.get("title"))}</title>'
            "<style>body{font-family:Assistant,Arial,sans-serif;max-width:920px;margin:32px auto;padding:0 20px;color:#1a1a1a;line-height:1.6}"
            "h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:34px 0 8px;border-bottom:2px solid #FF4C1F;padding-bottom:4px}"
            "h3{font-size:15px;margin:16px 0 4px}.by,.src{color:#666;font-size:13px}.lead{font-size:16px;background:#f6f4f1;padding:12px 14px;border-radius:8px}"
            "table{border-collapse:collapse;width:100%;margin:10px 0;font-size:14px}th,td{border:1px solid #ddd;padding:6px 9px;text-align:start;vertical-align:top}"
            "th{background:#f2f2f2}tr.agreed td:first-child{font-weight:700}@media print{body{margin:0}}</style></head><body>"
            f'<h1>{_e(view.get("title"))}</h1><p class="by">{_e(view.get("by"))}</p>' + "".join(parts) + "</body></html>")
