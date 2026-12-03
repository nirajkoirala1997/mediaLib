"""Empty trash, tested on a throwaway sandbox volume, never the real library.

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


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-sandbox-"))
    legacy_config.write(SB / "photolib")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    a = SB / "Photos/camera_dump/A"
    jpeg(a / "IMG_0001.jpg", 1)
    (a / "IMG_0001.xmp").write_bytes(b'<?xpacket begin=""?><x:xmpmeta/>')
    for i in range(2, 6):
        jpeg(a / f"IMG_000{i}.jpg", i)
    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.db, photolib.organize, photolib.purge, photolib.scan
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME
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


def mid(db, name):
    return db.execute("SELECT id FROM media WHERE rel_path LIKE ?", (f"%/{name}",)).fetchone()[0]


class Purge(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()

    def tearDown(self):
        self.db.close()

    def files(self, batch):
        base = SB / P.organize.TRASH / batch
        return sorted(to_rel(p, base) for p in base.rglob("*") if p.is_file()) if base.exists() else []

    def test_only_listed_batch_goes_and_is_journaled(self):
        o, pg = P.organize, P.purge
        a = o.trash(self.db, [mid(self.db, "IMG_0001.jpg")])["batch"]           # + its .xmp
        b = o.trash(self.db, [mid(self.db, "IMG_0002.jpg")])["batch"]
        want = hashlib.sha256((SB / o.TRASH / a / "camera_dump/A/IMG_0001.jpg").read_bytes()).hexdigest()
        pv = pg.preview(self.db, [a])
        self.assertEqual((pv["files"], pv["companions"]), (1, 1))
        self.assertFalse((P.db.ROOT / "mirror_state.json").exists())            # no backup mirror needed
        seen = []
        r = pg.empty(self.db, [a], 1, progress=lambda *x: seen.append(x))
        self.assertEqual(seen[0], (0, 2, 0))
        self.assertEqual(seen[-1][:2], (2, 2))
        self.assertEqual(seen[-1][2], r["bytes"])
        self.assertEqual([x[0] for x in seen], sorted(x[0] for x in seen))
        self.assertEqual((r["deleted"], r["failed"], r["missing"]), (1, [], 0))
        self.assertEqual(self.files(a), [])
        self.assertFalse((SB / o.TRASH / a).exists())                          # emptied folders pruned
        self.assertEqual(self.files(b), ["camera_dump/A/IMG_0002.jpg"])   # the other batch untouched
        j = self.db.execute("SELECT path, sha256, state FROM trash_purge WHERE batch=? ORDER BY id", (a,)).fetchall()
        self.assertEqual([r["state"] for r in j], ["done", "done"])
        self.assertEqual(j[0]["sha256"], want)
        self.assertEqual(self.db.execute("SELECT state FROM trash WHERE batch=?", (a,)).fetchone()[0], "emptied")
        self.assertNotIn(a, [x["batch"] for x in o.trash_list(self.db)["batches"]])
        self.assertIsNone(self.db.execute("SELECT content_hash FROM media WHERE id=?",
                                          (mid(self.db, "IMG_0001.jpg"),)).fetchone()[0])
        with self.assertRaises(o.MoveError):
            o.undo(self.db, a)                                                 # nothing left to restore
        o.undo(self.db, b)

    def test_refusals_delete_nothing(self):
        o, pg = P.organize, P.purge
        c = o.trash(self.db, [mid(self.db, "IMG_0003.jpg")])["batch"]
        d = o.trash(self.db, [mid(self.db, "IMG_0004.jpg")])["batch"]
        for n in (0, 1, 3, "2", True, None):
            with self.assertRaisesRegex(pg.PurgeError, "count"):
                pg.empty(self.db, [c, d], n)                                   # wrong count
        for bad in ([], "x", ["nope"], [c, "../.."], None):
            with self.assertRaises(pg.PurgeError):
                pg.empty(self.db, bad, 1)
        # A journaled path outside the Trash (tampered move_log) is refused before anything is deleted.
        self.db.execute("UPDATE move_log SET dst=? WHERE batch=? AND media_id IS NOT NULL",
                        (f"{o.TRASH}/{d}/../../camera_dump/A/IMG_0005.jpg", d))
        self.db.commit()
        with self.assertRaisesRegex(pg.PurgeError, "outside"):
            pg.empty(self.db, [c, d], 2)
        self.assertTrue((SB / "Photos/camera_dump/A/IMG_0005.jpg").exists())
        self.assertEqual(self.files(c), ["camera_dump/A/IMG_0003.jpg"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM trash_purge WHERE batch IN (?,?)", (c, d)).fetchone()[0], 0)
        # A symlink in the Trash pointing out of it is refused too.
        self.db.execute("UPDATE move_log SET dst=? WHERE batch=? AND media_id IS NOT NULL",
                        (f"{o.TRASH}/{d}/camera_dump/A/IMG_0004.jpg", d))
        self.db.commit()
        real = SB / o.TRASH / d / "camera_dump/A/IMG_0004.jpg"
        moved = real.with_name("held.jpg")
        real.rename(moved)
        real.symlink_to(SB / "Photos/camera_dump/A/IMG_0005.jpg")
        with self.assertRaisesRegex(pg.PurgeError, "outside"):
            pg.empty(self.db, [d], 1)
        self.assertTrue((SB / "Photos/camera_dump/A/IMG_0005.jpg").exists())
        real.unlink()
        moved.rename(real)
        o.undo(self.db, c)
        o.undo(self.db, d)


if __name__ == "__main__":
    unittest.main()
