"""The client's media library and what leaves with him (the owner, 2026-12-07).

- three shelves (music, voice, sound); every new piece Lior makes is put on its shelf, named in plain words;
- Lior checks the library BEFORE the vendor: an item picked by id, or one that fits, is used again at no cost and the
  answer says so; `new: true` asks for a new one; nothing is sent to the vendor on a reuse;
- the client renames and marks favourites; his page shows his own shelves (session), no vendor name anywhere;
- the export lists every produced file with how it downloads (videos from Drive, never through us); the closing
  emails say the media is his; the terms say it in five languages.
"""
import os
import re
import sys
import types
import unittest

_httpx = sys.modules.setdefault("httpx", types.ModuleType("httpx"))
for _name in ("Response", "Client", "HTTPError", "TimeoutException", "RequestError"):
    if not hasattr(_httpx, _name):
        setattr(_httpx, _name, type(_name, (Exception,), {}))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import audio_library, production_house  # noqa: E402


def _read(*parts):
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), *parts), encoding="utf-8") as f:
        return f.read()


class Store(unittest.TestCase):
    def setUp(self):
        from core import work_requests
        self.wr, self.store = work_requests, {}
        self.saved = (work_requests._read, work_requests._write)
        work_requests._read = lambda key: self.store.get(key)
        work_requests._write = lambda key, value: self.store.__setitem__(key, value)

    def tearDown(self):
        self.wr._read, self.wr._write = self.saved


class Library(Store):
    def test_shelves_names_and_the_client_view(self):
        a = audio_library.add(27, "music", "f1", "upbeat acoustic guitar warm morning", seconds=30,
                              made_for="סרטון ההשקה")
        audio_library.add(27, "voice", "f2", "", text="ברוכים הבאים", voice_id="v1")
        self.assertEqual(a["name"], "סרטון ההשקה")
        self.assertEqual(a["format"], "MP3")
        view = audio_library.view(27)
        self.assertEqual(view["count"], 2)
        self.assertEqual(view["shelves"]["sound"], [])
        shown = view["shelves"]["music"][0]
        self.assertNotIn("brief", shown)
        self.assertNotIn("voice_id", shown)
        self.assertEqual(audio_library.view(28)["count"], 0)            # his own library only

    def test_rename_and_favourite(self):
        a = audio_library.add(27, "music", "f1", "calm piano")
        self.assertEqual(audio_library.rename(27, a["id"], "  פסנתר רגוע ")["name"], "פסנתר רגוע")
        self.assertTrue(audio_library.favourite(27, a["id"], True)["favourite"])
        with self.assertRaises(audio_library.LibraryError):
            audio_library.rename(27, "nope", "x")
        with self.assertRaises(audio_library.LibraryError):
            audio_library.rename(27, a["id"], "   ")

    def test_find_what_fits(self):
        audio_library.add(27, "music", "f1", "upbeat acoustic guitar warm morning", seconds=30)
        self.assertEqual(audio_library.find(27, "music", "warm upbeat acoustic guitar morning", seconds=40)["file_id"], "f1")
        self.assertEqual(audio_library.find(27, "music", "dark cinematic drums"), {})
        self.assertEqual(audio_library.find(27, "music", "upbeat acoustic guitar warm morning", seconds=120), {})
        audio_library.add(27, "voice", "f2", "", text="Welcome  to the shop", voice_id="v1")
        self.assertEqual(audio_library.find(27, "voice", text="welcome to the shop", voice_id="v1")["file_id"], "f2")
        self.assertEqual(audio_library.find(27, "voice", text="welcome to the shop", voice_id="v2"), {})


class Production(Store):
    def setUp(self):
        super().setUp()
        from core import elevenlabs_service
        self.el, self.calls = elevenlabs_service, []
        self.saved_p = (elevenlabs_service.compose_music, production_house.media_key, production_house._save_audio,
                        production_house._meter)
        elevenlabs_service.compose_music = lambda *a: self.calls.append(a) or (b"x" * 100, 5)
        production_house.media_key = lambda: "k"
        production_house._save_audio = lambda cid, folder, name, content: {"id": f"new-{len(self.calls)}", "webViewLink": "L"}
        production_house._meter = lambda *a: None

    def tearDown(self):
        super().tearDown()
        (self.el.compose_music, production_house.media_key, production_house._save_audio,
         production_house._meter) = self.saved_p

    def test_made_once_then_reused_and_said(self):
        first = production_house.music(27, {"brief": "upbeat acoustic guitar warm morning", "seconds": 30,
                                            "made_for": "launch video"})
        self.assertFalse(first["reused"])
        self.assertEqual(first["library_name"], "launch video")
        again = production_house.music(27, {"brief": "warm upbeat acoustic guitar morning", "seconds": 30})
        self.assertTrue(again["reused"])
        self.assertEqual(again["file_id"], first["file_id"])
        self.assertEqual(again["credits"], 0)
        self.assertEqual(len(self.calls), 1)                                      # the vendor was asked once
        self.assertEqual(audio_library.get(27, first["library_id"])["uses"], 1)
        fresh = production_house.music(27, {"brief": "warm upbeat acoustic guitar morning", "new": True})
        self.assertFalse(fresh["reused"])
        self.assertEqual(len(self.calls), 2)
        picked = production_house.music(27, {"library_id": first["library_id"]})
        self.assertTrue(picked["reused"])
        self.assertEqual(production_house.music(27, {"library_id": "nope"})["status"], "not_in_library")
        summary = production_house._summary(again)
        self.assertTrue(summary["reused"])
        self.assertEqual(summary["library_name"], "launch video")


class SoundsAndCharacters(Store):
    def setUp(self):
        super().setUp()
        import base64
        from core import elevenlabs_service
        self.el, self.calls = elevenlabs_service, []
        self.saved_p = (elevenlabs_service.sound_effect, elevenlabs_service.design_voice,
                        elevenlabs_service.save_designed_voice, elevenlabs_service.speech, production_house.media_key,
                        production_house._save_audio, production_house._meter)
        elevenlabs_service.sound_effect = lambda *a: self.calls.append(("sound",) + a) or (b"s" * 50, None)
        elevenlabs_service.design_voice = lambda *a: self.calls.append(("design",) + a) or {
            "previews": [{"generated_voice_id": "g1", "audio_base_64": base64.b64encode(b"v" * 40).decode(),
                          "duration_secs": 6.5}], "text": "sample"}
        elevenlabs_service.save_designed_voice = lambda *a, **k: self.calls.append(("save",) + a) or "VOICE-1"
        elevenlabs_service.speech = lambda key, voice_id, text, model: self.calls.append(("speech", voice_id)) or (b"n", None)
        production_house.media_key = lambda: "k"
        production_house._save_audio = lambda cid, folder, name, content: {"id": f"{folder}-{len(self.calls)}", "webViewLink": "L"}
        production_house._meter = lambda *a: None

    def tearDown(self):
        super().tearDown()
        (self.el.sound_effect, self.el.design_voice, self.el.save_designed_voice, self.el.speech,
         production_house.media_key, production_house._save_audio, production_house._meter) = self.saved_p

    def test_sounds_fill_the_shelf_and_are_reused(self):
        first = production_house.sound(27, {"brief": "soft door chime bright shop entrance", "seconds": 3})
        self.assertEqual(first["kind"], "sound")
        self.assertEqual(audio_library.view(27)["shelves"]["sound"][0]["file_id"], first["file_id"])
        again = production_house.sound(27, {"brief": "bright soft shop entrance door chime"})
        self.assertTrue(again["reused"])
        self.assertEqual(sum(1 for c in self.calls if c[0] == "sound"), 1)
        production_house.sound(27, {"brief": "x", "seconds": 99})
        self.assertEqual(self.calls[-1][3], 30.0)                                 # the vendor's 30-second ceiling

    def test_a_character_gets_one_voice_and_keeps_it(self):
        made = production_house.character_voice(27, {"character": "Dana", "description": "warm woman in her forties"})
        self.assertEqual((made["voice_id"], made["reused"]), ("VOICE-1", False))
        self.assertEqual(sum(1 for c in self.calls if c[0] == "design"), 1)
        again = production_house.character_voice(27, {"character": " dana ", "description": "anything"})
        self.assertTrue(again["reused"])
        self.assertEqual(again["voice_id"], "VOICE-1")
        self.assertEqual(sum(1 for c in self.calls if c[0] == "design"), 1)       # never designed twice
        line = production_house.voice(27, {"text": "Welcome to the shop", "character": "Dana"})
        self.assertTrue(line["success"])
        self.assertEqual(self.calls[-1], ("speech", "VOICE-1"))                    # read in HER voice
        self.assertEqual(production_house.voice(27, {"text": "hi", "character": "Noa"})["status"],
                         "character_has_no_voice")
        self.assertEqual(production_house.character_voice(28, {"character": "Dana"})["status"], "no_description")
        shelf = audio_library.view(27)["shelves"]["voice"]
        self.assertTrue(any(i["character"] == "Dana" for i in shelf))


class Wiring(unittest.TestCase):
    def test_routes_parity_and_admin_view(self):
        api = _read("core", "api_server.py")
        for route in ('@app.get("/api/client/audio-library")', '@app.post("/api/client/audio-library/rename")',
                      '@app.post("/api/client/audio-library/favourite")', '@app.get("/api/client/media-export")'):
            self.assertIn(route, api)
        from core import admin_view, chat_parity
        self.assertIn("GET /api/client/audio-library", chat_parity.PARITY)
        self.assertIn("client_audio_library", admin_view.READ_ENDPOINTS)
        self.assertNotIn("client_audio_library_rename", admin_view.READ_ENDPOINTS)

    def test_the_page_has_three_shelves_and_no_vendor_name(self):
        page = _read("dashboard", "client", "index.html")
        for shelf in ("music", "voice", "sound"):
            self.assertIn(f'id="alShelf-{shelf}"', page)
        block = page[page.index('id="alBox"'):page.index('id="exBox"') + 2000]
        js = page[page.index("const alUI"):page.index("async function invLoad(opts)")]
        for vendor in ("ElevenLabs", "elevenlabs", "Higgsfield", "higgsfield"):
            self.assertNotIn(vendor, block + js)
        keys = re.findall(r"^  ((?:al|ex)_\w+): \{ he:'[^\n]*$", page, re.M)
        self.assertGreater(len(keys), 15)
        for line in re.findall(r"^  (?:al|ex)_\w+: \{[^\n]*$", page, re.M):
            for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
                self.assertIn(lang, line)

    def test_audio_plays_in_the_built_in_player(self):
        from core import drive_download
        self.assertIn("audio/mpeg", drive_download.PLAYABLE_AUDIO)

    def test_export_videos_never_through_us(self):
        from core import media_export
        self.assertEqual(media_export._how("video/mp4", 10, 10 ** 9), "drive")
        self.assertEqual(media_export._how("audio/mpeg", 10, 10 ** 9), "here")
        self.assertEqual(media_export._how("image/png", 10 ** 9, 10), "drive")

    def test_departure_keeps_and_says(self):
        api = _read("core", "api_server.py")
        self.assertIn("media_link=media_link", api)
        self.assertIn('export["media_made_for_you"]', api)
        from core import email_service
        for table in (email_service._ACCOUNT_CLOSED_I18N, email_service._ACCOUNT_TRANSFERRED_I18N):
            self.assertEqual(set(table["media"]), {"he", "en", "fr", "ar", "ru"})
        terms = _read("dashboard", "terms", "index.html")
        line = next(l for l in terms.splitlines() if l.strip().startswith("s9_p4:"))
        for lang in ("he:", "en:", "fr:", "ar:", "ru:"):
            self.assertIn(lang, line)
        self.assertIn('data-i18n="s9_p4"', terms)


if __name__ == "__main__":
    unittest.main()
