"""core/report_viewing: the account manager is reachable ON the report.

- `viewing` comes from the browser: only a known report is anything, and it selects only the session client's own data;
- it is set on every chat turn, so one turn's report never reaches another turn;
- the manager's payload carries the report's stored data and is told the report is open;
- the page opens a report inside the dashboard, sandboxed, with the manager's window one click away, and sends
  which report is open with every message;
- the report page may be framed by the dashboard itself and by nobody else.
"""
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import report_viewing as rv          # noqa: E402


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class WhatTheManagerIsTold(unittest.TestCase):
    def setUp(self):
        self.saved = rv._block
        self.asked = []
        rv._block = lambda cid, kind: self.asked.append((cid, kind)) or {"summary": "the stored report of client %s" % cid}
        rv.set_viewing("")

    def tearDown(self):
        rv._block = self.saved
        rv.set_viewing("")

    def test_nothing_open_adds_nothing(self):
        self.assertEqual(rv.for_model(27), {})
        self.assertEqual(self.asked, [])

    def test_only_a_known_report_is_anything(self):
        for junk in ("../admin", "seo_report; drop", "client:12", None, 5, "SEO_REPORT"):
            self.assertEqual(rv.set_viewing(junk), "")
            self.assertEqual(rv.for_model(27), {})
        self.assertEqual(sorted(rv.KINDS), ["seo_audit", "seo_report"])

    def test_the_open_report_reaches_him_with_its_data(self):
        rv.set_viewing("seo_audit")
        out = rv.for_model(27)
        self.assertEqual(out["client_is_viewing"]["report"], "seo_audit")
        self.assertIn("OPEN ON THE SCREEN RIGHT NOW", out["client_is_viewing"]["note"])
        self.assertIn("plain words", out["client_is_viewing"]["note"])
        self.assertEqual(out["report_on_screen"], {"summary": "the stored report of client 27"})
        self.assertEqual(self.asked, [(27, "seo_audit")])                  # the session's client, the named report

    def test_it_is_set_on_every_turn(self):
        rv.set_viewing("seo_report")
        rv.set_viewing("")                                                 # the next turn, no report open
        self.assertEqual(rv.for_model(27), {})
        server = _src("core", "api_server.py")
        turn = server.split("def _client_chat_turn(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('report_viewing.set_viewing(getattr(req, "viewing", ""))', turn)
        self.assertLess(turn.index("report_viewing.set_viewing("), turn.index("chat_guard.check("))
        self.assertIn('viewing: str = ""', server)

    def test_a_block_that_fails_still_tells_him_the_report_is_open(self):
        rv._block = lambda cid, kind: (_ for _ in ()).throw(RuntimeError("db"))
        rv.set_viewing("seo_report")
        out = rv.for_model(27)
        self.assertIn("client_is_viewing", out)
        self.assertNotIn("report_on_screen", out)

    def test_the_agent_reads_it(self):
        agent = _src("agents", "support_agent.py")
        self.assertIn("payload.update(report_viewing.for_model(client_id))", agent)


class ThePage(unittest.TestCase):
    def test_a_report_opens_inside_the_dashboard_with_the_manager_beside_it(self):
        page = _src("dashboard", "client", "index.html")
        viewer = page.split("function openReportViewer(", 1)[1].split("\nfunction reportLinkClick", 1)[0]
        self.assertIn("href.indexOf('/api/client/') !== 0) return false;", viewer)      # only our own report pages
        self.assertIn("frame.setAttribute('sandbox', 'allow-top-navigation-by-user-activation');", viewer)
        self.assertIn("ask.onclick = () => openAgentWindow('general');", viewer)          # the manager, in his own window
        self.assertIn("t('rv_ask', { name: managerName() })", viewer)
        self.assertIn("VIEWING_REPORT = kind;", viewer)
        self.assertIn("document.getElementById('seoBoxView').onclick = reportLinkClick('seo_report');", page)
        self.assertIn("link.onclick = reportLinkClick('seo_audit');", page)
        self.assertIn("? { viewing: VIEWING_REPORT } : {}, extra || {})", page)           # every message says what is open
        close = page.split("function closeReportViewer()", 1)[1].split("\n}", 1)[0]
        self.assertIn("VIEWING_REPORT = '';", close)
        for key in ("rv_ask", "rv_newtab", "rv_close"):
            line = next(l for l in page.splitlines() if l.strip().startswith(key + ":"))
            for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, line, (key, lang))
        css = page.split(".report-viewer {", 1)[1].split("}", 1)[0]
        self.assertIn("z-index: 190", css)                                 # under the chat windows (199)
        self.assertIn(".chat-windows { position: fixed; bottom: 96px; left: 26px; z-index: 199;", page)

    def test_only_the_dashboard_itself_may_frame_a_report(self):
        # the designed report's policy is the shared one of every report (core/report_base), and the page uses it
        self.assertIn("return report_base.page_headers()", _src("core", "organic_report_page.py"))
        for name in ("seo_report.py", "report_base.py"):
            src = _src("core", name)
            self.assertIn("\"frame-ancestors 'self'\"", src, name)
            self.assertNotIn("frame-ancestors *", src, name)
        self.assertIn('"sandbox", "default-src \'none\'"', _src("core", "seo_report.py"))   # still no script in the report


if __name__ == "__main__":
    unittest.main()
