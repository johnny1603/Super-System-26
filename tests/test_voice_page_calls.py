"""THE PAGE HUNG UP ON EVERY CALL (2026-12-08, client 27, Uri): the vendor's records showed 0-2 s calls, the greeting
only, no user turn, termination "Client disconnected: 1000" - a clean close by OUR page.

The cause: dashboard/assets/agent-voice.js declared `show` twice and `ask` twice in the same scope (the call's
`show(session)` / `ask(session)` and read-aloud's `show(button, state)` / `ask(persona, d, ahead)`). A function
declaration later in a scope REPLACES the earlier one, so the call ran read-aloud's `show`, which wrote
`button.dataset.state` on the session -> TypeError at stage "connect" -> start()'s catch -> finish() -> endSession().
Also the "he comes back" asker was calling read-aloud's `ask`, never asking the server for the owed answer.

The guard: no function name is declared twice in one scope of that file, and the real file is run (when Node is
installed) against a stub line that connects and greets: the page must not close it.
"""
import os
import re
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS_PATH = os.path.join(ROOT, "dashboard", "assets", "agent-voice.js")
HARNESS = os.path.join(ROOT, "tests", "js", "voice_call_harness.js")
NODE = shutil.which("node")


class OneNameOneFunction(unittest.TestCase):
    def test_no_function_is_declared_twice_in_the_voice_page(self):
        src = open(JS_PATH, encoding="utf-8").read()
        # the file is one IIFE: its own functions are declared at two spaces of indent
        names = re.findall(r"^  (?:async )?function (\w+)\(", src, re.M)
        twice = sorted({n for n in names if names.count(n) > 1})
        self.assertEqual(twice, [], f"declared twice (the later one silently replaces the earlier): {twice}")
        self.assertIn("async function ask(session)", src)
        self.assertIn("function show(session)", src)


@unittest.skipUnless(NODE, "node is not installed - the browser script can't run here")
class TheLineStaysUp(unittest.TestCase):
    def test_a_call_that_connects_and_greets_is_not_closed_by_the_page(self):
        run = subprocess.run([NODE, HARNESS, JS_PATH], capture_output=True, text=True, encoding="utf-8", timeout=30)
        out = run.stdout
        self.assertIn("connected", out, run.stderr)
        self.assertNotIn("PAGE CALLED endSession", out)
        self.assertIn("onEnd: []", out)
        self.assertIn("posted /failed: no", out)


if __name__ == "__main__":
    unittest.main()
