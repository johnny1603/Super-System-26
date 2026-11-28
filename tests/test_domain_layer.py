"""The domain layer, first slice (2026-11-28, docs/DOMAIN-LAYER.md).

- the questions are fixed and ordered, what may not be advertised first;
- a file is trade x place: country lines inherit down to a city, city lines
  do not travel; every line goes stale on its own question's clock;
- the file says how thin it is; price is internal-only and never reaches a
  client conversation; competitors are answered by the existing research;
- the key is proposed, used by nothing until approved, and who approves is a
  setting; a fresh file costs the next client no search.
The pooling rules themselves: tests/test_domain_pooling_wall.py.
"""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import domain_file as df, domain_key as dk, domain_research as dr  # noqa: E402

URL = "https://example.co.il/guide"


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.rows, self.alerts, self.searches, self.model = {}, [], [], {"domain": "Carpentry!", "label": "Carpentry", "country": "il",
                                                                         "city": "Haifa", "city_label": "Haifa"}
        get = lambda key: json.loads(json.dumps(self.rows.get(key, {})))
        put = lambda key, value: self.rows.__setitem__(key, json.loads(json.dumps(value)))
        self.answer = (f"restrictions | {URL} | Licensed trades may not promise results.\n"
                       f"vocabulary | - | Customers say \"ארון קיר\" rather than the trade's term.\n"
                       f"price_range | https://invented.example/p | Wardrobes cost 9,000 NIS.\n"
                       f"price_range | - | Around 9,000 NIS.\n"
                       f"nonsense | - | ignored\n")
        for obj, name, value in (
                (df, "_read", get), (df, "_write", put), (df, "_keys", lambda: [k for k in self.rows if k.startswith(df.PREFIX)]),
                (dk, "_read", get), (dk, "_write", put), (dk, "_clients_with_brief", lambda: [41, 42, 43]),
                (dk, "_business", lambda cid: {"name": "x"}), (dk, "_ask_model", lambda cid, payload: dict(self.model)),
                (dk, "_alert", lambda lines: self.alerts.extend(lines)), (dk, "_competitor_research_date", lambda cid: "2026-11-20"),
                (dr, "_search", lambda system, message, cost: (self.searches.append(message), (self.answer, [URL]))[1])):
            old = getattr(obj, name)
            setattr(obj, name, value)
            self.addCleanup(setattr, obj, name, old)

    def line(self, question, text="A plain answer about the trade.", city="haifa", url=URL):
        return df.admit("carpentry", "IL", city, [{"question": question, "text": text, "rule": "public_research",
                                                   "evidence": {"url": url, "returned": [url]}}])

    def age(self, key, days):
        for line in self.rows[key]["lines"]:
            line["at"] = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()


class TheFile(Base):
    def test_the_questions(self):
        self.assertEqual(list(df.QUESTIONS)[0], "restrictions")                  # what may not be advertised comes first
        self.assertIn("repeat", df.QUESTIONS)
        self.assertEqual([q for q, s in df.QUESTIONS.items() if s["level"] == "city"], ["price_range", "competitors"])
        self.assertEqual([q for q, s in df.QUESTIONS.items() if s.get("internal")], ["price_range"])
        self.assertNotIn("competitors", df.STORED)                               # answered by competitor_research, never searched twice
        self.assertLess(df.QUESTIONS["price_range"]["expires_days"], df.QUESTIONS["vocabulary"]["expires_days"])

    def test_country_inherits_down_and_city_does_not_travel(self):
        self.line("vocabulary")
        self.line("price_range", "Wardrobes run 8,000 to 15,000 NIS here.")
        self.assertEqual(sorted(self.rows), ["domain_file:carpentry|IL", "domain_file:carpentry|IL|haifa"])
        self.assertEqual([l["q"] for l in df.read("carpentry", "IL", "haifa")["lines"]], ["vocabulary", "price_range"])
        self.assertEqual([l["q"] for l in df.read("carpentry", "IL", "beer_sheva")["lines"]], ["vocabulary"])
        self.assertEqual([l["q"] for l in df.read("carpentry", "IL")["lines"]], ["vocabulary"])
        self.assertEqual(df.domains(), ["carpentry"])

    def test_each_question_has_its_own_clock(self):
        self.line("vocabulary")
        self.line("restrictions")
        self.age("domain_file:carpentry|IL", 200)                                # past 180 (restrictions), inside 730 (vocabulary)
        stale = {l["q"]: l["stale"] for l in df.read("carpentry", "IL")["lines"]}
        self.assertEqual(stale, {"restrictions": True, "vocabulary": False})
        text = "\n".join(df.for_agents("carpentry", "IL")["lines"])
        self.assertIn("restrictions [observed, stale,", text)

    def test_a_thin_file_says_it_is_thin(self):
        self.line("vocabulary")
        got = df.for_agents("carpentry", "IL", "haifa")
        self.assertTrue(got["how_much_we_know"].startswith("THIN: 1 of 12 questions answered, 1 lines rest on a public source"))
        self.assertIn("restrictions", got["unanswered"])
        self.assertEqual(df.coverage([], False), {"level": "thin", "asked": 11, "answered": 0, "unanswered": [q for q in df.STORED if q != "price_range"],
                                                  "observed": 0, "inferred": 0, "stale": 0})

    def test_price_is_internal_only(self):
        self.line("price_range", "Wardrobes run 8,000 to 15,000 NIS here.")
        self.assertEqual(df.for_agents("carpentry", "IL", "haifa")["lines"], [])
        inside = df.for_agents("carpentry", "IL", "haifa", internal=True)["lines"]
        self.assertIn("[INTERNAL ORIENTATION ONLY, never told to the client]", inside[0])

    def test_new_research_replaces_the_old_answer_and_keeps_an_aggregate(self):
        self.line("vocabulary", "The old answer about words.")
        df.admit("carpentry", "IL", "", [{"question": "vocabulary", "text": "Seen across accounts.", "rule": "aggregate",
                                          "evidence": {"client_ids": [1, 2, 3, 4, 5]}}])
        self.line("vocabulary", "The new answer about words.")
        self.assertEqual(sorted(l["text"] for l in df.read("carpentry", "IL")["lines"]), ["Seen across accounts.", "The new answer about words."])


class DayOne(Base):
    def test_one_pass_and_only_what_a_rule_admits(self):
        out = dr.day_one("carpentry", "Carpentry", "IL", "haifa", "Haifa", cost_client_id=41)
        self.assertEqual((out["researched"], out["admitted"], out["observed"]), (True, 2, 1))
        self.assertEqual(sorted(r["code"] for r in out["refused"]), ["money_figure_without_source"] * 2)    # the invented URL too
        lines = {l["q"]: l for l in df.read("carpentry", "IL", "haifa")["lines"]}
        self.assertEqual((lines["restrictions"]["marking"], lines["restrictions"]["source"]), ("observed", URL))
        self.assertEqual((lines["vocabulary"]["marking"], lines["vocabulary"]["rule"]), ("inferred", "trade_general"))
        self.assertNotIn("price_range", lines)

    def test_a_fresh_file_costs_the_next_client_nothing(self):
        dr.day_one("carpentry", "Carpentry", "IL", "haifa", "Haifa", cost_client_id=41)
        again = dr.day_one("carpentry", "Carpentry", "IL", "haifa", "Haifa", cost_client_id=42)
        self.assertEqual((again["researched"], again["reason"], len(self.searches)), (False, "fresh", 1))
        dr.day_one("carpentry", "Carpentry", "IL", "tel_aviv", "Tel Aviv", cost_client_id=43)          # a new city is a new market
        self.assertEqual(len(self.searches), 2)
        self.assertNotIn("price_range", dr._user_message("Carpentry", "IL", ""))                       # no city, no city question

    def test_a_failed_search_breaks_nothing(self):
        def down(*a):
            raise RuntimeError("search")
        dr._search = down
        self.assertEqual(dr.day_one("carpentry", "Carpentry", "IL")["reason"], "failed")
        self.assertEqual(dr.day_one("Bad Slug", "x", "IL")["reason"], "failed")


class TheKey(Base):
    def test_proposed_is_used_by_nothing_until_the_owner_approves(self):
        rec = dk.propose(41)
        self.assertEqual((rec["status"], rec["key"]), ("proposed", {"domain": "carpentry", "label": "Carpentry", "country": "IL",
                                                                     "city": "haifa", "city_label": "Haifa"}))
        self.assertEqual((dk.of(41), dk.block(41), dk.research(41)), ({}, {}, {"researched": False, "reason": "no_approved_key"}))
        dk.approve(41, {**rec["key"], "city": "", "city_label": ""}, by="owner:Johnny")              # corrected on approval
        self.assertEqual((dk.of(41)["city"], dk.record(41)["approved_by"]), ("", "owner:Johnny"))
        self.assertTrue(dk.research(41)["researched"])
        got = dk.block(41)
        self.assertEqual((got["trade"], got["competitors"]), ("Carpentry", "answered by this client's own competitor research (last 2026-11-20), not by this file"))
        self.assertEqual(dk.propose(41)["status"], "approved")                   # a proposal never replaces an approved key
        with self.assertRaises(df.PoolingRefused):
            dk.approve(42, {"domain": "", "country": "IL"})

    def test_who_approves_is_a_setting(self):
        self.assertEqual(dk.settings(), {"auto_approve_key": False})             # the owner, by default
        out = dk.propose_due()
        self.assertEqual((out["proposed"], len(self.alerts), self.searches), ([41, 42], 2, []))       # a few per sweep, nothing researched
        self.assertIn("Nothing uses it until you approve", self.alerts[0])
        self.assertEqual(dk.propose_due()["proposed"], [43])
        self.assertEqual(dk.propose_due()["proposed"], [])                       # once each
        self.rows.clear()
        dk.set_auto_approve(True)
        dk.propose_due()
        self.assertEqual((dk.record(41)["approved_by"], len(self.searches)), ("auto", 1))             # second client: the file is fresh

    def test_a_client_that_cannot_be_filed_is_not_retried_every_sweep(self):
        self.model = {"domain": "", "country": "IL"}
        self.assertEqual(dk.propose_due(), {"proposed": [], "errors": 3})
        self.assertEqual(dk.record(41)["status"], "failed")
        self.assertEqual(dk.propose_due(), {"proposed": [], "errors": 0})

    def test_wiring(self):
        server = _read("core", "api_server.py")
        for route in ('@app.get("/api/admin/domain/{client_id}")', '@app.post("/api/admin/domain/{client_id}/propose")',
                      '@app.post("/api/admin/domain/{client_id}/approve")', '@app.post("/api/admin/domain-settings")'):
            self.assertIn("_require_admin(request)", server[server.index(route):][:600], route)
        self.assertIn("domain_key.block(client_id)", _read("core", "client_knowledge.py"))             # never internal=True in a chat
        self.assertNotIn("internal=True", _read("core", "client_knowledge.py"))
        self.assertIn("domain_key.block(client_id, internal=True)", _read("core", "google_page.py"))
        self.assertIn("domain_key.propose_due()", _read("core", "intake_sla.py"))
        self.assertIn('f"domain_key:{int(i)}",', _read("core", "client_deletion.py"))
        self.assertIn('"domain_key:"', _read("core", "deletion_guard.py"))
        self.assertNotIn("domain_file:", _read("core", "client_deletion.py"))                          # shared: never deleted with a client
        for name in ('"domain_key:"', '"domain_file:"', '"domain_settings"'):
            self.assertIn(name, _read("core", "admin_service.py"))
        self.assertIn("dlApproveBtn", _read("dashboard", "admin", "connections", "index.html"))


if __name__ == "__main__":
    unittest.main()
