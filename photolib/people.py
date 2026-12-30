"""People view: named people, suggestions to accept, groups of unnamed faces to name, merge.

Only the database changes here (face.person_id / face.source, person rows); files are never touched.
face.source: 'ours' (found, unnamed) | 'auto' (in a saved group) | 'user' (named here) | 'rejected' (not a person
to name: never suggested or grouped again).
"""
import heapq
import json
import os
import threading

from PIL import Image

from . import winfs
from . import face_quality as Q
from . import faces as F
from .covers import NEAR_MS
from .organize import LOCKED, VISIBLE, live_paired

_VIS_M = VISIBLE.replace("rel_path", "m.rel_path")
FACE_PX = 160
_cache = {"key": None, "val": None, "busy": False, "done": threading.Event()}
BACKGROUND = False      # the server turns this on: serve the last result, refresh in the background
_lock = threading.Lock()


class PeopleError(ValueError):
    pass


def _clean_name(name):
    s = " ".join(name.split()) if isinstance(name, str) else ""
    if not s:
        raise PeopleError("a name is required")
    if len(s) > 80:
        raise PeopleError("name is too long")
    return s


def _ids(ids):
    if not isinstance(ids, list) or not ids or len(ids) > 50_000:
        raise PeopleError("no faces given")
    try:
        out = sorted({int(i) for i in ids if not isinstance(i, bool)})
    except (TypeError, ValueError) as e:
        raise PeopleError("bad face ids") from e
    if not out or out[0] <= 0:
        raise PeopleError("bad face ids")
    return out


def _person(db, pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError) as e:
        raise PeopleError("bad person id") from e
    r = db.execute("SELECT id, name, auto, hidden FROM person WHERE id = ?", (pid,)).fetchone()
    if r is None:
        raise LookupError("person not found")
    return r


def _state_key(db):
    return tuple(db.execute("""SELECT count(*), count(person_id), total(person_id), total(source = 'rejected'),
                                      max(id) FROM face""").fetchone())


def _compute(db, vec_dir):
    vecs = F.load_vectors(vec_dir)
    if len(vecs) == 0:
        return {}, []
    return F.suggest(db, vecs=vecs), []                 # groups are saved as "Unnamed N" people: save_groups()


def _saved_path(vec_dir):
    return (vec_dir or F.VEC_DIR) / "suggest.json"


def _vec_sig(vec_dir):
    """Size and mtime of the vectors file: a saved result is only reused for the same vectors."""
    try:
        st = os.stat((vec_dir or F.VEC_DIR) / "faces.f16.npy")
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


def _save(key, val, vec_dir):
    """Keep the result on disk, so a restart doesn't have to recompute it (about 20 s for ~90k faces)."""
    p = _saved_path(vec_dir)
    try:
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({"state": list(key[0]), "vectors": _vec_sig(vec_dir),
                                   "suggest": {str(f): [pid, sc] for f, (pid, sc) in val[0].items()}}))
        winfs.replace(tmp, p)
    except OSError:
        pass                                           # only a speed-up: never fail over it


def _load(vec_dir):
    """(key, val) saved by the last run, or None. The key may be stale: analysis() then serves it minus the faces
    named since and recomputes in the background, as it does for any change."""
    try:
        d = json.loads(_saved_path(vec_dir).read_text())
        if d["vectors"] is None or d["vectors"] != _vec_sig(vec_dir):
            return None
        sugg = {int(f): (int(pid), float(sc)) for f, (pid, sc) in d["suggest"].items()}
        return (tuple(d["state"]), str(vec_dir)), (sugg, [])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _refresh_bg(vec_dir):
    """Recompute on a thread of its own (own connection); the next request gets the new result."""
    from .db import connect
    try:
        con = connect()
        try:
            key = (_state_key(con), str(vec_dir))      # the state this result is for (read before computing)
            val = _compute(con, vec_dir)
        finally:
            con.close()
        with _lock:
            _cache["key"], _cache["val"] = key, val
        _save(key, val, vec_dir)
    finally:
        with _lock:
            _cache["busy"] = False
            _cache["done"].set()
            if _cache.get("again"):                    # faces changed again while this ran: once more
                _cache["again"] = False
                _start_refresh(vec_dir)


def _start_refresh(vec_dir):
    """Caller holds _lock."""
    if _cache.get("busy"):
        _cache["again"] = True
        return
    _cache["busy"] = True
    _cache["done"] = threading.Event()
    threading.Thread(target=_refresh_bg, args=(vec_dir,), daemon=True, name="people-refresh").start()


def _without_done(db, val):
    """A stale result minus faces named or rejected since: they must not show up as suggestions or in a group."""
    sugg, grps = val
    done = {r[0] for r in db.execute("SELECT id FROM face WHERE person_id IS NOT NULL OR source = 'rejected'")}
    if not done:
        return val
    sugg = {f: v for f, v in sugg.items() if f not in done}
    grps = [g2 for g in grps if len(g2 := [f for f in g if f not in done]) >= 3]
    return sugg, grps


def analysis(db, vec_dir=None):
    """Suggestions {face: (person, score)} and groups of the rest, for the current faces and names.
    With BACKGROUND on (the server), grouping all unnamed faces (slow) never holds up a page once there is a
    result: the last one is served, minus faces named or rejected since, and refreshed in the background
    (indexing adds faces all the time). Only the very first request waits."""
    key = (_state_key(db), str(vec_dir))
    with _lock:
        if _cache["key"] == key:
            return _cache["val"]
        if BACKGROUND:
            have = _cache["key"] is not None and _cache["key"][1] == key[1]
            _start_refresh(vec_dir)
            wait = _cache["done"]
    if not BACKGROUND:
        val = _compute(db, vec_dir)
        with _lock:
            _cache["key"], _cache["val"] = key, val
        return val
    if not have:
        wait.wait()                                    # first ever: wait for the one computation running
        with _lock:
            if _cache["val"] is None:
                return {}, []
    with _lock:
        val = _cache["val"]
    return _without_done(db, val)


def warm(vec_dir=None):
    """Server start: the result saved by the last run is served at once; recomputed in the background only when
    faces changed since (or nothing was saved)."""
    from .db import connect
    saved = _load(vec_dir)
    try:
        con = connect()
        try:
            now = (_state_key(con), str(vec_dir))
        finally:
            con.close()
    except Exception:
        now = None
    with _lock:
        if saved and _cache["key"] is None:
            _cache["key"], _cache["val"] = saved
        if now is None or _cache["key"] != now:
            _start_refresh(vec_dir)


COVERS_K = 12              # faces offered per person: the page shows a random one each visit (like folder covers)
COVERS_KEEP = 60           # best faces looked at closer (bursts, neighbours) before the pool is picked


def _covers(db, pid=None):
    """{person id: [face ids]}, best first: a small pool of good faces for each person (or just `pid`). Good is
    face_quality's score: facing the camera, eyes open, sharp. One face per photo and per burst, with nobody
    else's face in the crop when there is a choice. A person with no measured face gets their biggest faces.
    Only faces on photos you can see: a hidden photo is never a cover (PLAN 3.5)."""
    per = {}
    for r in db.execute(f"""SELECT f.id, f.person_id AS pid, f.media_id, f.x, f.y, f.w, f.h, coalesce(f.score, 0) AS score,
                                   m.content_hash AS hash, m.taken_ms AS t, q.yaw, q.pitch, q.eyes, q.smile, q.sharp
                            FROM face f JOIN media m ON m.id = f.media_id LEFT JOIN face_quality q ON q.face_id = f.id
                            WHERE f.person_id {"IS NOT NULL" if pid is None else "= ?"} AND f.w IS NOT NULL AND {_VIS_M}""",
                        () if pid is None else (pid,)):
        good = Q.face_score(r, r["w"]) if r["yaw"] is not None else 0.0
        if r["score"] < Q.SURE or Q._cut(r):
            good *= 0.5
        per.setdefault(r["pid"], []).append((good, r["score"] * r["w"] * r["h"], r["id"], r))
    per = {p: heapq.nlargest(COVERS_KEEP, c, key=lambda e: e[:3]) for p, c in per.items()}
    boxes, media = {}, list({e[3]["media_id"] for c in per.values() for e in c})
    for a in range(0, len(media), 900):
        part = media[a:a + 900]
        for r in db.execute(f"""SELECT id, media_id, x + w / 2 AS cx, y + h / 2 AS cy FROM face
                                WHERE x IS NOT NULL AND media_id IN ({",".join("?" * len(part))})""", part):
            boxes.setdefault(r["media_id"], []).append((r["id"], r["cx"], r["cy"]))

    def crowded(f):                                # someone else's face inside face_crop's 1.5x square (roughly)
        cx, cy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
        return any(i != f["id"] and abs(x - cx) < f["w"] * 0.9 and abs(y - cy) < f["h"] * 0.9
                   for i, x, y in boxes.get(f["media_id"], ()))
    out = {}
    for p, c in per.items():
        c = sorted(((g * 0.5, size * 0.5, i, f) if crowded(f) else (g, size, i, f) for g, size, i, f in c),
                   key=lambda e: e[:3], reverse=True)
        least, pool, seen, times = c[0][0] * 0.7, [], set(), []
        for good, _, i, f in c:
            if good < least or len(pool) == COVERS_K:
                break
            if f["hash"] in seen or (f["t"] is not None and any(abs(f["t"] - t) < NEAR_MS for t in times)):
                continue
            seen.add(f["hash"])
            if f["t"] is not None:
                times.append(f["t"])
            pool.append(i)
        out[p] = pool
    return out


def _unseen_faces(db):
    """Faces on photos that are hidden or in the Trash: never offered as suggestions or counted."""
    return {r[0] for r in db.execute(f"SELECT f.id FROM face f JOIN media m ON m.id = f.media_id WHERE NOT {_VIS_M}")}


def _seen(db, sugg):
    out = _unseen_faces(db)
    return {f: v for f, v in sugg.items() if f not in out} if out else sugg


def list_people(db, vec_dir=None):
    """Named people first, then the saved groups ("Unnamed N", biggest first). Nothing is grouped here."""
    sugg, _ = analysis(db, vec_dir)
    sugg = _seen(db, sugg)
    per = {}
    for pid, _ in sugg.values():
        per[pid] = per.get(pid, 0) + 1
    people, covers = [], _covers(db)
    for r in db.execute(f"""SELECT p.id, p.name, p.auto, p.hidden, count(DISTINCT m.content_hash) AS photos, count(m.id) AS faces
                            FROM person p LEFT JOIN face f ON f.person_id = p.id
                            LEFT JOIN media m ON m.id = f.media_id AND {_VIS_M}
                            GROUP BY p.id ORDER BY p.auto, photos DESC, lower(p.name)"""):
        pool = covers.get(r["id"], [])
        people.append({"id": r["id"], "name": r["name"], "auto": r["auto"], "hidden": r["hidden"], "photos": r["photos"], "faces": r["faces"],
                       "suggested": per.get(r["id"], 0), "cover": pool[0] if pool else None, "covers": pool})
    # Counts leave Personal out: a locked photo's faces never show, even as a number.
    lk = LOCKED.replace("rel_path", "m.rel_path")
    total = db.execute(f"""SELECT count(*), count(p.id) - total(p.auto), count(p.id)
                          FROM face f LEFT JOIN person p ON p.id = f.person_id
                          WHERE NOT EXISTS (SELECT 1 FROM media m WHERE m.id = f.media_id AND {lk})""").fetchone()
    scanned = db.execute(f"""SELECT count(*) FROM face_scan s WHERE NOT EXISTS
                             (SELECT 1 FROM media m WHERE m.content_hash = s.content_hash AND {lk})""").fetchone()[0]
    # Faces found after the last grouping that no person claims (not even as a suggestion): "Group N new faces…"
    loose = [r[0] for r in db.execute("""SELECT id FROM face WHERE person_id IS NULL AND (source IS NULL OR source <> 'rejected')
                                          AND id > (SELECT max(max_face) FROM face_group_run)""")]
    unseen = _unseen_faces(db)
    loose = len([f for f in loose if f not in sugg and f not in unseen])
    return {"people": [p for p in people if p["faces"] or p["suggested"]], "groups": [], "groups_total": 0,
            "faces": total[0], "named": int(total[1]), "grouped": total[2], "loose": loose,
            "never_grouped": db.execute("SELECT 1 FROM face_group_run").fetchone() is None, "scanned": scanned}


def save_groups(db, vec_dir=None, min_size=3):
    """Group the faces that have no person and aren't suggested for one, ONCE, and save every group as a person
    "Unnamed N" (biggest first, numbers carry on from earlier runs). Faces found later are suggested into these
    like into named people; run this again only for what is left. Renaming one makes it a real person."""
    vecs = F.load_vectors(vec_dir)
    if len(vecs) == 0:
        return {"groups": 0, "faces": 0}
    top = db.execute("SELECT coalesce(max(id), 0) FROM face").fetchone()[0]   # read first: the indexer may add more
    sugg = F.suggest(db, vecs=vecs)
    grps = F.groups(db, vecs=vecs, exclude=set(sugg) | _unseen_faces(db), min_size=min_size)
    grps = [[f for f in g if f <= top] for g in grps]
    with db:
        db.execute("INSERT INTO face_group_run(at, max_face, groups) VALUES (strftime('%s','now'), ?, ?)", (top, len(grps)))
        last = 0
        for (name,) in db.execute("SELECT name FROM person WHERE auto = 1 AND name LIKE 'Unnamed %'"):
            tail = name[len("Unnamed "):]
            last = max(last, int(tail) if tail.isdigit() else 0)
        n = 0
        for k, g in enumerate(grps, last + 1):
            pid = db.execute("INSERT INTO person(name, auto) VALUES (?, 1)", (f"Unnamed {k}",)).lastrowid
            marks = ",".join("?" * len(g))
            n += db.execute(f"UPDATE face SET person_id = ?, source = 'auto' WHERE person_id IS NULL AND id IN ({marks})",
                            (pid, *g)).rowcount
    return {"groups": len(grps), "faces": n}


def get_person(db, pid, vec_dir=None, max_suggest=200):
    """Columnar photos of one person (like an album), plus faces suggested for them, most likely first."""
    p = _person(db, pid)
    rows = db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error, paired, favourite, rating, rotation FROM (
          SELECT m.*, {live_paired('m')} AS paired,
                 row_number() OVER (PARTITION BY m.content_hash ORDER BY m.rel_path) AS rn
          FROM media m WHERE m.content_hash IN (SELECT m2.content_hash FROM face f JOIN media m2 ON m2.id = f.media_id
                                                WHERE f.person_id = ?)
            AND {_VIS_M}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired)
        ORDER BY taken_ms IS NULL, taken_ms DESC""", (p["id"],)).fetchall()
    sugg, _ = analysis(db, vec_dir)
    sugg = _seen(db, sugg)
    mine = sorted(((s, f) for f, (q, s) in sugg.items() if q == p["id"]), reverse=True)
    return {
        "person": {"id": p["id"], "name": p["name"], "n": len(rows), "auto": p["auto"], "hidden": p["hidden"], "cover": next(iter(_covers(db, p["id"]).get(p["id"], [])), None),
                   "suggested": [{"face": f, "score": round(s, 3)} for s, f in mine[:max_suggest]],
                   "suggested_total": len(mine)},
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


def name_faces(db, face_ids, name=None, person_id=None):
    """Give faces a person: an existing one (person_id), or by name (found case-insensitively, else created)."""
    ids = _ids(face_ids)
    with db:
        if person_id is not None:
            p = _person(db, person_id)
            pid, pname, created = p["id"], p["name"], False
        else:
            pname = _clean_name(name)
            r = db.execute("SELECT id, name FROM person WHERE lower(name) = lower(?)", (pname,)).fetchone()
            created = r is None
            pid = db.execute("INSERT INTO person(name) VALUES (?)", (pname,)).lastrowid if created else r["id"]
            pname = pname if created else r["name"]
        marks = ",".join("?" * len(ids))
        prev = [tuple(r) for r in db.execute(f"SELECT id, person_id, source FROM face WHERE id IN ({marks})", ids)]
        db.execute(f"UPDATE face SET person_id = ?, source = 'user' WHERE id IN ({marks})", [pid, *ids])
    return {"ok": True, "person": {"id": pid, "name": pname}, "created": created, "named": len(prev), "undo": prev}


def reject_faces(db, face_ids):
    """'Not this person' / 'not someone to name': unnamed, and never suggested or grouped again."""
    ids = _ids(face_ids)
    marks = ",".join("?" * len(ids))
    with db:
        prev = [tuple(r) for r in db.execute(f"SELECT id, person_id, source FROM face WHERE id IN ({marks})", ids)]
        db.execute(f"UPDATE face SET person_id = NULL, source = 'rejected' WHERE id IN ({marks})", ids)
    return {"ok": True, "rejected": len(prev), "undo": prev}


def restore_faces(db, undo):
    """Put faces back as they were (the `undo` list a name or reject call returned)."""
    if not isinstance(undo, list) or not undo or len(undo) > 50_000:
        raise PeopleError("nothing to undo")
    try:
        rows = [(None if p is None else int(p), None if s is None else str(s), int(f)) for f, p, s in undo]
    except (TypeError, ValueError) as e:
        raise PeopleError("bad undo data") from e
    with db:
        db.executemany("UPDATE face SET person_id = ?, source = ? WHERE id = ?", rows)
    return {"ok": True, "restored": len(rows)}


def rename(db, pid, name):
    p, clean = _person(db, pid), _clean_name(name)
    other = db.execute("SELECT id FROM person WHERE lower(name) = lower(?) AND id <> ?", (clean, p["id"])).fetchone()
    if other and db.execute("SELECT auto FROM person WHERE id = ?", (p["id"],)).fetchone()[0]:
        return {**merge(db, p["id"], other["id"]), "merged": True}      # naming "Unnamed 7" as someone known
    if other:
        raise PeopleError(f"“{clean}” already exists: use Merge instead")
    with db:
        db.execute("UPDATE person SET name = ?, auto = 0 WHERE id = ?", (clean, p["id"]))
    return {"ok": True, "id": p["id"], "name": clean}


def hide(db, pid, hidden=True):
    """Keep a person off the People page, people albums and stories (or bring them back). Their faces stay theirs,
    so they don't come back as "Who is this?" and nothing about the photos changes."""
    p = _person(db, pid)
    with db:
        db.execute("UPDATE person SET hidden = ? WHERE id = ?", (1 if hidden else 0, p["id"]))
    return {"ok": True, "id": p["id"], "name": p["name"], "hidden": bool(hidden)}


RELATIONS = ("Me", "Partner", "Mother", "Father", "Brother", "Sister", "Child",
             "Grandparent", "Relative", "Friend", "Colleague", "Other")
CLOSENESS = ("Close", "Normal", "Show less")


def preferences(db, pid):
    row = db.execute("SELECT relation, closeness, mute_memories FROM person WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise LookupError("person not found")
    return {"relation": row["relation"], "closeness": row["closeness"] or "Normal",
            "mute_memories": bool(row["mute_memories"])}


def set_preferences(db, pid, changes):
    """Update just the choices made on the desktop, leaving unset fields available for merge."""
    if type(pid) is not int or _person(db, pid)["auto"]:
        raise PeopleError("Choose a named person")
    if not isinstance(changes, dict) or not changes or changes.keys() - {"relation", "closeness", "mute_memories"}:
        raise PeopleError("Invalid preferences")
    if changes.get("relation") not in (None, *RELATIONS):
        raise PeopleError("Invalid relation")
    if "closeness" in changes and changes["closeness"] not in CLOSENESS:
        raise PeopleError("Invalid closeness")
    if "mute_memories" in changes and type(changes["mute_memories"]) is not bool:
        raise PeopleError("Invalid Memories choice")
    with db:
        for field, value in changes.items():
            db.execute(f"UPDATE person SET {field} = ? WHERE id = ?", (value, pid))
    return {"ok": True, "preferences": preferences(db, pid)}


def merge(db, src, into):
    """Every face of `src` goes to `into`; `src` is removed."""
    a, b = _person(db, src), _person(db, into)
    if a["id"] == b["id"]:
        raise PeopleError("can't merge a person into themselves")
    with db:
        n = db.execute("UPDATE face SET person_id = ? WHERE person_id = ?", (b["id"], a["id"])).rowcount
        db.execute("""UPDATE person SET
                       relation = coalesce(relation, (SELECT relation FROM person WHERE id = :src)),
                       closeness = coalesce(closeness, (SELECT closeness FROM person WHERE id = :src)),
                       mute_memories = coalesce(mute_memories, (SELECT mute_memories FROM person WHERE id = :src))
                       WHERE id = :target""", {"src": a["id"], "target": b["id"]})
        db.execute("DELETE FROM person WHERE id = ?", (a["id"],))
    return {"ok": True, "id": b["id"], "name": b["name"], "moved": n}


def face_crop(db, face_id, preview):
    """A square crop around one face (with some margin) from the upright preview, as a PIL image."""
    r = db.execute("""SELECT m.content_hash, m.rotation, f.x, f.y, f.w, f.h FROM face f JOIN media m ON m.id = f.media_id
                      WHERE f.id = ?""", (face_id,)).fetchone()
    if r is None:
        raise LookupError("face not found")
    with Image.open(preview(r["content_hash"])) as im:
        im.load()
        W, H = im.size
        cx, cy = (r["x"] + r["w"] / 2) * W, (r["y"] + r["h"] / 2) * H
        side = min(max(r["w"] * W, r["h"] * H) * 1.5, W, H)      # square, kept inside the picture (no black bars)
        x0 = min(max(cx - side / 2, 0), W - side)
        y0 = min(max(cy - side / 2, 0), H - side)
        box = [round(x0), round(y0), round(x0 + side), round(y0 + side)]
        out = im.convert("RGB").crop(box).resize((FACE_PX, FACE_PX), Image.Resampling.LANCZOS)
    return out


def split_names(db, q):
    """Pull people's names out of a search ("Mira beach" -> ([Mira's id], "beach")). A full name or a first name
    that only one person has counts; longest names are matched first. Returns (person ids, the rest of the text)."""
    import re
    names = [(r["id"], r["name"]) for r in db.execute("SELECT id, name FROM person")]
    firsts = {}
    for pid, n in names:
        firsts.setdefault(n.split()[0].lower(), set()).add(pid)
    keys = [(n.lower(), pid) for pid, n in names] + [(f, next(iter(p))) for f, p in firsts.items() if len(p) == 1]
    found, rest = [], f" {q} "
    for key, pid in sorted(keys, key=lambda k: -len(k[0])):
        pat = re.compile(rf"(?<![\w]){re.escape(key)}(?:'s)?(?![\w])", re.I)
        if pat.search(rest):
            rest = pat.sub(" ", rest)
            if pid not in found:
                found.append(pid)
    rest = re.sub(r"\b(and|with|&)\b", " ", rest, flags=re.I) if found else rest
    return found, " ".join(rest.split())


def person_hashes(db, pid):
    return {r[0] for r in db.execute("""SELECT DISTINCT m.content_hash FROM face f JOIN media m ON m.id = f.media_id
                                        WHERE f.person_id = ? AND m.content_hash IS NOT NULL""", (pid,))}


if __name__ == "__main__":                              # ./run.command photolib.people group
    import json
    import sys
    from .db import connect
    if sys.argv[1:] != ["group"]:
        sys.exit("usage: photolib.people group    (save groups of unnamed faces as people “Unnamed N”, once)")
    print(json.dumps(save_groups(connect())))
