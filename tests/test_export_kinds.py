"""P2.3 complete exports: resized / full-size JPEGs / original files, videos optional, EXIF date and colour profile
kept without GPS, estimates, skipped items with why. Temp folders and DB only.

Run:  ./run.command unittest discover -s app/tests -v
"""
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image, ImageCms

from photolib import db as pdb, export as E

GPS_IFD, DATE = 0x8825, 0x0132


class ExportKinds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-exkinds-")
        root = Path(self.tmp.name)
        self.vol, self.home = root / "vol", root / "home"
        (self.vol / "Photos/A").mkdir(parents=True)
        self.home.mkdir()
        self.db = pdb.connect(root / "library.db")
        self.assertNotEqual(os.path.realpath(root / "library.db"), os.path.realpath(pdb.DB_PATH))

        exif = Image.Exif()
        exif[DATE] = "2024:05:01 10:00:00"
        exif[GPS_IFD] = {1: "N", 2: (27.0, 20.0, 0.0)}
        self.icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        Image.new("RGB", (3000, 2000), (10, 90, 200)).save(self.vol / "Photos/A/p.jpg", "JPEG", exif=exif,
                                                           icc_profile=self.icc)
        self.orig = (self.vol / "Photos/A/p.jpg").read_bytes()
        (self.vol / "Photos/A/clip.mov").write_bytes(b"\0\0\0\x14ftypqt  " + os.urandom(5000))
        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, kind, format, rotation, size, width, height) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                [(1, "Photos/A/p.jpg", "a" * 64, "image", "jpeg", 90, len(self.orig), 3000, 2000),
                 (2, "Photos/A/clip.mov", "b" * 64, "video", "mov", 0, 5012, 1920, 1080),
                 (3, "Photos/A/gone.jpg", "c" * 64, "video", "mov", 0, 10, 0, 0)])

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def _zip(self, **kw):
        path, info = E.export_to_zip(self.db, [1, 2], volume=self.vol, **kw)
        self.addCleanup(path.unlink, missing_ok=True)
        with zipfile.ZipFile(path) as z:
            return {n: z.read(n) for n in z.namelist()}, info

    def test_resized_keeps_date_and_profile_drops_gps_and_skips_videos(self):
        files, info = self._zip(max_px=800)
        self.assertEqual(list(files), ["p.jpg"])
        self.assertEqual((info["skipped"], info["skipped_why"]), (["Photos/A/clip.mov"], ["video"]))
        with Image.open(io.BytesIO(files["p.jpg"])) as im:
            self.assertEqual(im.size, (533, 800))                  # the app's 90° turn applied, then fitted
            ex = im.getexif()
            self.assertEqual(ex.get(DATE), "2024:05:01 10:00:00")
            self.assertNotIn(GPS_IFD, ex)
            self.assertEqual(im.info.get("icc_profile"), self.icc)

    def test_full_size_jpeg(self):
        files, _ = self._zip(kind="full")
        with Image.open(io.BytesIO(files["p.jpg"])) as im:
            self.assertEqual(im.size, (2000, 3000))
            self.assertNotIn(GPS_IFD, im.getexif())

    def test_original_files_are_byte_for_byte_with_videos(self):
        files, info = self._zip(kind="original", videos=True)
        self.assertEqual(files["p.jpg"], self.orig)
        self.assertEqual(files["clip.mov"], (self.vol / "Photos/A/clip.mov").read_bytes())
        self.assertEqual((info["exported"], info["skipped"]), (2, []))

    def test_videos_go_in_as_originals_with_jpegs(self):
        out = self.home / "out"
        r = E.export_to_folder(self.db, [1, 2, 3], str(out), volume=self.vol, home=self.home, videos=True)
        self.assertEqual(sorted(os.listdir(out)), ["clip.mov", "p.jpg"])
        self.assertEqual((r["skipped"], r["skipped_why"]), (["Photos/A/gone.jpg"], ["file not found"]))

    def test_estimate(self):
        e = E.estimate(self.db, [1, 2], "original", videos=True, volume=self.vol)
        self.assertEqual(e, {"photos": 1, "videos": 1, "skipped": 0, "bytes": len(self.orig) + 5012})
        e = E.estimate(self.db, [1, 2], "resized", max_px=300, volume=self.vol)
        self.assertEqual((e["photos"], e["videos"], e["skipped"]), (1, 0, 1))
        self.assertEqual(e["bytes"], int(300 * 200 * 0.25))
        with self.assertRaises(E.ExportError):
            E.estimate(self.db, [1], "tiff", volume=self.vol)


if __name__ == "__main__":
    unittest.main()
