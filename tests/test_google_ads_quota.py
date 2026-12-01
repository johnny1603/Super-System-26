"""The Google Ads daily operations ceiling is seen before it is hit, no
developer token is required, and the admin can ask what a client's connection
really is (core/google_ads_quota, core/google_ads_service, google_ads_agent).

Run: python tests/test_google_ads_quota.py
"""
import glob
import os
import re
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import google_ads_health as gh   # noqa: E402  (stdlib only)
from core import google_ads_quota as gq    # noqa: E402  (stdlib only)


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Counter:
    """A day's tally: what `count` reads and `increment` writes."""

    def __init__(self, used=0):
        self.used = used

    def read(self):
        return self.used

    def add(self):
        self.used += 1
        return self.used


class Quota(unittest.TestCase):
    def test_remaining_comes_from_the_days_tally(self):
        s = gq.status(lambda: 880)
        self.assertEqual((s["used"], s["limit"], s["remaining"], s["alert_at"]), (880, 15000, 14120, 7500))
        self.assertNotIn("access_level", s)                                      # no access level is asserted anywhere
        self.assertIn("not a reading of Google", s["limit_source"])
        self.assertIn("not a figure from Google", s["source"])
        self.assertEqual(gq.status(lambda: 50000)["remaining"], 0)               # never negative

    def test_an_unreadable_tally_is_unknown_never_a_guessed_zero(self):
        s = gq.status(lambda: None)
        self.assertEqual((s["known"], s["used"], s["remaining"]), (False, None, None))
        self.assertFalse(gq.require(1, lambda: None)["known"])                   # not a refusal

    def test_work_that_does_not_fit_is_refused_by_name(self):
        self.assertEqual(gq.require(1, lambda: 14999)["remaining"], 1)
        with self.assertRaises(gq.QuotaExceeded) as caught:
            gq.require(1, lambda: 15000)
        self.assertIn("15000 of 15000 used, 0 left, 1 needed", str(caught.exception))
        self.assertIn("shared by all clients", str(caught.exception))
        self.assertTrue(issubclass(gq.QuotaExceeded, RuntimeError))             # existing `except` paths still catch it

    def test_a_mutate_that_does_not_fit_is_refused_whole_and_not_counted(self):
        tally = Counter(14990)
        with self.assertRaises(gq.QuotaExceeded) as caught:
            gq.spend(25, tally.read, tally.add, lambda text: None)
        self.assertEqual(tally.used, 14990)                                      # nothing of it was counted
        self.assertEqual(caught.exception.needed, 25)
        self.assertEqual(gq.spend(10, tally.read, tally.add, lambda text: None), 15000)   # exactly fits

    def test_a_single_operation_past_the_limit_is_refused(self):
        tally = Counter(15000)
        with self.assertRaises(gq.QuotaExceeded) as caught:
            gq.spend(1, tally.read, tally.add, lambda text: None)
        self.assertIn("15000 of 15000 used, 0 left", str(caught.exception))
        self.assertEqual(gq.spend(1, lambda: None, lambda: 0, lambda text: None), 0)     # counter down: fails open

    def test_the_owner_is_alerted_once_at_half(self):
        sent, tally = [], Counter(7490)
        gq.spend(25, tally.read, tally.add, sent.append)                         # crosses 7500 inside one mutate
        self.assertEqual(len(sent), 1)
        self.assertIn("7500 of 15000", sent[0])
        self.assertIn("our own guard", sent[0])
        for _ in range(30):
            gq.spend(1, tally.read, tally.add, sent.append)
        self.assertEqual(len(sent), 1)                                           # not again the same day

        def broken(text):
            raise RuntimeError("sink down")
        gq.spend(1, lambda: 7499, lambda: 7500, broken)                          # never breaks a call

    def test_the_ceiling_is_one_constant(self):
        saved = gq.OPERATIONS_PER_DAY
        gq.OPERATIONS_PER_DAY = 30000                                            # the owner moved our guard
        try:
            s = gq.status(lambda: 3000)
            self.assertEqual((s["limit"], s["remaining"], s["alert_at"]), (30000, 27000, 15000))
            gq.require(1, lambda: 15000)                                         # no longer a refusal
        finally:
            gq.OPERATIONS_PER_DAY = saved
        hits = []
        for path in glob.glob(os.path.join(ROOT, "core", "*.py")) + glob.glob(os.path.join(ROOT, "agents", "*.py")):
            with open(path, encoding="utf-8") as f:
                if re.search(r"=\s*2_?880\b|=\s*15_?000\b.*[Oo]peration", f.read()):
                    hits.append(os.path.basename(path))
        self.assertEqual(hits, ["google_ads_quota.py"])
        self.assertNotIn("DAILY_OP_LIMIT", _src("core", "google_ads_service.py"))

    def test_nothing_in_the_repo_asserts_what_google_allows_us(self):
        # A tier name is a claim about the outside world frozen when it was written (owner, 2026-12-01).
        claim = re.compile(r"\b(Explorer|Basic|Standard)\s+access\b|ACCESS_LEVEL|access_level|access level:|API Center|"
                           r"needs Basic|at Explorer|at Basic|GA_LEVEL", re.I)
        hits = []
        for folder, pattern in (("core", "*.py"), ("agents", "*.py"), ("docs", "*.md"), ("knowledge", "*.md"), ("scripts", "*"),
                                (os.path.join(".claude", "skills", "*"), "*.md"), (os.path.join("dashboard", "**"), "*.html"), ("", "CLAUDE.md")):
            for path in glob.glob(os.path.join(ROOT, folder, pattern), recursive=True):
                if not os.path.isfile(path):
                    continue
                with open(path, encoding="utf-8", errors="ignore") as f:
                    for n, line in enumerate(f, 1):
                        if claim.search(line):
                            hits.append(f"{os.path.relpath(path, ROOT)}:{n}")
        self.assertEqual(hits, [])

    def test_what_keyword_planner_answered_is_a_dated_record_not_a_claim(self):
        rows, saved = {}, gq._probe_db

        class Table:
            def __getattr__(self, name):
                return lambda *a, **k: self

            def upsert(self, row, **k):
                rows[row["key"]] = row["value"]
                return self

            def execute(self):
                return type("R", (), {"data": [{"value": rows[gq.PROBE_KEY]}] if gq.PROBE_KEY in rows else []})()
        gq._probe_db = lambda: type("D", (), {"table": lambda self, name: Table()})()
        try:
            self.assertEqual(gq.planner_probe(), {"state": "never_asked"})       # never a default answer
            gq.record_planner("refused", "403 whatever Google says", "admin probe")
            got = gq.planner_probe()
            self.assertEqual((got["state"], got["detail"], bool(got["at"])), ("refused", "403 whatever Google says", True))
            gq.record_planner("answered", "", "scenario model")
            self.assertEqual(gq.planner_probe()["state"], "answered")
            gq.record_planner("maybe")                                           # not a state: ignored
            self.assertEqual(gq.planner_probe()["state"], "answered")
            gq._probe_db = lambda: (_ for _ in ()).throw(RuntimeError("db down"))
            self.assertEqual(gq.planner_probe(), {"state": "unreadable"})
            gq.record_planner("answered")                                        # never raises
        finally:
            gq._probe_db = saved


# ─── The real service and agent, dependencies stubbed (as tests/test_google_ads_health) ───

class _HTTPStatusError(Exception):
    def __init__(self, message, *, request=None, response=None):
        super().__init__(message)
        self.request, self.response = request, response


_STUBBED = ("supabase", "httpx", "agents.keys_agent", "core.api_call_counters", "core.lead_tracking",
            "core.agent_base", "core.claude_json", "core.secrets_vault", "core.chat_fallback",
            "agents.google_ads_agent", "core.google_ads_service")


def _module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


def _missing_key(name):
    raise ValueError(f"Missing key: {name}")


class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved_modules = {n: sys.modules.get(n) for n in _STUBBED}
        cls.posts = []

        def post(url, headers=None, json=None, timeout=None):
            cls.posts.append((url, headers, json))
            return types.SimpleNamespace(status_code=200, json=lambda: {"results": []}, text="")
        sys.modules.update({
            "supabase": _module("supabase", create_client=lambda *a: None),
            "httpx": _module("httpx", HTTPStatusError=_HTTPStatusError, post=post, get=post, Response=object,
                             Request=object, Client=object, TimeoutException=TimeoutError, TransportError=OSError),
            # every key is MISSING: a call that still needs one fails loudly
            "agents.keys_agent": _module("agents.keys_agent", get_key=_missing_key),
            "core.api_call_counters": _module("core.api_call_counters", increment_call_counter=lambda *a, **k: 1),
            "core.lead_tracking": _module("core.lead_tracking"),
            "core.agent_base": _module("core.agent_base", agent_alert=lambda src, issues: None,
                                       log_step=lambda *a, **k: None, timed_step=lambda agent, step, fn: fn()),
            "core.claude_json": _module("core.claude_json", ClaudeJSONError=Exception, safe_claude_json_call=None),
            "core.secrets_vault": _module("core.secrets_vault", hydrate=lambda row: row),
            "core.chat_fallback": _module("core.chat_fallback", alert_once=lambda *a, **k: None),
        })
        for name in ("agents.google_ads_agent", "core.google_ads_service"):
            sys.modules.pop(name, None)
        import agents.google_ads_agent as agent
        import core.google_ads_service as service
        cls.agent, cls.service = agent, service

    @classmethod
    def tearDownClass(cls):
        for name, module in cls._saved_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def setUp(self):
        self.posts.clear()
        self.saved = (self.service._access_token, self.service._count_operation, self.service.search,
                      self.agent._stored_row, gh._db, gh._alert, os.environ.pop("GOOGLE_ADS_DEVELOPER_TOKEN", None))
        self.service._access_token = lambda refresh_token: "access"
        self.counted = []
        self.service._count_operation = lambda operations=1: self.counted.append(operations)
        self.dead = []
        gh._db = lambda: (_ for _ in ()).throw(RuntimeError("no database in tests"))
        gh._alert = self.dead.append
        gh._memory.clear()

    def tearDown(self):
        (self.service._access_token, self.service._count_operation, self.service.search,
         self.agent._stored_row, gh._db, gh._alert, token) = self.saved
        os.environ.pop("GOOGLE_ADS_DEVELOPER_TOKEN", None)
        if token is not None:
            os.environ["GOOGLE_ADS_DEVELOPER_TOKEN"] = token
        gh._memory.clear()

    def test_a_missing_developer_token_stops_nothing(self):
        self.assertEqual(self.service.search("refresh", "1234567890", "SELECT customer.id FROM customer"), [])
        headers = self.posts[0][1]
        self.assertNotIn("developer-token", headers)
        self.assertEqual(headers["Authorization"], "Bearer access")
        os.environ["GOOGLE_ADS_DEVELOPER_TOKEN"] = "configured"
        self.assertEqual(self.service._headers("refresh")["developer-token"], "configured")   # sent when set, never required
        source = _src("core", "google_ads_service.py")
        self.assertNotIn('get_key("GOOGLE_ADS_DEVELOPER_TOKEN")', source)
        self.assertNotIn('"GOOGLE_ADS_DEVELOPER_TOKEN":', _src("agents", "keys_agent.py"))   # no "Missing keys" warning

    def test_a_mutate_counts_one_per_operation_and_a_read_counts_one(self):
        self.service.search("refresh", "1234567890", "SELECT customer.id FROM customer")
        self.service.atomic_mutate("refresh", "1234567890", [{"a": 1}] * 25)
        self.service.mutate_ad_group_criteria("refresh", "1234567890", [{"a": 1}] * 3)
        self.service.mutate_ad_group_ads("refresh", "1234567890", [{"a": 1}] * 2)
        self.assertEqual(self.counted, [1, 25, 3, 2])
        self.assertIn("google_ads_quota.spend(operations)", _src("core", "google_ads_service.py"))

    def test_a_refused_call_never_reaches_google(self):
        def refuse(operations=1):
            raise gq.QuotaExceeded({"used": 2880, "limit": 2880, "remaining": 0}, operations)
        self.service._count_operation = refuse
        with self.assertRaises(gq.QuotaExceeded):
            self.service.search("refresh", "1234567890", "SELECT customer.id FROM customer")
        self.assertEqual(self.posts, [])

    # ── what a client's connection really is ──

    def probe(self, row, search=None):
        self.agent._stored_row = lambda client_id: row
        self.calls = 0

        def counted(*a, **k):
            self.calls += 1
            return search(*a, **k)
        self.service.search = counted if search else (lambda *a, **k: self.fail("Google was called"))
        return self.agent.connection_probe(27)

    def test_never_authorised_says_what_the_client_does(self):
        out = self.probe({})
        self.assertEqual(out["state"], "never_authorised")
        self.assertIn("Connect on the Google Ads card", out["next_step"])
        self.assertIn("OWNS", out["next_step"])

    def test_a_consent_with_no_account_is_its_own_state(self):
        out = self.probe({"access_token": "refresh", "account_id": "", "status": self.agent.PENDING_STATUS})
        self.assertEqual(out["state"], "authorised_no_account_chosen")

    def test_authorised_and_readable_is_a_live_answer(self):
        row = {"access_token": "refresh", "account_id": "1234567890", "status": "active"}
        out = self.probe(row, lambda *a: [{"customer": {"descriptiveName": "Shop", "status": "ENABLED"}}])
        self.assertEqual((out["state"], out["account_name"], out["account_status"], out["customer_id"]),
                         ("authorised_readable", "Shop", "ENABLED", "123-456-7890"))
        self.assertEqual(self.calls, 1)                                          # one operation, no more

    def test_authorised_but_erroring_carries_googles_message_and_no_token(self):
        row = {"access_token": "refresh-SECRET", "account_id": "1234567890", "status": "active"}

        def boom(*a):
            raise RuntimeError("GAQL search failed - 403 PERMISSION_DENIED: The caller does not have permission")
        out = self.probe(row, boom)
        self.assertEqual(out["state"], "authorised_errors")
        self.assertIn("PERMISSION_DENIED", out["error"])
        self.assertNotIn("refresh-SECRET", str(out))

    def test_a_dead_grant_is_named_and_recorded(self):
        row = {"access_token": "refresh", "account_id": "1234567890", "status": "active"}

        def revoked(*a):
            raise self.service.GrantRevoked("invalid_grant", types.SimpleNamespace(request=None, status_code=400))
        out = self.probe(row, revoked)
        self.assertEqual((out["state"], out["error"]), ("authorised_grant_dead", "invalid_grant"))
        self.assertEqual(len(self.dead), 1)

    def test_an_unreadable_store_is_unknown_not_never_authorised(self):
        def broken(client_id):
            raise RuntimeError("db down")
        self.agent._stored_row = broken
        self.assertEqual(self.agent.connection_probe(27)["state"], "unknown")

    # ── Keyword Planner: Google's answer or Google's refusal, never a guess ──

    def planner(self, row, ideas):
        self.agent._stored_row = lambda client_id: row
        saved = self.service.generate_keyword_ideas
        self.addCleanup(setattr, self.service, "generate_keyword_ideas", saved)
        self.service.generate_keyword_ideas = ideas
        return self.agent.keyword_planner_probe(27, "  נעלי   כלה ")

    def test_keyword_ideas_is_one_counted_operation_for_israel_in_hebrew(self):
        saved = self.service.httpx.post
        self.addCleanup(setattr, self.service.httpx, "post", saved)

        def post(url, headers=None, json=None, timeout=None):
            self.posts.append((url, headers, json))
            return types.SimpleNamespace(status_code=200, text="", json=lambda: {"results": [
                {"text": "נעלי כלה", "keywordIdeaMetrics": {"avgMonthlySearches": "2400", "competition": "HIGH",
                                                            "lowTopOfPageBidMicros": "1200000", "highTopOfPageBidMicros": "4500000"}},
                {"text": "נעלי כלה נוחות"}]})
        self.service.httpx.post = post
        ideas = self.service.generate_keyword_ideas("refresh", "1234567890", ["נעלי כלה"])
        url, _, body = self.posts[0]
        self.assertTrue(url.endswith("/customers/1234567890:generateKeywordIdeas"))
        self.assertEqual((body["language"], body["geoTargetConstants"], body["keywordSeed"]),
                         ("languageConstants/1027", ["geoTargetConstants/2376"], {"keywords": ["נעלי כלה"]}))
        self.assertEqual(self.counted, [1])
        self.assertEqual((ideas[0]["monthly_searches"], ideas[0]["low_bid_micros"]), (2400, 1200000))
        self.assertIsNone(ideas[1]["monthly_searches"])                          # no figure from Google = None, never 0

    def test_the_figures_for_exactly_our_phrases_one_operation_and_no_other_phrase(self):
        saved = self.service.httpx.post
        self.addCleanup(setattr, self.service.httpx, "post", saved)

        def post(url, headers=None, json=None, timeout=None):
            self.posts.append((url, headers, json))
            return types.SimpleNamespace(status_code=200, text="", json=lambda: {"results": [
                {"text": "נעלי כלה", "closeVariants": ["נעל כלה"],
                 "keywordMetrics": {"avgMonthlySearches": "2400", "competition": "HIGH",
                                    "lowTopOfPageBidMicros": "1200000", "highTopOfPageBidMicros": "4500000"}},
                {"text": "נעלי ערב"}]})
        self.service.httpx.post = post
        got = self.service.keyword_metrics("refresh", "1234567890", ["נעלי כלה", " נעל  כלה ", "נעלי ערב", "לא חזר", "נעלי כלה"])
        url, _, body = self.posts[0]
        self.assertTrue(url.endswith("/customers/1234567890:generateKeywordHistoricalMetrics"))
        self.assertEqual(body["keywords"], ["נעלי כלה", "נעל כלה", "נעלי ערב", "לא חזר"])
        self.assertEqual((body["language"], body["geoTargetConstants"]), ("languageConstants/1027", ["geoTargetConstants/2376"]))
        self.assertEqual(self.counted, [1])
        self.assertEqual(sorted(got), ["נעל כלה", "נעלי כלה", "נעלי ערב"])      # a phrase Google did not return is absent
        self.assertEqual(got["נעל כלה"]["low_bid_micros"], 1200000)             # folded by Google into its close variant
        self.assertIsNone(got["נעלי ערב"]["low_bid_micros"])                    # no figure = None, never 0
        self.assertEqual(self.service.keyword_metrics("refresh", "1", []), {})
        self.assertEqual(self.counted, [1])                                      # nothing asked, nothing counted

    def test_prices_for_the_google_page_and_every_real_answer_is_recorded(self):
        from core import google_ads_quota as quota
        row = {"access_token": "refresh-SECRET", "account_id": "1234567890", "status": "active"}
        recorded = []
        saved = (self.service.keyword_metrics, self.service.search, quota.record_planner, self.agent._stored_row)
        self.addCleanup(lambda: (setattr(self.service, "keyword_metrics", saved[0]), setattr(self.service, "search", saved[1]),
                                 setattr(quota, "record_planner", saved[2]), setattr(self.agent, "_stored_row", saved[3])))
        quota.record_planner = lambda state, detail="", by="", call=None: recorded.append((state, by))
        self.agent._stored_row = lambda client_id: row
        self.agent._currency_cache.clear()        # the currency is remembered a day per account: each case reads its own
        self.service.search = lambda token, cid, gaql: [{"customer": {"currencyCode": "ILS"}}]
        self.service.keyword_metrics = lambda token, cid, phrases: {"קפה": {"monthly_searches": 900, "competition": "LOW",
                                                                            "low_bid_micros": 2340000, "high_bid_micros": 0}}
        out = self.agent.keyword_prices(27, ["קפה", "אספרסו", "קפה"])
        self.assertEqual(out["rows"], {"קפה": {"low_bid": 2.34, "high_bid": None, "monthly_searches": 900, "competition": "LOW"}})
        self.assertEqual((out["currency"], bool(out["at"])), ("ILS", True))
        self.assertNotIn("refresh-SECRET", str(out))
        self.agent._currency_cache.clear()
        self.service.search = lambda token, cid, gaql: [{"customer": {"currencyCode": "USD"}}]
        self.assertEqual(self.agent.keyword_prices(27, ["קפה"])["reason"], "account_currency:USD")     # never converted

        def refused(*a):
            raise RuntimeError("403 PERMISSION_DENIED")
        self.agent._currency_cache.clear()
        self.service.search = lambda token, cid, gaql: [{"customer": {"currencyCode": "ILS"}}]
        self.service.keyword_metrics = refused
        self.assertEqual(self.agent.keyword_prices(27, ["קפה"])["reason"], "refused:RuntimeError")

        def our_guard(*a):
            raise quota.QuotaExceeded({"used": 15000, "limit": 15000, "remaining": 0}, 1)
        self.service.keyword_metrics = our_guard
        self.agent.keyword_prices(27, ["קפה"])
        self.assertEqual(recorded, [("answered", "google page prices"), ("refused", "google page prices")])   # our own guard is not Google refusing
        self.agent._stored_row = lambda client_id: {}
        self.assertEqual(self.agent.keyword_prices(27, ["קפה"])["reason"], "not_connected")
        self.assertEqual(self.agent.keyword_prices(27, [])["reason"], "no_phrase")

    def test_planner_answered_and_refused(self):
        row = {"access_token": "refresh-SECRET", "account_id": "1234567890", "status": "active"}
        out = self.planner(row, lambda *a: [{"keyword": "נעלי כלה", "monthly_searches": 2400, "competition": "HIGH",
                                            "competition_index": 80, "low_bid_micros": 1200000, "high_bid_micros": None}])
        self.assertEqual((out["state"], out["query"], out["exact"]), ("answered", "נעלי כלה", True))
        self.assertEqual((out["ideas"][0]["low_bid"], out["ideas"][0]["high_bid"]), (1.2, None))

        def refused(*a):
            raise RuntimeError("generateKeywordIdeas failed - 403 PERMISSION_DENIED: whatever Google says")
        out = self.planner(row, refused)
        self.assertEqual((out["state"], "whatever Google says" in out["error"]), ("refused", True))   # verbatim, not interpreted
        self.assertNotIn("refresh-SECRET", str(out))
        self.assertEqual(self.planner({}, lambda *a: self.fail("Google was called"))["state"], "not_connected")

    # ── The scenario model's read: a shekel bid range for what the client sells, or a named reason ──

    def figures(self, row, ideas, currency="ILS", phrases=("ארונות מטבח", "שולחנות")):
        self.agent._stored_row = lambda client_id: row
        saved = (self.service.generate_keyword_ideas, self.service.search)
        self.addCleanup(lambda: setattr(self.service, "generate_keyword_ideas", saved[0]) or setattr(self.service, "search", saved[1]))
        self.sent = []
        self.agent._currency_cache.clear()
        self.service.search = lambda token, cid, gaql: [{"customer": {"currencyCode": currency}}]
        self.service.generate_keyword_ideas = lambda token, cid, seeds: self.sent.append(seeds) or ideas
        return self.agent.keyword_planner_figures(27, list(phrases))

    def test_figures_for_the_scenario_model(self):
        row = {"access_token": "refresh-SECRET", "account_id": "1234567890", "status": "active"}
        ideas = [{"keyword": "איקאה", "monthly_searches": 90000, "competition": "LOW", "low_bid_micros": 400000, "high_bid_micros": 900000},
                 {"keyword": "שולחנות", "monthly_searches": 5400, "competition": "HIGH", "low_bid_micros": 2100000, "high_bid_micros": 6400000},
                 {"keyword": "ארונות מטבח", "monthly_searches": 1900, "competition": "HIGH", "low_bid_micros": 3000000, "high_bid_micros": None}]
        out = self.figures(row, ideas)
        self.assertEqual(self.sent, [["ארונות מטבח", "שולחנות"]])               # each thing the client sells is one seed
        # the client's own phrase that Google priced — not the biggest idea Google happened to add
        self.assertEqual((out["keyword"], out["monthly_searches"], out["low_bid"], out["high_bid"], out["currency"]),
                         ("שולחנות", 5400, 2.1, 6.4, "ILS"))
        self.assertNotIn("refresh-SECRET", str(out))
        # NEVER A PHRASE THE CLIENT DID NOT GIVE: Google priced a big retailer's name and none of the client's own
        other = self.figures(row, ideas[:1])
        self.assertEqual(other, {"reason": "phrases_not_priced", "ideas": 1, "priced_ideas": 1})
        self.assertNotIn("איקאה", str(other))

    def test_no_figures_is_a_reason_never_a_guess(self):
        row = {"access_token": "refresh", "account_id": "1234567890", "status": "active"}
        priced = [{"keyword": "שולחנות", "monthly_searches": 5400, "low_bid_micros": 2100000, "high_bid_micros": 6400000}]
        self.assertEqual(self.figures(row, priced, currency="USD")["reason"], "account_currency:USD")   # bids are never converted
        self.assertEqual(self.sent, [])                                          # and Google was not asked
        self.assertEqual(self.figures(row, [{"keyword": "שולחנות", "monthly_searches": 10, "low_bid_micros": None, "high_bid_micros": None}])["reason"],
                         "phrases_not_priced")
        self.assertEqual(self.figures({}, priced)["reason"], "not_connected")
        self.assertEqual(self.figures(row, priced, phrases=("  ",))["reason"], "no_phrase")

        def refused(*a):
            raise RuntimeError("403 PERMISSION_DENIED")
        self.agent._stored_row = lambda client_id: row
        self.service.generate_keyword_ideas = refused
        self.assertEqual(self.agent.keyword_planner_figures(27, ["שולחנות"])["reason"], "refused:RuntimeError")


class Wiring(unittest.TestCase):
    def test_admin_routes_and_the_card(self):
        server = _src("core", "api_server.py")
        for path, call in (("/api/admin/google-ads/quota", "google_ads_quota.status()"),
                           ("/api/admin/google-ads/connection", "connection_probe(client_id)"),
                           ("/api/admin/google-ads/keyword-planner", "keyword_planner_probe(client_id, q)")):
            route = server[server.index(f'@app.get("{path}")'):][:700]
            self.assertIn("_require_admin(request)", route)
            self.assertIn(call, route)
        page = _src("dashboard", "admin", "connections", "index.html")
        self.assertIn('api("/api/admin/google-ads/quota")', page)
        self.assertIn('"/api/admin/google-ads/connection?client_id="', page)
        self.assertLess(page.index('id="ytQuota"'), page.index('id="gaQuota"'))   # beside the YouTube counters
        self.assertIn("d.remaining", page)

    def test_ad_copy_asks_before_the_model_is_paid(self):
        agent = _src("agents", "google_ads_agent.py")
        body = agent[agent.index("def optimize_ad_copy("):agent.index("def _final_url_for(")]
        self.assertLess(body.index("google_ads_quota.require(1)"), body.index("safe_claude_json_call("))


if __name__ == "__main__":
    unittest.main()
