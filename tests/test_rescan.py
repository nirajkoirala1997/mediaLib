"""Rescan, tested on a throwaway sandbox volume, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import legacy_config
import serverproc
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

REAL_APP = Path(__file__).resolve().parents[1]
VENDOR = REAL_APP.parent / "vendor"
SB = None
P = None
_saved = None


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-rescan-"))
    legacy_config.write(SB / "photolib")       # the dumps / hand-made folders these tests use
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    lib = SB / "Photos"
    _jpeg(lib / "camera_dump/A/IMG_0001.jpg", 1)
    _jpeg(lib / "Travel/Goa/IMG_0100.jpg", 2)

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.approve, photolib.db, photolib.organize, photolib.proposals, photolib.scan, photolib.server
    assert photolib.db.VOLUME == SB.resolve() or photolib.db.VOLUME == SB, photolib.db.VOLUME
    P = photolib
    con = P.db.connect()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            P.scan.ingest(con, "Photos", workers=1)
            P.scan.derive(con, workers=1)
    finally:
        con.close()


def tearDownModule():
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


class RescanTests(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()

    def tearDown(self):
        self.db.close()

    def test_mtime_within_two_seconds_is_unchanged(self):
        """The drive read under another OS (exFAT rounding): same size, mtime off by < 2 s, no rehash."""
        f = SB / "Photos/Travel/Goa/IMG_0100.jpg"
        st = os.stat(f)

        def to_hash(shift_s):
            os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + int(shift_s * 1e9)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                P.scan.ingest(self.db, "Photos/Travel", workers=1)
            return out.getvalue()
        try:
            self.assertIn(" 0 to hash", to_hash(1.5))
            self.assertIn(" 1 to hash", to_hash(5))
        finally:
            os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
            with contextlib.redirect_stdout(io.StringIO()):
                P.scan.ingest(self.db, "Photos/Travel", workers=1)

    def test_startup_and_button_incremental_rescan(self):
        new_startup = SB / "Photos/camera_dump/A/IMG_0099.jpg"
        _jpeg(new_startup, 7)

        port = _free_port()
        env = dict(os.environ, PYTHONPATH=f"{SB / 'photolib/app'}{os.pathsep}{VENDOR}", PHOTOLIB_DATA=str(SB / "photolib"), PHOTOLIB_PORT=str(port),
                   PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        base = f"http://127.0.0.1:{port}"

        def get(path):
            with urllib.request.urlopen(base + path, timeout=5) as r:
                return json.load(r)

        def post(path, body):
            req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)

        log_path = SB / "rescan-test-server.log"
        log = open(log_path, "w", encoding="utf-8")
        p = subprocess.Popen([sys.executable, "-m", "photolib.server", "--no-browser"], env=env, cwd=SB / "photolib/app",   # never the real library
                             stdout=log, stderr=subprocess.STDOUT)

        def why(state):
            """Failure detail (this test is flaky on loaded machines): every row, the rescan state, the server log."""
            rows = self.db.execute("SELECT rel_path, content_hash IS NOT NULL, thumb_ok, prev_ok, error FROM media "
                                   "ORDER BY rel_path").fetchall()
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
            return ("\nrows (rel_path, hashed, thumb_ok, prev_ok, error):\n"
                    + "\n".join(f"  {tuple(r)}" for r in rows)
                    + f"\nrescan: {state.get('rescan')}\nserver log tail:\n{tail}")

        def settle(state, ready, timeout=5.0):
            """/api/state can briefly report one item fewer ready just after a rescan ends; poll until it agrees."""
            end = time.monotonic() + timeout
            while state["ready"] < ready and time.monotonic() < end:
                time.sleep(0.1)
                state = get("/api/state")
            return state
        try:
            for _ in range(100):
                try:
                    st = get("/api/state")
                    if st["rescan"]["runs"] >= 1 and not st["rescan"]["running"]:
                        break
                except OSError:
                    pass
                time.sleep(0.1)
            else:
                self.fail("startup rescan did not finish")

            st = settle(st, 3)
            self.assertEqual(st["media"], 3, why(st))
            self.assertEqual(st["ready"], 3, why(st))

            with urllib.request.urlopen(base + "/", timeout=5) as r:
                html = r.read().decode("utf-8")
            self.assertIn('id="rescan"', html)

            new_manual = SB / "Photos/camera_dump/B/IMG_0101.jpg"
            _jpeg(new_manual, 8)
            code, body = post("/api/rescan", {})
            self.assertEqual(code, 200)
            self.assertTrue(body["ok"])

            for _ in range(100):
                st2 = get("/api/state")
                if st2["rescan"]["runs"] >= 2 and not st2["rescan"]["running"]:
                    break
                time.sleep(0.05)
            else:
                self.fail("manual rescan did not finish")

            st2 = settle(st2, 4)
            self.assertEqual(st2["media"], 4, why(st2))
            self.assertEqual(st2["ready"], 4, why(st2))
            tl = get("/api/timeline")
            self.assertEqual(len(tl["id"]), 4)
            self.assertEqual(tl["ok"], [1, 1, 1, 1])

            post("/api/shutdown", {})
            p.wait(10)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(5)
            log.close()

    def test_never_runs_while_move_approve_or_trash_holds_lock(self):
        # 1) Direct manual rescan refuses with RescanBusyError when organize._lock is held.
        with P.organize._lock:
            with self.assertRaises(P.server.RescanBusyError):
                P.server.start_rescan(wait_for_lock=False)

        # 2) Background startup rescan waits until organize._lock is released before scanning.
        seen_locked = []
        orig_ingest = P.scan.ingest
        orig_derive = P.scan.derive
        busy = threading.Event()
        busy.set()

        def spy_ingest(*a, **kw):
            seen_locked.append(("ingest", busy.is_set()))
            with contextlib.redirect_stdout(io.StringIO()):
                return orig_ingest(*a, **kw)

        def spy_derive(*a, **kw):
            seen_locked.append(("derive", busy.is_set()))
            with contextlib.redirect_stdout(io.StringIO()):
                return orig_derive(*a, **kw)

        P.scan.ingest = spy_ingest
        P.scan.derive = spy_derive
        try:
            with P.organize._lock:
                P.server.start_rescan(wait_for_lock=True)
                time.sleep(0.12)
                self.assertEqual(seen_locked, [])
                busy.clear()
            for _ in range(100):
                if not P.server.rescan_status()["running"]:
                    break
                time.sleep(0.02)
            self.assertFalse(P.server.rescan_status()["running"])
            self.assertEqual(seen_locked, [("ingest", False), ("derive", False)])
        finally:
            P.scan.ingest = orig_ingest
            P.scan.derive = orig_derive

    def test_approve_holds_organize_lock(self):
        # Ensure approve.approve acquires organize._lock cleanly and re-entrantly with organize.move.
        row = self.db.execute("SELECT id FROM media WHERE rel_path LIKE '%IMG_0001.jpg'").fetchone()
        P.proposals.replace(self.db, [{
            "key": "ev-test", "kind": "event", "path": "organised/2024/2024-05 Test",
            "name": "2024-05 Test", "items": [(row["id"], "event")],
        }])
        pid = self.db.execute("SELECT id FROM proposal WHERE key = 'ev-test'").fetchone()[0]
        lock_states = []
        orig_move = P.organize.move

        def spy_move(*a, **kw):
            lock_states.append(P.organize._lock.locked())
            return orig_move(*a, **kw)

        P.organize.move = spy_move
        try:
            res = P.approve.approve(self.db, [pid])
            self.assertEqual(res["moved"], 1)
            self.assertEqual(lock_states, [True])
            undo_res = P.approve.undo(self.db, res["batch"])
            self.assertEqual(undo_res["undone"], 1)
        finally:
            P.organize.move = orig_move
            with self.db:
                self.db.execute("DELETE FROM proposal_item WHERE proposal_id = ?", (pid,))
                self.db.execute("DELETE FROM proposal WHERE id = ?", (pid,))

    def test_rescan_continues_incomplete_indexing(self):
        import photolib.auto
        seen, phases = [], []

        def fake_index(db, progress, step=None, stop=None):   # stands in for CLIP and faces (no models here)
            for st, n in (("search_index", 3), ("face_index", 2)):
                for k in range(n + 1):
                    step(st, k, n)
                    r = P.server.rescan_status()
                    phases.append((r["phase"], r["phase_done"], r["phase_total"]))
            seen.append(stop)
            return {}
        with mock.patch.object(photolib.auto, "_index", fake_index), \
                mock.patch.object(photolib.auto, "index_stages", lambda: ["search_index", "face_index"]), \
                contextlib.redirect_stdout(io.StringIO()):
            P.server.start_rescan(wait_for_lock=True)
            for _ in range(200):
                if not P.server.rescan_status()["running"]:
                    break
                time.sleep(0.02)
        self.assertFalse(P.server.rescan_status()["running"])
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0], P.server._stopping.is_set)
        self.assertIn(("search_index", 3, 3), phases)
        self.assertIn(("face_index", 1, 2), phases)
        self.assertIsNone(P.server.rescan_status()["error"])

    def test_rescan_skips_indexing_without_models_or_auto(self):
        import photolib.auto
        called = []
        with mock.patch.object(photolib.auto, "_index", lambda *a, **kw: called.append(1)), \
                mock.patch.object(photolib.auto, "index_stages", lambda: []), \
                mock.patch.object(P.server.config, "AUTO", False), contextlib.redirect_stdout(io.StringIO()):
            P.server.start_rescan(wait_for_lock=True)
            for _ in range(200):
                if not P.server.rescan_status()["running"]:
                    break
                time.sleep(0.02)
        self.assertEqual(called, [])

    def test_ctrl_c_shuts_down_promptly(self):
        port = _free_port()
        env = dict(os.environ, PYTHONPATH=f"{SB / 'photolib/app'}{os.pathsep}{VENDOR}", PHOTOLIB_DATA=str(SB / "photolib"), PHOTOLIB_PORT=str(port),
                   PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        p = serverproc.Server(["--no-browser"], env=env, cwd=SB / "photolib/app")   # never the real library
        try:
            for _ in range(100):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2):
                        break
                except OSError:
                    time.sleep(0.1)
            t0 = time.time()
            p.interrupt()
            p.wait(15)
            self.assertLess(time.time() - t0, 10)
            out = p.output()
            self.assertIn("snapshot", out)
            self.assertNotIn("Traceback", out)
        finally:
            p.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
