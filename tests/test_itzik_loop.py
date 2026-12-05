"""Itzik stops looping (2026-12-06, the owner: eight promises in a row to submit the same proposal).

1. What he read and drafted is KEPT on the change draft between messages (core/operator_drafts) and comes back
   at the top of the next one. The last step of a write message still runs the submit. A saved draft is submitted
   by CODE before any reading when he owes it, and "next message" is never promised twice.
2. A Tier 2 action that changed nothing is never shown as done: the mark is built from what the call returned.
3. A report's evidence is a list of LINES, whatever the model sent - never its letters.
4. No merge code is emailed while the PR's tests are running or failed, and a failed approval empties the box.

    python tests/test_itzik_loop.py
"""
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_operator as T                          # noqa: E402  (in-memory DB + stubs)
import test_operator_budget as B                   # noqa: E402  (FakeClient, replies)
from core import operator_actions, operator_agent as op, operator_changes, operator_drafts as drafts   # noqa: E402

ASK = "תוסיף לאורי אפשרות לשלב תמונות מתיקיית הביקורות בטיוטה"
FILE = "core/operator_flags.py"
EDITS = [{"path": "agents/review_agent.py", "old": "images = []", "new": "images = review_images(client_id)"}]
PROMISE = "קראתי את כל החלקים. כתוב \"הגש\" ובהודעה הבאה אגיש דבר ראשון."


def use(name, args=None, text=""):
    blocks = ([types.SimpleNamespace(type="text", text=text)] if text else []) + [
        types.SimpleNamespace(type="tool_use", id="tu-" + name, name=name, input=args or {})]
    return types.SimpleNamespace(content=blocks, stop_reason="tool_use", usage=B._usage())


def _system(call) -> str:
    return str(call["system"])


class Loop(B.Base):
    def setUp(self):
        super().setUp()
        self.proposed, self.refuse = [], None

        def propose(title, what_he, why_he, edits):
            if self.refuse:
                raise operator_changes.ChangeError(*self.refuse)
            self.proposed.append({"title": title, "edits": edits})
            return {"id": "abcdef1234", "title": title, "what_he": what_he, "why_he": why_he, "status": "proposed",
                    "files": sorted({e["path"] for e in edits}), "diff": "+x"}
        self._patch(operator_changes, "propose", propose)

    # ── nothing he read is lost between messages
    def test_what_he_read_comes_back_at_the_top_of_the_next_message(self):
        self.client(use("read_code", {"path": FILE, "max_lines": 5}), B.text_reply("קראתי. חסרה לי הפונקציה ששומרת את הטיוטה."))
        op.ask(ASK, "admin")
        draft = drafts.current()
        self.assertEqual(draft["goal"], ASK)
        self.assertEqual([(r["path"], r["from"]) for r in draft["reads"]], [(FILE, 1)])
        fake = self.client(B.text_reply("ממשיך מהטיוטה."))
        op.ask("תמשיך", "admin")
        system = _system(fake.calls[0])
        self.assertIn("YOUR OPEN CODE-CHANGE DRAFT", system)
        self.assertIn(f"### {FILE} from line 1", system)
        self.assertIn(draft["reads"][0]["text"][:60], system)          # the code itself, not a description of it
        self.assertIn("Do not read these again", system)

    def test_reads_are_bounded_and_newest_first(self):
        big = [{"path": f"a{i}.py", "from": 1, "text": "x" * 13_000} for i in range(8)]
        kept = drafts.merge_reads([], big)
        self.assertLessEqual(sum(len(r["text"]) for r in kept), drafts.READS_MAX_CHARS)
        self.assertEqual(kept[0]["path"], "a7.py")
        again = drafts.merge_reads(kept, [{"path": "a7.py", "from": 1, "text": "new"}])
        self.assertEqual([r["text"] for r in again if r["path"] == "a7.py"], ["new"])        # once, the newer read

    # ── the submit is not the first thing lost
    def test_the_last_step_still_runs_the_submit(self):
        self._patch(op, "PROFILES", {**op.PROFILES, "write": {**op.PROFILES["write"], "max_steps": 2}})
        fake = self.client(use("read_code", {"path": FILE, "max_lines": 3}), use("read_code", {"path": FILE, "start_line": 4}),
                           use("propose_code_change", {"title": "תמונות ביקורות לטיוטה", "what_he": "מה", "why_he": "למה",
                                                       "edits": EDITS}),
                           B.text_reply("הגשתי את ההצעה. האישור שלך פותח PR עם קוד במייל."))
        out = op.ask(ASK, "admin")
        closing = fake.calls[2]
        self.assertNotEqual(closing.get("tool_choice"), {"type": "none"})          # it used to be: no tool at all
        self.assertIn("out of steps", str(closing["messages"][-1]["content"]))
        self.assertIn("1 steps left", str(fake.calls[1]["messages"][-1]["content"]))      # told before it runs out
        self.assertEqual(len(self.proposed), 1)
        self.assertEqual([c["type"] for c in out["cards"]], ["change"])
        self.assertEqual(fake.calls[3]["tool_choice"], {"type": "none"})           # the answer itself: text only
        self.assertEqual(drafts.current(), {})                                     # submitted: nothing left open

    def test_nothing_is_read_on_the_last_step(self):
        self._patch(op, "PROFILES", {**op.PROFILES, "write": {**op.PROFILES["write"], "max_steps": 1}})
        ran = []
        real = op.run_tool
        self._patch(op, "run_tool", lambda name, args, turn: ran.append(name) or real(name, args, turn))
        fake = self.client(use("read_code", {"path": FILE, "max_lines": 3}),
                           types.SimpleNamespace(content=[
                               types.SimpleNamespace(type="tool_use", id="a", name="read_code", input={"path": FILE}),
                               types.SimpleNamespace(type="tool_use", id="b", name="change_draft",
                                                     input={"findings": "הטיוטה נבנית ב-build_draft", "missing": "הפונקציה ששומרת"})],
                               stop_reason="tool_use", usage=B._usage()),
                           B.text_reply("לא הגשתי. חסרה הפונקציה ששומרת את הטיוטה."))
        op.ask(ASK, "admin")
        self.assertEqual(ran, ["read_code", "change_draft"])                       # the second read never ran
        self.assertIn("out_of_steps", str(fake.calls[2]["messages"][-1]["content"]))
        draft = drafts.current()
        self.assertEqual((draft["findings"], draft["missing"]), ("הטיוטה נבנית ב-build_draft", "הפונקציה ששומרת"))

    def test_a_message_that_changes_no_code_closes_as_before(self):
        fake = self.client(B.text_reply("אין מה לשנות."))
        op.ask("תסגור את ההתראה", "admin")
        self.assertNotIn("out of steps", str(fake.calls[0]["messages"]))
        self.assertEqual(drafts.current(), {})

    # ── a refused submit keeps the edits and the reason
    def test_a_refused_proposal_is_kept_with_its_reason(self):
        self.refuse = ("ERR_EDIT_NOT_FOUND", "agents/review_agent.py (edit 1)")
        self.client(use("propose_code_change", {"title": "תמונות ביקורות", "what_he": "מה", "why_he": "למה", "edits": EDITS}),
                    B.text_reply("ההגשה נדחתה: הקטע לא נמצא בקובץ."))
        op.ask(ASK, "admin")
        draft = drafts.current()
        self.assertEqual(draft["edits"], EDITS)
        self.assertEqual(draft["last_error"]["code"], "ERR_EDIT_NOT_FOUND")
        self.assertFalse(drafts.submittable(draft))                                # never re-submitted blind
        fake = self.client(B.text_reply("מתקן."))
        op.ask("הגש", "admin")
        self.assertEqual(len(fake.calls), 1)                                       # the turn ran: code did not re-submit
        self.assertIn("REFUSED: ERR_EDIT_NOT_FOUND", _system(fake.calls[0]))
        self.assertIn("images = review_images(client_id)", _system(fake.calls[0]))

    # ── the promise
    def test_a_promise_with_saved_edits_is_kept_by_code_before_any_reading(self):
        self.client(use("change_draft", {"goal": ASK, "title": "תמונות ביקורות", "what_he": "מה", "why_he": "למה", "edits": EDITS}),
                    B.text_reply(PROMISE))
        out = op.ask(ASK, "admin")
        self.assertEqual(out["reply"], PROMISE)                                    # true as written: once
        self.assertTrue(drafts.current()["pending_submit"])
        fake = self.client(B.text_reply("לא אמור להיקרא"))
        out = op.ask("נו?", "admin")                                               # whatever he writes: the submit is first
        self.assertEqual(fake.calls, [])                                           # no model call, no reading
        self.assertEqual(self.proposed[0]["edits"], EDITS)
        self.assertEqual([c["type"] for c in out["cards"]], ["change"])
        self.assertIn("הגשתי את הצעת השינוי", out["reply"])
        self.assertEqual(drafts.current(), {})
        self.assertEqual(self.stored()[-1]["cards"][0]["change"]["id"], "abcdef1234")

    def test_ready_edits_are_submitted_in_the_same_message(self):
        self.client(use("change_draft", {"title": "תמונות ביקורות", "what_he": "מה", "why_he": "למה", "edits": EDITS, "ready": True}),
                    B.text_reply("הגשתי."))
        out = op.ask(ASK, "admin")
        self.assertEqual(len(self.proposed), 1)
        self.assertEqual([c["type"] for c in out["cards"]], ["change"])

    def test_a_promise_with_nothing_saved_is_never_shown(self):
        self.client(use("read_code", {"path": FILE, "max_lines": 3}), B.text_reply(PROMISE))
        out = op.ask(ASK, "admin")
        self.assertNotIn("בהודעה הבאה אגיש", out["reply"])
        self.assertIn("מה חסר כדי להגיש: העריכה עצמה", out["reply"])
        self.assertIn("קראתי שמור אצלי (1 קטעי קוד)", out["reply"])
        self.assertEqual(self.stored()[-1]["content"], out["reply"])               # what is stored is what he read

    def test_the_same_promise_is_never_made_twice(self):
        self.refuse = None
        self.client(use("change_draft", {"goal": ASK, "title": "תמונות ביקורות", "what_he": "מה", "why_he": "למה", "edits": EDITS}),
                    B.text_reply(PROMISE))
        op.ask(ASK, "admin")
        self._patch(drafts, "submit", lambda: {"error": "github_unavailable", "detail": "Timeout"})    # the submit could not run
        self.client(B.text_reply(PROMISE))
        out = op.ask("הגש", "admin")
        self.assertNotIn("בהודעה הבאה אגיש", out["reply"])
        self.assertIn("אני לא מבטיח את זה שוב", out["reply"])
        self.assertEqual(drafts.current()["promises"], 2)
        for text in ("אגיש בהודעה הבאה.", "כתוב \"הגש\" ואגיש.", "I will submit in the next message.", "say \"submit\" and I do it"):
            self.assertTrue(drafts.promises(text), text)
        for text in ("הגשתי את ההצעה.", "חסרה לי הפונקציה ששומרת.", "בדקתי את ההודעות."):
            self.assertFalse(drafts.promises(text), text)

    def test_he_can_drop_it(self):
        drafts.keep(goal=ASK, title="t", edits=EDITS)
        fake = self.client(B.text_reply("x"))
        out = op.ask("בטל", "admin")
        self.assertEqual((fake.calls, drafts.current()), ([], {}))
        self.assertIn("שום דבר לא הוגש", out["reply"])

    def test_the_wiring(self):
        src = B._src("core", "operator_agent.py")
        self.assertIn("A CODE CHANGE IS SUBMITTED, NOT PROMISED", op.SYSTEM)
        self.assertIn("change_draft", op.TOOL_NAMES)
        self.assertIn("change_draft", op.TOOL_LABELS_HE)
        self.assertNotIn("change_draft", {t["name"] for t in op.tools_for("read")})     # a submit is top tier only
        self.assertIn("core/operator_drafts.py", operator_changes.PROTECTED_FILES)
        ask = src.split("def ask(", 1)[1]
        self.assertLess(ask.index("_submit_first(message, started)"), ask.index("history(HISTORY_TURNS)"))


class WhatReallyHappened(unittest.TestCase):
    def test_closing_a_closed_alert_is_not_done(self):
        out = operator_actions.outcome("resolve_alert", {"alert_id": 246, "resolved": False, "note": "already resolved"})
        self.assertEqual(out["happened"], False)
        self.assertIn("246 כבר הייתה סגורה", out["text_he"])
        self.assertTrue(operator_actions.outcome("resolve_alert", {"alert_id": 246, "resolved": True})["happened"])
        self.assertFalse(operator_actions.outcome("resolve_alert_group", {"key": "k", "resolved": 0})["happened"])
        self.assertIn("3", operator_actions.outcome("resolve_alert_group", {"key": "k", "resolved": 3})["text_he"])
        self.assertFalse(operator_actions.outcome("resend_notification", {"sent": False})["happened"])
        self.assertTrue(operator_actions.outcome("rollback", {"to": "r2", "from": "r3", "done": False})["happened"])
        self.assertIn("**outcome(name, result)", B._src("core", "operator_actions.py"))

    def test_the_chat_builds_the_line_from_the_answer(self):
        js = B._src("dashboard", "assets", "itzik-chat.js")
        self.assertNotIn("out.textContent = '✓ בוצע. ' + summarize(d.result)", js)
        self.assertIn("const did = d.happened !== false;", js)
        self.assertIn("(did ? '✓ בוצע. ' : 'לא בוצע דבר. ')", js)
        self.assertIn("(c.happened === false ? 'לא בוצע: ' : '✓ ')", js)
        self.assertEqual(op.card_text({"type": "done", "label_he": "סימון התראה כטופלה", "happened": False,
                                       "text_he": "לא שיניתי דבר."}), "לא בוצע: סימון התראה כטופלה לא שיניתי דבר.")
        self.assertTrue(op.card_text({"type": "done", "label_he": "ניקוי מטמון"}).startswith("✓"))


class Evidence(unittest.TestCase):
    def test_a_string_is_lines_never_letters(self):
        text = "לוג 10:02 form 500\n• commit abc123 שינה את הטופס\n3. alert 246"
        self.assertEqual(op.as_lines(text), ["לוג 10:02 form 500", "commit abc123 שינה את הטופס", "alert 246"])
        self.assertEqual(op.as_lines('["a b", "c"]'), ["a b", "c"])
        self.assertEqual(op.as_lines(["x", "", None, " y "]), ["x", "y"])
        self.assertEqual(op.as_lines(None), [])
        shown = op._report_text({"title": "t", "summary_he": "s", "cause_he": "c", "evidence": "שורה אחת של ראיה",
                                 "owner_steps": "לפתוח את Cloud Run"})
        self.assertIn("• שורה אחת של ראיה", shown)
        self.assertIn("1. לפתוח את Cloud Run", shown)
        self.assertNotIn("• ש\n", shown)

    def test_the_report_is_stored_as_lists_and_the_chat_reads_either(self):
        T.DB.tables.clear()
        turn = op._Turn("admin")
        op.run_tool("write_report", {"title": "t", "summary_he": "s", "cause_he": "c", "evidence": "ראיה א\nראיה ב"}, turn)
        self.assertEqual(turn.cards[0]["report"]["evidence"], ["ראיה א", "ראיה ב"])
        self.assertEqual(turn.cards[0]["report"]["owner_steps"], [])
        js = B._src("dashboard", "assets", "itzik-chat.js")
        self.assertIn("function asList(v)", js)
        self.assertNotIn("r.evidence.map", js)
        self.assertNotIn("r.owner_steps.map", js)


class TheMergeCode(unittest.TestCase):
    def test_no_merge_code_is_sent_while_it_could_not_be_used(self):
        from core import operator_gate, operator_github as gh
        change = {"id": "abcdef1234", "status": "pr_open", "head_sha": "a" * 40, "pr_number": 7, "title": "t", "files": []}
        sent, saved = [], {n: getattr(m, n) for m, n in ((operator_changes, "get"), (gh, "checks"), (operator_gate, "request_code"),
                                                           (operator_actions, "audit"))}
        operator_changes.get = lambda cid: dict(change)
        operator_gate.request_code = lambda *a, **k: sent.append(a) or {"gate_id": "g"}
        operator_actions.audit = lambda *a, **k: None
        try:
            for state in ("pending", "failed"):
                gh.checks = lambda sha, s=state: {"state": s, "runs": []}
                with self.assertRaises(operator_changes.ChangeError) as e:
                    operator_changes.request_code("abcdef1234", "merge_deploy", "fp", "admin")
                self.assertEqual(e.exception.code, "ERR_TESTS_" + state.upper())
            self.assertEqual(sent, [])                                             # no email, so no code to burn
            gh.checks = lambda sha: {"state": "passed", "runs": []}
            self.assertEqual(operator_changes.request_code("abcdef1234", "merge_deploy", "fp", "admin"), {"gate_id": "g"})
            self.assertEqual(len(sent), 1)
        finally:
            operator_changes.get, gh.checks = saved["get"], saved["checks"]
            operator_gate.request_code, operator_actions.audit = saved["request_code"], saved["audit"]

    def test_every_refusal_comes_before_the_code_is_spent(self):
        body = B._src("core", "operator_changes.py").split("def merge_and_deploy(", 1)[1].split("\ndef ", 1)[0]
        gate = body.index("_gate(change, \"merge_deploy\"")
        for check in ("gh.pr_state(", "ERR_PR_CHANGED", "gh.checks(", "ERR_TESTS_"):
            self.assertLess(body.index(check), gate, check)

    def test_a_failed_approval_empties_the_box_and_says_why(self):
        js = B._src("dashboard", "assets", "itzik-chat.js")
        handler = js.split("ok.onclick = async () => {", 1)[1].split("r2.appendChild(inp)", 1)[0]
        self.assertIn("inp.value = '';", handler)
        self.assertIn("const CODE_STILL_LIVE = ['ERR_GATE_WRONG', 'ERR_TESTS_PENDING'];", js)
        self.assertIn("keepGate(key, null); r2.remove(); release();", handler)     # a dead code: the box goes, a new code is offered
        self.assertIn("const release = () => { delete s.dataset.engaged; b.disabled = false; };", js)
        self.assertIn("הקוד לא נוצל והוא עדיין בתוקף", handler)
        self.assertNotIn("נסה שוב בעוד דקה", js)


if __name__ == "__main__":
    unittest.main()
