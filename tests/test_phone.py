"""Connect Phone, on a throwaway sandbox volume (never the real library). Both listeners run in-process
on 127.0.0.1; the phone listener is told its "LAN address" is 127.0.0.1 so Host checks work as on a network.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest

import legacy_config
from unittest import mock
from http.server import ThreadingHTTPServer
from pathlib import Path

REAL_APP = Path(__file__).resolve().parents[1]
MAIN_PORT = 21765 + os.getpid() % 500
PHONE_PORT = MAIN_PORT + 500
SB = None
P = None
_saved = None
_main = None


def jpeg_bytes(seed):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (seed * 40 % 256, 90, 10)).save(b, "JPEG")
    return b.getvalue()


def setUpModule():
    global SB, P, _saved, _main
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-phone-"))
    legacy_config.write(SB / "photolib")       # the dumps / hand-made folders these tests use
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    (SB / "Photos/camera_dump/A").mkdir(parents=True)
    (SB / "Photos/camera_dump/A/IMG_0001.jpg").write_bytes(jpeg_bytes(1))
    (SB / "Photos/Travel").mkdir(parents=True)
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.phone, photolib.scan, photolib.server, photolib.upload
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real SSD
    P = photolib
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(P.db.connect(), "Photos", workers=1)
    P.upload.ensure_inbox()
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


def call(port, method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    if body is not None and "Content-Type" not in h and not path.startswith("/api/upload"):
        h["Content-Type"] = "application/json"
    c.request(method, path, body=json.dumps(body).encode() if isinstance(body, dict) else body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, dict(r.getheaders()), data


# Everything a phone may never do, whatever its role.
MAC_ONLY = ("/api/shutdown", "/api/rescan", "/api/reveal", "/api/export", "/api/phone/connect", "/api/phone/disconnect",
            "/api/phone/code", "/api/client/bye")
MAC_ONLY_GET = ("/api/shutdown/status", "/api/client?tab=abcdefgh", "/api/vaults", "/api/phone")
# What an Admin may do and a Guest may not: all journaled, all undoable.
GUEST_REFUSED = ("/api/move", "/api/undo", "/api/trash", "/api/restore", "/api/organised/approve",
                 "/api/organised/unapprove", "/api/organised/edit", "/api/organised/undated", "/api/organised/dupes/trash",
                 "/api/organised/empty/remove", "/api/organised/empty/undo", "/api/people/name", "/api/people/merge")
ADMIN_GET = ("/api/organised", "/api/trash", "/api/organised/dupes", "/api/organised/undated", "/api/organised/approvals",
             "/api/organised/empty")


class Phone(unittest.TestCase):
    def setUp(self):
        st, _, body = call(MAIN_PORT, "POST", "/api/phone/connect", {})
        self.assertEqual(st, 200, body)
        self.st = json.loads(body)
        self.token = self.st["url"].split("?t=")[1]

    def tearDown(self):
        call(MAIN_PORT, "POST", "/api/phone/disconnect", {})

    def session(self):
        st, h, body = call(PHONE_PORT, "GET", f"/?t={self.token}")
        self.assertEqual(st, 200)                       # a page that moves itself to /, not a redirect (Android Chrome)
        self.assertIn(b"location.replace('/')", body)
        cookie = h["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return {"Cookie": cookie.split(";")[0]}

    def admin_session(self):
        """An Admin session, as if on a home network (the tests run on 127.0.0.1, which isn't 'private')."""
        st, _, body = call(MAIN_PORT, "POST", "/api/phone/code", {"role": "admin"})
        self.assertEqual(st, 200, body)
        token = json.loads(body)["admin_url"].split("?t=")[1]
        st, h, _ = call(PHONE_PORT, "GET", f"/?t={token}")
        self.assertEqual(st, 200)
        return token, {"Cookie": h["Set-Cookie"].split(";")[0]}

    def test_status_and_qr_url(self):
        self.assertEqual((self.st["on"], self.st["ip"], self.st["port"], self.st["private"]), (True, "127.0.0.1", PHONE_PORT, False))
        self.assertTrue(self.st["url"].startswith(f"http://127.0.0.1:{PHONE_PORT}/?t="))
        self.assertGreaterEqual(len(self.token), 40)

    def test_nothing_without_a_session(self):
        self.assertEqual(call(PHONE_PORT, "GET", "/")[0], 403)          # the page: "Not connected … scan the code"
        for path in ("/api/timeline", "/api/state", "/web/photos.js", f"/thumb/{'a' * 64}.webp", "/original/1"):
            st, h, body = call(PHONE_PORT, "GET", path)                  # P1.6: a 401 the page turns into one screen
            self.assertEqual((st, h.get("X-Photolib-Session")), (401, "expired"), path)
            self.assertNotIn(b"Photos", body)                            # nothing about the library
        st, _, body = call(PHONE_PORT, "GET", "/?t=wrong")
        self.assertEqual(st, 403)
        self.assertIn(b"expired", body)
        self.assertEqual(call(PHONE_PORT, "GET", "/api/timeline", headers={"Cookie": "photolib_phone=made-up"})[0], 401)
        self.assertEqual(call(PHONE_PORT, "POST", "/api/upload?name=a.jpg", jpeg_bytes(5), {"X-Photolib-Upload": "1"})[0], 401)

    def test_upload_progress_is_lightweight_and_session_only(self):
        path = "/api/upload/progress"
        self.assertEqual(call(PHONE_PORT, "GET", path)[0], 401)
        session = self.session()
        queue = mock.Mock(state={"pending": 3, "stage": "optimise"})
        with mock.patch.object(P.server, "IMPORTER", queue), mock.patch.object(P.server, "db", side_effect=AssertionError):
            status, _, body = call(PHONE_PORT, "GET", path, headers=session)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {"import": queue.state})

    def test_allowlist(self):
        c = self.session()
        st, _, body = call(PHONE_PORT, "GET", "/api/state", headers=c)
        self.assertEqual((st, json.loads(body)["session"]), (200, "phone"))
        for path in ("/", "/web/photos.js", "/web/mobile.js", "/api/timeline", "/api/folders", "/api/item/1",
                     "/original/1", "/api/memories", "/api/albums", "/api/people"):
            self.assertEqual(call(PHONE_PORT, "GET", path, headers=c)[0], 200, path)
        # Search is allowed; without a CLIP index it still answers (names, filters, text), never 403.
        self.assertNotEqual(call(PHONE_PORT, "GET", "/api/search?q=x", headers=c)[0], 403)
        self.assertNotEqual(call(PHONE_PORT, "GET", "/face/1.webp", headers=c)[0], 403)
        for path in ("/api/organised", "/api/trash", "/api/phone", "/api/organised/dupes", "/api/organised/undated",
                     "/web/.hidden", "/api/export/x", "/face/x.webp", "/api/people/x"):
            self.assertEqual(call(PHONE_PORT, "GET", path, headers=c)[0], 403, path)
        for path in GUEST_REFUSED + MAC_ONLY:
            self.assertEqual(call(PHONE_PORT, "POST", path, {"ids": [1], "dest": "Photos/Inbox"}, headers=c)[0],
                             403, path)
        for path in MAC_ONLY_GET:                       # Quit's status and the desktop-tab stream: Mac only
            self.assertEqual(call(PHONE_PORT, "GET", path, headers=c)[0], 403, path)
        self.assertEqual(call(MAIN_PORT, "GET", "/api/state")[0], 200)            # the main server is fine
        self.assertEqual(json.loads(call(MAIN_PORT, "GET", "/api/state")[2])["session"], "local")

    def test_memory_preferences_are_desktop_only(self):
        db = P.db.connect()
        try:
            with db:
                pid = db.execute("INSERT INTO person(name) VALUES ('Test person')").lastrowid
            path = f"/api/people/{pid}"
            url = "/api/people/preferences"
            data = {"id": pid, "changes": {"relation": "Friend", "closeness": "Close"}}
            self.assertEqual(call(MAIN_PORT, "POST", url, data)[0], 200)
            guest = self.session()
            self.assertEqual(call(PHONE_PORT, "POST", url, {"id": pid, "changes": {"relation": "Other"}}, headers=guest)[0], 403)
            payload = json.loads(call(PHONE_PORT, "GET", path, headers=guest)[2])
            self.assertNotIn("preferences", payload["person"])
            self.assertNotIn("relations", payload)
            local = json.loads(call(MAIN_PORT, "GET", path)[2])
            self.assertEqual(local["person"]["preferences"]["relation"], "Friend")
        finally:
            with db:
                db.execute("DELETE FROM person WHERE name='Test person'")
            db.close()

    def test_phone_gets_the_mobile_shell(self):
        c = self.session()
        for path in ("/", "/index.html"):
            st, _, body = call(PHONE_PORT, "GET", path, headers=c)
            self.assertEqual(st, 200)
            self.assertIn(b'src="/web/mobile.js"', body, path)
        body = call(MAIN_PORT, "GET", "/")[2]                                   # the Mac keeps the desktop page
        self.assertIn(b'src="/web/phone.js"', body)
        self.assertNotIn(b"mobile.js", body)

    def test_guest_curates_in_the_database_only(self):
        c = self.session()
        st, _, body = call(PHONE_PORT, "GET", "/api/state", headers=c)
        self.assertEqual(json.loads(body)["role"], "guest")
        self.assertEqual(json.loads(call(MAIN_PORT, "GET", "/api/state")[2])["role"], None)
        self.assertEqual(call(PHONE_PORT, "POST", "/api/rate", {"id": 1, "favourite": 1}, headers=c)[0], 200)
        self.assertEqual(call(PHONE_PORT, "POST", "/api/rate", {"id": 1, "favourite": 0}, headers=c)[0], 200)
        st, _, body = call(PHONE_PORT, "POST", "/api/albums/create", {"name": "From the couch"}, headers=c)
        self.assertEqual(st, 200, body)
        aid = json.loads(body).get("id") or json.loads(body).get("album", {}).get("id")
        if aid:
            self.assertEqual(call(PHONE_PORT, "POST", "/api/albums/delete", {"id": aid}, headers=c)[0], 200)
        for path in ADMIN_GET:
            self.assertEqual(call(PHONE_PORT, "GET", path, headers=c)[0], 403, path)
        # Undo of a Best of remove works for a Guest; putting back an occasion album's folders doesn't (taking them
        # out is admin only too). Automatic albums can be opened (404 here: too few photos for any to exist).
        self.assertEqual(call(PHONE_PORT, "POST", "/api/albums/restore", {"id": "best-2025", "undo": [1]},
                              headers=c)[0], 200)
        self.assertEqual(call(PHONE_PORT, "POST", "/api/albums/restore", {"undo": []}, headers=c)[0], 403)
        for path in ("/api/albums/occ-dashain", "/api/albums/family", "/api/albums/grow-3"):
            self.assertNotEqual(call(PHONE_PORT, "GET", path, headers=c)[0], 403, path)

    def test_admin_code_needs_a_private_network(self):
        st, _, body = call(MAIN_PORT, "POST", "/api/phone/code", {"role": "admin"})     # 127.0.0.1 isn't private
        self.assertEqual(st, 400)
        self.assertIn("home-network", json.loads(body)["error"])
        self.assertIsNone(json.loads(body)["admin_url"])
        st, _, body = call(MAIN_PORT, "POST", "/api/phone/connect", {"role": "admin"})  # Connect still gives a Guest code
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["url"] and json.loads(body)["error"])
        self.assertEqual(call(MAIN_PORT, "POST", "/api/phone/code", {"role": "boss"})[0], 400)

    def test_admin_code_works_once(self):
        with mock.patch.object(P.phone, "is_private", lambda ip: True):
            guest = self.session()
            token, c = self.admin_session()
            st, _, body = call(PHONE_PORT, "GET", f"/?t={token}")                   # spent
            self.assertEqual(st, 403)
            self.assertIn(b"already used", body)
            self.assertEqual(json.loads(call(PHONE_PORT, "GET", "/api/state", headers=c)[2])["role"], "admin")
            st = json.loads(call(MAIN_PORT, "GET", "/api/phone")[2])
            self.assertEqual((st["guests"], st["admins"], st["admin_url"]), (1, 1, None))
            for path in ADMIN_GET:
                self.assertEqual(call(PHONE_PORT, "GET", path, headers=c)[0], 200, path)
            for path in GUEST_REFUSED:                    # reaches the real handler: anything but a 403
                self.assertNotEqual(call(PHONE_PORT, "POST", path, {"ids": []}, headers=c)[0], 403, path)
            for path in MAC_ONLY:
                self.assertEqual(call(PHONE_PORT, "POST", path, {}, headers=c)[0], 403, path)
            for path in MAC_ONLY_GET:
                self.assertEqual(call(PHONE_PORT, "GET", path, headers=c)[0], 403, path)
            # A new Admin code doesn't end anyone's session, and the old unscanned one stops working.
            t1 = json.loads(call(MAIN_PORT, "POST", "/api/phone/code", {"role": "admin"})[2])["admin_url"]
            t2 = json.loads(call(MAIN_PORT, "POST", "/api/phone/code", {"role": "admin"})[2])["admin_url"]
            self.assertNotEqual(t1, t2)
            self.assertEqual(call(PHONE_PORT, "GET", "/?t=" + t1.split("?t=")[1])[0], 403)
            self.assertEqual(call(PHONE_PORT, "GET", "/api/state", headers=guest)[0], 200)
            self.assertEqual(call(PHONE_PORT, "GET", "/api/state", headers=c)[0], 200)

    def test_disconnect_is_bounded_and_closes_open_connections(self):
        """A phone's keep-alive connection must not keep the listener (or Quit) waiting: Disconnect shuts it."""
        c = self.session()
        conn = http.client.HTTPConnection("127.0.0.1", PHONE_PORT, timeout=10)
        conn.request("GET", "/api/state", headers={"Host": f"127.0.0.1:{PHONE_PORT}", **c})
        r = conn.getresponse()
        r.read()
        self.assertEqual(r.status, 200)                 # HTTP/1.1: the socket stays open, its thread waits on it
        t0 = time.time()
        self.assertTrue(P.server.PHONE.disconnect())
        self.assertLess(time.time() - t0, 2)
        self.assertFalse(P.server.PHONE.on)
        conn.sock.settimeout(3)
        self.assertEqual(conn.sock.recv(1), b"")        # closed by the server, not left dangling
        conn.close()
        with self.assertRaises(OSError):                # the port is free again
            socket.create_connection(("127.0.0.1", PHONE_PORT), timeout=1).close()

    def test_admin_code_lapses_and_refuses_public_addresses(self):
        with mock.patch.object(P.phone, "is_private", lambda ip: True):
            url = json.loads(call(MAIN_PORT, "POST", "/api/phone/code", {"role": "admin"})[2])["admin_url"]
        token = url.split("?t=")[1]
        self.assertEqual(call(PHONE_PORT, "GET", f"/?t={token}")[0], 403)   # from a public address: refused …
        with mock.patch.object(P.phone, "is_private", lambda ip: True):
            st, h, _ = call(PHONE_PORT, "GET", f"/?t={token}")              # … and not spent by that
            self.assertEqual(st, 200)
            c = {"Cookie": h["Set-Cookie"].split(";")[0]}
            self.assertEqual(call(PHONE_PORT, "GET", "/api/trash", headers=c)[0], 200)
        self.assertEqual(call(PHONE_PORT, "GET", "/api/trash", headers=c)[0], 401)   # the session too (no role)
        with mock.patch.object(P.phone, "is_private", lambda ip: True):
            url = json.loads(call(MAIN_PORT, "POST", "/api/phone/code", {"role": "admin"})[2])["admin_url"]
            P.server.PHONE.admin = (P.server.PHONE.admin[0], time.time() - 1)        # nobody scanned it in time
            self.assertEqual(call(PHONE_PORT, "GET", "/?t=" + url.split("?t=")[1])[0], 403)
            self.assertIsNone(json.loads(call(MAIN_PORT, "GET", "/api/phone")[2])["admin_url"])

    def test_admin_uploads_anywhere_guest_only_into_inbox(self):
        g = self.session()
        hdr = {"X-Photolib-Upload": "1", "Content-Type": "application/octet-stream"}
        self.assertEqual(call(PHONE_PORT, "POST", "/api/upload?dest=Photos/Travel&name=g.jpg", jpeg_bytes(7),
                              {**g, **hdr})[0], 403)
        self.assertEqual(call(PHONE_PORT, "POST", "/api/mkdir", {"parent": "Photos", "name": "g"}, g)[0], 403)
        with mock.patch.object(P.phone, "is_private", lambda ip: True):
            _, c = self.admin_session()
            st, _, body = call(PHONE_PORT, "POST", "/api/mkdir", {"parent": "Photos", "name": "Couch"}, c)
            self.assertEqual(st, 200, body)
            st, _, body = call(PHONE_PORT, "POST", "/api/upload?dest=Photos/Couch&name=a.jpg", jpeg_bytes(8),
                               {**c, **hdr})
            self.assertEqual(st, 200, body)
        (SB / "Photos/Couch/a.jpg").unlink(missing_ok=True)

    def test_upload_and_mkdir_only_inside_inbox(self):
        c = self.session()
        up = {**c, "X-Photolib-Upload": "1"}
        st, _, body = call(PHONE_PORT, "POST", "/api/upload?name=IMG_P1.jpg", jpeg_bytes(7), up)
        self.assertEqual((st, json.loads(body)["path"]), (200, "Photos/Inbox/IMG_P1.jpg"))
        for dest in ("Photos/Travel", "Photos", "Photos/Inbox/../Travel",
                     "Photos/.photolib-trash", "Photos/Inboxer"):
            self.assertEqual(call(PHONE_PORT, "POST", f"/api/upload?name=x.jpg&dest={dest}", jpeg_bytes(8), up)[0], 403, dest)
        st, _, body = call(PHONE_PORT, "POST", "/api/mkdir", {"parent": "Photos/Inbox", "name": "From phone"}, c)
        self.assertEqual((st, json.loads(body)["path"]), (200, "Photos/Inbox/From phone"))
        for parent in ("Photos", "Photos/Travel", "Photos/Inbox/../Travel"):
            self.assertEqual(call(PHONE_PORT, "POST", "/api/mkdir", {"parent": parent, "name": "x"}, c)[0], 403, parent)
        self.assertEqual(call(PHONE_PORT, "POST", "/api/mkdir", b"parent=x", {**c, "Content-Type": "text/plain"})[0], 403)
        (SB / "Photos/Inbox/IMG_P1.jpg").unlink()
        (SB / "Photos/Inbox/From phone").rmdir()

    def test_host_and_origin(self):
        c = self.session()
        self.assertEqual(call(PHONE_PORT, "GET", "/api/timeline", headers=c, host="evil.example")[0], 403)
        self.assertEqual(call(PHONE_PORT, "POST", "/api/mkdir", {"parent": "Photos/Inbox", "name": "y"},
                              {**c, "Origin": "http://evil.example"})[0], 403)
        # The main server still takes changes only for its own host, never the phone's address.
        self.assertEqual(call(MAIN_PORT, "POST", "/api/mkdir", {"parent": "Photos", "name": "z"},
                              host=f"192.168.1.5:{MAIN_PORT}")[0], 403)

    def test_paused_video_outlives_the_idle_timeout(self):
        """A paused video stops reading: the connection must still be there when it plays on, while a phone that
        sends nothing at all is dropped as before."""
        big = SB / "paused.mp4"
        with open(big, "wb") as f:
            f.truncate(64 << 20)
        ph = P.phone
        class H(P.server.Handler):
            def do_GET(self):
                self.send_file(big, "video/mp4", ranges=True)
        srv = ph._Listener(("127.0.0.1", 0), H, 0.5)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with socket.create_connection(srv.server_address, timeout=10) as c:
                c.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nRange: bytes=0-\r\n\r\n")
                got = len(c.recv(1 << 16))
                time.sleep(1.5)                         # paused for three idle timeouts
                while got < 64 << 20:
                    d = c.recv(1 << 20)
                    self.assertTrue(d, f"cut off after {got} bytes")
                    got += len(d)
                while got < (64 << 20) + 1 and c.recv(1 << 16):     # rest of the headers, then the idle drop
                    pass
        finally:
            srv.shutdown()
            srv.server_close()
            big.unlink()

    def test_disconnect_and_reconnect_end_old_sessions(self):
        c, old = self.session(), self.token
        call(MAIN_PORT, "POST", "/api/phone/disconnect", {})
        with self.assertRaises(OSError):
            call(PHONE_PORT, "GET", "/api/timeline", headers=c)                   # nothing listens any more
        st, _, body = call(MAIN_PORT, "POST", "/api/phone/connect", {})          # the port is free again
        self.assertEqual(st, 200)
        self.token = json.loads(body)["url"].split("?t=")[1]
        self.assertNotEqual(self.token, old)
        self.assertEqual(call(PHONE_PORT, "GET", "/api/timeline", headers=c)[0], 401)   # P1.6: "scan again" screen
        self.assertEqual(call(PHONE_PORT, "GET", f"/?t={old}")[0], 403)
        self.session()

    def test_port_in_use(self):
        call(MAIN_PORT, "POST", "/api/phone/disconnect", {})
        blocker = socket.socket()
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # past TIME_WAIT, like the listener
        blocker.bind(("127.0.0.1", PHONE_PORT))
        blocker.listen()
        try:
            st, _, body = call(MAIN_PORT, "POST", "/api/phone/connect", {})
            self.assertEqual(st, 409)
            self.assertIn(f"Port {PHONE_PORT} is in use", json.loads(body)["error"])
            self.assertEqual(call(MAIN_PORT, "GET", "/api/state")[0], 200)        # the main server keeps running
        finally:
            blocker.close()
        self.assertEqual(call(MAIN_PORT, "POST", "/api/phone/connect", {})[0], 200)

    def test_idle_timeout(self):
        ph = P.server.PHONE
        ph.idle_s = 1
        try:
            ph.connect()
            for _ in range(50):
                if not ph.on:
                    break
                time.sleep(0.1)
            self.assertFalse(ph.on)
            ph.connect()                                                          # right away: the port is free again
        finally:
            ph.idle_s = P.phone.IDLE_S

    def test_private_addresses(self):
        for ip in ("192.168.1.5", "10.0.0.9", "172.20.10.2", "172.16.0.1", "172.31.255.254"):
            self.assertTrue(P.phone.is_private(ip), ip)
        for ip in ("8.8.8.8", "172.32.0.1", "100.64.0.1", "nonsense"):
            self.assertFalse(P.phone.is_private(ip), ip)


if __name__ == "__main__":
    unittest.main()


class PhoneExpiredPage(unittest.TestCase):
    """P1.6: the phone page turns the 401 into one "scan the code again" screen, for fetches and uploads alike."""
    def test_page_watches_fetch_and_uploads(self):
        js = (Path(__file__).resolve().parent.parent / "web" / "mobile.js").read_text()
        self.assertIn('status === 401 && header === "expired"', js)
        self.assertIn('r.headers.get("X-Photolib-Session")', js)
        self.assertIn('XMLHttpRequest.prototype.send', js)
        self.assertIn("Scan the QR code on the computer again", js)
