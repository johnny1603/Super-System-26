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
from contextlib import contextmanager

_on = contextvars.ContextVar("uallak_voice_turn", default=False)

NOTE = ("THIS TURN IS SPOKEN: the client is talking to you in a live voice conversation and your reply is read aloud, "
        "word for word. Answer the way a person speaks: two or three short sentences, no lists, no headings, no symbols, "
        "no web addresses, numbers said simply. Nothing is approved, cancelled, stopped or started by voice: if the "
        "client says yes, approve, cancel or stop, tell them in one sentence that this is done in writing, with the "
        "button on the card in the chat, and never say that something was approved or started because of what they "
        "said. Return no card_decision.")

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
    """The block the chat payload carries during a voice turn; {} otherwise."""
    return {"voice_conversation": NOTE} if active() else {}


def in_writing(lang: str) -> str:
    return IN_WRITING.get(lang) or IN_WRITING["he"]
