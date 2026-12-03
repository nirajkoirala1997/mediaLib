"""Propose dates for undated dump files from file names and folder neighbours.

  ./run.command photolib.undated run [--dry-run]
  ./run.command photolib.undated list

Proposals only: writes to `date_proposal` in library.db; media.taken_ms and files on disk are never changed.
Accepted or user-set rows are preserved across re-runs.
"""
import argparse
import json
import os
import re
import time
from collections import Counter, defaultdict
from datetime import datetime

from . import group
from .db import connect
from .organize import HANDMADE, VISIBLE, top_folder

_DATE_ONLY = (
    re.compile(r"(?<!\d)(199\d|20\d\d)[-_](0[1-9]|1[0-2])[-_](0[1-9]|[12]\d|3[01])(?!\d)"),
    re.compile(r"(?<!\d)(199\d|20\d\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)"),
)
_STEM_NUM = re.compile(r"^(.*?)(\d+)$")
_GENERIC_EXPORT = re.compile(r"^photos from \d{4}$", re.I)
_GOOGLE_YEAR = re.compile(r"/Photos from (\d{4})/[^/]+$")


def _natural_key(name: str):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def extract_name_time(name: str, now_ms: int | None = None) -> int | None:
    """Date/time encoded in a file or folder name as epoch ms, or None."""
    now_ms = int(time.time() * 1000) + 86400_000 if now_ms is None else now_ms
    t = group.name_time(name)
    if t is not None and group.MIN_YEAR_MS <= t <= now_ms:
        return t
    for rx in _DATE_ONLY:
        m = rx.search(name)
        if not m:
            continue
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, 0, 0)
        except ValueError:
            continue
        t = int(dt.timestamp() * 1000)
        if group.MIN_YEAR_MS <= t <= now_ms:
            return t
    return None


def _stem_seq(name: str):
    stem = os.path.splitext(name)[0].lower()
    m = _STEM_NUM.match(stem)
    return (m.group(1), int(m.group(2))) if m else None


def _from_folder_path(folder: str, now_ms: int):
    parts = folder.split("/")
    for part in reversed(parts[1:]):      # skip LIB root; prefer deepest dated folder
        if _GENERIC_EXPORT.match(part):
            continue
        t = extract_name_time(part, now_ms)
        if t is not None:
            return t, part
    return None, None


def propose(db, dry_run: bool = False):
    """Compute date proposals for undated dump files and store them in `date_proposal`."""
    now_ms = int(time.time() * 1000) + 86400_000
    rows = db.execute(f"""
        SELECT id, rel_path, content_hash, taken_ms, camera_make, camera_model
        FROM media
        WHERE content_hash IS NOT NULL AND kind IS NOT NULL AND {VISIBLE}
    """).fetchall()

    by_hash = defaultdict(list)
    by_folder = defaultdict(list)
    # Identify copy-date piles so they aren't used as reliable neighbour anchors.
    anchored = {}
    prelim = []
    for r in rows:
        by_hash[r["content_hash"]].append(r)
        folder, name = r["rel_path"].rsplit("/", 1) if "/" in r["rel_path"] else ("", r["rel_path"])
        t = r["taken_ms"] if r["taken_ms"] and group.MIN_YEAR_MS <= r["taken_ms"] <= now_ms else None
        nt = group.name_time(name)
        if nt is not None and group.MIN_YEAR_MS <= nt <= now_ms:
            if t is None or (nt < t and group.local_day(nt) != group.local_day(t)):
                t = nt
        cam = bool(r["camera_make"] or r["camera_model"])
        prelim.append((r["id"], folder, name, t, cam, nt is not None))

    pile = Counter(group.local_day(t) for _, _, _, t, cam, has_nt in prelim if t is not None and not cam and not has_nt)
    for mid, folder, name, t, cam, has_nt in prelim:
        reliable = t is not None and (cam or has_nt or pile[group.local_day(t)] < group.COPY_PILE)
        if reliable:
            anchored[mid] = t
        by_folder[folder].append((name, mid, t if reliable else None))
    for folder in by_folder:
        by_folder[folder].sort(key=lambda entry: _natural_key(entry[0]))

    # Build proposals for unique dump hashes that lack any valid taken_ms / group.name_time.
    results = []
    for h, copies in by_hash.items():
        tops = {top_folder(r["rel_path"]) for r in copies}
        src = sorted((r for r in copies if top_folder(r["rel_path"]) in group.SOURCES), key=lambda r: r["rel_path"])
        if not src or (tops & HANDMADE) or (tops - set(group.SOURCES)):
            continue
        ts = [r["taken_ms"] for r in copies if r["taken_ms"] and group.MIN_YEAR_MS <= r["taken_ms"] <= now_ms]
        named = [t for r in copies if (t := group.name_time(r["rel_path"].rsplit("/", 1)[1])) and group.MIN_YEAR_MS <= t <= now_ms]
        if ts or named:
            continue

        r0 = src[0]
        prop = _propose_one(r0, copies, by_folder, now_ms)
        results.append((r0["id"], r0["rel_path"], prop))

    if not dry_run:
        now = int(time.time() * 1000)
        with db:
            locked = {r[0] for r in db.execute(
                "SELECT media_id FROM date_proposal WHERE status = 'accepted' OR source = 'user'"
            )}
            db.execute("DELETE FROM date_proposal WHERE status <> 'accepted' AND source <> 'user'")
            for mid, _, (ms, src_kind, reason, conf) in results:
                if mid in locked:
                    continue
                db.execute("""
                    INSERT INTO date_proposal(media_id, proposed_ms, source, reason, confidence, status, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'proposed', ?)
                """, (mid, ms, src_kind, reason, conf, now))

    counts = Counter(p[1] for _, _, p in results)
    return {
        "undated": len(results),
        "dated": len(results) - counts["undated"],
        "by_source": dict(counts),
        "items": [{"id": mid, "rel_path": rel, "proposed_ms": p[0], "source": p[1], "reason": p[2], "confidence": p[3]}
                  for mid, rel, p in results],
    }


def google_year(rel):
    """Google Takeout files each photo under 'Photos from YYYY' by its own date: a strong hint for the year."""
    m = _GOOGLE_YEAR.search(rel)
    return int(m.group(1)) if m else None


def _propose_one(r0, copies, by_folder, now_ms):
    """(ms | None, source, reason, confidence). A guess from neighbours or folders that lands outside the year
    Google filed the file under is dropped: the folder year is the better evidence."""
    ms, source, reason, conf = _guess(r0, copies, by_folder, now_ms)
    years = {y for c in copies if (y := google_year(c["rel_path"]))}
    if not years or (source == "filename" and ms is not None):    # a date the camera wrote into the name wins
        return ms, source, reason, conf
    gy = " or ".join(str(y) for y in sorted(years))
    if ms is None:
        return None, "undated", f"{reason}; Google filed it under {gy}", "low"
    if datetime.fromtimestamp(ms / 1000).year not in years:
        when = datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d")
        return None, "undated", f"Google filed it under {gy}, but {reason} gives {when}", "low"
    return ms, source, reason, conf


def _guess(r0, copies, by_folder, now_ms):
    # 1. Relaxed date in file name (e.g. date-only YYYY-MM-DD or YYYYMMDD).
    for r in copies:
        name = r["rel_path"].rsplit("/", 1)[-1]
        t = extract_name_time(name, now_ms)
        if t is not None:
            return t, "filename", f"date in file name ({name})", "high"

    # 2. Neighbours in the same folder (checking all dump copies, primary first).
    for r in [r0] + [c for c in copies if c["id"] != r0["id"]]:
        folder, name = r["rel_path"].rsplit("/", 1) if "/" in r["rel_path"] else ("", r["rel_path"])
        entries = by_folder.get(folder, [])
        idx = next((k for k, e in enumerate(entries) if e[1] == r["id"]), None)
        if idx is None:
            continue
        prev_e = next(((entries[k][0], entries[k][2]) for k in range(idx - 1, -1, -1) if entries[k][2] is not None), None)
        next_e = next(((entries[k][0], entries[k][2]) for k in range(idx + 1, len(entries)) if entries[k][2] is not None), None)
        short_folder = folder.split("/", 1)[-1] if "/" in folder else folder

        if prev_e and next_e:
            pn, pt = prev_e
            nn, nt = next_e
            span_ms = abs(nt - pt)
            if group.local_day(pt) == group.local_day(nt) or span_ms <= 24 * 3600_000:
                return (pt + nt) // 2, "neighbours", f"between {pn} and {nn} in {short_folder}", "high"
            if span_ms <= 7 * 86400_000:
                return (pt + nt) // 2, "neighbours", f"between {pn} and {nn} in {short_folder}", "medium"

        # Single neighbour (or wide gap): sequence-number adjacency or compact folder span.
        seq_self = _stem_seq(name)
        for nbr in (prev_e, next_e):
            if nbr and seq_self:
                seq_n = _stem_seq(nbr[0])
                if seq_n and seq_n[0] == seq_self[0] and abs(seq_n[1] - seq_self[1]) <= 20:
                    return nbr[1], "neighbours", f"adjacent to {nbr[0]} in {short_folder}", "medium"

        dated_ts = [e[2] for e in entries if e[2] is not None]
        if dated_ts and max(dated_ts) - min(dated_ts) <= 7 * 86400_000:
            nbr = prev_e or next_e
            return nbr[1], "neighbours", f"folder {short_folder} span", "medium"

    # 3. Folder name date (e.g. 2021-05-12 Goa).
    for r in [r0] + [c for c in copies if c["id"] != r0["id"]]:
        folder = r["rel_path"].rsplit("/", 1)[0] if "/" in r["rel_path"] else ""
        t, part = _from_folder_path(folder, now_ms)
        if t is not None:
            return t, "folder", f"date in folder name ({part})", "medium"

    return None, "undated", "no date in file name, folder or neighbours", "low"


def set_date(db, media_id: int, ref_media_id: int | None = None, day: str | None = None):
    """Manually set & accept a date for an undated file ('same day as this photo' or YYYY-MM-DD)."""
    if ref_media_id is not None:
        ref = db.execute("SELECT rel_path, taken_ms FROM media WHERE id = ?", (ref_media_id,)).fetchone()
        if ref is None or ref["taken_ms"] is None:
            raise ValueError("reference photo has no date")
        ms = ref["taken_ms"]
        reason = f"same day as {os.path.basename(ref['rel_path'])}"
    elif day is not None:
        dt = datetime.fromisoformat(day)
        if len(day) == 10:
            dt = datetime(dt.year, dt.month, dt.day, 12, 0, 0)
        ms = int(dt.timestamp() * 1000)
        reason = f"set by user ({day})"
    else:
        raise ValueError("provide ref_media_id or day")
    now = int(time.time() * 1000)
    with db:
        db.execute("""
            INSERT INTO date_proposal(media_id, proposed_ms, source, reason, confidence, status, updated_at)
            VALUES (?, ?, 'user', ?, 'user', 'accepted', ?)
            ON CONFLICT(media_id) DO UPDATE SET
              proposed_ms=excluded.proposed_ms, source='user', reason=excluded.reason,
              confidence='user', status='accepted', updated_at=excluded.updated_at
        """, (media_id, ms, reason, now))
    return ms


def accept(db, media_id: int):
    with db:
        cur = db.execute("UPDATE date_proposal SET status='accepted', updated_at=? WHERE media_id=? AND proposed_ms IS NOT NULL",
                         (int(time.time() * 1000), media_id))
        if cur.rowcount == 0:
            raise ValueError("no dated proposal to accept")


DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def listing(db):
    """Every file with a date proposal, for the review screen. Columnar like /api/organised/items.
    s = status: 0 a date is proposed, 1 no date found, 2 date accepted (so it is in an event now)."""
    rows = db.execute(f"""
        SELECT m.id, m.rel_path, m.content_hash, m.kind, m.duration_s, m.thumb_ok, m.error,
               d.proposed_ms, d.source, d.reason, d.confidence, d.status
        FROM date_proposal d JOIN media m ON m.id = d.media_id
        WHERE m.content_hash IS NOT NULL AND {VISIBLE.replace('rel_path', 'm.rel_path')}""").fetchall()
    st = lambda r: 2 if r["status"] == "accepted" else 0 if r["proposed_ms"] is not None else 1
    rows = sorted(rows, key=lambda r: (st(r), _natural_key(r["rel_path"])))
    return {
        "id": [r["id"] for r in rows], "h": [r["content_hash"] for r in rows],
        "t": [r["proposed_ms"] // 1000 if r["proposed_ms"] is not None else None for r in rows],
        "v": [1 if r["kind"] == "video" else 0 for r in rows],
        "d": [round(r["duration_s"]) if r["duration_s"] else 0 for r in rows],
        "ok": [1 if r["thumb_ok"] else (2 if r["error"] else 0) for r in rows],
        "s": [st(r) for r in rows],
        "name": [r["rel_path"].rsplit("/", 1)[1] for r in rows],
        "from": [r["rel_path"].split("/", 1)[1].rsplit("/", 1)[0] for r in rows],
        "why": [r["reason"] or "" for r in rows],
        "src": [r["source"] for r in rows],
        "gy": [google_year(r["rel_path"]) for r in rows],
        "p": list(range(len(rows))),                        # one section per file in the review screen
    }


def edit(db, op, ids, day=None):
    """accept | set (day = YYYY-MM-DD) | reset, for files that have a date proposal. Returns how many changed.
    The caller regroups afterwards so the files join (or leave) their events."""
    try:
        ids = sorted({int(i) for i in ids})
    except (TypeError, ValueError):
        raise ValueError("bad ids")
    if not ids or len(ids) > 1000:
        raise ValueError("nothing selected")
    known = {r[0] for r in db.execute(
        f"SELECT media_id FROM date_proposal WHERE media_id IN ({','.join('?' * len(ids))})", ids)}
    if op == "accept":
        n = 0
        for i in ids:
            try:
                accept(db, i)
                n += 1
            except ValueError:
                pass                                        # no date proposed for this one: skip it
        if not n:
            raise ValueError("none of these has a proposed date")
        return n
    if op == "set":
        m = DAY.match(day or "")
        if not m:
            raise ValueError("date must be YYYY-MM-DD")
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12)
        except ValueError:
            raise ValueError("no such date")
        if not group.MIN_YEAR_MS <= dt.timestamp() * 1000 <= time.time() * 1000 + 86400_000:
            raise ValueError("date must be between 1990 and today")
        for i in ids:
            if i not in known:
                raise ValueError("only undated files can get a date here")
        for i in ids:
            set_date(db, i, day=day)
        return len(ids)
    if op == "reset":
        with db:
            n = db.execute(f"DELETE FROM date_proposal WHERE status = 'accepted' AND media_id IN ({','.join('?' * len(ids))})",
                           ids).rowcount
        if not n:
            raise ValueError("no accepted date to clear")
        return n
    raise ValueError("unknown op")


def main():
    ap = argparse.ArgumentParser(prog="photolib.undated")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    sub.add_parser("list")
    a = ap.parse_args()
    db = connect()
    if a.cmd == "run":
        res = propose(db, a.dry_run)
        print(json.dumps({k: v for k, v in res.items() if k != "items"}, indent=2))
    elif a.cmd == "list":
        rows = db.execute("""
            SELECT d.media_id, m.rel_path, d.proposed_ms, d.source, d.confidence, d.status, d.reason
            FROM date_proposal d JOIN media m ON m.id = d.media_id
            ORDER BY d.source, m.rel_path
        """).fetchall()
        for row in rows:
            when = datetime.fromtimestamp(row["proposed_ms"] / 1000).strftime("%Y-%m-%d %H:%M") if row["proposed_ms"] else "undated"
            print(f"{row['media_id']:>6}  {when:<16}  {row['status']:<8}  {row['source']:<10}  {row['rel_path']}  ({row['reason']})")


if __name__ == "__main__":
    main()
