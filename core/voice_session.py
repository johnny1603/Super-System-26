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
# THE TURN NEVER BLOCKS (2026-12-08, the owner's root cause): the vendor ended six of ten calls of client 27 with
# "custom_llm generation failed" (error 1002, llm_error) - a turn that ran the agent's work INSIDE the turn and sent no
# words for 6 s. Their documentation names NO time limit for a custom model (read 2026-12-08: custom-llm, llm-cascading,
# conversation-flow); the only figure near it is `cascade_timeout_seconds`, 2-15 s, default 4, documented for the backup
# cascade - UNVERIFIED that it applies to us. So the first words go out by FIRST_WORDS_SECONDS, well inside 4 s: the
# answer itself when it is ready by then, else his "I am looking into it" - and the work goes on OUTSIDE the turn and
# is SPOKEN when ready (the owed answer + the page's nudge, below). Stream comments (": working") are not counted on.
FIRST_WORDS_SECONDS = 2.0
WAIT_SECONDS = 1.6                # how long a spoken turn waits for the answer before he SAYS he is looking into it
MAX_LEGS = 8                      # how many times ONE call may be reconnected after the line dropped
READY = "[[uallak:ready]]"        # the page's nudge "an answer is waiting to be spoken": never a turn, never stored
KEEPALIVE_SECONDS = 2.0
POLL_SECONDS = 0.2
HOLD_SECONDS = 240                # how long the service keeps a request of its own open for work that outlived its call
HOLD_PATH = "/api/voice/llm/hold"
SPOKEN_MAX_CHARS = 2500           # in a call the answer is HEARD: only a very long one is cut, at a sentence
HEADER = "X-Uallak-Voice"
SESSION_KEEP_HOURS = 24           # a session row older than this is removed; its figures are in the voice log
DAILY_CAP_SETTING = "voice_daily_minutes_cap"
DAILY_CAP_DEFAULT = 60

# Fixed lines WE speak (Hebrew first; the other languages when stage 2 opens). Each one that is spoken is stored.
# Said out loud the moment a turn turns out to take time - then he comes back and SPEAKS the result (`owed`).
# IN HIS OWN WORDS (2026-12-07): a fixed sentence heard four times in one call is a machine. While the turn is still
# running the agent's own line is written (`_holding_line`: his character, what the client just asked, what he
# already said in this call) and checked in code (`holding_ok`). No length of time is ever named - none is measured.
# The fixed lines below are ONLY the net for a line that did not arrive in time or did not pass the check: never
# silence. How often the net was used is on the record (`own_words` on the turn; scripts/voice_report.sh).
HOLD_AT_SECONDS = 0.2             # a turn still running at this point: his holding line starts being written
HOLD_GRACE_SECONDS = FIRST_WORDS_SECONDS - WAIT_SECONDS   # past the wait, a line almost there; never past the first words
# SILENCE IS NOT A TURN (2026-12-08): the "..." turns are the vendor's own `user_turn_timeout` - it makes a user turn up
# when the client is silent (`turn.turn_timeout`, 1-30 s by their docs; default not stated). On such a turn he stays
# silent by the vendor's documented system tool `skip_turn` ("the assistant will not speak ... until the user speaks
# again"), offered to us in the request's `tools` when the agent has it. Without it: the empty answer, as before.
TURN_TIMEOUT_SECONDS = 15
SKIP_TURN = "skip_turn"
HOLD_MAX_CHARS = 160
TRACES_KEPT = 60                  # turns of ONE call whose full timing is kept (core/voice_trace)
MARKS_KEPT = 600                  # the page's own time marks of ONE call
MARK_EVENTS = ("user", "agent", "speaking", "listening", "thinking", "nudge", "drop", "resume", "asked", "draw_failed",
               "your_turn", "mic_failed")
HOLD_SYSTEM = """You write ONE short spoken line for {name}, in the middle of a live voice call with a client.
The client just asked something that takes time to check. {name} shows, out loud, that the question was heard and
understood EXACTLY, and says where they are looking - the way a professional on the phone says "which phrases you are
on page one for - let me see, I am going into the search data now". Never a bare "one moment, checking": that is a
machine noise. Name the thing.

{name}'s character (how they sound - follow it, do not describe it):
{character}

Where {name} looks for this kind of question (say it in plain words, only if it fits the question): {sources}

Rules:
- ONE sentence or two very short ones, at most {max} characters, natural spoken language, the SAME language the client
  spoke. First the client's own question, restated in a few words (no greeting, no "you asked"), then what you are
  opening now.
- Never name or hint at a length of time: no minutes, seconds, hours, "shortly in N", no number at all.
- No answer, no fact, no guess about the result, no promise about what will be found, no name of a tool or a company
  other than Google, Facebook, Instagram, TikTok or YouTube.
- Not a greeting, not an introduction, no question to the client.
- `already_said` are lines said earlier in THIS call: do not repeat them or their opening words; say it differently.
- "topic": the client's question as a short heading in THEIR language and THEIR words, at most 60 characters, no
  greeting, no politeness, no question mark (it is shown on the screen while you work: "which phrases you are on page
  one for").
Return JSON only: {{"line": "...", "topic": "..."}}"""
# Where each agent looks, in plain words for the line above (never a product name the client does not know)
SOURCES = {
    "website": "the site's own Google search data (which searches it appears for and where), the site itself",
    "google": "the client's Google Ads account",
    "meta": "the client's Facebook and Instagram accounts",
    "media": "the client's media library and what was made for them",
    "general": "the whole account: the campaigns, the site, the social channels",
}
TOPIC_MAX_CHARS = 60
_DURATION = re.compile(r"\d|דקה|דקות|שניה|שנייה|שניות|שעה|שעות|minute|second|hour|\bmin\b|\bsec\b|seconde|heure|"
                       r"دقيقة|دقائق|دقيقتين|ثانية|ثوان|ساعة|минут|секунд|час", re.I)
ITZIK_CHARACTER = "Dry, direct, a technician talking to the owner he works for. Few words. No ceremony."
LOOKING = ("אני בודק את זה עכשיו. זה ייקח לי רגע, ואני חוזר אליך עם התשובה.",
           "זה דורש בדיקה. אני על זה, ואחזור אליך מיד כשיהיה לי מה להגיד.",
           "תן לי לבדוק את זה כמו שצריך. אני חוזר אליך עם התשובה.")
STILL_WORKING = LOOKING[0]
CARD_IN_CHAT = "שמתי כרטיס בצ'אט."
# A CARD OPENED IN A CALL IS SAID PLAINLY, BY CODE (the owner, 2026-12-12: approval stays a click in writing, for
# everything; the client must never be left wondering). What is said depends on what the card IS, read from the stored
# card's own status - never from the model's words: it waits for the client's click / it already started (research
# inside the package) / it is a request to the team. Fixed words, five languages.
CARD_LINES = {
    "waits": {"he": "פתחתי לך כרטיס. הוא מחכה לך בצ'אט, ולחיצה אחת שם מפעילה אותו.",
              "en": "I've opened a card for you. It is waiting in the chat, and one click there runs it.",
              "fr": "Je vous ai ouvert une carte. Elle vous attend dans le chat, et un clic là-bas la lance.",
              "ar": "فتحتُ لكم بطاقة. هي بانتظاركم في المحادثة، ونقرة واحدة هناك تشغّلها.",
              "ru": "Я открыл для вас карточку. Она ждёт в чате, и одно нажатие там её запускает."},
    "started": {"he": "כבר התחלתי בזה. ההתקדמות מופיעה בכרטיס בצ'אט.",
                "en": "I've already started on it. The progress is on the card in the chat.",
                "fr": "J'ai déjà commencé. L'avancement est sur la carte dans le chat.",
                "ar": "بدأتُ بذلك فعلاً. التقدّم يظهر في البطاقة في المحادثة.",
                "ru": "Я уже начал. Ход работы виден на карточке в чате."},
    "team": {"he": "פתחתי על זה בקשה לצוות. היא מופיעה בצ'אט.",
             "en": "I've opened a request to the team for this. It is in the chat.",
             "fr": "J'ai ouvert une demande à l'équipe à ce sujet. Elle est dans le chat.",
             "ar": "فتحتُ طلباً للفريق بهذا الشأن. هو في المحادثة.",
             "ru": "Я открыл по этому запрос команде. Он в чате."},
}


def card_line(cards, lang: str = "he") -> str:
    """The fixed sentence for the card(s) this spoken turn opened; "" when none. A card with no status of the
    client's kind (the operator's own cards) keeps the short line."""
    cards = [c for c in (cards or []) if isinstance(c, dict)]
    if not cards:
        return ""
    statuses = {str(c.get("status") or "") for c in cards}
    kind = ("waits" if "proposed" in statuses else "started" if "running" in statuses
            else "team" if "awaiting_staff" in statuses else "")
    if not kind:
        return CARD_IN_CHAT
    return CARD_LINES[kind].get(lang) or CARD_LINES[kind]["he"]
REST_IN_CHAT = "ההמשך כתוב בצ'אט."
NOT_HEARD = "לא שמעתי. אפשר לחזור על זה?"            # kept for the record of old calls; NOTHING speaks it any more
# The agent could not answer (his side failed): said plainly, once. Never "I did not hear you" - he heard.
TROUBLE = "משהו נתקע אצלי לרגע. אפשר לשאול אותי את זה שוב?"
TIME_IS_UP = "הגענו לסוף זמן השיחה. אפשר להמשיך בכתב בצ'אט, או לפתוח שיחה חדשה."

# A REAL TURN IS NEVER ANSWERED WITH NOTHING (2026-12-12, the vendor's own records of client 27). The vendor's line
# has nothing to say on an empty answer, keeps the client's turn open ("recording") and after its own time limit ends
# the call with "custom_llm generation failed". Measured there: every turn whose first words left us inside 3.4 s was
# spoken; "מה שלומך אורי?" - the one turn that got them after 4 s (8 December) or got an empty answer (11 December) -
# failed both times, 14-15 s into the call. So:
# - a greeting / a thanks is answered AT ONCE by a line of ours below - no agent turn (it took about 10 s), no wait;
# - what the client adds while he works gets a short spoken line, never silence;
# - the words leave BEFORE anything is stored (`_fixed`).
# Hebrew only, like every fixed line here; small talk in another language takes the agent's own path (never empty).
QUICK = {
    "how":    ("הכול טוב, תודה. אני כאן ומקשיב.", "מצוין, תודה. אני איתך.", "הכול בסדר, תודה. אני מקשיב."),
    "hello":  ("אני כאן, שומע אותך טוב.", "שומע אותך. אני מקשיב.", "כן, אני כאן איתך."),
    "thanks": ("בשמחה.", "בכיף.", "אין בעד מה."),
    "bye":    ("להתראות.", "יום טוב, להתראות."),
    "ok":     ("מעולה.", "בסדר גמור.", "יופי."),
}
_QUICK_HOW = re.compile(r"מה שלומ|מה נשמע|מה קורה|מה הולך|מה העניינים|מה איתך|מה נהיה|איך הולך|הכו?ל טוב")
_QUICK_THANKS = re.compile(r"תודה|תנקס|כל הכבוד|אין עליך|אין עליכם|אלוף|תותח")
_QUICK_BYE = re.compile(r"ביי|להתראות|יום טוב")
_QUICK_MIRROR = ("בוקר טוב", "צהריים טובים", "ערב טוב", "לילה טוב", "שבוע טוב", "שבת שלום", "חג שמח")
STILL_ON_IT = ("אני עדיין על זה, עוד רגע.", "עוד רגע, אני באמצע הבדיקה.", "אני איתך, עדיין בודק.")
ADDED = ("רשמתי, אני מוסיף את זה לבדיקה.", "קיבלתי, גם את זה אני בודק.", "שמעתי, אני מצרף את זה.")

# WHAT OUR ENDPOINT REALLY RETURNED to each call of the vendor (the owner, 2026-12-12: "without it we keep guessing"):
# status, bytes, spoken characters, empty or not, the time to the first byte, how the call ended - one printed line
# (`[voice_llm] ...`) and one entry on the call's stored row, keyed to the VENDOR's conversation id. Numbers and
# names only, never a word that was said. Read with scripts/voice_trace.sh.
LLM_LOG_KEPT = 120
REFUSED_KEY = "voice_llm_refused"     # app_settings: the vendor's calls we refused (401), which have no row to sit on
REFUSED_KEPT = 40
_CONVERSATION_ID = re.compile(r"\bconv_[0-9a-z]{16,40}\b")

_running = {}                     # session id -> the conversation's line of work (`_job`, this instance)
_lock = threading.Lock()
_row_lock = threading.Lock()      # read-change-write of a session's stored row (this instance)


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
    out = {"signed_url": signed, "token": make_token(sid, agent, client_id, started + MAX_SESSION_SECONDS + TOKEN_GRACE_SECONDS),
           "session": sid, "max_seconds": MAX_SESSION_SECONDS, "first_message": spec["first_message"],
           "ready": READY, "bridges": []}                  # the vendor's side has no line of its own to say (voice_agents)
    if voice_agents.greets_by_page(agent):
        # The vendor's agent says nothing by itself; the PAGE hands it the greeting on the call's first connection
        # only. That is what lets a dropped line be reconnected inside the same call without a second "hi".
        out["greeting"] = spec["first_message"]
    return out


def _change(sid: str, fn) -> dict:
    """Read the STORED row, change it, save it. Calls of one conversation overlap: nobody saves his own old copy."""
    with _row_lock:
        row = _session(sid)
        if row:
            fn(row)
            _save(sid, row)
        return row or {}


def _mine(sid: str, who: str) -> tuple:
    sid = re.sub(r"[^0-9a-f]", "", str(sid or ""))[:32]
    row = _session(sid) if sid else {}
    if not row or row.get("who") != who:
        raise VoiceError("ERR_VOICE_SESSION")
    return sid, row


def resume(sid: str, who: str, reason: str = "") -> dict:
    """The line dropped and the client is still in the call: a new connection for the SAME conversation. No
    greeting, no note, the same record. Refused when the call is over, too old or reconnected too often."""
    from core import elevenlabs_service, voice_agents
    sid, row = _mine(sid, who)
    left = MAX_SESSION_SECONDS - (time.time() - float(row.get("started") or 0))
    if row.get("ended_at") or left < 20 or len(row.get("legs") or []) >= MAX_LEGS:
        raise VoiceError("ERR_VOICE_SESSION")
    agent, client_id = row.get("agent"), row.get("client_id")
    if not voice_agents.open_for(agent, client_id) or not voice_agents.greets_by_page(agent):
        raise VoiceError("ERR_VOICE_NOT_OPEN")
    try:
        signed = elevenlabs_service.conversation_signed_url(voice_agents.api_key(), voice_agents.vendor_agent_id(agent))
    except elevenlabs_service.ElevenLabsError as e:
        raise VoiceError("ERR_VOICE_VENDOR", f"{e.status} {e.code}".strip())
    leg = {"at": round(time.time() - float(row.get("started") or 0), 1), "why": re.sub(r"[^A-Za-z0-9_ :.\-]", "", str(reason or ""))[:80]}
    _change(sid, lambda r: r.setdefault("legs", []).append(leg))
    return {"signed_url": signed, "session": sid, "max_seconds": int(left),
            "token": make_token(sid, agent, client_id, float(row.get("started") or 0) + MAX_SESSION_SECONDS + TOKEN_GRACE_SECONDS)}


def pending(sid: str, who: str) -> dict:
    """What the page asks while an answer is late: ready (an answer waits to be spoken) / working / none."""
    sid, row = _mine(sid, who)
    # `now` = the client's question as a heading and what he said on the way: the page shows it while he works
    now = {k: v for k, v in (row.get("now") or {}).items() if k in ("topic", "steps")}
    if row.get("owed"):
        return {"state": "ready", **({"now": now} if now else {})}
    # WORKING while an answer (or its next piece) is owed OR the line of work is running on ANY instance: the page
    # keeps the microphone closed and never says "your turn" while he is still at it
    working = row.get("late") or time.time() - float(row.get("working_at") or 0) < WORKING_BELIEVED_SECONDS
    return {"state": "working" if working and not row.get("ended_at") else "none", **({"now": now} if now else {})}


FAILURES_KEY = "voice_log_failures"    # app_settings: the last calls that did not start, and where (numbers + codes)
FAILURES_KEPT = 40
FAILED_STAGES = ("start", "sdk", "connect", "call")


def note_failure(client_id, persona: str, sid: str, stage: str, code: str) -> dict:
    """A call that did not start, as the PAGE saw it: which stage (our /start, loading the voice library, the vendor
    connection, the call), the error's code. Kept for the owner (scripts/voice_trace.sh) and handed to the engineer
    (core/technical_escalation) - the client is told plainly that it failed and who has it. Never raises."""
    stage = stage if stage in FAILED_STAGES else "start"
    code = re.sub(r"[^A-Za-z0-9_ :./()'-]", "", str(code or ""))[:160] or "unknown"
    entry = {"at": _now().isoformat(), "client_id": client_id, "persona": str(persona or "")[:20], "stage": stage,
             "code": code, "session": re.sub(r"[^0-9a-f]", "", str(sid or ""))[:32]}
    try:
        from core import work_requests
        kept = work_requests._read(FAILURES_KEY) or []
        kept = (kept if isinstance(kept, list) else []) + [entry]
        work_requests._write(FAILURES_KEY, kept[-FAILURES_KEPT:])
    except Exception as e:
        print(f"[{SERVICE_NAME}] the failure was not kept ({type(e).__name__})")
    print(f"[{SERVICE_NAME}] client {client_id}: a voice call did not start - stage {stage}, {code}")
    escalated = False
    try:
        from core import technical_escalation
        record = technical_escalation.report(
            "johnny", client_id,
            f"A client's VOICE CALL did not start. Client {client_id}, {entry['persona']} chat, stage {stage}: {code}. "
            f"Stages: start = our /api/client/voice/start answered with an error; sdk = the page could not load "
            f"/assets/vendor/voice-sdk.iife.js; connect = the vendor connection (signed address) failed; call = it "
            f"failed after connecting. Find why and fix it; the recent failures are in app_settings {FAILURES_KEY}.")
        escalated = record.get("status") not in ("failed", "refused")
    except Exception as e:
        print(f"[{SERVICE_NAME}] the failure was not passed on ({type(e).__name__})")
    return {"kept": True, "escalated": escalated}


def failures(client_id=None) -> list:
    try:
        from core import work_requests
        kept = work_requests._read(FAILURES_KEY) or []
        return [f for f in kept if isinstance(f, dict) and (client_id is None or f.get("client_id") == client_id)][-15:]
    except Exception:
        return []


def note_marks(sid: str, who: str, marks) -> int:
    """The PAGE's time marks of the call (its own clock, epoch ms): the client's words appeared, the agent's text
    arrived, speech started. Numbers and a fixed set of event names only - never a word that was said."""
    sid, _ = _mine(sid, who)
    clean = []
    for m in (marks if isinstance(marks, list) else [])[:200]:
        if isinstance(m, dict) and m.get("e") in MARK_EVENTS and isinstance(m.get("t"), (int, float)) and m["t"] > 0:
            clean.append({"t": int(m["t"]), "e": m["e"], **({"n": int(m["n"])} if isinstance(m.get("n"), (int, float)) else {})})
    if clean:
        _change(sid, lambda r: r.__setitem__("marks", ((r.get("marks") or []) + clean)[-MARKS_KEPT:]))
    return len(clean)


def note_gaps(sid: str, who: str, gaps) -> int:
    """The page's own stopwatch: from the end of what the client said to the agent's answer starting. Numbers only."""
    sid, _ = _mine(sid, who)
    clean = [int(g) for g in (gaps if isinstance(gaps, list) else []) if isinstance(g, (int, float)) and 0 < g < 600000][:60]
    if clean:
        _change(sid, lambda r: r.__setitem__("gaps", ((r.get("gaps") or []) + clean)[-120:]))
    return len(clean)


def end(sid: str, who: str, conversation_id: str = "") -> dict:
    """The page says the conversation ended. Measured by OUR clock here; the vendor's own figures are read by
    `voice_meter.settle` (they may not be ready yet). Only the admin who started it may end it."""
    from core import voice_meter
    sid = re.sub(r"[^0-9a-f]", "", str(sid or ""))[:32]
    row = _session(sid) if sid else {}
    if not row or row.get("who") != who:
        raise VoiceError("ERR_VOICE_SESSION")
    if not row.get("ended_at"):
        row = _session(sid) or row                        # the newest copy: gaps and legs were written meanwhile
        row["ended_at"] = _now().isoformat()
        row["seconds"] = round(min(MAX_SESSION_SECONDS + TOKEN_GRACE_SECONDS, max(0.0, time.time() - float(row.get("started") or time.time()))), 1)
        row["conversation_id"] = re.sub(r"[^A-Za-z0-9_\-]", "", str(conversation_id or ""))[:80]
        _save(sid, row)
        voice_meter.note_conversation(sid, row)
        # AN ANSWER THAT WAS READY AND NEVER SPOKEN does not die with the call: it is in the written chat already, and
        # the client is told so there (`_unspoken_note`). One still being written is handled when it is ready
        # (`_publish` sees the call is over). The page is told too, so it can say where the answer waits.
        owed = len(row.get("owed") or [])
        if owed:
            _unspoken_note(sid, owed)
            def close(r):
                left = owed                               # what is still owed is what the LAST owed turns left behind
                for t in reversed(r.get("traces") or []):
                    if left and t.get("owed"):
                        t["after_the_call_ended"], left = True, left - 1
                r["owed"], r["late"] = [], False
            try:
                _change(sid, close)
            except Exception as e:
                print(f"[{SERVICE_NAME}] the answers nobody heard were not cleared at the call's end ({type(e).__name__})")
    with _lock:
        job = _running.get(sid) or {}
        working = bool(job.get("running") or job.get("queue"))
    return {"seconds": row.get("seconds"), "turns": len(row.get("turns") or []),
            # for the page: an answer of this call is (or will be) in the written chat and was not heard
            "answer_in_writing": bool(row.get("unspoken_told") or (_session(sid) or {}).get("unspoken_told") or working)}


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
    from core import characterization_hold, voice_agents, voice_mode
    with characterization_hold.passing(), voice_mode.on():        # we SPOKE it: stored as a spoken turn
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


def spoken(reply: str, cards=None, lang: str = "he") -> str:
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
        tail.append(card_line(cards, lang))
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


def heard(text: str) -> bool:
    """Is this a turn at all? The vendor sends what its recogniser produced, and for a cough, an echo or a breath
    that is "..." or a stray mark. Such a turn is NOT forwarded to an agent: it is nobody's question."""
    text = str(text or "")
    letters = sum(1 for ch in text if ch.isalpha())
    return letters >= 2 or any(ch.isdigit() for ch in text)


def no_second_greeting(say: str, agent: str) -> str:
    """THE GREETING IS SAID ONCE A CALL, on its first connection, by the line itself. Whatever comes from the agent
    afterwards has every sentence of that greeting taken out (nothing is rewritten). "" = nothing is left to say."""
    try:
        from core import voice_agents
        first = str((voice_agents.AGENTS.get(agent) or {}).get("first_message") or "")
    except Exception:
        return say
    greeting = {_norm(part) for part in re.split(r"(?<=[.!?])\s+", first) if _norm(part)}
    kept = [part for part in re.split(r"(?<=[.!?])\s+", str(say or "").strip()) if part and _norm(part) not in greeting]
    return " ".join(kept)


def _job(sid: str) -> dict:
    """The ONE line of work of a conversation (this instance): turns wait in `queue` and are answered one at a time,
    in order; `answers` = what the agent said and nobody has spoken yet."""
    with _lock:
        return _running.setdefault(sid, {"queue": [], "keys": set(), "answers": [], "running": False,
                                         "late_said": False, "holding": False, "traces": [], "seq": 0,
                                         "narration": [], "said_now": [], "carry": [],
                                         # how many calls of the vendor are waiting on this line of work right now,
                                         # and the turn being answered (`_enqueue`: the same turn, said on)
                                         "waiters": 0, "current": None})


# ─── How the call FEELS (the owner, 2026-12-08: "the problem is not the wait, it is the silence") ──────────────
# A greeting is said once, by the line, when the call opens. A client who says "good morning, Uri" is usually one
# breath from the question: a greeting-only turn waits this long for the rest before it is answered on its own.
# (0.5 s since 2026-12-12: the vendor's own turn detection already waited for the end of the sentence.)
GREETING_BEAT_SECONDS = 0.5
# He never turns the question back on the client: a sentence of his answer that asks how the client is or what he
# wants is taken out (nothing is rewritten) - the client just told him.
_COUNTER_QUESTION = re.compile(
    r"מה שלומך|מה שלומכם|מה נשמע|מה העניינים|מה על הפרק|מה בא לך|מה איתך|מה קורה איתך|איך אתה( מרגיש)?\?|איך את( מרגישה)?\?|"
    r"איך הולך( לך)?\?|איך עובר (עליך|היום)|הכול טוב\?|הכל טוב\?|מקווה שאתה בטוב|מקווה שהכול טוב|על מה נדבר|"
    r"how have you been|how('s| is) your day|hope you('re| are) (well|doing well)|"
    r"(במה|איך) (אני )?(יכול|יכולה|אוכל|נוכל) (ל)?עזור|מה (תרצה|תרצי|תרצו|אתה רוצה|את רוצה) (ש|ל)|על מה (תרצה|תרצי|נדבר)|"
    r"how are you|how('s| is) it going|what can i (do|help)|how can i help|what('s| is) on your mind|"
    r"what would you like (me )?to|comment (allez-vous|vas-tu|ça va)|que puis-je|de quoi voulez-vous|"
    r"كيف حالك|كيف يمكنني مساعدت|بماذا يمكنني|как дела|чем (я )?могу помочь|о чём (хотите|поговорим)", re.I)


def no_counter_question(say: str) -> str:
    """Every sentence that asks the client how he is / what he wants, taken out. "" = nothing is left."""
    parts = re.split(r"(?<=[.!?؟])\s+", str(say or "").strip())
    return " ".join(p for p in parts if p and not _COUNTER_QUESTION.search(p))


def _small_talk(text: str) -> str:
    try:
        from core import chat_route
        return chat_route.small_talk(text)
    except Exception:
        return ""


def _lang_of(client_id) -> str:
    if not client_id:
        return "he"
    try:
        from core import client_language
        return client_language.resolve(int(client_id)) or "he"
    except Exception:
        return "he"


def _note_now(sid: str, topic: str = "", step: str = "", reset: bool = False, working: bool = False):
    """What the page shows while he works: the client's question as a heading, and what he said on the way.
    `working` stamps the STORED row: the conversation's line of work is running (any instance reads it, `pending`)."""
    def change(r):
        now = {} if reset else dict(r.get("now") or {})
        if topic:
            now["topic"] = topic
        if step:
            now["steps"] = (now.get("steps") or [])[-5:] + [step]
        r["now"] = now
        if working:
            r["working_at"] = time.time()
    try:
        _change(sid, change)
    except Exception as e:
        print(f"[{SERVICE_NAME}] what he is working on was not noted ({type(e).__name__})")


# How long a "working" stamp is believed without the line of work ending it: a crashed instance never leaves the
# client's microphone closed for good
WORKING_BELIEVED_SECONDS = 240


def _mark_working(sid: str, on: bool):
    try:
        _change(sid, lambda r: r.__setitem__("working_at", time.time()) if on else r.pop("working_at", None))
    except Exception as e:
        print(f"[{SERVICE_NAME}] the line of work was not marked ({type(e).__name__})")


def _teller(sid: str, job: dict, heard_text: str, client_id):
    """THE WORK, SAID WHILE IT HAPPENS: a reader of the turn learned a real fact (core/voice_mode.narrate). Before he
    said he is looking into it, the line waits to be said right after that sentence; after it, it is OWED and the page
    nudges the line to say it. Never a fact the reader did not produce."""
    lang = []

    def tell(key, facts):
        if not lang:
            lang.append(_lang_of(client_id))
        from core import voice_mode
        line = voice_mode.narration_line(key, facts, lang[0], heard_text)
        if not line:
            return
        with _lock:
            job["said_now"].append(line)
            owe = job["late_said"]
            if not owe:
                job["narration"].append(line)
        if owe:
            _change(sid, lambda r: (r.setdefault("owed", []).append(line), r.__setitem__("late", True)))
        _note_now(sid, step=line)
    return tell


def _busy(job: dict) -> bool:
    with _lock:
        return bool(job["running"] or job["queue"])


def _said_on(old: str, new: str) -> bool:
    """Is `new` the same turn SAID ON (the vendor sends the client's turn again, longer, when he went on speaking)?"""
    a, b = _norm(old), _norm(new)
    return bool(a) and len(b) > len(a) and b.startswith(a)


def _enqueue(sid: str, key: str, text: str, agent, who, client_id):
    job = _job(sid)
    with _lock:
        if key in job["keys"]:
            return                                       # this very turn is already in line (the vendor asked again)
        job["keys"].add(key)
        # THE SAME TURN, SAID ON (2026-12-12): the client went on speaking and the vendor sent his turn again, longer.
        # It is ONE question: a shorter copy still in line is replaced, and the one being answered right now is not
        # spoken (its words are inside the longer one, which is answered whole).
        for waiting in job["queue"]:
            if _said_on(waiting["text"], text):
                waiting.update({"key": key, "text": text})
                return
        current = job.get("current")
        if current and _said_on(current["text"], text):
            current["superseded"] = True
        job["queue"].append({"key": key, "text": text, "in": time.time()})
        if job["running"]:
            return
        job["running"] = True
    threading.Thread(target=_drain, args=(sid, agent, who, client_id), name="voice-brain", daemon=True).start()


def _drain(sid: str, agent, who, client_id):
    """Answers the conversation's turns one after the other. The agent's own entry point stores each answer in the
    chat; here it is also kept to be SPOKEN by whichever request of this conversation is, or comes, on the line."""
    job = _job(sid)
    while True:
        with _lock:
            item = job["queue"].pop(0) if job["queue"] else None
            job["current"] = item
            if item is None:
                job["running"] = False
        if item is None:
            starter = job.get("starter")
            if starter is not None:
                starter.join(5)                          # its "working" stamp lands BEFORE this one clears it
            _mark_working(sid, False)
            with _lock:
                again = job["running"]                   # a new turn started meanwhile: its line of work is on
            if again:
                _mark_working(sid, True)
            return
        with _lock:
            fresh_question = not job["carry"]
            if fresh_question:
                job["said_now"], job["narration"] = [], []
        text, failed, began = item["text"], False, time.time()
        job["starter"] = threading.Thread(target=_note_now, args=(sid,), kwargs={"reset": fresh_question, "working": True},
                                           daemon=True)
        job["starter"].start()
        more = None
        try:
            from core import voice_mode
            with voice_mode.narrating(_teller(sid, job, text, client_id), job["said_now"]) as state:
                out = _brain(agent, text, who, client_id) or {}
            more = state.get("more")
        except Exception as e:
            print(f"[{SERVICE_NAME}] the brain failed in a voice turn ({type(e).__name__})")
            out, failed = {"why_failed": f"error:{type(e).__name__}"}, True
        # THE TURN, TIMED PART BY PART (measurement only): when it reached us, how long it stood in line, how long
        # the agent's own turn took and what inside it (stages, every model call, every data read), when it was ready
        trace = {"k": item["key"], "in": round(item["in"], 3), "queued_ms": int((began - item["in"]) * 1000),
                 "brain_ms": int((time.time() - began) * 1000), "ready": round(time.time(), 3), "heard_chars": len(text),
                 **({"failed": True} if failed else {}), **({"inside": _inside(out.get("timing"))} if out.get("timing") else {})}
        say = spoken(out.get("reply"), out.get("cards"), _lang_of(client_id) if out.get("cards") else "he")
        if not say:
            failed = True
        if failed:
            # WHY his side failed is kept on the turn (2026-12-12: a 58 s turn ended in "something got stuck" and the
            # record could not say whether the turn raised, came back empty, or was answered by another turn)
            trace["failed"] = True
            trace["why_failed"] = str(out.get("why_failed") or ("covered_by_another_turn" if out.get("covered") else
                                                                 f"limited:{out.get('limited')}" if out.get("limited") else
                                                                 "empty_reply"))[:60]
        said_whole = say
        say = no_second_greeting(say, agent)
        if said_whole and say != said_whole:
            print(f"[{SERVICE_NAME}] a greeting in the middle of a call was not spoken ({agent})")
        if say and not failed:
            asked_back = say
            say = no_counter_question(say)
            if say != asked_back:
                print(f"[{SERVICE_NAME}] a question back to the client was not spoken ({agent})")
        if failed:
            say = TROUBLE                                # his side failed. Never "I did not hear": the client was heard
        with _lock:
            if item.get("superseded"):
                # the client said this turn ON while it was being answered: the longer one behind it is the question
                trace["superseded"] = True
                job["traces"].append(trace)
                continue
            # SAID WHILE HE WORKED (the owner's point 6): what the client added while this was being answered is in
            # line behind it. It is answered as ONE answer: this part waits and is spoken together with the next.
            if job["queue"]:
                if say:
                    job["carry"].append(say)
                trace["folded"] = True
                job["traces"].append(trace)
                continue
            say = " ".join(job["carry"] + ([say] if say else []))
            job["carry"] = []
        if not say:
            continue                                     # the whole answer was a second greeting: nothing is said
        _publish(sid, job, say, trace)
        # A LONG ANSWER IS SPOKEN IN PIECES (the owner, 2026-12-08): the first piece is out; each next one is written
        # NOW, while the one before is being spoken, from the same prompt and data (core/voice_mode.next_piece).
        if failed or not more:
            continue
        from core import voice_mode
        heard_so_far, pieces = [say], 1
        while more and pieces < voice_mode.MAX_PIECES:
            t_piece = time.time()
            try:
                got = voice_mode.next_piece(more, heard_so_far)
            except Exception as e:
                print(f"[{SERVICE_NAME}] the next spoken piece was not written ({type(e).__name__})")
                break
            piece = _clean_piece(got.get("reply"), agent, client_id)
            if not piece:
                break
            try:
                _brain_note(agent, piece, who, client_id)    # in the chat, like every line he speaks
            except Exception as e:
                print(f"[{SERVICE_NAME}] a spoken piece was not stored ({type(e).__name__})")
            pieces += 1
            heard_so_far.append(piece)
            _publish(sid, job, piece, {"k": item["key"], "piece": pieces, "brain_ms": int((time.time() - t_piece) * 1000),
                                       "ready": round(time.time(), 3)})
            more = more if got.get("more") else None


def _clean_piece(text, agent, client_id) -> str:
    """A next piece reaches the client through the same nets as every spoken word of ours: what cannot be said,
    a second greeting, a question back, vendor names, the platform-words backstop (blocked = the answer stops)."""
    say = no_counter_question(no_second_greeting(spoken(text), agent))
    if not say or not client_id:
        return say
    try:
        from core import client_speech, vendor_names, voice_agents
        say = vendor_names.scrub(say, _lang_of(client_id))
        return client_speech.outbound(say, where="voice_piece", client_id=int(client_id),
                                      agent=voice_agents.persona_of(agent) or "")
    except Exception as e:
        print(f"[{SERVICE_NAME}] a spoken piece was not checked; it is not spoken ({type(e).__name__})")
        return ""


def _publish(sid: str, job: dict, say: str, trace: dict):
    """An answer (or a piece of one) is ready to be spoken: to the call that is waiting on this instance, or - when he
    already said he would come back - kept on the STORED row for whichever call comes next (`pending` says ready)."""
    with _lock:
        # NOBODY IS ON THE LINE FOR IT (2026-12-12): the vendor's call that asked was closed (it closes a call the
        # moment the client makes a sound) and no other is waiting. Kept in this instance's memory it was spoken only
        # if a next call happened to come; on the STORED row the page sees "ready" and nudges the line to speak it.
        late = job["late_said"] or not job["waiters"]
        if not late:
            job["answers"].append(say)
            job["traces"].append(trace)
    if late and _call_over(sid):
        # THE CALL IS OVER and the answer is ready only now (2026-12-12: 44 s of work, the client had hung up). No
        # call will ever come for it, so it is not left "owed" for nobody: the answer is already in the written chat
        # (the agent's own turn stored it) and ONE line under it says why it was not heard.
        trace["owed"], trace["after_the_call_ended"] = True, True
        if not trace.get("failed"):                      # a turn that failed left no answer to point at
            _unspoken_note(sid, 1)
        try:
            _change(sid, lambda r: r.__setitem__("traces", ((r.get("traces") or []) + [trace])[-TRACES_KEPT:]))
        except Exception as e:
            print(f"[{SERVICE_NAME}] a turn answered after its call ended was not recorded ({type(e).__name__})")
        return
    if late:
        trace["owed"] = True
        try:
            _change(sid, lambda r: (r.setdefault("owed", []).append(say),
                                    r.__setitem__("traces", ((r.get("traces") or []) + [trace])[-TRACES_KEPT:])))
        except Exception as e:
            print(f"[{SERVICE_NAME}] a late answer was not kept to be spoken ({type(e).__name__})")
            with _lock:
                job["answers"].append(say)


# ─── An answer nobody will hear is said to be in writing (2026-12-12) ─────────────────────────────────────────
# Every answer of a call is stored in the written chat by the agent's own turn, so it is never lost. What was missing:
# when the call ended first, the client was told nothing - the answer sat in a chat he had no reason to open, and the
# call's record kept it "owed" for a call that would never come. ONE fixed line, written under the answer, once per
# call; never spoken, never a model's words.
UNSPOKEN = {
    "he": "השיחה נסגרה לפני שהספקתי להגיד את זה בקול, אז התשובה שלי כתובה כאן, ממש מעל ההודעה הזאת.",
    "en": "The call ended before I could say this aloud, so my answer is written here, right above this message.",
    "fr": "L'appel s'est terminé avant que je puisse le dire à voix haute : ma réponse est écrite ici, juste au-dessus de ce message.",
    "ar": "انتهت المكالمة قبل أن أتمكن من قول ذلك بصوتي، لذلك إجابتي مكتوبة هنا، فوق هذه الرسالة مباشرة.",
    "ru": "Звонок закончился раньше, чем я успел сказать это вслух, поэтому мой ответ написан здесь, прямо над этим сообщением.",
}


def _call_over(sid: str) -> bool:
    try:
        return bool((_session(sid) or {}).get("ended_at"))
    except Exception:
        return False


def _unspoken_note(sid: str, answers: int) -> bool:
    """The one written line under an answer its call never heard. Once per call. Never raises."""
    try:
        row = _session(sid) or {}
        if not answers or row.get("unspoken_told"):
            return False
        agent, client_id = row.get("agent"), row.get("client_id")
        _change(sid, lambda r: (r.__setitem__("unspoken_told", True),
                                r.__setitem__("unspoken", int(r.get("unspoken") or 0) + int(answers))))
        if agent == "itzik":
            from core import operator_agent
            operator_agent.voice_note(UNSPOKEN["he"])
            return True
        if client_id is None:
            return False
        from agents.client_agent import log_communication
        from agents.support_agent import persona_channel
        from core import characterization_hold, voice_agents
        with characterization_hold.passing():            # written, not spoken: an ordinary line of his in the chat
            log_communication(int(client_id), "outbound", persona_channel(voice_agents.persona_of(agent)),
                              UNSPOKEN.get(_lang_of(client_id)) or UNSPOKEN["he"])
        return True
    except Exception as e:
        print(f"[{SERVICE_NAME}] the client was not told his answer is in writing ({type(e).__name__})")
        return False


def _inside(timing) -> dict:
    """What happened INSIDE the agent's turn, from the chat's own timing row (core/chat_timing): numbers and names only."""
    timing = timing if isinstance(timing, dict) else {}
    held = timing.get("stages") if isinstance(timing.get("stages"), dict) else {}
    flags = held.get("flags") or {}
    return {"total_ms": timing.get("total_ms"), "stages": held.get("stages") or {},
            "calls": [{k: c.get(k) for k in ("model", "ms", "in", "out", "kind", "category")} for c in (held.get("calls") or [])[:12]],
            "reads": (held.get("reads") or [])[:20],
            **{k: flags.get(k) for k in ("route", "route_model") if flags.get(k)}}


def _take_owed(sid: str) -> list:
    taken, job = [], _job(sid)

    def take(row):
        taken.extend(row.get("owed") or [])
        # a line said on the way (`_teller`) is owed while the work goes on: the page keeps seeing "working"
        row["owed"], row["late"] = [], _busy(job)
    try:
        if (_session(sid) or {}).get("owed"):
            _change(sid, take)
    except Exception as e:
        print(f"[{SERVICE_NAME}] the answers owed were not read ({type(e).__name__})")
    return taken


def _hold(sid: str):
    """Work that outlives its request moves only while SOME request is open (request-based CPU). When a turn is
    still being answered and its request ends - too long, or the vendor hung up on it - the service asks itself to
    wait for it, so the answer is really written into the chat. Best effort: one instance."""
    job = _job(sid)
    with _lock:
        if job["holding"]:
            return
        job["holding"] = True

    def call():
        try:
            from core import voice_agents
            base = voice_agents.public_url()
            if base:
                import urllib.request
                req = urllib.request.Request(base + HOLD_PATH, data=json.dumps({"session": sid}).encode(), method="POST",
                                             headers={HEADER: llm_secret(), "Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=HOLD_SECONDS + 15).read()
        except Exception as e:
            print(f"[{SERVICE_NAME}] the hold call did not go through ({type(e).__name__})")
        finally:
            with _lock:
                job["holding"] = False
    threading.Thread(target=call, name="voice-hold", daemon=True).start()


def hold_wait(sid: str) -> dict:
    """The hold call's own request: open until the conversation's work is done (bounded). Says nothing."""
    job, t0 = _job(str(sid or "")), time.time()
    while _busy(job) and time.time() - t0 < HOLD_SECONDS:
        time.sleep(0.5)
    return {"busy": _busy(job), "waited": round(time.time() - t0, 1)}


def _silent(model: str = "uallak"):
    """A stream that says nothing (UNVERIFIED with the vendor: an empty answer is expected to be simply not spoken)."""
    base = {"id": "chatcmpl-" + uuid.uuid4().hex[:24], "object": "chat.completion.chunk", "created": int(time.time()), "model": model}
    yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": "stop"}]}) + "\n\n"
    yield "data: [DONE]\n\n"


def offers_skip(body: dict) -> bool:
    """Did the vendor offer its `skip_turn` system tool in this request (their custom-LLM page: system tools arrive in
    the request's `tools`)?"""
    for tool in (body or {}).get("tools") or []:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        if str(fn.get("name") or "") == SKIP_TURN:
            return True
    return False


def _skip(model: str = "uallak"):
    """He stays silent until the client speaks: ONE `skip_turn` call, in the chat-completions streaming shape (the call
    and its arguments are the vendor's documented shape; the streamed delta is the standard one - UNVERIFIED live)."""
    base = {"id": "chatcmpl-" + uuid.uuid4().hex[:24], "object": "chat.completion.chunk", "created": int(time.time()), "model": model}
    call = {"index": 0, "id": "call_" + uuid.uuid4().hex[:16], "type": "function",
            "function": {"name": SKIP_TURN, "arguments": json.dumps({"reason": "silence"})}}
    yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [call]},
                                                      "finish_reason": None}]}) + "\n\n"
    yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}) + "\n\n"
    yield "data: [DONE]\n\n"


def _quiet(body: dict, model: str):
    """Nothing to say on this turn: the vendor's skip when it offered it, else the empty answer."""
    return _skip(model) if offers_skip(body) else _silent(model)


def _hebrew(text: str) -> bool:
    return any("֐" <= ch <= "׿" for ch in str(text or ""))


def quick_line(small: str, text: str, row: dict) -> str:
    """The line of ours that answers a greeting / a thanks at once (`QUICK`). Never the same one twice running."""
    text = str(text or "")
    if small == "greeting":
        kind = "how" if _QUICK_HOW.search(text) else "hello"
    else:
        kind = "bye" if _QUICK_BYE.search(text) else ("thanks" if _QUICK_THANKS.search(text) else "ok")
    lines = QUICK[kind]
    line = lines[sum(1 for t in row.get("turns") or [] if t.get("quick")) % len(lines)]
    if kind == "hello":
        back = next((m for m in _QUICK_MIRROR if m in text), "")
        if back:
            line = f"{back}. {line}"
    return line


def _heard_note(agent: str, text: str, client_id):
    """What the client said on a turn WE answered with a line of ours: in the same history (the agent's own turn
    stores its own). Best effort - the words were already spoken."""
    if agent == "itzik" or client_id is None or not text:
        return
    from agents.client_agent import log_communication
    from agents.support_agent import persona_channel
    from core import characterization_hold, voice_agents, voice_mode
    with characterization_hold.passing(), voice_mode.on():
        log_communication(int(client_id), "inbound", persona_channel(voice_agents.persona_of(agent)), text)


def turn(sid: str, row: dict, body: dict, note: dict = None):
    """ONE call of the vendor → the stream. A generator: it keeps the connection alive while the agent works, and what
    it finally yields is exactly the text that is spoken. Never raises. `note` (the endpoint's log, `answered`) is
    told WHY when a call is answered with nothing.

    - A REAL turn is never answered with nothing: the answer, his "I am looking into it", or a short line of ours.
    - A turn with nothing in it (noise, "...") is never forwarded to the agent.
    - A conversation answers ONE turn at a time. A turn that arrives while another is being answered joins the line
      and this call WAITS for the answers - it is never answered with a holding line of its own.
    - An answer nobody spoke (the call that asked was hung up on, or it took too long) is spoken by the next call
      of the conversation, whatever that call carried. It is in the chat either way: the agent stores it itself."""
    note = note if isinstance(note, dict) else {}
    count, text = _last_user(body.get("messages"))
    model = str(body.get("model") or "uallak")[:60]
    agent, who, client_id = row.get("agent"), row.get("who") or "", row.get("client_id")
    nudge = text.strip() == READY
    # a reconnected line counts its turns from one again: the leg keeps two different turns from sharing a key
    key = f"{len(row.get('legs') or [])}:{count}:{hashlib.sha256(text.encode()).hexdigest()[:16]}"
    for done in row.get("turns") or []:
        if done.get("k") == key and not done.get("late"):    # the same turn asked again (a retry): the same words, no second run
            note["why"] = "the same turn asked again"
            yield from (_chunks(done["spoken"], model) if done.get("spoken") else _silent(model))
            return
    if row.get("ended_at") or time.time() - float(row.get("started") or 0) > MAX_SESSION_SECONDS:
        note["kind"] = "time_is_up"
        yield from _fixed(sid, row, key, TIME_IS_UP, model, store=not row.get("time_up_said"), flag="time_up_said")
        return
    job, real = _job(sid), heard(text) and not nudge
    with _lock:
        pending = bool(job["running"] or job["queue"] or job["answers"]) or bool(row.get("owed"))
        working = bool(job["running"] or job["queue"])
        job["seq"] += 1
        mine = job["seq"]
    small = _small_talk(text) if real else ""
    if small and not _hebrew(text):
        small = ""                                       # no line of ours in this language: the agent's own turn (never empty)
    folded = False
    if small and pending:
        # "ok" / "thanks" / "hello" said WHILE HE WORKS (or while his answer waits to be spoken) is not a second
        # turn: nothing restarts, nothing is queued, nobody is answered twice. The answer under way is the answer
        # (the owner's point 6) - and this call still gets WORDS: that answer, or a short line of ours.
        real, folded = False, True
    elif small == "greeting":
        # "Good morning, Uri ..." - the rest of the sentence is usually on its way. A beat to let it arrive: a newer
        # turn of this call means the greeting was only its opening, and it is not answered on its own.
        t_beat = time.time()
        while time.time() - t_beat < GREETING_BEAT_SECONDS:
            time.sleep(POLL_SECONDS)
            with _lock:
                newer = job["seq"] != mine
            if newer:
                note["why"] = "a greeting that was only the opening of a newer turn"
                yield from _quiet(body, model)
                _record_turn(sid, row, {"k": key, "spoken": "", "ms": 0, "chars": 0, "fixed": True, "folded": True})
                return
    if nudge and not pending:
        note["why"] = "the page's nudge, and nothing is waiting to be said"
        yield from _quiet(body, model)                   # the page asked, and nothing is waiting to be said
        return
    if not real and not pending:
        # AN UTTERANCE WITH NO WORDS IS NOT A TURN (the owner, 2026-12-07, after client 27's call): the vendor's
        # silence timeout ("..." = `user_turn_timeout`, 2026-12-08) and room noise arrive like speech. They get NO reply
        # at all - not even "I did not hear you", which is itself an answer to nobody and derailed that call. Counted,
        # never spoken; he waits for the client (`skip_turn`).
        note["why"] = "a turn with no words in it (noise, or the vendor's silence timeout)"
        yield from _quiet(body, model)
        _record_turn(sid, row, {"k": key, "spoken": "", "ms": 0, "chars": 0, "fixed": True, "noise": True,
                                **({"skipped": True} if offers_skip(body) else {})})
        return
    if small and not folded:
        # A GREETING / A THANKS IS ANSWERED AT ONCE, by a line of ours (`QUICK`): nothing to look into, nothing to
        # wait for. The agent's own turn is not run for it - that turn was what left the client in silence.
        note["kind"] = "quick"
        yield from _fixed(sid, row, key, quick_line(small, text, row), model, heard_text=text, quick=True, t0=time.time())
        return
    if real:
        _enqueue(sid, key, text, agent, who, client_id)

    t0 = beat = time.time()
    hold = None
    with _lock:
        job["waiters"] += 1                              # an answer that lands now is handed to THIS call
    if real and not small and not job["late_said"]:
        # HIS OWN WORDS START BEING WRITTEN THE MOMENT THE QUESTION ARRIVES (2026-12-12): started 0.2 s in, the line
        # had 1.8 s to be written and never once arrived in time. Every tenth of a second it can have, it has.
        hold = _start_holding(agent, text, row, client_id, sid)
    try:
        while _busy(job) and time.time() - t0 < WAIT_SECONDS:
            time.sleep(POLL_SECONDS)
            if hold is None and real and not small and not job["late_said"] and time.time() - t0 >= min(HOLD_AT_SECONDS, WAIT_SECONDS * 0.4):
                hold = _start_holding(agent, text, row, client_id, sid)   # his own words, written while the turn runs
            if time.time() - beat >= KEEPALIVE_SECONDS:
                beat = time.time()
                yield ": working\n\n"                    # a stream comment: nothing is spoken
    except GeneratorExit:
        with _lock:
            job["waiters"] -= 1
        if _busy(job):
            # The vendor closed THIS call (the client made a sound, or it asked again) while the question is still
            # being answered. The question is not lost and NOTHING is marked as "he already said he is looking into
            # it" - that mark used to turn every later call of the conversation into an empty answer (2026-12-12).
            # The next call waits for the same answer or says his holding line; with no call on the line the answer
            # is kept on the stored row (`_publish`) and the page nudges for it.
            _hold(sid)                                   # the work goes on
        raise
    owed = _take_owed(sid)
    with _lock:
        job["waiters"] -= 1
        answers, job["answers"] = owed + job["answers"], []
        still = bool(job["running"] or job["queue"])
        # "I am looking into it" is said for a QUESTION, once per wait. Small talk never reaches here as a question
        # (it was answered above, or folded into the answer under way).
        first = not answers and still and not job["late_said"] and real
        if still:
            # from here what is still being written (the answer, or its NEXT PIECE) is OWED: `_drain` keeps it on the
            # stored row, the page sees "working" - microphone closed - and nudges the line to speak it
            job["late_said"] = True
        more_coming = bool(answers) and still
        seen_on_the_way = job["narration"] if first else []
        if first:
            job["narration"] = []
    if still:
        _hold(sid)
    ms = int((time.time() - t0) * 1000)
    if not answers:
        # It takes time. He SAYS so at once - the client's own question named and where he is looking, in his own
        # words, ONCE per wait - followed by what the readers already found on the way (`_teller`), and comes back
        # and speaks the result: the page is told an answer is waiting and nudges this conversation (`pending`, `READY`).
        nth = len(row.get("turns") or [])
        if first:
            own, why = _own_words(hold)
            line = own or LOOKING[nth % len(LOOKING)]
            with _lock:
                job["said_now"].insert(0, line)
            line = " ".join([line] + seen_on_the_way)
            said = {}
            note["kind"] = "holding"
            try:
                yield from _fixed(sid, row, key, line, model, flag="late", ms=ms, late=True, own=bool(own), why=why, t0=t0,
                                  said=said)
            finally:
                if not said.get("handed"):
                    with _lock:
                        job["late_said"] = False         # nobody heard it: the next call says it
        elif still and (real or folded):
            # THE CLIENT SPOKE WHILE HE WORKS and "I am looking into it" was already said: a short line of ours, never
            # silence. What he added is in line (a question) or changes nothing (a thanks); the answer comes as before.
            note["kind"] = "still_working"
            lines = ADDED if real else STILL_ON_IT
            yield from _fixed(sid, row, key, lines[nth % len(lines)], model, ms=ms, t0=t0, folded=folded)
        elif folded and small:
            # the answer he was thanked for was spoken by another call meanwhile: the thanks still gets its word
            note["kind"] = "quick"
            yield from _fixed(sid, row, key, quick_line(small, text, row), model, heard_text=text, quick=True, ms=ms, t0=t0)
        else:
            # NOTHING TO SAY, and nobody is owed words: the page's own nudge with the answer already spoken, or a turn
            # whose answer another call of this conversation spoke (or took into a longer one). Logged with its reason.
            note["why"] = ("the page's nudge; the answer is still being written" if nudge and still else
                           "noise while he works" if still else
                           "another call of this conversation already spoke the answer")
            yield from _quiet(body, model) if (nudge or not real) else _silent(model)
        return
    with _lock:
        if not (job["running"] or job["queue"]):
            job["late_said"] = False
    if more_coming:
        try:
            _change(sid, lambda r: r.__setitem__("late", True))      # before he speaks: the page must never see "done"
        except Exception as e:
            print(f"[{SERVICE_NAME}] the rest of the answer was not marked as owed ({type(e).__name__})")
    say, handed = " ".join(answers), False
    try:
        for chunk in _chunks(say, model):
            yield chunk
            handed = True
    except GeneratorExit:
        if not handed:
            # nobody heard it: back on the STORED row, so the page sees "ready" and nudges the line (a next call of
            # the vendor takes it from there too). In memory only when the row cannot be written.
            kept = False
            try:
                kept = bool(_change(sid, lambda r: (r.__setitem__("owed", answers + (r.get("owed") or [])),
                                                    r.__setitem__("late", True))))
            except Exception as e:
                print(f"[{SERVICE_NAME}] an answer nobody heard was not kept on the row ({type(e).__name__})")
            if not kept:
                with _lock:
                    job["answers"] = answers + job["answers"]
        raise
    with _lock:
        traces, job["traces"] = job["traces"], []
    _record_turn(sid, row, {"k": key, "spoken": say, "ms": ms, "chars": len(say), "heard_chars": len(text) if real else 0,
                            "in": round(t0, 3), "at": round(time.time(), 3), **({"nudge": True} if nudge else {}),
                            **({"more_coming": True} if more_coming else {}),
                            **({"came_back": True} if owed else {}), **({"traces": traces} if traces else {})})


def _norm(line: str) -> str:
    return re.sub(r"[^\w ]", "", " ".join(str(line or "").lower().split()))


def holding_problem(line: str, said_before: list) -> str:
    """Why the agent's own holding line may NOT be spoken ("" = it may): short, one breath, no length of time, not a
    line of this call again. The reason is kept on the turn - a line that never passes must be seen, not guessed."""
    line = str(line or "").strip()
    if not line:
        return "empty"
    if len(line) < 8:
        return "too_short"
    if len(line) > HOLD_MAX_CHARS:
        return "too_long"
    if "\n" in line:
        return "two_lines"
    if "?" in line or "؟" in line:
        return "a_question"
    if _DURATION.search(line):
        return "names_a_time"
    mine = _norm(line)
    if not mine or any(mine == _norm(old) or mine[:18] == _norm(old)[:18] for old in said_before or []):
        return "said_before"
    return ""


def holding_ok(line: str, said_before: list) -> bool:
    return not holding_problem(line, said_before)


def _character(agent: str) -> tuple:
    """(the name he is called, how he sounds) - from the agents' own definitions, never a second copy."""
    from core import voice_agents
    persona = voice_agents.persona_of(agent)
    if not persona:
        from core import operator_agent
        return operator_agent.DISPLAY_NAME, ITZIK_CHARACTER
    from agents import support_agent
    spec = support_agent.PERSONAS.get(persona) or {}
    voice = spec.get("voice")
    if not voice:
        from core import manager_identity
        voice = manager_identity.MANAGER_VOICE
    return str(spec.get("name") or agent), str(voice)[:1800]


def _holding_line(agent: str, heard_text: str, said_before: list, client_id) -> str:
    """ONE small model call, metered as voice. The client HEARS this line, so it is never the cheap classification
    model (tests/test_chat_voices.py): the standard tier. The tests replace this seam."""
    from core.claude_json import safe_claude_json_call
    from core.model_routing import TIER_MODELS
    from core import voice_agents
    name, character = _character(agent)
    sources = SOURCES.get(voice_agents.persona_of(agent) or "", "the systems and the code it runs on")
    system = HOLD_SYSTEM.format(name=name, character=character, max=HOLD_MAX_CHARS, sources=sources)
    user = json.dumps({"the_client_just_said": str(heard_text or "")[:400], "already_said": list(said_before or [])[-6:]},
                      ensure_ascii=False)
    out = safe_claude_json_call(system, user, max_tokens=260, model=TIER_MODELS["standard"], client_id=client_id,
                                cost_category="voice", retry_empty=False, json_retry=False, timeout=4) or {}
    return {"line": " ".join(str(out.get("line") or "").split()),
            "topic": " ".join(str(out.get("topic") or "").split()).rstrip("?؟ ")[:TOPIC_MAX_CHARS]}


def _start_holding(agent, heard_text, row, client_id, sid: str = "") -> dict:
    """Writes his line BEHIND the turn; the turn never waits on it past the grace. The TOPIC it writes beside the line
    (the client's question as a heading) goes to the page at once (`pending` -> "Uri is checking: ...")."""
    hold = {"line": "", "topic": "", "done": threading.Event(), "error": "", "ms": None,
            "before": [t.get("spoken") for t in (row.get("turns") or []) if t.get("late") and t.get("spoken")]}

    def write():
        began = time.time()
        try:
            got = _holding_line(agent, heard_text, hold["before"], client_id)
            got = got if isinstance(got, dict) else {"line": str(got or "")}
            hold["line"], hold["topic"] = got.get("line") or "", got.get("topic") or ""
        except Exception as e:
            hold["error"] = type(e).__name__
            print(f"[{SERVICE_NAME}] his holding line was not written ({type(e).__name__})")
        finally:
            hold["ms"] = int((time.time() - began) * 1000)
            hold["done"].set()
        if hold.get("missed") and sid:
            # it arrived AFTER the fixed line was spoken: how long the writing really took is kept on that turn, so
            # the record says by how much it missed instead of only "not_arrived"
            def late(r):
                for t in reversed(r.get("turns") or []):
                    if t.get("late") and str(t.get("own_why") or "").startswith("not_arrived"):
                        t["own_why"] = f"not_arrived (written in {hold['ms']} ms" + (f", {hold['error']}" if hold["error"] else "") + ")"
                        break
            try:
                time.sleep(1.5)                           # the turn's own record is written right after the words leave
                _change(sid, late)
            except Exception as e:
                print(f"[{SERVICE_NAME}] how late his holding line was could not be noted ({type(e).__name__})")
        if hold["topic"] and sid:
            _note_now(sid, topic=hold["topic"])          # after the line is handed over: the turn never waits on it
    threading.Thread(target=write, daemon=True).start()
    return hold


def _own_words(hold) -> tuple:
    """(his line, "") when it arrived and passed the check; ("", why) = the net (a fixed line) speaks instead, and
    WHY is kept: never_started / not_arrived / error:<type> / check:<which rule> (+ how long the writing took)."""
    if not hold:
        return "", "never_started"
    if not hold["done"].wait(HOLD_GRACE_SECONDS):
        hold["missed"] = True
        return "", "not_arrived"
    took = f" ({hold['ms']} ms)" if hold.get("ms") is not None else ""
    if hold.get("error"):
        return "", f"error:{hold['error']}{took}"
    problem = holding_problem(hold["line"], hold["before"])
    return (hold["line"], "") if not problem else ("", f"check:{problem}{took}")


def _fixed(sid, row, key, line, model, store=True, flag="", ms=0, late=False, own=False, why="", t0=None,
           said=None, heard_text="", quick=False, folded=False):
    """A line of OURS, spoken. THE WORDS LEAVE FIRST (2026-12-12): storing the line and the turn's record are four
    database calls, and they used to run BEFORE the first byte - 1.4 s of the 3.4 s the vendor measured on a holding
    line, with its limit at 4. Stored right after, also when the vendor closed the call in the middle of the words;
    a line nobody was handed is not stored (`said["handed"]` tells the caller)."""
    said = said if isinstance(said, dict) else {}
    at = time.time()
    try:
        for chunk in _chunks(line, model):
            yield chunk
            said["handed"] = True
    finally:
        if said.get("handed"):
            if store:
                try:
                    if heard_text:
                        _heard_note(row.get("agent"), heard_text, row.get("client_id"))
                    _brain_note(row.get("agent"), line, row.get("who") or "", row.get("client_id"))
                except Exception as e:
                    print(f"[{SERVICE_NAME}] a fixed line was not stored ({type(e).__name__})")
            if flag:
                row[flag] = True
            _record_turn(sid, row, {"k": key, "spoken": line, "ms": ms, "chars": len(line), "fixed": True, "at": round(at, 3),
                                    **({"in": round(t0, 3)} if t0 else {}),
                                    **({"quick": True, "heard_chars": len(heard_text)} if quick else {}),
                                    **({"folded": True} if folded else {}),
                                    **({"late": True, "own_words": bool(own), **({"own_why": why} if why else {})} if late else {})})


def _record_turn(sid: str, row: dict, entry: dict):
    try:
        # calls of one conversation overlap: the STORED row is changed, never this call's old copy saved over it
        def add(stored):
            stored["turns"] = (stored.get("turns") or [])[-199:] + [entry]
            if row.get("time_up_said"):
                stored["time_up_said"] = True
            if entry.get("late") or entry.get("more_coming"):
                stored["late"] = True                    # an answer is owed from here (cleared when it is spoken)
        fresh = _change(sid, add)
        row["turns"] = fresh.get("turns") or (row.get("turns") or []) + [entry]
    except Exception as e:
        print(f"[{SERVICE_NAME}] the turn's measurement was not stored ({type(e).__name__})")


# ─── What our endpoint really returned (the owner, 2026-12-12) ────────────────

def note_conversation_id(sid: str, who: str, conversation_id: str) -> bool:
    """The PAGE says which conversation of the vendor this connection is (their id, one per connection of a call):
    what the endpoint's log is keyed to. An id only - never a word."""
    sid, row = _mine(sid, who)
    conv = re.sub(r"[^A-Za-z0-9_\-]", "", str(conversation_id or ""))[:80]
    if not conv or conv in (row.get("conversations") or []):
        return False
    _change(sid, lambda r: r.__setitem__("conversations", ((r.get("conversations") or []) + [conv])[-(MAX_LEGS + 2):]))
    return True


def _conversation_of(body: dict, row: dict) -> str:
    """The vendor's conversation id of THIS call of theirs: from the request itself when it carries it (the agent's
    prompt holds their `system__conversation_id` variable, core/voice_agents.PROMPT - UNVERIFIED live that they fill
    it in for a custom model), else the one the page reported for this connection."""
    for m in (body or {}).get("messages") or []:
        if isinstance(m, dict) and m.get("role") == "system":
            found = _CONVERSATION_ID.search(str(m.get("content") or ""))
            if found:
                return found.group(0)
    for name in ("conversation_id", "user_id", "user"):
        found = _CONVERSATION_ID.search(str((body or {}).get(name) or ""))
        if found:
            return found.group(0)
    known = (row or {}).get("conversations") or []
    return known[-1] if known else ""


def _log_line(entry: dict) -> str:
    order = ("conv", "session", "leg", "status", "code", "bytes", "spoken_chars", "empty", "kind", "why", "first_byte_ms",
             "total_ms", "ended", "heard_chars", "nudge")
    return " ".join(f"{k}={str(entry[k]).replace(' ', '_')}" for k in order if entry.get(k) not in (None, ""))


def answered(sid: str, row: dict, body: dict, t0: float = None):
    """`turn`, with what really went out written down: ONE printed line and ONE entry on the call's row per call of
    the vendor - HTTP status, bytes, spoken characters, empty or not, time to the first byte, how it ended (done /
    cancelled = the vendor closed the connection first / error). Changes nothing that is said."""
    t0 = t0 or time.time()
    note = {}
    count, text = _last_user((body or {}).get("messages"))
    entry = {"at": _now().isoformat(), "conv": _conversation_of(body, row) or "unknown", "session": sid,
             "leg": len(row.get("legs") or []) + 1, "status": 200, "bytes": 0, "spoken_chars": 0, "first_byte_ms": None,
             "ended": "done", "heard_chars": len(text) if heard(text) and text.strip() != READY else 0,
             **({"nudge": "yes"} if text.strip() == READY else {})}
    skipped = False
    inner = turn(sid, row, body, note)
    try:
        for chunk in inner:
            if chunk.startswith("data:"):
                if entry["first_byte_ms"] is None:
                    entry["first_byte_ms"] = int((time.time() - t0) * 1000)
                try:
                    delta = (json.loads(chunk[5:].strip()).get("choices") or [{}])[0].get("delta") or {}
                    entry["spoken_chars"] += len(str(delta.get("content") or ""))
                    skipped = skipped or bool(delta.get("tool_calls"))
                except Exception:
                    pass                                 # "[DONE]"
            entry["bytes"] += len(chunk.encode("utf-8"))
            yield chunk
    except GeneratorExit:
        entry["ended"] = "cancelled"
        inner.close()                                    # the turn's own handling of a closed call runs now
        raise
    except Exception as e:
        entry["ended"] = "error:" + type(e).__name__
        raise
    finally:
        entry["total_ms"] = int((time.time() - t0) * 1000)
        entry["empty"] = "no" if entry["spoken_chars"] else "yes"
        entry["kind"] = note.get("kind") or ("skip_turn" if skipped else "answer" if entry["spoken_chars"] else "empty")
        if not entry["spoken_chars"]:
            entry["why"] = note.get("why") or ("cancelled before any words" if entry["ended"] == "cancelled" else "not recorded")
        print(f"[voice_llm] {_log_line(entry)}")
        try:
            kept = {k: v for k, v in entry.items() if k != "session"}
            _change(sid, lambda r: r.__setitem__("llm", ((r.get("llm") or []) + [kept])[-LLM_LOG_KEPT:]))
        except Exception as e:
            print(f"[{SERVICE_NAME}] the endpoint's log entry was not stored ({type(e).__name__})")


def refused(code: str, body: dict, status: int = 401) -> dict:
    """A call of the vendor we did NOT answer (wrong header, a bad or expired token, a session that is gone): the
    vendor reports it only as "custom_llm generation failed". Printed and kept, with the conversation id when the
    request carries one and the session the token names (unverified - the token did not pass)."""
    sid = ""
    try:
        payload = _token_of(body if isinstance(body, dict) else {}).split(".", 1)[0]
        sid = re.sub(r"[^0-9a-f]", "", str(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("s") or ""))[:32]
    except Exception:
        sid = ""
    entry = {"at": _now().isoformat(), "conv": _conversation_of(body if isinstance(body, dict) else {}, {}) or "unknown",
             "session": sid, "status": int(status), "code": re.sub(r"[^A-Z_]", "", str(code or ""))[:40], "bytes": 0,
             "spoken_chars": 0, "empty": "yes"}
    print(f"[voice_llm] {_log_line(entry)}")
    try:
        from core import work_requests
        kept = work_requests._read(REFUSED_KEY) or []
        work_requests._write(REFUSED_KEY, ((kept if isinstance(kept, list) else []) + [entry])[-REFUSED_KEPT:])
    except Exception as e:
        print(f"[{SERVICE_NAME}] a refused call was not kept ({type(e).__name__})")
    return entry


def refusals() -> list:
    try:
        from core import work_requests
        kept = work_requests._read(REFUSED_KEY) or []
        return [r for r in kept if isinstance(r, dict)][-15:]
    except Exception:
        return []
