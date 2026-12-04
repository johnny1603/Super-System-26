"""A client page never waits for a third party: the last value with its time, the next read behind it
(core/stored_read, docs/PAGE-SPEED.md).

    python tests/test_stored_read.py
"""
import os
import sys
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import stored_read as sr        # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _wait(check, seconds=3.0):
    until = time.time() + seconds
    while time.time() < until:
        if check():
            return True
        time.sleep(0.01)
    return False


class StoredRead(unittest.TestCase):
    def setUp(self):
        sr.forget("t:")

    def test_no_value_yet_is_not_measured_and_the_read_runs_behind(self):
        gate = threading.Event()

        def slow():
            gate.wait(3)
            return {"n": 7}
        started = time.time()
        first = sr.read("t:a", slow, 60, wait_first=False)
        self.assertLess(time.time() - started, 0.5)                # it did not wait
        self.assertEqual((first["state"], first["value"], first["at"], first["refreshing"]), ("not_measured", None, "", True))
        gate.set()
        self.assertTrue(_wait(lambda: sr.read("t:a", slow, 60, wait_first=False)["state"] == "stored"))
        second = sr.read("t:a", slow, 60, wait_first=False)
        self.assertEqual(second["value"], {"n": 7})
        self.assertTrue(second["at"])                              # every stored value carries its time
        self.assertFalse(second["refreshing"])

    def test_an_old_value_is_returned_at_once_under_its_old_time_and_refreshed_once(self):
        calls = []
        sr.read("t:b", lambda: calls.append(1) or "old", 60)
        old_at = sr._values["t:b"]["at"]
        sr._values["t:b"]["t"] -= 1000
        gate = threading.Event()

        def fresh():
            calls.append(1)
            gate.wait(3)
            return "new"
        answers = [sr.read("t:b", fresh, 60) for _ in range(5)]
        self.assertTrue(all(a["value"] == "old" and a["at"] == old_at and a["refreshing"] for a in answers))
        gate.set()
        self.assertTrue(_wait(lambda: sr._values["t:b"]["value"] == "new"))
        self.assertEqual(len(calls), 2)                            # five page views, ONE refresh

    def test_a_failed_refresh_keeps_the_old_value_under_its_old_time(self):
        sr.read("t:c", lambda: "old", 60)
        old_at = sr._values["t:c"]["at"]
        sr._values["t:c"]["t"] -= 1000

        def broken():
            raise RuntimeError("down")
        sr.read("t:c", broken, 60)
        self.assertTrue(_wait(lambda: "t:c" not in sr._busy))
        self.assertEqual((sr._values["t:c"]["value"], sr._values["t:c"]["at"]), ("old", old_at))

    def test_a_failed_first_read_is_not_measured_never_a_value(self):
        def broken():
            raise RuntimeError("down")
        out = sr.read("t:d", broken, 60)
        self.assertEqual((out["state"], out["value"], out["reason"]), ("not_measured", None, "RuntimeError"))
        self.assertNotIn("t:d", sr._values)


class TheWiring(unittest.TestCase):
    def test_no_client_page_request_calls_the_payment_provider_while_the_client_waits(self):
        server = _src("core", "api_server.py")
        for name in ("dashboard_data", "client_billing"):
            body = server.split(f"def {name}(", 1)[1].split("\n@app.", 1)[0]
            self.assertNotIn("get_subscription_status(", body, name)
            self.assertNotIn("list_subscription_transactions(", body, name)
            self.assertIn("_stored_", body, name)
        self.assertIn('"billing_stored": billing_stored', server)
        self.assertIn('"stored": stored', server)

    def test_the_performance_page_is_served_stored_with_its_time(self):
        server = _src("core", "api_server.py")
        body = server.split("def client_performance(", 1)[1].split("\n@app.", 1)[0]
        self.assertIn("stored_read.read(", body)
        self.assertIn("wait_first=False", body)
        self.assertIn('"stored": _stored_meta(read)', body)

    def test_blocking_page_requests_do_not_hold_the_event_loop(self):
        server = _src("core", "api_server.py")
        for name in ("dashboard_data", "client_chat_history", "client_suggestions"):
            self.assertNotIn(f"async def {name}(", server, name)
            self.assertIn(f"\ndef {name}(", server, name)

    def test_the_channels_are_read_at_once(self):
        body = _src("core", "performance.py").split("def channel_statuses(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("parallel.gather(", body)
        self.assertNotIn("resolvers[channel]()", body)

    def test_the_page_draws_the_time_beside_every_stored_value_in_israel_time(self):
        page = _src("dashboard", "client", "index.html")
        self.assertIn("timeZone: 'Asia/Jerusalem'", page.split("function fmtIsrael(", 1)[1].split("\n}", 1)[0])
        for use in ("storedLine(d.billing_stored)", "storedLine(d.stored)", "storedLine(PERF_STORED)"):
            self.assertIn(use, page, use)
        for key in ("stored_as_of", "stored_refreshing", "stored_first_read", "stored_not_measured"):
            row = page.split(f"\n  {key}: {{", 1)[1].split("\n", 1)[0]
            for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, row, (key, lang))
        # charges that were not read are "not measured", never "no charges yet"
        self.assertIn("d.transactions ? t('billing_none_yet') : t('stored_not_measured')", page)

    def test_the_payment_token_is_reused_until_it_expires(self):
        import types
        sys.modules.setdefault("httpx", types.ModuleType("httpx"))   # the module is only imported here, never called
        from core import paypal_service as pp
        calls = []
        saved, pp._new_access_token = pp._new_access_token, lambda: (calls.append(1) or "tok", 3600)
        pp._token.update(value="", until=0.0)
        try:
            self.assertEqual((pp._access_token(), pp._access_token(), len(calls)), ("tok", "tok", 1))
            pp._token["until"] = time.time() - 1
            pp._access_token()
            self.assertEqual(len(calls), 2)
        finally:
            pp._new_access_token = saved
            pp._token.update(value="", until=0.0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
