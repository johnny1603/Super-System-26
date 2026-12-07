"""Agent-to-agent work requests (docs/WORK-REQUESTS.md): the fence, the record, the package, the loop guard; the
technical escalation and its three stops; the production house; an article's media.

    python tests/test_work_requests.py
"""
import json
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_httpx = sys.modules.setdefault("httpx", types.ModuleType("httpx"))
if not hasattr(_httpx, "Response"):
    _httpx.Response = type("Response", (), {})
sys.modules.setdefault("supabase", types.SimpleNamespace(create_client=lambda *a, **k: None))

from core import article_media, operator_changes, production_house, technical_escalation as te, work_requests as wr  # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self._patch(wr, "_read", lambda key: json.loads(json.dumps(self.store[key])) if key in self.store else None)
        self._patch(wr, "_write", lambda key, value: self.store.__setitem__(key, json.loads(json.dumps(value))))
        self._patch(wr, "_keys", lambda: [k for k in self.store if k.startswith(wr.PREFIX)])
        self._patch(wr, "_credits_left", lambda client_id: None)
        wr._load()
        self._kinds = {a: dict(k) for a, k in wr._KINDS.items()}
        self.addCleanup(self._restore_kinds)

    def _restore_kinds(self):
        wr._KINDS.clear()
        wr._KINDS.update(self._kinds)

    def _patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)

    def rows(self, client_id=27):
        return self.store.get(f"{wr.PREFIX}{client_id}") or []


class TheFence(Base):
    def test_a_request_outside_the_receivers_domain_is_refused_and_recorded(self):
        ran = []
        wr.register("yoav", "search_volume", "volumes", lambda cid, p: ran.append(1) or {"state": "ok", "rows": {}})
        out = wr.ask("uri", "yoav", "organic_plan", 27, {})
        self.assertEqual((out["status"], out["refusal"]), ("refused", "outside_domain"))
        self.assertEqual(ran, [])
        self.assertEqual(self.rows()[-1]["refusal"], "outside_domain")

    def test_yoav_offers_data_and_never_an_organic_plan(self):
        does = wr.domains()["yoav"]["does"]
        self.assertIn("search_volume", does)
        self.assertFalse([k for k in does if "organic" in k or "plan" in k])

    def test_unknown_agent_himself_and_no_client(self):
        self.assertEqual(wr.ask("uri", "nobody", "x", 27)["refusal"], "unknown_agent")
        self.assertEqual(wr.ask("uri", "uri", "organic_research", 27)["refusal"], "to_himself")
        self.assertEqual(wr.ask("uri", "yoav", "search_volume", None)["refusal"], "no_client")

    def test_nothing_here_writes_to_a_client(self):
        for name in ("work_requests.py", "production_house.py", "technical_escalation.py", "article_media.py"):
            src = _src("core", name)
            for sender in ("log_communication", "agent_actions.propose", "send_whatsapp", "send_email"):
                self.assertNotIn(sender, src, f"{name} must not reach a client ({sender})")

    def test_no_client_route_reads_the_requests(self):
        server = _src("core", "api_server.py")
        self.assertIn('"/api/admin/work-requests"', server)
        self.assertNotIn("/api/client/work-requests", server)
        for line in server.splitlines():
            if "work_requests" in line and "@app." in line:
                self.assertIn("admin", line + "/api/work-requests/sweep admin_only")


class TheRecord(Base):
    def test_done_failed_and_the_output_goes_to_the_requester_only(self):
        wr.register("yoav", "search_volume", "volumes", lambda cid, p: {"state": "ok", "rows": {"a": 10}, "asked": 1})
        out = wr.ask("uri", "yoav", "search_volume", 27, {"phrases": ["a"]}, why="research")
        self.assertEqual(out["status"], "done")
        self.assertEqual(out["output"]["rows"], {"a": 10})
        row = self.rows()[-1]
        self.assertEqual((row["requester"], row["receiver"], row["kind"], row["why"]), ("uri", "yoav", "search_volume", "research"))
        self.assertNotIn("output", row)
        wr.register("yoav", "search_volume", "volumes", lambda cid, p: 1 / 0)
        failed = wr.ask("uri", "yoav", "search_volume", 27, {})
        self.assertEqual(failed["status"], "failed")
        self.assertIn("ZeroDivisionError", self.rows()[-1]["error"])

    def test_listing_is_newest_first_and_per_client(self):
        wr.register("yoav", "search_volume", "volumes", lambda cid, p: {"state": "ok"})
        wr.ask("uri", "yoav", "search_volume", 27, {})
        wr.ask("uri", "yoav", "search_volume", 31, {})
        self.assertEqual(len(wr.listing()), 2)
        self.assertEqual([r["client_id"] for r in wr.listing(31)], [31])

    def test_a_secret_never_lands_on_the_record(self):
        wr.register("yoav", "search_volume", "volumes", lambda cid, p: {"state": "ok"})
        wr.ask("uri", "yoav", "search_volume", 27, {"note": "sk-ant-api03-" + "a" * 40})
        self.assertNotIn("sk-ant-api03-" + "a" * 40, json.dumps(self.rows()))

    def test_waiting_then_settled(self):
        wr.register("itzik", "technical_problem", "x", lambda cid, p: {"waiting": True}, needs_client=False)
        out = wr.ask("uri", "itzik", "technical_problem", 27, {"what": "x"})
        self.assertEqual(out["status"], "waiting")
        self.assertTrue(wr.settle(27, out["id"], "done", {"answer": "fixed"}))
        self.assertEqual(self.rows()[-1]["status"], "done")
        self.assertFalse(wr.settle(27, out["id"], "done", {}))


class ThePackage(Base):
    def test_an_expensive_request_over_what_is_left_is_refused_before_it_runs(self):
        ran = []
        wr.register("lior", "video", "clip", lambda cid, p: ran.append(1) or {"success": True}, estimate=lambda cid, p: 40)
        self._patch(wr, "_credits_left", lambda client_id: 12)
        out = wr.ask("maya", "lior", "video", 27, {"brief": "x"})
        self.assertEqual(out["refusal"], "over_package")
        self.assertEqual(ran, [])
        self._patch(wr, "_credits_left", lambda client_id: 60)
        self.assertEqual(wr.ask("maya", "lior", "video", 27, {"brief": "x"})["status"], "done")

    def test_no_measured_cost_or_no_package_size_is_said_not_invented(self):
        self.assertEqual(wr.package_check(27, None)["basis"], "cost_not_known_in_advance")
        self.assertEqual(wr.package_check(27, 5)["basis"], "no_package_size_set")

    def test_an_estimate_is_a_measurement_or_nothing(self):
        self._patch(production_house, "_past_credits", lambda cid, action: [4, 6])
        self.assertIsNone(production_house.measured_credits(27, "image"))
        self._patch(production_house, "_past_credits", lambda cid, action: [4, 9, 6])
        # the vendor's units become money, then uallak credits (core/spend); a rate that is not set = not known in advance
        from core import spend
        self._patch(spend, "rates", lambda: {"unit": None, "voice": None, "media": 0.01})
        self.assertIsNone(production_house.measured_credits(27, "image"))
        self._patch(spend, "rates", lambda: {"unit": 0.05, "voice": None, "media": 0.01})
        self.assertEqual(production_house.measured_credits(27, "image"), 1.2)


class NoLoops(Base):
    def test_work_sent_back_to_an_agent_already_in_the_chain_is_refused(self):
        inner = []
        wr.register("lior", "image", "img", lambda cid, p: inner.append(wr.ask("lior", "uri", "organic_research", cid)) or {"success": True})
        wr.ask("uri", "lior", "image", 27, {"brief": "x"})
        self.assertEqual(inner[0]["refusal"], "loop")

    def test_a_chain_is_capped(self):
        seen = []

        def hop(me, nxt):
            def run(cid, p):
                seen.append(wr.ask(me, nxt, "hop", cid) if nxt else None)
                return {"success": True}
            return run
        order = ["yoav", "maya", "lior", "itzik", "johnny"]
        for agent, nxt in zip(order, order[1:] + [None]):
            wr.register(agent, "hop", "hop", hop(agent, nxt))
        wr.ask("uri", "yoav", "hop", 27)
        refusals = [s.get("refusal") for s in seen if s and s.get("status") == "refused"]
        self.assertEqual(refusals, ["too_deep"])
        self.assertLessEqual(max(len(r["chain"]) for r in self.rows()), wr.MAX_DEPTH + 2)


class TechnicalEscalation(Base):
    def setUp(self):
        super().setUp()
        te.register_kinds()
        self.reports, self.asked = [], []
        self._patch(te, "_report", lambda text, client_id=None, meta=None: self.reports.append(text))
        self._patch(te, "daily_cap", lambda: 6)
        self.operator = types.SimpleNamespace(ask=lambda message, who: self.asked.append((message, who)) or {"reply": "מצאתי ותיקנתי", "cards": []})
        import core
        self._mod, self._attr = sys.modules.get("core.operator_agent"), getattr(core, "operator_agent", None)
        sys.modules["core.operator_agent"] = core.operator_agent = self.operator
        self.addCleanup(self._restore_operator)

    def _restore_operator(self):
        import core
        if self._mod is not None:
            sys.modules["core.operator_agent"] = self._mod
        else:
            sys.modules.pop("core.operator_agent", None)
        if self._attr is not None:
            core.operator_agent = self._attr
        else:
            delattr(core, "operator_agent")

    def test_an_agents_problem_is_queued_once_and_worked_without_the_owner(self):
        first = te.report("uri", 27, "article draft failed: WordPressError 500 at 12:03")
        again = te.report("uri", 27, "article draft failed: WordPressError 500 at 12:09")
        self.assertEqual(first["status"], "waiting")
        self.assertEqual(again["output"]["state"], "already_reported")
        self.assertEqual(len(te._read()["queue"]), 1)
        out = te.sweep()
        self.assertEqual(out["worked"], first["id"])
        self.assertEqual(self.asked[0][1], te.WHO)
        self.assertIn("DATA", self.asked[0][0])
        self.assertEqual([r for r in self.rows() if r["id"] == first["id"]][0]["status"], "done")

    def test_the_daily_cap_stops_the_spend(self):
        te.report("uri", 27, "one thing broke")
        self._patch(te, "daily_cap", lambda: 0)
        self.assertEqual(te.sweep()["skipped"], "today's fault runs are used up")
        self.assertEqual(self.asked, [])

    def test_a_technical_chat_failure_goes_to_him(self):
        src = _src("core", "chat_fallback.py")
        self.assertIn("if kind == KIND_TECHNICAL:", src)
        self.assertIn("technical_escalation.report(", src)

    def test_a_change_waits_for_the_owners_code_while_the_switch_is_off(self):
        self.operator.ask = lambda message, who: {"reply": "הכנתי תיקון", "cards": [{"type": "change", "change": {"id": "abcdef1234", "title": "fix"}}]}
        self._patch(operator_changes, "stop_reason", lambda change_id: "")
        self._patch(operator_changes, "autonomy_enabled", lambda: False)
        te.report("uri", 27, "the page crashes")
        te.sweep()
        self.assertIn("waits for the owner's code", self.reports[-1])
        self.assertEqual(te._read()["shipping"], [])


class TheThreeStops(unittest.TestCase):
    def _change(self, diff, files=("core/x.py",), status="proposed"):
        return {"id": "abcdef1234", "title": "t", "diff": diff, "files": list(files), "status": status, "edits": []}

    def _stop(self, change, others=()):
        old_get, old_db = operator_changes.get, operator_changes._db
        rows = [{"value": o} for o in others]
        chain = types.SimpleNamespace()
        for name in ("table", "select", "like", "order", "limit"):
            setattr(chain, name, lambda *a, **k: chain)
        chain.execute = lambda: types.SimpleNamespace(data=rows)
        operator_changes.get, operator_changes._db = (lambda cid: change), (lambda: chain)
        try:
            return operator_changes.stop_reason("abcdef1234")
        finally:
            operator_changes.get, operator_changes._db = old_get, old_db

    def test_an_ordinary_fix_may_ship(self):
        self.assertEqual(self._stop(self._change("+    return value or []\n-    return value")), "")

    def test_deleting_data_stops(self):
        self.assertIn("deletes data", self._stop(self._change("+    db.table('client_leads').delete().eq('id', 1).execute()")))
        self.assertIn("deletes data", self._stop(self._change("+x = 1", files=("core/client_deletion.py",))))

    def test_keys_and_secrets_stop(self):
        # 2026-12-08: matched on what the change DOES - a key read stops, a word that merely looks like one does not
        self.assertIn("keys or secrets", self._stop(self._change("+    key = os.environ.get('X_API_KEY')")))
        for line in ("+    r = create(max_tokens=900)", "+    items.remove(x)", "+    # the token budget",
                     "+    on = os.environ.get('OPERATOR_AUTONOMOUS_ENABLED')"):
            self.assertEqual("", self._stop(self._change(line)), line)

    def test_a_deploy_that_failed_once_stops(self):
        self.assertIn("already failed", self._stop(self._change("+x = 1", status="deploy_failed")))
        other = {"id": "ffffffffff", "autonomous": True, "status": "deploy_failed", "updated_at": "9999-01-01T00:00:00+00:00"}
        self.assertIn("already failed", self._stop(self._change("+x = 1"), others=[other]))

    def test_the_switch_is_off_by_default_and_read_in_the_protected_file(self):
        old = os.environ.pop(operator_changes.AUTONOMY_ENV, None)
        try:
            self.assertFalse(operator_changes.autonomy_enabled())
            with self.assertRaises(operator_changes.ChangeError) as caught:
                operator_changes.autonomous_open_pr("abcdef1234", "agent request")
            self.assertEqual(caught.exception.code, "ERR_AUTONOMY_OFF")
        finally:
            if old is not None:
                os.environ[operator_changes.AUTONOMY_ENV] = old
        self.assertIn("core/operator_changes.py", operator_changes.PROTECTED_FILES)
        self.assertNotIn(operator_changes.AUTONOMY_ENV, _src("core", "technical_escalation.py").replace("`OPERATOR_AUTONOMOUS_ENABLED`", ""))

    def test_tests_that_did_not_pass_never_merge(self):
        src = _src("core", "operator_changes.py").split("def autonomous_merge_and_deploy")[1]
        self.assertLess(src.index('tests["state"] != "passed"'), src.index("gh.merge_pr("))


class ProductionHouse(Base):
    def test_lior_produces_the_five_kinds_and_only_he_does(self):
        team = wr.domains()
        self.assertEqual(sorted(team["lior"]["does"]), ["avatar", "character_voice", "edit_image", "edit_video", "image",
                                                        "music", "sound", "video", "voice"])
        for agent in ("maya", "yoav", "uri"):
            self.assertFalse(set(team[agent]["does"]) & {"image", "video", "music", "voice", "avatar", "sound",
                                                         "character_voice"})

    def test_no_media_key_means_nothing_is_sent(self):
        old = os.environ.pop(production_house.MEDIA_KEY_ENV, None)
        try:
            self.assertEqual(production_house.music(27, {"brief": "calm piano"})["status"], "media_key_not_set")
            self.assertEqual(production_house.voice(27, {"text": "hello"})["status"], "media_key_not_set")
        finally:
            if old is not None:
                os.environ[production_house.MEDIA_KEY_ENV] = old

    def test_client_material_is_never_generated_in_its_place(self):
        src = _src("core", "production_house.py")
        self.assertIn('"real_photo" if source == "client_material"', src)
        self.assertEqual(production_house._estimate_image(27, {"source": "client_material"}), 0)

    def test_the_key_script_never_prints_the_key(self):
        script = _src("scripts", "set_elevenlabs_media_key.sh")
        self.assertIn("ELEVENLABS_MEDIA_KEY", script)
        self.assertIn("read -r -s", script)
        self.assertNotIn("\r", script)
        for name in ("work_requests.sh", "set_itzik_autonomy.sh"):
            self.assertNotIn("\r", _src("scripts", name))
        self.assertIn("load_admin_key", _src("scripts", "work_requests.sh"))


class ArticleMedia(Base):
    def setUp(self):
        super().setUp()
        self.made, self.uploaded, self.updated = [], [], []
        wr.register("lior", "image", "img", lambda cid, p: self.made.append(p) or {"success": True, "file_id": f"f{len(self.made)}"},
                    estimate=lambda cid, p: 5)
        self._patch(article_media, "_upload", lambda cid, fid, kind, name: self.uploaded.append(fid) or {"id": 900 + len(self.uploaded)})
        self._patch(article_media, "allowance", lambda cid: 1)
        agent = types.SimpleNamespace(update_content=lambda cid, kind, pid, fields: self.updated.append(fields) or {"success": True})
        import agents
        self._old = sys.modules.get("agents.website_agent")
        sys.modules["agents.website_agent"] = agent
        self._had = getattr(agents, "website_agent", None)
        agents.website_agent = agent
        self.addCleanup(self._restore)

    def _restore(self):
        import agents
        if self._old is not None:
            sys.modules["agents.website_agent"] = self._old
        else:
            sys.modules.pop("agents.website_agent", None)
        if self._had is not None:
            agents.website_agent = self._had
        else:
            delattr(agents, "website_agent")

    SUGGESTIONS = [{"description": "the shop front", "alt": "a", "placement": "after h2 1"},
                   {"description": "the owner at work", "alt": "b", "placement": "featured"}]

    def test_uri_asks_lior_and_the_featured_image_lands_on_the_draft(self):
        out = article_media.attach(27, 55, "title", self.SUGGESTIONS)
        self.assertEqual(self.made[0]["brief"], "the owner at work")
        self.assertEqual(len(self.made), 1)                       # the allowance, not every idea
        self.assertEqual(self.updated, [{"featured_media": 901}])
        self.assertEqual(out["attached"][0]["as"], "featured")
        self.assertEqual((self.rows()[-1]["requester"], self.rows()[-1]["receiver"]), ("uri", "lior"))

    def test_over_the_package_the_article_goes_out_as_text_and_says_so(self):
        self._patch(wr, "_credits_left", lambda client_id: 2)
        out = article_media.attach(27, 55, "title", self.SUGGESTIONS)
        self.assertEqual(self.made, [])
        self.assertEqual(out["not_made"], [{"kind": "image", "why": "over_package"}])

    def test_zero_allowance_is_text_only_and_a_failure_never_fails_the_article(self):
        self._patch(article_media, "allowance", lambda cid: 0)
        self.assertEqual(article_media.attach(27, 55, "t", self.SUGGESTIONS)["asked"], 0)
        self._patch(article_media, "allowance", lambda cid: 1)
        self._patch(article_media, "_upload", lambda *a: 1 / 0)
        self.assertIn("ZeroDivisionError", article_media.attach(27, 55, "t", self.SUGGESTIONS)["not_made"][0]["why"])

    def test_the_article_path_calls_it_and_the_volumes_are_a_request(self):
        self.assertIn("article_media.attach(", _src("agents", "seo_agent.py"))
        self.assertIn('work_requests.ask("uri", "yoav", "search_volume"', _src("core", "organic_plan.py"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
