"""Choosing where the library lives (the storage picker in web/storage.html).

The code may sit in a computer's own folder (`.../photolib/app`) while the library is anywhere: an external drive
(/Volumes/<name>, /media/<user>/<name>, /run/media/<user>/<name>, /mnt/<name>, a drive letter) or a local folder.
The user picks a folder; this finds the photolib data folder in it (the folder itself, or its photolib/ subfolder),
or makes a new library there, and db.remember() writes library-location.json so the next start finds it by itself.

A folder holding .photolib-target.json is a backup copy (mirror.py), never opened as the library.
"""
import os
from pathlib import Path

from . import config, drives, install
from . import db as _db

DATA_NAME = "photolib"


class StorageError(ValueError):
    pass


def _q(fn, default=False):
    try:
        return fn()
    except OSError:
        return default


def inspect(folder: Path):
    """What a folder holds, for the browser: {has_db, has_config, has_photolib_subdir, is_target}."""
    folder = Path(folder)
    sub = folder / DATA_NAME
    return {
        "has_db": _q(lambda: folder.joinpath("library.db").is_file()),
        "has_config": _q(lambda: folder.joinpath("config.json").is_file()),
        "has_photolib_subdir": _q(lambda: sub.joinpath("library.db").is_file() or sub.joinpath("config.json").is_file()),
        "is_target": _q(lambda: _db.is_backup_target(folder) or folder.joinpath(_db.MARKER).is_file()),
    }


def _forced():
    return bool(os.environ.get("PHOTOLIB_DATA"))


def resolve(path, create=False):
    """The data folder for the folder the user picked. Raises StorageError with a message for the page.
    Returns (root, created)."""
    if _forced():
        raise StorageError("PHOTOLIB_DATA is set, so the library folder is fixed. Unset it to choose another.")
    if not isinstance(path, str) or not path.strip():
        raise StorageError("choose a folder")
    p = Path(os.path.expanduser(path.strip()))
    if not p.is_absolute():
        raise StorageError("the folder must be a full path")
    try:
        p = p.resolve()
    except OSError as e:
        raise StorageError(e.strerror or "can't read that folder") from None
    if not _q(p.is_dir):
        raise StorageError("that folder doesn't exist")
    if drives.is_drive_list(p) or p == Path(p.anchor):
        raise StorageError("pick a folder on a drive, not the whole disk list")
    if p == _db.APP or _db.APP in p.parents:
        raise StorageError("pick a folder outside the app's own code folder")
    for cand in (p, p / DATA_NAME):
        if _q(lambda: cand.joinpath(_db.MARKER).is_file()) or (cand == p / DATA_NAME and _q(lambda: p.joinpath(_db.MARKER).is_file())):
            raise StorageError("that folder is a photolib backup copy, not the library")
        if _db.is_library(cand):
            return cand, False
    for cand in (p, p / DATA_NAME):
        if _q(lambda: cand.joinpath("library.db").is_file()) or _q(lambda: cand.joinpath("config.json").is_file()):
            try:
                lib = config.read(cand)[0]["lib_dir"]
            except config.ConfigError:
                lib = config.DEFAULTS["lib_dir"]
            raise StorageError(f"found a photolib folder at {cand}, but its library folder {cand.parent / lib} is missing")
    if not create:
        raise StorageError("no photo library in that folder. Choose “Create a new library here” to start one.")
    root = p if p.name == DATA_NAME else p / DATA_NAME
    if not os.access(p, os.W_OK):
        raise StorageError("can't write to that folder (read-only drive, or no permission)")
    try:
        install.init_library(root)
    except (OSError, install.SetupError) as e:
        raise StorageError(f"couldn't make a library there: {getattr(e, 'strerror', None) or e}") from None
    return root, True


def select(path, create=False):
    """Resolve the choice and remember it. Returns {root, created, remembered}."""
    root, created = resolve(path, create)
    ok = _db.remember(root, force=True)
    if not ok and root != _db.APP.parent:
        raise StorageError(f"couldn't save the choice next to the app ({_db.LOCATION})")
    return {"root": str(root), "created": created}


def browse(path):
    """browse_folders' listing plus what each folder holds (the picker marks libraries)."""
    from .server import browse_folders
    out = browse_folders(path)
    for d in out.get("dirs", []):
        d.update(inspect(Path(d["path"])))
    if out.get("path") and not out.get("error"):
        out["here"] = inspect(Path(out["path"]))
    out["forced"] = _forced()
    return out
