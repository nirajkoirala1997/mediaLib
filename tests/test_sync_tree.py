"""photolib.mirror._sync_tree: the Python replacement for `rsync -rt --delete --modify-window=2`."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from photolib import mirror


def _files(root: Path):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            p = Path(d) / f
            out[p.relative_to(root).as_posix()] = p.read_bytes()
    return out


class SyncTree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.src, self.dst = base / "src", base / "dst"
        self.src.mkdir()
        self.dst.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def put(self, root, rel, data=b"x", mtime=1_600_000_000):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        os.utime(p, (mtime, mtime))
        return p

    def sync(self, dry_run=False, cancel=None):
        return mirror._sync_tree(self.src, self.dst, cancel, dry_run)

    def test_copies_deletes_and_keeps_mtime(self):
        self.put(self.src, "a/one.jpg", b"1")
        self.put(self.src, "two.jpg", b"22")
        self.put(self.dst, "old/gone.jpg")
        self.put(self.dst, mirror.MARKER, b"{}")
        items = self.sync()
        self.assertEqual(sorted(items), ["a/one.jpg", "deleting old/gone.jpg", "two.jpg"])
        self.assertEqual(_files(self.dst), {"a/one.jpg": b"1", "two.jpg": b"22", mirror.MARKER: b"{}"})
        self.assertFalse((self.dst / "old").exists())
        self.assertEqual(int((self.dst / "two.jpg").stat().st_mtime), 1_600_000_000)
        self.assertEqual(self.sync(), [])

    def test_dry_run_changes_nothing(self):
        self.put(self.src, "a.jpg")
        self.put(self.dst, "b.jpg")
        self.assertEqual(sorted(self.sync(dry_run=True)), ["a.jpg", "deleting b.jpg"])
        self.assertEqual(_files(self.dst), {"b.jpg": b"x"})

    def test_two_second_slack(self):
        self.put(self.src, "a.jpg", b"same", mtime=1_600_000_001)
        self.put(self.dst, "a.jpg", b"same", mtime=1_600_000_000)
        self.assertEqual(self.sync(), [])
        os.utime(self.src / "a.jpg", (1_600_000_005, 1_600_000_005))
        self.assertEqual(self.sync(), ["a.jpg"])

    def test_size_change_copies(self):
        self.put(self.src, "a.jpg", b"longer")
        self.put(self.dst, "a.jpg", b"short")
        self.assertEqual(self.sync(), ["a.jpg"])
        self.assertEqual((self.dst / "a.jpg").read_bytes(), b"longer")

    def test_file_folder_swap(self):
        self.put(self.src, "x/inner.jpg", b"i")
        self.put(self.src, "y", b"file")
        self.put(self.dst, "x", b"was a file")
        self.put(self.dst, "y/inner.jpg")
        self.sync()
        self.assertEqual(_files(self.dst), {"x/inner.jpg": b"i", "y": b"file"})

    def test_case_only_rename_is_not_recopied(self):
        self.put(self.src, "Album/IMG.jpg", b"data")
        self.put(self.dst, "album/img.jpg", b"data")
        if not mirror._case_insensitive(self.dst):
            self.skipTest("case-sensitive file system")
        with mock.patch.object(mirror, "_copy_file") as cp:
            self.assertEqual(self.sync(), [])
            cp.assert_not_called()
        self.assertEqual(sorted(os.listdir(self.dst)), ["Album"])
        self.assertEqual(os.listdir(self.dst / "Album"), ["IMG.jpg"])

    @unittest.skipIf(os.name == "nt", "symlinks need admin rights on Windows")
    def test_symlinks_skipped_and_not_followed(self):
        outside = self.put(self.src.parent, "outside/keep.jpg")
        self.put(self.src, "real.jpg")
        os.symlink(outside, self.src / "link.jpg")
        os.symlink(outside.parent, self.dst / "dirlink")
        self.sync()
        self.assertEqual(sorted(os.listdir(self.dst)), ["real.jpg"])
        self.assertTrue(outside.exists())

    def test_cancel_mid_copy_leaves_no_part_file(self):
        self.put(self.src, "big.mov", b"z" * (3 * mirror._CHUNK))
        ev = threading.Event()
        real_read = open

        class Reader:
            def __init__(self, f):
                self.f = f

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.f.close()

            def read(self, n):
                ev.set()                            # cancelled after the first chunk is read
                return self.f.read(n)

            def __getattr__(self, k):
                return getattr(self.f, k)

        def fake_open(p, mode="r", *a, **kw):
            f = real_read(p, mode, *a, **kw)
            return Reader(f) if mode == "rb" else f

        with mock.patch("builtins.open", fake_open), self.assertRaises(mirror.Cancelled):
            self.sync(cancel=ev)
        self.assertEqual(os.listdir(self.dst), [])

    def test_leftover_part_file_is_cleaned(self):
        self.put(self.src, "a.jpg")
        self.put(self.dst, "a.jpg" + mirror.PART)
        self.sync()
        self.assertEqual(sorted(os.listdir(self.dst)), ["a.jpg"])


if __name__ == "__main__":
    unittest.main()
