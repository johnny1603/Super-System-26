"""The server time of every data request of a client page: measured, never guessed (core/request_timing).

    python tests/test_request_timing.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import request_timing as rt        # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class TheTable(unittest.TestCase):
    def setUp(self):
        rt.reset()
        self.saved = dict(rt._state)
        rt._state.update(requests=0, last=0.0, in_flight=0)

    def tearDown(self):
        rt._state.update(self.saved)
        rt.reset()

    def request(self, route, ms, status=200, method="GET"):
        ticket = rt.begin()
        ticket["t"] -= ms / 1000.0
        return rt.end(ticket, method, route, status)

    def test_median_and_worst_per_request_grouped_by_page_and_after_idle_kept_apart(self):
        self.request("/api/dashboard", 4000)                       # the instance's first request: after idle, never in the median
        for ms in (100, 300, 200, 900, 150):
            self.request("/api/dashboard", ms)
        self.request("/api/client/performance", 50)
        self.request("/api/client/actions/{action_id}", 20)
        report = rt.report()
        home = report["pages"]["home"][0]
        self.assertEqual((home["route"], home["requests"]), ("GET /api/dashboard", 6))
        self.assertEqual(home["warm"]["n"], 5)
        self.assertAlmostEqual(home["warm"]["median_ms"], 200, delta=20)
        self.assertAlmostEqual(home["warm"]["worst_ms"], 900, delta=20)
        self.assertEqual(len(home["after_idle_ms"]), 1)
        self.assertGreater(home["after_idle_ms"][0], 3900)
        self.assertTrue(home["over_target"])                       # the worst is above 800 ms
        self.assertFalse(report["pages"]["performance"][0]["over_target"])
        self.assertIn("other", report["pages"])                    # a request no page lists is still shown
        self.assertEqual(report["page_use"][0], {"page": "home", "requests": 6})

    def test_a_request_after_five_idle_minutes_is_after_idle(self):
        self.request("/api/dashboard", 10)
        rt._state["last"] -= rt.IDLE_SECONDS + 1
        self.request("/api/dashboard", 2500)
        self.assertEqual(len(rt.report()["pages"]["home"][0]["after_idle_ms"]), 2)

    def test_only_api_routes_are_kept_and_never_its_own(self):
        self.request("/dashboard", 10)
        self.request("/api/admin/request-timing", 10)
        self.assertEqual(rt.report()["pages"], {})

    def test_the_event_loop_is_counted_only_while_a_request_is_in_flight(self):
        rt.note_lag(5000, False)                                   # an idle instance is frozen by the platform: not a blocked loop
        rt.note_lag(40, True)
        rt.note_lag(1800, True)
        loop = rt.report()["loop"]
        self.assertEqual((loop["samples"], loop["late"], loop["worst_ms"]), (2, 1, 1800))

    def test_every_page_request_listed_is_a_real_route(self):
        server = _src("core", "api_server.py")
        for page, routes in rt.PAGES.items():
            for route in routes:
                self.assertRegex(server, r'@app\.(get|post)\("' + route.replace("/", r"\/") + r'"', (page, route))

    def test_the_wiring_keeps_no_address_and_the_routes_are_the_owners(self):
        server = _src("core", "api_server.py")
        middleware = server.split("async def _time_requests(", 1)[1].split("\napp.mount(", 1)[0]
        self.assertIn('getattr(request.scope.get("route"), "path", "")', middleware)
        self.assertIn('_ID_SEGMENT.sub("/{id}", request.url.path)', middleware)
        self.assertNotIn("query", middleware)
        self.assertIn('response.headers["Server-Timing"]', middleware)
        self.assertIn('@app.get("/api/admin/request-timing", dependencies=_admin_only)', server)
        self.assertIn('@app.post("/api/admin/request-timing/reset", dependencies=_admin_only)', server)
        self.assertTrue(rt.claim_sampler() or True)
        self.assertFalse(rt.claim_sampler())                       # the sampler starts once an instance


if __name__ == "__main__":
    unittest.main(verbosity=1)
