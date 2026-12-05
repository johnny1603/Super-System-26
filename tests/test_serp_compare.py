"""What "position" means, the one matcher, the explicit request, and the owner's small paid comparison."""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import dataforseo_connector as dfs, seo_audit as sa, seo_method as sm, serp_compare as sc      # noqa: E402

# In these tests the background work runs at once, in line: `start` then answers with the finished run. What `start`
# answers BEFORE the work, and that the work is taken once: class TheReadsAreBackgroundWork below.
REAL_HAND_OVER = sc._hand_over
sc._hand_over = lambda cid, run_id: sc.work(cid, run_id)

AT = "2026-12-05T08:00:00+00:00"
MAIN, PLATFORM = "shin-se-kai.co.il", "shin-se-kai.mymvn.app"
HOSTS = {"main": MAIN, "own": [MAIN, PLATFORM]}


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def body(items, **meta):
    return {"status_code": 20000, "cost": 0.002, "tasks": [{"status_code": 20000, "result": [{**meta, "items": items}]}]}


# the page as the vendor describes it: an images block at 2 and a video block at 5 stand between the organic results
PAGE = [{"type": "organic", "rank_group": 1, "rank_absolute": 1, "domain": "a.co.il", "url": "https://a.co.il/x", "title": "a"},
        {"type": "images", "rank_group": 1, "rank_absolute": 2, "items": [{"type": "images_element", "url": f"https://{MAIN}/img.jpg"}]},
        {"type": "organic", "rank_group": 2, "rank_absolute": 3, "domain": MAIN, "url": f"https://{MAIN}/shoe", "title": "s"},
        {"type": "organic", "rank_group": 3, "rank_absolute": 4, "domain": "b.co.il", "url": "https://b.co.il/y", "title": "b"},
        {"type": "video", "rank_group": 1, "rank_absolute": 5, "items": [{"type": "video_element", "url": "https://www.youtube.com/watch?v=1"}]},
        {"type": "organic", "rank_group": 4, "rank_absolute": 6, "domain": "c.co.il", "url": "https://c.co.il/z", "title": "c"}]


class WhatPositionMeans(unittest.TestCase):
    def test_position_is_the_place_among_the_organic_results(self):
        rows = [r for r in dfs._parse("serp", body(PAGE)) if r["type"] == "organic"]
        self.assertEqual([(r["position"], r["absolute"]) for r in rows], [(1, 1), (2, 3), (3, 4), (4, 6)])   # no holes
        row = sa._position_row("x", dfs.mark_wrapped(dfs._parse("serp", body(PAGE))), MAIN, AT)
        self.assertEqual((row["state"], row["position"]), ("ranking", 2))
        self.assertEqual([p["position"] for p in row["page_one"]], [1, 2, 3, 4])

    def test_inside_another_element_is_a_note_and_never_a_position(self):
        items = dfs.full_items(body([PAGE[0], PAGE[1], PAGE[3]]))["items"]
        found = sa.locate(items, MAIN)
        self.assertEqual(found["organic"], [])
        self.assertEqual([(e["type"], e["host"], e["absolute"]) for e in found["elsewhere"]], [("images", MAIN, 2)])

    def test_one_matcher_for_the_audit_the_live_check_and_the_comparison(self):
        audit = _src("core", "seo_audit.py")
        self.assertIn("found = locate([r for r in got or [] if r not in blind], domain)", audit.split("def _position_row(", 1)[1].split("\ndef ", 1)[0])
        self.assertIn("seo_audit.locate(", _src("core", "serp_compare.py"))
        self.assertEqual(audit.count("def locate("), 1)
        found = sa.locate(dfs.full_items(body([{**PAGE[0], "url": f"https://{PLATFORM}/p"}, PAGE[2]]))["items"], MAIN, HOSTS)
        self.assertEqual([(o["host"], o["position"]) for o in found["organic"]], [(PLATFORM, 1), (MAIN, 2)])     # every host of the client
        self.assertIn("**Position is the place among the organic results.**", _src("docs", "SEO-METHOD.md"))


class TheRequest(unittest.TestCase):
    def test_device_and_search_engine_domain_are_sent_the_same_live_and_queued(self):
        live = dfs._task("serp", keyword="x", language="he")
        queued = dfs._task("serp", keyword="x", language="he", depth=100)
        for task in (live, queued):
            self.assertEqual((task["device"], task["se_domain"], task["location_code"], task["language_code"]),
                             ("desktop", "google.co.il", 2376, "he"))
        self.assertEqual({k for k in live if live[k] != queued[k]}, {"depth"})
        sent = []
        with mock.patch.object(dfs, "_send", lambda host, kind, task, client_id, **k: sent.append((kind, task)) or body(PAGE)):
            dfs.compare_live("x")
        self.assertEqual((sent[0][0], sent[0][1]["device"], sent[0][1]["se_domain"]), ("serp_advanced", "desktop", "google.co.il"))
        self.assertIs(sent[0][1]["resolve_goto_urls"], True)             # a live read asks the vendor to resolve the wrapped links
        self.assertIn('RESOLVE_WRAPPED = "resolve_goto_urls"', _src("core", "dataforseo_connector.py"))

    def test_every_position_read_asks_the_vendor_to_resolve_poisoned_pages(self):
        self.assertEqual((dfs.RESOLVE_POISONED, dfs.RESTORED_MARK), ("resolve_poisoned_results", "from_web"))
        for depth in (10, 30, 100):
            self.assertIs(dfs._task("serp", keyword="x", language="he", depth=depth)["resolve_poisoned_results"], True)
        self.assertIs(dfs._live_task("x", "he", 10)["resolve_poisoned_results"], True)
        sent = []
        with mock.patch.object(dfs, "_send", lambda host, kind, task, client_id, **k: sent.append(task) or
                               {"status_code": 20000, "cost": 0.0012, "tasks": [{"status_code": 20100, "id": "aaaaaaaa-0002"}]}):
            dfs.probe_queue("x", "he", 10, priority=2)
            dfs.probe_queue("x", "he", 100)
        with mock.patch.object(dfs, "_send", lambda host, kind, task, client_id, **k: sent.append(task) or body(PAGE)):
            dfs.compare_live("x")
        self.assertEqual([t["resolve_poisoned_results"] for t in sent], [True, True, True])     # queued high, queued standard, live
        # the parameter cannot go with udm=web / udm=14 in `url` or `search_param`: we send neither field
        self.assertTrue(all("url" not in t and "search_param" not in t for t in sent))
        # it is set in the ONE place every results task is built, so no read can go out without it
        source = _src("core", "dataforseo_connector.py")
        self.assertEqual(source.count("RESOLVE_POISONED: True"), 1)
        self.assertIn("RESOLVE_POISONED: True}\n    if kind == \"onpage\":", source)

    def test_a_restored_result_is_stored_and_counted_per_read(self):
        items = [{"type": "organic", "rank_group": 1, "rank_absolute": 1, "domain": "a.co.il", "url": "https://a.co.il/", "title": "א", "checks": ["from_web"]},
                 {"type": "organic", "rank_group": 2, "rank_absolute": 2, "domain": "b.co.il", "url": "https://b.co.il/", "title": "ב", "checks": ["is_video"]},
                 {"type": "organic", "rank_group": 3, "rank_absolute": 3, "domain": "c.co.il", "url": "https://c.co.il/", "title": "ג", "checks": None},
                 {"type": "organic", "rank_group": 4, "rank_absolute": 4, "domain": "d.co.il", "url": "https://d.co.il/", "title": "ד"}]
        answer = {"status_code": 20000, "cost": 0.004, "tasks": [{"status_code": 20000, "id": "aaaaaaaa-0009", "data": {"resolve_poisoned_results": True},
                                                                   "result": [{"keyword": "x", "items": items}]}]}
        full = dfs.full_items(answer)["items"]
        self.assertEqual([i.get("from_web") for i in full], [True, None, None, None])           # per organic result; absent = not marked
        self.assertEqual(full[1]["checks"], ["is_video"])
        self.assertEqual([r.get("from_web") for r in dfs._parse("serp", answer)], [True, None, None, None])   # the audit's reader keeps it too
        run = {"domain": "a.co.il", "sent": {}, "phrases": [{"phrase": "x",
               "live_10": {"state": "measured", "items": full, "raw": answer},
               "queue_10": {"state": "measured", "items": [{k: v for k, v in i.items() if k not in ("from_web", "checks")} for i in full], "raw": {"tasks": [{}]}}}]}
        with mock.patch.object(sc.seo_method if hasattr(sc, "seo_method") else __import__("core.seo_method", fromlist=["x"]), "client_hosts",
                               lambda cid, domain, pages, seen: {"main": domain, "own": [domain], "rows": []}):
            shown = sc.view(27, run)["phrases"][0]
        self.assertEqual(shown["live_10"]["restored"], {"organic": 4, "from_web": 1, "checks_reported": 2, "asked": True})   # a null `checks` reports nothing
        self.assertEqual(shown["queue_10"]["restored"], {"organic": 4, "from_web": 0, "checks_reported": 0, "asked": False})   # read without it: said, not "clean"
        script = _src("scripts", "serp_compare.sh")
        self.assertIn("RESTORED FROM A POISONED PAGE", script)
        self.assertIn("WITHOUT resolve_poisoned_results", script)

    def test_the_method_records_the_cause_and_that_the_first_audit_was_read_without_the_parameter(self):
        method = _src("docs", "SEO-METHOD.md")
        for said in ("poisoned result pages", "2026-09-26", "`resolve_poisoned_results`", "read WITHOUT it", "20 to 30 percent"):
            self.assertIn(said, method)
        self.assertIn("the three reads, the decision by agreement and the plausibility check all stay", method)

    def test_every_element_is_kept_with_its_type_both_ranks_host_and_address(self):
        got = dfs.full_items(body(PAGE, se_domain="google.co.il", check_url="https://google.co.il/search?q=x", pages_count=1, items_count=6,
                                  item_types=["organic", "images", "video"]))
        self.assertEqual([i["type"] for i in got["items"]], ["organic", "images", "organic", "organic", "video", "organic"])
        self.assertEqual((got["items"][2]["position"], got["items"][2]["absolute"], got["items"][2]["domain"], got["items"][2]["url"]),
                         (2, 3, MAIN, f"https://{MAIN}/shoe"))
        self.assertEqual(got["items"][4]["inside"][0]["domain"], "youtube.com")
        self.assertEqual((got["meta"]["se_domain"], got["meta"]["pages_count"]), ("google.co.il", 1))


class TheVendorsDocumentedAnswer(unittest.TestCase):
    """The reader against the vendor's DOCUMENTED field names (tests/fixtures/dataforseo_serp_advanced_documented.json)."""

    def setUp(self):
        import json
        with open(os.path.join(ROOT, "tests", "fixtures", "dataforseo_serp_advanced_documented.json"), encoding="utf-8") as f:
            self.body = json.load(f)
        self.got = dfs.full_items(self.body)
        self.by_type = {i["type"]: i for i in self.got["items"]}

    def test_an_organic_result_has_its_host_address_type_both_ranks_and_page(self):
        o = self.by_type["organic"]
        self.assertEqual((o["domain"], o["url"]), ("t-mobile.com", "https://www.t-mobile.com/cell-phone/apple-iphone-12-pro"))
        self.assertEqual((o["type"], o["position"], o["absolute"], o["page"]), ("organic", 1, 1, 1))
        self.assertNotIn("inside", o)

    def test_the_sites_an_ai_overview_refers_to_at_every_level(self):
        inside = self.by_type["ai_overview"]["inside"]
        refs = {(i["domain"], i["url"]) for i in inside if i["in"] == "references"}
        self.assertEqual(refs, {("first-reference.example", "https://www.first-reference.example/article"),      # on an item
                                ("second-reference.example", "https://second-reference.example/guide"),            # on a component
                                ("third-reference.example", "https://www.third-reference.example/")})             # on the element
        self.assertIn(("linked-site.example", "links"), {(i["domain"], i["in"]) for i in inside})
        self.assertEqual(self.by_type["ai_overview"]["absolute"], 2)

    def test_the_sites_inside_images_and_video(self):
        self.assertEqual([(i["domain"], i["url"]) for i in self.by_type["images"]["inside"]],
                         [("image-site.example", "https://www.image-site.example/photos/einstein.jpg")])
        self.assertEqual([(i["domain"], i["title"]) for i in self.by_type["video"]["inside"]], [("youtube.com", "placeholder")])

    def test_the_answers_own_description_of_the_read(self):
        meta = self.got["meta"]
        self.assertEqual((meta["se_domain"], meta["location_code"], meta["language_code"], meta["pages_count"], meta["items_count"]),
                         ("google.com", 2840, "en", 1, 4))
        self.assertEqual(meta["item_types"], ["ai_overview", "organic", "images", "video"])

    def test_a_client_inside_an_ai_overview_is_a_note_and_never_position_two(self):
        found = sa.locate(self.got["items"], "first-reference.example")
        self.assertEqual(found["organic"], [])
        self.assertEqual([(e["type"], e["absolute"], e["as"]) for e in found["elsewhere"]], [("ai_overview", 2, "references")])

    def test_a_wrapped_link_is_named_by_the_displayed_address_and_says_so(self):
        item = dict(self.body["tasks"][0]["result"][0]["items"][0], url="https://www.google.com/goto?url=TOKEN", domain="google.com")
        got = dfs._element(item)
        self.assertEqual((got["domain"], got["url"], got["host_from"]), ("t-mobile.com", None, "displayed_address"))
        got = dfs._element(dict(item, breadcrumb=None))
        self.assertEqual((got["domain"], got["unresolved"]), (None, "no_address"))         # never Google's own page, never a guess
        self.assertEqual(sa.locate([dfs._element(item)], "t-mobile.com")["organic"][0]["host_from"], "displayed_address")


class TheWholeAnswerIsKept(unittest.TestCase):
    def setUp(self):
        self.stored = {}
        answer = body(PAGE, se_domain="google.co.il")
        patches = [mock.patch.object(sc, "_store", lambda cid, run: self.stored.update(run=run)),
                   mock.patch.object(sc, "_load", lambda cid: self.stored.get("run") or {}),
                   mock.patch.object(sc, "_domain", lambda cid: MAIN),
                   mock.patch.object(sm, "_known_hosts", lambda cid: []),
                   mock.patch.object(sm, "_fetch_host", lambda url: (200, url, "")),
                   mock.patch.object(dfs, "_send", lambda host, kind, task, client_id, **k: self.sent.append(kind) or
                                     ({"status_code": 20000, "cost": 0.0006, "tasks": [{"status_code": 20100, "id": "aaaaaaaa-0001"}]}
                                      if kind == "serp_post" else answer))]
        self.sent = []
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_the_raw_body_is_stored_and_never_printed(self):
        out = sc.start(27, ["x"])
        self.assertEqual(self.stored["run"]["phrases"][0]["live_10"]["raw"]["tasks"][0]["result"][0]["se_domain"], "google.co.il")
        self.assertNotIn("raw", out["phrases"][0]["live_10"])
        self.assertTrue(out["phrases"][0]["live_10"]["raw_stored"])
        sc.collect(27)
        self.assertIn("raw", self.stored["run"]["phrases"][0]["queue_hi_10"])

    def test_a_wrongly_read_run_is_recovered_without_a_paid_call(self):
        sc.start(27, ["x"])
        sc.collect(27)
        for name in sc.READS:                                              # as tonight's run: read wrongly, nothing kept whole
            self.stored["run"]["phrases"][0][name].update(items=[{"type": "organic", "domain": None, "url": None}])
        for name in ("queue_10", "queue_hi_10"):
            self.stored["run"]["phrases"][0][name].pop("raw")
        self.sent.clear()
        out = sc.collect(27, again=True)                                    # the queued answers, anew by task id
        self.assertEqual(set(self.sent), {"serp_get_advanced"})             # the unbilled read only
        self.assertEqual(out["phrases"][0]["queue_hi_10"]["client"]["organic"][0]["position"], 2)
        self.sent.clear()
        out = sc.reparse(27)                                                # the live one from its stored whole answer
        self.assertEqual(self.sent, [])
        self.assertEqual(out["phrases"][0]["live_10"]["client"]["organic"][0]["position"], 2)
        self.assertIn("serp_get_advanced", dfs.UNBILLED)

    def test_only_the_live_reads_are_sent_again_and_only_with_the_typed_word(self):
        sc.start(27, ["x"])
        self.sent.clear()
        sc.live_again(27)
        self.assertEqual(self.sent, ["serp_advanced"])
        server = _src("core", "api_server.py")
        live = server.split('@app.post("/api/admin/serp-compare/{client_id}/live", dependencies=_admin_only)', 1)[1].split("\n@app.", 1)[0]
        self.assertLess(live.index('req.confirm != "SPEND"'), live.index("serp_compare.live_again("))

    def test_the_vendors_task_ids_are_shown_for_its_support(self):
        out = sc.start(27, ["x"])
        entry = out["phrases"][0]
        self.assertEqual(entry["queue_10"]["task_id"], "aaaaaaaa-0001")                # the posted task's id
        self.stored["run"]["phrases"][0]["live_10"]["raw"]["tasks"][0]["id"] = "bbbbbbbb-0009"
        self.assertEqual(sc.view(27)["phrases"][0]["live_10"]["task_id"], "bbbbbbbb-0009")   # a live read's is in its answer
        self.assertIn("VENDOR TASK IDS", _src("scripts", "serp_compare.sh"))

    def test_the_comparison_runs_the_same_plausibility_check(self):
        self.stored["run"] = {"domain": MAIN, "phrases": [{"phrase": "ציור על נעליים", "live_10": {"state": "measured", "items": [
            {"type": "organic", "position": n, "absolute": n, "domain": f"{c}.pinterest.com", "url": f"https://{c}.pinterest.com/x", "title": "Pin"}
            for n, c in enumerate(("jp", "kr", "fr", "dk", "tr", "ru", "www", "il"), 1)]}}]}
        self.assertEqual(sc.view(27)["phrases"][0]["live_10"]["suspect"]["reason"], "one_site_many_subdomains")

    def test_a_read_that_names_no_site_says_so(self):
        self.stored["run"] = {"domain": MAIN, "phrases": [{"phrase": "x", "live_10": {"state": "measured", "items": [
            {"type": "organic", "position": 1, "absolute": 1, "domain": None, "url": None, "unresolved": "no_address"}]}}]}
        a = sc.view(27)["phrases"][0]["live_10"]["addresses"]
        self.assertEqual((a["organic"], a["organic_with_host"], a["organic_link_still_wrapped"]), (1, 0, 1))
        self.assertIn("CANNOT BE SAID", _src("scripts", "serp_compare.sh"))


class TheComparison(unittest.TestCase):
    def setUp(self):
        self.stored, self.calls = {}, []
        patches = [mock.patch.object(sc, "_store", lambda cid, run: self.stored.update(run=run)),
                   mock.patch.object(sc, "_load", lambda cid: self.stored.get("run") or {}),
                   mock.patch.object(sc, "_domain", lambda cid: MAIN),
                   mock.patch.object(sm, "_known_hosts", lambda cid: []),
                   mock.patch.object(sm, "_fetch_host", lambda url: (200, url, "")),
                   mock.patch.object(dfs, "probe_queue", lambda p, lang, depth, priority=1: self.calls.append(("queue", p, priority)) or {"id": f"aaaaaaaa-{priority:04d}", "cost": 0.0006 * priority}),
                   mock.patch.object(dfs, "compare_live", lambda p, lang: self.calls.append(("live", p, 10)) or {"cost": 0.002, **dfs.full_items(body(PAGE))}),
                   mock.patch.object(dfs, "compare_collect", lambda task_id: {"ready": True, **dfs.full_items(body(PAGE))})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_three_phrases_cost_under_the_ceiling_and_a_fourth_is_refused_before_anything_is_sent(self):
        self.assertEqual(sc.listed_cost(3), 0.0228)          # each read: its own price + one results page for resolving poisoned pages
        self.assertLess(sc.listed_cost(sc.MAX_PHRASES), sc.CEILING_USD)
        with self.assertRaises(ValueError):
            sc.start(27, ["a", "b", "c", "d"])
        with self.assertRaises(ValueError):
            sc.start(27, [])
        self.assertEqual(self.calls, [])

    def test_each_phrase_is_read_three_ways_and_laid_side_by_side(self):
        out = sc.start(27, ["נעל בעיצוב אישי"])
        self.assertEqual(sorted(self.calls), [("live", "נעל בעיצוב אישי", 10), ("queue", "נעל בעיצוב אישי", 1), ("queue", "נעל בעיצוב אישי", 2)])
        entry = out["phrases"][0]
        self.assertEqual((entry["live_10"]["state"], entry["queue_10"]["state"], entry["queue_hi_10"]["state"]), ("measured", "queued", "queued"))
        self.assertEqual(entry["live_10"]["client"]["organic"][0]["position"], 2)
        self.assertEqual((out["waiting"], out["metered_cost_usd"]), (2, 0.0038))
        out = sc.collect(27)
        self.assertEqual(out["waiting"], 0)
        self.assertEqual([out["phrases"][0][n]["client"]["organic"][0]["position"] for n in sc.READS], [2, 2, 2])
        self.assertEqual(len(out["phrases"][0]["queue_hi_10"]["items"]), 6)                     # every element, not the organic ones only

    def test_sending_stops_at_the_ceiling(self):
        with mock.patch.object(sc, "CEILING_USD", 0.003), mock.patch.object(sc, "listed_cost", lambda n: 0.0):
            entry = sc.start(27, ["a"])["phrases"][0]
        self.assertEqual((entry["queue_hi_10"]["state"], entry["queue_10"]["state"], entry["live_10"]["state"]), ("queued", "queued", "not_sent"))

    def test_the_three_ways_are_live_standard_queue_and_high_priority_queue_all_ten_deep(self):
        self.assertEqual(sc.READS, ("live_10", "queue_10", "queue_hi_10"))
        out = sc.start(27, ["x"])
        self.assertEqual({n: (out["sent"][n]["depth"], out["sent"][n].get("priority"), out["sent"][n]["method"]) for n in sc.READS},
                         {"live_10": (10, None, "live"), "queue_10": (10, 1, "queue"), "queue_hi_10": (10, 2, "queue")})
        sent = []
        with mock.patch.object(dfs, "_send", lambda host, kind, task, client_id, **k: sent.append(task) or
                               {"status_code": 20000, "cost": 0.0012, "tasks": [{"status_code": 20100, "id": "aaaaaaaa-0002"}]}):
            dfs._queue("x", "he", None, 10, priority=2)
            dfs._queue("x", "he", None, 10)
        self.assertEqual((sent[0]["priority"], sent[0]["resolve_goto_urls"]), (2, True))     # a high-priority task must ask
        self.assertEqual((sent[1]["priority"], "resolve_goto_urls" in sent[1]), (1, False))   # the standard queue resolves by default

    def test_real_money_needs_the_typed_word_and_the_data_leaves_with_the_client(self):
        server = _src("core", "api_server.py")
        start = server.split('@app.post("/api/admin/serp-compare/{client_id}/start", dependencies=_admin_only)', 1)[1].split("\n@app.", 1)[0]
        self.assertLess(start.index('req.confirm != "SPEND"'), start.index("serp_compare.start("))
        script = _src("scripts", "serp_compare.sh")
        self.assertIn("load_admin_key", script)
        self.assertIn('"${3:-}" != "SPEND"', script)
        for name in ("client_deletion.py", "deletion_guard.py", "admin_service.py"):
            self.assertIn("serp_compare:", _src("core", name), name)
        text = _src("core", "serp_compare.py")
        for word in ("seo_audit._store", "_store_pending", "_say("):
            self.assertNotIn(word, text)                                                     # no audit is touched, no client is told


class TheReadsAreBackgroundWork(unittest.TestCase):
    def setUp(self):
        TheComparison.setUp(self)                          # the same seams; here the work is NOT run in line
        self.handed = []
        p = mock.patch.object(sc, "_hand_over", lambda cid, run_id: self.handed.append((cid, run_id)))
        p.start()
        self.addCleanup(p.stop)

    def test_start_answers_at_once_with_a_run_id_and_sends_nothing_itself(self):
        out = sc.start(27, ["a", "b"])
        job = out["job"]
        self.assertEqual((job["state"], job["kind"], out["in_flight"]), ("queued", "start", True))
        self.assertEqual(self.handed, [(27, job["id"])])
        self.assertEqual(self.calls, [])                                                    # no vendor call inside the caller's request
        self.assertEqual({out["phrases"][0][n]["state"] for n in sc.READS}, {"pending"})
        with self.assertRaises(sc.InFlight):                                                # a second run is refused while one works
            sc.start(27, ["c"])
        with self.assertRaises(sc.InFlight):
            sc.live_again(27)
        self.assertEqual(self.calls, [])

    def test_the_work_is_taken_once_and_stored_after_every_read(self):
        stores = []
        real = sc._store
        with mock.patch.object(sc, "_store", lambda cid, run: stores.append(sc._job(run).get("doing")) or real(cid, run)):
            run_id = sc.start(27, ["a"])["job"]["id"]
            self.assertEqual(sc.work(27, "another-run"), {"ran": False, "code": "not_this_run"})
            self.assertEqual(sc.work(27, run_id), {"ran": True, "state": "done"})
            self.assertEqual(sc.work(27, run_id), {"ran": False, "code": "not_this_run"})    # never twice: the reads cost money
        self.assertEqual(len(self.calls), 3)
        self.assertEqual([s for s in stores if s], ["a: queue_10 done", "a: queue_hi_10 done", "a: live_10 done"])
        out = sc.view(27)
        self.assertEqual((out["job"]["state"], out["in_flight"], out["metered_cost_usd"]), ("done", False, 0.0038))
        self.assertTrue(out["job"]["finished_at"])

    def test_how_long_each_live_read_took_is_stored_and_shown_against_the_cut_off(self):
        clock = iter([0.0, 0.4, 1.0, 1.5, 10.0, 97.3,          # phrase a: two queue posts, then a live read of 87.3 s
                      100.0, 100.2, 101.0, 101.1, 200.0, 350.0])     # phrase b: its live read is cut off after 150 s
        answers = iter([{"cost": 0.002, **dfs.full_items(body(PAGE))}, TimeoutError("timed out")])

        def live(p, lang):
            got = next(answers)
            if isinstance(got, Exception):
                raise got
            return got
        with mock.patch.object(sc.time, "monotonic", lambda: next(clock)), mock.patch.object(dfs, "compare_live", live):
            sc.work(27, sc.start(27, ["a", "b"])["job"]["id"])
        out = sc.view(27)
        a, b = out["phrases"][0]["live_10"], out["phrases"][1]["live_10"]
        self.assertEqual((a["state"], a["seconds"]), ("measured", 87.3))
        self.assertEqual((b["state"], b["seconds"]), ("error", 150.0))                       # a failed read says how long it waited too
        self.assertIn("TimeoutError", b["detail"])
        self.assertEqual(out["live_read_seconds"], {"reads": [{"phrase": "a", "seconds": 87.3, "state": "measured"},
                                                              {"phrase": "b", "seconds": 150.0, "state": "error"}],
                                                    "longest": 150.0, "cut_off": dfs.LIVE_TIMEOUT_SECONDS})
        self.assertEqual(out["phrases"][0]["queue_10"]["seconds"], 0.4)
        script = _src("scripts", "serp_compare.sh")
        self.assertIn("HOW LONG EACH LIVE READ TOOK", script)
        self.assertIn("longest:", script)

    def test_a_run_that_stopped_answering_is_stale_and_can_be_started_again(self):
        sc.start(27, ["a"])
        self.stored["run"]["job"]["started_at"] = "2026-12-04T20:59:00+00:00"
        out = sc.view(27)
        self.assertEqual((out["in_flight"], out["stale"]), (False, True))
        self.assertEqual(sc.start(27, ["b"])["phrases"][0]["phrase"], "b")

    def test_the_script_and_the_route_do_not_wait_for_the_reads(self):
        script = _src("scripts", "serp_compare.sh")
        self.assertNotIn("-m 280", script)                                                  # the call that read "HTTP 000" after minutes
        self.assertIn("sleep 10", script)
        self.assertLess(script.index("sleep 10"), script.index("unset AK"))                  # the key is dropped only after the last look
        server = _src("core", "api_server.py")
        work = server.split('@app.post("/api/admin/serp-compare/{client_id}/work", dependencies=_admin_only)', 1)[1].split("\n@app.", 1)[0]
        self.assertIn("serp_compare.work(client_id, run)", work)
        self.assertIn("/api/admin/serp-compare/{int(client_id)}/work", _src("core", "serp_compare.py"))
        self.assertEqual(REAL_HAND_OVER.__name__, "_hand_over")


class AHostAboveTheMainDomain(unittest.TestCase):
    def rows(self):
        def page(*domains):
            return [{"position": i + 1, "type": "organic", "domain": d, "url": f"https://{d}/p{i + 1}", "title": f"{d} דף"} for i, d in enumerate(domains)]
        return [sa._position_row("נעלי אנימה", page("a.co.il", "b.co.il", "c.co.il", "d.co.il", "e.co.il", PLATFORM, "f.co.il", MAIN), MAIN, AT),
                sa._position_row("נעליים עם דמויות אנימה", page("a.co.il", "b.co.il", MAIN, "c.co.il", "d.co.il", "e.co.il", PLATFORM), MAIN, AT)]

    def hosts(self, rows):
        pages = {MAIN: "", PLATFORM: f'<link rel="canonical" href="https://{PLATFORM}/">'}        # no redirect, a canonical to itself
        with mock.patch.object(sm, "_fetch_host", lambda url: (200, url, pages[sm.host_of(url)])):
            return sm.read_hosts(MAIN, [], [], sm.same_name(MAIN, sa._seen_domains(rows)))

    def test_the_finding_is_stored_with_the_evidence(self):
        rows = self.rows()
        hosts = self.hosts(rows)
        self.assertIn(PLATFORM, hosts["own"])                              # the client's name on a site-platform address
        finding = sa.build_two_hosts(MAIN, hosts, rows, sa.apply_hosts(rows, hosts, MAIN))
        self.assertEqual(finding["priority"], "top")
        self.assertEqual(finding["outranks_main"], [{"phrase": "נעלי אנימה", "host": PLATFORM, "position": 6, "main_position": 8}])
        other = finding["other_hosts"][0]
        self.assertEqual((other["redirects_to_main"], other["canonical_to_main"], other["self_canonical"]), (False, False, True))

    def test_it_is_the_first_action_of_the_plan_and_the_system_cannot_do_it(self):
        rows = self.rows()
        hosts = self.hosts(rows)
        audit = {"technical": {"two_hosts": sa.build_two_hosts(MAIN, hosts, rows, sa.apply_hosts(rows, hosts, MAIN))}}
        plan = sm.build_strategy([], {}, {"cannibalisation": [{"topic": "t", "pages": [{"url": "u1"}, {"url": "u2"}]}]}, audit,
                                 sm.capabilities("wordpress"), [])["plan_90_days"]
        self.assertEqual((plan[0]["order"], plan[0]["action"], plan[0]["priority"], plan[0]["who_does"]), (1, "redirect_host", "top", "cannot"))
        self.assertIn(PLATFORM, plan[0]["what"])
        self.assertEqual(plan[1]["action"], "fix_cannibalisation")


if __name__ == "__main__":
    unittest.main()
