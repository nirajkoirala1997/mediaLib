"""photolib.winfs: retry on locked files, long paths, hidden attribute."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from photolib import winfs


def _locked(n, winerror=32):
    """A stand-in for an os call that fails n times as a Windows lock, then succeeds."""
    calls = []

    def fn(*a):
        calls.append(a)
        if len(calls) <= n:
            e = PermissionError(13, "locked")
            e.winerror = winerror
            raise e
    return fn, calls


class Retry(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(winfs, "WINDOWS", True)
        p.start()
        self.addCleanup(p.stop)
        s = mock.patch.object(winfs.time, "sleep")
        self.sleep = s.start()
        self.addCleanup(s.stop)

    def test_lock_clears(self):
        fn, calls = _locked(2)
        winfs._retry(fn, "a")
        self.assertEqual(len(calls), 3)

    def test_lock_stays(self):
        fn, calls = _locked(99)
        with self.assertRaises(PermissionError):
            winfs._retry(fn, "a")
        self.assertEqual(len(calls), len(winfs._DELAYS) + 1)

    def test_other_permission_error_not_retried(self):
        fn, calls = _locked(99, winerror=1314)      # privilege not held: a real refusal
        with self.assertRaises(PermissionError):
            winfs._retry(fn, "a")
        self.assertEqual(len(calls), 1)

    def test_file_exists_not_retried(self):
        calls = []

        def fn():
            calls.append(1)
            raise FileExistsError
        with self.assertRaises(FileExistsError):
            winfs._retry(fn)
        self.assertEqual(len(calls), 1)

    def test_posix_never_retries(self):
        with mock.patch.object(winfs, "WINDOWS", False):
            fn, calls = _locked(1)
            with self.assertRaises(PermissionError):
                winfs._retry(fn, "a")
        self.assertEqual(len(calls), 1)


class Ops(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_replace_rename_unlink(self):
        a, b, c = self.d / "a", self.d / "b", self.d / "c"
        a.write_text("1")
        b.write_text("2")
        winfs.replace(a, b)
        self.assertEqual(b.read_text(), "1")
        winfs.rename(b, c)
        self.assertFalse(b.exists())
        winfs.unlink(c)
        self.assertFalse(c.exists())
        winfs.unlink(c, missing_ok=True)
        with self.assertRaises(FileNotFoundError):
            winfs.unlink(c)

    def test_short_path_unchanged(self):
        self.assertIs(winfs.long_path(self.d), self.d)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_long_path_on_windows(self):
        deep = self.d
        while len(str(deep)) < 300:
            deep = deep / ("x" * 40)
        os.makedirs(winfs.long_path(deep))
        f = deep / "f.txt"
        with open(winfs.long_path(f), "w") as fh:
            fh.write("ok")
        winfs.rename(f, deep / "g.txt")
        winfs.unlink(deep / "g.txt")
        self.assertTrue(winfs.long_path(str(deep)).startswith("\\\\?\\"))

    def test_hide(self):
        if os.name != "nt":
            self.assertFalse(winfs.hide(self.d))
            return
        import ctypes
        self.assertTrue(winfs.hide(self.d))
        self.assertTrue(ctypes.windll.kernel32.GetFileAttributesW(str(self.d)) & 0x2)


if __name__ == "__main__":
    unittest.main()
