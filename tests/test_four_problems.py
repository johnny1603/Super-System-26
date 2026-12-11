"""The owner's four problems of 2026-12-12 (client 27, the brand's theme song).

1. The media agent can make music: the client card `create_music` runs the production house's own function.
2. A promise only with something behind it - covered in tests/test_no_wall.py and tests/test_concierge_manager.py.
3. The operator's history is one read-only view (who he dealt with), and he can read his own desk and what is
   already connected before he recommends a purchase.
4. A specialist never announces a standing direction for the brand: the sentence is removed, the proposal goes to
   the account manager, and the manager raises it in fixed words that say nothing is decided.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import agent_actions as aa  # noqa: E402
from core import manager_initiative, music_actions, operator_history, reply_guards  # noqa: E402

LANGS = {"he", "en", "fr", "ar", "ru"}


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Music(unittest.TestCase):
    def setUp(self):
        from core import production_house
        self.ph, self.saved, self.calls, self.alerts = production_house, production_house.music, [], []
        self.saved_alert = aa._alert
        aa._alert = lambda issue: self.alerts.append(issue)

    def tearDown(self):
        self.ph.music = self.saved
        aa._alert = self.saved_alert

    def test_the_card_is_the_clients_and_lior_may_propose_it(self):
        spec = aa.ACTIONS["create_music"]
        self.assertEqual(spec["approver"], "client")
        self.assertTrue(spec["client_requestable"])
        self.assertFalse(spec["internal_only"])
        self.assertIn("media", spec["personas"])
        self.assertIn("general", spec["personas"])
        self.assertIn("create_music", aa.STOP_FINISH)                      # a paid render: one stop mode
        for table in (spec["title"], spec["what"], spec["done"], spec["slow"]["eta"], *spec["refusals"].values()):
            self.assertEqual(set(table), LANGS)
        self.assertIn("create_music", _src("agents", "support_agent.py"))
        self.assertIn("Never say you have no action for music", _src("agents", "support_agent.py"))

    def test_params_are_checked_and_a_song_is_not_instrumental(self):
        spec = aa.ACTIONS["create_music"]
        clean = aa.validate_params(spec, {"brief": "upbeat J-pop theme song, sung in Hebrew", "seconds": "900",
                                          "vocals": "true", "name": "שיר הנושא"}, 27)
        self.assertEqual(clean["seconds"], music_actions.SECONDS_MAX)
        self.assertIs(clean["vocals"], True)
        with self.assertRaises(ValueError):
            aa.validate_params(spec, {"seconds": 30}, 27)                  # no brief
        with self.assertRaises(ValueError):
            aa.validate_params(spec, {"brief": "x", "voice_id": "abc"}, 27)

    def test_the_click_runs_the_production_house_and_reports_what_it_made(self):
        self.ph.music = lambda cid, params: self.calls.append((cid, params)) or {
            "success": True, "file_id": "f1", "link": "https://drive/f1", "seconds": 45, "library_id": "m1",
            "library_name": "שיר הנושא"}
        spec = aa.ACTIONS["create_music"]
        out = spec["run"](27, {"brief": "theme song", "seconds": 45, "vocals": True}, None, row={"language": "he"})
        self.assertEqual(self.calls[0][0], 27)
        self.assertIs(self.calls[0][1]["instrumental"], False)             # vocals asked -> not forced instrumental
        self.assertEqual(self.calls[0][1]["seconds"], 45)
        line = spec["done_message"](out, "he")
        self.assertIn("שיר הנושא", line)
        self.assertIn("45", line)
        self.ph.music = lambda cid, params: {"success": True, "reused": True, "file_id": "f0", "library_name": "ישן"}
        out = spec["run"](27, {"brief": "theme song"}, None, row={})
        self.assertIn(aa._pick(spec["done"], "he")[:0] + "כבר מתאימה", spec["done_message"](out, "he"))

    def test_a_failure_is_said_plainly_with_no_vendor_and_the_owner_hears(self):
        self.ph.music = lambda cid, params: {"success": False, "status": "media_key_not_set", "errors": ["no key"]}
        spec = aa.ACTIONS["create_music"]
        with self.assertRaises(aa.ActionFailed) as caught:
            spec["run"](27, {"brief": "theme song"}, None, row={})
        self.assertEqual(caught.exception.code, "could_not_make")
        self.assertIn("could_not_make", spec["refusals"])
        self.assertEqual(len(self.alerts), 1)
        from core import vendor_names
        for table in (spec["title"], spec["what"], spec["done"], *spec["refusals"].values()):
            for text in table.values():
                self.assertEqual(vendor_names.scrub(text), text) if hasattr(vendor_names, "scrub") else None
                self.assertNotIn("eleven", text.lower())

    def test_the_catalog_and_the_parity_doc_know_it(self):
        from core import feature_catalog
        self.assertIn("music_on_request", feature_catalog.feature_keys())
        self.assertIn("`create_music`", _src("docs", "CHAT_PARITY.md"))
        self.assertIn("HAS NOT RUN LIVE", music_actions.__doc__)           # unverified is said, not hidden


class StandingDirection(unittest.TestCase):
    def test_the_sentence_that_set_the_brands_sound_is_removed(self):
        said = ("הכנתי לכם שיר נושא קצבי. זה יהיה הצליל הקבוע של SHIN SEKAI בכל סרטון. "
                "הקובץ מחכה לכם בספריית המדיה.")
        out, removed = reply_guards.drop_standing_claims(said)
        self.assertEqual(len(removed), 1)
        self.assertIn("הצליל הקבוע", removed[0])
        self.assertNotIn("הקבוע", out)
        self.assertIn("הכנתי לכם שיר נושא קצבי.", out)
        self.assertIn("ספריית המדיה", out)

    def test_five_languages_and_what_is_not_a_brand_decision(self):
        for claim in ("This will be the permanent sound of your brand.",
                      "From now on this jingle opens every video.",
                      "Ce sera désormais la musique officielle de la marque.",
                      "سيكون هذا اللحن الدائم لعلامتكم.",
                      "Это будет фирменный звук вашего бренда.",
                      "מעכשיו זה הסגנון של כל הפוסטים שלכם.",
                      "זה הלוגו הקבוע שלכם."):
            self.assertTrue(reply_guards.is_standing_claim(claim), claim)
        for fine in ("רוצים שזה יהיה הצליל הקבוע של המותג?",                  # a question is the client's to answer
                     "Would you like this to be your permanent sound?",
                     "הכנתי מוזיקה לסרטון הזה.",
                     "Here is a track for this video.",
                     "הלקוחות הקבועים שלכם יאהבו את זה.",                      # no brand thing named
                     "מעכשיו הטיוטות מחכות לכם בלשונית מדיה.",
                     "The file is in your media library."):
            self.assertFalse(reply_guards.is_standing_claim(fine), fine)
        untouched = "הכנתי מוזיקה לסרטון הזה. היא בספרייה."
        self.assertEqual(reply_guards.drop_standing_claims(untouched), (untouched, []))

    def test_the_prompt_says_whose_decision_it_is(self):
        sa = _src("agents", "support_agent.py")
        self.assertIn("STANDING DIRECTION IS NOT YOURS TO SET", sa)
        self.assertIn('"standing_proposal": ""', sa)
        self.assertIn("reply = _standing_direction(client_id, persona_id, message, reply, result)", sa)
        guards = sa[sa.index("def _reply_guards("):]
        block = guards[:guards.index("_standing_direction(")]
        self.assertIn('if persona_id != "general":', block)                # the manager is not guarded: it is his


class ManagerRaisesIt(unittest.TestCase):
    def setUp(self):
        self.store, self.posts = {}, []
        self.saved = (manager_initiative._read, manager_initiative._write, manager_initiative._post)
        manager_initiative._read = lambda cid: dict(self.store.get(cid) or {})
        manager_initiative._write = lambda cid, value: self.store.__setitem__(cid, value)
        manager_initiative._post = lambda cid, text: self.posts.append((cid, text)) or True

    def tearDown(self):
        manager_initiative._read, manager_initiative._write, manager_initiative._post = self.saved

    def test_recorded_once_and_opened_in_fixed_words(self):
        out = manager_initiative.direction_proposed(27, "media", "שהשיר יהיה הצליל הקבוע של המותג", "תכין שיר נושא")
        self.assertTrue(out["queued"])
        again = manager_initiative.direction_proposed(27, "media", "שהשיר יהיה הצליל הקבוע של המותג", "שוב")
        self.assertFalse(again["queued"])                                   # the same proposal: once
        item = self.store[27]["items"][0]
        self.assertEqual((item["kind"], item["from"], item["state"]), ("direction", "media", "waiting"))
        text = manager_initiative._direction_opening(item, "he")
        self.assertIn("ליאור", text)
        self.assertIn("שהשיר יהיה הצליל הקבוע של המותג", text)
        self.assertIn("כלום לא נקבע", text)
        self.assertTrue(text.rstrip().endswith("?"))                        # the client decides
        self.assertIn("Nothing has been decided", manager_initiative._direction_opening(item, "en"))
        for table in (manager_initiative.DIRECTION_LINE, manager_initiative.DIRECTION_OPENING):
            self.assertEqual(set(table), LANGS)
        src = _src("core", "manager_initiative.py")
        opened = src[src.index("def _open("):]
        self.assertIn('if item.get("kind") == "direction":', opened[:opened.index("opening = _opening(")])

    def test_the_specialists_line_is_added_only_when_it_was_recorded(self):
        turn = manager_initiative.specialist_reply
        reply, state, proposal = turn(27, "media", "תכין שיר", "הכנתי שיר. זה יהיה הצליל הקבוע של המותג.", "", "he")
        self.assertEqual(state, "recorded")
        self.assertNotIn("הצליל הקבוע של המותג.", reply)
        self.assertTrue(reply.startswith("הכנתי שיר."))
        self.assertTrue(reply.endswith(manager_initiative.DIRECTION_LINE["he"]))
        self.assertEqual(self.store[27]["items"][0]["kind"], "direction")
        self.assertIn("הצליל הקבוע", proposal)
        # nothing proposed, nothing announced: the reply is untouched
        plain = "הכנתי מוזיקה לסרטון הזה."
        self.assertEqual(turn(27, "media", "תכין שיר", plain, None, "he"), (plain, "", ""))
        # the record failed: NO promise is added, and the caller is told so it alerts the owner
        manager_initiative._write = lambda cid, value: (_ for _ in ()).throw(RuntimeError("down"))
        reply, state, _ = turn(27, "meta", "פוסט", "הכנתי פוסט.", "שהצבע הזה יהיה הצבע הקבוע של המותג", "he")
        self.assertEqual((reply, state), ("הכנתי פוסט.", "not_recorded"))
        sa = _src("agents", "support_agent.py")
        wired = sa[sa.index("def _standing_direction("):sa.index("def _zone_labelled(")]
        self.assertIn("manager_initiative.specialist_reply(", wired)
        self.assertIn('if state == "not_recorded":', wired)
        self.assertIn("alert_handoff(", wired)


class OperatorHistory(unittest.TestCase):
    def setUp(self):
        from core import operator_actions, operator_agent, operator_changes, technical_escalation, work_requests
        self.mods = (work_requests, technical_escalation, operator_changes, operator_actions, operator_agent)
        self.saved = (work_requests.listing, technical_escalation._read, operator_changes.recent,
                      operator_actions.recent_audit, operator_agent._db)
        work_requests.listing = lambda client_id=None, limit=100: [
            {"id": "r1", "at": "2026-12-11T10:00:00+00:00", "requester": "lior", "receiver": "itzik",
             "kind": "technical_problem", "client_id": 27, "status": "done", "closed_at": "2026-12-11T10:20:00+00:00",
             "params": {"what": "A CLIENT IS WAITING: no action creates music"}, "result": {"answer": "prepared a fix"}},
            {"id": "r2", "at": "2026-12-11T09:00:00+00:00", "requester": "uri", "receiver": "lior", "kind": "image",
             "client_id": 27, "status": "done"},
            {"id": "r3", "at": "2026-12-11T08:00:00+00:00", "requester": "johnny", "receiver": "itzik",
             "kind": "technical_problem", "client_id": None, "status": "waiting",
             "params": {"what": "[UNCLASSIFIED ALERT] [direct: monitor] something odd"}}]
        technical_escalation._read = lambda: {"queue": [{"request_id": "r3", "agent": "johnny", "client_id": None,
                                                         "what": "[UNCLASSIFIED ALERT] something odd",
                                                         "at": "2026-12-11T08:00:00+00:00", "unclassified": True}]}
        operator_changes.recent = lambda limit=10: [
            {"id": "c1", "title": "fix the read", "what_he": "תיקון", "status": "proposed", "files": ["core/x.py"],
             "created_at": "2026-12-11T11:00:00+00:00", "updated_at": "2026-12-11T11:00:00+00:00"},
            {"id": "c2", "title": "auto fix", "what_he": "תיקון", "status": "deployed", "files": ["core/y.py"],
             "created_at": "2026-12-10T11:00:00+00:00", "updated_at": "2026-12-10T12:00:00+00:00", "autonomous": True}]
        operator_actions.recent_audit = lambda limit=50: [
            {"at": "2026-12-11T12:00:00+00:00", "entry": "tier2 run_health_check OK by איציק for owner at 2026-12-11T12:00:00 — {'client_id': 27}"},
            {"at": "2026-12-10T12:00:00+00:00", "entry": "tier3 autonomous merge by agent request at 2026-12-10T12:00:00 — change c2"}]

        class _Query:
            def __getattr__(self, name):
                return lambda *a, **k: self

            def execute(self):
                class _R:
                    data = [{"id": 5, "created_at": "2026-12-11T13:00:00+00:00", "kind": "report", "content": "📋 דוח\nסיכום",
                             "meta": {"report": {"title": "דוח חיבורים", "summary_he": "הכול תקין"}}, "client_id": 27},
                            {"id": 4, "created_at": "2026-12-10T12:30:00+00:00", "kind": "message",
                             "content": "[lior -> request r1] prepared; waits for the owner's code", "meta": {"autonomous": True},
                             "client_id": 27},
                            {"id": 3, "created_at": "2026-12-10T10:00:00+00:00", "kind": "message", "content": "שלום", "meta": {},
                             "client_id": None}]
                return _R()
        operator_agent._db = lambda: _Query()

    def tearDown(self):
        wr, te, oc, oa, ag = self.mods
        wr.listing, te._read, oc.recent, oa.recent_audit, ag._db = self.saved

    def test_one_time_line_that_says_with_whom(self):
        out = operator_history.view()
        self.assertEqual(out["unread"], [])
        items = out["items"]
        self.assertEqual([i["at"] for i in items], sorted((i["at"] for i in items), reverse=True))
        kinds = {i["kind"] for i in items}
        self.assertEqual(kinds, {"request", "queued", "change", "action", "report"})
        self.assertNotIn("r2", [i.get("ref") for i in items])                # a request to another agent is not his
        lior = next(i for i in items if i.get("ref") == "r1" and i["kind"] == "request")
        self.assertEqual((lior["with"], lior["agent"], lior["client_id"], lior["status"]), ("agent", "lior", 27, "done"))
        self.assertIn("prepared a fix", lior["detail"])
        self.assertEqual(next(i for i in items if i["kind"] == "queued")["with"], "system")
        by_ref = {i["ref"]: i for i in items if i["kind"] == "change"}
        self.assertEqual((by_ref["c1"]["with"], by_ref["c2"]["with"]), ("owner", "agent"))
        actions = [i for i in items if i["kind"] == "action"]
        self.assertEqual({a["with"] for a in actions}, {"owner", "agent"})
        reports = [i for i in items if i["kind"] == "report"]
        self.assertEqual(len(reports), 2)                                    # the plain chat line is not history
        self.assertEqual(next(r for r in reports if r["with"] == "agent")["agent"], "lior")
        self.assertEqual(out["counts"]["open"], 2)
        only = operator_history.view(whom="agent")["items"]
        self.assertTrue(only and all(i["with"] == "agent" for i in only))
        self.assertTrue(all(i["client_id"] == 27 for i in operator_history.view(client_id=27)["items"]))

    def test_a_source_that_cannot_be_read_is_named_not_shown_empty(self):
        self.mods[2].recent = lambda limit=10: (_ for _ in ()).throw(RuntimeError("down"))
        out = operator_history.view()
        self.assertTrue(any("code changes" in u for u in out["unread"]))
        self.assertTrue(out["items"])

    def test_it_is_read_only_and_admin_only(self):
        src = _src("core", "operator_history.py")
        for write in (".insert(", ".upsert(", ".update(", ".delete(", "log_communication", "_write(", "_save("):
            self.assertNotIn(write, src)
        api = _src("core", "api_server.py")
        route = api[api.index('@app.get("/api/admin/operator/history")'):][:500]
        self.assertIn("_operator_admin(request)", route)
        page = _src("dashboard", "admin", "operator", "index.html")
        self.assertIn('id="historyCard"', page)
        self.assertIn("call('/history'", page)
        self.assertIn("loadHistory();", page)

    def test_the_operator_checks_what_is_connected_before_recommending_a_purchase(self):
        from core import operator_agent
        for tool in ("what_is_connected", "requests_to_me", "my_history"):
            self.assertIn(tool, operator_agent.TOOL_NAMES)
            self.assertIn(tool, operator_agent.TOOL_LABELS_HE)
            self.assertIn(tool, {t["name"] for t in operator_agent.tools_for("read")})
        self.assertIn("NEVER recommend a new vendor", operator_agent.SYSTEM)
        self.assertIn("requests_to_me", operator_agent.SYSTEM)
        os.environ["ELEVENLABS_MEDIA_KEY"] = "sk_not_a_real_key_for_the_test"
        try:
            out = operator_history.connected()
        finally:
            del os.environ["ELEVENLABS_MEDIA_KEY"]
        music = next(r for r in out["connected"] if r.get("key_name") == "ELEVENLABS_MEDIA_KEY")
        self.assertEqual(music["state"], "set")
        self.assertIn("music", music["does"])
        self.assertNotIn("sk_not_a_real_key_for_the_test", repr(out))        # a name and a state, never the value
        self.assertIn("create_music", music["used_by"])

    def test_the_owners_script_reads_the_key_the_one_way(self):
        script = _src("scripts", "owed_answers.sh")
        self.assertIn("lib/admin_key.sh", script)
        self.assertIn("load_admin_key", script)
        self.assertNotIn("\r", script)
        self.assertNotIn("echo \"$AK\"", script)
        api = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/owed-answers", dependencies=[Depends(_require_admin_key)])', api)


if __name__ == "__main__":
    unittest.main()
