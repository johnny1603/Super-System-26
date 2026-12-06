from datetime import datetime
import json
import os

from core import local_data

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# core/local_data: <repo>/data in a running instance, a temp folder under a test —
# a test run never writes into the real alert history
ALERT_HISTORY_PATH = local_data.path("alert_history.json")

# Created lazily - no DB client at import time
_db_instance = None


def _db():
    global _db_instance
    if _db_instance is None:
        from supabase import create_client
        _db_instance = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    return _db_instance


def _append_alert_history(entry: dict):
    os.makedirs(os.path.dirname(ALERT_HISTORY_PATH), exist_ok=True)
    try:
        with open(ALERT_HISTORY_PATH, "r", encoding="utf-8") as f:
            history = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        history = []
    history.append(entry)
    with open(ALERT_HISTORY_PATH, "w", encoding="utf-8") as f:
        json.dump(history[-500:], f, ensure_ascii=False, indent=2)


def _persist_alert(label: str, issues: list):
    """Durable copy in Supabase - the local file is wiped on every deploy, and
    the admin dashboard reads alert history from here. alert() is called from
    error paths, so a DB failure must never raise out of this function."""
    try:
        # One OPEN alert per key (core/alert_hygiene): the same problem
        # reported again while its alert is still open is not stored twice
        try:
            from core.alert_hygiene import open_duplicate
            duplicate = open_duplicate(_db(), label, issues)
        except Exception:
            duplicate = None
        if duplicate:
            print(f"[master_agent] alert already open (id {duplicate}) - not stored again")
            return
        _db().table("alerts").insert({
            "source": label,
            "issues": issues,
            "status": "open",
        }).execute()
    except Exception as e:
        print(f"[master_agent] could not persist alert to Supabase (non-fatal): {e}")


def alert(label: str, issues: list):
    # Every alert path ends here: likely secrets are [REDACTED] before the
    # log, the local history file and the alerts table (core/redaction)
    from core.redaction import redact
    issues = [redact(str(i)) for i in (issues or [])]
    ts = datetime.now().isoformat()
    print(f"[{ts}] ALERT [{label}] NOT APPROVED")
    for issue in issues:
        print(f"  - {issue}")
    # Local file kept for monitor_agent's deep scan; Supabase is the durable copy
    _append_alert_history({"ts": ts, "source": "review", "label": label, "issues": issues})
    _persist_alert(label, issues)
    # An alert raised HERE directly (not through agent_base.agent_alert) used to reach no bucket of the operator's
    # at all. It goes to him as unclassified (core/technical_escalation.direct): capped, counted, never raises.
    try:
        from core import technical_escalation
        technical_escalation.direct(label, issues)
    except Exception:
        pass
