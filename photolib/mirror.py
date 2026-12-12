"""Vaults & Mirrors: backup copies of the library on folders or drives you choose (nothing is hard-coded).

  mirror  an exact replica of <VOLUME>/<lib_dir>/ (Trash included) and the data folder's snapshots/.
          The moves journaled in move_log since the last sync are replayed as renames first, so a reorganised
          library costs renames instead of copies; then a Python sync (rsync -rt --delete rules) makes the rest match.
  vault   only adds. It never deletes and never overwrites: a file whose content changed (sha256) is written beside
          the older copy as "<stem> (vault-<hash8>)<ext>". The Trash is left out, and each sync's database snapshot
          goes in its own timestamped folder.

Both lay files out the same way: <target>/<lib_dir>/… and <target>/<data folder name>/snapshots/…; a mirror also
gets <target>/<data folder name>/config.json, so it can be opened as the library (storage.promote).
A target folder holds `.photolib-target.json` ({id, kind}): a sync only writes where that marker matches.
Targets live in config.json ("targets"); per-target sync state in <ROOT>/mirror_state/<id>.json. The legacy
<ROOT>/mirror_state.json holds the lowest watermark across mirrors, which purge.py checks before emptying the Trash.
Syncs run when asked (Preview = dry run, Sync now), one at a time, in a background thread. A target with
"auto_sync": true (off unless turned on per target, P3.5) also syncs once each time its drive is attached:
auto_tick(), called by the server's backup watcher; the marker check (locate) still decides where it may write.
A target not synced for STALE_DAYS that has changes waiting is "stale": the Backups page and sidebar remind you.
"""
import datetime
import json
import os
import random
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path

from . import winfs
from . import config, drives, media, organize
from . import db as _db
from .paths import SYSTEM_DIRS, to_rel

MARKER = ".photolib-target.json"
VOLUMES = None                      # tests: a folder whose subfolders stand for the plugged-in drives (drives.py)
WINDOW = 2                          # seconds of mtime slack (FAT stores 2 s steps)
VERIFY_N = 20
SKIP_NAMES = {MARKER, ".DS_Store", "Thumbs.db", "desktop.ini"}
STALE_DAYS = 7                      # a backup older than this, with changes waiting, gets a reminder


class MirrorError(ValueError):
    pass


class Busy(MirrorError):
    """A sync is already running, or the target isn't attached (HTTP 409)."""


class Cancelled(Exception):
    pass


# ---------- paths ----------

def _real(p) -> Path:
    return Path(os.path.realpath(os.path.expanduser(str(p))))


def _overlap(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents


def state_dir() -> Path:
    return _db.ROOT / "mirror_state"


def legacy_path() -> Path:
    return _db.ROOT / "mirror_state.json"


def lib_dir() -> str:
    return config.LIB_DIR


def _read_json(p):
    try:
        v = json.loads(Path(p).read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def _write_json(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
        winfs.replace(tmp, p)
    finally:
        winfs.unlink(tmp, missing_ok=True)


def mounted():
    if VOLUMES is not None:
        return drives._subfolders(VOLUMES)
    return drives.mounted()


def _volume_of(p: Path):
    """{volume, subpath} when p is on a plugged-in drive, so the target is found again wherever that drive is
    mounted next time ('<vol> 1' on macOS, another drive letter on Windows)."""
    p = _real(p)
    best = None
    for d in mounted():
        root = _real(d.path)
        if (p == root or root in p.parents) and (best is None or len(root.parts) > len(best[1].parts)):
            best = (d, root)
    if best is None:
        return {}
    return {"volume": best[0].name, "subpath": "/".join(p.relative_to(best[1]).parts)}


def _is_full_path(raw):
    """A full path on this OS. Windows: with a drive letter (E:\\x) or a share (\\\\server\\x); E:x (relative to
    E:'s current folder) and \\x (relative to the current drive) are not."""
    p = Path(os.path.expanduser(raw))
    if sys.platform == "win32":
        return bool(p.drive) and bool(p.root)
    return p.is_absolute()


def _drive_list(p: Path):
    if VOLUMES is not None:
        return p == _real(VOLUMES)
    return drives.is_drive_list(p)


def targets():
    return [dict(t) for t in config.TARGETS]


def find(tid):
    for t in config.TARGETS:
        if t["id"] == tid:
            return dict(t)
    raise LookupError(f"no backup target {tid!r}")


def read_marker(folder):
    m = _read_json(Path(folder) / MARKER)
    return m if m and isinstance(m.get("id"), str) else None


def validate_path(path, self_id=None, kind=None):
    """The resolved target folder, or MirrorError. It may already hold files (an existing backup can be adopted)."""
    if not isinstance(path, str) or not path.strip():
        raise MirrorError("choose a folder for the backup")
    raw = path.strip()
    if not _is_full_path(raw):
        raise MirrorError("the folder must be a full path (like " +
                          example_path() + ")")
    p = _real(raw)
    if p == Path(p.anchor) and (sys.platform != "win32" or p.drive.upper() == _system_drive()):
        raise MirrorError("pick a folder, not the computer's own disk")
    if _drive_list(p):
        raise MirrorError("pick a folder, not the whole disk list")
    for what, other in (("the library drive", _db.VOLUME), ("the photolib data folder", _db.ROOT)):
        if _overlap(p, _real(other)):
            raise MirrorError(f"the backup can't be {what}, inside it, or a folder that contains it")
    for t in config.TARGETS:
        if t["id"] != self_id and _overlap(p, _real(t["path"])):
            raise MirrorError(f"that folder overlaps the backup target {t['name']!r}")
    if p.exists() and not p.is_dir():
        raise MirrorError("that path is a file, not a folder")
    if not p.exists() and not p.parent.is_dir():
        raise MirrorError("that folder doesn't exist (and neither does its parent)")
    m = read_marker(p) if p.is_dir() else None
    if m and (m.get("id") != self_id or (kind and m.get("kind") != kind)):
        raise MirrorError(f"that folder already belongs to another backup target ({m.get('kind')} {m.get('id')})")
    return p


def example_path():
    """A backup folder path in this OS's form, for messages and placeholders."""
    if sys.platform == "win32":
        return "E:\\Backup"
    if sys.platform == "darwin":
        return "/Volumes/Backup"
    return "/media/" + (drives._user() or "user") + "/Backup"


def _system_drive():
    return (os.environ.get("SystemDrive") or "C:").upper()


def _marker_ok(folder: Path, t) -> bool:
    m = read_marker(folder) if folder.is_dir() else None
    return bool(m) and m.get("id") == t["id"] and m.get("kind") == t["kind"]


def locate(t):
    """The target's folder as mounted now, or None (unplugged, missing, or the marker isn't ours)."""
    p = Path(t["path"])
    if _marker_ok(p, t):
        return p
    if t.get("volume"):
        found = mounted()
        found.sort(key=lambda d: d.name != t["volume"])            # the same name first; any drive after that
        for d in found:
            c = d.path / t["subpath"] if t.get("subpath") else d.path
            if c != p and _marker_ok(c, t):
                return c
    return None


# ---------- targets: add / edit / remove ----------

def _save_targets(ts):
    c = config.current()
    c["targets"] = ts
    try:
        config.save(_db.ROOT, c)
    except config.ConfigError as e:                  # SystemExit subclass: never let it escape a request
        raise MirrorError(str(e)) from None


def _clean_name(name, self_id=None):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        raise MirrorError("give the backup a name (up to 80 characters)")
    name = name.strip()
    if any(t["name"] == name and t["id"] != self_id for t in config.TARGETS):
        raise MirrorError(f"a backup target is already called {name!r}")
    return name


def _legacy_move_id():
    v = _read_json(legacy_path()) or {}
    for k in ("last_move_id", "max_move_log_id", "move_log_id", "max_id"):
        if isinstance(v.get(k), int) and not isinstance(v.get(k), bool):
            return v[k], v
    return None, v


def add(name, kind, path, import_legacy_watermark=False, con=None):
    if kind not in config.TARGET_KINDS:
        raise MirrorError("kind must be mirror or vault")
    name = _clean_name(name)
    tid = uuid.uuid4().hex[:12]
    p = validate_path(path, None, kind)
    p.mkdir(exist_ok=True)
    t = {"id": tid, "name": name, "kind": kind, "path": str(p), **_volume_of(p)}
    _write_json(p / MARKER, {"id": tid, "kind": kind})
    try:
        _save_targets([*targets(), t])
    except Exception:
        winfs.unlink(p / MARKER, missing_ok=True)
        raise
    if import_legacy_watermark and kind == "mirror":
        mid, raw = _legacy_move_id()
        if mid is not None:
            st = {"last_move_id": mid, "imported_legacy": True}
            at = raw.get("last_sync_at") or raw.get("at")
            if isinstance(at, (int, float)) and not isinstance(at, bool):
                st["last_sync_at"] = at / 1000 if at > 1e11 else at       # ms or s
            if con is not None:
                st["last_media_id"] = con.execute("SELECT COALESCE(MAX(id), 0) FROM media").fetchone()[0]
            write_state(tid, st)
            update_legacy()
    return t


def edit(tid, name=None, path=None, auto_sync=None):
    t = find(tid)
    if auto_sync is not None:
        if not isinstance(auto_sync, bool):
            raise MirrorError("auto_sync must be true or false")
        if auto_sync:
            t["auto_sync"] = True
        else:
            t.pop("auto_sync", None)                # off is the default: no key at all
    if name is not None:
        t["name"] = _clean_name(name, tid)
    if path is not None and _real(path) != _real(t["path"]):
        p = validate_path(path, tid, t["kind"])
        p.mkdir(exist_ok=True)
        _write_json(p / MARKER, {"id": tid, "kind": t["kind"]})
        t["path"] = str(p)
        t.pop("volume", None)
        t.pop("subpath", None)
        t.update(_volume_of(p))
    _save_targets([t if x["id"] == tid else x for x in targets()])
    return t


def remove(tid):
    """Forget the target. Backed-up files stay on the drive; only our marker goes, so the folder can be added again."""
    t = find(tid)
    if _job["running"] and _job["target_id"] == tid:
        raise Busy("that target is syncing: cancel it first")
    root = locate(t)
    _save_targets([x for x in targets() if x["id"] != tid])
    if root is not None:
        winfs.unlink(root / MARKER, missing_ok=True)
    winfs.unlink(state_dir() / f"{tid}.json", missing_ok=True)
    update_legacy()
    return {"removed": tid}


# ---------- state ----------

def read_state(tid):
    return _read_json(state_dir() / f"{tid}.json") or {}


def write_state(tid, st):
    _write_json(state_dir() / f"{tid}.json", st)


def mirror_watermarks():
    """[(target, last_move_id or None)] for every configured mirror."""
    return [(t, read_state(t["id"]).get("last_move_id")) for t in config.TARGETS if t["kind"] == "mirror"]


def update_legacy():
    """mirror_state.json = the lowest watermark across mirrors (never raised past a mirror that lags)."""
    marks = mirror_watermarks()
    if not marks or any(m is None for _, m in marks):
        return
    _write_json(legacy_path(), {"last_move_id": min(m for _, m in marks), "at": time.time(),
                                "mirrors": {t["id"]: m for t, m in marks}})


def status(t, con):
    """Cheap: the DB and the state file only (never walks the drive)."""
    st = read_state(t["id"])
    root = locate(t)
    lm, lmid, lsa = st.get("last_move_id"), st.get("last_media_id"), st.get("last_sync_at")
    moves = con.execute("SELECT count(*) FROM move_log WHERE state = 'done' AND id > ?", (lm or 0,)).fetchone()[0]
    if lmid is None:
        new = con.execute("SELECT count(*) FROM media WHERE content_hash IS NOT NULL").fetchone()[0]
        edited = 0
    else:
        new = con.execute("SELECT count(*) FROM media WHERE id > ? AND content_hash IS NOT NULL", (lmid,)).fetchone()[0]
        edited = con.execute("SELECT count(*) FROM media WHERE id <= ? AND mtime_ns > ? AND content_hash IS NOT NULL",
                             (lmid, int(((lsa or 0) + WINDOW) * 1e9))).fetchone()[0] if lsa else 0   # WINDOW: exFAT/OS rounding
    pending = moves + new + edited
    age = None if lsa is None else max(0, int((time.time() - lsa) // 86400))
    return {"attached": root is not None, "resolved_path": str(root) if root else None,
            "days_since": age, "stale": bool(pending) and (age is None or age >= STALE_DAYS),
            "last_sync_at": lsa, "last_move_id": lm, "last_media_id": lmid,
            "last_verified": st.get("last_verified"), "last_error": st.get("last_error"),
            "last_result": st.get("last_result"), "never_synced": lsa is None,
            "pending_changes": pending,
            "pending": {"moves": moves, "new": new, "edited": edited}}


# ---------- the job (one at a time, in the background) ----------

_run_lock = threading.Lock()                  # one sync at a time, however it was started
_job_lock = threading.Lock()
_job = {"running": False, "target_id": None, "dry_run": False, "auto": False, "step": None, "done": 0, "total": 0,
        "error": None, "result": None, "started_at": None, "finished_at": None}
_cancel = threading.Event()
_thread = None


def progress_state():
    with _job_lock:
        return dict(_job)


def _set(**kw):
    with _job_lock:
        _job.update(kw)


def overdue(con):
    """[{id, name, days}] for stale targets (status()["stale"]). Cheap for the rest: only targets whose last sync
    is old (or never) get their pending changes counted. days is None for one never synced."""
    out, now = [], time.time()
    for t in targets():
        lsa = read_state(t["id"]).get("last_sync_at")
        if lsa is not None and now - lsa < STALE_DAYS * 86400:
            continue
        s = status(t, con)
        if s["stale"]:
            out.append({"id": t["id"], "name": t["name"], "days": s["days_since"]})
    return out


_seen_attached = set()                        # auto_tick: targets already attached (synced or skipped) this time


def auto_tick(connect):
    """Start an automatic sync for an auto_sync target whose drive has just been attached (or was attached when
    the server started). Once per attach: unplug and plug in again for another. A target with nothing to copy is
    only marked as seen. Returns the target id it started, or None. While another sync runs it waits for a later
    tick. Never raises (it runs in a background loop)."""
    for t in targets():
        try:
            if locate(t) is None:
                _seen_attached.discard(t["id"])
                continue
            if t["id"] in _seen_attached:
                continue
            if not t.get("auto_sync"):
                _seen_attached.add(t["id"])           # turning it on later waits for the next attach
                continue
            if progress_state()["running"]:
                return None
            con = connect()
            try:
                s = status(t, con)
            finally:
                con.close()
            _seen_attached.add(t["id"])
            if not s["pending_changes"] and not s["never_synced"]:
                continue
            start(t["id"], connect=connect, auto=True)
            return t["id"]
        except Busy:
            return None
        except Exception:
            _seen_attached.add(t["id"])               # a broken target is not retried every minute
    return None


def start(tid, dry_run=False, connect=None, auto=False):
    global _thread
    t = find(tid)
    if locate(t) is None:
        raise Busy(f"{t['name']} isn't attached: plug in the drive or check the folder")
    with _job_lock:
        if _job["running"]:
            raise Busy("a backup is already running")
        _job.update(running=True, target_id=tid, dry_run=bool(dry_run), auto=bool(auto), step="starting", done=0, total=0,
                    error=None, result=None, started_at=time.time(), finished_at=None)
    _cancel.clear()
    connect = connect or _db.connect

    def run():
        con = None
        try:
            con = connect()
            res = sync(t, dry_run=bool(dry_run), con=con,
                       progress=lambda step, done, total: _set(step=step, done=done, total=total),
                       cancel_event=_cancel)
            _set(result=res, step="done")
        except Cancelled:
            _set(error="cancelled", step="cancelled")
        except Exception as e:                     # shown in the UI; the state file has it too
            _set(error=str(e) or type(e).__name__, step="failed")
        finally:
            if con is not None:
                con.close()
            _set(running=False, finished_at=time.time())

    _thread = threading.Thread(target=run, name="photolib-mirror", daemon=True)
    _thread.start()
    return progress_state()


def cancel():
    _cancel.set()
    return progress_state()


def shutdown(timeout=5):
    """server.stop(): no half-running backup left behind. Cancel (checked between file chunks) and wait up to
    `timeout`. True once no backup thread is running."""
    cancel()
    t = _thread
    if t is None or not t.is_alive() or t is threading.current_thread():
        return True
    t.join(max(0.0, timeout))
    return not t.is_alive()


# ---------- sync ----------

def _check(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise Cancelled()


def _safe_rel(rel):
    parts = rel.split("/")
    return bool(rel) and not rel.startswith("/") and all(x not in ("", ".", "..") for x in parts)


def net_moves(rows):
    """Consecutive moves of one file folded into (original path -> final path); no-ops dropped."""
    origin = {}
    for src, dst in rows:
        o = origin.pop(src, src)
        origin[dst] = o
    return [(o, d) for d, o in origin.items() if o != d]


def _replay(root: Path, pairs, dry_run, cancel_event):
    """Rename on the target. Two phases (all sources to temp names, then to their destinations), so swaps and chains
    (A->B, C->A) never clobber each other. Missing sources are skipped: the sync copies what's left."""
    pre = lib_dir() + "/"
    pairs = [(s, d) for s, d in pairs if s.startswith(pre) and d.startswith(pre) and _safe_rel(s) and _safe_rel(d)]
    if dry_run:
        return {"renamed": sum((root / s).is_file() for s, _ in pairs), "skipped": 0, "conflicts": 0}
    staged, skipped = [], 0
    tag = uuid.uuid4().hex[:8]
    for i, (s, d) in enumerate(pairs):
        _check(cancel_event)
        sp = root / s
        if not sp.is_file() or sp.is_symlink():
            skipped += 1
            continue
        tmp = sp.with_name(f".photolib-replay-{tag}-{i}")
        winfs.rename(sp, tmp)
        staged.append((tmp, root / d, sp))
    renamed = conflicts = 0
    for tmp, dp, sp in staged:                     # never cancelled half way: temp names must not be left behind
        if dp.exists():
            conflicts += 1
            if not sp.exists():
                winfs.rename(tmp, sp)
            else:
                winfs.unlink(tmp)
            continue
        dp.parent.mkdir(parents=True, exist_ok=True)
        winfs.rename(tmp, dp)
        renamed += 1
    return {"renamed": renamed, "skipped": skipped, "conflicts": conflicts}


PART = ".photolib-part"
_CHUNK = 8 << 20


def _case_insensitive(d: Path):
    """Does the target's file system fold case (exFAT, NTFS, default APFS)? Looked up on a name already there."""
    probes = [d, *list(d.iterdir())[:50]] if d.is_dir() else [d]
    for p in probes:
        if p.name != p.name.swapcase():
            return os.path.lexists(p.with_name(p.name.swapcase()))
    return os.name == "nt" or sys.platform == "darwin"


def _key(name, ci):
    import unicodedata
    n = unicodedata.normalize("NFC", name)
    return n.casefold() if ci else n


def _entries(p: Path):
    try:
        with os.scandir(winfs.long_path(p)) as it:
            return sorted(it, key=lambda e: e.name)
    except FileNotFoundError:
        return []


def _copy_file(s: Path, d: Path, mtime_ns, cancel_event):
    part = d.with_name(d.name + PART)
    try:
        with open(winfs.long_path(s), "rb") as fi, open(winfs.long_path(part), "wb") as fo:
            while True:
                _check(cancel_event)
                b = fi.read(_CHUNK)
                if not b:
                    break
                fo.write(b)
        os.utime(winfs.long_path(part), ns=(mtime_ns, mtime_ns))
        winfs.replace(part, d)
    finally:
        winfs.unlink(part, missing_ok=True)


def _sync_tree(src: Path, dst: Path, cancel_event, dry_run, on_item=None):
    """Make dst/ match src/, like `rsync -rt --delete --modify-window=2 --exclude=/MARKER`. Returns the changed items:
    relative paths copied, and "deleting <rel>" per file deleted. Symlinks in src are skipped; never followed in dst."""
    if not dry_run:
        dst.mkdir(parents=True, exist_ok=True)
    ci = _case_insensitive(dst)
    items, errors = [], []

    def note(x):
        items.append(x)
        if on_item:
            on_item(len(items))

    def delete(p: Path, rel, is_dir):
        if is_dir:
            for e in _entries(p):
                delete(Path(e.path), f"{rel}/{e.name}", e.is_dir(follow_symlinks=False))
            if not dry_run:
                os.rmdir(winfs.long_path(p))
        else:
            note(f"deleting {rel}")
            if not dry_run:
                winfs.unlink(p, missing_ok=True)

    def walk(s: Path, d: Path, rel):
        _check(cancel_event)
        srcs = {}
        for e in _entries(s):
            if e.is_symlink() or (not rel and e.name == MARKER):
                continue
            k = _key(e.name, ci)
            if k in srcs:
                errors.append(f"{rel}/{e.name}: clashes with {srcs[k].name} on the target (names differ only in case)")
                continue
            srcs[k] = e
        have = {}
        for e in _entries(d):                       # deletes first: frees space, clears file<->folder swaps
            _check(cancel_event)
            r = f"{rel}/{e.name}" if rel else e.name
            if not rel and e.name == MARKER:
                continue
            se = srcs.get(_key(e.name, ci))
            link = e.is_symlink()
            d_dir = not link and e.is_dir()
            try:
                if se is None or link or d_dir != se.is_dir(follow_symlinks=False) or _key(e.name, ci) in have:
                    delete(Path(e.path), r, d_dir)
                    continue
                if e.name != se.name:               # same file, other case/normalisation: rename, never re-copy
                    if not dry_run:
                        tmp = d / f".{uuid.uuid4().hex[:8]}.photolib-case"
                        winfs.rename(e.path, tmp)
                        winfs.rename(tmp, d / se.name)
                have[_key(e.name, ci)] = None if d_dir else os.stat(winfs.long_path(d / (se.name if not dry_run else e.name)))
            except OSError as x:
                errors.append(f"{r}: {x}")
        for k, e in srcs.items():
            r = f"{rel}/{e.name}" if rel else e.name
            try:
                if e.is_dir(follow_symlinks=False):
                    if not dry_run:
                        os.makedirs(winfs.long_path(d / e.name), exist_ok=True)
                    walk(s / e.name, d / e.name, r)
                    continue
                st = e.stat(follow_symlinks=False)
                old = have.get(k)
                if old is not None and old.st_size == st.st_size and abs(old.st_mtime - st.st_mtime) <= WINDOW:
                    continue
                if not dry_run:
                    _copy_file(s / e.name, d / e.name, st.st_mtime_ns, cancel_event)
                note(r)
            except FileNotFoundError:
                continue                            # vanished while copying (a live library): fine
            except Cancelled:
                raise
            except OSError as x:
                errors.append(f"{r}: {x}")

    walk(src, dst, "")
    _check(cancel_event)
    if errors:
        raise MirrorError(f"{len(errors)} file(s) failed: " + "; ".join(errors[:5]))
    return items


def _fresh_snapshot():
    """the backup carries today's database, not the one from the last shutdown."""
    from . import server                           # late: server imports this module
    if organize._lock.acquire(timeout=30):         # not mid-move; released before any copying starts
        try:
            server.snapshot()
        finally:
            organize._lock.release()
    else:
        server.snapshot()


def _marks(con):
    with organize._lock:
        mm = con.execute("SELECT COALESCE(MAX(id), 0) FROM move_log").fetchone()[0]
        md = con.execute("SELECT COALESCE(MAX(id), 0) FROM media").fetchone()[0]
    return mm, md


def _verify(pairs):
    """sha256 of up to VERIFY_N (source, copy) pairs."""
    pairs = [(s, d) for s, d in pairs if s.is_file()]
    sample = random.sample(pairs, min(VERIFY_N, len(pairs)))
    bad = [str(d) for s, d in sample if not d.is_file() or media.sha256(s) != media.sha256(d)]
    return {"checked": len(sample), "ok": len(sample) - len(bad), "bad": bad[:5], "at": time.time()}


def _db_sample(con, n=VERIFY_N * 3):
    pre = lib_dir() + "/"
    return [r[0] for r in con.execute(
        "SELECT rel_path FROM media WHERE content_hash IS NOT NULL AND rel_path LIKE ? ORDER BY random() LIMIT ?",
        (pre + "%", n))]


def sync(t, dry_run=False, con=None, progress=None, cancel_event=None):
    """Bring target `t` up to date (or, dry_run, say what that would do). Raises Busy, Cancelled, MirrorError."""
    if not _run_lock.acquire(blocking=False):
        raise Busy("a backup is already running")
    own = con is None
    con = con or _db.connect()
    prog = progress or (lambda *a: None)
    try:
        root = locate(t)
        if root is None:
            raise Busy(f"{t['name']} isn't attached")
        prog("snapshot", 0, 0)
        if not dry_run:
            _fresh_snapshot()
        max_move, max_media = _marks(con)              # taken before the replay
        st = read_state(t["id"])
        try:
            if t["kind"] == "mirror":
                res = _sync_mirror(t, root, con, st, max_move, dry_run, prog, cancel_event)
            else:
                res = _sync_vault(t, root, con, dry_run, prog, cancel_event)
        except Cancelled:
            if not dry_run:
                write_state(t["id"], {**st, "last_error": "cancelled", "last_error_at": time.time()})
            raise
        except Exception as e:
            if not dry_run:
                write_state(t["id"], {**st, "last_error": str(e), "last_error_at": time.time()})
            raise
        res.update(kind=t["kind"], dry_run=dry_run, target=str(root))
        if not dry_run:
            new = {**st, "last_sync_at": time.time(), "last_move_id": max_move, "last_media_id": max_media,
                   "last_verified": res.get("verified"), "last_error": None, "last_result":
                   {k: v for k, v in res.items() if k not in ("verified", "sample")}}
            new.pop("imported_legacy", None)
            write_state(t["id"], new)
            if t["kind"] == "mirror":
                update_legacy()
        return res
    finally:
        if own:
            con.close()
        _run_lock.release()


def _copy_config(dst_dir: Path):
    """The library's config.json beside the snapshots, so a mirror opened as the library (storage.promote) keeps
    the folder settings. Written whole (temp file, then replace); its "targets" are cleared when promoted."""
    src = _db.ROOT / "config.json"
    if not src.is_file():
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    tmp = dst_dir / ".config.json.mirror-tmp"
    shutil.copyfile(src, tmp)
    winfs.replace(tmp, dst_dir / "config.json")


def _sync_mirror(t, root, con, st, max_move, dry_run, prog, cancel_event):
    lib = lib_dir()
    last = st.get("last_move_id") or 0
    rows = con.execute("SELECT src, dst FROM move_log WHERE id > ? AND id <= ? AND state = 'done' ORDER BY id",
                       (last, max_move)).fetchall()
    pairs = net_moves([(r[0], r[1]) for r in rows])
    prog("replaying moves", 0, len(pairs))
    replay = _replay(root, pairs, dry_run, cancel_event)
    snaps = _db.ROOT / "snapshots"
    jobs = [(_db.VOLUME / lib, root / lib)]
    if snaps.is_dir():
        jobs.append((snaps, root / _db.ROOT.name / "snapshots"))
    prog("comparing", 0, 0)
    planned = [_sync_tree(s, d, cancel_event, dry_run=True) for s, d in jobs]
    total = sum(len(p) for p in planned)
    deletes = sum(1 for p in planned for x in p if x.startswith("deleting "))
    if dry_run:
        sample = [x for p in planned for x in p][:50]
        return {"renames": replay["renamed"], "copies": total - deletes, "deletes": deletes, "sample": sample}
    done = 0
    prog("copying", 0, total)
    for s, d in jobs:
        base = done
        items = _sync_tree(s, d, cancel_event, dry_run=False, on_item=lambda n: prog("copying", base + n, total))
        done = base + len(items)
    _copy_config(root / _db.ROOT.name)
    prog("verifying", total, total)
    rels = _db_sample(con)
    verified = _verify([(_db.VOLUME / r, root / r) for r in rels])
    return {"renames": replay["renamed"], "rename_skipped": replay["skipped"], "rename_conflicts": replay["conflicts"],
            "copies": total - deletes, "deletes": deletes, "verified": verified}


def _vault_files(src: Path):
    """Library files, relative to it; the Trash, our marker and Finder litter left out."""
    trash = organize.TRASH.split("/", 1)[1] if "/" in organize.TRASH else ".photolib-trash"
    out = []
    for d, dirs, fs in os.walk(src):
        rel_d = to_rel(d, src)
        if rel_d == ".":
            dirs[:] = [x for x in dirs if x != trash and x not in SYSTEM_DIRS]
        dirs.sort()
        for f in sorted(fs):
            if f in SKIP_NAMES or f.startswith(".photolib-replay-") or f.endswith(".vault-tmp"):
                continue
            out.append(f if rel_d == "." else f"{rel_d}/{f}")
    return out


def _copy_new(s: Path, d: Path):
    """Copy to a path that must not exist; never replaces anything."""
    d.parent.mkdir(parents=True, exist_ok=True)
    tmp = d.with_name(f".{d.name}.{uuid.uuid4().hex[:6]}.vault-tmp")
    try:
        shutil.copyfile(s, tmp)
        try:
            st = s.stat()
            os.utime(tmp, (st.st_atime, st.st_mtime))
        except OSError:
            pass
        if d.exists():
            raise FileExistsError(d)
        winfs.rename(tmp, d)
    finally:
        winfs.unlink(tmp, missing_ok=True)


def vault_name(d: Path, h: str) -> Path:
    return d.with_name(f"{d.stem} (vault-{h[:8]}){d.suffix}")


def _sync_vault(t, root, con, dry_run, prog, cancel_event):
    lib = lib_dir()
    src, dst = _db.VOLUME / lib, root / lib
    prog("comparing", 0, 0)
    rels = _vault_files(src)
    total = len(rels)
    copied, versions, same, changed, failed = [], [], 0, 0, []
    prog("copying", 0, total)
    for i, rel in enumerate(rels, 1):
        _check(cancel_event)
        if i % 50 == 0:
            prog("copying", i, total)
        s, d = src / rel, dst / rel
        try:
            ss = s.stat()
            if not d.exists():
                if not dry_run:
                    _copy_new(s, d)
                copied.append((s, d))
                continue
            ds = d.stat()
            if ss.st_size == ds.st_size and abs(ss.st_mtime - ds.st_mtime) <= WINDOW:
                same += 1
                continue
            if dry_run:
                changed += 1
                continue
            hs = media.sha256(s)
            if hs == media.sha256(d):
                same += 1
                continue
            c = vault_name(d, hs)
            if c.exists():                         # this version is already kept (e.g. an edited .xmp)
                if c.stat().st_size == ss.st_size and media.sha256(c) == hs:
                    same += 1
                else:
                    failed.append(rel)
                continue
            _copy_new(s, c)
            versions.append((s, c))
        except FileNotFoundError:
            continue                               # gone since the walk
        except OSError as e:
            failed.append(f"{rel}: {e}")
    snap = None
    snaps = _db.ROOT / "snapshots" / "library.db"
    if not dry_run and snaps.is_file():
        _check(cancel_event)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        snap = root / _db.ROOT.name / "snapshots" / stamp / "library.db"
        if not snap.exists():
            _copy_new(snaps, snap)
    prog("verifying", total, total)
    res = {"files": total, "copies": len(copied), "versions": len(versions), "unchanged": same,
           "failed": len(failed), "failed_sample": failed[:5]}
    if dry_run:
        res.update(changed=changed, sample=[to_rel(d, root) for _, d in copied[:50]])
        return res
    checks = copied + versions
    if not checks:                                 # nothing new: check that some old copies still read back
        checks = [(src / r, dst / r) for r in random.sample(rels, min(len(rels), VERIFY_N * 3))]
        checks = [(s, d) for s, d in checks if d.is_file() and d.stat().st_size == s.stat().st_size]
    res["verified"] = _verify(checks)
    res["snapshot"] = to_rel(snap, root) if snap else None
    return res
