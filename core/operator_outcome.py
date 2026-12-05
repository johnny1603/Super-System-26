"""What a Tier 2 result MEANS, in the owner's words - built from what the call returned.

docs/client-governance.md section 8: nothing is shown as done that did not happen. On 2026-12-06 closing alerts
246-249 showed "done" while the answer said {"resolved": false, "note": "already resolved"}: the chat printed the
mark for every call that did not raise. operator_actions.run attaches this to every result; the chat and the
agent's cards draw the mark from `happened`, never from the fact that the call returned.
"""


def outcome(name: str, result) -> dict:
    """{"happened", "text_he"} built from what the call RETURNED (docs/client-governance.md section 8: nothing
    is shown as done that did not happen). "It ran without an error" is not "it did something": closing an
    alert that was already closed changed nothing, and is said so."""
    r = result if isinstance(result, dict) else {}
    if name == "resolve_alert":
        if r.get("resolved") is True:
            return {"happened": True, "text_he": f"התראה {r.get('alert_id')} סומנה כטופלה."}
        return {"happened": False, "text_he": f"לא שיניתי דבר: התראה {r.get('alert_id')} כבר הייתה סגורה."}
    if name == "resolve_alert_group":
        closed = int(r.get("resolved") or 0)
        if closed > 0:
            return {"happened": True, "text_he": f"נסגרו {closed} התראות בקבוצה."}
        return {"happened": False, "text_he": "לא נסגרה אף התראה: בקבוצה הזו כבר אין התראות פתוחות."}
    if name == "resend_notification" and r.get("sent") is False:
        return {"happened": False, "text_he": "ההודעה לא נשלחה: השליחה נכשלה שוב."}
    if r.get("error"):
        return {"happened": False, "text_he": f"לא בוצע: {str(r.get('error'))[:120]}"}
    if name in ("health_check", "refresh_token") and r.get("ok") is False:
        return {"happened": True, "text_he": "הבדיקה רצה ומצאה בעיה."}
    return {"happened": True, "text_he": ""}
