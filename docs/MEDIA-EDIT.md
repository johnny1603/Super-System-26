# Editing the client's own material (2026-12-07) — NEVER RUN LIVE

A client who hands over his video expects it back **edited**, not reformatted. Until this date "from the client's
material" meant choosing the real file and fitting it to a format. This is the editing bench.

## What exists

| Piece | File |
|---|---|
| The bench: plan → checked plan → our own editor → a NEW file | `core/media_edit.py` |
| Lior's kinds for the other agents: `edit_video`, `edit_image` | `core/production_house.py` (`edit`) |
| The client's card in the chat: `edit_media_file` | `core/media_edit_actions.py` |
| Tests | `tests/test_four_things.py` (`TheEditingBench`) |

The original file is never changed or removed. The result lands in the client's media folder, sub-folder `edited`,
for review. Nothing is published. It uses no credits (it runs in our own container: ffmpeg + Pillow, no vendor) —
except a music bed asked for by description, which is composed by the production house on uallak's media key.

## What it really does

**Video:** trim; cut ranges out; tighten (dead air is *measured* by the editor and removed, a breath kept on each
side); reframe to a platform format (sizes from `core/social_formats`, centre crop); speed 0.5–2; fade in/out; level
the sound; mute; a music bed under the speech (a file of the client's, or composed); a narration track (over or
instead of the original sound); join up to 6 clips.

**Photo:** reframe to a platform format; enhance (contrast, colour, sharpness); brightness / contrast.

## The plan is data, the command is ours

The agent (one model call, metered under `media`) only writes a JSON plan from the client's words and the measured
facts (length, size, sound, dead air). `clean_plan` checks every value; `build_command` builds the editor's command
from numbers and names this file validated. No text of a model or a client reaches a command line. Times are never
invented: trim / cut only for times the request states.

## Limits (refused by name, never cut short)

- one input ≤ `MAX_INPUT_MB` (100): the file is held in the instance's memory while it is edited (1 GiB service);
- the result ≤ `MAX_OUTPUT_SECONDS` (600); one edit ≤ `TIMEOUT_SECONDS` (240);
- after the response a run moves only while a request is in flight (the card's poll) — the same bound every slow
  card has. A larger file or a longer edit needs a durable job with more memory: a deploy decision, the owner's.

## What it does NOT do, and what each would take

The bench does not watch or listen. Asked for any of these, the planner returns it in `cannot` and the client is
told on the result — it is never approximated with another operation.

| Capability | What it would take |
|---|---|
| Captions / subtitles from speech | a speech-to-text service (paid per minute) + drawing Hebrew text on video (the slide renderer's fonts; ffmpeg needs libass/fribidi verified in the image) |
| Choosing the best moments, cutting on what is said | a transcript (same service) + a model pass over it; for picture-based choices, a video-understanding model |
| Titles / logo / lower-thirds on the video | drawing with the slide renderer to transparent PNGs and overlaying — buildable with what we have; not built in this pass |
| Colour grading by look | LUT files chosen per brand + a filter step — buildable; needs a set of LUTs the owner approves |
| Stabilising | ffmpeg's vidstab (two passes); needs the library confirmed in the image and roughly doubles the time |
| Removing an object / background, retouching, upscaling, AI reframing that follows the subject | a generative vendor. The media vendor lists such tools, but only its generation paths are verified on our REST integration; each editing path must be probed live (`scripts/higgsfield_probe_paths.sh`) before it is wired. Paid per use — who pays is the owner's question |
| Stock sound effects | a licensed library (paid) |
| Long files (over the limits above) | a durable job on an instance with more memory |

Volume is not changed by any of this: the client's package still caps how much is produced.
