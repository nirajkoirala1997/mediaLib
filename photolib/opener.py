"""Open a folder, show a file in its folder, or open a URL with the computer's own apps.

macOS: `open`, `open -R`. Linux: only with a desktop session (DISPLAY or WAYLAND_DISPLAY): `xdg-open`; a reveal asks
the file manager over D-Bus (org.freedesktop.FileManager1.ShowItems, via gdbus or dbus-send: GNOME Files, Dolphin,
Nemo, Thunar select the file) and falls back to opening the containing folder.
Windows: os.startfile; `explorer /select,` to reveal (explorer exits 1 even when it worked, so its exit code is
ignored).
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path


def _display():
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _linux_desktop():
    return _display() and bool(shutil.which("xdg-open"))


def _dbus_tools():
    return [t for t in ("gdbus", "dbus-send") if shutil.which(t)]


def file_manager():
    """The name people know the file manager by, for buttons ("Show in Finder")."""
    if sys.platform == "darwin":
        return "Finder"
    if sys.platform == "win32":
        return "File Explorer"
    return "Files"


def _show_items(path):
    """Ask the desktop's file manager to select `path`. True if one answered."""
    uri = Path(path).absolute().as_uri()
    for tool in _dbus_tools():
        if tool == "gdbus":
            cmd = ["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                   "--object-path", "/org/freedesktop/FileManager1",
                   "--method", "org.freedesktop.FileManager1.ShowItems", f"['{uri}']", ""]
        else:
            cmd = ["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.FileManager1",
                   "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1.ShowItems",
                   f"array:string:{uri}", "string:"]
        try:
            if subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def available():
    """Whether this computer can open things for the user (a headless Ubuntu server can't)."""
    if sys.platform in ("darwin", "win32"):
        return True
    return _display() and bool(shutil.which("xdg-open") or _dbus_tools())


def open_path(path):
    """Open a folder (or file) in Finder / Explorer / the desktop's file manager."""
    path = str(path)
    if sys.platform == "darwin":
        subprocess.run(["open", path], check=True)
    elif sys.platform == "win32":
        os.startfile(path)
    elif _linux_desktop():
        subprocess.run(["xdg-open", path], check=True)
    else:
        raise OSError("no desktop to open it in")


def reveal(path):
    """Show a file selected in its folder."""
    path = str(path)
    if sys.platform == "darwin":
        subprocess.run(["open", "-R", path], check=True)
    elif sys.platform == "win32":
        subprocess.run(["explorer", f"/select,{path}"])
    elif not _display():
        raise OSError("no desktop to open it in")
    elif not _show_items(path):
        if not shutil.which("xdg-open"):
            raise OSError("no file manager answered")
        subprocess.run(["xdg-open", os.path.dirname(path)], check=True)


def open_url(url):
    """Open a URL in the default browser, without waiting. False if there is nowhere to open it."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", url])
        elif sys.platform == "win32":
            os.startfile(url)
        elif _linux_desktop():
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            return False
    except OSError:
        return False
    return True
