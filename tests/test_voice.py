"""Voice conversation and read-aloud (docs/VOICE.md): one brain, identity minted by the server, nothing approved by
voice, one record, metered from the first version.

    python tests/test_voice.py
"""
import json
import os
import sys
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_httpx = sys.modules.setdefault("httpx", types.ModuleType("httpx"))
if not hasattr(_httpx, "Response"):
    _httpx.Response = type("Response", (), {})

from core import elevenlabs_service, voice_agents, voice_meter, voice_session as vs   # noqa: E402

REAL_BRAIN = vs._brain                    # the tests below replace the seam; this is the function itself
sys.modules.setdefault("supabase", types.SimpleNamespace(create_client=lambda *a, **k: None))


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.store, self.asked, self.notes, self.costs, self.settings = {}, [], [], [], {}
        self.reply = {"reply": "הכול תקין. הגרסה האחרונה עלתה לפני שעה.", "cards": [], "metrics": {"kind": "status"}}
        self._env("SESSION_SECRET_KEY", "test-secret")
        self._env(voice_agents.KEY_ENV, "vendor-key")
        self._patch(vs, "_read", lambda key: json.loads(json.dumps(self.store.get(key))) if key in self.store else None)
        self._patch(vs, "_write", lambda key, value: self.store.__setitem__(key, json.loads(json.dumps(value))))
        self._patch(vs, "_brain", self._brain)
        self._patch(vs, "_brain_note", lambda agent, line, who, cid: self.notes.append(line))
        self._patch(voice_meter, "_record_cost", lambda cat, cid, usd, details: self.costs.append((cat, cid, usd, details)))
        self._patch(voice_meter, "_setting", lambda key, default="": self.settings.get(key, default))
        self._patch(vs, "daily_cap_minutes", lambda: 60)
        self.held = []
        self._patch(vs, "_hold", lambda sid: self.held.append(sid))
        self._patch(elevenlabs_service, "conversation_signed_url", lambda key, agent_id: f"wss://vendor.example/{agent_id}?sig=1")
        self._patch(elevenlabs_service, "conversation_details", lambda key, cid: {"status": "processing"})
        self.store[voice_agents.STORE] = {"itzik": {"agent_id": "agent_1"}}
        vs._running.clear()
        voice_meter._cache.clear()
        voice_meter._flights.clear()

    def _brain(self, agent, text, who, client_id):
        self.asked.append((agent, text, who, client_id))
        return self.reply() if callable(self.reply) else self.reply

    def _env(self, name, value):
        old = os.environ.get(name)
        os.environ[name] = value
        self.addCleanup(lambda: os.environ.__setitem__(name, old) if old is not None else os.environ.pop(name, None))

    def _patch(self, obj, name, value):
        saved = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(lambda: setattr(obj, name, saved))

    def _open(self):
        return vs.start("itzik", "admin-1")

    def _call(self, started, text, history=()):
        body = {"model": "uallak-itzik", "stream": True, "elevenlabs_extra_body": {"token": started["token"]},
                "messages": [{"role": "system", "content": "x"}] + [{"role": "user", "content": t} for t in history]
                + [{"role": "user", "content": text}]}
        sid, row, _ = vs.authorize(vs.llm_secret(), body)
        return list(vs.turn(sid, row, body))

    @staticmethod
    def _said(stream) -> str:
        data = [json.loads(line[6:]) for line in stream if line.startswith("data: {")]
        return "".join(c["choices"][0]["delta"].get("content", "") for c in data)


class Identity(Base):
    def test_the_token_is_ours_and_nothing_else_names_the_speaker(self):
        started = self._open()
        data = vs.read_token(started["token"])
        self.assertEqual((data["a"], data["c"], data["s"]), ("itzik", None, started["session"]))
        payload, sig = started["token"].split(".")
        for forged in (payload + "." + "0" * len(sig), "x" + started["token"], "", "a.b"):
            with self.assertRaises(vs.VoiceError):
                vs.read_token(forged)
        with self.assertRaises(vs.VoiceError) as late:
            vs.read_token(vs.make_token("s", "itzik", None, time.time() - 5))
        self.assertEqual(late.exception.code, "ERR_VOICE_EXPIRED")
        os.environ["SESSION_SECRET_KEY"] = "another"
        with self.assertRaises(vs.VoiceError):
            vs.read_token(started["token"])

    def test_the_vendors_call_needs_both_locks(self):
        started = self._open()
        body = {"elevenlabs_extra_body": {"token": started["token"]}, "messages": []}
        for header in ("", "wrong", vs.llm_secret()[:-1]):
            with self.assertRaises(vs.VoiceError) as e:
                vs.authorize(header, body)
            self.assertEqual(e.exception.code, "ERR_VOICE_CALLER")
        with self.assertRaises(vs.VoiceError):
            vs.authorize(vs.llm_secret(), {"messages": []})                                 # no token
        with self.assertRaises(vs.VoiceError) as e:                                          # a token for no stored session
            vs.authorize(vs.llm_secret(), {"elevenlabs_extra_body": {"token": vs.make_token("f" * 32, "itzik", None, time.time() + 60)}})
        self.assertEqual(e.exception.code, "ERR_VOICE_SESSION")
        with self.assertRaises(vs.VoiceError):                                               # a real session, another client in the token
            vs.authorize(vs.llm_secret(), {"elevenlabs_extra_body": {"token": vs.make_token(started["session"], "itzik", 27, time.time() + 60)}})
        self.assertEqual(vs.authorize(vs.llm_secret(), {"custom_llm_extra_body": {"token": started["token"]}})[0], started["session"])

    def test_the_gate_is_per_client_and_only_client_27_is_open(self):
        # THE OWNER, 2026-12-06: all eight agents have a voice; a client agent opens ONLY for an open client
        clients = ("johnny", "nissim", "elinor", "uri", "yoav", "maya", "lior")
        self.assertEqual(voice_agents.open_clients(), {27})
        self.assertEqual(voice_agents.OPEN_CLIENTS_DEFAULT, "27")
        for agent in clients:
            self.assertTrue(voice_agents.open_for(agent, 27), agent)
            for other in (None, 0, 1, 26, 28, "27x"):
                self.assertFalse(voice_agents.open_for(agent, other), (agent, other))
            for closed in (28, None):
                with self.assertRaises(vs.VoiceError) as e:
                    vs.start(agent, "client:28", client_id=closed)
                self.assertEqual(e.exception.code, "ERR_VOICE_NOT_OPEN")                     # the privacy policy first
            with self.assertRaises(vs.VoiceError) as e:
                vs.start(agent, "client:27", client_id=27)
            self.assertEqual(e.exception.code, "ERR_VOICE_NOT_SET_UP")                       # past the gate: its vendor agent is next
        # Itzik is the owner's: never inside a client's account, whichever client
        self.assertTrue(voice_agents.open_for("itzik", None))
        self.assertFalse(voice_agents.open_for("itzik", 27))
        self.assertFalse(voice_agents.open_for("nobody", 27))
        # the setting decides, and an unreadable or empty one never opens anybody else
        saved = voice_agents.open_clients
        try:
            from core import admin_service
            real = admin_service.get_setting
            admin_service.get_setting = lambda key, default=None: "27, 31" if key == voice_agents.OPEN_CLIENTS_SETTING else real(key, default)
            self.assertEqual(voice_agents.open_clients(), {27, 31})
            admin_service.get_setting = lambda key, default=None: "" if key == voice_agents.OPEN_CLIENTS_SETTING else real(key, default)
            self.assertEqual(voice_agents.open_clients(), set())
            self.assertFalse(voice_agents.open_for("maya", 27))
        finally:
            admin_service.get_setting = real
            voice_agents.open_clients = saved

    def test_which_agent_speaks_in_a_window_is_decided_by_the_server(self):
        import agents.client_agent as ca
        from core import manager_identity
        saved = ca.get_client
        try:
            ca.get_client = lambda cid: {"id": cid, "manager_key": "elinor"}
            key = manager_identity.key_for(ca.get_client(27))
            self.assertEqual(voice_agents.agent_for(27, "general"), key)
            self.assertEqual([voice_agents.agent_for(27, p) for p in ("google", "meta", "website", "media")],
                             ["yoav", "maya", "uri", "lior"])
            self.assertEqual(voice_agents.agent_for(27, "itzik"), "")
            self.assertEqual({voice_agents.persona_of(a) for a in ("johnny", "nissim", "elinor")}, {"general"})
        finally:
            ca.get_client = saved
        api = _src("core", "api_server.py")
        block = api.split("# ─── Voice for the CLIENT agents", 1)[1].split("def _voice_llm", 1)[0]
        self.assertNotIn("client_id: int =", block)                                          # no client id in any request body
        self.assertNotIn("agent: str", block.split("class ClientVoiceStartRequest", 1)[1].split("def _client_voice(", 1)[0])
        self.assertEqual(block.count("client_id = _require_session(request)"), 6)            # the client is the session's (+ /failed, 2026-12-08)
        self.assertIn("voice_agents.open_for_client(client_id)", block)

    def test_a_client_agents_turn_is_its_own_chat_turn_and_decides_nothing(self):
        from core import agent_actions, chat_approval, voice_mode
        heard = []
        saved = vs._client_brain
        self.store[voice_agents.STORE]["maya"] = {"agent_id": "agent_maya"}
        try:
            vs.set_client_brain(lambda cid, persona, text: heard.append((cid, persona, text, voice_mode.active())) or
                                {"reply": "יש 3 פוסטים השבוע.", "cards": []})
            out = REAL_BRAIN("maya", "מה מתוכנן השבוע?", "client:27", 27)
            self.assertEqual(heard, [(27, "meta", "מה מתוכנן השבוע?", True)])                 # her own window, under voice mode
            self.assertEqual(out["reply"], "יש 3 פוסטים השבוע.")
            self.assertFalse(voice_mode.active())
            with self.assertRaises(vs.VoiceError):
                REAL_BRAIN("maya", "שלום", "client:28", 28)                                   # asked again on every turn
        finally:
            vs.set_client_brain(saved)
        with voice_mode.on():
            # the floor: the click's own function refuses, whatever tried
            self.assertEqual(agent_actions.decide(1, "client", 27, "approve").get("code"), "not_by_voice")
            self.assertEqual(chat_approval.fast_turn(27, "general", "מאשר", None, "he"), {})
            said = chat_approval.decide_from_chat(27, "general", "approve", None, None, "he")
            self.assertEqual(said, {"reply": voice_mode.in_writing("he")})
            self.assertIn("voice_conversation", voice_mode.for_model())
        self.assertEqual(voice_mode.for_model(), {})
        for lang in ("he", "en", "fr", "ar", "ru"):
            self.assertTrue(voice_mode.IN_WRITING[lang])
        self.assertIn("and not voice_mode.active()", _src("core", "agent_actions.py"))       # a spoken ask is never the yes
        self.assertIn("payload.update(voice_mode.for_model())", _src("agents", "support_agent.py"))

    def test_read_aloud_names_a_stored_message_and_never_sends_words(self):
        saved = vs._client_messages
        rows = [{"direction": "outbound", "content": "הדוח  מוכן.\nהוא מחכה לכם. [[go:organic_report]]"},
                {"direction": "inbound", "content": "תודה"}]
        try:
            vs._client_messages = lambda cid, persona: rows if (cid, persona) == (27, "website") else []
            wanted = vs.digest("הדוח מוכן. הוא מחכה לכם. [[go:organic_report]]")              # whitespace does not matter
            text = vs.client_message_text(27, "website", wanted)
            self.assertTrue(text.startswith("הדוח"))
            self.assertNotIn("[[go:", text)                                                  # the way there is not read aloud
            self.assertEqual(vs.client_message_text(27, "website", vs.digest("תודה")), "")   # his own message is not ours to read
            self.assertEqual(vs.client_message_text(28, "website", wanted), "")              # another client's window: nothing
            self.assertEqual(vs.client_message_text(27, "meta", wanted), "")                 # another window of his own: nothing
            self.assertEqual(vs.client_message_text(27, "website", "not-a-digest"), "")
        finally:
            vs._client_messages = saved
        page = _src("dashboard", "assets", "agent-voice.js")
        self.assertIn("body: JSON.stringify({ persona: persona, digest: d, ahead: !!ahead })", page)
        self.assertNotIn("text:", page.split("function ask(")[1].split("function canStream")[0])   # never the words
        self.assertIn("post('/start', { persona: opts.persona })", page)
        for word in ("client_id", "agentId", "agent:"):
            self.assertNotIn(word, page)

    def test_itzik_opens_only_when_set_up(self):
        self.store[voice_agents.STORE] = {}
        with self.assertRaises(vs.VoiceError) as e:
            self._open()
        self.assertEqual(e.exception.code, "ERR_VOICE_NOT_SET_UP")
        os.environ[voice_agents.KEY_ENV] = ""
        with self.assertRaises(vs.VoiceError) as e:
            self._open()
        self.assertEqual(e.exception.code, "ERR_VOICE_NOT_CONFIGURED")

    def test_the_first_line_is_on_the_record_and_the_daily_valve_closes(self):
        self._open()
        self.assertEqual(self.notes, [voice_agents.AGENTS["itzik"]["first_message"]])
        self._patch(voice_meter, "minutes_today", lambda owner: 60.0)
        with self.assertRaises(vs.VoiceError) as e:
            self._open()
        self.assertEqual(e.exception.code, "ERR_VOICE_DAILY_CAP")

    def test_the_routes(self):
        api = _src("core", "api_server.py")
        for route in ('"/api/admin/operator/voice/start"', '"/api/admin/operator/voice/end"', '"/api/admin/operator/speak"',
                      '"/api/admin/operator/voice/report"'):
            body = api.split(f"@app.post({route})" if "report" not in route else f"@app.get({route})", 1)[1].split("\n@app.", 1)[0]
            self.assertIn("_operator_admin(request)", body, route)
        self.assertIn('voice_session.start("itzik", who)', api)                               # the agent is the server's, never the page's
        llm = api.split("def _voice_llm(", 1)[1].split("\n@app.", 1)[0]
        self.assertIn("voice_session.authorize(request.headers.get(voice_session.HEADER", llm)
        self.assertNotIn("cookies", llm)
        speak = api.split('@app.post("/api/admin/operator/speak")', 1)[1].split("\n@app.", 1)[0]
        self.assertIn("operator_agent.message_text(req.message_id)", speak)                   # an id, never text from the page
        self.assertLess(api.index('"/api/voice/llm/v1/chat/completions"'), api.rindex("app.mount("))


class OneBrain(Base):
    def test_what_is_spoken_is_our_text_word_for_word(self):
        started = self._open()
        stream = self._call(started, "מה המצב?")
        self.assertEqual(self.asked, [("itzik", "מה המצב?", "admin-1", None)])
        self.assertEqual(self._said(stream), self.reply["reply"])
        self.assertEqual(stream[-1], "data: [DONE]\n\n")
        self.assertEqual(json.loads(stream[-2][6:])["choices"][0]["finish_reason"], "stop")
        again = self._call(started, "מה המצב?")                                             # the vendor asks the same turn again
        self.assertEqual(self._said(again), self.reply["reply"])
        self.assertEqual(len(self.asked), 1)                                                 # never a second run
        self._call(started, "ומה עם ההתראות?", history=["מה המצב?"])
        self.assertEqual(len(self.asked), 2)

    def test_one_call_is_one_conversation_a_dropped_line_never_greets_again(self):
        # the vendor's agent has NO greeting of its own; the page hands it one on the call's first connection only
        self.assertEqual(voice_agents.config("yoav")["conversation_config"]["agent"]["first_message"], "")
        self.assertTrue(voice_agents.config("yoav")["platform_settings"]["overrides"]["conversation_config_override"]["agent"]["first_message"])
        started = self._open()
        self.assertNotIn("greeting", started)                    # set up the old way: it greets by itself, so no reconnection
        with self.assertRaises(vs.VoiceError):
            vs.resume(started["session"], "admin-1", "closed")
        self.store[voice_agents.STORE] = {"itzik": {"agent_id": "agent_1", "greets_by_page": True}}
        self._patch(voice_agents, "open_for", lambda agent, client_id=None: True)
        started = self._open()
        self.assertEqual(started["greeting"], voice_agents.AGENTS["itzik"]["first_message"])
        self.assertEqual(self._said(self._call(started, "מה המצב?")), self.reply["reply"])
        notes = list(self.notes)
        again = vs.resume(started["session"], "admin-1", "closed")
        self.assertEqual(again["session"], started["session"])   # the SAME conversation, the same record
        self.assertNotIn("greeting", again)
        self.assertNotIn("first_message", again)
        self.assertEqual(self.notes, notes)                      # nothing was said or written for the reconnection
        # the new line counts its turns from one again: the same words at the same count are a NEW turn, answered anew
        self.assertEqual(self._said(self._call({"token": again["token"]}, "מה המצב?")), self.reply["reply"])
        self.assertEqual(len(self.asked), 2)
        with self.assertRaises(vs.VoiceError):
            vs.resume(started["session"], "someone-else", "closed")
        page = _src("dashboard", "assets", "agent-voice.js")
        self.assertIn("post('/resume'", page)
        self.assertIn("if (greeting) {", page)
        self.assertIn("await connect(session, d, '')", page)     # a reconnection carries no greeting
        client = _src("dashboard", "client", "index.html")
        call = client.split("async function toggleVoiceCall(")[1].split("\n}")[0]
        self.assertNotIn("loadWindowHistory", call)              # nothing reloads the window, per turn or at the end

    def test_he_says_he_is_looking_into_it_and_comes_back_and_speaks(self):
        self._patch(vs, "WAIT_SECONDS", 0.15)
        self._patch(vs, "KEEPALIVE_SECONDS", 0.03)
        release = []

        def slow():
            while not release:
                time.sleep(0.01)
            return {"reply": "מצאתי: שלושה לידים השבוע."}
        self.reply = slow
        started = self._open()
        self.assertIn(self._said(self._call(started, "תבדוק כמה לידים נכנסו")), vs.LOOKING)
        self.assertEqual(vs.pending(started["session"], "admin-1"), {"state": "working"})
        self.assertEqual(self._said(self._call(started, vs.READY, history=["תבדוק כמה לידים נכנסו"])), "")
        release.append(1)
        self._idle(started)
        self.assertEqual(vs.pending(started["session"], "admin-1"), {"state": "ready"})
        # the page's nudge is not a turn: nothing is asked of the agent, and what he owed is SPOKEN
        self.assertEqual(self._said(self._call(started, vs.READY, history=["תבדוק כמה לידים נכנסו", "x"])), "מצאתי: שלושה לידים השבוע.")
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(vs.pending(started["session"], "admin-1"), {"state": "none"})
        self.assertNotIn("תופיע בצ'אט", " ".join(vs.LOOKING))     # in a call he speaks the answer; he does not send the client to read it

    def test_a_spoken_turn_does_not_wait_for_more_messages(self):
        src = _src("core", "chat_turns.py")
        self.assertIn("if chat_route.small_talk(self.own_text) or voice_mode.active():", src)

    def test_the_gap_is_the_pages_stopwatch_and_is_never_invented(self):
        started = self._open()
        self.assertEqual(vs.note_gaps(started["session"], "admin-1", [1200, "x", -5, 900]), 2)
        vs.end(started["session"], "admin-1")
        self.assertIn('"gap": _gap(convs)', _src("core", "voice_meter.py"))
        gap = voice_meter._gap(voice_meter._read()["conversations"])     # an instant test call has no length of its own
        self.assertEqual((gap["timed_turns"], gap["median_seconds"]), (2, 1.05))
        self.assertIsNone(gap["slowest_tenth_seconds"])          # fewer than ten turns: not stated
        self.assertIsNone(voice_meter._gap([])["median_seconds"])

    def test_a_card_waits_in_the_chat(self):
        self.reply = {"reply": "מצאתי את הבעיה.", "cards": [{"type": "action"}]}
        self.assertEqual(self._said(self._call(self._open(), "תבדוק את האתר")), "מצאתי את הבעיה. " + vs.CARD_IN_CHAT)

    def test_only_what_can_be_said_is_removed_and_a_long_answer_is_cut_at_a_sentence(self):
        self.assertEqual(vs.spoken("**שלום** `x` ראה https://a.example/b\n- אחד\n- שניים"), "שלום x ראה אחד שניים")
        long = " ".join(f"משפט מספר {i} נגמר כאן." for i in range(400))
        said = vs.spoken(long)
        self.assertTrue(said.endswith(vs.REST_IN_CHAT))
        self.assertTrue(long.startswith(said[:-len(vs.REST_IN_CHAT)].strip()))               # a prefix of his own words
        self.assertLessEqual(len(said), vs.SPOKEN_MAX_CHARS + len(vs.REST_IN_CHAT) + 1)

    def test_nothing_heard_and_time_up_never_reach_the_brain(self):
        started = self._open()
        self.assertEqual(self._said(self._call(started, "  ")), "")                          # no words = no turn = no reply
        row = self.store[vs.PREFIX + started["session"]]
        row["started"] = time.time() - vs.MAX_SESSION_SECONDS - 5
        self.assertEqual(self._said(self._call(started, "עוד שאלה")), vs.TIME_IS_UP)
        self.assertEqual(self.asked, [])
        self.assertIn(vs.TIME_IS_UP, self.notes)                                             # a fixed line we spoke is stored

    def test_a_slow_brain_gets_the_fixed_line_and_keeps_working(self):
        self._patch(vs, "WAIT_SECONDS", 0.15)
        self._patch(vs, "KEEPALIVE_SECONDS", 0.03)
        release = []

        def slow():
            while not release:
                time.sleep(0.01)
            return {"reply": "סיימתי."}
        self.reply = slow
        started = self._open()
        stream = self._call(started, "תבדוק את כל הלוגים")
        self.assertEqual(self._said(stream), vs.STILL_WORKING)
        self.assertTrue(any(line.startswith(": ") for line in stream))                       # kept alive, nothing spoken meanwhile
        self.assertIn(vs.STILL_WORKING, self.notes)
        self.assertEqual(self.held, [started["session"]])                                    # the work is kept moving after its call
        # a second real turn while the first is still answered JOINS THE LINE: no holding line of its own, no second run
        # yet - and NEVER an empty answer (2026-12-12): a short line of ours says it was heard
        self.assertIn(self._said(self._call(started, "נו, מה קורה?", history=["תבדוק את כל הלוגים"])), vs.ADDED)
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.notes.count(vs.STILL_WORKING), 1)                              # said once, not on every call
        release.append(1)
        self._idle(started)
        self.assertEqual(len(self.asked), 2)                                                 # answered in order, one at a time
        # ...and what nobody spoke is spoken by the next call, whatever it carried
        self.assertEqual(self._said(self._call(started, "...", history=["a", "b"])), "סיימתי. סיימתי.")
        self.assertEqual(self._said(self._call(started, "...", history=["a", "b", "c"])), "")             # nothing owed any more: silence

    def _idle(self, started):
        job, t0 = vs._job(started["session"]), time.time()
        while vs._busy(job) and time.time() - t0 < 5:
            time.sleep(0.01)

    def test_noise_is_never_a_turn(self):
        # production, client 27: the recogniser sent "..." for a breath and each one ran the agent
        started = self._open()
        for noise in ("...", "…", " . ", "?", "א"):
            self.assertFalse(vs.heard(noise), noise)
        for real in ("כן", "5", "ok", "מה המצב?"):
            self.assertTrue(vs.heard(real), real)
        # client 27, 2026-12-07: room noise got "I did not hear you" and the call never recovered. NOTHING is said.
        self.assertEqual(self._said(self._call(started, "...")), "")
        self.assertEqual(self._said(self._call(started, "…", history=["..."])), "")
        self.assertEqual(self.asked, [])
        turn = vs.inspect.getsource(vs.turn) if hasattr(vs, "inspect") else __import__("inspect").getsource(vs.turn)
        self.assertNotIn("NOT_HEARD", turn)                                                  # no path of a turn can speak it
        self.assertNotIn("NOT_HEARD", __import__("inspect").getsource(vs._drain))
        self.assertNotIn(vs.NOT_HEARD, self.notes)                                           # nothing of it is written in the chat
        self.assertEqual(self._said(self._call(started, "מה המצב?", history=["...", "…"])), vs.spoken(self.reply["reply"]))
        self.assertEqual(len(self.asked), 1)

    def test_a_call_the_vendor_dropped_keeps_its_question_and_the_answer_is_owed(self):
        # the noise made the vendor drop the call that was waiting for the answer: the question must survive it
        import threading
        gate = threading.Event()
        self._patch(vs, "_brain", lambda agent, text, who, cid: (gate.wait(5), self.asked.append(text), self.reply)[2])
        self._patch(vs, "_hold", lambda sid: None)
        started = self._open()
        self._patch(vs, "KEEPALIVE_SECONDS", 0.05)
        body = {"model": "uallak-itzik", "stream": True, "elevenlabs_extra_body": {"token": started["token"]},
                "messages": [{"role": "user", "content": "מה קורה עם האתר?"}]}
        sid, row, _ = vs.authorize(vs.llm_secret(), body)
        stream = vs.turn(sid, row, body)
        next(stream)                                                                         # a keep-alive: the turn is running
        stream.close()                                                                       # the vendor hung up on it
        # NOTHING is marked "he already said he is looking into it" (2026-12-12): that mark made every later call empty
        self.assertFalse(vs._job(started["session"])["late_said"])
        self.assertEqual(vs._job(started["session"])["waiters"], 0)
        time.sleep(0.05)
        self.assertEqual(vs.pending(started["session"], "admin-1")["state"], "working")      # the page is told he is at it
        gate.set()
        self._idle(started)
        self.assertEqual(self.store[vs.PREFIX + started["session"]].get("owed"), [vs.spoken(self.reply["reply"])])   # kept on the stored row
        self.assertEqual(vs.pending(started["session"], "admin-1")["state"], "ready")        # ...and the page nudges for it
        self.assertEqual(self._said(self._call(started, "...", history=["מה קורה עם האתר?"])), vs.spoken(self.reply["reply"]))
        self.assertEqual(self.asked, ["מה קורה עם האתר?"])                                    # asked once; the noise asked nothing

    def test_after_a_dropped_call_the_next_one_still_gets_words(self):
        # client 27, 2026-12-11 (conv_4401m9kjjbz3...): the vendor closed a call while he worked, and from then on
        # every call of the conversation was answered with NOTHING - the client talked for 15 s to a dead line
        import threading
        gate = threading.Event()
        self._patch(vs, "_brain", lambda agent, text, who, cid: (gate.wait(5), self.asked.append(text), self.reply)[2])
        self._patch(vs, "KEEPALIVE_SECONDS", 0.03)
        started = self._open()
        body = {"model": "uallak-itzik", "stream": True, "elevenlabs_extra_body": {"token": started["token"]},
                "messages": [{"role": "user", "content": "אתה שומע אותי טוב עכשיו?"}]}
        sid, row, _ = vs.authorize(vs.llm_secret(), body)
        stream = vs.turn(sid, row, body)
        next(stream)
        stream.close()
        self._patch(vs, "WAIT_SECONDS", 0.15)
        again = self._said(self._call(started, "אתה שומע אותי טוב עכשיו?"))                  # the vendor asks again
        self.assertEqual(again, vs.STILL_WORKING)                                            # his holding line, not silence
        longer = self._said(self._call(started, "אתה שומע אותי טוב עכשיו? לא שומע."))        # the same turn, said on
        self.assertIn(longer, vs.ADDED)
        gate.set()
        self._idle(started)
        self.assertEqual(self.asked, ["אתה שומע אותי טוב עכשיו?", "אתה שומע אותי טוב עכשיו? לא שומע."])
        # ONE answer: the shorter copy's answer is not spoken beside the longer one's
        self.assertEqual(self.store[vs.PREFIX + started["session"]].get("owed"), [vs.spoken(self.reply["reply"])])

    def test_a_greeting_or_a_thanks_is_answered_at_once_by_a_line_of_ours(self):
        # client 27: "מה שלומך אורי?" ended the call with "custom_llm generation failed" on 8 December (the words left
        # after the vendor's 4 s) AND on 11 December (an empty answer). It is answered now, with no agent turn at all.
        self._patch(vs, "GREETING_BEAT_SECONDS", 0.01)
        heard_notes = []
        self._patch(vs, "_heard_note", lambda agent, text, cid: heard_notes.append(text))
        started = self._open()
        t0 = time.time()
        first = self._said(self._call(started, "מה שלומך, אורי?"))
        self.assertIn(first, vs.QUICK["how"])
        self.assertLess(time.time() - t0, 1.0)
        self.assertEqual(self.asked, [])                                                     # the agent's turn never ran
        self.assertEqual(heard_notes, ["מה שלומך, אורי?"])                                    # what the client said is on the record
        self.assertIn(first, self.notes)                                                     # ...and what he answered
        second = self._said(self._call(started, "מה נשמע?", history=["מה שלומך, אורי?"]))
        self.assertIn(second, vs.QUICK["how"])
        self.assertNotEqual(second, first)                                                   # never the same line twice running
        self.assertIn(self._said(self._call(started, "תודה רבה אורי", history=["a", "b"])), vs.QUICK["thanks"])
        self.assertTrue(self._said(self._call(started, "בוקר טוב", history=["a", "b", "c"])).startswith("בוקר טוב. "))
        self.assertIn(self._said(self._call(started, "להתראות", history=["a", "b", "c", "d"])), vs.QUICK["bye"])
        self.assertEqual(self.asked, [])
        turns = self.store[vs.PREFIX + started["session"]]["turns"]
        self.assertEqual([bool(t.get("quick")) for t in turns], [True] * 5)
        for lines in list(vs.QUICK.values()) + [vs.ADDED, vs.STILL_ON_IT]:
            for line in lines:
                self.assertEqual(vs.no_counter_question(line), line)                         # never a question back
                self.assertNotIn("?", line)
        # small talk in another language has no line of ours: the agent's own turn, and still words
        self.assertEqual(self._said(self._call(started, "thanks", history=list("abcde"))), vs.spoken(self.reply["reply"]))
        self.assertEqual([a[1] for a in self.asked], ["thanks"])

    def test_the_words_leave_before_anything_is_stored(self):
        # the vendor measured 3.4 s to our first byte on a holding line planned for 2: the storing ran first
        order = []
        started = self._open()
        self._patch(vs, "_brain_note", lambda agent, line, who, cid: order.append("stored"))
        real_record = vs._record_turn
        self._patch(vs, "_record_turn", lambda *a, **k: (order.append("recorded"), real_record(*a, **k))[1])
        body = {"model": "uallak-itzik", "stream": True, "elevenlabs_extra_body": {"token": started["token"]},
                "messages": [{"role": "user", "content": "תודה"}]}
        sid, row, _ = vs.authorize(vs.llm_secret(), body)
        stream = vs.turn(sid, row, body)
        first = next(stream)
        self.assertIn(self._said([first]), vs.QUICK["thanks"])
        self.assertEqual(order, [])                                                          # the words are out; nothing stored yet
        list(stream)
        self.assertEqual(order, ["stored", "recorded"])
        # a line nobody was handed is not stored, and does not count as said
        order.clear()
        body["messages"].append({"role": "user", "content": "תודה רבה"})
        sid, row, _ = vs.authorize(vs.llm_secret(), body)
        stream = vs.turn(sid, row, body)
        stream.close()
        self.assertEqual(order, [])

    def test_what_our_endpoint_returned_is_written_down_for_every_call(self):
        # the owner, 2026-12-12: status, bytes, empty or not, keyed to the vendor's conversation id
        self._patch(vs, "GREETING_BEAT_SECONDS", 0.01)
        started = self._open()
        conv = "conv_4401m9kjggfpe56t3a03fw9vzv5t"
        self.assertTrue(vs.note_conversation_id(started["session"], "admin-1", conv))        # the page's report
        self.assertFalse(vs.note_conversation_id(started["session"], "admin-1", conv))
        with self.assertRaises(vs.VoiceError):
            vs.note_conversation_id(started["session"], "someone-else", conv)

        def call(text, system="x"):
            body = {"model": "uallak-itzik", "stream": True, "elevenlabs_extra_body": {"token": started["token"]},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}]}
            sid, row, _ = vs.authorize(vs.llm_secret(), body)
            return list(vs.answered(sid, row, body))
        said = self._said(call("מה שלומך?"))
        self.assertTrue(said)
        self.assertEqual(self._said(call("...")), "")
        call("מה המצב?", system="... Conversation reference: conv_9201m9kjk904e5e85strt1bsyfcm")
        log = self.store[vs.PREFIX + started["session"]]["llm"]
        self.assertEqual([e["conv"] for e in log], [conv, conv, "conv_9201m9kjk904e5e85strt1bsyfcm"])   # the request's own id wins
        first, noise, real = log
        self.assertEqual((first["status"], first["empty"], first["kind"], first["ended"]), (200, "no", "quick", "done"))
        self.assertEqual(first["spoken_chars"], len(said))
        self.assertGreater(first["bytes"], first["spoken_chars"])
        self.assertIsInstance(first["first_byte_ms"], int)
        self.assertEqual((noise["empty"], noise["heard_chars"]), ("yes", 0))
        self.assertIn("no words", noise["why"])
        self.assertEqual((real["empty"], real["kind"]), ("no", "answer"))
        self.assertNotIn("מה", json.dumps(log, ensure_ascii=False))                           # never a word that was said
        # a call the vendor closed before the end says so
        body = {"model": "uallak-itzik", "stream": True, "elevenlabs_extra_body": {"token": started["token"]},
                "messages": [{"role": "user", "content": "תודה"}, {"role": "user", "content": "תודה רבה"}]}
        sid, row, _ = vs.authorize(vs.llm_secret(), body)
        stream = vs.answered(sid, row, body)
        next(stream)
        stream.close()
        self.assertEqual(self.store[vs.PREFIX + started["session"]]["llm"][-1]["ended"], "cancelled")
        # a call we refused is kept too, with the session its token names
        from core import work_requests
        kept = {}
        self._patch(work_requests, "_read", lambda key: kept.get(key))
        self._patch(work_requests, "_write", lambda key, value: kept.__setitem__(key, value))
        entry = vs.refused("ERR_VOICE_EXPIRED", body)
        self.assertEqual((entry["status"], entry["code"], entry["session"]), (401, "ERR_VOICE_EXPIRED", started["session"]))
        self.assertEqual(vs.refusals(), [entry])
        src = _src("core", "api_server.py")
        self.assertIn("voice_session.answered(sid, row, body, arrived)", src)
        self.assertIn("voice_session.refused(e.code, body)", src)
        from core import voice_trace
        out = voice_trace.breakdown(self.store[vs.PREFIX + started["session"]])
        self.assertEqual(len(out["endpoint_log"]), 4)
        self.assertEqual(out["vendor_conversations"], [conv, "conv_9201m9kjk904e5e85strt1bsyfcm"])

    def test_the_vendor_asks_once_per_turn_and_waits_for_our_first_words(self):
        turn = voice_agents.config("uri")["conversation_config"]["turn"]
        self.assertIs(turn["speculative_turn"], False)                                       # found ON at the vendor; never sent by us
        self.assertEqual(turn["turn_timeout"], vs.TURN_TIMEOUT_SECONDS)                      # when a SILENT client is prompted - not end of speech
        prompt = voice_agents.config("uri")["conversation_config"]["agent"]["prompt"]
        self.assertEqual(prompt["cascade_timeout_seconds"], 15)
        self.assertLess(vs.FIRST_WORDS_SECONDS, 4)                                           # the limit the vendor held on 2026-12-11
        self.assertIn("{{system__conversation_id}}", prompt["prompt"])

    def test_the_greeting_is_said_once_a_call_whatever_the_agent_answers(self):
        first = voice_agents.AGENTS["uri"]["first_message"]
        self.assertEqual(vs.no_second_greeting(first, "uri"), "")
        self.assertEqual(vs.no_second_greeting("היי, אני אורי. בדקתי, האתר עלה מקום.", "uri"), "בדקתי, האתר עלה מקום.")
        self.assertEqual(vs.no_second_greeting("בדקתי, האתר עלה מקום.", "uri"), "בדקתי, האתר עלה מקום.")
        started = self._open()
        self.reply = {"reply": voice_agents.AGENTS["itzik"]["first_message"]}                # the agent "answers" with his greeting
        self.assertEqual(self._said(self._call(started, "מה?")), "")                         # it is not spoken
        self.reply = {"reply": ""}
        self.assertEqual(self._said(self._call(started, "ומה עכשיו?", history=["מה?"])), vs.TROUBLE)   # his side failed: said so, never "I did not hear"
        # the vendor's side: the stored agent is READ BACK, and a line is reconnected only when it holds no greeting
        from core import elevenlabs_service
        for held, said, ok in (({"conversation_config": {"agent": {"first_message": ""}, "turn": {"soft_timeout_config": {"timeout_seconds": -1}}}}, {"greeting": "empty", "own_filler": "off"}, True),
                               ({"conversation_config": {"agent": {"first_message": "hi"}, "turn": {"soft_timeout_config": {"timeout_seconds": 2.0}}}}, {"greeting": "present", "own_filler": "on"}, False),
                               ({}, {"greeting": "not_read", "own_filler": "not_read"}, False)):
            self._patch(elevenlabs_service, "get_agent", lambda key, agent_id, held=held: held)
            self.assertEqual(voice_agents.stored_settings("k", "a"), said)
        self.assertIn('"greets_by_page": kept.get("greeting") == "empty"', _src("core", "voice_agents.py"))
        self.assertIn("Never greet again, never introduce yourself", _src("core", "voice_mode.py"))
        page = _src("dashboard", "assets", "agent-voice.js")
        self.assertIn("conv.setVolume({ volume: 0 })", page)                                 # a reconnected line starts silent
        self.assertIn("same(m.message, session.greeting)", page)

    def test_every_part_of_a_turns_wait_is_timed_and_laid_out(self):
        # 5.24 s in the report, over a minute on the line: the stopwatch stopped at the HOLDING line. Now the whole path.
        from core import voice_trace
        t = 1000.0
        row = {"agent": "uri", "started_at": "x", "seconds": 90, "legs": [{"at": 40.0, "why": "closed"}],
               "marks": [{"t": 999500, "e": "user", "n": 20}, {"t": 1006300, "e": "agent", "n": 30}, {"t": 1006500, "e": "speaking"},
                         {"t": 1071200, "e": "agent", "n": 80}, {"t": 1071900, "e": "speaking"}],
               "turns": [{"k": "0:1:a", "late": True, "fixed": True, "own_words": False, "own_why": "not_arrived", "in": t, "at": t + 6.2, "spoken": "x"},
                         {"k": "0:2:b", "spoken": "the answer", "in": t + 70, "at": t + 71, "came_back": True, "nudge": True},
                         {"k": "0:3:c", "noise": True, "spoken": ""}],
               "traces": [{"k": "0:1:a", "in": t, "queued_ms": 100, "brain_ms": 64000, "ready": t + 64.1, "heard_chars": 20, "owed": True,
                           "inside": {"total_ms": 64000, "route": "work", "route_model": "opus", "stages": {"context": 41000, "model": 22000, "guard": 300},
                                      "calls": [{"model": "opus", "ms": 22000, "in": 9000, "out": 400, "kind": "json"}],
                                      "reads": [{"name": "state.google_campaigns", "ms": 40500}, {"name": "knowledge", "ms": 900}]}}]}
        call = voice_trace.breakdown(row)
        self.assertEqual((call["real_turns"], call["wordless_turns_given_no_reply"], call["reconnections"]), (1, 1, [{"at_s": 40.0, "why": "closed"}]))
        turn = call["turns"][0]
        self.assertEqual(turn["parts_seconds"]["the_agents_turn_s"], 64.0)
        self.assertEqual(turn["parts_seconds"]["answer_ready_to_handed_to_the_line_s"], 6.9)          # it waited for the page's nudge
        self.assertEqual(turn["inside_the_agents_turn"]["data_reads_side_by_side"][0], {"name": "state.google_campaigns", "seconds": 40.5})
        self.assertEqual(turn["inside_the_agents_turn"]["model_calls"][0]["seconds"], 22.0)
        self.assertEqual(turn["said_he_is_looking_into_it"], {"after_s": 6.2, "in_his_own_words": False, "why_not": "not_arrived"})
        self.assertEqual(turn["the_answer"]["seconds_from_the_clients_words_on_the_page_to_speech"], 72.4)   # the minute, not 5 seconds
        self.assertEqual(turn["most_of_the_wait"], {"part": "agent: context", "seconds": 41.0})
        # an answer that was ready and never spoken is SAID, not hidden
        lost = voice_trace.breakdown({"turns": [], "traces": [{"k": "0:1:a", "in": t, "ready": t + 30, "brain_ms": 30000, "owed": True}]})
        self.assertFalse(lost["turns"][0]["the_answer"]["spoken"])
        self.assertIn("NOBODY SPOKE IT", lost["turns"][0]["the_answer"]["what_happened"])
        # the turn itself records it: line, brain, what was inside
        self._patch(vs, "_brain", lambda agent, text, who, cid: {**self.reply, "timing": {"total_ms": 5, "stages": {"stages": {"model": 4}, "calls": [], "reads": [{"name": "r", "ms": 3}], "flags": {"route": "read"}}}})
        started = self._open()
        self._call(started, "מה המצב?")
        stored = self.store[vs.PREFIX + started["session"]]["turns"][-1]
        self.assertEqual(stored["traces"][0]["inside"]["reads"], [{"name": "r", "ms": 3}])
        self.assertEqual(stored["traces"][0]["inside"]["route"], "read")
        self.assertIn("at", stored)
        # every data read inside a chat turn is named and timed (measurement only)
        from core import chat_timing, parallel
        token = chat_timing.start(1, "general")
        parallel.gather({"fast": lambda: 1, "broken": lambda: 1 / 0})
        timed = chat_timing.finish(token)["stages"]["reads"]
        self.assertEqual(sorted((r["name"], bool(r.get("failed"))) for r in timed), [("broken", True), ("fast", False)])
        self.assertIn('chat_timing.note_read("state." + name', _src("core", "client_state.py"))
        # the page's marks: event names and numbers only
        self.assertEqual(vs.note_marks(started["session"], "admin-1", [{"t": 5, "e": "user", "n": 3, "text": "secret"}, {"t": 6, "e": "bad"}, "x"]), 1)
        self.assertEqual(self.store[vs.PREFIX + started["session"]]["marks"], [{"t": 5, "e": "user", "n": 3}])
        server = _src("core", "api_server.py")
        self.assertIn('@app.get("/api/admin/voice/trace", dependencies=[Depends(_require_admin_key)])', server)
        script = _src("scripts", "voice_trace.sh")
        self.assertIn("load_admin_key", script)
        self.assertNotIn("\r", script)

    def test_the_call_shows_three_states_and_keeps_asking_for_an_owed_answer(self):
        page, client = _src("dashboard", "assets", "agent-voice.js"), _src("dashboard", "client", "index.html")
        self.assertIn("session.speaking ? 'speaking' : (session.waiting ? 'thinking' : 'listening')", page)
        self.assertIn("if (user && !wordy(m.message)) return;", page)                        # a noise is not shown and starts no wait
        # he said he would check and went silent: the page stopped asking the moment the server said "nothing owed"
        self.assertNotIn("session.askAt = d.state === 'working' ? Date.now() + ASK_EVERY_MS : 0;", page)
        # ...and on the client's own turn too, slowly: an answer that became ready with nobody on the line is asked for
        self.assertIn("session.askAt = Date.now() + (session.waiting ? ASK_EVERY_MS : IDLE_ASK_MS);", page)
        self.assertIn("conversation_id: vendorId", page)                                     # what the endpoint's log is keyed to
        self.assertIn("if (session.speaking && !speaking) session.askAt = Date.now();", page)   # asked the moment he stops speaking
        for key in ("vc_listening", "vc_thinking", "vc_thinking_long", "vc_thinking_quiet", "vc_offline", "vc_speaking", "vc_seconds"):
            row = client.split("  " + key + ": {", 1)[1].split("\n", 1)[0]
            for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, row, (key, lang))
        for rule in (".vc-state.vc-listening", ".vc-state.vc-thinking", ".vc-state.vc-speaking", "@keyframes vcThink"):
            self.assertIn(rule, client)
        self.assertIn("note._tick = setInterval(paint, 1000)", client)                        # thinking never sits still
        self.assertIn("prefers-reduced-motion: reduce) { .vc-state .vc-mark i { animation: none", client)

    def test_noise_while_a_turn_is_answered_waits_for_that_answer(self):
        import threading
        self._patch(vs, "KEEPALIVE_SECONDS", 0.03)
        release = []

        def slow():
            while not release:
                time.sleep(0.01)
            return {"reply": "הכול תקין."}
        self.reply = slow
        started = self._open()
        first = []
        t = threading.Thread(target=lambda: first.extend(self._call(started, "מה המצב?")))
        t.start()
        while not self.asked:
            time.sleep(0.01)
        threading.Timer(0.15, lambda: release.append(1)).start()
        second = self._call(started, "...", history=["מה המצב?"])                            # arrives 4 seconds in, in production
        t.join(5)
        said = sorted([self._said(first), self._said(second)])
        self.assertEqual(said, ["", "הכול תקין."])                                           # the real answer, spoken exactly once
        self.assertEqual(len(self.asked), 1)
        self.assertNotIn(vs.STILL_WORKING, self.notes)                                       # no holding line at all
        self.assertFalse(hasattr(vs, "STILL_ON_PREVIOUS"))

    def test_an_answer_whose_call_was_hung_up_on_is_spoken_by_the_next_call(self):
        self._patch(vs, "KEEPALIVE_SECONDS", 0.02)
        release = []

        def slow():
            while not release:
                time.sleep(0.01)
            return {"reply": "יש 3 התראות פתוחות."}
        self.reply = slow
        started = self._open()
        body = {"model": "m", "elevenlabs_extra_body": {"token": started["token"]}, "messages": [{"role": "user", "content": "כמה התראות יש?"}]}
        sid, row, _ = vs.authorize(vs.llm_secret(), body)
        stream = vs.turn(sid, row, body)
        self.assertTrue(next(stream).startswith(": "))
        stream.close()                                                                       # the vendor dropped the call
        self.assertEqual(self.held, [sid])
        release.append(1)
        self._idle(started)
        self.assertEqual(self._said(self._call(started, "...", history=["כמה התראות יש?"])), "יש 3 התראות פתוחות.")
        self.assertEqual(len(self.asked), 1)

    def test_the_vendors_agent_has_no_model_and_no_tools_of_its_own(self):
        body = voice_agents.config("itzik")
        prompt = body["conversation_config"]["agent"]["prompt"]
        self.assertEqual(prompt["llm"], "custom-llm")
        self.assertEqual(prompt["tool_ids"], [])
        self.assertTrue(prompt["custom_llm"]["url"].endswith(voice_agents.LLM_PATH))
        self.assertEqual(prompt["custom_llm"]["request_headers"], {vs.HEADER: vs.llm_secret()})
        self.assertEqual(body["conversation_config"]["agent"]["language"], "he")
        self.assertEqual(body["conversation_config"]["tts"]["voice_id"], "gO1BelrHumqvhEQhR5eo")
        # ONE layer owns "I am looking into it": ours. The vendor's own filler is off, and holds no line to say.
        self.assertEqual(body["conversation_config"]["turn"]["soft_timeout_config"], {"timeout_seconds": -1, "use_llm_generated_message": False})
        self.assertFalse(hasattr(voice_agents, "BRIDGE"))
        self.assertGreater(vs.HOLD_AT_SECONDS, 0)
        self.assertTrue(body["platform_settings"]["auth"]["enable_auth"])
        self.assertTrue(body["platform_settings"]["overrides"]["custom_llm_extra_body"])
        self.assertFalse(body["platform_settings"]["privacy"]["record_voice"])
        self.assertNotIn(vs.llm_secret(), json.dumps(voice_agents.redacted(body)))
        self.assertEqual({a: s["voice_id"] for a, s in voice_agents.AGENTS.items()}, {
            "itzik": "gO1BelrHumqvhEQhR5eo", "johnny": "rnJHph3Xoi3TM0HQ6D3C", "nissim": "3127MrgX9FYDd2e8R2aa",
            "elinor": "Dedwlgg5dKEIOUaCKC3l", "uri": "TjmbECNKhs6TWi6qkDNQ", "yoav": "FKpFOSrbMaCTBKeQXMGM",
            "maya": "D8QJ2omN9dwWjqKcr2tO", "lior": "viKUfvi5zuqFykR2CBa8"})
        self.assertEqual([a for a, s in voice_agents.AGENTS.items() if s["audience"] == "owner"], ["itzik"])
        self.assertEqual({s["audience"] for a, s in voice_agents.AGENTS.items() if a != "itzik"}, {"client"})
        for agent in voice_agents.AGENTS:                                                    # ONE template: same shape for all eight
            one = voice_agents.config(agent)
            self.assertEqual(one["conversation_config"]["agent"]["prompt"]["tool_ids"], [])
            self.assertEqual(one["conversation_config"]["agent"]["prompt"]["llm"], "custom-llm")
            self.assertFalse(one["platform_settings"]["privacy"]["record_voice"])


class VoiceApprovesNothing(unittest.TestCase):
    def test_a_spoken_turn_can_change_nothing(self):
        op = _src("core", "operator_agent.py")
        ask = op.split("\ndef ask(", 1)[1].split("\ndef _ask(", 1)[0]
        self.assertIn('return _ask(message, who, "", voice=True)', ask)                       # never continues a paused task
        body = op.split("\ndef _ask(", 1)[1].split("\ndef metrics(", 1)[0]
        self.assertIn("if draft and not voice and drafts.CANCEL_RX.match(message):", body)
        self.assertIn("if not voice and drafts.submittable(draft) and (", body)
        self.assertIn('if voice and kind == "write":', body)
        self.assertIn('kind, reason = "read", reason +', body)
        tools = op.split("\ndef tools_for(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('if kind == "read":\n        return [t for t in TOOLS if t["name"] not in CHANGE_TOOLS]', tools)
        self.assertIn('CHANGE_TOOLS = ("propose_code_change", "change_draft", "run_reaper", "close_change")', op)
        self.assertIn("VOICE APPROVES NOTHING", op.split('VOICE_NOTE = """', 1)[1].split('"""', 1)[0])
        store = op.split("\ndef _store(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('meta = {**(meta or {}), "voice": True}', store)                        # one record, marked
        self.assertIn("return operator_agent.ask(text, who, voice=True)", _src("core", "voice_session.py"))

    def test_the_page_carries_and_never_names(self):
        js = _src("dashboard", "assets", "itzik-chat.js")
        voice = js.split("// ─── A real conversation", 1)[1].split("// Admin-only:", 1)[0]
        self.assertIn("const d = await post('/voice/start', {});", voice)                    # nothing is sent to mint a session
        self.assertIn("signedUrl: d.signed_url, connectionType: 'websocket', customLlmExtraBody: { token: d.token }", voice)
        for word in ("client_id", "agentId", "agent:"):
            self.assertNotIn(word, voice)
        self.assertIn("parts.log.textContent = ''; lastDay = ''; await loadHistory();", voice)             # the record is the server's
        speak = js.split("// ─── Read aloud", 1)[1].split("// ─── A real conversation", 1)[0]
        self.assertIn("body: JSON.stringify({ message_id: id })", speak)
        self.assertTrue(os.path.exists(os.path.join(ROOT, "dashboard", "assets", "vendor", "voice-sdk.iife.js")))
        self.assertNotIn("cdn.", js)                                                          # served by us

    def test_the_client_page_draws_nothing_until_the_server_says_open(self):
        client = _src("dashboard", "client", "index.html")
        block = client.split("// ─── Voice with the agents", 1)[1].split("function minimizeWindow", 1)[0]
        self.assertIn("let AGENT_VOICE = false;", block)
        self.assertIn("if (!(d && d.success && d.data && d.data.open)) return;", block)      # closed: not even the script
        self.assertLess(block.index("d.data.open)) return;"), block.index("/assets/agent-voice.js"))
        for fn in ("function addVoiceCall(id, area) {\n  // Talking to the agent lives at the BOTTOM, beside the box: file, dictation, voice call, send\n  if (!AGENT_VOICE", "function addReadAloud(msg) {\n  if (!AGENT_VOICE"):
            self.assertIn(fn, block)
        for word in ("voice-sdk", "/api/voice/", "client_id", "signed_url"):
            self.assertNotIn(word, client)                                                   # the page never mints or names anything
        api = _src("core", "api_server.py")
        self.assertIn("opened = _admin_view_client(request) is None and voice_agents.open_for_client(client_id)", api)


class Metered(Base):
    def test_a_conversation_is_measured_twice_and_charged_once(self):
        started = self._open()
        self._call(started, "מה המצב?")
        self.store[vs.PREFIX + started["session"]]["started"] = time.time() - 120
        out = vs.end(started["session"], "admin-1", "conv_1")
        self.assertAlmostEqual(out["seconds"], 120, delta=3)
        self.assertEqual(self.costs, [])                                                     # the vendor's record is not closed yet
        self._patch(elevenlabs_service, "conversation_details", lambda key, cid: {
            "status": "done", "metadata": {"call_duration_secs": 118, "cost": 590}})
        self.settings[voice_meter.RATE_SETTING] = 0.0002
        report = voice_meter.report()
        self.assertEqual(len(self.costs), 1)
        category, client_id, usd, details = self.costs[0]
        self.assertEqual((category, client_id, details["credits"], details["vendor_seconds"]), ("voice_conversation", None, 590, 118))
        self.assertAlmostEqual(usd, 0.118)
        self.assertEqual(report["conversation"]["credits_per_minute"], 300.0)
        self.assertEqual(report["conversation"]["usd_per_minute_from_typed_rate"], 0.06)
        self.assertIsNone(report["conversation"]["usd_per_minute_vendor_figure"])            # their record gave no money figure
        self.assertEqual(report["conversation"]["turns"], 1)
        voice_meter.report()
        self.assertEqual(len(self.costs), 1)                                                 # once
        vs.end(started["session"], "admin-1", "conv_1")
        self.assertEqual(len(self.store[voice_meter.LOG]["conversations"]), 1)

    def test_old_session_rows_are_removed_and_an_unreported_end_is_still_counted(self):
        from datetime import datetime, timedelta, timezone
        old = (datetime.now(timezone.utc) - timedelta(hours=vs.SESSION_KEEP_HOURS + 1)).isoformat()
        self.store[vs.PREFIX + "a" * 32] = {"agent": "itzik", "client_id": None, "who": "admin-1", "started_at": old,
                                            "turns": [{"k": "1:x", "spoken": "y", "ms": 900}], "ended_at": ""}
        self.store[vs.PREFIX + "b" * 32] = {"agent": "itzik", "client_id": None, "who": "admin-1", "started_at": old,
                                            "turns": [], "ended_at": old, "seconds": 30}
        self._patch(vs, "_old_keys", lambda before: [k for k, v in self.store.items()
                                                     if k.startswith(vs.PREFIX) and v.get("started_at", "") < before])
        self._patch(vs, "_delete", lambda key: self.store.pop(key, None))
        started = self._open()                                                 # a new conversation cleans up
        self.assertEqual([k for k in self.store if k.startswith(vs.PREFIX)], [vs.PREFIX + started["session"]])
        logged = self.store[voice_meter.LOG]["conversations"]
        self.assertEqual([(c["session"], c["seconds"]) for c in logged], [("a" * 32, float(vs.MAX_SESSION_SECONDS))])
        self.assertEqual(vs.cleanup(), 0)                                      # today's row stays

    def test_no_rate_no_money_and_nothing_measured_is_not_zero(self):
        report = voice_meter.report()
        for value in (report["conversation"]["credits_per_minute"], report["conversation"]["turn_seconds_median"],
                      report["read_aloud"]["credits_per_1000_chars_without_cache"], report["read_aloud"]["usd_per_1000_chars_with_cache"]):
            self.assertIsNone(value)

    def test_read_aloud_with_and_without_the_cache(self):
        sent = []

        def speech(key, voice_id, text, model):
            sent.append((voice_id, text, model))
            return b"mp3", float(len(text))                                                  # the vendor's own charge figure
        self._patch(elevenlabs_service, "speech", speech)
        text = "א" * 500
        self.assertEqual(voice_meter.speak("itzik", text), b"mp3")
        self.assertEqual(voice_meter.speak("itzik", text), b"mp3")                           # the same words: from the cache
        voice_meter.speak("itzik", "ב" * 500)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0][0], "gO1BelrHumqvhEQhR5eo")
        self.assertEqual([c[0] for c in self.costs], ["voice_read_aloud"] * 2)               # a cached read costs nothing
        self.assertIsNone(self.costs[0][2])                                                  # no typed rate: no money invented
        read = voice_meter.report()["read_aloud"]
        self.assertEqual((read["requests"], read["from_cache"], read["characters_read"], read["characters_sent"]), (3, 1, 1500, 1000))
        self.assertEqual(read["credits_per_1000_chars_without_cache"], 1000.0)
        self.assertEqual(read["credits_per_1000_chars_with_cache"], 666.67)
        for closed in (28, None):
            with self.assertRaises(vs.VoiceError) as e:
                voice_meter.speak("maya", "שלום", client_id=closed)                          # another client: not before the policy
            self.assertEqual(e.exception.code, "ERR_VOICE_NOT_OPEN")
        with self.assertRaises(vs.VoiceError) as e:
            voice_meter.speak("itzik", "שלום", client_id=27)                                 # Itzik never speaks inside a client's account
        self.assertEqual(e.exception.code, "ERR_VOICE_NOT_OPEN")
        self.assertEqual(voice_meter.speak("maya", "שלום", client_id=27), b"mp3")            # the open client, in her own voice
        self.assertEqual(sent[-1][0], "D8QJ2omN9dwWjqKcr2tO")

    def test_voice_has_its_own_cost_bucket_and_settings(self):
        costs = _src("core", "cost_tracker.py")
        self.assertIn('"voice")', costs.split("METER_CATEGORIES = ", 1)[1].split("\n", 1)[0])
        self.assertIn('("voice_conversation", "voice"), ("voice_read_aloud", "voice"),', costs)
        self.assertIn('cost_category="voice"', _src("core", "voice_meter.py"))
        admin = _src("core", "admin_service.py")
        for key in ("voice_daily_minutes_cap", "voice_usd_per_credit", "voice_tts_model", "voice_agent_tts_model"):
            self.assertIn(f'"{key}":', admin)
        self.assertIn('"ELEVENLABS_AGENTS_KEY"', _src("agents", "keys_agent.py"))

    def test_the_scripts(self):
        for name in ("voice_setup.sh", "voice_report.sh", "set_elevenlabs_agents_key.sh"):
            with open(os.path.join(ROOT, "scripts", name), "rb") as f:
                raw = f.read()
            self.assertNotIn(b"\r\n", raw, name)
        for name in ("voice_setup.sh", "voice_report.sh"):
            self.assertIn("load_admin_key", _src("scripts", name))


class SpokenTurnsAreOnTheRecord(unittest.TestCase):
    """2026-12-07: a voice conversation is the SAME history as the typed chat, each turn marked with how it arrived."""

    def setUp(self):
        from agents import client_agent
        from core import voice_mode
        self.ca, self.vm, self.rows, self.no_column = client_agent, voice_mode, [], False
        outer = self

        class Table:
            def insert(self, row):
                self.row = dict(row)
                return self

            def execute(self):
                if outer.no_column and "via" in self.row:
                    raise RuntimeError("column via does not exist")
                outer.rows.append(self.row)
                return types.SimpleNamespace(data=[self.row])

        self.saved = client_agent._db
        client_agent._db = lambda: types.SimpleNamespace(table=lambda name: Table())
        self.addCleanup(lambda: setattr(client_agent, "_db", self.saved))

    def test_both_sides_of_a_spoken_turn_are_marked_and_a_typed_turn_is_written_as_before(self):
        self.ca.log_communication(27, "inbound", "sms", "typed")
        with self.vm.on():
            self.ca.log_communication(27, "inbound", "sms", "said aloud")
        self.assertEqual(self.rows[0], {"client_id": 27, "direction": "inbound", "channel": "sms", "content": "typed"})
        self.assertEqual(self.rows[1]["via"], "voice")
        self.assertEqual(sorted(self.rows[1]), ["channel", "client_id", "content", "direction", "via"])   # text only: no audio
        turn = _src("core", "api_server.py").split("def _client_chat_turn(")[1].split("\ndef ")[0]
        self.assertIn('own_row = log_communication(client_id, "inbound", channel, req.message)', turn)   # what the client said
        self.assertIn('log_communication(client_id, "outbound", channel, result["reply"])', _src("core", "api_server.py"))   # what the agent answered
        brain = _src("core", "voice_session.py")
        self.assertIn("with voice_mode.on():\n        return _client_brain(", brain)                    # the chat's own turn, as voice
        self.assertIn("with characterization_hold.passing(), voice_mode.on():", brain)                  # a fixed line we spoke

    def test_before_the_migration_a_spoken_turn_is_still_kept(self):
        self.no_column = True
        with self.vm.on():
            self.ca.log_communication(27, "inbound", "sms", "said aloud")
        self.assertEqual(self.rows, [{"client_id": 27, "direction": "inbound", "channel": "sms", "content": "said aloud"}])
        self.assertIn("add column if not exists via text", _src("migrations", "2026-12-07-spoken-turns.sql"))

    def test_the_agents_see_the_mark_and_are_told_what_it_means(self):
        agent = _src("agents", "support_agent.py")
        self.assertIn('**({"spoken": True} if r.get("via") == "voice" else {})', agent)
        self.assertIn("+ _AUTOMATION_RULE + SPOKEN_RULE +", agent)                           # the manager
        self.assertIn("+ REPLY_LANGUAGE_RULE + SPOKEN_RULE + STUDIO_RULE +", agent)          # every specialist
        rule = self.vm.SPOKEN_RULE
        for words in ("transcription", "mishearings", "do not act on it", "ask about that point naturally",
                      "never quote the odd words back"):
            self.assertIn(words, rule)
        self.assertNotIn("{", rule)                                                         # it joins .format() templates

    def test_the_morning_summary_takes_spoken_turns_like_typed_ones(self):
        rollover = _src("core", "chat_rollover.py")
        self.assertIn('**({"spoken": True} if m.get("via") == "voice" else {})', rollover)
        self.assertIn("keep what was said aloud exactly as you keep what was typed", rollover)
        candidates = rollover.split("def _candidates(")[1].split("\ndef ")[0]
        self.assertNotIn("via", candidates)                                                 # a window is a window, however it was filled

    def test_the_window_shows_an_icon_not_a_label_or_another_bubble(self):
        page = _src("dashboard", "client", "index.html")
        self.assertIn("entry.created_at || 'none', entry.via === 'voice');", page)
        mark = page.split("function markSpoken(")[1].split("\n}")[0]
        self.assertIn("icon.setAttribute('role', 'img')", mark)
        self.assertNotIn("className = `support-msg", mark)
        self.assertNotIn(".support-msg[data-spoken]", page)                                 # no styling of the bubble itself


class TheWaitBeforeTheFirstSound(Base):
    """2026-12-07: streamed, kept on the client's device, and made ahead ONLY for a client who listens."""

    def setUp(self):
        super().setUp()
        self.sent = []
        self.rows = []                                   # newest first, as the record gives them
        self._patch(vs, "_client_messages", lambda cid, persona: list(self.rows) if (cid, persona) == (27, "meta") else [])
        self._patch(voice_agents, "open_for", lambda agent, cid=None: True)

        def stream(key, voice_id, text, model, info=None):
            self.sent.append(text)
            info["charged"] = float(len(text))
            yield b"first"
            yield b"-rest"
        self._patch(elevenlabs_service, "speech_stream", stream)

    def _say(self, n):
        self.rows.insert(0, {"direction": "outbound", "content": f"message {n}"})
        return vs.digest(f"message {n}")

    def _wait(self):
        for _ in range(200):
            if not voice_meter._flights:
                return
            time.sleep(0.01)

    def test_the_answer_starts_at_the_first_piece_and_both_times_are_recorded(self):
        pieces, source = voice_meter.speak_stream("maya", "שלום לך", client_id=27)
        self.assertEqual(source, "vendor")
        self.assertEqual(b"".join(pieces), b"first-rest")
        self._wait()
        read = self.store[voice_meter.LOG]["reads"][-1]
        self.assertEqual((read["how"], read["cached"], read["credits"]), ("stream", False, 7.0))
        self.assertIsNotNone(read["first_ms"])
        self.assertGreaterEqual(read["full_ms"], read["first_ms"])
        again, source = voice_meter.speak_stream("maya", "שלום לך", client_id=27)          # the same words: not sent again
        self.assertEqual((b"".join(again), source, len(self.sent)), (b"first-rest", "cache", 1))
        self.assertEqual(len(self.costs), 1)
        wait = voice_meter.report()["read_aloud"]["wait"]
        self.assertEqual(wait["streamed_makings_timed"], 1)
        self.assertIsNone(wait["press_to_first_sound_by_source"])                           # nobody pressed: not measured, not zero

    def test_two_who_ask_at_once_are_one_making_and_one_charge(self):
        import threading
        gate = threading.Event()

        def slow(key, voice_id, text, model, info=None):
            self.sent.append(text)
            yield b"a"
            gate.wait(5)
            yield b"b"
        self._patch(elevenlabs_service, "speech_stream", slow)
        one, _ = voice_meter.speak_stream("maya", "פעם אחת", client_id=27)
        two, _ = voice_meter.speak_stream("maya", "פעם אחת", client_id=27)
        gate.set()
        self.assertEqual((b"".join(one), b"".join(two)), (b"ab", b"ab"))
        self._wait()
        self.assertEqual((len(self.sent), len(self.costs)), (1, 1))

    def test_a_refused_stream_is_asked_whole_once_and_a_refusal_of_both_is_an_error_by_name(self):
        def refused(key, voice_id, text, model, info=None):
            raise elevenlabs_service.ElevenLabsError(400, "model_cannot_stream", "speech_stream")
            yield b""                                                                        # noqa: a generator
        self._patch(elevenlabs_service, "speech_stream", refused)
        self._patch(elevenlabs_service, "speech", lambda key, voice_id, text, model: (b"whole", 3.0))
        pieces, _ = voice_meter.speak_stream("maya", "אבג", client_id=27)
        self.assertEqual(b"".join(pieces), b"whole")
        self._wait()
        self.assertEqual(self.store[voice_meter.LOG]["reads"][-1]["how"], "whole_after_refusal")
        self.assertEqual(voice_meter.report()["read_aloud"]["wait"]["streamed_makings_timed"], 0)   # not a streamed time

        def no(key, voice_id, text, model):
            raise elevenlabs_service.ElevenLabsError(401, "bad_key", "speech")
        self._patch(elevenlabs_service, "speech", no)
        before = len(self.costs)
        with self.assertRaises(vs.VoiceError) as e:
            voice_meter.speak_stream("maya", "דהו", client_id=27)
        self.assertEqual(e.exception.code, "ERR_VOICE_VENDOR")
        self.assertEqual(len(self.costs), before)                                           # nothing made, nothing charged

    def test_ahead_only_after_the_two_before_it_were_played(self):
        d1, d2, d3 = self._say(1), self._say(2), self._say(3)
        self.assertFalse(voice_meter.may_prepare(27, "meta", d3))                           # nobody listened
        self.assertTrue(voice_meter.note_played(27, "meta", d2, 900, "stream"))
        self.assertFalse(voice_meter.may_prepare(27, "meta", d3))                           # one of the two
        self.assertTrue(voice_meter.note_played(27, "meta", d1, 40, "device"))
        self.assertTrue(voice_meter.may_prepare(27, "meta", d3))                            # both: the next is made ahead
        d4 = self._say(4)
        self.assertFalse(voice_meter.may_prepare(27, "meta", d4))                           # he did not play the third
        self.assertFalse(voice_meter.may_prepare(27, "website", d3))                        # another window
        self.assertFalse(voice_meter.may_prepare(28, "meta", d3))                           # another client
        self.assertFalse(voice_meter.may_prepare(27, "meta", "0" * 64))                     # not a message of ours
        self.assertFalse(voice_meter.note_played(27, "meta", vs.digest("not ours")))        # the page cannot invent a play
        heard = voice_meter.report()["read_aloud"]["wait"]["press_to_first_sound_by_source"]
        self.assertEqual(heard["stream"], {"presses": 1, "median_seconds": 0.9, "slowest_seconds": 0.9})
        self.assertEqual(heard["device"]["median_seconds"], 0.04)

    def test_a_25_turn_characterization_nobody_plays_makes_nothing(self):
        for n in range(25):
            self.assertFalse(voice_meter.may_prepare(27, "meta", self._say(n)))
        self.assertEqual((self.sent, self.costs), ([], []))
        self.assertNotIn(voice_meter.LOG, self.store)                                       # not one read was logged

    def test_the_route_refuses_ahead_before_anything_is_made_and_streams_the_rest(self):
        server = _src("core", "api_server.py")
        route = server.split('@app.post("/api/client/voice/speak")')[1].split("\n@app.")[0]
        self.assertLess(route.index("if req.ahead and not voice_meter.may_prepare(client_id, persona, req.digest):"),
                        route.index("voice_meter.speak_stream("))
        self.assertIn("return Response(status_code=204)", route)
        self.assertIn("StreamingResponse(pieces, media_type=\"audio/mpeg\"", route)
        played = server.split('@app.post("/api/client/voice/played")')[1].split("\n@app.")[0].split("\ndef _voice_client_brain")[0]
        self.assertIn("_client_voice(request, req.persona)", played)                        # the session's client, the open gate
        self.assertNotIn("client_id:", server.split("class ClientPlayedRequest(BaseModel):")[1].split("\n\n")[0])

    def test_no_audio_is_stored_by_us_and_what_we_do_store_goes_with_the_client(self):
        from core import deletion_guard
        self.assertIn("voice_played:", deletion_guard.CLIENT_SETTING_PREFIXES)
        self.assertIn('f"voice_played:{int(i)}"', _src("core", "client_deletion.py"))
        d1 = self._say(1)
        voice_meter.note_played(27, "meta", d1, 100, "stream")
        self.assertEqual(self.store["voice_played:27"], {"meta": [d1]})                     # fingerprints only: no words, no audio
        meter = _src("core", "voice_meter.py")
        self.assertNotIn("base64", meter)

    def test_the_page_plays_from_the_first_piece_keeps_30_days_and_forgets_on_sign_out(self):
        page, client = _src("dashboard", "assets", "agent-voice.js"), _src("dashboard", "client", "index.html")
        self.assertIn("source.addSourceBuffer('audio/mpeg')", page)
        self.assertIn("KEEP_MS = 30 * 24 * 3600 * 1000", page)
        self.assertIn("var blob = await kept(persona, d);", page)                           # the device first: no request at all
        self.assertIn("audio.addEventListener('playing'", page)                             # the stopwatch stops at the first sound
        self.assertIn("ms: Math.round(performance.now() - pressed), source: from", page)
        self.assertIn("if (r.status !== 200) return null;", page)
        self.assertIn("caches.delete('uallak-voice-v1')", client.split("async function logout()")[1][:400])
        ahead = client.split("function voiceAhead(")[1].split("\n}")[0]
        self.assertIn("if (before.length < 2 || !before.every(m => m.dataset.played === '1')) return;", ahead)
        self.assertIn("if (!at && ", client.split("function appendMsg(")[1].split("\n}")[0])   # never for history that is loaded

    def test_a_notice_of_the_page_is_shown_once_and_is_not_a_message(self):
        client = _src("dashboard", "client", "index.html")
        call = client.split("async function toggleVoiceCall(")[1].split("\n}")[0]
        self.assertIn("if (err) voiceNotice(w.msgsEl, errors[err] || (err === 'ERR_VOICE_DROPPED' ? 'vc_dropped' : 'vc_failed'));", call)
        self.assertNotIn("appendMsg(w.msgsEl, uallakI18n.t(errors", call)
        notice = client.split("function voiceNotice(")[1].split("\n}")[0]
        self.assertLess(notice.index(".forEach(m => m.remove())"), notice.index("appendMsg("))   # the old copy goes first
        self.assertIn("delete m._raw;", notice)                                             # nothing to read aloud on it



class HisOwnWords(unittest.TestCase):
    """The "I am looking into it" line is the agent's own, per character and per moment - never a number of minutes."""

    def test_a_line_with_a_length_of_time_a_question_or_a_repeat_is_not_spoken(self):
        ok = "רגע, אני נכנס לנתונים של הקמפיין וחוזר אליך עם תשובה."
        self.assertTrue(vs.holding_ok(ok, []))
        for bad in ("אני בודק וחוזר אליך בעוד שתי דקות.", "Give me 2 and I am back.", "I'll be back in a minute with it.",
                    "רוצה שאבדוק את זה?", "x", "ok " * 80, "שורה\nשנייה ארוכה מספיק"):
            self.assertFalse(vs.holding_ok(bad, []), bad)
        self.assertFalse(vs.holding_ok(ok, [ok]))
        self.assertFalse(vs.holding_ok("רגע, אני נכנס לנתונים של האתר וחוזר.", [ok]))          # the same opening again

    def test_the_line_is_written_from_his_character_and_what_was_just_asked(self):
        seen = {}

        def write(agent, heard_text, said_before, client_id):
            seen.update(agent=agent, heard=heard_text, before=said_before)
            return "אני פותח את החשבון ובודק את זה לעומק, וחוזר אליך עם מה שמצאתי."
        old = vs._holding_line
        vs._holding_line = write
        try:
            hold = vs._start_holding("yoav", "כמה לידים נכנסו השבוע", {"turns": [{"late": True, "spoken": "קודם"}]}, 27)
            self.assertEqual(vs._own_words(hold)[0], "אני פותח את החשבון ובודק את זה לעומק, וחוזר אליך עם מה שמצאתי.")
            self.assertEqual((seen["agent"], seen["heard"], seen["before"]), ("yoav", "כמה לידים נכנסו השבוע", ["קודם"]))
        finally:
            vs._holding_line = old

    def test_why_his_own_words_were_not_spoken_is_kept(self):
        # the report said 5 holding lines, 0 in his own words - and nothing said why. The reason is on the turn now.
        old = vs._holding_line
        try:
            vs._holding_line = lambda *a: "חוזר אליך בעוד 5 דקות."
            self.assertTrue(vs._own_words(vs._start_holding("maya", "x", {}, 27))[1].startswith("check:names_a_time"))
            vs._holding_line = lambda *a: (_ for _ in ()).throw(RuntimeError("model down"))
            self.assertTrue(vs._own_words(vs._start_holding("maya", "x", {}, 27))[1].startswith("error:RuntimeError"))
            self.assertEqual(vs._own_words(None), ("", "never_started"))
        finally:
            vs._holding_line = old
        for line, why in (("", "empty"), ("אה", "too_short"), ("בודק?" * 3, "a_question"), ("א" * 200, "too_long")):
            self.assertEqual(vs.holding_problem(line, []), why)
        self.assertIn('"own_why": why', _src("core", "voice_session.py"))

    def test_a_line_that_fails_or_never_arrives_falls_to_the_net_and_is_never_silence(self):
        old = vs._holding_line
        try:
            vs._holding_line = lambda *a: "חוזר אליך בעוד 5 דקות."
            self.assertEqual(vs._own_words(vs._start_holding("maya", "x", {}, 27))[0], "")

            def boom(*a):
                raise RuntimeError("model down")
            vs._holding_line = boom
            self.assertEqual(vs._own_words(vs._start_holding("maya", "x", {}, 27))[0], "")
            self.assertEqual(vs._own_words(None)[0], "")
        finally:
            vs._holding_line = old
        src = open(os.path.join(ROOT, "core", "voice_session.py"), encoding="utf-8").read()
        self.assertIn("line = own or LOOKING[", src)
        self.assertIn("support_agent.PERSONAS", src)                    # the character is the agent's own definition
        self.assertIn('cost_category="voice"', src)
        self.assertIn("Never name or hint at a length of time", vs.HOLD_SYSTEM)
        for fixed in vs.LOOKING:
            self.assertTrue(vs.holding_ok(fixed, []), fixed)            # the net itself never names a time


class TheTurnNeverBlocks(Base):
    """2026-12-08, the owner's root cause: the vendor ended calls with llm_error while a turn ran its work inside."""

    def test_the_first_words_go_out_well_inside_the_vendors_limit(self):
        self.assertLessEqual(vs.WAIT_SECONDS + vs.HOLD_GRACE_SECONDS, vs.FIRST_WORDS_SECONDS)
        self.assertLess(vs.FIRST_WORDS_SECONDS, 4)                       # the nearest documented figure is 4 s
        self._patch(vs, "KEEPALIVE_SECONDS", 0.05)
        self._patch(vs, "_holding_line", lambda *a: (_ for _ in ()).throw(RuntimeError("no model in a test")))
        release = []

        def slow():
            while not release:
                time.sleep(0.01)
            return {"reply": "מצאתי: אתה במקום הראשון בשלושה ביטויים."}
        self.reply = slow
        started = self._open()
        t0 = time.time()
        said = self._said(self._call(started, "תבדוק איפה אני במקום הראשון בגוגל"))
        took = time.time() - t0
        self.assertIn(said, vs.LOOKING)
        self.assertLess(took, vs.FIRST_WORDS_SECONDS + 0.5)
        release.append(1)
        job, t1 = vs._job(started["session"]), time.time()
        while vs._busy(job) and time.time() - t1 < 5:
            time.sleep(0.01)
        # ...and the answer is spoken when it is ready, by the page's nudge
        self.assertEqual(self._said(self._call(started, vs.READY, history=["תבדוק איפה אני במקום הראשון בגוגל"])),
                         "מצאתי: אתה במקום הראשון בשלושה ביטויים.")

    def _skip_call(self, started, text, tools):
        body = {"model": "uallak-itzik", "stream": True, "elevenlabs_extra_body": {"token": started["token"]},
                "messages": [{"role": "user", "content": text}], "tools": tools}
        sid, row, _ = vs.authorize(vs.llm_secret(), body)
        return list(vs.turn(sid, row, body))

    def test_a_silent_turn_is_skipped_with_the_vendors_tool_when_offered(self):
        started = self._open()
        offered = [{"type": "function", "function": {"name": "skip_turn", "parameters": {"type": "object", "properties": {}}}}]
        stream = self._skip_call(started, "...", offered)
        data = [json.loads(line[6:]) for line in stream if line.startswith("data: {")]
        calls = [c for d in data for c in d["choices"][0]["delta"].get("tool_calls") or []]
        self.assertEqual([c["function"]["name"] for c in calls], ["skip_turn"])
        self.assertEqual(self._said(stream), "")                          # nothing is spoken
        self.assertEqual(data[-1]["choices"][0]["finish_reason"], "tool_calls")
        self.assertEqual(self.asked, [])                                  # never reached the agent
        self.assertTrue(self.store[vs.PREFIX + started["session"]]["turns"][-1].get("skipped"))
        # not offered: the empty answer, no tool call of ours
        plain = self._skip_call(started, "…", [])
        self.assertFalse(any("tool_calls" in line for line in plain))
        # a real turn is never skipped, even when the tool is offered
        self.assertEqual(self._said(self._skip_call(started, "מה המצב?", offered)), vs.spoken(self.reply["reply"]))

    def test_the_template_asks_for_the_skip_tool_and_a_set_silence_timeout(self):
        turn = voice_agents.config("itzik")["conversation_config"]
        self.assertEqual(turn["agent"]["prompt"]["built_in_tools"]["skip_turn"]["params"], {"system_tool_type": "skip_turn"})
        self.assertTrue(1 <= turn["turn"]["turn_timeout"] <= 30)

    def test_a_call_our_endpoint_killed_is_marked_paid_for_nothing(self):
        failed = voice_meter._vendor_figures({"status": "done", "metadata": {
            "cost": 505, "call_duration_secs": 69, "termination_reason": "custom_llm generation failed",
            "error": {"code": 1002, "error_type": "llm_error"}}})
        self.assertEqual(failed["failed"], "llm_error")
        self.assertEqual(failed["vendor_error"], {"code": 1002, "type": "llm_error"})
        ok = voice_meter._vendor_figures({"status": "done", "metadata": {"cost": 40, "termination_reason": "end_call tool was called."}})
        self.assertNotIn("failed", ok)
        src = _src("core", "voice_meter.py")
        self.assertIn('"failed_reason"', src)                             # on the cost row the timeline reads
        self.assertIn("failed_on_our_side", _src("scripts", "voice_report.sh"))

    def test_the_read_aloud_default_is_the_production_model(self):
        self.assertEqual(voice_meter.tts_model(), "eleven_v4_turbo")
        self.assertNotIn("eleven_v3", _src("core", "voice_meter.py"))


if __name__ == "__main__":
    unittest.main()
