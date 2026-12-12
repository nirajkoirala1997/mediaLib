"""Inbox and uploads, on a throwaway sandbox volume laid out like the SSD (never the real library).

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
import tracemalloc
import unittest

import legacy_config
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

REAL_APP = Path(__file__).resolve().parents[1]
VENDOR = REAL_APP.parent / "vendor"
PORT = 20765 + os.getpid() % 1000
SB = None
P = None
_saved = None


def jpeg_bytes(seed):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (seed * 40 % 256, seed * 90 % 256, seed * 10 % 256)).save(b, "JPEG")
    return b.getvalue()


def setUpModule():
    global SB, P, _saved
    os.environ.pop("PHOTOLIB_DATA", None)
    SB = Path(tempfile.mkdtemp(prefix="photolib-upload-"))
    legacy_config.write(SB / "photolib")       # the dumps / hand-made folders these tests use
    shutil.copytree(REAL_APP / "photolib", SB / "photolib/app/photolib", ignore=shutil.ignore_patterns("__pycache__"))
    lib = SB / "Photos"
    (lib / "camera_dump/A").mkdir(parents=True)
    (lib / "camera_dump/A/IMG_0001.jpg").write_bytes(jpeg_bytes(1))
    (lib / "Travel/Goa").mkdir(parents=True)
    (lib / "Travel/Goa/IMG_0100.jpg").write_bytes(jpeg_bytes(2))

    _saved = ({m: v for m, v in sys.modules.items() if m == "photolib" or m.startswith("photolib.")}, list(sys.path))
    for m in [m for m in sys.modules if m == "photolib" or m.startswith("photolib.")]:
        del sys.modules[m]
    sys.path.insert(0, str(SB / "photolib/app"))
    import photolib.cleanup, photolib.db, photolib.organize, photolib.scan, photolib.upload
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


class Zeros:
    """A long body that never sits in memory: a video header, then zeros, handed out on request."""
    def __init__(self, n):
        self.left, self.head = n, b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"

    def read(self, k):
        k = min(k, self.left)
        out = self.head[:k] + bytes(k - len(self.head[:k]))
        self.head = self.head[k:]
        self.left -= k
        return out


def no_parts():
    return [p for p in (SB / "Photos").rglob("*.part")]


class Upload(unittest.TestCase):
    def setUp(self):
        self.db = P.db.connect()
        self.made = []

    def tearDown(self):
        for rel in self.made:
            (SB / rel).unlink(missing_ok=True)
            with self.db:
                for t in ("proposal_item", "date_proposal"):
                    self.db.execute(f"DELETE FROM {t} WHERE media_id IN (SELECT id FROM media WHERE rel_path = ?)", (rel,))
                self.db.execute("UPDATE media SET live_pair_id = NULL WHERE live_pair_id IN "
                                "(SELECT id FROM media WHERE rel_path = ?)", (rel,))
                self.db.execute("DELETE FROM media WHERE rel_path = ?", (rel,))
        self.assertEqual(no_parts(), [])
        self.db.close()

    def up(self, data, name, **kw):
        r = P.upload.receive(self.db, io.BytesIO(data), len(data), name=name, **kw)
        if r["status"] == "uploaded":
            self.made.append(r["path"])
        return r

    def test_new_file_lands_in_inbox_with_its_mtime(self):
        data = jpeg_bytes(10)
        r = self.up(data, "IMG_2001.jpg", mtime_ms=1700000000123)
        self.assertEqual((r["status"], r["path"], r["renamed"]), ("uploaded", "Photos/Inbox/IMG_2001.jpg", False))
        f = SB / r["path"]
        self.assertEqual(f.read_bytes(), data)
        self.assertEqual(f.stat().st_mtime_ns // 1_000_000, 1700000000123)
        row = self.db.execute("SELECT * FROM media WHERE id = ?", (r["id"],)).fetchone()
        self.assertEqual((row["rel_path"], row["kind"], row["format"], row["content_hash"]),
                         (r["path"], "image", "jpeg", hashlib.sha256(data).hexdigest()))

    def test_takeout_date_and_place_are_a_fallback_for_exif(self):
        """A Google Takeout .json's date and place (sent as taken/lat/lon) fill in what the file's EXIF lacks."""
        r = self.up(jpeg_bytes(12), "Screenshot.jpg", taken_ms=1500000000000, lat=27.7, lon=85.3)
        row = self.db.execute("SELECT taken_ms, lat, lon FROM media WHERE id = ?", (r["id"],)).fetchone()
        self.assertEqual(tuple(row), (1500000000000, 27.7, 85.3))
        with contextlib.redirect_stdout(io.StringIO()):
            P.upload.process(self.db, [r["id"]], regroup=False)            # no EXIF date: ours stays
        row = self.db.execute("SELECT taken_ms, lat, lon, thumb_ok FROM media WHERE id = ?", (r["id"],)).fetchone()
        self.assertEqual(tuple(row), (1500000000000, 27.7, 85.3, 1))
        r = self.up(jpeg_bytes(13), "nowhere.jpg", taken_ms=1500000000000, lat=0.0, lon=0.0)   # Takeout's "no position"
        row = self.db.execute("SELECT lat, lon FROM media WHERE id = ?", (r["id"],)).fetchone()
        self.assertEqual(tuple(row), (None, None))
        dup = self.up(jpeg_bytes(12), "again.jpg", taken_ms=1600000000000)                    # a duplicate's row is kept
        self.assertEqual(dup["status"], "duplicate")
        self.assertEqual(self.db.execute("SELECT taken_ms FROM media WHERE id = ?", (dup["id"],)).fetchone()[0],
                         1500000000000)
        for kw in ({"taken_ms": -1}, {"lat": 91.0, "lon": 0.0}, {"lat": 10.0}, {"lat": float("nan"), "lon": 1.0}):
            with self.assertRaises(P.upload.UploadError, msg=kw):
                self.up(jpeg_bytes(14), "bad.jpg", **kw)

    def test_duplicates_are_not_added(self):
        r = self.up((SB / "Photos/camera_dump/A/IMG_0001.jpg").read_bytes(), "copy.jpg")
        self.assertEqual((r["status"], r["existing_path"], r["in_trash"]),
                         ("duplicate", "Photos/camera_dump/A/IMG_0001.jpg", False))
        self.assertFalse((SB / "Photos/Inbox/copy.jpg").exists())
        first = self.up(jpeg_bytes(11), "a.jpg")
        again = self.up(jpeg_bytes(11), "b.jpg")
        self.assertEqual((again["status"], again["id"]), ("duplicate", first["id"]))

    def test_duplicate_in_trash(self):
        o = P.organize
        mid = self.db.execute("SELECT id FROM media WHERE rel_path LIKE '%Goa/IMG_0100.jpg'").fetchone()[0]
        t = o.trash(self.db, [mid], confirm=["Travel"])
        try:
            r = self.up((SB / o.TRASH / t["batch"] / "Travel/Goa/IMG_0100.jpg").read_bytes(), "x.jpg")
            self.assertEqual((r["status"], r["in_trash"], r["trash_batch"]), ("duplicate", True, t["batch"]))
        finally:
            o.undo(self.db, t["batch"])

    def test_name_clash_gets_a_suffix_never_overwrites(self):
        a = self.up(jpeg_bytes(20), "IMG_3000.jpg")
        b = self.up(jpeg_bytes(21), "IMG_3000.jpg")
        self.assertEqual((b["path"], b["renamed"]), ("Photos/Inbox/IMG_3000 (1).jpg", True))
        self.assertEqual((SB / a["path"]).read_bytes(), jpeg_bytes(20))
        probe = SB / "Photos/Inbox/CaseProbe"
        probe.write_bytes(b"")
        case_insensitive = (SB / "Photos/Inbox/caseprobe").exists()
        probe.unlink()
        if case_insensitive:                                               # like the SSD's APFS: both names are taken
            c = self.up(jpeg_bytes(22), "img_3000.JPG")
            self.assertEqual(c["path"], "Photos/Inbox/img_3000 (2).JPG")

    def test_refused_destinations(self):
        U = P.upload
        for dest in ("../x", "Photos/.photolib-trash", "/etc", "Photos/../photolib",
                     "Photos/Nope", "photolib", "Photos/Inbox/../../x"):
            with self.assertRaises(U.UploadError, msg=dest):
                self.up(jpeg_bytes(30), "a.jpg", dest=dest)
        with self.assertRaises(P.organize.NeedsConfirm):
            self.up(jpeg_bytes(30), "a.jpg", dest="Photos/Travel/Goa")
        r = self.up(jpeg_bytes(30), "a.jpg", dest="Photos/Travel/Goa", confirm=["Travel"])
        self.assertEqual(r["path"], "Photos/Travel/Goa/a.jpg")
        r = self.up(jpeg_bytes(31), "b.jpg", dest="Photos/camera_dump/A")
        self.assertEqual(r["status"], "uploaded")

    def test_refused_names_and_types(self):
        U = P.upload
        n = lambda: self.db.execute("SELECT count(*) FROM media WHERE rel_path LIKE '%Inbox/%'").fetchone()[0]
        before = n()
        for name, data, code in (("notes.txt", b"hello", 415), ("fake.jpg", b"just some text, not a jpeg", 415),
                                 (".hidden.jpg", jpeg_bytes(40), 400), ("a/b.jpg", jpeg_bytes(40), 400),
                                 ("", jpeg_bytes(40), 400), ("bad.xmp", b"\x00\x01binary", 415),
                                 ("noext", jpeg_bytes(40), 415)):
            with self.assertRaises(U.UploadError, msg=name) as cm:
                self.up(data, name)
            self.assertEqual(cm.exception.code, code, name)
        self.assertEqual(n(), before)

    def test_sidecars_are_kept_but_not_media(self):
        x = self.up(b'<?xpacket begin=""?><x:xmpmeta/>', "IMG_5.xmp")
        a = self.up(b'<?xml version="1.0"?><plist/>', "IMG_5.aae")
        self.assertEqual((x["status"], x["id"], x["sidecar"]), ("uploaded", None, True))
        self.assertEqual(x["kind"], "sidecar")
        self.assertTrue((SB / a["path"]).exists())

    def test_kind_is_reported(self):
        r = self.up(jpeg_bytes(91), "IMG_9100.heic")      # a name the browser gives no type: the bytes decide
        self.assertEqual((r["kind"], r["sidecar"]), ("image", False))
        d = P.upload.receive(self.db, io.BytesIO(jpeg_bytes(91)), len(jpeg_bytes(91)), name="again.jpg")
        self.assertEqual((d["status"], d["kind"]), ("duplicate", "image"))

    def test_process_reports_each_stage(self):
        r = self.up(jpeg_bytes(92), "IMG_9200.jpg")
        seen = []
        fake = {"search_index": 3, "face_index": 2}

        def fake_index(db, progress, step=None):          # stands in for CLIP and faces (no models in the sandbox)
            for st, n in fake.items():
                for k in range(n + 1):
                    step(st, k, n)
            return {}
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(P.upload.config, "AUTO", True):
            import photolib.auto
            def fake_run(db, progress=None, step=None, **kw):   # the real one would move the sandbox's dumps around
                fake_index(db, progress, step)
                return {"grouped": {"events": 1}, "moved": 1}
            with mock.patch.object(photolib.auto, "run", fake_run):
                out = P.upload.process(self.db, [r["id"]], step=lambda *a: seen.append(a))
        stages = [a[0] for a in seen]
        self.assertEqual(sorted(set(stages), key=stages.index), ["optimise", "search_index", "face_index"])
        self.assertIn(("optimise", 1, 1), seen)
        self.assertIn(("face_index", 2, 2), seen)
        self.assertEqual((out["events"], out["organised"], out["live"]), (1, 1, 0))
        self.made += [row[0] for row in self.db.execute("SELECT rel_path FROM media WHERE id = ?", (r["id"],))]

    def test_importer_state_moves_through_the_stages(self):
        snaps = []

        def fake_process(db, ids, step=None, **kw):
            step("optimise", 1, 2)
            snaps.append(dict(imp.state))
            return {"rendered": len(ids), "live": 0}

        def fake_finish(db, step=None, stop=None):
            for st in ("organise", "search_index", "face_index"):
                step(st, 1, 2)
                snaps.append(dict(imp.state))
            return {"events": 1, "organised": 2}
        with mock.patch.object(P.upload, "process", fake_process), mock.patch.object(P.upload, "finish", fake_finish), \
                mock.patch.object(P.upload.config, "AUTO", True), \
                mock.patch("photolib.auto.index_stages", lambda: ["search_index", "face_index"]):
            imp = P.upload.Importer(P.db.connect, settle=0.05)
            self.assertEqual((imp.state["stage"], imp.state["running"], imp.state["total"]), ("idle", False, 0))
            imp.add(10**9); imp.add(10**9 + 1); imp.add(10**9 + 1)       # ids with no row: nothing left unrendered
            self.assertEqual(imp.state["total"], 2)
            self.wait_batches(imp, 2)
        self.assertEqual([s["stage"] for s in snaps], ["optimise", "organise", "search_index", "face_index"])
        self.assertTrue(all(s["running"] and (s["stage_done"], s["stage_total"]) == (1, 2) for s in snaps))
        self.assertEqual(snaps[0]["stages"], ["optimise", "organise", "search_index", "face_index"])
        self.assertTrue(snaps[1]["finishing"])
        st = imp.state
        self.assertEqual((st["stage"], st["running"], st["done"], st["pending"], st["error"]), ("idle", False, 2, 0, None))
        self.assertEqual((st["settled"], st["finished"], st["dirty"]), (2, 2, 0))
        self.assertEqual(st["last"]["organised"], 2)
        imp.stop(timeout=2)

    def wait_batches(self, imp, n, idle=True):
        for _ in range(400):
            if imp.state["batches"] >= n and (not idle or not (imp.state["running"] or imp.state["pending"]
                                                               or imp.state["dirty"])):
                return
            time.sleep(0.05)
        self.fail(f"importer stuck: {imp.state}")

    def test_importer_multi_batch_renders_every_id(self):
        rs = [self.up(jpeg_bytes(100 + k), f"IMG_11{k:02d}.jpg") for k in range(4)]
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(P.upload.config, "AUTO", False):
            imp = P.upload.Importer(P.db.connect, settle=0.05)
            imp.add(rs[0]["id"]); imp.add(rs[1]["id"])
            self.wait_batches(imp, 1)
            imp.add(rs[2]["id"]); imp.add(rs[3]["id"])
            self.wait_batches(imp, 2)
        st = imp.state
        self.assertGreaterEqual(st["batches"], 2)
        self.assertEqual((st["total"], st["done"], st["settled"], st["pending"], st["error"]), (4, 4, 4, 0, None))
        q = ",".join("?" * 4)
        rows = self.db.execute(f"SELECT thumb_ok, prev_ok FROM media WHERE id IN ({q})", [r["id"] for r in rs]).fetchall()
        self.assertEqual([tuple(r) for r in rows], [(1, 1)] * 4)

    def test_importer_error_is_not_success(self):
        r = self.up(jpeg_bytes(105), "IMG_1200.jpg")

        def boom(db, ids, step=None, **kw):
            raise P.organize.MoveError("disk went away")
        with mock.patch.object(P.upload, "process", boom):
            imp = P.upload.Importer(P.db.connect, settle=0.05)
            imp.add(r["id"])
            self.wait_batches(imp, 1)
        st = imp.state
        self.assertEqual((st["done"], st["failed"], st["settled"]), (0, 1, 1))
        self.assertIn("disk went away", st["error"])

    def test_importer_retries_a_locked_database(self):
        import sqlite3
        calls = []

        def flaky(db, ids, step=None, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            return {"rendered": len(ids), "live": 0}
        with mock.patch.object(P.upload, "process", flaky):
            imp = P.upload.Importer(P.db.connect, settle=0.05)
            imp.add(10**9)
            self.wait_batches(imp, 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual((imp.state["done"], imp.state["error"]), (1, None))

    def test_importer_derives_promptly_while_uploads_keep_arriving(self):
        derived, finished = [], []

        def fake_process(db, ids, step=None, **kw):
            derived.append((time.time(), len(ids)))
            return {"rendered": len(ids), "live": 0}

        def fake_finish(db, step=None, stop=None):
            finished.append(time.time())
            return {"events": 0}
        with mock.patch.object(P.upload, "process", fake_process), mock.patch.object(P.upload, "finish", fake_finish):
            imp = P.upload.Importer(P.db.connect, settle=30, max_wait=0.3, batch=5)
            t0 = time.time()
            imp.begin()                                  # a long upload run: touch() on every file, never quiet
            for k in range(30):
                imp.touch()
                imp.add(10**9 + 100 + k)
                time.sleep(0.05)
            arriving = time.time()
            self.assertTrue(derived, "no derive batch while uploads were still arriving (touch() starvation)")
            self.assertLess(derived[0][0] - t0, 1.0)
            self.assertGreaterEqual(len(derived), 3)    # incremental batches, not one at the end
            self.assertEqual(finished, [])               # whole-library work waits for the uploads
            imp.settle = 0.05
            imp.end()
            self.wait_batches(imp, len(derived) + 1)
            imp.stop(timeout=2)
        self.assertEqual(sum(n for _, n in derived), 30)
        self.assertEqual(len(finished), 1)               # organised and indexed once, not per batch
        self.assertGreaterEqual(finished[0], arriving)
        self.assertEqual((imp.state["settled"], imp.state["finished"]), (30, 30))

    def test_importer_stop_is_prompt(self):
        started = []

        def slow(db, ids, step=None, stop=None, **kw):
            started.append(1)
            while not stop():
                time.sleep(0.01)
            return {"rendered": 0, "live": 0}
        with mock.patch.object(P.upload, "process", slow):
            imp = P.upload.Importer(P.db.connect, settle=0.01)
            imp.add(10**9 + 7)
            for _ in range(200):
                if started:
                    break
                time.sleep(0.01)
            t0 = time.time()
            imp.stop(timeout=5)
        self.assertLess(time.time() - t0, 2)
        self.assertFalse(imp.thread.is_alive())

    def test_stop_cancels_pool_derive(self):
        rs = [self.up(jpeg_bytes(140 + k), f"IMG_14{k:02d}.jpg") for k in range(16)]
        only = {r["path"] for r in rs}
        flag = []
        t0 = time.time()
        with contextlib.redirect_stdout(io.StringIO()):
            out = P.scan.derive(self.db, only=only, workers=2, stop=lambda: bool(flag),
                                step=lambda d, t: d >= 1 and flag.append(1))
        self.assertLess(time.time() - t0, 30)
        self.assertTrue(out.get("stopped"))
        self.assertLess(out["total"], 16)
        self.assertEqual(P.scan._POOLS, set())
        with contextlib.redirect_stdout(io.StringIO()):    # the rest is picked up by the next run
            P.scan.derive(self.db, only=only, workers=2)
        rows = self.db.execute(f"SELECT thumb_ok FROM media WHERE id IN ({','.join('?' * 16)})",
                               [r["id"] for r in rs]).fetchall()
        self.assertEqual([r[0] for r in rows], [1] * 16)

    def test_process_with_worker_processes(self):
        rs = [self.up(jpeg_bytes(115 + k), f"IMG_13{k:02d}.jpg") for k in range(5)]
        self.assertGreaterEqual(P.upload._workers(5), 1)
        self.assertEqual(P.upload._workers(1), 0)
        seen = []
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(P.upload, "_workers", lambda n: 2), \
                mock.patch.object(P.upload.config, "AUTO", False):
            P.upload.process(self.db, [r["id"] for r in rs], regroup=False, step=lambda *a: seen.append(a))
        rows = self.db.execute(f"SELECT thumb_ok, prev_ok FROM media WHERE id IN ({','.join('?' * 5)})",
                               [r["id"] for r in rs]).fetchall()
        self.assertEqual([tuple(r) for r in rows], [(1, 1)] * 5)
        self.assertIn(("optimise", 5, 5), seen)

    def test_transfers_show_an_upload_while_it_arrives(self):
        import threading
        data = jpeg_bytes(60)
        gate, step = threading.Event(), threading.Event()

        class Slow(io.BytesIO):                      # hands out the first chunk, then waits to be let go
            def read(self, k=-1):
                if self.tell():
                    step.set()
                    gate.wait(5)
                return super().read(min(k, 100))

        T = P.upload.TRANSFERS
        v0 = T.version
        out = {}
        def send():
            conn = P.db.connect()                    # a connection belongs to the thread that made it
            try:
                out["r"] = P.upload.receive(conn, Slow(data), len(data), name="IMG_7000.jpg",
                                            who={"role": "guest", "ip": "10.0.0.5"})
            except Exception as e:
                out["e"] = e
            finally:
                conn.close()
        th = threading.Thread(target=send)
        th.start()
        self.assertTrue(step.wait(5))
        snap = T.snapshot()
        [a] = [e for e in snap["active"] if e["name"] == "IMG_7000.jpg"]
        self.assertEqual((a["size"], a["got"], a["who"]["role"], a["dest"]), (len(data), 100, "guest", "Photos/Inbox"))
        self.assertGreater(snap["version"], v0)
        self.assertEqual(T.snapshot(guest=True)["active"][0]["who"], {"role": "guest"})   # no IP for a guest
        gate.set()
        th.join(5)
        self.assertNotIn("e", out, out.get("e"))
        self.made.append(out["r"]["path"])
        snap = T.snapshot()
        self.assertFalse(T.busy())
        self.assertEqual((snap["recent"][0]["name"], snap["recent"][0]["status"], snap["recent"][0]["path"]),
                         ("IMG_7000.jpg", "uploaded", out["r"]["path"]))

    def test_transfers_record_failures_and_hide_the_macs_uploads_from_a_guest(self):
        T = P.upload.TRANSFERS
        data = jpeg_bytes(61)
        with self.assertRaises(P.upload.UploadError):
            P.upload.receive(self.db, io.BytesIO(data[:100]), len(data), name="cut2.jpg", who={"role": "mac", "ip": "127.0.0.1"})
        e = T.snapshot()["recent"][0]
        self.assertEqual((e["name"], e["status"]), ("cut2.jpg", "failed"))
        self.assertIn("cut off", e["error"])
        self.assertNotIn("cut2.jpg", [x["name"] for x in T.snapshot(guest=True)["recent"]])
        self.assertFalse(T.busy())

    def test_cut_off_body_leaves_nothing(self):
        data = jpeg_bytes(50)
        with self.assertRaises(P.upload.UploadError):
            P.upload.receive(self.db, io.BytesIO(data[:100]), len(data), name="cut.jpg")
        self.assertFalse((SB / "Photos/Inbox/cut.jpg").exists())

    def test_resumable_cut_off_keeps_the_part_and_resumes(self):
        data, uid = jpeg_bytes(51), "ab" * 16
        with self.assertRaises(P.upload.UploadError):
            P.upload.receive(self.db, io.BytesIO(data[:300]), len(data), name="resume.jpg", upload_id=uid, size=len(data))
        part = SB / "Photos/Inbox" / f".photolib-upload-{uid}.part"
        self.assertEqual(part.read_bytes(), data[:300])
        self.assertEqual(P.upload.status(None, uid), {"offset": 300})
        with self.assertRaises(P.upload.WrongOffset) as cm:                     # can't start past what's there
            P.upload.receive(self.db, io.BytesIO(data[400:]), len(data) - 400, name="resume.jpg", upload_id=uid,
                             offset=400, size=len(data))
        self.assertEqual((cm.exception.code, cm.exception.offset), (409, 300))
        with self.assertRaises(P.upload.UploadError):                           # body length must match size - offset
            P.upload.receive(self.db, io.BytesIO(data[300:]), 5, name="resume.jpg", upload_id=uid, offset=300,
                             size=len(data))
        r = P.upload.receive(self.db, io.BytesIO(data[200:]), len(data) - 200, name="resume.jpg", upload_id=uid,
                             offset=200, size=len(data))                       # from earlier: the overlap is dropped
        self.made.append(r["path"])
        self.assertEqual((r["status"], (SB / r["path"]).read_bytes()), ("uploaded", data))
        row = self.db.execute("SELECT content_hash FROM media WHERE id = ?", (r["id"],)).fetchone()
        self.assertEqual(row[0], hashlib.sha256(data).hexdigest())
        self.assertFalse(part.exists())
        self.assertEqual(P.upload.status(None, uid), {"offset": 0})

    def test_resumable_read_error_keeps_the_part(self):
        class Drops(io.BytesIO):
            def read(self, k=-1):
                if self.tell() >= 100:
                    raise TimeoutError("timed out")
                return super().read(min(k, 100 - self.tell()))
        data, uid = jpeg_bytes(52), "cd" * 16
        with self.assertRaises(P.upload.UploadError):
            P.upload.receive(self.db, Drops(data), len(data), name="drop.jpg", upload_id=uid, size=len(data))
        self.assertEqual(P.upload.status(None, uid), {"offset": 100})
        (SB / "Photos/Inbox" / f".photolib-upload-{uid}.part").unlink()

    def test_resumable_same_name_from_two_devices_never_collides(self):
        a, b = jpeg_bytes(53), jpeg_bytes(54)
        with self.assertRaises(P.upload.UploadError):                           # device 1 is cut off half way
            P.upload.receive(self.db, io.BytesIO(a[:200]), len(a), name="IMG_0001.MOV.jpg", upload_id="1" * 32, size=len(a))
        rb = P.upload.receive(self.db, io.BytesIO(b), len(b), name="IMG_0001.MOV.jpg", upload_id="2" * 32, size=len(b))
        ra = P.upload.receive(self.db, io.BytesIO(a[200:]), len(a) - 200, name="IMG_0001.MOV.jpg", upload_id="1" * 32,
                              offset=200, size=len(a))
        self.made += [ra["path"], rb["path"]]
        self.assertEqual((rb["path"], ra["path"]), ("Photos/Inbox/IMG_0001.MOV.jpg", "Photos/Inbox/IMG_0001.MOV (1).jpg"))
        self.assertEqual(((SB / ra["path"]).read_bytes(), (SB / rb["path"]).read_bytes()), (a, b))

    def test_resumable_refusals_and_sweep(self):
        data = jpeg_bytes(55)
        for uid in ("short", "G" * 32, "../" + "a" * 30):
            with self.assertRaises(P.upload.UploadError, msg=uid):
                P.upload.receive(self.db, io.BytesIO(data), len(data), name="x.jpg", upload_id=uid, size=len(data))
            with self.assertRaises(P.upload.UploadError, msg=uid):
                P.upload.status(None, uid)
        with self.assertRaises(P.upload.UploadError):                           # size is needed
            P.upload.receive(self.db, io.BytesIO(data), len(data), name="x.jpg", upload_id="e" * 32)
        key = ("Photos/Inbox", f"Photos/Inbox/.photolib-upload-{'f' * 32}.part")
        P.upload._resuming.add(key)                                            # the same id is still arriving
        try:
            with self.assertRaises(P.upload.UploadError) as cm:
                P.upload.receive(self.db, io.BytesIO(data), len(data), name="x.jpg", upload_id="f" * 32, size=len(data))
            self.assertEqual(cm.exception.code, 409)
        finally:
            P.upload._resuming.discard(key)
        old, new = (SB / "Photos/Inbox" / f".photolib-upload-{c * 32}.part" for c in "89")
        old.write_bytes(b"x")
        new.write_bytes(b"x")
        os.utime(old, (time.time() - P.upload.PART_TTL - 60,) * 2)
        P.upload._sweep("Photos/Inbox")
        self.assertEqual((old.exists(), new.exists()), (False, True))
        new.unlink()

    def test_not_enough_space(self):
        with mock.patch.object(P.upload.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(10, 10, 3 << 30)):
            with self.assertRaises(P.upload.UploadError) as cm:
                P.upload.receive(self.db, io.BytesIO(b""), 2 << 30, name="big.mp4")
        self.assertEqual(cm.exception.code, 507)

    def test_large_file_streams_with_flat_memory(self):
        n = 64 << 20
        tracemalloc.start()
        try:
            r = P.upload.receive(self.db, Zeros(n), n, name="long.mp4")
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.made.append(r["path"])
        self.assertEqual((SB / r["path"]).stat().st_size, n)
        self.assertLess(peak, 8 << 20)                                     # a few 1 MB chunks, never the file

    def test_process_renders_and_proposes(self):
        r = self.up(jpeg_bytes(60), "IMG_6000.jpg")
        with contextlib.redirect_stdout(io.StringIO()):
            P.upload.process(self.db, [r["id"]])
        row = self.db.execute("SELECT thumb_ok, prev_ok FROM media WHERE id = ?", (r["id"],)).fetchone()
        self.assertEqual(tuple(row), (1, 1))
        p = self.db.execute("SELECT p.path FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id "
                            "WHERE i.media_id = ?", (r["id"],)).fetchone()
        self.assertEqual(p[0], "Undated")                                  # a generated JPEG has no date

    def test_file_copy_into_inbox(self):
        inbox = SB / "Photos/Inbox/phone export"
        inbox.mkdir(parents=True)
        (inbox / "IMG_7000.jpg").write_bytes(jpeg_bytes(70))
        shutil.copy2(SB / "Photos/camera_dump/A/IMG_0001.jpg", inbox / "IMG_0001.jpg")
        self.made += ["Photos/Inbox/phone export/IMG_7000.jpg", "Photos/Inbox/phone export/IMG_0001.jpg"]
        with contextlib.redirect_stdout(io.StringIO()):
            s = P.upload.import_inbox(self.db, workers=1)
        self.assertEqual((s["new"], s["duplicates"]), (2, 1))
        self.assertEqual(s["duplicate_of"], ["Photos/camera_dump/A/IMG_0001.jpg"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(P.upload.import_inbox(self.db, workers=1)["new"], 0)   # nothing new the second time
        # Inbox/ itself is never offered for removal once emptied, only folders inside it.
        o = P.organize
        os.makedirs(SB / "Photos/organised/x", exist_ok=True)
        ids = [r[0] for r in self.db.execute("SELECT id FROM media WHERE rel_path LIKE '%phone export/%'")]
        m = o.move(self.db, ids, "Photos/organised/x")
        try:
            self.assertEqual([f["path"] for f in P.cleanup.empty_folders(self.db)],
                             ["Photos/Inbox/phone export"])
        finally:
            o.undo(self.db, m["batch"])
        inbox.joinpath("IMG_7000.jpg").unlink()
        inbox.joinpath("IMG_0001.jpg").unlink()
        inbox.rmdir()

    def test_http(self):
        env = dict(os.environ, PYTHONPATH=f"{SB / 'photolib/app'}{os.pathsep}{VENDOR}", PHOTOLIB_DATA=str(SB / "photolib"), PHOTOLIB_PORT=str(PORT),
                   PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        base = f"http://127.0.0.1:{PORT}"

        def req(path, data=b"", headers=None):
            r = urllib.request.Request(base + path, data, headers or {}, method="POST" if data is not None else "GET")
            try:
                with urllib.request.urlopen(r, timeout=10) as resp:
                    return resp.status, json.load(resp)
            except urllib.error.HTTPError as e:
                return e.code, e.read()

        p = subprocess.Popen([sys.executable, "-m", "photolib.server", "--no-browser"], env=env, cwd=SB / "photolib/app",   # never the real library
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    req("/api/state", None)
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                self.fail("server did not start")
            data = jpeg_bytes(80)
            up = "/api/upload?name=IMG_8000.jpg&mtime=1700000000000"
            self.assertEqual(req(up, data)[0], 403)                                      # no header
            self.assertEqual(req(up, data, {"Content-Type": "application/json"})[0], 403)
            self.assertEqual(req(up, data, {"X-Photolib-Upload": "1", "Origin": "http://evil.example"})[0], 403)
            code, r = req(up, data, {"X-Photolib-Upload": "1"})
            self.assertEqual((code, r["status"]), (200, "uploaded"))
            self.assertEqual(r["kind"], "image")
            self.made.append(r["path"])
            code, d = req(up, data, {"X-Photolib-Upload": "1"})
            self.assertEqual((code, d["status"]), (200, "duplicate"))
            code, body = req("/api/upload?name=a.txt", b"x", {"X-Photolib-Upload": "1"})
            self.assertEqual(code, 415)
            code, body = req("/api/upload?name=b.jpg&taken=soon", data, {"X-Photolib-Upload": "1"})
            self.assertEqual(code, 400)
            code, body = req("/api/upload?name=b.jpg&taken=1500000000000&lat=95&lon=1", data, {"X-Photolib-Upload": "1"})
            self.assertEqual(code, 400)
            code, body = req("/api/upload?name=a.txt", b"x", {"X-Photolib-Upload": "1"})
            self.assertEqual(code, 415)
            code, body = req("/api/upload?name=a.jpg&dest=Photos/Travel/Goa", data[:-1] + b"!",
                             {"X-Photolib-Upload": "1"})
            self.assertEqual((code, json.loads(body)["confirm"]), (409, ["Travel"]))
            for _ in range(100):                                                         # the import queue renders it
                st = req("/api/state", None)[1]["import"]
                if st["done"] >= 1 and not st["running"] and not st["dirty"]:
                    break
                time.sleep(0.2)
            self.assertEqual((st["done"], st["error"]), (1, None))
            self.assertEqual((st["stage"], st["batches"], st["stages"][0]), ("idle", 2, "optimise"))   # one derive batch, then one finish
            self.assertEqual((st["settled"], st["finished"]), (1, 1))
            row = self.db.execute("SELECT thumb_ok FROM media WHERE id = ?", (r["id"],)).fetchone()
            self.assertEqual(row[0], 1)
            ups = req("/api/state", None)[1]["uploads"]                               # what the host is shown
            self.assertEqual(ups["active"], [])
            self.assertEqual({e["who"]["role"] for e in ups["recent"]}, {"mac"})
            self.assertIn(("IMG_8000.jpg", "uploaded"), [(e["name"], e["status"]) for e in ups["recent"]])
            self.assertIn(("IMG_8000.jpg", "duplicate"), [(e["name"], e["status"]) for e in ups["recent"]])
            with urllib.request.urlopen(base + "/api/client?tab=testtab01", timeout=10) as es:   # the tab stream tells it too
                seen = b""
                while b"event: uploads" not in seen and len(seen) < 1 << 16:
                    seen += es.readline()
                data_line = es.readline()
            self.assertTrue(data_line.startswith(b"data: "))
            self.assertIn("IMG_8000.jpg", [e["name"] for e in json.loads(data_line[6:])["recent"]])
            uid = "9a" * 16                                                              # resumable (P3.7)
            res = "/api/upload?name=IMG_8001.jpg&upload_id=" + uid + f"&size={len(data)}"
            self.assertEqual(req("/api/upload/status?upload_id=" + uid, b"")[0], 403)    # no header
            self.assertEqual(req("/api/upload/status?upload_id=" + uid, b"", {"X-Photolib-Upload": "1"}),
                             (200, {"offset": 0}))
            code, body = req(res + "&offset=10", data[10:], {"X-Photolib-Upload": "1"})
            self.assertEqual((code, json.loads(body)["offset"]), (409, 0))
            self.assertEqual(req("/api/upload/status?upload_id=nope", b"", {"X-Photolib-Upload": "1"})[0], 400)
            data2 = jpeg_bytes(81)
            code, r2 = req(res.replace(f"size={len(data)}", f"size={len(data2)}") + "&offset=0", data2,
                           {"X-Photolib-Upload": "1"})
            self.assertEqual((code, r2["status"]), (200, "uploaded"))
            self.made.append(r2["path"])
            req("/api/shutdown", b"{}", {"Content-Type": "application/json"})
            p.wait(10)
        finally:
            p.kill() if p.poll() is None else None


if __name__ == "__main__":
    unittest.main()
