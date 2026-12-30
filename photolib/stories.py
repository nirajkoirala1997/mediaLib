"""Stories: a few short, curated slideshows for today, built offline from the library.

Recipes, each skipped cleanly when what it needs isn't there (no CLIP index, no faces, no named people):
  on_this_day  "N years ago": today's date in earlier years (falls back to the same week)
  trip         a past trip or event with a place, highlights spread over its days
  together     two named people in the same frame ("With Mira & Arjun")
  person       one named person through the years
  smiles       CLIP: happy, smiling portraits and selfies, boosted by detected faces
  theme        CLIP: a mood that rotates daily (golden hour, mountains, food, celebrations, night, pets)

Deterministic: the same day and the same library give the same stories (choices are seeded by the date).
Read-only: nothing here writes to the database. Slides never include Trash, unreadable files, Live Photo
companion videos, screenshots, forwards/memes, documents or receipts, and bursts are thinned out.

stories(db, ref_date, clip_index=None) -> [story]; each story is
  {id, kind, title, subtitle, cover, link, n, slides: {id, h, t, v, d, ok, l, f, r, ro, lp, place}}
"""
import datetime
import hashlib
import os
import threading

import numpy as np

from . import categories, memory_rank, memory_titles
from .group import MIN_YEAR_MS
from .organize import VISIBLE, live_paired

MIN_SLIDES, MAX_SLIDES, MAX_STORIES = 6, 14, 7
MAX_VIDEOS = 2                     # per story: stills carry a story, a couple of clips liven it up
MAX_VIDEO_S = 90                   # longer videos are films, not moments
NEAR_S = 10 * 60                   # two slides closer than this are the same moment (a burst)
WINDOW_S, PER_WINDOW = 90 * 60, 2  # and at most two slides from any 90-minute stretch
CLIP_Z = 2.2                       # how far above the library's average a photo must match a prompt

SMILES = "happy smiling people portrait selfie"
THEMES = (
    ("golden", "Golden hour", "a photo at sunset in warm golden hour light"),
    ("mountains", "Mountains & trails", "mountains and hiking trails in a landscape"),
    ("food", "Good food & gatherings", "a table of delicious food shared with friends"),
    ("celebrations", "Celebrations", "a celebration with decorations, cake and festive lights"),
    ("night", "Night lights", "city lights at night"),
    ("pets", "Pets", "a pet dog or cat"),
)
JUNK_LABELS = ("meme", "document", "screenshot")

_CACHE, _CACHE_LOCK = {}, threading.Lock()


# ---------- small helpers ----------

def _h(*parts):
    """A stable 0..1 number for these parts (seeded choices and tie-breaks)."""
    d = hashlib.sha1("|".join(map(str, parts)).encode()).digest()
    return int.from_bytes(d[:8], "big") / 2 ** 64


def _choose(seed, items):
    return items[int(_h(seed) * len(items))] if items else None


def _day(ms):
    return datetime.datetime.fromtimestamp(ms / 1000).date()


def _span(years):
    years = sorted(set(years))
    if not years:
        return ""
    return str(years[0]) if years[0] == years[-1] else f"{years[0]} – {years[-1]}"


def _first(name):
    return (name or "").split()[0] if name else name


def _ago(n):
    return "1 year ago" if n == 1 else f"{n} years ago"


# ---------- the pool: every photo a story may use ----------

# Exclude every copy of a muted photo, even when only one copy has a face assignment.
MUTED_HASHES = """(
    SELECT mm.content_hash FROM person mp JOIN face mf ON mf.person_id = mp.id
    JOIN media mm ON mm.id = mf.media_id
    WHERE mp.mute_memories = 1 AND mm.content_hash IS NOT NULL)"""


def _pool(db):
    rows = db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, format, width, height, duration_s, camera_make, camera_model,
               favourite, rating, rel_path FROM (
          SELECT *, {live_paired()} AS paired,
                 row_number() OVER (PARTITION BY content_hash ORDER BY rel_path) AS rn
          FROM media
          WHERE content_hash IS NOT NULL AND taken_ms IS NOT NULL AND taken_ms >= ? AND {VISIBLE} AND content_hash NOT IN {MUTED_HASHES}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired) AND thumb_ok = 1 AND error IS NULL""",
                      (MIN_YEAR_MS,)).fetchall()
    cat_hashes = {r[0] for r in db.execute("""
        SELECT DISTINCT m.content_hash FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
        JOIN media m ON m.id = i.media_id WHERE p.kind = 'category' AND m.content_hash IS NOT NULL""")}
    paper = {r[0] for r in db.execute("SELECT content_hash FROM look WHERE paper >= ?", (categories.PAPER,))}
    out = []
    for r in rows:
        h = r["content_hash"]
        if h in cat_hashes or h in paper:
            continue
        if r["kind"] == "video" and (r["duration_s"] or 0) > MAX_VIDEO_S:
            continue
        camera = " ".join(x for x in (r["camera_make"], r["camera_model"]) if x)
        cat, _, _ = categories.classify(os.path.basename(r["rel_path"]), r["kind"], r["format"],
                                        r["width"], r["height"], camera)
        if cat:
            continue
        out.append({"id": r["id"], "h": h, "s": r["taken_ms"] // 1000, "day": _day(r["taken_ms"]),
                    "video": r["kind"] == "video", "fav": r["favourite"] or 0, "rating": r["rating"] or 0})
    return out


def _faces(db):
    """({hash: faces}, {hash: {person_id}}, {person_id: name}) — empty when the face index hasn't run."""
    counts = {h: n for h, n in db.execute("""
        SELECT m.content_hash, count(*) FROM face f JOIN media m ON m.id = f.media_id
        WHERE coalesce(f.source, '') <> 'rejected' AND m.content_hash IS NOT NULL GROUP BY m.content_hash""")}
    named, names = {}, {}
    for h, pid, name in db.execute("""
        SELECT DISTINCT m.content_hash, p.id, p.name FROM face f JOIN person p ON p.id = f.person_id AND p.auto = 0 AND p.hidden = 0
        JOIN media m ON m.id = f.media_id WHERE m.content_hash IS NOT NULL AND coalesce(f.source, '') <> 'rejected'"""):
        named.setdefault(h, set()).add(pid)
        names[pid] = name
    return counts, named, names


def _places(db):
    """{content_hash: place} from the event (or trip) each photo was grouped into."""
    out = {}
    for h, place, tplace in db.execute("""
        SELECT m.content_hash, p.place, t.place FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
        LEFT JOIN proposal t ON t.id = p.parent_id JOIN media m ON m.id = i.media_id
        WHERE p.kind IN ('event', 'trip') AND m.content_hash IS NOT NULL"""):
        if place or tplace:
            out.setdefault(h, place or tplace)
    return out


# ---------- CLIP (optional) ----------

class _Clip:
    """What the recipes need from a CLIP index: z-scored matches for a prompt, and junk flags."""

    def __init__(self, ix):
        self.ix = ix
        self._scores = None

    def hits(self, prompt, within, k=800):
        """{hash: z} for photos in `within` that match `prompt` clearly better than the library's average."""
        ix = self.ix
        if ix is None or ix.vecs is None or not len(ix.ids):
            return {}
        sims = ix.vecs @ np.asarray(ix.text_vec(prompt), np.float32)
        mu, sd = float(sims.mean()), float(sims.std()) or 1.0
        k = min(k, len(sims))
        top = np.argpartition(-sims, k - 1)[:k] if k < len(sims) else np.arange(len(sims))
        out = {}
        for i in top:
            z = (float(sims[i]) - mu) / sd
            h = ix.ids[i]
            if z >= CLIP_Z and h in within:
                out[h] = z
        return out

    def junk(self):
        """Hashes CLIP sees as a meme, document or screenshot (rules in categories.py miss some)."""
        return set(self.junk_scores())

    def junk_scores(self):
        """{hash: how sure CLIP is, 0.5..1} for what it sees as a meme, document or screenshot."""
        if self._scores is None:
            self._scores = {}
            ix = self.ix
            if ix is not None and ix.vecs is not None and len(ix.ids):
                from .clip import FLAG_PROMPTS
                cls = ix.classes(FLAG_PROMPTS)
                labels = list(cls)
                M = np.stack([np.asarray(cls[label], np.float32) for label in labels])
                logits = 100.0 * (ix.vecs @ M.T)
                logits -= logits.max(1, keepdims=True)
                p = np.exp(logits)
                p /= p.sum(1, keepdims=True)
                best = p.argmax(1)
                bad = [labels.index(label) for label in JUNK_LABELS if label in labels]
                top = p.max(1)
                for i in np.nonzero(np.isin(best, bad) & (top >= 0.5))[0]:
                    self._scores[ix.ids[i]] = float(top[i])
        return self._scores


# ---------- picking slides ----------

def _quality(p, ref, faces, named):
    return (1.2 * p["fav"] + 0.25 * p["rating"] + 0.12 * min(faces.get(p["h"], 0), 3)
            + (0.15 if p["h"] in named else 0) - (0.25 if p["video"] else 0)
            + 0.45 * _h(ref, p["h"]))


def _spread(ranked, used, cap=MAX_SLIDES, per_day=None, near=NEAR_S, window=WINDOW_S, per_window=PER_WINDOW):
    """Best first, skipping near-identical moments: no two slides within `near` seconds, at most `per_window`
    in any `window`, at most `per_day` from one calendar day, at most MAX_VIDEOS videos."""
    got, days, videos = [], {}, 0
    for p in ranked:
        if len(got) >= cap:
            break
        if p["h"] in used or any(q["h"] == p["h"] for q in got):
            continue
        if p["video"] and videos >= MAX_VIDEOS:
            continue
        if per_day and days.get(p["day"], 0) >= per_day:
            continue
        if any(abs(q["s"] - p["s"]) < near for q in got):
            continue
        if sum(1 for q in got if abs(q["s"] - p["s"]) < window) >= per_window:
            continue
        got.append(p)
        days[p["day"]] = days.get(p["day"], 0) + 1
        videos += p["video"]
    return got


def _pick(ranked, used, per_day=None, min_n=MIN_SLIDES):
    """Spread picks; if that leaves too few, relax the burst rules a little (never to bursts). [] if still too few."""
    got = _spread(ranked, used, per_day=per_day)
    if len(got) < min_n:
        got = _spread(ranked, used, per_day=per_day and per_day + 1, near=3 * 60, per_window=3)
    if len(got) < min_n:
        return []
    return sorted(got, key=lambda p: (p["s"], p["h"]))


def _story(kind, key, title, subtitle, link, slides, score, *, subjects=()):
    cover = max(slides, key=lambda p: (score(p), p["h"]))
    return {"id": f"{kind}:{key}", "kind": kind, "title": title, "subtitle": subtitle, "link": link,
            "cover": cover["h"], "ids": [p["id"] for p in slides], "subjects": subjects}


# ---------- recipes ----------

def _on_this_day(C):
    ref, out = C["ref"], []
    by_year, week = {}, {}
    for p in C["pool"]:
        d = p["day"]
        if d.year >= ref.year:
            continue
        try:
            same = d.replace(year=ref.year)
        except ValueError:                                 # 29 February
            same = d.replace(year=ref.year, day=28)
        delta = abs((same - ref).days)
        if delta == 0:
            by_year.setdefault(d.year, []).append(p)
        elif delta <= 3:
            week.setdefault(d.year, []).append(p)
    rank = lambda ps: sorted(ps, key=lambda p: -C["q"](p))
    def years(groups):
        ordered = sorted(groups, reverse=True)
        if C["people"]:
            ordered.sort(key=lambda y: -_event_score(C, groups[y]))
        return ordered

    leftovers = []
    for y in years(by_year):
        slides = _pick(rank(by_year[y]), C["used"])
        if slides and len(out) < 2:
            C["used"].update(p["h"] for p in slides)
            place = C["place_of"](slides)
            day = slides[0]["day"]
            out.append(_story("on_this_day", y, _ago(ref.year - y), " · ".join(filter(None, [
                f"{day.day} {day.strftime('%B')} {y}", place])), "#memories", slides, C["q"]))
        else:
            leftovers += by_year[y]
    if leftovers:
        slides = _pick(rank(leftovers), C["used"], per_day=3)
        if slides:
            C["used"].update(p["h"] for p in slides)
            out.append(_story("on_this_day", "years", "On this day", _span(p["day"].year for p in slides),
                              "#memories", slides, C["q"]))
    if not out:                                            # nothing on the day itself: the same week
        for y in years(week):
            slides = _pick(rank(week[y]), C["used"])
            if slides:
                C["used"].update(p["h"] for p in slides)
                out.append(_story("on_this_day", f"week-{y}", f"This week, {_ago(ref.year - y)}",
                                  " · ".join(filter(None, [str(y), C["place_of"](slides)])), "#memories", slides, C["q"]))
                break
    return out


def _rotation(C, kind, items, score):
    if C["people"]:
        return memory_rank.rotate(items, C["iso"], kind, score)
    start = int(_h(C["iso"], kind) * len(items))
    return items[start:] + items[:start]


def _event_score(C, photos):
    return memory_rank.event(C["scores"], [p["h"] for p in photos], sum(p["fav"] for p in photos))


def _trip(C):
    ref = C["ref"]
    props = C["db"].execute("""
        SELECT id, parent_id, kind, path, name, place, t0, t1 FROM proposal
        WHERE kind IN ('trip', 'event') AND status IN ('proposed', 'approved') AND place IS NOT NULL AND place <> ''
          AND t0 IS NOT NULL""").fetchall()
    children = {}
    for p in props:
        if p["parent_id"] is not None:
            children.setdefault(p["parent_id"], []).append(p["id"])
    members = {}
    for pid, mid in C["db"].execute("SELECT proposal_id, media_id FROM proposal_item"):
        members.setdefault(pid, []).append(mid)
    by_id = C["by_id"]
    cands = []
    for p in props:
        if p["kind"] == "event" and p["parent_id"] in {q["id"] for q in props if q["kind"] == "trip"}:
            continue                                       # its trip stands for it
        if _day(p["t0"]).year >= ref.year:
            continue
        mids = members.get(p["id"], []) + [m for c in children.get(p["id"], []) for m in members.get(c, [])]
        ps = {by_id[m]["h"]: by_id[m] for m in mids if m in by_id and by_id[m]["h"] not in C["used"]}
        if len(ps) >= MIN_SLIDES:
            cands.append((p, list(ps.values())))
    # Trips first (several days away beat an afternoon out), then a daily rotation among them.
    trips = [c for c in cands if c[0]["kind"] == "trip"] or cands
    trips.sort(key=lambda c: c[0]["id"])
    choices = {p["id"]: (p, ps) for p, ps in trips}
    for pid in _rotation(C, "trip", list(choices), lambda i: _event_score(C, choices[i][1])):
        p, ps = choices[pid]
        ndays = len({x["day"] for x in ps})
        slides = _pick(sorted(ps, key=lambda x: -C["q"](x)), C["used"], per_day=max(2, -(-MAX_SLIDES // max(ndays, 1))))
        if not slides:
            continue
        C["used"].update(x["h"] for x in slides)
        d0 = _day(p["t0"])
        name = p["name"] or p["path"].rsplit("/", 1)[-1]
        sub = " · ".join(filter(None, [f"{d0.strftime('%B')} {d0.year}", p["place"] if p["place"] not in name else None]))
        return [_story("trip", p["id"], name, sub, f"#memories/{p['id']}", slides, C["q"])]
    return []


def _together(C):
    named, names = C["named"], C["names"]
    pairs = {}
    for p in C["pool"]:
        ids = sorted(named.get(p["h"], ()))
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pairs.setdefault((ids[i], ids[j]), []).append(p)
    good = sorted((k for k, v in pairs.items() if len(v) >= MIN_SLIDES), key=lambda k: (-len(pairs[k]), k))
    if not C["people"]:
        good = good[:6]
    for a, b in _rotation(C, "together", good, lambda pair: _event_score(C, pairs[pair])):
        slides = _pick(sorted(pairs[(a, b)], key=lambda p: -C["q"](p)), C["used"], per_day=2)
        if not slides:
            continue
        C["used"].update(p["h"] for p in slides)
        title = f"With {_first(names[a])} & {_first(names[b])}"
        sub = _span(p["day"].year for p in slides)
        return [_story("together", f"{a}-{b}", title, sub, f"#search/{names[a]} and {names[b]}", slides, C["q"], subjects=(a, b))]
    return []


def _person(C):
    named, names = C["named"], C["names"]
    per = {}
    for p in C["pool"]:
        for pid in named.get(p["h"], ()):
            per.setdefault(pid, []).append(p)
    good = sorted(pid for pid, ps in per.items() if len(ps) >= MIN_SLIDES)
    for pid in _rotation(C, "person", good, lambda i: C["people"].get(i) or memory_rank.NORMAL):
        ps = [p for p in per[pid] if p["h"] not in C["used"]]
        # Round-robin over the years, best first in each, so the reel covers their whole time in the library.
        years = {}
        for p in sorted(ps, key=lambda p: -C["q"](p)):
            years.setdefault(p["day"].year, []).append(p)
        ranked, ys = [], sorted(years)
        while any(years.values()):
            for y in ys:
                if years[y]:
                    ranked.append(years[y].pop(0))
        slides = _pick(ranked, C["used"], per_day=2)
        if not slides:
            continue
        C["used"].update(p["h"] for p in slides)
        span = _span(p["day"].year for p in slides)
        sub = f"Through the years · {span}" if "–" in span else span
        return [_story("person", pid, names[pid], sub, f"#people/{pid}", slides, C["q"], subjects=(pid,))]
    return []


def _smiles(C):
    if C["clip"].ix is None:
        return []
    hits = C["clip"].hits(SMILES, C["hashes"])
    if not hits:
        return []
    faces = C["faces"]
    score = {h: z + (0.6 if faces.get(h) else (-0.6 if faces else 0)) for h, z in hits.items()}
    ranked = sorted((C["by_hash"][h] for h in score), key=lambda p: -(score[p["h"]] + 0.4 * C["q"](p)))
    slides = _pick(ranked[:240], C["used"], per_day=2)
    if not slides:
        return []
    C["used"].update(p["h"] for p in slides)
    return [_story("smiles", "smiles", "Smiles", _span(p["day"].year for p in slides), "#search/smiling people",
                   slides, lambda p: score.get(p["h"], 0))]


def _theme(C):
    if C["clip"].ix is None:
        return []
    start = C["ref"].toordinal() % len(THEMES)
    for k in range(len(THEMES)):
        key, title, prompt = THEMES[(start + k) % len(THEMES)]
        hits = C["clip"].hits(prompt, C["hashes"])
        ranked = sorted((C["by_hash"][h] for h in hits), key=lambda p: -(hits[p["h"]] + 0.4 * C["q"](p)))
        slides = _pick(ranked[:240], C["used"], per_day=2)
        if slides:
            C["used"].update(p["h"] for p in slides)
            return [_story("theme", key, title, _span(p["day"].year for p in slides), f"#search/{prompt}",
                           slides, lambda p: hits.get(p["h"], 0))]
    return []


RECIPES = (_on_this_day, _trip, _together, _person, _smiles, _theme)


# ---------- build, cache, pack ----------

def _state_key(db, ix):
    # total(VISIBLE): hiding, un-hiding or trashing a photo changes the key, so a cached plan never shows it.
    m = db.execute(f"SELECT count(*), max(id), total(thumb_ok), total(taken_ms), total({VISIBLE}) FROM media").fetchone()
    f = db.execute("SELECT count(*), max(id), total(coalesce(person_id, 0)) FROM face").fetchone()
    p = tuple(tuple(r) for r in db.execute("""
        SELECT id, auto, hidden, mute_memories, name, relation, closeness FROM person
        WHERE auto=0 OR mute_memories=1 ORDER BY id"""))
    q = db.execute("SELECT count(*), max(id), total(t0) FROM proposal").fetchone()
    path = db.execute("PRAGMA database_list").fetchone()[2]
    clip_key = (getattr(ix, "name", None), len(getattr(ix, "ids", ()) or ())) if ix is not None else None
    return (path, tuple(m), tuple(f), p, tuple(q), clip_key)


def build(db, ref, clip_index=None, people=None, scores=None):
    """The day's story plans: [{id, kind, title, subtitle, link, cover, ids}] (no per-photo columns yet)."""
    iso = ref.isoformat()
    pool = [p for p in _pool(db)]
    clip = _Clip(clip_index)
    junk = clip.junk()
    if junk:
        pool = [p for p in pool if p["h"] not in junk]
    faces, named, names = _faces(db)
    places = _places(db)
    C = {"db": db, "ref": ref, "iso": iso, "pool": pool, "used": set(), "clip": clip,
         "faces": faces, "named": named, "names": names,
         "by_id": {p["id"]: p for p in pool}, "by_hash": {p["h"]: p for p in pool},
         "hashes": {p["h"] for p in pool}}
    if people is None:
        people = memory_rank.preferences(db)
    if scores is None:
        scores = memory_rank.photo_scores(db, people)
    C.update(people=people, scores=scores)
    if people:
        # Keep the old star-based heuristic only in libraries without personal preferences.
        C["q"] = lambda p: (scores.get(p["h"], memory_rank.NORMAL) + 0.6 * p["fav"]
                            - 0.15 * p["video"] + 0.25 * _h(iso, p["h"]))
    else:
        C["q"] = lambda p: _quality(p, iso, faces, named)

    def place_of(slides):
        got = [places[p["h"]] for p in slides if p["h"] in places]
        return max(sorted(set(got)), key=got.count) if got else None
    C["place_of"] = place_of

    out = []
    for recipe in RECIPES:
        if len(out) >= MAX_STORIES:
            break
        out += recipe(C)[:MAX_STORIES - len(out)]
    if people:
        out.sort(key=lambda s: -_event_score(C, [C["by_id"][i] for i in s["ids"]]))
    return out


def _pack(db, ids, places):
    if not ids:
        return {k: [] for k in ("id", "h", "t", "v", "d", "ok", "l", "f", "r", "ro", "lp", "place")}
    marks = ",".join("?" * len(ids))
    rows = {r["id"]: r for r in db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error, favourite, rating, rotation,
               CASE WHEN {live_paired()} THEN live_pair_id END AS lp
        FROM media WHERE id IN ({marks})""", ids)}
    rs = [rows[i] for i in ids if i in rows]
    return {
        "id": [r["id"] for r in rs],
        "h": [r["content_hash"] for r in rs],
        "t": [r["taken_ms"] // 1000 if r["taken_ms"] is not None else None for r in rs],
        "v": [1 if r["kind"] == "video" else 0 for r in rs],
        "d": [round(r["duration_s"]) if r["duration_s"] else 0 for r in rs],
        "ok": [1 if r["thumb_ok"] else (2 if r["error"] else 0) for r in rs],
        "l": [1 if r["lp"] else 0 for r in rs],
        "f": [r["favourite"] for r in rs],
        "r": [r["rating"] for r in rs],
        "ro": [r["rotation"] for r in rs],
        "lp": [r["lp"] for r in rs],
        "place": [places.get(r["content_hash"]) for r in rs],
    }


def stories(db, ref, clip_index=None, people=None, scores=None, *, titles=None):
    """Today's stories with fresh per-photo columns. Plans are cached per (day, library state): favouriting a
    photo in a story updates its heart without reshuffling the day's stories."""
    key = (ref.isoformat(), _state_key(db, clip_index))
    with _CACHE_LOCK:
        plans = _CACHE.get(key)
    if plans is None:
        plans = build(db, ref, clip_index, people, scores)
        with _CACHE_LOCK:
            if len(_CACHE) > 8:
                _CACHE.clear()
            _CACHE[key] = plans
    places = _places(db)
    out = []
    titles = titles or memory_titles.Titles(db, relations=True)
    for s in plans:
        slides = _pack(db, s["ids"], places)
        if not slides["id"]:
            continue
        item = {k: v for k, v in s.items() if k not in ("ids", "subjects")}
        years = len({_day(t * 1000).year for t in slides["t"] if t is not None})
        titles.story(item, slides, s["subjects"], years > 1)
        out.append(item | {"n": len(slides["id"]), "slides": slides})
    return out
