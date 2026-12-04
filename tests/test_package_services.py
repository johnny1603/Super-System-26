"""What a client's package covers NOW (core/package_services, 2026-12-04).

The hole: the package every gate reads was the ORIGINAL checkout only. A
service bought as an upgrade - or closed by hand after an in-chat offer - never
reached it, so the system sold organic and then answered `not_covered`.

The rule under test is for every service, not for organic.
"""
import os
import re
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SESSION_SECRET_KEY", "test-only-not-a-secret")

for _name, _attrs in (("anthropic", {"Anthropic": lambda *a, **k: None}), ("httpx", {}),
                      ("supabase", {"create_client": lambda *a, **k: None})):
    if _name not in sys.modules:
        _stub = types.ModuleType(_name)
        _stub.__dict__.update(_attrs)
        sys.modules[_name] = _stub

from core import branding, client_auth, client_journey as cj, package_services as ps, seo_report   # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def original(package_id="p1"):
    return {"action_type": "subscription_created", "created_at": "2026-10-01T10:00:00+00:00",
            "details": {"package_id": package_id, "package_name": "Meta + Google"}}


def upgrade(name, at="2026-11-01T10:00:00+00:00", **more):
    """An upgrade payment row. With no `more` it is EXACTLY what /api/upgrade-success wrote before the fix."""
    return {"action_type": "subscription_created", "created_at": at,
            "details": {"package_name": name, "monthly_management_total": 1550, "setup_fee_total": 0, "upgrade": True, **more}}


class Base(unittest.TestCase):
    def setUp(self):
        self.rows, self.packages, self.edits, self.clients = {}, {}, {}, {}
        self.grants = {}
        patches = [(cj, "_payment_rows", lambda cid: list(self.rows.get(cid) or [])),
                   (cj, "_lead_packages", lambda cid: list(self.packages.get(cid) or [])),
                   (client_auth, "exempt_package", lambda cid: dict(self.grants.get(cid) or {})),
                   (ps, "_read", lambda cid: dict(self.edits.get(cid) or {})),
                   (ps, "_write", lambda cid, value: self.edits.__setitem__(cid, value)),
                   (ps, "_client", lambda cid: dict(self.clients.get(cid) or {}))]
        self.saved = [(m, n, getattr(m, n)) for m, n, _ in patches]
        for module, name, value in patches:
            setattr(module, name, value)
        self.clients[40] = {"id": 40, "billing_exempt": False}
        self.packages[40] = [{"id": "p1", "name": "Meta + Google", "recommended_services": ["Meta Ads", "Google Ads"]}]

    def tearDown(self):
        for module, name, value in self.saved:
            setattr(module, name, value)

    def services(self, cid):
        return cj._chosen_package(cid).get("recommended_services") or []


class AnUpgradeCounts(Base):
    def test_the_row_the_route_wrote_was_skipped_and_is_now_part_of_the_package(self):
        # newest first, as the query returns them: the organic upgrade, then the original checkout
        self.rows[40] = [upgrade("חבילה מקיפה + קידום אורגני"), original()]
        purchased, upgrades = cj._purchased(40)
        self.assertEqual(purchased["recommended_services"], ["Meta Ads", "Google Ads"])   # all the old read ever returned
        self.assertFalse(seo_report.covered(purchased["recommended_services"]))          # = the client paid and got not_covered
        self.assertEqual(len(upgrades), 1)
        self.assertTrue(seo_report.covered(self.services(40)))
        self.assertEqual(seo_report.coverage(40), {"readable": True, "covered": True})   # the gate the audit reads
        self.assertTrue(cj.step_in_services("tiktok", self.services(40)))                # the same upgrade's TikTok counts too

    def test_it_is_the_rule_for_every_service_not_for_organic(self):
        cases = (("Meta + Google + TikTok", "tiktok"), ("Meta + Google + אווטאר דיגיטלי — בסיסי", "avatar"),
                 ("Meta + Google + ניהול יוטיוב", "youtube"))
        for name, step in cases:
            self.rows[40] = [original()]
            self.assertFalse(cj.step_in_services(step, self.services(40)), name)
            self.rows[40] = [upgrade(name), original()]
            self.assertTrue(cj.step_in_services(step, self.services(40)), name)
            self.assertNotIn(step, cj.capabilities_outside(self.services(40)), name)

    def test_a_row_written_after_the_fix_says_what_it_adds(self):
        self.rows[40] = [upgrade("anything", tier_id="full_seo", services=ps.tier_services("full_seo")), original()]
        self.assertEqual(ps.upgrade_keys(self.rows[40][0]["details"]), (("google_ads", "meta", "tiktok", "organic"), "recorded"))
        self.assertTrue(seo_report.covered(self.services(40)))
        self.assertEqual(ps.upgrade_keys({"tier_id": "avatar_basic"}), (("avatar",), "tier"))

    def test_a_row_that_cannot_be_read_adds_nothing_and_is_shown(self):
        self.rows[40] = [upgrade("חבילה שאף אחד לא מכיר"), original()]
        self.assertEqual(self.services(40), ["Meta Ads", "Google Ads"])                  # never guessed
        view = ps.view(40)
        self.assertEqual((view["unmapped_upgrades"], view["upgrades"][0]["read_from"]), (1, "unmapped"))

    def test_several_upgrades_add_up_and_nothing_is_listed_twice(self):
        self.rows[40] = [upgrade("Meta + Google + TikTok + ניהול יוטיוב", at="2026-11-20T10:00:00+00:00"),
                         upgrade("Meta + Google + TikTok"), original()]
        services = self.services(40)
        self.assertEqual(len(services), len({s.lower() for s in services}))
        self.assertEqual(sorted(ps.keys_in(services)), ["google_ads", "meta", "tiktok", "youtube"])

    def test_a_cancellation_still_ends_the_search_and_an_unreadable_purchase_stays_closed(self):
        self.rows[40] = [{"action_type": "subscription_cancelled", "details": {}}, upgrade("Meta + Google + TikTok"), original()]
        self.assertEqual(cj._chosen_package(40), {})
        self.rows[40] = [upgrade("Meta + Google + TikTok"), original("gone")]            # the checkout's package is not in the proposal
        self.assertEqual(cj._chosen_package(40), {})
        self.assertEqual(seo_report.coverage(40), {"readable": False, "covered": False})

    def test_every_self_service_tier_and_add_on_says_what_it_adds(self):
        from agents import onboarding_agent as oa
        tiers = oa.get_upgrade_tiers() + oa.get_avatar_upgrade_tiers(700) + [oa.get_youtube_standalone_addon(700)]
        self.assertGreaterEqual(len(tiers), 5)
        for tier in tiers:
            keys = ps.tier_keys(tier["id"])
            self.assertTrue(keys, f"tier {tier['id']} adds no service: add it to package_services.TIER_GRANTS")
            for key in keys:
                self.assertIn(key, client_auth.GRANTABLE_SERVICES, tier["id"])
            self.assertEqual(ps.upgrade_keys({"package_name": tier["name"]})[1], "name", tier["id"])   # older rows are read too
        for keys in list(ps.TIER_GRANTS.values()) + list(ps.TIER_PREFIX_GRANTS.values()):
            self.assertTrue(set(keys) <= set(client_auth.GRANTABLE_SERVICES))


class TheOwnersEdit(Base):
    def test_an_upgrade_closed_by_hand_enters_the_package_through_the_edit(self):
        self.rows[40] = [original()]
        self.assertFalse(seo_report.coverage(40)["covered"])
        view = ps.set_services(40, ["meta", "google_ads", "organic"])
        self.assertEqual(self.edits[40]["add"], ["organic"])                              # stored as the difference
        self.assertEqual(self.edits[40]["remove"], [])
        self.assertTrue(view["gates"]["organic"])
        self.assertTrue(seo_report.coverage(40)["covered"])
        self.assertEqual({o["key"]: o["source"] for o in view["options"] if o["on"]},
                         {"meta": "purchased", "google_ads": "purchased", "organic": "owner"})
        self.assertEqual(len(self.edits[40]["history"]), 1)

    def test_a_later_upgrade_still_adds_to_an_edited_package(self):
        self.rows[40] = [original()]
        ps.set_services(40, ["meta", "google_ads", "organic"])
        self.rows[40] = [upgrade("Meta + Google + TikTok"), original()]
        self.assertEqual(sorted(ps.keys_in(self.services(40))), ["google_ads", "meta", "organic", "tiktok"])

    def test_a_service_can_be_taken_out_and_put_back(self):
        self.rows[40] = [original()]
        ps.set_services(40, ["meta"])
        self.assertEqual(ps.keys_in(self.services(40)), ["meta"])
        self.assertEqual(self.edits[40]["remove"], ["google_ads"])
        ps.set_services(40, ["meta", "google_ads"])
        self.assertEqual(sorted(ps.keys_in(self.services(40))), ["google_ads", "meta"])
        self.assertEqual((self.edits[40]["add"], self.edits[40]["remove"]), ([], []))

    def test_refusals(self):
        self.rows[40] = [original()]
        with self.assertRaises(ValueError):
            ps.set_services(40, ["meta", "teleport"])
        self.rows[41], self.clients[41] = [], {"id": 41, "billing_exempt": False}
        with self.assertRaises(ValueError):                                               # a paying client with no readable purchase
            ps.set_services(41, ["organic"])
        self.edits[41] = {"add": ["organic"], "remove": []}
        self.assertEqual(cj._chosen_package(41), {})                                      # and an edit never stands in for one

    def test_an_edit_that_cannot_be_read_closes_every_gate(self):
        self.rows[40] = [original()]

        def boom(cid):
            raise RuntimeError("db down")
        ps._read = boom
        self.assertEqual(cj._chosen_package(40), {})


class ATestAccountIsABillingExemptionNeverAGate(Base):
    def setUp(self):
        super().setUp()
        self.clients[27] = {"id": 27, "billing_exempt": True}
        self.grants[27] = {"id": "admin_grant", "name": "חשבון פנימי — ללא חיוב", "billing_exempt": True,
                           "recommended_services": ["website", "google ads", "media"], "monthly_breakdown": {}}

    def test_an_internal_account_without_organic_is_refused_like_anyone(self):
        self.assertEqual(seo_report.coverage(27), {"readable": True, "covered": False})
        self.assertFalse(ps.view(27)["gates"]["organic"])
        self.assertEqual(sorted(ps.view(27)["gates"]), ["branding", "not_in_package", "organic"])   # no bypass to report

    def test_it_gets_organic_the_way_a_client_does_through_the_edit(self):
        view = ps.set_services(27, ["website", "google_ads", "media", "organic"])
        self.assertEqual(seo_report.coverage(27), {"readable": True, "covered": True})
        self.assertEqual((view["source"], view["billing_exempt"]), ("owner_grant", True))

    def test_an_account_created_with_no_grant_row_can_be_given_its_first_services(self):
        self.grants[27] = {}
        self.assertEqual(cj._chosen_package(27), {})
        ps.set_services(27, ["website", "organic"])
        self.assertEqual(sorted(ps.keys_in(self.services(27))), ["organic", "website"])
        self.assertTrue(cj._chosen_package(27)["billing_exempt"])

    def test_the_rule_never_reads_the_billing_flag_to_decide_coverage(self):
        source = _src("core", "package_services.py")
        body = source.split('"""', 2)[2]
        for name in ("_merge", "has", "upgrade_keys", "tier_keys", "keys_in"):
            chunk = body.split(f"def {name}(", 1)[1].split("\ndef ", 1)[0]
            self.assertNotIn("billing_exempt", chunk, name)
        self.assertNotIn("billing_exempt", _src("core", "seo_report.py").split("def coverage(", 1)[1].split("\ndef ", 1)[0])

    def test_the_form_can_grant_organic_and_branding_at_creation(self):
        self.assertEqual(client_auth.GRANTABLE_SERVICES["organic"], "organic seo")
        self.assertTrue(seo_report.covered([client_auth.GRANTABLE_SERVICES["organic"]]))
        self.assertTrue(branding.covered([client_auth.GRANTABLE_SERVICES["branding"]]))
        self.assertTrue(cj.step_in_services("website", ["organic seo"]))                 # organic needs the site connected
        self.assertFalse(ps.has("website", ["organic seo"]))                             # but it is not a website purchase


class Wiring(unittest.TestCase):
    def test_an_article_from_the_chat_is_checked_against_the_package_for_an_internal_account_too(self):
        from core import client_settings
        self.assertTrue(client_settings.defaults(True)["article_package_check"])        # the owner, 2026-12-05
        self.assertTrue(client_settings.defaults(False)["article_package_check"])

    def test_the_paid_upgrade_row_records_what_it_adds(self):
        server = _src("core", "api_server.py")
        route = server.split('@app.get("/api/upgrade-success")', 1)[1].split("\n@app.", 1)[0]
        self.assertIn("added = package_services.tier_services(tier_id)", route)
        self.assertIn('"tier_id": tier_id, "services": added', route)
        self.assertIn("has no services mapping", route)                                   # an unmapped tier is said, not swallowed

    def test_the_owner_has_a_view_and_an_edit_and_they_are_admin_only(self):
        server = _src("core", "api_server.py")
        for method in ("get", "put"):
            route = server.split(f'@app.{method}("/api/admin/clients/{{client_id}}/services")', 1)[1].split("\n@app.", 1)[0]
            self.assertIn("_require_admin(request)", route, method)
        page = _src("dashboard", "admin", "index.html")
        keys = re.findall(r"\['(\w+)', '", page.split("const GRANTABLE = [", 1)[1].split("];", 1)[0])
        self.assertEqual(sorted(keys), sorted(client_auth.GRANTABLE_SERVICES))
        self.assertIn("loadServicesSection(clientId);", page)
        self.assertIn('id="servicesArea"', page)

    def test_the_store_is_cleared_with_the_client_and_kept_off_the_settings_screen(self):
        for name in ("client_deletion.py", "deletion_guard.py", "admin_service.py"):
            self.assertIn("client_services:", _src("core", name), name)

    def test_an_offer_closed_by_hand_tells_the_owner_the_step(self):
        self.assertIn("tick ", _src("agents", "support_agent.py").split("got an in-chat UPGRADE proposal", 1)[1][:400])

    def test_every_gate_reads_the_one_package(self):
        for rel in (("core", "seo_report.py"), ("core", "branding.py"), ("core", "gmail_agent_plan.py"),
                    ("core", "content_team.py"), ("agents", "website_agent.py")):
            self.assertIn("_chosen_package", _src(*rel), rel[-1])
        self.assertIn("package_services.apply(client_id, package, upgrades)", _src("core", "client_journey.py"))


if __name__ == "__main__":
    unittest.main()
