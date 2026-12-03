"""Live Photos. Uses a temp DB only, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from photolib import db as pdb, scan, server


class LivePhotos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-live-")
        self.root = Path(self.tmp.name)
        self.vol = self.root / "vol"
        self.lib = self.vol / "Photos"
        (self.lib / "A").mkdir(parents=True)
        (self.lib / "B").mkdir(parents=True)
        self.db_path = self.root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)

        rows = [
            # UUID.heic + UUID_3.mov in A
            (1, "Photos/A/1234ABCD.heic", "h1", "image", "heic", 2000),
            (2, "Photos/A/1234ABCD_3.mov", "h2", "video", "mov", 2000),
            # Same-stem JPG + MOV in A (case-insensitive)
            (3, "Photos/A/IMG_0001.JPG", "h3", "image", "jpeg", 3000),
            (4, "Photos/A/img_0001.mov", "h4", "video", "mov", 3000),
            # Both HEIC and JPG + MOV -> prefer HEIC
            (5, "Photos/A/IMG_0002.heic", "h5", "image", "heic", 4000),
            (6, "Photos/A/IMG_0002.jpg", "h6", "image", "jpeg", 4000),
            (7, "Photos/A/IMG_0002.mov", "h7", "video", "mov", 4000),
            # Standalone MOV and same-stem MP4 (should NOT pair)
            (8, "Photos/A/CLIP.mov", "h8", "video", "mov", 5000),
            (9, "Photos/A/MOVIE.jpg", "h9", "image", "jpeg", 6000),
            (10, "Photos/A/MOVIE.mp4", "h10", "video", "mp4", 6000),
            # Different folders must NOT pair
            (11, "Photos/A/CROSS.heic", "h11", "image", "heic", 7000),
            (12, "Photos/B/CROSS_3.mov", "h12", "video", "mov", 7000),
            # Trashed file must NOT pair
            (13, "Photos/.photolib-trash/b1/A/TRASHED.heic", "h13", "image", "heic", 8000),
            (14, "Photos/A/TRASHED_3.mov", "h14", "video", "mov", 8000),
        ]
        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok) VALUES (?,?,?,?,?,?,1)",
                [(i, rel, f"{i:064x}", k, fmt, t) for i, rel, _, k, fmt, t in rows],
            )

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def _pairs(self):
        return {r[0]: r[1] for r in self.db.execute("SELECT id, live_pair_id FROM media WHERE live_pair_id IS NOT NULL")}

    def test_pairing_patterns_and_exclusions(self):
        with contextlib.redirect_stdout(io.StringIO()):
            n = scan.pair_live(self.db)
        self.assertEqual(n, 3)
        self.assertEqual(self._pairs(), {1: 2, 2: 1, 3: 4, 4: 3, 5: 7, 7: 5})

        # Trashing a partner clears the stale pair on re-run.
        with self.db:
            self.db.execute("UPDATE media SET rel_path='Photos/.photolib-trash/b2/A/1234ABCD_3.mov' WHERE id=2")
        with contextlib.redirect_stdout(io.StringIO()):
            n2 = scan.pair_live(self.db)
        self.assertEqual(n2, 2)
        self.assertEqual(self._pairs(), {3: 4, 4: 3, 5: 7, 7: 5})

    def test_server_collapses_paired_video_and_sets_live_flag(self):
        with contextlib.redirect_stdout(io.StringIO()):
            scan.pair_live(self.db)

        with (
            mock.patch.object(server, "db", return_value=self.db),
            mock.patch.object(server, "VOLUME", self.vol),
        ):
            tl = server.timeline()
            # Paired videos 2, 4, 7 are hidden; images 1, 3, 5 stay with l=1; standalone video 8 stays with l=0.
            by_id = {mid: (v, l) for mid, v, l in zip(tl["id"], tl["v"], tl["l"])}
            self.assertNotIn(2, by_id)
            self.assertNotIn(4, by_id)
            self.assertNotIn(7, by_id)
            self.assertEqual(by_id[1], (0, 1))
            self.assertEqual(by_id[3], (0, 1))
            self.assertEqual(by_id[5], (0, 1))
            self.assertEqual(by_id[8], (1, 0))
            self.assertEqual(by_id[9], (0, 0))
            self.assertEqual(by_id[10], (1, 0))
            self.assertEqual(by_id[12], (1, 0))
            self.assertEqual(by_id[14], (1, 0))

            fi = server.folder_items("Photos/A")
            self.assertNotIn(2, fi["id"])
            self.assertIn(1, fi["id"])
            self.assertEqual(fi["l"][fi["id"].index(1)], 1)

            flds = server.folders()
            self.assertEqual(flds["Photos/A"]["direct"], len(fi["id"]))

            it = server.item(1)
            self.assertEqual(it["live_pair_id"], 2)

    def test_trashing_one_half_without_repairing(self):
        # The Trash moves a file but leaves live_pair_id set; pair_live is not re-run.
        with contextlib.redirect_stdout(io.StringIO()):
            scan.pair_live(self.db)
        with self.db:
            # Still of pair 1<->2 trashed; video of pair 3<->4 trashed.
            self.db.execute("UPDATE media SET rel_path='Photos/.photolib-trash/b9/A/1234ABCD.heic' WHERE id=1")
            self.db.execute("UPDATE media SET rel_path='Photos/.photolib-trash/b9/A/img_0001.mov' WHERE id=4")
        self.assertEqual(self._pairs()[2], 1)   # stale pair still stored

        with (
            mock.patch.object(server, "db", return_value=self.db),
            mock.patch.object(server, "VOLUME", self.vol),
        ):
            tl = server.timeline()
            by_id = {mid: (v, l) for mid, v, l in zip(tl["id"], tl["v"], tl["l"])}
            self.assertNotIn(1, by_id)
            self.assertEqual(by_id[2], (1, 0))       # orphaned video is visible again
            self.assertEqual(by_id[3], (0, 0))       # still loses its Live badge
            self.assertNotIn(7, by_id)               # untouched pair stays collapsed
            self.assertEqual(by_id[5], (0, 1))

            fi = server.folder_items("Photos/A")
            self.assertIn(2, fi["id"])
            self.assertEqual(fi["l"][fi["id"].index(3)], 0)
            self.assertEqual(server.folders()["Photos/A"]["direct"], len(fi["id"]))

            self.assertIsNone(server.item(3)["live_pair_id"])
            self.assertEqual(server.item(5)["live_pair_id"], 7)

        # Restoring the still collapses the pair again.
        with self.db:
            self.db.execute("UPDATE media SET rel_path='Photos/A/1234ABCD.heic' WHERE id=1")
        with mock.patch.object(server, "db", return_value=self.db):
            self.assertNotIn(2, server.timeline()["id"])

    def test_review_live_flag_ignores_trashed_partner(self):
        from photolib import review
        with contextlib.redirect_stdout(io.StringIO()):
            scan.pair_live(self.db)
        with self.db:
            self.db.execute("INSERT INTO proposal(id, key, kind, path, status, created) VALUES (1, 'event:x', 'event', '2024/x', 'proposed', 0)")
            self.db.executemany("INSERT INTO proposal_item(proposal_id, media_id, status) VALUES (1, ?, 'proposed')",
                                [(1,), (2,), (3,), (5,), (7,)])
            self.db.execute("UPDATE media SET rel_path='Photos/.photolib-trash/b9/A/img_0001.mov' WHERE id=4")
        out = review.items(self.db)
        flags = dict(zip(out["id"], out["l"]))
        self.assertEqual(flags, {1: 1, 3: 0, 5: 1})      # paired videos 2 and 7 are hidden

        # Trashing the still brings the orphaned video back in review.items too.
        with self.db:
            self.db.execute("UPDATE media SET rel_path='Photos/.photolib-trash/b9/A/1234ABCD.heic' WHERE id=1")
        out2 = review.items(self.db)
        flags2 = dict(zip(out2["id"], out2["l"]))
        self.assertEqual(flags2, {2: 0, 3: 0, 5: 1})

    def test_ui_has_live_badge(self):
        js = (server.WEB / "photos.js").read_text()
        css = (server.WEB / "photos.css").read_text()
        html = (server.WEB / "index.html").read_text()
        self.assertIn('el("span", "live", "Live")', js)
        self.assertIn(".tile.live .live", css)
        self.assertIn('data-act="live"', html)


if __name__ == "__main__":
    unittest.main()
