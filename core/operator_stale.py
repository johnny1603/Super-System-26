"""Nothing is left waiting for a human who already walked away (2026-12-07, docs/OPERATOR.md §Stale approvals).

An approval that was abandoned - a code that was emailed and never typed, a proposed change nobody approved, a pull
request nobody merged, a deploy whose result was never read - CLOSES ITSELF and says why. The owner is told what was
closed, after it was closed, in his own conversation with the operator.

    operator_stale.run()          # the scheduler's sweep (throttled), the operator's own "run_reaper", the script

- A one-time code past its time: its row is removed (`operator_gate.sweep`). The change it was for is untouched and
  can still be approved with a new code - until the change itself is closed below.
- A proposed change nobody approved for `PROPOSED_HOURS`: closed, `not_approved_in_time`. Nothing was ever pushed.
- An open pull request nobody merged for `PR_HOURS`: the pull request is closed on GitHub, then the change.
  If GitHub could not be reached the change stays as it is and the report says so - never "closed" on a guess.
- A merge or a deploy whose result was never read for `DEPLOY_HOURS`: read once more; still unknown = closed,
  `deploy_result_never_read` (never called a failure and never a success: we do not know).

- (2026-12-08) A pull request closed or merged BY HAND on GitHub is settled at the next sweep. His operator/<id>
  branch is deleted once its pull request is merged or closed. A change MERGED and not running (deploy_failed /
  deploy_held) is told to the owner once - the next deploy carries it - and settled as deployed when one runs it.

Closing deletes no code (a closed change keeps its edits) and never touches master. A closed change is history; the
same fix is proposed again as a new change.
NEVER RUN LIVE.
"""
import time

SERVICE_NAME = "operator_stale"
EVERY_SECONDS = 30 * 60
REASONS_HE = {
    "not_approved_in_time": "לא אושר בזמן - שום דבר לא נדחף",
    "pr_not_merged_in_time": "ה-PR לא מוזג בזמן - סגרתי אותו, הקוד באוויר לא השתנה",
    "pr_already_closed": "ה-PR כבר היה סגור",
    "pr_merged_outside": "ה-PR מוזג שלא דרכי - הוא ב-master, הפריסה לא התחילה ממני, ואני עוקב אם הוא רץ",
    "deploy_result_never_read": "תוצאת הפריסה לא נקראה - לא ידוע אם עלתה, כדאי לבדוק את הגרסה",
}
_last = [0.0]


def run(by: str = "scheduler", force: bool = False) -> dict:
    """{"codes": n, "changes": [...], "not_closed": [...], "reported": bool}. Never raises."""
    if not force and time.time() - _last[0] < EVERY_SECONDS:
        return {"skipped": "recently"}
    _last[0] = time.time()
    out = {"codes": 0, "changes": [], "not_closed": [], "branches": [], "not_running": [], "deployed_later": [],
           "reported": False}
    try:
        from core import operator_gate
        out["codes"] = operator_gate.sweep()
    except Exception as e:
        out["not_closed"].append({"what": "codes", "why": type(e).__name__})
    try:
        from core import operator_changes
        closed = operator_changes.close_abandoned(by)
        out["changes"], out["not_closed"] = closed["closed"], out["not_closed"] + closed["not_closed"]
        for key in ("branches", "not_running", "deployed_later"):
            out[key] = closed.get(key) or []
    except Exception as e:
        out["not_closed"].append({"what": "changes", "why": type(e).__name__})
    if out["codes"] or out["changes"] or out["not_closed"] or out["not_running"] or out["deployed_later"]:
        out["reported"] = _report(out)
    return out


def text(out: dict) -> str:
    lines = ["סגרתי בקשות אישור שנשארו פתוחות ואי אפשר היה להשלים אותן:"]
    if out["codes"]:
        lines.append(f"- {out['codes']} קודי אישור שפג תוקפם ולא נוצלו - נמחקו.")
    for c in out["changes"]:
        lines.append(f"- שינוי #{c['id']} \"{c['title']}\" (היה: {c['was']}) - {REASONS_HE.get(c['reason'], c['reason'])}.")
    for c in out["not_closed"]:
        lines.append(f"- לא הצלחתי לסגור: {c.get('what')} ({c.get('why')}). נשאר כמו שהוא.")
    if out.get("branches"):
        lines.append(f"- מחקתי {len(out['branches'])} ענפים שלי שה-PR שלהם כבר מוזג או נסגר: {', '.join(out['branches'][:10])}.")
    for c in out.get("not_running") or []:
        lines.append(f"- ⚠ שינוי #{c['id']} \"{c['title']}\" מוזג ל-master ({c['merge_sha']}) ולא רץ בייצור. "
                     f"הפריסה הבאה, גם הידנית, תעלה אותו איתה. scripts/deploy.sh מראה אותו לפני שהיא פורסת.")
    for c in out.get("deployed_later") or []:
        lines.append(f"- שינוי #{c['id']} \"{c['title']}\" רץ עכשיו: פריסה מאוחרת יותר העלתה אותו. סימנתי אותו כפרוס.")
    lines.append("שום קוד לא נמחק ושום דבר לא נפרס. תיקון שעדיין נחוץ - אציע מחדש כשינוי חדש.")
    return "\n".join(lines)


def _report(out: dict) -> bool:
    try:
        from core import operator_actions, operator_agent
        operator_actions.audit(f"stale approvals closed: {out['codes']} codes, changes "
                               f"{[c['id'] for c in out['changes']]}, not closed {len(out['not_closed'])}", "operator")
        operator_agent._store("operator", "message", text(out), [], {"autonomous": True, "stale_approvals": True})
        return True
    except Exception as e:
        print(f"[{SERVICE_NAME}] the report was not written ({type(e).__name__})")
        return False
