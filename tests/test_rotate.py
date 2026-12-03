"""Rotate: DB orientation override + preview re-render without touching originals.

Run:  ./run.command unittest discover -s app/tests -v
"""
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from photolib import db as pdb, export as E, media, server


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Rotate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-rotate-")
        self.root = Path(self.tmp.name)
        self.vol = self.root / "vol"
        self.lib = self.vol / "Photos"
        self.cache = self.root / "cache"
        (self.lib / "A").mkdir(parents=True)
        (self.lib / "B").mkdir(parents=True)
        self.db_path = self.root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)

        # Wide 400x200 image with a distinct red bar along the top edge.
        self.orig = self.lib / "A/IMG_001.jpg"
        im = Image.new("RGB", (400, 200), (20, 40, 200))
        ImageDraw.Draw(im).rectangle((0, 0, 399, 40), fill=(230, 30, 30))
        im.save(self.orig, "JPEG", quality=95)
        self.orig_sha = _sha(self.orig)
        self.ch = media.sha256(self.orig)

        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, kind, format, width, height, thumb_ok, prev_ok) VALUES (?,?,?,?,?,?,?,1,1)",
                [
                    (1, "Photos/A/IMG_001.jpg", self.ch, "image", "jpeg", 400, 200),
                    (2, "Photos/B/IMG_001_dup.jpg", self.ch, "image", "jpeg", 400, 200),
                ],
            )

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_migration_adds_rotation_column(self):
        old_path = self.root / "old.db"
        con = sqlite3.connect(old_path)
        con.execute("CREATE TABLE media(id INTEGER PRIMARY KEY, content_hash TEXT, rel_path TEXT UNIQUE NOT NULL, taken_ms INTEGER)")
        con.execute("INSERT INTO media VALUES (1, 'a', 'Photos/A/x.jpg', 1000)")
        con.commit()
        con.close()

        upgraded = pdb.connect(old_path)
        try:
            row = upgraded.execute("SELECT rotation FROM media WHERE id=1").fetchone()
            self.assertEqual(row["rotation"], 0)
        finally:
            upgraded.close()

    def test_rotate_updates_db_rerenders_previews_and_leaves_original_untouched(self):
        with mock.patch.object(media, "CACHE", self.cache):
            r1 = server.rotate(self.db, 1, delta=90, volume=self.vol)
            self.assertEqual(r1, {"ok": True, "id": 1, "rotation": 90, "width": 200, "height": 400})

            thumb, prev = media.cache_paths(self.ch)
            with Image.open(prev) as p_im:
                self.assertEqual(p_im.size, (200, 400))
                # Top bar rotated 90° clockwise -> now on the right edge!
                right_px = p_im.getpixel((190, 200))
                left_px = p_im.getpixel((10, 200))
                self.assertGreater(right_px[0], 180)
                self.assertGreater(left_px[2], 150)
            self.assertTrue(thumb.is_file())

            # Duplicate row shares the new rotation and dimensions.
            dup = self.db.execute("SELECT rotation, width, height FROM media WHERE id=2").fetchone()
            self.assertEqual((dup["rotation"], dup["width"], dup["height"]), (90, 200, 400))

            # Exported JPEG also honors the stored rotation.
            out_dir = self.root / "home/Desktop/exports"
            E.export_to_folder(self.db, [1], str(out_dir), max_px=1000, volume=self.vol, home=self.root / "home")
            with Image.open(out_dir / "IMG_001.jpg") as ex_im:
                self.assertEqual(ex_im.size, (200, 400))

            # Rotate 3 more times back to 0° -> back to 400x200.
            for expected in (180, 270, 0):
                res = server.rotate(self.db, 1, delta=90, volume=self.vol)
                self.assertEqual(res["rotation"], expected)
            self.assertEqual((res["width"], res["height"]), (400, 200))

        # Original file on disk was NEVER modified or re-encoded.
        self.assertEqual(_sha(self.orig), self.orig_sha)

    def test_http_post_rotate_and_validation(self):
        port = 19100 + os.getpid() % 1000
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

        def post(body):
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/rotate",
                json.dumps(body).encode(),
                {"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)

        try:
            with (
                mock.patch.object(server, "PORT", port),
                mock.patch.object(server, "VOLUME", self.vol),
                mock.patch.object(server, "db", side_effect=test_db),
                mock.patch.object(media, "CACHE", self.cache),
            ):
                code, res = post({"id": 1, "delta": 90})
                self.assertEqual((code, res["rotation"]), (200, 90))
                code, res = post({"id": 1, "delta": -90})                  # Rotate Left undoes Rotate Right
                self.assertEqual((code, res["rotation"]), (200, 0))
                code, res = post({"id": 1, "delta": -90})                  # and wraps round: 0 - 90 = 270
                self.assertEqual((code, res["rotation"]), (200, 270))
                code, res = post({"id": 1, "delta": 90})
                self.assertEqual((code, res["rotation"]), (200, 0))
                self.assertEqual(post({"id": 1, "delta": 45})[0], 400)
                self.assertEqual(post({"id": 999, "delta": 90})[0], 404)
        finally:
            httpd.shutdown()
            httpd.server_close()
            for c in cons:
                c.close()

    def test_rotate_refuses_videos(self):
        with self.db:
            self.db.execute(
                "INSERT INTO media(id, rel_path, content_hash, kind, format) VALUES (3, 'Photos/A/clip.mp4', ?, 'video', 'mp4')",
                ("v" * 64,),
            )
        with self.assertRaises(ValueError):
            server.rotate(self.db, 3, delta=90, volume=self.vol)

    def test_ui_has_rotate_button(self):
        html = (server.WEB / "index.html").read_text()
        js = (server.WEB / "photos.js").read_text()
        mobile = (server.WEB / "mobile.html").read_text()
        for page in (html, mobile):                                        # Rotate Left and Rotate Right, both shells
            self.assertIn('data-act="rotate" data-delta="-90"', page)
            self.assertIn('data-act="rotate" data-delta="90"', page)
        self.assertIn('"/api/rotate"', js)
        self.assertIn("JSON.stringify({ id, delta })", js)
        self.assertIn('for (const rotBtn of LB.el.querySelectorAll("[data-act=rotate]")) rotBtn.hidden = !!v[i]', js)
        self.assertIn('rotateCurrent(+actEl.dataset.delta || 90)', js)
        self.assertIn("if (LB.i < 0 || S.D.v[LB.i]) return", js)


if __name__ == "__main__":
    unittest.main()
