"""2026-12-12, client 27. Four things the owner met in one evening:

1. THE STORE BEHIND THE SHELVES: `core/work_requests._db` read its address and key from a file that is not in the
   deployed image, so the music / voices / sounds page (and everything else kept there) could not be read.
2. THE SHELVES PAGE: dark like the rest of the product; an empty shelf is a designed state; a failed load is one line
   with a retry and never looks like an empty shelf.
3. AN AGENT WHO DOES NOT SEE HIS OWN ACTION: a gap declared for something a listed action does is proposed by code.
4. A READY ANSWER NEVER DIES UNSPOKEN: when the call ended first, the client is told in writing where it is.

    python tests/test_ready_answer_and_own_action.py
"""
import os
import re
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

for _name in ("httpx", "anthropic", "supabase"):
    sys.modules.setdefault(_name, types.ModuleType(_name))
sys.modules["anthropic"].__dict__.setdefault("Anthropic", lambda *a, **k: None)
sys.modules["supabase"].__dict__.setdefault("create_client", lambda *a, **k: None)

from test_voice import Base, vs  # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


PAGE = _src("dashboard", "client", "index.html")
STYLE = PAGE[:PAGE.index("</style>")]


class TheStore(unittest.TestCase):
    def test_nothing_reads_a_file_that_is_not_deployed(self):
        with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as f:
            self.assertIn("config/secrets.py", f.read())          # it is not in the image: nothing may import it
        for folder in ("core", "agents"):
            for name in sorted(os.listdir(os.path.join(ROOT, folder))):
                if name.endswith(".py"):
                    self.assertIsNone(re.search(r"^\s*(from|import) config\.secrets", _src(folder, name), re.M),
                                      f"{folder}/{name}")

    def test_the_store_uses_the_one_database_client(self):
        body = _src("core", "work_requests.py")
        body = body[body.index("def _db():"):body.index("def _read(key")]
        self.assertIn("admin_service._db()", body)
        self.assertNotIn("create_client", body)


class TheShelvesPage(unittest.TestCase):
    def test_it_is_dark_like_the_rest(self):
        rules = re.findall(r"^[#.](?:al|ex)[\w-]*[^{\n]*\{[^}]*\}", STYLE, re.M)
        self.assertGreater(len(rules), 15)
        for rule in rules:
            for light in ("#fff;", "#ffffff", "rgba(0,0,0", "#8A8A8A", "#3D3D3D"):
                self.assertNotIn(light, rule.replace("color:#fff; border:none", ""), rule[:60])
        self.assertIn("background:var(--panel)", re.search(r"^\.al-shelf \{[^}]*\}", STYLE, re.M).group(0))

    def test_an_error_is_never_drawn_as_an_empty_shelf(self):
        draw = PAGE[PAGE.index("function drawAudioLibrary()"):PAGE.index("function alFind(id)")]
        self.assertNotIn("al_error", draw)                         # the one failure line lives above the shelves
        self.assertIn("failed.hidden = alUI.state !== 'failed'", draw)
        self.assertIn("alEmptyHtml(shelf)", draw)
        box = PAGE[PAGE.index('id="alBox"'):PAGE.index("<!-- /viewSounds -->")]
        self.assertEqual(box.count('data-i18n="al_error"'), 1)
        self.assertIn('onclick="loadAudioLibrary()"', box)
        load = PAGE[PAGE.index("async function loadAudioLibrary()"):PAGE.index("function alEmptyHtml")]
        self.assertNotIn("alUI.data = null", load)                 # a failed refresh keeps what was already shown

    def test_an_empty_shelf_says_what_puts_something_there(self):
        empty = PAGE[PAGE.index("function alEmptyHtml(shelf)"):PAGE.index("function alItemHtml")]
        for part in ("al_empty_' + shelf", "al_empty_hint_' + shelf", "al_ask_' + shelf", "ADMIN_VIEW ? ''"):
            self.assertIn(part, empty)
        for shelf in ("music", "voice", "sound"):
            for key in (f"al_empty_{shelf}", f"al_empty_hint_{shelf}", f"al_ask_{shelf}", f"al_ask_draft_{shelf}"):
                line = re.search(rf"^  {key}: \{{(.*)\}},?$", PAGE, re.M)
                self.assertTrue(line, key)
                for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                    self.assertIn(lang, line.group(1), key)
        self.assertIn("ליאור", re.search(r"^  al_empty_hint_music: \{ he:'([^']*)'", PAGE, re.M).group(1))
        # the button opens his chat with a first line the client finishes himself: nothing is sent for him
        ask = PAGE[PAGE.index("function alAsk(shelf)"):PAGE.index("function alItemHtml")]
        self.assertIn("openAgentWindow('media')", ask)
        self.assertNotIn("sendInWindow", ask)


class OwnAction(unittest.TestCase):
    def setUp(self):
        from agents import support_agent
        from core import chat_fallback
        self.sa, self.calls, self.alerts, self.answer = support_agent, [], [], {}
        saved = (support_agent.safe_claude_json_call, chat_fallback.alert_once, support_agent.log_step)
        self.addCleanup(lambda: (setattr(support_agent, "safe_claude_json_call", saved[0]),
                                 setattr(chat_fallback, "alert_once", saved[1]), setattr(support_agent, "log_step", saved[2])))
        support_agent.safe_claude_json_call = self._model
        chat_fallback.alert_once = lambda *a, **k: self.alerts.append(a)
        support_agent.log_step = lambda *a, **k: None
        self.payload = {"available_actions": [{"name": "create_music", "does": "makes a track", "params": {"brief": "text"}}],
                        "conversation_history": [], "reply_language": "he"}

    def _model(self, system, user, **kw):
        self.calls.append(user)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def _gap(self, **more):
        return {"reply": "כרטיס הפקת המוזיקה עוד לא נפתח בחשבון שלך.", "capability_gap": "no music card", **more}

    def _look(self, result):
        return self.sa._second_look(27, "media", "Lior", "אני רוצה שיר נושא למותג", result, self.payload)

    def test_a_gap_for_what_a_listed_action_does_becomes_the_card(self):
        self.answer = {"action": "create_music", "params": {"brief": "שיר נושא"}, "reply": "מכין לך את השיר, הכרטיס כאן."}
        result = self._gap(needs_human_followup=True)
        self.assertEqual(self._look(result), "create_music")
        self.assertEqual(result["proposed_action"]["name"], "create_music")
        self.assertEqual((result["capability_gap"], result["needs_human_followup"]), ("", False))
        self.assertNotIn("לא נפתח", result["reply"])
        self.assertEqual(len(self.alerts), 1)                       # the owner hears that the agent missed his own action

    def test_a_real_gap_stands(self):
        for answer in ({"action": ""}, {"action": "send_rocket"}, {}):
            self.answer, result = answer, self._gap()
            self.assertEqual(self._look(result), "")
            self.assertEqual(result["capability_gap"], "no music card")
            self.assertNotIn("proposed_action", result)
        self.assertEqual(self.alerts, [])

    def test_it_runs_only_on_a_gap_with_nothing_proposed(self):
        self.answer = {"action": "create_music"}
        for result in ({"reply": "הנה", "proposed_action": {"name": "create_music", "params": {}}, "capability_gap": "x"},
                       {"reply": "השיר בדרך."},
                       self._gap(refusal="not_in_package"), self._gap(handoff_topic="billing"), self._gap(out_of_scope=True)):
            self.assertEqual(self._look(result), "")
        self.payload["available_actions"] = []
        self.assertEqual(self._look(self._gap()), "")
        self.assertEqual(self.calls, [])                            # no model call was paid for any of them

    def test_it_never_raises(self):
        self.answer = RuntimeError("timeout")
        result = self._gap()
        self.assertEqual(self._look(result), "")
        self.assertEqual(result["capability_gap"], "no music card")

    def test_the_prompt_says_the_list_outranks_the_conversation(self):
        self.assertIn("THE LIST IS READ FRESH FOR EVERY MESSAGE AND OUTRANKS THE CONVERSATION", _src("agents", "support_agent.py"))


class ReadyAnswer(Base):
    def setUp(self):
        super().setUp()
        self.written = []
        import core
        fake = types.SimpleNamespace(voice_note=lambda line: self.written.append(line))
        saved = (sys.modules.get("core.operator_agent"), getattr(core, "operator_agent", None))
        sys.modules["core.operator_agent"], core.operator_agent = fake, fake

        def back():
            if saved[0] is not None:
                sys.modules["core.operator_agent"] = saved[0]
            else:
                sys.modules.pop("core.operator_agent", None)
            if saved[1] is not None:
                core.operator_agent = saved[1]
            else:
                delattr(core, "operator_agent")
        self.addCleanup(back)

    def _ended(self):
        started = self._open()
        vs.end(started["session"], "admin-1")
        return started["session"]

    def test_ready_after_the_call_ended_is_said_in_writing_once(self):
        sid = self._ended()
        job = vs._job(sid)
        for n in range(2):
            vs._publish(sid, job, f"answer {n}", {"key": f"k{n}"})
        row = vs._session(sid)
        self.assertEqual(self.written, [vs.UNSPOKEN["he"]])         # one line, however many answers
        self.assertFalse(row.get("owed"))                           # not left owed for a call that will never come
        self.assertEqual([t.get("after_the_call_ended") for t in row["traces"]], [True, True])

    def test_a_failed_turn_points_at_no_answer(self):
        sid = self._ended()
        vs._publish(sid, vs._job(sid), "trouble", {"key": "k", "failed": True})
        self.assertEqual(self.written, [])

    def test_an_answer_still_owed_when_the_call_ends(self):
        started = self._open()
        sid = started["session"]
        vs._publish(sid, vs._job(sid), "the answer", {"key": "k"})    # nobody on the line: kept on the stored row
        self.assertEqual(vs._session(sid).get("owed"), ["the answer"])
        self.assertEqual(self.written, [])                          # the call is alive: it may still be spoken
        out = vs.end(sid, "admin-1")
        row = vs._session(sid)
        self.assertTrue(out["answer_in_writing"])
        self.assertEqual((self.written, row.get("owed")), ([vs.UNSPOKEN["he"]], []))
        self.assertTrue(row["traces"][-1]["after_the_call_ended"])

    def test_a_call_that_owes_nothing_writes_nothing(self):
        started = self._open()
        self.assertFalse(vs.end(started["session"], "admin-1")["answer_in_writing"])
        self.assertEqual(self.written, [])

    def test_the_line_is_in_five_languages_and_names_no_vendor(self):
        self.assertEqual(set(vs.UNSPOKEN), {"he", "en", "fr", "ar", "ru"})

    def test_the_record_says_why_and_where(self):
        session, trace_src = _src("core", "voice_session.py"), _src("core", "voice_trace.py")
        for part in ('"why_failed"', "covered_by_another_turn", "empty_reply", 'f"error:{type(e).__name__}"'):
            self.assertIn(part, session)
        self.assertIn("THE CALL HAD ALREADY ENDED", trace_src)
        self.assertIn('trace.get("why_failed")', trace_src)
        # his own holding line starts with the question, not a fifth of a second into the wait
        turn = session[session.index("def turn("):]
        self.assertLess(turn.index("hold = _start_holding(agent, text, row, client_id, sid)"), turn.index("while _busy(job) and"))

    def test_a_voice_turn_is_timed_from_inside(self):
        api = _src("core", "api_server.py")
        brain = api[api.index("def _voice_client_brain"):]
        brain = brain[:brain.index("\ndef ", 10)]
        for part in ("chat_timing.start(", 'chat_timing.flag("voice", True)', "chat_timing.finish(token)"):
            self.assertIn(part, brain)


class TurnCheck(unittest.TestCase):
    def test_the_owner_can_ask_what_the_agent_would_answer(self):
        api = _src("core", "api_server.py")
        at = api.index('"/api/admin/agent-turn-check/{client_id}"')
        self.assertIn("_require_admin_key", api[at:at + 200])
        script = open(os.path.join(ROOT, "scripts", "agent_turn_check.sh"), "rb").read()
        self.assertNotIn(b"\r\n", script)
        self.assertIn(b"load_admin_key", script)
        self.assertNotIn(b"echo $ADMIN_KEY", script)


if __name__ == "__main__":
    unittest.main()
