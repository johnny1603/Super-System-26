"""Graceful "I don't know" / "I can't right now" for every client-facing chat.

House rule (2026-10-13): no chat a client or prospect sees — the sales chat,
the dashboard concierge, any specialist persona, the first-login interview —
ever shows a generic error/malfunction line that ends the conversation. When
the system can't answer, it answers like a knowledgeable person admitting a
limit: warm, direct, in that speaker's lane, and it ACTUALLY routes the
question to the team (an admin alert), then lets the conversation move on.

Two situations, deliberately kept apart:

  OUT OF SCOPE — the model is working; the question is outside what this
    speaker may answer (legal, tax/accounting, medical, anything beyond the
    agency's authority). The MODEL writes the in-character reply (prompt rules
    in support_agent / onboarding_agent) and flags `out_of_scope`; this module
    only alerts. Fixed text is used only if the model flagged it but wrote
    nothing.

  TECHNICAL — something actually failed mid-turn (LLM timeout/overload, a
    downstream read, a DB error). There is no model to write the reply, so it
    is FIXED text per persona and language below: no codes, no "system error",
    no stack trace, never a plea to "try again" as the only option.

Alerts are DEDUPED so a client hitting the same wall repeatedly doesn't flood
Johnny's alert list — same durable idiom as the ads/website scans'
ISSUE_DEDUP_DAYS (a client_activity row carrying details.issue_key). Prospects
in the sales chat have no client row yet, so theirs dedupe in process memory
(per Cloud Run instance — at worst one extra alert per instance per window).
"""
import hashlib
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from core.agent_base import agent_alert, log_step

AGENT_NAME = "chat_fallback"
HANDOFF_ACTION = "chat_handoff_alerted"

KIND_OUT_OF_SCOPE = "out_of_scope"
KIND_TECHNICAL = "technical"
KIND_FOLLOWUP = "needs_followup"   # in scope, but a human has to act (a change request, an unclear ask)

# Same question / same failure from the same client re-alerts at most this
# often. Technical is shorter: a NEW outage tomorrow is news; the same question
# asked five times this week is not.
CHAT_ALERT_DEDUP_DAYS = {KIND_OUT_OF_SCOPE: 3, KIND_FOLLOWUP: 3, KIND_TECHNICAL: 1}
SALES_DEDUP_SECONDS = 6 * 60 * 60

SUPPORTED_LANGUAGES = ("he", "en", "fr", "ar", "ru")

_LABELS = {
    KIND_OUT_OF_SCOPE: "OUT OF SCOPE — answer personally",
    KIND_FOLLOWUP: "needs human follow-up",
    KIND_TECHNICAL: "TECHNICAL FAILURE mid-chat",
}


# ─── Fixed replies (technical failures — no model available to write them) ───
# Hebrew is gender-neutral first person ("יש לי קושי", "העברתי", "אוכל") on
# purpose: the general concierge's gender is the client's choice, and a fixed
# line must fit every speaker.

# No "passed to the team" (2026-11-15): the line says what is true — it is
# already being looked at (the admin alert is raised in the same breath) and
# trying again shortly is the client's next step.
# 2026-11-16: no "difficulty" line either. Calm, says it is being fixed, and the
# TAIL (below) gives a real next step the chat can actually do in that lane.
_TECHNICAL_OPENING = {
    "he": "התשובה המלאה לזה לא עברה אצלי הפעם, ואני כבר מטפל בזה.",
    "en": "My full answer to that didn't go through this time, and I'm already on it.",
    "fr": "Ma réponse complète n'est pas passée cette fois, et je m'en occupe déjà.",
    "ar": "إجابتي الكاملة لم تصل هذه المرة، وأنا أعمل على ذلك بالفعل.",
    "ru": "Мой полный ответ в этот раз не прошёл, я уже этим занимаюсь.",
}

_OUT_OF_SCOPE_OPENING = {
    "he": "זה לא תחום שאוכל לעזור בו ישירות — העברתי את השאלה לצוות, ויחזרו אליכם.",
    "en": "That's not something I can help with directly — I've passed your question to the team and they'll get back to you.",
    "fr": "Ce n'est pas un sujet sur lequel je peux vous aider directement — j'ai transmis votre question à l'équipe, qui reviendra vers vous.",
    "ar": "هذا ليس مجالًا أستطيع المساعدة فيه مباشرة — حوّلت سؤالكم للفريق وسيعودون إليكم.",
    "ru": "С этим я не могу помочь напрямую — ваш вопрос уже у команды, и с вами свяжутся.",
}

# The "and we carry on" tail, in each speaker's own lane — this is what keeps
# the line in character and the conversation moving instead of dwelling.
# Each tail is a REAL next step the chat can do in that lane right now
# (2026-11-16): never only "try again", never a dead end.
_TAILS = {
    "general": {
        "he": "בואו נמשיך: כתבו לי במשפט אחד מה הייתם רוצים שיקרה, ואציע את הצעד הבא.",
        "en": "Let's keep going: tell me in one sentence what you'd like to happen, and I'll suggest the next step.",
        "fr": "Continuons : dites-moi en une phrase ce que vous aimeriez obtenir, et je vous propose la suite.",
        "ar": "لنكمل: اكتبوا لي في جملة واحدة ما تودّون حدوثه، وسأقترح الخطوة التالية.",
        "ru": "Продолжим: напишите в одном предложении, чего вы хотите, и я предложу следующий шаг.",
    },
    "google": {
        "he": "בינתיים אוכל להראות לכם איך הקמפיינים בגוגל עשו השבוע — פשוט שאלו \"איך הקמפיינים?\".",
        "en": "Meanwhile I can show you how your Google campaigns did this week — just ask \"how are the campaigns?\".",
        "fr": "En attendant, je peux vous montrer les résultats de vos campagnes Google cette semaine — demandez simplement « où en sont les campagnes ? ».",
        "ar": "في هذه الأثناء يمكنني أن أريكم أداء حملاتكم في Google هذا الأسبوع — فقط اسألوا \"كيف حال الحملات؟\".",
        "ru": "А пока могу показать, как прошли ваши кампании в Google на этой неделе — просто спросите «как кампании?».",
    },
    "meta": {
        "he": "בינתיים אוכל להכין לכם תוכנית תוכן לשבוע הקרוב לאישור בלחיצה אחת — כתבו \"תוכנית תוכן\".",
        "en": "Meanwhile I can prepare next week's content plan for one-click approval — just write \"content plan\".",
        "fr": "En attendant, je peux préparer le plan de contenu de la semaine, à valider en un clic — écrivez « plan de contenu ».",
        "ar": "في هذه الأثناء يمكنني تجهيز خطة محتوى للأسبوع القادم للموافقة بنقرة واحدة — اكتبوا \"خطة محتوى\".",
        "ru": "А пока могу подготовить план контента на неделю для одобрения в один клик — напишите «план контента».",
    },
    "website": {
        "he": "בינתיים אוכל לבדוק איתכם את מצב האתר כרגע — כתבו \"מה מצב האתר?\".",
        "en": "Meanwhile I can go over your site's current state with you — just write \"how is the site?\".",
        "fr": "En attendant, je peux faire le point sur l'état actuel du site — écrivez « où en est le site ? ».",
        "ar": "في هذه الأثناء يمكنني مراجعة حالة موقعكم الحالية معكم — اكتبوا \"ما حال الموقع؟\".",
        "ru": "А пока могу разобрать с вами текущее состояние сайта — напишите «как сайт?».",
    },
    "media": {
        "he": "בינתיים אוכל להכין לכם תוכנית תוכן לשבוע הקרוב לאישור בלחיצה אחת — כתבו \"תוכנית תוכן\".",
        "en": "Meanwhile I can prepare next week's content plan for one-click approval — just write \"content plan\".",
        "fr": "En attendant, je peux préparer le plan de contenu de la semaine, à valider en un clic — écrivez « plan de contenu ».",
        "ar": "في هذه الأثناء يمكنني تجهيز خطة محتوى للأسبوع القادم للموافقة بنقرة واحدة — اكتبوا \"خطة محتوى\".",
        "ru": "А пока могу подготовить план контента на неделю для одобрения в один клик — напишите «план контента».",
    },
    # Sales chat: the way forward is the packages on screen
    "sales": {
        "he": "בינתיים, אם אחת האפשריות שלמעלה מדברת אליכם — אפשר לבחור בה, או לשאול אותי משהו אחר.",
        "en": "Meanwhile, if one of the options above feels right, you can pick it — or ask me something else.",
        "fr": "En attendant, si l'une des options ci-dessus vous convient, vous pouvez la choisir — ou me poser une autre question.",
        "ar": "في هذه الأثناء، إذا كان أحد الخيارات أعلاه مناسبًا، يمكنكم اختياره — أو اسألوني شيئًا آخر.",
        "ru": "А пока, если один из вариантов выше вам подходит, можно выбрать его — или спросите меня о другом.",
    },
}


def detect_language(text: str, default: str = "he") -> str:
    """The fixed replies must match the language the client is WRITING in —
    the same rule the models follow (LANGUAGE_RULE). Script is enough to tell
    our five apart, except English vs French, where the client's stored UI
    language breaks the tie."""
    sample = text or ""
    if re.search(r"[֐-׿]", sample):
        return "he"
    if re.search(r"[؀-ۿ]", sample):
        return "ar"
    if re.search(r"[Ѐ-ӿ]", sample):
        return "ru"
    if re.search(r"[A-Za-z]", sample):
        return default if default in ("en", "fr") else "en"
    return default if default in SUPPORTED_LANGUAGES else "he"


def _compose(opening: dict, persona_id: str, language: str) -> str:
    lang = language if language in SUPPORTED_LANGUAGES else "he"
    tails = _TAILS.get(persona_id) or _TAILS["general"]
    return f"{opening[lang]} {tails[lang]}"


def technical_reply(persona_id: str = "general", language: str = "he") -> str:
    return _compose(_TECHNICAL_OPENING, persona_id, language)


# The client asked about live data whose read failed THIS turn. Code decides
# this (support_agent: the model's data_topic label + a same-turn read
# failure), never the model — so the line is fixed text, like a technical one.
DATA_TOPICS = ("google_ads", "meta_ads", "website", "tracking", "leads", "account")

# Says WHAT could not be read this moment (never "I have no access" — the
# agents do see the account; this is one read that failed just now)
_DATA_UNAVAILABLE_OPENING = {
    "he": "לא הצלחתי לשלוף ממש עכשיו את הנתונים של {p} — הצוות כבר בודק את זה.",
    "en": "I couldn't pull up your {p} data just now — the team is already checking.",
    "fr": "Je n'ai pas pu récupérer les données {p} à l'instant — l'équipe vérifie déjà.",
    "ar": "لم أتمكن من جلب بيانات {p} الآن — الفريق يتحقق من الأمر بالفعل.",
    "ru": "Не удалось только что загрузить данные {p} — команда уже проверяет.",
}

_DATA_TOPIC_NAMES = {
    "google_ads": {"he": "Google Ads", "en": "Google Ads", "fr": "Google Ads",
                   "ar": "Google Ads", "ru": "Google Ads"},
    "meta_ads": {"he": "פייסבוק ואינסטגרם", "en": "Facebook and Instagram",
                 "fr": "Facebook et Instagram", "ar": "فيسبوك وإنستغرام",
                 "ru": "Facebook и Instagram"},
    "website": {"he": "האתר", "en": "website", "fr": "de votre site",
                "ar": "موقعكم", "ru": "вашего сайта"},
    "tracking": {"he": "המדידה באתר", "en": "website tracking", "fr": "de suivi du site",
                 "ar": "قياس الموقع", "ru": "аналитики сайта"},
    "leads": {"he": "הלידים", "en": "leads", "fr": "de prospects",
              "ar": "العملاء المحتملين", "ru": "по заявкам"},
    "account": {"he": "החשבון", "en": "account", "fr": "du compte",
                "ar": "الحساب", "ru": "аккаунта"},
    "store": {"he": "החנות", "en": "store", "fr": "de la boutique",
              "ar": "المتجر", "ru": "магазина"},
}


def data_unavailable_reply(persona_id: str, language: str, topic: str) -> str:
    lang = language if language in SUPPORTED_LANGUAGES else "he"
    names = _DATA_TOPIC_NAMES.get(topic) or _DATA_TOPIC_NAMES["account"]
    opening = {lang: _DATA_UNAVAILABLE_OPENING[lang].format(p=names[lang])}
    return _compose(opening, persona_id, lang)


def out_of_scope_reply(persona_id: str = "general", language: str = "he") -> str:
    return _compose(_OUT_OF_SCOPE_OPENING, persona_id, language)


# ─── Deduped admin alerts ────────────────────────────────────────────────────

def question_key(text: str) -> str:
    """Stable key for "the same question": case, whitespace and punctuation
    don't make a question new."""
    normalized = re.sub(r"[^\w\s]", "", (text or "").lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()[:300]
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


def _recently_alerted(client_id: int, issue_key: str, days: int) -> bool:
    from agents.client_agent import _db
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = (_db().table("client_activity").select("id")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", HANDOFF_ACTION)
            .eq("details->>issue_key", issue_key)
            .gte("created_at", cutoff).limit(1).execute().data)
    return bool(rows)


_ALERT_ONCE_LOCK = threading.Lock()
_alert_once_memo = {}   # (client_id, issue_key) -> time raised/seen, this instance, at most a day


def alert_once(source_agent: str, client_id: int, issue_key: str, message: str,
               days: int) -> bool:
    """One admin alert per (client, issue_key) per `days`, durably deduped by a
    hidden chat_fallback marker row (the client feed and the chat payloads
    both skip agent_name='chat_fallback'), the same dedup alert_handoff uses
    for clients. For a read that runs on every chat turn and dashboard load
    (the ads performance getters) and would otherwise alert once per call.
    Never raises.

    The check and the marker write happen under one lock, with an in-process
    memo: the chat reads its context sources in parallel (core/parallel), and
    two readers that both saw "no marker yet" used to raise the same alert
    twice (the duplicate "no sales lead linked" alert)."""
    try:
        memo_key = (int(client_id or 0), str(issue_key))
        with _ALERT_ONCE_LOCK:
            raised = _alert_once_memo.get(memo_key)
            if raised and time.time() - raised < min(days, 1) * 86400:
                return False
            if _recently_alerted(client_id, issue_key, days):
                _alert_once_memo[memo_key] = time.time()
                log_step(AGENT_NAME, "alert_once", f"client {client_id}: deduped {issue_key}")
                return False
            _alert_once_memo[memo_key] = time.time()
            if len(_alert_once_memo) > 2000:
                for old in sorted(_alert_once_memo, key=_alert_once_memo.get)[:1000]:
                    _alert_once_memo.pop(old, None)
            agent_alert(source_agent, [message])
            from agents.client_agent import log_activity
            log_activity(client_id, AGENT_NAME, HANDOFF_ACTION,
                         {"issue_key": issue_key, "source_agent": source_agent})
        return True
    except Exception as e:
        print(f"[{AGENT_NAME}] could not raise alert ({issue_key}): {e}")
        return False


# ─── Capability gaps (2026-11-02) ────────────────────────────────────────────
# A client asked the chat for something it cannot do yet (no action, no
# upgrade, no answer covers it). That is a PRODUCT gap, not a team job: the
# chat says so honestly and offers the closest thing it can do; no team
# request is opened and the client is never shown one. The admin side sees
# it as an alert from source "capability_gap" (alerts table → Control Room,
# איציק's recent_alerts(source="capability_gap")), deduped per client +
# question for a week — the list of what to build next.

CAPABILITY_GAP_SOURCE = "capability_gap"
CAPABILITY_GAP_DAYS = 7


def alert_capability_gap(client_id: int, persona: str, message: str, gap: str = "") -> bool:
    """One deduped `capability_gap` admin alert. `gap`: the model's / code's
    short English description of what is missing (optional). Never raises."""
    key = f"{CAPABILITY_GAP_SOURCE}:{question_key(gap or message)}"
    text = (f"[CAPABILITY GAP — the chat can't do this yet] client {client_id} ({persona} chat) "
            f"asked: \"{(message or '')[:400]}\"" + (f" | missing: {gap[:300]}" if gap else ""))
    return alert_once(CAPABILITY_GAP_SOURCE, client_id, key, text, CAPABILITY_GAP_DAYS)


# A capability-gap reply never routes the client to a person: no "the team
# will handle it", no "manual handling", no "I opened a request" (2026-11-06,
# client 27: "the system can't place images — pass it to the team"). The
# model is told so; this is the code-side guarantee — any sentence that does
# it is dropped, and if nothing is left, a plain line says what we CAN do.
_TEAM_ROUTING = re.compile("|".join((
    r"(אעביר|מעביר|מעבירה|העברתי|נעביר|העברנו)\s+(את\s+)?(זה|הבקשה|השאלה|הנושא)?\s*(ל|אל\s+)?(ה)?צוות",
    r"(ה)?צוות\s+(י|ת)?(טפל|יטפל|תטפל|מטפל|יחזור|יחזרו|יבדוק|יבדקו|בודק|ידאג)",
    r"איש\s+צוות\s+(יחזור|יטפל|ידאג)", r"טיפול\s+ידני", r"(באופן|בצורה)\s+ידני(ת)?",
    r"(פתחתי|אפתח|נפתח|נפתחה)\s+(לכם\s+)?בקשה", r"בקשה\s+(ל|אל\s+)?(ה)?צוות",
    r"pass(ed|ing)?\s+(this|it|that)\s+(on\s+)?to\s+(the|our)\s+team", r"the\s+team\s+will",
    r"manual(ly)?\s+(handl|process|review)", r"opened\s+a\s+(team\s+)?request",
    r"someone\s+(from\s+the\s+team\s+)?will\s+get\s+back",
)), re.IGNORECASE)

_GAP_FALLBACK = {
    "he": "את זה עוד אין לי דרך לעשות מכאן. ספרו לי מה המטרה, ואציע את הדרך הקרובה ביותר שכן אפשר כבר עכשיו.",
    "en": "That isn't something I can do from here yet. Tell me the goal and I'll offer the closest thing I can do right now.",
    "fr": "Je ne peux pas encore faire cela d'ici. Dites-moi l'objectif et je vous propose ce qui s'en approche le plus dès maintenant.",
    "ar": "لا أستطيع فعل ذلك من هنا بعد. أخبروني بالهدف وسأقترح أقرب شيء يمكن فعله الآن.",
    "ru": "Отсюда я пока этого сделать не могу. Расскажите о цели — предложу самое близкое, что можно сделать уже сейчас.",
}


def has_team_routing(text: str) -> bool:
    return bool(_TEAM_ROUTING.search(text or ""))


def strip_team_routing(reply: str, language: str = "he") -> str:
    """The reply without any sentence that routes the client to a person."""
    if not has_team_routing(reply):
        return reply
    parts = re.split(r"(?<=[.!?…])\s+|\n+", reply or "")
    kept = [p for p in parts if p.strip() and not has_team_routing(p)]
    text = " ".join(kept).strip()
    lang = language if language in SUPPORTED_LANGUAGES else "he"
    return text if len(text) >= 8 else _GAP_FALLBACK[lang]


_sales_alerted = {}  # issue_key -> monotonic time of last alert (prospects have no client row)


def alert_handoff(kind: str, source_agent: str, detail: str, *, client_id: int = None,
                  persona: str = "general", issue_key: str = "", lead_id: str = "") -> bool:
    """Raise ONE admin alert for a chat handoff, deduped. Returns True when an
    alert was actually sent. Never raises — it runs on error paths, and a
    failed alert must not turn a graceful reply into a broken one.

    issue_key defaults to kind + persona + the question's key, so "the same
    question again" is quiet and a different question is not."""
    key = issue_key or f"{kind}:{persona}:{question_key(detail)}"
    who = f"client {client_id}" if client_id else (f"prospect lead {lead_id}" if lead_id else "prospect")
    message = f"[{_LABELS.get(kind, kind)}] {who} ({persona} chat): {detail[:500]}"
    try:
        if client_id:
            if _recently_alerted(client_id, key, CHAT_ALERT_DEDUP_DAYS.get(kind, 3)):
                log_step(AGENT_NAME, "alert_handoff", f"{who}: deduped {key}")
                return False
            agent_alert(source_agent, [message])
            from agents.client_agent import log_activity
            log_activity(client_id, AGENT_NAME, HANDOFF_ACTION,
                         {"issue_key": key, "kind": kind, "persona": persona,
                          "source_agent": source_agent})
            if kind == KIND_TECHNICAL:
                # Something of OURS broke: the agent passes it straight to the operator (core/technical_escalation),
                # who investigates and fixes without waiting for the owner. The client is told nothing of it.
                try:
                    from core import technical_escalation, work_requests
                    technical_escalation.report(work_requests.agent_of_persona(persona) or "johnny", client_id,
                                                f"{source_agent}: {detail[:1200]}")
                except Exception as e:
                    print(f"[{AGENT_NAME}] the problem was not passed to the operator ({type(e).__name__})")
            return True
        scoped = f"{lead_id or '-'}:{key}"
        now = time.monotonic()
        if now - _sales_alerted.get(scoped, -SALES_DEDUP_SECONDS - 1) < SALES_DEDUP_SECONDS:
            return False
        _sales_alerted[scoped] = now
        agent_alert(source_agent, [message])
        return True
    except Exception as e:
        print(f"[{AGENT_NAME}] could not raise handoff alert ({key}): {e}")
        return False
