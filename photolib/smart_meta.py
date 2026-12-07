"""Extra card data for Smart Albums (the albums made automatically) on the Albums page: a few cover photos for
the photo stack and how many people / places are in it. Read-only, cheap: one query each over the album's ids."""


def _chunks(xs, n=400):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def enrich(db, card, rows, covers=3):
    """card: an album card dict; rows: its media rows (id, content_hash, kind, thumb_ok), cover first.
    Adds covers: [hash, ...] (cover first, photos only, distinct) and people / places counts. Returns card."""
    hs = [card["cover"]] if card.get("cover") else []
    for r in rows:
        if len(hs) >= covers:
            break
        if r["kind"] != "video" and r["thumb_ok"] and r["content_hash"] not in hs:
            hs.append(r["content_hash"])
    card["covers"] = hs
    ids = [r["id"] for r in rows]
    people, places = set(), set()
    try:
        for c in _chunks(ids):
            q = ",".join("?" * len(c))
            people |= {x[0] for x in db.execute(
                f"SELECT DISTINCT person_id FROM face WHERE person_id IS NOT NULL AND media_id IN ({q})", c)}
            places |= {x[0] for x in db.execute(
                f"""SELECT DISTINCT lower(trim(p.place)) FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
                    WHERE coalesce(trim(p.place), '') != '' AND i.media_id IN ({q})""", c)}
    except Exception:                                   # an older library without those tables: no counts
        pass
    card["n_people"], card["n_places"] = len(people), len(places)
    return card
