"""Library scanner.

  ./run.command photolib.scan ingest [--root Photos] [--only list.txt]
  ./run.command photolib.scan derive [--limit N] [--workers N]
  ./run.command photolib.scan pair               pair Live Photo stills with their videos
  ./run.command photolib.scan all
  ./run.command photolib.scan video-dates [--apply]   re-read when videos were filmed; list (or store) wrong dates

rel_path is relative to the volume (e.g. 'Photos/Travel/IMG_1.jpg'), never absolute.
Prints 'PROGRESS n total' lines for the server's job runner.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from datetime import datetime

from . import media, organize
from .db import LIB_DIR, VOLUME, connect
from .paths import nfc, to_rel

MIN_DATE_MS = 631152000000                      # 1990-01-01: anything earlier is a zero/garbage date


def progress(n, total, every=200):
    if n == total or n % every == 0:
        print(f"PROGRESS {n} {total}", flush=True)


def walk(root, only=None):
    base = VOLUME / root
    hidden = {str(VOLUME / t) for t in organize.TIERS}   # the dot-folders walked: Hidden and Personal stay in the library
    for d, dirs, files in os.walk(base):
        dirs[:] = [x for x in dirs if x not in media.SKIP_NAMES
                   and (not x.startswith(".") or os.path.join(d, x) in hidden)]
        for f in files:
            if f.startswith(".") or f in media.SKIP_NAMES or f.lower().endswith(".xmp"):
                continue
            rel = to_rel(os.path.join(d, f), VOLUME)
            if only is None or rel in only:
                yield rel


def _identify(rel):
    p = VOLUME / rel
    fmt = media.sniff(p)
    return rel, fmt, (media.sha256(p) if media.kind_of(fmt) else None)


# The same file read under another OS can report a slightly different mtime (exFAT keeps 10 ms steps, FAT 2 s,
# and drivers round differently). Same size and within 2 s counts as unchanged, so moving the drive between
# computers doesn't re-hash the library.
MTIME_SLACK_NS = 2_000_000_000


def added_ms(db, h, now):
    """When content h joined the library: an existing copy's time (a Finder move or a second copy is not new;
    NULL stays NULL, so an old photo copied again doesn't show as "added today"), else now."""
    n, first = db.execute("SELECT count(*), min(added_ms) FROM media WHERE content_hash = ?", (h,)).fetchone()
    return first if n else now


def ingest(db, root, only=None, workers=4, stop=None):
    """stop(), optional: ends the walk / hashing at the next file; what was hashed so far is still recorded."""
    # Trashed files live in a dot-folder the walk skips; they are not "missing". Hidden ones are walked.
    known = {r["rel_path"]: (r["size"], r["mtime_ns"]) for r in db.execute(
        f"SELECT rel_path, size, mtime_ns FROM media WHERE rel_path LIKE ? AND {organize.PRESENT}", (root + "/%",))}
    seen, todo, rows, stopped = set(), [], [], False
    for rel in walk(root, only):
        if stop and stop():
            stopped = True
            break
        seen.add(rel)
        st = os.stat(VOLUME / rel)
        k = known.get(rel)
        if k and k[0] == st.st_size and k[1] is not None and abs(k[1] - st.st_mtime_ns) <= MTIME_SLACK_NS:
            continue                                        # unchanged: no rehash
        todo.append((rel, st.st_size, st.st_mtime_ns))
    print(f"ingest {root}: {len(seen)} files, {len(todo)} to hash", flush=True)
    stat = {r: (s, m) for r, s, m in todo}
    if todo and not stopped:
        if workers <= 1:
            for n, rel in enumerate(stat, 1):
                if stop and stop():
                    stopped = True
                    break
                _, fmt, h = _identify(rel)
                rows.append((rel, *stat[rel], fmt, h))
                progress(n, len(todo))
        else:
            # Registered in _POOLS like derive's pool, so a shutdown (kill_workers) reaches these workers too.
            ex = ProcessPoolExecutor(workers, initializer=_child_init)
            with _pools_lock:
                _POOLS.add(ex)
            try:
                for n, (rel, fmt, h) in enumerate(ex.map(_identify, stat, chunksize=16), 1):
                    rows.append((rel, *stat[rel], fmt, h))
                    progress(n, len(todo))
                    if stop and stop():
                        stopped = True
                        break
            except BaseException:
                stopped = True
                raise
            finally:
                with _pools_lock:
                    _POOLS.discard(ex)
                if stopped:
                    _kill_pool(ex)
                else:
                    ex.shutdown(wait=True)
    added = 0
    # The very first scan of a library finds everything at once: none of that counts as "added today".
    now = int(time.time() * 1000) if db.execute("SELECT 1 FROM media LIMIT 1").fetchone() else None
    with db:
        for rel, size, mtime, fmt, h in rows:
            kind = media.kind_of(fmt)
            if kind is None:
                continue                                    # pdf, lock files, unknown: not media
            db.execute("""
                INSERT INTO media(rel_path, size, mtime_ns, kind, format, content_hash, added_ms)
                VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(rel_path) DO UPDATE SET
                  size=excluded.size, mtime_ns=excluded.mtime_ns, kind=excluded.kind,
                  format=excluded.format,
                  thumb_ok = CASE WHEN content_hash IS excluded.content_hash THEN thumb_ok ELSE 0 END,
                  prev_ok  = CASE WHEN content_hash IS excluded.content_hash THEN prev_ok  ELSE 0 END,
                  error    = CASE WHEN content_hash IS excluded.content_hash THEN error    ELSE NULL END,
                  content_hash=excluded.content_hash""",      # added_ms kept: an edited file is not a new one
                       (rel, size, mtime, kind, fmt, h, added_ms(db, h, now)))
            added += 1
    gone = [r for r in known if r not in seen] if only is None and not stopped else []
    print(f"ingest {root}: {added} new/changed, {len(gone)} missing from disk", flush=True)
    for r in gone[:10]:
        print(f"  missing: {r}")
    return {"added": added, "missing": len(gone), **({"stopped": True} if stopped else {})}


COLS = ("width", "height", "duration_s", "taken_ms", "lat", "lon", "camera_make", "camera_model")


_POOLS = set()                                  # live derive pools, so a shutdown can kill their workers
_pools_lock = threading.Lock()


def _child_init():
    """Pool workers ignore Ctrl-C: the parent decides when they stop (no traceback spam on shutdown)."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        os.nice(10)                             # background work: interactive requests come first
    except (AttributeError, OSError):
        pass


KILL_GRACE_S = 1.5                              # SIGTERM, then this long before SIGKILL


def kill_workers(force=False):
    """Stop every ingest / derive worker process now (shutdown, second Ctrl-C): SIGTERM, a short wait, SIGKILL for
    any still alive, then reap them so nothing is left behind (no zombies, no leaked-semaphore warnings at exit).
    force: hardly wait before SIGKILL. Returns how many workers needed SIGKILL."""
    with _pools_lock:
        pools = list(_POOLS)
    return sum(_kill_pool(ex, grace=0.2 if force else KILL_GRACE_S) for ex in pools)


def _kill_pool(ex, grace=KILL_GRACE_S):
    procs = [p for p in list((getattr(ex, "_processes", None) or {}).values()) if p is not None]
    manager = getattr(ex, "_executor_manager_thread", None)    # read before shutdown() clears it
    for p in procs:
        try:
            p.terminate()
        except Exception:
            pass
    try:
        ex.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass
    deadline = time.monotonic() + grace
    for p in procs:
        try:
            p.join(max(0.0, deadline - time.monotonic()))
        except Exception:
            pass
    killed = 0
    for p in procs:
        try:
            if p.is_alive():
                p.kill()
                killed += 1
            p.join(1.0)                                         # reap
        except Exception:
            pass
    # The executor's own thread notices its workers are gone and releases its queues; wait for it briefly so
    # interpreter exit never blocks joining it.
    if manager is not None and manager.is_alive() and manager is not threading.current_thread():
        manager.join(2.0)
    return killed


def _render(job):
    h, rel, fmt, rot = job
    return h, media.render(VOLUME / rel, fmt, h, rotation=rot)


def derive(db, limit=None, workers=6, only=None, retry_errors=False, stop=None, step=None):
    """step(done, total), optional: called after each item is recorded (no extra decoding)."""
    if retry_errors:
        with db:
            n = db.execute("UPDATE media SET error=NULL WHERE error IS NOT NULL").rowcount
        print(f"derive: retrying {n} previously failed files", flush=True)
    last_commit = time.time()
    jobs = db.execute("""
        SELECT content_hash, min(rel_path), min(format), max(rotation), group_concat(rel_path, char(0)) FROM media
        WHERE content_hash IS NOT NULL AND error IS NULL AND (thumb_ok=0 OR prev_ok=0)
        GROUP BY content_hash ORDER BY min(rel_path)""").fetchall()
    if only is not None:
        jobs = [j for j in jobs if any(p in only for p in j[4].split("\0"))]
    jobs = [tuple(j[:4]) for j in jobs][:limit]
    total, errors, done, t0 = len(jobs), 0, 0, time.time()
    print(f"derive: {total} items, {workers} workers", flush=True)
    if step:
        step(0, total)

    def _record(n, h, meta):
        nonlocal errors, done, last_commit
        if meta.get("error", "").startswith("FileNotFoundError"):
            # Moved by the app since this scan listed it: render from its current path.
            cur = db.execute("SELECT rel_path, format, rotation FROM media WHERE content_hash=? LIMIT 1", (h,)).fetchone()
            if cur:
                meta = media.render(VOLUME / cur[0], cur[1], h, rotation=cur[2])
        if "error" in meta:
            errors += 1
            db.execute("UPDATE media SET error=? WHERE content_hash=?", (meta["error"], h))
        else:
            if (meta.get("taken_ms") or MIN_DATE_MS) < MIN_DATE_MS:
                meta["taken_ms"] = None
            # A corrected date (date_fix, P3.1) wins over the file's own; the file's is kept beside it.
            sets = ", ".join("taken_ms=coalesce((SELECT fixed_ms FROM date_fix WHERE content_hash=?), ?, taken_ms)"
                             if c == "taken_ms" else f"{c}=coalesce(?, {c})" for c in COLS)
            db.execute(f"UPDATE media SET thumb_ok=1, prev_ok=1, {sets} WHERE content_hash=?",
                       [x for c in COLS for x in ((h, meta.get(c)) if c == "taken_ms" else (meta.get(c),))] + [h])
            if meta.get("taken_ms") is not None:
                db.execute("UPDATE date_fix SET camera_ms=? WHERE content_hash=?", (meta["taken_ms"], h))
        done += 1
        if time.time() - last_commit > 1:    # short write locks: the server and others can write too
            db.commit()
            last_commit = time.time()
        progress(n, total)
        if step:
            step(n, total)

    if jobs:
        if workers <= 1:
            for n, job in enumerate(jobs, 1):
                if stop and stop():
                    break
                h, meta = _render(job)
                _record(n, h, meta)
        else:
            # Bounded submission: at most 2 jobs per worker in flight, so a stop never waits for the whole list.
            ex = ProcessPoolExecutor(workers, initializer=_child_init)
            with _pools_lock:
                _POOLS.add(ex)
            it, pending, n, stopped = iter(jobs), set(), 0, False
            try:
                def fill():
                    while len(pending) < workers * 2:
                        job = next(it, None)
                        if job is None:
                            return
                        pending.add(ex.submit(_render, job))
                fill()
                while pending:
                    if stop and stop():
                        stopped = True
                        break
                    finished, pending = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
                    for f in finished:
                        if stop and stop():
                            stopped = True
                            break
                        n += 1
                        h, meta = f.result()
                        _record(n, h, meta)
                    if stopped:
                        break
                    fill()
            except BaseException:
                stopped = True
                raise
            finally:
                with _pools_lock:
                    _POOLS.discard(ex)
                if stopped:
                    _kill_pool(ex)
                else:
                    ex.shutdown(wait=True)
    db.commit()
    if stop and stop():
        return {"done": done - errors, "errors": errors, "total": done, "stopped": True}
    dt = time.time() - t0
    print(f"derive: {done - errors} ok, {errors} errors, {dt:.0f}s"
          f" ({done / dt if dt else 0:.1f}/s)", flush=True)
    return {"done": done - errors, "errors": errors, "total": done}


def pair_live(db):
    """Pair Live Photo stills with their companion .mov in the same folder."""
    rows = db.execute(
        f"SELECT id, rel_path, kind, format FROM media WHERE {organize.PRESENT} ORDER BY rel_path"
    ).fetchall()
    images = {}     # (folder, stem_lower) -> (id, fmt, rel_path)
    videos = []     # (id, folder, stem_lower)
    rank = {"heic": 0, "jpeg": 1}
    for r in rows:
        folder, name = r["rel_path"].rsplit("/", 1) if "/" in r["rel_path"] else ("", r["rel_path"])
        stem, ext = os.path.splitext(name)
        s = stem.lower()
        if r["kind"] == "image" and r["format"] != "cr3":
            key = (folder, s)
            cand = (rank.get(r["format"], 2), r["rel_path"], r["id"])
            if key not in images or cand < images[key]:
                images[key] = cand
        elif r["kind"] == "video" and (r["format"] == "mov" or ext.lower() == ".mov"):
            videos.append((r["id"], folder, s))

    used_images, used_videos = set(), set()
    pairs = []
    # Exact stem matches first, then <stem>_3.mov -> <stem> image.
    for pass_strip in (False, True):
        for vid_id, folder, vs in videos:
            if vid_id in used_videos:
                continue
            if pass_strip:
                if not vs.endswith("_3"):
                    continue
                target_stem = vs[:-2]
            else:
                target_stem = vs
            img = images.get((folder, target_stem))
            if img and img[2] not in used_images:
                used_images.add(img[2])
                used_videos.add(vid_id)
                pairs.append((img[2], vid_id))

    with db:
        db.execute("UPDATE media SET live_pair_id = NULL WHERE live_pair_id IS NOT NULL")
        for img_id, vid_id in pairs:
            db.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (vid_id, img_id))
            db.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (img_id, vid_id))
    print(f"live: {len(pairs)} pairs")
    return len(pairs)


def _video_tags(path):
    out = subprocess.run([media.tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", str(path)],
                         capture_output=True, timeout=60).stdout
    return (json.loads(out or b"{}").get("format", {}) or {}).get("tags", {}) or {}


def _folder_date(rel):
    """The date an organised event folder is named by ('2026-12-07' or '2026-12'), else None."""
    parts = rel.split("/")
    if len(parts) < 4 or parts[1] != organize.ORGANISED.rsplit("/", 1)[-1]:
        return None
    m = re.match(r"(\d{4}-\d{2}(?:-\d{2})?)\b", parts[3])
    return m[1] if m else None


def video_dates(db, apply=False, tol_ms=120_000, workers=8, tags=_video_tags):
    """Re-read when each video was filmed (media.video_taken_ms) and list those whose taken_ms is off by more than
    tol_ms. apply: store the new taken_ms (only that column, every copy of the same bytes). Files are never moved:
    `folder` names the organised folder whose date no longer matches, for the user to move in the app."""
    rows = db.execute(f"""SELECT content_hash, min(rel_path) AS rel, max(taken_ms) AS taken FROM media
                          WHERE kind = 'video' AND content_hash IS NOT NULL AND {organize.PRESENT}
                            AND content_hash NOT IN (SELECT content_hash FROM date_fix)   -- corrected by hand (P3.1)
                          GROUP BY content_hash ORDER BY rel""").fetchall()

    def probe(r):
        try:
            return r, media.video_taken_ms(tags(VOLUME / r["rel"]))
        except (OSError, ValueError, subprocess.SubprocessError):
            return r, None

    changes = []
    with ThreadPoolExecutor(workers) as ex:
        for r, new in ex.map(probe, rows):
            if new is None or new < MIN_DATE_MS:
                continue
            if r["taken"] is not None and abs(new - r["taken"]) <= tol_ms:
                continue
            day = lambda ms: datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d") if ms else ""
            fd = _folder_date(r["rel"])
            # Flag only a folder that was named for the old date and not the new one (a trip folder named for its
            # first day already differed from later days: no note for those).
            stale = fd and not day(new).startswith(fd) and (r["taken"] is None or day(r["taken"]).startswith(fd))
            changes.append({"hash": r["content_hash"], "rel_path": r["rel"], "old_ms": r["taken"], "new_ms": new,
                            "folder": r["rel"].rsplit("/", 1)[0] if stale else None})
    if apply and changes:
        with db:
            db.executemany("UPDATE media SET taken_ms = ? WHERE content_hash = ?",
                           [(c["new_ms"], c["hash"]) for c in changes])
    return {"checked": len(rows), "changed": changes, "applied": bool(apply)}


def _fmt_ms(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M") if ms else "no date"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["ingest", "derive", "pair", "all", "video-dates"])
    ap.add_argument("--apply", action="store_true", help="video-dates: store the corrected dates (default: list only)")
    ap.add_argument("--root", default=LIB_DIR)
    ap.add_argument("--only", help="file of rel_paths (relative to --root), e.g. slice.txt")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--retry-errors", action="store_true", help="re-attempt files that failed before")
    ap.add_argument("--workers", type=int, default=max(2, (os.cpu_count() or 4) - 2))
    a = ap.parse_args()
    only = None
    if a.only:
        only = {nfc(f"{a.root}/{l.strip()}") for l in open(a.only, encoding="utf-8") if l.strip()}
    db = connect()
    if a.step == "video-dates":
        res = video_dates(db, apply=a.apply)
        for c in res["changed"]:
            note = f"   folder date differs: {c['folder']}" if c["folder"] else ""
            print(f"{_fmt_ms(c['old_ms'])} -> {_fmt_ms(c['new_ms'])}  {c['rel_path']}{note}")
        moved = sum(1 for c in res["changed"] if c["folder"])
        print(f"video-dates: {res['checked']} videos checked, {len(res['changed'])} with a wrong date, "
              f"{moved} in a folder named for another date; " + ("dates stored." if a.apply else "nothing changed "
              "(add --apply to store them)."))
        return 0
    if a.step in ("ingest", "all"):
        ingest(db, a.root, only, a.workers)
    if a.step in ("pair", "all"):
        pair_live(db)
    if a.step in ("derive", "all"):
        derive(db, a.limit, a.workers, only, a.retry_errors)


if __name__ == "__main__":
    sys.exit(main())
