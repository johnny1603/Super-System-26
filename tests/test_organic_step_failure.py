"""A research step that did not finish (client 27, 2026-12-06): the client reads what HAPPENED, and the reason is kept.

- a step that broke is run once more; only then does the client read "on the second try too";
- a stop the code decided (PlanError) or a report that was not written ran ONCE: the line never claims a second try;
- the reason, the step, the number of runs and the raising frame are kept on the plan's row and in the owner's alert.
"""
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import organic_plan, organic_plan_actions  # noqa: E402


class Failed(Exception):
    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.code = code


class AStepThatDidNotFinish(unittest.TestCase):
    def setUp(self):
        self.saved = {n: getattr(organic_plan, n) for n in ("current", "advance", "_store")}
        self.value, self.alerts, self.calls = {}, [], 0
        organic_plan.current = lambda cid: dict(self.value)
        organic_plan._store = lambda cid, value: self.value.update(value) or dict(self.value)
        aa = types.SimpleNamespace(
            _txt=lambda he, en, fr, ar, ru: {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru},
            _pick=lambda table, lang: table.get(lang) or table["he"], ActionFailed=Failed,
            _run_stopped=lambda: False, _log=lambda *a, **k: None, _alert=self.alerts.append, _lang=lambda cid: "he")
        self.spec = organic_plan_actions.build(aa)["advance_organic_plan"]

    def tearDown(self):
        for name, fn in self.saved.items():
            setattr(organic_plan, name, fn)

    def run_it(self, breaks_with):
        def advance(cid, lang):
            self.calls += 1
            raise breaks_with
        organic_plan.advance = advance
        with self.assertRaises(Failed) as caught:
            self.spec["run"](27, {}, None, row={"language": "he"})
        return caught.exception.code

    def test_a_step_that_broke_twice_says_so_and_keeps_the_reason(self):
        code = self.run_it(KeyError("domain"))
        self.assertEqual((code, self.calls), ("error", 2))
        self.assertIn("בניסיון שני", self.spec["refusals"]["error"]["he"])
        kept = self.value["last_failure"]
        self.assertEqual((kept["step"], kept["runs"], kept["final"]), ("state", 2, True))
        self.assertIn("KeyError", kept["reason"])
        self.assertIn("test_organic_step_failure.py", kept["where"])
        self.assertTrue(any("'state'" in a and "2 run(s)" in a and "KeyError" in a for a in self.alerts))

    def test_a_stop_the_code_decided_ran_once_and_never_claims_a_second_try(self):
        code = self.run_it(organic_plan.PlanError("no_candidates"))
        self.assertEqual((code, self.calls), ("stopped", 1))
        for lang, text in self.spec["refusals"]["stopped"].items():
            self.assertTrue(text, lang)
        self.assertNotIn("שני", self.spec["refusals"]["stopped"]["he"])
        self.assertNotIn("second", self.spec["refusals"]["stopped"]["en"])
        self.assertEqual((self.value["last_failure"]["reason"], self.value["last_failure"]["runs"]), ("no_candidates", 1))

    def test_a_report_that_was_not_written_ran_once(self):
        from core import seo_report
        code = self.run_it(seo_report.ReportError("writing_failed", "empty report"))
        self.assertEqual((code, self.calls), ("stopped", 1))
        self.assertIn("empty report", self.value["last_failure"]["reason"])

    def test_a_refused_web_search_is_named_and_never_ends_as_no_candidates(self):
        # production, client 27, 2026-12-05: "keyword search failed (BadRequestError)" then "stopped (no_candidates)"
        class BadRequestError(Exception):
            status_code = 400
            message = "tools.0: something the provider said, key sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
        words = organic_plan._failure_words(BadRequestError("x"))
        self.assertTrue(words.startswith("BadRequestError 400: tools.0: something the provider said"))
        self.assertNotIn("sk-ant-api03-AAAA", words)                                          # never a key in a log or an alert
        code = self.run_it(organic_plan.PlanError("search_failed", words))
        self.assertEqual(code, "stopped")
        self.assertIn("search_failed: BadRequestError 400", self.value["last_failure"]["reason"])
        self.assertIn("search_failed: BadRequestError 400", self.alerts[-1])
        src = open(os.path.join(ROOT, "core", "organic_plan.py"), encoding="utf-8").read()
        body = src.split("def research_keywords(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('raise PlanError("search_failed", search_failure)', body)
        self.assertLess(body.index('raise PlanError("search_failed"'), body.index('raise PlanError("no_candidates")'))
        self.assertIn('value["research"]["search"] = {"state": "failed"', body)               # a research without its search says so

    def test_keeping_the_reason_never_breaks_the_run(self):
        organic_plan._store = lambda cid, value: (_ for _ in ()).throw(RuntimeError("store down"))
        self.assertEqual(self.run_it(organic_plan.PlanError("state_first")), "stopped")


if __name__ == "__main__":
    unittest.main()
