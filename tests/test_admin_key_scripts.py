"""Every script reads the admin key ONE way (2026-12-04).

ADMIN_KEY on the Cloud Run service is a Secret Manager reference. Two scripts
looked only for a plain value and told the owner a key that IS there was "not
in Cloud Run env". So: one reader (scripts/lib/admin_key.sh), every script that
sends the key sources it, and no script reads the service env for it alone.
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


GCLOUD = r"""#!/usr/bin/env bash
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
