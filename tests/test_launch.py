"""photolib.launch: starts the server again on a restart code, passes the reason, ends with the final code."""
import platform
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import legacy_config  # noqa: F401  (test sandbox, as the other tests)
from photolib import launch


class Loop(unittest.TestCase):
    def run_with(self, codes):
        seen = []

        def popen(cmd, env):
            seen.append((cmd, env.get("PHOTOLIB_RESTART"), env.get("PHOTOLIB_LAUNCHER_PID")))
            return mock.Mock(wait=mock.Mock(return_value=codes[len(seen) - 1]), poll=mock.Mock(return_value=0))

        with mock.patch.object(launch.subprocess, "Popen", popen), mock.patch.object(launch, "_ignore_interrupts"):
            code = launch.main(["--no-browser"])
        return code, seen

    def test_restarts_with_reason_then_exits(self):
        code, seen = self.run_with([75, 76, 0])
        self.assertEqual(code, 0)
        self.assertEqual([r for _, r, _ in seen], [None, "lost", "found"])
        self.assertTrue(all(cmd[-3:] == ["-m", "photolib.server", "--no-browser"] for cmd, _, _ in seen))
        self.assertEqual(len({pid for _, _, pid in seen}), 1)

    def test_other_codes_end_the_loop(self):
        for c in (1, 130, -9):
            self.assertEqual(self.run_with([c])[0], c)

    def test_codes_match_the_server(self):
        self.assertEqual(launch.RESTART_CODE, {"lost": 75, "found": 76})


class Folders(unittest.TestCase):
    def test_platform_tag(self):
        for system, machine, tag in (("Darwin", "arm64", "macos-arm64"), ("Darwin", "x86_64", "macos-x64"),
                                     ("Linux", "x86_64", "linux-x64"), ("Linux", "aarch64", "linux-arm64"),
                                     ("Windows", "AMD64", "windows-x64"), ("Windows", "ARM64", "windows-arm64")):
            self.assertEqual(launch.platform_tag(system, machine), tag)

    def test_vendor_dir(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            own = base / "vendor" / launch.platform_tag()
            self.assertEqual(launch.vendor_dir(base), own)                     # nothing yet: per platform
            (base / "vendor").mkdir()
            stamp = base / "vendor/.photolib-requirements"
            stamp.write_text(f"abc 3.12.0 {sys.platform} {platform.machine()}\n")
            self.assertEqual(launch.vendor_dir(base), base / "vendor")         # the flat one is this platform's
            stamp.write_text("abc 3.12.0 someos othercpu\n")
            self.assertEqual(launch.vendor_dir(base), own)                     # another platform's: left alone
            own.mkdir()
            stamp.write_text(f"abc 3.12.0 {sys.platform} {platform.machine()}\n")
            self.assertEqual(launch.vendor_dir(base), own)                     # once made, it wins

    def test_path_args_are_made_absolute(self):
        cwd = Path(tempfile.gettempdir()).resolve()
        absolute = str(cwd / "x.json")
        got = launch.absolute_path_args(["--config", "a.json", "--bundle=b.zip", "--jobs", "2",
                                         "--config", absolute, "c.json"], cwd)
        self.assertEqual(got, ["--config", str(cwd / "a.json"), f"--bundle={cwd / 'b.zip'}", "--jobs", "2",
                               "--config", absolute, "c.json"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
