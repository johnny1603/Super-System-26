"""The SEO audit (2026-12-03, core/seo_audit, docs/SEO-AUDIT.md).

Its only input is a client id. These tests hold the owner's rules: nothing is
asked of anyone; a figure that was not measured is said as missing and never
filled in; our own "not sent" is never the vendor's "refused"; Hebrew volumes
come from Keyword Planner; a phrase the site was not found for is "not
ranking", never a position; the real page-one occupants are reported beside
the competitors the client named; a strategy without a dated abandon condition
is refused; the internal estimate never reaches the client.

Stdlib only, no network. Run from the repo root:
    python -I -B tests/test_seo_audit.py -v
    python -I -B tests/test_seo_audit.py --show [path.html]   # prints a sample of what the client reads
    python -I -B tests/test_seo_audit.py --sample [path.html] # writes docs/seo-audit-sample.html: a business that ranks
                                                              # for some phrases and not for others, and the chat lines
"""
import json
import os
import sys
import types
import unittest
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SESSION_SECRET_KEY", "test-only-not-a-secret")

for _name, _attrs in (("anthropic", {"Anthropic": lambda *a, **k: None}), ("httpx", {}),
                      ("supabase", {"create_client": lambda *a, **k: None})):
    if _name not in sys.modules:
        _stub = types.ModuleType(_name)
        _stub.__dict__.update(_attrs)
        sys.modules[_name] = _stub

from core import claude_json, client_language, client_speech, dataforseo_budget as budget     # noqa: E402
from core import dataforseo_connector as dfs, organic_plan, pagespeed, seo_audit as sa, seo_report   # noqa: E402

PHRASES = ["נעלי כלה", "נעלי כלה בעיצוב אישי", "נעלי כלה נוחות", "נעליים לחתונה תל אביב"]
BY = (date.today() + timedelta(days=90)).isoformat()


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def serp(*rows):
    return [{"position": n, "type": kind, "domain": domain, "url": f"https://{domain}/p", "title": f"{domain} כותרת"}
            for n, kind, domain in rows]


class Base(unittest.TestCase):
    def setUp(self):
        self.store, self.calls, self.alerts, self.found = {}, [], [], []
        self.flight, self.not_ready = {}, {}          # audits in flight; phrase -> (the vendor's code, its words) while not ready
        self.said = []                                # (client, line) posted in the website specialist's chat
        self.promises = []                            # (client, "made" | "kept") handed to the promise watcher
        self.serps = {
            "נעלי כלה": serp((1, "organic", "bigshoes.co.il"), (2, "paid", "ads.co.il"), (3, "organic", "bridal.co.il"),
                             (4, "organic", "www.noa-shoes.co.il"), (5, "organic", "zap.co.il")),
            "נעלי כלה בעיצוב אישי": serp((1, "organic", "noa-shoes.co.il"), (2, "organic", "bridal.co.il")),
            "נעלי כלה נוחות": serp((1, "organic", "bigshoes.co.il"), (2, "organic", "bridal.co.il")),
            "נעליים לחתונה תל אביב": serp((1, "organic", "bigshoes.co.il")),
        }
        self.refs = {"noa-shoes.co.il": ["blog-a.co.il"], "bigshoes.co.il": ["blog-a.co.il", "mag.co.il", "wed.co.il"],
                     "bridal.co.il": ["mag.co.il", "forum.co.il"], "zap.co.il": ["x.co.il"]}
        self.planner = ({"נעלי כלה": {"volume": 5400}, "נעלי כלה נוחות": {"volume": 320}},
                        {"source": "google_keyword_planner", "state": "answered"})
        self.strategy = {"winnable": [{"phrase": "נעלי כלה בעיצוב אישי", "why": "האתר כבר במקום הראשון, שומרים עליו"},
                                      {"phrase": "נעלי כלה נוחות", "why": "320 חיפושים בחודש ושני אתרים בלבד מעליכם"}],
                         "not_worth": [{"phrase": "נעלי כלה", "why": "אתרים גדולים מחזיקים את העמוד הראשון"}],
                         "steps": [{"what": "דף ייעודי לנעלי כלה נוחות", "why": "אין היום דף שעונה על החיפוש הזה"}],
                         "internal_months": 4, "abandon": {"condition": "אם אף ביטוי לא זז מקום אחד.", "by": BY}}
        patches = [(sa, "_db", None), (sa, "stored", lambda cid: dict(self.store.get(cid) or {})),
                   (sa, "_store", lambda cid, value: self.store.__setitem__(cid, value)),
                   (sa, "_pending", lambda cid: self.flight.get(int(cid)) or {}),
                   (sa, "_store_pending", lambda cid, value: self.flight.pop(int(cid), None) if value is None
                    else self.flight.__setitem__(int(cid), value)),
                   (sa, "_pending_clients", lambda: sorted(self.flight)),
                   (sa, "_say", lambda cid, text: self.said.append((cid, text)) or True),
                   (sa, "_promise", lambda cid, made: self.promises.append((cid, "made" if made else "kept"))),
                   (sa, "_domain", lambda cid: "noa-shoes.co.il"), (sa, "_grounding", lambda cid: {"business": {"name": "נועה"}}),
                   (sa, "_agreed", lambda cid: PHRASES[:2]),
                   (sa, "_believed", lambda cid: [{"name": "סטודיו לילי", "domain": "lily-studio.co.il"},
                                                  {"name": "ברידל", "domain": "bridal.co.il"}]),
                   (sa, "_zone", lambda cid: "Asia/Jerusalem"), (sa, "_alert", self.alerts.append),
                   (sa, "_fetch", self.fetch),
                   # the reviewer and the hosts read have their own tests (tests/test_seo_method.py, test_seo_review.py)
                   (sa, "_review", lambda cid, audit: {"passed": True, "reasons": []}),
                   (sa, "_own_hosts", lambda cid, domain, pages: {"main": domain, "own": [domain], "rows": []}),
                   (sa, "_store_held", lambda cid, audit: self.store.__setitem__(f"held:{cid}", audit)),
                   # these tests are the QUEUED way of reading; the live way and the agreement check: class LiveMode below
                   # ...read ONCE a phrase: the plumbing. Three reads and the decision from them: class ThreeReads below
                   (sa, "_position_mode", lambda: "queued"), (sa, "READS_PER_PHRASE", 1), (sa, "READ_GAP_MINUTES", 0),
                   (seo_report, "coverage", lambda cid: {"readable": True, "covered": True}),
                   (dfs, "enabled", lambda: True), (dfs, "queue_positions", self.queue), (dfs, "collect_positions", self.collected),
                   (dfs, "page_check", self.page_check), (dfs, "summary", self.summary),
                   (dfs, "referring_domains", self.referring), (dfs, "keyword_volumes", self.paid_volumes),
                   (dfs, "ranked_keywords", self.ranked),
                   (dfs, "queue_crawl", self.crawl_post), (dfs, "crawl_state", self.crawl_look),
                   (dfs, "crawl_pages", self.crawl_rows), (dfs, "crawl_broken_links", self.crawl_broken),
                   (dfs, "bulk_link_counts", self.bulk), (sa, "_crawl_cap", lambda cid: 300),
                   (sa, "_ledger_today", lambda cid: {"day_utc": "2026-12-04", "usd": 0.31, "cap_usd": 3.0}),
                   (organic_plan, "_planner_volumes", lambda cid, words, **k: self.calls.append(("planner", tuple(words))) or self.planner),
                   (organic_plan, "_business", lambda cid: {"name": "נועה"}),
                   (pagespeed, "measure", lambda url, strategy="mobile": {"score": 61, "lcp_ms": 3900, "strategy": strategy}),
                   (claude_json, "safe_claude_json_call", self.model),
                   (client_language, "resolve", lambda cid, lang=None: lang or "he")]
        self.saved = [(module, name, getattr(module, name)) for module, name, _ in patches]
        for module, name, value in patches:
            if value is not None:
                setattr(module, name, value)

    def tearDown(self):
        for module, name, value in self.saved:
            setattr(module, name, value)

    # the seams
    def fetch(self, url):
        self.calls.append(("fetch", url))
        if url.endswith("robots.txt"):
            return 200, "User-agent: *\nSitemap: https://noa-shoes.co.il/sitemap.xml"
        return 200, "<urlset><url><loc>https://noa-shoes.co.il/about</loc></url><url><loc>https://other.co.il/x</loc></url></urlset>"

    def queue(self, phrase, lang="he", client_id=None, depth=10):
        """The vendor's queue: the read is POSTED (and billed) here."""
        self.calls.append(("serp", phrase, lang, client_id, depth))
        answer = self.serps[phrase]
        if isinstance(answer, Exception):
            raise answer
        return {"id": "task-" + phrase, "cost": 0.006}

    def collected(self, task_id, client_id=None):
        """One free look at a posted read; ready at once unless the test holds it back."""
        self.calls.append(("collect", task_id, client_id))
        phrase = task_id[5:]
        if phrase in self.not_ready:
            code, said = self.not_ready[phrase]
            return {"ready": False, "code": code, "said": said, "waiting": code in dfs.QUEUE_WAITING}
        return {"ready": True, "rows": self.serps[phrase]}

    def page_check(self, url, client_id=None):
        self.calls.append(("page", url, client_id))
        return {"url": url, "status_code": 200, "title": "נועה", "description": "", "canonical": url, "h1": ["x"],
                "checks": {"no_description": True, "no_title": False, "broken_links": url.endswith("/about")}}

    def summary(self, domain, client_id=None):
        self.calls.append(("summary", domain, client_id))
        return {"backlinks": 14, "referring_domains": 6}

    def referring(self, domain, client_id=None, limit=100):
        self.calls.append(("refs", domain, client_id))
        answer = self.refs[domain]
        if isinstance(answer, Exception):
            raise answer
        return [{"domain": d, "rank": 100 - n} for n, d in enumerate(answer)]

    # the whole-site crawl and the link totals (their answers are set per test; the defaults are a small healthy site)
    crawl_answer = None           # an Exception = the crawl was not posted
    crawl_finished = True
    crawl_site = [{"url": "https://noa-shoes.co.il/", "status_code": 200, "click_depth": 0, "links_in": 3, "links_out": 5, "orphan": False},
                  {"url": "https://noa-shoes.co.il/shop", "status_code": 200, "click_depth": 1, "links_in": 9, "links_out": 4, "orphan": False},
                  {"url": "https://noa-shoes.co.il/old-sale", "status_code": 200, "click_depth": 5, "links_in": 0, "links_out": 2, "orphan": None},
                  {"url": "https://noa-shoes.co.il/unknown", "status_code": 200, "click_depth": None, "links_in": None, "links_out": None,
                   "orphan": None}]
    link_totals = {"bigshoes.co.il": {"backlinks": 900, "referring_domains": 120}, "bridal.co.il": {"backlinks": 40, "referring_domains": None}}

    def crawl_post(self, domain, client_id=None, max_pages=300):
        self.calls.append(("crawl_post", domain, client_id, max_pages))
        if isinstance(self.crawl_answer, Exception):
            raise self.crawl_answer
        return {"id": "0a1b2c3d-crawl", "cost": None, "max_pages": max_pages}

    def crawl_look(self, task_id, client_id=None):
        self.calls.append(("crawl_state", task_id, client_id))
        return {"finished": self.crawl_finished, "progress": "finished" if self.crawl_finished else "in_progress",
                "pages_crawled": 4, "pages_in_queue": 0, "max_pages": 300}

    def crawl_rows(self, task_id, client_id=None, max_pages=300):
        self.calls.append(("crawl_pages", task_id, client_id))
        return [dict(r) for r in self.crawl_site]

    def crawl_broken(self, task_id, client_id=None):
        self.calls.append(("crawl_links", task_id, client_id))
        return [{"from": "https://noa-shoes.co.il/shop", "to": "https://noa-shoes.co.il/gone", "status_code": 404}]

    def bulk(self, domains, client_id=None):
        self.calls.append(("bulk", tuple(domains), client_id))
        if isinstance(self.link_totals, Exception):
            raise self.link_totals
        return {d: self.link_totals[d] for d in domains if d in self.link_totals}

    def ranked(self, domain, lang="he", client_id=None, limit=10):
        self.calls.append(("ranked", domain, client_id))
        return list(self.found)

    def paid_volumes(self, *a, **k):
        self.calls.append(("PAID_VOLUMES", a))
        return {}

    def model(self, system, user, **kw):
        self.calls.append(("model", "strategy" if "abandon" in system else "phrases"))
        if "abandon" in system:
            self.strategy_payload = user
            return self.strategy
        return {"phrases": [{"phrase": PHRASES[2], "why": "מה שכלה מחפשת"}, {"phrase": PHRASES[3], "why": "העסק בתל אביב"},
                            {"phrase": PHRASES[0], "why": "כפול"}]}


class TheOnlyInputIsTheClient(Base):
    def test_run_takes_a_client_id_and_derives_everything(self):
        import inspect
        self.assertEqual(list(inspect.signature(sa.run).parameters), ["client_id", "lang"])
        audit = sa.run(27)
        self.assertEqual(audit["domain"], "noa-shoes.co.il")
        self.assertEqual([r["phrase"] for r in audit["phrases"]["rows"]], PHRASES)             # agreed first, then derived, no double
        self.assertEqual([r["origin"] for r in audit["phrases"]["rows"]], ["agreed", "agreed", "derived", "derived"])
        self.assertTrue(all(c[3] == 27 for c in self.calls if c[0] == "serp"))                  # every paid call is this client's
        self.assertEqual({c[2] for c in self.calls if c[0] in ("page", "summary", "refs", "ranked")}, {27})

    def test_phrases_the_site_already_appears_for_are_audited_too(self):
        # the owner, 2026-12-03: a site is not always starting from zero
        self.found = [{"keyword": "ציור על נעליים", "position": 7, "url": "x"}, {"keyword": "נעל בעיצוב אישי", "position": 2, "url": "x"},
                      {"keyword": PHRASES[0], "position": 4, "url": "x"}, {"keyword": "בלי מיקום", "position": None}]
        self.serps.update({"ציור על נעליים": serp((7, "organic", "noa-shoes.co.il")), "נעל בעיצוב אישי": serp((2, "organic", "noa-shoes.co.il"))})
        audit = sa.run(27)
        rows = [(r["phrase"], r["origin"]) for r in audit["phrases"]["rows"]]
        self.assertEqual(rows[:4], [(PHRASES[0], "agreed"), (PHRASES[1], "agreed"), ("נעל בעיצוב אישי", "found"), ("ציור על נעליים", "found")])
        live = {r["phrase"]: r.get("position") for r in audit["positions"]}
        self.assertEqual((live["נעל בעיצוב אישי"], live["ציור על נעליים"]), (2, 7))             # measured live, not copied from the list
        cells = {r["cells"][0]: r["cells"][1] for r in sa.client_view(27)["sections"][0]["rows"]}
        self.assertEqual(cells["נעל בעיצוב אישי"], sa.t("origin_found", "he"))

    def test_no_client_route_or_card_asks_for_a_keyword_a_domain_or_a_competitor(self):
        server = _src("core", "api_server.py")
        for route in ("/api/client/seo-audit", "/api/client/seo-audit/view", "/api/admin/seo-audit/run/{client_id}"):
            body = server.split(f'"{route}"', 1)[1].split("\n@app.", 1)[0]
            signature = body.split("):", 1)[0]
            for asked in ("keyword", "domain", "competitor", "phrase", "url"):
                self.assertNotIn(asked, signature, (route, asked))
        self.assertNotIn("dataforseo_probe", _src("core", "seo_audit.py").split('"""', 2)[2])
        for name in ("agent_actions.py", "seo_report_actions.py", "organic_plan_actions.py"):
            self.assertNotIn("probe_call", _src("core", name))

    def test_it_refuses_by_name_before_any_paid_call(self):
        for patch, code in (((seo_report, "coverage", lambda cid: {"readable": True, "covered": False}), "not_covered"),
                            ((dfs, "enabled", lambda: False), "connector_off"), ((sa, "_domain", lambda cid: ""), "no_site")):
            module, name, value = patch
            before = getattr(module, name)
            setattr(module, name, value)
            try:
                with self.assertRaises(sa.AuditError) as caught:
                    sa.run(27)
                self.assertEqual(caught.exception.code, code)
            finally:
                setattr(module, name, before)
        self.assertEqual(self.calls, [])


class WhatTheReportWillShowIsMeasuredFirst(Base):
    """The owner, 2026-12-04: before the report is redesigned, the audit measures everything it will show."""

    def test_every_figure_carries_its_source_and_israel_time(self):
        from core import clock
        figure = sa.fig("measured", 5, "links", "2026-12-04T10:00:00+00:00")
        self.assertEqual(figure["source"], "links")
        self.assertIsNone(sa.fig("refused", 5, "links")["value"])                      # a value exists only when measured
        audit = sa.run(27)
        if clock._zone("Asia/Jerusalem") is None:
            # a machine with no zone database cannot say Israel time: it says nothing, never UTC under Israel's name
            self.assertEqual((figure["at_israel"], audit["built_at_israel"]), ("", ""))
        else:
            self.assertEqual(figure["at_israel"], "2026-12-04T12:00:00+02:00")
            self.assertTrue(audit["built_at_israel"].endswith(("+02:00", "+03:00")))
        self.assertIn("at_israel", audit["positions"][0])

    def test_the_last_twelve_months_and_the_paid_click_range_come_from_the_same_planner_call(self):
        months = [{"year": 2025 + (m + 10) // 12, "month": (m + 10) % 12 + 1, "searches": 100 + m} for m in range(13)]
        self.planner = ({"נעלי כלה": {"volume": 5400, "monthly": months, "low_bid": 1.2, "high_bid": 4.5},
                         "נעלי כלה נוחות": {"volume": 320, "monthly": [], "low_bid": None, "high_bid": None}},
                        {"source": "google_keyword_planner", "state": "answered", "currency": "ILS"})
        rows = {r["phrase"]: r for r in sa.run(27)["phrases"]["rows"]}
        monthly = rows["נעלי כלה"]["monthly"]
        self.assertEqual((monthly["state"], monthly["source"], len(monthly["value"])), ("measured", "keyword_planner", 12))
        self.assertEqual(monthly["value"][-1], months[-1])                              # the latest twelve, oldest first
        self.assertEqual(rows["נעלי כלה"]["paid_click"]["value"], {"low": 1.2, "high": 4.5, "currency": "ILS"})
        self.assertEqual((rows["נעלי כלה נוחות"]["monthly"]["state"], rows["נעלי כלה נוחות"]["paid_click"]["state"]), ("no_data", "no_data"))
        self.assertEqual(rows[PHRASES[1]]["monthly"]["state"], "no_data")              # Google gave nothing: said, never filled in
        self.assertEqual(len([c for c in self.calls if c[0] == "planner"]), 1)
        self.assertEqual([c for c in self.calls if c[0] == "PAID_VOLUMES"], [])

    def test_a_planner_that_did_not_answer_leaves_every_month_not_measured(self):
        self.planner = ({}, {"state": "refused", "error": "Google said no"})
        row = sa.run(27)["phrases"]["rows"][0]
        self.assertEqual((row["monthly"]["state"], row["monthly"]["value"], row["paid_click"]["value"]), ("refused", None, None))

    def test_the_whole_site_is_crawled_within_the_page_cap(self):
        crawl = sa.run(27)["site_crawl"]
        self.assertEqual([c for c in self.calls if c[0] == "crawl_post"], [("crawl_post", "noa-shoes.co.il", 27, 300)])
        self.assertEqual((crawl["state"], crawl["pages_crawled"]["value"], crawl["page_cap"], crawl["partial"]), ("measured", 4, 300, False))
        orphans = crawl["orphan_pages"]
        self.assertEqual((orphans["value"], orphans["of"], orphans["urls"]), (1, 3, ["https://noa-shoes.co.il/old-sale"]))   # the page with no figure is not counted
        self.assertEqual(crawl["click_depth"]["value"], {"deepest": 5, "by_depth": {"0": 1, "1": 1, "5": 1}, "deeper_than_3": 1})
        self.assertEqual((crawl["internal_links_in"]["value"]["total"], crawl["internal_links_in"]["of"]), (12, 3))
        self.assertEqual(crawl["broken_internal_links"]["value"], 1)
        self.assertEqual(crawl["broken_internal_links"]["rows"][0]["to"], "https://noa-shoes.co.il/gone")
        self.assertEqual(crawl["pages"][2]["links_in"], 0)                              # per page, as measured

    def test_a_crawl_that_was_not_sent_is_said_and_nothing_is_read_for_it(self):
        self.crawl_answer = budget.NotSent("client_cap")
        audit = sa.run(27)
        crawl = audit["site_crawl"]
        self.assertEqual((crawl["state"], crawl["pages"]), ("not_sent", []))
        self.assertNotIn("orphan_pages", crawl)                                         # no figure at all, never a zero
        self.assertEqual([c for c in self.calls if c[0] in ("crawl_state", "crawl_pages", "crawl_links")], [])
        self.assertTrue(audit["positions"])                                             # the rest of the audit still stands

    def test_a_crawl_the_vendor_returned_nothing_for_is_no_data_never_zero(self):
        self.crawl_site = [{"url": "https://noa-shoes.co.il/", "status_code": 200, "click_depth": None, "links_in": None,
                            "links_out": None, "orphan": None}]
        crawl = sa.run(27)["site_crawl"]
        self.assertEqual((crawl["click_depth"]["state"], crawl["internal_links_in"]["state"]), ("no_data", "no_data"))
        self.assertEqual(crawl["orphan_pages"]["value"], 0)                             # the home page is known: a visit starts there

    def test_the_audit_waits_for_the_crawl_and_closes_it_at_the_bound(self):
        self.crawl_finished = False
        now = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
        before = sa._now
        try:
            sa._now = lambda: now
            sa.start(27)
            self.assertEqual(sa.collect(27)["state"], "waiting")                        # positions are in, the crawl is not
            self.assertEqual(sa.flight_status(27)["site_crawl"]["finished"], False)
            sa._now = lambda: now + timedelta(minutes=sa.COLLECT_BOUND_MINUTES + 1)
            sa.collect(27)
        finally:
            sa._now = before
        crawl = self.store[27]["latest"]["site_crawl"]
        self.assertEqual((crawl["closed_by_bound"], crawl["partial"], crawl["state"]), (True, True, "measured"))

    def test_an_audit_sent_before_the_crawl_existed_still_closes(self):
        # client 27's audit was in flight when this was built: its stored job carries no crawl
        sa.start(27)
        self.flight[27].pop("crawl")
        self.calls.clear()
        sa.collect(27)
        audit = self.store[27]["latest"]
        self.assertEqual((audit["site_crawl"]["state"], audit["site_crawl"]["detail"]), ("not_run", "not_part_of_this_run"))
        self.assertEqual([c for c in self.calls if c[0].startswith("crawl")], [])
        self.assertTrue(sa.client_view(27)["has_audit"])

    def test_who_stands_above_the_client_and_platforms_are_listed_but_never_compared(self):
        self.serps[PHRASES[3]] = serp((1, "organic", "youtube.com"), (2, "organic", "bigshoes.co.il"))
        audit = sa.run(27)
        above = audit["above"]
        self.assertEqual([(r["domain"], r["phrases"], r["comparable"]) for r in above["rows"]],
                         [("bigshoes.co.il", 3, True), ("bridal.co.il", 2, True), ("youtube.com", 1, False)])
        self.assertEqual((above["phrases_checked"], above["rows"][0]["of"]), (4, 4))
        self.assertEqual([c[1] for c in self.calls if c[0] == "bulk"], [("bigshoes.co.il", "bridal.co.il")])   # the platform is not paid for
        ranking = {r["domain"]: r for r in audit["backlinks"]["ranking_above"]}
        self.assertEqual((ranking["bigshoes.co.il"]["links"]["value"], ranking["bigshoes.co.il"]["linking_sites"]["value"]), (900, 120))
        self.assertEqual(ranking["bridal.co.il"]["linking_sites"]["state"], "no_data")  # the figure did not come back
        self.assertNotIn("youtube.com", [c[1] for c in self.calls if c[0] == "refs"])

    def test_link_totals_that_were_not_sent_are_not_measured(self):
        self.link_totals = budget.NotSent("global_cap")
        row = sa.run(27)["backlinks"]["ranking_above"][0]
        self.assertEqual((row["links"]["state"], row["links"]["value"]), ("not_sent", None))

    def test_prospects_carry_a_quality_signal_and_nothing_is_sent(self):
        self.refs["bigshoes.co.il"] = ["blog-a.co.il", "mag.co.il", "facebook.com"] + [f"site{n}.co.il" for n in range(40)]
        links = sa.run(27)["backlinks"]
        self.assertEqual(len(links["gap"]), sa.OUTREACH_ROWS)
        self.assertEqual(sa.OUTREACH_ROWS, 30)
        self.assertNotIn("facebook.com", [g["domain"] for g in links["gap"]])           # a platform is not a prospect
        first = links["gap"][0]
        self.assertEqual((first["domain"], first["quality"]["rank"], first["quality"]["source"]), ("mag.co.il", 100, "links"))
        self.assertIn("spam_score", first["quality"])
        source = _src("core", "seo_audit.py")
        for sender in ("gmail_outreach", "send_outreach", "smtplib"):
            self.assertNotIn(sender, source)

    def test_mobile_speed_of_the_home_page_and_the_landing_pages(self):
        measured = []
        pagespeed.measure = lambda url, strategy="mobile": measured.append((url, strategy)) or {
            "score": 61, "lcp_ms": 3900, "cls": 0.12, "strategy": strategy,
            "field": {"inp": {"percentile": 240, "category": "AVERAGE"}, "scope": "page"} if url.endswith("/") else {}}
        tech = sa.run(27)["technical"]
        pages = tech["speed_pages"]
        self.assertEqual((pages[0]["role"], pages[0]["url"], pages[0]["score"], pages[0]["cls"]), ("home", "https://noa-shoes.co.il/", 61, 0.12))
        self.assertEqual(pages[0]["inp"], {"percentile": 240, "category": "AVERAGE"})
        self.assertEqual(pages[1]["inp"]["state"], "no_data")                           # no real-visitor data: said, never a number
        self.assertLessEqual(len(pages), 1 + sa.SPEED_PAGES)
        self.assertGreater(len(pages), 1)
        self.assertEqual({strategy for _, strategy in measured}, {"mobile"})
        self.assertEqual(sorted(url for url, _ in measured), sorted(p["url"] for p in pages))
        self.assertTrue(all(p["source"] == "page_speed" and p["at"] and "at_israel" in p for p in pages))
        self.assertEqual(tech["mobile_speed"]["value"], 61)                             # the figure the report shows today is unchanged

    def test_a_failed_speed_call_is_not_measured_with_its_reason(self):
        def refuse(url, strategy="mobile"):
            raise pagespeed.NotMeasured("Quota exceeded")
        pagespeed.measure = refuse
        tech = sa.run(27)["technical"]
        self.assertTrue(all(p["state"] == "refused" and p["said"] == "Quota exceeded" and "score" not in p for p in tech["speed_pages"]))
        self.assertEqual((tech["mobile_speed"]["state"], tech["mobile_speed"]["value"]), ("refused", None))

    def test_the_new_measurements_reach_no_client_view_yet(self):
        # item 9: the report template is not touched until the approved design arrives
        sa.run(27)
        text = json.dumps(sa.client_view(27), ensure_ascii=False)
        for internal in ("site_crawl", "speed_pages", "ranking_above", "paid_click", "posted_cost_usd", "old-sale", "spam_score"):
            self.assertNotIn(internal, text)


class TheStatusCommandOnlyReads(Base):
    def test_in_flight_it_reports_what_is_stored_and_calls_nothing(self):
        self.not_ready[PHRASES[2]] = (40602, "Task In Queue.")
        sa.start(27)
        sa.collect(27)
        self.calls.clear()
        status = sa.flight_status(27)
        self.assertEqual(self.calls, [])                                                # no vendor call, no model, no look at the queue
        self.assertEqual((status["state"], status["read_only"]), ("in_flight", True))
        self.assertEqual({k: status["position_reads"][k] for k in ("total", "collected", "waiting", "refused")},
                         {"total": 4, "collected": 3, "waiting": 1, "refused": 0})
        self.assertAlmostEqual(status["posted_cost_usd"]["position_reads"], 0.024)
        self.assertIsNone(status["posted_cost_usd"]["site_crawl"])                      # no cost in the answer: not a figure of ours
        self.assertEqual([p["origin"] for p in status["phrases"]], ["agreed", "agreed", "derived", "derived"])
        self.assertIn(27, self.flight)                                                  # still in flight: the read finished nothing
        self.assertNotIn(27, self.store)

    def test_closed_it_reports_the_run_time_and_sends_nothing(self):
        sa.run(27)
        self.calls.clear()
        status = sa.flight_status(27)
        self.assertEqual((status["state"], self.calls), ("closed", []))
        self.assertIsInstance(status["run_minutes"], float)
        self.assertEqual(status["position_reads"]["collected"], 4)
        self.assertEqual(sa.flight_status(99)["state"], "none")

    def test_the_route_is_admin_only_a_get_and_the_script_never_posts(self):
        server = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/seo-audit/status/{client_id}", dependencies=_admin_only)', server)
        self.assertLess(server.index('"/api/admin/seo-audit/status/{client_id}"'), server.index('"/api/admin/seo-audit/{client_id}"'))
        body = sa.flight_status.__code__.co_names
        for writer in ("_store", "_store_pending", "collect", "_finish", "start", "queue_positions"):
            self.assertNotIn(writer, body)
        script = _src("scripts", "seo_audit_status.sh")
        self.assertNotIn("-X POST", script)
        self.assertNotIn("/run/", script.split("python3", 1)[0])

    def test_the_phrases_come_from_the_client_only(self):
        # no test phrase and no probe can reach an audit's phrase list
        source = _src("core", "seo_audit.py")
        self.assertNotIn("import dataforseo_probe", source)
        self.assertEqual({r["origin"] for r in sa.run(27)["phrases"]["rows"]} - {"agreed", "found", "derived"}, set())


class SourceDiscipline(Base):
    def test_hebrew_volumes_are_keyword_planners_never_the_paid_source(self):
        audit = sa.run(27)
        self.assertEqual([c[0] for c in self.calls if c[0] in ("planner", "PAID_VOLUMES")], ["planner"])
        rows = {r["phrase"]: r["volume"] for r in audit["phrases"]["rows"]}
        self.assertEqual((rows["נעלי כלה"]["state"], rows["נעלי כלה"]["value"], rows["נעלי כלה"]["source"]), ("measured", 5400, "keyword_planner"))
        self.assertEqual((rows[PHRASES[1]]["state"], rows[PHRASES[1]]["value"]), ("no_data", None))   # Google had none: said, not filled

    def test_a_refused_volume_read_is_refused_for_every_phrase_with_googles_words(self):
        self.planner = ({}, {"source": "google_keyword_planner", "state": "refused", "error": "The caller does not have permission"})
        audit = sa.run(27)
        for row in audit["phrases"]["rows"]:
            self.assertEqual((row["volume"]["state"], row["volume"]["value"], row["volume"]["said"]),
                             ("refused", None, "The caller does not have permission"))

    def test_not_ranking_is_never_a_position(self):
        audit = sa.run(27)
        rows = {r["phrase"]: r for r in audit["positions"]}
        self.assertEqual((rows["נעלי כלה"]["state"], rows["נעלי כלה"]["position"]), ("ranking", 4))     # the paid row is not a position; www. is the site
        self.assertEqual(rows[PHRASES[2]]["state"], "not_ranking")
        self.assertNotIn("position", rows[PHRASES[2]])
        view = sa.client_view(27)
        cells = {r["cells"][0]: r["cells"] for r in view["sections"][0]["rows"]}
        self.assertEqual(cells[PHRASES[2]][3], sa.t("not_ranking", "he", n=sa.POSITION_DEPTH))
        self.assertEqual(sa.POSITION_DEPTH, 100)                                # the owner: movement from 80 to 25 must be visible
        self.assertTrue(all(c[4] == 100 for c in self.calls if c[0] == "serp"))
        self.assertNotRegex(cells[PHRASES[2]][3], r"\b101\b|מקום")               # "not found in the first 100", never a made-up place
        self.assertIn(sa.t("summary", "he", r=2, t=4, d=100, at="")[:20], view["summary"])

    def test_our_stop_and_their_refusal_are_never_mixed(self):
        self.serps[PHRASES[2]] = budget.NotSent("client_cap", "x")
        self.serps[PHRASES[3]] = dfs.Refused(40204, "Access denied. Visit Plans and Subscriptions to activate.")
        audit = sa.run(27)
        rows = {r["phrase"]: r for r in audit["positions"]}
        self.assertEqual((rows[PHRASES[2]]["state"], rows[PHRASES[2]]["detail"]), ("not_sent", "client_cap"))
        self.assertEqual((rows[PHRASES[3]]["state"], rows[PHRASES[3]]["detail"]),
                         ("refused", "Access denied. Visit Plans and Subscriptions to activate."))
        cells = {r["cells"][0]: r["cells"][3] for r in sa.client_view(27)["sections"][0]["rows"]}
        self.assertEqual(cells[PHRASES[2]], sa.t("st_not_sent", "he"))
        self.assertIn("Access denied. Visit Plans and Subscriptions to activate.", cells[PHRASES[3]])
        self.assertNotIn("סירב", cells[PHRASES[2]])
        self.assertEqual(audit["page_one"]["phrases_checked"], 2)               # only what was really read is counted

    def test_search_console_is_said_as_not_connected_and_nothing_is_estimated(self):
        audit = sa.run(27)
        self.assertEqual((audit["search_console"]["state"], audit["search_console"]["value"]), ("not_connected", None))
        self.assertEqual(audit["technical"]["indexation"]["state"], "not_connected")
        real = next(s for s in sa.client_view(27)["sections"] if s["key"] == "real")
        self.assertIn(sa.t("st_not_connected", "he"), real["lines"][0])
        self.assertNotRegex(real["lines"][0], r"\d")

    def test_every_measured_figure_has_its_source_and_time_in_the_clients_zone(self):
        sa.run(27)
        view = sa.client_view(27)
        notes = [n for s in view["sections"] for n in s["notes"]]
        self.assertGreaterEqual(len(notes), 5)
        for note in notes:
            self.assertRegex(note, r"\d{2}/\d{2}/\d{4} \d{2}:\d{2} \(")          # a time with its zone label
        self.assertIn(sa.t("src_keyword_planner", "he"), notes[0])
        self.assertRegex(view["by"], r"\(.+\)$")

    def test_a_speed_test_that_gave_nothing_is_not_a_number(self):
        def none(url, strategy="mobile"):
            raise pagespeed.NotMeasured("Quota exceeded")
        pagespeed.measure = none
        audit = sa.run(27)
        self.assertEqual((audit["technical"]["mobile_speed"]["state"], audit["technical"]["mobile_speed"]["value"]), ("refused", None))
        lines = next(s for s in sa.client_view(27)["sections"] if s["key"] == "technical")["lines"]
        self.assertTrue(any("Quota exceeded" in line for line in lines))


class PageOneAndLinks(Base):
    def test_the_real_occupants_beside_the_ones_the_client_named(self):
        one = sa.run(27)["page_one"]
        self.assertEqual([(a["domain"], a["phrases"], a["of"]) for a in one["actual"][:2]],
                         [("bigshoes.co.il", 2, 2), ("bridal.co.il", 2, 2)])     # counted over the two phrases with a measured volume
        self.assertEqual((one["phrases_checked"], one["phrases_counted"]), (4, 2))
        self.assertNotIn("noa-shoes.co.il", [a["domain"] for a in one["actual"]])
        self.assertNotIn("ads.co.il", [a["domain"] for a in one["actual"]])                 # a paid result is not an occupant
        self.assertEqual([b["domain"] for b in one["believed_not_on_page_one"]], ["lily-studio.co.il"])
        # a marketplace on the first page is listed, never a competitor (docs/SEO-METHOD.md)
        self.assertEqual([a["domain"] for a in one["actual_not_named"]], ["bigshoes.co.il"])
        self.assertEqual([(p["domain"], p["kind"]) for p in one["platforms"]], [("zap.co.il", "marketplace")])
        lines = next(s for s in sa.client_view(27)["sections"] if s["key"] == "page_one")["lines"]
        self.assertIn("סטודיו לילי", lines[0])
        self.assertIn("bigshoes.co.il", lines[1])

    def test_a_result_without_its_real_address_is_nobodys(self):
        # measured live 2026-12-03: results came back as google.com with a google.com/goto?url=... link
        wrapped = {"position": 1, "type": "organic", "domain": "google.com", "url": "https://google.com/goto?url=TOKEN", "title": "t"}
        unresolved = {"position": 2, "type": "organic", "domain": None, "url": None, "title": "t", "unresolved": "no_address"}
        self.serps[PHRASES[2]] = [wrapped, unresolved] + serp((3, "organic", "bridal.co.il"))
        self.serps[PHRASES[3]] = [unresolved] + serp((2, "organic", "noa-shoes.co.il"))
        audit = sa.run(27)
        rows = {r["phrase"]: r for r in audit["positions"]}
        self.assertEqual((rows[PHRASES[2]]["state"], rows[PHRASES[2]]["detail"], rows[PHRASES[2]]["hidden"]), ("no_data", "addresses_hidden", 2))
        self.assertNotIn("position", rows[PHRASES[2]])                           # not "not found": the site may be behind one of them
        self.assertEqual((rows[PHRASES[3]]["state"], rows[PHRASES[3]]["position"]), ("ranking", 2))   # found is found
        one = audit["page_one"]
        self.assertFalse([a for a in one["actual"] if "google" in a["domain"]])
        self.assertEqual((one["hidden"], one["phrases_checked"]), (3, 4))
        self.assertIn("bridal.co.il", [h["domain"] for h in rows[PHRASES[2]]["page_one"]])      # the readable rows still count
        view = sa.client_view(27)
        cells = {r["cells"][0]: r["cells"][3] for r in view["sections"][0]["rows"]}
        self.assertEqual(cells[PHRASES[2]], sa.t("hidden_row", "he", n=2))
        self.assertIn(sa.t("page_one_hidden", "he", n=3), next(s for s in view["sections"] if s["key"] == "page_one")["lines"])
        self.assertNotIn("google.com", str(view))

    def test_no_named_competitor_is_said_not_invented(self):
        sa._believed = lambda cid: []
        sa.run(27)
        self.assertEqual(next(s for s in sa.client_view(27)["sections"] if s["key"] == "page_one")["lines"], [sa.t("named_none", "he")])

    def test_the_gap_is_who_links_to_page_one_and_not_to_the_client(self):
        links = sa.run(27)["backlinks"]
        # compared with the domains that stand ABOVE the site (zap.co.il is below it on its one phrase: not read, not paid for)
        self.assertEqual([c[1] for c in self.calls if c[0] == "refs"], ["noa-shoes.co.il", "bigshoes.co.il", "bridal.co.il"])
        self.assertEqual({k: links["gap"][0][k] for k in ("domain", "links_to", "rank")},
                         {"domain": "mag.co.il", "links_to": ["bigshoes.co.il", "bridal.co.il"], "rank": 100})
        self.assertNotIn("blog-a.co.il", [g["domain"] for g in links["gap"]])               # it already links to the client
        self.assertEqual(sa.outreach_list(27)[0], {"site": "mag.co.il", "links_to": ["bigshoes.co.il", "bridal.co.il"]})
        text = " ".join(next(s for s in sa.client_view(27)["sections"] if s["key"] == "links")["lines"])
        self.assertIn("לא קונים קישורים", text)
        self.assertNotRegex(_src("core", "seo_audit.py").split("T = {", 1)[1], r"(?i)buy links[^.]*recommend")

    def test_without_the_clients_own_links_there_is_no_gap(self):
        self.refs["noa-shoes.co.il"] = budget.NotSent("global_cap")
        links = sa.run(27)["backlinks"]
        self.assertEqual((links["gap_state"], links["gap"]), ("not_sent", []))
        self.assertEqual([c[1] for c in self.calls if c[0] == "refs"], ["noa-shoes.co.il"])   # no competitor is read for nothing


class Technical(Base):
    def test_the_pages_are_the_sites_own_and_only_reported_checks_count(self):
        tech = sa.run(27)["technical"]
        urls = [p["url"] for p in tech["pages"]]
        self.assertEqual(urls[0], "https://noa-shoes.co.il/")
        self.assertIn("https://noa-shoes.co.il/about", urls)
        self.assertNotIn("https://other.co.il/x", urls)
        self.assertLessEqual(len(urls), sa.MAX_PAGES)
        self.assertEqual(tech["summary"]["no_description"], {"pages": len(urls), "of": len(urls)})
        self.assertEqual(tech["summary"]["broken_links"]["pages"], 1)
        self.assertNotIn("is_redirect", tech["summary"])                        # the crawl did not report it: nothing is claimed
        self.assertNotIn("no_structured_data", tech["summary"])                 # nor this, until the crawl says so
        # against the sitemap WE read: /about is listed, the home page is not
        self.assertEqual(tech["summary"]["not_in_sitemap"]["of"], len(urls))
        listed = {p["url"]: p["issues"]["not_in_sitemap"] for p in tech["pages"]}
        self.assertEqual((listed["https://noa-shoes.co.il/about"], listed["https://noa-shoes.co.il/"]), (False, True))
        self.assertEqual((tech["robots"]["value"], tech["sitemap"]["value"]), (True, True))
        self.assertEqual({c[1].split("/")[2] for c in self.calls if c[0] == "fetch"}, {"noa-shoes.co.il"})

    def test_missing_structured_data_is_reported_not_buried(self):
        # the owner's live crawl, 2026-12-03: has_micromarkup false
        check = self.page_check
        dfs.page_check = lambda url, client_id=None: {**check(url, client_id), "checks": {"has_micromarkup": False, "no_title": False}}
        tech = sa.run(27)["technical"]
        self.assertEqual(tech["summary"]["no_structured_data"], {"pages": tech["pages_crawled"], "of": tech["pages_crawled"]})
        lines = next(s for s in sa.client_view(27)["sections"] if s["key"] == "technical")["lines"]
        self.assertTrue(any(sa.t("i_no_structured_data", "he") in line for line in lines))

    def test_a_sitemap_not_read_whole_calls_no_page_missing(self):
        self.fetch = lambda url: (200, "User-agent: *" if url.endswith("robots.txt") else
                                  "<sitemapindex><sitemap><loc>https://noa-shoes.co.il/post-sitemap.xml</loc></sitemap></sitemapindex>")
        sa._fetch = self.fetch
        self.assertNotIn("not_in_sitemap", sa.run(27)["technical"]["summary"])

    def test_a_finishing_stage_out_of_time_says_what_was_not_checked(self):
        saved = sa.TIME_BUDGET_SECONDS
        sa.TIME_BUDGET_SECONDS = -1
        try:
            audit = sa.run(27)
        finally:
            sa.TIME_BUDGET_SECONDS = saved
        self.assertTrue(all(p["state"] == "not_run" for p in audit["technical"]["pages"]))
        self.assertEqual([c for c in self.calls if c[0] == "page"], [])
        facts = sa.run_facts(audit)                                              # the owner reads what the run did not get to
        self.assertEqual(facts["pages"]["not_checked_in_this_run"], facts["pages"]["total"])
        self.assertEqual(facts["phrases"], {"total": 4, "checked": 4, "not_checked_in_this_run": 0, "other": 0})
        self.assertEqual((facts["finish_time_budget_seconds"], facts["read_depth"]), (240, 100))
        self.assertIsInstance(facts["seconds"], float)
        view = str(sa.client_view(27))
        self.assertNotIn("seconds", view)                                        # never the client's
        self.assertNotIn("queue", view)
        from core import dataforseo_probe
        self.assertEqual(dataforseo_probe.SERP_DEPTH, sa.POSITION_DEPTH)         # the probe measures the read the audit makes


WAITING = (40602, "Task In Queue.")


class TwoStages(Base):
    """The owner, 2026-12-03: a live read 100 deep took 33 s a phrase. The reads
    are posted to the vendor's queue and collected later; the client never
    meets an audit in flight."""

    def test_an_audit_in_flight_does_not_exist_for_the_client(self):
        self.not_ready = {p: WAITING for p in PHRASES}
        out = sa.run(27)
        self.assertEqual(out["state"], "waiting")
        self.assertEqual(out["run"]["phrases"], {"total": 4, "collected": 0, "waiting": 4, "not_queued": 0})
        self.assertEqual((out["run"]["bound_minutes"], out["run"]["vendor_last_said"]), (180, ["40602: Task In Queue."]))
        self.assertAlmostEqual(out["run"]["queue_cost_usd"], 0.024)
        self.assertNotIn(27, self.store)                                         # nothing was stored as an audit
        self.assertEqual(sa.client_view(27), {"has_audit": False})               # not there yet: no empty box, no half report
        self.assertEqual(sa.status(27), {"available": True, "has_audit": False})
        self.assertEqual(sa.prompt_block(27), {})
        self.assertFalse(sa.has_audit(27))
        self.assertEqual([c[0] for c in self.calls if c[0] in ("page", "summary", "refs", "model")], ["model"])   # only the phrases were derived
        with self.assertRaises(sa.AuditError) as caught:                         # and it is not sent twice
            sa.start(27)
        self.assertEqual(caught.exception.code, "in_flight")
        from core import admin_service, agent_base
        saved, alerts = (admin_service.get_setting, agent_base.agent_alert), []
        admin_service.get_setting = lambda key, default=None: True
        agent_base.agent_alert = lambda source, lines: alerts.extend(lines)
        try:
            self.assertEqual(organic_plan.audit_gate(27, "he"), organic_plan.TEXT["audit_first"]["he"])   # targets still wait
        finally:
            admin_service.get_setting, agent_base.agent_alert = saved
        self.assertEqual(alerts, [])                                             # in flight is not the owner's to start again
        self.not_ready = {}
        done = sa.collect(27)
        self.assertEqual((done["state"], self.flight), ("complete", {}))
        self.assertTrue(sa.client_view(27)["has_audit"])
        self.assertEqual(done["run"]["queue"]["closed_by_bound"], 0)

    def test_the_client_is_told_once_that_it_started_and_once_that_it_is_ready(self):
        # the owner, 2026-12-03: one calm line at sending, then silence until the report is there
        self.not_ready = {p: WAITING for p in PHRASES}
        sa.run(27)
        self.assertEqual(self.said, [(27, sa.T["told_sent"]["he"])])
        for _ in range(4):                                                       # however often the scheduler looks: silence
            sa.collect_due()
        with self.assertRaises(sa.AuditError):
            sa.start(27)
        self.assertEqual(len(self.said), 1)
        self.assertEqual(sa.client_view(27), {"has_audit": False})               # told that it started; still nothing half-built to read
        self.not_ready = {}
        sa.collect_due()
        self.assertEqual(self.said[1:], [(27, sa.T["told_ready"]["he"] + " [[go:organic_report]]")])   # with the way to the report itself
        self.assertTrue(self.store[27]["latest"])                                # the notice comes after the report is stored
        # a re-run: the client already holds a whole report, so nothing is said at sending; one line when it is updated
        self.not_ready = {p: WAITING for p in PHRASES}
        sa.run(27)
        self.assertEqual(len(self.said), 2)
        self.not_ready = {}
        sa.collect(27)
        self.assertEqual(self.said[2:], [(27, sa.T["told_updated"]["he"] + " [[go:organic_report]]")])

    def test_the_line_at_sending_is_a_promise_and_is_watched_like_one(self):
        # the owner, 2026-12-03: a client told "we will update you" must not be left holding it in silence
        self.assertEqual((sa.TOLD_PROMISE_HOURS, sa.PROMISE_TOPIC), (24, "seo_audit_report"))
        self.not_ready = {p: WAITING for p in PHRASES}
        sa.run(27)
        self.assertEqual(self.promises, [(27, "made")])
        self.not_ready = {}
        sa.collect(27)
        self.assertEqual(self.promises, [(27, "made"), (27, "kept")])              # kept by the report line reaching the chat
        self.not_ready = {p: WAITING for p in PHRASES}
        sa.run(27)                                                               # a re-run: nothing was told, nothing is promised
        self.assertEqual(self.promises.count((27, "made")), 1)

    def test_a_dropped_audit_leaves_the_promise_open_for_the_watcher(self):
        def boom(*a, **k):
            raise RuntimeError("down")
        saved, sa.build_technical = sa.build_technical, boom
        try:
            sa.start(27)
            for _ in range(sa.FINISH_ATTEMPTS):
                with self.assertRaises(RuntimeError):
                    sa.collect(27)
            sa.collect(27)
        finally:
            sa.build_technical = saved
        self.assertEqual(self.promises, [(27, "made")])                           # never closed: it escalates at its bound
        self.assertEqual(self.said, [(27, sa.T["told_sent"]["he"])])              # and the client is told nothing more

    def test_the_promise_goes_through_the_one_mechanism_that_watches_promises(self):
        from core import manager_initiative as mi
        made, kept, alerts = [], [], []
        saved = (mi.promise_made, mi.promise_kept, sa._alert)
        mi.promise_made = lambda cid, topic, persona, told, due, remedy="", now=None: made.append((cid, topic, persona, due, remedy))
        mi.promise_kept = lambda cid, topic, now=None: kept.append((cid, topic))
        sa._alert = alerts.append
        try:
            real = next(v for m, n, v in self.saved if m is sa and n == "_promise")
            real(27, True)
            real(27, False)
            self.assertEqual(made, [(27, "seo_audit_report", "website", 24 * 3600, made[0][4])])
            self.assertIn("seo_audit_run.sh 27", made[0][4])
            self.assertEqual(kept, [(27, "seo_audit_report")])

            def boom(*a, **k):
                raise RuntimeError("db down")
            mi.promise_made = boom
            real(27, True)                                                       # cannot be recorded: said now, nothing would watch it
            self.assertEqual(len(alerts), 1)
            self.assertIn("could NOT be recorded", alerts[0])
        finally:
            mi.promise_made, mi.promise_kept, sa._alert = saved

    def test_the_line_at_sending_carries_no_number_and_no_progress(self):
        for lang, text in sa.T["told_sent"].items():
            self.assertNotRegex(text, r"\d|%", lang)                             # true at five minutes and at two hours
            self.assertNotRegex(text, r"(?i)minute|hour|דקות|שעות|שעה|heure|ساعة|دقيقة|\\bминут|\\bчас", lang)
            self.assertEqual(client_speech.find(text, lang), [], lang)
        source = _src("core", "seo_audit.py")
        self.assertEqual(source.count('t("told_sent"'), 1)                        # one place says it: start(), a first audit only
        self.assertNotIn("told_failed", source)                                  # the client is never told an audit failed
        self.assertIn('persona_channel("website")', source)                      # in the website specialist's own chat

    def test_a_line_that_cannot_be_posted_never_stops_an_audit(self):
        sa._say = lambda cid, text: False
        self.assertEqual(sa.run(27)["domain"], "noa-shoes.co.il")

    def test_a_rerun_in_flight_leaves_the_previous_report_whole(self):
        sa.run(27)
        before = sa.client_view(27)
        self.serps["נעלי כלה"] = serp((1, "organic", "noa-shoes.co.il"))
        self.not_ready = {p: WAITING for p in PHRASES}
        self.assertEqual(sa.run(27)["state"], "waiting")
        self.assertEqual(sa.client_view(27), before)
        self.assertEqual(len(self.store[27]["history"]), 1)
        self.not_ready = {}
        sa.collect(27)
        self.assertNotEqual(sa.client_view(27)["built_at"], None)
        self.assertEqual(len(self.store[27]["history"]), 2)

    def test_what_came_back_is_kept_and_only_the_rest_is_asked_again(self):
        self.not_ready = {PHRASES[3]: WAITING}
        out = sa.run(27)
        self.assertEqual((out["state"], out["run"]["phrases"]["collected"], out["run"]["phrases"]["waiting"]), ("waiting", 3, 1))
        self.calls.clear()
        self.assertEqual(sa.collect(27)["state"], "waiting")
        self.assertEqual([c[1] for c in self.calls if c[0] == "collect"], ["task-" + PHRASES[3]])
        self.assertEqual([c for c in self.calls if c[0] == "serp"], [])           # nothing is posted (or billed) twice

    def test_the_bound_closes_an_audit_with_what_it_has(self):
        self.assertEqual(sa.COLLECT_BOUND_MINUTES, 180)
        self.not_ready = {PHRASES[2]: WAITING, PHRASES[3]: (40401, "Task Not Found.")}
        self.assertEqual(sa.run(27)["state"], "waiting")
        self.flight[27]["started_at"] = (sa._now() - timedelta(minutes=sa.COLLECT_BOUND_MINUTES - 1)).isoformat()
        self.assertEqual(sa.collect(27)["state"], "waiting")                     # a minute before the bound it still waits
        self.flight[27]["started_at"] = (sa._now() - timedelta(minutes=sa.COLLECT_BOUND_MINUTES + 1)).isoformat()
        done = sa.collect(27)
        self.assertEqual(done["state"], "complete")
        rows = {r["phrase"]: r for r in done["audit"]["positions"]}
        self.assertEqual((rows[PHRASES[2]]["state"], rows[PHRASES[2]]["detail"]), ("not_run", "queue_bound"))
        self.assertEqual((rows[PHRASES[3]]["state"], rows[PHRASES[3]]["detail"]), ("refused", "Task Not Found."))   # their words, not ours
        self.assertEqual(rows[PHRASES[0]]["state"], "ranking")                   # what came back is reported
        self.assertEqual(done["run"]["phrases"], {"total": 4, "checked": 2, "not_checked_in_this_run": 1, "other": 1})
        self.assertEqual((done["run"]["queue"]["closed_by_bound"], done["run"]["queue"]["bound_minutes"]), (1, 180))
        # the owner's open question: send to the LAST read returning (two came back, at the first look)
        self.assertEqual(done["run"]["queue"]["reads_returned"], 2)
        self.assertIsInstance(done["run"]["queue"]["last_returned_minutes"], float)
        self.assertLessEqual(done["run"]["queue"]["first_returned_minutes"], done["run"]["queue"]["last_returned_minutes"])
        view = sa.client_view(27)
        cells = {r["cells"][0]: r["cells"][3] for r in view["sections"][0]["rows"]}
        self.assertEqual(cells[PHRASES[2]], sa.t("st_not_run", "he"))
        self.assertIn("Task Not Found.", cells[PHRASES[3]])
        self.assertNotRegex(str(view), r"queue|bound|\b180\b")                    # the bound is the owner's to see

    def test_a_finishing_stage_that_keeps_failing_is_dropped_and_said(self):
        def boom(*a, **k):
            raise RuntimeError("down")
        saved, sa.build_technical = sa.build_technical, boom
        try:
            sa.start(27)
            for _ in range(sa.FINISH_ATTEMPTS):
                with self.assertRaises(RuntimeError):
                    sa.collect(27)
                self.assertIn(27, self.flight)
            self.assertEqual(sa.collect(27), {"state": "none", "dropped": True})
        finally:
            sa.build_technical = saved
        self.assertEqual((self.flight, self.store), ({}, {}))                    # nothing half-built was kept
        self.assertEqual(len(self.alerts), 1)

    def test_the_scheduler_looks_at_every_audit_in_flight_and_finishes_one_a_call(self):
        self.assertEqual(sa.collect_due(), {"complete": [], "waiting": [], "failed": []})
        self.not_ready = {p: WAITING for p in PHRASES}
        sa.run(27)
        sa.run(31)
        self.assertEqual(sa.collect_due(), {"complete": [], "waiting": [27, 31], "failed": []})
        self.not_ready = {}
        self.assertEqual(sa.collect_due(), {"complete": [27], "waiting": [31], "failed": []})
        self.assertEqual(sa.collect_due(), {"complete": [31], "waiting": [], "failed": []})
        self.assertIn('job seo-audit-collect GET "*/5 * * * *" "/api/seo-audit/collect-due"', _src("scripts", "schedule_jobs.sh"))
        self.assertIn('@app.get("/api/seo-audit/collect-due", dependencies=_admin_only)', _src("core", "api_server.py"))
        for name in ("client_deletion.py", "deletion_guard.py", "admin_service.py"):
            self.assertIn("seo_audit_pending:", _src("core", name), name)

    def test_the_schedule_does_not_send_a_second_audit_over_one_in_flight(self):
        sa.run(27)
        self.store[27]["latest"]["built_at"] = "2026-01-01T00:00:00+00:00"
        rows = [{"key": "seo_audit:27", "value": self.store[27]}]
        query = types.SimpleNamespace(execute=lambda: types.SimpleNamespace(data=rows))
        sa._db = lambda: types.SimpleNamespace(table=lambda t: types.SimpleNamespace(
            select=lambda cols: types.SimpleNamespace(like=lambda col, pattern: query)))
        self.not_ready = {p: WAITING for p in PHRASES}
        self.assertEqual(sa.run_due()["ran"], [27])                              # sent; still in flight
        self.assertEqual(sa.run_due()["failed"], [{"client_id": 27, "why": "in_flight"}])
        self.assertEqual(len([c for c in self.calls if c[0] == "serp"]), 8)       # 4 for the first audit, 4 for the re-run, none after


class TheStrategy(Base):
    def test_it_is_written_from_states_not_from_filled_in_numbers(self):
        sa.run(27)
        self.assertIn('"state": "no_data", "value": null', self.strategy_payload)
        self.assertIn('"state": "not_ranking", "value": null', self.strategy_payload)
        self.assertIn("never fill it in, never estimate it", sa.STRATEGY_SYSTEM)
        self.assertIn("Never suggest buying links", sa.STRATEGY_SYSTEM)

    def test_already_ranking_is_a_first_class_case(self):
        self.assertIn("ALREADY RANKING", sa.STRATEGY_SYSTEM)
        self.assertIn("Never write about a site that already ranks as if it starts from zero", sa.STRATEGY_SYSTEM)
        self.strategy = {**self.strategy, "winnable": [{"phrase": PHRASES[0], "why": "במקום 4, שלושה אתרים מעליו"}]
                         + self.strategy["winnable"], "not_worth": []}
        strategy = sa.run(27)["strategy"]
        kinds = [(w["phrase"], w.get("work"), w.get("position")) for w in strategy["winnable"]]
        # the kind of work comes from the MEASURED position, whatever the model wrote
        self.assertEqual(kinds, [(PHRASES[0], "move_up", 4), (PHRASES[1], "hold", 1), (PHRASES[2], "enter", None)])
        items = next(s for s in sa.client_view(27)["sections"] if s["key"] == "strategy")["blocks"][0]["items"]
        self.assertIn(sa.t("work_move_up", "he", a=4), items[0])
        self.assertIn(sa.t("work_hold", "he"), items[1])
        self.assertIn(sa.t("work_enter", "he", n=100), items[2])

    def test_no_dated_abandon_condition_no_strategy(self):
        for bad in ({"condition": "אם לא זז", "by": ""}, {"condition": "אם לא זז", "by": "בעוד כמה חודשים"},
                    {"condition": "אם לא זז", "by": sa._now().date().isoformat()},
                    {"condition": "אם לא זז", "by": (sa._now().date() + timedelta(days=sa.MAX_DAYS_TO_ABANDON + 1)).isoformat()},
                    {"condition": "", "by": BY}):
            with self.assertRaises(sa.AuditError) as caught:
                sa.clean_strategy({**self.strategy, "abandon": bad}, PHRASES)
            self.assertEqual(caught.exception.code, "abandon_date", bad)
        self.strategy = {**self.strategy, "abandon": {"condition": "אם לא זז", "by": ""}}
        audit = sa.run(27)
        self.assertEqual((audit["strategy"]["state"], audit["strategy"]["reason"]), ("refused", "abandon_date"))
        self.assertEqual(len(self.alerts), 1)
        section = next(s for s in sa.client_view(27)["sections"] if s["key"] == "strategy")
        self.assertEqual((section["lines"], section["blocks"]), ([sa.t("strategy_none", "he")], []))

    def test_only_audited_phrases_and_never_a_promise(self):
        raw = {**self.strategy, "winnable": self.strategy["winnable"] + [{"phrase": "ביטוי שלא נבדק", "why": "x"},
                                                                         {"phrase": PHRASES[3], "why": "נבטיח מקום ראשון"}]}
        kept = sa.clean_strategy(raw, PHRASES)
        self.assertEqual([w["phrase"] for w in kept["winnable"]], [PHRASES[1], PHRASES[2]])

    def test_the_internal_estimate_never_reaches_the_client(self):
        # THE CLOCK IS PINNED, to the two moments that used to fail this test about once in a few dozen runs: the
        # prompt block carries measurement times, and a time such as 07:31:54.012345 holds "4.0" (41.15... holds
        # "1.15"). The hidden figures are looked for in the text WITHOUT its time stamps: a time is not an estimate.
        import re
        stamp = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:?\d{2}|Z)?")
        real = sa._now
        for second, micro in ((54, 12345), (41, 154000)):
            moment = real().replace(second=second, microsecond=micro)
            sa._now = lambda moment=moment: moment
            try:
                self.store.clear()
                audit = sa.run(27)
                self.assertEqual((audit["strategy"]["internal"]["months"], audit["strategy"]["committed_months"]), (4.0, 5.0))   # 4 x 1.15 -> up to the half
                view = sa.client_view(27)
                raw = str(view) + sa.page_html(view) + str(sa.prompt_block(27))
            finally:
                sa._now = real
            self.assertIn(f"{second}.{micro:06d}"[:5], raw)                       # the trap is really in the text
            text = stamp.sub("", raw)
            self.assertIn(sa.t("months", "he", n="5"), text)
            for hidden in ("internal", "buffer", "1.15", "15%", "כ-4 חודשים", "4.0"):
                self.assertNotIn(hidden, text, hidden)
            self.assertIn(sa._day(BY, "he"), text)                               # the abandon date, a real one
            self.assertIn(sa.t("judgment", "he"), text)


class WhatTheClientReads(Base):
    def test_plain_words_in_five_languages_and_no_vendor(self):
        sa.run(27)
        for lang in sa.LANGS:
            view = sa.client_view(27, lang)
            page = sa.page_html(view)
            fixed = " ".join(str(v.get(lang)) for v in sa.T.values())
            for text in (fixed, page):
                self.assertNotRegex(text, r"(?i)dataforseo|semrush|ahrefs|\bserp\b|backlink|\bctr\b|keyword planner|page ?speed insights", lang)
            self.assertEqual(client_speech.find(fixed, lang), [], lang)           # the terms table finds nothing to replace
            self.assertIn('dir="rtl"' if lang in ("he", "ar") else 'dir="ltr"', page)
        self.assertEqual({len(v) for v in sa.T.values()}, {5})
        for key in ("serp", "backlink", "meta_description", "canonical", "sitemap", "robots_file", "indexation"):
            self.assertIn(key, client_speech.TERMS)
            self.assertEqual(set(client_speech.SHORT[key]), set(sa.LANGS))
        self.assertEqual(client_speech.plain("בדקנו את ה-SERP ואת הבאקלינקים", "he").count("SERP"), 0)

    def test_the_page_is_served_without_script_and_only_to_its_client(self):
        server = _src("core", "api_server.py")
        view = server.split('@app.get("/api/client/seo-audit/view")', 1)[1].split("\n@app.", 1)[0]
        self.assertIn("client_id = _require_session(request)", view)
        self.assertIn("headers=seo_report.page_headers()", view)
        sa.run(27)
        self.assertNotIn("<script", sa.page_html(sa.client_view(27)))
        from core import admin_view, chat_parity
        self.assertIn("client_seo_audit_view", admin_view.READ_ENDPOINTS)
        self.assertIn("GET /api/client/seo-audit/view", chat_parity.PARITY)

    def test_only_the_website_specialist_gets_it(self):
        agent = _src("agents", "support_agent.py")
        self.assertEqual(agent.count("seo_audit.prompt_block(client_id)"), 1)
        at = agent.index("seo_audit.prompt_block(client_id)")
        self.assertIn('if persona_id == "website":', agent[at - 500:at])
        sa.run(27)
        self.assertIn("never estimate it", sa.prompt_block(27)["rule"])


class OverTime(Base):
    def test_a_rerun_shows_movement_and_claims_none_without_two_readings(self):
        sa.run(27)
        first = {r["cells"][0]: r["cells"][4] for r in sa.client_view(27)["sections"][0]["rows"]}
        self.assertEqual(set(first.values()), {sa.t("move_first", "he")})
        self.serps["נעלי כלה"] = serp((1, "organic", "bigshoes.co.il"), (2, "organic", "noa-shoes.co.il"))
        self.serps[PHRASES[2]] = serp((7, "organic", "noa-shoes.co.il"))
        self.serps[PHRASES[1]] = serp((1, "organic", "bridal.co.il"))
        self.serps[PHRASES[3]] = budget.NotSent("client_cap")
        sa.run(27)
        moved = {r["cells"][0]: r["cells"][4] for r in sa.client_view(27)["sections"][0]["rows"]}
        self.assertEqual(moved["נעלי כלה"], sa.t("move_up", "he", a=4, b=2))
        self.assertEqual(moved[PHRASES[2]], sa.t("move_in", "he", b=7))
        self.assertEqual(moved[PHRASES[1]], sa.t("move_out", "he", a=1))
        self.assertEqual(moved[PHRASES[3]], "")                                   # not read this time: no movement is claimed
        self.assertEqual(len(self.store[27]["history"]), 2)

    def test_the_schedule_reruns_old_audits_and_never_starts_a_first_one(self):
        sa.run(27)
        self.store[27]["latest"]["built_at"] = "2026-01-01T00:00:00+00:00"
        rows = [{"key": "seo_audit:27", "value": self.store[27]}, {"key": "seo_audit:x", "value": {}}]
        query = types.SimpleNamespace(execute=lambda: types.SimpleNamespace(data=rows))
        sa._db = lambda: types.SimpleNamespace(table=lambda t: types.SimpleNamespace(
            select=lambda cols: types.SimpleNamespace(like=lambda col, pattern: query)))
        self.assertEqual(sa.run_due()["ran"], [27])
        rows[0]["value"] = self.store[27]
        self.assertEqual(sa.run_due(), {"ran": [], "failed": [], "waiting": 0})
        self.assertIn('job seo-audit-rerun GET "40 3 * * *" "/api/seo-audit/run-due"', _src("scripts", "schedule_jobs.sh"))
        self.assertEqual(sa.RERUN_DAYS, 30)                                      # monthly
        self.assertIn('@app.get("/api/seo-audit/run-due", dependencies=_admin_only)', _src("core", "api_server.py"))

    def test_a_first_audit_waits_for_the_owner_unless_he_allowed_automatic_starts(self):
        from core import admin_service
        self.assertIs(admin_service.DEFAULT_SETTINGS["seo_audit_auto_start"], False)
        saved = admin_service.get_setting
        try:
            admin_service.get_setting = lambda key, default=None: False
            self.assertEqual(sa.start_if_due(27), {"started": False, "why": "waits_for_owner"})
            self.assertEqual(self.calls, [])
            admin_service.get_setting = lambda key, default=None: True
            self.assertTrue(sa.start_if_due(27)["started"])
            self.assertEqual(sa.start_if_due(27)["why"], "exists")
        finally:
            admin_service.get_setting = saved


class BeforeTheTargets(Base):
    def test_no_phrase_and_no_target_before_the_audit(self):
        self.assertTrue(organic_plan.audit_waits(27))
        with self.assertRaises(organic_plan.PlanError) as caught:
            organic_plan.build_state(27, "he")
        self.assertEqual(caught.exception.code, "audit_first")
        from core import admin_service
        saved, alert = admin_service.get_setting, []
        from core import agent_base
        saved_alert = agent_base.agent_alert
        admin_service.get_setting = lambda key, default=None: False
        agent_base.agent_alert = lambda source, lines: alert.extend(lines)
        try:
            self.assertEqual(organic_plan.audit_gate(27, "he"), organic_plan.TEXT["audit_first"]["he"])
        finally:
            admin_service.get_setting, agent_base.agent_alert = saved, saved_alert
        self.assertIn("seo_audit_run.sh 27", alert[0])
        sa.run(27)
        self.assertFalse(organic_plan.audit_waits(27))
        self.assertEqual(organic_plan.audit_gate(27, "he"), "")
        state = organic_plan._audit_state(27)
        self.assertEqual(state["competitors"][:2], ["bigshoes.co.il", "bridal.co.il"])
        self.assertEqual(state["positions"], {"נעלי כלה": 4, PHRASES[1]: 1})

    def test_where_the_audit_cannot_run_the_plan_goes_on_as_before(self):
        dfs.enabled = lambda: False
        self.assertFalse(organic_plan.audit_waits(27))
        self.assertEqual(organic_plan.audit_gate(27, "he"), "")
        actions = _src("core", "organic_plan_actions.py")
        self.assertIn("organic_plan.audit_gate(client_id, lang)", actions.split("def prepare_advance(", 1)[1].split("\n    def ", 1)[0])

    def test_the_store_goes_with_the_client(self):
        for name in ("client_deletion.py", "deletion_guard.py", "admin_service.py"):
            self.assertIn("seo_audit:", _src("core", name), name)


def show(path: str = ""):
    """A sample of what the client reads, from the fixture above (no network, no client)."""
    case = WhatTheClientReads("test_plain_words_in_five_languages_and_no_vendor")
    case.setUp()
    try:
        case.serps[PHRASES[3]] = budget.NotSent("client_cap")
        sa.run(27)
        view = sa.client_view(27)
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(sa.page_html(view))
        print(view["title"], "\n" + view["by"], "\n" + view["summary"])
        for section in view["sections"]:
            print("\n== " + section["title"])
            for line in section["lines"]:
                print("  " + line)
            for block in section.get("blocks") or []:
                print("  [" + block["title"] + "]")
                for item in block["items"]:
                    print("    " + item)
            for row in section["rows"]:
                print("  | " + " | ".join(str(c) for c in row["cells"]))
            for note in section["notes"]:
                print("  (" + note + ")")
    finally:
        case.tearDown()


SAMPLE_PATH = os.path.join(ROOT, "docs", "seo-audit-sample.html")
SAMPLE_NOTE = ("דוגמה בלבד. העסק, האתרים והמספרים כאן בדויים; הנוסח, המבנה והכללים הם של הקוד הנוכחי "
               "(tests/test_seo_audit.py --sample).")


def sample_html() -> str:
    """The owner's sample: what a client reads, for a business that ALREADY RANKS for some phrases and not for
    others. Built by running the audit itself on a made-up business (no network, no client): the two chat lines
    are the ones the run really posted, the report is `page_html` of the run's own view."""
    case = WhatTheClientReads("test_plain_words_in_five_languages_and_no_vendor")
    case.setUp()
    try:
        crowd = ["bigshoes.co.il", "bridal.co.il", "zap.co.il", "weddings-mag.co.il", "shoes4u.co.il", "kala-style.co.il",
                 "mall-online.co.il", "dress-and-more.co.il", "ivory-bride.co.il", "step-by-step.co.il", "wed-forum.co.il",
                 "lily-studio.co.il", "white-day.co.il"]
        case.serps = {
            PHRASES[0]: serp(*[(n + 1, "organic", d) for n, d in enumerate(crowd)], (14, "organic", "noa-shoes.co.il")),
            PHRASES[1]: serp((1, "organic", "noa-shoes.co.il"), (2, "organic", "bridal.co.il"), (3, "organic", "lily-studio.co.il")),
            PHRASES[2]: serp(*[(n + 1, "organic", d) for n, d in enumerate(crowd[:6])], (7, "organic", "www.noa-shoes.co.il")),
            PHRASES[3]: serp(*[(n + 1, "organic", d) for n, d in enumerate(crowd[:10])]),
        }
        case.refs.update({d: ["mag.co.il"] for d in crowd if d not in case.refs})
        case.planner = ({PHRASES[0]: {"volume": 5400}, PHRASES[1]: {"volume": 210}, PHRASES[2]: {"volume": 320},
                         PHRASES[3]: {"volume": 590}}, {"source": "google_keyword_planner", "state": "answered"})
        case.strategy = {
            "winnable": [{"phrase": PHRASES[1], "why": "זה הביטוי שהכי קרוב למה שאתם מוכרים, והאתר כבר מוביל בו"},
                         {"phrase": PHRASES[2], "why": "האתר כבר בעמוד הראשון, וחסר לו דף שעונה בדיוק על החיפוש הזה"},
                         {"phrase": PHRASES[0], "why": "הביטוי הגדול ביותר, והאתר כבר מופיע בו בעמוד השני"}],
            "not_worth": [{"phrase": PHRASES[3], "why": "האתר לא מופיע בו בכלל, ואתרים גדולים מחזיקים את העמוד הראשון"}],
            "steps": [{"what": "דף ייעודי לנעלי כלה נוחות", "why": "אין היום דף שעונה על החיפוש הזה"},
                      {"what": "להוסיף לדפי המוצר את הסימון שמסביר לגוגל מה יש בהם", "why": "היום אין אותו באף דף שנבדק"},
                      {"what": "להוסיף את דפי המוצר למפת האתר", "why": "רוב הדפים שנבדקו לא מופיעים בה"}],
            "internal_months": 4, "abandon": {"condition": "אם אף אחד משלושת הביטויים לא זז מקום אחד.", "by": BY}}

        def page_check(url, client_id=None):
            return {"url": url, "status_code": 200, "title": "נועה", "description": "", "canonical": url, "h1": ["x"],
                    "checks": {"no_description": url.endswith("/about"), "no_title": False, "broken_links": False,
                               "has_micromarkup": False}}
        dfs.page_check = page_check
        sa.run(27)
        report = sa.page_html(sa.client_view(27))
        lines = [text for _cid, text in case.said]
    finally:
        case.tearDown()
    box = ('<div style="border:2px dashed #FF4C1F;border-radius:10px;padding:14px 16px;margin:0 0 28px;background:#fff8f5">'
           f'<p style="margin:0 0 10px;font-weight:700">{sa._e(SAMPLE_NOTE)}</p>'
           '<p style="margin:0 0 6px">מה הלקוח רואה בצ׳אט של אורי:</p>'
           f'<p style="margin:0 0 4px;color:#666;font-size:13px">ברגע שהבדיקה נשלחת (פעם אחת, בבדיקה ראשונה בלבד):</p>'
           f'<p style="margin:0 0 10px;background:#f2f2f2;border-radius:10px;padding:8px 12px">{sa._e(lines[0])}</p>'
           '<p style="margin:0 0 10px;color:#666;font-size:13px">בין שתי השורות הלקוח לא רואה כלום: לא דוח חלקי, לא תיבה ריקה ולא התקדמות.</p>'
           f'<p style="margin:0 0 4px;color:#666;font-size:13px">כשהדוח מוכן:</p>'
           f'<p style="margin:0 0 10px;background:#f2f2f2;border-radius:10px;padding:8px 12px">{sa._e(lines[1])}</p>'
           '<p style="margin:0">מכאן ומטה: הדוח עצמו, כפי שהלקוח קורא אותו.</p></div>')
    return report.replace("<body>", "<body>" + box, 1)


class TheOwnersSample(unittest.TestCase):
    def test_it_shows_what_the_owner_asked_to_judge(self):
        html = sample_html()
        for key, fill in (("told_sent", {}), ("told_ready", {}), ("work_hold", {}), ("i_no_structured_data", {}),
                          ("i_not_in_sitemap", {})):
            self.assertIn(sa._e(sa.T[key]["he"].format(**fill)), html, key)
        self.assertIn(sa._e(sa.T["work_move_up"]["he"].format(a=14)), html)              # already ranking: move it up
        self.assertIn(sa._e(sa.T["work_move_up"]["he"].format(a=7)), html)
        self.assertIn(sa._e(SAMPLE_NOTE), html)                                          # never mistaken for a real client's report
        self.assertEqual(client_speech.find(html.split("</div>", 1)[1], "he"), [])


class LiveBase(Base):
    """The live way of reading, with the vendor's answers in the test's hands. No tests of its own."""

    def setUp(self):
        super().setUp()
        self.sequence = {}                            # phrase -> the answers of its reads, one after the other
        patches = [(sa, "_position_mode", lambda: "live"), (sa, "_live_depth", lambda cid: 10), (dfs, "live_positions", self.live)]
        self.saved[0:0] = [(module, name, getattr(module, name)) for module, name, _ in patches]     # restored last
        for module, name, value in patches:
            setattr(module, name, value)

    def live(self, phrase, lang="he", client_id=None, depth=10):
        self.calls.append(("live", phrase, client_id, depth))
        answer = self.sequence[phrase].pop(0) if self.sequence.get(phrase) else self.serps[phrase]
        if isinstance(answer, Exception):
            raise answer
        return {"cost": 0.002, "rows": answer}

    def lives(self, phrase=None):
        return [c for c in self.calls if c[0] == "live" and (phrase is None or c[1] == phrase)]

    def finished(self, looks=12):
        """Look until the audit is finished (each look is one run of the scheduler's job)."""
        for _ in range(looks):
            got = sa.collect(27)
            if got["state"] == "complete":
                return got["audit"]
        self.fail("the audit did not finish")


class LiveMode(LiveBase):
    """Positions read LIVE, stage by stage in the background; an unreliable audit is held."""

    def test_live_is_the_default_and_the_mode_is_a_setting(self):
        from core import admin_service
        self.assertEqual((admin_service.DEFAULT_SETTINGS["seo_audit_position_mode"], admin_service.DEFAULT_SETTINGS["seo_audit_live_depth"]), ("live", "auto"))
        saved_mode, saved_depth, saved_get = sa._position_mode, sa._live_depth, admin_service.get_setting
        real = {name: value for module, name, value in self.saved if module is sa}         # the functions themselves, not the seams
        sa._position_mode, sa._live_depth = real["_position_mode"], real["_live_depth"]
        try:
            for stored_value, mode in (("queued", "queued"), ("live", "live"), ("something", "live"), (None, "live")):
                admin_service.get_setting = lambda key, default=None, v=stored_value: v
                self.assertEqual(sa._position_mode(), mode)
            # no audit yet: the baseline, 100 deep - unless the owner set a depth
            for stored_value, depth in ((10, 10), (20, 20), (30, 30), (100, 100), ("auto", 100), (55, 100), (None, 100)):
                admin_service.get_setting = lambda key, default=None, v=stored_value: v
                self.assertEqual(sa._live_depth(27), depth)
            # an audit that may be shown exists: every later audit 30 deep
            self.store[27] = {"latest": {"position_mode": "live"}, "history": []}
            for stored_value, depth in (("auto", 30), (100, 100), (10, 10)):
                admin_service.get_setting = lambda key, default=None, v=stored_value: v
                self.assertEqual(sa._live_depth(27), depth)
            # a HELD audit is no baseline: the one that replaces it reads 100 deep
            self.store[27] = {"latest": {"built_at": "2026-12-04T15:32:00+00:00"}, "history": []}
            admin_service.get_setting = lambda key, default=None: "auto"
            self.assertEqual(sa._live_depth(27), 100)
        finally:
            sa._position_mode, sa._live_depth, admin_service.get_setting = saved_mode, saved_depth, saved_get

    def test_nothing_is_read_at_sending_and_the_finish_is_a_later_look(self):
        pending = sa.start(27)
        self.assertEqual(self.lives(), [])                                                 # the request that sends reads nothing
        self.assertEqual((pending["position_mode"], pending["read_depth"]), ("live", 10))
        self.assertTrue(all(not t.get("row") and t["sent"]["resolve_goto_urls"] is True and t["sent"]["method"] == "live" for t in pending["tasks"]))
        first = sa.collect(27)
        self.assertEqual(first["state"], "waiting")                                       # the reads were made; finishing is the next look
        self.assertEqual(len(self.lives()), 4)
        self.assertEqual({c[2] for c in self.lives()}, {27})                               # under the client's own ceilings
        second = sa.collect(27)
        self.assertEqual(second["state"], "complete")
        audit = second["audit"]
        self.assertEqual((audit["position_mode"], audit["read_depth"]), ("live", 10))
        rows = {r["phrase"]: r for r in audit["positions"]}
        self.assertEqual((rows[PHRASES[1]]["state"], rows[PHRASES[1]]["position"], rows[PHRASES[1]]["depth"]), ("ranking", 1, 10))
        self.assertEqual(len(self.lives()), 4)

    def test_one_look_reads_for_a_bounded_time_and_always_at_least_one(self):
        saved, sa.LIVE_STAGE_SECONDS = sa.LIVE_STAGE_SECONDS, -1
        try:
            sa.start(27)
            for expected in (1, 2, 3, 4):
                self.assertEqual(sa.collect(27)["state"], "waiting")
                self.assertEqual(len(self.lives()), expected)
            self.assertEqual(sa.collect(27)["state"], "complete")
        finally:
            sa.LIVE_STAGE_SECONDS = saved

    def test_a_read_our_ceiling_stopped_closes_its_phrase_and_is_not_sent_again(self):
        self.serps[PHRASES[2]] = budget.NotSent("daily_cap", "x")
        sa.start(27)
        row = {r["phrase"]: r for r in self.finished()["positions"]}[PHRASES[2]]
        self.assertEqual((row["state"], row["detail"]), ("not_sent", "daily_cap"))
        self.assertEqual(len(self.lives(PHRASES[2])), 1)

    def test_the_client_inside_another_element_is_a_note_beside_the_position(self):
        self.serps[PHRASES[3]] = [{"type": "ai_overview", "position": 1, "absolute": 1, "domain": None, "url": None,
                                   "inside": [{"type": "ai_overview_reference", "in": "references", "domain": "noa-shoes.co.il", "url": "https://noa-shoes.co.il/x"}]},
                                  {"type": "organic", "position": 1, "absolute": 2, "domain": "bigshoes.co.il", "url": "https://bigshoes.co.il/p", "title": "t"}]
        sa.start(27)
        row = {r["phrase"]: r for r in self.finished()["positions"]}[PHRASES[3]]
        self.assertEqual(row["state"], "not_ranking")                                      # inside an element is never a position
        self.assertEqual([(e["type"], e["as"]) for e in row["in_other_elements"]], [("ai_overview", "references")])
        self.assertEqual(row["serp"]["types"], {"ai_overview": 1, "organic": 1})

    def test_an_audit_read_before_the_way_was_recorded_is_held_from_the_client_and_from_uri(self):
        legacy = {"client_id": 27, "domain": "noa-shoes.co.il", "language": "he", "built_at": "2026-12-04T15:32:00+00:00",
                  "positions": [{"phrase": PHRASES[0], "state": "ranking", "position": 54}], "page_one": {"actual": [{"domain": "x.co.il"}]}}
        self.store[27] = {"latest": legacy, "history": [{"at": legacy["built_at"], "positions": {PHRASES[0]: 54}}]}
        self.assertEqual(sa.held_reason(self.store[27]), "measurement_unreliable")
        self.assertEqual(sa.client_view(27), {"has_audit": False, "held": True, "held_reason": "measurement_unreliable"})
        self.assertEqual(sa.status(27), {"available": True, "has_audit": False, "held": True})
        self.assertEqual(sa.prompt_block(27), {})                                         # Uri holds no position to quote
        self.assertEqual(organic_plan._audit_state(27), {})
        self.assertIn('if not view.get("has_audit"):\n        raise HTTPException(status_code=404',
                      _src("core", "api_server.py").split("def client_seo_audit_view(", 1)[1].split("\n@app.", 1)[0])
        # a new audit replaces it: shown again, and the held positions are no baseline for "movement"
        sa.start(27)
        self.finished()
        self.assertEqual(sa.held_reason(self.store[27]), "")
        self.assertTrue(sa.client_view(27)["has_audit"])
        self.assertEqual(len(self.store[27]["history"]), 1)

    def test_the_owner_can_hold_and_release_an_audit(self):
        sa.start(27)
        self.finished()
        self.assertTrue(sa.client_view(27)["has_audit"])
        self.assertEqual(sa.hold(27, note="rechecking")["reason"], "measurement_unreliable")
        self.assertFalse(sa.client_view(27)["has_audit"])
        self.assertTrue(sa.client_view(27, value=self.store[27])["has_audit"])            # the owner's own read still shows it
        self.assertFalse(sa.hold(27, release=True)["held"])
        self.assertTrue(sa.client_view(27)["has_audit"])
        self.assertIn('@app.post("/api/admin/seo-audit/hold/{client_id}", dependencies=_admin_only)', _src("core", "api_server.py"))
        self.assertIn("load_admin_key", _src("scripts", "seo_audit_hold.sh"))


PINS = [(n, "organic", f"{c}.pinterest.com") for n, c in enumerate(("jp", "kr", "fr", "dk", "tr", "ru", "www", "il"), 1)]
CLIENT = "noa-shoes.co.il"


def page(*domains):
    return serp(*[(n, "organic", d) for n, d in enumerate(domains, 1)])


class SuspectReads(LiveBase):
    """The plausibility check on every single read: a read that does not look like the page gives no position."""

    def test_the_documented_case_country_subdomains_of_one_platform(self):
        doubt = sa.suspect_reason(serp(*PINS), "ציור על נעליים")
        self.assertEqual((doubt["reason"], doubt["site"], doubt["share"]), ("one_site_many_subdomains", "pinterest.com", "8 of 8"))
        real = page("shoetz.online", "instagram.com", "tap-air.co.il", "shin-se-kai.co.il", "pinterest.com")
        self.assertEqual(sa.suspect_reason(real, "ציור על נעליים"), {})                     # the real page passes
        self.assertEqual(sa.suspect_reason(page(*["bigshoes.co.il"] * 6), "נעלי כלה"), {})  # one site, one host: not this fault

    def test_titles_that_are_not_in_the_language_of_the_phrase(self):
        rows = [{"position": n, "type": "organic", "domain": f"site{n}.com", "url": f"https://site{n}.com/", "title": "Custom painted sneakers"}
                for n in range(1, 7)]
        self.assertEqual(sa.suspect_reason(rows, "ציור על נעליים")["reason"], "titles_not_in_query_language")
        self.assertEqual(sa.suspect_reason(rows, "custom sneakers"), {})                    # Latin letters do not tell one language from another
        rows[0]["title"] = rows[1]["title"] = rows[2]["title"] = "ציור על נעליים"
        self.assertEqual(sa.suspect_reason(rows, "ציור על נעליים"), {})                     # half in Hebrew is a page a Hebrew search can show
        self.assertEqual(sa.suspect_reason(rows[:3], "ציור על נעליים"), {})                 # too few results say nothing

    def test_a_suspect_read_gives_no_position_no_table_and_reaches_the_owner(self):
        self.serps[PHRASES[0]] = serp(*PINS)
        sa.start(27)
        audit = self.finished()
        row = {r["phrase"]: r for r in audit["positions"]}[PHRASES[0]]
        self.assertEqual((row["state"], row["detail"]), ("suspect", "one_site_many_subdomains"))
        self.assertNotIn("position", row)
        self.assertNotIn("page_one", row)                                                  # no first-page table, nobody "above"
        self.assertFalse([a for a in audit["page_one"]["platforms"] if a["domain"] == "pinterest.com"])
        self.assertEqual([(s["phrase"], s["reason"]) for s in audit["suspect_reads"]], [(PHRASES[0], "one_site_many_subdomains")])
        self.assertEqual(sa.run_facts(audit)["suspect_reads"], audit["suspect_reads"])     # the owner's run report
        self.assertTrue(any("SUSPECT" in a and "jp.pinterest.com" in a for a in self.alerts))
        cells = {r["cells"][0]: r["cells"][3] for r in sa.client_view(27)["sections"][0]["rows"]}
        self.assertEqual(cells[PHRASES[0]], sa.t("st_error", "he"))                         # the client is told no position, never a wrong one


class ThreeReads(LiveBase):
    """One read cannot be trusted: every phrase is read three times, spread over the run, and decided from them."""

    A = ("bigshoes.co.il", "bridal.co.il", "mag.co.il", "wed.co.il", "forum.co.il")          # one variant of the page
    B = ("easy.co.il", "reddit.com", "nike.com", "blog-a.co.il", "x.co.il")                   # another variant, no client

    def setUp(self):
        super().setUp()
        self.saved[0:0] = [(sa, "READS_PER_PHRASE", sa.READS_PER_PHRASE)]
        sa.READS_PER_PHRASE = 3

    def with_client(self, at):
        hosts = list(self.A)
        return page(*hosts[:at - 1], *([CLIENT] if at <= 5 else []), *hosts[at - 1:], *([CLIENT] if at > 5 else []))

    def row(self, audit, phrase=None):
        return {r["phrase"]: r for r in audit["positions"]}[phrase or PHRASES[0]]

    def test_each_phrase_is_read_three_times_spread_over_the_run_never_back_to_back(self):
        sa.start(27)
        audit = self.finished()
        order = [c[1] for c in self.lives()]
        self.assertEqual(len(order), 12)
        for n in range(0, 12, 4):
            self.assertEqual(sorted(order[n:n + 4]), sorted(PHRASES))                        # a round over every phrase, then the next round
        self.assertTrue(all(a != b for a, b in zip(order, order[1:])))
        self.assertEqual({len(r["reads"]) for r in audit["positions"]}, {3})                 # all three are stored
        self.assertEqual(audit["reads_per_phrase"], 3)

    def test_a_phrase_is_not_read_again_before_the_gap_has_passed(self):
        saved_gap, sa.READ_GAP_MINUTES = sa.READ_GAP_MINUTES, 5
        now = sa._now()
        saved_now = sa._now
        try:
            sa._now = lambda: now
            sa.start(27)
            sa.collect(27)
            self.assertEqual(len(self.lives()), 4)                                          # one read each
            self.assertEqual(sa.collect(27)["state"], "waiting")
            self.assertEqual(len(self.lives()), 4)                                          # too soon: nothing is read
            sa._now = lambda: now + timedelta(minutes=6)
            sa.collect(27)
            self.assertEqual(len(self.lives()), 8)
        finally:
            sa._now, sa.READ_GAP_MINUTES = saved_now, saved_gap

    def test_two_reads_that_agree_decide_and_the_position_is_their_median(self):
        # the documented shape: two reads show one page (the client 2nd and 4th), the third shows another page without it
        self.sequence[PHRASES[0]] = [self.with_client(2), page(*self.B), self.with_client(4)]
        sa.start(27)
        row = self.row(self.finished())
        self.assertEqual((row["state"], row["position"]), ("ranking", 4))                    # of two, the worse one
        self.assertEqual((row["decided"]["agreeing"], row["decided"]["of"], row["decided"]["positions"]), (2, 3, [2, 4]))
        self.assertEqual([r["state"] for r in row["reads"]], ["ranking", "not_ranking", "ranking"])
        self.assertNotIn("easy.co.il", [p["domain"] for p in row["page_one"]])              # the table is the agreeing page's

    def test_three_reads_that_agree_give_the_middle_position(self):
        self.sequence[PHRASES[0]] = [self.with_client(1), self.with_client(3), self.with_client(2)]
        sa.start(27)
        row = self.row(self.finished())
        self.assertEqual((row["position"], row["decided"]["agreeing"], row["decided"]["positions"]), (2, 3, [1, 2, 3]))

    def test_reads_that_agree_the_client_is_not_there(self):
        self.sequence[PHRASES[0]] = [page(*self.B), self.with_client(2), page(*self.B)]
        sa.start(27)
        row = self.row(self.finished())
        self.assertEqual((row["state"], row["decided"]["agreeing"]), ("not_ranking", 2))
        self.assertNotIn("position", row)

    def test_no_two_reads_agree_the_phrase_is_unstable_and_has_no_position(self):
        self.sequence[PHRASES[0]] = [self.with_client(2), page(*self.B), page("a.co.il", "b.co.il", "c.co.il", "d.co.il", "e.co.il")]
        sa.start(27)
        audit = self.finished()
        row = self.row(audit)
        self.assertEqual((row["state"], row["detail"]), ("unstable", "no_two_reads_agree"))
        self.assertNotIn("position", row)
        self.assertNotIn("page_one", row)
        self.assertEqual(len(row["reads"]), 3)                                             # the three reads are kept
        self.assertEqual([u["phrase"] for u in audit["unstable_phrases"]], [PHRASES[0]])
        self.assertEqual(len(audit["unstable_phrases"][0]["reads"]), 3)
        self.assertEqual(sa.run_facts(audit)["unstable_phrases"], audit["unstable_phrases"])   # the owner's run report
        self.assertTrue(any("UNSTABLE" in a and "easy.co.il" in a for a in self.alerts))
        cells = {r["cells"][0]: r["cells"][3] for r in sa.client_view(27)["sections"][0]["rows"]}
        self.assertEqual(cells[PHRASES[0]], sa.t("st_error", "he"))                         # no position is reported

    def test_a_suspect_read_does_not_count_toward_agreement(self):
        self.sequence[PHRASES[0]] = [serp(*PINS), self.with_client(3), self.with_client(3)]
        sa.start(27)
        audit = self.finished()
        row = self.row(audit)
        self.assertEqual((row["state"], row["position"], row["decided"]["agreeing"]), ("ranking", 3, 2))
        self.assertEqual([(s["phrase"], s["phrase_state"]) for s in audit["suspect_reads"]], [(PHRASES[0], "ranking")])
        # two suspect reads that "agree" with each other decide nothing
        self.flight.clear()
        self.store.clear()
        self.sequence[PHRASES[0]] = [serp(*PINS), serp(*PINS), self.with_client(3)]
        sa.start(27)
        self.assertEqual(self.row(self.finished())["state"], "unstable")
        # all three suspect: the phrase says so
        self.flight.clear()
        self.store.clear()
        self.sequence[PHRASES[0]] = [serp(*PINS), serp(*PINS), serp(*PINS)]
        sa.start(27)
        self.assertEqual(self.row(self.finished())["state"], "suspect")

    def test_the_queued_way_reads_three_times_too_one_after_the_other_comes_back(self):
        sa._position_mode = lambda: "queued"
        sa.start(27)
        posted = lambda: len([c for c in self.calls if c[0] == "serp" and c[1] == PHRASES[0]])
        self.assertEqual(posted(), 1)
        self.assertEqual(sa.collect(27)["state"], "waiting")
        self.assertEqual(posted(), 2)                                                       # the next is posted when one is back
        self.assertEqual(sa.collect(27)["state"], "waiting")
        self.assertEqual(posted(), 3)
        audit = sa.collect(27)["audit"]
        self.assertEqual(posted(), 3)
        self.assertEqual({len(r["reads"]) for r in audit["positions"]}, {3})
        self.assertEqual(self.row(audit, PHRASES[1])["position"], 1)

    def test_the_audit_stores_how_many_results_of_a_read_were_restored_from_a_poisoned_page(self):
        source = _src("core", "seo_audit.py")
        self.assertEqual(source.count('"restored": sum(1 for r in organic if r.get("from_web"))'), 2)   # a sound read and a suspect one
        self.assertIn('**({"from_web": True} if r.get("from_web") else {})', source)                    # kept per first-page result
        # the audit's reads go through the one task builder, which always asks
        from core import dataforseo_connector as connector
        self.assertIs(connector._task("serp", keyword="x")[connector.RESOLVE_POISONED], True)

    def test_the_deciding_reads_are_ten_deep_and_only_a_phrase_outside_them_gets_one_deeper_read(self):
        for deep_depth in (100, 30):                                                        # a baseline, a later audit
            self.calls.clear()
            self.flight.clear()
            self.store.clear()
            sa._live_depth = lambda cid, d=deep_depth: d
            out = [(1, "organic", "bigshoes.co.il")]
            self.sequence[PHRASES[3]] = [serp(*out)] * 3 + [serp(*out, (37 if deep_depth == 100 else 14, "organic", CLIENT))]
            pending = sa.start(27)
            self.assertEqual({t["sent"]["depth"] for t in pending["tasks"]}, {10})
            audit = self.finished()
            self.assertEqual([c[3] for c in self.lives(PHRASES[1])], [10, 10, 10])          # in the first ten: no deeper read
            self.assertEqual([c[3] for c in self.lives(PHRASES[3])], [10, 10, 10, deep_depth])   # outside: ONE deeper read, after the three
            row = self.row(audit, PHRASES[3])
            place = 37 if deep_depth == 100 else 14
            self.assertEqual((row["state"], row["approximate"]["position"], row["approximate"]["single_read"], row["approximate"]["depth"]),
                             ("approximate", place, True, deep_depth))
            self.assertNotIn("position", row)                                              # never a decided position
            self.assertEqual(row["decided"]["agreeing"], 3)
            self.assertEqual(len(row["reads"]), 3)
            self.assertEqual(sa.run_facts(audit)["approximate_phrases"][0]["position"], place)
            cells = {r["cells"][0]: r["cells"][3] for r in sa.client_view(27)["sections"][0]["rows"]}
            self.assertEqual(cells[PHRASES[3]], sa.t("approx_row", "he", n=place))
            self.assertIn("קריאה אחת", cells[PHRASES[3]])
            # the deeper read did not find it either: not found, that deep, by the one read kept beside it
            other = self.row(audit, PHRASES[2])
            self.assertEqual((other["state"], other["depth"], other["deep_read"]["single_read"]), ("not_ranking", deep_depth, True))

    def test_a_deeper_read_never_overturns_the_decision_and_an_unstable_phrase_gets_none(self):
        sa._live_depth = lambda cid: 100
        out = [(1, "organic", "bigshoes.co.il")]
        self.sequence[PHRASES[3]] = [serp(*out)] * 3 + [serp((2, "organic", CLIENT), *out)]   # one read says 2nd against three
        self.sequence[PHRASES[2]] = [serp(*out)] * 3 + [serp(*PINS)]                          # the deeper read is suspect
        self.sequence[PHRASES[0]] = [self.with_client(2), page(*self.B), page("a.co.il", "b.co.il", "c.co.il", "d.co.il", "e.co.il")]
        sa.start(27)
        audit = self.finished()
        row = self.row(audit, PHRASES[3])
        self.assertEqual((row["state"], row["depth"], row["deep_read"]["contradicts_decision"]), ("not_ranking", 10, True))
        self.assertNotIn("approximate", row)
        self.assertEqual((self.row(audit, PHRASES[2])["state"], self.row(audit, PHRASES[2])["depth"], self.row(audit, PHRASES[2])["deep_read"]["state"]),
                         ("not_ranking", 10, "suspect"))
        self.assertEqual(self.row(audit)["state"], "unstable")
        self.assertEqual([c[3] for c in self.lives(PHRASES[0])], [10, 10, 10])

    def test_this_replaced_the_agreement_check_between_the_two_ways(self):
        audit, review = _src("core", "seo_audit.py"), _src("core", "seo_review.py")
        for gone in ("agreement_start", "agreement_look", "build_agreement", "AGREEMENT_PHRASES"):
            self.assertNotIn(gone, audit)
        self.assertNotIn("reads_disagree", review)
        self.assertEqual(sa.READS_PER_PHRASE, 3)
        self.assertEqual(_src("core", "seo_audit.py").count("READS_PER_PHRASE = 3"), 1)

    def test_the_method_records_the_case_and_claims_nothing_proven(self):
        method = _src("docs", "SEO-METHOD.md")
        self.assertIn("**Position is the place among the organic results.**", method)
        self.assertIn("A single read of a phrase cannot be trusted", method)
        self.assertIn("נעל בעיצוב אישי", method)
        self.assertIn("ציור על נעליים", method)
        self.assertIn("נעלי אנימה", method)
        self.assertIn("easy.co.il", method)
        self.assertNotIn("and the live read did.", method)
        self.assertNotIn("is proven reliable", method.replace("No way of reading is proven reliable", ""))
        self.assertIn("Design, not built: Search Console as an independent second source", method)


if __name__ == "__main__":
    if "--sample" in sys.argv:
        _at = sys.argv.index("--sample") + 1
        _path = sys.argv[_at] if len(sys.argv) > _at else SAMPLE_PATH
        with open(_path, "w", encoding="utf-8", newline="\n") as _f:
            _f.write(sample_html())
        print("written:", _path)
    elif "--show" in sys.argv:
        show(sys.argv[sys.argv.index("--show") + 1] if len(sys.argv) > sys.argv.index("--show") + 1 else "")
    else:
        unittest.main()
