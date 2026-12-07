"""Face quality: the geometry on 68 points, the resumable index and the photo score.
Temp DB, synthetic points and a fake model only; never the real library or the real models."""
import math
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from photolib import db as pdb, face_quality as Q, faces


def face(yaw=0.0, pitch=0.0, roll=0.0, eye_gap=9.0, mouth=45.0):
    """68 points of a simple face looking at the camera (x right, y down, z depth), then turned."""
    p = np.zeros((68, 3))
    for i0, cx in ((36, -30.0), (42, 30.0)):                # each eye: corner, 2 upper, corner, 2 lower
        p[i0:i0 + 6] = [[cx - 10, 0, 0], [cx - 4, -eye_gap / 2, 0], [cx + 4, -eye_gap / 2, 0],
                        [cx + 10, 0, 0], [cx + 4, eye_gap / 2, 0], [cx - 4, eye_gap / 2, 0]]
    p[27] = [0, -5, 0]
    lean = math.tan(math.radians(Q.PITCH_LEVEL))
    p[8] = [0, 85, 90 * lean]                               # the chin: as far back as a level face reads
    p[48], p[54] = [-mouth / 2, 50, 0], [mouth / 2, 50, 0]
    y, x, z = (math.radians(a) for a in (yaw, pitch, roll))
    Ry = np.array([[math.cos(y), 0, -math.sin(y)], [0, 1, 0], [math.sin(y), 0, math.cos(y)]])
    Rx = np.array([[1, 0, 0], [0, math.cos(x), -math.sin(x)], [0, math.sin(x), math.cos(x)]])
    Rz = np.array([[math.cos(z), -math.sin(z), 0], [math.sin(z), math.cos(z), 0], [0, 0, 1]])
    return p @ (Rz @ Ry @ Rx).T


def eyes106(height=0.25, right=None):
    """106 points with two eyes drawn as 10-point outlines, 40 px wide; height is a share of the width."""
    q = np.zeros((106, 2))
    for i0, cx, hh in ((33, -30, height), (87, 30, height if right is None else right)):
        t = np.linspace(0, 2 * math.pi, 10, endpoint=False)
        q[i0:i0 + 10] = np.stack([cx + 20 * np.cos(t), 20 * hh * np.sin(t)], 1)
    return q


class Geometry(unittest.TestCase):
    def test_level_face_is_straight_on(self):
        y, p, r = Q.pose(face())
        self.assertAlmostEqual(y, 0, places=6)
        self.assertAlmostEqual(p, 0, places=6)
        self.assertAlmostEqual(r, 0, places=6)

    def test_turned_tilted_leaning(self):
        self.assertAlmostEqual(abs(Q.pose(face(yaw=40))[0]), 40, delta=1)
        self.assertAlmostEqual(abs(Q.pose(face(roll=20))[2]), 20, delta=1)
        self.assertGreater(abs(Q.pose(face(pitch=30))[1]), 25)

    def test_eyes_closed_read_low(self):
        self.assertAlmostEqual(Q.eyes_open(eyes106()), 0.25, delta=0.02)
        self.assertLess(Q.eyes_open(eyes106(height=0.05)), 0.07)
        self.assertLess(Q.eyes_open(eyes106(right=0.05)), 0.07)        # one shut eye is enough
        turned = eyes106()
        turned[33:43] = turned[33:43] @ np.array([[0.8, 0.6], [-0.6, 0.8]])      # a leaning head: same answer
        self.assertAlmostEqual(Q.eyes_open(turned), 0.25, delta=0.02)

    def test_a_laugh_excuses_narrow_eyes(self):
        base = {"yaw": 0, "pitch": 0, "sharp": 1000, "eyes": 0.12}
        self.assertLess(Q.face_score({**base, "smile": 0.55}, 0.2), 0.5)
        self.assertGreater(Q.face_score({**base, "smile": 0.72}, 0.2), 0.8)

    def test_smile_is_a_wider_mouth(self):
        self.assertGreater(Q.smile(face(mouth=58)), Q.smile(face(mouth=42)))

    def test_blur_is_less_sharp(self):
        rng = np.random.default_rng(1)
        im = Image.fromarray(rng.integers(0, 255, (200, 200, 3), dtype=np.uint8))
        box = (20, 20, 180, 180)
        self.assertGreater(Q.sharpness(im, box), 5 * Q.sharpness(im.filter(ImageFilter.GaussianBlur(4)), box))
        self.assertEqual(Q.sharpness(im, (0, 0, 3, 3)), 0.0)                # too small to say


class FakeLandmarks:
    """Points for the face drawn at a box: turned when the photo is grey (to tell photos apart)."""
    def __call__(self, im, box):
        turned = im.getpixel((0, 0))[0] < 100
        p = face(yaw=60 if turned else 0)
        x1, y1, x2, y2 = box
        return p * ((x2 - x1) / 100) + [(x1 + x2) / 2, (y1 + y2) / 2, 0], eyes106()


class Stored(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-fq-")
        self.dir = Path(self.tmp.name)
        self.assertNotEqual(os.path.realpath(self.dir / "l.db"), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.dir / "l.db")
        rng = np.random.default_rng(2)
        with self.db:
            for i, shade in ((1, 200), (2, 50), (3, 200)):
                self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, prev_ok) VALUES (?,?,?, 'image', 1)",
                                (i, f"Photos/d/{i}.jpg", f"{i:064x}"))
                a = rng.integers(0, 255, (600, 800, 3), dtype=np.uint8)
                a[0, 0] = shade
                Image.fromarray(a).save(self.dir / f"{i}.png")
            # photo 1: one face to the camera; 2: one turned away; 3: a good face and a passer-by
            for fid, mid, x, w in ((1, 1, 0.3, 0.2), (2, 2, 0.3, 0.2), (3, 3, 0.1, 0.2), (4, 3, 0.7, 0.03)):
                self.db.execute("INSERT INTO face(id, media_id, x, y, w, h, source) VALUES (?,?,?,?,?,?, 'ours')",
                                (fid, mid, x, 0.3, w, w * 4 / 3))
        self.preview = lambda h: self.dir / f"{int(h, 16)}.png"

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def run_index(self, **kw):
        return Q.index(self.db, preview=self.preview, progress=lambda *a: None, landmarks=FakeLandmarks(), **kw)

    def test_index_is_resumable(self):
        self.assertEqual(self.run_index(limit=1)["photos"], 1)
        self.assertEqual(self.run_index()["photos"], 2)
        self.assertEqual(self.run_index()["photos"], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM face_quality").fetchone()[0], 4)

    def test_unreadable_preview_is_not_retried(self):
        os.remove(self.dir / "1.png")
        self.assertEqual(self.run_index()["failed"], 1)
        self.assertIsNone(self.db.execute("SELECT yaw FROM face_quality WHERE face_id = 1").fetchone()[0])
        self.assertEqual(self.run_index()["photos"], 0)

    def test_facing_beats_turned_away_and_passers_by_dont_count(self):
        self.run_index()
        s = Q.scores(self.db)
        self.assertGreater(s[1][0], s[2][0])
        self.assertEqual(s[3][1]["faces"], 1)                                # the 3% face is a passer-by
        self.assertAlmostEqual(s[3][0], s[1][0], delta=0.05)

    def test_blurred_or_cut_off_background_faces_dont_count(self):
        with self.db:                                       # photo 1 gets two people behind: one cut off, one blurred
            self.db.execute("INSERT INTO face(id, media_id, x, y, w, h, source) VALUES (5, 1, 0.85, 0.7, 0.15, 0.3, 'ours')")
            self.db.execute("INSERT INTO face(id, media_id, x, y, w, h, source) VALUES (6, 1, 0.6, 0.1, 0.15, 0.2, 'ours')")
        self.run_index()
        with self.db:
            self.db.execute("UPDATE face_quality SET yaw = 60, sharp = sharp / 10 WHERE face_id = 6")
            self.db.execute("UPDATE face_quality SET yaw = 60 WHERE face_id = 5")
        self.assertEqual(Q.scores(self.db)[1][1]["faces"], 1)

    def test_the_weakest_face_decides(self):
        with self.db:                                       # photo 1 gets a second, equal-sized face that is turned away
            self.db.execute("INSERT INTO face(id, media_id, x, y, w, h, source) VALUES (5, 1, 0.6, 0.3, 0.2, 0.27, 'ours')")
        self.run_index()
        with self.db:
            self.db.execute("UPDATE face_quality SET yaw = 70 WHERE face_id = 5")
        s = Q.scores(self.db)
        self.assertLess(s[1][0], 0.5 * Q.scores(self.db)[3][0] + 0.2)
        self.assertLess(s[1][1]["weakest"], 0.05)

    def test_a_favourite_outranks_the_maths(self):
        self.run_index()
        with self.db:
            self.db.execute("UPDATE media SET favourite = 1 WHERE id = 2")
        s = Q.scores(self.db)
        self.assertGreater(s[2][0], s[1][0])

    def test_unsure_detections_are_not_faces(self):
        with self.db:                                       # a "face" the detector doubted next to the good one
            self.db.execute("INSERT INTO face(id, media_id, x, y, w, h, source, score) VALUES (5, 1, 0.6, 0.3, 0.2, 0.27, 'ours', 0.55)")
            self.db.execute("UPDATE face SET score = 0.55 WHERE id = 2")
        self.run_index()
        with self.db:
            self.db.execute("UPDATE face_quality SET yaw = 70 WHERE face_id = 5")
        s = Q.scores(self.db)
        self.assertEqual(s[1][1]["faces"], 1)
        self.assertNotIn(2, s)                                                # nothing sure left

    def test_ties_are_broken_by_the_finer_points(self):
        self.run_index()
        with self.db:                                       # photos 1 and 3 both pass; 3's face fills more of the frame
            self.db.execute("UPDATE face SET w = 0.3, h = 0.4 WHERE id = 3")
        s = Q.scores(self.db)
        self.assertGreater(s[3][0], s[1][0])
        self.assertLess(abs(s[3][0] - s[1][0]), 0.15)

    def test_best_is_one_per_moment(self):
        self.run_index()
        with self.db:
            self.db.execute("UPDATE media SET taken_ms = 1000000 WHERE id = 1")
            self.db.execute("UPDATE media SET taken_ms = 1030000 WHERE id = 3")     # 30 s later: same moment
            self.db.execute("UPDATE media SET taken_ms = 9000000 WHERE id = 2")
        self.assertEqual(len(Q.best(self.db, gap_s=120)), 2)
        self.assertEqual(len(Q.best(self.db, gap_s=10)), 3)
        with self.db:                                       # a burst is one moment however far apart
            self.db.execute("INSERT INTO near_dupe_group(id, kind, created_at) VALUES (1, 'image', 0)")
            for h in (1, 2):
                self.db.execute("INSERT INTO near_dupe_item(content_hash, group_id) VALUES (?, 1)", (f"{h:064x}",))
        self.assertEqual(len(Q.best(self.db, gap_s=10)), 2)
        self.assertEqual(Q.best(self.db, since_ms=5000000), [2])

    def test_best_shares_out_people(self):
        self.run_index()
        with self.db:
            self.db.execute("INSERT INTO person(id, name) VALUES (1, 'Mira')")
            self.db.execute("UPDATE face SET person_id = 1 WHERE id IN (1, 3)")
        self.assertEqual(len(Q.best(self.db, gap_s=0)), 3)
        picked = Q.best(self.db, gap_s=0, per_person=1)
        self.assertEqual(len(picked), 2)
        self.assertIn(2, picked)

    def test_best_shares_out_people_nobody_has_named(self):
        self.run_index()
        v = np.zeros((4, 512), np.float16)
        v[0, 0] = v[2, 0] = 1                               # faces 1 and 3 alike, 2 and 4 someone else each
        v[1, 1] = v[3, 2] = 1
        (self.dir / "v").mkdir()
        np.save(self.dir / "v" / "faces.f16.npy", v)
        with self.db:
            for fid in range(1, 5):
                self.db.execute("UPDATE face SET vec_row = ? WHERE id = ?", (fid - 1, fid))
        picked = Q.best(self.db, gap_s=0, per_person=1, vec_dir=self.dir / "v")
        self.assertEqual(len(picked), 2)
        self.assertIn(2, picked)

    def test_face_grouping_is_cached_until_faces_change(self):
        v = np.zeros((4, 512), np.float16)
        v[0, 0] = v[2, 0] = 1
        v[1, 1] = v[3, 2] = 1
        (self.dir / "v").mkdir()
        np.save(self.dir / "v" / "faces.f16.npy", v)
        with self.db:
            for fid in range(1, 5):
                self.db.execute("UPDATE face SET vec_row = ? WHERE id = ?", (fid - 1, fid))
        calls, real = [], faces._cluster
        faces._cluster = lambda *a, **k: calls.append(1) or real(*a, **k)
        self.addCleanup(setattr, faces, "_cluster", real)
        Q._PEOPLE_CACHE.clear()
        first = Q._people(self.db, [1, 2, 3], self.dir / "v")
        other = pdb.connect(self.dir / "l.db")             # the server: a connection per handler thread
        try:
            self.assertEqual(Q._people(other, [1, 2, 3], self.dir / "v"), first)
        finally:
            other.close()                                   # before tearDown deletes the folder (Windows)
        self.assertEqual(len(calls), 1)
        self.run_index()                                    # face quality measured: the grouping still holds
        Q._people(self.db, [1, 2, 3], self.dir / "v")
        self.assertEqual(len(calls), 1)
        with self.db:
            self.db.execute("INSERT INTO person(id, name) VALUES (1, 'Mira')")
            self.db.execute("UPDATE face SET person_id = 1 WHERE id = 1")
        named = Q._people(self.db, [1, 2, 3], self.dir / "v")
        self.assertEqual(len(calls), 2)
        self.assertEqual(named[1], {1})
        Q._people(self.db, [1, 2], self.dir / "v")          # other photos asked about: worked out for them
        self.assertEqual(len(calls), 3)

    def test_rejected_faces_are_ignored(self):
        with self.db:
            self.db.execute("UPDATE face SET source = 'rejected' WHERE id = 2")
        self.run_index()
        self.assertNotIn(2, Q.scores(self.db))

    def test_report_page(self):
        self.run_index()
        page = Q.report(self.db, n=2, thumb=self.preview)
        self.assertIn("Top 2", page)
        self.assertEqual(page.count("type=checkbox"), 4)
        self.assertIn("data:image/webp;base64,", page)


class MissingModelTests(unittest.TestCase):
    """A library set up before face quality has det_10g and w600k_r50 but not these two: say so, don't crash."""

    def test_missing_names_the_absent_models(self):
        from unittest import mock
        from photolib import faces
        with tempfile.TemporaryDirectory() as d, mock.patch.object(faces, "model_dir", return_value=Path(d)):
            self.assertEqual(Q.missing(), [Q.MODEL, Q.EYES_MODEL])
            self.assertFalse(Q.has_model())
            (Path(d) / Q.MODEL).write_bytes(b"")
            self.assertEqual(Q.missing(), [Q.EYES_MODEL])
            (Path(d) / Q.EYES_MODEL).write_bytes(b"")
            self.assertEqual(Q.missing(), [])
            self.assertTrue(Q.has_model())

    def test_cli_index_says_run_setup(self):
        from unittest import mock
        from photolib import faces
        with tempfile.TemporaryDirectory() as d, mock.patch.object(faces, "model_dir", return_value=Path(d)), \
                mock.patch("sys.argv", ["photolib.face_quality", "index"]), \
                mock.patch.object(Q.pdb, "connect", return_value=None):
            with self.assertRaises(SystemExit) as cm:
                Q.main()
        self.assertIn("run setup again", str(cm.exception.code))
        self.assertIn(Q.MODEL, str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
