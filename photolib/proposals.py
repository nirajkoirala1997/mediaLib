"""Proposal storage for organised/.

The grouping steps (1.3 time/place, 1.4 categories, 1.5 Claude names) produce a list of groups and
hand it to replace(). Review and approval (1.6) read and change what is stored here.

Rules:
  * replace() is one transaction: the previous 'proposed' proposals and their items go, the new run comes in.
  * 'approved' proposals and items are never changed or deleted, and their files are never proposed again.
  * A name or place you edited (edited=1) carries over to the new proposal with the same key.
  * Trashed files are never proposed.
  * Approving an event inside a trip must approve the trip too (1.6): its folder then exists on disk,
    and later runs attach the trip's remaining events to that approved trip instead of a new one.
  * Review edits (1.6b: rename, change place, move, leave out, merge, split) apply to the open proposals at once
    and are kept in review_override / review_pin / review_group, so every later run applies them again.

  ./run.command photolib.proposals stats
"""
import json
import re
import time
import uuid

from .organize import LIB, VISIBLE
from .paths import check_new_name

KINDS = {"event", "trip", "category"}


class ProposalError(Exception):
    pass


def _check(groups):
    keys = set()
    for g in groups:
        if g.get("kind") not in KINDS:
            raise ProposalError(f"bad kind: {g.get('kind')!r}")
        if not g.get("key") or not g.get("path"):
            raise ProposalError("every proposal needs a key and a path")
        if g["key"] in keys:
            raise ProposalError(f"duplicate key in run: {g['key']}")
        keys.add(g["key"])
    for g in groups:
        if g.get("parent") is not None and g["parent"] not in keys:
            raise ProposalError(f"{g['key']}: parent {g['parent']!r} is not in this run")


def replace(db, groups):
    """Replace every open proposal with `groups`, a list of dicts:
         {key, kind, path, name?, place?, t0?, t1?, parent?: key of a trip in this run,
          info?: dict (stored as JSON), items: [(media_id, reason), ...]}
    Returns {run, proposals, items, kept_approved, skipped_locked, carried_edits}."""
    _check(groups)
    groups = _apply_review(db, groups)
    run, now = uuid.uuid4().hex[:12], int(time.time() * 1000)
    with db:                                            # all or nothing
        locked = {r[0] for r in db.execute("SELECT media_id FROM proposal_item WHERE status = 'approved'")}
        live = {r[0] for r in db.execute(f"SELECT id FROM media WHERE {VISIBLE}")}
        edits = {r["key"]: (r["name"], r["place"]) for r in db.execute(
            "SELECT key, name, place FROM proposal WHERE status = 'proposed' AND edited = 1")}
        db.execute("DELETE FROM review_stash")
        db.execute("""DELETE FROM proposal_item WHERE status <> 'approved'
                      AND proposal_id IN (SELECT id FROM proposal WHERE status = 'proposed')""")
        db.execute("""DELETE FROM proposal WHERE status = 'proposed'
                      AND NOT EXISTS (SELECT 1 FROM proposal_item i WHERE i.proposal_id = proposal.id)
                      AND NOT EXISTS (SELECT 1 FROM proposal c WHERE c.parent_id = proposal.id AND c.status = 'approved')""")
        left = db.execute("SELECT count(*) FROM proposal WHERE status = 'proposed'").fetchone()[0]
        if left:                                        # would mean an approved item under an open proposal
            raise ProposalError(f"{left} open proposals still hold approved items or children")

        seen, skipped, n_items, carried = set(), 0, 0, 0
        # Keep only files that are live, not already approved, and not claimed twice in this run.
        kept = {}
        for g in groups:
            items = []
            for mid, reason in g.get("items", ()):
                mid = int(mid)
                if mid in locked or mid not in live:
                    skipped += 1
                elif mid in seen:
                    raise ProposalError(f"media {mid} is in two proposals of this run")
                else:
                    seen.add(mid)
                    items.append((mid, reason))
            kept[g["key"]] = items
        # Trips only survive if one of their events does; events and categories need files.
        has_child = {g["parent"] for g in groups if g.get("parent") is not None and kept[g["key"]]}
        # A trip already approved (its folder exists) keeps receiving its later events.
        approved_trips = {r["key"]: r["id"] for r in db.execute(
            "SELECT key, id FROM proposal WHERE status = 'approved' AND kind = 'trip'")}
        ids = {}
        for g in sorted(groups, key=lambda g: g.get("parent") is not None):   # parents first
            if not kept[g["key"]] and g["key"] not in has_child:
                continue
            if g["kind"] == "trip" and g["key"] in approved_trips:
                ids[g["key"]] = approved_trips[g["key"]]
                continue
            name, place = g.get("name"), g.get("place")
            edited = 1 if g.get("edited") else 0
            carried += edited
            if g["key"] in edits and not edited:
                name, place = edits[g["key"]]
                edited, carried = 1, carried + 1
            ids[g["key"]] = db.execute("""
                INSERT INTO proposal(key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
                VALUES (?,?,?,?,?,?,?,?, 'proposed', ?,?,?,?)""",
                (g["key"], ids.get(g.get("parent")), g["kind"], g["path"], name, place,
                 g.get("t0"), g.get("t1"), edited, run, json.dumps(g["info"]) if g.get("info") else None, now)).lastrowid
            db.executemany("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (?,?,?, 'proposed')",
                           [(mid, ids[g["key"]], reason) for mid, reason in kept[g["key"]]])
            n_items += len(kept[g["key"]])
        kept_approved = db.execute("SELECT count(*) FROM proposal WHERE status = 'approved'").fetchone()[0]
    return {"run": run, "proposals": len(ids), "items": n_items, "kept_approved": kept_approved,
            "skipped_locked": skipped, "carried_edits": carried}


# ---------- review edits ----------

MOVED = "moved by you"


def _now():
    return int(time.time() * 1000)


def _apply_review(db, groups):
    """Apply stored review edits to a fresh grouping run (a list of groups, not yet stored)."""
    groups = [dict(g, items=list(g.get("items", ()))) for g in groups]
    by_key = {g["key"]: g for g in groups}
    # Events made by hand (split) come back even though the grouping doesn't make them.
    for r in db.execute("SELECT key, kind, folder, path, parent_key, place FROM review_group ORDER BY created"):
        if r["key"] in by_key:
            continue
        parent = r["parent_key"] if r["parent_key"] in by_key else None
        g = {"key": r["key"], "kind": r["kind"], "path": r["path"], "folder": r["folder"], "place": r["place"],
             "parent": parent, "info": {"made_by_you": True}, "items": []}
        groups.append(g)
        by_key[g["key"]] = g
    # Photos you moved or left out: taken from wherever the grouping put them.
    pins = {r["media_id"]: (r["action"], r["target_key"]) for r in db.execute("SELECT * FROM review_pin")}
    if pins:
        touched = set()
        for g in groups:
            before = len(g["items"])
            g["items"] = [(m, why) for m, why in g["items"]
                          if not (int(m) in pins and (pins[int(m)][0] == "out" or pins[int(m)][1] in by_key))]
            if len(g["items"]) != before:
                touched.add(g["key"])
        for mid, (action, target) in pins.items():
            if action == "to" and target in by_key:
                by_key[target]["items"].append((mid, MOVED))
                touched.add(target)
        _retime(db, [by_key[k] for k in touched])
    # Renamed folders and changed places.
    for r in db.execute("SELECT key, folder, place FROM review_override"):
        g = by_key.get(r["key"])
        if g is None:
            continue
        if r["folder"]:
            g["folder"] = g["name"] = r["folder"]
        if r["place"]:
            g["place"] = r["place"]
        g["edited"] = True
    # Paths: a renamed trip carries its events along. Parents first; same path twice gets " 2".
    used, paths = set(), {}
    for g in sorted(groups, key=lambda g: g.get("parent") is not None):
        last = g.get("folder") or g["path"].rsplit("/", 1)[-1]
        base = paths.get(g.get("parent")) or (g["path"].rsplit("/", 1)[0] if "/" in g["path"] else "")
        path = f"{base}/{last}" if base else last
        p, k = path, 2
        while p.lower() in used:
            p, k = f"{path} {k}", k + 1
        used.add(p.lower())
        g["path"] = paths[g["key"]] = p
    return groups


def _retime(db, groups):
    """t0/t1 of groups whose files changed, from the files' dates."""
    for g in groups:
        ids = [int(m) for m, _ in g["items"]]
        if not ids:
            continue
        t0, t1 = db.execute(f"SELECT min(taken_ms), max(taken_ms) FROM media WHERE id IN ({','.join('?' * len(ids))})",
                            ids).fetchone()
        if t0 is not None:
            g["t0"], g["t1"] = t0, t1


def _folder_name(s):
    if not isinstance(s, str):
        raise ProposalError("folder name required")
    try:
        return check_new_name(re.sub(r"\s+", " ", s), max_len=120)
    except ValueError as e:
        raise ProposalError(f"folder name: {e}") from None


def _open(db, pid):
    r = db.execute("SELECT * FROM proposal WHERE id = ?", (pid,)).fetchone() if isinstance(pid, int) else None
    if r is None:
        raise ProposalError("no such proposal")
    if r["status"] != "proposed":
        raise ProposalError("approved folders can't be changed here")
    return r


def _refresh(db, pids):
    """After files moved: fix t0/t1, then drop open proposals left empty (and trips left without events)."""
    for pid in pids:
        db.execute("""UPDATE proposal SET
                        t0 = (SELECT min(m.taken_ms) FROM proposal_item i JOIN media m ON m.id = i.media_id WHERE i.proposal_id = proposal.id),
                        t1 = (SELECT max(m.taken_ms) FROM proposal_item i JOIN media m ON m.id = i.media_id WHERE i.proposal_id = proposal.id)
                      WHERE id = ? AND kind <> 'trip'""", (pid,))
    for cond in ("""kind <> 'trip' AND NOT EXISTS (SELECT 1 FROM proposal_item i WHERE i.proposal_id = proposal.id)""",
                 """kind = 'trip' AND NOT EXISTS (SELECT 1 FROM proposal c WHERE c.parent_id = proposal.id)"""):
        gone = db.execute(f"SELECT * FROM proposal WHERE status = 'proposed' AND {cond}").fetchall()
        for r in gone:                                  # kept, so "put back" can bring the folder back
            parent = db.execute("SELECT key FROM proposal WHERE id = ?", (r["parent_id"],)).fetchone() if r["parent_id"] else None
            db.execute("INSERT OR REPLACE INTO review_stash(key, parent_key, row) VALUES (?,?,?)",
                       (r["key"], parent[0] if parent else None, json.dumps(dict(r))))
        db.execute(f"DELETE FROM proposal WHERE status = 'proposed' AND {cond}")


def _revive(db, key):
    """Id of the open proposal with this key, brought back from review_stash if an edit emptied it."""
    if not key:
        return None
    r = db.execute("SELECT id FROM proposal WHERE key = ? AND status = 'proposed'", (key,)).fetchone()
    if r:
        return r[0]
    s = db.execute("SELECT parent_key, row FROM review_stash WHERE key = ?", (key,)).fetchone()
    if s is None:
        return None
    row = json.loads(s["row"])
    if db.execute("SELECT 1 FROM proposal WHERE lower(path) = lower(?)", (row["path"],)).fetchone():
        return None                                     # its folder name is taken now: back with the next run
    parent = _revive(db, s["parent_key"]) if s["parent_key"] else None
    db.execute("DELETE FROM review_stash WHERE key = ?", (key,))
    return db.execute("""INSERT INTO proposal(key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
                          VALUES (?,?,?,?,?,?,?,?, 'proposed', ?,?,?,?)""",
                      (row["key"], parent, row["kind"], row["path"], row["name"], row["place"], row["t0"], row["t1"],
                       row["edited"], row["run"], row["info"], row["created"])).lastrowid


def _items_of(db, mids):
    """{media_id: (proposal_id, key)} for open items among mids. Approved ones are refused."""
    if not isinstance(mids, list) or not mids or len(mids) > 20_000 or not all(isinstance(m, int) and not isinstance(m, bool) for m in mids):
        raise ProposalError("ids: a list of media ids")
    out = {}
    for k in range(0, len(mids), 900):
        chunk = mids[k:k + 900]
        for r in db.execute(f"""SELECT i.media_id, i.status, p.id, p.key FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
                                WHERE i.media_id IN ({','.join('?' * len(chunk))})""", chunk):
            if r["status"] != "proposed":
                raise ProposalError("approved files can't be changed here")
            out[r["media_id"]] = (r["id"], r["key"])
    return out


def _pin(db, mid, action, target_key, from_key):
    db.execute("""INSERT INTO review_pin(media_id, action, target_key, from_key, created) VALUES (?,?,?,?,?)
                  ON CONFLICT(media_id) DO UPDATE SET action = excluded.action, target_key = excluded.target_key,
                    created = excluded.created""", (mid, action, target_key, from_key, _now()))


def rename(db, pid, folder):
    """New name for a folder (its last path part). A trip's events move along with it."""
    folder = _folder_name(folder)
    with db:
        p = _open(db, pid)
        old = p["path"]
        new = f"{old.rsplit('/', 1)[0]}/{folder}" if "/" in old else folder
        if new == old:
            return {"ok": True, "path": old}
        clash = db.execute("SELECT 1 FROM proposal WHERE lower(path) = lower(?) AND id <> ?", (new, pid)).fetchone()
        if clash:
            raise ProposalError(f"there is already a folder organised/{new}")
        db.execute("UPDATE proposal SET path = ? || substr(path, ?) WHERE status = 'proposed' AND (path = ? OR substr(path, 1, ?) = ?)",
                   (new, len(old) + 1, old, len(old) + 1, old + "/"))
        db.execute("UPDATE proposal SET name = ?, edited = 1 WHERE id = ?", (folder, pid))
        db.execute("""INSERT INTO review_override(key, folder, updated) VALUES (?,?,?)
                      ON CONFLICT(key) DO UPDATE SET folder = excluded.folder, updated = excluded.updated""",
                   (p["key"], folder, _now()))
    return {"ok": True, "path": new}


def set_place(db, pid, place):
    if not isinstance(place, str) or not place.strip() or len(place) > 200:
        raise ProposalError("place: 1-200 characters")
    place = re.sub(r"\s+", " ", place).strip()
    with db:
        p = _open(db, pid)
        db.execute("UPDATE proposal SET place = ?, edited = 1 WHERE id = ?", (place, pid))
        db.execute("""INSERT INTO review_override(key, place, updated) VALUES (?,?,?)
                      ON CONFLICT(key) DO UPDATE SET place = excluded.place, updated = excluded.updated""",
                   (p["key"], place, _now()))
    return {"ok": True}


def move(db, mids, target_pid):
    """Put files into another event or category folder (drag between events, or "Move to…")."""
    with db:
        t = _open(db, target_pid)
        if t["kind"] == "trip":
            raise ProposalError("move files into an event, not a trip")
        cur = _items_of(db, mids)
        src = {pid for pid, _ in cur.values()} - {target_pid}
        for mid in mids:
            from_key = cur[mid][1] if mid in cur else None
            _pin(db, mid, "to", t["key"], from_key)
            db.execute("DELETE FROM proposal_item WHERE media_id = ? AND status = 'proposed'", (mid,))
            db.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (?,?,?, 'proposed')",
                       (mid, target_pid, MOVED))
        _refresh(db, src | {target_pid})
    return {"ok": True, "moved": len(mids)}


def leave_out(db, mids):
    """These files stay where they are: not proposed for organised/ (now or in later runs)."""
    with db:
        cur = _items_of(db, mids)
        for mid in mids:
            _pin(db, mid, "out", None, cur[mid][1] if mid in cur else None)
        db.executemany("DELETE FROM proposal_item WHERE media_id = ? AND status = 'proposed'", [(m,) for m in mids])
        _refresh(db, {pid for pid, _ in cur.values()})
    return {"ok": True, "left_out": len(mids)}


def put_back(db, mids):
    """Undo a move or leave-out: the file goes back where the grouping had it, if that folder is still proposed.
    Otherwise it returns with the next grouping run."""
    if not isinstance(mids, list) or not all(isinstance(m, int) for m in mids):
        raise ProposalError("ids: a list of media ids")
    back, later = 0, 0
    with db:
        touched = set()
        for mid in mids:
            pin = db.execute("SELECT from_key FROM review_pin WHERE media_id = ?", (mid,)).fetchone()
            if pin is None:
                continue
            db.execute("DELETE FROM review_pin WHERE media_id = ?", (mid,))
            home = _revive(db, pin["from_key"])
            old = db.execute("SELECT proposal_id FROM proposal_item WHERE media_id = ? AND status = 'proposed'", (mid,)).fetchone()
            if old:
                touched.add(old[0])
            db.execute("DELETE FROM proposal_item WHERE media_id = ? AND status = 'proposed'", (mid,))
            if home:
                db.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (?,?, 'put back', 'proposed')",
                           (mid, home))
                touched.add(home)
                back += 1
            else:
                later += 1
        _refresh(db, touched)
    return {"ok": True, "back": back, "next_run": later}


def merge(db, src_pid, dst_pid):
    """All files of one event go into another; the emptied event disappears."""
    if src_pid == dst_pid:
        raise ProposalError("pick two different events")
    with db:
        s = _open(db, src_pid)
        if s["kind"] != "event" or _open(db, dst_pid)["kind"] != "event":
            raise ProposalError("only events can be merged")
    mids = [r[0] for r in db.execute("SELECT media_id FROM proposal_item WHERE proposal_id = ? AND status = 'proposed'",
                                     (src_pid,))]
    if not mids:
        raise ProposalError("that event has no files")
    return dict(move(db, mids, dst_pid), merged=len(mids), ids=mids)


def split(db, pid, at_mid):
    """Split an event at a photo: that photo and every later one form a new event next to it."""
    with db:
        p = _open(db, pid)
        if p["kind"] != "event":
            raise ProposalError("only events can be split")
        rows = db.execute("""SELECT i.media_id, m.taken_ms FROM proposal_item i JOIN media m ON m.id = i.media_id
                             WHERE i.proposal_id = ? AND i.status = 'proposed' ORDER BY m.taken_ms, m.rel_path""", (pid,)).fetchall()
        ids = [r[0] for r in rows]
        if at_mid not in ids:
            raise ProposalError("that photo is not in this event")
        k = ids.index(at_mid)
        if k == 0:
            raise ProposalError("splitting at the first photo would leave the event empty")
        t = rows[k][1]
        key = f"split:{p['key']}:{t}"
        base, last = (p["path"].rsplit("/", 1) if "/" in p["path"] else ("", p["path"]))
        folder, n = f"{last} (part 2)", 2
        while db.execute("SELECT 1 FROM proposal WHERE lower(path) = lower(?)", (f"{base}/{folder}" if base else folder,)).fetchone():
            n += 1
            folder = f"{last} (part {n})"
        path = f"{base}/{folder}" if base else folder
        parent_key = db.execute("SELECT key FROM proposal WHERE id = ?", (p["parent_id"],)).fetchone()[0] if p["parent_id"] else None
        db.execute("""INSERT OR REPLACE INTO review_group(key, kind, folder, path, parent_key, place, created)
                      VALUES (?, 'event', ?, ?, ?, ?, ?)""", (key, folder, path, parent_key, p["place"], _now()))
        new_id = db.execute("""INSERT INTO proposal(key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
                               VALUES (?,?, 'event', ?, ?, ?, ?, ?, 'proposed', 1, ?, ?, ?)""",
                            (key, p["parent_id"], path, folder, p["place"], t, rows[-1][1], p["run"],
                             json.dumps({"made_by_you": True, "split_from": p["path"]}), _now())).lastrowid
    res = move(db, ids[k:], new_id)
    return {"ok": True, "id": new_id, "path": path, "moved": res["moved"], "ids": ids[k:]}


def edit(db, pid, name=None, place=None):
    """Rename / re-place an open proposal; the change survives later grouping runs (by key)."""
    with db:
        r = db.execute("SELECT status FROM proposal WHERE id = ?", (pid,)).fetchone()
        if r is None or r[0] != "proposed":
            raise ProposalError("only open proposals can be edited here")
        db.execute("""UPDATE proposal SET name = coalesce(?, name), place = coalesce(?, place), edited = 1
                      WHERE id = ?""", (name, place, pid))


# ---------- approved files follow their location ----------

ORG_DIR = f"{LIB}/organised"


def _approved_folders(db):
    """{volume-relative folder: [approved event/category rows]}. A month folder can hold several events."""
    out = {}
    for r in db.execute("SELECT id, path, t0, t1 FROM proposal WHERE status = 'approved' AND kind <> 'trip' ORDER BY id"):
        out.setdefault(f"{ORG_DIR}/{r['path']}", []).append(r)
    return out


def _pick(events, taken_ms):
    """The event of a shared folder a file joins: the one whose dates hold it, else the nearest, else the first."""
    if len(events) == 1 or taken_ms is None:
        return events[0]["id"]
    def dist(e):
        t0, t1 = e["t0"], e["t1"]
        if t0 is None or t1 is None:
            return float("inf")
        return 0 if t0 <= taken_ms <= t1 else min(abs(taken_ms - t0), abs(taken_ms - t1))
    return min(events, key=dist)["id"]


def follow(db, media_ids):
    """Make approved membership match where files are: a file belongs to an approved event exactly when it sits
    directly in that event's organised/ folder. Called after every move, trash, hide and undo, so a photo
    moved in Folders takes its event (Memories, Search, XMP) along, and leaves it when it goes elsewhere.
    Never moves a file. Returns {"joined", "left"}."""
    ids = sorted({int(i) for i in media_ids if i is not None})
    if not ids:
        return {"joined": 0, "left": 0}
    folders, touched, joined, left = _approved_folders(db), set(), 0, 0
    with db:
        for k in range(0, len(ids), 900):
            chunk = ids[k:k + 900]
            rows = db.execute(f"""SELECT m.id, m.rel_path, m.taken_ms, i.proposal_id, i.status
                                  FROM media m LEFT JOIN proposal_item i ON i.media_id = m.id
                                  WHERE m.id IN ({','.join('?' * len(chunk))})""", chunk).fetchall()
            for r in rows:
                here = folders.get(r["rel_path"].rsplit("/", 1)[0], [])
                if r["status"] == "approved" and any(e["id"] == r["proposal_id"] for e in here):
                    continue                                    # still in its own event's folder
                if here:
                    pid = _pick(here, r["taken_ms"])
                    if r["proposal_id"] is None:
                        db.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (?,?,?, 'approved')",
                                   (r["id"], pid, MOVED))
                    else:
                        if r["status"] != "approved":
                            touched.add(r["proposal_id"])       # an open proposal may now be empty
                        db.execute("UPDATE proposal_item SET proposal_id = ?, status = 'approved', reason = ? WHERE media_id = ?",
                                   (pid, MOVED, r["id"]))
                    joined += 1
                elif r["status"] == "approved":                 # left its event: elsewhere, Trash or Hidden
                    db.execute("DELETE FROM proposal_item WHERE media_id = ?", (r["id"],))
                    left += 1
        if touched:
            _refresh(db, touched)
    return {"joined": joined, "left": left}


def follow_all(db, apply=False):
    """follow() for every file that is approved or sits in organised/ (repairs drift from before follow existed).
    Without apply, counts what would change inside a rolled-back transaction."""
    ids = [r[0] for r in db.execute(f"""SELECT media_id FROM proposal_item WHERE status = 'approved'
                                        UNION SELECT id FROM media WHERE substr(rel_path, 1, {len(ORG_DIR) + 1}) = ?""",
                                    (ORG_DIR + "/",))]
    if apply:
        return follow(db, ids)

    class _NoCommit:                                    # follow() commits via `with db`: make that a no-op
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, *a): return db.execute(*a)
    try:
        return follow(_NoCommit(), ids)
    finally:
        db.rollback()


def stats(db):
    q = lambda s: db.execute(s).fetchall()
    return {
        "proposals": {f"{k}/{s}": n for k, s, n in q("SELECT kind, status, count(*) FROM proposal GROUP BY 1, 2")},
        "items": {s: n for s, n in q("SELECT status, count(*) FROM proposal_item GROUP BY 1")},
        "runs": [r for r, in q("SELECT DISTINCT run FROM proposal WHERE status = 'proposed'")],
    }


def main():
    import argparse
    import json
    from .db import connect
    ap = argparse.ArgumentParser(prog="photolib.proposals")
    ap.add_argument("cmd", choices=["stats", "follow-all"])
    ap.add_argument("--apply", action="store_true", help="follow-all: write the changes (default: dry run)")
    a = ap.parse_args()
    if a.cmd == "stats":
        print(json.dumps(stats(connect()), indent=2))
    elif a.cmd == "follow-all":
        print(json.dumps(follow_all(connect(), apply=a.apply)) + ("" if a.apply else "  (dry run: pass --apply)"))


if __name__ == "__main__":
    main()
