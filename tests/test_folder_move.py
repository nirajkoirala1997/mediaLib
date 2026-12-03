"""Moving whole folders (organize.move_folders), on a throwaway sandbox volume (never the real library).
Every test undoes what it did; tearDown checks the library is byte-identical, every folder (empty ones too) is
back, and the folders the move made are gone.

Run:  ./run.command unittest discover -s app/tests -v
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
import urllib.error
import urllib.request

import legacy_config
from photolib.paths import to_rel
from pathlib import Path

REAL_APP = Path(__file__).resolve().parents[1]
VENDOR = REAL_APP.parent / "vendor"
PORT = 19765 + os.getpid() % 1000
SB = None
P = None
_saved = None
DUMP = "Photos/camera_dump"


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-foldermove-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos"
    d = lib / "camera_dump"
    jpeg(d / "2012-02-10/IMG_1.jpg", 1)
    (d / "2012-02-10/IMG_1.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')        # sidecar
    (d / "2012-02-10/notes.txt").write_text("keep me")                                    # not media
    (d / "2012-02-10/.DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")                     # litter
    jpeg(d / "2012-02-10/sub/IMG_2.jpg", 2)                                               # nested
    (d / "2012-02-10/sub/._IMG_2.jpg").write_bytes(b"\x00\x05\x16\x07")                   # AppleDouble litter
    (d / "2012-02-10/empty").mkdir()                                                      # empty subfolder
    jpeg(d / "2012-02-12/IMG_3.jpg", 3)
    (d / "2012-02-13").mkdir()                                                            # an empty folder
    jpeg(lib / "Travel/Goa/IMG_9.jpg", 9)                                                 # hand-made
    jpeg(lib / "Travel/2012-02-12/IMG_8.jpg", 8)                                          # a name clash
    (lib / "Inbox").mkdir()
    (lib / "organised/2024").mkdir(parents=True)

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.cleanup, photolib.db, photolib.organize, photolib.scan, photolib.server
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real SSD
    P = photolib
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(P.db.connect(), "Photos", workers=1)


def tearDownModule():
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


def tree():
    """Every folder and file under Photos (litter included), files by sha256; the app's dot folders left out."""
    out = {}
    for d, dirs, fs in os.walk(SB / "Photos"):
        dirs[:] = [x for x in dirs if not x.startswith(".photolib")]
        out[to_rel(d, SB)] = None
        for f in fs:
            p = os.path.join(d, f)
            out[to_rel(p, SB)] = hashlib.sha256(Path(p).read_bytes()).hexdigest()
    return out


def mid(db, rel):
    return db.execute("SELECT id FROM media WHERE rel_path = ?", (rel,)).fetchone()[0]


class FolderMove(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()
        self.O = P.organize
        self.before = tree()
        self.batches = []

    def tearDown(self):
        for b in reversed(self.batches):
            self.O.undo_folder_move(self.db, b)
        self.assertEqual(tree(), self.before)
        self.assertFalse((SB / DUMP / "2012-02 Pokhara trip").exists())
        self.db.close()

    def move(self, *a, **kw):
        r = self.O.move_folders(self.db, *a, **kw)
        self.batches.append(r["batch"])
        return r

    def test_preview_counts_and_touches_nothing(self):
        paths = [f"{DUMP}/2012-02-10", f"{DUMP}/2012-02-12", f"{DUMP}/2012-02-13"]
        pv = self.O.move_folders_preview(self.db, paths, DUMP, "2012-02 Pokhara trip")
        self.assertEqual(pv["to"], f"{DUMP}/2012-02 Pokhara trip")
        self.assertTrue(pv["new_folder"])
        self.assertEqual(pv["files"], 3)                                     # IMG_1, IMG_2, IMG_3
        self.assertEqual(pv["others"], 2)                                    # the .xmp and notes.txt; litter not counted
        self.assertEqual(pv["folders"][0], {"folder": paths[0], "n": 2, "subfolders": 2, "others": 2})
        self.assertEqual(pv["folders"][2], {"folder": paths[2], "n": 0, "subfolders": 0, "others": 0})
        self.assertEqual(pv["already_there"], [])
        self.assertEqual(pv["from_handmade"], [])
        self.assertGreater(pv["bytes"], 0)
        self.assertEqual(len(pv["sample"]), 3)                               # real thumbnails to fly
        self.assertEqual(tree(), self.before)

    def test_move_three_folders_into_a_new_trip_folder_and_undo(self):
        paths = [f"{DUMP}/2012-02-10", f"{DUMP}/2012-02-12", f"{DUMP}/2012-02-13"]
        ids = {n: mid(self.db, f"{DUMP}/{n}") for n in ("2012-02-10/IMG_1.jpg", "2012-02-10/sub/IMG_2.jpg", "2012-02-12/IMG_3.jpg")}
        seen = []
        r = self.O.move_folders(self.db, paths, DUMP, "2012-02 Pokhara trip", progress=lambda *a: seen.append(a))
        trip = SB / DUMP / "2012-02 Pokhara trip"
        self.assertEqual((r["moved"], r["files"], r["failed"]), (3, 5, []))
        self.assertEqual(sorted(r["removed"]), sorted(paths))
        self.assertEqual(seen[-1][:2], (5, 5))
        for p in paths:
            self.assertFalse((SB / p).exists())
        for f in ("2012-02-10/IMG_1.jpg", "2012-02-10/IMG_1.xmp", "2012-02-10/notes.txt", "2012-02-10/sub/IMG_2.jpg",
                  "2012-02-12/IMG_3.jpg"):
            self.assertTrue((trip / f).is_file(), f)
        self.assertTrue((trip / "2012-02-10/empty").is_dir())                # empty subfolders come along
        self.assertTrue((trip / "2012-02-13").is_dir())
        self.assertFalse((trip / "2012-02-10/.DS_Store").exists())           # litter went to the Trash instead
        for n, i in ids.items():
            self.assertEqual(self.db.execute("SELECT rel_path FROM media WHERE id = ?", (i,)).fetchone()[0],
                             f"{DUMP}/2012-02 Pokhara trip/{n}")
        b = r["batch"]
        self.assertEqual(self.db.execute("SELECT count(*) FROM move_log WHERE batch = ? AND state = 'done'", (b,)).fetchone()[0],
                         7)                                                  # 5 files + 2 litter
        removed = {x[0] for x in self.db.execute("SELECT path FROM folder_removal WHERE batch = ?", (b,))}
        self.assertTrue({*paths, f"{DUMP}/2012-02-10/sub", f"{DUMP}/2012-02-10/empty"} <= removed)
        fm = self.db.execute("SELECT * FROM folder_move WHERE batch = ?", (b,)).fetchone()
        self.assertEqual(fm["state"], "done")
        self.assertEqual(json.loads(fm["dirs"])[0], f"{DUMP}/2012-02 Pokhara trip")
        self.assertEqual(json.loads(fm["paths"]), [])
        u = self.O.undo_folder_move(self.db, b)
        self.assertEqual((u["undone"], u["failed"]), (3, []))
        self.assertEqual(self.db.execute("SELECT state FROM folder_move WHERE batch = ?", (b,)).fetchone()[0], "undone")
        for n, i in ids.items():
            self.assertEqual(self.db.execute("SELECT rel_path FROM media WHERE id = ?", (i,)).fetchone()[0], f"{DUMP}/{n}")
        with self.assertRaises(self.O.MoveError):
            self.O.undo_folder_move(self.db, b)                              # once only

    def test_move_into_an_existing_folder(self):
        r = self.move([f"{DUMP}/2012-02-10"], "Photos/Travel/Goa")
        self.assertTrue((SB / "Photos/Travel/Goa/2012-02-10/sub/IMG_2.jpg").is_file())
        self.assertEqual(r["to"], "Photos/Travel/Goa")
        fm = self.db.execute("SELECT dirs FROM folder_move WHERE batch = ?", (r["batch"],)).fetchone()[0]
        self.assertNotIn("Photos/Travel/Goa", json.loads(fm))                 # only what it made

    def test_only_empty_folders(self):
        r = self.move([f"{DUMP}/2012-02-13"], "Photos/Travel")
        self.assertEqual((r["moved"], r["files"]), (0, 0))
        self.assertTrue((SB / "Photos/Travel/2012-02-13").is_dir())
        self.assertFalse(self.db.execute("SELECT 1 FROM move_log WHERE batch = ?", (r["batch"],)).fetchone())

    def test_up_to_the_library_root(self):
        r = self.move([f"{DUMP}/2012-02-12"], "Photos")
        self.assertTrue((SB / "Photos/2012-02-12/IMG_3.jpg").is_file())
        self.assertEqual(r["folders"], ["Photos/2012-02-12"])

    def test_guards(self):
        E = self.O.MoveError
        for bad in ("Photos", "Photos/Inbox", "Photos/organised"):
            with self.assertRaises(E, msg=bad):
                self.O.move_folders_preview(self.db, [bad], "Photos/Travel")
            with self.assertRaises(E, msg=bad):
                self.O.move_folders(self.db, [bad], "Photos/Travel")
        with self.assertRaisesRegex(E, "into itself"):
            self.O.move_folders(self.db, [f"{DUMP}/2012-02-10"], f"{DUMP}/2012-02-10")
        with self.assertRaisesRegex(E, "into itself"):
            self.O.move_folders(self.db, [f"{DUMP}/2012-02-10"], f"{DUMP}/2012-02-10/sub")
        with self.assertRaisesRegex(E, "inside another"):
            self.O.move_folders(self.db, [f"{DUMP}/2012-02-10", f"{DUMP}/2012-02-10/sub"], "Photos/Travel")
        with self.assertRaisesRegex(E, "twice"):
            self.O.move_folders(self.db, [f"{DUMP}/2012-02-12", f"{DUMP}/2012-02-12"], "Photos/Travel/Goa")
        with self.assertRaisesRegex(E, "already exists"):                    # Travel/2012-02-12 is there
            self.O.move_folders(self.db, [f"{DUMP}/2012-02-12"], "Photos/Travel")
        with self.assertRaisesRegex(E, "two folders named"):
            self.O.move_folders(self.db, [f"{DUMP}/2012-02-12", "Photos/Travel/2012-02-12"], "Photos/Travel/Goa")
        with self.assertRaisesRegex(E, "already exists there"):
            self.O.move_folders(self.db, [f"{DUMP}/2012-02-12"], "Photos", "Travel")
        with self.assertRaises(E):
            self.O.move_folders(self.db, [], "Photos/Travel")
        with self.assertRaises(E):
            self.O.move_folders(self.db, ["Photos/nope"], "Photos/Travel")
        with self.assertRaises(E):
            self.O.move_folders(self.db, ["Photos/../etc"], "Photos/Travel")
        pv = self.O.move_folders_preview(self.db, [f"{DUMP}/2012-02-12"], DUMP)                 # same parent
        self.assertEqual((pv["already_there"], pv["folders"]), ([f"{DUMP}/2012-02-12"], []))
        with self.assertRaisesRegex(E, "nothing to move"):
            self.O.move_folders(self.db, [f"{DUMP}/2012-02-12"], DUMP)
        self.assertIsNone(self.db.execute("SELECT 1 FROM folder_move WHERE state = 'done'").fetchone())   # nothing ran

    def test_symlink_inside_refuses(self):
        link = SB / DUMP / "2012-02-12/link"
        os.symlink("IMG_3.jpg", link)
        try:
            with self.assertRaisesRegex(self.O.MoveError, "link"):
                self.O.move_folders(self.db, [f"{DUMP}/2012-02-12"], "Photos/Travel/Goa")
        finally:
            link.unlink()

    def test_photo_move_reports_progress(self):
        i = mid(self.db, f"{DUMP}/2012-02-12/IMG_3.jpg")
        seen = []
        r = self.O.move(self.db, [i], "Photos/Travel/Goa", progress=lambda *a: seen.append(a))
        self.assertEqual(seen[-1][:2], (1, 1))
        self.assertGreater(seen[-1][2], 0)
        self.O.undo(self.db, r["batch"])

    def test_phone_roles(self):
        for p in ("/api/folders/move", "/api/folders/move/preview"):
            self.assertIn(p, P.server.PHONE_POST_ADMIN)
            self.assertNotIn(p, P.server.PHONE_POST_GUEST)

    def test_http(self):
        env = dict(os.environ, PYTHONPATH=f"{SB / 'photolib/app'}{os.pathsep}{VENDOR}", PHOTOLIB_DATA=str(SB / "photolib"),
                   PHOTOLIB_PORT=str(PORT), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        base = f"http://127.0.0.1:{PORT}"

        def get(path):
            with urllib.request.urlopen(base + path, timeout=5) as r:
                return json.load(r)

        def post(path, body):
            req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)

        p = subprocess.Popen([sys.executable, "-m", "photolib.server", "--no-browser"], env=env, cwd=SB / "photolib/app",
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    st = get("/api/state")
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                self.fail("server did not start")
            self.assertEqual(st["move_job"], {"running": False, "done": 0, "total": 0, "bytes": 0, "error": None})
            paths = [f"{DUMP}/2012-02-10", f"{DUMP}/2012-02-12"]
            code, pv = post("/api/folders/move/preview", {"paths": paths, "dest": DUMP, "new_folder": "2012-02 Pokhara trip"})
            self.assertEqual((code, pv["files"]), (200, 3))
            code, bad = post("/api/folders/move/preview", {"paths": ["Photos/Inbox"], "dest": DUMP})
            self.assertEqual(code, 400, bad)
            code, r = post("/api/folders/move", {"paths": paths, "dest": DUMP, "new_folder": "2012-02 Pokhara trip"})
            self.assertEqual((code, r["moved"], r["failed"]), (200, 3, []))
            self.assertTrue((SB / DUMP / "2012-02 Pokhara trip/2012-02-12/IMG_3.jpg").is_file())
            st = get("/api/state")["move_job"]
            self.assertEqual((st["running"], st["done"], st["total"], st["error"]), (False, 5, 5, None))
            code, u = post("/api/undo", {"batch": r["batch"]})
            self.assertEqual((code, u["undone"], u["failed"]), (200, 3, []))
            self.assertEqual(tree(), self.before)
            # Folders that held nothing: no move_log rows, Undo still works.
            code, r = post("/api/folders/move", {"paths": [f"{DUMP}/2012-02-13"], "dest": "Photos/Travel"})
            self.assertEqual((code, r["moved"]), (200, 0))
            code, u = post("/api/undo", {"batch": r["batch"]})
            self.assertEqual((code, u["undone"], u["failed"]), (200, 0, []))
            self.assertEqual(tree(), self.before)
            # Photo moves stream progress too.
            i = mid(self.db, f"{DUMP}/2012-02-12/IMG_3.jpg")
            code, r = post("/api/move", {"ids": [i], "dest": "Photos/Travel/Goa"})
            self.assertEqual((code, r["moved"]), (200, 1))
            self.assertEqual(get("/api/state")["move_job"]["done"], 1)
            code, u = post("/api/undo", {"batch": r["batch"]})
            self.assertEqual((code, u["undone"]), (200, 1))
            post("/api/shutdown", {})
            p.wait(10)
        finally:
            p.kill() if p.poll() is None else None


if __name__ == "__main__":
    unittest.main()
