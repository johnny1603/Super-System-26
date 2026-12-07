"""ליאור is the production house of the whole team (2026-12-07, docs/WORK-REQUESTS.md §Production).

מאיה, יואב and אורי ask him for media through `core/work_requests` (and he produces for his own branding work the
way he always did): images, video, music, voices, presenter clips - generated from scratch, or made from the
client's OWN existing material, whichever fits what was asked.

    work_requests.ask("uri", "lior", "image", client_id, {"brief": "...", "platform": "website", "source": "auto"})

WHERE IT RUNS (never said to a client - `core/vendor_names` scrubs it, and nothing here writes to a client):
- images and video: the media engine, on the client's own connection, through `agents/media_agent` - the SAME
  functions the Media chat uses, so the same metering, the same Drive folder, the same human review.
- music and narration voices: the audio vendor, on UALLAK'S OWN account - the key `ELEVENLABS_MEDIA_KEY`
  ("Uallak Media for clients", set once by `bash scripts/set_elevenlabs_media_key.sh`). No key = the request fails
  by name (`media_key_not_set`); nothing is sent.
- a presenter clip: `agents/avatar_agent.generate_avatar_video` with every gate it already has (tier, minutes,
  consent).

`source`: "generate" = from scratch; "client_material" = a real file of the client's is chosen and used, NEVER
generated in its place (nothing fitting = `needs_real_asset`); "auto" (default) = the client's material first, a
generated one only when nothing real fits.

EDITING the client's own file (2026-12-07, core/media_edit, docs/MEDIA-EDIT.md): `edit_video` / `edit_image` take a
`file_id` of the client's and either a `plan` or a `request` in words, and return a NEW edited file (trim, cut, dead
air removed, platform format, speed, fades, sound levelled, music bed, narration, joined clips; a photo: format,
enhance, brightness / contrast). What the bench cannot do (it does not watch or listen: captions, best moments,
retouching, grading) comes back in `not_done` - said, never approximated.

Everything lands in the client's Drive for review. Nothing is published from here. NEVER RUN LIVE.
"""
import os
from datetime import datetime, timezone

SERVICE_NAME = "production_house"
MEDIA_KEY_ENV = "ELEVENLABS_MEDIA_KEY"
MUSIC_MODEL_SETTING = "media_music_model"          # admin setting; unset = the vendor's default
VOICE_SETTING = "media_narration_voice_id"         # admin setting: the voice used when a request names none
VOICE_MODEL_SETTING = "media_narration_model"
MUSIC_MIN_SECONDS, MUSIC_MAX_SECONDS = 3, 600      # the vendor's documented range (read 2026-12-07)
MUSIC_DEFAULT_SECONDS = 30
VOICE_MAX_CHARS = 2500
ESTIMATE_MIN_SAMPLES = 3
SOURCES = ("auto", "generate", "client_material")


def media_key() -> str:
    return os.environ.get(MEDIA_KEY_ENV, "").strip()


def _setting(key: str, default=""):
    try:
        from core import admin_service
        return admin_service.get_setting(key, default)
    except Exception:
        return default


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S")


def _fail(code: str, detail: str = "") -> dict:
    return {"success": False, "status": code, "errors": [detail or code]}


# ─── What a piece costs: MEASURED from this client's own past work, or not known ─────────────────

def _past_credits(client_id: int, action_type: str) -> list:
    """Credits of this client's last generations of one kind. A seam for the tests."""
    from agents import media_agent
    rows = (media_agent._db().table("client_activity").select("details")
            .eq("client_id", int(client_id)).eq("agent_name", media_agent.AGENT_NAME).eq("action_type", action_type)
            .order("created_at", desc=True).limit(30).execute().data or [])
    return [float((r.get("details") or {}).get("credits")) for r in rows
            if isinstance((r.get("details") or {}).get("credits"), (int, float))]


def measured_credits(client_id, kind: str):
    """The median of what this client's own pieces of that kind cost, or None (fewer than three measured)."""
    if not client_id:
        return None
    try:
        values = sorted(_past_credits(client_id, "media_video_created" if kind == "video" else "media_image_created"))
    except Exception:
        return None
    if len(values) < ESTIMATE_MIN_SAMPLES:
        return None
    # the package is counted in uallak credits (core/spend): the vendor's units become money, then credits.
    # A rate that is not set = the cost is not known in advance - never the vendor's number in our unit's place.
    from core import spend
    estimate = spend.vendor_units_to_credits("media", values[len(values) // 2])
    return None if estimate is None else round(estimate, 1)


def _estimate_image(client_id, params):
    if str(params.get("source") or "auto") == "client_material":
        return 0                                    # a real file is chosen: nothing is generated
    return measured_credits(client_id, "image")


# ─── Images and video ────────────────────────────────────────────────────────

def _real_or_generated(client_id: int, params: dict, kind: str) -> dict:
    """source auto / client_material: the post contract's own path (real files first, agents/media_agent)."""
    from agents import media_agent
    from core import post_brief
    source = str(params.get("source") or "auto")
    asset_type = "real_photo" if source == "client_material" else ("generated_video" if kind == "video" else "generated_image")
    brief = post_brief.AssetBrief(
        asset_id=f"wr-{_stamp()}".lower(), post_format="reel" if kind == "video" else "single_image",
        objective="awareness", client_id=int(client_id), role="point", copy_headline="", copy_body="",
        asset_type=asset_type, visual_direction=str(params.get("brief") or "")[:post_brief.DIRECTION_MAX],
        must_include=[str(x)[:120] for x in (params.get("must_include") or [])][:6],
        must_avoid=[str(x)[:120] for x in (params.get("must_avoid") or [])][:6])
    return media_agent.generate_from_brief(int(client_id), brief, platform=str(params.get("platform") or "instagram"))


def image(client_id, params: dict) -> dict:
    brief = str(params.get("brief") or "").strip()
    if not brief:
        return _fail("no_brief", "say what should be seen")
    source = str(params.get("source") or "auto")
    if source not in SOURCES:
        return _fail("unknown_source", f"source is one of {', '.join(SOURCES)}")
    from agents import media_agent
    if source == "generate":
        out = media_agent.generate_image(int(client_id), brief, str(params.get("platform") or "instagram"))
    else:
        out = _real_or_generated(client_id, params, "image")
    return {**out, "kind": "image", "source_asked": source}


def video(client_id, params: dict) -> dict:
    brief = str(params.get("brief") or "").strip()
    if not brief:
        return _fail("no_brief", "say what should be seen")
    source = str(params.get("source") or "generate")
    if source not in SOURCES:
        return _fail("unknown_source", f"source is one of {', '.join(SOURCES)}")
    from agents import media_agent
    if source == "generate":
        out = media_agent.generate_video(int(client_id), brief, str(params.get("platform") or "instagram"))
    else:
        out = _real_or_generated(client_id, params, "video")
    return {**out, "kind": "video", "source_asked": source}


# ─── Music and narration, on uallak's own account ────────────────────────────

def _save_audio(client_id: int, folder: str, name: str, content: bytes) -> dict:
    from agents import media_agent
    from core import drive_service, drive_storage

    @drive_storage.scoped
    def save(client_id: int):
        target = media_agent._subfolder(client_id, "audio", folder)
        return drive_service.upload_bytes(target, name, content, "audio/mpeg")
    return save(int(client_id))


def _meter(category: str, client_id, credits, details: dict):
    """The cost row of a piece made on our account: the vendor's own charge figure when its answer carried one;
    otherwise the row says the price was not measured (never a figure of ours)."""
    try:
        from core import voice_meter
        rate = voice_meter.usd_per_credit()
        usd = round(float(credits) * rate, 6) if credits is not None and rate else None
        voice_meter._record_cost(category, client_id, usd, {**details, "vendor_credits": credits})
    except Exception as e:
        print(f"[{SERVICE_NAME}] the cost row was not written ({type(e).__name__})")


def _picked(client_id, params: dict, shelf: str, kind: str) -> dict:
    """The client's media library BEFORE the vendor (core/audio_library): an item picked by id, or one that already
    fits - unless the request asks for something new. {} = make it."""
    from core import audio_library
    wanted = str(params.get("library_id") or "").strip()
    if wanted:
        item = audio_library.get(int(client_id), wanted)
        if item.get("shelf") == shelf:
            audio_library.used(int(client_id), wanted)
            return audio_library.reused(item, kind)
        return _fail("not_in_library", f"no {shelf} item {wanted} in this client's library")
    if params.get("new") is True:
        return {}
    voice_id = str(params.get("voice_id") or "").strip()
    if shelf == "voice" and not voice_id and params.get("character"):
        voice_id = str(audio_library.find_character(int(client_id), str(params["character"])).get("voice_id") or "")
    item = (audio_library.find(int(client_id), "voice", text=" ".join(str(params.get("text") or "").split()),
                               voice_id=voice_id or str(_setting(VOICE_SETTING, "") or "").strip())
            if shelf == "voice" else
            audio_library.find(int(client_id), shelf, str(params.get("brief") or ""), seconds=params.get("seconds")))
    if not item:
        return {}
    audio_library.used(int(client_id), item["id"])
    return audio_library.reused(item, kind)


def music(client_id, params: dict) -> dict:
    """A piece of music from a description. Instrumental unless the request says otherwise. The client's library is
    checked first: a track that fits is used again, at no cost, and the answer says so (`reused`)."""
    from core import elevenlabs_service
    prompt = " ".join(str(params.get("brief") or "").split())[:2000]
    if not prompt and not params.get("library_id"):
        return _fail("no_brief", "describe the music: mood, pace, instruments, what it is for")
    picked = _picked(client_id, params, "music", "music")
    if picked:
        return picked
    key = media_key()
    if not key:
        return _fail("media_key_not_set", f"{MEDIA_KEY_ENV} is not set: bash scripts/set_elevenlabs_media_key.sh")
    try:
        seconds = int(params.get("seconds") or MUSIC_DEFAULT_SECONDS)
    except (TypeError, ValueError):
        seconds = MUSIC_DEFAULT_SECONDS
    seconds = max(MUSIC_MIN_SECONDS, min(MUSIC_MAX_SECONDS, seconds))
    instrumental = params.get("instrumental") is not False
    try:
        audio, charged = elevenlabs_service.compose_music(key, prompt, seconds * 1000, instrumental,
                                                          str(_setting(MUSIC_MODEL_SETTING, "") or ""))
    except elevenlabs_service.ElevenLabsError as e:
        return _fail("vendor_refused", f"{e.status} {e.code}".strip())
    _meter("media_music", client_id, charged, {"seconds": seconds, "instrumental": instrumental, "agent": "lior"})
    saved = _save_audio(client_id, "music", f"music-{_stamp()}.mp3", audio)
    from core import audio_library
    item = audio_library.add(int(client_id), "music", saved.get("id"), prompt, seconds=seconds,
                             name=str(params.get("name") or ""), made_for=str(params.get("made_for") or ""),
                             link=saved.get("webViewLink", ""))
    return {"success": True, "kind": "music", "file_id": saved.get("id"), "link": saved.get("webViewLink", ""),
            "seconds": seconds, "instrumental": instrumental, "price_measured": charged is not None,
            "reused": False, "library_id": item.get("id"), "library_name": item.get("name")}


SOUND_MODEL_SETTING = "media_sound_model"          # admin setting; unset = the vendor's default
DESIGN_SAMPLE_MIN, DESIGN_SAMPLE_MAX = 100, 1000    # the vendor's documented preview text range (read 2026-12-07)


def sound(client_id, params: dict) -> dict:
    """A sound effect or a bed from a description (up to 30 s, `loop` for a bed that repeats smoothly). The shelf
    first, like music; every new one goes on it."""
    from core import elevenlabs_service
    prompt = " ".join(str(params.get("brief") or "").split())[:1000]
    if not prompt and not params.get("library_id"):
        return _fail("no_brief", "describe the sound: what is heard, how long, whether it loops")
    picked = _picked(client_id, params, "sound", "sound")
    if picked:
        return picked
    key = media_key()
    if not key:
        return _fail("media_key_not_set", f"{MEDIA_KEY_ENV} is not set: bash scripts/set_elevenlabs_media_key.sh")
    seconds = params.get("seconds")
    try:
        seconds = None if seconds in (None, "") else max(elevenlabs_service.SOUND_MIN_SECONDS,
                                                         min(elevenlabs_service.SOUND_MAX_SECONDS, float(seconds)))
    except (TypeError, ValueError):
        seconds = None
    loop = params.get("loop") is True
    try:
        audio, charged = elevenlabs_service.sound_effect(key, prompt, seconds, loop,
                                                         str(_setting(SOUND_MODEL_SETTING, "") or ""))
    except elevenlabs_service.ElevenLabsError as e:
        return _fail("vendor_refused", f"{e.status} {e.code}".strip())
    _meter("media_sound", client_id, charged, {"seconds": seconds, "loop": loop, "agent": "lior"})
    saved = _save_audio(client_id, "sound", f"sound-{_stamp()}.mp3", audio)
    from core import audio_library
    item = audio_library.add(int(client_id), "sound", saved.get("id"), prompt, seconds=seconds, loop=loop,
                             name=str(params.get("name") or ""), made_for=str(params.get("made_for") or ""),
                             link=saved.get("webViewLink", ""))
    return {"success": True, "kind": "sound", "file_id": saved.get("id"), "link": saved.get("webViewLink", ""),
            "seconds": seconds, "price_measured": charged is not None,
            "reused": False, "library_id": item.get("id"), "library_name": item.get("name")}


def character_voice(client_id, params: dict) -> dict:
    """A character's OWN voice. The character already has one on the shelf -> that one (its identity; nothing is
    designed). Otherwise a new voice is designed from `description`, the first preview is saved on our account, its
    sample goes on the voice shelf with the voice id, and every later line of this character is read in it."""
    import base64
    from core import audio_library, elevenlabs_service
    character = " ".join(str(params.get("character") or "").split())[:80]
    if not character:
        return _fail("no_character", "name the character whose voice this is")
    if params.get("new") is not True:
        have = audio_library.find_character(int(client_id), character)
        if have:
            audio_library.used(int(client_id), have["id"])
            return {**audio_library.reused(have, "character_voice"), "voice_id": have.get("voice_id"),
                    "character": character}
    description = " ".join(str(params.get("description") or "").split())[:1000]
    if not description:
        return _fail("no_description", "describe how the character sounds: age, gender, accent, pace, warmth")
    key = media_key()
    if not key:
        return _fail("media_key_not_set", f"{MEDIA_KEY_ENV} is not set: bash scripts/set_elevenlabs_media_key.sh")
    sample = " ".join(str(params.get("sample_text") or "").split())
    sample = sample if DESIGN_SAMPLE_MIN <= len(sample) <= DESIGN_SAMPLE_MAX else ""
    try:
        designed = elevenlabs_service.design_voice(key, description, sample)
        previews = [p for p in designed.get("previews") or [] if p.get("generated_voice_id")]
        if not previews:
            return _fail("no_preview", "the voice design returned no preview")
        chosen = previews[0]
        voice_id = elevenlabs_service.save_designed_voice(
            key, f"uallak c{int(client_id)} {character}"[:100], description, chosen["generated_voice_id"],
            labels={"client": str(int(client_id)), "character": character[:40]})
    except elevenlabs_service.ElevenLabsError as e:
        return _fail("vendor_refused", f"{e.status} {e.code}".strip())
    _meter("media_voice_design", client_id, None, {"character": character, "agent": "lior"})
    try:
        audio = base64.b64decode(chosen.get("audio_base_64") or "")
    except Exception:
        audio = b""
    saved = _save_audio(client_id, "voice", f"voice-{_stamp()}.mp3", audio) if audio else {}
    item = audio_library.add(int(client_id), "voice", saved.get("id") or f"voice:{voice_id}", description,
                             seconds=chosen.get("duration_secs"), name=str(params.get("name") or character),
                             made_for=str(params.get("made_for") or ""), voice_id=voice_id,
                             text=str(designed.get("text") or "")[:1000], character=character,
                             link=saved.get("webViewLink", ""))
    if item:
        audio_library.mark_designed(int(client_id), item["id"])
    return {"success": True, "kind": "character_voice", "voice_id": voice_id, "character": character,
            "file_id": saved.get("id"), "link": saved.get("webViewLink", ""), "price_measured": False,
            "reused": False, "library_id": item.get("id"), "library_name": item.get("name")}


def voice(client_id, params: dict) -> dict:
    """A narration: the given words, read in one of OUR voices. Never a clone of a person (that is the client's own
    consented clone, on the client's own connection - agents/avatar_agent)."""
    from core import elevenlabs_service
    text = " ".join(str(params.get("text") or "").split())
    if not text and not params.get("library_id"):
        return _fail("no_text", "the exact words to read")
    picked = _picked(client_id, params, "voice", "voice")
    if picked:
        return picked
    if len(text) > VOICE_MAX_CHARS:
        return _fail("too_long", f"{len(text)} characters; one narration is at most {VOICE_MAX_CHARS} - split it")
    key = media_key()
    if not key:
        return _fail("media_key_not_set", f"{MEDIA_KEY_ENV} is not set: bash scripts/set_elevenlabs_media_key.sh")
    voice_id = str(params.get("voice_id") or "").strip()
    if not voice_id and params.get("character"):
        from core import audio_library
        voice_id = str(audio_library.find_character(int(client_id), str(params["character"])).get("voice_id") or "")
        if not voice_id:
            return _fail("character_has_no_voice", "design the character's voice first (character_voice)")
    voice_id = voice_id or str(_setting(VOICE_SETTING, "") or "").strip()
    if not voice_id:
        return _fail("no_voice_chosen", f"no voice named and the admin setting {VOICE_SETTING} is empty")
    model = str(_setting(VOICE_MODEL_SETTING, "") or "eleven_multilingual_v2")
    try:
        audio, charged = elevenlabs_service.speech(key, voice_id, text, model)
    except elevenlabs_service.ElevenLabsError as e:
        return _fail("vendor_refused", f"{e.status} {e.code}".strip())
    _meter("media_voice", client_id, charged, {"chars": len(text), "model": model, "agent": "lior"})
    saved = _save_audio(client_id, "voice", f"narration-{_stamp()}.mp3", audio)
    from core import audio_library
    item = audio_library.add(int(client_id), "voice", saved.get("id"), str(params.get("character") or ""),
                             name=str(params.get("name") or ""), made_for=str(params.get("made_for") or ""),
                             voice_id=voice_id, text=text, link=saved.get("webViewLink", ""))
    return {"success": True, "kind": "voice", "file_id": saved.get("id"), "link": saved.get("webViewLink", ""),
            "chars": len(text), "price_measured": charged is not None,
            "reused": False, "library_id": item.get("id"), "library_name": item.get("name")}


def avatar(client_id, params: dict) -> dict:
    """A short presenter clip of the client's own character - every existing gate applies (agents/avatar_agent)."""
    from agents import avatar_agent
    out = avatar_agent.generate_avatar_video(int(client_id), script_text=str(params.get("script") or ""),
                                             avatar_id=str(params.get("avatar_id") or ""))
    return {**out, "kind": "avatar"}


def edit(client_id, params: dict, kind: str) -> dict:
    """The client's own file, edited: `plan` as given, or planned from `request` on the measured facts."""
    from core import media_edit
    file_id = str(params.get("file_id") or "").strip()
    if not file_id:
        return {**_fail("no_file", "name the client's file to edit (file_id)"), "kind": f"edit_{kind}"}
    plan, cannot = params.get("plan"), []
    try:
        if not plan:
            request = str(params.get("request") or "").strip()
            if not request:
                return {**_fail("no_request", "say what to do to the file (request) or give a plan"), "kind": f"edit_{kind}"}
            facts = media_edit.measure(int(client_id), file_id) if kind == "video" else {}
            planned = media_edit.plan_from_request(int(client_id), request, facts, kind,
                                                   language=str(params.get("language") or "he"))
            plan, cannot = planned["plan"], planned["cannot"]
    except media_edit.EditError as e:
        return {**_fail(e.code, e.detail), "kind": f"edit_{kind}"}
    except Exception as e:
        return {**_fail("plan_failed", type(e).__name__), "kind": f"edit_{kind}"}
    run = media_edit.edit_video if kind == "video" else media_edit.edit_image
    return {**run(int(client_id), file_id, plan), "kind": f"edit_{kind}", "not_done": cannot}


def edit_video(client_id, params: dict) -> dict:
    return edit(client_id, params, "video")


def edit_image(client_id, params: dict) -> dict:
    return edit(client_id, params, "image")


def _summary(output: dict) -> dict:
    return {k: output.get(k) for k in ("success", "kind", "status", "code", "file_id", "link", "source_asked",
                                       "seconds", "chars", "price_measured", "source_file_id", "done", "not_done",
                                       "reused", "library_id", "library_name", "voice_id", "character")
            if output.get(k) is not None}


def register_kinds():
    from core import work_requests as wr
    wr.register("lior", "image", "an image: generated, or a real file of the client's fitted to the format",
                image, estimate=_estimate_image, summary=_summary)
    wr.register("lior", "video", "a short video clip: generated, or a real clip of the client's",
                video, estimate=lambda cid, p: 0 if p.get("source") == "client_material" else measured_credits(cid, "video"),
                summary=_summary)
    wr.register("lior", "music", "a piece of music from a description (instrumental by default). The client's library "
                "is checked first and a track that fits is used again (library_id picks one; new: true asks for a new "
                "one; name / made_for name it in plain words)", music,
                estimate=lambda cid, p: 0 if p.get("library_id") else None, summary=_summary)
    wr.register("lior", "voice", "a narration of given words, in a character's own voice (character) or one of ours. "
                "The same words in the same voice "
                "already in the library are used again (library_id picks one; new: true asks for a new one)", voice,
                estimate=lambda cid, p: 0 if p.get("library_id") else None, summary=_summary)
    wr.register("lior", "sound", "a sound effect or a bed from a description, up to 30 seconds, looping when asked. The "
                "client's library is checked first (library_id picks one; new: true asks for a new one)", sound,
                estimate=lambda cid, p: 0 if p.get("library_id") else None, summary=_summary)
    wr.register("lior", "character_voice", "a character's OWN voice: the one it already has, or a new voice designed "
                "once from a description of the character (character, description; new: true redesigns)",
                character_voice, estimate=lambda cid, p: None, summary=_summary)
    wr.register("lior", "avatar", "a short presenter clip of the client's own character", avatar, summary=_summary)
    wr.register("lior", "edit_video", "the client's own video EDITED into a new file: trimmed, cut, dead air removed, "
                "fitted to a format, sound levelled, music or narration added, clips joined", edit_video,
                estimate=lambda cid, p: 0, summary=_summary)
    wr.register("lior", "edit_image", "the client's own photo edited into a new file: fitted to a format, enhanced",
                edit_image, estimate=lambda cid, p: 0, summary=_summary)
