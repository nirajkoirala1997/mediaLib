"""Choosing where the library lives (the storage picker in web/storage.html).

The code may sit in a computer's own folder (`.../photolib/app`) while the library is anywhere: an external drive
(/Volumes/<name>, /media/<user>/<name>, /run/media/<user>/<name>, /mnt/<name>, a drive letter) or a local folder.
The user picks a folder; this finds the photolib data folder in it (the folder itself, or its photolib/ subfolder),
or makes a new library there, and db.remember() writes library-location.json so the next start finds it by itself.

A folder holding .photolib-target.json is a backup copy (mirror.py). Startup never opens one (db.find_root). The
picker may open a *mirror* as the library, only after the user confirms (promote): its newest database snapshot
becomes library.db, its config.json loses "targets", and the marker is renamed so it is no longer a backup (the old
library can then never sync over it: a sync only writes where its marker matches). A vault (adds only, keeps every
version) can't be opened this way.
"""
import json
import os
import shutil
import time
from pathlib import Path

from . import winfs
from . import config, drives, install
from . import db as _db

DATA_NAME = "photolib"
PROMOTED = ".photolib-target.promoted.json"         # the marker of a mirror that became the library: a record only


class StorageError(ValueError):
    pass


class NeedsConfirm(StorageError):
    """The folder is a mirror: opening it as the library needs the user's yes (HTTP 409 with `info`)."""

    def __init__(self, msg, info):
        super().__init__(msg)
        self.info = info


def _q(fn, default=False):
    try:
        return fn()
    except OSError:
        return default


def inspect(folder: Path):
    """What a folder holds, for the browser: {has_db, has_config, has_photolib_subdir, is_target, backup_kind}."""
    folder = Path(folder)
    sub = folder / DATA_NAME
    return {
        "has_db": _q(lambda: folder.joinpath("library.db").is_file()),
        "has_config": _q(lambda: folder.joinpath("config.json").is_file()),
        "has_photolib_subdir": _q(lambda: sub.joinpath("library.db").is_file() or sub.joinpath("config.json").is_file()),
        "is_target": _q(lambda: _db.is_backup_target(folder) or folder.joinpath(_db.MARKER).is_file()),
        "backup_kind": next((_read_json(c / _db.MARKER).get("kind") for c in (folder, folder.parent)
                             if _q(lambda: c.joinpath(_db.MARKER).is_file())), None),
    }


def _read_json(p):
    try:
        v = json.loads(Path(p).read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _subdirs(p):
    try:
        return sorted(c.name for c in Path(p).iterdir() if c.is_dir() and not c.name.startswith("."))
    except OSError:
        return []


def target_root(p: Path):
    """The backup folder (the one holding the marker) that `p` is, or is directly inside; None if it isn't one."""
    for c in (p, p.parent, p / DATA_NAME):
        if _q(lambda: c.joinpath(_db.MARKER).is_file()):
            return c
    return None


def backup_info(t: Path):
    """What the backup at `t` holds, for the confirmation: its kind, the data folder (the one holding snapshots/ or
    config.json; photolib/ if neither), the library folder's name, and the newest snapshot's time."""
    t = Path(t)
    marker = _read_json(t / _db.MARKER)
    names = _subdirs(t)
    data_names = [n for n in names if _q(lambda: (t / n / "snapshots" / "library.db").is_file())
                  or _q(lambda: (t / n / "config.json").is_file())]
    data = t / (DATA_NAME if DATA_NAME in data_names or not data_names else data_names[0])
    lib = None
    if _q(lambda: (data / "config.json").is_file()):
        try:
            lib = config.read(data)[0]["lib_dir"]
        except config.ConfigError:
            lib = None
    if lib is None:
        others = [n for n in names if n != data.name]
        lib = config.DEFAULTS["lib_dir"] if config.DEFAULTS["lib_dir"] in others else (others[0] if len(others) == 1
                                                                                         else None)
    snap = data / "snapshots" / "library.db"
    snap_at = _q(lambda: snap.stat().st_mtime, None) if _q(snap.is_file) else None
    return {"root": str(t), "kind": marker.get("kind"), "data": str(data), "lib_dir": lib,
            "lib_found": bool(lib) and _q(lambda: (t / lib).is_dir()), "snapshot_at": snap_at,
            "has_config": _q(lambda: (data / "config.json").is_file()),
            "current_open": bool(_db.FOUND) and _db.online()}


def promote(t: Path, info=None):
    """Make the mirror at `t` a library (the user confirmed). Returns its data folder. Order: config.json and
    library.db first, the marker last, so a failure part way leaves it a backup that can be tried again."""
    info = info or backup_info(t)
    data = Path(info["data"])
    try:
        data.mkdir(exist_ok=True)
        raw = _read_json(data / "config.json") if info["has_config"] else {}
        raw.update(lib_dir=info["lib_dir"], targets=[])          # its targets were the old library's backups
        raw.setdefault("auto_organise", True)
        try:
            config.read_dict(raw, str(data / "config.json"))
        except config.ConfigError as e:
            raise StorageError(f"the backup's settings can't be used: {e}") from None
        tmp = data / ".config.json.promote-tmp"
        tmp.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        winfs.replace(tmp, data / "config.json")
        db_path, snap = data / "library.db", data / "snapshots" / "library.db"
        if not db_path.exists() and snap.is_file():                # the newest snapshot becomes the library
            tmp = data / ".library.db.promote-tmp"
            shutil.copyfile(snap, tmp)
            winfs.replace(tmp, db_path)
        # No snapshot (synced before the first one): the server makes an empty library.db and its start-up rescan
        # reads every photo again.
        rec = {**_read_json(Path(t) / _db.MARKER), "promoted_at": time.time()}
        (Path(t) / PROMOTED).write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
        winfs.unlink(Path(t) / _db.MARKER)
    except OSError as e:
        raise StorageError(f"couldn't open the backup as the library: {e.strerror or e}") from None
    if not _db.is_library(data) or _db.is_backup_target(data):
        raise StorageError("the backup still isn't usable as a library (its photo folder is missing?)")
    return data


def _backup_choice(t, promote_ok):
    info = backup_info(t)
    if info["kind"] == "vault":
        raise StorageError("that folder is a vault backup: it keeps every version and never deletes, so it isn't an "
                           "exact copy and can't be opened as the library")
    if info["kind"] != "mirror":
        raise StorageError("that folder is a photolib backup copy, not the library")
    if not info["lib_found"]:
        raise StorageError("that mirror has no photo folder Photos can recognise, so it can't be opened")
    if not promote_ok:
        raise NeedsConfirm("that folder is a mirror backup; opening it makes it your library", info)
    return promote(t, info)


def _forced():
    return bool(os.environ.get("PHOTOLIB_DATA"))


def resolve(path, create=False, promote_ok=False):
    """The data folder for the folder the user picked. Raises StorageError with a message for the page (NeedsConfirm
    for a mirror, unless promote_ok). Returns (root, created)."""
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
    t = target_root(p)
    if t is not None:
        return _backup_choice(t, promote_ok), False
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


def select(path, create=False, promote_ok=False):
    """Resolve the choice and remember it. Returns {root, created, remembered}."""
    root, created = resolve(path, create, promote_ok)
    ok = _db.remember(root, force=True)
    if not ok and root != _db.APP.parent:
        raise StorageError(f"couldn't save the choice next to the app ({_db.LOCATION})")
    return {"root": str(root), "created": created}


def browse(path):
    """browse_folders' listing plus what each folder holds (the picker marks libraries)."""
    from .server import browse_folders
    out = browse_folders(path)
    app_home = {"name": "Next to the app", "path": str(_db.APP.parent)}       # where "create next to the app" goes
    out["roots"] = [app_home, *out.get("roots", [])]
    if not path:
        out["dirs"] = [app_home, *out.get("dirs", [])]
    for d in out.get("dirs", []):
        d.update(inspect(Path(d["path"])))
    if out.get("path") and not out.get("error"):
        out["here"] = inspect(Path(out["path"]))
    out["forced"] = _forced()
    return out
