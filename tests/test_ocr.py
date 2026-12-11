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
        self.assertEqual(ocr.choose(("741", 0.85), ("नेपाल", 0.99)), ("नेपाल", 0.99, "deva"))   # sure English nonsense
        self.assertEqual(ocr.choose(("कर", 0.95), ("कर", 0.9)), ("कर", 0.95, "en"))              # not surer: English kept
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
    def test_devanagari_read_for_every_box(self):
        en = FakeRec([("Total", 0.99), ("741", 0.85), ("x", 0.3)])           # a sure English misreading, too
        dv = FakeRec([("Tota1", 0.9), ("नेपाल", 0.99), ("~", 0.2)])
        r = ocr.Reader(detector=FakeDet(), english=en, devanagari=dv)
        lines = r(Image.new("RGB", (200, 200), "white"))
        self.assertEqual(en.seen, [3])
        self.assertEqual(dv.seen, [3])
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


class FakeReader:
    """Text depends on the picture's red value, so each test photo reads differently."""
    def __init__(self):
        self.calls = 0

    def __call__(self, im):
        self.calls += 1
        r = im.getpixel((0, 0))[0]
        if r == 60:
            return [("Bhatbhateni Supermarket", 0.99, "en", (0, 0, 1, 0.1)), ("Total 1250", 0.9, "en", (0, 0.2, 1, 0.3))]
        if r == 120:
            return [("नेपाल राष्ट्र बैंक", 0.97, "deva", (0, 0, 1, 0.1))]
        return []


class IndexBase(unittest.TestCase):
    def setUp(self):
        import os
        from photolib import db as pdb
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-ocr-")
        self.dir = Path(self.tmp.name)
        self.assertNotEqual(os.path.realpath(self.dir / "l.db"), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.dir / "l.db")
        with self.db:
            for i in range(1, 4):
                self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, prev_ok, taken_ms) VALUES (?,?,?, 'image', 1, ?)",
                                (i, f"Photos/d/IMG_{i}.jpg", f"{i:064x}", i * 1000))
                Image.new("RGB", (400, 300), (i * 60, 90, 90)).save(self.dir / f"{i}.png")   # lossless: FakeReader keys on the colour
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, prev_ok) VALUES (4, 'Photos/e/copy.jpg', ?, 'image', 1)",
                            (f"{1:064x}",))                                    # a copy: read once
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, prev_ok) VALUES (5, 'Photos/v.mp4', ?, 'video', 1)",
                            (f"{5:064x}",))                                    # videos: not in v1
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, prev_ok) VALUES (6, 'Photos/broken.jpg', ?, 'image', 1)",
                            (f"{6:064x}",))                                    # no preview file: fails once
        self.preview = lambda h: self.dir / f"{int(h, 16)}.png"

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def run_index(self, reader=None, **kw):
        return ocr.index(self.db, preview=self.preview, reader=reader or FakeReader(), progress=lambda *a: None, **kw)


class Index(IndexBase):
    def test_reads_each_photo_once_and_resumes(self):
        steps = []
        out = self.run_index(step=lambda d, t: steps.append((d, t)))
        self.assertEqual(out, {"photos": 4, "with_text": 2, "failed": 1})
        self.assertEqual(steps[0], (0, 4))
        self.assertEqual(steps[-1], (4, 4))
        self.assertEqual(ocr.text_for(self.db, f"{1:064x}"), "Bhatbhateni Supermarket\nTotal 1250")
        self.assertEqual(ocr.text_for(self.db, f"{2:064x}"), "नेपाल राष्ट्र बैंक")
        self.assertEqual(ocr.text_for(self.db, f"{3:064x}"), "")
        self.assertEqual(self.db.execute("SELECT chars FROM ocr_scan WHERE content_hash = ?", (f"{6:064x}",)).fetchone()[0], -1)
        again = FakeReader()
        self.assertEqual(self.run_index(reader=again), {"photos": 0, "with_text": 0, "failed": 0})
        self.assertEqual(again.calls, 0)                            # nothing left: the failed one isn't retried
        st = ocr.stats(self.db)
        self.assertEqual((st["read"], st["with_text"], st["failed"], st["to_read"]), (4, 2, 1, 0))

    def test_newest_first_limit_and_stop(self):
        self.run_index(limit=1)
        self.assertEqual([r[0] for r in self.db.execute("SELECT content_hash FROM ocr_scan")], [f"{3:064x}"])
        self.assertEqual(self.run_index(stop=lambda: True)["photos"], 0)

    def test_full_text_search(self):
        self.run_index()
        self.assertTrue(ocr.is_fts(self.db))
        hit = lambda q: [r[0] for r in self.db.execute(
            "SELECT s.content_hash FROM ocr_text t JOIN ocr_scan s ON s.id = t.rowid WHERE ocr_text MATCH ?", (q,))]
        self.assertEqual(hit("bhatbhateni"), [f"{1:064x}"])                     # case-insensitive
        self.assertEqual(hit("Super*"), [f"{1:064x}"])                          # prefix
        self.assertEqual(hit("बैंक"), [f"{2:064x}"])                            # Devanagari word, marks kept
        self.assertEqual(hit("Total 1250"), [f"{1:064x}"])

    def test_clear_after_rotation(self):
        self.run_index()
        with self.db:
            ocr.clear(self.db, f"{1:064x}")
        self.assertEqual(ocr.text_for(self.db, f"{1:064x}"), "")
        self.assertEqual(self.db.execute("SELECT count(*) FROM ocr_text").fetchone()[0], 1)    # only photo 2's left
        self.assertEqual(ocr.stats(self.db)["to_read"], 1)
        self.run_index()
        self.assertEqual(ocr.text_for(self.db, f"{1:064x}"), "Bhatbhateni Supermarket\nTotal 1250")

    def test_server_rotate_clears_text(self):
        from unittest import mock
        from photolib import server
        self.run_index()
        with mock.patch("photolib.media.render", lambda *a, **k: {"width": 300, "height": 400}):
            server.rotate(self.db, 1, 90, volume=self.dir)
        self.assertEqual(ocr.text_for(self.db, f"{1:064x}"), "")
        self.assertEqual(ocr.text_for(self.db, f"{2:064x}"), "नेपाल राष्ट्र बैंक")   # others untouched

    def test_plain_table_without_fts5(self):
        """An SQLite without FTS5 gets a plain ocr_text: indexing still works."""
        from photolib import db as pdb
        import sqlite3
        con = sqlite3.connect(self.dir / "plain.db")
        con.execute("CREATE TABLE ocr_text (text TEXT NOT NULL)")                  # as _migrate's fallback makes it
        con.close()
        db = pdb.connect(self.dir / "plain.db")
        try:
            self.assertFalse(ocr.is_fts(db))
            with db:
                db.execute("INSERT INTO media(id, rel_path, content_hash, kind, prev_ok, taken_ms) VALUES (1, 'a.jpg', ?, 'image', 1, 1)",
                           (f"{1:064x}",))
            ocr.index(db, preview=self.preview, reader=FakeReader(), progress=lambda *a: None)
            self.assertEqual(ocr.text_for(db, f"{1:064x}"), "Bhatbhateni Supermarket\nTotal 1250")
        finally:
            db.close()


class FakeClip:
    """A CLIP index stand-in: ranks the given hashes in a fixed order, within= respected."""
    name = "fake"

    def __init__(self, order):
        self.order = order

    def search(self, q, k=500, within=None):
        return [(h, 0.3 - i / 100) for i, h in enumerate(self.order) if within is None or h in within][:k]


class Search(IndexBase):
    H = staticmethod(lambda i: f"{i:064x}")

    def setUp(self):
        super().setUp()
        self.run_index()
        self.clip = FakeClip([self.H(3), self.H(1), self.H(2)])

    def search(self, q, **kw):
        from photolib import server
        return server.search(self.db, q, index=kw.pop("index", self.clip), **kw)

    def test_words_and_expression(self):
        self.assertEqual(ocr.query_words("Total: Rs.1,250 a"), ["Total", "Rs", "250"])
        self.assertEqual(ocr.query_words("नेपाल बैंक"), ["नेपाल", "बैंक"])            # vowel signs stay in the word
        self.assertEqual(ocr.match_expr("bhat"), '"bhat"*')
        self.assertEqual(ocr.match_expr("bhat "), '"bhat"')                          # finished word: exact
        self.assertEqual(ocr.match_expr("to"), '"to"')                               # too short for a prefix
        self.assertIsNone(ocr.match_expr("a ! ?"))

    def test_text_matches_first_then_clip(self):
        out = self.search("supermarket")
        self.assertEqual(out["id"], [1, 3, 2])                                       # 1 by its text, then CLIP order
        self.assertEqual(out["tx"], [1, 0, 0])
        self.assertEqual(out["s"][0], 1.0)
        self.assertEqual(len(out["tx"]), len(out["id"]))
        self.assertEqual(self.search("बैंक")["id"][0], 2)
        self.assertEqual(self.search("Bhatbh")["id"][0], 1)                         # typed half way

    def test_text_only_without_clip(self):
        from unittest import mock
        with mock.patch("photolib.clip.get", lambda *a, **k: None):
            out = self.search("total 1250", index=None)
            self.assertEqual((out["id"], out["tx"], out["model"]), ([1], [1], None))
            out = self.search("zebra", index=None)                                   # no text match, no CLIP
            self.assertEqual((out["id"], out["clip"]), ([], False))

    def test_filters_and_hidden(self):
        self.assertEqual(self.search("supermarket", t0=2, t1=3)["id"], [3, 2])      # photo 1 (taken at 1 s) is out
        from photolib import organize
        with self.db:
            self.db.execute("UPDATE media SET rel_path = ? || '/' || rel_path WHERE id = 1", (organize.HIDDEN,))
        self.assertEqual(self.search("bhatbhateni")["id"][:1], [4])                  # its visible copy stands in
        with self.db:
            self.db.execute("UPDATE media SET rel_path = ? || '/' || rel_path WHERE id = 4", (organize.HIDDEN,))
        out = self.search("bhatbhateni")
        self.assertFalse({1, 4} & set(out["id"]))                                    # hidden: not even by its text
        self.assertEqual(out["tx"], [0] * len(out["id"]))

    def test_item_shows_the_text(self):
        from unittest import mock
        from photolib import server
        with mock.patch.object(server, "db", lambda: self.db):
            self.assertEqual(server.item(4)["text"], "Bhatbhateni Supermarket\nTotal 1250")   # a copy: same text
            self.assertEqual(server.item(3)["text"], "")

    def test_short_words_do_not_match_everything(self):
        self.assertEqual(self.search("a")["tx"], [0, 0, 0])


class Stages(unittest.TestCase):
    def test_ocr_stage_only_with_models(self):
        from unittest import mock
        from photolib import auto
        with mock.patch("photolib.ocr.has_models", lambda d=None: False):
            self.assertNotIn("ocr_index", auto.index_stages())
        with mock.patch("photolib.ocr.has_models", lambda d=None: True):
            self.assertEqual(auto.index_stages()[-1], "ocr_index")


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
        """Every Devanagari font found here. Lohit once came out as "741" (sure English nonsense)."""
        if self.reader.deva is None:
            self.skipTest("no Devanagari model")
        fonts = [f for f in (_font([p], 56) for p in (
            "/System/Library/Fonts/Kohinoor.ttc", "C:/Windows/Fonts/Nirmala.ttc", "C:/Windows/Fonts/Nirmala.ttf",
            "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf")) if f is not None]
        if not fonts:
            self.skipTest("no Devanagari font")
        for f in fonts:
            with self.subTest(font=f.path):
                im = Image.new("RGB", (900, 200), "white")
                ImageDraw.Draw(im).text((40, 60), "नेपाल", font=f, fill="black")   # no conjuncts: renders without raqm
                self.assertEqual([(t, s) for t, _, s, _ in self.reader(im)], [("नेपाल", "deva")])


if __name__ == "__main__":
    unittest.main()
