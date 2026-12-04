"""The client's organic report in the approved design: its DATA and its rules (core/organic_report).
Stdlib only: `python tests/test_organic_report.py`."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import organic_report as orp, seo_audit   # noqa: E402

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
                    {"business_name": "Shin Sekai"}, more.pop("ctr_source", None), load=False)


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
        self.assertEqual(page["not_connected"], ["search_console"])

    def test_a_section_hides_when_its_data_is_missing(self):
        bare = audit(backlinks={}, technical={}, site_crawl={}, page_one={})
        got = build(bare, {})
        self.assertEqual(sorted(k for k in got["page"]), ["header", "headline", "not_connected", "standing", "stop_rule"])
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
        self.assertNotIn("best_position", page["headline"])
        self.assertNotIn("in_first_ten", page["headline"])

    def test_a_single_deep_read_renders_as_approximate(self):
        row = position("x", seo_audit.APPROXIMATE, approximate={"position": 37, "single_read": True})
        got = orp.standing(row)
        self.assertEqual((got["kind"], got["position"], got["single_read"]), ("approximate", 37, True))
        self.assertNotEqual(got["kind"], "decided")
        page = build(audit(positions=[row | {"phrase": "נעלי אנימה"}]))["page"]
        self.assertNotIn("best_position", page["headline"])                            # an approximate place is never a headline position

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

    def test_the_forecast_stays_hidden_without_an_approved_source(self):
        got = build()
        self.assertNotIn("forecast", got["page"])
        self.assertIn("no click-through source is approved", got["owner"]["hidden"]["forecast"])
        self.assertNotIn("forecast", build(ctr_source={"approved": True, "name": "x", "published": "2025"})["page"])   # nothing computed yet
        # the setting counts only when the owner marked it approved, with a name and a publication date
        from core import admin_service
        saved = admin_service.get_setting
        try:
            for value, ok in (({"name": "x", "published": "2025"}, False), ({"approved": True, "name": "x"}, False),
                              ({"approved": True, "name": "x", "published": "2025-03"}, True), (None, False)):
                admin_service.get_setting = lambda key, default=None, ttl=60.0, v=value: v
                self.assertEqual(bool(orp._ctr_source()), ok, value)
        finally:
            admin_service.get_setting = saved

    def test_the_stop_date_is_three_months_from_the_day_the_goals_were_agreed(self):
        self.assertEqual(orp.stop_rule({}), {"dated": False})                         # no goals: the rule, no date
        self.assertEqual(orp.stop_rule({"agreed_at": "2026-12-10T09:00:00+00:00"}), {"dated": True, "goals_agreed_on": "2026-12-10", "by": "2027-03-10"})
        self.assertEqual(orp.stop_rule({"agreed_at": "2026-11-30T09:00:00+00:00"})["by"], "2027-02-28")
        self.assertEqual(build()["page"]["stop_rule"], {"dated": False})
        self.assertNotIn("built_at", _src("core", "organic_report.py").split("def stop_rule(", 1)[1].split("\ndef ", 1)[0])   # never the report's date

    def test_it_is_built_next_to_the_existing_report_and_only_the_owner_reads_it(self):
        server = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/organic-report/{client_id}", dependencies=_admin_only)', server)
        self.assertEqual(server.count("organic_report."), 1)                           # the owner's preview is its one reader
        self.assertNotIn("organic_report", _src("dashboard", "client", "index.html").replace("organic_report'", ""))
        self.assertIn("seo_audit.page_html(view)", server)                             # the existing report still serves the client
        module = _src("core", "organic_report.py")
        for call in ("_guarded(", "dataforseo_connector", "safe_claude_json_call", "_store(", ".upsert(", ".insert("):
            self.assertNotIn(call, module)                                             # no vendor, no model, no write
        self.assertIn("load_admin_key", _src("scripts", "organic_report_preview.sh"))
        self.assertIn('onpage_score=got.get("onpage_score")', _src("core", "seo_audit.py"))


if __name__ == "__main__":
    unittest.main()
