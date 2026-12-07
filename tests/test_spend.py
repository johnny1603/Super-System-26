"""One record of spending, one unit of our own, two pages that cannot disagree (core/spend, the owner 2026-12-07)."""
import os
import sys
import unittest
from datetime import timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import spend  # noqa: E402


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


ROWS = [
    # voice: the vendor gave units and no amount -> money only through the owner's voice rate
    {"client_id": 27, "category": "voice_conversation", "amount": 0, "details": {"credits": 400, "seconds": 300, "usd_known": False, "usd": 0}},
    # voice: the vendor's own amount
    {"client_id": 27, "category": "voice_read_aloud", "amount": 0, "details": {"credits": 50, "chars": 900, "usd_known": True, "usd": 0.2}},
    # a model run: tokens at the model's rate, already money
    {"client_id": 27, "category": "chat_client", "amount": 3.4, "cost_category": "chat",
     "details": {"input_tokens": 1000, "output_tokens": 200, "model": "m", "usd": 1.0}},
    # media on OUR account: units x the media rate
    {"client_id": 27, "category": "media_generation", "amount": 0, "cost_category": "media",
     "details": {"vendor_credits": 30, "kind": "image", "payer": "uallak", "usd_known": False, "usd": 0}},
    # media on the CLIENT's key: not ours
    {"client_id": 27, "category": "client_paid_media_estimate", "amount": 0,
     "details": {"credits": 12, "kind": "video", "payer": "client", "usd": 0, "usd_estimate": 0.5}},
    {"client_id": None, "attribution": "internal", "category": "claude_analysis", "amount": 1,
     "details": {"input_tokens": 5, "output_tokens": 5, "usd": 0.3}},
]
ALL = {"unit": 0.05, "voice": 0.001, "media": 0.01}


def _line(summary, kind):
    return next(l for l in summary["lines"] if l["kind"] == kind)


class OneUnit(unittest.TestCase):
    def test_every_row_is_money_first(self):
        money = [spend.row_money(r["category"], r["details"], r["amount"], ALL) for r in ROWS]
        self.assertEqual(money, [(0.4, "vendor_rate"), (0.2, "measured"), (1.0, "measured"), (0.3, "vendor_rate"),
                                 (None, "client_paid"), (0.3, "measured")])
        self.assertEqual(spend.to_credits(1.0, ALL), 20.0)
        self.assertIsNone(spend.to_credits(1.0, {"unit": None}))
        self.assertIsNone(spend.to_credits(None, ALL))

    def test_model_runs_consume_credits_and_vendor_units_are_never_added(self):
        mine = spend.summarize(ROWS, ALL)["27"]
        self.assertEqual(mine["usd"], 1.9)                               # 0.4 + 0.2 + 1.0 + 0.3; the client's own key adds nothing
        self.assertEqual(mine["credits"], 38.0)                          # 1.9 USD / 0.05 - NOT 400 + 50 + 30 + 12
        self.assertEqual(_line(mine, "model_chat")["credits"], 20.0)     # the largest cost we carry is counted
        self.assertEqual(_line(mine, "voice_talk")["credits"], 8.0)
        self.assertEqual(_line(mine, "media_image")["credits"], 6.0)
        self.assertEqual(_line(mine, "media_video")["rows_paid_by_the_client"], 1)
        self.assertEqual(_line(mine, "media_video")["credits"], 0.0)
        text = repr(spend.summarize(ROWS, ALL))
        for vendor_unit in ("vendor_credits", "400", "'credits': 50", "'credits': 12"):
            self.assertNotIn(vendor_unit, text)                          # a vendor's units appear nowhere

    def test_no_amount_and_no_rate_is_no_money_figure_never_zero(self):
        mine = spend.summarize(ROWS, {"unit": 0.05, "voice": None, "media": None})["27"]
        talk = _line(mine, "voice_talk")
        self.assertEqual((talk["usd"], talk["rows_with_no_money_figure"], talk["minutes"]), (0.0, 1, 5.0))
        self.assertEqual(mine["rows_with_no_money_figure"], 2)           # the talk and the image
        self.assertEqual(mine["usd"], 1.2)
        self.assertEqual(spend.row_money("voice_conversation", ROWS[0]["details"], 0, {"voice": None}), (None, "no_money_figure"))
        unset = spend.summarize(ROWS, {"unit": None, "voice": 0.001, "media": 0.01})["27"]
        self.assertIsNone(unset["credits"])                              # what a credit is worth is not set: no credits at all
        self.assertEqual(unset["usd"], 1.9)

    def test_an_estimate_before_work_is_in_our_unit_or_not_known(self):
        self.assertAlmostEqual(spend.vendor_units_to_credits("media", 30, ALL), 6.0)
        self.assertIsNone(spend.vendor_units_to_credits("media", 30, {"unit": 0.05, "media": None}))
        self.assertIsNone(spend.vendor_units_to_credits("media", 30, {"unit": None, "media": 0.01}))
        self.assertIn('spend.vendor_units_to_credits("media"', _src("core", "production_house.py"))

    def test_the_clients_page_counts_the_same_rows_the_same_way_and_never_shows_money(self):
        from core import governance
        saved = governance._cost_rows, governance._package_credits, governance._tz, governance._rates
        governance._cost_rows = lambda cid, since: [{"category": r["category"], "amount": r["amount"], "created_at": since,
                                                     "details": {**r["details"], **({"cost_category": r["cost_category"]} if r.get("cost_category") else {})}}
                                                    for r in ROWS if r["client_id"] == cid]
        governance._package_credits = lambda cid: 100
        governance._tz = lambda: timezone(timedelta(hours=2))
        governance._rates = lambda: dict(ALL)
        try:
            c = governance.credits(27)
        finally:
            governance._cost_rows, governance._package_credits, governance._tz, governance._rates = saved
        admin = spend.summarize(ROWS, ALL)["27"]
        self.assertEqual(c["used"], admin["credits"])                                              # 38 on both pages
        self.assertEqual({k["kind"]: k["credits"] for k in c["by_kind"]},
                         {l["kind"]: l["credits"] for l in admin["lines"] if l["credits"]})
        self.assertEqual((c["package"], c["left"]), (100, 62.0))
        text = repr(c).lower()
        for money in ("usd", "ils", "$", "\u20aa", "amount", "vendor"):
            self.assertNotIn(money, text)

    def test_the_pages_the_settings_and_the_meter_are_wired(self):
        server, gov = _src("core", "api_server.py"), _src("core", "governance.py")
        self.assertIn('@app.get("/api/admin/spend")', server)
        self.assertIn("_require_admin(request)", server.split('@app.get("/api/admin/spend")', 1)[1][:400])
        self.assertIn("spend.row_money(", gov)
        self.assertIn("spend.to_credits(", gov)
        self.assertNotIn('d.get("credits")', gov.split("def credits(", 1)[1].split("\ndef ", 1)[0])   # a vendor's units are not the client's credits
        settings = _src("core", "admin_service.py")
        for key in ("usd_per_uallak_credit", "media_usd_per_credit", "voice_usd_per_credit"):
            self.assertIn('"%s": 0,' % key, settings)                                             # not set by default: never a guessed rate
            self.assertIn(key, _src("scripts", "voice_setup.sh"))
        self.assertNotIn("\r", _src("scripts", "voice_setup.sh"))
        media = _src("core", "media_gen_service.py")
        self.assertEqual(media.count("_metered(api_key, "), 4)
        self.assertIn('"usd_known": False', media.split("def _metered(", 1)[1].split("\ndef ", 1)[0])
        self.assertIn('fetch("/api/admin/spend"', _src("dashboard", "admin", "models", "index.html"))
        client = _src("dashboard", "client", "index.html")
        self.assertNotIn("/api/admin/spend", client)
        self.assertIn("c.unit_set === false", client)
        for key in ("gov_used_total", "gov_by_kind", "gov_unit_unset", "gov_kind_voice_talk", "gov_kind_read_aloud", "gov_kind_media_image",
                    "gov_kind_media_video", "gov_kind_media_other", "gov_kind_model_chat", "gov_kind_model_content",
                    "gov_kind_model_seo", "gov_kind_model_research", "gov_kind_other"):
            row = client.split("  " + key + ": {", 1)[1].split("\n", 1)[0]
            for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, row, (key, lang))
            for word in ("ElevenLabs", "Higgsfield", "Claude", "Anthropic", "$", "\u20aa", "USD"):
                self.assertNotIn(word, row, (key, word))


if __name__ == "__main__":
    unittest.main()
