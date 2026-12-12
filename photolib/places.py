"""Places: offline place names for geotagged photos (P2.1).

index() fills media_geo from media.lat/lon with geo.name(), in batches, for whatever is not named yet (or whose
position changed). Without the GeoNames data it does nothing and the table stays empty.
"""
import copy
import math
import re
import unicodedata

from . import covers, geo, smart_meta
from .organize import VISIBLE, live_paired

BATCH = 500
ROUND = 3                    # ~100 m: photos taken at one spot share a single lookup


def _todo(db):
    """(content_hash, lat, lon) of visible geotagged items with no name yet, or a name for another position."""
    return db.execute(f"""
        SELECT m.content_hash, m.lat, m.lon FROM media m
        WHERE m.content_hash IS NOT NULL AND m.lat IS NOT NULL AND m.lon IS NOT NULL
          AND (abs(m.lat) > 1e-6 OR abs(m.lon) > 1e-6)
          AND m.id IN (SELECT id FROM media WHERE {VISIBLE})
          AND NOT EXISTS (SELECT 1 FROM media_geo g
                          WHERE g.content_hash = m.content_hash AND g.lat = m.lat AND g.lon = m.lon)
        GROUP BY m.content_hash""").fetchall()


def index(db, step=None, stop=None):
    """Name every visible geotagged item not named yet. Returns how many were (re)named.
    step(done, total), optional; stop(), optional: checked per batch (what is written stays)."""
    if not geo.available():
        return 0
    todo = _todo(db)
    cache, done = {}, 0
    for k in range(0, len(todo), BATCH):
        if stop and stop():
            break
        rows = []
        for h, lat, lon in todo[k:k + BATCH]:
            key = (round(lat, ROUND), round(lon, ROUND))
            if key not in cache:
                cache[key] = geo.name(lat, lon)
            n = cache[key]
            rows.append((h, lat, lon, n["place"], n["state"], n["country"]))
        db.executemany("INSERT OR REPLACE INTO media_geo (content_hash, lat, lon, place, state, country) "
                       "VALUES (?, ?, ?, ?, ?, ?)", rows)
        db.commit()
        done += len(rows)
        if step:
            step(done, len(todo))
    return done


# ---------- browsing: /api/places and /api/places/items ----------

NEAR = "near "


def city(place):
    """The city a place name belongs to: "near Gangtok" is browsed as Gangtok."""
    return place[len(NEAR):] if place and place.startswith(NEAR) else place


def _rows(db):
    """One row per unique visible item with a place name (position: the copy that was named, since the copy shown
    may have no GPS): what /api/timeline shows, never hidden/trashed items or
    Live Photo companion videos."""
    return db.execute(f"""
        SELECT m.id, m.content_hash, m.taken_ms, m.kind, m.favourite, m.rating, g.lat, g.lon,
               g.place, g.state, g.country FROM (
          SELECT *, row_number() OVER (PARTITION BY content_hash ORDER BY rel_path) AS rn FROM media
          WHERE content_hash IS NOT NULL AND {VISIBLE} AND NOT (kind = 'video' AND {live_paired()})) m
        JOIN media_geo g ON g.content_hash = m.content_hash
        WHERE m.rn = 1
        ORDER BY m.taken_ms IS NULL, m.taken_ms DESC, m.rel_path DESC""").fetchall()


def _group(acc, key, r):
    g = acc.get(key)
    if g is None:
        g = acc[key] = {"n": 0, "lat": 0.0, "lon": 0.0, "t0": None, "t1": None}
    g["n"] += 1
    g["lat"] += r[6]
    g["lon"] += r[7]
    if r[2] is not None:
        t = r[2] // 1000
        g["t0"] = t if g["t0"] is None else min(g["t0"], t)
        g["t1"] = t if g["t1"] is None else max(g["t1"], t)


def _card(g, pool, **names):
    hs = [h for _, h in pool]
    return {**names, "count": g["n"], "lat": round(g["lat"] / g["n"], 4), "lon": round(g["lon"] / g["n"], 4),
            "cover": hs[0] if hs else None, "pool": hs, "t0": g["t0"], "t1": g["t1"]}


def summary(db):
    """{count, geo, refs, countries: [...], cities: [...], points: {id, h, lat, lon, t}}, biggest first. A card:
    {country[, state, city], count, lat, lon (centre), cover, pool (cover hashes), t0, t1 (epoch s)}."""
    rows = _rows(db)
    pools = covers.Pools(covers.library_signals(db))
    countries, cities = {}, {}
    for r in rows:
        c = r[10] or "Unknown"
        keys = [("c", c)]
        _group(countries, c, r)
        if r[8]:
            ck = (c, r[9] or "", city(r[8]))
            _group(cities, ck, r)
            keys.append(("p",) + ck)
        pools.add(keys, r[1], r[2], r[3], r[4], r[5])
    got = pools.result()
    return {
        "count": len(rows),
        "geo": geo.available(),
        "refs": refs(frozenset(countries)),
        "countries": sorted((_card(g, got.get(("c", c), []), country=c) for c, g in countries.items()),
                            key=lambda x: (-x["count"], x["country"])),
        "cities": sorted((_card(g, got.get(("p",) + k, []), country=k[0], state=k[1], city=k[2])
                          for k, g in cities.items()), key=lambda x: (-x["count"], x["city"])),
        "points": {"id": [r[0] for r in rows], "h": [r[1] for r in rows],
                   "lat": [round(r[6], 5) for r in rows], "lon": [round(r[7], 5) for r in rows],
                   "t": [r[2] // 1000 if r[2] is not None else None for r in rows]},
    }


REF_WORLD, REF_HOME = 1_000_000, 100_000        # map dots: big cities anywhere, towns in countries with photos
_REFS = {}


def refs(countries):
    """[[name, lat, lon, population]] of GeoNames cities for the offline map's reference dots, biggest first:
    cities of REF_WORLD+ anywhere and REF_HOME+ in the given countries. [] without the GeoNames data."""
    if countries in _REFS:
        return _REFS[countries]
    out = []
    if geo.available():
        import numpy as np
        geo._load()                                       # builds places.npz on first use
        d = np.load(geo.GEO / "places.npz")
        with open(geo.GEO / "places.tsv", encoding="utf-8") as f:
            names = [line.rstrip("\n").split("\t") for line in f]
        pop = d["pop"]
        for i in np.argsort(-pop):
            p = int(pop[i])
            if p < REF_HOME:
                break
            if p >= REF_WORLD or names[i][2] in countries:
                out.append([names[i][0], round(float(d["lat"][i]), 3), round(float(d["lon"][i]), 3), p])
    _REFS.clear()
    _REFS[countries] = out
    return out


def items_filter(qs):
    """(sql, args) to add to timeline()'s WHERE for /api/places/items, from its query string (parse_qs dict):
    country [, state] [, city], or a box min_lat, max_lat, min_lon, max_lon (min_lon > max_lon: the box crosses
    the 180° line). ValueError for anything else."""
    one = lambda k: (qs.get(k) or [None])[0]
    if one("country") is not None:
        sql, args = "country = ?", [one("country")]
        if one("state") is not None:
            sql += " AND state = ?"
            args.append(one("state"))
        if one("city") is not None:
            sql += " AND (place = ? OR place = ?)"
            args += [one("city"), NEAR + one("city")]
        return f" AND content_hash IN (SELECT content_hash FROM media_geo WHERE {sql})", tuple(args)
    box = [one(k) for k in ("min_lat", "max_lat", "min_lon", "max_lon")]
    if None in box:
        raise ValueError("give country (and state, city) or min_lat, max_lat, min_lon, max_lon")
    la0, la1, lo0, lo1 = (float(x) for x in box)
    if not all(map(math.isfinite, (la0, la1, lo0, lo1))) or la0 > la1:
        raise ValueError("bad box")
    lon = "lon BETWEEN ? AND ?" if lo0 <= lo1 else "(lon >= ? OR lon <= ?)"
    return (f" AND lat BETWEEN ? AND ? AND {lon} AND (abs(lat) > 1e-6 OR abs(lon) > 1e-6)",
            (la0, la1, lo0, lo1))


# ---------- place albums: smart: "place" cards in /api/albums ----------

ALBUM_PREFIX = "place-"
ALBUM_MIN = 30               # distinct photos a city needs for its own album
ALBUM_TOP = 12               # at most this many, biggest first
SLUG = re.compile(r"^place-[a-z0-9-]+$")
_CITY_SQL = f"CASE WHEN place LIKE '{NEAR}%' THEN substr(place, {len(NEAR) + 1}) ELSE place END"


def slug(*names):
    """A stable album id from country, state, city: always all three, so a second "Aurangabad" never renames the
    first. ASCII only (GeoNames names are ASCII already; anything else is dropped)."""
    parts = [re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", n or "").encode("ascii", "ignore")
                    .decode().lower()).strip("-") for n in names]
    return ALBUM_PREFIX + "-".join(p for p in parts if p)


def _top(db):
    """[(country, state, city, n, t0_ms, t1_ms)] for cities with enough distinct visible photos."""
    return db.execute(f"""
        SELECT g.country, coalesce(g.state, ''), {_CITY_SQL.replace('place', 'g.place')} AS city,
               count(DISTINCT media.content_hash) AS n, min(media.taken_ms), max(media.taken_ms)
        FROM media JOIN media_geo g ON g.content_hash = media.content_hash
        WHERE g.place IS NOT NULL AND {VISIBLE} AND NOT (media.kind = 'video' AND {live_paired()})
        GROUP BY 1, 2, 3 HAVING n >= ? ORDER BY n DESC, city LIMIT ?""", (ALBUM_MIN, ALBUM_TOP)).fetchall()


def _filter(country, state, city):
    return (f" AND content_hash IN (SELECT content_hash FROM media_geo WHERE country = ? AND coalesce(state, '') = ?"
            f" AND (place = ? OR place = ?))", (country, state, city, NEAR + city))


_CACHE = {}


def _state(db):
    """Changes whenever the cards could: files added, moved, hidden, trashed, starred or rated; names added; faces
    named (smart_meta's people count). One pass over media, far cheaper than building the cards."""
    m = db.execute("SELECT count(*), max(id), total(length(rel_path)), total(favourite), total(coalesce(rating, 0)), "
                   "total(thumb_ok), total(coalesce(live_pair_id, 0)) FROM media").fetchone()
    g = db.execute("SELECT count(*), max(rowid) FROM media_geo").fetchone()
    f = db.execute("SELECT count(*), total(coalesce(person_id, 0)) FROM face").fetchone()
    path = db.execute("PRAGMA database_list").fetchone()[2]
    return (path, tuple(m), tuple(g), tuple(f), ALBUM_MIN, ALBUM_TOP)


def albums(db):
    """[{id, name, n, cover, covers, t0, t1, auto, smart: "place", country, state, ...}] for /api/albums. Cached
    until the library changes (copies: callers may change what they get)."""
    key = _state(db)
    got = _CACHE.get(key)
    if got is None:
        got = _albums(db)
        _CACHE.clear()
        _CACHE[key] = got
    return copy.deepcopy(got)


def _albums(db):
    out = []
    for country, state, city, n, t0, t1 in _top(db):
        extra, args = _filter(country, state, city)
        rows = db.execute(f"""SELECT id, content_hash, kind, thumb_ok FROM media
                              WHERE {VISIBLE} AND NOT (kind = 'video' AND {live_paired()}){extra}
                              ORDER BY favourite DESC, coalesce(rating, 0) DESC, taken_ms DESC""", args).fetchall()
        cover = next((r["content_hash"] for r in rows if r["kind"] != "video" and r["thumb_ok"]),
                     rows[0]["content_hash"] if rows else None)
        card = {"id": slug(country, state, city), "name": city, "n": n, "cover": cover,
                "t0": t0 // 1000 if t0 is not None else None, "t1": t1 // 1000 if t1 is not None else None,
                "auto": True, "smart": "place", "country": country, "state": state}
        out.append(smart_meta.enrich(db, card, [r for r in rows if r["content_hash"] != cover]))
    return out


def album(db, album_id):
    """(album dict, extra, args): the server fills the photos with timeline(extra, args). LookupError if unknown."""
    for country, state, city, n, _, _ in _top(db):
        if slug(country, state, city) == album_id:
            extra, args = _filter(country, state, city)
            return ({"id": album_id, "name": city, "n": n, "auto": True, "smart": "place",
                     "country": country, "state": state}, extra, args)
    raise LookupError("album not found")


# ---------- trip route: ordered stops for #memories/<id> ----------

def stops(db, hashes):
    """hashes: an event's items in time order. [{lat, lon, place, t, cover_h, count}]: one stop per run of
    consecutive photos at the same place (a photo without a place doesn't break a run). lat/lon: the run's centre;
    t: its first photo (epoch s). [] when fewer than two stops: one spot is not a route."""
    named = {}
    for k in range(0, len(hashes), 400):
        chunk = hashes[k:k + 400]
        for h, lat, lon, place, state, country in db.execute(
                f"SELECT content_hash, lat, lon, place, state, country FROM media_geo "
                f"WHERE content_hash IN ({','.join('?' * len(chunk))})", chunk):
            named[h] = (lat, lon, city(place) or state or country)
    times = db.execute("SELECT content_hash, min(taken_ms) FROM media WHERE content_hash IN (%s) GROUP BY 1"
                       % ",".join("?" * len(named)), list(named)).fetchall() if named else []
    when = dict(times)
    out = []
    for h in hashes:
        if h not in named:
            continue
        lat, lon, place = named[h]
        s = out[-1] if out else None
        if s is None or s["place"] != place:
            t = when.get(h)
            s = {"lat": 0.0, "lon": 0.0, "place": place, "t": t // 1000 if t is not None else None,
                 "cover_h": h, "count": 0}
            out.append(s)
        s["lat"] += lat
        s["lon"] += lon
        s["count"] += 1
    for s in out:
        s["lat"], s["lon"] = round(s["lat"] / s["count"], 5), round(s["lon"] / s["count"], 5)
    return out if len(out) > 1 else []
