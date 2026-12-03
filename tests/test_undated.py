"""Undated files date proposals. Uses a temp DB only, never touches files or the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest

import legacy_config  # noqa: F401  (folder settings these tests use)
from datetime import datetime
from pathlib import Path

from photolib import db as pdb, group as G, undated as U


def ms(s):
    return int(datetime.fromisoformat(s).timestamp() * 1000)


class Undated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-undated-")
        self.db_path = Path(self.tmp.name) / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)
        self.n = 0

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def add(self, rel, when=None, cam=None, h=None):
        self.n += 1
        with self.db:
            self.db.execute(
                "INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, camera_make) VALUES (?,?,?,?,?,?,?)",
                (self.n, f"Photos/{rel}", h or f"{self.n:064x}", "image", "jpeg", when, cam),
            )
        return self.n

    def prop(self, mid):
        return self.db.execute("SELECT * FROM date_proposal WHERE media_id=?", (mid,)).fetchone()

    def test_filename_neighbours_folder_and_truly_undated(self):
        # 1. Filename date-only
        fn = self.add("camera_dump/Misc/Photo 2019-07-14.jpg")
        # 2. Natural-sorted neighbours on same day: IMG_9, IMG_10 (undated), IMG_11
        self.add("old phone/Cam/IMG_9.jpg", ms("2022-04-05T10:00:00"), cam="Apple")
        nb = self.add("old phone/Cam/IMG_10.jpg")
        self.add("old phone/Cam/IMG_11.jpg", ms("2022-04-05T10:20:00"), cam="Apple")
        # 3. Adjacent sequence neighbour (only one side) in a multi-year folder
        self.add("camera_dump/Old/DSC_0001.jpg", ms("2015-01-01T09:00:00"), cam="Nikon")
        self.add("camera_dump/Old/DSC_0100.jpg", ms("2020-08-08T12:00:00"), cam="Nikon")
        adj = self.add("camera_dump/Old/DSC_0101.jpg")
        # 4. Folder name date (ignoring generic Photos from 2026)
        fld = self.add("camera_dump/2021-05-12 Goa/scan.jpg")
        # 5. Truly undated in generic export folder
        truly = self.add("camera_dump/Photos from 2026/random.jpg")
        # 6. Hand-made folder and trashed file are ignored
        hm = self.add("Travel/Goa/undated_in_handmade.jpg")
        tr = self.add(".photolib-trash/b1/camera_dump/Misc/trashed.jpg")

        res = U.propose(self.db)
        self.assertEqual(res["undated"], 5)
        self.assertEqual(res["dated"], 4)

        p_fn = self.prop(fn)
        self.assertEqual(p_fn["source"], "filename")
        self.assertEqual(datetime.fromtimestamp(p_fn["proposed_ms"] / 1000).date().isoformat(), "2019-07-14")

        p_nb = self.prop(nb)
        self.assertEqual(p_nb["source"], "neighbours")
        self.assertEqual(p_nb["confidence"], "high")
        self.assertEqual(p_nb["proposed_ms"], ms("2022-04-05T10:10:00"))

        p_adj = self.prop(adj)
        self.assertEqual(p_adj["source"], "neighbours")
        self.assertEqual(p_adj["proposed_ms"], ms("2020-08-08T12:00:00"))

        p_fld = self.prop(fld)
        self.assertEqual(p_fld["source"], "folder")
        self.assertEqual(datetime.fromtimestamp(p_fld["proposed_ms"] / 1000).date().isoformat(), "2021-05-12")

        p_tr = self.prop(truly)
        self.assertEqual(p_tr["source"], "undated")
        self.assertIsNone(p_tr["proposed_ms"])

        self.assertIsNone(self.prop(hm))
        self.assertIsNone(self.prop(tr))

        # media.taken_ms must stay untouched.
        for mid in (fn, nb, adj, fld, truly):
            self.assertIsNone(self.db.execute("SELECT taken_ms FROM media WHERE id=?", (mid,)).fetchone()[0])

    def test_copy_date_pile_not_used_as_neighbour_anchor(self):
        for k in range(G.COPY_PILE):
            self.add(f"camera_dump/Export/IMG_{k:03d}.jpg", ms("2026-03-22T10:00:00"))
        target = self.add("camera_dump/Export/IMG_005_undated.jpg")
        U.propose(self.db)
        p = self.prop(target)
        self.assertEqual(p["source"], "undated")
        self.assertIsNone(p["proposed_ms"])

    def test_accept_and_same_day_as_photo_survive_rerun_and_feed_grouping(self):
        ref = self.add("camera_dump/A/ref.jpg", ms("2023-11-11T15:00:00"), cam="Apple")
        u1 = self.add("camera_dump/B/unknown_1.jpg")
        u2 = self.add("camera_dump/C/Photo 2023-11-12.jpg")

        U.propose(self.db)
        U.accept(self.db, u2)
        U.set_date(self.db, u1, ref_media_id=ref)

        # Re-run propose(): accepted / user rows must not be overwritten.
        U.propose(self.db)
        p1, p2 = self.prop(u1), self.prop(u2)
        self.assertEqual((p1["source"], p1["status"], p1["proposed_ms"]), ("user", "accepted", ms("2023-11-11T15:00:00")))
        self.assertEqual((p2["source"], p2["status"]), ("filename", "accepted"))
        self.assertIsNone(self.db.execute("SELECT taken_ms FROM media WHERE id=?", (u1,)).fetchone()[0])

        # Grouping picks up accepted proposals without mutating media.taken_ms.
        stats, _, _ = G.run(self.db)
        self.assertEqual(stats["skipped"].get("undated", 0), 0)
        row = self.db.execute(
            "SELECT p.path FROM proposal_item i JOIN proposal p ON p.id=i.proposal_id WHERE i.media_id=?", (u1,)
        ).fetchone()
        self.assertEqual(row[0], "2023/2023-11-11")

    def test_google_year_overrules_neighbours(self):
        # A neighbour in the 2019 export folder carries a 2022 date: that guess doesn't fit the folder.
        self.add("camera_dump/Photos from 2019/MOVIE-1.mp4", ms("2022-01-15T10:00:00"), cam="Apple")
        bad = self.add("camera_dump/Photos from 2019/MOVIE-2.mp4")
        # A neighbour that fits the folder year is kept.
        self.add("camera_dump/Photos from 2021/MOVIE-3.mp4", ms("2021-12-29T09:10:00"), cam="Apple")
        good = self.add("camera_dump/Photos from 2021/MOVIE-4.mp4")
        # A date in the file name always wins, even against the folder year.
        named = self.add("camera_dump/Photos from 2015/Scan 2014-12-31.jpg")
        none = self.add("camera_dump/Photos from 2015/Photo0562_display.jpg")
        U.propose(self.db)
        p = self.prop(bad)
        self.assertEqual((p["source"], p["proposed_ms"]), ("undated", None))
        self.assertIn("Google filed it under 2019", p["reason"])
        self.assertIn("2022-01-15", p["reason"])
        self.assertEqual(self.prop(good)["proposed_ms"], ms("2021-12-29T09:10:00"))
        self.assertEqual(self.prop(named)["source"], "filename")
        self.assertIn("Google filed it under 2015", self.prop(none)["reason"])
        self.assertEqual(U.google_year("Photos/camera_dump/Photos from 2019/x.mp4"), 2019)
        self.assertIsNone(U.google_year("Photos/camera_dump/Photos from 2019/sub/x.mp4"))

    def test_pixel_names_with_milliseconds(self):
        self.assertEqual(G.name_time("PXL_20240120_100803361.TS.mp4"), ms("2024-01-20T10:08:03"))
        self.assertEqual(G.name_time("PXL_20240120_100803.jpg"), ms("2024-01-20T10:08:03"))
        self.assertIsNone(G.name_time("IMG_20240120_1008033611.jpg"))          # 10 digits after: not a time

    def test_review_list_edit_and_undated_folder(self):
        self.add("old phone/Cam/IMG_9.jpg", ms("2022-04-05T10:00:00"), cam="Apple")
        nb = self.add("old phone/Cam/IMG_10.jpg")
        self.add("old phone/Cam/IMG_11.jpg", ms("2022-04-05T10:20:00"), cam="Apple")
        none = self.add("camera_dump/Photos from 2015/Photo0562_display.jpg")
        G.run(self.db)                                                      # refreshes proposals itself
        where = lambda mid: self.db.execute(
            "SELECT p.path FROM proposal_item i JOIN proposal p ON p.id=i.proposal_id WHERE i.media_id=?", (mid,)).fetchone()[0]
        self.assertEqual(where(nb), "Undated")                              # proposed, not yet accepted
        self.assertEqual(where(none), "Undated")
        L = U.listing(self.db)
        self.assertEqual(L["id"], [nb, none])                               # proposed first, then no date
        self.assertEqual(L["s"], [0, 1])
        self.assertEqual(L["gy"], [None, 2015])
        self.assertEqual(L["t"][0], ms("2022-04-05T10:10:00") // 1000)
        self.assertEqual(len({len(L[k]) for k in ("id", "h", "t", "v", "d", "ok", "s", "name", "from", "why", "src", "gy", "p")}), 1)

        with self.assertRaises(ValueError):
            U.edit(self.db, "accept", [none])                               # nothing proposed to accept
        self.assertEqual(U.edit(self.db, "accept", [nb, none]), 1)          # the one with a date
        for bad in ("2015-13-01", "15-01-01", "1980-01-01", "2999-01-01", None):
            with self.assertRaises(ValueError):
                U.edit(self.db, "set", [none], day=bad)
        with self.assertRaises(ValueError):
            U.edit(self.db, "set", [1], day="2015-06-01")                   # a dated file: not for this screen
        with self.assertRaises(ValueError):
            U.edit(self.db, "nope", [none])
        self.assertEqual(U.edit(self.db, "set", [none], day="2015-06-01"), 1)
        G.run(self.db)
        self.assertEqual(where(nb), "2022/2022-04-05")
        self.assertEqual(where(none), "2015/2015-06-01")
        self.assertEqual(U.listing(self.db)["s"], [2, 2])
        self.assertIsNone(self.db.execute("SELECT taken_ms FROM media WHERE id=?", (none,)).fetchone()[0])

        self.assertEqual(U.edit(self.db, "reset", [nb, none]), 2)
        G.run(self.db)
        self.assertEqual((where(nb), where(none)), ("Undated", "Undated"))
        self.assertEqual(U.listing(self.db)["s"], [0, 1])                   # the proposal is back
        with self.assertRaises(ValueError):
            U.edit(self.db, "reset", [nb])                                  # nothing accepted to clear


if __name__ == "__main__":
    unittest.main()
