"""Runtime zips (photolib.runtimezip): Python + packages per platform for an offline setup. Packing follows links and
keeps modes; vendor/<tag> comes from a zip only when its stamp is this Python's and these requirements'; downloads
are kept in runtime-zips/; setup.command unpacks runtime/<tag> before any Python exists."""
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

import legacy_config  # noqa: F401  (test sandbox, as the other tests)
from photolib import launch, runtimezip

APP = Path(__file__).resolve().parents[1]
TAG = launch.platform_tag()


def fake_runtime(base, tag=TAG, stamp="abc 3.12.0 x y"):
    """runtime/<tag> (a python3 that is this Python, by a link where links work) + vendor/<tag> with a stamp."""
    rt, vendor = base / "runtime" / tag, base / "vendor" / tag
    (rt / "bin").mkdir(parents=True)
    (rt / "lib").mkdir()
    (rt / "lib/os.py").write_text("# stdlib stand-in\n")
    exe = rt / "bin/python3.12"
    exe.write_text(f"#!/bin/sh\nexec '{sys.executable}' \"$@\"\n")
    exe.chmod(0o755)
    if os.name != "nt":
        os.symlink("python3.12", rt / "bin/python3")
    (vendor / "pkg").mkdir(parents=True)
    (vendor / "pkg/__init__.py").write_text("X = 1\n")
    (vendor / runtimezip.STAMP).write_text(stamp + "\n")
    return rt, vendor


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="photolib-rtzip-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.req = self.tmp / "requirements.txt"
        self.req.write_bytes(b"pillow>=11\nnumpy>=2\n")
        self.rid = hashlib.sha256(self.req.read_bytes()).hexdigest()[:12]

    def pack(self, stamp="abc 3.12.0 x y"):
        src = self.tmp / "src"
        fake_runtime(src, stamp=stamp)
        with mock.patch("builtins.print"):
            return runtimezip.pack(src, TAG, self.req, self.tmp / "dist")


class Pack(Base):
    def test_rid_and_names(self):
        self.assertEqual(runtimezip.rid(self.req), self.rid)
        self.assertEqual(runtimezip.zip_name("windows-x64", self.rid), f"photolib-runtime-windows-x64-{self.rid}.zip")
        self.assertEqual(runtimezip.release_url("linux-x64", "r1"),
                         f"https://github.com/{runtimezip.REPO}/releases/download/runtime-r1/"
                         "photolib-runtime-linux-x64-r1.zip")

    @unittest.skipIf(os.name == "nt", "sha256sum / shasum")
    def test_rid_is_what_setup_command_computes(self):
        tool = shutil.which("sha256sum") and ["sha256sum"] or ["shasum", "-a", "256"]
        out = subprocess.run([*tool, str(APP / "requirements.txt")], capture_output=True, text=True).stdout
        self.assertEqual(out[:12], runtimezip.rid(APP / "requirements.txt"))

    def test_requirements_are_lf_in_git(self):
        """The rid is a hash of the bytes: a CRLF checkout on Windows would name other zips."""
        self.assertIn("requirements.txt text eol=lf", (APP / ".gitattributes").read_text())
        self.assertNotIn(b"\r", (APP / "requirements.txt").read_bytes())

    def test_pack_follows_links_and_keeps_modes(self):
        out = self.pack()
        self.assertEqual(out.name, f"photolib-runtime-{TAG}-{self.rid}.zip")
        with zipfile.ZipFile(out) as z:
            names = set(z.namelist())
            self.assertIn(f"runtime/{TAG}/bin/python3.12", names)
            self.assertIn(f"vendor/{TAG}/pkg/__init__.py", names)
            self.assertIn(f"vendor/{TAG}/{runtimezip.STAMP}", names)
            for i in z.infolist():
                self.assertFalse(stat.S_ISLNK(i.external_attr >> 16), i.filename)
            if os.name != "nt":
                self.assertIn(f"runtime/{TAG}/bin/python3", names)            # the link, as a plain file
                self.assertEqual(z.read(f"runtime/{TAG}/bin/python3"), z.read(f"runtime/{TAG}/bin/python3.12"))
                self.assertTrue((z.getinfo(f"runtime/{TAG}/bin/python3").external_attr >> 16) & 0o100)
            meta = json.loads(z.read("runtime.json"))
        self.assertEqual((meta["tag"], meta["rid"], meta["stamp"]), (TAG, self.rid, "abc 3.12.0 x y"))
        self.assertEqual(runtimezip.zip_stamp(out, TAG), "abc 3.12.0 x y")
        self.assertIsNone(runtimezip.zip_stamp(out, "other-tag"))

    def test_pack_needs_both_folders_and_the_stamp(self):
        src = self.tmp / "src"
        _, vendor = fake_runtime(src)
        (vendor / runtimezip.STAMP).unlink()
        with self.assertRaises(SystemExit):
            runtimezip.pack(src, TAG, self.req, self.tmp / "dist")
        shutil.rmtree(vendor)
        with self.assertRaises(SystemExit):
            runtimezip.pack(src, TAG, self.req, self.tmp / "dist")

    def test_extract_vendor_replaces_the_old_one(self):
        out = self.pack()
        base = self.tmp / "drive"
        old = base / "vendor" / TAG
        (old / "stale").mkdir(parents=True)
        got = runtimezip.extract_vendor(out, base, TAG, say=lambda *a: None)
        self.assertEqual(got, old)
        self.assertFalse((old / "stale").exists())
        self.assertEqual((old / "pkg/__init__.py").read_text(), "X = 1\n")
        self.assertEqual(sorted(p.name for p in (base / "vendor").iterdir()), [TAG])   # no temp or old folder left
        self.assertFalse((base / "runtime").exists())                                    # runtime/ is setup's

    def test_unsafe_zip_writes_nothing(self):
        bad = self.tmp / "bad.zip"
        names = [f"vendor/{TAG}/../../evil.py", f"vendor/{TAG}/C:/x.py"]
        if os.name != "nt":                         # Windows' zipfile reads "\\" as "/": a plain subfolder there
            names.append(f"vendor/{TAG}/a\\b.py")
        for name in names:
            with zipfile.ZipFile(bad, "w") as z:
                z.writestr(f"vendor/{TAG}/ok.py", "")
                z.writestr(name, "")
            base = self.tmp / "drive"
            self.assertIsNone(runtimezip.extract_vendor(bad, base, TAG, say=lambda *a: None))
            self.assertFalse((base / "vendor" / TAG).exists())
            self.assertFalse((self.tmp / "evil.py").exists())
        with zipfile.ZipFile(bad, "w") as z:
            info = zipfile.ZipInfo(f"vendor/{TAG}/link")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, "/etc/passwd")
        self.assertIsNone(runtimezip.extract_vendor(bad, self.tmp / "drive", TAG, say=lambda *a: None))


class FromZip(Base):
    """launch.install_packages takes vendor/<tag> from a runtime zip: kept one first, then the release, then pip."""

    def drive(self):
        base = self.tmp / "drive"
        (base / "app").mkdir(parents=True)
        shutil.copy2(self.req, base / "app/requirements.txt")
        return base

    def install(self, base, opener, pip_ok=False):
        def run(cmd, *a, **k):
            if "pip" in cmd:
                if not pip_ok:
                    raise AssertionError(f"pip ran: {cmd}")
                if "--target" in cmd:                                       # what pip would install
                    target = Path(cmd[cmd.index("--target") + 1])
                    (target / "pkg").mkdir(parents=True, exist_ok=True)
                    (target / "pkg/__init__.py").write_text("X = 2\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        said = []
        imports = lambda v: (Path(v) / "pkg/__init__.py").is_file()        # noqa: E731
        with mock.patch.object(launch, "_imports_ok", imports), mock.patch.object(launch.subprocess, "run", run):
            got = launch.install_packages(base, base / "app", say=said.append, opener=opener)
        return got, said

    def no_net(self, *a, **k):
        raise AssertionError("network used")

    def test_kept_zip_is_used_offline(self):
        base = self.drive()
        want = launch._stamp(base / "app/requirements.txt")
        out = self.pack(stamp=want)
        (base / runtimezip.ZIP_DIR).mkdir()
        shutil.copy2(out, base / runtimezip.ZIP_DIR / out.name)
        got, said = self.install(base, self.no_net)
        self.assertEqual(got, base / "vendor" / TAG)
        self.assertEqual((got / runtimezip.STAMP).read_text().strip(), want)
        self.assertTrue(any("from" in s and out.name in s for s in said), said)
        got, said = self.install(base, self.no_net)                       # again: the stamp matches, kept
        self.assertIn("(kept)", said[-1])

    def test_zip_for_another_python_is_not_used(self):
        base = self.drive()
        out = self.pack(stamp="xyz 3.11.0 other cpu")
        (base / runtimezip.ZIP_DIR).mkdir()
        shutil.copy2(out, base / runtimezip.ZIP_DIR / out.name)
        with mock.patch.dict(os.environ, {"PHOTOLIB_NO_RUNTIME_DOWNLOAD": "1"}):
            got, said = self.install(base, self.no_net, pip_ok=True)
        self.assertTrue(any("another Python" in s for s in said), said)
        self.assertTrue(any("installing requirements.txt" in s for s in said), said)

    def test_downloaded_and_kept(self):
        base = self.drive()
        want = launch._stamp(base / "app/requirements.txt")
        data = self.pack(stamp=want).read_bytes()
        urls = []

        def opener(req, timeout=None):
            urls.append(req.full_url)
            return io.BytesIO(data)
        with mock.patch.dict(os.environ, {"PHOTOLIB_RUNTIME_URL": "https://example.test/dl/"}):
            got, _ = self.install(base, opener)
        self.assertEqual(urls, [f"https://example.test/dl/runtime-{self.rid}/photolib-runtime-{TAG}-{self.rid}.zip"])
        self.assertEqual(got, base / "vendor" / TAG)
        kept = base / runtimezip.ZIP_DIR / f"photolib-runtime-{TAG}-{self.rid}.zip"
        self.assertEqual(kept.read_bytes(), data)                          # for the next computer, offline
        self.assertEqual([p.name for p in kept.parent.iterdir()], [kept.name])

    def test_not_published_or_offline_means_pip(self):
        base = self.drive()
        for err in (urllib.error.HTTPError("u", 404, "Not Found", {}, None), urllib.error.URLError("offline")):
            def opener(req, timeout=None, err=err):
                raise err
            got, said = self.install(base, opener, pip_ok=True)
            self.assertTrue(any("installing requirements.txt" in s for s in said), said)
            self.assertEqual(list(base.glob(f"{runtimezip.ZIP_DIR}/*")), [])   # nothing half-downloaded
            shutil.rmtree(base / "vendor")

    def test_damaged_download_is_dropped(self):
        base = self.drive()
        got, said = self.install(base, lambda req, timeout=None: io.BytesIO(b"not a zip"), pip_ok=True)
        self.assertTrue(any("download failed" in s for s in said), said)
        self.assertEqual(list((base / runtimezip.ZIP_DIR).iterdir()), [])


@unittest.skipIf(os.name == "nt", "bash setup.command")
class SetupCommand(Base):
    """setup.command makes runtime/<tag> (and vendor/<tag>, when missing) from a kept runtime zip, with no network."""

    def test_runtime_from_kept_zip(self):
        out = self.pack()
        base = self.tmp / "photolib"
        app = base / "app"
        shutil.copytree(APP / "photolib", app / "photolib", ignore=shutil.ignore_patterns("__pycache__"))
        for f in ("setup.command", "run.command", "setup.example.json"):
            shutil.copy2(APP / f, app / f)
        shutil.copy2(self.req, app / "requirements.txt")
        (base / runtimezip.ZIP_DIR).mkdir()
        shutil.copy2(out, base / runtimezip.ZIP_DIR / out.name)
        env = {**os.environ, "PHOTOLIB_SETUP_STOP_AFTER": "runtime", "PHOTOLIB_NO_RUNTIME_DOWNLOAD": "1",
               "PATH": "/usr/bin:/bin"}                                    # no python3.12 from PATH to fall back on
        env.pop("PHOTOLIB_DATA", None)
        r = subprocess.run(["/bin/bash", str(app / "setup.command")], cwd=self.tmp, env=env, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("unpacking", r.stdout)
        py = base / "runtime" / TAG / "bin/python3"
        self.assertTrue(py.is_file() and not py.is_symlink() and os.access(py, os.X_OK))
        self.assertEqual((base / "vendor" / TAG / "pkg/__init__.py").read_text(), "X = 1\n")
        self.assertEqual(sorted(p.name for p in (base / "runtime").iterdir()), [TAG])   # no .unzip left
        self.assertTrue((base / runtimezip.ZIP_DIR / out.name).is_file())              # kept for next time
        r = subprocess.run(["/bin/bash", str(app / "setup.command")], cwd=self.tmp, env=env, capture_output=True,
                           text=True, timeout=60)
        self.assertIn("(kept)", r.stdout)


if __name__ == "__main__":
    unittest.main()
