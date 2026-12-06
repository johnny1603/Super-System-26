"""The agent stands IN the chat window: a whole person on the left of the panel, not a round icon (2026-12-07).

- every agent has a standing figure file (and the portrait it falls back to);
- the figure is part of the window, shown by classes that follow the window's width - no node moves;
- a narrow window gets a slim strip, a very narrow one the portrait again; a phone gets the slim strip;
- while the agent speaks out loud (a voice conversation, a message read aloud) the figure shows it;
- the same in the owner's window.
"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = ("johnny", "nissim", "elinor", "yoav", "maya", "uri", "lior", "itzik")


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class TheFiles(unittest.TestCase):
    def test_every_agent_has_a_standing_figure_and_a_portrait(self):
        for name in AGENTS:
            for kind in ("figure", "portrait"):
                for ext in ("webp", "png"):
                    path = os.path.join(ROOT, "dashboard", "assets", "agents", f"{name}-{kind}.{ext}")
                    self.assertTrue(os.path.isfile(path), path)


class TheClientWindow(unittest.TestCase):
    def setUp(self):
        self.page = _src("dashboard", "client", "index.html")

    def test_he_is_built_with_the_window_and_follows_the_manager(self):
        build = self.page.split("function buildWindow(id) {", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("person.className = 'cw-person';", build)
        self.assertIn('<span class="cw-person-body" data-role="person">${figureHtml(p.face, p.initial)}</span>', build)
        self.assertIn("root.appendChild(person);", build)
        self.assertIn("if (typeof wirePersonLayout === 'function') wirePersonLayout(root);", build)
        self.assertIn("set('person', el => { el.innerHTML = figureHtml(p.face, p.initial); });", self.page)

    def test_how_much_of_him_fits_follows_the_width(self):
        self.assertIn("const PERSON_FULL = 440, PERSON_SLIM = 330;", self.page)
        self.assertIn("function personLayout(width) { return width >= PERSON_FULL ? 'person-full' : width >= PERSON_SLIM ? 'person-slim' : ''; }",
                      self.page)
        css = self.page
        self.assertIn(".chat-window.person-full { --cw-person: 150px; }", css)
        self.assertIn(".chat-window.person-slim { --cw-person: 96px; }", css)
        self.assertIn(".chat-window.person-full:not(.minimized), .chat-window.person-slim:not(.minimized) { padding-left: var(--cw-person); }", css)
        # the portrait is hidden only while the figure is shown: a very narrow window gets it back
        self.assertIn(".chat-window.person-full .cw-ava, .chat-window.person-slim .cw-ava { display: none; }", css)
        self.assertIn(".cw-person { display: none; position: absolute; top: 0; bottom: 0; left: 0;", css)      # the LEFT of the panel
        phone = css.split(".cw-figure-stage { height: 68px; }", 1)[1].split("\n}", 1)[0]              # the phone block
        self.assertIn(".chat-window.person-full, .chat-window.person-slim { --cw-person: 78px; }", phone)
        self.assertIn(".chat-window.minimized > :not(.cw-figure) { display: none !important; }", css)          # minimised: unchanged

    def test_he_shows_when_he_speaks_out_loud(self):
        call = self.page.split("async function toggleVoiceCall(", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("w.root.classList.toggle('cw-speaking', s === 'speaking');", call)
        self.assertIn("w.root.classList.remove('cw-speaking');", call)
        voice = _src("dashboard", "assets", "agent-voice.js")
        self.assertIn("if (win) win.classList.toggle('cw-speaking', state === 'playing');", voice)
        self.assertIn(".chat-window.cw-speaking .cw-person-waves { display: flex; }", self.page)
        moving = self.page.split(".chat-window.cw-speaking .cw-person-body { animation:", 1)[0].rsplit("@media", 1)[1]
        self.assertIn("prefers-reduced-motion: no-preference", moving)                                         # motion only where welcome


class TheOwnersWindow(unittest.TestCase):
    def test_the_same_person_in_his_window(self):
        js = _src("dashboard", "assets", "itzik-chat.js")
        self.assertIn("person.appendChild(picture('figure', 'itz-person-body'));", js)
        self.assertIn("win.classList.toggle('person-full', w >= 460); win.classList.toggle('person-slim', w >= 340 && w < 460);", js)
        self.assertIn(".itz-window.person-full .itz-ava, .itz-window.person-slim .itz-ava { display:none; }", js)
        self.assertIn("win.classList.toggle('itz-speaking', state === 'playing');", js)
        self.assertIn("win.classList.toggle('itz-speaking', !!(m && m.mode === 'speaking'));", js)
        self.assertIn("if (!on && win) win.classList.remove('itz-speaking');", js)


if __name__ == "__main__":
    unittest.main()
