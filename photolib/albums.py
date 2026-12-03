"""Virtual albums across folders using `collection` and `collection_media`.

Albums never move, rename, or delete files on disk.
"""
from .organize import VISIBLE, live_paired

_VIS_M = VISIBLE.replace("rel_path", "m.rel_path")


class AlbumError(ValueError):
    pass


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
    row = db.execute("SELECT id, name FROM collection WHERE id = ? AND kind = 'album'", (aid,)).fetchone()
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
    cols = db.execute("SELECT id, name FROM collection WHERE kind = 'album' ORDER BY lower(name), id").fetchall()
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
            "cover": info[c["id"]]["cover"],
            "t0": info[c["id"]]["t0"],
            "t1": info[c["id"]]["t1"],
        } for c in cols],
    }


def get_album(db, album_id):
    """Columnar live photos in one album (newest first, deduped, paired .mov hidden)."""
    a = _require_album(db, album_id)
    rows = db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error,
               paired, favourite, rating, rotation FROM (
          SELECT m.*, {live_paired('m')} AS paired,
                 row_number() OVER (PARTITION BY m.content_hash ORDER BY m.rel_path) AS rn
          FROM collection_media cm
          JOIN media m ON m.id = cm.media_id
          WHERE cm.collection_id = ? AND m.content_hash IS NOT NULL AND {_VIS_M}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired)
        ORDER BY taken_ms IS NULL, taken_ms DESC, rel_path""", (a["id"],)).fetchall()
    return {
        "album": {"id": a["id"], "name": a["name"], "n": len(rows)},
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
