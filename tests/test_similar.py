""""Similar shots": near-duplicate sets inside one proposal, sharpest first. Temp DB only.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest

import numpy as np
from PIL import Image

from photolib import db as pdb, near_dupes as N, proposals as P, review as R, similar as SIM


def groups():
    return [
        {"key": "event:2024-11-03:1", "kind": "event", "path": "2024/2024-11-03 Kullu", "place": "Kullu",
         "t0": 1000, "t1": 9000, "items": [(i, "gps") for i in (1, 2, 3, 4, 5)]},
        {"key": "event:2024-11-04:1", "kind": "event", "path": "2024/2024-11-04 Manali", "place": "Manali",
         "t0": 20000, "t1": 30000, "items": [(i, "gps") for i in (6, 7, 8, 9)]},
    ]


class Similar(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.assertNotEqual(os.path.realpath(self.path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.path)
        kind = {5: "video", 9: "video"}
        trash = {4}
        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, taken_ms, kind, thumb_ok, width, height) VALUES (?,?,?,?,?,1,?,?)",
                [(i, f"Photos/{'.photolib-trash/b/' if i in trash else ''}dump/IMG_{i}.jpg", f"{i:064x}",
                  i * 1000, kind.get(i, "image"), 4000, 3000) for i in range(1, 10)])
        P.replace(self.db, groups())
        # Near-dupe groups: {1..5} in Kullu (4 is trashed, 5 a video: both left out); {6,7} in Manali;
        # {8,9} in Manali but 9 is a video, so 8 alone is no set.
        sets = {1: [1, 2, 3, 4, 5], 2: [6, 7], 3: [8, 9]}
        sharp = {1: 10.0, 2: 50.0, 3: 20.0, 4: 99.0, 5: 99.0, 6: 5.0, 7: 5.0, 8: 1.0, 9: 1.0}
        with self.db:
            for g, ids in sets.items():
                self.db.execute("INSERT INTO near_dupe_group(id, kind, created_at) VALUES (?, 'image', 0)", (g,))
                for i in ids:
                    self.db.execute("INSERT INTO near_dupe_item(content_hash, group_id) VALUES (?,?)", (f"{i:064x}", g))
                    self.db.execute("INSERT INTO near_dupe_hash(content_hash, phash, sharp) VALUES (?, '0', ?)",
                                    (f"{i:064x}", sharp[i]))
            self.db.execute("UPDATE media SET width=6000, height=4000 WHERE id=7")    # 6 & 7 tie on sharpness

    def tearDown(self):
        self.db.close()
        for s in ("", "-wal", "-shm"):
            if os.path.exists(self.path + s):
                os.unlink(self.path + s)

    def test_sets_inside_one_proposal_sharpest_first(self):
        D = R.similar(self.db)
        self.assertEqual([s["path"] for s in D["sets"]], ["2024/2024-11-03 Kullu", "2024/2024-11-04 Manali"])
        self.assertEqual(D["id"], [2, 3, 1, 7, 6])           # no trashed 4, no video 5; 7 wins the tie on pixels
        self.assertEqual(D["b"], [1, 0, 0, 1, 0])
        self.assertEqual(D["p"], [0, 0, 0, 1, 1])
        self.assertEqual(len({len(D[k]) for k in ("id", "h", "t", "v", "d", "ok", "l", "p", "b")}), 1)
        self.assertEqual([s["n"] for s in D["sets"]], [3, 2])

    def test_under_and_counts(self):
        self.assertEqual(R.similar(self.db, under="2024/2024-11-04 Manali")["id"], [7, 6])
        self.assertEqual(R.similar(self.db, under="2024/2024-11-04 Man")["id"], [])
        pid = {r[0]: r[1] for r in self.db.execute("SELECT path, id FROM proposal")}
        self.assertEqual(R.similar_counts(self.db), {pid["2024/2024-11-03 Kullu"]: 1, pid["2024/2024-11-04 Manali"]: 1})

    def test_sharpness_prefers_detail(self):
        rng = np.random.default_rng(1)
        sharp = Image.fromarray(rng.integers(0, 255, (64, 64), dtype=np.uint8))
        blurred = sharp.resize((8, 8)).resize((64, 64), Image.Resampling.BILINEAR)
        self.assertGreater(N.sharpness_image(sharp), N.sharpness_image(blurred) * 5)


class LibraryWide(Similar):
    """P2.2: the same sets over every visible photo, not just proposed ones, plus the compare data for one set."""

    def setUp(self):
        super().setUp()
        # 10 and 11 sit in a hand-made folder (in no proposal) and are the newest: a set only the library-wide view has.
        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, taken_ms, kind, thumb_ok, width, height, size, format, favourite) "
                "VALUES (?,?,?,?, 'image', 1, 4000, 3000, ?, 'jpeg', ?)",
                [(10, "Photos/Travel/a.jpg", f"{10:064x}", 50_000, 2_000_000, 1),
                 (11, "Photos/Travel/b.jpg", f"{11:064x}", 51_000, 1_000_000, 0)])
            self.db.execute("INSERT INTO near_dupe_group(id, kind, created_at) VALUES (4, 'image', 0)")
            for i, sh in ((10, 4.0), (11, 8.0)):
                self.db.execute("INSERT INTO near_dupe_item(content_hash, group_id) VALUES (?, 4)", (f"{i:064x}",))
                self.db.execute("INSERT INTO near_dupe_hash(content_hash, phash, sharp) VALUES (?, '0', ?)", (f"{i:064x}", sh))

    def test_all_sets_newest_first_visible_photos_only(self):
        D = SIM.all_sets(self.db)
        self.assertEqual([s["gid"] for s in D["sets"]], [4, 2, 1])   # 8's set has only a video beside it
        self.assertEqual(D["id"], [11, 10, 7, 6, 2, 3, 1])           # sharpest first; no trashed 4, no video 5
        self.assertEqual(D["b"], [1, 0, 1, 0, 1, 0, 0])
        self.assertEqual(D["sets"][0], {"gid": 4, "path": "Photos/Travel", "n": 2})
        self.assertEqual(len({len(D[k]) for k in ("id", "h", "t", "v", "d", "ok", "l", "p", "b")}), 1)
        self.assertEqual(R.similar(self.db)["id"], [2, 3, 1, 7, 6])  # the proposal-only view is unchanged

    def test_one_set(self):
        self.assertEqual(SIM.all_sets(self.db, 2)["id"], [7, 6])
        C = SIM.one_set(self.db, 4)
        self.assertEqual([x["id"] for x in C["items"]], [11, 10])
        a = C["items"][0]
        self.assertEqual((a["best"], a["folder"], a["name"], a["w"], a["hgt"], a["size"], a["sharp"], a["face"]),
                         (1, "Photos/Travel", "b.jpg", 4000, 3000, 1_000_000, 8.0, None))
        self.assertEqual(C["items"][1]["fav"], 1)
        self.assertIsNone(SIM.one_set(self.db, 3))                   # one photo and a video: nothing to compare
        self.assertIsNone(SIM.one_set(self.db, 99))

    def test_keep_all_settles_a_set_until_a_new_lookalike_joins(self):
        self.assertEqual(SIM.open_gids(self.db), [4, 2, 1])
        k = SIM.keep(self.db, [6, 7])["keep"]
        self.assertEqual(SIM.open_gids(self.db), [4, 1])
        self.assertEqual([s["gid"] for s in SIM.all_sets(self.db)["sets"]], [4, 1])
        self.assertEqual(SIM.all_sets(self.db, 2)["id"], [7, 6])     # asked for by id: still there (Undo goes back to it)
        with self.db:                                                # a new run: other group ids, the decision holds
            self.db.execute("INSERT INTO near_dupe_group(id, kind, created_at) VALUES (9, 'image', 0)")
            self.db.execute("UPDATE near_dupe_item SET group_id = 9 WHERE group_id = 2")
        self.assertEqual(SIM.open_gids(self.db), [4, 1])
        with self.db:                                                # 8 looks like them too: a set to look at again
            self.db.execute("UPDATE near_dupe_item SET group_id = 9 WHERE content_hash = ?", (f"{8:064x}",))
        self.assertEqual(SIM.open_gids(self.db), [4, 9, 1])
        SIM.keep(self.db, [1, 2])                                    # two decisions that only cover it together don't settle it
        SIM.keep(self.db, [2, 3])
        self.assertIn(1, SIM.open_gids(self.db))
        with self.db:
            self.db.execute("UPDATE near_dupe_item SET group_id = 3 WHERE content_hash = ?", (f"{8:064x}",))
        SIM.unkeep(self.db, k)
        self.assertEqual(SIM.open_gids(self.db), [4, 9, 1])
        with self.assertRaises(ValueError):
            SIM.keep(self.db, [1])

    def test_phone_guest_cannot_list(self):
        from photolib import server
        for p in ("/api/similar", "/api/similar/4"):
            self.assertIsNone(server.PHONE_GET.match(p))
            self.assertIsNotNone(server.PHONE_GET_ADMIN.match(p))
        self.assertNotIn("/api/similar/keep", server.PHONE_POST_GUEST)


if __name__ == "__main__":
    unittest.main()
