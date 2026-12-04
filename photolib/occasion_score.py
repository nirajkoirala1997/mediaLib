"""Occasion labels, step 2: score an event or trip against the occasion list (photolib/occasions.py).

  ./run.command photolib.occasion_score check 2025-10-02      every event on that day, with its evidence
  ./run.command photolib.occasion_score report [--year 2024]  what it would suggest for every event (dry run)

Read-only: nothing here writes to the database. Storing labels and showing them in Review come later.

Four kinds of clue, each judged over the whole event, never one photo:
  date   the event's days fit a festival that year (festivals.json, a day either side)
  looks  enough of its photos match the occasion's image prompts clearly better than generic and junk prompts
  text   words on banners, cakes, cards and signs, from the text already read in its photos (OCR)
  faces  the occasion's kind of company: a family (several named people), a crowd, or one named person (birthday)
plus, for occasions that span days (a trek), "days": the event lasts that long.

A label needs two kinds of clue to agree ("likely", asked as a question) and three for "sure". A festival always needs
its date; a birthday always needs its person; the date alone never labels anything. With no image index the best an
event gets is "likely". When the two best occasions are about as strong, nothing is suggested.

score(Evidence) -> Result is pure (no database, no models) so the rules can be tested and tuned on their own;
evidence(db, proposal_id, clip_index) gathers an Evidence from the library.
"""
import argparse
import json
import statistics
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

from . import occasions as oc

# ---------- thresholds (tuned with the dry-run report on a real library) ----------
LOOK_MARGIN = 0.025       # cosine: an occasion's prompts must beat every generic and junk prompt by this
LOOK_SHARE = 0.25         # share of the event's indexed photos that must look the part...
LOOK_MIN_HITS = 3         # ...and at least this many of them
LOOK_MIN_PHOTOS = 6       # fewer indexed photos than this: looks can't count (too few to judge)
INDEX_COVER = 0.6         # under this share indexed: "waiting for index" unless it is already sure
CROWD_FACES = 4           # a photo with this many faces is a crowd photo...
CROWD_SHARE = 0.3         # ...and this share of crowd photos makes a crowd
FAMILY_NAMED = 3          # named people, each in...
FAMILY_MIN_PHOTOS = 2     # ...at least this many photos, make a family gathering
PERSON_SHARE = 0.5        # a birthday's person is in at least this share of the photos
TIE = 0.15                # the two best occasions closer than this (same level): too close to call
DAY_START_H = 4           # a day runs 04:00 -> 04:00, as in group.DAY_START_H

SURE, LIKELY = "sure", "likely"


@dataclass
class Evidence:
    """What is known about one event or trip. Counts are per unique photo (content hash)."""
    days: list                                   # dates (04:00 day boundary)
    photos: int                                  # photos judged (junk such as screenshots left out)
    indexed: int = 0                             # of them, with an image vector
    has_index: bool = False                      # an image index exists (else looks can't count, and nothing waits)
    looks: dict = field(default_factory=dict)    # occasion key -> photos that look the part
    text: dict = field(default_factory=dict)     # occasion key -> {content hash: [clue words]}
    faces: dict = field(default_factory=dict)    # content hash -> faces found (not "not a face")
    named: dict = field(default_factory=dict)    # content hash -> {person id} named in it
    names: dict = field(default_factory=dict)    # person id -> name
    region: str | None = None                    # occasions.NEPALI | INDIA | None (home)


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


def clues(ev, o):
    """{clue kind: detail} that hold for occasion `o` (an occasions.Occasion) on this event."""
    out = {}
    if o.festival:
        fit = oc.festival_fit(o.festival, ev.days)
        if fit:
            out["date"] = {"fit": fit, "festival": o.festival}
    n = ev.looks.get(o.key, 0)
    if ev.indexed >= LOOK_MIN_PHOTOS and n >= LOOK_MIN_HITS and n / ev.indexed >= LOOK_SHARE:
        out["looks"] = {"photos": n, "of": ev.indexed, "share": round(n / ev.indexed, 2)}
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
    if o.festival and "date" not in c:
        return None
    if o.needs_person and "faces" not in c:
        return None
    if not o.festival and not ({"looks", "text"} & set(c)):
        return None                              # company and length alone say nothing about what happened
    n = len(c)
    if n >= 3 and ev.has_index:
        return SURE
    return LIKELY if n >= 2 else None


def name_of(o, ev, c):
    if o.needs_person and "faces" in c:
        return f"{c['faces']['who']}'s birthday"
    return oc.name(o.key, ev.region)


def score(ev):
    """The suggestion for one event: Result(status, occasion, name, level, clues, ...)."""
    rank = {SURE: 2, LIKELY: 1}
    cands = []
    for o in oc.OCCASIONS:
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
        o2, lvl2, s2, _ = cands[1]
        if lvl2 == lvl and s - s2 < TIE:
            return Result("too_close", runner_up=o2.key, candidates=listing)
    return Result("labelled", o.key, name_of(o, ev, c), lvl, c,
                  runner_up=cands[1][0].key if len(cands) > 1 else None, candidates=listing)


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
    """Visible photos of an event, or of a trip with its events: one row per content hash."""
    from .organize import VISIBLE, live_paired
    vis = VISIBLE.replace("rel_path", "m.rel_path")
    pids = [proposal_id] + [r[0] for r in db.execute(
        "SELECT id FROM proposal WHERE parent_id = ? AND status IN ('proposed', 'approved')", (proposal_id,))]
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


def _texts(db, hashes):
    out = {}
    for chunk in _chunks(hashes):
        for h, t in db.execute(f"""SELECT s.content_hash, t.text FROM ocr_scan s JOIN ocr_text t ON t.rowid = s.id
                                   WHERE s.content_hash IN ({','.join('?' * len(chunk))})""", chunk):
            out[h] = t
    return out


def _faces(db, hashes):
    faces, named, names = {}, {}, {}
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


def looks_counts(clip_index, hashes, margin=LOOK_MARGIN):
    """({occasion key: photos that look the part}, photos with an image vector). A photo counts for an occasion when
    its similarity to the occasion's prompts (averaged) beats every generic and junk prompt by `margin`."""
    if clip_index is None:
        return {}, 0
    import numpy as np
    rows = [clip_index.pos[h] for h in hashes if h in clip_index.pos]
    if not rows:
        return {}, 0
    V = clip_index.vecs[rows]
    occ = clip_index.classes({o.key: list(o.prompts) for o in oc.OCCASIONS})
    base = clip_index.classes({p: [p] for p in oc.GENERIC_PROMPTS + oc.JUNK_PROMPTS})
    floor = (V @ np.stack(list(base.values())).T).max(1)
    keys = list(occ)
    S = V @ np.stack([occ[k] for k in keys]).T
    passed = (S - floor[:, None]) >= margin
    return {k: int(passed[:, j].sum()) for j, k in enumerate(keys) if passed[:, j].any()}, len(rows)


def evidence(db, proposal_id, clip_index=None, junk=None, geo_name=None):
    """Evidence for one event or trip (proposal id). clip_index: a clip.Index or None (no looks clue);
    junk(row, paper) -> bool: photos to leave out (default: screenshots, forwards, documents, paper-white)."""
    rows = photos_of(db, proposal_id)
    junk = junk or _default_junk()
    paper = {}
    for chunk in _chunks([r["content_hash"] for r in rows]):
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
                    has_index=clip_index is not None,
                    looks=looks, text=text, faces=faces, named=named, names=names, region=_region(rows, geo_name))


def events(db, day=None, year=None):
    """Events and trips (proposed or approved) to label: a trip stands for the events inside it."""
    rows = db.execute("""SELECT id, parent_id, kind, path, name, place, t0, t1, status FROM proposal
                         WHERE kind IN ('event', 'trip') AND status IN ('proposed', 'approved') AND t0 IS NOT NULL
                         ORDER BY t0, id""").fetchall()
    trips = {r["id"] for r in rows if r["kind"] == "trip"}
    out = []
    for r in rows:
        if r["parent_id"] in trips:
            continue
        d0, d1 = local_day(r["t0"]), local_day(r["t1"] or r["t0"])
        if day and not d0 <= day <= d1:
            continue
        if year and not (d0.year <= year <= d1.year):
            continue
        out.append(r)
    return out


# ---------- command line ----------

def _summary(res):
    if res.status != "labelled":
        extra = f" ({res.runner_up} vs {res.candidates[0][0]})" if res.status == "too_close" else ""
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


def main(argv=None):
    from . import db as pdb
    ap = argparse.ArgumentParser(prog="photolib.occasion_score")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ck = sub.add_parser("check", help="every event on one day, with its evidence")
    ck.add_argument("day", type=date.fromisoformat)
    rp = sub.add_parser("report", help="what would be suggested for every event (dry run, nothing is stored)")
    rp.add_argument("--year", type=int)
    rp.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    db, ix = pdb.connect(), _clip()
    if a.cmd == "check":
        evs = events(db, day=a.day)
        print(f"{a.day}: {len(evs)} event(s); festivals that day: {oc.festivals_on(a.day) or 'none'}")
        for r in evs:
            ev = evidence(db, r["id"], ix)
            res = score(ev)
            print(f"\n== {r['kind']} {r['id']}  {r['path']}")
            print(f"   days {ev.days[0] if ev.days else '-'}..{ev.days[-1] if ev.days else '-'}, {ev.photos} photos, "
                  f"{ev.indexed} indexed, region {ev.region or 'home'}")
            print(f"   suggestion: {_summary(res)}")
            for key, lvl, s, kinds in res.candidates[:5]:
                print(f"     {key:18} {lvl:6} {s:4}  {', '.join(kinds)}")
            if res.clues:
                print("   clues: " + json.dumps(res.clues, ensure_ascii=False, default=str))
        return
    counts = {}
    for r in events(db, year=a.year):
        ev = evidence(db, r["id"], ix)
        res = score(ev)
        counts[res.status] = counts.get(res.status, 0) + 1
        if a.json:
            print(json.dumps({"id": r["id"], "kind": r["kind"], "path": r["path"], "photos": ev.photos,
                              **asdict(res)}, ensure_ascii=False, default=str))
        else:
            print(f"{local_day(r['t0'])}  {r['path'][:60]:60}  {ev.photos:5}  {_summary(res)}")
    print(f"\n{sum(counts.values())} events: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())),
          file=sys.stderr if a.json else sys.stdout)


if __name__ == "__main__":
    main()
