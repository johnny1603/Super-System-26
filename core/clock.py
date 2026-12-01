"""ONE CLOCK RULE (2026-12-02, docs/CLOCK.md).

יואב answered the owner "18:14". It was UTC, with nothing saying so: 20:14 in
Israel, 01:14 where the owner was sitting. Elsewhere the dashboard said
"(Pacific)" and "(server clock)" and localised other values silently. The
inconsistency is the bug, not UTC.

    STORED      every time is UTC.
    SHOWN       every time names its zone. Never a bare hour.
    THE CLIENT  reads the client's own zone (clients.timezone, default
                Asia/Jerusalem).
    THE ADMIN   reads Israel time AND UTC, both labelled.
    AN AGENT    is handed times already in the client's zone, with the zone's
                offset written on them, and its reply never leaves a bare hour.

This module is the one place a stored time becomes text on the server side
(the browser's is dashboard/assets/chat-time.js, same rule, same default zone).

- `stamp(value, lang, zone)`   "02/12/2026 20:14 (שעון ישראל)"
- `admin_stamp(value)`         "02/12/2026 20:14 (Israel time) · 2026-12-02 18:14 UTC"
- `localize(value, zone)`      the same instant as ISO text in the zone, offset included
- `localize_tree(node, zone)`  every ISO timestamp inside an agent's data, localised
- `block(zone)`                `clock` in an agent's data: the zone, now, and the rule
- `label_bare_times(text, lang, zone)`  a reply's bare "18:14" gains the zone's name

A value without an offset is UTC (the storage rule). A machine without the
zone database cannot convert: it shows UTC and SAYS UTC — a labelled UTC time
is right, an hour in a guessed zone is not.
"""
import re
from datetime import datetime, timezone

SERVICE_NAME = "clock"
DEFAULT_ZONE = "Asia/Jerusalem"
LANGS = ("he", "en", "fr", "ar", "ru")


def _five(he, en, fr, ar, ru):
    return {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru}


ZONE_LABEL = {
    "Asia/Jerusalem": _five("שעון ישראל", "Israel time", "heure d'Israël", "بتوقيت إسرائيل", "по израильскому времени"),
    "UTC": _five("UTC", "UTC", "UTC", "UTC", "UTC"),
}
OTHER_ZONE = _five("שעון {zone}", "{zone} time", "heure de {zone}", "بتوقيت {zone}", "время {zone}")

PROMPT_RULE = """

TIMES — ONE CLOCK RULE. "clock" in your data names the client's time zone and what time it is there now.
Every timestamp in your data was converted to that zone before you read it (its offset is written on it).
Whenever you write an hour, write it in that zone and name the zone in the same breath ("20:14 שעון
ישראל"): never a bare hour, never UTC, never "server time". A date alone needs no zone."""

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")
# an hour in running text: 9:05, 18:14, 18:14:07 — not part of a longer number, a ratio (16:9) or an ISO timestamp
_BARE = re.compile(r"(?<![\d:T/.+])((?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?)(?![\d:])")
_ZONE_NEAR = re.compile(r"שעון|UTC|GMT|\btime\b|heure d|بتوقيت|времени|время", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?؟\n]")
_RANGE_NEXT = re.compile(r"^\s*(?:-|–|—|עד|to|à|إلى|до)\s*(?:[01]?\d|2[0-3]):[0-5]\d")
_LENGTH_BEFORE = re.compile(r"(?:באורך|אורך|משך|length|duration|lasts|durée|مدة|длительност\w*)\s*(?:של\s*|of\s*|de\s*)?$", re.IGNORECASE)
_LENGTH_AFTER = re.compile(r"\s*(?:דקות|שניות|דק'|min\b|minutes?\b|sec\b|seconds?\b|secondes?\b|دقائق|ثوان|минут|секунд)", re.IGNORECASE)
NEAR_CHARS = 28


def _zone(name: str):
    """The zone, or None when this machine has no zone database (or the name
    is not a zone): the caller then shows UTC and says so."""
    if name == "UTC":
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return None


def zone_of(client: dict = None) -> str:
    """The client's zone name: their setting, else Israel."""
    name = str((client or {}).get("timezone") or "").strip()
    return name if name and _zone(name) is not None else DEFAULT_ZONE


def parse(value):
    """A datetime with a zone, or None. A value without an offset is UTC."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not _ISO.match(value.strip()):
        return None
    text = value.strip().replace(" ", "T").replace("Z", "+00:00")
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def in_zone(value, zone: str = DEFAULT_ZONE) -> tuple:
    """(the moment in the zone, the zone name really used) — ("UTC" when the
    zone could not be loaded) — or (None, "")."""
    moment = parse(value)
    if moment is None:
        return None, ""
    tz = _zone(zone)
    if tz is None:
        return moment.astimezone(timezone.utc), "UTC"
    return moment.astimezone(tz), zone


def label(zone: str, lang: str = "he") -> str:
    table = ZONE_LABEL.get(zone)
    if table:
        return table.get(lang) or table["en"]
    return (OTHER_ZONE.get(lang) or OTHER_ZONE["en"]).format(zone=zone.split("/")[-1].replace("_", " "))


def stamp(value, lang: str = "he", zone: str = DEFAULT_ZONE, seconds: bool = False) -> str:
    """dd/mm/yyyy HH:MM (zone label) — what a person reads. "" when the value
    is not a time."""
    local, used = in_zone(value, zone)
    if local is None:
        return ""
    sep = "." if lang == "ru" else "/"
    clock = local.strftime("%H:%M:%S" if seconds else "%H:%M")
    return f"{local.day:02d}{sep}{local.month:02d}{sep}{local.year} {clock} ({label(used, lang)})"


def admin_stamp(value) -> str:
    """Israel time AND UTC, both labelled — the admin's view."""
    moment = parse(value)
    if moment is None:
        return ""
    utc = moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    local, used = in_zone(moment, DEFAULT_ZONE)
    return utc if used == "UTC" else f"{local.strftime('%d/%m/%Y %H:%M')} ({label(used, 'en')}) · {utc}"


def localize(value, zone: str = DEFAULT_ZONE) -> str:
    """The same instant as ISO text in the zone, offset included
    ("2026-12-02T20:14:00+02:00"): still machine-readable, and the hour a
    reader sees is the client's. The value itself when it is not a time."""
    local, _ = in_zone(value, zone)
    return local.isoformat(timespec="seconds") if local is not None else value


def localize_tree(node, zone: str = DEFAULT_ZONE):
    """A copy of an agent's data in which every ISO timestamp is in the zone.
    Dates without an hour, numbers and ordinary text are untouched."""
    if isinstance(node, dict):
        return {k: localize_tree(v, zone) for k, v in node.items()}
    if isinstance(node, (list, tuple)):
        return [localize_tree(v, zone) for v in node]
    if isinstance(node, datetime):
        return localize(node, zone)
    if isinstance(node, str) and 16 <= len(node) <= 35 and _ISO.match(node):
        return localize(node, zone)
    return node


def block(zone: str = DEFAULT_ZONE, now: datetime = None) -> dict:
    """`clock` in an agent's data."""
    now = now or datetime.now(timezone.utc)
    local, used = in_zone(now, zone)
    return {"zone": used, "zone_label_he": label(used, "he"), "now": local.isoformat(timespec="minutes"),
            "rule": "Every timestamp in this data is in this zone. Write hours in it and name it. Never a bare hour."}


def label_bare_times(text: str, lang: str = "he", zone: str = DEFAULT_ZONE) -> tuple:
    """(text, labelled): an hour written with no zone beside it gains the
    zone's label. Valid because the agent only ever read times in that zone
    (`localize_tree`). The first hour of a range ("9:00-18:00") is left for
    the label after its second. Links and code are left alone."""
    if not text:
        return text, 0
    used = zone if _zone(zone) is not None else "UTC"
    name = label(used, lang)
    count = 0

    def fix(match):
        nonlocal count
        whole = match.string
        before = whole[max(0, match.start() - NEAR_CHARS):match.start()]
        after = _SENTENCE_END.split(whole[match.end():match.end() + NEAR_CHARS])[0]      # the zone must be in the same sentence
        if _RANGE_NEXT.match(after) or _ZONE_NEAR.search(after) or _ZONE_NEAR.search(before.split("\n")[-1][-12:]):
            return match.group(0)
        if _LENGTH_BEFORE.search(before) or _LENGTH_AFTER.match(after):
            return match.group(0)                      # a length ("1:30 דקות"), not an hour of the day
        token_start = max(whole.rfind(" ", 0, match.start()), whole.rfind("\n", 0, match.start())) + 1
        if "://" in whole[token_start:match.start()] or "`" in whole[token_start:match.start()]:
            return match.group(0)                      # inside a link or code
        count += 1
        return f"{match.group(0)} ({name})"
    out = _BARE.sub(fix, text)
    return (out, count) if count else (text, 0)
