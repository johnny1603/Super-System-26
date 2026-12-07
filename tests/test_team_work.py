"""What the team did for you (core/team_work): the client's list is finished work of the five people he knows, in
plain words - never the admin timeline. Stdlib only."""
import os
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

from core import team_work as tw  # noqa: E402


def _ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return type("R", (), {"data": self.rows})()


class Base(unittest.TestCase):
    def setUp(self):
        from agents import client_agent
        from core import agent_actions, social_queue, work_requests, manager_identity, client_language
        now = _ago(1)
        self.activity = [
            {"created_at": now, "agent_name": "seo_agent", "action_type": "seo_article_generated",
             "details": {"title": "איך לבחור ElevenLabs לעסק"}, "result": {}},
            {"created_at": now, "agent_name": "seo_agent", "action_type": "seo_article_generated", "details": {"title": "שני"}},
            {"created_at": now, "agent_name": "tiktok_content_agent", "action_type": "content_published", "details": {}},
            {"created_at": now, "agent_name": "meta_content_agent", "action_type": "content_published", "details": {}},
            {"created_at": now, "agent_name": "google_ads_agent", "action_type": "campaign_created", "details": {}},
            {"created_at": now, "agent_name": "media_agent", "action_type": "media_image_created", "details": {},
             "result": {"success": False}},                                         # failed: not work done
            {"created_at": now, "agent_name": "google_ads_agent", "action_type": "ads_issue_detected", "details": {}},
            {"created_at": now, "agent_name": "paypal_service", "action_type": "invoice_paid", "details": {}},
            {"created_at": _ago(24 * 60), "agent_name": "seo_agent", "action_type": "seo_article_generated", "details": {}},
        ]
        self.cards = [{"action": "build_google_report", "status": "done", "created_at": now, "finished_at": now}]
        self.requests = [
            {"at": now, "closed_at": now, "requester": "uri", "receiver": "lior", "kind": "image", "status": "done"},
            {"at": now, "requester": "uri", "receiver": "itzik", "kind": "technical_problem", "status": "done"},
            {"at": now, "requester": "uri", "receiver": "lior", "kind": "video", "status": "failed"},
        ]
        self.social = [{"id": "p1", "producer": "content", "history": [{"at": now, "do": "added"}, {"at": now, "do": "rejected"}]}]
        patches = [
            (client_agent, "get_activity", lambda cid, limit=50: list(self.activity)),
            (agent_actions, "_db", lambda: type("D", (), {"table": lambda s, n: _Query(self.cards)})()),
            (social_queue, "items", lambda cid: list(self.social)),
            (work_requests, "listing", lambda cid, limit=50: list(self.requests)),
            (manager_identity, "for_client_id", lambda cid, lang=None: {"gender": "female"}),
            (client_language, "resolve", lambda cid, lang=None: lang or "he"),
        ]
        for obj, name, value in patches:
            old = getattr(obj, name)
            setattr(obj, name, value)
            self.addCleanup(setattr, obj, name, old)


class TheList(Base):
    def test_only_finished_work_in_plain_words(self):
        items = tw.build(27, "he")["items"]
        texts = [(i["persona"], i["text"]) for i in items]
        self.assertIn(("website", "כתב 2 מאמרים לאתר"), texts)                   # grouped, the month-old one outside
        self.assertIn(("meta", "פרסמה פוסט"), texts)                               # Maya is a woman
        self.assertIn(("meta", "שלחה סרטון לחשבון שלך, מוכן לפרסום"), texts)       # an inbox upload is not "published"
        self.assertIn(("google", "הקים קמפיין, מוכן להפעלה"), texts)               # created paused: never "running"
        self.assertIn(("google", "הכין לך דוח על הקמפיינים"), texts)
        self.assertIn(("media", "הכין תמונה בשביל אורי"), texts)                   # teammates help each other
        self.assertIn(("meta", "הכינה פוסט"), texts)
        joined = " ".join(t for _, t in texts)
        for never in ("איציק", "תקלה", "בעיה", "חשבונית", "אישור", "נכשל"):
            self.assertNotIn(never, joined)
        self.assertNotIn("הכין תמונה\"", joined)
        self.assertEqual(sum(1 for i in items if i["persona"] == "media"), 1)      # the failed image is not there
        article = next(i for i in items if i["text"].startswith("כתב 2"))
        self.assertFalse(any("ElevenLabs" in t for t in article["titles"]))       # a vendor name never reaches him

    def test_every_language_and_both_genders_are_written(self):
        for key, spec in tw.WORK.items():
            for form in ("one", "many"):
                for lang in tw.LANGS:
                    self.assertIn(lang, spec[form], (key, form, lang))
                    for gender in ("m", "f"):
                        text = tw.sentence(key, lang, gender, 1 if form == "one" else 3, thing="x", other="y")
                        self.assertTrue(text and "{" not in text, (key, form, lang, gender, text))
                        if form == "many":
                            self.assertIn("3", text, (key, lang))
        en = [i["text"] for i in tw.build(27, "en")["items"]]
        self.assertIn("wrote 2 articles for your site", en)

    def test_a_subject_page_shows_its_own_work(self):
        paid = tw.build(27, "he", subject="paid")["items"]
        self.assertTrue(paid and all(i["subject"] == "paid" for i in paid))
        self.assertTrue(all(i["subject"] == "organic" for i in tw.build(27, "he", subject="organic")["items"]))

    def test_a_source_that_fails_is_left_out_silently(self):
        from agents import client_agent
        old = client_agent.get_activity
        client_agent.get_activity = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down"))
        try:
            items = tw.build(27, "he")["items"]
        finally:
            client_agent.get_activity = old
        self.assertTrue(items)                                                     # the other sources still speak


class ThePage(unittest.TestCase):
    def test_the_route_and_the_page(self):
        api = open(os.path.join(ROOT, "core", "api_server.py"), encoding="utf-8").read()
        route = api.split('@app.get("/api/client/team-work")')[1].split("\n@app.")[0]
        self.assertIn("_require_session(request)", route)
        page = open(os.path.join(ROOT, "dashboard", "client", "index.html"), encoding="utf-8").read()
        self.assertIn("loadTeamDid(document.getElementById('activityListMain'))", page)
        self.assertNotIn("a.agent_name + ' — ' + a.action_type", page)             # a code name never reaches the client
        for subject in ("organic", "paid", "social", "media", "landing"):
            self.assertIn(f'class="activity-list team-did" data-subject="{subject}"', page)
        from core import i18n_gaps
        self.assertIn("core/team_work.py", i18n_gaps.CLIENT_FACING)


if __name__ == "__main__":
    unittest.main()
