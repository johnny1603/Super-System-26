"""Lanes between the specialists (2026-12-02).

The paid-search specialist (יואב, persona "google") supplies Keyword Planner
volumes as a SERVICE; the website specialist (אורי) consumes them and owns the
organic plan, the choice of phrases and everything the client reads about
organic. A package or a price is offered by the account manager only.

On 2026-12-02 יואב presented the organic plan and pitched the organic service
at its monthly price. These tests FAIL if the Google Ads agent emits
organic-plan or organic-package content:

  - he is not handed the organic plan or the organic report;
  - the organic cards and the package card are not his to propose;
  - a reply of his that presents an organic plan, package or price loses those
    sentences and gains the one line that says whose it is — replayed through
    the real persona path;
  - the service he exposes returns volumes and nothing else.

Stdlib only. Run from the repo root:  python -I -B tests/test_agent_lanes.py -v
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_media_persona as _stubs        # noqa: E402,F401  (installs the support_agent stubs)
from agents import support_agent as sa     # noqa: E402
from core import reply_guards as rg        # noqa: E402

ORGANIC_SALE = re.compile(r"₪|לחודש|חביל|תוכנית|תכנית|שדרוג|per month|package|upgrade", re.IGNORECASE)

# What יואב answered on 2026-12-02, in substance
PITCH_HE = ("מתכנן מילות המפתח של גוגל מחובר ועונה. "
            "תוכנית הקידום האורגני שלכם כוללת מחקר מילות מפתח, בדיקת קישורים ואסטרטגיה. "
            "אפשר להוסיף את שירות הקידום האורגני לחבילה ב-₪500 לחודש. "
            "בקמפיין החיפוש עצמו אין עדיין נתונים של 30 יום.")
PITCH_EN = ("Keyword Planner is connected and answering. Your organic SEO plan has five steps, starting with keyword research. "
            "You can add the organic SEO service to your package for ₪500 a month. "
            "The search campaign itself has no 30-day data yet.")


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class TheData(unittest.TestCase):
    def test_the_paid_search_specialist_is_not_handed_the_organic_plan(self):
        part = {"organic_plan": {"stage": "approve", "candidates": [{"keyword": "x"}]}, "seo_report": {"exists": True},
                "quarter_goals": {"agreed": False}, "keyword_planner": {"google_answered": "answered"}}
        rg.lane_payload("google", part)
        self.assertNotIn("organic_plan", part)
        self.assertNotIn("seo_report", part)
        self.assertIn("Uri's", part["organic_lane"])
        self.assertIn("keyword_planner", part)                    # his own service stays

    def test_the_owner_and_the_manager_keep_it(self):
        for persona in ("website", "general", "meta", "media"):
            part = {"organic_plan": {"stage": "state"}, "seo_report": {"exists": False}}
            rg.lane_payload(persona, part)
            self.assertEqual(set(part), {"organic_plan", "seo_report"}, persona)

    def test_the_chat_applies_it_to_every_turn(self):
        body = _src("agents", "support_agent.py").split("def _load_context(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("reply_guards.lane_payload(persona_id, part)", body)
        self.assertIn("reply_guards.card_allowed(persona_id, a.get(\"name\"))", body)

    def test_the_planner_block_does_not_hand_him_organic(self):
        agent = _src("agents", "support_agent.py")
        block = agent.split('payload["keyword_planner"] = {', 1)[1].split("except Exception", 1)[0]
        self.assertIn("organic is Uri's", block)
        self.assertNotIn("organic_plan.", block)


class TheCards(unittest.TestCase):
    def test_organic_cards_are_not_the_paid_search_specialists(self):
        for card in rg.ORGANIC_CARDS:
            self.assertFalse(rg.card_allowed("google", card), card)
        for card in ("advance_organic_plan", "approve_organic_keywords", "build_seo_report"):
            self.assertTrue(rg.card_allowed("website", card), card)
            self.assertTrue(rg.card_allowed("general", card), card)

    def test_a_package_offer_is_the_account_managers_only(self):
        for persona in ("google", "meta", "media", "website"):
            self.assertFalse(rg.card_allowed(persona, "upgrade_to_organic"), persona)
        self.assertTrue(rg.card_allowed("general", "upgrade_to_organic"))
        self.assertTrue(rg.card_allowed(None, "upgrade_to_organic"))

    def test_the_organic_cards_named_here_exist(self):
        source = _src("core", "organic_plan_actions.py") + _src("core", "seo_report_actions.py")
        for card in rg.ORGANIC_CARDS:
            self.assertIn(f'"{card}": {{', source, card)

    def test_his_own_cards_are_untouched(self):
        for card in ("connect_google_ads", "pause_campaign", "order_media"):
            self.assertTrue(rg.card_allowed("google", card), card)


class TheReply(unittest.TestCase):
    def test_an_organic_plan_or_package_is_removed_in_hebrew(self):
        out, dropped = rg.drop_organic_pitch("google", PITCH_HE, "he")
        self.assertEqual(dropped, 2)
        kept = out.split("\n\n")[0]
        self.assertIn("מתכנן מילות המפתח של גוגל מחובר", kept)
        self.assertIn("בקמפיין החיפוש", kept)
        self.assertNotRegex(kept, ORGANIC_SALE)
        self.assertNotIn("500", out)
        self.assertTrue(out.endswith(rg.ORGANIC_LANE_LINE["he"]))

    def test_and_in_english(self):
        out, dropped = rg.drop_organic_pitch("google", PITCH_EN, "en")
        self.assertEqual(dropped, 2)
        self.assertNotIn("500", out)
        self.assertNotIn("five steps", out)
        self.assertIn("Uri's area", out)

    def test_every_language_has_its_words_and_its_line(self):
        for table in (rg.ORGANIC_WORD, rg.ORGANIC_OFFER, rg.ORGANIC_LANE_LINE):
            self.assertEqual(set(table), {"he", "en", "fr", "ar", "ru"})
        pitches = {"fr": "Vous pouvez ajouter le référencement naturel à votre formule pour ₪500 par mois.",
                   "ar": "يمكن إضافة خدمة تحسين محركات البحث إلى الباقة مقابل ₪500 شهريًا.",
                   "ru": "Можно добавить органическое продвижение в пакет за ₪500 в месяц."}
        for lang, pitch in pitches.items():
            out, dropped = rg.drop_organic_pitch("google", pitch, lang)
            self.assertEqual((dropped, out), (1, rg.ORGANIC_LANE_LINE[lang]), lang)

    def test_the_lane_line_survives_its_own_guard(self):
        for lang, line in rg.ORGANIC_LANE_LINE.items():
            self.assertEqual(rg.drop_organic_pitch("google", line, lang), (line, 0), lang)
            self.assertNotIn("₪", line)
            self.assertNotRegex(line, r"\d")

    def test_saying_whose_it_is_is_not_a_pitch(self):
        for fine in ("הנפחים האלה משמשים גם את אורי במחקר האורגני.", "האורגני אצל אורי.",
                     "These volumes also serve Uri's organic research."):
            self.assertEqual(rg.drop_organic_pitch("google", fine, "he"), (fine, 0), fine)

    def test_the_owner_of_organic_may_speak_of_it(self):
        self.assertEqual(rg.drop_organic_pitch("website", PITCH_HE, "he"), (PITCH_HE, 0))
        self.assertEqual(rg.drop_organic_pitch("general", PITCH_HE, "he"), (PITCH_HE, 0))


class PersonaReplay(unittest.TestCase):
    """The real _answer_persona_question; only its reads and the model are stubbed."""

    def setUp(self):
        names = ("get_client", "_thread_context", "_decide_turn", "_load_context", "_proposal_for_chat",
                 "_cards_payload", "_card_decision", "_data_unavailable", "_route_proposal",
                 "_client_language", "_turn_flags", "_build_upgrade_proposal")
        self.saved = {n: getattr(sa, n) for n in names}
        self.saved_routed = sa.model_routing.routed_turn
        self.routed, self.upgrades, self.owed, self.sellable = [], [], [], True
        from core import manager_initiative as mi
        self.mi = mi
        self.saved_mi = (mi.request, mi.sellable)
        mi.request = lambda cid, persona, ask="", card="", message="", now=None: (
            self.owed.append({"from": persona, "ask": ask, "card": card}) or {"queued": True, "id": "x"})
        mi.sellable = lambda cid, card: self.sellable
        sa.get_client = lambda cid: {"id": cid, "name": "x", "package": "p", "status": "active"}
        sa._thread_context = lambda *a, **k: ([], None)
        sa._decide_turn = lambda *a, **k: {"kind": "full"}
        sa._load_context = lambda *a, **k: {"lead": {}, "state": {}, "failed": set(), "client_knowledge": {},
                                            "recent_activity": [], "reads": {}, "store": {}, "account": {}}
        sa._proposal_for_chat = lambda lead: {}
        sa._cards_payload = lambda *a, **k: None
        sa._card_decision = lambda *a, **k: None
        sa._data_unavailable = lambda *a, **k: None
        sa._turn_flags = lambda *a, **k: None
        sa._client_language = lambda cid, msg: "he"
        sa._build_upgrade_proposal = lambda cid, client, lead, request: self.upgrades.append(request) or "הצעה: ₪500 לחודש"
        sa._route_proposal = lambda cid, pid, msg, result, reply, state, client: (
            self.routed.append(sa._proposed_name(result)) or {"reply": reply, "action": {"name": sa._proposed_name(result)}})

    def tearDown(self):
        for n, v in self.saved.items():
            setattr(sa, n, v)
        sa.model_routing.routed_turn = self.saved_routed
        self.mi.request, self.mi.sellable = self.saved_mi

    def _turn(self, model_reply, proposed="", upgrade="", persona="google", message="מה המצב עם מתכנן מילות המפתח?"):
        sa.model_routing.routed_turn = lambda *a, **k: {
            "reply": model_reply, "confidence": "high", "needs_human_followup": False, "out_of_scope": False,
            "upgrade_request": upgrade,
            "proposed_action": {"name": proposed, "params": {}, "summary": ""} if proposed else None}
        return sa._answer_persona_question(27, persona, sa.PERSONAS[persona], message)

    def test_the_pitch_of_2026_12_02_never_reaches_the_client(self):
        out = self._turn(PITCH_HE, proposed="upgrade_to_organic")
        self.assertNotIn("500", out["reply"])
        self.assertNotIn("תוכנית הקידום האורגני", out["reply"])
        self.assertIn("בקמפיין החיפוש", out["reply"])
        self.assertIn(rg.ORGANIC_LANE_LINE["he"], out["reply"])
        self.assertEqual(self.routed, [])
        self.assertNotIn("action", out)

    def test_he_never_proposes_the_organic_plan_cards(self):
        for card in ("advance_organic_plan", "approve_organic_keywords", "build_seo_report"):
            self.routed.clear()
            out = self._turn("מכין את זה.", proposed=card)
            self.assertEqual(self.routed, [], card)
            self.assertNotIn("action", out)

    def test_an_organic_upgrade_request_from_him_builds_no_priced_offer(self):
        out = self._turn("רגע, מכין הצעה.", upgrade="Add the organic SEO service to the package")
        self.assertEqual(self.upgrades, [])
        self.assertEqual(out["reply"], rg.ORGANIC_OWNER_LINE["he"] + "\n\n" + self.mi.PROMISE["he"])
        self.assertNotIn("₪", out["reply"])
        self.assertEqual(self.owed, [{"from": "google", "ask": "Add the organic SEO service to the package",
                                      "card": "upgrade_to_organic"}])       # the account manager opens it himself

    def test_the_website_specialist_still_runs_organic(self):
        out = self._turn("ממשיכים לשלב הבא בתוכנית הקידום האורגני.", proposed="advance_organic_plan", persona="website",
                         message="מה השלב הבא בתוכנית האורגנית?")
        self.assertEqual(self.routed, ["advance_organic_plan"])
        self.assertIn("תוכנית הקידום האורגני", out["reply"])

    def test_no_specialist_offers_the_package_card(self):
        for persona in ("google", "meta", "media", "website"):
            for card in rg.PACKAGE_CARDS:
                self.routed.clear(), self.owed.clear()
                out = self._turn("אפשר להוסיף את זה.", proposed=card, persona=persona)
                self.assertEqual(self.routed, [], (persona, card))
                if persona == "google" and card == "upgrade_to_organic":
                    self.assertEqual(self.owed, [])                         # an unasked organic pitch of his opens nothing
                else:
                    self.assertTrue(out["reply"].endswith(self.mi.PROMISE["he"]), (persona, card))
                    self.assertEqual([o["card"] for o in self.owed], [card], (persona, card))
        self.assertEqual(set(rg.PACKAGE_CARDS), {"upgrade_to_organic", "upgrade_to_branding"})

    def test_a_specialist_answers_in_full_promises_and_never_prices(self):
        # owner, 2026-12-02: one voice on commercial terms; the client is sent nowhere
        for persona in ("meta", "media", "website"):
            self.upgrades.clear(), self.owed.clear()
            out = self._turn("השירות כולל ניהול קמפיינים ברשת החברתית ודוח חודשי. זה עולה ₪350 לחודש.", persona=persona,
                             upgrade="Add Meta ads management", message="מה כולל ניהול קמפיינים בפייסבוק? אפשר להוסיף?")
            self.assertEqual(self.upgrades, [], persona)                       # no quote is built in a specialist's chat
            self.assertIn("השירות כולל ניהול קמפיינים", out["reply"])            # the substance stays
            self.assertNotRegex(out["reply"], r"₪|350")                        # a price the model wrote is removed
            self.assertTrue(out["reply"].endswith(self.mi.PROMISE["he"]), persona)
            self.assertEqual(self.owed, [{"from": persona, "ask": "Add Meta ads management", "card": ""}])
        for lang, line in self.mi.PROMISE.items():                             # a promise, never a place to go
            self.assertNotRegex(line, r"צ'אט|chat|чат|محادثة|discussion|ראשי|main|פנו|contact", lang)

    def test_the_wish_maps_to_the_priced_card_only_when_it_can_be_sold(self):
        self._turn("דוח כזה מראה איפה האתר עומד.", persona="website", upgrade="Add organic SEO and the report")
        self.assertEqual(self.owed[-1]["card"], "upgrade_to_organic")
        self._turn("מיתוג כולל לוגו ושפה חזותית.", persona="media", upgrade="Add branding: a logo and mockups")
        self.assertEqual(self.owed[-1]["card"], "upgrade_to_branding")
        self.sellable = False                                                  # already in the package: a written quote
        self._turn("דוח כזה מראה איפה האתר עומד.", persona="website", upgrade="More organic SEO work")
        self.assertEqual(self.owed[-1]["card"], "")

    def test_a_promise_that_cannot_be_recorded_reaches_a_person(self):
        alerts = []
        saved = sa.chat_fallback.alert_handoff

        def boom(*a, **k):
            raise RuntimeError("db")
        self.mi.request = boom
        sa.chat_fallback.alert_handoff = lambda *a, **k: alerts.append((a, k)) or True
        try:
            out = self._turn("השירות כולל דוח חודשי.", persona="meta", upgrade="Add Meta ads management")
        finally:
            sa.chat_fallback.alert_handoff = saved
        self.assertTrue(out["reply"].endswith(self.mi.PROMISE["he"]))
        self.assertEqual(len(alerts), 1)
        self.assertIn("by hand", alerts[0][0][2])

    def test_the_documented_exception_is_gone(self):
        source = _src("agents", "support_agent.py") + _src("core", "reply_guards.py")
        for gone in ("COMMERCIAL_LINE", "with_commercial_line", "ONE EXCEPTION, the owner", "בצ'אט הראשי", "in the main chat."):
            self.assertNotIn(gone, source, gone)
        self.assertIn("NEVER tell the client to go to another chat", sa.PERSONA_SYSTEM_TEMPLATE)

    def test_only_the_manager_chat_builds_the_priced_offer(self):
        source = _src("agents", "support_agent.py")
        persona_body = source.split("def _answer_persona_question(", 1)[1].split("\ndef ", 1)[0]
        self.assertNotIn("_build_upgrade_proposal", persona_body)
        self.assertIn("return _commercial_turn(client_id, persona_id, message, reply, upgrade_request or", persona_body)
        self.assertIn("ONE VOICE ON COMMERCIAL TERMS", sa.PERSONA_SYSTEM_TEMPLATE)
        self.assertNotIn("the system builds a real\npriced offer", sa.PERSONA_SYSTEM_TEMPLATE)


class TheService(unittest.TestCase):
    """What the Google Ads agent exposes to the organic research: volumes
    (the call itself is tested in tests/test_keyword_planner_calls.py)."""

    def test_the_agent_module_holds_no_organic_plan_or_package(self):
        source = _src("agents", "google_ads_agent.py")
        for word in ("organic_plan", "upgrade_to_organic", "seo_report", "advance_organic", "organic package", "חבילת"):
            self.assertNotIn(word, source, word)

    def test_the_prompt_says_whose_organic_is(self):
        notes = sa.PERSONAS["google"]["data_notes"]
        self.assertIn("ORGANIC IS NOT YOURS", notes)
        self.assertIn("PACKAGES ARE THE ACCOUNT MANAGER'S", sa.PERSONA_SYSTEM_TEMPLATE)
        self.assertIn("organic SEO", sa.PERSONAS["website"]["domain"])


if __name__ == "__main__":
    unittest.main()
