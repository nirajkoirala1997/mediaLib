"""Favourites and ratings. Uses a temp DB only, never the real library.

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


class FavouritesAndRatings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-fav-")
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)

        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok, rating) VALUES (?,?,?,?,?,?,1,?)",
                [
                    (10, "Photos/A/IMG_1.jpg", "a" * 64, "image", "jpeg", 1000, None),
                    (11, "Photos/A/IMG_2.jpg", "b" * 64, "image", "jpeg", 2000, 3),  # existing rating kept
                    (12, "Photos/B/IMG_1_dup.jpg", "a" * 64, "image", "jpeg", 1000, None),
                ],
            )

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_migration_adds_favourite_to_existing_db(self):
        old_path = self.root / "old.db"
        con = sqlite3.connect(old_path)
        con.execute("CREATE TABLE media(id INTEGER PRIMARY KEY, content_hash TEXT, rel_path TEXT UNIQUE NOT NULL, taken_ms INTEGER, rating INTEGER)")
        con.execute("INSERT INTO media VALUES (1, 'a', 'Photos/A/x.jpg', 1000, 5)")
        con.commit()
        con.close()

        upgraded = pdb.connect(old_path)
        try:
            row = upgraded.execute("SELECT rating, favourite FROM media WHERE id=1").fetchone()
            self.assertEqual((row["rating"], row["favourite"]), (5, 0))
        finally:
            upgraded.close()

    def test_rate_and_favourites_filter_and_http(self):
        port = 18900 + os.getpid() % 1000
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
                f"http://127.0.0.1:{port}/api/rate",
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
                mock.patch.object(server, "db", side_effect=test_db),
            ):
                code, res = post({"id": 10, "favourite": True, "rating": 5})
                self.assertEqual((code, res), (200, {"ok": True, "id": 10, "favourite": 1, "rating": 5}))

                # Exact duplicate (id 12) shares the rating & favourite.
                dup = self.db.execute("SELECT favourite, rating FROM media WHERE id=12").fetchone()
                self.assertEqual((dup["favourite"], dup["rating"]), (1, 5))

                fav_tl = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/timeline?fav=1", timeout=5).read())
                self.assertEqual(fav_tl["id"], [10])
                self.assertEqual((fav_tl["f"], fav_tl["r"]), ([1], [5]))

                self.assertEqual(post({"id": 10, "rating": 6})[0], 400)
                self.assertEqual(post({"id": 999, "favourite": 1})[0], 404)
        finally:
            httpd.shutdown()
            httpd.server_close()
            for c in cons:
                c.close()

    def test_ui_has_favourites_and_stars(self):
        html = (server.WEB / "index.html").read_text()
        js = (server.WEB / "photos.js").read_text()
        self.assertIn('href="#favourites"', html)
        self.assertIn('data-act="fav"', html)
        self.assertIn('data-star="5"', html)
        self.assertIn('"/api/rate"', js)
        self.assertIn('"/api/timeline?fav=1"', js)


    def test_ui_has_star_filter(self):
        html = (server.WEB / "index.html").read_text()
        js = (server.WEB / "photos.js").read_text()
        self.assertIn('id="fstars"', html)
        for v in range(6):
            self.assertIn(f'<option value="{v}">', html)
        self.assertIn("raw.r?.[i]", js)                       # filters on each photo's rating
        self.assertIn('fStars.value = "0"', js)               # the clear button resets it
        # Every grid feed carries the rating the filter needs.
        with mock.patch.object(server, "db", return_value=self.db):
            for feed in (server.timeline(), server.folder_items("Photos/A")):
                self.assertEqual(len(feed["r"]), len(feed["id"]))

if __name__ == "__main__":
    unittest.main()
