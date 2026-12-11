"""No walls (the owner, 2026-12-07, client 27 at 22:40): Uri said a live page-one check was "something I cannot run
from here yet" and pointed at a report, while Search Console was connected.

- search_positions.compare: page one = position 10 or better; just off = above 10 up to 20; what moved against the
  previous window; new on / dropped off page one. Uri's turn reads it live (website persona only).
- no_wall.guard: "no" only as not_in_package / credits_used_up, in the exact words; credits_used_up is checked
  against the count; a vague "I can't from here" becomes a gap.
- a gap opens Itzik's request and an OWED answer; the reply says it is getting sorted; when Itzik closes the request
  the agent is asked again and the answer is posted in his chat; still a gap -> nothing posted, still owed.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import no_wall, search_positions  # noqa: E402


def _read(*parts):
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), *parts), encoding="utf-8") as f:
        return f.read()


def row(q, pos, imp=100):
    return {"query": q, "position": pos, "impressions": imp, "clicks": 1}


class Positions(unittest.TestCase):
    def test_page_one_just_off_and_what_moved(self):
        now = {"a": row("a", 3.2), "b": row("b", 9.6), "c": row("c", 12.0, 500), "d": row("d", 25.0),
               "e": row("e", 8.0)}
        before = {"a": row("a", 6.0), "b": row("b", 14.0), "c": row("c", 7.0), "e": row("e", 8.4)}
        out = search_positions.compare(now, before)
        self.assertEqual([r["query"] for r in out["page_one"]], ["a", "e", "b"])
        self.assertEqual(out["on_page_one"], 3)
        self.assertEqual([r["query"] for r in out["just_off_page_one"]], ["c"])
        self.assertEqual([m["query"] for m in out["moved_up"]], ["b", "a"])          # e moved 0.4: noise
        self.assertEqual([m["query"] for m in out["moved_down"]], ["c"])
        self.assertEqual(out["moved_up"][0]["places"], 4.4)
        self.assertEqual([r["query"] for r in out["new_on_page_one"]], ["b"])
        self.assertEqual([r["query"] for r in out["dropped_off_page_one"]], ["c"])
        self.assertTrue(out["previous_window_read"])

    def test_no_previous_window_is_said_not_guessed(self):
        out = search_positions.compare({"a": row("a", 2.0)}, {})
        self.assertFalse(out["previous_window_read"])
        self.assertEqual(out["moved_up"], [])

    def test_uri_reads_it_live_and_is_told_never_to_point_at_a_report(self):
        sa = _read("agents", "support_agent.py")
        self.assertIn('tasks["search_positions"] = lambda: search_positions.block(client_id)', sa)
        self.assertIn("search_positions_rule() +", sa)
        self.assertIn("NEVER send the client to a report", search_positions.RULE)
        self.assertNotIn("{", search_positions.RULE + no_wall.RULE)            # concatenated before .format()


class Guard(unittest.TestCase):
    def setUp(self):
        self.saved = no_wall.credits_used_up

    def tearDown(self):
        no_wall.credits_used_up = self.saved

    def test_not_in_package_is_said_in_its_exact_words(self):
        result = {"refusal": "not_in_package"}
        reply = no_wall.guard(27, "website", "q", "Sorry, I can't do that from here. A landing page is separate.",
                              result, "en")
        self.assertTrue(reply.startswith(no_wall.REFUSAL["not_in_package"]["en"]))
        self.assertNotIn("can't", reply)
        self.assertEqual(result["capability_gap"], "")

    def test_credits_used_up_only_when_the_count_says_so(self):
        no_wall.credits_used_up = lambda cid: False
        result = {"refusal": "credits_used_up"}
        no_wall.guard(27, "media", "q", "no credits", result, "he")
        self.assertTrue(result["capability_gap"])                              # not true -> a gap, not a "no"
        no_wall.credits_used_up = lambda cid: True
        result = {"refusal": "credits_used_up"}
        reply = no_wall.guard(27, "media", "q", "", result, "he")
        self.assertEqual(reply, no_wall.REFUSAL["credits_used_up"]["he"])

    def test_a_vague_wall_becomes_a_gap(self):
        for text in ("זה משהו שאני לא יכול להריץ מכאן עדיין. תבדקו בדוח מה-5 בדצמבר.",
                     "את זה עוד אין לי דרך לעשות מכאן.",
                     "That's not something I can check from here yet.",
                     "You can look it up yourself in the report.",
                     "Je ne peux pas vérifier cela d'ici pour le moment.",
                     "Consultez le rapport du 5 décembre.",
                     "لا أستطيع التحقق من ذلك من هنا بعد.",
                     "راجعوا بأنفسكم التقرير.",
                     "Я пока не могу проверить это отсюда.",
                     "Посмотрите сами в отчёте."):
            result = {}
            no_wall.guard(27, "website", "q", text, result, "he")
            self.assertTrue(result.get("capability_gap"), text)
        result = {}
        no_wall.guard(27, "website", "q", "You are on page one for 7 phrases.", result, "en")
        self.assertFalse(result.get("capability_gap"))
        for fine in ("Vous êtes en première page pour 7 expressions.", "أنتم في الصفحة الأولى لسبع عبارات.",
                     "Вы на первой странице по 7 фразам.", "אתם בעמוד הראשון על 7 ביטויים."):
            result = {}
            no_wall.guard(27, "website", "q", fine, result, "fr")
            self.assertFalse(result.get("capability_gap"), fine)

    def test_the_sorting_line_replaces_the_wall(self):
        out = no_wall.with_sorting("Your site has 12 pages. I can't run that from here yet.", "en")
        self.assertEqual(out, "Your site has 12 pages.\n\n" + no_wall.SORTING["en"])
        for table in (no_wall.SORTING, no_wall.BACK, *no_wall.REFUSAL.values()):
            self.assertEqual(set(table), {"he", "en", "fr", "ar", "ru"})
        self.assertEqual(set(no_wall.NOT_YET), {"he", "en", "fr", "ar", "ru"})

    def test_the_promise_is_said_only_with_an_open_request_behind_it(self):
        # the owner, 2026-12-12: ליאור told client 27 "זה בטיפול שלי עכשיו" and nothing was being handled
        said = "Your site has 12 pages. I can't run that from here yet."
        self.assertEqual(no_wall.closing(said, {"opened": True}, "en"), "Your site has 12 pages.\n\n" + no_wall.SORTING["en"])
        for nothing in ({}, None, {"opened": False}, {"request_id": "r1"}):
            out = no_wall.closing(said, nothing, "en")
            self.assertEqual(out, "Your site has 12 pages.\n\n" + no_wall.NOT_YET["en"])
        # a promise the model or an earlier step already wrote is taken out with it
        out = no_wall.closing(no_wall.SORTING["he"], {}, "he")
        self.assertEqual(out, no_wall.NOT_YET["he"])
        for lang, line in no_wall.NOT_YET.items():
            self.assertNotIn(no_wall.SORTING[lang], line)
        for record, is_open in (({"id": "r1", "status": "waiting"}, True),
                                ({"id": "r1", "status": "done", "output": {"state": "already_reported"}}, True),
                                ({"id": "r1", "status": "done", "output": {}}, False),
                                ({"id": "r1", "status": "refused", "refusal": "loop"}, False),
                                ({"id": "r1", "status": "failed"}, False), ({"status": "failed"}, False), ({}, False)):
            self.assertEqual(no_wall._is_open(record), is_open, record)
        sa = _read("agents", "support_agent.py")
        follow = sa[sa.index("def _follow_up("):sa.index("def _no_wall(")]
        self.assertIn("no_wall.closing(", follow)
        self.assertNotIn("with_sorting", follow)
        self.assertNotIn("SORTING", _read("core", "chat_fallback.py"))


class Owed(unittest.TestCase):
    def setUp(self):
        from core import technical_escalation, work_requests
        self.store, self.reports, self.posts = {}, [], []
        self.te, self.wr = technical_escalation, work_requests
        self.saved = (work_requests._read, work_requests._write, technical_escalation.report, no_wall._ask_again)
        work_requests._read = lambda key: self.store.get(key)
        work_requests._write = lambda key, value: self.store.__setitem__(key, value)
        technical_escalation.report = lambda agent, cid, what: (self.reports.append((agent, cid, what))
                                                                or {"id": "r1", "status": "waiting"})
        self.saved_post = no_wall._post
        no_wall._post = lambda *a: self.posts.append(a)
        from core import chat_fallback
        self.cf, self.saved_once, self.told = chat_fallback, chat_fallback.alert_once, []
        chat_fallback.alert_once = lambda *a, **k: self.told.append(a) or True

    def tearDown(self):
        self.wr._read, self.wr._write, self.te.report, no_wall._ask_again = self.saved
        no_wall._post = self.saved_post
        self.cf.alert_once = self.saved_once

    def test_a_request_that_did_not_open_is_not_a_promise_and_the_owner_hears_now(self):
        for record in ({"id": "r9", "status": "refused", "refusal": "loop"}, {"status": "failed"}):
            self.store.clear()
            self.told.clear()
            self.te.report = lambda agent, cid, what, r=record: r
            item = no_wall.open_gap(27, "media", "תכין לי שיר נושא למותג", "no action creates music", "he")
            self.assertFalse(item.get("opened"), record)
            self.assertEqual(no_wall.owed(27), [])                              # nobody will "come back": it is not owed
            self.assertEqual(self.store["owed_answers:27"][0]["status"], "not_opened")
            self.assertEqual(len(self.told), 1)
            self.assertIn("did NOT open", self.told[0][3])
            self.assertIn("no promise was made", self.told[0][3])
        # the record could not even be written: no promise either
        self.te.report = lambda agent, cid, what: {"id": "r1", "status": "waiting"}
        self.wr._write = lambda key, value: (_ for _ in ()).throw(RuntimeError("down"))
        self.store.clear()
        self.assertFalse(no_wall.open_gap(27, "media", "another question entirely", "x", "he").get("opened"))

    def test_a_gap_goes_to_itzik_and_the_answer_comes_back(self):
        item = no_wall.open_gap(27, "website", "על אילו ביטויים אני בעמוד הראשון?", "live positions", "he")
        self.assertEqual(self.reports[0][0], "uri")
        self.assertIn("A CLIENT IS WAITING", self.reports[0][2])
        self.assertEqual(item["request_id"], "r1")
        self.assertTrue(item["opened"])                                          # proven open: the promise may be said
        self.assertEqual(self.told, [])
        self.assertTrue(no_wall.open_gap(27, "website", "על אילו ביטויים אני בעמוד הראשון?", "live positions", "he")["opened"])
        self.assertEqual(len(self.reports), 1)                                  # the same question: once
        no_wall._ask_again = lambda cid, it: "אתם בעמוד הראשון על 7 ביטויים."
        self.assertTrue(no_wall.settled(27, "r1", "done", {"answer": "fixed the read"}))
        self.assertEqual(self.posts[0][1], "website")
        self.assertIn("אתם בעמוד הראשון על 7 ביטויים.", self.posts[0][2])
        self.assertEqual(no_wall.owed(27), [])

    def test_still_a_gap_posts_nothing_and_stays_owed(self):
        no_wall.open_gap(27, "media", "make a 3D logo", "3D", "en")
        no_wall._ask_again = lambda cid, it: ""
        self.assertFalse(no_wall.settled(27, "r1", "done", {}))
        self.assertEqual(self.posts, [])
        self.assertEqual(len(no_wall.owed(27)), 1)

    def test_itzik_closing_a_request_calls_back(self):
        src = _read("core", "technical_escalation.py")
        self.assertIn("no_wall.settled(item.get(\"client_id\"), item.get(\"request_id\"), status, produced)", src)
        self.assertIn("_owed_sweep()", src)


if __name__ == "__main__":
    unittest.main()
