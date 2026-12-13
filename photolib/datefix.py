"""Date and time correction (P3.1, decision D2).

media.taken_ms stays the one date the timeline, trips, memories and stories read, so they follow a correction
for free. A corrected date is kept per content in `date_fix` (with the camera's own date beside it); scan.derive
reads it back, so a rescan never puts the camera date back. Every change is one batch in `date_fix_log` and can be
undone. Files are never touched: they stay in their folders (Organised shows the ones whose folder no longer
matches) and the photo bytes keep their EXIF. xmp.py writes corrected dates into sidecars.
"""
import re
import time
import uuid
from datetime import datetime

try:                                                    # old scanned prints: earlier than scan.MIN_DATE_MS is fine here
    LO_MS = int(datetime(1900, 1, 1).timestamp() * 1000)
except OSError:                                         # Windows has no local time before 1970
    LO_MS = int(datetime(1970, 1, 2).timestamp() * 1000)
HI_MS = 4102444800000                                   # 2100-01-01, as upload._check_meta
MAX_IDS = 20000


class DateFixError(ValueError):
    pass


_SHIFT = re.compile(r"([+-])?\s*(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?", re.I)


def parse_shift(s):
    """"+5h30m", "-1d", "2h" -> milliseconds (never 0). Days, hours, minutes, seconds; no months or years."""
    m = _SHIFT.fullmatch((s or "").strip()) if isinstance(s, str) else None
    if not m or not any(m.groups()[1:]):
        raise DateFixError("shift: like +5h30m, -1d or +2h")
    d, h, mi, sec = (int(x or 0) for x in m.groups()[1:])
    ms = ((d * 24 + h) * 60 + mi) * 60_000 + sec * 1000
    if not ms:
        raise DateFixError("shift: zero")
    return -ms if m.group(1) == "-" else ms


def parse_date(s):
    """"2019-07-04" or "2019-07-04T18:30[:05]" in the Mac's local time (as EXIF dates are read) -> ms."""
    if not isinstance(s, str):
        raise DateFixError("date: like 2019-07-04T18:30")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = datetime.strptime(s.strip(), fmt)
        except ValueError:
            continue
        try:
            ms = int(d.timestamp() * 1000)
        except (OSError, OverflowError):                 # Windows: before 1970
            raise DateFixError(f"date: from {datetime.fromtimestamp(LO_MS / 1000).year} on") from None
        break
    else:
        raise DateFixError("date: like 2019-07-04T18:30")
    if not LO_MS <= ms < HI_MS:
        raise DateFixError(f"date: between {datetime.fromtimestamp(LO_MS / 1000).year} and 2099")
    return ms


def _hashes(db, ids):
    """{content_hash: current taken_ms} for the items and their Live Photo partners (the still and its video
    keep one date)."""
    if not isinstance(ids, list) or not ids or len(ids) > MAX_IDS or not all(type(i) is int for i in ids):
        raise DateFixError("ids: a list of item ids")
    out = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        qs = ",".join("?" * len(part))
        for h, t in db.execute(f"""
                SELECT content_hash, max(taken_ms) FROM media
                WHERE content_hash IS NOT NULL AND (id IN ({qs}) OR live_pair_id IN ({qs})
                      OR id IN (SELECT live_pair_id FROM media WHERE id IN ({qs})))
                GROUP BY content_hash""", part * 3):
            out[h] = t
    return out


def fix(db, ids, date=None, shift=None):
    """Set every item's date to `date` ("2019-07-04T18:30") or move it by `shift` ("+5h30m"), as one batch.
    Undated items can only get an absolute date. Returns {"batch", "changed", "unchanged", "undated", "out_of_range"}."""
    if (date is None) == (shift is None):
        raise DateFixError("give date or shift")
    to = parse_date(date) if date is not None else None
    by = parse_shift(shift) if shift is not None else 0
    cur = _hashes(db, ids)
    batch, now = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6], int(time.time() * 1000)
    out = {"batch": None, "changed": 0, "unchanged": 0, "undated": 0, "out_of_range": 0}
    with db:
        for h, before in cur.items():
            if to is None and before is None:
                out["undated"] += 1
                continue
            after = to if to is not None else before + by
            if after == before:
                out["unchanged"] += 1
                continue
            if not LO_MS <= after < HI_MS:
                out["out_of_range"] += 1
                continue
            was = db.execute("SELECT 1 FROM date_fix WHERE content_hash = ?", (h,)).fetchone() is not None
            db.execute("""INSERT INTO date_fix(content_hash, camera_ms, fixed_ms, at) VALUES (?,?,?,?)
                          ON CONFLICT(content_hash) DO UPDATE SET fixed_ms = excluded.fixed_ms, at = excluded.at""",
                       (h, before, after, now))          # camera_ms only on the first correction
            db.execute("UPDATE media SET taken_ms = ? WHERE content_hash = ?", (after, h))
            db.execute("""INSERT INTO date_fix_log(batch, content_hash, before_ms, before_fixed, after_ms, state, at)
                          VALUES (?,?,?,?,?,'done',?)""", (batch, h, before, int(was), after, now))
            out["changed"] += 1
    if out["changed"]:
        out["batch"] = batch
    return out


def undo(db, batch=None):
    """Put a batch's dates back (the newest batch when None). Content whose date changed since is left alone."""
    if batch is None:
        r = db.execute("SELECT batch FROM date_fix_log WHERE state = 'done' ORDER BY id DESC LIMIT 1").fetchone()
        if r is None:
            raise DateFixError("nothing to undo")
        batch = r[0]
    rows = db.execute("""SELECT id, content_hash, before_ms, before_fixed, after_ms FROM date_fix_log
                         WHERE batch = ? AND state = 'done' ORDER BY id DESC""", (batch,)).fetchall()
    if not rows:
        raise DateFixError(f"nothing to undo in {batch}")
    restored, skipped = 0, 0
    with db:
        for lid, h, before, before_fixed, after in rows:
            now = db.execute("SELECT max(taken_ms) FROM media WHERE content_hash = ?", (h,)).fetchone()[0]
            if now != after:
                skipped += 1                             # corrected again (or gone) since: leave it
                continue
            if before_fixed:
                db.execute("UPDATE date_fix SET fixed_ms = ? WHERE content_hash = ?", (before, h))
                back = before
            else:
                cam = db.execute("SELECT camera_ms FROM date_fix WHERE content_hash = ?", (h,)).fetchone()
                back = cam[0] if cam else before         # the camera date, as a rescan last read it
                db.execute("DELETE FROM date_fix WHERE content_hash = ?", (h,))
            db.execute("UPDATE media SET taken_ms = ? WHERE content_hash = ?", (back, h))
            db.execute("UPDATE date_fix_log SET state = 'undone' WHERE id = ?", (lid,))
            restored += 1
    return {"batch": batch, "restored": restored, "skipped_changed": skipped}


def batches(db, limit=20):
    """The correction batches, newest first."""
    return [{"batch": r[0], "at": r[1], "items": r[2], "done": r[3], "undone": r[4]}
            for r in db.execute("""SELECT batch, min(at), count(*), sum(state = 'done'), sum(state = 'undone')
                                   FROM date_fix_log GROUP BY batch ORDER BY max(id) DESC LIMIT ?""", (limit,))]
