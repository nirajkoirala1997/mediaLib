"""Personal: the password-locked tier. While locked it shows up nowhere, on any client, Mac included.

A sandbox library with a real server and a Connect Phone listener. One photo (an exact copy in another folder, a
face named "Asha", an album, OCR text and a favourite) is put in Personal. Every view is searched for its id, hash
and path while locked; every media URL answers 404. Unlocked, Personal answers are no-store with no ETag.
Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import legacy_config

REAL_APP = Path(__file__).resolve().parents[1]
MAIN_PORT = 23765 + os.getpid() % 500
PHONE_PORT = MAIN_PORT + 500
PW = "correct horse"
SB = P = _saved = _main = None
S = {}


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (96, 72), (seed * 40 % 256, seed * 70 % 256, 30)).save(path, "JPEG")


def call(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = {"Host": f"127.0.0.1:{port}", **(headers or {})}
    if body is not None:
        h["Content-Type"] = "application/json"
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, data


def cookie_of(h):
    return {"Cookie": h["set-cookie"].split(";")[0]}


def setUpModule():
    global SB, P, _saved, _main
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-personal-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    lib = SB / "Photos"
    jpeg(lib / "organised/2024/2024-05-01 Goa/PRIVATE.jpg", 1)
    (lib / "organised/2024/2024-05-02 Goa").mkdir(parents=True)
    shutil.copy2(lib / "organised/2024/2024-05-01 Goa/PRIVATE.jpg", lib / "organised/2024/2024-05-02 Goa/private_copy.jpg")
    for i in range(2, 9):
        jpeg(lib / f"organised/2024/2024-05-01 Goa/OPEN_{i}.jpg", i)
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.albums, photolib.db, photolib.organize, photolib.people, photolib.personal, photolib.phone  # noqa
    import photolib.scan, photolib.server, photolib.upload  # noqa
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real SSD
    P = photolib
    P.people.BACKGROUND = False
    db = P.db.connect()
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(db, "Photos", workers=1)
        P.scan.derive(db, workers=1)
    q = lambda name: db.execute("SELECT id, content_hash FROM media WHERE rel_path LIKE ?", (f"%/{name}",)).fetchone()
    S["id"], S["hash"] = q("PRIVATE.jpg")
    S["copy"] = q("private_copy.jpg")[0]
    S["open"] = q("OPEN_2.jpg")[0]
    for i in range(3, 9):
        S[f"o{i}"] = q(f"OPEN_{i}.jpg")[0]
    with db:
        db.execute("UPDATE media SET favourite = 1, rating = 5 WHERE content_hash = ?", (S["hash"],))
        pid = db.execute("INSERT INTO person(name) VALUES ('Asha')").lastrowid
        S["face"] = db.execute("INSERT INTO face(media_id, x, y, w, h, person_id, source, score) "
                               "VALUES (?, .1, .1, .5, .5, ?, 'user', .99)", (S["id"], pid)).lastrowid
        db.execute("INSERT INTO face(media_id, x, y, w, h, person_id, source, score) "
                   "VALUES (?, .2, .2, .2, .2, ?, 'user', .5)", (S["open"], pid))
        rid = db.execute("INSERT INTO ocr_scan(content_hash, chars, at) VALUES (?, 12, 0)", (S["hash"],)).lastrowid
        db.execute("INSERT INTO ocr_text(rowid, text) VALUES (?, 'zanzibarlock receipt')", (rid,))
    S["album"] = P.albums.create_album(db, "Trip", [S["id"], S["open"]])["id"]
    P.personal.setup(db, PW, PW, "setup")            # a password exists; the setup session is never used again
    P.personal.lock_all()
    P.organize.hide(db, [S["id"]], target="personal")
    S["path"] = db.execute("SELECT rel_path FROM media WHERE id=?", (S["id"],)).fetchone()[0]
    assert P.organize.in_personal(S["path"]), S["path"]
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


def unlock(port=None, headers=None):
    st, h, body = call(port or MAIN_PORT, "POST", "/api/personal/unlock", {"password": PW}, headers=headers)
    assert st == 200, body
    c = cookie_of(h)
    if headers and "Cookie" in headers:                  # a phone keeps its own session cookie as well
        c = {"Cookie": headers["Cookie"] + "; " + c["Cookie"]}
    return c


def ids_in(obj):
    out = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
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


VIEWS = ["/api/timeline", "/api/timeline?fav=1", "/api/folders", "/api/albums", f"/api/albums/{{album}}",
         "/api/people", "/api/memories", "/api/state", "/api/hidden", "/api/trash", "/api/search?q=zanzibarlock",
         "/api/search?q=Asha", "/api/timeline?folder=Photos/organised/2024/2024-05-01%20Goa"]
MEDIA = ["/api/item/{id}", "/original/{id}", "/share/{id}.jpg", "/video/{id}.mp4", "/face/{face}.webp",
         "/thumb/{hash}.webp", "/prev/{hash}.webp", "/api/item/{copy}", "/original/{copy}"]


class Base(unittest.TestCase):
    def assert_clean(self, path, body):
        text = body.decode("utf-8", "replace")
        for bad in (S["hash"], "PRIVATE", "private_copy", ".photolib-personal", "zanzibarlock"):
            self.assertNotIn(bad, text, path)
        try:
            data = json.loads(body)
        except ValueError:
            return
        if isinstance(data, dict):
            data.pop("uploads", None)                         # transfer ids, not media ids
        if path.startswith("/api/people"):                   # person ids share numbers: check the face covers
            self.assertNotIn(S["face"], [p.get("cover") for p in data.get("people", [])], path)
        elif not path.startswith("/api/albums"):             # album ids share numbers with media ids
            self.assertFalse(ids_in(data) & {S["id"], S["copy"]}, path)

    def assert_locked_everywhere(self, port, headers=None):
        for v in VIEWS:
            path = v.format(album=S["album"])
            st, _, body = call(port, "GET", path, headers=headers)
            if port == PHONE_PORT and st == 403:              # a view this phone may not open at all
                continue
            self.assertIn(st, (200, 401, 404), (path, st, body))
            self.assert_clean(path, body)
        for m in MEDIA:
            path = m.format(**S)
            st, _, body = call(port, "GET", path, headers=headers)
            self.assertIn(st, (403, 404) if port == PHONE_PORT else (404,), (path, st))
            self.assert_clean(path, body)


class LockedMac(Base):
    def test_views_and_media_leak_nothing(self):
        self.assert_locked_everywhere(MAIN_PORT)

    def test_state_has_no_count(self):
        st = json.loads(call(MAIN_PORT, "GET", "/api/state")[2])
        self.assertEqual(st["personal"], {"configured": True, "unlocked": False})
        self.assertEqual(st["hidden"], 0)

    def test_personal_list_is_401_no_store(self):
        st, h, body = call(MAIN_PORT, "GET", "/api/personal")
        self.assertEqual((st, json.loads(body)), (401, {"locked": True}))
        self.assertEqual(h["cache-control"], "no-store")

    def test_writes_answer_not_found(self):
        for path, body in (("/api/rate", {"id": S["id"], "favourite": False}),
                           ("/api/rotate", {"ids": [S["open"], S["id"]], "delta": 90}),
                           ("/api/move", {"ids": [S["id"]], "dest": "Photos/organised"}),
                           ("/api/trash", {"ids": [S["id"]]}), ("/api/hide", {"ids": [S["id"]]}),
                           ("/api/unhide", {"ids": [S["id"]]}), ("/api/reveal", {"id": S["id"]}),
                           ("/api/export", {"ids": [S["id"]], "personal": True}),
                           ("/api/export/estimate", {"ids": [S["id"]], "personal": True})):
            st, _, b = call(MAIN_PORT, "POST", path, body)
            self.assertEqual(st, 404, (path, b))
        st, _, b = call(MAIN_PORT, "POST", "/api/hide", {"ids": [S["open"]], "target": "personal"})
        self.assertEqual(st, 401, b)
        db = P.db.connect()
        try:
            self.assertEqual(db.execute("SELECT rel_path FROM media WHERE id=?", (S["id"],)).fetchone()[0], S["path"])
        finally:
            db.close()

    def test_face_edits_answer_not_found(self):
        for path, body in (("/api/people/name", {"faces": [S["face"]], "name": "Probe"}),
                           ("/api/people/reject", {"faces": [S["face"]]})):
            self.assertEqual(call(MAIN_PORT, "POST", path, body)[0], 404, path)
        db = P.db.connect()
        try:
            r = db.execute("SELECT source FROM face WHERE id=?", (S["face"],)).fetchone()
            self.assertEqual(r[0], "user")                         # untouched
        finally:
            db.close()

    def test_album_add_drops_locked_ids(self):
        st, _, b = call(MAIN_PORT, "POST", "/api/albums/create", {"name": "Probe", "ids": [S["id"], S["open"]]})
        self.assertEqual(st, 200, b)
        alb = json.loads(call(MAIN_PORT, "GET", f"/api/albums/{json.loads(b)['id']}")[2])
        self.assertNotIn(S["id"], ids_in(alb))

    def test_people_counts_leave_personal_out(self):
        p = json.loads(call(MAIN_PORT, "GET", "/api/people")[2])
        self.assertEqual(p["faces"], 1)                         # only the open photo's face


class Unlocked(Base):
    def setUp(self):
        self.c = unlock()

    def tearDown(self):
        call(MAIN_PORT, "POST", "/api/personal/lock", {}, headers=self.c)

    def test_list_and_media_are_no_store(self):
        st, h, body = call(MAIN_PORT, "GET", "/api/personal", headers=self.c)
        self.assertEqual(st, 200, body)
        self.assertIn(S["id"], json.loads(body)["id"])
        self.assertEqual(h["cache-control"], "no-store")
        self.assertNotIn("etag", h)
        for m in MEDIA:
            if "video" in m:
                continue
            path = m.format(**S)
            st, h, _ = call(MAIN_PORT, "GET", path, headers=self.c)
            self.assertEqual(st, 200, path)
            self.assertEqual(h.get("cache-control"), "no-store", path)
            self.assertNotIn("etag", h, path)

    def test_state_count(self):
        st = json.loads(call(MAIN_PORT, "GET", "/api/state", headers=self.c)[2])
        self.assertEqual(st["personal"], {"configured": True, "unlocked": True, "count": 1})

    def test_lock_now_ends_the_cookie(self):
        call(MAIN_PORT, "POST", "/api/personal/lock", {}, headers=self.c)
        self.assertEqual(call(MAIN_PORT, "GET", f"/api/item/{S['id']}", headers=self.c)[0], 404)

    def test_still_out_of_public_views(self):
        for v in ("/api/timeline", "/api/albums", "/api/people", "/api/search?q=zanzibarlock", "/api/hidden"):
            st, _, body = call(MAIN_PORT, "GET", v, headers=self.c)
            self.assert_clean(v, body)

    def test_export_only_when_asked_from_personal(self):
        st, _, b = call(MAIN_PORT, "POST", "/api/export/estimate", {"ids": [S["id"]]}, headers=self.c)
        self.assertEqual(json.loads(b)["photos"], 0)
        st, _, b = call(MAIN_PORT, "POST", "/api/export/estimate", {"ids": [S["id"]], "personal": True}, headers=self.c)
        self.assertEqual(json.loads(b)["photos"], 1)


class Phones(Base):
    def session(self, url):
        st, h, _ = call(PHONE_PORT, "GET", "/?t=" + url.split("?t=")[1])
        return cookie_of(h)

    def tearDown(self):
        call(MAIN_PORT, "POST", "/api/phone/disconnect", {})

    def test_guest_never(self):
        st, _, body = call(MAIN_PORT, "POST", "/api/phone/connect", {})
        g = self.session(json.loads(body)["url"])
        self.assert_locked_everywhere(PHONE_PORT, g)
        self.assertIsNone(json.loads(call(PHONE_PORT, "GET", "/api/state", headers=g)[2])["personal"])
        st, _, _ = call(PHONE_PORT, "POST", "/api/personal/unlock", {"password": PW}, headers=g)
        self.assertEqual(st, 403)
        mac = unlock()                       # the Mac's unlock is no use to a phone
        try:
            both = {"Cookie": g["Cookie"] + "; " + mac["Cookie"]}
            self.assertIn(call(PHONE_PORT, "GET", f"/api/item/{S['id']}", headers=both)[0], (403, 404))
        finally:
            call(MAIN_PORT, "POST", "/api/personal/lock", {}, headers=mac)

    def test_admin_locked_then_unlocked_then_disconnected(self):
        with mock.patch.object(P.phone, "is_private", lambda ip: True):
            call(MAIN_PORT, "POST", "/api/phone/connect", {})
            st, _, body = call(MAIN_PORT, "POST", "/api/phone/code", {"role": "admin"})
            a = self.session(json.loads(body)["admin_url"])
            self.assert_locked_everywhere(PHONE_PORT, a)
            ac = unlock(PHONE_PORT, a)
            self.assertEqual(call(PHONE_PORT, "GET", f"/api/item/{S['id']}", headers=ac)[0], 200)
            st, h, body = call(PHONE_PORT, "GET", "/api/personal", headers=ac)
            self.assertEqual((st, h["cache-control"]), (200, "no-store"))
            mac_with_phone_token = {"Cookie": ac["Cookie"].split("; ")[1]}
            self.assertEqual(call(MAIN_PORT, "GET", f"/api/item/{S['id']}", headers=mac_with_phone_token)[0], 404)
            call(MAIN_PORT, "POST", "/api/phone/disconnect", {})
            self.assertFalse(P.personal.check(ac["Cookie"].split("; ")[1].split("=", 1)[1], a["Cookie"].split("=", 1)[1]))


class Auth(unittest.TestCase):
    def setUp(self):
        P.personal._fails.update(n=0, until=0.0)

    def tearDown(self):
        P.personal._fails.update(n=0, until=0.0)
        P.personal.clock = __import__("time").time

    def test_setup_only_once(self):
        st, _, b = call(MAIN_PORT, "POST", "/api/personal/setup", {"password": "abcd", "confirm": "abcd"})
        self.assertEqual(st, 400, b)

    def test_wrong_password_then_backoff(self):
        for _ in range(P.personal.FREE_TRIES - 1):
            self.assertEqual(call(MAIN_PORT, "POST", "/api/personal/unlock", {"password": "nope"})[0], 400)
        st, _, b = call(MAIN_PORT, "POST", "/api/personal/unlock", {"password": "nope"})
        self.assertEqual(st, 429)
        self.assertGreaterEqual(json.loads(b)["retry_after"], 30)
        st, _, _ = call(MAIN_PORT, "POST", "/api/personal/unlock", {"password": PW})    # right, but must wait
        self.assertEqual(st, 429)
        P.personal._fails["until"] = 0
        self.assertEqual(call(MAIN_PORT, "POST", "/api/personal/unlock", {"password": PW})[0], 200)
        P.personal.lock_all()

    def test_idle_expiry(self):
        c = unlock()
        t = __import__("time").time() + P.personal.IDLE_S + 1
        P.personal.clock = lambda: t
        self.assertEqual(call(MAIN_PORT, "GET", f"/api/item/{S['id']}", headers=c)[0], 404)

    def test_change_password(self):
        c = unlock()
        st, _, b = call(MAIN_PORT, "POST", "/api/personal/password",
                        {"current": "bad", "password": "new pass", "confirm": "new pass"}, headers=c)
        self.assertEqual(st, 400, b)
        st, h, b = call(MAIN_PORT, "POST", "/api/personal/password",
                        {"current": PW, "password": "new pass", "confirm": "new pass"}, headers=c)
        self.assertEqual(st, 200, b)
        self.assertEqual(call(MAIN_PORT, "GET", f"/api/item/{S['id']}", headers=c)[0], 404)   # old cookie dead
        c2 = cookie_of(h)
        self.assertEqual(call(MAIN_PORT, "GET", f"/api/item/{S['id']}", headers=c2)[0], 200)
        call(MAIN_PORT, "POST", "/api/personal/password",
             {"current": "new pass", "password": PW, "confirm": PW}, headers=c2)
        P.personal.lock_all()

    def test_password_is_not_stored(self):
        db = P.db.connect()
        try:
            rec = db.execute("SELECT value FROM meta WHERE key='personal_pw'").fetchone()[0]
        finally:
            db.close()
        self.assertNotIn(PW, rec)
        self.assertEqual(len(__import__("base64").b64decode(json.loads(rec)["salt"])), 16)


class Moves(unittest.TestCase):
    """Library <-> Hidden <-> Personal, un-hide, Undo; on their own photos."""
    def setUp(self):
        self.db = P.db.connect()

    def tearDown(self):
        self.db.close()

    def path(self, mid):
        return self.db.execute("SELECT rel_path FROM media WHERE id=?", (mid,)).fetchone()[0]

    def test_round_trip(self):
        o = P.organize
        mid, start = S["o3"], self.path(S["o3"])
        o.hide(self.db, [mid])
        self.assertTrue(o.in_hidden(self.path(mid)))
        r = o.hide(self.db, [mid], target="personal")
        self.assertTrue(o.in_personal(self.path(mid)), self.path(mid))
        self.assertTrue(self.path(mid).endswith(start[len("Photos"):]))           # inner path kept
        with self.assertRaises(o.Locked):
            o.undo(self.db, r["batch"], personal_ok=False)
        o.undo(self.db, r["batch"], personal_ok=True)
        self.assertTrue(o.in_hidden(self.path(mid)))
        o.hide(self.db, [mid], target="personal")
        o.hide(self.db, [mid], target="hidden")                                  # Personal -> Hidden
        self.assertTrue(o.in_hidden(self.path(mid)))
        o.hide(self.db, [mid], target="personal")
        o.unhide(self.db, [mid])                                                 # Personal -> where it began
        self.assertEqual(self.path(mid), start)
        self.assertTrue((P.db.VOLUME / start).is_file())

    def test_undo_over_http_needs_unlock(self):
        mid = S["o4"]
        r = P.organize.hide(self.db, [mid], target="personal")
        self.assertEqual(call(MAIN_PORT, "POST", "/api/undo", {"batch": r["batch"]})[0], 404)
        c = unlock()
        try:
            st, _, b = call(MAIN_PORT, "POST", "/api/undo", {"batch": r["batch"]}, headers=c)
            self.assertEqual(st, 200, b)
        finally:
            P.personal.lock_all()
        self.assertFalse(P.organize.in_personal(self.path(mid)))

    def test_trashed_personal_stays_out_of_trash_view(self):
        mid = S["o5"]
        P.organize.hide(self.db, [mid], target="personal")
        r = P.organize.trash(self.db, [mid])
        tl = json.loads(call(MAIN_PORT, "GET", "/api/trash")[2])
        self.assertNotIn(mid, tl["id"])
        self.assertNotIn(r["batch"], [b["batch"] for b in tl["batches"]])
        self.assertEqual(call(MAIN_PORT, "POST", "/api/restore", {"batch": r["batch"]})[0], 404)
        self.assertEqual(call(MAIN_PORT, "POST", "/api/trash/empty", {"batches": [r["batch"]], "files": 1})[0], 404)
        h = self.db.execute("SELECT content_hash FROM media WHERE id=?", (mid,)).fetchone()[0]
        self.assertEqual(call(MAIN_PORT, "GET", f"/thumb/{h}.webp")[0], 404)

    def test_upload_of_a_personal_duplicate(self):
        data = (P.db.VOLUME / S["path"]).read_bytes()
        out = P.upload.receive(self.db, io.BytesIO(data), len(data), P.upload.INBOX, "again.jpg")
        self.assertEqual(out["status"], "duplicate")
        self.assertIsNone(out["id"])
        self.assertIsNone(out["existing_path"])
        self.assertNotIn("personal", json.dumps(out))
        self.assertEqual(self.db.execute("SELECT count(*) FROM media WHERE content_hash=? AND "
                                         f"{P.organize.VISIBLE}", (S["hash"],)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
