"""THE table of voices, and the ONE template every vendor-side voice agent is built from (docs/VOICE.md).

One vendor agent per uallak agent, each with its own existing voice - but never a prompt edited by hand per agent:
`config()` builds them all from the same template, so they differ only in the name, the voice and the first line.
The vendor's agent has NO model of its own and NO tools: its model is our server (`core/voice_session`).

`stage`: 1 = may be opened now (Itzik, admin only). 2 = client-facing: the voice is listed, nothing can open a
conversation or read aloud for it until the privacy policy covers voice (the owner, 2026-12-06).

The voice ids are not secrets (they name a voice in OUR vendor workspace). The key is `ELEVENLABS_AGENTS_KEY`:
uallak's own key, never a client's (a client's own key is for the client's cloned voice: core/vendor_tools).
"""
import os
from datetime import datetime, timezone

KEY_ENV = "ELEVENLABS_AGENTS_KEY"
STORE = "voice_agents"
LLM_PATH = "/api/voice/llm/v1"
RETENTION_DAYS = 30
SOFT_TIMEOUT_SECONDS = 2.0

AGENTS = {
    "itzik":  {"voice_id": "gO1BelrHumqvhEQhR5eo", "stage": 1, "name": "uallak - Itzik",
               "first_message": "היי, אני איציק. מה קורה?"},
    "johnny": {"voice_id": "rnJHph3Xoi3TM0HQ6D3C", "stage": 2},
    "nissim": {"voice_id": "3127MrgX9FYDd2e8R2aa", "stage": 2},
    "elinor": {"voice_id": "Dedwlgg5dKEIOUaCKC3l", "stage": 2},
    "uri":    {"voice_id": "TjmbECNKhs6TWi6qkDNQ", "stage": 2},
    "yoav":   {"voice_id": "FKpFOSrbMaCTBKeQXMGM", "stage": 2},
    "maya":   {"voice_id": "D8QJ2omN9dwWjqKcr2tO", "stage": 2},
    "lior":   {"voice_id": "viKUfvi5zuqFykR2CBa8", "stage": 2},
}

# What the vendor's side may say BY ITSELF: the first line (in `AGENTS`) and these fixed bridges while our server
# works. Fixed words, never generated (`use_llm_generated_message` stays off).
BRIDGE = "רגע, בודק."
BRIDGE_MORE = ["עוד רגע."]

# Never used to answer: our server is the model. It is here because the field exists, and so that a mistake in the
# vendor's settings (their own model switched on by hand) still meets an instruction to say nothing of its own.
PROMPT = ("You are a voice interface only. You have no knowledge of your own and you never answer from yourself. "
          "Every reply comes from the uallak server that is configured as your model; speak it exactly as it is, "
          "word for word. Never approve, confirm or promise anything.")


def api_key() -> str:
    return os.environ.get(KEY_ENV, "").strip()


def public_url() -> str:
    return os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com").rstrip("/")


def _read() -> dict:
    from core import voice_session
    value = voice_session._read(STORE)
    return value if isinstance(value, dict) else {}


def vendor_agent_id(agent: str) -> str:
    try:
        return str((_read().get(agent) or {}).get("agent_id") or "")
    except Exception as e:
        print(f"[voice_agents] the stored agent id was not read ({type(e).__name__})")
        return ""


def tts_model() -> str:
    """The speech model of the CONVERSATION agents: the admin setting, or nothing (= the vendor's own default).
    Which model reads Hebrew well is exactly what the first live run measures - not asserted here."""
    try:
        from core import admin_service
        return str(admin_service.get_setting("voice_agent_tts_model", "") or "").strip()
    except Exception:
        return ""


def config(agent: str) -> dict:
    """The create / update body of ONE vendor agent. Field names as in the vendor's API reference (read
    2026-12-06); never sent before, so the first `sync` is also the check of this shape."""
    from core import voice_session
    spec = AGENTS[agent]
    tts = {"voice_id": spec["voice_id"]}
    if tts_model():
        tts["model_id"] = tts_model()
    return {
        "name": spec["name"],
        "conversation_config": {
            "agent": {
                "first_message": spec["first_message"],
                "language": "he",
                "prompt": {
                    "prompt": PROMPT,
                    "llm": "custom-llm",
                    "custom_llm": {"url": public_url() + LLM_PATH, "model_id": f"uallak-{agent}", "api_type": "chat_completions",
                                   "request_headers": {voice_session.HEADER: voice_session.llm_secret()}},
                    "tool_ids": [],
                },
            },
            "tts": tts,
            "turn": {"soft_timeout_config": {"timeout_seconds": SOFT_TIMEOUT_SECONDS, "message": BRIDGE,
                                             "additional_soft_timeout_messages": BRIDGE_MORE,
                                             "use_llm_generated_message": False, "max_soft_timeouts_per_generation": 2}},
            "conversation": {"max_duration_seconds": voice_session.MAX_SESSION_SECONDS},
        },
        "platform_settings": {
            "auth": {"enable_auth": True},                          # a conversation starts only from an address WE signed
            "overrides": {"custom_llm_extra_body": True},           # lets the page hand OUR token through to our server
            "privacy": {"record_voice": False, "retention_days": RETENTION_DAYS},
        },
    }


def redacted(body: dict) -> dict:
    """The same body with the header secret hidden - what a script may print."""
    import copy
    out = copy.deepcopy(body)
    try:
        headers = out["conversation_config"]["agent"]["prompt"]["custom_llm"]["request_headers"]
        for name in headers:
            headers[name] = "(set)"
    except Exception:
        pass
    return out


def sync(agent: str = "itzik", dry_run: bool = False) -> dict:
    """Creates the vendor agent (or updates the one we created) from the template. Stage 1 agents only."""
    from core import elevenlabs_service, voice_session
    spec = AGENTS.get(agent)
    if not spec or spec.get("stage") != 1:
        return {"ok": False, "code": "ERR_VOICE_NOT_OPEN"}
    key = api_key()
    if not key:
        return {"ok": False, "code": "ERR_VOICE_NOT_CONFIGURED", "missing": KEY_ENV}
    body = config(agent)
    stored = _read()
    existing = str((stored.get(agent) or {}).get("agent_id") or "")
    if dry_run:
        return {"ok": True, "dry_run": True, "would": "update" if existing else "create", "body": redacted(body)}
    try:
        agent_id = elevenlabs_service.save_agent(key, body, existing)
    except elevenlabs_service.ElevenLabsError as e:
        # their refusal, as they gave it: the shape above was never sent before
        return {"ok": False, "code": "ERR_VOICE_VENDOR", "status": e.status, "vendor_code": e.code, "vendor_said": e.said}
    stored[agent] = {"agent_id": agent_id, "voice_id": spec["voice_id"], "synced_at": datetime.now(timezone.utc).isoformat(),
                     "llm_url": public_url() + LLM_PATH}
    voice_session._write(STORE, stored)
    return {"ok": True, "agent": agent, "agent_id": agent_id, "did": "updated" if existing else "created", "body": redacted(body)}


def status() -> dict:
    stored = {}
    try:
        stored = _read()
    except Exception:
        pass
    return {"key_set": bool(api_key()), "llm_url": public_url() + LLM_PATH,
            "agents": {name: {"stage": spec["stage"], "set_up": bool((stored.get(name) or {}).get("agent_id")),
                              "synced_at": (stored.get(name) or {}).get("synced_at", "")} for name, spec in AGENTS.items()}}
