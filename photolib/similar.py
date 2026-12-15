"""Library-wide similar photos (plan P2.2): every near-duplicate set (near_dupes.py) among the photos you can see,
not just the ones in an Organise proposal (review.similar), and a compare view for one set.

  GET /api/similar[?gid=N]     sets (or the one set N), newest first, each set's sharpest photo first (b = 1),
                               columnar like review.similar; sets you chose to keep whole are left out (unless asked for by id)
  GET /api/similar?gids=1      only the group ids of those sets, in the same order: Clean up steps through them
  GET /api/similar/<group id>  one set with what the compare view shows: size, resolution, sharpness, face score, folder
  POST /api/similar/keep       {ids} "Keep all": these photos are no set to sort; {undo: keep id} takes it back

Photos only: a video's thumbnail is one frame, too weak to call two clips alike. Nothing here deletes anything:
the page sends the ones you don't keep to POST /api/trash (organize.trash: companions ride along, hand-made folders
need confirming).
"""
import posixpath
import time

from . import face_quality
from .organize import VISIBLE, live_paired


def _live(alias):
    return VISIBLE.replace("rel_path", f"{alias}.rel_path")


def _rows(db, gid=None):
    where, args = ("AND n.group_id = ?", [gid]) if gid is not None else ("", [])
    return db.execute(f"""
        SELECT m.id, m.content_hash, m.rel_path, m.taken_ms, m.thumb_ok, m.error, m.size, m.width, m.height, m.format,
               m.favourite, m.rating, n.group_id, coalesce(nh.sharp, 0) AS sharp,
               coalesce(m.width * m.height, 0) AS px, ({live_paired('m')}) AS live
        FROM near_dupe_item n JOIN media m ON m.content_hash = n.content_hash
        LEFT JOIN near_dupe_hash nh ON nh.content_hash = m.content_hash
        WHERE m.kind = 'image' AND {_live('m')} {where}""", args).fetchall()


def _sets(rows):
    """[[row, ...], ...]: sets of two or more, sharpest (then biggest, then earliest) first; newest set first.
    One file can be listed twice when two copies share a content hash: keep one row per media id."""
    by = {}
    for r in rows:
        by.setdefault(r["group_id"], {})[r["id"]] = r
    sets = [list(v.values()) for v in by.values() if len(v) >= 2]
    for v in sets:
        v.sort(key=lambda r: (-r["sharp"], -r["px"], r["taken_ms"] or 0, r["id"]))
    sets.sort(key=lambda v: (-max(r["taken_ms"] or 0 for r in v), v[0]["group_id"]))
    return sets


def _settled(db):
    """is_settled(set): one "Keep all" decision covers every photo of it."""
    by = {}
    for k, h in db.execute("SELECT keep_id, content_hash FROM similar_keep"):
        by.setdefault(h, set()).add(k)
    return lambda v: bool(by) and bool(set.intersection(*(by.get(r["content_hash"], set()) for r in v)))


def open_sets(db):
    done = _settled(db)
    return [v for v in _sets(_rows(db)) if not done(v)]


def open_gids(db):
    return [v[0]["group_id"] for v in open_sets(db)]


def keep(db, ids):
    """Remember that these photos (a whole set, as the page showed it) all stay."""
    hashes = {r[0] for i in set(ids) for r in db.execute(
        f"SELECT content_hash FROM media WHERE id = ? AND content_hash IS NOT NULL AND {VISIBLE}", (i,))}
    if len(set(ids)) < 2 or not hashes:
        raise ValueError("ids: the photos of one set")
    with db:
        k = db.execute("SELECT coalesce(max(keep_id), 0) + 1 FROM similar_keep").fetchone()[0]
        db.executemany("INSERT INTO similar_keep(keep_id, content_hash, at) VALUES (?, ?, ?)",
                       [(k, h, int(time.time() * 1000)) for h in hashes])
    return {"keep": k}


def unkeep(db, keep_id):
    with db:
        return {"undone": db.execute("DELETE FROM similar_keep WHERE keep_id = ?", (keep_id,)).rowcount}


def all_sets(db, gid=None):
    """Every similar set the library holds (or only set `gid`). Columnar like review.similar(): p = set index into
    `sets`."""
    sets = _sets(_rows(db, gid)) if gid is not None else open_sets(db)
    out = {k: [] for k in ("id", "h", "t", "v", "d", "ok", "l", "p", "b")}
    for k, v in enumerate(sets):
        for j, r in enumerate(v):
            out["id"].append(r["id"]); out["h"].append(r["content_hash"])
            out["t"].append(r["taken_ms"] // 1000 if r["taken_ms"] is not None else None)
            out["v"].append(0); out["d"].append(0)
            out["ok"].append(1 if r["thumb_ok"] else (2 if r["error"] else 0))
            out["l"].append(1 if r["live"] else 0)
            out["p"].append(k); out["b"].append(1 if j == 0 else 0)
    out["sets"] = [{"gid": v[0]["group_id"], "path": posixpath.dirname(v[0]["rel_path"]), "n": len(v)} for v in sets]
    return out


def one_set(db, gid):
    """The set `gid` for the compare view, sharpest first, or None when it has fewer than two visible photos.
    face: face_quality's score (eyes open, sharp faces, smiles), None when the photo has no measured faces."""
    sets = _sets(_rows(db, gid))
    if not sets:
        return None
    sc = face_quality.scores(db)
    return {"gid": gid, "items": [{
        "id": r["id"], "h": r["content_hash"], "path": r["rel_path"], "folder": posixpath.dirname(r["rel_path"]),
        "name": posixpath.basename(r["rel_path"]),
        "t": r["taken_ms"] // 1000 if r["taken_ms"] is not None else None,
        "w": r["width"], "hgt": r["height"], "size": r["size"], "format": r["format"],
        "sharp": round(r["sharp"], 1) if r["sharp"] else None,
        "face": round(sc[r["id"]][0], 2) if r["id"] in sc else None,
        "live": 1 if r["live"] else 0, "fav": 1 if r["favourite"] else 0, "rating": r["rating"] or 0,
        "ok": 1 if r["thumb_ok"] else (2 if r["error"] else 0), "best": 1 if j == 0 else 0,
    } for j, r in enumerate(sets[0])]}
