"""Local web server: 127.0.0.1 only.

  GET  /                      grid UI (web/index.html)
  GET  /web/<file>            static assets
  GET  /api/state             health + counts
  GET  /api/storage           the library drive: {state online|missing|lost|found, drive, path}. Without the drive the
                              server still runs ("Storage not found" page at /, 503 + {storage} on every other API);
                              see "the library drive" near the end of this file.
  GET  /api/timeline          every unique media item, columnar, newest first
  GET  /api/timeline?folder=P files directly in folder P, oldest first
  GET  /api/places             place cards (countries, cities: count, centre, covers, dates) and map points
  GET  /api/places/items?country=C[&state=S][&city=X] | ?min_lat=&max_lat=&min_lon=&max_lon=   /api/timeline columns
  GET  /api/recent            "Added today": media first indexed since local midnight, columnar, newest first
  GET  /api/folders           folder tree with counts, date ranges, covers
  GET  /api/item/<id>         details for the viewer's info panel
  GET  /api/hidden            hidden photos (PLAN 3.5), columnar; POST /api/hide {ids, confirm?, preview?}, /api/unhide {ids}
                              Mac and Admin phones only; undo a hide with /api/undo {batch}
  GET  /api/organised         proposed organised/ tree: every proposal with counts and a cover
  GET  /api/organised/items   ?under=PATH | ?check=1 | ?day=YYYY-MM-DD   proposed files, columnar, with proposal ids
                              (check=1 adds cl/cp: CLIP's guess meme|document|screenshot|photo)
  GET  /api/organised/tags    ?under=PATH   a few CLIP words that fit those photos, as name ideas
  POST /api/organised/edit    {op, ...}   review edits, open proposals only, nothing moves on disk:
                              rename {id, folder} · place {id, place} · occasion {id, action: accept|edit|reject, name?} · move {ids, to} · leave_out {ids} ·
                              put_back {ids} · merge {id, into} · split {id, at}
  POST /api/organised/approve {ids | under | month, preview?}   make the folders and MOVE the originals
                              in (journaled, one batch); preview=true only counts. Hand-made folders never move.
  POST /api/organised/unapprove {batch}   put every file of that approval back; its proposals reopen
  GET  /api/organised/approvals            recent approvals (for Undo)
  GET  /api/organised/empty    dump folders that moves emptied (only Finder litter left)
  POST /api/organised/empty/remove {paths?}   remove them (litter to Trash, journaled); /empty/undo {batch}
  GET  /api/organised/undated  files without a date: proposed date and why, or none
  POST /api/organised/undated  {op: accept|set|reset, ids, day?}  then regroup, so dated files join their events
  GET  /api/organised/similar ?under=PATH   sets of similar photos inside one proposal, sharpest first
  GET  /api/similar ?gid=N    similar photo sets across the whole library, sharpest first (similar.py)
                              (?gids=1: only the sets' ids); POST /api/similar/keep {ids} | {undo}   "Keep all"
  GET  /api/similar/<group>   one set for the compare view: size, resolution, sharpness, face score, folder
  GET  /api/organised/dupes   dump copies already kept in a hand-made folder or organised/, columnar
  POST /api/organised/dupes/trash {ids?}   move those spare copies (all, or ids) to Trash; re-checked server side
  GET  /api/search            ?q=TEXT [&model=&k=&under=PATH&place=TEXT]   CLIP text search, best first
  GET  /thumb/<hash>.webp     320px grid tier   (immutable, cached forever)
  GET  /prev/<hash>.webp      1600px viewer tier
  GET  /original/<id>         original file, with HTTP Range (video seeking); ?dl=1 as a download with its real name
  GET  /video/<id>.mp4        browser-playable H.264/AAC MP4 copy of a video (made on first use via ffmpeg,
                              cached in cache/video/), with HTTP Range; phones may fetch it (Guest and Admin)
                              ?size=720 a lighter copy for phones; ?size=phone JSON: which one to play, or progress
  GET  /share/<id>.jpg        a full-size JPEG copy of a photo (HEIC too), turned as shown, no GPS: for phones and
                              WhatsApp. Cached in cache/share/; phones may fetch it (Guest and Admin)
  POST /api/upload            ?dest=&name=&mtime=&taken=&lat=&lon=&confirm=  raw file body + header X-Photolib-Upload: 1
                              Resumable: add &upload_id=<hex>&size=<whole file>&offset=<bytes already there>; the body
                              is the rest. 409 {offset} when offset is past where the .part ends (photolib.upload).
  POST /api/upload/status     ?dest=&upload_id=  {offset}: bytes of that upload already here. Same header, no body.
  GET  /api/phone             Connect Phone status; POST /api/phone/connect, /api/phone/disconnect
                              A phone talks to a second listener (phone.Phone, PhoneHandler below), never to this one.
  POST /api/shutdown          {force?}  start Quit: stop background work, phone, backup; snapshot; exit. Answers with
                              the live status at once (force: escalate a stop that is stuck)
  GET  /api/shutdown/status   {stopping, stage idle|stopping|done, step, detail, warnings, done, phone_was_on,
                              ready_to_close}: the page says "safe to close" only on ready_to_close
  GET  /api/client?tab=ID     EventSource held by each open desktop tab; POST /api/client/bye {tab} on pagehide.
                              When the last tab is gone for 5 s (closed, reloaded and not back, browser quit or
                              crashed), Photos quits (Presence; off with --no-auto-quit). Mac only, like shutdown.
  GET  /api/vaults            Vaults & Mirrors: backup targets with their status, the running job (photolib.mirror)
  GET  /api/vaults/browse     ?path=  subfolders, for picking a target folder; /api/vaults/progress  the running job
  POST /api/vaults/add        {name, kind, path, import_legacy_watermark?} · /edit {id, name?, path?, auto_sync?} · /remove {id}
  POST /api/vaults/sync       {id, dry_run}  Preview or Sync now in the background (409 if busy / not attached)
  POST /api/vaults/cancel     stop it.  All /api/vaults* are Mac only, never from a phone.
  GET  /api/settings          folder roles from config.json and the library's top folders (photolib.settings)
  POST /api/settings          {sources?, handmade?, inbox_dir?, auto_organise?}  save; /api/settings/regroup  refresh
                              the proposals after that. Mac only, never from a phone.
  GET  /api/xmp               the XMP sidecar batches written (photolib.xmp); POST /api/xmp/preview {show?} what a write
                              would do · /api/xmp/write  write one journaled batch · /api/xmp/undo {batch}  put it back
                              (skips sidecars changed since). One at a time (409 if busy). Mac only, never from a phone.
  POST /api/move              {ids, dest}  move originals on disk (journaled, never overwrites); progress streams as
                              "move_job" on /api/state
  POST /api/folders/move/preview {paths, dest, new_folder?}  what moving those folders would do (nothing touched)
  POST /api/folders/move      {paths, dest, new_folder?}  move whole folders (every file journaled, emptied source
                              trees removed, new folder made) as one batch; progress streams as "move_job"
  POST /api/undo              {batch}      reverse one move or folder move (and bring back folders it emptied and removed)
  POST /api/folders/remove-empty {batch, paths}  remove your own folders that move/trash batch emptied (joins its undo)
  POST /api/folders/delete    {path, confirm?, preview?, expect?}  delete a folder: its files to the Trash and the folder tree
                              removed, all one batch (Undo / restoring it from the Trash brings both back)
  POST /api/mkdir             {parent, name}
  GET  /api/trash             trashed files grouped by batch (the Trash view)
  POST /api/trash             {ids, confirm?}  move to Trash (journaled; 409 + folders if a hand-made folder needs confirming)
  POST /api/restore           {batch, ids?}    put a trash batch (or some of its photos) back
  POST /api/trash/empty       {batches, files, preview?}  delete those Trash batches for good: `files`
                              must equal their item count; progress streams as "trash_job"
  POST /api/reveal            {id} | {folder}  show that file, or open that library folder, in Finder
  GET  /api/unreadable        files that could not be read: timeline columns + err, path (not for Guest phones)
  POST /api/rate              {id | ids, favourite?, rating?}  set heart / 0..5 stars (ids: up to 2000, one transaction)
  POST /api/rotate            {id | ids, delta? | angle?}  orientation override & re-render previews (ids: up to 50, videos skipped)
  POST /api/export            {ids, mode, folder?, kind?, max_px?, videos?}  export resized/full JPEGs or originals
  POST /api/export/estimate   same body: {photos, videos, skipped, bytes} before exporting
  GET  /api/export/<token>    download exported zip
  (POSTs only from our own page: Host/Origin checked, JSON body required)

Adapted from kairothq/claude-photo-sorter scripts/server.py (MIT).
"""
import contextlib
import datetime
import gzip
import hashlib
import html as _html
import json
import mimetypes
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import winfs
from . import personal
from . import albums, approve, config, covers, drives, people, storage, cleanup, datefix, dupes, export, group, media, memories, mirror, opener, organize, phone, proposals, purge, review, scan, undated, upload
from .organize import VISIBLE, live_paired
from . import db as _db
from .db import APP, DB_PATH, ROOT, VOLUME, connect
from .paths import safe_rel, to_rel
from .listen import ExclusiveHTTPServer

HOST, PORT = "127.0.0.1", int(os.environ.get("PHOTOLIB_PORT", "8765"))
WEB = APP / "web"
CACHE = ROOT / "cache"
SNAP = ROOT / "snapshots"
PIDFILE = ROOT / "server.pid"
HEX = re.compile(r"^[0-9a-f]{64}$")

MIME = {"jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp",
        "heic": "image/heic", "cr3": "image/x-canon-cr3", "mp4": "video/mp4",
        "mov": "video/quicktime", "3gp": "video/3gpp", "avi": "video/x-msvideo",
        "wmv": "video/x-ms-wmv"}

_local = threading.local()
UPLOAD_IDLE = 60                                        # seconds an upload body may go without a byte
_xmp_lock = threading.Lock()                            # one sidecar preview / write / undo at a time
IMPORTER = None                                         # upload.Importer, started by main()
PHONE = None                                            # phone.Phone, made by main(); listens only after Connect
_exports = {}
_export_lock = threading.Lock()
_trash_job = {"running": False, "done": 0, "total": 0, "bytes": 0, "error": None}
_trash_job_lock = threading.Lock()


def _trash_job_set(**kw):
    with _trash_job_lock:
        _trash_job.update(kw)


def trash_job_state():
    with _trash_job_lock:
        return dict(_trash_job)


def _run_trash_job(fn):
    """Run a trash call while GET /api/state reports its live progress as "trash_job"."""
    _trash_job_set(running=True, done=0, total=0, bytes=0, error=None)
    try:
        return fn(lambda done, total, nbytes: _trash_job_set(done=done, total=total, bytes=nbytes))
    except Exception as e:
        _trash_job_set(error=str(e))
        raise
    finally:
        _trash_job_set(running=False)


_move_job = {"running": False, "done": 0, "total": 0, "bytes": 0, "error": None}
_move_job_lock = threading.Lock()


def _move_job_set(**kw):
    with _move_job_lock:
        _move_job.update(kw)


def move_job_state():
    with _move_job_lock:
        return dict(_move_job)


def _run_move_job(fn):
    """Run a move call while GET /api/state reports its live progress as "move_job"."""
    _move_job_set(running=True, done=0, total=0, bytes=0, error=None)
    try:
        return fn(lambda done, total, nbytes: _move_job_set(done=done, total=total, bytes=nbytes))
    except Exception as e:
        _move_job_set(error=str(e))
        raise
    finally:
        _move_job_set(running=False)


def _prune_exports(now=None):
    now = time.time() if now is None else now
    stale = [k for k, (_, at) in _exports.items() if now - at > 900]
    for k in stale:
        p, _ = _exports.pop(k)
        winfs.unlink(p, missing_ok=True)


def _cleanup_exports(tmp_dir=None):
    """Remove any tracked or leftover export ZIPs from temp on server start or shutdown."""
    with _export_lock:
        for _, (p, _) in list(_exports.items()):
            winfs.unlink(p, missing_ok=True)
        _exports.clear()
    base = Path(tempfile.gettempdir() if tmp_dir is None else tmp_dir)
    for p in base.glob("photolib-export-*.zip"):
        winfs.unlink(p, missing_ok=True)


def db():
    """One connection per handler thread (sqlite3 objects aren't shareable across threads)."""
    if not hasattr(_local, "con"):
        _local.con = connect()
    return _local.con


def close_db():
    """Close this thread's connection. Each browser connection gets its own handler thread, so without this every
    one that ended left an open database behind (Quit then warned about them: ResourceWarning)."""
    con = _local.__dict__.pop("con", None)
    if con is not None:
        con.close()


_PAGES, _PAGES_LOCK, _PAGES_BUILDING = {}, threading.Lock(), {}


def _pages_pins():
    return people._cache.get("val"), covers._CLIP.get("latest", (0, None))[1]


def _pages_key(con, pins):
    """What /api/albums and /api/people depend on, without building them: every commit (from any thread or
    process) changes library.db or its -wal file, the face and image vectors are files too, "Recently added" and
    the like move with the day, and two results are refreshed in memory in the background (People suggestions,
    CLIP cover scores) — those by identity. None: not cacheable (an in-memory database)."""
    path = con.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        return None
    files = [Path(path), Path(path + "-wal")]
    for root in dict.fromkeys((Path(path).parent / "vectors", ROOT / "vectors")):
        files += sorted(root.glob("*/*.npy"))
    stats = []
    for f in files:
        try:
            st = f.stat()
            stats.append((str(f), st.st_mtime_ns, st.st_size))
        except OSError:
            stats.append((str(f), None))
    return tuple(stats), time.strftime("%Y-%m-%d %z"), tuple(map(id, pins))


def cached_page(name, build):
    """build(), reused while _pages_key() holds: the Albums page took 1–3 s on every visit (13 s cold) and
    People 0.3 s, though nothing had changed in between. The objects behind the identities are kept with the
    entry, so an id can't be reused by a new object while it is cached. Callers must not change what it returns."""
    if _pages_key(db(), ()) is None:
        return build()
    with _PAGES_LOCK:
        building = _PAGES_BUILDING.setdefault(name, threading.Lock())
    with building:                     # one build at a time: a second visit (or the startup warm-up) waits for it
        pins = _pages_pins()
        key = _pages_key(db(), pins)
        with _PAGES_LOCK:
            hit = _PAGES.get(name)
        if hit is not None and hit[0] == key:
            return hit[1]
        val = build()
        with _PAGES_LOCK:
            _PAGES[name] = (key, val, pins)
        return val


def albums_page():
    """Every album card for /api/albums: the automatic ones (Best of, people, occasions, places, library), then
    the user's own. Cached by cached_page()."""
    from . import best_album, library_albums, occasion_score, people_albums, places

    def build():
        best = best_album.albums(db())                  # automatic albums (Best of, Dashain) first
        return (best + people_albums.albums(db(), [a["cover"] for a in best])
                + occasion_score.albums(db())
                + places.albums(db())
                + library_albums.albums(db())
                + albums.list_albums(db())["albums"])
    return cached_page("albums", build)


def places_page():
    """/api/places, cached by cached_page() (0.2 s per visit, 1.9 s cold). Whether place names are installed is
    asked every time: the download is a file, not a database change."""
    from . import geo, places
    return {**cached_page("places", lambda: places.summary(db())), "geo": geo.available()}


def organised_page():
    """/api/organised, cached by cached_page() (0.25 s per visit, 1.5 s cold). The empty-folder count is looked up
    every time: it depends on folders on disk."""
    from . import occasion_score, similar

    def build():
        return {**review.tree(db()), "dupes": dupes.summary(db()), "similar": review.similar_counts(db()),
                "similar_all": len(similar.open_sets(db())), "occasions": occasion_score.open_count(db())}
    return {**cached_page("organised", build), "empty": len(cleanup.empty_folders(db()))}


_backup_due = {"at": 0.0, "v": []}


def backup_due(con):
    """mirror.overdue() for /api/state, polled every few seconds: worked out at most once a minute (it counts
    changes for old targets). A target that can't be read counts as not due, quietly."""
    now = time.monotonic()
    if now - _backup_due["at"] >= 60:
        try:
            v = mirror.overdue(con)
        except Exception:
            v = []
        _backup_due.update(at=now, v=v)
    return _backup_due["v"]


BACKUP_EVERY = 30                   # seconds between looks for an auto_sync drive being attached


def backup_watch():
    """Server start, in the background (P3.5): every BACKUP_EVERY s, mirror.auto_tick() syncs an auto_sync target
    once when its drive is plugged in. Nothing happens unless a target has auto_sync turned on."""
    def run():
        while not _stopping.wait(BACKUP_EVERY):
            if any(t.get("auto_sync") for t in mirror.targets()):
                mirror.auto_tick(connect)
    threading.Thread(target=run, daemon=True, name="photolib-backup-watch").start()


def warm_pages():
    """Server start, in the background: build the Albums page (scores, face grouping and all), People, the Folders list,
    Places and Organised once, so their first visits are served from the cache. Best effort: a failure only means that visit is slow."""
    def run():
        try:
            for build in (albums_page, lambda: cached_page("people", lambda: people.list_people(db())),
                          lambda: cached_page("folders", _folders_from_db), places_page, organised_page):
                try:
                    build()
                except Exception:
                    pass
        finally:
            close_db()
    threading.Thread(target=run, daemon=True, name="photolib-pages-warm").start()


def timeline(fav_only=False, extra="", args=(), order="taken_ms IS NULL, taken_ms DESC, rel_path DESC"):
    # One tile per unique content: many files exist at two or more paths. The
    # representative is the alphabetically first path ("Photos from 2019" beats "...2026").
    # Paired Live Photo .mov videos are hidden here and shown through their still tile.
    if fav_only:
        extra += " AND favourite = 1"
    rows = db().execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, width, height, thumb_ok, error,
               paired, favourite, rating, rotation FROM (
          SELECT *, {live_paired()} AS paired,
                 row_number() OVER (PARTITION BY content_hash ORDER BY rel_path) AS rn
          FROM media
          WHERE content_hash IS NOT NULL AND {VISIBLE}
            AND NOT (kind = 'video' AND {live_paired()}){extra})
        WHERE rn = 1
        ORDER BY {order}""", args).fetchall()
    # Columnar: ~4x smaller than a list of objects at 44k rows.
    return {
        "id": [r[0] for r in rows],
        "h": [r[1] for r in rows],
        "t": [r[2] // 1000 if r[2] is not None else None for r in rows],
        "v": [1 if r[3] == "video" else 0 for r in rows],
        "d": [round(r[4]) if r[4] else 0 for r in rows],
        "ok": [1 if r[7] else (2 if r[8] else 0) for r in rows],   # 0 pending, 1 ready, 2 error
        "l": [1 if r[9] else 0 for r in rows],
        "f": [1 if r[10] else 0 for r in rows],
        "r": [r[11] or 0 for r in rows],
        "ro": [r[12] or 0 for r in rows],
    }


UNREADABLE = "error IS NOT NULL AND error != 'emptied from Trash'"


def unreadable_items():
    """Files the scanner or the preview maker could not read (P1.3), newest first: /api/timeline columns plus
    `err` (media.error) and `path` (where it is, for Show in Finder). Hidden and Trash rows are left out."""
    out = timeline(extra=f" AND {UNREADABLE}")
    info = {r[0]: (r[1], r[2]) for r in db().execute(
        f"SELECT id, error, rel_path FROM media WHERE {UNREADABLE} AND content_hash IS NOT NULL AND {VISIBLE}")}
    out["err"] = [info.get(i, (None, None))[0] for i in out["id"]]
    out["path"] = [info.get(i, (None, None))[1] for i in out["id"]]
    return out


RECENT_H = 48


def added_today():
    """Photos the library first saw in the last RECENT_H hours, newest first: the "Recently added" strip.
    Same columns as /api/timeline, plus `day` (the client clears the strip when it changes) and `stamp`
    (unchanged = nothing new, so the minute poll needn't redraw)."""
    start = (time.time() - RECENT_H * 3600) * 1000
    out = timeline(extra=" AND added_ms >= ?", args=(int(start),), order="added_ms DESC, rel_path DESC")
    top = db().execute("SELECT max(added_ms) FROM media WHERE added_ms >= ?", (int(start),)).fetchone()[0]
    return {**out, "day": datetime.date.today().isoformat(), "stamp": f"{len(out['id'])}:{top or 0}"}


def hidden_items(pred=organize.HIDDEN_SQL):
    """The Hidden view (PLAN 3.5): hidden photos, one tile per content, newest first. Mac and Admin phones only."""
    rows = db().execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error, paired, favourite, rating, rotation FROM (
          SELECT *, {live_paired()} AS paired,
                 row_number() OVER (PARTITION BY content_hash ORDER BY rel_path) AS rn
          FROM media WHERE content_hash IS NOT NULL AND {pred}
            AND NOT (kind = 'video' AND {live_paired()}))
        WHERE rn = 1
        ORDER BY taken_ms IS NULL, taken_ms DESC, rel_path DESC""").fetchall()
    return {
        "id": [r[0] for r in rows], "h": [r[1] for r in rows],
        "t": [r[2] // 1000 if r[2] is not None else None for r in rows],
        "v": [1 if r[3] == "video" else 0 for r in rows],
        "d": [round(r[4]) if r[4] else 0 for r in rows],
        "ok": [1 if r[5] else (2 if r[6] else 0) for r in rows],
        "l": [1 if r[7] else 0 for r in rows],
        "f": [1 if r[8] else 0 for r in rows],
        "r": [r[9] or 0 for r in rows],
        "ro": [r[10] or 0 for r in rows],
    }


def personal_items():
    """The Personal view: the same shape as hidden_items(), for PERSONAL. Only once Personal is unlocked."""
    return hidden_items(organize.PERSONAL_SQL)


def folder_items(folder):
    """Files directly in one folder (not subfolders), oldest first. No cross-folder dedupe:
    a photo filed in two of your folders belongs in both."""
    rows = db().execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error,
               {live_paired()}, favourite, rating, rotation FROM media
        WHERE content_hash IS NOT NULL AND {VISIBLE}
          AND NOT (kind = 'video' AND {live_paired()})
          AND rel_path LIKE ? ESCAPE '\\' AND instr(substr(rel_path, ?), '/') = 0
        ORDER BY taken_ms IS NULL, taken_ms, rel_path""",
        (folder.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%", len(folder) + 2)).fetchall()
    return {
        "id": [r[0] for r in rows], "h": [r[1] for r in rows],
        "t": [r[2] // 1000 if r[2] is not None else None for r in rows],
        "v": [1 if r[3] == "video" else 0 for r in rows],
        "d": [round(r[4]) if r[4] else 0 for r in rows],
        "ok": [1 if r[5] else (2 if r[6] else 0) for r in rows],
        "l": [1 if r[7] else 0 for r in rows],
        "f": [1 if r[8] else 0 for r in rows],
        "r": [r[9] or 0 for r in rows],
        "ro": [r[10] or 0 for r in rows],
    }


def folders():
    """Every folder (including ones that only hold subfolders) with recursive counts, date range, and covers:
    `covers` is a small pool of the subtree's best moments (smiles, faces, favourites; see covers.py) for the
    page to pick from per visit, `cover` the best of them. The database part is cached by cached_page() (0.3 s
    per visit on a big library); empty folders are looked up on disk every time, since the database doesn't
    know them."""
    out = dict(cached_page("folders", _folders_from_db))     # a fresh outer dict: the cached one is never changed
    lib = VOLUME / organize.LIB
    for d, dirs, _ in os.walk(lib):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for x in dirs:
            rel = to_rel(os.path.join(d, x), VOLUME)
            if rel not in out:
                out[rel] = {"n": 0, "direct": 0, "t0": None, "t1": None, "cover": None, "covers": []}
    return out


def _folders_from_db():
    """folders() for every folder that holds a visible item, from the database alone."""
    out = {}
    pools = covers.Pools(covers.library_signals(db()))
    for rel, h, t, ok, kind, fav, rating, fmt, w, hh, make, model in db().execute(
            f"SELECT rel_path, content_hash, taken_ms, thumb_ok, kind, favourite, rating, format, width, height, "
            f"camera_make, camera_model FROM media "
            f"WHERE content_hash IS NOT NULL AND {VISIBLE} AND NOT (kind = 'video' AND {live_paired()})"):
        parts = rel.split("/")[:-1]
        keys = []
        for depth in range(1, len(parts) + 1):
            key = "/".join(parts[:depth])
            keys.append(key)
            f = out.get(key)
            if f is None:
                f = out[key] = {"n": 0, "direct": 0, "t0": None, "t1": None, "cover": None, "covers": []}
            f["n"] += 1
            if depth == len(parts):
                f["direct"] += 1
            if t is not None:
                f["t0"] = t if f["t0"] is None or t < f["t0"] else f["t0"]
                f["t1"] = t if f["t1"] is None or t > f["t1"] else f["t1"]
        if ok:
            pools.add(keys, h, t, kind, fav, rating, covers.rule_junk(rel, kind, fmt, w, hh, make, model))
    for key, pool in pools.result().items():
        out[key]["covers"] = [h for _, h in pool]
        out[key]["cover"] = pool[0][1] if pool else None
    for f in out.values():
        f["t0"] = f["t0"] // 1000 if f["t0"] else None
        f["t1"] = f["t1"] // 1000 if f["t1"] else None
    return out


def item(mid):
    r = db().execute("SELECT * FROM media WHERE id=?", (mid,)).fetchone()
    if r is None:
        return None
    out = dict(r)
    out["name"] = os.path.basename(r["rel_path"])
    out["trashed"] = organize.in_trash(r["rel_path"])
    out["hidden"] = organize.in_hidden(r["rel_path"])
    fx = db().execute("SELECT camera_ms FROM date_fix WHERE content_hash = ?", (r["content_hash"],)).fetchone()
    out["date_fixed"] = fx is not None                   # P3.1: taken_ms was corrected; camera_taken_ms is the file's
    out["camera_taken_ms"] = fx[0] if fx else r["taken_ms"]
    out["personal"] = organize.in_personal(r["rel_path"])
    if r["live_pair_id"] and not db().execute(
            f"SELECT 1 FROM media WHERE id=? AND {organize.PRESENT}", (r["live_pair_id"],)).fetchone():
        out["live_pair_id"] = None   # partner is in the Trash: no Live playback

    # Copies as visible as the item: a visible photo never names a hidden path (D4 keeps them together anyway).
    same = organize.HIDDEN_SQL if out["hidden"] else organize.PERSONAL_SQL if out["personal"] else VISIBLE
    out["copies"] = [p[0] for p in db().execute(
        f"SELECT rel_path FROM media WHERE content_hash=? AND id<>? AND {same} ORDER BY rel_path",
        (r["content_hash"], mid))]
    out["people"] = [p[0] for p in db().execute("""
        SELECT DISTINCT p.name FROM face f JOIN person p ON p.id = f.person_id
        WHERE f.media_id IN (SELECT id FROM media WHERE content_hash = ?) AND p.name IS NOT NULL AND p.name <> ''
        ORDER BY p.name""", (r["content_hash"],))] if r["content_hash"] else []
    out["faces"] = item_faces(r["content_hash"])
    from . import ocr
    out["text"] = ocr.text_for(db(), r["content_hash"]) if r["content_hash"] else ""     # read in the photo (OCR)
    out["proposal"] = review.of_media(db(), mid)
    return out


def item_faces(content_hash):
    """Faces found on this photo (any copy of its content), for the viewer's "Who is this?": named, "Unnamed N"
    groups (auto = 1) and unnamed ones; never the ones marked "not a face" (source 'rejected')."""
    if not content_hash:
        return []
    return [{"id": f["id"], "x": f["x"], "y": f["y"], "w": f["w"], "h": f["h"], "person_id": f["person_id"],
             "name": f["name"], "auto": int(f["auto"] or 0), "source": f["source"]}
            for f in db().execute("""
        SELECT f.id, f.x, f.y, f.w, f.h, f.person_id, f.source, p.name, p.auto FROM face f
        LEFT JOIN person p ON p.id = f.person_id
        WHERE f.media_id IN (SELECT id FROM media WHERE content_hash = ?) AND coalesce(f.source, '') <> 'rejected'
        ORDER BY f.x, f.id""", (content_hash,))]


DAILY_KEEP = 7
WEEKLY_KEEP = 4
_DAILY_RE = re.compile(r"^library-daily-(\d{4}-\d{2}-\d{2})\.db$")
_WEEKLY_RE = re.compile(r"^library-weekly-(\d{4})-W(\d{2})\.db$")


def _link_or_copy(src: Path, dst: Path):
    """Hard-link src to dst (0 extra space on APFS) atomically, falling back to copy."""
    tmp = dst.with_name(dst.name + ".tmp")
    winfs.unlink(tmp, missing_ok=True)
    try:
        try:
            os.link(src, tmp)
        except OSError:
            shutil.copy2(src, tmp)
        winfs.replace(tmp, dst)
    finally:
        winfs.unlink(tmp, missing_ok=True)


def _prune_snapshots(snap_dir: Path, pattern: re.Pattern, parse_key, keep: int):
    """Keep the newest `keep` snapshots matching `pattern` by parsed date key."""
    found = []
    for p in snap_dir.iterdir():
        if not p.is_file():
            continue
        m = pattern.match(p.name)
        if not m:
            continue
        try:
            key = parse_key(m)
        except ValueError:
            continue
        found.append((key, p))
    found.sort(key=lambda entry: entry[0], reverse=True)
    for _, p in found[keep:]:
        winfs.unlink(p, missing_ok=True)


def vaults_listing(con):
    _backup_due["at"] = 0.0                        # the Backups page shows fresh status: so does the sidebar dot
    return {"targets": [{**t, "status": mirror.status(t, con)} for t in mirror.targets()],
            "progress": mirror.progress_state(), "legacy_state": mirror.legacy_path().exists(),
            "lib_dir": config.LIB_DIR}


def content_disposition(name):
    """attachment with the real file name: a plain-ASCII fallback plus the exact UTF-8 name (RFC 6266 / 5987)."""
    from urllib.parse import quote
    fallback = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name) or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


SHARE_KEEP = 200                                        # cache/share/ keeps the newest this many copies
VIDEO_KEEP = 100                                        # cache/video/ keeps the newest this many transcoded clips
_share_lock = threading.Lock()                          # one at a time: a 48 MP HEIC decode is a few hundred MB
_video_sem = threading.Semaphore(2)
_video_locks_guard = threading.Lock()
_video_locks = {}


def _prune_cache(base, pattern, keep):
    try:
        files = sorted(base.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for p in files[keep:]:
        winfs.unlink(p, missing_ok=True)


def share_copy(con, mid, cache=None, volume=None):
    """(path, download name) of the JPEG copy of photo `mid`, made on first use and cached by content
    and rotation. LookupError: no such id; ValueError: a video (it downloads as it is)."""
    r = con.execute("SELECT rel_path, format, kind, content_hash, rotation FROM media WHERE id=?", (mid,)).fetchone()
    if r is None or not r["content_hash"]:
        raise LookupError("not found")
    if r["kind"] != "image":
        raise ValueError("videos have no JPEG copy: download the original")
    base = (CACHE if cache is None else Path(cache)) / "share"
    h, rot = r["content_hash"], (r["rotation"] or 0) % 360
    dest = base / h[:2] / f"{h}-{rot}.jpg"
    name = os.path.splitext(os.path.basename(r["rel_path"]))[0] + ".jpg"
    if dest.exists():
        return dest, name
    with _share_lock:
        if not dest.exists():
            media.share_jpeg((VOLUME if volume is None else Path(volume)) / r["rel_path"], r["format"], dest, rot)
            _prune_share(base)
    return dest, name


def _prune_share(base, keep=None):
    _prune_cache(base, "*/*.jpg", SHARE_KEEP if keep is None else keep)


def play_video(con, mid, cache=None, volume=None, small=False, progress=None):
    """Path to a browser-playable H.264/AAC MP4 copy of video `mid`, transcoded on first use and cached by
    content and rotation (`small`: the 720p phone copy). LookupError: no such id; ValueError: not a video."""
    r = con.execute("SELECT rel_path, kind, content_hash, rotation FROM media WHERE id=?", (mid,)).fetchone()
    if r is None or not r["content_hash"]:
        raise LookupError("not found")
    if r["kind"] != "video":
        raise ValueError("not a video")
    base = (CACHE if cache is None else Path(cache)) / "video"
    h, rot = r["content_hash"], (r["rotation"] or 0) % 360
    dest = base / h[:2] / (f"{h}-{rot}-720.mp4" if small else f"{h}-{rot}.mp4")
    if dest.exists():
        try:
            os.utime(dest, None)
        except OSError:
            pass
        return dest
    key = str(dest)
    with _video_locks_guard:
        entry = _video_locks.get(key)
        if entry is None:
            entry = [threading.Lock(), 0]
            _video_locks[key] = entry
        entry[1] += 1
        lock = entry[0]
    try:
        with lock:
            if not dest.exists():
                with _video_sem:
                    media.transcode_video((VOLUME if volume is None else Path(volume)) / r["rel_path"], dest, rot,
                                          **({"small": True, "progress": progress} if small else {}))
                    _prune_cache(base, "*/*.mp4", VIDEO_KEEP)
            else:
                try:
                    os.utime(dest, None)
                except OSError:
                    pass
    finally:
        with _video_locks_guard:
            entry[1] -= 1
            if entry[1] == 0:
                _video_locks.pop(key, None)
    return dest


PHONE_MBPS = 4.5                                        # a video up to this plays on a phone as it is
PHONE_SMALL_BYTES = 8 << 20                             # so does a short clip: it is there before a copy would be
PHONE_LEFT_S = 20                                       # nobody asked for this long: the viewer moved on
_phone_jobs = {}                                        # media id and rotation -> {pct, asked, error}
_phone_jobs_lock = threading.Lock()


def phone_video(con, mid):
    """What a phone should play for video `mid`: {"play": "original"}, {"play": "small"} once the 720p copy is
    there, or {"pct": n} while it is being made in the background (asking again keeps it going)."""
    r = con.execute("SELECT kind, content_hash, rotation, size, duration_s FROM media WHERE id=?", (mid,)).fetchone()
    if r is None or not r["content_hash"]:
        raise LookupError("not found")
    if r["kind"] != "video":
        raise ValueError("not a video")
    size, dur = r["size"] or 0, r["duration_s"] or 0
    if size <= PHONE_SMALL_BYTES or (dur and size * 8 / dur <= PHONE_MBPS * 1e6):
        return {"play": "original"}
    h, rot = r["content_hash"], (r["rotation"] or 0) % 360
    if (CACHE / "video" / h[:2] / f"{h}-{rot}-720.mp4").exists():
        return {"play": "small"}
    key, now = (mid, rot), time.monotonic()
    with _phone_jobs_lock:
        job = _phone_jobs.get(key)
        if job and job["error"]:
            del _phone_jobs[key]                        # said once; opening the video again tries again
            return {"play": "original"}
        if job:
            job["asked"] = now
            return {"pct": job["pct"]}
        job = _phone_jobs[key] = {"pct": 0, "asked": now, "error": None}
    threading.Thread(target=_make_phone_video, args=(key, job, dur), daemon=True, name="phone-video").start()
    return {"pct": 0}


def _make_phone_video(key, job, dur):
    def progress(done_s):
        job["pct"] = max(job["pct"], min(99, int(100 * done_s / dur))) if dur else 0
        # Left by its viewer: stop, so it doesn't hold up the video they went on to.
        return time.monotonic() - job["asked"] < PHONE_LEFT_S

    con = None
    try:
        con = _db.connect()
        play_video(con, key[0], small=True, progress=progress)
    except media.Cancelled:
        pass
    except Exception as e:
        print(f"phone copy of video {key[0]}: {type(e).__name__}: {e}"[:300], file=sys.stderr)
        job["error"] = True
    finally:
        if con is not None:
            con.close()
        with _phone_jobs_lock:
            if not job["error"] and _phone_jobs.get(key) is job:
                del _phone_jobs[key]


def browse_folders(path):
    """Subfolders of `path` (or the starting places: mounted drives and home), hidden ones left out.
    Never a 500: a missing or unreadable folder comes back with an error and no entries."""
    home = Path.home()
    roots = [{"name": "Home", "path": str(home)}]
    try:
        roots += [{"name": d.name, "path": str(d.path)} for d in mirror.mounted()]
    except OSError:
        pass
    if not path:
        return {"path": None, "parent": None, "dirs": roots, "roots": roots}
    p = Path(os.path.expanduser(path))
    out = {"path": str(p), "parent": str(p.parent) if p.parent != p else None, "dirs": [], "roots": roots}
    if not p.is_absolute():
        return {**out, "error": "not a full path"}
    try:
        out["dirs"] = [{"name": c.name, "path": str(c)} for c in sorted(p.iterdir(), key=lambda c: c.name.lower())
                       if not c.name.startswith(".") and c.is_dir()]
    except FileNotFoundError:
        out["error"] = "that folder doesn't exist"
    except NotADirectoryError:
        out["error"] = "that's a file, not a folder"
    except OSError as e:
        out["error"] = e.strerror or "can't read that folder"
    return out


def snapshot(db_path=None, snap_dir=None, today=None):
    """WAL checkpoint, then a consistent copy for the backup sync (HANDOFF trap #3), plus 7 daily and 4 weekly copies."""
    db_path = DB_PATH if db_path is None else Path(db_path)
    snap_dir = SNAP if snap_dir is None else Path(snap_dir)
    day = datetime.date.today() if today is None else today
    if isinstance(day, datetime.datetime):
        day = day.date()

    snap_dir.mkdir(parents=True, exist_ok=True)
    latest = snap_dir / "library.db"
    tmp = snap_dir / "library.db.tmp"
    winfs.unlink(tmp, missing_ok=True)
    try:
        con = sqlite3.connect(db_path)
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            con.execute("VACUUM INTO ?", (str(tmp),))
        finally:
            con.close()
        winfs.replace(tmp, latest)
    finally:
        winfs.unlink(tmp, missing_ok=True)

    iso_year, iso_week, _ = day.isocalendar()
    daily = snap_dir / f"library-daily-{day.isoformat()}.db"
    weekly = snap_dir / f"library-weekly-{iso_year:04d}-W{iso_week:02d}.db"
    _link_or_copy(latest, daily)
    _link_or_copy(latest, weekly)
    _prune_snapshots(snap_dir, _DAILY_RE, lambda m: datetime.date.fromisoformat(m.group(1)), DAILY_KEEP)
    _prune_snapshots(
        snap_dir,
        _WEEKLY_RE,
        lambda m: datetime.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1),
        WEEKLY_KEEP,
    )
    return latest


def _tiles_for_hashes(con, hashes):
    """{content_hash: row} with one visible tile per hash, chosen as the timeline does (first path,
    not in the Trash, not a Live Photo video hidden behind its still)."""
    out = {}
    hs = list(hashes)
    for k in range(0, len(hs), 900):
        chunk = hs[k:k + 900]
        for r in con.execute(f"""
                SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error,
                       {live_paired()} AS paired, favourite, rating, rotation FROM media
                WHERE content_hash IN ({','.join('?' * len(chunk))}) AND {VISIBLE}
                  AND NOT (kind = 'video' AND {live_paired()})
                ORDER BY rel_path""", chunk):
            out.setdefault(r["content_hash"], r)
    return out


def _proposal_hashes(con, under=None, place=None):
    """Content hashes filed under an organised path and/or at a place (proposal.place contains it)."""
    where, args = [], []
    if under:
        esc = under.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(p.path = ? OR p.path LIKE ? ESCAPE '\\')")
        args += [under, esc + "/%"]
    if place:
        where.append("instr(lower(coalesce(p.place, '')), lower(?)) > 0")
        args.append(place)
    return {r[0] for r in con.execute(f"""
        SELECT DISTINCT m.content_hash FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
        JOIN media m ON m.id = i.media_id WHERE m.content_hash IS NOT NULL AND {' AND '.join(where)}""", args)}


def clip_models():
    from . import clip
    return clip.available()


def _dated_hashes(con, t0=None, t1=None):
    """Content hashes of visible files taken between t0 and t1 (epoch seconds, either may be None)."""
    where, args = [], []
    if t0 is not None:
        where.append("taken_ms >= ?"); args.append(int(t0) * 1000)
    if t1 is not None:
        where.append("taken_ms <= ?"); args.append(int(t1) * 1000 + 999)
    return {r[0] for r in con.execute(
        f"SELECT DISTINCT content_hash FROM media WHERE content_hash IS NOT NULL AND {VISIBLE} AND {' AND '.join(where)}", args)}


SEARCH_QUAL = re.compile(r'(?i)(?<!\S)(file|camera|type):("[^"]*"|\S+)')
SEARCH_TYPES = {"video": "kind = 'video'", "photo": "kind = 'image'", "live": None,
                "raw": "format = 'cr3'", "heic": "format = 'heic'", "jpeg": "format = 'jpeg'", "jpg": "format = 'jpeg'",
                "png": "format = 'png'", "gif": "format = 'gif'"}


def split_qualifiers(q):
    """Pull file:/camera:/type: filters out of a search ('file:IMG_01 beach' -> ([('file', 'img_01')], 'beach')).
    Values are lower-cased; "quoted values" may hold spaces. Unknown type: values raise ValueError."""
    quals = []
    for m in SEARCH_QUAL.finditer(q or ""):
        key, val = m[1].lower(), m[2].strip('"').strip().lower()
        if not val:
            continue
        if key == "type" and val not in SEARCH_TYPES:
            raise ValueError(f"type: is one of {', '.join(sorted(SEARCH_TYPES))}")
        quals.append((key, val))
    return quals, " ".join(SEARCH_QUAL.sub(" ", q or "").split())


def _qualifier_hashes(con, quals):
    """Content hashes of visible files matching every file:/camera:/type: filter."""
    where, args = [], []
    for key, val in quals:
        if key == "file":                          # anywhere in the path inside the library: file or folder name
            where.append("instr(lower(substr(rel_path, ?)), ?) > 0")
            args += [len(organize.LIB) + 2, val]
        elif key == "camera":
            where.append("instr(lower(coalesce(camera_make, '') || ' ' || coalesce(camera_model, '')), ?) > 0")
            args.append(val)
        elif val == "live":
            where.append(f"kind = 'image' AND {live_paired()}")
        else:
            where.append(SEARCH_TYPES[val])
    return {r[0] for r in con.execute(
        f"SELECT DISTINCT content_hash FROM media WHERE content_hash IS NOT NULL AND {VISIBLE} AND {' AND '.join(where)}",
        args)}


def search(con, q, model=None, k=300, under=None, place=None, t0=None, t1=None, index=None):
    """Text search: photos whose own text (OCR) has the words come first, then CLIP matches. Columnar like
    /api/timeline, plus s = score (1 for a text match) and tx = 1 for a text match. With a date range (t0/t1, epoch
    seconds) only photos taken in it are ranked, so a narrow range still gets its best matches. The type and star
    filters are applied in the page, as in the other views. file:/camera:/type: narrow the search (split_qualifiers).
    Without a CLIP index only names, filters and photo text are searched: no match is an empty result, with
    clip = False so the page can say why."""
    from . import clip, ocr
    q = (q or "").strip()
    if not q:
        raise ValueError("empty query")
    if not isinstance(k, int) or not 1 <= k <= 2000:
        raise ValueError("k must be 1..2000")
    within = _proposal_hashes(con, under, place) if (under or place) else None
    if t0 is not None or t1 is not None:
        dated = _dated_hashes(con, t0, t1)
        within = dated if within is None else within & dated
    quals, q = split_qualifiers(q)
    if quals:
        mine = _qualifier_hashes(con, quals)
        within = mine if within is None else within & mine
    who, q = people.split_names(con, q)            # "Mira beach": only Mira's photos, ranked for "beach"
    for pid in who:
        mine = people.person_hashes(con, pid)
        within = mine if within is None else within & mine
    only = (who or quals) and not q                # just names / filters: their photos, newest first
    if only:
        hs = within or set()
        tiles = _tiles_for_hashes(con, list(hs))
        hits = sorted(((h, 1.0) for h in hs if h in tiles), key=lambda x: -(tiles[x[0]]["taken_ms"] or 0))
        ix = None
    else:
        # Ask for extra: some hashes are only in the Trash or hidden and drop out below.
        texts = ocr.search(con, q, within=within, k=k + 200)
        ix = index or clip.get(model)
        seen = set(texts)
        hits = [(h, 1.0) for h in texts]
        if ix is not None and (within is None or within):
            hits += [(h, s) for h, s in ix.search(q, k=k + 200, within=within) if h not in seen]
        tiles = _tiles_for_hashes(con, [h for h, _ in hits])
    text_hit = set() if only else set(texts)
    rows = [(tiles[h], s) for h, s in hits if h in tiles][:None if only else k]
    return {
        "id": [r["id"] for r, _ in rows], "h": [r["content_hash"] for r, _ in rows],
        "t": [r["taken_ms"] // 1000 if r["taken_ms"] is not None else None for r, _ in rows],
        "v": [1 if r["kind"] == "video" else 0 for r, _ in rows],
        "d": [round(r["duration_s"]) if r["duration_s"] else 0 for r, _ in rows],
        "ok": [1 if r["thumb_ok"] else (2 if r["error"] else 0) for r, _ in rows],
        "l": [1 if r["paired"] else 0 for r, _ in rows],
        "f": [1 if r["favourite"] else 0 for r, _ in rows],
        "r": [r["rating"] or 0 for r, _ in rows],
        "ro": [r["rotation"] or 0 for r, _ in rows],
        "s": [round(s, 4) for _, s in rows],
        "tx": [1 if r["content_hash"] in text_hit else 0 for r, _ in rows],
        "model": ix.name if ix else None, "models": clip.available(), "clip": ix is not None or bool(only),
        "people": [r[0] for r in con.execute(f"SELECT name FROM person WHERE id IN ({','.join('?' * len(who))})", who)],
    }


def flag_labels(D, index=None):
    """Add CLIP guesses to "Needs a look" items: cl = meme | document | screenshot | photo
    (None if not indexed), cp = how sure (0..1). Unchanged when there is no index."""
    from . import clip
    ix = index or clip.get()
    if ix is None or not D.get("h"):
        return D
    got = ix.classify(set(D["h"]), clip.FLAG_PROMPTS)
    D["cl"] = [got[h][0] if h in got else None for h in D["h"]]
    D["cp"] = [round(got[h][1], 3) if h in got else None for h in D["h"]]
    return D


def event_tags(con, under, index=None):
    """A few words that fit the photos under an organised path, as name ideas."""
    from . import clip
    ix = index or clip.get()
    if ix is None or not under:
        return []
    return [w.removeprefix("a ").removeprefix("an ") for w in ix.tags(_proposal_hashes(con, under=under), clip.TAGS)]


def organised_edit(con, body):
    """One review edit. Every op changes proposals only; files stay where they are."""
    op = body.get("op")
    if op == "rename":
        return proposals.rename(con, body.get("id"), body.get("folder"))
    if op == "place":
        return proposals.set_place(con, body.get("id"), body.get("place"))
    if op == "move":
        return proposals.move(con, body.get("ids"), body.get("to"))
    if op == "leave_out":
        return proposals.leave_out(con, body.get("ids"))
    if op == "put_back":
        return proposals.put_back(con, body.get("ids"))
    if op == "merge":
        return proposals.merge(con, body.get("id"), body.get("into"))
    if op == "split":
        return proposals.split(con, body.get("id"), body.get("at"))
    if op == "occasion":                                     # the label's Accept / Edit / Not this (occasion_score)
        from . import occasion_score
        p = con.execute("SELECT id, key, path, place, status FROM proposal WHERE id = ?", (body.get("id"),)).fetchone()
        if p is None:
            raise ValueError("that folder no longer exists")
        try:
            return occasion_score.review_edit(con, p, body.get("action"), body.get("name"))
        except occasion_score.LabelError as e:
            raise ValueError(str(e)) from None
    raise ValueError("unknown edit op")


def reveal_folder(rel, volume=None):
    """Open a library folder in Finder. Only folders inside the library, never the Trash."""
    if not isinstance(rel, str) or not (rel == organize.LIB or rel.startswith(organize.LIB + "/")):
        raise ValueError("folder must be inside the library")
    try:
        safe_rel(rel, allow_dot=False)
    except ValueError:
        raise ValueError("invalid folder path") from None
    vol = (VOLUME if volume is None else Path(volume)).resolve()
    target, lib = (vol / rel).resolve(), (vol / organize.LIB).resolve()
    if target != lib and lib not in target.parents:
        raise ValueError("path outside the library")
    if not target.is_dir():
        return False
    opener.open_path(str(target))
    return True


def reveal(con, mid, volume=None):
    """Show a media item in Finder / Explorer. Always looks up the path by id."""
    if not isinstance(mid, int) or isinstance(mid, bool):
        raise ValueError("bad id")
    row = con.execute("SELECT rel_path FROM media WHERE id=?", (mid,)).fetchone()
    if row is None:
        return None
    vol = (VOLUME if volume is None else Path(volume)).resolve()
    target = (vol / row["rel_path"]).resolve()
    try:
        target.relative_to(vol)
    except ValueError:
        raise ValueError("path outside volume")
    if not target.exists():
        return False
    opener.reveal(str(target))
    return True


def rate(con, mid, favourite=None, rating=None):
    """Set heart (favourite 0/1) and/or star rating (0..5) on a media item and its exact duplicates."""
    if not isinstance(mid, int) or isinstance(mid, bool):
        raise ValueError("bad id")
    if favourite is None and rating is None:
        raise ValueError("favourite or rating required")
    updates, args = [], []
    if favourite is not None:
        if not isinstance(favourite, (bool, int)) or int(favourite) not in (0, 1):
            raise ValueError("bad favourite")
        updates.append("favourite = ?")
        args.append(int(bool(favourite)))
    if rating is not None:
        if isinstance(rating, bool) or not isinstance(rating, int) or not (0 <= rating <= 5):
            raise ValueError("rating must be 0..5")
        updates.append("rating = ?")
        args.append(rating)

    row = con.execute("SELECT id, content_hash, favourite, rating FROM media WHERE id=?", (mid,)).fetchone()
    if row is None:
        return None
    with con:
        if row["content_hash"]:
            con.execute(f"UPDATE media SET {', '.join(updates)} WHERE content_hash = ?", args + [row["content_hash"]])
        else:
            con.execute(f"UPDATE media SET {', '.join(updates)} WHERE id = ?", args + [mid])
    updated = con.execute("SELECT favourite, rating FROM media WHERE id=?", (mid,)).fetchone()
    return {"ok": True, "id": mid, "favourite": int(updated["favourite"] or 0), "rating": int(updated["rating"] or 0)}


def rotate(con, mid, delta=90, angle=None, volume=None):
    """Store clockwise orientation override (0|90|180|270) in DB and re-render previews.
    Originals are never re-encoded or modified."""
    if not isinstance(mid, int) or isinstance(mid, bool):
        raise ValueError("bad id")
    row = con.execute("SELECT id, rel_path, content_hash, kind, format, rotation FROM media WHERE id=?", (mid,)).fetchone()
    if row is None:
        return None
    if row["kind"] == "video":
        raise ValueError("videos cannot be rotated")
    if not row["content_hash"]:
        raise ValueError("media has no content_hash")
    if angle is not None:
        if isinstance(angle, bool) or not isinstance(angle, int) or angle % 90 != 0:
            raise ValueError("angle must be a multiple of 90")
        new_rot = angle % 360
    else:
        if isinstance(delta, bool) or not isinstance(delta, int) or delta % 90 != 0:
            raise ValueError("delta must be a multiple of 90")
        new_rot = ((row["rotation"] or 0) + delta) % 360

    vol = VOLUME if volume is None else Path(volume)
    meta = media.render(vol / row["rel_path"], row["format"], row["content_hash"], rotation=new_rot)
    if "error" in meta:
        raise RuntimeError(meta["error"])
    with con:
        con.execute(
            "UPDATE media SET rotation = ?, thumb_ok = 1, prev_ok = 1, "
            "width = coalesce(?, width), height = coalesce(?, height) WHERE content_hash = ?",
            (new_rot, meta.get("width"), meta.get("height"), row["content_hash"]),
        )
        from . import faces
        faces.rotate_boxes(con, row["content_hash"], new_rot - (row["rotation"] or 0))   # face boxes turn too (3.4)
        from . import ocr
        ocr.clear(con, row["content_hash"])          # text is read again from the upright preview
    out = con.execute("SELECT width, height FROM media WHERE id=?", (mid,)).fetchone()
    return {"ok": True, "id": mid, "rotation": new_rot, "width": out["width"], "height": out["height"]}


RATE_MAX, ROTATE_MAX = 2000, 50       # rotate re-renders previews one photo at a time: kept short, no background job


def _ids(ids, cap):
    if not isinstance(ids, list) or not ids:
        raise ValueError("ids must be a non-empty list")
    if any(not isinstance(i, int) or isinstance(i, bool) for i in ids):
        raise ValueError("bad id")
    if len(ids) > cap:
        raise ValueError(f"at most {cap} items at once")
    return list(dict.fromkeys(ids))


def rate_many(con, ids, favourite=None, rating=None):
    """rate() for many items in one transaction; exact duplicates follow. Unknown ids are counted as missing."""
    ids = _ids(ids, RATE_MAX)
    if favourite is None and rating is None:
        raise ValueError("favourite or rating required")
    if favourite is not None and (not isinstance(favourite, (bool, int)) or int(favourite) not in (0, 1)):
        raise ValueError("bad favourite")
    if rating is not None and (isinstance(rating, bool) or not isinstance(rating, int) or not (0 <= rating <= 5)):
        raise ValueError("rating must be 0..5")
    sets, args = [], []
    if favourite is not None:
        sets.append("favourite = ?"); args.append(int(bool(favourite)))
    if rating is not None:
        sets.append("rating = ?"); args.append(rating)
    rows = [con.execute("SELECT id, content_hash FROM media WHERE id=?", (i,)).fetchone() for i in ids]
    found = [r for r in rows if r is not None]
    hashes = {r["content_hash"] for r in found if r["content_hash"]}
    bare = [r["id"] for r in found if not r["content_hash"]]
    with con:
        for h in hashes:
            con.execute(f"UPDATE media SET {', '.join(sets)} WHERE content_hash = ?", args + [h])
        for i in bare:
            con.execute(f"UPDATE media SET {', '.join(sets)} WHERE id = ?", args + [i])
    return {"ok": True, "updated": len(found), "missing": len(ids) - len(found),
            "favourite": None if favourite is None else int(bool(favourite)), "rating": rating}


def rotate_many(con, ids, delta=90, angle=None, volume=None):
    """rotate() each photo once per content (duplicates share the rotation); videos are skipped and counted."""
    ids = _ids(ids, ROTATE_MAX)
    done, skipped, missing, failed, seen = [], 0, 0, [], set()
    for i in ids:
        row = con.execute("SELECT kind, content_hash FROM media WHERE id=?", (i,)).fetchone()
        if row is None:
            missing += 1
            continue
        if row["kind"] == "video":
            skipped += 1
            continue
        if row["content_hash"] in seen:
            continue
        seen.add(row["content_hash"])
        try:
            done.append(rotate(con, i, delta=delta, angle=angle, volume=volume))
        except (ValueError, RuntimeError) as e:
            if "multiple of 90" in str(e):
                raise
            failed.append({"id": i, "error": str(e)})
    return {"ok": True, "items": done, "skipped_videos": skipped, "missing": missing, "failed": failed}


# GET JSON the browser may keep and revalidate (ETag): the big views people move between. Anything else stays
# no-store: hidden photos, the Trash's or a job's live state, settings.
REUSABLE_JSON = re.compile(r"/api/(timeline|places(/items)?|memories|people(/\d+)?|albums(/[\w-]+)?)$")
GZIP_MIN, GZIP_LEVEL = 1024, 1          # level 1: the 4 MB timeline in ~50 ms; higher levels save little more


def _etag(body):
    return '"%s"' % hashlib.blake2b(body, digest_size=16).hexdigest()


def _if_none_match(value):
    """The ETags in an If-None-Match header (W/ prefixes dropped: a gzip copy is the same content)."""
    return {t.strip().removeprefix("W/") for t in (value or "").split(",") if t.strip()}


def _int_ids(body, with_id=False):
    """The media ids a POST body names: "ids" (and "id" when `with_id`), ints only."""
    ids = body.get("ids") if isinstance(body.get("ids"), list) else []
    if with_id:
        ids = ids + [body.get("id")]
    return [i for i in ids if isinstance(i, int) and not isinstance(i, bool)]


def _personal_changed():
    """Something moved into or out of Personal: drop caches that could still show it."""
    from . import covers, stories
    stories._CACHE.clear()
    covers._SIG.clear()
    people._cache["key"] = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "photolib"
    SESSION = "local"                                   # PhoneHandler: "phone"

    def finish(self):                                   # the browser's connection is done: so is this thread
        try:
            super().finish()
        finally:
            close_db()

    def _hosts(self):
        return {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    def _role(self):
        return None                                     # the Mac itself: no phone role

    _nostore = False                                    # this response holds Personal data: no-store, no ETag

    def handle_one_request(self):
        self._nostore = False
        super().handle_one_request()

    def send_header(self, keyword, value):
        if self._nostore:
            if keyword.lower() == "etag":
                return
            if keyword.lower() == "cache-control":
                value = "no-store"
        super().send_header(keyword, value)

    def _cookie(self, name):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return None

    def _personal_owner(self):
        """Who a Personal session belongs to: "local" for the Mac, the phone session for an Admin phone, None
        for a Guest (never Personal)."""
        return "local"

    def _personal_ok(self):
        owner = self._personal_owner()
        return owner is not None and personal.check(self._cookie(personal.COOKIE), owner)

    def _secret(self, mid=None, face=None):
        """Answer as if the item did not exist: a hidden item (or one trashed while hidden) asked for by a Guest
        phone (the Mac and Admin phones may open hidden items, PLAN 3.5 D1), or a Personal item (or one trashed
        from Personal) while Personal is locked here. An unlocked Personal item is sent no-store."""
        if face is not None:
            r = db().execute("SELECT media_id FROM face WHERE id = ?", (face,)).fetchone()
            mid = r[0] if r else None
        if mid is None:
            return False
        if self._role() == phone.GUEST and organize.is_secret(db(), mid):
            return True
        if organize.is_locked(db(), mid):
            if not self._personal_ok():
                return True
            self._nostore = True
        return False

    def _hash_secret(self, h):
        """/thumb and /prev are fetched by content hash: a Personal hash while locked does not exist."""
        if not organize.hash_locked(db(), h):
            return False
        if not self._personal_ok():
            return True
        self._nostore = True
        return False

    def _post_hits_secret(self, path, body):
        """A POST naming an item this client may not see (a Personal item while locked, a hidden one from a
        Guest), or a Trash batch holding Personal files while locked: answered 404, as if it did not exist."""
        if path.startswith("/api/albums/") and isinstance(body.get("ids"), list) and not self._personal_ok():
            # Albums answer for an id they can't use as for one that doesn't exist: drop locked ids silently.
            body["ids"] = [i for i in body["ids"] if not (isinstance(i, int) and organize.is_locked(db(), i))]
            return False
        ids = _int_ids(body, with_id=path in ("/api/rate", "/api/rotate", "/api/reveal"))
        if any(organize.is_locked(db(), i) for i in ids) and not self._personal_ok():
            return True
        faces = body.get("faces") if path.startswith("/api/people/") else None
        if isinstance(faces, list) and not self._personal_ok():     # a Personal photo's face, named or rejected
            fids = [f for f in faces if isinstance(f, int) and not isinstance(f, bool)]
            for i in range(0, len(fids), 500):
                chunk = fids[i:i + 500]
                if db().execute(f"SELECT 1 FROM face f JOIN media m ON m.id = f.media_id WHERE f.id IN "
                                f"({','.join('?' * len(chunk))}) AND {organize.sql(organize.LOCKED, 'm')} LIMIT 1",
                                chunk).fetchone():
                    return True
        if path in ("/api/undo", "/api/restore", "/api/trash/empty") and not self._personal_ok():
            bs = body.get("batches") if path == "/api/trash/empty" else [body.get("batch")]
            bs = [b for b in bs if isinstance(b, str)] if isinstance(bs, list) else []
            for b in bs:
                if any(organize.touches_personal(r[0]) or organize.touches_personal(r[1]) for r in db().execute(
                        "SELECT src, dst FROM move_log WHERE batch = ? AND state = 'done'", (b,))):
                    return True
        return False

    def _set_personal_cookie(self, tok):
        """The Personal session cookie: HttpOnly, SameSite=Strict, gone when the browser closes (no Max-Age)."""
        v = f"{personal.COOKIE}={tok}; HttpOnly; SameSite=Strict; Path=/" if tok else \
            f"{personal.COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
        self.send_response(200)
        self.send_header("Set-Cookie", v)

    def _personal_post(self, path, body):
        """POST /api/personal/{setup,unlock,lock,password}. Mac and Admin phones only."""
        owner = self._personal_owner()
        if owner is None:
            return self.send_err(404)
        tok = self._cookie(personal.COOKIE)
        try:
            if path == "/api/personal/setup":
                new = personal.setup(db(), body.get("password"), body.get("confirm"), owner)
            elif path == "/api/personal/unlock":
                new = personal.unlock(db(), body.get("password"), owner)
            elif path == "/api/personal/password":
                new = personal.change(db(), tok, owner, body.get("current"), body.get("password"), body.get("confirm"))
            elif path == "/api/personal/lock":
                personal.lock(tok)
                new = None
            else:
                return self.send_err(404)
        except personal.Wait as e:
            return self.send_json({"error": str(e), "retry_after": e.retry_after}, 429)
        except personal.Error as e:
            return self.send_json({"error": str(e)}, 400)
        out = json.dumps({"ok": True, **personal.status(db(), new, owner)}).encode()
        self._set_personal_cookie(new)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(out)

    def _same_site(self):
        """Host is us and Origin, if sent, is us too: blocks other websites and DNS rebinding."""
        origin, ok = self.headers.get("Origin"), self._hosts()
        return self.headers.get("Host") in ok and (origin is None or origin.removeprefix("http://") in ok)

    def log_message(self, fmt, *args):
        if os.environ.get("PHOTOLIB_DEBUG"):
            super().log_message(fmt, *args)

    # ---- responses ----
    def send_json(self, obj, code=200):
        body = json.dumps(obj, separators=(",", ":")).encode()
        reuse = code == 200 and self.command in ("GET", "HEAD") and REUSABLE_JSON.match(urlparse(self.path).path)
        self.send_body(body, "application/json", "private, no-cache" if reuse else "no-store", code=code,
                       etag=_etag(body) if reuse else None)

    def send_body(self, body, ctype, cache, code=200, etag=None):
        if self._nostore:
            etag = None
        """Bytes from memory. etag: the browser keeps them and asks again with If-None-Match; when nothing changed
        the answer is an empty 304, so a page visited before doesn't wait for the same megabytes again. Big text
        goes gzip-compressed when the browser takes it (a phone on Wi-Fi gets the 4 MB timeline as under 2 MB)."""
        if etag and code == 200 and etag in _if_none_match(self.headers.get("If-None-Match")):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            return self.end_headers()
        zipped = len(body) >= GZIP_MIN and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if zipped:
            body = gzip.compress(body, GZIP_LEVEL)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        if len(body) >= GZIP_MIN or zipped:
            self.send_header("Vary", "Accept-Encoding")
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        if etag:
            self.send_header("ETag", etag)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_page(self, name):
        """An HTML page from web/, with the library settings the scripts need before their first route
        (`<meta name="photolib-lib">`), so a deep link like #folders/Trips resolves against the right root."""
        try:
            html = (WEB / name).read_text(encoding="utf-8")
        except OSError:
            return self.send_err(404)
        meta = ('<meta charset="utf-8">\n<meta name="photolib-lib" content="%s">\n<meta name="photolib-inbox" content="%s">'
                % (_html.escape(organize.LIB, quote=True), _html.escape(config.INBOX_DIR, quote=True)))
        body = html.replace('<meta charset="utf-8">', meta, 1).encode()
        self.send_body(body, "text/html; charset=utf-8", "no-cache", etag=_etag(body))

    def send_web(self, name):
        """A script, style sheet or icon from web/: revalidated (ETag) and gzip-compressed, so a page load sends
        each file again only when it changed."""
        try:
            body = (WEB / name).read_bytes()
        except OSError:
            return self.send_err(404)
        self.send_body(body, mimetypes.guess_type(name)[0] or "application/octet-stream", "no-cache", etag=_etag(body))

    def _discard_body(self, limit=1 << 20):
        """A refused request's body: read it if small, else close after answering. Unread data left in the socket
        makes Windows reset the connection on close, and the client then loses the answer (WinError 10053)."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if 0 < n <= limit:
            try:
                self.rfile.read(n)
                return
            except OSError:
                pass
        self.close_connection = True

    def _xmp(self, path, body):
        from . import xmp
        if not _xmp_lock.acquire(blocking=False):
            return self.send_err(409, "XMP sidecars are already being written or undone")
        try:
            if path == "/api/xmp/preview":
                return self.send_json(xmp.preview(db(), body.get("show", 3)))
            if path == "/api/xmp/write":
                r = xmp.write(db(), progress=lambda *_: None)
                r["error_count"] = len(r["errors"])
                r["errors"] = [{"path": p, "error": e} for p, e in r["errors"][:20]]
                return self.send_json(dict(r, batches=xmp.batches(db())))
            if not isinstance(body.get("batch"), str):
                return self.send_err(400, "batch?")
            return self.send_json(dict(xmp.undo(db(), body["batch"]), batches=xmp.batches(db())))
        except xmp.XmpError as e:
            self.send_err(400, str(e))
        finally:
            _xmp_lock.release()

    def send_err(self, code, msg=""):
        body = msg.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, ctype=None, cache="no-cache", ranges=False, download=None):
        """download: a file name, to save the file under that name instead of showing it (Content-Disposition)."""
        try:
            f = open(path, "rb")
        except OSError:
            return self.send_err(404)
        with f:
            size = os.fstat(f.fileno()).st_size
            start, end = 0, size - 1
            rng = self.headers.get("Range") if ranges else None
            m = re.match(r"bytes=(\d*)-(\d*)$", rng or "")
            if m and (m[1] or m[2]):
                if m[1]:
                    start, end = int(m[1]), (int(m[2]) if m[2] else size - 1)
                else:                                   # suffix range: last N bytes
                    start = max(0, size - int(m[2]))
                end = min(end, size - 1)
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            length = end - start + 1
            self.send_header("Content-Type", ctype or mimetypes.guess_type(str(path))[0] or "application/octet-stream")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", cache)
            if download:
                self.send_header("Content-Disposition", content_disposition(download))
            if ranges:
                self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            remaining = length
            idle = self.connection.gettimeout()         # set on phone connections only (phone._Listener)
            if ranges and idle is not None:             # a paused or fully buffered video reads nothing for a while
                self.connection.settimeout(max(idle, phone.STREAM_TIMEOUT_S))
            try:
                while remaining > 0:
                    chunk = f.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass                                    # browser cancelled (normal while seeking)
            finally:
                if ranges and idle is not None:
                    self.connection.settimeout(idle)

    # ---- routing ----
    def do_HEAD(self):
        self.do_GET()

    def _offline(self, path, post=False):
        """The library drive isn't connected (or just went): answer what needs no drive and return True. False lets
        the request through: only routes that never touch the drive (static files, Quit, the tab stream)."""
        if _storage["state"] == "online":
            return False
        if path in (("/api/shutdown", "/api/client/bye") if post else ("/api/shutdown/status", "/api/client")):
            return False
        if not post:
            if path in ("/", "/index.html") or (path.startswith("/web/") and path.endswith(".html")):
                if self.SESSION == "local":
                    PRESENCE.nudge()
                self.send_page("storage.html")
                return True
            if path.startswith("/web/"):
                return False
            if path == "/api/storage":
                self.send_json(storage_state())
                return True
            if path == "/api/storage/browse" and self.SESSION == "local":
                self._storage_browse()
                return True
        elif path == "/api/storage/select" and self.SESSION == "local":
            return False                                # do_POST answers it (no drive needed)
        self.close_connection = True                    # a POST body may be left unread
        self.send_json({"error": "The library drive isn't connected.", "storage": storage_state()}, 503)
        return True

    def do_GET(self):
        path = urlparse(self.path).path
        parts = path.strip("/").split("/")
        if self._offline(path):
            return
        try:
            if path == "/api/storage":
                return self.send_json(storage_state())
            if path == "/api/storage/browse" and self.SESSION == "local":
                return self._storage_browse()
            if path in ("/", "/index.html"):
                if self.SESSION == "local":
                    PRESENCE.nudge()                    # a reload's tab is on its way: hold the tabs-closed countdown
                return self.send_page("index.html")
            if path == "/api/shutdown/status":
                st = shutdown_status()
                _status_watched.set()
                self.send_json(st)
                if st["ready_to_close"]:
                    _ready_seen.set()                   # sent: the listener may close now
                return
            if path == "/api/client":
                return self._client_stream()
            if parts[0] == "web" and len(parts) == 2 and not parts[1].startswith("."):
                if parts[1].endswith(".html"):
                    return self.send_page(parts[1])
                return self.send_web(parts[1])
            if parts[0] in ("thumb", "prev") and len(parts) == 2:
                h = parts[1].removesuffix(".webp")
                if not HEX.match(h):
                    return self.send_err(400)
                if self._hash_secret(h):
                    return self.send_err(404)
                return self.send_file(CACHE / parts[0] / h[:2] / f"{h}.webp", "image/webp",
                                      "public, max-age=31536000, immutable")
            if parts[0] == "face" and len(parts) == 2 and parts[1].removesuffix(".webp").isdigit():
                import io
                if self._secret(face=int(parts[1].removesuffix(".webp"))):
                    return self.send_err(404)
                try:
                    im = people.face_crop(db(), int(parts[1].removesuffix(".webp")), lambda h: CACHE / "prev" / h[:2] / f"{h}.webp")
                except LookupError:
                    return self.send_err(404)
                except OSError:
                    return self.send_err(404, "no preview")
                buf = io.BytesIO()
                im.save(buf, "WEBP", quality=80)
                data = buf.getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "image/webp")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "private, max-age=86400")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
                return
            if parts[0] == "original" and len(parts) == 2 and parts[1].isdigit():
                if self._secret(int(parts[1])):
                    return self.send_err(404)
                r = db().execute("SELECT rel_path, format FROM media WHERE id=?", (int(parts[1]),)).fetchone()
                if r is None:
                    return self.send_err(404)
                dl = parse_qs(urlparse(self.path).query).get("dl", [""])[0] == "1"
                return self.send_file(VOLUME / r["rel_path"], MIME.get(r["format"]), "private, max-age=3600",
                                      ranges=True, download=os.path.basename(r["rel_path"]) if dl else None)
            if parts[0] == "video" and len(parts) == 2 and re.fullmatch(r"\d+\.mp4", parts[1]):
                if self._secret(int(parts[1][:-4])):
                    return self.send_err(404)
                size = parse_qs(urlparse(self.path).query).get("size", [""])[0]
                try:
                    if size == "phone":                 # which file a phone should play, or how far its copy is
                        return self.send_json(phone_video(db(), int(parts[1][:-4])))
                    path = play_video(db(), int(parts[1][:-4]), **({"small": True} if size == "720" else {}))
                except LookupError:
                    return self.send_err(404)
                except ValueError as e:
                    return self.send_err(400, str(e))
                except Exception as e:
                    return self.send_err(422, f"can't play video: {type(e).__name__}: {e}"[:300])
                return self.send_file(path, "video/mp4", "private, max-age=86400", ranges=True)
            if parts[0] == "share" and len(parts) == 2 and re.fullmatch(r"\d+\.jpg", parts[1]):
                if self._secret(int(parts[1][:-4])):
                    return self.send_err(404)
                try:
                    path, name = share_copy(db(), int(parts[1][:-4]))
                except LookupError:
                    return self.send_err(404)
                except ValueError as e:
                    return self.send_err(400, str(e))
                except Exception as e:                      # unreadable / unsupported file: say so, don't 500
                    return self.send_err(422, f"can't make a JPEG copy: {type(e).__name__}: {e}"[:300])
                return self.send_file(path, "image/jpeg", "private, max-age=86400", download=name)
            if path == "/api/vaults":
                return self.send_json(vaults_listing(db()))
            if path == "/api/settings":
                from . import settings
                return self.send_json(settings.view())
            if path == "/api/xmp":
                from . import xmp
                return self.send_json({"batches": xmp.batches(db())})
            if path == "/api/vaults/progress":
                return self.send_json(mirror.progress_state())
            if path == "/api/vaults/browse":
                return self.send_json(browse_folders((parse_qs(urlparse(self.path).query).get("path") or [""])[0]))
            if path == "/api/upload/progress":
                # The uploader only needs the in-memory queue, not library-wide counts every 800 ms.
                return self.send_json({"import": IMPORTER.state.copy() if IMPORTER else None})
            if path == "/api/state":
                q = lambda s: db().execute(s).fetchone()[0]
                p_owner = self._personal_owner()
                p_ok = self._personal_ok()
                pers = None if p_owner is None else {"configured": personal.configured(db()), "unlocked": p_ok}
                if p_ok:
                    pers["count"] = q(f"SELECT count(DISTINCT content_hash) FROM media WHERE content_hash IS NOT NULL "
                                      f"AND {organize.PERSONAL_SQL} AND NOT (kind = 'video' AND {live_paired()})")
                return self.send_json({
                    "personal": pers,
                    "ok": True, "pid": _terminal_pid(),
                    "media": q(f"SELECT count(*) FROM media WHERE {VISIBLE}"),
                    "ready": q(f"SELECT count(*) FROM media WHERE thumb_ok=1 AND {VISIBLE}"),
                    "errors": q(f"SELECT count(DISTINCT content_hash) FROM media WHERE {UNREADABLE} AND content_hash IS NOT NULL "
                                f"AND {VISIBLE}"),                  # = tiles in /api/unreadable
                    "trash": q(f"SELECT count(*) FROM media WHERE {organize.TRASHED} AND content_hash IS NOT NULL"
                               + ("" if p_ok else f" AND NOT ({organize.LOCKED})")),
                    "trash_job": trash_job_state(),
                    # Backups not synced for a week with changes waiting (P3.5): the Mac only, phones never see targets.
                    "backup_due": None if self._role() else backup_due(db()),
                    "move_job": move_job_state(),
                    "favourites": q(f"SELECT count(DISTINCT content_hash) FROM media WHERE favourite=1 AND content_hash IS NOT NULL AND {VISIBLE}"),
                    # The Hidden view's count (as hidden_items() lists it); a Guest phone never learns there are any.
                    "hidden": None if self._role() == phone.GUEST else q(
                        f"SELECT count(DISTINCT content_hash) FROM media WHERE content_hash IS NOT NULL AND {organize.HIDDEN_SQL} "
                        f"AND NOT (kind = 'video' AND {live_paired()})"),
                    "clip": clip_models(),
                    "rescan": rescan_status(),
                    "import": IMPORTER.state if IMPORTER else None,
                    "uploads": upload.TRANSFERS.snapshot(guest=self._role() == phone.GUEST),
                    "handmade": sorted(organize.HANDMADE),
                    "lib_dir": organize.LIB,
                    "sources": config.current()["sources"],
                    "inbox_dir": config.INBOX_DIR,
                    "session": self.SESSION,
                    "platform": platform_info(),
                    "role": self._role(),                         # phone sessions: "guest" / "admin"
                })
            if path == "/api/timeline":
                qs = parse_qs(urlparse(self.path).query)
                folder = qs.get("folder", [None])[0]
                fav_only = qs.get("fav", ["0"])[0] == "1"
                return self.send_json(folder_items(folder) if folder else timeline(fav_only=fav_only))
            if path == "/api/places":
                return self.send_json(places_page())
            if path == "/api/places/items":
                from . import places
                try:
                    extra, args = places.items_filter(parse_qs(urlparse(self.path).query))
                except ValueError as e:
                    return self.send_err(400, str(e))
                return self.send_json(timeline(extra=extra, args=args))
            if path == "/api/recent":
                return self.send_json(added_today())
            if path == "/api/albums":
                from . import face_quality, faces
                return self.send_json({"albums": albums_page(),
                                       # faces found but never scored: the page says why there's no Best of
                                       "quality_missing": faces.has_models() and face_quality.missing()})
            if parts[:2] == ["api", "albums"] and len(parts) == 3 and parts[2].startswith("best-"):
                from . import best_album
                try:
                    return self.send_json(best_album.album(db(), parts[2]))
                except LookupError as e:
                    return self.send_err(404, str(e))
            if parts[:2] == ["api", "albums"] and len(parts) == 3 and people_albums_id(parts[2]):
                from . import people_albums
                try:
                    return self.send_json(people_albums.album(db(), parts[2]))
                except LookupError as e:
                    return self.send_err(404, str(e))
            if parts[:2] == ["api", "albums"] and len(parts) == 3 and parts[2].startswith("place-"):
                from . import places
                try:
                    meta, extra, args = places.album(db(), parts[2])
                except LookupError as e:
                    return self.send_err(404, str(e))
                return self.send_json({"album": meta, **timeline(extra=extra, args=args)})
            if parts[:2] == ["api", "albums"] and len(parts) == 3 and library_albums_id(parts[2]):
                from . import library_albums
                try:
                    meta, extra, args = library_albums.album(db(), parts[2])
                except LookupError as e:
                    return self.send_err(404, str(e))
                return self.send_json({"album": meta, **timeline(extra=extra, args=args)})
            if parts[:2] == ["api", "albums"] and len(parts) == 3 and parts[2].startswith("occ-"):
                from . import occasion_score
                try:
                    return self.send_json(occasion_score.album(db(), parts[2]))
                except LookupError as e:
                    return self.send_err(404, str(e))
            if parts[:2] == ["api", "albums"] and len(parts) == 3 and parts[2].isdigit():
                try:
                    return self.send_json(albums.get_album(db(), int(parts[2])))
                except LookupError as e:
                    return self.send_err(404, str(e))
            if path == "/api/people":
                from . import faces                             # the empty state says why there are none yet
                return self.send_json({**cached_page("people", lambda: people.list_people(db())),
                                       "face_models": faces.has_models()})
            if parts[:2] == ["api", "people"] and len(parts) == 3 and parts[2].isdigit():
                try:
                    result = people.get_person(db(), int(parts[2]))
                    if self.SESSION == "local" and not result["person"]["auto"]:
                        self._nostore = True
                        result["person"]["preferences"] = people.preferences(db(), int(parts[2]))
                        result["relations"] = people.RELATIONS
                        result["closeness"] = people.CLOSENESS
                    return self.send_json(result)
                except LookupError as e:
                    return self.send_err(404, str(e))
            if path == "/api/memories":
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                try:
                    ev = int(q["event"]) if q.get("event") else None
                except ValueError:
                    return self.send_err(400, "bad event id")
                try:
                    relations = self.SESSION == "local" or self._role() == phone.ADMIN
                    self._nostore = relations
                    return self.send_json(memories.memories(db(), today=q.get("day") or None, event_id=ev,
                                                            relations=relations))
                except ValueError as e:
                    return self.send_err(400, str(e))
                except LookupError as e:
                    return self.send_err(404, str(e))
            if path == "/api/folders":
                return self.send_json(folders())
            if path == "/api/trash":
                p_ok = self._personal_ok()
                self._nostore = p_ok
                return self.send_json(organize.trash_list(db(), personal=p_ok))
            if path == "/api/personal/status":
                if self._personal_owner() is None:
                    return self.send_err(404)
                return self.send_json(personal.status(db(), self._cookie(personal.COOKIE), self._personal_owner()))
            if path == "/api/personal":
                if self._personal_owner() is None:
                    return self.send_err(404)
                if not self._personal_ok():
                    return self.send_json({"locked": True}, 401)
                self._nostore = True
                return self.send_json(personal_items())
            if path == "/api/hidden":
                return self.send_json(hidden_items())
            if path == "/api/unreadable":
                return self.send_json(unreadable_items())
            if path == "/api/organised":
                return self.send_json(organised_page())
            if path == "/api/organised/items":
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                try:
                    D = review.items(db(), under=q.get("under"), check=q.get("check") == "1", day=q.get("day"))
                except ValueError as e:
                    return self.send_err(400, str(e))
                return self.send_json(flag_labels(D) if q.get("check") == "1" else D)
            if path == "/api/date/batches":
                return self.send_json({"batches": datefix.batches(db())})
            if path == "/api/phone":
                return self.send_json(PHONE.status() if PHONE else {"on": False})
            if path == "/api/organised/empty":
                return self.send_json({"folders": cleanup.empty_folders(db())})
            if path == "/api/organised/undated":
                return self.send_json(undated.listing(db()))
            if path == "/api/organised/similar":
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                return self.send_json(review.similar(db(), under=q.get("under")))
            if path == "/api/similar":
                from . import similar
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                if q.get("gids"):
                    return self.send_json({"gids": similar.open_gids(db())})
                g = q.get("gid", "")
                return self.send_json(similar.all_sets(db(), int(g) if g.isdigit() else None))
            if m := re.fullmatch(r"/api/similar/(\d+)", path):
                from . import similar
                d = similar.one_set(db(), int(m.group(1)))
                return self.send_json(d) if d else self.send_err(404, "no such set")
            if path == "/api/organised/occasions":
                from . import occasion_score
                return self.send_json(occasion_score.listing(db()))
            if path == "/api/organised/dupes":
                return self.send_json(dupes.listing(db()))
            if path == "/api/organised/approvals":
                return self.send_json({"approvals": approve.recent(db())})
            if path == "/api/organised/tags":
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                return self.send_json({"tags": event_tags(db(), q.get("under"))})
            if path == "/api/search":
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                try:
                    k = int(q.get("k", "300"))
                    t0, t1 = (int(q[x]) if q.get(x) else None for x in ("from", "to"))
                    return self.send_json(search(db(), q.get("q"), model=q.get("model") or None, k=k,
                                                 under=q.get("under") or None, place=q.get("place") or None,
                                                 t0=t0, t1=t1))
                except ValueError as e:
                    return self.send_err(400, str(e))
                except LookupError as e:
                    return self.send_json({"error": str(e)}, 503)
            if parts[:2] == ["api", "item"] and len(parts) == 3 and parts[2].isdigit():
                if self._secret(int(parts[2])):
                    return self.send_err(404)
                it = item(int(parts[2]))
                return self.send_json(it) if it else self.send_err(404)
            if parts[:2] == ["api", "export"] and len(parts) == 3:
                with _export_lock:
                    _prune_exports()
                    entry = _exports.pop(parts[2], None)
                if entry is None:
                    return self.send_err(404)
                zpath, _ = entry
                try:                                    # streamed from disk in 1 MB chunks: a big zip never sits in memory
                    return self.send_file(zpath, "application/zip", cache="no-store",
                                          download="photolib-export.zip")
                finally:                                # one download per token; the file is closed by now (Windows)
                    winfs.unlink(zpath, missing_ok=True)
            self.send_err(404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _client_stream(self):
        """GET /api/client?tab=ID: one per open desktop tab (photos.js), held open as an EventSource. Its closing
        (tab closed, browser quit or crashed) is how Presence knows the page is gone. It also tells the page when a
        shutdown starts elsewhere (Ctrl-C, another tab's Quit), so every tab shows the live shutdown screen."""
        tab = (parse_qs(urlparse(self.path).query).get("tab") or [""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", tab) or not self._same_site():
            return self.send_err(400 if self._same_site() else 403)
        self.close_connection = True                    # the stream ends with the connection
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        sock = self.connection
        PRESENCE.open(tab)
        try:
            self.wfile.write(b"retry: 1000\n\n")
            sock.settimeout(1.0)
            told, last, told_storage = False, time.time(), False
            up_seen, up_sent = -1, 0.0
            while True:
                if _storage["state"] != "online" and not told_storage:
                    # The drive is gone (or was never here): the page swaps itself for the Storage not found page.
                    self.wfile.write(b"event: storage\ndata: " + json.dumps(storage_state()).encode() + b"\n\n")
                    told_storage = True
                try:
                    data = sock.recv(64, socket.MSG_PEEK)
                    if not data:
                        break                           # the browser closed the connection
                    sock.recv(len(data))                # nothing is expected from the page: discard it
                except (TimeoutError, socket.timeout):
                    pass
                if _stopping.is_set() and not told:
                    self.wfile.write(b"event: stopping\ndata: {}\n\n")
                    told = True
                # Uploads from any device (a phone above all): on every start / finish, and about once a second
                # while bytes arrive, so this tab shows them even when it is idle and polls nothing.
                tr = upload.TRANSFERS
                if tr.version != up_seen or (tr.busy() and time.time() - up_sent >= 1):
                    up_seen, up_sent = tr.version, time.time()
                    self.wfile.write(b"event: uploads\ndata: " + json.dumps(tr.snapshot()).encode() + b"\n\n")
                    last = up_sent
                if time.time() - last >= 5:             # a dead peer (no FIN) shows up as a failed write
                    self.wfile.write(b": ping\n\n")
                    last = time.time()
        except OSError:
            pass                                        # reset / broken pipe: gone all the same
        finally:
            PRESENCE.close(tab)

    def _storage_browse(self):
        q = (parse_qs(urlparse(self.path).query).get("path") or [""])[0]
        self.send_json(storage.browse(q))

    def _storage_select(self, body):
        """POST /api/storage/select {path, create, promote}: open the library in the chosen folder (a fresh server,
        same port). A mirror answers 409 {confirm: "promote", backup: {...}} until promote is true.
        Local only: PhoneHandler never routes here."""
        if self.SESSION != "local":
            return self.send_err(403, "forbidden")
        try:
            r = storage.select(body.get("path"), body.get("create") is True, body.get("promote") is True)
        except storage.NeedsConfirm as e:                # a mirror: the page asks, then sends promote: true
            return self.send_json({"error": str(e), "confirm": "promote", "backup": e.info}, 409)
        except storage.StorageError as e:
            return self.send_json({"error": str(e)}, 400)
        self.send_json({"ok": True, **r})
        threading.Thread(target=_switch_storage, daemon=True).start()

    def _trusted(self):
        """Only our own page may POST. Blocks other websites (CSRF) and DNS-rebinding:
        Host must be us, Origin (if sent) must be us, body must be JSON (forces a CORS
        preflight from browsers, which we never approve)."""
        return self._same_site() and (self.headers.get("Content-Type") or "").startswith("application/json")

    def _upload(self):
        """POST /api/upload. The body is the raw file, so the JSON rule can't protect it: instead the
        custom header X-Photolib-Upload makes a browser ask first (CORS preflight), which we never approve."""
        if not self._same_site() or self.headers.get("X-Photolib-Upload") != "1":
            self._discard_body()
            return self.send_err(403, "forbidden")
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        try:
            length = int(self.headers.get("Content-Length") or 0)
            mtime = int(q["mtime"]) if q.get("mtime") else None
            taken = int(q["taken"]) if q.get("taken") else None
            lat = float(q["lat"]) if q.get("lat") else None
            lon = float(q["lon"]) if q.get("lon") else None
            offset = int(q.get("offset") or 0)
            size = int(q["size"]) if q.get("size") else None
        except ValueError:
            self.close_connection = True
            return self.send_json({"error": "bad Content-Length, mtime, taken, lat/lon, offset or size"}, 400)
        if IMPORTER:
            IMPORTER.begin()                    # a body is streaming in: the finishing batch waits for it
        self.connection.settimeout(UPLOAD_IDLE)  # a sender that vanished frees its upload id (P3.7) instead of hanging
        try:
            r = upload.receive(db(), self.rfile, length, dest=q.get("dest"), name=q.get("name"), mtime_ms=mtime,
                               taken_ms=taken, lat=lat, lon=lon, confirm=[c for c in q.get("confirm", "").split(",") if c],
                               who={"role": self._role() or "mac", "ip": self.client_address[0]},
                               upload_id=q.get("upload_id"), offset=offset, size=size)
        except organize.NeedsConfirm as e:
            self.close_connection = True
            return self.send_json({"error": str(e), "confirm": e.folders}, 409)
        except upload.WrongOffset as e:
            self.close_connection = True
            return self.send_json({"error": str(e), "offset": e.offset}, 409)
        except upload.UploadError as e:
            self.close_connection = True
            return self.send_json({"error": str(e)}, e.code)
        except (organize.MoveError, OSError) as e:
            self.close_connection = True
            return self.send_json({"error": str(e)}, 500 if isinstance(e, OSError) else 400)
        finally:
            self.connection.settimeout(None)
            if IMPORTER:
                IMPORTER.end()
        if IMPORTER and r["status"] == "uploaded" and r["id"]:
            IMPORTER.add(r["id"])
        self.send_json(r)

    def _upload_status(self):
        """POST /api/upload/status?dest=&upload_id= (no body): where a broken resumable upload can go on from."""
        self._discard_body()
        if not self._same_site() or self.headers.get("X-Photolib-Upload") != "1":
            return self.send_err(403, "forbidden")
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        try:
            return self.send_json(upload.status(q.get("dest"), q.get("upload_id")))
        except upload.UploadError as e:
            return self.send_json({"error": str(e)}, e.code)

    def _vaults(self, path, body):
        try:
            if path == "/api/vaults/add":
                t = mirror.add(body.get("name"), body.get("kind"), body.get("path"),
                               bool(body.get("import_legacy_watermark")), con=db())
                return self.send_json({"target": t})
            if path == "/api/vaults/edit":
                return self.send_json({"target": mirror.edit(body.get("id"), body.get("name"), body.get("path"),
                                                             body.get("auto_sync"))})
            if path == "/api/vaults/remove":
                return self.send_json(mirror.remove(body.get("id")))
            if path == "/api/vaults/sync":
                return self.send_json(mirror.start(body.get("id"), bool(body.get("dry_run"))))
            if path == "/api/vaults/cancel":
                return self.send_json(mirror.cancel())
            return self.send_err(404)
        except mirror.Busy as e:
            return self.send_json({"error": str(e)}, 409)

    def do_POST(self):
        path = urlparse(self.path).path
        if self._offline(path, post=True):
            return
        if path == "/api/upload":
            return self._upload()
        if path == "/api/upload/status":
            return self._upload_status()
        if not self._trusted():
            self._discard_body()
            return self.send_err(403, "forbidden")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if 0 <= n <= 1 << 20 else None
        except (ValueError, json.JSONDecodeError):
            body = None
        if not isinstance(body, dict):
            return self.send_err(400, "bad json")
        if path == "/api/storage/select":
            return self._storage_select(body)
        if path.startswith("/api/personal/"):
            return self._personal_post(path, body)
        if self._post_hits_secret(path, body):
            return self.send_json({"error": "not found"}, 404)
        try:
            if path == "/api/shutdown":
                # Starts stop() and answers at once with its live status: the page polls /api/shutdown/status
                # until ready_to_close. {"force": true} escalates a stop that is stuck.
                self.send_json(request_shutdown(force=body.get("force") is True, reason="Quit"))
            elif path == "/api/client/bye":
                tab = body.get("tab")
                if isinstance(tab, str):
                    PRESENCE.bye(tab)
                self.send_json({"ok": True})
            elif path.startswith("/api/vaults/"):
                self._vaults(path, body)
            elif path in ("/api/settings", "/api/settings/regroup"):
                from . import settings
                try:
                    self.send_json(settings.save(body) if path == "/api/settings" else settings.regroup(db()))
                except settings.SettingsError as e:
                    self.send_err(400, str(e))
            elif path in ("/api/xmp/preview", "/api/xmp/write", "/api/xmp/undo"):
                self._xmp(path, body)
            elif path == "/api/move/preview":
                self.send_json(organize.move_preview(db(), body.get("ids") or [], body.get("dest"), body.get("new_folder")))
            elif path == "/api/move":
                r = _run_move_job(lambda p: organize.move(db(), body.get("ids") or [], body.get("dest"), progress=p))
                self.send_json({**r, **cleanup.tidy_after(db(), r["batch"])} if r["moved"] else r)
            elif path == "/api/folders/move/preview":
                self.send_json(organize.move_folders_preview(db(), body.get("paths") or [], body.get("dest"),
                                                             body.get("new_folder")))
            elif path == "/api/folders/move":
                r = _run_move_job(lambda p: organize.move_folders(db(), body.get("paths") or [], body.get("dest"),
                                                                  body.get("new_folder"), progress=p))
                self.send_json({**r, **cleanup.tidy_after(db(), r["batch"])})
            elif path == "/api/undo":
                batch = str(body.get("batch") or "")
                if db().execute("SELECT 1 FROM folder_move WHERE batch = ? AND state = 'done'", (batch,)).fetchone():
                    return self.send_json(organize.undo_folder_move(db(), batch))
                n = cleanup.restore_dirs(db(), batch)          # folders the batch emptied and removed, if any
                if n and not db().execute("SELECT 1 FROM move_log WHERE batch = ? AND state = 'done'", (batch,)).fetchone():
                    return self.send_json({"undone": 0, "failed": [], "folders": n})   # an empty folder, deleted
                self.send_json(organize.undo(db(), batch, personal_ok=self._personal_ok()))
            elif path == "/api/folders/remove-empty":
                self.send_json(cleanup.remove_own(db(), str(body.get("batch") or ""), body.get("paths")))
            elif path == "/api/folders/delete":
                confirm = body.get("confirm") or []
                confirm = [c for c in confirm if isinstance(c, str)] if isinstance(confirm, list) else []
                if body.get("preview"):
                    return self.send_json(cleanup.delete_folder(db(), body.get("path"), confirm, preview=True))
                self.send_json(_run_trash_job(lambda p: cleanup.delete_folder(db(), body.get("path"), confirm, progress=p,
                                                                         expect=body.get("expect"))))
            elif path == "/api/mkdir":
                self.send_json({"path": organize.make_folder(body.get("parent"), body.get("name"))})
            elif path == "/api/trash":
                confirm = body.get("confirm") or []
                confirm = [c for c in confirm if isinstance(c, str)] if isinstance(confirm, list) else []
                if body.get("preview"):
                    return self.send_json(organize.trash(db(), body.get("ids") or [], confirm, preview=True))
                r = _run_trash_job(lambda p: organize.trash(db(), body.get("ids") or [], confirm, progress=p))
                self.send_json({**r, **cleanup.tidy_after(db(), r["batch"])} if r["trashed"] else r)
            elif path == "/api/hide":
                confirm = body.get("confirm") or []
                confirm = [c for c in confirm if isinstance(c, str)] if isinstance(confirm, list) else []
                target = body.get("target", "hidden")
                if target == "personal" and not self._personal_ok():
                    return self.send_json({"error": "Personal is locked", "locked": True}, 401)
                if body.get("preview"):
                    return self.send_json(organize.hide(db(), body.get("ids") or [], confirm, preview=True, target=target))
                r = organize.hide(db(), body.get("ids") or [], confirm, target=target)
                if target == "personal" or any(organize.is_locked(db(), i) for i in _int_ids(body)):
                    _personal_changed()
                self.send_json({**r, **cleanup.tidy_after(db(), r["batch"])} if r["hidden"] else r)
            elif path == "/api/unhide":
                r = organize.unhide(db(), body.get("ids") or [])
                _personal_changed()
                self.send_json(r)
            elif path == "/api/trash/empty":
                if body.get("preview"):
                    self.send_json(purge.preview(db(), body.get("batches")))
                else:
                    self.send_json(_run_trash_job(lambda p: purge.empty(db(), body.get("batches"), body.get("files"), progress=p)))
            elif path == "/api/restore":
                ids = body.get("ids")
                if not isinstance(ids, list):
                    cleanup.restore_dirs(db(), str(body.get("batch") or ""))   # a deleted folder's empty subfolders too
                self.send_json(organize.undo(db(), str(body.get("batch") or ""), ids if isinstance(ids, list) else None,
                                             personal_ok=self._personal_ok()))
            elif path == "/api/organised/approve":
                pids = approve.scope(db(), ids=body.get("ids"), under=body.get("under"), month=body.get("month"))
                if not pids:
                    raise approve.ApproveError("nothing open to approve there")
                self.send_json(approve.preview(db(), pids) if body.get("preview") else approve.approve(db(), pids))
            elif path == "/api/organised/unapprove":
                self.send_json(approve.undo(db(), body.get("batch")))
            elif path == "/api/similar/keep":
                from . import similar
                undo = body.get("undo")
                if undo is not None and (not isinstance(undo, int) or isinstance(undo, bool)):
                    raise ValueError("undo must be a keep id")
                self.send_json(similar.keep(db(), _int_ids(body)) if undo is None else similar.unkeep(db(), undo))
            elif path == "/api/organised/dupes/trash":
                ids = body.get("ids")
                if ids is not None and not isinstance(ids, list):
                    raise ValueError("ids must be a list")
                self.send_json(_run_trash_job(lambda p: dupes.trash(db(), ids, progress=p)))
            elif path == "/api/phone/connect":
                try:
                    st = PHONE.connect()
                except phone.PortBusy as e:
                    return self.send_json({"error": str(e)}, 409)
                try:
                    st = PHONE.code(body.get("role") or phone.GUEST)
                except phone.NotPrivate as e:
                    st = {**PHONE.status(), "error": str(e)}
                self.send_json(st)
            elif path == "/api/phone/code":                      # a QR code for a role, nobody disconnected
                try:
                    self.send_json(PHONE.code(body.get("role")))
                except phone.NotOn as e:
                    self.send_json({"error": str(e)}, 409)
                except (phone.NotPrivate, ValueError) as e:
                    self.send_json({**PHONE.status(), "error": str(e)}, 400)
            elif path == "/api/phone/disconnect":
                PHONE.disconnect()
                personal.lock_phones()
                self.send_json(PHONE.status())
            elif path == "/api/organised/empty/remove":
                self.send_json(cleanup.remove(db(), body.get("paths")))
            elif path == "/api/organised/empty/undo":
                self.send_json(cleanup.undo(db(), str(body.get("batch") or "")))
            elif path == "/api/organised/undated":
                ids = body.get("ids")
                if not isinstance(ids, list):
                    raise ValueError("ids must be a list")
                n = undated.edit(db(), body.get("op"), ids, day=body.get("day"))
                stats, _, _ = group.run(db())                 # ~3 s: the files join (or leave) their events
                self.send_json({"changed": n, "events": stats["events"]})
            elif path == "/api/organised/edit":
                self.send_json(organised_edit(db(), body))
            elif path == "/api/reveal":
                try:
                    res = reveal_folder(body["folder"]) if "folder" in body else reveal(db(), body.get("id"))
                except (OSError, subprocess.SubprocessError) as e:
                    return self.send_json({"error": f"no {opener.file_manager()} window can be opened here "
                                                    f"({getattr(e, 'strerror', None) or e})"}, 409)
                if res is None:
                    self.send_json({"error": "not found"}, 404)
                elif res is False:
                    self.send_json({"error": "file missing on disk"}, 404)
                else:
                    self.send_json({"ok": True})
            elif path in ("/api/rate", "/api/rotate") and (
                    any(self._secret(i) for i in body["ids"] if isinstance(i, int) and not isinstance(i, bool))
                    if isinstance(body.get("ids"), list) else self._secret(body.get("id"))):
                self.send_json({"error": "not found"}, 404)
            elif path in ("/api/date/fix", "/api/date/undo"):      # P3.1, journaled in date_fix_log
                try:
                    self.send_json(datefix.fix(db(), body.get("ids"), date=body.get("date"), shift=body.get("shift"))
                                   if path == "/api/date/fix" else datefix.undo(db(), body.get("batch")))
                except datefix.DateFixError as e:
                    self.send_json({"error": str(e)}, 400)
            elif path == "/api/rate" and "ids" in body:
                self.send_json(rate_many(db(), body["ids"], favourite=body.get("favourite"), rating=body.get("rating")))
            elif path == "/api/rotate" and "ids" in body:
                self.send_json(rotate_many(db(), body["ids"], delta=body.get("delta", 90), angle=body.get("angle")))
            elif path == "/api/rate":
                res = rate(db(), body.get("id"), favourite=body.get("favourite"), rating=body.get("rating"))
                if res is None:
                    self.send_json({"error": "not found"}, 404)
                else:
                    self.send_json(res)
            elif path == "/api/rotate":
                res = rotate(db(), body.get("id"), delta=body.get("delta", 90), angle=body.get("angle"))
                if res is None:
                    self.send_json({"error": "not found"}, 404)
                else:
                    self.send_json(res)
            elif path == "/api/export" or path == "/api/export/estimate":
                max_px = body.get("max_px", 1600)
                quality = body.get("quality", 85)
                if isinstance(max_px, bool) or not isinstance(max_px, int) or not (200 <= max_px <= 8000):
                    raise ValueError("max_px must be 200..8000")
                if isinstance(quality, bool) or not isinstance(quality, int) or not (40 <= quality <= 98):
                    raise ValueError("quality must be 40..98")
                kind = body.get("kind", "resized")
                if kind not in export.KINDS:
                    raise ValueError("bad export kind")
                videos = body.get("videos") is True
                pers = body.get("personal") is True and self._personal_ok()   # only the Personal view asks
                if path == "/api/export/estimate":
                    return self.send_json(export.estimate(db(), body.get("ids") or [], kind, max_px, videos, volume=VOLUME,
                                                          personal=pers))
                mode = body.get("mode", "zip")
                if mode == "folder":
                    self.send_json(export.export_to_folder(
                        db(), body.get("ids") or [], body.get("folder"), max_px=max_px, quality=quality, volume=VOLUME,
                        kind=kind, videos=videos, personal=pers))
                elif mode == "zip":
                    zpath, info = export.export_to_zip(
                        db(), body.get("ids") or [], max_px=max_px, quality=quality, volume=VOLUME, kind=kind, videos=videos,
                        personal=pers)
                    tok = uuid.uuid4().hex
                    with _export_lock:
                        _prune_exports()
                        _exports[tok] = (zpath, time.time())
                    self.send_json({"ok": True, **info, "download": f"/api/export/{tok}"})
                else:
                    raise ValueError("bad export mode")
            elif path == "/api/albums/create":
                self.send_json(albums.create_album(db(), body.get("name"), body.get("ids")))
            elif path == "/api/albums/cover":
                self.send_json(albums.set_cover(db(), body.get("id"), body.get("media")))
            elif path == "/api/albums/sort":
                self.send_json(albums.set_sort(db(), body.get("id"), body.get("sort")))
            elif path == "/api/albums/order":
                self.send_json(albums.reorder(db(), body.get("id"), body.get("ids")))
            elif path == "/api/albums/rename":
                self.send_json(albums.rename_album(db(), body.get("id"), body.get("name")))
            elif path == "/api/albums/add":
                self.send_json(albums.add_items(db(), body.get("id"), body.get("ids")))
            elif path == "/api/albums/remove" and library_albums_id(str(body.get("id", ""))):
                self.send_err(400, "this album follows a rule (videos, screenshots, a season…): nothing to remove")
            elif path == "/api/albums/remove" and str(body.get("id", "")).startswith("place-"):
                self.send_err(400, "a place album follows where photos were taken: nothing to remove")
            elif path == "/api/albums/remove" and str(body.get("id", "")).startswith("occ-"):
                if getattr(self, "_phone_role", None) == phone.GUEST:   # "Not this" is a Review decision: admin only
                    return self.send_err(403, "only an admin can take folders out of Smart Albums")
                from . import occasion_score                    # "Not this" for the folders those photos are in
                self.send_json(occasion_score.album_remove(db(), body["id"], body.get("ids")))
            elif path == "/api/albums/remove" and str(body.get("id", "")).startswith("best-"):
                from . import best_album                        # those photos only, and they stay out
                self.send_json(best_album.remove(db(), body["id"], body.get("ids")))
            elif path == "/api/albums/restore" and str(body.get("id", "")).startswith("best-"):
                from . import best_album
                self.send_json(best_album.restore(db(), body.get("undo")))
            elif path == "/api/albums/remove" and people_albums_id(body.get("id")):
                from . import people_albums                     # that album only
                self.send_json(people_albums.remove(db(), body["id"], body.get("ids")))
            elif path == "/api/albums/restore" and people_albums_id(body.get("id")):
                from . import people_albums
                self.send_json(people_albums.restore(db(), body["id"], body.get("undo")))
            elif path == "/api/albums/restore" and getattr(self, "_phone_role", None) == phone.GUEST:
                return self.send_err(403, "only an admin can put folders back in Smart Albums")
            elif path == "/api/albums/restore":
                from . import occasion_score
                self.send_json(occasion_score.album_restore(db(), body.get("undo") or body.get("keys") or []))
            elif path == "/api/albums/remove":
                self.send_json(albums.remove_items(db(), body.get("id"), body.get("ids")))
            elif path == "/api/albums/delete":
                self.send_json(albums.delete_album(db(), body.get("id")))
            elif path == "/api/people/name":
                self.send_json(people.name_faces(db(), body.get("faces"), name=body.get("name"),
                                                 person_id=body.get("person")))
            elif path == "/api/people/reject":
                self.send_json(people.reject_faces(db(), body.get("faces")))
            elif path == "/api/people/restore":
                self.send_json(people.restore_faces(db(), body.get("undo")))
            elif path == "/api/people/preferences" and self.SESSION == "local":
                self._nostore = True
                self.send_json(people.set_preferences(db(), body.get("id"), body.get("changes")))
            elif path == "/api/people/rename":
                self.send_json(people.rename(db(), body.get("id"), body.get("name")))
            elif path == "/api/people/hide":
                self.send_json(people.hide(db(), body.get("id"), body.get("hidden", True) is not False))
            elif path == "/api/people/merge":
                self.send_json(people.merge(db(), body.get("from"), body.get("into")))
            elif path == "/api/people/group":
                self.send_json(people.save_groups(db()))
            elif path == "/api/rescan":
                self.send_json(start_rescan(wait_for_lock=False))
            else:
                self.send_err(404)
        except RescanBusyError as e:
            self.send_json({"error": str(e)}, 409)
        except LookupError as e:
            self.send_json({"error": str(e)}, 404)
        except organize.NeedsConfirm as e:
            self.send_json({"error": str(e), "confirm": e.folders}, 409)
        except (organize.MoveError, export.ExportError, proposals.ProposalError, approve.ApproveError, ValueError) as e:
            self.send_json({"error": str(e)}, 400)
        except (subprocess.SubprocessError, OSError, RuntimeError) as e:
            self.send_json({"error": str(e)}, 500)


# ---------- Connect Phone ----------
# What a phone may GET: the page, its assets, and read-only browsing. Everything else is a 403.
def library_albums_id(album_id):
    """lib-videos, season-monsoon, night… (library_albums.py)."""
    return bool(re.fullmatch(r"lib-[a-z]+|season-[a-z]+|night", album_id or ""))


def people_albums_id(album_id):
    """An id of photolib/people_albums.py ("family", "grow-3"), without importing it (and numpy) for every request."""
    s = str(album_id or "")
    return s in ("family", "portraits", "gems") or bool(re.fullmatch(r"grow-\d+|pair-\d+-\d+", s))


# What each phone role may do. Anything not listed is a 403. GETs are read only.
# People, search and face crops were added for the mobile UI's tabs.
PHONE_GET = re.compile(r"^/(|index\.html|web/[^/.][^/]*|api/(state|upload/progress|timeline|places|places/items|recent|folders|memories|albums|people|search)"
                       r"|api/(item|albums|people)/\d+|api/albums/(best-\d{4}|occ-[a-z_]+|place-[a-z0-9-]+|lib-[a-z]+|season-[a-z]+|night|family|portraits|gems|grow-\d+|pair-\d+-\d+)|face/\d+\.webp|(thumb|prev)/[0-9a-f]{64}(\.webp)?|original/\d+|video/\d+\.mp4|share/\d+\.jpg)$")
PHONE_GET_ADMIN = re.compile(r"^/api/(trash|hidden|personal|personal/status|unreadable|similar|similar/\d+|organised|organised/(items|empty|undated|similar|dupes|approvals|tags))$")
# Database only (ratings, rotation overrides, virtual albums): no file changes.
# /api/albums/restore: a Guest may Undo their own remove from Best of and the people albums; putting back an
# occasion album's folders is refused in the handler (taking them out is admin only too).
PHONE_POST_GUEST = frozenset({"/api/rate", "/api/rotate", "/api/albums/create", "/api/albums/rename", "/api/albums/add",
                              "/api/albums/remove", "/api/albums/restore", "/api/albums/delete"})
# Couch organizing: every one of these is journaled and can be undone (move_log, trash batches, approvals).
PHONE_POST_ADMIN = PHONE_POST_GUEST | frozenset({
    "/api/move", "/api/move/preview", "/api/undo", "/api/folders/remove-empty", "/api/folders/delete", "/api/mkdir",
    "/api/folders/move", "/api/folders/move/preview", "/api/trash", "/api/restore",
    "/api/hide", "/api/unhide", "/api/date/fix", "/api/date/undo",
    "/api/personal/setup", "/api/personal/unlock", "/api/personal/lock", "/api/personal/password",
    "/api/organised/approve", "/api/organised/unapprove", "/api/organised/edit", "/api/organised/undated",
    "/api/similar/keep", "/api/organised/dupes/trash", "/api/organised/empty/remove", "/api/organised/empty/undo",
    "/api/people/name", "/api/people/reject", "/api/people/restore", "/api/people/rename", "/api/people/merge", "/api/people/group", "/api/people/hide"})
# Never from a phone, whatever the role: /api/shutdown, /api/shutdown/status, /api/client (+ /bye), /api/rescan,
# /api/reveal, /api/export, /api/phone/*.
PHONE_PAGE = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
              "<title>Photos</title><body style='font:17px -apple-system,system-ui,sans-serif;padding:32px;"
              "background:#111;color:#eee'><h2>Photos</h2><p>{}</p>")


def _in_inbox(p):
    if not isinstance(p, str) or not (p == upload.INBOX or p.startswith(upload.INBOX + "/")):
        return False
    try:
        safe_rel(p, allow_dot=False)
    except ValueError:
        return False
    return True


class PhoneHandler(Handler):
    """The phone listener: every request needs a session from a QR code, then passes its role's allowlist. Guest: browse, ratings / rotation / albums, uploads and new folders only inside Inbox/.
    Admin: also moves, Trash, restore and review, and only from a private address. Shutdown, rescan, Finder,
    export and Connect stay on 127.0.0.1."""
    SESSION = "phone"

    def _hosts(self):
        h = PHONE.host() if PHONE else None
        return {h} if h else set()

    def _sid(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == phone.COOKIE:
                return v
        return None

    def _personal_owner(self):
        sid = self._sid()
        return sid if sid and self._role() == phone.ADMIN else None   # ends with the phone session

    def _role(self):
        role = PHONE.role(self._sid())
        if role == phone.ADMIN and not phone.is_private(self.client_address[0]):
            return None                                 # an Admin session never works from a public address
        return role

    def _deny(self, page=None, body_read=False):
        if body_read:
            self.close_connection = True
        else:
            self._discard_body()                        # a refused POST's body, still in the socket
        if page is None:
            return self.send_err(403, "forbidden")
        body = PHONE_PAGE.format(page).encode()
        self.send_response(403)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _expired(self):
        """No session (idle timeout, Disconnect on the Mac, or a new code scanned elsewhere): a 401 the phone page
        knows, so it shows one "scan the code again" screen instead of failing request by request (P1.6)."""
        self._discard_body()
        body = json.dumps({"error": "session expired", "session": "expired"}).encode()
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Photolib-Session", "expired")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        PHONE.touch()
        u = urlparse(self.path)
        if self.headers.get("Host") not in self._hosts():
            return self._deny()
        q = parse_qs(u.query)
        if u.path == "/" and "t" in q:
            sid = PHONE.trade(q["t"][0], self.client_address[0])
            if not sid:
                return self._deny("This code has expired or was already used. On the Mac, press Connect Phone "
                                  "and scan the new code.")
            # Not a 303: Android Chrome treats a scan from the camera as coming from another site and then won't send
            # a SameSite=Strict cookie on the redirect. A page that moves itself is a same-site navigation, so it does.
            body = (PHONE_PAGE.format("Connecting…") + "<meta http-equiv=refresh content='0;url=/'>"
                    "<script>location.replace('/')</script>").encode()
            self.send_response(200)
            self.send_header("Set-Cookie", f"{phone.COOKIE}={sid}; HttpOnly; SameSite=Strict; Path=/")
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")       # the token stays out of later requests
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        role = self._role()
        if not role:
            if u.path in ("/", "/index.html"):
                return self._deny("Not connected. On the Mac, press Connect Phone and scan the code.")
            return self._expired()
        if not (PHONE_GET.match(u.path) or (role == phone.ADMIN and PHONE_GET_ADMIN.match(u.path))):
            return self._deny()
        if u.path in ("/", "/index.html"):                  # the phone gets the mobile shell
            return self.send_page("mobile.html")
        return super().do_GET()

    def do_POST(self):
        PHONE.touch()
        u = urlparse(self.path)
        if not self._same_site():
            return self._deny()
        role = self._role()
        if not role:
            return self._expired()
        if u.path in ("/api/upload", "/api/upload/status"):
            dest = parse_qs(u.query).get("dest", [upload.INBOX])[0]
            if not (role == phone.ADMIN or _in_inbox(dest)):
                return self._deny()
            return self._upload() if u.path == "/api/upload" else self._upload_status()
        if u.path == "/api/mkdir" and role == phone.GUEST:
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._deny()
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if 0 <= n <= 1 << 16 else None
            except (ValueError, json.JSONDecodeError):
                body = None
            if not isinstance(body, dict) or not _in_inbox(body.get("parent")):
                return self._deny(body_read=True)
            try:
                return self.send_json({"path": organize.make_folder(body["parent"], body.get("name"))})
            except organize.MoveError as e:
                return self.send_json({"error": str(e)}, 400)
        if u.path in (PHONE_POST_ADMIN if role == phone.ADMIN else PHONE_POST_GUEST):
            self._phone_role = role                         # handlers that differ by role (occasion albums) read it
            return super().do_POST()                        # same handlers as the Mac, same journal
        return self._deny()


_server = None
_stopping = threading.Event()
_rescan_lock = threading.Lock()
_rescan_state = {
    "running": False, "phase": "idle", "added": 0, "missing": 0,
    "done": 0, "errors": 0, "error": None, "last_at": None, "runs": 0,
    "phase_done": 0, "phase_total": 0,
}
_rescan_thread = None


class RescanBusyError(Exception):
    pass


def rescan_status():
    with _rescan_lock:
        return dict(_rescan_state)


def _acquire_organize_lock(timeout=0.1):
    while not _stopping.is_set():
        if organize._lock.acquire(timeout=timeout):
            return True
    return False


def _wait_for_importer():
    """Rescan's derive and the upload Importer would render the same thumb_ok=0 rows: let the Importer finish."""
    while IMPORTER and IMPORTER.busy() and not _stopping.is_set():
        time.sleep(0.5)


def _rescan_worker():
    """Run incremental ingest, Live pairing, and derive in a background thread, yielding between batches."""
    con = None
    try:
        con = connect()
        if not _acquire_organize_lock():
            return
        try:
            if _stopping.is_set():
                return
            with _rescan_lock:
                _rescan_state["phase"] = "ingest"
            ing = scan.ingest(con, organize.LIB, workers=1, stop=_stopping.is_set) or {}
            if _stopping.is_set():
                return
            scan.pair_live(con)
            with _rescan_lock:
                _rescan_state["added"] = ing.get("added", 0)
                _rescan_state["missing"] = ing.get("missing", 0)
                _rescan_state["phase"] = "derive"
        finally:
            organize._lock.release()
        todo = con.execute("SELECT count(DISTINCT content_hash) FROM media WHERE content_hash IS NOT NULL "
                           "AND error IS NULL AND (thumb_ok = 0 OR prev_ok = 0)").fetchone()[0]
        with _rescan_lock:
            _rescan_state.update(phase_done=0, phase_total=todo)
        _wait_for_importer()
        if not _acquire_organize_lock():
            return
        try:
            drv = scan.derive(con, limit=8, workers=1, stop=_stopping.is_set) or {}
            with _rescan_lock:
                _rescan_state["done"] += drv.get("done", 0)
                _rescan_state["errors"] += drv.get("errors", 0)
                _rescan_state["phase_done"] = min(_rescan_state["done"] + _rescan_state["errors"],
                                                  max(_rescan_state["phase_total"], 1))
            more = drv.get("total", 0) == 8
        finally:
            organize._lock.release()

        while more and not _stopping.is_set():
            time.sleep(0.01)
            _wait_for_importer()
            if not _acquire_organize_lock():
                return
            try:
                if _stopping.is_set():
                    return
                drv = scan.derive(con, limit=8, workers=1, stop=_stopping.is_set) or {}
                with _rescan_lock:
                    _rescan_state["done"] += drv.get("done", 0)
                    _rescan_state["errors"] += drv.get("errors", 0)
                _rescan_state["phase_done"] = min(_rescan_state["done"] + _rescan_state["errors"],
                                                  max(_rescan_state["phase_total"], 1))
                more = drv.get("total", 0) == 8
            finally:
                organize._lock.release()

        _wait_for_importer()
        if not _stopping.is_set():
            _rescan_index(con)
        if _stopping.is_set():
            return
        with _rescan_lock:
            _rescan_state["runs"] += 1
            _rescan_state["last_at"] = int(time.time())
        if config.AUTO and IMPORTER and not _stopping.is_set():    # files copied into Inbox: organise them (photolib.auto)
            for (mid,) in con.execute("SELECT id FROM media WHERE rel_path LIKE ? AND error IS NULL",
                                      (upload.INBOX + "/%",)):
                if not IMPORTER.handling(mid):
                    IMPORTER.add(mid)
    except Exception as e:
        with _rescan_lock:
            _rescan_state["error"] = str(e)
    finally:
        if con is not None:
            con.close()
        with _rescan_lock:
            _rescan_state["running"] = False
            _rescan_state["phase"] = "idle"


def _rescan_index(con):
    """Finish search and face indexing a cancelled upload, a crash or a restart left behind (only stages whose
    models are installed; a stage with nothing to do loads no model)."""
    from . import auto
    if not (config.AUTO or auto.index_stages()):
        return

    def step(stage, done, total, detail=None):
        with _rescan_lock:
            _rescan_state.update(phase=stage, phase_done=done, phase_total=total)
    with _rescan_lock:
        _rescan_state.update(phase="index", phase_done=0, phase_total=0)
    try:
        auto._index(con, None, step=step, stop=_stopping.is_set)
    except Exception as e:                               # indexing is a bonus: the rescan itself succeeded
        with _rescan_lock:
            _rescan_state["error"] = f"indexing: {e}"


def start_rescan(wait_for_lock=False):
    """Trigger an incremental background rescan unless one is already running or organize._lock is held."""
    global _rescan_thread
    with _rescan_lock:
        if _rescan_state["running"]:
            return {"ok": True, "started": False, "rescan": dict(_rescan_state)}
        if not wait_for_lock and organize._lock.locked():
            raise RescanBusyError("busy with move, approve, or trash")
        _rescan_state.update({
            "running": True, "phase": "waiting" if wait_for_lock else "scan",
            "added": 0, "missing": 0, "done": 0, "errors": 0, "error": None, "phase_done": 0, "phase_total": 0,
        })
        _rescan_thread = threading.Thread(target=_rescan_worker, name="photolib-rescan", daemon=True)
        _rescan_thread.start()
        return {"ok": True, "started": True, "rescan": dict(_rescan_state)}


# ---------- Quit / shutdown ----------
# stop() runs in its own thread (Quit, Ctrl-C, SIGTERM/SIGHUP, the last browser tab closing) while the listener keeps
# answering GET /api/shutdown/status, so the page can show each step live and say "safe to close" only once every
# step has finished. Every step is fenced: one that fails or hangs is recorded as a warning, never skips the rest.

GRACE_S = 10.0              # graceful teardown: background threads get this long in total before escalation
FORCE_S = 2.0               # after "Force stop now" / a second Ctrl-C
SNAPSHOT_S = 30.0           # the snapshot's own budget (a large library takes a few seconds)
READY_WAIT_S = 1.0          # once done: how long to wait for a watching page to see ready_to_close
STUCK_EXIT_S = 15.0         # watchdog slack past the step budgets (they can add up to ~47 s) before os._exit

_shutdown_lock = threading.Lock()
_shutdown = {}
_force = threading.Event()
_stop_done = threading.Event()
_ready_seen = threading.Event()       # a page has received ready_to_close = True
_status_watched = threading.Event()   # a page is polling /api/shutdown/status
_stop_thread = None
_stop_t0 = 0.0
_force_at = None


def _reset_shutdown():
    global _stop_thread, _stop_t0, _force_at
    with _shutdown_lock:
        _shutdown.clear()
        _shutdown.update(stopping=False, stage="idle", step="", detail=None, warnings=[], done=[],
                         phone_was_on=False, ready_to_close=False, forced=False, reason=None, elapsed=0.0)
        _stop_thread, _stop_t0, _force_at = None, 0.0, None
    for e in (_stopping, _force, _stop_done, _ready_seen, _status_watched):
        e.clear()


def _say(msg):
    """Print to the terminal; a closed terminal window (SIGHUP) must not break the shutdown."""
    try:
        print(f"photolib: {msg}", flush=True)
    except (OSError, ValueError):
        pass


def shutdown_status():
    with _shutdown_lock:
        st = {**_shutdown, "warnings": list(_shutdown["warnings"]), "done": list(_shutdown["done"]), "ok": True}
        if _stop_t0:
            st["elapsed"] = round(time.time() - _stop_t0, 1)
        return st


def _set_step(step, detail=None, say=True):
    with _shutdown_lock:
        changed = _shutdown["step"] != step
        _shutdown.update(step=step, detail=detail)
    if say and changed:
        _say(step[:1].lower() + step[1:])


def _set_detail(detail):
    with _shutdown_lock:
        _shutdown["detail"] = detail


def _warn(msg):
    with _shutdown_lock:
        _shutdown["warnings"].append(msg)
    _say(f"WARNING: {msg}")


def _did(msg):
    with _shutdown_lock:
        _shutdown["done"].append(msg)


def _deadline():
    """When waiting on background work must end: GRACE_S after stop() began, or FORCE_S after a force."""
    d = _stop_t0 + GRACE_S
    return min(d, _force_at + FORCE_S) if _force_at is not None else d


def _left():
    return _deadline() - time.time()


def _budget(seconds, floor=0.5):
    """A countdown for one bounded step: `seconds` from now, cut to FORCE_S after a force (but at least `floor`
    from the step's start, so a forced step still gets one short try)."""
    start = time.time()
    end = start + seconds

    def left():
        e = end
        if _force_at is not None:
            e = min(e, max(_force_at + FORCE_S, start + floor))
        return e - time.time()
    return left


def _guard(label, fn, *a, **kw):
    """One teardown step: an exception becomes a warning (terminal + page), never an aborted shutdown."""
    try:
        return fn(*a, **kw)
    except Exception as e:
        _warn(f"{label}: {type(e).__name__}: {e}")
        return None


def _bounded(label, fn, budget):
    """Run fn in a helper thread while budget() (a _budget countdown) is above 0; re-read as it waits, so a force
    shortens it.
    (finished, result). A step that overruns is left behind and recorded as a warning."""
    box = {}

    def run():
        try:
            box["r"] = fn()
        except Exception as e:
            box["e"] = e
    t = threading.Thread(target=run, daemon=True, name=f"photolib-stop-{label}")
    t.start()
    while t.is_alive() and budget() > 0:
        t.join(min(0.1, max(0.01, budget())))
    if t.is_alive():
        _warn(f"{label} didn't finish in time and was left behind")
        return False, None
    if "e" in box:
        _warn(f"{label}: {type(box['e']).__name__}: {box['e']}")
        return False, None
    return True, box.get("r")


def _join(t, detail=None):
    """Wait for a background thread until the shared deadline, updating the step detail as it goes."""
    while t is not None and t.is_alive() and t is not threading.current_thread() and _left() > 0:
        if detail:
            _guard("progress", lambda: _set_detail(detail()))
        t.join(min(0.25, max(0.01, _left())))
    return t is None or not t.is_alive() or t is threading.current_thread()


def _rescan_detail():
    rs = rescan_status()
    if rs["phase_total"]:
        return f"{rs['phase_done']}/{rs['phase_total']}"
    return rs["phase"] if rs["phase"] not in ("idle", "scan") else None


def _importer_detail():
    st = IMPORTER.state if IMPORTER else {}
    if st.get("stage_total"):
        return f"{st.get('stage_done', 0)}/{st['stage_total']}"
    return st.get("stage_detail") or None


def _backup_detail():
    j = mirror.progress_state()
    return f"{j['done']}/{j['total']}" if j.get("total") else (j.get("step") or None)


def request_shutdown(force=False, reason=None):
    """Start stop() in its own thread (idempotent) and return the live status. force: escalate now (also when
    a stop is already running): short waits, workers SIGKILLed, a stuck step left behind."""
    global _stop_thread, _force_at
    start = False
    with _shutdown_lock:
        if _stop_thread is None and not _stopping.is_set():
            _shutdown.update(stopping=True, stage="stopping", step="Stopping Photos…", reason=reason)
            _stop_thread = threading.Thread(target=stop, name="photolib-stop", daemon=True)
            start = True
        if force and not _force.is_set():
            _force_at = time.time()
            _shutdown["forced"] = True
            _force.set()
    if force:
        _say("force stop requested")
    if start:
        _stop_thread.start()
        threading.Thread(target=_watchdog, name="photolib-stop-watchdog", daemon=True).start()
    elif force:
        threading.Thread(target=_guard, args=("stopping workers", scan.kill_workers, True), daemon=True).start()
    return shutdown_status()


def _on_signal(signum, frame=None):
    """Ctrl-C / SIGTERM / closing the terminal window: stop gracefully; a second one forces; a third exits now."""
    if not _stopping.is_set() and _stop_thread is None:
        request_shutdown(reason="signal")
    elif not _force.is_set():
        _say("stopping now (press Ctrl-C again to quit immediately)")
        request_shutdown(force=True)
    else:
        _force_exit()


_console_handler = None                 # Windows: kept here so the ctypes callback is never garbage-collected
CONSOLE_CLOSE_WAIT_S = 4.5              # Windows ends the process ~5 s after a console close event


def _install_signals():
    """SIGINT/SIGTERM everywhere; SIGHUP (terminal window closed) where it exists. Windows has no SIGHUP: Ctrl-Break
    is SIGBREAK, and closing the console window, logging off or shutting down arrive as console control events."""
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, _on_signal)
    if sys.platform == "win32":
        _install_console_handler()


def _install_console_handler():
    global _console_handler
    import ctypes
    from ctypes import wintypes
    CLOSE_EVENTS = (2, 5, 6)            # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    def handler(event):
        if event not in CLOSE_EVENTS:
            return False                # Ctrl-C / Ctrl-Break: Python's own handler turns them into signals
        try:
            if not _stopping.is_set():
                request_shutdown(reason="signal")
            _stop_done.wait(CONSOLE_CLOSE_WAIT_S)       # the snapshot gets written before Windows ends the process
        except Exception:
            pass
        return True

    _console_handler = handler
    try:
        ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True)
    except Exception as e:
        _say(f"console close handler not installed: {e}")


def _force_exit(code=130):
    _say("stopping now")
    try:
        scan.kill_workers(force=True)
    except Exception:
        pass
    finally:
        os._exit(code)


def _watchdog():
    """If a teardown step hangs past every deadline (stuck C call, wedged lock), end the process anyway."""
    while not _stop_done.wait(0.1):
        hard = _stop_t0 + GRACE_S + SNAPSHOT_S + STUCK_EXIT_S if _stop_t0 else time.time() + 1
        if _force_at is not None:
            hard = min(hard, _force_at + FORCE_S + STUCK_EXIT_S / 2)
        if time.time() > hard:
            break
    else:
        return
    _warn("shutdown was stuck; the process was ended without finishing every step")
    _guard("stopping workers", scan.kill_workers, True)
    _finish_and_close(code=1)


def _finish_and_close(code=None):
    """Tell the page it's done, give it a moment to hear that, then stop the listener (and exit if `code`)."""
    with _shutdown_lock:
        _shutdown.update(stage="done", ready_to_close=True, stopping=False, detail=None,
                         step="Photos has stopped — safe to close this browser tab.")
        _shutdown["elapsed"] = round(time.time() - _stop_t0, 1) if _stop_t0 else 0.0
    _stop_done.set()
    _ready_seen.wait(READY_WAIT_S if _status_watched.is_set() else 0.4)
    srv = _server
    if code is not None:
        if srv is not None:
            try:
                srv.server_close()
            except Exception:
                pass
        _say("stopped")
        os._exit(code)
    if srv is not None:
        threading.Thread(target=srv.shutdown, daemon=True, name="photolib-server-stop").start()


def stop(*sig):
    """Stop background work, disconnect the phone, end a running backup, snapshot the database, then close the
    listener. Runs once; normally in the thread request_shutdown() starts. Called as a signal handler (old
    callers), it hands over to _on_signal instead."""
    global _stop_t0
    if sig:
        return _on_signal(*sig)
    with _shutdown_lock:
        if _stopping.is_set():
            return
        _stopping.set()                                  # every loop that checks it winds down from here
        _stop_t0 = time.time()
        _shutdown.update(stopping=True, stage="stopping")
    _say("stopping…")
    writers = []                                         # threads that might still be writing SQLite

    # 1. Ask everything to stop at once, so the waits below overlap.
    _set_step("Stopping background work…")
    _guard("stopping workers", scan.kill_workers, _force.is_set())   # a running pool: its children go now
    if IMPORTER:
        _guard("stopping imports", IMPORTER.stop)
    backup_running = bool(_guard("backup status", lambda: mirror.progress_state()["running"]))
    if backup_running:
        _guard("cancelling backup", mirror.cancel)

    # 2. Wait for the rescan, then the importer, within the shared deadline; escalate if they don't stop.
    for name, t, detail in (("rescan", _rescan_thread, _rescan_detail),
                            ("import", IMPORTER.thread if IMPORTER else None, _importer_detail)):
        if t is None or not t.is_alive():
            continue
        _set_step(f"Stopping {name}…", _guard("progress", detail))
        if not _join(t, detail):
            _warn(f"{name} didn't stop within {GRACE_S if not _force.is_set() else FORCE_S:g} s; "
                  "stopping its worker processes")
            _guard("stopping workers", scan.kill_workers, True)
            if t.is_alive():
                t.join(0.5)
        if t.is_alive():
            writers.append(name)
        else:
            _did(f"{name.capitalize()} stopped")

    # 3. A running backup: cancelled between file chunks, its thread joined.
    if backup_running or _guard("backup status", lambda: mirror._thread is not None and mirror._thread.is_alive()):
        _set_step("Stopping active backup…", _guard("progress", _backup_detail))
        ok, stopped = _bounded("stopping the backup",
                               lambda: mirror.shutdown(timeout=max(0.1, min(5.0, _left()))),
                               _budget(max(0.1, min(5.0, _left())) + 1.5))
        if ok and stopped:
            _did("Backup stopped")
        else:
            if ok:
                _warn("the backup didn't stop in time")
            writers.append("backup")

    # 4. The phone: its listener closed, its connections and sessions ended.
    if PHONE and PHONE.on:
        with _shutdown_lock:
            _shutdown["phone_was_on"] = True
        _set_step("Disconnecting phone…")
        ok, clean = _bounded("disconnecting the phone", PHONE.disconnect, _budget(phone.STOP_TIMEOUT_S + 1.0))
        if ok:
            _did("Phone disconnected")
            if not clean:
                _warn("the phone listener was slow to stop; its port was freed anyway")

    # 5. Temporary export ZIPs.
    _set_step("Cleaning up exports…", say=False)
    _guard("cleaning up exports", _cleanup_exports)

    # 6. The snapshot, only once nothing else writes the database. A move / trash / approve still running in a
    #    request finishes first (it holds organize._lock); holding the lock also keeps a new one from starting.
    held = False
    if not writers:
        if organize._lock.locked():
            _set_step("Waiting for a move or trash to finish…")
        held = bool(_guard("waiting for a move or trash", organize._lock.acquire, timeout=max(0.5, _left())))
        if not held:
            writers.append("a move or trash")
    if not _db.online():
        _did("No library drive connected: no database snapshot needed")
    elif writers:
        _warn(f"database snapshot skipped: {', '.join(writers)} was still running. The database itself is safe; "
              "the previous snapshot was kept")
    elif _force.is_set() and _left() <= 0:
        _warn("database snapshot skipped (force stop). The database itself is safe; the previous snapshot was kept")
    else:
        _set_step("Saving database snapshot…")
        ok, _ = _bounded("the database snapshot", snapshot, _budget(SNAPSHOT_S))
        if ok:
            _say("snapshot written to snapshots/library.db")
            _did("Database snapshot saved")
    if held:
        _guard("releasing the organize lock", organize._lock.release)

    # 7. Our pid file (only our own: a second server on another port must not remove the main one's record).
    def unlink_pid():
        try:
            if PIDFILE.read_text().split()[0] == str(os.getpid()):
                winfs.unlink(PIDFILE)
        except (OSError, IndexError):
            pass
    _guard("removing the pid file", unlink_pid)

    if _force.is_set():
        _guard("stopping workers", scan.kill_workers, True)
    _say("done" + (f", with {len(_shutdown['warnings'])} warning(s)" if _shutdown["warnings"] else ""))
    _finish_and_close()


# ---------- desktop tabs: closing the last one quits ----------

class Presence:
    """Which desktop tabs have the page open: each holds an EventSource on GET /api/client. When the last one goes
    (its pagehide beacon, or its stream closing: a closed tab, a crashed or force-quit browser), a short grace
    period starts; a tab coming back in time (a reload) cancels it, else on_empty() runs (server: Quit).
    Only armed once a tab has connected, and only when enabled (main(), unless --no-auto-quit): tests and runs
    without a browser are never affected."""

    def __init__(self, grace=5.0, on_empty=None, enabled=False):
        self.grace, self.on_empty, self.enabled = grace, on_empty, enabled
        self.armed = False
        self._tabs = {}                                  # tab id -> open streams
        self._lock = threading.Lock()
        self._deadline = None
        self._gen = 0

    def open(self, tab):
        with self._lock:
            self._tabs[tab] = self._tabs.get(tab, 0) + 1
            self.armed = True
            self._deadline = None
            self._gen += 1

    def close(self, tab):
        with self._lock:
            if tab in self._tabs:
                self._tabs[tab] -= 1
                if self._tabs[tab] <= 0:
                    del self._tabs[tab]
            self._maybe_count_down()

    def bye(self, tab):
        """pagehide: this tab is going (closing, reloading, navigating away). Its stream may close a bit later."""
        with self._lock:
            self._tabs.pop(tab, None)
            self._maybe_count_down()

    def nudge(self):
        """A page is loading (GET /): a reload's tab is on its way, so give it the full grace period."""
        with self._lock:
            if self._deadline is not None:
                self._deadline = time.time() + self.grace

    def _maybe_count_down(self):
        if self._tabs or not self.armed or self._deadline is not None:
            return
        self._deadline = time.time() + self.grace
        self._gen += 1
        threading.Thread(target=self._count_down, args=(self._gen,), daemon=True, name="photolib-tabs").start()

    def _count_down(self, gen):
        while True:
            with self._lock:
                if gen != self._gen or self._tabs or self._deadline is None:
                    return                               # a tab came back
                left = self._deadline - time.time()
                if left <= 0:
                    self._deadline = None
                    fire = self.enabled and self.on_empty
                    break
            time.sleep(min(0.1, left))
        if fire:
            self.on_empty()

    def state(self):
        with self._lock:
            return {"tabs": len(self._tabs), "armed": self.armed, "enabled": self.enabled,
                    "closing_in": None if self._deadline is None else max(0.0, round(self._deadline - time.time(), 1))}


def _tabs_gone():
    _say("every Photos browser tab was closed: quitting")
    request_shutdown(reason="browser closed")


PRESENCE = Presence(on_empty=_tabs_gone)
_reset_shutdown()


def _stuck_threads():
    """Threads that would make interpreter exit hang: non-daemon ones, and process-pool managers (joined at exit)."""
    try:
        from concurrent.futures import process as _cfp
        mgr = getattr(_cfp, "_ExecutorManagerThread", ())
    except Exception:
        mgr = ()
    me = threading.current_thread()
    return [t for t in threading.enumerate()
            if t is not me and t.is_alive() and (not t.daemon or (mgr and isinstance(t, mgr)))]


# ---------- the library drive: missing at start, or pulled out while running ----------
# The code may run from the Mac while the library lives on an external drive. Without the drive the server still
# starts ("waiting": a Storage not found page, nothing on the drive touched, no snapshot) and opens the library by
# itself once the drive is back. Pulled out while running: background work stops and the process restarts into
# the same waiting mode. Every change of drive state is a fresh process (os.execve, same terminal, same port), so
# no connection, setting or path from the old drive is ever reused.
STORAGE_POLL_S = 1.0
STORAGE_MISSES = 3                  # consecutive failed checks before the drive counts as gone: no restart on a blip
_storage = {"state": "online", "since": time.time()}


def platform_info():
    """For the pages' wording: {os, file_manager, can_reveal}."""
    return {"os": sys.platform if sys.platform in ("darwin", "win32") else "linux",
            "file_manager": opener.file_manager(), "can_reveal": opener.available()}


_drive_name_cache = []


def _drive_name():
    """The library drive's name (volume label). Not VOLUME.name: on Windows VOLUME is 'F:\\', whose name is ''.
    Looked up once it is found (ROOT doesn't change in a process; the server restarts for another one)."""
    if not _drive_name_cache:
        try:
            d, _ = drives.drive_of(ROOT)
        except OSError:
            d = None
        if d is None:
            return VOLUME.name or None
        _drive_name_cache.append(d.name)
    return _drive_name_cache[0]


def storage_state():
    known = _db.FOUND or _db.remembered() is not None
    return {"state": _storage["state"], "since": _storage["since"],
            "drive": _drive_name() if known else None, "path": str(ROOT) if known else None,
            "remembered": _db.remembered() is not None, "forced": bool(os.environ.get("PHOTOLIB_DATA")),
            # No library yet and none remembered: the first start after setup. The page asks where it goes
            # (a new library next to the app in `home`, or a drive or folder) instead of waiting for a drive.
            "first": not known and not os.environ.get("PHOTOLIB_DATA"), "home": str(_db.APP.parent),
            "platform": platform_info()}


def _set_storage(state):
    _storage.update(state=state, since=time.time())
    if state != "online":
        personal.lock_all()                     # drive gone: every Personal session ends


def _quietly(label, fn, *a):
    try:
        fn(*a)
    except Exception as e:
        _say(f"{label}: {type(e).__name__}: {e}")


def _storage_lost():
    """The drive went away under a running library: stop what would keep failing (or orphan child processes)."""
    _quietly("stopping workers", scan.kill_workers, True)
    if IMPORTER:
        _quietly("stopping imports", IMPORTER.stop, 2.0)
    _quietly("cancelling backup", mirror.cancel)
    if PHONE and PHONE.on:
        _quietly("disconnecting the phone", PHONE.disconnect)


def _terminal_pid():
    """The process the terminal runs: the launcher (photolib.launch) when there is one. It stays the same across
    restarts; the server under it is a new process each time."""
    return int(os.environ.get("PHOTOLIB_LAUNCHER_PID") or os.getpid())


def _restart(reason):
    """Start a fresh server: same Python, arguments, terminal and port. The new one reads PHOTOLIB_RESTART (so it
    neither opens another browser tab nor forgets the drive was lost). Under the launcher this process exits with a
    restart code and the launcher starts the next one; that is the only way on Windows, where execve would start a
    second process while this one still holds the port. Without a launcher (macOS/Linux) it replaces itself."""
    _say(f"restarting ({reason})")
    for f in (sys.stdout, sys.stderr):
        try:
            f.flush()
        except Exception:
            pass
    if os.environ.get("PHOTOLIB_LAUNCHER_PID") or sys.platform == "win32":
        from .launch import RESTART_CODE
        try:
            if _server is not None:
                _server.server_close()                  # the port is free before the launcher starts the next one
        except Exception:
            pass
        os._exit(RESTART_CODE[reason])
    env = {k: v for k, v in os.environ.items() if k != _db.FOUND_ENV}     # the next one looks again (a switch)
    os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], {**env, "PHOTOLIB_RESTART": reason})


SWITCH_DELAY_S = 0.3


def _switch_storage(restart=None):
    """The user chose a library folder: stop background work, then restart so the new process opens it."""
    time.sleep(SWITCH_DELAY_S)                          # let the answer reach the page first
    if _storage["state"] == "online":
        _storage_lost()
    (restart or _restart)("found")


def _drive_back():
    r = _db.find_root()
    try:
        return r is not None and r.joinpath("library.db").is_file()
    except OSError:
        return False


NEW_FILES_POLL_S = 60      # "Added today" refreshes once a minute; files copied in by Finder should show by then


def folder_stamp(base=None):
    """Every library folder's modified time, as one value. Adding, removing or renaming a file changes its folder's
    mtime, so an unchanged stamp means nothing was copied in: no rescan needed. Reads folders only (one stat each),
    never a photo, so it costs a few ms even on a large library. Same folders as scan.walk (the Trash is skipped)."""
    base = base or (scan.VOLUME / organize.LIB)
    hidden = {str(scan.VOLUME / t) for t in organize.TIERS}
    sig = []
    for d, dirs, _files in os.walk(base):
        dirs[:] = [x for x in dirs if x not in media.SKIP_NAMES
                   and (not x.startswith(".") or os.path.join(d, x) in hidden)]
        try:
            sig.append((d, os.stat(d).st_mtime_ns))
        except OSError:
            pass
    return hash(tuple(sig))


def new_files_watch(poll=NEW_FILES_POLL_S, stamp=folder_stamp, rescan=lambda: start_rescan(wait_for_lock=False)):
    """Files copied into the library outside the app (Finder, a card reader) get indexed within a minute, so they
    reach "Added today" without a restart. Rescans only when a folder changed; a busy library tries next minute."""
    last = stamp()
    while not _stopping.wait(poll):
        if _storage["state"] != "online":
            return
        now = stamp()
        if now == last:
            continue
        try:
            if rescan().get("started"):              # one already running may have walked before the copy
                last = now
        except RescanBusyError:
            pass                                         # a move or trash holds the lock: look again next minute


def storage_watch(restart=_restart, poll=STORAGE_POLL_S, misses=STORAGE_MISSES):
    """Online: restart into waiting mode once the library has been unreachable for `misses` checks in a row.
    Waiting: restart into the full library once the drive is found (it may come back under another name, like
    "Storage-1 1"). Ends quietly when Quit starts."""
    if _storage["state"] == "online":
        bad = 0
        while bad < misses:
            if _stopping.wait(poll):
                return
            bad = 0 if _db.online() else bad + 1
        _set_storage("lost")
        _say(f"the library drive is gone ({ROOT}): stopping background work; plug it back in to continue")
        _storage_lost()
        time.sleep(0.5)                                  # the open tabs' streams hear "storage" before the restart
        if not _stopping.is_set():
            restart("lost")
    else:
        while not _stopping.wait(poll):
            if _drive_back():
                _set_storage("found")
                _say("library drive found: opening it")
                restart("found")
                return


def main():
    global _server
    _reset_shutdown()
    _cleanup_exports()
    restarted = os.environ.pop("PHOTOLIB_RESTART", None)
    waiting = not _db.FOUND or not ROOT.is_dir()
    if restarted == "lost" and not _db.online():         # a stray folder where the drive was is not the library
        waiting = True
    if not waiting:
        try:
            connect().close()                           # create/upgrade schema up front
        except _db.NoLibrary:                           # pulled out in the moment between finding it and here
            waiting = True
    if waiting:
        _set_storage("lost" if restarted == "lost" else "missing")
        _say(f"the library drive isn't connected (expected {ROOT if storage_state()['path'] else 'photolib/ on ' + drives.where()}); "
             "waiting for it")
    else:
        _db.remember(ROOT)                              # so a start without the drive can name it
        # Worker processes (spawned) skip looking for the drive again. Not PHOTOLIB_DATA: that one means the user
        # fixed the folder, which would hide the picker's "choose" and refuse Switch library.
        os.environ[_db.FOUND_ENV] = str(ROOT)
        global IMPORTER
        upload.ensure_inbox()
        IMPORTER = upload.Importer(connect)
        global PHONE
        PHONE = phone.Phone(PhoneHandler)
        with contextlib.closing(connect()) as c:        # uploads the last run didn't finish rendering
            for (mid,) in c.execute("SELECT id FROM media WHERE rel_path LIKE ? AND (thumb_ok = 0 OR prev_ok = 0) "
                                    "AND error IS NULL", (upload.INBOX + "/%",)):
                IMPORTER.add(mid)
        people.BACKGROUND = True                           # People never waits on a recompute (served, then refreshed)
        people.warm()
        warm_pages()                                   # Albums: built once before the first visit
        backup_watch()                                 # P3.5: auto_sync targets sync when their drive is attached
    _server = ExclusiveHTTPServer((HOST, PORT), Handler)
    _server.daemon_threads = True
    if not waiting and (PORT == 8765 or not PIDFILE.exists()):   # a side server (tests, PHOTOLIB_PORT) doesn't take it over
        PIDFILE.write_text(str(os.getpid()))
    _install_signals()
    # Closing every Photos tab quits too (Presence), unless asked not to.
    PRESENCE.enabled = "--no-auto-quit" not in sys.argv and not os.environ.get("PHOTOLIB_NO_AUTO_QUIT")
    url = f"http://{HOST}:{PORT}/"
    print(f"photolib: serving {url}  (Quit in the page, Ctrl-C, or close this window to stop"
          + ("; closing the last Photos tab stops it too)" if PRESENCE.enabled else ")"), flush=True)
    if "--no-browser" not in sys.argv and not restarted:  # after a restart the open tab reloads by itself
        if not opener.open_url(url):
            _say(f"open {url} in a browser")
    threading.Thread(target=storage_watch, daemon=True, name="photolib-storage").start()
    if not waiting:
        start_rescan(wait_for_lock=True)
        threading.Thread(target=new_files_watch, daemon=True, name="photolib-new-files").start()
    try:
        _server.serve_forever()
    finally:
        _server.server_close()                          # the port is free from here
    _stop_done.wait(2.0)
    stuck = _stuck_threads()
    if stuck:                                           # a wedged library thread must not keep the terminal open
        _say(f"exiting past {len(stuck)} thread(s) that didn't stop: {', '.join(t.name for t in stuck)}")
        for f in (sys.stdout, sys.stderr):
            try:
                f.flush()
            except Exception:
                pass
        os._exit(0)


if __name__ == "__main__":
    main()
