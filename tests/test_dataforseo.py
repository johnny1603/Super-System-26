"""The paid SEO-data connector (2026-12-03, docs/DATAFORSEO.md).

It spends real money, so these tests are the owner's order of work:
the ceiling is asked BEFORE a request leaves and fails closed; the money is
metered from the response's own cost; our "not sent" is never the vendor's
refusal; Hebrew search volumes never come from here; the sandbox is reachable
only through the owner's probe.

Stdlib only, no network. Run from the repo root:  python -I -B tests/test_dataforseo.py -v
"""
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SESSION_SECRET_KEY", "test-only-not-a-secret")

for _name, _attrs in (("anthropic", {"Anthropic": lambda *a, **k: None}), ("httpx", {}),
                      ("supabase", {"create_client": lambda *a, **k: None})):
    if _name not in sys.modules:
        _stub = types.ModuleType(_name)
        _stub.__dict__.update(_attrs)
        sys.modules[_name] = _stub

from core import dataforseo_budget as budget          # noqa: E402
from core import dataforseo_connector as dfs          # noqa: E402
from core import dataforseo_probe as probe            # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def ok(cost=0.002, result=None, task_code=20000, task_said="Ok."):
    return {"status_code": 20000, "status_message": "Ok.", "cost": cost,
            "tasks": [{"status_code": task_code, "status_message": task_said, "cost": cost, "result": result or []}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.store, self.counters, self.alerts, self.costs, self.sent = {}, {}, [], [], []
        self.answer = (ok(), 200)
        self.saved = [(budget, n, getattr(budget, n)) for n in ("_read", "_write", "_increment", "_alert", "_record_cost")]
        self.saved += [(dfs, n, getattr(dfs, n)) for n in ("_http", "_login", "_setting_on", "_note_balance")]
        self.note_balance = dfs._note_balance
        dfs._note_balance = lambda: None              # the hourly balance read has its own test
        budget._read = lambda key: dict(self.store.get(key) or {})
        budget._write = lambda key, value: self.store.__setitem__(key, value)

        def increment(platform):
            self.counters[platform] = self.counters.get(platform, 0) + 1
            return self.counters[platform]
        budget._increment = increment
        budget._alert = self.alerts.append
        budget._record_cost = lambda who, cost, what: self.costs.append((who, cost, what))

        def http(method, url, task, auth):
            self.sent.append((method, url, task))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        dfs._http = http
        dfs._login = lambda: ("login", "secret")
        dfs._setting_on = lambda: True

    def tearDown(self):
        for module, name, value in self.saved:
            setattr(module, name, value)

    def ledger(self):
        return self.store.get(budget.LEDGER_KEY.format(day=budget.day())) or {}


class TheCeilingComesFirst(Base):
    def test_a_paid_call_is_reserved_before_it_leaves_and_metered_from_the_answer(self):
        order = []
        reserve, http = budget.reserve, dfs._http
        budget.reserve = lambda cid: order.append("reserve") or reserve(cid)
        dfs._http = lambda *a: order.append("http") or http(*a)
        self.answer = (ok(cost=0.0123, result=[{"backlinks": 5, "referring_domains": 2}]), 200)
        try:
            self.assertEqual(dfs.summary("a.co.il", client_id=27), {"backlinks": 5, "referring_domains": 2})
        finally:
            budget.reserve = reserve
        self.assertEqual(order, ["reserve", "http"])
        self.assertAlmostEqual(self.ledger()["usd"], 0.0123)                 # the response's own cost, not the reserve
        self.assertAlmostEqual(self.ledger()["by_client"]["27"], 0.0123)
        self.assertEqual(self.costs, [("27", 0.0123, "summary")])
        self.assertEqual(self.counters, {"dataforseo": 1, "dataforseo:27": 1})

    def test_a_client_past_its_cap_is_not_sent_and_the_others_still_are(self):
        spent = budget.PER_CLIENT_PER_DAY_USD - 0.05
        self.store[budget.LEDGER_KEY.format(day=budget.day())] = {"usd": spent, "calls": 9, "by_client": {"27": spent}}
        with self.assertRaises(budget.NotSent) as caught:
            dfs.summary("a.co.il", client_id=27)
        self.assertEqual(caught.exception.reason, "client_cap")
        self.assertEqual(self.sent, [])                                      # nothing went out
        self.assertNotIsInstance(caught.exception, dfs.Refused)
        self.assertNotRegex(str(caught.exception), r"(?i)refus|denied|rejected")
        self.assertIn("not sent", str(caught.exception))
        dfs.summary("b.co.il", client_id=31)
        self.assertEqual(len(self.sent), 1)

    def test_the_global_cap_stops_everyone(self):
        self.store[budget.LEDGER_KEY.format(day=budget.day())] = {"usd": budget.GLOBAL_PER_DAY_USD - 0.05, "calls": 80,
                                                                 "by_client": {"27": 0.2}}
        for client in (27, 31, None):
            with self.assertRaises(budget.NotSent) as caught:
                dfs.serp_positions("נעלי כלה", client_id=client)
            self.assertEqual(caught.exception.reason, "global_cap")
        self.assertEqual(self.sent, [])

    def test_a_loop_cannot_spend_past_the_caps(self):
        self.answer = (ok(cost=0.09), 200)
        sent = 0
        for _ in range(500):
            try:
                dfs.serp_positions("נעלי כלה", client_id=27)
                sent += 1
            except budget.NotSent:
                pass
        self.assertEqual(sent, len(self.sent))
        self.assertLessEqual(self.ledger()["by_client"]["27"], budget.PER_CLIENT_PER_DAY_USD)
        self.assertLessEqual(sent, budget.CLIENT_CALLS_PER_DAY)

    def test_the_call_count_is_a_hard_bound_of_its_own(self):
        self.answer = (ok(cost=0.0), 200)                                    # free answers: the money cap never trips
        for _ in range(budget.CLIENT_CALLS_PER_DAY):
            dfs.page_check("https://a.co.il/", client_id=27)
        with self.assertRaises(budget.NotSent) as caught:
            dfs.page_check("https://a.co.il/", client_id=27)
        self.assertEqual(caught.exception.reason, "client_calls")
        self.assertEqual(len(self.sent), budget.CLIENT_CALLS_PER_DAY)

    def test_it_fails_closed(self):
        def boom(key):
            raise RuntimeError("db down")
        budget._read = boom
        with self.assertRaises(budget.NotSent) as caught:
            dfs.summary("a.co.il", client_id=27)
        self.assertEqual(caught.exception.reason, "ledger_unreadable")
        budget._read = lambda key: dict(self.store.get(key) or {})
        budget._increment = lambda platform: 0                               # the counter could not be written
        with self.assertRaises(budget.NotSent) as caught:
            dfs.summary("a.co.il", client_id=27)
        self.assertEqual(caught.exception.reason, "counter_unwritable")
        self.assertEqual(self.sent, [])
        self.assertFalse(budget.status()["known"] is None)

    def test_a_call_with_no_answer_keeps_its_reserve(self):
        self.answer = TimeoutError("no answer")
        with self.assertRaises(TimeoutError):
            dfs.summary("a.co.il", client_id=27)
        self.assertAlmostEqual(self.ledger()["usd"], budget.RESERVE_USD)
        self.assertEqual(self.costs, [])

    def test_a_call_dearer_than_the_reserve_is_counted_in_full_and_said(self):
        self.answer = (ok(cost=0.4), 200)
        dfs.summary("a.co.il", client_id=27)
        self.assertAlmostEqual(self.ledger()["usd"], 0.4)
        self.assertTrue(any("more than" in a for a in self.alerts))

    def test_googles_redirect_links_are_resolved_and_never_read_as_google(self):
        # measured live 2026-12-03: every row came back with domain google.com and a google.com/goto?url=... link
        wrapped = [{"type": "organic", "rank_absolute": n, "domain": "google.com", "title": f"t{n}",
                    "url": f"https://google.com/goto?url=TOKEN{n}&gsessionid=x"} for n in (1, 2, 3)]
        plain = {"type": "organic", "rank_absolute": 4, "domain": "direct.co.il", "url": "https://direct.co.il/p", "title": "t4"}
        answers = [(ok(cost=0.002, result=[{"items": wrapped + [plain]}]), 200),
                   (ok(cost=0.001, result=[{"goto": wrapped[0]["url"], "url": "https://www.bigshoes.co.il/kala?x=1"},
                                           {"goto": wrapped[1]["url"], "url": None},
                                           {"goto": wrapped[2]["url"], "url": "https://google.com/goto?url=STILL"}]), 200)]
        dfs._http = lambda method, url, task, auth: self.sent.append((method, url, task)) or answers[len(self.sent) - 1]
        rows = dfs.serp_positions("נעלי כלה", client_id=27, depth=100)
        self.assertEqual([url.rsplit("/v3", 1)[1] for _, url, _ in self.sent], [dfs.ENDPOINTS["serp"], dfs.ENDPOINTS["goto"]])
        self.assertEqual(self.sent[1][2], {"goto_urls": [w["url"] for w in wrapped]})          # ONE task for the whole page
        self.assertEqual((rows[0]["domain"], rows[0]["url"]), ("bigshoes.co.il", "https://www.bigshoes.co.il/kala?x=1"))
        for row in rows[1:3]:                                                                  # no address came back
            self.assertEqual((row["domain"], row["url"], row["unresolved"]), (None, None, "no_address"))
        self.assertEqual((rows[3]["domain"], rows[3].get("unresolved")), ("direct.co.il", None))
        self.assertNotIn("google.com", [r["domain"] for r in rows])
        self.assertAlmostEqual(self.ledger()["by_client"]["27"], 0.003)                        # both calls metered, to the client

    def test_the_probe_reports_what_the_resolution_cost_beside_the_results_call(self):
        wrapped = [{"type": "organic", "rank_absolute": 1, "domain": "google.com", "url": "https://google.com/goto?url=T1"}]
        answers = [(ok(cost=0.002, result=[{"items": wrapped}]), 200),
                   (ok(cost=0.001, result=[{"goto": wrapped[0]["url"], "url": "https://a.co.il/x"}]), 200)]
        dfs._http = lambda method, url, task, auth: self.sent.append((method, url, task)) or answers[len(self.sent) - 1]
        got = dfs.probe_call("serp", "live", keyword="x")
        self.assertEqual((got["cost"], got["links"]), (0.002, {"wrapped": 1, "resolved": 1, "calls": 1, "cost": 0.001, "seconds": got["links"]["seconds"]}))
        self.assertIsInstance(got["seconds"], float)                                           # each call is timed for the owner
        self.assertEqual(got["data"][0]["domain"], "a.co.il")

    def test_a_results_page_without_redirect_links_costs_no_second_call(self):
        self.answer = (ok(cost=0.002, result=[{"items": [{"type": "organic", "rank_absolute": 1, "domain": "a.co.il",
                                                          "url": "https://a.co.il/"}]}]), 200)
        self.assertEqual(dfs.serp_positions("x", client_id=27)[0]["domain"], "a.co.il")
        self.assertEqual(len(self.sent), 1)

    def test_a_resolution_we_did_not_send_leaves_the_rows_nobodys(self):
        wrapped = [{"type": "organic", "rank_absolute": 1, "domain": "google.com", "url": "https://www.google.co.il/goto?url=T"}]
        answers = [(ok(cost=0.002, result=[{"items": wrapped}]), 200), (ok(task_code=40200, task_said="Payment Required."), 200)]
        dfs._http = lambda method, url, task, auth: self.sent.append((method, url, task)) or answers[len(self.sent) - 1]
        rows = dfs.serp_positions("x", client_id=27)
        self.assertEqual((rows[0]["domain"], rows[0]["url"], rows[0]["unresolved"]), (None, None, "Refused"))
        self.assertEqual(rows[0]["position"], 1)                                               # what WAS measured is kept

    def test_the_caps_are_the_owners_and_fit_one_full_audit(self):
        # the owner, 2026-12-03: a ceiling that clips a running audit puts "not sent" inside a client's first deliverable
        self.assertEqual((budget.PER_CLIENT_PER_DAY_USD, budget.GLOBAL_PER_DAY_USD), (3.00, 10.00))
        source = _src("core", "dataforseo_budget.py")
        self.assertIn("THE OWNER'S NUMBERS (2026-12-03), to be re-proposed once the probe has measured real prices", source)
        self.assertIn("PROPOSED", next(row for row in source.splitlines() if row.startswith("BALANCE_ALERT_USD")))
        from core import seo_audit
        # positions + one link resolution each, the phrases the site already appears for, pages, own links x2, competitors
        audit_calls = seo_audit.MAX_PHRASES * 2 + 1 + seo_audit.MAX_PAGES + 2 + seo_audit.MAX_COMPETITORS
        self.assertLessEqual(audit_calls, budget.CLIENT_CALLS_PER_DAY)
        self.assertLess(budget.PER_CLIENT_PER_DAY_USD, budget.GLOBAL_PER_DAY_USD)
        self.assertLessEqual(budget.RESERVE_USD, budget.PER_CLIENT_PER_DAY_USD)


class OurStopIsNeverTheirRefusal(Base):
    def test_the_vendors_refusal_keeps_its_own_code_and_words(self):
        self.answer = (ok(cost=0, task_code=40204, task_said="Access denied. Visit Plans and Subscriptions to activate."), 200)
        with self.assertRaises(dfs.Refused) as caught:
            dfs.summary("a.co.il", client_id=27)
        self.assertEqual((caught.exception.code, caught.exception.said),
                         (40204, "Access denied. Visit Plans and Subscriptions to activate."))
        self.assertNotIsInstance(caught.exception, budget.NotSent)

    def test_an_http_refusal_is_read_from_the_body(self):
        self.answer = ({"status_code": 40100, "status_message": "You are not authorized to access this resource."}, 401)
        with self.assertRaises(dfs.Refused) as caught:
            dfs.summary("a.co.il", client_id=27)
        self.assertEqual((caught.exception.code, caught.exception.http), (40100, 401))

    def test_the_probe_reports_the_three_outcomes_apart(self):
        self.answer = (ok(cost=0, task_code=40204, task_said="Access denied."), 200)
        out = probe.endpoints("live", "נעלי כלה", "a.co.il")
        self.assertEqual((out["backlinks"]["outcome"], out["backlinks"]["vendor_said"]), ("refused", "Access denied."))
        self.store[budget.LEDGER_KEY.format(day=budget.day())] = {"usd": budget.GLOBAL_PER_DAY_USD, "calls": 1, "by_client": {}}
        out = probe.endpoints("live", "נעלי כלה", "a.co.il")
        self.assertEqual((out["serp"]["outcome"], out["serp"]["reason"]), ("not_sent", "global_cap"))
        self.assertNotIn("vendor_said", out["serp"])


class HebrewVolumesStayWithGoogle(Base):
    def test_the_connector_refuses_a_hebrew_volume_before_any_request(self):
        self.assertIn("he", dfs.PLANNER_LANGUAGES)
        with self.assertRaises(dfs.WrongSource):
            dfs.keyword_volumes(["נעלי כלה"], "he", client_id=27)
        with self.assertRaises(dfs.WrongSource):
            dfs.keyword_volumes(["נעלי כלה"], client_id=27)                  # the default language is Hebrew
        with self.assertRaises(dfs.WrongSource):
            dfs.probe_call("search_volume", "sandbox", keywords=["נעלי כלה"], language="he")
        self.assertEqual((self.sent, self.counters), ([], {}))

    def test_another_language_still_reads_here(self):
        self.answer = (ok(result=[{"keyword": "wedding shoes", "search_volume": 90, "competition": "LOW"}]), 200)
        self.assertEqual(dfs.keyword_volumes(["wedding shoes"], "en", client_id=27),
                         {"wedding shoes": {"volume": 90, "competition": "LOW"}})

    def test_ranked_phrases_carry_no_volume(self):
        self.answer = (ok(result=[{"items": [{"keyword_data": {"keyword": "נעלי כלה", "keyword_info": {"search_volume": 5400}},
                                              "ranked_serp_element": {"serp_item": {"rank_absolute": 4, "url": "https://a.co.il/x"}}}]}]), 200)
        rows = dfs.ranked_keywords("a.co.il", client_id=27)
        self.assertEqual(rows, [{"keyword": "נעלי כלה", "position": 4, "url": "https://a.co.il/x"}])
        self.assertNotIn("5400", str(rows))

    def test_the_organic_research_reads_hebrew_volumes_from_keyword_planner_even_when_the_connector_is_on(self):
        from core import claude_json, client_language, cost_tracker, organic_plan as op
        asked = []
        saved = [(op, n, getattr(op, n)) for n in ("current", "_client_words", "_business", "_store", "_planner_volumes")]
        saved += [(claude_json, n, getattr(claude_json, n)) for n in ("claude_web_search_call", "safe_claude_json_call")]
        saved += [(client_language, "resolve", client_language.resolve), (dfs, "enabled", dfs.enabled),
                  (dfs, "keyword_volumes", dfs.keyword_volumes), (dfs, "_send", dfs._send)]
        candidates = {"candidates": [{"keyword": "נעלי כלה", "source": "client", "intent": "commercial", "volume": "high",
                                      "competition": "medium", "why": "x"}]}
        try:
            op.current = lambda cid: {"state": {"competitors": [], "domain": "a.co.il"}}
            op._client_words = lambda cid: ["נעלי כלה"]
            op._business = lambda cid: {"name": "x"}
            op._store = lambda cid, value: value
            claude_json.claude_web_search_call = lambda *a, **k: "notes"
            claude_json.safe_claude_json_call = lambda *a, **k: candidates
            client_language.resolve = lambda cid, lang=None: lang or "he"
            dfs.enabled = lambda: True                                       # the trap: the paid connector is ON
            dfs.keyword_volumes = lambda *a, **k: asked.append(("PAID", a)) or {"נעלי כלה": {"volume": 1, "competition": "LOW"}}
            dfs._send = lambda *a, **k: asked.append(("PAID_SEND", a)) or {}
            for planner_answer in ({"נעלי כלה": {"volume": 5400, "competition": "medium"}}, {}):   # Google answered / gave none
                asked.clear()
                op._planner_volumes = lambda cid, words, a=planner_answer: (
                    asked.append(("PLANNER", words)) or (a, {"source": "google_keyword_planner", "state": "answered" if a else "refused"}))
                value = op.research_keywords(27, "he")
                self.assertEqual([a[0] for a in asked], ["PLANNER"], planner_answer)   # never the paid one, not even as a fallback
                self.assertEqual(value["research"]["volumes"]["source"], "google_keyword_planner")
                self.assertEqual(value["research"]["basis"], "measured" if planner_answer else "judgment")
        finally:
            for module, name, original in saved:
                setattr(module, name, original)

    def test_the_split_is_written_where_the_research_decides(self):
        research = _src("core", "organic_plan.py").split("def research_keywords(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("if lang in dataforseo_connector.PLANNER_LANGUAGES:", research)
        self.assertLess(research.index("if lang in dataforseo_connector.PLANNER_LANGUAGES:"),
                        research.index("elif dataforseo_connector.enabled():"))
        self.assertNotIn('lang == "he"', research)


class TheSandboxAndTheProbe(Base):
    def test_client_work_can_never_reach_the_sandbox(self):
        self.answer = (ok(result=[{"items": []}]), 200)
        for call in (lambda: dfs.summary("a.co.il", 27), lambda: dfs.referring_domains("a.co.il", 27),
                     lambda: dfs.link_gap("a.co.il", ["b.co.il"], 27), lambda: dfs.serp_positions("x", "he", 27),
                     lambda: dfs.page_check("https://a.co.il/", 27), lambda: dfs.ranked_keywords("a.co.il", "he", 27)):
            call()
        self.assertTrue(all(url.startswith(dfs.HOSTS["live"]) for _, url, _ in self.sent))
        source = _src("core", "dataforseo_connector.py")
        self.assertEqual(source.count('_send("live"'), 5)                    # _post, _work, the link resolution and the two unbilled reads
        self.assertEqual(source.count("_send(host,"), 1)                     # only probe_call chooses a host
        for folder in ("core", "agents"):
            for name in os.listdir(os.path.join(ROOT, folder)):
                if name.endswith(".py") and name not in ("dataforseo_connector.py", "dataforseo_probe.py"):
                    self.assertNotIn("probe_call", _src(folder, name), name)

    def test_the_sandbox_spends_and_counts_nothing(self):
        self.answer = (ok(cost=0.05, result=[{"items": [{"rank_absolute": 1, "type": "organic", "domain": "dummy.com"}]}]), 200)
        out = probe.endpoints("sandbox", "נעלי כלה", "a.co.il")
        self.assertTrue(all(r["ok"] and r["dummy_data"] for r in out.values()))
        self.assertTrue(all(url.startswith(dfs.HOSTS["sandbox"]) for _, url, _ in self.sent))
        self.assertEqual((self.ledger(), self.counters, self.costs, self.alerts), ({}, {}, [], []))
        self.assertEqual([task["language_code"] for _, _, task in self.sent if "language_code" in task], ["he", "he"])
        self.assertEqual(self.sent[0][2]["location_code"], dfs.ISRAEL)

    def test_the_two_unbilled_reads_and_the_israel_number(self):
        answers = {"locations_and_languages": ok(cost=0, result=[
            {"location_code": 2840, "location_name": "United States", "available_languages": []},
            {"location_code": 2376, "location_name": "Israel", "available_languages": [
                {"language_code": "he", "language_name": "Hebrew", "keywords": 123456, "serps": 7890, "available_sources": ["google"]},
                {"language_code": "ar", "language_name": "Arabic", "keywords": 11, "serps": 2, "available_sources": ["google"]}]}]),
            "user_data": ok(cost=0, result=[{"money": {"balance": 99.5, "total": 100}}])}

        def http(method, url, task, auth):
            self.sent.append((method, url, task))
            return answers[url.rsplit("/", 1)[1]], 200
        dfs._http = http
        dfs._setting_on = lambda: False                                      # the client-work switch is not needed
        out = probe.free()
        self.assertEqual(out["coverage"]["hebrew"]["keywords"], 123456)
        self.assertEqual(out["balance"]["balance"], 99.5)
        self.assertEqual([m for m, _, _ in self.sent], ["GET", "GET"])
        self.assertEqual((self.counters, self.ledger()), ({}, {}))           # unbilled: no reserve, no count
        self.assertEqual(self.store[budget.BALANCE_KEY]["usd"], 99.5)

    def test_a_country_that_is_not_listed_is_said_not_zeroed(self):
        self.answer = (ok(cost=0, result=[{"location_code": 2840, "available_languages": []}]), 200)
        self.assertEqual(dfs.coverage()["found"], False)
        self.assertIsNone(probe.free()["coverage"]["hebrew"])

    def test_the_balance_alert_fires_once_per_drop(self):
        budget.note_balance(40)
        self.assertEqual(self.alerts, [])
        budget.note_balance(budget.BALANCE_ALERT_USD - 1)
        budget.note_balance(budget.BALANCE_ALERT_USD - 2)
        self.assertEqual(len(self.alerts), 1)
        budget.note_balance(90)
        budget.note_balance(3)
        self.assertEqual(len(self.alerts), 2)

    def test_the_balance_is_read_after_a_paid_call_at_most_hourly(self):
        reads = []
        saved = dfs.balance
        dfs._note_balance = self.note_balance
        dfs.balance = lambda: reads.append(1) or {"balance": 80}
        try:
            dfs.summary("a.co.il", 27)
            dfs.summary("a.co.il", 27)
        finally:
            dfs.balance = saved
        self.assertEqual(len(reads), 1)

    def test_the_audit_estimate_uses_measured_live_costs_only(self):
        self.assertEqual(probe.audit_estimate({})["measured"], False)
        self.assertIsNone(probe.audit_estimate({"serp:sandbox": {"ok": True, "cost_usd": 0.05}})["total_usd"])   # dummy never counts
        stored = {f"{name}:live": {"ok": True, "cost_usd": cost, "at": "t"}
                  for name, cost in (("serp", 0.002), ("onpage", 0.000125), ("labs", 0.011))}
        estimate = probe.audit_estimate(stored)
        self.assertEqual((estimate["measured"], estimate["missing"], estimate["total_usd"]), (False, ["backlinks"], None))
        stored["backlinks:live"] = {"ok": True, "cost_usd": 0.02, "at": "t"}
        self.assertAlmostEqual(probe.audit_estimate(stored)["total_usd"], 20 * 0.002 + 10 * 0.000125 + 4 * 0.011 + 4 * 0.02)

    def test_a_live_probe_needs_the_typed_word_and_is_admin_only(self):
        server = _src("core", "api_server.py")
        route = server.split('@app.post("/api/admin/dataforseo/probe"', 1)[1].split("\n@app.", 1)[0]
        self.assertTrue(route.startswith(", dependencies=_admin_only)"))
        self.assertIn('req.mode == "live" and req.confirm != "SPEND"', route)
        self.assertIn('@app.get("/api/admin/dataforseo/report", dependencies=_admin_only)', server)
        self.assertNotIn("set_setting", route)                               # the client-work switch is not touched

    def test_nothing_is_on_and_the_login_is_never_shown(self):
        from core import admin_service
        self.assertIs(admin_service.DEFAULT_SETTINGS["dataforseo_enabled"], False)
        self.assertNotIn("secret", str(probe.report()))
        self.assertNotIn("DATAFORSEO_", _src("scripts", "dataforseo_probe.sh"))      # the script never touches the login

    def test_the_counters_go_with_the_client(self):
        from core import client_deletion
        self.assertIn("dataforseo:27", client_deletion._counter_platforms([27]))
        self.assertIn("google_ads_planner:27", client_deletion._counter_platforms([27]))


if __name__ == "__main__":
    unittest.main()
