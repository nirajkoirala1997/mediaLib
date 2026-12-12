"""Virtual albums across folders using `collection` and `collection_media`.

Albums never move, rename, or delete files on disk.
Cover and order (P3.2): collection.cover_hash is the chosen cover (a content hash, so any copy of the photo will
do); when NULL, or that photo has left the album or is hidden, the default cover (newest photo) is used.
collection.sort is NULL (newest first), 'oldest' or 'custom'; custom follows collection_media.position, and
photos added later (no position) come after the ordered ones, newest first.
"""
from .organize import VISIBLE, live_paired

_VIS_M = VISIBLE.replace("rel_path", "m.rel_path")


class AlbumError(ValueError):
    pass


SORTS = {"newest": None, "oldest": "oldest", "custom": "custom"}
_ORDER = {
    None: "taken_ms IS NULL, taken_ms DESC, rel_path",
    "oldest": "taken_ms IS NULL, taken_ms, rel_path",
    "custom": "pos IS NULL, pos, taken_ms IS NULL, taken_ms DESC, rel_path",
}


def _clean_name(name):
    if not isinstance(name, str):
        raise AlbumError("album name is required")
    s = " ".join(name.split())
    if not s:
        raise AlbumError("album name cannot be empty")
    if len(s) > 120:
        raise AlbumError("album name is too long")
    return s


def _ints(ids):
    if not isinstance(ids, list) or not ids:
        raise AlbumError("nothing selected")
    if len(ids) > 50_000:
        raise AlbumError("too many items")
    out, seen = [], set()
    for raw in ids:
        if isinstance(raw, bool):
            raise AlbumError("bad ids")
        try:
            v = int(raw)
        except (TypeError, ValueError) as e:
            raise AlbumError("bad ids") from e
        if v <= 0:
            raise AlbumError("bad ids")
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _require_album(db, album_id):
    if isinstance(album_id, bool):
        raise AlbumError("bad album id")
    try:
        aid = int(album_id)
    except (TypeError, ValueError) as e:
        raise AlbumError("bad album id") from e
    row = db.execute("SELECT id, name, cover_hash, sort FROM collection WHERE id = ? AND kind = 'album'", (aid,)).fetchone()
    if row is None:
        raise LookupError("album not found")
    return row


def _album_count(db, album_id):
    return db.execute(f"""
        SELECT count(DISTINCT m.content_hash)
        FROM collection_media cm
        JOIN media m ON m.id = cm.media_id
        WHERE cm.collection_id = ? AND m.content_hash IS NOT NULL AND {_VIS_M}
          AND NOT (m.kind = 'video' AND {live_paired('m')})""", (album_id,)).fetchone()[0]


def list_albums(db):
    """Return every album with its unique live count, cover hash, and date range."""
    cols = db.execute("SELECT id, name, cover_hash FROM collection WHERE kind = 'album' ORDER BY lower(name), id").fetchall()
    if not cols:
        return {"albums": []}

    rows = db.execute(f"""
        SELECT cm.collection_id, m.content_hash, m.taken_ms, m.kind, m.thumb_ok
        FROM collection_media cm
        JOIN collection c ON c.id = cm.collection_id AND c.kind = 'album'
        JOIN media m ON m.id = cm.media_id
        WHERE m.content_hash IS NOT NULL AND {_VIS_M}
          AND NOT (m.kind = 'video' AND {live_paired('m')})
        ORDER BY m.kind = 'video', m.thumb_ok DESC, m.taken_ms IS NULL, m.taken_ms DESC, m.rel_path""").fetchall()

    info = {c["id"]: {"seen": set(), "cover": None, "t0": None, "t1": None} for c in cols}
    for r in rows:
        b = info.get(r["collection_id"])
        if b is None:
            continue
        h = r["content_hash"]
        if h not in b["seen"]:
            b["seen"].add(h)
            if b["cover"] is None:
                b["cover"] = h
        ms = r["taken_ms"]
        if ms is not None:
            sec = ms // 1000
            b["t0"] = sec if b["t0"] is None or sec < b["t0"] else b["t0"]
            b["t1"] = sec if b["t1"] is None or sec > b["t1"] else b["t1"]

    return {
        "albums": [{
            "id": c["id"],
            "name": c["name"],
            "n": len(info[c["id"]]["seen"]),
            "cover": c["cover_hash"] if c["cover_hash"] in info[c["id"]]["seen"] else info[c["id"]]["cover"],
            "t0": info[c["id"]]["t0"],
            "t1": info[c["id"]]["t1"],
        } for c in cols],
    }


def _rows(db, aid, sort):
    """The album's tiles in its order: one per content hash, paired Live Photo videos left out."""
    return db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error,
               paired, favourite, rating, rotation FROM (
          SELECT m.*, {live_paired('m')} AS paired,
                 min(cm.position) OVER (PARTITION BY m.content_hash) AS pos,
                 row_number() OVER (PARTITION BY m.content_hash ORDER BY m.rel_path) AS rn
          FROM collection_media cm
          JOIN media m ON m.id = cm.media_id
          WHERE cm.collection_id = ? AND m.content_hash IS NOT NULL AND {_VIS_M}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired)
        ORDER BY {_ORDER.get(sort, _ORDER[None])}""", (aid,)).fetchall()


def _default_cover(db, aid):
    """The cover list_albums() picks when none is chosen: the newest photo with a thumbnail (videos last)."""
    r = db.execute(f"""
        SELECT m.content_hash FROM collection_media cm JOIN media m ON m.id = cm.media_id
        WHERE cm.collection_id = ? AND m.content_hash IS NOT NULL AND {_VIS_M}
          AND NOT (m.kind = 'video' AND {live_paired('m')})
        ORDER BY m.kind = 'video', m.thumb_ok DESC, m.taken_ms IS NULL, m.taken_ms DESC, m.rel_path LIMIT 1""",
                   (aid,)).fetchone()
    return r[0] if r else None


def set_cover(db, album_id, media_id):
    """Make this photo the album's cover; media_id None goes back to the default. The photo must be in the album
    and visible (a hidden id answers like one that isn't there)."""
    a = _require_album(db, album_id)
    h = None
    if media_id is not None:
        mid = _ints([media_id])[0]
        r = db.execute(f"""
            SELECT m.content_hash FROM media m
            WHERE m.id = ? AND m.content_hash IS NOT NULL AND {_VIS_M} AND EXISTS (
                SELECT 1 FROM collection_media cm JOIN media x ON x.id = cm.media_id
                WHERE cm.collection_id = ? AND x.content_hash = m.content_hash)""", (mid, a["id"])).fetchone()
        if r is None:
            raise AlbumError("that photo isn't in this album")
        h = r[0]
    with db:
        db.execute("UPDATE collection SET cover_hash = ? WHERE id = ?", (h, a["id"]))
    return {"ok": True, "id": a["id"], "cover": h or _default_cover(db, a["id"]), "cover_set": h is not None}


def set_sort(db, album_id, sort):
    """newest | oldest | custom. The first switch to custom keeps the order on screen (positions filled from it);
    later switches back to custom bring back the order you made, with photos added since after it."""
    a = _require_album(db, album_id)
    if sort not in SORTS:
        raise AlbumError("sort must be newest, oldest or custom")
    with db:
        if sort == "custom":
            placed = db.execute("SELECT 1 FROM collection_media WHERE collection_id = ? AND position IS NOT NULL LIMIT 1",
                                (a["id"],)).fetchone()
            if not placed:                    # never ordered: start from what's on screen; otherwise keep the old order
                order = [r["content_hash"] for r in _rows(db, a["id"], "custom" if a["sort"] == "custom" else a["sort"])]
                _place(db, a["id"], order)
        db.execute("UPDATE collection SET sort = ? WHERE id = ?", (SORTS[sort], a["id"]))
    return {"ok": True, "id": a["id"], "sort": sort}


def _place(db, aid, hashes):
    """position = index in `hashes` for every link of those content hashes in the album."""
    db.executemany("""UPDATE collection_media SET position = ? WHERE collection_id = ? AND media_id IN (
                          SELECT id FROM media WHERE content_hash = ?)""",
                   [(i, aid, h) for i, h in enumerate(hashes)])


def reorder(db, album_id, ids):
    """Custom order (sets sort to custom): `ids` is the album's tiles in the new order. Tiles left out (hidden,
    added meanwhile) keep their relative order after the ones given."""
    a = _require_album(db, album_id)
    want = _ints(ids)
    rows = _rows(db, a["id"], a["sort"] if a["sort"] else None)
    by_id = {r["id"]: r["content_hash"] for r in rows}
    order = list(dict.fromkeys(by_id[i] for i in want if i in by_id))
    if not order:
        raise AlbumError("none of those are in this album")
    seen = set(order)
    order += [r["content_hash"] for r in rows if r["content_hash"] not in seen]
    with db:
        _place(db, a["id"], order)
        db.execute("UPDATE collection SET sort = 'custom' WHERE id = ?", (a["id"],))
    return {"ok": True, "id": a["id"], "sort": "custom", "n": len(order)}


def get_album(db, album_id):
    """Columnar live photos in one album (newest first, deduped, paired .mov hidden)."""
    a = _require_album(db, album_id)
    rows = _rows(db, a["id"], a["sort"])
    hashes = {r["content_hash"] for r in rows}
    cover = a["cover_hash"] if a["cover_hash"] in hashes else None
    return {
        "album": {"id": a["id"], "name": a["name"], "n": len(rows), "sort": a["sort"] or "newest",
                  "cover": cover or _default_cover(db, a["id"]), "cover_set": cover is not None},
        "id": [r["id"] for r in rows],
        "h": [r["content_hash"] for r in rows],
        "t": [r["taken_ms"] // 1000 if r["taken_ms"] is not None else None for r in rows],
        "v": [1 if r["kind"] == "video" else 0 for r in rows],
        "d": [round(r["duration_s"]) if r["duration_s"] else 0 for r in rows],
        "ok": [1 if r["thumb_ok"] else (2 if r["error"] else 0) for r in rows],
        "l": [1 if r["paired"] else 0 for r in rows],
        "f": [r["favourite"] for r in rows],
        "r": [r["rating"] for r in rows],
        "ro": [r["rotation"] for r in rows],
    }


def create_album(db, name, ids=None):
    """Create a virtual album, optionally seeding it with `ids`."""
    clean = _clean_name(name)
    valid_ids = []
    if ids is not None:
        if not isinstance(ids, list):
            raise AlbumError("ids must be a list")
        if ids:
            cand = _ints(ids)
            marks = ",".join("?" * len(cand))
            valid_ids = [r[0] for r in db.execute(
                f"SELECT id FROM media WHERE id IN ({marks}) AND {VISIBLE}", cand)]
            if not valid_ids:
                raise AlbumError("no live media selected")
    with db:
        cid = db.execute("INSERT INTO collection(name, kind) VALUES (?, 'album')", (clean,)).lastrowid
        if valid_ids:
            db.executemany("INSERT OR IGNORE INTO collection_media(collection_id, media_id) VALUES (?, ?)",
                           [(cid, mid) for mid in valid_ids])
    return {"ok": True, "id": cid, "name": clean, "added": len(valid_ids)}


def rename_album(db, album_id, name):
    clean = _clean_name(name)
    a = _require_album(db, album_id)
    with db:
        db.execute("UPDATE collection SET name = ? WHERE id = ? AND kind = 'album'", (clean, a["id"]))
    return {"ok": True, "id": a["id"], "name": clean}


def add_items(db, album_id, ids):
    a = _require_album(db, album_id)
    want = _ints(ids)
    marks = ",".join("?" * len(want))
    live_ids = [r[0] for r in db.execute(f"SELECT id FROM media WHERE id IN ({marks}) AND {VISIBLE}", want)]
    if not live_ids:
        raise AlbumError("no live media selected")
    with db:
        before = db.total_changes
        db.executemany("INSERT OR IGNORE INTO collection_media(collection_id, media_id) VALUES (?, ?)",
                       [(a["id"], mid) for mid in live_ids])
        added = db.total_changes - before
    return {"ok": True, "id": a["id"], "name": a["name"], "added": added, "n": _album_count(db, a["id"])}


def remove_items(db, album_id, ids):
    a = _require_album(db, album_id)
    # Only items you can see: a hidden item keeps its albums (D5), and an id that is hidden answers like one
    # that does not exist (removed 0), so this can't be used to find or change hidden items.
    cand = _ints(ids)
    want = [r[0] for r in db.execute(
        f"SELECT id FROM media WHERE id IN ({','.join('?' * len(cand))}) AND {VISIBLE}", cand)] or [0]
    marks = ",".join("?" * len(want))
    # Removing a tile also removes duplicate paths of that content hash from this album so it never lingers.
    hashes = [r[0] for r in db.execute(
        f"SELECT DISTINCT content_hash FROM media WHERE id IN ({marks}) AND content_hash IS NOT NULL", want)]
    with db:
        if hashes:
            hmarks = ",".join("?" * len(hashes))
            cur = db.execute(f"""
                DELETE FROM collection_media
                WHERE collection_id = ?
                  AND (media_id IN ({marks})
                       OR media_id IN (SELECT id FROM media WHERE content_hash IN ({hmarks}) AND {VISIBLE}))""",
                             [a["id"], *want, *hashes])
        else:
            cur = db.execute(f"DELETE FROM collection_media WHERE collection_id = ? AND media_id IN ({marks})",
                             [a["id"], *want])
        removed = cur.rowcount
    return {"ok": True, "id": a["id"], "name": a["name"], "removed": removed, "n": _album_count(db, a["id"])}


def delete_album(db, album_id):
    """Delete an album entry and its membership links only; never deletes media or files."""
    a = _require_album(db, album_id)
    with db:
        links = db.execute("DELETE FROM collection_media WHERE collection_id = ?", (a["id"],)).rowcount
        db.execute("DELETE FROM collection WHERE id = ? AND kind = 'album'", (a["id"],))
    return {"ok": True, "id": a["id"], "name": a["name"], "removed_links": links}
