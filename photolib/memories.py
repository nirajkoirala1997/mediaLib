"""Memories — read-only "On this day" photos and past events/trips."""
import datetime

from . import stories
from .group import MIN_YEAR_MS
from .organize import VISIBLE, live_paired

_VIS_M = VISIBLE.replace("rel_path", "m.rel_path")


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


def _pack(rows, extra=None):
    out = {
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
    if extra:
        out.update(extra)
    return out


def _proposal_cards(db, ref_year, month, dd):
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
        SELECT i.proposal_id, m.id, m.content_hash, m.taken_ms, m.kind, m.thumb_ok
        FROM proposal_item i
        JOIN media m ON m.id = i.media_id
        WHERE m.content_hash IS NOT NULL AND {_VIS_M}
          AND NOT (m.kind = 'video' AND {live_paired('m')})
        ORDER BY m.kind = 'video', m.thumb_ok DESC, m.taken_ms IS NULL, m.taken_ms, m.rel_path""").fetchall()

    direct = {}
    for r in item_rows:
        pid = r["proposal_id"]
        if pid not in by_id:
            continue
        direct.setdefault(pid, []).append(r)

    children = {}
    for p in props:
        if p["parent_id"] in by_id:
            children.setdefault(p["parent_id"], []).append(p["id"])

    cards = []
    for p in props:
        pid = p["id"]
        pids = [pid] + children.get(pid, []) if p["kind"] == "trip" else [pid]
        seen = {}
        min_ms = max_ms = None
        cover = None
        for cid in pids:
            for r in direct.get(cid, ()):
                h = r["content_hash"]
                if h not in seen:
                    seen[h] = r
                    if cover is None:
                        cover = h
                ms = r["taken_ms"]
                if ms is not None and ms >= MIN_YEAR_MS:
                    min_ms = ms if min_ms is None or ms < min_ms else min_ms
                    max_ms = ms if max_ms is None or ms > max_ms else max_ms
        if not seen:
            continue
        t0 = p["t0"] if p["t0"] is not None and p["t0"] >= MIN_YEAR_MS else min_ms
        t1 = p["t1"] if p["t1"] is not None and p["t1"] >= MIN_YEAR_MS else max_ms
        if t0 is None:
            continue
        if t1 is None or t1 < t0:
            t1 = t0
        d0, d1 = _local_date(t0), _local_date(t1)
        if d0.year >= ref_year:
            continue
        otd_year = _spans_on_this_day(d0, d1, ref_year, month, dd)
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
            "on_this_day": otd_year is not None,
        })
    return cards


def _event_memories(db, event_id):
    """Read-only columnar view of a single event or trip proposal."""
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
               paired, favourite, rating, rotation FROM (
          SELECT m.*, {live_paired('m')} AS paired,
                 row_number() OVER (PARTITION BY m.content_hash ORDER BY m.rel_path) AS rn
          FROM proposal_item i
          JOIN media m ON m.id = i.media_id
          WHERE i.proposal_id IN ({marks}) AND m.content_hash IS NOT NULL AND {_VIS_M}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired)
        ORDER BY taken_ms IS NULL, taken_ms, rel_path""", pids).fetchall()
    ev = {
        "id": p["id"],
        "kind": p["kind"],
        "status": p["status"],
        "name": p["name"] or p["path"].rsplit("/", 1)[-1],
        "place": p["place"],
        "path": p["path"],
        "t0": p["t0"] // 1000 if p["t0"] else None,
        "t1": p["t1"] // 1000 if p["t1"] else None,
        "n": len(rows),
    }
    from . import places                                # the route between its places, in time order (P2.1e)
    ev["route"] = places.stops(db, [r["content_hash"] for r in rows])
    return _pack(rows, {"event": ev, "years": [], "on_this_day": [], "events": []})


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


def memories(db, today=None, event_id=None, clip_index=_AUTO):
    """Read-only Memories payload: 'On this day' photos from earlier years plus past events & trips,
    and today's Stories (stories.py). `clip_index`: a CLIP index, None for none, default the best available."""
    if event_id is not None:
        return _event_memories(db, int(event_id))

    ref_year, month, dd, ref_iso = _parse_day(today)
    all_rows = db.execute(f"""
        SELECT id, content_hash, taken_ms, kind, duration_s, thumb_ok, error,
               paired, favourite, rating, rotation FROM (
          SELECT *, {live_paired()} AS paired,
                 row_number() OVER (PARTITION BY content_hash ORDER BY rel_path) AS rn
          FROM media
          WHERE content_hash IS NOT NULL AND taken_ms IS NOT NULL AND taken_ms >= ? AND {VISIBLE}
        ) WHERE rn = 1 AND NOT (kind = 'video' AND paired)
        ORDER BY taken_ms ASC, rel_path""", (MIN_YEAR_MS,)).fetchall()

    by_year = {}
    for r in all_rows:
        d = _local_date(r["taken_ms"])
        if d.year < ref_year and d.month == month and d.day == dd:
            by_year.setdefault(d.year, []).append(r)

    cards = _proposal_cards(db, ref_year, month, dd)
    otd_cards = [c for c in cards if c["on_this_day"]]
    otd_cards.sort(key=lambda c: (-c["year"], c["kind"] != "trip", -c["n"], -c["t0"]))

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
        "stories": stories.stories(db, _story_day(ref_year, month, dd),
                                   _clip_index() if clip_index is _AUTO else clip_index),
    })
