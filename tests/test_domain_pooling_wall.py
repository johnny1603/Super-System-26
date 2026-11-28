"""THE POOLING WALL — a client's paid-for knowledge never enters a shared domain file.

THIS IS NOT A STYLE RULE. A domain file (core/domain_file) is read by every
client in the same trade and place. The promise to each client is that what
was bought with THEIR money, data or account — the search terms their budget
discovered, their conversion rates, their spend, their deals, their creative —
is never handed to the business down the road. This file is that promise:

  1. ONE function writes a shared domain file: `domain_file.admit`.
  2. ONE module calls it: core/domain_research, which is given a trade and a
     place and nothing about any client.
  3. Neither module can import anything that reads a client's account.
  4. `admit` accepts a line under three rules only — a public source the
     search itself returned, general trade knowledge (inferred, no money
     figure), or an aggregate of FIVE OR MORE distinct clients — and nothing
     else, whatever the caller says.

If a change makes one of these tests fail, the change is wrong, not the test.
Feeding the domain layer from an account (search terms, deals) goes through
the `aggregate` rule or through independent public confirmation — never
through a new import here or a second writer. Ask the owner before touching it
(docs/DOMAIN-LAYER.md, the pooling line).
"""
import ast
import inspect
import json
import os
import re
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import domain_file as df, domain_research as dr  # noqa: E402

WALLED = ("domain_file.py", "domain_research.py")
# Everything the two walled modules may import. A new entry here is a decision about client trust.
ALLOWED_IMPORTS = {"hashlib", "re", "datetime", "os", "supabase", "core.domain_file", "core.claude_json"}
ONE_CLIENT_TERM = "ארון קיר בהתאמה אישית חיפה מחיר"      # a search term one client's budget discovered


def _src(folder, name):
    with open(os.path.join(ROOT, folder, name), encoding="utf-8") as f:
        return f.read()


def _all_sources():
    for folder in ("core", "agents", "scripts"):
        for name in sorted(os.listdir(os.path.join(ROOT, folder))):
            if name.endswith(".py"):
                yield folder, name, _src(folder, name)


def _imports(source):
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.update(f"{node.module}.{alias.name}" if node.module == "core" else node.module for alias in node.names)
    return found


class Store(unittest.TestCase):
    def setUp(self):
        self.rows = {}
        self.saved = (df._read, df._write, df._keys)
        df._read = lambda key: json.loads(json.dumps(self.rows.get(key, {})))
        df._write = lambda key, value: self.rows.__setitem__(key, json.loads(json.dumps(value)))
        df._keys = lambda: list(self.rows)

    def tearDown(self):
        df._read, df._write, df._keys = self.saved

    def admit(self, rule, evidence, question="vocabulary", text=ONE_CLIENT_TERM, city="haifa"):
        return df.admit("carpentry", "IL", city, [{"question": question, "text": text, "rule": rule, "evidence": evidence}])


class OneWriterOneCaller(unittest.TestCase):
    def test_only_domain_research_calls_admit(self):
        callers = [name for _, name, src in _all_sources()
                   if re.search(r"domain_file\.admit\(|\badmit\s*=\s*domain_file|from core\.domain_file import[^\n]*\badmit\b", src)]
        self.assertEqual(callers, ["domain_research.py"])

    def test_nothing_else_touches_the_store(self):
        for folder, name, src in _all_sources():
            if name == "domain_file.py":
                continue
            for needle in ("domain_file._write", "domain_file._db", "domain_file.PREFIX", "domain_file.store_key"):
                self.assertNotIn(needle, src, f"{folder}/{name} reaches the shared store through {needle}")
            if name != "admin_service.py":                       # its settings list SKIPS the prefix (a read filter)
                self.assertNotIn('"domain_file:', src, f"{folder}/{name} names the shared store's keys")
        source = _src("core", "domain_file.py")
        writers = [node.name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)
                   and "_write(" in ast.get_source_segment(source, node)]
        self.assertEqual(sorted(writers), ["_write", "admit"])

    def test_the_walled_modules_cannot_read_a_clients_account(self):
        for name in WALLED:
            extra = _imports(_src("core", name)) - ALLOWED_IMPORTS
            self.assertEqual(extra, set(), f"core/{name} imports {sorted(extra)}: it must know nothing about any client")

    def test_research_is_given_a_trade_and_a_place_and_nothing_else(self):
        self.assertEqual(list(inspect.signature(dr.day_one).parameters),
                         ["domain", "label", "country", "city", "city_label", "cost_client_id", "force"])
        seen, saved = {}, (dr._search, df.research_age_days, df.admit)
        dr._search = lambda system, message, cost_client_id: (seen.update(system=system, message=message, cost=cost_client_id), ("", []))[1]
        df.research_age_days = lambda *a: None
        df.admit = lambda *a, **k: {"admitted": [], "refused": []}
        try:
            dr.day_one("carpentry", "Carpentry", "IL", "haifa", "Haifa", cost_client_id=987654)
        finally:
            dr._search, df.research_age_days, df.admit = saved
        self.assertEqual(seen["cost"], 987654)                                   # whose cost row — and only that
        self.assertNotIn("987654", seen["system"] + seen["message"])
        self.assertTrue(seen["message"].startswith("TRADE: Carpentry\nPLACE: Haifa, IL\n\nQUESTIONS"))


class WhatNoRuleAdmits(Store):
    def test_a_term_from_one_clients_account_has_no_way_in(self):
        attempts = [
            ("public_research", {}),                                             # no source
            ("public_research", {"url": "https://example.co.il/x", "returned": []}),              # a URL the search never returned
            ("public_research", {"url": "https://example.co.il/x", "returned": ["https://other.co.il/x"]}),
            ("public_research", {"url": "https://a.co.il/x", "returned": ["https://a.co.il/x"], "client_id": 27}),   # extra evidence
            ("trade_general", {"client_id": 27}),                                # general knowledge takes no evidence
            ("aggregate", {"client_ids": [27]}),
            ("aggregate", {"client_ids": [1, 2, 3, 4]}),                         # four is not five
            ("aggregate", {"client_ids": [27, 27, 27, 27, 27, 27]}),             # one client six times is one client
            ("aggregate", {"client_ids": ["a", "b", "c", "d", "e"]}),
            ("client_account", {"client_id": 27}),                               # no such rule
            ("search_terms", {}), ("stated", {}), ("", {}),
        ]
        for rule, evidence in attempts:
            out = self.admit(rule, evidence)
            self.assertEqual((out["admitted"], len(out["refused"])), ([], 1), (rule, evidence))
        self.assertEqual(self.rows, {})                                          # nothing was ever written

    def test_the_three_ways_in(self):
        ok = self.admit("public_research", {"url": "https://www.example.co.il/guide/", "returned": ["https://example.co.il/guide"]})
        self.assertEqual((ok["admitted"][0]["marking"], ok["admitted"][0]["rule"]), ("observed", "public_research"))
        ok = self.admit("trade_general", {}, question="trigger", text="Usually a renovation or a move into a new home.")
        self.assertEqual((ok["admitted"][0]["marking"], ok["admitted"][0]["rule"]), ("inferred", "trade_general"))
        ok = self.admit("aggregate", {"client_ids": [11, 12, 13, 14, 15]})
        self.assertEqual(ok["admitted"][0]["source"], "aggregate of 5 clients in this domain")
        stored = json.dumps(self.rows, ensure_ascii=False)
        for client in ("11", "12", "13", "14", "15"):                            # counted, never recorded
            self.assertNotIn(f"[{client}", stored)
            self.assertNotIn(f" {client},", stored)
        for value in self.rows.values():
            for line in value["lines"]:
                self.assertEqual(set(line), {"id", "q", "text", "marking", "source", "rule", "at"})

    def test_a_money_figure_needs_a_public_source(self):
        priced = "A fitted wardrobe usually costs 8,000 to 15,000 NIS."
        for question in ("price_range", "objections"):
            self.assertEqual(self.admit("trade_general", {}, question=question, text=priced)["admitted"], [])
        self.assertEqual(self.admit("trade_general", {}, question="price_range", text="People expect a mid-range price.")["admitted"], [])
        ok = self.admit("public_research", {"url": "https://example.co.il/prices", "returned": ["https://example.co.il/prices"]},
                        question="price_range", text=priced)
        self.assertEqual(len(ok["admitted"]), 1)
        self.assertEqual(self.admit("public_research", {"url": "https://example.co.il/prices", "returned": ["https://example.co.il/prices"]},
                                    question="price_range", text=priced, city="")["refused"][0]["code"], "needs_city")

    def test_the_minimum_is_five(self):
        self.assertEqual(df.MIN_CLIENTS, 5)
        self.assertEqual(df.RULES, ("public_research", "trade_general", "aggregate"))


if __name__ == "__main__":
    unittest.main()
