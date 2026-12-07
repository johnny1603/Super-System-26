"""Every script reads the admin key ONE way (2026-12-04).

ADMIN_KEY on the Cloud Run service is a Secret Manager reference. Two scripts
looked only for a plain value and told the owner a key that IS there was "not
in Cloud Run env". So: one reader (scripts/lib/admin_key.sh), every script that
sends the key sources it, and no script reads the service env for it alone.

SOURCING IT IS ENOUGH (2026-12-07): the library holds this deployment's project, service and region itself (each
taken from the environment when set). scripts/reviews_check.sh set none of them and died under `set -u` with
"SERVICE: unbound variable" - so the library is sourced here in an EMPTY environment, and no caller names them.
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SCRIPTS = os.path.join(ROOT, "scripts")
LIB = os.path.join(SCRIPTS, "lib", "admin_key.sh")
# Moves the key INTO Secret Manager: it must read the plain value itself, and sends it nowhere
OWN_READER = {"move_admin_key_to_secret.sh"}
# Uses the project and the service for its own gcloud calls (the scheduler), so it names them itself
# (+ deploy.sh, 2026-12-08: it IS the deploy - it takes them from deploy/cloud_run.env, the one source)
NAMES_THE_DEPLOYMENT = {"schedule_jobs.sh", "deploy.sh"}
DEFAULTS = {"PROJECT": "super-system-500410", "SERVICE": "super-system", "REGION": "me-west1"}


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _scripts():
    return sorted(p for p in glob.glob(os.path.join(SCRIPTS, "*.sh")) if os.path.basename(p) not in OWN_READER)


class OneReader(unittest.TestCase):
    def test_every_script_that_sends_the_key_reads_it_through_the_library(self):
        users = [p for p in _scripts() if "X-Admin-Key" in _read(p)]
        self.assertGreaterEqual(len(users), 11)
        for path in users:
            text, name = _read(path), os.path.basename(path)
            self.assertIn('/lib/admin_key.sh"', text, name)
            self.assertIn("load_admin_key", text, name)

    def test_no_script_reads_the_service_env_for_the_key_by_itself(self):
        for path in _scripts():
            text, name = _read(path), os.path.basename(path)
            self.assertNotIn('"ADMIN_KEY"', text, name)          # the env entry is looked up in the library only
            self.assertNotIn("secretKeyRef", text, name)
            self.assertNotIn("read -rsp", text.split("load_admin_key")[0] if "X-Admin-Key" in text else "", name)

    def test_the_library_reads_both_forms_and_never_prints_the_key(self):
        lib = _read(LIB)
        self.assertIn("secretKeyRef", lib)
        self.assertIn('gcloud secrets versions access "$version" --secret="$name"', lib)
        self.assertIn('e.get("value", "")', lib)
        for line in lib.splitlines():
            if line.lstrip().startswith(("echo", "printf")) and "$AK" in line:
                self.fail(f"the key is printed: {line.strip()}")

    def test_no_message_says_a_key_is_missing_when_only_its_plain_form_was_looked_for(self):
        for path in glob.glob(os.path.join(SCRIPTS, "**", "*.sh"), recursive=True):
            self.assertNotIn("not in Cloud Run env", _read(path), os.path.basename(path))
        lib = _read(LIB)
        self.assertIn("ADMIN_KEY IS set on $SERVICE, as a Secret Manager reference", lib)     # there, but unreadable
        self.assertIn("ADMIN_KEY is not set on $SERVICE in any form", lib)                   # truly absent
        self.assertEqual(lib.count("is NOT known"), 2)                                       # could not look = not known


class SourcingIsEnough(unittest.TestCase):
    def test_the_library_holds_the_deployment_itself_and_the_environment_may_replace_it(self):
        lib = _read(LIB)
        before = lib.split("load_admin_key() {")[0]
        for name, value in DEFAULTS.items():
            self.assertIn(': "${%s:=%s}"' % (name, value), before, name)     # set when sourced, kept when already set
        for line in lib.splitlines():                                       # never a bare assignment: that would ignore the environment
            self.assertNotRegex(line, r"^\s*(PROJECT|SERVICE|REGION)=", line)

    def test_no_caller_names_the_deployment_or_reads_the_key_another_way(self):
        users = [p for p in _scripts() if '/lib/admin_key.sh"' in _read(p)]
        self.assertGreaterEqual(len(users), 20)
        for path in users:
            text, name = _read(path), os.path.basename(path)
            before = text.split("load_admin_key")[0]
            self.assertNotRegex(before, r"(?m)^\s*read\b[^\n]*\b(AK|ADMIN_KEY)\b", name)   # never the key from a pipe or a prompt of its own
            self.assertNotRegex(before, r"(?m)^\s*exec\s+[0-9]*<", name)                    # its standard input is left for the hidden paste
            self.assertNotIn("/dev/stdin", before, name)
            if name in NAMES_THE_DEPLOYMENT:
                continue
            self.assertNotRegex(text, r"(?m)^\s*(PROJECT|SERVICE|REGION)=", name)
            self.assertNotRegex(text, r"\$\{?(PROJECT|SERVICE|REGION)\b", name)


GCLOUD = r"""#!/usr/bin/env bash
[ -z "${FAKE_LOG:-}" ] || printf '%s\n' "$*" >> "$FAKE_LOG"
case "$*" in
  *"run services describe"*) cat "$FAKE_SERVICE" ;;
  *"secrets versions access 1 --secret=ADMIN_KEY"*) [ -n "${FAKE_DENY:-}" ] || printf '%s\n' "value-from-the-secret" ;;
esac
"""
SECRET = '{"spec":{"template":{"spec":{"containers":[{"env":[{"name":"OTHER","value":"x"},{"name":"ADMIN_KEY","valueFrom":{"secretKeyRef":{"name":"ADMIN_KEY","key":"1"}}}]}]}}}}'
PLAIN = '{"spec":{"template":{"spec":{"containers":[{"env":[{"name":"ADMIN_KEY","value":"value-in-the-env"}]}]}}}}'
ABSENT = '{"spec":{"template":{"spec":{"containers":[{"env":[{"name":"OTHER","value":"x"}]}]}}}}'


@unittest.skipUnless(shutil.which("bash") and shutil.which("python3") and os.name != "nt", "needs bash and python3")
class ItRuns(unittest.TestCase):
    def load(self, service, deny=False):
        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "gcloud")
            with open(fake, "w", encoding="utf-8", newline="\n") as f:
                f.write(GCLOUD)
            os.chmod(fake, 0o755)
            doc = os.path.join(tmp, "service.json")
            with open(doc, "w", encoding="utf-8") as f:
                f.write(service)
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], FAKE_SERVICE=doc)
            if deny:
                env["FAKE_DENY"] = "1"
            run = subprocess.run(
                ["bash", "-c", 'set -u; PROJECT=p; SERVICE=super-system; REGION=r; . "$0"; load_admin_key; printf "%s" "$AK"', LIB],
                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
            return run.stdout, run.stderr

    def clean(self, service, command, extra=None):
        """Run in an EMPTY environment: only PATH (with the stand-in gcloud first) and the stand-in's own files."""
        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "gcloud")
            with open(fake, "w", encoding="utf-8", newline="\n") as f:
                f.write(GCLOUD)
            os.chmod(fake, 0o755)
            doc, log = os.path.join(tmp, "service.json"), os.path.join(tmp, "calls.log")
            with open(doc, "w", encoding="utf-8") as f:
                f.write(service)
            env = {"PATH": tmp + os.pathsep + os.environ["PATH"], "FAKE_SERVICE": doc, "FAKE_LOG": log}
            env.update(extra or {})
            run = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
            calls = _read(log) if os.path.exists(log) else ""
            return run, calls

    def test_sourced_with_no_variable_set_it_raises_nothing_and_reads_this_deployment(self):
        run, calls = self.clean(SECRET, ["bash", "-c", 'set -u; . "$0"; load_admin_key; printf "%s" "$AK"', LIB])
        self.assertNotIn("unbound variable", run.stderr)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, "value-from-the-secret")
        self.assertIn("run services describe super-system --region me-west1 --project=super-system-500410", calls)
        self.assertIn("--secret=ADMIN_KEY --project=super-system-500410", calls)

    def test_each_of_the_three_is_taken_from_the_environment_when_set(self):
        run, calls = self.clean(ABSENT, ["bash", "-c", 'set -u; . "$0"; load_admin_key; printf "%s" "$AK"', LIB],
                                extra={"PROJECT": "other-project", "SERVICE": "other-service", "REGION": "other-region"})
        self.assertNotIn("unbound variable", run.stderr)
        self.assertIn("run services describe other-service --region other-region --project=other-project", calls)
        self.assertIn("ADMIN_KEY is not set on other-service in any form", run.stderr)

    def test_one_unset_after_sourcing_is_still_no_unbound_variable(self):
        run, _ = self.clean(SECRET, ["bash", "-c", 'set -u; . "$0"; unset SERVICE; load_admin_key; printf "%s" "$AK"', LIB])
        self.assertNotIn("unbound variable", run.stderr)
        self.assertEqual(run.stdout, "value-from-the-secret")

    def test_the_script_that_broke_runs_to_its_own_ending(self):
        # scripts/reviews_check.sh names no project, service or region: with no key to read it must say so and stop
        run, calls = self.clean(ABSENT, ["bash", os.path.join(SCRIPTS, "reviews_check.sh"), "27"])
        self.assertNotIn("unbound variable", run.stderr)
        self.assertIn("No ADMIN_KEY - nothing sent.", run.stdout)
        self.assertEqual(run.returncode, 1)
        self.assertIn("run services describe super-system", calls)

    def test_a_secret_manager_reference_is_read(self):
        out, err = self.load(SECRET)
        self.assertEqual(out, "value-from-the-secret")
        self.assertIn("read from Secret Manager (secret ADMIN_KEY, version 1)", err)
        self.assertNotIn("value-from-the-secret", err)

    def test_a_plain_value_is_still_read(self):
        out, err = self.load(PLAIN)
        self.assertEqual(out, "value-in-the-env")
        self.assertNotIn("value-in-the-env", err)

    def test_a_reference_that_cannot_be_read_is_never_called_missing(self):
        out, err = self.load(SECRET, deny=True)
        self.assertEqual(out, "")
        self.assertIn("ADMIN_KEY IS set on super-system, as a Secret Manager reference (secret ADMIN_KEY, version 1)", err)
        self.assertNotIn("not set", err)

    def test_absent_is_said_as_absent(self):
        out, err = self.load(ABSENT)
        self.assertEqual(out, "")
        self.assertIn("ADMIN_KEY is not set on super-system in any form", err)


if __name__ == "__main__":
    unittest.main()
