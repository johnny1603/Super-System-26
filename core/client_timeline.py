"""ONE client's activity, as one timeline (the owner, 2026-12-08). Admin only: the Control Room's "פעילות" tab and
the history inside each subject tab of the same client page.

    client_timeline.build(27, days=30) -> {"events": [...], "counts": {...}, "gaps": [...], "since": iso}

READ ONLY, NO NEW STORE. Every event is read from where it already lives - a parallel tracker would drift from the
truth without anyone seeing it (the same rule as core/client_journey):

  client_activity          what the agents and the client did (a label table below turns each type into words)
  agent_actions            approvals asked for and what came of them: approved / declined / expired / abandoned
  work_requests            what one agent asked another for, and every problem passed to איציק with its state
                           (open = queued, being worked, closed) and how long it took (core/technical_escalation)
  alerts                   faults that name the client (control_room.alerts_for_client)
  social_queue             what was produced for social, what the client approved, rejected, what went out
  client_costs             spend worth noticing: one row at or over `activity_spend_notice_usd`, or a paid call
                           that produced nothing (`details.failed`, e.g. a voice call that died on our side)

Each event: {id, at, kind, subject, agent, text, status, took_seconds, link, attention, why, detail}.
  kind     work | fault | approval | deliverable | client | connection | spend | request
  subject  organic | paid | social | media | website | landing | branding | billing | account | system
  attention + why: "needs attention" - open longer than it should, failed, or waiting on the owner.
Each source degrades on its own: one that cannot be read is named in `gaps`, never shown as "nothing happened".
"""
import re
from datetime import datetime, timedelta, timezone

SERVICE_NAME = "client_timeline"
DAYS_DEFAULT = 30
DAYS_MAX = 180
EVENTS_MAX = 800
SPEND_SETTING = "activity_spend_notice_usd"
SPEND_DEFAULT_USD = 0.5
# how long is "longer than it should" (hours)
ESCALATION_OPEN_HOURS = 6         # a problem with איציק not closed
ALERT_OPEN_HOURS = 24             # an alert nobody resolved
OWNER_WAIT_HOURS = 12             # a card waiting for the owner (approver admin)
CLIENT_WAIT_HOURS = 72            # a card waiting for the client
REQUEST_WAIT_HOURS = 6            # a work request still waiting

KINDS = ("work", "fault", "approval", "deliverable", "client", "connection", "spend", "request")
SUBJECTS = ("organic", "paid", "social", "media", "website", "landing", "branding", "billing", "account", "system")

AGENT_HE = {"johnny": "ג'וני", "yoav": "יואב", "maya": "מאיה", "uri": "אורי", "lior": "ליאור", "itzik": "איציק",
            "client": "הלקוח", "owner": "אתה", "system": "המערכת"}

# client_activity.agent_name -> who (the team's names; modules are never shown)
_AGENT_OF_MODULE = (
    (("google_ads", "keyword", "search_report", "campaign_verdict", "budget_agent"), "yoav"),
    (("meta_ads", "meta_content", "tiktok", "youtube", "content_team", "social", "engagement_social"), "maya"),
    (("seo", "website", "landing", "wordpress", "store", "gtm", "site_", "organic"), "uri"),
    (("media", "avatar", "brand", "production", "agent_characters", "business_avatars", "poses", "drive"), "lior"),
    (("operator", "itzik", "technical"), "itzik"),
    (("support", "engagement", "interview", "manager", "concierge", "morning", "quarter_goals", "governance",
      "client_agent", "export", "ownership"), "johnny"),
    (("paypal", "billing", "invoice", "admin_service", "client_auth", "operating_costs", "lead_volume"), "system"),
    (("client", "dashboard"), "client"),
)


def agent_of_module(name: str) -> str:
    name = str(name or "").lower()
    if name in AGENT_HE:
        return name
    for words, who in _AGENT_OF_MODULE:
        if any(w in name for w in words):
            return who
    return "system"


# A word in a type / action name -> its subject. ORDER MATTERS: the more specific first.
_SUBJECT_WORDS = (
    ("landing", "landing"),
    (("brand", "typeface", "font", "logo", "never_say"), "branding"),
    (("google_ads", "meta_ads", "ads_", "_ads", "campaign", "media_order", "conversion", "search_term", "budget",
      "phrase_flag", "google_phrase", "keyword_lever"), "paid"),
    (("seo", "organic", "article", "rank", "search_console", "search_position", "phrase", "keyword"), "organic"),
    (("social", "post", "content_plan", "content_published", "tiktok", "youtube", "instagram", "meta_content",
      "comment", "page_guide", "channel_guide", "design", "content_inbox", "suggestion"), "social"),
    (("media", "image", "video", "avatar", "pose", "voice", "music", "audio", "sound", "drive", "character",
      "trend_examples"), "media"),
    (("website", "wordpress", "site", "gtm", "tag_manager", "store", "lead_form", "php"), "website"),
    (("invoice", "payment", "subscription", "upgrade", "addon", "credit", "billing", "refund"), "billing"),
    (("operator", "technical", "alert", "fault", "deploy"), "system"),
)


def subject_of(name: str) -> str:
    name = str(name or "").lower()
    for words, subject in _SUBJECT_WORDS:
        words = (words,) if isinstance(words, str) else words
        if any(w in name for w in words):
            return subject
    return "account"


# client_activity.action_type -> (words, kind). The words are what the owner reads; a type not here is shown as
# "a step not described yet" (never its code name) and tests/test_client_timeline.py fails on a type logged in code
# with no line here.
ACTIVITY = {
    "account_closed": ("החשבון נסגר", "client"),
    "account_connected": ("חובר חשבון", "connection"),
    "account_created_by_admin": ("נפתח חשבון ידנית מהניהול", "work"),
    "account_disconnected": ("נותק חשבון", "connection"),
    "addon_activated": ("הופעלה תוספת לחבילה", "client"),
    "ads_goal_checkpoint": ("בדיקת התקדמות מול יעד הקמפיינים", "work"),
    "ads_goal_not_set": ("יעד הקמפיינים עוד לא נקבע", "work"),
    "ads_goal_set": ("נקבע יעד לקמפיינים", "work"),
    "ads_issue_detected": ("זוהתה בעיה בחשבון הפרסום", "fault"),
    "ads_optimization": ("שיפור בקמפיין", "work"),
    "article_draft_from_chat": ("נכתבה טיוטת מאמר מבקשה בצ'אט", "deliverable"),
    "article_draft_revised": ("טיוטת מאמר תוקנה", "deliverable"),
    "avatar_created": ("נוצרה דמות לעסק", "deliverable"),
    "avatar_removed": ("הוסרה דמות של העסק", "client"),
    "avatar_video_created": ("הופק סרטון מגיש", "deliverable"),
    "brand_brief_approved": ("הלקוח אישר את תדריך המותג", "client"),
    "brand_colors_set": ("הלקוח קבע צבעי מותג", "client"),
    "brand_file_deleted": ("הלקוח מחק קובץ מותג", "client"),
    "brand_file_uploaded": ("הלקוח העלה קובץ מותג", "client"),
    "brand_font_deleted": ("הלקוח מחק גופן", "client"),
    "brand_font_rights_confirmed": ("הלקוח אישר זכויות שימוש בגופן", "client"),
    "brand_font_uploaded": ("הלקוח העלה גופן", "client"),
    "brand_never_say_set": ("הלקוח קבע מה אסור לומר עליו", "client"),
    "brand_package_question": ("הלקוח שאל על חבילת המיתוג", "client"),
    "brand_package_sample_requested": ("הלקוח ביקש הדמיה מחבילת המיתוג", "client"),
    "brand_typefaces_approved": ("הלקוח אישר את הגופנים שהוצעו", "client"),
    "brand_typefaces_other_asked": ("הלקוח ביקש גופנים אחרים", "client"),
    "budget_deviation_flagged": ("סטייה מהתקציב", "fault"),
    "budget_snapshot_recorded": ("נרשמה תמונת תקציב", "work"),
    "campaign_created": ("נוצר קמפיין (מושהה)", "deliverable"),
    "channel_guide_sent": ("נשלח מדריך לערוץ", "deliverable"),
    "comment_replied": ("נענתה תגובה ברשת", "work"),
    "content_inbox_surfaced": ("הוצגו ללקוח תגובות שמחכות למענה", "work"),
    "content_published": ("תוכן פורסם", "deliverable"),
    "design_without_character": ("עיצוב הופק בלי הדמות", "fault"),
    "export_all_downloaded": ("הלקוח הוריד את כל הנתונים שלו", "client"),
    "export_google_doc_created": ("נוצר מסמך ייצוא", "deliverable"),
    "feedback_received": ("הלקוח השאיר משוב", "client"),
    "google_ads_campaign_drafted": ("נכתבה טיוטת קמפיין בגוגל", "deliverable"),
    "google_ads_staff_access_consent": ("הלקוח אישר גישת צוות לחשבון הפרסום", "client"),
    "google_phrase_flagged": ("הלקוח סימן ביטוי לבדיקה", "client"),
    "gtm_api_connected": ("חובר Tag Manager", "connection"),
    "gtm_container_selected": ("נבחרה מכולת Tag Manager", "connection"),
    "invoice_cancelled": ("חשבונית בוטלה", "work"),
    "invoice_failed": ("חשבונית נכשלה", "fault"),
    "invoice_paid": ("חשבונית שולמה", "work"),
    "invoice_sent": ("נשלחה חשבונית", "work"),
    "invoice_unpaid_flagged": ("חשבונית לא שולמה", "fault"),
    "landing_generation": ("עוצב דף נחיתה", "deliverable"),
    "landing_page_deleted": ("דף נחיתה נמחק", "client"),
    "lead_tier_crossed": ("הלקוח עבר מדרגת נפח לידים", "work"),
    "manager_changed": ("הוחלף מנהל הלקוח", "work"),
    "media_folder_created": ("נפתחה תיקיית מדיה", "work"),
    "media_image_created": ("הופקה תמונה", "deliverable"),
    "media_plan_proposed": ("הוצעה תוכנית מדיה", "deliverable"),
    "media_trend_examples_sent": ("נשלחו ללקוח דוגמאות מהתחום", "deliverable"),
    "meta_ads_campaign_drafted": ("נכתבה טיוטת קמפיין במטא", "deliverable"),
    "offboarding_kit_created": ("הוכנה ערכת יציאה", "deliverable"),
    "page_guide_sent": ("נשלח מדריך לעמוד", "deliverable"),
    "payment_confirmed": ("תשלום אושר", "work"),
    "payment_failure_notified": ("הלקוח קיבל הודעה על תשלום שנכשל", "fault"),
    "poses_decided": ("הלקוח החליט על תנוחות של דמות", "client"),
    "poses_requested": ("הלקוח ביקש תנוחות חדשות", "client"),
    "seo_article_generated": ("נכתב מאמר", "deliverable"),
    "seo_research_completed": ("הושלם מחקר שוק", "deliverable"),
    "store_connected_by_admin": ("החנות חוברה מהניהול", "connection"),
    "store_connected_one_click": ("הלקוח חיבר את החנות", "connection"),
    "subscription_cancelled": ("המנוי בוטל", "client"),
    "subscription_created": ("נפתח מנוי", "client"),
    "suggestions_added": ("נוספו רעיונות ללקוח", "deliverable"),
    "upgrade_proposal_built": ("הוכנה הצעת שדרוג", "deliverable"),
    "upgrade_requested": ("הלקוח ביקש שדרוג", "client"),
    "urgent_notification": ("נשלחה ללקוח הודעה דחופה", "work"),
    "urgent_notification_resent": ("הודעה דחופה נשלחה שוב", "work"),
    "website_brand_identity": ("נקבעה זהות מותג לאתר", "deliverable"),
    "website_issue_detected": ("זוהתה בעיה באתר", "fault"),
    "website_landscape_researched": ("נחקרו אתרים מתחרים", "deliverable"),
    "website_lead_form_installed": ("טופס הלידים הותקן באתר", "deliverable"),
    "website_provisioned": ("הוקם אתר", "deliverable"),
    "website_rebuild_reference": ("נשמרה דוגמה לבניית האתר מחדש", "work"),
    "weekly_sync_approved": ("הלקוח אישר את הסיכום השבועי", "client"),
    "weekly_sync_approved_on_behalf": ("הסיכום השבועי אושר בשם הלקוח", "work"),
    "weekly_sync_day_set": ("הלקוח קבע יום לסיכום השבועי", "client"),
    "welcome_tour_completed": ("הלקוח סיים את הסיור", "client"),
    "chat_handoff_alerted": ("שאלה בצ'אט הועברה לטיפול", "fault"),
    "connections_completed": ("כל החיבורים הושלמו - שעון 90 הימים התחיל", "connection"),
    "competitor_research_completed": ("הושלם מחקר מתחרים", "deliverable"),
    "feature_announcement_sent": ("הלקוח קיבל הודעה על יכולת חדשה", "work"),
    "first_login_interview_completed": ("האיפיון העמוק הושלם", "client"),
    "client_facts_captured": ("נרשמו פרטים על העסק מהשיחה", "work"),
    "site_update": ("עדכון תוסף או תבנית באתר", "work"),
    "login_moment_sent": ("הלקוח קיבל עדכון בכניסה", "work"),
    "feedback_asked": ("הלקוח התבקש למשוב", "work"),
    "account_choice_pending": ("מחכה לבחירת חשבון פרסום", "connection"),
    "connection_nudge_sent": ("הלקוח קיבל תזכורת לחבר חשבונות", "work"),
    "morning_briefing_sent": ("נשלח עדכון הבוקר", "work"),
    "morning_briefing_pushed": ("עדכון הבוקר נשלח גם בהודעה", "work"),
}
UNDESCRIBED = "צעד שעוד לא תואר במילים"

# What a work request asks for, by kind (core/work_requests, core/production_house)
REQUEST_HE = {
    "search_volume": "נפחי חיפוש לביטויים", "organic_research": "המחקר האורגני", "content_plan": "תוכנית התוכן",
    "image": "תמונה", "video": "סרטון", "music": "מוזיקה", "voice": "קריינות", "sound": "אפקט קול",
    "character_voice": "קול לדמות", "avatar": "סרטון מגיש", "edit_video": "עריכת סרטון", "edit_image": "עריכת תמונה",
    "technical_problem": "תקלה טכנית",
}
SPEND_HE = {"voice_talk": "שיחה קולית", "read_aloud": "הקראה", "media_image": "הפקת תמונה",
            "media_video": "הפקת סרטון", "media_other": "הפקת מדיה"}
SOCIAL_HE = {"added": "הוכן פריט לסושיאל", "approved": "אושר לפרסום", "rejected": "הוחזר לתיקון",
             "edited": "נערך", "published": "פורסם"}


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts):
    try:
        out = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return out if out.tzinfo else out.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _seconds(start, end=None):
    a, b = _parse(start), _parse(end) if end else _now()
    return int((b - a).total_seconds()) if a and b and b >= a else None


def _hours(start) -> float:
    s = _seconds(start)
    return (s or 0) / 3600.0


def _clip(text, n: int = 160) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= n else text[:n - 1] + "…"


_URL = re.compile(r"^https?://", re.I)


def link_of(details) -> str:
    """A link the owner can open: a URL the record carries, else the Drive file it names."""
    if not isinstance(details, dict):
        return ""
    for key in ("url", "link", "web_view_link", "webViewLink", "post_url", "page_url", "preview_url", "pr_url",
                "studio_url", "video_url", "report_url", "site_url"):
        value = details.get(key)
        if isinstance(value, str) and _URL.match(value):
            return value
    for key in ("drive_file_id", "file_id"):
        value = details.get(key)
        if isinstance(value, str) and re.fullmatch(r"[\w-]{10,}", value):
            return f"https://drive.google.com/file/d/{value}/view"
    return ""


def _event(**kw) -> dict:
    out = {"id": "", "at": "", "kind": "work", "subject": "account", "agent": "system", "text": "", "status": "",
           "took_seconds": None, "link": "", "attention": False, "why": "", "detail": {}}
    out.update(kw)
    out["agent_he"] = AGENT_HE.get(out["agent"], out["agent"])
    return out


def _setting(name: str, default):
    try:
        from core import admin_service
        return admin_service.get_setting(name, default)
    except Exception:
        return default


# ─── The sources ─────────────────────────────────────────────────────────────

def _activity(client_id: int, since: str) -> list:
    from agents.client_agent import get_activity
    out = []
    for a in get_activity(client_id, limit=500):
        if str(a.get("created_at") or "") < since:
            continue
        kind_type = str(a.get("action_type") or "")
        words, kind = ACTIVITY.get(kind_type, (UNDESCRIBED, "work"))
        details = a.get("details") if isinstance(a.get("details"), dict) else {}
        agent = agent_of_module(a.get("agent_name"))
        if kind == "client" and agent not in ("system",):
            agent = "client" if str(a.get("agent_name") or "") in ("client", "dashboard") else agent
        what = details.get("title") or details.get("name") or details.get("platform") or details.get("topic") or ""
        failed = kind == "fault" or str((a.get("result") or {}).get("success")) == "False"
        out.append(_event(id=f"act:{a.get('id')}", at=a.get("created_at"), kind=kind, subject=subject_of(kind_type),
                          agent=agent, text=words + (f": {_clip(what, 90)}" if what else ""),
                          status="failed" if failed and kind != "fault" else "", link=link_of(details),
                          attention=kind == "fault", why="תקלה שזוהתה" if kind == "fault" else "",
                          detail={"type": kind_type, "by": a.get("agent_name")}))
    return out


def _approvals(client_id: int, since: str) -> list:
    from core import agent_actions
    rows = (agent_actions._db().table(agent_actions.TABLE)
            .select("id,action,persona,status,approver,decided_by,created_at,decided_at,finished_at,outcome,origin")
            .eq("client_id", int(client_id)).gte("created_at", since).order("created_at", desc=True)
            .limit(400).execute().data or [])
    from core import work_requests
    out = []
    for r in rows:
        spec = agent_actions.ACTIONS.get(r.get("action")) or {}
        title = (spec.get("title") or {}).get("he") or UNDESCRIBED
        status, by = r.get("status"), str(r.get("decided_by") or "")
        if status in ("proposed", "awaiting_staff"):
            state = "waiting_owner" if r.get("approver") == "admin" or status == "awaiting_staff" else "waiting_client"
        elif status in ("running",):
            state = "approved_running"
        elif status == "done":
            state = "approved" if by != "system" else "done_by_system"
        elif status == "failed":
            state = "failed"
        elif status == "expired":
            state = "expired"
        elif status == "cancelled":
            state = "declined" if by in ("client", "admin", "staff") or by.startswith(("client", "admin", "staff")) \
                else "abandoned"
        else:
            state = str(status or "")
        attention, why = False, ""
        if state == "waiting_owner":           # anything waiting on the owner is his to see, at any age
            attention = True
            why = "מחכה לך יותר מ-12 שעות" if _hours(r.get("created_at")) >= OWNER_WAIT_HOURS else "מחכה לך"
        elif state == "waiting_client" and _hours(r.get("created_at")) >= CLIENT_WAIT_HOURS:
            attention, why = True, "מחכה ללקוח יותר משלושה ימים"
        elif state == "failed":
            attention, why = True, "נכשל"
        decided = r.get("decided_at") or r.get("finished_at")
        out.append(_event(id=f"card:{r.get('id')}", at=r.get("created_at"), kind="approval",
                          subject=subject_of(r.get("action")),
                          agent=work_requests.agent_of_persona(r.get("persona") or "general") or "johnny",
                          text=title, status=state,
                          took_seconds=_seconds(r.get("created_at"), decided) if decided else
                          (_seconds(r.get("created_at")) if state.startswith("waiting") else None),
                          attention=attention, why=why,
                          detail={"action": r.get("action"), "decided_by": by, "outcome": r.get("outcome"),
                                  "decided_at": decided, "origin": r.get("origin")}))
    return out


def _requests(client_id: int, since: str) -> list:
    from core import technical_escalation, work_requests
    try:
        queued = {str(q.get("request_id")) for q in technical_escalation._read().get("queue") or []}
    except Exception:
        queued = set()
    out = []
    for r in work_requests.listing(client_id, 500):
        if str(r.get("at") or "") < since:
            continue
        status = r.get("status")
        took = _seconds(r.get("at"), r.get("closed_at")) if r.get("closed_at") else _seconds(r.get("at"))
        if r.get("receiver") == "itzik":
            state = ("open" if str(r.get("id")) in queued else "working") if status in ("waiting", "running") \
                else "closed" if status == "done" else "failed" if status == "failed" else str(status or "")
            what = (r.get("params") or {}).get("what") or ""
            answer = (r.get("result") or {}).get("answer") or (r.get("result") or {}).get("note") or ""
            late = state in ("open", "working") and (took or 0) >= ESCALATION_OPEN_HOURS * 3600
            out.append(_event(id=f"esc:{r.get('id')}", at=r.get("at"), kind="fault", subject="system",
                              agent=r.get("requester") or "system",
                              text=f"דווח לאיציק: {_clip(what, 150)}", status=state, took_seconds=took,
                              attention=late or state == "failed",
                              why="פתוח יותר מדי זמן" if late else "נכשל" if state == "failed" else "",
                              detail={"answer": _clip(answer, 600), "request": r.get("id"),
                                      "change": (r.get("result") or {}).get("change_id"),
                                      "code_change": (r.get("result") or {}).get("code_change")}))
            continue
        wanted = REQUEST_HE.get(r.get("kind"), UNDESCRIBED)
        state = {"done": "done", "failed": "failed", "refused": "refused", "waiting": "waiting",
                 "running": "working"}.get(status, str(status or ""))
        late = state == "waiting" and (took or 0) >= REQUEST_WAIT_HOURS * 3600
        result = r.get("result") if isinstance(r.get("result"), dict) else {}
        out.append(_event(id=f"req:{r.get('id')}", at=r.get("at"), kind="request",
                          subject=subject_of(r.get("kind")), agent=r.get("requester") or "system",
                          text=f"ביקש מ{AGENT_HE.get(r.get('receiver'), r.get('receiver'))}: {wanted}",
                          status=state, took_seconds=took, link=link_of(result),
                          attention=late or state == "failed",
                          why="מחכה יותר מדי זמן" if late else "נכשל" if state == "failed" else "",
                          detail={"refusal": r.get("refusal"), "error": r.get("error"),
                                  "credits": r.get("credits_used"), "why": r.get("why")}))
    return out


def _alerts(client_id: int, since: str) -> list:
    from core import control_room
    out = []
    for a in control_room.alerts_for_client(client_id):
        if str(a.get("created_at") or "") < since:
            continue
        issues = a.get("issues") or []
        state = "closed" if a.get("status") == "resolved" else "open"
        late = state == "open" and _hours(a.get("created_at")) >= ALERT_OPEN_HOURS
        out.append(_event(id=f"alert:{a.get('id')}", at=a.get("created_at"), kind="fault",
                          subject=subject_of(a.get("source")), agent=agent_of_module(a.get("source")),
                          text=f"התראה: {_clip(issues[0] if issues else a.get('source'), 150)}", status=state,
                          took_seconds=_seconds(a.get("created_at"), a.get("resolved_at")) if state == "closed"
                          else _seconds(a.get("created_at")),
                          attention=late, why="פתוחה יותר מיממה" if late else "",
                          detail={"source": a.get("source"), "severity": a.get("severity"), "alert_id": a.get("id")}))
    return out


def _social(client_id: int, since: str) -> list:
    from core import social_queue
    out = []
    for item in social_queue.items(client_id):
        title = _clip(item.get("title") or item.get("caption") or "", 90)
        link = link_of({"file_id": item.get("file_id")})
        for i, h in enumerate(item.get("history") or []):
            at, do = h.get("at"), h.get("do")
            if str(at or "") < since or do not in SOCIAL_HE:
                continue
            by = str(h.get("by") or "")
            kind = "client" if do in ("approved", "rejected") and by.startswith("client") else \
                "deliverable" if do in ("added", "published") else "work"
            agent = "client" if kind == "client" else "owner" if by.startswith(("admin", "owner", "staff")) else \
                "lior" if item.get("producer") == "media" else "maya"
            extra = f" ({_clip(h.get('reason'), 80)})" if h.get("reason") else ""
            out.append(_event(id=f"social:{item.get('id')}:{i}", at=at, kind=kind, subject="social", agent=agent,
                              text=f"{SOCIAL_HE[do]}: {title}{extra}" if title else SOCIAL_HE[do] + extra,
                              status=do, link=link,
                              detail={"item": item.get("id"), "kind": item.get("kind"), "lane": item.get("lane")}))
        if item.get("status") == "waiting" and _hours(item.get("created_at")) >= CLIENT_WAIT_HOURS and out:
            for e in reversed(out):
                if e["id"].startswith(f"social:{item.get('id')}:"):
                    e.update(attention=True, why="מחכה לאישור יותר משלושה ימים")
                    break
    return out


def _spend(client_id: int, since: str) -> list:
    from core import spend
    from core.cost_tracker import _db
    try:
        threshold = float(_setting(SPEND_SETTING, SPEND_DEFAULT_USD))
    except (TypeError, ValueError):
        threshold = SPEND_DEFAULT_USD
    rate = spend.rates()
    rows = (_db().table("client_costs").select("id,created_at,category,amount,details")
            .eq("client_id", int(client_id)).gte("created_at", since).order("created_at", desc=True)
            .limit(2000).execute().data or [])
    out = []
    for r in rows:
        details = r.get("details") if isinstance(r.get("details"), dict) else {}
        usd, basis = spend.row_money(r.get("category"), details, r.get("amount"), rate)
        failed = bool(details.get("failed"))
        if not failed and (usd is None or usd < threshold):
            continue
        kind_name = spend.kind_of(r.get("category"), details)
        what = SPEND_HE.get(kind_name) or ("שימוש במודל" if kind_name.startswith(("model", "claude")) else "הוצאה")
        credits = spend.to_credits(usd, rate)
        money = f"${usd:.2f}" if usd is not None else "בלי סכום"
        text = f"{what}: {money}" + (f" · {credits:.0f} קרדיטים" if credits is not None else "")
        if failed:
            text += f" - שולם ולא הניב כלום ({_clip(details.get('failed_reason') or details.get('failed'), 80)})"
        out.append(_event(id=f"cost:{r.get('id')}", at=r.get("created_at"), kind="spend",
                          subject="media" if kind_name.startswith("media") else
                          "account" if kind_name in ("voice_talk", "read_aloud") else subject_of(details.get("action")),
                          agent=agent_of_module(details.get("action") or r.get("category")), text=text,
                          status="failed" if failed else "", attention=failed,
                          why="תשלום על כלום" if failed else "",
                          detail={"category": r.get("category"), "action": details.get("action"), "basis": basis}))
    return out


SOURCES = (("activity", _activity), ("approvals", _approvals), ("requests", _requests), ("alerts", _alerts),
           ("social", _social), ("spend", _spend))
SOURCE_HE = {"activity": "יומן הפעולות", "approvals": "כרטיסי אישור", "requests": "בקשות בין הסוכנים ותקלות לאיציק",
             "alerts": "התראות", "social": "תור הסושיאל", "spend": "הוצאות"}


def build(client_id: int, days: int = DAYS_DEFAULT, subject: str = "") -> dict:
    days = max(1, min(int(days or DAYS_DEFAULT), DAYS_MAX))
    since = (_now() - timedelta(days=days)).isoformat()
    events, gaps = [], []
    for name, read in SOURCES:
        try:
            events.extend(read(int(client_id), since))
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: {name} not read ({type(e).__name__}: {str(e)[:160]})")
            gaps.append(SOURCE_HE[name])
    if subject:
        events = [e for e in events if e["subject"] == subject]
    events.sort(key=lambda e: str(e.get("at") or ""), reverse=True)
    events = events[:EVENTS_MAX]
    counts = {"kinds": {k: sum(1 for e in events if e["kind"] == k) for k in KINDS},
              "subjects": {s: sum(1 for e in events if e["subject"] == s) for s in SUBJECTS},
              "agents": sorted({e["agent"] for e in events}),
              "attention": sum(1 for e in events if e["attention"])}
    return {"events": events, "counts": counts, "gaps": gaps, "since": since, "days": days,
            "agent_names": AGENT_HE}
