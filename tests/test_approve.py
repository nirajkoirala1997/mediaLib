"""Approve, on a throwaway sandbox volume laid out like the SSD (never the real library).

Approving moves real files inside the sandbox; every test undoes its approvals, and tearDown checks the
library is byte-identical to the start and that organised/ is gone again.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

import legacy_config
from photolib.paths import to_rel
from pathlib import Path

REAL_APP = Path(__file__).resolve().parents[1]
SB = None
P = None
_saved = None


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-approve-"))
    legacy_config.write(SB / "photolib")       # the dumps / hand-made folders these tests use
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos"
    a = lib / "camera_dump/A"
    jpeg(a / "IMG_0001.jpg", 1)
    (a / "IMG_0001.mov").write_bytes(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + os.urandom(4000))   # Live Photo
    (a / "IMG_0001.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')
    jpeg(a / "IMG_0002.jpg", 2)
    jpeg(lib / "camera_dump/B/IMG_0003.jpg", 3)
    jpeg(lib / "camera_dump/B/IMG_0004.jpg", 4)
    jpeg(lib / "old phone/IMG_0003.jpg", 5)                         # same name, other picture
    shutil.copy2(a / "IMG_0002.jpg", lib / "old phone/copy_of_0002.jpg")
    jpeg(lib / "Travel/Goa/IMG_0100.jpg", 9)                            # hand-made (D8)

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.approve, photolib.db, photolib.organize, photolib.proposals, photolib.scan, photolib.server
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
    return db.execute("SELECT id FROM media WHERE rel_path = ?", ("Photos/" + rel,)).fetchone()[0]


IDS = {}


def groups(db):
    # Ids by the paths they had at the start: after an approval the files live elsewhere.
    m = lambda rel: (IDS.setdefault(rel, mid(db, rel) if rel not in IDS else None), "test")
    return [
        {"key": "trip:2024-05-01", "kind": "trip", "path": "2024/2024-05 Goa trip", "name": "Goa trip", "place": "Goa"},
        {"key": "event:2024-05-01:1", "kind": "event", "path": "2024/2024-05 Goa trip/2024-05-01 Panaji",
         "parent": "trip:2024-05-01", "t0": 1714550400000, "t1": 1714550400000,
         "items": [m("camera_dump/A/IMG_0001.jpg"), m("camera_dump/A/IMG_0002.jpg")]},
        {"key": "event:2024-05-02:1", "kind": "event", "path": "2024/2024-05 Goa trip/2024-05-02 Calangute",
         "parent": "trip:2024-05-01", "t0": 1714636800000, "t1": 1714636800000,
         "items": [m("camera_dump/B/IMG_0003.jpg"), m("old phone/IMG_0003.jpg")]},
        {"key": "event:2024-06-10:1", "kind": "event", "path": "2024/2024-06-10 Home", "t0": 1718000000000, "t1": 1718000000000,
         "items": [m("camera_dump/B/IMG_0004.jpg"), m("Travel/Goa/IMG_0100.jpg")]},
        {"key": "cat:Screenshots:2024", "kind": "category", "path": "Screenshots/2024", "name": "Screenshots",
         "items": [m("old phone/copy_of_0002.jpg")]},
    ]


class Approve(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()
        with contextlib.redirect_stdout(io.StringIO()):
            P.proposals.replace(self.db, groups(self.db))
        self.before = files()
        self.A = P.approve

    def tearDown(self):
        self.assertEqual(files(), self.before)                               # byte-identical, nothing lost
        self.assertFalse((SB / "Photos/organised").exists())        # created folders removed on undo
        with self.db:
            self.db.execute("DELETE FROM proposal_item")
            self.db.execute("DELETE FROM proposal")
        self.db.close()

    def pid(self, key):
        return self.db.execute("SELECT id FROM proposal WHERE key = ?", (key,)).fetchone()[0]

    def status(self, key):
        return self.db.execute("SELECT status FROM proposal WHERE key = ?", (key,)).fetchone()[0]

    def test_preview_touches_nothing(self):
        pv = self.A.preview(self.db, [self.pid("event:2024-05-01:1")])
        self.assertEqual(pv["files"], 2)                                     # the two jpgs (companions ride along)
        self.assertEqual(pv["proposals"], 2)                                 # its trip comes too
        self.assertEqual(pv["from"], {"camera_dump": 2})
        self.assertEqual(self.status("event:2024-05-01:1"), "proposed")

    def test_approve_event_moves_companions_approves_trip_and_undoes(self):
        r = self.A.approve(self.db, [self.pid("event:2024-05-01:1")])
        self.assertEqual((r["moved"], r["failed"], r["approved"]), (3, [], 2))   # jpg + Live .mov + jpg; event + trip
        ev = SB / "Photos/organised/2024/2024-05 Goa trip/2024-05-01 Panaji"
        self.assertEqual(sorted(os.listdir(ev)), ["IMG_0001.jpg", "IMG_0001.mov", "IMG_0001.xmp", "IMG_0002.jpg"])
        self.assertEqual(os.listdir(SB / "Photos/camera_dump/A"), [])
        self.assertEqual(self.status("event:2024-05-01:1"), "approved")
        self.assertEqual(self.status("trip:2024-05-01"), "approved")
        self.assertEqual(self.status("event:2024-05-02:1"), "proposed")      # the trip's other day isn't approved
        mov = mid(self.db, "organised/2024/2024-05 Goa trip/2024-05-01 Panaji/IMG_0001.mov")
        self.assertEqual(self.db.execute("SELECT status FROM proposal_item WHERE media_id = ?", (mov,)).fetchone()[0], "approved")
        # It's a normal folder now: the Folders view sees it.
        P.server._local.__dict__.clear()
        self.assertIn("Photos/organised/2024/2024-05 Goa trip/2024-05-01 Panaji", P.server.folders())
        # A regrouping keeps it (approved is locked) and doesn't trip over it.
        with contextlib.redirect_stdout(io.StringIO()):
            P.proposals.replace(self.db, groups(self.db))
        self.assertEqual(self.status("event:2024-05-01:1"), "approved")

        u = self.A.undo(self.db, r["batch"])
        self.assertEqual((u["undone"], u["failed"]), (3, []))
        # The companion goes back to riding along: the event is the same 2 photos as before.
        self.assertIsNone(self.db.execute("SELECT 1 FROM proposal_item WHERE media_id = ?", (mov,)).fetchone())
        self.assertEqual(self.A.preview(self.db, [self.pid("event:2024-05-01:1")])["files"], 2)
        self.assertEqual(self.status("event:2024-05-01:1"), "proposed")
        self.assertEqual(self.status("trip:2024-05-01"), "proposed")
        with self.assertRaises(self.A.ApproveError):
            self.A.undo(self.db, r["batch"])                                 # only once

    def test_handmade_files_never_move(self):
        r = self.A.approve(self.db, [self.pid("event:2024-06-10:1")])
        self.assertEqual((r["moved"], r["handmade_skipped"]), (1, 1))
        self.assertTrue((SB / "Photos/Travel/Goa/IMG_0100.jpg").is_file())
        hm = mid(self.db, "Travel/Goa/IMG_0100.jpg")
        self.assertIsNone(self.db.execute("SELECT 1 FROM proposal_item WHERE media_id = ?", (hm,)).fetchone())
        self.A.undo(self.db, r["batch"])

    def test_approve_a_year_with_a_name_clash_then_undo(self):
        ids = self.A.scope(self.db, under="2024")
        self.assertEqual(len(ids), 4)                                        # trip, two days, home
        r = self.A.approve(self.db, ids)
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["renamed"], ["IMG_0003 (1).jpg"])                 # never overwritten
        day2 = SB / "Photos/organised/2024/2024-05 Goa trip/2024-05-02 Calangute"
        self.assertEqual(sorted(os.listdir(day2)), ["IMG_0003 (1).jpg", "IMG_0003.jpg"])
        self.assertEqual(self.status("cat:Screenshots:2024"), "proposed")     # not under 2024/
        self.assertEqual(self.db.execute("SELECT state FROM approval WHERE batch = ?", (r["batch"],)).fetchone()[0], "done")
        self.A.undo(self.db, r["batch"])
        self.assertEqual(self.db.execute("SELECT state FROM approval WHERE batch = ?", (r["batch"],)).fetchone()[0], "undone")

    def test_month_and_category_scopes(self):
        self.assertEqual(sorted(self.A.scope(self.db, month="2024-05")),
                         sorted([self.pid("event:2024-05-01:1"), self.pid("event:2024-05-02:1")]))
        self.assertEqual(self.A.scope(self.db, under="Screenshots"), [self.pid("cat:Screenshots:2024")])
        r = self.A.approve(self.db, self.A.scope(self.db, under="Screenshots"))
        self.assertTrue((SB / "Photos/organised/Screenshots/2024/copy_of_0002.jpg").is_file())
        self.A.undo(self.db, r["batch"])
        for bad in ({"month": "2024-13"}, {"month": "May"}, {}):
            with self.subTest(bad=bad), self.assertRaises(self.A.ApproveError):
                self.A.scope(self.db, **bad)

    def test_bad_folder_name_stops_before_anything_moves(self):
        with self.db:
            self.db.execute("UPDATE proposal SET path = '2024/../../Travel/x' WHERE key = 'event:2024-06-10:1'")
        with self.assertRaises(self.A.ApproveError):
            self.A.approve(self.db, [self.pid("event:2024-06-10:1")])
        self.assertEqual(self.db.execute("SELECT count(*) FROM move_log WHERE state = 'done' AND batch IN "
                                         "(SELECT batch FROM approval WHERE state = 'done')").fetchone()[0], 0)

    def test_nothing_open_and_bad_ids(self):
        r = self.A.approve(self.db, [self.pid("event:2024-06-10:1")])
        with self.assertRaises(self.A.ApproveError):
            self.A.approve(self.db, [self.pid("event:2024-06-10:1")])         # already approved
        self.A.undo(self.db, r["batch"])
        for bad in ([], [True], "1", [10 ** 9]):
            with self.subTest(bad=bad), self.assertRaises(self.A.ApproveError):
                self.A.approve(self.db, bad)


if __name__ == "__main__":
    unittest.main()
