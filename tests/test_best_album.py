""""Best of" albums: a year needs enough strong photos, one per moment, removal is per photo and Undo works.
Temp DB with faces and measurements written directly; no models, no images."""
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from photolib import best_album as B, db as pdb
from photolib.organize import HIDDEN, TRASH


def ms(y, d, h=12):
    return int(datetime(y, 1, 1, h).timestamp() * 1000) + d * 86_400_000


class BestOf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-best-")
        path = Path(self.tmp.name) / "l.db"
        self.assertNotEqual(os.path.realpath(path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(path)
        # 2025: 12 strong photos on different days; 2024: 3 strong ones (too few for an album)
        self.y25 = [self.photo(i, ms(2025, i * 3)) for i in range(1, 13)]
        self.y24 = [self.photo(100 + i, ms(2024, i * 3)) for i in range(1, 4)]

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def photo(self, i, t, yaw=0.0, path=None):
        with self.db:
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, taken_ms, thumb_ok) VALUES (?,?,?, 'image', ?, 1)",
                            (i, path or f"Photos/2025/p{i}.jpg", f"{i:064x}", t))
            self.db.execute("INSERT INTO face(id, media_id, x, y, w, h, source, score) VALUES (?,?, 0.35, 0.2, 0.3, 0.4, 'ours', 0.9)",
                            (i, i))
            self.db.execute("INSERT INTO face_quality VALUES (?,?,?,?,?,?,?, 0)", (i, yaw, 0, 0, 0.3, 0.7, 500 - i))
        return i

    def test_a_year_with_enough_strong_photos_gets_an_album(self):
        a = B.albums(self.db)
        self.assertEqual([x["id"] for x in a], ["best-2025"])
        self.assertEqual(a[0]["n"], 12)
        self.assertTrue(a[0]["auto"] and a[0]["best"])

    def test_weak_photos_dont_make_an_album(self):
        with self.db:
            self.db.execute("UPDATE face_quality SET yaw = 70 WHERE face_id <= 6")   # turned away: 6 strong left
        self.assertEqual(B.albums(self.db), [])

    def test_album_is_best_first_and_one_per_moment(self):
        self.photo(50, ms(2025, 3) + 30_000)                           # 30 s after photo 1, and sharper
        with self.db:
            self.db.execute("UPDATE face_quality SET sharp = 2000 WHERE face_id = 50")
        a = B.album(self.db, "best-2025")
        self.assertIn(50, a["id"])
        self.assertNotIn(1, a["id"])
        self.assertEqual(a["t"], sorted(a["t"], reverse=True))         # newest first, like every album
        self.assertEqual(B.albums(self.db)[0]["cover"], f"{50:064x}")  # the best photo is the cover                                   # the same moment: only the better one
        self.assertEqual(a["album"]["name"], "Best of 2025")

    def test_trashed_and_hidden_photos_never_show(self):
        self.photo(60, ms(2025, 200), path=f"{TRASH}/p60.jpg")
        self.photo(61, ms(2025, 201), path=f"{HIDDEN}/p61.jpg")
        ids = B.album(self.db, "best-2025")["id"]
        self.assertNotIn(60, ids)
        self.assertNotIn(61, ids)

    def test_remove_takes_out_that_photo_only_and_undo_brings_it_back(self):
        r = B.remove(self.db, "best-2025", [3, "4"])
        self.assertEqual((r["removed"], r["undo"]), (2, [3, 4]))
        ids = B.album(self.db, "best-2025")["id"]
        self.assertEqual(len(ids), 10)
        self.assertFalse({3, 4} & set(ids))
        B.restore(self.db, r["undo"])
        self.assertEqual(len(B.album(self.db, "best-2025")["id"]), 12)

    def test_bad_input(self):
        with self.assertRaises(LookupError):
            B.album(self.db, "best-20x5")
        with self.assertRaises(LookupError):
            B.remove(self.db, "occ-dashain", [1])
        with self.assertRaises(B.AlbumError):
            B.remove(self.db, "best-2025", [])
        with self.assertRaises(B.AlbumError):
            B.remove(self.db, "best-2025", ["x"])
        self.assertEqual(B.remove(self.db, "best-2025", [999])["removed"], 0)   # no such photo: nothing stored

    def test_empty_library(self):
        with self.db:
            self.db.execute("DELETE FROM face")
        self.assertEqual(B.albums(self.db), [])
        self.assertEqual(B.album(self.db, "best-2025")["id"], [])


if __name__ == "__main__":
    unittest.main()
