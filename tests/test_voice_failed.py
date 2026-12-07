"""A voice call that does not start (the owner, 2026-12-08, client 27: "השיחה הקולית לא זמינה כרגע").

That line was the page's catch-all for ANY failure while a call starts (our /start, the voice library, the vendor
connection, or an error in the page's own drawing escaping into start()). Now:
- the page's drawing can never end a call (onState / onMessage are guarded);
- the page reports the stage and the error's code to /api/client/voice/failed; the server keeps it (voice_trace.sh
  shows it) and opens Itzik's request;
- the client is told plainly: a technical fault on our side, the engineer has it, carry on in writing - in 5 languages,
  never "not available right now".
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class VoiceFailed(unittest.TestCase):
    def setUp(self):
        from core import technical_escalation, voice_session, work_requests
        self.vs, self.te, self.wr, self.store, self.reports = voice_session, technical_escalation, work_requests, {}, []
        self.saved = (work_requests._read, work_requests._write, technical_escalation.report)
        work_requests._read = lambda key: self.store.get(key)
        work_requests._write = lambda key, value: self.store.__setitem__(key, value)
        technical_escalation.report = lambda agent, cid, what: self.reports.append((agent, cid, what)) or {"status": "waiting"}

    def tearDown(self):
        self.wr._read, self.wr._write, self.te.report = self.saved

    def test_kept_and_escalated(self):
        out = self.vs.note_failure(27, "website", "abc123", "connect", "TypeError: x <script>")
        self.assertEqual(out, {"kept": True, "escalated": True})
        kept = self.vs.failures(27)
        self.assertEqual((kept[0]["stage"], kept[0]["code"]), ("connect", "TypeError: x script"))
        self.assertIn("stage connect", self.reports[0][2])
        self.assertEqual(self.vs.failures(28), [])
        self.vs.note_failure(27, "website", "", "nonsense", "")
        self.assertEqual(self.vs.failures(27)[-1]["stage"], "start")
        self.assertTrue(self.vs.FAILURES_KEY.startswith("voice_log"))        # not shown as a global setting

    def test_the_page_reports_and_never_dies_of_its_drawing(self):
        js = _read("dashboard", "assets", "agent-voice.js")
        self.assertIn("post('/failed'", js)
        self.assertIn("try { session.opts.onState(", js)
        self.assertIn("try { session.opts.onMessage(", js)
        for stage in ("'sdk'", "'connect'", "'call'"):
            self.assertIn("stage = " + stage, js)
        self.assertNotIn("client_id", js)
        self.assertIn('@app.post("/api/client/voice/failed")', _read("core", "api_server.py"))

    def test_the_client_is_told_plainly(self):
        page = _read("dashboard", "client", "index.html")
        line = next(l for l in page.splitlines() if l.strip().startswith("vc_failed:"))
        for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
            self.assertIn(lang, line)
        self.assertNotIn("לא זמינה כרגע", line)
        self.assertNotIn("not available right now", line)
        self.assertIn("technical fault on our side", line)


if __name__ == "__main__":
    unittest.main()
