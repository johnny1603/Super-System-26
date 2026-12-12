"""Two things the owner saw on the client dashboard (2026-12-12, client 27).

1. "What the team did here": the agent's face is a SMALL avatar beside the line. `.agent-face` fills its holder by
   design, so every row that draws one must give it a size - on every page that carries the list, narrow screens too.
2. The music / voices / sounds shelves have a place of their own in the navigation, registered as a destination.
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import destinations  # noqa: E402

with open(os.path.join(ROOT, "dashboard", "client", "index.html"), encoding="utf-8") as f:
    PAGE = f.read()
STYLE = PAGE[:PAGE.index("</style>")]


def _view(name):
    start = PAGE.index(f'<div class="view" id="view{name}">')
    return PAGE[start:PAGE.index(f"<!-- /view{name} -->", start)]


class TeamDidFace(unittest.TestCase):
    def test_the_face_has_a_fixed_small_size_in_the_row(self):
        rule = re.search(r"\.team-did-row \.agent-face \{([^}]*)\}", STYLE)
        self.assertTrue(rule)
        for part in ("width: 36px", "height: 36px", "flex: 0 0 36px"):
            self.assertIn(part, rule.group(1))
        # the general rule is the one that fills its holder: that is why a row must size it
        self.assertIn("width: 100%; height: 100%", re.search(r"\n\.agent-face \{([^}]*)\}", STYLE).group(1))

    def test_narrow_screens_keep_it_small(self):
        narrow = STYLE[STYLE.index(".team-did-titles {"):]
        narrow = narrow[narrow.index("@media (max-width: 600px)"):][:600]
        self.assertIn(".team-did-row .agent-face { width: 30px; height: 30px;", narrow)

    def test_every_list_is_drawn_by_the_one_function_with_the_sized_row(self):
        lists = re.findall(r'class="activity-list team-did"', PAGE)
        self.assertGreaterEqual(len(lists), 6)                      # home + five subject pages
        draw = PAGE[PAGE.index("async function loadTeamDid(box)"):PAGE.index("function loadTeamDidIn(view)")]
        self.assertIn('class="activity-row team-did-row"', draw)
        self.assertIn("faceHtml(", draw)

    def test_no_other_row_draws_an_unsized_face(self):
        # every place faceHtml() is used sits inside a holder with a size rule of its own
        for holder in (".persona-pick-btn .agent-face", ".support-fab .agent-face", ".chat-action .by .agent-face",
                       ".team-did-row .agent-face"):
            self.assertIn(holder, STYLE, holder)


class SoundsTab(unittest.TestCase):
    def test_the_shelves_have_their_own_tab_in_the_navigation(self):
        self.assertIn('data-view="sounds" onclick="showView(\'sounds\')"', PAGE)
        self.assertIn("'sounds'", re.search(r"const VIEWS = \[(.*?)\];", PAGE).group(1))
        view = _view("Sounds")
        for shelf in ("music", "voice", "sound"):
            self.assertEqual(PAGE.count(f'id="alShelf-{shelf}"'), 1)
            self.assertIn(f'id="alShelf-{shelf}"', view)
        self.assertIn("if (name === 'sounds') loadAudioLibrary();", PAGE)

    def test_the_media_tab_points_there_and_no_longer_hides_them(self):
        media = _view("Media")
        self.assertNotIn('id="alBox"', media)
        self.assertIn("showView('sounds')", media)
        self.assertIn('id="exBox"', media)                           # "everything is yours" stays with the media

    def test_it_is_a_registered_place_with_the_name_on_the_screen(self):
        place = destinations.REGISTRY["sounds"]
        self.assertEqual((place["view"], place["name_key"]), ("sounds", "nav_sounds"))
        line = re.search(r"^  nav_sounds: \{(.*)\},?$", PAGE, re.M).group(1)
        for lang, word in destinations.NAMES["nav_sounds"].items():
            self.assertIn(f"{lang}:'{word}'", line)
        for key in ("al_link_title", "al_link_sub", "al_link_btn"):
            row = re.search(rf"^  {key}: \{{(.*)$", PAGE, re.M).group(1)
            for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, row, key)

    def test_the_music_card_names_the_tab_the_client_sees(self):
        with open(os.path.join(ROOT, "core", "music_actions.py"), encoding="utf-8") as f:
            src = f.read()
        for word in destinations.NAMES["nav_sounds"].values():
            self.assertIn(word, src)


if __name__ == "__main__":
    unittest.main()
