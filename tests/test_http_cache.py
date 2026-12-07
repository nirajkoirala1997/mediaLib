"""Responses the browser may reuse: big JSON views and web/ files carry an ETag and come back as an empty 304 when
nothing changed; big bodies go gzip-compressed when the browser takes it. Hidden photos and other live state stay
no-store. No server or library: the handler's response code runs against an in-memory socket.

Run:  ./run.command unittest discover -s app/tests -p test_http_cache.py
"""
import gzip
import io
import json
import unittest
from email.message import Message

from photolib import server


def call(method, path, *, send="json", obj=None, headers=None, code=200):
    """Run one response method; returns (status, {header: value}, body bytes)."""
    h = server.Handler.__new__(server.Handler)
    h.command, h.path, h.request_version = method, path, "HTTP/1.1"
    h.requestline, h.client_address, h.close_connection = f"{method} {path} HTTP/1.1", ("127.0.0.1", 0), False
    h.headers = Message()
    for k, v in (headers or {}).items():
        h.headers[k] = v
    h.wfile = io.BytesIO()
    if send == "json":
        h.send_json(obj, code)
    else:
        h.send_web(send)
    raw = h.wfile.getvalue()
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    hdrs = {k.lower(): v for k, v in (line.split(": ", 1) for line in lines[1:])}
    return int(lines[0].split()[1]), hdrs, body


BIG = {"id": list(range(3000)), "h": ["ab" * 32] * 3000}


class JsonReuse(unittest.TestCase):
    def test_big_view_is_compressed_and_tagged(self):
        status, hd, body = call("GET", "/api/timeline", obj=BIG, headers={"Accept-Encoding": "gzip, deflate"})
        self.assertEqual(status, 200)
        self.assertEqual(hd["content-encoding"], "gzip")
        self.assertEqual(hd["cache-control"], "private, no-cache")
        self.assertIn("Accept-Encoding", hd["vary"])
        self.assertEqual(int(hd["content-length"]), len(body))
        self.assertEqual(json.loads(gzip.decompress(body)), BIG)

    def test_unchanged_view_is_an_empty_304(self):
        _, hd, _ = call("GET", "/api/timeline?fav=1", obj=BIG)
        tag = hd["etag"]
        status, hd2, body = call("GET", "/api/timeline?fav=1", obj=BIG, headers={"If-None-Match": f"W/{tag}"})
        self.assertEqual((status, body), (304, b""))
        self.assertEqual(hd2["etag"], tag)
        changed = {**BIG, "id": BIG["id"][:-1]}
        status, _, body = call("GET", "/api/timeline?fav=1", obj=changed, headers={"If-None-Match": tag})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), changed)

    def test_reusable_paths(self):
        for p in ("/api/timeline", "/api/memories", "/api/people", "/api/people/12", "/api/albums",
                  "/api/albums/best-2026", "/api/albums/7"):
            self.assertIn("etag", call("GET", p, obj={})[1], p)
        for p in ("/api/hidden", "/api/trash", "/api/state", "/api/vaults", "/api/people/12/faces"):
            status, hd, _ = call("GET", p, obj={})
            self.assertEqual(hd["cache-control"], "no-store", p)
            self.assertNotIn("etag", hd, p)

    def test_posts_and_errors_are_never_reused(self):
        _, hd, _ = call("POST", "/api/albums", obj={"ok": True})
        self.assertEqual(hd["cache-control"], "no-store")
        _, hd, _ = call("GET", "/api/timeline", obj={"error": "x"}, code=500)
        self.assertNotIn("etag", hd)

    def test_small_or_uncompressed(self):
        _, hd, body = call("GET", "/api/timeline", obj={"a": 1}, headers={"Accept-Encoding": "gzip"})
        self.assertNotIn("content-encoding", hd)
        self.assertEqual(json.loads(body), {"a": 1})
        _, hd, body = call("GET", "/api/timeline", obj=BIG)          # browser didn't offer gzip
        self.assertNotIn("content-encoding", hd)
        self.assertEqual(json.loads(body), BIG)

    def test_head_sends_no_body(self):
        status, hd, body = call("HEAD", "/api/timeline", obj=BIG)
        self.assertEqual((status, body), (200, b""))
        self.assertIn("etag", hd)


class WebFiles(unittest.TestCase):
    def test_script_is_compressed_and_revalidated(self):
        status, hd, body = call("GET", "/web/photos.js", send="photos.js", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertIn("javascript", hd["content-type"])
        self.assertEqual(gzip.decompress(body), (server.WEB / "photos.js").read_bytes())
        status, _, body = call("GET", "/web/photos.js", send="photos.js", headers={"If-None-Match": hd["etag"]})
        self.assertEqual((status, body), (304, b""))

    def test_missing_file(self):
        self.assertEqual(call("GET", "/web/nope.js", send="nope.js")[0], 404)


if __name__ == "__main__":
    unittest.main()
