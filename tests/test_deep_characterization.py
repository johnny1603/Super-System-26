"""The deep characterization as rebuilt on 2026-12-06 (agents/interview_agent, core/prescan, core/agent_actions.IN_PACKAGE).

- We LOOK before we ask: the manager opens from the pre-scan, and a number that was never read is never shown.
- What is asked is decided in CODE from what is on file; a thing on file (the sales chat included) is not asked again.
- A finding of ours is stored only when the owner CONFIRMED it, and what he stated himself always wins.
- The characterization ends when nothing is left to ask - never because a number of turns passed.
- Figures the client states are recorded from his own message: no card per answer.
- Research inside the package starts when it is proposed; the goals card is offered by code, never asked for by a word.

    python tests/test_deep_characterization.py
"""
import json
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

sys.modules.setdefault("httpx", types.ModuleType("httpx"))
for _name in ("anthropic", "supabase"):                  # no model is called and no row is read here
    if _name not in sys.modules:
        try:
            __import__(_name)
        except ImportError:
            sys.modules[_name] = types.ModuleType(_name)
            sys.modules[_name].Anthropic = lambda *a, **k: None
            sys.modules[_name].create_client = lambda *a, **k: None

from agents import interview_agent as ia                 # noqa: E402
from core import prescan, target_inputs as ti            # noqa: E402

LANGS = ("he", "en", "fr", "ar", "ru")
REAL_CONSULT = ia._consult_open              # Conversation replaces it: the older tests are about the older questions
SCAN = {"at": datetime.now(timezone.utc).isoformat(), "full": True, "failed": [],
        "sources": {"store": {"orders_30d": 14, "revenue_30d": 5270},
                    "products": {"count": 86, "price_from": 289, "price_to": 640, "categories": ["נעליים בעיצוב אישי"]},
                    "search": {"days": 28, "queries": [{"query": "נעלי אנימה", "clicks": 41}]},
                    "traffic": {"organic_sessions_30d": 236}}}


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        if name == "execute":
            return lambda: type("R", (), {"data": self.rows})()
        return lambda *a, **k: self


class Conversation(unittest.TestCase):
    """One client, every door replaced: nothing here reaches a store, a vendor or a model."""
    TI = ("_read", "_write", "_forecast_budget", "_brief_text", "_conversion", "_leads_30", "_sales_30", "_ad_spend_30",
          "_ignore_brief", "_sales_answers")
    IA = ("_db", "_log_activity", "is_completed", "_setting_read", "_setting_write", "_scan_now", "_scan_stored", "_knowledge",
          "_sales_answers", "_never_say_set", "_store_never_say", "_what_happens_next", "agent_alert", "_consult_open", "_start_work", "_work_state")

    def setUp(self):
        import agents.client_agent as ca
        from core import chat_fallback, client_journey, client_language, conversion_types, feature_catalog, intake_reset, manager_initiative
        self.mods = dict(ca=ca, cj=client_journey, cl=client_language, ct=conversion_types, fc=feature_catalog, ir=intake_reset,
                         mi=manager_initiative, cf=chat_fallback)
        self.saved = ([(ti, n, getattr(ti, n)) for n in self.TI] + [(ia, n, getattr(ia, n)) for n in self.IA]
                      + [(ca, n, getattr(ca, n)) for n in ("get_client", "log_communication", "get_communications")]
                      + [(client_journey, "connection_status", client_journey.connection_status),
                         (client_language, "resolve", client_language.resolve),
                         (conversion_types, "get", conversion_types.get), (conversion_types, "set_types", conversion_types.set_types),
                         (feature_catalog, "catalog_for_prompt", feature_catalog.catalog_for_prompt),
                         (intake_reset, "cold_start_over", intake_reset.cold_start_over), (intake_reset, "since", intake_reset.since),
                         (manager_initiative, "characterization_done", manager_initiative.characterization_done),
                         (chat_fallback, "alert_handoff", chat_fallback.alert_handoff),
                         (ia.model_routing, "routed_turn", ia.model_routing.routed_turn)])
        self.logged, self.settings, self.talk, self.alerts, self.asked = [], {}, [], [], []
        self.inputs_store, self.sales, self.brief = {}, {}, ""
        self.conversion = {"types": ["store_sales"], "confirmed": True}
        self.never_say, self.scan, self.reply, self.connected, self.cold_ended = True, dict(SCAN), {}, True, []

        ti._read = lambda cid: self.inputs_store.get(cid, {})
        ti._write = lambda cid, value: self.inputs_store.__setitem__(cid, value)
        ti._forecast_budget = lambda cid: None
        ti._brief_text = lambda cid: self.brief
        ti._conversion = lambda cid: dict(self.conversion)
        ti._leads_30, ti._sales_30, ti._ad_spend_30 = (lambda cid: 0), (lambda cid: {"paid_orders": 2, "net_revenue": 527}), (lambda cid: 0.0)
        ti._ignore_brief = lambda cid: False
        ti._sales_answers = lambda cid: dict(self.sales)
        ti._block_cache.clear()

        ia._log_activity = lambda cid, action, details, result=None: self.logged.append({"action": action, "details": details, "created_at": details.get("at")})
        ia._db = lambda: Rows([r for r in reversed(self.logged) if r["action"] == ia.CAPTURE_ACTION])
        ia.is_completed = lambda cid: any(r["action"] == ia.INTERVIEW_DONE_ACTION for r in self.logged)
        ia._setting_read = lambda key: self.settings.get(key)
        ia._setting_write = lambda key, value: self.settings.__setitem__(key, value)
        ia._scan_now = lambda cid: self.scan
        ia._scan_stored = lambda cid: self.scan
        ia._knowledge = lambda cid: {}
        ia._sales_answers = lambda cid: dict(self.sales)
        ia._never_say_set = lambda cid: self.never_say
        ia._store_never_say = lambda cid, captured: 0
        ia._what_happens_next = lambda cid, lang: {"text": "NEXT STEP", "card": {"id": 5, "action": "agree_quarter_goals"}}
        ia._consult_open = lambda cid, facts, st: set()                    # the consultant's questions: class TheConsultant
        self.begun, self.work_now = {}, {}
        ia._start_work = lambda cid, lang: dict(self.begun)
        ia._work_state = lambda cid, st: dict(self.work_now) if (st.get("work") or {}) else {}
        ia.agent_alert = lambda agent, lines: self.alerts.extend(lines)

        ca.get_client = lambda cid: {"id": cid, "name": "דן", "business_name": "Shin Sekai"}
        ca.log_communication = lambda cid, direction, channel, text: self.talk.append({"direction": direction, "content": text, "created_at": "2026-12-06T10:00:00"})
        ca.get_communications = lambda cid, limit=40, channel="": list(reversed(self.talk))
        client_journey.connection_status = lambda cid: {"complete": self.connected, "connected": ["website", "store"], "resolved": True}
        client_language.resolve = lambda cid, lang=None: lang or "he"
        conversion_types.get = lambda cid: dict(self.conversion)
        conversion_types.set_types = lambda cid, values: self.conversion.update(types=list(values), confirmed=True) or self.conversion
        feature_catalog.catalog_for_prompt = lambda cid: ""
        intake_reset.cold_start_over = lambda cid: self.cold_ended.append(cid) or True
        intake_reset.since = lambda cid: ""
        manager_initiative.characterization_done = lambda cid, now=None: False
        chat_fallback.alert_handoff = lambda *a, **k: self.alerts.append("handoff")
        ia.model_routing.routed_turn = self._model

    def tearDown(self):
        for mod, name, value in self.saved:
            setattr(mod, name, value)
        ti._block_cache.clear()

    def _model(self, role, call, **kw):
        self.asked.append(kw.get("message"))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def turn(self, message="", reply=None, **fields):
        self.reply = reply if reply is not None else {"reply": fields.pop("says", "תודה. ומה הלאה?"), **fields}
        return ia.start_or_continue(27, message, "he")

    def state(self):
        return self.settings.get("characterization:27") or {}


class WhatIsAskedIsDecidedInCode(Conversation):
    def test_a_cold_start_asks_everything_no_tool_can_know_in_order(self):
        self.never_say, self.conversion = False, {"types": ["form_submit"], "confirmed": False}
        self.assertEqual(ia.open_questions(27), ["what_is_sold", "to_whom", "area_served", "different", "price_range", "budget",
                                                 "margin", "constraints", "contact_channels", "never_say"])
        for key in ia.QUESTION_ORDER:
            self.assertTrue(ia._ask_about(key), key)
            for lang in LANGS:
                text = ia.question_text(key, lang)
                self.assertTrue(text, (key, lang))
                self.assertEqual(text.count("?") + text.count("؟"), 1, (key, lang))      # ONE question, always
        self.assertNotIn("competitors", ia.QUESTION_ORDER)               # found by our research, brought to him later

    def test_what_is_on_file_is_never_asked_again(self):
        self.sales = {"margin_pct": "כ-40%", "marketing_budget": "₪1,000-3,000"}
        ti._forecast_budget = lambda cid: 2000.0                           # the sales chat's budget
        self.brief = "- lead_time: 15 business days [stated]\n"
        ia.store_fields(27, {"to_whom": "חובבי אנימה"}, "קונים אצלנו חובבי אנימה")
        left = ia.open_questions(27)
        for known in ("to_whom", "budget", "margin", "constraints", "contact_channels", "never_say"):
            self.assertNotIn(known, left)
        self.assertEqual(left, ["what_is_sold", "area_served", "different", "price_range"])

    def test_the_sales_chat_is_imported_once_as_the_owners_own_answers(self):
        self.sales = {"area_served": "כל הארץ", "different": "כל זוג מצויר ביד", "price_positioning": "פרימיום", "intro": "קצר"}
        self.assertEqual(ia.import_sales_chat(27), 3)
        fields = ia.captured_facts(27)["fields"]
        self.assertEqual({k: (v["words"], v["basis"]) for k, v in fields.items()},
                         {"area_served": ("כל הארץ", ia.SALES_CHAT), "different": ("כל זוג מצויר ביד", ia.SALES_CHAT),
                          "price_range": ("פרימיום", ia.SALES_CHAT)})
        self.assertEqual(ia.import_sales_chat(27), 0)                     # once
        self.assertEqual(ia.open_questions(27), ["what_is_sold", "to_whom", "budget", "margin", "constraints"])
        # the sales chat asks them (frontend, filter and the knowledge reader stay in step)
        page, flt = _src("dashboard", "onboarding", "index.html"), _src("agents", "question_filter.py")
        for qid in ("area_served", "different", "price_positioning"):
            self.assertIn(f'id:"{qid}"', page)
            self.assertIn(f'"{qid}"', flt)
            block = page[page.index(f"\n  {qid}: {{"):]
            for lang in ("en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, block[:1400], (qid, lang))

    def test_the_figures_of_the_sales_chat_reach_the_agents(self):
        from core import client_knowledge as ck
        lead = {"answers": {"intro": "מוכרים נעליים", "margin_pct": "כ-40%", "average_order_value": "450", "recent_revenue": "כ-20 אלף",
                            "financial_status": "מכסה הוצאות בקושי", "phone": "050", "monthly_profit_goal": "5000"}}
        business = ck._business({"business_name": "x"}, lead, {})
        figures = business["figures_they_gave_us_in_the_sales_chat"]
        self.assertEqual(figures["margin_pct"], "כ-40%")
        self.assertEqual(figures["average_order_value"], "450")
        self.assertIn("monthly_profit_goal", figures)                     # a dynamic financial answer too
        self.assertIn("never ask for any of them again", figures["note"])
        self.assertNotIn("phone", repr(business))                         # contact details stay out
        self.assertNotIn("margin_pct", business["what_they_told_us_in_the_sales_chat"])


class WhoseWordsAFieldHolds(Conversation):
    FINDING = "ראיתי שאתם מוכרים נעליים בעיצוב אישי בהשראת אנימה"

    def test_a_finding_is_stored_only_when_it_was_put_to_the_owner_and_he_answered(self):
        said = ia.confirmed_words({"what_is_sold": self.FINDING}, self.FINDING + ". תפסתי נכון?", "כן בדיוק")
        self.assertEqual(said, {"what_is_sold": self.FINDING})
        self.assertEqual(ia.confirmed_words({"what_is_sold": "מוכרים נעלי ספורט"}, self.FINDING, "כן"), {})    # never said to him
        self.assertEqual(ia.confirmed_words({"what_is_sold": self.FINDING}, "", "כן"), {})                    # nothing was put to him
        self.assertEqual(ia.confirmed_words({"what_is_sold": self.FINDING}, self.FINDING, ""), {})            # he did not answer
        self.assertEqual(ia.confirmed_words({"budget": self.FINDING}, self.FINDING, "כן"), {})                # not a business field

    def test_owner_stated_always_beats_confirmed_whatever_the_order(self):
        ia._store_captured(27, {"confirmed": {"what_is_sold": self.FINDING}}, "כן", self.FINDING)
        self.assertEqual(ia.captured_facts(27)["fields"]["what_is_sold"]["basis"], ia.CONFIRMED)
        ia.store_fields(27, {"what_is_sold": "נעליים מצוירות ביד"}, "אנחנו מוכרים נעליים מצוירות ביד")
        ia._store_captured(27, {"confirmed": {"what_is_sold": self.FINDING}}, "כן", self.FINDING)             # a later confirmation
        field = ia.captured_facts(27)["fields"]["what_is_sold"]
        self.assertEqual((field["words"], field["basis"]), ("נעליים מצוירות ביד", ia.STATED))

    def test_a_correction_is_his_words_not_our_finding(self):
        stored = ia._store_captured(27, {"business": {"what_is_sold": "גם תיקים"}, "confirmed": {"what_is_sold": self.FINDING}},
                                    "לא רק, אנחנו מוכרים גם תיקים", self.FINDING)
        self.assertEqual(stored, 1)
        self.assertEqual(ia.captured_facts(27)["fields"]["what_is_sold"]["basis"], ia.STATED)

    def test_an_answer_the_model_paraphrased_is_kept_as_the_owners_whole_message(self):
        message = "בעיקר צעירים בני 18 עד 30 שאוהבים אנימה"
        ia._store_captured(27, {"business": {"to_whom": "young anime fans"}}, message, "", answered=["to_whom"])
        self.assertEqual(ia.captured_facts(27)["fields"]["to_whom"]["words"], message)

    def test_the_knowledge_and_the_research_mark_a_confirmed_finding_for_what_it_is(self):
        from core import seo_newsite
        knowledge = _src("core", "client_knowledge.py")
        self.assertIn('"characterization_confirmed"', knowledge)
        given = [{"n": 1, "source": f"{seo_newsite.CONFIRMED_SOURCE}: what_is_sold", "text": self.FINDING},
                 {"n": 2, "source": "characterization field, the owner's own words: to_whom", "text": "חובבי אנימה"}]
        out = seo_newsite.clean_characterization({"fields": {"what_is_sold": {"passage": 1, "quote": "נעליים בעיצוב אישי"},
                                                             "to_whom": {"passage": 2, "quote": "חובבי אנימה"}}}, given)["fields"]
        self.assertEqual((out["what_is_sold"]["basis"], out["to_whom"]["basis"]), ("confirmed_by_owner", "stated_by_owner"))


class TheConversation(Conversation):
    def test_the_opening_comes_from_the_scan_and_is_written_once(self):
        out = self.turn(says="עברתי על האתר: 86 מוצרים ו-14 הזמנות ב-30 הימים האחרונים. ראיתי נעליים בעיצוב אישי, תפסתי נכון?")
        self.assertIn("86", out["reply"])
        self.assertFalse(out["complete"])
        self.assertEqual(self.state()["asks"], {"what_is_sold": 1})
        self.assertTrue(self.state()["opened_at"] and self.state()["sales_chat_imported"])
        again = self.turn(says="פתיחה שנייה")                              # the dashboard loaded again
        self.assertEqual((again["reply"], again.get("resumed")), ("", True))
        self.assertEqual(len([t for t in self.talk if t["direction"] == "outbound"]), 1)
        self.assertEqual(len(self.asked), 1)                               # no second model call either

    def test_a_second_opening_arriving_while_the_first_is_being_written_adds_nothing(self):
        # client 27, 2026-12-06: the page's own start and the click on the task both wrote the opening
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        self.settings[ia.OPENING_PREFIX + "27"] = {"at": now.isoformat()}  # the first call is still at work
        out = self.turn(says="פתיחה כפולה")
        self.assertEqual((out["reply"], out.get("in_flight")), ("", True))
        self.assertEqual((len(self.asked), len(self.talk)), (0, 0))        # no model call, nothing written
        # a claim left by a request that died lapses: the client is never left with no opening
        self.settings[ia.OPENING_PREFIX + "27"] = {"at": (now - timedelta(seconds=ia.OPENING_CLAIM_SECONDS + 5)).isoformat()}
        out = self.turn(says="עברתי על האתר. מה אתם מוכרים?")
        self.assertTrue(out["reply"])
        self.assertEqual(len([t for t in self.talk if t["direction"] == "outbound"]), 1)
        page = _src("dashboard", "client", "index.html")
        self.assertIn("if (interviewOpening) return interviewOpening;", page)

    def test_a_number_that_was_never_read_is_not_shown(self):
        out = self.turn(says="ראיתי שיש לכם 4,812 עוקבים ו-86 מוצרים. מה אתם מוכרים?")
        self.assertNotIn("4,812", out["reply"])
        self.assertEqual(out["reply"], ia.OPENING_LEAD["he"] + " " + ia.QUESTIONS["what_is_sold"]["he"])
        self.assertTrue(any("4,812" in line for line in self.alerts))
        self.assertEqual(prescan.unsupported_numbers("86 מוצרים, 14 הזמנות ב-30 יום", SCAN), [])
        self.assertEqual(prescan.unsupported_numbers("₪5,270 הכנסות ו-640 שקל למוצר", SCAN), [])
        self.assertEqual(prescan.unsupported_numbers("יש לכם 500 לקוחות", SCAN), ["500"])
        self.assertEqual(prescan.for_prompt({}), {})                       # nothing read = nothing to speak from

    def test_no_gate_no_opening(self):
        self.connected = False
        out = ia.start_or_continue(27, "", "he")
        self.assertEqual((out["success"], out["code"]), (False, "ERR_INTERVIEW_NOT_READY"))
        self.assertEqual(self.asked, [])

    def test_a_failed_turn_still_asks_the_next_question_in_fixed_words(self):
        out = self.turn(reply=RuntimeError("model down"))
        self.assertTrue(out["success"] and out["degraded"])
        self.assertIn(ia.QUESTIONS["what_is_sold"]["he"], out["reply"])
        self.assertIn("handoff", self.alerts)

    def test_it_ends_when_nothing_is_left_to_ask_not_at_a_number_of_turns(self):
        self.turn(says="פתיחה. מה אתם מוכרים?")
        for n in range(15):                                                # many turns that answer nothing
            out = self.turn("סתם שאלה " + str(n), says="תשובה. ומה אתם מוכרים?")
        self.assertFalse(any(r["action"] == ia.INTERVIEW_DONE_ACTION for r in self.logged))
        self.assertFalse(out["characterised"])

        self.setUp()                                                       # a client who answers
        answers = [("what_is_sold", "business", "נעליים מצוירות ביד", "אנחנו מוכרים נעליים מצוירות ביד"),
                   ("to_whom", "business", "חובבי אנימה", "קונים חובבי אנימה"),
                   ("area_served", "business", "לכל הארץ", "שולחים לכל הארץ"),
                   ("different", "business", "כל זוג מצויר ביד", "כל זוג מצויר ביד"),
                   ("price_range", "business", "פרימיום", "אנחנו פרימיום")]
        self.turn(says="פתיחה. מה אתם מוכרים?")
        for key, kind, words, message in answers:
            out = self.turn(message, says="מעולה. שאלה הבאה?", captured={kind: {key: words}}, answered=[key])
            self.assertFalse(out["characterised"], key)
        self.turn("בערך 1500 בחודש", says="טוב. ומה נשאר לכם ממכירה?", captured={"inputs": {"budget_ils": 1500}}, answered=["budget"])
        self.turn("כ-40 אחוז", says="ברור. וכמה זמן לוקח משלוח?", captured={"inputs": {"margin_pct": 40}}, answered=["margin"])
        out = self.turn("15 עד 25 ימי עסקים", says="תודה, יש לי תמונה.", captured={"inputs": {"lead_time": "15 עד 25 ימי עסקים"}},
                        answered=["constraints"])
        self.assertTrue(out["characterised"] and out["complete"])
        self.assertEqual(out["reply"], "תודה, יש לי תמונה.\n\nNEXT STEP")     # code says what happens next
        self.assertEqual(out["action"], {"id": 5, "action": "agree_quarter_goals"})
        self.assertEqual(len([r for r in self.logged if r["action"] == ia.INTERVIEW_DONE_ACTION]), 1)
        self.assertEqual(self.cold_ended, [27])                            # a cold start ends with the characterization
        self.assertEqual(ti.recorded(27), {"budget_ils": 1500.0, "margin_pct": 40.0, "lead_time": "15 עד 25 ימי עסקים"})
        self.assertEqual(ti.missing(27), [])                               # the goals have what they need, with no card per answer

    def test_a_question_is_asked_twice_at_most_and_a_decline_is_respected(self):
        ia.store_fields(27, {"what_is_sold": "נעליים"}, "נעליים")
        self.turn(says="פתיחה. מי קונה?")
        self.turn("לא יודע מה לענות", says="אין בעיה. מי בדרך כלל קונה?")
        out = self.turn("עזוב", says="בסדר גמור. לאן אתם שולחים?")
        self.assertIn("to_whom", self.state()["let_go"])                   # never a third time
        self.assertEqual(out["open"][0], "area_served")
        self.turn("מעדיף לא להגיד", says="מובן. מה מייחד אתכם?", skipped=["area_served"])
        self.assertIn("area_served", self.state()["let_go"])

    def test_a_client_who_wants_to_stop_is_paused_not_marked(self):
        self.turn(says="פתיחה. מה אתם מוכרים?")
        out = self.turn("אין לי זמן עכשיו", says="אין בעיה, נמשיך אחר כך. רק תגידו לי מה אתם מוכרים?", wants_to_stop=True)
        self.assertEqual(out["reply"], ia.PAUSED["he"])                    # no question to a client who asked to stop
        self.assertTrue(out["complete"] and not out["characterised"])
        self.assertFalse(any(r["action"] == ia.INTERVIEW_DONE_ACTION for r in self.logged))
        self.assertTrue(self.state()["paused"])

    def test_how_customers_reach_them_is_saved_as_they_said_it(self):
        self.conversion = {"types": ["form_submit"], "confirmed": False}
        self.assertEqual(ia._store_channels(27, ["whatsapp", "store"]), 1)
        self.assertEqual(self.conversion, {"types": ["whatsapp_click", "store_sales"], "confirmed": True})
        self.assertEqual(ia._store_channels(27, ["phone"]), 0)             # already his choice: never overwritten here
        self.assertEqual(ia._store_channels(27, []), 0)


class TheConsultant(Conversation):
    """2026-12-07: the conversation of a business consultant - the business before the website, the reviews CHECKED and
    never asked for, the pulse in a sentence, nothing about organic before the budget."""

    def setUp(self):
        super().setUp()
        self.saved += [(ia, n, getattr(ia, n)) for n in ("_reviews_enabled", "_reviews_read", "safe_claude_json_call")]
        ia._consult_open = REAL_CONSULT
        self.reviews = {"available": True, "rating": 4.7, "ratings_count": 132, "google_summary": "", "address": "1 Herzl St",
                        "reviews": [{"stars": 5, "when": "a week ago", "text": "משלוח מהיר ושירות מעולה", "author": "Dana L"},
                                    {"stars": 2, "when": "a month ago", "text": "החבילה איחרה", "author": "Avi K"}]}
        self.read_with, self.payloads = [], []
        ia._reviews_enabled = lambda: True
        ia._reviews_read = lambda cid, query="": self.read_with.append(query) or dict(self.reviews)
        ia.safe_claude_json_call = lambda system, user, **k: self.payloads.append(json.loads(user)) or self.reply

    def _model(self, role, call, **kw):
        self.asked.append(kw.get("message"))
        if isinstance(self.reply, Exception):
            raise self.reply
        return call("model", True)

    def _on_file(self, *keys):
        for key in keys:
            ia.store_fields(27, {key: "תשובה על " + key}, "תשובה על " + key)

    def test_the_business_comes_before_the_website_and_the_money(self):
        self.never_say, self.conversion = False, {"types": ["form_submit"], "confirmed": False}
        order = ia.open_questions(27)
        self.assertEqual(order[0], "site_role")                            # is the site the business at all
        self.assertLess(order.index("strong_weak"), order.index("budget"))
        self.assertLess(order.index("involvement"), order.index("price_range"))
        self.assertNotIn("social_goal", order)                             # only after he said what social brings today
        self._on_file("social")
        self.assertIn("social_goal", ia.open_questions(27))
        self.assertEqual(set(ia.FIELDS), set(ia.BUSINESS_FIELDS) | set(ia.CONSULT_FIELDS))

    def test_an_owner_who_advertises_now_is_not_asked_about_then(self):
        self.assertIn("past_advertising", ia.open_questions(27))
        self.scan = {**SCAN, "sources": {**SCAN["sources"], "advertising": {"spent": 1840.0, "period": "last_30_days"}}}
        self.assertNotIn("past_advertising", ia.open_questions(27))

    def test_the_reviews_are_read_and_said_never_asked_and_never_stored(self):
        self._on_file("site_role", "what_is_sold", "to_whom", "area_served", "strong_weak", "different", "past_advertising")
        out = self.turn(says="עברתי על העסק. בגוגל מפות ראיתי 4.7 מ-132 מדרגים, ובביקורות האחרונות מדברים על משלוח מהיר. זה תואם את מה שאתם רואים?")
        self.assertIn("4.7", out["reply"])                                 # a number we READ is shown
        sent = self.payloads[-1]
        self.assertEqual((sent["google_reviews"]["rating"], sent["google_reviews"]["ratings_count"]), (4.7, 132))
        self.assertEqual(sent["open_questions"][0], {"key": "reviews", "ask": ia.ASK_REVIEWS_READ})
        text = json.dumps(sent, ensure_ascii=False)
        self.assertNotIn("Dana", text)
        self.assertNotIn("Herzl", text)
        kept = json.dumps([self.logged, {k: v for k, v in self.settings.items()}, self.talk], ensure_ascii=False, default=str)
        for word in ("132", "4.7", "משלוח מהיר", "החבילה איחרה"):
            self.assertNotIn(word, kept)                                   # nothing of the read is stored by us: not in the history either
        self.assertEqual(self.talk[-1]["content"], ia.REVIEWS_KEPT["he"])  # he READ the full sentence; the record keeps this line
        self.turn("כן, ועל האיחורים אנחנו עובדים", says="יפה. יש לעסק לוגו?", answered=["reviews"])
        self.assertEqual(ia.captured_facts(27)["fields"]["reviews"]["words"], "כן, ועל האיחורים אנחנו עובדים")   # HIS words
        self.assertNotIn("reviews", ia.open_questions(27))
        for lang in LANGS:                                                 # code's own words never ask how the reviews are
            self.assertNotRegex(ia.QUESTIONS["reviews"][lang], r"מרגישים|חושבים|feel|think|pensez|شعور|относитесь")

    def test_what_the_history_keeps_of_a_reviews_turn(self):
        seen = {"rating": 4.7, "ratings_count": 132}
        reply = "בגוגל מפות יש לכם 4.7 מ-132 מדרגים. בביקורות האחרונות מדברים על משלוח מהיר. זה תואם את מה שאתם רואים?"
        marked = ["בגוגל מפות יש לכם 4.7 מ-132 מדרגים.", "בביקורות האחרונות מדברים על משלוח מהיר."]
        self.assertEqual(ia.for_history(reply, marked, seen, "he", True), ia.REVIEWS_KEPT["he"] + " זה תואם את מה שאתם רואים?")
        self.assertEqual(ia.for_history(reply, [], seen, "he", True), ia.REVIEWS_KEPT["he"])          # nothing marked: the line alone
        self.assertEqual(ia.for_history(reply, marked[1:], seen, "he", True), ia.REVIEWS_KEPT["he"])   # the rating was left in: the line alone
        self.assertEqual(ia.for_history("ומה לגבי הלוגו?", [], seen, "he", False), "ומה לגבי הלוגו?")    # a turn that said nothing of them
        self.assertEqual(ia.for_history(reply, marked, {}, "he", False), reply)                        # no read = an ordinary turn
        self.assertFalse(ia.REVIEWS_RATING_IN_HISTORY)                     # the terms keep the rating out; the owner may turn it on
        saved, ia.REVIEWS_RATING_IN_HISTORY = ia.REVIEWS_RATING_IN_HISTORY, True
        try:
            out = ia.for_history(reply, marked, seen, "he", True)
            self.assertIn("4.7", out)
            self.assertIn("132", out)
            self.assertNotIn("משלוח מהיר", out)                             # the themes are never kept, either way
        finally:
            ia.REVIEWS_RATING_IN_HISTORY = saved
        for table in (ia.REVIEWS_KEPT, ia.REVIEWS_KEPT_RATING):
            self.assertEqual(set(table), set(LANGS))

    def test_a_place_we_did_not_find_is_asked_for_by_name_then_read(self):
        self._on_file("site_role", "what_is_sold", "to_whom", "area_served", "strong_weak", "different", "past_advertising")
        found, self.reviews = self.reviews, {"available": False, "why": "no_site_match", "searched_for": "Shin Sekai"}
        self.turn(says="חיפשתי אתכם בגוגל מפות ולא מצאתי פרופיל שמצביע על האתר. איך העסק נקרא שם?")
        self.assertEqual(self.payloads[-1]["open_questions"][0]["ask"], ia.ASK_REVIEWS_NOT_FOUND)
        self.assertEqual(self.payloads[-1]["google_reviews"], {"state": "not_found", "searched_for": "Shin Sekai"})
        self.reviews = found
        self.turn("שין סקאי נעליים תל אביב", says="תודה, בודק.", captured={"google_profile": "שין סקאי נעליים תל אביב"}, answered=["reviews"])
        self.assertEqual(self.state()["reviews_query"], "שין סקאי נעליים תל אביב")
        self.assertIn("reviews", ia.open_questions(27, st=self.state()))    # a name is not his view: the item stays open
        self.turn("אוקיי", says="מצאתי: 4.7 מ-132 מדרגים. תואם?")
        self.assertEqual(self.read_with[-1], "שין סקאי נעליים תל אביב")
        self.assertEqual(self.payloads[-1]["google_reviews"]["rating"], 4.7)

    def test_a_read_that_failed_drops_the_item_and_asks_nothing_about_reviews(self):
        self._on_file("site_role", "what_is_sold", "to_whom", "area_served", "strong_weak", "different", "past_advertising")
        self.reviews = {"available": False, "why": "failed"}
        self.turn(says="עברתי על העסק. יש לכם לוגו שאתם שלמים איתו?")
        self.assertEqual(self.state()["reviews_unreadable"], "failed")
        self.assertEqual(self.payloads[-1]["open_questions"][0]["key"], "logo")
        self.assertEqual(self.payloads[-1]["google_reviews"], {})
        ia._reviews_enabled = lambda: False                                # and with no key at all the item never exists
        self.settings.clear()
        self.assertNotIn("reviews", ia.open_questions(27))

    def test_the_pulse_is_one_sentence_and_costs_no_question(self):
        self.turn(says="פתיחה. האתר מוכר או כרטיס ביקור?")
        for n in range(1, 7):
            before = dict(self.state().get("asks") or {})
            self.turn(f"הודעה {n}", says="תגובה. ושאלה?")
            self.assertEqual(self.payloads[-1]["pulse"], n == ia.PULSE_TURNS[0], n)
        self.assertEqual(self.state()["asks"], before)                     # the pulse turn asked no item

    def test_nothing_about_organic_before_the_budget_and_once_after(self):
        self.turn(says="פתיחה. האתר מוכר?")
        self.turn("האתר מוכר", says="טוב. מה התקציב?")
        self.assertEqual((self.payloads[-1]["budget_on_file"], self.payloads[-1]["say_organic"]), (False, False))
        self.turn("בערך 1500 בחודש", says="ברור.", captured={"inputs": {"budget_ils": 1500}}, answered=["budget"])
        self.turn("כן", says="עם תקציב כזה עובדים על מעט ביטויים, לא עשרות. המספר המדויק יגיע עם הדוח.")
        self.assertEqual((self.payloads[-1]["budget_on_file"], self.payloads[-1]["say_organic"]), (True, True))
        self.turn("הבנתי", says="מעולה.")
        self.assertFalse(self.payloads[-1]["say_organic"])                 # said once

    def test_the_research_starts_at_the_opening_and_he_talks_about_it(self):
        self.begun = {"keyword_research": "started"}
        out = self.turn(says="עברתי על העסק. בזמן שאנחנו מדברים כבר מתכוננת בדיקה של מה שמחפשים בתחום שלכם. האתר מוכר?")
        self.assertEqual(self.payloads[-1]["work"], {"keyword_research": "started"})
        self.assertTrue(self.state()["work"]["keyword_research"])
        self.assertIsNone(out["action"])                                   # no card comes of it
        self.work_now = {"keyword_research": "running"}
        self.turn("האתר מוכר", says="מעולה.")
        self.assertEqual(self.payloads[-1]["work"], {"keyword_research": "running"})
        self.begun = {"keyword_research": "started"}                       # a second opening never starts it twice
        self.assertEqual(len([1 for p in self.payloads if p["work"].get("keyword_research") == "started"]), 1)

    def test_nothing_started_means_he_says_nothing_about_work(self):
        self.turn(says="עברתי על העסק. האתר מוכר?")
        self.assertEqual(self.payloads[-1]["work"], {})
        self.assertNotIn("work", self.state())
        self.assertEqual(ia.OPENING_WORK, {"keyword_research": "advance_organic_plan"})    # the paid audit is never here
        self.assertIn("advance_organic_plan", __import__("core.agent_actions", fromlist=["x"]).IN_PACKAGE)

    def test_what_the_consultant_is_told(self):
        prompt = " ".join(ia.INTERVIEW_SYSTEM.split())
        for rule in ("SOMEONE ELSE IS FLYING", "keep him comfortable", "simplest words a person uses, never in ours",
                     "no number of turns to hit", "THE BUSINESS, NOT THE WEBSITE", "DATA AT THE MOMENT IT LANDS", "A COMPLIMENT, WHEN IT IS REAL",
                     "Nothing real to compliment = no compliment", "YOU CHECK, YOU NEVER ASK", "Never ask an owner how his reviews are",
                     "Say NOTHING about organic results, quantities or expectations before the budget is on file",
                     "you give NO count of phrases, no position and no timeline", "we cannot read his social accounts yet",
                     "Never ask him to approve, choose or decide anything in this conversation",
                     "Asking what he would WANT is not a promise", "he is a partner all the way through the reports"):
            self.assertIn(rule, prompt, rule)
        for key in ia.CONSULT_FIELDS:
            self.assertIn(key, prompt, key)
            if key != "reviews":
                self.assertTrue(ia.ASK_ABOUT[key], key)
        self.assertIn("printing business cards, branded clothing", ia.ASK_ABOUT["involvement"])
        self.assertIn("never a pitch", ia.ASK_ABOUT["logo"])
        self.assertIn("the material then comes from him", ia.ASK_ABOUT["media"])
        self.assertIn("never a promise", ia.ASK_ABOUT["social_goal"])

    def test_the_scan_knows_if_there_is_a_logo_and_which_networks_the_site_links_to(self):
        saved = {n: getattr(prescan, n) for n in ("_logo_files", "_site_connection", "_site_public", "_site_content")}
        try:
            prescan._logo_files = lambda cid: {"color": "file-1"}
            self.assertEqual(prescan.read_brand(27), {"logo_on_file": True})
            prescan._logo_files = lambda cid: {}
            self.assertEqual(prescan.read_brand(27), {"logo_on_file": False})
            prescan._site_connection = lambda cid: ("https://shin-sekai.co.il", "", "")
            prescan._site_public = lambda site: {"available": True, "title": "Shin Sekai", "social_links": ["instagram", "facebook"]}
            self.assertEqual(prescan.read_site(27)["links_to_social"], ["instagram", "facebook"])
            self.assertIn("brand", prescan.QUICK)
        finally:
            for name, value in saved.items():
                setattr(prescan, name, value)


class FiguresFromHisOwnMessage(Conversation):
    def test_a_number_is_recorded_only_when_his_message_states_one(self):
        self.assertTrue(ia.number_stated(1500, "בערך 1,500 שקל בחודש"))
        self.assertTrue(ia.number_stated(3000, "3k בחודש"))
        self.assertTrue(ia.number_stated(33, "נשאר לנו כשליש"))
        self.assertTrue(ia.number_stated(3000, "שלושת אלפים שקל"))
        self.assertFalse(ia.number_stated(1500, "לא יודע, תציע אתה"))
        self.assertFalse(ia.number_stated("הרבה", "הרבה"))
        self.assertEqual(ia.store_inputs(27, {"budget_ils": 1500}, "לא יודע, תציע אתה"), 0)       # the model's own number
        self.assertEqual(ti.recorded(27), {})
        # an impossible margin is left out and never costs him the figure beside it
        self.assertEqual(ia.store_inputs(27, {"budget_ils": 1500, "margin_pct": 250}, "1500 בחודש, מרווח 250"), 1)
        self.assertEqual(ti.recorded(27), {"budget_ils": 1500.0})
        self.assertEqual(ia.store_inputs(27, {"seasonality": "חזק בחגים"}, "אנחנו חזק בחגים"), 1)
        self.assertEqual(ti.recorded(27), {"budget_ils": 1500.0, "seasonality": "חזק בחגים"})
        self.assertEqual(self.inputs_store[27]["history"][-1]["by"], "client_stated")

    def test_the_managers_chat_records_the_same_way_and_then_offers_the_goals(self):
        src = _src("agents", "support_agent.py")
        for needle in ("def _keep_target_inputs(", "interview_agent.store_inputs(client_id, said, message)",
                       "def _then_the_goals(", "quarter_goals_actions.offer(", '"target_inputs_heard": {},'):
            self.assertIn(needle, src)
        self.assertNotIn("inputs_ready", _src("core", "quarter_goals_actions.py"))                # no magic word any more


class InsideThePackage(unittest.TestCase):
    """Research is inside what the client bought: it starts when it is proposed. A decision still waits for him."""

    def test_the_class_and_what_the_model_is_told(self):
        from core import agent_actions as aa
        self.assertEqual(aa.IN_PACKAGE, {"advance_organic_plan", "build_seo_report", "competitor_digest", "write_google_strategy",
                                         "build_google_report"})
        for name in aa.IN_PACKAGE:
            self.assertIn(name, aa.ACTIONS, name)
            self.assertEqual(aa.ACTIONS[name]["approver"], "client", name)
        for kept in ("approve_organic_keywords", "agree_quarter_goals", "publish_landing_page", "send_outreach_email",
                     "approve_content_plan", "publish_youtube_from_media", "configure_conversion"):
            self.assertNotIn(kept, aa.IN_PACKAGE, kept)                    # a decision, or something that leaves the system
        self.assertEqual(set(aa.IN_PACKAGE_STARTED), set(LANGS))
        self.assertEqual(set(aa.ACTIONS["advance_organic_plan"]["started"]), set(LANGS))
        src = _src("core", "agent_actions.py")
        self.assertIn('decided_by="system" if in_package else "client"', src)
        self.assertIn("and not _approve_blocked(spec, client_id)", src)

    def test_no_card_asks_the_client_to_type_a_word(self):
        from core import agent_actions as aa, organic_plan, target_inputs
        spec = aa.ACTIONS["advance_organic_plan"]
        texts = [spec["what"], spec["started"], spec["refusals"]["error"], organic_plan.TEXT["ready"],
                 aa.ACTIONS["record_target_inputs"]["done"]] + list(target_inputs.QUESTIONS.values())
        for table in texts:
            for lang in LANGS:
                self.assertNotRegex(table[lang], r"כתבו לי|כתבו \"|[Ww]rite \"|Écrivez «|اكتبوا \"|Напишите «", (lang, table[lang][:40]))
        # "no one can promise a position" is said once, in the report - not on every card before it
        for name in ("advance_organic_plan", "approve_organic_keywords", "build_seo_report"):
            self.assertNotIn("להבטיח מיקום", aa.ACTIONS[name]["what"]["he"], name)
        self.assertEqual(aa.ACTIONS["approve_organic_keywords"].get("then"), "agree_quarter_goals")

    def test_the_voice_and_the_rule_reach_every_prompt(self):
        from core import governance, manager_identity
        voice = manager_identity.MANAGER_VOICE
        for needle in ("WHO DECIDES WHAT", "NEVER ask permission", "A queue of approvals is not service", "HONESTY", "Humour"):
            self.assertIn(needle, voice)
        self.assertNotIn("{", voice)                                       # pasted into .format()-ed prompts
        self.assertIn("THREE KINDS OF WORK", governance.WIRING_RULE)
        self.assertIn("STARTS AT ONCE", _src("agents", "support_agent.py"))


class ItStartsWhenProposed(unittest.TestCase):
    """The real propose(): an in-package action is stored RUNNING, started by the system, with no card to approve."""
    NAME = "competitor_digest"

    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from test_chat_approvals import Base
        from core import agent_actions as aa
        self.aa, self.base = aa, Base("setUp")
        self.base.setUp()
        self.saved_spec, self.saved_bg, self.saved_own = aa.ACTIONS[self.NAME], aa._execute_in_background, aa.run_in_own_request
        self.started = []
        aa.ACTIONS[self.NAME] = {k: v for k, v in {**self.saved_spec, "params": {}, "internal_only": False}.items()
                                 if k not in ("prepare", "validate_stored", "available", "approve_blocked")}
        aa._execute_in_background = lambda row, spec, params, actor, client, lang: self.started.append(row["id"])
        aa.run_in_own_request = lambda row, actor: False

    def tearDown(self):
        aa = self.aa
        aa.ACTIONS[self.NAME], aa._execute_in_background, aa.run_in_own_request = self.saved_spec, self.saved_bg, self.saved_own
        self.base.tearDown()

    def propose(self, actor_origin="client_chat"):
        return self.aa.propose(27, actor_origin, self.saved_spec.get("personas", ("general",))[0], {"name": self.NAME, "params": {}}, by_code=True)

    def test_no_card_to_approve_and_never_two_runs(self):
        import time
        out = self.propose()
        self.assertEqual(out.get("status"), "running", out)
        row = self.aa._get(out["card"]["id"])
        self.assertEqual((row["status"], row["decided_by"]), ("running", "system"))
        self.assertTrue(out["notice"])                                     # the client reads that it STARTED
        self.assertNotRegex(out["notice"], r"לאשר|אישור|\?")               # never an offer, never a question
        for _ in range(50):
            if self.started:
                break
            time.sleep(0.02)
        self.assertEqual(self.started, [row["id"]])
        again = self.propose()                                             # asked again while it runs: the same run
        self.assertEqual(again["card"]["id"], row["id"])
        self.assertEqual(len(self.base.db.tables[self.aa.TABLE]), 1)


class TheScan(unittest.TestCase):
    def setUp(self):
        self.saved = {n: getattr(prescan, n) for n in ("_read", "_write", "_delete", "READERS")}
        self.store = {}
        prescan._read = lambda cid: self.store.get(cid, {})
        prescan._write = lambda cid, value: self.store.__setitem__(cid, value)
        prescan._delete = lambda cid: self.store.pop(cid, None)

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(prescan, name, value)

    def test_a_source_that_fails_is_left_out_and_named(self):
        def broken(cid):
            raise RuntimeError("down")
        prescan.READERS = {**{n: (lambda cid: {}) for n in prescan.QUICK + prescan.SLOW},
                           "store": lambda cid: {"orders_30d": 14}, "search": broken, "market": lambda cid: {"summary": "x"}}
        scan = prescan.run(27, quick=True)
        self.assertEqual((scan["sources"], scan["failed"], scan["full"]), ({"store": {"orders_30d": 14}}, ["search"], False))
        self.assertEqual(self.store[27]["sources"], {"store": {"orders_30d": 14}})
        self.assertNotIn("search", prescan.for_prompt(scan))               # not read = not there to speak from
        full = prescan.run(27, quick=False)
        self.assertEqual((full["sources"]["market"], full["full"]), ({"summary": "x"}, True))
        self.assertEqual(prescan.run(27, quick=True)["sources"]["market"], {"summary": "x"})   # a quick re-read keeps the web search

    def test_fresh_is_used_and_old_is_read_again(self):
        calls = []
        prescan.READERS = {**{n: (lambda cid: {}) for n in prescan.QUICK + prescan.SLOW},
                           "store": lambda cid: calls.append(1) or {"orders_30d": 1}}
        prescan.get(27)
        prescan.get(27)
        self.assertEqual(len(calls), 1)
        self.store[27]["at"] = (datetime.now(timezone.utc) - timedelta(hours=prescan.MAX_AGE_HOURS + 1)).isoformat()
        prescan.get(27)
        self.assertEqual(len(calls), 2)
        self.assertTrue(prescan.forget(27))
        self.assertEqual(prescan.stored(27), {})

    def test_it_only_reads(self):
        src = _src("core", "prescan.py")
        import re
        writes = set(re.findall(r'table\("([a-z_]+)"\)\.(delete|update|upsert|insert)', src))
        self.assertEqual(writes, {("app_settings", "delete"), ("app_settings", "upsert")})       # its own row, nothing else
        self.assertNotRegex(src, r"import[^\n]*dataforseo|dataforseo_connector\.|dataforseo_budget\.")   # the paid research stays AFTER the conversation
        for name in ("client_deletion.py", "deletion_guard.py"):
            for prefix in ("prescan:", "characterization:"):
                self.assertIn(prefix, _src("core", name), (name, prefix))


class TheTaskStaysUntilTheConversationHappened(Conversation):
    """Client 27, 2026-12-06: the home task vanished at the click and nothing was said."""

    def _nothing_to_ask(self):
        saved = ia.open_questions
        ia.open_questions = lambda *a, **k: []
        self.addCleanup(lambda: setattr(ia, "open_questions", saved))

    def test_everything_on_file_does_not_end_it_at_the_opening(self):
        self._nothing_to_ask()
        out = self.turn(says="זה מה שהבנתי על העסק. דייקתי?")
        self.assertFalse(out["complete"])
        self.assertFalse(out["characterised"])
        self.assertEqual(out["open"], [ia.PICTURE])
        self.assertTrue(out["reply"])
        self.assertFalse(ia.is_completed(27))                       # the home task is still there
        out = self.turn("כן, מדויק")
        self.assertTrue(out["characterised"])                       # he took part: now it ends
        self.assertTrue(ia.is_completed(27))

    def test_a_failed_opening_with_nothing_to_ask_still_asks(self):
        self._nothing_to_ask()
        out = self.turn(reply=RuntimeError("down"))
        self.assertIn(ia.QUESTIONS[ia.PICTURE]["he"], out["reply"])
        self.assertFalse(ia.is_completed(27))

    def test_a_click_is_never_answered_with_silence(self):
        first = self.turn()
        self.assertTrue(first["reply"])
        again = ia.start_or_continue(27, "", "he")                  # the page merely loaded again
        self.assertEqual(again["reply"], "")
        written = len(self.talk)
        calls = len(self.asked)
        click = ia.start_or_continue(27, "", "he", resume=True)     # he clicked the task
        self.assertIn(ia.RESUME["he"], click["reply"])
        self.assertIn(ia.question_text(click["open"][0], "he"), click["reply"])
        self.assertEqual(len(self.talk), written + 1)               # written into the thread he sees
        self.assertEqual(len(self.asked), calls)                    # no model call
        self.assertFalse(click["complete"])
        self.assertNotIn("paused", self.state())

    def test_the_page_sends_the_click_and_changes_the_task_only_on_the_servers_word(self):
        with open(os.path.join(ROOT, "dashboard", "client", "index.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("() => startInterview(true), true));", page)
        self.assertIn("if (state && state.success && !state.data.completed) startInterview();", page)
        turn = page.split("async function interviewTurn(", 1)[1].split("\nasync function ", 1)[0]
        self.assertIn("resume: !!resume", turn)
        self.assertIn("if (body.data.characterised && typeof loadHomeFocus === 'function') loadHomeFocus();", turn)
        self.assertIn("if (resume) showNotice(uallakI18n.t('invite_failed'), 'warn');", turn)
        with open(os.path.join(ROOT, "core", "api_server.py"), encoding="utf-8") as f:
            self.assertIn("start_or_continue(client_id, req.message, req.language, resume=bool(req.resume))", f.read())


if __name__ == "__main__":
    unittest.main()
