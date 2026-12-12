"""Repair history with what each fix cost, and what an agent can do in a call (the owner, 2026-12-12).

- core/repair_history: one row per fault, from raised to closed: who raised it, who handled it, how long it sat, the
  state now, what the fix changed, and its cost. A cost is measured or it is "not measured" - never a zero.
- Shown in two places from ONE renderer: the operator's page (all clients) and every client's Control Room tab.
- core/voice_capabilities: the written chat's own action list, and what a call does with each.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import repair_history as rh  # noqa: E402
from core import voice_mode  # noqa: E402


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _request(rid, client_id, status="done", **more):
    row = {"id": rid, "at": "2026-12-10T08:00:00+00:00", "requester": "lior", "receiver": "itzik",
           "kind": "technical_problem", "client_id": client_id, "why": "music does not start",
           "params": {"what": "The music card fails with a 500"}, "status": status,
           "result": {}, "closed_at": "2026-12-10T09:30:00+00:00" if status != "waiting" else None}
    row.update(more)
    return row


def _cost_row(ref, usd, action="repair", tokens=True, category="claude_operator"):
    details = {"action": action, "action_ref": ref, "usd": usd}
    if tokens:
        details.update(input_tokens=1000, output_tokens=200)
    return {"id": 1, "client_id": None, "category": category, "amount": usd * 3.4, "details": details,
            "created_at": "2026-12-10T08:40:00+00:00"}


class Cases(unittest.TestCase):
    def setUp(self):
        self.saved = {n: getattr(rh, n) for n in ("_requests", "_queue", "_changes", "_messages", "_cost_rows",
                                                  "_unopened", "_rate")}
        self.requests, self.queue, self.changes = [], {"queue": [], "shipping": []}, []
        self.messages, self.costs, self.gaps, self.rate = [], [], [], {"unit": None}
        rh._requests = lambda: self.requests
        rh._queue = lambda: self.queue
        rh._changes = lambda: self.changes
        rh._messages = lambda: self.messages
        rh._cost_rows = lambda: self.costs
        rh._unopened = lambda: self.gaps
        rh._rate = lambda: self.rate

    def tearDown(self):
        for name, fn in self.saved.items():
            setattr(rh, name, fn)

    def test_a_fault_is_followed_from_raised_to_deployed(self):
        self.requests = [_request("r1", 27, result={"answer": "Found a missing key check and fixed it.",
                                                    "change_id": "abc1234567", "started_at": "2026-12-10T08:20:00+00:00",
                                                    "code_change": "merged and DEPLOYED"})]
        self.changes = [{"id": "abc1234567", "title": "Music key check", "what_he": "בדיקת מפתח", "status": "deployed",
                         "files": ["core/production_house.py"], "pr_url": "https://github.com/x/y/pull/1",
                         "created_at": "2026-12-10T08:45:00+00:00", "updated_at": "2026-12-10T09:20:00+00:00",
                         "autonomous": True}]
        case = rh.view()["cases"][0]
        self.assertEqual(case["state"], "fixed_and_deployed")
        self.assertFalse(case["open"])
        self.assertEqual((case["raised_by"], case["raised_by_name"], case["handled_by"]), ("agent", "lior", "itzik"))
        self.assertEqual(case["client_id"], 27)
        self.assertEqual(case["waited_seconds"], 20 * 60)          # raised 08:00, picked up 08:20
        self.assertEqual(case["took_seconds"], 90 * 60)            # closed 09:30
        self.assertEqual(case["change"]["files"], ["core/production_house.py"])
        self.assertEqual([e["what"] for e in case["events"]],
                         ["raised", "picked_up", "change_proposed", "change_deployed", "closed"])
        self.assertIn("500", case["what_broke"])

    def test_the_cost_is_every_row_recorded_while_it_was_worked(self):
        self.requests = [_request("r1", 27)]
        self.costs = [_cost_row("r1", 0.40), _cost_row("r1", 0.25),
                      _cost_row("r1", 0.05, action="repair_answer", category="claude_support"),
                      _cost_row("other", 9.0)]
        self.rate = {"unit": 0.10}
        out = rh.view()
        cost = out["cases"][0]["cost"]
        self.assertEqual(cost["basis"], "cost_rows")
        self.assertAlmostEqual(cost["usd"], 0.70)
        self.assertEqual(cost["model_calls"], 3)
        self.assertAlmostEqual(cost["credits"], 7.0)
        self.assertAlmostEqual(cost["parts"]["answer_to_the_client"], 0.05)
        self.assertAlmostEqual(out["totals"]["usd"], 0.70)
        self.assertAlmostEqual(out["totals"]["credits"], 7.0)
        self.assertTrue(out["rate_set"])

    def test_no_measurement_is_said_and_is_never_a_zero(self):
        self.requests = [_request("r1", 27), _request("r2", 27, result={"run": {"cost_usd": 0.3, "calls": 4}})]
        out = rh.view()
        by_id = {c["id"]: c for c in out["cases"]}
        self.assertEqual(by_id["request:r1"]["cost"]["basis"], "not_measured")
        self.assertIsNone(by_id["request:r1"]["cost"]["usd"])
        self.assertEqual(by_id["request:r2"]["cost"]["basis"], "operator_run")
        self.assertIsNone(by_id["request:r2"]["cost"]["credits"])     # the unit is not set: no credit count at all
        self.assertEqual(out["totals"]["cost_not_measured_cases"], 1)
        self.assertAlmostEqual(out["totals"]["usd"], 0.3)
        self.assertIsNone(out["totals"]["credits"])
        self.assertFalse(out["rate_set"])

    def test_an_old_fault_takes_the_operators_own_measurement_of_that_run(self):
        self.requests = [_request("r9", 27)]
        self.messages = [
            {"id": 11, "role": "operator", "kind": "message", "content": "מצאתי", "cards": [],
             "created_at": "2026-12-10T08:31:00+00:00", "meta": {"metrics": {"cost_usd": 0.42, "calls": 6, "seconds": 80}}},
            {"id": 10, "role": "owner", "kind": "message", "cards": [], "created_at": "2026-12-10T08:30:00+00:00",
             "content": "Agent: lior. Client: 27. Request id: r9.\nThe agent hit a technical problem", "meta": {}}]
        case = rh.view()["cases"][0]
        self.assertEqual(case["cost"]["basis"], "operator_run")
        self.assertAlmostEqual(case["cost"]["usd"], 0.42)
        self.assertEqual(case["picked_up_at"], "2026-12-10T08:31:00+00:00")

    def test_states_that_are_still_open(self):
        self.requests = [_request("q1", 27, status="waiting"), _request("w1", 5, result={"change_id": "c000000001"}),
                         _request("f1", 5, status="failed", result={"error": "Timeout"})]
        self.queue = {"queue": [{"request_id": "q1"}], "shipping": []}
        self.changes = [{"id": "c000000001", "title": "t", "status": "proposed", "files": ["a.py"],
                         "created_at": "2026-12-10T08:45:00+00:00", "autonomous": True}]
        states = {c["id"]: (c["state"], c["open"]) for c in rh.view()["cases"]}
        self.assertEqual(states["request:q1"], ("queued", True))
        self.assertEqual(states["request:w1"], ("change_waits_for_owner", True))
        self.assertEqual(states["request:f1"], ("failed", False))
        self.assertEqual([c["id"] for c in rh.view(only_open=True)["cases"]].count("request:f1"), 0)

    def test_one_client_sees_only_its_own_and_a_fault_nobody_works_on_is_shown(self):
        self.requests = [_request("a", 27), _request("b", 5)]
        self.gaps = [{"client_id": 27, "id": "g1", "status": "not_opened", "persona": "media", "at": "2026-12-11T10:00:00+00:00",
                      "question": "make me a theme song", "gap": "no music action", "why": "queue unreadable"}]
        out = rh.view(27)
        self.assertEqual({c["client_id"] for c in out["cases"]}, {27})
        gap = next(c for c in out["cases"] if c["kind"] == "nothing_open")
        self.assertEqual((gap["state"], gap["handled_by"], gap["raised_by_name"]), ("nothing_open", "", "lior"))
        self.assertTrue(gap["open"])
        self.assertEqual(len(rh.view(5)["cases"]), 1)

    def test_a_change_the_owner_raised_is_a_case_of_its_own(self):
        self.changes = [{"id": "d000000002", "title": "Fix the header", "why_he": "הכותרת נשברה", "status": "deployed",
                         "files": ["dashboard/index.html"], "created_at": "2026-12-09T10:00:00+00:00",
                         "updated_at": "2026-12-09T10:30:00+00:00"}]
        self.messages = [{"id": 5, "role": "operator", "kind": "message", "content": "הנה", "created_at": "2026-12-09T10:00:00+00:00",
                          "cards": [{"type": "change", "change": {"id": "d000000002"}}],
                          "meta": {"metrics": {"cost_usd": 1.2, "calls": 9}}}]
        case = rh.view()["cases"][0]
        self.assertEqual((case["kind"], case["raised_by"], case["state"]), ("owner_change", "owner", "fixed_and_deployed"))
        self.assertEqual(case["cost"]["basis"], "proposing_turn")
        self.assertAlmostEqual(case["cost"]["usd"], 1.2)

    def test_an_unreadable_source_is_named_not_hidden(self):
        def broken():
            raise RuntimeError("db down")
        rh._cost_rows = broken
        self.requests = [_request("r1", 27)]
        out = rh.view()
        self.assertTrue(any("cost rows" in u for u in out["unread"]))
        self.assertEqual(len(out["cases"]), 1)


class Wiring(unittest.TestCase):
    def test_the_operators_work_on_a_fault_is_labelled_with_its_request(self):
        src = _src("core", "technical_escalation.py")
        self.assertIn('with cost_action(REPAIR_ACTION, ref=str(item.get("request_id") or "")):', src)
        self.assertIn('with cost_action(REPAIR_ANSWER_ACTION, ref=str(item.get("request_id") or "")):', src)
        self.assertIn('"started_at": started_at', src)

    def test_the_module_reads_only_and_reaches_no_client(self):
        src = _src("core", "repair_history.py")
        for word in (".insert(", ".update(", ".delete(", ".upsert(", "log_communication", "_write(", "_save("):
            self.assertNotIn(word, src, word)

    def test_two_routes_one_renderer(self):
        api = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/operator/repairs")', api)
        self.assertIn('@app.get("/api/admin/control-room/{client_id}/repairs")', api)
        after = api.split('@app.get("/api/admin/control-room/{client_id}/repairs")', 1)[1][:700]
        self.assertIn("_require_admin(request)", after)
        for page in (("dashboard", "admin", "index.html"), ("dashboard", "admin", "operator", "index.html")):
            html = _src(*page)
            self.assertIn("/assets/repair-history.js", html)
            self.assertIn("RepairHistory.render(", html)
        admin = _src("dashboard", "admin", "index.html")
        self.assertIn('data-pane="repairs"', admin)
        self.assertIn("['repairs', 'תיקונים']", admin)
        self.assertIn('id="crRepairs"', admin)

    def test_the_renderer_never_writes_html_from_data_and_never_shows_zero_for_unmeasured(self):
        js = _src("dashboard", "assets", "repair-history.js")
        self.assertNotIn("innerHTML", js)
        self.assertIn("'לא נמדד'", js)
        self.assertNotIn("fetch(", js)


class VoiceCapabilities(unittest.TestCase):
    def test_the_spoken_note_says_the_actions_are_still_his(self):
        self.assertIn("YOUR ACTIONS ARE ALL STILL YOURS IN A CALL", voice_mode.NOTE)
        self.assertIn("Never say you have no action", voice_mode.NOTE)
        self.assertIn("Nothing is approved, cancelled, stopped or started by voice", voice_mode.NOTE)

    def test_a_card_opened_in_a_call_is_said_plainly_by_code(self):
        from core import voice_session as vs
        waits = vs.spoken("הכנתי שיר של חצי דקה.", [{"status": "proposed", "action": "create_music"}], "he")
        self.assertEqual(waits, "הכנתי שיר של חצי דקה. " + vs.CARD_LINES["waits"]["he"])
        for word in ("מחכה לך בצ'אט", "לחיצה אחת"):
            self.assertIn(word, vs.CARD_LINES["waits"]["he"])
        self.assertEqual(vs.card_line([{"status": "running"}], "en"), vs.CARD_LINES["started"]["en"])
        self.assertEqual(vs.card_line([{"status": "awaiting_staff"}], "ru"), vs.CARD_LINES["team"]["ru"])
        # a waiting card beside a running one: the click is what the client must know
        self.assertEqual(vs.card_line([{"status": "running"}, {"status": "proposed"}], "fr"), vs.CARD_LINES["waits"]["fr"])
        self.assertEqual(vs.card_line([{"type": "change"}]), vs.CARD_IN_CHAT)        # the operator's own cards
        self.assertEqual(vs.card_line([]), "")
        for kind, table in vs.CARD_LINES.items():
            self.assertEqual(set(table), {"he", "en", "fr", "ar", "ru"}, kind)
        # nothing is approved by voice: the started line is only for work that starts by itself
        self.assertNotIn("אישר", "".join(t["he"] for t in vs.CARD_LINES.values()))
        self.assertIn("a fixed sentence is spoken right after your", voice_mode.NOTE)

    def test_the_check_uses_the_chats_own_functions_and_is_admin_key_only(self):
        src = _src("core", "voice_capabilities.py")
        for call in ("client_state.snapshot(", 'agent_actions.available(int(client_id), "client_chat"',
                     "agent_actions.for_persona(", "reply_guards.card_allowed("):
            self.assertIn(call, src)
        for word in ("propose(", "decide(", "safe_claude_json_call", ".insert(", "log_communication"):
            self.assertNotIn(word, src, word)
        api = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/agent-capabilities/{client_id}", dependencies=[Depends(_require_admin_key)])', api)
        sh = _src("scripts", "agent_capabilities.sh")
        self.assertIn("load_admin_key", sh)
        self.assertNotIn("echo \"$AK\"", sh)
        self.assertNotIn("\r", sh)

    def test_what_a_call_does_with_each_kind_of_action(self):
        from core import voice_capabilities as vc
        self.assertEqual(vc._in_a_call("x", {"approver": "none"}, {}), "starts_by_itself")
        self.assertEqual(vc._in_a_call("x", {"approver": "staff"}, {}), "staff_request")
        self.assertEqual(vc._in_a_call("x", {"approver": "client"}, {"runs_on_ask": True}), "runs_on_ask_in_writing_only")
        self.assertEqual(vc._in_a_call("x", {"approver": "client"}, {}), "opens_card_waits_for_written_click")


if __name__ == "__main__":
    unittest.main()
