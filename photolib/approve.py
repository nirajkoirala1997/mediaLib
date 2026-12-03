"""Approve proposals: create the organised/ folders and move the originals into them.

Every file goes through organize.move(): journaled in move_log before the rename, never overwriting
(RENAME_EXCL), companions along (Live Photo .mov, RAW+JPEG, .xmp). One approval = one batch, so it undoes
as a whole. Files in hand-made folders (D8) are never moved, whatever a proposal says.

  scope   which open proposals: ids, everything under a path (year, trip, category), or one month
  preview what an approval would do (for the confirm dialog), without touching anything
  approve do it                     undo   put every file of one approval back, and the proposals reopen
"""
import json
import os
import re
import time
import uuid

from . import group, organize, proposals
from .paths import remove_if_empty, to_rel
from .organize import HANDMADE, LIB, VISIBLE, MoveError, check_folder, top_folder

ORG = f"{LIB}/organised"
COMPANION = "moved with its pair"
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class ApproveError(Exception):
    pass


def _ints(ids):
    if not isinstance(ids, list) or not ids or len(ids) > 20_000 or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise ApproveError("ids: a list of proposal ids")
    return ids


def _open_items(db, pid):
    return db.execute(f"""SELECT i.media_id, m.rel_path FROM proposal_item i JOIN media m ON m.id = i.media_id
                          WHERE i.proposal_id = ? AND i.status = 'proposed' AND {VISIBLE.replace('rel_path', 'm.rel_path')}
                          ORDER BY m.taken_ms, m.rel_path""", (pid,)).fetchall()


def scope(db, ids=None, under=None, month=None):
    """Proposal ids for one approval: explicit ids, every proposal under a path, or every event of a month."""
    if ids is not None:
        return _ints(ids)
    if under:
        if not isinstance(under, str):
            raise ApproveError("under: a path")
        esc = under.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return [r[0] for r in db.execute("""SELECT id FROM proposal WHERE status = 'proposed'
                                            AND (path = ? OR path LIKE ? ESCAPE '\\') ORDER BY path""", (under, esc + "/%"))]
    if month:
        if not isinstance(month, str) or not MONTH.match(month):
            raise ApproveError("month: YYYY-MM")
        return [r["id"] for r in db.execute("SELECT id, t0 FROM proposal WHERE status = 'proposed' AND kind = 'event' ORDER BY path")
                if r["t0"] is not None and group.local_day(r["t0"]).strftime("%Y-%m") == month]
    raise ApproveError("say what to approve: ids, under or month")


def _expand(db, pids):
    """A trip brings its open events; an event inside a trip brings the trip (its folder must exist).
    Returns proposal rows, trips first, each once."""
    # (id, asked): a trip that was asked for brings all its events; a trip pulled in by one event only
    # gets its folder, and its other days stay open.
    rows, todo = {}, [(p, True) for p in pids]
    while todo:
        pid, asked = todo.pop()
        if pid in rows and not asked:
            continue
        r = db.execute("SELECT * FROM proposal WHERE id = ?", (pid,)).fetchone()
        if r is None:
            raise ApproveError(f"no such proposal: {pid}")
        if pid in rows and r["kind"] != "trip":
            continue
        rows[pid] = r
        if r["kind"] == "trip" and asked:
            todo += [(c[0], True) for c in db.execute("SELECT id FROM proposal WHERE parent_id = ? AND status = 'proposed'", (pid,))]
        elif r["parent_id"]:
            todo.append((r["parent_id"], False))
    return sorted(rows.values(), key=lambda r: (r["kind"] != "trip", r["path"]))


def _dest(path):
    dest = f"{ORG}/{path}"
    try:
        check_folder(dest, must_exist=False)
    except MoveError as e:
        raise ApproveError(f"bad folder organised/{path}: {e}")
    return dest


def preview(db, pids):
    """What approving these would do. Touches nothing."""
    files, hand, folders, sources = 0, 0, [], {}
    for p in _expand(db, pids):
        if p["status"] != "proposed" and p["kind"] != "trip":
            continue
        _dest(p["path"])
        folders.append(p["path"])
        for it in (_open_items(db, p["id"]) if p["kind"] != "trip" else ()):
            top = top_folder(it["rel_path"])
            if top in HANDMADE:
                hand += 1
                continue
            files += 1
            sources[top or "?"] = sources.get(top or "?", 0) + 1
    return {"proposals": len(folders), "files": files, "handmade_skipped": hand, "folders": folders[:12],
            "more_folders": max(0, len(folders) - 12), "from": sources}


def _mkdirs(dest, made):
    """Create dest (and parents) inside the library, remembering which folders are new (for undo)."""
    missing, p = [], organize.VOLUME / dest
    while not p.exists():
        missing.append(p)
        p = p.parent
    os.makedirs(organize.VOLUME / dest, exist_ok=True)
    made += [to_rel(m, organize.VOLUME) for m in reversed(missing)]


def approve(db, pids):
    """Approve proposals: folders created, originals moved in, proposals marked approved. One batch to undo."""
    with organize._lock:
        rows = _expand(db, _ints(pids))
        if not any(r["status"] == "proposed" for r in rows):
            raise ApproveError("nothing open to approve")
        for r in rows:
            _dest(r["path"])                                       # every name checked before anything moves
        batch, now, made = uuid.uuid4().hex[:12], int(time.time() * 1000), []
        with db:
            db.execute("INSERT INTO approval(batch, at, state, pids, dirs, files, failed) VALUES (?,?, 'running', ?, '[]', 0, 0)",
                       (batch, now, json.dumps([r["id"] for r in rows])))
        moved, failed, renamed, hand, done = 0, [], [], 0, []
        for r in rows:
            if r["status"] != "proposed":
                continue
            dest = _dest(r["path"])
            _mkdirs(dest, made)
            if r["kind"] == "trip":
                done.append(r)
                continue
            ids = []
            for it in _open_items(db, r["id"]):
                if top_folder(it["rel_path"]) in HANDMADE:         # never move a hand-made folder's file (D8)
                    hand += 1
                else:
                    ids.append(it["media_id"])
            if not ids:
                continue
            res = organize.move(db, ids, dest, batch=batch, _locked=True, _follow=False)
            moved += res["moved"]
            failed += res["failed"]
            renamed += res["renamed"]
            done.append(r)
        # What actually moved, per destination folder (companions included).
        arrived = {}
        for m in db.execute("SELECT media_id, dst FROM move_log WHERE batch = ? AND state = 'done' AND media_id IS NOT NULL", (batch,)):
            arrived.setdefault(m["dst"].rsplit("/", 1)[0], []).append(m["media_id"])
        approved = 0
        with db:
            touched = set()
            for r in done:
                here = arrived.get(_dest(r["path"]), [])
                if r["kind"] != "trip" and not here:
                    continue
                for mid in here:
                    cur = db.execute("SELECT proposal_id FROM proposal_item WHERE media_id = ?", (mid,)).fetchone()
                    if cur is None:                                # a companion that wasn't proposed on its own
                        db.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (?,?,?, 'approved')",
                                   (mid, r["id"], COMPANION))
                    else:
                        if cur[0] != r["id"]:
                            touched.add(cur[0])
                        db.execute("UPDATE proposal_item SET proposal_id = ?, status = 'approved' WHERE media_id = ?", (r["id"], mid))
                # Files that didn't move (failed, hand-made) leave the proposal: the next grouping run proposes them again.
                db.execute("DELETE FROM proposal_item WHERE proposal_id = ? AND status = 'proposed'", (r["id"],))
                db.execute("UPDATE proposal SET status = 'approved', approved = ? WHERE id = ?", (now, r["id"]))
                approved += 1
            proposals._refresh(db, touched)                        # a companion's old proposal may now be empty
            db.execute("UPDATE approval SET state = 'done', dirs = ?, files = ?, failed = ? WHERE batch = ?",
                       (json.dumps(made), moved, len(failed), batch))
        return {"ok": True, "batch": batch, "approved": approved, "moved": moved, "failed": failed,
                "renamed": renamed, "handmade_skipped": hand}


def undo(db, batch):
    """Put every file of one approval back where it was; its proposals reopen; folders it made go if empty."""
    with organize._lock:
        a = db.execute("SELECT * FROM approval WHERE batch = ?", (batch,)).fetchone() if isinstance(batch, str) else None
        if a is None or a["state"] != "done":
            raise ApproveError("no such approval to undo")
        res = organize.undo(db, batch, _locked=True, _follow=False, skip_moved=True)   # photos moved since stay put
        pids = json.loads(a["pids"])
        with db:
            for pid in pids:
                p = db.execute("SELECT kind, path FROM proposal WHERE id = ?", (pid,)).fetchone()
                if p is None or p["kind"] == "trip":
                    continue
                inside = _dest(p["path"]) + "/"
                for it in db.execute("""SELECT i.media_id, i.reason, m.rel_path FROM proposal_item i JOIN media m ON m.id = i.media_id
                                        WHERE i.proposal_id = ? AND i.status = 'approved'""", (pid,)).fetchall():
                    if it["rel_path"].startswith(inside):
                        continue                                   # still there (its undo failed)
                    if it["reason"] == COMPANION:                  # only came along with its pair: not proposed on its own
                        db.execute("DELETE FROM proposal_item WHERE media_id = ?", (it["media_id"],))
                    else:                                          # back at its old place
                        db.execute("UPDATE proposal_item SET status = 'proposed' WHERE media_id = ?", (it["media_id"],))
                if not db.execute("SELECT 1 FROM proposal_item WHERE proposal_id = ? AND status = 'approved'", (pid,)).fetchone():
                    db.execute("UPDATE proposal SET status = 'proposed', approved = NULL WHERE id = ?", (pid,))
            for pid in pids:                                       # trips reopen once none of their events is approved
                db.execute("""UPDATE proposal SET status = 'proposed', approved = NULL WHERE id = ? AND kind = 'trip'
                              AND NOT EXISTS (SELECT 1 FROM proposal c WHERE c.parent_id = proposal.id AND c.status = 'approved')""", (pid,))
            db.execute("UPDATE approval SET state = ? WHERE batch = ?", ("undone" if not res["failed"] else "partly undone", batch))
        # Folders this approval created, deepest first, only if empty (Finder / Explorer litter aside). Never a file.
        for rel in reversed(json.loads(a["dirs"])):
            d = organize.VOLUME / rel
            remove_if_empty(d)
        return {"ok": True, "undone": res["undone"], "failed": res["failed"], "moved_since": res["moved_since"]}


def recent(db, limit=20):
    """Latest approvals, with the folders of their events (paths, relative to organised/) for the Undo strip."""
    out = []
    for r in db.execute("SELECT batch, at, state, pids, files, failed FROM approval ORDER BY at DESC LIMIT ?", (limit,)):
        pids = json.loads(r["pids"])
        paths = sorted({p[0] for k in range(0, len(pids), 900) for p in db.execute(
            f"SELECT path FROM proposal WHERE kind <> 'trip' AND id IN ({','.join('?' * len(pids[k:k + 900]))})", pids[k:k + 900])})
        out.append(dict(r) | {"pids": pids, "paths": paths})
    return out
