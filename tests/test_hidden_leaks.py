"""Hidden photos, Phase 2 (PLAN 3.5): a hidden photo shows up nowhere, and a Guest phone can't reach it by id.

A sandbox library with a real server and a Connect Phone listener. One photo (with an exact copy in another folder,
a face named "Asha", an album and a favourite) is hidden; every view is then searched for its id, hash and path.
Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import http.client
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

import legacy_config

REAL_APP = Path(__file__).resolve().parents[1]
MAIN_PORT = 22765 + os.getpid() % 500
PHONE_PORT = MAIN_PORT + 500
SB = P = _saved = _main = None
S = {}                                  # ids / hashes made in setUpModule


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (96, 72), (seed * 40 % 256, seed * 70 % 256, 30)).save(path, "JPEG")


def call(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    h = {"Host": f"127.0.0.1:{port}", **(headers or {})}
    if body is not None:
        h["Content-Type"] = "application/json"
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, dict(r.getheaders()), data


def setUpModule():
    global SB, P, _saved, _main
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-hidden-leaks-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    lib = SB / "Photos"
    jpeg(lib / "organised/2024/2024-05-01 Goa/SECRET.jpg", 1)
    (lib / "organised/2024/2024-05-02 Goa").mkdir(parents=True)
    shutil.copy2(lib / "organised/2024/2024-05-01 Goa/SECRET.jpg", lib / "organised/2024/2024-05-02 Goa/secret_copy.jpg")
    for i in range(2, 6):
        jpeg(lib / f"organised/2024/2024-05-01 Goa/OPEN_{i}.jpg", i)
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.albums, photolib.db, photolib.organize, photolib.people, photolib.phone, photolib.scan  # noqa
    import photolib.server
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real SSD
    P = photolib
    P.people.BACKGROUND = False
    db = P.db.connect()
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(db, "Photos", workers=1)
        P.scan.derive(db, workers=1)
    q = lambda name: db.execute("SELECT id, content_hash FROM media WHERE rel_path LIKE ?", (f"%/{name}",)).fetchone()
    S["id"], S["hash"] = q("SECRET.jpg")
    S["copy"] = q("secret_copy.jpg")[0]
    S["open"] = q("OPEN_2.jpg")[0]
    with db:
        db.execute("UPDATE media SET favourite = 1, rating = 5 WHERE content_hash IN (?, ?)",
                   (S["hash"], q("OPEN_2.jpg")[1]))
        pid = db.execute("INSERT INTO person(name) VALUES ('Asha')").lastrowid
        S["face"] = db.execute("INSERT INTO face(media_id, x, y, w, h, person_id, source, score) "
                               "VALUES (?, .1, .1, .5, .5, ?, 'user', .99)", (S["id"], pid)).lastrowid
        S["open_face"] = db.execute("INSERT INTO face(media_id, x, y, w, h, person_id, source, score) "
                                    "VALUES (?, .2, .2, .2, .2, ?, 'user', .5)", (S["open"], pid)).lastrowid
    S["person"] = pid
    S["album"] = P.albums.create_album(db, "Trip", [S["id"], S["open"]])["id"]
    P.organize.hide(db, [S["id"]])
    S["path"] = db.execute("SELECT rel_path FROM media WHERE id=?", (S["id"],)).fetchone()[0]
    assert P.organize.in_hidden(S["path"]), S["path"]
    db.close()
    s = P.server
    s.PORT = MAIN_PORT
    s.PHONE = P.phone.Phone(s.PhoneHandler, bind="127.0.0.1", port=PHONE_PORT, ip="127.0.0.1")
    _main = ThreadingHTTPServer(("127.0.0.1", MAIN_PORT), s.Handler)
    _main.daemon_threads = True
    threading.Thread(target=_main.serve_forever, daemon=True).start()


def tearDownModule():
    if P and P.server.PHONE:
        P.server.PHONE.disconnect()
    if _main:
        _main.shutdown()
        _main.server_close()
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


def ids_in(obj):
    """Every int under an 'id' list or 'id'/'face'/'cover' key, anywhere in a JSON answer."""
    out = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "faces":                       # face ids (the viewer's "Who is this?"): checked by test_item_faces
                continue
            if k in ("id", "ids", "cover", "face") and isinstance(v, list):
                out |= {x for x in v if isinstance(x, int)}
            elif k in ("id", "cover", "face") and isinstance(v, int):
                out.add(v)
            else:
                out |= ids_in(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= ids_in(v)
    return out


class Leaks(unittest.TestCase):
    VIEWS = ["/api/timeline", "/api/timeline?fav=1", "/api/folders", "/api/albums", "/api/people", "/api/memories",
             "/api/state", "/api/trash",
             "/api/timeline?folder=Photos/organised/2024/2024-05-01%20Goa",
             "/api/organised", "/api/organised/items", "/api/organised/dupes", "/api/organised/undated",
             "/api/organised/similar"]

    def assert_clean(self, path, body, media=True):
        text = body.decode()
        self.assertNotIn(S["hash"], text, path)
        self.assertNotIn(".photolib-hidden", text, path)
        self.assertNotIn("SECRET", text, path)
        if media:
            found = ids_in(json.loads(text))
            self.assertNotIn(S["id"], found, path)
            self.assertNotIn(S["copy"], found, path)

    def test_every_view_on_the_mac(self):
        for path in self.VIEWS + [f"/api/albums/{S['album']}", f"/api/people/{S['person']}",
                                  "/api/search?q=Asha", f"/api/item/{S['open']}"]:
            st, _, body = call(MAIN_PORT, "GET", path)
            if st == 503:                                         # search without a CLIP model: person names still work
                continue
            self.assertEqual(st, 200, (path, body[:200]))
            # Album, person and face ids can equal a media id in a small sandbox: those are checked by name below.
            self.assert_clean(path, body, media=not path.startswith(("/api/people", "/api/albums")))

    def test_people_counts_cover_and_search(self):
        st, _, body = call(MAIN_PORT, "GET", "/api/people")
        asha = [p for p in json.loads(body)["people"] if p["name"] == "Asha"][0]
        self.assertEqual((asha["photos"], asha["faces"]), (1, 1))
        self.assertEqual(asha["cover"], S["open_face"])           # the hidden face was the better cover
        page = json.loads(call(MAIN_PORT, "GET", f"/api/people/{S['person']}")[2])
        self.assertEqual(page["id"], [S["open"]])
        self.assertEqual(page["person"]["cover"], S["open_face"])
        st, _, body = call(MAIN_PORT, "GET", "/api/search?q=Asha")
        if st == 200:
            self.assertEqual(json.loads(body)["id"], [S["open"]])

    def test_album_keeps_but_hides(self):
        a = json.loads(call(MAIN_PORT, "GET", f"/api/albums/{S['album']}")[2])
        self.assertEqual(a["id"], [S["open"]])
        lst = [x for x in json.loads(call(MAIN_PORT, "GET", "/api/albums")[2])["albums"] if x["id"] == S["album"]][0]
        self.assertEqual(lst["n"], 1)

    def test_state_counts(self):
        st = json.loads(call(MAIN_PORT, "GET", "/api/state")[2])
        self.assertEqual(st["trash"], 0)
        self.assertEqual(st["favourites"], 1)
        self.assertEqual(st["media"], 4)
        self.assertEqual(st["hidden"], 1)                         # one hidden content (the copy is the same photo)

    def test_item_faces(self):
        it = json.loads(call(MAIN_PORT, "GET", f"/api/item/{S['open']}")[2])
        self.assertEqual([f["id"] for f in it["faces"]], [S["open_face"]])   # never the hidden photo's face
        f = it["faces"][0]
        self.assertEqual((f["person_id"], f["name"], f["auto"], f["source"]), (S["person"], "Asha", 0, "user"))
        self.assertEqual(set(f), {"id", "x", "y", "w", "h", "person_id", "name", "auto", "source"})
        db = P.db.connect()
        try:
            with db:
                gid = db.execute("INSERT INTO person(name, auto) VALUES ('Unnamed 1', 1)").lastrowid
                auto = db.execute("INSERT INTO face(media_id, x, y, w, h, person_id, source) VALUES (?, .5, .1, .1, .1, ?, 'auto')",
                                  (S["open"], gid)).lastrowid
                free = db.execute("INSERT INTO face(media_id, x, y, w, h, source) VALUES (?, .7, .1, .1, .1, 'ours')",
                                  (S["open"],)).lastrowid
                bad = db.execute("INSERT INTO face(media_id, x, y, w, h, source) VALUES (?, .9, .1, .1, .1, 'rejected')",
                                 (S["open"],)).lastrowid
            faces = {f["id"]: f for f in json.loads(call(MAIN_PORT, "GET", f"/api/item/{S['open']}")[2])["faces"]}
            self.assertNotIn(bad, faces)                                  # "not a face" stays out
            self.assertEqual((faces[auto]["name"], faces[auto]["auto"]), ("Unnamed 1", 1))
            self.assertEqual((faces[free]["person_id"], faces[free]["name"]), (None, None))
        finally:
            with db:
                db.execute("DELETE FROM face WHERE id IN (?, ?, ?)", (auto, free, bad))
                db.execute("DELETE FROM person WHERE id = ?", (gid,))
            db.close()
        hid = json.loads(call(MAIN_PORT, "GET", f"/api/item/{S['id']}")[2])
        self.assertEqual([f["id"] for f in hid["faces"]], [S["face"]])  # the Mac may see a hidden photo's faces

    def test_mac_may_open_hidden_items(self):
        it = json.loads(call(MAIN_PORT, "GET", f"/api/item/{S['id']}")[2])
        self.assertTrue(it["hidden"])
        self.assertEqual(it["copies"], [p for p in it["copies"] if ".photolib-hidden" in p])
        self.assertEqual(len(it["copies"]), 1)
        self.assertEqual(call(MAIN_PORT, "GET", f"/original/{S['id']}")[0], 200)
        self.assertEqual(call(MAIN_PORT, "GET", f"/face/{S['face']}.webp")[0], 200)


class GuestPhone(unittest.TestCase):
    def setUp(self):
        st, _, body = call(MAIN_PORT, "POST", "/api/phone/connect", {})
        self.assertEqual(st, 200, body)
        token = json.loads(body)["url"].split("?t=")[1]
        st, h, _ = call(PHONE_PORT, "GET", f"/?t={token}")
        self.c = {"Cookie": h["Set-Cookie"].split(";")[0]}

    def tearDown(self):
        call(MAIN_PORT, "POST", "/api/phone/disconnect", {})

    def test_views(self):
        for path in ["/api/timeline", "/api/timeline?fav=1", "/api/folders", "/api/albums", "/api/memories",
                     "/api/state", f"/api/albums/{S['album']}"]:
            st, _, body = call(PHONE_PORT, "GET", path, headers=self.c)
            self.assertEqual(st, 200, path)
            Leaks.assert_clean(self, path, body, media=not path.startswith("/api/albums"))

    def test_state_hides_the_hidden_count(self):
        st = json.loads(call(PHONE_PORT, "GET", "/api/state", headers=self.c)[2])
        self.assertIsNone(st["hidden"])

    def test_item_faces_read_only(self):
        it = json.loads(call(PHONE_PORT, "GET", f"/api/item/{S['open']}", headers=self.c)[2])
        self.assertEqual([f["id"] for f in it["faces"]], [S["open_face"]])
        self.assertEqual(call(PHONE_PORT, "POST", "/api/people/name", {"faces": [S["open_face"]], "name": "X"},
                              headers=self.c)[0], 403)
        self.assertEqual(call(PHONE_PORT, "POST", "/api/people/reject", {"faces": [S["open_face"]]}, headers=self.c)[0], 403)

    def test_ids_answer_not_found(self):
        for mid in (S["id"], S["copy"]):
            for path in (f"/api/item/{mid}", f"/original/{mid}", f"/share/{mid}.jpg"):
                self.assertEqual(call(PHONE_PORT, "GET", path, headers=self.c)[0], 404, path)
        self.assertEqual(call(PHONE_PORT, "GET", f"/face/{S['face']}.webp", headers=self.c)[0], 404)
        self.assertEqual(call(PHONE_PORT, "GET", f"/face/{S['open_face']}.webp", headers=self.c)[0], 200)
        self.assertEqual(call(PHONE_PORT, "GET", f"/api/item/{S['open']}", headers=self.c)[0], 200)
        for path, body in (("/api/rate", {"id": S["id"], "favourite": False}),
                           ("/api/rotate", {"id": S["id"], "delta": 90}),
                           ("/api/rate", {"ids": [S["open"], S["id"]], "favourite": False}),   # batch: one hidden id refuses all
                           ("/api/rotate", {"ids": [S["open"], S["id"]], "delta": 90})):
            self.assertEqual(call(PHONE_PORT, "POST", path, body, headers=self.c)[0], 404, path)
        db = P.db.connect()
        try:
            r = db.execute("SELECT favourite, rotation FROM media WHERE id=?", (S["id"],)).fetchone()
            self.assertEqual((r[0], r[1] or 0), (1, 0))                   # untouched
        finally:
            db.close()
        st, _, body = call(PHONE_PORT, "POST", "/api/albums/add", {"id": S["album"], "ids": [S["id"]]}, headers=self.c)
        self.assertEqual(st, 400, body)
        st, _, body = call(PHONE_PORT, "POST", "/api/albums/remove", {"id": S["album"], "ids": [S["id"]]}, headers=self.c)
        self.assertEqual(json.loads(body)["removed"], 0)
        st, _, body = call(PHONE_PORT, "POST", "/api/albums/create", {"name": "x", "ids": [S["id"]]}, headers=self.c)
        self.assertEqual(st, 400, body)

    def test_hidden_view_and_actions_are_refused(self):
        self.assertEqual(call(PHONE_PORT, "GET", "/api/hidden", headers=self.c)[0], 403)
        for path in ("/api/hide", "/api/unhide"):
            self.assertEqual(call(PHONE_PORT, "POST", path, {"ids": [S["open"]]}, headers=self.c)[0], 403, path)

    def test_trashed_while_hidden_stays_secret(self):
        db = P.db.connect()
        try:
            t = P.organize.trash(db, [S["copy"]])
            try:
                self.assertEqual(call(PHONE_PORT, "GET", f"/original/{S['copy']}", headers=self.c)[0], 404)
            finally:
                P.organize.undo(db, t["batch"])
        finally:
            db.close()


class Moves(unittest.TestCase):
    def test_move_skips_hidden_files(self):
        db = P.db.connect()
        try:
            r = P.organize.move(db, [S["id"]], "Photos/organised/2024/2024-05-01 Goa")
            self.assertEqual(r["moved"], 0)
            self.assertTrue(P.organize.in_hidden(db.execute("SELECT rel_path FROM media WHERE id=?",
                                                            (S["id"],)).fetchone()[0]))
        finally:
            db.close()


class Caches(unittest.TestCase):
    def test_stories_cache_key_changes_on_hide_and_unhide(self):
        import photolib.stories as st
        db = P.db.connect()
        try:
            k0 = st._state_key(db, None)
            r = P.organize.hide(db, [S["open"]])
            k1 = st._state_key(db, None)
            P.organize.undo(db, r["batch"])
            self.assertNotEqual(k0, k1)
            self.assertEqual(st._state_key(db, None), k0)
        finally:
            db.close()


class NoOldPredicate(unittest.TestCase):
    def test_every_query_chose_present_or_visible(self):
        """organize.LIVE is gone: every query says PRESENT (hidden included) or VISIBLE (what people see)."""
        bad = []
        for p in sorted((REAL_APP / "photolib").glob("*.py")):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\bLIVE\b", line):
                    bad.append(f"{p.name}:{n}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
