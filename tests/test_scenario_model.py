"""The scenario model (2026-12-01, docs/SCENARIO-MODEL.md).

- break-even is arithmetic on the client's own four figures and comes first;
- every other term carries its basis: the client's account, ONE named
  benchmark said to be American, or our own exposed assumption;
- three scenarios, never one; a sensitivity table when the cost per click is
  only assumed; a scenario is said not to be a target;
- before purchase the sales guard keeps a code-built scenario and still
  removes a bare number or a market norm a model wrote.
"""
import os
import re
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import ads_benchmarks as ab, sales_truth as st, scenario_model as sm  # noqa: E402


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def carpenter(**extra):
    return sm.build(8000, 40, 3000, fee=700, trade="carpentry", **extra)


class BreakEven(unittest.TestCase):
    def test_the_owners_example(self):
        even = sm.break_even(8000, 40, 3000, 700)
        self.assertEqual((even["profit_per_sale"], even["monthly_cost"], even["sales_needed"], even["whole_sales"]), (3200, 3700, 1.16, 2))
        self.assertEqual(even["basis"], {"kind": "client"})                      # the client's own figures: no benchmark, no assumption
        text = sm.render(carpenter(), "he")["break_even"]
        self.assertIn("חשבון על המספרים שלכם, לא הערכה", text[0])
        self.assertIn("₪3,000", text[1]); self.assertIn("₪700", text[1]); self.assertIn("₪8,000", text[1]); self.assertIn("40%", text[1])
        self.assertIn("1.2 עסקאות", text[1])
        self.assertIn("1 לא מכסה את ההוצאה, 2 כן", text[2])

    def test_a_missing_figure_is_no_model_at_all(self):
        for args in ((None, 40, 3000), (8000, None, 3000), (8000, 40, None), (8000, 0, 3000), (8000, 100, 3000), (-1, 40, 3000)):
            self.assertIsNone(sm.build(*args), args)
        self.assertEqual(sm.problems({}), ["break_even_missing"])


class Sources(unittest.TestCase):
    def test_no_history_the_click_cost_is_an_assumption_and_the_table_carries_it(self):
        m = carpenter()
        self.assertEqual({k: v["kind"] for k, v in m["terms"].items()}, {"cpc": "estimate", "conversion": "benchmark", "close": "estimate"})
        self.assertEqual([round(r["clicks"]) for r in m["sensitivity"]], [375, 250, 150])            # 8, 12, 20 a click
        text = sm.render(m, "he")["text"]
        self.assertIn("ב-₪8 לקליק: 375 קליקים בחודש", text)
        self.assertIn("השבועיים הראשונים של הקמפיין מחליפים את הטבלה הזו", text)
        self.assertIn("הנחה שלנו, לא מדד מהשוק", text)

    def test_the_benchmark_is_named_and_said_to_be_american(self):
        basis = carpenter()["terms"]["conversion"]
        self.assertEqual((basis["source"], basis["country"], basis["value"]), (ab.SOURCE, "US", 0.0818))
        for lang in sm.LANGS:
            text = sm.render(carpenter(), lang)["text"]
            self.assertIn(ab.SOURCE, text)
            self.assertIn(ab.MARKET_NOTE[lang], text)
        self.assertNotIn("$", sm.render(carpenter(), "he")["text"])               # a dollar price is never shown as a price here

    def test_one_source_and_only_the_cells_that_were_given(self):
        self.assertEqual(ab.ROWS[ab.ALL], {"label": "all industries", "ctr": 0.0664, "cpc": 5.42, "conversion_rate": 0.0818, "cpl": 66.69})
        self.assertEqual((ab.ROWS["home_improvement"]["ctr"], ab.ROWS["furniture"]["cpl"]), (0.0647, 121.51))
        self.assertIsNone(ab.ROWS["home_improvement"]["conversion_rate"])         # not given: never filled in
        self.assertEqual(ab.figure("conversion_rate", "carpentry")["row"], ab.ALL)
        self.assertEqual(ab.figure("ctr", "carpentry")["row"], "home_improvement")
        self.assertEqual((ab.VERIFY_BY, ab.COUNTRY, ab.CURRENCY), ("2027-06-30", "US", "USD"))
        self.assertEqual(len(re.findall(r"^SOURCE\s*=", _read("core", "ads_benchmarks.py"), re.M)), 1)
        for name in sorted(os.listdir(os.path.join(ROOT, "core"))):               # no second benchmark anywhere
            if name.endswith(".py") and name != "ads_benchmarks.py":
                self.assertNotIn("WordStream", _read("core", name), name)

    def test_a_stale_table_says_so(self):
        from datetime import date
        self.assertFalse(ab.stale(date(2027, 6, 30)))
        self.assertTrue(ab.stale(date(2027, 7, 1)))
        m = carpenter()
        m["terms"]["conversion"]["stale"] = True
        self.assertIn("עבר את תאריך הבדיקה", sm.render(m, "he")["text"])

    def test_the_accounts_own_history_wins(self):
        m = carpenter(history={"cost": 2400, "clicks": 300, "conversions": 15})
        self.assertEqual((m["terms"]["cpc"]["kind"], m["terms"]["conversion"]["kind"], m["sensitivity"]), ("history", "history", []))
        self.assertEqual({round(r["cpc"], 2) for r in m["scenarios"].values()}, {8.0})
        text = sm.render(m, "he")["text"]
        self.assertIn("מהחשבון שלכם: ₪2,400 על 300 קליקים ב-30 הימים האחרונים", text)
        self.assertNotIn("ארצות הברית", text)
        thin = carpenter(history={"cost": 90, "clicks": 12, "conversions": 1})   # too little to be a basis
        self.assertEqual(thin["terms"]["cpc"]["kind"], "estimate")

    def test_keyword_planner_makes_the_click_cost_market_data(self):
        m = carpenter(planner={"low_bid": 6, "high_bid": 14, "keyword": "נגר", "at": "2026-12-01"})
        self.assertEqual(m["terms"]["cpc"], {"kind": "market", "source": "Google Keyword Planner", "market": "IL", "low_bid": 6, "high_bid": 14,
                                             "monthly_searches": None, "keyword": "נגר", "at": "2026-12-01"})
        self.assertEqual((m["scenarios"]["optimistic"]["cpc"], m["scenarios"]["central"]["cpc"], m["scenarios"]["cautious"]["cpc"]), (6, 10, 14))
        self.assertEqual(m["sensitivity"], [])
        text = sm.render(m, "he")["text"]
        self.assertIn("נתון של גוגל על חיפושים בישראל לביטוי ״נגר״ (Google Keyword Planner, 01/12/2026): הצעות המחיר לראש העמוד נעות בין ₪6 ל-₪14. זו הצעת מחיר, לא מה שתשלמו בפועל", text)
        self.assertNotIn("הנחה שלנו, לא מדד מהשוק", text)                      # the click cost is no longer our assumption
        self.assertNotIn("מה קורה אם קליק עולה יותר או פחות", text)            # the table is only for what Google cannot answer
        self.assertIn("מחליפים את הצעות המחיר האלה בעלות לקליק האמיתית שלכם", text)
        self.assertEqual(sm.render(m, "he")["cpc_source"], "market")
        with_volume = sm.render(carpenter(planner={"low_bid": 6.4, "high_bid": 14.25, "keyword": "נגר", "monthly_searches": 2400}), "he")["text"]
        self.assertIn("(Google Keyword Planner): הצעות המחיר לראש העמוד נעות בין ₪6.4 ל-₪14.2, כ-2,400 חיפושים בחודש", with_volume)
        self.assertIn("אופטימי: עלות לקליק ₪6.4,", with_volume)                 # tenths of a shekel are not rounded away
        for lang in sm.LANGS:
            self.assertNotIn("{", sm.render(m, lang)["text"])

    def test_the_account_beats_the_market_and_a_broken_range_is_no_market_data(self):
        m = carpenter(history={"cost": 3000, "clicks": 300, "conversions": 2}, planner={"low_bid": 6, "high_bid": 14, "keyword": "נגר"})
        self.assertEqual(m["terms"]["cpc"]["kind"], "history")                   # what was measured in the client's own account comes first
        for bad in ({}, {"low_bid": 0, "high_bid": 14}, {"low_bid": 14, "high_bid": 6}, {"low_bid": 6}):
            self.assertEqual(carpenter(planner=bad)["terms"]["cpc"]["kind"], "estimate", bad)
            self.assertTrue(carpenter(planner=bad)["sensitivity"])               # and the table is back


class MarketForOneClient(unittest.TestCase):
    """for_client reads Google's market figures itself, for what the client says it sells."""

    def setUp(self):
        saved = {n: getattr(sm, n) for n in ("_inputs", "_history", "_fee", "_trade", "_direct", "_planner_read")}
        self.addCleanup(lambda: [setattr(sm, n, f) for n, f in saved.items()])
        self.addCleanup(sm._planner_cache.clear)
        sm._planner_cache.clear()
        self.inputs = {"order_value_ils": 8000, "margin_pct": 40, "budget_ils": 3000, "sells": "ארונות מטבח"}
        self.asked, self.answer = [], {"keyword": "ארונות מטבח", "low_bid": 5, "high_bid": 11, "monthly_searches": 1900, "at": "2026-12-01"}
        sm._inputs = lambda cid: dict(self.inputs)
        sm._history = lambda cid: {}
        sm._fee = lambda cid: 700
        sm._trade = lambda cid: "carpentry"
        sm._direct = lambda cid: False
        sm._planner_read = lambda cid, phrase: self.asked.append((cid, phrase)) or self.answer

    def test_market_data_is_the_basis_and_is_read_once(self):
        m = sm.for_client(27)
        self.assertEqual((m["terms"]["cpc"]["kind"], m["terms"]["cpc"]["keyword"], m["sensitivity"]), ("market", "ארונות מטבח", []))
        self.assertEqual((m["scenarios"]["optimistic"]["cpc"], m["scenarios"]["central"]["cpc"], m["scenarios"]["cautious"]["cpc"]), (5, 8, 11))
        sm.for_client(27); sm.text_for_client(27, "he")
        self.assertEqual(self.asked, [(27, ["ארונות מטבח"])])                    # the read costs Google Ads operations: cached

    def test_what_google_cannot_answer_falls_back_to_the_assumption_and_the_table(self):
        for answer in ({"reason": "not_connected"}, {"reason": "no_bid_range"}, {"reason": "account_currency:USD"}, None):
            sm._planner_cache.clear()
            self.answer = answer
            m = sm.for_client(27)
            self.assertEqual(m["terms"]["cpc"]["kind"], "estimate", answer)
            self.assertEqual(len(m["sensitivity"]), 3)

        def broken(cid, phrase):
            raise RuntimeError("google down")
        sm._planner_cache.clear()
        sm._planner_read = broken
        self.assertEqual(sm.for_client(27)["terms"]["cpc"]["kind"], "estimate")  # never breaks the page

    def test_a_phrase_the_client_did_not_give_is_never_substituted(self):
        self.answer = {"reason": "phrases_not_priced", "priced_ideas": 7}
        m = sm.for_client(27)
        self.assertEqual(m["terms"]["cpc"], {"kind": "estimate", "note": "phrases_not_priced"})
        text = sm.render(m, "he")["text"]
        self.assertIn("עלות לקליק: לא קיבלנו הערכת מחיר לביטויים שלכם, אז זו הנחה שלנו ולא מדד מהשוק.", text)
        self.assertIn("מה קורה אם קליק עולה יותר או פחות", text)                 # back to the honest table
        self.assertNotIn("Google Keyword Planner", text)

    def test_the_client_writes_however_they_like_and_the_splitting_is_ours(self):
        self.assertEqual(sm.search_phrases("ארונות מטבח, נגר לבית / שולחנות אוכל;  ארונות מטבח"), ["ארונות מטבח", "נגר לבית", "שולחנות אוכל"])
        for written, phrases in (("אנחנו מוכרים נעלי כלה. גם נעלי ערב", ["נעלי כלה", "נעלי ערב"]),
                                 ("ארונות מטבח\n• נגר לבית\n• שולחנות אוכל", ["ארונות מטבח", "נגר לבית", "שולחנות אוכל"]),
                                 ("נעלי כלה או נעלי ערב וגם תיקים", ["נעלי כלה", "נעלי ערב", "תיקים"]),
                                 ("We sell wedding shoes and evening bags", ["wedding shoes", "evening bags"]),
                                 ("מתמחים בעיצוב גינות - גינון - השקיה", ["עיצוב גינות", "גינון", "השקיה"]),
                                 ("זר ורדים וחבצלות", ["זר ורדים וחבצלות"])):               # a word is never cut at a Hebrew vav
            self.assertEqual(sm.search_phrases(written), phrases, written)
        sentence = "אנחנו בונים ארונות ומטבחים בהתאמה אישית לבתים פרטיים באזור השרון"
        self.assertEqual(sm.search_phrases(sentence), [])                        # a sentence is not a search phrase, and it is not cut into one
        self.assertEqual(sm.search_phrases(sentence + ", ארונות מטבח"), ["ארונות מטבח"])
        self.assertEqual(len(sm.search_phrases(", ".join(f"מוצר {i}" for i in range(9)))), sm.MAX_PHRASES)
        self.inputs["sells"] = sentence
        m = sm.for_client(27)
        self.assertEqual((m["terms"]["cpc"], self.asked), ({"kind": "estimate"}, []))     # Google is not asked a sentence
        for lang in sm.LANGS:
            text = sm.render(m, lang)["text"]
            self.assertNotIn("{", text)
            for word in ("פסיק", "comma", "virgule", "запят", "فواصل"):          # no format rules on a screen, in any language
                self.assertNotIn(word, text)
        self.assertNotIn("phrase_format", _read("core", "scenario_model.py"))
        self.assertIn("NEVER ask the client to format anything", _read("core", "quarter_goals_actions.py"))

    def test_nothing_is_asked_without_a_phrase_or_before_a_model_can_be_built(self):
        self.inputs.pop("sells")
        self.assertEqual(sm.for_client(27)["terms"]["cpc"]["kind"], "estimate")
        self.inputs.update(sells="ארונות מטבח", order_value_ils=None)
        self.assertIsNone(sm.for_client(27))
        self.assertEqual(self.asked, [])

    def test_the_clients_own_close_rate_replaces_ours(self):
        m = carpenter(close_rate_pct=25)
        self.assertEqual((m["terms"]["close"], {r["close"] for r in m["scenarios"].values()}), ({"kind": "client"}, {0.25}))
        self.assertIn("המספר שמסרתם לנו", sm.render(m, "he")["text"])


class ThreeNeverOne(unittest.TestCase):
    def test_the_chain(self):
        row = carpenter()["scenarios"]["central"]
        # 8.18% x 0.35 (an 8,000-shekel job is a considered purchase) = 2.863% of clicks enquire
        self.assertEqual((round(row["clicks"]), round(row["enquiries"], 2), round(row["customers"], 2)), (250, 7.16, 1.43))
        self.assertEqual((round(row["gross_profit"]), round(row["net"])), (4581, 881))
        low = carpenter()["scenarios"]["cautious"]
        self.assertLess(low["net"], 0)                                           # the cautious row is allowed to lose money, and says so
        self.assertIn("הפסד של כ-₪3,000", sm.render(carpenter(), "he")["text"])

    def test_the_rate_steps_down_with_the_size_of_the_deal(self):
        """A rule for any business, in the data file: a cheap fast purchase keeps the benchmark, a considered one does not."""
        self.assertEqual([(b["key"], b["up_to_ils"], b["share"]) for b in ab.DEAL_BANDS],
                         [("fast", 500, 1.0), ("considered", 3000, 0.6), ("high_value", None, 0.35)])
        for value, band, rate in ((300, "fast", 0.0818), (500, "fast", 0.0818), (501, "considered", 0.04908), (3000, "considered", 0.04908),
                                  (8000, "high_value", 0.02863), (250000, "high_value", 0.02863)):
            m = sm.build(value, 40, 3000)
            basis = m["terms"]["conversion"]
            self.assertEqual((basis["band"], round(m["scenarios"]["central"]["conversion"], 5)), (band, rate), value)
            self.assertEqual(basis["value"], 0.0818)                               # the source's own figure is still what is cited
            self.assertEqual(round(m["scenarios"]["cautious"]["conversion"], 6), round(rate / 2, 6))
        for band in ab.DEAL_BANDS:
            self.assertTrue(band["why"])                                         # the reasoning lives with the data
            self.assertEqual(set(ab.BAND_NOTE[band["key"]]), set(sm.LANGS))

    def test_the_band_is_said_in_the_basis_line(self):
        text = sm.render(carpenter(), "he")["text"]
        self.assertIn("8.18%, ממוצע של חשבונות בארצות הברית, לא נתון מהשוק הישראלי (WordStream by LocaliQ, Google Ads benchmarks, 2026 edition, all industries). "
                      "עסקה בגודל הזה נשקלת לאורך זמן, אז הנחנו שיעור נמוך יותר מהממוצע: 2.86%.", text)
        self.assertIn("מרכזי: עלות לקליק ₪12, 2.86% מהקליקים הופכים לפנייה", text)
        self.assertIn("זהיר: עלות לקליק ₪20, 1.43% מהקליקים הופכים לפנייה (חצי מהשיעור שבתרחיש המרכזי)", text)
        cheap = sm.render(sm.build(300, 50, 2000, direct=True), "he")["text"]
        self.assertIn("עסקה בגודל הזה היא החלטה מהירה, אז השארנו את הממוצע כמו שהוא", cheap)
        measured = sm.render(carpenter(history={"cost": 3000, "clicks": 300, "conversions": 9}), "he")["text"]
        self.assertNotIn("עסקה בגודל הזה", measured)                             # the client's own measured rate needs no band
        for lang in sm.LANGS:
            self.assertNotIn("{", sm.render(carpenter(), lang)["text"])

    def test_one_scenario_is_refused(self):
        m = carpenter()
        m["scenarios"] = {"central": m["scenarios"]["central"]}
        self.assertEqual(sm.problems(m), ["three_scenarios_required"])
        with self.assertRaises(sm.ScenarioIncomplete):
            sm.render(m, "he")
        m = carpenter()
        m["terms"]["cpc"] = {}
        self.assertEqual(sm.problems(m), ["basis_missing:cpc"])
        m = carpenter()
        m["sensitivity"] = []
        self.assertEqual(sm.problems(m), ["sensitivity_missing"])

    def test_every_row_says_its_assumptions_and_it_is_not_a_target(self):
        for lang in sm.LANGS:
            shown = sm.render(carpenter(), lang)
            for s in sm.SCENARIOS:
                self.assertIn(sm.T["name"][s][lang] + (" :" if lang == "fr" else ":"), shown["text"])
            self.assertIn(sm.T["not_target"][lang], shown["text"])
            self.assertIn(sm.T["cpc_name"][lang], shown["text"])
        self.assertNotRegex(sm.render(carpenter(), "he")["text"], r"\bCPC\b|\bCTR\b|\bROAS\b")     # governance §9
        self.assertEqual(sm.render(carpenter(), "he")["basis"], {"cpc": "estimate", "conversion": "benchmark", "close": "estimate"})

    def test_a_store_has_no_closing_step(self):
        m = sm.build(300, 50, 2000, direct=True)
        text = sm.render(m, "he")["text"]
        self.assertNotIn("נסגרות", text)
        self.assertIn("הופכים למכירה", text)


class ForOneClient(unittest.TestCase):
    def setUp(self):
        self.saved = (sm._inputs, sm._history, sm._fee, sm._trade, sm._direct)
        sm._history, sm._fee, sm._trade, sm._direct = (lambda c: {}), (lambda c: 700), (lambda c: "carpentry"), (lambda c: False)

    def tearDown(self):
        sm._inputs, sm._history, sm._fee, sm._trade, sm._direct = self.saved

    def test_nothing_is_assumed_in_place_of_the_clients_figures(self):
        sm._inputs = lambda c: {"budget_ils": 3000, "margin_pct": 40}             # no order value on record
        self.assertIsNone(sm.for_client(41))
        self.assertEqual(sm.text_for_client(41, "he"), "")
        sm._inputs = lambda c: {"budget_ils": 3000, "margin_pct": 40, "order_value_ils": 8000}
        self.assertIn("1.2 עסקאות", sm.text_for_client(41, "he"))
        self.assertIn("₪6,000", sm.text_for_client(41, "he", budget=6000))        # the campaign's own budget

    def test_recorded_through_the_inputs_card(self):
        from core import target_inputs
        self.assertEqual(target_inputs.clean({"order_value_ils": "8000", "close_rate_pct": 30}), {"order_value_ils": 8000.0, "close_rate_pct": 30.0})
        with self.assertRaises(ValueError):
            target_inputs.clean({"close_rate_pct": 140})
        self.assertNotIn("order_value", " ".join(target_inputs.REQUIRED))         # it feeds the scenario, it does not gate a target
        actions = _read("core", "quarter_goals_actions.py")
        self.assertIn('"order_value_ils": {"required": False', actions)
        self.assertIn('"close_rate_pct": {"required": False', actions)


class BeforePurchase(unittest.TestCase):
    """core/sales_truth still governs the proposal: a based scenario stays, a bare number goes."""

    ANSWERS = {"marketing_budget": "3000", "average_order_value": "8000", "margin_pct": "40", "main_goal": "more jobs"}

    def proposal(self):
        return {"approved": True, "business_summary": "נגרייה בחיפה.", "honest_note": "עלות לקליק בתחום היא בדרך כלל 12 שקלים. נתחיל בהקמה.",
                "goals_90_days": ["40 פניות בחודש", "הקמת דף נחיתה"], "packages": [{"monthly_fee": 700, "recommended_services": ["google"]}],
                "scenario": {"title": "x", "text": "תקבלו 50 פניות בחודש"}}

    def setUp(self):
        self.saved = st._price_list
        st._price_list = lambda: {"min_setup_fee": 700}

    def tearDown(self):
        st._price_list = self.saved

    def test_a_based_scenario_survives_and_a_bare_number_does_not(self):
        out = st.enforce(self.proposal(), self.ANSWERS, "he")
        self.assertIn("1.2 עסקאות", out["scenario"]["text"])                     # the code-built block, with its figures
        self.assertNotIn("תקבלו 50 פניות", out["scenario"]["text"])              # a scenario a model wrote was replaced, not kept
        self.assertEqual(out["scenario"]["basis"], {"cpc": "estimate", "conversion": "benchmark", "close": "estimate"})
        self.assertIn("ממוצע של חשבונות בארצות הברית", out["scenario"]["text"])
        self.assertNotIn("12 שקלים", out["honest_note"])                         # the model's market norm is still stripped
        self.assertNotIn("40 פניות בחודש", out["goals_90_days"])                 # and so is its result target
        self.assertEqual(st.problems(out, self.ANSWERS), [])

    def test_no_figures_no_scenario(self):
        out = st.enforce(self.proposal(), {"marketing_budget": "3000"}, "he")
        self.assertNotIn("scenario", out)                                        # nothing assumed, and the model's own block is gone
        self.assertEqual(st.scenario({"average_order_value": "8000", "margin_pct": "40"}, [], "he"), {})
        upgrade = st.enforce(self.proposal(), self.ANSWERS, "he", prospect=False)
        self.assertNotIn("scenario", upgrade)


class ThePrePurchaseRule(unittest.TestCase):
    """Before a prospect connects their own Google Ads account: the break-even and the labelled
    sensitivity table. No market data, no full scenarios, no Google call — an explicit rule."""

    ANSWERS = {"marketing_budget": "3000", "average_order_value": "8000", "margin_pct": "כ-40%"}
    PACKAGES = [{"monthly_fee": 700}]

    def test_what_a_prospect_reads(self):
        block = st.scenario(self.ANSWERS, self.PACKAGES, "he")
        text = block["text"]
        self.assertIn("בתקציב פרסום של ₪3,000 בחודש ובדמי ניהול של ₪700, ועם עסקה ממוצעת של ₪8,000 במרווח של 40%, כל עסקה משאירה ₪3,200. "
                      "צריך 1.2 עסקאות בחודש כדי לא להפסיד.", text)
        self.assertIn("במספרים שלמים: 1 לא מכסה את ההוצאה, 2 כן.", text)
        self.assertIn("עלות הקליק כאן היא הנחה שלנו, לא נתון מהשוק:", text)
        for price in ("₪8", "₪12", "₪20"):
            self.assertIn(f"• ב-{price} לקליק:", text)
        self.assertIn("נתוני שוק מגוגל ושלושה תרחישים מלאים מגיעים אחרי שמחברים את חשבון הפרסום שלכם.", text)
        self.assertIn("עסקה בגודל הזה נשקלת לאורך זמן", text)                    # the rest of the table's arithmetic still says what it rests on
        self.assertIn("כמה מהפניות נסגרות לעסקה: הנחה שלנו", text)
        for word in ("זהיר:", "מרכזי:", "אופטימי:", "Google Keyword Planner", "שלושה תרחישים לחודש"):
            self.assertNotIn(word, text)                                         # the full scenarios are NOT pre-purchase
        self.assertEqual(block["basis"], {"cpc": "estimate", "conversion": "benchmark", "close": "estimate"})
        for lang in sm.LANGS:
            self.assertNotIn("{", st.scenario(self.ANSWERS, self.PACKAGES, lang)["text"])

    def test_the_rule_is_explicit_not_a_consequence_of_what_is_available(self):
        self.assertEqual(st.PRE_PURCHASE_SHOWS, ("break_even", "sensitivity"))
        # even handed market data and an account's history, the pre-purchase model uses neither
        m = sm.build(8000, 40, 3000, fee=700, pre_purchase=True, planner={"low_bid": 2, "high_bid": 3, "keyword": "נגר"},
                     history={"cost": 3000, "clicks": 300, "conversions": 9}, target={"metric": "leads_30d", "value": 30})
        self.assertEqual(({k: v["kind"] for k, v in m["terms"].items()}, m["stage"], m["target"]),
                         ({"cpc": "estimate", "conversion": "benchmark", "close": "estimate"}, "pre_purchase", None))
        self.assertEqual(len(m["sensitivity"]), 3)
        forged = sm.build(8000, 40, 3000, pre_purchase=True)
        forged["terms"]["cpc"] = {"kind": "market", "source": "x"}
        self.assertIn("pre_purchase_carries_account_data", sm.problems(forged))
        with self.assertRaises(sm.ScenarioIncomplete):
            sm.render(forged, "he")
        source = _read("core", "sales_truth.py")
        self.assertIn("scenario_model.before_purchase(value, margin, budget, fee=fee)", source)
        for reader in ("keyword_planner", "google_ads", "_planner", "for_client"):
            self.assertNotIn(reader, source)                                     # zero Google calls before purchase

        def no_google(*a, **k):
            self.fail("Google was asked before purchase")
        saved = sm._planner_read
        self.addCleanup(setattr, sm, "_planner_read", saved)
        sm._planner_read = no_google
        self.assertTrue(st.scenario(self.ANSWERS, self.PACKAGES, "he"))

    def test_the_sales_chat_asks_for_the_two_figures(self):
        page = _read("dashboard", "onboarding", "index.html")
        self.assertIn('{ id:"average_order_value", type:"free_text"', page)
        self.assertIn('{ id:"margin_pct", type:"choice"', page)
        self.assertLess(page.index('{ id:"marketing_budget"'), page.index('{ id:"average_order_value"'))
        for qid in ("average_order_value: {", "margin_pct: {"):
            self.assertIn(qid, page)                                             # translated like every other question
        ids = _read("agents", "question_filter.py")
        self.assertIn('    "average_order_value",\n    "margin_pct",', ids.replace("\r\n", "\n"))   # the filter knows both, so neither is asked twice
        # the answers as the chat stores them: a typed amount, a chosen option, a budget range (its upper end)
        got = st.scenario({"marketing_budget": "₪1,000-3,000", "average_order_value": "בערך 8,000 שקל", "margin_pct": "כ-40%"}, self.PACKAGES, "he")
        self.assertIn("בתקציב פרסום של ₪3,000 בחודש", got["text"])
        self.assertEqual(st.scenario({**self.ANSWERS, "margin_pct": "לא יודע"}, self.PACKAGES, "he"), {})   # nothing is assumed in its place


class Wiring(unittest.TestCase):
    def test_where_it_appears(self):
        self.assertIn("scenario_model.text_for_client(client_id, lang, budget=", _read("core", "media_order_actions.py"))
        self.assertIn('"scenario": _scenario(client_id, lang)', _read("core", "google_page.py"))
        self.assertIn("s.scenario.text", _read("dashboard", "client", "index.html"))
        self.assertIn("block(p.scenario)", _read("dashboard", "onboarding", "index.html"))


if __name__ == "__main__":
    unittest.main()
