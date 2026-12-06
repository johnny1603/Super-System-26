"""2026-12-07: an approval nobody completed closes itself (core/operator_stale); the client's own file is EDITED
(core/media_edit); an article's media stands INSIDE the text (core/article_media); a fault anywhere reaches the
operator (core/technical_escalation.fault).

    python tests/test_four_things.py
"""
import json
import os
import sys
import time
import types
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_httpx = sys.modules.setdefault("httpx", types.ModuleType("httpx"))
if not hasattr(_httpx, "Response"):
    _httpx.Response = type("Response", (), {})
sys.modules.setdefault("supabase", types.SimpleNamespace(create_client=lambda *a, **k: None))

from core import article_media, media_edit, operator_changes, operator_gate, operator_stale  # noqa: E402
from core import production_house, technical_escalation as te, work_requests as wr  # noqa: E402


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Patching(unittest.TestCase):
    def _patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)


class _Query:
    def __init__(self, rows, mode="select"):
        self.rows, self.mode, self.tests, self.payload = rows, mode, [], None

    def select(self, *_):
        return self

    def like(self, _col, pattern):
        self.tests.append(lambda k: k.startswith(pattern.rstrip("%")))
        return self

    def eq(self, _col, value):
        self.tests.append(lambda k: k == value)
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, _n):
        return self

    def delete(self):
        self.mode = "delete"
        return self

    def upsert(self, row, **_k):
        self.mode, self.payload = "upsert", row
        return self

    def execute(self):
        if self.mode == "upsert":
            self.rows[self.payload["key"]] = json.loads(json.dumps(self.payload["value"]))
            return types.SimpleNamespace(data=[self.payload])
        hit = [k for k in list(self.rows) if all(t(k) for t in self.tests)]
        if self.mode == "delete":
            return types.SimpleNamespace(data=[{"key": k, "value": self.rows.pop(k)} for k in hit])
        return types.SimpleNamespace(data=[{"key": k, "value": json.loads(json.dumps(self.rows[k]))} for k in hit])


class _Db:
    def __init__(self, rows):
        self.rows = rows

    def table(self, _name):
        return _Query(self.rows)


def _ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


class StaleApprovals(Patching):
    def setUp(self):
        self.rows = {}
        db = _Db(self.rows)
        self._patch(operator_changes, "_db", lambda: db)
        self._patch(operator_gate, "_db", lambda: db)
        self.audit, self.told = [], []
        from core import operator_actions, operator_agent
        self._patch(operator_actions, "audit", lambda text, who="operator": self.audit.append(text))
        self._patch(operator_agent, "_store", lambda *a, **k: self.told.append(a[2]))
        self._patch(operator_changes, "_save", self._save)          # keeps the age the test wrote
        operator_stale._last[0] = 0.0

    def _save(self, change):
        self.rows[operator_changes.PREFIX + change["id"]] = json.loads(json.dumps(change))

    def change(self, cid, status, hours, **more):
        self.rows[operator_changes.PREFIX + cid] = {"id": cid, "title": f"fix {cid}", "status": status,
                                                    "created_at": _ago(hours), "updated_at": _ago(hours), **more}

    def test_a_code_never_used_is_removed_and_a_live_one_is_not(self):
        self.rows[operator_gate.PREFIX + "old"] = {"exp": time.time() - 5, "purpose": "open_pr"}
        self.rows[operator_gate.PREFIX + "live"] = {"exp": time.time() + 300, "purpose": "open_pr"}
        self.assertEqual(operator_gate.sweep(), 1)
        self.assertEqual([k for k in self.rows], [operator_gate.PREFIX + "live"])

    def test_a_proposal_nobody_approved_closes_with_its_reason_and_a_fresh_one_stays(self):
        self.change("aaaaaaaa1", "proposed", operator_changes.PROPOSED_HOURS + 1)
        self.change("bbbbbbbb2", "proposed", 2)
        out = operator_stale.run(force=True)
        self.assertEqual([(c["id"], c["reason"], c["was"]) for c in out["changes"]],
                         [("aaaaaaaa1", "not_approved_in_time", "proposed")])
        closed = self.rows[operator_changes.PREFIX + "aaaaaaaa1"]
        self.assertEqual((closed["status"], closed["closed_reason"], closed["closed_from"]),
                         ("closed", "not_approved_in_time", "proposed"))
        self.assertEqual(self.rows[operator_changes.PREFIX + "bbbbbbbb2"]["status"], "proposed")
        self.assertIn("closed_reason", operator_changes.public(closed))

    def test_an_open_pull_request_is_closed_on_github_before_its_change(self):
        from core import operator_github as gh
        calls = []
        self._patch(gh, "pr_state", lambda n: {"merged": False, "state": "open"})
        self._patch(gh, "close_pr", lambda n: calls.append(n) or "closed")
        self.change("cccccccc3", "pr_open", operator_changes.PR_HOURS + 1, pr_number=41)
        out = operator_stale.run(force=True)
        self.assertEqual(calls, [41])
        self.assertEqual(out["changes"][0]["reason"], "pr_not_merged_in_time")

    def test_what_github_did_not_confirm_stays_open_and_is_said(self):
        from core import operator_github as gh

        def down(_n):
            raise RuntimeError("github down")
        self._patch(gh, "pr_state", down)
        self.change("dddddddd4", "pr_open", operator_changes.PR_HOURS + 1, pr_number=42)
        out = operator_stale.run(force=True)
        self.assertEqual(out["changes"], [])
        self.assertEqual(self.rows[operator_changes.PREFIX + "dddddddd4"]["status"], "pr_open")
        self.assertEqual(out["not_closed"][0]["what"], "change dddddddd4")
        self.assertIn("dddddddd4", self.told[-1])

    def test_the_owner_is_told_what_closed_and_silence_when_nothing_did(self):
        self.assertFalse(operator_stale.run(force=True)["reported"])
        self.assertEqual(self.told, [])
        self.change("eeeeeeee5", "proposed", 100)
        self.rows[operator_gate.PREFIX + "x"] = {"exp": 1}
        out = operator_stale.run(force=True)
        self.assertTrue(out["reported"])
        self.assertIn("eeeeeeee5", self.told[-1])
        self.assertTrue(any("CLOSED" in a for a in self.audit))

    def test_a_closed_change_cannot_be_approved_and_the_sweep_is_throttled_and_wired(self):
        self.assertNotIn("closed", operator_changes.OPEN_STATUSES)
        operator_stale.run(force=True)
        self.assertEqual(operator_stale.run(), {"skipped": "recently"})
        api = _src("core", "api_server.py")
        self.assertIn("operator_stale.run()", api)
        self.assertIn('"/api/admin/approvals/sweep"', api)
        self.assertIn("operator_stale.run(by=\"operator\", force=True)", _src("core", "operator_actions.py"))
        script = _src("scripts", "clear_stale_approvals.sh")
        self.assertIn("load_admin_key", script)
        self.assertNotIn("echo \"$AK", script)
        with open(os.path.join(ROOT, "scripts", "clear_stale_approvals.sh"), "rb") as f:
            self.assertNotIn(b"\r\n", f.read())
        self.assertIn("closed_reason", _src("dashboard", "assets", "itzik-chat.js"))


class TheEditingBench(Patching):
    FACTS = {"seconds": 60.0, "width": 1920, "height": 1080, "has_sound": True, "has_picture": True}

    def test_a_plan_is_checked_value_by_value_and_ordered_by_us(self):
        plan = media_edit.clean_plan([{"op": "fade"}, {"op": "trim", "start": 2, "end": 30}, {"op": "tighten"}])
        self.assertEqual([s["op"] for s in plan], ["trim", "tighten", "fade"])
        for bad in ([{"op": "shell", "cmd": "rm"}], [{"op": "trim", "start": 9, "end": 3}], [{"op": "speed", "factor": 9}],
                    [{"op": "reframe", "format": "1080:1920; rm"}], [{"op": "music", "file_id": "a b;c"}], [], "x",
                    [{"op": "trim", "start": 0}, {"op": "trim", "start": 1}]):
            with self.assertRaises(media_edit.EditError):
                media_edit.clean_plan(bad)
        with self.assertRaises(media_edit.EditError):
            media_edit.clean_plan([{"op": "tighten"}], "image")

    def test_what_stays_is_arithmetic_the_trim_minus_cuts_minus_measured_dead_air(self):
        plan = media_edit.clean_plan([{"op": "trim", "start": 5, "end": 50}, {"op": "cut", "ranges": [[10, 20]]},
                                      {"op": "tighten"}])
        keep = media_edit.keep_segments(60.0, plan, quiet=[[30.0, 33.0]])
        self.assertEqual(keep, [[5.0, 10.0], [20.0, 30.15], [32.85, 50.0]])
        with self.assertRaises(media_edit.EditError):
            media_edit.keep_segments(60.0, media_edit.clean_plan([{"op": "cut", "ranges": [[0, 60]]}]))
        self.assertEqual(media_edit.parse_silences("silence_start: 1.5\nx silence_end: 4.25 | d\nsilence_start: 9"),
                         [[1.5, 4.25]])

    def test_the_command_is_built_from_numbers_and_the_format_table(self):
        from core import social_formats
        self._patch(media_edit, "_bin", lambda name: name)
        plan = media_edit.clean_plan([{"op": "trim", "start": 0, "end": 20}, {"op": "reframe", "format": social_formats.VERTICAL},
                                      {"op": "level_sound"}, {"op": "fade"}, {"op": "music", "brief": "calm"}])
        keep = media_edit.keep_segments(60.0, plan)
        args = media_edit.build_command(["in0.mp4", "bed.mp3"], self.FACTS, plan, keep, "out.mp4", music_at=1)
        graph = args[args.index("-filter_complex") + 1]
        w, h = social_formats.get(social_formats.VERTICAL).size
        self.assertIn(f"crop={w}:{h}", graph)
        self.assertIn("between(t,0.0,20.0)", graph)
        self.assertIn("loudnorm", graph)
        self.assertIn("amix", graph)
        self.assertEqual(args[args.index("bed.mp3") - 3:args.index("bed.mp3")], ["-stream_loop", "-1", "-i"])
        muted = media_edit.build_command(["in0.mp4"], self.FACTS, media_edit.clean_plan([{"op": "mute"}]),
                                         [[0.0, 60.0]], "out.mp4")
        self.assertIn("-an", muted)
        self.assertNotIn("select=", muted[muted.index("-filter_complex") + 1])       # the whole clip: nothing dropped

    def test_no_size_is_written_in_the_bench_and_no_words_reach_a_command(self):
        src = _src("core", "media_edit.py")
        for literal in ("1080", "1920", "1350"):
            self.assertNotIn(literal, src)
        self.assertNotIn("shell=True", src)
        self.assertIn("NEVER RUN LIVE", src)

    def test_the_planner_says_what_it_cannot_do_and_never_approximates(self):
        def model(system, user, **k):
            self.assertIn('"language": "he"', user)
            return {"plan": [{"op": "tighten"}, {"op": "bogus"}], "cannot": ["captions"]}
        with self.assertRaises(media_edit.EditError):
            media_edit.plan_from_request(27, "x", self.FACTS, call=model)
        ok = media_edit.plan_from_request(27, "x", self.FACTS, call=lambda *a, **k: {"plan": [{"op": "tighten"}], "cannot": ["captions"]})
        self.assertEqual((ok["plan"], ok["cannot"]), ([{"op": "tighten"}], ["captions"]))
        with self.assertRaises(media_edit.EditError) as nothing:
            media_edit.plan_from_request(27, "x", self.FACTS, call=lambda *a, **k: {"plan": [], "cannot": ["captions"]})
        self.assertEqual(nothing.exception.code, "cannot_do")

    def test_an_edit_is_a_new_file_and_a_refusal_has_a_name(self):
        saved = []
        self._patch(media_edit, "_meta", lambda cid, fid: {"name": "shop.mp4", "mimeType": "video/mp4", "size": 5_000_000})
        self._patch(media_edit, "_download", lambda cid, fid: b"0" * 2000)
        self._patch(media_edit, "_upload", lambda cid, folder, name, content, mime, src:
                    saved.append((folder, name, src)) or {"id": "new_file_id_123", "name": name})
        self._patch(media_edit, "probe", lambda path: dict(self.FACTS))
        self._patch(media_edit, "silences", lambda path: [])
        self._patch(media_edit, "_bin", lambda name: name)

        def ran(args, timeout=0):
            with open(args[-1], "wb") as f:
                f.write(b"1" * 5000)
            return types.SimpleNamespace(returncode=0, stderr=b"", stdout=b"")
        self._patch(media_edit, "_run", ran)
        out = media_edit.edit_video(27, "source_file_id_1", [{"op": "trim", "start": 0, "end": 20}])
        self.assertTrue(out["success"])
        self.assertEqual((out["file_id"], out["source_file_id"], out["credits"]), ("new_file_id_123", "source_file_id_1", 0))
        self.assertEqual(saved[0][0], "videos")
        self.assertIn("edited", saved[0][1])
        self.assertEqual(out["done"]["removed_seconds"], 40.0)
        self._patch(media_edit, "_meta", lambda cid, fid: {"name": "big.mp4", "mimeType": "video/mp4",
                                                           "size": (media_edit.MAX_INPUT_MB + 1) * 1024 * 1024})
        self.assertEqual(media_edit.edit_video(27, "source_file_id_1", [{"op": "mute"}])["status"], "too_large")
        self._patch(media_edit, "_meta", lambda cid, fid: {"name": "a.pdf", "mimeType": "application/pdf", "size": 10})
        self.assertEqual(media_edit.edit_video(27, "source_file_id_1", [{"op": "mute"}])["status"], "wrong_kind")

    def test_lior_edits_on_request_and_the_client_has_one_card(self):
        team_kinds = {}
        self._patch(wr, "register", lambda agent, kind, what, run, **k: team_kinds.__setitem__(kind, agent))
        production_house.register_kinds()
        self.assertEqual((team_kinds["edit_video"], team_kinds["edit_image"]), ("lior", "lior"))
        self.assertEqual(production_house.edit(27, {}, "video")["status"], "no_file")
        self.assertEqual(production_house.edit(27, {"file_id": "source_file_id_1"}, "video")["status"], "no_request")
        self._patch(media_edit, "edit_video", lambda cid, fid, plan: {"success": True, "file_id": "n", "plan_ran": plan})
        out = production_house.edit(27, {"file_id": "source_file_id_1", "plan": [{"op": "mute"}]}, "video")
        self.assertEqual((out["kind"], out["not_done"], out["plan_ran"]), ("edit_video", [], [{"op": "mute"}]))
        actions = _src("core", "agent_actions.py")
        self.assertIn("media_edit_actions", actions)
        self.assertIn('"edit_media_file"}', actions)                                  # it has its stop mode
        card = _src("core", "media_edit_actions.py")
        self.assertIn("aa._media_file(client_id, value)", card)                       # the file is proven the client's
        self.assertNotIn("ffmpeg", card.lower())


class MediaInsideTheText(Patching):
    BODY = "<p>Opening.</p>\n<h2>One</h2>\n<p>a</p>\n<h2>Two</h2>\n<p>b</p>"

    def piece(self, kind, media_id, url="https://site.example/wp-content/uploads/f.mp4"):
        return {"kind": kind, "media_id": media_id, "block": article_media._block(kind, media_id, url, "A title")}

    def test_each_kind_stands_where_it_belongs(self):
        out = article_media.place_blocks(self.BODY, [self.piece("video", 7), self.piece("voice", 8), self.piece("music", 9)])
        self.assertTrue(out.startswith("<!-- wp:audio {\"id\":8}"))
        self.assertLess(out.index("<h2>One"), out.index("wp:video"))
        self.assertLess(out.index("wp:video"), out.index("<h2>Two"))
        self.assertTrue(out.rstrip().endswith("<!-- /wp:audio -->"))
        short = article_media.place_blocks("<p>Only.</p><p>Two.</p>", [self.piece("image", 3)])
        self.assertLess(short.index("Only."), short.index("wp:image"))
        self.assertLess(short.index("wp:image"), short.index("Two."))
        self.assertIn('alt="A title"', short)

    def test_no_address_from_the_site_means_not_placed_and_said(self):
        self.assertEqual(article_media._block("video", 7, "", "t"), "")
        self.assertEqual(article_media._block("video", 7, "javascript:alert(1)", "t"), "")
        out = article_media.embed(27, 5, "t", [{"kind": "video", "media_id": 7, "url": ""}])
        self.assertEqual(out["placed"], [])
        self.assertTrue(out["why_not"])

    def test_the_draft_is_read_once_written_once_and_a_refused_write_places_nothing(self):
        import agents
        website_agent = types.ModuleType("agents.website_agent")       # the real one needs the model's library
        website_agent.update_content = None
        had = sys.modules.get("agents.website_agent")
        sys.modules["agents.website_agent"] = website_agent
        self._patch(agents, "website_agent", website_agent) if hasattr(agents, "website_agent") else setattr(agents, "website_agent", website_agent)
        self.addCleanup(lambda: sys.modules.__setitem__("agents.website_agent", had) if had else sys.modules.pop("agents.website_agent", None))
        writes = []
        self._patch(article_media, "_post_body", lambda cid, pid: self.BODY)
        self._patch(website_agent, "update_content", lambda cid, kind, pid, fields: writes.append(fields) or {"success": True})
        piece = {"kind": "video", "media_id": 7, "url": "https://site.example/v.mp4"}
        self.assertEqual(article_media.embed(27, 5, "t", [piece])["placed"], [7])
        self.assertEqual(len(writes), 1)
        self.assertIn('<video controls src="https://site.example/v.mp4">', writes[0]["content"])
        self._patch(website_agent, "update_content", lambda *a: {"success": False, "errors": ["heading order"]})
        refused = article_media.embed(27, 5, "t", [piece])
        self.assertEqual((refused["placed"], refused["why_not"]), ([], "heading order"))

    def test_attach_puts_the_video_in_the_text_and_says_so(self):
        self._patch(article_media, "allowance", lambda cid: 2)
        self._patch(wr, "ask", lambda *a, **k: {"status": "done", "id": "r1", "output": {"file_id": "f1"}})
        self._patch(article_media, "_upload", lambda cid, fid, kind, name: {"id": 11, "source_url": "https://site.example/a.mp4"})
        placed = []
        self._patch(article_media, "embed", lambda cid, pid, title, pieces: placed.append(pieces) or {"placed": [11], "why_not": ""})
        out = article_media.attach(27, 5, "t", suggestions=[], extra=[{"kind": "video", "brief": "the shop"}])
        self.assertEqual([e["as"] for e in out["attached"]], ["inside the text"])
        self.assertEqual(placed[0][0]["url"], "https://site.example/a.mp4")
        self.assertNotIn("is not built", _src("core", "article_media.py"))


class AFaultAnywhere(Patching):
    def setUp(self):
        te._passed.clear()
        te._kinds.clear()
        self.sent = []
        self._patch(te, "report", lambda agent, client_id, what: self.sent.append((agent, client_id, what)) or {"status": "done"})

    def test_a_failure_is_his_and_his_own_alerts_never_come_back(self):
        self.assertTrue(te.fault("website_agent", "client 27: update post 5 failed: 503")["passed"])
        self.assertEqual(self.sent[-1][:2], ("uri", 27))
        self.assertFalse(te.fault("operator", "deploy failed")["passed"])
        self.assertFalse(te.fault("technical_escalation", "it failed")["passed"])
        self.assertEqual(len(self.sent), 1)

    def test_an_alert_that_is_not_recognised_still_reaches_him_as_unclassified(self):
        odd = te.fault("meta_content_agent", "client 27: the page token came back empty")       # no failure word in it
        self.assertEqual((odd["passed"], odd["as"]), (True, "unclassified"))
        self.assertTrue(self.sent[-1][2].startswith(te.UNCLASSIFIED))
        self.assertEqual(self.sent[-1][:2], ("maya", 27))
        self.assertEqual(te.fault("seo_agent", "client 27: crawl failed")["as"], "fault")
        self.assertFalse(self.sent[-1][2].startswith(te.UNCLASSIFIED))
        self.assertNotIn("not a fault", _src("core", "technical_escalation.py"))                 # nothing is dropped on its wording
        for n in range(30):
            te.fault("cron", f"notice number {'y' * n}")
        te._held_pending.update({"fault": 0, "unclassified": 0, "at": __import__("time").time()})
        self.assertEqual(sum(1 for s in self.sent if s[2].startswith(te.UNCLASSIFIED)), te.UNCLASSIFIED_PER_HOUR)
        self.assertTrue(te.fault("store_agent", "client 5: orders read failed")["passed"])       # its own cap: faults still pass

    def test_a_business_event_never_enters_his_pipeline_whatever_its_words(self):
        from core.alert_kinds import broken, business, kind_of
        line = business("client 27: PayPal payment failure (BILLING.SUBSCRIPTION.PAYMENT.FAILED) - lost-sale moment")
        out = te.fault("engagement_agent", str(line), kind_of(line))
        self.assertEqual((out["passed"], out["as"]), (False, "business"))                 # "failure" in it, and still not his
        self.assertEqual(te.fault("lead_volume", "client 3 crossed a tier; the read failed")["as"], "business")   # by source
        self.assertEqual(te.fault("capability_gap", "client 3 asked for something we cannot do")["as"], "business")
        self.assertEqual(self.sent, [])
        # a breakage INSIDE a business flow is a fault by source, whatever its words
        quiet = broken("client 27: the mockup they asked for was NOT made; nothing recorded (buying signal)")
        out = te.fault("brand_package", str(quiet), kind_of(quiet))
        self.assertEqual((out["passed"], out["as"]), (True, "fault"))
        self.assertFalse(self.sent[-1][2].startswith(te.UNCLASSIFIED))
        # only what no source declared, from no business source, in unrecognised words, is unclassified
        self.assertEqual(te.label("seo_agent", "the page list came back shorter than last week"), "unclassified")
        self.assertEqual(te.label("seo_agent", "crawl failed"), "fault")
        self.assertEqual(te.label("operator", "x", "broken"), "not_his")                  # the loop guard outranks everything

    def test_the_declared_kind_travels_from_the_call_site_and_survives_redaction(self):
        base = _src("core", "agent_base.py")
        self.assertLess(base.index("kinds = [kind_of(i)"), base.index("issues = [redact(str(i))"))
        self.assertIn("technical_escalation.fault(agent_name, issue, kind)", base)
        self.assertNotIn("import", _src("core", "alert_kinds.py").split('"""')[2])        # no cycle is possible
        declared = {"core/agent_actions.py": "team request ({params['topic']})","agents/engagement_agent.py": "PayPal payment failure",
                    "agents/support_agent.py": "UPGRADE proposal", "agents/landing_page_agent.py": "asked for another",
                    "core/google_ads_quota.py": "business(text)", "agents/budget_agent.py": "business(message)"}
        for path, words in declared.items():
            src = _src(*path.split("/"))
            self.assertIn("from core.alert_kinds import", src, path)
            at = src.index(words)
            self.assertIn("business(", src[max(0, at - 200):at + len(words)], path)
        self.assertIn('broken(f"client {client_id}: lead capture hit the daily cap', _src("core", "client_leads.py"))

    def test_an_unclassified_alert_never_takes_a_faults_run_and_has_its_own_two(self):
        self.assertEqual((te.DAILY_RUNS_DEFAULT, te.UNCLASSIFIED_RUNS_DEFAULT, te.UNCLASSIFIED_PER_HOUR), (6, 2, 3))
        queue = [{"request_id": f"u{n}", "what": te.UNCLASSIFIED + "x", "unclassified": True, "agent": "maya"} for n in range(4)]
        state = {"queue": queue, "shipping": [], "runs": [], "runs_unclassified": [], "seen": {}}
        worked = []
        self._patch(te, "_read", lambda: state)
        self._patch(te, "_write", lambda value: None)
        self._patch(te, "_work", lambda item: worked.append(item["request_id"]))
        self._patch(te, "daily_cap", lambda: 6)
        self._patch(te, "unclassified_daily_cap", lambda: 2)
        for _ in range(4):
            last = te.sweep()
        self.assertEqual(worked, ["u0", "u1"])                                   # its own two, no more
        self.assertEqual(state["runs"], [])                                      # not one of the faults' six was touched
        self.assertIn("unclassified", last["skipped"])
        state["queue"].append({"request_id": "f1", "what": "db failed", "agent": "uri"})
        te.sweep()
        self.assertEqual(worked[-1], "f1")                                       # a fault at night still has its run
        # and the other way: the faults' runs used up does not stop an unclassified one, nor lend it a run
        state2 = {"queue": [{"request_id": "f9", "what": "x failed", "agent": "uri"},
                            {"request_id": "u9", "what": te.UNCLASSIFIED + "y", "unclassified": True, "agent": "uri"}],
                  "shipping": [], "runs": [te._now().isoformat()] * 6, "runs_unclassified": [], "seen": {}}
        self._patch(te, "_read", lambda: state2)
        te.sweep()
        self.assertEqual(worked[-1], "u9")
        self.assertEqual(te.sweep()["skipped"], "today's fault runs are used up")

    def test_an_alert_raised_directly_reaches_him_as_unclassified_and_only_once(self):
        self.assertEqual(te.direct("paypal_webhook", ["client 27: invoice 5 was CANCELLED before payment"]), 1)
        self.assertTrue(self.sent[-1][2].startswith(te.UNCLASSIFIED + "[direct:paypal_webhook]"))
        self.assertEqual(te.direct("api", ["client 3: the token exchange failed"]), 1)    # even fault words: unclassified at first
        self.assertTrue(self.sent[-1][2].startswith(te.UNCLASSIFIED))
        self.assertEqual(te.direct("bulk_delete", ["bulk delete of leads by admin"]), 0)  # an audit trail stays out
        self.assertEqual(te.direct("operator", ["x failed"]), 0)
        te._via_agent.on = True                                                           # it came through agent_alert:
        try:
            self.assertEqual(te.direct("seo_agent", ["client 9: crawl failed"]), 0)       # passed there, not here again
        finally:
            te._via_agent.on = False
        for n in range(20):
            te.direct("api", [f"notice {'z' * n}"])
        self.assertEqual(sum(1 for s in self.sent if s[2].startswith(te.UNCLASSIFIED)), te.UNCLASSIFIED_PER_HOUR)
        self.assertIn("technical_escalation.direct(label, issues)", _src("agents", "master_agent.py"))
        base = _src("core", "agent_base.py")
        self.assertLess(base.index("_te._via_agent.on = True"), base.index("_master_alert(agent_name, issues)"))
        self.assertIn("_te._via_agent.on = False", base)

    def test_what_a_cap_held_back_is_counted_where_the_owner_sees_it(self):
        state = {"queue": [], "shipping": [], "runs": [], "runs_unclassified": [], "seen": {}}
        self._patch(te, "_read", lambda: state)
        self._patch(te, "_write", lambda value: None)
        te._held_pending.update({"fault": 0, "unclassified": 0, "at": 0.0})
        te._note_held("unclassified")
        day = next(iter(state["counts"]))
        self.assertEqual(state["counts"][day]["held_unclassified"], 1)
        te._note_held("unclassified")                                                     # inside the minute: kept, not written
        self.assertEqual(state["counts"][day]["held_unclassified"], 1)
        self.assertEqual(te._held_pending["unclassified"], 1)
        page = _src("dashboard", "admin", "team", "index.html")
        self.assertIn("held_unclassified", page)
        self.assertIn("queued_direct", page)

    def test_what_reached_him_is_counted_by_label_per_day(self):
        state = {"queue": [], "shipping": [], "runs": [], "seen": {}}
        te._count(state, "queued_fault")
        te._count(state, "queued_unclassified")
        te._count(state, "queued_fault")
        day = next(iter(state["counts"]))
        self.assertEqual(state["counts"][day], {"queued_fault": 2, "queued_unclassified": 1})
        self.assertIn('"alerts_to_itzik": technical_escalation.counts()', _src("core", "api_server.py"))

    def test_faults_are_worked_before_unclassified_and_he_is_told_to_decide_first(self):
        state = {"queue": [{"request_id": "u1", "what": te.UNCLASSIFIED + "x", "unclassified": True, "agent": "maya"},
                           {"request_id": "f1", "what": "db failed", "agent": "uri"}], "shipping": [], "runs": [],
                 "runs_unclassified": [], "seen": {}}
        worked = []
        self._patch(te, "_read", lambda: state)
        self._patch(te, "_write", lambda value: None)
        self._patch(te, "_work", lambda item: worked.append(item["request_id"]))
        te.sweep()
        te.sweep()
        self.assertEqual(worked, ["f1", "u1"])
        src = _src("core", "technical_escalation.py")
        self.assertIn("UNCLASSIFIED_NOTE + ", src)
        self.assertIn("First decide whether anything is actually broken", te.UNCLASSIFIED_NOTE)

    def test_the_same_fault_is_passed_once_and_a_storm_is_capped(self):
        te.fault("google_ads_agent", "client 27: token refresh failed (try 1)")
        te.fault("google_ads_agent", "client 27: token refresh failed (try 2)")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "yoav")
        for n in range(40):
            te.fault("cron", f"job {'x' * n} died")
        self.assertEqual(len(self.sent), te.FAULTS_PER_HOUR)  # the yoav fault is one of them

    def test_his_own_work_never_comes_back_in_and_nothing_raises(self):
        def loops(agent, client_id, what):
            self.sent.append(what)
            return te.fault("media_agent", "render failed inside") and {"status": "done"}
        self._patch(te, "report", loops)
        te.fault("media_agent", "client 3: generation failed")
        self.assertEqual(len(self.sent), 1)

        def boom(*a):
            raise RuntimeError("x")
        self._patch(te, "report", boom)
        self.assertFalse(te.fault("seo_agent", "client 9: crawl failed")["passed"])

    def test_every_alert_data_read_and_dead_route_is_wired_to_it(self):
        self.assertIn("technical_escalation.fault(agent_name, issue, kind)", _src("core", "agent_base.py"))
        self.assertIn("technical_escalation.fault(SERVICE_NAME", _src("core", "client_state.py"))
        api = _src("core", "api_server.py")
        self.assertIn("technical_escalation.fault, \"route\"", api)
        self.assertIn("run_in_executor", api)


if __name__ == "__main__":
    unittest.main(verbosity=1)
