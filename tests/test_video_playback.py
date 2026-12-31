"""Browser-playable video fallback (/video/<id>.mp4) and ffmpeg transcode cache.

On a throwaway sandbox volume, never the real library.
Run:  ./run.command unittest discover -s app/tests -p "test_video_playback.py" -v
"""
import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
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
ORIG_AVI_BYTES = b""


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_avi(dest: Path, ffmpeg_bin: str):
    """Create a real odd-sized MPEG-4 Part 2 AVI (browsers can't play it; ffmpeg can transcode it)."""
    subprocess.run(
        [ffmpeg_bin, "-y", "-v", "error", "-nostdin",
         "-f", "lavfi", "-i", "color=c=blue:s=66x46:d=0.4:r=10",
         "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono", "-t", "0.4",
         "-vf", "crop=63:45:0:0",
         "-c:v", "mpeg4", "-c:a", "pcm_s16le", str(dest)],
        check=True, capture_output=True,
    )


def setUpModule():
    global SB, P, _saved, _main, MAIN_PORT, PHONE_PORT, ORIG_AVI_BYTES
    from PIL import Image
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-vplay-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    d = SB / "Photos/camera_dump/A"
    d.mkdir(parents=True)
    Image.new("RGB", (40, 30), (200, 30, 30)).save(d / "still.jpg", "JPEG")
    (d / "broken.mov").write_bytes(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + b"\x00" * 64)
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        _make_avi(d / "legacy.avi", ffmpeg_bin)
    else:
        (d / "legacy.avi").write_bytes(b"RIFF\x24\x00\x00\x00AVI " + b"\x00" * 32)
    ORIG_AVI_BYTES = (d / "legacy.avi").read_bytes()

    hidden = SB / "Photos/.photolib-hidden/camera_dump/A"
    hidden.mkdir(parents=True)
    (hidden / "secret.mov").write_bytes(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + b"\x00" * 64)

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.phone, photolib.scan, photolib.server
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME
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
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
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


class VideoPlayback(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe not installed")
    def test_transcode_and_serve_with_cache_and_ranges(self):
        vid_id = IDS["legacy.avi"]
        st, h, body = get(MAIN_PORT, f"/video/{vid_id}.mp4")
        self.assertEqual(st, 200, body)
        self.assertEqual(h["content-type"], "video/mp4")
        self.assertEqual(h["accept-ranges"], "bytes")
        self.assertIn(b"ftyp", body[:32])

        # Verify output is H.264 yuv420p with even dimensions and AAC audio, and original AVI wasn't touched.
        probe_file = SB / "probe.mp4"
        probe_file.write_bytes(body)
        info = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(probe_file)],
            check=True, capture_output=True, text=True,
        ).stdout)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        a = next(s for s in info["streams"] if s["codec_type"] == "audio")
        self.assertEqual(v["codec_name"], "h264")
        self.assertEqual(v["pix_fmt"], "yuv420p")
        self.assertEqual((v["width"], v["height"]), (62, 44))
        self.assertEqual(a["codec_name"], "aac")
        self.assertEqual((SB / "Photos/camera_dump/A/legacy.avi").read_bytes(), ORIG_AVI_BYTES)

        # Second request serves from cache/video/ without invoking ffmpeg again.
        with mock.patch.object(P.media, "transcode_video", side_effect=AssertionError("should hit cache")):
            st2, h2, part = get(MAIN_PORT, f"/video/{vid_id}.mp4", {"Range": "bytes=0-15"})
        self.assertEqual(st2, 206)
        self.assertEqual(len(part), 16)
        self.assertEqual(part, body[:16])
        self.assertTrue(h2["content-range"].startswith(f"bytes 0-15/{len(body)}"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_transcode_rotation_override(self):
        out = SB / "rotated.mp4"
        P.media.transcode_video(SB / "Photos/camera_dump/A/legacy.avi", out, rotation=90)
        info = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(out)],
            check=True, capture_output=True, text=True,
        ).stdout)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual((v["width"], v["height"]), (44, 62))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe not installed")
    def test_phone_copy(self):
        """A light video plays as it is; a heavy one gets a 720p copy in the background, with progress."""
        vid = IDS["legacy.avi"]
        ask = lambda: json.loads(get(MAIN_PORT, f"/video/{vid}.mp4?size=phone")[2])
        self.assertEqual(ask(), {"play": "original"})                           # tiny
        self.assertEqual(get(MAIN_PORT, f"/video/{IDS['still.jpg']}.mp4?size=phone")[0], 400)
        with mock.patch.object(P.server, "PHONE_SMALL_BYTES", 0), mock.patch.object(P.server, "PHONE_MBPS", 0):
            self.assertIn("pct", ask())
            for _ in range(100):
                j = ask()
                if j.get("play"):
                    break
                time.sleep(0.1)
            self.assertEqual(j, {"play": "small"})
            st, h, body = get(MAIN_PORT, f"/video/{vid}.mp4?size=720", {"Range": "bytes=0-31"})
            self.assertEqual((st, h["content-type"]), (206, "video/mp4"))
            self.assertIn(b"ftyp", body)
            # A file no copy can be made of: the original, not an endless wait.
            for _ in range(100):
                j = json.loads(get(MAIN_PORT, f"/video/{IDS['broken.mov']}.mp4?size=phone")[2])
                if j.get("play"):
                    break
                time.sleep(0.1)
            self.assertEqual(j, {"play": "original"})
        self.assertEqual(P.server._phone_jobs, {})
        self.assertEqual((SB / "Photos/camera_dump/A/legacy.avi").read_bytes(), ORIG_AVI_BYTES)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe not installed")
    def test_phone_copy_is_720p_and_can_be_stopped(self):
        src, out, seen = SB / "long.mp4", SB / "long-720.mp4", []
        subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:d=8",
                        "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
        P.media.transcode_video(src, out, small=True, progress=lambda s: seen.append(s))
        v = self._probe_video(out)
        self.assertEqual((v["width"], v["height"]), (1280, 720))
        self.assertTrue(seen)
        out.unlink()
        with self.assertRaises(P.media.Cancelled):
            P.media.transcode_video(src, out, small=True, progress=lambda s: False)
        self.assertFalse(out.exists())
        self.assertEqual([p for p in SB.glob(".long-720*")], [])

    def _probe_video(self, path):
        info = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)],
            check=True, capture_output=True, text=True,
        ).stdout)
        return next(s for s in info["streams"] if s["codec_type"] == "video")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_transcode_caps_at_1080p(self):
        src = SB / "big.mp4"
        subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=2560x1440:d=0.5",
                        "-c:v", "libx264", str(src)], check=True)
        for rot, want in ((0, (1920, 1080)), (90, (1080, 1920))):
            out = SB / f"big-{rot}.mp4"
            P.media.transcode_video(src, out, rotation=rot)
            v = self._probe_video(out)
            self.assertEqual((v["width"], v["height"]), want)
            self.assertEqual(v["pix_fmt"], "yuv420p")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_transcode_falls_back_to_libx264(self):
        # No hardware encoder in this ffmpeg build: libx264 still produces a playable copy.
        out = SB / "x264.mp4"
        with mock.patch.object(P.media, "_has_encoder", return_value=False):
            P.media.transcode_video(SB / "Photos/camera_dump/A/legacy.avi", out)
        self.assertEqual(self._probe_video(out)["codec_name"], "h264")
        # A hardware encoder that refuses the clip also falls through to libx264.
        out2 = SB / "x264b.mp4"
        with mock.patch.object(P.media, "_has_encoder", return_value=True), \
             mock.patch.object(P.media, "_VT_ARGS", ["-c:v", "no_such_encoder"]):
            P.media.transcode_video(SB / "Photos/camera_dump/A/legacy.avi", out2)
        self.assertEqual(self._probe_video(out2)["codec_name"], "h264")

    def test_errors_and_hidden_isolation(self):
        self.assertEqual(get(MAIN_PORT, "/video/999999.mp4")[0], 404)
        self.assertEqual(get(MAIN_PORT, "/video/abc.mp4")[0], 404)
        self.assertEqual(get(MAIN_PORT, f"/video/{IDS['still.jpg']}.mp4")[0], 400)
        self.assertEqual(get(MAIN_PORT, f"/video/{IDS['broken.mov']}.mp4")[0], 422)
        # Mac (local) can view hidden items in Hidden view (422 here because secret.mov has dummy bytes);
        # Guest phone sees 404 (verified below).
        self.assertEqual(get(MAIN_PORT, f"/video/{IDS['secret.mov']}.mp4")[0], 422)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_phone_session_allowed_for_visible_and_blocked_for_hidden(self):
        st, j = post(MAIN_PORT, "/api/phone/connect", {})
        self.assertEqual(st, 200, j)
        try:
            token = j["url"].split("?t=")[1]
            st, h, _ = get(PHONE_PORT, f"/?t={token}")
            self.assertEqual(st, 200)
            cookie = {"Cookie": h["set-cookie"].split(";")[0]}

            st, _, _ = get(PHONE_PORT, f"/video/{IDS['legacy.avi']}.mp4", cookie)
            self.assertEqual(st, 200)
            st_sec, _, _ = get(PHONE_PORT, f"/video/{IDS['secret.mov']}.mp4", cookie)
            self.assertEqual(st_sec, 404)
        finally:
            post(MAIN_PORT, "/api/phone/disconnect", {})

    def test_frontend_wires_video_fallback(self):
        photos_js = (REAL_APP / "web/photos.js").read_text(encoding="utf-8")
        stories_js = (REAL_APP / "web/stories.js").read_text(encoding="utf-8")
        self.assertIn("/video/${mediaId}.mp4", photos_js)
        self.assertIn("vid.videoWidth === 0", photos_js)
        self.assertIn("/video/${sl.id[i]}.mp4", stories_js)
        self.assertIn("/video/${pairId}.mp4", stories_js)


if __name__ == "__main__":
    unittest.main()
