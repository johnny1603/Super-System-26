"""The client dashboard's "ביצועים" (Performance) page — and the ONE channel
status resolver that future alerts reuse.

## The status model

Every channel card is exactly one of:
- not_in_plan        — the package doesn't include it (neutral, not an error)
- not_connected      — in the plan, no active connection (a connect button
                       where one exists)
- connected_no_data  — connected, nothing reported yet ("last checked" shown)
- active             — key numbers + when the data was pulled
- needs_attention    — connection error, missing scope, sync failure, setup
                       left half-done (a client-safe reason CODE; the page
                       words it, raw errors never leave this module)

`channel_statuses(client_id)` is that resolution, once. Reused, not
reimplemented: client_journey.required_connections (what the package
includes), website_agent.gtm_missing_scopes (the same reconnect signal as the
dashboard card), website_agent.get_conversion_tracking_status, the ads
agents' daily readers, the TikTok/YouTube engagement summaries, client_leads.

## Honesty rules

- Only data stored or readable today. No analysis, scoring or AI summary.
- Never a fake zero: a connected channel with nothing reported is
  connected_no_data and carries NO numbers.
- Leads are OUR client_leads rows (people who contacted the client), per
  channel by their recorded source_platform. Not the `leads` table — that is
  uallak's own sales funnel (CLAUDE.md).
"""
import json
import time
from datetime import date, datetime, timedelta, timezone

SERVICE_NAME = "performance"

CHANNELS = ("google_ads", "meta", "tiktok", "organic_seo", "youtube",
            "website_tracking", "leads")
PAID_CHANNELS = ("google_ads", "meta")
WINDOWS = (7, 30, 90)

# client_leads.source_platform values per paid channel (lead_tracking's classifier)
LEAD_SOURCE_PLATFORM = {"google_ads": "google_ads", "meta": "meta"}

# The dashboard card each "connect" action points at
CONNECT_TARGET = {"google_ads": "gadsBtn", "meta": "metaBtn", "tiktok": "tiktokBtn",
                  "youtube": "youtubeBtn",
                  "organic_seo": "siteBtn", "website_tracking": "gtmLink",
                  "website_traffic": "gaBtn"}
# Round 2 (ANALYTICS_ENABLED, off): real visitors from the client's GA4
# property (core/site_traffic). The channel exists ONLY while the flag is on —
# off, the key is absent and the dashboard renders nothing for it.
TRAFFIC_CHANNEL = "website_traffic"

# Reads that have no cache of their own (TikTok/YouTube engagement, the GTM
# live-version read) — and that alert on failure — are cached here so a page
# reload doesn't re-query them
_LOCAL_CACHE_TTL_SECONDS = 900
_local_cache = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cached(key: tuple, fetch):
    hit = _local_cache.get(key)
    if hit and hit[0] > time.time() - _LOCAL_CACHE_TTL_SECONDS:
        return hit[1], hit[2]
    value = fetch()
    pulled = _now()
    _local_cache[key] = (time.time(), value, pulled)
    return value, pulled


def forget_engagement(client_id: int, channel: str):
    """After a reconnect (OAuth callback) the cached engagement summary may
    still say "reconnect" — drop it so the next read is fresh."""
    _local_cache.pop((channel, client_id), None)


def _card(status: str, **extra) -> dict:
    return {"status": status, **extra}


# ─── Plan ────────────────────────────────────────────────────────────────────

def _plan(client_id: int) -> dict:
    from core.client_journey import required_connections
    try:
        checklist = required_connections(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] plan read failed for client {client_id}: {e}")
        checklist = {"steps": [], "services": [], "resolved": False}
    steps = {s["key"] for s in checklist.get("steps", [])}
    services = checklist.get("services", [])

    def has(*tokens):
        return any(any(t in s for t in tokens) for s in services)
    return {
        "resolved": bool(checklist.get("resolved")),
        "google_ads": "google_ads" in steps,
        "meta": "meta" in steps,
        "tiktok": "tiktok" in steps,
        "youtube": "youtube" in steps,
        "organic_seo": has("seo", "organic", "אורגני"),
        "website_tracking": "website" in steps,
        "leads": True,   # every package captures leads (landing page + site form)
    }


# ─── Leads (client_leads) ────────────────────────────────────────────────────

def _lead_rows(client_id: int, since: date) -> dict:
    """{"rows": [...], "by_channel": bool}. by_channel False when the
    attribution column isn't there (migration 2026-08-02 not run)."""
    from agents.client_agent import _db
    q = (lambda cols: _db().table("client_leads").select(cols)
         .eq("client_id", client_id).gte("created_at", since.isoformat())
         .limit(5000).execute().data or [])
    try:
        return {"rows": q("created_at,source_platform"), "by_channel": True}
    except Exception:
        try:
            return {"rows": q("created_at"), "by_channel": False}
        except Exception as e:
            print(f"[{SERVICE_NAME}] client_leads unreadable for client {client_id}: {e}")
            return {"rows": [], "by_channel": False, "error": True}


def _count_leads(rows: list, start: date, end: date, platform: str = None) -> int:
    lo, hi = start.isoformat(), (end + timedelta(days=1)).isoformat()
    return sum(1 for r in rows
               if lo <= (r.get("created_at") or "") < hi
               and (platform is None or r.get("source_platform") == platform))


# ─── Paid windows ────────────────────────────────────────────────────────────

def _window_sums(days: list, start: date, end: date) -> dict:
    lo, hi = start.isoformat(), end.isoformat()
    picked = [d for d in days if lo <= (d.get("date") or "") <= hi]
    return {
        "spend": round(sum(d["cost"] for d in picked), 2),
        "impressions": sum(d["impressions"] for d in picked),
        "clicks": sum(d["clicks"] for d in picked),
        "conversions": round(sum(d["conversions"] for d in picked), 1),
    }


def _paid_windows(daily: dict, leads: dict, channel: str) -> list:
    until = date.fromisoformat(daily["until"])
    out = []
    for n in WINDOWS:
        cur_start, cur_end = until - timedelta(days=n - 1), until
        prev_end = cur_start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=n - 1)
        periods = {}
        for name, (start, end) in (("current", (cur_start, cur_end)),
                                   ("previous", (prev_start, prev_end))):
            sums = _window_sums(daily["days"], start, end)
            if leads["by_channel"]:
                lead_count = _count_leads(leads["rows"], start, end, LEAD_SOURCE_PLATFORM[channel])
                sums["leads"] = lead_count
                # Cost per lead from OUR leads; None (shown as —), never 0, when
                # there were no leads to divide by
                sums["cost_per_lead"] = round(sums["spend"] / lead_count, 2) if lead_count else None
            else:
                sums["leads"] = None
                sums["cost_per_lead"] = None
            sums["from"], sums["to"] = start.isoformat(), end.isoformat()
            periods[name] = sums
        out.append({"days": n, **periods})
    return out


# ─── Per-channel resolution ──────────────────────────────────────────────────

def _active_platforms(accounts: list) -> set:
    return {a.get("platform") for a in accounts if a.get("status") == "active"}


def _ads_card(client_id: int, channel: str, platforms: set, accounts: list) -> dict:
    if channel == "google_ads":
        from agents.google_ads_agent import PENDING_STATUS, get_daily_metrics
        if any(a.get("platform") == "google_ads" and a.get("status") == PENDING_STATUS for a in accounts):
            return _card("needs_attention", reason="choose_account", last_checked=_now())
        if "google_ads" not in platforms:
            return _card("not_connected")
    else:
        from agents.meta_ads_agent import get_daily_metrics
        if not platforms & {"meta_ads", "meta_page"}:
            return _card("not_connected")
        if "meta_ads" not in platforms:
            # Page connected, no ad account: nothing paid to report
            return _card("connected_no_data", note="page_only", last_checked=_now())
    daily = get_daily_metrics(client_id)
    if not daily.get("connected"):
        return _card("not_connected")
    if daily.get("needs_reconnect"):
        # The stored grant is dead (core/google_ads_health): a fact with one
        # fix — a new consent — not a sync failure to retry
        return _card("needs_attention", reason="reconnect", last_checked=_now())
    if daily.get("error"):
        return _card("needs_attention", reason="sync_failed", last_checked=_now())
    pulled = daily.get("pulled_at") or _now()
    if not any(d["impressions"] or d["clicks"] or d["cost"] or d["conversions"] for d in daily["days"]):
        return _card("connected_no_data", last_checked=pulled)
    last30 = _window_sums(daily["days"], date.fromisoformat(daily["until"]) - timedelta(days=29),
                          date.fromisoformat(daily["until"]))
    return _card("active", data_pulled_at=pulled, key_numbers=last30, _daily=daily)


def _engagement_card(client_id: int, channel: str, platforms: set) -> dict:
    platform = "tiktok" if channel == "tiktok" else "youtube"
    if platform not in platforms:
        return _card("not_connected")
    if channel == "tiktok":
        from agents.tiktok_content_agent import get_engagement_summary
    else:
        from agents.youtube_content_agent import get_engagement_summary
    summary, pulled = _cached((channel, client_id), lambda: get_engagement_summary(client_id))
    if not summary.get("connected"):
        return _card("not_connected")
    if summary.get("needs_reconnect"):
        # TikTok grant recorded dead or without video.upload (core/tiktok_grant):
        # one fix, a new consent — agent_actions offers connect_tiktok
        return _card("needs_attention", reason="reconnect", last_checked=pulled)
    if summary.get("engagement_available") is False:
        # TikTok's video.list scope is not requested (tiktok_service.
        # ENGAGEMENT_READS_ENABLED) — a known state, never sync_failed
        return _card("connected_no_data", note="engagement_counts_not_available_yet",
                     last_checked=pulled)
    if summary.get("error"):
        return _card("needs_attention", reason="sync_failed", last_checked=pulled)
    if not summary.get("videos"):
        return _card("connected_no_data", last_checked=pulled)
    numbers = {k: summary.get(k) for k in ("videos", "views", "likes", "comments", "shares")
               if summary.get(k) is not None}
    return _card("active", data_pulled_at=pulled, key_numbers=numbers,
                 period_days=summary.get("period_days"))


def _warn(message: str, **fields):
    """A real WARNING in Cloud Run logging (JSON line with `severity`); a bare
    print() lands as DEFAULT and is invisible to a severity>=WARNING filter —
    which is how a failed Tag Manager read went unnoticed. Never pass tokens;
    the message is redacted anyway (an exception text can carry a URL with an
    access_token query parameter, e.g. Graph API)."""
    from core.redaction import redact
    print(json.dumps({"severity": "WARNING", "message": redact(message), "service": SERVICE_NAME,
                      **fields}, ensure_ascii=False, default=str), flush=True)


# Google's reason codes that mean our access is not (yet) set up on Google's
# side — the API is not enabled in the OAuth client's Cloud project, or the
# app's access is still pending. Nothing the client can do; we must act.
_ACCESS_PENDING_REASONS = ("SERVICE_DISABLED", "accessNotConfigured", "API_DISABLED",
                           "CONSUMER_INVALID", "USER_PROJECT_DENIED")
# The client's own grant no longer covers the call — a reconnect fixes it
_RECONNECT_REASONS = ("ACCESS_TOKEN_SCOPE_INSUFFICIENT", "insufficientPermissions",
                      "PERMISSION_DENIED", "forbidden")


def _classify_google_failure(e: Exception, api: str) -> dict:
    """{reason, http_status, google_reason, api} for a failed Google read.
    reason is the client-safe card code: access_pending | reconnect |
    temporary | sync_failed."""
    import httpx
    status, google_reason = None, ""
    if isinstance(e, httpx.HTTPStatusError):
        # The OAuth token refresh itself (oauth2.googleapis.com/token)
        api = "oauth2.googleapis.com/token"
        status = e.response.status_code
        try:
            google_reason = str((e.response.json() or {}).get("error") or "")
        except Exception:
            google_reason = ""
    elif isinstance(e, (httpx.TimeoutException, httpx.TransportError)):
        return {"reason": "temporary", "http_status": None, "google_reason": type(e).__name__, "api": api}
    else:
        status = getattr(e, "status", None)
        google_reason = getattr(e, "google_reason", "") or ""
        api = getattr(e, "api", api)

    if google_reason in _ACCESS_PENDING_REASONS:
        reason = "access_pending"
    elif (google_reason in ("invalid_grant", "unauthorized_client") or google_reason in _RECONNECT_REASONS
          or status == 401):
        # 401 = Google rejects the access itself: only a new consent fixes it
        # (was "sync_failed", which re-alerted daily and told the client nothing)
        reason = "reconnect"
    elif status in (429, 500, 502, 503, 504):
        reason = "temporary"
    elif status == 403:
        reason = "access_pending"   # 403 without a known reason: treat as our access, not theirs
    else:
        reason = "sync_failed"
    return {"reason": reason, "http_status": status, "google_reason": google_reason, "api": api}


def _tracking_card(client_id: int, platforms: set) -> dict:
    if "google_tagmanager" not in platforms:
        return _card("not_connected")
    from agents.website_agent import get_conversion_tracking_status, gtm_missing_scopes
    try:
        if gtm_missing_scopes(client_id):
            return _card("needs_attention", reason="reconnect", last_checked=_now())
        status, pulled = _cached(("gtm", client_id), lambda: get_conversion_tracking_status(client_id))
    except Exception as e:
        failure = _classify_google_failure(e, "tagmanager.googleapis.com")
        _warn(f"website_tracking read failed for client {client_id}: {failure['api']} "
              f"HTTP {failure['http_status']} {failure['google_reason'] or type(e).__name__} "
              f"-> card reason {failure['reason']}",
              client_id=client_id, channel="website_tracking", **failure)
        # The card tells the client "the team knows" — make that true, once a day
        try:
            from core.chat_fallback import alert_once
            alert_once(SERVICE_NAME, client_id, f"perf_website_tracking:{failure['reason']}",
                       f"client {client_id}: Performance → מדידה באתר failed: {failure['api']} "
                       f"HTTP {failure['http_status']} {failure['google_reason'] or type(e).__name__} "
                       f"(card shows: {failure['reason']})", 1)
        except Exception:
            pass
        return _card("needs_attention", reason=failure["reason"], last_checked=_now())
    # Which conversion types (core/conversion_types) are live in the PUBLISHED
    # container — form, WhatsApp click, phone click
    live_types = list(status.get("live_types") or (["form_submit"] if status.get("configured_live") else []))
    if status.get("configured_live"):
        return _card("active", data_pulled_at=pulled, live_types=live_types,
                     key_numbers={"lead_event_live": True,
                                  "lead_event_tags": len(status.get("lead_event_tags") or [])})
    return _card("connected_no_data", last_checked=pulled, live_types=live_types)


def _traffic_card(client_id: int) -> dict:
    """Visitors from GA4. No session ever recorded → connected_no_data with
    no numbers ("no data yet" is not 0 visitors)."""
    from core import site_traffic
    t = site_traffic.traffic(client_id)
    if not t.get("connected"):
        return _card("not_connected")
    if t.get("choose_property"):
        return _card("needs_attention", reason="choose_property", last_checked=_now())
    if t.get("error"):
        return _card("needs_attention", reason=t.get("reason") or "sync_failed", last_checked=_now())
    if not t.get("first_data_date"):
        return _card("connected_no_data", last_checked=t.get("pulled_at") or _now())
    week = next((w for w in t["windows"] if w["days"] == 7), {})
    month = next((w for w in t["windows"] if w["days"] == 30), {})
    pick = lambda period: (period or {}).get("users")
    return _card("active", data_pulled_at=t.get("pulled_at"), key_numbers={
        "visitors_today": pick(t.get("today")),
        "visitors_7_days": pick(week.get("current")),
        "visitors_prev_7_days": pick(week.get("previous")),
        "change_7_days": (week.get("change") or {}).get("users"),
        "visitors_30_days": pick(month.get("current")),
        "visitors_prev_30_days": pick(month.get("previous")),
        "change_30_days": (month.get("change") or {}).get("users"),
    })


def _leads_card(leads: dict) -> dict:
    if leads.get("error"):
        return _card("needs_attention", reason="sync_failed", last_checked=_now())
    today = date.today()
    counts = {f"last_{n}_days": _count_leads(leads["rows"], today - timedelta(days=n - 1), today)
              for n in WINDOWS}
    if not leads["rows"]:
        return _card("connected_no_data", last_checked=_now())
    return _card("active", data_pulled_at=_now(), key_numbers=counts)


def _organic_card(platforms: set, organic: dict) -> dict:
    # A connected tracking source counts even when the site is not one we log into
    if "wordpress" not in platforms and not organic.get("tracking_connected"):
        return _card("not_connected")
    # real search terms read from the client's Search Console are data, with or without target phrases
    if organic.get("tracking_connected") and (any(r.get("current_position") is not None for r in organic.get("rows", []))
                                              or (organic.get("search_queries") or {}).get("rows")):
        return _card("active", data_pulled_at=_now(), key_numbers=organic.get("summary"))
    return _card("connected_no_data", last_checked=_now())


def channel_statuses(client_id: int, _organic: dict = None, _leads: dict = None,
                     _keep_daily: bool = False) -> dict:
    """THE status resolution for every channel. Never raises: a channel whose
    read throws becomes needs_attention/sync_failed, never a broken page.
    The underscore params let performance_page share reads it already made."""
    from agents.client_agent import get_accounts
    try:
        accounts = get_accounts(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] accounts read failed for client {client_id}: {e}")
        accounts = []
    platforms = _active_platforms(accounts)
    plan = _plan(client_id)
    leads = _leads if _leads is not None else _lead_rows(client_id, date.today() - timedelta(days=180))
    if _organic is None:
        from core.rank_tracking import organic_table
        _organic = organic_table(client_id)

    resolvers = {
        "google_ads": lambda: _ads_card(client_id, "google_ads", platforms, accounts),
        "meta": lambda: _ads_card(client_id, "meta", platforms, accounts),
        "tiktok": lambda: _engagement_card(client_id, "tiktok", platforms),
        "youtube": lambda: _engagement_card(client_id, "youtube", platforms),
        "organic_seo": lambda: _organic_card(platforms, _organic),
        "website_tracking": lambda: _tracking_card(client_id, platforms),
        "leads": lambda: _leads_card(leads),
    }
    connected_any = {
        "google_ads": bool(platforms & {"google_ads"}),
        "meta": bool(platforms & {"meta_ads", "meta_page"}),
        "tiktok": "tiktok" in platforms, "youtube": "youtube" in platforms,
        "organic_seo": False,
        "website_tracking": "google_tagmanager" in platforms, "leads": True,
    }
    channels = CHANNELS
    from core.round2_flags import analytics_enabled
    if analytics_enabled():
        channels = CHANNELS + (TRAFFIC_CHANNEL,)
        resolvers[TRAFFIC_CHANNEL] = lambda: _traffic_card(client_id)
        connected_any[TRAFFIC_CHANNEL] = "google_analytics" in {a.get("platform") for a in accounts}
        # Every site has visitors to show — offered with the website, like tracking
        plan[TRAFFIC_CHANNEL] = plan["website_tracking"] or plan["organic_seo"]
    cards = {}
    # A live connection always counts as in plan; with an unreadable
    # package nothing is ASSUMED owed (not_in_plan stays neutral)
    in_plan = {channel: connected_any[channel] or (plan["resolved"] and plan[channel]) or channel == "leads"
               for channel in channels}
    # The channels are independent reads (each platform its own): all at once, not one after another
    from core import parallel
    read = parallel.gather({channel: resolvers[channel] for channel in channels if in_plan[channel]})
    for channel in channels:
        if not in_plan[channel]:
            cards[channel] = _card("not_in_plan")
            continue
        ok, card = read[channel]
        if not ok:
            e = card
            _warn(f"{channel} status failed for client {client_id}: {type(e).__name__}: {str(e)[:300]}",
                  client_id=client_id, channel=channel)
            card = _card("needs_attention", reason="sync_failed", last_checked=_now())
        if card["status"] == "not_connected" and channel in CONNECT_TARGET:
            card["connect"] = CONNECT_TARGET[channel]
        if not _keep_daily:
            card.pop("_daily", None)
        cards[channel] = card
    return {"channels": cards, "plan_resolved": plan["resolved"], "generated_at": _now()}


# ─── The page ────────────────────────────────────────────────────────────────

def performance_page(client_id: int) -> dict:
    """Everything the page renders, always well-formed (even all zero)."""
    from core.rank_tracking import organic_table
    leads = _lead_rows(client_id, date.today() - timedelta(days=180))
    try:
        organic = organic_table(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] organic table failed for client {client_id}: {e}")
        organic = {"keywords_available": False, "tracking_connected": False, "rows": [],
                   "summary": {"at_target": 0, "total": 0}}
    statuses = channel_statuses(client_id, _organic=organic, _leads=leads, _keep_daily=True)

    paid = []
    for channel in PAID_CHANNELS:
        card = statuses["channels"].get(channel, {})
        daily = card.pop("_daily", None)
        if card.get("status") == "active" and daily:
            paid.append({"channel": channel, "data_pulled_at": card.get("data_pulled_at"),
                         "leads_by_channel": leads["by_channel"],
                         "windows": _paid_windows(daily, leads, channel)})
    for card in statuses["channels"].values():
        card.pop("_daily", None)

    page = {"channels": statuses["channels"], "plan_resolved": statuses["plan_resolved"],
            "paid": paid, "organic": organic, "generated_at": statuses["generated_at"]}
    traffic_card = statuses["channels"].get(TRAFFIC_CHANNEL)
    if traffic_card and traffic_card.get("status") == "active":
        # Same cached read the card used: windows with previous periods and
        # code-computed changes, plus the traffic sources
        from core import site_traffic
        t = site_traffic.traffic(client_id)
        page["traffic"] = {k: t.get(k) for k in ("today", "yesterday", "same_day_last_week",
                                                  "yesterday_change", "windows", "sources",
                                                  "first_data_date", "pulled_at")}
        # Organic Search sessions and key events belong to the ORGANIC section of the page
        if t.get("organic_search"):
            page["organic"] = {**organic, "search_traffic": {**t["organic_search"], "pulled_at": t.get("pulled_at")}}
    page["landing_pages"] = _landing_block(client_id)
    page["conversions"] = _conversions_block(client_id, leads, page["landing_pages"])
    page["reported_sales"] = _reported_sales(client_id)
    return page


def _reported_sales(client_id: int) -> dict:
    """Sales the owner reported from outside the site (core/reported_sales):
    business revenue and attributed revenue on SEPARATE lines, the gap, and
    the share whose source nobody knows. Text is server-built in the client's
    language. {} when it cannot be read — never a guessed zero."""
    try:
        from core import client_language, reported_sales
        return reported_sales.view(client_id, client_language.of(client_id))
    except Exception as e:
        print(f"[{SERVICE_NAME}] reported sales unreadable for client {client_id}: {type(e).__name__}")
        return {}


def _conversions_block(client_id: int, leads: dict, landing: list) -> dict:
    """The client's OWN conversion types (core/conversion_types), each with
    what we can honestly count today:
    - form_submit: client_leads rows, 7/30/90 days (unchanged source);
    - whatsapp_click / phone_click: our own landing-page click counters, last
      30 days. Clicks on the WordPress site itself would come from GA4 event
      counts — that read needs the round-2 Analytics grant, so it is not
      claimed here (source says which);
    - store_sales: the store itself, revenue + orders per period — the
      PRIMARY metric for a client who sells online.
    A click is an indication of an enquiry, never a confirmed conversation."""
    from core import conversion_types
    choice = conversion_types.get(client_id)
    types = choice["types"]
    today = date.today()
    metrics = []
    for kind in types:
        item = {"type": kind, "label": conversion_types.LABELS_HE[kind]}
        if kind == "form_submit":
            item["windows"] = [{"days": d, "count": _count_leads(leads.get("rows") or [],
                                                                today - timedelta(days=d - 1), today)}
                               for d in WINDOWS]
            item["source"] = "leads"
        elif kind in ("whatsapp_click", "phone_click"):
            field = "whatsapp" if kind == "whatsapp_click" else "calls"
            counted = [p.get(field) for p in landing or [] if p.get(field) is not None]
            item["source"] = "landing_pages"
            item["windows"] = [{"days": 30, "count": sum(counted)}] if counted else []
            item["is_click"] = True
        elif kind == "store_sales":
            item.update(_store_sales(client_id))
        metrics.append(item)
    has_click = any(m.get("is_click") for m in metrics)
    return {"types": types, "confirmed": choice["confirmed"],
            "primary": "store_sales" if "store_sales" in types else types[0],
            "metrics": metrics, "click_note": conversion_types.CLICK_NOTE_HE if has_click else ""}


def _store_sales(client_id: int) -> dict:
    """Revenue and orders per period, from the store (aggregates, cached in
    store_agent). Never a customer detail."""
    from agents import store_agent
    from core import woocommerce_service
    if not store_agent.is_connected(client_id):
        # No store login (the default): our own purchase records, labelled
        # as measurement — orders placed, never "sales" (core/store_purchases)
        try:
            from core import store_purchases
            if store_purchases.has_records(client_id):
                measured = store_purchases.windows(client_id)
                if measured:
                    return {"source": store_purchases.SOURCE, "connected": False, "windows": measured,
                            "definition_he": store_purchases.MEANING_HE}
        except Exception as e:
            print(f"[{SERVICE_NAME}] purchase records unreadable for client {client_id}: {type(e).__name__}")
        return {"source": "store", "connected": False, "windows": []}
    windows = []
    try:
        for days, period in ((7, "last_7_days"), (30, "last_30_days"), (90, "last_90_days")):
            s = store_agent.sales_summary(client_id, period)
            # THE sale definition (woocommerce_service.summarize): revenue and
            # orders are processing + completed only; awaiting payment and
            # cancelled / failed / refunded travel alongside, never inside
            windows.append({"days": days, "revenue": s.get("net_revenue"), "orders": s.get("paid_orders"),
                            "average_order_value": s.get("average_order_value"),
                            "refunded": s.get("refunded"),
                            "awaiting_payment": s.get("awaiting_payment"),
                            "not_sales": s.get("not_sales"),
                            "currency": s.get("currency"), "complete": s.get("complete", True)})
    except woocommerce_service.StoreError as e:
        print(f"[{SERVICE_NAME}] store sales unreadable for client {client_id}: {e.code}")
        return {"source": "store", "connected": True, "error": True, "windows": []}
    return {"source": "store", "connected": True, "windows": windows,
            "definition_he": woocommerce_service.SALE_DEFINITION_HE}


def _landing_block(client_id: int) -> list:
    """Per landing page, last 30 days: views / calls / WhatsApp (our own
    counters) and leads (client_leads, all time). [] when there are none or
    the read failed — the page simply has no landing section then."""
    try:
        from agents.landing_page_agent import dashboard_payload
        pages = dashboard_payload(client_id).get("pages") or []
    except Exception as e:
        print(f"[{SERVICE_NAME}] landing block failed for client {client_id}: {type(e).__name__}")
        return []
    return [{"title": p.get("title", ""), "status": p.get("status"),
             "url": p.get("url") if p.get("status") == "published" else "",
             "views": p.get("views"), "calls": p.get("calls"), "whatsapp": p.get("whatsapp"),
             "leads": p.get("leads", 0)} for p in pages]
