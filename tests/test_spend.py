"""One record of spending, two pages that cannot disagree (core/spend, the owner 2026-12-07)."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import spend  # noqa: E402


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


ROWS = [
    {"client_id": 27, "category": "voice_conversation", "amount": 0, "details": {"credits": 400, "seconds": 300, "usd_known": False, "usd": 0}},
    {"client_id": 27, "category": "voice_read_aloud", "amount": 0, "details": {"credits": 50, "chars": 900, "usd_known": True, "usd": 0.2}},
    {"client_id": 27, "category": "chat_client", "amount": 3.4, "cost_category": "chat",
     "details": {"input_tokens": 1000, "output_tokens": 200, "model": "m", "usd": 1.0}},
    {"client_id": 27, "category": "client_paid_media_estimate", "amount": 0,
     "details": {"credits": 12, "kind": "image", "payer": "client", "usd": 0, "usd_estimate": 0.5}},
    {"client_id": None, "attribution": "internal", "category": "claude_analysis", "amount": 1,
     "details": {"input_tokens": 5, "output_tokens": 5, "usd": 0.3}},
]


class OneRecord(unittest.TestCase):
    def test_a_row_is_sorted_by_what_it_was(self):
        self.assertEqual([spend.kind_of(r["category"], {**r["details"], **({"cost_category": r["cost_category"]} if r.get("cost_category") else {})}) for r in ROWS],
                         ["voice_talk", "read_aloud", "model_chat", "media_image", "model_content"])
        self.assertEqual(spend.credits_of({"credits": "x"}), 0.0)
        self.assertEqual(spend.credits_of({"credits": -3}), 0.0)

    def test_money_for_voice_credits_exists_only_with_a_figure_or_the_typed_rate(self):
        without = spend.summarize(ROWS, None)["27"]
        talk = next(l for l in without["lines"] if l["kind"] == "voice_talk")
        self.assertEqual((talk["usd"], talk["credits_with_no_money_figure"], talk["minutes"]), (0.0, 400.0, 5.0))    # not measured, never zero-as-a-price
        with_rate = spend.summarize(ROWS, 0.001)["27"]
        talk = next(l for l in with_rate["lines"] if l["kind"] == "voice_talk")
        self.assertEqual((talk["usd"], talk["usd_from_typed_rate"], talk["credits_with_no_money_figure"]), (0.4, 0.4, 0.0))
        self.assertEqual(with_rate["usd"], 1.6)                                                    # 0.4 + 0.2 + 1.0; the client's own key adds nothing
        media = next(l for l in with_rate["lines"] if l["kind"] == "media_image")
        self.assertEqual((media["usd"], media["paid_by_the_client_credits"]), (0.0, 12.0))
        model = next(l for l in with_rate["lines"] if l["kind"] == "model_chat")
        self.assertIsNone(model["credits"])                                                        # a model run carries no credits
        self.assertEqual((model["tokens_in"], model["tokens_out"]), (1000, 200))
        self.assertIn("internal", spend.summarize(ROWS, None))

    def test_the_clients_page_counts_the_same_rows_the_same_way_and_never_shows_money(self):
        from core import governance
        from datetime import timedelta, timezone
        old_rows, old_pkg, old_tz = governance._cost_rows, governance._package_credits, governance._tz
        governance._tz = lambda: timezone(timedelta(hours=2))
        governance._cost_rows = lambda cid, since: [{"category": r["category"], "details": r["details"], "created_at": since} for r in ROWS if r["client_id"] == cid]
        governance._package_credits = lambda cid: 1000
        try:
            c = governance.credits(27)
        finally:
            governance._cost_rows, governance._package_credits, governance._tz = old_rows, old_pkg, old_tz
        admin = spend.summarize(ROWS, 0.001)["27"]
        self.assertEqual(c["used"], admin["credits"])                                              # 462 on both pages
        self.assertEqual({k["kind"]: k["credits"] for k in c["by_kind"]},
                         {l["kind"]: l["credits"] for l in admin["lines"] if l["credits"]})
        self.assertEqual((c["package"], c["left"]), (1000, 538.0))
        text = repr(c).lower()
        for money in ("usd", "ils", "$", "\u20aa", "amount"):
            self.assertNotIn(money, text)

    def test_the_pages_are_wired_to_the_one_record(self):
        server, gov = _src("core", "api_server.py"), _src("core", "governance.py")
        self.assertIn('@app.get("/api/admin/spend")', server)
        self.assertIn("_require_admin(request)", server.split('@app.get("/api/admin/spend")', 1)[1][:400])
        self.assertIn("spend.kind_of(", gov)
        self.assertIn("spend.credits_of(", gov)
        admin = _src("dashboard", "admin", "models", "index.html")
        self.assertIn('fetch("/api/admin/spend"', admin)
        client = _src("dashboard", "client", "index.html")
        self.assertNotIn("/api/admin/spend", client)
        for key in ("gov_used_total", "gov_by_kind", "gov_kind_voice_talk", "gov_kind_read_aloud", "gov_kind_media_image",
                    "gov_kind_media_video", "gov_kind_media_other", "gov_kind_other"):
            row = client.split("  " + key + ": {", 1)[1].split("\n", 1)[0]
            for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, row, (key, lang))
            for word in ("ElevenLabs", "Higgsfield", "Claude", "Anthropic", "$", "\u20aa", "USD"):
                self.assertNotIn(word, row, (key, word))


if __name__ == "__main__":
    unittest.main()
