"""Tier 3 of the operator (docs/OPERATOR.md): CODE AND DEPLOY, never automatic.

The lifecycle of one change, each arrow a separate owner approval:

  proposed ──(approve + emailed code)──▶ pr_open ──(approve + NEW code)──▶ deploying ──▶ deployed | deploy_failed

(2026-12-08) closed = withdrawn (close_change) or abandoned (close_abandoned); deploy_held = merged, deploy NOT
started (master moved during an automatic merge, or the PR was merged by hand): like deploy_failed it is on master
and not running, and the next deploy carries it - the sweep tells the owner and settles it once a deploy runs it.
The operator/<id> branch is deleted once its PR is merged or closed.

- propose(): the agent's edits are applied IN CODE to the current master
  text (each `old` must occur exactly once), checked against PROTECTED, and
  turned into a unified diff. Nothing is written anywhere but our own row.
- open_pr(): gate code for ("open_pr", change id) → re-applies the edits to
  master as it is NOW (refuses if master moved under them) → ONE commit on a
  new operator/<id> branch → pull request. Never master.
- merge_and_deploy(): gate code for ("merge_deploy", "<id>:<PR head sha>") →
  the PR must still be open, still at that exact head, and its tests not
  failed/pending → squash-merge bound to that SHA → the deploy workflow for
  the merge commit (which re-checks it is on master and re-runs the tests).

What the operator may never touch (PROTECTED): the CI/deploy workflows, the
gate and this lifecycle, sessions, the secrets vault, the keys registry,
env/secret files — and no edit may contain SECRETS_ENCRYPTION_KEY or
anything that looks like a secret value. Those changes are the owner's own,
made the normal way.

State: one app_settings row per change (`operator_change:<id>`). Every step
is audited (core/operator_actions.audit) before it has any outside effect.
"""
import difflib
import re
import secrets
from datetime import datetime, timedelta, timezone

SERVICE_NAME = "operator_changes"
PREFIX = "operator_change:"
MAX_FILES = 8
MAX_FILE_CHARS = 400_000
MAX_EDIT_CHARS = 30_000
DIFF_MAX_CHARS = 60_000

PROTECTED_PREFIXES = (".github/", ".git/", "migrations/")
PROTECTED_FILES = {
    "core/operator_gate.py", "core/operator_changes.py", "core/operator_github.py", "core/operator_actions.py",
    "core/operator_agent.py", "core/operator_drafts.py", "core/operator_outcome.py", "core/operator_flags.py", "core/cloud_ops.py", "core/email_service.py",
    "core/session.py", "core/secrets_vault.py", "agents/keys_agent.py", "config/secrets.py",
    "Dockerfile", ".dockerignore", ".gitignore", "requirements.txt",
    "scripts/setup_operator.sh", "scripts/run_tests.py",
}
_PROTECTED_NAME = re.compile(r"(^|/)\.env|\.(pem|key|p12|pfx)$|secret|credential|service[-_]?account", re.I)
FORBIDDEN_TEXT = ("SECRETS_ENCRYPTION_KEY",)
_PATH = re.compile(r"^[A-Za-z0-9_\-./]{1,200}$")


class ChangeError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def _db():
    from agents.client_agent import _db as client_db
    return client_db()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ─── What may be changed ─────────────────────────────────────────────────────

def protected_reason(path: str) -> str:
    """"" when the operator may edit `path`, else why not."""
    if not _PATH.match(path or "") or path.startswith("/") or ".." in path.split("/") or "//" in path:
        return "bad_path"
    if path.startswith(PROTECTED_PREFIXES):
        return "protected_area"
    if path in PROTECTED_FILES:
        return "protected_file"
    if _PROTECTED_NAME.search(path):
        return "secret_like_path"
    return ""


def text_reason(text: str) -> str:
    from core.redaction import looks_like_secret
    for word in FORBIDDEN_TEXT:
        if word in text:
            return "mentions_" + word.lower()
    for line in text.splitlines():
        if looks_like_secret(line):
            return "secret_like_value"
    return ""


def apply_edits(originals: dict, edits: list) -> dict:
    """{path: new text}. originals: {path: current text or None (missing)}.
    An edit {path, old, new}: `old` must occur EXACTLY once; old == "" on a
    missing file creates it."""
    out = dict(originals)
    for i, e in enumerate(edits):
        path, old, new = e["path"], e["old"], e["new"]
        current = out.get(path)
        if current is None:
            if old:
                raise ChangeError("ERR_EDIT_FILE_MISSING", path)
            out[path] = new
            continue
        if not old:
            raise ChangeError("ERR_EDIT_EMPTY_OLD", path)
        count = current.count(old)
        if count != 1:
            raise ChangeError("ERR_EDIT_NOT_UNIQUE" if count else "ERR_EDIT_NOT_FOUND", f"{path} (edit {i + 1})")
        out[path] = current.replace(old, new, 1)
    return out


def validate_edits(edits) -> list:
    if not isinstance(edits, list) or not edits:
        raise ChangeError("ERR_NO_EDITS")
    clean, files = [], set()
    for e in edits:
        if not isinstance(e, dict):
            raise ChangeError("ERR_EDIT_SHAPE")
        path = str(e.get("path") or "").strip()
        old, new = str(e.get("old") or ""), str(e.get("new") or "")
        reason = protected_reason(path)
        if reason:
            raise ChangeError("ERR_PROTECTED_PATH", f"{path}: {reason}")
        if len(old) > MAX_EDIT_CHARS or len(new) > MAX_EDIT_CHARS:
            raise ChangeError("ERR_EDIT_TOO_LARGE", path)
        reason = text_reason(new)
        if reason:
            raise ChangeError("ERR_FORBIDDEN_CONTENT", f"{path}: {reason}")
        files.add(path)
        clean.append({"path": path, "old": old, "new": new})
    if len(files) > MAX_FILES:
        raise ChangeError("ERR_TOO_MANY_FILES")
    return clean


def unified_diff(originals: dict, updated: dict) -> str:
    chunks = []
    for path in sorted(updated):
        before = (originals.get(path) or "").splitlines(keepends=True)
        after = (updated[path] or "").splitlines(keepends=True)
        chunks.extend(difflib.unified_diff(before, after, f"a/{path}", f"b/{path}"))
    text = "".join(chunks)
    return text if len(text) <= DIFF_MAX_CHARS else text[:DIFF_MAX_CHARS] + "\n… (diff truncated — full diff in the PR)\n"


def _fetch(paths, ref: str) -> dict:
    from core import operator_github as gh
    originals = {}
    for path in sorted(set(paths)):
        text = gh.file_at(path, ref)
        if text is not None and len(text) > MAX_FILE_CHARS:
            raise ChangeError("ERR_FILE_TOO_LARGE", path)
        originals[path] = text
    return originals


# ─── Storage ─────────────────────────────────────────────────────────────────

def _save(change: dict):
    change["updated_at"] = _now()
    _db().table("app_settings").upsert({"key": PREFIX + change["id"], "value": change,
                                        "updated_at": change["updated_at"]}, on_conflict="key").execute()


def get(change_id: str) -> dict:
    if not re.fullmatch(r"[a-z0-9]{8,16}", str(change_id or "")):
        raise ChangeError("ERR_CHANGE_UNKNOWN")
    rows = (_db().table("app_settings").select("value").eq("key", PREFIX + change_id).limit(1)
            .execute().data or [])
    value = rows[0].get("value") if rows else None
    if not isinstance(value, dict):
        raise ChangeError("ERR_CHANGE_UNKNOWN")
    return value


def public(change: dict) -> dict:
    """What the page shows (the edits themselves stay server-side; the diff is the view)."""
    keys = ("id", "title", "what_he", "why_he", "status", "files", "diff", "base_sha", "branch",
            "pr_number", "pr_url", "head_sha", "merge_sha", "deploy_run", "created_at", "updated_at", "error",
            "closed_reason", "closed_from", "branch_deleted", "autonomous", "deployed_by")
    return {k: change.get(k) for k in keys}


# ─── The three steps ─────────────────────────────────────────────────────────

def propose(title: str, what_he: str, why_he: str, edits) -> dict:
    from core import operator_github as gh
    if not gh.configured():
        raise ChangeError("ERR_GITHUB_NOT_CONFIGURED")
    title = re.sub(r"[\r\n\"]", " ", str(title or "")).strip()[:100]
    if not title:
        raise ChangeError("ERR_NO_TITLE")
    edits = validate_edits(edits)
    base = gh.head_sha()
    originals = _fetch((e["path"] for e in edits), base)
    updated = apply_edits(originals, edits)
    change = {"id": secrets.token_hex(5), "title": title, "what_he": str(what_he or "")[:3000],
              "why_he": str(why_he or "")[:3000], "edits": edits, "files": sorted(updated),
              "base_sha": base, "diff": unified_diff(originals, updated), "status": "proposed",
              "created_at": _now()}
    _save(change)
    return public(change)


def code_summary(change: dict, purpose: str) -> str:
    """The sentence the approval email names (what this code approves)."""
    if purpose == "open_pr":
        return (f"פתיחת ענף ו-PR לשינוי #{change['id']} — \"{change['title']}\" "
                f"({len(change['files'])} קבצים: {', '.join(change['files'])[:300]})")
    return (f"מיזוג PR #{change.get('pr_number')} ופריסה לייצור — שינוי #{change['id']} "
            f"\"{change['title']}\" (גרסה {str(change.get('head_sha', ''))[:7]})")


def gate_subject(change: dict, purpose: str) -> str:
    if purpose == "open_pr":
        return change["id"]
    return f"{change['id']}:{change.get('head_sha', '')}"


def expected_status(purpose: str) -> str:
    return "proposed" if purpose == "open_pr" else "pr_open"


def request_code(change_id: str, purpose: str, admin_fp: str, who: str) -> dict:
    """Email the one-time code for the NEXT step of this change."""
    from core import operator_actions, operator_gate
    change = get(change_id)
    if purpose not in operator_gate.PURPOSES or change["status"] != expected_status(purpose):
        raise ChangeError("ERR_WRONG_STATE", change["status"])
    if purpose == "merge_deploy":
        # No merge code while it could not be used (2026-12-06): tests still running or failed -> no email at
        # all, so a live code never sits in the box next to a merge that is refused. Read only.
        from core import operator_github as gh
        try:
            tests = gh.checks(change["head_sha"])
        except gh.GitHubError as e:
            raise ChangeError("ERR_GITHUB_" + str(e.code), str(getattr(e, "detail", ""))[:200])
        if tests["state"] in ("failed", "pending"):
            raise ChangeError("ERR_TESTS_" + tests["state"].upper())
    summary = code_summary(change, purpose)
    if purpose == "merge_deploy":
        # The owner decides what goes up: the email names everything else this deploy would carry (2026-12-08)
        extra = undeployed(fresh=True)
        if not extra["known"] or extra["commits"]:
            summary += " — " + others_he(extra)
    operator_actions.audit(f"tier3 code requested for {purpose} change {change['id']}", who)
    return operator_gate.request_code(purpose, gate_subject(change, purpose), admin_fp, summary)


def _gate(change: dict, purpose: str, gate_id: str, code: str, admin_fp: str, who: str):
    """The second gate, checked HERE (a protected file) — not in the route,
    so no change to api_server can ever skip it."""
    from core import operator_actions, operator_gate
    if change["status"] != expected_status(purpose):
        raise ChangeError("ERR_WRONG_STATE", change["status"])
    try:
        operator_gate.verify(gate_id, code, purpose, gate_subject(change, purpose), admin_fp)
    except operator_gate.GateError as e:
        try:
            operator_actions.audit(f"tier3 {purpose} DENIED {e.code} change {change['id']}", who)
        except operator_actions.AuditUnavailable:
            pass
        raise ChangeError(e.code)


def open_pr(change_id: str, gate_id: str, code: str, admin_fp: str, who: str) -> dict:
    from core import operator_actions, operator_github as gh
    change = get(change_id)
    _gate(change, "open_pr", gate_id, code, admin_fp, who)
    base = gh.head_sha()
    originals = _fetch(change["files"], base)
    try:
        updated = apply_edits(originals, change["edits"])
    except ChangeError as e:
        raise ChangeError("ERR_MASTER_MOVED", e.detail)
    branch = f"{gh.BRANCH_PREFIX}{change['id']}"
    operator_actions.audit(f"tier3 open_pr START change {change['id']} branch {branch}", who)
    head = gh.create_branch_commit(branch, base, updated, f"איציק: {change['title']}")
    body = (f"**מה השתנה:** {change['what_he']}\n\n**למה:** {change['why_he']}\n\n"
            f"נוצר על ידי הסוכן התפעולי (שינוי #{change['id']}). מיזוג ופריסה — רק אחרי אישור נפרד "
            f"וקוד חד-פעמי במייל.")
    pr = gh.open_pr(branch, f"איציק: {change['title']}", body)
    change.update(status="pr_open", branch=branch, base_sha=base, pr_number=pr["number"], pr_url=pr["url"],
                  head_sha=pr["head_sha"] or head, diff=unified_diff(originals, updated))
    _save(change)
    operator_actions.audit(f"tier3 open_pr OK change {change['id']} PR #{pr['number']} head {change['head_sha'][:12]}", who)
    return public(change)


def merge_and_deploy(change_id: str, gate_id: str, code: str, admin_fp: str, who: str) -> dict:
    """ORDER (owner's decision, 2026-12-02): every check that can refuse the
    merge runs BEFORE the one-time code is spent. The code used to be consumed
    first, so "tests still running" burnt it and the owner needed a new email
    for the same approval. Everything before `_gate` below only READS (our own
    record, the PR, the CI result); nothing is written to GitHub, merged or
    deployed until `_gate` has verified and consumed the code."""
    from core import operator_actions, operator_gate, operator_github as gh
    change = get(change_id)
    if change["status"] != expected_status("merge_deploy"):
        raise ChangeError("ERR_WRONG_STATE", change["status"])
    if not operator_gate.enabled()["ok"]:
        raise ChangeError("ERR_GATE_DISABLED")        # Tier 3 off: refused before anything is even read
    pr = gh.pr_state(change["pr_number"])
    if pr["state"] != "open" or pr["merged"]:
        raise ChangeError("ERR_PR_NOT_OPEN")
    if pr["head_sha"] != change["head_sha"]:
        raise ChangeError("ERR_PR_CHANGED")       # someone pushed to the branch after approval was asked
    if pr["base_ref"] != gh.BASE_BRANCH or not pr["head_ref"].startswith(gh.BRANCH_PREFIX):
        raise ChangeError("ERR_PR_SHAPE")
    tests = gh.checks(change["head_sha"])
    if tests["state"] in ("failed", "pending"):
        raise ChangeError("ERR_TESTS_" + tests["state"].upper())     # the code is still live: same code once CI is green
    _gate(change, "merge_deploy", gate_id, code, admin_fp, who)      # THE gate: verifies and consumes the code
    operator_actions.audit(f"tier3 merge_deploy START change {change['id']} PR #{change['pr_number']} "
                           f"head {change['head_sha'][:12]} tests {tests['state']}", who)
    merge_sha = gh.merge_pr(change["pr_number"], change["head_sha"], f"איציק: {change['title']}")
    change.update(status="merged", merge_sha=merge_sha)
    _save(change)
    try:
        _drop_branch(change, who)                     # merged: the branch has nothing left to hold
    except Exception as e:
        print(f"[{SERVICE_NAME}] branch of change {change['id']} not deleted ({type(e).__name__}); the sweep retries")
    dispatched_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    try:
        gh.dispatch_deploy(merge_sha)
    except gh.GitHubError as e:
        change.update(status="deploy_failed", error=f"dispatch: {e.code}")
        _save(change)
        operator_actions.audit(f"tier3 merge_deploy MERGED but deploy not started ({e.code}) change {change['id']}", who)
        raise ChangeError("ERR_DEPLOY_NOT_STARTED", e.code)
    change.update(status="deploying", dispatched_at=dispatched_at)
    _save(change)
    operator_actions.audit(f"tier3 merge_deploy OK change {change['id']} merged {merge_sha[:12]}, deploy started", who)
    return public(change)


def refresh_deploy(change_id: str) -> dict:
    """Polls the deploy run for a deploying change and settles its status."""
    from core import operator_github as gh
    change = get(change_id)
    if change["status"] != "deploying":
        return public(change)
    run = gh.deploy_run_for(change["merge_sha"], change.get("dispatched_at", ""))
    if run:
        change["deploy_run"] = run
        if run.get("status") == "completed":
            change["status"] = "deployed" if run.get("conclusion") == "success" else "deploy_failed"
        _save(change)
    return public(change)


def progress(change_id: str) -> dict:
    """Where this change is NOW, for the card that keeps the owner posted: its public view (a deploying change is
    settled first) plus, while the PR waits, the state of its tests (passed / failed / pending / none; "unknown"
    when GitHub could not be read). Reads only."""
    view = refresh_deploy(change_id)
    if view.get("status") == "pr_open" and view.get("head_sha"):
        from core import operator_github as gh
        try:
            view["tests"] = gh.checks(view["head_sha"])["state"]
        except Exception as e:
            print(f"[operator_changes] tests of change {view.get('id')} not read ({type(e).__name__})")
            view["tests"] = "unknown"
        extra = undeployed()
        view["also_ships"] = {"known": extra["known"], "count": len(extra["commits"]), "why": extra["why"],
                              "commits": [{"sha": c["sha"][:7], "title": c["title"]} for c in extra["commits"][:10]],
                              "text_he": others_he(extra) if (not extra["known"] or extra["commits"]) else ""}
    return view


# the owner's Hebrew for what else a deploy carries (admin-only words)
OTHERS_HE = {
    "unknown": "לא ידוע מה רץ עכשיו מול master, אז לא ידוע מה עוד יעלה בפריסה הזו",
    "more": " ועוד {n}",
    "list": "הפריסה תעלה גם {n} קומיטים שנמצאים ב-master ולא רצים עכשיו: {shown}{more}",
    "close_step": "סגירת השינוי וה-PR שלו",
}


def others_he(extra: dict, limit: int = 5) -> str:
    """The same as others_line, in the owner's Hebrew (the approval email, the change card)."""
    if not extra.get("known"):
        return OTHERS_HE["unknown"]
    commits = extra.get("commits") or []
    shown = "; ".join(f"{c['sha'][:7]} {c['title']}" for c in commits[:limit])
    more = OTHERS_HE["more"].format(n=len(commits) - limit) if len(commits) > limit else ""
    return OTHERS_HE["list"].format(n=len(commits), shown=shown, more=more)


def recent(limit: int = 10) -> list:
    rows = (_db().table("app_settings").select("value").like("key", PREFIX + "%")
            .order("updated_at", desc=True).limit(int(limit)).execute().data or [])
    return [public(r["value"]) for r in rows if isinstance(r.get("value"), dict)]


# ─── Without the owner (2026-12-07, core/technical_escalation, docs/WORK-REQUESTS.md §Technical) ─────────────
# A problem another agent passed to the operator may be fixed and deployed with no emailed code ONLY while the owner's own
# switch is on: the env var below, on the service (scripts/set_itzik_autonomy.sh). It is read HERE, in a protected
# file, so no change of his can turn it on. Off = these two functions refuse and the gated steps above are the only way.
# THE FOUR STOPS hold whatever the switch says: a change that deletes client data, a change that touches keys or
# secrets, and a deploy that already failed once (`stop_reason`, read on what the change DOES); and (2026-12-08) a
# deploy that would carry anything else on master that is not running, or when what runs cannot be placed on master
# (`undeployed`, checked right before the merge and once more after it).

AUTONOMY_ENV = "OPERATOR_AUTONOMOUS_ENABLED"
AUTONOMY_FAILED_HOURS = 72
DATA_DELETION_FILES = ("core/client_deletion.py", "core/deletion_guard.py", "core/bulk_delete.py", "core/intake_reset.py",
                       "core/google_data_purge.py", "core/media_inventory.py")
# WHAT THE CHANGE DOES, not a word it happens to contain (2026-12-08). The old expressions stopped on "max_tokens",
# on a list's .remove() and on the word "token" in a comment, so an ordinary fix almost never shipped and the switch
# looked on while it did nothing. What they protect is unchanged; they now match the ACT:
#   deleting data  = a delete reaching a store: a database row, SQL, a Drive/our file, a client, an HTTP DELETE, a call
#                    into the deletion modules - read on the lines the change ADDS (taking a delete call away deletes
#                    nothing; editing one adds its new form, which is read);
#   keys/secrets   = reading an env var named like a key (or by a name the code computes), setting the environment,
#                    a key/token/password VARIABLE, encryption, an Authorization header - read on BOTH sides (taking
#                    away a line that handles a key is touching it too).
_DELETES_DATA = re.compile(
    r"\.delete\(\s*\)"                                                     # supabase: .table(..).delete() / q.delete()
    r"|\bfiles\(\)\s*\.\s*delete\s*\("                                     # Drive API
    r"|\bdelete\s+from\b|\bdrop\s+(?:table|schema|database|column|index)\b|\btruncate\s+(?:table\s+)?[\"'\w]"
    r"|\b_?delete_\w+\s*\(|\b_delete\s*\(|\btrash_file\s*\(|\bend_of_client\s*\(|\brun_retention(?:_for)?\s*\("
    r"|\b(?:client_deletion|bulk_delete|google_data_purge|intake_reset)\.\w+\s*\("
    r"|\bmedia_inventory\.(?:delete|_delete\w*|run_retention\w*)\s*\("
    r"|\b(?:os\.remove|os\.unlink|os\.rmdir|shutil\.rmtree)\s*\(|\.unlink\s*\("
    r"|\b(?:requests|httpx|session|client)\.delete\s*\(|[\"']DELETE[\"']", re.I)
_SECRET_NAME = r"[A-Za-z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|PRIVATE|SALT)[A-Za-z0-9_]*"
_TOUCHES_SECRETS = re.compile(
    rf"\bos\.environ\s*\[\s*[\"']{_SECRET_NAME}[\"']"                                  # reads a key from the env
    rf"|\b(?:os\.environ\.get|os\.getenv|getenv)\s*\(\s*[\"']{_SECRET_NAME}[\"']"
    r"|\b(?:os\.environ\.get|os\.getenv|getenv)\s*\(\s*[^\"'\s)]|\bos\.environ\s*\[\s*[^\"'\s\]]"  # a computed name
    r"|\bos\.environ\s*\[[^\]]*\]\s*=(?!=)|\bos\.environ\.(?:update|setdefault|pop)\s*\(|\bputenv\s*\("  # sets env
    r"|\b(?:access_token|refresh_token|id_token|client_secret|api_key|apikey|private_key|secret_key|password|passwd"
    r"|session_secret|webhook_secret|signing_secret|encryption_key|admin_key|service_account_json)\b"
    r"|\b_?(?:en|de)crypt\w*\s*\(|\bFernet\b|[\"']Authorization[\"']|\bBearer\s|-----BEGIN", re.I)


def _titled(change: dict) -> str:
    from core.operator_agent import DISPLAY_NAME
    return f"{DISPLAY_NAME}: {change['title']}"


def autonomy_enabled() -> bool:
    import os
    return os.environ.get(AUTONOMY_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _changed_lines(change: dict) -> tuple:
    """(added, removed): the lines the change adds and takes away, read from its EDITS (complete - the stored diff is
    cut at DIFF_MAX_CHARS); the diff only for a record that has no edits."""
    added, removed = [], []
    edits = change.get("edits") if isinstance(change.get("edits"), list) else []
    if edits:
        for e in edits:
            before = str((e or {}).get("old") or "").splitlines()
            after = str((e or {}).get("new") or "").splitlines()
            for line in difflib.ndiff(before, after):
                if line.startswith("+ "):
                    added.append(line[2:])
                elif line.startswith("- "):
                    removed.append(line[2:])
    else:
        for line in str(change.get("diff") or "").splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                added.append(line[1:])
            elif line.startswith("-") and not line.startswith("---"):
                removed.append(line[1:])
    return "\n".join(added), "\n".join(removed)


def deletes_data(change: dict) -> str:
    """The deleting act the change adds ("" = none): the matched text, so the stop says WHAT it saw."""
    if any(f in DATA_DELETION_FILES for f in change.get("files") or []):
        return "a change to a deletion module"
    hit = _DELETES_DATA.search(_changed_lines(change)[0])
    return hit.group(0).strip() if hit else ""


def touches_secrets(change: dict) -> str:
    added, removed = _changed_lines(change)
    hit = _TOUCHES_SECRETS.search(added) or _TOUCHES_SECRETS.search(removed)
    return hit.group(0).strip() if hit else ""


def stop_reason(change_id: str) -> str:
    """Why this change may NOT ship without the owner ("" = it may). Decided from the change itself, never from
    what anyone says about it. A change that cannot be read is a stop."""
    try:
        change = get(change_id)
    except Exception:
        return "the change could not be read"
    hit = deletes_data(change)
    if hit:
        return f"it deletes data (a client's data cannot be brought back): {hit[:60]}"
    hit = touches_secrets(change)
    if hit:
        return f"it touches keys or secrets: {hit[:60]}"
    if change.get("status") == "deploy_failed":
        return "its deploy already failed once"
    try:
        since = (datetime.now(timezone.utc) - timedelta(hours=AUTONOMY_FAILED_HOURS)).isoformat()
        rows = (_db().table("app_settings").select("value").like("key", PREFIX + "%")
                .order("updated_at", desc=True).limit(20).execute().data or [])
        for row in rows:
            other = row.get("value") if isinstance(row.get("value"), dict) else {}
            if (other.get("autonomous") and other.get("status") == "deploy_failed"
                    and str(other.get("updated_at") or "") >= since and other.get("id") != change.get("id")):
                return f"a deploy of his already failed (change #{other.get('id')}) and the owner has not looked yet"
    except Exception:
        return "earlier deploys could not be read"
    return ""


def _autonomous(change_id: str, expected: str, who: str) -> dict:
    from core import operator_actions
    if not autonomy_enabled():
        raise ChangeError("ERR_AUTONOMY_OFF")
    change = get(change_id)
    if change["status"] != expected:
        raise ChangeError("ERR_WRONG_STATE", change["status"])
    stop = stop_reason(change_id)
    if stop:
        operator_actions.audit(f"tier3 AUTONOMOUS REFUSED change {change['id']}: {stop}", who)
        raise ChangeError("ERR_OWNER_FIRST", stop)
    return change


def autonomous_open_pr(change_id: str, who: str) -> dict:
    from core import operator_actions, operator_github as gh
    change = _autonomous(change_id, "proposed", who)
    base = gh.head_sha()
    originals = _fetch(change["files"], base)
    try:
        updated = apply_edits(originals, change["edits"])
    except ChangeError as e:
        raise ChangeError("ERR_MASTER_MOVED", e.detail)
    branch = f"{gh.BRANCH_PREFIX}{change['id']}"
    operator_actions.audit(f"tier3 AUTONOMOUS open_pr START change {change['id']} branch {branch}", who)
    head = gh.create_branch_commit(branch, base, updated, _titled(change))
    body = (f"{change['what_he']}\n\n{change['why_he']}\n\n"
            f"Change #{change['id']}, opened WITHOUT the owner (a problem another agent reported). "
            f"It merges and deploys by itself once the tests pass.")
    pr = gh.open_pr(branch, _titled(change), body)
    change.update(status="pr_open", branch=branch, base_sha=base, pr_number=pr["number"], pr_url=pr["url"],
                  head_sha=pr["head_sha"] or head, diff=unified_diff(originals, updated), autonomous=True)
    _save(change)
    operator_actions.audit(f"tier3 AUTONOMOUS open_pr OK change {change['id']} PR #{pr['number']}", who)
    return public(change)


def autonomous_merge_and_deploy(change_id: str, who: str) -> dict:
    """The same checks as the gated merge, in the same order; only the emailed code is absent. Failing or pending
    tests never merge (`ERR_TESTS_PENDING` = come back later)."""
    from core import operator_actions, operator_github as gh
    change = _autonomous(change_id, "pr_open", who)
    pr = gh.pr_state(change["pr_number"])
    if pr["state"] != "open" or pr["merged"]:
        raise ChangeError("ERR_PR_NOT_OPEN")
    if pr["head_sha"] != change["head_sha"]:
        raise ChangeError("ERR_PR_CHANGED")
    if pr["base_ref"] != gh.BASE_BRANCH or not pr["head_ref"].startswith(gh.BRANCH_PREFIX):
        raise ChangeError("ERR_PR_SHAPE")
    tests = gh.checks(change["head_sha"])
    if tests["state"] != "passed":
        raise ChangeError("ERR_TESTS_" + str(tests["state"]).upper())      # none / unknown never merges either
    # THE FOURTH STOP (2026-12-08): a deploy ships ALL of master. Anything on master that is not running would go up
    # with his fix without anyone deciding it - so he stops and the owner is asked, with the list.
    extra = undeployed(fresh=True)
    if not extra["known"] or extra["commits"]:
        why = others_line(extra)
        operator_actions.audit(f"tier3 AUTONOMOUS REFUSED change {change['id']}: {why}", who)
        raise ChangeError("ERR_OWNER_FIRST", why)
    operator_actions.audit(f"tier3 AUTONOMOUS merge_deploy START change {change['id']} PR #{change['pr_number']} "
                           f"head {change['head_sha'][:12]}", who)
    merge_sha = gh.merge_pr(change["pr_number"], change["head_sha"], _titled(change))
    change.update(status="merged", merge_sha=merge_sha, autonomous=True)
    _save(change)
    try:
        _drop_branch(change, who)
    except Exception as e:
        print(f"[{SERVICE_NAME}] branch of change {change['id']} not deleted ({type(e).__name__}); the sweep retries")
    # Read once more AFTER the merge: something pushed in the seconds between would ride along. Then the deploy is
    # not started; the change is merged and held, the owner is told, and the next deploy script lists it.
    try:
        after = gh.compare(extra["running"], merge_sha)
        clean = after["status"] == "ahead" and [c["sha"] for c in after["commits"]] == [merge_sha]
    except gh.GitHubError:
        clean = False
    if not clean:
        change.update(status="deploy_held", error="master moved during the merge: the deploy was not started")
        _save(change)
        operator_actions.audit(f"tier3 AUTONOMOUS MERGED, deploy HELD (master moved) change {change['id']}", who)
        raise ChangeError("ERR_OWNER_FIRST", "merged, and the deploy was NOT started: master moved during the merge, "
                                             "so more than this fix would have gone up")
    dispatched_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    try:
        gh.dispatch_deploy(merge_sha)
    except gh.GitHubError as e:
        change.update(status="deploy_failed", error=f"dispatch: {e.code}")
        _save(change)
        operator_actions.audit(f"tier3 AUTONOMOUS MERGED but deploy not started ({e.code}) change {change['id']}", who)
        raise ChangeError("ERR_DEPLOY_NOT_STARTED", e.code)
    change.update(status="deploying", dispatched_at=dispatched_at)
    _save(change)
    operator_actions.audit(f"tier3 AUTONOMOUS merge_deploy OK change {change['id']} merged {merge_sha[:12]}", who)
    return public(change)


# ─── What is running, and what else a deploy would carry (2026-12-08) ────────────────────────────
# The running build records its commit (BUILD_COMMIT, written by scripts/deploy.sh on EVERY deploy - the owner's and
# the workflow's). Everything on master after it is not running yet, and a deploy would ship all of it.

_undeployed_seen = [0.0, None]
UNDEPLOYED_CACHE_SECONDS = 60                 # the change card polls; the automatic merge always reads fresh


def undeployed(fresh: bool = False) -> dict:
    """{"known", "running", "master", "commits": [{sha, title}], "why"}. known=False = what runs cannot be placed
    on master (no stamp: a deploy from before scripts/deploy.sh; or history that does not line up). Never raises."""
    import time
    if not fresh and _undeployed_seen[1] is not None and time.time() - _undeployed_seen[0] < UNDEPLOYED_CACHE_SECONDS:
        return dict(_undeployed_seen[1])
    out = _undeployed()
    _undeployed_seen[0], _undeployed_seen[1] = time.time(), dict(out)
    return out


def _undeployed() -> dict:
    from core import cloud_ops, operator_github as gh
    running = cloud_ops.running_commit()
    out = {"known": False, "running": running, "master": "", "commits": [], "why": ""}
    try:
        out["master"] = gh.head_sha()
        if not running:
            out["why"] = "the running version does not record its commit (it was deployed before scripts/deploy.sh)"
            return out
        cmp = gh.compare(running, out["master"])
    except Exception as e:
        out["why"] = f"GitHub could not be read ({getattr(e, 'code', type(e).__name__)})"
        return out
    if cmp["status"] in ("identical", "ahead"):
        out.update(known=True, commits=cmp["commits"])
    else:
        out["why"] = f"the running commit {running[:7]} is not under master ({cmp['status']})"
    return out


def others_line(extra: dict, limit: int = 10) -> str:
    """The plain sentence of what ELSE would go up (or why that is not known)."""
    if not extra.get("known"):
        return f"what is running cannot be compared with master: {extra.get('why')}"
    commits = extra.get("commits") or []
    shown = "; ".join(f"{c['sha'][:7]} {c['title']}" for c in commits[:limit])
    more = f" (+{len(commits) - limit} more)" if len(commits) > limit else ""
    return f"a deploy now would also put up {len(commits)} commit(s) that are on master and not running: {shown}{more}"


# ─── Closing what he opened (2026-12-08) ─────────────────────────────────────
# He opened the pull request, so he closes it. A change of his may be withdrawn while nothing of it is on master:
# proposed (only our record) or pr_open (the PR is closed on GitHub first, then the record). Once merged it is history
# on master; then only its branch is removed. The branch goes whenever its PR is merged or closed.
FINAL_STATUSES = ("closed", "deployed", "deploy_failed", "deploy_held")


def _drop_branch(change: dict, who: str) -> str:
    """Delete the change's operator/<id> branch once its PR is merged or closed. "none" (it had none or it is gone
    already), "deleted", "gone". Raises what GitHub raises."""
    from core import operator_actions, operator_github as gh
    branch = change.get("branch") or ""
    if not branch or change.get("branch_deleted"):
        return "none"
    state = gh.delete_branch(branch)
    change["branch_deleted"] = _now()
    _save(change)
    operator_actions.audit(f"change {change['id']} branch {branch} {state}", who)
    return state


def close_change(change_id: str, reason: str, who: str) -> dict:
    """Withdraw one of his changes, or clean what is left of a finished one. {"id", "was", "status", "pr", "branch"}.
    Refused while it is merged and deploying (it is on master: nothing to withdraw)."""
    from core import operator_actions, operator_github as gh
    change = get(change_id)
    was = change["status"]
    if was in ("merged", "deploying"):
        raise ChangeError("ERR_ALREADY_MERGED", was)
    reason = re.sub(r"[\r\n]", " ", str(reason or "")).strip()[:200] or "withdrawn"
    out = {"id": change["id"], "was": was, "status": was, "pr": "none", "branch": "none"}
    if was == "pr_open":
        pr = gh.pr_state(change["pr_number"])
        if pr["merged"]:
            change.update(status="deploy_held", merge_sha=pr.get("merge_sha") or "",
                          error="merged outside this system: nothing deployed by it")
            _save(change)
            operator_actions.audit(f"change {change['id']} found MERGED outside; not withdrawn", who)
            raise ChangeError("ERR_ALREADY_MERGED", "the pull request was merged outside")
        if pr["state"] == "open":
            operator_actions.audit(f"change {change['id']} withdraw: closing PR #{change['pr_number']}", who)
            if gh.close_pr(change["pr_number"]) != "closed":
                raise ChangeError("ERR_PR_NOT_CLOSED")
            out["pr"] = "closed"
        else:
            out["pr"] = "already_closed"
    if was in ("proposed", "pr_open"):
        _close(change, "withdrawn: " + reason, who)
    out["status"] = change["status"]
    out["branch"] = _drop_branch(change, who)
    return out


# ─── An approval nobody completed closes itself (2026-12-07, core/operator_stale) ────────────────
PROPOSED_HOURS = 48
PR_HOURS = 72
DEPLOY_HOURS = 3
OPEN_STATUSES = ("proposed", "pr_open", "merged", "deploying")
ORPHANS_PER_SWEEP = 20


def _close(change: dict, reason: str, who: str) -> dict:
    from core import operator_actions
    was = change["status"]
    change.update(status="closed", closed_reason=reason, error=reason, closed_from=was)
    _save(change)
    operator_actions.audit(f"change {change['id']} CLOSED from {was}: {reason}", who)
    return {"id": change["id"], "title": change.get("title", ""), "was": was, "reason": reason}


def _merged_not_running(change: dict, running: str):
    """A change merged to master whose deploy failed or was held: is it running now (a later deploy carried it)?
    True / False / None (not known)."""
    from core import operator_github as gh
    if not running or not change.get("merge_sha"):
        return None
    try:
        status = gh.compare(change["merge_sha"], running)["status"]
    except Exception:
        return None
    return status in ("identical", "ahead")


def close_abandoned(who: str = "operator") -> dict:
    """{"closed", "not_closed", "branches", "not_running", "deployed_later"}.
    - every change still waiting on a human past its time is closed (a PR is closed on GitHub BEFORE its change is;
      what could not be confirmed stays open and is listed);
    - a PR closed or merged BY HAND on GitHub is settled at the next sweep, not after PR_HOURS;
    - every operator/<id> branch whose PR is merged or closed is deleted (and branches no record holds open);
    - a change MERGED and not deployed (deploy_failed / deploy_held) is the dangerous one: the next deploy carries it.
      It is settled as deployed once a later deploy runs it; until then the owner is told, once."""
    from core import cloud_ops, operator_github as gh
    rows = (_db().table("app_settings").select("value").like("key", PREFIX + "%")
            .order("updated_at", desc=True).limit(200).execute().data or [])
    now = datetime.now(timezone.utc)
    out = {"closed": [], "not_closed": [], "branches": [], "not_running": [], "deployed_later": []}
    running = cloud_ops.running_commit()
    known = {}
    for row in rows:
        change = row.get("value") if isinstance(row.get("value"), dict) else {}
        status = change.get("status")
        if not change.get("id"):
            continue
        known[change["id"]] = status
        try:
            age = (now - datetime.fromisoformat(str(change.get("updated_at") or change.get("created_at")))).total_seconds() / 3600.0
        except Exception:
            continue
        try:
            if status == "proposed" and age >= PROPOSED_HOURS:
                out["closed"].append(_close(change, "not_approved_in_time", who))
            elif status == "pr_open":
                try:
                    pr = gh.pr_state(change["pr_number"])
                except Exception:
                    if age >= PR_HOURS:
                        raise
                    pr = None                                  # read again at the next sweep
                if pr is None:
                    pass
                elif pr["merged"]:
                    # merged by hand: it is on master and maybe not running - tracked like a held deploy, not closed
                    from core import operator_actions
                    change.update(status="deploy_held", merge_sha=pr.get("merge_sha") or "",
                                  closed_reason="pr_merged_outside", error="merged outside this system")
                    _save(change)
                    operator_actions.audit(f"change {change['id']} PR merged OUTSIDE: tracked as merged, not deployed", who)
                    out["closed"].append({"id": change["id"], "title": change.get("title", ""), "was": "pr_open",
                                          "reason": "pr_merged_outside"})
                elif pr["state"] != "open":
                    out["closed"].append(_close(change, "pr_already_closed", who))
                elif age >= PR_HOURS:
                    if gh.close_pr(change["pr_number"]) == "closed":
                        out["closed"].append(_close(change, "pr_not_merged_in_time", who))
                    else:
                        out["not_closed"].append({"what": f"change {change['id']}", "why": "the pull request did not close"})
            elif status in ("merged", "deploying") and age >= DEPLOY_HOURS:
                if status == "deploying" and refresh_deploy(change["id"]).get("status") != "deploying":
                    continue                                   # its real result was just read: nothing to close
                change = get(change["id"])
                out["closed"].append(_close(change, "deploy_result_never_read", who))
            elif status in ("deploy_failed", "deploy_held") and change.get("merge_sha"):
                live = _merged_not_running(change, running)
                if live:
                    change.update(status="deployed", deployed_by="a later deploy (it carried this merge)")
                    _save(change)
                    out["deployed_later"].append({"id": change["id"], "title": change.get("title", "")})
                elif live is False and not change.get("told_not_running"):
                    change["told_not_running"] = _now()
                    _save(change)
                    out["not_running"].append({"id": change["id"], "title": change.get("title", ""),
                                               "merge_sha": change["merge_sha"][:7]})
        except Exception as e:
            out["not_closed"].append({"what": f"change {change.get('id')}", "why": type(e).__name__})
            continue
        if change.get("status") in FINAL_STATUSES and change.get("branch") and not change.get("branch_deleted"):
            try:
                if _drop_branch(change, who) != "none":
                    out["branches"].append(change["branch"])
            except Exception as e:
                print(f"[{SERVICE_NAME}] branch of change {change['id']} not deleted ({type(e).__name__})")
    # Branches no record holds open (a record older than the last 200, or none): deleted when no PR is open on them
    try:
        open_prs = {p["branch"] for p in gh.open_operator_prs()}
        for branch in gh.operator_branches()[:ORPHANS_PER_SWEEP]:
            cid = branch[len(gh.BRANCH_PREFIX):]
            if branch in open_prs or known.get(cid) in OPEN_STATUSES or branch in out["branches"]:
                continue
            if gh.delete_branch(branch) == "deleted":
                out["branches"].append(branch)
    except Exception as e:
        print(f"[{SERVICE_NAME}] operator branches not swept ({type(e).__name__})")
    return out
