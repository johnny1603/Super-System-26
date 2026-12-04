"""The audit matches EVERY host of the client, not the main domain alone (client 27, 2026-12-04: phrases the site
ranks for were stored "not found in the first 100", and its own platform address was listed as another site)."""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import seo_audit as sa, seo_method as sm, seo_review as sr        # noqa: E402

AT = "2026-12-04T15:32:00+00:00"
MAIN, PLATFORM = "shin-se-kai.co.il", "shin-se-kai.mymvn.app"


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def results(*domains):
    return [{"position": i + 1, "type": "organic", "domain": d, "url": f"https://{d}/p{i + 1}", "title": f"{d} דף"} for i, d in enumerate(domains)]


def visit(pages):
    def fetch(url):
        host = sm.host_of(url)
        if host not in pages:
            raise ConnectionError(host)
        final, html = pages[host]
        return 200, final, html
    return fetch


def hosts_for(rows, pages):
    with mock.patch.object(sm, "_fetch_host", visit(pages)):
        return sm.read_hosts(MAIN, [], [], sm.same_name(MAIN, sa._seen_domains(rows)))


CANONICAL_TO_MAIN = {MAIN: (f"https://{MAIN}/", ""),
                     PLATFORM: (f"https://{PLATFORM}/", f'<link rel="canonical" href="https://{MAIN}/">')}


class TheMatcher(unittest.TestCase):
    def test_the_bug_the_main_domain_alone_stores_not_found(self):
        row = sa._position_row("נעל בעיצוב אישי", results("fr.pinterest.com", PLATFORM, "other.co.il"), MAIN, AT)
        self.assertEqual(row["state"], "not_ranking")                       # what was stored on 2026-12-04
        self.assertIn(PLATFORM, [p["domain"] for p in row["page_one"]])      # ...with the client's own address as another site

    def test_a_phrase_found_under_the_clients_other_host_is_ranking_there(self):
        rows = [sa._position_row("נעל בעיצוב אישי", results("fr.pinterest.com", PLATFORM, "other.co.il"), MAIN, AT)]
        hosts = hosts_for(rows, CANONICAL_TO_MAIN)
        self.assertIn(PLATFORM, hosts["own"])
        seen = sa.apply_hosts(rows, hosts, MAIN)
        row = rows[0]
        self.assertEqual((row["state"], row["position"], row["host"], row["via_other_host"]), ("ranking", 2, PLATFORM, True))
        self.assertEqual(row["url"], f"https://{PLATFORM}/p2")
        self.assertEqual([h["domain"] for h in row["above"]], ["fr.pinterest.com"])       # only what is really above it
        self.assertNotIn(PLATFORM, [p["domain"] for p in row["page_one"]])
        self.assertEqual(seen, [{"host": PLATFORM, "phrase": "נעל בעיצוב אישי", "position": 2}])

    def test_a_host_that_only_shares_the_name_is_not_taken_on_the_name(self):
        other = "shin-se-kai.someshop.com"                       # the same name on a domain that is no known site platform
        rows = [sa._position_row("x", results("a.co.il", other), MAIN, AT)]
        hosts = hosts_for(rows, {MAIN: (f"https://{MAIN}/", ""), other: (f"https://{other}/", "<html>another shop</html>")})
        self.assertNotIn(other, hosts["own"])
        sa.apply_hosts(rows, hosts, MAIN)
        self.assertEqual(rows[0]["state"], "not_ranking")
        hosts = hosts_for(rows, {MAIN: (f"https://{MAIN}/", "")})                       # the visit failed: not measured, not ours
        self.assertNotIn(other, hosts["own"])
        self.assertEqual([r["state"] for r in hosts["rows"] if r["host"] == other], ["not_measured"])

    def test_the_better_of_two_hosts_is_the_position_and_the_main_one_is_kept(self):
        rows = [sa._position_row("x", results("a.co.il", PLATFORM, "b.co.il", MAIN), MAIN, AT)]
        sa.apply_hosts(rows, hosts_for(rows, CANONICAL_TO_MAIN), MAIN)
        self.assertEqual((rows[0]["position"], rows[0]["host"], rows[0]["main_host_position"]), (2, PLATFORM, 4))

    def test_the_same_request_is_sent_by_the_queue_and_by_the_live_read(self):
        from core import dataforseo_connector as dfs
        queue = dfs._task("serp", keyword="x", language="he", depth=sa.POSITION_DEPTH)
        live = dfs._task("serp", keyword="x", language="he")
        self.assertEqual({k: queue[k] for k in ("location_code", "language_code")}, {"location_code": 2376, "language_code": "he"})
        self.assertEqual({k for k in queue if queue[k] != live[k]}, {"depth"})              # depth is the ONLY difference
        text = _src("core", "seo_audit.py").split("def queue_positions(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('"sent": {**sent, "method": "queue", "priority": 1}', text)            # stored with the task from now on


class TwoHostsAsAFinding(unittest.TestCase):
    def test_which_host_ranks_and_what_the_other_declares(self):
        rows = [sa._position_row("א", results("a.co.il", PLATFORM), MAIN, AT), sa._position_row("ב", results(MAIN, "a.co.il"), MAIN, AT)]
        hosts = hosts_for(rows, CANONICAL_TO_MAIN)
        finding = sa.build_two_hosts(MAIN, hosts, rows, sa.apply_hosts(rows, hosts, MAIN))
        self.assertTrue(finding["issue"])
        self.assertEqual({h["host"]: h["phrases"] for h in finding["ranking_hosts"]}, {PLATFORM: ["א"], MAIN: ["ב"]})
        other = finding["other_hosts"][0]
        self.assertEqual((other["host"], other["visited"], other["redirects_to_main"], other["canonical_to_main"]), (PLATFORM, True, False, True))
        self.assertEqual(other["source"], "site_visit")

    def test_one_host_is_no_issue(self):
        rows = [sa._position_row("ב", results(MAIN, "a.co.il"), MAIN, AT)]
        hosts = hosts_for(rows, CANONICAL_TO_MAIN)
        self.assertFalse(sa.build_two_hosts(MAIN, hosts, rows, sa.apply_hosts(rows, hosts, MAIN))["issue"])

    def test_one_platform_is_one_row_and_counts_stand_on_measured_phrases(self):
        rows = [sa._position_row("א", results("fr.pinterest.com", "ar.pinterest.com", "a.co.il"), MAIN, AT),
                sa._position_row("ב", results("pinterest.com", "a.co.il"), MAIN, AT),
                sa._position_row("ג", results("a.co.il", "b.co.il"), MAIN, AT)]
        phrases = [{"phrase": "א", "volume": sa.fig("measured", 90, "keyword_planner", AT)},
                   {"phrase": "ב", "volume": sa.fig("measured", 40, "keyword_planner", AT)},
                   {"phrase": "ג", "volume": sa.fig("no_data", source="keyword_planner", at=AT)}]
        with mock.patch.object(sa, "_believed", lambda cid: []):
            one = sa.build_page_one(27, MAIN, rows, {"main": MAIN, "own": [MAIN]}, phrases)
        self.assertEqual([(p["domain"], p["phrases"], p["of"], p["hosts"]) for p in one["platforms"]],
                         [("pinterest.com", 2, 2, ["ar.pinterest.com", "fr.pinterest.com", "pinterest.com"])])
        self.assertEqual([(a["domain"], a["phrases"], a["of"]) for a in one["actual"]], [("a.co.il", 2, 2)])   # "ג" has no volume
        self.assertEqual((one["phrases_checked"], one["phrases_counted"]), (3, 2))


class TheGuard(unittest.TestCase):
    AUDIT = {"phrases": {"rows": [{"phrase": "נעל בעיצוב אישי", "origin": "found"}, {"phrase": "בגדי אנימה", "origin": "found"},
                                  {"phrase": "מתנה לחובב אנימה", "origin": "derived"}]},
             "positions": [{"phrase": "נעל בעיצוב אישי", "state": "not_ranking"}, {"phrase": "בגדי אנימה", "state": "ranking", "position": 6},
                           {"phrase": "מתנה לחובב אנימה", "state": "not_ranking"}]}

    def test_found_and_then_not_in_the_results_fails_the_review(self):
        reasons = [r for r in sr.checks(None, self.AUDIT) if r["check"] == "found_not_ranking"]
        self.assertEqual(len(reasons), 1)
        self.assertIn("נעל בעיצוב אישי", reasons[0]["reason"])

    def test_it_blocks_release_and_alerts_the_owner(self):
        alerts = []
        with mock.patch.object(sr, "_alert", lambda *a, **k: alerts.append(a)), \
                mock.patch.object(sr, "_sign_off", lambda *a, **k: self.fail("no signature is asked once a check failed")):
            out = sr.review("audit", 27, audit=self.AUDIT)
        self.assertFalse(out["passed"])
        self.assertIn("found_not_ranking", {r["check"] for r in out["reasons"]})
        self.assertTrue(alerts)


class TheOwnerCommandAndTheCard(unittest.TestCase):
    def test_the_raw_command_reads_only_and_loads_the_key_through_the_helper(self):
        script = _src("scripts", "seo_audit_raw.sh")
        self.assertIn("load_admin_key", script)
        self.assertNotIn("-X POST", script)
        self.assertIn('@app.get("/api/admin/seo-audit/raw/{client_id}", dependencies=_admin_only)', _src("core", "api_server.py"))
        raw = _src("core", "seo_audit.py").split("def raw_view(", 1)[1].split("\ndef ", 1)[0]
        for call in ("queue_positions", "serp_positions", "_send(", "_store(", "dfs.probe"):
            self.assertNotIn(call, raw, call)

    def test_a_new_report_is_never_started_by_one_click_on_a_recent_audit(self):
        page = _src("dashboard", "client", "index.html")
        ask = page.split("function seoReportAsk(confirmed) {", 1)[1].split("\n}\n", 1)[0]
        self.assertLess(ask.index("recent && confirmed !== true"), ask.index("sendInWindow('website')"))
        self.assertIn("return;", ask[ask.index("recent && confirmed !== true"):ask.index("sendInWindow('website')")])
        self.assertIn("fmtIsrael(SEO_AUDIT.built_at)", ask)
        self.assertIn("SEO_RECENT_DAYS = 7", page)
        self.assertIn('onclick="seoReportAsk(true)"', page)
        load = page.split("async function loadSeoAudit() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("link.className = 'sugg-btn approve'", load)              # opening is the primary action
        self.assertIn("again.className = 'media-chip'", load)                   # preparing another is the secondary one
        for key in ("seo_confirm_recent", "seo_confirm_yes", "seo_confirm_no"):
            line = next(l for l in page.splitlines() if l.strip().startswith(key + ":"))
            for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, line, (key, lang))


if __name__ == "__main__":
    unittest.main()
