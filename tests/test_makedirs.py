"""photolib.db.makedirs: a write racing a pulled drive must not re-create the data folder where the drive was."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from photolib import db


class MakeDirs(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vol = Path(self._tmp.name) / "drive"
        self.root = self.vol / "photolib"
        p = mock.patch.multiple(db, ROOT=self.root, VOLUME=self.vol)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def test_refuses_when_the_drive_is_gone(self):
        for target in (self.root / "cache/thumb/4f", self.vol / "Photos/Inbox"):
            with self.assertRaises(FileNotFoundError):
                db.makedirs(target)
        self.assertFalse(self.vol.exists())

    def test_makes_folders_when_the_drive_is_there(self):
        self.root.mkdir(parents=True)
        db.makedirs(self.root / "cache/thumb/4f")
        self.assertTrue((self.root / "cache/thumb/4f").is_dir())

    def test_elsewhere_is_unaffected(self):
        out = Path(self._tmp.name) / "export/a/b"
        db.makedirs(out)
        self.assertTrue(out.is_dir())


if __name__ == "__main__":
    unittest.main()
