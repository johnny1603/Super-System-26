"""Keyword Planner calls, as they are made, dated, counted and reported (2026-12-02).

  THE DIAGNOSTIC   every call is live; every call leaves ONE log line and one
                   record with the same four facts — when, developer-token
                   header yes/no (never the value), the OAuth project number,
                   Google's exact words; the stored answer is history.
  THE QUOTA        every call counts on the shared ceiling AND on the client's
                   own row; one client cannot use the day up for everyone.
  THE SERVICE      keyword_volumes never raises and never hides a failure.
  DISCOVERY        keyword_ideas: no data stays no data, a figure is labelled
                   with the currency read from the account, never converted.

Stdlib only. Run from the repo root:  python -I -B tests/test_keyword_planner_calls.py -v
"""
import contextlib
import io
import os
import re
import sys
import types
import unittest
from datetime import timezone, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# stubs for what the modules import at load (no network, no database)
def _module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


class _HTTPStatusError(Exception):
    def __init__(self, message, *, request=None, response=None):
        super().__init__(message)
        self.request, self.response = request, response


sys.modules.update({
    "supabase": _module("supabase", create_client=lambda *a: None),
    "httpx": _module("httpx", HTTPStatusError=_HTTPStatusError, post=lambda *a, **k: None, get=lambda *a, **k: None, Response=object,
                     Request=object, Client=object, TimeoutException=TimeoutError, TransportError=OSError),
    "agents.keys_agent": _module("agents.keys_agent", get_key=lambda name: ""),
    "core.api_call_counters": _module("core.api_call_counters", increment_call_counter=lambda *a, **k: 1),
    "core.lead_tracking": _module("core.lead_tracking"),
    "core.agent_base": _module("core.agent_base", agent_alert=lambda src, issues: None,
                               log_step=lambda *a, **k: None, timed_step=lambda agent, step, fn: fn()),
    "core.claude_json": _module("core.claude_json", ClaudeJSONError=Exception, safe_claude_json_call=None),
    "core.secrets_vault": _module("core.secrets_vault", hydrate=lambda row: row),
    "core.chat_fallback": _module("core.chat_fallback", alert_once=lambda *a, **k: None),
})

from core import google_ads_quota as quota          # noqa: E402
from core import google_ads_service as gads         # noqa: E402
from core import keyword_ideas as ki                # noqa: E402
from core import clock                              # noqa: E402
from agents import google_ads_agent as ga           # noqa: E402

REFUSAL = {"error": {"status": "PERMISSION_DENIED", "message": "denied", "details": [{"errors": [
    {"message": "This method is not allowed for use with explorer access. Please apply for basic or standard access."}]}]}}
GOOGLE_WORDS = "403 PERMISSION_DENIED: This method is not allowed for use with explorer access. Please apply for basic or standard access."
ROW = {"access_token": "refresh-token-value", "account_id": "4752161499", "status": "active"}


class _Response:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self):
        return self._body


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = [(gads, n, getattr(gads, n)) for n in ("_count_operation", "_headers", "get_key")]
        self.saved += [(gads.httpx, "post", gads.httpx.post), (quota, "record_planner", quota.record_planner),
                       (quota, "spend_planner", quota.spend_planner), (ga, "_stored_row", ga._stored_row),
                       (ga, "_currency", ga._currency)]
        self.counted, self.recorded, self.planner_spent, self.sent = [], [], [], []
        self.answer = _Response(200, {"results": []})
        gads._count_operation = lambda n=1: self.counted.append(n)
        gads._headers = lambda token: {"Authorization": "Bearer x"}
        gads.get_key = lambda name: "554652696367-abcdefg.apps.googleusercontent.com"

        def post(url, headers=None, json=None, timeout=None):
            self.sent.append((url, json))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        gads.httpx.post = post
        quota.record_planner = lambda state, detail="", by="", call=None: self.recorded.append((state, detail, by, dict(call or {})))
        quota.spend_planner = lambda cid, increment=None: self.planner_spent.append(cid) or len(self.planner_spent)
        ga._stored_row = lambda cid: dict(ROW)
        ga._currency = lambda row, customer_id: "ILS"
        self.env = os.environ.pop("GOOGLE_ADS_DEVELOPER_TOKEN", None)
        gads._planner_local.call = {}

    def tearDown(self):
        for obj, name, value in self.saved:
            setattr(obj, name, value)
        os.environ.pop("GOOGLE_ADS_DEVELOPER_TOKEN", None)
        if self.env is not None:
            os.environ["GOOGLE_ADS_DEVELOPER_TOKEN"] = self.env

    def call(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = fn(*args)
        return result, out.getvalue()


class TheFourFacts(Base):
    def test_a_success_leaves_one_line_with_the_four_facts(self):
        self.answer = _Response(200, {"results": [{"text": "נעלי כלה", "keywordIdeaMetrics": {"avgMonthlySearches": "1300"}}]})
        ideas, log = self.call(gads.generate_keyword_ideas, "t", "4752161499", ["נעלי כלה"])
        lines = [ln for ln in log.splitlines() if "keyword_planner call=" in ln]
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"call=generateKeywordIdeas at=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00 ok=yes")
        self.assertIn("developer_token_header=no", lines[0])
        self.assertIn("oauth_project=554652696367", lines[0])
        self.assertIn('google_said="200 OK, 1 result(s)"', lines[0])
        call = gads.last_planner_call()
        self.assertEqual((call["ok"], call["developer_token_header_sent"], call["oauth_project_number"]), (True, False, "554652696367"))
        self.assertEqual(ideas[0]["monthly_searches"], 1300)

    def test_a_refusal_leaves_one_line_with_googles_exact_words(self):
        self.answer = _Response(403, REFUSAL)
        with self.assertRaises(RuntimeError) as e:
            self.call(gads.generate_keyword_ideas, "t", "4752161499", ["נעלי כלה"])
        self.assertIn(GOOGLE_WORDS, str(e.exception))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(RuntimeError):
            gads.keyword_metrics("t", "4752161499", ["נעלי כלה"])
        lines = [ln for ln in out.getvalue().splitlines() if "keyword_planner call=" in ln]
        self.assertEqual(len(lines), 1)
        self.assertIn("call=generateKeywordHistoricalMetrics", lines[0])
        self.assertIn("ok=no", lines[0])
        self.assertIn("PERMISSION_DENIED", lines[0])
        self.assertIn("explorer access", lines[0])
        self.assertEqual(gads.last_planner_call()["google_said"], GOOGLE_WORDS)

    def test_a_call_that_did_not_complete_says_so(self):
        self.answer = TimeoutError("timed out")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(TimeoutError):
            gads.generate_keyword_ideas("t", "1", ["x"])
        self.assertIn("ok=no", out.getvalue())
        self.assertIn("no answer from Google: TimeoutError", out.getvalue())

    def test_the_header_is_reported_yes_or_no_never_its_value(self):
        os.environ["GOOGLE_ADS_DEVELOPER_TOKEN"] = "SECRET-TOKEN-VALUE"
        _, log = self.call(gads.generate_keyword_ideas, "t", "1", ["x"])
        self.assertIn("developer_token_header=yes", log)
        self.assertNotIn("SECRET-TOKEN-VALUE", log)
        self.assertNotIn("SECRET-TOKEN-VALUE", str(gads.last_planner_call()))
        self.assertNotIn("abcdefg", log)                         # the project number only, not the client id
        self.assertEqual(gads.call_facts(), {"developer_token_header_sent": True, "oauth_project_number": "554652696367"})

    def test_an_unreadable_client_id_is_unknown_not_a_guess(self):
        gads.get_key = lambda name: ""
        self.assertEqual(gads.call_facts()["oauth_project_number"], "unknown")

    def test_both_planner_calls_go_through_the_one_logged_path(self):
        source = _src("core", "google_ads_service.py")
        self.assertEqual(source.count('_planner_call("generateKeywordIdeas"'), 1)
        self.assertEqual(source.count('_planner_call("generateKeywordHistoricalMetrics"'), 1)
        self.assertEqual(source.count(":generateKeyword"), 0)        # no second, unlogged way to reach either


class TheButtonIsLive(Base):
    def test_the_probe_calls_google_every_time(self):
        for _ in range(3):
            out, _log = self.call(ga.keyword_planner_probe, 27, "נעלי כלה")
            self.assertTrue(out["live"])
        self.assertEqual(len(self.sent), 3)
        source = _src("agents", "google_ads_agent.py").split("def keyword_planner_probe(", 1)[1].split("\ndef ", 1)[0]
        self.assertNotIn("planner_probe()", source)                 # the stored record is never read in its place

    def test_an_answer_carries_the_four_facts_and_the_currency(self):
        self.answer = _Response(200, {"results": [{"text": "נעלי כלה", "keywordIdeaMetrics": {
            "avgMonthlySearches": "1300", "lowTopOfPageBidMicros": "1200000", "highTopOfPageBidMicros": "3400000"}}]})
        out, _ = self.call(ga.keyword_planner_probe, 27, "נעלי כלה")
        self.assertEqual((out["state"], out["currency"], out["customer_id"]), ("answered", "ILS", "475-216-1499"))
        self.assertEqual(set(out["call"]) >= {"called_at", "developer_token_header_sent", "oauth_project_number", "google_said"}, True)
        self.assertNotIn("bids_in", out)
        state, _detail, by, call = self.recorded[-1]
        self.assertEqual((state, by, call["oauth_project_number"]), ("answered", "admin probe", "554652696367"))

    def test_a_refusal_carries_them_too(self):
        self.answer = _Response(403, REFUSAL)
        out, _ = self.call(ga.keyword_planner_probe, 27, "נעלי כלה")
        self.assertEqual(out["state"], "refused")
        self.assertIn("explorer access", out["error"])
        self.assertEqual(out["call"]["google_said"], GOOGLE_WORDS)
        self.assertRegex(out["call"]["called_at"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(self.recorded[-1][0], "refused")

    def test_our_own_guard_is_not_google_refusing(self):
        def over(cid, increment=None):
            raise quota.ClientPlannerLimit(cid, quota.PLANNER_PER_CLIENT_PER_DAY)
        quota.spend_planner = over
        out, _ = self.call(ga.keyword_planner_probe, 27, "נעלי כלה")
        self.assertEqual(out["state"], "not_sent")
        self.assertEqual((self.sent, self.recorded), ([], []))

    def test_the_page_shows_history_below_the_live_answer_with_its_own_date(self):
        page = _src("dashboard", "admin", "connections", "index.html")
        self.assertLess(page.index('id="gaConnOut"'), page.index('id="gaHistoryOut"'))
        self.assertIn("היסטוריה, לא בדיקה חיה", page)
        self.assertIn("בדיקה חיה", page)
        self.assertNotIn("gaPlannerLine", page)                    # the stored value is no longer in the status line
        history = page.split("function gaPlannerHistory", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("gaCallFacts(p)", history)
        for fact in ("called_at", "developer_token_header_sent", "oauth_project_number", "google_said"):
            self.assertIn(fact, page.split("function gaCallFacts", 1)[1].split("\n}\n", 1)[0], fact)
        self.assertIn("gaCallFacts(d.call)", page.split("async function gaKeywordPlanner", 1)[1])

    def test_the_stored_answer_is_marked_history(self):
        doc = _src("core", "google_ads_quota.py")
        self.assertIn("THIS IS HISTORY", doc)
        self.assertIn('"history": True', doc)


class TheQuota(Base):
    def test_every_planner_function_counts_once_on_the_shared_ceiling_and_on_the_client(self):
        for fn, args in ((ga.keyword_planner_probe, (27, "x")), (ga.keyword_volumes, (27, ["x"])),
                         (ga.keyword_prices, (27, ["x"])), (ga.keyword_planner_figures, (27, ["x"])),
                         (ga.keyword_ideas, (27, ["x"]))):
            self.counted.clear(), self.planner_spent.clear()
            self.call(fn, *args)
            self.assertEqual(self.counted, [1], fn.__name__)                # the shared ceiling (google_ads_service)
            self.assertEqual(self.planner_spent, [27], fn.__name__)         # the client's own share

    def test_the_shared_count_is_the_one_ceiling(self):
        source = _src("core", "google_ads_service.py").split("def _planner_call(", 1)[1].split("\ndef ", 1)[0]
        self.assertLess(source.index("_count_operation()"), source.index("httpx.post("))    # counted BEFORE it goes out
        self.assertIn("google_ads_quota.spend(operations)", _src("core", "google_ads_service.py"))
        self.assertEqual(quota.OPERATIONS_PER_DAY, 15000)

    def test_one_client_cannot_use_the_day_up(self):
        quota.spend_planner = self.saved[5][2]                      # the real one
        tally = {"n": 0}

        def increment():
            tally["n"] += 1
            return tally["n"]
        for _ in range(quota.PLANNER_PER_CLIENT_PER_DAY):
            quota.spend_planner(27, increment)
        with self.assertRaises(quota.ClientPlannerLimit) as e:
            quota.spend_planner(27, increment)
        self.assertIsInstance(e.exception, quota.QuotaExceeded)     # never recorded as Google refusing
        self.assertIn("client 27", str(e.exception))
        self.assertLess(quota.PLANNER_PER_CLIENT_PER_DAY * 20, quota.OPERATIONS_PER_DAY)   # 20 such clients still fit

    def test_the_clients_share_is_its_own_row(self):
        self.assertEqual(quota.PLANNER_PLATFORM.format(client_id=27), "google_ads_planner:27")
        self.assertNotEqual(quota.PLANNER_PLATFORM.format(client_id=27), quota.PLANNER_PLATFORM.format(client_id=28))

    def test_the_clients_rows_are_deleted_with_the_client(self):
        # the rows carry the client id in `platform`, not in a client_id column: no table sweep finds them
        source = _src("core", "client_deletion.py")
        self.assertIn("PLANNER_PLATFORM.format(client_id=int(i))", source)
        clear = source.split("def _clear_settings(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('_delete_query("api_call_counters").in_("platform", _counter_platforms(ids)).execute()', clear)
        verify = source.split("def _verify(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('.in_("platform", _counter_platforms(ids))', verify)        # a row left behind blocks the client row

    def test_a_counter_that_cannot_be_written_fails_open(self):
        quota.spend_planner = self.saved[5][2]
        self.assertEqual(quota.spend_planner(27, lambda: 0), 0)


class TheVolumesService(Base):
    """ "It never fails" must not mean "it can hide a failure". """

    def test_an_answer_names_the_phrases_with_no_data(self):
        self.answer = _Response(200, {"results": [{"text": "נעלי כלה", "keywordMetrics": {"avgMonthlySearches": "1300", "competition": "HIGH"}},
                                                  {"text": "נעלי כלה בעיצוב אישי", "keywordMetrics": {}}]})
        out, _ = self.call(ga.keyword_volumes, 27, ["נעלי כלה", "נעלי כלה בעיצוב אישי"])
        self.assertEqual((out["state"], out["asked"]), ("answered", 2))
        self.assertEqual(out["rows"], {"נעלי כלה": {"volume": 1300, "competition": "HIGH", "monthly": []}})
        self.assertEqual(out["no_data"], ["נעלי כלה בעיצוב אישי"])              # no data, never an estimate
        self.assertEqual(set(out["rows"]["נעלי כלה"]), {"volume", "competition", "monthly"})  # volumes: no plan, no price, no package

    def test_the_months_google_returned_come_back_oldest_first(self):
        # the field names are Google's documented ones (read 2026-12-04); a month with no readable count is left out
        metrics = {"avgMonthlySearches": "1300", "lowTopOfPageBidMicros": "1200000", "highTopOfPageBidMicros": "4500000",
                   "monthlySearchVolumes": [{"year": "2026", "month": "NOVEMBER", "monthlySearches": "1600"},
                                            {"year": "2025", "month": "DECEMBER", "monthlySearches": "900"},
                                            {"year": "2026", "month": "OCTOBER"}, {"year": "2026", "month": "SMARCH", "monthlySearches": "5"}]}
        self.answer = _Response(200, {"results": [{"text": "נעלי כלה", "keywordMetrics": metrics}]})
        out, _ = self.call(ga.keyword_volumes, 27, ["נעלי כלה"])
        self.assertEqual(out["rows"]["נעלי כלה"]["monthly"], [{"year": 2025, "month": 12, "searches": 900},
                                                              {"year": 2026, "month": 11, "searches": 1600}])
        self.assertNotIn("low_bid", out["rows"]["נעלי כלה"])                     # a bid is given only when asked for

    def test_bids_are_given_only_in_the_accounts_own_shekels(self):
        metrics = {"avgMonthlySearches": "1300", "lowTopOfPageBidMicros": "1200000", "highTopOfPageBidMicros": "4500000"}
        self.answer = _Response(200, {"results": [{"text": "נעלי כלה", "keywordMetrics": metrics}]})
        saved = ga._currency
        try:
            ga._currency = lambda row, customer_id: "ILS"
            out, _ = self.call(ga.keyword_volumes, 27, ["נעלי כלה"], True)
            self.assertEqual((out["currency"], out["rows"]["נעלי כלה"]["low_bid"], out["rows"]["נעלי כלה"]["high_bid"]), ("ILS", 1.2, 4.5))
            ga._currency = lambda row, customer_id: "USD"
            out, _ = self.call(ga.keyword_volumes, 27, ["נעלי כלה"], True)
            self.assertEqual(out["bids_reason"], "account_currency:USD")          # never converted
            self.assertNotIn("low_bid", out["rows"]["נעלי כלה"])
            self.assertEqual(out["rows"]["נעלי כלה"]["volume"], 1300)             # the volume still stands
        finally:
            ga._currency = saved

    def test_a_refusal_is_in_the_answer(self):
        self.answer = _Response(403, REFUSAL)
        out, log = self.call(ga.keyword_volumes, 27, ["נעלי כלה"])
        self.assertEqual((out["state"], out["rows"]), ("refused", {}))
        self.assertIn("explorer access", out["error"])
        self.assertEqual(out["call"]["google_said"], GOOGLE_WORDS)
        self.assertIn("keyword volumes read failed", log)

    def test_a_call_that_did_not_complete_is_in_the_answer(self):
        self.answer = ConnectionError("reset")
        out, _ = self.call(ga.keyword_volumes, 27, ["נעלי כלה"])
        self.assertEqual(out["state"], "refused")
        self.assertIn("no answer from Google", out["call"]["google_said"])

    def test_no_connection_is_said(self):
        ga._stored_row = lambda cid: {}
        out, _ = self.call(ga.keyword_volumes, 27, ["נעלי כלה"])
        self.assertEqual((out["state"], out["rows"], self.sent), ("not_connected", {}, []))

    def test_the_organic_research_keeps_what_the_call_did(self):
        from core import organic_plan as op
        saved = (ga.keyword_volumes, op._volumes_alert)
        alerts = []
        op._volumes_alert = alerts.extend
        try:
            ga.keyword_volumes = lambda cid, words: {"state": "refused", "asked": 2, "rows": {}, "no_data": [], "error": GOOGLE_WORDS}
            rows, record = op._planner_volumes(27, ["a", "b"])
            self.assertEqual((rows, record["state"], record["measured"]), ({}, "refused", 0))
            self.assertIn("explorer access", record["error"])
            self.assertEqual(len(alerts), 1)                                    # the owner hears it
            self.assertIn("every volume in this research is an estimate", alerts[0])
            ga.keyword_volumes = lambda cid, words: {"state": "answered", "asked": 2, "rows": {"a": {"volume": 10, "competition": None}},
                                                     "no_data": ["b"]}
            rows, record = op._planner_volumes(27, ["a", "b"])
            self.assertEqual((list(rows), record["state"], record["measured"], record["no_data"]), (["a"], "answered", 1, ["b"]))
            self.assertEqual(len(alerts), 1)

            def boom(cid, words):
                raise RuntimeError("x")
            ga.keyword_volumes = boom
            self.assertEqual(op._planner_volumes(27, ["a"])[1]["state"], "error")
        finally:
            ga.keyword_volumes, op._volumes_alert = saved

    def test_uri_is_told_what_the_call_did(self):
        source = _src("core", "organic_plan.py")
        self.assertIn('out["volumes_read"]', source)
        self.assertIn("never give a number", source)
        self.assertIn('value["research"]["volumes"] = volumes', source)


class Discovery(Base):
    def _answer(self):
        self.answer = _Response(200, {"results": [
            {"text": "מתנות לחג", "keywordIdeaMetrics": {"avgMonthlySearches": "2400", "competition": "HIGH",
                                                          "lowTopOfPageBidMicros": "1200000", "highTopOfPageBidMicros": "3400000"}},
            {"text": "מתנה מיוחדת", "keywordIdeaMetrics": {"avgMonthlySearches": "880"}},
            {"text": "נעלי כלה בעיצוב אישי", "keywordIdeaMetrics": {}}]})

    def test_real_ideas_and_no_data_kept_apart(self):
        self._answer()
        out, _ = self.call(ga.keyword_ideas, 27, ["מתנות", "נעלי כלה בעיצוב אישי"])
        self.assertEqual((out["state"], out["currency"]), ("answered", "ILS"))
        self.assertEqual([i["keyword"] for i in out["ideas"]], ["מתנות לחג", "מתנה מיוחדת"])
        self.assertEqual((out["ideas"][0]["low_bid"], out["ideas"][0]["high_bid"]), (1.2, 3.4))
        self.assertEqual((out["ideas"][1]["low_bid"], out["ideas"][1]["high_bid"]), (None, None))     # not zero, not a guess
        self.assertEqual(out["no_data"], ["נעלי כלה בעיצוב אישי", "מתנות"])     # the idea with nothing, and the seed that did not return
        self.assertEqual(out["at"], out["call"]["called_at"])
        self.assertEqual(self.recorded[-1][2], "chat keyword ideas")

    def test_what_the_client_reads(self):
        self._answer()
        out, _ = self.call(ga.keyword_ideas, 27, ["מתנות", "נעלי כלה בעיצוב אישי"])
        saved = clock._zone
        clock._zone = lambda name: timezone.utc if name == "UTC" else timezone(timedelta(hours=2))
        try:
            text = ki.render(out, "he")
        finally:
            clock._zone = saved
        self.assertIn("מתנות לחג: כ-2,400 חיפושים בחודש · עלות לקליק משוערת ₪1.2 עד ₪3.4", text)
        self.assertIn("מתנה מיוחדת: כ-880 חיפושים בחודש · אין הערכת מחיר", text)
        head, _, tail = text.partition("אין נתונים מגוגל לביטויים האלה")
        self.assertIn("• נעלי כלה בעיצוב אישי", tail)                           # under the no-data heading only
        self.assertNotIn("נעלי כלה בעיצוב אישי", head.split("מה שגוגל החזירה עם נתונים:", 1)[1])    # never among the phrases with data
        self.assertIn("(שעון ישראל)", text)                                     # the reading's time names its zone
        self.assertNotRegex(text, r"CPC|HIGH|MEDIUM|LOW|generateKeywordIdeas|Keyword Planner|micros", )

    def test_another_currency_is_labelled_and_never_a_shekel(self):
        self._answer()
        ga._currency = lambda row, customer_id: "USD"
        out, _ = self.call(ga.keyword_ideas, 27, ["מתנות"])
        text = ki.render(out, "he")
        self.assertIn("1.2 USD", text)
        self.assertNotIn("₪", text)
        self.assertIn("לא המרנו", text)
        self.assertEqual(out["ideas"][0]["low_bid"], 1.2)                        # the same number: nothing was converted

    def test_an_unread_currency_gives_no_price_at_all(self):
        self._answer()

        def unread(row, customer_id):
            raise RuntimeError("x")
        ga._currency = unread
        out, _ = self.call(ga.keyword_ideas, 27, ["מתנות"])
        self.assertEqual(out["currency"], "")
        self.assertTrue(all(i["low_bid"] is None and i["high_bid"] is None for i in out["ideas"]))
        text = ki.render(out, "he")
        self.assertNotRegex(text, r"₪|\d\.\d")
        self.assertIn("אין כאן מחירים בכלל", text)

    def test_a_failed_call_shows_no_figure(self):
        self.answer = _Response(403, REFUSAL)
        out, _ = self.call(ga.keyword_ideas, 27, ["מתנות"])
        self.assertEqual(out["state"], "refused")
        for lang in ki.LANGS:
            self.assertNotRegex(ki.render(out, lang), r"\d", lang)
        self.assertNotRegex(ki.render({"state": "not_sent"}, "he"), r"\d")
        self.assertIn("Google Ads", ki.render({"state": "not_connected"}, "he"))
        self.assertNotEqual(ki.render({"state": "not_sent"}, "he"), ki.render(out, "he"))    # our guard is not Google refusing

    def test_every_line_in_five_languages_and_in_client_words(self):
        for key, table in ki.TEXT.items():
            self.assertEqual(set(table), set(ki.LANGS), key)
            for lang, text in table.items():
                self.assertNotRegex(text, re.compile(r"\bCPC\b|\bCTR\b|Keyword Planner|generateKeyword", re.I), f"{key}/{lang}")
        from core import client_speech
        for key, table in ki.TEXT.items():
            self.assertEqual(client_speech.find(table["he"], "he"), [], key)

    def test_seeds_are_cleaned_and_capped(self):
        self.assertEqual(ki.seeds_of({"seeds": [" מתנות  לחג ", "", "מתנות לחג", "a", 5, "x1", "x2", "x3", "x4", "x5"]}),
                         ["מתנות לחג", "x1", "x2", "x3", "x4"])
        self.assertEqual(ki.seeds_of(None), [])
        self.assertEqual(ki.seeds_of({"seeds": "מתנות"}), [])

    def test_the_chat_path_is_wired_for_the_paid_search_specialist_only(self):
        agent = _src("agents", "support_agent.py")
        body = agent.split("def _answer_persona_question(", 1)[1]
        self.assertIn('ideas = persona_id == "google"', body)
        self.assertIn("return _keyword_ideas_turn(client_id, message, seeds, client)", body)
        turn = agent.split("def _keyword_ideas_turn(", 1)[1].split("\nPERSONA_SYSTEM_TEMPLATE", 1)[0]
        self.assertIn("google_ads_agent.keyword_ideas(client_id, seeds)", turn)
        self.assertIn("keyword_ideas.render(answer, lang", turn)
        self.assertNotIn("result.get(\"reply\")", turn)             # the model's line is dropped: code writes the answer
        self.assertIn("alert_handoff", turn)                         # a failed lookup is visible on our side
        self.assertIn("never estimated", ki.RULE)
        self.assertIn("Uri's", ki.RULE)


class TheCurrency(Base):
    def test_shekel_figures_come_only_from_an_account_that_reports_in_shekels(self):
        ga._currency = lambda row, customer_id: "USD"
        self.answer = _Response(200, {"results": [{"text": "x", "keywordIdeaMetrics": {
            "avgMonthlySearches": "10", "lowTopOfPageBidMicros": "1000000", "highTopOfPageBidMicros": "2000000"}}]})
        figures, _ = self.call(ga.keyword_planner_figures, 27, ["x"])
        prices, _ = self.call(ga.keyword_prices, 27, ["x"])
        self.assertEqual((figures, prices), ({"reason": "account_currency:USD"}, {"reason": "account_currency:USD"}))
        self.assertEqual(self.sent, [])                              # and Google is not even asked for prices we could not use

    def test_the_connection_check_reads_it_from_the_account(self):
        self.assertIn("customer.currency_code", ga._PROBE_GAQL)
        self.assertIn('currency=customer.get("currencyCode", "")', _src("agents", "google_ads_agent.py"))
        page = _src("dashboard", "admin", "connections", "index.html")
        self.assertIn("המטבע שהחשבון מדווח בו", page)
        self.assertNotIn("ההצעות במטבע של החשבון.", page)           # the footer that never said which

    def test_it_is_read_never_assumed(self):
        ga._currency = self.saved[-1][2]                             # the real one
        saved = ga.gads.search
        asked = []
        ga._currency_cache.clear()
        ga.gads.search = lambda token, customer, gaql: asked.append(gaql) or [{"customer": {"currencyCode": "ILS"}}]
        try:
            self.assertEqual(ga.account_currency(27), {"currency": "ILS", "customer_id": "475-216-1499"})
            self.assertEqual(ga.account_currency(27)["currency"], "ILS")
            self.assertEqual(len(asked), 1)                           # remembered for a day: one operation
            ga._currency_cache.clear()
            ga.gads.search = lambda *a: []
            self.assertEqual(ga.account_currency(27)["currency"], "")   # not returned = unknown, never "ILS"
        finally:
            ga.gads.search = saved
            ga._currency_cache.clear()


if __name__ == "__main__":
    unittest.main()
