"""Places: offline place names for geotagged photos (P2.1).

index() fills media_geo from media.lat/lon with geo.name(), in batches, for whatever is not named yet (or whose
position changed). Without the GeoNames data it does nothing and the table stays empty.
"""
from . import geo
from .organize import VISIBLE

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
