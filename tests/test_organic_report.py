"""The client's organic report in the approved design: its DATA and its rules (core/organic_report) and the page
drawn from them (core/organic_report_page).
Stdlib only: `python tests/test_organic_report.py`."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import re   # noqa: E402

from core import organic_report as orp, organic_report_page as pg, seo_audit   # noqa: E402

AT = "2026-12-05T10:00:00+00:00"


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def fig(value):
    return {"state": "measured", "value": value, "source": "x", "at": AT}


def position(phrase, state, position=None, agreeing=2, **more):
    row = {"phrase": phrase, "state": state, "at": AT, "depth": 10, "decided": {"agreeing": agreeing, "of": 3}, **more}
    if position is not None:
        row["position"] = position
    return row


def audit(**change):
    latest = {
        "domain": "shop.co.il", "built_at": AT, "position_mode": "live",
        "hosts": {"main": "shop.co.il", "own": ["shop.co.il", "shop.mymvn.app"]},
        "phrases": {"rows": [{"phrase": "נעלי אנימה", "origin": "agreed", "volume": fig(900)},
                             {"phrase": "ציור על נעליים", "origin": "found", "volume": fig(300)},
                             {"phrase": "בלי נפח", "origin": "derived", "volume": {"state": "no_data", "value": None}}]},
        "positions": [position("נעלי אנימה", "ranking", 3), position("ציור על נעליים", "not_ranking")],
        "page_one": {"state": "measured", "at": AT, "platforms": [{"domain": "pinterest.com"}, {"domain": "shop.mymvn.app"}]},
        "backlinks": {"at": AT, "gap_state": "measured",
                      "own": {"links": fig(40), "linking_sites": fig(12)},
                      "ranking_above": [{"domain": "rival.co.il", "phrases": 2, "of": 2, "links": fig(500), "linking_sites": fig(80)},
                                        {"domain": "shop.mymvn.app", "phrases": 1, "of": 2, "links": fig(1), "linking_sites": fig(1)},
                                        {"domain": "instagram.com", "phrases": 2, "of": 2, "links": fig(9), "linking_sites": fig(9)}],
                      "gap": [{"domain": "blog.co.il", "links_to": ["rival.co.il"], "quality": {"rank": 210}},
                              {"domain": "shop.mymvn.app", "links_to": ["rival.co.il"], "quality": {"rank": 1}}]},
        "technical": {"pages": [{"url": "https://shop.co.il/", "state": "measured", "at": AT, "onpage_score": 82.0, "issues": {}}],
                      "summary": {"is_broken": {"pages": 0, "of": 1}, "no_structured_data": {"pages": 1, "of": 1}},
                      "sitemap": fig(True), "mobile_speed": fig(61),
                      "two_hosts": {"issue": True, "at": AT, "other_hosts": [{"host": "shop.mymvn.app"}], "outranks_main": [{"phrase": "x"}]}},
        "site_crawl": {"orphan_pages": {**fig(2), "of": 30}},
    }
    latest.update(change)
    return {"latest": latest, "history": []}


def research(**change):
    months = [{"year": 2026, "month": m, "searches": 3000 if m == 9 else 500} for m in range(1, 13)]
    value = {
        "status": "ready", "review": {"passed": True}, "built_at": AT,
        "audiences": [{"key": "gifts", "who": "קוני מתנות", "status": "stated_by_owner", "rank": 1},
                      {"key": "fans", "who": "חובבי אנימה", "status": "confirmed", "rank": 2},
                      {"key": "teens", "who": "נוער", "status": "hypothesis", "rank": 3}],
        "topics": [{"topic": "נעלי אנימה", "lead": "נעלי אנימה", "phrases": ["נעלי אנימה", "נעליים אנימה"], "volume": 1200, "audience": "fans", "intent": "buy"},
                   {"topic": "מתנה מקורית", "lead": "מתנה מקורית", "phrases": ["מתנה מקורית"], "volume": 800, "audience": "gifts", "intent": "buy"},
                   {"topic": "נוער", "lead": "נעליים לנוער", "phrases": ["נעליים לנוער"], "volume": 400, "audience": "teens", "intent": "buy"},
                   {"topic": "לא נמדד", "lead": "לא נמדד", "phrases": ["לא נמדד"], "volume": 0, "volume_state": "not_measured", "audience": "gifts"}],
        "demand": {"rows": [{"phrase": "מתנה מקורית", "volume": 800, "monthly": months, "low_bid": 0.4, "high_bid": 1.9, "at": AT},
                            {"phrase": "נעלי אנימה", "volume": 900, "monthly": [], "at": AT}]},
        "strategy": {"internal": {"goals_3_months": [{"topic": "נעלי אנימה", "internal_target": 2, "with_buffer": 3}], "buffer": 0.2},
                     "map": [{"topic": "נעלי אנימה", "who_does": "needs_approval", "page": {"action": "strengthen_page"}, "target_page": "https://shop.co.il/anime"},
                             {"topic": "מתנה מקורית", "who_does": "cannot", "page": {"action": "add_schema"}, "target_page": "x"}],
                     "plan_90_days": [{"order": 1, "weeks": "1-2", "section": "technical", "action": "redirect_host", "topic": "the whole site",
                                       "target_page": "shop.mymvn.app", "what": "redirect the other host", "who_does": "cannot"},
                                      {"order": 2, "weeks": "3-13", "section": "content", "action": "strengthen_page", "topic": "נעלי אנימה",
                                       "target_page": "https://shop.co.il/anime", "what": "strengthen the page", "who_does": "needs_approval"}]},
    }
    value.update(change)
    return value


def build(a=None, r=None, **more):
    return orp.view(27, a if a is not None else audit(), r if r is not None else research(), more.pop("goals", {}),
                    {"business_name": "Shin Sekai"}, more.pop("show_forecast", None), load=False,
                    connect_offered=more.pop("connect_offered", None))


def words(page_html):
    """What a reader reads: the page without its drawings, stylesheet and tags."""
    text = re.sub(r"<(svg|style)\b.*?</\1>", " ", page_html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))


class Sections(unittest.TestCase):

    def test_the_whole_page_from_stored_rows(self):
        got = build()
        page = got["page"]
        self.assertEqual((page["header"]["client_name"], page["header"]["domain"], page["header"]["at_israel"]), ("Shin Sekai", "shop.co.il", seo_audit.israel_time(AT)))
        rows = page["standing"]["rows"]
        self.assertEqual([(r["topic"], r["monthly_searches"], r["variants"]) for r in rows[:1]], [("נעלי אנימה", 1200, ["נעליים אנימה"])])
        self.assertEqual(rows[0]["action"], {"kind": "strengthen_page", "target_page": "https://shop.co.il/anime", "who": "needs_approval"})
        self.assertNotIn("לא נמדד", [r["topic"] for r in rows])                       # no measured volume = no row
        self.assertEqual(page["site"]["score"]["out_of_10"], 8.2)
        self.assertEqual([r["key"] for r in page["site"]["rows"]],
                         ["clean_site", "structured_data", "sitemap", "internal_links", "mobile_speed", "incoming_links"])
        # every figure: its source and its measurement time in Israel time (a machine without the zone data says "")
        self.assertTrue(all(r["source"] and r["at"] == AT and r["at_israel"] == seo_audit.israel_time(AT) for r in page["site"]["rows"]))
        self.assertEqual((page["market"]["source"], page["above"]["source"], page["prospects"]["source"]), ("keyword_planner", "search_results", "links"))
        self.assertEqual(page["market"]["total_monthly_searches"], 2400)
        self.assertAlmostEqual(sum(b["share"] for b in page["market"]["bars"]), 1.0, places=3)   # real proportions
        self.assertEqual(page["market"]["paid_click"], {"low": 0.4, "high": 1.9, "currency": ""})
        self.assertEqual(page["not_connected"], {"what": ["search_console"], "connect_offered": False})

    def test_a_section_hides_when_its_data_is_missing(self):
        bare = audit(backlinks={}, technical={}, site_crawl={}, page_one={})
        got = build(bare, {})
        self.assertEqual(sorted(k for k in got["page"]), ["header", "headline", "not_connected", "opening", "standing", "stop_rule"])
        for key in ("above", "site", "prospects", "research", "forecast"):
            self.assertIn(key, got["owner"]["hidden"])
        # rows hide one by one: no sitemap read, no speed, no price, no monthly data
        thin = audit()
        thin["latest"]["technical"]["sitemap"] = {"state": "error", "value": None}
        thin["latest"]["technical"]["mobile_speed"] = {"state": "refused", "value": None}
        thin["latest"]["technical"]["pages"][0].pop("onpage_score")
        flat = research()
        flat["demand"]["rows"][0].update(monthly=[], low_bid=None, high_bid=None)
        page = build(thin, flat)["page"]
        self.assertNotIn("score", page["site"])
        self.assertEqual([r["key"] for r in page["site"]["rows"]], ["clean_site", "structured_data", "internal_links", "incoming_links"])
        for key in ("paid_click", "seasonality", "last_three_months"):
            self.assertNotIn(key, page["market"])
        self.assertNotIn("peak_months", page["audiences"]["cards"][0])

    def test_a_research_the_reviewer_did_not_sign_feeds_nothing(self):
        got = build(r=research(status="held_by_review", review={"passed": False}))
        for key in ("audiences", "market", "stages"):
            self.assertNotIn(key, got["page"])
        self.assertEqual(got["owner"]["research"], "not_signed")
        self.assertEqual([r["topic"] for r in got["page"]["standing"]["rows"]], ["נעלי אנימה", "ציור על נעליים"])   # the audit's own measured phrases

    def test_a_held_audit_renders_nothing(self):
        held = audit()
        held["latest"].pop("position_mode")                                         # read before the way was recorded = held
        self.assertTrue(seo_audit.held_reason(held))
        self.assertEqual(orp.view(27, held, research(), {}, {}, None, load=False), {"available": False, "reason": "audit_held"})
        by_owner = audit()
        by_owner["latest"]["held"] = {"reason": seo_audit.UNRELIABLE, "at": AT}
        if seo_audit.held_reason(by_owner):
            self.assertFalse(build(by_owner)["available"])
        self.assertEqual(orp.client_page({"available": False, "reason": "audit_held"}), {"available": False})
        self.assertEqual(orp.view(27, {}, {}, {}, {}, None, load=False)["reason"], "no_audit")

    def test_no_bracket_placeholder_can_render(self):
        self.assertEqual(orp.slots({"a": ["fine", {"b": "[שם הלקוח] שלום"}], "c": "ok"}), ["a[1].b"])
        with self.assertRaises(ValueError):
            build(r=research(audiences=[{"key": "gifts", "who": "[קהל]", "status": "confirmed"}]))
        self.assertEqual(orp.slots(build()["page"]), [])
        self.assertIn("assert_no_slots(page)", _src("core", "organic_report.py"))


class Positions(unittest.TestCase):

    def test_a_position_is_shown_only_when_two_reads_agreed(self):
        self.assertEqual(orp.standing(position("x", "ranking", 4))["kind"], "decided")
        self.assertEqual(orp.standing(position("x", "ranking", 4, agreeing=1))["kind"], "next_report")
        self.assertEqual(orp.standing({"phrase": "x", "state": "ranking", "position": 4})["kind"], "next_report")   # an old single read
        self.assertEqual(orp.standing(None), {"kind": "next_report"})

    def test_an_unstable_or_suspect_phrase_renders_no_position(self):
        for state in (seo_audit.UNSTABLE, seo_audit.SUSPECT):
            got = orp.standing(position("x", state, 2, in_other_elements=[{"type": "ai_overview"}]))
            self.assertEqual(got, {"kind": "next_report"}, state)                    # no position, no note, no time
        bad = audit(positions=[position("נעלי אנימה", seo_audit.UNSTABLE), position("ציור על נעליים", seo_audit.SUSPECT)])
        page = build(bad)["page"]
        self.assertTrue(all(r["position"] == {"kind": "next_report"} for r in page["standing"]["rows"] if r["topic"] in ("נעלי אנימה",)))
        self.assertEqual([h["key"] for h in page["headline"]], ["site_score", "linking_sites"])    # no position, no first-page count
        self.assertNotIn("strongest", page["opening"])
        text = words(pg.page_html(build(bad), "he"))
        self.assertIn(pg.t("p_next", "he"), text)
        self.assertNotIn(pg.t("stand_title", "he") + " 2", text)

    def test_a_single_deep_read_renders_as_approximate(self):
        row = position("x", seo_audit.APPROXIMATE, approximate={"position": 37, "single_read": True})
        got = orp.standing(row)
        self.assertEqual((got["kind"], got["position"], got["single_read"]), ("approximate", 37, True))
        self.assertNotEqual(got["kind"], "decided")
        page = build(audit(positions=[row | {"phrase": "נעלי אנימה"}]))["page"]
        self.assertNotIn("best_position", [h["key"] for h in page["headline"]])       # an approximate place is never a headline position
        html = pg.page_html(build(audit(positions=[row | {"phrase": "נעלי אנימה"}])), "he")
        self.assertIn('<span class="approx">' + pg.t("p_approx", "he", n=37) + "</span>", html)   # its own style, with its one-read note
        self.assertIn(pg.t("p_approx_note", "he"), html)
        self.assertNotIn('<td class="num" style="font-size:20px;">37', html)

    def test_the_ai_overview_images_and_video_are_notes_never_positions(self):
        row = position("x", "not_ranking", in_other_elements=[{"type": "ai_overview"}, {"type": "images"}, {"type": "video"}, {"type": "paid"}])
        got = orp.standing(row)
        self.assertEqual((got["kind"], got["notes"]), ("not_found", ["ai_overview", "images", "video"]))
        self.assertNotIn("position", got)

    def test_a_same_name_host_is_the_first_technical_issue(self):
        site = build()["page"]["site"]
        self.assertEqual((site["two_hosts"]["other_hosts"], site["two_hosts"]["outranks_main"]), (["shop.mymvn.app"], True))
        self.assertLess(list(site).index("two_hosts"), list(site).index("rows"))


class WhoIsShown(unittest.TestCase):

    def test_platforms_and_the_clients_own_hosts_never_appear_as_competitors(self):
        above = build()["page"]["above"]
        self.assertEqual([r["domain"] for r in above["rows"]], ["rival.co.il"])       # not instagram, not the client's other host
        self.assertEqual(above["platforms"], ["pinterest.com"])                        # a separate line, the own host not in it either
        self.assertEqual([r["domain"] for r in build()["page"]["prospects"]["rows"]], ["blog.co.il"])

    def test_only_a_stated_or_confirmed_audience_is_shown(self):
        cards = build()["page"]["audiences"]["cards"]
        self.assertEqual([(c["key"], c["status"]) for c in cards], [("gifts", "stated_by_owner"), ("fans", "confirmed")])
        self.assertEqual((cards[0]["monthly_searches"], cards[0]["leading_phrases"], cards[0]["peak_months"]), (800, ["מתנה מקורית"], [9]))
        self.assertNotIn("נוער", str(cards))

    def test_a_task_the_system_cannot_execute_is_not_shown_as_ours(self):
        got = build()
        self.assertEqual([(s["action"], s["who"]) for s in got["page"]["stages"]["steps"]], [("strengthen_page", "needs_client_approval")])
        self.assertEqual([s["action"] for s in got["owner"]["cannot_execute"]], ["redirect_host"])
        self.assertNotIn("action", next(r for r in got["page"]["standing"]["rows"] if r["topic"] == "מתנה מקורית"))

    def test_the_internal_goals_and_the_buffer_never_appear(self):
        got = build()
        text = str(got)
        for word in ("internal_target", "with_buffer", "goals_3_months", "buffer"):
            self.assertNotIn(word, text)
        self.assertNotIn(".get(\"internal\")", _src("core", "organic_report.py"))
        self.assertNotIn("owner", orp.client_page(got))


class TheRest(unittest.TestCase):

    def test_the_forecast_is_computed_and_hidden_until_the_owner_turns_it_on_for_the_client(self):
        got = build()
        self.assertNotIn("forecast", got["page"])                                      # off = not in the client's page
        self.assertFalse(got["owner"]["forecast_shown_to_client"])
        self.assertNotIn(pg.t("fc_title", "he"), pg.page_html(got, "he"))
        # ...and computed for the owner all the same: measured searches x the approved median click-through rates
        self.assertEqual(orp.CTR_SOURCE["by_position"], {1: 0.090, 2: 0.040, 3: 0.030})
        self.assertEqual(orp.SCENARIOS, (("conservative", 3), ("likely", 2), ("optimistic", 1)))
        two = next(h for h in got["owner"]["forecast"]["horizons"] if h["horizon"] == "two_years")
        self.assertEqual((two["monthly_searches"], two["conservative"], two["likely"], two["optimistic"]), (2400, 72, 96, 216))
        six = next(h for h in got["owner"]["forecast"]["horizons"] if h["horizon"] == "six_months")
        self.assertEqual((six["topics"], six["conservative"], six["optimistic"]), (1, 36, 108))   # only the topic already on the first page
        on = build(show_forecast=True)
        self.assertEqual(on["page"]["forecast"], got["owner"]["forecast"])
        text = words(pg.page_html(on, "he"))
        for said in ("SE Ranking", pg.t("fc_period", "he"), "המדגם אינו ישראלי", pg.t("fc_not_goal", "he"), "72 עד 216"):
            self.assertIn(said, text)
        self.assertNotIn("96", text.split(pg.t("fc_title", "he"), 1)[1].split(pg.t("fc_how", "he", source="", period="")[:12], 1)[0])  # a range, not the middle
        # the switch is the CLIENT setting, off for everyone; any doubt = off
        from core import client_settings
        spec = client_settings.SETTINGS[orp.FORECAST_SETTING] if hasattr(client_settings, "SETTINGS") else None
        self.assertIn('"organic_report_forecast": {', _src("core", "client_settings.py"))
        if spec:
            self.assertEqual((spec["paying"], spec["exempt"]), (False, False))
        saved = client_settings.get
        try:
            for value, ok in (({orp.FORECAST_SETTING: True}, True), ({orp.FORECAST_SETTING: False}, False), ({}, False), ({orp.FORECAST_SETTING: "yes"}, False)):
                client_settings.get = lambda client_id, v=value: v
                self.assertEqual(orp._forecast_on(28), ok, value)                     # a client outside the owner's list
            # ...and the owner's list (default: his own test account) draws it for that client alone
            from core import admin_service
            self.assertEqual(admin_service.DEFAULT_SETTINGS[orp.FORECAST_CLIENTS_SETTING], "27")
            client_settings.get = lambda client_id: {}
            self.assertTrue(orp._listed(orp.FORECAST_CLIENTS_SETTING, 27))
            self.assertFalse(orp._listed(orp.FORECAST_CLIENTS_SETTING, 2))            # "27" never opens client 2 or 7
            client_settings.get = lambda client_id: (_ for _ in ()).throw(RuntimeError("down"))
            self.assertFalse(orp._forecast_on(27))
        finally:
            client_settings.get = saved
        self.assertNotIn("http", str(orp.CTR_SOURCE))                                  # no address we did not verify

    def test_the_stop_date_is_three_months_from_the_day_the_goals_were_agreed(self):
        self.assertEqual(orp.stop_rule({}), {"dated": False})                         # no goals: the rule, no date
        self.assertEqual(orp.stop_rule({"agreed_at": "2026-12-10T09:00:00+00:00"}), {"dated": True, "goals_agreed_on": "2026-12-10", "by": "2027-03-10"})
        self.assertEqual(orp.stop_rule({"agreed_at": "2026-11-30T09:00:00+00:00"})["by"], "2027-02-28")
        self.assertEqual(build()["page"]["stop_rule"], {"dated": False})
        self.assertNotIn("built_at", _src("core", "organic_report.py").split("def stop_rule(", 1)[1].split("\ndef ", 1)[0])   # never the report's date

    def test_it_is_built_next_to_the_existing_report_and_only_the_owner_reads_it(self):
        server = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/organic-report/{client_id}", dependencies=_admin_only)', server)
        for route in ('@app.get("/api/admin/organic-report/{client_id}/page", dependencies=_admin_only)', '@app.get("/api/admin/organic-report/{client_id}/preview")'):
            self.assertIn(route, server)
        browser = server.split('@app.get("/api/admin/organic-report/{client_id}/preview")', 1)[1].split("\n@app.", 1)[0]
        self.assertIn("_require_admin(request)", browser)
        self.assertEqual(server.count("include_held="), 1)                             # a held audit is drawn for the owner only
        self.assertIn("include_held=bool(held)", server.split("def _organic_preview(", 1)[1].split("\n@app.", 1)[0])
        self.assertNotIn("organic_report", _src("dashboard", "client", "index.html").replace("organic_report'", ""))
        self.assertIn("seo_audit.page_html(view)", server)                             # the existing report still serves the client
        # the designed page replaces it only behind the owner's switch, off by default
        from core import admin_service
        self.assertIs(admin_service.DEFAULT_SETTINGS["organic_report_design_enabled"], False)
        swap = server.split("def _designed_organic_page(", 1)[1].split("\n@app.", 1)[0]
        self.assertIn("if not _page.organic_report.design_open_for(client_id):", swap)
        self.assertEqual(admin_service.DEFAULT_SETTINGS["organic_report_design_client_ids"], "27")    # one client, the owner's own
        saved = admin_service.get_setting
        try:
            admin_service.get_setting = lambda key, default=None: {"organic_report_design_client_ids": "27"}.get(key, False)
            self.assertEqual((orp.design_open_for(27), orp.design_open_for(28), orp.design_open_for(127)), (True, False, False))
            admin_service.get_setting = lambda key, default=None: (_ for _ in ()).throw(RuntimeError("down"))
            self.assertFalse(orp.design_open_for(27))                                                 # any doubt = the old page
        finally:
            admin_service.get_setting = saved
        self.assertNotIn("include_held", swap)
        self.assertNotIn("show_forecast", swap)
        module = _src("core", "organic_report.py")
        for call in ("_guarded(", "dataforseo_connector", "safe_claude_json_call", "_store(", ".upsert(", ".insert("):
            self.assertNotIn(call, module)                                             # no vendor, no model, no write
            self.assertNotIn(call, _src("core", "organic_report_page.py"))
        self.assertIn("load_admin_key", _src("scripts", "organic_report_preview.sh"))
        self.assertIn('onpage_score=got.get("onpage_score")', _src("core", "seo_audit.py"))


class ThePage(unittest.TestCase):

    def test_the_four_headline_numbers_are_the_designs_in_its_order(self):
        got = build()
        self.assertEqual([(h["key"], h["value"]) for h in got["page"]["headline"]],
                         [("best_position", 3), ("first_page", 1), ("site_score", 8.2), ("linking_sites", 12)])
        self.assertEqual(got["page"]["headline"][0]["topic"], "נעלי אנימה")
        html = pg.page_html(got, "he")
        order = [html.index(pg.t(k, "he", **({"topic": "נעלי אנימה"} if k == "h_best" else {}))) for k in ("h_best", "h_first", "h_score", "h_links")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(got["page"]["site"]["score"]["stars"], 4)                     # 8.2 of 10 = four stars of five
        self.assertIn('aria-label="' + pg.t("stars", "he", n=4) + '"', html)
        self.assertIn("★★★★", html)

    def test_every_language_draws_with_its_direction_and_no_script(self):
        got = build(show_forecast=True, connect_offered=True)
        for lang in pg.LANGS:
            html = pg.page_html(got, lang)
            self.assertIn(f'<html lang="{lang}" dir="{"rtl" if lang in ("he", "ar") else "ltr"}">', html, lang)
            self.assertNotIn("<script", html, lang)
            self.assertNotRegex(words(html), orp.SLOT, lang)                           # no [slot] of the design reaches a reader
            for key in ("title", "part_a_title", "part_b_title", "aud_title", "need_title", "tracks_title", "ask"):
                self.assertIn(pg._e(pg.t(key, lang)), html, (lang, key))
        self.assertEqual({len(v) for v in pg.T.values()}, {5})
        self.assertTrue(all(set(v) == set(pg.LANGS) and all(v.values()) for v in pg.T.values()))
        html = pg.page_html(got, "he")
        self.assertNotRegex(html, r"border-(left|right):")                             # sides follow the reading direction
        self.assertIn("@media (max-width:1100px){.vines{display:none}}", html)        # the side vine is hidden on a narrow screen
        self.assertIn("prefers-reduced-motion:reduce", html)
        self.assertIn("@media (max-width:640px)", html)

    def test_the_proposal_stands_on_who_the_buyer_is(self):
        r = {"audiences": [{"key": "gift", "who": "קונים מתנה", "why": "מתנה אישית שלא שוכחים", "buys_for": "בן או בת הזוג", "status": "stated_by_owner"},
                           {"key": "guess", "who": "אספנים", "status": "hypothesis"}],
             "topics": [],
             "demand_seeds": {"gift": {"seed_kinds": {"מתנה ליום הולדת": "occasion", "מתנה לחבר": "recipient", "מתנה מקורית": "intent",
                                                      "נעליים": "product", "מתנה לחג": "occasion", "לא נמדד": "occasion"}},
                              "guess": {"seed_kinds": {"פיגורות": "need"}}},
             "demand": {"rows": [{"phrase": "מתנה ליום הולדת", "volume": 900}, {"phrase": "מתנות לחבר", "variants": ["מתנה לחבר"], "volume": 400},
                                 {"phrase": "מתנה מקורית", "volume": 700}, {"phrase": "נעליים", "volume": 5000}, {"phrase": "מתנה לחג", "volume": 0},
                                 {"phrase": "פיגורות", "volume": 300}]}}
        cards = orp._audiences(r)
        self.assertEqual([c["key"] for c in cards], ["gift"])                          # a hypothesis is still not shown
        card = cards[0]
        self.assertEqual(card["kinds"], {"occasion": [{"phrase": "מתנה ליום הולדת", "monthly_searches": 900}],
                                         "recipient": [{"phrase": "מתנות לחבר", "monthly_searches": 400}],
                                         "intent": [{"phrase": "מתנה מקורית", "monthly_searches": 700}]})   # measured only; never the product noun
        self.assertEqual((card["monthly_searches"], card["buys_for"], card["why"]), (2000, "בן או בת הזוג", "מתנה אישית שלא שוכחים"))
        html = pg._audiences({"audiences": {"cards": cards}}, "he")
        for said in (pg.t("k_occasion", "he"), pg.t("k_recipient", "he"), pg.t("k_intent", "he"), pg.t("aud_buys_for", "he"), "מתנה ליום הולדת", "בן או בת הזוג"):
            self.assertIn(said, html)
        self.assertNotIn(pg.t("k_need", "he"), html)
        # the research reads the characterization, and the owner's words there are STATED lines
        from core import seo_method as sm
        lines = sm.characterization_lines({"to_whom": {"words": "בעיקר אנשים שקונים מתנה", "basis": "stated_by_owner"},
                                           "what_is_sold": {"words": "נעליים בעיצוב אישי"}, "logo": {"words": "יש"}})
        self.assertEqual(lines, ["to_whom: בעיקר אנשים שקונים מתנה", "what_is_sold: נעליים בעיצוב אישי"])
        got = sm.clean_audiences({"audiences": [{"key": "wearers", "who": "מי שנועל", "evidence": "product name"},
                                                {"key": "gift", "who": "קוני מתנות", "stated_line": 1, "buys_for": "בן הזוג"}]}, lines)
        self.assertEqual([(a["key"], a["status"]) for a in got], [("gift", "stated_by_owner"), ("wearers", "hypothesis")])
        self.assertEqual(got[0]["buys_for"], "בן הזוג")
        src = _src("core", "seo_method.py")
        for said in ('("characterization", characterization)', "characterization_lines(inputs.get(\"characterization\"))",
                     '"characterization_lines_read": len(from_talk)', "THE BUYER IS NOT ALWAYS THE USER"):
            self.assertIn(said, src)
        # a research that did not read it is said to the owner, never passed off as built on the buyer
        self.assertIn("characterization", build()["owner"]["hidden"])

    def test_the_drawings_are_the_design_files_own(self):
        art = pg.design()
        self.assertEqual((len(art["stages"]), len(art["cards"]), len(art["flowers"]), art["vines"].count('class="seg"')), (4, 3, 3, 13))
        self.assertEqual([c.count("<svg") for c in art["cards"]], [1, 2, 4])           # the vine wraps a card by its level
        html = pg.page_html(build(connect_offered=True), "he")
        self.assertEqual(html.count('class="sc"'), 3)
        self.assertEqual(html.count('viewBox="0 0 96 96"'), 4)                         # the four stage icons
        self.assertEqual(pg.page_html(build(), "he").count('viewBox="0 0 96 96"'), 3)  # a stage with no task of ours is not drawn
        design = _src("docs", "design", "organic-report-design.html")
        self.assertIn(art["stages"][3], design)
        self.assertIn("data:image/webp;base64,", html)                                 # Uri's real portrait, inside the page

    def test_a_section_with_no_data_is_not_drawn(self):
        html = pg.page_html(build(audit(backlinks={}, technical={}, site_crawl={}, page_one={}), {}), "he")
        for key in ("above_title", "site_title", "aud_title", "market_title", "pros_title", "fc_title", "need_title"):
            self.assertNotIn(pg.t(key, "he"), html, key)
        self.assertEqual(html.count('viewBox="0 0 96 96"'), 1)                         # only the stage that has something in it
        full = pg.page_html(build(), "he")
        self.assertNotIn(pg.t("need_2", "he"), full)                                   # no "one click" while the connection is not offered
        self.assertNotIn(pg.t("nc_2", "he"), full)
        self.assertIn(pg.t("need_2", "he"), pg.page_html(build(connect_offered=True), "he"))
        self.assertNotIn("0.4", words(full))                                           # a click price with no stored currency is not drawn
        priced = research()
        priced["demand"]["currency"] = "ILS"
        self.assertIn("₪0.4", words(pg.page_html(build(r=priced), "he")))

    def test_what_the_page_never_says(self):
        got = build(show_forecast=True, connect_offered=True)
        he = words(pg.page_html(got, "he"))
        for never in ("בשבוע", "שבועי", "חמישה חודשים", "כש", "redirect", "strengthen the page", "internal_target", "with_buffer"):
            self.assertNotIn(never, he, never)
        self.assertIn(pg.t("i_articles", "he"), he)                                    # the monthly content volume depends on credit use
        for name in ("מכינים את הקרקע", "טיפוח שוטף", "דפים שעונים על מה שמחפשים"):
            self.assertNotIn(name, he)                                                  # a stage has an icon and a time, no name
        self.assertIn("rival.co.il", he)
        for own_or_platform in ("instagram.com",):
            self.assertNotIn(own_or_platform, he)
        above = he.split(pg.t("above_title", "he"), 1)[1].split(pg.t("site_title", "he"), 1)[0]
        self.assertNotIn("shop.mymvn.app", above)                                      # the client's other host is never a competitor
        self.assertLess(he.index("shop.mymvn.app"), he.index(pg.t("r_clean_site", "he")))   # ...it is the first technical issue
        self.assertIn(pg.t("stop_rule", "he"), he)                                     # no agreed goals = the rule without a date
        dated = words(pg.page_html(build(goals={"agreed_at": "2026-12-10T09:00:00+00:00"}), "he"))
        self.assertIn("10/03/2027", dated)
        note = position("ציור על נעליים", "not_ranking", in_other_elements=[{"type": "ai_overview"}])
        html = pg.page_html(build(audit(positions=[position("נעלי אנימה", "ranking", 3), note]), {}), "he")
        self.assertIn('<span class="note">' + pg.t("n_ai_overview", "he") + "</span>", html)   # a note in the accent colour, never a position

    def test_a_held_audit_draws_nothing_and_a_slot_fails_the_page(self):
        with self.assertRaises(ValueError):
            pg.page_html({"available": False, "reason": "audit_held"}, "he")
        held = audit()
        held["latest"].pop("position_mode")
        self.assertFalse(orp.view(27, held, research(), {}, {}, None, load=False)["available"])
        self.assertTrue(orp.view(27, held, research(), {}, {}, None, load=False, include_held=True)["available"])   # the owner's preview only
        got = build()
        got["page"]["header"]["client_name"] = "[שם הלקוח]"
        with self.assertRaises(ValueError):
            pg.page_html(got, "he")
        headers = pg.page_headers()["Content-Security-Policy"]
        self.assertIn("sandbox allow-top-navigation-by-user-activation", headers)
        self.assertNotIn("allow-scripts", headers)
        self.assertNotIn("allow-same-origin", headers)
        self.assertIn('href="/dashboard/?ask=website" target="_top"', pg.page_html(build(), "he"))
        page = _src("dashboard", "client", "index.html")
        self.assertIn("const askPersona = params.get('ask');", page)
        self.assertIn("openAgentWindow(askPersona)", page)


if __name__ == "__main__":
    unittest.main()
