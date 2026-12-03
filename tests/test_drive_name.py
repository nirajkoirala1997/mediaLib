"""storage_state()'s drive name comes from the volume label, not the folder name (Windows: 'F:\\' has no name)."""
import unittest
from pathlib import PureWindowsPath
from unittest import mock

from photolib import drives, server


class DriveName(unittest.TestCase):
    def setUp(self):
        server._drive_name_cache.clear()
        self.addCleanup(server._drive_name_cache.clear)

    def test_label_of_a_drive_letter(self):
        with mock.patch.object(server, "VOLUME", PureWindowsPath("F:\\")), \
             mock.patch.object(drives, "drive_of", return_value=(drives.Drive("mdialibTest", "F:\\"), "photolib")):
            self.assertEqual(server._drive_name(), "mdialibTest")

    def test_not_mounted_falls_back_to_the_folder_name(self):
        with mock.patch.object(server, "VOLUME", PureWindowsPath("/Volumes/Storage-1")), \
             mock.patch.object(drives, "drive_of", return_value=(None, None)):
            self.assertEqual(server._drive_name(), "Storage-1")
        with mock.patch.object(server, "VOLUME", PureWindowsPath("F:\\")), \
             mock.patch.object(drives, "drive_of", return_value=(None, None)):
            self.assertIsNone(server._drive_name())


if __name__ == "__main__":
    unittest.main()
