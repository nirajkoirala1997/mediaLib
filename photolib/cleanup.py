"""Remove dump folders that approvals and trashing have emptied.

A folder inside a dump (group.SOURCES) is offered for removal when, on disk, it holds nothing but Finder
litter (.DS_Store, ._*, Thumbs.db, desktop.ini) and the library knows of no file in it outside the Trash.
Any .xmp, any media, any other file (or a file left out of organised/ on purpose) keeps it.
Hand-made folders, organised/ and the Trash are never touched.

Only folders that files moved out of (move_log) are looked at, so nothing walks the whole SSD.

  empty_folders(db)            topmost empty dump folders: [{path, litter}]
  remove(db, paths=None)       litter -> Trash (journaled), folders removed bottom-up, recorded for undo
  undo(db, batch)              recreate the folders, put the litter back
  delete_folder(db, path, ...) you asked: its files -> Trash (one batch), then the folder tree is removed
"""
import contextlib
import os
import time
import uuid

from . import organize
from .db import VOLUME
from . import config
from .paths import is_litter, to_rel
from .group import SOURCES
from .organize import LIB, TRASH, MoveError, top_folder

_litter = is_litter


def _scan(volume, rel):
    """(empty?, litter files) for folder `rel` on disk, looking at everything below it."""
    litter = []
    for d, dirs, files in os.walk(volume / rel):
        for f in files:
            if not _litter(f):
                return False, []
            litter.append(to_rel(os.path.join(d, f), volume))
    return True, litter


def _known_inside(db, rel):
    esc = rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return db.execute(f"SELECT 1 FROM media WHERE rel_path LIKE ? ESCAPE '\\' AND {organize.PRESENT} LIMIT 1",
                      (esc + "/%",)).fetchone() is not None


def empty_folders(db, volume=None):
    volume = volume or VOLUME
    dirs = set()
    for (src,) in db.execute("SELECT DISTINCT src FROM move_log WHERE state = 'done'"):
        if top_folder(src) not in SOURCES:
            continue
        d = src.rsplit("/", 1)[0]
        while d.count("/") >= 1:                       # up to and including the dump's own folder
            if d != f"{LIB}/{config.INBOX_DIR}":                     # Inbox/ stays: it is where new photos land
                dirs.add(d)
            d = d.rsplit("/", 1)[0]
    found = {}
    for d in dirs:
        if not (volume / d).is_dir() or _known_inside(db, d):
            continue
        empty, litter = _scan(volume, d)
        if empty:
            found[d] = litter
    top = sorted(d for d in found if not any(d.startswith(e + "/") for e in found))
    return [{"path": d, "litter": len(found[d])} for d in top]


def remove(db, paths=None, volume=None):
    volume = volume or VOLUME
    offer = {f["path"] for f in empty_folders(db, volume)}
    if paths is not None:
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise MoveError("bad paths")
        if not set(paths) <= offer:
            raise MoveError("only empty dump folders can be removed")
        offer = set(paths)
    if not offer:
        raise MoveError("no empty folders to remove")
    return _remove(db, uuid.uuid4().hex[:12], offer, volume)


def _remove(db, batch, paths, volume, *, _locked=False):
    """Litter to TRASH/<batch> (journaled), then the empty folders bottom-up, recorded in folder_removal.
    `_locked`: the caller already holds organize._lock (organize.move_folders)."""
    removed, kept = [], []
    with contextlib.nullcontext() if _locked else organize._lock:
        for d in sorted(paths):
            organize.check_folder(d)
            empty, litter = _scan(volume, d)            # again, right before touching anything
            if not empty:
                kept.append(d)
                continue
            plan = [(None, f, f"{TRASH}/{batch}/{f[len(LIB) + 1:]}") for f in litter]
            for _, _, dst in plan:
                os.makedirs((volume / dst).parent, exist_ok=True)
            _, failed = organize._run(db, batch, plan)
            if failed:
                kept.append(d)
                continue
            gone = []
            for sub, _, _ in sorted(os.walk(volume / d), key=lambda w: -len(w[0])):   # deepest first
                try:
                    os.rmdir(sub)
                    gone.append(to_rel(sub, volume))
                except OSError:
                    break
            now = int(time.time() * 1000)
            with db:
                db.executemany("INSERT INTO folder_removal(batch, path, at, state) VALUES (?,?,?, 'removed')",
                               [(batch, g, now) for g in gone])
            (kept if (volume / d).exists() else removed).append(d)
    return {"batch": batch, "removed": removed, "kept": kept}


def emptied(db, srcs, volume=None):
    """Folders that `srcs` (files just moved out or trashed) left empty, topmost first:
    {"dump": [...], "own": [...]}. Dump folders go on their own; your own (hand-made) ones are asked about.
    Never the library root, a dump's or hand-made folder's own top folder, Inbox/, organised/ or the Trash."""
    volume = volume or VOLUME
    dirs = set()
    for src in srcs:
        top = top_folder(src)
        if top not in SOURCES and top not in config.HANDMADE:
            continue
        d = src.rsplit("/", 1)[0]
        while d.count("/") >= 2:                       # below Photos/<top>
            dirs.add(d)
            d = d.rsplit("/", 1)[0]
    found = {}
    for d in dirs:
        if not (volume / d).is_dir() or _known_inside(db, d):
            continue
        empty, litter = _scan(volume, d)
        if empty:
            found[d] = litter
    top = sorted(d for d in found if not any(d.startswith(e + "/") for e in found))
    return {"dump": [d for d in top if top_folder(d + "/x") in SOURCES],
            "own": [d for d in top if top_folder(d + "/x") in config.HANDMADE]}


def tidy_after(db, batch, volume=None):
    """After a move or trash batch: remove the dump folders it emptied (same batch, so one Undo brings all back)
    and list your own folders it emptied, for the page to ask about."""
    volume = volume or VOLUME
    srcs = [r[0] for r in db.execute("SELECT src FROM move_log WHERE batch = ? AND state = 'done'", (batch,))]
    e = emptied(db, srcs, volume)
    r = _remove(db, batch, e["dump"], volume) if e["dump"] else {"removed": []}
    return {"folders_removed": r["removed"], "empty_own": e["own"]}


def remove_own(db, batch, paths, volume=None):
    """Remove your own folders that `batch` emptied (you said so), joining that batch's Undo."""
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise MoveError("bad paths")
    srcs = [r[0] for r in db.execute("SELECT src FROM move_log WHERE batch = ? AND state = 'done'", (batch,))]
    ok = set(emptied(db, srcs, volume)["own"])
    if not paths or not set(paths) <= ok:
        raise MoveError("only folders this change emptied can be removed")
    return _remove(db, batch, paths, volume or VOLUME)


def _undeletable(path):
    return path == LIB or path in (f"{LIB}/{config.INBOX_DIR}", f"{LIB}/{organize.ORGANISED}")


def _folder_contents(db, path, volume):
    """(present media rows inside `path` at any depth, every other file on disk below it, Finder litter and
    hidden files included, and the number of subfolders)."""
    esc = path.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    media = db.execute(f"SELECT id, rel_path, size FROM media WHERE rel_path LIKE ? ESCAPE '\\' AND {organize.PRESENT}",
                       (esc + "/%",)).fetchall()
    known = {r["rel_path"] for r in media}
    others, subs = [], 0
    for d, dirs, files in os.walk(volume / path):
        subs += len(dirs)
        for f in files:
            rel = to_rel(os.path.join(d, f), volume)
            if rel not in known:
                others.append(rel)
    return media, sorted(others), subs


LIST_MAX = 300                                          # files named in the preview; the count is always exact


def _size(volume, rel):
    try:
        return os.lstat(volume / rel).st_size
    except OSError:
        return 0


def delete_folder(db, path, confirm=(), preview=False, progress=None, expect=None, volume=None):
    """Delete a library folder the way the rest of the app deletes: its photos and videos go to the Trash as one
    batch, every other file in it (sidecars, notes, hidden and Finder files) rides along in that batch, then the
    emptied folder tree is removed and recorded in the same batch. One Undo brings back files and folders;
    Empty Trash deletes them for good. A batch without photos still gets its Trash row, so Empty Trash sees it.
    Never the library root, Inbox/ or organised/. A hand-made folder needs its top folder in `confirm`.
    `preview`: nothing is touched; returns what would go, naming the other files (`files`, path inside the folder).
    `expect` {"photos", "others"}: the counts the person saw; if the folder changed since, nothing happens."""
    volume = volume or VOLUME
    if not isinstance(path, str):
        raise MoveError("bad folder")
    organize.check_folder(path)
    if _undeletable(path):
        raise MoveError("this folder can't be deleted")
    media, others, subs = _folder_contents(db, path, volume)
    if preview:
        return {"path": path, "photos": len(media), "others": len(others), "subfolders": subs,
                "bytes": sum(r["size"] or 0 for r in media), "other_bytes": sum(_size(volume, f) for f in others),
                "files": [f[len(path) + 1:] for f in others[:LIST_MAX]]}
    if isinstance(expect, dict) and (expect.get("photos"), expect.get("others")) != (len(media), len(others)):
        raise MoveError("the folder changed since you looked: try again")
    top = organize.top_folder(path + "/x")
    if top in config.HANDMADE and top not in (confirm or ()):
        raise organize.NeedsConfirm([top])
    trashed, nbytes, failed = 0, 0, []
    if media:
        r = organize.trash(db, [m["id"] for m in media], confirm, progress=progress)
        batch, trashed, nbytes, failed = r["batch"], r["trashed"], r["bytes"], list(r["failed"])
        if failed:
            return {"batch": batch, "trashed": trashed, "bytes": nbytes, "failed": failed,
                    "removed": [], "kept": [path]}
    else:
        batch = uuid.uuid4().hex[:12]
    # Whatever the trash didn't take (sidecars left behind, notes, unsupported and hidden files) joins the batch.
    _, rest, _ = _folder_contents(db, path, volume)
    if rest:
        plan = [(None, f, f"{TRASH}/{batch}/{f[len(LIB) + 1:]}") for f in rest]
        for _, _, dst in plan:
            os.makedirs((volume / dst).parent, exist_ok=True)
        rest_bytes = sum(_size(volume, f) for f in rest)
        with organize._lock:
            ok, bad = organize._run(db, batch, plan)
            moved = len(plan) - len(bad)
            if moved and not media:                    # files only: a Trash row of its own, for Empty Trash
                with db:
                    db.execute("INSERT INTO trash(batch, at, files, bytes, state) VALUES (?,?,0,?, 'trashed')",
                               (batch, int(time.time() * 1000), rest_bytes))
        if bad:
            return {"batch": batch, "trashed": trashed, "bytes": nbytes, "failed": bad,
                    "removed": [], "kept": [path]}
    r = _remove(db, batch, [path], volume)
    return {"batch": batch, "trashed": trashed, "bytes": nbytes, "failed": failed, "others": len(rest),
            "removed": r["removed"], "kept": r["kept"]}


def restore_dirs(db, batch, volume=None):
    """Recreate folders a batch removed (its files come back with organize.undo)."""
    volume = volume or VOLUME
    rows = db.execute("SELECT path FROM folder_removal WHERE batch = ? AND state = 'removed' ORDER BY length(path)",
                      (batch,)).fetchall()
    for r in rows:
        os.makedirs(volume / r["path"], exist_ok=True)
    if rows:
        with db:
            db.execute("UPDATE folder_removal SET state = 'restored' WHERE batch = ?", (batch,))
    return len(rows)


def undo(db, batch, volume=None):
    volume = volume or VOLUME
    with organize._lock:
        rows = db.execute("SELECT id, path FROM folder_removal WHERE batch = ? AND state = 'removed' ORDER BY length(path)",
                          (batch,)).fetchall()
        if not rows:
            raise MoveError("nothing to undo")
        for r in rows:
            os.makedirs(volume / r["path"], exist_ok=True)
        with db:
            db.execute("UPDATE folder_removal SET state = 'restored' WHERE batch = ?", (batch,))
        failed = []
        if db.execute("SELECT 1 FROM move_log WHERE batch = ? AND state = 'done'", (batch,)).fetchone():
            failed = organize.undo(db, batch, _locked=True)["failed"]          # the Finder litter, back where it was
            organize._prune(batch)
        return {"folders": len(rows), "failed": failed}
