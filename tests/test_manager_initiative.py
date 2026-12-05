"""The account manager opens a commercial conversation himself (2026-12-02,
core/manager_initiative).

A specialist asked to add a service promises that the account manager will
come back with the pricing. These tests are that promise being kept: recorded
when it is made, opened in the MAIN chat by the manager's own turn, with the
price only in the card / the quote, once, and loudly when it fails.

Stdlib only. Run from the repo root:  python -I -B tests/test_manager_initiative.py -v
"""
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import manager_initiative as mi      # noqa: E402

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.store, self.posts, self.cards, self.quotes, self.alerts, self.signals = {}, [], [], [], [], []
        self.opening = "שמעתי מאורי ששאלתם על קידום אורגני, ולקחתי את זה אליי. ההצעה עם המחיר כאן למטה."
        self.card_out = None
        self.saved = [(mi, n, getattr(mi, n)) for n in ("_read", "_write", "_alert", "_lang", "_post", "_knowledge", "_now", "_seen")]
        mi._read = lambda cid: {"items": [dict(i) for i in self.store.get(cid, [])]}
        mi._write = lambda cid, value: self.store.__setitem__(cid, [dict(i) for i in value.get("items") or []])
        mi._alert = self.alerts.extend
        mi._lang = lambda cid: "he"
        mi._post = lambda cid, text: self.posts.append((cid, text)) or True
        mi._knowledge = lambda cid: {"business": "נעלי כלה בעיצוב אישי"}
        mi._now = lambda: NOW
        self.seen = {"site": "live", "campaigns": {"google": {"state": "none", "running": 0, "paused": 0},
                                                         "meta": {"state": "not_connected", "running": 0, "paused": 0}}}
        mi._seen = lambda cid: self.seen
        mi._overdue_alerted.clear()
        # the modules _open and request reach
        self.modules = {n: sys.modules.get(n) for n in ("agents.support_agent", "agents.client_agent", "core.agent_actions",
                                                        "core.claude_json", "core.chat_fallback", "core.manager_identity")}

        def propose(cid, origin, persona, raw, **kw):
            self.cards.append((cid, origin, persona, raw["name"], kw.get("by_code")))
            return self.card_out if self.card_out is not None else {"card": {"id": 77, "action": raw["name"]}}

        def model(system, user, **kw):
            self.model_calls.append((system, user, kw))
            if isinstance(self.opening, Exception):
                raise self.opening
            return {"opening": self.opening}
        self.model_calls = []
        sys.modules["agents.support_agent"] = types.SimpleNamespace(
            _build_upgrade_proposal=lambda cid, client, lead, ask: self.quotes.append(ask) or "הצעה: ₪350 לחודש",
            _latest_lead=lambda cid: {})
        sys.modules["agents.client_agent"] = types.SimpleNamespace(get_client=lambda cid: {"id": cid, "manager_persona": "johnny"})
        sys.modules["core.agent_actions"] = types.SimpleNamespace(propose=propose)
        sys.modules["core.claude_json"] = types.SimpleNamespace(
            safe_claude_json_call=model, cached_system=lambda s: s, CHAT_TURN_MAX_TOKENS=2000, CHAT_TURN_MODEL="m",
            CHAT_TURN_EFFORT="low")
        sys.modules["core.chat_fallback"] = types.SimpleNamespace(
            alert_once=lambda *a: self.signals.append(a) or True, question_key=lambda text: text.lower().replace(" ", "_"))
        sys.modules["core.manager_identity"] = types.SimpleNamespace(
            for_client=lambda client, lang: {"key": "johnny"}, prompt_line=lambda identity: "\n\nYOUR NAME: Johnny")

    def tearDown(self):
        for obj, name, value in self.saved:
            setattr(obj, name, value)
        for name, module in self.modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


class ThePromiseIsRecorded(Base):
    def test_recorded_once_and_the_owner_is_told(self):
        out = mi.request(27, "website", ask="Add organic SEO", card="upgrade_to_organic", message="אפשר דוח SEO?", now=NOW)
        self.assertTrue(out["queued"])
        item = self.store[27][0]
        self.assertEqual((item["state"], item["from"], item["card"], item["promised_at"]),
                         ("waiting", "website", "upgrade_to_organic", NOW.isoformat()))
        self.assertEqual(self.posts, [])                                   # nothing is written when the promise is made
        self.assertIn("BUYING SIGNAL", self.signals[0][3])
        again = mi.request(27, "website", ask="organic please", card="upgrade_to_organic", now=NOW)
        self.assertEqual((again["queued"], again["why"]), (False, "already_waiting"))
        self.assertEqual(len(self.store[27]), 1)

    def test_not_opened_twice_in_a_week_and_again_after(self):
        mi.request(27, "website", card="upgrade_to_organic", now=NOW)
        mi.open_now(27, NOW)
        self.assertEqual(mi.request(27, "media", card="upgrade_to_organic", now=NOW + timedelta(days=2))["why"], "already_opened")
        self.assertTrue(mi.request(27, "media", card="upgrade_to_organic", now=NOW + timedelta(days=8))["queued"])

    def test_a_record_that_cannot_be_stored_raises_so_nobody_assumes_it_was(self):
        def boom(cid, value):
            raise RuntimeError("db")
        mi._write = boom
        with self.assertRaises(RuntimeError):
            mi.request(27, "website", card="upgrade_to_organic", now=NOW)

    def test_the_promise_sends_the_client_nowhere(self):
        self.assertEqual(set(mi.PROMISE), set(mi.LANGS))
        for lang, line in mi.PROMISE.items():
            self.assertNotRegex(line, r"צ'אט|chat|чат|محادثة|ראשי|main|פנו|contact|₪|\d", lang)
        self.assertEqual(mi.with_promise("זה מה שהדוח מראה.", "he"), "זה מה שהדוח מראה.\n\n" + mi.PROMISE["he"])
        self.assertEqual(mi.with_promise(mi.with_promise("x", "en"), "en"), "x\n\n" + mi.PROMISE["en"])


class TheManagerOpens(Base):
    def test_what_is_live_is_never_his_to_compose(self):
        # client 27, 2026-12-04: "the site is live and the Google and Meta campaigns are running" - no campaign existed
        self.opening = ("שמעתי מאורי ששאלתם על קידום אורגני, ולקחתי את זה אליי. האתר כבר באוויר והקמפיינים בגוגל ובמטא רצים. "
                        "ההצעה עם המחיר כאן למטה.")
        mi.request(27, "website", ask="Add organic SEO", card="upgrade_to_organic", now=NOW)
        mi.open_now(27, NOW)
        said = self.posts[0][1]
        self.assertNotIn("רצים", said)
        self.assertIn("ההצעה עם המחיר כאן למטה.", said)                     # the rest of his words stay
        payload = self.model_calls[0][1]
        self.assertIn("seen_now", payload)
        self.assertIn("no campaign exists", payload)
        self.assertIn("THE STATE OF THE WORLD", self.model_calls[0][0])
        self.assertTrue(any("manager_opening" in str(s[2]) for s in self.signals))   # the owner hears of it

    def test_a_running_campaign_may_be_said_and_nothing_left_means_the_fixed_line(self):
        self.seen["campaigns"]["google"] = {"state": "running", "running": 1, "paused": 0}
        self.opening = "שמעתי מאורי. הקמפיינים בגוגל רצים. ההצעה למטה."
        mi.request(27, "website", card="upgrade_to_organic", now=NOW)
        mi.open_now(27, NOW)
        self.assertIn("הקמפיינים בגוגל רצים.", self.posts[0][1])
        self.seen["campaigns"]["google"] = {"state": "paused_only", "running": 0, "paused": 1}
        self.opening = "הקמפיינים בגוגל רצים."
        mi.request(28, "website", card="upgrade_to_organic", now=NOW)
        mi.open_now(28, NOW)
        self.assertEqual(self.posts[1][1], mi.OPENING_FALLBACK["he"].format(who=mi._specialist("website", "he")))

    def test_he_opens_the_priced_card_in_the_main_chat_himself(self):
        mi.request(27, "website", ask="Add organic SEO", card="upgrade_to_organic", message="מה הדוח יראה לי?", now=NOW)
        self.assertEqual(mi.open_now(27, NOW), [{"id": self.store[27][0]["id"], "state": "opened"}])
        self.assertEqual(self.cards, [(27, "client_chat", "general", "upgrade_to_organic", True)])   # HIS thread, by code
        self.assertEqual(self.posts, [(27, self.opening)])                                          # posted through _post
        self.assertEqual(self.quotes, [])
        item = self.store[27][0]
        self.assertEqual((item["state"], item["card_id"], item["kind"]), ("opened", 77, "card"))
        self.assertEqual(mi.open_now(27, NOW), [])                                                  # once

    def test_it_is_his_own_turn_not_a_stored_message(self):
        mi.request(27, "website", ask="Add organic SEO", card="upgrade_to_organic", message="מה הדוח יראה לי?", now=NOW)
        self.assertEqual(self.model_calls, [])                           # nothing is written until he opens
        mi.open_now(27, NOW)
        system, user, kw = self.model_calls[0]
        self.assertIn("OPENING a conversation", system)
        self.assertIn("YOUR NAME: Johnny", system)                       # the manager's identity and voice
        self.assertIn("no price, no number", system)
        self.assertIn("Never tell the client to go anywhere", system)
        for fact in ('"asked_of": "Uri"', "מה הדוח יראה לי?", "נעלי כלה בעיצוב אישי", '"what_follows": "card"'):
            self.assertIn(fact, user)
        self.assertEqual((kw["model"], kw["client_id"]), ("m", 27))
        self.assertNotIn("text", self.store[27][0])                      # no message is kept in the record

    def test_the_price_is_never_the_models(self):
        mi.request(27, "website", card="upgrade_to_organic", now=NOW)
        self.opening = "שמעתי מאורי. זה עולה 500 שקל לחודש."
        mi.open_now(27, NOW)
        self.assertEqual(self.posts[0][1], mi.OPENING_FALLBACK["he"].format(who="אורי"))
        self.assertNotRegex(self.posts[0][1], r"\d|₪")

    def test_a_failed_turn_still_opens_with_the_fixed_line(self):
        mi.request(27, "media", card="upgrade_to_branding", now=NOW)
        self.opening = TimeoutError("model")
        self.assertEqual(mi.open_now(27, NOW)[0]["state"], "opened")
        self.assertEqual(self.posts[0][1], mi.OPENING_FALLBACK["he"].format(who="ליאור"))
        for lang in mi.LANGS:
            self.assertIn("{who}", mi.OPENING_FALLBACK[lang])
            self.assertNotRegex(mi.OPENING_FALLBACK[lang].format(who="x"), r"\d|₪", lang)
            self.assertEqual(set(mi.SPECIALISTS["website"]), set(mi.LANGS))

    def test_a_wish_with_no_card_gets_the_written_quote(self):
        mi.request(27, "meta", ask="Add Meta ads management", message="אפשר להוסיף פייסבוק?", now=NOW)
        mi.open_now(27, NOW)
        self.assertEqual((self.quotes, self.cards), (["Add Meta ads management"], []))
        self.assertEqual(self.posts, [(27, self.opening + "\n\nהצעה: ₪350 לחודש")])       # the price is the quote's
        self.assertIn('"what_follows": "quote"', self.model_calls[0][1])

    def test_two_openers_at_once_open_it_once(self):
        mi.request(27, "website", card="upgrade_to_organic", now=NOW)
        item_id = self.store[27][0]["id"]
        self.assertIsNotNone(mi._claim(27, item_id, NOW))
        self.assertIsNone(mi._claim(27, item_id, NOW + timedelta(seconds=30)))            # in flight
        self.assertIsNotNone(mi._claim(27, item_id, NOW + timedelta(seconds=mi.LEASE_SECONDS + 1)))   # the first one died


class APromiseThatIsNotKept(Base):
    def test_three_failures_reach_the_owner_by_name(self):
        mi.request(27, "website", ask="Add organic SEO", card="upgrade_to_organic", now=NOW)
        self.card_out = {"error": "storage_unavailable"}
        for n in range(mi.MAX_TRIES):
            state = mi.open_now(27, NOW + timedelta(seconds=(mi.LEASE_SECONDS + 1) * n))[0]["state"]
        self.assertEqual(state, "failed")
        self.assertEqual(self.posts, [])                                  # no opening line without the offer under it
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("PROMISE NOT KEPT", self.alerts[0])
        self.assertIn("by hand", self.alerts[0])
        self.assertEqual(mi.open_now(27, NOW + timedelta(hours=1)), [])

    def test_the_tick_opens_what_the_request_did_not(self):
        mi.request(27, "website", card="upgrade_to_organic", now=NOW)
        mi.request(31, "media", card="upgrade_to_branding", now=NOW)
        saved = mi._db
        rows = [{"key": f"{mi.PREFIX}{cid}", "value": {"items": items}} for cid, items in self.store.items()]
        query = types.SimpleNamespace(execute=lambda: types.SimpleNamespace(data=rows))
        mi._db = lambda: types.SimpleNamespace(table=lambda t: types.SimpleNamespace(
            select=lambda cols: types.SimpleNamespace(like=lambda col, pattern: query)))
        try:
            out = mi.run_due(40, NOW + timedelta(seconds=50))
        finally:
            mi._db = saved
        self.assertEqual(sorted(out["opened"]), [27, 31])
        self.assertEqual(sorted(c[0] for c in self.cards), [27, 31])

    def test_still_open_after_ten_minutes_is_said_once(self):
        mi.request(27, "website", card="upgrade_to_organic", now=NOW)
        self.card_out = {"error": "storage_unavailable"}
        saved = mi._db
        rows = [{"key": f"{mi.PREFIX}27", "value": {"items": self.store[27]}}]
        query = types.SimpleNamespace(execute=lambda: types.SimpleNamespace(data=rows))
        mi._db = lambda: types.SimpleNamespace(table=lambda t: types.SimpleNamespace(
            select=lambda cols: types.SimpleNamespace(like=lambda col, pattern: query)))
        late = NOW + timedelta(seconds=mi.OVERDUE_SECONDS + 5)
        mi._now = lambda: late
        try:
            first = mi.run_due(40, late)
            second = mi.run_due(40, late + timedelta(seconds=mi.LEASE_SECONDS + 1))
        finally:
            mi._db = saved
        self.assertEqual((first["overdue"], second["overdue"]), ([27], []))
        self.assertEqual(len([a for a in self.alerts if "OPEN for more than" in a]), 1)


class ADeliveryPromise(Base):
    """The owner, 2026-12-03: a promise is a promise whether it was about a
    price or a report. One mechanism watches both."""

    def tick(self, now):
        saved = mi._db
        rows = [{"key": f"{mi.PREFIX}{cid}", "value": {"items": items}} for cid, items in self.store.items()]
        query = types.SimpleNamespace(execute=lambda: types.SimpleNamespace(data=rows))
        mi._db = lambda: types.SimpleNamespace(table=lambda t: types.SimpleNamespace(
            select=lambda cols: types.SimpleNamespace(like=lambda col, pattern: query)))
        mi._now = lambda: now
        try:
            return mi.run_due(40, now)
        finally:
            mi._db = saved

    def make(self):
        return mi.promise_made(27, "seo_audit_report", "website", "that the organic report is on its way", 24 * 3600,
                               remedy="Run the audit again.", now=NOW)

    def test_open_past_its_bound_escalates_in_the_words_of_a_broken_price_promise(self):
        self.assertTrue(self.make()["recorded"])
        self.assertEqual(self.make()["why"], "already_promised")                    # one open promise a topic
        self.assertEqual(self.tick(NOW + timedelta(hours=23, minutes=59))["overdue"], [])
        self.assertEqual(self.alerts, [])
        self.assertEqual(self.tick(NOW + timedelta(hours=24, minutes=1))["overdue"], [27])
        self.assertEqual(len(self.alerts), 1)
        self.assertTrue(self.alerts[0].startswith("client 27: PROMISE NOT KEPT — the website chat told the client"))
        self.assertIn("within 24 hours", self.alerts[0])
        self.assertIn("NOT been told anything failed", self.alerts[0])
        self.assertIn("Run the audit again.", self.alerts[0])
        self.assertEqual(self.posts, [])                                            # nothing is written to the client
        mi._overdue_alerted.clear()                                                 # another instance, a restart: still once
        self.assertEqual(self.tick(NOW + timedelta(hours=30))["overdue"], [])
        self.assertEqual(len(self.alerts), 1)

    def test_kept_in_time_is_silent(self):
        self.make()
        self.assertTrue(mi.promise_kept(27, "seo_audit_report", now=NOW + timedelta(hours=2)))
        self.assertEqual(self.tick(NOW + timedelta(days=3))["overdue"], [])
        self.assertEqual(self.alerts, [])
        self.assertFalse(mi.promise_kept(27, "seo_audit_report"))                   # nothing open to close

    def test_it_is_not_the_managers_to_open_and_the_price_promise_is_untouched(self):
        self.make()
        mi.request(27, "website", ask="Add organic SEO", card="upgrade_to_organic", now=NOW)
        self.assertEqual(len(mi.owed(27)), 1)                                       # the delivery promise is not in the agents' data
        opened = mi.open_now(27, NOW)
        self.assertEqual([o["state"] for o in opened], ["opened"])                  # only the price promise is opened
        self.assertEqual(len(self.posts), 1)
        states = {("delivery" if i.get("kind") == "delivery" else "price"): i["state"] for i in self.store[27]}
        self.assertEqual(states, {"delivery": "promised", "price": "opened"})
        self.assertNotIn("seo_audit_report", [i["topic"] for i in mi.owed(27)])


class Wiring(unittest.TestCase):
    def test_the_minute_tick_runs_it(self):
        tick = _src("core", "api_server.py").split("def tiktok_uploads_run(", 1)[1].split("\n@app.", 1)[0]
        self.assertIn("manager_initiative.run_due(", tick)

    def test_a_priced_card_is_never_opened_outside_the_managers_chat(self):
        actions = _src("core", "agent_actions.py")
        propose = actions.split("\ndef _propose_now(", 1)[1].split("\ndef ", 1)[0]     # propose() = the hold, then this
        self.assertIn("if _commercial_outside_manager(name, origin, persona, actor):", propose)
        self.assertIn('_commercial_outside_manager(prepared["switch_to"], origin, persona, actor)', propose)
        helper = actions.split("def _commercial_outside_manager(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('(persona or "general") != "general"', helper)
        self.assertIn("reply_guards.PACKAGE_CARDS", helper)
        opener = _src("core", "manager_initiative.py").split("def _open(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('agent_actions.propose(client_id, "client_chat", "general"', opener)

    def test_the_specialists_chat_keeps_the_promise_line_and_starts_the_opening(self):
        agent = _src("agents", "support_agent.py")
        turn = agent.split("def _commercial_turn(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("manager_initiative.request(client_id, persona_id", turn)
        self.assertIn("background_tasks.add_task(manager_initiative.open_now, client_id)", turn)
        self.assertIn("manager_initiative.with_promise(reply, lang)", turn)
        self.assertNotIn("_build_upgrade_proposal", turn)
        route = agent.split("def _route_proposal(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('if proposal.get("commercial"):', route)

    def test_the_page_watches_the_main_chat_for_his_opening(self):
        agent = _src("agents", "support_agent.py")
        self.assertEqual(agent.count('"manager_opens": True'), 2)
        self.assertIn('"manager_opens": bool(result.get("manager_opens"))', _src("core", "api_server.py"))
        page = _src("dashboard", "client", "index.html")
        self.assertIn("if (data.manager_opens) watchForAgentPost('general');", page)
        watcher = page.split("async function watchForAgentPost", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("loadWindowActions(personaId)", watcher)            # his card is drawn under his words
        self.assertIn("loadChatUnread()", watcher)                         # window closed: the launcher shows it

    def test_the_store_is_cleared_with_the_client(self):
        for name in ("client_deletion.py", "deletion_guard.py", "admin_service.py"):
            self.assertIn("manager_initiative:", _src("core", name), name)

    def test_only_this_module_reads_no_account_figures_into_the_opening(self):
        source = _src("core", "manager_initiative.py")
        self.assertNotIn("PRICING", source)                 # the price lives in the card / the quote, never here


if __name__ == "__main__":
    unittest.main()
