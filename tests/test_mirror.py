"""Vaults & Mirrors (photolib.mirror) and the Trash purge's mirror watermark, on a throwaway sandbox volume with its
own library folder name. Backup targets and the fake /Volumes are temp folders: never a real drive or library.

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
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path


def _rel(path, base):
    """As the database stores it: '/' separators on every OS."""
    return os.path.relpath(path, base).replace(os.sep, "/")

REAL_APP = Path(__file__).resolve().parents[1]
PORT = 24365 + os.getpid() % 500
CONFIG = {"lib_dir": "Pix", "sources": ["dump"], "handmade": [], "inbox_dir": "New"}
SB = OUT = VOL = P = LIB = _saved = _srv = None


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def jpeg(path, seed):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(path, "JPEG")


def tree(base, skip_trash=False):
    """{relative path: sha256} of the files under base (our marker left out)."""
    out = {}
    for d, dirs, fs in os.walk(base):
        if skip_trash:
            dirs[:] = [x for x in dirs if x != ".photolib-trash"]
        for f in fs:
            if f in (".photolib-target.json", ".DS_Store"):
                continue
            out[_rel(os.path.join(d, f), base)] = sha(os.path.join(d, f))
    return out


def setUpModule():
    global SB, OUT, VOL, P, LIB, _saved, _srv
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-mirror-"))
    OUT = Path(tempfile.mkdtemp(prefix="photolib-backups-")).resolve()
    VOL = Path(tempfile.mkdtemp(prefix="photolib-volumes-")).resolve()
    (SB / "photolib").mkdir()
    (SB / "photolib/config.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REAL_APP / "web", SB / "photolib/app/web")
    a = SB / CONFIG["lib_dir"] / "dump/A"
    for i in range(1, 7):
        jpeg(a / f"IMG_{i:04d}.jpg", i)
    (a / "IMG_0001.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.mirror, photolib.organize, photolib.purge, photolib.scan, photolib.server
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME
    P = photolib
    LIB = P.config.LIB_DIR
    assert LIB == CONFIG["lib_dir"]
    P.mirror.VOLUMES = VOL
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(P.db.connect(), LIB, workers=1)
    P.server.PORT = PORT
    _srv = ThreadingHTTPServer(("127.0.0.1", PORT), P.server.Handler)
    threading.Thread(target=_srv.serve_forever, daemon=True).start()


def tearDownModule():
    if _srv:
        _srv.shutdown()
        _srv.server_close()
    if P:
        P.mirror.shutdown()
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    for d in (SB, OUT, VOL):
        shutil.rmtree(d, ignore_errors=True)


def clear_targets():
    for t in P.mirror.targets():
        P.mirror.remove(t["id"])
    P.mirror.legacy_path().unlink(missing_ok=True)


def mid(db, name):
    return db.execute("SELECT id FROM media WHERE rel_path LIKE ? AND content_hash IS NOT NULL",
                      (f"%/{name}",)).fetchone()[0]


class Base(unittest.TestCase):
    def setUp(self):
        clear_targets()
        self.db = P.db.connect()

    def tearDown(self):
        self.db.close()
        clear_targets()

    def fresh(self, name):
        p = OUT / f"{name}-{time.monotonic_ns()}"
        return p


class Targets(Base):
    def test_rejects_library_data_and_their_parents(self):
        M = P.mirror
        for bad in (SB / LIB / "x", SB, SB / "photolib" / "backup", SB.parent, Path("/")):
            with self.assertRaises(M.MirrorError, msg=str(bad)):
                M.add("x", "mirror", str(bad))
        with self.assertRaises(M.MirrorError):
            M.add("x", "mirror", "relative/path")
        self.assertEqual(M.targets(), [])

    def test_overlapping_targets_and_names(self):
        M = P.mirror
        a = self.fresh("a")
        M.add("One", "mirror", str(a))
        for bad in (a, a / "inner"):
            with self.assertRaises(M.MirrorError):
                M.add("Two", "vault", str(bad))
        with self.assertRaises(M.MirrorError):
            M.add("One", "vault", str(self.fresh("b")))          # same name
        self.assertEqual(len(M.targets()), 1)

    def test_adopts_existing_folder_and_refuses_foreign_marker(self):
        M = P.mirror
        old = self.fresh("old")
        (old / LIB).mkdir(parents=True)
        (old / LIB / "keep.txt").write_text("earlier backup")
        t = M.add("Adopted", "mirror", str(old))
        self.assertEqual((old / LIB / "keep.txt").read_text(), "earlier backup")
        self.assertEqual(json.loads((old / M.MARKER).read_text()), {"id": t["id"], "kind": "mirror"})
        self.assertEqual(M.locate(t), old)
        other = self.fresh("other")
        other.mkdir()
        (other / M.MARKER).write_text(json.dumps({"id": "someone-else", "kind": "vault"}))
        with self.assertRaises(M.MirrorError):
            M.add("Foreign", "vault", str(other))
        (old / M.MARKER).write_text(json.dumps({"id": t["id"], "kind": "vault"}))     # kind changed: not ours
        self.assertIsNone(M.locate(t))
        self.assertFalse(M.status(t, self.db)["attached"])

    def test_remove_keeps_backed_up_files(self):
        M = P.mirror
        p = self.fresh("rm")
        t = M.add("Gone", "vault", str(p))
        (p / "file.txt").write_text("x")
        M.remove(t["id"])
        self.assertEqual((p / "file.txt").read_text(), "x")
        self.assertFalse((p / M.MARKER).exists())
        self.assertEqual(json.loads((SB / "photolib/config.json").read_text())["targets"], [])
        M.add("Again", "vault", str(p))                          # can be added again

    def test_remount_under_volumes(self):
        M = P.mirror
        (VOL / "Backup").mkdir()
        t = M.add("Drive", "vault", str(VOL / "Backup" / "photo backup"))
        self.assertEqual((t["volume"], t["subpath"]), ("Backup", "photo backup"))
        os.rename(VOL / "Backup", VOL / "Backup 1")              # macOS mounts a second drive of that name like this
        try:
            self.assertEqual(M.locate(t), VOL / "Backup 1" / "photo backup")
        finally:
            os.rename(VOL / "Backup 1", VOL / "Backup")

    def test_edit_repoints(self):
        M = P.mirror
        a, b = self.fresh("ea"), self.fresh("eb")
        t = M.add("E", "mirror", str(a))
        t2 = M.edit(t["id"], name="E2", path=str(b))
        self.assertEqual((t2["name"], t2["path"]), ("E2", str(b)))
        self.assertEqual(M.locate(t2), b)

    def test_config_validation(self):
        C = P.config
        for bad in ([{"id": "a", "name": "A", "kind": "copy", "path": "/x"}],
                    [{"id": "a", "name": "A", "kind": "vault", "path": ""}],
                    [{"id": "a", "name": "A", "kind": "vault", "path": "/x"}, {"id": "a", "name": "B", "kind": "vault", "path": "/y"}],
                    "nope"):
            with self.assertRaises(C.ConfigError):
                C.read_dict({**CONFIG, "targets": bad})


class Replay(unittest.TestCase):
    def test_net_moves(self):
        n = P.mirror.net_moves
        self.assertEqual(n([("L/a", "L/b"), ("L/b", "L/c")]), [("L/a", "L/c")])
        self.assertEqual(n([("L/a", "L/b"), ("L/b", "L/a")]), [])
        self.assertEqual(sorted(n([("L/a", "L/t"), ("L/b", "L/a"), ("L/t", "L/b")])), [("L/a", "L/b"), ("L/b", "L/a")])

    def test_swap_and_chain_on_target(self):
        root = Path(tempfile.mkdtemp(prefix="photolib-replay-"))
        try:
            d = root / LIB / "f"
            d.mkdir(parents=True)
            for n in "abc":
                (d / n).write_text(n)
            L = f"{LIB}/f"
            pairs = P.mirror.net_moves([(f"{L}/a", f"{L}/t"), (f"{L}/b", f"{L}/a"), (f"{L}/t", f"{L}/b"),   # swap a, b
                                        (f"{L}/c", f"{L}/sub/c"), (f"{L}/missing", f"{L}/x")])
            r = P.mirror._replay(root, pairs, False, None)
            self.assertEqual(((d / "a").read_text(), (d / "b").read_text(), (d / "sub/c").read_text()), ("b", "a", "c"))
            self.assertEqual((r["renamed"], r["skipped"]), (3, 1))
            self.assertEqual(sorted(p.name for p in d.iterdir()), ["a", "b", "sub"])     # no temp names left
        finally:
            shutil.rmtree(root)


class Mirror(Base):
    def test_mirror_opened_as_the_library(self):
        """storage.promote: config.json comes along (targets cleared), the newest snapshot becomes library.db in
        <mirror>/photolib/, and the old library can never sync over it again."""
        import sqlite3
        import photolib.storage as S
        M = P.mirror
        root = self.fresh("promote")
        t = M.add("Mirror", "mirror", str(root))
        M.sync(t, con=self.db)
        cfg = json.loads((root / "photolib/config.json").read_text())
        self.assertEqual([x["id"] for x in cfg["targets"]], [t["id"]])            # a copy of the live settings
        self.assertEqual(S.inspect(root)["backup_kind"], "mirror")
        with self.assertRaises(S.NeedsConfirm) as e:
            S.resolve(str(root))
        info = e.exception.info
        self.assertEqual((info["kind"], info["lib_dir"], Path(info["data"])), ("mirror", LIB, root / "photolib"))
        self.assertTrue(info["snapshot_at"] and info["current_open"])
        data, created = S.resolve(str(root / LIB), promote_ok=True)               # picked the photo folder inside
        self.assertEqual((data, created), (root / "photolib", False))
        self.assertEqual(json.loads((data / "config.json").read_text())["targets"], [])
        n = sqlite3.connect(data / "library.db").execute("SELECT count(*) FROM media").fetchone()[0]
        self.assertEqual(n, self.db.execute("SELECT count(*) FROM media").fetchone()[0])
        self.assertFalse((root / M.MARKER).exists())
        self.assertEqual(json.loads((root / S.PROMOTED).read_text())["id"], t["id"])
        self.assertTrue(P.db.is_library(data))
        self.assertIsNone(M.locate(t))                                              # no longer this library's backup
        with self.assertRaises(M.Busy):
            M.sync(t, con=self.db)

    def test_vault_is_never_opened_as_the_library(self):
        import photolib.storage as S
        root = self.fresh("vault")
        t = P.mirror.add("Vault", "vault", str(root))
        P.mirror.sync(t, con=self.db)
        with self.assertRaises(S.StorageError) as e:
            S.resolve(str(root), promote_ok=True)
        self.assertNotIsInstance(e.exception, S.NeedsConfirm)
        self.assertIn("vault", str(e.exception))
        self.assertTrue((root / P.mirror.MARKER).is_file())

    def test_mirror_follows_moves_trash_and_deletes(self):
        M, o = P.mirror, P.organize
        root = self.fresh("mirror")
        t = M.add("Mirror", "mirror", str(root))
        pv = M.sync(t, dry_run=True, con=self.db)
        self.assertGreaterEqual(pv["copies"], 7)
        self.assertFalse((root / LIB).exists() and any((root / LIB).rglob("*.jpg")))     # preview copies nothing
        self.assertIsNone(M.status(t, self.db)["last_sync_at"])
        r = M.sync(t, con=self.db)
        self.assertEqual(tree(root / LIB), tree(SB / LIB))
        self.assertTrue((root / "photolib/snapshots/library.db").is_file())
        self.assertEqual(r["verified"]["ok"], r["verified"]["checked"])
        self.assertGreater(r["verified"]["checked"], 0)
        st = M.status(t, self.db)
        self.assertEqual(st["pending_changes"], 0)
        # a move is replayed as a rename (same inode on the mirror), Trash is mirrored, a deletion follows
        ino = (root / LIB / "dump/A/IMG_0002.jpg").stat().st_ino
        o.make_folder(f"{LIB}/dump", "B")
        o.move(self.db, [mid(self.db, "IMG_0002.jpg")], f"{LIB}/dump/B")
        o.trash(self.db, [mid(self.db, "IMG_0003.jpg")])
        self.assertGreater(M.status(t, self.db)["pending"]["moves"], 0)
        (SB / LIB / "dump/A/IMG_0004.jpg").unlink()
        r = M.sync(t, con=self.db)
        self.assertGreaterEqual(r["renames"], 2)
        self.assertEqual((root / LIB / "dump/B/IMG_0002.jpg").stat().st_ino, ino)
        self.assertGreaterEqual(r["deletes"], 1)
        self.assertEqual(tree(root / LIB), tree(SB / LIB))
        self.assertTrue(any("/.photolib-trash/" in "/" + k for k in tree(root / LIB)))
        self.assertTrue((root / M.MARKER).is_file())                                    # --delete spares it
        self.assertEqual(M.status(t, self.db)["pending"]["moves"], 0)
        legacy = json.loads(M.legacy_path().read_text())
        self.assertEqual(legacy["last_move_id"], M.read_state(t["id"])["last_move_id"])

    def test_background_job_and_busy(self):
        M = P.mirror
        t = M.add("Job", "mirror", str(self.fresh("job")))
        gate, real = threading.Event(), M._sync_tree

        def held(*a, **kw):                    # keep the job running until the second start() has been refused
            gate.wait(10)
            return real(*a, **kw)
        M._sync_tree = held
        try:
            M.start(t["id"], dry_run=True)
            with self.assertRaises(M.Busy):
                M.start(t["id"], dry_run=True)
        finally:
            gate.set()
            M._sync_tree = real
        for _ in range(300):
            if not M.progress_state()["running"]:
                break
            time.sleep(0.05)
        p = M.progress_state()
        self.assertFalse(p["running"])
        self.assertIsNone(p["error"])
        self.assertTrue(p["result"]["dry_run"])

    def test_cancel(self):
        M = P.mirror
        t = M.add("Cancel", "vault", str(self.fresh("cancel")))
        ev = threading.Event()
        ev.set()
        with self.assertRaises(M.Cancelled):
            M.sync(t, con=self.db, cancel_event=ev)
        self.assertEqual(M.read_state(t["id"])["last_error"], "cancelled")
        self.assertIsNone(M.status(t, self.db)["last_sync_at"])


class Vault(Base):
    def test_never_deletes_keeps_versions_skips_trash(self):
        M, o = P.mirror, P.organize
        root = self.fresh("vault")
        t = M.add("Vault", "vault", str(root))
        o.trash(self.db, [mid(self.db, "IMG_0005.jpg")])
        r = M.sync(t, con=self.db)
        self.assertGreater(r["copies"], 0)
        self.assertEqual(tree(root / LIB), tree(SB / LIB, skip_trash=True))
        self.assertFalse((root / LIB / ".photolib-trash").exists())
        snaps = list((root / "photolib/snapshots").glob("*/library.db"))
        self.assertEqual(len(snaps), 1)
        # an edited sidecar: the old one stays, the new one is kept beside it, once
        xmp = SB / LIB / "dump/A/IMG_0001.xmp"
        old = (root / LIB / "dump/A/IMG_0001.xmp").read_bytes()
        xmp.write_bytes(b'<?xpacket begin=""?><x:xmpmeta rating="5"/>')
        os.utime(xmp, (time.time() + 10, time.time() + 10))
        r = M.sync(t, con=self.db)
        self.assertEqual(r["versions"], 1)
        kept = root / LIB / f"dump/A/IMG_0001 (vault-{sha(xmp)[:8]}).xmp"
        self.assertEqual(kept.read_bytes(), xmp.read_bytes())
        self.assertEqual((root / LIB / "dump/A/IMG_0001.xmp").read_bytes(), old)
        r = M.sync(t, con=self.db)                                   # again: nothing new
        self.assertEqual((r["versions"], r["copies"]), (0, 0))
        self.assertEqual(len(list((root / LIB / "dump/A").glob("IMG_0001 (vault-*"))), 1)
        # same content, different mtime: no version
        j = SB / LIB / "dump/A/IMG_0006.jpg"
        os.utime(j, (time.time() + 20, time.time() + 20))
        self.assertEqual(M.sync(t, con=self.db)["versions"], 0)
        # a deleted original stays in the vault
        (SB / LIB / "dump/A/IMG_0006.jpg").unlink()
        M.sync(t, con=self.db)
        self.assertTrue((root / LIB / "dump/A/IMG_0006.jpg").is_file())
        self.assertTrue((root / M.MARKER).is_file())


class PurgeGuard(Base):
    def batch(self, name):
        o = P.organize
        b = o.trash(self.db, [mid(self.db, name)])["batch"]
        return b, P.purge.preview(self.db, [b])["files"]

    def newest(self, b):
        return self.db.execute("SELECT MAX(id) FROM move_log WHERE batch = ?", (b,)).fetchone()[0]

    def setUp(self):
        super().setUp()
        for i in range(1, 4):                                       # files to throw away
            jpeg(SB / LIB / f"dump/P/del_{i}_{time.monotonic_ns()}.jpg", 7 + i)
        with contextlib.redirect_stdout(io.StringIO()):
            P.scan.ingest(self.db, LIB, workers=1)
        self.names = sorted(p.name for p in (SB / LIB / "dump/P").glob("del_*.jpg"))[-3:]

    def test_no_mirror_at_all_purges(self):
        b, n = self.batch(self.names[0])
        self.assertEqual(P.purge.empty(self.db, [b], n)["deleted"], 1)

    def test_legacy_file_when_no_mirror_targets(self):
        b, n = self.batch(self.names[0])
        P.mirror._write_json(P.mirror.legacy_path(), {"last_move_id": self.newest(b) - 1})
        with self.assertRaises(P.purge.PurgeError):
            P.purge.empty(self.db, [b], n)
        P.mirror._write_json(P.mirror.legacy_path(), {"last_move_id": self.newest(b)})
        self.assertEqual(P.purge.empty(self.db, [b], n)["deleted"], 1)

    def test_lowest_mirror_watermark_counts(self):
        M = P.mirror
        b, n = self.batch(self.names[0])
        new = self.newest(b)
        fast = M.add("Fast", "mirror", str(self.fresh("fast")))
        slow = M.add("Slow", "mirror", str(self.fresh("slow")))
        M.add("Box", "vault", str(self.fresh("box")))               # vaults don't hold purges back
        with self.assertRaisesRegex(P.purge.PurgeError, "Fast, Slow"):                # never synced
            P.purge.empty(self.db, [b], n)
        M.write_state(fast["id"], {"last_move_id": new + 5})
        M.write_state(slow["id"], {"last_move_id": new - 1})
        M.update_legacy()
        self.assertEqual(json.loads(M.legacy_path().read_text())["last_move_id"], new - 1)
        with self.assertRaisesRegex(P.purge.PurgeError, "Slow"):
            P.purge.empty(self.db, [b], n)
        self.assertTrue(any((SB / P.organize.TRASH / b).rglob("*.jpg")))            # nothing deleted
        M.write_state(slow["id"], {"last_move_id": new})
        self.assertEqual(P.purge.empty(self.db, [b], n)["deleted"], 1)

    def test_import_legacy_watermark(self):
        M = P.mirror
        M._write_json(M.legacy_path(), {"last_move_id": 3})
        t = M.add("Old mirror", "mirror", str(self.fresh("legacy")), import_legacy_watermark=True, con=self.db)
        st = M.read_state(t["id"])
        self.assertEqual(st["last_move_id"], 3)
        self.assertIsInstance(st["last_media_id"], int)


class Reminders(Base):
    """P3.5: stale targets, opt-in auto sync once per attach."""
    def wait(self):
        for _ in range(300):
            if not P.mirror.progress_state()["running"]:
                return
            time.sleep(0.05)

    def test_stale_and_overdue(self):
        M = P.mirror
        t = M.add("Week", "vault", str(self.fresh("stale")))
        s = M.status(t, self.db)
        self.assertTrue(s["stale"])                                  # never synced, files waiting
        self.assertIsNone(s["days_since"])
        self.assertEqual(M.overdue(self.db), [{"id": t["id"], "name": "Week", "days": None}])
        st = M.read_state(t["id"])
        M.write_state(t["id"], {**st, "last_sync_at": time.time() - 2 * 86400,
                                "last_move_id": 10 ** 9, "last_media_id": 10 ** 9})
        self.assertFalse(M.status(t, self.db)["stale"])              # recent
        self.assertEqual(M.overdue(self.db), [])
        M.write_state(t["id"], {**st, "last_sync_at": time.time() - 9 * 86400, "last_move_id": 0, "last_media_id": 0})
        s = M.status(t, self.db)
        self.assertEqual((s["days_since"], s["stale"]), (9, True))   # a week old, with changes waiting
        self.assertEqual(M.overdue(self.db)[0]["days"], 9)

    def test_auto_sync_flag_is_off_by_default_and_saved(self):
        M = P.mirror
        t = M.add("Auto", "vault", str(self.fresh("flag")))
        self.assertNotIn("auto_sync", t)
        self.assertTrue(M.edit(t["id"], auto_sync=True)["auto_sync"])
        self.assertTrue(json.loads((SB / "photolib/config.json").read_text())["targets"][0]["auto_sync"])
        self.assertNotIn("auto_sync", M.edit(t["id"], auto_sync=False))
        with self.assertRaises(M.MirrorError):
            M.edit(t["id"], auto_sync="yes")
        with self.assertRaises(P.config.ConfigError):
            P.config.read_dict({**CONFIG, "targets": [{"id": "a", "name": "A", "kind": "vault", "path": "/x", "auto_sync": 1}]})

    def test_auto_tick_syncs_once_per_attach(self):
        M = P.mirror
        M._seen_attached.clear()
        p = self.fresh("tick")
        off = M.add("Manual", "vault", str(self.fresh("manual")))
        t = M.add("Plugged", "vault", str(p))
        self.assertIsNone(M.auto_tick(P.db.connect))                 # auto_sync off everywhere: nothing runs
        self.assertIsNone(M.read_state(t["id"]).get("last_sync_at"))
        M.edit(t["id"], auto_sync=True)
        self.assertIsNone(M.auto_tick(P.db.connect))                 # already attached when turned on: waits for a re-plug
        M._seen_attached.discard(t["id"])                            # as after unplugging
        self.assertEqual(M.auto_tick(P.db.connect), t["id"])
        self.wait()
        self.assertTrue(M.progress_state()["auto"])
        self.assertIsNone(M.progress_state()["error"])
        self.assertIsNotNone(M.read_state(t["id"]).get("last_sync_at"))
        self.assertTrue((p / LIB).is_dir())
        self.assertIsNone(M.auto_tick(P.db.connect))                 # still attached: not again
        self.assertIsNone(M.read_state(off["id"]).get("last_sync_at"))
        marker = (p / M.MARKER).read_text()
        (p / M.MARKER).unlink()                                      # unplugged (or the marker isn't ours)
        self.assertIsNone(M.auto_tick(P.db.connect))
        self.assertNotIn(t["id"], M._seen_attached)
        (p / M.MARKER).write_text(marker)                            # plugged in again, nothing new to copy
        self.assertIsNone(M.auto_tick(P.db.connect))
        self.assertIn(t["id"], M._seen_attached)


class Endpoints(Base):
    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=10) as r:
            return json.load(r)

    def post(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method="POST", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_desktop(self):
        p = self.fresh("http")
        code, r = self.post("/api/vaults/add", {"name": "Web", "kind": "vault", "path": str(p)})
        self.assertEqual(code, 200, r)
        d = self.get("/api/vaults")
        self.assertEqual([t["name"] for t in d["targets"]], ["Web"])
        self.assertTrue(d["targets"][0]["status"]["attached"])
        self.assertEqual(self.post("/api/vaults/add", {"name": "Bad", "kind": "vault", "path": str(SB / LIB)})[0], 400)
        self.assertEqual(self.post("/api/vaults/sync", {"id": "nope"})[0], 404)
        b = self.get("/api/vaults/browse?path=" + urllib.request.quote(str(OUT / "does-not-exist")))
        self.assertTrue(b["error"])
        self.assertTrue(any(x["path"] == str(p) for x in self.get("/api/vaults/browse?path=" + urllib.request.quote(str(OUT)))["dirs"]))
        shutil.rmtree(p)                                             # unplugged
        self.assertEqual(self.post("/api/vaults/sync", {"id": r["target"]["id"]})[0], 409)
        self.assertEqual(self.post("/api/vaults/remove", {"id": r["target"]["id"]})[0], 200)

    def test_never_from_a_phone(self):
        s = P.server
        for path in ("/api/vaults", "/api/vaults/browse", "/api/vaults/progress"):
            self.assertIsNone(s.PHONE_GET.match(path))
            self.assertIsNone(s.PHONE_GET_ADMIN.match(path))
        for path in ("/api/vaults/add", "/api/vaults/edit", "/api/vaults/remove", "/api/vaults/sync", "/api/vaults/cancel"):
            self.assertNotIn(path, s.PHONE_POST_ADMIN)
            self.assertNotIn(path, s.PHONE_POST_GUEST)


if __name__ == "__main__":
    unittest.main()
