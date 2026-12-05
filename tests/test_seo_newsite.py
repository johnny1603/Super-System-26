"""Uri's method for a client with no site: the four starting points, the gate, the newcomer's arena, the build plan, the
goals a new site may have, the reviewer's checks and the owner's dry run (docs/SEO-METHOD.md, core/seo_newsite).

    python tests/test_seo_newsite.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import dataforseo_budget, organic_report, seo_audit, seo_method as sm, seo_newsite as nw, seo_review as sr   # noqa: E402

AT = "2026-12-05T10:00:00+00:00"
NAME = "סטודיו נועה"
BIG, BDAY, HAIFA = "עוגות מעוצבות", "עוגת יום הולדת מעוצבת", "עוגת יום הולדת מעוצבת חיפה"


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def inputs():
    return {"client_file": {"business": {"business_name": NAME, "what_they_told_us_in_the_sales_chat": {
        "intro": "אני מעצבת עוגות מעוצבות לאירועים", "marketing_budget": "2000 בחודש"}},
        "in_their_words": {"customers": "הלקוחות שלי הן אמהות שמזמינות עוגת יום הולדת", "area": "אני עובדת בחיפה ובקריות",
                           "price": "עוגה מתחילה ב 350 שקלים", "different": "כל עוגה מפוסלת ביד לפי ציור של הילד"}},
        "channels": ["instagram", "wordpress"], "store": {"catalog": ["x"]}, "not_read": []}


RAW_CHARACTER = {"fields": {"what_is_sold": {"passage": 1, "quote": "עוגות מעוצבות לאירועים", "value": "designed cakes"},
                            "to_whom": {"passage": 2, "quote": "אמהות שמזמינות עוגת יום הולדת", "value": "mothers"},
                            "area_served": {"passage": 3, "quote": "אני עובדת בחיפה ובקריות", "value": "Haifa"},
                            "price_range": {"passage": 4, "quote": "עוגה מתחילה ב 350 שקלים", "value": "from 350"},
                            "different": {"passage": 5, "quote": "מפוסלת ביד לפי ציור של הילד", "value": "hand sculpted"}},
                 "areas": ["חיפה", "קריות", "תל אביב"]}
COMPETITORS = [{"name": "עוגות דנה", "domain": "cakes-a.co.il"}]


def organic(n, domain, title="עוגות מעוצבות בהזמנה", path="/"):
    return {"type": "organic", "position": n, "domain": domain, "url": f"https://{domain}{path}", "title": title}


def results(local=False):
    rows = [organic(1, "cakes-a.co.il", path="/category/cakes/"), organic(2, "cakes-b.co.il", path="/product/cake/"), organic(3, "zap.co.il"),
            organic(4, "cakes-c.co.il", path="/blog/how/"), organic(5, "youtube.com")]
    return rows + ([{"type": "local_pack", "title": "עוגות בחיפה"}] if local else [])


LINKS = {"state": "measured", "by_domain": {d: sm.fig("measured", v, "links", AT) for d, v in (("cakes-a.co.il", 8), ("cakes-b.co.il", 12), ("cakes-c.co.il", 5))}}


def topic(name, volume, intent="buy", phrases=None, audience="moms"):
    return {"topic": name, "lead": name, "intent": intent, "audience": audience, "fit": "high", "phrases": phrases or [name], "volume": volume}


def arena_of(t, local=False, links=LINKS, rows=None, areas=("חיפה",)):
    read = {"state": "measured", "rows": rows or results(local), "at": AT, "at_israel": "", "phrase": t["lead"], "source": "search_results"}
    return nw.newcomer_arena(t, read, links, list(areas))


def track(**change):
    """A small sound track: two topics read, one planned at launch; the package covers organic and not a site."""
    topics = [topic(BIG, 2400), topic(HAIFA, 130)]
    arenas = {BIG: arena_of(topics[0]), HAIFA: arena_of(topics[1], local=True)}
    character = nw.clean_characterization(RAW_CHARACTER, nw.passages(inputs()), COMPETITORS)
    frame = {"readable": True, "services": ["organic"], "covers": {"organic": True, "website": False}, "internal": {"marketing_budget_as_stated": "2000"}}
    local = nw.local_findings(arenas, character, {"brand_read": {"state": "not_measured", "why": "off"}})
    plan = nw.build_plan(topics, arenas, {"gaps": [{"topic": HAIFA}]}, {"type": nw.LOCAL_BUSINESS}, character["areas"], NAME, frame, local)
    out = {"state": {"state": "A", "evidence": ["said"]}, "topics": topics, "arena": arenas, "characterization": character, "frame": frame, "local": local,
           "plan": plan, "strategy": nw.sized_strategy(plan, frame, local), "goals": nw.propose_goals(plan, arenas, NAME),
           "field_picture": {"lines": [{"question": "players", "text": "cakes-a.co.il stands on two first pages", "basis": "measured", "evidence": [BIG]}]}}
    out.update(change)
    return out


def names(reasons) -> set:
    return {r["check"] for r in reasons}


class TheStartingPoint(unittest.TestCase):
    def test_the_dry_run_is_a_client_with_no_site(self):
        got = nw.classify_state(nw.site_facts(27, inputs(), as_new=True))
        self.assertEqual((got["state"], got["dry"]), ("A", True))

    def test_no_site_needs_someone_to_say_so(self):
        self.assertEqual(nw.classify_state({"site_answer": {"has_site": False, "by": "chat"}})["state"], "A")
        self.assertEqual(nw.classify_state({"package_new_site": True})["state"], "A")
        unknown = nw.classify_state({})
        self.assertEqual((unknown["state"], unknown["question"]), ("unknown", "site_address"))      # absence is not evidence: Uri asks one question

    def test_a_site_is_writable_not_writable_or_new(self):
        site = {"address": "https://shop.co.il", "connected": {"platform": "wordpress", "url": "https://shop.co.il", "writable": True},
                "fetch": {"reachable": True, "is_wordpress": True}}
        self.assertEqual(nw.classify_state({**site, "audit": {"new": False, "why": "found"}})["state"], "B")
        self.assertEqual(nw.classify_state({**site, "audit": {"new": True, "why": "nothing in the first 30"}})["state"], "D")
        unmeasured = nw.classify_state({**site, "audit": {"new": None, "why": "no audit is stored"}})
        self.assertEqual((unmeasured["state"], unmeasured["newness"]), ("B", "not_measured"))       # not measured is not "new"
        other = {"address": "https://shop.wix.example", "fetch": {"reachable": True, "is_wordpress": False}, "audit": {"new": False, "why": "found"}}
        self.assertEqual(nw.classify_state(other)["state"], "C")
        self.assertEqual(nw.classify_state({"address": "https://gone.example", "fetch": {"reachable": False}})["state"], "unknown")
        for got in (nw.classify_state(other), nw.classify_state({})):
            self.assertTrue(got["evidence"] and "at_israel" in got)

    def test_new_is_read_from_an_audit_that_is_not_held(self):
        saved, seo_audit.held_reason = seo_audit.held_reason, lambda value: value.get("held") or ""
        try:
            rows = [{"phrase": "a", "state": "not_ranking"}, {"phrase": "b", "state": "ranking", "position": 44}]
            self.assertIs(nw.audit_newness({"latest": {"positions": rows}})["new"], True)
            self.assertIs(nw.audit_newness({"latest": {"positions": rows + [{"phrase": "c", "state": "ranking", "position": 12}]}})["new"], False)
            self.assertIsNone(nw.audit_newness({"latest": {"positions": rows}, "held": "suspect reads"})["new"])
            self.assertIsNone(nw.audit_newness({})["new"])
            self.assertIs(nw.audit_newness({"latest": {"positions": [], "site_crawl": {"state": "measured", "pages": []}}})["new"], True)
        finally:
            seo_audit.held_reason = saved

    def test_the_business_type_says_what_decided_it(self):
        character = nw.clean_characterization(RAW_CHARACTER, nw.passages(inputs()), COMPETITORS)
        self.assertEqual(nw.business_type(inputs(), character)["type"], nw.ONLINE_STORE)
        self.assertEqual(nw.business_type({}, character)["type"], nw.LOCAL_BUSINESS)       # the owner named places

    def test_a_business_type_is_never_inferred_from_absence(self):
        character = nw.clean_characterization(RAW_CHARACTER, nw.passages(inputs()), COMPETITORS)
        no_area = {"fields": {"what_is_sold": character["fields"]["what_is_sold"]}, "areas": []}
        got = nw.business_type({"channels": ["instagram"]}, no_area)
        self.assertEqual((got["type"], got["basis"]), (nw.UNKNOWN, ""))                  # no store and no area = unknown, not a service provider
        country = {"fields": {**no_area["fields"], "area_served": {"quote": "משלוחים לכל הארץ"}}, "areas": []}
        self.assertEqual(nw.business_type({}, country)["type"], nw.UNKNOWN)              # "the whole country" names no place either
        source = _src("core", "seo_newsite.py")
        self.assertNotIn('"basis": "inferred"', source)
        self.assertNotIn('"type": SERVICE_PROVIDER', source)


class TheGate(unittest.TestCase):
    def test_a_field_stands_only_on_the_owners_own_words(self):
        given = nw.passages(inputs())
        self.assertEqual(len(given), 5)                                                 # the budget answer is never a passage
        got = nw.clean_characterization(RAW_CHARACTER, given, COMPETITORS)
        self.assertTrue(got["passed"])
        self.assertEqual(got["areas"], ["חיפה", "קריות"])                                # a place the owner did not name is dropped
        invented = {"fields": {**RAW_CHARACTER["fields"], "price_range": {"passage": 4, "quote": "בין 300 ל 500", "value": "x"}}}
        got = nw.clean_characterization(invented, given, [])
        self.assertEqual(got["missing"], ["price_range", "competitors_named"])           # an invented quote is dropped
        self.assertEqual((got["missing_required"], got["missing_helpful"]), ([], ["price_range", "competitors_named"]))
        self.assertTrue(got["passed"])                                                   # helpful things never stop the research

    def test_the_research_needs_what_is_sold_to_whom_and_the_area(self):
        given = nw.passages(inputs())
        for name in nw.REQUIRED:
            raw = {"fields": {k: v for k, v in RAW_CHARACTER["fields"].items() if k != name}}
            got = nw.clean_characterization(raw, given, COMPETITORS)
            self.assertEqual((got["passed"], got["missing_required"]), (False, [name]))
        self.assertEqual((nw.REQUIRED, nw.HELPFUL), (("what_is_sold", "to_whom", "area_served"), ("price_range", "different", "competitors_named")))

    def test_shipping_to_the_whole_country_is_an_area(self):
        data = inputs()
        data["client_file"]["characterization"] = {"area_served": "אנחנו שולחים לכל הארץ"}
        given = nw.passages(data)
        self.assertEqual(given[-1]["source"], "characterization field, the owner's own words: area_served")
        raw = {"fields": {**RAW_CHARACTER["fields"], "area_served": {"passage": given[-1]["n"], "quote": "שולחים לכל הארץ", "value": "nationwide"}}, "areas": []}
        got = nw.clean_characterization(raw, given, [])
        self.assertTrue(got["passed"])
        self.assertEqual((got["fields"]["area_served"]["quote"], got["areas"]), ("שולחים לכל הארץ", []))
        self.assertIn("the whole country", nw.CHARACTERIZATION_SYSTEM)

    def test_a_summary_we_wrote_is_not_the_owners_statement(self):
        data = inputs()
        data["client_file"]["business"]["summary"] = "עסק לעוגות מעוצבות"
        given = nw.passages(data)
        got = nw.clean_characterization({"fields": {"what_is_sold": {"passage": 1, "quote": "עוגות מעוצבות", "value": "cakes"}}}, given, [])
        self.assertIn("what_is_sold", got["missing"])

    def test_the_stopped_research_is_the_managers_to_open(self):
        calls = []
        from core import manager_initiative as mi
        saved, mi.characterization_owed = mi.characterization_owed, lambda cid, who, missing, opens=True: calls.append((who, missing, opens)) or {"recorded": True}
        try:
            nw._owed(5, ["area_served"])
            nw._owed(5, ["price_range"], False)
        finally:
            mi.characterization_owed = saved
        self.assertEqual(calls, [("website", ["area_served"], True), ("website", ["price_range"], False)])   # tests/test_characterization.py holds the rest


class ThePresence(unittest.TestCase):
    def read(self, page):
        saved, nw._live_page = nw._live_page, page
        try:
            return nw.presence(1, NAME, inputs(), "he")
        finally:
            nw._live_page = saved

    def test_the_brand_read_lists_what_exists_without_a_site(self):
        rows = [organic(1, "instagram.com", NAME), organic(2, "easy.co.il", "אינדקס עסקים"), {"type": "knowledge_graph", "title": NAME}]
        got = self.read(lambda phrase, lang, cid: {"rows": rows, "cost": 0.004})
        brand = got["brand_read"]
        self.assertEqual(brand["state"], "measured")
        self.assertEqual([(l["domain"], l["carries_the_name"]) for l in brand["listings"]], [("instagram.com", True)])
        self.assertTrue(brand["profile_block"]["seen"])
        self.assertEqual(got["social"]["connected"], ["instagram"])
        self.assertEqual(got["domain"]["state"], "not_known")

    def test_a_suspect_page_is_kept_out_and_a_stopped_read_is_not_measured(self):
        latin = [organic(n, f"site{n}.com", "Custom cakes online") for n in range(1, 9)]
        self.assertEqual(self.read(lambda *a: {"rows": latin})["brand_read"]["state"], "suspect")

        def stopped(*a):
            raise dataforseo_budget.NotSent("client_cap")
        got = self.read(stopped)["brand_read"]
        self.assertEqual(got["state"], "not_sent")
        self.assertNotIn("listings", got)


class TheArena(unittest.TestCase):
    def test_what_a_newcomer_reads_from_the_page(self):
        got = arena_of(topic(HAIFA, 130), local=True)
        self.assertEqual(got["result_kinds"], {"site": 3, "marketplace": 1, "video": 1})
        self.assertEqual([c["domain"] for c in got["comparable"]], ["cakes-a.co.il", "cakes-b.co.il", "cakes-c.co.il"])
        self.assertEqual([c["page_type"] for c in got["comparable"]], ["category", "product", "article"])
        self.assertTrue(got["local_block"])
        self.assertEqual(got["comparable"][0]["link_strength"]["value"], 8)
        self.assertNotIn("client_position", got)
        self.assertEqual(got["entry"]["score"], 1)                                      # weak holders, a specific phrase
        self.assertEqual(got["entry"]["first_page_within_a_year"], "realistic")
        self.assertTrue(1 <= got["difficulty"]["score"] <= 5 and got["difficulty"]["reasons"])

    def test_unmeasured_strength_never_makes_a_topic_winnable(self):
        got = arena_of(topic(HAIFA, 130), links={"by_domain": {}})
        self.assertEqual(got["entry"]["score"], 3)
        self.assertTrue(any("not known" in r for r in got["entry"]["reasons"]))

    def test_strong_holders_and_marketplaces_close_the_first_page(self):
        strong = {"by_domain": {d: sm.fig("measured", 900, "links", AT) for d in ("cakes-a.co.il", "cakes-b.co.il")}}
        rows = [organic(1, "zap.co.il"), organic(2, "amazon.com"), organic(3, "cakes-a.co.il"), organic(4, "cakes-b.co.il"), organic(5, "wikipedia.org")]
        got = arena_of(topic(BIG, 2400), links=strong, rows=rows)
        self.assertGreaterEqual(got["entry"]["score"], 4)
        self.assertEqual(got["entry"]["first_page_within_a_year"], "not_realistic")

    def test_a_page_that_was_not_read_is_not_measured(self):
        got = nw.newcomer_arena(topic(BIG, 2400), {"state": "not_sent", "why": "ceiling"}, None, [])
        self.assertEqual((got["state"], got["needs_phrase"]), ("not_measured", BIG))


class TheCompetitors(unittest.TestCase):
    def test_gaps_are_topics_no_crawled_site_answers_with_a_page_of_its_own(self):
        pages = [{"url": "https://cakes-a.co.il/", "status_code": 200, "title": "בית"},
                 {"url": "https://cakes-a.co.il/category/birthday/", "status_code": 200, "title": "עוגת יום הולדת מעוצבת | דנה"}]
        site = {"domain": "cakes-a.co.il", "state": "measured", "cap": 50, **nw.site_structure(pages)}
        self.assertEqual(site["by_role"], {"home": 1, "category": 1})
        topics = [topic(BDAY, 700), topic("בר מתוקים לחתונה", 300), {**topic("ללא נפח", 0), "volume_state": "not_measured"}]
        got = nw.competitor_gaps(topics, [site, {"domain": "b", "state": "pending"}])
        self.assertEqual([g["topic"] for g in got["gaps"]], ["בר מתוקים לחתונה"])
        self.assertEqual(got["coverage"][0]["covered_by"][0]["domain"], "cakes-a.co.il")
        self.assertEqual(nw.competitor_gaps(topics, [{"domain": "b", "state": "pending"}])["state"], "not_measured")

    def test_the_three_that_appear_most(self):
        arenas = {"a": {"sites": ["x.co.il", "y.co.il"]}, "b": {"sites": ["x.co.il"]}, "c": {"state": "not_measured"}}
        self.assertEqual([(c["domain"], c["appears_in"]) for c in nw.top_competitors(arenas)], [("x.co.il", 2), ("y.co.il", 1)])


class TheFieldPicture(unittest.TestCase):
    def test_a_line_without_evidence_is_not_written(self):
        raw = {"lines": [{"question": "search_by", "text": "מחפשים לפי אירוע", "basis": "reading", "evidence": [BIG]},
                         {"question": "decide", "text": "כולם מציגים מחירים", "basis": "reading", "evidence": ["something we never measured"]},
                         {"question": "buying_cycle", "text": "החלטה ארוכה", "basis": "reading", "evidence": []},
                         {"question": "careful", "text": "לא להבטיח כשרות", "basis": "reading", "evidence": [BIG]},
                         {"question": "careful", "text": "העוגות מפוסלות ביד", "basis": "stated", "evidence": ["מפוסלת ביד"]},
                         {"question": "decide", "text": "המחיר הוא 350 ש\"ח", "basis": "reading", "evidence": [BIG]}]}
        got = nw.clean_field_lines(raw, {BIG}, "כל עוגה מפוסלת ביד לפי ציור של הילד")
        self.assertEqual([(l["question"], l["basis"]) for l in got], [("search_by", "uri_reading"), ("careful", "stated_by_owner")])

    def test_measured_lines_come_from_the_data(self):
        t = topic(BIG, 2400)
        months = [{"year": 2026, "month": m, "searches": 300 if m == 3 else 100} for m in range(1, 13)]
        rows = [{"phrase": BIG, "volume": 2400, "monthly": months}]
        lines = nw.measured_field_lines(rows, [t], {BIG: arena_of(t)}, [{"domain": "cakes-a.co.il", "appears_in": 1, "topics": [BIG]}], [], LINKS)
        by = {l["question"]: l for l in lines}
        self.assertEqual(by["seasonality"]["peak_months"], [3])
        self.assertIn("8 linking sites", by["players"]["text"])
        self.assertTrue(all(l["basis"] == "measured" and l["evidence"] for l in lines))


class TheBuildPlan(unittest.TestCase):
    def test_one_topic_one_page_and_only_for_a_measured_topic(self):
        plan = track(topics=None)["plan"]
        self.assertEqual({p["topic"] for p in plan["pages"]}, {BIG, HAIFA})
        haifa = next(p for p in plan["pages"] if p["topic"] == HAIFA)
        self.assertEqual((haifa["type"], haifa["schema_type"], haifa["wave"], haifa["gap"]), ("local", "LocalBusiness", "launch", True))
        self.assertTrue(haifa["needs_from_client"] and haifa["title"].startswith(HAIFA) and haifa["address"].startswith("/"))
        blind = nw.build_plan([{**topic("x", 0), "volume_state": "not_measured"}], {}, {}, {"type": nw.SERVICE_PROVIDER}, [], NAME, {"covers": {}})
        self.assertEqual((blind["pages"], len(blind["waiting_for_volume"])), ([], 1))

    def test_the_waves_put_the_winnable_first_and_the_big_ones_later(self):
        topics = [topic(BIG, 2400), topic(HAIFA, 130), topic("עוגות", 9000)]
        hard = arena_of(topics[2], links={"by_domain": {d: sm.fig("measured", 900, "links", AT) for d in ("cakes-a.co.il", "cakes-b.co.il")}},
                        rows=[organic(1, "zap.co.il"), organic(2, "amazon.com"), organic(3, "cakes-a.co.il"), organic(4, "cakes-b.co.il"), organic(5, "wikipedia.org")])
        arenas = {BIG: arena_of(topics[0], links={"by_domain": {}}, areas=()), HAIFA: arena_of(topics[1]), "עוגות": hard}
        plan = nw.build_plan(topics, arenas, {}, {"type": nw.SERVICE_PROVIDER}, ["חיפה"], NAME, {"covers": {"website": True, "organic": True}})
        self.assertEqual(plan["waves"]["launch"], [HAIFA])
        self.assertEqual(plan["waves"]["months_2_3"], [BIG])
        self.assertEqual(plan["waves"]["later"], ["עוגות"])
        self.assertTrue(next(p for p in plan["pages"] if p["topic"] == "עוגות")["long_term"])
        self.assertIn({"from": "/", "to": plan["pages"][1]["address"], "why": "the home page leads to every page of the launch set"}, plan["linking"])

    def test_who_does_each_item_comes_from_the_capability_inventory(self):
        covered = track()
        frame = {"readable": True, "services": ["organic", "website"], "covers": {"organic": True, "website": True}}
        plan = nw.build_plan(covered["topics"], covered["arena"], {}, {"type": nw.LOCAL_BUSINESS}, ["חיפה"], NAME, frame, covered["local"])
        self.assertEqual({p["who_does"] for p in plan["pages"]}, {"needs_approval"})           # never "system": the client approves what is written
        by = {i["action"]: i for i in plan["items"] if i["action"] != "new_page"}
        self.assertEqual((by["add_schema"]["who_does"], by["business_profile"]["who_does"]), ("cannot", "cannot"))
        bare = track()["plan"]                                                             # the package covers no site
        self.assertEqual({p["who_does"] for p in bare["pages"]}, {"cannot"})
        self.assertEqual(bare["site_service"]["mark"], "requires a site service")

    def test_the_strategy_stays_inside_the_package_and_names_no_price(self):
        got = track()["strategy"]
        self.assertEqual({s["covered_by"] for s in got["first_three_months"]}, {"organic"})
        self.assertTrue(any(o.get("needs_service") == "website" for o in got["out_of_package"]))
        self.assertEqual([t["key"] for t in got["tracks"]], ["launch", "launch_and_growth", "full_field"])
        self.assertFalse(sr.price_stated(got))
        unread = nw.sized_strategy(track()["plan"], {"readable": False})
        self.assertEqual((unread["state"], unread["first_three_months"]), ("not_measured", []))


class TheGoals(unittest.TestCase):
    def test_a_first_page_goal_for_entry_difficulty_three_or_more_is_rejected(self):
        entry = {"hard": 3, "easy": 2}
        self.assertIn("first-page", nw.check_goal({"kind": "first_appearances", "topic": "hard", "target_position": 10}, entry))
        self.assertIn("first-page", nw.check_goal({"kind": "top_30", "topic": "hard", "target_position": 8}, entry))
        self.assertIn("not measured", nw.check_goal({"kind": "top_30", "topic": "unread", "target_position": 5}, entry))
        self.assertIn("only 1-2", nw.check_goal({"kind": "top_30", "topic": "hard", "target_position": 30}, entry))
        self.assertEqual(nw.check_goal({"kind": "top_30", "topic": "easy", "target_position": 30}, entry), "")
        self.assertEqual(nw.check_goal({"kind": "brand_first", "target_position": 1}, entry), "")
        self.assertIn("not a kind", nw.check_goal({"kind": "positions_gained", "topic": "easy"}, entry))
        kept, rejected = nw.enforce_goals([{"kind": "site_live"}, {"kind": "top_30", "topic": "hard", "target_position": 3}], entry)
        self.assertEqual((len(kept), len(rejected)), (1, 1))

    def test_the_proposed_goals_are_only_the_allowed_kinds_and_the_aim_stays_internal(self):
        t = track()
        goals = t["goals"]
        self.assertEqual({g["kind"] for g in goals["goals_3_months"]}, {"site_live", "pages_indexed", "brand_first", "first_appearances", "top_30"})
        self.assertEqual(goals["rejected"], [])
        self.assertTrue(all("internal" not in g and "from" not in g for g in goals["goals_3_months"]))
        self.assertEqual(goals["internal"]["aims"][0]["internal_target"], nw.INTERNAL_TOP)
        self.assertTrue(all(d["is_goal"] is False for d in goals["directions_beyond"]))


class TheReviewer(unittest.TestCase):
    def test_a_sound_track_passes_every_check(self):
        self.assertEqual(sr.track_checks(track()), [])

    def test_a_position_for_a_client_with_no_site(self):
        t = track()
        t["arena"][BIG]["client_position"] = 14
        self.assertIn("position_without_site", names(sr.track_checks(t)))
        t = track()
        t["goals"]["goals_3_months"].append({"kind": "site_live", "what": "x", "from": 40})
        self.assertIn("position_without_site", names(sr.track_checks(t)))

    def test_a_ranking_goal_the_rule_forbids(self):
        t = track()
        t["arena"][BIG]["entry"]["score"] = 3
        t["goals"]["goals_3_months"].append({"kind": "top_30", "topic": BIG, "target_position": 9, "what": "first page"})
        self.assertIn("forbidden_goal", names(sr.track_checks(t)))

    def test_a_planned_page_with_no_topic_or_no_measured_volume(self):
        t = track()
        t["plan"]["pages"].append({"address": "/x/", "topic": "", "volume": 10, "who_does": "cannot", "action": "new_page"})
        t["plan"]["pages"].append({"address": "/y/", "topic": "never measured", "volume": 0, "who_does": "cannot", "action": "new_page"})
        found = [r["reason"] for r in sr.track_checks(t) if r["check"] == "page_without_topic_or_volume"]
        self.assertEqual(len(found), 2)

    def test_a_build_item_marked_ours_that_the_system_cannot_do(self):
        t = track()
        next(i for i in t["plan"]["items"] if i["action"] == "add_schema")["who_does"] = "needs_approval"
        self.assertIn("build_item_not_ours", names(sr.track_checks(t)))
        t = track()
        next(i for i in t["plan"]["items"] if i["action"] == "business_profile")["who_does"] = "system"
        self.assertIn("build_item_not_ours", names(sr.track_checks(t)))
        t = track()
        t["plan"]["pages"][0]["who_does"] = "needs_approval"                             # there is no site to build on
        self.assertIn("build_item_not_ours", names(sr.track_checks(t)))

    def test_a_site_promised_to_a_client_whose_package_does_not_cover_one(self):
        t = track()
        t["strategy"]["first_three_months"].append({"order": 3, "what": "build the launch set", "covered_by": "website"})
        got = names(sr.track_checks(t))
        self.assertIn("site_outside_package", got)
        self.assertIn("outside_package_as_included", got)
        t = track()
        t["plan"]["site_service"] = {"covered": True}
        self.assertIn("site_outside_package", names(sr.track_checks(t)))

    def test_local_intent_found_and_not_reported(self):
        t = track()
        t["local"] = {"local_intent": False}
        self.assertIn("local_not_reported", names(sr.track_checks(t)))
        t = track()
        t["plan"]["items"] = [i for i in t["plan"]["items"] if i["action"] != "business_profile"]
        self.assertIn("local_not_reported", names(sr.track_checks(t)))

    def test_a_field_picture_line_without_evidence(self):
        t = track()
        t["field_picture"]["lines"].append({"question": "decide", "text": "everybody shows prices", "basis": "uri_reading", "evidence": []})
        self.assertIn("field_line_without_evidence", names(sr.track_checks(t)))

    def test_a_price_stated_by_uri(self):
        t = track()
        t["strategy"]["tracks"][0]["takes"] = "the launch set, 1,900 ₪ a month"
        self.assertIn("price_stated", names(sr.track_checks(t)))
        t = track()
        t["field_picture"]["lines"][0]["text"] = "אתר כזה עולה 4000 שקלים"
        self.assertIn("price_stated", names(sr.track_checks(t)))
        self.assertNotIn("price_stated", names(sr.track_checks(track())))                 # the owner's own price quote is not Uri's word
        t = track()
        searched = "עוגות עד 100 שקלים"                                                   # what people type is not a price of ours
        t["topics"].append(topic(searched, 50))
        t["plan"]["items"].append({"what": f'build the service page for "{searched}"', "action": "new_page", "who_does": "cannot"})
        self.assertNotIn("price_stated", names(sr.track_checks(t)))

    def test_the_signature_is_asked_only_after_the_checks_and_a_failed_review_blocks(self):
        asked = []
        saved, sr._sign_work = sr._sign_work, lambda kind, cid, work: asked.append(kind) or {"sign": True, "reasons": []}
        saved_alert, sr._alert = sr._alert, lambda text: asked.append("alert")
        try:
            self.assertTrue(sr.review_track(1, track())["passed"])
            bad = track()
            bad["local"] = {}
            self.assertFalse(sr.review_track(1, bad, alert=False)["passed"])
            self.assertEqual(asked, ["new_site_plan"])                                   # no signature for failed work, no alert in the dry run
        finally:
            sr._sign_work, sr._alert = saved, saved_alert


class TheRun(unittest.TestCase):
    """The owner's dry run, end to end, with every outside call in the test's hands."""

    def setUp(self):
        self.store, self.owed, self.paid = {}, [], []
        volumes = {BIG: 2400, BDAY: 700, HAIFA: 40, f"{BIG} חיפה": 90}

        def ask(system, payload, cid, max_tokens):
            if system is nw.CHARACTERIZATION_SYSTEM:
                return self.character
            if system is nw.AUDIENCE_SYSTEM:
                return {"picture": "עסק לעוגות", "audiences": [{"key": "moms", "who": "אמהות", "why": "מזמינות", "stated_line": 1}]}
            if system is sm.DEMAND_SYSTEM:
                return {"audiences": [{"key": "moms", "seeds": [BDAY, BIG]}]}
            if system is sm.TOPICS_SYSTEM:
                return {"topics": [{"topic": BIG, "intent": "buy", "audience": "moms", "fit": "high", "phrases": [BIG]},
                                   {"topic": BDAY, "intent": "buy", "audience": "moms", "fit": "high", "phrases": [BDAY]},
                                   {"topic": HAIFA, "intent": "buy", "audience": "moms", "fit": "high", "phrases": [HAIFA, f"{BIG} חיפה"]}]}
            if system is nw.FIELD_SYSTEM:
                return {"lines": [{"question": "search_by", "text": "מחפשים לפי אירוע", "basis": "reading", "evidence": [BDAY]},
                                  {"question": "decide", "text": "בלי ראיה", "basis": "reading", "evidence": []}]}
            raise AssertionError("an unexpected thinking call")

        def page(phrase, lang, cid):
            self.paid.append(phrase)
            if phrase == NAME:
                return {"rows": [organic(1, "instagram.com", NAME), {"type": "knowledge_graph", "title": NAME}], "cost": 0.004}
            return {"rows": results(local="חיפה" in phrase), "cost": 0.004}

        def crawl(domain, cid, max_pages, task_id=""):
            self.crawl_cap = max_pages
            return {"finished": True, "id": "t1", "cost": 0.0075, "pages": [
                {"url": f"https://{domain}/", "status_code": 200, "title": "בית"},
                {"url": f"https://{domain}/category/birthday/", "status_code": 200, "title": f"{BDAY} | חנות"}]}

        self.character = RAW_CHARACTER
        self.saved = (nw.stored, nw._store, sm._business_inputs, sm._ask, sm._ideas, seo_audit._volumes, nw._live_page, nw._link_counts, nw._crawl,
                      nw._package, nw._named_competitors, nw._owed, sr._sign_work, sr._alert)
        nw.stored = lambda cid, as_new=False: dict(self.store.get(nw._key(cid, as_new)) or {})
        nw._store = lambda cid, value, as_new=False: self.store.__setitem__(nw._key(cid, as_new), value)
        sm._business_inputs = lambda cid: inputs()
        sm._ask = ask
        sm._ideas = lambda cid, chunk: {"state": "answered", "ideas": [{"keyword": k, "monthly_searches": volumes[k]} for k in chunk if k in volumes]}
        seo_audit._volumes = lambda cid, lang, words: ({seo_audit._norm(w): {"volume": volumes[w], "monthly": []} for w in words if w in volumes},
                                                       "measured", "", "keyword_planner", {})
        nw._live_page = page
        nw._link_counts = lambda domains, cid: {d: {"referring_domains": 9, "backlinks": 30} for d in domains}
        nw._crawl = crawl
        nw._package = lambda cid: {"readable": True, "source": "checkout", "effective": ["seo"], "gates": {"organic": True},
                                   "options": [{"key": "organic", "on": True}, {"key": "website", "on": False}]}
        nw._named_competitors = lambda cid: COMPETITORS
        nw._owed = lambda cid, missing, opens=True: self.owed.append(missing if opens else ("later", missing)) or {"recorded": True}
        sr._sign_work = lambda kind, cid, work: {"sign": True, "reasons": []}
        sr._alert = lambda text: self.owed.append("ALERT")

    def tearDown(self):
        (nw.stored, nw._store, sm._business_inputs, sm._ask, sm._ideas, seo_audit._volumes, nw._live_page, nw._link_counts, nw._crawl,
         nw._package, nw._named_competitors, nw._owed, sr._sign_work, sr._alert) = self.saved

    def test_the_dry_run_goes_through_every_stage_and_stays_apart(self):
        out = nw.run_track(27, "he", as_new=True)
        self.assertEqual(out["status"], "ready", out.get("review"))
        self.assertEqual(list(self.store), ["seo_newsite_dry:27"])                       # the real track and the real research are untouched
        self.assertEqual(out["state"]["state"], "A")
        self.assertIn("store", out["ignored_in_dry_run"])
        self.assertEqual(out["business_type"]["type"], nw.ONLINE_STORE)                  # the dry run ignores the site, never the business
        self.assertNotIn("missing_from_owner", out)
        self.assertEqual(out["audiences"][0]["status"], "stated_by_owner")
        self.assertEqual(out["demand_by_area"]["חיפה"]["state"], "measured")
        self.assertEqual(out["demand_by_area"]["קריות"]["state"], "not_measured")        # not measured is never zero
        self.assertEqual(self.paid[0], NAME)                                             # one brand-name read, then one page a topic
        self.assertEqual(len(self.paid), 1 + len(out["topics"]))
        self.assertEqual(self.crawl_cap, nw.COMPETITOR_CRAWL_PAGES)
        self.assertEqual([c["domain"] for c in out["competitors"]], ["cakes-a.co.il", "cakes-b.co.il", "cakes-c.co.il"])
        self.assertIn(HAIFA, [g["topic"] for g in out["gaps"]["gaps"]])
        self.assertTrue(out["local"]["local_intent"] and out["local"]["business_profile"]["seen"])
        self.assertTrue(all(l["evidence"] for l in out["field_picture"]["lines"]))
        self.assertEqual(out["plan"]["site_service"]["mark"], "requires a site service")
        self.assertEqual(self.owed, [])                                                  # nothing recorded, nobody alerted
        self.assertFalse(sr.position_without_site(out))

    def test_a_run_asked_to_buy_nothing_sends_no_paid_read(self):
        crawled = []
        nw._crawl = lambda *a, **k: crawled.append(a) or {"finished": True, "pages": []}
        nw._link_counts = lambda domains, cid: crawled.append(domains) or {}
        out = nw.run_track(27, "he", as_new=True, paid=False)
        self.assertEqual((self.paid, crawled), ([], []))
        self.assertFalse(out["paid_reads"])
        self.assertEqual(out["presence"]["brand_read"]["why"], nw.NOT_BOUGHT)
        self.assertTrue(all(a["state"] == "not_measured" for a in out["arena"].values()))
        self.assertEqual(out["gaps"]["state"], "not_measured")
        self.assertTrue(out["plan"]["pages"])                                            # the page map still stands on the measured volumes
        self.assertTrue(all(p["entry_difficulty"] == "not_measured" for p in out["plan"]["pages"]))
        self.assertNotIn("top_30", {g["kind"] for g in out["goals"]["goals_3_months"]})  # no ranking goal on an arena nobody read
        self.assertIn("seo_newsite.run(client_id, paid=False)", _src("core", "seo_cycle.py"))

    def test_the_proposal_holds_no_position_and_no_forecast_and_is_never_the_clients_in_a_dry_run(self):
        out = nw.run_track(27, "he", as_new=True)
        self.assertEqual(organic_report.proposal_view(27, out, load=False), {"available": False, "reason": "dry_run"})
        seen = organic_report.proposal_view(27, out, load=False, include_unsigned=True)
        page = seen["page"]
        self.assertEqual([h["key"] for h in page["headline"]], ["monthly_searches", "topics", "comparable_competitors", "winnable_openings"])
        self.assertEqual(page["headline"][0]["value"], sum(t["volume"] for t in out["topics"]))
        self.assertEqual(page["part_b"], ["field", "audiences", "players", "site", "strategy", "aims", "tracks"])
        self.assertEqual(page["part_a"], ["market", "players", "presence"])
        for key in ("standing", "forecast", "above"):
            self.assertNotIn(key, page)
        self.assertTrue(page["site"]["requires_site_service"])
        import re
        text = re.sub(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?", "", repr(page))   # a time stamp is not a budget (the cause of the flaky check in test_seo_audit)
        self.assertNotIn("internal", text)
        self.assertNotIn("2000", text)                                                   # the budget stated at intake never reaches a client view
        real = {**out, "dry_run": False}
        self.assertTrue(organic_report.proposal_view(27, real, load=False)["available"])
        self.assertEqual(organic_report.proposal_view(27, {**real, "status": "held_by_review"}, load=False)["reason"], "not_signed")

    def test_the_gate_stops_the_research_and_the_manager_owes_the_characterization(self):
        self.character = {"fields": {"what_is_sold": RAW_CHARACTER["fields"]["what_is_sold"]}}
        dry = nw.run_track(27, "he", as_new=True)
        self.assertEqual(dry["status"], "waiting_for_characterization")
        self.assertEqual((self.owed, self.paid), ([], []))                               # the dry run records nothing and reads nothing
        self.assertNotIn("topics", dry)
        nw._package_new_site_saved, nw._package_new_site = nw._package_new_site, lambda cid: True
        saved = nw._accounts, nw._audit_value
        nw._accounts, nw._audit_value = (lambda cid: []), (lambda cid: {})
        try:
            real = nw.run_track(27, "he")
        finally:
            nw._accounts, nw._audit_value = saved
            nw._package_new_site = nw._package_new_site_saved
        self.assertEqual((real["state"]["state"], real["status"]), ("A", "waiting_for_characterization"))
        self.assertEqual(self.owed, [["to_whom", "area_served", "price_range", "different"]])   # opens=True: the manager goes to the client
        self.assertEqual(real["gate"]["missing"], ["to_whom", "area_served"])

    def test_the_research_runs_without_the_helpful_things_and_lists_them(self):
        self.character = {"fields": {k: v for k, v in RAW_CHARACTER["fields"].items() if k in nw.REQUIRED}, "areas": ["חיפה", "קריות"]}
        nw._named_competitors = lambda cid: []
        dry = nw.run_track(27, "he", as_new=True)
        self.assertEqual(dry["status"], "ready", dry.get("review"))
        self.assertEqual(dry["gate"], {"passed": True, "missing": [], "missing_helpful": ["price_range", "different", "competitors_named"]})
        owner = dry["missing_from_owner"]
        self.assertEqual(owner["fields"], ["price_range", "different", "competitors_named"])
        self.assertEqual(sorted(owner["effect"]), sorted(owner["fields"]))
        self.assertFalse(owner["owed"]["recorded"])                                      # a dry run asks nobody
        self.assertEqual([c["domain"] for c in dry["competitors"]], ["cakes-a.co.il", "cakes-b.co.il", "cakes-c.co.il"])   # found by Uri in the arena
        self.assertIn("the owner named none", dry["competitors_basis"])
        self.assertEqual(self.owed, [])
        saved = nw._accounts, nw._audit_value, nw._package_new_site
        nw._accounts, nw._audit_value, nw._package_new_site = (lambda cid: []), (lambda cid: {}), (lambda cid: True)
        try:
            real = nw.run_track(27, "he")
        finally:
            nw._accounts, nw._audit_value, nw._package_new_site = saved
        self.assertEqual(real["status"], "ready", real.get("review"))
        self.assertEqual(self.owed, [("later", ["price_range", "different", "competitors_named"])])   # asked later, not blocking, nothing opened

    def test_a_site_the_system_knows_stays_on_the_existing_method(self):
        saved = nw._accounts, nw._detect, nw._audit_value, sm.stored
        nw._accounts = lambda cid: [{"platform": "wordpress", "status": "active", "account_id": "https://shop.co.il"}]
        nw._detect = lambda url: {"reachable": True, "is_wordpress": True}
        nw._audit_value = lambda cid: {}
        try:
            out = nw.run_track(27, "he")
            self.assertEqual((out["state"]["state"], out["status"]), ("B", "existing_method"))
            self.assertNotIn("plan", out)
            nw._accounts = lambda cid: []
            self.store["seo_newsite:27"]["site_answer"] = {"has_site": True, "address": "https://shop.wix.example", "by": "chat"}
            sm.stored = lambda cid: {"review": {"passed": True}, "built_at": AT, "topics": [topic(BIG, 2400)], "demand": {"rows": [{"phrase": BIG, "volume": 2400}]},
                                     "strategy": {"map": [{"topic": BIG, "lead": BIG, "volume": 2400, "priority": 5,
                                                           "page": {"action": "new_page", "page_type": "category"}}]}}
            nw._detect = lambda url: {"reachable": True, "is_wordpress": False}
            out = nw.run_track(27, "he")
            self.assertEqual((out["state"]["state"], out["status"]), ("C", "instructions"))
            doc = out["instructions"]
            self.assertEqual({p["who_does"] for p in doc["pages"]}, {"site_maintainer"})  # nothing is marked ours
            self.assertEqual(doc["pages"][0]["phrases"], [{"phrase": BIG, "volume": 2400}])
            self.assertIn("account manager", doc["offer"])
        finally:
            nw._accounts, nw._detect, nw._audit_value, sm.stored = saved

    def test_the_page_map_is_a_builders_input_only_when_signed_and_real(self):
        out = nw.run_track(27, "he", as_new=True)
        self.assertEqual(nw.build_input(27), {})                                         # a dry run is nobody's input
        self.store["seo_newsite:27"] = {**out, "dry_run": False}
        self.assertEqual(len(nw.build_input(27)["pages"]), len(out["plan"]["pages"]))
        self.assertIn(BDAY, nw.page_brief(27, BDAY))
        self.assertEqual(nw.page_brief(27, "דף על משהו אחר לגמרי"), "")
        self.store["seo_newsite:27"]["status"] = "held_by_review"
        self.assertEqual(nw.build_input(27), {})
        self.assertIn("_goal_with_seo_plan(client_id, goal, title)", _src("agents", "landing_page_agent.py"))

    def test_a_second_run_in_flight_is_refused(self):
        saved, nw._hand_over = nw._hand_over, lambda cid, run_id, as_new: None
        try:
            first = nw.run(27, "he", as_new=True)
            self.assertTrue(first["started"])
            self.assertEqual(nw.run(27, "he", as_new=True)["code"], "run_in_flight")
            self.assertTrue(nw.work(27, first["run"]["id"], True)["ran"])
            self.assertEqual(self.store["seo_newsite_dry:27"]["run"]["state"], "done")
            self.assertEqual(nw.work(27, first["run"]["id"], True)["code"], "not_this_run")
        finally:
            nw._hand_over = saved


class TheWiring(unittest.TestCase):
    def test_the_track_publishes_nothing_and_says_nothing(self):
        source = _src("core", "seo_newsite.py")
        for call in ("publish_content(", "update_content(", "log_communication(", "provision_site(", "create_page(", "agent_actions.propose"):
            self.assertNotIn(call, source, call)
        self.assertEqual(source.count("dfs.live_positions("), 1)                         # every results page goes through ONE protected read
        self.assertIn("seo_audit.suspect_reason(rows, phrase)", source)

    def test_the_prefixes_the_routes_and_the_script(self):
        for name in ("client_deletion.py", "deletion_guard.py", "admin_service.py"):
            for prefix in ("seo_newsite:", "seo_newsite_dry:", "seo_cycle:"):
                self.assertIn(prefix, _src("core", name), (name, prefix))
        server, script = _src("core", "api_server.py"), _src("scripts", "seo_research.sh")
        for route in ("/api/admin/seo-newsite/{client_id}", "/api/admin/seo-newsite/{client_id}/run", "/api/admin/seo-newsite/{client_id}/work",
                      "/api/admin/seo-newsite/{client_id}/status"):
            self.assertIn(f'"{route}", dependencies=_admin_only)', server)
        self.assertIn("run [as_new]", script)
        self.assertIn('"$NURL/run?as_new=true&paid=$PAID"', script)
        self.assertIn('[ "${4:-}" = "free" ] && PAID="false"', script)
        self.assertIn("load_admin_key", script)
        self.assertNotIn("echo \"$AK\"", script)

    def test_the_method_document_holds_the_track(self):
        doc = _src("docs", "SEO-METHOD.md")
        for title in ("## The four starting points", "## The three-month cycle", "## How Uri answers a client with no site",
                      "## Design, not built: the Google Business Profile", "https://developers.google.com/my-business/content/prereqs"):
            self.assertIn(title, doc)


if __name__ == "__main__":
    unittest.main()
