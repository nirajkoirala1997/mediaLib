"""Save a story as an album (P1.5). Page wiring only: /api/albums/create itself is covered by the album tests.

Run:  ./run.command unittest discover -s app/tests -v
"""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


class StoryAlbum(unittest.TestCase):
    def setUp(self):
        self.js = (WEB / "stories.js").read_text()

    def test_button_and_handler(self):
        self.assertIn('data-st="album"', self.js)
        self.assertIn('a === "album") stSaveAlbum()', self.js)

    def test_saves_photos_with_a_shareable_name_or_original_title(self):
        fn = self.js[self.js.index("function stSaveAlbum()"):self.js.index("function stPaintMute()")]
        self.assertIn("ids = [...s.slides.id]", fn)
        self.assertIn('post("/api/albums/create", { name, ids })', fn)
        self.assertIn("value: s.album_name || [s.title, s.subtitle]", fn)

    def test_player_keys_wait_while_the_name_is_typed(self):
        handler = self.js[self.js.rindex('document.addEventListener("keydown"'):]
        self.assertIn("if (!ASK.el.hidden) return;", handler)

    def test_both_pages_have_the_name_dialog(self):
        for page in ("index.html", "mobile.html"):
            html = (WEB / page).read_text()
            self.assertIn('id="asker"', html, page)
            self.assertLess(html.index("/web/organised.js"), html.index("/web/stories.js"), page)   # askText first


if __name__ == "__main__":
    unittest.main()
