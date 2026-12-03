"""Fewer, bigger folders in organised/.

The first approval made one folder per day and place: 2,092 folders, median 3 files. This regroups the
day folders of organised/YYYY/ into:

  YYYY/YYYY-MM-DD Place trip/    a trip: consecutive days away from home (all its days in one flat folder)
  YYYY/YYYY-MM-DD Place/         a day (one place) with at least BIG files keeps its own folder
  YYYY/YYYY-MM Month/            every other day of that month, together

"Month" sorts before that month's day folders ("2024-01 January" < "2024-01-17 …"), so a year reads in order.
Only untouched day folders move: category folders, Undated, renamed (edited) folders and anything you made
by hand stay where they are. Every file goes through organize.move() (journaled, never overwrites, companions
along) in ONE batch; the emptied day folders are removed under the same batch. `undo BATCH` puts it all back.

  ./run.command photolib.regroup plan [--big N] [--show N]   what would happen; touches nothing
  ./run.command photolib.regroup apply --yes [--big N]       do it (DB snapshot first)
  ./run.command photolib.regroup undo BATCH
"""
import argparse
import json
import re
import sqlite3
import time
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from . import cleanup, group, organize
from .paths import remove_if_empty
from .approve import COMPANION, ORG, _mkdirs

BIG = 15
TRIP_GAP_DAYS = 2                      # as group.find_trips: one empty day may sit inside a trip
DAY_DIR = re.compile(r"^\d{4}/\d{4}-\d{2}(?:-\d{2})?(?: .*)?$")      # a day, trip or month folder this made
KEY_DAY = re.compile(r"^event:(\d{4}-\d{2}-\d{2}):")                   # the event's own day (not its folder's)
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


class RegroupError(Exception):
    pass


def _esc(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _in_folder(db, pid, rel):
    """Media ids of event `pid` still directly inside volume-relative folder `rel` (a month folder holds many
    events; a file you moved elsewhere stays where you put it)."""
    return [r[0] for r in db.execute(
        f"""SELECT m.id FROM proposal_item i JOIN media m ON m.id = i.media_id
            WHERE i.proposal_id = ? AND m.rel_path LIKE ? ESCAPE '\\' AND instr(substr(m.rel_path, ?), '/') = 0
            AND {organize.VISIBLE.replace('rel_path', 'm.rel_path')}""",
        (pid, _esc(rel) + "/%", len(rel) + 2))]


def _events(db):
    """Approved, unedited events in a day/trip/month folder still on disk: one dict per event proposal."""
    out = []
    for r in db.execute("""SELECT p.id, p.key, p.path, p.place, p.info, p.edited,
                                  (SELECT count(*) FROM proposal_item i WHERE i.proposal_id = p.id AND i.reason <> ?) n
                           FROM proposal p WHERE p.kind = 'event' AND p.status = 'approved' ORDER BY p.path""", (COMPANION,)):
        k = KEY_DAY.match(r["key"])
        if not k or not DAY_DIR.match(r["path"]) or r["edited"] or not (organize.VOLUME / ORG / r["path"]).is_dir():
            continue
        info = json.loads(r["info"] or "{}")
        out.append({"id": r["id"], "path": r["path"], "day": date.fromisoformat(k.group(1)), "place": r["place"],
                    "home": info.get("home"), "state": info.get("state"), "country": info.get("country"), "n": r["n"]})
    return out


def _trips(evs):
    """Runs of >= group.TRIP_MIN_DAYS days with an event at a known place away from every home base."""
    away = sorted({e["day"] for e in evs if e["place"] and not e["home"]})
    runs, cur = [], []
    for d in away:
        if cur and (d - cur[-1]).days > TRIP_GAP_DAYS:
            runs.append(cur)
            cur = []
        cur.append(d)
    if cur:
        runs.append(cur)
    return [(r[0], r[-1]) for r in runs if len(r) >= group.TRIP_MIN_DAYS]


def _name(s):
    return group._safe(s)


def plan(db, big=BIG):
    """{targets: [{path, kind, files, pids, from}], ...}. Touches nothing."""
    if not isinstance(big, int) or big < 1:
        raise RegroupError("big: a whole number >= 1")
    evs = _events(db)
    where = {}                                              # proposal id -> (kind, new path)
    # Trips first: every not-at-home event on the trip's days (unknown places included, as in grouping).
    for start, end in _trips(evs):
        inside = [e for e in evs if start <= e["day"] <= end and not e["home"]]
        places, regions = Counter(), Counter()
        for e in inside:
            if e["place"]:
                places[e["place"]] += e["n"]
            if e["state"] or e["country"]:
                regions[e["state"] if e["country"] == "India" else e["country"]] += e["n"]
        label = group.trip_label(places, regions)
        path = f"{start.year}/{start.isoformat()} {_name(label)}" + ("" if label == "Trip" else " trip")
        for e in inside:
            where[e["id"]] = ("trip", path)
    # Then days: one place on one day is one unit ("(morning)" / "(evening)" parts join again).
    units = defaultdict(list)
    for e in evs:
        if e["id"] not in where:
            units[(e["day"], e["place"])].append(e)
    for (day, place), es in units.items():
        if sum(e["n"] for e in es) >= big:
            path = f"{day.year}/{day.isoformat()} {_name(place)}" if place else f"{day.year}/{day.isoformat()}"
            kind = "day"
        else:
            path, kind = f"{day.year}/{day:%Y-%m} {MONTHS[day.month - 1]}", "month"
        for e in es:
            where[e["id"]] = (kind, path)
    targets = {}
    for e in evs:
        kind, path = where[e["id"]]
        t = targets.setdefault(path, {"path": path, "kind": kind, "files": 0, "pids": [], "from": []})
        t["files"] += e["n"]
        t["pids"].append(e["id"])
        t["from"].append(e["path"])
    ts = sorted(targets.values(), key=lambda t: t["path"])
    moving = [t for t in ts if t["from"] != [t["path"]]]
    return {"big": big, "folders_before": len(evs), "folders_after": len(ts),
            "by_kind": dict(Counter(t["kind"] for t in ts)),
            "files_by_kind": {k: sum(t["files"] for t in ts if t["kind"] == k) for k in ("trip", "day", "month")},
            "folders_moving": sum(len([f for f in t["from"] if f != t["path"]]) for t in moving),
            "targets": ts}


def apply(db, big=BIG):
    """Regroup for real: one move_log batch (files, then the emptied day folders). Returns a summary."""
    p = plan(db, big)
    batch, now, made, moved, failed, renamed = uuid.uuid4().hex[:12], int(time.time() * 1000), [], 0, [], []
    paths = {}                                              # proposal id -> [old path, new path]
    with organize._lock:
        with db:
            db.execute("INSERT INTO regroup(batch, at, state, big, paths, dirs) VALUES (?,?, 'running', ?, '{}', '[]')",
                       (batch, now, big))
        for t in p["targets"]:
            dest = f"{ORG}/{t['path']}"
            for pid, src in zip(t["pids"], t["from"]):
                if src == t["path"]:
                    continue
                ids = _in_folder(db, pid, f"{ORG}/{src}")
                if ids:
                    _mkdirs(dest, made)
                    r = organize.move(db, ids, dest, batch=batch, _locked=True, _follow=False)
                    moved, failed, renamed = moved + r["moved"], failed + r["failed"], renamed + r["renamed"]
                paths[pid] = [src, t["path"]]
        with db:
            db.executemany("UPDATE proposal SET path = ? WHERE id = ?", [(new, pid) for pid, (_, new) in paths.items()])
            db.execute("UPDATE regroup SET paths = ?, dirs = ? WHERE batch = ?", (json.dumps(paths), json.dumps(made), batch))
    # Day folders left with nothing (or only Finder litter): removed under the same batch, so undo restores them.
    old = sorted({f"{ORG}/{src}" for src, _ in paths.values()} - {f"{ORG}/{t['path']}" for t in p["targets"]})
    empty = [d for d in old if (organize.VOLUME / d).is_dir() and cleanup._scan(organize.VOLUME, d)[0]
             and not cleanup._known_inside(db, d)]
    rm = cleanup._remove(db, batch, empty, organize.VOLUME) if empty else {"removed": [], "kept": []}
    left = [d for d in old if (organize.VOLUME / d).is_dir()]
    with db:
        db.execute("UPDATE regroup SET state = 'done', files = ?, failed = ? WHERE batch = ?", (moved, len(failed), batch))
    return {"ok": True, "batch": batch, "moved": moved, "failed": failed, "renamed": len(renamed),
            "folders_removed": len(rm["removed"]), "folders_left": left, "folders_after": p["folders_after"]}


def undo(db, batch):
    """Everything back: folders recreated, files moved back, proposal paths restored, new folders removed if empty."""
    r = db.execute("SELECT * FROM regroup WHERE batch = ?", (batch,)).fetchone() if isinstance(batch, str) else None
    if r is None or r["state"] != "done":
        raise RegroupError("no such regroup to undo")
    with organize._lock:
        cleanup.restore_dirs(db, batch)
        res = organize.undo(db, batch, _locked=True, _follow=False)
        with db:
            db.executemany("UPDATE proposal SET path = ? WHERE id = ?",
                           [(old, int(pid)) for pid, (old, _) in json.loads(r["paths"]).items()])
            db.execute("UPDATE regroup SET state = ? WHERE batch = ?", ("undone" if not res["failed"] else "partly undone", batch))
        for rel in reversed(json.loads(r["dirs"])):
            d = organize.VOLUME / rel
            remove_if_empty(d)
    return {"ok": True, "undone": res["undone"], "failed": res["failed"]}


# ---------- CLI ----------

def _snapshot(db):
    from . import db as pdb
    snap = pdb.ROOT / "snapshots" / f"library-before-regroup-{datetime.now():%Y-%m-%d-%H%M%S}.db"
    snap.parent.mkdir(parents=True, exist_ok=True)
    out = sqlite3.connect(snap)
    db.backup(out)
    out.close()
    return snap


def main():
    from . import db as pdb
    ap = argparse.ArgumentParser(prog="photolib.regroup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--big", type=int, default=BIG)
    p.add_argument("--show", type=int, default=0, help="list this many target folders per year")
    p.add_argument("--json", help="write the full plan to this file")
    a2 = sub.add_parser("apply")
    a2.add_argument("--big", type=int, default=BIG)
    a2.add_argument("--yes", action="store_true")
    sub.add_parser("undo").add_argument("batch")
    a = ap.parse_args()
    db = pdb.connect()
    if a.cmd == "plan":
        p = plan(db, a.big)
        if a.json:
            with open(a.json, "w") as f:
                json.dump(p, f, indent=1, ensure_ascii=False)
        print(json.dumps({k: v for k, v in p.items() if k != "targets"}, indent=2))
        if a.show:
            by_year = defaultdict(list)
            for t in p["targets"]:
                by_year[t["path"][:4]].append(t)
            for y, ts in sorted(by_year.items()):
                print(f"\n{y}: {len(ts)} folders")
                for t in ts[:a.show]:
                    print(f"  {t['path'][5:]:<48} {t['kind']:<6} {t['files']:>5} files  from {len(t['from'])} folder(s)")
    elif a.cmd == "apply":
        if not a.yes:
            raise SystemExit("photolib.regroup apply moves files: run `plan` first, then add --yes")
        print(f"snapshot: {_snapshot(db)}")
        print(json.dumps(apply(db, a.big), indent=2))
    else:
        print(json.dumps(undo(db, a.batch), indent=2))


if __name__ == "__main__":
    main()
