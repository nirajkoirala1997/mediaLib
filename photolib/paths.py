"""Paths and names that work on macOS, Linux and Windows. Imports nothing from photolib but winfs (config.py uses it).

Every rel_path the app stores is NFC, uses forward slashes and is relative to the volume, whatever OS wrote it,
so one library drive (exFAT) can move between a Mac, an Ubuntu machine and a Windows PC.

to_rel(path, base)        a filesystem path -> that stored form
safe_rel(rel)             a rel path from a request, checked: no '..', no absolute or drive paths, no backslashes
safe_join(base, rel)      safe_rel, then resolved and kept inside base
check_new_name(name)      a name the user typed for a new folder or file: one Windows can hold too, or ValueError
sanitize_generated(name)  a name the app made up (event / place folders, export files): made valid, never refused
is_litter(name)           Finder / Explorer droppings (.DS_Store, Thumbs.db, ...): a folder holding only these is empty
only_litter(d)            the litter files in folder d when that is all it holds, else None

Reserved Windows names and <>:"|?* are refused only for *new* names: a file already in the library under such a
name (made on a Mac or Linux drive) stays readable everywhere it can exist.
"""
import os
import re
import unicodedata
from pathlib import Path
from . import winfs

WINDOWS = os.name == "nt"

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DRIVE = re.compile(r"^[A-Za-z]:")

JUNK = {".ds_store", "thumbs.db", "desktop.ini", ".localized"}
# Folders a drive's own filesystem makes, never photos (Windows recycle bin, indexer, macOS metadata).
SYSTEM_DIRS = {"$RECYCLE.BIN", "System Volume Information"}


def nfc(s):
    return unicodedata.normalize("NFC", s)


def to_rel(path, base):
    """`path` relative to `base`, as stored: NFC with '/' separators. A backslash inside a file name on
    macOS/Linux is part of the name and kept; only the OS's own separators become '/'."""
    rel = os.path.relpath(os.fspath(path), os.fspath(base))
    if os.sep != "/":
        rel = rel.replace(os.sep, "/")
    if os.altsep and os.altsep != "/":
        rel = rel.replace(os.altsep, "/")
    return nfc(rel)


def safe_rel(rel, *, allow_dot=True, windows=None):
    """rel unchanged if it is a plain relative path, else ValueError. Refused: not a str, empty, NUL, a leading
    '/', empty / '.' / '..' parts, and (allow_dot=False) any part starting with '.'. On Windows also '\\'
    (a separator there) and ':' (drive letters, and alternate data streams later in the path); a 'C:' first
    part is refused everywhere. `windows` overrides the OS check (tests)."""
    windows = WINDOWS if windows is None else windows
    if not isinstance(rel, str) or not rel or "\0" in rel:
        raise ValueError("invalid path")
    if rel.startswith("/") or _DRIVE.match(rel):
        raise ValueError("path must be relative")
    if windows and ("\\" in rel or ":" in rel):
        raise ValueError("invalid path")
    for part in rel.split("/"):
        if part in ("", ".", "..") or (not allow_dot and part.startswith(".")):
            raise ValueError("invalid path")
    return rel


def safe_join(base, rel, *, allow_dot=True):
    """base/rel, resolved, after safe_rel; ValueError if it resolves outside base (e.g. through a symlink)."""
    safe_rel(rel, allow_dot=allow_dot)
    root = Path(base).resolve()
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise ValueError("path outside the library")
    return target


def _reserved(name):
    """CON, con.txt, 'NUL .jpg' ...: Windows ignores everything from the first dot and trailing spaces."""
    return name.split(".", 1)[0].rstrip(" ").upper() in _RESERVED


def check_new_name(name, *, max_len=None, max_bytes=None):
    """A new folder or file name, stripped, or ValueError (with a message for the user). It must be valid on
    Windows as well, since the drive may be used there: no <>:"/\\|?* or control characters, no reserved name,
    no trailing dot or space, no leading dot."""
    if not isinstance(name, str):
        raise ValueError("name required")
    name = nfc(name.strip())
    if not name or name in (".", ".."):
        raise ValueError("name required")
    if name.startswith("."):
        raise ValueError("a name can't start with a dot")
    if _BAD_CHARS.search(name):
        raise ValueError('a name can\'t contain < > : " / \\ | ? * or control characters')
    if name.endswith("."):
        raise ValueError("a name can't end with a dot")
    if _reserved(name):
        raise ValueError(f"“{name}” is a reserved name on Windows")
    if max_len is not None and len(name) > max_len:
        raise ValueError(f"a name can be at most {max_len} characters")
    if max_bytes is not None and len(name.encode()) > max_bytes:
        raise ValueError("name too long")
    return name


def sanitize_generated(name, fallback="Untitled"):
    """A name the app made up, made valid on every OS: bad characters become '-', no trailing dot or space,
    a reserved stem gets '_' ('CON' -> 'CON_', 'nul.jpg' -> 'nul_.jpg'). Empty -> fallback."""
    s = _BAD_CHARS.sub("-", nfc(name or "")).strip(" .")
    if not s:
        return fallback
    if _reserved(s):
        stem, dot, rest = s.partition(".")
        s = f"{stem.rstrip(' ')}_{dot}{rest}"
    return s


def is_litter(name):
    return name.lower() in JUNK or name.startswith("._")


def only_litter(d):
    """The litter file names in folder `d` when it holds nothing else (so it may be removed after unlinking
    them), else None. A folder that is empty already gives []. A *folder* called like litter is not litter."""
    try:
        names = os.listdir(d)
    except OSError:
        return None
    for n in names:
        if not is_litter(n) or not os.path.isfile(os.path.join(d, n)) or os.path.islink(os.path.join(d, n)):
            return None
    return names


def remove_if_empty(d):
    """rmdir `d` when it is empty or holds only litter (which goes first). Never a real file. True if removed."""
    litter = only_litter(d)
    if litter is None:
        return False
    try:
        for n in litter:
            winfs.unlink(os.path.join(d, n))
        os.rmdir(d)
        return True
    except OSError:
        return False
