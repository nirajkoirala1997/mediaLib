"""People albums: growing up, two people together, the whole family, portraits, hidden gems; per-album Remove and
Undo; the score cache. Temp DB with faces and measurements written directly; no models, no images."""
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

from photolib import db as pdb, face_quality as Q, people_albums as P


def ms(y, d, h=12):
    return int(datetime(y, 1, 1, h).timestamp() * 1000) + d * 86_400_000


class PeopleAlbums(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-people-")
        path = Path(self.tmp.name) / "l.db"
        self.assertNotEqual(os.path.realpath(path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(path)
        with self.db:
            for pid, name in ((1, "Asha"), (2, "Ravi"), (3, "Mina"), (4, "Dev")):
                self.db.execute("INSERT INTO person(id, name) VALUES (?, ?)", (pid, name))
        self.n = 0

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def photo(self, t, people, w=0.2, yaw=0.0, fav=0):
        """A photo taken at t with one main face per person (None: someone not named), side by side."""
        self.n += 1
        i = self.n
        with self.db:
            self.db.execute("""INSERT INTO media(id, rel_path, content_hash, kind, taken_ms, thumb_ok, favourite)
                               VALUES (?,?,?, 'image', ?, 1, ?)""", (i, f"Photos/p{i}.jpg", f"{i:064x}", t, fav))
            for k, pid in enumerate(people):
                fid = i * 10 + k
                self.db.execute("""INSERT INTO face(id, media_id, x, y, w, h, source, score, person_id)
                                   VALUES (?,?,?, 0.2, ?, ?, 'ours', 0.9, ?)""",
                                (fid, i, 0.02 + k * (w + 0.02), w, w * 1.3, pid))
                self.db.execute("INSERT INTO face_quality VALUES (?,?,?,?,?,?,?, 0)", (fid, yaw, 0, 0, 0.3, 0.7, 500))
        return i

    def ids(self):
        return [a["id"] for a in P.albums(self.db)]

    def test_growing_up_needs_three_years(self):
        for y in (2021, 2022):
            for d in range(4):
                self.photo(ms(y, d * 5), [1])
        self.assertNotIn("grow-1", self.ids())
        for d in range(4):
            self.photo(ms(2023, d * 5), [1])
        a = P.album(self.db, "grow-1")
        self.assertEqual(a["album"]["name"], "Asha growing up")
        self.assertEqual(len(a["id"]), 12)
        self.assertEqual(a["t"], sorted(a["t"], reverse=True))

    def test_growing_up_takes_the_best_few_of_each_year(self):
        for y in (2021, 2022, 2023):
            for d in range(10):
                self.photo(ms(y, d * 5), [1])
        a = P.album(self.db, "grow-1")
        years = [time.localtime(t).tm_year for t in a["t"]]
        self.assertEqual({y: years.count(y) for y in set(years)}, {2021: 6, 2022: 6, 2023: 6})

    def test_a_pair_seen_together_often(self):
        for d in range(8):
            self.photo(ms(2024, d * 3), [1, 2])
        self.photo(ms(2024, 100), [1, 3])
        self.assertIn("pair-1-2", self.ids())
        self.assertNotIn("pair-1-3", self.ids())
        self.assertEqual(P.album(self.db, "pair-1-2")["album"]["name"], "Asha and Ravi")

    def test_the_whole_family_needs_three_people_together(self):
        for d in range(10):
            self.photo(ms(2024, d * 3), [1, 2])
            self.photo(ms(2024, d * 3 + 1), [3])
        self.assertNotIn("family", self.ids())                        # three people, never all together
        for d in range(6):
            self.photo(ms(2025, d * 3), [1, 2, 3])
        a = P.album(self.db, "family")
        self.assertEqual(len(a["id"]), 6)
        self.assertEqual(a["album"]["name"], "The whole family")

    def test_unnamed_faces_and_background_dont_count(self):
        for d in range(8):
            self.photo(ms(2024, d * 3), [1, None])
        self.assertEqual([i for i in self.ids() if i.startswith("pair")], [])

    def test_portraits_are_one_big_face(self):
        for d in range(8):
            self.photo(ms(2024, d * 3), [None], w=0.3)
            self.photo(ms(2024, d * 3 + 1), [None], w=0.1)           # too small to be a portrait
        a = P.album(self.db, "portraits")
        self.assertEqual(len(a["id"]), 8)
        self.assertTrue(all(i % 2 for i in a["id"]))

    def test_hidden_gems_are_old_and_untouched(self):
        old = [self.photo(ms(2020, d * 3), [None], w=0.3) for d in range(8)]
        self.photo(ms(2020, 200), [None], w=0.3, fav=1)               # starred: you found it already
        self.photo(int(time.time() * 1000) - 86_400_000, [None], w=0.3)   # too recent
        with self.db:
            self.db.execute("INSERT INTO collection(id, name, kind) VALUES (1, 'Mine', 'album')")
            self.db.execute("INSERT INTO collection_media(collection_id, media_id) VALUES (1, ?)", (old[0],))
            self.db.execute("INSERT INTO collection(id, name, kind) VALUES (2, 'Photos/2020', 'folder')")
            self.db.executemany("INSERT INTO collection_media(collection_id, media_id) VALUES (2, ?)", [(m,) for m in old])   # not an album
        self.assertEqual(sorted(P.album(self.db, "gems")["id"]), old[1:])

    def test_remove_is_per_album_and_undo_brings_it_back(self):
        for d in range(8):
            self.photo(ms(2024, d * 3), [1, 2], w=0.3)
        r = P.remove(self.db, "pair-1-2", [1, "2"])
        self.assertEqual((r["removed"], r["name"]), (2, "Asha and Ravi"))
        left = P.album(self.db, "pair-1-2")["id"]
        self.assertEqual(len(left), 6)
        self.assertTrue({1, 2}.isdisjoint(left))
        P.remove(self.db, "pair-1-2", [3])
        self.assertNotIn("pair-1-2", self.ids())                      # 5 left: too few to show
        P.restore(self.db, "pair-1-2", [3])
        P.restore(self.db, "pair-1-2", r["undo"])
        self.assertEqual(len(P.album(self.db, "pair-1-2")["id"]), 8)

    def test_covers_differ_from_other_cards(self):
        for d in range(8):
            self.photo(ms(2024, d * 3), [None], w=0.3)
        top = P.albums(self.db)[0]["cover"]
        self.assertNotEqual(P.albums(self.db, [top])[0]["cover"], top)

    def test_bad_ids(self):
        with self.assertRaises(LookupError):
            P.album(self.db, "grow-99")
        with self.assertRaises(LookupError):
            P.remove(self.db, "nonsense", [1])
        with self.assertRaises(ValueError):
            P.remove(self.db, "family", [])

    def test_score_cache_follows_changes(self):
        i = self.photo(ms(2024, 1), [1])
        a = Q.scores(self.db)[i][0]
        self.assertIs(Q.scores(self.db), Q.scores(self.db))           # unchanged: not worked out again
        with self.db:
            self.db.execute("UPDATE media SET favourite = 1 WHERE id = ?", (i,))
        self.assertGreater(Q.scores(self.db)[i][0], a + 1)
        with self.db:
            self.db.execute("UPDATE face_quality SET yaw = 80 WHERE face_id = ?", (i * 10,))
        self.assertLess(Q.scores(self.db)[i][0], a + 1.5)
        with self.db:
            self.db.execute("UPDATE face SET source = 'rejected' WHERE id = ?", (i * 10,))
        self.assertNotIn(i, Q.scores(self.db))


if __name__ == "__main__":
    unittest.main()
