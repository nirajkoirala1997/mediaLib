"""Quit / shutdown: live status, fenced teardown steps, worker cleanup, and quitting when the last desktop tab closes.
On a throwaway sandbox volume, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import http.client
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
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import legacy_config
import serverproc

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


def _stubborn_worker(_):
    """A pool worker that ignores SIGTERM: kill_workers must escalate to SIGKILL."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(60)


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-shutdown-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    _jpeg(SB / "Photos/camera_dump/A/IMG_0001.jpg", 1)
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.mirror, photolib.phone, photolib.scan, photolib.server
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real SSD
    P = photolib
    con = P.db.connect()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            P.scan.ingest(con, "Photos", workers=1)
    finally:
        con.close()


def tearDownModule():
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


def call(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}"}
    if body is not None:
        h["Content-Type"] = "application/json"
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, json.loads(data) if data[:1] in (b"{", b"[") else data


class ShutdownFlow(unittest.TestCase):
    """stop() in-process against a real listener (Handler), as the page drives it."""

    def setUp(self):
        s = P.server
        s._reset_shutdown()
        self.port = _free_port()
        self.phone_port = _free_port()
        self.patches = [mock.patch.object(s, "PORT", self.port),
                        mock.patch.object(s, "STUCK_EXIT_S", 600),     # the watchdog must never end the test run
                        mock.patch.object(s, "PHONE", P.phone.Phone(s.PhoneHandler, bind="127.0.0.1",
                                                                     port=self.phone_port, ip="127.0.0.1")),
                        mock.patch.object(s, "IMPORTER", None),
                        mock.patch.object(s, "_rescan_thread", None)]
        for p in self.patches:
            p.start()
        self.srv = ThreadingHTTPServer(("127.0.0.1", self.port), s.Handler)
        self.srv.daemon_threads = True
        s._server = self.srv
        self.loop = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.loop.start()
        self.out = io.StringIO()
        self.quiet = contextlib.redirect_stdout(self.out)
        self.quiet.__enter__()

    def tearDown(self):
        self.quiet.__exit__(None, None, None)
        s = P.server
        if s.PHONE:
            s.PHONE.disconnect()
        if self.loop.is_alive():
            self.srv.shutdown()
        self.srv.server_close()
        s._server = None
        for p in reversed(self.patches):
            p.stop()
        s._reset_shutdown()

    def wait_ready(self, timeout=15):
        seen, t0 = [], time.time()
        while time.time() - t0 < timeout:
            code, st = call(self.port, "GET", "/api/shutdown/status")
            self.assertEqual(code, 200)
            seen.append(st)
            if st["ready_to_close"]:
                return st, seen
            time.sleep(0.05)
        self.fail(f"never ready_to_close; last status {seen[-1] if seen else None}")

    def test_quit_reports_live_status_until_ready_to_close(self):
        s = P.server
        s.PHONE.connect()
        self.assertTrue(s.PHONE.on)
        snap = s.SNAP / "library.db"
        snap.unlink(missing_ok=True)
        idle = s.shutdown_status()
        self.assertEqual((idle["stage"], idle["stopping"], idle["ready_to_close"]), ("idle", False, False))

        code, st = call(self.port, "POST", "/api/shutdown", {})
        self.assertEqual(code, 200)
        self.assertTrue(st["ok"])
        self.assertFalse(st["ready_to_close"])          # never claims "done" up front
        self.assertEqual(st["stage"], "stopping")

        st, seen = self.wait_ready()
        self.assertEqual(st["stage"], "done")
        self.assertEqual(st["warnings"], [])
        self.assertTrue(st["phone_was_on"])
        self.assertIn("Phone disconnected", st["done"])
        self.assertIn("Database snapshot saved", st["done"])
        self.assertIn("safe to close", st["step"])
        self.assertFalse(s.PHONE.on)
        self.assertTrue(snap.exists())
        self.loop.join(5)                               # then the listener stops: the process would exit
        self.assertFalse(self.loop.is_alive())
        self.assertIn("disconnecting phone…", self.out.getvalue())       # the terminal shows the steps too

    def test_second_quit_is_idempotent_and_shutdown_status_tracks_it(self):
        gate = threading.Event()
        with mock.patch.object(P.server, "snapshot", lambda: gate.wait(10)):
            code, a = call(self.port, "POST", "/api/shutdown", {})
            time.sleep(0.2)
            code2, b = call(self.port, "POST", "/api/shutdown", {})
            self.assertEqual((code, code2), (200, 200))
            self.assertTrue(b["stopping"])
            self.assertEqual(b["step"], "Saving database snapshot…")
            gate.set()
            st, _ = self.wait_ready()
        self.assertEqual(st["warnings"], [])

    def test_a_failing_step_is_a_warning_not_a_hang(self):
        s = P.server
        s.PHONE.connect()
        boom = mock.Mock(side_effect=RuntimeError("phone wedged"))
        with mock.patch.object(s.PHONE, "disconnect", boom), \
                mock.patch.object(s, "_cleanup_exports", mock.Mock(side_effect=OSError("tmp gone"))), \
                mock.patch.object(s, "snapshot", mock.Mock(side_effect=RuntimeError("disk full"))):
            call(self.port, "POST", "/api/shutdown", {})
            st, _ = self.wait_ready()
        w = " | ".join(st["warnings"])
        for bit in ("phone wedged", "tmp gone", "disk full"):
            self.assertIn(bit, w)
        self.assertNotIn("Database snapshot saved", st["done"])
        self.loop.join(5)
        self.assertFalse(self.loop.is_alive())          # _server.shutdown() still ran
        self.assertIn("WARNING", self.out.getvalue())   # and the terminal heard about it too

    def test_a_hanging_step_is_left_behind_after_its_budget(self):
        never = threading.Event()
        with mock.patch.object(P.server, "SNAPSHOT_S", 0.5), \
                mock.patch.object(P.server, "snapshot", lambda: never.wait(30)):
            t0 = time.time()
            call(self.port, "POST", "/api/shutdown", {})
            st, _ = self.wait_ready()
        self.assertLess(time.time() - t0, 5)
        self.assertTrue(any("snapshot didn't finish in time" in w for w in st["warnings"]), st["warnings"])
        never.set()

    def test_force_cuts_a_slow_stop_short(self):
        never = threading.Event()
        with mock.patch.object(P.server, "snapshot", lambda: never.wait(60)):
            call(self.port, "POST", "/api/shutdown", {})
            time.sleep(0.5)
            code, st = call(self.port, "POST", "/api/shutdown", {"force": True})
            self.assertEqual(code, 200)
            self.assertTrue(st["forced"])
            t0 = time.time()
            st, _ = self.wait_ready()
        self.assertLess(time.time() - t0, P.server.FORCE_S + 2)
        self.assertTrue(st["warnings"])
        never.set()

    def test_snapshot_never_runs_beside_a_writer_that_would_not_stop(self):
        s = P.server
        release = threading.Event()
        stubborn = threading.Thread(target=release.wait, args=(30,), daemon=True)   # ignores _stopping
        stubborn.start()
        snap = mock.Mock()
        try:
            with mock.patch.object(s, "_rescan_thread", stubborn), mock.patch.object(s, "GRACE_S", 0.5), \
                    mock.patch.object(s, "snapshot", snap):
                call(self.port, "POST", "/api/shutdown", {})
                st, _ = self.wait_ready()
        finally:
            release.set()
        snap.assert_not_called()
        w = " | ".join(st["warnings"])
        self.assertIn("rescan didn't stop", w)
        self.assertIn("snapshot skipped", w)

    def test_snapshot_waits_for_a_move_in_progress(self):
        s = P.server
        order = []
        s.organize._lock.acquire()                      # a move is running in some request

        def finish_move():
            time.sleep(0.6)
            order.append("move done")
            s.organize._lock.release()
        threading.Thread(target=finish_move, daemon=True).start()
        with mock.patch.object(s, "snapshot", lambda: order.append("snapshot")):
            call(self.port, "POST", "/api/shutdown", {})
            time.sleep(0.3)
            _, st = call(self.port, "GET", "/api/shutdown/status")
            self.assertEqual(st["step"], "Waiting for a move or trash to finish…")
            st, _ = self.wait_ready()
        self.assertEqual(order, ["move done", "snapshot"])
        self.assertEqual(st["warnings"], [])
        self.assertFalse(s.organize._lock.locked())

    def test_rescan_progress_shows_while_it_winds_down(self):
        s = P.server
        release = threading.Event()
        t = threading.Thread(target=release.wait, args=(5,), daemon=True)
        t.start()
        with s._rescan_lock:
            s._rescan_state.update(phase="derive", phase_done=42, phase_total=100)
        try:
            with mock.patch.object(s, "_rescan_thread", t), mock.patch.object(s, "snapshot", mock.Mock()):
                call(self.port, "POST", "/api/shutdown", {})
                time.sleep(0.4)
                _, st = call(self.port, "GET", "/api/shutdown/status")
                self.assertEqual((st["step"], st["detail"]), ("Stopping rescan…", "42/100"))
                release.set()
                st, _ = self.wait_ready()
            self.assertIn("Rescan stopped", st["done"])
        finally:
            release.set()
            with s._rescan_lock:
                s._rescan_state.update(phase="idle", phase_done=0, phase_total=0)

    def test_client_stream_tells_the_page_and_tracks_the_tab(self):
        s = P.server
        fired = []
        pres = s.Presence(grace=0.3, on_empty=lambda: fired.append(1), enabled=True)
        with mock.patch.object(s, "PRESENCE", pres):
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            sock.sendall(f"GET /api/client?tab=tab-one-1 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
            head = sock.recv(4096).decode()
            self.assertIn("200", head.split("\r\n")[0])
            self.assertIn("text/event-stream", head)
            for _ in range(50):
                if pres.state()["tabs"] == 1:
                    break
                time.sleep(0.02)
            self.assertEqual(pres.state(), {"tabs": 1, "armed": True, "enabled": True, "closing_in": None})
            with mock.patch.object(s, "snapshot", mock.Mock()):
                call(self.port, "POST", "/api/shutdown", {})
                buf = b""
                t0 = time.time()
                while b"event: stopping" not in buf and time.time() - t0 < 5:
                    buf += sock.recv(4096)
                self.assertIn(b"event: stopping", buf)  # a Ctrl-C / other tab's Quit shows on this page too
                self.assertTrue(s._stop_done.wait(5))
            sock.close()
            for _ in range(100):
                if pres.state()["tabs"] == 0:
                    break
                time.sleep(0.02)
            self.assertEqual(pres.state()["tabs"], 0)

    def test_closing_the_last_tab_quits_after_the_grace_period(self):
        s = P.server
        pres = s.Presence(grace=0.4, on_empty=lambda: s.request_shutdown(reason="browser closed"), enabled=True)
        with mock.patch.object(s, "PRESENCE", pres), mock.patch.object(s, "snapshot", mock.Mock()):
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            sock.sendall(f"GET /api/client?tab=tab-two-2 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
            sock.recv(4096)
            time.sleep(0.2)
            sock.close()                                # a force-quit browser: no bye, the socket just closes
            st, _ = self.wait_ready()
        self.assertEqual(st["reason"], "browser closed")

    def test_bye_endpoint(self):
        s = P.server
        pres = s.Presence(grace=10, enabled=False)
        pres.open("tab-three")
        with mock.patch.object(s, "PRESENCE", pres):
            code, body = call(self.port, "POST", "/api/client/bye", {"tab": "tab-three"})
        self.assertEqual((code, body), (200, {"ok": True}))
        self.assertEqual(pres.state()["tabs"], 0)
        self.assertIsNotNone(pres.state()["closing_in"])
        self.assertEqual(call(self.port, "GET", "/api/client?tab=x")[0], 400)   # a malformed tab id


class PresenceRules(unittest.TestCase):
    """When closing tabs quits, and when it must not."""

    def make(self, grace=0.25, enabled=True):
        self.fired = []
        return P.server.Presence(grace=grace, on_empty=lambda: self.fired.append(time.time()), enabled=enabled)

    def test_nothing_happens_until_a_tab_has_connected(self):
        p = self.make()
        p.close("never-opened")
        p.bye("never-opened")
        time.sleep(0.4)
        self.assertEqual(self.fired, [])
        self.assertFalse(p.state()["armed"])

    def test_last_tab_closing_fires_once_after_the_grace(self):
        p = self.make()
        p.open("a")
        t0 = time.time()
        p.bye("a")                                      # pagehide beacon, then the stream closes too
        p.close("a")
        time.sleep(0.5)
        self.assertEqual(len(self.fired), 1)
        self.assertGreaterEqual(self.fired[0] - t0, 0.2)

    def test_a_second_tab_keeps_it_running(self):
        p = self.make()
        p.open("a")
        p.open("b")
        p.close("a")
        time.sleep(0.4)
        self.assertEqual(self.fired, [])
        p.close("b")
        time.sleep(0.4)
        self.assertEqual(len(self.fired), 1)

    def test_a_reload_within_the_grace_cancels(self):
        p = self.make(grace=0.4)
        p.open("old")
        p.bye("old")
        time.sleep(0.1)
        p.nudge()                                       # GET / of the reloading page
        p.open("new")                                   # its stream
        p.close("old")                                  # the old stream's EOF arrives late
        time.sleep(0.6)
        self.assertEqual(self.fired, [])
        self.assertEqual(p.state()["tabs"], 1)

    def test_nudge_extends_the_countdown(self):
        p = self.make(grace=0.3)
        p.open("a")
        p.close("a")
        time.sleep(0.2)
        p.nudge()
        time.sleep(0.2)
        self.assertEqual(self.fired, [])
        time.sleep(0.25)
        self.assertEqual(len(self.fired), 1)

    def test_disabled_never_fires(self):
        p = self.make(enabled=False)
        p.open("a")
        p.close("a")
        time.sleep(0.4)
        self.assertEqual(self.fired, [])


class Workers(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "SIGTERM/SIGKILL are POSIX: Windows worker shutdown comes in phase 2")
    def test_kill_workers_escalates_to_sigkill_and_reaps(self):
        from concurrent.futures import ProcessPoolExecutor
        s = P.scan
        ex = ProcessPoolExecutor(2)
        with s._pools_lock:
            s._POOLS.add(ex)
        try:
            ex.submit(_stubborn_worker, 0)
            ex.submit(_stubborn_worker, 1)
            for _ in range(100):
                procs = list((ex._processes or {}).values())
                if len(procs) == 2 and all(p.is_alive() for p in procs):
                    break
                time.sleep(0.05)
            time.sleep(1.0)                             # both are inside the task, ignoring SIGTERM
            t0 = time.time()
            killed = s.kill_workers()
            self.assertEqual(killed, 2)
            self.assertLess(time.time() - t0, s.KILL_GRACE_S + 3)
            self.assertTrue(all(not p.is_alive() for p in procs))
            self.assertTrue(all(p.exitcode == -signal.SIGKILL for p in procs))
        finally:
            with s._pools_lock:
                s._POOLS.discard(ex)
            ex.shutdown(wait=True, cancel_futures=True)

    def test_ingest_pool_is_registered_for_kill_workers(self):
        s = P.scan
        for i in range(3):
            _jpeg(SB / f"Photos/ingest-pool/IMG_{i}.jpg", 10 + i)
        seen = []
        real = s.progress
        con = P.db.connect()
        try:
            with mock.patch.object(s, "progress", lambda n, t, every=200: (seen.append(len(s._POOLS)), real(n, t))), \
                    contextlib.redirect_stdout(io.StringIO()):
                s.ingest(con, "Photos", workers=2)
        finally:
            con.close()
        self.assertTrue(seen and all(n >= 1 for n in seen), seen)
        self.assertEqual(len(s._POOLS), 0)              # and unregistered once done

    def test_ingest_stops_when_asked(self):
        con = P.db.connect()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                r = P.scan.ingest(con, "Photos", workers=1, stop=lambda: True)
        finally:
            con.close()
        self.assertEqual(r, {"added": 0, "missing": 0, "stopped": True})


class RealProcess(unittest.TestCase):
    """The server as the terminal runs it: Quit (with a phone connected), and closing the browser."""

    def start(self, *args):
        self.port, phone_port = _free_port(), _free_port()
        env = dict(os.environ, PYTHONPATH=f"{SB / 'photolib/app'}{os.pathsep}{VENDOR}", PHOTOLIB_DATA=str(SB / "photolib"), PHOTOLIB_PORT=str(self.port),
                   PHOTOLIB_PHONE_PORT=str(phone_port), PHOTOLIB_PHONE_BIND="127.0.0.1", PHOTOLIB_PHONE_IP="127.0.0.1",
                   PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONWARNINGS="always::ResourceWarning")
        env.pop("PHOTOLIB_NO_AUTO_QUIT", None)
        p = serverproc.Server(["--no-browser", *args], env=env, cwd=SB / "photolib/app")   # never the real library
        self.addCleanup(p.close)
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/state", timeout=2):
                    return p
            except OSError:
                time.sleep(0.1)
        self.fail("server did not start")

    def assert_clean(self, p, out):
        self.assertEqual(p.returncode, 0, out)
        for bad in ("Traceback", "ResourceWarning", "leaked", "Exception in thread"):
            self.assertNotIn(bad, out)

    def test_quit_with_phone_connected_exits_cleanly(self):
        p = self.start()
        self.assertEqual(call(self.port, "POST", "/api/phone/connect", {})[0], 200)
        code, st = call(self.port, "POST", "/api/shutdown", {})
        self.assertEqual(code, 200)
        self.assertFalse(st["ready_to_close"])
        last = st
        while True:
            try:
                _, last = call(self.port, "GET", "/api/shutdown/status")
            except OSError:
                break                                   # the listener is gone
            if last["ready_to_close"]:
                break
            time.sleep(0.1)
        self.assertTrue(last["ready_to_close"], last)
        self.assertTrue(last["phone_was_on"])
        self.assertIn("Phone disconnected", last["done"])
        p.wait(10)
        out = p.output()
        self.assert_clean(p, out)
        self.assertIn("disconnecting phone", out)
        self.assertIn("snapshot written", out)

    def test_closing_the_browser_tab_stops_the_server(self):
        p = self.start()
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.sendall(f"GET /api/client?tab=browser-tab-1 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        self.assertIn(b"text/event-stream", sock.recv(4096))
        time.sleep(0.3)
        sock.close()                                    # as a force-quit browser leaves it
        t0 = time.time()
        p.wait(20)
        self.assertLess(time.time() - t0, 15)
        out = p.output()
        self.assert_clean(p, out)
        self.assertIn("browser tab was closed", out)

    def test_no_auto_quit_flag_keeps_it_running(self):
        p = self.start("--no-auto-quit")
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.sendall(f"GET /api/client?tab=browser-tab-2 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        sock.recv(4096)
        sock.close()
        time.sleep(6.5)                                 # past the 5 s grace
        self.assertIsNone(p.poll())
        p.interrupt()
        p.wait(15)
        self.assert_clean(p, p.output())


if __name__ == "__main__":
    unittest.main(verbosity=2)
