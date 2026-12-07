"""The agent's SCENE in the chat window (2026-12-07): a full photographic scene of the agent on the left of the panel.

- every agent has its scene in dashboard/assets/agents/figures (png = the source, webp = what is served first);
- the scene fills the strip edge to edge and fades into the panel on the messages' side;
- it is decoration: shown only when the window is wide enough, never on a phone - the round portrait stays there;
- it follows the agent of the window, and the manager the client chose;
- while the agent speaks out loud the strip shows it;
- the same in the owner's window, with his own scene.
"""
import os
import struct
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = ("johnny", "nissim", "elinor", "yoav", "maya", "uri", "lior", "itzik")
FIGURES = os.path.join(ROOT, "dashboard", "assets", "agents", "figures")


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class TheFiles(unittest.TestCase):
    def test_every_agent_has_a_scene_and_keeps_the_portrait(self):
        for name in AGENTS:
            with open(os.path.join(FIGURES, name + ".png"), "rb") as f:
                head = f.read(26)
            self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n", name)
            width, height = struct.unpack(">II", head[16:24])
            self.assertGreater(height, width, name)                         # a standing scene
            with open(os.path.join(FIGURES, name + ".webp"), "rb") as f:
                head = f.read(12)
            self.assertEqual((head[:4], head[8:12]), (b"RIFF", b"WEBP"), name)
            self.assertLess(os.path.getsize(os.path.join(FIGURES, name + ".webp")), 200 * 1024, name)
            for kind in ("figure", "portrait"):                             # the minimised figure and the small portrait stay
                self.assertTrue(os.path.isfile(os.path.join(ROOT, "dashboard", "assets", "agents", f"{name}-{kind}.webp")), name)
        self.assertEqual(sorted(os.listdir(FIGURES)), sorted(f"{n}.{e}" for n in AGENTS for e in ("png", "webp")))

    def test_nothing_is_hotlinked(self):
        for path in (("dashboard", "client", "index.html"), ("dashboard", "assets", "itzik-chat.js")):
            self.assertNotIn("cloudfront", _src(*path))


class TheClientWindow(unittest.TestCase):
    def setUp(self):
        self.page = _src("dashboard", "client", "index.html")

    def test_the_scene_is_built_with_the_window_and_follows_the_agent(self):
        build = self.page.split("function buildWindow(id) {", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn('<span class="cw-person-body" data-role="person">${sceneHtml(p.face)}</span>', build)
        self.assertIn("root.appendChild(person);", build)
        self.assertIn("if (typeof wirePersonLayout === 'function') wirePersonLayout(root);", build)
        # the manager the client chose: the scene is swapped with the name and the portrait
        self.assertIn("set('person', el => { el.innerHTML = sceneHtml(p.face); if (root._fitPerson) root._fitPerson(); });", self.page)
        self.assertIn("const AGENT_SCENES = '/assets/agents/figures/';", self.page)

    def test_it_fills_the_strip_and_fades_into_the_panel(self):
        css = self.page.split(".cw-person .agent-scene img {", 1)[1].split("}", 1)[0]
        self.assertIn("object-fit: cover", css)
        self.assertIn("object-position: 50% 12%", css)                      # the head and torso stay in frame
        self.assertIn("mask-image: linear-gradient(to right, #000 56%, transparent 100%)", css)   # the messages' side
        strip = self.page.split(".cw-person { display: none;", 1)[1].split("}", 1)[0]
        self.assertIn("left: 0", strip)
        self.assertNotIn("background", strip)                               # no colour around the photograph
        self.assertNotIn("border", strip)                                   # no hard line

    def test_it_is_decoration_and_never_squeezes_the_messages(self):
        self.assertIn("const PERSON_FULL = 520, PERSON_SLIM = 420;", self.page)
        shown = self.page.split(".cw-person .agent-scene img {", 1)[1].split("@media (min-width: 641px) {", 1)[1].split("\n}", 1)[0]
        for rule in (".chat-window.person-full { --cw-person: 220px; }",
                     ".chat-window.person-slim { --cw-person: 150px; }",
                     ".chat-window.person-full:not(.minimized), .chat-window.person-slim:not(.minimized) { padding-left: var(--cw-person); }",
                     ".chat-window.person-full .cw-person, .chat-window.person-slim .cw-person { display: block; }",
                     ".chat-window.person-full .cw-ava, .chat-window.person-slim .cw-ava { display: none; }"):
            self.assertIn(rule, shown)                                      # every showing rule lives above the phone width
            self.assertEqual(self.page.count(rule), 1, rule)                # ... and nowhere else: a phone keeps the portrait
        self.assertNotIn("--cw-person: 78px", self.page)
        # a full window leaves the messages more room than the whole window had before the strip (322px)
        self.assertIn("width: var(--cw-w, 580px)", self.page)
        self.assertGreater(580 - 220, 322)
        self.assertGreaterEqual(520 - 220, 300)
        self.assertGreaterEqual(420 - 150, 270)
        # no picture = no strip
        self.assertIn("root.querySelector('.cw-person .agent-scene') ? personLayout(", self.page)
        self.assertIn(".chat-window.minimized > :not(.cw-figure) { display: none !important; }", self.page)

    def test_it_shows_when_the_agent_speaks_out_loud(self):
        call = self.page.split("async function toggleVoiceCall(", 1)[1].split("\nfunction ", 1)[0]
        # the call's three states are drawn by ONE function (listening / thinking / speaking), which sets cw-speaking
        self.assertIn("onState: (s, info) => { drawVoiceState(w, note, s, info);", call)
        draw = self.page.split("function drawVoiceState(", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("w.root.classList.toggle('cw-' + k, k === state)", draw)
        self.assertIn("drawVoiceState(w, note, '', null);", call)                    # the call ended: no state stays on
        self.assertIn("if (win) win.classList.toggle('cw-speaking', state === 'playing');", _src("dashboard", "assets", "agent-voice.js"))
        self.assertIn(".chat-window.cw-speaking .cw-person-waves { display: flex; }", self.page)


class TheOwnersWindow(unittest.TestCase):
    def test_his_own_scene_in_his_window(self):
        js = _src("dashboard", "assets", "itzik-chat.js")
        self.assertIn("const SCENE = '/assets/agents/figures/itzik';", js)
        self.assertIn("win.classList.toggle('person-full', w >= 560); win.classList.toggle('person-slim', w >= 440 && w < 560);", js)
        self.assertIn("object-fit:cover", js)
        self.assertIn("mask-image:linear-gradient(to right, #000 56%, transparent 100%)", js)
        self.assertNotIn("--itz-person:78px", js)
        self.assertIn("win.classList.toggle('itz-speaking', state === 'playing');", js)
        self.assertIn("win.classList.toggle('itz-speaking', !!(m && m.mode === 'speaking'));", js)

    def test_his_scene_is_on_no_client_page(self):
        self.assertNotIn("figures/itzik", _src("dashboard", "client", "index.html"))


if __name__ == "__main__":
    unittest.main()
