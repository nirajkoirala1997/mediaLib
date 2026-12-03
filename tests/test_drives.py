"""drives.py and finding the library by drive name: the same drive mounted somewhere else is still found."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import legacy_config
from photolib import db, drives, mirror


class Mounted(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name).resolve()
        self.addCleanup(self.td.cleanup)
        patch = mock.patch.object(drives, "ROOTS", [self.root])
        patch.start()
        self.addCleanup(patch.stop)

    def test_lists_folders_only(self):
        (self.root / "Storage").mkdir()
        (self.root / "Backup").mkdir()
        (self.root / ".hidden").mkdir()
        (self.root / "file.txt").write_text("x")
        if sys.platform != "win32":
            os.symlink("/", self.root / "Macintosh HD")
        self.assertEqual([d.name for d in drives.mounted()], ["Backup", "Storage"])

    def test_drive_of(self):
        (self.root / "Storage/photolib").mkdir(parents=True)
        d, sub = drives.drive_of(self.root / "Storage/photolib")
        self.assertEqual((d.name, sub), ("Storage", "photolib"))
        self.assertEqual(drives.drive_of(self.root / "Storage")[1], "")
        self.assertEqual(drives.drive_of(Path(tempfile.gettempdir()).parent), (None, None))

    def test_drive_list_is_not_a_target(self):
        self.assertTrue(drives.is_drive_list(self.root))
        (self.root / "Storage").mkdir()
        self.assertFalse(drives.is_drive_list(self.root / "Storage"))


class RealDrives(unittest.TestCase):
    def test_never_raises_and_windows_lists_the_system_drive(self):
        found = drives.mounted()                                     # the real ones: no ROOTS
        self.assertIsInstance(found, list)
        if sys.platform == "win32":
            system = (os.environ.get("SystemDrive") or "C:").upper() + "\\"
            self.assertIn(system, [str(d.path).upper() for d in found])


class FindByName(unittest.TestCase):
    """The computer's own copy of the app finds the library drive by name, wherever it is mounted."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name).resolve()
        self.addCleanup(self.td.cleanup)
        mock.patch.dict(os.environ).start()
        self.addCleanup(mock.patch.stopall)
        os.environ.pop("PHOTOLIB_DATA", None)
        mock.patch.object(db, "LOCATION", self.tmp / "library-location.json").start()
        mock.patch.object(drives, "ROOTS", [self.tmp / "mnt1", self.tmp / "mnt2"]).start()

    def library(self, drive_dir, sub="photolib"):
        data = drive_dir / sub
        legacy_config.write(data)
        (data / "library.db").touch()
        (drive_dir / "Photos").mkdir(parents=True, exist_ok=True)
        return data

    def test_same_drive_mounted_elsewhere(self):
        data = self.library(self.tmp / "mnt1/Storage", "my photos")
        self.library(self.tmp / "mnt1/Another")                       # sorts first: must not win
        self.assertTrue(db.remember(data))
        stored = json.loads(db.LOCATION.read_text())
        self.assertEqual((stored["volume"], stored["subpath"]), ("Storage", "my photos"))
        (self.tmp / "mnt2").mkdir()
        (self.tmp / "mnt1/Storage").rename(self.tmp / "mnt2/Storage")   # another mount point / drive letter
        self.assertEqual(db.find_root(), self.tmp / "mnt2/Storage/my photos")
        self.assertEqual(db.remembered(), self.tmp / "mnt2/Storage/my photos")

    def test_renamed_drive_is_still_found(self):
        self.library(self.tmp / "mnt1/Renamed")
        gone = self.tmp / "unplugged/Storage/photolib"                  # absolute on every OS (C:\... on Windows)
        db.LOCATION.write_text(json.dumps({"data": str(gone), "drive": "Storage"}))   # older file
        self.assertEqual(db.find_root(), self.tmp / "mnt1/Renamed/photolib")
        self.assertEqual(db.remembered(), gone)                         # not plugged in: where it was

    def test_backup_target_is_never_the_library(self):
        self.library(self.tmp / "mnt1/A_Backup")
        (self.tmp / "mnt1/A_Backup/.photolib-target.json").write_text("{}")
        self.assertIsNone(db.find_root())


class TargetPaths(unittest.TestCase):
    def test_full_paths(self):
        if sys.platform == "win32":
            good, bad = [r"E:\Backup", r"\\server\share\Backup"], [r"E:Backup", r"\Backup", "Backup", "/Backup"]
        else:
            good, bad = ["/Volumes/Backup", "~/Backup"], ["Backup", "./Backup"]
        for p in good:
            self.assertTrue(mirror._is_full_path(p), p)
        for p in bad:
            self.assertFalse(mirror._is_full_path(p), p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
