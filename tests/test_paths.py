"""Paths and names that must hold on macOS, Linux and Windows (photolib/paths.py), plus the case-insensitive name
clash in organize._plans, on a throwaway sandbox volume (never the real library).

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import legacy_config

REAL_APP = Path(__file__).resolve().parents[1]
from photolib import paths  # noqa: E402  (dependency-free: safe to import from the real package)

SB = None
P = None
_saved = None


class ToRel(unittest.TestCase):
    def test_posix_slashes_and_nfc(self):
        base = Path(tempfile.gettempdir())
        decomposed = "Cafe\u0301"                                   # e + combining accent, as macOS may give it
        self.assertEqual(paths.to_rel(base / "Photos" / decomposed / "x.jpg", base), "Photos/Caf\u00e9/x.jpg")

    @unittest.skipIf(os.sep != "/", "POSIX only: a backslash is a separator on Windows")
    def test_backslash_in_a_posix_name_is_kept(self):
        self.assertEqual(paths.to_rel("/v/Photos/a\\b.jpg", "/v"), "Photos/a\\b.jpg")

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_windows_separators_become_slashes(self):
        self.assertEqual(paths.to_rel(r"E:\Photos\Travel\x.jpg", "E:\\"), "Photos/Travel/x.jpg")


class SafeRel(unittest.TestCase):
    BAD_EVERYWHERE = ["", "/Photos/x", "C:/x", "c:x", "E:foo", "//srv/share", "a//b", "a/../b", "..", "./a",
                      "a/.", "a\0b", None, 3]
    BAD_ON_WINDOWS = ["a\\..\\..\\x", "Photos\\x", "Photos/x.jpg:stream", "Photos/a:b"]

    def test_refused_on_every_os(self):
        for windows in (False, True):
            for rel in self.BAD_EVERYWHERE:
                with self.subTest(rel=rel, windows=windows), self.assertRaises(ValueError):
                    paths.safe_rel(rel, windows=windows)

    def test_backslash_and_colon_refused_on_windows(self):
        for rel in self.BAD_ON_WINDOWS:
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                paths.safe_rel(rel, windows=True)
            self.assertEqual(paths.safe_rel(rel, windows=False), rel)   # plain characters in a POSIX name

    def test_plain_paths_pass_reserved_names_included(self):
        for rel in ["Photos", "Photos/Travel/x.jpg", "Photos/CON.jpg", "Photos/aux/nul", "Photos/a?b*.jpg"]:
            for windows in (False, True):
                if windows and "?" in rel:
                    continue
                with self.subTest(rel=rel, windows=windows):
                    self.assertEqual(paths.safe_rel(rel, windows=windows), rel)

    def test_dot_parts(self):
        self.assertEqual(paths.safe_rel("Photos/.photolib-trash/b/x.jpg"), "Photos/.photolib-trash/b/x.jpg")
        with self.assertRaises(ValueError):
            paths.safe_rel("Photos/.photolib-trash/b", allow_dot=False)
        with self.assertRaises(ValueError):
            paths.safe_rel("Photos/Inbox/.hidden", allow_dot=False)

    def test_safe_join_stays_inside(self):
        root = Path(tempfile.mkdtemp(prefix="photolib-paths-"))
        try:
            (root / "Photos").mkdir()
            self.assertEqual(paths.safe_join(root, "Photos/x.jpg"), root.resolve() / "Photos/x.jpg")
            if hasattr(os, "symlink"):
                try:
                    os.symlink(tempfile.gettempdir(), root / "Photos/out")
                except OSError:
                    pass
                else:
                    with self.assertRaises(ValueError):
                        paths.safe_join(root, "Photos/out/elsewhere")
        finally:
            shutil.rmtree(root, ignore_errors=True)


class NewNames(unittest.TestCase):
    def test_refused(self):
        for name in ["", "  ", ".", "..", ".hidden", "a/b", "a\\b", "a:b", "a*b", "a?b", 'a"b', "a<b", "a>b",
                     "a|b", "a\tb", "trip.", "CON", "con", "Nul.jpg", "COM1", "lpt9.txt", "AUX .jpg", None]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                paths.check_new_name(name)

    def test_allowed_and_stripped(self):
        for name, want in [("Manali trip", "Manali trip"), ("  Goa  ", "Goa"), ("CONSOLE", "CONSOLE"),
                           ("COM10", "COM10"), ("con-cert", "con-cert"), ("2023-10 Manali trip", "2023-10 Manali trip")]:
            with self.subTest(name=name):
                self.assertEqual(paths.check_new_name(name), want)

    def test_limits(self):
        with self.assertRaises(ValueError):
            paths.check_new_name("x" * 121, max_len=120)
        self.assertEqual(paths.check_new_name("x" * 120, max_len=120), "x" * 120)
        long_upload = "é" * 98 + ".jpg"                              # 200 UTF-8 bytes: a long phone file name
        self.assertEqual(paths.check_new_name(long_upload, max_bytes=240), long_upload)
        with self.assertRaises(ValueError):
            paths.check_new_name("é" * 119 + ".jpg", max_bytes=240)


class Generated(unittest.TestCase):
    def test_sanitized(self):
        for name, want in [("CON", "CON_"), ("nul.jpg", "nul_.jpg"), ("AUX .jpg", "AUX_.jpg"),
                           ("Rio: day 2?", "Rio- day 2-"), ("a/b\\c", "a-b-c"), ("trip. ", "trip"),
                           ("", "Untitled"), ("...", "Untitled"), ("Goa", "Goa")]:
            with self.subTest(name=name):
                self.assertEqual(paths.sanitize_generated(name), want)
        self.assertEqual(paths.sanitize_generated("", "photo"), "photo")

    def test_every_output_is_a_valid_new_name(self):
        for name in ["CON", "a<b>c", "x|y", 'say "hi"', "lpt1.jpg", "  spaced  ", "tab\there"]:
            with self.subTest(name=name):
                paths.check_new_name(paths.sanitize_generated(name))


class Litter(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="photolib-litter-"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_only_litter_files(self):
        for n in (".DS_Store", "Thumbs.db", "desktop.ini", "._IMG_1.jpg"):
            (self.d / n).write_bytes(b"x")
        self.assertEqual(sorted(paths.only_litter(self.d)), sorted([".DS_Store", "Thumbs.db", "desktop.ini",
                                                                    "._IMG_1.jpg"]))
        self.assertTrue(paths.remove_if_empty(self.d))
        self.assertFalse(self.d.exists())

    def test_a_folder_named_like_litter_is_not_litter(self):
        (self.d / "Thumbs.db").mkdir()
        self.assertIsNone(paths.only_litter(self.d))
        self.assertFalse(paths.remove_if_empty(self.d))
        self.assertTrue((self.d / "Thumbs.db").is_dir())

    def test_a_real_file_is_never_removed(self):
        (self.d / ".DS_Store").write_bytes(b"x")
        (self.d / "IMG_1.jpg").write_bytes(b"photo")
        self.assertFalse(paths.remove_if_empty(self.d))
        self.assertTrue((self.d / "IMG_1.jpg").is_file() and (self.d / ".DS_Store").is_file())

    def test_empty_folder(self):
        self.assertEqual(paths.only_litter(self.d), [])
        self.assertTrue(paths.remove_if_empty(self.d))


# ---------- organize._plans: IMG.jpg and img.jpg moved into one folder in one batch ----------

def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-paths-sb-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos"
    jpeg(lib / "Travel/A/IMG_7.jpg", 1)
    jpeg(lib / "Travel/B/img_7.jpg", 2)
    (lib / "Travel/Dest").mkdir(parents=True)
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.organize, photolib.scan
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME      # never the real SSD
    P = photolib
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(P.db.connect(), "Photos", workers=1)


def tearDownModule():
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


class CaseClash(unittest.TestCase):
    def test_names_differing_only_in_case_get_a_suffix(self):
        db = P.db.connect()
        ids = [r[0] for r in db.execute("SELECT id FROM media WHERE rel_path LIKE 'Photos/Travel/_/%' ORDER BY rel_path")]
        self.assertEqual(len(ids), 2)
        dsts = [dst for _, _, plan, _ in P.organize._plans(db, ids, "Photos/Travel/Dest") if plan
                for _, _, dst in plan]
        self.assertEqual(len(dsts), 2)
        self.assertEqual(len({d.casefold() for d in dsts}), 2, dsts)       # no two targets clash on any OS


if __name__ == "__main__":
    unittest.main()
