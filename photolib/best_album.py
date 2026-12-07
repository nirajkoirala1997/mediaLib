""""Best of 2025": one automatic album per year, of the best photos of people (face_quality.best).

Photo by photo, unlike the occasion albums: removing a photo takes out that photo only, and it stays out
(best_removed) until Undo. A year gets an album once it has enough strong photos, so a thin year shows nothing
rather than a few mediocre ones.
"""
import math
import threading
import time
from datetime import datetime

from . import face_quality as Q
from . import smart_meta as S
from .db import connect
from .organize import VISIBLE, live_paired

PREFIX = "best-"
SIZE = 40          # photos in a year's album
GOOD = 0.7         # a strong photo: every main face facing the camera, eyes open, sharp (a favourite always is)
MIN_GOOD = 8       # strong photos a year needs before it gets an album
SHARE = 0.25       # no one person in more than this share of an album, however often photographed


class AlbumError(ValueError):
    pass


def _year_ms(y):
    """Local midnight on 1 January of y, in ms (taken_ms is the photo's own clock, read as local time)."""
    return int(datetime(y, 1, 1).timestamp() * 1000)


def _year(album_id):
    tail = str(album_id).removeprefix(PREFIX)
    if not (str(album_id).startswith(PREFIX) and tail.isdigit() and len(tail) == 4):
        raise LookupError("album not found")
    return int(tail)


def _candidates(db):
    """(scores, {year: [media ids]}, visible ids): photos with faces, not in the Trash or hidden, not taken out."""
    sc = Q.scores(db)
    if not sc:
        return sc, {}, set()
    removed = {r[0] for r in db.execute("SELECT media_id FROM best_removed")}
    ids = [m for m in sc if m not in removed]
    seen, years = set(), {}
    for k in range(0, len(ids), 900):
        chunk = ids[k:k + 900]
        for mid, t in db.execute(f"""SELECT id, taken_ms FROM media WHERE id IN ({','.join('?' * len(chunk))})
                                     AND {VISIBLE} AND taken_ms IS NOT NULL""", chunk):
            seen.add(mid)
            years.setdefault(time.localtime(t / 1000).tm_year, []).append(mid)
    return sc, years, seen


def _pick(db, sc, years, seen, y, people=None):
    if sum(sc[m][0] >= GOOD for m in years.get(y, ())) < MIN_GOOD:
        return []
    return Q.best(db, n=SIZE, since_ms=_year_ms(y), until_ms=_year_ms(y + 1), per_person=math.ceil(SIZE * SHARE),
                  sc=sc, only=seen, people=people)


def warm():
    """Server start, in the background: work out the Best of albums once, so the scores and the face grouping are
    cached before the Albums page is first opened. Best effort: a failure here only means the first visit is slow."""
    def run():
        try:
            con = connect()
            try:
                albums(con)
            finally:
                con.close()
        except Exception:
            pass
    threading.Thread(target=run, daemon=True, name="photolib-albums-warm").start()


def albums(db):
    """[{id, name, n, cover, t0, t1, auto: true, best: true}], newest year first, for the Albums page."""
    sc, years, seen = _candidates(db)
    out = []
    people = Q._people(db, sorted(seen)) if seen else {}
    for y in sorted(years, reverse=True):
        ids = _pick(db, sc, years, seen, y, people)
        if not ids:
            continue
        rows = _rows(db, ids)
        ts = [r["taken_ms"] // 1000 for r in rows if r["taken_ms"] is not None]
        out.append({"id": f"{PREFIX}{y}", "name": f"Best of {y}", "n": len(rows), "cover": rows[0]["content_hash"],
                    "t0": min(ts) if ts else None, "t1": max(ts) if ts else None, "auto": True, "best": True})
        S.enrich(db, out[-1], rows)
    return out


def _rows(db, ids):
    """The album's photos in score order (best first), Live Photo videos left out. Shown newest first like every
    album (the grid heads each month), so sort by date for that; the best stays first here for the cover."""
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = {r["id"]: r for r in db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error, favourite, rating, rotation,
               {live_paired('media')} AS paired
        FROM media WHERE id IN ({marks})""", ids)}
    return [rows[m] for m in ids if m in rows and not (rows[m]["kind"] == "video" and rows[m]["paired"])]


def album(db, album_id):
    """One year's album, columnar like albums.get_album: newest first."""
    y = _year(album_id)
    sc, years, seen = _candidates(db)
    people = Q._people(db, sorted(seen)) if seen else {}  # asked as albums() asks: one cached grouping for both
    rows = sorted(_rows(db, _pick(db, sc, years, seen, y, people)), key=lambda r: -(r["taken_ms"] or 0))
    d = columns(rows)
    d["album"] = {"id": album_id, "name": f"Best of {y}", "n": len(rows), "auto": True, "best": True}
    return d


def columns(rows):
    """The grid's columnar form of these rows (albums.get_album's shape), shared with people_albums."""
    return {
        "id": [r["id"] for r in rows], "h": [r["content_hash"] for r in rows],
        "t": [r["taken_ms"] // 1000 if r["taken_ms"] is not None else None for r in rows],
        "v": [1 if r["kind"] == "video" else 0 for r in rows],
        "d": [round(r["duration_s"]) if r["duration_s"] else 0 for r in rows],
        "ok": [1 if r["thumb_ok"] else (2 if r["error"] else 0) for r in rows],
        "l": [1 if r["paired"] else 0 for r in rows],
        "f": [r["favourite"] for r in rows], "r": [r["rating"] for r in rows], "ro": [r["rotation"] for r in rows],
    }


def _ids(ids):
    if not isinstance(ids, list) or not ids:
        raise AlbumError("nothing selected")
    try:
        return sorted({int(x) for x in ids})
    except (TypeError, ValueError):
        raise AlbumError("photo ids must be numbers") from None


def remove(db, album_id, ids):
    """Take these photos out of the Best of albums for good (the next best fills the gap). {removed, name, undo}."""
    y = _year(album_id)
    ids = _ids(ids)
    with db:
        n = 0
        for m in ids:
            n += db.execute("INSERT OR IGNORE INTO best_removed(media_id, at) SELECT id, ? FROM media WHERE id = ?",
                            (int(time.time()), m)).rowcount
    return {"removed": n, "name": f"Best of {y}", "undo": ids}


def restore(db, ids):
    """Undo remove: those photos may be picked again."""
    ids = _ids(ids)
    with db:
        db.execute(f"DELETE FROM best_removed WHERE media_id IN ({','.join('?' * len(ids))})", ids)
    return {"ok": True}
