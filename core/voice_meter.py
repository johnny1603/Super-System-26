"""What voice COSTS, measured from the first version (docs/VOICE.md §Cost), and the read-aloud button.

Two things are charged by the vendor, and both are measured here:
- a CONVERSATION, by its length. Measured twice: our own clock (start to end), and the vendor's own record of the
  conversation (its duration and what it charged), read after it closes (`settle`).
- a message READ ALOUD (the speaker button), by characters. Every request is logged with its length, whether the
  audio came from our content cache (nothing sent, nothing charged) and what the vendor's answer said it charged.

THE NUMBERS ARE THE VENDOR'S OR THEY ARE NOT SHOWN. We hold no price list of theirs: a charge is their own figure from
their own answer (their credits, and a money figure when their record carries one). Money for a figure that came in
credits only is shown ONLY when the owner typed what one credit costs him (admin setting `voice_usd_per_credit`) -
unset = credits only, never a guess.

`report()` answers the owner's two questions: cost per minute of conversation, and cost per thousand characters read
aloud - with and without the content cache.

The content cache is in this instance's memory (the same text in the same voice is sent once per instance).

THE WAIT BEFORE THE FIRST SOUND (2026-12-07), three steps, cheapest first:
1. STREAMED. A client's read-aloud is sent on as the vendor makes it (`speak_stream`): one making of a text is ONE
   flight in this instance, whoever asks meanwhile reads the same flight (never a second charge), and it is finished
   and kept even when the page stops listening. Every flight records two times of ours: until the FIRST piece arrived
   (what the client waits now) and until the WHOLE file was there (what he waited before, when we answered only then).
2. KEPT PER MESSAGE - on the client's own device (the page's cache, 30 days, emptied when he signs out). We store NO
   audio: nothing new to keep, to delete with the client or to write into the privacy policy. It therefore does NOT
   follow the conversation's history (that stays on our side until the client is deleted): after 30 days, on another
   device, or after signing out, a press makes the audio again and is charged again.
3. AHEAD, NARROW. The next message's audio is made before the press ONLY when the client played the two messages of
   ours just before it in that window (`may_prepare`, decided HERE from what `note_played` recorded - never on the
   page's word). Anyone else: nothing is made in advance, ever.
What the client really waited is the page's own stopwatch, press to first sound, sent with `note_played` (`heard`).
"""
import hashlib
import threading
import time
from datetime import datetime, timezone

SERVICE_NAME = "voice_meter"
LOG = "voice_log"                 # app_settings: {"conversations": [...], "reads": [...]}
KEEP = 400
SPEAK_MAX_CHARS = 2500
TTS_MODEL_SETTING = "voice_tts_model"
DEFAULT_TTS_MODEL = "eleven_v4_turbo"
RATE_SETTING = "voice_usd_per_credit"
CACHE_MAX = 64
SETTLE_TRIES = 6
PLAYED_PREFIX = "voice_played:"   # app_settings, per client: {persona: [fingerprints of our messages he played]}
PLAYED_KEEP = 30
AHEAD_AFTER = 2                   # played this many of our messages in a row -> the next one is made ahead
HEARD_SOURCES = ("stream", "whole", "server", "device", "ahead")
FIRST_PIECE_SECONDS = 150

_cache = {}                       # content key -> (audio bytes, last used)
_flights = {}                     # content key -> the making in progress
_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def owner_key(client_id) -> str:
    return f"client:{int(client_id)}" if client_id else "internal"


def _read() -> dict:
    from core import voice_session
    value = voice_session._read(LOG)
    value = value if isinstance(value, dict) else {}
    value.setdefault("conversations", [])
    value.setdefault("reads", [])
    value.setdefault("heard", [])
    return value


def _write(value: dict):
    from core import voice_session
    value["conversations"] = value["conversations"][-KEEP:]
    value["reads"] = value["reads"][-KEEP:]
    value["heard"] = (value.get("heard") or [])[-KEEP:]
    voice_session._write(LOG, value)


def _setting(key: str, default=""):
    try:
        from core import admin_service
        return admin_service.get_setting(key, default)
    except Exception:
        return default


def usd_per_credit():
    """What ONE vendor credit costs the owner, as he typed it - or None (then money is not shown for credit figures)."""
    try:
        value = float(_setting(RATE_SETTING, 0) or 0)
        return value if value > 0 else None
    except Exception:
        return None


def _record_cost(category: str, client_id, usd, details: dict):
    try:
        from core import cost_tracker
        ils = round(float(usd) * cost_tracker.USD_TO_ILS, 4) if usd is not None else 0.0
        cost_tracker.record_cost(category, ils, client_id or cost_tracker.INTERNAL,
                                 {**details, "usd_known": usd is not None}, usd=float(usd) if usd is not None else 0.0,
                                 cost_category="voice")
    except Exception as e:
        print(f"[{SERVICE_NAME}] the cost row was not written ({type(e).__name__})")


# ─── Conversations ───────────────────────────────────────────────────────────

def minutes_today(owner: str) -> float:
    """Conversation minutes of this owner today (UTC), by our own clock - what the daily safety valve counts."""
    try:
        day = _now().date().isoformat()
        return round(sum(float(c.get("seconds") or 0) for c in _read()["conversations"]
                         if c.get("owner") == owner and str(c.get("ended_at") or "")[:10] == day) / 60.0, 2)
    except Exception as e:
        print(f"[{SERVICE_NAME}] today's minutes were not read ({type(e).__name__}) - the cap was not applied")
        return 0.0


def note_conversation(sid: str, row: dict):
    """A conversation ended: its line in the log (our clock + the turns' measured times), then the vendor's figures."""
    turns = [t for t in (row.get("turns") or []) if not t.get("fixed")]
    entry = {"session": sid, "agent": row.get("agent"), "owner": owner_key(row.get("client_id")), "client_id": row.get("client_id"),
             "started_at": row.get("started_at"), "ended_at": row.get("ended_at"), "seconds": row.get("seconds"),
             "conversation_id": row.get("conversation_id") or "", "turns": len(turns),
             "turn_ms": [int(t.get("ms") or 0) for t in turns][:60],
             "late_turns": sum(1 for t in (row.get("turns") or []) if t.get("late")),
            "late_own_words": sum(1 for t in (row.get("turns") or []) if t.get("late") and t.get("own_words")),
             "came_back": sum(1 for t in (row.get("turns") or []) if t.get("came_back")),
             # the PAGE's stopwatch: the client's words ended -> the agent's answer started (core/voice_session.note_gaps)
             "gap_ms": [int(g) for g in (row.get("gaps") or [])][:120],
             "reconnects": [str(leg.get("why") or "") for leg in (row.get("legs") or [])][:10],
             "settled": False, "tries": 0}
    try:
        log = _read()
        log["conversations"].append(entry)
        _write(log)
    except Exception as e:
        print(f"[{SERVICE_NAME}] the conversation was not logged ({type(e).__name__})")
        return
    settle()


def _vendor_figures(details: dict) -> dict:
    """What the vendor's own record says of ONE conversation. Only fields their API reference names."""
    meta = details.get("metadata") if isinstance(details.get("metadata"), dict) else {}
    out = {"status": details.get("status")}
    if isinstance(meta.get("call_duration_secs"), (int, float)):
        out["vendor_seconds"] = meta["call_duration_secs"]
    if isinstance(meta.get("cost"), (int, float)):
        out["credits"] = meta["cost"]
    if isinstance(meta.get("cost_fiat"), (int, float)):
        out["usd"] = meta["cost_fiat"]
    # WHY THE CALL ENDED (2026-12-08): the owner read client 27's records - six of ten calls ended
    # termination_reason "custom_llm generation failed", error {code 1002, error_type "llm_error"}: OUR endpoint did
    # not answer in time, and the call was charged anyway. Read wherever the record carries it (metadata or top level).
    reason = meta.get("termination_reason") or details.get("termination_reason")
    error = meta.get("error") if isinstance(meta.get("error"), dict) else details.get("error")
    if isinstance(reason, str) and reason:
        out["termination_reason"] = reason[:200]
    if isinstance(error, dict) and (error.get("error_type") or error.get("code") is not None):
        out["vendor_error"] = {"code": error.get("code"), "type": str(error.get("error_type") or "")[:60]}
    if failed_on_our_side(out):
        out["failed"] = "llm_error"
    return out


def failed_on_our_side(figures: dict) -> bool:
    """A call that ended because OUR custom LLM failed: paid for, and nothing came of it."""
    error = figures.get("vendor_error") or {}
    reason = str(figures.get("termination_reason") or "").lower()
    return error.get("type") == "llm_error" or "custom_llm" in reason or "generation failed" in reason


def settle() -> int:
    """Reads the vendor's record for every conversation still waiting for it, and writes its cost row ONCE."""
    from core import elevenlabs_service, voice_agents
    key = voice_agents.api_key()
    try:
        log = _read()
    except Exception:
        return 0
    done = 0
    for entry in log["conversations"]:
        if entry.get("settled"):
            continue
        entry["tries"] = int(entry.get("tries") or 0) + 1
        figures = {}
        if key and entry.get("conversation_id"):
            try:
                figures = _vendor_figures(elevenlabs_service.conversation_details(key, entry["conversation_id"]))
            except Exception as e:
                figures = {"read_failed": type(e).__name__}
        ready = figures.get("status") in ("done", "failed") and ("credits" in figures or "usd" in figures or "vendor_seconds" in figures)
        if not ready and entry["tries"] < SETTLE_TRIES:
            continue
        entry.update({k: v for k, v in figures.items() if k != "status"})
        entry["settled"], entry["vendor_read"] = True, bool(ready)
        usd = entry.get("usd")
        if usd is None and entry.get("credits") is not None and usd_per_credit():
            usd = round(float(entry["credits"]) * usd_per_credit(), 6)
        _record_cost("voice_conversation", entry.get("client_id"), usd,
                     {"seconds": entry.get("seconds"), "vendor_seconds": entry.get("vendor_seconds"),
                      "credits": entry.get("credits"), "agent": entry.get("agent"),
                      # paid for nothing: the owner's activity timeline and voice report show it by name
                      **({"failed": entry["failed"], "failed_reason": entry.get("termination_reason") or "llm_error",
                          "vendor_error": entry.get("vendor_error")} if entry.get("failed") else {}),
                      **({"termination_reason": entry["termination_reason"]} if entry.get("termination_reason") else {})})
        done += 1
    try:
        _write(log)
    except Exception as e:
        print(f"[{SERVICE_NAME}] the settled figures were not stored ({type(e).__name__})")
    return done


# ─── Read aloud ──────────────────────────────────────────────────────────────

def tts_model() -> str:
    # the production model (the owner read it on the vendor's records, 2026-12-08); v3 was assumed here before
    return str(_setting(TTS_MODEL_SETTING, "") or "").strip() or DEFAULT_TTS_MODEL


def speak(agent: str, text: str, client_id=None) -> bytes:
    """MP3 of `text` in the agent's own voice. The same text in the same voice is sent to the vendor once (the
    content cache); every request is logged either way. Raises VoiceError by name."""
    from core import elevenlabs_service, voice_agents, voice_session
    spec = voice_agents.AGENTS.get(agent)
    if not spec:
        raise voice_session.VoiceError("ERR_VOICE_AGENT")
    if not voice_agents.open_for(agent, client_id):           # per client: the same gate as a conversation
        raise voice_session.VoiceError("ERR_VOICE_NOT_OPEN")
    text = voice_session.spoken(text)[:SPEAK_MAX_CHARS]
    if not text:
        raise voice_session.VoiceError("ERR_VOICE_NOTHING_TO_READ")
    model = tts_model()
    key = hashlib.sha256(f"{spec['voice_id']}|{model}|{text}".encode()).hexdigest()
    with _lock:
        hit = _cache.get(key)
        if hit:
            _cache[key] = (hit[0], time.time())
    if hit:
        _log_read(agent, client_id, len(text), True, None, model)
        return hit[0]
    api_key = voice_agents.api_key()
    if not api_key:
        raise voice_session.VoiceError("ERR_VOICE_NOT_CONFIGURED", voice_agents.KEY_ENV)
    try:
        audio, charged = elevenlabs_service.speech(api_key, spec["voice_id"], text, model)
    except elevenlabs_service.ElevenLabsError as e:
        raise voice_session.VoiceError("ERR_VOICE_VENDOR", f"{e.status} {e.code}".strip())
    with _lock:
        _cache[key] = (audio, time.time())
        while len(_cache) > CACHE_MAX:
            _cache.pop(min(_cache, key=lambda k: _cache[k][1]))
    _log_read(agent, client_id, len(text), False, charged, model)
    usd = round(charged * usd_per_credit(), 6) if charged is not None and usd_per_credit() else None
    _record_cost("voice_read_aloud", client_id, usd, {"chars": len(text), "credits": charged, "agent": agent, "model": model})
    return audio


def _log_read(agent, client_id, chars, cached, charged, model, **more):
    try:
        log = _read()
        log["reads"].append({"at": _now().isoformat(), "agent": agent, "owner": owner_key(client_id), "chars": int(chars),
                             "cached": bool(cached), "credits": charged, "model": model,
                             **{k: v for k, v in more.items() if v is not None}})
        _write(log)
    except Exception as e:
        print(f"[{SERVICE_NAME}] the read-aloud was not logged ({type(e).__name__})")


# ─── Read aloud, streamed (the client chat) ──────────────────────────────────

class _Flight:
    """ONE making of one text in one voice. The maker adds the pieces; any number of readers follow them."""

    def __init__(self):
        self.pieces, self.done, self.error = [], False, None
        self.cond = threading.Condition()
        self.started = time.time()
        self.first_ms = self.full_ms = None

    def add(self, piece: bytes):
        with self.cond:
            if self.first_ms is None:
                self.first_ms = int((time.time() - self.started) * 1000)
            self.pieces.append(piece)
            self.cond.notify_all()

    def close(self, error=None):
        with self.cond:
            self.error, self.done = error, True
            self.full_ms = int((time.time() - self.started) * 1000)
            self.cond.notify_all()

    def wait_first(self):
        """Until the first piece is here - or the refusal, raised by name before anything was answered."""
        deadline = time.time() + FIRST_PIECE_SECONDS
        with self.cond:
            while not self.pieces and not self.done and time.time() < deadline:
                self.cond.wait(timeout=1.0)
            if not self.pieces:
                raise self.error or _voice_error("ERR_VOICE_VENDOR", "no audio")

    def read(self):
        at = 0
        while True:
            with self.cond:
                while at >= len(self.pieces) and not self.done:
                    self.cond.wait(timeout=1.0)
                if at >= len(self.pieces):
                    return                                  # finished - or broke midway: what was sent was sent
                piece = self.pieces[at]
                at += 1
            yield piece


def _voice_error(code: str, detail: str = ""):
    from core import voice_session
    return voice_session.VoiceError(code, detail)


def _make(flight: _Flight, key: str, agent: str, voice_id: str, text: str, model: str, client_id, ahead: bool):
    """The maker's thread: the vendor's stream into the flight; a stream the vendor refuses is asked ONCE the old way
    (the whole file) so a model that cannot be streamed still plays. Kept, logged and charged when it is whole."""
    from core import elevenlabs_service, voice_agents
    info, how, error = {}, "stream", None
    try:
        api_key = voice_agents.api_key()
        if not api_key:
            raise _voice_error("ERR_VOICE_NOT_CONFIGURED", voice_agents.KEY_ENV)
        try:
            for piece in elevenlabs_service.speech_stream(api_key, voice_id, text, model, info):
                flight.add(piece)
        except elevenlabs_service.ElevenLabsError as refused:
            if flight.pieces:
                raise
            print(f"[{SERVICE_NAME}] the streamed read was refused ({refused.status} {refused.code}); asked for the whole file")
            how = "whole_after_refusal"
            audio, charged = elevenlabs_service.speech(api_key, voice_id, text, model)
            info["charged"] = charged
            flight.add(audio)
    except Exception as e:
        from core import voice_session
        error = e if isinstance(e, voice_session.VoiceError) else _voice_error(
            "ERR_VOICE_VENDOR", f"{getattr(e, 'status', '')} {getattr(e, 'code', '') or type(e).__name__}".strip())
    whole = not error
    flight.close(error)
    with _lock:
        _flights.pop(key, None)
        if whole:
            _cache[key] = (b"".join(flight.pieces), time.time())
            while len(_cache) > CACHE_MAX:
                _cache.pop(min(_cache, key=lambda k: _cache[k][1]))
    if not flight.pieces:
        return                                              # refused before anything: nothing made, nothing charged
    charged = info.get("charged")
    _log_read(agent, client_id, len(text), False, charged, model, how=how, ahead=bool(ahead) or None,
              first_ms=flight.first_ms, full_ms=flight.full_ms, broke=None if whole else True)
    usd = round(charged * usd_per_credit(), 6) if charged is not None and usd_per_credit() else None
    _record_cost("voice_read_aloud", client_id, usd, {"chars": len(text), "credits": charged, "agent": agent, "model": model,
                                                      "ahead": bool(ahead)})


def speak_stream(agent: str, text: str, client_id=None, ahead: bool = False) -> tuple:
    """(the audio as an iterator of pieces, "cache" | "vendor"). Returns once the FIRST piece exists, so the answer
    can start then. The same gate, the same words and the same content cache as `speak`. Raises VoiceError by name."""
    from core import voice_agents, voice_session
    spec = voice_agents.AGENTS.get(agent)
    if not spec:
        raise voice_session.VoiceError("ERR_VOICE_AGENT")
    if not voice_agents.open_for(agent, client_id):
        raise voice_session.VoiceError("ERR_VOICE_NOT_OPEN")
    text = voice_session.spoken(text)[:SPEAK_MAX_CHARS]
    if not text:
        raise voice_session.VoiceError("ERR_VOICE_NOTHING_TO_READ")
    model = tts_model()
    key = hashlib.sha256(f"{spec['voice_id']}|{model}|{text}".encode()).hexdigest()
    with _lock:
        hit = _cache.get(key)
        if hit:
            _cache[key] = (hit[0], time.time())
        flight = None if hit else _flights.get(key)
        if not hit and flight is None:
            flight = _flights[key] = _Flight()
            threading.Thread(target=_make, args=(flight, key, agent, spec["voice_id"], text, model, client_id, ahead),
                             name="voice-read-aloud", daemon=True).start()
    if hit:
        _log_read(agent, client_id, len(text), True, None, model)
        return iter([hit[0]]), "cache"
    flight.wait_first()
    return flight.read(), "vendor"


# ─── Who played what (the ahead rule, and the client's own stopwatch) ────────

def _fingerprint(value) -> str:
    value = "".join(c for c in str(value or "").lower() if c in "0123456789abcdef")
    return value if len(value) == 64 else ""


def played(client_id, persona: str) -> list:
    from core import voice_session
    try:
        value = voice_session._read(f"{PLAYED_PREFIX}{int(client_id)}")
        return list((value or {}).get(str(persona)) or []) if isinstance(value, dict) else []
    except Exception as e:
        print(f"[{SERVICE_NAME}] what was played was not read ({type(e).__name__}) - nothing is made ahead")
        return []


def note_played(client_id, persona: str, wanted: str, ms=None, source: str = "") -> bool:
    """The client heard one of OUR stored messages in this window. Only a message that is really ours there counts.
    `ms` = the page's stopwatch from the press to the first sound, kept with where the audio came from."""
    from core import voice_session
    wanted = _fingerprint(wanted)
    if not wanted or not voice_session.client_message_text(client_id, persona, wanted):
        return False
    try:
        key = f"{PLAYED_PREFIX}{int(client_id)}"
        value = voice_session._read(key)
        value = value if isinstance(value, dict) else {}
        row = [d for d in (value.get(str(persona)) or []) if d != wanted] + [wanted]
        value[str(persona)] = row[-PLAYED_KEEP:]
        voice_session._write(key, value)
        if isinstance(ms, (int, float)) and 0 < ms < 600000 and source in HEARD_SOURCES:
            log = _read()
            log["heard"].append({"at": _now().isoformat(), "owner": owner_key(client_id), "ms": int(ms), "source": source})
            _write(log)
    except Exception as e:
        print(f"[{SERVICE_NAME}] the play was not recorded ({type(e).__name__})")
        return False
    return True


def may_prepare(client_id, persona: str, wanted: str) -> bool:
    """AHEAD ONLY FOR A LISTENER: true when `wanted` is one of our messages in this window AND the client played the
    AHEAD_AFTER messages of ours just before it. Anything else - unknown message, a shorter history, one of the two
    not played, a failed read - is no, and nothing is made."""
    from core import voice_session
    wanted = _fingerprint(wanted)
    if not wanted:
        return False
    try:
        ours = [voice_session.digest(r.get("content") or "") for r in voice_session._client_messages(client_id, persona)
                if r.get("direction") == "outbound"]                       # newest first
    except Exception:
        return False
    if wanted not in ours:
        return False
    before = ours[ours.index(wanted) + 1:][:AHEAD_AFTER]
    heard = set(played(client_id, persona))
    return len(before) == AHEAD_AFTER and all(d in heard for d in before)


# ─── The owner's numbers ─────────────────────────────────────────────────────

def _median(values: list):
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else round((values[mid - 1] + values[mid]) / 2, 1)


GAP_SINCE = "2026-12-08"           # conversations from this day on carry the page's stopwatch


def _gap(convs: list) -> dict:
    """The client finished speaking -> the agent started answering, as the client's own page timed it. There is NO
    such figure for conversations before the stopwatch existed: `before` is our server's time alone, said as that."""
    gaps = sorted(g for c in convs for g in (c.get("gap_ms") or []))
    older = [m for c in convs if str(c.get("started_at") or "") < GAP_SINCE for m in (c.get("turn_ms") or []) if m]
    return {"timed_turns": len(gaps),
            "median_seconds": round(_median(gaps) / 1000.0, 2) if gaps else None,
            "slowest_tenth_seconds": round(gaps[int(len(gaps) * 0.9)] / 1000.0, 2) if len(gaps) >= 10 else None,
            "before_server_only_turns": len(older),
            "before_server_only_median_seconds": round(_median(older) / 1000.0, 2) if older else None}


def report() -> dict:
    """Every figure with what it stands on; None = not measured (never a zero in its place)."""
    settle()
    log = _read()
    rate = usd_per_credit()
    convs = [c for c in log["conversations"] if c.get("seconds")]
    measured = [c for c in convs if c.get("vendor_read") and (c.get("credits") is not None or c.get("usd") is not None)]
    minutes = lambda rows: sum(float(c.get("vendor_seconds") or c.get("seconds") or 0) for c in rows) / 60.0   # noqa: E731
    credits = sum(float(c.get("credits") or 0) for c in measured if c.get("credits") is not None)
    has_credits = any(c.get("credits") is not None for c in measured)
    usd_rows = [c for c in measured if c.get("usd") is not None]
    ms = [m for c in convs for m in (c.get("turn_ms") or [])]
    conversation = {
        "conversations": len(convs), "minutes_our_clock": round(sum(float(c["seconds"]) for c in convs) / 60.0, 2),
        "with_vendor_figures": len(measured), "waiting_for_vendor_figures": sum(1 for c in log["conversations"] if not c.get("settled")),
        "credits_per_minute": round(credits / minutes(measured), 2) if has_credits and minutes(measured) else None,
        "usd_per_minute_vendor_figure": (round(sum(float(c["usd"]) for c in usd_rows) / minutes(usd_rows), 4)
                                         if usd_rows and minutes(usd_rows) else None),
        "usd_per_minute_from_typed_rate": (round(credits * rate / minutes(measured), 4)
                                           if rate and has_credits and minutes(measured) else None),
        # paid for nothing: calls the vendor ended because OUR endpoint failed (2026-12-08)
        "failed_on_our_side": sum(1 for c in convs if c.get("failed")),
        "failed_on_our_side_credits": (round(sum(float(c.get("credits") or 0) for c in convs if c.get("failed")), 2)
                                       if any(c.get("failed") and c.get("credits") is not None for c in convs) else None),
        "ended_by": {r: sum(1 for c in convs if c.get("termination_reason") == r)
                     for r in sorted({c.get("termination_reason") for c in convs if c.get("termination_reason")})},
        "turns": len(ms), "turn_seconds_median": round(_median(ms) / 1000.0, 2) if ms else None,
        "turn_seconds_max": round(max(ms) / 1000.0, 2) if ms else None,
        "turns_past_the_wait": sum(int(c.get("late_turns") or 0) for c in convs),
            "looking_in_his_own_words": sum(int(c.get("late_own_words") or 0) for c in convs),
        "came_back_and_spoke": sum(int(c.get("came_back") or 0) for c in convs),
        "gap": _gap(convs),
        "reconnects": sum(len(c.get("reconnects") or []) for c in convs),
        "reconnect_reasons": sorted({r for c in convs for r in (c.get("reconnects") or []) if r})[:12],
    }
    reads = log["reads"]
    sent = [r for r in reads if not r.get("cached")]
    priced = [r for r in sent if r.get("credits") is not None]
    chars_all, chars_sent = sum(r["chars"] for r in reads), sum(r["chars"] for r in sent)
    chars_priced, read_credits = sum(r["chars"] for r in priced), sum(float(r["credits"]) for r in priced)
    # the share of what was read that had to be sent at all: what the cache saved, applied to the measured price
    sent_share = chars_sent / chars_all if chars_all else None
    without = round(read_credits / chars_priced * 1000, 2) if chars_priced else None
    with_cache = round(without * sent_share, 2) if without is not None and sent_share is not None else None
    read_aloud = {
        "requests": len(reads), "from_cache": len(reads) - len(sent), "characters_read": chars_all, "characters_sent": chars_sent,
        "sent_with_a_vendor_charge_figure": len(priced),
        "credits_per_1000_chars_without_cache": without, "credits_per_1000_chars_with_cache": with_cache,
        "usd_per_1000_chars_without_cache": round(without * rate, 4) if rate and without is not None else None,
        "usd_per_1000_chars_with_cache": round(with_cache * rate, 4) if rate and with_cache is not None else None,
        "model": tts_model(),
    }
    # THE WAIT BEFORE THE FIRST SOUND. Ours, per making: until the first piece (now) and until the whole file (before
    # streaming, when we answered only then). The client's own, per press: his page's stopwatch, by where it came from.
    timed = [r for r in sent if r.get("first_ms") is not None and r.get("full_ms") is not None and r.get("how") == "stream"]
    heard = log.get("heard") or []
    by_source = {}
    for source in HEARD_SOURCES:
        values = [h["ms"] for h in heard if h.get("source") == source]
        if values:
            by_source[source] = {"presses": len(values), "median_seconds": round(_median(values) / 1000.0, 2),
                                 "slowest_seconds": round(max(values) / 1000.0, 2)}
    read_aloud["wait"] = {
        "streamed_makings_timed": len(timed),
        "before_whole_file_seconds_median": round(_median([r["full_ms"] for r in timed]) / 1000.0, 2) if timed else None,
        "after_first_piece_seconds_median": round(_median([r["first_ms"] for r in timed]) / 1000.0, 2) if timed else None,
        "made_ahead": sum(1 for r in sent if r.get("ahead")),
        "asked_whole_after_a_refused_stream": sum(1 for r in sent if r.get("how") == "whole_after_refusal"),
        "press_to_first_sound_by_source": by_source or None,
    }
    notes = []
    if not rate:
        notes.append(f"Money is shown only where the vendor's own record gives it: the admin setting {RATE_SETTING} is not set.")
    if sent and not priced:
        notes.append("The vendor's answers to the read-aloud requests carried no charge figure: characters are counted, the price is not measured.")
    if convs and not measured:
        notes.append("No conversation has the vendor's own figures yet (their record may still be closing, or it carried no cost).")
    notes.append("The content cache lives in one server instance's memory: 'with cache' is what THIS period's repeats saved.")
    return {"at": _now().isoformat(), "usd_per_credit_typed": rate, "conversation": conversation, "read_aloud": read_aloud, "notes": notes}
