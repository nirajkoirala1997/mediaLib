"""Near-duplicate detection from 320px thumbnails (detection only).

  ./run.command photolib.near_dupes run [--dry-run]
  ./run.command photolib.near_dupes stats

Computes a 64-bit perceptual hash (pHash) from cache/thumb/<hash>.webp, finds pairs within
Hamming distance <= 4 inside the same media kind (with a pixel-difference guard for PNGs),
merges transitive pairs via union-find, and stores groups in near_dupe_group / near_dupe_item.
Never trashes, moves, or modifies any files.
"""
import argparse
import json
import math
import time
from collections import defaultdict

import numpy as np
from PIL import Image

from . import media
from .db import connect
from .organize import VISIBLE

MAX_DIST = 4
PNG_MEAN_DIFF = 0.025
PNG_CHANGED_SHARE = 0.12
PNG_PX_THRESH = 0.08
PNG_MAX_ASPECT_RATIO = 1.15

# Orthonormal 32x32 DCT-II basis matrix (computed once).
def _dct_matrix(n: int = 32) -> np.ndarray:
    k = np.arange(n, dtype=np.float32)[:, None]
    x = np.arange(n, dtype=np.float32)[None, :]
    m = np.cos(math.pi * (2 * x + 1) * k / (2 * n))
    m[0, :] *= math.sqrt(1.0 / n)
    m[1:, :] *= math.sqrt(2.0 / n)
    return m


_DCT = _dct_matrix(32)
_BANDS = ((0x1FFF, 0), (0x1FFF, 13), (0x1FFF, 26), (0x1FFF, 39), (0xFFF, 52))


def phash_image(img: Image.Image) -> int:
    """64-bit perceptual hash from a PIL Image."""
    arr = np.asarray(img.convert("L").resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float32)
    dct = _DCT @ arr @ _DCT.T
    low = dct[:8, :8].ravel()
    med = float(np.median(low[1:]))
    bits = low > med
    h = 0
    for b in bits:
        h = (h << 1) | int(bool(b))
    return h


def sharpness_image(img: Image.Image) -> float:
    """Variance of the Laplacian on the grey thumbnail: higher = more fine detail = sharper."""
    a = np.asarray(img.convert("L"), dtype=np.float32)
    lap = a[1:-1, :-2] + a[1:-1, 2:] + a[:-2, 1:-1] + a[2:, 1:-1] - 4 * a[1:-1, 1:-1]
    return float(lap.var())


def ensure_sharpness(db, hashes):
    """Fill near_dupe_hash.sharp for these content hashes (rows must exist)."""
    hs = list(hashes)
    todo = []
    for k in range(0, len(hs), 900):
        chunk = hs[k:k + 900]
        todo += [r[0] for r in db.execute(
            f"SELECT content_hash FROM near_dupe_hash WHERE sharp IS NULL AND content_hash IN ({','.join('?' * len(chunk))})", chunk)]
    rows = []
    for h in todo:
        try:
            with Image.open(media.cache_paths(h)[0]) as im:
                rows.append((sharpness_image(im), h))
        except Exception:
            continue
    if rows:
        with db:
            db.executemany("UPDATE near_dupe_hash SET sharp=? WHERE content_hash=?", rows)
    return len(rows)


def phash(content_hash: str) -> int:
    with Image.open(media.cache_paths(content_hash)[0]) as im:
        return phash_image(im)


def _png_similar(path_a, path_b) -> bool:
    """Pixel-difference guard for PNGs: stops UI screenshots with different content from colliding."""
    try:
        with Image.open(path_a) as ia, Image.open(path_b) as ib:
            wa, ha = ia.size
            wb, hb = ib.size
            if min(wa, ha, wb, hb) <= 0:
                return False
            ara, arb = wa / ha, wb / hb
            if max(ara / arb, arb / ara) > PNG_MAX_ASPECT_RATIO:
                return False
            a = np.asarray(ia.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
            b = np.asarray(ib.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    except OSError:
        return False
    diff = np.abs(a - b)
    mean_diff = float(diff.mean())
    changed = float((diff.max(axis=2) > PNG_PX_THRESH).mean())
    return mean_diff <= PNG_MEAN_DIFF and changed <= PNG_CHANGED_SHARE


def compute_hashes(db, hashes):
    """{content_hash: int_phash}, cached in near_dupe_hash."""
    have = {}
    hs = list(hashes)
    for k in range(0, len(hs), 900):
        chunk = hs[k:k + 900]
        for h, hex_p in db.execute(
            f"SELECT content_hash, phash FROM near_dupe_hash WHERE content_hash IN ({','.join('?' * len(chunk))})",
            chunk,
        ):
            have[h] = int(hex_p, 16)

    todo = [h for h in hs if h not in have]
    new_rows = []
    for h in todo:
        try:
            p = phash(h)
        except Exception:
            continue
        have[h] = p
        new_rows.append((h, f"{p:016x}"))
    if new_rows:
        with db:
            db.executemany(
                "INSERT INTO near_dupe_hash(content_hash, phash) VALUES (?, ?) "
                "ON CONFLICT(content_hash) DO UPDATE SET phash = excluded.phash, sharp = NULL",
                new_rows,
            )
    return have


def find_groups(items, phashes, max_dist: int = MAX_DIST):
    """Cluster items [(content_hash, kind, fmt)] within Hamming distance <= max_dist via union-find.

    Returns list of (kind, [(content_hash, distance_from_rep), ...]).
    """
    by_kind = defaultdict(list)
    for ch, kind, fmt in items:
        if ch in phashes:
            by_kind[kind].append((ch, fmt, phashes[ch]))

    groups = []
    for kind, entries in sorted(by_kind.items()):
        n = len(entries)
        if n < 2:
            continue
        parent = list(range(n))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                if ra > rb:
                    ra, rb = rb, ra
                parent[rb] = ra

        # 5-band pigeonhole index: any pair with <= 4 differing bits shares at least one band.
        use_bands = max_dist <= 4
        buckets = [defaultdict(list) for _ in _BANDS] if use_bands else None
        if use_bands:
            for idx, (_, _, hv) in enumerate(entries):
                for b_idx, (mask, shift) in enumerate(_BANDS):
                    buckets[b_idx][(hv >> shift) & mask].append(idx)

        png_cache = {}
        for i in range(n):
            ch_i, fmt_i, h_i = entries[i]
            if use_bands:
                cands = set()
                for b_idx, (mask, shift) in enumerate(_BANDS):
                    for j in buckets[b_idx][(h_i >> shift) & mask]:
                        if j > i:
                            cands.add(j)
            else:
                cands = range(i + 1, n)
            for j in cands:
                if find(i) == find(j):
                    continue
                ch_j, fmt_j, h_j = entries[j]
                if (h_i ^ h_j).bit_count() > max_dist:
                    continue
                if fmt_i == "png" or fmt_j == "png":
                    key = (ch_i, ch_j) if ch_i < ch_j else (ch_j, ch_i)
                    ok = png_cache.get(key)
                    if ok is None:
                        ok = _png_similar(media.cache_paths(ch_i)[0], media.cache_paths(ch_j)[0])
                        png_cache[key] = ok
                    if not ok:
                        continue
                union(i, j)

        comps = defaultdict(list)
        for i in range(n):
            comps[find(i)].append(i)
        for idxs in comps.values():
            if len(idxs) < 2:
                continue
            idxs.sort(key=lambda idx: entries[idx][0])
            rep_h = entries[idxs[0]][2]
            members = [(entries[idx][0], (entries[idx][2] ^ rep_h).bit_count()) for idx in idxs]
            groups.append((kind, members))
    return groups


def detect(db, max_dist: int = MAX_DIST, dry_run: bool = False):
    """Detect near-duplicate groups across live thumbnails and store in near_dupe_group / near_dupe_item."""
    rows = db.execute(f"""
        SELECT content_hash, min(kind) AS kind, min(format) AS fmt
        FROM media
        WHERE content_hash IS NOT NULL AND kind IS NOT NULL AND thumb_ok = 1 AND {VISIBLE}
        GROUP BY content_hash
        ORDER BY content_hash
    """).fetchall()
    items = [(r["content_hash"], r["kind"], r["fmt"]) for r in rows]
    phashes = compute_hashes(db, [it[0] for it in items])
    groups = find_groups(items, phashes, max_dist=max_dist)

    if not dry_run:
        now = int(time.time() * 1000)
        with db:
            db.execute("DELETE FROM near_dupe_item")
            db.execute("DELETE FROM near_dupe_group")
            for kind, members in groups:
                gid = db.execute(
                    "INSERT INTO near_dupe_group(kind, created_at) VALUES (?, ?)",
                    (kind, now),
                ).lastrowid
                db.executemany(
                    "INSERT INTO near_dupe_item(content_hash, group_id, distance) VALUES (?, ?, ?)",
                    [(ch, gid, dist) for ch, dist in members],
                )
        ensure_sharpness(db, [ch for _, members in groups for ch, _ in members])

    return {
        "scanned": len(phashes),
        "groups": len(groups),
        "items": sum(len(m) for _, m in groups),
    }


def stats(db):
    g = db.execute("SELECT kind, count(*) FROM near_dupe_group GROUP BY kind").fetchall()
    n = db.execute("SELECT count(*) FROM near_dupe_item").fetchone()[0]
    h = db.execute("SELECT count(*) FROM near_dupe_hash").fetchone()[0]
    return {"hashed": h, "groups": {k: c for k, c in g}, "items": n}


def main():
    ap = argparse.ArgumentParser(prog="photolib.near_dupes")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--max-dist", type=int, default=MAX_DIST)
    r.add_argument("--dry-run", action="store_true")
    sub.add_parser("stats")
    a = ap.parse_args()
    db = connect()
    if a.cmd == "run":
        print(json.dumps(detect(db, max_dist=a.max_dist, dry_run=a.dry_run), indent=2))
    elif a.cmd == "stats":
        print(json.dumps(stats(db), indent=2))


if __name__ == "__main__":
    main()
