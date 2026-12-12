"""Albums (virtual collections across folders), tested with a temp DB & files.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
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

from photolib import albums, db as pdb, server


def _seed(con, vol):
    files = {
        "Photos/Travel/Goa/IMG_1.jpg": b"goa-jpg",
        "Photos/old phone/IMG_2.heic": b"live-still",
        "Photos/old phone/IMG_2.mov": b"live-mov",
        "Photos/camera_dump/IMG_2_copy.heic": b"live-still",
        "Photos/.photolib-trash/b1/TRASH.jpg": b"trashed",
    }
    for rel, body in files.items():
        p = vol / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)

    rows = [
        (1, "Photos/Travel/Goa/IMG_1.jpg", "1" * 64, "image", "jpeg", 1710000000000),
        (2, "Photos/old phone/IMG_2.heic", "2" * 64, "image", "heic", 1710100000000),
        (3, "Photos/old phone/IMG_2.mov", "3" * 64, "video", "mov", 1710100000000),
        (4, "Photos/camera_dump/IMG_2_copy.heic", "2" * 64, "image", "heic", 1710100000000),
        (5, "Photos/.photolib-trash/b1/TRASH.jpg", "5" * 64, "image", "jpeg", 1710200000000),
    ]
    with con:
        for mid, rel, h, kind, fmt, t in rows:
            con.execute(
                "INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok) VALUES (?,?,?,?,?,?,1)",
                (mid, rel, h, kind, fmt, t),
            )
        con.execute("UPDATE media SET live_pair_id = 3 WHERE id = 2")
        con.execute("UPDATE media SET live_pair_id = 2 WHERE id = 3")
        # A non-album collection row must never be touched by album operations.
        con.execute("INSERT INTO collection(id, name, kind) VALUES (99, 'SysFolder', 'folder')")
    return {rel: (vol / rel).read_bytes() for rel in files}


class AlbumsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="photolib-albums-", ignore_cleanup_errors=True)   # Windows: a server thread's db handle
        self.vol = Path(self.td.name)
        self.db_path = self.vol / "test.db"
        self.con = pdb.connect(self.db_path)
        self.snapshot = _seed(self.con, self.vol)

    def tearDown(self):
        self.con.close()
        self.td.cleanup()

    def _assert_files_and_media_untouched(self):
        for rel, body in self.snapshot.items():
            p = self.vol / rel
            self.assertTrue(p.exists(), f"file disappeared: {rel}")
            self.assertEqual(p.read_bytes(), body)
        self.assertEqual(self.con.execute("SELECT count(*) FROM media").fetchone()[0], 5)
        sys_row = self.con.execute("SELECT name, kind FROM collection WHERE id = 99").fetchone()
        self.assertEqual(tuple(sys_row), ("SysFolder", "folder"))

    def test_create_rename_add_remove_delete_lifecycle(self):
        # Create empty and seeded albums across distinct folders
        a1 = albums.create_album(self.con, "Best Shots", ids=[1, 2, 3, 5])  # 5 is trashed -> skipped; 3 is paired .mov
        self.assertEqual(a1["added"], 3)  # live ids stored (1, 2, 3)

        listing = albums.list_albums(self.con)["albums"]
        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0]["name"], "Best Shots")
        self.assertEqual(listing[0]["n"], 2)  # unique non-paired: 1 (Goa) + 2 (Phone)
        self.assertEqual(listing[0]["cover"], "2" * 64)  # newest still photo

        # View album hides paired .mov (id 3)
        detail = albums.get_album(self.con, a1["id"])
        self.assertEqual(detail["id"], [2, 1])

        # Rename
        ren = albums.rename_album(self.con, a1["id"], "  Holiday   Highlights  ")
        self.assertEqual(ren["name"], "Holiday Highlights")
        self.assertEqual(albums.get_album(self.con, a1["id"])["album"]["name"], "Holiday Highlights")

        # Add again (duplicate-hash copy id=4 + idempotent id=1)
        add2 = albums.add_items(self.con, a1["id"], [1, 4])
        self.assertEqual(add2["added"], 1)  # only id=4 was new in collection_media
        self.assertEqual(add2["n"], 2)      # unique hashes still 2

        # Remove item 2 (also clears duplicate hash row id=4 from album, never media/disk)
        rem = albums.remove_items(self.con, a1["id"], [2])
        self.assertEqual(rem["removed"], 2)
        self.assertEqual(rem["n"], 1)
        self.assertEqual(albums.get_album(self.con, a1["id"])["id"], [1])
        self._assert_files_and_media_untouched()

        # Delete album removes collection & collection_media rows only, never files or media
        dele = albums.delete_album(self.con, a1["id"])
        self.assertTrue(dele["ok"])
        self.assertEqual(albums.list_albums(self.con)["albums"], [])
        self.assertEqual(self.con.execute("SELECT count(*) FROM collection_media").fetchone()[0], 0)
        self._assert_files_and_media_untouched()

        # Non-album row (kind='folder') cannot be modified/deleted as album
        with self.assertRaises(LookupError):
            albums.rename_album(self.con, 99, "Nope")
        with self.assertRaises(LookupError):
            albums.delete_album(self.con, 99)

    def test_cover_and_order(self):
        """P3.2: a chosen cover (falls back when it leaves the album), newest / oldest / custom order."""
        with self.con:
            self.con.execute("INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok) "
                             "VALUES (6, 'Photos/Travel/Goa/IMG_6.jpg', ?, 'image', 'jpeg', 1700000000000, 1)", ("6" * 64,))
        a = albums.create_album(self.con, "Trip", [1, 2, 6])["id"]
        order = lambda: [int(h[0]) for h in albums.get_album(self.con, a)["h"]]   # by content: a copy is the same tile
        self.assertEqual(order(), [2, 1, 6])                                       # newest first
        g = albums.get_album(self.con, a)["album"]
        self.assertEqual((g["sort"], g["cover"], g["cover_set"]), ("newest", "2" * 64, False))

        r = albums.set_cover(self.con, a, 6)
        self.assertEqual((r["cover"], r["cover_set"]), ("6" * 64, True))
        self.assertEqual({x["id"]: x["cover"] for x in albums.list_albums(self.con)["albums"]}[a], "6" * 64)
        with self.assertRaises(albums.AlbumError):
            albums.set_cover(self.con, a, 5)                                       # not in the album
        albums.remove_items(self.con, a, [6])                                      # the cover leaves: default again
        self.assertEqual({x["id"]: x["cover"] for x in albums.list_albums(self.con)["albums"]}[a], "2" * 64)
        self.assertFalse(albums.get_album(self.con, a)["album"]["cover_set"])
        albums.add_items(self.con, a, [6])                                         # and back: the choice still holds
        self.assertTrue(albums.get_album(self.con, a)["album"]["cover_set"])
        self.assertFalse(albums.set_cover(self.con, a, None)["cover_set"])

        albums.set_sort(self.con, a, "oldest")
        self.assertEqual(order(), [6, 1, 2])
        albums.set_sort(self.con, a, "custom")                                     # keeps what was on screen
        self.assertEqual(order(), [6, 1, 2])
        albums.reorder(self.con, a, [2, 6, 1])
        self.assertEqual(order(), [2, 6, 1])
        albums.add_items(self.con, a, [4])                                         # a copy of 2: same tile, same place
        self.assertEqual(order(), [2, 6, 1])
        albums.set_sort(self.con, a, "newest")
        self.assertEqual(order(), [2, 1, 6])
        albums.set_sort(self.con, a, "custom")                                     # the custom order is remembered
        self.assertEqual(order(), [2, 6, 1])
        with self.assertRaises(albums.AlbumError):
            albums.set_sort(self.con, a, "random")
        with self.assertRaises(albums.AlbumError):
            albums.reorder(self.con, a, [5])

    def test_validation_errors(self):
        with self.assertRaises(albums.AlbumError):
            albums.create_album(self.con, "   ")
        a = albums.create_album(self.con, "Test")
        with self.assertRaises(albums.AlbumError):
            albums.rename_album(self.con, a["id"], "x" * 121)
        with self.assertRaises(albums.AlbumError):
            albums.add_items(self.con, a["id"], [5])  # only trashed photo -> nothing live
        with self.assertRaises(LookupError):
            albums.get_album(self.con, 9999)

    def test_http_endpoints_and_ui_presence(self):
        local = threading.local()

        def get_db():
            if not hasattr(local, "c"):
                c = sqlite3.connect(self.db_path, check_same_thread=False)
                c.row_factory = sqlite3.Row
                local.c = c
            return local.c

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        with mock.patch.object(server, "db", get_db), mock.patch.object(server, "PORT", port):
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"

                def get(path):
                    with urllib.request.urlopen(base + path, timeout=5) as r:
                        return json.load(r)

                def post(path, body):
                    req = urllib.request.Request(base + path, json.dumps(body).encode(),
                                                 {"Content-Type": "application/json"})
                    try:
                        with urllib.request.urlopen(req, timeout=5) as r:
                            return r.status, json.load(r)
                    except urllib.error.HTTPError as e:
                        return e.code, json.load(e)

                code, c = post("/api/albums/create", {"name": "Trip", "ids": [1]})
                self.assertEqual((code, c["name"], c["added"]), (200, "Trip", 1))
                aid = c["id"]

                self.assertEqual(get("/api/albums")["albums"][0]["n"], 1)
                self.assertEqual(get(f"/api/albums/{aid}")["id"], [1])

                code, a = post("/api/albums/add", {"id": aid, "ids": [2]})
                self.assertEqual((code, a["n"]), (200, 2))

                code, rn = post("/api/albums/rename", {"id": aid, "name": "Renamed Trip"})
                self.assertEqual((code, rn["name"]), (200, "Renamed Trip"))

                code, rm = post("/api/albums/remove", {"id": aid, "ids": [1]})
                self.assertEqual((code, rm["n"]), (200, 1))

                code, dl = post("/api/albums/delete", {"id": aid})
                self.assertEqual((code, dl["ok"]), (200, True))
                self.assertEqual(get("/api/albums")["albums"], [])
                self.assertIn("quality_missing", get("/api/albums"))   # the page's "run setup again" note

                with self.assertRaises(urllib.error.HTTPError) as cm:
                    get(f"/api/albums/{aid}")
                self.assertEqual(cm.exception.code, 404)

                self.assertEqual(post("/api/albums/create", {"name": ""})[0], 400)
                self.assertEqual(post("/api/albums/delete", {"id": aid})[0], 404)

                with urllib.request.urlopen(base + "/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                self.assertIn('href="#albums"', html)
                self.assertIn('id="albpicker"', html)
                self.assertIn('data-act="albumadd"', html)
                self.assertIn('data-act="albumrem"', html)
            finally:
                httpd.shutdown()
                httpd.server_close()
        self._assert_files_and_media_untouched()


if __name__ == "__main__":
    unittest.main(verbosity=2)
