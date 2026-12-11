"""Places: offline place names for geotagged photos (P2.1).

index() fills media_geo from media.lat/lon with geo.name(), in batches, for whatever is not named yet (or whose
position changed). Without the GeoNames data it does nothing and the table stays empty.
"""
import math

from . import covers, geo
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
    """{count, countries: [...], cities: [...], points: {id, h, lat, lon, t}}, biggest first. A card:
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
        "countries": sorted((_card(g, got.get(("c", c), []), country=c) for c, g in countries.items()),
                            key=lambda x: (-x["count"], x["country"])),
        "cities": sorted((_card(g, got.get(("p",) + k, []), country=k[0], state=k[1], city=k[2])
                          for k, g in cities.items()), key=lambda x: (-x["count"], x["city"])),
        "points": {"id": [r[0] for r in rows], "h": [r[1] for r in rows],
                   "lat": [round(r[6], 5) for r in rows], "lon": [round(r[7], 5) for r in rows],
                   "t": [r[2] // 1000 if r[2] is not None else None for r in rows]},
    }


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
