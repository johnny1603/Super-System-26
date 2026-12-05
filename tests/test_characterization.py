"""The characterization of a business: the six items the organic research stands on are collected in conversation and
stored as fields in the OWNER'S OWN WORDS (agents/interview_agent), and when the research is stopped for lack of them
the account manager opens the characterization himself, tracked as a promise (core/manager_initiative).

    python tests/test_characterization.py
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import types                                             # noqa: E402
for _name in ("anthropic", "supabase"):                  # neither is needed here: no model is called, no row is read
    if _name not in sys.modules:
        try:
            __import__(_name)
        except ImportError:
            sys.modules[_name] = types.ModuleType(_name)
            sys.modules[_name].Anthropic = lambda *a, **k: None
            sys.modules[_name].create_client = lambda *a, **k: None

from agents import interview_agent as ia                 # noqa: E402
from core import manager_initiative as mi                # noqa: E402

NOON = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)


class Rows:
    """The one query shape both modules use: table().select()...execute().data"""
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        if name == "execute":
            return lambda: type("R", (), {"data": self.rows})()
        return lambda *a, **k: self


class TheInterviewKeepsTheOwnersWords(unittest.TestCase):
    def setUp(self):
        self.logged = []
        self.saved = ia._log_activity, ia._db
        ia._log_activity = lambda cid, action, details, result=None: self.logged.append({"details": details, "created_at": details.get("at")})
        ia._db = lambda: Rows(list(reversed(self.logged)))       # newest first, as the query orders it

    def tearDown(self):
        ia._log_activity, ia._db = self.saved

    def test_each_of_the_six_items_is_stored_with_the_owners_words(self):
        said = {"what_is_sold": ("אנחנו מוכרים עוגות מעוצבות לאירועים", "עוגות מעוצבות לאירועים"),
                "to_whom": ("בעיקר אמהות שמזמינות עוגת יום הולדת", "אמהות שמזמינות עוגת יום הולדת"),
                "area_served": ("אנחנו שולחים לכל הארץ", "שולחים לכל הארץ"),
                "price_range": ("עוגה מתחילה ב 350 שקלים", "עוגה מתחילה ב 350 שקלים"),
                "different": ("כל עוגה מפוסלת ביד לפי ציור של הילד", "מפוסלת ביד לפי ציור של הילד")}
        self.assertEqual(tuple(said), ia.BUSINESS_FIELDS)
        for key, (message, words) in said.items():
            self.assertEqual(ia._store_captured(7, {"business": {key: words}}, message), 1)
        self.assertEqual(ia._store_captured(7, {"competitors": [{"name": "עוגות דנה", "url": "cakes-a.co.il"}]}, "המתחרה שלי היא עוגות דנה"), 1)
        facts = ia.captured_facts(7)
        self.assertEqual({k: v["words"] for k, v in facts["fields"].items()}, {k: words for k, (_, words) in said.items()})
        self.assertTrue(all(v["at"] for v in facts["fields"].values()))
        self.assertEqual(facts["competitors"][0]["name"], "עוגות דנה")                    # the sixth item

    def test_words_the_owner_did_not_write_are_not_stored(self):
        message = "אנחנו מוכרים עוגות מעוצבות"
        self.assertEqual(ia.owner_words({"what_is_sold": "designed cakes"}, message), {})            # a translation
        self.assertEqual(ia.owner_words({"what_is_sold": "קונדיטוריה לאירועים"}, message), {})        # a summary
        self.assertEqual(ia.owner_words({"favourite_colour": "עוגות מעוצבות"}, message), {})          # not one of the fields
        self.assertEqual(ia.owner_words({"what_is_sold": "עוגות  מעוצבות"}, message), {"what_is_sold": "עוגות מעוצבות"})
        self.assertEqual(ia._store_captured(7, {"business": {"to_whom": "אמהות"}}, message), 0)
        self.assertEqual(self.logged, [])

    def test_the_newest_answer_wins_and_the_managers_chat_stores_the_same_way(self):
        ia.store_fields(7, {"price_range": "מ 300 שקלים"}, "המחירים מ 300 שקלים")
        ia.store_fields(7, {"price_range": "מ 350 שקלים"}, "עדכון: מ 350 שקלים")
        self.assertEqual(ia.captured_facts(7)["fields"]["price_range"]["words"], "מ 350 שקלים")
        with open(os.path.join(ROOT, "agents", "support_agent.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("interview_agent.store_fields(client_id, said, message)", source)
        self.assertIn("+ _characterization_rule()", source)

    def test_the_interview_is_told_to_collect_them_one_at_a_time_with_an_example(self):
        prompt = ia.INTERVIEW_SYSTEM
        for key in ia.BUSINESS_FIELDS:
            self.assertIn(key, prompt)
        for phrase in ("ONE question", "not a form", "FINDINGS ARE NOT HIS WORDS", "never invent anything", "HIS OWN WORDS",
                       "two things in one message"):
            self.assertIn(phrase, prompt)
        for text in (mi.CHARACTERIZATION_RULE, mi.CHARACTERIZATION_OPENING_SYSTEM):
            self.assertIn("never a form", " ".join(text.split()))
            self.assertIn("ONE", text)


class TheManagerOpensTheCharacterization(unittest.TestCase):
    def setUp(self):
        self.value, self.posted, self.alerts, self.day = {}, [], [], True
        self.saved = mi._read, mi._write, mi._post, mi._alert, mi._daytime, mi._characterization_opening, mi._db, mi._lang
        mi._read, mi._write = (lambda cid: self.value), (lambda cid, v: None)
        mi._post = lambda cid, text: self.posted.append(text) or True
        mi._alert = lambda lines: self.alerts.extend(lines)
        mi._daytime = lambda now: self.day
        mi._lang = lambda cid: "he"
        self.saved_knowledge, mi._knowledge = mi._knowledge, lambda cid: {}
        mi._db = lambda: Rows([{"key": f"{mi.PREFIX}5", "value": self.value}])
        mi._overdue_alerted.clear()

    def tearDown(self):
        mi._read, mi._write, mi._post, mi._alert, mi._daytime, mi._characterization_opening, mi._db, mi._lang = self.saved
        mi._knowledge = self.saved_knowledge

    def item(self):
        return self.value["items"][0]

    def test_a_stopped_research_is_a_promise_the_manager_keeps(self):
        self.assertTrue(mi.characterization_owed(5, "website", ["area_served", "different", "nonsense"], now=NOON)["recorded"])
        self.assertEqual((self.item()["kind"], self.item()["state"], self.item()["missing"]), ("characterization", "waiting", ["area_served", "different"]))
        self.assertEqual(mi.characterization_owed(5, "website", ["area_served"], now=NOON)["why"], "already_open")    # one item per client
        mi._characterization_opening = lambda cid, client, item, lang: "QUESTION about " + item["missing"][0]
        import agents.client_agent as ca
        saved, ca.get_client = ca.get_client, lambda cid: {"id": cid}
        try:
            self.assertEqual(mi.open_now(5, NOON), [{"id": self.item()["id"], "state": "opened"}])
        finally:
            ca.get_client = saved
        self.assertEqual(self.posted, ["QUESTION about area_served"])                    # he came to the client: one question, no card
        self.assertEqual(self.item()["state"], "opened")
        self.assertEqual(mi.open_now(5, NOON), [])                                       # never twice
        self.assertEqual(self.alerts, [])

    def test_the_fixed_question_is_one_question_in_every_language(self):
        for field in mi.CHARACTERIZATION_FIELDS:
            self.assertEqual(sorted(mi.CHARACTERIZATION_ASK[field]), ["ar", "en", "fr", "he", "ru"])
            for lang, line in mi.CHARACTERIZATION_ASK[field].items():
                self.assertEqual(line.count("?") + line.count("\u061f"), 1, (field, lang))
                self.assertIn("{who}", line)
        mi.characterization_owed(5, "website", ["area_served"], now=NOON)
        text = mi._characterization_opening(5, {}, self.item(), "he")                    # no model here: the fixed question
        self.assertEqual(text, mi.CHARACTERIZATION_ASK["area_served"]["he"].format(who=mi.SPECIALIST_SUBJECT["website"]["he"]))

    def test_the_owner_is_alerted_when_the_manager_did_not_come_within_a_day(self):
        self.day = False                                                                 # the night: nothing is opened
        mi.characterization_owed(5, "website", ["area_served"], now=NOON)
        out = mi.run_due(now=NOON + timedelta(hours=3))
        self.assertEqual((self.posted, self.alerts, out["overdue"]), ([], [], []))        # ten minutes is the price promise's bound, not this one
        out = mi.run_due(now=NOON + timedelta(hours=25))
        self.assertEqual(out["overdue"], [5])
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("client 5", self.alerts[0])
        self.assertIn("24 hours", self.alerts[0])
        self.assertIn("area_served", self.alerts[0])
        mi.run_due(now=NOON + timedelta(hours=26))
        self.assertEqual(len(self.alerts), 1)                                            # once per promise
        self.assertEqual(mi.CHARACTERIZATION_DUE_SECONDS, 24 * 3600)

    def test_helpful_things_are_asked_in_the_next_conversation_and_open_nothing(self):
        self.assertTrue(mi.characterization_owed(5, "website", ["price_range", "competitors_named"], opens=False, now=NOON)["recorded"])
        self.assertEqual(self.item()["state"], "ask_later")
        self.assertEqual(mi.open_now(5, NOON), [])
        mi.run_due(now=NOON + timedelta(days=3))
        self.assertEqual((self.posted, self.alerts), ([], []))                           # not a promise: nobody is chased
        saved, ia.captured_facts = ia.captured_facts, lambda cid: {"competitors": [{"name": "x"}], "fields": {}}
        try:
            self.assertEqual(mi.characterization_missing(5), ["price_range"])            # what the client already answered is not asked again
        finally:
            ia.captured_facts = saved
        raised = mi.characterization_owed(5, "website", ["area_served"], opens=True, now=NOON)
        self.assertEqual((raised["why"], self.item()["state"]), ("raised_to_opening", "waiting"))
        self.assertTrue(mi.characterization_done(5))
        self.assertEqual(self.item()["state"], "done")
        self.assertEqual(mi.characterization_missing(5), [])


if __name__ == "__main__":
    unittest.main()
