"""OCR: character lists, region finding, boxes, CTC decoding, the English/Devanagari choice, and the Reader with
fake models. With the real models installed (models/ppocr-v5), also reads generated images end to end; those
tests are skipped without them.

Run:  ./run.command unittest discover -s app/tests -p "test_ocr.py" -v
"""
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from photolib import ocr


class CharacterList(unittest.TestCase):
    YML = ("PostProcess:\n  name: CTCLabelDecode\n  character_dict:\n  - '!'\n  - ''''\n  - A\n  - \"\\\"\"\n"
           "  - $\n  - क\nOther:\n  - not this\n")

    def test_quoting(self):
        self.assertEqual(ocr.yml_chars(self.YML), ["!", "'", "A", '"', "$", "क"])

    def test_charset_adds_blank_and_space(self):
        c = ocr.charset(self.YML, 8)
        self.assertEqual(c[0], "")
        self.assertEqual(c[-1], " ")
        self.assertEqual(len(c), 8)
        self.assertEqual(len(ocr.charset(self.YML, 7)), 7)          # no room for a space: none added

    def test_mismatch_and_missing_raise(self):
        with self.assertRaises(ValueError):
            ocr.charset(self.YML, 20)
        with self.assertRaises(ValueError):
            ocr.yml_chars("Global:\n  model_name: x\n")


class Regions(unittest.TestCase):
    def test_separate_and_diagonal(self):
        m = np.zeros((10, 20), bool)
        m[1:3, 1:5] = True                  # one block
        m[3, 5] = True                      # touches it diagonally: same region
        m[6:8, 10:18] = True                # another block
        rs = sorted(ocr.regions(m), key=lambda r: r[0][0])
        self.assertEqual(len(rs), 2)
        self.assertIn((3, 5, 6), rs[0])
        self.assertEqual(sum(b - a for _, a, b in rs[1]), 16)

    def test_u_shape_joins_late(self):
        m = np.zeros((5, 7), bool)
        m[0:4, 0] = True
        m[0:4, 6] = True
        m[4, 0:7] = True                    # the bottom joins the two arms
        self.assertEqual(len(ocr.regions(m)), 1)

    def test_empty(self):
        self.assertEqual(ocr.regions(np.zeros((4, 4), bool)), [])


class Boxes(unittest.TestCase):
    def test_box_is_grown_and_scored(self):
        p = np.zeros((100, 200), np.float32)
        p[40:50, 20:120] = 0.9
        (b,) = ocr.boxes_from_map(p)
        d = 100 * 10 * ocr.UNCLIP / (2 * 110)
        np.testing.assert_allclose(b[:4], (20 - d, 40 - d, 120 + d, 50 + d), atol=1e-6)
        self.assertAlmostEqual(b[4], 0.9, places=5)

    def test_weak_and_thin_regions_dropped(self):
        p = np.zeros((100, 200), np.float32)
        p[10:20, 10:60] = 0.4               # above THRESH, below BOX_THRESH
        p[60:62, 10:100] = 0.9              # 2 px high
        self.assertEqual(ocr.boxes_from_map(p), [])

    def test_clipped_to_the_map(self):
        p = np.zeros((50, 50), np.float32)
        p[0:10, 0:40] = 0.9
        (b,) = ocr.boxes_from_map(p)
        self.assertEqual(b[:2], (0.0, 0.0))

    def test_reading_order(self):
        boxes = [(300, 102, 400, 122, 1), (10, 100, 200, 120, 1), (10, 200, 200, 220, 1)]
        self.assertEqual([b[0] for b in ocr.reading_order(boxes)], [10, 300, 10])


class Decode(unittest.TestCase):
    def probs(self, ids, n=5):
        p = np.full((len(ids), n), 0.01, np.float32)
        for t, i in enumerate(ids):
            p[t, i] = 0.9
        return p

    def test_repeats_merge_blank_separates(self):
        chars = ["", "h", "e", "l", "o"]
        text, conf = ocr.ctc_decode(self.probs([1, 1, 2, 3, 0, 3, 4, 0]), chars)
        self.assertEqual(text, "hello")
        self.assertAlmostEqual(conf, 0.9, places=5)

    def test_all_blank(self):
        self.assertEqual(ocr.ctc_decode(self.probs([0, 0, 0]), ["", "a", "b", "c", "d"]), ("", 0.0))

    def test_rec_input_shapes(self):
        x = ocr.rec_input(Image.new("RGB", (200, 50), "white"))
        self.assertEqual(x.shape, (3, 48, 192))
        self.assertTrue(np.allclose(x, 1.0))                        # white -> 1
        tall = ocr.rec_input(Image.new("RGB", (20, 100), "white"))   # vertical text: turned
        self.assertEqual(tall.shape, (3, 48, 240))


class Choose(unittest.TestCase):
    def test_choice(self):
        en = ("4T", 0.5)
        self.assertEqual(ocr.choose(en, ("नेपाल", 0.97)), ("नेपाल", 0.97, "deva"))
        self.assertEqual(ocr.choose(en, ("नेपाल", 0.6)), ("4T", 0.5, "en"))        # not sure enough
        self.assertEqual(ocr.choose(en, ("4T", 0.99)), ("4T", 0.5, "en"))          # not Devanagari
        self.assertEqual(ocr.choose(("Total", 0.99), None), ("Total", 0.99, "en"))
        self.assertEqual(ocr.devanagari_share("नेपाल 12"), 5 / 7)


class FakeDet:
    def __call__(self, im):
        return [(10, 10, 110, 30, 0.9), (10, 50, 110, 70, 0.9), (10, 90, 110, 110, 0.9)]


class FakeRec:
    def __init__(self, results):
        self.results, self.seen = results, []

    def __call__(self, crops):
        self.seen.append(len(crops))
        return [self.results[min(len(self.results) - 1, i)] for i in range(len(crops))]


class ReaderWithFakes(unittest.TestCase):
    def test_devanagari_only_for_unsure_boxes(self):
        en = FakeRec([("Total", 0.99), ("4T", 0.4), ("x", 0.3)])
        dv = FakeRec([("नेपाल", 0.95), ("~", 0.2)])
        r = ocr.Reader(detector=FakeDet(), english=en, devanagari=dv)
        lines = r(Image.new("RGB", (200, 200), "white"))
        self.assertEqual(en.seen, [3])
        self.assertEqual(dv.seen, [2])                              # only the two unsure ones
        self.assertEqual([(t, s) for t, _, s, _ in lines], [("Total", "en"), ("नेपाल", "deva")])   # "x" < KEEP_CONF
        np.testing.assert_allclose(lines[0][3], (0.05, 0.05, 0.55, 0.15))
        self.assertEqual(ocr.text_of(lines), "Total\nनेपाल")

    def test_without_devanagari_model(self):
        with tempfile.TemporaryDirectory() as d:
            r = ocr.Reader(d=Path(d), detector=FakeDet(), english=FakeRec([("Hi  there", 0.9)]))
            self.assertIsNone(r.deva)
            self.assertEqual(ocr.text_of(r(Image.new("RGB", (200, 200)))), "Hi there\nHi there\nHi there")

    def test_has_models(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            self.assertFalse(ocr.has_models(d))
            for part in ("det", "en"):
                (d / part).mkdir()
                (d / part / "inference.onnx").write_bytes(b"x")
                (d / part / "inference.yml").write_text("x")
            self.assertTrue(ocr.has_models(d))                      # Devanagari is optional


def _font(names, size):
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
    return None


@unittest.skipUnless(ocr.has_models(), "OCR models not installed (models/ppocr-v5)")
class RealModels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = ocr.Reader()

    def test_reads_english(self):
        im = Image.new("RGB", (1200, 300), "white")
        d = ImageDraw.Draw(im)
        f = ImageFont.load_default(size=48)
        d.text((40, 40), "Supermarket Receipt", font=f, fill="black")
        d.text((40, 150), "Total 1250.00", font=f, fill="black")
        lines = self.reader(im)
        self.assertEqual([t for t, *_ in lines], ["Supermarket Receipt", "Total 1250.00"])
        self.assertTrue(all(s == "en" for _, _, s, _ in lines))

    def test_blank_photo_has_no_text(self):
        self.assertEqual(self.reader(Image.new("RGB", (800, 600), (40, 120, 200))), [])

    def test_reads_devanagari(self):
        if self.reader.deva is None:
            self.skipTest("no Devanagari model")
        f = _font(["/System/Library/Fonts/Kohinoor.ttc", "C:/Windows/Fonts/Nirmala.ttf",
                   "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
                   "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"], 56)
        if f is None:
            self.skipTest("no Devanagari font")
        im = Image.new("RGB", (900, 200), "white")
        ImageDraw.Draw(im).text((40, 60), "नेपाल", font=f, fill="black")   # no conjuncts: renders without raqm
        lines = self.reader(im)
        self.assertEqual([(t, s) for t, _, s, _ in lines], [("नेपाल", "deva")])


if __name__ == "__main__":
    unittest.main()
