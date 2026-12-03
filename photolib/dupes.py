"""Dump copies that are already kept somewhere better (the Trash part).

A file in a dump (group.SOURCES) is a spare copy when the exact same content (sha256) is also in a
hand-made folder (D8) or in organised/ (D2), outside the Trash. Those places win; the dump copy can go.

Safety:
  * A dump file is only listed when every companion that would travel with it to the Trash (same folder,
    same stem: Live Photo videos, RAW+JPEG) is a spare copy too. Otherwise trashing it would take a
    unique file along, so it is held back and counted instead.
  * trash() never trusts the ids it is given: it works the list out again and, for each file, checks the
    kept copy is on disk with the same size. Then it goes through organize.trash (journaled, undoable
    from the Trash view). Nothing here deletes.
  * Copies between hand-made folders are never listed.

  listing(db)          columnar for the grid, sectioned by (dump folder, folder of the kept copy)
  trash(db, ids=None)  move those spare copies (all, or only `ids`) to the Trash
"""
import os
from collections import defaultdict

from .db import VOLUME
from .group import SOURCES
from .organize import HANDMADE, LIB, VISIBLE, MoveError, kin_stems, live_paired, top_folder
from . import organize

ORGANISED = f"{LIB}/organised/"


def _keeper(rel):
    return top_folder(rel) in HANDMADE or rel.startswith(ORGANISED)


def _split(rel):
    d, name = rel.rsplit("/", 1)
    return d, os.path.splitext(name)[0]


def candidates(db):
    """(spares, held). spares: [{id, rel, size, hash, keep}] oldest first; held: how many were held back."""
    rows = db.execute(f"""SELECT id, rel_path, size, content_hash, kind, taken_ms FROM media
                          WHERE content_hash IS NOT NULL AND {VISIBLE}""").fetchall()
    keep = {}
    for r in rows:
        if _keeper(r["rel_path"]):
            # Prefer a hand-made copy over organised/, then the shortest path: stable across calls.
            k = (not top_folder(r["rel_path"]) in HANDMADE, len(r["rel_path"]), r["rel_path"])
            if r["content_hash"] not in keep or k < keep[r["content_hash"]][0]:
                keep[r["content_hash"]] = (k, r["rel_path"])
    in_dump = [r for r in rows if top_folder(r["rel_path"]) in SOURCES]
    by_stem = defaultdict(list)
    for r in in_dump:
        by_stem[_split(r["rel_path"])].append(r)
    spares, held = [], 0
    for r in in_dump:
        if r["content_hash"] not in keep:
            continue
        d, s = _split(r["rel_path"])
        group = [x for k in kin_stems(s) for x in by_stem.get((d, k), ())]
        if any(x["content_hash"] not in keep for x in group):
            held += 1
            continue
        spares.append({"id": r["id"], "rel": r["rel_path"], "size": r["size"] or 0, "hash": r["content_hash"],
                       "keep": keep[r["content_hash"]][1], "t": r["taken_ms"], "kin": [x["id"] for x in group]})
    spares.sort(key=lambda x: (x["t"] is None, x["t"] or 0, x["rel"]))
    return spares, held


def summary(db):
    spares, held = candidates(db)
    return {"n": len(spares), "bytes": sum(x["size"] for x in spares), "held": held}


def _short(rel):
    return rel[len(LIB) + 1:] if rel.startswith(LIB + "/") else rel


def listing(db):
    """Columnar like /api/organised/items. p = section index into `secs`; each section is one dump folder
    whose spare copies are kept in one other folder. `k` = where each file's kept copy is."""
    spares, held = candidates(db)
    meta = {r["id"]: r for r in db.execute(f"""
        SELECT m.id, m.kind, m.duration_s, m.thumb_ok, m.error, (m.kind = 'image' AND {live_paired('m')}) AS live
        FROM media m WHERE m.id IN (SELECT value FROM json_each(?))""", (str([x["id"] for x in spares]),))}
    key = lambda x: (_short(x["rel"].rsplit("/", 1)[0]), _short(x["keep"].rsplit("/", 1)[0]))
    secs, index = [], {}
    for x in spares:
        k = key(x)
        if k not in index:
            index[k] = len(secs)
            secs.append({"from": k[0], "kept": k[1], "n": 0, "bytes": 0})
        secs[index[k]]["n"] += 1
        secs[index[k]]["bytes"] += x["size"]
    order = sorted(range(len(secs)), key=lambda i: (secs[i]["kept"].lower(), secs[i]["from"].lower()))
    rank = {old: new for new, old in enumerate(order)}
    secs = [secs[i] for i in order]
    spares.sort(key=lambda x: rank[index[key(x)]])            # stable: oldest first inside a section
    m = lambda x: meta.get(x["id"])
    return {
        "id": [x["id"] for x in spares], "h": [x["hash"] for x in spares],
        "t": [x["t"] // 1000 if x["t"] is not None else None for x in spares],
        "v": [1 if m(x)["kind"] == "video" else 0 for x in spares],
        "d": [round(m(x)["duration_s"]) if m(x)["duration_s"] else 0 for x in spares],
        "ok": [1 if m(x)["thumb_ok"] else (2 if m(x)["error"] else 0) for x in spares],
        "l": [1 if m(x)["live"] else 0 for x in spares],
        "p": [rank[index[key(x)]] for x in spares],
        "k": [_short(x["keep"]) for x in spares],
        "secs": secs, "bytes": sum(x["size"] for x in spares), "held": held,
    }


def trash(db, ids=None, volume=None, progress=None):
    """Move spare dump copies to the Trash: all of them, or those of `ids` that still qualify."""
    volume = volume or VOLUME
    every, _ = candidates(db)
    spares = every
    if ids is not None:
        try:
            want = {int(i) for i in ids}
        except (TypeError, ValueError):
            raise MoveError("bad ids")
        spares = [x for x in every if x["id"] in want]

    def verified(x):
        try:
            return os.stat(volume / x["keep"]).st_size == x["size"]
        except OSError:
            return False
    by_id = {x["id"]: x for x in every}
    # Companions travel along to the Trash, so each of theirs must check out as well.
    ok = [x["id"] for x in spares if all(k in by_id and verified(by_id[k]) for k in x["kin"])]
    missing = len(spares) - len(ok)                          # a kept copy isn't there as recorded: leave those
    if not ok:
        raise MoveError("no spare copies to move" + (f" ({missing} kept copies not found on disk)" if missing else ""))
    r = organize.trash(db, ok, progress=progress)
    r["not_verified"] = missing
    return r


if __name__ == "__main__":
    from .db import connect
    s = summary(connect())
    print(f"{s['n']} spare dump copies, {s['bytes'] / 1e9:.2f} GB; {s['held']} held back (a companion is unique)")
