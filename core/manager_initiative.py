"""The account manager OPENS a commercial conversation himself (2026-12-02).

ONE VOICE ON COMMERCIAL TERMS (the owner's ruling): a price and a formal
upgrade offer come from the account manager only — whether a model would have
written them or the code would have opened a priced card in a specialist's
window. And no chat sends the client to another chat: the client employs a
team, he does not operate software.

So a specialist who is asked to add a service does two things and no more:
answers the substance in full, and closes with a PROMISE — "your account
manager will come back to you with the pricing". This module is what makes
that promise true:

    request()    the specialist's side: the promise is RECORDED (store
                 `manager_initiative:<client_id>`) and the owner is told
                 (the BUYING SIGNAL alert).
    open_now()   the manager's side: he opens it in the MAIN chat, unprompted.
    run_due()    the every-minute tick: whatever was not opened in the request
                 that recorded it is opened here, so "within minutes" does not
                 depend on a background thread surviving the response.

IT IS AN INITIATION, NOT A QUEUED MESSAGE. Nothing is written when the promise
is recorded. When the manager opens, he takes a turn of his own: one model call
in the manager's voice, from what the client asked and what we know about their
business, writes the opening — and it may hold no price and no number. The
commercial terms themselves are never the model's: they are the priced card
(`upgrade_to_organic` / `upgrade_to_branding`, opened in the manager's thread)
or the quote built by `support_agent._build_upgrade_proposal`.

A promise that is not kept is the failure this module exists to prevent: an
item still waiting after OVERDUE_SECONDS, or failed MAX_TRIES times, alerts the
owner by name, once.

A PROMISE IS A PROMISE, WHETHER IT WAS ABOUT A PRICE OR A REPORT (the owner,
2026-12-03). The same store and the same tick also hold a DELIVERY promise:
something a specialist told the client is on its way (`promise_made`), kept by
the thing itself reaching the client (`promise_kept`) and not by the manager
opening anything. One that is still open past its own bound escalates here
with the same words — PROMISE NOT KEPT — and the client is never told it failed.

Never raises into a chat turn. Nothing here has run against production.
"""
import threading
import time
import uuid
from datetime import datetime, timezone

SERVICE_NAME = "manager_initiative"
PREFIX = "manager_initiative:"
LANGS = ("he", "en", "fr", "ar", "ru")
OVERDUE_SECONDS = 10 * 60      # "within minutes": past this, the owner hears that a promise is open
MAX_TRIES = 3                  # then the owner opens it by hand
LEASE_SECONDS = 180            # an opening in flight is not started twice
DEDUP_DAYS = 7                 # the same ask is not opened twice in a week
KEEP = 40
OPENING_MAX_CHARS = 600

# The specialist's closing line. A promise about what WE will do, never a place to go.
PROMISE = {
    "he": "מנהל הלקוח שלכם יחזור אליכם עם המחיר.",
    "en": "Your account manager will come back to you with the pricing.",
    "fr": "Votre responsable de compte reviendra vers vous avec le tarif.",
    "ar": "سيعود إليكم مدير حسابكم بالسعر.",
    "ru": "Ваш менеджер вернётся к вам с ценой.",
}
# Used only when the manager's own opening could not be written (model failure, or it held a number)
OPENING_FALLBACK = {
    "he": "שמעתי מ{who} שביקשתם להוסיף שירות לחבילה, ולקחתי את זה אליי. ההצעה עם המחיר נמצאת כאן למטה, ושום דבר לא מחויב לפני שתאשרו.",
    "en": "I heard from {who} that you asked about adding a service, and I've picked it up myself. The offer with the price is right below, and nothing is charged before you approve.",
    "fr": "{who} m'a dit que vous souhaitiez ajouter un service, et je m'en occupe moi-même. L'offre avec le prix est juste en dessous, et rien n'est facturé avant votre accord.",
    "ar": "علمت من {who} أنكم طلبتم إضافة خدمة، وتولّيت الأمر بنفسي. العرض مع السعر موجود أدناه، ولا يُخصم شيء قبل موافقتكم.",
    "ru": "{who} передал мне, что вы хотите добавить услугу, и я занялся этим сам. Предложение с ценой ниже, и ничего не списывается до вашего одобрения.",
}
SPECIALISTS = {
    "google": {"he": "יואב", "en": "Yoav", "fr": "Yoav", "ar": "يوآف", "ru": "Йоава"},
    "meta": {"he": "מאיה", "en": "Maya", "fr": "Maya", "ar": "مايا", "ru": "Майи"},
    "website": {"he": "אורי", "en": "Uri", "fr": "Uri", "ar": "أوري", "ru": "Ури"},
    "media": {"he": "ליאור", "en": "Lior", "fr": "Lior", "ar": "ليئور", "ru": "Лиора"},
}
TEAM = {"he": "הצוות", "en": "the team", "fr": "l'équipe", "ar": "الفريق", "ru": "команды"}

OPENING_SYSTEM = """You are a client's account manager at uallak, a marketing agency, and you are OPENING a conversation
yourself: the client did not write to you. A specialist on your team was just asked by the client about adding a
service, answered what it is, and promised that you would come back with the pricing. You are keeping that promise now.

Your data: "asked_of" (the specialist's name), "client_asked" (the client's own words to them), "wants" (what they
want to add), "client_knowledge" (what we know about their business: what they sell, bought, connected and planned -
never what is running; may be empty), "seen_now" (what our system sees in their account now), "what_follows" ("card" = a card
with the price and what the service includes appears right under your message; "quote" = a written priced offer
follows your message), "reply_language".

Write "opening": 2 or 3 short sentences in reply_language.
1. Say that asked_of told you what they asked about, and that you are picking it up yourself.
2. One sentence on what it would do for THEIR business, using only client_knowledge. If client_knowledge gives you
   nothing to stand on, skip this sentence. Never invent a fact, a result or a promise of results.
3. Say the offer with the price is right below, and that nothing is charged before they approve it.

HARD RULES: no price, no number, no digit, no currency sign, no discount — the price is in what follows, never in
your words. Never tell the client to go anywhere, open anything or ask you: you came to them. No greeting formula,
no "how can I help". At most 60 words.

Return JSON only: {"opening": ""}"""

_lock = threading.Lock()
_overdue_alerted = set()


def _db():
    from agents.client_agent import _db as db
    return db()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _key(client_id: int) -> str:
    return f"{PREFIX}{int(client_id)}"


def _read(client_id: int) -> dict:
    rows = (_db().table("app_settings").select("value").eq("key", _key(client_id)).limit(1).execute().data) or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _write(client_id: int, value: dict):
    _db().table("app_settings").upsert({"key": _key(client_id), "value": value, "updated_at": _now().isoformat()},
                                       on_conflict="key").execute()


def _alert(lines: list):
    try:
        from agents.master_agent import alert
        alert(SERVICE_NAME, lines)
    except Exception as e:
        print(f"[{SERVICE_NAME}] alert failed ({type(e).__name__})")


def _lang(client_id: int) -> str:
    try:
        from core import client_language
        lang = client_language.of(client_id)
        return lang if lang in LANGS else "he"
    except Exception:
        return "he"


def _age(stamp: str, now: datetime) -> float:
    try:
        then = datetime.fromisoformat(str(stamp))
    except ValueError:
        return 0.0
    then = then if then.tzinfo else then.replace(tzinfo=timezone.utc)
    return (now - then).total_seconds()


def promise(lang: str = "he") -> str:
    return PROMISE.get(lang) or PROMISE["he"]


def with_promise(reply: str, lang: str = "he") -> str:
    """The specialist's answer, closed with the promise (said once)."""
    line = promise(lang)
    reply = (reply or "").strip()
    if line in reply:
        return reply
    return f"{reply}\n\n{line}" if reply else line


def _topic(card: str, ask: str) -> str:
    if card:
        return card
    from core import chat_fallback
    return "ask:" + chat_fallback.question_key(ask or "")[:80]


def sellable(client_id: int, card: str) -> bool:
    """Is this priced card something the client can still be offered? Only
    when the package was READ and does not cover the service."""
    try:
        if card == "upgrade_to_organic":
            from core import seo_report
            cover = seo_report.coverage(client_id)
        elif card == "upgrade_to_branding":
            from core import branding
            cover = branding.coverage(client_id)
        else:
            return False
        return bool(cover.get("readable")) and not cover.get("covered")
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: coverage for {card} unread ({type(e).__name__})")
        return False


# ─── The specialist's side: the promise is recorded ──────────────────────────

def request(client_id: int, from_persona: str, ask: str = "", card: str = "", message: str = "",
            now: datetime = None) -> dict:
    """Record that the account manager owes this client a commercial opening.
    `card`: the priced card to open ("upgrade_to_organic" / "upgrade_to_branding"),
    or "" for a written quote built from `ask` (short English: what they want).
    {"queued": True, "id"} or {"queued": False, "why"}: the same ask already
    waiting, or opened within DEDUP_DAYS, is not recorded twice. Raises only
    when the record cannot be stored — the caller must then NOT promise."""
    now = now or _now()
    topic = _topic(card, ask)
    with _lock:
        value = _read(client_id)
        items = list(value.get("items") or [])
        for item in items:
            if item.get("topic") != topic:
                continue
            if item.get("state") in ("waiting", "opening"):
                return {"queued": False, "why": "already_waiting", "id": item.get("id")}
            if item.get("state") == "opened" and _age(item.get("opened_at") or "", now) < DEDUP_DAYS * 86400:
                return {"queued": False, "why": "already_opened", "id": item.get("id")}
        item = {"id": uuid.uuid4().hex[:12], "topic": topic, "card": card or "", "ask": (ask or "")[:400],
                "from": from_persona or "", "message": (message or "")[:600], "state": "waiting",
                "promised_at": now.isoformat(), "tries": 0}
        value["items"] = (items + [item])[-KEEP:]
        _write(client_id, value)
    print(f"[{SERVICE_NAME}] client {client_id}: the manager owes an opening ({topic}, asked of {from_persona})")
    try:
        from core import chat_fallback
        chat_fallback.alert_once(
            SERVICE_NAME, client_id, f"buying_signal:{topic}",
            f"[BUYING SIGNAL] client {client_id} asked the {from_persona or 'specialist'} chat to add: "
            f"\"{(ask or card)[:300]}\". No price was given there. The account manager opens it in the main chat "
            f"within minutes (core/manager_initiative); you are told if that does not happen.", DEDUP_DAYS)
    except Exception as e:
        print(f"[{SERVICE_NAME}] buying-signal alert failed ({type(e).__name__})")
    return {"queued": True, "id": item["id"]}


# ─── A standing direction a specialist PROPOSES: the manager raises it, the client decides (2026-12-12) ──────
# A specialist does the work in his field and reports it. What the business will ALWAYS do - the brand's sound, its
# look, its tone - is a brand decision: the client's, settled with the account manager. The specialist's sentence
# that announced one is removed (core/reply_guards.drop_standing_claims) and what he proposed lands here; the manager
# opens it in the main chat in FIXED words that state whose proposal it is and that nothing is decided.
DIRECTION_LINE = {
    "he": "אם זה יהפוך לדבר קבוע במותג שלכם, זו החלטה שלכם. העברתי את ההצעה למנהל הלקוח שלכם, והוא יעלה אותה מולכם.",
    "en": "Whether this becomes a permanent part of your brand is your decision. I've passed the suggestion to your account manager, and he will raise it with you.",
    "fr": "Que cela devienne un élément permanent de votre marque, c'est votre décision. J'ai transmis la suggestion à votre responsable de compte, qui vous en parlera.",
    "ar": "أن يصبح هذا جزءًا دائمًا من علامتكم التجارية هو قراركم. نقلت الاقتراح إلى مدير حسابكم، وسيطرحه عليكم.",
    "ru": "Станет ли это постоянной частью вашего бренда, решаете вы. Я передал предложение вашему менеджеру, он обсудит его с вами.",
}
DIRECTION_OPENING = {
    "he": "{who} העביר אליי הצעה שנוגעת למותג שלכם: «{proposal}»\nכלום לא נקבע. מה שהופך לקבוע במותג הוא החלטה שלכם, ואני זה שסוגר אותה איתכם. רוצים שנקבע את זה, או שזה נשאר לפעם הזאת?",
    "en": "{who} passed me a suggestion about your brand: “{proposal}”\nNothing has been decided. What becomes permanent in your brand is your decision, and I am the one who settles it with you. Would you like to make it permanent, or keep it for this one time?",
    "fr": "{who} m'a transmis une suggestion concernant votre marque : « {proposal} »\nRien n'est décidé. Ce qui devient permanent dans votre marque est votre décision, et c'est avec moi que cela se règle. Souhaitez-vous le rendre permanent, ou le garder pour cette fois ?",
    "ar": "نقل إليّ {who} اقتراحًا يخص علامتكم التجارية: «{proposal}»\nلم يُقرَّر شيء. ما يصبح دائمًا في علامتكم هو قراركم، وأنا من يحسمه معكم. هل تريدون اعتماده بشكل دائم، أم يبقى لهذه المرة فقط؟",
    "ru": "Мне передали предложение о вашем бренде ({who}): «{proposal}»\nНичего не решено. Что становится постоянным в вашем бренде, решаете вы, и согласую это с вами я. Сделать это постоянным или оставить на этот раз?",
}
DIRECTION_NAMES = {**SPECIALISTS, "media": {"he": "ליאור", "en": "Lior", "fr": "Lior", "ar": "ليئور", "ru": "Лиор"},
                   "google": {"he": "יואב", "en": "Yoav", "fr": "Yoav", "ar": "يوآف", "ru": "Йоав"},
                   "meta": {"he": "מאיה", "en": "Maya", "fr": "Maya", "ar": "مايا", "ru": "Майя"},
                   "website": {"he": "אורי", "en": "Uri", "fr": "Uri", "ar": "أوري", "ru": "Ури"}}


def with_direction_line(reply: str, lang: str = "he") -> str:
    line = DIRECTION_LINE.get(lang) or DIRECTION_LINE["he"]
    reply = (reply or "").strip()
    if line in reply:
        return reply
    return f"{reply}\n\n{line}" if reply else line


def direction_proposed(client_id: int, from_persona: str, proposal: str, message: str = "", now: datetime = None) -> dict:
    """Record that a specialist proposed a standing direction and the manager owes the client the question.
    {"queued": True, "id"} | {"queued": False, "why"} (the same proposal already waiting or raised within DEDUP_DAYS
    - the promise line is still true then). Raises when it cannot be stored: the caller must NOT promise."""
    now = now or _now()
    proposal = " ".join(str(proposal or "").split())[:400]
    if not proposal:
        raise ValueError("no proposal")
    topic = "direction:" + _topic("", proposal)[4:]
    with _lock:
        value = _read(client_id)
        items = list(value.get("items") or [])
        for item in items:
            if item.get("topic") != topic:
                continue
            if item.get("state") in ("waiting", "opening"):
                return {"queued": False, "why": "already_waiting", "id": item.get("id")}
            if item.get("state") == "opened" and _age(item.get("opened_at") or "", now) < DEDUP_DAYS * 86400:
                return {"queued": False, "why": "already_opened", "id": item.get("id")}
        item = {"id": uuid.uuid4().hex[:12], "kind": "direction", "topic": topic, "ask": proposal,
                "from": from_persona or "", "message": (message or "")[:600], "state": "waiting",
                "promised_at": now.isoformat(), "tries": 0}
        value["items"] = (items + [item])[-KEEP:]
        _write(client_id, value)
    print(f"[{SERVICE_NAME}] client {client_id}: {from_persona} proposed a standing direction; the manager raises it")
    return {"queued": True, "id": item["id"]}


def specialist_reply(client_id: int, persona_id: str, message: str, reply: str, proposed: str, lang: str) -> tuple:
    """(reply, state, proposal) for a SPECIALIST's turn. A sentence announcing a standing direction as settled is
    removed; what he proposed (the model's field, else the removed sentence) is recorded for the manager; the line
    that says the manager will raise it is added ONLY when it was recorded. state: "" (nothing proposed) |
    "recorded" | "not_recorded" (the caller alerts; the client is promised nothing)."""
    from core import reply_guards
    reply, removed = reply_guards.drop_standing_claims(reply)
    proposal = " ".join(str(proposed or "").split())[:400] or (removed[0][:400] if removed else "")
    if not proposal:
        return reply, "", ""
    try:
        direction_proposed(client_id, persona_id, proposal, message)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the {persona_id} chat's proposal was not recorded ({type(e).__name__})")
        return reply, "not_recorded", proposal
    return with_direction_line(reply, lang), "recorded", proposal


def _direction_opening(item: dict, lang: str) -> str:
    names = DIRECTION_NAMES.get(item.get("from")) or TEAM
    return (DIRECTION_OPENING.get(lang) or DIRECTION_OPENING["he"]).format(
        who=names.get(lang) or names["en"], proposal=str(item.get("ask") or "").strip(" .«»\"“”"))


# ─── A delivery promise: kept by the thing itself reaching the client ────────

def promise_made(client_id: int, topic: str, from_persona: str, told: str, due_seconds: int, remedy: str = "",
                 now: datetime = None) -> dict:
    """Record that the client was TOLD something is coming. `told`: what they
    were told, in English, for the owner ("its organic report is on the way
    and we will update them when it is ready"). `due_seconds`: how long until
    it is a broken promise. `remedy`: what the owner does then. One open
    promise per topic. Raises when it cannot be stored — the caller says so."""
    now = now or _now()
    with _lock:
        value = _read(client_id)
        items = list(value.get("items") or [])
        for item in items:
            if item.get("kind") == "delivery" and item.get("topic") == topic and item.get("state") == "promised":
                return {"recorded": False, "why": "already_promised", "id": item.get("id")}
        item = {"id": uuid.uuid4().hex[:12], "kind": "delivery", "topic": topic, "from": from_persona or "",
                "ask": (told or "")[:400], "state": "promised", "promised_at": now.isoformat(),
                "due_seconds": int(due_seconds), "remedy": (remedy or "")[:300]}
        value["items"] = (items + [item])[-KEEP:]
        _write(client_id, value)
    print(f"[{SERVICE_NAME}] client {client_id}: the client was told {topic} is coming (from {from_persona})")
    return {"recorded": True, "id": item["id"]}


CHARACTERIZATION_FIELDS = ("what_is_sold", "to_whom", "area_served", "price_range", "different", "competitors_named")
CHARACTERIZATION_DUE_SECONDS = 24 * 3600        # the manager came to the client within a day, or the owner hears it
CHARACTERIZATION_OPEN = ("waiting", "opening", "opened", "ask_later")
DAY_HOURS = (8, 21)                             # a characterization is opened in the client's day, Israel time
# The manager's opening when his own turn could not be written: ONE plain question, by the first thing missing.
CHARACTERIZATION_ASK = {
    "what_is_sold": {"he": "כדי ש{who} יתחיל במחקר שלו אני רוצה להבין אתכם טוב יותר. מה בדיוק אתם מוכרים או נותנים ללקוחות?",
                     "en": "So that {who} can start the research, I want to understand you better. What exactly do you sell or provide to your customers?",
                     "fr": "Pour que {who} puisse commencer sa recherche, je veux mieux vous comprendre. Que vendez-vous ou proposez-vous exactement à vos clients ?",
                     "ar": "حتى يبدأ {who} بحثه أريد أن أفهمكم أكثر. ماذا تبيعون أو تقدّمون لزبائنكم بالضبط؟",
                     "ru": "Чтобы {who} мог начать исследование, я хочу лучше вас понять. Что именно вы продаёте или предлагаете клиентам?"},
    "to_whom": {"he": "כדי ש{who} יתחיל במחקר שלו אני רוצה להבין אתכם טוב יותר. מי הלקוחות שקונים מכם בדרך כלל?",
                "en": "So that {who} can start the research, I want to understand you better. Who are the customers who usually buy from you?",
                "fr": "Pour que {who} puisse commencer sa recherche, je veux mieux vous comprendre. Qui sont les clients qui achètent chez vous d'habitude ?",
                "ar": "حتى يبدأ {who} بحثه أريد أن أفهمكم أكثر. من هم الزبائن الذين يشترون منكم عادةً؟",
                "ru": "Чтобы {who} мог начать исследование, я хочу лучше вас понять. Кто обычно у вас покупает?"},
    "area_served": {"he": "כדי ש{who} יתחיל במחקר שלו חסר לי דבר אחד: לאילו אזורים אתם נותנים שירות או שולחים?",
                    "en": "So that {who} can start the research, I am missing one thing: which areas do you serve or ship to?",
                    "fr": "Pour que {who} puisse commencer sa recherche, il me manque une chose : quelles zones desservez-vous ou livrez-vous ?",
                    "ar": "حتى يبدأ {who} بحثه ينقصني أمر واحد: ما المناطق التي تخدمونها أو ترسلون إليها؟",
                    "ru": "Чтобы {who} мог начать исследование, мне не хватает одного: в каких районах вы работаете или куда доставляете?"},
    "price_range": {"he": "שאלה קצרה שתעזור ל{who} במחקר: באיזה טווח מחירים אתם עובדים?",
                    "en": "A short question that will help {who} with the research: what price range do you work in?",
                    "fr": "Une courte question qui aidera {who} dans sa recherche : dans quelle fourchette de prix travaillez-vous ?",
                    "ar": "سؤال قصير يساعد {who} في بحثه: ما نطاق الأسعار الذي تعملون فيه؟",
                    "ru": "Короткий вопрос, который поможет {who} в исследовании: в каком ценовом диапазоне вы работаете?"},
    "different": {"he": "שאלה קצרה שתעזור ל{who} במחקר: מה מבדיל אתכם מאחרים בתחום?",
                  "en": "A short question that will help {who} with the research: what sets you apart from others in your field?",
                  "fr": "Une courte question qui aidera {who} dans sa recherche : qu'est-ce qui vous distingue des autres dans votre domaine ?",
                  "ar": "سؤال قصير يساعد {who} في بحثه: ما الذي يميّزكم عن غيركم في المجال؟",
                  "ru": "Короткий вопрос, который поможет {who} в исследовании: чем вы отличаетесь от других в своей области?"},
    "competitors_named": {"he": "שאלה קצרה שתעזור ל{who} במחקר: מי המתחרים שאתם הכי מרגישים בשטח? שם או קישור יספיקו.",
                          "en": "A short question that will help {who} with the research: which competitors do you feel most? A name or a link is enough.",
                          "fr": "Une courte question qui aidera {who} dans sa recherche : quels concurrents ressentez-vous le plus ? Un nom ou un lien suffit.",
                          "ar": "سؤال قصير يساعد {who} في بحثه: من المنافسون الذين تشعرون بهم أكثر؟ يكفي اسم أو رابط.",
                          "ru": "Короткий вопрос, который поможет {who} в исследовании: каких конкурентов вы ощущаете сильнее всего? Достаточно названия или ссылки."},
}
SPECIALIST_SUBJECT = {"website": {"he": "אורי", "en": "Uri", "fr": "Uri", "ar": "أوري", "ru": "Ури"}}
CHARACTERIZATION_OPENING_SYSTEM = """You are a client's account manager at uallak, a marketing agency, and you are OPENING a conversation yourself: the
client did not write to you. A specialist on your team ("asked_of") is about to research the client's market and needs
to understand the business first. He promised the client that you would come by. You are keeping that promise now.

Your data: "ask_about" (the ONE thing to ask now), "client_knowledge" (what we already know about their business; may
be empty), "found" (what we read from their own site, store and data; may be absent), "reply_language".

Write "opening": 2 or 3 short sentences in reply_language, the way a person who likes this business would write.
1. Say that asked_of is on the research, and that there is one thing no site and no report could tell you.
2. Ask ONE question, about ask_about only. When "found" or client_knowledge holds something concrete about it, lead
   with it as what YOU saw, for them to confirm or correct ("from the site it looks like you mostly sell X - did I get
   that right?"). When they hold nothing, ask plainly. NEVER invent an example, and never state a number that is not
   in "found".
ask_about is one of: what_is_sold (what they sell or provide), to_whom (who buys from them), area_served (the areas
they serve or ship to; "the whole country" is a full answer), price_range (the range of their prices), different (what
sets them apart), competitors_named (the competitors they feel most: a name or a link).

HARD RULES: one question only, never a list, never a form. No price of ours, no promise, no result. No greeting formula.
At most 60 words.

Return JSON only: {"opening": ""}"""
# The manager's own chat (agents/support_agent.SYSTEM): what is still missing is asked in the NEXT conversation, one
# thing at a time, and what the client says is kept in their own words.
CHARACTERIZATION_RULE = """

CHARACTERIZATION (only when the data holds "characterization_missing"): our research of this client's market is waiting
for things only they know. First answer what they wrote, fully. Then, when the moment allows it (never when they are
upset, in the middle of a task, or just said goodbye), ask ONE of the missing items - one short question, led by what
you already saw ("found" or client_knowledge) for them to confirm or correct when you have it, never an invented
example, never a list, never a form. Never ask for anything that client_knowledge already holds. The items: what_is_sold (what they sell or provide), to_whom (who buys), area_served (the areas they serve or
ship to; "the whole country" is a full answer), price_range, different (what sets them apart), competitors_named.
Whenever the client's message states one of these six, add to your JSON
"captured_business": {"<item>": "<their own words, copied from their message, not summarised, not translated>"}.
Only what they said in THIS message; never something we already knew; never your own wording."""


def _daytime(now: datetime) -> bool:
    """Is it the client's day in Israel? Unknown (no zone database) = no: a manager does not open a talk at night."""
    try:
        from core import clock
        moment, used = clock.in_zone(now.isoformat(), clock.DEFAULT_ZONE)
        return moment is not None and used == clock.DEFAULT_ZONE and DAY_HOURS[0] <= moment.hour < DAY_HOURS[1]
    except Exception:
        return False


def characterization_owed(client_id: int, from_persona: str, missing: list, opens: bool = True, now: datetime = None) -> dict:
    """The organic research needs the characterization from the client (core/seo_newsite).
    `opens=True` (the research was STOPPED by the gate): the specialist promised, and the ACCOUNT MANAGER opens the
    characterization himself in the main chat - the same promise tracking as a price promise, with a day's bound: the
    owner is alerted when the manager did not come to the client within CHARACTERIZATION_DUE_SECONDS.
    `opens=False` (the research ran; helpful things are missing): nothing is opened - the manager asks them in the
    client's NEXT conversation with him.
    One open item per client; a later call updates what is missing and may raise it to an opening."""
    now = now or _now()
    missing = [m for m in dict.fromkeys(str(m) for m in missing or []) if m in CHARACTERIZATION_FIELDS]
    if not missing:
        return {"recorded": False, "why": "nothing_missing"}
    with _lock:
        value = _read(client_id)
        items = list(value.get("items") or [])
        for item in items:
            if item.get("kind") == "characterization" and item.get("state") in CHARACTERIZATION_OPEN:
                item["missing"] = missing
                raised = opens and item.get("state") == "ask_later"
                if raised:
                    item.update(state="waiting", promised_at=now.isoformat(), tries=0)
                _write(client_id, value)
                return {"recorded": raised, "why": "raised_to_opening" if raised else "already_open", "id": item.get("id")}
        item = {"id": uuid.uuid4().hex[:12], "kind": "characterization", "topic": "characterization", "card": "", "from": from_persona or "",
                "ask": "the characterization is missing: " + ", ".join(missing), "missing": missing,
                "state": "waiting" if opens else "ask_later", "promised_at": now.isoformat(), "tries": 0}
        value["items"] = (items + [item])[-KEEP:]
        _write(client_id, value)
    print(f"[{SERVICE_NAME}] client {client_id}: the characterization is owed ({', '.join(missing)}; {'the manager opens it' if opens else 'asked in the next conversation'})")
    return {"recorded": True, "id": item["id"], "opens": bool(opens)}


def characterization_missing(client_id: int) -> list:
    """What the manager still has to ask this client, for his own chat turn: the missing items of the open
    characterization that the client has not answered since. [] when nothing is open. Never raises."""
    try:
        item = next((i for i in _read(client_id).get("items") or []
                     if i.get("kind") == "characterization" and i.get("state") in ("opened", "ask_later")), None)
        if not item:
            return []
        from agents.interview_agent import captured_facts
        facts = captured_facts(client_id) or {}
        have = set(facts.get("fields") or {}) | ({"competitors_named"} if facts.get("competitors") else set())
        return [m for m in item.get("missing") or [] if m not in have]
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the open characterization was not read ({type(e).__name__})")
        return []


def characterization_done(client_id: int, now: datetime = None) -> bool:
    """Nothing is missing any more: the open characterization item is closed. True when one was."""
    now, closed = now or _now(), False
    with _lock:
        value = _read(client_id)
        for item in value.get("items") or []:
            if item.get("kind") == "characterization" and item.get("state") in CHARACTERIZATION_OPEN:
                item.update(state="done", done_at=now.isoformat())
                closed = True
        if closed:
            _write(client_id, value)
    return closed


def _found(client_id: int) -> dict:
    """What we already read from the client's own site, store and data (core/prescan, the STORED scan only)."""
    try:
        from core import prescan
        return prescan.for_prompt(prescan.stored(client_id))
    except Exception:
        return {}


def _characterization_opening(client_id: int, client: dict, item: dict, lang: str) -> str:
    """The manager's opening of a characterization: his own turn, or the fixed question when the turn fails or names a
    price. ONE question, about the first thing missing."""
    ask = next((m for m in item.get("missing") or [] if m in CHARACTERIZATION_ASK), "what_is_sold")
    who = (SPECIALIST_SUBJECT.get(item.get("from")) or TEAM).get(lang) or (SPECIALIST_SUBJECT.get(item.get("from")) or TEAM)["en"]
    fallback = (CHARACTERIZATION_ASK[ask].get(lang) or CHARACTERIZATION_ASK[ask]["he"]).format(who=who)
    try:
        import json
        from core import claude_json, manager_identity
        system = CHARACTERIZATION_OPENING_SYSTEM + manager_identity.prompt_line(manager_identity.for_client(client or {}, lang))
        payload = {"asked_of": who, "ask_about": ask, "client_knowledge": _knowledge(client_id), "found": _found(client_id),
                   "reply_language": lang}
        result = claude_json.safe_claude_json_call(
            claude_json.cached_system(system), json.dumps(payload, ensure_ascii=False, default=str),
            max_tokens=claude_json.CHAT_TURN_MAX_TOKENS, model=claude_json.CHAT_TURN_MODEL,
            effort=claude_json.CHAT_TURN_EFFORT, client_id=client_id, cost_category="claude_support")
        text = str((result or {}).get("opening") or "").strip()
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the characterization opening failed ({type(e).__name__}) - fixed question used")
        return fallback
    unread = []
    try:
        from core import prescan
        unread = prescan.unsupported_numbers(text, prescan.stored(client_id), also=payload["client_knowledge"])
    except Exception:
        pass
    if (not text or len(text) > OPENING_MAX_CHARS or text.count("?") + text.count("؟") > 1 or unread
            or any(s in text for s in ("₪", "$", "€"))):
        print(f"[{SERVICE_NAME}] client {client_id}: the characterization opening was unusable - fixed question used")
        return fallback
    return text


def _broken_words(client_id: int, item: dict) -> str:
    """What the owner is told when a promise of this item is not kept."""
    if item.get("kind") == "characterization":
        return (f"the {item.get('from')} chat's research is stopped by the missing characterization "
                f"({', '.join(item.get('missing') or [])}) and the account manager was to open it with the client")
    if item.get("kind") == "direction":
        return (f"the {item.get('from')} chat told the client the account manager would raise a standing brand "
                f"direction it proposed (\"{item.get('ask')}\")")
    return (f"the {item.get('from')} chat told the client the account manager would come back with pricing for "
            f"\"{item.get('ask') or item.get('card')}\"")


def promise_kept(client_id: int, topic: str, now: datetime = None) -> bool:
    """The thing reached the client: every open delivery promise on this topic
    is closed. True when one was. A promise already reported broken stays
    reported (the owner was told the truth at the time) and gets `kept_at`."""
    now, closed = now or _now(), False
    with _lock:
        value = _read(client_id)
        for item in value.get("items") or []:
            if item.get("kind") == "delivery" and item.get("topic") == topic and item.get("state") in ("promised", "broken"):
                closed = closed or item.get("state") == "promised"
                item.update(kept_at=now.isoformat(), **({"state": "kept"} if item.get("state") == "promised" else {}))
        _write(client_id, value)
    return closed


def _delivery_due(client_id: int, items: list, now: datetime) -> list:
    """Delivery promises past their bound: the owner is told, in the words a
    broken price promise gets, ONCE (the mark is stored on the item, so a
    restart or another instance does not say it twice)."""
    late = [i for i in items if i.get("kind") == "delivery" and i.get("state") == "promised"
            and _age(i.get("promised_at") or "", now) > int(i.get("due_seconds") or 0)]
    for item in late:
        try:
            _settle(client_id, item["id"], state="broken", broken_at=now.isoformat())
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: broken promise not marked ({type(e).__name__})")
            continue                                  # not marked = it would be said again every minute: say it next pass
        hours = round(int(item.get("due_seconds") or 0) / 3600, 1)
        _alert([f"client {client_id}: PROMISE NOT KEPT — the {item.get('from')} chat told the client {item.get('ask')}, "
                f"and nothing reached the client within {hours:g} hours. The client has NOT been told anything failed. "
                f"{item.get('remedy') or 'Keep it with the client by hand.'}"])
    return late


# ─── The manager's side: he opens it ─────────────────────────────────────────

def _claim(client_id: int, item_id: str, now: datetime):
    """The item, marked `opening`, for the ONE caller that may open it now."""
    with _lock:
        value = _read(client_id)
        for item in value.get("items") or []:
            if item.get("id") != item_id:
                continue
            if item.get("state") == "opening" and _age(item.get("claimed_at") or "", now) < LEASE_SECONDS:
                return None
            if item.get("state") not in ("waiting", "opening"):
                return None
            item.update(state="opening", claimed_at=now.isoformat(), tries=int(item.get("tries") or 0) + 1)
            _write(client_id, value)
            return dict(item)
    return None


def _settle(client_id: int, item_id: str, **fields):
    with _lock:
        value = _read(client_id)
        for item in value.get("items") or []:
            if item.get("id") == item_id:
                item.update(fields)
        _write(client_id, value)


def _specialist(persona: str, lang: str) -> str:
    return (SPECIALISTS.get(persona) or TEAM).get(lang) or (SPECIALISTS.get(persona) or TEAM)["en"]


def _has_number(text: str) -> bool:
    return any(ch.isdigit() for ch in text or "") or any(sign in (text or "") for sign in ("₪", "$", "€", "%"))


def _knowledge(client_id: int) -> dict:
    try:
        from core import client_knowledge
        return client_knowledge.profile(client_id, "general") or {}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: client knowledge unread ({type(e).__name__})")
        return {}


def _seen(client_id: int) -> dict:
    from core import state_claims
    return state_claims.seen(client_id)


def _opening(client_id: int, client: dict, item: dict, lang: str) -> str:
    """The manager's own turn: his opening words, or the fixed line when the
    turn fails or holds a number (the price is never the model's). What is
    live is never the model's either (core/state_claims): a sentence saying a
    campaign runs or a site is live with nothing seen behind it is removed."""
    fallback = (OPENING_FALLBACK.get(lang) or OPENING_FALLBACK["he"]).format(who=_specialist(item.get("from"), lang))
    try:
        import json
        from core import claude_json, manager_identity, state_claims
        state = _seen(client_id)
        system = OPENING_SYSTEM + state_claims.RULE + manager_identity.prompt_line(manager_identity.for_client(client or {}, lang))
        payload = {"asked_of": _specialist(item.get("from"), "en"), "client_asked": item.get("message") or "",
                   "wants": item.get("ask") or item.get("card") or "", "client_knowledge": _knowledge(client_id),
                   "seen_now": state_claims.block(state),
                   "what_follows": "card" if item.get("card") else "quote", "reply_language": lang}
        result = claude_json.safe_claude_json_call(
            claude_json.cached_system(system), json.dumps(payload, ensure_ascii=False, default=str),
            max_tokens=claude_json.CHAT_TURN_MAX_TOKENS, model=claude_json.CHAT_TURN_MODEL,
            effort=claude_json.CHAT_TURN_EFFORT, client_id=client_id, cost_category="claude_support")
        text = str((result or {}).get("opening") or "").strip()
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the opening turn failed ({type(e).__name__}) — fixed line used")
        return fallback
    if not text or len(text) > OPENING_MAX_CHARS or _has_number(text):
        print(f"[{SERVICE_NAME}] client {client_id}: the opening turn was unusable — fixed line used")
        return fallback
    text, removed = state_claims.guard(text, state)
    state_claims.report(client_id, "manager_opening", removed)
    return text or fallback


def _post(client_id: int, text: str) -> bool:
    from agents.client_agent import log_communication
    return bool(log_communication(client_id, "outbound", "dashboard_chat", text))


def _open(client_id: int, item: dict) -> dict:
    """Opens ONE claimed item in the manager's thread. Raises on failure."""
    from agents.client_agent import get_client
    client = get_client(client_id) or {}
    lang = _lang(client_id)
    if item.get("kind") == "characterization":
        # no card and no quote: the manager comes with ONE question, and the rest is asked as the conversation goes
        if not _post(client_id, _characterization_opening(client_id, client, item, lang)):
            raise RuntimeError("the opening question was not stored")
        return {"kind": "characterization"}
    if item.get("kind") == "direction":
        # fixed words, no model, no card: whose proposal it is, that nothing is decided, and the one question
        if not _post(client_id, _direction_opening(item, lang)):
            raise RuntimeError("the proposal was not stored")
        return {"kind": "direction"}
    opening = _opening(client_id, client, item, lang)
    if item.get("card"):
        from core import agent_actions
        out = agent_actions.propose(client_id, "client_chat", "general", {"name": item["card"], "params": {}},
                                    client=client, context={"language": lang}, by_code=True)
        card = out.get("card") or {}
        if not card:
            raise RuntimeError(f"card {item['card']} not opened ({out.get('error') or out.get('refuse') or 'no card'})")
        if not _post(client_id, opening):
            raise RuntimeError("the opening line was not stored")
        return {"card_id": card.get("id"), "kind": "card"}
    from agents import support_agent
    quote = support_agent._build_upgrade_proposal(client_id, client, support_agent._latest_lead(client_id), item.get("ask") or "")
    if not str(quote or "").strip():
        raise RuntimeError("the quote came back empty")
    if not _post(client_id, f"{opening}\n\n{quote}"):
        raise RuntimeError("the offer was not stored")
    return {"kind": "quote"}


def open_now(client_id: int, now: datetime = None) -> list:
    """The manager opens every commercial conversation he owes this client.
    [{"id", "state"}]. Never raises."""
    out = []
    try:
        waiting = [i for i in (_read(client_id).get("items") or []) if i.get("state") in ("waiting", "opening")]
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: unreadable ({type(e).__name__})")
        return out
    for listed in waiting:
        if listed.get("kind") == "characterization" and not _daytime(now or _now()):
            continue                                  # opened in the client's day; the day's bound still runs
        try:
            item = _claim(client_id, listed["id"], now or _now())
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: claim failed ({type(e).__name__})")
            continue
        if not item:
            continue
        try:
            done = _open(client_id, item)
            _settle(client_id, item["id"], state="opened", opened_at=_now().isoformat(), **done)
            print(f"[{SERVICE_NAME}] client {client_id}: the manager opened {item['topic']} in the main chat "
                  f"({round(_age(item.get('promised_at') or '', _now()))}s after the promise)")
            out.append({"id": item["id"], "state": "opened"})
        except Exception as e:
            failed = int(item.get("tries") or 0) >= MAX_TRIES
            print(f"[{SERVICE_NAME}] client {client_id}: opening {item['topic']} failed, try {item.get('tries')} "
                  f"({type(e).__name__}: {str(e)[:200]})")
            try:
                _settle(client_id, item["id"], state="failed" if failed else "waiting", error=f"{type(e).__name__}: {str(e)[:200]}")
            except Exception:
                pass
            if failed:
                _alert([f"client {client_id}: PROMISE NOT KEPT — {_broken_words(client_id, item)}, and opening it "
                        f"in the main chat failed {MAX_TRIES} times ({type(e).__name__}). Open it with the client by hand."])
            out.append({"id": item["id"], "state": "failed" if failed else "waiting"})
    return out


def run_due(budget_s: float = 40.0, now: datetime = None) -> dict:
    """The minute tick: every client with an opening still owed. Never raises."""
    started = time.monotonic()
    out = {"opened": [], "waiting": [], "failed": [], "overdue": []}
    try:
        rows = _db().table("app_settings").select("key,value").like("key", PREFIX + "%").execute().data or []
    except Exception as e:
        return {"error": type(e).__name__}
    for row in rows:
        value = row.get("value") if isinstance(row.get("value"), dict) else {}
        owed = [i for i in value.get("items") or [] if i.get("state") in ("waiting", "opening")]
        try:
            client_id = int(str(row["key"]).split(":", 1)[1])
        except (ValueError, IndexError):
            continue
        # a delivery promise (a report on its way) past its own bound: the same escalation as a price promise
        if _delivery_due(client_id, value.get("items") or [], now or _now()):
            out["overdue"].append(client_id)
        if not owed:
            continue
        if time.monotonic() - started > budget_s:
            out["waiting"].append(client_id)
            continue
        for result in open_now(client_id, now):
            out[result["state"] if result["state"] in out else "waiting"].append(client_id)
        for item in owed:
            # Still owed after this pass and past the limit: the owner hears it, once per item
            left = [i for i in (_safe_items(client_id)) if i.get("id") == item.get("id") and i.get("state") in ("waiting", "opening")]
            bound = CHARACTERIZATION_DUE_SECONDS if item.get("kind") == "characterization" else OVERDUE_SECONDS
            if left and _age(item.get("promised_at") or "", now or _now()) > bound and item["id"] not in _overdue_alerted:
                _overdue_alerted.add(item["id"])
                out["overdue"].append(client_id)
                _alert([f"client {client_id}: a promise is OPEN for more than "
                        f"{'24 hours' if item.get('kind') == 'characterization' else str(OVERDUE_SECONDS // 60) + ' minutes'} — "
                        f"{_broken_words(client_id, item)}, and it has not been opened yet "
                        f"({item.get('error') or 'no error recorded'})."])
    return out


def _safe_items(client_id: int) -> list:
    try:
        return _read(client_id).get("items") or []
    except Exception:
        return []


def owed(client_id: int) -> list:
    """What the manager still owes or recently opened — for the agents' data
    and the admin. Never raises."""
    return [{k: i.get(k) for k in ("id", "topic", "from", "state", "promised_at", "opened_at") if i.get(k)}
            for i in _safe_items(client_id) if i.get("kind") != "delivery"]      # a delivery promise is not the manager's to open
