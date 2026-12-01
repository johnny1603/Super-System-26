"""Sales reported from outside the system (2026-12-01, docs/REPORTED-SALES.md).

- one line in chat records a sale; the source is asked ONCE, by code, and
  "no" leaves it unknown for good;
- three states decided from what was given, never inferred: evidence ->
  attributed, a named channel -> self_reported (who said it), nothing -> unknown;
- business revenue and attributed revenue are two numbers, never merged; the
  customers' own word stands beside, never inside;
- A HAND-REPORTED SALE NEVER COUNTS TOWARD A TARGET: the modules that measure
  targets do not read this store at all;
- past a threshold the owner is told once what reduces the unknowns.
"""
import json
import os
import sys
import unittest
from datetime import date

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import reported_sales as rs  # noqa: E402

TODAY = date(2026, 12, 1)


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.rows, self.store = {}, None
        saved = (rs._read, rs._write, rs._store_revenue, rs._today)
        self.addCleanup(lambda: setattr(rs, "_read", saved[0]) or setattr(rs, "_write", saved[1])
                        or setattr(rs, "_store_revenue", saved[2]) or setattr(rs, "_today", saved[3]))
        rs._read = lambda cid: json.loads(json.dumps(self.rows.get(cid, {})))
        rs._write = lambda cid, value: self.rows.__setitem__(cid, json.loads(json.dumps(value)))
        rs._store_revenue = lambda cid, days: self.store
        rs._today = lambda: TODAY

    def report(self, **fields):
        return rs.record(27, fields)


class OneLine(Base):
    def test_a_sale_with_no_source_is_unknown_and_asked_about_once(self):
        out = self.report(amount_ils=650)
        sale = out["sale"]
        self.assertEqual((sale["amount_ils"], sale["count"], sale["date"], sale["attribution"]), (650, 1, "2026-12-01", "unknown"))
        self.assertTrue(out["ask_source"])
        text = rs.confirmation(27, out, "he")
        self.assertEqual(text, "נרשם ✓ מכירה אחת, ₪650, 01/12/2026.\nידוע איך הגיע אליכם? אם לא, זה בסדר גמור: יירשם ״לא ידוע״ ולא אשאל שוב.")
        self.assertEqual(text.count("?"), 1)                                     # one question, never a second

    def test_no_is_an_answer(self):
        self.report(amount_ils=650)
        # the owner says "no": nothing is recorded, nothing is proposed — the sale simply stays unknown
        self.assertEqual(rs.sales(27)[0]["attribution"], "unknown")
        self.assertIn("propose NOTHING", _read("core", "reported_sales_actions.py"))
        self.assertIn("NEVER ask where the customer came from", _read("core", "reported_sales_actions.py"))

    def test_the_answer_goes_to_the_sale_that_was_asked_about(self):
        self.report(amount_ils=650)
        open_sale = rs.last_open(27)
        entry = rs.set_source(27, open_sale["id"], {"channel": "instagram", "said_by": "customer"})
        self.assertEqual((entry["attribution"], entry["channel"], entry["said_by"], entry["amount_ils"]), ("self_reported", "instagram", "customer", 650))
        self.assertIsNone(rs.last_open(27))                                      # answered: not asked about again
        with self.assertRaises(ValueError):
            rs.set_source(27, open_sale["id"], {})

    def test_two_sales_one_from_instagram(self):
        out = self.report(amount_ils=1200, count=2, channel="instagram", source_count=1)
        sale = out["sale"]
        self.assertEqual((sale["attribution"], sale["source_count"], out["ask_source"]), ("self_reported", 1, True))
        now = rs.summary(27)
        self.assertEqual((now["self_reported"]["count"], now["unknown"]["count"]), (1, 1))
        self.assertEqual((now["self_reported"]["revenue"], now["unknown"]["revenue"]), (0, 1200))    # the money is not divided by a guess
        text = rs.confirmation(27, out, "he")
        self.assertIn("2 מכירות, ₪1,200 ביחד", text)
        self.assertIn("לפי מה שאמרתם", text)
        self.assertIn("ועל השאר, ידוע איך הגיעו?", text)

    def test_what_is_refused(self):
        for bad in ({}, {"amount_ils": 0}, {"amount_ils": 650, "count": 0}, {"amount_ils": 650, "date": "2027-01-01"},
                    {"amount_ils": 650, "date": "2020-01-01"}, {"amount_ils": 650, "channel": "the moon"},
                    {"amount_ils": 650, "channel": "instagram", "source_count": 3}):
            with self.assertRaises(ValueError, msg=str(bad)):
                rs.clean(bad, TODAY)


class ThreeStates(Base):
    def test_the_state_is_decided_from_what_was_given(self):
        self.assertEqual(rs.clean({"amount_ils": 650}, TODAY)["attribution"], "unknown")
        said = rs.clean({"amount_ils": 650, "channel": "instagram"}, TODAY)
        self.assertEqual((said["attribution"], said["said_by"]), ("self_reported", "owner"))         # who said it is always recorded
        proved = rs.clean({"amount_ils": 650, "channel": "instagram", "evidence_kind": "code", "evidence": "INSTA10"}, TODAY)
        self.assertEqual((proved["attribution"], proved["evidence"]), ("attributed", "INSTA10"))
        # a caller cannot simply declare a state: evidence makes it, nothing else does
        claimed = rs.clean({"amount_ils": 650, "channel": "instagram", "attribution": "attributed"}, TODAY)
        self.assertEqual(claimed["attribution"], "self_reported")
        self.assertEqual(rs.clean({"amount_ils": 650, "attribution": "attributed"}, TODAY)["attribution"], "unknown")
        half = rs.clean({"amount_ils": 650, "channel": "instagram", "evidence_kind": "code"}, TODAY)   # evidence named, none given
        self.assertEqual(half["attribution"], "self_reported")

    def test_nothing_infers_a_source(self):
        source = _read("core", "reported_sales.py")
        for reader in ("social_queue", "content_team", "google_ads", "meta_", "campaign", "lead_tracking"):
            self.assertNotIn(f"import {reader}", source)
            self.assertNotIn(f"from core import {reader}", source)

    def test_how_we_know_is_said(self):
        said = rs.clean({"amount_ils": 650, "channel": "instagram", "said_by": "customer"}, TODAY)
        self.assertEqual(rs.source_line(said, "he"), "המקור: אינסטגרם, לפי מה שהלקוח אמר. אי אפשר לאמת, אז זה מוצג בנפרד ולא נספר לערוץ.")
        proved = rs.clean({"amount_ils": 650, "channel": "google", "evidence_kind": "ad_call", "evidence": "מודעת ארונות"}, TODAY)
        self.assertEqual(rs.source_line(proved, "he"), "המקור: גוגל, לפי שיחה שהגיעה ממודעה (מודעת ארונות).")
        for lang in rs.LANGS:
            self.assertTrue(rs.source_line({"attribution": "unknown"}, lang))


class TwoNumbers(Base):
    def fill(self):
        self.report(amount_ils=650)                                                               # unknown
        self.report(amount_ils=900, channel="instagram", said_by="customer")                      # the customer's word
        self.report(amount_ils=1500, channel="google", evidence_kind="code", evidence="G10")      # tied by evidence
        self.report(amount_ils=400, date="2026-10-01")                                            # outside the 30 days

    def test_never_merged(self):
        self.fill()
        now = rs.summary(27)
        self.assertEqual((now["reported_count"], now["business_revenue"], now["attributed_revenue"], now["gap"]), (3, 3050, 1500, 1550))
        self.assertEqual(now["self_reported"], {"count": 1, "revenue": 900})      # beside, never inside
        self.assertEqual(now["unknown"], {"count": 1, "revenue": 650, "share": 0.33})
        self.assertIsNone(now["store_revenue"])
        shown = rs.view(27, "he")
        self.assertEqual(shown["lines"][0], "הכנסות העסק: ₪3,050 (כולן ממה שדיווחתם, 3 מכירות)")
        self.assertEqual(shown["lines"][1], "מתוכן נקשרו לערוץ בהוכחה (קוד, קישור או שיחה ממודעה): ₪1,500")
        self.assertEqual(shown["lines"][2], "ההפרש, שאיננו יודעים לקשור לערוץ: ₪1,550")
        self.assertIn("לא נכלל במספר שנקשר לערוץ", shown["lines"][3])
        self.assertEqual(shown["unknown_line"], "33% מהמכירות שדיווחתם: אנחנו לא יודעים מאיפה הגיעו (מכירה אחת)")

    def test_the_stores_own_sales_are_business_revenue_too(self):
        self.fill()
        self.store = 10000.0
        now = rs.summary(27)
        self.assertEqual((now["business_revenue"], now["attributed_revenue"]), (13050, 1500))
        self.assertIn("מהאתר ₪10,000, ממה שדיווחתם ₪3,050 (3 מכירות)", rs.view(27, "he")["lines"][0])

    def test_nothing_reported_says_how_to_report(self):
        shown = rs.view(27, "he")
        self.assertIn("נמכר זוג ב-650", shown["empty"])
        self.assertEqual(shown["lines"], [])

    def test_on_the_performance_page(self):
        self.assertIn('page["reported_sales"] = _reported_sales(client_id)', _read("core", "performance.py"))
        page = _read("dashboard", "client", "index.html")
        self.assertIn("renderReportedSales(reported)", page)
        self.assertIn("r.unknown_line", page)


class NeverTowardATarget(Base):
    """THE hard rule (governance §5): a hand-reported sale never improves our target performance."""

    def test_the_target_modules_do_not_read_this_store(self):
        self.assertIs(rs.COUNTS_TOWARD_TARGETS, False)
        for folder, name in (("core", "quarter_goals.py"), ("core", "target_inputs.py"), ("core", "governance.py"),
                             ("core", "quarter_goals_actions.py"), ("core", "campaign_presentation.py"), ("core", "scenario_model.py"),
                             ("core", "google_page.py"), ("agents", "google_ads_agent.py"), ("agents", "budget_agent.py")):
            self.assertNotIn("reported_sales", _read(folder, name), f"{folder}/{name} reads hand-reported sales")
        self.assertFalse(rs.summary(27)["counts_toward_targets"])
        for lang in rs.LANGS:
            self.report(amount_ils=100)
            self.assertEqual(rs.view(27, lang)["note"], rs.T["not_targets"][lang])

    def test_a_self_reported_sale_is_never_in_the_attributed_figure(self):
        for _ in range(4):
            self.report(amount_ils=1000, channel="instagram", said_by="customer")
        self.assertEqual(rs.summary(27)["attributed_revenue"], 0)


class ReduceTheUnknowns(Base):
    def test_told_once_past_the_threshold(self):
        for _ in range(4):
            self.report(amount_ils=500)
        self.assertFalse(rs.tip_due(27))                                         # four sales: too few to say anything
        out = self.report(amount_ils=500)
        text = rs.confirmation(27, out, "he")
        self.assertIn("100% מהמכירות שדיווחתם בחודש האחרון הגיעו ממקור שאיננו יודעים", text)
        self.assertIn("איך שמעת עלינו?", text)
        self.assertIn("קוד קופון נפרד לכל ערוץ", text)
        again = rs.confirmation(27, self.report(amount_ils=500), "he")
        self.assertNotIn("קוד קופון", again)                                     # once, not every time

    def test_not_when_most_sources_are_known(self):
        for _ in range(4):
            self.report(amount_ils=500, channel="referral")
        self.report(amount_ils=500)
        self.assertFalse(rs.tip_due(27))                                         # 20% unknown: under the threshold


class Wiring(unittest.TestCase):
    def test_chat_actions_and_deletion(self):
        actions = _read("core", "reported_sales_actions.py")
        for name in ('"report_sale": {', '"set_sale_source": {'):
            self.assertIn(name, actions)
        self.assertEqual(actions.count('"approver": "client", "client_requestable": True, "internal_only": False'), 2)   # the client, not only the owner
        self.assertIn("_reported_sales_actions.build(", _read("core", "agent_actions.py"))
        self.assertIn('f"reported_sales:{int(i)}",', _read("core", "client_deletion.py"))
        self.assertIn('"reported_sales:"', _read("core", "deletion_guard.py"))
        self.assertIn('"reported_sales:"', _read("core", "admin_service.py"))


if __name__ == "__main__":
    unittest.main()
