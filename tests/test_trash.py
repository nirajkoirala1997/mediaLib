"""Trash, tested on a throwaway sandbox volume, never the real library.

Run:  ./run.command unittest discover -s app/tests -v

The sandbox is a temp folder laid out like the SSD (photolib/app/photolib + Photos/),
with a copy of the package inside it, so ROOT/VOLUME resolve into the sandbox.
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import legacy_config
from photolib.paths import to_rel
import urllib.error
import urllib.request
from pathlib import Path

REAL_APP = Path(__file__).resolve().parents[1]
VENDOR = REAL_APP.parent / "vendor"
PORT = 18765 + os.getpid() % 1000
SB = None          # sandbox volume
P = None           # the sandboxed photolib package modules


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def setUpModule():
    global SB, P
    os.environ.pop("PHOTOLIB_DATA", None)       # the sandbox must be found from its own layout, never overridden
    SB = Path(tempfile.mkdtemp(prefix="photolib-sandbox-"))
    legacy_config.write(SB / "photolib")       # the dumps / hand-made folders these tests use
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib",
                    ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos"
    a = lib / "camera_dump/A"
    jpeg(a / "IMG_0001.jpg", 1)
    (a / "IMG_0001.mov").write_bytes(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + os.urandom(4000))   # Live Photo
    (a / "IMG_0001.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')
    jpeg(a / "IMG_0002.jpg", 2)
    jpeg(lib / "camera_dump/B/IMG_0003.jpg", 3)
    jpeg(lib / "camera_dump/B/IMG_0004.jpg", 4)
    (lib / "old phone").mkdir(parents=True)
    shutil.copy2(a / "IMG_0002.jpg", lib / "old phone/copy_of_0002.jpg")                       # exact duplicate
    jpeg(lib / "Travel/Goa/IMG_0100.jpg", 9)                                                         # hand-made (D8)

    global _saved
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.organize, photolib.scan, photolib.server
    assert photolib.db.VOLUME == SB.resolve() or photolib.db.VOLUME == SB, photolib.db.VOLUME   # never the real SSD
    P = photolib
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(P.db.connect(), "Photos", workers=1)


_saved = None      # the real photolib modules and sys.path, put back after this module


def tearDownModule():
    # Later test modules must get the real package back, not the sandbox copy.
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


def snapshot_files():
    """{volume-relative path: sha256} for every file outside the Trash."""
    out = {}
    for d, dirs, files in os.walk(SB / "Photos"):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in files:
            p = os.path.join(d, f)
            out[to_rel(p, SB)] = sha(p)
    return out


def mid(db, rel):
    return db.execute("SELECT id FROM media WHERE rel_path=?", ("Photos/" + rel,)).fetchone()[0]


class Trash(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()
        P.server._local.__dict__.clear()          # fresh per-thread connection in server helpers
        self.before = snapshot_files()

    def tearDown(self):
        # Every test must leave the library byte-identical and the Trash empty of live batches.
        self.assertEqual(snapshot_files(), self.before)
        self.assertEqual(self.db.execute("SELECT count(*) FROM trash WHERE state='trashed'").fetchone()[0], 0)
        self.db.close()

    def test_roundtrip_with_companions_and_removed_folder(self):
        o = P.organize
        ids = [mid(self.db, "camera_dump/A/IMG_0001.jpg"), mid(self.db, "camera_dump/A/IMG_0002.jpg")]
        r = o.trash(self.db, ids)
        self.assertEqual(r["trashed"], 3)                                     # jpg + Live .mov + IMG_0002
        self.assertEqual(r["failed"], [])
        tb = SB / o.TRASH / r["batch"] / "camera_dump/A"
        self.assertEqual(sorted(os.listdir(tb)), ["IMG_0001.jpg", "IMG_0001.mov", "IMG_0001.xmp", "IMG_0002.jpg"])
        self.assertEqual(os.listdir(SB / "Photos/camera_dump/A"), [])
        row = self.db.execute("SELECT * FROM trash WHERE batch=?", (r["batch"],)).fetchone()
        self.assertEqual((row["files"], row["state"]), (3, "trashed"))

        # Hidden everywhere except the Trash view; the duplicate's other copy still shows.
        tl = P.server.timeline()
        self.assertNotIn(ids[0], tl["id"])
        self.assertNotIn(ids[1], tl["id"])
        self.assertIn(mid(self.db, "old phone/copy_of_0002.jpg"), tl["id"])
        self.assertEqual(P.server.folder_items("Photos/camera_dump/A")["id"], [])
        f = P.server.folders()
        self.assertEqual(f["Photos/camera_dump"]["n"], 2)
        self.assertFalse(any(".photolib-trash" in k for k in f))
        self.assertEqual(sorted(o.trash_list(self.db)["id"]), sorted(ids + [mid_mov(self.db, r["batch"])]))

        # A rescan does not report trashed files as missing.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            P.scan.ingest(self.db, "Photos", workers=1)
        self.assertIn("0 missing from disk", out.getvalue())

        # The source folder is removed meanwhile; Restore recreates it.
        os.rmdir(SB / "Photos/camera_dump/A")
        u = o.undo(self.db, r["batch"])
        self.assertEqual((u["undone"], u["failed"]), (3, []))
        self.assertEqual(self.db.execute("SELECT state FROM trash WHERE batch=?", (r["batch"],)).fetchone()[0], "restored")
        self.assertFalse((SB / o.TRASH / r["batch"]).exists())               # empty batch folder pruned
        self.assertIn(ids[0], P.server.timeline()["id"])

    def test_restore_one_photo(self):
        o = P.organize
        a, b = mid(self.db, "camera_dump/B/IMG_0003.jpg"), mid(self.db, "camera_dump/B/IMG_0004.jpg")
        r = o.trash(self.db, [a, b])
        self.assertEqual(o.undo(self.db, r["batch"], [a])["undone"], 1)
        self.assertIn(a, P.server.timeline()["id"])
        self.assertNotIn(b, P.server.timeline()["id"])
        tl = o.trash_list(self.db)
        self.assertEqual((tl["id"], tl["batches"][0]["files"]), ([b], 1))
        self.assertEqual(self.db.execute("SELECT state FROM trash WHERE batch=?", (r["batch"],)).fetchone()[0], "trashed")
        o.undo(self.db, r["batch"], [b])
        self.assertEqual(self.db.execute("SELECT state FROM trash WHERE batch=?", (r["batch"],)).fetchone()[0], "restored")

    def test_handmade_folder_needs_named_confirmation(self):
        o = P.organize
        t = mid(self.db, "Travel/Goa/IMG_0100.jpg")
        with self.assertRaises(o.NeedsConfirm) as cm:
            o.trash(self.db, [t])
        self.assertEqual(cm.exception.folders, ["Travel"])
        with self.assertRaises(o.NeedsConfirm):
            o.trash(self.db, [t], confirm=["Wedding"])
        self.assertTrue((SB / "Photos/Travel/Goa/IMG_0100.jpg").exists())
        r = o.trash(self.db, [t], confirm=["Travel"])
        self.assertEqual(r["trashed"], 1)
        o.undo(self.db, r["batch"])

    def test_preview_checks_without_moving(self):
        o = P.organize
        t = mid(self.db, "Travel/Goa/IMG_0100.jpg")
        a = mid(self.db, "camera_dump/B/IMG_0003.jpg")
        with self.assertRaises(o.NeedsConfirm) as cm:
            o.trash(self.db, [t, a], preview=True)
        self.assertEqual(cm.exception.folders, ["Travel"])
        self.assertEqual(o.trash(self.db, [t, a], confirm=["Travel"], preview=True), {"ok": True, "total": 2})
        self.assertTrue((SB / "Photos/Travel/Goa/IMG_0100.jpg").exists())

    def test_progress_callback(self):
        o = P.organize
        ids = [mid(self.db, "camera_dump/A/IMG_0001.jpg"), mid(self.db, "camera_dump/B/IMG_0003.jpg"),
               mid(self.db, "camera_dump/B/IMG_0004.jpg")]
        calls = []
        r = o.trash(self.db, ids, progress=lambda d, t, b: calls.append((d, t, b)))
        self.assertEqual(len(calls), 3)
        self.assertEqual([c[1] for c in calls], [3, 3, 3])
        self.assertEqual([c[0] for c in calls], sorted(c[0] for c in calls))
        self.assertEqual(calls[-1], (3, 3, r["bytes"]))
        o.undo(self.db, r["batch"])

    def test_moves_never_touch_trashed_files(self):
        o = P.organize
        a = mid(self.db, "camera_dump/B/IMG_0003.jpg")
        r = o.trash(self.db, [a])
        self.assertEqual(o.move(self.db, [a], "Photos/old phone")["moved"], 0)
        with self.assertRaises(o.MoveError):
            o.trash(self.db, [a])                                             # already in the Trash
        with self.assertRaises(o.MoveError):
            o.move(self.db, [mid(self.db, "camera_dump/A/IMG_0002.jpg")], o.TRASH)   # can't move *into* it
        o.undo(self.db, r["batch"])

    def test_survives_server_restart(self):
        env = dict(os.environ, PYTHONPATH=f"{SB / 'photolib/app'}{os.pathsep}{VENDOR}", PHOTOLIB_DATA=str(SB / "photolib"), PHOTOLIB_PORT=str(PORT),
                   PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        base = f"http://127.0.0.1:{PORT}"

        def start():
            p = subprocess.Popen([sys.executable, "-m", "photolib.server", "--no-browser"], env=env, cwd=SB / "photolib/app",   # never the real library
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(100):
                try:
                    get("/api/state")
                    return p
                except OSError:
                    time.sleep(0.1)
            p.kill()
            self.fail("server did not start")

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

        a = mid(self.db, "camera_dump/B/IMG_0004.jpg")
        t = mid(self.db, "Travel/Goa/IMG_0100.jpg")
        p = start()
        try:
            code, body = post("/api/trash", {"ids": [t]})
            self.assertEqual((code, body["confirm"]), (409, ["Travel"]))
            code, body = post("/api/trash", {"ids": [t], "preview": True})
            self.assertEqual((code, body["confirm"]), (409, ["Travel"]))
            code, body = post("/api/trash", {"ids": [t], "preview": True, "confirm": ["Travel"]})
            self.assertEqual((code, body), (200, {"ok": True, "total": 1}))
            self.assertTrue((SB / "Photos/Travel/Goa/IMG_0100.jpg").exists())         # preview moved nothing
            code, r = post("/api/trash", {"ids": [a]})
            self.assertEqual((code, r["trashed"]), (200, 1))
            st = get("/api/state")
            self.assertEqual(st["trash"], 1)                                            # still the integer count
            self.assertEqual(st["trash_job"], {"running": False, "done": 1, "total": 1, "bytes": r["bytes"],
                                               "error": None})
            post("/api/shutdown", {})
            p.wait(10)
        finally:
            p.kill() if p.poll() is None else None
        p = start()
        try:
            tl = get("/api/trash")
            self.assertEqual((tl["id"], tl["batches"][0]["batch"]), ([a], r["batch"]))
            self.assertNotIn(a, get("/api/timeline")["id"])
            code, u = post("/api/restore", {"batch": r["batch"]})
            self.assertEqual((code, u["undone"]), (200, 1))
            self.assertIn(a, get("/api/timeline")["id"])
            self.assertEqual(get("/api/trash")["id"], [])
            post("/api/shutdown", {})
            p.wait(10)
        finally:
            p.kill() if p.poll() is None else None


def mid_mov(db, batch):
    return db.execute("SELECT media_id FROM move_log WHERE batch=? AND dst LIKE '%.mov'", (batch,)).fetchone()[0]


if __name__ == "__main__":
    unittest.main()
