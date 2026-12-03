"""category rules. No library access except a temp DB; the paper score runs on generated images.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

from photolib import categories as C, db as pdb

SHOT, REC, FWD, DOC = C.SCREENSHOTS, C.RECORDINGS, C.FORWARDS, C.DOCUMENTS


class Rules(unittest.TestCase):
    def check(self, name, want, kind="image", fmt="jpeg", w=4000, h=3000, cam=False, unsure=None):
        cat, why, u = C.classify(name, kind, fmt, w, h, cam)
        self.assertEqual(cat, want, f"{name}: {why}")
        if unsure is not None:
            self.assertEqual(u, unsure, name)

    def test_names(self):
        self.check("Screenshot_20211019_090505.jpg", SHOT, cam=True)
        self.check("Screen Shot 2020-01-01 at 10.00.00.png", SHOT)
        self.check("Screenrecording_20210118_220525.mp4", REC, kind="video")
        self.check("RPReplay_Final1612345678.mp4", REC, kind="video")
        self.check("New Doc 2020-05-09 19.23.24_1.jpg", DOC)
        self.check("CamScanner 01-02-2021.jpg", DOC)
        self.check("FB_IMG_1478399334290.jpg", FWD)
        self.check("received_1057101277756218.jpeg", FWD)
        self.check("20728989_1229297683846876_111631695476521677_o.jpg", FWD)
        self.check("images-1.jpg", FWD)

    def test_whatsapp_stays_with_its_day_but_is_checked(self):
        self.check("IMG-20180824-WA0007.jpg", None, unsure=True)
        self.check("VID-20180618-WA0013.mp4", None, kind="video", unsure=True)

    def test_camera_photos_and_videos_are_events(self):
        self.check("IMG_20221231_114207.jpg", None, cam=True, unsure=False)
        self.check("video_20201128_161253.mp4", None, kind="video", unsure=False)    # phone video: no camera tag
        self.check("IMG_5717.mov", None, kind="video", unsure=False)

    def test_camera_less_images(self):
        self.check("IMG_5570.png", SHOT, fmt="png", w=1170, h=2532, unsure=False)   # iPhone screenshot size
        self.check("logo.png", SHOT, fmt="png", w=1088, h=900, unsure=True)
        self.check("x.webp", FWD, fmt="webp", w=800, h=800)
        self.check("icon.jpg", FWD, w=120, h=120)
        self.check("picture041.jpg", None, w=720, h=1280, unsure=True)              # webcam, not a screenshot
        self.check("1487214133797.jpg", None, w=960, h=1280, unsure=True)


class Paper(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def img(self, name, draw):
        im = Image.new("RGB", (320, 320), "white")
        draw(im, ImageDraw.Draw(im))
        p = self.dir / f"{name}.webp"
        im.save(p)
        return name, p

    def score(self, name, p):
        with mock.patch.object(C, "cache_paths", lambda h: (p, p)):
            return C.paper_score(name)

    def test_document_vs_photo(self):
        def page(im, d):
            for y in range(20, 300, 14):
                d.line((20, y, 300, y), fill=(60, 60, 90), width=2)
        def scene(im, d):
            a = np.random.default_rng(1).integers(0, 255, (320, 320, 3), dtype=np.uint8)
            im.paste(Image.fromarray(a))
        self.assertGreaterEqual(self.score(*self.img("page", page)), C.PAPER)
        self.assertLess(self.score(*self.img("scene", scene)), C.PAPER)

    def test_scores_are_cached_and_missing_thumbs_skipped(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db = pdb.connect(path)
        name, p = self.img("page", lambda im, d: None)
        calls = []
        real = C.paper_score
        def counting(h):
            calls.append(h)
            if h == "missing":
                raise FileNotFoundError(h)
            with mock.patch.object(C, "cache_paths", lambda _: (p, p)):
                return real(h)
        with mock.patch.object(C, "paper_score", counting):
            a = C.paper_scores(db, ["page", "missing"])
            b = C.paper_scores(db, ["page", "missing"])
        self.assertEqual(a["page"], b["page"])
        self.assertIsNone(b["missing"])
        self.assertEqual(calls, ["page", "missing", "missing"])                    # cached once computed
        db.close()
        for s in ("", "-wal", "-shm"):
            if os.path.exists(path + s):
                os.unlink(path + s)


if __name__ == "__main__":
    unittest.main()
