"""The account manager is reachable ON the report (the owner, 2026-12-07).

A report opens inside the dashboard (the page's report viewer), and one button above it opens the manager's own
chat window next to it. While the report is open, every message the client sends carries which report he is looking
at (`viewing`), and the manager's turn is told so - with that report's stored data - so he answers about what the
client actually has in front of him.

- The report itself stays a sandboxed page with no script: nothing in it talks to anyone. The chat is the dashboard's.
- `viewing` comes from the browser, so it is only ever one of KINDS and it selects nothing but which of the CLIENT'S
  OWN stored reports (the session's client) is handed to the model. It grants nothing and starts nothing.
- One conversation, one record: it is the manager's ordinary thread.
"""
import contextvars

KINDS = {"seo_report": "the organic report (where the site stands on Google and the plan of action)",
         "seo_audit": "the full SEO audit of the site"}

NOTE = ("THE CLIENT HAS THIS REPORT OPEN ON THE SCREEN RIGHT NOW, beside this chat: {what}. He is asking about what he is "
        "looking at. Answer from `report_on_screen` and from the rest of your data, in plain words, the way you would "
        "explain a page to someone sitting next to you. When he points at something you cannot find in your data, say "
        "so and ask him to quote the line. Never tell him to go and open the report: it is open.")

_now = contextvars.ContextVar("uallak_report_viewing", default="")


def set_viewing(kind) -> str:
    """Called once at the start of a client's chat turn. Anything that is not a known report is nothing."""
    kind = str(kind or "").strip()
    kind = kind if kind in KINDS else ""
    _now.set(kind)
    return kind


def current() -> str:
    return _now.get()


def _block(client_id: int, kind: str) -> dict:
    if kind == "seo_audit":
        from core import seo_audit
        return seo_audit.prompt_block(client_id) or {}
    from core import seo_report
    return seo_report.prompt_block(client_id) or {}


def for_model(client_id: int) -> dict:
    """{} unless the client is looking at a report. Never raises."""
    kind = _now.get()
    if not kind:
        return {}
    out = {"client_is_viewing": {"report": kind, "note": NOTE.format(what=KINDS[kind])}}
    try:
        block = _block(int(client_id), kind)
        if block:
            out["report_on_screen"] = block
    except Exception as e:
        print(f"[report_viewing] client {client_id}: the open report's data was not read ({type(e).__name__})")
    return out
