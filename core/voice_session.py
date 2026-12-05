"""Real voice conversation with an agent: ONE BRAIN (the owner's ruling, 2026-12-06; docs/VOICE.md).

The vendor's agent is the voice layer only - speech in, speech out, turn taking, interruption. Its "model" is THIS
server (their documented "custom LLM": an OpenAI-style chat completions endpoint that answers as a stream). Every turn
arrives here as the transcribed text, runs the real uallak agent with its state and tools, and the text we return is
what is spoken - word for word, nothing of theirs rewrites it. There is no second agent brain to maintain.

WHAT MUST HOLD (each is enforced here, not in a prompt):
- IDENTITY. The session is minted by our server after the session check (`start`): the vendor's signed address plus
  OUR signed token (which agent, which client, which session, until when). The browser only carries the token; a
  client id, an agent or a session named by the browser is never read. The vendor's call is accepted only with the
  header secret it was configured with AND a valid token.
- ONE RECORD. The brain's own entry point stores the turn (what was heard, what was answered) in the same history
  as the written chat, marked as voice. A fixed line WE speak instead of an answer is stored too.
- NO APPROVAL BY VOICE. Speech is misheard. The brain is called with `voice=True`: a spoken yes approves nothing,
  nothing is submitted, cancelled or changed; a card it opens waits in the chat.
- A CAP. One conversation is at most MAX_SESSION_SECONDS; a day at most the admin setting `voice_daily_minutes_cap`
  (an internal safety valve, said only when hit).
- METERED from the first version: every conversation and every read-aloud is a cost row (`core/voice_meter`).

WHO MAY TALK: `core/voice_agents.open_for` - Itzik for the owner (admin session, no client); the seven client agents
only for a client the owner opened (`voice_open_client_ids`, default 27: his own test account). The gate is per
CLIENT; every other client stays closed until the privacy policy covers voice. A client agent's brain is its own
chat window's whole turn (`set_client_brain`: the same guards, the same history), run under `core/voice_mode`.

NEVER RUN LIVE. What the vendor documents and what we only assume is listed in docs/VOICE.md.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone

SERVICE_NAME = "voice_session"
PREFIX = "voice_session:"
MAX_SESSION_SECONDS = 15 * 60
TOKEN_GRACE_SECONDS = 90
WAIT_SECONDS = 25                 # how long a spoken turn waits for the brain before the fixed "still working" line
KEEPALIVE_SECONDS = 2.0
SPOKEN_MAX_CHARS = 700
HEADER = "X-Uallak-Voice"
SESSION_KEEP_HOURS = 24           # a session row older than this is removed; its figures are in the voice log
DAILY_CAP_SETTING = "voice_daily_minutes_cap"
DAILY_CAP_DEFAULT = 60

# Fixed lines WE speak (Hebrew first; the other languages when stage 2 opens). Each one that is spoken is stored.
STILL_WORKING = "זה לוקח לי קצת יותר זמן. אני ממשיך לעבוד, והתשובה תופיע בצ'אט."
STILL_ON_PREVIOUS = "אני עדיין על הבקשה הקודמת. התשובה תופיע בצ'אט."
CARD_IN_CHAT = "שמתי כרטיס בצ'אט."
REST_IN_CHAT = "ההמשך כתוב בצ'אט."
NOT_HEARD = "לא שמעתי. אפשר לחזור על זה?"
TIME_IS_UP = "הגענו לסוף זמן השיחה. אפשר להמשיך בכתב בצ'אט, או לפתוח שיחה חדשה."

_running = {}                     # session id -> the brain thread still working (this instance)
_lock = threading.Lock()


class VoiceError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ─── Storage (app_settings; seams for the tests) ─────────────────────────────

def _db():
    from core import admin_service
    return admin_service._db()


def _read(key: str):
    rows = _db().table("app_settings").select("value").eq("key", key).limit(1).execute().data or []
    return rows[0].get("value") if rows else None


def _write(key: str, value):
    _db().table("app_settings").upsert({"key": key, "value": value}, on_conflict="key").execute()


def _old_keys(before_iso: str) -> list:
    """Keys of session rows whose conversation started before `before_iso`. A seam for the tests."""
    rows = _db().table("app_settings").select("key, value").like("key", PREFIX + "%").execute().data or []
    return [r["key"] for r in rows
            if str((r.get("value") or {}).get("started_at") or "") < before_iso]


def _delete(key: str):
    _db().table("app_settings").delete().eq("key", key).execute()


def cleanup() -> int:
    """Removes session rows older than SESSION_KEEP_HOURS. One that never reported its end (a closed tab) is
    written to the voice log first, by our clock capped at the conversation limit, so its minutes are not lost.
    Runs when a new conversation starts. Never raises."""
    from datetime import timedelta
    from core import voice_meter
    removed = 0
    try:
        keys = _old_keys((_now() - timedelta(hours=SESSION_KEEP_HOURS)).isoformat())
    except Exception as e:
        print(f"[{SERVICE_NAME}] old session rows were not listed ({type(e).__name__})")
        return 0
    for key in keys:
        try:
            sid, row = key[len(PREFIX):], _read(key)
            if isinstance(row, dict) and row and not row.get("ended_at"):
                row["ended_at"] = row.get("started_at") or _now().isoformat()
                # no end was reported: counted up to the last turn we answered is not known, so the limit is the bound
                row["seconds"] = float(MAX_SESSION_SECONDS) if row.get("turns") else 0.0
                row["closed_by"] = "cleanup"
                voice_meter.note_conversation(sid, row)
            _delete(key)
            removed += 1
        except Exception as e:
            print(f"[{SERVICE_NAME}] an old session row was not removed ({type(e).__name__})")
    return removed


def _session(sid: str) -> dict:
    value = _read(PREFIX + sid)
    return value if isinstance(value, dict) else {}


def _save(sid: str, value: dict):
    _write(PREFIX + sid, value)


# ─── Our token ───────────────────────────────────────────────────────────────

def _secret(label: str) -> bytes:
    base = os.environ.get("SESSION_SECRET_KEY", "")
    if not base:
        raise VoiceError("ERR_VOICE_NOT_CONFIGURED", "SESSION_SECRET_KEY")
    return hmac.new(base.encode(), f"uallak-voice:{label}".encode(), hashlib.sha256).digest()


def llm_secret() -> str:
    """The header value the vendor's agent is configured to send with every call (core/voice_agents.config).
    Derived from our own session secret: nothing new to store, and rotating that secret rotates this."""
    return hmac.new(_secret("llm"), b"header", hashlib.sha256).hexdigest()


def make_token(sid: str, agent: str, client_id, expires_at: float) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(
        {"s": sid, "a": agent, "c": client_id, "e": int(expires_at)}, separators=(",", ":")).encode()).decode().rstrip("=")
    sig = hmac.new(_secret("token"), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def read_token(token: str) -> dict:
    """The token's own content, or VoiceError. Nothing else decides who is speaking."""
    try:
        payload, sig = str(token or "").split(".", 1)
        good = hmac.new(_secret("token"), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            raise ValueError("signature")
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except VoiceError:
        raise
    except Exception:
        raise VoiceError("ERR_VOICE_TOKEN")
    if time.time() > float(data.get("e") or 0):
        raise VoiceError("ERR_VOICE_EXPIRED")
    return data


# ─── Start / end ─────────────────────────────────────────────────────────────

def daily_cap_minutes() -> int:
    try:
        from core import admin_service
        return max(1, int(float(admin_service.get_setting(DAILY_CAP_SETTING, DAILY_CAP_DEFAULT))))
    except Exception:
        return DAILY_CAP_DEFAULT


def start(agent: str, who: str, client_id=None) -> dict:
    """Mints ONE conversation: {"signed_url", "token", "session", "max_seconds", "first_message"}.
    The caller has already proven the session (admin for Itzik, the client's own session for a client agent) and
    passes the client id IT read from that session. Raises VoiceError by name."""
    from core import voice_agents, voice_meter
    spec = voice_agents.AGENTS.get(agent)
    if not spec:
        raise VoiceError("ERR_VOICE_AGENT")
    if not voice_agents.open_for(agent, client_id):
        raise VoiceError("ERR_VOICE_NOT_OPEN", "voice is not open for this client")
    key = voice_agents.api_key()
    if not key:
        raise VoiceError("ERR_VOICE_NOT_CONFIGURED", voice_agents.KEY_ENV)
    vendor_agent = voice_agents.vendor_agent_id(agent)
    if not vendor_agent:
        raise VoiceError("ERR_VOICE_NOT_SET_UP", "run scripts/voice_setup.sh")
    owner = voice_meter.owner_key(client_id)
    if voice_meter.minutes_today(owner) >= daily_cap_minutes():
        raise VoiceError("ERR_VOICE_DAILY_CAP")
    from core import elevenlabs_service
    try:
        signed = elevenlabs_service.conversation_signed_url(key, vendor_agent)
    except elevenlabs_service.ElevenLabsError as e:
        raise VoiceError("ERR_VOICE_VENDOR", f"{e.status} {e.code}".strip())
    cleanup()
    sid = uuid.uuid4().hex
    started = time.time()
    _save(sid, {"agent": agent, "client_id": client_id, "who": who, "started_at": _now().isoformat(), "started": started,
                "turns": [], "ended_at": ""})
    try:
        _brain_note(agent, spec["first_message"], who, client_id)      # what is spoken first is on the record too
    except Exception as e:
        print(f"[{SERVICE_NAME}] the first line was not stored ({type(e).__name__})")
    return {"signed_url": signed, "token": make_token(sid, agent, client_id, started + MAX_SESSION_SECONDS + TOKEN_GRACE_SECONDS),
            "session": sid, "max_seconds": MAX_SESSION_SECONDS, "first_message": spec["first_message"]}


def end(sid: str, who: str, conversation_id: str = "") -> dict:
    """The page says the conversation ended. Measured by OUR clock here; the vendor's own figures are read by
    `voice_meter.settle` (they may not be ready yet). Only the admin who started it may end it."""
    from core import voice_meter
    sid = re.sub(r"[^0-9a-f]", "", str(sid or ""))[:32]
    row = _session(sid) if sid else {}
    if not row or row.get("who") != who:
        raise VoiceError("ERR_VOICE_SESSION")
    if not row.get("ended_at"):
        row["ended_at"] = _now().isoformat()
        row["seconds"] = round(min(MAX_SESSION_SECONDS + TOKEN_GRACE_SECONDS, max(0.0, time.time() - float(row.get("started") or time.time()))), 1)
        row["conversation_id"] = re.sub(r"[^A-Za-z0-9_\-]", "", str(conversation_id or ""))[:80]
        _save(sid, row)
        voice_meter.note_conversation(sid, row)
    return {"seconds": row.get("seconds"), "turns": len(row.get("turns") or [])}


# ─── The brain (one entry point per agent; a seam for the tests) ─────────────

_client_brain = None              # set by the server: the client chat's own turn (core/api_server._voice_client_brain)


def set_client_brain(fn):
    """The client agents' brain is the chat endpoint's whole turn - guards, storing, the reply checks. It lives with
    the endpoint, so the server hands it in at start-up instead of this module reaching into it."""
    global _client_brain
    _client_brain = fn


def _brain(agent: str, text: str, who: str, client_id) -> dict:
    """{"reply", "cards"} from the REAL agent. The agent's own entry point stores the turn."""
    from core import voice_agents
    if agent == "itzik":
        from core import operator_agent
        return operator_agent.ask(text, who, voice=True)
    if not voice_agents.open_for(agent, client_id) or _client_brain is None:      # asked again on every turn
        raise VoiceError("ERR_VOICE_NOT_OPEN")
    from core import voice_mode
    with voice_mode.on():
        return _client_brain(int(client_id), voice_agents.persona_of(agent), text)


def _brain_note(agent: str, line: str, who: str, client_id):
    """A fixed line WE spoke, written into the same history."""
    if agent == "itzik":
        from core import operator_agent
        operator_agent.voice_note(line)
        return
    if client_id is None:
        return
    from agents.client_agent import log_communication
    from agents.support_agent import persona_channel
    from core import characterization_hold, voice_agents
    with characterization_hold.passing():
        log_communication(int(client_id), "outbound", persona_channel(voice_agents.persona_of(agent)), line)


def digest(text: str) -> str:
    """How the page names ONE of the client's own stored messages without sending its words: the SHA-256 of the
    text with its whitespace collapsed (the page computes the same over what it was given)."""
    return hashlib.sha256(" ".join(str(text or "").split()).encode("utf-8")).hexdigest()


def _client_messages(client_id: int, persona: str) -> list:
    """The last messages of ONE client in ONE chat window, newest first. A seam for the tests."""
    from agents.client_agent import get_communications
    from agents.support_agent import persona_channel
    return get_communications(int(client_id), limit=80, channel=persona_channel(persona)) or []


def client_message_text(client_id: int, persona: str, wanted: str) -> str:
    """The stored text of the agent's message the client asked to hear, "" when it is not one of the last messages
    we wrote to this client in this window. The words that are read are OURS, from the record."""
    wanted = re.sub(r"[^0-9a-f]", "", str(wanted or "").lower())
    if len(wanted) != 64:
        return ""
    for row in _client_messages(client_id, persona):
        content = row.get("content") or ""
        if row.get("direction") == "outbound" and hmac.compare_digest(digest(content), wanted):
            return re.sub(r"\[\[go:[a-z_]+\]\]", " ", content)
    return ""


def spoken(reply: str, cards=None) -> str:
    """The text that is read aloud: the agent's own words, minus what cannot be said (markup, addresses), cut at a
    sentence when long - with the fixed line that says where the rest is. Never rewritten."""
    text = re.sub(r"```.*?```", " ", str(reply or ""), flags=re.S)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[*_`#>|~\[\]]", "", text)
    text = re.sub(r"(?m)^\s*[-•]\s+", "", text)
    text = " ".join(text.split())
    tail = []
    if len(text) > SPOKEN_MAX_CHARS:
        cut = text[:SPOKEN_MAX_CHARS]
        stop = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        text = cut[:stop + 1] if stop > SPOKEN_MAX_CHARS // 3 else cut.rsplit(" ", 1)[0] + "."
        tail.append(REST_IN_CHAT)
    if cards:
        tail.append(CARD_IN_CHAT)
    return " ".join(t for t in [text] + tail if t)


# ─── The vendor's call ───────────────────────────────────────────────────────

def _last_user(messages) -> tuple:
    """(how many user turns, the last one's text) of an OpenAI-style message list."""
    count, last = 0, ""
    for m in messages if isinstance(messages, list) else []:
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        content = m.get("content")
        if isinstance(content, list):
            content = " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
        count, last = count + 1, " ".join(str(content or "").split())
    return count, last


def _token_of(body: dict) -> str:
    for name in ("elevenlabs_extra_body", "custom_llm_extra_body", "extra_body"):
        extra = body.get(name)
        if isinstance(extra, dict) and extra.get("token"):
            return str(extra["token"])
    return ""


def authorize(header_value: str, body: dict) -> tuple:
    """(session id, session row, token data) of the vendor's call, or VoiceError. BOTH locks: the header secret the
    agent was configured with, and our token for this one conversation."""
    if not header_value or not hmac.compare_digest(str(header_value), llm_secret()):
        raise VoiceError("ERR_VOICE_CALLER")
    data = read_token(_token_of(body if isinstance(body, dict) else {}))
    sid = str(data.get("s") or "")
    row = _session(sid)
    if not row or row.get("agent") != data.get("a") or row.get("client_id") != data.get("c"):
        raise VoiceError("ERR_VOICE_SESSION")
    return sid, row, data


def _chunks(text: str, model: str = "uallak"):
    """One answer in the stream shape the vendor documents (chat completion chunks, then [DONE])."""
    base = {"id": "chatcmpl-" + uuid.uuid4().hex[:24], "object": "chat.completion.chunk", "created": int(time.time()), "model": model}
    yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
                                ensure_ascii=False) + "\n\n"
    yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}) + "\n\n"
    yield "data: [DONE]\n\n"


def turn(sid: str, row: dict, body: dict):
    """ONE spoken turn → the stream. A generator: it keeps the connection alive while the brain works, and what it
    finally yields is exactly the text that is spoken. Never raises."""
    count, text = _last_user(body.get("messages"))
    model = str(body.get("model") or "uallak")[:60]
    agent, who, client_id = row.get("agent"), row.get("who") or "", row.get("client_id")
    key = f"{count}:{hashlib.sha256(text.encode()).hexdigest()[:16]}"
    for done in row.get("turns") or []:
        if done.get("k") == key:                         # the same turn asked again (a retry): the same words, no second run
            yield from _chunks(done.get("spoken") or "", model)
            return
    if row.get("ended_at") or time.time() - float(row.get("started") or 0) > MAX_SESSION_SECONDS:
        yield from _fixed(sid, row, key, TIME_IS_UP, model, store=not row.get("time_up_said"), flag="time_up_said")
        return
    if not text:
        yield from _chunks(NOT_HEARD, model)
        return
    with _lock:
        busy = _running.get(sid)
        busy = busy if busy and busy.is_alive() else None
    if busy:
        yield from _fixed(sid, row, key, STILL_ON_PREVIOUS, model)
        return

    box, t0 = {}, time.time()

    def work():
        try:
            box["out"] = _brain(agent, text, who, client_id) or {}
        except Exception as e:
            print(f"[{SERVICE_NAME}] the brain failed in a voice turn ({type(e).__name__})")
            box["out"] = {}

    thread = threading.Thread(target=work, name="voice-brain", daemon=True)
    with _lock:
        _running[sid] = thread
    thread.start()
    while thread.is_alive() and time.time() - t0 < WAIT_SECONDS:
        thread.join(KEEPALIVE_SECONDS)
        if thread.is_alive():
            yield ": working\n\n"                        # a stream comment: nothing is spoken
    if thread.is_alive():
        # Too long for a conversation: the brain keeps working and stores its own answer in the chat
        yield from _fixed(sid, row, key, STILL_WORKING, model, ms=int((time.time() - t0) * 1000), late=True)
        return
    with _lock:
        _running.pop(sid, None)
    out = box.get("out") or {}
    say = spoken(out.get("reply"), out.get("cards")) or NOT_HEARD
    _record_turn(sid, row, {"k": key, "spoken": say, "ms": int((time.time() - t0) * 1000), "chars": len(say),
                            "heard_chars": len(text), "kind": ((out.get("metrics") or {}).get("kind") or "")})
    yield from _chunks(say, model)


def _fixed(sid, row, key, line, model, store=True, flag="", ms=0, late=False):
    if store:
        try:
            _brain_note(row.get("agent"), line, row.get("who") or "", row.get("client_id"))
        except Exception as e:
            print(f"[{SERVICE_NAME}] a fixed line was not stored ({type(e).__name__})")
    if flag:
        row[flag] = True
    _record_turn(sid, row, {"k": key, "spoken": line, "ms": ms, "chars": len(line), "fixed": True, **({"late": True} if late else {})})
    yield from _chunks(line, model)


def _record_turn(sid: str, row: dict, entry: dict):
    try:
        row["turns"] = (row.get("turns") or [])[-199:] + [entry]
        _save(sid, row)
    except Exception as e:
        print(f"[{SERVICE_NAME}] the turn's measurement was not stored ({type(e).__name__})")
