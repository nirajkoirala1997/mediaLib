"""gesture maths (web/gestures.js), run for real in headless Firefox: the page loads gestures.js, evaluates
each case below and posts the answers back. Skipped when Firefox isn't installed.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from photolib import server, video_sweep as V

# (function, args, expected). Floats are compared to 1e-6.
CASES = [
    # Grid pinch: apart = fewer, bigger columns; together = more; clamped to 2…7; no step for a tiny move.
    ("colStep", [4, 1.0], 4),
    ("colStep", [4, 1.1], 4),
    ("colStep", [4, 1.4], 3),
    ("colStep", [4, 2.0], 2),
    ("colStep", [4, 5.0], 2),
    ("colStep", [4, 0.75], 5),
    ("colStep", [4, 0.5], 7),          # 8 → clamped
    ("colStep", [7, 0.3], 7),
    ("colStep", [4, 0], 4),            # bad input: unchanged
    ("residual", [4, 4, 1.1], 1.1),
    ("residual", [4, 3, 1.4], 1.05),   # after the step to 3 columns only the remainder scales
    ("residual", [4, 2, 5.0], 1.33),   # clamped at the end of the range
    ("residual", [4, 7, 0.3], 0.75),
    # The photo under the fingers stays there: row 1000, cell 100, fingers 40% down it, 300 px into the scroller.
    ("keepUnder", [1000, 100, 0.4, 300, 0], 740),
    ("keepUnder", [1000, 100, 0.4, 300, 120], 860),
    ("keepUnder", [50, 100, 0, 300, 0], 0),        # never above the top
    # Viewer zoom.
    ("clampScale", [0.5], 1), ("clampScale", [2.2], 2.2), ("clampScale", [9], 4),
    ("zoomAt", [1, 0, 0, 0, 0, 2], {"x": 0, "y": 0}),            # about the centre: no pan
    ("zoomAt", [1, 0, 0, 100, -50, 2], {"x": -100, "y": 50}),    # the point at +100 stays under the finger
    ("zoomAt", [2, -100, 50, 100, -50, 1], {"x": 0, "y": 0}),        # zooming back out undoes it
    ("clampPan", [500, -500, 2, 400, 300, 400, 600], {"x": 200, "y": 0}),   # 800 wide in 400: ±200; 600 high fits: 0
    ("clampPan", [-50, 20, 3, 400, 300, 400, 600], {"x": -50, "y": 20}),
    ("clampPan", [0, 999, 1, 400, 300, 400, 600], {"x": 0, "y": 0}),
    # Swipe on release (width 400): far enough, or a flick; never past either end.
    ("swipe", [-120, 0, 400, True, True], 1),
    ("swipe", [120, 0, 400, True, True], -1),
    ("swipe", [-60, 0, 400, True, True], 0),
    ("swipe", [-60, -0.8, 400, True, True], 1),     # short flick
    ("swipe", [-10, -2, 400, True, True], 0),       # a twitch isn't a flick
    ("swipe", [-200, 0, 400, True, False], 0),      # last photo
    ("swipe", [200, 0, 400, False, True], 0),       # first photo
    ("resist", [100, True], 100), ("resist", [100, False], 30),
    # Drag down to close (height 800): 140 px, or a flick.
    ("dismiss", [150, 0, 800], True), ("dismiss", [100, 0, 800], False), ("dismiss", [40, 0.9, 800], True),
    ("dismiss", [20, 0.9, 800], False),
    ("dimFor", [0, 800], 1), ("dimFor", [240, 800], 0.5), ("dimFor", [2000, 800], 0.25),
]

PAGE = """<!doctype html><meta charset=utf-8><script src="/gestures.js"></script><script>
fetch("/cases").then(r => r.json()).then(cases => {
  const out = cases.map(([fn, args]) => { try { return G[fn](...args); } catch (e) { return "ERR " + e; } });
  return fetch("/done", { method: "POST", body: JSON.stringify(out) });
});
</script>"""


def close(a, b):
    if isinstance(b, dict):
        return isinstance(a, dict) and a.keys() == b.keys() and all(close(a[k], b[k]) for k in b)
    if isinstance(b, bool) or isinstance(a, bool):
        return a is b
    if isinstance(b, (int, float)) and isinstance(a, (int, float)):
        return abs(a - b) < 1e-6
    return a == b


@unittest.skipUnless(V.find_firefox(), "Firefox not installed")
class Gestures(unittest.TestCase):
    def test_gesture_maths_in_firefox(self):
        got, done = {}, threading.Event()

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, ctype, body):
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/gestures.js":
                    return self._send("text/javascript", (server.WEB / "gestures.js").read_bytes())
                if self.path == "/cases":
                    return self._send("application/json", json.dumps([[f, a] for f, a, _ in CASES]).encode())
                return self._send("text/html", PAGE.encode())

            def do_POST(self):
                got["out"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self._send("text/plain", b"ok")
                done.set()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory(prefix="photolib-ff-") as prof:
            proc = V._launch_firefox(V.find_firefox(), f"http://127.0.0.1:{httpd.server_port}/", Path(prof))
            try:
                deadline = time.monotonic() + 60
                while not done.is_set() and time.monotonic() < deadline and proc.poll() is None:
                    done.wait(0.2)
            finally:
                proc.terminate()
                try:
                    proc.wait(5)
                except Exception:
                    proc.kill()
                httpd.shutdown()
                httpd.server_close()
        self.assertIn("out", got, "Firefox never reported back")
        for (fn, args, want), have in zip(CASES, got["out"]):
            with self.subTest(fn=fn, args=args):
                self.assertTrue(close(have, want), f"G.{fn}{tuple(args)} = {have!r}, want {want!r}")


if __name__ == "__main__":
    unittest.main()
