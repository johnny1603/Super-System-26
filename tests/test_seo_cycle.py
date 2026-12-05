"""The three-month cycle of the organic work: the baseline, the end-of-period review "what changed in three months",
a missed goal said with its number (docs/SEO-METHOD.md "The three-month cycle", core/seo_cycle).

    python tests/test_seo_cycle.py
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import seo_cycle as cy, seo_review as sr        # noqa: E402

START = datetime(2026, 9, 1, 8, 0, tzinfo=timezone.utc)


def snap(positions=None, topics=None, players=(), types=None, pages=10, state="B", plan=None):
    return {"at": "x", "state": state,
            "audit": ({"state": "measured", "built_at": "a", "positions": positions, "site_pages": pages} if positions is not None
                      else {"state": "not_measured", "why": "no audit is stored"}),
            "field": {"topics": topics or {}, "players": list(players), "result_types": types or {}}, "plan": plan or []}


def found(n):
    return {"kind": "decided", "position": n}


MISSING = {"kind": "not_found", "depth": 30}


class TheComparison(unittest.TestCase):
    def test_what_moved_in_positions_site_and_field(self):
        a = snap({"gifts": found(14), "mugs": found(5), "cards": MISSING, "boxes": found(9)}, {"gifts": 1000, "mugs": 500}, ["a.co.il", "b.co.il"],
                 {"gifts": ["images"]}, pages=10)
        b = snap({"gifts": found(8), "mugs": found(5), "cards": found(22), "boxes": MISSING}, {"gifts": 1300, "mugs": 480, "new": 90}, ["b.co.il", "c.co.il"],
                 {"gifts": ["images", "local_pack"]}, pages=16)
        got = cy.compare(a, b)
        self.assertEqual(got["positions"]["moved"], [{"phrase": "gifts", "from": 14, "to": 8, "by": 6}])
        self.assertEqual([r["phrase"] for r in got["positions"]["unchanged"]], ["mugs"])
        self.assertEqual(got["positions"]["entered"][0]["was"], "not found in the first 30")
        self.assertEqual(got["positions"]["left"][0]["phrase"], "boxes")
        self.assertEqual((got["site"]["pages_from"], got["site"]["pages_to"]), (10, 16))
        field = got["field"]
        self.assertEqual((field["new_players"], field["dropped_players"]), (["c.co.il"], ["a.co.il"]))
        self.assertEqual(field["demand_rose"], [{"topic": "gifts", "from": 1000, "to": 1300}])
        self.assertEqual(field["demand_fell"], [])                                         # 4% is not a move
        self.assertEqual(field["new_result_types"], [{"topic": "gifts", "new": ["local_pack"]}])
        self.assertEqual(field["new_topics"], ["new"])

    def test_a_side_that_was_not_measured_is_never_no_change(self):
        got = cy.compare(snap(), snap({"gifts": found(8)}, {"gifts": 100}))
        self.assertEqual(got["positions"]["state"], "not_measured")
        self.assertEqual(got["field"]["state"], "not_measured")


class TheGoals(unittest.TestCase):
    def test_met_or_missed_with_the_measured_number(self):
        goals = cy.clean_goals([{"what": "gifts in the first 10", "phrase": "gifts", "target_position": 10, "internal": {"aim": 6}},
                                {"what": "cards in the first 30", "phrase": "cards", "target_position": 30},
                                {"what": "the launch set is live", "kind": "site_live"},
                                {"what": "four posts a week", "target": 4}])
        self.assertNotIn("internal", goals[0])
        end = snap({"gifts": found(14), "cards": MISSING})
        got = {g["id"]: g for g in cy.goal_results(goals, end, {"g3": True, "g4": 3})}
        self.assertEqual((got["g1"]["met"], got["g1"]["measured"]), (False, 14))
        self.assertEqual((got["g2"]["met"], got["g2"]["measured"]), (False, "not found in the first 30"))
        self.assertIs(got["g3"]["met"], True)
        self.assertEqual((got["g4"]["met"], got["g4"]["measured"]), (False, 3))
        unknown = cy.goal_results(goals[:1], snap())[0]
        self.assertEqual((unknown["met"], unknown["state"]), (None, "not_measured"))       # not measured is never met and never missed

    def test_the_plan_report_never_assumes_done(self):
        got = cy.plan_report([{"id": "a", "what": "x"}, {"id": "b", "what": "y"}, {"id": "c", "what": "z"}],
                             {"a": {"done": True}, "b": {"done": False, "why": "the client did not send the photos"}})
        self.assertEqual([(r["state"], r.get("why")) for r in got],
                         [("done", None), ("not_done", "the client did not send the photos"), ("not_reported", None)])


class TheReview(unittest.TestCase):
    def period(self):
        goals = cy.clean_goals([{"what": "gifts in the first 10", "phrase": "gifts", "target_position": 10}])
        return {"n": 1, "starts": "s", "ends": "e", "goals": goals, "directions": [{"topic": "big", "is_goal": False}],
                "baseline": snap({"gifts": found(20)}, {"gifts": 1000}, state="A", plan=[{"id": "p1", "what": "build"}])}

    def test_the_review_states_a_missed_goal_plainly(self):
        review = cy.build_review(self.period(), snap({"gifts": found(14)}, {"gifts": 1000}), {"p1": {"done": True}},
                                 state_now={"state": "B", "evidence": ["connected"]})
        self.assertEqual([(g["what"], g["measured"]) for g in review["missed"]], [("gifts in the first 10", 14)])
        self.assertTrue(review["state"]["moved_to_regular_track"])                         # started with no site, the site now ranks
        self.assertIn("account manager", review["refund_rule"])
        self.assertEqual(sr.period_checks(review), [])

    def test_the_reviewer_fails_a_review_that_omits_or_softens_a_missed_goal(self):
        review = cy.build_review(self.period(), snap({"gifts": found(14)}, {"gifts": 1000}))
        omitted = {**review, "goals": []}
        self.assertEqual([r["check"] for r in sr.period_checks(omitted)], ["missed_goal_omitted"])
        softened = {**review, "goals": [{**review["goals"][0], "measured": None}]}
        self.assertEqual([r["check"] for r in sr.period_checks(softened)], ["missed_goal_omitted"])
        vague = {**review, "goals": [{"id": "g1", "what": "gifts", "met": None}]}
        self.assertEqual([r["check"] for r in sr.period_checks(vague)], ["missed_goal_omitted"])
        asked = []
        saved, sr._sign_work = sr._sign_work, lambda kind, cid, work: asked.append(kind) or {"sign": True}
        try:
            self.assertFalse(sr.review_period(1, omitted, alert=False)["passed"])
            self.assertTrue(sr.review_period(1, review, alert=False)["passed"])
            self.assertEqual(asked, ["period_review"])
        finally:
            sr._sign_work = saved


class TheEndOfThePeriod(unittest.TestCase):
    def setUp(self):
        self.store, self.reruns = {}, []
        self.saved = cy.stored, cy._store, cy.due, cy._rerun, cy._load, cy._classify, cy.agreed_results, sr._sign_work
        cy.stored = lambda cid: self.store.setdefault(cid, {})
        cy._store = lambda cid, value: self.store.__setitem__(cid, value)
        cy._rerun = lambda cid, state: self.reruns.append((cid, state)) or {"started": True, "run": "r1", "kind": "research"}
        cy._load = lambda cid: ({}, {}, {})
        cy._classify = lambda cid: {"state": "B", "evidence": ["connected"]}
        cy.agreed_results = lambda cid: [{"id": "quarter:posts_per_week", "what": "posts_per_week", "target": 3, "met": False, "measured": 1}]
        sr._sign_work = lambda kind, cid, work: {"sign": True}

        def due(now=None):
            out = []
            for cid, value in self.store.items():
                last = (value.get("periods") or [{}])[-1]
                if last.get("ends") and not (last.get("review") or {}).get("built_at") and cy._when(last["ends"]) <= now:
                    out.append({"client_id": cid, "n": last["n"], "ends": last["ends"], "rerun": last.get("rerun") or {}})
            return out
        cy.due = due

    def tearDown(self):
        cy.stored, cy._store, cy.due, cy._rerun, cy._load, cy._classify, cy.agreed_results, sr._sign_work = self.saved

    def test_a_period_is_three_months_and_holds_its_baseline(self):
        opened = cy.open_period(7, [{"what": "gifts in the first 10", "phrase": "gifts", "target_position": 10}],
                                [{"topic": "big"}], START.isoformat(), base=snap({"gifts": found(20)}, state="D"))
        period = opened["period"]
        self.assertEqual(cy._when(period["ends"]) - cy._when(period["starts"]), timedelta(days=90))
        self.assertEqual(period["directions"], [{"topic": "big", "is_goal": False}])       # a direction is never a goal
        self.assertEqual(cy.open_period(7, [], start=(START + timedelta(days=5)).isoformat(), base=snap())["why"], "a_period_is_open")

    def test_the_tick_reruns_the_research_then_builds_the_review_for_the_owner(self):
        cy.open_period(7, [{"what": "gifts in the first 10", "phrase": "gifts", "target_position": 10}], start=START.isoformat(),
                       base=snap({"gifts": found(20)}, state="D"))
        cy.open_period(8, [], start=START.isoformat(), base=snap())
        self.assertEqual(cy.run_due(START + timedelta(days=30)), {"rerun": [], "reviewed": [], "waiting": [], "errors": []})
        night = START + timedelta(days=91)
        first = cy.run_due(night)
        self.assertEqual((first["rerun"], first["waiting"]), ([7], [8]))                    # one client a night
        self.assertEqual(self.reruns, [(7, "D")])
        self.assertEqual(cy.run_due(night + timedelta(minutes=5))["rerun"], [8])
        later = cy.run_due(night + timedelta(days=1))
        self.assertEqual([r["client_id"] for r in later["reviewed"]], [7, 8])
        review = self.store[7]["periods"][-1]["review"]
        self.assertFalse(review["released"])                                               # nothing reaches the client from here
        self.assertEqual(review["state"]["now"], "B")
        self.assertIn("quarter:posts_per_week", [g["id"] for g in review["missed"]])        # the agreed goal, by its own rule, with its number
        self.assertEqual(review["not_measured"][0]["id"], "g1")
        self.assertEqual(cy.run_due(night + timedelta(days=2)), {"rerun": [], "reviewed": [], "waiting": [], "errors": []})

    def test_the_module_sends_nothing_to_a_client(self):
        with open(os.path.join(ROOT, "core", "seo_cycle.py"), encoding="utf-8") as f:
            source = f.read()
        for call in ("log_communication(", "destinations.mark(", "agent_actions.propose", "live_positions(", "queue_crawl("):
            self.assertNotIn(call, source, call)
        with open(os.path.join(ROOT, "core", "api_server.py"), encoding="utf-8") as f:
            self.assertIn('"/api/seo-cycle/run-due", dependencies=_admin_only)', f.read())
        with open(os.path.join(ROOT, "scripts", "schedule_jobs.sh"), encoding="utf-8") as f:
            self.assertIn('job seo-cycle-review GET "20 4 * * *" "/api/seo-cycle/run-due" active', f.read())
        self.assertNotIn("released=True", source.replace(" ", ""))                       # a review is the owner's until he says otherwise


if __name__ == "__main__":
    unittest.main()
