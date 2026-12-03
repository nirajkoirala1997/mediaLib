"""Ubuntu and macOS as first-class homes: Linux mount trees, the remembered library folder, the storage picker
(/api/storage/browse, /api/storage/select) and opener.py's per-OS commands.

Never the real drives or the real library: drives.ROOTS / PHOTOLIB_TEST_DRIVES point at temp folders.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import legacy_config
from photolib import db, drives, install, opener, storage

import test_storage


def _library(drive_dir, sub="photolib", with_db=True):
    data = drive_dir / sub
    legacy_config.write(data)
    if with_db:
        (data / "library.db").touch()
    (drive_dir / "Photos").mkdir(parents=True, exist_ok=True)
    return data


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name).resolve()
        self.addCleanup(self.td.cleanup)
        mock.patch.dict(os.environ).start()
        self.addCleanup(mock.patch.stopall)
        os.environ.pop("PHOTOLIB_DATA", None)
        mock.patch.object(db, "LOCATION", self.tmp / "library-location.json").start()
        mock.patch.object(drives, "ROOTS", [self.tmp / "Volumes"]).start()
        (self.tmp / "Volumes").mkdir()


@unittest.skipIf(sys.platform == "win32", "Linux mount points")
class LinuxMounts(unittest.TestCase):
    """/media/<user>, /run/media/<user>, /mnt and /media/<name>, in that order, each drive once."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        t = self.tmp = Path(self.td.name).resolve()
        self.addCleanup(self.td.cleanup)
        for p in ("media/u/Storage", "media/u/.hidden", "run/media/u/Backup", "mnt/data", "media/Shared"):
            (t / p).mkdir(parents=True)
        (t / "mnt/file.txt").write_text("x")
        mock.patch.object(sys, "platform", "linux").start()
        mock.patch.object(drives, "ROOTS", None).start()
        mock.patch.object(drives, "MEDIA", t / "media").start()
        mock.patch.object(drives, "RUN_MEDIA", t / "run/media").start()
        mock.patch.object(drives, "MNT", t / "mnt").start()
        mock.patch.object(drives, "_user", lambda: "u").start()
        self.addCleanup(mock.patch.stopall)

    def test_every_linux_mount_point(self):
        t = self.tmp
        self.assertEqual([(d.name, d.path) for d in drives.mounted()],
                         [("Storage", t / "media/u/Storage"), ("Backup", t / "run/media/u/Backup"),
                          ("data", t / "mnt/data"), ("Shared", t / "media/Shared")])   # not /media/u itself

    def test_drive_lists_are_not_places(self):
        self.assertTrue(drives.is_drive_list(self.tmp / "media/u"))
        self.assertTrue(drives.is_drive_list(self.tmp / "run/media/u"))
        self.assertFalse(drives.is_drive_list(self.tmp / "media/u/Storage"))
        self.assertIn(str(self.tmp / "run/media/u") + "/*", drives.where())

    def test_remount_under_another_mount_point(self):
        """The drive was /media/u/Storage; now udisks mounts it at /run/media/u/Storage: still found by name."""
        os.environ.pop("PHOTOLIB_DATA", None)
        loc = self.tmp / "library-location.json"
        with mock.patch.object(db, "LOCATION", loc), mock.patch.dict(os.environ):
            os.environ.pop("PHOTOLIB_DATA", None)
            data = _library(self.tmp / "media/u/Storage")
            self.assertTrue(db.remember(data))
            self.assertEqual(json.loads(loc.read_text())["volume"], "Storage")
            (self.tmp / "media/u/Storage").rename(self.tmp / "run/media/u/Storage")
            (self.tmp / "media/u/Storage").mkdir()                        # an empty mount point left behind
            self.assertEqual(db.find_root(), self.tmp / "run/media/u/Storage/photolib")

    def test_backup_target_on_linux_is_skipped(self):
        with mock.patch.object(db, "LOCATION", self.tmp / "loc.json"), mock.patch.dict(os.environ):
            os.environ.pop("PHOTOLIB_DATA", None)
            _library(self.tmp / "media/Shared")
            (self.tmp / "media/Shared/.photolib-target.json").write_text("{}")
            self.assertIsNone(db.find_root())
            _library(self.tmp / "mnt/data")
            self.assertEqual(db.find_root(), self.tmp / "mnt/data/photolib")


class RememberedFolder(Sandbox):
    """A library on any local path (not a drive) is opened again from library-location.json."""

    def test_local_folder_is_found_again(self):
        data = _library(self.tmp / "home/me/Pictures/lib")
        self.assertIsNone(db.find_root())
        self.assertTrue(db.remember(data, force=True))
        stored = json.loads(db.LOCATION.read_text())
        self.assertEqual(stored["data"], str(data))
        self.assertEqual(db.find_root(), data)

    def test_new_library_without_db_counts(self):
        data = _library(self.tmp / "home/lib", with_db=False)
        db.remember(data, force=True)
        self.assertEqual(db.find_root(), data)

    def test_backup_target_is_never_opened(self):
        data = _library(self.tmp / "home/copy")
        (data / ".photolib-target.json").write_text("{}")
        db.remember(data, force=True)
        self.assertIsNone(db.find_root())

    def test_env_override_wins_and_is_never_written(self):
        data = _library(self.tmp / "home/lib")
        os.environ["PHOTOLIB_DATA"] = str(self.tmp / "elsewhere")
        self.assertEqual(db.find_root(), (self.tmp / "elsewhere").resolve())
        self.assertFalse(db.remember(data, force=True))
        self.assertFalse(db.LOCATION.exists())

    def test_old_location_file_still_reads(self):
        data = _library(self.tmp / "Volumes/Storage")
        db.LOCATION.write_text(json.dumps({"data": "/gone/Storage/photolib", "drive": "Storage"}))
        self.assertEqual(db.find_root(), data)


class ChoiceBeatsAppFolder(Sandbox):
    """The app runs from <x>/photolib/app with a library next to it, and the user chose another one."""

    def setUp(self):
        super().setUp()
        self.here = _library(self.tmp / "Volumes/Drive")                    # Drive/photolib, next to the app
        mock.patch.object(db, "APP", self.here / "app").start()

    def test_no_choice_opens_the_library_next_to_the_app(self):
        self.assertEqual(db.find_root(), self.here)

    def test_chosen_library_wins_and_sticks(self):
        other = _library(self.tmp / "home/me/lib")
        self.assertTrue(db.remember(other, force=True))
        self.assertEqual(db.find_root(), other)

    def test_chosen_library_missing_waits_instead_of_opening_the_app_copy(self):
        other = _library(self.tmp / "Volumes/Other")
        self.assertTrue(db.remember(other, force=True))
        (self.tmp / "Volumes/Other").rename(self.tmp / "unplugged")
        self.assertIsNone(db.find_root())

    def test_choosing_the_app_copy_again_forgets_the_choice(self):
        other = _library(self.tmp / "home/me/lib")
        db.remember(other, force=True)
        self.assertFalse(db.remember(self.here))                            # a plain start never deletes it
        self.assertEqual(db.find_root(), other)
        self.assertTrue(db.remember(self.here, force=True))
        self.assertFalse(db.LOCATION.exists())
        self.assertEqual(db.find_root(), self.here)

    def test_server_found_root_is_not_forced(self):
        os.environ[db.FOUND_ENV] = str(self.here)
        self.assertEqual(db.find_root(), self.here.resolve())
        self.assertFalse(storage._forced())
        other = _library(self.tmp / "home/me/lib")
        self.assertEqual(storage.resolve(str(other)), (other, False))


class ModelsNextToTheApp(Sandbox):
    """Setup without a library downloads next to app/; each model is looked up in the library first."""

    def setUp(self):
        super().setUp()
        self.lib = _library(self.tmp / "Volumes/Drive")
        self.home = self.tmp / "home/photolib"
        mock.patch.object(db, "ROOT", self.lib).start()
        mock.patch.object(db, "APP", self.home / "app").start()

    def put(self, base, name, probe):
        p = base / "models" / name / probe
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")

    def test_per_model_lookup(self):
        from photolib import clip, faces
        self.assertEqual(db.asset_dir("models", "buffalo_l", "det_10g.onnx"), self.lib / "models/buffalo_l")
        self.put(self.home, "buffalo_l", "det_10g.onnx")
        self.put(self.home, "buffalo_l", "w600k_r50.onnx")
        self.put(self.lib, "mobileclip-s2", "onnx/vision_model.onnx")
        self.put(self.home, "mobileclip-s2", "onnx/vision_model.onnx")
        self.put(self.home, "clip-vit-b32", "onnx/vision_model.onnx")
        self.assertEqual(faces.model_dir(), self.home / "models/buffalo_l")
        self.assertTrue(faces.has_models())
        self.assertEqual(clip.model_dir("mobileclip-s2"), self.lib / "models/mobileclip-s2")     # library first
        self.assertEqual(clip.model_dir("clip-vit-b32"), self.home / "models/clip-vit-b32")
        self.assertTrue(clip.has_model_files("clip-vit-b32"))
        (self.lib / "models/buffalo_l").mkdir(parents=True)                    # a half download in the library
        (self.lib / "models/buffalo_l/det_10g.onnx.part").write_bytes(b"x")
        self.assertEqual(faces.model_dir(), self.home / "models/buffalo_l")


class MirrorWithoutSnapshot(Sandbox):
    """A mirror synced before any snapshot existed: no database and no config.json, only photos and the marker."""

    def test_promoted_without_a_database(self):
        t = self.tmp / "Volumes/Backup"
        (t / "Photos/2020").mkdir(parents=True)
        (t / "photolib").mkdir()
        (t / ".photolib-target.json").write_text(json.dumps({"id": "abc", "kind": "mirror"}))
        with self.assertRaises(storage.NeedsConfirm) as e:
            storage.resolve(str(t))
        self.assertIsNone(e.exception.info["snapshot_at"])
        self.assertEqual(e.exception.info["lib_dir"], "Photos")
        data, _ = storage.resolve(str(t), promote_ok=True)
        self.assertEqual(data, t / "photolib")
        self.assertFalse((data / "library.db").exists())                 # made empty by the server; rescan fills it
        c = json.loads((data / "config.json").read_text())
        self.assertEqual((c["lib_dir"], c["targets"]), ("Photos", []))
        self.assertTrue(db.is_library(data))

    def test_unknown_photo_folder_is_refused(self):
        t = self.tmp / "Volumes/Backup"
        for n in ("A", "B"):
            (t / n).mkdir(parents=True)
        (t / ".photolib-target.json").write_text(json.dumps({"id": "abc", "kind": "mirror"}))
        with self.assertRaises(storage.StorageError) as e:
            storage.resolve(str(t), promote_ok=True)
        self.assertIn("no photo folder", str(e.exception))
        self.assertTrue((t / ".photolib-target.json").is_file())


class Resolve(Sandbox):
    def test_volume_holding_photolib(self):
        data = _library(self.tmp / "Volumes/Storage")
        self.assertEqual(storage.resolve(str(self.tmp / "Volumes/Storage")), (data, False))
        self.assertEqual(storage.resolve(str(data)), (data, False))

    def test_create_new_library(self):
        folder = self.tmp / "home/New"
        folder.mkdir(parents=True)
        with self.assertRaisesRegex(storage.StorageError, "no photo library"):
            storage.resolve(str(folder))
        root, created = storage.resolve(str(folder), create=True)
        self.assertEqual((root, created), (folder / "photolib", True))
        self.assertEqual(json.loads((root / "config.json").read_text())["lib_dir"], "Photos")
        self.assertTrue((folder / "Photos/Inbox").is_dir())
        self.assertEqual(storage.resolve(str(folder)), (root, False))        # now an existing library

    def test_refusals(self):
        (self.tmp / "Volumes/Backup/photolib").mkdir(parents=True)
        (self.tmp / "Volumes/Backup/.photolib-target.json").write_text("{}")
        for path, msg in (("", "choose a folder"), ("relative/x", "full path"),
                          (str(self.tmp / "nope"), "doesn't exist"),
                          (str(self.tmp / "Volumes"), "disk list"),
                          (str(self.tmp / "Volumes/Backup"), "backup copy"),
                          (str(db.APP), "app's own code")):
            with self.subTest(path=path), self.assertRaisesRegex(storage.StorageError, msg):
                storage.resolve(path, create=True)

    def test_env_override_refuses(self):
        _library(self.tmp / "Volumes/Storage")
        os.environ["PHOTOLIB_DATA"] = "/somewhere"
        with self.assertRaisesRegex(storage.StorageError, "PHOTOLIB_DATA"):
            storage.select(str(self.tmp / "Volumes/Storage"))

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "POSIX permissions (root ignores them)")
    def test_read_only_folder(self):
        folder = self.tmp / "ro"
        folder.mkdir()
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        with self.assertRaisesRegex(storage.StorageError, "can't write"):
            storage.resolve(str(folder), create=True)

    def test_select_remembers(self):
        data = _library(self.tmp / "Volumes/Storage")
        self.assertEqual(storage.select(str(self.tmp / "Volumes/Storage")), {"root": str(data), "created": False})
        self.assertEqual(json.loads(db.LOCATION.read_text())["subpath"], "photolib")

    def test_browse_marks_libraries(self):
        _library(self.tmp / "Volumes/Storage")
        (self.tmp / "Volumes/Empty").mkdir()
        j = storage.browse(str(self.tmp / "Volumes"))
        marks = {d["name"]: (d["has_db"], d["has_photolib_subdir"]) for d in j["dirs"]}
        self.assertEqual(marks["Storage"], (False, True))
        self.assertEqual(marks["Empty"], (False, False))
        self.assertIn("Storage", [r["name"] for r in j["roots"]])
        self.assertTrue(storage.browse(str(self.tmp / "Volumes/Storage/photolib"))["here"]["has_db"])


class InitLibrary(unittest.TestCase):
    def test_keeps_an_existing_config(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "photolib"
            install.init_library(root)
            (root / "config.json").write_text(json.dumps({"lib_dir": "Mine"}))
            self.assertEqual(install.init_library(root), {"lib_dir": "Mine"})


class Opener(unittest.TestCase):
    def setUp(self):
        self.calls = []
        mock.patch.object(opener.subprocess, "run", side_effect=self._run).start()
        mock.patch.object(opener.subprocess, "Popen", side_effect=lambda cmd, **k: self.calls.append(cmd)).start()
        mock.patch.dict(os.environ).start()
        self.addCleanup(mock.patch.stopall)
        for k in ("DISPLAY", "WAYLAND_DISPLAY"):
            os.environ.pop(k, None)
        self.dbus_ok = True

    def _run(self, cmd, **kw):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0 if (cmd[0] not in ("gdbus", "dbus-send") or self.dbus_ok) else 1)

    def which(self, *have):
        mock.patch.object(opener.shutil, "which", lambda n: f"/usr/bin/{n}" if n in have else None).start()

    def test_darwin(self):
        mock.patch.object(opener.sys, "platform", "darwin").start()
        self.assertTrue(opener.available())
        self.assertEqual(opener.file_manager(), "Finder")
        opener.open_path("/x")
        opener.reveal("/x/a.jpg")
        self.assertTrue(opener.open_url("http://127.0.0.1:1/"))
        self.assertEqual(self.calls, [["open", "/x"], ["open", "-R", "/x/a.jpg"], ["open", "http://127.0.0.1:1/"]])

    def test_linux_headless(self):
        mock.patch.object(opener.sys, "platform", "linux").start()
        self.which("xdg-open", "gdbus")
        self.assertFalse(opener.available())
        self.assertEqual(opener.file_manager(), "Files")
        self.assertFalse(opener.open_url("http://x/"))
        with self.assertRaises(OSError):
            opener.reveal("/x/a.jpg")
        with self.assertRaises(OSError):
            opener.open_path("/x")
        self.assertEqual(self.calls, [])

    def test_linux_desktop_reveal_over_dbus(self):
        mock.patch.object(opener.sys, "platform", "linux").start()
        os.environ["WAYLAND_DISPLAY"] = "wayland-0"
        self.which("xdg-open", "gdbus")
        self.assertTrue(opener.available())
        opener.reveal("/x/a b.jpg")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][:3], ["gdbus", "call", "--session"])
        self.assertIn(f"['{Path('/x/a b.jpg').absolute().as_uri()}']", self.calls[0])   # file:///x/a%20b.jpg

    def test_linux_desktop_falls_back_to_the_folder(self):
        mock.patch.object(opener.sys, "platform", "linux").start()
        os.environ["DISPLAY"] = ":0"
        self.which("xdg-open", "dbus-send")
        self.dbus_ok = False                                           # no FileManager1 service
        opener.reveal("/x/a.jpg")
        self.assertEqual(self.calls[0][0], "dbus-send")
        self.assertEqual(self.calls[-1], ["xdg-open", "/x"])
        self.assertTrue(opener.open_url("http://x/"))
        self.assertEqual(self.calls[-1], ["xdg-open", "http://x/"])


class PickerHTTP(test_storage.Storage):
    """The waiting page's picker, against a real server: no PHOTOLIB_DATA, drives from a sandbox folder."""

    def setUp(self):
        super().setUp()
        self.env.pop("PHOTOLIB_DATA")
        (self.sb / "Volumes").mkdir()
        self.env["PHOTOLIB_TEST_DRIVES"] = str(self.sb / "Volumes")

    def test_waiting_page_browses_and_selects_existing_library(self):
        self.make_drive()                                              # sb/drive/photolib + Photos/
        self.start()
        code, st = self.get("/api/storage")
        self.assertEqual((st["state"], st["remembered"], st["forced"]), ("missing", False, False))
        self.assertIn(st["platform"]["os"], ("darwin", "linux", "win32"))
        code, j = self.get("/api/storage/browse?path=" + str(self.sb))
        self.assertEqual(code, 200)
        self.assertTrue({d["name"]: d for d in j["dirs"]}["drive"]["has_photolib_subdir"])
        code, j = self.post("/api/storage/select", {"path": str(self.sb / "nope")})
        self.assertEqual(code, 400)
        code, j = self.post("/api/storage/select", {"path": str(self.drive)})
        self.assertEqual((code, Path(j["root"])), (200, self.data.resolve()))
        self.wait_for(lambda: self.get("/api/storage")[1]["state"] == "online", "library did not open")
        self.assertEqual(json.loads((self.sb / "mac/library-location.json").read_text())["data"], str(self.data.resolve()))

    def test_create_new_library_from_the_picker(self):
        folder = self.sb / "Volumes/Fresh"
        folder.mkdir()
        self.start()
        code, j = self.post("/api/storage/select", {"path": str(folder)})
        self.assertEqual(code, 400)
        self.assertIn("Create", j["error"])
        code, j = self.post("/api/storage/select", {"path": str(folder), "create": True})
        self.assertEqual((code, j["created"]), (200, True))
        self.wait_for(lambda: self.get("/api/storage")[1]["state"] == "online", "new library did not open")
        self.assertTrue((folder / "photolib/library.db").is_file())

    def test_backup_target_and_cross_site_are_refused(self):
        target = self.sb / "Volumes/Backup"
        _library(target)
        (target / ".photolib-target.json").write_text("{}")
        self.start()
        code, j = self.post("/api/storage/select", {"path": str(target)})
        self.assertEqual(code, 400)
        self.assertIn("backup", j["error"])
        import urllib.error
        import urllib.request
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/storage/select",
                                     json.dumps({"path": str(self.drive)}).encode(),
                                     {"Content-Type": "application/json", "Origin": "http://evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=3)
        self.assertIn(e.exception.code, (403, 503))
        self.assertFalse((self.sb / "mac/library-location.json").exists())

    def test_first_start_creates_library_next_to_the_app(self):
        self.start()
        st = self.get("/api/storage")[1]
        self.assertEqual((st["state"], st["first"]), ("missing", True))
        home = Path(st["home"])
        self.assertEqual(home.resolve(), (self.sb / "mac").resolve())
        roots = self.get("/api/storage/browse?path=")[1]["roots"]
        self.assertEqual((roots[0]["name"], Path(roots[0]["path"]).resolve()), ("Next to the app", home.resolve()))
        code, j = self.post("/api/storage/select", {"path": str(home), "create": True})
        self.assertEqual((code, j["created"]), (200, True))
        self.wait_for(lambda: self.get("/api/storage")[1]["state"] == "online", "new library did not open")
        st = self.get("/api/storage")[1]
        self.assertFalse(st["first"])
        self.assertTrue((Path(st["path"]) / "library.db").is_file())

    def test_mirror_needs_a_yes_then_opens(self):
        t = self.sb / "Volumes/Backup"
        data = _library(t)
        (data / "library.db").unlink()
        (data / "snapshots").mkdir()
        (data / "snapshots/library.db").touch()
        (t / ".photolib-target.json").write_text(json.dumps({"id": "abc", "kind": "mirror"}))
        self.start()
        code, j = self.post("/api/storage/select", {"path": str(t)})
        self.assertEqual((code, j["confirm"], j["backup"]["kind"]), (409, "promote", "mirror"))
        self.assertTrue((t / ".photolib-target.json").is_file())             # nothing changed without the yes
        code, j = self.post("/api/storage/select", {"path": str(t), "promote": True})
        self.assertEqual((code, Path(j["root"]).resolve()), (200, data.resolve()))
        self.wait_for(lambda: self.get("/api/storage")[1]["state"] == "online", "promoted mirror did not open")
        self.assertFalse((t / ".photolib-target.json").exists())

    def test_switch_library_while_one_is_open(self):
        a, b = _library(self.sb / "Volumes/A"), _library(self.sb / "Volumes/B")
        self.start()
        self.wait_for(lambda: self.get("/api/storage")[1]["state"] == "online", "library did not open")
        st = self.get("/api/storage")[1]
        self.assertEqual((Path(st["path"]).resolve(), st["forced"]), (a.resolve(), False))
        self.assertFalse(self.get("/api/storage/browse?path=" + str(self.sb))[1]["forced"])
        code, j = self.post("/api/storage/select", {"path": str(b.parent)})
        self.assertEqual((code, Path(j["root"]).resolve()), (200, b.resolve()))
        self.wait_for(lambda: (lambda s: s["state"] == "online" and Path(s["path"]).resolve() == b.resolve())(
            self.get("/api/storage")[1] or {"state": None}), "did not switch to B")
        self.assertEqual(Path(json.loads((self.sb / "mac/library-location.json").read_text())["data"]).resolve(),
                         b.resolve())

    def test_forced_by_env(self):
        self.env["PHOTOLIB_DATA"] = str(self.data)                     # missing drive, fixed by the env
        self.make_drive()
        (self.data / "config.json").rename(self.sb / "cfg")            # so it waits
        self.start()
        self.assertTrue(self.get("/api/storage")[1]["forced"])
        code, j = self.post("/api/storage/select", {"path": str(self.drive)})
        self.assertEqual(code, 400)
        self.assertIn("PHOTOLIB_DATA", j["error"])


for _n in [n for n in vars(test_storage.Storage) if n.startswith("test_")]:
    setattr(PickerHTTP, _n, None)                       # run in test_storage, not again here


class PhoneNeverSelects(unittest.TestCase):
    def test_phone_session_is_refused(self):
        from photolib import server
        sent = []
        fake = mock.Mock(SESSION="phone")
        fake.send_err = lambda code, msg=None: sent.append(code)
        server.Handler._storage_select(fake, {"path": "/"})
        self.assertEqual(sent, [403])


if __name__ == "__main__":
    unittest.main()
