"""the read-only "Organised" queries. Temp DB only: nothing here touches files or the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest

from photolib import db as pdb, proposals as P, review as R


def groups():
    return [
        {"key": "trip:2024-11-03", "kind": "trip", "path": "2024/2024-11 Manali trip", "name": "Manali trip",
         "info": {"days": 2, "places": {"Manali": 3}, "regions": {"Himachal": 3}}},
        {"key": "event:2024-11-03:1", "kind": "event", "path": "2024/2024-11 Manali trip/2024-11-03 Kullu",
         "parent": "trip:2024-11-03", "place": "Kullu", "t0": 3000, "t1": 4000, "info": {"how": {"gps": 2}},
         "items": [(1, "gps"), (2, "time only · check: WhatsApp")]},
        {"key": "event:2024-11-04:1", "kind": "event", "path": "2024/2024-11 Manali trip/2024-11-04 Manali",
         "parent": "trip:2024-11-03", "place": "Manali", "t0": 5000, "t1": 6000, "info": {"how": {"gps": 1}},
         "items": [(3, "gps")]},
        {"key": "event:2024-11-04:2", "kind": "event", "path": "2024/2024-11-04 Home", "place": "Home",
         "t0": 7000, "t1": 7000, "items": [(4, "time only")]},
        {"key": "event:2024_05-01:1", "kind": "event", "path": "2024/2024_05-01", "t0": 1, "t1": 1,
         "items": [(5, "time only")]},
        {"key": "cat:Screenshots:2024", "kind": "category", "path": "Screenshots/2024", "name": "Screenshots",
         "items": [(6, "screenshot (name)"), (7, "PNG without camera data · check"), (8, "screenshot (name)")]},
    ]


class Review(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.assertNotEqual(os.path.realpath(self.path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.path)
        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, taken_ms, kind, thumb_ok) VALUES (?,?,?,?,?,?)",
                [(i, f"Photos/dump/IMG_{i}.jpg", f"{i:064x}", i * 1000, "image", 1 if i != 1 else 0)
                 for i in range(1, 9)])
        P.replace(self.db, groups())

    def tearDown(self):
        self.db.close()
        for s in ("", "-wal", "-shm"):
            if os.path.exists(self.path + s):
                os.unlink(self.path + s)

    def stored(self, where="1"):
        return {r[0] for r in self.db.execute(f"SELECT media_id FROM proposal_item i WHERE {where}")}

    def test_counts_match_proposal_item(self):
        T = R.tree(self.db)
        self.assertEqual(T["n"], len(self.stored()))
        self.assertEqual(sum(p["n"] for p in T["p"]), 8)
        self.assertEqual(T["check"], len(self.stored("reason LIKE '%· check%'")))
        self.assertEqual(T["check"], 2)
        by = {p["key"]: p for p in T["p"]}
        self.assertEqual(by["trip:2024-11-03"]["n"], 0)                   # a trip holds events, not files
        self.assertEqual(by["event:2024-11-03:1"]["parent"], by["trip:2024-11-03"]["id"])
        self.assertEqual(by["event:2024-11-03:1"]["cover"], f"{2:064x}")   # first file with a thumbnail
        self.assertEqual(by["event:2024-11-03:1"]["t0"], 3)                # seconds, like /api/timeline

    def test_every_item_browsable(self):
        everything = R.items(self.db)
        self.assertEqual(set(everything["id"]), self.stored())
        self.assertEqual(len(everything["id"]), len(self.stored()))
        T = R.tree(self.db)
        per_leaf = []
        for p in T["p"]:
            if p["kind"] != "trip":
                got = R.items(self.db, under=p["path"])
                per_leaf += [i for i, q in zip(got["id"], got["p"]) if q == p["id"]]
        self.assertEqual(sorted(per_leaf), sorted(self.stored()))

    def test_under_is_a_path_prefix_not_a_like_pattern(self):
        self.assertEqual(set(R.items(self.db, under="2024/2024-11 Manali trip")["id"]), {1, 2, 3})
        self.assertEqual(R.items(self.db, under="2024/2024-11 Manali")["id"], [])       # not a folder boundary
        # "_" must not match any character: 2024_05-01 is only itself
        self.assertEqual(R.items(self.db, under="2024/2024_05-01")["id"], [5])
        self.assertEqual(R.items(self.db, under="2024/2024-05-01")["id"], [])
        self.assertEqual(set(R.items(self.db, under="Screenshots")["id"]), {6, 7, 8})

    def test_sections_keep_proposals_together(self):
        got = R.items(self.db, under="2024")
        seen, last = [], None
        for p in got["p"]:
            if p != last:
                self.assertNotIn(p, seen)
                seen.append(p)
                last = p

    def test_check_and_day(self):
        self.assertEqual(sorted(R.items(self.db, check=True)["id"]), [2, 7])
        day = R.items(self.db, day="2024-11-04")
        self.assertEqual(day["id"], [3, 4])                               # both events that day, by time
        with self.assertRaises(ValueError):
            R.items(self.db, day="2024-11-04%")

    def test_trashed_files_drop_out_everywhere(self):
        with self.db:
            self.db.execute("UPDATE media SET rel_path = 'Photos/.photolib-trash/b1/dump/IMG_2.jpg' WHERE id = 2")
        T = R.tree(self.db)
        self.assertEqual(T["n"], 7)
        self.assertEqual(T["check"], 1)
        self.assertNotIn(2, R.items(self.db)["id"])
        self.assertEqual(len(R.items(self.db)["id"]), T["n"])

    def test_of_media(self):
        self.assertEqual(R.of_media(self.db, 7)["path"], "Screenshots/2024")
        self.assertIn("check", R.of_media(self.db, 7)["reason"])
        self.assertIsNone(R.of_media(self.db, 999))


if __name__ == "__main__":
    unittest.main()
