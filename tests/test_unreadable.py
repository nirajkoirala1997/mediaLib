"""Unreadable-files view (P1.3). Temp DB only, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import legacy_config  # noqa: F401  (folder settings these tests use)

from photolib import db as pdb, organize, server


class Unreadable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-unread-")
        path = Path(self.tmp.name) / "library.db"
        self.assertNotEqual(os.path.realpath(path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(path)
        L = organize.LIB
        rows = [
            (1, f"{L}/A/ok.jpg", "a" * 64, None),
            (2, f"{L}/A/broken.jpg", "b" * 64, "cannot identify image file"),
            (3, f"{L}/B/broken_copy.jpg", "b" * 64, "cannot identify image file"),   # same content: one tile
            (4, f"{L}/A/bad.heic", "c" * 64, "HEIF decode failed"),
            (5, f"{organize.HIDDEN}/x/secret.jpg", "d" * 64, "truncated"),       # hidden: left out
            (6, f"{organize.TRASH}/b1/A/old.jpg", "e" * 64, "truncated"),        # in the Trash: left out
            (7, f"{L}/A/gone.jpg", None, "emptied from Trash"),                  # bookkeeping, not a file problem
        ]
        with self.db:
            self.db.executemany("INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, error) "
                                "VALUES (?,?,?,'image','jpeg',?,?)", [(i, p, h, i * 1000, e) for i, p, h, e in rows])
        self.patch = mock.patch.object(server, "db", lambda: self.db)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.db.close()
        self.tmp.cleanup()

    def test_view_lists_visible_unreadable_files_with_their_error(self):
        d = server.unreadable_items()
        self.assertEqual(sorted(d["id"]), [2, 4])
        got = dict(zip(d["id"], zip(d["err"], d["path"])))
        self.assertEqual(got[2], ("cannot identify image file", f"{organize.LIB}/A/broken.jpg"))
        self.assertEqual(got[4][0], "HEIF decode failed")
        self.assertTrue(all(ok == 2 for ok in d["ok"]))

    def test_state_count_matches_the_view(self):
        n = self.db.execute(f"SELECT count(DISTINCT content_hash) FROM media WHERE {server.UNREADABLE} "
                            f"AND content_hash IS NOT NULL AND {organize.VISIBLE}").fetchone()[0]
        self.assertEqual(n, len(server.unreadable_items()["id"]))

    def test_page_wires_the_pill_and_view(self):
        web = Path(server.__file__).resolve().parent.parent / "web"
        self.assertIn('id="unreadable" href="#unreadable"', (web / "index.html").read_text())
        js = (web / "photos.js").read_text()
        self.assertIn('"/api/unreadable"', js)
        self.assertIn('s.role === "guest"', js)


if __name__ == "__main__":
    unittest.main()
