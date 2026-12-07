"""How good each face looks, for picking the best photo: head angle, eyes open, smile, sharpness.

  ./run.command photolib.face_quality index [--limit N]      measure every face not measured yet (resumable)
  ./run.command photolib.face_quality report OUT.html [-n 20] the best and worst photos side by side, to check

Models, both from InsightFace buffalo_l (the same pack as faces.py), both fed a 192 px crop centred on the face's
box, 1.5x its larger side, raw 0-255 RGB (they normalise inside: checked against the detector's eyes):
  1k3d68.onnx   68 points in 3D, the iBUG layout (jaw 0-16, nose 27-35, eyes 36-47, mouth 48-67): head angle, smile.
  2d106det.onnx 106 points in 2D, eyes at 33-42 and 87-96: whether the eyes are open. Its eyelids follow the real
                eye (they close up on a shut eye); the 3D model's eyes stay much the same open or shut.
Everything after the models is plain geometry, so it runs the same on macOS, Windows and Linux.

Scores are rough by nature: a blink on a small, dark face can be missed. Favourites always outrank the maths.
"""
import argparse
import base64
import html
import json
import math
import sys
import threading
import time

import numpy as np
from PIL import Image

from . import db as pdb
from . import faces
from .media import cache_paths

MODEL, EYES_MODEL = "1k3d68.onnx", "2d106det.onnx"
CROP = 192
FACE_PX = 128                                     # faces are measured for sharpness at this width


def missing():
    """The face quality models not on this computer. A library set up before face quality existed has the face
    models but not these two, and the background index then skips this stage without a word, so say which."""
    d = faces.model_dir()
    return [n for n in (MODEL, EYES_MODEL) if not (d / n).is_file()]


def has_model():
    return not missing()


MISSING_TEXT = "face quality: models missing ({}): run setup again to download them (your photos are not touched)"


class Landmarks:
    """For one face box: (68 points in 3D, 106 points in 2D), in the image's pixels (z in the same scale)."""

    def __init__(self, path=None, eyes_path=None):
        self.s = faces._session(path or faces.model_dir() / MODEL)
        self.e = faces._session(eyes_path or faces.model_dir() / EYES_MODEL)
        self.inp, self.einp = self.s.get_inputs()[0].name, self.e.get_inputs()[0].name

    def __call__(self, im, box):
        x1, y1, x2, y2 = box
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        s = CROP / (max(x2 - x1, y2 - y1) * 1.5)
        h = CROP / 2
        crop = im.transform((CROP, CROP), Image.Transform.AFFINE, (1 / s, 0, cx - h / s, 0, 1 / s, cy - h / s),
                            resample=Image.Resampling.BILINEAR)
        x = np.asarray(crop, np.float32).transpose(2, 0, 1)[None]
        p = self.s.run(None, {self.inp: x})[0][0][-68 * 3:].reshape(68, 3).astype(np.float64)
        p[:, :2] = (p[:, :2] + 1) * h
        p[:, 2] *= h
        p[:, :2] = (p[:, :2] - h) / s + [cx, cy]
        p[:, 2] /= s
        q = self.e.run(None, {self.einp: x})[0][0].reshape(106, 2).astype(np.float64)
        q = (q + 1) * h
        q = (q - h) / s + [cx, cy]
        return p, q


# ---------- geometry on the 68 points (no model: tested on its own) ----------

def pose(p):
    """(yaw, pitch, roll) in degrees from 68 3D points. 0, 0, 0 = looking straight at the camera.
    Yaw: depth difference across the outer eye corners. Pitch: depth difference from the nose bridge to the chin,
    less the forward lean a face has when level (the chin sits further back than the bridge). Roll: the eye line."""
    p = np.asarray(p, np.float64)
    e = p[45] - p[36]
    yaw = math.degrees(math.atan2(e[2], math.hypot(e[0], e[1])))
    roll = math.degrees(math.atan2(e[1], e[0]))
    v = p[8] - p[27]
    pitch = math.degrees(math.atan2(v[2], math.hypot(v[0], v[1]))) - PITCH_LEVEL
    return yaw, pitch, roll


PITCH_LEVEL = 4.0                                 # what level faces read (3-6 in a checked group photo)


def _opening(eye):
    """One eye's outline (any order): its height across the corner-to-corner line / its width. The corners are the
    two points furthest apart. Open eyes facing the camera read about 0.25; shut or looking down, 0.10-0.14."""
    e = np.asarray(eye, np.float64)[:, :2]
    d = np.linalg.norm(e[:, None] - e[None], axis=2)
    i, j = np.unravel_index(d.argmax(), d.shape)
    w = d[i, j]
    if not w:
        return 0.0
    u = (e[j] - e[i]) / w
    h = (e - e[i]) @ np.array([-u[1], u[0]])
    return float((h.max() - h.min()) / w)


def eyes_open(q):
    """From the 106 points: the less open of the two eyes, since one shut eye spoils the photo."""
    return min(_opening(q[33:43]), _opening(q[87:97]))


def smile(p):
    """Mouth corner-to-corner width / outer eye distance: about 0.55 closed-mouth, 0.65-0.7 for a broad grin."""
    p = np.asarray(p, np.float64)[:, :2]
    d = np.linalg.norm(p[45] - p[36])
    return float(np.linalg.norm(p[54] - p[48]) / d) if d else 0.0


def sharpness(im, box):
    """Laplacian variance of the face, resized to FACE_PX: comparable between big and small faces."""
    x1, y1, x2, y2 = (int(round(v)) for v in box)
    f = im.crop((x1, y1, x2, y2)).convert("L")
    if f.width < 8 or f.height < 8:
        return 0.0
    f = f.resize((FACE_PX, max(8, round(FACE_PX * f.height / f.width))), Image.Resampling.BILINEAR)
    a = np.asarray(f, np.float32)
    lap = a[1:-1, :-2] + a[1:-1, 2:] + a[:-2, 1:-1] + a[2:, 1:-1] - 4 * a[1:-1, 1:-1]
    return float(lap.var())


# ---------- indexing ----------

def index(db, limit=None, preview=None, progress=print, landmarks=None, step=None, stop=None):
    """Measure every face that has no face_quality row, one preview open per photo. The model is loaded only
    when there is something to do. Faces of an unreadable preview get a row of NULLs so they aren't retried."""
    preview = preview or (lambda h: cache_paths(h)[1])
    todo = db.execute("""SELECT f.id, f.x, f.y, f.w, f.h, m.content_hash FROM face f JOIN media m ON m.id = f.media_id
                         WHERE f.id NOT IN (SELECT face_id FROM face_quality) AND f.source != 'rejected'
                           AND m.content_hash IS NOT NULL
                         ORDER BY m.content_hash""").fetchall()
    by = {}
    for r in todo:
        by.setdefault(r["content_hash"], []).append(r)
    photos = list(by.items())[:limit]
    progress(f"face quality: {len(photos)} photos to measure")
    if step:
        step(0, len(photos))
    if not photos:
        return {"photos": 0, "faces": 0, "failed": 0}
    lm = landmarks or Landmarks()
    n, failed, done = 0, 0, 0
    for k, (h, rows) in enumerate(photos, 1):
        if stop and stop():
            break
        done = k
        out = []
        try:
            with Image.open(preview(h)) as im:
                im = im.convert("RGB")
            W, H = im.size
            for r in rows:
                box = (r["x"] * W, r["y"] * H, (r["x"] + r["w"]) * W, (r["y"] + r["h"]) * H)
                p, q = lm(im, box)
                out.append((r["id"], *pose(p), eyes_open(q), smile(p), sharpness(im, box)))
        except Exception as e:
            failed += 1
            out = [(r["id"], None, None, None, None, None, None) for r in rows]
            progress(f"face quality: {h[:12]}… {type(e).__name__}: {e}")
        with db:
            db.executemany("INSERT OR REPLACE INTO face_quality VALUES (?,?,?,?,?,?,?,?)",
                           [(*o, int(time.time())) for o in out])
        n += len(out)
        if step:
            step(k, len(photos))
    return {"photos": done, "faces": n, "failed": failed}


# ---------- the photo score ----------

def _ramp(v, lo, hi):
    """0 at lo, 1 at hi, straight in between (either direction)."""
    if v is None:
        return 0.0
    t = (v - lo) / (hi - lo)
    return min(1.0, max(0.0, t))


def face_score(q, w):
    """0..1 for one face: facing the camera, eyes open, sharp, not tiny. w = face width / photo width."""
    if q["yaw"] is None:
        return 0.0
    facing = _ramp(abs(q["yaw"]), 45, 15) * _ramp(abs(q["pitch"]), 40, 15)
    # A laugh narrows the eyes to what a blink looks like: a real grin (not a soft smile, about 0.65) excuses them.
    eyes = max(_ramp(q["eyes"], 0.15, 0.24), 0.8 * _ramp(q["smile"], 0.64, 0.72))
    sharp = _ramp(math.log10(max(q["sharp"], 1)), 1.3, 2.3)
    size = _ramp(w, 0.02, 0.08)
    return facing * (0.35 + 0.65 * eyes) * (0.3 + 0.7 * sharp) * (0.5 + 0.5 * size)


SURE = 0.6       # detector confidence below this is mostly not a face (the back of a head, a camera): checked on
                 # 174 faces in public photos, where real faces had a median of 0.87


def _cut(r):
    return r["x"] <= 0.005 or r["y"] <= 0.005 or r["x"] + r["w"] >= 0.995 or r["y"] + r["h"] >= 0.995


def _finish(main, lead):
    """0..0.15: what separates good photos once every face passes (the main score tops out on those, so ties).
    How straight on, how crisp beyond merely sharp, how much of the frame the main face fills, where it sits
    (a little above the middle reads best), how big the smile, how clearly open the eyes."""
    n = len(main)
    straight = sum((1 - min(abs(r["yaw"] or 90), 45) / 45) * (1 - min(abs(r["pitch"] or 90), 40) / 40)
                   for r in main) / n
    crisp = sum(_ramp(math.log10(max(r["sharp"] or 1, 1)), 2.3, 3.0) for r in main) / n
    fills = _ramp(lead["w"], 0.08, 0.3)
    cx, cy = lead["x"] + lead["w"] / 2, lead["y"] + lead["h"] / 2
    placed = 1 - min(1.0, math.hypot(cx - 0.5, (cy - 0.4) * 1.2) / 0.5)
    grin = sum(_ramp(r["smile"], 0.72, 0.85) for r in main) / n
    bright = sum(_ramp(r["eyes"], 0.24, 0.32) for r in main) / n
    return 0.04 * straight + 0.03 * crisp + 0.03 * fills + 0.02 * placed + 0.02 * grin + 0.01 * bright


_CACHE = {}


def _stamp(db):
    """What scores() depends on, in a few C-speed aggregate queries: faces measured (or measured again), faces rejected or moved
    between people, favourites and ratings. When it hasn't changed, the last scores still hold, so the Albums page
    doesn't redo the maths for every face on every visit (it would take seconds on a large library)."""
    q = db.execute("""SELECT count(*), coalesce(max(face_id), 0), total(yaw) + total(pitch) + total(roll) + total(eyes)
                             + total(smile) + total(sharp) FROM face_quality""").fetchone()
    f = db.execute("""SELECT count(*), coalesce(sum(source = 'rejected'), 0), coalesce(sum(id * coalesce(person_id, 0)), 0),
                             coalesce(sum(coalesce(score, 0)), 0) FROM face""").fetchone()
    m = db.execute("SELECT coalesce(sum(id * favourite), 0), coalesce(sum(id * coalesce(rating, 0)), 0) FROM media "
                   "WHERE favourite != 0 OR coalesce(rating, 0) != 0").fetchone()
    return (_db_key(db), *q, *f, *m)


def _db_key(db):
    """Which database: its file, so each request's own connection (one per handler thread) shares the cache. An
    in-memory database has no file (the path is empty for all of them), so there it is the connection itself."""
    path = db.execute("PRAGMA database_list").fetchone()[2]
    return path or ("memory", id(db))


def scores(db):
    """Cached _scores(db): worked out again only when _stamp changes. Callers must not change what it returns."""
    k = _stamp(db)
    if _CACHE.get("k") != k:
        _CACHE.clear()
        _CACHE.update(k=k, v=_scores(db))
    return _CACHE["v"]


def _scores(db):
    """{media_id: (score, detail)} for every photo with measured faces. Faces under a third of the photo's
    biggest face, much blurrier than the sharpest, or cut off at the edge are background and don't count, nor does
    anything the detector wasn't sure was a face. The weakest face decides most (one blink spoils a group photo),
    the average the rest; a small bonus for smiles; finer points to break ties (_finish); favourites and ratings on top
    (about 0..1.25, a favourite 1.5 more)."""
    rows = db.execute("""SELECT f.id, f.media_id, f.x, f.y, f.w, f.h, q.yaw, q.pitch, q.roll, q.eyes, q.smile, q.sharp,
                                f.score, m.favourite, m.rating
                         FROM face f JOIN face_quality q ON q.face_id = f.id JOIN media m ON m.id = f.media_id
                         WHERE f.source != 'rejected'""").fetchall()
    by = {}
    for r in rows:
        by.setdefault(r["media_id"], []).append(r)
    out = {}
    for mid, fs in by.items():
        fs = [r for r in fs if r["score"] is None or r["score"] >= SURE]
        if not fs:
            continue
        big = max(r["w"] for r in fs)
        sharpest = max(r["sharp"] or 0 for r in fs)
        lead = max(fs, key=lambda r: r["w"])
        # Background, not subjects: a lot smaller than the biggest face, a lot blurrier than the sharpest (out of
        # focus), or cut off at the frame's edge while someone else is the main face.
        main = [r for r in fs if r is lead or (r["w"] >= big / 3 and (r["sharp"] or 0) >= sharpest / 5
                                              and not _cut(r))]
        each = []
        for r in main:
            s = face_score(r, r["w"]) * (1.0 if r["score"] is None else _ramp(r["score"], SURE, 0.8))
            if _cut(r):
                s *= 0.5                                   # the main face cut off at the edge of the frame
            each.append(s)
        smiles = sum(_ramp(r["smile"], 0.58, 0.72) for r in main) / len(main)
        s = 0.7 * min(each) + 0.3 * sum(each) / len(each) + 0.1 * smiles + _finish(main, lead)
        # Your own choice wins: a favourite ranks above any photo that isn't one (the maths tops out near 1.25).
        s += 1.5 * bool(fs[0]["favourite"]) + 0.05 * (fs[0]["rating"] or 0)
        # main: the face ids that count, so albums about people can tell a subject from someone in the background.
        out[mid] = (s, {"faces": len(main), "weakest": round(min(each), 2), "smile": round(smiles, 2),
                        "main": [r["id"] for r in main], "lead_w": lead["w"]})
    return out


# ---------- picking the best ----------

_PEOPLE_CACHE, _PEOPLE_LOCK, _PEOPLE_KEEP = {}, threading.Lock(), 8


def _faces_stamp(db):
    """What _people() depends on: the face rows (found, rejected, scored, named or moved between people, and which
    vector each one has). Face quality measurements are not in it, so the background scoring doesn't throw the
    grouping away."""
    return (_db_key(db), *db.execute("""SELECT count(*), coalesce(max(id), 0), coalesce(sum(source = 'rejected'), 0),
                                               coalesce(sum(id * coalesce(person_id, 0)), 0),
                                               coalesce(sum(coalesce(score, 0)), 0), coalesce(sum(id * coalesce(vec_row, -1)), 0)
                                        FROM face""").fetchone())


def _people(db, ids, vec_dir=None):
    """Cached _people_now(): grouping the faces that have no person yet takes seconds on a large library, and the
    Albums page needs it on every visit. Worked out again only when the faces or the photos asked about change.
    Callers must not change what it returns."""
    key = (_faces_stamp(db), str(vec_dir), hash(tuple(ids)), len(ids))
    with _PEOPLE_LOCK:
        hit = _PEOPLE_CACHE.get(key)
    if hit is not None and hit[0] == list(ids):
        return hit[1]
    out = _people_now(db, ids, vec_dir)
    with _PEOPLE_LOCK:
        if len(_PEOPLE_CACHE) >= _PEOPLE_KEEP:
            _PEOPLE_CACHE.pop(next(iter(_PEOPLE_CACHE)))
        _PEOPLE_CACHE[key] = (list(ids), out)
    return out


def _people_now(db, ids, vec_dir=None):
    """{media id: {person key}} for these photos. A named person or a saved "Unnamed N" group is its person id;
    a face in no group yet is grouped here by its vector, at the People page's own level (faces.GROUP), so a
    person is shared out before anyone has been named."""
    out, free = {}, []
    for k in range(0, len(ids), 900):
        chunk = ids[k:k + 900]
        for r in db.execute(f"""SELECT id, media_id, person_id, vec_row FROM face
                                WHERE source != 'rejected' AND (score IS NULL OR score >= ?)
                                  AND media_id IN ({','.join('?' * len(chunk))})""", (SURE, *chunk)):
            if r["person_id"] is not None:
                out.setdefault(r["media_id"], set()).add(r["person_id"])
            elif r["vec_row"] is not None:
                free.append(r)
    if free:
        vecs = faces.load_vectors(vec_dir)
        free = [r for r in free if r["vec_row"] < len(vecs)]
        if free:
            v = vecs[[r["vec_row"] for r in free]].astype(np.float32)
            for g in faces._cluster(v, faces.GROUP, min(9, len(free)), 1):
                key = ("unnamed", free[g[0]]["id"])
                for i in g:
                    out.setdefault(free[i]["media_id"], set()).add(key)
    return out


def best(db, n=40, since_ms=None, until_ms=None, gap_s=120, per_person=None, vec_dir=None, sc=None, only=None,
         people=None):
    """The n best photo ids, one per moment: never two from the same burst (near-duplicate group) or within gap_s
    seconds of each other, and with per_person set, at most that many photos of any one person (named, a saved
    group, or faces alike enough), so the most photographed child doesn't fill the album. since_ms/until_ms: a
    period, by when the photo was taken. sc, people: scores() and _people() already worked out (several picks from
    one request); only: the photo ids allowed (say, the ones not in the Trash or taken out by hand)."""
    sc = scores(db) if sc is None else sc
    ids = [m for m in sc if only is None or m in only]
    if not ids:
        return []
    info = {}
    for k in range(0, len(ids), 900):
        chunk = ids[k:k + 900]
        for r in db.execute(f"""SELECT m.id, m.taken_ms, d.group_id FROM media m
                                LEFT JOIN near_dupe_item d ON d.content_hash = m.content_hash
                                WHERE m.id IN ({','.join('?' * len(chunk))})""", chunk):
            info[r[0]] = (r[1], r[2])
    if per_person and people is None:
        people = _people(db, ids, vec_dir)
    people = people or {}
    picked, groups, times, count = [], set(), [], {}
    for mid in sorted(ids, key=lambda m: -sc[m][0]):
        t, g = info.get(mid, (None, None))
        if (since_ms is not None and (t is None or t < since_ms)) or (until_ms is not None and (t is None or t >= until_ms)):
            continue
        if g is not None and g in groups:
            continue
        if t is not None and any(abs(t - u) < gap_s * 1000 for u in times):
            continue
        ps = people.get(mid, set())
        if per_person and any(count.get(p, 0) >= per_person for p in ps):
            continue
        picked.append(mid)
        if g is not None:
            groups.add(g)
        if t is not None:
            times.append(t)
        for p in ps:
            count[p] = count.get(p, 0) + 1
        if len(picked) == n:
            break
    return picked


# ---------- the check page ----------

def report(db, n=20, thumb=None):
    """A self-contained HTML page: the n best and n worst photos with faces, each with a tick box, and a count of
    how many of the best you'd agree with. Thumbnails are embedded, so the file can be opened anywhere."""
    thumb = thumb or (lambda h: cache_paths(h)[0])
    sc = scores(db)
    ranked = sorted(sc.items(), key=lambda kv: -kv[1][0])
    ids = [m for m, _ in ranked]
    hashes = {}
    for k in range(0, len(ids), 900):
        chunk = ids[k:k + 900]
        for r in db.execute(f"SELECT id, content_hash FROM media WHERE id IN ({','.join('?' * len(chunk))})", chunk):
            hashes[r[0]] = r[1]

    def card(mid, s, d):
        try:
            data = base64.b64encode(open(thumb(hashes[mid]), "rb").read()).decode()
            img = f"<img src='data:image/webp;base64,{data}' alt=''>"
        except OSError:
            img = "<div class=miss>no thumbnail</div>"
        info = html.escape(f"{s:.2f} · {d['faces']} face{'s' if d['faces'] != 1 else ''} · weakest {d['weakest']}")
        return f"<label class=card>{img}<input type=checkbox><span>{info}</span></label>"

    top = "".join(card(m, *sc[m]) for m in best(db, n=n))          # one per moment, as an album would pick
    worst = "".join(card(m, *v) for m, v in ranked[::-1][:n])
    return f"""<!doctype html><meta charset=utf-8><title>Best photo check</title>
<style>
body{{font:15px system-ui,sans-serif;margin:24px;background:#fafafa;color:#222}}
h2{{margin:28px 0 8px}} p{{max-width:60em}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px}}
.card{{display:flex;flex-direction:column;gap:4px;background:#fff;border:1px solid #ddd;border-radius:8px;padding:6px}}
.card img,.miss{{width:100%;aspect-ratio:1;object-fit:cover;border-radius:4px;background:#eee}}
.card span{{font-size:12px;color:#666}} .card:has(input:checked){{outline:3px solid #2a7}}
#tally{{font-weight:600}}
</style>
<h1>Best photo check</h1>
<p>{len(sc)} photos with faces were scored. Tick each photo you agree with: in the top row, ones you'd call among
your best; in the bottom row, ones you'd be happy to lose. <span id=tally></span></p>
<h2>Top {n}</h2><div class=grid id=best>{top}</div>
<h2>Bottom {n}</h2><div class=grid id=worst>{worst}</div>
<script>
const t = () => {{
  const c = id => [...document.querySelectorAll(`#${{id}} input`)];
  const b = c("best"), w = c("worst");
  document.getElementById("tally").textContent =
    `Agree: ${{b.filter(x => x.checked).length}} of ${{b.length}} best, ${{w.filter(x => x.checked).length}} of ${{w.length}} worst.`;
}};
document.addEventListener("change", t); t();
</script>"""


def main():
    ap = argparse.ArgumentParser(prog="photolib.face_quality")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ix = sub.add_parser("index")
    ix.add_argument("--limit", type=int)
    rp = sub.add_parser("report")
    rp.add_argument("out")
    rp.add_argument("-n", type=int, default=20)
    a = ap.parse_args()
    db = pdb.connect()
    if a.cmd == "index":
        if missing():                                   # else onnxruntime fails with a bare NO_SUCHFILE
            sys.exit(MISSING_TEXT.format(", ".join(missing())))
        print(json.dumps(index(db, limit=a.limit)))
    else:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(report(db, n=a.n))
        print(f"face quality: wrote {a.out}")


if __name__ == "__main__":
    main()
