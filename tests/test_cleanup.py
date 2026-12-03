"""remove emptied dump folders, on a throwaway sandbox volume (never the real library).
Every test puts everything back; tearDown checks the library is byte-identical and every folder is there.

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

import legacy_config
from photolib.paths import to_rel
from pathlib import Path

REAL_APP = Path(__file__).resolve().parents[1]
SB = None
P = None
_saved = None


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-cleanup-"))
    legacy_config.write(SB / "photolib")       # the dumps / hand-made folders these tests use
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos"
    d = lib / "camera_dump"
    jpeg(d / "A/IMG_1.jpg", 1)
    (d / "A/IMG_1.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')     # travels with IMG_1
    (d / "A/.DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    jpeg(d / "B/sub/IMG_2.jpg", 2)
    (d / "B/sub/._IMG_2.jpg").write_bytes(b"\x00\x05\x16\x07")               # AppleDouble litter
    jpeg(d / "C/IMG_3.jpg", 3)
    (d / "C/notes.txt").write_text("keep me")                                 # not litter: C stays
    jpeg(d / "D/IMG_4.jpg", 4)
    (d / "D/IMG_4b.xmp").write_bytes(b"<x/>")                                 # an orphan sidecar: D stays
    jpeg(lib / "old phone/E/IMG_5.jpg", 5)
    jpeg(lib / "Travel/F/IMG_6.jpg", 6)                                       # hand-made: never offered
    (lib / "organised/2024").mkdir(parents=True)

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.cleanup, photolib.db, photolib.organize, photolib.purge, photolib.scan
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
    out = {}
    for d, dirs, fs in os.walk(SB / "Photos"):
        dirs[:] = [x for x in dirs if not x.startswith(".photolib")]
        out[to_rel(d, SB)] = None
        for f in fs:
            p = os.path.join(d, f)
            out[to_rel(p, SB)] = hashlib.sha256(Path(p).read_bytes()).hexdigest()
    return out


def mid(db, rel):
    return db.execute("SELECT id FROM media WHERE rel_path=?", ("Photos/" + rel,)).fetchone()[0]


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()
        self.before = tree()
        o = P.organize
        dest = "Photos/organised/2024"
        self.batches = [o.move(self.db, [mid(self.db, f"camera_dump/{r}")], dest)["batch"]
                        for r in ("A/IMG_1.jpg", "B/sub/IMG_2.jpg", "C/IMG_3.jpg", "D/IMG_4.jpg")]
        self.batches.append(o.move(self.db, [mid(self.db, "Travel/F/IMG_6.jpg")], dest)["batch"])

    def tearDown(self):
        for b in reversed(self.batches):
            P.organize.undo(self.db, b)
        self.assertEqual(tree(), self.before)
        self.db.close()

    def test_offers_only_truly_empty_dump_folders(self):
        got = {f["path"]: f["litter"] for f in P.cleanup.empty_folders(self.db)}
        self.assertEqual(got, {"Photos/camera_dump/A": 1,      # .DS_Store only (the .xmp moved along)
                               "Photos/camera_dump/B": 1})     # topmost: B, not B/sub

    def test_remove_and_undo(self):
        c = P.cleanup
        with self.assertRaises(P.organize.MoveError):
            c.remove(self.db, ["Photos/camera_dump/C"])           # not empty
        with self.assertRaises(P.organize.MoveError):
            c.remove(self.db, ["Photos/Travel/F"])                    # hand-made
        r = c.remove(self.db)
        self.assertEqual(sorted(r["removed"]), ["Photos/camera_dump/A", "Photos/camera_dump/B"])
        lib = SB / "Photos/camera_dump"
        self.assertFalse((lib / "A").exists())
        self.assertFalse((lib / "B").exists())
        self.assertTrue((lib / "C/notes.txt").exists())
        self.assertTrue((SB / P.organize.TRASH / r["batch"] / "camera_dump/A/.DS_Store").exists())
        self.assertEqual(c.empty_folders(self.db), [])
        with self.assertRaises(P.organize.MoveError):
            c.remove(self.db)                                                  # nothing left
        u = c.undo(self.db, r["batch"])
        self.assertEqual((u["folders"], u["failed"]), (3, []))                 # A, B, B/sub
        self.assertTrue((lib / "A/.DS_Store").exists())
        self.assertTrue((lib / "B/sub/._IMG_2.jpg").exists())
        with self.assertRaises(P.organize.MoveError):
            c.undo(self.db, r["batch"])

    def test_folder_that_gained_a_file_stays(self):
        a = SB / "Photos/camera_dump/A"
        offered = [f["path"] for f in P.cleanup.empty_folders(self.db)]
        (a / "new.jpg").write_bytes(b"x")                                      # arrived after the list was drawn
        try:
            with self.assertRaises(P.organize.MoveError):
                P.cleanup.remove(self.db, offered)                             # A is no longer on offer
            r = P.cleanup.remove(self.db)
            self.assertEqual(r["removed"], ["Photos/camera_dump/B"])
            P.cleanup.undo(self.db, r["batch"])
        finally:
            (a / "new.jpg").unlink()

    def test_undo_approval_after_removal_recreates_folder(self):
        r = P.cleanup.remove(self.db)
        P.organize.undo(self.db, self.batches[0])                              # IMG_1 + .xmp go back to A
        self.assertTrue((SB / "Photos/camera_dump/A/IMG_1.jpg").exists())
        self.batches.pop(0)
        P.cleanup.undo(self.db, r["batch"])                                    # A already exists again: fine


if __name__ == "__main__":
    unittest.main()


class EmptiedAfterTrash(unittest.TestCase):
    """Trash (or move) the last file of a folder: a dump folder goes at once, your own folder is asked about.
    One undo of the batch brings back the folders and the files."""
    def setUp(self):
        self.db = P.db.connect()
        self.before = tree()

    def tearDown(self):
        self.assertEqual(tree(), self.before)
        self.db.close()

    def undo(self, batch):
        P.cleanup.restore_dirs(self.db, batch)
        P.organize.undo(self.db, batch)

    def test_dump_folder_removed_with_its_last_file(self):
        r = P.organize.trash(self.db, [mid(self.db, "camera_dump/A/IMG_1.jpg")])
        t = P.cleanup.tidy_after(self.db, r["batch"])
        self.assertEqual(t, {"folders_removed": ["Photos/camera_dump/A"], "empty_own": []})
        self.assertFalse((SB / "Photos/camera_dump/A").exists())
        self.undo(r["batch"])

    def test_not_empty_stays(self):
        r = P.organize.trash(self.db, [mid(self.db, "camera_dump/C/IMG_3.jpg")])   # notes.txt is left
        self.assertEqual(P.cleanup.tidy_after(self.db, r["batch"]), {"folders_removed": [], "empty_own": []})
        self.undo(r["batch"])

    def test_own_folder_is_asked_then_removed(self):
        r = P.organize.trash(self.db, [mid(self.db, "Travel/F/IMG_6.jpg")], confirm=["Travel"])
        t = P.cleanup.tidy_after(self.db, r["batch"])
        self.assertEqual(t, {"folders_removed": [], "empty_own": ["Photos/Travel/F"]})
        self.assertTrue((SB / "Photos/Travel/F").is_dir())                   # nothing happens until you say so
        with self.assertRaises(P.organize.MoveError):
            P.cleanup.remove_own(self.db, r["batch"], ["Photos/Travel"])      # only what this batch emptied
        self.assertEqual(P.cleanup.remove_own(self.db, r["batch"], ["Photos/Travel/F"])["removed"], ["Photos/Travel/F"])
        self.assertFalse((SB / "Photos/Travel/F").exists())
        self.assertTrue((SB / "Photos/Travel").is_dir())                     # the top folder itself never goes
        self.undo(r["batch"])

    def test_move_empties_a_dump_folder(self):
        r = P.organize.move(self.db, [mid(self.db, "old phone/E/IMG_5.jpg")], "Photos/organised/2024")
        self.assertEqual(P.cleanup.tidy_after(self.db, r["batch"])["folders_removed"], ["Photos/old phone/E"])
        self.undo(r["batch"])


class DeleteFolder(unittest.TestCase):
    """Delete folder: its files go to the Trash as one batch, the folder tree is removed in that batch,
    and one Undo (or restoring the batch from the Trash) brings back both."""
    def setUp(self):
        self.db = P.db.connect()
        self.before = tree()

    def tearDown(self):
        self.assertEqual(tree(), self.before)
        self.db.close()

    def undo(self, batch):                       # what POST /api/undo does
        P.cleanup.restore_dirs(self.db, batch)
        P.organize.undo(self.db, batch)

    def test_preview_touches_nothing(self):
        pv = P.cleanup.delete_folder(self.db, "Photos/camera_dump/C", preview=True)
        self.assertEqual((pv["photos"], pv["others"], pv["subfolders"]), (1, 1, 0))     # IMG_3 + notes.txt
        self.assertEqual(pv["files"], ["notes.txt"])
        self.assertTrue((SB / "Photos/camera_dump/C/IMG_3.jpg").exists())

    def test_files_and_others_go_then_undo(self):
        r = P.cleanup.delete_folder(self.db, "Photos/camera_dump/C")
        self.assertEqual((r["trashed"], r["removed"], r["failed"]), (1, ["Photos/camera_dump/C"], []))
        self.assertFalse((SB / "Photos/camera_dump/C").exists())
        self.assertTrue((SB / P.organize.TRASH / r["batch"] / "camera_dump/C/notes.txt").exists())
        self.assertIn(r["batch"], [b["batch"] for b in P.organize.trash_list(self.db)["batches"]])
        self.undo(r["batch"])

    def test_subfolders_and_litter_restore_from_trash(self):
        r = P.cleanup.delete_folder(self.db, "Photos/camera_dump/B")
        self.assertEqual(r["removed"], ["Photos/camera_dump/B"])
        self.assertFalse((SB / "Photos/camera_dump/B").exists())
        self.assertTrue((SB / "Photos/camera_dump").is_dir())
        self.undo(r["batch"])                    # POST /api/restore of the whole batch does the same

    def test_hand_made_folder_asks(self):
        with self.assertRaises(P.organize.NeedsConfirm):
            P.cleanup.delete_folder(self.db, "Photos/Travel/F")
        self.assertTrue((SB / "Photos/Travel/F/IMG_6.jpg").exists())
        r = P.cleanup.delete_folder(self.db, "Photos/Travel/F", confirm=["Travel"])
        self.assertEqual(r["removed"], ["Photos/Travel/F"])
        self.undo(r["batch"])

    def test_top_folder_can_go(self):
        r = P.cleanup.delete_folder(self.db, "Photos/old phone")
        self.assertEqual(r["removed"], ["Photos/old phone"])
        self.assertFalse((SB / "Photos/old phone").exists())
        self.undo(r["batch"])

    def test_empty_folder_and_undo(self):
        (SB / "Photos/Travel/Empty/inner").mkdir(parents=True)
        try:
            with self.assertRaises(P.organize.NeedsConfirm):
                P.cleanup.delete_folder(self.db, "Photos/Travel/Empty")
            r = P.cleanup.delete_folder(self.db, "Photos/Travel/Empty", confirm=["Travel"])
            self.assertEqual((r["trashed"], r["removed"]), (0, ["Photos/Travel/Empty"]))
            self.assertFalse((SB / "Photos/Travel/Empty").exists())
            self.assertEqual(P.cleanup.restore_dirs(self.db, r["batch"]), 2)
            self.assertTrue((SB / "Photos/Travel/Empty/inner").is_dir())
        finally:
            shutil.rmtree(SB / "Photos/Travel/Empty", ignore_errors=True)

    def test_files_only_folder_is_listed_then_goes(self):
        g = SB / "Photos/old phone/G"
        (g / "sub").mkdir(parents=True)
        (g / "IMG_9.xmp").write_text("<x/>")
        (g / "sub/.hidden").write_text("h")
        (g / ".DS_Store").write_bytes(b"\x00")
        try:
            pv = P.cleanup.delete_folder(self.db, "Photos/old phone/G", preview=True)
            self.assertEqual((pv["photos"], pv["others"], pv["subfolders"]), (0, 3, 1))
            self.assertEqual(pv["files"], [".DS_Store", "IMG_9.xmp", "sub/.hidden"])    # hidden ones named too
            with self.assertRaises(P.organize.MoveError):                              # changed since you looked
                P.cleanup.delete_folder(self.db, "Photos/old phone/G", expect={"photos": 0, "others": 2})
            r = P.cleanup.delete_folder(self.db, "Photos/old phone/G", expect={"photos": 0, "others": 3})
            self.assertEqual((r["removed"], r["others"]), (["Photos/old phone/G"], 3))
            self.assertFalse(g.exists())
            b = [x for x in P.organize.trash_list(self.db)["batches"] if x["batch"] == r["batch"]]
            self.assertEqual((b[0]["files"], b[0]["others"]), (0, 3))                    # Empty Trash sees it
            self.assertEqual(P.purge.preview(self.db, [r["batch"]])["files"], 3)        # what you type: every file
            self.undo(r["batch"])
            self.assertTrue((g / "sub/.hidden").exists())
            self.assertEqual(self.db.execute("SELECT state FROM trash WHERE batch=?", (r["batch"],)).fetchone()[0],
                             "restored")
        finally:
            shutil.rmtree(g, ignore_errors=True)

    def test_never_these(self):
        for p in ("Photos", "Photos/organised", "Photos/../x", "Photos/.photolib-trash", "elsewhere"):
            with self.assertRaises(P.organize.MoveError, msg=p):
                P.cleanup.delete_folder(self.db, p)
