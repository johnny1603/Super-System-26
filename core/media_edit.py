"""Editing the client's OWN material (2026-12-07, docs/MEDIA-EDIT.md). NEVER RUN LIVE.

A client who hands over his video expects it back EDITED, not reformatted. This is the editing bench of the media
agent: it takes a real file of the client's and returns a NEW file - the original is never changed or removed.

    media_edit.edit_video(client_id, file_id, plan)      # plan = a list of operations, see OPS
    media_edit.edit_image(client_id, file_id, plan)
    media_edit.plan_from_request(client_id, request, facts, kind)   # the agent turns words into a plan

WHAT IT REALLY DOES (ffmpeg in our own container, Pillow for images - no vendor, no credits):
  video: trim, cut ranges out, TIGHTEN (dead air is measured and removed), reframe to a platform format (the sizes
         come from core/social_formats, centre crop), speed, fade in/out, level the sound, mute, a music bed under
         the speech (an audio file of the client's, or a piece the production house composes), a narration track,
         join several clips into one.
  image: reframe to a platform format, enhance (contrast, colour, sharpness), brightness / contrast.

WHAT IT DOES NOT DO, said plainly (what each would take is in docs/MEDIA-EDIT.md):
  - it does not WATCH or LISTEN: it cannot choose the best moments, cut on what is said, or caption speech;
  - no titles or captions drawn on a video, no colour grading by look, no stabilising, no object or background
    removal, no retouching of faces or products.

THE PLAN IS DATA, THE COMMAND IS OURS. The agent (a model) only writes a JSON plan; every value is checked here
(`clean_plan`) and the ffmpeg command is built by this file from numbers and names it validated. No text of a model
or a client ever reaches a command line.

Limits: the whole file is held in the instance while it is edited, so one input is at most `MAX_INPUT_MB`, the result
at most `MAX_OUTPUT_SECONDS` long, and one edit must end inside `TIMEOUT_SECONDS`. Past a limit the edit is refused
by name - never cut short.
"""
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone

SERVICE_NAME = "media_edit"
MAX_INPUT_MB = 100                # the file sits in the instance's memory while it is edited (1 GiB service)
MAX_OUTPUT_SECONDS = 600
MAX_JOIN = 6
TIMEOUT_SECONDS = 240
SILENCE_DB = -35                  # quieter than this, for at least SILENCE_MIN_SECONDS, is dead air
SILENCE_MIN_SECONDS = 0.8
SILENCE_KEEP_SECONDS = 0.15       # what is left of a pause on each side, so speech is not clipped
MUSIC_UNDER_SPEECH = 0.15         # a music bed's level under the original sound; 1.0 when there is no other sound
VIDEO_OPS = ("trim", "cut", "tighten", "reframe", "speed", "fade", "level_sound", "mute", "music", "narration", "join")
IMAGE_OPS = ("reframe", "enhance", "adjust")
OPS = {"video": VIDEO_OPS, "image": IMAGE_OPS}
_ID = re.compile(r"^[A-Za-z0-9_\-]{10,120}$")


class EditError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code} {detail}".strip())
        self.code, self.detail = code, detail


def formats() -> list:
    """The format names an edit may reframe to - THE table's (core/social_formats), never a size written here."""
    from core import social_formats
    return sorted(social_formats.FORMATS)


def _num(value, low: float, high: float, what: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EditError("bad_plan", f"{what} is not a number")
    if not low <= number <= high:
        raise EditError("bad_plan", f"{what} must be between {low} and {high}")
    return round(number, 3)


def _file(value, what: str) -> str:
    value = str(value or "").strip()
    if not _ID.match(value):
        raise EditError("bad_plan", f"{what} is not a file id")
    return value


def clean_plan(plan, kind: str = "video") -> list:
    """The plan as this file will run it: known operations only, every value checked, one of each (in a fixed
    order - the order of work is ours, not the model's). Raises EditError("bad_plan") by name."""
    allowed = OPS[kind]
    seen = {}
    for step in plan if isinstance(plan, list) else []:
        if not isinstance(step, dict) or step.get("op") not in allowed:
            raise EditError("bad_plan", f"unknown operation {str((step or {}).get('op') if isinstance(step, dict) else step)[:40]}")
        op = step["op"]
        if op in seen:
            raise EditError("bad_plan", f"{op} appears twice")
        if op == "trim":
            start = _num(step.get("start", 0), 0, 36000, "trim.start")
            end = _num(step["end"], 0, 36000, "trim.end") if step.get("end") is not None else None
            if end is not None and end <= start:
                raise EditError("bad_plan", "trim.end is not after trim.start")
            seen[op] = {"op": op, "start": start, "end": end}
        elif op == "cut":
            ranges = []
            for pair in step.get("ranges") or []:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise EditError("bad_plan", "cut.ranges is a list of [from, to]")
                a, b = _num(pair[0], 0, 36000, "cut from"), _num(pair[1], 0, 36000, "cut to")
                if b <= a:
                    raise EditError("bad_plan", "a cut ends before it starts")
                ranges.append([a, b])
            if not ranges or len(ranges) > 40:
                raise EditError("bad_plan", "cut needs 1-40 ranges")
            seen[op] = {"op": op, "ranges": sorted(ranges)}
        elif op in ("tighten", "level_sound", "mute", "enhance"):
            seen[op] = {"op": op}
        elif op == "reframe":
            if step.get("format") not in formats():
                raise EditError("bad_plan", f"reframe.format is one of {', '.join(formats())}")
            seen[op] = {"op": op, "format": step["format"]}
        elif op == "speed":
            seen[op] = {"op": op, "factor": _num(step.get("factor"), 0.5, 2.0, "speed.factor")}
        elif op == "fade":
            seen[op] = {"op": op, "seconds": _num(step.get("seconds", 0.5), 0.1, 3.0, "fade.seconds")}
        elif op == "music":
            if step.get("file_id"):
                seen[op] = {"op": op, "file_id": _file(step["file_id"], "music.file_id")}
            else:
                brief = " ".join(str(step.get("brief") or "").split())[:400]
                if not brief:
                    raise EditError("bad_plan", "music needs a file_id or a brief")
                seen[op] = {"op": op, "brief": brief}
        elif op == "narration":
            seen[op] = {"op": op, "file_id": _file(step.get("file_id"), "narration.file_id"),
                        "keep_original": bool(step.get("keep_original"))}
        elif op == "join":
            ids = [_file(x, "join.file_ids") for x in (step.get("file_ids") or [])]
            if not 1 <= len(ids) <= MAX_JOIN - 1:
                raise EditError("bad_plan", f"join takes 1-{MAX_JOIN - 1} more clips")
            seen[op] = {"op": op, "file_ids": ids}
        elif op == "adjust":
            seen[op] = {"op": op, "brightness": _num(step.get("brightness", 1.0), 0.5, 1.5, "adjust.brightness"),
                        "contrast": _num(step.get("contrast", 1.0), 0.5, 1.5, "adjust.contrast")}
    if not seen:
        raise EditError("bad_plan", "the plan is empty")
    if "mute" in seen and "level_sound" in seen:
        del seen["level_sound"]
    return [seen[op] for op in allowed if op in seen]


# ─── What is MEASURED about a file (no model, nothing is watched) ───────────────────────────────

def _bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise EditError("no_editor", f"{name} is not installed in this image")
    return path


def _run(args: list, timeout: int = TIMEOUT_SECONDS) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise EditError("took_too_long", f"the edit did not end within {timeout} seconds")


def probe(path: str) -> dict:
    """{"seconds", "width", "height", "has_sound"} of a media file, by ffprobe."""
    out = _run([_bin("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], 60)
    try:
        data = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
    except ValueError:
        data = {}
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    try:
        seconds = float((data.get("format") or {}).get("duration") or video.get("duration") or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    if not streams:
        raise EditError("unreadable", "the file could not be read as media")
    return {"seconds": round(seconds, 2), "width": int(video.get("width") or 0), "height": int(video.get("height") or 0),
            "has_sound": any(s.get("codec_type") == "audio" for s in streams), "has_picture": bool(video)}


def silences(path: str) -> list:
    """[[from, to], ...] of dead air, as ffmpeg's silencedetect measures it."""
    out = _run([_bin("ffmpeg"), "-hide_banner", "-nostats", "-i", path, "-vn", "-af",
                f"silencedetect=noise={SILENCE_DB}dB:d={SILENCE_MIN_SECONDS}", "-f", "null", "-"], 120)
    return parse_silences(out.stderr.decode("utf-8", "replace"))


def parse_silences(log: str) -> list:
    starts = [float(x) for x in re.findall(r"silence_start: (-?[0-9.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[0-9.]+)", log)]
    return [[max(0.0, a), b] for a, b in zip(starts, ends) if b > a]


def keep_segments(seconds: float, plan: list, quiet: list = None) -> list:
    """What stays of the clip, in order: the trim, minus the cuts, minus (tighten) the measured dead air - each pause
    keeps a breath on both sides. Pure arithmetic; the tests stand on it."""
    by = {s["op"]: s for s in plan}
    start = by["trim"]["start"] if "trim" in by else 0.0
    end = min(seconds, by["trim"]["end"]) if "trim" in by and by["trim"]["end"] is not None else seconds
    if end - start <= 0.05:
        raise EditError("nothing_left", "the trim leaves nothing of the clip")
    removed = [list(r) for r in (by["cut"]["ranges"] if "cut" in by else [])]
    if "tighten" in by:
        removed += [[a + SILENCE_KEEP_SECONDS, b - SILENCE_KEEP_SECONDS] for a, b in (quiet or [])
                    if b - a > 2 * SILENCE_KEEP_SECONDS]
    keep, at = [], start
    for a, b in sorted(removed):
        a, b = max(a, start), min(b, end)
        if b <= a:
            continue
        if a - at > 0.05:
            keep.append([round(at, 3), round(a, 3)])
        at = max(at, b)
    if end - at > 0.05:
        keep.append([round(at, 3), round(end, 3)])
    if not keep:
        raise EditError("nothing_left", "the cuts leave nothing of the clip")
    return keep


def _between(keep: list) -> str:
    return "+".join(f"between(t,{a},{b})" for a, b in keep)


def build_command(inputs: list, facts: dict, plan: list, keep: list, out_path: str, music_at: int = None,
                  narration_at: int = None) -> list:
    """The ffmpeg command of ONE edit. `inputs` = local paths (the clip first, then joined clips, then music /
    narration at the given indexes). Every value in it is a number or a name this file validated."""
    from core import social_formats
    by = {s["op"]: s for s in plan}
    clips = len(inputs) - (1 if music_at is not None else 0) - (1 if narration_at is not None else 0)
    sound = facts["has_sound"] and "mute" not in by
    whole = len(keep) == 1 and keep[0][0] <= 0.01 and abs(keep[0][1] - facts["seconds"]) <= 0.06
    length = sum(b - a for a, b in keep)
    speed = by["speed"]["factor"] if "speed" in by else 1.0
    length = length / speed
    if "reframe" in by:
        width, height = social_formats.get(by["reframe"]["format"]).size
    else:
        width, height = facts["width"] - facts["width"] % 2, facts["height"] - facts["height"] % 2
    fit = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1"
    chains, v, a = [], "", ""
    first = [] if whole else [f"select='{_between(keep)}'", "setpts=N/FRAME_RATE/TB"]
    chains.append(f"[0:v]{','.join(first + [fit, 'fps=30', 'format=yuv420p'])}[v0]")
    if sound:
        firsta = [] if whole else [f"aselect='{_between(keep)}'", "asetpts=N/SR/TB"]
        chains.append(f"[0:a]{','.join(firsta + ['aresample=48000', 'aformat=channel_layouts=stereo'])}[a0]")
    if clips > 1:
        for n in range(1, clips):
            chains.append(f"[{n}:v]{fit},fps=30,format=yuv420p[v{n}]")
            if sound:
                chains.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo[a{n}]")
        pads = "".join(f"[v{n}]" + (f"[a{n}]" if sound else "") for n in range(clips))
        chains.append(f"{pads}concat=n={clips}:v=1:a={1 if sound else 0}[vj]" + ("[aj]" if sound else ""))
        v, a = "vj", "aj" if sound else ""
    else:
        v, a = "v0", "a0" if sound else ""
    vf, af = [], []
    if speed != 1.0:
        vf.append(f"setpts=PTS/{speed}")
        af.append(f"atempo={speed}")
    if "level_sound" in by:
        af.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    if vf:
        chains.append(f"[{v}]{','.join(vf)}[vs]")
        v = "vs"
    if a and af:
        chains.append(f"[{a}]{','.join(af)}[as]")
        a = "as"
    if narration_at is not None:
        chains.append(f"[{narration_at}:a]aresample=48000,aformat=channel_layouts=stereo[nar]")
        if a and by["narration"]["keep_original"]:
            chains.append(f"[{a}]volume={MUSIC_UNDER_SPEECH}[under];[under][nar]amix=inputs=2:duration=first:normalize=0[an]")
        else:
            chains.append("[nar]apad[an]")
        a = "an"
    if music_at is not None:
        level = MUSIC_UNDER_SPEECH if a else 1.0
        chains.append(f"[{music_at}:a]aresample=48000,aformat=channel_layouts=stereo,volume={level}[mus]")
        chains.append(f"[{a}][mus]amix=inputs=2:duration=first:normalize=0[am]" if a else "[mus]anull[am]")
        a = "am"
    if "fade" in by and clips == 1 and length > 2 * by["fade"]["seconds"]:
        d, out_at = by["fade"]["seconds"], round(length - by["fade"]["seconds"], 3)
        chains.append(f"[{v}]fade=t=in:st=0:d={d},fade=t=out:st={out_at}:d={d}[vf]")
        v = "vf"
        if a:
            chains.append(f"[{a}]afade=t=in:st=0:d={d},afade=t=out:st={out_at}:d={d}[af]")
            a = "af"
    args = [_bin("ffmpeg"), "-hide_banner", "-nostats", "-y"]
    for n, path in enumerate(inputs):
        if n == music_at:
            args += ["-stream_loop", "-1"]                    # a short bed repeats under a longer clip
        args += ["-i", path]
    args += ["-filter_complex", ";".join(chains), "-map", f"[{v}]"]
    if a:
        args += ["-map", f"[{a}]", "-c:a", "aac", "-b:a", "160k"]
    else:
        args += ["-an"]
    args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-movflags", "+faststart",
             "-t", str(round(min(length, MAX_OUTPUT_SECONDS) if clips == 1 else MAX_OUTPUT_SECONDS, 3)), out_path]
    return args


# ─── The client's files (the Drive seam; the tests replace these three) ─────────────────────────

def _meta(client_id: int, file_id: str) -> dict:
    """Drive's own record of the file - and the proof it is THIS client's (agent_actions._media_file walks parents)."""
    from core import agent_actions
    return agent_actions._media_file(int(client_id), file_id)[1]


def _download(client_id: int, file_id: str) -> bytes:
    from core import drive_service, drive_storage

    @drive_storage.scoped
    def read(client_id: int):
        return drive_service.download_file(file_id)
    return read(int(client_id))


def _upload(client_id: int, folder: str, name: str, content: bytes, mime: str, source_id: str) -> dict:
    from agents import media_agent
    from core import drive_service, drive_storage

    @drive_storage.scoped
    def save(client_id: int):
        target = media_agent._subfolder(client_id, folder, "edited")
        return drive_service.upload_bytes(target, name, content, mime, app_properties={"uallak_edited_from": source_id[:100]})
    return save(int(client_id))


def _fetch(client_id: int, file_id: str, kinds: tuple, folder: str, n: int) -> tuple:
    meta = _meta(client_id, file_id)
    mime = str(meta.get("mimeType") or "")
    if not mime.startswith(kinds):
        raise EditError("wrong_kind", f"{meta.get('name') or file_id} is not {' / '.join(k.rstrip('/') for k in kinds)}")
    if int(meta.get("size") or 0) > MAX_INPUT_MB * 1024 * 1024:
        raise EditError("too_large", f"{meta.get('name') or 'the file'} is over {MAX_INPUT_MB} MB")
    ext = re.sub(r"[^a-z0-9]", "", os.path.splitext(str(meta.get("name") or ""))[1].lower())[:5] or "bin"
    path = os.path.join(folder, f"in{n}.{ext}")
    with open(path, "wb") as f:
        f.write(_download(client_id, file_id))
    return path, meta


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _stem(meta: dict) -> str:
    return re.sub(r"[\\/:*?\"<>|\r\n]", " ", os.path.splitext(str(meta.get("name") or "clip"))[0]).strip()[:60] or "clip"


def said(plan: list, facts: dict, keep: list, out_seconds: float) -> dict:
    """What was DONE, as facts for whoever tells the client (never a description of what the picture shows)."""
    by = {s["op"]: s for s in plan}
    return {"from_seconds": facts.get("seconds"), "to_seconds": round(out_seconds, 1),
            "removed_seconds": round(max(0.0, facts.get("seconds", 0) - sum(b - a for a, b in keep)), 1),
            "pieces_kept": len(keep), "format": (by.get("reframe") or {}).get("format"),
            "operations": [s["op"] for s in plan]}


def edit_video(client_id: int, file_id: str, plan) -> dict:
    """The edited clip as a NEW file in the client's media folder. Never raises: a refusal is {"success": False}."""
    work = tempfile.mkdtemp(prefix="uallak-edit-")
    try:
        plan = clean_plan(plan, "video")
        by = {s["op"]: s for s in plan}
        first, meta = _fetch(client_id, _file(file_id, "file_id"), ("video/",), work, 0)
        facts = probe(first)
        if not facts["has_picture"] or not facts["seconds"]:
            raise EditError("unreadable", "the file has no readable picture")
        inputs = [first]
        for n, more in enumerate((by.get("join") or {}).get("file_ids") or [], 1):
            inputs.append(_fetch(client_id, more, ("video/",), work, n)[0])
        quiet = silences(first) if "tighten" in by and facts["has_sound"] else []
        keep = keep_segments(facts["seconds"], plan, quiet)
        music_at = narration_at = None
        credits_note = {}
        if "narration" in by:
            inputs.append(_fetch(client_id, by["narration"]["file_id"], ("audio/",), work, len(inputs))[0])
            narration_at = len(inputs) - 1
        if "music" in by:
            music_id = by["music"].get("file_id")
            if not music_id:
                from core import production_house
                made = production_house.music(client_id, {"brief": by["music"]["brief"],
                                                          "seconds": int(min(120, max(10, facts["seconds"])))})
                if not made.get("success"):
                    raise EditError("no_music", str(made.get("status") or "the music was not made"))
                music_id, credits_note = made["file_id"], {"music_file_id": made["file_id"]}
            inputs.append(_fetch(client_id, music_id, ("audio/",), work, len(inputs))[0])
            music_at = len(inputs) - 1
        out_path = os.path.join(work, "out.mp4")
        done = _run(build_command(inputs, facts, plan, keep, out_path, music_at, narration_at))
        if done.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) < 1000:
            tail = done.stderr.decode("utf-8", "replace")[-400:]
            print(f"[{SERVICE_NAME}] client {client_id}: the editor failed on {file_id}: {tail}")
            raise EditError("edit_failed", "the editor could not produce the file")
        result = probe(out_path)
        with open(out_path, "rb") as f:
            saved = _upload(client_id, "videos", f"{_stem(meta)} - edited {_stamp()}.mp4", f.read(), "video/mp4", file_id)
        return {"success": True, "kind": "edit_video", "file_id": saved.get("id"), "link": saved.get("webViewLink", ""),
                "name": saved.get("name", ""), "source_file_id": file_id, "credits": 0,
                "done": said(plan, facts, keep, result["seconds"]), **credits_note}
    except EditError as e:
        return {"success": False, "status": e.code, "errors": [e.detail or e.code]}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: edit of {file_id} failed ({type(e).__name__}: {str(e)[:200]})")
        return {"success": False, "status": "edit_failed", "errors": [type(e).__name__]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def edit_image(client_id: int, file_id: str, plan) -> dict:
    """The edited picture as a NEW file. Pillow only."""
    try:
        from PIL import Image, ImageEnhance, ImageOps
        from core import social_formats
        plan = clean_plan(plan, "image")
        by = {s["op"]: s for s in plan}
        meta = _meta(client_id, _file(file_id, "file_id"))
        if not str(meta.get("mimeType") or "").startswith("image/"):
            raise EditError("wrong_kind", "not an image")
        if int(meta.get("size") or 0) > social_formats.IMAGE_MAX_BYTES:
            raise EditError("too_large", "the image is too large")
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(_download(client_id, file_id)))).convert("RGB")
        before = image.size
        if "reframe" in by:
            image = ImageOps.fit(image, social_formats.get(by["reframe"]["format"]).size, Image.LANCZOS, centering=(0.5, 0.5))
        if "enhance" in by:
            image = ImageOps.autocontrast(image, cutoff=1)
            image = ImageEnhance.Color(image).enhance(1.08)
            image = ImageEnhance.Sharpness(image).enhance(1.15)
        if "adjust" in by:
            image = ImageEnhance.Brightness(image).enhance(by["adjust"]["brightness"])
            image = ImageEnhance.Contrast(image).enhance(by["adjust"]["contrast"])
        out = io.BytesIO()
        image.save(out, "JPEG", quality=92, optimize=True)
        saved = _upload(client_id, "images", f"{_stem(meta)} - edited {_stamp()}.jpg", out.getvalue(), "image/jpeg", file_id)
        return {"success": True, "kind": "edit_image", "file_id": saved.get("id"), "link": saved.get("webViewLink", ""),
                "name": saved.get("name", ""), "source_file_id": file_id, "credits": 0,
                "done": {"from_size": list(before), "to_size": list(image.size), "operations": [s["op"] for s in plan],
                         "format": (by.get("reframe") or {}).get("format")}}
    except EditError as e:
        return {"success": False, "status": e.code, "errors": [e.detail or e.code]}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: image edit of {file_id} failed ({type(e).__name__}: {str(e)[:200]})")
        return {"success": False, "status": "edit_failed", "errors": [type(e).__name__]}


# ─── From the client's words to a plan (the agent's one model call) ─────────────────────────────

PLAN_SYSTEM = """You are the video and photo editor of a marketing agency. Turn the request into an EDIT PLAN: a JSON
object {"plan": [operations], "cannot": ["..."]}. You cannot see or hear the file. You only know the measured facts
you are given (length, size, whether it has sound, how much dead air was measured).

Operations you may use, each at most once (anything else is refused):
{ops}
Formats for reframe: {formats}

Rules:
- Use ONLY what was asked for, plus what any edited clip needs to look finished. "Edit it" / "make it professional"
  with no detail, for a video with sound: tighten, level_sound, fade. Add reframe only when a platform or a shape is
  named or obvious from the request (a reel, a story, TikTok = the vertical format).
- Times are seconds from the start of the file. Never invent a time: use trim / cut only for times the request
  states.
- music: {"op":"music","brief":"..."} describes the mood in English (instrumental); use it only when music was asked
  for. narration and join need file ids, which only the request data can give you.
- Whatever was asked that these operations cannot do (captions, titles on the video, choosing the best moments,
  removing an object, retouching, colour grading, stabilising) goes into "cannot", one short plain line each, written
  in the language named by `language` (the client reads them). Do not approximate it with another operation.
Return the JSON object only."""

OPS_HELP = {
    "video": ('{"op":"trim","start":0,"end":30}  {"op":"cut","ranges":[[12,18]]}  {"op":"tighten"} (removes measured dead air)  '
              '{"op":"reframe","format":"..."}  {"op":"speed","factor":1.25}  {"op":"fade","seconds":0.5}  {"op":"level_sound"}  '
              '{"op":"mute"}  {"op":"music","brief":"..."} or {"op":"music","file_id":"..."}  '
              '{"op":"narration","file_id":"...","keep_original":false}  {"op":"join","file_ids":["..."]}'),
    "image": '{"op":"reframe","format":"..."}  {"op":"enhance"}  {"op":"adjust","brightness":1.0,"contrast":1.0}',
}


def plan_from_request(client_id: int, request: str, facts: dict, kind: str = "video", call=None, language: str = "he") -> dict:
    """{"plan": [...], "cannot": [...]}. The plan is CLEANED here; a plan that does not pass is an EditError."""
    if call is None:
        from core.claude_json import safe_claude_json_call as call
    system = PLAN_SYSTEM.replace("{ops}", OPS_HELP[kind]).replace("{formats}", ", ".join(formats()))
    user = json.dumps({"request": str(request or "")[:1500], "kind": kind, "measured": facts, "language": language},
                      ensure_ascii=False)
    out = call(system, user, max_tokens=1200, client_id=client_id, cost_category="media") or {}
    cannot = [" ".join(str(x).split())[:200] for x in (out.get("cannot") or []) if str(x).strip()][:8]
    if cannot and not out.get("plan"):
        raise EditError("cannot_do", "; ".join(cannot))        # nothing of the request is something the bench does
    return {"plan": clean_plan(out.get("plan"), kind), "cannot": cannot}


def measure(client_id: int, file_id: str) -> dict:
    """The facts the planner is given, measured from the file itself (a video only)."""
    work = tempfile.mkdtemp(prefix="uallak-measure-")
    try:
        path, meta = _fetch(client_id, _file(file_id, "file_id"), ("video/",), work, 0)
        facts = probe(path)
        quiet = silences(path) if facts["has_sound"] else []
        return {**facts, "name": str(meta.get("name") or "")[:120], "dead_air_seconds": round(sum(b - a for a, b in quiet), 1),
                "pauses": len(quiet)}
    finally:
        shutil.rmtree(work, ignore_errors=True)
