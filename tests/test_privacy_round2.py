"""The privacy policy for Google round 2 (2026-12-06): Search Console + Analytics, and nothing else.

Google compares this page with the scopes we request, so each number in it is tied to the constant it describes:
a change in the code fails here until the page (both languages) is changed with it.

    python tests/test_privacy_round2.py
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


EN, HE = _src("dashboard", "privacy", "index.html"), _src("dashboard", "privacy", "he", "index.html")


def _const(path, name) -> str:
    return re.search(rf"^\s*{name}\s*=\s*(.+?)\s*(#.*)?$", _src(*path), re.M).group(1).strip()


def _section(page: str, n: int) -> str:
    return re.sub(r"\s+", " ", page.split(f'<span class="num">{n}.</span>', 1)[1].split('<span class="num">', 1)[0])


class TheTwoScopes(unittest.TestCase):
    def test_both_are_listed_and_neither_is_denied(self):
        for page in (EN, HE):
            for scope in ("webmasters.readonly", "analytics.readonly"):
                self.assertIn(f"https://www.googleapis.com/auth/{scope}", _section(page, 3))
            for scope in ("gmail.send", "drive.file"):                 # not in this round: never on the page
                self.assertNotIn(scope, page)
        self.assertIn("Gmail", _section(EN, 3))                        # the "we do not access" statements stand
        self.assertIn("Gmail", _section(HE, 3))

    def test_the_round_is_two_scopes_in_the_doc(self):
        doc = _src("docs", "GOOGLE-ROUND2.md")
        self.assertIn("THE ROUND IS TWO SCOPES ONLY", doc)
        self.assertNotIn("all four scopes below go into the SAME review round", doc)
        self.assertIn("`GMAIL_SEND_ENABLED` and `DRIVE_FILE_ENABLED` stay unset", doc)


class WhoSees(unittest.TestCase):
    def test_staff_access_is_said_and_is_real(self):
        self.assertIn("Authorized uallak staff can also see your Search Console data and your Google Analytics figures",
                      _section(EN, 4))
        self.assertIn("אנשי צוות מורשים של uallak יכולים לראות גם את נתוני Search Console ואת נתוני Google Analytics",
                      _section(HE, 4))
        self.assertNotIn("Apart from that, no person reads", EN)
        self.assertNotIn("מעבר לזה, אף אדם אינו קורא", HE)
        self.assertIn('"client_performance"', _src("core", "admin_view.py"))            # the read-only view of the page
        self.assertIn("/api/admin/round2/first-read/", _src("core", "api_server.py"))   # the connection read


class Retention(unittest.TestCase):
    def test_every_number_is_the_codes(self):
        self.assertEqual(_const(("core", "rank_tracking.py"), "CACHE_SECONDS"), "6 * 3600")
        self.assertEqual(_const(("core", "site_traffic.py"), "CACHE_TTL_SECONDS"), "3600")
        self.assertEqual(_const(("core", "prescan.py"), "MAX_AGE_HOURS"), "24")
        self.assertEqual(_const(("core", "prescan.py"), "TOP_QUERIES"), "12")
        self.assertEqual(_const(("core", "prescan.py"), "SEARCH_DAYS"), "28")
        en, he = _section(EN, 8), _section(HE, 8)
        for text in ("for up to 6 hours", "read for up to one hour", "the 12 search terms with the most clicks",
                     "A scan older than 24 hours is not used", "28-day", "previous 30 days",
                     "Disconnecting does not delete it"):
            self.assertIn(text, en)
        for text in ("עד 6 שעות", "עד שעה", "12 מונחי החיפוש", "24 שעות", "28 הימים", "30 הימים", "ניתוק אינו מוחק אותה"):
            self.assertIn(text, he)

    def test_what_the_page_says_is_deleted_is_deleted(self):
        from core import google_data_purge as purge
        keys = purge.derived_setting_keys(27)
        for key in ("prescan:27", "quarter_goals:27", "google_page:27", "conversion_measurement:27", "search_reports:27",
                    "campaign_watch:27", "gads_token:27", "gtm_token:27"):
            self.assertIn(key, keys)
        guard = _src("core", "deletion_guard.py")
        for prefix in purge.GOOGLE_DERIVED_SETTING_PREFIXES:           # a real per-client row, cleared by the admin delete too
            self.assertIn(f'"{prefix}"', guard, prefix)
        for prefix, module in (("google_page:", "google_page"), ("conversion_measurement:", "conversion_measurement"),
                               ("search_reports:", "search_reports"), ("campaign_watch:", "campaign_verdict")):
            self.assertIn(f'PREFIX = "{prefix}"', _src("core", f"{module}.py"))
        body = _src("core", "google_data_purge.py")
        closing = body.split("def purge_live_rows(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('db.table("app_settings").delete().in_("key", derived_setting_keys(client_id))', closing)
        self.assertIn('left["app_settings"]', body.split("def verify_live_rows(", 1)[1].split("\ndef ", 1)[0])
        deletion = _src("core", "client_deletion.py")                                    # the admin delete
        for prefix in purge.GOOGLE_DERIVED_SETTING_PREFIXES:
            self.assertIn('f"' + prefix + '{int(i)}"', deletion, prefix)
        disconnect = _src("core", "api_server.py").split("def _disconnect_platform(", 1)[1].split("\nclass ", 1)[0]
        self.assertIn('if platform in ("search_console", "analytics", "google_ads"):', disconnect)
        self.assertIn("prescan.forget(client_id)", disconnect)
        self.assertIn("stored_read.forget(", disconnect)

    def test_google_ads_is_written_as_it_happens(self):
        self.assertEqual(_const(("agents", "google_ads_agent.py"), "DAILY_CACHE_TTL_SECONDS"), "3600")
        self.assertEqual(_const(("core", "google_page.py"), "PRICE_DAYS"), "7")
        self.assertIn('{"period": "last_30_days", "spent": round(float(spend.get("total_ils") or 0), 2), "accounts_read"',
                      _src("core", "prescan.py"))
        self.assertIn('stored_read.read(f"performance:{client_id}"', _src("core", "api_server.py"))
        en, he = _section(EN, 8), _section(HE, 8)
        for text in ("That copy has no fixed time limit", "the total amount spent on advertising in the last 30 days",
                     "read again after 7 days", "Disconnecting Google Ads does not delete these records",
                     "They are deleted when your account is closed or deleted",
                     "when you disconnect Search Console, Analytics or Google Ads"):
            self.assertIn(text, en)
        for text in ("לעותק הזה אין מגבלת זמן קבועה", "הסכום הכולל שהוצא על פרסום ב-30 הימים האחרונים", "אחרי 7 ימים",
                     "ניתוק של Google Ads אינו מוחק את הרשומות", "הן נמחקות כשהחשבון נסגר או נמחק",
                     "Search Console, את Analytics או את Google Ads"):
            self.assertIn(text, he)
        for page in (EN, HE):                                          # the promise of section 9 stands as written
            self.assertRegex(_section(page, 9), "deletes all Google-sourced data from our database|נמחק ממסד הנתונים שלנו כל המידע שמקורו ב-Google")

    def test_the_baseline_holds_what_the_page_says(self):
        goals = _src("core", "quarter_goals.py")
        self.assertIn('("visitors_30d", lambda: _visitors_30(client_id))', goals)
        self.assertIn('("positions", lambda: _positions(client_id, keywords) if keywords else {})', goals)


class Disconnecting(unittest.TestCase):
    def test_both_connections_are_named_and_can_be_disconnected(self):
        self.assertIn("Google Ads, YouTube, Tag Manager, Search Console and Google Analytics each have their own", _section(EN, 9))
        self.assertIn("YouTube, Tag Manager, Search Console ו-Google Analytics יש לכל אחד", _section(HE, 9))
        api = _src("core", "api_server.py")
        self.assertIn('"search_console": ["search_console"],', api)
        self.assertIn('"analytics": ["google_analytics"],', api)
        groups = api.split("_REVOCABLE_GROUPS = (", 1)[1].split(")", 1)[0]
        self.assertIn('"search_console"', groups)
        self.assertIn('"analytics"', groups)

    def test_untouched(self):
        for page, words in ((EN, "do not allow it to use our data to train its models"),
                            (HE, "שאינם מתירים לו להשתמש במידע שלנו לאימון המודלים שלו")):
            self.assertIn(words, _section(page, 5))
            self.assertIn("Limited Use", _section(page, 12))


if __name__ == "__main__":
    unittest.main()
