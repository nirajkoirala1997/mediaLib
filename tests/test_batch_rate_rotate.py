"""Batch favourite / star rating / rotate (P1.2). Temp DB and temp volume only, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import legacy_config  # noqa: F401  (folder settings these tests use)
from PIL import Image

from photolib import db as pdb, media, server


class BatchRateRotate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-batch-")
        root = Path(self.tmp.name)
        self.vol = root / "vol"
        (self.vol / "Photos/A").mkdir(parents=True)
        self.db_path = root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)
        rows = []
        for i in range(30):                                  # 25 photos (+1 duplicate of #0) and 4 videos
            if i >= 26:
                rows.append((i + 1, f"Photos/A/V{i}.mov", "v%063d" % i, "video", "mov", 1, 1))
                continue
            p = self.vol / f"Photos/A/P{i}.jpg"
            Image.new("RGB", (40 + i, 20), (i * 9, 50, 90)).save(p, "JPEG")
            rows.append((i + 1, f"Photos/A/P{i}.jpg", media.sha256(p), "image", "jpeg", 40 + i, 20))
        rows.append((100, "Photos/A/P0_dup.jpg", rows[0][2], "image", "jpeg", 40, 20))
        with self.db:
            self.db.executemany("INSERT INTO media(id, rel_path, content_hash, kind, format, width, height, "
                                "thumb_ok, prev_ok) VALUES (?,?,?,?,?,?,?,1,1)", rows)
        self.ids = list(range(1, 31))
        self.cache = mock.patch.object(media, "CACHE", root / "cache", create=True)
        self.cache.start()

    def tearDown(self):
        self.cache.stop()
        self.db.close()
        self.tmp.cleanup()

    def test_rate_many_one_call_follows_duplicates(self):
        r = server.rate_many(self.db, self.ids + [999], favourite=True, rating=4)
        self.assertEqual((r["updated"], r["missing"]), (30, 1))
        n = self.db.execute("SELECT count(*) FROM media WHERE favourite = 1 AND rating = 4").fetchone()[0]
        self.assertEqual(n, 31)                              # the duplicate of #1 too
        server.rate_many(self.db, self.ids, favourite=False)  # undo by repeating
        self.assertEqual(self.db.execute("SELECT count(*) FROM media WHERE favourite = 1").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM media WHERE rating = 4").fetchone()[0], 31)

    def test_rate_many_validation(self):
        for bad in ([], "1", [True], [1.5]):
            with self.assertRaises(ValueError):
                server.rate_many(self.db, bad, favourite=True)
        with self.assertRaises(ValueError):
            server.rate_many(self.db, [1], rating=6)
        with self.assertRaises(ValueError):
            server.rate_many(self.db, [1])
        with self.assertRaises(ValueError):
            server.rate_many(self.db, list(range(server.RATE_MAX + 1)), favourite=True)

    def test_rotate_many_skips_videos_and_rotates_each_content_once(self):
        with mock.patch.object(server, "VOLUME", self.vol):
            r = server.rotate_many(self.db, self.ids + [100], delta=90)
        self.assertEqual((len(r["items"]), r["skipped_videos"], r["failed"]), (26, 4, []))
        rots = dict(self.db.execute("SELECT id, rotation FROM media WHERE kind = 'image'").fetchall())
        self.assertTrue(all(v == 90 for v in rots.values()), rots)     # #1 and its duplicate once, not twice
        self.assertEqual(self.db.execute("SELECT width FROM media WHERE id = 1").fetchone()[0], 20)

    def test_rotate_many_cap_and_bad_delta(self):
        with self.assertRaises(ValueError):
            server.rotate_many(self.db, list(range(1, server.ROTATE_MAX + 2)))
        with self.assertRaises(ValueError):
            server.rotate_many(self.db, [1], delta=45)


if __name__ == "__main__":
    unittest.main()
