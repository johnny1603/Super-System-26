"""Search Console and Analytics made ready for a FIRST live connection (2026-12-05, docs/GOOGLE-ROUND2.md
§First live connection). Offline: no Google call, no database.

- the target phrases of the organic section come from what the CLIENT approved when the owner's table has no rows;
- Organic Search is one channel: Shopping and Video are never inside it; 7 / 30 / 90 days against the previous period;
- key events the property has not configured are "not_configured" (None), never zero; a failed read is "unknown";
- a property is never picked silently out of several; a Domain property is preferred over a URL prefix;
- the no-property and several-properties returns have real words in five languages on the dashboard;
- the audit does NOT read Search Console yet: it stays not_connected.
"""
import os
import re
import sys
import types
import unittest
from datetime import date
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import core                                                                    # noqa: E402
from core import rank_tracking, site_traffic                                   # noqa: E402


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8-sig") as f:
        return f.read()


def _module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


class TargetPhrasesComeFromWhatTheClientApproved(unittest.TestCase):
    def phrases(self, table, goals=None, approved=None):
        fakes = {"core.quarter_goals": _module("core.quarter_goals", agreed=lambda cid: goals or {},
                                               suggested_keywords=lambda cid: ["only suggested"]),
                 "core.organic_plan": _module("core.organic_plan", approved_keywords=lambda cid: approved or [])}
        with mock.patch.dict(sys.modules, fakes), \
                mock.patch.object(core, "quarter_goals", fakes["core.quarter_goals"], create=True), \
                mock.patch.object(core, "organic_plan", fakes["core.organic_plan"], create=True), \
                mock.patch.object(rank_tracking, "_table_keywords", lambda cid: table):
            return rank_tracking.get_target_keywords(27)

    def test_the_owners_table_wins_when_it_has_rows(self):
        got = self.phrases([{"keyword": "from the table", "target_position": 3}], approved=["approved one"])
        self.assertEqual((got["source"], [k["keyword"] for k in got["keywords"]]), ("table", ["from the table"]))

    def test_an_empty_or_missing_table_reads_the_approved_phrases(self):
        for table in ([], None):                                               # empty; not applied
            got = self.phrases(table, goals={"keywords": ["Anime Figures", "one piece"]}, approved=["anime  figures", "manga"])
            self.assertEqual((got["available"], got["source"]), (True, "approved_phrases"))
            self.assertEqual([k["keyword"] for k in got["keywords"]], ["Anime Figures", "one piece", "manga"])   # once each
            self.assertEqual({k["target_position"] for k in got["keywords"]}, {rank_tracking.DEFAULT_TARGET_POSITION})

    def test_a_suggestion_is_not_a_target(self):
        got = self.phrases(None)
        self.assertEqual((got["available"], got["keywords"]), (False, []))
        self.assertNotIn("suggested_keywords", _src("core", "rank_tracking.py").split("def approved_phrases", 1)[1].split("\ndef ", 1)[0])

    def test_no_migration_is_applied_and_none_is_needed(self):
        source = _src("core", "rank_tracking.py")
        self.assertNotIn(".insert(", source)
        self.assertNotIn(".upsert(", source)


class OrganicSearchIsOneChannel(unittest.TestCase):
    TODAY = date(2026, 12, 5)

    def test_shopping_and_video_are_not_inside_organic(self):
        grouped = site_traffic.group_sources([("Organic Search", 50), ("Organic Shopping", 7), ("Organic Video", 3), ("Direct", 1)])
        self.assertEqual((grouped["organic"], grouped["organic_shopping"], grouped["organic_video"]), (50, 7, 3))
        self.assertEqual(site_traffic.ORGANIC_FILTER["filter"]["stringFilter"], {"matchType": "EXACT", "value": "Organic Search"})

    def test_every_window_against_its_previous_period(self):
        sessions = {"cur7": 70, "prev7": 50, "cur30": 300, "prev30": 300, "cur90": 900}
        events = {"cur7": 6, "prev7": 3, "cur30": 20}
        got = site_traffic.build_organic(self.TODAY, date(2026, 1, 1), sessions, events, site_traffic.KEY_EVENTS_CONFIGURED)
        week, month, quarter = got["windows"]
        self.assertEqual([w["days"] for w in got["windows"]], [7, 30, 90])
        self.assertEqual((week["current"]["sessions"], week["previous"]["sessions"]), (70, 50))
        self.assertEqual(week["change"], {"sessions": {"direction": "up", "change_pct": 40},
                                          "key_events": {"direction": "up", "change_pct": 100}})
        self.assertEqual(month["change"]["sessions"], {"direction": "same", "change_pct": 0})
        self.assertEqual(month["previous"]["key_events"], 0)                   # configured + inside the property's life = a real zero
        self.assertEqual(quarter["previous"]["sessions"], 0)

    def test_key_events_not_configured_is_not_zero(self):
        for state in (site_traffic.KEY_EVENTS_NOT_CONFIGURED, site_traffic.KEY_EVENTS_UNKNOWN):
            got = site_traffic.build_organic(self.TODAY, date(2026, 1, 1), {"cur7": 5, "prev7": 5}, {"cur7": 9}, state)
            week = got["windows"][0]
            self.assertEqual(got["key_events"], state)
            self.assertIsNone(week["current"]["key_events"])
            self.assertIsNone(week["previous"]["key_events"])
            self.assertIsNone(week["change"]["key_events"])                    # no trend from nothing
            self.assertEqual(week["current"]["sessions"], 5)

    def test_a_new_property_has_no_data_not_zero(self):
        self.assertIsNone(site_traffic.build_organic(self.TODAY, None, {}, {}, site_traffic.KEY_EVENTS_CONFIGURED))
        young = site_traffic.build_organic(self.TODAY, date(2026, 12, 2), {"cur7": 4}, {}, site_traffic.KEY_EVENTS_CONFIGURED)
        week = young["windows"][0]
        self.assertEqual(week["current"]["sessions"], 4)
        self.assertIsNone(week["previous"])                                    # before the first session: no figure
        self.assertIsNone(week["change"])

    def read(self, key_events, fail_events_report=False):
        calls = []

        def run_report(token, prop, ranges, metrics, keep_empty_rows=False, dimension_filter=None, **kw):
            calls.append((tuple(r["name"] for r in ranges), tuple(metrics), dimension_filter))
            if metrics == ["keyEvents"] and fail_events_report:
                raise RuntimeError("400 keyEvents")
            return {"rows": [{"dimensionValues": [{"value": r["name"]}], "metricValues": [{"value": "8"}]} for r in ranges]}

        def list_key_events(token, prop):
            if isinstance(key_events, Exception):
                raise key_events
            return key_events
        fake = _module("core.analytics_service", run_report=run_report, list_key_events=list_key_events)
        with mock.patch.dict(sys.modules, {"core.analytics_service": fake}), \
                mock.patch.object(core, "analytics_service", fake, create=True), \
                mock.patch.object(site_traffic, "_today", lambda: self.TODAY):
            return site_traffic._read_organic("rt", "properties/1", date(2026, 1, 1)), calls

    def test_the_read_asks_for_organic_search_only_and_for_events_only_when_configured(self):
        got, calls = self.read(["purchase"])
        self.assertEqual(got["key_events"], "configured")
        self.assertTrue(all(c[2] == site_traffic.ORGANIC_FILTER for c in calls))
        self.assertEqual([c[1] for c in calls], [("sessions",), ("sessions",), ("keyEvents",), ("keyEvents",)])
        self.assertEqual(calls[1][0], ("cur90", "prev90"))
        self.assertEqual(got["windows"][2]["current"], {"sessions": 8, "key_events": 8, "from": "2026-09-06", "to": "2026-12-04", "complete": True})
        got, calls = self.read([])
        self.assertEqual(got["key_events"], "not_configured")
        self.assertEqual([c[1] for c in calls], [("sessions",), ("sessions",)])          # no key-events report at all
        self.assertIsNone(got["windows"][0]["current"]["key_events"])

    def test_a_failed_key_events_read_is_unknown_and_keeps_the_sessions(self):
        for got, _ in (self.read(RuntimeError("403")), self.read(["purchase"], fail_events_report=True)):
            self.assertEqual(got["key_events"], "unknown")
            self.assertEqual(got["windows"][0]["current"], {"sessions": 8, "key_events": None, "from": "2026-11-28", "to": "2026-12-04", "complete": True})

    def test_the_page_puts_it_in_the_organic_section_and_says_not_configured(self):
        self.assertIn('page["organic"] = {**organic, "search_traffic"', _src("core", "performance.py"))
        page = _src("dashboard", "client", "index.html")
        draw = page.split("function renderOrganicTraffic(s) {", 1)[1].split("\nfunction renderOrganic(o)", 1)[0]
        self.assertIn("counted ? row(t('metric_org_key_events'), 'key_events') : ''", draw)   # no row of dashes or zeros
        self.assertIn("org_key_events_not_configured", draw)
        agent = site_traffic._organic_for_agent({"key_events": "not_configured", "windows": [
            {"days": 7, "current": {"sessions": 5, "key_events": None}, "previous": None, "change": None}]})
        self.assertIsNone(agent["windows"]["last_7_days"]["key_events"])
        self.assertIn("never say zero", agent["rule"])


class TheWordsOnTheDashboard(unittest.TestCase):
    KEYS = ("notice_search_console_no_sites", "notice_analytics_no_properties", "notice_search_console_choose", "sc_site_pick",
            "org_traffic_title", "metric_org_sessions", "metric_org_key_events", "org_key_events_not_configured",
            "org_key_events_unknown", "src_organic_shopping", "src_organic_video", "traffic_no_data_note", "chip_no_data")

    def test_every_return_has_words_in_five_languages(self):
        page = _src("dashboard", "client", "index.html")
        for key in self.KEYS:
            line = re.search(r"^\s*" + key + r": \{(.*)\},?\s*$", page, re.M)
            self.assertTrue(line, key)
            for lang in ("he", "en", "fr", "ar", "ru"):
                self.assertRegex(line.group(1), r"(^|\s)" + lang + r":'.{3,}", f"{key} {lang}")

    def test_no_return_code_reaches_the_client_as_a_code(self):
        page = _src("dashboard", "client", "index.html")
        server = _src("core", "api_server.py")
        codes = set(re.findall(r'connect(?:ed|_error)=((?:search_console|analytics)\w*)', server))
        codes |= {"search_console_pending"}
        self.assertLessEqual({"search_console", "search_console_no_sites", "analytics", "analytics_no_properties", "search_console_pending"}, codes)
        for code in ("search_console_no_sites", "analytics_no_properties", "search_console_pending"):
            self.assertIn(f"=== '{code}'", page, code)                         # its own branch with its own words
        generic = page.split("} else if (params.get('connect_error')) {", 1)[1].split("showNotice", 1)[0]
        self.assertIn("err.includes('analytics') ? 'Google Analytics'", generic)   # was named "Google Ads"
        self.assertIn("err.includes('search_console') ? 'Google Search Console'", generic)

    def test_a_phrase_with_no_query_says_no_data_never_zero(self):
        provider = next(p for p in rank_tracking.PROVIDERS if p.id == "search_console")
        with mock.patch.object(provider, "is_connected", lambda cid: True), \
                mock.patch.object(provider, "get_positions", lambda cid, words, as_of=None: {w: {"position": None, "date": None} for w in words}), \
                mock.patch.object(rank_tracking, "get_target_keywords", lambda cid: {"available": True, "keywords": [{"keyword": "anime", "target_position": 1}]}):
            row = rank_tracking.organic_table(27)["rows"][0]
        self.assertEqual((row["status"], row["current_position"], row.get("clicks"), row.get("impressions")), ("no_data", None, None, None))


class TheSitesRealSearchTerms(unittest.TestCase):
    """What Search Console recorded is shown beside the target table and does not depend on it (2026-12-06:
    client 27 had no approved phrase, so the organic section was empty while the read held 109 queries)."""
    ROWS = [{"query": "anime figures", "clicks": 4, "impressions": 90, "position": 7.26},
            {"query": "naruto shirt", "clicks": 9, "impressions": 300, "position": 3.04},
            {"query": "one piece", "clicks": 0, "impressions": 90, "position": None},
            {"query": " ", "clicks": 1, "impressions": 999, "position": 1.0}]

    def _table(self, keywords=(), rows=None, fail=False):
        provider = next(p for p in rank_tracking.PROVIDERS if p.id == "search_console")
        calls = []

        def query(token, site, start, end, **kw):
            calls.append((start, end))
            if fail:
                raise RuntimeError("no answer")
            return list(self.ROWS if rows is None else rows)
        fake = _module("core.search_console_service", query_by_keyword=query, ROW_LIMIT=1000, COUNTRY="isr")
        provider.forget(27)
        self.addCleanup(provider.forget, 27)
        with mock.patch.dict(sys.modules, {"core.search_console_service": fake}), \
                mock.patch.object(core, "search_console_service", fake, create=True), \
                mock.patch.object(provider, "is_connected", lambda cid: True), \
                mock.patch.object(provider, "_connection", lambda cid: {"access_token": "t", "account_id": "sc-domain:x.example"}), \
                mock.patch.object(rank_tracking, "get_target_keywords", lambda cid: {
                    "available": True, "keywords": [{"keyword": k, "target_position": 1} for k in keywords]}):
            return rank_tracking.organic_table(27), calls

    def test_no_target_phrase_and_the_terms_are_still_there(self):
        table, calls = self._table()
        self.assertEqual(table["rows"], [])                                    # the target table stays as it is: empty
        q = table["search_queries"]
        self.assertEqual([r["query"] for r in q["rows"]], ["naruto shirt", "anime figures", "one piece"])   # most seen first
        self.assertEqual(q["rows"][0], {"query": "naruto shirt", "impressions": 300, "clicks": 9, "position": 3.0})
        self.assertIsNone(q["rows"][2]["position"])                            # no position read = none, never zero
        self.assertEqual((q["total"], q["shown"], q["days"], q["country"], q["source"]), (3, 3, 28, "isr", "source_search_console"))
        self.assertEqual(len({c for c in calls if c[1] == q["to"]}), 1)
        self.assertEqual(sum(1 for c in calls if c[1] == q["to"]), 1)          # the same read as the table's, never a second

    def test_beside_the_target_table_and_cut_to_the_top(self):
        many = [{"query": f"q{i}", "clicks": 0, "impressions": 500 - i, "position": 5} for i in range(109)]
        table, _ = self._table(keywords=["q3"], rows=many)
        self.assertEqual(table["rows"][0]["current_position"], 5.0)
        q = table["search_queries"]
        self.assertEqual((q["total"], q["shown"], len(q["rows"])), (109, rank_tracking.TOP_QUERIES, rank_tracking.TOP_QUERIES))
        self.assertEqual(q["rows"][0]["query"], "q0")

    def test_a_failed_read_shows_nothing_and_an_empty_one_says_so(self):
        failed, _ = self._table(fail=True)
        self.assertNotIn("search_queries", failed)
        empty, _ = self._table(rows=[])
        self.assertEqual((empty["search_queries"]["rows"], empty["search_queries"]["total"]), ([], 0))

    def test_the_card_and_the_page(self):
        from core import performance
        organic = {"tracking_connected": True, "rows": [], "summary": {"at_target": 0, "total": 0},
                   "search_queries": {"rows": [{"query": "x"}]}}
        self.assertEqual(performance._organic_card(set(), organic)["status"], "active")
        self.assertEqual(performance._organic_card(set(), {**organic, "search_queries": {"rows": []}})["status"], "connected_no_data")
        page = _src("dashboard", "client", "index.html")
        draw = page.split("function renderSearchQueries(q) {", 1)[1].split("\nfunction renderOrganic(o) {", 1)[0]
        for field in ("r.query", "r.impressions", "r.clicks", "r.position"):
            self.assertIn(field, draw)
        self.assertIn("if (!q) return '';", draw)
        organic_fn = page.split("\nfunction renderOrganic(o) {", 1)[1].split("\nfunction renderPerformance()", 1)[0]
        self.assertIn("renderSearchQueries(o.search_queries)", organic_fn)
        self.assertIn("if (!rows.length) return html + `<div class=\"perf-note\">${esc(t('org_no_keywords'))}</div>` + searchTraffic;", organic_fn)
        for key in ("org_queries_title", "org_queries_note", "org_queries_empty", "col_search_term", "col_impressions_plain", "col_clicks_plain"):
            line = re.search(r"^\s*" + key + r": \{(.*)\},?\s*$", page, re.M)
            self.assertTrue(line, key)
            for lang in ("he", "en", "fr", "ar", "ru"):
                self.assertRegex(line.group(1), r"(^|\s)" + lang + r":'.{3,}", f"{key} {lang}")


class ThePropertyIsNeverPickedSilently(unittest.TestCase):
    def test_the_callback_asks_the_one_rule_and_keeps_pending_when_it_says_nothing(self):
        server = _src("core", "api_server.py")
        callback = server.split("def search_console_oauth_callback(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("sc.pick_site(sites, _client_site_domain(client_id))", callback)
        self.assertNotIn("sites[0]", callback)
        self.assertIn('"active" if chosen else "pending"', callback)
        page = _src("dashboard", "client", "index.html")
        self.assertIn("uallakI18n.t('sc_site_pick')", page)
        self.assertIn("if (!siteUrl) return;", page)
        # a pending connection is not a tracking source
        provider = _src("core", "rank_tracking.py").split("class SearchConsoleProvider", 1)[1].split("def is_connected", 1)[0]
        self.assertIn('.eq("status", "active")', provider)


class AChosenPropertyIsReadBack(unittest.TestCase):
    """Client 27, 2026-12-05: five properties listed, one picked, the connection stayed pending. The write went to the
    NEWEST row (upsert_account) while the readers took the first row they were handed."""

    def test_every_reader_takes_the_newest_row_the_one_the_write_updates(self):
        older = {"id": 3, "platform": "google_analytics", "status": "pending", "account_id": ""}
        newer = {"id": 9, "platform": "google_analytics", "status": "active", "account_id": "properties/111"}
        other = {"id": 12, "platform": "search_console", "status": "active", "account_id": "sc-domain:biz.co.il"}
        fake = _module("agents.client_agent", get_accounts=lambda cid: [older, other, newer])
        import agents
        with mock.patch.dict(sys.modules, {"agents.client_agent": fake}), mock.patch.object(agents, "client_agent", fake, create=True):
            self.assertEqual(site_traffic._row(27)["id"], 9)
            from core import round2_first_read
            rows = round2_first_read._rows(27)
        self.assertEqual((rows["google_analytics"]["status"], rows["google_analytics"]["chosen"]), ("active", "properties/111"))
        self.assertEqual((rows["google_analytics"]["rows_for_this_platform"], rows["google_analytics"]["older_rows"]), (2, ["pending"]))
        server = _src("core", "api_server.py")
        helper = server.split("def _newest_account(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('max(rows, key=lambda a: int(a.get("id") or 0))', helper)
        self.assertIn('return _newest_account(client_id, "google_analytics")', server)
        self.assertIn('return _newest_account(client_id, "search_console")', server)

    def test_the_save_is_proven_and_every_refusal_is_logged_with_its_code(self):
        route = _src("core", "api_server.py").split("def client_analytics_choose(", 1)[1].split("\n# ───", 1)[0]
        self.assertLess(route.index("upsert_account("), route.index("saved = _analytics_row(client_id)"))
        self.assertIn('saved.get("status") != "active" or saved.get("account_id") != req.property', route)
        for code in ("ERR_NOT_CONNECTED", "ERR_RECONNECT", "ERR_ANALYTICS", "ERR_UNKNOWN_PROPERTY", "ERR_NOT_SAVED"):
            self.assertIn(f'"{code}"', route)
        self.assertEqual(route.count("raise HTTPException"), 1)                # only inside refuse(), which logs first
        self.assertNotIn("token}", route)

    def test_the_card_has_a_save_control_and_says_what_is_stored(self):
        page = _src("dashboard", "client", "index.html")
        self.assertIn('id="gaPropSave"', page)
        self.assertIn("chooseAnalyticsProperty(document.getElementById('gaPropSelect').value, true)", page)
        save = page.split("async function chooseAnalyticsProperty(property, fromButton) {", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("d.code", save)                                          # the refusal's own code reaches the card
        self.assertIn("await loadAnalyticsProperties();", save)
        for key in ("ga_property_save", "ga_property_reading", "ga_property_none", "ga_property_error"):
            line = re.search(r"^\s*" + key + r": \{(.*)\},?\s*$", page, re.M)
            self.assertTrue(line, key)
            for lang in ("he", "en", "fr", "ar", "ru"):
                self.assertRegex(line.group(1), r"(^|\s)" + lang + r":'.{3,}", f"{key} {lang}")


class ThePageReadsWithTheStoredGrant(unittest.TestCase):
    """Client 27, 2026-12-05: the owner's script read the property, the Performance page said sync_failed. The page
    asked for the secret OUT OF THE ROW get_accounts gave it - a row that never carries a secret."""
    PUBLIC = {"id": 9, "client_id": 27, "platform": "google_analytics", "status": "active",
              "account_id": "properties/372862150", "has_secret": True, "secret_last4": "abcd"}

    def test_a_public_row_is_never_the_answer_the_stored_row_is_read(self):
        from core import secrets_vault
        asked = []

        class Q:
            def __getattr__(self, name):
                def step(*a, **k):
                    asked.append((name, a))
                    return self
                return step

            def execute(self):
                return types.SimpleNamespace(data=[{**ThePageReadsWithTheStoredGrant.PUBLIC, "access_token": "stored-grant",
                                                    "access_token_enc": None}])
        fake = _module("agents.client_agent", _db=lambda: Q())
        import agents
        with mock.patch.dict(sys.modules, {"agents.client_agent": fake}), mock.patch.object(agents, "client_agent", fake, create=True), \
                mock.patch.object(secrets_vault, "_admin_log", lambda *a, **k: None):
            self.assertEqual(secrets_vault.get_client_secret(27, "google_analytics", row=dict(self.PUBLIC)), "stored-grant")
            self.assertIn(("eq", ("status", "active")), asked)                 # an active public row: still only an active stored row
            # a row that DOES carry the columns is used as given (no second read)
            del asked[:]
            full = {**self.PUBLIC, "access_token": "given", "access_token_enc": None}
            self.assertEqual(secrets_vault.get_client_secret(27, "google_analytics", row=full), "given")
            self.assertEqual(asked, [])

    def test_the_page_read_does_not_take_the_secret_from_the_row_it_was_shown(self):
        source = _src("core", "site_traffic.py")
        self.assertNotIn("row=row", source.replace("NEVER `row=row`", ""))
        seen = []
        vault = _module("core.secrets_vault", get_client_secret=lambda cid, service, **kw: seen.append(kw) or "grant")
        flags = _module("core.round2_flags", analytics_enabled=lambda: True)
        figures = {"first_data_date": "2026-01-01", "windows": [], "organic_search": None}
        with mock.patch.dict(sys.modules, {"core.secrets_vault": vault, "core.round2_flags": flags}), \
                mock.patch.object(core, "secrets_vault", vault, create=True), mock.patch.object(core, "round2_flags", flags, create=True), \
                mock.patch.object(site_traffic, "_row", lambda cid: dict(self.PUBLIC)), \
                mock.patch.object(site_traffic, "_read", lambda token, prop: {"token_was": token, **figures}), \
                mock.patch.dict(site_traffic._cache, {}, clear=True):
            got = site_traffic.traffic(27, force_refresh=True)
        self.assertEqual(seen, [{}])                                           # no row handed over
        self.assertEqual((got.get("error"), got["token_was"], got["property"]), (None, "grant", "properties/372862150"))

    def test_a_failed_page_read_says_what_failed_to_the_owner(self):
        self.assertIn('"said": f"{type(e).__name__}: {str(e)[:300]}"', _src("core", "site_traffic.py"))
        self.assertIn('"said": t.get("said")', _src("core", "round2_first_read.py"))
        self.assertNotIn("said", _src("core", "performance.py").split("def _traffic_card", 1)[1].split("\ndef ", 1)[0])   # never on the client's card


class TheAuditDoesNotReadSearchConsoleYet(unittest.TestCase):
    def test_it_stays_not_connected(self):
        audit = _src("core", "seo_audit.py")
        self.assertNotIn("search_console_service", audit)
        self.assertNotIn("rank_tracking", audit)
        self.assertIn('audit["search_console"] = fig(NOT_CONNECTED, source="search_console")', audit)
        method = _src("docs", "SEO-METHOD.md")
        self.assertIn("## Design, not built: Search Console as an independent second source", method)
        self.assertIn("### What is missing before it can be wired", method)


class TheOwnersFirstRead(unittest.TestCase):
    def test_it_reads_through_the_admin_key_helper_and_never_shows_a_token(self):
        script = _src("scripts", "round2_first_read.sh")
        self.assertIn("load_admin_key", script)
        self.assertLess(script.index("unset AK"), script.index("python3 -"))
        module = _src("core", "round2_first_read.py")
        self.assertNotIn("access_token", module)
        self.assertNotIn("refresh_token", module)
        route = _src("core", "api_server.py").split('@app.get("/api/admin/round2/first-read/{client_id}", dependencies=_admin_only)', 1)[1][:400]
        self.assertIn("round2_first_read.report(client_id)", route)

    def test_it_never_raises(self):
        from core import round2_first_read
        with mock.patch.object(round2_first_read, "_rows", lambda cid: (_ for _ in ()).throw(RuntimeError("db"))):
            self.assertIn("connections unreadable", round2_first_read.report(27)["error"])
        boom = lambda cid, row: (_ for _ in ()).throw(RuntimeError("x" * 900))
        with mock.patch.object(round2_first_read, "_rows", lambda cid: {}), \
                mock.patch.object(round2_first_read, "_search_console", boom), \
                mock.patch.object(round2_first_read, "_analytics", boom):
            out = round2_first_read.report(27)
        self.assertEqual(out["analytics"]["failed"]["error"], "RuntimeError")
        self.assertEqual(len(out["search_console"]["failed"]["said"]), 400)


if __name__ == "__main__":
    unittest.main()
