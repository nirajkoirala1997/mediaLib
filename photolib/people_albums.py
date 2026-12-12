"""Automatic albums about the people in your photos, built on the face-quality score (face_quality.scores):

  grow-<person>    "Asha growing up": the best few photos of a named person from each year, once they span 3 years.
  pair-<a>-<b>     "Asha and Ravi": two named people together, both of them main faces, for the pairs seen most.
  family           "The whole family": the named people you photograph most, at least 3 of them in one photo.
  portraits        "Portraits": one person filling the frame, facing the camera, sharp.
  gems             "Hidden gems": strong photos over a year old that you never starred, rated or put in an album.

Only named people count (an "Unnamed N" group is not a person yet: a wrong guess would put strangers in a
family album). Only main faces count, so someone in the background doesn't make a photo "of" them.
Removing a photo takes it out of that one album (smart_removed); Undo puts it back. Like "Best of", an album only
shows once it has enough good photos: a thin album of so-so photos is worse than none.
"""
import math
import time
from datetime import datetime

from . import best_album as B
from . import face_quality as Q
from . import smart_meta as S
from .organize import VISIBLE

OK = 0.5             # good enough to be in a people album: faces fine, perhaps not perfect (Best of wants 0.7)
GROW_YEARS = 3       # years a person must span before "growing up" means anything
GROW_PER_YEAR = 6
GROW_MAX = 60
PAIR_MIN = 8         # photos of two people together before they get an album
PAIRS = 3            # albums for the pairs seen most, no more (the Albums page isn't a list of everyone you know)
PAIR_SIZE = 30
FAMILY_CORE = 6      # the named people photographed most, at most this many, make up "the family"
FAMILY_MIN_PHOTOS = 10  # ... each in at least this many photos
FAMILY_SIZE = 30
PORTRAIT_W = 0.18    # the one face at least this share of the photo's width
GEM_AGE_DAYS = 365
SIZE = 30            # portraits, gems
MIN_PHOTOS = 6       # an album needs this many photos before it shows


def _now():
    return time.time()


def _named(db):
    return {r[0]: r[1] for r in db.execute("SELECT id, name FROM person WHERE coalesce(auto, 0) = 0 AND hidden = 0")}


def _base(db):
    """Everything the albums share, worked out once per request: scores, the visible dated photos, and for each
    photo the named people among its main faces."""
    sc = Q.scores(db)
    seen, taken = set(), {}
    ids = list(sc)
    for k in range(0, len(ids), 900):
        chunk = ids[k:k + 900]
        for mid, t in db.execute(f"""SELECT id, taken_ms FROM media WHERE id IN ({','.join('?' * len(chunk))})
                                     AND {VISIBLE} AND taken_ms IS NOT NULL""", chunk):
            seen.add(mid)
            taken[mid] = t
    names = _named(db)
    face_to = {}
    fids = [f for m in seen for f in sc[m][1]["main"]]
    for k in range(0, len(fids), 900):
        chunk = fids[k:k + 900]
        for fid, pid in db.execute(f"SELECT id, person_id FROM face WHERE id IN ({','.join('?' * len(chunk))})"
                                   " AND person_id IS NOT NULL", chunk):
            if pid in names:
                face_to[fid] = pid
    who = {m: {face_to[f] for f in sc[m][1]["main"] if f in face_to} for m in seen}
    removed = {}
    for a, m in db.execute("SELECT album, media_id FROM smart_removed"):
        removed.setdefault(a, set()).add(m)
    return {"sc": sc, "seen": seen, "taken": taken, "names": names, "who": who, "removed": removed}


def _best(db, b, aid, pool, n, per_person=None):
    """The n best of pool, one per moment (face_quality.best), leaving out what was removed from this album."""
    pool = {m for m in pool if b["sc"][m][0] >= OK} - b["removed"].get(aid, set())
    if not pool:
        return []
    people = {m: b["who"][m] for m in pool} if per_person else None
    return Q.best(db, n=n, sc=b["sc"], only=pool, per_person=per_person, people=people)


def _year(t):
    return time.localtime(t / 1000).tm_year


def _grow(db, b):
    out = []
    by = {}
    for m, ps in b["who"].items():
        for p in ps:
            by.setdefault(p, set()).add(m)
    for p, ms in by.items():
        aid = f"grow-{p}"
        years = {}
        for m in ms:
            years.setdefault(_year(b["taken"][m]), set()).add(m)
        picked = []
        for y in sorted(years):
            picked += _best(db, b, aid, years[y], GROW_PER_YEAR)
        if len({_year(b["taken"][m]) for m in picked}) < GROW_YEARS or len(picked) < MIN_PHOTOS:
            continue
        if len(picked) > GROW_MAX:      # many years: the best of each year still, fewer of them
            per = max(1, GROW_MAX // len(years))
            picked = [m for y in sorted(years) for m in _best(db, b, aid, years[y], per)]
        out.append((aid, f"{b['names'][p]} growing up", picked))
    return out


def _pairs(db, b):
    count = {}
    for m, ps in b["who"].items():
        ps = sorted(ps)
        for i in range(len(ps)):
            for j in range(i + 1, len(ps)):
                count.setdefault((ps[i], ps[j]), set()).add(m)
    top = sorted((k for k, v in count.items() if len(v) >= PAIR_MIN), key=lambda k: -len(count[k]))[:PAIRS]
    out = []
    for a, c in top:
        aid = f"pair-{a}-{c}"
        picked = _best(db, b, aid, count[(a, c)], PAIR_SIZE)
        if len(picked) >= MIN_PHOTOS:
            out.append((aid, f"{b['names'][a]} and {b['names'][c]}", picked))
    return out


def _core(b):
    n = {}
    for ps in b["who"].values():
        for p in ps:
            n[p] = n.get(p, 0) + 1
    return [p for p in sorted(n, key=lambda p: -n[p]) if n[p] >= FAMILY_MIN_PHOTOS][:FAMILY_CORE]


def _family(db, b):
    core = set(_core(b))
    if len(core) < 3:
        return []
    need = 3 if len(core) <= 4 else len(core) - 2     # a big family is rarely all in one photo
    pool = {m for m, ps in b["who"].items() if len(ps & core) >= need}
    picked = _best(db, b, "family", pool, FAMILY_SIZE)
    return [("family", "The whole family", picked)] if len(picked) >= MIN_PHOTOS else []


def _portraits(db, b):
    pool = {m for m in b["seen"] if b["sc"][m][1]["faces"] == 1 and b["sc"][m][1]["lead_w"] >= PORTRAIT_W
            and b["sc"][m][0] >= B.GOOD}
    picked = _best(db, b, "portraits", pool, SIZE, per_person=math.ceil(SIZE * B.SHARE))
    return [("portraits", "Portraits", picked)] if len(picked) >= MIN_PHOTOS else []


def _gems(db, b):
    cut = (_now() - GEM_AGE_DAYS * 86400) * 1000
    # Albums you made only: collection also holds folders and events, which take in every photo.
    kept = {r[0] for r in db.execute("""SELECT DISTINCT cm.media_id FROM collection_media cm
                                        JOIN collection c ON c.id = cm.collection_id WHERE c.kind = 'album'""")}
    mine = {r[0] for r in db.execute("SELECT id FROM media WHERE favourite != 0 OR coalesce(rating, 0) > 0")}
    pool = {m for m in b["seen"] if b["sc"][m][0] >= B.GOOD and b["taken"][m] < cut} - kept - mine
    picked = _best(db, b, "gems", pool, SIZE, per_person=math.ceil(SIZE * B.SHARE))
    return [("gems", "Hidden gems", picked)] if len(picked) >= MIN_PHOTOS else []


KINDS = (_family, _pairs, _grow, _portraits, _gems)     # the order they show on the Albums page


def _all(db):
    b = _base(db)
    if not b["seen"]:
        return []
    return [a for k in KINDS for a in k(db, b)]


def _card(aid, name, picked, rows):
    """rows best first, so the best photo is the cover."""
    ts = [r["taken_ms"] // 1000 for r in rows if r["taken_ms"] is not None]
    return {"id": aid, "name": name, "n": len(rows), "cover": rows[0]["content_hash"],
            "t0": min(ts) if ts else None, "t1": max(ts) if ts else None, "auto": True, "people": True}


def albums(db, covers=()):
    """Cards for the Albums page, like best_album.albums. covers: content hashes already on other cards. The same
    best photo tends to top several albums, and a page of identical covers reads as one album repeated, so each
    card takes its best photo not used as a cover yet."""
    out, sc, used = [], None, set(covers)
    for aid, name, picked in _all(db):
        sc = sc or Q.scores(db)
        rows = B._rows(db, sorted(picked, key=lambda m: -sc[m][0]))     # best first: the cover
        if rows:
            fresh = next((r for r in rows if r["content_hash"] not in used), rows[0])
            rows = [fresh] + [r for r in rows if r is not fresh]
            used.add(fresh["content_hash"])
            out.append(S.enrich(db, _card(aid, name, picked, rows), rows))
    return out


def is_id(album_id):
    s = str(album_id)
    return s in ("family", "portraits", "gems") or s.startswith(("grow-", "pair-"))


def album(db, album_id):
    for aid, name, picked in _all(db):
        if aid == album_id:
            rows = sorted(B._rows(db, picked), key=lambda r: -(r["taken_ms"] or 0))
            d = B.columns(rows)
            d["album"] = {"id": aid, "name": name, "n": len(rows), "auto": True, "people": True}
            return d
    raise LookupError("album not found")


def remove(db, album_id, ids):
    if not is_id(album_id):
        raise LookupError("album not found")
    ids = B._ids(ids)
    name = next((n for a, n, _ in _all(db) if a == album_id), "the album")
    with db:
        n = sum(db.execute("INSERT OR IGNORE INTO smart_removed(album, media_id, at) SELECT ?, id, ? FROM media"
                           " WHERE id = ?", (album_id, int(_now()), m)).rowcount for m in ids)
    return {"removed": n, "name": name, "undo": ids}


def restore(db, album_id, ids):
    if not is_id(album_id):
        raise LookupError("album not found")
    ids = B._ids(ids)
    with db:
        db.execute(f"DELETE FROM smart_removed WHERE album = ? AND media_id IN ({','.join('?' * len(ids))})",
                   (album_id, *ids))
    return {"ok": True}
