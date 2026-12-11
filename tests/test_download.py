"""Download from the viewer. The original with its real name (?dl=1), and a JPEG copy any phone
opens (/share/<id>.jpg: HEIC too, turned as shown, no GPS). Guest and Admin phones may fetch both; no session may not.
On a throwaway sandbox volume, never the real library.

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
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import legacy_config

REAL_APP = Path(__file__).resolve().parents[1]
SB = None
P = None
_saved = None
_main = None
MAIN_PORT = PHONE_PORT = None
IDS = {}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _exif(orientation=None, gps=False):
    from PIL import Image
    ex = Image.Exif()
    ex[0x010F] = "TestCam"                              # Make
    ex[0x0132] = "2026:11:30 10:00:00"                  # DateTime
    if orientation:
        ex[0x0112] = orientation
    if gps:
        ex[0x8825] = {1: "N", 2: (27.0, 42.0, 0.0), 3: "E", 4: (85.0, 19.0, 0.0)}
    return ex.tobytes()


def setUpModule():
    global SB, P, _saved, _main, MAIN_PORT, PHONE_PORT
    from PIL import Image
    import pillow_heif
    pillow_heif.register_heif_opener()
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-download-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    d = SB / "Photos/camera_dump/A"
    d.mkdir(parents=True)
    # 64 x 48 stored, EXIF says "turn 90° clockwise": shown 48 x 64. Carries GPS, which the copy must drop.
    Image.new("RGB", (64, 48), (200, 30, 30)).save(d / "IMG_0001.jpg", "JPEG", exif=_exif(orientation=6, gps=True))
    Image.new("RGB", (80, 40), (30, 200, 30)).save(d / "IMG_0002.HEIC", "HEIF")
    Image.new("RGBA", (20, 10), (0, 0, 255, 0)).save(d / "Party é ✓.png", "PNG")       # transparent, non-ASCII name
    (d / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 200)
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.phone, photolib.scan, photolib.server
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real SSD
    P = photolib
    con = P.db.connect()
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(con, "Photos", workers=1)
    for rid, rel in con.execute("SELECT id, rel_path FROM media"):
        IDS[os.path.basename(rel)] = rid
    con.close()
    assert len(IDS) == 4, IDS
    s = P.server
    MAIN_PORT, PHONE_PORT = _free_port(), _free_port()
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


def get(port, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, data


def post(port, path, body):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("POST", path, body=json.dumps(body).encode(),
              headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, json.loads(data)


def jpeg(data):
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


class OnTheMac(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(P.server.CACHE / "share", ignore_errors=True)
        con = P.db.connect()
        with con:
            con.execute("UPDATE media SET rotation = 0")
        con.close()

    def test_original_downloads_under_its_real_name(self):
        i = IDS["IMG_0001.jpg"]
        st, h, body = get(MAIN_PORT, f"/original/{i}?dl=1")
        self.assertEqual(st, 200)
        self.assertEqual(h["content-disposition"], "attachment; filename=\"IMG_0001.jpg\"; filename*=UTF-8''IMG_0001.jpg")
        self.assertEqual(body, (SB / "Photos/camera_dump/A/IMG_0001.jpg").read_bytes())    # the file as it is
        st, h, _ = get(MAIN_PORT, f"/original/{i}")
        self.assertNotIn("content-disposition", h)      # without ?dl=1 the viewer still shows it inline
        st, h, body = get(MAIN_PORT, f"/original/{IDS['clip.mp4']}?dl=1")
        self.assertEqual((st, h["content-type"]), (200, "video/mp4"))
        self.assertIn('filename="clip.mp4"', h["content-disposition"])
        st, h, _ = get(MAIN_PORT, f"/original/{IDS['Party é ✓.png']}?dl=1")
        self.assertEqual(h["content-disposition"],
                         "attachment; filename=\"Party _ _.png\"; filename*=UTF-8''Party%20%C3%A9%20%E2%9C%93.png")

    def test_heic_becomes_a_jpeg(self):
        st, h, body = get(MAIN_PORT, f"/share/{IDS['IMG_0002.HEIC']}.jpg")
        self.assertEqual(st, 200, body[:200])
        self.assertEqual(h["content-type"], "image/jpeg")
        self.assertIn('filename="IMG_0002.jpg"', h["content-disposition"])
        im = jpeg(body)
        self.assertEqual((im.format, im.size), ("JPEG", (80, 40)))
        r, g, b = im.getpixel((40, 20))
        self.assertTrue(g > 150 and r < 80, (r, g, b))

    def test_copy_is_turned_as_shown_and_has_no_location(self):
        i = IDS["IMG_0001.jpg"]
        im = jpeg(get(MAIN_PORT, f"/share/{i}.jpg")[2])
        self.assertEqual(im.size, (48, 64))             # EXIF orientation applied, so...
        ex = im.getexif()
        self.assertNotIn(0x0112, ex)                    # ...no Orientation tag left to apply twice
        self.assertNotIn(0x8825, ex)                    # no GPS
        self.assertEqual((ex.get(0x010F), ex.get(0x0132)), ("TestCam", "2026:11:30 10:00:00"))   # camera and date kept
        src = (SB / "Photos/camera_dump/A/IMG_0001.jpg")
        from PIL import Image
        with Image.open(src) as orig:
            self.assertIn(0x8825, orig.getexif())        # the original still has its GPS: never touched
        con = P.db.connect()
        with con:
            con.execute("UPDATE media SET rotation = 90 WHERE id = ?", (i,))     # turned in the app
        con.close()
        self.assertEqual(jpeg(get(MAIN_PORT, f"/share/{i}.jpg")[2]).size, (64, 48))

    def test_transparent_png_gets_a_white_background(self):
        im = jpeg(get(MAIN_PORT, f"/share/{IDS['Party é ✓.png']}.jpg")[2])
        self.assertEqual(im.getpixel((5, 5)), (255, 255, 255))

    def test_made_once_then_cached(self):
        i = IDS["IMG_0001.jpg"]
        real = P.media.share_jpeg
        with mock.patch.object(P.media, "share_jpeg", side_effect=real) as made:
            a = get(MAIN_PORT, f"/share/{i}.jpg")[2]
            b = get(MAIN_PORT, f"/share/{i}.jpg")[2]
        self.assertEqual(a, b)
        self.assertEqual(made.call_count, 1)

    def test_videos_and_unknown_ids(self):
        st, _, body = get(MAIN_PORT, f"/share/{IDS['clip.mp4']}.jpg")
        self.assertEqual(st, 400)
        self.assertIn(b"download the original", body)
        self.assertEqual(get(MAIN_PORT, "/share/999999.jpg")[0], 404)
        self.assertEqual(get(MAIN_PORT, "/share/abc.jpg")[0], 404)

    def test_cache_is_pruned(self):
        base = Path(tempfile.mkdtemp(dir=SB))
        for k in range(5):
            p = base / "ab" / f"{k}.jpg"
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b"x")
            os.utime(p, (1000 + k, 1000 + k))
        P.server._prune_share(base, keep=2)
        self.assertEqual(sorted(p.name for p in base.glob("*/*.jpg")), ["3.jpg", "4.jpg"])


class FromThePhone(unittest.TestCase):
    def setUp(self):
        st, body = post(MAIN_PORT, "/api/phone/connect", {})
        self.assertEqual(st, 200, body)
        self.token = body["url"].split("?t=")[1]

    def tearDown(self):
        post(MAIN_PORT, "/api/phone/disconnect", {})

    def session(self, token):
        st, h, _ = get(PHONE_PORT, f"/?t={token}", {"Host": f"127.0.0.1:{PHONE_PORT}"})
        self.assertEqual(st, 200)
        return {"Cookie": h["set-cookie"].split(";")[0]}

    def check(self, c):
        i = IDS["IMG_0002.HEIC"]
        st, h, body = get(PHONE_PORT, f"/share/{i}.jpg", c)
        self.assertEqual((st, h["content-type"]), (200, "image/jpeg"))
        self.assertEqual(jpeg(body).format, "JPEG")
        st, h, _ = get(PHONE_PORT, f"/original/{i}?dl=1", c)
        self.assertEqual(st, 200)
        self.assertIn('filename="IMG_0002.HEIC"', h["content-disposition"])
        st, h, _ = get(PHONE_PORT, f"/original/{IDS['clip.mp4']}?dl=1", c)
        self.assertEqual(st, 200)                       # videos download as they are

    def test_guest_may_download(self):
        self.check(self.session(self.token))

    def test_admin_may_download(self):
        with mock.patch.object(P.phone, "is_private", lambda ip: True):
            st, body = post(MAIN_PORT, "/api/phone/code", {"role": "admin"})
            self.assertEqual(st, 200, body)
            c = self.session(body["admin_url"].split("?t=")[1])
            self.assertEqual(json.loads(get(PHONE_PORT, "/api/state", c)[2])["role"], "admin")
            self.check(c)

    def test_no_session_may_not(self):
        for path in (f"/share/{IDS['IMG_0002.HEIC']}.jpg", f"/original/{IDS['IMG_0002.HEIC']}?dl=1"):
            # No session is refused with the "session expired" 401 the phone page knows (P1.6), never the file.
            self.assertEqual(get(PHONE_PORT, path)[0], 401, path)
            self.assertEqual(get(PHONE_PORT, path, {"Cookie": "photolib_phone=forged"})[0], 401, path)


class Pages(unittest.TestCase):
    def test_both_viewers_have_download_and_jpeg(self):
        js = (P.server.WEB / "photos.js").read_text()
        self.assertIn("`/original/${id[i]}?dl=1`", js)
        self.assertIn("`/share/${id[i]}.jpg`", js)
        for page in ("index.html", "mobile.html"):
            html = (P.server.WEB / page).read_text()
            for act in ("download", "sharejpg"):
                self.assertRegex(html, rf'<a [^>]*data-act="{act}" download', (page, act))


if __name__ == "__main__":
    unittest.main(verbosity=2)
