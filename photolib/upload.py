"""Bringing new photos in: Inbox/ and the upload endpoint.

Inbox/ is a source like the dumps (group.SOURCES): what lands there is deduped against the library and
runs through the proposals into organised/. Two ways in:
  * a file copy (Image Capture, USB, Finder) into Photos/Inbox/, then `./run.command photolib.inbox`
    (or the server's import queue) brings it into the library;
  * POST /api/upload?dest=&name=&mtime=&taken=&lat=&lon=&confirm= with the raw file as the body (receive() below).

Upload rules:
  * Streamed in 1 MB chunks into a dot-named .part file in the destination folder, sha256 on the way;
    refused up front when Content-Length is more than the free space minus 2 GB.
  * Media types the scanner knows, plus .xmp and .aae sidecars; the first bytes must agree (media.sniff).
  * Same content already in the library (Trash included): the .part is removed, nothing is added.
  * The final name is taken with organize.rename_excl: never overwrites; a clash gets ' (1)', ' (2)'…
  * mtime is applied when sent, but the date the app uses still comes from EXIF.
  * taken (epoch ms) and lat/lon, optional, come from metadata outside the file (a Google Takeout .json, read by
    web/upload.js). They are stored with the new row only as a fallback: scan.derive keeps them where the file's
    own EXIF has nothing (coalesce), and EXIF wins where it has a value. A duplicate's row is never changed.
  * Destination: Inbox/ by default, or any existing library folder (never a dot-folder, so never the Trash).
    A hand-made folder (D8) must be named in `confirm`, as for Trash.
  * Resumable (P3.7): with `upload_id` (16-64 hex chars, made by the client per file) and `size` (the whole file),
    the .part is named after the id and survives a cut-off. status() says how many bytes it holds; the client then
    sends the rest from `offset` (at most that count; the .part is cut back to it). An offset past the end is refused
    (409 with the right one); one request per id at a time. The final name is still taken with rename_excl, so two devices sending IMG_0001.MOV never
    collide. Parts nobody resumed for PART_TTL are removed when the next upload into that folder starts.
"""
import collections
import re
import errno
import hashlib
import os
import shutil
import threading
import time
import unicodedata
import uuid

from . import winfs
from . import group, media, organize, scan
from .db import VOLUME
from . import config
from .organize import HANDMADE, LIB, MoveError, NeedsConfirm, top_folder
from .paths import sanitize_generated

INBOX = f"{LIB}/{config.INBOX_DIR}"
CHUNK = 1 << 20
SPARE = 2 << 30                                    # keep 2 GB free on the SSD
MEDIA_EXT = {"jpg", "jpeg", "png", "gif", "webp", "heic", "heif", "cr3",
             "mp4", "m4v", "mov", "3gp", "avi", "wmv"}
SIDECAR_EXT = {"xmp", "aae"}
_lock = threading.Lock()                          # dedupe + final rename + DB row, one upload at a time
UPLOAD_ID = re.compile(r"[0-9a-f]{16,64}")
PART_TTL = 2 * 86400                              # an unfinished resumable .part is kept this long
_resuming, _resuming_lk = set(), threading.Lock()   # (dest, upload_id) with a request streaming in


class Transfers:
    """Uploads in progress and the last few finished, from any device, so the host can watch a phone upload.
    In memory only; its own lock (never _lock, which is held through dedupe and DB work)."""

    def __init__(self, keep=50):
        self._lk = threading.Lock()
        self._active = {}
        self._recent = collections.deque(maxlen=keep)
        self._n = 0
        self.version = 0

    def start(self, name, dest, size, who=None):
        with self._lk:
            self._n += 1
            self._active[self._n] = {"id": self._n, "name": name, "dest": dest, "size": size, "got": 0,
                                     "started": int(time.time() * 1000), "who": who or {}}
            self.version += 1
            return self._n

    def progress(self, tid, got):
        e = self._active.get(tid)
        if e:
            e["got"] = got

    def finish(self, tid, status, path=None, error=None):
        with self._lk:
            e = self._active.pop(tid, None)
            if e:
                self._recent.appendleft(dict(e, status=status, path=path, error=error,
                                             ended=int(time.time() * 1000)))
                self.version += 1

    def busy(self):
        return bool(self._active)

    def snapshot(self, guest=False):
        """guest: a Guest phone sees only what guest phones sent (into the Inbox), never the host's other uploads."""
        with self._lk:
            ok = (lambda e: e["who"].get("role") == "guest") if guest else (lambda e: True)
            act = [dict(e) for e in self._active.values() if ok(e)]
            rec = [dict(e) for e in self._recent if ok(e)]
            if guest:
                for e in act + rec:
                    e["who"] = {"role": "guest"}
                    e.pop("path", None)
            return {"version": self.version, "active": act, "recent": rec}


TRANSFERS = Transfers()


class UploadError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


# Which copy of some bytes to report: a visible one, then a hidden one, then a Personal one, then the Trash.
_RANK = (f"(CASE WHEN {organize.VISIBLE} THEN 0 WHEN {organize.HIDDEN_SQL} THEN 1 "
         f"WHEN {organize.PERSONAL_SQL} THEN 2 ELSE 3 END)")

def ensure_inbox():
    os.makedirs(VOLUME / INBOX, exist_ok=True)
    return INBOX


def _clean_name(name):
    name = unicodedata.normalize("NFC", (name or "").strip())
    if (not name or "/" in name or "\\" in name or "\0" in name or name.startswith(".")
            or len(name.encode()) > 240):
        raise UploadError("bad file name")
    name = sanitize_generated(name, "")             # ? : * " < > | and reserved names: valid on Windows too
    if not name:
        raise UploadError("bad file name")
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in MEDIA_EXT | SIDECAR_EXT:
        raise UploadError(f"not a photo or video type this app knows (.{ext or '?'})", 415)
    return name, ext


def _sidecar_ok(head, ext):
    s = head.lstrip()
    if ext == "xmp":
        return s.startswith((b"<?xpacket", b"<x:xmpmeta", b"<?xml"))
    return s.startswith((b"<?xml", b"bplist"))        # .aae: Apple's edit list, an XML or binary plist


def _check_meta(taken_ms, lat, lon):
    if taken_ms is not None and (not isinstance(taken_ms, int) or not 0 < taken_ms < 4102444800000):
        raise UploadError("bad taken time")
    if (lat is None) != (lon is None):
        raise UploadError("lat and lon go together")
    if lat is not None:
        if not all(isinstance(v, (int, float)) and v == v for v in (lat, lon)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise UploadError("bad lat/lon")
        if lat == 0 and lon == 0:                      # Takeout's "no position"
            lat = lon = None
    return taken_ms, lat, lon


class WrongOffset(UploadError):
    """A resume that doesn't start where the .part ends: `offset` is where it does."""

    def __init__(self, offset):
        super().__init__(f"resume from byte {offset}", 409)
        self.offset = offset


def _dest(dest):
    dest = (dest or "").strip("/") or INBOX
    if dest == INBOX:
        ensure_inbox()
    try:
        organize.check_folder(dest)
    except MoveError as e:
        raise UploadError(str(e))
    return dest


def _part_rel(dest, upload_id):
    if not isinstance(upload_id, str) or not UPLOAD_ID.fullmatch(upload_id):
        raise UploadError("bad upload id")
    return f"{dest}/.photolib-upload-{upload_id}.part"


def _have(part):
    try:
        return os.stat(part).st_size
    except FileNotFoundError:
        return 0


def status(dest, upload_id):
    """How many bytes of a resumable upload already arrived: {"offset": n} (0 when there is no .part)."""
    return {"offset": _have(VOLUME / _part_rel(_dest(dest), upload_id))}


def _sweep(dest, now=None):
    """Remove resumable parts in dest that nobody came back for (older than PART_TTL)."""
    now = time.time() if now is None else now
    try:
        with os.scandir(VOLUME / dest) as it:
            old = [e.path for e in it if e.name.startswith(".photolib-upload-") and e.name.endswith(".part")
                   and now - e.stat().st_mtime > PART_TTL]
    except OSError:
        return
    for p in old:
        winfs.unlink(p, missing_ok=True)


def receive(db, rfile, length, dest=None, name=None, mtime_ms=None, confirm=(), taken_ms=None, lat=None, lon=None,
            who=None, upload_id=None, offset=0, size=None):
    """Read `length` bytes from `rfile` into `dest`/`name`. Returns a dict with status uploaded | duplicate.
    taken_ms / lat / lon: fallback metadata for the new row (see the module notes).
    who: {"role": "mac" | "guest" | "admin", "ip": ...}, shown to the host while it arrives (TRANSFERS).
    upload_id / offset / size: a resumable upload; the body is bytes offset..size of the file (see the notes)."""
    name, ext = _clean_name(name)
    taken_ms, lat, lon = _check_meta(taken_ms, lat, lon)
    dest = _dest(dest)
    top = top_folder(dest + "/x")
    if top in HANDMADE and top not in set(confirm or ()):
        raise NeedsConfirm([top])
    if not isinstance(length, int) or length <= 0:
        raise UploadError("empty upload (Content-Length needed)", 411)
    if length > shutil.disk_usage(VOLUME).free - SPARE:
        raise UploadError("not enough free space on the SSD (2 GB stay free)", 507)
    if mtime_ms is not None and (not isinstance(mtime_ms, int) or not 0 < mtime_ms < 4102444800000):
        raise UploadError("bad mtime")

    if upload_id is None:
        part_rel = f"{dest}/.photolib-upload-{uuid.uuid4().hex}.part"
        offset, size = 0, length
    else:
        part_rel = _part_rel(dest, upload_id)
        if not (isinstance(size, int) and isinstance(offset, int) and 0 <= offset < size):
            raise UploadError("bad offset or size")
        if offset + length != size:
            raise UploadError(f"the body should be the last {size - offset} bytes, not {length}")
    key = (dest, part_rel)
    with _resuming_lk:
        if key in _resuming:
            raise UploadError("this file is already arriving", 409)
        _resuming.add(key)
    try:
        part = VOLUME / part_rel
        if upload_id is not None:
            _sweep(dest)
            have = _have(part)
            if offset > have:
                raise WrongOffset(have)
            if have > offset:                           # the client resends from earlier: drop the overlap
                os.truncate(part, offset)
        h = hashlib.sha256()
        if offset:
            with open(part, "rb") as f:                 # the bytes that arrived before: into the hash again
                for chunk in iter(lambda: f.read(CHUNK), b""):
                    h.update(chunk)
        tid = TRANSFERS.start(name, dest, size, who)
        TRANSFERS.progress(tid, offset)
        outcome = {"status": "failed", "error": None, "path": None}
        try:
            r = _receive_body(db, rfile, length, dest, name, ext, mtime_ms, taken_ms, lat, lon, part_rel, part, h, tid,
                              offset, keep_cut=upload_id is not None)
            outcome.update(status=r["status"], path=r.get("path") or r.get("existing_path"))
            return r
        except Exception as e:
            outcome["error"] = str(e) or type(e).__name__
            raise
        finally:
            TRANSFERS.finish(tid, outcome["status"], outcome["path"], outcome["error"])
    finally:
        with _resuming_lk:
            _resuming.discard(key)


def _receive_body(db, rfile, length, dest, name, ext, mtime_ms, taken_ms, lat, lon, part_rel, part, h, tid,
                  offset=0, keep_cut=False):
    got, keep = 0, False
    try:
        with open(part, "ab" if keep_cut else "xb") as f:   # resumable: append to what arrived
            while got < length:
                try:
                    chunk = rfile.read(min(CHUNK, length - got))
                except OSError:                             # reset or timed out (a phone left the Wi-Fi): cut off
                    chunk = b""
                if not chunk:
                    break
                h.update(chunk)
                f.write(chunk)
                got += len(chunk)
                TRANSFERS.progress(tid, offset + got)
        if got != length:
            keep = keep_cut                                 # resumable: the bytes so far wait for the rest
            raise UploadError(f"upload cut off ({offset + got} of {offset + length} bytes)")
        with open(part, "rb") as f:
            head = f.read(64)
        fmt = media.sniff(part)
        kind = media.kind_of(fmt)
        if ext in SIDECAR_EXT:
            if not _sidecar_ok(head, ext):
                raise UploadError(f"the file doesn't look like a .{ext} sidecar", 415)
        elif kind is None:
            raise UploadError(f"the file's contents aren't a photo or video ({fmt})", 415)
        digest = h.hexdigest()
        if mtime_ms is not None:
            os.utime(part, ns=(mtime_ms * 1_000_000, mtime_ms * 1_000_000))
        with _lock:
            if kind:
                dup = db.execute("SELECT id, rel_path, kind FROM media WHERE content_hash = ? ORDER BY "
                                 f"{_RANK}, id LIMIT 1", (digest,)).fetchone()
                if dup and organize.touches_personal(dup["rel_path"]):
                    # In Personal (or trashed from it): nothing is written and nothing is said about where.
                    return {"status": "duplicate", "id": None, "existing_path": None,
                            "kind": dup["kind"] or kind, "sidecar": False, "in_trash": False, "trash_batch": None}
                if dup and organize.in_hidden(dup["rel_path"]):
                    # The only copy is hidden: say it is already there, never where or which (a Guest phone
                    # uploads too). Nothing is written, so no visible copy of a hidden photo appears (D4).
                    return {"status": "duplicate", "id": None, "existing_path": None, "hidden": True,
                            "kind": dup["kind"] or kind, "sidecar": False, "in_trash": False, "trash_batch": None}
                if dup:
                    trashed = organize.in_trash(dup["rel_path"])
                    return {"status": "duplicate", "id": dup["id"], "existing_path": dup["rel_path"],
                            "kind": dup["kind"] or kind, "sidecar": False,
                            "in_trash": trashed,       # its Trash batch, for Restore
                            "trash_batch": dup["rel_path"].split("/")[2] if trashed else None}
            final = _place(part_rel, dest, name)
            if kind:
                st = os.stat(VOLUME / final)
                with db:
                    mid = db.execute("""INSERT INTO media(rel_path, size, mtime_ns, kind, format, content_hash,
                                                          taken_ms, lat, lon, added_ms) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                                     (final, st.st_size, st.st_mtime_ns, kind, fmt, digest,
                                      taken_ms if taken_ms and taken_ms >= scan.MIN_DATE_MS else None,
                                      lat, lon, scan.added_ms(db, digest, int(time.time() * 1000)))).lastrowid
            else:
                mid = None
        return {"status": "uploaded", "id": mid, "path": final, "renamed": final.rsplit("/", 1)[1] != name,
                "sidecar": kind is None, "kind": kind or "sidecar"}
    finally:
        if not keep:
            winfs.unlink(part, missing_ok=True)              # gone already when it was renamed into place


def _place(part_rel, dest, name):
    """Rename the .part to name, name (1), name (2)… without ever replacing a file (RENAME_EXCL refuses
    atomically, also for a case-only clash on this case-insensitive APFS). Returns the final rel path."""
    for k in range(1000):
        rel = f"{dest}/{organize._suffixed(name, k)}"
        try:
            organize.rename_excl(part_rel, rel)
            return rel
        except OSError as e:
            if e.errno != errno.EEXIST:
                raise
    raise UploadError("too many files with that name")


# ---------- making new files appear: one background queue, never a pool per file ----------

class Importer:
    """Thumbnails and metadata for newly added files, then organising and indexing so they show up everywhere.
    Runs in one thread, in two kinds of batch:
      * derive batches (stage "optimise"): start as soon as photos land. A batch is flushed when BATCH ids are
        queued, when the oldest queued id has waited MAX_WAIT seconds, or when uploads have been quiet for
        `settle` seconds. touch()/begin() never hold a batch back longer than MAX_WAIT, so a long multi-file
        upload shows previews live instead of waiting for the last file.
      * one finishing batch (stages "organise", then "search_index" / "face_index" / "ocr_index"): the whole-library work
        (auto.run, or group.run without auto_organise) runs once the queue is empty and no upload has been
        arriving for `settle` seconds, never once per derive batch.
    A batch that fails keeps its unrendered ids: transient DB errors are retried, anything else is reported
    in state["error"] / state["failed"] and never counted as done. stop() ends the thread promptly."""

    RETRIES = 3
    BATCH = 20                                     # landed ids per derive batch
    MAX_WAIT = 5.0                                 # seconds the oldest queued id waits at most

    def __init__(self, connect, settle=5.0, batch=None, max_wait=None):
        self._connect, self.settle = connect, settle
        self.batch_size = batch or self.BATCH
        self.max_wait = self.MAX_WAIT if max_wait is None else max_wait
        self._ids, self._cv = set(), threading.Condition()
        self._running_ids = set()
        self._dirty = set()                        # rendered here, not yet organised / indexed
        self._finishing = False
        self._last = 0.0                           # last upload activity
        self._first = 0.0                          # when the oldest queued id arrived
        self._active = 0                           # upload bodies streaming in right now
        self._stop = threading.Event()
        # stage: idle | optimise | organise | place_index | search_index | face_index | ocr_index; stage_done/stage_total count items in
        # that stage, stage_detail says what is happening when there are no counts yet ("Loading face model…").
        # stages: the stages this run goes through (indexing only with auto_organise and installed models).
        # last: what the last batch did (rendered, live / events, organised), for the upload summary.
        # failed: ids from the last failed batch that are still unrendered; error: why the last batch failed.
        # settled: ids rendered so far (or errored / failed); batch: how many ids the running batch has.
        # dirty: rendered ids waiting for the finishing batch; finished: ids that went through it;
        # finishing: the finishing batch is running.
        self.state = {"pending": 0, "done": 0, "total": 0, "running": False, "stage": "idle", "stage_detail": "",
                      "stage_done": 0, "stage_total": 0, "stages": [], "batches": 0, "last": None, "error": None,
                      "failed": 0, "settled": 0, "batch": 0, "dirty": 0, "finished": 0, "finishing": False}
        self._thread = threading.Thread(target=self._loop, daemon=True, name="photolib-import")
        self._thread.start()

    def add(self, mid):
        with self._cv:
            self._last = time.time()
            if mid not in self._ids and mid not in self._running_ids:
                if not self._ids:
                    self._first = time.time()
                self.state["total"] += 1
                self._ids.add(mid)
            self.state["pending"] = len(self._ids)
            self._cv.notify()

    def touch(self):
        """An upload is arriving: the finishing batch waits for it (derive batches don't)."""
        with self._cv:
            self._last = time.time()

    def begin(self):
        """An upload body starts streaming in."""
        with self._cv:
            self._active += 1
            self._last = time.time()

    def end(self):
        with self._cv:
            self._active = max(0, self._active - 1)
            self._last = time.time()
            self._cv.notify()

    def stop(self, timeout=None):
        """Shutdown: wake the thread now, stop the running batch at its next check, optionally wait for it."""
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        if timeout is not None and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    @property
    def thread(self):
        return self._thread

    def busy(self):
        """Queued or running work: a rescan's derive waits for it rather than rendering the same rows."""
        return bool(self._ids or self._running_ids or self._dirty or self._finishing)

    def handling(self, mid):
        return mid in self._ids or mid in self._running_ids

    def _next(self):
        """Under self._cv: wait for the next batch. Returns ("derive", ids) | ("finish", ids) | None (stopped)."""
        while True:
            if self._stop.is_set():
                return None
            now = time.time()
            quiet = self._active == 0 and now - self._last >= self.settle
            if self._ids:
                if len(self._ids) >= self.batch_size or now - self._first >= self.max_wait or quiet:
                    return "derive", self._ids
                timeout = min(self._first + self.max_wait, self._last + self.settle) - now
            elif self._dirty:
                if quiet:
                    return "finish", self._dirty
                timeout = self._last + self.settle - now if self._active == 0 else self.settle
            else:
                timeout = None
            self._cv.wait(timeout=None if timeout is None else max(0.02, timeout))

    def _stages(self):
        stages = ["optimise", "organise"]
        if config.AUTO:
            from . import auto
            stages += auto.index_stages()
        return stages

    def _loop(self):
        db = self._connect()
        while True:
            with self._cv:
                nxt = self._next()
                if nxt is None:
                    break
                kind, ids = nxt
                if kind == "derive":
                    self._ids = set()
                    self._running_ids = set(ids)
                else:
                    self._dirty = set()
                    self._finishing = True
                self.state.update(pending=len(self._ids), running=True, batch=len(ids), stage_detail="",
                                  stage="optimise" if kind == "derive" else "organise", stage_done=0,
                                  stage_total=len(ids) if kind == "derive" else 0, stages=self._stages(),
                                  finishing=kind == "finish", dirty=len(self._dirty))
            try:
                if kind == "derive":
                    self._batch(db, ids)
                else:
                    self._finish(db, ids)
            finally:
                with self._cv:
                    if kind == "derive":
                        self._running_ids = set()
                        self.state["settled"] += len(ids)
                        if not self._stop.is_set():
                            self._dirty |= set(ids)
                    else:
                        self._finishing = False
                        self.state["finished"] += len(ids)
                    self.state.update(running=False, stage="idle", stage_detail="", stage_done=0, stage_total=0,
                                      finishing=False, dirty=len(self._dirty), pending=len(self._ids))
                    self.state["batches"] += 1
        try:
            db.close()
        except Exception:
            pass

    def _batch(self, db, ids):
        import sqlite3
        err = None
        for attempt in range(self.RETRIES):
            try:
                self.state["last"] = process(db, ids, regroup=False, step=self._step, stop=self._stop.is_set)
                err = None
                break
            except sqlite3.OperationalError as e:       # "database is locked" and friends: try again
                err = e
                if self._stop.wait(0.5 * (attempt + 1)):
                    break
            except Exception as e:                      # keep the queue alive; say what failed
                err = e
                break
        left = _unrendered(db, ids, rollback=err is not None)
        self.state["done"] += len(ids) - len(left)
        self.state["failed"] = len(left) if err else 0
        if self._stop.is_set() and not err:
            return
        self.state["error"] = f"{type(err).__name__}: {err}" if err else (
            f"{len(left)} file(s) couldn't be rendered" if left else None)

    def _finish(self, db, ids):
        import sqlite3
        err = None
        for attempt in range(self.RETRIES):
            try:
                self.state["last"] = finish(db, step=self._step, stop=self._stop.is_set)
                err = None
                break
            except sqlite3.OperationalError as e:
                err = e
                if self._stop.wait(0.5 * (attempt + 1)):
                    break
            except Exception as e:
                err = e
                break
        if err:
            try:
                db.rollback()
            except Exception:
                pass
            self.state["error"] = f"{type(err).__name__}: {err}"

    def _step(self, stage, done, total, detail=None):
        if detail is None:                          # keep "Loading … model" until counts arrive for that stage
            detail = self.state["stage_detail"] if not total and stage == self.state["stage"] else ""
        self.state.update(stage=stage, stage_done=done, stage_total=total, stage_detail=detail)


def _unrendered(db, ids, rollback=False):
    """The ids that are still waiting for a thumbnail and have no recorded render error."""
    ids = list(ids)
    if not ids:
        return []
    if rollback:                                   # a failed batch may have left a half-done transaction
        try:
            db.rollback()
        except Exception:
            pass
    return [r[0] for r in db.execute(
        f"SELECT id FROM media WHERE id IN ({','.join('?' * len(ids))}) AND (thumb_ok = 0 OR prev_ok = 0) AND error IS NULL", ids)]


def _workers(n):
    return 0 if n <= 1 else min(4, max(1, (os.cpu_count() or 2) - 1), n)


def process(db, ids=None, regroup=True, step=None, stop=None):
    """Render thumbnails + read metadata for these media ids (default: everything not yet rendered in Inbox),
    pair Live Photos and, with regroup, organise (finish()). Rendering uses a few worker processes when there is
    more than one file. step(stage, done, total[, detail]), optional: "optimise" per rendered item, then
    "organise", "search_index" / "face_index" / "ocr_index". stop(), optional: ends the work at the next check."""
    if ids is None:
        ids = [r[0] for r in db.execute(
            "SELECT id FROM media WHERE rel_path LIKE ? AND (thumb_ok = 0 OR prev_ok = 0) AND error IS NULL",
            (INBOX + "/%",))]
    ids = list(ids)
    if not ids:
        return {"rendered": 0, "live": 0}
    only = {r[0] for r in db.execute(
        f"SELECT rel_path FROM media WHERE id IN ({','.join('?' * len(ids))})", ids)}
    scan.derive(db, only=only, workers=_workers(len(only)), stop=stop,
                step=(lambda d, t: step("optimise", d, t)) if step else None)
    if stop and stop():
        return {"rendered": len(only), "live": 0, "stopped": True}
    scan.pair_live(db)
    q = ",".join("?" * len(ids))
    live = db.execute(f"SELECT count(*) FROM media WHERE id IN ({q}) AND kind = 'image' AND live_pair_id IS NOT NULL",
                      ids).fetchone()[0]
    out = {"rendered": len(only), "live": live}
    if regroup:
        out |= finish(db, step=step, stop=stop)
    return out


def finish(db, step=None, stop=None):
    """The whole-library part after new files are rendered: auto-organise (with indexing) when config.json says
    so, else fresh proposals. Run once per upload run, not per derive batch."""
    if stop and stop():
        return {"stopped": True}
    if config.AUTO:                                         # organised straight away (photolib.auto)
        from . import auto
        r = auto.run(db, progress=None, step=step, stop=stop)
        return {"events": (r.get("grouped") or {}).get("events", 0), "organised": r.get("moved", 0)}
    if step:
        step("organise", 0, 0, "Organising events…")
    stats = group.run(db)[0]
    if step:
        step("organise", 1, 1)
    return {"events": stats and stats["events"]}


def import_inbox(db, workers=4):
    """A file copy into Inbox/ (2.2a): ingest what's new there, render it, regroup. Returns a summary."""
    ensure_inbox()
    before = {r[0] for r in db.execute("SELECT id FROM media WHERE rel_path LIKE ?", (INBOX + "/%",))}
    scan.ingest(db, INBOX, workers=workers)
    rows = db.execute(f"""SELECT m.id, m.content_hash,
                                 (SELECT o.rel_path FROM media o WHERE o.content_hash = m.content_hash AND o.id <> m.id
                                  ORDER BY {_RANK.replace('rel_path', 'o.rel_path')}, o.id LIMIT 1) AS other
                          FROM media m WHERE m.rel_path LIKE ? AND {organize.VISIBLE.replace('rel_path', 'm.rel_path')}""",
                      (INBOX + "/%",)).fetchall()
    new = [r for r in rows if r["id"] not in before]
    # A new copy of a photo that is hidden (and has no visible copy) is hidden too, or it would show it (D4).
    locked = [r["id"] for r in new if r["other"] and organize.touches_personal(r["other"])]
    secret = [r["id"] for r in new if r["other"] and organize.in_hidden(r["other"])]
    if locked:          # a new copy of a Personal photo goes to Personal, and the result never mentions it
        organize.hide(db, locked, confirm=tuple(organize.HANDMADE), target="personal")
        new = [r for r in new if r["id"] not in set(locked)]
        rows = [r for r in rows if r["id"] not in set(locked)]
    if secret:
        organize.hide(db, secret, confirm=tuple(organize.HANDMADE))
        new = [r for r in new if r["id"] not in set(secret)]
        rows = [r for r in rows if r["id"] not in set(secret)]
    scan.derive(db, only={r[0] for r in db.execute(
        f"SELECT rel_path FROM media WHERE id IN ({','.join('?' * len(new)) or 'NULL'})", [r["id"] for r in new])},
        workers=workers)
    scan.pair_live(db)
    dup = [r for r in new if r["other"]]
    out = {"new": len(new), "duplicates": len(dup), "in_inbox": len(rows),
           "duplicate_of": [r["other"] for r in dup][:10], **({"hidden": len(secret)} if secret else {})}
    if config.AUTO:                                         # organised straight away (photolib.auto)
        from . import auto
        r = auto.run(db, progress=None)
        return out | {"events": r["grouped"]["events"], "organised": r.get("moved", 0)}
    return out | {"events": group.run(db)[0]["events"]}


def main():
    import json
    from .db import connect
    print(json.dumps(import_inbox(connect()), indent=2))


if __name__ == "__main__":
    main()
