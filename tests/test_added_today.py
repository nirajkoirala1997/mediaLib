""""Added today": the index time (media.added_ms), /api/recent and the folder stamp behind the minute check.

Runs on a throwaway sandbox volume, never the real library.
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

import legacy_config

REAL_APP = Path(__file__).resolve().parents[1]
SB = None
P = None
_saved = None


def _jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-added-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    _jpeg(SB / "Photos/Travel/Goa/IMG_0100.jpg", 2)
    _jpeg(SB / "Photos/Travel/Goa/IMG_0101.jpg", 3)

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.scan, photolib.server
    P = photolib
    con = P.db.connect()
    try:
        _ingest(con)
    finally:
        con.close()


def tearDownModule():
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


def _ingest(con):
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(con, "Photos", workers=1)


class AddedTodayTests(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()

    def tearDown(self):
        self.db.close()

    def added(self, rel):
        return self.db.execute("SELECT added_ms FROM media WHERE rel_path = ?", (rel,)).fetchone()[0]

    def test_first_scan_is_not_added_today(self):
        """A library's first scan finds everything at once: none of it is new."""
        self.assertIsNone(self.added("Photos/Travel/Goa/IMG_0100.jpg"))
        self.assertNotIn(self.db.execute("SELECT id FROM media WHERE rel_path = 'Photos/Travel/Goa/IMG_0100.jpg'")
                         .fetchone()[0], P.server.added_today()["id"])

    def test_recent_means_last_48_hours(self):
        ids = [r[0] for r in self.db.execute("SELECT id FROM media WHERE rel_path LIKE 'Photos/Travel/Goa/%' ORDER BY rel_path")]
        self.assertEqual(len(ids), 2)
        now = int(time.time() * 1000)
        old = {i: self.db.execute("SELECT added_ms FROM media WHERE id=?", (i,)).fetchone()[0] for i in ids}
        try:
            with self.db:
                self.db.execute("UPDATE media SET added_ms=? WHERE id=?", (now - 30 * 3600_000, ids[0]))
                self.db.execute("UPDATE media SET added_ms=? WHERE id=?", (now - 50 * 3600_000, ids[1]))
            out = P.server.added_today()["id"]
            self.assertIn(ids[0], out)                  # yesterday's arrivals stay
            self.assertNotIn(ids[1], out)               # older than 48 hours: gone
        finally:
            with self.db:
                for i, v in old.items():
                    self.db.execute("UPDATE media SET added_ms=? WHERE id=?", (v, i))

    def test_new_file_is_added_today_and_keeps_its_time(self):
        f = SB / "Photos/New/IMG_0200.jpg"
        _jpeg(f, 11)
        before = int(time.time() * 1000)
        _ingest(self.db)
        t = self.added("Photos/New/IMG_0200.jpg")
        self.assertGreaterEqual(t, before)
        mid = self.db.execute("SELECT id FROM media WHERE rel_path = 'Photos/New/IMG_0200.jpg'").fetchone()[0]
        out = P.server.added_today()
        self.assertIn(mid, out["id"])
        self.assertEqual(out["day"], time.strftime("%Y-%m-%d"))

        _jpeg(f, 12)                                # edited and re-saved: still the same "added" moment
        os.utime(f, (time.time() + 10, time.time() + 10))
        _ingest(self.db)
        self.assertEqual(self.added("Photos/New/IMG_0200.jpg"), t)

        dst = SB / "Photos/Moved/IMG_0200.jpg"     # moved in Finder: a new row, the same content, the same time
        dst.parent.mkdir(parents=True, exist_ok=True)
        f.rename(dst)
        _ingest(self.db)
        self.assertEqual(self.added("Photos/Moved/IMG_0200.jpg"), t)

    def test_copy_of_an_old_photo_is_not_new(self):
        src = SB / "Photos/Travel/Goa/IMG_0101.jpg"
        dst = SB / "Photos/Copies/IMG_0101.jpg"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        _ingest(self.db)
        self.assertIsNone(self.added("Photos/Copies/IMG_0101.jpg"))

    def test_stamp_changes_only_when_a_folder_does(self):
        a = P.server.folder_stamp()
        self.assertEqual(a, P.server.folder_stamp())
        time.sleep(0.02)
        _jpeg(SB / "Photos/Travel/Goa/IMG_0300.jpg", 21)
        self.assertNotEqual(a, P.server.folder_stamp())

    def test_phones_may_read_it(self):
        self.assertTrue(P.server.PHONE_GET.match("/api/recent"))


if __name__ == "__main__":
    unittest.main()
