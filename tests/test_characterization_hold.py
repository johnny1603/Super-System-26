"""The deep characterization is a clean conversation and nothing else (the owner, 2026-12-06).

While the client is in it, no card, approval request or offer reaches him from ANY source - enforced in code at the
shared doors (core/characterization_hold), not in the prompts. What would have been shown is held and surfaces afterwards.

    python tests/test_characterization_hold.py
"""
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

sys.modules.setdefault("httpx", types.ModuleType("httpx"))
for _name in ("anthropic", "supabase"):                     # no model is called and no row is read here
    if _name not in sys.modules:
        try:
            __import__(_name)
        except ImportError:
            sys.modules[_name] = types.ModuleType(_name)
            sys.modules[_name].Anthropic = lambda *a, **k: None
            sys.modules[_name].create_client = lambda *a, **k: None

from core import agent_actions as aa, characterization_hold as hold   # noqa: E402
import agents.client_agent as ca                            # noqa: E402

CLIENT = 27


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        self.state, self.finished, self.queue = {"opened_at": _ago(0.1), "last_turn_at": _ago(0.05)}, False, {}
        self._patch(hold, "_state", lambda cid: self.state)
        self._patch(hold, "_finished", lambda cid: self.finished)
        self._patch(hold, "_read", lambda cid: dict(self.queue.get(cid) or {}))
        self._patch(hold, "_write", lambda cid, value: self.queue.__setitem__(cid, value))
        self._patch(hold, "_delete", lambda cid: self.queue.pop(cid, None))
        hold._empty.clear()

    def _patch(self, obj, name, value):
        saved = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(lambda: setattr(obj, name, saved))


class WhenItHolds(Base):
    def test_only_while_he_is_in_the_conversation(self):
        self.assertTrue(hold.active(CLIENT))
        self.finished = True
        self.assertFalse(hold.active(CLIENT))                               # finished: everything surfaces
        self.finished = False
        self.state["paused"] = _ago(0.01)
        self.assertFalse(hold.active(CLIENT))                               # "I have no time": he left the conversation
        self.state.pop("paused")
        self.state["last_turn_at"] = _ago(hold.MAX_IDLE_HOURS + 1)
        self.assertFalse(hold.active(CLIENT))                               # walked away: the account is not frozen
        self.state = {}
        self.assertFalse(hold.active(CLIENT))                               # never opened

    def test_it_starts_at_the_click_before_anything_is_asked(self):
        self.state = hold.touch({})
        self.assertTrue(hold.active(CLIENT))                                # no opening written yet: already clean
        turn = _src("agents", "interview_agent.py").split("def start_or_continue(", 1)[1]
        self.assertLess(turn.index("characterization_hold.touch(st)"), turn.index("_scan_now(client_id)"))
        self.assertLess(turn.index("characterization_hold.touch(st)"), turn.index("safe_claude_json_call("))

    def test_a_state_that_cannot_be_read_holds_nothing(self):
        self._patch(hold, "_state", lambda cid: (_ for _ in ()).throw(RuntimeError("db")))
        self.assertFalse(hold.active(CLIENT))


class NoCardFromAnySource(Base):
    def setUp(self):
        super().setUp()
        self.asked = []

        def now(client_id, origin, persona, raw, **kw):
            self.asked.append((raw.get("name"), kw.get("dry_run")))
            return {"card": {"id": 5, "action": raw.get("name")}, "status": "proposed"}
        self._patch(aa, "_propose_now", now)

    def test_a_card_is_stored_and_not_returned(self):
        for origin_by_code in (False, True):                                # the model's proposal, and code's own
            out = aa.propose(CLIENT, "client_chat", "media", {"name": "approve_content_plan", "params": {}},
                             by_code=origin_by_code)
            self.assertEqual(out, {"held": True, "status": "proposed"})
            self.assertNotIn("card", out)
        self.assertEqual(len(self.asked), 2)                                # it IS stored: that is the queue

    def test_work_that_starts_by_itself_is_not_started(self):
        for name in sorted(aa.IN_PACKAGE):
            self.assertEqual(aa.propose(CLIENT, "client_chat", "website", {"name": name, "params": {}}, by_code=True),
                             {"held": True})
        self.assertEqual(self.asked, [])                                    # nothing ran, nothing was stored as running
        self.assertEqual([p["name"] for p in self.queue[CLIENT]["proposals"]], sorted(aa.IN_PACKAGE))
        on_ask = [n for n, s in aa.ACTIONS.items() if s.get("runs_on_ask")]
        self.assertTrue(on_ask)
        self.assertEqual(aa.propose(CLIENT, "client_chat", "media", {"name": on_ask[0], "params": {}}), {"held": True})

    def test_the_conversations_own_work_starts_and_still_shows_no_card(self):
        with hold.working({"advance_organic_plan"}):
            out = aa.propose(CLIENT, "client_chat", "general", {"name": "advance_organic_plan", "params": {}}, by_code=True)
            other = aa.propose(CLIENT, "client_chat", "general", {"name": "build_seo_report", "params": {}}, by_code=True)
        self.assertEqual(out, {"held": True, "status": "proposed"})        # it went through the door: started, card unseen
        self.assertNotIn("card", out)
        self.assertEqual(other, {"held": True})                            # only the named work; the rest still waits
        self.assertEqual([name for name, _ in self.asked], ["advance_organic_plan"])
        self.assertEqual(aa.propose(CLIENT, "client_chat", "general", {"name": "advance_organic_plan", "params": {}}, by_code=True),
                         {"held": True})                                   # outside `working` nothing changed
        self.assertFalse(hold.own_work("advance_organic_plan"))

    def test_outside_the_conversation_nothing_changes(self):
        self.finished = True
        out = aa.propose(CLIENT, "client_chat", "media", {"name": "approve_content_plan", "params": {}})
        self.assertEqual(out["card"]["id"], 5)
        self.finished = False
        self.assertIn("card", aa.propose(CLIENT, "admin_chat", "media", {"name": "approve_content_plan", "params": {}}))
        aa.propose(CLIENT, "client_chat", "media", {"name": "approve_content_plan", "params": {}}, dry_run=True)
        self.assertEqual(self.asked[-1], ("approve_content_plan", True))    # a capability check is not a card

    def test_the_windows_list_no_card(self):
        rows = []
        self._patch(aa, "_open_rows", lambda *a, **k: rows.append(1) or [])
        self.assertEqual(aa.open_cards(CLIENT, actor="client"), [])
        self.assertEqual(rows, [])                                          # not even read
        aa.open_cards(CLIENT, actor="admin")                                # the Control Room sees everything
        self.assertEqual(rows, [1])

    def test_every_card_goes_through_that_door(self):
        actions = _src("core", "agent_actions.py")
        door = actions.split("\ndef propose(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("characterization_hold.active(client_id)", door)
        self.assertEqual(actions.count("_propose_now("), 2)                 # defined once, called once: by the door
        chat = _src("agents", "support_agent.py").split("def _route_proposal(", 1)[1].split("\ndef ", 1)[0]
        self.assertLess(chat.index('proposal.get("held")'), chat.index("alert_capability_gap"))   # held is not a failure


class NoMessageOfOursInHisThread(Base):
    def setUp(self):
        super().setUp()
        self.written = []
        self._patch(ca, "_db", lambda: (_ for _ in ()).throw(AssertionError("stored while held")))

    def test_a_message_of_ours_is_kept_not_written(self):
        out = ca.log_communication(CLIENT, "outbound", "dashboard_chat", "בוקר טוב, יש שני דברים שמחכים לאישור שלך")
        self.assertEqual(out, {"held": True})
        self.assertEqual(self.queue[CLIENT]["messages"][0]["content"], "בוקר טוב, יש שני דברים שמחכים לאישור שלך")
        ca.log_communication(CLIENT, "outbound", "dashboard_chat", "בוקר טוב, יש שני דברים שמחכים לאישור שלך")
        self.assertEqual(len(self.queue[CLIENT]["messages"]), 1)            # the same thing twice is kept once

    def test_the_conversation_itself_passes(self):
        self.assertTrue(hold.holds_message(CLIENT, "dashboard_chat"))
        with hold.passing():
            self.assertFalse(hold.holds_message(CLIENT, "dashboard_chat"))
        self.assertTrue(hold.holds_message(CLIENT, "dashboard_chat"))
        self.assertFalse(hold.holds_message(CLIENT, "dashboard_chat:media"))   # only the thread the conversation is in
        turn = _src("agents", "interview_agent.py").split("def start_or_continue(", 1)[1]
        own = turn.split("with characterization_hold.passing():", 1)[1][:200]
        self.assertIn('log_communication(client_id, "outbound", "dashboard_chat"', own)
        chat = _src("core", "api_server.py").split("def client_chat(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("with characterization_hold.passing():", chat)        # an answer to his own message
        store = _src("agents", "client_agent.py").split("def log_communication(", 1)[1].split("\ndef ", 1)[0]
        self.assertLess(store.index("characterization_hold.holds_message("), store.index('.insert(row)'))


class Afterwards(Base):
    def test_what_was_held_surfaces_once_in_order(self):
        hold.keep_message(CLIENT, "dashboard_chat", "ראשון")
        hold.keep_message(CLIENT, "dashboard_chat", "שני")
        hold.defer_proposal(CLIENT, "client_chat", "website", {"name": "build_seo_report", "params": {}}, True)
        self.finished = True
        written, started = [], []
        self._patch(ca, "log_communication", lambda cid, d, ch, text: written.append((ch, text, hold._passing.get()))
                    or {"content": text})
        self._patch(aa, "propose", lambda cid, origin, persona, raw, **kw: started.append((raw["name"], kw)) or {"card": {"id": 9}})
        out = hold.release(CLIENT)
        self.assertEqual(out, {"messages": ["ראשון", "שני"], "proposals": 1})
        self.assertEqual(written, [("dashboard_chat", "ראשון", True), ("dashboard_chat", "שני", True)])
        self.assertEqual(started, [("build_seo_report", {"by_code": True})])
        self.assertEqual(hold.release(CLIENT), {"messages": [], "proposals": 0})    # never twice
        self.assertEqual(len(written), 2)

    def test_the_conversation_releases_when_it_ends_or_pauses(self):
        turn = _src("agents", "interview_agent.py").split("def start_or_continue(", 1)[1]
        end = turn.split("if characterised or wants_to_stop:", 1)[1]
        self.assertIn("characterization_hold.release(client_id)", end[:400])
        self.assertLess(turn.index('with characterization_hold.passing():'), turn.index("characterization_hold.release(client_id)"))
        page = _src("dashboard", "client", "index.html").split("async function interviewTurn(", 1)[1].split("\nasync function ", 1)[0]
        self.assertIn("(body.data.released || []).forEach(t => appendMsg(w.msgsEl, t, 'bot'));", page)
        self.assertIn("loadWindowActions('general');", page)

    def test_a_lapsed_hold_is_released_by_the_next_listing(self):
        hold.keep_message(CLIENT, "dashboard_chat", "נשאר מאתמול")
        self.state["last_turn_at"] = _ago(hold.MAX_IDLE_HOURS + 2)
        written = []
        self._patch(ca, "log_communication", lambda cid, d, ch, text: written.append(text) or {"content": text})
        self._patch(aa, "_open_rows", lambda *a, **k: [])
        aa.open_cards(CLIENT, actor="client")
        aa.open_cards(CLIENT, actor="client")
        self.assertEqual(written, ["נשאר מאתמול"])

    def test_the_queue_goes_with_the_client(self):
        self.assertIn('f"characterization_hold:{int(i)}"', _src("core", "client_deletion.py"))
        self.assertIn('"characterization_hold:"', _src("core", "deletion_guard.py"))
        from core import google_data_purge
        self.assertIn(hold.PREFIX, google_data_purge.GOOGLE_DERIVED_SETTING_PREFIXES)


if __name__ == "__main__":
    unittest.main()
