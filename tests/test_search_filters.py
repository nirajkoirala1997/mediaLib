"""Search without a CLIP index, and the file:/camera:/type: filters. Uses a temp DB only, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from photolib import clip, db as pdb, server


class SearchFilters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-search-")
        self.db_path = Path(self.tmp.name) / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)
        rows = [
            # id, rel_path, kind, format, camera make, model
            (1, "Photos/Travel/Goa/IMG_0101.jpg", "image", "jpeg", "Apple", "iPhone 15 Pro"),
            (2, "Photos/Travel/Goa/IMG_0102.heic", "image", "heic", "Apple", "iPhone 15 Pro"),
            (3, "Photos/Travel/Goa/IMG_0103.mov", "video", "mov", None, None),
            (4, "Photos/Home/DSC_0001.cr3", "image", "cr3", "Canon", "EOS R50"),
            (5, "Photos/Home/LIVE.heic", "image", "heic", "Apple", "iPhone 12"),
            (6, "Photos/Home/LIVE_3.mov", "video", "mov", None, None),                  # behind 5
            (7, "Photos/.photolib-hidden/Travel/IMG_0104.jpg", "image", "jpeg", "Apple", "iPhone 15 Pro"),
            (8, "Photos/.photolib-trash/b1/Travel/IMG_0105.jpg", "image", "jpeg", "Apple", "iPhone 15 Pro"),
        ]
        with self.db:
            for mid, rel, kind, fmt, make, model in rows:
                self.db.execute("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok,
                                   camera_make, camera_model) VALUES (?,?,?,?,?,?,1,?,?)""",
                                (mid, rel, f"{mid:064x}", kind, fmt, mid * 1000, make, model))
            self.db.execute("UPDATE media SET live_pair_id = 6 WHERE id = 5")
            self.db.execute("UPDATE media SET live_pair_id = 5 WHERE id = 6")
        self.noclip = mock.patch.object(clip, "get", return_value=None)
        self.noclip.start()

    def tearDown(self):
        self.noclip.stop()
        self.db.close()
        self.tmp.cleanup()

    def ids(self, q):
        return server.search(self.db, q)["id"]

    def test_split_qualifiers(self):
        self.assertEqual(server.split_qualifiers('file:IMG_01 beach camera:"iPhone 15"'),
                         ([("file", "img_01"), ("camera", "iphone 15")], "beach"))
        self.assertEqual(server.split_qualifiers("beach"), ([], "beach"))
        self.assertEqual(server.split_qualifiers("profile:x"), ([], "profile:x"))       # not a qualifier
        with self.assertRaises(ValueError):
            server.split_qualifiers("type:banana")

    def test_filters_alone_list_newest_first_without_clip(self):
        self.assertEqual(self.ids("file:img_010"), [3, 2, 1])                # hidden 7 and trashed 8 never appear
        self.assertEqual(self.ids("file:goa"), [3, 2, 1])                    # folder names count
        self.assertEqual(self.ids("camera:canon"), [4])
        self.assertEqual(self.ids('camera:"iphone 15"'), [2, 1])
        self.assertEqual(self.ids("type:video"), [3])                        # the Live video stays behind its still
        self.assertEqual(self.ids("type:raw"), [4])
        self.assertEqual(self.ids("type:live"), [5])
        self.assertEqual(self.ids("type:heic file:goa"), [2])                # every filter must match
        self.assertEqual(self.ids("file:photolib-hidden"), [])
        self.assertEqual(self.ids("file:photos"), [])                         # the library folder itself isn't matched
        self.assertTrue(server.search(self.db, "file:goa")["clip"])          # a list, not a "no CLIP" miss

    def test_words_without_clip_are_an_empty_result_not_an_error(self):
        out = server.search(self.db, "sunset")
        self.assertEqual((out["id"], out["clip"]), ([], False))
        out = server.search(self.db, "sunset file:goa")
        self.assertEqual((out["id"], out["clip"]), ([], False))
        with self.assertRaises(ValueError):
            server.search(self.db, "   ")

    def test_ui_shows_search_without_clip(self):
        js = (server.WEB / "photos.js").read_text()
        self.assertIn("searchBox.hidden = !s.media;", js)
        self.assertNotIn("searchBox.hidden = !(s.clip", js)
        self.assertIn("SEARCH_NO_CLIP", js)


if __name__ == "__main__":
    unittest.main()
