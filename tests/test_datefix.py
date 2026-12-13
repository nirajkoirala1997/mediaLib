"""Date correction (P3.1, D2): absolute dates and shifts, undo, Live Photo partners, and rescans that never put
the camera date back. Uses a temp DB only, never the real library.
"""
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from photolib import datefix, db as pdb, scan, xmp

H = 3_600_000
OLD_OK = datefix.LO_MS < 0
T0 = int(datetime(2024, 5, 24, 10, 0).timestamp() * 1000)


class DateFix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-datefix-")
        path = Path(self.tmp.name) / "l.db"
        self.assertNotEqual(os.path.realpath(path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(path)
        rows = [  # id, rel, hash, kind, taken, live partner
            (1, "Photos/organised/2024/2024-05-24 Pokhara/IMG_1.jpg", "a", "image", T0, None),
            (2, "Photos/Travel/IMG_1 copy.jpg", "a", "image", T0, None),          # same bytes elsewhere
            (3, "Photos/organised/2024/2024-05-24 Pokhara/IMG_3.HEIC", "b", "image", T0 + H, 4),
            (4, "Photos/organised/2024/2024-05-24 Pokhara/IMG_3.MOV", "c", "video", T0 + H, 3),
            (5, "Photos/Scans/old.jpg", "d", "image", None, None),                 # undated scan
        ]
        with self.db:
            self.db.executemany("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok, prev_ok)
                                   VALUES (?,?,?,?,'jpeg',?,1,1)""", [r[:5] for r in rows])
            self.db.executemany("UPDATE media SET live_pair_id=? WHERE id=?", [(r[5], r[0]) for r in rows if r[5]])

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def taken(self, mid):
        return self.db.execute("SELECT taken_ms FROM media WHERE id=?", (mid,)).fetchone()[0]

    def test_parse(self):
        self.assertEqual(datefix.parse_shift("+5h30m"), 5 * H + 30 * 60_000)
        self.assertEqual(datefix.parse_shift("-1d"), -24 * H)
        self.assertEqual(datefix.parse_shift("2h 15s"), 2 * H + 15_000)
        for bad in ("", "+", "5x", "+0h", None, "1y"):
            with self.assertRaises(datefix.DateFixError, msg=bad):
                datefix.parse_shift(bad)
        self.assertEqual(datefix.parse_date("2024-05-24T10:00"), T0)
        for bad in ("24/05/2024", "1850-01-01", 5):
            with self.assertRaises(datefix.DateFixError, msg=bad):
                datefix.parse_date(bad)

    def test_shift_moves_every_copy_and_the_live_partner_then_undo(self):
        r = datefix.fix(self.db, [1, 3], shift="+5h30m")
        self.assertEqual((r["changed"], r["undated"]), (3, 0))          # a, b and its video c
        d = 5 * H + 30 * 60_000
        self.assertEqual([self.taken(i) for i in (1, 2, 3, 4)], [T0 + d, T0 + d, T0 + H + d, T0 + H + d])
        u = datefix.undo(self.db)
        self.assertEqual((u["batch"], u["restored"]), (r["batch"], 3))
        self.assertEqual([self.taken(i) for i in (1, 2, 3, 4)], [T0, T0, T0 + H, T0 + H])
        self.assertIsNone(self.db.execute("SELECT 1 FROM date_fix").fetchone())

    @unittest.skipIf(OLD_OK is False, "no local time before 1970 here (Windows)")
    def test_old_print_before_1970(self):
        self.assertEqual(datefix.parse_date("1962-03-01"), int(datetime(1962, 3, 1).timestamp() * 1000))

    def test_absolute_date_dates_an_undated_scan_but_a_shift_cannot(self):
        self.assertEqual(datefix.fix(self.db, [5], shift="+1h")["undated"], 1)
        r = datefix.fix(self.db, [5], date="1992-03-01T12:00")
        self.assertEqual(r["changed"], 1)
        self.assertEqual(self.taken(5), datefix.parse_date("1992-03-01T12:00"))
        datefix.undo(self.db, r["batch"])
        self.assertIsNone(self.taken(5))

    def test_second_fix_undoes_back_to_the_first(self):
        b1 = datefix.fix(self.db, [1], shift="+1h")["batch"]
        b2 = datefix.fix(self.db, [1], shift="+1h")["batch"]
        self.assertEqual(self.db.execute("SELECT camera_ms FROM date_fix").fetchone()[0], T0)   # camera date kept
        datefix.undo(self.db, b2)
        self.assertEqual(self.taken(1), T0 + H)
        datefix.undo(self.db, b1)
        self.assertEqual(self.taken(1), T0)
        with self.assertRaises(datefix.DateFixError):
            datefix.undo(self.db)

    def test_undo_skips_content_changed_since(self):
        b1 = datefix.fix(self.db, [1], shift="+1h")["batch"]
        datefix.fix(self.db, [1], shift="+1h")
        self.assertEqual(datefix.undo(self.db, b1), {"batch": b1, "restored": 0, "skipped_changed": 1})
        self.assertEqual(self.taken(1), T0 + 2 * H)

    def test_unchanged_and_bad_input(self):
        self.assertEqual(datefix.fix(self.db, [1], date="2024-05-24T10:00")["unchanged"], 1)
        for kw in ({}, {"date": "2024-01-01", "shift": "+1h"}):
            with self.assertRaises(datefix.DateFixError):
                datefix.fix(self.db, [1], **kw)
        for ids in ([], "1", [1.5], None):
            with self.assertRaises(datefix.DateFixError):
                datefix.fix(self.db, ids, shift="+1h")

    def test_rescan_keeps_the_correction_and_updates_the_camera_date(self):
        datefix.fix(self.db, [1], date="2020-01-01T09:00")
        with self.db:
            self.db.execute("UPDATE media SET thumb_ok=0")
        camera = T0 - 60_000
        with mock.patch.object(scan, "_render", lambda job: (job[0], {"taken_ms": camera, "width": 10})):
            scan.derive(self.db, workers=1)
        fixed = datefix.parse_date("2020-01-01T09:00")
        self.assertEqual((self.taken(1), self.taken(2)), (fixed, fixed))
        self.assertEqual(self.taken(5), camera)                          # not corrected: the file's date
        self.assertEqual(self.db.execute("SELECT camera_ms FROM date_fix").fetchone()[0], camera)
        datefix.undo(self.db)
        self.assertEqual(self.taken(1), camera)                          # back to what the file says now

    def test_video_dates_leaves_corrected_videos(self):
        datefix.fix(self.db, [4], shift="+1d")
        with mock.patch.object(scan, "VOLUME", Path("/nonexistent")):
            r = scan.video_dates(self.db, apply=True, tags=lambda p: {})
        self.assertEqual(r["checked"], 0)

    def test_xmp_writes_the_corrected_date(self):
        datefix.fix(self.db, [2], date="2019-07-04T18:30")
        w = xmp.wanted(self.db)["Photos/Travel/IMG_1 copy.xmp"]
        self.assertEqual((w["date"], w["fixed"]), ("2019-07-04T18:30:00", True))
        old = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
               '<rdf:Description rdf:about="" xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" '
               'photoshop:DateCreated="2024-05-24T10:00:00"/></rdf:RDF></x:xmpmeta>').encode()
        new = xmp.merge(old, w)
        self.assertIn(b"2019-07-04T18:30:00", new)
        self.assertNotIn(b"2024-05-24T10:00:00", new)
        self.assertIsNone(xmp.merge(new, w))                             # written once
        self.assertIsNone(xmp.merge(old, {**w, "fixed": False}))         # not corrected: the sidecar's date stays


if __name__ == "__main__":
    unittest.main()
