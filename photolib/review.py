"""Read-only queries for the "Organised" view.

The view is for decisions still to make: only open ('proposed') proposals and their files. Approved events live
in Folders › organised (their records follow the files: proposals.follow). An approved trip still shows while a
later run added open events to it, as a read-only container (`container: true`).
Everything here is drawn from the proposal tables (1.2) and the preview cache.
Files trashed after the grouping run are left out, like everywhere else in the app.

  tree(db)                 every proposal with its own file count, flagged count and a cover
  items(db, under=PATH)    files of every proposal at PATH or below it (sectioned by proposal)
  items(db, check=True)    only files whose reason carries a "check" flag ("Needs a look")
  items(db, day=DAY)       files of the events of one day (the 1.3 check by eye)
"""
import json
import re

from . import covers
from .organize import VISIBLE, live_paired

CHECK = "instr(i.reason, ' · check') > 0"     # events: "… · check: WhatsApp", categories: "… · check"
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _live(alias):
    return VISIBLE.replace("rel_path", f"{alias}.rel_path")


def _pools(db):
    """{proposal id: [(score, hash)]}: each proposal's cover pool (covers.py), from visible thumbnailed files."""
    P = covers.Pools(covers.library_signals(db))
    for pid, h, t, kind, fav, rating, rel, fmt, w, hh, make, model in db.execute(f"""
            SELECT i.proposal_id, m.content_hash, m.taken_ms, m.kind, m.favourite, m.rating, m.rel_path, m.format,
                   m.width, m.height, m.camera_make, m.camera_model
            FROM proposal_item i JOIN media m ON m.id = i.media_id
            WHERE i.status = 'proposed' AND m.content_hash IS NOT NULL AND m.thumb_ok = 1 AND {_live('m')}
                  AND NOT (m.kind = 'video' AND {live_paired('m')})"""):
        P.add((pid,), h, t, kind, fav, rating, covers.rule_junk(rel, kind, fmt, w, hh, make, model))
    return P.result()


def tree(db):
    """Every proposal; `covers` is its cover pool best first (with scores `cs`, so the page can merge the pools
    of a folder's events), `cover` the best."""
    rows = db.execute(f"""
        SELECT p.id, p.key, p.parent_id, p.kind, p.path, p.name, p.place, p.t0, p.t1, p.status, p.edited, p.info,
               count(m.id) AS n, coalesce(sum(m.id IS NOT NULL AND {CHECK}), 0) AS chk
        FROM proposal p
        LEFT JOIN proposal_item i ON i.proposal_id = p.id AND i.status = 'proposed'
        LEFT JOIN media m ON m.id = i.media_id AND m.content_hash IS NOT NULL AND {_live('m')}
        WHERE p.status = 'proposed'
           OR (p.kind = 'trip' AND EXISTS (SELECT 1 FROM proposal c WHERE c.parent_id = p.id AND c.status = 'proposed'))
        GROUP BY p.id ORDER BY p.path""").fetchall()
    pools = _pools(db)
    out = [{
        "id": r["id"], "key": r["key"], "parent": r["parent_id"], "kind": r["kind"], "path": r["path"],
        "name": r["name"], "place": r["place"],
        "t0": r["t0"] // 1000 if r["t0"] is not None else None, "t1": r["t1"] // 1000 if r["t1"] is not None else None,
        "status": r["status"], "edited": r["edited"], "info": json.loads(r["info"]) if r["info"] else {},
        "n": r["n"], "check": r["chk"], "container": r["status"] != "proposed",
        "cover": pools[r["id"]][0][1] if pools.get(r["id"]) else None,
        "covers": [h for _, h in pools.get(r["id"], ())], "cs": [s for s, _ in pools.get(r["id"], ())],
    } for r in rows]
    from . import occasion_score
    occ = occasion_score.for_review(db, [p["key"] for p in out if p["kind"] in ("event", "trip")])
    for p in out:
        if p["key"] in occ:
            p["occasion"] = occ[p["key"]]
    approved = db.execute("SELECT count(*) FROM proposal WHERE status = 'approved' AND kind <> 'trip'").fetchone()[0]
    return {"p": out, "n": sum(p["n"] for p in out), "check": sum(p["check"] for p in out), "approved": approved}


def items(db, under=None, check=False, day=None):
    """Columnar like /api/timeline, plus p = proposal id of each file. Proposals in path order,
    files oldest first inside each one. Exactly one filter is used: day, then check, then under."""
    where, args = [], []
    if day is not None:
        if not DAY.match(day):
            raise ValueError("day must be YYYY-MM-DD")
        where.append("p.kind = 'event' AND p.key LIKE ?")
        args.append(f"event:{day}:%")
        order = "p.t0, p.id"
    elif check:
        where.append(CHECK)
        order = "p.path, p.id"
    else:
        under = (under or "").strip("/")
        if under:
            esc = under.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(p.path = ? OR p.path LIKE ? ESCAPE '\\')")
            args += [under, esc + "/%"]
        order = "p.path, p.id"
    rows = db.execute(f"""
        SELECT m.id, m.content_hash, m.taken_ms, m.kind, m.duration_s, m.thumb_ok, m.error, p.id,
               (m.kind = 'image' AND {live_paired('m')})
        FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id JOIN media m ON m.id = i.media_id
        WHERE i.status = 'proposed' AND m.content_hash IS NOT NULL AND {_live('m')}
              AND NOT (m.kind = 'video' AND {live_paired('m')})
              {''.join(' AND ' + w for w in where)}
        ORDER BY {order}, m.taken_ms IS NULL, m.taken_ms, m.rel_path""", args).fetchall()
    return {
        "id": [r[0] for r in rows], "h": [r[1] for r in rows],
        "t": [r[2] // 1000 if r[2] is not None else None for r in rows],
        "v": [1 if r[3] == "video" else 0 for r in rows],
        "d": [round(r[4]) if r[4] else 0 for r in rows],
        "ok": [1 if r[5] else (2 if r[6] else 0) for r in rows],
        "l": [1 if r[8] else 0 for r in rows],
        "p": [r[7] for r in rows],
    }


def of_media(db, mid):
    """Where a file is proposed to go, and why (for the viewer's info panel)."""
    r = db.execute("""SELECT p.path, p.kind, p.status, i.reason FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
                      WHERE i.media_id = ?""", (mid,)).fetchone()
    return dict(r) if r else None


def similar(db, under=None):
    """Sets of similar photos (near_dupes) inside one proposal, for "keep the best?".
    Photos only: a video's thumbnail is one frame, too weak to call two clips alike.
    Columnar like items(); p = set index into `sets`, each set's sharpest photo first (b = 1 marks it)."""
    where, args = "", []
    under = (under or "").strip("/")
    if under:
        esc = under.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where, args = "AND (p.path = ? OR p.path LIKE ? ESCAPE '\\')", [under, esc + "/%"]
    rows = db.execute(f"""
        SELECT m.id, m.content_hash, m.taken_ms, m.thumb_ok, m.error, p.id AS pid, p.path, n.group_id,
               coalesce(nh.sharp, 0) AS sharp, coalesce(m.width * m.height, 0) AS px, ({live_paired('m')}) AS live
        FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id JOIN media m ON m.id = i.media_id
        JOIN near_dupe_item n ON n.content_hash = m.content_hash
        LEFT JOIN near_dupe_hash nh ON nh.content_hash = m.content_hash
        WHERE i.status = 'proposed' AND m.kind = 'image' AND {_live('m')} {where}""", args).fetchall()
    by = {}
    for r in rows:
        by.setdefault((r["pid"], r["group_id"]), []).append(r)
    sets = [v for v in by.values() if len(v) >= 2]
    for v in sets:
        v.sort(key=lambda r: (-r["sharp"], -r["px"], r["taken_ms"] or 0, r["id"]))
    sets.sort(key=lambda v: (v[0]["path"], min(r["taken_ms"] or 0 for r in v)))
    out = {k: [] for k in ("id", "h", "t", "v", "d", "ok", "l", "p", "b")}
    for k, v in enumerate(sets):
        for j, r in enumerate(v):
            out["id"].append(r["id"]); out["h"].append(r["content_hash"])
            out["t"].append(r["taken_ms"] // 1000 if r["taken_ms"] is not None else None)
            out["v"].append(0); out["d"].append(0)
            out["ok"].append(1 if r["thumb_ok"] else (2 if r["error"] else 0))
            out["l"].append(1 if r["live"] else 0)
            out["p"].append(k); out["b"].append(1 if j == 0 else 0)
    out["sets"] = [{"pid": v[0]["pid"], "path": v[0]["path"], "n": len(v)} for v in sets]
    return out


def similar_counts(db):
    """{proposal id: number of similar-shot sets in it}."""
    D = similar(db)
    c = {}
    for s in D["sets"]:
        c[s["pid"]] = c.get(s["pid"], 0) + 1
    return c
