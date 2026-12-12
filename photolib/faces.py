"""Faces: find them, describe them, name them. Local only (onnxruntime + numpy).

  ./run.command photolib.faces index [--limit N]   detect + embed every photo not done yet (resumable)
  ./run.command photolib.faces stats

Models: InsightFace buffalo_l in models/buffalo_l/ (det_10g.onnx = SCRFD-10G detector, w600k_r50.onnx = ArcFace
R50 recognition). Input is each photo's 1600 px preview (cache/prev), already upright, so boxes are stored
normalised 0..1 to that upright picture. Each face: box, 5 landmarks, and a 512-d unit vector, aligned to the
standard 112x112 ArcFace template first (5-point alignment).

Vectors live in vectors/faces/faces.f16.npy, row = face.vec_row. A photo is done once it has a face_scan row,
with or without faces.
"""
import argparse
import json
import os
import time
from pathlib import Path

import numpy as np
from PIL import Image

from . import winfs
from . import db as pdb
from .media import cache_paths
from .organize import PRESENT

MODEL_DIR = pdb.ROOT / "models" / "buffalo_l"         # the library's own copy; model_dir() also looks next to the app


def model_dir():
    """buffalo_l in the library, else next to the app (db.asset_dir). Looked up each time: a background download
    may finish while the app runs."""
    return pdb.asset_dir("models", "buffalo_l", "det_10g.onnx")


def has_models():
    d = model_dir()
    return (d / "det_10g.onnx").is_file() and (d / "w600k_r50.onnx").is_file()

VEC_DIR = pdb.ROOT / "vectors" / "faces"
DET_SIZE = 640
DET_THRESH = 0.5
NMS_IOU = 0.4
MIN_FACE_PX = 24                                   # smaller faces (in the 1600 px preview) aren't worth naming
ARCFACE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                    [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float32)


def _session(path):
    import onnxruntime as ort
    o = ort.SessionOptions()
    # Leave CPU headroom for the HTTP server and the browser while indexing in the background.
    o.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
    o.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), o, providers=["CPUExecutionProvider"])


class Detector:
    """SCRFD as shipped in buffalo_l: 3 strides, 2 anchors per cell, outputs scores / boxes / 5 points."""

    def __init__(self, path=None):
        self.s = _session(path or model_dir() / "det_10g.onnx")
        self.inp = self.s.get_inputs()[0].name
        self._centers = {}

    def __call__(self, im):
        """PIL image -> list of (score, [x1,y1,x2,y2], 5x2 points) in that image's pixels."""
        w, h = im.size
        scale = DET_SIZE / max(w, h)
        nw, nh = round(w * scale), round(h * scale)
        canvas = np.zeros((DET_SIZE, DET_SIZE, 3), np.float32)
        canvas[:nh, :nw] = np.asarray(im.convert("RGB").resize((nw, nh), Image.Resampling.BILINEAR), np.float32)
        blob = ((canvas - 127.5) / 128.0).transpose(2, 0, 1)[None]
        out = self.s.run(None, {self.inp: blob})
        scores, boxes, kpss = [], [], []
        for i, stride in enumerate((8, 16, 32)):
            sc, bb, kp = out[i][:, 0] if out[i].ndim == 2 else out[i][0][:, 0], out[i + 3], out[i + 6]
            bb, kp = bb.reshape(-1, 4) * stride, kp.reshape(-1, 10) * stride
            n = DET_SIZE // stride
            if (n, stride) not in self._centers:
                c = np.stack(np.mgrid[:n, :n][::-1], axis=-1).reshape(-1, 2).astype(np.float32) * stride
                self._centers[(n, stride)] = np.repeat(c, 2, axis=0)
            c = self._centers[(n, stride)]
            keep = np.where(sc >= DET_THRESH)[0]
            if not len(keep):
                continue
            c, bb, kp = c[keep], bb[keep], kp[keep]
            scores.append(sc[keep])
            boxes.append(np.stack([c[:, 0] - bb[:, 0], c[:, 1] - bb[:, 1], c[:, 0] + bb[:, 2], c[:, 1] + bb[:, 3]], 1))
            kpss.append((c[:, None, :] + kp.reshape(-1, 5, 2)))
        if not scores:
            return []
        scores, boxes, kpss = np.concatenate(scores), np.concatenate(boxes) / scale, np.concatenate(kpss) / scale
        out = []
        for i in _nms(boxes, scores, NMS_IOU):
            out.append((float(scores[i]), boxes[i].tolist(), kpss[i]))
        return out


def _nms(boxes, scores, thr):
    order, keep = scores.argsort()[::-1], []
    area = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    while len(order):
        i = order[0]
        keep.append(i)
        xx1 = np.maximum(boxes[i, 0], boxes[order[1:], 0]); yy1 = np.maximum(boxes[i, 1], boxes[order[1:], 1])
        xx2 = np.minimum(boxes[i, 2], boxes[order[1:], 2]); yy2 = np.minimum(boxes[i, 3], boxes[order[1:], 3])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        order = order[1:][inter / (area[i] + area[order[1:]] - inter + 1e-9) <= thr]
    return keep


def _similarity(src, dst=ARCFACE):
    """Least-squares similarity transform (Umeyama) mapping 5 points src -> dst. Returns a 2x3 matrix."""
    n = len(src)
    ms, md = src.mean(0), dst.mean(0)
    s, d = src - ms, dst - md
    cov = d.T @ s / n
    U, S, Vt = np.linalg.svd(cov)
    D = np.eye(2)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        D[1, 1] = -1
    R = U @ D @ Vt
    scale = np.trace(np.diag(S) @ D) / s.var(0).sum()
    t = md - scale * R @ ms
    return np.hstack([scale * R, t[:, None]])


def align(im, pts):
    """The 112x112 ArcFace crop for one face (5 landmarks in `im` pixels)."""
    M = np.vstack([_similarity(np.asarray(pts, np.float64)), [0, 0, 1]])
    inv = np.linalg.inv(M)                          # PIL wants output -> input
    return im.convert("RGB").transform((112, 112), Image.Transform.AFFINE, inv[:2].ravel().tolist(),
                                       resample=Image.Resampling.BILINEAR)


class Embedder:
    def __init__(self, path=None):
        self.s = _session(path or model_dir() / "w600k_r50.onnx")
        self.inp = self.s.get_inputs()[0].name

    def __call__(self, crops):
        if not crops:
            return np.zeros((0, 512), np.float32)
        x = np.stack([(np.asarray(c, np.float32) - 127.5) / 127.5 for c in crops]).transpose(0, 3, 1, 2)
        v = self.s.run(None, {self.inp: x.astype(np.float32)})[0]
        return v / np.linalg.norm(v, axis=1, keepdims=True)


# ---------- the vector store ----------

def load_vectors(vec_dir=None):
    p = (vec_dir or VEC_DIR) / "faces.f16.npy"
    return np.load(p) if p.exists() else np.zeros((0, 512), np.float16)


def _save_vectors(vecs, vec_dir=None):
    d = vec_dir or VEC_DIR
    pdb.makedirs(d)
    tmp = d / "faces.f16.tmp.npy"
    np.save(tmp, vecs.astype(np.float16))
    winfs.replace(tmp, d / "faces.f16.npy")


# ---------- indexing ----------

def index(db, limit=None, preview=None, vec_dir=None, progress=print, detector=None, embedder=None, step=None,
          stop=None):
    """Detect and embed faces in every unique photo with a preview that has no face_scan row yet.
    The models are only loaded when there is something to do; stop(), optional, is checked per photo."""
    preview = preview or (lambda h: cache_paths(h)[1])
    vecs = load_vectors(vec_dir)
    if db.execute("SELECT count(*) FROM face WHERE vec_row IS NOT NULL").fetchone()[0] != len(vecs):
        raise RuntimeError("faces.f16.npy and the face table disagree: run `photolib.faces reset` first")
    todo = db.execute(f"""SELECT content_hash, min(id) FROM media
                          WHERE kind IN ('image', 'video') AND prev_ok = 1 AND content_hash IS NOT NULL AND {PRESENT}
                            AND content_hash NOT IN (SELECT content_hash FROM face_scan)
                          GROUP BY content_hash ORDER BY min(taken_ms) DESC""").fetchall()[:limit]
    progress(f"faces: {len(todo)} photos to look at")
    if step:                                   # step(done, total), optional: once per photo
        step(0, len(todo))
    if not todo:
        return {"photos": 0, "faces": 0, "failed": 0}
    det, emb = detector or Detector(), embedder or Embedder()
    new, t0, n_faces, failed, looked = [], time.time(), 0, 0, 0
    for k, (h, mid) in enumerate(todo, 1):
        if stop and stop():
            break
        looked = k
        try:
            with Image.open(preview(h)) as im:
                im.load()
                im = im.convert("RGB")
            found = [f for f in det(im) if min(f[1][2] - f[1][0], f[1][3] - f[1][1]) >= MIN_FACE_PX]
            v = emb([align(im, f[2]) for f in found])
        except Exception as e:                       # unreadable preview: mark it, don't retry forever
            failed += 1
            found, v = [], np.zeros((0, 512), np.float32)
            progress(f"faces: {h[:12]}… {type(e).__name__}: {e}")
        W, H = im.size if found else (1, 1)
        with db:
            for (score, (x1, y1, x2, y2), pts), vec in zip(found, v):
                db.execute("""INSERT INTO face(media_id, x, y, w, h, landmarks, source, vec_row, score)
                              VALUES (?,?,?,?,?,?, 'ours', ?, ?)""",
                           (mid, x1 / W, y1 / H, (x2 - x1) / W, (y2 - y1) / H,
                            (np.asarray(pts, np.float32) / [W, H]).astype(np.float32).tobytes(),
                            len(vecs) + len(new), score))
                new.append(vec)
            db.execute("INSERT INTO face_scan(content_hash, faces, at) VALUES (?,?,?)", (h, len(found), int(time.time())))
        n_faces += len(found)
        if step:
            step(k, len(todo))
        if new and (k % 500 == 0 or k == len(todo)):
            vecs = np.concatenate([vecs, np.asarray(new, np.float16)])
            new = []
            _save_vectors(vecs, vec_dir)
        if k % 200 == 0 or k == len(todo):
            rate = k / max(time.time() - t0, 1e-6)
            progress(f"PROGRESS {k} {len(todo)}  faces: {n_faces}, {rate:.1f} photos/s")
    if new:
        vecs = np.concatenate([vecs, np.asarray(new, np.float16)])
        _save_vectors(vecs, vec_dir)
    return {"photos": looked, "faces": n_faces, "failed": failed}


def rotate_boxes(db, content_hash, delta):
    """A photo was turned `delta` degrees clockwise: turn its face boxes and landmarks the same way
    (normalised 0..1, so only the frame changes). The vectors stay: the aligned crop is the same face."""
    turns = (delta // 90) % 4
    if not turns:
        return 0
    rows = db.execute("""SELECT f.id, f.x, f.y, f.w, f.h, f.landmarks FROM face f JOIN media m ON m.id = f.media_id
                         WHERE m.content_hash = ? AND f.x IS NOT NULL""", (content_hash,)).fetchall()
    for r in rows:
        x, y, w, h = r["x"], r["y"], r["w"], r["h"]
        pts = np.frombuffer(r["landmarks"], np.float32).reshape(-1, 2).copy() if r["landmarks"] else None
        for _ in range(turns):                     # 90° clockwise: (x, y) -> (1 - y, x)
            x, y, w, h = 1 - (y + h), x, h, w
            if pts is not None:
                pts = np.stack([1 - pts[:, 1], pts[:, 0]], 1)
        db.execute("UPDATE face SET x = ?, y = ?, w = ?, h = ?, landmarks = ? WHERE id = ?",
                   (x, y, w, h, None if pts is None else pts.astype(np.float32).tobytes(), r["id"]))
    return len(rows)


# ---------- who is who: suggestions for unnamed faces, and groups of the rest ----------

SUGGEST = 0.50                                     # cosine to a person's nearest named faces
GROUP = 0.55                                       # cosine between two unnamed faces of the same group


def _rows_vecs(db, where, args=(), vec_dir=None, vecs=None):
    vecs = load_vectors(vec_dir) if vecs is None else vecs
    # vec_row < len: while an index runs, its newest faces are in the DB before their vectors are saved
    rows = db.execute(f"SELECT id, person_id, vec_row FROM face WHERE vec_row IS NOT NULL AND vec_row < ? AND {where}",
                      (len(vecs), *args)).fetchall()
    return rows, (vecs[[r["vec_row"] for r in rows]].astype(np.float32) if rows else np.zeros((0, 512), np.float32))


def suggest(db, vec_dir=None, k=5, thresh=SUGGEST, per_person=2000, vecs=None):
    """{face id: (person id, score)} for unnamed faces whose k nearest faces of one person are close enough.
    The score is the mean of those k best similarities, so one lookalike photo isn't enough."""
    vecs = load_vectors(vec_dir) if vecs is None else vecs
    named, nv = _rows_vecs(db, "person_id IS NOT NULL", vecs=vecs)
    free, fv = _rows_vecs(db, "person_id IS NULL AND (source IS NULL OR source <> 'rejected')", vecs=vecs)
    if not len(named) or not len(free):
        return {}
    rng = np.random.default_rng(0)
    best = np.full(len(free), -1.0, np.float32)
    who = np.full(len(free), -1, np.int64)
    # Each person's faces in one pass (a stable sort keeps them in row order, so the sample below is unchanged)
    pids = np.fromiter((r["person_id"] for r in named), np.int64, len(named))
    order = np.argsort(pids, kind="stable")
    people, starts = np.unique(pids[order], return_index=True)
    groups = []
    for idx in np.split(order, starts[1:]):
        groups.append(rng.choice(idx, per_person, replace=False) if len(idx) > per_person else idx)
    # A person's score (mean of its k best) is never above its single best similarity. So one big product against
    # everyone finds, per face, the people whose best clears the threshold, and only those get the exact score:
    # the rest can't reach `thresh`, and nothing below it is returned. (Thousands of small per-person products
    # took ~20 s on ~30k unnamed faces.)
    cols = np.concatenate(groups)
    bounds = np.cumsum([0] + [len(g) for g in groups])[:-1]
    cand = [[] for _ in groups]                       # per person: the free faces that might be theirs
    nt = np.ascontiguousarray(nv[cols].T)
    for a in range(0, len(free), 512):
        hi = np.maximum.reduceat(fv[a:a + 512] @ nt, bounds, axis=1)
        for r, p in zip(*np.nonzero(hi >= thresh - 1e-4)):   # a little slack: a float mean can round past the max
            cand[p].append(a + r)
    for p in range(len(groups)):                      # in person order with a strict >: ties go to the first, as before
        if not cand[p]:
            continue
        rows, idx = np.array(cand[p]), groups[p]
        kk = min(k, len(idx))
        sim = fv[rows] @ nv[idx].T
        top = np.sort(np.partition(sim, -kk, axis=1)[:, -kk:], axis=1).mean(1) if kk < sim.shape[1] else sim.mean(1)
        better = top > best[rows]
        best[rows[better]] = top[better]
        who[rows[better]] = people[p]
    return {free[i]["id"]: (int(who[i]), float(best[i])) for i in np.where(best >= thresh)[0]}


def groups(db, vec_dir=None, thresh=GROUP, min_size=3, exclude=(), vecs=None, knn=8):
    """Unnamed faces in groups of likely the same person (union of pairs above `thresh`), biggest first.
    Faces in `exclude` (e.g. already suggested for someone) are left out."""
    rows, v = _rows_vecs(db, "person_id IS NULL AND (source IS NULL OR source <> 'rejected')", vecs=load_vectors(vec_dir) if vecs is None else vecs)
    exclude = set(exclude)
    keep = [i for i, r in enumerate(rows) if r["id"] not in exclude]
    rows, v = [rows[i] for i in keep], v[keep]
    return [[rows[i]["id"] for i in g] for g in _cluster(v, thresh, min(knn + 1, len(rows)), min_size)] if rows else []


def _cluster(v, thresh, kk, min_size, chunk=2048):
    """Union each face with those of its kk nearest (itself included) at or above thresh; groups of row indexes,
    biggest first."""
    n = len(v)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a in range(0, n, chunk):
        sim = v[a:a + chunk] @ v.T
        nb = np.argpartition(sim, -kk, axis=1)[:, -kk:]   # only each face's k nearest: keeps big groups cheap
        for i, row in enumerate(nb):
            for j in row:
                if sim[i, j] >= thresh and a + i != j:
                    ri, rj = find(a + i), find(int(j))
                    if ri != rj:
                        parent[max(ri, rj)] = min(ri, rj)
    out = {}
    for i in range(n):
        out.setdefault(find(i), []).append(i)
    return sorted((g for g in out.values() if len(g) >= min_size), key=len, reverse=True)


def stats(db):
    q = lambda s: db.execute(s).fetchone()[0]
    return {"photos_scanned": q("SELECT count(*) FROM face_scan"), "faces": q("SELECT count(*) FROM face"),
            "named": q("SELECT count(*) FROM face WHERE person_id IS NOT NULL"),
            "by_person": dict(db.execute("""SELECT p.name, count(*) FROM face f JOIN person p ON p.id = f.person_id
                                            GROUP BY p.id ORDER BY 2 DESC""").fetchall())}


def main():
    ap = argparse.ArgumentParser(prog="photolib.faces")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ix = sub.add_parser("index")
    ix.add_argument("--limit", type=int)
    sub.add_parser("stats")
    sub.add_parser("reset", help="forget every detected face (names typed by hand are lost too)")
    a = ap.parse_args()
    db = pdb.connect()
    if a.cmd == "index":
        print(json.dumps(index(db, limit=a.limit)))
    elif a.cmd == "reset":
        with db:
            db.execute("DELETE FROM face")
            db.execute("DELETE FROM face_scan")
        winfs.unlink(VEC_DIR / "faces.f16.npy", missing_ok=True)
        print("faces: reset")
    else:
        print(json.dumps(stats(db), indent=2))


if __name__ == "__main__":
    main()
