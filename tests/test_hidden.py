"""Hidden photos, Phase 1 (PLAN 3.5): storage, database, scan, backups. On a throwaway sandbox volume only.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import hashlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

import legacy_config
from photolib.paths import to_rel

REAL_APP = Path(__file__).resolve().parents[1]
SB = OUT = VOL = P = None
_saved = None
T_MAY = int(time.mktime((2024, 5, 1, 12, 0, 0, 0, 0, -1)) * 1000)
T_JUN = int(time.mktime((2023, 6, 9, 9, 30, 0, 0, 0, -1)) * 1000)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def tree(base):
    out = {}
    for d, _, fs in os.walk(base):
        for f in fs:
            if f not in (".DS_Store", ".photolib-target.json"):
                out[to_rel(os.path.join(d, f), base)] = sha(os.path.join(d, f))
    return out


def setUpModule():
    global SB, OUT, VOL, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-hidden-"))
    OUT = Path(tempfile.mkdtemp(prefix="photolib-hidden-backups-")).resolve()
    VOL = Path(tempfile.mkdtemp(prefix="photolib-hidden-volumes-")).resolve()
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos"
    a = lib / "camera_dump/A"
    jpeg(a / "IMG_0001.jpg", 1)                                                                   # Live Photo + sidecar
    (a / "IMG_0001.mov").write_bytes(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + os.urandom(4000))
    (a / "IMG_0001.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')
    jpeg(a / "IMG_0002.jpg", 2)
    jpeg(a / "IMG_0003.jpg", 3)
    (lib / "old phone").mkdir()
    shutil.copy2(a / "IMG_0002.jpg", lib / "old phone/copy_of_0002.jpg")                       # exact copy, other dump
    jpeg(lib / "organised/2024/2024-05-01 Goa/IMG_0200.jpg", 7)
    (lib / "Travel/Goa").mkdir(parents=True)
    shutil.copy2(lib / "organised/2024/2024-05-01 Goa/IMG_0200.jpg", lib / "Travel/Goa/dup_0200.jpg")   # hand-made copy
    jpeg(lib / "organised/2024/2024-05-01 Goa/IMG_0201.jpg", 8)
    jpeg(lib / "Travel/Goa/IMG_0300.jpg", 9)
    jpeg(lib / "organised/2023/2023-06 June/IMG_0400.jpg", 10)
    jpeg(lib / ".other-dot-folder/IMG_9999.jpg", 11)                                             # still never scanned
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.albums, photolib.db, photolib.mirror, photolib.organize, photolib.scan, photolib.upload  # noqa
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME          # never the real SSD
    P = photolib
    P.mirror.VOLUMES = VOL
    db = P.db.connect()
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(db, "Photos", workers=1)
        P.scan.pair_live(db)
    with db:
        db.execute("UPDATE media SET taken_ms = ?", (T_MAY,))
        db.execute("UPDATE media SET taken_ms = ? WHERE rel_path LIKE '%IMG_0001%'", (T_JUN,))
        db.execute("UPDATE media SET taken_ms = NULL WHERE rel_path LIKE '%IMG_0003%'")
    db.close()


def tearDownModule():
    if P:
        P.mirror.shutdown()
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    for d in (SB, OUT, VOL):
        shutil.rmtree(d, ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()
        self.o = P.organize
        self.H = self.o.HIDDEN

    def tearDown(self):
        self.db.close()

    def mid(self, name):
        return self.db.execute("SELECT id FROM media WHERE rel_path LIKE ?", (f"%/{name}",)).fetchone()[0]

    def path(self, name):
        return self.db.execute("SELECT rel_path FROM media WHERE rel_path LIKE ?", (f"%/{name}",)).fetchone()[0]

    def count(self, pred):
        return self.db.execute(f"SELECT count(*) FROM media WHERE {pred}").fetchone()[0]

    def rescan(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return P.scan.ingest(self.db, "Photos", workers=1)


class Predicates(Base):
    def test_sql_matches_python(self):
        o = self.o
        for rel, vis, hid, tr in [("Photos/a/b.jpg", 1, 0, 0), (f"{o.HIDDEN}/x/b.jpg", 0, 1, 0),
                                  (f"{o.TRASH}/abc/x.jpg", 0, 0, 1), (f"{o.TRASH}/abc/.photolib-hidden/x.jpg", 0, 0, 1),
                                  ("Photos/.photolib-hiddenX/b.jpg", 1, 0, 0)]:
            q = lambda p: self.db.execute(f"SELECT {p} FROM (SELECT ? AS rel_path)", (rel,)).fetchone()[0]
            self.assertEqual((q(o.VISIBLE), q(o.HIDDEN_SQL), q(o.TRASHED)), (vis, hid, tr), rel)
            self.assertEqual(q(o.PRESENT), 1 - tr, rel)
            self.assertEqual(o.in_hidden(rel), bool(hid), rel)
        self.assertFalse(hasattr(o, "LIVE"))                      # Phase 2: every use chose PRESENT or VISIBLE

    def test_folders(self):
        o, H = self.o, self.H
        self.assertEqual(o.hidden_folder("Photos/organised/2024/2024-05-01 Goa", T_MAY), f"{H}/organised/2024/2024-05-01 Goa")
        self.assertEqual(o.hidden_folder("Photos/Travel/Goa", T_MAY), f"{H}/Travel/Goa")
        self.assertEqual(o.hidden_folder("Photos/camera_dump/A", T_MAY), f"{H}/organised/2024/2024-05-01")
        self.assertEqual(o.hidden_folder("Photos/Inbox", None), f"{H}/organised/Undated")
        self.assertEqual(o.unhidden_folder(f"{H}/Travel/Goa", T_MAY), "Photos/Travel/Goa")
        # deleted-dump fallback (D2): a dump path whose dump is gone lands in organised/ by date
        self.assertEqual(o.unhidden_folder(f"{H}/iphone_backup/DCIM", T_JUN), "Photos/organised/2023/2023-06-09")
        self.assertEqual(o.unhidden_folder(f"{H}/camera_dump/A", T_JUN), "Photos/camera_dump/A")   # dump still there


class HideUnhide(Base):
    def test_handmade_needs_confirm_and_copies_go_together(self):
        o, H = self.o, self.H
        before = tree(SB / "Photos")
        n_rows = self.count("1")
        with self.assertRaises(o.NeedsConfirm) as cm:                 # its copy is in a hand-made folder
            o.hide(self.db, [self.mid("IMG_0200.jpg")])
        self.assertEqual(cm.exception.folders, ["Travel"])
        self.assertEqual(tree(SB / "Photos"), before)                 # nothing moved
        pv = o.hide(self.db, [self.mid("IMG_0200.jpg")], confirm=["Travel"], preview=True)
        self.assertEqual((pv["total"], pv["copies"]), (2, 1))
        r = o.hide(self.db, [self.mid("IMG_0200.jpg")], confirm=["Travel"])
        self.assertEqual((r["hidden"], r["failed"]), (2, []))
        self.assertEqual(self.path("IMG_0200.jpg"), f"{H}/organised/2024/2024-05-01 Goa/IMG_0200.jpg")
        self.assertEqual(self.path("dup_0200.jpg"), f"{H}/Travel/Goa/dup_0200.jpg")
        self.assertFalse((SB / "Photos/organised/2024/2024-05-01 Goa/IMG_0200.jpg").exists())
        self.assertEqual(sha(SB / H / "Travel/Goa/dup_0200.jpg"), before["Travel/Goa/dup_0200.jpg"])
        # rescan: still known, nothing missing, no new rows; the other dot-folder is still skipped
        s = self.rescan()
        self.assertEqual((s["missing"], s["added"]), (0, 0))
        self.assertEqual(self.count("1"), n_rows)
        self.assertFalse(self.db.execute("SELECT 1 FROM media WHERE rel_path LIKE '%other-dot%'").fetchone())
        self.assertEqual(self.count(o.HIDDEN_SQL), 2)
        self.assertIn(self.mid("IMG_0200.jpg"), o.hidden_ids(self.db))
        # un-hide: back to the exact paths, even after the original folder was removed
        os.rmdir(SB / "Photos/Travel/Goa") if not any((SB / "Photos/Travel/Goa").iterdir()) else None
        u = o.unhide(self.db, [self.mid("dup_0200.jpg")])                # one copy picked: both come back (D4)
        self.assertEqual(u["unhidden"], 2)
        self.assertEqual(tree(SB / "Photos"), before)
        self.assertEqual(self.count(o.HIDDEN_SQL), 0)
        self.assertTrue((SB / H).is_dir())                                # root kept, emptied subfolders pruned
        self.assertEqual(list((SB / H).iterdir()), [])

    def test_live_photo_group_from_a_dump_and_undo(self):
        o, H = self.o, self.H
        before = tree(SB / "Photos")
        r = o.hide(self.db, [self.mid("IMG_0001.jpg")])
        self.assertEqual(r["hidden"], 2)                                  # still + .mov (media rows)
        d = SB / H / "organised/2023/2023-06-09"
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["IMG_0001.jpg", "IMG_0001.mov", "IMG_0001.xmp"])
        img = self.db.execute(f"SELECT {self.o.live_paired()} FROM media WHERE id=?",
                              (self.mid("IMG_0001.jpg"),)).fetchone()[0]
        self.assertEqual(img, 1)                                          # still paired while hidden
        self.assertEqual(self.rescan()["missing"], 0)
        o.undo(self.db, r["batch"])
        self.assertEqual({k: v for k, v in tree(SB / "Photos").items() if not k.startswith(".photolib-hidden")}, before)
        self.assertEqual(self.path("IMG_0001.mov"), "Photos/camera_dump/A/IMG_0001.mov")

    def test_dump_item_unhides_into_organised_and_undated(self):
        o, H = self.o, self.H
        r = o.hide(self.db, [self.mid("IMG_0002.jpg"), self.mid("IMG_0003.jpg")])
        self.assertEqual(r["hidden"], 3)                                  # + copy_of_0002 in "old phone"
        self.assertEqual(self.path("copy_of_0002.jpg"), f"{H}/organised/2024/2024-05-01/copy_of_0002.jpg")
        self.assertEqual(self.path("IMG_0003.jpg"), f"{H}/organised/Undated/IMG_0003.jpg")
        o.unhide(self.db, [self.mid("IMG_0002.jpg"), self.mid("IMG_0003.jpg")])
        self.assertEqual(self.path("IMG_0002.jpg"), "Photos/organised/2024/2024-05-01/IMG_0002.jpg")
        self.assertEqual(self.path("IMG_0003.jpg"), "Photos/organised/Undated/IMG_0003.jpg")
        self.assertTrue((SB / "Photos/organised/Undated/IMG_0003.jpg").is_file())

    def test_name_clash_gets_suffix_and_nothing_overwritten(self):
        o, H = self.o, self.H
        clash = SB / H / "organised/2024/2024-05-01 Goa/IMG_0201.jpg"
        clash.parent.mkdir(parents=True, exist_ok=True)
        clash.write_bytes(b"not ours")
        i = self.mid("IMG_0201.jpg")
        o.hide(self.db, [i])
        self.assertEqual(clash.read_bytes(), b"not ours")
        self.assertEqual(self.path("IMG_0201 (1).jpg"), f"{H}/organised/2024/2024-05-01 Goa/IMG_0201 (1).jpg")
        clash.unlink()
        o.unhide(self.db, [i])                                            # back under its own name (D2)
        self.assertEqual(self.path("IMG_0201.jpg"), "Photos/organised/2024/2024-05-01 Goa/IMG_0201.jpg")
        self.assertTrue((SB / "Photos/organised/2024/2024-05-01 Goa/IMG_0201.jpg").is_file())

    def test_trash_and_restore_stays_hidden(self):
        o, H = self.o, self.H
        o.hide(self.db, [self.mid("IMG_0400.jpg")])
        t = o.trash(self.db, [self.mid("IMG_0400.jpg")])
        self.assertTrue(o.in_trash(self.path("IMG_0400.jpg")))
        self.assertEqual(self.db.execute(f"SELECT count(*) FROM media WHERE {o.TRASHED} AND rel_path LIKE '%IMG_0400%'")
                         .fetchone()[0], 1)
        with self.assertRaises(o.MoveError):
            o.unhide(self.db, [self.mid("IMG_0400.jpg")])                 # in the Trash: not un-hidden from there
        o.undo(self.db, t["batch"])                                       # Restore
        self.assertEqual(self.path("IMG_0400.jpg"), f"{H}/organised/2023/2023-06 June/IMG_0400.jpg")
        o.unhide(self.db, [self.mid("IMG_0400.jpg")])

    def test_errors(self):
        o = self.o
        with self.assertRaises(o.MoveError):
            o.unhide(self.db, [self.mid("IMG_0300.jpg")])                 # not hidden
        with self.assertRaises(o.MoveError):
            o.hide(self.db, [])
        with self.assertRaises(o.MoveError):
            o.check_folder(self.H, must_exist=False)                      # never a user-typed destination


class Albums(Base):
    def test_hidden_ids_cannot_be_added_found_or_removed(self):
        A, o = P.albums, self.o
        i300 = self.mid("IMG_0300.jpg")
        al = A.create_album(self.db, "Goa", [i300])
        o.hide(self.db, [i300], confirm=["Travel"])
        with self.assertRaises(A.AlbumError):
            A.add_items(self.db, al["id"], [i300])
        with self.assertRaises(A.AlbumError):
            A.create_album(self.db, "x", [i300])
        r = A.remove_items(self.db, al["id"], [i300])
        self.assertEqual(r["removed"], 0)                                 # answers like an unknown id
        self.assertEqual(self.db.execute("SELECT count(*) FROM collection_media WHERE collection_id=? AND media_id=?",
                                         (al["id"], i300)).fetchone()[0], 1)  # membership kept (D5)
        self.assertEqual(r["n"], 0)                                       # and not counted
        o.unhide(self.db, [i300])
        self.assertEqual(A.remove_items(self.db, al["id"], [i300])["removed"], 1)


class UploadAndInbox(Base):
    def test_upload_of_a_hidden_photo_reveals_nothing(self):
        o, U = self.o, P.upload
        i = self.mid("IMG_0300.jpg")
        o.hide(self.db, [i], confirm=["Travel"])
        data = (SB / self.path("IMG_0300.jpg")).read_bytes()
        r = U.receive(self.db, io.BytesIO(data), len(data), name="again.jpg")
        self.assertEqual(r["status"], "duplicate")
        self.assertIsNone(r["id"])
        self.assertIsNone(r["existing_path"])
        self.assertFalse(any((SB / "Photos/Inbox").glob("again*")))
        o.unhide(self.db, [i])
        r = U.receive(self.db, io.BytesIO(data), len(data), name="again.jpg")
        self.assertEqual((r["status"], r["id"]), ("duplicate", i))

    def test_inbox_copy_of_a_hidden_photo_is_hidden_too(self):
        o, U, H = self.o, P.upload, self.H
        i = self.mid("IMG_0002.jpg")
        o.hide(self.db, [i])
        src = SB / self.db.execute("SELECT rel_path FROM media WHERE id=?", (i,)).fetchone()[0]
        U.ensure_inbox()
        shutil.copy2(src, SB / "Photos/Inbox/dropped.jpg")
        with contextlib.redirect_stdout(io.StringIO()):
            out = U.import_inbox(self.db, workers=1)
        self.assertEqual(out.get("hidden"), 1)
        self.assertFalse((SB / "Photos/Inbox/dropped.jpg").exists())
        self.assertTrue(o.in_hidden(self.path("dropped.jpg")))
        self.assertNotIn("dropped", " ".join(out["duplicate_of"]))
        o.unhide(self.db, [i])


class Backups(Base):
    def test_mirror_and_vault_keep_hidden_files(self):
        M, o, H = P.mirror, self.o, self.H
        for t in M.targets():
            M.remove(t["id"])
        i = self.mid("IMG_0400.jpg")
        mirror = M.add("Mirror", "mirror", str(OUT / "mirror"))
        vault = M.add("Vault", "vault", str(OUT / "vault"))
        M.sync(mirror, con=self.db)
        r = o.hide(self.db, [i])
        rel = self.db.execute("SELECT rel_path FROM media WHERE id=?", (i,)).fetchone()[0]
        M.sync(mirror, con=self.db)
        M.sync(vault, con=self.db)
        for root in (OUT / "mirror", OUT / "vault"):
            self.assertEqual(sha(root / rel), sha(SB / rel), root)
        self.assertEqual({k: v for k, v in tree(OUT / "mirror/Photos").items()},
                         {k: v for k, v in tree(SB / "Photos").items()})            # moved, nothing lost or extra
        o.unhide(self.db, [i])
        M.sync(mirror, con=self.db)
        back = self.db.execute("SELECT rel_path FROM media WHERE id=?", (i,)).fetchone()[0]
        self.assertTrue((OUT / "mirror" / back).is_file())
        self.assertFalse((OUT / "mirror" / rel).exists())
        self.assertTrue((OUT / "vault" / rel).is_file())                            # a vault never deletes
        del r
        for t in M.targets():
            M.remove(t["id"])


if __name__ == "__main__":
    unittest.main()
