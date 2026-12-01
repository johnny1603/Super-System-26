"""The commitment is the quarter, not the campaign (2026-12-01,
knowledge/client-governance.md §4-§5, core/campaign_verdict).

- a campaign stopped in time is LEARNING: reported as what it taught and where
  the budget moves, with no apology;
- budget that ran past our own limit before anyone acted is NEGLIGENCE: said
  plainly and apologised for;
- the line between them is in code (days and spend), never a prompt's taste;
- an account that is not measuring is never judged;
- every scenario says it is a plan and that the commitment is the three-month target.
"""
import json
import os
import sys
import unittest
from datetime import date, timedelta

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import campaign_verdict as cv, scenario_model as sm  # noqa: E402

DAY0 = date(2026, 12, 1)


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def campaign(status="ENABLED", cost=300.0, conversions=0, clicks=70):
    return {"id": "111", "name": "ארונות מטבח", "status": status,
            "last7": {"cost": cost, "conversions": conversions, "clicks": clicks, "impressions": 4000}}


class Base(unittest.TestCase):
    def setUp(self):
        self.rows, self.alerts, self.budget = {}, [], 3000.0
        saved = (cv._read, cv._write, cv._monthly_budget, cv._alert)
        self.addCleanup(lambda: [setattr(cv, n, f) for n, f in zip(("_read", "_write", "_monthly_budget", "_alert"), saved)])
        cv._read = lambda cid: json.loads(json.dumps(self.rows.get(cid, {})))
        cv._write = lambda cid, value: self.rows.__setitem__(cid, json.loads(json.dumps(value)))
        cv._monthly_budget = lambda cid: self.budget
        cv._alert = lambda lines: self.alerts.extend(lines)

    def run_days(self, days, cost=300.0, clicks=70, measuring="measuring"):
        """A campaign that keeps underperforming, scanned daily for `days` days after it is first seen."""
        for i in range(days + 1):
            cv.observe(27, "google_ads", [campaign(cost=cost, clicks=clicks)], measuring, DAY0 + timedelta(days=i))

    def stop(self, after_days):
        return cv.observe(27, "google_ads", [campaign(status="PAUSED")], "measuring", DAY0 + timedelta(days=after_days))

    def closed(self):
        return self.rows[27]["closed"][-1]


class TheLine(Base):
    def test_the_line_is_days_and_spend(self):
        self.assertEqual(cv.judge(14, 1500, 3000)["kind"], "learning")           # exactly at both limits
        self.assertEqual(cv.judge(15, 200, 3000)["over"], ["days"])
        self.assertEqual(cv.judge(9, 1501, 3000)["over"], ["spend"])
        self.assertEqual(cv.judge(20, 5000, 3000)["kind"], "negligence")
        unknown = cv.judge(9, 99999, None)                                       # no budget on record: days alone, and it says so
        self.assertEqual((unknown["kind"], unknown["spend_limit"]), ("learning", None))
        self.assertEqual((cv.LEARNING_MAX_DAYS, cv.LEARNING_MAX_SPEND_SHARE, cv.WARN_AT_DAYS), (14, 0.5, 10))

    def test_what_underperforming_means(self):
        self.assertTrue(cv.underperforming(campaign(), "measuring"))
        self.assertFalse(cv.underperforming(campaign(cost=100), "measuring"))                # too little spent to say anything
        self.assertFalse(cv.underperforming(campaign(conversions=1), "measuring"))
        self.assertFalse(cv.underperforming(campaign(status="PAUSED"), "measuring"))
        for state in ("not_measured", "configured_silent", "unknown", None):               # nobody is counting: not a campaign's failure
            self.assertFalse(cv.underperforming(campaign(), state), state)
            self.assertEqual(cv.observe(27, "google_ads", [campaign()], state, DAY0)["opened"], [])

    def test_stopped_in_time_is_learning(self):
        self.run_days(3)
        self.assertEqual(self.stop(4)["closed"], ["google_ads:111"])
        entry = self.closed()
        self.assertEqual((entry["kind"], entry["days"], entry["over"]), ("learning", 11, []))   # the week that showed it + 4 days
        self.assertAlmostEqual(entry["spent"], 300 + 3 * 300 / 7, places=1)
        self.assertEqual(self.rows[27]["watching"], {})

    def test_left_running_is_negligence(self):
        self.run_days(9)
        self.stop(10)
        entry = self.closed()
        self.assertEqual((entry["kind"], entry["days"], entry["over"]), ("negligence", 17, ["days"]))

    def test_too_much_spent_is_negligence_even_when_fast(self):
        self.run_days(4, cost=2400)
        self.stop(5)
        self.assertEqual((self.closed()["kind"], self.closed()["over"]), ("negligence", ["spend"]))

    def test_a_campaign_that_recovers_is_not_reported(self):
        self.run_days(2)
        cv.observe(27, "google_ads", [campaign(conversions=2)], "measuring", DAY0 + timedelta(days=3))
        self.assertEqual((self.rows[27]["watching"], self.rows[27].get("closed")), ({}, []))

    def test_the_owner_is_warned_while_it_is_still_learning_and_again_past_the_line(self):
        self.run_days(2)
        self.assertEqual(self.alerts, [])
        self.run_days(3)                                                         # day 10 of the window
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("within 4 day(s)", self.alerts[0])
        self.run_days(7)
        self.assertEqual(len(self.alerts), 1)                                    # not again until the line
        self.run_days(8)
        self.assertEqual(len(self.alerts), 2)
        self.assertIn("PAST THE LINE (days)", self.alerts[1])
        self.run_days(12)
        self.assertEqual(len(self.alerts), 2)


class TheWords(Base):
    def test_learning_is_a_professional_redirecting_not_an_apology(self):
        self.run_days(3)
        self.stop(4)
        text = cv.report(self.closed(), "he")
        self.assertTrue(text.startswith("הקמפיין ״ארונות מטבח״ לא הוכיח את עצמו, ועצרנו אותו. הוא רץ 11 ימים ועלה כ-₪430."))
        self.assertIn("מה שלמדנו ממנו: אנשים לחצו על המודעה (100 קליקים) ולא המשיכו לפנייה.", text)
        self.assertIn("ההתחייבות שלנו היא היעד לשלושה חודשים", text)
        for lang in cv.LANGS:
            shown = cv.report(self.closed(), lang).lower()
            for word in ("מתנצל", "סליחה", "טעות", "apolog", "sorry", "mistake", "excus", "erreur", "نعتذر", "خطؤ", "извин", "ошибк"):
                self.assertNotIn(word, shown, (lang, word))
            self.assertNotIn("{", shown)
        self.assertTrue(cv.note(27, "google_ads:111", "קמפיין החיפוש על ״נגר לבית״"))
        self.assertIn("מעבירים את התקציב ל-קמפיין החיפוש על ״נגר לבית״.", cv.report(self.closed(), "he"))

    def test_an_ad_nobody_clicked_teaches_something_else(self):
        self.run_days(3, clicks=3)
        self.stop(4)
        self.assertIn("המודעה כמעט לא קיבלה קליקים", cv.report(self.closed(), "he"))

    def test_negligence_is_said_plainly_and_apologised_for(self):
        self.run_days(9)
        self.stop(10)
        text = cv.report(self.closed(), "he")
        self.assertIn("רץ 17 ימים בלי להביא תוצאה לפני שעצרנו אותו", text)
        self.assertIn("היינו צריכים לעצור אותו מוקדם יותר. זו טעות שלנו, ואנחנו מתנצלים עליה.", text)
        self.assertIn("נעצר או משתנה תוך 14 ימים. כאן עברנו אותו.", text)
        self.assertNotIn("למדנו", text)                                          # negligence is never dressed as a lesson
        for lang in cv.LANGS:
            self.assertNotIn("{", cv.report(self.closed(), lang))

    def test_the_weekly_summary_and_the_agents_get_the_verdict_from_code(self):
        self.run_days(3)
        self.assertIn("לא מביא תוצאה כבר 10 ימים", cv.lines(27, "he", DAY0 + timedelta(days=3))[0])
        self.stop(4)
        self.assertIn("לא הוכיח את עצמו", cv.lines(27, "he", DAY0 + timedelta(days=5))[0])
        self.assertEqual(cv.lines(27, "he", DAY0 + timedelta(days=30)), [])      # old news is not repeated every week
        governance = _read("core", "governance.py")
        self.assertIn('"campaign_verdicts": campaign_verdict.prompt_block(client_id)', governance)
        self.assertIn("campaign_verdict.report(e, lang)", governance)
        self.assertIn("Never apologise for a test, and never call negligence a lesson.", governance)
        self.assertNotIn("apologise plainly, then the fix", governance)
        self.assertIn("campaign_verdict.observe(client_id, PLATFORM, campaigns, measure.get(\"state\"))", _read("agents", "google_ads_agent.py"))

    def test_cleared_with_the_client(self):
        self.assertIn('f"campaign_watch:{int(i)}",', _read("core", "client_deletion.py"))
        self.assertIn('"campaign_watch:"', _read("core", "deletion_guard.py"))
        self.assertIn('"campaign_watch:"', _read("core", "admin_service.py"))


class TheDoctrine(unittest.TestCase):
    def test_the_constitution_says_it(self):
        doc = " ".join(_read("knowledge", "client-governance.md").split())
        self.assertIn("We do not commit to a result from any single campaign.", doc)
        self.assertIn("at ACCOUNT level", doc)
        self.assertIn("No apology, no drama.", doc)
        self.assertIn("the line between the two is in code", doc)
        self.assertNotIn("apologize plainly, then fix", doc)
        self.assertIn("core/campaign_verdict.py", doc)
        self.assertIn("at most 14 days and at most half of the monthly advertising budget", doc)   # the doc and the code say the same line


class EveryScenarioIsFramed(unittest.TestCase):
    def model(self, **extra):
        return sm.build(8000, 40, 3000, fee=700, trade="carpentry", **extra)

    def test_the_fixed_words_stand_where_the_scenarios_are(self):
        text = sm.render(self.model(), "he", "campaign")["scenarios"]
        self.assertEqual(text[0], "זה תכנון לקמפיין הזה. ההתחייבות שלנו היא היעד לשלושה חודשים, והקמפיין הזה הוא אחד הכלים להגיע אליו.")
        self.assertIn("יעד לשלושה חודשים עוד לא סוכם", text[1])
        self.assertIn("זה תכנון, לא התחייבות.", sm.render(self.model(), "he")["scenarios"][0])
        for lang in sm.LANGS:
            for context in sm.CONTEXTS:
                self.assertEqual(sm.render(self.model(), lang, context)["scenarios"][0],
                                 sm.T["frame_campaign" if context == "campaign" else "frame_plan"][lang])

    def test_what_the_campaign_contributes_toward_the_target(self):
        m = self.model(target={"metric": "leads_30d", "value": 30})
        line = sm.render(m, "he", "campaign")["scenarios"][1]
        self.assertTrue(line.startswith("היעד שסיכמנו: 30 פניות בחודש. בתרחיש המרכזי התרומה של התכנון הזה ליעד: כ-"))
        self.assertIn(sm._count(m["scenarios"]["central"]["enquiries"], "he") + " פניות בחודש.", line)
        store = sm.build(300, 50, 2000, direct=True, target={"metric": "sales_30d", "value": 80})
        self.assertIn("80 מכירות בחודש", sm.render(store, "he", "campaign")["scenarios"][1])

    def test_the_campaign_card_uses_the_campaign_words(self):
        self.assertIn('def text_for_client(client_id: int, lang: str = "he", budget=None, context: str = "campaign")', _read("core", "scenario_model.py"))


if __name__ == "__main__":
    unittest.main()
