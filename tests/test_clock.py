"""ONE CLOCK RULE (2026-12-02, core/clock, docs/CLOCK.md).

יואב answered "18:14": UTC, with nothing saying so. Stored times are UTC; every
time that is SHOWN names its zone; the client reads their own zone; an agent
is handed times already in that zone and its reply never leaves a bare hour.

Stdlib only. Run from the repo root:  python -I -B tests/test_clock.py -v
"""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import clock      # noqa: E402

IL_WINTER = timezone(timedelta(hours=2))


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    """This machine may have no zone database: Israel is pinned to UTC+2 (its winter offset)."""

    def setUp(self):
        self.saved = clock._zone
        clock._zone = lambda name: timezone.utc if name == "UTC" else IL_WINTER if name == "Asia/Jerusalem" else None

    def tearDown(self):
        clock._zone = self.saved


class Shown(Base):
    def test_the_hour_yoav_gave(self):
        self.assertEqual(clock.stamp("2026-12-01T18:14"), "01/12/2026 20:14 (שעון ישראל)")           # a value without an offset is UTC
        self.assertEqual(clock.stamp("2026-12-01T18:14:09.123456+00:00", "en"), "01/12/2026 20:14 (Israel time)")
        self.assertEqual(clock.stamp("2026-12-01T23:30:00Z", "ru"), "02.12.2026 01:30 (по израильскому времени)")   # the date moves too

    def test_every_language_names_the_zone(self):
        for lang in clock.LANGS:
            text = clock.stamp("2026-12-01T18:14:00+00:00", lang)
            self.assertIn(clock.ZONE_LABEL["Asia/Jerusalem"][lang], text)
            self.assertRegex(text, r"20:14 \(")
        self.assertEqual(set(clock.OTHER_ZONE), set(clock.LANGS))

    def test_the_admin_reads_israel_and_utc_both_labelled(self):
        self.assertEqual(clock.admin_stamp("2026-12-01T18:14:00+00:00"), "01/12/2026 20:14 (Israel time) · 2026-12-01 18:14 UTC")

    def test_no_zone_database_shows_utc_and_says_utc(self):
        clock._zone = lambda name: timezone.utc if name == "UTC" else None
        self.assertEqual(clock.stamp("2026-12-01T18:14"), "01/12/2026 18:14 (UTC)")                    # never an hour in a guessed zone
        self.assertEqual(clock.admin_stamp("2026-12-01T18:14"), "2026-12-01 18:14 UTC")
        self.assertEqual(clock.block()["zone"], "UTC")

    def test_not_a_time_is_not_stamped(self):
        for value in ("", None, "2026-12-01", "soon", 5):
            self.assertEqual(clock.stamp(value), "")

    def test_the_clients_zone_is_their_setting_else_israel(self):
        self.assertEqual(clock.zone_of({"timezone": ""}), "Asia/Jerusalem")
        self.assertEqual(clock.zone_of(None), "Asia/Jerusalem")
        self.assertEqual(clock.zone_of({"timezone": "Not/AZone"}), "Asia/Jerusalem")


class WhatAnAgentReads(Base):
    def test_every_timestamp_in_the_data_is_in_the_clients_zone(self):
        data = {"keyword_planner": {"last_checked": "2026-12-01T18:14:00+00:00"},
                "history": [{"at": "2026-12-01T22:30:00.123456+00:00", "text": "בדקתי ב-12:00"}],
                "truncated": "2026-12-01T18:14", "day": "2026-12-01", "n": 3, "when": datetime(2026, 12, 1, 18, 14, tzinfo=timezone.utc)}
        out = clock.localize_tree(data, "Asia/Jerusalem")
        self.assertEqual(out["keyword_planner"]["last_checked"], "2026-12-01T20:14:00+02:00")
        self.assertEqual(out["history"][0]["at"], "2026-12-02T00:30:00+02:00")
        self.assertEqual(out["truncated"], "2026-12-01T20:14:00+02:00")
        self.assertEqual(out["when"], "2026-12-01T20:14:00+02:00")
        self.assertEqual((out["day"], out["n"], out["history"][0]["text"]), ("2026-12-01", 3, "בדקתי ב-12:00"))
        self.assertEqual(data["keyword_planner"]["last_checked"], "2026-12-01T18:14:00+00:00")           # the code's copy stays UTC
        json.dumps(out)                                                                                # still plain data

    def test_the_same_instant(self):
        local = datetime.fromisoformat(clock.localize("2026-12-01T18:14:00+00:00"))
        self.assertEqual(local, datetime(2026, 12, 1, 18, 14, tzinfo=timezone.utc))

    def test_the_clock_block(self):
        block = clock.block("Asia/Jerusalem", datetime(2026, 12, 1, 23, 14, tzinfo=timezone.utc))
        self.assertEqual((block["zone"], block["now"], block["zone_label_he"]), ("Asia/Jerusalem", "2026-12-02T01:14+02:00", "שעון ישראל"))

    def test_both_chats_hand_the_model_localised_data_and_the_rule(self):
        agent = _src("agents", "support_agent.py")
        self.assertEqual(agent.count("_model_data(payload, client)"), 2)                               # the manager and the specialists
        self.assertNotIn("json.dumps(payload, ensure_ascii=False, default=str)", agent)                # no path hands raw UTC to a chat model
        self.assertEqual(agent.count("+ clock.PROMPT_RULE"), 2)
        self.assertIn("never a bare hour", clock.PROMPT_RULE)
        helper = agent.split("def _model_data(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("clock.localize_tree(payload, zone)", helper)
        self.assertIn('"clock": clock.block(zone)', helper)

    def test_the_planner_block_no_longer_cuts_the_time_bare(self):
        agent = _src("agents", "support_agent.py")
        self.assertNotIn('str(probe.get("at") or "")[:16]', agent)


class WhatAnAgentWrites(Base):
    def test_a_bare_hour_gains_the_zone(self):
        text, n = clock.label_bare_times("בדקתי את זה ב-18:14 והכול תקין.", "he")
        self.assertEqual((text, n), ("בדקתי את זה ב-18:14 (שעון ישראל) והכול תקין.", 1))
        self.assertEqual(clock.label_bare_times("Checked at 9:05.", "en")[0], "Checked at 9:05 (Israel time).")

    def test_an_hour_that_names_its_zone_is_left(self):
        for fine in ("בדקתי ב-20:14 שעון ישראל.", "Checked at 18:14 UTC.", "ב-20:14 (שעון ישראל) זה רץ.", "à 20:14 heure d'Israël"):
            self.assertEqual(clock.label_bare_times(fine, "he"), (fine, 0), fine)

    def test_a_range_is_labelled_once(self):
        self.assertEqual(clock.label_bare_times("הקמפיין רץ 9:00-18:00.", "he")[0], "הקמפיין רץ 9:00-18:00 (שעון ישראל).")

    def test_what_is_not_an_hour_is_left(self):
        for fine in ("יחס 16:9 לסרטון.", "ראו https://x.example/a?t=10:30 שם.", "נוצר ב-2026-12-01T18:14:00+02:00.",
                     "סרטון באורך 1:30 דקות.", "הסרטון באורך 0:45.", "אין כאן שעה.", ""):
            self.assertEqual(clock.label_bare_times(fine, "he"), (fine, 0), fine)

    def test_each_hour_in_its_own_sentence(self):
        text, n = clock.label_bare_times("התחלתי ב-8:00. סיימתי ב-9:30 שעון ישראל.", "he")
        self.assertEqual((text, n), ("התחלתי ב-8:00 (שעון ישראל). סיימתי ב-9:30 שעון ישראל.", 1))

    def test_every_chat_reply_passes_it(self):
        agent = _src("agents", "support_agent.py")
        guards = agent.split("def _reply_guards(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("reply = _zone_labelled(client_id, message, reply)", guards)
        self.assertIn("clock.label_bare_times(", agent.split("def _zone_labelled(", 1)[1].split("\ndef ", 1)[0])


class TheAdminCard(unittest.TestCase):
    def test_the_google_ads_card_names_a_zone_on_every_time(self):
        page = _src("dashboard", "admin", "connections", "index.html")
        stamp = page.split("function gaStamp", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("(שעון ישראל)", stamp)
        self.assertIn(" UTC", stamp)
        self.assertIn('timeZone: "Asia/Jerusalem"', stamp)
        card = page.split("function gaStamp", 1)[1].split("async function gaMeasurement", 1)[0]
        self.assertNotIn("toLocaleString(", card)                    # nothing on this card is localised silently
        self.assertIn("(UTC, שעון השרת)", page)
        self.assertNotIn("(שעון השרת)</div>", page)

    def test_the_jobs_run_on_israel_time(self):
        script = _src("scripts", "schedule_jobs.sh")
        self.assertIn('TZ_NAME="Asia/Jerusalem"', script)
        self.assertEqual(script.count("--time-zone="), script.count('--time-zone="$TZ_NAME"'))


if __name__ == "__main__":
    unittest.main()
