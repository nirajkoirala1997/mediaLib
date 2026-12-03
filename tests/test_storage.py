"""The library drive missing at start, pulled out while the app runs, and plugged back in (server.storage_watch).

The code runs from one sandbox folder (the "Mac"), the library from another (the "drive", via PHOTOLIB_DATA), and
the drive is "pulled out" by renaming its folder away. Never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import legacy_config

REAL_APP = Path(__file__).resolve().parents[1]
VENDOR = REAL_APP.parent / "vendor"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _jpeg(path):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (90, 120, 200)).save(path, "JPEG")


class Storage(unittest.TestCase):
    def setUp(self):
        self.sb = Path(tempfile.mkdtemp(prefix="photolib-storage-"))
        self.addCleanup(shutil.rmtree, self.sb, True)
        app = self.sb / "mac/app"
        shutil.copytree(REAL_APP / "photolib", app / "photolib", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(REAL_APP / "web", app / "web")
        self.drive = self.sb / "drive"
        self.gone = self.sb / "drive-unplugged"
        self.data = self.drive / "photolib"
        self.port = _free_port()
        self.log = self.sb / "server.log"
        self.env = dict(os.environ, PYTHONPATH=f"{app}{os.pathsep}{VENDOR}", PHOTOLIB_DATA=str(self.data),
                        PHOTOLIB_PORT=str(self.port), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
                        PHOTOLIB_NO_AUTO_QUIT="1", PYTHONFAULTHANDLER="1")   # stacks of a hung server: _dump_stacks
        self.env.pop("PHOTOLIB_RESTART", None)
        self.app = app

    def make_drive(self):
        legacy_config.write(self.data)
        _jpeg(self.drive / "Photos/camera_dump/A/IMG_0001.jpg")

    def start(self):
        out = open(self.log, "ab")
        tree = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32"
                else {"start_new_session": True})      # so cleanup can end the launcher *and* the server under it
        p = subprocess.Popen([sys.executable, "-m", "photolib.launch", "--no-browser"], env=self.env,
                             cwd=self.app, stdout=out, stderr=subprocess.STDOUT, **tree)   # never the real library
        out.close()
        self.launcher = p

        def cleanup():
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            else:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                pass
        self.addCleanup(cleanup)
        self.wait_for(lambda: self.get("/api/storage")[0] == 200, "server did not start")
        return p

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=3) as r:
                body = r.read()
                return r.status, (json.loads(body) if "json" in r.headers.get("Content-Type", "") else body.decode())
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)
        except OSError:
            return None, None

    def post(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def wait_for(self, cond, msg, timeout=60):         # CI runners (macOS) can be slow to start a server
        end = time.time() + timeout
        while time.time() < end:
            try:
                if cond():
                    return
            except Exception:
                pass
            time.sleep(0.2)
        self._dump_stacks()
        self.fail(f"{msg}\n--- server log ---\n{self.log.read_text(errors='replace') if self.log.exists() else ''}")

    def _dump_stacks(self):
        """A server under the launcher that stopped answering: SIGABRT makes faulthandler write every thread's
        stack to its output (the log), so a CI failure shows where it hangs. POSIX only."""
        launcher = getattr(self, "launcher", None)
        if launcher is None or sys.platform == "win32" or launcher.poll() is not None:
            return
        kids = subprocess.run(["pgrep", "-P", str(launcher.pid)], capture_output=True, text=True).stdout.split()
        for pid in kids:
            try:
                os.kill(int(pid), signal.SIGABRT)
            except (OSError, ValueError):
                pass
        if kids:
            time.sleep(1.0)

    def state(self):
        return self.get("/api/storage")[1]["state"]

    def stream_events(self, seconds=3.0):
        """Open the tab stream (/api/client) as a page does and return what it says within `seconds`."""
        s = socket.create_connection(("127.0.0.1", self.port), timeout=seconds)
        s.sendall(f"GET /api/client?tab=storagetest1 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        got, end = b"", time.time() + seconds
        try:
            while time.time() < end and b"event: storage" not in got:
                chunk = s.recv(4096)
                if not chunk:
                    break
                got += chunk
        except OSError:
            pass
        finally:
            s.close()
        return got.decode(errors="replace")

    def assert_offline_api(self, expected_state):
        code, body = self.get("/api/state")
        self.assertEqual(code, 503)
        self.assertEqual(body["storage"]["state"], expected_state)
        code, body = self.post("/api/move", {"ids": [1], "dest": "Photos/Travel"})
        self.assertEqual(code, 503)                     # nothing that writes the library runs without it
        code, page = self.get("/")
        self.assertEqual(code, 200)
        self.assertIn("Storage not found", page)
        self.assertEqual(self.get("/web/tokens.css")[0], 200)

    def test_start_without_drive_then_plug_in(self):
        p = self.start()
        self.assertEqual(self.state(), "missing")
        self.assert_offline_api("missing")
        self.assertIn("event: storage", self.stream_events())
        time.sleep(1.5)
        self.assertFalse(self.drive.exists(), "waiting must not create anything where the drive would be")

        self.make_drive()
        (self.data / "library.db").touch()              # a library the server can find
        self.wait_for(lambda: self.state() == "online", "did not open the library once the drive appeared")
        code, st = self.get("/api/state")
        self.assertEqual((code, st["ok"]), (200, True))
        self.assertEqual(st["pid"], p.pid)              # restarted under the same launcher, same port
        self.assertIsNone(p.poll())

    @unittest.skipIf(sys.platform == "win32", "Windows won't rename a folder the server has open; phase 3 simulates a pulled drive")
    def test_pulled_out_while_running_then_back(self):
        self.make_drive()
        p = self.start()
        self.wait_for(lambda: self.get("/api/state")[0] == 200 and self.get("/api/state")[1]["media"] >= 1,
                      "library did not open")
        self.assertEqual(self.state(), "online")

        self.drive.rename(self.gone)                    # pull the drive out
        self.wait_for(lambda: self.state() == "lost", "did not notice the drive was gone")
        self.assert_offline_api("lost")
        self.assertIn("event: storage", self.stream_events())
        time.sleep(1.5)
        made = sorted(x.relative_to(self.drive).as_posix() for x in self.drive.rglob("*")) if self.drive.exists() else None
        self.assertIsNone(made, f"nothing may be written where the drive was: {made}")
        self.assertIsNone(p.poll(), "the app must survive a pulled drive")

        self.gone.rename(self.drive)                    # plug it back in
        self.wait_for(lambda: self.state() == "online", "did not reopen the library")
        code, st = self.get("/api/state")
        self.assertEqual((code, st["media"], st["pid"]), (200, 1, p.pid))

        self.assertEqual(self.post("/api/shutdown", {})[0], 200)
        p.wait(20)
        self.assertEqual(p.returncode, 0)
        log = self.log.read_text(errors="replace")
        self.assertIn("restarting (lost)", log)
        self.assertIn("restarting (found)", log)
        self.assertNotIn("Traceback", log)

    def test_remembers_where_the_library_was(self):
        """Running from the Mac, the library's place is noted next to app/, so a start without the drive names it."""
        script = (
            "import os, json; from pathlib import Path; from photolib import db, drives\n"
            "os.environ.pop('PHOTOLIB_DATA')\n"
            "drives.ROOTS = []                  # no drives: never the computer's own C:/D: (Windows runners)\n"
            "assert db.remembered() is None\n"
            "assert db.remember(Path(os.environ['DRIVE']))\n"
            "assert db.remembered() == Path(os.environ['DRIVE'])\n"
            "assert not db.remember(Path(os.environ['DRIVE']))      # unchanged: not rewritten\n"
            "assert not db.remember(db.APP.parent)                  # running from the drive itself: never\n"
            "print(json.loads(db.LOCATION.read_text())['drive'])\n")
        r = subprocess.run([sys.executable, "-c", script], env={**self.env, "DRIVE": str(self.data)}, cwd=self.app,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "drive")
        self.assertTrue((self.sb / "mac/library-location.json").is_file())

    def test_backup_drive_sorting_first_is_never_the_library(self):
        """Two drives both holding photolib/library.db (a backup made by copying): the remembered one wins, and a
        backup target (mirror marker) is never taken for the library."""
        vols = self.sb / "Volumes"
        for name in ("A_Backup", "B_Library"):
            legacy_config.write(vols / name / "photolib")
            (vols / name / "photolib/library.db").touch()
            (vols / name / "Photos").mkdir(parents=True)
        script = (
            "import os, json, sys; from pathlib import Path; from photolib import db, drives\n"
            "os.environ.pop('PHOTOLIB_DATA'); vols = Path(sys.argv[1])\n"
            "drives.ROOTS = [vols]              # the plugged-in drives are these, not the computer's own\n"
            "print(db.find_root(vols).parent.name)\n"                     # nothing known: first by name
            "db.remember(vols / 'B_Library/photolib')\n"
            "print(db.find_root(vols).parent.name)\n"                     # remembered drive first
            "db.LOCATION.unlink()\n"
            "(vols / 'A_Backup/.photolib-target.json').write_text('{}')\n"
            "print(db.find_root(vols).parent.name)\n")                    # a backup target is skipped
        r = subprocess.run([sys.executable, "-c", script, str(vols)], env=self.env, cwd=self.app,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["A_Backup", "B_Library", "B_Library"])

    def test_quit_while_waiting(self):
        p = self.start()
        self.assertEqual(self.state(), "missing")
        code, st = self.post("/api/shutdown", {})
        self.assertEqual(code, 200)
        p.wait(20)
        self.assertEqual(p.returncode, 0)
        self.assertFalse(self.drive.exists())
        log = self.log.read_text(errors="replace")
        self.assertNotIn("Traceback", log)
        self.assertNotIn("WARNING", log)


if __name__ == "__main__":
    unittest.main()
