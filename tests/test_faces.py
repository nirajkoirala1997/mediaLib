"""Faces: alignment maths, NMS, the resumable index, suggestions and groups.
Temp DB, generated images and fake models only; never the real library or the real models.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from photolib import db as pdb, faces as F


class FakeDetector:
    """Two faces per picture, at fixed places (pixels of the given image)."""
    def __call__(self, im):
        w, h = im.size
        pts = lambda cx, cy, s: np.array([[cx - s, cy - s], [cx + s, cy - s], [cx, cy], [cx - s, cy + s], [cx + s, cy + s]], np.float32)
        return [(0.9, [0.1 * w, 0.1 * h, 0.3 * w, 0.4 * h], pts(0.2 * w, 0.25 * h, 10)),
                (0.8, [0.6 * w, 0.5 * h, 0.62 * w, 0.52 * h], pts(0.61 * w, 0.51 * h, 2))]   # tiny: dropped


class FakeEmbedder:
    def __call__(self, crops):
        assert all(c.size == (112, 112) for c in crops)
        v = np.ones((len(crops), 512), np.float32)
        return v / np.linalg.norm(v, axis=1, keepdims=True)


class Faces(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-faces-")
        self.dir = Path(self.tmp.name)
        self.assertNotEqual(os.path.realpath(self.dir / "l.db"), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.dir / "l.db")
        with self.db:
            for i in range(1, 4):
                self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, prev_ok, taken_ms) VALUES (?,?,?, 'image', 1, ?)",
                                (i, f"Photos/d/IMG_{i}.jpg", f"{i:064x}", i * 1000))
                Image.new("RGB", (800, 600), (i * 60, 90, 90)).save(self.dir / f"{i}.webp")
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, prev_ok) VALUES (4, 'Photos/e/copy.jpg', ?, 'image', 1)",
                            (f"{1:064x}",))                                    # a copy: scanned once
        self.preview = lambda h: self.dir / f"{int(h, 16)}.webp"

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def run_index(self, **kw):
        return F.index(self.db, preview=self.preview, vec_dir=self.dir / "v", progress=lambda *a: None,
                       detector=FakeDetector(), embedder=FakeEmbedder(), **kw)

    def test_rotate_boxes_follows_the_photo(self):
        pts = np.array([[0.2, 0.1]] * 5, np.float32)
        with self.db:
            self.db.execute("INSERT INTO face(id, media_id, x, y, w, h, landmarks) VALUES (1, 4, 0.1, 0.2, 0.3, 0.4, ?)",
                            (pts.tobytes(),))                              # on the copy: found by content hash
        self.assertEqual(F.rotate_boxes(self.db, f"{1:064x}", 90), 1)
        r = self.db.execute("SELECT x, y, w, h, landmarks FROM face WHERE id = 1").fetchone()
        np.testing.assert_allclose([r["x"], r["y"], r["w"], r["h"]], [0.4, 0.1, 0.4, 0.3], atol=1e-6)
        np.testing.assert_allclose(np.frombuffer(r["landmarks"], np.float32).reshape(-1, 2)[0], [0.9, 0.2], atol=1e-6)
        F.rotate_boxes(self.db, f"{1:064x}", -90)                          # and back
        r = self.db.execute("SELECT x, y, w, h FROM face WHERE id = 1").fetchone()
        np.testing.assert_allclose([r["x"], r["y"], r["w"], r["h"]], [0.1, 0.2, 0.3, 0.4], atol=1e-6)
        self.assertEqual(F.rotate_boxes(self.db, f"{1:064x}", 360), 0)

    def test_similarity_transform_is_exact_for_a_similar_shape(self):
        ang, s, t = 0.3, 1.7, np.array([20.0, -5.0])
        R = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
        src = (F.ARCFACE @ (R * s).T + t).astype(np.float64)
        M = F._similarity(src)
        np.testing.assert_allclose(src @ M[:, :2].T + M[:, 2], F.ARCFACE, atol=1e-4)

    def test_align_puts_the_eyes_on_the_template(self):
        im = Image.new("RGB", (400, 400), (0, 0, 0))
        px = im.load()
        pts = F.ARCFACE * 3 + 40                                               # a face 3x the template, shifted
        for x, y in pts[:2]:
            for dx in range(-4, 5):
                for dy in range(-4, 5):
                    px[int(round(x)) + dx, int(round(y)) + dy] = (255, 255, 255)
        crop = np.asarray(F.align(im, pts))
        for (tx, ty) in F.ARCFACE[:2]:
            self.assertGreater(crop[int(round(ty)), int(round(tx))].mean(), 100)  # the bright eye lands there

    def test_nms(self):
        boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60]], np.float32)
        self.assertEqual(sorted(F._nms(boxes, np.array([0.9, 0.8, 0.7]), 0.4)), [0, 2])

    def test_index_is_resumable_and_skips_small_faces(self):
        r = self.run_index(limit=2)
        self.assertEqual((r["photos"], r["faces"]), (2, 2))
        r = self.run_index()
        self.assertEqual((r["photos"], r["faces"]), (1, 1))                     # only what was left
        self.assertEqual(self.run_index()["photos"], 0)
        vecs = F.load_vectors(self.dir / "v")
        rows = self.db.execute("SELECT media_id, x, y, w, h, vec_row FROM face ORDER BY vec_row").fetchall()
        self.assertEqual(len(vecs), 3)
        self.assertEqual([r["vec_row"] for r in rows], [0, 1, 2])
        self.assertAlmostEqual(rows[0]["x"], 0.1, places=5)
        self.assertAlmostEqual(rows[0]["h"], 0.3, places=5)
        self.assertNotIn(4, {r["media_id"] for r in rows})                     # the copy shares its photo's faces



if __name__ == "__main__":
    unittest.main()


class WhoIsWho(unittest.TestCase):
    """Synthetic vectors: three 'people' as tight clusters around random directions."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-who-")
        self.db = pdb.connect(Path(self.tmp.name) / "l.db")
        rng = np.random.default_rng(1)
        centers = rng.normal(size=(3, 512))
        vecs, n = [], 0
        with self.db:
            self.db.execute("INSERT INTO media(id, rel_path, kind) VALUES (1, 'x/a.jpg', 'image')")
            self.db.execute("INSERT INTO person(id, name) VALUES (1, 'A')")
            for c, (count, named) in enumerate([(12, 6), (10, 0), (2, 0)]):        # A: half named; B: a group; C: too few
                for k in range(count):
                    v = centers[c] + rng.normal(scale=0.35, size=512)
                    vecs.append(v / np.linalg.norm(v))
                    self.db.execute("INSERT INTO face(id, media_id, vec_row, person_id, source) VALUES (?, 1, ?, ?, ?)",
                                    (n + 1, n, 1 if k < named else None, "user" if k < named else "ours"))
                    n += 1
        self.vecs = np.asarray(vecs, np.float16)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_suggest_and_group(self):
        s = F.suggest(self.db, vecs=self.vecs)
        self.assertEqual(set(s), set(range(7, 13)))                                # the rest of A, nobody else
        self.assertTrue(all(p == 1 for p, _ in s.values()))
        g = F.groups(self.db, vecs=self.vecs, exclude=s)
        self.assertEqual([sorted(x) for x in g], [list(range(13, 23))])           # B as one group; C too small
