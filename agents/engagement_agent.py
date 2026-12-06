"""uallak's proactive engagement engine — the shift from "answer when asked"
to "drive the relationship". Four jobs:

1. WEEKLY suggestions (run_weekly_engagement, Cloud Scheduler → /api/engagement/weekly):
   one LLM call per active client that combines three proactive angles —
   Israeli calendar preparation (core/israel_calendar.py, suggestions appear
   weeks BEFORE the chag, and "sensitive" dates advise toning ads down),
   trend/industry ideas from Claude's own confident knowledge (same
   knowledge-not-paid-tools reasoning as the sales chat's market_reality —
   ranges and professional judgment, never fabricated "viral right now"
   claims), and performance-grounded tweaks when the client has connected
   ad accounts. Results land as PENDING rows in client_suggestions — the
   dashboard's "ממתין לאישור שלך" area — plus a short push into the
   dashboard chat. Nothing executes without client approval.

2. The MORNING BRIEFING (run_morning_briefing → /api/engagement/morning,
   agents/morning_briefing.py): one short message a day in the manager's
   voice. It absorbed the old daily sales email (run_daily_engagement is
   retired and sends nothing).

3. URGENT notifications (notify_client_urgent): the WhatsApp SOS rung of the
   notification ladder (dashboard = ambient, email = important, WhatsApp =
   can't wait), used by the ads health scans when a campaign gets
   auto-paused. Falls back to a dashboard-chat message when WhatsApp is
   unconfigured/failed, and alerts the team on real send failures.

4. LOGIN MOMENTS (run_login_moment, called when the client opens the
   dashboard): the only REACTIVE job here — the other three are cron. Code
   evaluates the triggers (time of day, pending items on the client's side,
   what we delivered since last week, new leads, the weekly satisfaction ask)
   and only if something is genuinely worth saying does ONE LLM call write
   ONE message about it. Deduped to once per client per day. Deliberately NOT
   templated: this is a daily surface, and the f-string pushes elsewhere in
   this file would read as dead within a week here. Also owns the platform
   FEEDBACK store (store_feedback/list_feedback) — the answer to the weekly
   ask, and the one thing in this file addressed to us rather than to the
   client's market.

Suggestion lifecycle: pending → approved/rejected by the client in the
dashboard (see /api/client/suggestions endpoints). An approval alerts the
team — v1 fulfillment is human; agents pick approved work up as their
execution surfaces grow. Future client-facing AI avatars will reuse this
same suggestion/approval pipe — don't fold approval UX into chat replies.
"""
from core.alert_kinds import broken, business  # noqa: F401
from core import vendor_names
import json
import os
from datetime import datetime, timedelta, timezone

from supabase import create_client as _supabase_client

from core import israel_calendar
from core.agent_base import agent_alert, log_step, timed_step
from core.claude_json import (CHAT_TURN_EFFORT, CHAT_TURN_MAX_TOKENS, CHAT_TURN_MODEL, cached_system,
                               safe_claude_json_call)
from core.whatsapp_service import is_configured as whatsapp_configured, send_whatsapp

AGENT_NAME = "engagement_agent"

MAX_SUGGESTIONS_PER_RUN = 3
RECENT_TITLES_LIMIT = 10          # passed to the prompt to avoid repeats
VALID_SUGGESTION_KINDS = ("promotion", "content_idea", "campaign_tweak", "homework")

WEEKLY_SYSTEM = """You are the proactive marketing brain of uallak, an Israeli marketing agency,
generating this week's suggestions for ONE existing client. You receive their business context
(intro/answers, proposal summary, connected platforms), compact recent campaign metrics when
available, upcoming Israeli calendar events (each with days_until, kind, and a marketing angle),
and titles of suggestions already made recently.

Generate 2-3 NEW suggestions the client can approve or reject with one tap:
- CALENDAR: if an upcoming event is relevant to THIS business, one concrete preparation
  suggestion for it (specific promotion/content concept + why now). Events with kind
  "sensitive" are NOT promo opportunities — if one is imminent, suggest toning down or
  pausing scheduled promotional content around it instead.
- TREND: one idea from your own confident knowledge of this industry in Israel (formats,
  consumer behavior, platform habits). Professional judgment with approximations — NEVER
  fabricated statistics, and NEVER claims about what is viral "this week" (you cannot know).
- PERFORMANCE: only if metrics are present, one concrete tweak grounded strictly in the
  numbers given — cite them. Skip entirely if no metrics.

Rules: never repeat or trivially rephrase the recent titles. Every suggestion must be
something uallak can actually do for them (content, campaigns, site, promotions) — when
materials are needed, say the team will prepare drafts after approval. Hebrew only.
NEVER name a tool or vendor that runs behind our service (AI video, image or voice tools, SEO tools,
hosting, automation tools) — say what it does ("סרטון AI קצר", "כלי הווידאו"). The client's own
platforms (Google, YouTube, Facebook, Instagram, TikTok, WhatsApp) may be named.
HARD LIMITS: max 3 suggestions; title max 10 words; body 2-3 sentences.

Return JSON only:
{"suggestions": [{"kind": "promotion|content_idea|campaign_tweak|homework",
                  "title": "Hebrew", "body": "Hebrew",
                  "source": "holiday|trend|performance|general", "event_slug": ""}]}"""

# Created lazily — no DB client at import time (api_server imports every agent at startup)
_db_instance = None


def _db():
    global _db_instance
    if _db_instance is None:
        _db_instance = _supabase_client(
            os.environ["SUPABASE_URL"],
            os.environ["SUPABASE_SERVICE_KEY"],
        )
    return _db_instance


# ─── Suggestions store ────────────────────────────────────────────────────────

def get_suggestions(client_id: int, status: str = "pending", limit: int = 20) -> list:
    query = (_db().table("client_suggestions").select("*")
             .eq("client_id", client_id).order("created_at", desc=True).limit(limit))
    if status:
        query = query.eq("status", status)
    return query.execute().data or []


def decide_suggestion(client_id: int, suggestion_id: int, decision: str, background_tasks=None) -> dict:
    """Client taps approve/reject in the dashboard. Ownership-checked (the
    row must belong to the session's client) and only pending rows move.

    On approval, dispatches kind-specific AUTOMATIC fulfillment when a clean
    one exists (currently: media_plan -> media_agent generation/filming-kit,
    see _AUTO_FULFILL) via `background_tasks` (a starlette BackgroundTasks
    instance, duck-typed here so this module doesn't import fastapi —
    generation can take up to ~10 minutes and must never block the client's
    approve-tap request). Kinds with no clean 1:1 automatic mapping
    (promotion/content_idea/campaign_tweak/homework) still just alert the
    team for human fulfillment, same as before — a deliberate, flagged
    choice (see the engagement skill), not an oversight: those are
    open-ended ideas needing creative/business judgment, not a single
    deterministic function call."""
    if decision not in ("approved", "rejected"):
        return {"success": False, "error": "decision must be approved|rejected"}
    rows = (_db().table("client_suggestions").select("*")
            .eq("id", suggestion_id).eq("client_id", client_id)
            .eq("status", "pending").limit(1).execute().data)
    if not rows:
        return {"success": False, "error": "suggestion not found or already decided"}
    suggestion = rows[0]
    _db().table("client_suggestions").update(
        {"status": decision, "decided_at": datetime.now(timezone.utc).isoformat()}
    ).eq("id", suggestion_id).execute()

    from agents.client_agent import log_activity
    log_activity(client_id, AGENT_NAME, f"suggestion_{decision}",
                 {"suggestion_id": suggestion_id, "title": suggestion.get("title", "")}, {})
    if decision == "approved":
        outcome = _dispatch_approved(client_id, suggestion, background_tasks)
        agent_alert(AGENT_NAME, [business(f"client {client_id} APPROVED suggestion "
                                 f"'{suggestion.get('title', '')}' (#{suggestion_id}) — {outcome}")])
    return {"success": True, "id": suggestion_id, "status": decision}


# ─── Kind-specific automatic fulfillment (closes the approve→execute gap) ─────

def _fulfill_media_plan(client_id: int, suggestion: dict):
    """Runs in the BACKGROUND after a media_plan suggestion is approved —
    never inline in the client's approve-tap request (generation can take
    up to ~10 minutes; media_gen_service's polling). generate_image/
    generate_video/create_filming_kit already alert on their own expected
    failure paths — this only needs a safety net for anything that escapes
    them, since an exception in a background task has no other visibility
    to a human."""
    from agents.media_agent import create_filming_kit, generate_image, generate_video
    context = suggestion.get("context") or {}
    fmt = context.get("format", "image")
    platform = context.get("platform", "instagram")
    brief = f"{suggestion.get('title', '')} — {suggestion.get('body', '')}".strip(" —")
    try:
        if fmt == "self_filmed":
            create_filming_kit(client_id, suggestion.get("title", ""))
        elif fmt == "video":
            generate_video(client_id, brief, platform=platform)
        else:
            generate_image(client_id, brief, platform=platform)
    except Exception as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: automatic fulfillment of approved media "
                                 f"suggestion '{suggestion.get('title', '')}' crashed unexpectedly "
                                 f"({e}) — needs manual follow-up"])


# kind -> background handler. Only kinds with a clean, safe-to-run-unattended
# mapping onto an existing agent function belong here — see the docstring
# above and the engagement skill for why the other kinds are excluded.
_AUTO_FULFILL = {
    "media_plan": _fulfill_media_plan,
}


def _dispatch_approved(client_id: int, suggestion: dict, background_tasks) -> str:
    handler = _AUTO_FULFILL.get(suggestion.get("kind"))
    if not handler:
        return "action needed"  # unchanged v1 behavior for kinds with no automatic mapping
    if background_tasks is None:
        # Called from a context that can't run this safely in the background
        # (e.g. a future non-HTTP caller) - never block synchronously on a
        # ~10-minute generation call; leave it for manual follow-up instead.
        return "action needed (automatic fulfillment unavailable in this context)"
    background_tasks.add_task(handler, client_id, suggestion)
    return "approved — generation/preparation starting automatically in the background"


# ─── Weekly engagement run ────────────────────────────────────────────────────

def _client_context(client: dict, events: list) -> dict:
    """Everything the weekly prompt needs about one client, kept compact —
    response length is latency, but a bloated INPUT is cost for zero gain."""
    client_id = client["id"]
    # By client_id only, never an in-chat upgrade quote (core/lead_tracking.client_sales_lead)
    from core.lead_tracking import client_sales_lead
    lead, _how = client_sales_lead(client_id, columns="answers,proposal")
    answers = lead.get("answers") or {}
    proposal = lead.get("proposal") or {}

    connections = (_db().table("client_accounts").select("platform,status")
                   .eq("client_id", client_id).eq("status", "active").execute().data or [])
    platforms = sorted({c["platform"] for c in connections})

    performance = {}
    if "google_ads" in platforms:
        from agents.google_ads_agent import get_campaign_performance
        perf = get_campaign_performance(client_id)
        if perf.get("connected") and not perf.get("error"):
            performance["google_ads_last30d"] = perf.get("totals", {})
    if "meta_ads" in platforms:
        from agents.meta_ads_agent import get_campaign_performance
        perf = get_campaign_performance(client_id)
        if perf.get("connected") and not perf.get("error"):
            performance["meta_ads_last30d"] = perf.get("totals", {})

    recent_titles = [s.get("title", "") for s in
                     get_suggestions(client_id, status="", limit=RECENT_TITLES_LIMIT)]

    return {
        "business": {
            "name": client.get("name", ""),
            "package": client.get("package", ""),
            "intro": (answers.get("intro") or "")[:600],
            "main_goal": answers.get("main_goal", ""),
            "business_summary": proposal.get("business_summary", ""),
            "recommended_services":
                ((proposal.get("packages") or [{}])[0]).get("recommended_services", []),
        },
        "connected_platforms": platforms,
        "campaign_performance": performance,
        "upcoming_israel_events": events,
        "recent_suggestion_titles": recent_titles,
    }


def _generate_for_client(client: dict, events: list) -> int:
    """One client's weekly suggestions: LLM call → validated pending rows →
    chat push. Returns how many suggestions were stored."""
    client_id = client["id"]
    payload = _client_context(client, events)
    result = safe_claude_json_call(
        WEEKLY_SYSTEM, json.dumps(payload, ensure_ascii=False),
        max_tokens=900, client_id=client_id, cost_category="engagement_weekly")

    stored = []
    for s in (result.get("suggestions") or [])[:MAX_SUGGESTIONS_PER_RUN]:
        title, body = (s.get("title") or "").strip(), (s.get("body") or "").strip()
        if not title or not body:
            continue
        kind = s.get("kind") if s.get("kind") in VALID_SUGGESTION_KINDS else "content_idea"
        _db().table("client_suggestions").insert({
            "client_id": client_id,
            "kind": kind,
            "title": title,
            "body": body,
            "source": s.get("source", "general"),
            "context": {"event_slug": s.get("event_slug", "")},
            "status": "pending",
        }).execute()
        stored.append(title)

    if stored:
        from agents.client_agent import log_activity, log_communication
        log_activity(client_id, AGENT_NAME, "suggestions_added",
                     {"count": len(stored), "titles": stored}, {})
        # A client still in onboarding (connections + characterisation) sees only
        # the three first tasks: the ideas wait quietly, no chat line about them
        try:
            from core import home_focus
            if not home_focus.onboarding(client_id).get("done", True):
                return len(stored)
        except Exception as e:
            print(f"[{AGENT_NAME}] client {client_id}: onboarding state unknown ({type(e).__name__})")
        from core import vendor_names
        from core import client_language
        lang = client_language.of(client_id)
        bullets = vendor_names.scrub("\n".join(f"• {t}" for t in stored), lang)
        head, tail = _WEEKLY_IDEAS[lang]
        log_communication(client_id, "outbound", "dashboard_chat",
                          f"{head.replace('{n}', str(len(stored)))}\n{bullets}\n{tail}")
    return len(stored)


def run_weekly_engagement() -> dict:
    """Weekly pass over every active client. Designed for a Cloud Scheduler
    hit on /api/engagement/weekly. One client failing never kills the run."""
    from agents.client_agent import list_clients
    clients = list_clients("active")
    events = israel_calendar.upcoming_events()
    log_step(AGENT_NAME, "weekly_engagement",
             f"{len(clients)} active clients, {len(events)} calendar events in window")

    staleness = israel_calendar.horizon_warning()
    if staleness:
        agent_alert(AGENT_NAME, [staleness])

    summary = {"clients": len(clients), "suggestions_created": 0, "failures": 0}
    for client in clients:
        try:
            summary["suggestions_created"] += timed_step(
                AGENT_NAME, f"client_{client['id']}",
                lambda c=client: _generate_for_client(c, events))
        except Exception as e:  # includes ClaudeJSONError — one client never kills the run
            summary["failures"] += 1
            agent_alert(AGENT_NAME, [f"weekly suggestions failed for client {client['id']}: {e}"])
    log_step(AGENT_NAME, "weekly_engagement",
             f"done — {summary['suggestions_created']} suggestions, {summary['failures']} failures")
    return summary


# ─── Daily sales alerts ───────────────────────────────────────────────────────

def run_daily_engagement() -> dict:
    """RETIRED 2026-11-02: yesterday's conversions are now part of the ONE
    morning message (run_morning_briefing). The route stays so an old
    scheduler job that still fires (scripts/schedule_jobs.sh pauses it) sends
    nothing — a client never gets the sales email AND the briefing."""
    log_step(AGENT_NAME, "daily_engagement", "retired — folded into the morning briefing; nothing sent")
    return {"retired": True, "replaced_by": "/api/engagement/morning", "alerts_sent": 0}


# ─── The morning briefing (agents/morning_briefing.py) ───────────────────────

def run_morning_briefing(client_id: int) -> dict:
    """One client's morning briefing (agents/morning_briefing.run_for_client)."""
    from agents import morning_briefing
    return morning_briefing.run_for_client(client_id)


def run_morning_briefings() -> dict:
    """Every active client — the Cloud Scheduler job behind /api/engagement/morning."""
    from agents import morning_briefing
    return morning_briefing.run_all()


# ─── Urgent notifications (WhatsApp SOS rung) ─────────────────────────────────

def notify_client_urgent(client_id: int, message_he: str) -> dict:
    """SOS ladder: WhatsApp to the client's phone; always also drops the
    message into their dashboard chat (so it exists somewhere they'll see
    even if WhatsApp fails); alerts the team only when a CONFIGURED WhatsApp
    send fails (unconfigured = expected during rollout, log-only)."""
    from agents.client_agent import get_client, log_activity, log_communication

    client = get_client(client_id)
    # Signed by the manager the client chose (core/manager_identity), so the
    # notification comes from the same person as the chat
    from core import manager_identity
    message_he = f"{message_he}\n\n— {manager_identity.signoff(manager_identity.for_client(client or {}, 'he'), 'he')}"
    sent = send_whatsapp(client.get("phone", ""), message_he)
    try:
        log_communication(client_id, "outbound", "dashboard_chat", vendor_names.scrub_auto(message_he))
    except Exception as e:
        print(f"[engagement_agent] chat fallback failed for client {client_id}: {e}")
    if not sent and whatsapp_configured():
        agent_alert(AGENT_NAME, [f"URGENT WhatsApp to client {client_id} FAILED — "
                                 f"message: {message_he[:120]}"])
    # The FULL text (it is already in the client's chat): a failed send can be
    # re-sent exactly by the operator (core/operator_actions, 2026-11-01)
    log_activity(client_id, AGENT_NAME, "urgent_notification",
                 {"channel": "whatsapp", "sent": sent}, {"message": message_he, "full": True})
    return {"success": True, "whatsapp_sent": sent}


# ─── Login moments: proactive, LLM-WRITTEN, never templated (2026-08-02) ─────
# The fourth job. The three above are all SCHEDULED (cron hits an endpoint);
# this one is REACTIVE — it fires when the client actually shows up, which is
# the only moment we know they are reading.
#
# THE DESIGN RULE: triggers are evaluated in CODE (cheap DB reads, hard dedup),
# and only if something is genuinely worth saying does ONE LLM call write ONE
# message covering all of it. That split is deliberate:
# - Code decides WHETHER to speak, so an LLM can never invent a reason to.
# - The LLM decides HOW, so the message is specific to what actually happened
#   and does not become the same four sentences every morning. The existing
#   chat pushes in this file are f-string templates; those are one-off
#   notifications, this is a daily surface, and a daily template is how a
#   product starts to feel dead.
#
# Cost: at most one call per client per day (greeting dedup gates the whole
# thing), and zero calls when nothing is worth saying.

LOGIN_MOMENT_ACTION = "login_moment_sent"
FEEDBACK_ASK_ACTION = "feedback_asked"
FEEDBACK_ASK_INTERVAL_DAYS = 7

# Israel is the client base; the greeting must match THEIR clock, not the
# container's UTC. No pytz/zoneinfo dependency needed for a fixed offset
# question this coarse — and DST slippage of an hour cannot move "morning"
# into "evening".
ISRAEL_UTC_OFFSET_HOURS = 3


def _israel_hour() -> int:
    return (datetime.now(timezone.utc) + timedelta(hours=ISRAEL_UTC_OFFSET_HOURS)).hour


def _part_of_day() -> str:
    hour = _israel_hour()
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


def _acted_within(client_id: int, action_type: str, days: int) -> bool:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = (_db().table("client_activity").select("id")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", action_type)
            .gte("created_at", cutoff).limit(1).execute().data)
    return bool(rows)


def _collect_login_facts(client_id: int, since: str = None) -> dict:
    """What is TRUE right now and worth a mention. Pure reads, no LLM, no
    side effects — and every value here is something a row proves. `since`
    (the morning briefing's time on a day it was sent) narrows every list to
    what is NEW after it, so the login moment never repeats the briefing."""
    briefed = bool(since)
    since = since or (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    facts = {"part_of_day": _part_of_day()}

    # (2.2) Their side of the work: approved homework still open, and anything
    # still pending a decision. "Pending" is what we ask about directly.
    pending = [s for s in get_suggestions(client_id, status="pending", limit=10)
               if not briefed or (s.get("created_at") or "") > since]
    facts["pending_suggestions"] = [
        {"title": s.get("title", ""), "kind": s.get("kind", "")} for s in pending[:4]]
    approved_homework = (_db().table("client_suggestions")
                         .select("title,decided_at,kind")
                         .eq("client_id", client_id).eq("kind", "homework")
                         .eq("status", "approved")
                         .order("decided_at", desc=True).limit(3).execute().data or [])
    facts["homework_in_progress"] = [] if briefed else [h.get("title", "") for h in approved_homework]
    facts["briefing_sent_today"] = briefed

    # (2.6) Things WE delivered since they last looked — praise has to name the
    # actual item or it is noise.
    delivered = (_db().table("client_activity")
                 .select("agent_name,action_type,details,created_at")
                 .eq("client_id", client_id)
                 .in_("action_type", ["media_image_created", "media_video_created",
                                      "seo_article_generated", "landing_page_published",
                                      "media_plan_proposed"])
                 .gte("created_at", since)
                 .order("created_at", desc=True).limit(5).execute().data or [])
    facts["recently_delivered"] = [
        {"what": d.get("action_type", ""),
         "detail": (d.get("details") or {}).get("title")
                   or (d.get("details") or {}).get("topic")
                   or (d.get("details") or {}).get("brief", "")[:80]}
        for d in delivered]

    # (2.3) New leads since a week ago, with whatever attribution we honestly
    # have. NOTE: client_leads.source is a CHANNEL (form/phone/whatsapp), not
    # organic-vs-paid — the utm/gclid capture that would make that distinction
    # real is not built yet, so the prompt is told not to claim a traffic
    # source. Congratulating on the lead itself is still true.
    leads = (_db().table("client_leads").select("name,source,source_detail,status,created_at")
             .eq("client_id", client_id).gte("created_at", since)
             .order("created_at", desc=True).limit(10).execute().data or [])
    facts["new_leads_this_week"] = len(leads)
    facts["new_won_this_week"] = sum(1 for row in leads if row.get("status") == "won")
    facts["lead_channels"] = sorted({row.get("source", "") for row in leads if row.get("source")})

    # (2.4) Weekly satisfaction check-in, at most once a week
    facts["ask_for_feedback"] = not _acted_within(client_id, FEEDBACK_ASK_ACTION,
                                                  FEEDBACK_ASK_INTERVAL_DAYS)

    # (2.5) Site visitors yesterday from their own Google Analytics (round 2,
    # ANALYTICS_ENABLED, off). The direction is computed in code
    # (site_traffic.compare) and present only when both days have data —
    # the model states it as given, never computes one.
    facts["site_traffic"] = None
    from core.round2_flags import analytics_enabled
    if analytics_enabled():
        try:
            from core import site_traffic
            facts["site_traffic"] = site_traffic.briefing_fact(site_traffic.traffic(client_id))
        except Exception as e:
            print(f"[{AGENT_NAME}] site traffic fact failed for client {client_id}: {type(e).__name__}")
    return facts


LOGIN_MOMENT_SYSTEM = """You are {manager_name}, the client's account manager on the uallak team (the
person they chose), greeting an existing client who has just opened their dashboard. Write ONE short message that feels like a person who actually looked
at their account before speaking — not a daily template.

You receive FACTS about what is genuinely true right now. Rules about them:
- Mention only what is in the facts. Never invent results, numbers, traffic sources, or
  work that isn't listed. If a fact list is empty, it did not happen.
- Greet for the given part_of_day, naturally — not "Good morning!" as a header.
- If `pending_suggestions` is non-empty, ASK DIRECTLY whether they've managed to prepare or
  decide on it, naming the specific item. Don't just list it.
- If `recently_delivered` is non-empty, acknowledge the SPECIFIC thing by name. "Well done"
  with nothing attached is worse than saying nothing.
- If `new_leads_this_week` > 0, be pleased about it and say the number. You may name the
  CHANNEL (`lead_channels`) but you must NOT say whether traffic was organic or paid — we
  do not measure that yet, and guessing would be a lie about their marketing.
- If `site_traffic` is present, you may say how many people visited their site yesterday
  (`visitors_yesterday`). Mention up/down ONLY if `direction` is present, exactly as given,
  compared with the same day last week; quote `change_pct` only if it is not null. Never
  compute, round or infer a trend yourself, and never call it organic or paid.
- If `ask_for_feedback` is true, close by asking — warmly, once — whether they're happy with
  the platform so far and whether there's anything to pass to the team that builds it.
- If nothing above applies, a short warm greeting that offers help is the whole message.
- If `briefing_sent_today` is true, you already wrote to them this morning: do NOT greet again
  and do NOT repeat anything — the facts list only what is NEW since that message. Open with it
  directly ("ועוד דבר מאז הבוקר" in spirit, in your own words).

TONE: one human on the client's team, mid-relationship. Never an AI or a bot. Never
enthusiastic beyond what the facts support.

{manager_voice}

LANGUAGE: {language_rule}

HARD LIMITS: max 4 sentences total. At most ONE question. No bullet lists. No emoji spam —
one, at most, and only if it fits.

Return JSON only:
{{"message": "the message", "asked_for_feedback": false}}"""


def _seen_now(client_id: int) -> dict:
    """What the system sees in the account now (core/state_claims): the only source for "running" / "live"."""
    from core import state_claims
    return state_claims.seen(client_id)


def run_login_moment(client_id: int, language: str = None) -> dict:
    """Called when a client opens their dashboard. Returns
    {"message": str, "sent": bool} — empty message means nothing was worth
    saying, which is a normal and frequent outcome.

    Deduped to ONCE PER DAY per client: a client who reloads the dashboard six
    times gets greeted once. That dedup is also what caps the LLM spend.
    """
    from core import client_language as _cl
    language = _cl.resolve(client_id, language)   # the CLIENT's language, never a fixed "he"
    if _acted_within(client_id, LOGIN_MOMENT_ACTION, 1):
        return {"success": True, "message": "", "sent": False, "reason": "already_greeted_today"}

    # The morning briefing already greeted today and named what was waiting:
    # only what is NEW since it may be said, and nothing at all if nothing is
    from agents import morning_briefing
    briefing = morning_briefing.briefing_today(client_id)
    try:
        facts = _collect_login_facts(client_id, since=briefing.get("posted_at") if briefing else None)
    except Exception as e:
        # A greeting is a nicety; never let it break a dashboard load.
        print(f"[{AGENT_NAME}] login facts failed for client {client_id}: {e}")
        return {"success": False, "message": "", "sent": False}
    if briefing and not (facts["pending_suggestions"] or facts["recently_delivered"]
                         or facts["new_leads_this_week"]):
        return {"success": True, "message": "", "sent": False, "reason": "briefing_covered_today"}

    from agents.client_agent import get_client, log_activity, log_communication
    from agents.onboarding_agent import LANGUAGE_RULE

    client = get_client(client_id) or {}
    # The manager the client chose (core/manager_identity) — the only
    # per-client part of who is greeting; the rules below are the same for all
    from core import manager_identity
    manager = manager_identity.for_client(client, language)
    manager_name = f"{manager['names']['en']} ({manager['names']['he']} in Hebrew, {manager['gender']})"
    from core import state_claims
    seen = _seen_now(client_id)
    payload = {"client_name": client.get("name", ""), "ui_language": language,
               "your_name": manager["name"], "seen_now": state_claims.block(seen), **facts}
    try:
        result = timed_step(
            AGENT_NAME, "login_moment_llm",
            lambda: safe_claude_json_call(
                cached_system(LOGIN_MOMENT_SYSTEM.format(language_rule=LANGUAGE_RULE, manager_name=manager_name,
                                                         manager_voice=manager_identity.MANAGER_VOICE)
                              + state_claims.RULE),
                json.dumps(payload, ensure_ascii=False),
                max_tokens=CHAT_TURN_MAX_TOKENS, model=CHAT_TURN_MODEL, effort=CHAT_TURN_EFFORT,
                client_id=client_id, cost_category="engagement_login"))
    except Exception as e:  # includes ClaudeJSONError
        print(f"[{AGENT_NAME}] login moment generation failed for client {client_id}: {e}")
        return {"success": False, "message": "", "sent": False}

    # A greeting that says a campaign runs or the site is live with nothing seen behind it loses that sentence
    message, removed = state_claims.guard((result.get("message") or "").strip(), seen)
    state_claims.report(client_id, "login_moment", removed)
    if not message:
        return {"success": True, "message": "", "sent": False}

    log_communication(client_id, "outbound", "dashboard_chat", vendor_names.scrub_auto(message))
    log_activity(client_id, AGENT_NAME, LOGIN_MOMENT_ACTION,
                 {"part_of_day": facts["part_of_day"],
                  "pending": len(facts["pending_suggestions"]),
                  "delivered": len(facts["recently_delivered"]),
                  "new_leads": facts["new_leads_this_week"]}, {})
    if result.get("asked_for_feedback") and facts["ask_for_feedback"]:
        # Recorded separately so the weekly cadence is driven by when we
        # actually ASKED, not by when we happened to greet.
        log_activity(client_id, AGENT_NAME, FEEDBACK_ASK_ACTION, {}, {})
    log_step(AGENT_NAME, "login_moment",
             f"client {client_id}: greeted ({facts['part_of_day']})")
    return {"success": True, "message": message, "sent": True,
            "asked_for_feedback": bool(result.get("asked_for_feedback"))}


# ─── Feature announcements: the SECOND login trigger (2026-08-08) ────────────
# Same design rule as run_login_moment above — code decides whether to speak,
# the LLM decides how — but three things differ, and each difference is the
# reason this is its own function rather than another fact in
# _collect_login_facts:
#
# 1. DEDUP IS PER ANNOUNCEMENT, FOREVER, not per day. A shipped feature is
#    announced once; "already greeted today" is the wrong gate entirely.
# 2. IT IS TARGETED. core/feature_catalog decides relevance from the client's
#    package and live connections, so a client with no YouTube add-on never
#    hears about a YouTube feature.
# 3. IT GOES TO THE OWNING PERSONA'S THREAD, not the concierge's. The daily
#    greeting is always the concierge; an announcement about the site should
#    arrive from אורי, in אורי's chat window, which means a different channel
#    (support_agent.persona_channel).
#
# Cost: at most one call per client per announcement, and zero when nothing is
# live or nothing is relevant — which is the normal state.

FEATURE_ANNOUNCEMENT_SYSTEM = """You are {persona_name}, a specialist on the uallak team,
telling an EXISTING client about something new we have just added to the platform. They are
already paying and already using the product — this is not an introduction.

You receive: what the feature is, a note from the team about what shipped, and what this
client's account looks like. Write ONE short message.

Rules:
- Say what it is and what it means FOR THEM specifically. A generic release note is worse
  than saying nothing.
- Tell them where to find it, using the location given. If the feature's access note says
  they must talk to the team first, say that — never tell them to go and connect or enable
  it themselves.
- Never invent capabilities, numbers, dates, or results. Everything you may claim is in the
  facts you were given.
- Do not apologise for it not existing before, and do not oversell. One new thing, plainly.
- No greeting boilerplate — they may have already been greeted today by the concierge.

TONE: {persona_voice} You are a person on their team, never an AI or a bot.

LANGUAGE: {language_rule}

HARD LIMITS: max 3 sentences. At most one question, and only if it is genuinely useful.
No bullet lists. At most one emoji.

Return JSON only: {{"message": "the message"}}"""


def run_feature_announcement(client_id: int, language: str = None) -> dict:
    """Deliver at most ONE pending feature announcement to this client.

    Returns {"message", "sent", "persona"} — an empty message is the normal,
    frequent outcome (nothing live, nothing relevant, or already told).
    Never raises: an announcement is a nicety and must not break a dashboard
    load, exactly like the login moment.
    """
    from core import client_language as _cl
    language = _cl.resolve(client_id, language)   # the CLIENT's language, never a fixed "he"
    from core import feature_announcements
    from core.feature_catalog import ACCESS_NOTE_HE, feature

    try:
        announcement = feature_announcements.next_for_client(client_id)
    except Exception as e:
        print(f"[{AGENT_NAME}] announcement lookup failed for client {client_id}: {e}")
        return {"success": False, "message": "", "sent": False}
    if not announcement:
        return {"success": True, "message": "", "sent": False, "reason": "nothing_pending"}

    entry = feature(announcement.get("feature_key", ""))
    persona_id = entry.get("persona", "general")

    from agents.client_agent import get_client, log_communication
    from agents.onboarding_agent import LANGUAGE_RULE
    from agents.support_agent import PERSONAS, persona_channel

    client = get_client(client_id) or {}
    persona = PERSONAS.get(persona_id) or {}
    if persona_id == "general":
        # The concierge's announcement comes from the manager the client chose
        from core import manager_identity
        manager = manager_identity.for_client(client, language)
        persona = {"name": manager["name"], "voice": manager_identity.MANAGER_VOICE}
    payload = {
        "client_name": client.get("name", ""),
        "ui_language": language,
        "feature_name": entry.get("name_he", ""),
        "what_it_does": entry.get("what_he", ""),
        "where_to_find_it": entry.get("where_he", ""),
        "how_they_get_it": ACCESS_NOTE_HE.get(entry.get("access", ""), ""),
        "team_note": announcement.get("note", ""),
        "title": announcement.get("title", ""),
    }
    # The fourth message we write unprompted (core/state_claims): what is live is seen by code, never composed
    from core import state_claims
    seen = _seen_now(client_id)
    payload["seen_now"] = state_claims.block(seen)
    system = cached_system(FEATURE_ANNOUNCEMENT_SYSTEM.format(
        persona_name=persona.get("name", "uallak"),
        persona_voice=persona.get("voice", "Warm, direct, practical."),
        language_rule=LANGUAGE_RULE,
    ) + state_claims.RULE)
    try:
        result = timed_step(
            AGENT_NAME, "feature_announcement_llm",
            lambda: safe_claude_json_call(system, json.dumps(payload, ensure_ascii=False),
                                          max_tokens=CHAT_TURN_MAX_TOKENS, model=CHAT_TURN_MODEL,
                                          effort=CHAT_TURN_EFFORT, client_id=client_id,
                                          cost_category="engagement_login"))
    except Exception as e:  # includes ClaudeJSONError
        # NOT marked as sent — a failed write must leave the announcement
        # pending so the next login retries it.
        print(f"[{AGENT_NAME}] announcement generation failed for client {client_id}: {e}")
        return {"success": False, "message": "", "sent": False}

    message, removed = state_claims.guard((result.get("message") or "").strip(), seen)
    state_claims.report(client_id, "feature_announcement", removed)
    if not message:
        # nothing left to say (or nothing written): not sent, so it stays pending for the next login
        return {"success": True, "message": "", "sent": False}

    # Into the OWNING persona's thread, so it shows up as an unread dot on that
    # specialist rather than in the concierge's window.
    log_communication(client_id, "outbound", persona_channel(persona_id), vendor_names.scrub_auto(message))
    feature_announcements.mark_sent(client_id, announcement)
    log_step(AGENT_NAME, "feature_announcement",
             f"client {client_id}: #{announcement.get('id')} "
             f"({announcement.get('feature_key')}) via {persona_id}")
    return {"success": True, "message": message, "sent": True, "persona": persona_id,
            "announcement_id": announcement.get("id")}


# ─── Client feedback on uallak itself (the weekly ask's answer) ──────────────

def store_feedback(client_id: int, message: str, rating=None,
                   source: str = "weekly_checkin") -> dict:
    """Persist what the client said about the PLATFORM (not their business).
    Johnny reads these; see migrations/2026-08-02-client-feedback.sql for why
    this is the one thing here that earns its own table."""
    text = (message or "").strip()[:4000]
    if not text and rating is None:
        return {"success": False, "error": "empty feedback"}
    try:
        row = _db().table("client_feedback").insert({
            "client_id": client_id,
            "rating": int(rating) if str(rating).strip().isdigit() else None,
            "message": text,
            "source": source,
        }).execute()
    except Exception as e:
        # Before the migration runs this is the expected path — the ASK still
        # happened, so losing the answer silently would be the worst outcome.
        agent_alert(AGENT_NAME, [f"client {client_id}: could not STORE platform feedback "
                                 f"({e}). The client's words were: {text[:400]}"])
        return {"success": False, "error": str(e)}

    from agents.client_agent import log_activity
    log_activity(client_id, AGENT_NAME, "feedback_received",
                 {"rating": rating, "chars": len(text)}, {})
    agent_alert(AGENT_NAME, [business(f"client {client_id} left platform feedback"
                             f"{f' (rating {rating}/5)' if rating else ''}: {text[:300]}")])
    return {"success": True, "id": (row.data or [{}])[0].get("id")}


def list_feedback(limit: int = 100, only_unreviewed: bool = False, client_id: int = None) -> list:
    """Johnny's review list, newest first. client_id narrows it to one client
    (the Control Room's per-client view)."""
    query = (_db().table("client_feedback").select("*")
             .order("created_at", desc=True).limit(limit))
    if only_unreviewed:
        query = query.eq("reviewed", False)
    if client_id is not None:
        query = query.eq("client_id", client_id)
    return query.execute().data or []


def mark_feedback_reviewed(feedback_id: int) -> dict:
    result = (_db().table("client_feedback").update({"reviewed": True})
              .eq("id", feedback_id).execute())
    return {"success": bool(result.data)}


PAYMENT_FAILURE_MESSAGE = {
    "he": "⚠️ עדכון חשוב מ-uallak: ניסיון החיוב האחרון לא עבר (כרטיס או חשבון PayPal). כדי שהשירות ימשיך לרוץ בלי "
          "הפרעה, כדאי לבדוק את אמצעי התשלום - ואם צריך עזרה, אנחנו זמינים בצ'אט בדשבורד.",
    "en": "⚠️ Important update from uallak: the last charge did not go through (card or PayPal account). To keep the "
          "service running without interruption, please check your payment method - and if you need help, we're in the "
          "chat on your dashboard.",
    "fr": "⚠️ Information importante de uallak : le dernier prélèvement n'est pas passé (carte ou compte PayPal). Pour que "
          "le service continue sans interruption, vérifiez votre moyen de paiement - besoin d'aide ? Nous sommes dans le "
          "chat de votre tableau de bord.",
    "ar": "⚠️ تحديث مهم من uallak: لم تنجح محاولة الدفع الأخيرة (بطاقة أو حساب PayPal). لكي تستمر الخدمة دون انقطاع، "
          "يُرجى التحقق من وسيلة الدفع - وإن احتجتم مساعدة، نحن متاحون في الدردشة في لوحة التحكم.",
    "ru": "⚠️ Важное сообщение от uallak: последнее списание не прошло (карта или аккаунт PayPal). Чтобы сервис работал "
          "без перерывов, проверьте способ оплаты - если нужна помощь, мы в чате в вашем кабинете.",
}
PAYMENT_FAILURE_MESSAGE_HE = PAYMENT_FAILURE_MESSAGE["he"]
_WEEKLY_IDEAS = {
    "he": ("הכנו לך {n} הצעות חדשות לשבוע הקרוב 🎯", 'אפשר לאשר או לדחות כל אחת באזור "ממתין לאישור שלך" בדשבורד.'),
    "en": ("We've prepared {n} new ideas for the coming week 🎯", 'You can approve or decline each one under "Waiting for your approval" on your dashboard.'),
    "fr": ("Nous avons préparé {n} nouvelles idées pour la semaine 🎯", "Vous pouvez valider ou refuser chacune dans « En attente de votre validation » sur votre tableau de bord."),
    "ar": ("جهّزنا لك {n} اقتراحات جديدة للأسبوع القادم 🎯", 'يمكنك الموافقة على كل منها أو رفضه في قسم "بانتظار موافقتك" في لوحة التحكم.'),
    "ru": ("Мы подготовили {n} новых идей на неделю 🎯", "Каждую можно одобрить или отклонить в разделе «Ждёт вашего подтверждения» в кабинете."),
}


def notify_payment_failure(client_id: int, event_type: str) -> dict:
    """Failed purchase/checkout charge (PayPal webhook: payment failed /
    denied / subscription suspended) — a lost-sale moment, so it rides the
    SOS rung. Deduped per calendar day because PayPal retries failed charges
    and each retry fires the webhook again.

    Today this covers the only checkout in the system (uallak's own PayPal
    flow). When client-webshop e-commerce integration exists (WooCommerce —
    deferred), its failed-checkout events must call THIS function, not grow
    a parallel notification path."""
    from agents.client_agent import log_activity

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = (_db().table("client_activity").select("id")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", "payment_failure_notified")
            .eq("details->>date", today).limit(1).execute().data)
    if rows:
        return {"success": True, "skipped": "already notified today"}

    # The team hears about it too — a failing charge often ends in churn
    agent_alert(AGENT_NAME, [business(f"client {client_id}: PayPal payment failure "
                             f"({event_type}) — lost-sale moment, follow up")])
    from core import client_language
    result = notify_client_urgent(client_id, PAYMENT_FAILURE_MESSAGE[client_language.of(client_id)])
    log_activity(client_id, AGENT_NAME, "payment_failure_notified",
                 {"date": today, "event_type": event_type}, {})
    return result
