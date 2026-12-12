"""The client's activity as ONE timeline (core/client_timeline, the owner 2026-12-08).

- every activity type the code logs has words (never a function name on the page);
- approvals: approved / declined / expired / abandoned, waiting on the owner = needs attention;
- a problem passed to איציק: open (queued) / being worked / closed, and how long;
- spend worth noticing: over the threshold, or paid for nothing;
- a source that cannot be read is NAMED, never shown as "nothing happened";
- the client page lost no panel when it moved into tabs.

    python -I -B tests/test_client_timeline.py
"""
import os
import re
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_httpx = sys.modules.setdefault("httpx", types.ModuleType("httpx"))
if not hasattr(_httpx, "Response"):
    _httpx.Response = type("Response", (), {})
sys.modules.setdefault("supabase", types.SimpleNamespace(create_client=lambda *a, **k: None))

from core import client_timeline as tl  # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


class _Q:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        return types.SimpleNamespace(data=list(self.rows))


def _db(rows):
    return lambda: types.SimpleNamespace(table=lambda _n: _Q(rows))


class Base(unittest.TestCase):
    def _patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)

    def setUp(self):
        from agents import client_agent
        from core import agent_actions, control_room, cost_tracker, social_queue, spend, technical_escalation
        from core import work_requests
        self.activity, self.cards, self.requests, self.alerts, self.social, self.costs = [], [], [], [], [], []
        self.queue = []
        self._patch(client_agent, "get_activity", lambda cid, limit=50: self.activity)
        self._patch(agent_actions, "_db", lambda: _db(self.cards)())
        self._patch(work_requests, "listing", lambda cid=None, limit=100: self.requests)
        self._patch(technical_escalation, "_read", lambda: {"queue": self.queue})
        self._patch(control_room, "alerts_for_client", lambda cid, alerts=None, status=None: self.alerts)
        self._patch(social_queue, "items", lambda cid: self.social)
        self._patch(cost_tracker, "_db", lambda: _db(self.costs)())
        self._patch(spend, "rates", lambda: {"unit": 0.01, "voice": None, "media": None})
        self._patch(tl, "_setting", lambda name, default: default)

    def build(self, **kw):
        return tl.build(27, **kw)


class Words(unittest.TestCase):
    def test_every_logged_activity_type_has_words(self):
        rx = [re.compile(r'(?<![\w.])log_activity\(\s*[^,\n]+,\s*[^,\n]+,\s*["\']([a-z][a-z0-9_]+)["\']'),
              re.compile(r'client_agent\.log_activity\(\s*[^,\n]+,\s*[^,\n]+,\s*["\']([a-z][a-z0-9_]+)["\']'),
              re.compile(r'"action_type"\s*:\s*"([a-z][a-z0-9_]+)"')]
        by_name = re.compile(r'log_activity\(\s*[^,\n]+,\s*[^,\n]+,\s*([A-Z][A-Z_]+)\b')
        found = {}
        for folder in ("core", "agents"):
            for name in os.listdir(os.path.join(ROOT, folder)):
                if name.endswith(".py") and name != "client_timeline.py":
                    text = _src(folder, name)
                    for r in rx:
                        for m in r.finditer(text):
                            found.setdefault(m.group(1), name)
                    for m in by_name.finditer(text):            # a type given as a constant of that file
                        value = re.search(rf'^{m.group(1)}\s*=\s*["\']([a-z][a-z0-9_]+)["\']', text, re.M)
                        if value:
                            found.setdefault(value.group(1), name)
        missing = sorted(t for t in found if t not in tl.ACTIVITY)
        self.assertEqual(missing, [], "add each to client_timeline.ACTIVITY: " + ", ".join(f"{t} ({found[t]})" for t in missing))
        self.assertGreaterEqual(len(found), 40)

    def test_words_are_hebrew_and_kinds_known(self):
        for key, (words, kind) in tl.ACTIVITY.items():
            self.assertRegex(words, r"[֐-׿]", key)
            self.assertIn(kind, tl.KINDS, key)

    def test_the_team_not_the_modules(self):
        self.assertEqual(tl.agent_of_module("google_ads_agent"), "yoav")
        self.assertEqual(tl.agent_of_module("seo_agent"), "uri")
        self.assertEqual(tl.agent_of_module("media_agent"), "lior")
        self.assertEqual(tl.agent_of_module("meta_content_agent"), "maya")
        self.assertEqual(tl.agent_of_module("operator"), "itzik")
        self.assertEqual(tl.subject_of("landing_page_deleted"), "landing")
        self.assertEqual(tl.subject_of("google_ads_campaign_drafted"), "paid")
        self.assertEqual(tl.subject_of("seo_article_generated"), "organic")
        self.assertEqual(tl.subject_of("brand_font_uploaded"), "branding")


class Timeline(Base):
    def test_activity_in_words_with_its_link_and_an_unknown_type_never_by_code_name(self):
        self.activity = [
            {"id": 1, "created_at": _ago(2), "agent_name": "seo_agent", "action_type": "seo_article_generated",
             "details": {"title": "מדריך", "url": "https://site.example/a"}, "result": {}},
            {"id": 2, "created_at": _ago(3), "agent_name": "x_agent", "action_type": "some_new_thing", "details": {}}]
        events = self.build()["events"]
        self.assertEqual(events[0]["text"], "נכתב מאמר: מדריך")
        self.assertEqual((events[0]["kind"], events[0]["subject"], events[0]["agent"]), ("deliverable", "organic", "uri"))
        self.assertEqual(events[0]["link"], "https://site.example/a")
        self.assertEqual(events[1]["text"], tl.UNDESCRIBED)
        self.assertNotIn("some_new_thing", events[1]["text"])

    def test_approvals_and_what_came_of_them(self):
        self.cards = [
            {"id": 1, "action": "x", "persona": "google", "status": "done", "approver": "client", "decided_by": "client",
             "created_at": _ago(10), "decided_at": _ago(9)},
            {"id": 2, "action": "x", "persona": "general", "status": "expired", "approver": "client", "created_at": _ago(20)},
            {"id": 3, "action": "x", "persona": "general", "status": "cancelled", "decided_by": "system", "created_at": _ago(30)},
            {"id": 4, "action": "x", "persona": "general", "status": "cancelled", "decided_by": "client", "created_at": _ago(31)},
            {"id": 5, "action": "x", "persona": "media", "status": "awaiting_staff", "approver": "admin", "created_at": _ago(1)},
            {"id": 6, "action": "x", "persona": "media", "status": "proposed", "approver": "client", "created_at": _ago(100)}]
        by = {e["id"]: e for e in self.build()["events"]}
        self.assertEqual(by["card:1"]["status"], "approved")
        self.assertEqual(by["card:1"]["took_seconds"] // 60, 60)
        self.assertEqual(by["card:1"]["agent"], "yoav")
        self.assertEqual(by["card:2"]["status"], "expired")
        self.assertEqual(by["card:3"]["status"], "abandoned")
        self.assertEqual(by["card:4"]["status"], "declined")
        self.assertTrue(by["card:5"]["attention"])                       # waiting on the owner
        self.assertEqual(by["card:5"]["status"], "waiting_owner")
        self.assertTrue(by["card:6"]["attention"])                       # the client for more than three days

    def test_a_problem_with_itzik_open_worked_closed_and_how_long(self):
        self.queue = [{"request_id": "q1"}]
        self.requests = [
            {"id": "q1", "at": _ago(1), "requester": "uri", "receiver": "itzik", "kind": "technical_problem",
             "status": "waiting", "params": {"what": "WordPress 500"}},
            {"id": "w1", "at": _ago(8), "requester": "lior", "receiver": "itzik", "kind": "technical_problem",
             "status": "waiting", "params": {"what": "render failed"}},
            {"id": "c1", "at": _ago(5), "closed_at": _ago(4), "requester": "yoav", "receiver": "itzik",
             "kind": "technical_problem", "status": "done", "params": {"what": "token"}, "result": {"answer": "fixed"}},
            {"id": "r1", "at": _ago(2), "requester": "uri", "receiver": "lior", "kind": "image", "status": "done",
             "result": {"link": "https://drive.google.com/x"}}]
        by = {e["id"]: e for e in self.build()["events"]}
        self.assertEqual(by["esc:q1"]["status"], "open")
        self.assertFalse(by["esc:q1"]["attention"])
        self.assertEqual(by["esc:w1"]["status"], "working")
        self.assertTrue(by["esc:w1"]["attention"])                       # past six hours
        self.assertEqual(by["esc:c1"]["status"], "closed")
        self.assertEqual(round(by["esc:c1"]["took_seconds"] / 3600), 1)
        self.assertEqual(by["esc:c1"]["detail"]["answer"], "fixed")
        self.assertEqual(by["req:r1"]["text"], "ביקש מליאור: תמונה")
        self.assertEqual(by["req:r1"]["link"], "https://drive.google.com/x")

    def test_spend_worth_noticing_and_paid_for_nothing(self):
        self.costs = [
            {"id": 1, "created_at": _ago(1), "category": "claude_api", "amount": 0.3, "details": {"usd": 0.05, "input_tokens": 1}},
            {"id": 2, "created_at": _ago(2), "category": "voice_conversation", "amount": 0, "details": {"usd": 2.0}},
            {"id": 3, "created_at": _ago(3), "category": "voice_conversation", "amount": 0,
             "details": {"usd": 0.1, "failed": "llm_error", "failed_reason": "custom_llm generation failed"}}]
        by = {e["id"]: e for e in self.build()["events"]}
        self.assertNotIn("cost:1", by)
        self.assertIn("$2.00", by["cost:2"]["text"])
        self.assertIn("200 קרדיטים", by["cost:2"]["text"])
        self.assertTrue(by["cost:3"]["attention"])
        self.assertIn("שולם ולא הניב כלום", by["cost:3"]["text"])

    def test_social_history_and_alerts(self):
        self.social = [{"id": "s1", "title": "פוסט", "file_id": "a" * 20, "producer": "media", "status": "approved",
                        "created_at": _ago(5), "history": [{"at": _ago(5), "do": "added"},
                                                            {"at": _ago(4), "do": "approved", "by": "client"}]}]
        self.alerts = [{"id": 9, "created_at": _ago(30), "status": "open", "source": "website_agent",
                        "issues": ["client 27: site down"]}]
        by = {e["id"]: e for e in self.build()["events"]}
        self.assertEqual(by["social:s1:1"]["kind"], "client")
        self.assertIn("drive.google.com", by["social:s1:0"]["link"])
        self.assertTrue(by["alert:9"]["attention"])

    def test_an_unreadable_source_is_named_and_the_rest_still_shows(self):
        from agents import client_agent

        def broken(*a, **k):
            raise RuntimeError("db down")
        self._patch(client_agent, "get_activity", broken)
        self.alerts = [{"id": 1, "created_at": _ago(1), "status": "resolved", "resolved_at": _ago(0.5), "issues": ["x"]}]
        out = self.build()
        self.assertEqual(out["gaps"], ["יומן הפעולות"])
        self.assertEqual(len(out["events"]), 1)

    def test_old_events_and_other_subjects_stay_out(self):
        self.activity = [{"id": 1, "created_at": _ago(24 * 40), "agent_name": "seo_agent", "action_type": "seo_article_generated"},
                         {"id": 2, "created_at": _ago(1), "agent_name": "media_agent", "action_type": "media_image_created"}]
        self.assertEqual([e["id"] for e in self.build(days=30)["events"]], ["act:2"])
        self.assertEqual(self.build(days=30, subject="organic")["events"], [])


class ThePage(unittest.TestCase):
    def test_the_route_is_admin_only(self):
        api = _src("core", "api_server.py")
        body = api.split('@app.get("/api/admin/control-room/{client_id}/timeline")', 1)[1].split("\n@app.", 1)[0]
        self.assertIn("_require_admin(request)", body)
        for page in ("client", "login", "profile"):
            self.assertNotIn("/timeline", _src("dashboard", page, "index.html"), page)

    def test_no_panel_was_lost_moving_into_tabs(self):
        page = _src("dashboard", "admin", "index.html")
        view = page.split("async function openControlRoom(", 1)[1].split("\n}\n", 1)[0]
        for panel in ("crAttention", "crBudget", "crCosts", "crManager", "crSocialClient", "crMediaLib", "crGov",
                      "crBrief", "crCredits", "crBranding", "crSettings", "crChat", "crActions", "crPersonaTabs"):
            self.assertEqual(view.count(f'id="{panel}"'), 1, panel)
        for words in ("התראות שקשורות ללקוח", "משוב שהלקוח השאיר", "פעילות אחרונה"):
            self.assertIn(words, view)
        for tab in ("overview", "activity", "organic", "paid", "social", "branding", "repairs", "costs"):
            self.assertIn(f'data-pane="{tab}"', view, tab)
        self.assertIn("דורש תשומת לב", page)
        self.assertIn('"/assets/itzik-chat.js?v=', page)


if __name__ == "__main__":
    unittest.main()
