"""core/google_reviews: the business's Google reviews are READ, never asked for, and nothing of them is stored.

- the place is the one whose own website is the client's site; a place that names another site is not his;
- the place id is the only thing kept, and the next read is one request;
- Google's own summary is asked for; a refusal of that field is read again without it;
- reviews are an Atmosphere read for a client's own place only: prospecting still refuses the tier;
- what the manager is given carries no reviewer name and no link.
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

sys.modules.setdefault("httpx", types.ModuleType("httpx"))

from core import google_reviews as gr          # noqa: E402
from core import places_service as ps          # noqa: E402


def place(pid, site, rating=4.7, count=132, summary=None):
    out = {"id": pid, "displayName": {"text": "Shin Sekai"}, "websiteUri": site, "formattedAddress": "1 Herzl St, Tel Aviv",
           "primaryType": "store", "businessStatus": "OPERATIONAL", "regularOpeningHours": {"openNow": True},
           "rating": rating, "userRatingCount": count, "googleMapsUri": "https://maps.google.com/?cid=1",
           "reviews": [{"rating": 5, "relativePublishTimeDescription": "a week ago", "publishTime": "2026-11-30T10:00:00Z",
                        "originalText": {"text": "Fast delivery,   great service", "languageCode": "en"},
                        "authorAttribution": {"displayName": "Dana L"}, "googleMapsUri": "https://maps.google.com/r/1"},
                       {"rating": 2, "relativePublishTimeDescription": "a month ago",
                        "text": {"text": "The parcel arrived late", "languageCode": "en"},
                        "authorAttribution": {"displayName": "Avi K"}}]}
    if summary:
        out["reviewSummary"] = {"text": {"text": summary}, "disclosureText": {"text": "Summarized with Gemini"}}
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = {n: getattr(gr, n) for n in ("_setting_read", "_setting_write", "_client", "_site", "_search", "_details", "enabled")}
        self.store, self.searches, self.details = {}, [], []
        self.places = {"A": place("A", "https://other.example/"), "B": place("B", "https://www.shin-sekai.co.il/shop")}
        self.refuse_summary = False
        gr._setting_read = lambda key: self.store.get(key)
        gr._setting_write = lambda key, value: self.store.__setitem__(key, value)
        gr._client = lambda cid: {"business_name": "Shin Sekai"}
        gr._site = lambda cid: "https://shin-sekai.co.il"
        gr.enabled = lambda: True

        def search(cid, query):
            self.searches.append(query)
            return [{"id": "A"}, {"id": "B"}]

        def details(cid, pid, fields):
            self.details.append((pid, tuple(fields)))
            if self.refuse_summary and gr.SUMMARY_FIELD in fields:
                raise ps.PlacesError("Places place_details HTTP 400: unknown field")
            return self.places[pid]

        gr._search, gr._details = search, details

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(gr, name, value)


class TheSearchWeSend(unittest.TestCase):
    """An empty search is ours to rule out first: what we send is one function, and the owner can see it and the answer."""

    def setUp(self):
        self.saved = (ps._post, ps.request_cost, gr.enabled, gr._client, gr._site)
        self.sent, self.costs = [], []
        outer = self

        class Answer:
            status_code = 200
            text = '{"places": [{"id": "X"}]}'

        def post(path, body, mask):
            outer.sent.append((path, dict(body), mask))
            return Answer()

        ps._post = post
        ps.request_cost = lambda sku: (0.1, 0.032)
        plan = types.ModuleType("core.gmail_agent_plan")
        plan.take_places_request = lambda cid, admin_view=False: None
        plan.ADMIN_FEATURE, plan.FEATURE = "admin", "gmail_agent"
        costs = types.ModuleType("core.cost_tracker")
        costs.record_cost = lambda *a, **k: outer.costs.append((a, k))
        self.modules = {n: sys.modules.get(n) for n in ("core.gmail_agent_plan", "core.cost_tracker")}
        sys.modules["core.gmail_agent_plan"], sys.modules["core.cost_tracker"] = plan, costs
        gr.enabled = lambda: True
        gr._client = lambda cid: {"business_name": "  שין   סקאי "}
        gr._site = lambda cid: "https://shin-sekai.co.il"

    def tearDown(self):
        ps._post, ps.request_cost, gr.enabled, gr._client, gr._site = self.saved
        for name, module in self.modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def test_every_search_names_the_region_and_the_language(self):
        body = ps.text_search_body("שין סקאי")
        self.assertEqual(body, {"textQuery": "שין סקאי", "languageCode": "he", "regionCode": "IL", "pageSize": ps.MAX_RESULTS})
        src = open(ps.__file__, encoding="utf-8").read()
        search = src.split("def search_text(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("body = text_search_body(query, language, center, radius_m)", search)   # the one body, not a second copy
        self.assertNotIn("includePureServiceAreaBusinesses", search)                         # the trace only, until run live

    def test_the_trace_shows_each_body_and_each_raw_answer_and_stores_nothing(self):
        stored = []
        saved_write, gr._setting_write = gr._setting_write, lambda key, value: stored.append(key)
        try:
            got = gr.trace(27)
        finally:
            gr._setting_write = saved_write
        self.assertEqual(got["searched_for"], "שין סקאי")
        self.assertEqual(got["we_send"], {"regionCode": "IL", "languageCode": "he"})
        runs = {r["variant"]: r for r in got["runs"]}
        self.assertEqual(list(runs), ["as_sent_today", "as_sent_today_with_names", "without_region_and_language",
                                      "with_businesses_that_show_no_address"])
        exact = runs["as_sent_today"]
        self.assertEqual(exact["body"], ps.text_search_body("שין סקאי"))               # what read() sends, to the letter
        self.assertEqual(exact["field_mask"], "places.id")
        self.assertEqual(exact["raw_response"], '{"places": [{"id": "X"}]}')           # as it came back
        self.assertEqual(exact["url"], "https://places.googleapis.com/v1/places:searchText")
        bare = runs["without_region_and_language"]["body"]
        self.assertNotIn("regionCode", bare)
        self.assertNotIn("languageCode", bare)
        self.assertIs(runs["with_businesses_that_show_no_address"]["body"]["includePureServiceAreaBusinesses"], True)
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(len(self.costs), 4)                                           # metered like any request
        self.assertEqual(stored, [])                                                   # not even the place id
        self.assertNotIn("Api-Key", str(got))
        self.assertNotIn("key", " ".join(k.lower() for r in got["runs"] for k in r))   # no key in what is returned

    def test_a_failed_request_is_shown_not_raised(self):
        def boom(path, body, mask):
            raise RuntimeError("down")
        ps._post = boom
        got = gr.trace(27, query="Shin Sekai Tel Aviv")
        self.assertEqual(got["searched_for"], "Shin Sekai Tel Aviv")
        self.assertTrue(all("RuntimeError: down" in r["error"] for r in got["runs"]))

    def test_the_route_is_the_admin_keys_and_the_script_reads_the_key_one_way(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        server = open(os.path.join(root, "core", "api_server.py"), encoding="utf-8").read()
        self.assertIn('@app.post("/api/admin/reviews/trace", dependencies=[Depends(_require_admin_key)])', server)
        script = open(os.path.join(root, "scripts", "reviews_trace.sh"), encoding="utf-8", newline="").read()
        self.assertNotIn("\r", script)
        self.assertIn("load_admin_key", script)
        self.assertIn("/api/admin/reviews/trace", script)


class Finding(Base):
    def test_the_place_is_the_one_that_names_the_clients_site(self):
        got = gr.read(27)
        self.assertTrue(got["available"])
        self.assertEqual((got["place_id"], got["matched_by"]), ("B", "site"))
        self.assertEqual((got["rating"], got["ratings_count"]), (4.7, 132))
        self.assertEqual(self.searches, ["Shin Sekai"])

    def test_only_the_place_id_is_kept_and_the_next_read_is_one_request(self):
        gr.read(27)
        self.assertEqual(list(self.store), ["google_place:27"])
        self.assertEqual(sorted(self.store["google_place:27"]), ["at", "matched_by", "place_id"])
        self.searches.clear(); self.details.clear()
        gr.read(27)
        self.assertEqual(self.searches, [])
        self.assertEqual([d[0] for d in self.details], ["B"])

    def test_a_place_that_names_another_site_is_not_his(self):
        self.places["B"] = place("B", "https://someone-else.example")
        got = gr.read(27)
        self.assertEqual((got["available"], got["why"]), (False, "no_site_match"))
        self.assertEqual(self.store, {})

    def test_a_profile_the_owner_named_is_his_even_without_a_site(self):
        self.places["A"] = place("A", "")
        got = gr.read(27, query="Shin Sekai Tel Aviv", by_owner=True)
        self.assertEqual((got["place_id"], got["matched_by"]), ("A", "owner"))
        self.assertEqual(self.searches, ["Shin Sekai Tel Aviv"])

    def test_no_key_no_name_nothing_found_and_a_failure_never_raise(self):
        gr.enabled = lambda: False
        self.assertEqual(gr.read(27), {"available": False, "why": "no_key"})
        gr.enabled = lambda: True
        gr._client = lambda cid: {}
        self.assertEqual(gr.read(27)["why"], "no_name")
        gr._client = lambda cid: {"business_name": "X"}
        gr._search = lambda cid, q: []
        self.assertEqual(gr.read(27)["why"], "not_found")
        gr._search = lambda cid, q: (_ for _ in ()).throw(RuntimeError("boom"))
        self.assertEqual(gr.read(27)["why"], "failed")

    def test_the_domain_ignores_www_scheme_and_path(self):
        self.assertEqual(gr.domain("https://www.Shin-Sekai.co.il/shop?x=1"), "shin-sekai.co.il")
        self.assertEqual(gr.domain("shin-sekai.co.il"), "shin-sekai.co.il")
        self.assertEqual(gr.domain(""), "")


class GoogleSummary(Base):
    def test_it_is_asked_for_and_reported_when_it_comes_back(self):
        self.places["B"] = place("B", "https://shin-sekai.co.il", summary="People like the fast delivery")
        got = gr.read(27)
        self.assertIn(gr.SUMMARY_FIELD, self.details[-1][1])
        self.assertEqual(got["google_summary"], "People like the fast delivery")
        self.assertEqual(got["google_summary_disclosure"], "Summarized with Gemini")

    def test_absent_means_the_manager_summarises_himself(self):
        got = gr.read(27)
        self.assertEqual(got["google_summary"], "")
        self.assertTrue(got["google_summary_asked"])
        self.assertIn("YOUR reading", gr.for_prompt(got)["rule"])

    def test_a_refusal_of_the_field_is_read_again_without_it(self):
        self.refuse_summary = True
        got = gr.read(27)
        self.assertTrue(got["available"])
        self.assertFalse(got["google_summary_asked"])
        self.assertNotIn(gr.SUMMARY_FIELD, self.details[-1][1])


class WhatTheManagerGets(Base):
    def test_no_reviewer_name_no_link_no_place_id(self):
        import json
        text = json.dumps(gr.for_prompt(gr.read(27)), ensure_ascii=False)
        for word in ("Dana", "Avi K", "maps.google", '"place_id"', "Herzl"):
            self.assertNotIn(word, text)
        self.assertIn("Fast delivery, great service", text)
        self.assertIn("The parcel arrived late", text)

    def test_nothing_read_gives_him_nothing(self):
        self.assertEqual(gr.for_prompt({"available": False, "why": "not_found"}), {})
        self.assertEqual(gr.for_prompt({}), {})


class TheTier(unittest.TestCase):
    def test_reviews_are_priced_only_for_a_named_details_read(self):
        self.assertEqual(ps.sku_for("place_details", list(gr.BASE_FIELDS) + [gr.SUMMARY_FIELD], atmosphere=True),
                         "place_details_enterprise_atmosphere")
        self.assertEqual(ps.request_cost("place_details_enterprise_atmosphere")[1], 0.025)
        with self.assertRaises(ps.PlacesError):
            ps.sku_for("place_details", ["reviews"])                       # prospecting never reads them
        with self.assertRaises(ps.PlacesError):
            ps.sku_for("text_search", ["places.reviews"], atmosphere=True)  # and never in a search
        self.assertEqual(ps.sku_for("text_search", ["places.id"]), "text_search_ids_only")

    def test_the_module_stores_nothing_but_the_id(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core", "google_reviews.py"), encoding="utf-8").read()
        self.assertEqual(src.count("_setting_write("), 2)                  # the door, and _remember
        self.assertNotIn("log_activity", src)
        self.assertNotIn("client_activity", src)


if __name__ == "__main__":
    unittest.main()
