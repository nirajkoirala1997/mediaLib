"""P2.5 more Smart Albums: Videos, Screenshots, Recently added, seasons, night shots. Temp DB only.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

from photolib import db as pdb, library_albums as L

NOW = int(datetime(2026, 12, 12, 12, 0).timestamp() * 1000)


def local_ms(y, mo, d, h):
    return int(datetime(y, mo, d, h, 0).timestamp() * 1000)      # local time, as the albums read it


class LibraryAlbums(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-libalb-")
        path = Path(self.tmp.name) / "l.db"
        self.assertNotEqual(os.path.realpath(path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(path)
        L._CACHE.clear()
        rows, n = [], 0

        def add(kind="image", taken=None, path=None, fmt="jpeg", cam="Apple", added=None, live=None):
            nonlocal n
            n += 1
            rows.append((n, path or f"Photos/d/{n}.{fmt}", f"{n:064x}", kind, fmt, cam, taken, added, live))
            return n

        for k in range(30):
            add(taken=local_ms(2024, 7, 1 + k % 28, 11))               # monsoon, daytime
        for k in range(30):
            add(taken=local_ms(2024, 12, 1 + k % 28, 21))              # winter nights: winter and night albums
        add(taken=local_ms(2024, 3, 3, 23), cam=None, fmt="png")      # a screenshot at night: neither night nor spring
        add(path="Photos/d/Screenshot 2024-01-01.jpg", taken=local_ms(2024, 1, 1, 10))
        add(kind="video", taken=local_ms(2024, 7, 2, 10))
        still = add(taken=local_ms(2024, 7, 3, 10), added=NOW - 2 * 86_400_000)
        add(kind="video", taken=local_ms(2024, 7, 3, 10), live=still)  # a Live Photo's clip: not in Videos
        add(taken=local_ms(2024, 4, 1, 10), path="Photos/.photolib-trash/b/x.jpg", added=NOW)   # trashed: nowhere
        with self.db:
            self.db.executemany("""INSERT INTO media(id, rel_path, content_hash, kind, format, camera_make, taken_ms,
                                   added_ms, live_pair_id, thumb_ok) VALUES (?,?,?,?,?,?,?,?,?,1)""", rows)
            self.db.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (n, still))

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def cards(self):
        return {a["id"]: a for a in L.albums(self.db, NOW)}

    def test_cards(self):
        C = self.cards()
        self.assertEqual(list(C), ["lib-recent", "lib-videos", "lib-screenshots", "night", "season-winter", "season-monsoon"])
        self.assertEqual({k: a["n"] for k, a in C.items()},
                         {"lib-recent": 1, "lib-videos": 1, "lib-screenshots": 2, "night": 30, "season-winter": 30,
                          "season-monsoon": 31})                       # winter leaves the Jan screenshot out
        self.assertEqual({a["smart"] for a in C.values()}, {"utility", "night", "season"})
        self.assertTrue(all(a["auto"] and a["cover"] for a in C.values()))

    def test_album_filters_match_the_cards(self):
        meta, extra, args = L.album(self.db, "lib-screenshots", NOW)
        got = {r[0] for r in self.db.execute(f"SELECT rel_path FROM media WHERE {L._BASE}{extra}", args)}
        self.assertEqual(got, {"Photos/d/61.png", "Photos/d/Screenshot 2024-01-01.jpg"})
        self.assertEqual(meta["smart"], "utility")
        with self.assertRaises(LookupError):
            L.album(self.db, "season-spring", NOW)                     # too few photos: no album
        with self.assertRaises(LookupError):
            L.album(self.db, "lib-nope", NOW)

    def test_ids(self):
        for good in ("lib-videos", "season-monsoon", "night"):
            self.assertTrue(L.is_id(good))
        for bad in ("nights", "place-x", "", None, 3):
            self.assertFalse(L.is_id(bad))


if __name__ == "__main__":
    unittest.main()
