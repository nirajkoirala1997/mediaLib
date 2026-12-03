"""(detection only) Near-duplicates. Temp DB + generated 320px thumbnails only.

Run:  ./run.command unittest discover -s app/tests -v
"""
import hashlib
import os
import tempfile
import unittest

import legacy_config  # noqa: F401  (folder settings these tests use)
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

from photolib import db as pdb, media, near_dupes as N


def _scene(seed: int, size=(320, 240)) -> Image.Image:
    rng = np.random.default_rng(seed)
    # Smooth low-frequency gradient + distinct shapes so pHash discriminates cleanly.
    y, x = np.mgrid[0:size[1], 0:size[0]].astype(np.float32)
    r = (np.sin(x / (18 + seed * 5) + seed) * 0.5 + 0.5) * 200
    g = (np.cos(y / (15 + seed * 3) + seed * 2) * 0.5 + 0.5) * 200
    b = rng.integers(20, 220, size=(size[1], size[0]), dtype=np.uint8).astype(np.float32) * 0.3 + 80
    arr = np.stack([r, g, b], axis=2).clip(0, 255).astype(np.uint8)
    im = Image.fromarray(arr)
    d = ImageDraw.Draw(im)
    d.rectangle((20 + seed * 7, 30, 120 + seed * 7, 150), fill=(240, 200, 40))
    return im


class NearDupes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-near-")
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cache"
        self.db_path = self.root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)
        self.n = 0

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def add_thumb(self, name: str, im: Image.Image, kind="image", fmt="jpeg", trashed=False) -> str:
        self.n += 1
        ch = hashlib.sha256(f"{self.n}:{name}".encode()).hexdigest()
        thumb_path = self.cache / "thumb" / ch[:2] / f"{ch}.webp"
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        im.save(thumb_path, "WEBP", quality=85)
        rel = f"Photos/{'.photolib-trash/b1/' if trashed else ''}camera_dump/{name}"
        with self.db:
            self.db.execute(
                "INSERT INTO media(id, rel_path, content_hash, kind, format, thumb_ok) VALUES (?,?,?,?,?,1)",
                (self.n, rel, ch, kind, fmt),
            )
        return ch

    def test_burst_pair_and_distinct_photo_and_kind_isolation(self):
        base = _scene(1)
        # Re-saved / tiny brightness tweak burst shot -> near-duplicate
        burst = Image.fromarray(np.clip(np.asarray(base, np.int16) + 4, 0, 255).astype(np.uint8))
        other = _scene(9)

        h1 = self.add_thumb("burst_1.jpg", base, kind="image", fmt="jpeg")
        h2 = self.add_thumb("burst_2.jpg", burst, kind="image", fmt="jpeg")
        h3 = self.add_thumb("other.jpg", other, kind="image", fmt="jpeg")
        # Identical thumbnail as a video must NOT merge with image.
        hv = self.add_thumb("clip.mp4", base, kind="video", fmt="mp4")
        # Trashed near-duplicate must be ignored.
        ht = self.add_thumb("trashed.jpg", base, kind="image", fmt="jpeg", trashed=True)

        with mock.patch.object(media, "CACHE", self.cache):
            res = N.detect(self.db)

        self.assertEqual(res["groups"], 1)
        self.assertEqual(res["items"], 2)
        rows = self.db.execute("SELECT content_hash, group_id, distance FROM near_dupe_item").fetchall()
        grouped = {r["content_hash"]: (r["group_id"], r["distance"]) for r in rows}
        self.assertEqual(set(grouped), {h1, h2})
        self.assertEqual(grouped[h1][0], grouped[h2][0])
        self.assertLessEqual(grouped[h2][1], N.MAX_DIST)
        self.assertNotIn(h3, grouped)
        self.assertNotIn(hv, grouped)
        self.assertNotIn(ht, grouped)
        # No move_log or trash rows touched.
        self.assertEqual(self.db.execute("SELECT count(*) FROM move_log").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM trash").fetchone()[0], 0)

    def test_png_pixel_guard_blocks_different_screenshots_allows_near_identical(self):
        # Asymmetric UI screenshot layout: two shots with identical luminance in the body block
        # collide on grayscale pHash (distance <= 4), so the PNG RGB pixel guard separates them.
        def shot(block_color):
            y, x = np.mgrid[0:320, 0:180].astype(np.float32)
            bg = np.stack([20 + x * 0.15, 24 + y * 0.1, 36 + (x + y) * 0.05], axis=2).clip(0, 255).astype(np.uint8)
            im = Image.fromarray(bg)
            d = ImageDraw.Draw(im)
            d.rectangle((0, 0, 180, 36), fill=(225, 225, 232))
            d.ellipse((14, 48, 50, 84), fill=(90, 150, 210))
            for k, w in enumerate((110, 75, 130, 90)):
                d.rectangle((62, 52 + k * 14, 62 + w, 60 + k * 14), fill=(190, 195, 205))
            d.rectangle((16, 120, 154, 290), fill=block_color)
            return im

        s1 = shot((146, 146, 146))
        s2 = shot((240, 80, 240))
        s1_near = s1.copy()
        ImageDraw.Draw(s1_near).rectangle((150, 12, 160, 20), fill=(195, 195, 205))

        p1 = self.add_thumb("shot1.png", s1, fmt="png")
        p1_near = self.add_thumb("shot1_near.png", s1_near, fmt="png")
        p2 = self.add_thumb("shot2.png", s2, fmt="png")

        with mock.patch.object(media, "CACHE", self.cache):
            # Verify the saved thumbnails actually have pHash distance <= 4 before the PNG guard.
            self.assertLessEqual((N.phash(p1) ^ N.phash(p2)).bit_count(), N.MAX_DIST)
            self.assertLessEqual((N.phash(p1) ^ N.phash(p1_near)).bit_count(), N.MAX_DIST)
            res = N.detect(self.db)

        self.assertEqual(res["groups"], 1)
        grouped = {r[0] for r in self.db.execute("SELECT content_hash FROM near_dupe_item").fetchall()}
        self.assertEqual(grouped, {p1, p1_near})
        self.assertNotIn(p2, grouped)

    def test_union_find_merges_transitive_chain(self):
        # Directly test find_groups transitive merging: A~B (dist 3), B~C (dist 3), A~C (dist 6).
        h_a = 0b00000000
        h_b = 0b00000111  # dist 3 from A
        h_c = 0b00111111  # dist 3 from B, dist 6 from A
        items = [("aaa", "image", "jpeg"), ("bbb", "image", "jpeg"), ("ccc", "image", "jpeg")]
        phashes = {"aaa": h_a, "bbb": h_b, "ccc": h_c}
        groups = N.find_groups(items, phashes, max_dist=4)
        self.assertEqual(len(groups), 1)
        kind, members = groups[0]
        self.assertEqual(kind, "image")
        self.assertEqual([m[0] for m in members], ["aaa", "bbb", "ccc"])

    def test_caches_phashes_and_reruns_cleanly(self):
        h1 = self.add_thumb("a.jpg", _scene(2))
        h2 = self.add_thumb("b.jpg", _scene(2))
        with mock.patch.object(media, "CACHE", self.cache):
            first = N.detect(self.db)
        # Second run uses cached near_dupe_hash even without re-reading thumbnails.
        with mock.patch.object(N, "phash", side_effect=AssertionError("should use cache")):
            second = N.detect(self.db)
        self.assertEqual(first, second)
        self.assertEqual(N.stats(self.db), {"hashed": 2, "groups": {"image": 1}, "items": 2})


if __name__ == "__main__":
    unittest.main()
