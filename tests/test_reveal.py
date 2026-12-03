"""(part) Show in Finder. Uses a temp DB and temp folder only, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import os
import sqlite3
import tempfile
import threading
import unittest

import legacy_config  # noqa: F401  (folder settings these tests use)
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from photolib import db as pdb, server


class Reveal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-reveal-")
        self.root = Path(self.tmp.name)
        self.vol = self.root / "vol"
        self.vol.mkdir()
        self.db_path = self.root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)

        photo = self.vol / "Photos/Travel/IMG_0001.jpg"
        photo.parent.mkdir(parents=True)
        photo.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)
        self.photo = photo.resolve()

        with self.db:
            self.db.execute(
                "INSERT INTO media(id, rel_path, content_hash, kind, format) VALUES (1, ?, ?, 'image', 'jpeg')",
                ("Photos/Travel/IMG_0001.jpg", "a" * 64),
            )
            self.db.execute(
                "INSERT INTO media(id, rel_path, content_hash, kind, format) VALUES (2, ?, ?, 'image', 'jpeg')",
                ("Photos/Travel/MISSING.jpg", "b" * 64),
            )
            self.db.execute(
                "INSERT INTO media(id, rel_path, content_hash, kind, format) VALUES (3, ?, ?, 'image', 'jpeg')",
                ("../outside.jpg", "c" * 64),
            )

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_reveal_looks_up_by_id_and_runs_open_r(self):
        with mock.patch("photolib.opener.reveal") as run:
            self.assertTrue(server.reveal(self.db, 1, volume=self.vol))
        run.assert_called_once_with(str(self.photo))

    def test_reveal_validation_and_missing_cases(self):
        with mock.patch("photolib.opener.reveal") as run:
            for bad in (None, "1", True, 1.5):
                with self.assertRaises(ValueError):
                    server.reveal(self.db, bad, volume=self.vol)
            self.assertIsNone(server.reveal(self.db, 999, volume=self.vol))
            self.assertFalse(server.reveal(self.db, 2, volume=self.vol))
            with self.assertRaises(ValueError):
                server.reveal(self.db, 3, volume=self.vol)
        run.assert_not_called()

    def test_reveal_folder(self):
        with mock.patch("photolib.opener.open_path") as run:
            self.assertTrue(server.reveal_folder("Photos/Travel", volume=self.vol))
            self.assertTrue(server.reveal_folder("Photos", volume=self.vol))
            run.assert_called_with(str((self.vol / "Photos").resolve()))
            self.assertFalse(server.reveal_folder("Photos/Nope", volume=self.vol))
            n = run.call_count
            for bad in (None, 3, "/etc", "Travel", "Photos/../x", "Photos/.photolib-trash",
                        "Photos//Travel", "Photos_x"):
                with self.assertRaises(ValueError):
                    server.reveal_folder(bad, volume=self.vol)
            self.assertEqual(run.call_count, n)
            os.symlink("/tmp", self.vol / "Photos/link")
            with self.assertRaises(ValueError):
                server.reveal_folder("Photos/link", volume=self.vol)     # a link out of the library

    def test_http_post_reveal(self):
        port = 18800 + os.getpid() % 1000
        httpd = ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        def post(body, headers=None):
            hdrs = {"Content-Type": "application/json"}
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/reveal",
                json.dumps(body).encode(),
                hdrs,
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                raw = e.read().decode()
                try:
                    return e.code, json.loads(raw)
                except json.JSONDecodeError:
                    return e.code, raw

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
                mock.patch("photolib.opener.reveal") as run,
            ):
                # Client-supplied path must be ignored; DB path for id=1 is used.
                code, res = post({"id": 1, "path": "/etc/passwd"})
                self.assertEqual((code, res), (200, {"ok": True}))
                run.assert_called_once_with(str(self.photo))

                code, res = post({"id": 999})
                self.assertEqual(code, 404)

                code, res = post({"id": "1"})
                self.assertEqual(code, 400)

                code, _ = post({"id": 1}, headers={"Origin": "http://evil.example"})
                self.assertEqual(code, 403)
        finally:
            httpd.shutdown()
            httpd.server_close()
            for c in cons:
                c.close()

    def test_viewer_bar_has_reveal_button(self):
        html = (server.WEB / "index.html").read_text()
        js = (server.WEB / "photos.js").read_text()
        self.assertIn('data-act="reveal"', html)
        self.assertIn('"/api/reveal"', js)


if __name__ == "__main__":
    unittest.main()
