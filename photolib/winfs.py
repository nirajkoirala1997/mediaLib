"""File operations that survive Windows. Imports nothing from photolib. On macOS and Linux every helper is the
plain os call: no retry, no prefix, no attribute.

replace(src, dst)        os.replace, retried while Windows reports the file locked
rename(src, dst)         os.rename, likewise (never retried on FileExistsError: that is an answer, not a lock)
unlink(p, missing_ok)    os.unlink, likewise
long_path(p)             p with the \\\\?\\ prefix when it is 240+ characters on Windows, else p unchanged.
                         Only for low-level file I/O: never hand it to Explorer, os.startfile or ffmpeg.
hide(p)                  set the Windows hidden attribute on p (best effort)

Windows refuses to rename or delete a file another process has open (antivirus, the search indexer, a thumbnail
preview, or our own worker that has not closed it yet): PermissionError with winerror 5 (access denied) or 32
(sharing violation). Those clear within moments, so a short retry turns them into a pause instead of an error.
"""
import os
import time

WINDOWS = os.name == "nt"

LONG = 240                              # MAX_PATH is 260; leave room for a name the caller appends
_LOCKED = {5, 32, 33}                   # access denied, sharing violation, lock violation
_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8)    # about 1.5 s in all


def long_path(p):
    if not WINDOWS:
        return p
    s = os.fspath(p)
    if isinstance(s, bytes) or len(s) < LONG or s.startswith("\\\\?\\"):
        return p
    s = os.path.abspath(s)              # \\?\ turns off normalisation: the path must already be absolute and clean
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s


def _locked(e):
    return WINDOWS and getattr(e, "winerror", None) in _LOCKED


def _retry(fn, *args):
    for delay in _DELAYS:
        try:
            return fn(*args)
        except PermissionError as e:
            if not _locked(e):
                raise
            time.sleep(delay)
    return fn(*args)


def replace(src, dst):
    _retry(os.replace, long_path(src), long_path(dst))


def rename(src, dst):
    _retry(os.rename, long_path(src), long_path(dst))


def unlink(p, missing_ok=False):
    try:
        _retry(os.unlink, long_path(p))
    except FileNotFoundError:
        if not missing_ok:
            raise


def hide(p):
    """True if p now carries the hidden attribute. No-op (False) off Windows."""
    if not WINDOWS:
        return False
    import ctypes
    FILE_ATTRIBUTE_HIDDEN = 0x2
    k = ctypes.windll.kernel32
    k.GetFileAttributesW.restype = ctypes.c_uint32
    attrs = k.GetFileAttributesW(str(long_path(p)))
    if attrs == 0xFFFFFFFF:
        return False
    if attrs & FILE_ATTRIBUTE_HIDDEN:
        return True
    return bool(k.SetFileAttributesW(str(long_path(p)), attrs | FILE_ATTRIBUTE_HIDDEN))
