"""Empty trash: the app's only permanent delete.

Safety rules:
  * Only files a Trash batch put there: the 'done' move_log rows of the batches the request names,
    whose dst is inside TRASH. Nothing is found by walking folders.
  * The request carries the file count the person typed; it must equal what the server finds, or nothing happens.
  * Every path is resolved and must stay inside TRASH (no symlinks, no '..').
  * Journal first: each file's sha256 and size go into trash_purge ('pending') before the unlink, 'done' after.
  * Media rows stay (ids are referenced everywhere) but lose their content_hash, so uploads and duplicate
    checks no longer see them; their move_log rows become 'purged', so Restore and the mirror replay skip them.
"""
import os
import time

from . import winfs
from . import media, mirror, organize
from .db import VOLUME
from .organize import TRASH, MoveError

class PurgeError(MoveError):
    pass


def _batches(db, batches):
    if not isinstance(batches, list) or not batches or len(batches) > 10_000 \
            or not all(isinstance(b, str) and b for b in batches):
        raise PurgeError("name the Trash batches to empty")
    want = sorted(set(batches))
    found = {r[0] for r in db.execute(
        f"SELECT batch FROM trash WHERE state = 'trashed' AND batch IN ({','.join('?' * len(want))})", want)}
    if missing := [b for b in want if b not in found]:
        raise PurgeError(f"not in the Trash: {', '.join(missing[:5])}")
    return want


def _files(db, batches):
    """move_log rows of these batches whose file is still in the Trash."""
    q = ",".join("?" * len(batches))
    rows = db.execute(f"""SELECT l.id, l.batch, l.media_id, l.dst, m.size FROM move_log l
                          LEFT JOIN media m ON m.id = l.media_id
                          WHERE l.batch IN ({q}) AND l.state = 'done' ORDER BY l.id""", batches).fetchall()
    return [r for r in rows if organize.in_trash(r["dst"])]


def _guard(rows):
    """The backups must have seen these files before they go for good. With mirror targets configured, every one
    of them must have synced past the newest move being purged (their lowest watermark counts). With none, the
    legacy mirror_state.json counts if it exists; with neither, there is no mirror to protect and purge works."""
    if not rows:
        return
    newest = max(r["id"] for r in rows)
    marks = mirror.mirror_watermarks()
    if marks:
        lag = [t["name"] for t, m in marks if m is None or m < newest]
        if lag:
            raise PurgeError(f"sync the mirror{'s' if len(lag) > 1 else ''} {', '.join(lag)} first (Vaults & Mirrors): "
                             "it hasn't seen these files yet")
        return
    if mirror.legacy_path().exists():
        mid, _ = mirror._legacy_move_id()
        if mid is None or mid < newest:
            raise PurgeError("sync the mirror first: mirror_state.json is older than these Trash files")


def _safe(rel):
    """Absolute path of a file inside the Trash, or raise."""
    parts = rel.split("/")
    if not organize.in_trash(rel) or any(p in ("", ".", "..") for p in parts) or len(parts) < 4:
        raise PurgeError(f"outside the Trash: {rel}")
    p = VOLUME / rel
    trash_real = os.path.realpath(VOLUME / TRASH)
    if os.path.islink(p) or not os.path.realpath(p).startswith(trash_real + os.sep):
        raise PurgeError(f"outside the Trash: {rel}")
    return p


def _count(rows):
    """What the person types to empty: the photos and videos, or, when there are none (a deleted folder that
    held only other files), every file."""
    return sum(r["media_id"] is not None for r in rows) or len(rows)


def preview(db, batches):
    b = _batches(db, batches)
    rows = _files(db, b)
    media_rows = [r for r in rows if r["media_id"] is not None]
    return {"batches": b, "files": _count(rows), "companions": len(rows) - len(media_rows),
            "bytes": sum(r["size"] or 0 for r in media_rows)}


def empty(db, batches, files, progress=None):
    """Permanently delete the named Trash batches. `files` is the count the person typed.
    `progress(done, total, nbytes)` is called as files are processed."""
    with organize._lock:
        b = _batches(db, batches)
        rows = _files(db, b)
        n = _count(rows)
        if not isinstance(files, int) or isinstance(files, bool) or files != n:
            raise PurgeError(f"the count doesn't match: these batches hold {n} items")
        _guard(rows)
        paths = [(r, _safe(r["dst"])) for r in rows]        # every path checked before anything is deleted
        deleted, nbytes, missing, failed = 0, 0, 0, []
        files_only = not any(r["media_id"] is not None for r in rows)     # counted as typed: every file
        total = len(paths)
        if progress:
            progress(0, total, 0)
        for i, (r, p) in enumerate(paths, 1):
            if progress and i > 1:
                progress(i - 1, total, nbytes)
            now = int(time.time() * 1000)
            try:
                st = os.stat(p, follow_symlinks=False)
                digest = media.sha256(p)
            except FileNotFoundError:
                with db:
                    db.execute("INSERT INTO trash_purge(batch, move_log_id, media_id, path, sha256, bytes, at, state)"
                               " VALUES (?,?,?,?,NULL,NULL,?, 'missing')", (r["batch"], r["id"], r["media_id"], r["dst"], now))
                    db.execute("UPDATE move_log SET state = 'purged' WHERE id = ?", (r["id"],))
                missing += 1
                continue
            with db:
                pid = db.execute("INSERT INTO trash_purge(batch, move_log_id, media_id, path, sha256, bytes, at, state)"
                                 " VALUES (?,?,?,?,?,?,?, 'pending')",
                                 (r["batch"], r["id"], r["media_id"], r["dst"], digest, st.st_size, now)).lastrowid
            try:
                winfs.unlink(p)
            except OSError as e:
                with db:
                    db.execute("UPDATE trash_purge SET state = 'failed', error = ? WHERE id = ?", (str(e), pid))
                failed.append(r["dst"])
                continue
            with db:
                db.execute("UPDATE trash_purge SET state = 'done' WHERE id = ?", (pid,))
                db.execute("UPDATE move_log SET state = 'purged' WHERE id = ?", (r["id"],))
                if r["media_id"] is not None:
                    db.execute("UPDATE media SET content_hash = NULL, error = 'emptied from Trash' WHERE id = ?",
                               (r["media_id"],))
            deleted += r["media_id"] is not None or files_only
            nbytes += st.st_size
        if progress:
            progress(total, total, nbytes)
        for batch in b:
            if not db.execute("SELECT 1 FROM move_log WHERE batch = ? AND state = 'done'", (batch,)).fetchone():
                with db:
                    db.execute("UPDATE trash SET state = 'emptied' WHERE batch = ?", (batch,))
            organize._prune(batch)
    return {"deleted": deleted, "bytes": nbytes, "missing": missing, "failed": failed}
