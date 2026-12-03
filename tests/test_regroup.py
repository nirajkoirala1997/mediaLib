"""photolib.regroup: day folders in organised/ -> trip, big-day and month folders. Sandbox only, never the SSD.

The sandbox's dumps are approved into flat day folders first (as on the real library), then regrouped
and undone; the test checks every file's bytes and the folder tree come back exactly.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import hashlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import legacy_config
from photolib.paths import to_rel

REAL_APP = Path(__file__).resolve().parents[1]
SB = None
P = None
_saved = None


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


DUMP = "camera_dump"
# (file in the dump, event key)
FILES = [
    ("a/IMG_0001.jpg", "jan02"), ("a/IMG_0002.jpg", "jan02"),
    ("b/IMG_0001.jpg", "jan05"),                                     # same name as jan02's: clash in the month folder
    ("c/IMG_0010.jpg", "jan17m"), ("c/IMG_0011.jpg", "jan17m"),
    ("c/IMG_0012.jpg", "jan17e"), ("c/IMG_0013.jpg", "jan17e"),
    ("d/IMG_0020.jpg", "mar01"), ("d/IMG_0021.jpg", "mar01"),
    ("d/IMG_0022.jpg", "mar02"), ("d/IMG_0023.jpg", "mar02x"),
    ("d/IMG_0024.jpg", "mar02h"),
    ("e/IMG_0030.jpg", "apr10"), ("e/IMG_0031.jpg", "apr10"), ("e/IMG_0032.jpg", "apr10"),
    ("f/IMG_0040.jpg", "may05"),
    ("g/Screenshot_1.png", "shots"),
]
HOME = {"home": "Delhi"}
EVENTS = {   # key: (path in organised/, place, info)
    "jan02": ("2024/2024-01-02 Delhi", "Delhi", HOME),
    "jan05": ("2024/2024-01-05", None, {}),
    "jan17m": ("2024/2024-01-17 Bhubaneswar (morning)", "Bhubaneswar", {"state": "Odisha", "country": "India"}),
    "jan17e": ("2024/2024-01-17 Bhubaneswar (evening)", "Bhubaneswar", {"state": "Odisha", "country": "India"}),
    "mar01": ("2024/2024-03-01 Manali", "Manali", {"state": "Himachal Pradesh", "country": "India"}),
    "mar02": ("2024/2024-03-02 Manali", "Manali", {"state": "Himachal Pradesh", "country": "India"}),
    "mar02x": ("2024/2024-03-02", None, {}),                         # place unknown on a trip day: joins the trip
    "mar02h": ("2024/2024-03-02 Delhi", "Delhi", HOME),        # at home on a trip day: stays out of it
    "apr10": ("2024/2024-04-10 Goa", "Goa", {"state": "Goa", "country": "India"}),   # big already: doesn't move
    "may05": ("2024/2024-05-05 Shillong", "Shillong", HOME),        # edited by Arjun: never moves
}


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-regroup-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos" / DUMP
    for k, (rel, _) in enumerate(FILES):
        jpeg(lib / rel, k + 1)
    (lib / "b/IMG_0001.mov").write_bytes(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + os.urandom(4000))  # Live Photo
    (lib / "b/IMG_0001.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.approve, photolib.db, photolib.organize, photolib.proposals, photolib.regroup, photolib.scan
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real SSD
    P = photolib
    db = P.db.connect()
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(db, "Photos", workers=1)
    mid = lambda rel: db.execute("SELECT id FROM media WHERE rel_path = ?", (f"Photos/{DUMP}/{rel}",)).fetchone()[0]
    groups = [{"key": f"event:{path[5:15]}:{k}", "kind": "event", "path": path, "place": place, "info": info, "t0": 0, "t1": 0,
               "items": [(mid(rel), "test") for rel, e in FILES if e == k]} for k, (path, place, info) in EVENTS.items()]
    groups.append({"key": "cat:shots", "kind": "category", "path": "Screenshots/2024", "name": "Screenshots",
                   "items": [(mid(rel), "test") for rel, e in FILES if e == "shots"]})
    with contextlib.redirect_stdout(io.StringIO()):
        P.proposals.replace(db, groups)
    r = P.approve.approve(db, [x[0] for x in db.execute("SELECT id FROM proposal")])
    assert r["moved"] == len(FILES) + 1 and not r["failed"], r                      # + the Live .mov
    with db:
        db.execute("UPDATE proposal SET edited = 1 WHERE key LIKE 'event:%:may05'")
    db.close()


def tearDownModule():
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


def tree():
    """Every file (sha256) and folder under organised/, Trash excluded."""
    out, org = {}, SB / "Photos/organised"
    for d, dirs, fs in os.walk(org):
        out[to_rel(d, org) + "/"] = "dir"
        for f in fs:
            out[to_rel(os.path.join(d, f), org)] = hashlib.sha256(Path(d, f).read_bytes()).hexdigest()
    return out


class Regroup(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()
        self.R = P.regroup

    def tearDown(self):
        self.db.close()

    def path_of(self, key):
        return self.db.execute("SELECT path FROM proposal WHERE key LIKE ?", (f"event:%:{key}",)).fetchone()[0]

    def test_plan_touches_nothing(self):
        before = tree()
        p = self.R.plan(self.db, big=3)
        self.assertEqual(tree(), before)
        got = {t["path"]: (t["kind"], t["files"], len(t["from"])) for t in p["targets"]}
        self.assertEqual(got, {
            "2024/2024-01 January": ("month", 3, 2),
            "2024/2024-01-17 Bhubaneswar": ("day", 4, 2),                   # morning + evening join again
            "2024/2024-03 March": ("month", 1, 1),                           # home on a trip day
            "2024/2024-03-01 Manali trip": ("trip", 4, 3),
            "2024/2024-04-10 Goa": ("day", 3, 1),
        })
        self.assertEqual(p["folders_before"], 9)                              # edited may05 left out
        self.assertEqual(p["folders_moving"], 8)                              # Goa already where it belongs
        with self.assertRaises(self.R.RegroupError):
            self.R.plan(self.db, big=0)

    def test_apply_then_undo_restores_everything(self):
        before = tree()
        r = self.R.apply(self.db, big=3)
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["moved"], 13)                                      # 12 photos + the Live .mov
        self.assertEqual(r["renamed"], 2)                                     # IMG_0001 jpg+mov, one suffix for the pair
        org = SB / "Photos/organised/2024"
        self.assertEqual(sorted(os.listdir(org)), ["2024-01 January", "2024-01-17 Bhubaneswar", "2024-03 March",
                                                   "2024-03-01 Manali trip", "2024-04-10 Goa", "2024-05-05 Shillong"])
        jan = sorted(os.listdir(org / "2024-01 January"))
        self.assertEqual(len(jan), 5, jan)                                    # 3 jpgs + .mov + .xmp
        self.assertIn("IMG_0001 (1).mov", jan)
        self.assertIn("IMG_0001 (1).xmp", jan)
        self.assertEqual(len(os.listdir(org / "2024-03-01 Manali trip")), 4)
        self.assertTrue((SB / "Photos/organised/Screenshots/2024").is_dir())  # categories never touched
        self.assertEqual(self.path_of("jan05"), "2024/2024-01 January")
        self.assertEqual(self.path_of("mar02x"), "2024/2024-03-01 Manali trip")
        self.assertEqual(self.path_of("may05"), "2024/2024-05-05 Shillong")
        on_disk = {r[0] for r in self.db.execute("SELECT rel_path FROM media WHERE rel_path LIKE 'Photos/organised/2024/%'")}
        self.assertTrue(all((SB / p).is_file() for p in on_disk))
        self.assertEqual(self.R.plan(self.db, big=3)["folders_moving"], 0)  # running again changes nothing

        u = self.R.undo(self.db, r["batch"])
        self.assertEqual(u["failed"], [])
        self.assertEqual(tree(), before)                                      # bytes and folders, exactly
        self.assertEqual(self.path_of("jan17e"), "2024/2024-01-17 Bhubaneswar (evening)")
        with self.assertRaises(self.R.RegroupError):
            self.R.undo(self.db, r["batch"])

    def test_second_run_with_other_size_then_undo_both(self):
        before = tree()
        a = self.R.apply(self.db, big=3)
        b = self.R.apply(self.db, big=2)                                     # jan02's 2 files leave the month folder
        org = SB / "Photos/organised/2024"
        self.assertEqual(sorted(os.listdir(org / "2024-01-02 Delhi")), ["IMG_0001.jpg", "IMG_0002.jpg"])
        self.assertEqual(sorted(os.listdir(org / "2024-01 January")), ["IMG_0001 (1).jpg", "IMG_0001 (1).mov", "IMG_0001 (1).xmp"])
        self.assertEqual(b["moved"], 2)
        self.R.undo(self.db, b["batch"])
        self.R.undo(self.db, a["batch"])
        self.assertEqual(tree(), before)


if __name__ == "__main__":
    unittest.main()
