"""More Smart Albums (plan P2.5): cards in /api/albums made from what the library already knows, no models.

  lib-videos        smart "utility"  every video (a Live Photo's own clip stays behind its still)
  lib-screenshots   smart "utility"  "screenshot" in the path, or a PNG with no camera data
  lib-recent        smart "utility"  added in the last 30 days
  season-<name>     smart "season"   photos by the month they were taken: winter (Dec-Feb), spring (Mar-May),
                                     monsoon (Jun-Sep), autumn (Oct-Nov); a season needs SEASON_MIN photos
  night             smart "night"    camera photos taken 8 pm - 5 am (local time on this computer)

Like places.albums(): each card is an id, a SQL filter on media for timeline(extra, args), and a cover; cached until
the library changes. Nothing is stored: the albums follow the library. Remove is refused (they follow a rule).
"""
import copy
import time

from . import smart_meta
from .organize import VISIBLE, live_paired

SEASON_MIN = 30
RECENT_DAYS = 30
NIGHT_FROM, NIGHT_TO = 20, 5            # hours: from 20:00 up to (not including) 05:00
SCREENSHOT = "(lower(rel_path) LIKE '%screenshot%' OR (format = 'png' AND camera_make IS NULL))"
_LOCAL = "unixepoch', 'localtime"
_MONTH = f"CAST(strftime('%m', taken_ms / 1000, '{_LOCAL}') AS INTEGER)"
_HOUR = f"CAST(strftime('%H', taken_ms / 1000, '{_LOCAL}') AS INTEGER)"
SEASONS = [("winter", "Winter", (12, 1, 2)), ("spring", "Spring", (3, 4, 5)),
           ("monsoon", "Monsoon", (6, 7, 8, 9)), ("autumn", "Autumn", (10, 11))]


def _defs(now_ms):
    """[(id, name, smart, extra SQL, args, minimum)] in the order the cards show."""
    photo = f" AND kind = 'image' AND NOT {SCREENSHOT}"
    out = [("lib-recent", "Recently added", "utility", " AND added_ms >= ?", (now_ms - RECENT_DAYS * 86_400_000,), 1),
           ("lib-videos", "Videos", "utility", " AND kind = 'video'", (), 1),
           ("lib-screenshots", "Screenshots", "utility", f" AND kind = 'image' AND {SCREENSHOT}", (), 1),
           ("night", "Night shots", "night",
            f" AND kind = 'image' AND camera_make IS NOT NULL AND taken_ms IS NOT NULL"
            f" AND ({_HOUR} >= ? OR {_HOUR} < ?)", (NIGHT_FROM, NIGHT_TO), SEASON_MIN)]
    for key, name, months in SEASONS:
        out.append((f"season-{key}", name, "season",
                    f"{photo} AND taken_ms IS NOT NULL AND {_MONTH} IN ({','.join('?' * len(months))})", months, SEASON_MIN))
    return out


_BASE = f"{VISIBLE} AND NOT (kind = 'video' AND {live_paired()})"
_CACHE = {}


def _state(db, now_ms):
    m = db.execute("SELECT count(*), max(id), total(length(rel_path)), total(favourite), total(coalesce(rating, 0)), "
                   "total(thumb_ok), total(coalesce(live_pair_id, 0)), total(coalesce(taken_ms, 0) % 1000003) "
                   "FROM media").fetchone()
    f = db.execute("SELECT count(*), total(coalesce(person_id, 0)) FROM face").fetchone()
    path = db.execute("PRAGMA database_list").fetchone()[2]
    # The day too: "Recently added" moves on with the calendar, and local hours with the clock's zone.
    return (path, tuple(m), tuple(f), now_ms // 86_400_000, time.timezone)


def albums(db, now_ms=None):
    """[{id, name, n, cover, covers, t0, t1, auto, smart, ...}] for /api/albums; copies, cached until the library
    changes."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    key = _state(db, now_ms)
    got = _CACHE.get(key)
    if got is None:
        got = _albums(db, now_ms)
        _CACHE.clear()
        _CACHE[key] = got
    return copy.deepcopy(got)


def _albums(db, now_ms):
    out = []
    for aid, name, smart, extra, args, need in _defs(now_ms):
        n, t0, t1 = db.execute(f"SELECT count(DISTINCT content_hash), min(taken_ms), max(taken_ms) FROM media "
                               f"WHERE {_BASE}{extra}", args).fetchone()
        if not n or n < need:
            continue
        rows = db.execute(f"""SELECT id, content_hash, kind, thumb_ok FROM media WHERE {_BASE}{extra}
                              ORDER BY favourite DESC, coalesce(rating, 0) DESC, taken_ms IS NULL, taken_ms DESC
                              LIMIT 60""", args).fetchall()
        cover = next((r["content_hash"] for r in rows if r["thumb_ok"]), rows[0]["content_hash"] if rows else None)
        card = {"id": aid, "name": name, "n": n, "cover": cover, "auto": True, "smart": smart,
                "t0": t0 // 1000 if t0 is not None else None, "t1": t1 // 1000 if t1 is not None else None}
        out.append(smart_meta.enrich(db, card, [r for r in rows if r["content_hash"] != cover]))
    return out


def is_id(album_id):
    return isinstance(album_id, str) and (album_id.startswith(("lib-", "season-")) or album_id == "night")


def album(db, album_id, now_ms=None):
    """(album dict, extra, args) for timeline(); LookupError if unknown or (for now) too small to be listed."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    for aid, name, smart, extra, args, need in _defs(now_ms):
        if aid == album_id:
            n = db.execute(f"SELECT count(DISTINCT content_hash) FROM media WHERE {_BASE}{extra}", args).fetchone()[0]
            if n < need:
                break
            return {"id": aid, "name": name, "n": n, "auto": True, "smart": smart}, extra, args
    raise LookupError("album not found")
