""""Already in your folders": spare dump copies to the Trash, on a throwaway sandbox volume
(never the real library). Every test undoes its trash batch; tearDown checks the library is
byte-identical to the start.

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

import legacy_config
from photolib.paths import to_rel
import urllib.error
import urllib.request
from pathlib import Path

REAL_APP = Path(__file__).resolve().parents[1]
VENDOR = REAL_APP.parent / "vendor"
PORT = 19765 + os.getpid() % 1000
SB = None
P = None
_saved = None


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def mov(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + os.urandom(4000))


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-dupes-"))
    legacy_config.write(SB / "photolib")       # the dumps / hand-made folders these tests use
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos"
    c, goa = lib / "camera_dump/C", lib / "Travel/Goa"
    # 1. A plain spare copy (with a sidecar that travels along).
    jpeg(goa / "IMG_0100.jpg", 1)
    c.mkdir(parents=True)
    shutil.copy2(goa / "IMG_0100.jpg", c / "IMG_0100.jpg")
    (c / "IMG_0100.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')
    # 2. A Live Photo whose still is kept in Travel, but whose video exists only in the dump: held back.
    jpeg(goa / "IMG_0200.jpg", 2)
    shutil.copy2(goa / "IMG_0200.jpg", c / "IMG_0200.jpg")
    mov(c / "IMG_0200.mov")
    # 3. A Live Photo with both halves kept in Travel: both are spares.
    jpeg(goa / "IMG_0300.jpg", 3)
    mov(goa / "IMG_0300.mov")
    shutil.copy2(goa / "IMG_0300.jpg", c / "IMG_0300.jpg")
    shutil.copy2(goa / "IMG_0300.mov", c / "IMG_0300.mov")
    # 4. Copies only between dumps: not listed (no better place keeps them).
    jpeg(lib / "camera_dump/A/IMG_0002.jpg", 4)
    (lib / "old phone").mkdir(parents=True)
    shutil.copy2(lib / "camera_dump/A/IMG_0002.jpg", lib / "old phone/copy_of_0002.jpg")
    # 5. Copies between two hand-made folders: never listed.
    jpeg(lib / "Wedding/IMG_0500.jpg", 5)
    shutil.copy2(lib / "Wedding/IMG_0500.jpg", goa / "IMG_0500.jpg")
    # 6. Kept in organised/ (an approved folder), spare in old phone.
    jpeg(lib / "organised/2024/2024-05-01 Goa/IMG_0600.jpg", 6)
    shutil.copy2(lib / "organised/2024/2024-05-01 Goa/IMG_0600.jpg", lib / "old phone/IMG_0600.jpg")

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.dupes, photolib.organize, photolib.scan, photolib.server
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


def files():
    out = {}
    for d, dirs, fs in os.walk(SB / "Photos"):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in fs:
            p = os.path.join(d, f)
            out[to_rel(p, SB / "Photos")] = sha(p)
    return out


def mid(db, rel):
    return db.execute("SELECT id FROM media WHERE rel_path=?", ("Photos/" + rel,)).fetchone()[0]


SPARES = ["camera_dump/C/IMG_0100.jpg", "camera_dump/C/IMG_0300.jpg", "camera_dump/C/IMG_0300.mov",
          "old phone/IMG_0600.jpg"]


class Dupes(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()
        self.before = files()

    def tearDown(self):
        self.assertEqual(files(), self.before)
        self.assertEqual(self.db.execute("SELECT count(*) FROM trash WHERE state='trashed'").fetchone()[0], 0)
        self.db.close()

    def test_listing(self):
        D = P.dupes.listing(self.db)
        self.assertEqual(sorted(D["id"]), sorted(mid(self.db, r) for r in SPARES))
        self.assertEqual(D["held"], 1)                                    # IMG_0200.jpg: its .mov is unique
        self.assertEqual(len({len(D[k]) for k in ("id", "h", "t", "v", "d", "ok", "l", "p", "k")}), 1)
        kept = dict(zip(D["id"], D["k"]))
        self.assertEqual(kept[mid(self.db, "camera_dump/C/IMG_0100.jpg")], "Travel/Goa/IMG_0100.jpg")
        self.assertEqual(kept[mid(self.db, "old phone/IMG_0600.jpg")], "organised/2024/2024-05-01 Goa/IMG_0600.jpg")
        secs = {(s["from"], s["kept"]): s["n"] for s in D["secs"]}
        self.assertEqual(secs, {("camera_dump/C", "Travel/Goa"): 3,
                                ("old phone", "organised/2024/2024-05-01 Goa"): 1})
        self.assertEqual(D["p"], sorted(D["p"]))                          # files come section by section
        self.assertEqual(P.dupes.summary(self.db)["n"], 4)

    def test_trash_all_and_undo(self):
        ids = sorted(mid(self.db, r) for r in SPARES)
        calls = []
        r = P.dupes.trash(self.db, progress=lambda d, t, b: calls.append((d, t, b)))
        self.assertEqual((r["trashed"], r["failed"], r["not_verified"]), (4, [], 0))
        self.assertTrue(calls)
        self.assertEqual(calls[-1][0], calls[-1][1])                # ends at done == total
        self.assertEqual(calls[-1][2], r["bytes"])
        left = files()
        for rel in SPARES + ["camera_dump/C/IMG_0100.xmp"]:
            self.assertNotIn(rel, left)
        for rel in ["Travel/Goa/IMG_0100.jpg", "camera_dump/C/IMG_0200.jpg", "camera_dump/C/IMG_0200.mov",
                    "camera_dump/A/IMG_0002.jpg", "old phone/copy_of_0002.jpg", "Wedding/IMG_0500.jpg",
                    "Travel/Goa/IMG_0500.jpg", "organised/2024/2024-05-01 Goa/IMG_0600.jpg"]:
            self.assertIn(rel, left)
        self.assertEqual(P.dupes.listing(self.db)["id"], [])
        self.assertEqual(sorted(P.organize.trash_list(self.db)["id"]), ids)
        u = P.organize.undo(self.db, r["batch"])
        self.assertEqual((u["undone"], u["failed"]), (4, []))

    def test_only_listed_ids_and_never_others(self):
        o = P.organize
        with self.assertRaises(o.MoveError):                              # a dump-only copy is not a spare
            P.dupes.trash(self.db, [mid(self.db, "camera_dump/A/IMG_0002.jpg")])
        with self.assertRaises(o.MoveError):                              # held back: its video is unique
            P.dupes.trash(self.db, [mid(self.db, "camera_dump/C/IMG_0200.jpg")])
        with self.assertRaises(o.MoveError):                              # the hand-made copy itself
            P.dupes.trash(self.db, [mid(self.db, "Travel/Goa/IMG_0100.jpg")])
        with self.assertRaises(o.MoveError):
            P.dupes.trash(self.db, ["x"])
        r = P.dupes.trash(self.db, [mid(self.db, "camera_dump/C/IMG_0300.jpg")])
        self.assertEqual(r["trashed"], 2)                                 # the Live video goes with it
        o.undo(self.db, r["batch"])

    def test_kept_copy_missing_on_disk(self):
        goa = SB / "Photos/Travel/Goa"
        os.rename(goa / "IMG_0100.jpg", goa / "elsewhere.tmp")            # gone behind the app's back
        try:
            r = P.dupes.trash(self.db)
            self.assertEqual((r["trashed"], r["not_verified"]), (3, 1))
            self.assertTrue((SB / "Photos/camera_dump/C/IMG_0100.jpg").exists())
            P.organize.undo(self.db, r["batch"])
        finally:
            os.rename(goa / "elsewhere.tmp", goa / "IMG_0100.jpg")

    def test_http(self):
        env = dict(os.environ, PYTHONPATH=f"{SB / 'photolib/app'}{os.pathsep}{VENDOR}", PHOTOLIB_DATA=str(SB / "photolib"), PHOTOLIB_PORT=str(PORT),
                   PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        base = f"http://127.0.0.1:{PORT}"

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

        p = subprocess.Popen([sys.executable, "-m", "photolib.server", "--no-browser"], env=env, cwd=SB / "photolib/app",   # never the real library
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    get("/api/state")
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                self.fail("server did not start")
            self.assertEqual(get("/api/organised")["dupes"]["n"], 4)
            self.assertEqual(len(get("/api/organised/dupes")["id"]), 4)
            self.assertEqual(post("/api/organised/dupes/trash", {"ids": "all"})[0], 400)
            code, r = post("/api/organised/dupes/trash", {})
            self.assertEqual((code, r["trashed"]), (200, 4))
            self.assertEqual(get("/api/organised")["dupes"]["n"], 0)
            self.assertEqual(post("/api/organised/dupes/trash", {})[0], 400)    # nothing left
            code, u = post("/api/undo", {"batch": r["batch"]})
            self.assertEqual((code, u["undone"]), (200, 4))
            post("/api/shutdown", {})
            p.wait(10)
        finally:
            p.kill() if p.poll() is None else None


if __name__ == "__main__":
    unittest.main()
