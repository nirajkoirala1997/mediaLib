"""Memories — read-only "On this day" photos and past events/trips.

An event is only "photos taken close together", so on its own it isn't a memory. What is shown here leaves out
forwards, quotes, screenshots and documents (_not_moments), goes by the date in the file name when the stored date
is only the day the file was copied (_moment_ms), and needs MIN_MOMENTS pictures or a favourite. Nothing is moved
or changed: the photos stay in their folders, Photos and Search.
"""
import datetime
import os
import threading

from . import categories, memory_rank, memory_titles, stories
from .group import MIN_YEAR_MS
from .organize import VISIBLE, live_paired
from .undated import extract_name_time

_VIS_M = VISIBLE.replace("rel_path", "m.rel_path")
_CAMERA = "coalesce({0}camera_make, '') || coalesce({0}camera_model, '')"

MIN_MOMENTS = 3                    # an event with fewer real photos than this isn't a memory, unless one is a favourite
FAR_MS = 31 * 86400_000            # a stored date this far from the file name's, or from its event, is a copy date
# How sure CLIP must be to leave a picture out. On the real library, people next to signs and banners ("Happy
# Retirement", "I love ...") scored 0.5-0.95 as memes, real quotes and documents 0.98 and up.
JUNK_P, JUNK_P_FACES = 0.75, 0.98

_JUNK, _JUNK_LOCK = {}, threading.Lock()


def _not_moments(db, clip_index):
    """Content hashes that are no moment of anyone's life: forwards, quotes, screenshots, documents. From what the
    scans stored (category folders, file names, paper look, CLIP, faces); favourites always stay. Cached."""
    key = (stories._state_key(db, clip_index),
           db.execute("SELECT count(*), total(favourite) FROM media").fetchone()[:],
           db.execute("SELECT count(*) FROM look").fetchone()[0],
           db.execute("SELECT count(*), max(rowid) FROM proposal_item").fetchone()[:])
    with _JUNK_LOCK:
        if key in _JUNK:
            return _JUNK[key]
    faces = {r[0] for r in db.execute("""SELECT DISTINCT m.content_hash FROM face f JOIN media m ON m.id = f.media_id
                                         WHERE coalesce(f.source, '') <> 'rejected' AND m.content_hash IS NOT NULL""")}
    out = {r[0] for r in db.execute("""
        SELECT DISTINCT m.content_hash FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
        JOIN media m ON m.id = i.media_id WHERE p.kind = 'category' AND m.content_hash IS NOT NULL""")}
    out |= {r[0] for r in db.execute("SELECT content_hash FROM look WHERE paper >= ?", (categories.PAPER,))} - faces
    for r in db.execute(f"""SELECT content_hash, rel_path, kind, format, width, height, {_CAMERA.format('')} AS camera
                            FROM media WHERE content_hash IS NOT NULL AND {VISIBLE}"""):
        if categories.classify(os.path.basename(r["rel_path"]), r["kind"], r["format"],
                               r["width"], r["height"], r["camera"])[0]:
            out.add(r["content_hash"])
    for h, p in stories._Clip(clip_index).junk_scores().items():
        if p >= (JUNK_P_FACES if h in faces else JUNK_P):
            out.add(h)
    out -= {r[0] for r in db.execute("SELECT content_hash FROM media WHERE favourite = 1")}
    with _JUNK_LOCK:
        _JUNK.clear()
        _JUNK[key] = out
    return out


def _moment_ms(r):
    """When the photo was taken: the date in its name if it has no camera data and the stored one is far from it
    (WhatsApp files only carry the day they were copied)."""
    ms = r["taken_ms"]
    if ms is None or r["camera"]:
        return ms
    named = extract_name_time(os.path.basename(r["rel_path"]))
    return named if named is not None and abs(named - ms) > FAR_MS else ms


def _belongs(p, ms):
    """Is a photo of this date part of the event? `t0` is its first photo; `t1` may have been stretched by a copy date."""
    return ms is None or p["t0"] is None or p["t0"] < MIN_YEAR_MS or p["kind"] == "trip" or abs(ms - p["t0"]) <= FAR_MS


def _parse_day(day=None):
    """Return (ref_year, month, dd, iso_date) from None, date/datetime, 'YYYY-MM-DD', or 'MM-DD'."""
    now_date = datetime.date.today()
    if day is None:
        return now_date.year, now_date.month, now_date.day, now_date.isoformat()
    if isinstance(day, datetime.datetime):
        d = day.date()
        return d.year, d.month, d.day, d.isoformat()
    if isinstance(day, datetime.date):
        return day.year, day.month, day.day, day.isoformat()
    if not isinstance(day, str):
        raise ValueError("day must be YYYY-MM-DD or MM-DD")
    s = day.strip()
    parts = s.split("-")
    if len(parts) == 3:
        try:
            d = datetime.date.fromisoformat(s)
        except ValueError as e:
            raise ValueError("bad date; use YYYY-MM-DD or MM-DD") from e
        return d.year, d.month, d.day, d.isoformat()
    if len(parts) == 2 and all(p.isdigit() for p in parts):
        mm, dd = int(parts[0]), int(parts[1])
        try:
            datetime.date(2024, mm, dd)      # validate month/day allowing 02-29
        except ValueError as e:
            raise ValueError("bad month/day; use YYYY-MM-DD or MM-DD") from e
        return now_date.year, mm, dd, f"{now_date.year:04d}-{mm:02d}-{dd:02d}"
    raise ValueError("day must be YYYY-MM-DD or MM-DD")


def _local_date(ms):
    return datetime.datetime.fromtimestamp(ms / 1000).date()


def _spans_on_this_day(d0, d1, ref_year, month, day):
    """Latest year `< ref_year` where [d0, d1] contains (year, month, day), else None."""
    top = min(d1.year, ref_year - 1)
    for y in range(top, d0.year - 1, -1):
        try:
            t = datetime.date(y, month, day)
        except ValueError:
            continue
        if d0 <= t <= d1:
            return y
    return None


def _pack(rows, extra=None, when=None):
    """`when`: {id: ms}, the dates to show instead of the stored ones."""
    when = when or {}
    ms = [when.get(r["id"], r["taken_ms"]) for r in rows]
    out = {
        "id": [r["id"] for r in rows],
        "h": [r["content_hash"] for r in rows],
        "t": [t // 1000 if t is not None else None for t in ms],
        "v": [1 if r["kind"] == "video" else 0 for r in rows],
        "d": [round(r["duration_s"]) if r["duration_s"] else 0 for r in rows],
        "ok": [1 if r["thumb_ok"] else (2 if r["error"] else 0) for r in rows],
        "l": [1 if r["paired"] else 0 for r in rows],
        "f": [r["favourite"] for r in rows],
        "r": [r["rating"] for r in rows],
        "ro": [r["rotation"] for r in rows],
    }
    if extra:
        out.update(extra)
    return out


def _proposal_cards(db, ref_year, month, dd, junk=frozenset(), *, photo_scores=None, scores=None, titles=None):
    """Build past event & trip cards (approved or proposed) with covers, counts, and On-this-day flags."""
    props = db.execute("""
        SELECT id, parent_id, kind, path, name, place, t0, t1, status
        FROM proposal
        WHERE kind IN ('event', 'trip') AND status IN ('proposed', 'approved')
        ORDER BY coalesce(t0, 0) DESC, kind = 'trip' DESC, id DESC""").fetchall()
    if not props:
        return []

    by_id = {p["id"]: p for p in props}
    item_rows = db.execute(f"""
        SELECT i.proposal_id, m.id, m.content_hash, m.taken_ms, m.kind, m.thumb_ok, m.favourite, m.rel_path,
               {_CAMERA.format('m.')} AS camera
        FROM proposal_item i
        JOIN media m ON m.id = i.media_id
        WHERE m.content_hash IS NOT NULL AND {_VIS_M} AND m.content_hash NOT IN {stories.MUTED_HASHES}
          AND NOT (m.kind = 'video' AND {live_paired('m')})
        ORDER BY m.kind = 'video', m.thumb_ok DESC, m.taken_ms IS NULL, m.taken_ms, m.rel_path""").fetchall()

    direct = {}
    for r in item_rows:
        pid = r["proposal_id"]
        if pid not in by_id or r["content_hash"] in junk:
            continue
        ms = _moment_ms(r)
        if _belongs(by_id[pid], ms):
            direct.setdefault(pid, []).append((r, ms))

    children = {}
    for p in props:
        if p["parent_id"] in by_id:
            children.setdefault(p["parent_id"], []).append(p["id"])

    cards = []
    for p in props:
        pid = p["id"]
        pids = [pid] + children.get(pid, []) if p["kind"] == "trip" else [pid]
        seen, fav = {}, False
        min_ms = max_ms = None
        cover = None
        for cid in pids:
            for r, ms in direct.get(cid, ()):
                h = r["content_hash"]
                fav = fav or bool(r["favourite"])
                if h not in seen:
                    seen[h] = r
                    if cover is None:
                        cover = h
                if ms is not None and ms >= MIN_YEAR_MS:
                    min_ms = ms if min_ms is None or ms < min_ms else min_ms
                    max_ms = ms if max_ms is None or ms > max_ms else max_ms
        if not seen or (len(seen) < MIN_MOMENTS and not fav):
            continue
        # The dates of the photos shown: the stored ones may come from a copy date or a left-out forward.
        t0 = min_ms if min_ms is not None else p["t0"]
        t1 = max_ms if max_ms is not None else p["t1"]
        if t0 is None:
            continue
        if t1 is None or t1 < t0:
            t1 = t0
        d0, d1 = _local_date(t0), _local_date(t1)
        if d0.year >= ref_year:
            continue
        otd_year = _spans_on_this_day(d0, d1, ref_year, month, dd)
        if scores is not None:
            scores[pid] = memory_rank.event(photo_scores, seen, sum(bool(r["favourite"]) for r in seen.values()))
        cards.append({
            "id": pid,
            "parent_id": p["parent_id"],
            "kind": p["kind"],
            "status": p["status"],
            "name": p["name"] or p["path"].rsplit("/", 1)[-1],
            "place": p["place"],
            "path": p["path"],
            "year": otd_year or d0.year,
            "t0": t0 // 1000,
            "t1": t1 // 1000,
            "n": len(seen),
            "cover": cover,
            "title": titles.title(seen) if titles else None,
            "on_this_day": otd_year is not None,
        })
    return cards


def _event_memories(db, event_id, clip_index=None, titles=None):
    """Read-only columnar view of a single event or trip proposal, without what isn't a moment (`left_out` counts it).
    An event with nothing else in it (an old link) is shown whole."""
    p = db.execute("""
        SELECT id, parent_id, kind, path, name, place, t0, t1, status
        FROM proposal
        WHERE id = ? AND kind IN ('event', 'trip') AND status IN ('proposed', 'approved')""",
                   (event_id,)).fetchone()
    if p is None:
        raise LookupError("memory not found")
    pids = [p["id"]]
    if p["kind"] == "trip":
        pids += [r[0] for r in db.execute(
            "SELECT id FROM proposal WHERE parent_id = ? AND status IN ('proposed', 'approved')",
            (p["id"],))]
    marks = ",".join("?" * len(pids))
    rows = db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error,
               paired, favourite, rating, rotation, rel_path, pid, {_CAMERA.format('')} AS camera FROM (
          SELECT m.*, i.proposal_id AS pid, {live_paired('m')} AS paired,
                 row_number() OVER (PARTITION BY m.content_hash ORDER BY m.rel_path) AS rn
          FROM proposal_item i
          JOIN media m ON m.id = i.media_id
          WHERE i.proposal_id IN ({marks}) AND m.content_hash IS NOT NULL AND {_VIS_M} AND m.content_hash NOT IN {stories.MUTED_HASHES}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired)
        ORDER BY taken_ms IS NULL, taken_ms, rel_path""", pids).fetchall()
    junk = _not_moments(db, clip_index)
    props = {r["id"]: r for r in db.execute(f"SELECT id, kind, t0 FROM proposal WHERE id IN ({marks})", pids)}
    when = {r["id"]: _moment_ms(r) for r in rows}
    real = [r for r in rows if r["content_hash"] not in junk and _belongs(props[r["pid"]], when[r["id"]])]
    left_out = len(rows) - len(real) if real else 0
    rows = sorted(real or rows, key=lambda r: (when[r["id"]] is None, when[r["id"]] or 0, r["rel_path"]))
    dated = [when[r["id"]] for r in rows if when[r["id"]] is not None and when[r["id"]] >= MIN_YEAR_MS]
    t0, t1 = (min(dated), max(dated)) if dated else (p["t0"], p["t1"])
    ev = {
        "id": p["id"],
        "kind": p["kind"],
        "status": p["status"],
        "name": p["name"] or p["path"].rsplit("/", 1)[-1],
        "place": p["place"],
        "path": p["path"],
        "t0": t0 // 1000 if t0 else None,
        "t1": t1 // 1000 if t1 else None,
        "n": len(rows),
        "left_out": left_out,
        "title": titles.title(r["content_hash"] for r in rows) if titles else None,
    }
    from . import places                                # the route between its places, in time order (P2.1e)
    ev["route"] = places.stops(db, [r["content_hash"] for r in rows])
    return _pack(rows, {"event": ev, "years": [], "on_this_day": [], "events": []}, when)


_AUTO = object()


def _story_day(y, m, d):
    try:
        return datetime.date(y, m, d)
    except ValueError:                                 # "02-29" in a year without one
        return datetime.date(y, m, 28)


def _clip_index():
    try:
        from . import clip
        return clip.get()
    except Exception:                                  # no models, no index, onnxruntime missing: no CLIP stories
        return None


def memories(db, today=None, event_id=None, clip_index=_AUTO, *, relations=True):
    """Read-only Memories payload: 'On this day' photos from earlier years plus past events & trips,
    and today's Stories (stories.py). `clip_index`: a CLIP index, None for none, default the best available."""
    if clip_index is _AUTO:
        clip_index = _clip_index()
    titles = memory_titles.Titles(db, relations)
    if event_id is not None:
        return _event_memories(db, int(event_id), clip_index, titles)

    ref_year, month, dd, ref_iso = _parse_day(today)
    all_rows = db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error,
               paired, favourite, rating, rotation, rel_path, {_CAMERA.format('')} AS camera FROM (
          SELECT *, {live_paired()} AS paired,
                 row_number() OVER (PARTITION BY content_hash ORDER BY rel_path) AS rn
          FROM media
          WHERE content_hash IS NOT NULL AND taken_ms IS NOT NULL AND taken_ms >= ? AND {VISIBLE} AND content_hash NOT IN {stories.MUTED_HASHES}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired)
        ORDER BY taken_ms ASC, rel_path""", (MIN_YEAR_MS,)).fetchall()

    junk = _not_moments(db, clip_index)
    by_year, when = {}, {}
    for r in all_rows:
        if r["content_hash"] in junk:
            continue
        ms = _moment_ms(r)
        d = _local_date(ms)
        if d.year < ref_year and d.month == month and d.day == dd:
            by_year.setdefault(d.year, []).append(r)
            when[r["id"]] = ms
    for rs in by_year.values():
        rs.sort(key=lambda r: (when[r["id"]], r["rel_path"]))

    people = memory_rank.preferences(db)
    photo_scores = memory_rank.photo_scores(db, people)
    scores = {} if people else None
    cards = _proposal_cards(db, ref_year, month, dd, junk, photo_scores=photo_scores, scores=scores, titles=titles)
    otd_cards = [c for c in cards if c["on_this_day"]]
    otd_cards.sort(key=lambda c: (-c["year"], c["kind"] != "trip", -c["n"], -c["t0"]))

    cards = memory_rank.order(cards, scores, ref_iso)
    otd_cards = memory_rank.order(otd_cards, scores, ref_iso)

    flat_rows, g_idx, years = [], [], []
    for k, y in enumerate(sorted(by_year, reverse=True)):
        yrs = by_year[y]
        ev_names = [c["name"] for c in otd_cards if c["year"] == y and c["kind"] == "event"]
        trip_names = [c["name"] for c in otd_cards if c["year"] == y and c["kind"] == "trip"]
        years.append({
            "year": y,
            "label": str(y),
            "n": len(yrs),
            "events": ev_names or trip_names,
        })
        for r in yrs:
            flat_rows.append(r)
            g_idx.append(k)

    return _pack(flat_rows, {
        "day": f"{month:02d}-{dd:02d}",
        "ref_date": ref_iso,
        "g": g_idx,
        "years": years,
        "on_this_day": otd_cards,
        "events": cards,
        "stories": stories.stories(db, _story_day(ref_year, month, dd), clip_index, people, photo_scores, titles=titles),
    }, when)
