"""Private, read-only ordering hints for Memories and Stories. Never sent to the browser."""
import hashlib
import math

# Higher scores come first. An empty scene and a selfie have normal priority.
RARE, NORMAL, OFTEN, MOST = 1, 2, 3, 4


def priority(relation, closeness):
    if closeness == "Show less":
        return RARE
    if relation == "Me":
        return 0  # ignore self in a group
    if closeness == "Close" or relation in ("Partner", "Mother", "Father", "Brother", "Sister", "Child"):
        return MOST
    if relation in ("Grandparent", "Relative"):
        return OFTEN
    return NORMAL


def preferences(db):
    rows = db.execute("""SELECT id, relation, closeness FROM person
                         WHERE auto=0 AND hidden=0 AND coalesce(mute_memories, 0)=0""").fetchall()
    if not any(rel or close in ("Close", "Show less") for _, rel, close in rows):
        return {}
    return {pid: priority(rel, close) for pid, rel, close in rows}


def photo_scores(db, people):
    if not people:
        return {}
    scores = {}
    for h, pid in db.execute("""SELECT m.content_hash, f.person_id FROM face f JOIN media m ON m.id=f.media_id
                               WHERE m.content_hash IS NOT NULL AND coalesce(f.source, '') <> 'rejected'"""):
        scores[h] = max(scores.get(h, 0), people.get(pid, RARE))
    return {h: score for h, score in scores.items() if score}


def event(scores, hashes, favourites):
    """Closest person first. Within that band reward coverage and favourite photos."""
    levels = [scores[h] for h in hashes if h in scores]
    best = max(levels, default=NORMAL)
    coverage = levels.count(best) / len(hashes) if levels else 0
    return best + 0.55 * coverage + 0.35 * favourites / len(hashes)


def rotate(items, day, kind, score):
    """Weighted sampling without replacement, stable for a day. Each band gets a chance."""
    def key(item):
        seed = f"{day}|{kind}|{item}".encode()
        u = (int.from_bytes(hashlib.sha1(seed).digest()[:6], "big") + 1) / (2**48 + 1)
        return -math.log(u) / (2 ** (score(item) - NORMAL))
    return sorted(items, key=key)


def order(cards, scores, day):
    """Keep the leading picks, then mix one rotating lower priority card into each five."""
    if not scores:
        return cards
    ranked = sorted(cards, key=lambda c: -scores[c["id"]])
    # Reserve at most one page's worth of variety. Keep the remaining order stable.
    if len(ranked) < 5:
        return ranked
    cutoff = min(OFTEN, int(scores[ranked[0]["id"]]))
    lower = [c["id"] for c in ranked if scores[c["id"]] < cutoff]
    count = min(10, len(ranked) // 5)
    if not lower:
        return ranked
    picks = rotate(lower, day, "variety", scores.get)[:count]
    chosen = set(picks)
    by_id = {c["id"]: c for c in ranked if c["id"] in chosen}
    out = [c for c in ranked if c["id"] not in chosen]
    for i, pid in enumerate(picks):
        out.insert(5 * i + 4, by_id[pid])
    return out
