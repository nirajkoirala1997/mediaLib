"""Viewer zoom/slideshow/filters and resized JPEG export. Uses temp DB + temp files only.

Run:  ./run.command unittest discover -s app/tests -v
"""
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image

from photolib import db as pdb, export as E, media, server


class ViewerAndExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-export-")
        self.root = Path(self.tmp.name)
        self.vol = self.root / "vol"
        self.lib = self.vol / "Photos"
        self.cache = self.root / "cache"
        self.home = self.root / "home"
        self.home.mkdir()
        (self.lib / "A").mkdir(parents=True)
        self.db_path = self.root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)

        # 2400x1200 image + a duplicate-named image in another folder + a trashed image
        p1 = self.lib / "A/IMG_001.png"
        Image.new("RGBA", (2400, 1200), (20, 120, 220, 255)).save(p1, "PNG")
        p2 = self.lib / "A/IMG_001_copy.jpg"
        Image.new("RGB", (800, 600), (200, 40, 40)).save(p2, "JPEG")
        # Save as another file named IMG_001.jpg to test unique name collision handling
        (self.lib / "B").mkdir()
        p3 = self.lib / "B/IMG_001.jpg"
        Image.new("RGB", (1000, 1000), (40, 200, 40)).save(p3, "JPEG")

        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, kind, format) VALUES (?,?,?,?,?)",
                [
                    (1, "Photos/A/IMG_001.png", "a" * 64, "image", "png"),
                    (2, "Photos/B/IMG_001.jpg", "b" * 64, "image", "jpeg"),
                    (3, "Photos/.photolib-trash/x/A/IMG_001_copy.jpg", "c" * 64, "image", "jpeg"),
                ],
            )

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_export_to_folder_resizes_and_avoids_overwrites(self):
        out_dir = self.home / "Desktop/exports"
        res = E.export_to_folder(self.db, [1, 2, 3], str(out_dir), max_px=1200, volume=self.vol, home=self.home)
        self.assertEqual(res["exported"], 2)  # trashed id 3 skipped
        files = sorted(os.listdir(out_dir))
        self.assertEqual(files, ["IMG_001 (1).jpg", "IMG_001.jpg"])
        with Image.open(out_dir / "IMG_001.jpg") as im:
            self.assertEqual(im.format, "JPEG")
            self.assertEqual(im.size, (1200, 600))

        # Running again into the same folder appends new suffixes instead of overwriting.
        res2 = E.export_to_folder(self.db, [1], str(out_dir), max_px=800, volume=self.vol, home=self.home)
        self.assertEqual(res2["exported"], 1)
        self.assertIn("IMG_001 (2).jpg", os.listdir(out_dir))

    def test_refuses_export_into_trash_or_system_dir(self):
        with self.assertRaises(E.ExportError):
            E.export_to_folder(self.db, [1], str(self.lib / ".photolib-trash/sub"), volume=self.vol, home=self.home)
        with self.assertRaises(E.ExportError):
            E.export_to_folder(self.db, [1], "/etc/photolib-test", volume=self.vol, home=self.home)

    def test_refuses_export_onto_photo_drive(self):
        # Photo folders, the drive root, a new folder on the drive, and the photolib data folder.
        before = sorted(p.relative_to(self.vol) for p in self.vol.rglob("*"))
        for dest in (self.lib / "A", self.vol, self.vol / "exports", self.vol / "photolib/cache"):
            with self.subTest(dest=dest), self.assertRaises(E.ExportError):
                E.export_to_folder(self.db, [1, 2], str(dest), volume=self.vol, home=self.home)
        self.assertEqual(sorted(p.relative_to(self.vol) for p in self.vol.rglob("*")), before)

    def test_refuses_drive_even_when_it_sits_inside_home(self):
        with self.assertRaises(E.ExportError):
            E.export_to_folder(self.db, [1], str(self.lib / "A"), volume=self.vol, home=self.root)

    def test_refuses_home_root_and_app_folder(self):
        with self.assertRaises(E.ExportError):
            E.export_to_folder(self.db, [1], str(self.home), volume=self.vol, home=self.home)
        with self.assertRaises(E.ExportError):
            E.export_to_folder(self.db, [1], str(pdb.APP / "exports"), volume=self.vol, home=pdb.APP.parent)
        self.assertFalse((pdb.APP / "exports").exists())

    def test_http_zip_export_and_download_cleanup(self):
        port = 19000 + os.getpid() % 1000
        httpd = ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        local = threading.local()
        cons = []

        def test_db():
            if not hasattr(local, "con"):
                c = sqlite3.connect(self.db_path, check_same_thread=False)
                c.row_factory = sqlite3.Row
                local.con = c
                cons.append(c)
            return local.con

        try:
            with (
                mock.patch.object(server, "PORT", port),
                mock.patch.object(server, "VOLUME", self.vol),
                mock.patch.object(server, "db", side_effect=test_db),
                mock.patch.object(media, "CACHE", self.cache),
            ):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/export",
                    json.dumps({"ids": [1, 2], "mode": "zip", "max_px": 1000}).encode(),
                    {"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    info = json.load(r)
                self.assertEqual(info["exported"], 2)
                self.assertTrue(info["download"].startswith("/api/export/"))

                with urllib.request.urlopen(f"http://127.0.0.1:{port}{info['download']}", timeout=5) as r:
                    self.assertEqual(r.headers["Content-Type"], "application/zip")
                    raw = r.read()
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    self.assertEqual(sorted(zf.namelist()), ["IMG_001 (1).jpg", "IMG_001.jpg"])
                    with Image.open(io.BytesIO(zf.read("IMG_001.jpg"))) as im:
                        self.assertEqual(im.size, (1000, 500))

                # Second download is 404 (temp zip was cleaned up after download).
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}{info['download']}", timeout=5)
                self.assertEqual(ctx.exception.code, 404)
        finally:
            httpd.shutdown()
            httpd.server_close()
            for c in cons:
                c.close()

    def test_zip_download_is_streamed_not_read_whole(self):
        port = 19000 + (os.getpid() + 500) % 1000
        httpd = ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        big = self.root / "photolib-export-big.zip"
        payload = os.urandom(3 * (1 << 20) + 123)       # > 1 chunk, not a multiple of the chunk size
        big.write_bytes(payload)
        with server._export_lock:
            server._exports["bigtok"] = (big, time.time())
        real_read_bytes = Path.read_bytes

        def no_whole_read(p):
            if Path(p) == big:
                raise AssertionError("export zip read into memory")
            return real_read_bytes(p)

        try:
            with mock.patch.object(Path, "read_bytes", no_whole_read):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/export/bigtok", timeout=10) as r:
                    self.assertEqual(r.headers["Content-Type"], "application/zip")
                    self.assertEqual(r.headers["Content-Length"], str(len(payload)))
                    self.assertEqual(r.headers["Cache-Control"], "no-store")
                    self.assertIn('filename="photolib-export.zip"', r.headers["Content-Disposition"])
                    self.assertEqual(r.read(), payload)
            # The server thread deletes the zip after its last write, which can land after the client has read it all
            # (seen on Windows CI): wait briefly instead of checking at once.
            deadline = time.time() + 5
            while big.exists() and time.time() < deadline:
                time.sleep(0.05)
            self.assertFalse(big.exists())
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/export/bigtok", timeout=5)
            self.assertEqual(ctx.exception.code, 404)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_cleanup_exports_removes_tracked_and_leftover_zips(self):
        tracked = self.root / "tracked.zip"
        tracked.write_bytes(b"zip1")
        orphan_dir = self.root / "tmp"
        orphan_dir.mkdir()
        orphan = orphan_dir / "photolib-export-leftover.zip"
        orphan.write_bytes(b"zip2")
        keep = orphan_dir / "other.zip"
        keep.write_bytes(b"keep")

        with server._export_lock:
            server._exports["tok"] = (tracked, 0.0)
        server._cleanup_exports(orphan_dir)

        self.assertFalse(tracked.exists())
        self.assertFalse(orphan.exists())
        self.assertTrue(keep.exists())
        self.assertEqual(server._exports, {})

    def test_ui_has_zoom_slideshow_filters_and_export(self):
        html = (server.WEB / "index.html").read_text()
        js = (server.WEB / "photos.js").read_text()
        org_js = (server.WEB / "organize.js").read_text()
        for tok in ('data-act="zoom"', 'data-act="slide"', 'id="ftype"', 'id="ffrom"', 'id="fto"', 'data-act="export"'):
            self.assertIn(tok, html)
        self.assertIn("toggleSlideshow", js)
        self.assertIn("setLBZoom", js)
        self.assertIn("filterData", js)
        self.assertIn('"/api/export"', org_js)


if __name__ == "__main__":
    unittest.main()
