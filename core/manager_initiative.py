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


def characterization_owed(client_id: int, from_persona: str, missing: list, now: datetime = None) -> dict:
    """The organic research of a client with no site cannot start: the client file lacks the characterization
    (core/seo_newsite, the gate). Recorded here as something the ACCOUNT MANAGER owes - never a form from the
    specialist - and the owner is told once. One open item at a time.
    NOT OPENED AUTOMATICALLY YET: the tick ignores this kind (state "owed"), because the manager's own opening of a
    characterization is not wired - the owner sees the alert and the manager runs it."""
    now = now or _now()
    missing = [str(m)[:40] for m in missing or []][:8]
    with _lock:
        value = _read(client_id)
        items = list(value.get("items") or [])
        for item in items:
            if item.get("kind") == "characterization" and item.get("state") == "owed":
                item["missing"] = missing
                _write(client_id, value)
                return {"recorded": False, "why": "already_owed", "id": item.get("id")}
        item = {"id": uuid.uuid4().hex[:12], "kind": "characterization", "topic": "characterization", "from": from_persona or "",
                "ask": "the deep characterization is missing: " + ", ".join(missing), "missing": missing, "state": "owed",
                "promised_at": now.isoformat()}
        value["items"] = (items + [item])[-KEEP:]
        _write(client_id, value)
    try:
        from core import chat_fallback
        chat_fallback.alert_once(
            SERVICE_NAME, client_id, "characterization_owed",
            f"[CHARACTERIZATION OWED] client {client_id} has no site (or a new one) and the organic research cannot start: "
            f"the client file does not hold {', '.join(missing)}. The account manager runs the characterization with the "
            f"client; nothing was said to the client by this record.", DEDUP_DAYS)
    except Exception as e:
        print(f"[{SERVICE_NAME}] characterization alert failed ({type(e).__name__})")
    return {"recorded": True, "id": item["id"]}


def characterization_done(client_id: int, now: datetime = None) -> bool:
    """The gate passed: the open characterization item is closed. True when one was."""
    now, closed = now or _now(), False
    with _lock:
        value = _read(client_id)
        for item in value.get("items") or []:
            if item.get("kind") == "characterization" and item.get("state") == "owed":
                item.update(state="done", done_at=now.isoformat())
                closed = True
        if closed:
            _write(client_id, value)
    return closed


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
    from agents import support_agent
    from agents.client_agent import get_client
    client = get_client(client_id) or {}
    lang = _lang(client_id)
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
                _alert([f"client {client_id}: PROMISE NOT KEPT — the {item.get('from')} chat told the client the account "
                        f"manager would come back with pricing for \"{item.get('ask') or item.get('card')}\", and opening it "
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
            if left and _age(item.get("promised_at") or "", now or _now()) > OVERDUE_SECONDS and item["id"] not in _overdue_alerted:
                _overdue_alerted.add(item["id"])
                out["overdue"].append(client_id)
                _alert([f"client {client_id}: a promise is OPEN for more than {OVERDUE_SECONDS // 60} minutes — the "
                        f"{item.get('from')} chat said the account manager would come back with pricing for "
                        f"\"{item.get('ask') or item.get('card')}\" and it has not been opened yet "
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
