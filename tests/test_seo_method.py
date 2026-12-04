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

    def test_what_the_owner_stated_outranks_what_uri_infers(self):
        brief = "audiences:\n- gift buyers are the highest-value audience [stated]\n- anime fans buy for themselves [inferred]\n- teens [observed]"
        stated = sm.stated_lines(brief)
        self.assertEqual(stated, ["gift buyers are the highest-value audience"])          # only a line marked [stated]
        raw = {"audiences": [{"key": "anime_fans", "who": "חובבי אנימה", "why": "x", "evidence": "40 הזמנות", "strength": "strong"},
                             {"key": "collectors", "who": "אספנים", "why": "x", "evidence": "12 הזמנות", "strength": "some"},
                             {"key": "football", "who": "אוהדים", "why": "x", "evidence": "3 הזמנות", "strength": "weak", "stated_line": 7},
                             {"key": "gift_buyers", "who": "קוני מתנות", "why": "x", "evidence": "", "strength": "weak", "stated_line": 1}]}
        got = sm.clean_audiences(raw, stated)
        self.assertEqual([(a["key"], a["rank"], a["status"]) for a in got],
                         [("gift_buyers", 1, "stated_by_owner"), ("anime_fans", 2, "hypothesis"), ("collectors", 3, "hypothesis"), ("football", 4, "hypothesis")])
        self.assertEqual((got[0]["shown_as"], got[0]["stated_text"], got[0]["evidence"]),
                         ("stated by the owner", "gift buyers are the highest-value audience", "gift buyers are the highest-value audience"))
        self.assertEqual(sr.stated_outranked({"audiences": got}), [])
        got[0]["rank"], got[1]["rank"] = 2, 1
        self.assertIn("gift_buyers", sr.stated_outranked({"audiences": got})[0])          # the reviewer refuses the old order
        self.assertIn("WHAT THE OWNER STATED OUTRANKS WHAT YOU INFER", sm.BUSINESS_SYSTEM)

    def test_the_picture_says_which_part_of_the_sales_was_seen(self):
        seen = sm.sales_seen({"orders": 61, "days_read": 365}, {"reported_count": 9, "reported_revenue": 4200.0, "days": 365, "channels": []})
        self.assertEqual((seen["site_orders"]["orders"], seen["reported_off_site"]["sales"], seen["visible_share"]), (61, 9, "unknown"))
        self.assertIn("not known", seen["line"])
        blind = sm.sales_seen(None, None)
        self.assertEqual((blind["site_orders"]["state"], blind["reported_off_site"]["state"]), ("not_measured", "not_measured"))
        self.assertIn("THE SITE'S ORDERS ARE NOT ALL THE SALES", sm.BUSINESS_SYSTEM)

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

    def demand(self, ideas, volumes, seeds, **more):
        """measure_demand with Keyword Planner in the test's hands. `ideas(seeds)` and `volumes(words)` are recorded."""
        self.idea_calls, self.volume_calls = [], []
        saved = sm._ideas, seo_audit._volumes
        sm._ideas = lambda cid, chunk: self.idea_calls.append(list(chunk)) or ideas(chunk)
        seo_audit._volumes = lambda cid, lang, words: self.volume_calls.append(list(words)) or volumes(words)
        try:
            return sm.measure_demand(1, "he", seeds, **more)
        finally:
            sm._ideas, seo_audit._volumes = saved

    def test_a_candidate_is_dropped_only_when_a_volume_was_measured_below_the_threshold(self):
        ideas = lambda chunk: {"state": "answered", "ideas": [{"keyword": "מתנות לחג", "monthly_searches": 900},
                                                               {"keyword": "מתנה מיוחדת", "monthly_searches": None}]}
        volumes = lambda words: ({"מתנות לחג": {"volume": 900, "monthly": [{"year": 2026, "month": 9, "searches": 2400}], "low_bid": 0.4, "high_bid": 1.9},
                                  "מתנה לחייל": {"volume": 0}}, "measured", "", "keyword_planner", {})
        demand = self.demand(ideas, volumes, ["מתנות לחג", "זרע שלא חזר", "מתנה לחייל"])
        self.assertEqual([(r["phrase"], r["volume"], r["low_bid"], len(r["monthly"])) for r in demand["rows"]], [("מתנות לחג", 900, 0.4, 1)])
        self.assertEqual([(d["phrase"], d["volume"], d["planner"]) for d in demand["dropped"]], [("מתנה לחייל", 0, "zero")])   # measured, below the threshold
        unmeasured = {d["phrase"]: d["planner"] for d in demand["not_measured"]}
        self.assertEqual(unmeasured, {"זרע שלא חזר": "no_count", "מתנה מיוחדת": "idea_without_count"})   # not returned is not zero
        self.assertIn("זרע שלא חזר", self.volume_calls[0])                         # a seed with no number is asked for BY NAME
        self.assertTrue(all(r["source"] == "keyword_planner" and r["at"] for r in demand["rows"]))

    def test_a_failed_or_unsent_read_is_not_measured_never_zero_and_is_asked_again(self):
        for state, said in (("not_sent", "not_sent"), ("refused", "refused"), ("unknown", "error")):
            demand = self.demand(lambda chunk, s=state: {"state": s, "error": "x"},
                                 lambda words: ({}, {"not_sent": seo_audit.NOT_SENT, "refused": seo_audit.REFUSED}.get(state, seo_audit.ERROR), "x", "keyword_planner", {}),
                                 ["מתנה לבר מצווה", "קפוצ'ון אנימה"])
            self.assertEqual((demand["rows"], demand["dropped"]), ([], []), state)
            self.assertEqual({d["phrase"]: d["planner"] for d in demand["not_measured"]}, {"מתנה לבר מצווה": said, "קפוצ'ון אנימה": said})
            self.assertTrue(demand["planner_calls"]["cut_short"])
        self.assertEqual(demand["planner_calls"]["stopped_by_our_ceiling"], 0)
        # the next run asks again for what the last one could not measure
        research = _src("core", "seo_method.py").split("def research(", 1)[1]
        self.assertIn('carried = [c["phrase"] for c in ((before.get("demand") or {}).get("not_measured") or [])', research)
        again = self.demand(lambda chunk: {"state": "answered", "ideas": []}, lambda words: ({"מתנה לבר מצווה": {"volume": 480}}, "measured", "", "keyword_planner", {}),
                            [], carried=["מתנה לבר מצווה"])
        self.assertEqual([(r["phrase"], r["volume"], r["origin"]) for r in again["rows"]], [("מתנה לבר מצווה", 480, "carried")])

    def test_every_seed_reaches_keyword_planner_five_at_a_time(self):
        self.assertIn(f"KEYWORD_IDEAS_SEEDS = {sm.IDEAS_SEEDS}\n", _src("agents", "google_ads_agent.py"))   # the ideas call takes this many: more are cut
        seeds = [f"זרע {n}" for n in range(12)]
        self.demand(lambda chunk: {"state": "answered", "ideas": []}, lambda words: ({}, "measured", "", "keyword_planner", {}), seeds)
        self.assertEqual([len(c) for c in self.idea_calls], [5, 5, 2])
        self.assertEqual([s for c in self.idea_calls for s in c], seeds)                # none is left out

    def test_the_owner_can_see_what_keyword_planner_did_with_each_dropped_candidate(self):
        old = {"built_at_israel": "04/12/2026 20:23", "demand_seeds": {"gifts": {"seeds": [f"זרע {n}" for n in range(8)] + ["מתנה לחייל"]}},
               "demand": {"ideas_states": ["answered"], "volumes_state": "measured",
                          "dropped": [{"phrase": "מתנה לחייל", "why": "no measured monthly volume"}, {"phrase": "רעיון של גוגל", "why": "x"}]}}
        saved = sm.stored, sm._exact_volumes
        sm.stored = lambda cid: old
        sm._exact_volumes = lambda cid, phrases: {"state": "answered", "rows": {"מתנה לחייל": {"volume": 1300}}, "null_rows": ["רעיון של גוגל"]}
        try:
            stored_only = sm.dropped_report(27)
            asked = sm.dropped_report(27, ask=True)
            sm._exact_volumes = lambda cid, phrases: {"state": "not_sent", "rows": {}, "error": "our guard"}
            stopped = sm.dropped_report(27, ask=True)
        finally:
            sm.stored, sm._exact_volumes = saved
        self.assertIn('"null_rows": [p for p, m in metrics.items() if m.get("monthly_searches") is None]', _src("agents", "google_ads_agent.py"))
        self.assertFalse(stored_only["run_kept_per_candidate"])
        self.assertEqual((stored_only["old_run"]["seeds"], stored_only["old_run"]["seeds_sent_to_keyword_planner"], stored_only["old_run"]["seeds_never_sent"]), (9, 5, 4))
        self.assertNotIn("keyword_planner_now", stored_only["candidates"][0])            # without ask nothing is asked
        now = {c["phrase"]: c["keyword_planner_now"]["returned"] for c in asked["candidates"]}
        self.assertEqual(now, {"מתנה לחייל": "a row with a number", "רעיון של גוגל": "a row with no number (null)"})
        self.assertIn("our own daily ceiling", stopped["candidates"][0]["keyword_planner_now"]["returned"])
        self.assertIn('@app.get("/api/admin/seo-research/{client_id}/dropped", dependencies=_admin_only)', _src("core", "api_server.py"))

    def test_known_phrases_are_seeds_and_always_stand_in_a_topic(self):
        saved = seo_audit._agreed
        seo_audit._agreed = lambda cid: ["נעליים בעיצוב אישי", "נעלי אנימה"]
        try:
            known = sm.known_phrases(1, {"phrases": {"rows": [
                {"phrase": "נעליים בעיצוב אישי", "origin": "agreed", "volume": sm.fig("measured", 210, "keyword_planner", AT)},
                {"phrase": "ציור על נעליים", "origin": "found", "volume": sm.fig("measured", 320, "keyword_planner", AT)},
                {"phrase": "ביטוי שנגזר", "origin": "derived", "volume": sm.fig("measured", 50, "keyword_planner", AT)}]}})
        finally:
            seo_audit._agreed = saved
        self.assertEqual([(k["phrase"], k["origin"], k.get("volume")) for k in known],
                         [("נעליים בעיצוב אישי", "agreed", 210), ("נעלי אנימה", "agreed", None), ("ציור על נעליים", "found", 320)])
        # Keyword Planner answers nothing for them in this run: the audit's measured volume stands, the unmeasured one is said
        demand = self.demand(lambda chunk: {"state": "answered", "ideas": [{"keyword": f"רעיון {n}", "monthly_searches": 5000 - n} for n in range(40)]},
                             lambda words: ({w: {"volume": 5000 - int(w.split()[1])} for w in words if w.startswith("רעיון")}, "measured", "", "keyword_planner", {}),
                             ["זרע"], known=known)
        self.assertIn("נעליים בעיצוב אישי", self.volume_calls[0])                      # asked for by name
        rows = {r["phrase"]: r for r in demand["rows"]}
        self.assertEqual((rows["נעליים בעיצוב אישי"]["volume"], rows["נעליים בעיצוב אישי"]["from_audit"], rows["נעליים בעיצוב אישי"]["known"]), (210, True, True))
        unmeasured = [c for c in demand["not_measured"] if c.get("known")]
        self.assertEqual([c["phrase"] for c in unmeasured], ["נעלי אנימה"])
        # the model groups only its favourites and tries to throw a known phrase out: it stays, and the cap never cuts it
        raw = {"topics": [{"topic": "רעיונות", "intent": "buy", "fit": "high", "phrases": ["רעיון 0"]}],
               "not_fitting": [{"phrase": "ציור על נעליים", "why": "x"}, {"phrase": "רעיון 1", "why": "not sold here"}]}
        left = sm.not_fitting(raw, demand["rows"])
        self.assertEqual([o["phrase"] for o in left], ["רעיון 1"])                      # a known phrase is never left out
        topics = sm.clean_topics(raw, demand["rows"], [], left, unmeasured)
        in_topics = {p for t in topics for p in t["phrases"]}
        self.assertTrue({"נעליים בעיצוב אישי", "ציור על נעליים", "נעלי אנימה"} <= in_topics)
        self.assertNotIn("רעיון 1", in_topics)
        self.assertEqual(len([t for t in topics if not t.get("known")]), sm.MAX_TOPICS - 2)   # the cap takes from the others
        anime = next(t for t in topics if t["topic"] == "נעלי אנימה")
        self.assertEqual((anime["volume_state"], anime["known"]), ("not_measured", True))
        value = {"known_phrases": known, "topics": topics, "demand": demand}
        self.assertEqual(sr.known_phrase_missing(value), [])
        self.assertEqual(sr.phrases_without_volume(value), [])                          # said as not measured, not hidden
        value["topics"] = [t for t in topics if t["topic"] != "ציור על נעליים"]
        self.assertIn("ציור על נעליים", sr.known_phrase_missing(value)[0])               # the reviewer refuses a research without it

    def test_an_audience_with_no_phrase_is_reported_with_what_was_tried(self):
        demand = self.demand(lambda chunk: {"state": "answered", "ideas": [{"keyword": "מתנה לגבר", "monthly_searches": 400}] if "מתנה" in chunk[0] else []},
                             lambda words: ({"מתנה לגבר": {"volume": 400}}, "measured", "", "keyword_planner", {}),
                             [], by_audience={"gifts": ["מתנה מקורית"], "football": ["נעלי כדורגל מצוירות", "מתנה לאוהד"]})
        audiences = [{"key": "gifts"}, {"key": "football"}]
        topics = sm.clean_topics({}, demand["rows"], audiences)
        got = sm.audience_demand(audiences, demand, topics, {})
        self.assertEqual((got["gifts"]["result"], got["gifts"]["topics"]), ("found", ["מתנה לגבר"]))
        self.assertEqual((got["football"]["result"], got["football"]["seeds_tried"], got["football"]["ideas_returned"]),
                         ("no_demand_found", ["נעלי כדורגל מצוירות", "מתנה לאוהד"], 0))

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

    def test_a_held_audit_is_not_truth(self):
        latest = {"domain": "shop.co.il", "built_at": AT, "positions": [{"phrase": "מתנות לחג", "state": "ranking", "position": 2}],
                  "page_one": {"actual": [{"domain": "x.co.il"}]}, "site_crawl": {"pages": []}, "phrases": {"rows": []},
                  "technical": {"summary": {"no_structured_data": {"pages": 4, "of": 6}}, "pages": [], "two_hosts": {"outranks_main": [{"host": "h"}]}}}
        saved = seo_audit.stored
        seo_audit.stored = lambda cid: {"latest": latest, "history": []}           # no position_mode: read before the way was recorded = held
        try:
            facts, state = sm.audit_facts(1)
        finally:
            seo_audit.stored = saved
        self.assertEqual((state["held"], state["reason"]), (True, "measurement_unreliable"))
        self.assertNotIn("positions", facts)
        self.assertNotIn("page_one", facts)
        self.assertNotIn("two_hosts", facts["technical"])                         # it stood on position reads
        self.assertEqual(facts["technical"]["summary"]["no_structured_data"]["pages"], 4)   # the page checks are no position read
        rows = [row("מתנות לחג", 900)]
        topics = sm.clean_topics({}, rows, [])
        caps = sm.capabilities("wordpress")
        strategy = sm.build_strategy(topics, {}, {"pages": []}, facts, caps, [], HOSTS, state)
        self.assertEqual((strategy["groups"]["defend"], strategy["groups"]["quick_wins"]), ([], []))
        self.assertTrue(all("not determined: the audit is held" in strategy["groups_state"][g] for g in ("defend", "quick_wins")))
        self.assertEqual(strategy["map"][0]["group"], "not_determined")
        self.assertIn("the audit is held", strategy["internal"]["missing"])        # the goals section says what is missing, never prints empty
        self.assertEqual(sr.held_audit_as_truth({"audit_state": state, "strategy": strategy, "arena": {}}), [])
        strategy["map"][0]["group"] = "defend"
        self.assertTrue(sr.held_audit_as_truth({"audit_state": state, "strategy": strategy, "arena": {"t": {"state": "measured"}}}))
        research = _src("core", "seo_method.py").split("def research(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('"audit_held": audit_state["held"]', research)               # every arena read is marked

    def test_the_plan_names_topic_and_page_and_opens_with_the_technical_fixes_found(self):
        hosts = {"main": "shop.co.il", "own": ["shop.co.il", "shop.mymvn.app"], "rows": [
            {"host": "shop.co.il", "kind": "main", "own": True, "state": "measured", "status_code": 200, "redirects_to": "", "canonical_host": "shop.co.il"},
            {"host": "shop.mymvn.app", "kind": "platform_or_staging", "own": True, "state": "measured", "status_code": 200, "redirects_to": "",
             "canonical_host": "shop.mymvn.app", "at_israel": "05/12/2026 12:00"}]}
        audit = {"technical": {"summary": {"no_structured_data": {"pages": 4, "of": 6}}, "pages": [{"url": "https://shop.co.il/a", "issues": {"no_structured_data": True}}]}}
        topics = sm.clean_topics({}, [row("מתנות לחג", 900)], [])
        strategy = sm.build_strategy(topics, {}, {"pages": []}, audit, sm.capabilities("wordpress"), [], hosts, {"state": "held", "held": True, "reason": "measurement_unreliable"})
        plan = strategy["plan_90_days"]
        self.assertEqual([(p["action"], p["weeks"], p["who_does"]) for p in plan[:2]], [("redirect_host", "1-2", "cannot"), ("add_schema", "2-5", "cannot")])
        self.assertIn("declares itself as the canonical address", plan[0]["what"])
        self.assertTrue(all(p.get("topic") and p.get("target_page") for p in plan))
        self.assertEqual([p["order"] for p in plan], list(range(1, len(plan) + 1)))
        empty = sm.build_strategy([], {}, {"pages": []}, {}, sm.capabilities("wordpress"), [], HOSTS, {"state": "none", "held": False})
        self.assertTrue(empty["plan_notes"]["technical"] and empty["plan_notes"]["content"])   # an empty section says why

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

    def test_one_host_list_for_the_audit_the_comparison_and_the_research(self):
        for name in ("seo_audit.py", "serp_compare.py"):
            self.assertIn("seo_method.client_hosts(client_id, domain", _src("core", name), name)
        self.assertIn('out["hosts"] = client_hosts(client_id, domain, pages)', _src("core", "seo_method.py"))
        saved = sm._known_hosts, sm.seen_in_results, sm._fetch_host
        sm._known_hosts, sm.seen_in_results = (lambda cid: []), (lambda cid: ["shin-se-kai.mymvn.app", "other.co.il"])
        sm._fetch_host = lambda url: (200, url, "")
        try:
            hosts = sm.client_hosts(1, "shin-se-kai.co.il")
        finally:
            sm._known_hosts, sm.seen_in_results, sm._fetch_host = saved
        self.assertEqual(hosts["own"], ["shin-se-kai.co.il", "shin-se-kai.mymvn.app"])   # the same-name host seen in a results page is the client's

    def test_the_owner_routes_are_admin_only_and_buy_no_search_read(self):
        server = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/seo-research/{client_id}", dependencies=_admin_only)', server)
        self.assertIn('@app.post("/api/admin/seo-research/{client_id}/run", dependencies=_admin_only)', server)
        self.assertNotIn("dataforseo", _src("core", "seo_method.py").replace("docs/DATAFORSEO", ""))
        self.assertNotIn("log_communication", _src("core", "seo_method.py"))    # nothing is told to the client from here


class TheRun(unittest.TestCase):
    """"run" answers at once with a run id; the work is stored stage by stage; a second run in flight is refused."""

    def setUp(self):
        self.value, self.handed = {}, []
        self.saved = sm.stored, sm._store, sm._hand_over
        sm.stored = lambda cid: dict(self.value)
        sm._store = lambda cid, value: (self.value.clear(), self.value.update(value))
        sm._hand_over = lambda cid, run_id: self.handed.append((cid, run_id))

    def tearDown(self):
        sm.stored, sm._store, sm._hand_over = self.saved

    def test_run_returns_at_once_with_an_id_and_a_second_run_in_flight_is_refused(self):
        self.value.update(status="held_by_review", topics=[{"topic": "t"}])          # the last finished research stays readable
        first = sm.run(27, "he")
        self.assertTrue(first["started"] and len(first["run"]["id"]) == 12)
        self.assertEqual(self.handed, [(27, first["run"]["id"])])                    # the work is handed over, not done in this request
        self.assertEqual((self.value["run"]["state"], self.value["run"]["stage"], self.value["status"]), ("running", "queued", "held_by_review"))
        second = sm.run(27, "he")
        self.assertEqual((second["started"], second["code"], second["run"]["id"]), (False, "run_in_flight", first["run"]["id"]))
        self.assertEqual(len(self.handed), 1)
        # a run that never finished stops blocking after RUN_STALE_MINUTES
        self.value["run"]["started_at"] = "2026-12-04T18:00:00+00:00"
        self.assertTrue(sm.run_status(27)["stale"])
        self.assertTrue(sm.run(27, "he")["started"])

    def test_the_run_is_stored_stage_by_stage_and_the_status_is_a_free_read(self):
        run_id = sm.start_run(27, "he")["run"]["id"]
        sm._stage(27, run_id, "asset")
        sm._stage(27, run_id, "business", {"hosts": {"main": "shop.co.il"}})
        status = sm.run_status(27)
        self.assertEqual((status["in_flight"], status["run"]["stage"], [s["stage"] for s in status["run"]["stages"]], status["stored_so_far"]),
                         (True, "business", ["asset", "business"], ["hosts"]))
        self.assertTrue(all(s["at"] and "at_israel" in s for s in status["run"]["stages"]))
        self.assertNotIn("partial", status["run"])
        with self.assertRaises(sm.RunReplaced):                                    # another run took its place: this one stops
            sm._stage(27, "someone-else", "demand")
        body = _src("core", "seo_method.py").split("def run_status(", 1)[1].split("\ndef ", 1)[0]
        for paid in ("_ask(", "_ideas(", "_volumes(", "httpx"):
            self.assertNotIn(paid, body)

    def test_the_work_is_taken_once_and_a_failure_is_stored(self):
        ran = []
        saved, sm.research = sm.research, lambda cid, lang, run_id=None: ran.append(run_id) or sm._stage(cid, run_id, "asset") or {"status": "ready"}
        try:
            run_id = sm.start_run(27, "he")["run"]["id"]
            self.assertEqual(sm.work(27, "wrong"), {"ran": False, "code": "not_this_run"})
            self.assertTrue(sm.work(27, run_id)["ran"])
            self.assertEqual(sm.work(27, run_id), {"ran": False, "code": "not_this_run"})   # a second delivery of the same call
            self.assertEqual(ran, [run_id])
            sm.research = lambda cid, lang, run_id=None: (_ for _ in ()).throw(TimeoutError("x"))
            self.value["run"]["started_at"] = "2026-12-04T18:00:00+00:00"
            again = sm.start_run(27, "he")["run"]["id"]
            self.assertEqual(sm.work(27, again)["code"], "failed")
            self.assertEqual((self.value["run"]["state"], self.value["run"]["error"]), ("failed", "TimeoutError"))
            self.assertTrue(sm.start_run(27, "he")["started"])                       # a failed run does not block the next
        finally:
            sm.research = saved

    def test_the_routes_and_the_script(self):
        server, script = _src("core", "api_server.py"), _src("scripts", "seo_research.sh")
        run = server.split("def admin_seo_research_run(", 1)[1].split("\n@app.", 1)[0]
        self.assertIn("seo_method.run(client_id", run)
        self.assertNotIn("seo_method.research(", run)                              # the request that starts the run does not do the work
        for route in ('@app.post("/api/admin/seo-research/{client_id}/work", dependencies=_admin_only)',
                      '@app.get("/api/admin/seo-research/{client_id}/status", dependencies=_admin_only)'):
            self.assertIn(route, server)
        self.assertIn("sleep 20", script)
        self.assertIn("load_admin_key", script)
        self.assertIn("run_in_flight", script)
        # each run is metered under its own reference, so its cost can be read alone
        self.assertIn('cost_action("seo_research", f"seo-research-{client_id}-{run_id or int(started)}")', _src("core", "seo_method.py"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
