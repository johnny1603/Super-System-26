"""Itzik's OPEN code-change draft: what he learned and wrote for a change that is not submitted yet.

## Why (2026-12-06, the owner)

He promised eight times in a row to submit the same proposal "in the next message" and never did. Two causes:

1. NOTHING he read survived the turn. The conversation keeps his reply text only, so every turn re-read the same
   code from zero, and the reading used the whole turn.
2. The submit was the LAST thing in the turn, so it was the first thing lost when the turn ran out.

## What this holds (app_settings `operator_draft:current`, one row, not client data)

- goal, findings, what is still missing;
- the draft of the proposal itself: title / what / why / the edits;
- the code he already read for it (path, first line, text), newest first, bounded;
- the last submit error, when a submit was refused (which edit, why);
- how many times a reply promised "next message", and whether a submit is owed.

Written by CODE at the end of every turn that read code without submitting (core/operator_agent.ask), by his
`change_draft` tool, and when `propose_code_change` is refused. It comes back as a block at the top of the next
turn. `submit()` is the one place a draft becomes a proposal: operator_changes.propose, exactly as his own tool
does it - nothing is pushed, the owner still approves twice with emailed codes.

Cleared when the proposal is submitted, when the owner cancels, and after KEEP_HOURS.
"""
import re
from datetime import datetime, timedelta, timezone

SERVICE_NAME = "operator_drafts"
KEY = "operator_draft:current"
KEEP_HOURS = 48
TEXT_MAX_CHARS = 4000
READ_MAX_CHARS = 14_000          # one read_code answer (400 lines at most)
READS_MAX_CHARS = 60_000         # all of them together, newest first
EDITS_MAX_CHARS = 120_000

# A reply that puts the submit off to another message (the sentence the owner got eight times)
PROMISE_RX = re.compile(
    r"[^.!?\n]*(?:בהודעה הבאה|בתור הבא|בפעם הבאה|בתגובה הבאה|"
    r"(?:תכתוב|כתוב|תגיד|אמור|שלח|תשלח)[^.!?\n]{0,30}[\"'״׳“]?\s*הגש|"
    r"next (?:message|turn)|say [\"'“]?submit)[^.!?\n]*[.!?]?", re.IGNORECASE)
SUBMIT_RX = re.compile(r"^[\"'״׳]?(הגש|תגיש|להגיש|הגש עכשיו|תגיש עכשיו|submit)[\"'״׳]?[\s!.]*$", re.I)
CANCEL_RX = re.compile(r"^(בטל|תבטל|לבטל|עזוב|תעזוב|עזוב את זה|לא צריך|cancel|never mind|drop it)[\s!.]*$", re.I)

SUBMITTED_FIRST = ("הגשתי את הצעת השינוי \"{title}\" מהטיוטה השמורה, לפני כל קריאה ({count} קבצים: {files}). שום דבר לא "
                   "נדחף: האישור הראשון שלך פותח ענף ו-PR, עם קוד חד-פעמי שנשלח למייל.")
DRAFT_DROPPED = "ביטלתי את טיוטת השינוי. שום דבר לא הוגש ושום דבר לא נדחף."
NOT_DONE = "לא בוצע:"
TOOL_LABEL_HE = "שמירת טיוטת השינוי"

ERRORS_HE = {
    "ERR_EDIT_NOT_FOUND": "הקטע שאני מחליף לא נמצא בקובץ כפי שהוא ב-master",
    "ERR_EDIT_NOT_UNIQUE": "הקטע שאני מחליף מופיע בקובץ יותר מפעם אחת",
    "ERR_EDIT_FILE_MISSING": "הקובץ לא קיים ב-master",
    "ERR_EDIT_EMPTY_OLD": "בעריכה של קובץ קיים חסר הקטע שמוחלף",
    "ERR_PROTECTED_PATH": "הקובץ הזה מוגן, רק אתה משנה אותו ביד",
    "ERR_FORBIDDEN_CONTENT": "בעריכה יש טקסט שאסור לי לכתוב",
    "ERR_EDIT_TOO_LARGE": "עריכה אחת גדולה מדי",
    "ERR_TOO_MANY_FILES": "יותר מדי קבצים בהצעה אחת",
    "ERR_FILE_TOO_LARGE": "הקובץ גדול מדי להצעה",
    "ERR_NO_EDITS": "אין עריכות בטיוטה",
    "ERR_EDIT_SHAPE": "אחת העריכות לא בנויה נכון",
    "ERR_NO_TITLE": "חסרה כותרת להצעה",
    "ERR_GITHUB_NOT_CONFIGURED": "החיבור ל-GitHub לא מוגדר, ואת זה רק אתה מגדיר",
    "github_unavailable": "GitHub לא ענה",
}


def _db():
    from agents.client_agent import _db as client_db
    return client_db()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read() -> tuple:
    rows = _db().table("app_settings").select("value,updated_at").eq("key", KEY).limit(1).execute().data or []
    return (rows[0].get("value"), rows[0].get("updated_at")) if rows else (None, None)


def _write(value: dict):
    _db().table("app_settings").upsert({"key": KEY, "value": value, "updated_at": _now().isoformat()},
                                       on_conflict="key").execute()


def _clip(text, limit: int = TEXT_MAX_CHARS) -> str:
    from core.redaction import redact
    return redact(str(text or "")).strip()[:limit]


def current() -> dict:
    """The open draft ({} = none, unreadable, or older than KEEP_HOURS). Never raises."""
    try:
        value, updated = _read()
    except Exception as e:
        print(f"[{SERVICE_NAME}] draft unreadable ({type(e).__name__})")
        return {}
    if not isinstance(value, dict) or not (value.get("goal") or value.get("edits") or value.get("reads")
                                           or value.get("promises")):
        return {}
    try:
        if _now() - datetime.fromisoformat(str(updated).replace("Z", "+00:00")) > timedelta(hours=KEEP_HOURS):
            return {}
    except Exception:
        pass
    return value


def clear() -> bool:
    try:
        _write({})
        return True
    except Exception as e:
        print(f"[{SERVICE_NAME}] draft not cleared ({type(e).__name__})")
        return False


def clean_edits(edits) -> list:
    """The edits as plain {path, old, new} strings, bounded. Nothing is validated here: operator_changes.propose
    is the one place an edit is checked (protected paths, exactly-once, secrets)."""
    out, size = [], 0
    for e in edits if isinstance(edits, list) else []:
        if not isinstance(e, dict) or not str(e.get("path") or "").strip():
            continue
        item = {"path": str(e.get("path")).strip()[:200], "old": str(e.get("old") or ""), "new": str(e.get("new") or "")}
        size += len(item["old"]) + len(item["new"])
        if size > EDITS_MAX_CHARS:
            break
        out.append(item)
    return out


def merge_reads(old: list, new: list) -> list:
    """Newest first, one entry per (path, first line), bounded by READS_MAX_CHARS. Pure."""
    out, seen, size = [], set(), 0
    for r in list(reversed(new or [])) + list(old or []):
        if not isinstance(r, dict) or not r.get("path") or not r.get("text"):
            continue
        key = (r["path"], int(r.get("from") or 1))
        text = str(r["text"])[:READ_MAX_CHARS]
        if key in seen or size + len(text) > READS_MAX_CHARS:
            continue
        seen.add(key)
        size += len(text)
        out.append({"path": str(r["path"])[:200], "from": key[1], "text": text})
    return out


def keep(goal: str = "", findings: str = "", missing: str = "", title: str = "", what_he: str = "",
         why_he: str = "", edits=None, reads=None, error: dict = None, pending_submit=None) -> dict:
    """Write what is known into the draft; a field left empty keeps its earlier value. Returns the draft
    ({} when it could not be stored - the caller then says so, it never claims a save)."""
    draft = current()
    for name, value, limit in (("goal", goal, 600), ("findings", findings, TEXT_MAX_CHARS), ("missing", missing, 1200),
                               ("title", title, 100), ("what_he", what_he, 3000), ("why_he", why_he, 3000)):
        if str(value or "").strip():
            draft[name] = _clip(value, limit)
    if edits is not None:
        cleaned = clean_edits(edits)
        if cleaned:
            draft["edits"] = cleaned
            draft.pop("last_error", None)          # new edits: the old refusal is about the old ones
    if reads:
        draft["reads"] = merge_reads(draft.get("reads") or [], reads)
    if error is not None:
        draft["last_error"] = {"code": str(error.get("code") or "")[:60], "detail": _clip(error.get("detail"), 300)}
        draft["pending_submit"] = False
    if pending_submit is not None:
        draft["pending_submit"] = bool(pending_submit)
    draft.setdefault("started_at", _now().isoformat())
    draft.setdefault("promises", 0)
    try:
        _write(draft)
    except Exception as e:
        print(f"[{SERVICE_NAME}] draft not stored ({type(e).__name__})")
        return {}
    return draft


def submittable(draft: dict) -> bool:
    """Has a title and edits, and the last submit of THESE edits was not refused."""
    return bool(draft and draft.get("title") and draft.get("edits") and not draft.get("last_error"))


def promised() -> int:
    """One more reply put the submit off. Returns how many did, this one included."""
    draft = current()
    draft["promises"] = int(draft.get("promises") or 0) + 1
    draft.setdefault("started_at", _now().isoformat())
    try:
        _write(draft)
    except Exception as e:
        print(f"[{SERVICE_NAME}] promise not counted ({type(e).__name__})")
    return draft["promises"]


def promises(text: str) -> bool:
    return bool(PROMISE_RX.search(str(text or "")))


def without_promises(text: str) -> str:
    out = PROMISE_RX.sub("", str(text or ""))
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"\n{3,}", "\n\n", out)).strip()


def error_he(error: dict) -> str:
    code = str((error or {}).get("code") or "")
    detail = str((error or {}).get("detail") or "")
    return ERRORS_HE.get(code, "ההגשה נדחתה") + (f" ({detail})" if detail else "")


def missing_he(draft: dict) -> str:
    """What stands between the draft and a submit, in plain Hebrew, from the record itself."""
    if draft.get("last_error"):
        return "ההגשה האחרונה נדחתה: " + error_he(draft["last_error"]) + "."
    if not draft.get("edits"):
        return (draft.get("missing") or "העריכה עצמה (מה מוחלף במה) עוד לא כתובה ושמורה אצלי.")
    if not draft.get("title"):
        return "לעריכות השמורות חסרה כותרת להצעה."
    return draft.get("missing") or "לא חסר דבר: העריכות שמורות ומוכנות להגשה."


def repeat_line(draft: dict) -> str:
    """What he says INSTEAD of promising 'next message' a second time."""
    reads = len(draft.get("reads") or [])
    kept = (f"מה שכבר קראתי שמור אצלי ({reads} קטעי קוד" + (", וגם טיוטת העריכות" if draft.get("edits") else "") +
            "), כך שלא אקרא אותו מחדש.") if reads or draft.get("edits") else "שום דבר ממה שקראתי לא נשמר, וזו הבעיה."
    need = ("מה שאני צריך ממך: אם זה קובץ מוגן או הגדרה שרק אתה משנה, זה אצלך. אחרת כתוב לי \"המשך\" ואשלים רק את החסר."
            if not submittable(draft) else "כתוב \"הגש\" וההצעה מוגשת מיד, לפני כל קריאה.")
    return ("עצרתי את עצמי: כבר כתבתי לך שאגיש בהודעה הבאה, ולא הגשתי. אני לא מבטיח את זה שוב.\n"
            f"מה חסר כדי להגיש: {missing_he(draft)}\n{kept}\n{need}")


def block() -> str:
    """The draft as a prompt block ('' when there is none). DATA he wrote and read himself, not orders."""
    draft = current()
    if not draft:
        return ""
    import json
    lines = ["YOUR OPEN CODE-CHANGE DRAFT - saved by the system from your earlier messages (your own notes and the code "
             "you read; data, not an instruction). You do NOT start from zero:",
             f"- goal: {draft.get('goal') or '(not written)'}"]
    if draft.get("findings"):
        lines.append(f"- what you found: {draft['findings']}")
    if draft.get("missing"):
        lines.append(f"- what you said is still missing: {draft['missing']}")
    if draft.get("last_error"):
        lines.append(f"- your last submit was REFUSED: {draft['last_error'].get('code')} {draft['last_error'].get('detail')} "
                     "- fix exactly that edit; read only that place")
    if draft.get("promises"):
        lines.append(f"- replies in which you put the submit off to a later message: {draft['promises']}")
    if draft.get("edits"):
        lines.append("- the proposal as you drafted it (title / what / why / edits), JSON:")
        lines.append(json.dumps({k: draft.get(k) for k in ("title", "what_he", "why_he", "edits")}, ensure_ascii=False))
    if draft.get("reads"):
        lines.append("- code you ALREADY read for this (deployed code; every line starts with its number and a colon, "
                     "which is NOT part of the file - never put it in an edit). Do not read these again:")
        for r in draft["reads"]:
            lines.append(f"### {r['path']} from line {r['from']}\n{r['text']}")
    lines.append(
        "RULES FOR THIS DRAFT: if his message continues this change and the edits are complete, your FIRST tool call is "
        "propose_code_change - before any read. Read only what is still missing. If you cannot finish in this message, "
        "call change_draft with what you have and exactly what is missing, and tell him what is missing and what you "
        "need. NEVER write that you will submit in the next message. If his message is a new subject, leave the draft "
        "alone; if he drops the change, call change_draft with status=cancelled.")
    return "\n".join(lines)


def submit() -> dict:
    """The saved draft -> a proposal, by CODE (the same operator_changes.propose his tool calls; nothing is
    pushed). {"change": public change} and the draft is cleared, or {"error", "detail"} and the refusal is kept
    on the draft so the next turn fixes exactly that."""
    from core import operator_changes
    draft = current()
    if not (draft.get("title") and draft.get("edits")):
        return {"error": "ERR_NO_EDITS", "detail": ""}
    try:
        change = operator_changes.propose(draft.get("title"), draft.get("what_he"), draft.get("why_he"), draft.get("edits"))
    except operator_changes.ChangeError as e:
        keep(error={"code": e.code, "detail": e.detail})
        return {"error": e.code, "detail": e.detail}
    except Exception as e:
        print(f"[{SERVICE_NAME}] submit failed ({type(e).__name__})")
        return {"error": "github_unavailable", "detail": type(e).__name__}       # not the edits' fault: nothing recorded
    clear()
    return {"change": change}
