"""Occasion labels, step 2: score an event or trip against the occasion list (photolib/occasions.py).

  ./run.command photolib.occasion_score check 2025-10-02      every event on that day, with its evidence
  ./run.command photolib.occasion_score report [--year 2024]  what it would suggest for every event (dry run)

Read-only: the commands open library.db read-only (no schema upgrade either), and nothing here writes to it. Storing labels and showing them in Review come later.

Four kinds of clue, each judged over the whole event, never one photo:
  date   the event's days fit a festival that year (festivals.json, a day either side)
  looks  enough of its photos match the occasion's image prompts clearly better than generic and junk prompts
  text   words on banners, cakes, cards and signs, from the text already read in its photos (OCR)
  faces  the occasion's kind of company: a family (several named people), a crowd, or one named person (birthday)
plus, for occasions that span days (a trek), "days": the event lasts that long.

Without the owner marking anything right or wrong, the rules lean to saying nothing: a missing label costs nothing,
a wrong one is what people notice. An occasion without a date must be the event's clearly most unusual look.

A label needs two kinds of clue to agree ("likely", asked as a question) and three for "sure". A festival always needs
its date and something in the photos themselves (looks or text): a date with family around is just a family day. A
birthday always needs its person and the words ("happy birthday" on a cake, card or banner). Festivals of one region (Losoong, Saga Dawa...) only count there. A folder you named
yourself ("Meghalaya trip") only takes a "sure" suggestion. With no image index the best an
event gets is "likely". When the two best occasions are about as strong, nothing is suggested.

score(Evidence) -> Result is pure (no database, no models) so the rules can be tested and tuned on their own;
evidence(db, proposal_id, clip_index) gathers an Evidence from the library.
"""
import argparse
import json
import re
import sqlite3
import statistics
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

from . import occasions as oc

# ---------- thresholds (tuned with the dry-run report on a real library) ----------
LOOK_MARGIN = 0.025       # cosine: an occasion's prompts must beat every generic and junk prompt by this
LOOK_SHARE = 0.25         # share of the event's indexed photos that must look the part...
LOOK_MIN_HITS = 3         # ...and at least this many of them
LOOK_LIFT = 2.0           # ...and at least this many times the share in the whole library: the image model sees
                          # "traditional clothes" on every family day, so only what is unusual for you counts
LOOK_BASE_FLOOR = 0.03    # a rarer look than this counts as this common: a little noise on a rare occasion is not a
                          # big lift (graduation, 2.5% of the library, kept beating school event, 5%)
LOOK_TOP = 1.25           # an occasion without a date (puja, wedding, school event...) must look more like itself
                          # than like anything else: the most unusual look of the event, ahead of the next by this
LOOK_MIN_PHOTOS = 6       # fewer indexed photos than this: looks can't count (too few to judge)
INDEX_COVER = 0.6         # under this share indexed: "waiting for index" unless it is already sure
CROWD_FACES = 4           # a photo with this many faces is a crowd photo...
CROWD_SHARE = 0.3         # ...and this share of crowd photos makes a crowd
FAMILY_NAMED = 3          # named people, each in...
FAMILY_MIN_PHOTOS = 2     # ...at least this many photos, make a family gathering
PERSON_SHARE = 0.5        # a birthday's person is in at least this share of the photos
BROADER = {"graduation": "school_event"}   # too close between these two: say the broader one
TIE = 0.15                # the two best occasions closer than this (same level): too close to call
DAY_START_H = 4           # a day runs 04:00 -> 04:00, as in group.DAY_START_H

SURE, LIKELY = "sure", "likely"
RULES = 1                 # bump when the rules change, so stored suggestions show which rules made them


@dataclass
class Evidence:
    """What is known about one event or trip. Counts are per unique photo (content hash)."""
    days: list                                   # dates (04:00 day boundary)
    photos: int                                  # photos judged (junk such as screenshots left out)
    indexed: int = 0                             # of them, with an image vector
    has_index: bool = False                      # an image index exists (else looks can't count, and nothing waits)
    looks: dict = field(default_factory=dict)    # occasion key -> photos that look the part
    looks_base: dict = field(default_factory=dict)  # occasion key -> share of the whole library that looks the part
    text: dict = field(default_factory=dict)     # occasion key -> {content hash: [clue words]}
    faces: dict = field(default_factory=dict)    # content hash -> faces found (not "not a face")
    named: dict = field(default_factory=dict)    # content hash -> {person id} named in it
    names: dict = field(default_factory=dict)    # person id -> name
    region: str | None = None                    # occasions.NEPALI | INDIA | None (home)
    folder_named: bool = False                   # the folder already has a name you gave it: only "sure" will do


@dataclass
class Result:
    status: str                                  # labelled | none | too_close | waiting
    occasion: str | None = None
    name: str | None = None                      # "Tihar", "Diwali", "Mira's birthday"
    level: str | None = None                     # sure | likely
    clues: dict = field(default_factory=dict)    # kind -> detail, for "why"
    runner_up: str | None = None
    candidates: list = field(default_factory=list)   # [(key, level, strength, [clue kinds])], best first


# ---------- clues ----------

def _crowd(ev):
    if not ev.photos:
        return None
    crowd = sum(1 for n in ev.faces.values() if n >= CROWD_FACES)
    share = crowd / ev.photos
    return {"crowd_photos": crowd, "share": round(share, 2)} if share >= CROWD_SHARE else None


def _per_person(ev):
    per = {}
    for pids in ev.named.values():
        for pid in pids:
            per[pid] = per.get(pid, 0) + 1
    return per


def _family(ev):
    per = _per_person(ev)
    who = sorted((pid for pid, n in per.items() if n >= FAMILY_MIN_PHOTOS), key=lambda p: (-per[p], p))
    if len(who) >= FAMILY_NAMED:
        return {"named": len(who), "who": [ev.names.get(p, str(p)) for p in who[:6]]}
    return None


def _person(ev):
    """The one named person in at least PERSON_SHARE of the photos (the most frequent if several)."""
    if not ev.photos:
        return None
    per = _per_person(ev)
    best = sorted(per.items(), key=lambda kv: (-kv[1], kv[0]))
    if best and best[0][1] / ev.photos >= PERSON_SHARE:
        pid, n = best[0]
        return {"person": pid, "who": ev.names.get(pid, str(pid)), "photos": n, "share": round(n / ev.photos, 2)}
    return None


def _lifts(ev):
    """{occasion key: lift} for the looks that pass the share rules: share here / share in the whole library."""
    out = {}
    if not ev.looks_base or ev.indexed < LOOK_MIN_PHOTOS:
        return out
    for k, n in ev.looks.items():
        base = ev.looks_base.get(k)
        if base and n >= LOOK_MIN_HITS and n / ev.indexed >= LOOK_SHARE:
            out[k] = n / ev.indexed / max(base, LOOK_BASE_FLOOR)
    return out


def _top_look(ev, key):
    """True when `key` is clearly the event's most unusual look (or there is no library baseline to judge by)."""
    lifts = _lifts(ev)
    if not lifts:
        return True
    mine = lifts.get(key, 0.0)
    kin = {key, BROADER.get(key)} | {k for k, b in BROADER.items() if b == key}     # graduation ~ school event
    others = [v for k, v in lifts.items() if k not in kin]
    return mine >= max(others, default=0.0) * LOOK_TOP


def clues(ev, o):
    """{clue kind: detail} that hold for occasion `o` (an occasions.Occasion) on this event."""
    out = {}
    if o.festival:
        fit = oc.festival_fit(o.festival, ev.days)
        if fit:
            out["date"] = {"fit": fit, "festival": o.festival}
    n = ev.looks.get(o.key, 0)
    base = max(ev.looks_base.get(o.key, 0.0), LOOK_BASE_FLOOR) if ev.looks_base else 0.0
    if ev.indexed >= LOOK_MIN_PHOTOS and n >= LOOK_MIN_HITS and n / ev.indexed >= max(LOOK_SHARE, LOOK_LIFT * base) \
            and (o.festival or _top_look(ev, o.key)):
        out["looks"] = {"photos": n, "of": ev.indexed, "share": round(n / ev.indexed, 2)}
        if base:
            out["looks"]["lift"] = round(n / ev.indexed / base, 1)
    hits = {h: w for h, w in ev.text.get(o.key, {}).items() if w}
    if hits:
        words = sorted({x for w in hits.values() for x in w})
        out["text"] = {"photos": len(hits), "words": words[:6]}
    f = {oc.FAMILY: _family, oc.CROWD: _crowd, oc.PERSON: _person}.get(o.faces)
    got = f(ev) if f else None
    if o.faces == oc.FAMILY and not got:
        got = _crowd(ev)                         # a festival at a crowded venue counts as company too
    if got:
        out["faces"] = {"kind": o.faces, **got}
    if o.min_days > 1 and len(set(ev.days)) >= o.min_days:
        out["days"] = {"days": len(set(ev.days))}
    return out


def _strength(c):
    """For ranking occasions that reach the same level."""
    s = 0.0
    if "date" in c:
        s += 1.0 if c["date"]["fit"] == "main" else 0.5
    if "looks" in c:
        s += 0.5 + min(c["looks"]["share"] / (2 * LOOK_SHARE), 1.0)
    if "text" in c:
        s += 1.0 + 0.1 * min(c["text"]["photos"] - 1, 5)
    if "faces" in c:
        s += 1.0
    if "days" in c:
        s += 0.5
    return s


def _level(ev, o, c):
    """sure | likely | None for occasion o with clues c."""
    if not o.held_in(ev.region):
        return None                              # Losoong in Guwahati is a December day in Guwahati
    if o.festival and "date" not in c:
        return None
    if o.needs_person and not {"faces", "text"} <= set(c):
        return None                              # you are in most of your own photos: a cake-ish day out with you
                                                 # is not your birthday without "happy birthday" written somewhere
    if not ({"looks", "text"} & set(c)):
        return None                              # date, company and length alone say nothing about what happened
    n = len(set(c) - {"days"})                   # lasting two days is a condition for a trek, not evidence of one
    if n >= 3 and ev.has_index:
        return SURE
    return LIKELY if n >= 2 else None


def name_of(o, ev, c):
    if o.needs_person and "faces" in c:
        return f"{c['faces']['who']}'s birthday"
    return oc.name(o.key, ev.region)


def score(ev, exclude=()):
    """The suggestion for one event: Result(status, occasion, name, level, clues, ...). exclude: occasion keys never to
    suggest (ones you said "Not this" to)."""
    rank = {SURE: 2, LIKELY: 1}
    cands = []
    for o in oc.OCCASIONS:
        if o.key in exclude:
            continue
        c = clues(ev, o)
        lvl = _level(ev, o, c)
        if lvl:
            cands.append((o, lvl, _strength(c), c))
    cands.sort(key=lambda t: (-rank[t[1]], -t[2], t[0].key))
    listing = [(o.key, lvl, round(s, 2), sorted(c)) for o, lvl, s, c in cands]
    waiting = ev.has_index and ev.photos > 0 and ev.indexed < INDEX_COVER * ev.photos
    if waiting:                                  # unread photos could still point elsewhere (a wedding, not Tihar)
        return Result("waiting", candidates=listing)
    if not cands:
        return Result("none", candidates=listing)
    o, lvl, s, c = cands[0]
    if len(cands) > 1:
        o2, lvl2, s2, c2 = cands[1]
        if lvl2 == lvl and s - s2 < TIE:
            if BROADER.get(o.key) == o2.key:
                o, c = o2, c2                    # graduation or school event: a school event
            elif BROADER.get(o2.key) != o.key:
                return Result("too_close", runner_up=o2.key, candidates=listing)
            cands = [t for t in cands if t[0] is o] + [t for t in cands if t[0] is not o]
    if ev.folder_named and lvl != SURE:
        return Result("kept_name", candidates=listing)
    others = [t[0].key for t in cands if t[0] is not o]
    return Result("labelled", o.key, name_of(o, ev, c), lvl, c,
                  runner_up=others[0] if others else None, candidates=listing)


# ---------- gathering evidence from the library ----------

def local_day(ms):
    return datetime.fromtimestamp(ms / 1000 - DAY_START_H * 3600).date()


def _chunks(xs, n=900):
    xs = list(xs)
    for k in range(0, len(xs), n):
        yield xs[k:k + n]


def _default_junk():
    """Screenshots, forwards and documents (categories.classify) and paper-white photos (look.paper)."""
    import os
    from . import categories

    def junk(row, paper):
        if paper is not None and paper >= categories.PAPER:
            return True
        camera = " ".join(x for x in (row["camera_make"], row["camera_model"]) if x)
        return bool(categories.classify(os.path.basename(row["rel_path"]), row["kind"], row["format"],
                                        row["width"], row["height"], camera)[0])
    return junk


def photos_of(db, proposal_id):
    """Visible photos of an event, or of a trip with its events: one row per content hash. proposal_id: an id, or
    a list of ids (the proposals of one folder)."""
    from .organize import VISIBLE, live_paired
    vis = VISIBLE.replace("rel_path", "m.rel_path")
    ids = list(proposal_id) if isinstance(proposal_id, (list, tuple)) else [proposal_id]
    pids = ids + [r[0] for r in db.execute(
        f"SELECT id FROM proposal WHERE parent_id IN ({','.join('?' * len(ids))}) "
        "AND status IN ('proposed', 'approved')", ids)]
    marks = ",".join("?" * len(pids))
    return db.execute(f"""
        SELECT * FROM (
          SELECT m.*, {live_paired('m')} AS paired,
                 row_number() OVER (PARTITION BY m.content_hash ORDER BY m.rel_path) AS rn
          FROM proposal_item i JOIN media m ON m.id = i.media_id
          WHERE i.proposal_id IN ({marks}) AND m.content_hash IS NOT NULL AND m.taken_ms IS NOT NULL AND {vis}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired) AND error IS NULL
        ORDER BY taken_ms, rel_path""", pids).fetchall()


def _region(rows, geo_name=None):
    pts = [(r["lat"], r["lon"]) for r in rows if r["lat"] is not None and r["lon"] is not None]
    if not pts:
        return None
    lat, lon = statistics.median(p[0] for p in pts), statistics.median(p[1] for p in pts)
    if geo_name is None:
        from . import geo
        if not geo.available():
            return None
        geo_name = geo.name
    g = geo_name(lat, lon)
    return oc.region_of(g.get("state"), g.get("country"), lat)


def _has(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None


def _texts(db, hashes):
    out = {}
    if not _has(db, "ocr_scan"):
        return out                               # text not read yet in this library
    for chunk in _chunks(hashes):
        for h, t in db.execute(f"""SELECT s.content_hash, t.text FROM ocr_scan s JOIN ocr_text t ON t.rowid = s.id
                                   WHERE s.content_hash IN ({','.join('?' * len(chunk))})""", chunk):
            out[h] = t
    return out


def _faces(db, hashes):
    faces, named, names = {}, {}, {}
    if not _has(db, "face"):
        return faces, named, names
    for chunk in _chunks(hashes):
        q = ",".join("?" * len(chunk))
        for h, n in db.execute(f"""SELECT m.content_hash, count(*) FROM face f JOIN media m ON m.id = f.media_id
                                   WHERE m.content_hash IN ({q}) AND coalesce(f.source, '') <> 'rejected'
                                   GROUP BY m.content_hash""", chunk):
            faces[h] = n
        for h, pid, nm in db.execute(f"""
                SELECT DISTINCT m.content_hash, p.id, p.name FROM face f JOIN media m ON m.id = f.media_id
                JOIN person p ON p.id = f.person_id AND p.auto = 0
                WHERE m.content_hash IN ({q}) AND coalesce(f.source, '') <> 'rejected'
                  AND p.name IS NOT NULL AND p.name <> ''""", chunk):
            named.setdefault(h, set()).add(pid)
            names[pid] = nm
    return faces, named, names


def _passes(clip_index, rows, margin):
    """(occasion keys, bool matrix photos x occasions): the photo's similarity to the occasion's prompts (averaged)
    beats every generic and junk prompt by `margin`."""
    import numpy as np
    V = clip_index.vecs[rows]
    occ = clip_index.classes({o.key: list(o.prompts) for o in oc.OCCASIONS})
    base = clip_index.classes({p: [p] for p in oc.GENERIC_PROMPTS + oc.JUNK_PROMPTS})
    floor = (V @ np.stack(list(base.values())).T).max(1)
    keys = list(occ)
    S = V @ np.stack([occ[k] for k in keys]).T
    return keys, (S - floor[:, None]) >= margin


_BASE = {}


def looks_baseline(clip_index, margin=LOOK_MARGIN, chunk=20000):
    """{occasion key: share of every indexed photo in the library that looks the part}, once per index."""
    if clip_index is None:
        return {}
    k = (id(clip_index), margin)
    if k not in _BASE:
        n, total = len(clip_index.vecs), {}
        for a in range(0, n, chunk):
            keys, P = _passes(clip_index, list(range(a, min(a + chunk, n))), margin)
            for j, key in enumerate(keys):
                total[key] = total.get(key, 0) + int(P[:, j].sum())
        _BASE[k] = {key: v / n for key, v in total.items() if v} if n else {}
    return _BASE[k]


def looks_counts(clip_index, hashes, margin=LOOK_MARGIN):
    """({occasion key: photos that look the part}, photos with an image vector)."""
    if clip_index is None:
        return {}, 0
    rows = [clip_index.pos[h] for h in hashes if h in clip_index.pos]
    if not rows:
        return {}, 0
    keys, passed = _passes(clip_index, rows, margin)
    return {k: int(passed[:, j].sum()) for j, k in enumerate(keys) if passed[:, j].any()}, len(rows)


def evidence(db, proposal_id, clip_index=None, junk=None, geo_name=None, folder_named=False):
    """Evidence for one event or trip (proposal id). clip_index: a clip.Index or None (no looks clue);
    junk(row, paper) -> bool: photos to leave out (default: screenshots, forwards, documents, paper-white)."""
    rows = photos_of(db, proposal_id)
    junk = junk or _default_junk()
    paper = {}
    for chunk in _chunks([r["content_hash"] for r in rows] if _has(db, "look") else []):
        paper.update(db.execute(f"SELECT content_hash, paper FROM look WHERE content_hash IN "
                                f"({','.join('?' * len(chunk))})", chunk).fetchall())
    rows = [r for r in rows if not junk(r, paper.get(r["content_hash"]))]
    hashes = [r["content_hash"] for r in rows]
    texts = _texts(db, hashes)
    text = {}
    for o in oc.OCCASIONS:
        hits = {h: w for h, t in texts.items() if (w := oc.text_hits(o.key, t))}
        if hits:
            text[o.key] = hits
    faces, named, names = _faces(db, hashes)
    looks, indexed = looks_counts(clip_index, hashes)
    return Evidence(days=sorted({local_day(r["taken_ms"]) for r in rows}), photos=len(rows), indexed=indexed,
                    has_index=clip_index is not None, looks_base=looks_baseline(clip_index),
                    looks=looks, text=text, faces=faces, named=named, names=names, region=_region(rows, geo_name),
                    folder_named=folder_named)


MONTHS = {m.lower() for m in ("January February March April May June July August September October November December "
                                "Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec").split()}
_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?(?:\s*[-–—]\s*\d{1,2})?\s*")


def folder_label(path):
    """The words of a folder's name after its date: '2024-03-30 Meghalaya trip' -> 'Meghalaya trip'."""
    return _DATE_PREFIX.sub("", path.rstrip("/").rsplit("/", 1)[-1]).strip(" -–—_")


def folder_day(path):
    """The date a folder is named for ('2018/2018-05-01 Singtam' -> 2018-05-01), or None."""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", path.rstrip("/").rsplit("/", 1)[-1])
    try:
        return date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


def month_folder(path):
    """'2017/2017-07 July' or '2017-07': a month's leftovers, not one occasion."""
    base = path.rstrip("/").rsplit("/", 1)[-1]
    return bool(re.match(r"^\d{4}-\d{2}(?!-\d)", base)) and folder_label(path).lower() in MONTHS | {""}


def is_named(path, place, edited=0):
    """True when the folder's name says more than its date and place: someone named it ('Meghalaya trip')."""
    words = folder_label(path)
    for p in re.split(r"\s*[,—–]\s*|\s+-\s+", place or ""):
        if p:
            words = re.sub(re.escape(p), "", words, flags=re.I)
    return bool(edited) or bool(re.search(r"[^\W\d_]", re.sub(r"[\s,&—–-]+", " ", words).strip()))


def events(db, day=None, year=None):
    """What to label, one entry per folder: [{"ids", "kind", "path", "place", "t0", "t1", "named"}]. The proposals of
    one folder are one unit (an approved folder can hold several events); a trip stands for the events inside it;
    month folders (a month's leftovers) are left out. `day` keeps folders whose span covers that day (the caller
    checks the photos themselves); `year` those that touch the year."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(proposal)")}
    edited = "edited" if "edited" in cols else "0"
    rows = db.execute(f"""SELECT id, key, parent_id, kind, path, name, place, t0, t1, status, {edited} AS edited
                          FROM proposal WHERE kind IN ('event', 'trip') AND status IN ('proposed', 'approved')
                          AND t0 IS NOT NULL ORDER BY t0, id""").fetchall()
    trips = {r["id"] for r in rows if r["kind"] == "trip"}
    units = {}
    for r in rows:
        if r["parent_id"] in trips or month_folder(r["path"]):
            continue
        u = units.get(r["path"])
        if u is None:
            units[r["path"]] = {"ids": [r["id"]], "key": r["key"], "kind": r["kind"], "path": r["path"], "place": r["place"],
                                "t0": r["t0"], "t1": r["t1"] or r["t0"], "edited": r["edited"]}
        else:
            u["ids"].append(r["id"])
            u["t0"], u["t1"] = min(u["t0"], r["t0"]), max(u["t1"], r["t1"] or r["t0"])
            u["place"] = u["place"] or r["place"]
            u["edited"] = u["edited"] or r["edited"]
            if r["kind"] == "trip":
                u["kind"] = "trip"
    out = []
    for u in units.values():
        d0, d1 = local_day(u["t0"]), local_day(u["t1"])
        if day and not d0 <= day <= d1:
            continue
        if year and not (d0.year <= year <= d1.year):
            continue
        u["id"] = u["ids"][0]
        u["named"] = is_named(u["path"], u["place"], u.pop("edited"))
        out.append(u)
    out.sort(key=lambda u: (u["t0"], u["id"]))
    return out


# ---------- stored labels (event_occasion) ----------

class LabelError(ValueError):
    pass


def _now():
    import time
    return int(time.time() * 1000)


def refresh(db, clip_index=None, junk=None, geo_name=None, progress=None, stop=None):
    """Score every folder and store what changed. Runs after indexing (auto._index): new faces, text or image vectors
    can turn a "none" or "waiting" into a label. Labels you accepted or edited are left alone; occasions you rejected
    are never suggested again. Returns {"scored", "changed", "removed"}.
    Nothing here renames a folder: accepting a label in Review does that, never this run (or auto mode)."""
    if not _has(db, "event_occasion"):
        return {"scored": 0, "changed": 0, "removed": 0}
    junk = junk or _default_junk()
    stored = {r["key"]: r for r in db.execute("SELECT * FROM event_occasion")}
    seen, changed, n = set(), 0, 0
    for u in events(db):
        if stop and stop():
            return {"scored": n, "changed": changed, "removed": 0, "stopped": True}
        key, old = u["key"], stored.get(u["key"])
        seen.add(key)
        if old is not None and old["state"] in ("accepted", "edited"):
            continue
        ev = evidence(db, u["ids"], clip_index, junk=junk, geo_name=geo_name, folder_named=u["named"])
        if not ev.photos:
            continue
        n += 1
        rejected = json.loads(old["rejected"]) if old is not None and old["rejected"] else []
        res = score(ev, exclude=rejected)
        row = {"key": key, "path": u["path"], "status": res.status, "occasion": res.occasion, "name": res.name,
               "level": res.level, "evidence": json.dumps(res.clues, ensure_ascii=False, sort_keys=True, default=str)
               if res.clues else None}
        # "rejected" stays until a new suggestion replaces the one you turned down
        row["state"] = "rejected" if (old is not None and old["state"] == "rejected" and res.status != "labelled") \
            else "suggested"
        if old is not None and all(old[k] == v for k, v in row.items()) and old["rules"] == RULES:
            continue
        with db:
            db.execute("""INSERT INTO event_occasion(key, path, status, occasion, name, level, evidence, state, rejected,
                                                     rules, updated)
                          VALUES (:key, :path, :status, :occasion, :name, :level, :evidence, :state, :rejected, :rules,
                                  :updated)
                          ON CONFLICT(key) DO UPDATE SET path = excluded.path, status = excluded.status,
                            occasion = excluded.occasion, name = excluded.name, level = excluded.level,
                            evidence = excluded.evidence, state = excluded.state, rules = excluded.rules,
                            updated = excluded.updated""",
                       {**row, "rejected": json.dumps(rejected) if rejected else None, "rules": RULES,
                        "updated": _now()})
        changed += 1
    # Suggestions for folders that no longer exist go; your own decisions stay (the key can come back after a
    # regroup, and a rejection must still hold then).
    gone = [k for k, r in stored.items() if k not in seen and r["state"] == "suggested"]
    with db:
        for k in gone:
            db.execute("DELETE FROM event_occasion WHERE key = ? AND state = 'suggested'", (k,))
    out = {"scored": n, "changed": changed, "removed": len(gone)}
    if progress:
        progress(f"occasions: {json.dumps(out)}")
    return out


def _stored(db, key):
    r = db.execute("SELECT * FROM event_occasion WHERE key = ?", (key,)).fetchone()
    if r is None:
        raise LabelError(f"no occasion stored for {key}")
    return r


def accept(db, key):
    """Keep the suggestion. (Review then renames the folder through proposals.rename; this only records it.)"""
    with db:
        r = _stored(db, key)
        if r["status"] != "labelled" or not r["occasion"] or r["state"] == "rejected":
            raise LabelError("nothing suggested to accept")
        db.execute("UPDATE event_occasion SET state = 'accepted', updated = ? WHERE key = ?", (_now(), key))
    return {"ok": True, "name": r["name"]}


def edit(db, key, name, occasion=None):
    """Your own words for what it was ("Didi's wedding"), optionally one of the occasions (for Memories and Search)."""
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise LabelError("name: 1-120 characters")
    if occasion is not None and occasion not in oc.BY_KEY:
        raise LabelError(f"unknown occasion {occasion!r}")
    name = re.sub(r"\s+", " ", name).strip()
    with db:
        _stored(db, key)
        db.execute("""UPDATE event_occasion SET state = 'edited', name = ?, occasion = ?, updated = ?
                      WHERE key = ?""", (name, occasion, _now(), key))
    return {"ok": True}


def reject(db, key):
    """"Not this": the suggested occasion is never suggested for this folder again. The next refresh may find
    another one."""
    with db:
        r = _stored(db, key)
        if not r["occasion"]:
            raise LabelError("nothing suggested to reject")
        rejected = sorted(set(json.loads(r["rejected"] or "[]")) | {r["occasion"]})
        # the suggestion stays stored (for undo) but is no longer shown; the next refresh replaces it
        db.execute("UPDATE event_occasion SET state = 'rejected', rejected = ?, updated = ? WHERE key = ?",
                   (json.dumps(rejected), _now(), key))
    return {"ok": True, "rejected": rejected}


def undo(db, key):
    """Back to a plain suggestion (an accepted or edited label becomes the next refresh's to decide again).
    Rejections are kept."""
    with db:
        _stored(db, key)
        db.execute("UPDATE event_occasion SET state = 'suggested', rules = 0, updated = ? WHERE key = ?", (_now(), key))
    return {"ok": True}


# ---------- for Review ----------

def why(clues):
    """Plain reasons for a suggestion, from its stored clues. Only the occasion's own clue words are ever shown, never
    other text read in the photos (an ID card's number must never appear here)."""
    out = []
    for k, d in (clues or {}).items():
        if k == "date":
            f = oc.name(d["festival"])
            out.append(f"Its date: {f} ({'the main day' if d['fit'] == 'main' else 'the days around it'})")
        elif k == "looks":
            lift = f", {d['lift']:g}× more than usual for you" if d.get("lift") else ""
            out.append(f"How the photos look: {d['photos']} of {d['of']}{lift}")
        elif k == "text":
            out.append("Words in the photos: " + ", ".join(f"“{w}”" for w in d["words"][:3]))
        elif k == "faces":
            if d["kind"] == oc.PERSON:
                out.append(f"{d['who']} is in {d['photos']} of the photos")
            elif d.get("who"):
                out.append("Family: " + ", ".join(d["who"][:4]) + (" and others" if d.get("named", 0) > 4 else ""))
            else:
                out.append(f"A crowd: groups of people in {d.get('crowd_photos', 0)} photos")
    return out


def folder_for(path, name, place=None):
    """The folder name a label gives: '2025/2025-10-02 Gangtok' + Dashain -> '2025-10-02 Dashain at Gangtok'."""
    base = path.rstrip("/").rsplit("/", 1)[-1]
    m = _DATE_PREFIX.match(base)
    date_part = m.group(0).strip() if m else ""
    place = (place or "").split(",")[0].strip()
    label = name if not place or place.lower() in name.lower() else f"{name} at {place}"
    return f"{date_part} {label}".strip()


def for_review(db, keys):
    """{proposal key: {name, occasion, level, state, why}} for keys with something to show: a suggestion, or a label
    you accepted or edited."""
    if not keys or not _has(db, "event_occasion"):
        return {}
    out = {}
    for chunk in _chunks(keys):
        for r in db.execute(f"SELECT * FROM event_occasion WHERE key IN ({','.join('?' * len(chunk))})", chunk):
            if r["state"] in ("accepted", "edited") or (r["state"] == "suggested" and r["status"] == "labelled"):
                out[r["key"]] = {"name": r["name"], "occasion": r["occasion"], "level": r["level"], "state": r["state"],
                                 "why": why(json.loads(r["evidence"])) if r["evidence"] else []}
    return out


def open_count(db):
    """How many folders wait for a yes or no in Clean up › Occasions."""
    if not _has(db, "event_occasion"):
        return 0
    return db.execute("""SELECT count(*) FROM event_occasion e WHERE e.state = 'suggested' AND e.status = 'labelled'
                         AND EXISTS (SELECT 1 FROM proposal p WHERE p.key = e.key)""").fetchone()[0]


def listing(db, per_folder=24):
    """Every folder with something to show (a suggestion, or a label you accepted or edited), approved folders too,
    columnar like /api/organised/dupes: p = section index into `secs`, up to `per_folder` photos each."""
    from .organize import VISIBLE, live_paired
    out = {k: [] for k in ("id", "h", "t", "v", "d", "ok", "l", "p")}
    out["secs"] = []
    if not _has(db, "event_occasion"):
        return out
    rows = db.execute("""SELECT e.*, (SELECT min(id) FROM proposal p WHERE p.key = e.key) AS pid,
                                (SELECT min(t0) FROM proposal p WHERE p.key = e.key) AS t0
                         FROM event_occasion e
                         WHERE e.state IN ('accepted', 'edited') OR (e.state = 'suggested' AND e.status = 'labelled')
                         ORDER BY t0 DESC""").fetchall()
    vis = VISIBLE.replace("rel_path", "m.rel_path")
    for r in rows:
        if r["pid"] is None:
            continue
        ids = [r["pid"]] + [x[0] for x in db.execute("SELECT id FROM proposal WHERE key = ? AND id <> ?",
                                                     (r["key"], r["pid"]))]
        photos = db.execute(f"""
            SELECT m.id, m.content_hash, m.taken_ms, m.kind, m.duration_s, m.thumb_ok, m.error,
                   (m.kind = 'image' AND {live_paired('m')}) AS live
            FROM proposal_item i JOIN media m ON m.id = i.media_id
            WHERE i.proposal_id IN ({','.join('?' * len(ids))}) AND m.content_hash IS NOT NULL AND {vis}
              AND NOT (m.kind = 'video' AND {live_paired('m')})
            GROUP BY m.content_hash ORDER BY m.taken_ms LIMIT ?""", ids + [per_folder]).fetchall()
        if not photos:
            continue
        k = len(out["secs"])
        out["secs"].append({"key": r["key"], "id": r["pid"], "path": r["path"], "name": r["name"], "level": r["level"],
                            "state": r["state"], "why": why(json.loads(r["evidence"])) if r["evidence"] else []})
        for m in photos:
            out["id"].append(m["id"]); out["h"].append(m["content_hash"])
            out["t"].append(m["taken_ms"] // 1000 if m["taken_ms"] is not None else None)
            out["v"].append(1 if m["kind"] == "video" else 0)
            out["d"].append(round(m["duration_s"]) if m["duration_s"] else 0)
            out["ok"].append(1 if m["thumb_ok"] else (2 if m["error"] else 0))
            out["l"].append(1 if m["live"] else 0)
            out["p"].append(k)
    return out


def review_edit(db, p, action, name=None):
    """Review's buttons, for open proposal row p (id, key, path, place): accept renames the folder to the label
    (through proposals.rename, so the rename is kept across regroups like any other); edit renames it to your words;
    reject is "Not this". Never called by auto mode."""
    from . import proposals
    r = _stored(db, p["key"])
    # An approved folder is already on disk (auto mode approves without Review): the label is kept, the folder keeps
    # its name. Renaming it on disk is a separate, explicit move.
    proposed = p["status"] == "proposed" if "status" in p.keys() else True
    if action == "accept":
        if r["status"] != "labelled" or not r["name"] or r["state"] == "rejected":
            raise LabelError("nothing suggested to accept")
        res = proposals.rename(db, p["id"], folder_for(p["path"], r["name"], p["place"])) if proposed \
            else {"ok": True, "path": p["path"]}
        accept(db, p["key"])
        return {**res, "name": r["name"]}
    if action == "edit":
        if not isinstance(name, str) or not name.strip():
            raise LabelError("name: 1-120 characters")
        res = proposals.rename(db, p["id"], folder_for(p["path"], name.strip(), p["place"])) if proposed \
            else {"ok": True, "path": p["path"]}
        edit(db, p["key"], name)
        return res
    if action == "reject":
        return reject(db, p["key"])
    raise LabelError(f"unknown action {action!r}")


# ---------- occasion albums: one automatic album per occasion, no approving ----------

ALBUM_PREFIX = "occ-"


def _album_keys(db):
    """{occasion: [proposal keys]} of folders labelled with it: suggestions and labels you accepted or edited.
    Folders you said "Not this" to are left out."""
    out = {}
    if not _has(db, "event_occasion"):
        return out
    for r in db.execute("""SELECT key, occasion FROM event_occasion WHERE occasion IS NOT NULL
                           AND (state IN ('accepted', 'edited') OR (state = 'suggested' AND status = 'labelled'))"""):
        out.setdefault(r["occasion"], []).append(r["key"])
    return out


def _album_rows(db, keys):
    from .organize import VISIBLE, live_paired
    vis = VISIBLE.replace("rel_path", "m.rel_path")
    rows = []
    for chunk in _chunks(keys, 400):
        rows += db.execute(f"""
            SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error, paired, favourite, rating, rotation
            FROM (
              SELECT m.*, {live_paired('m')} AS paired,
                     row_number() OVER (PARTITION BY m.content_hash ORDER BY m.rel_path) AS rn
              FROM proposal p JOIN proposal_item i ON i.proposal_id = p.id JOIN media m ON m.id = i.media_id
              WHERE p.key IN ({','.join('?' * len(chunk))}) AND m.content_hash IS NOT NULL AND {vis}
            ) WHERE rn = 1 AND NOT (kind = 'video' AND paired)""", chunk).fetchall()
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (r["taken_ms"] is None, -(r["taken_ms"] or 0))):
        if r["content_hash"] not in seen:
            seen.add(r["content_hash"])
            out.append(r)
    return out


def _album_name(key):
    o = oc.BY_KEY[key]
    n = oc.name(key)
    return n if o.kind == oc.FESTIVAL else {"school_event": "School events", "concert": "Concerts", "trek": "Treks",
                                            "wedding": "Weddings", "birthday": "Birthdays", "puja": "Pujas",
                                            "picnic": "Picnics", "graduation": "Graduations",
                                            "sports_day": "Sports days"}.get(key, n)


def albums(db):
    """[{id, name, n, cover, t0, t1, auto: true}] for Albums: one per occasion with labelled folders."""
    out = []
    for key, keys in _album_keys(db).items():
        if key not in oc.BY_KEY:
            continue
        rows = _album_rows(db, keys)
        if not rows:
            continue
        ts = [r["taken_ms"] // 1000 for r in rows if r["taken_ms"] is not None]
        cover = next((r["content_hash"] for r in rows if r["kind"] != "video" and r["thumb_ok"]), rows[0]["content_hash"])
        out.append({"id": ALBUM_PREFIX + key, "name": _album_name(key), "n": len(rows), "cover": cover,
                    "t0": min(ts) if ts else None, "t1": max(ts) if ts else None, "auto": True,
                    "folders": len(keys), "occasion": oc.BY_KEY[key].kind})
        from . import smart_meta
        smart_meta.enrich(db, out[-1], [r for r in rows if r["content_hash"] != cover])
    out.sort(key=lambda a: a["name"].lower())
    return out


def album(db, album_id):
    """One occasion album, columnar like albums.get_album."""
    key = album_id.removeprefix(ALBUM_PREFIX)
    if key not in oc.BY_KEY:
        raise LookupError("album not found")
    rows = _album_rows(db, _album_keys(db).get(key, []))
    return {
        "album": {"id": album_id, "name": _album_name(key), "n": len(rows), "auto": True},
        "id": [r["id"] for r in rows], "h": [r["content_hash"] for r in rows],
        "t": [r["taken_ms"] // 1000 if r["taken_ms"] is not None else None for r in rows],
        "v": [1 if r["kind"] == "video" else 0 for r in rows],
        "d": [round(r["duration_s"]) if r["duration_s"] else 0 for r in rows],
        "ok": [1 if r["thumb_ok"] else (2 if r["error"] else 0) for r in rows],
        "l": [1 if r["paired"] else 0 for r in rows],
        "f": [r["favourite"] for r in rows], "r": [r["rating"] for r in rows], "ro": [r["rotation"] for r in rows],
    }


def album_remove(db, album_id, ids):
    """Removing photos from an occasion album says "Not this" to the folders they're in: the whole folder leaves the
    album and is never suggested for that occasion again. Returns {removed: folders, name, keys}."""
    key = album_id.removeprefix(ALBUM_PREFIX)
    if key not in oc.BY_KEY:
        raise LookupError("album not found")
    if not isinstance(ids, list) or not ids:
        raise LabelError("nothing selected")
    labelled = set(_album_keys(db).get(key, []))
    hit = set()
    for chunk in _chunks([int(x) for x in ids], 400):
        for (k,) in db.execute(f"""SELECT DISTINCT p.key FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
                                   WHERE i.media_id IN ({','.join('?' * len(chunk))})""", chunk):
            if k in labelled:
                hit.add(k)
    # What each folder was before, for Undo: a refresh before Undo re-scores a rejected folder without this occasion,
    # and a label you accepted or edited must come back as yours, so the keys alone aren't enough.
    undo = [dict(db.execute("SELECT key, state, status, occasion, name, level FROM event_occasion WHERE key = ?",
                            (k,)).fetchone()) for k in sorted(hit)]
    for k in sorted(hit):
        reject(db, k)
    return {"removed": len(hit), "name": _album_name(key), "keys": sorted(hit), "undo": undo}


_RESTORABLE = ("suggested", "accepted", "edited")
NAME_MAX = 120                  # as a rename allows


def album_restore(db, undo):
    """Undo album_remove: each folder gets back exactly what it had (from album_remove's undo list), and the occasion
    leaves its "Not this" list. Plain keys (older clients) still work while the row is untouched since Remove."""
    with db:
        for u in undo if isinstance(undo, list) else []:
            if isinstance(u, str):
                r = db.execute("SELECT key, occasion, status, name, level FROM event_occasion WHERE key = ?",
                               (u,)).fetchone()
                if r is None or not r["occasion"]:
                    continue
                u = dict(r) | {"state": "suggested"}
            if not isinstance(u, dict) or u.get("occasion") not in oc.BY_KEY or u.get("state") not in _RESTORABLE:
                continue
            r = db.execute("SELECT rejected FROM event_occasion WHERE key = ?", (u.get("key"),)).fetchone()
            if r is None:
                continue
            said = json.loads(r["rejected"] or "[]")
            # Undo only what Remove did: the occasion must still be on this folder's "Not this" list, or the request
            # could put any label on any folder. The name comes back from the client, so cap it like a rename.
            if u["occasion"] not in said or (u.get("name") is not None and (not isinstance(u["name"], str)
                                                                             or len(u["name"]) > NAME_MAX)):
                continue
            left = [x for x in said if x != u["occasion"]]
            db.execute("""UPDATE event_occasion SET state = ?, status = ?, occasion = ?, name = ?, level = ?,
                          rejected = ?, updated = ? WHERE key = ?""",
                       (u["state"], u.get("status") or "labelled", u["occasion"], u.get("name"), u.get("level"),
                        json.dumps(left) if left else None, _now(), u["key"]))
    return {"ok": True}


def connect_readonly():
    """library.db opened read-only: no schema upgrade, no writes (a dry run must leave the library as it was)."""
    from pathlib import Path
    from . import db as pdb
    if not pdb.FOUND:
        raise pdb.NoLibrary(pdb.NOT_FOUND)
    path = Path(pdb.DB_PATH).resolve()
    # mode=ro on a WAL database still creates library.db-wal and -shm when they aren't there. When there is no -wal
    # the app isn't writing, so the file can be read as immutable: no lock files at all. When the app is running its
    # -wal and -shm exist already and a plain read-only open adds nothing.
    wal = path.with_name(path.name + "-wal")
    query = "?mode=ro" if wal.exists() else "?mode=ro&immutable=1"
    con = sqlite3.connect(path.as_uri() + query, uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    return con


# ---------- command line ----------

def _summary(res):
    if res.status != "labelled":
        extra = f" ({res.runner_up} vs {res.candidates[0][0]})" if res.status == "too_close" else ""
        if res.status == "kept_name" and res.candidates:
            extra = f" (best: {res.candidates[0][0]} {res.candidates[0][1]})"
        return res.status + extra
    why = []
    for k, d in res.clues.items():
        if k == "date":
            why.append(f"date {d['fit']}")
        elif k == "looks":
            why.append(f"looks {d['photos']}/{d['of']}")
        elif k == "text":
            why.append("text " + ", ".join(d["words"][:3]))
        elif k == "faces":
            why.append(f"faces {d['kind']}")
        elif k == "days":
            why.append(f"{d['days']} days")
    return f"{res.name} [{res.level}] · " + "; ".join(why)


def _clip():
    try:
        from . import clip
        return clip.get()
    except Exception as e:                       # no models or no onnxruntime: no looks clue
        print(f"(no image index: {type(e).__name__}: {e})", file=sys.stderr)
        return None


def _unit_evidence(db, u, ix):
    return evidence(db, u["ids"], ix, folder_named=u["named"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="photolib.occasion_score")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ck = sub.add_parser("check", help="every folder with photos on one day, with its evidence")
    ck.add_argument("day", type=date.fromisoformat)
    rp = sub.add_parser("report", help="what would be suggested for every folder (dry run, nothing is stored)")
    rp.add_argument("--year", type=int)
    rp.add_argument("--json", action="store_true")
    sub.add_parser("refresh", help="score every folder and store the suggestions (as after indexing)")
    a = ap.parse_args(argv)
    if a.cmd == "refresh":
        from . import db as pdb
        print(json.dumps(refresh(pdb.connect(), _clip())))
        return
    db, ix = connect_readonly(), _clip()
    if a.cmd == "check":
        print(f"{a.day}: festivals that day: {oc.festivals_on(a.day) or 'none'}")
        for u in events(db, day=a.day):
            ev = _unit_evidence(db, u, ix)
            if a.day not in ev.days:
                continue                         # a stray photo date stretched the folder over this day
            res = score(ev)
            print(f"\n== {u['kind']} {','.join(map(str, u['ids']))}  {u['path']}"
                  + ("  (named by you)" if u["named"] else ""))
            print(f"   days {ev.days[0]}..{ev.days[-1]}, {ev.photos} photos, {ev.indexed} indexed, "
                  f"region {ev.region or 'home (no GPS or no place data)'}")
            print(f"   suggestion: {_summary(res)}")
            for key, lvl, st, kinds in res.candidates[:5]:
                print(f"     {key:18} {lvl:6} {st:4}  {', '.join(kinds)}")
            if res.clues:
                print("   clues: " + json.dumps(res.clues, ensure_ascii=False, default=str))
            top = sorted(ev.looks.items(), key=lambda kv: -kv[1])[:6]
            print(f"   looks (photos; share here vs whole library; needs {LOOK_MIN_HITS}+, {LOOK_SHARE:.0%} and "
                  f"{LOOK_LIFT}x): " + (", ".join(
                      f"{k} {n} ({n / ev.indexed:.0%} vs {ev.looks_base.get(k, 0):.0%})" for k, n in top) or "none"))
            lifts = sorted(_lifts(ev).items(), key=lambda kv: -kv[1])[:6]
            if lifts:
                print(f"   lift (an occasion without a date must be top, {LOOK_TOP}x ahead of the rest): "
                      + ", ".join(f"{k} {v:.1f}x" for k, v in lifts))
            if ev.text:
                print("   text: " + "; ".join(f"{k}: {sorted({w for ws in v.values() for w in ws})[:3]}"
                                           for k, v in ev.text.items()))
            crowd = sum(1 for n in ev.faces.values() if n >= CROWD_FACES)
            print(f"   faces: {len(ev.faces)} photos with faces, {crowd} with {CROWD_FACES}+, "
                  f"named: {sorted({ev.names[p] for ps in ev.named.values() for p in ps})[:8]}")
        return
    counts = {}
    for u in events(db, year=a.year):
        ev = _unit_evidence(db, u, ix)
        if not ev.photos:
            continue
        res = score(ev)
        counts[res.status] = counts.get(res.status, 0) + 1
        if a.json:
            print(json.dumps({"ids": u["ids"], "kind": u["kind"], "path": u["path"], "named": u["named"],
                              "photos": ev.photos, "region": ev.region, **asdict(res)}, ensure_ascii=False, default=str))
        else:
            print(f"{folder_day(u['path']) or ev.days[0]}  {u['path'][:60]:60}  {ev.photos:5}  {_summary(res)}")
    print(f"\n{sum(counts.values())} folders: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())),
          file=sys.stderr if a.json else sys.stdout)


if __name__ == "__main__":
    main()
