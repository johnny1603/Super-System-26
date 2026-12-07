"""ONE source for the deploy settings (the owner, 2026-12-08).

deploy.yml deployed with --memory 512Mi while the owner's manual command used 1Gi: every automatic deploy silently
halved production memory. Now deploy/cloud_run.env holds the settings, scripts/deploy.sh is the ONLY thing that runs
`gcloud run deploy`, and both the owner (Cloud Shell) and the workflow run that script. These tests fail when:
- any file but scripts/deploy.sh runs `gcloud run deploy` or names a deploy flag with a value of its own;
- deploy.sh sets a value instead of reading it from deploy/cloud_run.env;
- the workflow stops going through deploy.sh;
- the build stops recording its commit (BUILD_COMMIT), or a manual deploy could stamp a commit it is not.
"""
import glob
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SETTINGS = os.path.join(ROOT, "deploy", "cloud_run.env")
SCRIPT = os.path.join(ROOT, "scripts", "deploy.sh")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "deploy.yml")
FLAGS = ("--memory", "--port", "--cpu", "--concurrency", "--max-instances", "--min-instances", "--timeout",
         "--no-cpu-throttling", "--cpu-throttling")


def _read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _settings():
    out = {}
    for line in _read(SETTINGS).splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            out[key] = value
    return out


class OneSource(unittest.TestCase):
    def test_the_settings_file_is_plain_and_complete(self):
        raw = _read(SETTINGS)
        self.assertNotIn("\r", raw)                         # sourced by bash: a CR would end up inside every value
        s = _settings()
        self.assertEqual({k: s.get(k) for k in ("PROJECT", "SERVICE", "REGION", "PORT")},
                         {"PROJECT": "super-system-500410", "SERVICE": "super-system", "REGION": "me-west1", "PORT": "8080"})
        self.assertRegex(s.get("MEMORY", ""), r"^\d+(Mi|Gi)$")
        for key, value in s.items():
            self.assertRegex(key, r"^[A-Z_]+$")
            self.assertNotRegex(value, r"[\s\"']", key)

    def test_the_script_reads_every_value_and_sets_none(self):
        script = _read(SCRIPT)
        self.assertNotIn("\r", script)
        self.assertIn(". deploy/cloud_run.env", script)
        deploy = script[script.index("gcloud run deploy"):].split("\n\n", 1)[0]
        for flag, var in (("--memory", "MEMORY"), ("--port", "PORT"), ("--region", "REGION"), ("--project", "PROJECT")):
            self.assertIn(f'{flag} "${var}"', deploy, flag)
        self.assertIn('gcloud run deploy "$SERVICE"', deploy)
        self.assertNotRegex(script, r"--memory\s+\d")       # never a literal value
        self.assertNotRegex(script, r"(?m)^\s*(MEMORY|PORT|SERVICE|REGION|PROJECT)=")

    def test_the_workflow_deploys_through_the_script_only(self):
        wf = _read(WORKFLOW)
        self.assertIn('bash scripts/deploy.sh --sha "$SHA" --yes', wf)
        self.assertNotIn("gcloud run deploy", wf)
        for flag in FLAGS:
            self.assertNotIn(flag, wf, flag)
        self.assertLess(wf.index("scripts/run_tests.py"), wf.index("scripts/deploy.sh"))    # tests still first

    def test_nothing_else_deploys_or_sets_a_deploy_flag(self):
        own = {os.path.normpath(SCRIPT)}
        paths = glob.glob(os.path.join(ROOT, "scripts", "**", "*.sh"), recursive=True) \
            + glob.glob(os.path.join(ROOT, ".github", "**", "*.y*ml"), recursive=True) \
            + glob.glob(os.path.join(ROOT, "proxy", "**", "*.sh"), recursive=True)
        for path in paths:
            if os.path.normpath(path) in own:
                continue
            text = _read(path)
            self.assertNotRegex(text, r"gcloud\s+run\s+deploy\s+super-system\b", path)
            self.assertNotRegex(text, r"gcloud\s+run\s+deploy\s+\"?\$\{?SERVICE", path)
            if "gcloud run services update super-system" in text or 'services update "$SERVICE"' in text:
                self.assertNotRegex(text, r"--memory\s", path)        # an update must not change memory either

    def test_the_docs_give_the_one_command(self):
        for rel in ("CLAUDE.md", os.path.join(".claude", "skills", "deploy", "SKILL.md")):
            text = _read(os.path.join(ROOT, rel))
            self.assertIn("bash scripts/deploy.sh", text, rel)
            self.assertNotRegex(text, r"--memory\s+(512Mi|1Gi)", rel)


class TheBuildRecordsItsCommit(unittest.TestCase):
    def test_every_deploy_stamps_its_commit_and_only_a_true_one(self):
        script = _read(SCRIPT)
        self.assertIn('echo "$SHA" > BUILD_COMMIT', script)
        stamp = script.index('echo "$SHA" > BUILD_COMMIT')
        self.assertLess(stamp, script.index("gcloud run deploy"))
        # what is stamped is exactly what is uploaded: a dirty checkout or a commit not on master is refused first
        self.assertLess(script.index("git status --porcelain --untracked-files=no"), stamp)
        self.assertLess(script.index('git merge-base --is-ancestor "$SHA" origin/master'), stamp)
        self.assertIn('[ "$SHA" = "$HEAD_SHA" ]', script)
        self.assertIn("trap 'rm -f BUILD_COMMIT' EXIT", script)
        self.assertIn("--to-latest", script)

    def test_the_stamp_is_uploaded_and_read(self):
        for ignore in (".gitignore", ".dockerignore", ".gcloudignore"):
            path = os.path.join(ROOT, ignore)
            if os.path.exists(path):
                self.assertNotIn("BUILD_COMMIT", _read(path), ignore)     # an ignored stamp never reaches the build
        from core import cloud_ops
        self.assertTrue(cloud_ops.BUILD_COMMIT_FILE.endswith("BUILD_COMMIT"))

    def test_a_manual_deploy_shows_what_goes_up_and_asks(self):
        script = _read(SCRIPT)
        self.assertIn("/api/admin/running-build", script)
        self.assertIn('git log --oneline "$RUNNING..$SHA"', script)
        self.assertIn("merged_not_deployed", script)
        self.assertIn('read -r -p "Deploy', script)
        self.assertIn('if [ "$YES" -ne 1 ]; then', script)


if __name__ == "__main__":
    unittest.main()
