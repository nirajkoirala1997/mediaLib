"""photolib.auto: a library organised with no review (setup, then Inbox). Throwaway sandbox volume, never the real one.

Someone else's library ("Pics", dump "camera dump", own folder "Holidays", "auto_organise": true):
the first run empties the dump into organised/ (one trip folder, small days into a month folder), the copy that is
also in Holidays goes to the Trash, Holidays is untouched and no byte is lost. Then a photo copied into Inbox is
organised by the import, and with auto_organise off it waits for review instead.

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
from pathlib import Path


def _rel(path, base):
    """As the database stores it: '/' separators on every OS."""
    return os.path.relpath(path, base).replace(os.sep, "/")

REAL_APP = Path(__file__).resolve().parents[1]
CONFIG = {"lib_dir": "Pics", "sources": ["camera dump"], "handmade": ["Holidays"], "inbox_dir": "Inbox",
          "auto_organise": True}
SB = P = _saved = None
HAVE_GEO = False                                        # GeoNames downloaded next to app/ (setup's "geo")
DAY = 86_400_000
T0 = 1714550400000                                     # 2024-05-01
HOME, GOA = (28.61, 77.21), (15.49, 73.83)             # Delhi, Goa


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def jpeg(path, seed, when=None):
    """A camera photo as the scanner sees one: camera make/model, a normal size, colourful (not paper)."""
    import random
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(seed)
    im = Image.frombytes("RGB", (40, 30), bytes(rnd.randrange(256) for _ in range(40 * 30 * 3))).resize((800, 600))
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "TestCam", "Model 1"      # Make, Model
    if when:
        exif.get_ifd(0x8769)[0x9003] = when                # DateTimeOriginal
    im.save(path, "JPEG", exif=exif)


def files(include_trash=False):
    out = {}
    for d, dirs, fs in os.walk(SB / "Pics"):
        if not include_trash:
            dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in fs:
            if f != ".DS_Store":
                out[_rel(os.path.join(d, f), SB / "Pics")] = sha(os.path.join(d, f))
    return out


# (file in the dump, day offset from T0, position)
DUMP = [("DCIM/home_a.jpg", 0, HOME), ("DCIM/home_b.jpg", 0, HOME)]
DUMP += [(f"DCIM/goa_{d}_{k}.jpg", d, GOA) for d in (10, 11, 12) for k in range(2)]
DUMP += [("DCIM/later.jpg", 20, HOME), ("DCIM/shared.jpg", 25, HOME)]
HOME_DAYS = [30 + k * 30 for k in range(8)]           # many months at home: makes Delhi the home base


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-auto-"))
    (SB / "photolib").mkdir()
    (SB / "photolib/config.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    global HAVE_GEO
    for geo in (REAL_APP.parent / "geo", REAL_APP.parent.parent / "geo"):
        if (geo / "countryInfo.txt").is_file():
            os.symlink(geo, SB / "photolib/geo")
            HAVE_GEO = True
            break
    lib = SB / "Pics"
    for k, (rel, _, _) in enumerate(DUMP):
        jpeg(lib / "camera dump" / rel, k + 1)
    for k, d in enumerate(HOME_DAYS):
        jpeg(lib / f"Holidays/home/h{k}.jpg", 50 + k)
    shutil.copy2(lib / "camera dump/DCIM/shared.jpg", lib / "Holidays/shared copy.jpg")   # also kept by hand
    (lib / "Inbox").mkdir()

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.auto, photolib.config, photolib.db, photolib.scan, photolib.upload, photolib.regroup, photolib.approve
    assert photolib.db.VOLUME in (SB, SB.resolve()), photolib.db.VOLUME            # never the real library
    P = photolib
    db = P.db.connect()
    with contextlib.redirect_stdout(io.StringIO()):
        P.scan.ingest(db, "Pics", workers=1)
        P.scan.derive(db, workers=0)
    with db:
        for k, (rel, day, pos) in enumerate(DUMP):
            db.execute("UPDATE media SET taken_ms=?, lat=?, lon=? WHERE rel_path=?",
                       (T0 + day * DAY + 3_600_000 + k * 60_000, *pos, f"Pics/camera dump/{rel}"))
        for k, d in enumerate(HOME_DAYS):
            db.execute("UPDATE media SET taken_ms=?, lat=?, lon=? WHERE rel_path=?",
                       (T0 + d * DAY + 3_600_000, *HOME, f"Pics/Holidays/home/h{k}.jpg"))
        db.execute("UPDATE media SET taken_ms=?, lat=?, lon=? WHERE rel_path='Pics/Holidays/shared copy.jpg'",
                   (T0 + 25 * DAY, *HOME))
    db.close()


def tearDownModule():
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    if _saved:
        sys.modules.update(_saved[0])
        sys.path[:] = _saved[1]
    shutil.rmtree(SB, ignore_errors=True)


class Auto(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()

    def tearDown(self):
        self.db.close()

    def test_1_config(self):
        self.assertTrue(P.config.AUTO)
        self.assertEqual(P.config.current()["auto_organise"], True)
        with self.assertRaises(P.config.ConfigError):
            P.config.read_dict({"auto_organise": "yes"})

    def test_2_first_run_organises_the_dump(self):
        before = files(include_trash=True)
        hand = {k: v for k, v in before.items() if k.startswith("Holidays/")}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            r = P.auto.run(self.db, index=False, progress=None)
        self.assertTrue(r["approve"] and not r.get("failed"), r)
        after = files(include_trash=True)
        self.assertEqual(sorted(before.values()), sorted(after.values()))              # same bytes, none lost
        self.assertEqual({k: v for k, v in after.items() if k.startswith("Holidays/")}, hand)  # own folder untouched
        self.assertFalse((SB / "Pics/camera dump").exists())                            # dump emptied and removed
        self.assertTrue((SB / "Pics/Inbox").is_dir())                                   # Inbox stays
        live = files()
        org = sorted({k.rsplit("/", 1)[0] for k in live if k.startswith("organised/")})
        if HAVE_GEO:                                    # trips are named and told apart by place (GeoNames)
            trip = [d for d in org if d.endswith(" trip") or "Goa" in d]
            self.assertEqual(len(trip), 1, org)                                         # Goa days: one trip folder
            self.assertEqual(sum(1 for k in live if k.startswith(trip[0] + "/")), 6, live)
        self.assertIn("organised/2024/2024-05 May", org)                                # small home days: month folder
        self.assertFalse(any(k.endswith("shared.jpg") for k in live), live)             # spare copy -> Trash
        self.assertTrue(r["trash"] and r["trash"]["files"] == 1, r)
        self.assertTrue(r["regroup"], r)
        self.assertEqual(P.auto._open_ids(self.db), [])                                 # nothing left to review

    def test_3_inbox_copy_is_organised(self):
        jpeg(SB / "Pics/Inbox/new.jpg", 99, "2024:05:03 10:00:00")
        with contextlib.redirect_stdout(io.StringIO()):
            r = P.upload.import_inbox(self.db, workers=0)
        self.assertEqual((r["new"], r["organised"]), (1, 1), r)
        live = files()
        self.assertFalse(any(k.startswith("Inbox/") for k in live), live)
        self.assertTrue((SB / "Pics/Inbox").is_dir())
        self.assertIn("organised/2024/2024-05 May/new.jpg", live)

    def test_4_auto_off_waits_for_review(self):
        P.config.AUTO = False
        try:
            jpeg(SB / "Pics/Inbox/later.jpg", 77, "2024:05:04 10:00:00")
            with contextlib.redirect_stdout(io.StringIO()):
                r = P.upload.import_inbox(self.db, workers=0)
            self.assertEqual(r["new"], 1)
            self.assertNotIn("organised", r)
            self.assertIn("Inbox/later.jpg", files())                                    # still there, proposed
            self.assertTrue(P.auto._open_ids(self.db))
        finally:
            P.config.AUTO = True

    def test_5_flatten(self):
        with self.db:
            now = 1
            t = self.db.execute("INSERT INTO proposal(key, kind, path, status, created) VALUES "
                                "('trip:x', 'trip', '2030/2030-01 Test trip', 'proposed', ?)", (now,)).lastrowid
            for day in ("2030-01-01 Test", "2030-01-02 Test"):
                self.db.execute("INSERT INTO proposal(key, parent_id, kind, path, status, created) VALUES (?,?, 'event', ?, "
                                "'proposed', ?)", (f"event:{day}", t, f"2030/2030-01 Test trip/{day}", now))
            self.db.execute("INSERT INTO proposal(key, kind, path, status, created) VALUES "
                            "('event:other', 'event', '2030/2030-01-02 Test', 'proposed', ?)", (now,))
        self.assertEqual(P.auto.flatten(self.db), 2)
        paths = sorted(r[0] for r in self.db.execute("SELECT path FROM proposal WHERE path LIKE '2030/%'"))
        self.assertEqual(paths, ["2030/2030-01-01 Test", "2030/2030-01-02 Test", "2030/2030-01-02 Test 2"])
        self.assertIsNone(self.db.execute("SELECT 1 FROM proposal WHERE key = 'trip:x'").fetchone())
        with self.db:
            self.db.execute("DELETE FROM proposal WHERE path LIKE '2030/%'")


if __name__ == "__main__":
    unittest.main()
