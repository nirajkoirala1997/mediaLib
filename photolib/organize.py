"""Moving originals between folders — for real, on disk.

Safety rules:
  * Only inside the library folder (LIB). Paths are validated and resolved; no '..', no dot-dirs.
  * Never overwrite: rename_excl() refuses if the target exists (atomically on macOS and Linux).
    Name clashes get ' (1)', ' (2)'… — the same suffix for a whole companion group.
  * Journal first: each rename is logged 'pending' before it happens, 'done' after.
  * Companions travel together: Live Photo videos (<stem>.mov, <stem>_3.mov), RAW+JPEG pairs,
    and <stem>.xmp sidecars.
"""
import contextlib
import ctypes
import ctypes.util
import errno
import json
import os
import sys
import threading
import time
import uuid

from . import winfs
from .config import HANDMADE
from .paths import check_new_name, is_litter, remove_if_empty, safe_rel, to_rel
from .db import LIB_DIR, VOLUME

LIB = LIB_DIR
TRASH = f"{LIB}/.photolib-trash"
HIDDEN = f"{LIB}/.photolib-hidden"      # hidden photos (PLAN 3.5): out of casual sight, NOT security
PERSONAL = f"{LIB}/.photolib-personal"  # Personal: behind a password in every client (personal.py); not encrypted
# SQL predicates on rel_path. Exact prefix tests ('_' is a LIKE wildcard).
TRASHED = f"substr(rel_path, 1, {len(TRASH) + 1}) = '{TRASH}/'"
HIDDEN_SQL = f"substr(rel_path, 1, {len(HIDDEN) + 1}) = '{HIDDEN}/'"
PERSONAL_SQL = f"substr(rel_path, 1, {len(PERSONAL) + 1}) = '{PERSONAL}/'"
# PRESENT: on disk and not in the Trash, hidden included (scan, pairing, bookkeeping, backups).
PRESENT = f"NOT ({TRASHED})"
# VISIBLE: what people see: PRESENT and not hidden (every view, search, suggestion, export).
VISIBLE = f"({PRESENT} AND NOT ({HIDDEN_SQL}) AND NOT ({PERSONAL_SQL}))"
# SECRET: hidden now, or hidden when it went to the Trash. What a Guest phone may never reach by id.
SECRET = f"instr(rel_path, '/{HIDDEN.rsplit('/', 1)[1]}/') > 0"
# LOCKED: in Personal now, or in Personal when it went to the Trash. Nobody reaches it by id or hash while locked.
_PSEG = f"/{PERSONAL.rsplit('/', 1)[1]}/"
LOCKED = f"instr(rel_path, '{_PSEG}') > 0"


def sql(pred, alias):
    """A predicate for a table alias: sql(VISIBLE, 'm')."""
    return pred.replace("rel_path", f"{alias}.rel_path")


def live_paired(alias="media"):
    """SQL: true when this row has a Live Photo partner that is not in the Trash.
    Trashing moves a file but keeps live_pair_id, so views test the partner, not just the column:
    a paired .mov hides only behind a still you can see, and a still shows "Live" only while its
    video is around."""
    return (f"({alias}.live_pair_id IS NOT NULL AND EXISTS (SELECT 1 FROM media lp "
            f"WHERE lp.id = {alias}.live_pair_id AND {sql(PRESENT, 'lp')}))")
# HANDMADE (config.json "handmade"): the user's own folders: read only for proposals; a manual
# delete asks first.
_lock = threading.Lock()

RENAME_EXCL = 0x00000004            # macOS renamex_np
RENAME_NOREPLACE = 1                # Linux renameat2
AT_FDCWD = -100


def _libc_fn(name):
    try:
        lib = ctypes.CDLL(ctypes.util.find_library("c") if sys.platform.startswith("linux") else None, use_errno=True)
        return getattr(lib, name)
    except (OSError, AttributeError, TypeError):
        return None


_renamex_np = _libc_fn("renamex_np") if sys.platform == "darwin" else None
_renameat2 = _libc_fn("renameat2") if sys.platform.startswith("linux") else None
if _renamex_np:
    _renamex_np.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
if _renameat2:
    _renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)


class MoveError(Exception):
    pass


class NeedsConfirm(MoveError):
    """Deleting from a hand-made folder: the UI must name the folder and ask again."""
    def __init__(self, folders):
        super().__init__("confirm deleting from " + ", ".join(folders))
        self.folders = folders


def in_trash(rel):
    return rel.startswith(TRASH + "/")


def in_hidden(rel):
    return rel.startswith(HIDDEN + "/")


def in_personal(rel):
    return rel.startswith(PERSONAL + "/")


def touches_personal(rel):
    """True for a path in Personal, or one that was in Personal when it went to the Trash."""
    return _PSEG in (rel or "")


def is_locked(db, mid):
    """True when media `mid` is in Personal, or was when trashed."""
    try:
        mid = int(mid)
    except (TypeError, ValueError):
        return False
    return db.execute(f"SELECT 1 FROM media WHERE id = ? AND {LOCKED}", (mid,)).fetchone() is not None


def hash_locked(db, h):
    """True when any file with content hash `h` is in Personal (or was when trashed)."""
    return db.execute(f"SELECT 1 FROM media WHERE content_hash = ? AND {LOCKED} LIMIT 1", (h,)).fetchone() is not None


class Locked(MoveError):
    """The batch touches Personal and Personal is locked."""


def is_secret(db, mid):
    """True when media `mid` is hidden, or was hidden when trashed."""
    try:
        mid = int(mid)
    except (TypeError, ValueError):
        return False
    return db.execute(f"SELECT 1 FROM media WHERE id = ? AND {SECRET}", (mid,)).fetchone() is not None


def top_folder(rel):
    """'Photos/Travel/x/IMG.jpg' -> 'Travel'."""
    parts = rel.split("/")
    return parts[1] if len(parts) > 2 and parts[0] == LIB else None


def _raise(e, dst_rel):
    raise (FileExistsError if e == errno.EEXIST else OSError)(e, os.strerror(e), dst_rel)


def _rename_link(src, dst, dst_rel):
    """No-overwrite move by hard link + unlink (link refuses an existing target). If the unlink fails the
    link is taken back, so the file is never left in two places by an error (a power cut in between can)."""
    try:
        os.link(src, dst, follow_symlinks=False)
    except FileExistsError:
        _raise(errno.EEXIST, dst_rel)
    except OSError as e:
        if e.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV, errno.EMLINK, errno.ENOSYS,
                           errno.EINVAL):            # EINVAL: Windows on exFAT
            raise
        # The filesystem has no hard links (FAT/exFAT): check, then rename. Not atomic against other
        # processes, but every move in this app runs under _lock.
        if os.path.lexists(dst):
            _raise(errno.EEXIST, dst_rel)
        winfs.rename(src, dst)
        return
    try:
        winfs.unlink(src)
    except OSError:
        winfs.unlink(dst)
        raise


def rename_excl(src_rel, dst_rel, *, _native=True):
    """Rename inside the volume, never replacing an existing file: raises FileExistsError (errno EEXIST).
    macOS renamex_np(RENAME_EXCL) / Linux renameat2(RENAME_NOREPLACE) when available, else Windows' own
    os.rename (which refuses an existing target), else hard link + unlink."""
    src, dst = os.fsencode(VOLUME / src_rel), os.fsencode(VOLUME / dst_rel)
    if _native and _renamex_np:
        if _renamex_np(src, dst, RENAME_EXCL) != 0:
            _raise(ctypes.get_errno(), dst_rel)
        return
    if _native and _renameat2:
        if _renameat2(AT_FDCWD, src, AT_FDCWD, dst, RENAME_NOREPLACE) == 0:
            return
        e = ctypes.get_errno()
        if e not in (errno.EINVAL, errno.ENOSYS):          # EINVAL/ENOSYS: filesystem/kernel can't, fall back
            _raise(e, dst_rel)
    if _native and os.name == "nt":
        try:
            winfs.rename(VOLUME / src_rel, VOLUME / dst_rel)   # str paths: Windows' own API, no byte decoding
        except FileExistsError:
            _raise(errno.EEXIST, dst_rel)
        return
    _rename_link(src, dst, dst_rel)


def check_folder(rel, must_exist=True):
    """Volume-relative folder path inside LIB, or raise."""
    if not isinstance(rel, str) or not (rel == LIB or rel.startswith(LIB + "/")):
        raise MoveError("destination must be inside the library")
    try:
        safe_rel(rel, allow_dot=False)
    except ValueError:
        raise MoveError("invalid folder path") from None
    real, lib = (VOLUME / rel).resolve(), (VOLUME / LIB).resolve()
    if real != lib and lib not in real.parents:
        raise MoveError("destination escapes the library")
    if must_exist and not real.is_dir():
        raise MoveError("destination folder does not exist")
    return rel


def folder_name(parent, name):
    """parent/name for a new folder, validated (nothing is created)."""
    check_folder(parent)
    try:
        name = check_new_name(name, max_len=120)
    except ValueError as e:
        raise MoveError(f"invalid folder name: {e}") from None
    return check_folder(f"{parent}/{name}", must_exist=False)


def make_folder(parent, name):
    rel = folder_name(parent, name)
    os.makedirs(VOLUME / rel, exist_ok=True)
    return rel


def _stem(name):
    return os.path.splitext(name)[0]


def _suffixed(name, k):
    if not k:
        return name
    stem, ext = os.path.splitext(name)
    return f"{stem} ({k}){ext}"


def kin_stems(s):
    """Stems that travel with a file of stem `s` in the same folder (Live Photo '_3' videos)."""
    return {s, s + "_3"} | ({s[:-2]} if s.endswith("_3") else set())


def _group(db, row):
    """The selected file plus its companions in the same folder."""
    d, name = row["rel_path"].rsplit("/", 1)
    kin = kin_stems(_stem(name))
    media = [r for r in db.execute(
        "SELECT id, rel_path, size FROM media WHERE rel_path LIKE ? ESCAPE '\\' AND instr(substr(rel_path, ?), '/') = 0",
        (d.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%", len(d) + 2))
        if _stem(r["rel_path"].rsplit("/", 1)[1]) in kin]
    # Exact directory names, not exists(): APFS here is case-insensitive, so probing both
    # 'x.xmp' and 'x.XMP' would "find" the same file twice.
    want = {_stem(r["rel_path"].rsplit("/", 1)[1]).lower() + ".xmp" for r in media}
    sidecars = [f"{d}/{n}" for n in os.listdir(VOLUME / d) if n.lower() in want]
    return d, media, sidecars


def _rows(db, ids):
    if not ids or len(ids) > 50_000:
        raise MoveError("nothing selected")
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise MoveError("bad ids")
    return db.execute(f"SELECT id, rel_path, size FROM media WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()


def _sync_membership(db, ids):
    """Approved events follow their files (proposals.follow): run after anything that moved media."""
    if ids:
        from . import proposals                         # proposals imports organize
        proposals.follow(db, ids)


def _run(db, batch, plan):
    """Journal then rename each (media_id | None, src, dst). Returns (moved media ids, failed srcs)."""
    now = int(time.time() * 1000)
    with db:
        log_ids = [db.execute(
            "INSERT INTO move_log(batch, media_id, src, dst, state, at) VALUES (?,?,?,?, 'pending', ?)",
            (batch, mid, src, dst, now)).lastrowid for mid, src, dst in plan]
    moved, failed = [], []
    for (mid, src, dst), lid in zip(plan, log_ids):
        try:
            rename_excl(src, dst)
        except OSError as e:
            with db:
                db.execute("UPDATE move_log SET state='failed', error=? WHERE id=?", (str(e), lid))
            failed.append(src)
            continue
        with db:
            db.execute("UPDATE move_log SET state='done' WHERE id=?", (lid,))
            if mid is not None:
                db.execute("UPDATE media SET rel_path=? WHERE id=?", (dst, mid))
        if mid is not None:
            moved.append(mid)
    return moved, failed


def _plans(db, ids, dest):
    """What move() would do, group by group: yields (src_dir, media rows, plan, k) — plan None when the group
    is already in dest; k > 0 when names clash in dest and the whole group gets ' (k)'. Touches nothing."""
    done_ids = set()
    taken = {r[0].casefold() for r in db.execute(
        "SELECT rel_path FROM media WHERE rel_path LIKE ? ESCAPE '\\'",
        (dest.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%",))}
    exists = (VOLUME / dest).is_dir()
    for row in _rows(db, ids):
        if row["id"] in done_ids or in_trash(row["rel_path"]) or in_hidden(row["rel_path"]):
            continue                                    # hidden files leave the hidden folder by unhide() only
        src_dir, media, sidecars = _group(db, row)
        done_ids.update(r["id"] for r in media)
        if src_dir == dest:
            yield src_dir, media, None, 0
            continue
        files = [(r["id"], r["rel_path"]) for r in media] + [(None, p) for p in sidecars]
        # One suffix for the whole group so Live Photo / RAW pairs stay paired.
        k = 0
        while any((exists and (VOLUME / dest / _suffixed(p.rsplit("/", 1)[1], k)).exists())
                  or f"{dest}/{_suffixed(p.rsplit('/', 1)[1], k)}".casefold() in taken for _, p in files):
            k += 1
        plan = [(mid, src, f"{dest}/{_suffixed(src.rsplit('/', 1)[1], k)}") for mid, src in files]
        taken.update(dst.casefold() for _, _, dst in plan)
        yield src_dir, media, plan, k


def move(db, ids, dest, batch=None, *, _locked=False, _follow=True, progress=None):
    """Move files (with companions) into dest. `batch` lets several moves share one undo (approvals, 1.6c).
    `_follow=False`: the caller (approve, regroup) keeps proposal_item right itself.
    `progress(done, total, nbytes)` is called after each group lands, as in trash()."""
    check_folder(dest)
    batch = batch or uuid.uuid4().hex[:12]
    moved, skipped, renamed, failed, ids_moved = 0, 0, [], [], []
    with contextlib.nullcontext() if _locked else _lock:
        plans = list(_plans(db, ids, dest))
        total, done, nbytes = sum(len(m) for _, m, plan, _ in plans if plan is not None), 0, 0
        for _, media, plan, k in plans:
            if plan is None:
                skipped += len(media)
                continue
            ok, bad = _run(db, batch, plan)
            moved += len(ok)
            ids_moved += ok
            failed += bad
            if k:
                renamed += [dst.rsplit("/", 1)[1] for mid, _, dst in plan if mid in ok]
            if progress:
                size = {r["id"]: r["size"] or 0 for r in media}
                done += len(media)
                nbytes += sum(size.get(m, 0) for m in ok)
                progress(min(done, total), total, nbytes)
        if _follow:
            _sync_membership(db, ids_moved)
    return {"batch": batch, "moved": moved, "skipped": skipped, "renamed": renamed, "failed": failed}


def move_preview(db, ids, dest, new_folder=None):
    """The summary shown before a move (nothing is touched): where the selected items are now, where they will
    go (dest, or a new folder dest/new_folder that the move would create), and what else happens."""
    target = folder_name(dest, new_folder) if new_folder else check_folder(dest)
    if new_folder and (VOLUME / target).exists():
        raise MoveError(f"“{new_folder}” already exists there")
    want = {int(i) for i in ids} if isinstance(ids, list) else set()
    by_dir, n, extra, here, renamed, size, hand = {}, 0, 0, 0, 0, 0, set()
    for src_dir, media, plan, k in _plans(db, ids, target):
        picked = sum(r["id"] in want for r in media)
        if plan is None:
            here += len(media)
            continue
        by_dir[src_dir] = by_dir.get(src_dir, 0) + len(media)
        n += len(media)
        extra += len(plan) - picked
        size += sum(r["size"] or 0 for r in media)
        renamed += len(plan) if k else 0
        if (t := top_folder(src_dir + "/x")) in HANDMADE:
            hand.add(t)
    return {"to": target, "new_folder": bool(new_folder), "files": n, "companions": extra, "already_there": here,
            "renamed": renamed, "bytes": size, "from_handmade": sorted(hand),
            "from": [{"folder": d, "n": c} for d, c in sorted(by_dir.items(), key=lambda x: (-x[1], x[0]))]}


# ---------- moving whole folders (Folders view: select folders, Move to…) ----------
# Every file below the folder goes through _run (journaled in move_log, rename_excl, media.rel_path kept right),
# its folder tree is made again at the destination (empty subfolders too), and the emptied source tree is removed
# through cleanup._remove (folder_removal), all under one batch. folder_move keeps what undo needs besides:
# the folders it made, and the approved organised/ proposals whose path it changed.

def _esc_like(rel):
    return rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _folder_plan(db, paths, dest, new_folder):
    """Validate a folder move. Returns (target, [(src, dst_root)] to move, [src] already directly in target)."""
    from . import cleanup                               # cleanup imports organize
    if not isinstance(paths, list) or not paths or len(paths) > 1000 or not all(isinstance(p, str) for p in paths):
        raise MoveError("no folders selected")
    if len(set(paths)) != len(paths):
        raise MoveError("a folder is selected twice")
    for p in paths:
        check_folder(p, must_exist=True)
        if cleanup._undeletable(p):
            raise MoveError(f"“{p.rsplit('/', 1)[-1]}” can't be moved")
    for a in paths:
        if any(b != a and a.startswith(b + "/") for b in paths):
            raise MoveError(f"“{a.rsplit('/', 1)[1]}” is inside another selected folder")
    target = folder_name(dest, new_folder) if new_folder else check_folder(dest, must_exist=True)
    if new_folder and (VOLUME / target).exists():
        raise MoveError(f"“{new_folder}” already exists there")
    moving, here = [], []
    for src in paths:
        name = src.rsplit("/", 1)[1]
        if target == src or target.startswith(src + "/"):
            raise MoveError(f"“{name}” can't move into itself")
        if src.rsplit("/", 1)[0] == target:
            here.append(src)
            continue
        moving.append((src, f"{target}/{name}"))
    seen = set()
    for src, dst in moving:
        key = dst.rsplit("/", 1)[1].casefold()          # APFS: names differing only in case clash too
        if key in seen:
            raise MoveError(f"two folders named “{dst.rsplit('/', 1)[1]}” can't go into the same folder")
        seen.add(key)
        if not new_folder and os.path.lexists(VOLUME / dst):
            raise MoveError(f"“{dst.rsplit('/', 1)[1]}” already exists in {target.rsplit('/', 1)[-1]}")
    return target, moving, here


def _folder_files(db, src):
    """What moving folder `src` takes along: ([(rel, media_id | None, size)] every file except Finder litter,
    [rel] every subfolder, top-down). Present media rows (Live Photo videos, unthumbnailed and unreadable files
    included) keep their id. A symlink or a .photolib folder inside refuses the move."""
    media = {r["rel_path"]: (r["id"], r["size"]) for r in db.execute(
        f"SELECT id, rel_path, size FROM media WHERE rel_path LIKE ? ESCAPE '\\' AND {PRESENT}", (_esc_like(src) + "/%",))}
    base, files, dirs = VOLUME / src, [], []
    for d, ds, fs in os.walk(base, followlinks=False):
        inner = to_rel(d, base)
        here = src if inner == "." else f"{src}/{inner}"
        for x in sorted(ds):
            if x.startswith(".photolib") or os.path.islink(os.path.join(d, x)):
                raise MoveError(f"“{here[len(LIB) + 1:]}/{x}” can't be moved with its folder")
            dirs.append(f"{here}/{x}")
        ds.sort()
        for f in sorted(fs):
            full = os.path.join(d, f)
            if os.path.islink(full):
                raise MoveError(f"“{here[len(LIB) + 1:]}/{f}” is a link: move it on its own first")
            if is_litter(f):
                continue                                # stays behind; cleanup._remove puts it in the Trash
            rel = f"{here}/{f}"
            mid, size = media.get(rel, (None, None))
            if size is None:
                try:
                    size = os.lstat(full).st_size
                except OSError:
                    size = 0
            files.append((rel, mid, size or 0))
    return files, dirs


def move_folders_preview(db, paths, dest, new_folder=None):
    """The summary shown before moving folders (nothing is touched)."""
    target, moving, here = _folder_plan(db, paths, dest, new_folder)
    out, n_media, n_other, size, hand = [], 0, 0, 0, set()
    for src, _ in moving:
        files, dirs = _folder_files(db, src)
        media = sum(mid is not None for _, mid, _ in files)
        out.append({"folder": src, "n": media, "subfolders": len(dirs), "others": len(files) - media})
        n_media += media
        n_other += len(files) - media
        size += sum(s for _, _, s in files)
        if (t := top_folder(src + "/x")) in HANDMADE:
            hand.add(t)
    return {"to": target, "new_folder": bool(new_folder), "folders": out, "already_there": here,
            "files": n_media, "others": n_other, "bytes": size, "from_handmade": sorted(hand),
            "sample": _folder_sample(db, [src for src, _ in moving])}


def _folder_sample(db, srcs, k=48):
    """Up to k thumbnails of what is inside the folders, photos and videos alike, spread over every folder and
    depth: what the page flies across while the move runs. [[content_hash, 1 if video else 0]]."""
    out, per = [], max(4, k // max(1, len(srcs)))
    for src in srcs:
        out += [[r[0], 1 if r[1] == "video" else 0] for r in db.execute(
            f"SELECT content_hash, kind FROM media WHERE rel_path LIKE ? ESCAPE '\\' AND thumb_ok = 1 "
            f"AND content_hash IS NOT NULL AND {VISIBLE} AND NOT (kind = 'video' AND {live_paired()}) "
            f"ORDER BY random() LIMIT ?", (_esc_like(src) + "/%", per))]
    return out[:k]


def _mkdirs_new(rel, made):
    """Create folder `rel` (and parents), remembering which are new (for undo)."""
    missing, p = [], VOLUME / rel
    while not p.exists():
        missing.append(p)
        p = p.parent
    os.makedirs(VOLUME / rel, exist_ok=True)
    made += [to_rel(m, VOLUME) for m in reversed(missing)]


def move_folders(db, paths, dest, new_folder=None, progress=None):
    """Move whole folders into dest (or a new folder dest/new_folder), as one batch: one Undo puts it all back.
    `progress(done, total, nbytes)` counts files (media and others) as they land."""
    from . import cleanup
    from .proposals import ORG_DIR
    with _lock:
        target, moving, here = _folder_plan(db, paths, dest, new_folder)    # again, under the lock
        if not moving:
            raise MoveError("already in that folder: nothing to move")
        contents = [(src, dst, *_folder_files(db, src)) for src, dst in moving]
        batch = uuid.uuid4().hex[:12]
        made = []
        if new_folder:
            _mkdirs_new(target, made)
        for src, dst, _, dirs in contents:
            _mkdirs_new(dst, made)
            for sub in dirs:
                _mkdirs_new(dst + sub[len(src):], made)
        total = sum(len(files) for _, _, files, _ in contents)
        done, nbytes, failed, ids_moved, clean = 0, 0, [], [], []
        if progress:
            progress(0, total, 0)
        for src, dst, files, _ in contents:
            bad_here = []
            for k in range(0, len(files), 50):          # small journal chunks so progress moves
                chunk = files[k:k + 50]
                ok, bad = _run(db, batch, [(mid, rel, dst + rel[len(src):]) for rel, mid, _ in chunk])
                ids_moved += ok
                bad_here += bad
                gone = set(bad)
                nbytes += sum(s for rel, _, s in chunk if rel not in gone)
                done += len(chunk)
                if progress:
                    progress(done, total, nbytes)
            failed += bad_here
            if not bad_here:
                clean.append((src, dst))
        rm = cleanup._remove(db, batch, [s for s, _ in clean], VOLUME, _locked=True) if clean else {"removed": [], "kept": []}
        # Approved organised/ folders moved inside organised/: their proposals follow, so Memories, Search and
        # XMP keep them. Moved out of organised/, follow() below detaches the files, as for single photos.
        changed = []
        for src, dst in clean:
            if not (src.startswith(ORG_DIR + "/") and dst.startswith(ORG_DIR + "/")):
                continue
            a, b = src[len(ORG_DIR) + 1:], dst[len(ORG_DIR) + 1:]
            under = "(path = ? OR substr(path, 1, ?) = ?)"
            rows = db.execute(f"SELECT id, path FROM proposal WHERE status = 'approved' AND {under}",
                              (a, len(a) + 1, a + "/")).fetchall()
            ids = [r["id"] for r in rows]
            if ids:
                rows += db.execute(f"SELECT id, path FROM proposal WHERE status = 'proposed' AND {under} AND parent_id IN "
                                   f"({','.join('?' * len(ids))})", (a, len(a) + 1, a + "/", *ids)).fetchall()
            changed += [[r["id"], r["path"], b + r["path"][len(a):]] for r in rows]
        with db:
            db.executemany("UPDATE proposal SET path = ? WHERE id = ?", [(new, pid) for pid, _, new in changed])
            db.execute("INSERT INTO folder_move(batch, dirs, paths, state) VALUES (?,?,?, 'done')",
                       (batch, json.dumps(made), json.dumps(changed)))
        _sync_membership(db, ids_moved)
    return {"batch": batch, "to": target, "moved": len(ids_moved), "files": done - len(failed), "bytes": nbytes,
            "folders": [d for _, d in clean], "already_there": here, "failed": failed,
            "removed": rm["removed"], "kept": rm["kept"]}


def undo_folder_move(db, batch):
    """Put a folder move back: source folders made again, proposal paths restored (before follow() runs),
    files moved back, the folders it made removed when empty."""
    from . import cleanup
    r = db.execute("SELECT * FROM folder_move WHERE batch = ?", (batch,)).fetchone() if isinstance(batch, str) else None
    if r is None or r["state"] != "done":
        raise MoveError("nothing to undo")
    with _lock:
        n = cleanup.restore_dirs(db, batch)
        with db:
            db.executemany("UPDATE proposal SET path = ? WHERE id = ?", [(old, int(pid)) for pid, old, _ in json.loads(r["paths"])])
        res = {"undone": 0, "failed": [], "moved_since": 0}
        if db.execute("SELECT 1 FROM move_log WHERE batch = ? AND state = 'done'", (batch,)).fetchone():
            res = undo(db, batch, _locked=True)
        _prune(batch)                                   # the litter's folders in the Trash
        for rel in reversed(json.loads(r["dirs"])):     # deepest first
            d = VOLUME / rel
            remove_if_empty(d)
        with db:
            db.execute("UPDATE folder_move SET state = ? WHERE batch = ?", ("partly undone" if res["failed"] else "undone", batch))
    return {**res, "folders": n}


def trash(db, ids, confirm=(), progress=None, preview=False):
    """Move files (with companions) to TRASH/<batch>/<their path inside LIB>. Never deletes.
    Files in a hand-made folder need that folder named in `confirm` (raises NeedsConfirm).
    `preview`: only run those checks and return {"ok", "total"}. `progress(done, total, nbytes)` is called
    after each group lands, counting selected media rows (companions ride along uncounted)."""
    rows = [r for r in _rows(db, ids) if not in_trash(r["rel_path"])]
    if not rows:
        raise MoveError("nothing to delete")
    hand = sorted({f for r in rows if (f := top_folder(r["rel_path"])) in HANDMADE} - set(confirm or ()))
    if hand:
        raise NeedsConfirm(hand)
    total = len(rows)
    if preview:
        return {"ok": True, "total": total}
    batch = uuid.uuid4().hex[:12]
    trashed, failed, nbytes = 0, [], 0
    row_ids, counted, ids_moved = {r["id"] for r in rows}, 0, []
    with _lock:
        done_ids = set()
        for row in rows:
            if row["id"] in done_ids:
                continue
            _, media, sidecars = _group(db, row)
            done_ids.update(r["id"] for r in media)
            files = [(r["id"], r["rel_path"]) for r in media] + [(None, p) for p in sidecars]
            # Keeping the original path inside the batch folder: no name can clash, and restore is exact.
            plan = [(mid, src, f"{TRASH}/{batch}/{src[len(LIB) + 1:]}") for mid, src in files]
            for _, _, dst in plan:
                os.makedirs((VOLUME / dst).parent, exist_ok=True)
            ok, bad = _run(db, batch, plan)
            ids_moved += ok
            trashed += len(ok)
            failed += bad
            size = {r["id"]: r["size"] or 0 for r in media}
            nbytes += sum(size.get(m, 0) for m in ok)
            if progress:
                counted += sum(r["id"] in row_ids for r in media)
                progress(min(counted, total), total, nbytes)
        _sync_membership(db, ids_moved)                 # a trashed photo leaves its approved event
        if trashed:
            with db:
                db.execute("INSERT INTO trash(batch, at, files, bytes, state) VALUES (?,?,?,?, 'trashed')",
                           (batch, int(time.time() * 1000), trashed, nbytes))
        else:
            _prune(batch)
    return {"batch": batch, "trashed": trashed, "bytes": nbytes, "failed": failed}


def _prune(batch):
    """Remove the batch's now-empty folders inside the Trash. Only empty dirs: never a file."""
    base = VOLUME / TRASH / batch
    if not base.is_dir():
        return
    for d, _, files in os.walk(base, topdown=False):
        remove_if_empty(d)                        # empty, or Finder / Explorer litter only; never a file


def undo(db, batch, media_ids=None, *, _locked=False, _follow=True, skip_moved=False, personal_ok=True):
    """Reverse a move or trash batch: all of it, or only `media_ids` and their companions.
    `skip_moved`: a file that was moved again since (it is no longer where this batch put it) stays where it is;
    its row becomes 'superseded' and counts in `moved_since`, not as a failure (approval undo)."""
    undone, failed, moved_since, ids_back = 0, [], 0, []
    with contextlib.nullcontext() if _locked else _lock:
        rows = db.execute("SELECT id, media_id, src, dst FROM move_log WHERE batch=? AND state='done' ORDER BY id DESC",
                          (batch,)).fetchall()
        if media_ids is not None:
            try:
                want = {int(i) for i in media_ids}
            except (TypeError, ValueError):
                raise MoveError("bad ids")
            keys = {(r["dst"].rsplit("/", 1)[0], _stem(r["dst"].rsplit("/", 1)[1])) for r in rows if r["media_id"] in want}
            kin = {(d, k) for d, s in keys for k in (s, s + "_3", s[:-2] if s.endswith("_3") else s)}
            rows = [r for r in rows if (r["dst"].rsplit("/", 1)[0], _stem(r["dst"].rsplit("/", 1)[1])) in kin]
        if not rows:
            raise MoveError("nothing to undo")
        if not personal_ok and any(touches_personal(r["src"]) or touches_personal(r["dst"]) for r in rows):
            raise Locked("nothing to undo")         # same words as a missing batch: nothing to probe
        for r in rows:
            if skip_moved and _moved_since(db, r):
                with db:
                    db.execute("UPDATE move_log SET state='superseded' WHERE id=?", (r["id"],))
                moved_since += r["media_id"] is not None
                continue
            try:
                os.makedirs((VOLUME / r["src"]).parent, exist_ok=True)
                rename_excl(r["dst"], r["src"])
            except OSError as e:
                failed.append(r["dst"])
                with db:
                    db.execute("UPDATE move_log SET error=? WHERE id=?", (f"undo failed: {e}", r["id"]))
                continue
            with db:
                db.execute("UPDATE move_log SET state='undone' WHERE id=?", (r["id"],))
                if r["media_id"] is not None:
                    db.execute("UPDATE media SET rel_path=? WHERE id=?", (r["src"], r["media_id"]))
            undone += r["media_id"] is not None
            if r["media_id"] is not None:
                ids_back.append(r["media_id"])
        if _follow:
            _sync_membership(db, ids_back)              # a restored photo rejoins the event of the folder it is back in
        if db.execute("SELECT 1 FROM trash WHERE batch=?", (batch,)).fetchone():
            left = db.execute("SELECT count(*) FROM move_log WHERE batch=? AND state='done'", (batch,)).fetchone()[0]
            if not left:
                with db:
                    db.execute("UPDATE trash SET state='restored' WHERE batch=?", (batch,))
            _prune(batch)
    return {"undone": undone, "failed": failed, "moved_since": moved_since}


def _moved_since(db, r):
    """True when this journal row's file is no longer where the row put it (moved again later, or gone)."""
    if r["media_id"] is not None:
        cur = db.execute("SELECT rel_path FROM media WHERE id=?", (r["media_id"],)).fetchone()
        return cur is None or cur[0] != r["dst"]
    return not os.path.lexists(VOLUME / r["dst"])


def trash_list(db, personal=True):
    """Trashed files still in the Trash, grouped by batch, newest batch first (for the Trash view).
    personal=False: leave out files trashed from Personal (Personal is locked)."""
    rows = db.execute(f"""
        SELECT m.id, m.content_hash, m.taken_ms, m.kind, m.duration_s, m.thumb_ok, m.error, m.size,
               l.batch, l.src, t.at
        FROM trash t JOIN move_log l ON l.batch = t.batch AND l.state = 'done' AND l.media_id IS NOT NULL
        JOIN media m ON m.id = l.media_id AND m.rel_path = l.dst
        WHERE t.state = 'trashed' {"" if personal else f"AND NOT ({sql(LOCKED, 'm')})"}
        ORDER BY t.at DESC, m.taken_ms IS NULL, m.taken_ms, m.rel_path""").fetchall()
    batches, index = [], {}
    for r in rows:
        if r["batch"] not in index:
            index[r["batch"]] = len(batches)
            batches.append({"batch": r["batch"], "at": r["at"] // 1000, "files": 0, "bytes": 0, "from": set()})
        b = batches[index[r["batch"]]]
        b["files"] += 1
        b["bytes"] += r["size"] or 0
        b["from"].add(r["src"].rsplit("/", 1)[0][len(LIB) + 1:] or "Folders")
    # Batches of other files only (a deleted folder that held no photos): no tiles, but Empty Trash covers them.
    for r in db.execute("""
            SELECT t.batch, t.at, t.bytes, count(*) AS n, min(l.src) AS src FROM trash t
            JOIN move_log l ON l.batch = t.batch AND l.state = 'done'
            WHERE t.state = 'trashed' AND NOT EXISTS (
                SELECT 1 FROM move_log x WHERE x.batch = t.batch AND x.state = 'done' AND x.media_id IS NOT NULL)
            GROUP BY t.batch ORDER BY t.at DESC"""):
        if r["batch"] not in index:
            index[r["batch"]] = len(batches)
            batches.append({"batch": r["batch"], "at": r["at"] // 1000, "files": 0, "others": r["n"],
                            "bytes": r["bytes"] or 0, "from": {r["src"].rsplit("/", 1)[0][len(LIB) + 1:]}})
    for b in batches:
        b["from"] = sorted(b["from"])[:3] + (["…"] if len(b["from"]) > 3 else [])
    return {
        "batches": batches,
        "id": [r["id"] for r in rows], "h": [r["content_hash"] for r in rows],
        "t": [r["taken_ms"] // 1000 if r["taken_ms"] is not None else None for r in rows],
        "v": [1 if r["kind"] == "video" else 0 for r in rows],
        "d": [round(r["duration_s"]) if r["duration_s"] else 0 for r in rows],
        "ok": [1 if r["thumb_ok"] else (2 if r["error"] else 0) for r in rows],
        "b": [index[r["batch"]] for r in rows],
    }


# ---------- Hidden (PLAN 3.5) ----------
# Hidden files live in HIDDEN, a dot-folder inside the library: the scan keeps their rows, every view leaves
# them out (VISIBLE), backups copy them. It keeps photos out of casual sight; anyone with the drive can read them.
#   from organised/ or a hand-made folder: the same path inside HIDDEN   (Photos/Travel/x.jpg -> HIDDEN/Travel/x.jpg)
#   from a dump or Inbox (config "sources"): HIDDEN/organised/YYYY/YYYY-MM-DD, or HIDDEN/organised/Undated
# Un-hide is the way back: the path without HIDDEN, its folder made again if it was removed meanwhile.
# Every copy with the same bytes (content_hash) is hidden and un-hidden together: a visible copy would show it.

ORGANISED = "organised"


def _date_folder(taken_ms):
    if taken_ms is None:
        return f"{ORGANISED}/Undated"
    t = time.localtime(taken_ms / 1000)          # EXIF local times are stored read as Mac local time
    return f"{ORGANISED}/{t.tm_year:04d}/{time.strftime('%Y-%m-%d', t)}"


def _sources():
    from .config import SOURCES
    return set(SOURCES)


TIERS = (HIDDEN, PERSONAL)


def in_tier(rel):
    return in_hidden(rel) or in_personal(rel)


def _tier_inner(d):
    """The path inside HIDDEN or PERSONAL ('' for the root), or None when `d` is in neither."""
    for root in TIERS:
        if d == root:
            return ""
        if d.startswith(root + "/"):
            return d[len(root) + 1:]
    return None


def hidden_folder(src_dir, taken_ms, root=HIDDEN):
    """Where a file in volume-relative folder `src_dir` goes when hidden into `root` (HIDDEN or PERSONAL).
    A file already in the other tier keeps its inner path: Hidden <-> Personal is a swap of the prefix."""
    tin = _tier_inner(src_dir)
    if tin is not None:
        return f"{root}/{tin}" if tin else f"{root}/{_date_folder(taken_ms)}"
    inner = src_dir[len(LIB) + 1:] if src_dir.startswith(LIB + "/") else ""
    if not inner or inner.split("/", 1)[0] in _sources():
        inner = _date_folder(taken_ms)
    return f"{root}/{inner}"


def unhidden_folder(hid_dir, taken_ms):
    """Where a file in HIDDEN folder `hid_dir` goes back to. A dump or Inbox path whose folder is gone (dumps get
    removed once organised) lands in organised/ by date instead of re-creating the dump."""
    inner = _tier_inner(hid_dir) or ""
    top = inner.split("/", 1)[0]
    if not inner or (top in _sources() and not (VOLUME / LIB / top).is_dir()):
        inner = _date_folder(taken_ms)
    return f"{LIB}/{inner}"


def _mark_hidden_root(root=HIDDEN):
    """The dot keeps Finder and Linux file managers from showing it; Explorer needs the hidden attribute. The
    UF_HIDDEN flag also covers Finder windows set to show dot files. Best effort: exFAT has no UF_HIDDEN flag."""
    p = VOLUME / root
    os.makedirs(p, exist_ok=True)
    try:
        import stat
        st = os.stat(p)
        if not st.st_flags & stat.UF_HIDDEN:
            os.chflags(p, st.st_flags | stat.UF_HIDDEN)
    except (AttributeError, OSError):
        pass
    try:
        winfs.hide(p)                           # Explorer ignores the dot: it needs the hidden attribute
    except OSError:
        pass


def _same_bytes(db, rows):
    """`rows` plus every other present copy of the same content (D4)."""
    hashes = sorted({r["content_hash"] for r in rows if r["content_hash"]})
    out = {r["id"]: r for r in rows}
    for i in range(0, len(hashes), 500):
        chunk = hashes[i:i + 500]
        for r in db.execute(f"SELECT id, rel_path, size, content_hash, taken_ms FROM media "
                            f"WHERE content_hash IN ({','.join('?' * len(chunk))}) AND {PRESENT}", chunk):
            out.setdefault(r["id"], r)
    return list(out.values())


def _full_rows(db, ids):
    ids = [r["id"] for r in _rows(db, ids)]
    return db.execute(f"SELECT id, rel_path, size, content_hash, taken_ms FROM media "
                      f"WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall() if ids else []


def _relocate(db, rows, target_of, batch, progress=None):
    """Move each row's companion group: every file to target_of(path, src_dir, taken_ms), with one ' (k)' suffix
    for the whole group on a clash. Journaled in move_log under `batch`. Returns (moved, failed)."""
    moved, failed, done_ids, total, ids_moved = 0, [], set(), len(rows), []
    for row in rows:
        if row["id"] in done_ids:
            continue
        src_dir, media, sidecars = _group(db, row)
        done_ids.update(r["id"] for r in media)
        files = [(r["id"], r["rel_path"]) for r in media] + [(None, p) for p in sidecars]
        want = [target_of(p, src_dir, row["taken_ms"]) for _, p in files]
        for w in want:
            os.makedirs((VOLUME / w).parent, exist_ok=True)
        k = 0
        while any((VOLUME / w).parent.joinpath(_suffixed(w.rsplit("/", 1)[1], k)).exists() for w in want):
            k += 1
        plan = [(mid, src, f"{w.rsplit('/', 1)[0]}/{_suffixed(w.rsplit('/', 1)[1], k)}")
                for (mid, src), w in zip(files, want)]
        ok, bad = _run(db, batch, plan)
        moved += len(ok)
        ids_moved += ok
        failed += bad
        if progress:
            progress(min(len(done_ids), total), total)
    _sync_membership(db, ids_moved)
    return moved, failed


def hide(db, ids, confirm=(), preview=False, progress=None, target="hidden"):
    """Hide files (with companions and every copy of the same bytes) into Hidden, or into Personal with
    target="personal". Files already in the other tier move across, keeping their inner path. Hand-made folders
    need naming in `confirm` (NeedsConfirm), like trash(). `preview`: checks only, returns {"ok", "total",
    "copies"}. Undo with undo(batch); un-hide with unhide(). The caller checks Personal is unlocked when any id
    is in Personal (server.py)."""
    if target not in ("hidden", "personal"):
        raise MoveError("bad target")
    root = PERSONAL if target == "personal" else HIDDEN
    picked = [r for r in _full_rows(db, ids) if not in_trash(r["rel_path"])]
    chosen = {r["id"] for r in picked}
    # A Personal copy found only through its bytes never moves out of Personal: that would show it.
    rows = [r for r in _same_bytes(db, picked) if not r["rel_path"].startswith(root + "/")
            and (r["id"] in chosen or not in_personal(r["rel_path"]))]
    if not rows:
        raise MoveError("nothing to hide")
    hand = sorted({f for r in rows if (f := top_folder(r["rel_path"])) in HANDMADE} - set(confirm or ()))
    if hand:
        raise NeedsConfirm(hand)
    if preview:
        return {"ok": True, "total": len(rows), "copies": len(rows) - len({r["id"] for r in picked} & {r["id"] for r in rows})}
    batch = uuid.uuid4().hex[:12]
    with _lock:
        _mark_hidden_root(root)
        moved, failed = _relocate(db, rows, lambda p, d, t: f"{hidden_folder(d, t, root)}/{p.rsplit('/', 1)[1]}",
                                  batch, progress)
        for r_ in TIERS:
            if r_ != root:
                _prune_dir(VOLUME / r_, keep_root=True)
    return {"batch": batch, "hidden": moved, "failed": failed}


def unhide(db, ids, preview=False, progress=None):
    """Bring hidden files (with companions and every hidden copy of the same bytes) back to where they came from."""
    picked = [r for r in _full_rows(db, ids) if in_tier(r["rel_path"])]
    tiers = {r["rel_path"].startswith(PERSONAL + "/") for r in picked}
    rows = [r for r in _same_bytes(db, picked) if in_tier(r["rel_path"]) and in_personal(r["rel_path"]) in tiers]
    if not rows:
        raise MoveError("nothing to un-hide")
    if preview:
        return {"ok": True, "total": len(rows)}
    batch = uuid.uuid4().hex[:12]
    with _lock:
        moved, failed = _relocate(db, rows, lambda p, d, t: _back(db, p, d, t), batch, progress)
        for root in TIERS:
            _prune_dir(VOLUME / root, keep_root=True)
    return {"batch": batch, "unhidden": moved, "failed": failed}


def _back(db, path, hid_dir, taken_ms):
    """Where hidden file `path` goes when un-hidden: the exact path it was hidden from (move_log), name included,
    when that came from organised/ or a hand-made folder. Dump/Inbox files, and anything without a journal
    entry, go by unhidden_folder(): never back into a removed dump."""
    r, at, seen = None, path, {path}
    for _ in range(20):          # Library -> Hidden -> Personal: follow the journal back past the tiers
        r = db.execute("SELECT src FROM move_log WHERE dst = ? AND state = 'done' ORDER BY id DESC LIMIT 1",
                       (at,)).fetchone()
        if not r or not in_tier(r[0]) or r[0] in seen:
            break
        at = r[0]
        seen.add(at)
    if r and not in_tier(r[0]) and not in_trash(r[0]) and r[0].startswith(LIB + "/") \
            and top_folder(r[0]) not in _sources():
        return r[0]
    return f"{unhidden_folder(hid_dir, taken_ms)}/{path.rsplit('/', 1)[1]}"


def hidden_ids(db):
    return [r[0] for r in db.execute(f"SELECT id FROM media WHERE {HIDDEN_SQL} ORDER BY taken_ms, rel_path")]


def _prune_dir(base, keep_root=False):
    """Remove empty folders below `base` (Finder litter only counts as empty). Never a file."""
    if not base.is_dir():
        return
    for d, _, files in os.walk(base, topdown=False):
        if keep_root and os.path.samefile(d, base):
            continue
        remove_if_empty(d)


def main():
    import argparse
    import json
    from .db import connect
    ap = argparse.ArgumentParser(prog="photolib.organize", description="Hide / un-hide files (PLAN 3.5).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("hide", "unhide"):
        s = sub.add_parser(c)
        s.add_argument("ids", nargs="+", type=int)
        s.add_argument("--confirm", action="append", default=[], help="hand-made folder allowed (hide)")
        s.add_argument("--dry-run", action="store_true")
    sub.add_parser("hidden", help="list hidden files")
    u = sub.add_parser("undo")
    u.add_argument("batch")
    a = ap.parse_args()
    db = connect()
    try:
        if a.cmd == "hidden":
            for r in db.execute(f"SELECT id, rel_path FROM media WHERE {HIDDEN_SQL} ORDER BY rel_path"):
                print(r["id"], r["rel_path"])
            return 0
        if a.cmd == "undo":
            out = undo(db, a.batch)
        elif a.cmd == "hide":
            out = hide(db, a.ids, confirm=a.confirm, preview=a.dry_run)
        else:
            out = unhide(db, a.ids, preview=a.dry_run)
    except NeedsConfirm as e:
        print(f"{e}: add --confirm FOLDER for each", file=sys.stderr)
        return 2
    except MoveError as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
