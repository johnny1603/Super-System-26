"""The operator acts on the diagnosis (the owner, 2026-12-08).

- THE FOURTH STOP: an automatic deploy never carries anything else on master that is not running (or when what runs
  cannot be placed on master); read before the merge and again after it.
- THE STOPS READ WHAT A CHANGE DOES: max_tokens / list.remove / "token" in a comment no longer stop a fix; a delete
  reaching a store, an env key, a key variable, encryption still do.
- HE CLOSES WHAT HE OPENED: close_change withdraws (the PR closed on GitHub first) and deletes the branch; refused
  once merged. Exposed as his tool (a CHANGE tool: never in a read message or by voice) and as the card's button.
- THE SWEEP: a PR closed or merged by hand is settled at once, branches of finished changes are deleted, a change
  merged and not running is told once and settled when a later deploy runs it.
- HIS INSTRUCTION says what he is: codes in chat, the system ships on another agent's request, four stops.

    python -I -B tests/test_operator_closing.py
"""
import json
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_httpx = sys.modules.setdefault("httpx", types.ModuleType("httpx"))
if not hasattr(_httpx, "Response"):
    _httpx.Response = type("Response", (), {})
sys.modules.setdefault("supabase", types.SimpleNamespace(create_client=lambda *a, **k: None))

from core import cloud_ops, operator_actions, operator_agent, operator_changes as oc, operator_stale  # noqa: E402
from core import operator_github as gh  # noqa: E402

RUNNING, MASTER, MERGE = "1" * 40, "2" * 40, "3" * 40
_REAL_DELETE_BRANCH = gh.delete_branch


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


class _Query:
    def __init__(self, rows):
        self.rows, self.tests = rows, []

    def select(self, *_):
        return self

    def like(self, _col, pattern):
        self.tests.append(lambda k: k.startswith(pattern.rstrip("%")))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, _n):
        return self

    def execute(self):
        hit = [k for k in list(self.rows) if all(t(k) for t in self.tests)]
        return types.SimpleNamespace(data=[{"key": k, "value": json.loads(json.dumps(self.rows[k]))} for k in hit])


class Base(unittest.TestCase):
    def _patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)

    def setUp(self):
        self.rows, self.audit, self.told, self.github = {}, [], [], []
        db = types.SimpleNamespace(table=lambda _n: _Query(self.rows))
        self._patch(oc, "_db", lambda: db)
        from core import operator_gate
        self._patch(operator_gate, "sweep", lambda: 0)
        self._patch(oc, "_save", lambda c: self.rows.__setitem__(oc.PREFIX + c["id"], json.loads(json.dumps(c))))
        self._patch(oc, "get", lambda cid: json.loads(json.dumps(self.rows[oc.PREFIX + cid])))
        self._patch(operator_actions, "audit", lambda text, who="operator", *a, **k: self.audit.append(text))
        self._patch(operator_agent, "_store", lambda *a, **k: self.told.append(a[2]))
        self._patch(cloud_ops, "running_commit", lambda: RUNNING)
        self.pr = {"state": "open", "merged": False, "head_sha": "h" * 40, "head_ref": "operator/x", "base_ref": "master",
                   "merge_sha": None}
        self.ahead = []                                         # commits on master not running
        self._patch(gh, "head_sha", lambda branch="master": MASTER)
        self._patch(gh, "compare", self._compare)
        self._patch(gh, "pr_state", lambda n: dict(self.pr, number=n))
        self._patch(gh, "close_pr", lambda n: self.github.append(("close", n)) or "closed")
        self._patch(gh, "delete_branch", lambda b: self.github.append(("delete", b)) or "deleted")
        self._patch(gh, "checks", lambda sha: {"state": "passed", "runs": []})
        self._patch(gh, "merge_pr", lambda n, head, title: self.github.append(("merge", n)) or MERGE)
        self._patch(gh, "dispatch_deploy", lambda sha: self.github.append(("deploy", sha)))
        self._patch(gh, "open_operator_prs", lambda: [])
        self._patch(gh, "operator_branches", lambda: [])
        oc._undeployed_seen[1] = None
        operator_stale._last[0] = 0.0

    def _compare(self, base, head):
        if base == RUNNING and head == MASTER:
            return {"status": "ahead" if self.ahead else "identical", "ahead_by": len(self.ahead), "behind_by": 0,
                    "commits": self.ahead}
        if base == RUNNING and head == MERGE:
            return {"status": "ahead", "ahead_by": 1, "behind_by": 0, "commits": [{"sha": MERGE, "title": "his fix"}]}
        if base == MERGE and head == RUNNING:
            return {"status": getattr(self, "merge_vs_running", "behind"), "ahead_by": 0, "behind_by": 1, "commits": []}
        return {"status": "diverged", "ahead_by": 0, "behind_by": 0, "commits": []}

    def change(self, cid, status, hours=1, **more):
        self.rows[oc.PREFIX + cid] = {"id": cid, "title": f"fix {cid}", "status": status, "files": ["core/x.py"],
                                      "edits": [], "diff": "+x = 1", "created_at": _ago(hours), "updated_at": _ago(hours),
                                      **more}


# ─── The fourth stop ─────────────────────────────────────────────────────────

class TheFourthStop(Base):
    def setUp(self):
        super().setUp()
        os.environ[oc.AUTONOMY_ENV] = "1"
        self.addCleanup(os.environ.pop, oc.AUTONOMY_ENV, None)
        self.change("abcdef1234", "pr_open", pr_number=9, head_sha="h" * 40, branch="operator/abcdef1234")

    def test_nothing_else_on_master_it_merges_deletes_the_branch_and_deploys(self):
        out = oc.autonomous_merge_and_deploy("abcdef1234", "agent request")
        self.assertEqual(out["status"], "deploying")
        self.assertEqual(self.github, [("merge", 9), ("delete", "operator/abcdef1234"), ("deploy", MERGE)])

    def test_anything_else_on_master_stops_it_before_the_merge_with_the_list(self):
        self.ahead = [{"sha": "4" * 40, "title": "Voice: a call that does not start"}]
        with self.assertRaises(oc.ChangeError) as caught:
            oc.autonomous_merge_and_deploy("abcdef1234", "agent request")
        self.assertEqual(caught.exception.code, "ERR_OWNER_FIRST")
        self.assertIn("4444444 Voice: a call that does not start", caught.exception.detail)
        self.assertEqual(self.github, [])                                    # nothing merged, nothing deployed
        self.assertTrue(any("AUTONOMOUS REFUSED" in a for a in self.audit))

    def test_an_unknown_running_commit_stops_it_too(self):
        self._patch(cloud_ops, "running_commit", lambda: "")
        with self.assertRaises(oc.ChangeError) as caught:
            oc.autonomous_merge_and_deploy("abcdef1234", "agent request")
        self.assertIn("cannot be compared", caught.exception.detail)
        self.assertEqual(self.github, [])

    def test_master_moving_during_the_merge_holds_the_deploy(self):
        real = self._compare

        def moved(base, head):
            if base == RUNNING and head == MERGE:
                return {"status": "ahead", "ahead_by": 2, "behind_by": 0,
                        "commits": [{"sha": "5" * 40, "title": "pushed meanwhile"}, {"sha": MERGE, "title": "his fix"}]}
            return real(base, head)
        self._patch(gh, "compare", moved)
        with self.assertRaises(oc.ChangeError):
            oc.autonomous_merge_and_deploy("abcdef1234", "agent request")
        self.assertNotIn(("deploy", MERGE), self.github)
        self.assertEqual(self.rows[oc.PREFIX + "abcdef1234"]["status"], "deploy_held")

    def test_the_gated_merge_shows_the_owner_what_else_goes_up(self):
        self.ahead = [{"sha": "4" * 40, "title": "other work"}]
        self._patch(oc, "refresh_deploy", lambda cid: oc.public(oc.get(cid)))
        view = oc.progress("abcdef1234")
        self.assertEqual(view["also_ships"]["count"], 1)
        self.assertIn("4444444 other work", view["also_ships"]["text_he"])
        src = _src("core", "operator_changes.py").split("def request_code(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('summary += " — " + others_he(extra)', src)


# ─── The stops read the act ─────────────────────────────────────────────────

class TheStopsReadTheAct(Base):
    def _stop(self, new, old="pass", files=("core/x.py",)):
        self.change("abcdef1234", "proposed", files=list(files), edits=[{"path": files[0], "old": old, "new": new}])
        return oc.stop_reason("abcdef1234")

    def test_ordinary_code_no_longer_stops(self):
        for line in ("response = client.messages.create(max_tokens=2000)",
                     "items.remove(item)",
                     "# keep the token budget small",
                     "tokens_in = usage.input_tokens",
                     "flag = os.environ.get('OPERATOR_AUTONOMOUS_ENABLED')",
                     "x = os.getenv('PUBLIC_APP_URL', '')",
                     "del cache[key]"):
            self.assertEqual(self._stop(line), "", line)

    def test_deleting_data_still_stops(self):
        for line in ("db.table('client_leads').delete().eq('id', 1).execute()",
                     "q.delete()",
                     "drive_service.delete_file(file_id)",
                     "os.remove(path)",
                     "shutil.rmtree(folder)",
                     "cur.execute('DELETE FROM leads')",
                     "requests.delete(url)",
                     "client_deletion.delete_clients([cid])",
                     "media_inventory.run_retention_for(cid)"):
            self.assertIn("deletes data", self._stop(line), line)
        self.assertIn("deletes data", self._stop("x = 1", files=("core/client_deletion.py",)))

    def test_taking_a_delete_away_is_not_deleting(self):
        self.assertEqual(self._stop("pass", old="db.table('x').delete().execute()"), "")

    def test_keys_and_secrets_still_stop_on_either_side(self):
        for line in ("key = os.environ['ANTHROPIC_API_KEY']",
                     "k = os.getenv('PAYPAL_CLIENT_SECRET')",
                     "v = os.environ.get(name)",
                     "os.environ['X'] = '1'",
                     "creds['refresh_token'] = token",
                     "headers = {'Authorization': f'Bearer {t}'}",
                     "plain = decrypt(row['value'])"):
            self.assertIn("keys or secrets", self._stop(line), line)
        self.assertIn("keys or secrets", self._stop("pass", old="log(api_key)"))     # removing it touches it too

    def test_the_full_edits_are_read_not_the_cut_diff(self):
        late = "x = 1\n" * 20000 + "db.table('a').delete().execute()"
        self.change("abcdef1234", "proposed", diff="+x = 1", edits=[{"path": "core/x.py", "old": "pass", "new": late}])
        self.assertIn("deletes data", oc.stop_reason("abcdef1234"))


# ─── He closes what he opened ───────────────────────────────────────────────

class HeClosesWhatHeOpened(Base):
    def test_a_proposal_is_withdrawn_and_nothing_reaches_github(self):
        self.change("aaaaaaaa1", "proposed")
        out = oc.close_change("aaaaaaaa1", "no longer needed", "operator agent")
        self.assertEqual((out["was"], out["status"], out["pr"], out["branch"]), ("proposed", "closed", "none", "none"))
        self.assertEqual(self.github, [])
        self.assertTrue(self.rows[oc.PREFIX + "aaaaaaaa1"]["closed_reason"].startswith("withdrawn"))

    def test_an_open_pr_is_closed_on_github_then_the_change_then_the_branch(self):
        self.change("bbbbbbbb2", "pr_open", pr_number=41, branch="operator/bbbbbbbb2")
        out = oc.close_change("bbbbbbbb2", "", "operator agent")
        self.assertEqual(self.github, [("close", 41), ("delete", "operator/bbbbbbbb2")])
        self.assertEqual((out["pr"], out["branch"], out["status"]), ("closed", "deleted", "closed"))
        self.assertTrue(self.rows[oc.PREFIX + "bbbbbbbb2"]["branch_deleted"])

    def test_a_pr_github_would_not_close_leaves_the_change_open(self):
        self._patch(gh, "close_pr", lambda n: "open")
        self.change("cccccccc3", "pr_open", pr_number=42, branch="operator/cccccccc3")
        with self.assertRaises(oc.ChangeError) as caught:
            oc.close_change("cccccccc3", "", "operator agent")
        self.assertEqual(caught.exception.code, "ERR_PR_NOT_CLOSED")
        self.assertEqual(self.rows[oc.PREFIX + "cccccccc3"]["status"], "pr_open")

    def test_merged_is_refused_and_a_finished_change_only_loses_its_branch(self):
        self.change("dddddddd4", "deploying")
        with self.assertRaises(oc.ChangeError):
            oc.close_change("dddddddd4", "", "operator agent")
        self.change("eeeeeeee5", "deployed", branch="operator/eeeeeeee5")
        out = oc.close_change("eeeeeeee5", "", "operator agent")
        self.assertEqual((out["status"], out["branch"]), ("deployed", "deleted"))

    def test_a_branch_name_that_is_not_his_is_refused_before_github(self):
        sent = []
        self._patch(gh, "_call", lambda *a, **k: sent.append(a))
        for bad in ("master", "operator/../master", "feature/x", "operator/", "operator/AB"):
            with self.assertRaises(gh.GitHubError) as caught:
                _REAL_DELETE_BRANCH(bad)
            self.assertEqual(caught.exception.code, "bad_branch")
        self.assertEqual(sent, [])
        self.assertEqual(_REAL_DELETE_BRANCH("operator/abcdef1234"), "deleted")
        self.assertEqual(sent[0][0], "DELETE")

    def test_his_tool_and_the_owners_button(self):
        self.assertIn("close_change", operator_agent.TOOL_NAMES)
        self.assertIn("code_changes", operator_agent.TOOL_NAMES)
        self.assertIn("close_change", operator_agent.CHANGE_TOOLS)            # never in a read message, never by voice
        self.assertNotIn("close_change", [t["name"] for t in operator_agent.tools_for("read")])
        self.assertEqual(operator_agent.classify("תבטל את שתי ההצעות שלך")[0], "write")
        self.assertEqual(operator_agent.classify("close those two pull requests")[0], "write")
        turn = operator_agent._Turn("owner")
        self.change("ffffffff6", "pr_open", pr_number=43, branch="operator/ffffffff6")
        out = operator_agent.run_tool("close_change", {"change_id": "ffffffff6"}, turn)
        self.assertEqual(out["pr"], "closed")
        self.assertEqual(turn.cards[0]["change"]["status"], "closed")
        api = _src("core", "api_server.py")
        self.assertIn('@app.post("/api/admin/operator/changes/{change_id}/close")', api)
        self.assertIn("post('/changes/' + ch.id + '/close'", _src("dashboard", "assets", "itzik-chat.js"))


# ─── The sweep cleans what is left ──────────────────────────────────────────

class TheSweepCleans(Base):
    def test_a_pr_closed_by_hand_is_settled_at_once_and_its_branch_goes(self):
        self.pr["state"] = "closed"
        self.change("aaaaaaaa1", "pr_open", hours=1, pr_number=50, branch="operator/aaaaaaaa1")
        out = operator_stale.run(force=True)
        self.assertEqual(out["changes"][0]["reason"], "pr_already_closed")
        self.assertIn(("delete", "operator/aaaaaaaa1"), self.github)
        self.assertEqual(out["branches"], ["operator/aaaaaaaa1"])

    def test_a_pr_merged_by_hand_is_tracked_as_merged_not_running(self):
        self.pr.update(merged=True, merge_sha=MERGE)
        self.change("bbbbbbbb2", "pr_open", hours=1, pr_number=51, branch="operator/bbbbbbbb2")
        operator_stale.run(force=True)
        row = self.rows[oc.PREFIX + "bbbbbbbb2"]
        self.assertEqual((row["status"], row["merge_sha"]), ("deploy_held", MERGE))

    def test_a_young_open_pr_stays_open_and_github_down_is_silent_until_its_time(self):
        self.change("cccccccc3", "pr_open", hours=1, pr_number=52)
        self.assertEqual(operator_stale.run(force=True)["changes"], [])

        def down(_n):
            raise RuntimeError("github down")
        self._patch(gh, "pr_state", down)
        operator_stale._last[0] = 0.0
        self.assertEqual(operator_stale.run(force=True)["not_closed"], [])
        self.assertEqual(self.rows[oc.PREFIX + "cccccccc3"]["status"], "pr_open")

    def test_merged_and_not_running_is_told_once_then_settled_when_a_deploy_runs_it(self):
        self.change("dddddddd4", "deploy_failed", merge_sha=MERGE, branch="operator/dddddddd4")
        out = operator_stale.run(force=True)
        self.assertEqual(out["not_running"][0]["id"], "dddddddd4")
        self.assertIn("dddddddd4", self.told[-1])
        self.assertIn(("delete", "operator/dddddddd4"), self.github)
        operator_stale._last[0] = 0.0
        self.assertEqual(operator_stale.run(force=True)["not_running"], [])            # once
        self.merge_vs_running = "ahead"                                               # a later deploy carried it
        operator_stale._last[0] = 0.0
        out = operator_stale.run(force=True)
        self.assertEqual(out["deployed_later"][0]["id"], "dddddddd4")
        self.assertEqual(self.rows[oc.PREFIX + "dddddddd4"]["status"], "deployed")

    def test_a_branch_no_record_holds_open_is_deleted_and_an_open_pr_keeps_its_branch(self):
        self._patch(gh, "operator_branches", lambda: ["operator/old1234567", "operator/live123456"])
        self._patch(gh, "open_operator_prs", lambda: [{"branch": "operator/live123456"}])
        out = operator_stale.run(force=True)
        self.assertEqual(out["branches"], ["operator/old1234567"])


class HisInstruction(unittest.TestCase):
    def test_he_knows_what_he_is(self):
        system = operator_agent.SYSTEM
        self.assertNotIn("You never push, merge or deploy.", system)
        self.assertIn("A problem ANOTHER AGENT passed to you", system)
        self.assertIn("In this chat with him: the change waits for him", system)
        self.assertIn("anything else on master that is not running", system)
        self.assertIn("close_change", system)
        self.assertIn("Never send him to GitHub", system)


if __name__ == "__main__":
    unittest.main()
