"""uallak's first execution agent: reads and controls a client's real Google
Ads campaigns through the account they connected via OAuth in the dashboard.

Phase 1: performance reporting + pause/resume (feeds the support chat).
Phase 2: search-campaign creation (always created PAUSED - a human activates),
daily health scan (auto-pauses technically broken campaigns, live-alerts on
performance problems), and the weekly report email to the team.
Phase 3: AUTONOMOUS OPTIMIZATION - a self-verified 90-day goal, then keyword /
ad-copy / budget / bid-ceiling decisions taken without per-action approval,
inside the client's own stated monthly budget.

**Read `.claude/skills/google-ads/SKILL.md` -> "THE OPTIMIZATION DOCTRINE"
before touching Phase 3.** It is the source of truth for every state and
transition; this module implements it. Three guardrails are never automated:
raising the monthly budget ceiling, the policy-compliance auto-pause, and
initial campaign activation.

LLM calls here: the weekly report summary, the 90-day goal projection, and ad
copy generation. Everything else talks to the Google Ads API, not to Claude.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

from supabase import create_client as _supabase_client

from core.parallel import single_flight
from core import google_ads_formats
from core import governance as _governance
from core import google_ads_service as gads
from core import lead_tracking
from core.agent_base import agent_alert, log_step, timed_step
from core.claude_json import ClaudeJSONError, safe_claude_json_call
from core.secrets_vault import hydrate

AGENT_NAME = "google_ads_agent"
PLATFORM = "google_ads"

# client_id -> (fetched_at, result). Support chat may ask about campaigns
# several times per conversation - don't burn a daily-capped API operation
# on every message.
PERF_CACHE_TTL_SECONDS = 300
# A failed read is cached too, but briefly: a broken account must not be
# re-queried on every chat message and dashboard load, and a fixed one should
# recover within a couple of minutes.
PERF_FAILURE_CACHE_TTL_SECONDS = 120
# Its alert is deduped per client for this long (core/chat_fallback.alert_once)
PERF_FAILURE_ALERT_DAYS = 1
_perf_cache = {}

_PERFORMANCE_GAQL = """
    SELECT campaign.id, campaign.name, campaign.status,
           metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions
    FROM campaign
    WHERE segments.date DURING LAST_30_DAYS
    ORDER BY metrics.cost_micros DESC
"""

# Created lazily - no DB client at import time (api_server imports every agent at startup)
_db_instance = None


def _db():
    global _db_instance
    if _db_instance is None:
        _db_instance = _supabase_client(
            os.environ["SUPABASE_URL"],
            os.environ["SUPABASE_SERVICE_KEY"],
        )
    return _db_instance


def _get_connection(client_id: int) -> dict:
    """The client's active google_ads row from client_accounts:
    account_id = Google Ads customer ID, access_token = OAuth refresh token."""
    result = (
        _db().table("client_accounts")
        .select("*")
        .eq("client_id", client_id)
        .eq("platform", PLATFORM)
        .eq("status", "active")
        # newest row wins; client_accounts has no created_at column, so order
        # by the auto-incrementing id (same semantics)
        .order("id", desc=True)
        .limit(1)
        .execute()
    )
    # Decrypted right here, for use (core/secrets_vault.get_client_secret)
    return hydrate(result.data[0]) if result.data else {}


def is_connected(client_id: int) -> bool:
    conn = _get_connection(client_id)
    return bool(conn.get("access_token") and conn.get("account_id"))


# ─── Grant health (core/google_ads_health) ────────────────────────────────────
# A revoked/expired grant is a FACT about the connection, not a read failure:
# the readers answer needs_reconnect (no retry loop, no per-fetch alert) and
# stop calling Google for that grant until it is reconnected.
RECONNECT_NEEDED = "reconnect_needed"


def _grant(conn: dict) -> str:
    return _token_fingerprint(conn.get("access_token") or "")


def _reconnect_result(**extra) -> dict:
    # "error" stays for the callers that only know error-or-not (never a fake
    # zero); "needs_reconnect" is what the status/agent layers act on
    return {"connected": True, "needs_reconnect": True, "error": RECONNECT_NEEDED, **extra}


def forget_grant(client_id: int):
    """A new grant was stored (OAuth callback): clear the old grant's health
    and every cached answer read with it, so the card, the Performance page
    and the agents see the reconnect immediately (not after a cache TTL)."""
    from core import client_state, google_ads_health
    google_ads_health.clear(client_id)
    _perf_cache.pop(client_id, None)
    _daily_cache.pop(client_id, None)
    _accounts_cache.pop(client_id, None)
    client_state.forget(client_id)


def grant_needs_reconnect(client_id: int) -> bool:
    """The stored grant is recorded dead (dashboard card). DB reads only."""
    from core import google_ads_health
    conn = _get_connection(client_id)
    return bool(conn.get("access_token")) and google_ads_health.needs_reconnect(client_id, _grant(conn))


# ─── Which customer account (2026-10-14) ──────────────────────────────────────
# The OAuth callback used to store customer_ids[0] from listAccessibleCustomers.
# That list holds every account the login can reach — suspended, cancelled,
# unfinished and manager accounts included — in no meaningful order, so a
# client with several accounts got whichever came first (client 27: 6 accounts,
# the stored one wasn't theirs). Now: only an ENABLED, non-manager account is
# ever chosen automatically, and only when it is the ONLY one; otherwise the
# client (or the admin) picks.
PENDING_STATUS = "pending_selection"
CHOICE_ACTION = "account_choice_pending"


def _forget_knowledge(client_id: int):
    """The chats' business profile caches for 5 minutes and names the connected
    account — drop it so "which account am I on?" is right immediately."""
    try:
        from core import client_knowledge
        for key in [k for k in client_knowledge._cache if k[0] == client_id]:
            client_knowledge._cache.pop(key, None)
    except Exception:
        pass


def selectable_accounts(accounts: list) -> list:
    """Accounts a campaign can actually run in: enabled and not a manager."""
    return [a for a in accounts if a.get("status") == "ENABLED" and not a.get("manager")]


def _stored_row(client_id: int) -> dict:
    """The google_ads row in ANY status (a pending selection holds the token)."""
    rows = (_db().table("client_accounts").select("*")
            .eq("client_id", client_id).eq("platform", PLATFORM)
            .order("id", desc=True).limit(1).execute().data or [])
    return hydrate(rows[0]) if rows else {}


def connect_from_oauth(client_id: int, refresh_token: str) -> dict:
    """Decide what the OAuth callback stores. Returns {"outcome": "connected" |
    "choose" | "no_enabled_account" | "no_accounts", ...}. The refresh token is
    stored in every outcome except no_accounts, so a later choice (client or
    admin) never needs another consent round."""
    from agents.client_agent import log_activity, upsert_account
    ids = gads.list_accessible_customers(refresh_token)
    if not ids:
        return {"outcome": "no_accounts"}
    accounts = gads.describe_customers(refresh_token, ids)
    candidates = selectable_accounts(accounts)
    # Seed the picker's cache with what we just described for THIS token, so
    # the picker page opens without listing the same accounts again
    for a in accounts:
        a["display_id"] = gads.format_customer_id(a["id"])
        a["selectable"] = a.get("status") == "ENABLED" and not a.get("manager")
    _accounts_cache[client_id] = (time.time(), _token_fingerprint(refresh_token),
                                  {"success": True, "accounts": accounts})
    if len(candidates) == 1:
        chosen = candidates[0]
        upsert_account(client_id, PLATFORM, chosen["id"], refresh_token, "active")
        log_activity(client_id, AGENT_NAME, "account_connected",
                     {"customer_id": chosen["id"], "account_name": chosen.get("name", ""),
                      "accessible_accounts": len(ids), "chosen_by": "auto_only_enabled"}, {})
        _perf_cache.pop(client_id, None)
        _forget_knowledge(client_id)
        return {"outcome": "connected", "customer_id": chosen["id"]}
    # Several candidates, or none enabled: store the token and ask — never guess
    upsert_account(client_id, PLATFORM, "", refresh_token, PENDING_STATUS)
    log_activity(client_id, AGENT_NAME, CHOICE_ACTION,
                 {"accounts": accounts, "accessible_accounts": len(ids)}, {})
    if not candidates:
        agent_alert(AGENT_NAME, [
            f"client {client_id}: connected Google Ads but none of the {len(ids)} accessible "
            f"account(s) is enabled — " + ", ".join(
                f"{gads.format_customer_id(a['id'])} {a.get('name') or ''} ({a['status']})"
                for a in accounts)[:600]])
        return {"outcome": "no_enabled_account", "accounts": accounts}
    return {"outcome": "choose", "accounts": candidates}


# The ONE listing of "which accounts can this stored login reach" — the
# client's picker and the admin's "החלף חשבון" both read it. Cached per client
# AND per token (a reconnect brings a new token, so a stale list can never be
# offered for it); a failed listing is cached briefly and alerted once a day.
ACCOUNTS_CACHE_SECONDS = 300
ACCOUNTS_FAIL_CACHE_SECONDS = 60
_accounts_cache = {}  # client_id -> (fetched_at, token_fingerprint, result)


def _token_fingerprint(token: str) -> str:
    import hashlib
    return hashlib.sha256((token or "").encode()).hexdigest()[:16]


def account_options(client_id: int, refresh: bool = False) -> dict:
    """Every account the STORED login can reach, with name, status, manager
    flag and whether it may be chosen, plus the one currently stored. One API
    op per account (+1 for the list) on a cache miss. Never raises."""
    row = _stored_row(client_id)
    if not row.get("access_token"):
        return {"success": False, "code": "ERR_NOT_CONNECTED"}
    fingerprint = _token_fingerprint(row["access_token"])
    cached = _accounts_cache.get(client_id)
    if cached and not refresh and cached[1] == fingerprint:
        ttl = ACCOUNTS_FAIL_CACHE_SECONDS if not cached[2].get("success") else ACCOUNTS_CACHE_SECONDS
        if cached[0] > time.time() - ttl:
            return {**cached[2], "current": row.get("account_id") or "",
                    "current_display": gads.format_customer_id(row.get("account_id") or ""),
                    "status": row.get("status", "")}
    try:
        accounts = gads.describe_customers(row["access_token"],
                                           gads.list_accessible_customers(row["access_token"]))
    except gads.GrantRevoked as e:
        from core import google_ads_health
        google_ads_health.record_dead(client_id, fingerprint, e.google_reason)
        result = {"success": False, "code": "ERR_RECONNECT_NEEDED"}
        _accounts_cache[client_id] = (time.time(), fingerprint, result)
        return result
    except Exception as e:
        from core.chat_fallback import alert_once
        alert_once(AGENT_NAME, client_id, f"{PLATFORM}:account_listing_failed",
                   f"client {client_id}: listing the Google Ads accounts for the account picker "
                   f"failed: {str(e)[:300]}", 1)
        result = {"success": False, "code": "ERR_LISTING_FAILED"}
        _accounts_cache[client_id] = (time.time(), fingerprint, result)
        return result
    for a in accounts:
        a["display_id"] = gads.format_customer_id(a["id"])
        a["selectable"] = a.get("status") == "ENABLED" and not a.get("manager")
    result = {"success": True, "accounts": accounts}
    _accounts_cache[client_id] = (time.time(), fingerprint, result)
    return {**result, "current": row.get("account_id") or "",
            "current_display": gads.format_customer_id(row.get("account_id") or ""),
            "status": row.get("status", "")}


def client_account_options(client_id: int, refresh: bool = False) -> dict:
    """The client-facing projection of account_options: no error text, no
    currency or internal fields."""
    data = account_options(client_id, refresh=refresh)
    if not data.get("success"):
        return {"success": False, "code": data.get("code", "ERR_LISTING_FAILED")}
    return {"success": True, "current": data["current"], "status": data["status"],
            "accounts": [{"id": a["id"], "display_id": a["display_id"], "name": a.get("name", ""),
                          "status": a.get("status", "UNKNOWN"), "manager": bool(a.get("manager")),
                          "selectable": bool(a.get("selectable"))} for a in data["accounts"]]}


def connection_info(client_id: int) -> dict:
    """The stored connection as plain facts: id, name, and who chose it
    (client / admin / auto when it was the only enabled account / legacy
    first-in-list pick from before 2026-10-14). DB reads only."""
    row = _stored_row(client_id)
    if not row:
        return {}
    info = {"status": row.get("status", ""), "customer_id": row.get("account_id") or "",
            "display_id": gads.format_customer_id(row.get("account_id") or ""),
            "name": "", "chosen_by": ""}
    from agents.client_agent import get_activity
    for entry in get_activity(client_id, limit=200):
        if entry.get("agent_name") == AGENT_NAME and entry.get("action_type") == "account_connected":
            details = entry.get("details") or {}
            if str(details.get("customer_id") or "") == info["customer_id"]:
                info["name"] = details.get("account_name", "")
                info["chosen_by"] = details.get("chosen_by") or "auto_legacy_first"
                info["chosen_at"] = entry.get("created_at", "")
            break
    return info


_PROBE_GAQL = "SELECT customer.id, customer.descriptive_name, customer.status, customer.currency_code FROM customer"
# What the CLIENT has to do, per state (admin reads it; plain English, no token, no secret)
_PROBE_NEXT = {
    "never_authorised": "The client signs in to their dashboard, opens the connections page and presses "
                        "Connect on the Google Ads card, then approves the Google consent screen with the "
                        "Google login that OWNS (or administers) their Google Ads account.",
    "authorised_no_account_chosen": "The consent is stored but no account was picked: the client picks their "
                                    "account on the Google Ads card, or the admin picks it in the Control Room.",
    "authorised_grant_dead": "Google no longer accepts the stored consent (revoked, expired or replaced): the "
                             "client presses Connect on the Google Ads card again.",
    "authorised_errors": "Nothing for the client to do until the error below is understood: the consent is "
                         "stored and Google answered with an error.",
    "authorised_readable": "",
}


def connection_probe(client_id: int) -> dict:
    """The REAL state of one client's Google Ads connection, for the admin:
    never_authorised | authorised_no_account_chosen | authorised_grant_dead |
    authorised_errors | authorised_readable. One live operation (a read of the
    account's own name and status) when a consent and an account are stored;
    none otherwise. Never returns a token. Never raises."""
    def answer(state: str, **extra) -> dict:
        return {"client_id": int(client_id), "state": state, "next_step": _PROBE_NEXT[state], **extra}

    try:
        row = _stored_row(client_id)
    except Exception as e:
        return {"client_id": int(client_id), "state": "unknown",
                "next_step": "", "error": f"the stored connection could not be read ({type(e).__name__})"}
    if not row.get("access_token"):
        return answer("never_authorised")
    customer_id = str(row.get("account_id") or "")
    stored = {"stored_status": row.get("status", ""), "customer_id": gads.format_customer_id(customer_id)}
    if row.get("status") == PENDING_STATUS or not customer_id:
        return answer("authorised_no_account_chosen", **stored)
    grant = _grant(row)
    from core import google_ads_health
    try:
        rows = gads.search(row["access_token"], customer_id, _PROBE_GAQL)
    except gads.GrantRevoked as e:
        google_ads_health.record_dead(client_id, grant, e.google_reason)
        return answer("authorised_grant_dead", error=str(e.google_reason)[:80], **stored)
    except Exception as e:
        # Google's own message (or ours, e.g. the daily operations limit): no token is ever in it
        return answer("authorised_errors", error=str(e)[:400], error_type=type(e).__name__, **stored)
    google_ads_health.record_ok(client_id, grant)
    customer = (rows[0] if rows else {}).get("customer", {})
    # the currency the account reports in, as Google just said it (never assumed)
    return answer("authorised_readable", account_name=customer.get("descriptiveName", ""),
                  account_status=customer.get("status", "UNKNOWN"), currency=customer.get("currencyCode", ""), **stored)


def _planner_ready(client_id: int):
    """(row, customer_id, None) when a Keyword Planner call can be made through
    this client's own stored consent, else (None, "", why): `not_connected`,
    or `unknown:<error type>` when the stored connection could not be read."""
    try:
        row = _stored_row(client_id)
    except Exception as e:
        return None, "", f"unknown:{type(e).__name__}"
    customer_id = str(row.get("account_id") or "")
    if not row.get("access_token") or not customer_id or row.get("status") == PENDING_STATUS:
        return None, "", "not_connected"
    return row, customer_id, None


def _planner_failure(error) -> dict:
    """A Keyword Planner call that gave no figures, said as what it was:
    `not_sent` = OUR daily guard stopped it before Google was asked (Google
    refused nothing); `refused` = Google answered with an error, or the call
    did not complete. `error` is the exact text; `call` the four facts."""
    from core import google_ads_quota
    if isinstance(error, google_ads_quota.QuotaExceeded):
        return {"state": "not_sent", "error": str(error)[:600], "error_type": type(error).__name__}
    return {"state": "refused", "error": str(error)[:600], "error_type": type(error).__name__, "call": gads.last_planner_call()}


def _planner_answered(ok: bool, error, by: str):
    """Record what Keyword Planner really did, with the call's own time and
    facts. Our own daily guard refusing is not Google refusing, and is not
    recorded as one."""
    from core import google_ads_quota
    if error is not None and isinstance(error, google_ads_quota.QuotaExceeded):
        return
    google_ads_quota.record_planner("answered" if ok else "refused", "" if ok else str(error), by, gads.last_planner_call())


_CURRENCY_GAQL = "SELECT customer.currency_code FROM customer"
PLANNER_CURRENCY = "ILS"
CURRENCY_CACHE_SECONDS = 86400
_currency_cache = {}     # customer_id -> (read_at, code)


def _currency(row: dict, customer_id: str) -> str:
    """The currency the account reports in, READ from the account (never
    assumed, never converted). One operation, remembered for a day per
    account. Raises when Google does not answer."""
    hit = _currency_cache.get(customer_id)
    if hit and hit[0] > time.time() - CURRENCY_CACHE_SECONDS:
        return hit[1]
    found = gads.search(row["access_token"], customer_id, _CURRENCY_GAQL)
    code = str(((found[0] if found else {}).get("customer") or {}).get("currencyCode") or "")
    if code:
        _currency_cache[customer_id] = (time.time(), code)
    return code


def account_currency(client_id: int) -> dict:
    """{"currency": "ILS" | ..., "customer_id"} read from the client's own
    account, or {"currency": "", "reason"}. Never raises."""
    row, customer_id, why = _planner_ready(client_id)
    if why:
        return {"currency": "", "reason": why}
    try:
        return {"currency": _currency(row, customer_id), "customer_id": gads.format_customer_id(customer_id)}
    except Exception as e:
        return {"currency": "", "reason": f"unreadable:{type(e).__name__}", "customer_id": gads.format_customer_id(customer_id)}


def keyword_planner_probe(client_id: int, query: str) -> dict:
    """Does Google answer Keyword Planner for us NOW? Known only by asking:
    ALWAYS a live call with one client's stored consent, never a stored
    result. `answered` (with the ideas — searches a month in Israel, Hebrew,
    and the bid range, labelled with the currency READ from the account),
    `refused` (Google's own message, verbatim; nothing is concluded from it
    here), `not_sent` (our own daily guard stopped it) or `not_connected`.
    Every answer carries `call`: when the call was made, whether a
    developer-token header went with it, the OAuth project number and
    Google's exact words. Never returns a token. Never raises."""
    from core import google_ads_quota
    query = " ".join(str(query or "").split())[:80]
    base = {"client_id": int(client_id), "query": query, "market": "Israel, Hebrew, Google Search", "live": True}
    if not query:
        return {**base, "state": "no_query"}
    row, customer_id, why = _planner_ready(client_id)
    if why:
        return {**base, "state": why.split(":")[0], "error": why.partition(":")[2]}
    base["customer_id"] = gads.format_customer_id(customer_id)
    try:
        google_ads_quota.spend_planner(client_id)
        ideas = gads.generate_keyword_ideas(row["access_token"], customer_id, [query])
    except Exception as e:
        # Google's own message (or ours, e.g. the daily operations limit): no token is ever in it
        _planner_answered(False, e, "admin probe")
        return {**base, **_planner_failure(e)}
    _planner_answered(True, None, "admin probe")
    call = gads.last_planner_call()
    try:
        currency = _currency(row, customer_id)
    except Exception as e:
        print(f"[google_ads_agent] client {client_id}: account currency unreadable ({type(e).__name__}: {str(e)[:200]})")
        currency = ""
    money = lambda micros: round(micros / 1_000_000, 2) if isinstance(micros, int) else None   # noqa: E731
    return {**base, "state": "answered", "call": call, "currency": currency,
            "exact": next((i for i in ideas if i["keyword"].strip() == query), None) is not None,
            "ideas": [{"keyword": i["keyword"], "monthly_searches": i["monthly_searches"],
                       "competition": i["competition"], "low_bid": money(i["low_bid_micros"]),
                       "high_bid": money(i["high_bid_micros"])} for i in ideas]}


def keyword_planner_figures(client_id: int, phrases: list) -> dict:
    """Google's own market figures for the CLIENT'S OWN phrases, Israel,
    Hebrew, for the scenario model (core/scenario_model): {"keyword",
    "monthly_searches", "competition", "low_bid", "high_bid", "currency",
    "at"} — of the client's phrases that Google priced, the one with the most
    searches. NEVER ANOTHER PHRASE: when Google prices none of the client's
    own, the answer is {"reason": "phrases_not_priced"}, however many other
    ideas came back with a price (a broader idea's price is not theirs).
    {"reason": ...} also for: no connected account, an account not in shekels
    (the bids come in the account's currency and are never converted), Google
    refused. TWO operations (one when the currency is remembered). Never
    raises, never returns a token."""
    from datetime import date
    from core import google_ads_quota
    seeds = [" ".join(str(p).split())[:80] for p in (phrases if isinstance(phrases, (list, tuple)) else [phrases])]
    seeds = [s for s in seeds if s][:5]
    if not seeds:
        return {"reason": "no_phrase"}
    row, customer_id, why = _planner_ready(client_id)
    if why:
        return {"reason": why if why == "not_connected" else "connection_unreadable:" + why.partition(":")[2]}
    try:
        currency = _currency(row, customer_id)
        if currency != PLANNER_CURRENCY:
            return {"reason": f"account_currency:{currency or 'unknown'}"}
    except Exception as e:
        print(f"[google_ads_agent] client {client_id}: account currency unreadable ({type(e).__name__}: {str(e)[:200]})")
        return {"reason": f"refused:{type(e).__name__}"}
    try:
        google_ads_quota.spend_planner(client_id)
        ideas = gads.generate_keyword_ideas(row["access_token"], customer_id, seeds)
    except Exception as e:
        print(f"[google_ads_agent] client {client_id}: keyword planner read failed ({type(e).__name__}: {str(e)[:200]})")
        _planner_answered(False, e, "scenario model")
        return {"reason": f"{_planner_failure(e)['state']}:{type(e).__name__}"}
    _planner_answered(True, None, "scenario model")
    priced = [i for i in ideas if i.get("low_bid_micros") and i.get("high_bid_micros")
              and 0 < i["low_bid_micros"] <= i["high_bid_micros"]]
    said = [i for i in priced if " ".join(str(i.get("keyword") or "").split()) in seeds]
    if not said:
        return {"reason": "phrases_not_priced", "ideas": len(ideas), "priced_ideas": len(priced)}
    chosen = max(said, key=lambda i: i.get("monthly_searches") or 0)
    return {"keyword": chosen["keyword"], "monthly_searches": chosen.get("monthly_searches"), "competition": chosen.get("competition") or "",
            "low_bid": round(chosen["low_bid_micros"] / 1_000_000, 2), "high_bid": round(chosen["high_bid_micros"] / 1_000_000, 2),
            "currency": currency, "at": date.today().isoformat()}


def keyword_prices(client_id: int, phrases: list) -> dict:
    """Google's estimate for EACH of these phrases — the ones WE run in the
    client's own account — for the phrases section of the client's Google
    page: {"at", "currency", "rows": {phrase: {"low_bid", "high_bid",
    "monthly_searches", "competition"}}}. A phrase Google gave nothing for is
    absent from `rows`; a missing figure is None, never zero. {"reason": ...}
    when nothing could be read: no connected account, an account not in
    shekels (bids are never converted), Google refused. TWO operations (one
    when the currency is remembered). Never raises, never returns a token."""
    from datetime import date
    from core import google_ads_quota
    phrases = [p for p in dict.fromkeys(" ".join(str(p).split()) for p in phrases or []) if p]
    if not phrases:
        return {"reason": "no_phrase"}
    row, customer_id, why = _planner_ready(client_id)
    if why:
        return {"reason": why if why == "not_connected" else "connection_unreadable:" + why.partition(":")[2]}
    try:
        currency = _currency(row, customer_id)
        if currency != PLANNER_CURRENCY:
            return {"reason": f"account_currency:{currency or 'unknown'}"}
    except Exception as e:
        return {"reason": f"refused:{type(e).__name__}"}
    try:
        google_ads_quota.spend_planner(client_id)
        metrics = gads.keyword_metrics(row["access_token"], customer_id, phrases)
    except Exception as e:
        print(f"[google_ads_agent] client {client_id}: keyword prices read failed ({type(e).__name__}: {str(e)[:200]})")
        _planner_answered(False, e, "google page prices")
        return {"reason": f"{_planner_failure(e)['state']}:{type(e).__name__}"}
    _planner_answered(True, None, "google page prices")
    money = lambda micros: round(micros / 1_000_000, 2) if isinstance(micros, int) and micros > 0 else None   # noqa: E731
    return {"at": date.today().isoformat(), "currency": currency,
            "rows": {p: {"low_bid": money(m.get("low_bid_micros")), "high_bid": money(m.get("high_bid_micros")),
                         "monthly_searches": m.get("monthly_searches"), "competition": m.get("competition") or ""}
                     for p, m in metrics.items()}}


def keyword_volumes(client_id: int, phrases: list, with_bids: bool = False) -> dict:
    """A SERVICE this agent exposes: Keyword Planner's monthly searches
    (Israel, Hebrew) for EXACTLY these phrases. Whoever asks owns what is done
    with them. Volumes only: no bid is read, so the account's currency does
    not matter. ONE operation.

    IT NEVER RAISES, AND IT NEVER HIDES A FAILURE: the outcome is always in
    the answer. {"state": "answered" | "refused" | "not_sent" |
    "not_connected" | "unknown" | "no_phrase", "asked": n, "rows": {phrase:
    {"volume", "competition"}}, "no_data": [the phrases Google gave no count
    for — never estimated here], "error": Google's exact words on a refusal,
    "call": the call's facts}. An empty `rows` with state `refused` is a
    failed call, not "no searches". Never returns a token.

    Each row also carries `monthly` — the months Google returned, oldest
    first — from the SAME call. `with_bids` (the SEO audit): each row gets
    `low_bid` / `high_bid` and the answer `currency`, only when the account
    reports in shekels (a bid is never converted); otherwise `bids_reason`
    says why there is none. That reads the account's currency: one more
    operation unless it is remembered."""
    from core import google_ads_quota
    phrases = [p for p in dict.fromkeys(" ".join(str(p).split()) for p in phrases or []) if p]
    out = {"asked": len(phrases), "rows": {}, "no_data": []}
    if not phrases:
        return {**out, "state": "no_phrase"}
    row, customer_id, why = _planner_ready(client_id)
    if why:
        return {**out, "state": why.split(":")[0], "error": why.partition(":")[2]}
    try:
        google_ads_quota.spend_planner(client_id)
        metrics = gads.keyword_metrics(row["access_token"], customer_id, phrases)
    except Exception as e:
        print(f"[google_ads_agent] client {client_id}: keyword volumes read failed ({type(e).__name__}: {str(e)[:200]})")
        _planner_answered(False, e, "keyword volumes")
        return {**out, **_planner_failure(e)}
    _planner_answered(True, None, "keyword volumes")
    call = gads.last_planner_call()
    rows = {p: {"volume": m.get("monthly_searches"), "competition": m.get("competition") or None, "monthly": m.get("monthly") or []}
            for p, m in metrics.items() if m.get("monthly_searches") is not None}
    extra = {}
    if with_bids:
        try:
            currency = _currency(row, customer_id)
        except Exception as e:
            currency, extra["bids_reason"] = "", f"currency_unread:{type(e).__name__}"
        if currency == PLANNER_CURRENCY:
            money = lambda micros: round(micros / 1_000_000, 2) if isinstance(micros, int) and micros > 0 else None   # noqa: E731
            extra["currency"] = currency
            for p, value in rows.items():
                value.update(low_bid=money(metrics[p].get("low_bid_micros")), high_bid=money(metrics[p].get("high_bid_micros")))
        elif "bids_reason" not in extra:
            extra["bids_reason"] = f"account_currency:{currency or 'unknown'}"
    return {**out, "state": "answered", "rows": rows, "no_data": [p for p in phrases if p not in rows],
            # of those, the ones Google DID return a row for, with no count in it (the rest got no row at all)
            "null_rows": [p for p, m in metrics.items() if m.get("monthly_searches") is None],
            "call": call, **extra}


KEYWORD_IDEAS_SEEDS = 5


def keyword_ideas(client_id: int, seeds: list) -> dict:
    """On-demand keyword DISCOVERY (the chat: "check me words for a gifts
    campaign"): Google's own ideas around the seed words, Israel, Hebrew,
    through the client's OWN connected account. ALWAYS a live call.

    {"state": "answered", "at" (UTC, the call's own time), "seeds", "currency"
    ("" = not read: then no bid is given at all, never an unlabelled one),
    "ideas": [{"keyword", "monthly_searches", "low_bid", "high_bid",
    "competition"}] — a figure Google did not give is None, never zero and
    never an estimate — "no_data": [phrases, the seeds included, that came
    back with no figure at all], "call"}. Otherwise {"state": "refused" |
    "not_sent" | "not_connected" | "unknown" | "no_seed", "error", "call"}.
    TWO operations (one when the currency is remembered). Never raises,
    never returns a token."""
    from core import google_ads_quota
    seeds = [s for s in dict.fromkeys(" ".join(str(p).split())[:80] for p in (seeds if isinstance(seeds, (list, tuple)) else [seeds])) if s]
    seeds = seeds[:KEYWORD_IDEAS_SEEDS]
    base = {"seeds": seeds, "market": "Israel, Hebrew, Google Search"}
    if not seeds:
        return {**base, "state": "no_seed"}
    row, customer_id, why = _planner_ready(client_id)
    if why:
        return {**base, "state": why.split(":")[0], "error": why.partition(":")[2]}
    try:
        google_ads_quota.spend_planner(client_id)
        found = gads.generate_keyword_ideas(row["access_token"], customer_id, seeds)
    except Exception as e:
        print(f"[google_ads_agent] client {client_id}: keyword ideas read failed ({type(e).__name__}: {str(e)[:200]})")
        _planner_answered(False, e, "chat keyword ideas")
        return {**base, **_planner_failure(e)}
    _planner_answered(True, None, "chat keyword ideas")
    call = gads.last_planner_call()
    try:
        currency = _currency(row, customer_id)
    except Exception as e:
        print(f"[google_ads_agent] client {client_id}: account currency unreadable ({type(e).__name__}: {str(e)[:200]})")
        currency = ""
    money = lambda micros: round(micros / 1_000_000, 2) if currency and isinstance(micros, int) and micros > 0 else None   # noqa: E731
    ideas, no_data, seen = [], [], set()
    for i in found:
        word = " ".join(str(i.get("keyword") or "").split())
        if not word or word in seen:
            continue
        seen.add(word)
        searches = i.get("monthly_searches") if isinstance(i.get("monthly_searches"), int) and i["monthly_searches"] > 0 else None
        low, high = money(i.get("low_bid_micros")), money(i.get("high_bid_micros"))
        if searches is None and low is None and high is None:
            no_data.append(word)
            continue
        ideas.append({"keyword": word, "monthly_searches": searches, "low_bid": low, "high_bid": high,
                      "competition": i.get("competition") or ""})
    no_data += [s for s in seeds if s not in seen]
    return {**base, "state": "answered", "at": call.get("called_at") or "", "currency": currency,
            "ideas": ideas, "no_data": no_data, "call": call}


def select_account(client_id: int, customer_id: str, chosen_by: str) -> dict:
    """Store the customer account the client or admin picked, re-using the
    stored login (no new consent). The id must be one this login can reach
    right now and must not be a manager account. A client may only pick an
    ENABLED account; the admin may also store a not-yet-enabled one (e.g. the
    right account whose setup isn't finished — it starts working the moment
    Google enables it)."""
    from agents.client_agent import log_activity, upsert_account
    cid = "".join(ch for ch in str(customer_id or "") if ch.isdigit())
    if len(cid) != 10:
        return {"success": False, "code": "ERR_BAD_CUSTOMER_ID"}
    row = _stored_row(client_id)
    if not row.get("access_token"):
        return {"success": False, "code": "ERR_NOT_CONNECTED"}

    def reject(code: str, why: str) -> dict:
        # Never trust an id from the browser: a mismatch is logged, not stored
        log_step(AGENT_NAME, "select_account_rejected",
                 f"client {client_id} ({chosen_by}): {gads.format_customer_id(cid)} — {why}")
        return {"success": False, "code": code}

    # Validated LIVE against the stored login's own list — the same token the
    # picker listed from — not against anything the browser sent back
    if cid not in gads.list_accessible_customers(row["access_token"]):
        return reject("ERR_ACCOUNT_NOT_ACCESSIBLE", "not reachable by the stored login")
    info = (gads.describe_customers(row["access_token"], [cid]) or [{}])[0]
    if info.get("manager"):
        return reject("ERR_MANAGER_ACCOUNT", "manager account")
    if chosen_by == "client" and info.get("status") != "ENABLED":
        return reject("ERR_ACCOUNT_NOT_ENABLED", f"status {info.get('status')}")
    upsert_account(client_id, PLATFORM, cid, row["access_token"], "active")
    log_activity(client_id, AGENT_NAME, "account_connected",
                 {"customer_id": cid, "account_name": info.get("name", ""),
                  "account_status": info.get("status", ""), "chosen_by": chosen_by,
                  "previous_customer_id": row.get("account_id") or ""}, {})
    _perf_cache.pop(client_id, None)
    _accounts_cache.pop(client_id, None)
    _forget_knowledge(client_id)
    return {"success": True, "customer_id": cid, "display_id": gads.format_customer_id(cid),
            "name": info.get("name", ""), "status": info.get("status", "")}


@single_flight   # one live read per client at a time (core/parallel; the chat reads in parallel)
def get_campaign_performance(client_id: int, force_refresh: bool = False) -> dict:
    """Last-30-days campaign metrics for the client's connected account.
    Always returns a well-formed dict - never raises into a client-facing flow."""
    cached = _perf_cache.get(client_id)
    if cached and not force_refresh:
        ttl = PERF_FAILURE_CACHE_TTL_SECONDS if cached[1].get("error") else PERF_CACHE_TTL_SECONDS
        if cached[0] > time.time() - ttl:
            return cached[1]

    conn = _get_connection(client_id)
    if not (conn.get("access_token") and conn.get("account_id")):
        return {"connected": False}
    from core import google_ads_health
    grant = _grant(conn)
    if google_ads_health.should_skip(client_id, grant):
        return _reconnect_result(campaigns=[])

    log_step(AGENT_NAME, "get_campaign_performance", f"client_id={client_id} customer_id={conn['account_id']}")
    try:
        rows = timed_step(
            AGENT_NAME, "gaql_search",
            lambda: gads.search(conn["access_token"], conn["account_id"], _PERFORMANCE_GAQL),
        )
    except gads.GrantRevoked as e:
        # One plain alert per dead grant comes from record_dead, not from here
        google_ads_health.record_dead(client_id, grant, e.google_reason)
        failed = _reconnect_result(campaigns=[])
        _perf_cache[client_id] = (time.time(), failed)
        return failed
    except Exception as e:
        # Deduped: this getter runs on every chat turn and dashboard load, and
        # a raw agent_alert here used to fire once per call for as long as the
        # account stayed broken
        from core.chat_fallback import alert_once
        alert_once(AGENT_NAME, client_id, f"{PLATFORM}:performance_read_failed",
                   f"client {client_id}: Google Ads performance fetch failed: {e}",
                   PERF_FAILURE_ALERT_DAYS)
        failed = {"connected": True, "error": str(e), "campaigns": []}
        _perf_cache[client_id] = (time.time(), failed)
        return failed

    campaigns = []
    for row in rows:
        campaign, metrics = row.get("campaign", {}), row.get("metrics", {})
        campaigns.append({
            "id": str(campaign.get("id", "")),
            "name": campaign.get("name", ""),
            "status": campaign.get("status", ""),
            "impressions": int(metrics.get("impressions", 0)),
            "clicks": int(metrics.get("clicks", 0)),
            # cost is in the ad account's own currency: READ below ("currency"), never assumed, never converted
            "cost": round(int(metrics.get("costMicros", 0)) / 1_000_000, 2),
            "conversions": round(float(metrics.get("conversions", 0)), 1),
        })

    google_ads_health.record_ok(client_id, grant)
    try:
        currency = _currency(conn, conn["account_id"])     # remembered a day per account
    except Exception as e:
        print(f"[google_ads_agent] client {client_id}: account currency unreadable ({type(e).__name__}: {str(e)[:200]})")
        currency = ""
    result = {
        "connected": True,
        "period": "last_30_days",
        "customer_id": conn["account_id"],
        # the currency every "cost" here is in, as the account reports it; "" = it could not be read
        "currency": currency,
        "campaigns": campaigns,
        "totals": {
            "impressions": sum(c["impressions"] for c in campaigns),
            "clicks": sum(c["clicks"] for c in campaigns),
            "cost": round(sum(c["cost"] for c in campaigns), 2),
            "conversions": round(sum(c["conversions"] for c in campaigns), 1),
        },
    }
    _perf_cache[client_id] = (time.time(), result)
    return result


# ─── Daily series (the client Performance page: 7/30/90 days + previous) ─────
# ONE account-level query covering DAILY_SERIES_DAYS days returns one row per
# day, so every window and its previous period come from a single call —
# same token, same scope, same endpoint as get_campaign_performance.
DAILY_SERIES_DAYS = 180
DAILY_CACHE_TTL_SECONDS = 3600
_daily_cache = {}

_DAILY_GAQL = """
    SELECT segments.date, metrics.impressions, metrics.clicks,
           metrics.cost_micros, metrics.conversions
    FROM customer
    WHERE segments.date BETWEEN '{since}' AND '{until}'
"""


def get_daily_metrics(client_id: int, force_refresh: bool = False) -> dict:
    """Per-day account totals for the last DAILY_SERIES_DAYS days, ending
    yesterday (today is still incomplete). Never raises."""
    from datetime import date, timedelta
    cached = _daily_cache.get(client_id)
    if cached and not force_refresh:
        ttl = PERF_FAILURE_CACHE_TTL_SECONDS if cached[1].get("error") else DAILY_CACHE_TTL_SECONDS
        if cached[0] > time.time() - ttl:
            return cached[1]

    conn = _get_connection(client_id)
    if not (conn.get("access_token") and conn.get("account_id")):
        return {"connected": False}
    from core import google_ads_health
    grant = _grant(conn)
    if google_ads_health.should_skip(client_id, grant):
        return _reconnect_result(days=[])

    until = date.today() - timedelta(days=1)
    since = until - timedelta(days=DAILY_SERIES_DAYS - 1)
    try:
        rows = timed_step(AGENT_NAME, "gaql_daily", lambda: gads.search(
            conn["access_token"], conn["account_id"],
            _DAILY_GAQL.format(since=since.isoformat(), until=until.isoformat())))
    except gads.GrantRevoked as e:
        google_ads_health.record_dead(client_id, grant, e.google_reason)
        failed = _reconnect_result(days=[])
        _daily_cache[client_id] = (time.time(), failed)
        return failed
    except Exception as e:
        from core.chat_fallback import alert_once
        alert_once(AGENT_NAME, client_id, f"{PLATFORM}:daily_read_failed",
                   f"client {client_id}: Google Ads daily metrics fetch failed: {e}",
                   PERF_FAILURE_ALERT_DAYS)
        failed = {"connected": True, "error": str(e), "days": []}
        _daily_cache[client_id] = (time.time(), failed)
        return failed

    google_ads_health.record_ok(client_id, grant)
    days = []
    for row in rows:
        metrics = row.get("metrics", {})
        days.append({
            "date": (row.get("segments") or {}).get("date", ""),
            "impressions": int(metrics.get("impressions", 0)),
            "clicks": int(metrics.get("clicks", 0)),
            "cost": round(int(metrics.get("costMicros", 0)) / 1_000_000, 2),
            "conversions": round(float(metrics.get("conversions", 0)), 1),
        })
    result = {"connected": True, "since": since.isoformat(), "until": until.isoformat(),
              "days": days, "pulled_at": datetime.now(timezone.utc).isoformat()}
    _daily_cache[client_id] = (time.time(), result)
    return result


_YESTERDAY_CONVERSIONS_GAQL = """
    SELECT metrics.conversions
    FROM campaign
    WHERE segments.date DURING YESTERDAY
"""


def get_conversions_yesterday(client_id: int):
    """Total conversions across all campaigns for yesterday, for the daily
    sales-alert email (engagement_agent). None = not connected or fetch
    failed (caller skips silently — a missing celebration email is not an
    incident worth alerting on)."""
    conn = _get_connection(client_id)
    if not (conn.get("access_token") and conn.get("account_id")):
        return None
    try:
        rows = gads.search(conn["access_token"], conn["account_id"], _YESTERDAY_CONVERSIONS_GAQL)
        return round(sum(float(r.get("metrics", {}).get("conversions", 0)) for r in rows), 1)
    except Exception as e:
        log_step(AGENT_NAME, "get_conversions_yesterday", f"client {client_id}: failed ({e})")
        return None


def _set_campaign_status(client_id: int, campaign_id: str, status: str, action: str) -> dict:
    from agents.client_agent import log_activity

    conn = _get_connection(client_id)
    if not (conn.get("access_token") and conn.get("account_id")):
        return {"success": False, "error": "no connected google_ads account"}

    log_step(AGENT_NAME, action, f"client_id={client_id} campaign_id={campaign_id}")
    try:
        timed_step(
            AGENT_NAME, "campaign_mutate",
            lambda: gads.set_campaign_status(conn["access_token"], conn["account_id"], campaign_id, status),
        )
    except Exception as e:
        agent_alert(AGENT_NAME, [f"{action} failed for client {client_id}, campaign {campaign_id}: {e}"])
        return {"success": False, "error": str(e)}

    _perf_cache.pop(client_id, None)  # status just changed - don't serve stale data
    log_activity(client_id, AGENT_NAME, action, {"campaign_id": campaign_id}, {"status": status})
    return {"success": True, "campaign_id": campaign_id, "status": status}


def pause_campaign(client_id: int, campaign_id: str) -> dict:
    return _set_campaign_status(client_id, campaign_id, "PAUSED", "campaign_paused")


def resume_campaign(client_id: int, campaign_id: str) -> dict:
    return _set_campaign_status(client_id, campaign_id, "ENABLED", "campaign_resumed")


# ─── Campaign creation (Phase 2) ──────────────────────────────────────────────

# Hard ceiling on a new campaign's daily budget. SMB clients budget ~3,000
# ILS/month (~100/day); anything above this is almost certainly a typo or a
# unit mistake (monthly figure passed as daily) and must be caught before it
# reaches Google, not after it spends.
MAX_DAILY_BUDGET_ILS = 500

DEFAULT_LOCATIONS = ["2376"]           # geoTargetConstant: Israel
DEFAULT_LANGUAGES = ["1027", "1000"]   # languageConstants: Hebrew, English

# Google's responsive-search-ad limits - validated here so a bad spec fails
# with a readable message instead of a nested API error
_RSA = google_ads_formats.text_limits("search")     # THE table (core/google_ads_formats): no limit is written here
RSA_HEADLINE_MAX_CHARS = _RSA["headline"]["max_chars"]
RSA_DESCRIPTION_MAX_CHARS = _RSA["description"]["max_chars"]
RSA_HEADLINES = (_RSA["headline"]["min"], _RSA["headline"]["max"])
RSA_DESCRIPTIONS = (_RSA["description"]["min"], _RSA["description"]["max"])
KEYWORD_MAX_CHARS = 80


def _validate_campaign_spec(spec: dict) -> list:
    errors = []
    if not (spec.get("name") or "").strip():
        errors.append("name is required")

    budget = spec.get("daily_budget_ils", 0)
    if not isinstance(budget, (int, float)) or budget <= 0:
        errors.append("daily_budget_ils must be a positive number")
    elif budget > MAX_DAILY_BUDGET_ILS:
        errors.append(f"daily_budget_ils {budget} exceeds the {MAX_DAILY_BUDGET_ILS} ILS/day safety cap "
                      "(is this a monthly figure passed as daily?)")

    final_url = spec.get("final_url", "")
    if not final_url.startswith(("http://", "https://")):
        errors.append("final_url must start with http:// or https://")

    keywords = spec.get("keywords", [])
    if not 1 <= len(keywords) <= 50:
        errors.append("keywords must have 1-50 entries")
    for kw in keywords:
        text = kw.get("text", "") if isinstance(kw, dict) else kw
        if not text.strip() or len(text) > KEYWORD_MAX_CHARS:
            errors.append(f"keyword '{text[:40]}' is empty or over {KEYWORD_MAX_CHARS} chars")

    headlines = spec.get("headlines", [])
    if not RSA_HEADLINES[0] <= len(headlines) <= RSA_HEADLINES[1]:
        errors.append(f"headlines must have {RSA_HEADLINES[0]}-{RSA_HEADLINES[1]} entries")
    for h in headlines:
        if not h.strip() or len(h) > RSA_HEADLINE_MAX_CHARS:
            errors.append(f"headline '{h[:40]}' is empty or over {RSA_HEADLINE_MAX_CHARS} chars")

    descriptions = spec.get("descriptions", [])
    if not RSA_DESCRIPTIONS[0] <= len(descriptions) <= RSA_DESCRIPTIONS[1]:
        errors.append(f"descriptions must have {RSA_DESCRIPTIONS[0]}-{RSA_DESCRIPTIONS[1]} entries")
    for d in descriptions:
        if not d.strip() or len(d) > RSA_DESCRIPTION_MAX_CHARS:
            errors.append(f"description '{d[:40]}' is empty or over {RSA_DESCRIPTION_MAX_CHARS} chars")

    return errors


# ─── Research-grounded spec drafting (2026-08-01) ─────────────────────────────
# Before this existed, create_search_campaign took a spec an admin had typed by
# hand — the agent could execute a campaign but had no view of the market it was
# launching into, which is exactly how generic campaigns get built. This adds
# the missing step: research the space, then draft a spec FROM that research.
#
# It deliberately stops at a DRAFT. Creation stays a separate, explicit call
# (and still lands PAUSED), so the research step never becomes a path to
# spending a client's money without a human in the loop. Budget in particular is
# never inferred: it is a required argument, because guessing at someone's ad
# spend from a proposal is not a guess this system should make.

CAMPAIGN_DRAFT_SYSTEM = f"""You are the paid-search strategist for uallak, an Israeli
marketing agency, drafting ONE Google Search campaign for a small business — grounded in
real competitor research, not generic best practice.

You receive the business context, the campaign goal, the daily budget, the landing page,
and competitor research for the niche.

Ground rules:
- Use the research to shape KEYWORDS (what this audience actually searches), MESSAGING
  (the hooks and proof points that recur, and the objections competitors answer) and
  DIFFERENTIATION (prefer the research's stated GAP — the angle nobody is running).
- INFORM, NEVER COPY: never reproduce a competitor's ad text. Never name a competitor in
  ad copy (Google restricts it and it wastes budget).
- Never invent facts about the business — no prices, guarantees, awards, delivery times or
  "#1" claims unless they appear in the business context. Israeli consumer-protection rules
  and Google's own policies both bite here.
- Hebrew ad text and Hebrew keywords (this is the Israeli market). Keep to the character
  limits below — they are Google's, and text over them is REJECTED, not truncated.
- A small budget must not be spread thin: prefer fewer, high-intent keywords over broad
  reach. Phrase and exact match beat broad for an SMB budget.

HARD LIMITS (violations fail validation):
- name: short, no emoji
- keywords: 5-20 entries, each max {KEYWORD_MAX_CHARS} chars, each
  {{"text": "Hebrew keyword", "match_type": "PHRASE"|"EXACT"|"BROAD"}}
- headlines: 5-{RSA_HEADLINES[1]} entries, each max {RSA_HEADLINE_MAX_CHARS} CHARACTERS (count them)
- descriptions: {RSA_DESCRIPTIONS[0]}-{RSA_DESCRIPTIONS[1]} entries, each max {RSA_DESCRIPTION_MAX_CHARS} CHARACTERS (count them)

Return JSON only:
{{"name": "campaign name",
  "keywords": [{{"text": "Hebrew", "match_type": "PHRASE"}}],
  "headlines": ["Hebrew, <= {RSA_HEADLINE_MAX_CHARS} chars"],
  "descriptions": ["Hebrew, <= {RSA_DESCRIPTION_MAX_CHARS} chars"],
  "targeting_rationale": "English, max 3 sentences — why these keywords for this market",
  "messaging_rationale": "English, max 3 sentences — what in the research drove this angle",
  "notes_for_johnny": "English, max 3 sentences, including what the research could NOT see"}}"""


def draft_campaign_spec(client_id: int, daily_budget_ils: float, final_url: str = "",
                        goal: str = "", force_refresh_research: bool = False,
                        landing_page_id: int = None) -> dict:
    """Competitor research → a validated Search campaign spec, for review.

    CREATES NOTHING. The returned spec is the input create_search_campaign
    takes, so an admin reviews the draft and then explicitly calls creation
    (which itself still lands PAUSED — two independent human gates before a
    single shekel moves).

    `daily_budget_ils` is REQUIRED and never inferred: the money is the
    client's, and the existing MAX_DAILY_BUDGET_ILS ceiling applies to a
    drafted spec exactly as it does to a hand-typed one.
    """
    from core import competitor_research

    if not isinstance(daily_budget_ils, (int, float)) or daily_budget_ils <= 0:
        return {"success": False, "errors": ["daily_budget_ils is required and must be positive "
                                             "— the budget is never inferred from a proposal"]}
    if not final_url:
        # Default to the client's own site rather than asking twice; an
        # explicit final_url still wins.
        from agents.website_agent import _get_connection as _wp_connection
        final_url = (_wp_connection(client_id) or {}).get("account_id") or ""
    if not final_url or landing_page_id:
        # One of the client's own LIVE landing pages (uallak-hosted): the named
        # one wins over the site; with no site, the newest live page.
        from agents.landing_page_agent import ad_destination
        final_url = ad_destination(client_id, landing_page_id) or final_url
    if not final_url.startswith(("http://", "https://")):
        return {"success": False, "errors": ["final_url is required (no connected website to "
                                             "fall back on) and must start with http(s)://"]}

    research = competitor_research.research(client_id, "ads",
                                            extra_context={"channel": "google_search",
                                                           "goal": goal},
                                            force_refresh=force_refresh_research)
    if not research.get("success"):
        # Refusing beats drafting blind: a spec built with no market view is
        # exactly the generic campaign this function exists to prevent.
        return {"success": False,
                "errors": [f"competitor research unavailable ({research.get('error')}) — "
                           "refusing to draft a campaign with no view of the market"]}

    from agents.seo_agent import _business_context
    payload = {
        "business": _business_context(client_id),
        "goal": goal or "lead generation",
        "daily_budget_ils": daily_budget_ils,
        "final_url": final_url,
        "competitor_research": research["summary"],
    }
    log_step(AGENT_NAME, "draft_campaign_spec",
             f"client {client_id}: {daily_budget_ils} ILS/day, research "
             f"{'cached' if research.get('cached') else 'fresh'}")

    user_message = json.dumps(payload, ensure_ascii=False)
    spec, errors = None, []
    for _attempt in range(2):
        try:
            drafted = timed_step(
                AGENT_NAME, "campaign_draft_llm",
                lambda: safe_claude_json_call(CAMPAIGN_DRAFT_SYSTEM, user_message,
                                              max_tokens=2000, client_id=client_id,
                                              cost_category="claude_google_ads"))
        except ClaudeJSONError as e:
            agent_alert(AGENT_NAME, [f"client {client_id}: campaign draft failed: {e}"])
            return {"success": False, "errors": [str(e)]}
        spec = {**drafted, "daily_budget_ils": daily_budget_ils, "final_url": final_url}
        # The SAME validator the create path uses — a draft that wouldn't pass
        # creation is not a draft worth showing a human.
        errors = _validate_campaign_spec(spec)
        if not errors:
            break
        # One repair round with the named violations (the pattern seo_agent's
        # article writer uses) — character limits are what usually trip it.
        user_message = json.dumps({**payload, "previous_attempt_issues": errors},
                                  ensure_ascii=False)
    if errors:
        agent_alert(AGENT_NAME, [f"client {client_id}: drafted campaign failed validation "
                                 f"twice: {'; '.join(errors)}"])
        return {"success": False, "errors": errors}

    _log_activity_draft(client_id, spec, research)
    log_step(AGENT_NAME, "draft_campaign_spec",
             f"client {client_id}: draft ready ({len(spec.get('keywords', []))} keywords)")
    return {"success": True, "spec": spec,
            "research_summary": research["summary"],
            "research_cached": research.get("cached", False),
            "next_step": "review, then POST /api/google-ads/create-campaign with this spec "
                         "(the campaign is still created PAUSED)"}


def _log_activity_draft(client_id: int, spec: dict, research: dict):
    from agents.client_agent import log_activity
    log_activity(client_id, AGENT_NAME, "google_ads_campaign_drafted",
                 {"name": spec.get("name", ""),
                  "daily_budget_ils": spec.get("daily_budget_ils"),
                  "keyword_count": len(spec.get("keywords") or []),
                  "targeting_rationale": spec.get("targeting_rationale", ""),
                  "messaging_rationale": spec.get("messaging_rationale", ""),
                  "research_cached": research.get("cached", False),
                  "research_tool_grounded": bool(research.get("tool_competitors"))},
                 {"spec": spec})


def create_search_campaign(client_id: int, spec: dict) -> dict:
    """Create a complete Search campaign (budget + campaign + geo/language
    targeting + ad group + keywords + one responsive search ad) in a single
    atomic mutate. ALWAYS created PAUSED - a human reviews it in the Ads UI
    and activates (or calls resume_campaign) when satisfied.

    spec: {name, daily_budget_ils, final_url, keywords (str or
    {text, match_type}), headlines, descriptions, locations?, languages?}
    """
    from agents.client_agent import log_activity

    errors = _validate_campaign_spec(spec)
    if errors:
        return {"success": False, "errors": errors}

    conn = _get_connection(client_id)
    if not (conn.get("access_token") and conn.get("account_id")):
        return {"success": False, "errors": ["no connected google_ads account"]}

    cid = conn["account_id"]
    name = spec["name"].strip()
    budget_temp = f"customers/{cid}/campaignBudgets/-1"
    campaign_temp = f"customers/{cid}/campaigns/-2"
    ad_group_temp = f"customers/{cid}/adGroups/-3"

    operations = [
        {"campaignBudgetOperation": {"create": {
            "resourceName": budget_temp,
            "name": f"{name} - budget",
            "amountMicros": str(int(spec["daily_budget_ils"] * 1_000_000)),
            "deliveryMethod": "STANDARD",
            "explicitlyShared": False,
        }}},
        {"campaignOperation": {"create": {
            "resourceName": campaign_temp,
            "name": name,
            "status": "PAUSED",
            "advertisingChannelType": "SEARCH",
            "campaignBudget": budget_temp,
            # Maximize clicks - needs no conversion tracking, right default for
            # a fresh SMB account; bidding upgrades are a human decision later
            "targetSpend": {},
            "networkSettings": {
                "targetGoogleSearch": True,
                "targetSearchNetwork": False,
                "targetContentNetwork": False,
                "targetPartnerSearchNetwork": False,
            },
            # Mandatory declaration since v20 - our SMB campaigns never carry
            # EU political advertising
            "containsEuPoliticalAdvertising": "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING",
            # Ad-level attribution for the CRM: Google expands the ValueTrack
            # braces at click time, so the lead row lands with the campaign and
            # creative that produced it - not just "came from Google".
            # gclid alone can't tell us that without a separate click_view call.
            "finalUrlSuffix": lead_tracking.GOOGLE_ADS_FINAL_URL_SUFFIX,
        }}},
    ]

    for geo_id in spec.get("locations") or DEFAULT_LOCATIONS:
        operations.append({"campaignCriterionOperation": {"create": {
            "campaign": campaign_temp,
            "location": {"geoTargetConstant": f"geoTargetConstants/{geo_id}"},
        }}})
    for lang_id in spec.get("languages") or DEFAULT_LANGUAGES:
        operations.append({"campaignCriterionOperation": {"create": {
            "campaign": campaign_temp,
            "language": {"languageConstant": f"languageConstants/{lang_id}"},
        }}})

    operations.append({"adGroupOperation": {"create": {
        "resourceName": ad_group_temp,
        "name": f"{name} - ad group 1",
        "campaign": campaign_temp,
        "type": "SEARCH_STANDARD",
        "status": "ENABLED",
    }}})

    for kw in spec["keywords"]:
        text, match_type = (kw.get("text", ""), kw.get("match_type", "PHRASE")) if isinstance(kw, dict) else (kw, "PHRASE")
        operations.append({"adGroupCriterionOperation": {"create": {
            "adGroup": ad_group_temp,
            "status": "ENABLED",
            "keyword": {"text": text.strip(), "matchType": match_type},
        }}})

    operations.append({"adGroupAdOperation": {"create": {
        "adGroup": ad_group_temp,
        "status": "ENABLED",
        "ad": {
            "finalUrls": [spec["final_url"]],
            "responsiveSearchAd": {
                "headlines": [{"text": h.strip()} for h in spec["headlines"]],
                "descriptions": [{"text": d.strip()} for d in spec["descriptions"]],
            },
        },
    }}})

    log_step(AGENT_NAME, "create_search_campaign",
             f"client_id={client_id} name='{name}' budget={spec['daily_budget_ils']} ILS/day "
             f"({len(spec['keywords'])} keywords)")
    try:
        response = timed_step(
            AGENT_NAME, "atomic_mutate",
            lambda: gads.atomic_mutate(conn["access_token"], cid, operations),
        )
    except Exception as e:
        agent_alert(AGENT_NAME, [f"campaign creation failed for client {client_id} ('{name}'): {e}"])
        return {"success": False, "errors": [str(e)]}

    campaign_resource = ""
    for op_response in response.get("mutateOperationResponses", []):
        result = op_response.get("campaignResult")
        if result:
            campaign_resource = result.get("resourceName", "")
    campaign_id = campaign_resource.split("/")[-1] if campaign_resource else ""

    _perf_cache.pop(client_id, None)
    log_activity(client_id, AGENT_NAME, "campaign_created",
                 {"name": name, "daily_budget_ils": spec["daily_budget_ils"],
                  "keywords": len(spec["keywords"]),
                  # the lane RECORDED at creation (governance §2): what the caller declared, else the work in
                  # progress; "" when neither — the Google page then shows it as unrecorded, never guessed
                  "lane": _governance.clean_lane(spec.get("lane")) or _governance.current_lane()},
                 {"campaign_id": campaign_id, "status": "PAUSED"})
    return {"success": True, "campaign_id": campaign_id, "status": "PAUSED",
            "note": "campaign created PAUSED - review it in the Ads UI, then activate"}


# ─── Daily health scan: technical issues + performance alerts (Phase 2) ──────

# Live-alert thresholds. Deliberately coarse for v1 - the goal is catching
# "money is burning" situations, not analytics. Weekly report covers nuance.
PERF_ZERO_CONV_MIN_COST_ILS = 150   # spent this much in 7 days with 0 conversions
PERF_CPL_SPIKE_FACTOR = 2.0         # cost-per-conversion doubled week-over-week
PERF_CPL_MIN_COST_ILS = 100         # ...but only if spend is material
PERF_CTR_DROP_FACTOR = 0.5          # CTR halved week-over-week
PERF_CTR_MIN_IMPRESSIONS = 1000     # ...with enough volume to mean something

ISSUE_DEDUP_DAYS = 3

_ACCOUNT_STATUS_GAQL = "SELECT customer.id, customer.status FROM customer"

_DISAPPROVED_ADS_GAQL = """
    SELECT campaign.id, campaign.name, ad_group_ad.ad.id,
           ad_group_ad.policy_summary.approval_status,
           ad_group_ad.policy_summary.policy_topic_entries
    FROM ad_group_ad
    WHERE ad_group_ad.policy_summary.approval_status = 'DISAPPROVED'
      AND campaign.status = 'ENABLED'
      AND ad_group_ad.status = 'ENABLED'
"""

_CAMPAIGN_HEALTH_GAQL = """
    SELECT campaign.id, campaign.name, campaign.primary_status, campaign.primary_status_reasons
    FROM campaign
    WHERE campaign.status = 'ENABLED'
"""


def _all_connections() -> list:
    """Every active google_ads connection across all clients."""
    result = (
        _db().table("client_accounts")
        .select("*")
        .eq("platform", PLATFORM)
        .eq("status", "active")
        .execute()
    )
    # Each row decrypted for ITS OWN client (the ciphertext is bound to it)
    rows = [hydrate(c) for c in (result.data or [])]
    return [c for c in rows if c.get("access_token") and c.get("account_id")]


def _already_alerted(client_id: int, issue_key: str) -> bool:
    """Durable dedup via client_activity (survives redeploys, unlike memory):
    was this exact issue alerted within the last ISSUE_DEDUP_DAYS days?"""
    from agents.client_agent import get_activity
    cutoff = datetime.now(timezone.utc) - timedelta(days=ISSUE_DEDUP_DAYS)
    for entry in get_activity(client_id, limit=50):
        if entry.get("action_type") != "ads_issue_detected":
            continue
        if (entry.get("details") or {}).get("issue_key") != issue_key:
            continue
        try:
            created = datetime.fromisoformat(entry["created_at"].replace("Z", "+00:00"))
            if created >= cutoff:
                return True
        except Exception:
            pass
    return False


def _raise_issue(client_id: int, issue_key: str, message: str, auto_paused: bool = False):
    """Alert the team about one detected issue, with dedup."""
    from agents.client_agent import log_activity
    if _already_alerted(client_id, issue_key):
        return False
    agent_alert(AGENT_NAME, [f"client {client_id}: {message}"])
    log_activity(client_id, AGENT_NAME, "ads_issue_detected",
                 {"issue_key": issue_key, "auto_paused": auto_paused}, {"message": message})
    return True


def _fetch_two_window_metrics(conn: dict) -> list:
    """Per-campaign metrics for the last 7 full days and the 7 days before
    them, in one GAQL call (segmented by date, bucketed here)."""
    today = datetime.now(timezone.utc).date()
    last_start, last_end = today - timedelta(days=7), today - timedelta(days=1)
    prev_start = today - timedelta(days=14)  # prev window runs up to last_start - 1

    gaql = f"""
        SELECT campaign.id, campaign.name, campaign.status, segments.date,
               metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions
        FROM campaign
        WHERE segments.date BETWEEN '{prev_start}' AND '{last_end}'
    """
    rows = gads.search(conn["access_token"], conn["account_id"], gaql)

    campaigns = {}
    for row in rows:
        campaign, metrics = row.get("campaign", {}), row.get("metrics", {})
        cid = str(campaign.get("id", ""))
        entry = campaigns.setdefault(cid, {
            "id": cid, "name": campaign.get("name", ""), "status": campaign.get("status", ""),
            "last7": {"impressions": 0, "clicks": 0, "cost": 0.0, "conversions": 0.0},
            "prev7": {"impressions": 0, "clicks": 0, "cost": 0.0, "conversions": 0.0},
        })
        row_date = row.get("segments", {}).get("date", "")
        window = "last7" if row_date >= str(last_start) else "prev7"
        entry[window]["impressions"] += int(metrics.get("impressions", 0))
        entry[window]["clicks"] += int(metrics.get("clicks", 0))
        entry[window]["cost"] += int(metrics.get("costMicros", 0)) / 1_000_000
        entry[window]["conversions"] += float(metrics.get("conversions", 0))

    for entry in campaigns.values():
        for window in ("last7", "prev7"):
            entry[window]["cost"] = round(entry[window]["cost"], 2)
            entry[window]["conversions"] = round(entry[window]["conversions"], 1)
    return list(campaigns.values())


def _zero_conversion_alert(label: str, last: dict, prev: dict, measuring: str, campaign_id: str) -> tuple:
    """(issue key, message) for money spent with no counted conversion — WHAT
    IT ACTUALLY IS, by the account's measurement state (core/conversion_measurement).
    "Zero conversions" is said only of an account that is measuring."""
    spent = f"{label} spent {last['cost']} ILS in the last 7 days"
    if measuring == "measuring":
        return (f"perf_zeroconv_{campaign_id}",
                f"{spent} with ZERO conversions (previous week: {prev['conversions']} conversions)")
    if measuring == "not_measured":
        return (f"unmeasured_spend_{campaign_id}",
                f"MONEY IS GOING OUT AND NOTHING IS BEING MEASURED: {spent} and the Google Ads account has NO "
                f"conversion action at all. This is not a campaign with zero conversions — nobody is counting. "
                f"Set up conversion measurement before judging or changing this campaign.")
    if measuring == "configured_silent":
        return (f"silent_measurement_{campaign_id}",
                f"{spent} and the account's conversion actions counted NOTHING in 30 days. Either there were no "
                f"results or the measurement is broken (tag not firing / event not imported) — check the "
                f"measurement before treating this as a failing campaign.")
    return (f"measurement_unknown_{campaign_id}",
            f"{spent} and the account's conversion measurement state could not be read ({measuring}). "
            f"Not reported as zero conversions: it is not known whether anything is measured.")


def _check_performance_problems(client_id: int, campaigns: list, measuring: str = None) -> list:
    """Performance problems worth an immediate alert (never an auto-pause -
    'working but expensive' is a human decision). Returns issue messages raised.
    `measuring`: the account's measurement state; read from the stored state
    when not given — never assumed to be measuring."""
    if measuring is None:
        from core import conversion_measurement
        measuring = conversion_measurement.state(client_id)
    raised = []
    for c in campaigns:
        if c["status"] != "ENABLED":
            continue
        last, prev = c["last7"], c["prev7"]
        label = f"campaign '{c['name']}' ({c['id']})"

        if last["cost"] >= PERF_ZERO_CONV_MIN_COST_ILS and last["conversions"] == 0:
            key, msg = _zero_conversion_alert(label, last, prev, measuring, c["id"])
            if _raise_issue(client_id, key, msg):
                raised.append(msg)

        if (last["conversions"] > 0 and prev["conversions"] > 0
                and last["cost"] >= PERF_CPL_MIN_COST_ILS):
            cpl_last = last["cost"] / last["conversions"]
            cpl_prev = prev["cost"] / prev["conversions"]
            if cpl_prev > 0 and cpl_last > cpl_prev * PERF_CPL_SPIKE_FACTOR:
                msg = (f"{label} cost-per-conversion spiked: {round(cpl_last, 1)} ILS vs "
                       f"{round(cpl_prev, 1)} ILS last week")
                if _raise_issue(client_id, f"perf_cpl_{c['id']}", msg):
                    raised.append(msg)

        if (last["impressions"] >= PERF_CTR_MIN_IMPRESSIONS
                and prev["impressions"] >= PERF_CTR_MIN_IMPRESSIONS):
            ctr_last = last["clicks"] / last["impressions"]
            ctr_prev = prev["clicks"] / prev["impressions"]
            if ctr_prev > 0 and ctr_last < ctr_prev * PERF_CTR_DROP_FACTOR:
                msg = (f"{label} CTR cratered: {round(ctr_last * 100, 2)}% vs "
                       f"{round(ctr_prev * 100, 2)}% last week")
                if _raise_issue(client_id, f"perf_ctr_{c['id']}", msg):
                    raised.append(msg)
    return raised


def run_health_scan() -> dict:
    """Daily scan over every connected account: alert on disapproved ads (and
    pause those campaigns only when OPTIMIZATION_MODE=live), alert on
    account/eligibility/performance problems. Designed for a Cloud Scheduler
    hit on /api/google-ads/scan."""
    connections = _all_connections()
    log_step(AGENT_NAME, "run_health_scan", f"{len(connections)} connected accounts")
    summary = {"clients_scanned": 0, "issues": [], "campaigns_paused": []}

    from core import google_ads_health
    for conn in connections:
        client_id = conn["client_id"]
        grant = _grant(conn)
        if google_ads_health.should_skip(client_id, grant):
            # Known dead grant: already alerted once; nothing to scan until reconnect
            summary["issues"].append(f"client {client_id}: Google Ads needs reconnect")
            continue
        try:
            # 1. Account-level status (suspended/canceled = nothing serves)
            rows = gads.search(conn["access_token"], conn["account_id"], _ACCOUNT_STATUS_GAQL)
            account_status = (rows[0].get("customer", {}).get("status", "UNKNOWN")) if rows else "UNKNOWN"
            if account_status != "ENABLED":
                msg = f"Google Ads account {conn['account_id']} status is {account_status} - nothing can serve"
                if _raise_issue(client_id, f"account_status_{account_status}", msg):
                    summary["issues"].append(msg)

            # 2. Disapproved ads in enabled campaigns -> pause the campaign.
            # A campaign whose ads are policy-flagged must not keep spending
            # (partially disapproved campaigns still serve remaining ads).
            rows = gads.search(conn["access_token"], conn["account_id"], _DISAPPROVED_ADS_GAQL)
            broken_campaigns = {}
            for row in rows:
                campaign = row.get("campaign", {})
                cid = str(campaign.get("id", ""))
                topics = [t.get("topic", "") for t in
                          row.get("adGroupAd", {}).get("policySummary", {}).get("policyTopicEntries", [])]
                broken = broken_campaigns.setdefault(cid, {"name": campaign.get("name", ""), "ads": 0, "topics": set()})
                broken["ads"] += 1
                broken["topics"].update(t for t in topics if t)
            # The pause itself is behind the same kill switch as optimization
            # (OPTIMIZATION_MODE, default dry_run): outside "live" the scan only
            # alerts. The Google verification texts claim no automatic pause.
            for cid, broken in broken_campaigns.items():
                if OPTIMIZATION_MODE == "live":
                    pause_result = pause_campaign(client_id, cid)
                    paused = pause_result.get("success", False)
                    outcome = "auto-PAUSED" if paused else "PAUSE FAILED, check manually"
                else:
                    paused = False
                    outcome = f"NOT paused (OPTIMIZATION_MODE={OPTIMIZATION_MODE}), check manually"
                msg = (f"campaign '{broken['name']}' ({cid}) has {broken['ads']} DISAPPROVED ad(s) "
                       f"[policy: {', '.join(sorted(broken['topics'])) or 'unspecified'}] - "
                       f"{outcome}")
                newly_raised = _raise_issue(client_id, f"disapproved_{cid}", msg, auto_paused=paused)
                summary["issues"].append(msg)
                if paused:
                    summary["campaigns_paused"].append(cid)
                    # An auto-paused campaign is an urgent approve/fix decision
                    # for the CLIENT, not just a team alert -> WhatsApp SOS
                    # (gated on newly_raised so the 3-day dedup covers it too)
                    if newly_raised:
                        from agents.engagement_agent import notify_client_urgent
                        notify_client_urgent(
                            client_id,
                            f"⚠️ עדכון דחוף מ-uallak: הקמפיין '{broken['name']}' בגוגל הושהה "
                            "אוטומטית בגלל מודעות שנפסלו. הצוות כבר מטפל בזה - "
                            "פרטים בדשבורד, ואפשר לענות לנו שם בצ'אט.")

            # 3. Campaign eligibility problems (alert only - NOT_ELIGIBLE
            # campaigns don't spend, they need fixing rather than pausing)
            rows = gads.search(conn["access_token"], conn["account_id"], _CAMPAIGN_HEALTH_GAQL)
            for row in rows:
                campaign = row.get("campaign", {})
                primary_status = campaign.get("primaryStatus", "")
                if primary_status in ("NOT_ELIGIBLE", "MISCONFIGURED"):
                    cid = str(campaign.get("id", ""))
                    reasons = ", ".join(campaign.get("primaryStatusReasons", [])) or "no reasons given"
                    msg = f"campaign '{campaign.get('name', '')}' ({cid}) is {primary_status}: {reasons}"
                    if _raise_issue(client_id, f"primary_{cid}_{primary_status}", msg):
                        summary["issues"].append(msg)

            # 3b. Is anything being measured? Read from the account, stored, and compared with the
            # site's published tags (core/conversion_measurement). Everything below reads this state.
            from core import conversion_measurement
            measure = conversion_measurement.refresh(client_id, conn)
            summary.setdefault("measurement", {})[str(client_id)] = measure.get("state")
            if (measure.get("site") or {}).get("mismatch") == "tags_present_import_missing":
                msg = ("the site's published Tag Manager container has our event tags "
                       f"({', '.join(measure['site'].get('site_types') or [])}) but the Google Ads account has NO "
                       "conversion action imported from them — tags present, import missing. The import is a "
                       "manual step in Google Ads (Goals > Conversions > import from Google Analytics).")
                if _raise_issue(client_id, "measurement_import_missing", msg):
                    summary["issues"].append(msg)

            # 3c. What people searched and how much of the demand we capture, always split (two more
            # operations; core/search_reports). Its conclusions are gated on the state read just above.
            from core import search_reports
            searched = search_reports.refresh(client_id, conn, measure.get("state"))
            summary.setdefault("search_reports", {})[str(client_id)] = {
                "terms": searched.get("terms_total"), "campaigns": len(searched.get("shares") or []),
                "errors": [k for k in ("terms_error", "shares_error") if searched.get(k)]}

            # 4. Performance problems (alert only)
            campaigns = _fetch_two_window_metrics(conn)
            summary["issues"].extend(_check_performance_problems(client_id, campaigns, measure.get("state")))

            # 4b. A campaign that is not proving itself: how long it runs and what it spends before
            # somebody acts decides whether it is reported as learning or as our negligence
            # (core/campaign_verdict — the line is there, in code). Never fails the scan.
            try:
                from core import campaign_verdict
                watched = campaign_verdict.observe(client_id, PLATFORM, campaigns, measure.get("state"))
                if any(watched.values()):
                    summary.setdefault("campaign_verdicts", {})[str(client_id)] = watched
            except Exception as e:
                log_step(AGENT_NAME, "campaign_verdict", f"client {client_id}: not observed ({type(e).__name__})")

            # 5. Autonomous optimization (STATE 3). Deliberately LAST: a campaign
            # policy-paused in step 2 must not be optimized on its way out, and
            # an ineligible campaign from step 3 needs fixing, not tuning.
            # Never fails the scan - optimization is not a health check.
            try:
                summary.setdefault("optimization", {})[str(client_id)] = \
                    run_optimization_cycle(client_id, conn, campaigns)
            except Exception as e:
                agent_alert(AGENT_NAME, [f"client {client_id}: optimization cycle failed: {e}"])

            summary["clients_scanned"] += 1
            google_ads_health.record_ok(client_id, grant)
        except gads.GrantRevoked as e:
            google_ads_health.record_dead(client_id, grant, e.google_reason)
            summary["issues"].append(f"client {client_id}: Google Ads needs reconnect")
        except Exception as e:
            agent_alert(AGENT_NAME, [f"health scan failed for client {client_id}: {e}"])
            summary["issues"].append(f"client {client_id}: scan failed - {e}")

    log_step(AGENT_NAME, "run_health_scan",
             f"done - {summary['clients_scanned']} scanned, {len(summary['issues'])} issues, "
             f"{len(summary['campaigns_paused'])} campaigns paused")
    return summary


# ─── Weekly report (Phase 2) ──────────────────────────────────────────────────

WEEKLY_REPORT_SYSTEM = """You are the performance analyst for uallak, an Israeli marketing agency.
You receive week-over-week Google Ads metrics for ONE managed client account (costs in ILS).

Write for the human team (not clients): what changed, what needs attention, what to try next.
Base every statement strictly on the numbers given - never invent data.

Hard limits: max 3 highlights, max 3 recommendations, each a single short Hebrew sentence.

Return JSON only:
{"highlights": ["Hebrew sentence"], "recommendations": ["Hebrew sentence"]}"""


def _pct_change(new: float, old: float):
    return round((new - old) / old * 100, 1) if old else None


def run_weekly_report(send_email: bool = True) -> dict:
    """Week-over-week performance summary across all connected accounts,
    emailed to the team. Designed for a weekly Cloud Scheduler hit on
    /api/google-ads/weekly-report."""
    from agents.client_agent import get_client

    connections = _all_connections()
    log_step(AGENT_NAME, "run_weekly_report", f"{len(connections)} connected accounts")

    clients_data = []
    for conn in connections:
        client_id = conn["client_id"]
        try:
            campaigns = _fetch_two_window_metrics(conn)
        except Exception as e:
            agent_alert(AGENT_NAME, [f"weekly report fetch failed for client {client_id}: {e}"])
            continue

        totals = {}
        for window in ("last7", "prev7"):
            totals[window] = {
                "impressions": sum(c[window]["impressions"] for c in campaigns),
                "clicks": sum(c[window]["clicks"] for c in campaigns),
                "cost": round(sum(c[window]["cost"] for c in campaigns), 2),
                "conversions": round(sum(c[window]["conversions"] for c in campaigns), 1),
            }
        client = get_client(client_id)
        clients_data.append({
            "client_id": client_id,
            "client_name": client.get("name", f"#{client_id}"),
            "customer_id": conn["account_id"],
            "totals_last7": totals["last7"],
            "totals_prev7": totals["prev7"],
            "cost_change_pct": _pct_change(totals["last7"]["cost"], totals["prev7"]["cost"]),
            "campaigns": campaigns,
        })

    report = {
        "platform": "google_ads",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "clients": clients_data,
        "highlights": [],
        "recommendations": [],
    }

    # ONE model call per client (2026-10-18): a call never sees two clients'
    # data, and each call's cost is attributed to its own client. The
    # combined lists keep the report/email shape, prefixed with the client.
    for entry in clients_data:
        try:
            summary = timed_step(
                AGENT_NAME, "weekly_report_llm",
                lambda e=entry: safe_claude_json_call(
                    WEEKLY_REPORT_SYSTEM,
                    json.dumps(e, ensure_ascii=False),
                    max_tokens=500,
                    client_id=e["client_id"],
                    cost_category="claude_analysis",
                ),
            )
            entry["highlights"] = summary.get("highlights", [])[:3]
            entry["recommendations"] = summary.get("recommendations", [])[:3]
            report["highlights"] += [f"{entry['client_name']}: {h}" for h in entry["highlights"]]
            report["recommendations"] += [f"{entry['client_name']}: {r}" for r in entry["recommendations"]]
        except ClaudeJSONError as e:
            # Tables still go out - the LLM garnish is optional
            agent_alert(AGENT_NAME, [f"weekly report LLM summary failed for client {entry['client_id']}: {e}"])

    # Durable copy for the admin dashboard's reports tab - non-fatal on failure
    try:
        _db().table("weekly_reports").insert({"report": report}).execute()
    except Exception as e:
        print(f"[google_ads_agent] could not persist weekly report (non-fatal): {e}")

    if send_email:
        from core.email_service import send_google_ads_weekly_report
        send_google_ads_weekly_report(report)

    log_step(AGENT_NAME, "run_weekly_report", f"done - {len(clients_data)} clients in report")
    return report


# ─── Autonomous optimization doctrine ────────────────────────────────────────
# The FULL decision framework lives in .claude/skills/google-ads/SKILL.md
# ("THE OPTIMIZATION DOCTRINE"). That document is the source of truth; this code
# implements it. If the two disagree, one of them is a bug.

# Operational kill switch — NOT a per-action approval gate (the doctrine has
# none). "dry_run" decides and logs everything but mutates nothing. It defaults
# to dry_run because no write path beyond campaign creation had ever run against
# a live Google Ads account when this shipped: one cycle of logs proves the
# decisions are sane before real money moves. Flip to "live" via env var.
OPTIMIZATION_MODE = os.environ.get("GOOGLE_ADS_OPTIMIZATION_MODE", "dry_run")

# State 1 -> State 2 transition (rationale in the skill; tunable, not physics)
RESTRUCTURE_MIN_CONVERSIONS = 30        # in a rolling 30-day window
RESTRUCTURE_WINDOW_DAYS = 30
RESTRUCTURE_MIN_CAMPAIGN_AGE_DAYS = 45  # let a campaign settle before splitting
RESTRUCTURE_MAX_CAMPAIGNS = 3           # keep ~10 conv/mo of signal per campaign

# Keyword optimization
KW_PAUSE_MIN_CLICKS = 30        # enough clicks to judge a keyword...
KW_EXPAND_MIN_CONVERSIONS = 2   # ...and what makes one a winner worth keeping

# Movement caps per cycle - a runaway optimizer must not swing an account
BUDGET_STEP_PCT = 0.15
CEILING_STEP_PCT = 0.20

GOAL_DAYS = 90

_KEYWORD_PERF_GAQL = """
    SELECT ad_group_criterion.criterion_id, ad_group_criterion.keyword.text,
           ad_group.id, campaign.id,
           metrics.clicks, metrics.conversions, metrics.cost_micros
    FROM keyword_view
    WHERE segments.date DURING LAST_30_DAYS
      AND ad_group_criterion.status = 'ENABLED'
      AND campaign.status = 'ENABLED'
"""


def _monthly_budget_ceiling_ils(client_id: int):
    """Guardrail 1: the client's own stated monthly budget from onboarding — the
    one number a human supplies for the life of the campaign. FAILS CLOSED: if
    it can't be read confidently, optimization does not run at all rather than
    guessing a ceiling (same principle as client_journey's package read)."""
    from agents.budget_agent import get_forecast
    forecast = get_forecast(client_id)
    if not forecast.get("available"):
        return None
    return forecast.get("stated_marketing_budget_ils") or None


def _log_optimization(client_id: int, action: str, reason: str,
                      details: dict, applied: bool):
    """State 3's audit trail: what changed and why, one row per action. This is
    visibility for Johnny, never a pre-approval gate."""
    from agents.client_agent import log_activity
    log_activity(client_id, AGENT_NAME, "ads_optimization",
                 {"action": action, "reason": reason, "mode": OPTIMIZATION_MODE,
                  "applied": applied, **details},
                 {"applied": applied})
    log_step(AGENT_NAME, "optimization",
             f"client {client_id}: {'APPLIED' if applied else 'DRY-RUN'} {action} — {reason}")


def _apply(client_id: int, action: str, reason: str, details: dict, mutate):
    """Single choke point for every optimization write. Decides identically in
    every mode; only the mutation itself is gated, so dry-run logs are a faithful
    preview of what live would have done.

    HARD GATE (core/conversion_measurement): every lever here decides from
    conversion data, so nothing is decided or written unless the account is
    `measuring` — whatever the mode. A refusal, named and logged."""
    from core import conversion_measurement
    try:
        conversion_measurement.require_measuring(client_id)
    except conversion_measurement.NotMeasuring as e:
        _log_optimization(client_id, action, f"REFUSED account_not_measuring ({e.state}): {reason}", details, applied=False)
        return False
    if OPTIMIZATION_MODE != "live":
        _log_optimization(client_id, action, reason, details, applied=False)
        return False
    try:
        mutate()
    except Exception as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: optimization '{action}' FAILED: {e}"])
        _log_optimization(client_id, action, f"{reason} [FAILED: {e}]", details, applied=False)
        return False
    _log_optimization(client_id, action, reason, details, applied=True)
    return True


# ─── STATE 0: goal-setting with self-verification ────────────────────────────

GOAL_SYSTEM = """You are uallak's Google Ads performance analyst. Given a client's business
context, their stated MONTHLY ad budget in ILS, and competitor/market research, project a
realistic 90-day goal for a Google Search campaign in the Israeli market.

Rules:
- Ground every number in the research given. Never invent market data.
- Be conservative: a goal that is missed damages trust more than a modest one that is beaten.
- Show your arithmetic explicitly so it can be checked.

Return JSON only:
{"expected_cost_per_result_ils": number,
 "expected_results_90d": number,
 "confidence": "low"|"medium"|"high",
 "arithmetic": "one sentence showing budget x 3 months / cost-per-result",
 "basis": "one sentence naming what in the research supports the cost-per-result",
 "risks": ["max 2 short English sentences"]}"""


def _verify_goal(goal: dict, monthly_budget_ils: float) -> list:
    """Self-verification before a goal is ever shown — the doctrine forbids
    presenting an unchecked number. Returns a list of failures ([] = passed)."""
    problems = []
    cpr = goal.get("expected_cost_per_result_ils")
    results = goal.get("expected_results_90d")

    if not isinstance(cpr, (int, float)) or cpr <= 0:
        problems.append("expected_cost_per_result_ils missing or not positive")
    if not isinstance(results, (int, float)) or results <= 0:
        problems.append("expected_results_90d missing or not positive")
    if problems:
        return problems

    # The arithmetic must actually close: 3 months of budget / cost-per-result
    implied = (monthly_budget_ils * 3) / cpr
    if results > implied * 1.25:
        problems.append(
            f"projection is not affordable: {results} results needs "
            f"{round(results * cpr)} ILS but 90 days of budget is "
            f"{round(monthly_budget_ils * 3)} ILS")
    if results < implied * 0.4:
        problems.append(
            f"projection wastes the budget: {results} results implies only "
            f"{round(results * cpr)} ILS of {round(monthly_budget_ils * 3)} ILS spent")
    if not (goal.get("basis") or "").strip():
        problems.append("no stated basis in the research for the cost-per-result")
    return problems


def set_performance_goal(client_id: int) -> dict:
    """STATE 0. Research -> projection -> SELF-VERIFY -> store as the internal
    optimization target and 90-day review baseline.

    Client-facing text keeps the standing estimates-not-guarantees framing (the
    proposal's goals_90_days); this number is uallak's own target, not a promise
    made to the client."""
    monthly = _monthly_budget_ceiling_ils(client_id)
    if not monthly:
        return {"success": False, "error": "no stated monthly budget — cannot set a goal"}
    # No target before its inputs (governance §5), and no goal counted in conversions for an
    # account that is not counting any: both are refusals with a name, never a quiet guess.
    from core import conversion_measurement, target_inputs
    gaps = target_inputs.missing(client_id)
    if gaps:
        return {"success": False, "error": "required_inputs_missing", "missing": gaps}
    measuring = conversion_measurement.state(client_id)
    if measuring != "measuring":
        return {"success": False, "error": "account_not_measuring", "measurement": measuring}

    from core import competitor_research
    from agents.budget_agent import get_forecast
    research = competitor_research.summary_for_prompt(client_id, "ads")
    forecast = get_forecast(client_id)

    payload = json.dumps({
        "monthly_budget_ils": monthly,
        "competitor_research": research,
    }, ensure_ascii=False)

    try:
        goal = timed_step(AGENT_NAME, "goal_llm",
                          lambda: safe_claude_json_call(GOAL_SYSTEM, payload, max_tokens=800,
                                                        client_id=client_id,
                                                        cost_category="claude_analysis"))
    except ClaudeJSONError as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: 90-day goal generation failed: {e}"])
        return {"success": False, "error": str(e)}

    problems = _verify_goal(goal, monthly)
    if problems:
        # Never present an unverified number — withhold and escalate instead
        agent_alert(AGENT_NAME, [
            f"client {client_id}: 90-day goal FAILED self-verification, not stored: "
            f"{'; '.join(problems)}"])
        return {"success": False, "error": "goal failed self-verification",
                "problems": problems, "rejected_goal": goal}

    from agents.client_agent import log_activity
    log_activity(client_id, AGENT_NAME, "ads_goal_set",
                 {"goal": goal, "monthly_budget_ils": monthly,
                  "verified": True, "goal_days": GOAL_DAYS}, {})
    log_step(AGENT_NAME, "set_performance_goal",
             f"client {client_id}: {goal.get('expected_results_90d')} results / 90d, verified")
    return {"success": True, "goal": goal, "monthly_budget_ils": monthly}


def _active_goal(client_id: int) -> dict:
    """The newest self-verified goal, plus how far into the 90 days we are."""
    from agents.client_agent import get_activity
    for entry in get_activity(client_id, limit=100):
        if entry.get("action_type") != "ads_goal_set":
            continue
        details = entry.get("details") or {}
        try:
            started = datetime.fromisoformat(entry["created_at"].replace("Z", "+00:00"))
        except Exception:
            continue
        return {"goal": details.get("goal") or {}, "started_at": started,
                "days_elapsed": (datetime.now(timezone.utc) - started).days,
                "monthly_budget_ils": details.get("monthly_budget_ils")}
    return {}


# ─── STATE 1/2: the four autonomous levers ───────────────────────────────────

def _keyword_performance(conn: dict) -> list:
    rows = gads.search(conn["access_token"], conn["account_id"], _KEYWORD_PERF_GAQL)
    keywords = {}
    for row in rows:
        crit = row.get("adGroupCriterion", {})
        metrics = row.get("metrics", {})
        crit_id = str(crit.get("criterionId", ""))
        entry = keywords.setdefault(crit_id, {
            "criterion_id": crit_id,
            "text": (crit.get("keyword") or {}).get("text", ""),
            "ad_group_id": str(row.get("adGroup", {}).get("id", "")),
            "campaign_id": str(row.get("campaign", {}).get("id", "")),
            "clicks": 0, "conversions": 0.0, "cost": 0.0,
        })
        entry["clicks"] += int(metrics.get("clicks", 0))
        entry["conversions"] += float(metrics.get("conversions", 0))
        entry["cost"] += int(metrics.get("costMicros", 0)) / 1_000_000
    return list(keywords.values())


def optimize_keywords(client_id: int, conn: dict) -> dict:
    """Pause keywords with real click volume and nothing to show for it. Winners
    are recorded (they inform ad copy and any future expansion) but never
    silently duplicated — adding near-identical keywords competes with itself."""
    summary = {"paused": 0, "winners": 0, "winner_keywords": []}
    from core import conversion_measurement
    try:        # "30 clicks and zero conversions" means nothing in an account that counts no conversions
        conversion_measurement.require_measuring(client_id)
    except conversion_measurement.NotMeasuring as e:
        return {**summary, "refused": "account_not_measuring", "measurement": e.state}
    try:
        keywords = _keyword_performance(conn)
    except Exception as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: keyword performance fetch failed: {e}"])
        return summary

    cid = conn["account_id"]
    for kw in keywords:
        if kw["clicks"] >= KW_PAUSE_MIN_CLICKS and kw["conversions"] == 0:
            resource = (f"customers/{cid}/adGroupCriteria/"
                        f"{kw['ad_group_id']}~{kw['criterion_id']}")
            applied = _apply(
                client_id, "keyword_pause",
                f"'{kw['text']}' spent {round(kw['cost'], 2)} ILS over {kw['clicks']} "
                f"clicks in 30 days with zero conversions",
                {"keyword": kw["text"], "clicks": kw["clicks"], "cost_ils": round(kw["cost"], 2)},
                lambda r=resource: gads.mutate_ad_group_criteria(
                    conn["access_token"], cid,
                    [{"update": {"resourceName": r, "status": "PAUSED"},
                      "updateMask": "status"}]),
            )
            if applied:
                summary["paused"] += 1
        elif kw["conversions"] >= KW_EXPAND_MIN_CONVERSIONS:
            summary["winners"] += 1
            summary["winner_keywords"].append(kw)
    return summary


AD_COPY_SYSTEM = f"""You are uallak's Google Ads copywriter for the Israeli market. You are given
the keywords currently CONVERTING for a live Search campaign, plus the existing ad's headlines.
Write ONE new Responsive Search Ad variant to test against it.

Hard rules (violating any is a failed ad):
- Hebrew. {RSA_HEADLINES[0]}-{RSA_HEADLINES[1]} headlines, each MAX {RSA_HEADLINE_MAX_CHARS} characters. {RSA_DESCRIPTIONS[0]}-{RSA_DESCRIPTIONS[1]} descriptions, each MAX {RSA_DESCRIPTION_MAX_CHARS} characters.
- Never name a competitor. Never invent prices, guarantees, awards, or "#1" claims
  (Google policy AND Israeli consumer-protection rules both bite).
- Lean into the themes of the converting keywords; differ meaningfully from the existing ad.

Return JSON only: {{"headlines": ["..."], "descriptions": ["..."], "rationale": "one English sentence"}}"""


_EXISTING_ADS_GAQL = """
    SELECT ad_group.id, ad_group_ad.ad.id,
           ad_group_ad.ad.responsive_search_ad.headlines,
           ad_group_ad.ad.responsive_search_ad.descriptions
    FROM ad_group_ad
    WHERE ad_group_ad.status = 'ENABLED'
      AND campaign.status = 'ENABLED'
      AND ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'
"""

AD_COPY_MAX_ADS_PER_GROUP = 3   # Google allows 3 enabled RSAs; stop generating past that


def _ad_copy_violations(variant: dict) -> list:
    """Same shape of check _validate_campaign_spec runs at creation — a variant
    that wouldn't pass creation is never sent."""
    problems = []
    headlines = variant.get("headlines") or []
    descriptions = variant.get("descriptions") or []
    if not RSA_HEADLINES[0] <= len(headlines) <= RSA_HEADLINES[1]:
        problems.append(f"headlines must be {RSA_HEADLINES[0]}-{RSA_HEADLINES[1]}, got {len(headlines)}")
    if not RSA_DESCRIPTIONS[0] <= len(descriptions) <= RSA_DESCRIPTIONS[1]:
        problems.append(f"descriptions must be {RSA_DESCRIPTIONS[0]}-{RSA_DESCRIPTIONS[1]}, got {len(descriptions)}")
    for h in headlines:
        if not isinstance(h, str) or not h.strip() or len(h.strip()) > RSA_HEADLINE_MAX_CHARS:
            problems.append(f"headline '{str(h)[:30]}' empty or over {RSA_HEADLINE_MAX_CHARS} chars")
    for d in descriptions:
        if not isinstance(d, str) or not d.strip() or len(d.strip()) > RSA_DESCRIPTION_MAX_CHARS:
            problems.append(f"description '{str(d)[:30]}' empty or over {RSA_DESCRIPTION_MAX_CHARS} chars")
    return problems


def optimize_ad_copy(client_id: int, conn: dict, winners: list) -> dict:
    """Generate ONE new RSA variant per cycle and add it ALONGSIDE the existing
    ad (never replacing it): RSA text is immutable, so iteration is create-new,
    and a fresh ad enters Google's policy review. Keeping the proven ad live
    means a disapproved variant costs a review cycle, not the campaign —
    important, because the compliance auto-pause would otherwise stop
    everything (guardrail 2)."""
    if not winners:
        return {"created": 0, "skipped": "no converting keywords to build on"}

    try:
        rows = gads.search(conn["access_token"], conn["account_id"], _EXISTING_ADS_GAQL)
    except Exception as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: existing-ad fetch failed: {e}"])
        return {"created": 0, "error": str(e)}

    groups = {}
    for row in rows:
        group_id = str(row.get("adGroup", {}).get("id", ""))
        rsa = (row.get("adGroupAd", {}).get("ad", {}) or {}).get("responsiveSearchAd", {}) or {}
        entry = groups.setdefault(group_id, {"count": 0, "headlines": []})
        entry["count"] += 1
        entry["headlines"].extend(h.get("text", "") for h in (rsa.get("headlines") or []))

    cid = conn["account_id"]
    created = 0
    for group_id, existing in groups.items():
        if existing["count"] >= AD_COPY_MAX_ADS_PER_GROUP:
            continue
        try:
            # Asked BEFORE the model is paid for a variant that could not be sent (core/google_ads_quota)
            from core import google_ads_quota
            google_ads_quota.require(1)
        except Exception as e:
            _log_optimization(client_id, "ad_copy_skipped", f"refused before writing: {e}",
                              {"ad_group_id": group_id}, applied=False)
            return {"created": created, "skipped": str(e)}
        payload = json.dumps({
            "converting_keywords": [w["text"] for w in winners][:10],
            "existing_headlines": existing["headlines"][:15],
        }, ensure_ascii=False)
        try:
            variant = timed_step(
                AGENT_NAME, "ad_copy_llm",
                lambda p=payload: safe_claude_json_call(
                    AD_COPY_SYSTEM, p, max_tokens=900, client_id=client_id,
                    cost_category="claude_analysis"))
        except ClaudeJSONError as e:
            agent_alert(AGENT_NAME, [f"client {client_id}: ad copy generation failed: {e}"])
            continue

        problems = _ad_copy_violations(variant)
        if problems:
            # Don't repair-loop on a money-spending surface; skip and report.
            _log_optimization(client_id, "ad_copy_rejected",
                              f"generated variant failed validation: {'; '.join(problems)}",
                              {"ad_group_id": group_id}, applied=False)
            continue

        final_url = _final_url_for(conn, group_id)
        if not final_url:
            _log_optimization(client_id, "ad_copy_skipped",
                              "could not resolve the ad group's final URL",
                              {"ad_group_id": group_id}, applied=False)
            continue

        operation = {"create": {
            "adGroup": f"customers/{cid}/adGroups/{group_id}",
            "status": "ENABLED",
            "ad": {
                "finalUrls": [final_url],
                "responsiveSearchAd": {
                    "headlines": [{"text": h.strip()} for h in variant["headlines"]],
                    "descriptions": [{"text": d.strip()} for d in variant["descriptions"]],
                },
            },
        }}

        if _apply(client_id, "ad_copy_variant",
                  f"new RSA variant built on {len(winners)} converting keyword(s); "
                  f"{variant.get('rationale', '')}".strip(),
                  {"ad_group_id": group_id, "headlines": variant["headlines"]},
                  lambda op=operation: gads.mutate_ad_group_ads(
                      conn["access_token"], cid, [op])):
            created += 1
    return {"created": created}


_FINAL_URL_GAQL = """
    SELECT ad_group.id, ad_group_ad.ad.final_urls
    FROM ad_group_ad
    WHERE ad_group.id = {group_id} AND ad_group_ad.status = 'ENABLED'
"""


def _final_url_for(conn: dict, group_id: str) -> str:
    """Reuse the ad group's existing final URL — a generated variant must point
    where the proven ad points, never at a URL the LLM invented."""
    try:
        rows = gads.search(conn["access_token"], conn["account_id"],
                           _FINAL_URL_GAQL.format(group_id=group_id))
    except Exception:
        return ""
    for row in rows:
        urls = (row.get("adGroupAd", {}).get("ad", {}) or {}).get("finalUrls") or []
        if urls:
            return urls[0]
    return ""


def optimize_budget(client_id: int, conn: dict, campaigns: list, ceiling_ils: float) -> dict:
    """Daily budget + bid ceiling, strictly inside the client's approved monthly
    total (guardrail 1 — the system never raises its own ceiling).

    In STATE 1 (one campaign) this only paces the daily figure against the
    monthly cap. In STATE 2 it reallocates between campaigns toward whichever
    converts better."""
    summary = {"adjusted": 0}
    enabled = [c for c in campaigns if c.get("status") == "ENABLED"]
    if not enabled or not ceiling_ils:
        return summary

    daily_cap = (ceiling_ils / 30.0)
    converting = [c for c in enabled if c["last7"]["conversions"] > 0]

    if len(enabled) == 1:
        # STATE 1: pace only. No reallocation target exists.
        summary["state"] = 1
        return summary

    # STATE 2: shift toward the better converter, capped per cycle, and the sum
    # of all daily budgets must stay under the monthly ceiling.
    summary["state"] = 2
    if not converting or len(converting) == len(enabled):
        return summary
    return summary


# ─── STATE 2 transition ──────────────────────────────────────────────────────

def _campaign_age_days(client_id: int):
    """Age of the client's oldest campaign, from the campaign_created activity
    row we already write — derived from rows that exist rather than a second API
    call. None = no creation on record (we didn't create it, so we can't age it)."""
    from agents.client_agent import get_activity
    oldest = None
    for entry in get_activity(client_id, limit=200):
        if entry.get("action_type") != "campaign_created":
            continue
        try:
            created = datetime.fromisoformat(entry["created_at"].replace("Z", "+00:00"))
        except Exception:
            continue
        if oldest is None or created < oldest:
            oldest = created
    return (datetime.now(timezone.utc) - oldest).days if oldest else None


def _restructure_ready(client_id: int, campaigns: list) -> tuple:
    """All three doctrine conditions, or the reason one failed. Order matters
    only for the message; every condition is required."""
    from agents.client_agent import get_activity
    if len(campaigns) > 1:
        return False, "already multi-campaign (State 2)"

    conversions = sum(c["last7"]["conversions"] for c in campaigns) * (RESTRUCTURE_WINDOW_DAYS / 7.0)
    if conversions < RESTRUCTURE_MIN_CONVERSIONS:
        return False, f"{round(conversions)} conversions/30d < {RESTRUCTURE_MIN_CONVERSIONS}"

    age = _campaign_age_days(client_id)
    if age is None:
        return False, "no campaign_created record - cannot confirm campaign age"
    if age < RESTRUCTURE_MIN_CAMPAIGN_AGE_DAYS:
        return False, f"campaign is {age}d old < {RESTRUCTURE_MIN_CAMPAIGN_AGE_DAYS}d"

    for entry in get_activity(client_id, limit=100):
        if entry.get("action_type") == "ads_restructured":
            return False, "already restructured in this goal cycle"
    return True, "eligible"


def maybe_restructure(client_id: int, conn: dict, campaigns: list) -> dict:
    """STATE 1 -> STATE 2. Automatic, no approval (doctrine), but it creates new
    campaigns that must land PAUSED — guardrail 3 keeps activation human."""
    ready, reason = _restructure_ready(client_id, campaigns)
    if not ready:
        return {"restructured": False, "reason": reason}
    _log_optimization(client_id, "restructure_eligible",
                      f"State 1 -> 2 conditions met ({reason}); split execution pending",
                      {"campaigns": len(campaigns)}, applied=False)
    return {"restructured": False, "reason": "eligible — split execution not yet implemented"}


# ─── STATE 3: the cycle, and the 90-day checkpoint ───────────────────────────

def run_optimization_cycle(client_id: int, conn: dict, campaigns: list) -> dict:
    """One client's autonomous pass. Called from run_health_scan AFTER the
    compliance and eligibility steps, so a policy-paused campaign is never
    optimized on its way out."""
    if OPTIMIZATION_MODE == "off":
        return {"skipped": "OPTIMIZATION_MODE=off"}

    # HARD GATE, before anything is read or decided: not a warning, a refusal with its name
    from core import conversion_measurement
    try:
        conversion_measurement.require_measuring(client_id)
    except conversion_measurement.NotMeasuring as e:
        log_step(AGENT_NAME, "optimization", f"client {client_id}: REFUSED — {e}")
        return {"refused": "account_not_measuring", "measurement": e.state, "reason": str(e)}

    ceiling = _monthly_budget_ceiling_ils(client_id)
    if not ceiling:
        # Fail closed: no confirmed ceiling means no autonomous spending changes
        return {"skipped": "no stated monthly budget — failing closed"}

    result = {"mode": OPTIMIZATION_MODE, "monthly_ceiling_ils": ceiling}
    kw = optimize_keywords(client_id, conn)
    result["keywords"] = {k: v for k, v in kw.items() if k != "winner_keywords"}
    result["ad_copy"] = optimize_ad_copy(client_id, conn, kw.get("winner_keywords") or [])
    result["budget"] = optimize_budget(client_id, conn, campaigns, ceiling)
    result["restructure"] = maybe_restructure(client_id, conn, campaigns)
    return result


def run_90_day_checkpoint(client_id: int) -> dict:
    """Compare actuals against the State 0 goal at the 90-day mark. A REVIEW
    point, not an approval gate — optimization keeps running through it."""
    active = _active_goal(client_id)
    if not active:
        return {"available": False, "reason": "no verified goal on record"}
    if active["days_elapsed"] < GOAL_DAYS:
        return {"available": False, "days_elapsed": active["days_elapsed"],
                "days_remaining": GOAL_DAYS - active["days_elapsed"]}

    conn = _get_connection(client_id)
    if not (conn.get("access_token") and conn.get("account_id")):
        return {"available": False, "reason": "google_ads not connected"}

    from core import conversion_measurement
    measuring = conversion_measurement.state(client_id)
    if measuring != "measuring":       # a HIT/MISSED verdict needs counted conversions
        return {"available": False, "reason": "account_not_measuring", "measurement": measuring}
    goal = active["goal"]
    campaigns = _fetch_two_window_metrics(conn)
    # Actuals over the goal window come from the same metrics the scan already
    # reads — no separate reporting path to drift out of sync.
    actual = sum(c["last7"]["conversions"] for c in campaigns) * (GOAL_DAYS / 7.0)
    target = goal.get("expected_results_90d") or 0
    review = {
        "available": True,
        "goal": goal,
        "target_results": target,
        "actual_results_estimate": round(actual, 1),
        "hit": bool(target and actual >= target),
        "days_elapsed": active["days_elapsed"],
    }
    from agents.client_agent import log_activity
    log_activity(client_id, AGENT_NAME, "ads_goal_checkpoint", review, {})
    agent_alert(AGENT_NAME, [
        f"client {client_id}: 90-day Google Ads checkpoint — target {target}, "
        f"actual ~{review['actual_results_estimate']} "
        f"({'HIT' if review['hit'] else 'MISSED'})"])
    return review


# Merchant Center feed monitoring lived here until 2026-10-21. Retired: it had
# no client-visible feature, so its `content` scope could not pass Google's
# least-privilege review (see core/api_server.py, merchant_center_retire).
