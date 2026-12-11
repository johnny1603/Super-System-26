"""THE table of voices, and the ONE template every vendor-side voice agent is built from (docs/VOICE.md).

One vendor agent per uallak agent, each with its own existing voice - but never a prompt edited by hand per agent:
`config()` builds them all from the same template, so they differ only in the name, the voice and the first line.
The vendor's agent has NO model of its own and NO tools: its model is our server (`core/voice_session`).

THE GATE IS PER CLIENT, NOT PER AGENT (the owner, 2026-12-06). All eight agents have a voice. `audience`:
"owner" = Itzik, the owner's operator: admin session only, no client at all. "client" = the seven agents a client
talks to: a conversation or a read-aloud opens ONLY for a client whose id is in the admin setting
`voice_open_client_ids` (default: 27, the owner's own test account). Every other client stays closed until the
privacy policy covers voice - `open_for` is the one place that decides, and both doors (`voice_session.start`,
`voice_meter.speak`) ask it.

The voice ids are not secrets (they name a voice in OUR vendor workspace). The key is `ELEVENLABS_AGENTS_KEY`:
uallak's own key, never a client's (a client's own key is for the client's cloned voice: core/vendor_tools).
"""
import os
from datetime import datetime, timezone

KEY_ENV = "ELEVENLABS_AGENTS_KEY"
STORE = "voice_agents"
LLM_PATH = "/api/voice/llm/v1"
RETENTION_DAYS = 30
# THE VENDOR'S OWN FILLER IS OFF (the owner, 2026-12-07). The moment "I am looking into it" has ONE owner: our
# server (voice_session: the agent's own words, in his character, stored on the record). The vendor's soft timeout
# spoke a fixed line of its own at 2 s, before ours could ever be heard, and outside our record. -1 = disabled, by
# the vendor's documentation (read 2026-12-07; not yet confirmed on a live call). Do not turn it back on to fill a
# silence, and do not race it with our timer: one layer speaks.
SOFT_TIMEOUT_SECONDS = -1

AGENTS = {
    "itzik":  {"voice_id": "gO1BelrHumqvhEQhR5eo", "audience": "owner", "name": "uallak - Itzik",
               "first_message": "היי, אני איציק. אני כאן."},
    "johnny": {"voice_id": "rnJHph3Xoi3TM0HQ6D3C", "audience": "client", "name": "uallak - Johnny",
               "first_message": "היי, אני ג׳וני. אני כאן."},
    "nissim": {"voice_id": "3127MrgX9FYDd2e8R2aa", "audience": "client", "name": "uallak - Nissim",
               "first_message": "היי, אני ניסים. אני כאן."},
    "elinor": {"voice_id": "Dedwlgg5dKEIOUaCKC3l", "audience": "client", "name": "uallak - Elinor",
               "first_message": "היי, אני אלינור. אני כאן."},
    "uri":    {"voice_id": "TjmbECNKhs6TWi6qkDNQ", "audience": "client", "name": "uallak - Uri",
               "first_message": "היי, אני אורי. אני כאן."},
    "yoav":   {"voice_id": "FKpFOSrbMaCTBKeQXMGM", "audience": "client", "name": "uallak - Yoav",
               "first_message": "היי, אני יואב. אני כאן."},
    "maya":   {"voice_id": "D8QJ2omN9dwWjqKcr2tO", "audience": "client", "name": "uallak - Maya",
               "first_message": "היי, אני מאיה. אני כאן."},
    "lior":   {"voice_id": "viKUfvi5zuqFykR2CBa8", "audience": "client", "name": "uallak - Lior",
               "first_message": "היי, אני ליאור. אני כאן."},
}
OPEN_CLIENTS_SETTING = "voice_open_client_ids"
OPEN_CLIENTS_DEFAULT = "27"          # the owner's own test account; nobody else until the privacy policy covers voice
# The chat window a client agent answers in (agents/support_agent: "general" is the account manager, whoever the
# client chose): the brain a spoken turn runs is that window's own.
SPECIALIST_PERSONA = {"yoav": "google", "maya": "meta", "uri": "website", "lior": "media"}


def open_clients() -> set:
    """The client ids voice is open for. Unreadable = the default: a failed read never opens another client."""
    raw = OPEN_CLIENTS_DEFAULT
    try:
        from core import admin_service
        raw = admin_service.get_setting(OPEN_CLIENTS_SETTING, OPEN_CLIENTS_DEFAULT)
    except Exception:
        pass
    out = set()
    for part in str(raw if raw is not None else "").replace(";", ",").split(","):
        if part.strip().isdigit():
            out.add(int(part.strip()))
    return out


def open_for_client(client_id) -> bool:
    try:
        return int(client_id) in open_clients()
    except (TypeError, ValueError):
        return False


def open_for(agent: str, client_id=None) -> bool:
    """THE gate. Itzik: no client (the caller proved the admin session). A client agent: only an open client."""
    spec = AGENTS.get(agent) or {}
    if spec.get("audience") == "owner":
        return client_id is None
    if spec.get("audience") == "client":
        return client_id is not None and open_for_client(client_id)
    return False


def persona_of(agent: str) -> str:
    return SPECIALIST_PERSONA.get(agent, "general")


def agent_for(client_id: int, persona: str) -> str:
    """Which agent speaks in this client's chat window: decided HERE from the client's own record, never by the
    page. "" for a window that has no agent."""
    persona = str(persona or "general").strip()
    for agent, window in SPECIALIST_PERSONA.items():
        if window == persona:
            return agent
    if persona != "general":
        return ""
    from agents.client_agent import get_client
    from core import manager_identity
    key = manager_identity.key_for(get_client(int(client_id)) or {})
    return key if key in AGENTS else manager_identity.DEFAULT_KEY

# What the vendor's side may say BY ITSELF: the first line (in `AGENTS`) and nothing else. It has no bridge line of
# its own while our server works (SOFT_TIMEOUT_SECONDS), and never a generated one.

# Never used to answer: our server is the model. It is here because the field exists, and so that a mistake in the
# vendor's settings (their own model switched on by hand) still meets an instruction to say nothing of its own.
PROMPT = ("You are a voice interface only. You have no knowledge of your own and you never answer from yourself. "
          "Every reply comes from the uallak server that is configured as your model; speak it exactly as it is, "
          "word for word. Never approve, confirm or promise anything. "
          # the vendor's own system variable: with it every call to our server names their conversation, which is what
          # our endpoint's log is keyed to (voice_session._conversation_of). UNVERIFIED live that it is filled in.
          "Conversation reference: {{system__conversation_id}}")
# THE VENDOR'S TIME LIMIT FOR OUR FIRST WORDS (2026-12-12, from its own records of client 27): its agent holds
# `cascade_timeout_seconds` = 4 (their default; we never sent it). Every turn we answered inside 3.4 s was spoken; the
# turn answered after 4 s ended the call with "custom_llm generation failed". Our own target stays 2 s
# (voice_session.FIRST_WORDS_SECONDS); this is the net for a slow moment (a cold instance), set to the top of the
# range their reference gives (2-15). UNVERIFIED that the field is what governs a custom model.
FIRST_WORDS_LIMIT_SECONDS = 15
# OUR SERVER IS ASKED ONCE PER TURN (2026-12-12). The vendor's agent was found holding `speculative_turn` = true (never
# sent by us): it calls the model BEFORE it is sure the client finished, and closes that call when he goes on. Each
# such call started a whole agent turn here and stored half a sentence as the client's message. Off: one call, when
# the turn is the client's whole sentence. End-of-speech itself is the vendor's turn model (measured 0.4 s on
# 2026-12-08 WITH this on; without it, NOT YET MEASURED - the first call after the setup run shows it) - it is NOT
# `turn_timeout`, which only decides when a silent client is prompted.
SPECULATIVE_TURN = False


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


def greets_by_page(agent: str) -> bool:
    """Was this vendor agent last set up WITHOUT a greeting of its own (the page hands it one per call)? Only then
    may a dropped line be reconnected inside the same call: an agent that greets by itself would greet again."""
    try:
        return bool((_read().get(agent) or {}).get("greets_by_page"))
    except Exception:
        return False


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
                # EMPTY on purpose (2026-12-07): the greeting is handed in by the page on the FIRST connection of a
                # call only, so a reconnection inside the same call never greets again. UNVERIFIED live: the override
                # field below is from the vendor's reference and their SDK's own source.
                "first_message": "",
                "language": "he",
                "prompt": {
                    "prompt": PROMPT,
                    "llm": "custom-llm",
                    "custom_llm": {"url": public_url() + LLM_PATH, "model_id": f"uallak-{agent}", "api_type": "chat_completions",
                                   "request_headers": {voice_session.HEADER: voice_session.llm_secret()}},
                    "cascade_timeout_seconds": FIRST_WORDS_LIMIT_SECONDS,
                    "tool_ids": [],
                    # the vendor's own system tool, offered to OUR model in each request: a silent turn is skipped
                    # (voice_session.offers_skip / _skip). Shape from their skip-turn page (2026-12-08), UNVERIFIED live.
                    "built_in_tools": {voice_session.SKIP_TURN: {
                        "type": "system", "name": voice_session.SKIP_TURN, "description": "",
                        "params": {"system_tool_type": voice_session.SKIP_TURN}}},
                },
            },
            "tts": tts,
            # sent explicitly, so an agent that was created with the 2 s filler is switched off by the next setup run.
            # turn_timeout: how long the client may be silent before the vendor makes up a "..." turn (1-30 s by
            # their docs). Set on purpose: a client thinking is not prompted, and a made-up turn is skipped anyway.
            "turn": {"soft_timeout_config": {"timeout_seconds": SOFT_TIMEOUT_SECONDS, "use_llm_generated_message": False},
                     "turn_timeout": voice_session.TURN_TIMEOUT_SECONDS,
                     "speculative_turn": SPECULATIVE_TURN},
            "conversation": {"max_duration_seconds": voice_session.MAX_SESSION_SECONDS},
        },
        "platform_settings": {
            "auth": {"enable_auth": True},                          # a conversation starts only from an address WE signed
            # lets the page hand OUR token through to our server, and the call's one greeting
            "overrides": {"custom_llm_extra_body": True,
                          "conversation_config_override": {"agent": {"first_message": True}}},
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


def sync_all(dry_run: bool = False) -> dict:
    """Every agent in the table, one after the other: {agent: its own answer}. One that failed does not stop the rest."""
    return {agent: sync(agent, dry_run=dry_run) for agent in AGENTS}


def sync(agent: str = "itzik", dry_run: bool = False) -> dict:
    """Creates the vendor agent (or updates the one we created) from the template. A vendor agent existing opens
    nothing by itself: who may talk to it is `open_for`."""
    from core import elevenlabs_service, voice_session
    spec = AGENTS.get(agent)
    if not spec:
        return {"ok": False, "code": "ERR_VOICE_AGENT"}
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
    # WHAT WE SENT IS NOT WHAT IS STORED. The agent is read back: only when the vendor really holds NO greeting of
    # its own may a dropped line be reconnected inside a call (`greets_by_page`) - an agent that still holds one
    # would greet again on every reconnection. Not read, or not empty = no reconnection; never a second greeting.
    kept = stored_settings(key, agent_id)
    stored[agent] = {"agent_id": agent_id, "voice_id": spec["voice_id"], "synced_at": datetime.now(timezone.utc).isoformat(),
                     "llm_url": public_url() + LLM_PATH, "greets_by_page": kept.get("greeting") == "empty", "vendor_holds": kept}
    voice_session._write(STORE, stored)
    return {"ok": True, "agent": agent, "agent_id": agent_id, "did": "updated" if existing else "created",
            "vendor_holds": kept, "body": redacted(body)}


def stored_settings(key: str, agent_id: str) -> dict:
    """{"greeting": empty | present | not_read, "own_filler": off | on | not_read} - read from the vendor, never assumed."""
    from core import elevenlabs_service
    try:
        conf = (elevenlabs_service.get_agent(key, agent_id) or {}).get("conversation_config") or {}
    except Exception as e:
        print(f"[voice_agents] the stored agent was not read back ({type(e).__name__})")
        return {"greeting": "not_read", "own_filler": "not_read"}
    agent_part, turn = conf.get("agent"), conf.get("turn")
    out = {"greeting": "not_read", "own_filler": "not_read"}
    # what the turn-taking and the first-words limit REALLY are over there after this run (2026-12-12): read, not assumed
    if isinstance(turn, dict):
        if isinstance(turn.get("speculative_turn"), bool):
            out["asks_before_the_turn_ends"] = "on" if turn["speculative_turn"] else "off"
        if isinstance(turn.get("turn_timeout"), (int, float)):
            out["prompts_a_silent_client_after_s"] = turn["turn_timeout"]
    limit = ((agent_part or {}).get("prompt") or {}).get("cascade_timeout_seconds") if isinstance(agent_part, dict) else None
    if isinstance(limit, (int, float)):
        out["first_words_limit_s"] = limit
    if isinstance(agent_part, dict) and "first_message" in agent_part:
        out["greeting"] = "empty" if not str(agent_part.get("first_message") or "").strip() else "present"
    soft = (turn or {}).get("soft_timeout_config") if isinstance(turn, dict) else None
    if isinstance(soft, dict) and isinstance(soft.get("timeout_seconds"), (int, float)):
        out["own_filler"] = "off" if soft["timeout_seconds"] < 0 else "on"
    return out


def status() -> dict:
    stored = {}
    try:
        stored = _read()
    except Exception:
        pass
    return {"key_set": bool(api_key()), "llm_url": public_url() + LLM_PATH, "open_clients": sorted(open_clients()),
            "agents": {name: {"audience": spec["audience"], "set_up": bool((stored.get(name) or {}).get("agent_id")),
                              "synced_at": (stored.get(name) or {}).get("synced_at", "")} for name, spec in AGENTS.items()}}
