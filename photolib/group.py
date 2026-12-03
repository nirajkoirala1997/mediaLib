"""Group the dumps into events and trips by time and place. No AI, no file moves.

  ./run.command photolib.group run [--dry-run]     regroup; writes proposals (never touches approved ones)
  ./run.command photolib.group day 2024-05-24      what was proposed for one day, for checking by eye
  ./run.command photolib.group homes               the detected home bases (rename: homes --label N "Home")

Pipeline:
  1. Candidates: one file per content hash from the source dumps (D9). Hashes with a copy in a
     hand-made folder are left out (they stay there). Undated files go to organised/Undated
     until a date is accepted for them (undated.py): the run refreshes those date proposals first.
  2. Position per file: its own GPS, else borrowed from any photo (any folder or phone)
     taken within BORROW_MIN, else the nearest photo with GPS from the same day ("day presence");
     place names also from the City in <stem>.xmp sidecars. A day with no evidence at all, between days spent at the
     same home base (within ASSUME_DAYS), is assumed to be at that base and marked so for review.
  3. Days end at 04:00 local time. Within a day an event ends after a gap > GAP_H hours or when the
     file's own GPS jumps > JUMP_KM; once places are known, neighbouring events of the same day at the
     same place (or both unknown) merge again, so in practice a day splits where the place changes.
  4. Home bases: places with photos on many days across many months (there can be several, e.g. a
     family home and a work town). Runs of >= 2 days away from every home base become trips; "away"
     uses GPS from every folder and phone, so a trip is found even if the dump photos lack GPS.
  5. Hints: photos in hand-made folders from the same time suggest a place/name for review.
  0. Before all that, categories.classify() takes screenshots, screen recordings, forwards and scans
     out of the events into <Category>/<year>. Files the rules are unsure about carry
     "check:" in their reason, for Claude to look at.
"""
import argparse
import json
import os
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import numpy as np

from . import categories, geo, proposals
from .db import VOLUME, connect
from .organize import HANDMADE, LIB, VISIBLE, top_folder
from .paths import sanitize_generated

# SOURCES: the dumps from config.json "sources", plus the upload Inbox. The only folders proposed
# for organising; HANDMADE folders are context only.
from .config import SOURCES  # noqa: E402
DAY_START_H = 4            # a "day" runs 04:00 -> 04:00 local time
GAP_H = 3.0                # gap that starts a new event
JUMP_KM = 2.0              # own-GPS move that starts a new event
BORROW_MIN = 120           # borrow a position from a photo taken this close in time
BASE_CELL = 0.1            # degrees (~10 km) for home-base detection
BASE_MIN_DAYS, BASE_MIN_MONTHS = 25, 6
BASE_MERGE_KM, BASE_KM = 25.0, 20.0
TRIP_MIN_DAYS = 2
COPY_PILE = 20             # this many camera-less, name-less files on one day: probably a copy date
ASSUME_DAYS = 3            # a day with no evidence between two days at the same home base is assumed there
MIN_YEAR_MS = int(datetime(1990, 1, 1).timestamp() * 1000)


def local_day(ms):
    """Local calendar day of a timestamp, with the day boundary at 04:00 (Mac's zone)."""
    return datetime.fromtimestamp(ms / 1000 - DAY_START_H * 3600).date()


def part_of_day(ms):
    h = datetime.fromtimestamp(ms / 1000).hour
    return "night" if h < 5 or h >= 21 else "morning" if h < 12 else "afternoon" if h < 17 else "evening"


def _pos(lat, lon):
    return (lat, lon) if lat is not None and lon is not None and (abs(lat) > 1e-6 or abs(lon) > 1e-6) else None


# ---------- inputs ----------

def load(db, undated=None):
    """Candidate files, one per content hash. Files with no usable date are skipped; their ids are
    appended to `undated` when a list is given."""
    now_ms = int(time.time() * 1000) + 86400_000
    accepted = {r[0]: r[1] for r in db.execute(
        "SELECT media_id, proposed_ms FROM date_proposal WHERE status = 'accepted' AND proposed_ms IS NOT NULL")}
    rows = db.execute(f"""
        SELECT m.id, m.rel_path, m.content_hash, m.taken_ms, m.lat, m.lon,
               m.kind, m.format, m.width, m.height, m.camera_make, m.camera_model
        FROM media m
        WHERE m.content_hash IS NOT NULL AND m.kind IS NOT NULL AND {VISIBLE.replace('rel_path', 'm.rel_path')}""").fetchall()
    by_hash = defaultdict(list)
    for r in rows:
        by_hash[r["content_hash"]].append(r)
    items, skipped = [], Counter()
    for h, copies in by_hash.items():
        tops = {top_folder(r["rel_path"]) for r in copies}
        src = sorted((r for r in copies if top_folder(r["rel_path"]) in SOURCES), key=lambda r: r["rel_path"])
        if not src:
            continue                                             # not in a dump at all
        if tops & HANDMADE:
            skipped["already in a hand-made folder"] += 1
            continue
        if tops - set(SOURCES):
            skipped["has a copy outside the dumps"] += 1       # e.g. already in organised/ (1.7)
            continue
        ts = [r["taken_ms"] for r in copies if r["taken_ms"] and MIN_YEAR_MS <= r["taken_ms"] <= now_ms]
        camera = any(r["camera_make"] or r["camera_model"] for r in copies)
        # The stored date can be a copy/export date (2,039 files said 2026-03-22): EXIF DateTime is the last
        # modification when DateTimeOriginal is missing. Copies only get newer, so a date in the file name
        # that is on an earlier day wins. Same day: keep the stored time (more precise than a date-only name).
        named = [t for r in copies if (t := name_time(r["rel_path"].rsplit("/", 1)[1])) and MIN_YEAR_MS <= t <= now_ms]
        dated_by = ("file name" if named and (not ts or (min(named) < min(ts)
                    and local_day(min(named)) != local_day(min(ts)))) else None)
        if dated_by:
            ts = named
        if not ts:
            acc = [accepted[r["id"]] for r in copies if r["id"] in accepted and MIN_YEAR_MS <= accepted[r["id"]] <= now_ms]
            if acc:
                ts = acc
                dated_by = "accepted date proposal"
            else:
                skipped["undated"] += 1
                if undated is not None:
                    undated.append(src[0]["id"])
                continue
        own = next((p for r in copies if (p := _pos(r["lat"], r["lon"]))), None)
        r0 = src[0]
        cat, why, unsure = categories.classify(r0["rel_path"].rsplit("/", 1)[1], r0["kind"], r0["format"], r0["width"],
                                               r0["height"], camera)
        items.append({"id": r0["id"], "h": h, "kind": r0["kind"], "path": r0["rel_path"], "t": min(ts), "dated_by": dated_by,
                      "own": own, "pos": own, "how": "gps" if own else None,
                      "cat": cat, "why": why, "unsure": unsure, "camera": camera, "named": bool(named)})
    # Files with no camera data and no date in the name, piled up on one day: that day is probably when
    # they were copied (2026-03-22 for the Google export). Flag them for the undated step.
    pile = Counter(local_day(it["t"]) for it in items if not it["camera"] and not it["named"])
    for it in items:
        if not it["camera"] and not it["named"] and pile[local_day(it["t"])] >= COPY_PILE:
            it["unsure"] = True
            it["why"] = (it["why"] + "; " if it["why"] else "") + "date may be a copy date"
    items.sort(key=lambda it: (it["t"], it["path"]))
    return items, skipped


_NAME_DT = [
    # 20221231_114207, 20221231-114207, VID20190103124253, Screenshot_20211019_090505
    # PXL_20240120_100803361 (Pixel: milliseconds after the seconds)
    (re.compile(r"(?<!\d)(20\d\d|19\d\d)(\d\d)(\d\d)[_\-]?(\d\d)(\d\d)(\d\d)(?:\d{3})?(?!\d)"), True),
    # Screenshot_2020-09-02-23-31-57, 2020-05-09 19.23.24
    (re.compile(r"(?<!\d)(20\d\d|19\d\d)-(\d\d)-(\d\d)[ _\-](\d\d)[\.\-:](\d\d)[\.\-:](\d\d)"), True),
    # WIN_20150910_11_00_57_Pro
    (re.compile(r"(?<!\d)(20\d\d)(\d\d)(\d\d)_(\d\d)_(\d\d)_(\d\d)(?!\d)"), True),
    # IMG-20180824-WA0007 (date only)
    (re.compile(r"(?<!\d)(20\d\d)(\d\d)(\d\d)-WA", re.I), False),
]
_EPOCH_MS = re.compile(r"(?<!\d)(1\d{12})(?!\d)")        # FB_IMG_1478399334290, 1487596684831.jpg


def name_time(name):
    """Local time written into a file name by a phone or app, as epoch ms, or None."""
    for rx, has_time in _NAME_DT:
        m = rx.search(name)
        if m:
            try:
                g = [int(x) for x in m.groups()]
                dt = datetime(g[0], g[1], g[2], *(g[3:6] if has_time else (12, 0, 0)))
            except ValueError:
                continue
            return int(dt.timestamp() * 1000)
    m = _EPOCH_MS.search(name)
    if m and datetime(2005, 1, 1).timestamp() * 1000 <= int(m.group(1)) <= time.time() * 1000:
        return int(m.group(1))
    return None


def gps_points(db):
    """Every dated photo with a position, any folder: for borrowing and home bases."""
    pts = []
    for r in db.execute(f"""
            SELECT m.taken_ms, m.lat, m.lon, m.rel_path
            FROM media m
            WHERE m.taken_ms >= {MIN_YEAR_MS} AND {VISIBLE.replace('rel_path', 'm.rel_path')}"""):
        if (p := _pos(r[1], r[2])):
            pts.append((r[0], p[0], p[1], r[3]))
    pts.sort()
    return (np.array([p[0] for p in pts], np.int64), np.array([p[1] for p in pts]),
            np.array([p[2] for p in pts]), [p[3] for p in pts])


def handmade_points(db):
    """(taken_ms, 'Travel/Ayodhya_yatra_puran') for every dated photo in a hand-made folder."""
    out = []
    for t, rel in db.execute(f"SELECT taken_ms, rel_path FROM media WHERE taken_ms >= {MIN_YEAR_MS} AND {VISIBLE}"):
        if top_folder(rel) in HANDMADE:
            out.append((t, rel[len(LIB) + 1:].rsplit("/", 1)[0]))
    out.sort()
    return np.array([o[0] for o in out], np.int64), [o[1] for o in out]


_XMP = {k: re.compile(rf'photoshop:{k}="([^"]*)"') for k in ("City", "State", "Country")}


def xmp_places(items):
    """Place names (photoshop:City) from <stem>.xmp sidecars next to each candidate."""
    want = defaultdict(dict)
    for it in items:
        d, n = it["path"].rsplit("/", 1)
        want[d][os.path.splitext(n)[0].lower() + ".xmp"] = it
    found = 0
    for d, names in want.items():
        try:
            listing = os.listdir(VOLUME / d)
        except OSError:
            continue
        for n in listing:
            it = names.get(n.lower())
            if it is None:
                continue
            try:
                txt = (VOLUME / d / n).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = {k: (x.group(1) if (x := rx.search(txt)) else "") for k, rx in _XMP.items()}
            if m["City"]:
                it["xmp"] = (m["City"], m["State"], m["Country"])
                found += 1
    return found


# ---------- positions ----------

def borrow(items, pts):
    """Files without a position take the nearest-in-time position (any phone or folder) within BORROW_MIN."""
    T, LA, LO, PATH = pts
    if not len(T):
        return 0
    n = 0
    for it in items:
        if it["pos"]:
            continue
        k = int(np.searchsorted(T, it["t"]))
        best = None
        for j in (k - 1, k):
            if 0 <= j < len(T) and abs(int(T[j]) - it["t"]) <= BORROW_MIN * 60_000 and local_day(int(T[j])) == local_day(it["t"]):
                if best is None or abs(int(T[j]) - it["t"]) < abs(int(T[best]) - it["t"]):
                    best = j
        if best is not None:
            it["pos"] = (float(LA[best]), float(LO[best]))
            it["how"] = f"borrowed from {PATH[best].split('/')[1]} ({abs(int(T[best]) - it['t']) // 60000} min)"
            n += 1
    return n


def day_presence(pts):
    """{day: [(t, lat, lon), ...]} from every photo with GPS, any folder or phone."""
    T, LA, LO, _ = pts
    out = defaultdict(list)
    for t, la, lo in zip(T.tolist(), LA.tolist(), LO.tolist()):
        out[local_day(t)].append((t, la, lo))
    return out


def borrow_day(items, presence):
    """Still no position: the nearest-in-time GPS of the same day (another phone, a hand-made folder)."""
    n = 0
    for it in items:
        if it["pos"]:
            continue
        ps = presence.get(local_day(it["t"]))
        if ps:
            t, la, lo = min(ps, key=lambda p: abs(p[0] - it["t"]))
            it["pos"] = (la, lo)
            it["how"] = f"same day ({abs(t - it['t']) / 3600_000:.1f} h away)"
            n += 1
    return n


def home_bases(db, pts, labels=None):
    """Clusters of ~10 km cells with photos on >= BASE_MIN_DAYS days across >= BASE_MIN_MONTHS months."""
    T, LA, LO, _ = pts
    days, months = defaultdict(set), defaultdict(set)
    for t, la, lo in zip(T.tolist(), LA.tolist(), LO.tolist()):
        c = (round(la / BASE_CELL) * BASE_CELL, round(lo / BASE_CELL) * BASE_CELL)
        d = local_day(t)
        days[c].add(d)
        months[c].add((d.year, d.month))
    cells = sorted((c for c in days if len(days[c]) >= BASE_MIN_DAYS and len(months[c]) >= BASE_MIN_MONTHS),
                   key=lambda c: -len(days[c]))
    bases = []
    for c in cells:                                              # greedy: join the nearest bigger base
        for b in bases:
            if any(geo.km(c[0], c[1], x[0], x[1]) <= BASE_MERGE_KM for x in b["cells"]):
                b["cells"].append(c)
                b["days"] |= days[c]
                break
        else:
            bases.append({"cells": [c], "days": set(days[c])})
    labels = labels if labels is not None else stored_labels(db)
    out = []
    for k, b in enumerate(bases):
        w = np.array([len(days[c]) for c in b["cells"]], float)
        lat = float(np.average([c[0] for c in b["cells"]], weights=w))
        lon = float(np.average([c[1] for c in b["cells"]], weights=w))
        # The busiest cell names the base (the weighted centre can fall between two towns).
        g = geo.name(*b["cells"][0])
        out.append({"n": k, "lat": round(lat, 3), "lon": round(lon, 3), "cells": b["cells"], "days": len(b["days"]),
                    "first": min(b["days"]).isoformat(), "last": max(b["days"]).isoformat(),
                    "geo": g["place"] or g["state"],
                    "label": labels.get(str(k)) or g["place"] or g["state"] or ("Home" if k == 0 else f"Base {k + 1}")})
    return out


def stored_labels(db):
    r = db.execute("SELECT value FROM meta WHERE key = 'home_labels'").fetchone()
    return json.loads(r[0]) if r else {}


def base_of(pos, bases):
    if not pos:
        return None
    for b in bases:
        if any(geo.km(pos[0], pos[1], c[0], c[1]) <= BASE_KM for c in b["cells"]):
            return b
    return None


# ---------- events and trips ----------

def split_events(items):
    """Days (ending 04:00) -> events, split on a long gap or an own-GPS jump."""
    events, cur, anchor = [], None, None
    for it in items:
        d = local_day(it["t"])
        new = (cur is None or d != cur["day"] or it["t"] - cur["items"][-1]["t"] > GAP_H * 3600_000
               or (it["own"] and anchor and geo.km(anchor[0], anchor[1], it["own"][0], it["own"][1]) > JUMP_KM))
        if new:
            cur = {"day": d, "items": []}
            events.append(cur)
            anchor = None
        cur["items"].append(it)
        if it["own"]:
            anchor = it["own"] if anchor is None else anchor
    return events


def place_events(events, bases):
    for e in events:
        ps = [it["pos"] for it in e["items"] if it["pos"]]
        e["pos"] = (float(np.median([p[0] for p in ps])), float(np.median([p[1] for p in ps]))) if ps else None
        e["base"] = base_of(e["pos"], bases)
        xmp = Counter(it["xmp"] for it in e["items"] if it.get("xmp"))
        if e["base"]:
            e["place"], e["state"], e["country"] = e["base"]["label"], None, None
        elif e["pos"]:
            g = geo.name(*e["pos"])
            e["place"], e["state"], e["country"] = g["place"] or g["state"], g["state"], g["country"]
        elif xmp:
            e["place"], e["state"], e["country"] = xmp.most_common(1)[0][0]
        else:
            e["place"] = e["state"] = e["country"] = None
        e["how"] = Counter("gps" if it["how"] == "gps" else "same day" if (it["how"] or "").startswith("same day")
                           else "borrowed" if it["how"] else "none" for it in e["items"])


def day_bases(presence, events, bases):
    """{day: set of home-base numbers or 'away'} from all GPS evidence plus placed events."""
    out = defaultdict(set)
    for d, ps in presence.items():
        for _, la, lo in ps:
            b = base_of((la, lo), bases)
            out[d].add(b["n"] if b else "away")
    for e in events:
        if e["pos"]:
            out[e["day"]].add(e["base"]["n"] if e["base"] else "away")
    return out


def assume_home(events, bases, dayinfo):
    """Unplaced events on a day with no evidence, between two days at the same base -> that base."""
    known = sorted(dayinfo)
    import bisect
    n = 0
    for e in events:
        if e["place"] or dayinfo.get(e["day"]):
            continue
        i = bisect.bisect_left(known, e["day"])
        before = known[i - 1] if i > 0 else None
        after = known[i] if i < len(known) else None
        if not before or not after:
            continue
        if (e["day"] - before).days > ASSUME_DAYS or (after - e["day"]).days > ASSUME_DAYS:
            continue
        a, b = dayinfo[before], dayinfo[after]
        if len(a) == 1 and a == b and "away" not in a:
            base = bases[next(iter(a))]
            e["base"], e["place"], e["assumed"] = base, base["label"], f"between {before} and {after}"
            n += 1
    return n


def merge_same_place(events):
    """Neighbouring events of one day at the same place (or both unknown) become one, whatever the gap:
    on real data the 3 h gap alone cut ordinary days at home into many 1-photo folders. A day still
    splits wherever the place changes, and review (1.6) can split by hand."""
    out = []
    for e in events:
        p = out[-1] if out else None
        if p and p["day"] == e["day"] and p["place"] == e["place"]:
            p["items"] += e["items"]
            p["how"] += e["how"]
        else:
            out.append(e)
    return out


def find_trips(events, dayinfo):
    """Runs of consecutive days (one empty day allowed) away from every home base, by any GPS evidence."""
    by_day = defaultdict(list)
    for e in events:
        by_day[e["day"]].append(e)
    away = sorted(d for d, s in dayinfo.items() if "away" in s)
    runs, cur = [], []
    for d in away:
        if cur and (d - cur[-1]).days > 2:
            runs.append(cur)
            cur = []
        cur.append(d)
    if cur:
        runs.append(cur)
    trips = []
    for run in runs:
        if len(run) < TRIP_MIN_DAYS:
            continue
        if len({d for d in run if any(not e["base"] for e in by_day.get(d, []))}) < TRIP_MIN_DAYS:
            continue                       # the dumps hold < 2 days of it (the rest is in a hand-made folder)
        days = {run[0] + timedelta(k) for k in range((run[-1] - run[0]).days + 1)}
        # Home events stay outside; unknown-place events on trip days go with the trip.
        evs = [e for d in sorted(days) for e in by_day.get(d, []) if not e["base"]]
        places, regions = Counter(), Counter()
        for e in evs:
            if e["place"]:
                places[e["place"]] += len(e["items"])
            if e.get("state") or e.get("country"):
                regions[e["state"] if e.get("country") == "India" else e.get("country")] += len(e["items"])
        trips.append({"start": run[0], "end": run[-1], "events": evs, "places": places, "regions": regions,
                      "label": trip_label(places, regions)})
        for e in evs:
            e["trip"] = trips[-1]
    return trips


def trip_label(places, regions):
    """One place if it dominates, else the state (or the two states/countries it spans)."""
    total = sum(places.values())
    if places:
        top, n = places.most_common(1)[0]
        if n >= 0.6 * total:
            return top.removeprefix("near ")
    if regions:
        return " & ".join(r for r, _ in regions.most_common(2))
    return "Trip"


def hints(e, hm):
    """Hand-made folders holding photos from this event's time window (+-2 h, same day)."""
    T, F = hm
    if not len(T):
        return []
    t0, t1 = e["items"][0]["t"] - 2 * 3600_000, e["items"][-1]["t"] + 2 * 3600_000
    a, b = np.searchsorted(T, t0), np.searchsorted(T, t1, side="right")
    c = Counter(F[k] for k in range(a, b) if local_day(int(T[k])) == e["day"])
    return [{"folder": f, "n": n} for f, n in c.most_common(3)]


# ---------- naming (folder layout lives here) ----------

def _safe(s):
    return sanitize_generated(s, "Untitled")


def layout(events, trips):
    """events/trips -> proposals.replace() groups. Folder layout (D7) is decided only here."""
    groups, used = [], set()

    def unique(path):
        p, k = path, 2
        while p.lower() in used:
            p, k = f"{path} {k}", k + 1
        used.add(p.lower())
        return p

    for tr in trips:
        label = tr["label"]
        tr["key"] = f"trip:{tr['start'].isoformat()}"
        tr["path"] = unique(f"{tr['start'].year}/{tr['start']:%Y-%m} {_safe(label)} trip")
        n = sum(len(e["items"]) for e in tr["events"])
        groups.append({"key": tr["key"], "kind": "trip", "path": tr["path"], "name": f"{label} trip",
                       "place": label, "t0": tr["events"][0]["items"][0]["t"], "t1": tr["events"][-1]["items"][-1]["t"],
                       "info": {"days": (tr["end"] - tr["start"]).days + 1, "files": n,
                                "places": dict(tr["places"].most_common(6)), "regions": dict(tr["regions"])}})
    per_day = Counter((e["day"], e["place"]) for e in events)
    for e in events:
        day, place = e["day"], e["place"]
        base = f"{day.isoformat()} {_safe(place)}" if place else day.isoformat()
        if per_day[(day, place)] > 1:
            base += f" ({part_of_day(e['items'][0]['t'])})"
        parent = e.get("trip")
        e["path"] = unique(f"{parent['path']}/{base}" if parent else f"{day.year}/{base}")
        e["key"] = f"event:{day.isoformat()}:{e['items'][0]['t']}"
        groups.append({
            "key": e["key"], "kind": "event", "path": e["path"], "place": place,
            "parent": parent["key"] if parent else None,
            "t0": e["items"][0]["t"], "t1": e["items"][-1]["t"],
            "info": {"how": dict(e["how"]), "home": e["base"]["label"] if e["base"] else None,
                     "assumed": e.get("assumed"),
                     "state": e.get("state"), "country": e.get("country"),
                     "pos": [round(e["pos"][0], 5), round(e["pos"][1], 5)] if e["pos"] else None,
                     "hints": e["hints"]},
            "items": [(it["id"], (it["how"] or "time only") + (" · date from file name" if it["dated_by"] else "")
                       + (f" · check: {it['why']}" if it["unsure"] else "")) for it in e["items"]],
        })
    return groups


def category_groups(items):
    """<Category>/<year> folders."""
    by = defaultdict(list)
    for it in items:
        by[(it["cat"], local_day(it["t"]).year)].append(it)
    return [{"key": f"cat:{cat}:{year}", "kind": "category", "path": f"{cat}/{year}", "name": cat,
             "t0": its[0]["t"], "t1": its[-1]["t"],
             "info": {"why": dict(Counter(it["why"] for it in its)), "unsure": sum(it["unsure"] for it in its)},
             "items": [(it["id"], it["why"] + (" · date from file name" if it["dated_by"] else "")
                        + (" · check" if it["unsure"] else "")) for it in its]}
            for (cat, year), its in sorted(by.items())]


UNDATED = "Undated"


def undated_group(db, ids):
    """organised/Undated: files no date could be found or accepted for yet."""
    if not ids:
        return []
    why = {r[0]: r[1] for r in db.execute(
        f"SELECT media_id, coalesce(reason, '') FROM date_proposal WHERE media_id IN ({','.join('?' * len(ids))})", ids)}
    items = [(i, "no date" + (f" · {why[i]}" if why.get(i) else "")) for i in ids]
    return [{"key": f"cat:{UNDATED}", "kind": "category", "path": UNDATED, "name": UNDATED,
             "info": {"why": {"no date found": len(items)}, "unsure": 0}, "items": items}]


def run(db, dry_run=False):
    t0 = time.time()
    from . import undated as undated_mod                       # imports this module: load it late
    undated_mod.propose(db, dry_run=dry_run)
    no_date = []
    everything, skipped = load(db, no_date)
    # Photos of paper (notes, forms, receipts) have normal camera data: only the pixels tell.
    imgs = [it for it in everything if not it["cat"] and it["kind"] == "image"]
    paper = categories.paper_scores(db, [it["h"] for it in imgs])
    for it in imgs:
        if (paper.get(it["h"]) or 0) >= categories.PAPER:
            it["cat"], it["why"], it["unsure"] = categories.DOCUMENTS, f"looks like paper ({paper[it['h']]:.2f})", True
    cats = [it for it in everything if it["cat"]]
    items = [it for it in everything if not it["cat"]]
    pts = gps_points(db)
    n_xmp = xmp_places(items)
    n_borrow = borrow(items, pts)
    presence = day_presence(pts)
    n_day = borrow_day(items, presence)
    bases = home_bases(db, pts)
    events = split_events(items)
    place_events(events, bases)
    dayinfo = day_bases(presence, events, bases)
    n_assumed = assume_home(events, bases, dayinfo)
    events = merge_same_place(events)
    trips = find_trips(events, dayinfo)
    hm = handmade_points(db)
    for e in events:
        e["hints"] = hints(e, hm)
    groups = layout(events, trips) + category_groups(cats) + undated_group(db, no_date)
    stats = {
        "files": len(everything),
        "dated_by_file_name": sum(1 for it in everything if it["dated_by"]),
        "categories": dict(Counter(it["cat"] for it in cats)),
        "unsure": {"in categories": sum(it["unsure"] for it in cats), "in events": sum(it["unsure"] for it in items)}, "skipped": dict(skipped), "days": len({e["day"] for e in events}),
        "events": len(events), "trips": len(trips),
        "events_by_size": dict(Counter("1" if len(e["items"]) == 1 else "2-4" if len(e["items"]) < 5
                                       else "5-19" if len(e["items"]) < 20 else "20+" for e in events)),
        "position (event files)": dict(Counter("gps" if it["how"] == "gps" else "same day" if (it["how"] or "").startswith("same day")
                                 else "borrowed" if it["how"] else "none" for it in items)),
        "borrowed": n_borrow, "borrowed_same_day": n_day, "xmp_city": n_xmp, "events_assumed_home": n_assumed,
        "events_without_place": sum(1 for e in events if not e["place"]),
        "events_at_home": sum(1 for e in events if e["base"]),
        "events_with_hint": sum(1 for e in events if e["hints"]),
        "homes": [{k: b[k] for k in ("n", "label", "lat", "lon", "days", "first", "last")} for b in bases],
        "seconds": round(time.time() - t0, 1),
    }
    if not dry_run:
        stats["stored"] = proposals.replace(db, groups)
    return stats, events, trips


# ---------- CLI ----------

def show_day(db, day):
    rows = db.execute("""
        SELECT p.id, p.kind, p.path, p.place, p.t0, p.t1, p.info, p.status, count(i.media_id) n,
               (SELECT path FROM proposal t WHERE t.id = p.parent_id) trip
        FROM proposal p LEFT JOIN proposal_item i ON i.proposal_id = p.id
        WHERE p.kind = 'event' AND p.key LIKE ? GROUP BY p.id ORDER BY p.t0""", (f"event:{day}:%",)).fetchall()
    if not rows:
        print(f"no events proposed for {day}")
    for r in rows:
        info = json.loads(r["info"] or "{}")
        tm = lambda ms: datetime.fromtimestamp(ms / 1000).strftime("%H:%M")
        print(f"\n{tm(r['t0'])}–{tm(r['t1'])}  {r['n']:>4} files  organised/{r['path']}   [{r['status']}]")
        print(f"   place: {r['place'] or '?'}" + (" (home base)" if info.get("home") else "")
              + (f" (assumed: {info['assumed']})" if info.get("assumed") else "")
              + (f", {info.get('state')}, {info.get('country')}" if info.get("state") else "")
              + f"   position: {info.get('how')}")
        for h in info.get("hints") or []:
            print(f"   hint: you also have {h['n']} photos of this time in {h['folder']}")
        files = db.execute("""SELECT m.rel_path, m.taken_ms, i.reason FROM proposal_item i JOIN media m ON m.id = i.media_id
                              WHERE i.proposal_id = ? ORDER BY m.taken_ms""", (r["id"],)).fetchall()
        for f in files[:4] + ([None] if len(files) > 8 else []) + (files[-4:] if len(files) > 8 else files[4:8]):
            print("     …" if f is None else f"     {tm(f['taken_ms'])}  {f['rel_path'][len(LIB) + 1:]}  ({f['reason']})")


def main():
    ap = argparse.ArgumentParser(prog="photolib.group")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    sub.add_parser("day").add_argument("day")
    h = sub.add_parser("homes")
    h.add_argument("--label", nargs=2, metavar=("N", "NAME"))
    a = ap.parse_args()
    db = connect()
    if a.cmd == "run":
        stats, _, _ = run(db, a.dry_run)
        print(json.dumps(stats, indent=2, default=str))
    elif a.cmd == "day":
        show_day(db, date.fromisoformat(a.day).isoformat())
    elif a.cmd == "homes":
        labels = stored_labels(db)
        if a.label:
            labels[a.label[0]] = a.label[1]
            with db:
                db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('home_labels', ?)", (json.dumps(labels),))
        for b in home_bases(db, gps_points(db), labels):
            print(f"{b['n']}: {b['label']:<20} ({b['geo']}, {b['lat']}, {b['lon']})  {b['days']} days, "
                  f"{b['first']} – {b['last']}, {len(b['cells'])} cells")


if __name__ == "__main__":
    main()
