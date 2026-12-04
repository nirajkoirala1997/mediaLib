"""photolib.install + setup.command (setup): settings from setup.json / flags with no questions, an empty upload-first
library, downloads checked by sha256, in parallel, resumed, never trusted when wrong; bundle zips; background mode.
No network: a fake opener serves the files. Throwaway folders only, never the real data folder.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from photolib import install

APP = Path(__file__).resolve().parents[1]


class FakeResp(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status, self.headers = status, {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def opener(files, log=None, wait=None):
    """urlopen stand-in: url -> bytes, honouring Range. `wait()` runs before answering (concurrency test)."""
    lock = threading.Lock()

    def op(req, timeout=None):
        url = req.full_url
        if log is not None:
            with lock:
                log.append((url, req.get_header("Range")))
        if wait:
            wait()
        data = files[url]
        rng = req.get_header("Range")
        if rng:
            return FakeResp(data[int(rng[6:-1]):], 206)
        return FakeResp(data)
    return op


def h(b):
    return hashlib.sha256(b).hexdigest()


def no_input(*_):
    raise AssertionError("asked a question")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="photolib-install-"))
        self.root = self.tmp / "photolib"
        self.root.mkdir()
        for p in (mock.patch.object(install, "ROOT", self.root), mock.patch.object(install, "VOLUME", self.tmp),
                  mock.patch("builtins.input", no_input)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def quiet(self):
        return contextlib.redirect_stdout(io.StringIO())

    def s(self, *argv):
        return install.load_settings(list(argv))

    # fake pinned downloads -------------------------------------------------------------------------------------
    def fake_clip(self):
        files, spec = {}, {}
        for rel in ("onnx/vision_model.onnx", "onnx/text_model.onnx", "tokenizer.json"):
            b = (rel * 1000).encode()
            spec[rel] = (h(b), len(b))
            files[install.HF.format(repo="r/m", rev="abc", path=rel)] = b
        return files, {"m": ("r/m", "abc", "test", spec)}

    def fake_faces(self):
        det, rec = b"det" * 500, b"rec" * 700
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as z:
            z.writestr("buffalo_l/det_10g.onnx", det)
            z.writestr("buffalo_l/w600k_r50.onnx", rec)
            z.writestr("buffalo_l/other.onnx", b"unused")
        data = zbuf.getvalue()
        return {"https://x/z": data}, {"det_10g.onnx": (h(det), len(det)), "w600k_r50.onnx": (h(rec), len(rec))}, \
            ("https://x/z", len(data))

    def fake_geo(self):
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as z:
            z.writestr("cities1000.txt", "1\tTown\n")
        return {install.GEO_URL.format(name="cities1000.zip"): zbuf.getvalue(),
                install.GEO_URL.format(name="admin1CodesASCII.txt"): b"IN.03\tAssam\n",
                install.GEO_URL.format(name="countryInfo.txt"): b"IN\tIND\n"}

    def fake_ocr(self):
        files, spec = {}, {}
        for part in ("det", "en"):
            f = {}
            for rel in ("inference.onnx", "inference.yml"):
                b = f"{part}/{rel}".encode() * 300
                f[rel] = (h(b), len(b))
                files[install.HF.format(repo=f"o/{part}", rev="def", path=rel)] = b
            spec[part] = (f"o/{part}", "def", f)
        return files, spec

    def fakes(self):
        """Patch CLIP/FACES/OCR/GEO to small fakes; returns every url -> bytes."""
        cfiles, clip = self.fake_clip()
        ffiles, faces, fzip = self.fake_faces()
        ofiles, ocr = self.fake_ocr()
        gfiles = self.fake_geo()
        for p in (mock.patch.object(install, "CLIP", clip), mock.patch.object(install, "FACES", faces),
                  mock.patch.object(install, "FACES_ZIP", fzip), mock.patch.object(install, "OCR", ocr),
                  mock.patch.object(install, "GEO", {k: 5 for k in install.GEO})):
            p.start()
            self.addCleanup(p.stop)
        return {**cfiles, **ffiles, **ofiles, **gfiles}


class Settings(Base):
    def test_setup_json_used_with_no_questions(self):
        (self.root / "setup.json").write_text(json.dumps({
            "lib_dir": "Pics", "sources": ["Phone"], "handmade": ["Trips"], "auto_organise": False,
            "clip": "none", "faces": False, "ocr": False, "geo": True, "scan": True, "_comment": "ignored"}))
        for d in ("Pics/Phone", "Pics/Trips", "Pics/Misc"):
            (self.tmp / d).mkdir(parents=True)
        s = self.s()
        self.assertEqual((s.clip, s.faces, s.ocr, s.geo, s.scan, s.background, s.interactive),
                         ("none", False, False, True, True, False, False))
        with self.quiet():
            c = install.make_config(s)
        self.assertEqual(c, {"lib_dir": "Pics", "sources": ["Phone"], "handmade": ["Trips", "Misc"],   # unnamed: yours
                             "inbox_dir": "Inbox", "auto_organise": False})
        from photolib import config
        config.read_dict(c)

    def test_flags_beat_config_beat_setup_json(self):
        (self.root / "setup.json").write_text(json.dumps({"clip": "none", "geo": False}))
        other = self.tmp / "other.json"
        other.write_text(json.dumps({"clip": "clip-vit-b32", "faces": False, "background_downloads": True}))
        self.assertEqual((self.s().clip, self.s().geo), ("none", False))
        s = self.s("--config", str(other))
        self.assertEqual((s.clip, s.faces, s.geo, s.background), ("clip-vit-b32", False, True, True))
        s = self.s("--config", str(other), "--clip", "both", "--no-geo")
        self.assertEqual((s.clip, s.geo), ("both", False))
        self.assertEqual(self.s("--download-only").background, False)     # the child never spawns another

    def test_defaults_are_upload_first(self):
        s = self.s()
        self.assertEqual((s.file, s.clip, s.faces, s.ocr, s.geo, s.scan, s.interactive),
                         (None, "mobileclip-s2", True, True, True, None, False))
        self.assertFalse(self.s("--no-ocr").ocr)
        self.assertEqual(json.loads((APP / "setup.example.json").read_text()), install.SETUP_DEFAULTS)

    def test_bad_setup_json(self):
        for bad in ({"colour": 1}, {"clip": "big"}, {"faces": "yes"}, {"ocr": 1}, {"lib_dir": "../x"}, {"sources": "A"}, [1]):
            (self.root / "setup.json").write_text(json.dumps(bad))
            with self.assertRaises(install.SetupError, msg=bad):
                self.s()
        (self.root / "setup.json").write_text("{nope")
        with self.assertRaises(install.SetupError):
            self.s()
        with self.assertRaises(install.SetupError):
            self.s("--config", str(self.tmp / "missing.json"))

    def test_init_writes_once(self):
        with self.quiet():
            install.main(["--init"])
        p = self.root / "setup.json"
        self.assertEqual(json.loads(p.read_text()), install.SETUP_DEFAULTS)
        p.write_text('{"clip": "none"}')
        with self.quiet():
            install.main(["--init"])
        self.assertEqual(p.read_text(), '{"clip": "none"}')


class Config(Base):
    def test_config_from_flags(self):
        for d in ("Pics/Phone", "Pics/Trips", "Pics/Misc", "Pics/organised"):
            (self.tmp / d).mkdir(parents=True)
        with self.quiet():
            c = install.make_config(self.s("--lib", "Pics", "--sources", "Phone", "--handmade", "Trips"))
        self.assertEqual(c, {"lib_dir": "Pics", "sources": ["Phone"], "handmade": ["Trips", "Misc"],
                             "inbox_dir": "Inbox", "auto_organise": True})
        self.assertEqual(json.loads((self.root / "config.json").read_text()), c)
        self.assertTrue((self.tmp / "Pics/Inbox").is_dir())
        with self.quiet():                                                    # a second run keeps it
            self.assertEqual(install.make_config(self.s("--lib", "Pics", "--sources", "Misc")), c)

    def test_existing_config_kept_and_difference_reported(self):
        (self.tmp / "Photos").mkdir()
        (self.root / "config.json").write_text(json.dumps({"lib_dir": "Photos", "auto_organise": False}))
        (self.root / "setup.json").write_text(json.dumps({"auto_organise": True}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            c = install.make_config(self.s())
        self.assertFalse(c["auto_organise"])
        self.assertIn("config.json wins", out.getvalue())

    def test_all_dumps_and_photos_default(self):
        for d in ("Photos/A", "Photos/B"):
            (self.tmp / d).mkdir(parents=True)
        with self.quiet():
            c = install.make_config(self.s("--all-dumps", "--no-auto"))
        self.assertEqual((c["lib_dir"], c["sources"], c["handmade"], c["auto_organise"]), ("Photos", ["A", "B"], [], False))

    def test_missing_library_is_made(self):
        with self.quiet():
            c = install.make_config(self.s("--lib", "Fresh"))
        self.assertTrue((self.tmp / "Fresh/Inbox").is_dir())
        self.assertEqual((c["sources"], c["handmade"], c["auto_organise"]), ([], [], True))

    def test_refuses_unknown_folder_and_bad_names(self):
        (self.tmp / "Pics").mkdir()
        with self.quiet(), self.assertRaises(install.SetupError):
            install.make_config(self.s("--lib", "Pics", "--sources", "Nope"))
        with self.quiet(), self.assertRaises(install.SetupError):
            install.make_config(self.s("--lib", "../escape"))
        self.assertFalse((self.tmp.parent / "escape").exists())

    def test_interactive_answers(self):
        for d in ("Pics/Phone", "Pics/Trips"):
            (self.tmp / d).mkdir(parents=True)
        answers = iter(["Pics", "d", "m", "n"])
        with self.quiet(), mock.patch("builtins.input", lambda *_: next(answers)):
            c = install.make_config(self.s("--interactive"))
        self.assertEqual((c["sources"], c["handmade"], c["auto_organise"]), (["Phone"], ["Trips"], False))


class NoLibraryUntilAsked(Base):
    """Plain setup leaves the library to the app's first start; the downloads still land in ROOT (next to app/)."""

    def test_plain_setup_makes_no_library(self):
        with self.quiet() as out, mock.patch.dict(os.environ), mock.patch.object(install, "_run") as run:
            os.environ.pop("PHOTOLIB_DATA", None)
            install.main(["--clip", "none", "--no-faces", "--no-ocr", "--no-geo"])
        run.assert_not_called()
        self.assertFalse((self.root / "config.json").exists())
        self.assertFalse((self.tmp / "Photos").exists())
        self.assertIn("Library: none made", out.getvalue())

    def test_what_makes_a_library(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("PHOTOLIB_DATA", None)
            self.assertFalse(install.wants_library(self.s()))
            self.assertFalse(install.wants_library(self.s("--clip", "none", "--background")))
            for argv in (["--lib", "Pics"], ["--sources", "A"], ["--handmade", "B"], ["--all-dumps"], ["--no-auto"],
                         ["--scan"], ["--interactive"]):
                self.assertTrue(install.wants_library(self.s(*argv)), argv)
            os.environ["PHOTOLIB_DATA"] = str(self.root)                         # --data
            self.assertTrue(install.wants_library(self.s()))
        with mock.patch.dict(os.environ):
            os.environ.pop("PHOTOLIB_DATA", None)
            (self.root / "setup.json").write_text("{}")
            self.assertTrue(install.wants_library(self.s()))
            (self.root / "setup.json").unlink()
            (self.tmp / "Photos").mkdir()                                        # a library folder already there
            self.assertTrue(install.wants_library(self.s()))

    def test_downloads_and_bundles_use_the_data_folder_without_a_library(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("PHOTOLIB_DATA", None)
            jobs = install.all_jobs(self.s("--clip", "clip-vit-b32"))
        self.assertTrue(jobs)
        self.assertTrue(all(self.root in j.dest.parents for j in jobs))
        (self.root / "models/extra").mkdir(parents=True)
        (self.root / "models/extra/m.onnx").write_text("x")                     # unpinned: bundle.json checks it
        out = self.tmp / "b.zip"
        with self.quiet():
            install.pack_bundle(out)                                             # no config.json needed
            shutil.rmtree(self.root / "models")
            install.unpack_bundle(out)
        self.assertEqual((self.root / "models/extra/m.onnx").read_text(), "x")
        self.assertFalse((self.root / "config.json").exists())


class UploadFirst(Base):
    def test_empty_library_setup_skips_scan_and_auto(self):
        with self.quiet(), mock.patch.object(install, "_run") as run:
            install.main(["--clip", "none", "--no-faces", "--no-ocr", "--no-geo", "--scan"])
        run.assert_not_called()
        self.assertTrue((self.tmp / "Photos/Inbox").is_dir())
        c = json.loads((self.root / "config.json").read_text())
        self.assertEqual(c, {"lib_dir": "Photos", "sources": [], "handmade": [], "inbox_dir": "Inbox",
                             "auto_organise": True})
        from photolib import config
        config.read_dict(c)

    def test_scan_runs_only_when_asked_and_there_are_files(self):
        (self.tmp / "Photos/Phone").mkdir(parents=True)
        (self.tmp / "Photos/Phone/a.jpg").write_bytes(b"x")
        with self.quiet(), mock.patch.object(install, "_run") as run:
            install.main(["--clip", "none", "--no-faces", "--no-ocr", "--no-geo"])          # "scan": false by default
        run.assert_not_called()
        with self.quiet(), mock.patch.object(install, "_run") as run:
            install.main(["--clip", "none", "--no-faces", "--no-ocr", "--no-geo", "--scan"])
        self.assertEqual([c.args for c in run.call_args_list], [("photolib.scan", "all"), ("photolib.auto", "--index-only")])

    def test_hidden_files_do_not_count(self):
        (self.tmp / "Photos/.hidden").mkdir(parents=True)
        (self.tmp / "Photos/.DS_Store").write_bytes(b"x")
        (self.tmp / "Photos/.hidden/a.jpg").write_bytes(b"x")
        self.assertFalse(install._has_media(self.tmp / "Photos"))
        (self.tmp / "Photos/Inbox").mkdir()
        (self.tmp / "Photos/Inbox/b.jpg").write_bytes(b"x")
        self.assertTrue(install._has_media(self.tmp / "Photos"))


class Downloads(Base):
    def test_clip_download_checked_and_skipped_when_present(self):
        files, clip = self.fake_clip()
        log = []
        with mock.patch.object(install, "CLIP", clip), self.quiet():
            install.get_clip("m", self.root / "models", opener(files, log))
            self.assertEqual(len(log), 3)
            install.get_clip("m", self.root / "models", opener(files, log))   # all there: nothing fetched
        self.assertEqual(len(log), 3)
        self.assertTrue((self.root / "models/m/onnx/vision_model.onnx").is_file())

    def test_bad_download_is_deleted_others_kept(self):
        files, clip = self.fake_clip()
        url = install.HF.format(repo="r/m", rev="abc", path="tokenizer.json")
        files[url] = b"x" * len(files[url])                                   # right size, wrong bytes
        with mock.patch.object(install, "CLIP", clip), self.quiet(), self.assertRaises(install.SetupError) as cm:
            install.get_clip("m", self.root / "models", opener(files))
        self.assertIn("tokenizer.json", str(cm.exception))
        self.assertFalse((self.root / "models/m/tokenizer.json").exists())
        self.assertTrue((self.root / "models/m/onnx/text_model.onnx").is_file())

    def test_parallel(self):
        """Three files are only served once all three requests are in flight: passes only when they run at once."""
        files, clip = self.fake_clip()
        barrier = threading.Barrier(3, timeout=10)
        out = io.StringIO()
        with mock.patch.object(install, "CLIP", clip):
            prog = install.run_jobs(install.clip_jobs("m", self.root / "models"), opener(files, wait=barrier.wait),
                                    workers=3, out=out)
        self.assertEqual(prog.got, sum(len(b) for b in files.values()))
        self.assertEqual(prog.got, prog.total)
        self.assertEqual((prog.done, prog.files), (3, 3))
        self.assertIn("3 of 3 files", out.getvalue())

    def test_network_error_reported_after_the_rest(self):
        files, clip = self.fake_clip()
        bad = install.HF.format(repo="r/m", rev="abc", path="tokenizer.json")
        good = opener(files)

        def op(req, timeout=None):
            if req.full_url == bad:
                raise OSError("connection reset")
            return good(req, timeout)
        with mock.patch.object(install, "CLIP", clip), self.quiet(), self.assertRaises(install.SetupError) as cm:
            install.run_jobs(install.clip_jobs("m", self.root / "models"), op)
        self.assertIn("connection reset", str(cm.exception))
        self.assertEqual(len(list((self.root / "models/m/onnx").glob("*.onnx"))), 2)

    def test_resume(self):
        b = bytes(range(256)) * 100
        dest = self.root / "f.bin"
        dest.with_name("f.bin.part").write_bytes(b[:1000])
        log = []
        install.fetch("https://x/u", dest, len(b), opener({"https://x/u": b}, log))
        self.assertEqual(log, [("https://x/u", "bytes=1000-")])
        self.assertEqual(dest.read_bytes(), b)

    def test_complete_part_is_not_requested_again(self):
        """have == size used to ask for bytes=size-, which servers answer with HTTP 416."""
        b = b"z" * 500
        dest = self.root / "f.bin"
        dest.with_name("f.bin.part").write_bytes(b)
        log = []
        install.fetch("https://x/u", dest, len(b), opener({"https://x/u": b}, log))
        self.assertEqual(log, [])
        self.assertEqual(dest.read_bytes(), b)

    def test_oversized_part_starts_over(self):
        b = b"y" * 500
        dest = self.root / "f.bin"
        dest.with_name("f.bin.part").write_bytes(b"q" * 900)
        log = []
        install.fetch("https://x/u", dest, len(b), opener({"https://x/u": b}, log))
        self.assertEqual(log, [("https://x/u", None)])
        self.assertEqual(dest.read_bytes(), b)

    def test_416_on_resume_of_unknown_size_counts_as_done(self):
        import urllib.error
        dest = self.root / "g.txt"
        dest.with_name("g.txt.part").write_bytes(b"all of it")

        def op(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 416, "Range Not Satisfiable", {}, None)
        install.fetch("https://x/g", dest, None, op)
        self.assertEqual(dest.read_bytes(), b"all of it")

    def test_faces_from_zip(self):
        files, faces, fzip = self.fake_faces()
        (self.root / "models").mkdir()
        with mock.patch.object(install, "FACES", faces), mock.patch.object(install, "FACES_ZIP", fzip), self.quiet():
            install.get_faces(self.root / "models", opener(files))
        self.assertEqual(sorted(p.name for p in (self.root / "models/buffalo_l").iterdir()), ["det_10g.onnx", "w600k_r50.onnx"])
        self.assertEqual(sorted(p.name for p in (self.root / "models").iterdir()), ["buffalo_l"])   # zip gone

    def test_faces_without_models_folder(self):
        """clip "none": nothing made models/ before the faces download (used to crash in TemporaryDirectory)."""
        files = self.fakes()
        log = []
        with self.quiet():
            install.downloads(self.s("--clip", "none", "--no-ocr", "--no-geo"), opener(files, log))
        self.assertTrue((self.root / "models/buffalo_l/det_10g.onnx").is_file())
        self.assertEqual(len(log), 1)

    def test_faces_zip_resumes(self):
        files, faces, fzip = self.fake_faces()
        data = files["https://x/z"]
        part = self.root / "models/.downloads/buffalo_l.zip.part"
        part.parent.mkdir(parents=True)
        part.write_bytes(data[:100])
        log = []
        with mock.patch.object(install, "FACES", faces), mock.patch.object(install, "FACES_ZIP", fzip), self.quiet():
            install.get_faces(self.root / "models", opener(files, log))
        self.assertEqual(log, [("https://x/z", "bytes=100-")])

    def test_geo(self):
        with mock.patch.object(install, "GEO", {k: 5 for k in install.GEO}), self.quiet():
            install.get_geo(self.root / "geo", opener(self.fake_geo()))
        self.assertEqual(len(list((self.root / "geo").iterdir())), 3)

    def test_everything_at_once_then_nothing(self):
        files = self.fakes()
        log = []
        with self.quiet():
            install.downloads(self.s("--clip", "m"), opener(files, log))
            self.assertEqual(len(log), 3 + 1 + 4 + 3)                         # clip, faces zip, ocr, geo
            install.downloads(self.s("--clip", "m"), opener(files, log))
        self.assertEqual(len(log), 11)

    def test_declining_downloads_fetches_nothing(self):
        log = []
        with self.quiet(), mock.patch("builtins.input", lambda *_: "n"):
            install.downloads(self.s("--interactive"), opener({}, log))
        self.assertEqual(log, [])

    def test_pinned_hashes_are_complete(self):
        for name, (repo, rev, lic, files) in install.CLIP.items():
            self.assertEqual(len(rev), 40, name)
            self.assertIn("onnx/vision_model.onnx", files)
            self.assertIn("tokenizer.json", files)
            self.assertIn("preprocessor_config.json", files)
            for rel, (sha, size) in files.items():
                self.assertEqual(len(sha), 64, rel)
        self.assertEqual(set(install.OCR), {"det", "en", "devanagari"})
        for part, (repo, rev, files) in install.OCR.items():
            self.assertTrue(repo.startswith("PaddlePaddle/"), part)
            self.assertEqual(len(rev), 40, part)
            self.assertEqual(set(files), {"inference.onnx", "inference.yml"})
            for rel, (sha, size) in files.items():
                self.assertEqual(len(sha), 64, rel)
                self.assertGreater(size, 0, rel)
        self.assertIn("models/ppocr-v5/devanagari/inference.yml", install._pinned())

    def test_ocr_downloads_where_ocr_py_looks(self):
        files = self.fakes()
        with self.quiet():
            install.downloads(self.s("--clip", "none", "--no-faces", "--no-geo"), opener(files))
        from photolib import ocr
        self.assertTrue(ocr.has_models(self.root / "models" / install.OCR_DIR))
        self.assertEqual(install.all_jobs(self.s("--clip", "none", "--no-faces", "--no-geo", "--no-ocr")), [])


class Bundle(Base):
    def download_all(self):
        files = self.fakes()
        with self.quiet():
            install.downloads(self.s("--clip", "m"), opener(files))
        return files

    def test_pack_unpack_then_no_downloads(self):
        files = self.download_all()
        (self.root / "models/m/onnx/x.onnx.part").write_bytes(b"half")         # never packed
        out = self.tmp / "ssd" / "bundle.zip"
        with self.quiet():
            install.main(["--pack-bundle", str(out)])
        with zipfile.ZipFile(out) as z:
            names = set(z.namelist())
            manifest = json.loads(z.read("bundle.json"))["files"]
        self.assertIn("models/buffalo_l/det_10g.onnx", names)
        self.assertIn("models/ppocr-v5/en/inference.yml", names)
        self.assertIn("geo/cities1000.zip", names)
        self.assertNotIn("models/m/onnx/x.onnx.part", names)
        self.assertEqual(set(manifest), names - {"bundle.json"})
        shutil.rmtree(self.root / "models")
        shutil.rmtree(self.root / "geo")
        log = []
        with self.quiet():
            install.downloads(self.s("--clip", "m", "--bundle", str(out)), opener(files, log))
        self.assertEqual(log, [])
        self.assertTrue(all(j.done() for j in install.all_jobs(self.s("--clip", "m"))))
        with self.quiet():                                                     # again: everything kept
            self.assertEqual(install.unpack_bundle(out)[0], 0)

    def test_bundle_zip_in_data_folder_is_found(self):
        files = self.download_all()
        with self.quiet():
            install.pack_bundle(self.root / "bundle.zip")
        shutil.rmtree(self.root / "geo")
        log = []
        with self.quiet():
            install.downloads(self.s("--clip", "m"), opener(files, log))
        self.assertEqual(log, [])
        self.assertTrue((self.root / "geo/countryInfo.txt").is_file())

    def test_bad_file_in_bundle_is_deleted_and_downloaded(self):
        files = self.fakes()
        out = self.tmp / "b.zip"
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("models/m/tokenizer.json", b"not the pinned bytes")
            z.writestr("geo/countryInfo.txt", b"IN\tIND\n")
            z.writestr("geo/cities1000.zip", b"not a zip")
        with self.quiet():
            _, _, bad = install.unpack_bundle(out)
        self.assertEqual(len(bad), 2)
        self.assertFalse((self.root / "models/m/tokenizer.json").exists())
        self.assertFalse((self.root / "geo/cities1000.zip").exists())
        log = []
        with self.quiet():
            install.downloads(self.s("--clip", "m"), opener(files, log))
        urls = {u for u, _ in log}
        self.assertIn(install.HF.format(repo="r/m", rev="abc", path="tokenizer.json"), urls)
        self.assertNotIn(install.GEO_URL.format(name="countryInfo.txt"), urls)

    def test_unsafe_bundles_write_nothing(self):
        evil = [("../evil.txt", None), ("/abs.txt", None), ("models/../../evil.txt", None), ("models\\..\\x", None),
                ("other/x.txt", None), ("models/link", stat.S_IFLNK | 0o777), ("geo/./x", None)]
        for name, mode in evil:
            out = self.tmp / "evil.zip"
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("models/ok.txt", b"fine")                           # first: nothing at all is written
                info = zipfile.ZipInfo(name)
                if mode:
                    info.external_attr = mode << 16
                z.writestr(info, b"../../../../etc")
            with self.quiet(), self.assertRaises(install.SetupError, msg=name):
                install.unpack_bundle(out)
            self.assertFalse((self.root / "models").exists(), name)
            self.assertFalse((self.tmp / "evil.txt").exists(), name)
            self.assertFalse((self.tmp.parent / "evil.txt").exists(), name)

    def test_damaged_bundle(self):
        out = self.tmp / "bad.zip"
        out.write_bytes(b"PK no")
        with self.quiet(), self.assertRaises(install.SetupError):
            install.unpack_bundle(out)
        with self.quiet(), self.assertRaises(install.SetupError):
            install.downloads(self.s("--bundle", str(self.tmp / "missing.zip")), opener({}))

    def test_pack_refuses_inside_models_and_empty(self):
        with self.quiet(), self.assertRaises(install.SetupError):
            install.pack_bundle(self.tmp / "x.zip")                             # nothing to pack
        (self.root / "models").mkdir()
        (self.root / "models/a.txt").write_text("a")
        with self.quiet(), self.assertRaises(install.SetupError):
            install.pack_bundle(self.root / "models" / "x.zip")


class Background(Base):
    def test_download_only_does_downloads_only(self):
        with self.quiet(), mock.patch.object(install, "downloads") as dl, \
                mock.patch.object(install, "make_config") as mc, mock.patch.object(install, "first_build") as fb:
            install.main(["--download-only", "--clip", "none"])
        dl.assert_called_once()
        self.assertEqual(dl.call_args.args[0].clip, "none")
        mc.assert_not_called()
        fb.assert_not_called()

    def test_background_spawns_detached_child(self):
        bundle = self.tmp / "b.zip"
        bundle.write_bytes(b"")
        popen = mock.Mock(return_value=mock.Mock(pid=4242))
        with self.quiet(), mock.patch("subprocess.Popen", popen), mock.patch.object(install, "_run") as run:
            install.main(["--background", "--clip", "clip-vit-b32", "--no-geo", "--bundle", str(bundle), "--jobs", "2"])
        run.assert_not_called()                                                # empty library: no build either
        popen.assert_called_once()
        cmd, kw = popen.call_args.args[0], popen.call_args.kwargs
        self.assertEqual(cmd[1:4], ["-m", "photolib.install", "--download-only"])
        self.assertEqual(cmd[4:], ["--clip", "clip-vit-b32", "--jobs", "2", "--no-geo", "--bundle", str(bundle.resolve())])
        if sys.platform == "win32":
            self.assertTrue(kw["creationflags"] & subprocess.DETACHED_PROCESS)
        else:
            self.assertTrue(kw["start_new_session"])
        self.assertEqual(kw["stdin"], subprocess.DEVNULL)
        self.assertEqual(kw["env"]["PHOTOLIB_DATA"], str(self.root))
        self.assertEqual(Path(kw["stdout"].name), self.root / "setup-downloads.log")
        self.assertEqual((self.root / "setup-downloads.pid").read_text().strip(), "4242")
        self.assertFalse((self.root / "config.json").exists())                 # no library asked for: the app asks

    def test_setup_json_background_and_no_second_child(self):
        (self.root / "setup.json").write_text(json.dumps({"background_downloads": True, "geo": False}))
        (self.root / "setup-downloads.pid").write_text(f"{os.getpid()}\n")    # a live process
        popen = mock.Mock()
        with self.quiet(), mock.patch("subprocess.Popen", popen):
            install.main([])
        popen.assert_not_called()

    def test_stale_pidfile_is_replaced(self):
        p = subprocess.Popen([sys.executable, "-c", ""])     # a process that has already ended, on any OS
        p.wait()
        (self.root / "setup-downloads.pid").write_text(f"{p.pid}\n")
        popen = mock.Mock(return_value=mock.Mock(pid=777))
        with self.quiet():
            install.spawn_background(self.s("--background"), popen)
        popen.assert_called_once()

    def test_nothing_to_download_spawns_nothing(self):
        popen = mock.Mock()
        with self.quiet(), mock.patch("subprocess.Popen", popen):
            install.main(["--background", "--clip", "none", "--no-faces", "--no-ocr", "--no-geo"])
        popen.assert_not_called()

    def test_child_writes_and_clears_pidfile(self):
        with self.quiet(), mock.patch.object(install, "downloads"), mock.patch("atexit.register") as reg:
            install.main(["--download-only"])
        pidfile = self.root / "setup-downloads.pid"
        self.assertEqual(pidfile.read_text().strip(), str(os.getpid()))
        reg.call_args.args[0]()
        self.assertFalse(pidfile.exists())


@unittest.skipIf(os.name == "nt", "bash setup.command: setup.bat and its tests come in phase 2")
class SetupCommand(unittest.TestCase):
    """setup.command's own steps that need no network (the rest is checked in a sandbox by hand; README)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="photolib-setupcmd-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def fake_repo(self, where):
        (where / "photolib").mkdir(parents=True)
        for f in ("setup.command", "run.command", "setup.example.json", "requirements.txt"):
            shutil.copy2(APP / f, where / f)
        (where / "photolib/install.py").write_text("# stand-in\n")
        (where / ".git").mkdir()
        (where / ".git/HEAD").write_text("ref: refs/heads/main\n")

    def run_setup(self, script, *args, stop=None):
        env = {**os.environ, **({"PHOTOLIB_SETUP_STOP_AFTER": stop} if stop else {})}
        env.pop("PHOTOLIB_DATA", None)
        return subprocess.run(["/bin/bash", str(script), *args], cwd=self.tmp, env=env, capture_output=True,
                              text=True, timeout=60)

    def test_syntax(self):
        r = subprocess.run(["/bin/bash", "-n", str(APP / "setup.command")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_direct_clone_is_moved_into_app(self):
        repo = self.tmp / "photolib"                                           # git clone ... photolib
        self.fake_repo(repo)
        r = self.run_setup(repo / "setup.command", stop="layout")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((repo / "app/setup.command").is_file())
        self.assertTrue((repo / "app/.git/HEAD").is_file())
        self.assertTrue((repo / "app/photolib/install.py").is_file())
        self.assertEqual(sorted(p.name for p in repo.iterdir()), ["app"])
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["photolib"])  # no temp folder left
        r = self.run_setup(repo / "app/setup.command", stop="layout")          # the right layout: left alone
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(p.name for p in repo.iterdir()), ["app"])

    def test_direct_clone_refused_when_app_exists(self):
        repo = self.tmp / "photolib"
        self.fake_repo(repo)
        (repo / "app").mkdir()
        r = self.run_setup(repo / "setup.command", stop="layout")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((repo / "setup.command").is_file())

    def test_init_from_direct_clone(self):
        repo = self.tmp / "photolib"
        self.fake_repo(repo)
        r = self.run_setup(repo / "setup.command", "--init")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((repo / "setup.json").read_text()), install.SETUP_DEFAULTS)
        (repo / "setup.json").write_text("{}")
        r = self.run_setup(repo / "app/setup.command", "--init")
        self.assertEqual((repo / "setup.json").read_text(), "{}")              # kept

    def app_with_runtime(self):
        """<tmp>/photolib/app with the real photolib package, and runtime/<os>-<arch> = this Python."""
        base = self.tmp / "photolib"
        app = base / "app"
        shutil.copytree(APP / "photolib", app / "photolib", ignore=shutil.ignore_patterns("__pycache__"))
        for f in ("setup.command", "run.command", "setup.example.json", "requirements.txt"):
            shutil.copy2(APP / f, app / f)
        osname = {"darwin": "macos", "linux": "linux"}[sys.platform]
        arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}[os.uname().machine]
        (base / f"runtime/{osname}-{arch}/bin").mkdir(parents=True)
        os.symlink(sys.executable, base / f"runtime/{osname}-{arch}/bin/python3")
        return base, app, f"{osname}-{arch}"

    @unittest.skipIf(sys.platform == "win32", "bash")
    def test_per_platform_runtime_is_used(self):
        base, app, tag = self.app_with_runtime()
        r = self.run_setup(app / "setup.command", stop="runtime")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"runtime/{tag}", r.stdout)
        self.assertFalse((base / "runtime/bin").exists())                 # no flat runtime made

    @unittest.skipIf(sys.platform == "win32", "bash")
    def test_data_and_remember(self):
        base, app, _ = self.app_with_runtime()
        data = self.tmp / "ext/Storage/photolib"
        data.parent.mkdir(parents=True)
        r = self.run_setup(app / "setup.command", "--remember", stop="runtime")
        self.assertNotEqual(r.returncode, 0)                               # --remember needs --data
        r = self.run_setup(app / "setup.command", "--data", str(data), stop="runtime")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((base / "library-location.json").exists())        # not asked to remember
        r = self.run_setup(app / "setup.command", "--data", str(data), "--remember", stop="runtime")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((base / "library-location.json").read_text())["data"], str(data))
        r = self.run_setup(app / "setup.command", f"--data={base}", "--remember", stop="runtime")
        self.assertIn("next to app/ already", r.stdout)


if __name__ == "__main__":
    unittest.main()
