"""Run the server and start it again when it asks to: `python -m photolib.launch [server args]`.
`python -m photolib.launch setup [install args]` is setup's part that needs Python (see setup_main).

The server restarts itself whenever the library drive goes or comes back, so nothing from the old drive is reused
(server.storage_watch). On macOS/Linux it could replace itself with os.execve; on Windows execve starts a *new*
process while the old one still holds the port. So the server exits with a restart code and this loop starts a fresh
one, in the same terminal, on the same port.

Ctrl-C reaches the server too (same console); this loop ignores it and just waits for the server to finish.
"""
import hashlib
import os
import platform
import shutil
import signal
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import runtimezip

RESTART_CODES = {75: "lost", 76: "found"}       # server._restart; anything else is the final exit code
RESTART_CODE = {v: k for k, v in RESTART_CODES.items()}


def _ignore_interrupts():
    for name in ("SIGINT", "SIGBREAK", "SIGHUP", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, signal.SIG_IGN if name in ("SIGINT", "SIGBREAK") else _pass_on)
            except (OSError, ValueError):
                pass


_child = None


def _pass_on(signum, frame=None):
    """SIGTERM / SIGHUP to the launcher: hand it to the server, which stops gracefully."""
    if _child is not None and _child.poll() is None:
        try:
            _child.send_signal(signum)
        except OSError:
            pass


# ---------- where Python and its packages live ----------
# One drive may be used from macOS, Linux and Windows, so runtime/ and vendor/ have one folder per platform:
# runtime/<tag>, vendor/<tag>. The older flat runtime/ and vendor/ are still used where they work.
APP = Path(__file__).resolve().parent.parent
BASE = APP.parent
REQUIRED_IMPORTS = "import PIL, pillow_heif, numpy, onnxruntime"


def _say(*a):
    print(*a, flush=True)                       # before pip's own output, not after it


def platform_tag(system=None, machine=None):
    """macos-arm64, linux-x64, windows-x64 ... the same names setup.command and setup.bat compute."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    os_name = {"darwin": "macos", "windows": "windows"}.get(system, system)
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64"}.get(machine, machine)
    return f"{os_name}-{arch}"


def _stamp(requirements):
    return " ".join((hashlib.sha256(Path(requirements).read_bytes()).hexdigest(), platform.python_version(),
                     sys.platform, platform.machine()))


def _imports_ok(vendor):
    env = {**os.environ, "PYTHONPATH": str(vendor), "PYTHONNOUSERSITE": "1"}
    return subprocess.run([sys.executable, "-c", REQUIRED_IMPORTS], env=env, capture_output=True).returncode == 0


def vendor_dir(base=BASE):
    """Where this platform's packages go: the flat vendor/ if it is this platform's (its stamp says so, or it
    has no stamp but imports here: made before per-platform folders), else vendor/<tag>."""
    flat, own = base / "vendor", base / "vendor" / platform_tag()
    if own.is_dir():
        return own
    try:
        words = (flat / ".photolib-requirements").read_text().split()
    except OSError:
        words = None
    if words is not None and words[2:4] == [sys.platform, platform.machine()]:
        return flat
    if words is None and flat.is_dir() and any(p.name != platform_tag() for p in flat.iterdir()) and _imports_ok(flat):
        return flat
    return own


def install_packages(base=BASE, app=APP, say=_say, opener=urllib.request.urlopen):
    vendor = vendor_dir(base)
    req = app / "requirements.txt"
    stamp_file, want = vendor / ".photolib-requirements", _stamp(req)
    try:
        have = stamp_file.read_text().strip()
    except OSError:
        have = ""
    if have == want and _imports_ok(vendor):
        say(f"Packages: in {vendor} (kept)")
        return vendor
    if not have and _imports_ok(vendor):
        stamp_file.write_text(want + "\n")
        say(f"Packages: in {vendor} (kept; stamp written)")
        return vendor
    # A runtime zip (runtime-zips/ next to app/, else the release) for these requirements and this Python: no pip.
    got = runtimezip.vendor_from_zip(base, platform_tag(), req, want, opener=opener, say=say)
    if got and _imports_ok(got):
        return got
    say(f"Packages: installing requirements.txt into {vendor} ...")
    vendor.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONNOUSERSITE": "1"}
    if subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode != 0:
        subprocess.run([sys.executable, "-m", "ensurepip", "--default-pip"], capture_output=True)
    if subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode == 0:
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--upgrade",
               "--target", str(vendor), "-r", str(req)]
    else:
        uv = shutil.which("uv") or next((str(p) for p in (base / "tools/uv/uv", base / "tools/uv/uv.exe")
                                         if p.is_file()), None)
        if not uv:
            raise SystemExit(f"photolib setup: {sys.executable} has no pip, and no uv was found")
        cmd = [uv, "pip", "install", "--python", sys.executable, "--target", str(vendor), "-r", str(req)]
    if subprocess.run(cmd, env=env).returncode != 0:
        raise SystemExit("photolib setup: installing the packages failed (see above)")
    if not _imports_ok(vendor):
        env = {**os.environ, "PYTHONPATH": str(vendor), "PYTHONNOUSERSITE": "1"}
        err = subprocess.run([sys.executable, "-c", REQUIRED_IMPORTS], env=env, capture_output=True, text=True).stderr
        hint = ""
        if sys.platform == "win32" and "DLL load failed" in err:
            hint = ("\n  A Windows library is missing. Install the Microsoft Visual C++ Redistributable (x64):"
                    "\n  https://aka.ms/vs/17/release/vc_redist.x64.exe  (or: winget install Microsoft.VCRedist.2015+.x64)"
                    "\n  then run setup again.")
        raise SystemExit(f"photolib setup: packages installed, but they don't import with {sys.executable}:\n"
                         f"{err.strip()}{hint}")
    stamp_file.write_text(want + "\n")
    return vendor


def check_ffmpeg(base=BASE, say=_say):
    if shutil.which("ffmpeg") or any((base / "bin" / n).is_file() for n in ("ffmpeg", "ffmpeg.exe")):
        say("ffmpeg: found")
        return True
    say("WARNING: ffmpeg not found: videos will have no thumbnails until it is installed (setup goes on).")
    say("  Mac: brew install ffmpeg    Ubuntu: sudo apt install ffmpeg    Windows: winget install Gyan.FFmpeg")
    return False


PATH_OPTIONS = ("--config", "--bundle", "--pack-bundle")


def absolute_path_args(args, cwd):
    """photolib.install runs in BASE: paths the user gave are relative to where setup was started."""
    out, want = [], False
    for a in args:
        if want and not Path(a).is_absolute():
            a = str(Path(cwd) / a)
        want = a in PATH_OPTIONS
        k, eq, v = a.partition("=")
        if eq and k in PATH_OPTIONS and not Path(v).is_absolute():
            a = f"{k}={Path(cwd) / v}"
        out.append(a)
    return out


def setup_main(args):
    """After setup.command / setup.bat made the Python this runs on: packages, ffmpeg, then photolib.install
    (config, downloads, first build) with the packages on the path."""
    vendor = install_packages()
    if os.environ.get("PHOTOLIB_SETUP_STOP_AFTER") == "packages":     # tests
        return 0
    check_ffmpeg()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(APP), str(vendor))), "PYTHONNOUSERSITE": "1",
           "PYTHONDONTWRITEBYTECODE": "1"}
    args = absolute_path_args(args, os.getcwd())
    return subprocess.run([sys.executable, "-m", "photolib.install", *args], env=env, cwd=str(BASE)).returncode


def main(argv=None):
    global _child
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["setup"]:
        return setup_main(args[1:])
    _ignore_interrupts()
    env = {**os.environ, "PHOTOLIB_LAUNCHER_PID": str(os.getpid())}
    env.pop("PHOTOLIB_RESTART", None)
    while True:
        _child = subprocess.Popen([sys.executable, "-m", "photolib.server", *args], env=env)
        code = _child.wait()
        reason = RESTART_CODES.get(code)
        if reason is None:
            return code
        env["PHOTOLIB_RESTART"] = reason


if __name__ == "__main__":
    sys.exit(main())
