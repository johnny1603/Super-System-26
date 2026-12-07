"""Low-level ElevenLabs plumbing — professional VOICE CLONING of a real
person's voice. HTTP only; consent enforcement and business logic live in
agents/avatar_agent.py (a voice is someone's likeness exactly like a face —
the same mandatory-consent rigor applies).

Billing: the CLIENT'S own ElevenLabs account and API key (client_accounts,
platform='elevenlabs') — their plan, their card; we only operate. Instant
Voice Cloning (v1/voices/add) is available on their standard paid plans.

Errors: every failure raises ElevenLabsError(status, code) — `code` is
ElevenLabs' own `detail.status` when it sends one (invalid_api_key,
quota_exceeded, missing_permissions, voice_limit_reached, …). `plain_he()`
turns it into one plain Hebrew sentence for STAFF (admin endpoints, admin
alerts) — it names the vendor on purpose. A client never sees it: a provider
failure reaches the client only as "the team is on it" (core/agent_actions
_FAILED). Neither the key nor the response body is ever put in a message or
a log.

VERIFICATION STATUS: written against the public docs (this API has been
stable for years), never run with a live key. The first live test is the
internal client 27 path (docs/CREATIVE-TOOLS.md).
"""
import os

import httpx

API_BASE = os.environ.get("ELEVENLABS_API_BASE", "https://api.elevenlabs.io")
TIMEOUT = 120


class ElevenLabsError(RuntimeError):
    def __init__(self, status: int, code: str = "", what: str = ""):
        super().__init__(f"elevenlabs {what} failed: {status} {code}".strip())
        self.status, self.code, self.what = int(status or 0), code or "", what
        self.said = ""                     # the vendor's own refusal text: set only by save_agent, for the owner

    @property
    def key_rejected(self) -> bool:
        return self.status == 401 and self.code in ("", "invalid_api_key", "unauthorized")


def _error(response: httpx.Response, what: str) -> ElevenLabsError:
    code = ""
    try:
        detail = (response.json() or {}).get("detail")
        if isinstance(detail, dict):
            code = str(detail.get("status") or detail.get("code") or "")[:60]
    except Exception:
        pass
    return ElevenLabsError(response.status_code, code, what)


_PLAIN_HE = {
    "invalid_api_key": "ElevenLabs לא מכיר את המפתח שהודבק. צריך ליצור מפתח חדש בחשבון ה-ElevenLabs ולהדביק אותו בכרטיס ElevenLabs.",
    "quota_exceeded": "נגמרה המכסה החודשית בחשבון ה-ElevenLabs שלך. אפשר להגדיל את המסלול אצלם או לחכות לחודש הבא.",
    "missing_permissions": "למפתח ה-ElevenLabs חסרה הרשאה לפעולה הזו. ביצירת המפתח אצלם צריך לאפשר גישה לקולות (Voices) ולהקראה (Text to Speech).",
    "voice_limit_reached": "הגעתם למספר הקולות המרבי בחשבון ה-ElevenLabs. מוחקים שם קול ישן שלא בשימוש, ואז מנסים שוב.",
    "can_not_use_instant_voice_cloning": "שיבוט קול זמין רק במסלול בתשלום של ElevenLabs. משדרגים את המסלול אצלם, ואז מנסים שוב.",
    "too_many_concurrent_requests": "ElevenLabs עמוס כרגע בחשבון שלך. ננסה שוב בעוד כמה דקות.",
    "voice_not_found": "הקול המשובט כבר לא קיים בחשבון ה-ElevenLabs שלך. אפשר לשבט אותו מחדש מההקלטות.",
}


def plain_he(error: Exception) -> str:
    """One plain Hebrew sentence for staff — never a code or a body."""
    if not isinstance(error, ElevenLabsError):
        return "לא הצלחנו להגיע ל-ElevenLabs כרגע. ננסה שוב בקרוב."
    if error.code in _PLAIN_HE:
        return _PLAIN_HE[error.code]
    if error.key_rejected:
        return _PLAIN_HE["invalid_api_key"]
    if error.status == 404:
        return _PLAIN_HE["voice_not_found"]
    if error.status in (400, 422):
        return "ElevenLabs לא הצליח לעבד את ההקלטה. כדאי להעלות הקלטה נקייה של דיבור בלבד, בלי מוזיקה, באורך של דקה לפחות."
    if error.status == 429:
        return _PLAIN_HE["too_many_concurrent_requests"]
    if error.status >= 500:
        return "ל-ElevenLabs יש תקלה זמנית אצלם. ננסה שוב בקרוב."
    return "ElevenLabs סירב לבקשה. אפשר לבדוק את החיבור בכרטיס ElevenLabs."


def _headers(api_key: str) -> dict:
    return {"xi-api-key": api_key}


def list_voices(api_key: str) -> list:
    response = httpx.get(f"{API_BASE}/v1/voices", headers=_headers(api_key), timeout=TIMEOUT)
    if response.status_code != 200:
        raise _error(response, "list_voices")
    return response.json().get("voices") or []


def create_voice_clone(api_key: str, name: str, samples: list, description: str = "") -> str:
    """Instant Voice Clone from audio samples. samples: list of
    (filename, bytes, mime_type) tuples — 1-3 clean minutes of speech total
    is the sweet spot. Returns the new voice_id."""
    files = [("files", (fname, content, mime)) for fname, content, mime in samples]
    response = httpx.post(
        f"{API_BASE}/v1/voices/add",
        headers=_headers(api_key),
        data={"name": name, "description": description or "uallak client voice"},
        files=files,
        timeout=300,  # uploads several audio files
    )
    if response.status_code != 200:
        raise _error(response, "voice_clone")
    voice_id = response.json().get("voice_id")
    if not voice_id:
        raise ElevenLabsError(response.status_code, "no_voice_id", "voice_clone")
    return voice_id


def delete_voice(api_key: str, voice_id: str) -> bool:
    """Deletes the clone from the client's ElevenLabs account. True also when
    it is already gone (404) — the outcome the client asked for."""
    response = httpx.delete(f"{API_BASE}/v1/voices/{voice_id}", headers=_headers(api_key), timeout=TIMEOUT)
    if response.status_code in (200, 204, 404):
        return True
    raise _error(response, "delete_voice")


def text_to_speech(api_key: str, voice_id: str, text: str,
                   model_id: str = "eleven_multilingual_v2") -> bytes:
    """Speech audio (MP3 bytes) in the cloned voice — Hebrew works on the
    multilingual model. Feeds the avatar video providers' audio_url path after
    a Drive upload, public only for that render (core/public_share)."""
    response = httpx.post(
        f"{API_BASE}/v1/text-to-speech/{voice_id}",
        headers={**_headers(api_key), "Content-Type": "application/json"},
        json={"text": text, "model_id": model_id},
        timeout=TIMEOUT,
    )
    if response.status_code != 200:
        raise _error(response, "tts")
    return response.content


# ─── Voice conversation + read aloud, on uallak's OWN key (core/voice_session, core/voice_meter) ─────────────
# Written against the vendor's API reference as read on 2026-12-06 (docs/VOICE.md lists each page). NEVER RUN LIVE.

def conversation_signed_url(api_key: str, agent_id: str) -> str:
    """The short-lived address ONE conversation is opened with. Asked for by our server only."""
    response = httpx.get(f"{API_BASE}/v1/convai/conversation/get-signed-url", params={"agent_id": agent_id},
                         headers=_headers(api_key), timeout=30)
    if response.status_code != 200:
        raise _error(response, "signed_url")
    url = (response.json() or {}).get("signed_url")
    if not url:
        raise ElevenLabsError(response.status_code, "no_signed_url", "signed_url")
    return url


def save_agent(api_key: str, body: dict, agent_id: str = "") -> str:
    """Creates a voice agent, or updates the one we created. Returns its id. A refusal carries the vendor's own
    words in `.said` (for the owner's script only) - with every header value of ours taken out first."""
    if agent_id:
        response = httpx.patch(f"{API_BASE}/v1/convai/agents/{agent_id}", headers=_headers(api_key), json=body, timeout=60)
    else:
        response = httpx.post(f"{API_BASE}/v1/convai/agents/create", headers=_headers(api_key), json=body, timeout=60)
    if response.status_code != 200:
        error = _error(response, "save_agent")
        said = (response.text or "")[:800]
        try:
            for value in body["conversation_config"]["agent"]["prompt"]["custom_llm"]["request_headers"].values():
                said = said.replace(str(value), "(hidden)")
        except Exception:
            pass
        error.said = said
        raise error
    return agent_id or str((response.json() or {}).get("agent_id") or "")


def get_agent(api_key: str, agent_id: str) -> dict:
    """The voice agent AS THE VENDOR STORES IT (their reference: GET /v1/convai/agents/{id}; first read 2026-12-07,
    never run live before). What we sent is not proof of what is stored - this is."""
    response = httpx.get(f"{API_BASE}/v1/convai/agents/{agent_id}", headers=_headers(api_key), timeout=30)
    if response.status_code != 200:
        raise _error(response, "get_agent")
    return response.json()


def conversation_details(api_key: str, conversation_id: str) -> dict:
    """The vendor's own record of one conversation (its status, duration and what it charged)."""
    response = httpx.get(f"{API_BASE}/v1/convai/conversations/{conversation_id}", headers=_headers(api_key), timeout=30)
    if response.status_code != 200:
        raise _error(response, "conversation_details")
    return response.json() or {}


def compose_music(api_key: str, prompt: str, length_ms: int, instrumental: bool = True, model_id: str = "") -> tuple:
    """(MP3 bytes, what the vendor's answer says it charged or None). Their documented POST /v1/music (read
    2026-12-07): `prompt`, `music_length_ms` 3000-600000, `force_instrumental`; `model_id` only when we name one
    (their default otherwise). Their reference names no charge header for this answer: `character-cost` is read when
    it is there and a number, else the price of the piece is NOT measured. NEVER RUN LIVE."""
    body = {"prompt": prompt, "music_length_ms": int(length_ms), "force_instrumental": bool(instrumental)}
    if model_id:
        body["model_id"] = model_id
    response = httpx.post(f"{API_BASE}/v1/music", headers={**_headers(api_key), "Content-Type": "application/json"},
                          json=body, timeout=600)
    if response.status_code != 200:
        raise _error(response, "music")
    charged = None
    try:
        raw = response.headers.get("character-cost")
        charged = float(raw) if raw not in (None, "") else None
    except Exception:
        charged = None
    return response.content, charged


def _charged(response):
    try:
        raw = response.headers.get("character-cost")
        return float(raw) if raw not in (None, "") else None
    except Exception:
        return None


SOUND_MIN_SECONDS, SOUND_MAX_SECONDS = 0.5, 30.0


def sound_effect(api_key: str, text: str, seconds=None, loop: bool = False, model_id: str = "") -> tuple:
    """(MP3 bytes, charge or None). Their documented POST /v1/sound-generation (read 2026-12-07): `text`,
    `duration_seconds` 0.5-30 (unset = guessed from the text), `loop`, `prompt_influence`, `model_id`
    (eleven_text_to_sound_v2 default / _v3); mp3_44100_128 by default. The reference names no charge header: read
    when present, else NOT measured. NEVER RUN LIVE."""
    body = {"text": text, "loop": bool(loop)}
    if seconds is not None:
        body["duration_seconds"] = max(SOUND_MIN_SECONDS, min(SOUND_MAX_SECONDS, float(seconds)))
    if model_id:
        body["model_id"] = model_id
    response = httpx.post(f"{API_BASE}/v1/sound-generation", headers={**_headers(api_key), "Content-Type": "application/json"},
                          json=body, timeout=TIMEOUT)
    if response.status_code != 200:
        raise _error(response, "sound_effect")
    return response.content, _charged(response)


def design_voice(api_key: str, description: str, text: str = "") -> dict:
    """A NEW voice from a description in words. Their documented POST /v1/text-to-voice/design (read 2026-12-07):
    `voice_description` (required), `text` 100-1000 characters or `auto_generate_text`; the answer is
    {"previews": [{"generated_voice_id", "audio_base_64", "media_type", "duration_secs", "language"}], "text"}.
    Nothing is saved by this call (see save_designed_voice). NEVER RUN LIVE."""
    body = {"voice_description": description}
    if text and 100 <= len(text) <= 1000:
        body["text"] = text
    else:
        body["auto_generate_text"] = True
    response = httpx.post(f"{API_BASE}/v1/text-to-voice/design", headers={**_headers(api_key), "Content-Type": "application/json"},
                          json=body, timeout=TIMEOUT)
    if response.status_code != 200:
        raise _error(response, "design_voice")
    return response.json() or {}


def save_designed_voice(api_key: str, name: str, description: str, generated_voice_id: str, labels: dict = None) -> str:
    """The chosen preview becomes a saved voice: their documented POST /v1/text-to-voice (read 2026-12-07) with
    `voice_name`, `voice_description`, `generated_voice_id`, optional `labels`; the answer carries `voice_id`."""
    body = {"voice_name": name, "voice_description": description, "generated_voice_id": generated_voice_id}
    if labels:
        body["labels"] = labels
    response = httpx.post(f"{API_BASE}/v1/text-to-voice", headers={**_headers(api_key), "Content-Type": "application/json"},
                          json=body, timeout=TIMEOUT)
    if response.status_code != 200:
        raise _error(response, "save_designed_voice")
    voice_id = str((response.json() or {}).get("voice_id") or "")
    if not voice_id:
        raise ElevenLabsError(response.status_code, "no_voice_id", "save_designed_voice")
    return voice_id


def speech_stream(api_key: str, voice_id: str, text: str, model_id: str, info: dict = None):
    """The same speech, AS IT IS MADE: yields the audio in the pieces the vendor sends (their documented
    POST /v1/text-to-speech/{voice_id}/stream, read 2026-12-07: same `text` and `model_id`, mp3 by default), so the
    first sound can start before the whole file exists. Same characters, same price as `speech`.
    `info["charged"]` = the answer's `character-cost` header when it is there and a number (their reference names no
    header for this answer, so it may well be absent: then the price of that read is not measured).
    A refusal is raised BEFORE the first piece, as ElevenLabsError."""
    info = info if info is not None else {}
    with httpx.stream("POST", f"{API_BASE}/v1/text-to-speech/{voice_id}/stream",
                      headers={**_headers(api_key), "Content-Type": "application/json"},
                      json={"text": text, "model_id": model_id}, timeout=TIMEOUT) as response:
        if response.status_code != 200:
            response.read()
            raise _error(response, "speech_stream")
        try:
            raw = response.headers.get("character-cost")
            info["charged"] = float(raw) if raw not in (None, "") else None
        except Exception:
            info["charged"] = None
        for piece in response.iter_bytes():
            if piece:
                yield piece


def speech(api_key: str, voice_id: str, text: str, model_id: str) -> tuple:
    """(MP3 bytes, what the vendor's answer says it charged or None). The charge is read from the answer's
    `character-cost` header WHEN it is there and is a number - it is never worked out by us."""
    response = httpx.post(f"{API_BASE}/v1/text-to-speech/{voice_id}",
                          headers={**_headers(api_key), "Content-Type": "application/json"},
                          json={"text": text, "model_id": model_id}, timeout=TIMEOUT)
    if response.status_code != 200:
        raise _error(response, "speech")
    charged = None
    try:
        raw = response.headers.get("character-cost")
        charged = float(raw) if raw not in (None, "") else None
    except Exception:
        charged = None
    return response.content, charged
