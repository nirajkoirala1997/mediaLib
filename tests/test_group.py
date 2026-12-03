"""grouping on synthetic data. Temp DB only, no files touched (uses the GeoNames data in geo/).

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest
from pathlib import Path

import legacy_config  # noqa: F401  (folder settings these tests use)
from datetime import datetime, timedelta

from photolib import db as pdb, group as G

GANGTOK, SHILLONG, SILIGURI = (27.33, 88.61), (25.57, 91.88), (26.71, 88.43)


def ms(s):
    return int(datetime.fromisoformat(s).timestamp() * 1000)


class Grouping(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.assertNotEqual(os.path.realpath(self.path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.path)
        self.n = 0
        # Home: Gangtok on 40 days over 8 months, in a hand-made folder (context only, never proposed).
        d0 = datetime(2023, 1, 5, 12)
        for k in range(40):
            self.add("Around_town/x", d0 + timedelta(days=k * 6), GANGTOK)

    def tearDown(self):
        self.db.close()
        for s in ("", "-wal", "-shm"):
            if os.path.exists(self.path + s):
                os.unlink(self.path + s)

    def add(self, folder, when, pos=None, h=None):
        self.n += 1
        when = when if isinstance(when, int) or when is None else int(when.timestamp() * 1000)
        with self.db:
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, taken_ms, lat, lon) VALUES (?,?,?,?,?,?,?)",
                            (self.n, f"Photos/{folder}/IMG_{self.n:05d}.jpg", h or f"h{self.n}", "image", when,
                             pos[0] if pos else None, pos[1] if pos else None))
        return self.n

    def events(self, stats_out=None):
        stats, events, trips = G.run(self.db)
        if stats_out is not None:
            stats_out.update(stats)
        return {e["items"][0]["id"]: e for e in events}, trips

    def where(self, mid):
        return self.db.execute("""SELECT p.path, p.place, i.reason FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
                                  WHERE i.media_id = ?""", (mid,)).fetchone()

    def test_home_day_merges_and_late_night_stays_with_evening(self):
        a = self.add("camera_dump/P", ms("2024-03-10T09:00"), GANGTOK)
        b = self.add("camera_dump/P", ms("2024-03-10T15:30"), GANGTOK)        # > 3 h later, same place
        c = self.add("camera_dump/P", ms("2024-03-11T01:30"), GANGTOK)        # before 04:00 -> still the 10th
        self.events()
        self.assertEqual(self.where(a)[0], "2024/2024-03-10 Gangtok")
        self.assertEqual(self.where(b)[0], self.where(a)[0])
        self.assertEqual(self.where(c)[0], self.where(a)[0])

    def test_place_change_splits_a_day(self):
        a = self.add("camera_dump/P", ms("2024-03-12T09:00"), GANGTOK)
        b = self.add("camera_dump/P", ms("2024-03-12T16:00"), SILIGURI)
        self.events()
        self.assertEqual(self.where(a)[0], "2024/2024-03-12 Gangtok")
        self.assertEqual(self.where(b)[0], "2024/2024-03-12 Siliguri")

    def test_borrowing_from_another_phone(self):
        self.add("iphone_backup/i", ms("2024-04-01T10:00"), SILIGURI)
        k = self.add("old phone/Camera", ms("2024-04-01T10:40"))                 # no GPS, 40 min later
        far = self.add("old phone/Camera", ms("2024-04-01T18:00"))               # no GPS, same day, 8 h later
        self.events()
        path, place, reason = self.where(k)
        self.assertEqual(place, "Siliguri")
        self.assertIn("borrowed from iphone_backup", reason)
        self.assertTrue(self.where(far)[2].startswith("same day"))

    def test_assumed_home_between_home_days(self):
        self.add("camera_dump/P", ms("2024-05-01T10:00"), GANGTOK)
        x = self.add("old phone/Camera", ms("2024-05-02T10:00"))                 # no evidence that day
        self.add("camera_dump/P", ms("2024-05-03T10:00"), GANGTOK)
        y = self.add("old phone/Camera", ms("2024-05-20T10:00"))                 # nothing near: unknown
        evs, _ = self.events()
        self.assertEqual(self.where(x)[1], "Gangtok")
        self.assertEqual(self.where(y)[0], "2024/2024-05-20")
        self.assertIsNone(self.where(y)[1])

    def test_trip_from_days_away(self):
        self.add("camera_dump/P", ms("2024-06-01T10:00"), GANGTOK)
        t1 = self.add("camera_dump/P", ms("2024-06-02T10:00"), SHILLONG)
        t2 = self.add("camera_dump/P", ms("2024-06-03T11:00"), SHILLONG)
        nog = self.add("old phone/Camera", ms("2024-06-03T20:00"))               # no GPS, on a trip day
        self.add("Travel/Shillong", ms("2024-06-04T10:00"), SHILLONG)                # trip seen only in a hand-made folder
        home = self.add("camera_dump/P", ms("2024-06-06T10:00"), GANGTOK)
        _, trips = self.events()
        self.assertEqual(len(trips), 1)
        self.assertEqual(self.where(t1)[0], "2024/2024-06 Shillong trip/2024-06-02 Shillong")
        self.assertTrue(self.where(t2)[0].startswith("2024/2024-06 Shillong trip/2024-06-03"))
        self.assertTrue(self.where(nog)[0].startswith("2024/2024-06 Shillong trip/"))
        self.assertEqual(self.where(home)[0], "2024/2024-06-06 Gangtok")
        hint = self.db.execute("SELECT info FROM proposal WHERE path LIKE '%2024-06-03%'").fetchone()[0]
        self.assertNotIn("Travel/Shillong", hint)                                     # next day: not a hint

    def test_handmade_hint(self):
        a = self.add("camera_dump/P", ms("2024-07-07T10:00"), SHILLONG)
        self.add("Travel/Shillong_trip", ms("2024-07-07T11:00"), SHILLONG)
        self.events()
        info = self.db.execute("SELECT p.info FROM proposal p JOIN proposal_item i ON i.proposal_id = p.id WHERE i.media_id = ?", (a,)).fetchone()[0]
        self.assertIn('"folder": "Travel/Shillong_trip"', info)

    def test_exclusions_and_duplicates(self):
        dup1 = self.add("camera_dump/Photos from 2026", ms("2024-08-08T10:00"), GANGTOK, h="same")
        dup2 = self.add("camera_dump/Photos from 2024", ms("2024-08-08T10:00"), GANGTOK, h="same")
        hm = self.add("old phone/Camera", ms("2024-08-08T11:00"), None, h="inhand")
        self.add("Wedding/x", ms("2024-08-08T11:00"), None, h="inhand")
        old = self.add("old phone/Camera", ms("1980-01-01T00:00"))
        s = {}
        self.events(s)
        self.assertIsNone(self.where(dup1))                         # one copy per hash: the first path
        self.assertIsNotNone(self.where(dup2))
        self.assertIsNone(self.where(hm))
        self.assertEqual(self.where(old)[0], "Undated")             # no usable date: organised/Undated
        self.assertEqual(s["skipped"], {"already in a hand-made folder": 1, "undated": 1})

    def test_file_name_dates(self):
        n = lambda x: datetime.fromtimestamp(G.name_time(x) / 1000)
        self.assertEqual(n("FB_IMG_1478399334290.jpg").date().isoformat(), "2016-11-06")
        self.assertEqual(n("Screenshot_2020-09-02-23-31-57-71.png"), datetime(2020, 9, 2, 23, 31, 57))
        self.assertEqual(n("IMG-20180824-WA0007.jpg"), datetime(2018, 8, 24, 12))
        self.assertEqual(n("VID20190103124253.mp4"), datetime(2019, 1, 3, 12, 42, 53))
        self.assertEqual(n("WIN_20150910_11_00_57_Pro.jpg"), datetime(2015, 9, 10, 11, 0, 57))
        for x in ("received_1801328090170674.jpeg", "IMG_5570.png", "69032633_560191111179740_6592039801606635520_n.jpg",
                  "IMG_20201399_250000.jpg"):
            self.assertIsNone(G.name_time(x), x)

    def test_export_date_loses_to_an_earlier_name_date(self):
        export = ms("2026-03-22T10:11:26")
        with self.db:
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, taken_ms, camera_make) VALUES "
                            "(901, 'Photos/camera_dump/P/IMG_20210131_140929.jpg', 'x1', 'image', ?, 'Xiaomi'),"
                            "(902, 'Photos/camera_dump/P/video_20210131_150000.mp4', 'x2', 'video', ?, NULL)",
                            (export, ms("2021-01-31T15:00:00")))
        self.events()
        self.assertTrue(self.where(901)[0].startswith("2021/2021-01-31"))         # camera photo, export date in EXIF
        self.assertIn("date from file name", self.where(901)[2])
        self.assertNotIn("date from file name", self.where(902)[2])               # same day: stored time kept

    def test_copy_date_pile_is_flagged(self):
        for k in range(G.COPY_PILE):
            self.add("camera_dump/P", ms(f"2026-03-22T10:{k:02d}:00"))         # no camera, no name date
        cam = self.add("camera_dump/P", ms("2026-03-22T11:00:00"), GANGTOK)
        with self.db:
            self.db.execute("UPDATE media SET camera_make='Apple' WHERE id=?", (cam,))
        self.events()
        self.assertIn("copy date", self.where(cam - 1)[2])
        self.assertNotIn("copy date", self.where(cam)[2])

    def test_run_twice_is_stable(self):
        for k in range(5):
            self.add("camera_dump/P", ms(f"2024-09-0{k + 1}T10:00"), GANGTOK if k % 2 else SILIGURI)
        G.run(self.db)
        a = self.db.execute("SELECT key, path FROM proposal ORDER BY key").fetchall()
        G.run(self.db)
        b = self.db.execute("SELECT key, path FROM proposal ORDER BY key").fetchall()
        self.assertEqual([tuple(r) for r in a], [tuple(r) for r in b])
        n, d = self.db.execute("SELECT count(*), count(DISTINCT path) FROM proposal").fetchone()
        self.assertEqual(n, d)


class WithoutGeoNames(unittest.TestCase):
    """setup's "geo": false (or downloads not finished): grouping still works, just without place names."""

    def test_no_place_names_and_no_crash(self):
        import numpy as np
        from unittest import mock
        from photolib import geo
        empty = tempfile.mkdtemp()
        with mock.patch.object(geo, "GEO", Path(empty)), mock.patch.object(geo, "_idx", None):
            self.assertFalse(geo.available())
            self.assertEqual(geo.name(27.7, 85.3), geo.NO_PLACE)
            # Two home bases (photos on 5 days a month for 8 months, at two places 300 km apart): labelled anyway.
            T, LA, LO = [], [], []
            for m in range(1, 9):
                for d in range(1, 6):
                    for la, lo in ((27.70, 85.30), (26.45, 87.27)):
                        T.append(datetime(2024, m, d, 12).timestamp() * 1000); LA.append(la); LO.append(lo)
            bases = G.home_bases(None, (np.array(T), np.array(LA), np.array(LO), None), labels={})
            self.assertEqual(sorted(b["label"] for b in bases), ["Base 2", "Home"])
        os.rmdir(empty)


if __name__ == "__main__":
    unittest.main()
