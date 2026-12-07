"""THE CLIENT'S MEDIA LIBRARY: MUSIC, VOICES, SOUNDS (the owner, 2026-12-07). The point is reuse, not storage.

Three shelves, one per client (app_settings `audio_library:<client_id>`, a list):
    music    every track Lior made for this client
    voice    the voices Lior made for characters and narrations (the words, read in a voice)
    sound    sound effects and beds Lior uses in videos
Each item: a plain name, what it was made for, its length and format, the Drive file (in the client's own media
folder, `audio/<shelf>`), favourite, how often it was used again. The client sees his own library only (the routes
take the client from the session) and never a vendor's name - nothing here carries one.

LIOR CHECKS THE LIBRARY BEFORE HE GENERATES (core/production_house.music / voice):
  - `library_id` in the request = that item, picked again - nothing is generated;
  - otherwise `find` looks for one that fits: a voice = the same words in the same voice; music = a description close
    enough (`MUSIC_MATCH`, word overlap) and long enough (a bed shorter than the clip repeats under it, so length
    only has to reach MUSIC_MIN_SHARE of what was asked). A favourite wins a tie, then the most used;
  - `new: true` = the client asked for something new: the library is not consulted.
  A reused piece costs nothing and the answer says so (`reused`, `library_name`). Generating a duplicate would charge
  the client twice and make his videos sound like different companies: consistency is a branding asset.

WRITING. Lior writes every new piece here himself (`add`), named and described in plain language - from the request's
`name` / `made_for` when the requester gave them, else from its description. The client may rename an item and mark
a favourite; he is never asked to organise anything.

THE PACKAGE limits how much NEW production a client gets, never how often he reuses what he has: a reuse is free and
never counted.

SOUNDS (core/production_house.sound): a sound effect or a bed from a description, up to 30 seconds, looping when
asked - checked against the shelf first like music.
A CHARACTER'S VOICE (core/production_house.character_voice): a NEW voice designed from a description of the character,
saved on our account and put on the voice shelf with its sample; from then on that character speaks in THAT voice
(`find_character`) - the same identity rule as the face's Element. A new design only on `new: true`. NEVER RUN LIVE.
"""
import re
import secrets
from datetime import datetime, timezone

SERVICE_NAME = "audio_library"
PREFIX = "audio_library:"
SHELVES = ("music", "voice", "sound")
KEEP = 400
NAME_MAX = 80
MADE_FOR_MAX = 160
MUSIC_MATCH = 0.6          # word overlap (Jaccard) of two music descriptions that count as "the same piece"
MUSIC_MIN_SHARE = 0.5      # a bed repeats under a longer clip: it must reach half of the asked length
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db():
    from core import work_requests
    return work_requests


def _read(client_id: int) -> list:
    value = _db()._read(f"{PREFIX}{int(client_id)}")
    return [i for i in value if isinstance(i, dict)] if isinstance(value, list) else []


def _write(client_id: int, items: list):
    _db()._write(f"{PREFIX}{int(client_id)}", items[-KEEP:])


def _words(text: str) -> set:
    return {w.lower() for w in _WORD.findall(str(text or ""))}


def _same_words(a: str, b: str) -> bool:
    return " ".join(str(a or "").split()).casefold() == " ".join(str(b or "").split()).casefold()


def overlap(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def _plain_name(shelf: str, name: str, made_for: str, brief: str) -> str:
    for text in (name, made_for, brief):
        text = " ".join(str(text or "").split())
        if text:
            return text if len(text) <= NAME_MAX else text[:NAME_MAX - 1].rstrip() + "…"
    return {"music": "music", "voice": "voice", "sound": "sound"}[shelf]


def items(client_id: int) -> list:
    """Every item, newest first. Raises what the store raises."""
    return sorted(_read(client_id), key=lambda i: i.get("created_at") or "", reverse=True)


def get(client_id: int, item_id: str) -> dict:
    return next((i for i in _read(client_id) if i.get("id") == item_id), {})


def add(client_id: int, shelf: str, file_id: str, brief: str = "", *, seconds=None, mime: str = "audio/mpeg",
        name: str = "", made_for: str = "", voice_id: str = "", text: str = "", link: str = "",
        character: str = "", loop: bool = False) -> dict:
    """A new piece, on its shelf, named in plain language. Never raises (a piece that was made is never lost for a
    library write): {} when it was not written."""
    try:
        if shelf not in SHELVES or not file_id:
            return {}
        item = {"id": secrets.token_hex(5), "shelf": shelf, "file_id": str(file_id), "link": str(link or ""),
                "name": _plain_name(shelf, name, made_for, brief or text),
                "made_for": " ".join(str(made_for or brief or "").split())[:MADE_FOR_MAX],
                "brief": " ".join(str(brief or "").split())[:600], "text": str(text or "")[:2500],
                "voice_id": str(voice_id or ""), "character": " ".join(str(character or "").split())[:80],
                "loop": bool(loop), "seconds": round(float(seconds), 1) if isinstance(seconds, (int, float)) else None,
                "format": "MP3" if mime == "audio/mpeg" else (mime.split("/")[-1].upper() if mime else ""),
                "mime": mime, "created_at": _now(), "favourite": False, "uses": 0}
        stored = _read(client_id)
        stored.append(item)
        _write(client_id, stored)
        return item
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the piece was not added to the library ({type(e).__name__})")
        return {}


def find(client_id: int, shelf: str, brief: str = "", *, seconds=None, text: str = "", voice_id: str = "") -> dict:
    """An item that already fits, or {}. Never raises: an unreadable library means "nothing found", and the piece is
    then made as before."""
    try:
        found = []
        for item in _read(client_id):
            if item.get("shelf") != shelf:
                continue
            if shelf == "voice":
                if text and _same_words(item.get("text"), text) and (not voice_id or item.get("voice_id") == voice_id):
                    found.append((1.0, item))
            elif shelf in ("music", "sound"):
                score = overlap(item.get("brief"), brief)
                long_enough = not seconds or not item.get("seconds") or item["seconds"] >= seconds * MUSIC_MIN_SHARE
                if score >= MUSIC_MATCH and long_enough:
                    found.append((score, item))
        found.sort(key=lambda s: (-s[0], not s[1].get("favourite"), -int(s[1].get("uses") or 0)))
        return found[0][1] if found else {}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: library not read ({type(e).__name__})")
        return {}


def _who(name: str) -> str:
    return " ".join(str(name or "").split()).casefold()


def find_character(client_id: int, character: str) -> dict:
    """The voice this character already has - ITS identity, like a face's Element: once designed, always reused.
    {} = none yet. Never raises."""
    try:
        who = _who(character)
        if not who:
            return {}
        found = [i for i in _read(client_id) if i.get("shelf") == "voice" and i.get("voice_id")
                 and _who(i.get("character")) == who and i.get("designed")]
        found.sort(key=lambda i: (not i.get("favourite"), i.get("created_at") or ""))
        return found[0] if found else {}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: library not read ({type(e).__name__})")
        return {}


def mark_designed(client_id: int, item_id: str):
    stored = _read(client_id)
    for item in stored:
        if item.get("id") == item_id:
            item["designed"] = True
    _write(client_id, stored)


def used(client_id: int, item_id: str) -> dict:
    """The item was picked again: counted. Never raises."""
    try:
        stored = _read(client_id)
        item = next((i for i in stored if i.get("id") == item_id), None)
        if not item:
            return {}
        item["uses"] = int(item.get("uses") or 0) + 1
        item["last_used"] = _now()
        _write(client_id, stored)
        return item
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: use not counted ({type(e).__name__})")
        return get(client_id, item_id)


def reused(item: dict, kind: str) -> dict:
    """What production returns for a piece picked again: the same file, nothing charged, and that it was reused."""
    return {"success": True, "kind": kind, "file_id": item.get("file_id"), "link": item.get("link", ""),
            "seconds": item.get("seconds"), "reused": True, "library_id": item.get("id"),
            "library_name": item.get("name"), "price_measured": False, "credits": 0}


class LibraryError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def rename(client_id: int, item_id: str, name: str) -> dict:
    name = " ".join(str(name or "").split())[:NAME_MAX]
    if not name:
        raise LibraryError("empty_name")
    stored = _read(client_id)
    item = next((i for i in stored if i.get("id") == item_id), None)
    if not item:
        raise LibraryError("not_found")
    item["name"] = name
    _write(client_id, stored)
    return public(item)


def favourite(client_id: int, item_id: str, on: bool) -> dict:
    stored = _read(client_id)
    item = next((i for i in stored if i.get("id") == item_id), None)
    if not item:
        raise LibraryError("not_found")
    item["favourite"] = bool(on)
    _write(client_id, stored)
    return public(item)


PUBLIC = ("id", "shelf", "file_id", "name", "made_for", "seconds", "format", "created_at", "favourite", "uses",
          "character", "loop")


def public(item: dict) -> dict:
    """What the client's page shows: no description sent to a vendor, no voice id."""
    return {k: item.get(k) for k in PUBLIC}


def view(client_id: int) -> dict:
    """The page's three shelves, favourites first then newest."""
    shelves = {s: [] for s in SHELVES}
    for item in items(client_id):
        if item.get("shelf") in shelves:
            shelves[item["shelf"]].append(public(item))
    for s in SHELVES:
        shelves[s].sort(key=lambda i: not i.get("favourite"))
    return {"shelves": shelves, "count": sum(len(v) for v in shelves.values())}


def prompt_block(client_id: int) -> dict:
    """Lior's chat: what is on the shelves, so he offers it again before anything new."""
    out = {s: [] for s in SHELVES}
    for item in items(client_id)[:60]:
        if item.get("shelf") in out:
            out[item["shelf"]].append({"library_id": item["id"], "name": item.get("name"),
                                       "character": item.get("character") or None,
                                       "made_for": item.get("made_for"), "seconds": item.get("seconds"),
                                       "favourite": bool(item.get("favourite")), "uses": item.get("uses") or 0})
    return out


RULE = """
THE CLIENT'S MEDIA LIBRARY ('media_library': music, voice, sound - 2026-12-07). The point is reuse. Before you make
music, a sound or a voice, look there. A CHARACTER HAS ONE VOICE: when a character on the voice shelf already has
one, it always speaks in it; a character without one gets a voice designed for it once, from how you describe it. when something fits what is asked, USE IT (pass its library_id in the request) and say
so plainly ("I used the track we made for the launch video, so your videos keep one sound"). Make a new one only when
nothing fits or the client asks for something new (then pass new: true). Every new piece is put on the shelf for you,
named in plain words - never ask the client to save, name or organise anything; he may rename an item or mark a
favourite himself. Reusing costs the client nothing: the package limits new production, not reuse. A favourite is the
client's choice - prefer it."""
