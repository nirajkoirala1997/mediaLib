"""Folder and proposal covers: a small pool of the best moments, so the page can show a fresh one per visit.

A photo's cover score reuses the signals of stories.py (no new models):
  CLIP match for stories.SMILES (happy, smiling people), detected faces (named ones more), favourite, rating;
  documents (look.paper), category files (screenshots, forwards), CLIP memes/documents/screenshots and
  rule-based categories (categories.classify) sink to the bottom, and are left out of a pool whenever anything
  better is there. Videos rank a little lower (their thumbnail is one frame). Live Photo companion videos,
  hidden and trashed files are never candidates: callers select rows with organize.VISIBLE.

Fast: the per-photo signals are cached by library state (faces, people, looks, proposals) and CLIP index; the
CLIP part is computed once per index in a background thread, so a request never waits on CLIP. Until it is
ready (or with no CLIP at all) pools are ranked by the other signals.

  Pools()         collect (key, hash, taken_ms, kind, favourite, rating, name, ...) rows, then .result()
  signals(db)     the cached per-hash signals (used by Pools)
"""
import heapq
import os
import threading
import time

import numpy as np

from . import categories

POOL_K = 6                 # covers offered per folder
KEEP = 40                  # candidates kept per folder before burst thinning
NEAR_MS = 10 * 60 * 1000   # two covers closer than this are the same moment (a burst)
JUNK = -5.0
REFRESH_S = 600        # CLIP scores are recomputed this often (an index run may add vectors)

_LOCK = threading.Lock()
_SIG = {}                  # state key -> signals
_CLIP = {}                 # clip key -> (smile z {hash: z}, junk {hash}) once computed
_CLIP_BUSY = set()


# ---------- CLIP, in the background ----------

def _clip_key(ix):
    return (getattr(ix, "name", None), len(getattr(ix, "ids", ()) or ()), id(ix)) if ix is not None else None


def _clip_compute(ix):
    from . import stories
    smile = {}
    if ix is not None and getattr(ix, "vecs", None) is not None and len(ix.ids):
        sims = ix.vecs @ np.asarray(ix.text_vec(stories.SMILES), np.float32)
        mu, sd = float(sims.mean()), float(sims.std()) or 1.0
        z = (sims - mu) / sd
        for i in np.nonzero(z > 0.5)[0]:
            smile[ix.ids[i]] = float(z[i])
    junk = set(stories._Clip(ix).junk()) if ix is not None else set()
    return smile, junk


def _default_index():
    from . import memories
    return memories._clip_index()


def _run(ix):
    """Compute and remember CLIP scores for ix (None: the best available index). None on any failure."""
    try:
        ix = ix if ix is not None else _default_index()
        key = _clip_key(ix)
        if key is None:
            return None
        with _LOCK:
            got = _CLIP.get(key)
        if got is None:
            got = _clip_compute(ix)
        with _LOCK:
            if len(_CLIP) > 4:
                _CLIP.clear()
            _CLIP[key] = got
            _CLIP["latest"] = (time.monotonic(), got)
        return got
    except Exception:              # no models, onnxruntime missing, index being rewritten: no CLIP for now
        return None


def _bg(ix):
    try:
        _run(ix)
    finally:
        with _LOCK:
            _CLIP_BUSY.discard("bg")


def clip_scores(ix=None, wait=False):
    """(smile z {hash: z}, junk {hash}) from a CLIP index, or None while not computed (or with no index).
    ix=None: the best available index. wait=False never blocks: the work starts in a background thread and a
    later call gets it; the result is refreshed (in the background) every REFRESH_S, as the index may grow."""
    with _LOCK:
        if ix is not None:
            got, fresh = _CLIP.get(_clip_key(ix)), True
        else:
            at, got = _CLIP.get("latest", (0, None))
            fresh = time.monotonic() - at < REFRESH_S
    if wait and (got is None or not fresh):
        return _run(ix) or got
    if got is None or not fresh:
        with _LOCK:
            start = "bg" not in _CLIP_BUSY
            _CLIP_BUSY.add("bg")
        if start:
            threading.Thread(target=_bg, args=(ix,), name="covers-clip", daemon=True).start()
    return got


def reset():
    """Forget every cache (tests)."""
    with _LOCK:
        _SIG.clear()
        _CLIP.clear()
        _CLIP_BUSY.clear()


# ---------- per-photo signals ----------

def _state_key(db, ck):
    f = db.execute("SELECT count(*), max(id), total(coalesce(person_id, 0)), total(length(source)) FROM face").fetchone()
    p = db.execute("SELECT count(*), max(id), group_concat(auto || hidden || coalesce(name, '')) FROM person").fetchone()
    lk = db.execute("SELECT count(*), total(paper) FROM look").fetchone()
    q = db.execute("SELECT count(*), total(media_id * 7 + proposal_id), (SELECT max(id) FROM proposal) FROM proposal_item").fetchone()
    path = db.execute("PRAGMA database_list").fetchone()[2]
    return (path, tuple(f), tuple(p), tuple(lk), tuple(q), ck)


def signals(db, clip=None):
    """{"faces": {hash: n}, "named": {hash}, "junk": {hash}, "smile": {hash: z}}, cached by library state.
    clip: (smile, junk) from clip_scores(), or None."""
    ck = id(clip) if clip is not None else None
    key = _state_key(db, ck)
    with _LOCK:
        got = _SIG.get(key)
    if got is not None:
        return got
    faces = {h: n for h, n in db.execute("""
        SELECT m.content_hash, count(*) FROM face f JOIN media m ON m.id = f.media_id
        WHERE coalesce(f.source, '') <> 'rejected' AND m.content_hash IS NOT NULL GROUP BY m.content_hash""")}
    named = {r[0] for r in db.execute("""
        SELECT DISTINCT m.content_hash FROM face f JOIN person p ON p.id = f.person_id AND p.auto = 0
        JOIN media m ON m.id = f.media_id WHERE m.content_hash IS NOT NULL AND coalesce(f.source, '') <> 'rejected'""")}
    junk = {r[0] for r in db.execute("SELECT content_hash FROM look WHERE paper >= ?", (categories.PAPER,))}
    junk |= {r[0] for r in db.execute("""
        SELECT DISTINCT m.content_hash FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id
        JOIN media m ON m.id = i.media_id WHERE p.kind = 'category' AND m.content_hash IS NOT NULL""")}
    smile = {}
    if clip is not None:
        smile, cj = clip
        junk |= cj
    got = {"faces": faces, "named": named, "junk": junk, "smile": smile}
    with _LOCK:
        if len(_SIG) > 8:
            _SIG.clear()
        _SIG[key] = got
    return got


def score(sig, h, kind, fav, rating):
    if h in sig["junk"]:
        return JUNK
    return (0.4 * min(max(sig["smile"].get(h, 0.0), 0.0), 4.0)
            + 0.3 * min(sig["faces"].get(h, 0), 3) + (0.4 if h in sig["named"] else 0.0)
            + 1.0 * (1 if fav else 0) + 0.2 * (rating or 0)
            - (0.5 if kind == "video" else 0.0))


def rule_junk(rel_path, kind, fmt, w, h, make, model):
    camera = " ".join(x for x in (make, model) if x)
    return bool(categories.classify(os.path.basename(rel_path), kind, fmt, w, h, camera)[0])


# ---------- pools ----------

def thin(cands, k=POOL_K):
    """cands: [(score, t_ms, hash)]. Best first, distinct hashes, no two within NEAR_MS; junk only if nothing else."""
    got, seen = [], set()
    for s, t, h in sorted(cands, key=lambda c: (-c[0], -(c[1] or 0), c[2])):
        if len(got) >= k:
            break
        if h in seen:
            continue
        if t and any(u and abs(u - t) < NEAR_MS for _, u, _ in got):
            continue
        got.append((s, t, h))
        seen.add(h)
    if got and got[0][0] > JUNK:
        got = [c for c in got if c[0] > JUNK]
    return got


class Pools:
    """Feed candidate rows per key; result() -> {key: [(score, hash)]} best first."""

    def __init__(self, sig):
        self.sig = sig
        self.heaps = {}
        self.n = 0

    def add(self, keys, h, t, kind, fav, rating, rj=False):
        s = JUNK if rj else score(self.sig, h, kind, fav, rating)
        self.n += 1
        item = (s, t or 0, self.n, h)
        for key in keys:
            hp = self.heaps.get(key)
            if hp is None:
                self.heaps[key] = [item]
            elif len(hp) < KEEP:
                heapq.heappush(hp, item)
            elif item > hp[0]:
                heapq.heapreplace(hp, item)

    def result(self, k=POOL_K):
        return {key: [(round(s, 3), h) for s, _, h in thin([(s, t, h) for s, t, _, h in hp], k)]
                for key, hp in self.heaps.items()}


INDEX = None   # a CLIP index to use instead of the library's own (tests)


def library_signals(db):
    """signals() with whatever CLIP is ready now (never waits). The library's CLIP index belongs to the library at
    db.ROOT: a database elsewhere (a test sandbox) gets CLIP only through INDEX."""
    if INDEX is not None:
        return signals(db, clip_scores(INDEX))
    path = db.execute("PRAGMA database_list").fetchone()[2]
    from . import db as pdb
    mine = bool(path) and os.path.realpath(path) == os.path.realpath(pdb.ROOT / "library.db")
    return signals(db, clip_scores() if mine else None)
