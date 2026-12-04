"""How Uri works: the understanding layers and the reviewer (docs/SEO-METHOD.md, core/seo_method, core/seo_review).

    python tests/test_seo_method.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import seo_audit, seo_method as sm, seo_review as sr        # noqa: E402

AT = "2026-12-05T10:00:00+00:00"


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def row(phrase, volume):
    return {"phrase": phrase, "volume": volume, "state": "measured", "source": "keyword_planner", "at": AT, "at_israel": ""}


HOSTS = {"main": "shop.co.il", "own": ["shop.co.il", "shop-abc.instawp.xyz"], "rows": []}


def research(**change):
    """A small, sound research: one topic the site ranks 5th for, one new."""
    rows = [row("מתנות לחג", 900), row("מתנה לגבר", 400)]
    topics = sm.clean_topics({"topics": [{"topic": "מתנות לחג", "intent": "buy", "audience": "gifts", "fit": "high", "phrases": ["מתנות לחג"]},
                                         {"topic": "מתנה לגבר", "intent": "buy", "audience": "gifts", "fit": "medium", "phrases": ["מתנה לגבר"]}]},
                             rows, [{"key": "gifts", "rank": 1}])
    audit = {"domain": "shop.co.il", "positions": [
        {"phrase": "מתנות לחג", "state": "ranking", "position": 5, "url": "https://shop.co.il/product-category/gifts/", "at": AT,
         "page_one": [{"position": 1, "domain": "big.co.il", "title": "מתנות לחג | ביג"}, {"position": 2, "domain": "zap.co.il", "title": "זאפ"},
                      {"position": 3, "domain": "youtube.com", "title": "סרטון"}, {"position": 5, "domain": "shop.co.il", "title": "מתנות"}]}]}
    caps = sm.capabilities("wordpress")
    arena = {t["topic"]: sm.read_arena(t, audit, HOSTS) for t in topics}
    out = {"domain": "shop.co.il", "hosts": HOSTS, "capabilities": caps, "demand": {"rows": rows, "dropped": []}, "topics": topics, "arena": arena,
           "inventory": {"pages": [], "cannibalisation": []},
           "strategy": sm.build_strategy(topics, arena, {"pages": []}, audit, caps, [{"key": "gifts", "rank": 1}])}
    out.update(change)
    return out, audit


class TheAsset(unittest.TestCase):
    def test_page_roles_from_the_address(self):
        for url, role in (("https://a.co.il/", "home"), ("https://a.co.il/product/blue-mug/", "product"),
                          ("https://a.co.il/product-category/mugs/", "category"), ("https://a.co.il/blog/how-to/", "article"),
                          ("https://a.co.il/contact/", "info"), ("https://a.co.il/2026/03/gift-ideas/", "article")):
            self.assertEqual(sm.page_role(url), role, url)

    def test_inventory_lists_indexable_pages_and_two_pages_on_one_topic(self):
        inv = sm.build_inventory([{"url": "https://a.co.il/", "status_code": 200},
                                  {"url": "https://a.co.il/product/blue-mug/", "status_code": 200, "title": "ספל כחול | חנות"},
                                  {"url": "https://a.co.il/blog/blue-mugs/", "status_code": 200, "title": "ספלים כחולים"},
                                  {"url": "https://a.co.il/old/", "status_code": 404}])
        self.assertEqual(len(inv["pages"]), 3)                                   # the broken page is not indexable
        self.assertEqual(inv["by_role"], {"home": 1, "product": 1, "article": 1})
        self.assertEqual(len(inv["cannibalisation"]), 1)                         # singular and plural: the same topic
        self.assertEqual({p["role"] for p in inv["cannibalisation"][0]["pages"]}, {"product", "article"})
        self.assertEqual(inv["pages"][1]["topic_from"], "title")

    def test_all_hosts_with_redirects_and_canonicals(self):
        def visit(url):
            if "instawp" in url:
                return 200, "https://shop.co.il/", '<link rel="canonical" href="https://shop.co.il/">'
            if "blog." in url:
                raise TimeoutError()
            return 200, url, ""
        saved, sm._fetch_host = sm._fetch_host, visit
        try:
            hosts = sm.read_hosts("www.shop.co.il", ["https://shop-abc.instawp.xyz"], ["https://blog.shop.co.il/a", "https://other.com/x"])
        finally:
            sm._fetch_host = saved
        kinds = {r["host"]: r for r in hosts["rows"]}
        self.assertEqual(kinds["shop.co.il"]["kind"], "main")
        self.assertEqual((kinds["shop-abc.instawp.xyz"]["kind"], kinds["shop-abc.instawp.xyz"]["redirects_to"],
                          kinds["shop-abc.instawp.xyz"]["canonical_host"]), ("platform_or_staging", "shop.co.il", "shop.co.il"))
        self.assertEqual(kinds["blog.shop.co.il"]["state"], "not_measured")      # could not be visited: listed, said
        self.assertNotIn("other.com", kinds)                                     # a link out is not the client's host
        self.assertTrue(sm.is_own("shop-abc.instawp.xyz", hosts) and sm.is_own("blog.shop.co.il", hosts))
        self.assertFalse(sm.is_own("big.co.il", hosts))

    def test_what_the_system_can_change_is_one_table_and_unknown_means_nothing(self):
        caps = sm.capabilities("wordpress")
        self.assertEqual(set(caps["changes"]), {"titles", "meta_descriptions", "headings", "page_content", "new_pages", "schema_markup",
                                                "redirects", "canonical_tags", "internal_links", "sitemap", "image_attributes"})
        self.assertFalse(caps["changes"]["redirects"]["can"])
        self.assertEqual(sm.who_does("fix_cannibalisation", caps), "cannot")
        self.assertEqual(sm.who_does("new_page", caps), "needs_approval")        # nothing on a client's site without approval
        self.assertTrue(all(c["can"] is False for c in sm.capabilities("wix")["changes"].values()))
        # every write path the table names exists in the code
        site = _src("agents", "website_agent.py")
        for name in ("def update_content(", "def publish_content(", "def update_alt_text("):
            self.assertIn(name, site)


class TheBusiness(unittest.TestCase):
    def test_order_aggregates_carry_no_person(self):
        facts = sm.store_facts([{"date": "2026-09-20T10:00:00", "total": "200", "items": [{"name": "ספל", "quantity": 2, "total": "200"}]},
                                {"date": "2026-09-20T11:00:00", "total": "90", "items": [{"name": "ספל", "quantity": 1, "total": "90"}]},
                                {"date": "2026-09-20T12:00:00", "total": "50", "items": [{"name": "מחזיק", "quantity": 1, "total": "50"}]},
                                {"date": "2026-06-01T12:00:00", "total": "50", "items": [{"name": "מחזיק", "quantity": 1, "total": "50"}]}])
        self.assertEqual(facts["top_products"][0], {"name": "ספל", "units": 3, "revenue": 290.0})
        self.assertEqual(facts["orders_by_month"], {"2026-06": 1, "2026-09": 3})
        self.assertEqual(facts["peak_days"], [{"date": "2026-09-20", "orders": 3}])
        text = _src("core", "seo_method.py").split("def store():", 1)[1].split("def knowledge():", 1)[0]
        self.assertIn('fields = "id,date_created,total,status,line_items"', text)
        for personal in ("billing", "shipping", "email", "phone", "customer"):
            self.assertNotIn(personal, text.replace("# never a name, an address, a phone or an e-mail", ""))

    def test_an_audience_without_evidence_is_not_a_hypothesis(self):
        got = sm.clean_audiences({"audiences": [{"key": "Gift Buyers", "who": "קונים מתנה", "why": "לחג", "evidence": "3 הזמנות ב-20/9", "strength": "strong"},
                                                {"key": "fans", "who": "אוהדים", "why": "x", "evidence": ""}]})
        self.assertEqual([(a["key"], a["rank"], a["status"]) for a in got], [("gift_buyers", 1, "hypothesis")])

    def test_nothing_is_written_for_one_client(self):
        for name in ("seo_method.py", "seo_review.py"):
            text = _src("core", name)
            self.assertNotRegex(text, r"client[_ ]?27|== 27\b")


class TheDemand(unittest.TestCase):
    def test_close_variants_sharing_a_volume_are_one_row(self):
        rows = sm.merge_variants([row("מתנות לחג", 900), row("מתנה לחג", 900), row("מתנות לחג", 500), row("חג מתנות", 900), row("מתנות לגבר", 900)])
        self.assertEqual([(r["phrase"], r["volume"], r.get("variants")) for r in rows],
                         [("מתנות לחג", 900, ["מתנה לחג"]), ("מתנות לחג", 500, None), ("חג מתנות", 900, None), ("מתנות לגבר", 900, None)])
        self.assertEqual(sm.variant_key("המתנות לחג"), sm.variant_key("מתנה לחג"))      # the article and the plural are one shape

    def test_unmeasured_candidates_are_dropped_and_listed(self):
        saved = sm._ideas, seo_audit._volumes
        sm._ideas = lambda cid, seeds: {"state": "answered", "ideas": [
            {"keyword": "מתנות לחג", "monthly_searches": 900}, {"keyword": "מתנה מיוחדת", "monthly_searches": None}]}
        seo_audit._volumes = lambda cid, lang, words: ({"מתנות לחג": {"volume": 900, "monthly": [{"year": 2026, "month": 9, "searches": 2400}],
                                                                       "low_bid": 0.4, "high_bid": 1.9}}, "measured", "", "keyword_planner", {})
        try:
            demand = sm.measure_demand(1, "he", ["מתנות לחג", "זרע שלא נמדד"])
        finally:
            sm._ideas, seo_audit._volumes = saved
        self.assertEqual([(r["phrase"], r["volume"], r["low_bid"], len(r["monthly"])) for r in demand["rows"]], [("מתנות לחג", 900, 0.4, 1)])
        self.assertEqual(sorted(d["phrase"] for d in demand["dropped"]), ["זרע שלא נמדד", "מתנה מיוחדת"])
        self.assertTrue(all(r["source"] == "keyword_planner" and r["at"] for r in demand["rows"]))

    def test_topics_hold_only_measured_phrases_each_once(self):
        rows = [row("א ב", 100), row("ג ד", 50), row("ה ו", 10)]
        topics = sm.clean_topics({"topics": [{"topic": "T", "intent": "buy", "audience": "zz", "fit": "high", "phrases": ["א ב", "לא נמדד", "ג ד"]},
                                             {"topic": "U", "intent": "weird", "phrases": ["א ב"]}]}, rows, [{"key": "a"}])
        self.assertEqual([(t["topic"], t["phrases"], t["lead"], t["volume"], t["intent"], t["audience"]) for t in topics],
                         [("T", ["א ב", "ג ד"], "א ב", 150, "buy", ""), ("ה ו", ["ה ו"], "ה ו", 10, "learn", "")])


class TheArenaAndTheStrategy(unittest.TestCase):
    def test_the_stored_page_is_read_platforms_apart_subdomains_merged_own_hosts_out(self):
        topic = {"topic": "t", "phrases": ["מתנות לחג"], "lead": "מתנות לחג", "intent": "buy"}
        audit = {"positions": [{"phrase": "מתנות לחג", "state": "not_ranking", "at": AT, "page_one": [
            {"position": 1, "domain": "blog.big.co.il", "title": "מתנות לחג 2026 - ביג"}, {"position": 2, "domain": "big.co.il", "title": "x"},
            {"position": 3, "domain": "zap.co.il", "title": "z"}, {"position": 4, "domain": "youtube.com", "title": "v"},
            {"position": 5, "domain": "shop-abc.instawp.xyz", "title": "own"}],
            "serp": {"types": {"organic": 9, "video": 2}, "urls": {"1": "https://blog.big.co.il/blog/gifts/"}}}],
            "backlinks": {"ranking_above": [{"domain": "big.co.il", "linking_sites": sm.fig("measured", 300, "links", AT)}]}}
        arena = sm.read_arena(topic, audit, HOSTS)
        self.assertEqual(arena["result_kinds"], {"site": 2, "marketplace": 1, "video": 1})
        self.assertEqual([c["domain"] for c in arena["comparable"]], ["big.co.il"])                # the subdomain is the same site
        self.assertEqual({p["domain"] for p in arena["platforms"]}, {"zap.co.il", "youtube.com"})
        self.assertEqual(arena["comparable"][0]["page_type"], "article")
        self.assertEqual(arena["comparable"][0]["link_strength"]["value"], 300)
        self.assertEqual(arena["comparable"][0]["content_depth"], "not_measured")
        self.assertEqual(arena["other_features"], {"video": 2})
        self.assertTrue(1 <= arena["difficulty"]["score"] <= 5 and arena["difficulty"]["reasons"])
        self.assertEqual(arena["winning_page_type"], "article")

    def test_a_topic_the_audit_did_not_read_is_not_measured(self):
        arena = sm.read_arena({"topic": "t", "phrases": ["אחר"], "lead": "אחר", "intent": "buy"}, {"positions": []}, HOSTS)
        self.assertEqual((arena["state"], arena["needs_phrase"]), ("not_measured", "אחר"))

    def test_one_topic_one_page_three_groups_and_who_does_each_action(self):
        value, _ = research()
        by = {r["topic"]: r for r in value["strategy"]["map"]}
        self.assertEqual((by["מתנות לחג"]["group"], by["מתנות לחג"]["page"]["action"], by["מתנות לחג"]["page"]["url"]),
                         ("quick_wins", "strengthen_page", "https://shop.co.il/product-category/gifts/"))
        self.assertEqual((by["מתנה לגבר"]["group"], by["מתנה לגבר"]["page"]["action"], by["מתנה לגבר"]["position"]),
                         ("new_territory", "new_page", "not_measured"))
        self.assertTrue(all(step["who_does"] in ("system", "needs_approval", "cannot") for step in value["strategy"]["plan_90_days"]))
        self.assertGreater(by["מתנות לחג"]["priority"], by["מתנה לגבר"]["priority"])

    def test_the_goals_and_the_buffer_are_internal_only(self):
        value, _ = research()
        internal = value["strategy"]["internal"]
        self.assertEqual((internal["for"], internal["buffer"]), ("owner_only", 0.15))
        self.assertEqual(internal["goals_3_months"][0]["from"], 5)
        for name in ("seo_audit.py", "seo_report.py", "google_page.py"):       # no client view reads the research
            self.assertNotIn("seo_method.stored", _src("core", name))
            self.assertNotIn("goals_3_months", _src("core", name))


class TheOneQuestion(unittest.TestCase):
    def setUp(self):
        self.value = {"status": "ready", "audiences": [{"key": "gifts", "who": "קונים מתנה", "why": "לחג", "evidence": "e", "rank": 1, "status": "hypothesis"},
                                                        {"key": "fans", "who": "אוהדים", "why": "y", "evidence": "e", "rank": 2, "status": "hypothesis"}],
                      "topics": [{"audience": "gifts", "volume": 900}]}
        self.saved = sm.stored, sm._store
        sm.stored, sm._store = (lambda cid: self.value), (lambda cid, value: None)

    def tearDown(self):
        sm.stored, sm._store = self.saved

    def test_one_question_in_ranked_order_with_the_numbers(self):
        asked = sm.audiences_question(1, "he")
        self.assertEqual([(a["key"], a["monthly_searches"]) for a in asked["audiences"]], [("gifts", 900), ("fans", None)])
        self.assertTrue(asked["question"].endswith("?"))
        self.assertEqual(set(sm.QUESTION), {"he", "en", "fr", "ar", "ru"})
        self.value["status"] = "held_by_review"
        self.assertEqual(sm.audiences_question(1, "he"), {})                    # nothing unreviewed is asked about

    def test_only_what_the_client_confirmed_reaches_the_other_agents(self):
        self.assertEqual(sm.confirmed_audiences(1), [])                         # a hypothesis never crosses
        self.assertEqual(sm.confirm_audiences(1, ["gifts"], ["fans"])["confirmed"], ["gifts"])
        self.assertEqual(sm.confirmed_audiences(1), [{"who": "קונים מתנה", "why": "לחג"}])
        self.assertIn('"confirmed_audiences": _attempt(lambda: _audiences(client_id), [])', _src("core", "client_knowledge.py"))


class TheReviewer(unittest.TestCase):
    """Each failure the owner named, caught by name."""

    def kinds(self, value, audit):
        return {r["check"] for r in sr.checks(value, audit)}

    def test_sound_work_passes_the_checks(self):
        value, audit = research()
        self.assertEqual(sr.checks(value, audit), [])

    def test_a_measurement_that_contradicts_an_earlier_one(self):
        value, audit = research()
        value["strategy"]["map"][0]["position"] = 2
        self.assertIn("contradiction", self.kinds(value, audit))
        value, audit = research()
        next(r for r in value["strategy"]["map"] if r["group"] == "new_territory")["group"] = "defend"
        self.assertIn("contradiction", self.kinds(value, audit))

    def test_the_clients_own_host_listed_as_a_competitor(self):
        value, audit = research()
        audit["page_one"] = {"actual": [{"domain": "shop-abc.instawp.xyz"}]}
        self.assertIn("own_host", self.kinds(value, audit))

    def test_a_platform_presented_as_a_competitor(self):
        value, audit = research()
        audit["backlinks"] = {"ranking_above": [{"domain": "youtube.com"}]}
        self.assertIn("platform", self.kinds(value, audit))
        value, audit = research()
        audit["page_one"] = {"actual": [{"domain": "zap.co.il"}]}
        self.assertIn("platform", self.kinds(value, audit))

    def test_a_phrase_with_no_volume(self):
        value, audit = research()
        value["topics"][0]["phrases"].append("ביטוי בלי נפח")
        self.assertIn("no_volume", self.kinds(value, audit))

    def test_duplicate_variants(self):
        value, audit = research()
        value["demand"]["rows"].append(row("מתנה לחג", 900))
        self.assertIn("duplicate_variant", self.kinds(value, audit))

    def test_a_recommendation_the_system_cannot_execute_on_this_site(self):
        value, audit = research()
        value["strategy"]["plan_90_days"].append({"action": "fix_cannibalisation", "what": "redirect the old page", "who_does": "system"})
        self.assertIn("cannot_execute", self.kinds(value, audit))
        value, audit = research(capabilities=sm.capabilities("wix"))             # a site we cannot write to at all
        self.assertIn("cannot_execute", self.kinds(value, audit))

    def test_a_figure_without_source_and_israel_time(self):
        value, audit = research()
        value["demand"]["rows"][0].pop("source")
        self.assertIn("unsourced", self.kinds(value, audit))
        value, audit = research()
        audit["backlinks"] = {"own": {"linking_sites": {"state": "measured", "value": 12, "source": "links", "at": AT}}}   # no at_israel
        self.assertIn("unsourced", self.kinds(value, audit))

    def test_a_failed_review_blocks_and_alerts_and_the_signature_is_a_second_call(self):
        alerts, asked = [], []
        saved = sr._alert, sr._sign_off
        sr._alert = alerts.append
        sr._sign_off = lambda kind, cid, research, audit: asked.append(kind) or {"sign": False, "reasons": ["topic X has the wrong page type"]}
        try:
            value, audit = research()
            refused = sr.review("strategy", 7, research=value, audit=audit)
            value["topics"][0]["phrases"].append("ביטוי בלי נפח")
            failed = sr.review("strategy", 7, research=value, audit=audit)
            sr._sign_off = lambda *a: (_ for _ in ()).throw(RuntimeError("down"))
            value, audit = research()
            unasked = sr.review("strategy", 7, research=value, audit=audit)
            sr._sign_off = lambda *a: {"sign": True, "reasons": []}
            passed = sr.review("strategy", 7, research=value, audit=audit)
        finally:
            sr._alert, sr._sign_off = saved
        self.assertEqual((refused["passed"], refused["reasons"][0]["check"]), (False, "signature"))
        self.assertEqual((failed["passed"], asked), (False, ["strategy"]))       # failed checks: the paid signature is not asked
        self.assertEqual((unasked["passed"], unasked["reasons"][0]["check"]), (False, "review_failed"))   # unreviewed = not released
        self.assertTrue(passed["passed"])
        self.assertEqual(len(alerts), 3)
        self.assertIn("client 7", alerts[0])
        self.assertIn("NOT released", alerts[0])

    def test_the_reviewer_is_its_own_agent_and_reads_the_method(self):
        text = _src("core", "seo_review.py")
        self.assertIn("docs", text.split("METHOD_PATH", 1)[1][:200])
        self.assertTrue(os.path.exists(sr.METHOD_PATH))
        self.assertNotIn("BUSINESS_SYSTEM", text)                               # none of the producer's prompts
        self.assertIn("You took NO part in producing", sr.SIGN_SYSTEM)

    def test_an_audit_that_is_not_signed_is_held_and_no_client_is_told(self):
        finish = _src("core", "seo_audit.py").split("def _finish(", 1)[1].split("\ndef ", 1)[0]
        gate, told = finish.index('if not audit["review"].get("passed")'), finish.index("_say(client_id")
        self.assertLess(gate, told)
        self.assertLess(finish.index("_store_held(client_id, audit)"), finish.index('_store(client_id, {"latest"'))
        self.assertIn("return audit", finish[gate:finish.index("try:", gate)])
        for name in ("client_deletion.py", "deletion_guard.py", "admin_service.py"):
            for prefix in ("seo_audit_held:", "seo_research:", "serp_compare:"):
                self.assertIn(prefix, _src("core", name), (name, prefix))

    def test_the_owner_routes_are_admin_only_and_buy_no_search_read(self):
        server = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/seo-research/{client_id}", dependencies=_admin_only)', server)
        self.assertIn('@app.post("/api/admin/seo-research/{client_id}/run", dependencies=_admin_only)', server)
        self.assertNotIn("dataforseo", _src("core", "seo_method.py").replace("docs/DATAFORSEO", ""))
        self.assertNotIn("log_communication", _src("core", "seo_method.py"))    # nothing is told to the client from here


if __name__ == "__main__":
    unittest.main(verbosity=1)
