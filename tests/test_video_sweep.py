"""(report only) Video sweep. Uses a temp DB and temp videos only, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import base64
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from photolib import db as pdb, video_sweep as V

# 32x32 1-frame H.264 baseline MP4 (playable in Firefox without ffmpeg installed).
_TINY_MP4_B64 = (
    'AAAAIGZ0eXBpc29tAAACAGlzb21pc28yYXZjMW1wNDEAAAMWbW9vdgAAAGxtdmhkAAAAAAAAAAAAAAAAAAAD6AAAAMgAAQAAAQAA'
    'AAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgAA'
    'AkB0cmFrAAAAXHRraGQAAAADAAAAAAAAAAAAAAABAAAAAAAAAMgAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAA'
    'AAAAAAAAAAAAAABAAAAAACAAAAAgAAAAAAAkZWR0cwAAABxlbHN0AAAAAAAAAAEAAADIAAAAAAABAAAAAAG4bWRpYQAAACBtZGhk'
    'AAAAAAAAAAAAAAAAAAAoAAAACABVxAAAAAAALWhkbHIAAAAAAAAAAHZpZGUAAAAAAAAAAAAAAABWaWRlb0hhbmRsZXIAAAABY21p'
    'bmYAAAAUdm1oZAAAAAEAAAAAAAAAAAAAACRkaW5mAAAAHGRyZWYAAAAAAAAAAQAAAAx1cmwgAAAAAQAAASNzdGJsAAAAv3N0c2QA'
    'AAAAAAAAAQAAAK9hdmMxAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAACAAIABIAAAASAAAAAAAAAABFUxhdmM2Mi4yOC4xMDAgbGli'
    'eDI2NAAAAAAAAAAAAAAAGP//AAAANWF2Y0MBZAAK/+EAGGdkAAqs2UlsBEAAAAMAQAAAAwKDxIllgAEABmjr48siwP34+AAAAAAQ'
    'cGFzcAAAAAEAAAABAAAAFGJ0cnQAAAAAAABwWAAAAAAAAAAYc3R0cwAAAAAAAAABAAAAAQAACAAAAAAcc3RzYwAAAAAAAAABAAAA'
    'AQAAAAEAAAABAAAAFHN0c3oAAAAAAAACzwAAAAEAAAAUc3RjbwAAAAAAAAABAAADRgAAAGJ1ZHRhAAAAWm1ldGEAAAAAAAAAIWhk'
    'bHIAAAAAAAAAAG1kaXJhcHBsAAAAAAAAAAAAAAAALWlsc3QAAAAlqXRvbwAAAB1kYXRhAAAAAQAAAABMYXZmNjIuMTIuMTAwAAAA'
    'CGZyZWUAAALXbWRhdAAAAq0GBf//qdxF6b3m2Ui3lizYINkj7u94MjY0IC0gY29yZSAxNjUgcjMyMjIgYjM1NjA1YSAtIEguMjY0'
    'L01QRUctNCBBVkMgY29kZWMgLSBDb3B5bGVmdCAyMDAzLTIwMjUgLSBodHRwOi8vd3d3LnZpZGVvbGFuLm9yZy94MjY0Lmh0bWwg'
    'LSBvcHRpb25zOiBjYWJhYz0xIHJlZj0zIGRlYmxvY2s9MTowOjAgYW5hbHlzZT0weDM6MHgxMTMgbWU9aGV4IHN1Ym1lPTcgcHN5'
    'PTEgcHN5X3JkPTEuMDA6MC4wMCBtaXhlZF9yZWY9MSBtZV9yYW5nZT0xNiBjaHJvbWFfbWU9MSB0cmVsbGlzPTEgOHg4ZGN0PTEg'
    'Y3FtPTAgZGVhZHpvbmU9MjEsMTEgZmFzdF9wc2tpcD0xIGNocm9tYV9xcF9vZmZzZXQ9LTIgdGhyZWFkcz0xIGxvb2thaGVhZF90'
    'aHJlYWRzPTEgc2xpY2VkX3RocmVhZHM9MCBucj0wIGRlY2ltYXRlPTEgaW50ZXJsYWNlZD0wIGJsdXJheV9jb21wYXQ9MCBjb25z'
    'dHJhaW5lZF9pbnRyYT0wIGJmcmFtZXM9MyBiX3B5cmFtaWQ9MiBiX2FkYXB0PTEgYl9iaWFzPTAgZGlyZWN0PTEgd2VpZ2h0Yj0x'
    'IG9wZW5fZ29wPTAgd2VpZ2h0cD0yIGtleWludD0yNTAga2V5aW50X21pbj01IHNjZW5lY3V0PTQwIGludHJhX3JlZnJlc2g9MCBy'
    'Y19sb29rYWhlYWQ9NDAgcmM9Y3JmIG1idHJlZT0xIGNyZj0yMy4wIHFjb21wPTAuNjAgcXBtaW49MCBxcG1heD02OSBxcHN0ZXA9'
    'NCBpcF9yYXRpbz0xLjQwIGFxPTE6MS4wMACAAAAAGmWIhAA///7mdfgU2PIeksQGIKnCsVbZ4Bnx'
)


class VideoSweep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-vsweep-")
        self.root = Path(self.tmp.name)
        self.vol = self.root / "vol"
        self.lib = self.vol / "Photos"
        self.lib.mkdir(parents=True)
        self.db_path = self.root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)

        (self.lib / "good.mp4").write_bytes(base64.b64decode(_TINY_MP4_B64))
        (self.lib / "bad.mov").write_bytes(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + b"\x00" * 128)
        (self.lib / "dup.mp4").write_bytes(base64.b64decode(_TINY_MP4_B64))
        (self.lib / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)

        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, kind, format) VALUES (?,?,?,?,?)",
                [
                    (1, "Photos/good.mp4", "1" * 64, "video", "mp4"),
                    (2, "Photos/dup.mp4", "1" * 64, "video", "mp4"),     # exact duplicate of id 1
                    (3, "Photos/bad.mov", "2" * 64, "video", "mov"),
                    (4, "Photos/.photolib-trash/b1/bad2.mov", "3" * 64, "video", "mov"),
                    (5, "Photos/photo.jpg", "4" * 64, "image", "jpeg"),
                ],
            )

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_sweep_protocol_and_dedupe_with_mock_browser(self):
        def fake_browser(url: str):
            def run():
                items = json.loads(urllib.request.urlopen(url + "list", timeout=5).read())
                # Also verify Range support on /video/<id>.
                req = urllib.request.Request(url + f"video/{items[0]['id']}", headers={"Range": "bytes=0-15"})
                with urllib.request.urlopen(req, timeout=5) as r:
                    self.assertEqual(r.status, 206)
                    self.assertEqual(len(r.read()), 16)
                res = [
                    {"id": it["id"], "ok": it["format"] == "mp4", "reason": "DECODE" if it["format"] != "mp4" else ""}
                    for it in items
                ]
                urllib.request.urlopen(urllib.request.Request(
                    url + "result", json.dumps(res).encode(), {"Content-Type": "application/json"},
                ), timeout=5).read()
                urllib.request.urlopen(urllib.request.Request(
                    url + "done", b"{}", {"Content-Type": "application/json"},
                ), timeout=5).read()
            threading.Thread(target=run, daemon=True).start()

        rep = V.sweep(self.db, volume=self.vol, launcher=fake_browser)
        self.assertEqual(rep["total"], 2)  # unique live videos only (id 1/2 deduped, trash & photo skipped)
        self.assertEqual(rep["ok"], 1)
        self.assertEqual(rep["failed"], 1)
        self.assertEqual(rep["by_format"], {"mov": {"ok": 0, "failed": 1}, "mp4": {"ok": 1, "failed": 0}})
        self.assertEqual(rep["failures"][0]["rel_path"], "Photos/bad.mov")

    @unittest.skipUnless(V.find_firefox(), "Firefox not installed")
    def test_real_headless_firefox_sweep(self):
        rep = V.sweep(self.db, volume=self.vol, timeout_ms=5000)
        self.assertEqual(rep["total"], 2)
        self.assertEqual(rep["ok"], 1)
        self.assertEqual(rep["failed"], 1)
        self.assertEqual(rep["by_format"]["mp4"], {"ok": 1, "failed": 0})
        self.assertEqual(rep["by_format"]["mov"], {"ok": 0, "failed": 1})
        self.assertEqual(rep["failures"][0]["rel_path"], "Photos/bad.mov")


if __name__ == "__main__":
    unittest.main()
