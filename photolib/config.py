"""Per-library settings, read from `config.json` in the data folder (next to library.db). Never in git.

    {
      "lib_dir":  "Photos",                      library folder on the volume, next to the data folder
      "sources":  ["Camera dump", "Old phone"],  unsorted dumps: the only folders photolib proposes to organise
      "handmade": ["Travel", "Family"],          your own folders: read only, deleting from them asks first
      "inbox_dir": "Inbox",                       where uploads land; treated like a source
      "auto_organise": false                      true: dumps and new Inbox files are organised without review
    }                                             (photolib.auto; every step journaled and undoable)

Every key is optional. With no file at all nothing counts as a dump, so nothing is ever proposed for a move.
All names are single folder names directly inside `lib_dir` (lib_dir itself: one name next to the data folder).

SOURCES and HANDMADE are shared, mutable objects: modules bind them once (`from .config import SOURCES`) and
`apply()` changes them in place, so a test can switch settings without reimporting the package.
"""
import json
import os
import threading
from pathlib import Path
from . import winfs

DEFAULTS = {"lib_dir": "Photos", "sources": [], "handmade": [], "inbox_dir": "Inbox", "auto_organise": False,
            "targets": []}
TARGET_KINDS = ("mirror", "vault")

LIB_DIR = DEFAULTS["lib_dir"]
INBOX_DIR = DEFAULTS["inbox_dir"]
AUTO = DEFAULTS["auto_organise"]
SOURCES: list = []          # dumps + inbox
HANDMADE: set = set()
PATH = None                 # the config.json that was read, or None
TARGETS: list = []          # backup targets (Vaults & Mirrors, photolib.mirror): [{id, name, kind, path, volume?, subpath?}]
_save_lock = threading.Lock()


class ConfigError(SystemExit):
    pass


def _name(v, key):
    if not isinstance(v, str) or not v.strip() or v != v.strip() or "/" in v or "\\" in v \
            or v in (".", "..") or v.startswith("."):
        raise ConfigError(f"photolib config: {key} must be a plain folder name, got {v!r}")
    return v


def read(root):
    """The settings in <root>/config.json merged over DEFAULTS (validated), and the file's path or None."""
    p = Path(root) / "config.json"
    raw = {}
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ConfigError(f"photolib config: {p} is not valid JSON ({e})")
    return read_dict(raw, p), (p if p.is_file() else None)


def read_dict(raw, where="config"):
    """`raw` merged over DEFAULTS and validated."""
    if not isinstance(raw, dict):
        raise ConfigError(f"photolib config: {where} must hold a JSON object")
    unknown = set(raw) - set(DEFAULTS)
    if unknown:
        raise ConfigError(f"photolib config: unknown key(s) {', '.join(sorted(unknown))} in {where}")
    c = {**DEFAULTS, **raw}
    c["lib_dir"] = _name(c["lib_dir"], "lib_dir")
    c["inbox_dir"] = _name(c["inbox_dir"], "inbox_dir")
    for k in ("sources", "handmade"):
        if not isinstance(c[k], list):
            raise ConfigError(f"photolib config: {k} must be a list of folder names")
        c[k] = [_name(v, k) for v in c[k]]
    if not isinstance(c["auto_organise"], bool):
        raise ConfigError("photolib config: auto_organise must be true or false")
    if set(c["sources"]) & set(c["handmade"]):
        raise ConfigError("photolib config: a folder can't be both a source and hand-made: "
                          + ", ".join(sorted(set(c["sources"]) & set(c["handmade"]))))
    c["targets"] = _targets(c["targets"])
    return c


def _targets(v):
    if not isinstance(v, list):
        raise ConfigError("photolib config: targets must be a list")
    out, ids, names = [], set(), set()
    for t in v:
        if not isinstance(t, dict):
            raise ConfigError("photolib config: each target must be an object")
        extra = set(t) - {"id", "name", "kind", "path", "volume", "subpath", "auto_sync"}
        if extra:
            raise ConfigError(f"photolib config: unknown target key(s) {', '.join(sorted(extra))}")
        for k in ("id", "name", "path"):
            if not isinstance(t.get(k), str) or not t[k].strip():
                raise ConfigError(f"photolib config: target {k} must be a non-empty string")
        if t.get("kind") not in TARGET_KINDS:
            raise ConfigError(f"photolib config: target kind must be mirror or vault, got {t.get('kind')!r}")
        for k in ("volume", "subpath"):
            if k in t and not isinstance(t[k], str):
                raise ConfigError(f"photolib config: target {k} must be a string")
        if "auto_sync" in t and not isinstance(t["auto_sync"], bool):
            raise ConfigError("photolib config: target auto_sync must be true or false")
        if t["id"] in ids or t["name"] in names:
            raise ConfigError(f"photolib config: two targets share the id or name {t['id']!r} / {t['name']!r}")
        ids.add(t["id"])
        names.add(t["name"])
        out.append(dict(t))
    return out


def apply(c, path=None):
    """Make `c` (as from read()) the live settings. lib_dir is fixed at import (paths derive from it)."""
    global INBOX_DIR, PATH, AUTO
    INBOX_DIR, PATH, AUTO = c["inbox_dir"], path, c["auto_organise"]
    SOURCES[:] = [*c["sources"], *([c["inbox_dir"]] if c["inbox_dir"] not in c["sources"] else [])]
    HANDMADE.clear()
    HANDMADE.update(c["handmade"])
    TARGETS[:] = [dict(t) for t in c.get("targets", [])]


def load(root):
    global LIB_DIR
    c, path = read(root)
    LIB_DIR = c["lib_dir"]
    apply(c, path)
    return c


def current():
    return {"lib_dir": LIB_DIR, "sources": [s for s in SOURCES if s != INBOX_DIR],
            "handmade": sorted(HANDMADE), "inbox_dir": INBOX_DIR, "auto_organise": AUTO,
            "targets": [dict(t) for t in TARGETS]}


def save(root, c):
    """Validate `c`, write <root>/config.json atomically (works when there was no file yet), and apply it."""
    with _save_lock:
        c = read_dict(c, "config")
        if c["lib_dir"] != LIB_DIR:
            raise ConfigError("photolib config: lib_dir can't change while running")
        p = Path(root) / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".config.json.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(c, indent=2), encoding="utf-8")
            winfs.replace(tmp, p)
        finally:
            winfs.unlink(tmp, missing_ok=True)
        apply(c, p)
        return c
