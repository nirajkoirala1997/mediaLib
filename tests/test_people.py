"""People view backend: list, suggestions, name / reject / undo, rename, merge, face crops.
Temp DB and synthetic vectors only; never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from photolib import db as pdb, faces as F, people as P
from photolib.organize import HIDDEN


class People(unittest.TestCase):
    """Person A: 12 faces, 6 named. B: 10 unnamed faces (a group). C: 2 faces (too few to group)."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-people-")
        self.dir = Path(self.tmp.name)
        self.db = pdb.connect(self.dir / "l.db")
        self.vd = self.dir / "v"
        P._cache["key"] = None
        rng = np.random.default_rng(1)
        centers = rng.normal(size=(3, 512))
        vecs, n = [], 0
        with self.db:
            self.db.execute("INSERT INTO person(id, name) VALUES (1, 'A')")
            for c, (count, named) in enumerate([(12, 6), (10, 0), (2, 0)]):
                for k in range(count):
                    n += 1
                    self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, taken_ms) VALUES (?,?,?, 'image', ?)",
                                    (n, f"Photos/d/{n}.jpg", f"{n:064x}", n * 1000))
                    v = centers[c] + rng.normal(scale=0.35, size=512)
                    vecs.append(v / np.linalg.norm(v))
                    self.db.execute("""INSERT INTO face(id, media_id, x, y, w, h, vec_row, person_id, source, score)
                                       VALUES (?, ?, 0.2, 0.2, 0.3, 0.4, ?, ?, ?, 0.9)""",
                                    (n, n, n - 1, 1 if k < named else None, "user" if k < named else "ours"))
        F._save_vectors(np.asarray(vecs), self.vd)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_list_shows_people_suggestions_and_groups(self):
        L = P.list_people(self.db, vec_dir=self.vd)
        self.assertEqual([(p["name"], p["photos"], p["suggested"]) for p in L["people"]], [("A", 6, 6)])
        self.assertEqual(L["groups"], [])                                          # never grouped on a page load
        self.assertEqual(L["faces"], 24)
        self.assertEqual(L["named"], 6)

    def test_groups_are_saved_once_as_unnamed_people(self):
        self.assertEqual(P.save_groups(self.db, vec_dir=self.vd), {"groups": 1, "faces": 10})
        L = P.list_people(self.db, vec_dir=self.vd)
        self.assertEqual([(p["name"], p["auto"], p["photos"]) for p in L["people"]], [("A", 0, 6), ("Unnamed 1", 1, 10)])
        self.assertEqual((L["named"], L["grouped"], L["loose"]), (6, 16, 0))
        self.assertEqual(P.save_groups(self.db, vec_dir=self.vd), {"groups": 0, "faces": 0})   # nothing left to group
        u = next(p["id"] for p in L["people"] if p["auto"])
        P.rename(self.db, u, "Bee")                                                # naming it makes it a real person
        self.assertEqual(self.db.execute("SELECT name, auto FROM person WHERE id = ?", (u,)).fetchone()[:], ("Bee", 0))

    def test_naming_a_group_as_someone_known_merges(self):
        P.save_groups(self.db, vec_dir=self.vd)
        u = self.db.execute("SELECT id FROM person WHERE auto = 1").fetchone()[0]
        r = P.rename(self.db, u, "a")
        self.assertTrue(r["merged"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM face WHERE person_id = 1").fetchone()[0], 16)
        self.assertIsNone(self.db.execute("SELECT 1 FROM person WHERE id = ?", (u,)).fetchone())

    def test_person_page_lists_photos_and_suggestions(self):
        D = P.get_person(self.db, 1, vec_dir=self.vd)
        self.assertEqual(D["id"], [6, 5, 4, 3, 2, 1])                              # newest first
        self.assertEqual(sorted(s["face"] for s in D["person"]["suggested"]), list(range(7, 13)))
        with self.assertRaises(LookupError):
            P.get_person(self.db, 99, vec_dir=self.vd)

    def test_name_a_group_then_undo(self):
        res = P.name_faces(self.db, list(range(13, 23)), name="  Bee  ")
        self.assertTrue(res["created"])
        self.assertEqual(res["person"]["name"], "Bee")
        L = P.list_people(self.db, vec_dir=self.vd)
        self.assertEqual({p["name"]: p["photos"] for p in L["people"]}, {"A": 6, "Bee": 10})
        self.assertEqual(L["groups"], [])
        again = P.name_faces(self.db, [23], name="bee")                            # same person, any case
        self.assertFalse(again["created"])
        P.restore_faces(self.db, res["undo"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM face WHERE person_id IS NULL AND source='ours'").fetchone()[0], 17)   # 6 of A + 10 of B + 2 of C - face 23

    def test_accept_suggestions_and_reject(self):
        P.name_faces(self.db, [7, 8, 9], person_id=1)
        P.reject_faces(self.db, [10])
        D = P.get_person(self.db, 1, vec_dir=self.vd)
        self.assertEqual(len(D["id"]), 9)
        self.assertEqual(sorted(s["face"] for s in D["person"]["suggested"]), [11, 12])   # rejected one never again
        self.assertEqual(self.db.execute("SELECT source FROM face WHERE id=7").fetchone()[0], "user")

    def test_saved_suggestions_survive_a_restart(self):
        key = (P._state_key(self.db), str(self.vd))
        val = P._compute(self.db, self.vd)
        self.assertTrue(val[0])
        P._save(key, val, self.vd)
        self.assertEqual(P._load(self.vd), (key, val))                             # exact round trip
        P._cache["key"] = P._cache["val"] = None
        real = pdb.connect
        with mock.patch.object(pdb, "connect", lambda: real(self.dir / "l.db")), \
             mock.patch.object(P, "_start_refresh") as refresh:
            P.warm(self.vd)                                                        # nothing changed: no recompute
            refresh.assert_not_called()
            self.assertEqual((P._cache["key"], P._cache["val"]), (key, val))
            P._cache["key"] = P._cache["val"] = None
            P.name_faces(self.db, [7], person_id=1)                                # faces changed since the save
            P.warm(self.vd)
            refresh.assert_called_once()
            self.assertEqual(P._cache["val"], val)                                 # the old one is served meanwhile
        F._save_vectors(np.zeros((1, 512)), self.vd)                               # other vectors: not reused
        self.assertIsNone(P._load(self.vd))

    def test_rename_and_merge(self):
        b = P.name_faces(self.db, [13, 14], name="B")["person"]["id"]
        with self.assertRaises(P.PeopleError):
            P.rename(self.db, b, "a")                                              # would clash: merge instead
        self.assertEqual(P.rename(self.db, b, "Bee")["name"], "Bee")
        res = P.merge(self.db, b, 1)
        self.assertEqual(res["moved"], 2)
        self.assertIsNone(self.db.execute("SELECT id FROM person WHERE id=?", (b,)).fetchone())
        with self.assertRaises(P.PeopleError):
            P.merge(self.db, 1, 1)

    def test_preferences_survive_rename_restart_and_merge(self):
        P.set_preferences(self.db, 1, {"relation": "Mother", "closeness": "Close", "mute_memories": True})
        P.rename(self.db, 1, "Renamed")
        self.db.close()
        self.db = pdb.connect(self.dir / "l.db")
        self.assertEqual(P.preferences(self.db, 1), {"relation": "Mother", "closeness": "Close", "mute_memories": True})
        b = P.name_faces(self.db, [13], name="B")["person"]["id"]
        P.set_preferences(self.db, b, {"closeness": "Normal", "mute_memories": False})
        P.merge(self.db, 1, b)
        self.assertEqual(P.preferences(self.db, b), {"relation": "Mother", "closeness": "Normal", "mute_memories": False})
        P.set_preferences(self.db, b, {"relation": None})
        self.assertIsNone(P.preferences(self.db, b)["relation"])
        self.assertFalse(P.get_person(self.db, b, vec_dir=self.vd)["person"]["hidden"])

    def test_upgrade_old_person_table_and_fill_empty_preferences(self):
        import sqlite3
        path = self.dir / "old.db"
        old = sqlite3.connect(path)
        with old:
            old.execute("CREATE TABLE person (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
            old.execute("INSERT INTO person VALUES (1, 'A'), (2, 'B')")
        old.close()
        upgraded = pdb.connect(path)
        self.addCleanup(upgraded.close)
        self.assertEqual(P.preferences(upgraded, 2), {"relation": None, "closeness": "Normal", "mute_memories": False})
        P.set_preferences(upgraded, 1, {"relation": "Partner", "closeness": "Show less", "mute_memories": True})
        P.set_preferences(upgraded, 2, {"relation": "Friend"})
        P.merge(upgraded, 1, 2)
        self.assertEqual(P.preferences(upgraded, 2), {"relation": "Friend", "closeness": "Show less", "mute_memories": True})
        upgraded.close()

    def test_preferences_validate_and_sort_unnamed(self):
        with self.db:
            self.db.execute("INSERT INTO person(id, name, auto) VALUES (2, 'Unnamed 1', 1), (3, 'Unnamed 2', 1)")
            self.db.execute("UPDATE face SET person_id=2 WHERE id=13")
            self.db.execute("UPDATE face SET person_id=3 WHERE id BETWEEN 14 AND 22")
        self.assertEqual([p["id"] for p in P.list_people(self.db, self.vd)["people"]], [1, 3, 2])
        for pid, changes in [(2, {"relation": "Me"}), (1, {"relation": "Uncle"}), (1, {"closeness": 1}),
                             (1, {"mute_memories": "false"}), (1, {"hidden": True})]:
            with self.assertRaises(P.PeopleError):
                P.set_preferences(self.db, pid, changes)

    def test_hide_and_unhide(self):
        r = P.hide(self.db, 1)
        self.assertEqual((r["hidden"], r["name"]), (True, "A"))
        L = P.list_people(self.db, vec_dir=self.vd)
        self.assertEqual([(p["name"], p["hidden"]) for p in L["people"]], [("A", 1)])   # still listed, flagged
        self.assertEqual(P.get_person(self.db, 1, vec_dir=self.vd)["person"]["hidden"], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM face WHERE person_id = 1").fetchone()[0], 6)  # faces stay
        from photolib import people_albums
        self.assertEqual(people_albums._named(self.db), {})
        P.hide(self.db, 1, False)
        self.assertEqual(people_albums._named(self.db), {1: "A"})
        with self.assertRaises(LookupError):
            P.hide(self.db, 99)

    def test_bad_input(self):
        for bad in ([], None, ["x"], [0]):
            with self.assertRaises(P.PeopleError):
                P.name_faces(self.db, bad, name="Z")
        with self.assertRaises(P.PeopleError):
            P.name_faces(self.db, [1], name="   ")

    def _measure(self, face, yaw=0, sharp=500):
        self.db.execute("INSERT INTO face_quality VALUES (?, ?, 0, 0, 0.3, 0.6, ?, 0)", (face, yaw, sharp))

    def _pool(self):
        pool = P._covers(self.db)[1]
        one = P.list_people(self.db, vec_dir=self.vd)["people"][0]
        self.assertEqual((one["cover"], one["covers"]), (pool[0], pool))
        self.assertEqual(P.get_person(self.db, 1, vec_dir=self.vd)["person"]["cover"], pool[0])
        return pool

    def test_covers_are_the_good_faces(self):
        with self.db:
            self.db.execute("UPDATE media SET taken_ms = id * 86400000")
            self.db.execute("UPDATE face SET w = 0.6, h = 0.7 WHERE id = 1")        # the biggest, but turned away
            self._measure(1, yaw=60)
            self._measure(2, sharp=5)                                               # blurred
            for f in (3, 4, 5):
                self._measure(f)                                                    # 6 isn't measured
        self.assertEqual(sorted(self._pool()), [3, 4, 5])
        with self.db:                                                               # someone else beside face 3
            self.db.execute("INSERT INTO face(id, media_id, x, y, w, h, score) VALUES (90, 3, 0.35, 0.2, 0.3, 0.4, 0.9)")
            self.db.execute("UPDATE media SET rel_path = ? WHERE id = 4", (f"{HIDDEN}/4.jpg",))
        self.assertEqual(self._pool(), [5])

    def test_covers_without_measured_faces_are_the_biggest(self):
        with self.db:
            self.db.execute("UPDATE media SET taken_ms = id * 86400000")
            self.db.execute("UPDATE face SET w = 0.6, h = 0.7 WHERE id = 2")
        pool = self._pool()
        self.assertEqual((pool[0], sorted(pool)), (2, [1, 2, 3, 4, 5, 6]))

    def test_covers_take_one_face_per_burst(self):
        self.assertEqual(len(self._pool()), 1)                                      # the photos are 1 s apart

    def test_face_crop(self):
        Image.new("RGB", (800, 600), (200, 50, 50)).save(self.dir / "p.webp")
        im = P.face_crop(self.db, 1, lambda h: self.dir / "p.webp")
        self.assertEqual(im.size, (P.FACE_PX, P.FACE_PX))
        with self.assertRaises(LookupError):
            P.face_crop(self.db, 999, lambda h: self.dir / "p.webp")


if __name__ == "__main__":
    unittest.main()
