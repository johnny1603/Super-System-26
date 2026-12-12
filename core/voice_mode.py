"""A turn that arrived BY VOICE (core/voice_session), for the client agents' own code to read.

Speech is misheard. While a voice turn runs, NOTHING is approved, cancelled, stopped, undone or started on a spoken
word - enforced where those things happen, not in a prompt:
- `agent_actions.decide`      refuses (the click's own function: nothing gets past it);
- `chat_approval.fast_turn`   never reads a spoken "yes" as the click;
- `chat_approval.decide_from_chat` answers with the fixed line below instead of deciding;
- `agent_actions._propose_now` never starts a runs-on-ask action: it becomes an ordinary card that waits in writing.
Research that is inside the package still starts by itself, as it does in writing: it is not an approval.

The model is also TOLD it is speaking (`for_model`), so it answers the way a person talks. That part is a prompt and
is only as good as a prompt; the four points above do not depend on it.
"""
import contextvars
import re
from contextlib import contextmanager

_on = contextvars.ContextVar("uallak_voice_turn", default=False)
# THE WORK, SAID WHILE IT HAPPENS (2026-12-08, the owner: "the problem is not the wait, it is the silence"). While a
# spoken turn runs, a reader that learns a real fact on the way (how many search phrases it found, how many are on
# page one) calls `narrate(key, **facts)`; core/voice_session turns it into his spoken line and says it while he works.
# Only what actually happened: a reader narrates what it READ, never what it hopes to find. Once per key per turn.
_narrator = contextvars.ContextVar("uallak_voice_narrator", default=None)

NOTE = ("THIS TURN IS SPOKEN: the client is talking to you in a live voice conversation and your reply is read aloud, "
        "word for word. Answer the way a person speaks: two or three short sentences, no lists, no headings, no symbols, "
        "no web addresses, numbers said simply. Nothing is approved, cancelled, stopped or started by voice: if the "
        "client says yes, approve, cancel or stop, tell them in one sentence that this is done in writing, with the "
        "button on the card in the chat, and never say that something was approved or started because of what they "
        "said. Return no card_decision. YOUR ACTIONS ARE ALL STILL YOURS IN A CALL: when the client asks for "
        "something one of your available_actions does, propose it exactly as you would in writing (proposed_action) - "
        "the card is opened and waits in the written chat for their click. In `reply` say in one short sentence WHAT "
        "you prepared; do not explain where it is or how to approve it - a fixed sentence is spoken right after your "
        "words saying the card is waiting in the chat and that one click there runs it. Never say it is running, "
        "done or approved. Never say you have no action, no card or no way to do it because this is a call. What the client said reached you as a TRANSCRIPTION of speech: see SPOKEN TURNS. "
        "When the client asked something concrete, your reply IS the answer to it: no greeting, no 'how are you', no "
        "'what is on your mind' - he just told you. 'said_while_you_worked' are the lines you ALREADY said aloud in "
        "this turn while you were checking (what you were looking at, what you saw on the way): never repeat them and "
        "never say again that you are checking - continue from them straight into the answer. "
        "ONE SPOKEN PIECE: `reply` is at most " + "240" + " characters - two or three short sentences, the heart of "
        "the answer first. When the answer truly needs more, stop at the end of a sentence and set \"voice_more\": "
        "true: you will be asked for the next piece while this one is being spoken. Never a question about how the "
        "client is, never a social opener - answer and keep moving.")
# THE LENGTH OF ONE SPOKEN PIECE (2026-12-08, the owner's own solution): the point is a shorter WAIT - he opens his
# mouth after writing one short piece, not after assembling a monologue. 240 characters = two or three short
# sentences, about 15 seconds heard in Hebrew; written by the model in a second or two. A longer answer comes as
# consecutive pieces, each written while the one before is spoken (`next_piece`), at most MAX_PIECES in one answer.
CHUNK_MAX_CHARS = 240
MAX_PIECES = 5
NEXT_PIECE = ("CONTINUE THE SPOKEN ANSWER. `already_said` is what you have said aloud in this answer so far. Write ONLY "
              "the next piece in `reply`: at most 240 characters, two or three short sentences, continuing naturally "
              "from where you stopped - never repeating, never re-introducing the subject, never a question to the "
              "client. Set \"voice_more\": true only if yet another piece is truly needed after this one. No cards, "
              "no proposed_action, no card_decision, nothing else changes.")

# A greeting / thanks / "ok" said IN A CALL (replaces chat_route.SIMPLE_NOTE there). The call already opened with his
# greeting, and a client who says "good morning, Uri" is usually one breath away from his question: a question back
# ("how are you? what's on the agenda?") talks over it and sends him round a loop (the owner's call of 2026-12-08).
SMALL_TALK_NOTE = ("This message is small talk said in a LIVE CALL that already opened with your greeting. Answer in "
                   "a few words, warmly, in the client's language: return the greeting once, or take the thanks "
                   "lightly. NO question of any kind - never 'how are you', never 'what's on the agenda', never 'how "
                   "can I help': the client is about to tell you. A thanks, 'got it' or 'ok' ENDS the topic: answer "
                   "in a few words and stop - never say you will check, look into or research anything, start "
                   "nothing. No facts about the account, no offer, no card.")

# HOW A TURN ARRIVED is a property of the turn itself: client_communications.via = "voice" (agents/client_agent.
# log_communication sets it for everything stored while a voice turn runs; a typed turn has none). The audio is NOT
# stored - only the text. This is decided (owner, 2026-12-07), not provisional.
VIA = "voice"

# What the marking means, for every agent that reads history (brace-free: it is concatenated into prompt templates).
SPOKEN_RULE = """

IN A VOICE CALL (voice_conversation is present) you are in the MIDDLE of a live call: the greeting was already said
when the call opened. Never greet again, never introduce yourself, never ask what the client wants to talk about -
answer what was just said. When you could not make out part of it, answer the part you did understand first and only
then ask about the part you missed.

SPOKEN TURNS. An entry of conversation_history with "spoken": true was SAID in a voice conversation, not typed (and
when voice_conversation is present, so is the message you are answering now). It is the same conversation: remember
it and build on it exactly like a typed turn. But the client's spoken words reached you as a transcription and can
contain mishearings. When a spoken line of the client reads as nonsense, or contradicts something you already know
about the business (their record, account_state, what they wrote earlier), treat it as a possible transcription
error: do not act on it and do not repeat it as a fact - ask about that point naturally, as part of the
conversation, the way a person who did not quite catch something would. Never tell the client what they said was
wrong, never quote the odd words back at them, never mention transcription or a recording.
"""


def spoken(row: dict) -> bool:
    """Was this stored turn said aloud?"""
    return (row or {}).get("via") == VIA

IN_WRITING = {
    "he": "אישורים נעשים רק בכתב. הכרטיס מחכה לכם בצ'אט, עם הכפתור.",
    "en": "Approvals are done in writing only. The card is waiting for you in the chat, with its button.",
    "fr": "Les validations se font uniquement par écrit. La carte vous attend dans le chat, avec son bouton.",
    "ar": "الموافقات تتم كتابةً فقط. البطاقة بانتظاركم في المحادثة مع زرّها.",
    "ru": "Одобрение даётся только письменно. Карточка ждёт вас в чате, с кнопкой.",
}


def active() -> bool:
    return bool(_on.get())


@contextmanager
def on():
    token = _on.set(True)
    try:
        yield
    finally:
        _on.reset(token)


def for_model() -> dict:
    """The block the chat payload carries during a voice turn; {} otherwise. `said_while_you_worked` is the LIVE list
    of what was said aloud in this turn: it is read when the payload is sent, after the reads narrated."""
    if not active():
        return {}
    narrator = _narrator.get()
    return {"voice_conversation": NOTE, **({"said_while_you_worked": narrator["said"]} if narrator else {})}


@contextmanager
def narrating(say, said: list):
    """While a spoken turn runs: `say(key, facts)` receives what the readers learn; `said` is what was spoken."""
    state = {"say": say, "said": said, "keys": set(), "more": None}
    token = _narrator.set(state)
    try:
        yield state
    finally:
        _narrator.reset(token)


def remember(result, system, data, model, client_id):
    """Called with the chat turn's model answer: in a spoken turn whose answer says `voice_more`, what is needed to
    write the next piece is kept (the same prompt and data - nothing is read again). Returns the result unchanged."""
    state = _narrator.get()
    if state is not None and active() and isinstance(result, dict):
        state["more"] = ({"system": system, "data": data, "model": model, "client_id": client_id}
                         if result.get("voice_more") else None)
    return result


def next_piece(more: dict, already_said: list) -> dict:
    """{"reply", "more"}: the next spoken piece, written from the SAME prompt and data as the answer it continues.
    One model call; raises what the call raises (the caller stops the answer there)."""
    import json
    from core.claude_json import safe_claude_json_call
    data = str(more["data"]) + "\n\n" + json.dumps({"voice_next_piece": NEXT_PIECE, "already_said": list(already_said)},
                                                   ensure_ascii=False)
    out = safe_claude_json_call(more["system"], data, max_tokens=700, model=more["model"], client_id=more["client_id"],
                                cost_category="claude_support", retry_empty=False, json_retry=False) or {}
    return {"reply": str(out.get("reply") or ""), "more": bool(out.get("voice_more"))}


# What he says while a reader works, per key: `about` = what the client's question must touch for the line to be worth
# saying (a positions read runs on every turn of Uri's - he does not recite it when the client asked for an article);
# `forms` by count. Every number is the reader's own count; nothing here is ever estimated.
_ABOUT_SEARCH = re.compile(r"ביטוי|מילות? מפתח|מילים|גוגל|חיפוש|עמוד (ה)?ראשון|מקום|דירוג|מדורג|ממוקם|מופיע|"
                           r"keyword|phrase|rank|position|google|search|page one|first page|"
                           r"mots?[- ]cl|classement|recherche|position|"
                           r"كلم|ترتيب|جوجل|غوغل|بحث|الصفحة الأولى|"
                           r"ключев|позици|поиск|гугл|google|первой страниц", re.I)
NARRATION = {
    "search_phrases": {"about": _ABOUT_SEARCH, "forms": {
        "many": {"he": "יש פה {n} ביטויים שהאתר שלך מופיע בהם בגוגל.",
                 "en": "There are {n} search phrases your site shows up for on Google.",
                 "fr": "Il y a {n} expressions pour lesquelles votre site apparaît sur Google.",
                 "ar": "هناك {n} عبارة بحث يظهر لها موقعك في جوجل.",
                 "ru": "Есть {n} поисковых фраз, по которым ваш сайт появляется в Google."}}},
    "page_one": {"about": _ABOUT_SEARCH, "forms": {
        "none": {"he": "בעמוד הראשון אין עדיין אף אחד מהם.",
                 "en": "None of them is on page one yet.",
                 "fr": "Aucune n'est encore en première page.",
                 "ar": "لا توجد أي منها في الصفحة الأولى بعد.",
                 "ru": "Ни одной из них пока нет на первой странице."},
        "one": {"he": "אחד מהם כבר בעמוד הראשון.",
                "en": "One of them is already on page one.",
                "fr": "L'une d'elles est déjà en première page.",
                "ar": "واحدة منها في الصفحة الأولى بالفعل.",
                "ru": "Одна из них уже на первой странице."},
        "many": {"he": "{n} מהם בעמוד הראשון.",
                 "en": "{n} of them are on page one.",
                 "fr": "{n} d'entre elles sont en première page.",
                 "ar": "{n} منها في الصفحة الأولى.",
                 "ru": "{n} из них на первой странице."}}},
}


def narration_line(key: str, facts: dict, lang: str, heard: str) -> str:
    """The spoken line for one thing a reader learned; "" when it is not worth saying for THIS question."""
    spec = NARRATION.get(key)
    if not spec or not spec["about"].search(str(heard or "")):
        return ""
    n = facts.get("n")
    if n is None:
        form = "many"
    else:
        n = int(n)
        if key == "search_phrases" and n <= 0:
            return ""                                   # nothing read: there is nothing to say
        form = "none" if n == 0 else "one" if n == 1 else "many"
    table = spec["forms"].get(form) or spec["forms"]["many"]
    return (table.get(lang) or table["he"]).format(n=n)


def narrate(key: str, **facts) -> None:
    """A reader learned something real on the way. Nothing outside a spoken turn; never raises; once per key."""
    narrator = _narrator.get()
    if not narrator or key in narrator["keys"]:
        return
    narrator["keys"].add(key)
    try:
        narrator["say"](key, facts)
    except Exception as e:
        print(f"[voice_mode] a narration was not passed on ({type(e).__name__})")


def in_writing(lang: str) -> str:
    return IN_WRITING.get(lang) or IN_WRITING["he"]
