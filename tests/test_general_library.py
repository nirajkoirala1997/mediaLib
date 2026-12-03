"""A library set up by someone else: its own config.json (library folder "Pics", other dump and hand-made folder
names). Ingest -> group -> approve -> trash -> search -> the server, on a throwaway sandbox volume
(never the real library). Also: the config rules, the no-overwrite move fallback, and a guard that the test
fixtures' folder names never end up in the app's code.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path


def _rel(path, base):
    """As the database stores it: '/' separators on every OS."""
    return os.path.relpath(path, base).replace(os.sep, "/")

REAL_APP = Path(__file__).resolve().parents[1]
PORT = 23765 + os.getpid() % 500
CONFIG = {"lib_dir": "Pics", "sources": ["camera dump"], "handmade": ["Holidays"], "inbox_dir": "New"}
SB = P = _saved = _srv = None


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def files():
    out = {}
    for d, dirs, fs in os.walk(SB / "Pics"):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in fs:
            out[_rel(os.path.join(d, f), SB / "Pics")] = sha(os.path.join(d, f))
    return out


def setUpModule():
    global SB, P, _saved, _srv
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-general-"))
    (SB / "photolib").mkdir()
    (SB / "photolib/config.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    if (REAL_APP.parent / "geo").is_dir():                       # place names (GeoNames), read only
        os.symlink(REAL_APP.parent / "geo", SB / "photolib/geo")
    lib = SB / "Pics"
    for k in range(1, 4):
        jpeg(lib / f"camera dump/DCIM/IMG_{k:04d}.jpg", k)       # one day in Goa
    jpeg(lib / "camera dump/DCIM/IMG_0009.jpg", 9)               # another day, no GPS
    jpeg(lib / "Holidays/Goa/IMG_0100.jpg", 7)                   # hand-made: context only, never moved
    shutil.copy2(lib / "camera dump/DCIM/IMG_0001.jpg", lib / "Holidays/Goa/copy.jpg")   # also kept in a hand-made folder

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.approve, photolib.config, photolib.db, photolib.group, photolib.organize, photolib.scan, photolib.server
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real SSD
    P = photolib
    db = P.db.connect()
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(db, P.db.LIB_DIR, workers=1)
    t = 1714550400000                                            # 2024-05-01 10:00 local-ish
    goa = (15.49, 73.83)
    with db:
        for k in range(1, 4):
            db.execute("UPDATE media SET taken_ms=?, lat=?, lon=? WHERE rel_path=?",
                       (t + k * 60_000, *goa, f"Pics/camera dump/DCIM/IMG_{k:04d}.jpg"))
        db.execute("UPDATE media SET taken_ms=? WHERE rel_path='Pics/camera dump/DCIM/IMG_0009.jpg'", (t + 40 * 86_400_000,))
        db.execute("UPDATE media SET taken_ms=?, lat=?, lon=? WHERE rel_path LIKE 'Pics/Holidays/%'", (t, *goa))
    db.close()

    s = P.server
    s.PORT = PORT                                                # its same-site check expects this port
    _srv = ThreadingHTTPServer(("127.0.0.1", PORT), s.Handler)
    threading.Thread(target=_srv.serve_forever, daemon=True).start()


def tearDownModule():
    if _srv:
        _srv.shutdown()
        _srv.server_close()
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


def get(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=10) as r:
        return r.read()


class GeneralLibrary(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()

    def tearDown(self):
        self.db.close()

    def test_1_config_is_read(self):
        self.assertEqual(P.db.LIB_DIR, "Pics")
        self.assertEqual(P.organize.LIB, "Pics")
        self.assertEqual(P.group.SOURCES, ["camera dump", "New"])
        self.assertEqual(P.organize.HANDMADE, {"Holidays"})
        self.assertEqual(self.db.execute("SELECT count(*) FROM media WHERE rel_path LIKE 'Pics/%'").fetchone()[0], 6)

    def test_2_group_approve_trash_undo(self):
        before = files()
        with contextlib.redirect_stdout(io.StringIO()):
            stats, events, trips = P.group.run(self.db)
        self.assertEqual(stats["skipped"].get("already in a hand-made folder"), 1)     # IMG_0001 has a hand-made copy
        paths = {r[0] for r in self.db.execute(
            "SELECT m.rel_path FROM proposal_item i JOIN media m ON m.id = i.media_id")}
        self.assertTrue(paths)
        self.assertTrue(all(p.startswith("Pics/camera dump/") for p in paths), paths)   # only the dump is proposed
        pids = [r[0] for r in self.db.execute("SELECT id FROM proposal WHERE kind = 'event' AND status = 'proposed'")]
        r = P.approve.approve(self.db, pids)
        self.assertFalse(r.get("failed"), r)
        after = files()
        self.assertEqual(sorted(before.values()), sorted(after.values()))                # same bytes, nothing lost
        self.assertEqual({k: v for k, v in after.items() if k.startswith("Holidays/")},
                         {k: v for k, v in before.items() if k.startswith("Holidays/")})  # hand-made untouched
        self.assertTrue(any(k.startswith("organised/") for k in after), after)
        moved = self.db.execute("SELECT id FROM media WHERE rel_path LIKE 'Pics/organised/%'").fetchone()[0]
        t = P.organize.trash(self.db, [moved])
        self.assertEqual(t.get("moved", 1), 1)
        self.assertTrue(P.organize.in_trash(self.db.execute("SELECT rel_path FROM media WHERE id=?", (moved,)).fetchone()[0]))
        P.organize.undo(self.db, t["batch"])
        P.approve.undo(self.db, r["batch"])
        self.assertEqual(files(), before)                                                 # back where they were
        hand = self.db.execute("SELECT id FROM media WHERE rel_path = 'Pics/Holidays/Goa/IMG_0100.jpg'").fetchone()[0]
        with self.assertRaises(P.organize.NeedsConfirm):                                  # deleting from a hand-made folder asks
            P.organize.trash(self.db, [hand])

    def test_3_person_search_and_info(self):
        m = self.db.execute("SELECT id, content_hash FROM media WHERE rel_path = 'Pics/Holidays/Goa/IMG_0100.jpg'").fetchone()
        with self.db:
            pid = self.db.execute("INSERT INTO person(name) VALUES ('Alex Example')").lastrowid
            self.db.execute("INSERT INTO face(media_id, x, y, w, h, person_id, source) VALUES (?, .1, .1, .2, .2, ?, 'user')",
                            (m["id"], pid))
        hits = P.server.search(self.db, "Alex Example")
        self.assertEqual(len(hits["h"]) if "h" in hits else hits.get("n"), 1, hits)
        info = json.loads(get(f"/api/item/{m['id']}"))
        self.assertEqual(info["people"], ["Alex Example"])

    def test_4_server_serves_the_configured_root(self):
        st = json.loads(get("/api/state"))
        self.assertEqual((st["lib_dir"], st["inbox_dir"], st["sources"], st["handmade"]),
                         ("Pics", "New", ["camera dump"], ["Holidays"]))
        for page in ("/", "/web/mobile.html"):
            html = get(page).decode()
            self.assertIn('<meta name="photolib-lib" content="Pics">', html)
            self.assertIn('<meta name="photolib-inbox" content="New">', html)
        tl = json.loads(get("/api/timeline?folder=" + urllib.request.quote("Pics/Holidays/Goa")))
        self.assertTrue(tl)


class MovePreview(unittest.TestCase):
    """The Move dialog's summary (organize.move_preview): from where to where, nothing touched."""

    def setUp(self):
        self.db = P.db.connect()

    def tearDown(self):
        self.db.close()

    def ids(self, *rels):
        return [self.db.execute("SELECT id FROM media WHERE rel_path = ?", ("Pics/" + r,)).fetchone()[0] for r in rels]

    def test_summary_and_new_folder(self):
        before = files()
        ids = self.ids("camera dump/DCIM/IMG_0002.jpg", "camera dump/DCIM/IMG_0003.jpg", "Holidays/Goa/IMG_0100.jpg")
        r = P.organize.move_preview(self.db, ids, "Pics/Holidays")
        self.assertEqual((r["to"], r["new_folder"], r["files"], r["already_there"]), ("Pics/Holidays", False, 3, 0))
        self.assertEqual(r["from"], [{"folder": "Pics/camera dump/DCIM", "n": 2}, {"folder": "Pics/Holidays/Goa", "n": 1}])
        self.assertEqual(r["from_handmade"], ["Holidays"])
        r = P.organize.move_preview(self.db, ids, "Pics/Holidays", "Beach 2024")
        self.assertEqual((r["to"], r["new_folder"], r["files"]), ("Pics/Holidays/Beach 2024", True, 3))
        r = P.organize.move_preview(self.db, ids[2:], "Pics/Holidays/Goa")           # already there
        self.assertEqual((r["files"], r["already_there"]), (0, 1))
        for bad in ("../x", ".hidden", "a/b", ""):
            with self.subTest(bad=bad), self.assertRaises(P.organize.MoveError):
                P.organize.move_preview(self.db, ids, "Pics/Holidays", bad or " ")
        with self.assertRaises(P.organize.MoveError):                                # exists: pick it in step 1 instead
            P.organize.move_preview(self.db, ids, "Pics/Holidays", "Goa")
        self.assertEqual(files(), before)
        self.assertFalse((SB / "Pics/Holidays/Beach 2024").exists())

    def test_clash_is_counted(self):
        shutil.copy2(SB / "Pics/camera dump/DCIM/IMG_0009.jpg", SB / "Pics/Holidays/IMG_0009.jpg")
        try:
            r = P.organize.move_preview(self.db, self.ids("camera dump/DCIM/IMG_0009.jpg"), "Pics/Holidays")
            self.assertEqual(r["renamed"], 1)
        finally:
            (SB / "Pics/Holidays/IMG_0009.jpg").unlink()

    def test_endpoint(self):
        ids = self.ids("camera dump/DCIM/IMG_0002.jpg")
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/move/preview", method="POST",
                                     data=json.dumps({"ids": ids, "dest": "Pics/Holidays", "new_folder": "New one"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            r = json.loads(resp.read())
        self.assertEqual((r["to"], r["files"]), ("Pics/Holidays/New one", 1))
        self.assertFalse((SB / "Pics/Holidays/New one").exists())


class Config(unittest.TestCase):
    def read(self, raw):
        d = Path(tempfile.mkdtemp())
        try:
            (d / "config.json").write_text(raw if isinstance(raw, str) else json.dumps(raw))
            return P.config.read(d)[0]
        finally:
            shutil.rmtree(d)

    def test_defaults_without_a_file(self):
        d = Path(tempfile.mkdtemp())
        try:
            c, path = P.config.read(d)
        finally:
            shutil.rmtree(d)
        self.assertIsNone(path)
        self.assertEqual((c["lib_dir"], c["sources"], c["handmade"]), ("Photos", [], []))

    def test_rejects_bad_settings(self):
        for raw in ('{"sources": ["../x"]}', '{"lib_dir": "a/b"}', '{"handmade": [".hidden"]}', '{"sources": "x"}',
                    '{"souces": []}', '{"sources": ["A"], "handmade": ["A"]}', '[1]', '{bad json'):
            with self.subTest(raw=raw), self.assertRaises(P.config.ConfigError):
                self.read(raw)


class NoOverwriteMove(unittest.TestCase):
    """organize.rename_excl: native call, and the portable fallback (forced) used where it is missing."""

    def setUp(self):
        self.d = SB / "Pics/_movetest"
        self.d.mkdir(exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def check(self, native):
        (self.d / "a.jpg").write_bytes(b"A")
        (self.d / "b.jpg").write_bytes(b"B")
        with self.assertRaises(FileExistsError):
            P.organize.rename_excl("Pics/_movetest/a.jpg", "Pics/_movetest/b.jpg", _native=native)
        self.assertEqual(((self.d / "a.jpg").read_bytes(), (self.d / "b.jpg").read_bytes()), (b"A", b"B"))
        P.organize.rename_excl("Pics/_movetest/a.jpg", "Pics/_movetest/c.jpg", _native=native)
        self.assertFalse((self.d / "a.jpg").exists())
        self.assertEqual((self.d / "c.jpg").read_bytes(), b"A")
        with self.assertRaises(FileNotFoundError):
            P.organize.rename_excl("Pics/_movetest/a.jpg", "Pics/_movetest/d.jpg", _native=native)

    def test_native(self):
        self.check(True)

    def test_fallback(self):
        self.check(False)


class NoPersonalNames(unittest.TestCase):
    """Folder names of one particular library belong in its config.json, not in the code (these are the test
    fixtures' names, see legacy_config.py)."""
    PATTERN = re.compile(r"camera_dump|old phone|iphone_backup|PhotoDrive|Life_moments|Around_town|College_days")

    def test_code_is_generic(self):
        hits = []
        for sub in ("photolib", "web"):
            for p in sorted((REAL_APP / sub).rglob("*")):
                if p.suffix in (".py", ".js", ".html", ".css", ".sql"):
                    for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                        if self.PATTERN.search(line):
                            hits.append(f"{p.relative_to(REAL_APP)}:{n}: {line.strip()}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
