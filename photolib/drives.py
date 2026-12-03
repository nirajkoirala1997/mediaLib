"""The drives plugged into this computer, the same way on macOS, Linux and Windows.

A drive is known by its name (the volume label): the library drive and backup drives are found again by name, even
when the computer mounts them somewhere else (macOS "Storage 1", another Linux mount point, another drive letter).

  macOS    /Volumes/<name>
  Linux    /media/$USER/<name>, /run/media/$USER/<name>, /mnt/<name>
  Windows  drive letters: removable and fixed drives, the label from GetVolumeInformationW. Error dialogs are
           switched off first, so an empty card reader neither hangs nor pops up "insert a disk".

Tests set ROOTS (or PHOTOLIB_TEST_DRIVES, os.pathsep-separated, for a server they start) to a list of folders whose subfolders stand for the plugged-in drives.
"""
import getpass
import os
import sys
from pathlib import Path

MEDIA = Path("/media")                  # Linux: drives mounted straight under it (/media/<name>) count too
RUN_MEDIA = Path("/run/media")          # Linux (Fedora, Arch, udisks2): /run/media/<user>/<name>
MNT = Path("/mnt")
VOLUMES = Path("/Volumes")              # macOS
ROOTS = None                            # tests: [folder, ...]; each subfolder is a "drive" named after it
if os.environ.get("PHOTOLIB_TEST_DRIVES"):  # tests that start a server: never the real drives of the computer
    ROOTS = [Path(p) for p in os.environ["PHOTOLIB_TEST_DRIVES"].split(os.pathsep) if p]


class Drive:
    __slots__ = ("name", "path")

    def __init__(self, name, path):
        self.name, self.path = name, Path(path)

    def __repr__(self):
        return f"Drive({self.name!r}, {str(self.path)!r})"

    def __eq__(self, other):
        return isinstance(other, Drive) and (self.name, self.path) == (other.name, other.path)

    def __hash__(self):
        return hash((self.name, self.path))


def _subfolders(root):
    try:
        kids = sorted(Path(root).iterdir())
    except OSError:
        return []
    out = []
    for p in kids:
        try:
            if p.name.startswith(".") or p.is_symlink() or not p.is_dir():   # macOS: "Macintosh HD" links to /
                continue
        except OSError:
            continue
        out.append(Drive(p.name, p))
    return out


def _user():
    try:
        return getpass.getuser()
    except Exception:
        return os.environ.get("USER", "")


def posix_roots():
    if sys.platform == "darwin":
        return [VOLUMES]
    user = _user()
    return [MEDIA / user, RUN_MEDIA / user, MNT]


def _windows_drives():
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]
    SEM_FAILCRITICALERRORS, SEM_NOOPENFILEERRORBOX = 0x0001, 0x8000
    old = k32.SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX)
    try:
        mask, out = k32.GetLogicalDrives(), []
        for i in range(26):
            if not mask & (1 << i):
                continue
            root = f"{chr(65 + i)}:\\"
            if k32.GetDriveTypeW(root) not in (2, 3):                       # DRIVE_REMOVABLE, DRIVE_FIXED
                continue
            label = ctypes.create_unicode_buffer(261)
            if not k32.GetVolumeInformationW(root, label, 261, None, None, None, None, 0):
                continue                                                    # no medium (an empty card reader)
            out.append(Drive(label.value or f"{root[:2]}", root))
        return out
    finally:
        k32.SetErrorMode(old)


def mounted():
    """The drives plugged in now, in a stable order. Never raises."""
    if ROOTS is not None:
        return [d for r in ROOTS for d in _subfolders(r)]
    if sys.platform == "win32":
        try:
            return _windows_drives()
        except Exception:
            return []
    roots = posix_roots()
    found = [d for r in roots for d in _subfolders(r)]
    if sys.platform != "darwin":
        # /media/<name> mounts (older udisks, fstab): the folders right under /media that aren't drive lists.
        found += [d for d in _subfolders(MEDIA) if d.path not in roots]
    seen, out = set(), []
    for d in found:
        if d.path not in seen:
            seen.add(d.path)
            out.append(d)
    return out


def where():
    """Where drives are looked for, for messages: '/Volumes/*', 'drive letters', ..."""
    if ROOTS is not None:
        return ", ".join(f"{r}/*" for r in ROOTS)
    if sys.platform == "win32":
        return "every drive letter"
    return ", ".join(f"{r}/*" for r in posix_roots())


def drive_of(path):
    """The mounted drive holding `path` and the path inside it ('/' separators), or (None, None)."""
    p = Path(os.path.realpath(path))
    best = None
    for d in mounted():
        root = Path(os.path.realpath(d.path))
        if p == root or root in p.parents:
            if best is None or len(root.parts) > len(best[1].parts):
                best = (d, root)
    if best is None:
        return None, None
    d, root = best
    return d, "/".join(p.relative_to(root).parts)


def is_drive_list(path):
    """True for a folder that only lists drives (/Volumes, /media/<user>): never a place for files."""
    p = Path(os.path.realpath(path))
    roots = ROOTS if ROOTS is not None else ([] if sys.platform == "win32" else posix_roots())
    return any(p == Path(os.path.realpath(r)) for r in roots)
