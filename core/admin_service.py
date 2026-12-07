"""Aggregations behind the admin dashboard (/admin + /api/admin/*).

Honesty rule (from the admin-dashboard handoff): never invent a number. Where
data genuinely doesn't exist yet (no cost rows, no churn tracking), return
None/empty and let the UI show an honest empty state.

Money derivations piggyback on what checkout actually records today: the
'subscription_created' client_activity row carries monthly_management_total and
setup_fee_total. There is no dedicated billing table yet.
"""
import os
from datetime import datetime, timedelta, timezone

DEFAULT_SETTINGS = {
    "whatsapp_number": "972504493725",
    "alert_email": os.environ.get("ADMIN_EMAIL", ""),
    "low_margin_threshold_pct": 70,
    # budget_agent's weekly deviation scan — admin-tunable so a threshold
    # change never needs a deploy (same pattern as low_margin_threshold_pct)
    "ad_spend_drift_pct_high": 130,
    "ad_spend_drift_pct_low": 50,
    "zero_conversion_spend_floor_ils": 300,
    # uallak's OWN Supabase footprint watch (core/lead_volume.get_platform_usage)
    # — internal infrastructure cost, deliberately unrelated to any client's
    # lead-volume pricing tier. Admin-tunable so a plan change needs no deploy.
    #
    # This is the plan's REAL ceiling, not a proxy: Supabase caps database SIZE
    # and never row count, on any tier. Verified in the dashboard 2026-07-30 —
    # FREE plan, 0.5 GB per project, 25.84 MB in use. Stored in decimal MB
    # (1 MB = 1,000,000 bytes), the conservative reading of Supabase's "0.5 GB"
    # (500 MB < 512 MiB), so the warning fires slightly early rather than late.
    # Raise this after a plan upgrade: Pro includes 8 GB -> 8000.
    "supabase_size_budget_mb": 500,
    "supabase_warn_pct": 80,
    # Media tab (core/drive_download.py): the largest IMAGE or DOCUMENT the app
    # previews/downloads itself. Above it the client (and admin) gets "Open in
    # Drive". Videos never go through us at any size — that is code, not this.
    "media_download_max_mb": 20,
    # Media tab built-in video player (core/drive_download.plan_play): videos up
    # to this size stream through us in Range chunks (memory stays flat); larger
    # ones open in Drive. 1-2000.
    "media_video_play_max_mb": 100,
    # Page-driven warm-up (core/warmup): open dashboards ping every this many
    # seconds while visible, so the client never meets a cold start. 60-3600.
    "warmup_interval_seconds": 240,
    # Client chat (core/chat_turns): consecutive messages sent within this many
    # seconds are answered as ONE turn. 0 = off. Clamped to 0-8 in code.
    "chat_collect_window_seconds": 3,
    # core/homepage_v2: the public homepage's new look. OFF until Google has
    # answered the OAuth verification — off = today's page, byte for byte.
    "homepage_v2_enabled": False,
    # The client's organic report in the approved design (core/organic_report_page) INSTEAD of the old page. OFF:
    # the owner sees it through the preview first and turns this on when he says so.
    "organic_report_design_enabled": False,
    # ...and for THESE clients only while it stays off for everyone (ids, comma separated; default the owner's own
    # test account): the owner reviews the designed report live before any other client sees it. "" = nobody.
    "organic_report_design_client_ids": "27",
    # the forecast ("where this can reach", an estimate, never a promise) is drawn for these clients (core/organic_report)
    "organic_report_forecast_client_ids": "27",
    # core/chat_prewarm: read the chat's context while the client is typing
    # (same reads the turn makes, just earlier). false = off.
    "chat_prewarm_enabled": True,
    # TikTok drafts (core/video_limits, core/tiktok_uploads): a video up to this
    # many MB uploads on the client's own click; above it ONE approval request
    # goes to the owner (admin bell + email) — never refused, never asked.
    "tiktok_auto_upload_max_mb": 1536,
    # איציק (core/operator_agent): the most one task may spend on Claude before
    # it stops, summarizes and asks the owner "continue?" (one card). USD,
    # clamped 0.05-50 in code. Tune it from the operator page's measurements.
    "operator_task_budget_usd": 1.5,
    # core/dataforseo_connector: real keyword volumes + backlink data (a PAID
    # service). OFF; on also needs the owner's DATAFORSEO_LOGIN/PASSWORD.
    "dataforseo_enabled": False,
    # core/seo_audit: may the FIRST audit of an organic client start by itself in onboarding?
    # OFF = the owner starts it (scripts/seo_audit_run.sh). Re-runs of an existing audit are scheduled either way.
    "seo_audit_auto_start": False,
    # HOW AN AUDIT READS POSITIONS (core/seo_audit, docs/SEO-METHOD.md): "live" or "queued". Live is the default since
    # 2026-12-05. Neither way is proven reliable (the documented case: docs/SEO-METHOD.md). The three reads that
    # decide a position are always ten deep. This depth is the ONE deeper read of a phrase the client is not in the
    # first ten for: "auto" = 100 in a client's first audit (the baseline), 30 in every later one; or 10, 20, 30 or 100
    # for every audit (10 = no deeper read; each ten results is billed as one results page).
    "seo_audit_position_mode": "live",
    "seo_audit_live_depth": "auto",
    # dashboard/assets/agent-life.js POSES (docs/AGENT-LIFE.md §Pose frames): אורי's
    # idle animation from drawn pose frames (a test before the other six get sets).
    # false = today's layered animation for him too. Every other agent ignores it.
    "uri_pose_frames_enabled": True,
    # Voice (core/voice_session, core/voice_meter; docs/VOICE.md). The daily cap is an internal safety valve, in
    # minutes of conversation per owner per day. `voice_usd_per_credit` = what ONE vendor credit costs us, typed by
    # the owner (0 = not set: money is then shown only where the vendor's own record gives it). The two models:
    # empty = the read-aloud default in code / the vendor's own default for conversation agents.
    "voice_daily_minutes_cap": 60,
    # The clients the seven client agents may be talked to / read aloud for (comma-separated ids). 27 = the owner's
    # own test account. Nobody else until the privacy policy covers voice (core/voice_agents.open_for).
    "voice_open_client_ids": "27",
    "voice_usd_per_credit": 0,
    # THE UALLAK CREDIT (core/spend): our own unit, defined in money. Every cost becomes USD first, then credits at
    # `usd_per_uallak_credit` (what ONE uallak credit is worth, USD). `media_usd_per_credit` = what one unit of the
    # media vendor costs us on OUR account, USD. 0 = not set: nothing is converted and nothing is guessed.
    "usd_per_uallak_credit": 0,
    "media_usd_per_credit": 0,
    "voice_tts_model": "",
    "voice_agent_tts_model": "",
}


def setting_on(value) -> bool:
    """A yes/no setting as stored (a JSON bool, or text from an older save)."""
    if isinstance(value, str):
        return value.strip().lower() not in ("", "false", "0", "off", "no")
    return bool(value)

_setting_cache = {}   # key -> (monotonic time, value)


def get_setting(key: str, default=None, ttl: float = 60.0):
    """ONE global setting, read by key (not the whole table) and cached `ttl`
    seconds. Falls back to DEFAULT_SETTINGS, then `default`."""
    import time as _time
    hit = _setting_cache.get(key)
    if hit and _time.monotonic() - hit[0] < ttl:
        return hit[1]
    fallback = DEFAULT_SETTINGS.get(key, default)
    try:
        rows = (_db().table("app_settings").select("value").eq("key", key).limit(1).execute().data) or []
        value = rows[0].get("value") if rows and rows[0].get("value") not in (None, "") else fallback
    except Exception:
        return fallback
    _setting_cache[key] = (_time.monotonic(), value)
    return value

# Created lazily - no DB client at import time
_db_instance = None


def _db():
    global _db_instance
    if _db_instance is None:
        from supabase import create_client
        _db_instance = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    return _db_instance


def _month_start(now=None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()


def _fee_map() -> dict:
    """client_id -> {monthly_fee, setup_fee, subscription_id, checkout_at} from
    the newest subscription_created activity row per client."""
    rows = (
        _db().table("client_activity")
        .select("client_id, created_at, details, result")
        .eq("action_type", "subscription_created")
        .order("created_at", desc=True)
        .limit(1000)
        .execute()
        .data or []
    )
    fees = {}
    for row in rows:
        cid = row["client_id"]
        if cid in fees:
            continue  # newest-first, first row per client wins
        details = row.get("details") or {}
        fees[cid] = {
            "monthly_fee": details.get("monthly_management_total") or 0,
            "setup_fee": details.get("setup_fee_total") or 0,
            "subscription_id": (row.get("result") or {}).get("subscription_id"),
            "checkout_at": row.get("created_at"),
        }
    return fees


def _costs_since(since_iso: str) -> list:
    return (
        _db().table("client_costs")
        .select("client_id, category, amount, created_at")
        .gte("created_at", since_iso)
        .limit(5000)
        .execute()
        .data or []
    )


def _drive_egress(since_iso: str, client_id: int = None) -> dict:
    from core.drive_download import egress_summary
    return egress_summary(since_iso, client_id)


def get_overview() -> dict:
    now = datetime.now(timezone.utc)
    month_start = _month_start(now)
    # select("*") rather than a column list: billing_exempt may not exist yet
    # (pre-migration), and naming it would fail the whole overview
    clients = _db().table("clients").select("*").execute().data or []
    fees = _fee_map()
    settings = get_settings()

    # Billing-exempt (admin-created, internal) accounts are NOT customers: they
    # never enter MRR, client counts, the trend or margin math - they'd read as
    # "a paying client at ₪0". Counted separately so they're still visible.
    internal = [c for c in clients if c.get("billing_exempt") and c.get("status") == "active"]
    active = [c for c in clients if c.get("status") == "active" and not c.get("billing_exempt")]
    mrr = sum(fees.get(c["id"], {}).get("monthly_fee", 0) for c in active)

    # Setup fees recorded at checkouts that happened this month.
    # NOTE (flagged in handoff report): setup fees are RECORDED but the PayPal
    # subscription only charges the monthly fee - collection is manual for now.
    new_this_month = [cid for cid, f in fees.items() if (f.get("checkout_at") or "") >= month_start]
    setup_fees_month = sum(fees[cid].get("setup_fee", 0) for cid in new_this_month)

    cost_rows = _costs_since(month_start)
    total_cost = round(sum(r.get("amount", 0) for r in cost_rows), 2)
    cost_by_category = {}
    cost_by_client = {}
    for r in cost_rows:
        cost_by_category[r["category"]] = round(cost_by_category.get(r["category"], 0) + r.get("amount", 0), 2)
        if r.get("client_id") is not None:
            cost_by_client[r["client_id"]] = round(cost_by_client.get(r["client_id"], 0) + r.get("amount", 0), 2)

    revenue_month = mrr + setup_fees_month
    margin = round(revenue_month - total_cost, 2)
    margin_pct = round(margin / revenue_month * 100, 1) if revenue_month > 0 else None

    # 3-month trend: clients that existed by each month's end and are active
    # now, with their current fee - an approximation (no historical snapshots
    # exist), labeled as such in the UI
    trend = []
    for months_back in (2, 1, 0):
        month_ref = now
        for _ in range(months_back):
            month_ref = month_ref.replace(day=1) - timedelta(days=1)
        month_end = month_ref if months_back else now
        month_clients = [c for c in active if (c.get("created_at") or "") <= month_end.isoformat()]
        trend.append({
            "month": month_ref.strftime("%Y-%m"),
            "clients": len(month_clients),
            "mrr": sum(fees.get(c["id"], {}).get("monthly_fee", 0) for c in month_clients),
        })

    # Naive linear projection from the trend - only if there's real growth data
    projection = None
    if len(trend) == 3 and trend[0]["mrr"] > 0:
        monthly_growth = (trend[2]["mrr"] - trend[0]["mrr"]) / 2
        projection = round(trend[2]["mrr"] + monthly_growth * 3)

    threshold = settings.get("low_margin_threshold_pct", 70)
    low_margin_clients = []
    for c in active:
        fee = fees.get(c["id"], {}).get("monthly_fee", 0)
        client_cost = cost_by_client.get(c["id"], 0)
        if fee > 0 and client_cost > 0:
            client_margin_pct = round((fee - client_cost) / fee * 100, 1)
            if client_margin_pct < threshold:
                low_margin_clients.append({
                    "client_id": c["id"], "name": c.get("name", ""),
                    "margin_pct": client_margin_pct, "cost": client_cost, "fee": fee,
                })

    return {
        "mrr": mrr,
        "active_clients": len(active),
        "internal_accounts": len(internal),
        "setup_fees_month": setup_fees_month,
        "new_clients_month": len(new_this_month),
        "cost_month": total_cost,
        "cost_by_category": cost_by_category,
        # Media tab download proxy traffic, in bytes (its ₪ rows are too small
        # to survive the 2-decimal rounding above)
        "drive_egress": _drive_egress(month_start),
        "margin_month": margin,
        "margin_pct": margin_pct,
        "trend": trend,
        "projection_mrr_3m": projection,
        # No churn tracking exists yet (nothing ever sets a churned status) -
        # honest null, UI shows "אין מעקב עדיין"
        "churn_month": None,
        "low_margin_clients": low_margin_clients,
        "low_margin_threshold_pct": threshold,
    }


def _hard_stops(client: dict) -> list:
    from core.client_deletion import hard_stops
    try:
        return hard_stops(client)
    except Exception:
        return ["unknown"]   # can't tell -> treat as protected (fail closed)


def list_clients_admin() -> list:
    clients = _db().table("clients").select("*").order("created_at", desc=True).execute().data or []
    fees = _fee_map()
    accounts = _db().table("client_accounts").select("client_id, platform, status").execute().data or []
    cost_rows = _costs_since(_month_start())

    platforms_by_client = {}
    for a in accounts:
        if a.get("status") == "active":
            platforms_by_client.setdefault(a["client_id"], []).append(a["platform"])

    cost_by_client = {}
    for r in cost_rows:
        if r.get("client_id") is not None:
            cost_by_client[r["client_id"]] = round(cost_by_client.get(r["client_id"], 0) + r.get("amount", 0), 2)

    activity_rows = (
        _db().table("client_activity")
        .select("client_id, created_at")
        .order("created_at", desc=True)
        .limit(1000)
        .execute()
        .data or []
    )
    last_activity = {}
    for row in activity_rows:
        last_activity.setdefault(row["client_id"], row["created_at"])

    result = []
    for c in clients:
        fee = fees.get(c["id"], {}).get("monthly_fee", 0)
        cost = cost_by_client.get(c["id"], 0)
        margin_pct = round((fee - cost) / fee * 100, 1) if fee > 0 and cost > 0 else None
        result.append({
            "id": c["id"],
            "name": c.get("name", ""),
            "email": c.get("email", ""),
            "phone": c.get("phone", ""),
            "address": c.get("address", ""),
            "package": c.get("package", ""),
            "status": c.get("status", ""),
            "billing_exempt": bool(c.get("billing_exempt")),
            # Internal / owner accounts: never deletable (core/client_deletion
            # .hard_stops — the same rule the delete endpoints enforce)
            "protected": bool(_hard_stops(c)),
            "has_password": bool(c.get("password_hash")),
            "google_linked": bool(c.get("google_sub")),
            "platforms": platforms_by_client.get(c["id"], []),
            "last_activity": last_activity.get(c["id"]),
            "monthly_fee": fee,
            "cost_month": cost,
            "margin_pct": margin_pct,
        })
    return result


def get_client_admin(client_id: int) -> dict:
    from agents.client_agent import get_client, get_accounts, get_activity

    client = get_client(client_id)
    if not client:
        return {}
    fees = _fee_map().get(client_id, {})

    next_billing = None
    if fees.get("subscription_id"):
        try:
            from core.paypal_service import get_subscription_status
            next_billing = get_subscription_status(fees["subscription_id"]).get("next_billing_time")
        except Exception as e:
            print(f"[admin_service] paypal status fetch failed for client {client_id}: {e}")

    cost_rows = [r for r in _costs_since(_month_start()) if r.get("client_id") == client_id]
    cost_by_category = {}
    for r in cost_rows:
        cost_by_category[r["category"]] = round(cost_by_category.get(r["category"], 0) + r.get("amount", 0), 2)
    total_cost = round(sum(r.get("amount", 0) for r in cost_rows), 2)

    fee = fees.get("monthly_fee", 0)
    google_account = next((a for a in get_accounts(client_id)
                           if a.get("platform") == "google_ads" and a.get("status") == "active"), {})

    # Stored snapshot only — never triggers an ad-API call, so opening a client
    # drawer can't burn the daily Google Ads operation cap.
    try:
        from core.lead_volume import get_client_volume
        lead_volume = get_client_volume(client_id)
    except Exception as e:
        print(f"[admin_service] lead volume lookup failed for client {client_id}: {e}")
        lead_volume = None

    from agents.client_agent import public_client
    return {
        "client": public_client(client),
        "lead_volume": lead_volume,
        "monthly_fee": fee,
        "setup_fee": fees.get("setup_fee", 0),
        "subscription_id": fees.get("subscription_id"),
        "next_billing": next_billing,
        "google_ads_customer_id": google_account.get("account_id"),
        "cost_month": total_cost,
        "cost_by_category": cost_by_category,
        "drive_egress": _drive_egress(_month_start(), client_id),
        "margin_month": round(fee - total_cost, 2) if fee > 0 else None,
        "margin_pct": round((fee - total_cost) / fee * 100, 1) if fee > 0 else None,
        "activity": get_activity(client_id, limit=20),
    }


def list_alerts(status: str = None, limit: int = 100) -> list:
    query = _db().table("alerts").select("*").order("created_at", desc=True).limit(limit)
    if status:
        query = query.eq("status", status)
    return query.execute().data or []


def resolve_alert(alert_id: int) -> dict:
    result = (
        _db().table("alerts")
        .update({"status": "resolved", "resolved_at": datetime.now(timezone.utc).isoformat()})
        .eq("id", alert_id)
        .execute()
    )
    return result.data[0] if result.data else {}


BULK_RESOLVE_MAX = 500


def resolve_alerts(alert_ids: list) -> dict:
    """Mark many alerts handled in ONE update. Only the given ids, and only
    those still open — so an alert that arrived after the admin's screen was
    rendered can never be swept up (its id was never shown), and an already
    resolved one keeps its original resolved_at. Dedup state is untouched:
    agents dedupe on their own activity rows, not on alert status."""
    ids = sorted({int(i) for i in (alert_ids or [])})[:BULK_RESOLVE_MAX]
    if not ids:
        return {"resolved": 0, "ids": []}
    result = (
        _db().table("alerts")
        .update({"status": "resolved", "resolved_at": datetime.now(timezone.utc).isoformat()})
        .in_("id", ids)
        .eq("status", "open")
        .execute()
    )
    done = sorted(r["id"] for r in (result.data or []) if "id" in r)
    return {"resolved": len(done), "ids": done}


def list_weekly_reports(limit: int = 20) -> list:
    return (
        _db().table("weekly_reports")
        .select("*")
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
        .data or []
    )


def get_settings() -> dict:
    rows = _db().table("app_settings").select("*").execute().data or []
    settings = dict(DEFAULT_SETTINGS)
    for row in rows:
        # Per-client rows (core/client_settings) share this table but are not
        # global settings — they have their own screen in the Control Room
        # (client_deletion: progress rows of a client deletion — same reason)
        # (gtm_token / gads_token: per-client token health — core/gtm_connection,
        # core/google_ads_health, core/tiktok_grant) (php_exposure: per-client PHP2Shell record)
        # (creative_tools: per-client key health + video provider — core/vendor_tools)
        # (drive_storage: where a client's files live — core/drive_storage)
        # (drive_usage: last Shared-Drive size status, for alert-on-change)
        if str(row["key"]).startswith(("client_settings:", "client_deletion:", "bulk_delete:",
                                       "gtm_token:", "gads_token:", "tiktok_grant:", "php_exposure:",
                                       "creative_tools:", "drive_storage:", "drive_usage:",
                                       "flag_override:", "operator_gate:", "operator_change:",
                                       "operator_task:", "operator_stop:",
                                       "operator_memory:", "operator_ideas:",
                                       "anthropic_credits:", "tiktok_upload:", "tiktok_upload_lock:",
                                       # drive_pull: Pull-from-Drive jobs; media_seen: the
                                       # Media tab's "new since your last visit" mark
                                       "drive_pull:", "drive_pull_lock:", "media_seen:",
                                       # the media library's shelves; answers owed to a client (core/no_wall)
                                       "audio_library:", "owed_answers:",
                                       # branding attempts + brand kit (core/branding)
                                       "branding:", "brand_kit:", "seo_report:", "seo_audit:", "seo_audit_pending:", "seo_audit_held:", "seo_research:", "seo_newsite:", "seo_newsite_dry:", "seo_cycle:", "serp_compare:", "client_services:", "content_plan:", "social_queue:", "post_drafts:", "slide_templates:", "drive_folders:", "drive_assets:", "drive_assets_lock:", "asset_feedback:", "brand_brief:", "governance:", "media_library:", "media_deletions:", "working_copies:", "pose_approvals:", "business_avatars:", "media_orders:", "google_page:", "target_inputs:", "conversion_measurement:", "search_reports:", "intake_reset:", "intake_sla", "domain_key:", "domain_file:", "domain_settings", "reported_sales:", "campaign_watch:",
                                       # voice: sessions, the measurement log, the vendor agent ids (core/voice_session)
                                       "voice_session:", "voice_log", "voice_agents",
                                       "avatar_photos:", "invite_resume:", "quarter_goals:", "manager_initiative:",
                                       "organic_plan:", "competitor_watch:", "production_progress:")):
            continue
        settings[row["key"]] = row["value"]
    return settings


def support_whatsapp_number() -> str:
    """The human rep's WhatsApp number (the admin-editable setting), falling
    back to the in-code default when app_settings can't be read — a client is
    never left with no way to reach a human. Shared by /api/client/support,
    the chat guard and the connection-help flow."""
    try:
        return str(get_settings().get("whatsapp_number") or "")
    except Exception as e:
        print(f"[admin_service] settings read failed ({e}) - using default WhatsApp number")
        return str(DEFAULT_SETTINGS.get("whatsapp_number") or "")


def display_phone(number: str) -> str:
    """972504493725 -> 050-449-3725 (how the dashboard shows it)."""
    digits = "".join(ch for ch in str(number or "") if ch.isdigit())
    if digits.startswith("972"):
        digits = "0" + digits[3:]
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return digits


def update_settings(changes: dict) -> dict:
    for key, value in changes.items():
        if key not in DEFAULT_SETTINGS:
            continue  # only known settings are writable
        _db().table("app_settings").upsert(
            {"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()},
            on_conflict="key",
        ).execute()
        _setting_cache.pop(key, None)
    return get_settings()


def get_pricing_reference() -> dict:
    """Read-only view over EVERY pricing number in the system, in one place
    for Johnny — pulled live from PRICING (onboarding_agent — what we charge)
    and THIRD_PARTY_PRICING (core/third_party_pricing.py — every vendor our
    pricing model depends on or discloses to clients), never copied. Nothing
    here is a second source of truth: if either source changes, this view
    changes with it by construction. Admin-only for now (session-gated) —
    deliberately not exposed client-facing; see the pricing-reference skill
    for why."""
    from agents.onboarding_agent import PRICING
    from core.third_party_pricing import THIRD_PARTY_PRICING

    p = PRICING
    return {
        "setup_fees_ils": {
            "standard_package": p["min_setup_fee"],
            "single_service_package": p["single_service_setup_fee"],
        },
        "platform_management_monthly_ils": p["platform_management_fees"],
        "monthly_management_minimum_ils": p["monthly_management_minimum"],
        "ad_spend_surcharge": {
            "threshold_ils": p["monthly_ad_spend_surcharge_threshold"],
            "pct_above_threshold": round(p["monthly_ad_spend_surcharge_pct"] * 100, 1),
        },
        "automation": p["automation"],
        "website": {
            "setup_range_ils": [p["website"]["setup_min"], p["website"]["setup_max"]],
            "min_profit_margin_pct": round(p["website"]["profit_margin"] * 100, 1),
            "new_site_hosting": p["website"]["new_site_hosting"],
        },
        "organic_seo_monthly_ils": p["organic_seo_monthly"],
        "avatar": p["avatar"],
        "raffle": p["raffle"],
        "min_monthly_budget_ils": p["min_budget"],
        "benefit_months": p["benefit_months"],
        # Every third-party vendor our pricing model depends on or discloses
        # to clients — dated/sourced reference prices, re-checked twice a
        # month by price_monitor_agent. NOT necessarily what any given
        # client actually pays (currency/discounts can differ).
        "third_party_vendors": THIRD_PARTY_PRICING,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
