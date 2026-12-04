"""What one site article really cost: read from the metered rows, never estimated.

    python tests/test_article_cost.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import cost_tracker  # noqa: E402


class _Query:
    def __init__(self, rows, seen):
        self.rows, self.seen = rows, seen

    def __getattr__(self, name):
        def step(*args, **kwargs):
            self.seen.append((name, args))
            return self
        return step

    def execute(self):
        return type("R", (), {"data": self.rows})()


class _Db:
    def __init__(self, rows, seen):
        self.rows, self.seen = rows, seen

    def table(self, name):
        self.seen.append(("table", (name,)))
        return _Query(self.rows, self.seen)


def row(n, ref, usd, category="content", action="article_draft"):
    return {"id": n, "client_id": 27, "category": category, "amount": 0, "created_at": f"2026-12-0{n}T10:00:00+00:00",
            "details": {"action": action, "action_ref": ref, "usd": usd}}


class TheCostOfOneArticle(unittest.TestCase):
    def setUp(self):
        self.rows, self.seen, self.saved = [], [], cost_tracker._db
        cost_tracker._db = lambda: _Db(self.rows, self.seen)

    def tearDown(self):
        cost_tracker._db = self.saved

    def test_the_calls_of_one_draft_are_one_run(self):
        self.rows = [row(4, "b", 0.30), row(3, "b", 0.10, "search"), row(2, "a", 0.20), row(1, "a", 0.05),
                     row(5, "x", 9.0, action="something_else")]
        out = cost_tracker.action_costs("article_draft")
        self.assertEqual((out["runs"], out["median_usd"], out["min_usd"], out["max_usd"]), (2, 0.325, 0.25, 0.4))
        self.assertEqual(out["median_ils"], round(0.325 * cost_tracker.USD_TO_ILS, 2))
        self.assertEqual((out["latest"][0]["calls"], out["latest"][0]["categories"]), (2, ["content", "search"]))
        self.assertIn(("eq", ("details->>action", "article_draft")), self.seen)

    def test_nothing_metered_is_no_number(self):
        out = cost_tracker.action_costs("article_draft")
        self.assertEqual(out["runs"], 0)
        self.assertFalse([k for k in out if k.startswith(("median", "mean", "min", "max"))])    # never a made-up figure

    def test_it_only_reads_and_the_route_writes_no_article(self):
        cost_tracker.action_costs("article_draft")
        self.assertFalse([name for name, _ in self.seen if name in ("insert", "update", "upsert", "delete")])
        with open(os.path.join(ROOT, "core", "api_server.py"), encoding="utf-8") as f:
            body = f.read().split('"/api/admin/article-cost"', 1)[1].split("\n@app.", 1)[0]
        self.assertIn("dependencies=_admin_only", body.split("\n", 1)[0])
        self.assertNotIn("write_article", body)
        with open(os.path.join(ROOT, "scripts", "article_cost.sh"), encoding="utf-8") as f:
            self.assertNotIn("-X POST", f.read())


if __name__ == "__main__":
    unittest.main()
