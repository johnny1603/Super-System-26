"""THE CLIENT MUST NOT HIT A WALL ON SOMETHING THE SYSTEM CAN DO (the owner, 2026-12-07).

An agent never tells the client he cannot see something the system can read, and never sends him off to look
somewhere himself. Within what the package covers, the answer is always an answer.

"NO" HAS TWO REASONS ONLY, SAID IN THESE EXACT WORDS (REFUSAL, five languages):
    not_in_package    the request is outside the client's package
    credits_used_up   his credits for that kind of work are used up - CHECKED in code against governance.credits;
                      a model that claims it while credits are left is a gap, not a refusal
The model marks one in its `refusal` field; code writes the sentence. Any other refusal is a failure, not an answer.

A GENUINE GAP IS A TECHNICAL ESCALATION TO ITZIK, NOT THE CLIENT'S OBSTACLE. The agent's turn says he is getting it
sorted and will come back here with the answer (SORTING, fixed, five languages) and code:
  1. records the question as OWED to this client (`owed_answers:<client_id>`, app_settings);
  2. opens Itzik's request (core/technical_escalation.report) with the client's question and what was missing;
  3. when Itzik's request is closed (`settled`, called from technical_escalation._close), asks the SAME agent the
     SAME question again and posts the answer into that agent's chat with one fixed line that it is the answer to
     the earlier question (BACK). If the agent still cannot answer, nothing is posted and the question stays owed;
  4. an answer still owed after OWED_DAYS is told to the owner once (`sweep`, inside Itzik's own sweep).

A VAGUE "I CAN'T DO THAT FROM HERE" IS THE WORST OF ALL (`vague`): when the model wrote one without marking a gap
or a refusal, code treats the turn as a gap - drops those sentences and escalates. The patterns cover all five client
languages (he, en, fr, ar, ru); a phrasing they miss is still covered by the prompt.
NEVER RUN LIVE.
"""
import re
import secrets
from datetime import datetime, timedelta, timezone

SERVICE_NAME = "no_wall"
PREFIX = "owed_answers:"
KEEP = 40
OWED_DAYS = 2
PERSONA_AGENT = {"general": "johnny", "google": "yoav", "meta": "maya", "website": "uri", "media": "lior"}
REFUSALS = ("not_in_package", "credits_used_up")

SORTING = {
    "he": "זה בטיפול שלי עכשיו, ואחזור אליכם לכאן עם התשובה.",
    "en": "I'm getting this sorted now, and I'll come back to you here with the answer.",
    "fr": "Je m'en occupe maintenant, et je reviens vers vous ici avec la réponse.",
    "ar": "أنا أعمل على ذلك الآن، وسأعود إليكم هنا بالإجابة.",
    "ru": "Я уже этим занимаюсь и вернусь к вам сюда с ответом.",
}
REFUSAL = {
    "not_in_package": {
        "he": "זה לא כלול בחבילה שלכם.",
        "en": "This is not included in your package.",
        "fr": "Cela n'est pas inclus dans votre forfait.",
        "ar": "هذا غير مشمول في باقتكم.",
        "ru": "Это не входит в ваш пакет.",
    },
    "credits_used_up": {
        "he": "הקרדיטים שלכם לסוג העבודה הזה נוצלו.",
        "en": "Your credits for this kind of work are used up.",
        "fr": "Vos crédits pour ce type de travail sont épuisés.",
        "ar": "رصيدكم لهذا النوع من العمل قد استُنفد.",
        "ru": "Ваши кредиты на этот вид работы израсходованы.",
    },
}
# A CLIENT IS NEVER TOLD WORK IS UNDERWAY WHEN IT IS NOT (the owner, 2026-12-12). SORTING is a promise, and it is
# said ONLY when Itzik's request is PROVEN open (`open_gap` -> "opened": the work request came back `waiting`, or the
# same problem is already with him). When the request was refused, failed or could not be recorded, the client reads
# NOT_YET instead - no promise, no "being handled" - and the owner is told at once that nothing stands behind it.
NOT_YET = {
    "he": "את זה אני עדיין לא יודע לעשות, ואני לא אבטיח לכם מועד שאין לי.",
    "en": "This is something I can't do yet, and I won't promise you a date I don't have.",
    "fr": "C'est quelque chose que je ne sais pas encore faire, et je ne vous promettrai pas une date que je n'ai pas.",
    "ar": "هذا شيء لا أستطيع فعله بعد، ولن أعدكم بموعد لا أملكه.",
    "ru": "Этого я пока не умею, и не стану обещать срок, которого у меня нет.",
}
BACK = {
    "he": "חזרתי עם התשובה לשאלה ששאלתם: «{q}»",
    "en": "I'm back with the answer to your question: “{q}”",
    "fr": "Je reviens avec la réponse à votre question : « {q} »",
    "ar": "عدت إليكم بالإجابة عن سؤالكم: «{q}»",
    "ru": "Возвращаюсь с ответом на ваш вопрос: «{q}»",
}

# "I can't (do/run/see) that from here / yet", "I have no way", "check it yourself", "I'll refer you to the report"
VAGUE = re.compile("|".join((
    r"לא\s+(יכול|יכולה|יכולים|מסוגל|מסוגלת)\s+(\S+\s+){0,3}(מכאן|עדיין|כרגע|מהצד\s+שלי)",
    r"אין\s+לי\s+(עדיין\s+|כרגע\s+|עוד\s+)?(דרך|איך|אפשרות|גישה|יכולת)",
    r"(עוד\s+|עדיין\s+)?(לא|אינו|אינה)\s+(משהו\s+)?ש(אני\s+)?(יכול|יכולה)\s+(\S+\s+){0,2}(מכאן|עדיין|כרגע)",
    r"(תבדקו|בדקו|תסתכלו|הסתכלו|תיכנסו|היכנסו|תעיינו|עיינו)\s+(בעצמכם|ב(דוח|דו\"ח|דו״ח|קובץ|מסמך))",
    r"(מפנה|אפנה|הפניתי)\s+אתכם\s+ל",
    r"\b(can't|cannot|can not|unable to|not able to)\b[^.!?\n]{0,60}\b(from here|yet|right now|at the moment|on my end)\b",
    r"\bnot something I can\b",
    r"\bI (don't|do not) have (access|a way)\b",
    r"\b(check|look (it )?up|look at)\b[^.!?\n]{0,30}\byourself\b",
    r"\b(refer|point) you to the (report|document|file)\b",
    # French
    r"\b(je ne peux pas|je ne pourrai pas|je ne suis pas en mesure de|impossible pour moi de)\b[^.!?\n]{0,60}"
    r"(d'ici|d’ici|pour l'instant|pour l’instant|pour le moment|encore|de mon côté)",
    r"\bje n[’']ai pas (accès|de moyen|la possibilité)\b",
    r"\b(vérifiez|consultez|regardez)\b[^.!?\n]{0,30}\b(vous-même|par vous-même|le rapport|le document|le fichier)\b",
    # Arabic
    r"(لا أستطيع|لا يمكنني|لا أقدر على|ليس بإمكاني|لا أتمكن من)[^.!؟?\n]{0,60}(من هنا|بعد|حاليًا|حاليا|الآن|من جهتي)",
    r"ليس\s+لدي\s+(وصول|طريقة|إمكانية|صلاحية)",
    r"(تحققوا|تحقق|راجعوا|راجع|انظروا|اطلعوا)[^.!؟?\n]{0,30}(بأنفسكم|بنفسك|في التقرير|في الملف|في المستند)",
    # Russian
    r"(не могу|не смогу|не в состоянии|нет возможности)[^.!?\n]{0,60}(отсюда|пока|сейчас|на данный момент|с моей стороны)",
    r"у\s+меня\s+нет\s+(доступа|возможности|способа)",
    r"(проверьте|посмотрите|загляните)[^.!?\n]{0,30}(сами|самостоятельно|в отч[её]те|в документе|в файле)",
)), re.IGNORECASE)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _lang(lang: str) -> str:
    return lang if lang in SORTING else "he"


def vague(text: str) -> bool:
    return bool(VAGUE.search(text or ""))


def _sentences(text: str) -> list:
    return [p for p in re.split(r"(?<=[.!?…؟])\s+|\n+", text or "") if p.strip()]


def without_walls(text: str) -> str:
    """The reply without any sentence that is a wall (a vague can't, or sending the client off to look)."""
    return " ".join(p for p in _sentences(text) if not vague(p)).strip()


def credits_used_up(client_id: int) -> bool:
    """True only when the count says so. An unset unit, an unreadable count, credits left -> False."""
    try:
        from core import governance
        c = governance.credits(client_id) or {}
        return c.get("left") is not None and float(c["left"]) <= 0
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: credits not read ({type(e).__name__})")
        return False


def refusal_of(client_id: int, result: dict) -> str:
    """The refusal the model marked, if it stands: "" | "not_in_package" | "credits_used_up"."""
    marked = str((result or {}).get("refusal") or "").strip()
    if marked == "not_in_package":
        return marked
    if marked == "credits_used_up" and credits_used_up(client_id):
        return marked
    return ""


def with_refusal(reply: str, kind: str, lang: str) -> str:
    """The exact words, once, and nothing vague next to them."""
    line = REFUSAL[kind][_lang(lang)]
    kept = " ".join(p for p in _sentences(without_walls(reply)) if p.strip() != line).strip()
    return f"{line} {kept}".strip()


def with_sorting(reply: str, lang: str) -> str:
    """A gap: whatever the reply said that is useful stays; the wall goes; the fixed promise closes it."""
    line = SORTING[_lang(lang)]
    kept = " ".join(p for p in _sentences(without_walls(reply)) if p.strip() != line).strip()
    return f"{kept}\n\n{line}".strip()


def with_not_yet(reply: str, lang: str) -> str:
    """A gap whose request did NOT open: what was useful stays, the wall goes, and the closing line promises nothing."""
    line = NOT_YET[_lang(lang)]
    promise = SORTING[_lang(lang)]
    kept = " ".join(p for p in _sentences(without_walls(reply)) if p.strip() not in (line, promise)).strip()
    return f"{kept}\n\n{line}".strip()


def closing(reply: str, item: dict, lang: str) -> str:
    """The reply of a gap turn: the promise only when the request behind it is proven open."""
    return with_sorting(reply, lang) if (item or {}).get("opened") else with_not_yet(reply, lang)


def guard(client_id: int, persona_id: str, message: str, reply: str, result: dict, lang: str) -> str:
    """Every chat turn, before its follow-up is decided. A marked refusal that stands -> the exact words. A marked
    refusal that does not stand, or a vague wall with nothing marked -> the turn becomes a gap (escalated by the
    follow-up). Returns the reply. Never raises."""
    try:
        result = result if isinstance(result, dict) else {}
        kind = refusal_of(client_id, result)
        if kind:
            result["capability_gap"] = ""
            return with_refusal(reply, kind, lang)
        marked = str(result.get("refusal") or "").strip()
        if marked and not str(result.get("capability_gap") or "").strip():
            result["capability_gap"] = f"refused as {marked} but that does not hold"
        if (vague(reply) and not str(result.get("capability_gap") or "").strip()
                and not result.get("handoff_topic") and not result.get("out_of_scope")):
            result["capability_gap"] = "the reply said it could not do this (a vague refusal)"
            print(f"[{SERVICE_NAME}] client {client_id} ({persona_id}): a vague refusal became a gap")
        return reply
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: guard skipped ({type(e).__name__})")
        return reply


# ─── What is owed ────────────────────────────────────────────────────────────

def _read(client_id: int) -> list:
    from core import work_requests
    value = work_requests._read(f"{PREFIX}{int(client_id)}")
    return value if isinstance(value, list) else []


def _write(client_id: int, items: list):
    from core import work_requests
    work_requests._write(f"{PREFIX}{int(client_id)}", items[-KEEP:])


def clients_with_items() -> list:
    """Client ids that have an owed-answers record (the owner's and the operator's views). Never raises."""
    try:
        from core import work_requests
        rows = (work_requests._db().table("app_settings").select("key").like("key", PREFIX + "%").execute().data) or []
        return sorted(int(r["key"][len(PREFIX):]) for r in rows if str(r.get("key") or "")[len(PREFIX):].isdigit())
    except Exception as e:
        print(f"[{SERVICE_NAME}] the owed-answer records were not listed ({type(e).__name__})")
        return []


def owed(client_id: int) -> list:
    try:
        return [i for i in _read(client_id) if i.get("status") == "owed"]
    except Exception:
        return []


_coming_back = {}            # thread-free marker: the question being re-asked -> True when it was a gap again


def _is_open(record: dict) -> bool:
    """Is Itzik's request really with him? `waiting` = queued for his sweep; `done` with `already_reported` = the
    same problem is already in his hands. Refused, failed, or no record id = no."""
    record = record if isinstance(record, dict) else {}
    if not record.get("id"):
        return False
    if record.get("status") == "waiting":
        return True
    state = str(((record.get("output") or {}).get("state")) or ((record.get("result") or {}).get("state")) or "")
    return record.get("status") == "done" and state == "already_reported"


def _not_opened(client_id: int, persona_id: str, item: dict, why: str):
    """The owner hears it now, once per question: a client asked, the agent could not do it, and NOTHING is open."""
    try:
        from core import chat_fallback
        chat_fallback.alert_once(
            "owed_answer", client_id, f"gap_not_opened:{item.get('key') or item.get('id')}",
            f"[GAP WITH NOTHING BEHIND IT] client {client_id} asked the {persona_id} chat: "
            f"\"{str(item.get('question') or '')[:300]}\". The agent could not do it ({item.get('gap') or 'no reason given'}) "
            f"and the request to Itzik did NOT open ({why}). The client was told plainly that it cannot be done yet - "
            f"no promise was made. Nothing is being worked on until you act.", days=7)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the owner was not told a gap has nothing behind it ({type(e).__name__})")


def open_gap(client_id: int, persona_id: str, message: str, gap: str, lang: str = "he") -> dict:
    """The question is owed and Itzik has it. The same question already owed -> nothing new. Never raises.
    The returned item carries "opened": True ONLY when his request is proven open (`_is_open`) - the caller says the
    promise on that and on nothing else. {} / "opened" False = no promise."""
    try:
        if not client_id:
            return {}
        from core import chat_fallback
        key = chat_fallback.question_key(message)
        if key in _coming_back:
            _coming_back[key] = True               # re-asked after Itzik and it is STILL a gap
            return {}
        items = _read(client_id)
        same = next((i for i in items if i.get("status") == "owed" and i.get("key") == key), None)
        if same:
            return {**same, "opened": bool(same.get("request_id"))}
        item = {"id": secrets.token_hex(4), "key": key, "persona": persona_id, "lang": _lang(lang),
                "question": str(message or "")[:600], "gap": str(gap or "")[:300], "at": _now().isoformat(),
                "status": "owed", "tries": 0}
        from core import technical_escalation
        record = technical_escalation.report(
            PERSONA_AGENT.get(persona_id, "johnny"), client_id,
            f"[OWED ANSWER {item['id']}] A CLIENT IS WAITING. Client {client_id} asked the {persona_id} chat: "
            f"\"{item['question']}\". The agent could not answer it: {item['gap'] or 'no reason given'}. "
            f"Find out why the agent could not do this and fix it (a read that is not reaching the chat, a missing "
            f"tool, a broken connection) so the same question can be answered. The client will be asked again "
            f"automatically when you are done.")
        if not _is_open(record):
            why = (f"{record.get('status') or 'no record'}"
                   + (f": {record.get('refusal')}" if record.get("refusal") else "")
                   + (f": {record.get('error')}" if record.get("error") else ""))
            item.update(status="not_opened", why=why[:200])
            _not_opened(client_id, persona_id, item, why)
            try:
                items.append(item)
                _write(client_id, items)
            except Exception as e:
                print(f"[{SERVICE_NAME}] client {client_id}: the unopened gap was not recorded ({type(e).__name__})")
            return {**item, "opened": False}
        item["request_id"] = record.get("id") or ""
        items.append(item)
        _write(client_id, items)                   # not written = not owed = nobody comes back: then no promise either
        return {**item, "opened": True}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the owed answer was not recorded ({type(e).__name__})")
        try:
            _not_opened(client_id, persona_id, {"key": "unrecorded", "question": message, "gap": gap},
                        f"the owed answer could not be recorded ({type(e).__name__})")
        except Exception:
            pass
        return {}


def _ask_again(client_id: int, item: dict) -> str:
    """The same agent, the same question, now. "" when it is still a gap."""
    from agents import support_agent
    key = item.get("key")
    _coming_back[key] = False
    try:
        if item.get("persona") == "general":
            out = support_agent.answer_support_question(client_id, item["question"])
        else:
            out = support_agent.answer_persona_question(client_id, item.get("persona"), item["question"])
        if _coming_back.get(key) or out.get("needs_human_followup"):
            return ""
        return str(out.get("reply") or "").strip()
    finally:
        _coming_back.pop(key, None)


def _post(client_id: int, persona: str, text: str):
    from agents.client_agent import log_communication
    from agents.support_agent import persona_channel
    log_communication(client_id, "outbound", persona_channel(persona), text)


def settled(client_id, request_id: str, status: str, produced: dict = None) -> bool:
    """Itzik closed a request. When it was an owed answer: ask again and come back. Never raises."""
    try:
        if not client_id or not request_id:
            return False
        items = _read(client_id)
        item = next((i for i in items if i.get("request_id") == request_id and i.get("status") == "owed"), None)
        if not item:
            return False
        item["tries"] = int(item.get("tries") or 0) + 1
        item["itzik"] = str((produced or {}).get("answer") or "")[:500]
        answer = _ask_again(int(client_id), item)
        if answer:
            q = item["question"] if len(item["question"]) <= 120 else item["question"][:117] + "..."
            _post(int(client_id), item.get("persona") or "general", BACK[_lang(item.get("lang"))].format(q=q) + "\n\n" + answer)
            item.update(status="answered", answered_at=_now().isoformat())
        _write(int(client_id), items)
        return bool(answer)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: coming back failed ({type(e).__name__})")
        return False


def sweep(client_ids=None) -> int:
    """An answer still owed after OWED_DAYS: the owner is told once. Returns how many were told."""
    told = 0
    try:
        from core import chat_fallback, work_requests
        if client_ids is None:
            rows = work_requests._db().table("app_settings").select("key").like("key", PREFIX + "%").execute().data or []
            client_ids = [int(r["key"][len(PREFIX):]) for r in rows if r["key"][len(PREFIX):].isdigit()]
        cutoff = (_now() - timedelta(days=OWED_DAYS)).isoformat()
        for client_id in client_ids:
            items = _read(client_id)
            changed = False
            for item in items:
                if item.get("status") == "owed" and item.get("at", "") < cutoff and not item.get("owner_told"):
                    chat_fallback.alert_once(
                        "owed_answer", client_id, f"owed_answer:{item['id']}",
                        f"[AN ANSWER IS OWED] client {client_id} asked the {item.get('persona')} chat on "
                        f"{item['at'][:10]}: \"{item['question'][:300]}\" - still not answered "
                        f"(Itzik's request {item.get('request_id') or 'not opened'}, tried {item.get('tries', 0)}x).",
                        days=30)
                    item["owner_told"] = _now().isoformat()
                    told, changed = told + 1, True
            if changed:
                _write(client_id, items)
    except Exception as e:
        print(f"[{SERVICE_NAME}] sweep failed ({type(e).__name__})")
    return told


RULE = """

NO WALLS (the owner, 2026-12-07). The client never hits a wall on something the system can do. Never tell him you
cannot see or check something the data in front of you holds, and never send him off to look somewhere himself (a
report, a document, a file, a tool, another screen) - answer it here, in plain sentences.
"NO" HAS TWO REASONS ONLY: the request is outside his package, or his credits for that kind of work are used up
(account_state.credits left 0). Then set "refusal" to exactly "not_in_package" or "credits_used_up" - the system
writes the sentence in its exact words; you add what he CAN have. Any other refusal is a failure, not an answer.
"I can't do that from here" is the worst answer of all: never write it.
WHEN YOU GENUINELY LACK THE CAPABILITY (no data, no action, no card covers it): answer what you can from the data,
then set "capability_gap" to a short ENGLISH note of what was missing. The system passes it to the engineer, tells the
client you are getting it sorted and will come back here with the answer, and brings the answer when it is fixed. So
never write "I can't", never promise a time yourself, and never say it went to a team."""
