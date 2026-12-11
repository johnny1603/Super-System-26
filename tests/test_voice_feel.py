"""How a voice call FEELS (the owner, 2026-12-08: "the problem is not the wait, it is the silence"; docs/VOICE.md
§How the call feels): the question is answered, not met with a question; he names it before going to work; he says
the work while it happens, only what a reader really found; the microphone is closed while he speaks; the screen shows
the client's own question; what the client adds while he works joins the same answer.

    python tests/test_voice_feel.py
"""
import os
import sys
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_voice import Base, _src  # noqa: E402
from core import voice_mode, voice_session as vs  # noqa: E402

QUESTION = "בוקר טוב, אורי. אתה יכול בבקשה להגיד לי באיזה ביטויים האתר שלי נמצא במקום הראשון?"
HOLD = {"line": "באילו ביטויים אתה בעמוד הראשון - בוא נראה, אני נכנס לנתוני החיפוש של גוגל.",
        "topic": "באילו ביטויים אתה בעמוד הראשון"}


class WhatHeSaysWhileHeWorks(unittest.TestCase):
    def test_a_line_only_for_a_question_it_answers_and_only_the_readers_own_count(self):
        self.assertEqual(voice_mode.narration_line("search_phrases", {"n": 109}, "he", QUESTION),
                         "יש פה 109 ביטויים שהאתר שלך מופיע בהם בגוגל.")
        self.assertEqual(voice_mode.narration_line("page_one", {"n": 3}, "he", QUESTION), "3 מהם בעמוד הראשון.")
        self.assertEqual(voice_mode.narration_line("page_one", {"n": 1}, "he", QUESTION), "אחד מהם כבר בעמוד הראשון.")
        self.assertEqual(voice_mode.narration_line("page_one", {"n": 0}, "he", QUESTION), "בעמוד הראשון אין עדיין אף אחד מהם.")
        # Uri reads positions on EVERY turn: asked for an article, he does not recite them
        self.assertEqual(voice_mode.narration_line("search_phrases", {"n": 109}, "he", "תכתוב לי מאמר על עוגות"), "")
        self.assertEqual(voice_mode.narration_line("search_phrases", {"n": 0}, "he", QUESTION), "")     # nothing read
        self.assertEqual(voice_mode.narration_line("unknown_key", {"n": 3}, "he", QUESTION), "")
        for key, spec in voice_mode.NARRATION.items():
            for form, table in spec["forms"].items():
                for lang in ("he", "en", "fr", "ar", "ru"):
                    self.assertIn("{n}" if form == "many" else "", table[lang], (key, form, lang))

    def test_outside_a_call_nothing_happens_and_inside_each_fact_is_said_once(self):
        voice_mode.narrate("page_one", n=3)                                          # no call: nothing, no error
        heard = []
        said = []
        with voice_mode.narrating(lambda key, facts: heard.append((key, facts)), said):
            voice_mode.narrate("page_one", n=3)
            voice_mode.narrate("page_one", n=4)                                      # once per key per turn
            from core import parallel                                                # the readers run in their own threads
            parallel.gather({"positions": lambda: voice_mode.narrate("search_phrases", n=109)})
            said.append("x")
            self.assertEqual(voice_mode.for_model(), {})                             # not a spoken turn: no voice block
            with voice_mode.on():
                self.assertEqual(voice_mode.for_model()["said_while_you_worked"], ["x"])
        self.assertEqual(heard, [("page_one", {"n": 3}), ("search_phrases", {"n": 109})])
        self.assertIn("said_while_you_worked", voice_mode.NOTE)

    def test_the_positions_reader_narrates_what_it_read(self):
        src = _src("core", "search_positions.py")
        self.assertIn('voice_mode.narrate("search_phrases", n=len(_clean(now)))', src)
        self.assertIn('voice_mode.narrate("page_one", n=out.get("on_page_one") or 0)', src)


class NeverAQuestionBack(unittest.TestCase):
    def test_a_question_back_is_taken_out_and_the_rest_is_kept(self):
        self.assertEqual(vs.no_counter_question("בוקר טוב, ג'וני. מה שלומך? מה על הפרק היום?"), "בוקר טוב, ג'וני.")
        self.assertEqual(vs.no_counter_question("Good morning. How can I help you today?"), "Good morning.")
        kept = "שלושה ביטויים בעמוד הראשון. הכי חזק הוא עוגות יום הולדת."
        self.assertEqual(vs.no_counter_question(kept), kept)

    def test_small_talk_in_a_call_gets_no_question_back(self):
        self.assertIn("NO question of any kind", voice_mode.SMALL_TALK_NOTE)
        src = _src("agents", "support_agent.py")
        self.assertIn("voice_mode.SMALL_TALK_NOTE if voice_mode.active() else chat_route.SIMPLE_NOTE", src)
        self.assertIn("Never greet again", voice_mode.SPOKEN_RULE)
        self.assertIn("When the client asked something concrete, your reply IS the answer", voice_mode.NOTE)


class TheCall(Base):
    def _idle(self, started):
        job, t0 = vs._job(started["session"]), time.time()
        while vs._busy(job) and time.time() - t0 < 5:
            time.sleep(0.01)

    def _row(self, started):
        return self.store[vs.PREFIX + started["session"]]

    def test_he_names_the_question_says_what_he_finds_and_comes_back_with_one_answer(self):
        self._patch(vs, "WAIT_SECONDS", 0.3)
        self._patch(vs, "KEEPALIVE_SECONDS", 0.05)
        self._patch(vs, "GREETING_BEAT_SECONDS", 0.05)
        self._patch(vs, "_holding_line", lambda *a: dict(HOLD))
        step, done = threading.Event(), threading.Event()

        def brain(agent, text, who, cid):
            self.asked.append(text)
            voice_mode.narrate("search_phrases", n=109)                    # read before he said he is looking
            step.wait(5)
            voice_mode.narrate("page_one", n=3)                            # read after: OWED, the page nudges for it
            done.wait(5)
            return {"reply": "עוגות יום הולדת, עוגות מעוצבות ועוגות טבעוניות."}
        self._patch(vs, "_brain", brain)
        started = self._open()
        first = self._said(self._call(started, QUESTION))
        self.assertEqual(first, HOLD["line"] + " יש פה 109 ביטויים שהאתר שלך מופיע בהם בגוגל.")
        time.sleep(0.1)
        self.assertEqual(vs.pending(started["session"], "admin-1")["now"]["topic"], HOLD["topic"])   # the screen's heading
        step.set()
        t0 = time.time()
        while not self._row(started).get("owed") and time.time() - t0 < 3:
            time.sleep(0.01)
        state = vs.pending(started["session"], "admin-1")
        self.assertEqual(state["state"], "ready")
        self.assertEqual(state["now"]["steps"][-1], "3 מהם בעמוד הראשון.")
        self.assertEqual(self._said(self._call(started, vs.READY, history=[QUESTION])), "3 מהם בעמוד הראשון.")
        self.assertEqual(vs.pending(started["session"], "admin-1")["state"], "working")     # still at it: never "none"
        said = vs._job(started["session"])["said_now"]
        self.assertEqual(said[0], HOLD["line"])                                              # what the answer must not repeat
        done.set()
        self._idle(started)
        self.assertEqual(self._said(self._call(started, vs.READY, history=[QUESTION, vs.READY])),
                         "עוגות יום הולדת, עוגות מעוצבות ועוגות טבעוניות.")
        self.assertEqual(self.asked, [QUESTION])

    def test_ok_while_he_works_is_not_a_second_turn(self):
        self._patch(vs, "WAIT_SECONDS", 0.15)
        self._patch(vs, "KEEPALIVE_SECONDS", 0.03)
        release = threading.Event()

        def slow():
            release.wait(5)
            return {"reply": "יש שלושה."}
        self.reply = slow
        started = self._open()
        self.assertTrue(self._said(self._call(started, "כמה לידים נכנסו השבוע?")))
        # never an empty answer (2026-12-12): a short line of ours, and still nothing restarts
        self.assertIn(self._said(self._call(started, "אוקיי, תודה", history=["כמה לידים נכנסו השבוע?"])), vs.STILL_ON_IT)
        release.set()
        self._idle(started)
        self.assertEqual(len(self.asked), 1)                                                 # nothing restarted or queued
        self.assertTrue(any(t.get("folded") for t in self._row(started)["turns"]))

    def test_what_he_adds_while_he_works_is_one_answer(self):
        self._patch(vs, "WAIT_SECONDS", 0.15)
        self._patch(vs, "KEEPALIVE_SECONDS", 0.03)
        release = threading.Event()
        answers = iter(["בגוגל נכנסו ארבעה.", "ובפייסבוק שניים."])

        def slow():
            release.wait(5)
            return {"reply": next(answers)}
        self.reply = slow
        started = self._open()
        self._said(self._call(started, "כמה לידים נכנסו מגוגל?"))
        # what he adds is heard OUT LOUD (2026-12-12: never an empty answer) and joins the line
        self.assertIn(self._said(self._call(started, "וגם מפייסבוק", history=["כמה לידים נכנסו מגוגל?"])), vs.ADDED)
        release.set()
        self._idle(started)
        self.assertEqual(self._said(self._call(started, vs.READY, history=["a", "b"])),
                         "בגוגל נכנסו ארבעה. ובפייסבוק שניים.")                             # ONE answer, nothing competing

    def test_a_greeting_followed_by_the_question_is_not_answered_on_its_own(self):
        self._patch(vs, "GREETING_BEAT_SECONDS", 0.6)
        out = {}
        started = self._open()
        greet = threading.Thread(target=lambda: out.__setitem__("g", self._said(self._call(started, "בוקר טוב, אורי"))))
        greet.start()
        time.sleep(0.15)
        answer = self._said(self._call(started, "באיזה ביטויים אני במקום הראשון?", history=["בוקר טוב, אורי"]))
        greet.join(3)
        self.assertEqual(out["g"], "")
        self.assertTrue(answer)
        self.assertEqual([a[1] for a in self.asked], ["באיזה ביטויים אני במקום הראשון?"])

    def test_his_answer_never_turns_the_question_back(self):
        self.reply = {"reply": "בוקר טוב! מה שלומך? מה על הפרק היום?"}
        started = self._open()
        self.assertEqual(self._said(self._call(started, "תבדוק לי משהו בקמפיין")), "בוקר טוב!")

    def test_the_line_is_asked_to_name_the_question_and_where_he_looks(self):
        self.assertIn("Name the thing", vs.HOLD_SYSTEM)
        self.assertIn('"topic"', vs.HOLD_SYSTEM)
        self.assertIn("{sources}", vs.HOLD_SYSTEM)
        for persona in ("website", "google", "meta", "media", "general"):
            self.assertIn(persona, vs.SOURCES)


class SpokenInPieces(Base):
    def _idle(self, started):
        job, t0 = vs._job(started["session"]), time.time()
        while vs._busy(job) and time.time() - t0 < 5:
            time.sleep(0.01)

    def test_one_piece_is_short_and_the_next_is_written_while_it_is_spoken(self):
        self.assertEqual(voice_mode.CHUNK_MAX_CHARS, 240)
        self.assertIn(f"at most {voice_mode.CHUNK_MAX_CHARS} characters", voice_mode.NOTE)
        self.assertIn(f"at most {voice_mode.CHUNK_MAX_CHARS} characters", voice_mode.NEXT_PIECE)
        self._patch(vs, "WAIT_SECONDS", 0.4)
        self._patch(vs, "KEEPALIVE_SECONDS", 0.05)
        gate = threading.Event()
        pieces = iter([{"reply": "השני: עוגות מעוצבות.", "more": True}, {"reply": "והשלישי: עוגות טבעוניות.", "more": False}])
        written = []

        def piece(more, said):
            written.append((more["system"], list(said)))
            gate.wait(5)
            return next(pieces)
        self._patch(voice_mode, "next_piece", piece)

        def brain(agent, text, who, cid):
            self.asked.append(text)
            with voice_mode.on():
                voice_mode.remember({"voice_more": True}, "the same prompt", "the same data", "model-x", cid)
            return {"reply": "שלושה ביטויים בעמוד הראשון. הראשון: עוגות יום הולדת."}
        self._patch(vs, "_brain", brain)
        started = self._open()
        sid = started["session"]
        self.assertEqual(self._said(self._call(started, "באילו ביטויים אני בעמוד הראשון?")),
                         "שלושה ביטויים בעמוד הראשון. הראשון: עוגות יום הולדת.")       # the first piece, at once
        self.assertEqual(vs.pending(sid, "admin-1")["state"], "working")              # the rest is on its way: mic closed
        gate.set()
        self._idle(started)
        self.assertEqual(written[0], ("the same prompt", ["שלושה ביטויים בעמוד הראשון. הראשון: עוגות יום הולדת."]))
        self.assertEqual(vs.pending(sid, "admin-1")["state"], "ready")
        self.assertEqual(self._said(self._call(started, vs.READY, history=["q"])),
                         "השני: עוגות מעוצבות. והשלישי: עוגות טבעוניות.")
        self.assertIn("השני: עוגות מעוצבות.", self.notes)                               # every piece is in the chat
        self.assertEqual(vs.pending(sid, "admin-1")["state"], "none")                 # the whole answer is out: his turn
        self.assertEqual(len(self.asked), 1)

    def test_a_working_stamp_from_any_instance_keeps_the_page_waiting_and_never_forever(self):
        started = self._open()
        sid = started["session"]
        vs._mark_working(sid, True)
        self.assertEqual(vs.pending(sid, "admin-1")["state"], "working")
        vs._change(sid, lambda r: r.__setitem__("working_at", time.time() - vs.WORKING_BELIEVED_SECONDS - 1))
        self.assertEqual(vs.pending(sid, "admin-1")["state"], "none")                 # a crashed instance never locks the mic
        vs._mark_working(sid, True)
        vs._mark_working(sid, False)
        self.assertEqual(vs.pending(sid, "admin-1")["state"], "none")


class AThanksEndsTheTopic(Base):
    def test_in_a_call_a_thanks_is_never_a_yes_and_never_work(self):
        from core import chat_route
        offer = "רוצה שאבדוק גם את הקמפיינים?"
        self.assertEqual(chat_route.classify("קיבלתי. תודה רבה אורי.", offer)["kind"], "work")    # in writing: may be a yes
        with voice_mode.on():
            self.assertEqual(chat_route.classify("קיבלתי. תודה רבה אורי.", offer)["kind"], "simple")
        self.assertIn("ENDS the topic", voice_mode.SMALL_TALK_NOTE)

    def test_a_thanks_never_gets_i_am_looking_into_it(self):
        self._patch(vs, "WAIT_SECONDS", 0.15)
        self._patch(vs, "KEEPALIVE_SECONDS", 0.03)
        release = threading.Event()

        def slow():
            release.wait(5)
            return {"reply": "בכיף."}
        self.reply = slow
        started = self._open()
        said = self._said(self._call(started, "קיבלתי. תודה רבה אורי."))
        # never "let me check it properly" - and since 2026-12-12 never an EMPTY answer either (the vendor ended the
        # call on it): his word at once, by a line of ours, with no agent turn behind it
        self.assertIn(said, vs.QUICK["thanks"])
        self.assertNotIn(vs.LOOKING[2], self.notes)
        release.set()
        self.assertEqual(self.asked, [])
        self.assertEqual(self._said(self._call(started, vs.READY, history=["x"])), "")   # nothing is owed afterwards

    def test_no_social_question_anywhere_in_a_call(self):
        from core import voice_agents
        for name, spec in voice_agents.AGENTS.items():
            self.assertNotIn("?", spec["first_message"], name)                       # a few warm words, no question
        for asked in ("מה איתך?", "על מה נדבר?", "הכל טוב?", "How have you been?"):
            self.assertEqual(vs.no_counter_question("בוקר טוב. " + asked), "בוקר טוב.", asked)
        kept = "הנה איך אתה יכול לשפר את הדירוג."
        self.assertEqual(vs.no_counter_question(kept), kept)                          # content is never taken out


class ThePage(unittest.TestCase):
    def test_the_microphone_is_closed_while_he_speaks_and_the_turn_is_signalled(self):
        js = _src("dashboard", "assets", "agent-voice.js")
        # open ONLY on the client's turn: closed through the work and between the pieces of one answer
        self.assertIn("mic(session, s === 'listening');", js)
        self.assertNotIn("mic(session, !speaking)", js)
        self.assertIn("session.conv.setMicMuted(!open)", js)
        self.assertIn("if (s === 'listening' && before) yourTurn(session);", js)
        self.assertIn("/muted state/i.test(", js)                    # a failed mute never ends or reconnects the call
        self.assertIn("if (d.state === 'ready' && session.speaking)", js)     # never nudged over his own sentence
        self.assertNotIn("(?<=", js)                                 # no lookbehind: an older browser would not load the file

    def test_the_thinking_line_shows_the_clients_own_question(self):
        page = _src("dashboard", "client", "index.html")
        self.assertIn("(info.topic || info.question || '')", page)
        self.assertIn("vc_checking_m:", page)
        self.assertIn("vc_checking_f:", page)
        self.assertIn("w.persona = id;", page)
        # one bar in continuous motion while he works, kept across redraws, gone when he speaks or it is the client's turn
        self.assertIn("note._bar.className = 'vc-bar'", page)
        self.assertIn("if (state !== 'thinking' && note._bar)", page)
        self.assertIn("@keyframes vcBar", page)
        self.assertIn("if (n !== note._bar) n.remove();", page)
        self.assertIn('"your_turn"', _src("core", "voice_session.py"))            # the page's marks are kept


if __name__ == "__main__":
    unittest.main()
