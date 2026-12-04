"""A claim about the state of the world is guarded like a claim about money (core/state_claims).

Client 27, 2026-12-04: the account manager opened a priced card by himself and
wrote "the site is live and the Google and Meta campaigns are running". There
was no campaign. Nothing in his data said so - he composed it from what was
bought, connected and planned.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import state_claims as sc        # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def state(google="none", meta="not_connected", site="live"):
    def c(s):
        return {"state": s, "running": 1 if s == "running" else 0, "paused": 1 if s == "paused_only" else 0}
    return {"site": site, "campaigns": {"google": c(google), "meta": c(meta)}}


THE_SENTENCE = "האתר כבר באוויר והקמפיינים בגוגל ובמטא רצים"


class WhatIsSeen(unittest.TestCase):
    def setUp(self):
        self.saved, self.saved_fetch = sc._section, sc._fetch_site
        self.sections, self.fetched, self.site_status = {}, [], 200
        sc._site_checks.clear()

        def fetch(url):
            self.fetched.append(url)
            if isinstance(self.site_status, Exception):
                raise self.site_status
            return self.site_status
        sc._fetch_site = fetch

        def section(client_id, name):
            value = self.sections.get(name)
            if isinstance(value, Exception):
                raise value
            return value
        sc._section = section

    def tearDown(self):
        sc._section, sc._fetch_site = self.saved, self.saved_fetch
        sc._site_checks.clear()

    def test_a_site_is_live_only_when_it_answers_a_real_visit(self):
        # the owner, 2026-12-05: connected is our access to the site, not the site
        self.sections = {"website": {"connected": True, "site_url": "https://noa-shoes.co.il"}}
        self.assertEqual(sc.seen(27)["site"], "live")
        self.assertEqual(self.fetched, ["https://noa-shoes.co.il"])
        self.assertEqual(sc.seen(27)["site"], "live")
        self.assertEqual(len(self.fetched), 1)                                   # remembered: three messages, one request
        for failure in (503, 404, TimeoutError("slow"), ConnectionError("down")):
            sc._site_checks.clear()
            self.site_status = failure
            seen = sc.seen(27)
            self.assertEqual(seen["site"], "not_live", failure)                  # connected and not answering = not live
            self.assertEqual(sc.guard("האתר באוויר.", seen)[1][0]["claims"], ["site_live"])
            self.assertIn("NOT answer", sc.block(seen)["website"])

    def test_a_connected_site_with_no_address_to_visit_is_not_live(self):
        self.sections = {"website": {"connected": True, "site_url": ""}}
        self.assertEqual((sc.seen(27)["site"], self.fetched), ("not_live", []))
        self.assertFalse(sc.site_answers("ftp://x.example"))
        self.assertFalse(sc.site_answers(None))
        self.assertIn("timeout=SITE_CHECK_SECONDS", _src("core", "state_claims.py"))

    def test_each_state_is_read_from_the_platform_list(self):
        self.sections = {"website": {"connected": True, "site_url": "https://noa-shoes.co.il"},
                         "google_campaigns": {"connected": True, "count_by_status": {"PAUSED": 2}},
                         "meta_campaigns": {"connected": True, "count_by_status": {"ACTIVE": 1, "PAUSED": 3}}}
        seen = sc.seen(27)
        self.assertEqual(seen["site"], "live")
        self.assertEqual(seen["campaigns"]["google"], {"state": "paused_only", "running": 0, "paused": 2})
        self.assertEqual(seen["campaigns"]["meta"], {"state": "running", "running": 1, "paused": 3})
        self.assertFalse(sc.campaigns_running(seen, "google"))
        self.assertTrue(sc.campaigns_running(seen, "meta"))
        self.assertTrue(sc.running_now(27, "meta"))
        self.assertFalse(sc.running_now(27, "google"))

    def test_connected_with_nothing_in_it_and_not_connected(self):
        self.sections = {"website": {"connected": False}, "google_campaigns": {"connected": True, "count_by_status": {}},
                         "meta_campaigns": {"connected": False}}
        seen = sc.seen(27)
        self.assertEqual((seen["site"], seen["campaigns"]["google"]["state"], seen["campaigns"]["meta"]["state"]),
                         ("not_connected", "none", "not_connected"))

    def test_what_could_not_be_read_is_not_known_and_never_running(self):
        self.sections = {"website": RuntimeError("x"), "google_campaigns": None,
                         "meta_campaigns": {"connected": True, "needs_reconnect": True}}
        seen = sc.seen(27)
        self.assertEqual((seen["site"], seen["campaigns"]["google"]["state"], seen["campaigns"]["meta"]["state"]),
                         ("unknown", "unknown", "unknown"))
        self.assertFalse(sc.campaigns_running(seen))
        self.sections["google_campaigns"] = RuntimeError("x")
        self.assertFalse(sc.running_now(27, "google"))
        block = sc.block(seen)
        self.assertIn("say nothing about it", block["google_campaigns"])
        self.assertIn("say nothing about it", block["website"])

    def test_the_prompt_block_says_paused_is_not_running(self):
        block = sc.block(state(google="paused_only", meta="none"))
        self.assertIn("NONE is running", block["google_campaigns"])
        self.assertIn("no campaign exists", block["meta_campaigns"])
        self.assertIn("paused is not running", sc.RULE)
        self.assertIn("ONLY", sc.RULE)


class TheCheck(unittest.TestCase):
    def test_the_sentence_client_27_read_is_removed(self):
        text = f"שמעתי מאורי, ולקחתי את זה אליי. {THE_SENTENCE}. ההצעה למטה."
        clean, removed = sc.guard(text, state())
        self.assertEqual(clean, "שמעתי מאורי, ולקחתי את זה אליי. ההצעה למטה.")
        self.assertEqual(removed[0]["claims"], ["google_campaigns_running", "meta_campaigns_running"])

    def test_it_stands_only_when_every_platform_it_names_is_seen_running(self):
        self.assertEqual(sc.guard(THE_SENTENCE + ".", state("running", "running"))[1], [])
        self.assertEqual(sc.guard(THE_SENTENCE + ".", state("running", "none"))[1][0]["claims"], ["meta_campaigns_running"])
        self.assertEqual(sc.guard("הקמפיינים רצים.", state("none", "running"))[1], [])       # no platform named: any one
        self.assertEqual(sc.guard("הקמפיינים רצים.", state("paused_only", "none"))[1][0]["claims"], ["campaigns_running"])

    def test_a_site_said_to_be_live_needs_a_site(self):
        self.assertEqual(sc.guard("האתר באוויר.", state(site="not_connected"))[1][0]["claims"], ["site_live"])
        self.assertEqual(sc.guard("האתר באוויר.", state(site="unknown"))[1][0]["claims"], ["site_live"])
        self.assertEqual(sc.guard("האתר באוויר.", state(site="connected"))[1][0]["claims"], ["site_live"])   # connected is not live
        self.assertEqual(sc.guard("האתר באוויר.", state(site="not_live"))[1][0]["claims"], ["site_live"])
        self.assertEqual(sc.guard("האתר באוויר.", state(site="live"))[1], [])

    def test_five_languages(self):
        for sentence in ("The campaigns are running.", "Your Google ads are live.", "Les campagnes sont en ligne.",
                         "الحملات تعمل الآن.", "Кампании работают.", "הקמפיין בגוגל פעיל."):
            self.assertTrue(sc.guard(sentence, state("paused_only", "none"))[1], sentence)
            self.assertEqual(sc.guard(sentence, state("running", "running"))[1], [], sentence)

    def test_a_denial_a_plan_and_a_question_are_not_claims(self):
        for sentence in ("הקמפיינים עוד לא רצים.", "כשהקמפיינים יהיו באוויר נעדכן.", "The campaigns are not running yet.",
                         "Once the campaigns are live we will tell you.", "האם הקמפיינים רצים?",
                         "אין עדיין קמפיין פעיל.", "Кампании пока не работают."):
            self.assertEqual(sc.guard(sentence, state())[1], [], sentence)

    def test_everything_else_is_left_exactly_as_written(self):
        text = "בוקר טוב דנה, נכנסו 3 לידים חדשים מאז אתמול.\nמחכה לאישור שלך: דף הנחיתה. https://x.example/a?b=1"
        self.assertEqual(sc.guard(text, state()), (text, []))
        self.assertEqual(sc.guard("", state()), ("", []))
        self.assertEqual(sc.guard("הקמפיינים רצים.", state()), ("", [{"sentence": "הקמפיינים רצים.", "claims": ["campaigns_running"]}]))

    def test_the_report_never_raises(self):
        saved = sys.modules.get("core.chat_fallback")
        sys.modules["core.chat_fallback"] = None          # the import fails
        try:
            sc.report(27, "x", [{"sentence": "s", "claims": ["campaigns_running"]}])
            sc.report(27, "x", [])
        finally:
            if saved is None:
                sys.modules.pop("core.chat_fallback", None)
            else:
                sys.modules["core.chat_fallback"] = saved


class EveryUnpromptedMessageIsGuarded(unittest.TestCase):
    """The same bug in four doorways: the manager's opening, the morning briefing, the login moment, a feature announcement."""

    def test_each_gives_the_model_what_is_seen_states_the_rule_and_checks_the_text(self):
        announce = _src("agents", "engagement_agent.py").split("def run_feature_announcement(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('payload["seen_now"] = state_claims.block(seen)', announce)
        self.assertIn("+ state_claims.RULE)", announce)
        self.assertIn('state_claims.guard((result.get("message")', announce)
        self.assertIn('state_claims.report(client_id, "feature_announcement", removed)', announce)
        self.assertLess(announce.index("state_claims.guard("), announce.index("log_communication(client_id"))   # checked before it is stored
        for parts, fn in ((("core", "manager_initiative.py"), "def _opening("),
                          (("agents", "morning_briefing.py"), "def run_for_client("),
                          (("agents", "engagement_agent.py"), "def run_login_moment(")):
            body = _src(*parts).split(fn, 1)[1].split("\ndef ", 1)[0]
            self.assertIn("state_claims.RULE", body, parts)
            self.assertIn('"seen_now": state_claims.block(', body, parts)
        self.assertIn("state_claims.guard(text, state)", _src("core", "manager_initiative.py"))
        self.assertIn("stated(client_id, shape(", _src("agents", "morning_briefing.py"))
        self.assertIn("state_claims.guard((result.get(\"message\")", _src("agents", "engagement_agent.py"))

    def test_the_briefing_follows_campaigns_only_when_one_is_seen_running(self):
        facts = _src("agents", "morning_briefing.py").split("def collect_facts(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("watched.get(p, True)", facts)
        self.assertNotIn("running campaigns", _src("agents", "morning_briefing.py").split('"""', 2)[2].split("SYSTEM =", 1)[1])


class TheMilestoneSaysWhatItProves(unittest.TestCase):
    def setUp(self):
        from core import client_journey as cj
        self.cj = cj
        self.saved = cj._running_now
        self.running = set()
        cj._running_now = lambda cid, platform: platform in self.running

    def tearDown(self):
        self.cj._running_now = self.saved

    def test_a_created_campaign_is_paused_and_is_not_a_campaign_that_is_on(self):
        created = [{"agent_name": "google_ads_agent", "action_type": "campaign_created", "created_at": "2026-12-03T10:00:00"}]
        self.assertEqual(self.cj.campaign_on(27, created), {"on": False, "at": ""})
        for agent in ("google_ads_agent.py", "meta_ads_agent.py"):
            source = _src("agents", agent)
            row = source.split('"campaign_created"', 1)[1][:600]
            self.assertIn('"status": "PAUSED"', row, agent)            # the fact the old milestone called "launched"

    def test_on_when_we_switched_it_on_or_the_platform_lists_one_running(self):
        rows = [{"agent_name": "meta_ads_agent", "action_type": "campaign_resumed", "created_at": "2026-12-04T09:00:00"}]
        self.assertEqual(self.cj.campaign_on(27, rows), {"on": True, "at": "2026-12-04T09:00:00"})
        self.assertEqual(self.cj.campaign_on(27, rows, platforms=("google",)), {"on": False, "at": ""})
        self.running = {"google"}
        self.assertEqual(self.cj.campaign_on(27, [], platforms=("google",)), {"on": True, "at": ""})
        self.assertEqual(self.cj.campaign_on(27, []), {"on": True, "at": ""})

    def test_every_reader_takes_it_from_the_one_place(self):
        journey = _src("core", "client_journey.py").split("def journey(", 1)[1]
        self.assertIn("campaign_on(client_id, activity)", journey)
        self.assertNotIn('"campaign_created"', journey)
        started = _src("core", "home_focus.py").split("def _started(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('client_journey.campaign_on(client_id, platforms=("google",))', started)
        self.assertNotIn("campaign_created", started)

    def test_the_labels_every_chat_reads(self):
        from core import client_knowledge
        labels = client_knowledge._MILESTONE_LABELS
        self.assertNotIn("live", labels["journey_website"])
        self.assertNotIn("launched", labels["journey_first_campaign"])
        self.assertIn("not a statement that one runs now", labels["journey_first_campaign"])
        page = _src("dashboard", "client", "index.html")
        self.assertIn("journey_website: { he:'האתר מחובר', en:'Website connected'", page)
        self.assertNotIn("he:'האתר באוויר'", page)


if __name__ == "__main__":
    unittest.main(verbosity=1)
