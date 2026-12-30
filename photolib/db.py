"""Paths and DB access. No absolute paths are written anywhere: the code finds the data.

The same code runs from two places (see README):
  * the SSD copy, `<volume>/photolib/app/`: the data is right next to it;
  * the Mac copy (`.../photolib.nosync/app/`): the data is on the SSD, found on whichever drive holds it
    (drives.py: /Volumes on macOS, /media on Linux, drive letters on Windows).

APP     the app/ folder holding this code (wherever it is)
ROOT    the data folder on the SSD: `<volume>/photolib` (library.db, cache/, snapshots/, geo/ …)
VOLUME  the drive itself, holding the library folder (`lib_dir` in ROOT/config.json, default `Photos/`)
FOUND   False when the SSD wasn't plugged in at start. Imports still work (tests don't need the SSD), but
        opening the library fails with a clear message; the server waits for the drive instead (server.STORAGE).
online() whether the library is reachable right now (the drive can be pulled out while the app runs).
LOCATION a small file next to app/ on the Mac remembering where the library was last found, so a start without
        the drive can name it ("Storage-1 not found") instead of a placeholder.

PHOTOLIB_DATA=<path to a photolib data folder> overrides the search.
Library settings (folder names) come from ROOT/config.json: see config.py.
"""
import json
import os
import sqlite3
import threading
from pathlib import Path

from . import winfs
from . import config, drives

APP = Path(__file__).resolve().parents[1]


def _is_data(root: Path) -> bool:
    try:
        lib = config.read(root)[0]["lib_dir"]
    except config.ConfigError:
        lib = config.DEFAULTS["lib_dir"]
    return root.parent.joinpath(lib).is_dir()


FOUND_ENV = "PHOTOLIB_FOUND_ROOT"   # set by the server for its own worker processes; unlike PHOTOLIB_DATA it never
                                    # means "the user fixed the folder", and a restart drops it (server._restart)


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def find_root(volumes=None):
    """The photolib data folder, or None if the drive isn't here. `volumes`: a folder whose subfolders stand for
    the plugged-in drives (tests); by default the drives this computer has mounted (drives.py)."""
    env = os.environ.get("PHOTOLIB_DATA") or os.environ.get(FOUND_ENV)
    if env:
        return Path(env).resolve()
    here = APP.parent                                   # running from the drive (or a test sandbox laid out like it)
    last = _location()
    # The folder the user chose (library-location.json) wins over the library next to the app, so a switch away
    # from it sticks across restarts. When that choice isn't reachable, the server waits for it (and offers the
    # picker) instead of quietly opening the copy next to the app. Choosing that copy again deletes the file.
    if not last and _is_data(here):
        return here
    data = last.get("data")
    if isinstance(data, str) and data and Path(data).is_absolute():      # a folder the user chose, on any disk
        r = Path(data)
        if is_library(r) and not is_backup_target(r):
            return r
    vols = drives._subfolders(volumes) if volumes is not None else drives.mounted()
    # Running from a computer's own folder: look for the plugged-in drive. The drive last used goes first, by name
    # (a backup drive may sort before it, and it may be mounted somewhere else now), and a backup target (it holds
    # the mirror marker, maybe with an old copy of library.db) never counts. Any drive holding a library is the
    # fallback, so a renamed drive is still found.
    if last.get("volume"):
        vols.sort(key=lambda d: d.name != last["volume"])
    for d in vols:
        root = d.path / (last.get("subpath") if d.name == last.get("volume") and last.get("subpath") else "photolib")
        for r in dict.fromkeys((root, d.path / "photolib")):
            if last and _same(r, here):
                continue                                # the copy next to the app was not the user's choice
            if d.path.joinpath(".photolib-target.json").is_file() or r.joinpath(".photolib-target.json").is_file():
                continue
            if r.joinpath("library.db").is_file() and _is_data(r):
                return r
    return None


def asset_dir(kind, name, probe):
    """Where a downloaded model (kind "models") lives: <ROOT>/<kind>/<name> when its `probe` file is there, else the
    same folder next to the app (setup downloads there when it made no library, so every library can use it), else
    the ROOT one. Checked per name: one model may be in the library and another next to the app."""
    for base in (ROOT, APP.parent):
        d = base / kind / name
        try:
            if d.joinpath(probe).is_file():
                return d
        except OSError:
            pass
    return ROOT / kind / name


LOCATION = APP.parent / "library-location.json"
MARKER = ".photolib-target.json"                       # mirror.MARKER: a backup copy, never the library


def is_library(r: Path) -> bool:
    """A photolib data folder: library.db, or a config.json beside an existing library folder (new library)."""
    try:
        return r.is_dir() and _is_data(r) and (r.joinpath("library.db").is_file() or r.joinpath("config.json").is_file())
    except OSError:
        return False


def is_backup_target(r: Path) -> bool:
    try:
        return r.joinpath(MARKER).is_file() or r.parent.joinpath(MARKER).is_file()
    except OSError:
        return True


def _location():
    """library-location.json: {data, drive, volume, subpath}. Older files have only data and drive."""
    try:
        v = json.loads(LOCATION.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(v, dict):
        return {}
    if not v.get("volume") and isinstance(v.get("data"), str) and isinstance(v.get("drive"), str) and v["drive"]:
        v["volume"] = v["drive"]                        # older files: the data folder sat at <drive>/<name>
        v["subpath"] = Path(v["data"]).name
    return v


def remembered():
    """Where the library was last found, or None: on the same drive as mounted now if it is plugged in, else where
    it was. Only a hint for messages and for which drive to try first: never opened from here."""
    v = _location()
    if v.get("volume") and isinstance(v.get("subpath"), str):
        for d in drives.mounted():
            if d.name == v["volume"]:
                return d.path / v["subpath"] if v["subpath"] else d.path
    d = v.get("data")
    return Path(d) if isinstance(d, str) and Path(d).is_absolute() else None


def remember(root, force=False):
    """Note where the library is, when the code runs from elsewhere (a computer's own folder): the drive's name
    and the folder on it, so it is found again wherever the drive is mounted. Never written next to the data
    itself (running from the drive) or for PHOTOLIB_DATA runs (tests, side servers). Best effort.
    Choosing the library next to the app (force) deletes the file instead, so that library opens again.
    force: the user chose this folder (storage picker, setup --remember): written even if the same as before."""
    root = Path(root)
    if os.environ.get("PHOTOLIB_DATA"):
        return False
    if _same(root, APP.parent):
        if not force or not LOCATION.exists():
            return False
        try:                                            # the user chose the copy next to the app again: the
            winfs.unlink(LOCATION, missing_ok=True)     # file would otherwise keep winning in find_root
            return True
        except OSError:
            return False
    if remembered() == root and not force:
        return False
    d, sub = drives.drive_of(root)
    entry = {"data": str(root), "drive": d.name if d else root.parent.name}
    if d:
        entry.update(volume=d.name, subpath=sub)
    try:
        tmp = LOCATION.with_suffix(".tmp")
        tmp.write_text(json.dumps(entry, indent=1) + "\n", encoding="utf-8")
        winfs.replace(tmp, LOCATION)
        return True
    except OSError:
        return False


_root = find_root()
FOUND = _root is not None
# Not found: the remembered place (so messages name the drive), else a placeholder. Nothing is opened while
# FOUND is False.
ROOT = _root or remembered() or APP.parent / "photolib-data-not-found"
CONFIG = config.load(ROOT)
LIB_DIR = config.LIB_DIR
VOLUME = ROOT.parent
DB_PATH = ROOT / "library.db"
SCHEMA = Path(__file__).with_name("schema.sql")


def online():
    """The library is reachable now: its library.db and library folder both exist. Cheap (two stats); a drive
    pulled out answers False, never raises."""
    try:
        return DB_PATH.is_file() and VOLUME.joinpath(LIB_DIR).is_dir()
    except OSError:
        return False


def makedirs(p):
    """mkdir -p for a folder in the data folder or on the drive, refusing to re-create the data folder itself: a
    write that races a pulled drive must fail, not leave a fresh photolib/ where the drive was mounted."""
    p = Path(p)
    for top in (ROOT, VOLUME):
        if p == top or top in p.parents:
            if not ROOT.is_dir():
                raise FileNotFoundError(2, "the library drive is gone", str(ROOT))
            break
    p.mkdir(parents=True, exist_ok=True)


NOT_FOUND = (f"photolib: the photo library isn't here (looked for photolib/library.db on {drives.where()} "
             f"next to {LIB_DIR}/). Plug the drive in, or set PHOTOLIB_DATA.")


class NoLibrary(SystemExit):
    pass


_migrated: set = set()
_migrated_lock = threading.Lock()


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    if Path(path) == DB_PATH and not FOUND:
        raise NoLibrary(NOT_FOUND)
    if Path(path) == DB_PATH and not ROOT.is_dir():     # the drive was pulled out: never make a new, empty DB
        raise NoLibrary(f"photolib: the library drive was disconnected ({ROOT} is gone). Plug it back in.")
    con = sqlite3.connect(path, timeout=60)   # wait for a long-running writer instead of failing
    con.row_factory = sqlite3.Row
    # Per-connection settings (foreign_keys does not persist in the file, so it must be set every time).
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA synchronous = NORMAL")     # safe under WAL; far fewer fsyncs while indexing
    con.execute("PRAGMA temp_store = MEMORY")
    con.execute("PRAGMA cache_size = -16000")      # ~16 MB page cache
    con.execute("PRAGMA busy_timeout = 60000")
    # Schema + migrations: once per DB file per process, not on every handler thread's connection.
    try:
        key = (str(Path(path).resolve()), os.stat(path).st_ino)
    except OSError:
        key = None
    with _migrated_lock:
        if key is None or key not in _migrated:
            _migrate(con)
            if key is not None:
                _migrated.add(key)
    return con


def _migrate(con):
    con.executescript(SCHEMA.read_text())
    cols = {r[1] for r in con.execute("PRAGMA table_info(media)")}
    if "favourite" not in cols:
        con.execute("ALTER TABLE media ADD COLUMN favourite INTEGER NOT NULL DEFAULT 0")
    if "rotation" not in cols:
        con.execute("ALTER TABLE media ADD COLUMN rotation INTEGER NOT NULL DEFAULT 0")
    if "added_ms" not in cols:     # left NULL on existing rows: the library already there is not "added today"
        con.execute("ALTER TABLE media ADD COLUMN added_ms INTEGER")
    # Here, not in schema.sql: that script runs before the column above exists on an older library.
    con.execute("CREATE INDEX IF NOT EXISTS media_added ON media(added_ms)")
    if "score" not in {r[1] for r in con.execute("PRAGMA table_info(face)")}:
        con.execute("ALTER TABLE face ADD COLUMN score REAL")
    person_cols = {r[1] for r in con.execute("PRAGMA table_info(person)")}
    # NULL means unset. Explicit Normal and unmuted choices survive a merge.
    for field, kind in (("relation", "TEXT"), ("closeness", "TEXT"), ("mute_memories", "INTEGER")):
        if field not in person_cols:
            con.execute(f"ALTER TABLE person ADD COLUMN {field} {kind}")
    if "auto" not in person_cols:     # "Unnamed N": a saved group
        con.execute("ALTER TABLE person ADD COLUMN auto INTEGER NOT NULL DEFAULT 0")
    if "hidden" not in person_cols:   # kept off People, its albums, stories
        con.execute("ALTER TABLE person ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")
    ccols = {r[1] for r in con.execute("PRAGMA table_info(collection)")}
    if "cover_hash" not in ccols:     # P3.2: the album's chosen cover (NULL: the newest photo, as before)
        con.execute("ALTER TABLE collection ADD COLUMN cover_hash TEXT")
    if "sort" not in ccols:           # P3.2: 'oldest' | 'custom' (NULL: newest first)
        con.execute("ALTER TABLE collection ADD COLUMN sort TEXT")
    if "position" not in {r[1] for r in con.execute("PRAGMA table_info(collection_media)")}:
        con.execute("ALTER TABLE collection_media ADD COLUMN position INTEGER")   # custom order
    if "sharp" not in {r[1] for r in con.execute("PRAGMA table_info(near_dupe_hash)")}:
        con.execute("ALTER TABLE near_dupe_hash ADD COLUMN sharp REAL")
    if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'ocr_text'").fetchone() is None:
        try:     # text read in photos (ocr.py), rowid = ocr_scan.id. unicode61 keeps Devanagari marks intact.
            con.execute("CREATE VIRTUAL TABLE ocr_text USING fts5(text, tokenize = 'unicode61 remove_diacritics 0')")
        except sqlite3.OperationalError:                   # an SQLite built without FTS5: searched with LIKE
            con.execute("CREATE TABLE ocr_text (text TEXT NOT NULL)")
    return con
