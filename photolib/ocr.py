"""Text in photos (OCR). Local only (onnxruntime + numpy + Pillow): no opencv, no yaml.

  ./run.command photolib.ocr index [--limit N]   read every photo not done yet (resumable)
  ./run.command photolib.ocr stats
  ./run.command photolib.ocr read IMAGE...       print the text found in image files (for testing)

Models: PaddleOCR PP-OCRv5 mobile (Apache 2.0), PaddlePaddle's own ONNX exports, in models/ppocr-v5/:
  det/         text detector (DBNet), any script
  en/          English recogniser (CTC)
  devanagari/  Nepali / Hindi recogniser (CTC); also reads digits and Latin. Optional.
Each folder holds inference.onnx and inference.yml; the yml carries the recogniser's character list.

How a photo is read (see docs/ocr-plan.md, "Step 0 results"):
  1. The detector runs on the picture scaled to 960 px; its probability map is thresholded, cut into connected
     regions, and each region's box is grown back ("unclip": DBNet shrinks text while training).
  2. Every box is cropped from the full picture and read in English.
  3. With the Devanagari model installed, every box is read in Devanagari too; that result wins when it is mostly
     Devanagari, sure (>= 0.8) and surer than the English one. (Not only the boxes English is unsure of: on some
     fonts the English reader turns Devanagari into confident nonsense, e.g. "नेपाल" in Lohit -> "741" at 0.85.)
Input is the 1600 px preview (cache/prev), already upright (camera orientation and the user's rotation).

Stored per content hash: ocr_scan (one row per photo read, with or without text) and ocr_text (its text,
rowid = ocr_scan.id; FTS5 where SQLite has it, see db._migrate). Rotating a photo clears both (clear()).
"""
import argparse
import json
import math
import os
import sys
import time

import numpy as np
from PIL import Image, ImageOps

from . import db as pdb
from .media import cache_paths
from .organize import PRESENT, VISIBLE

MODEL_NAME = "ppocr-v5"
DET, EN, DEVA = "det", "en", "devanagari"
DET_LONG = 960                     # detector input: longest side, then rounded to multiples of 32
DET_MEAN, DET_STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
THRESH, BOX_THRESH, UNCLIP = 0.3, 0.6, 1.5
MIN_BOX = 3                        # detector pixels: thinner regions are noise
REC_H, REC_MIN_W, REC_MAX_W, REC_BATCH = 48, 320, 3200, 8
KEEP_CONF = 0.5                    # lines read with less confidence are dropped
DEVA_WIN = 0.8                     # Devanagari wins at this confidence, mostly Devanagari and surer than English


def model_dir():
    """models/ppocr-v5 in the library, else next to the app (db.asset_dir). Looked up each time: a background
    download may finish while the app runs."""
    return pdb.asset_dir("models", MODEL_NAME, f"{DET}/inference.onnx")


def _files(d, part):
    return d / part / "inference.onnx", d / part / "inference.yml"


def has_models(d=None):
    """The detector and the English recogniser are needed; Devanagari is optional."""
    d = d or model_dir()
    return all(p.is_file() for part in (DET, EN) for p in _files(d, part))


def _session(path):
    import onnxruntime as ort
    o = ort.SessionOptions()
    # Leave CPU headroom for the HTTP server and the browser while indexing in the background (as faces.py).
    o.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
    o.inter_op_num_threads = 1
    o.log_severity_level = 3
    return ort.InferenceSession(str(path), o, providers=["CPUExecutionProvider"])


# ---------- the character list ----------

def yml_chars(text):
    """PostProcess.character_dict from an inference.yml, without a yaml package. The list is written one item per
    line ("  - x"), plain, 'single-quoted' ('' = ') or "double-quoted" (JSON escapes)."""
    out, on = [], False
    for line in text.splitlines():
        if line.strip() == "character_dict:":
            on = True
            continue
        if not on:
            continue
        if not line.startswith("  - "):
            if line.startswith("  -"):
                raise ValueError(f"unexpected character_dict line: {line!r}")
            break
        v = line[4:]
        if len(v) >= 2 and v[0] == v[-1] == "'":
            v = v[1:-1].replace("''", "'")
        elif len(v) >= 2 and v[0] == v[-1] == '"':
            v = json.loads(v)
        out.append(v)
    if not out:
        raise ValueError("no character_dict in inference.yml")
    return out


def charset(yml_text, n_classes):
    """Index -> character for a CTC output of n_classes: blank first, the dictionary, a space last."""
    c = [""] + yml_chars(yml_text)
    if len(c) == n_classes - 1:
        c.append(" ")
    if len(c) != n_classes:
        raise ValueError(f"character list has {len(c)} entries, the model {n_classes}")
    return c


# ---------- detection ----------

def regions(mask):
    """Connected regions (8-way) of a 2-D bool mask, as lists of row runs (y, x0, x1), x1 exclusive.
    Runs per row plus union-find: fast in pure numpy/Python because text masks are mostly empty."""
    runs = []
    for y in np.nonzero(mask.any(1))[0]:
        d = np.diff(np.concatenate(([0], mask[y].astype(np.int8), [0])))
        runs.extend((int(y), int(a), int(b)) for a, b in zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]))
    parent = list(range(len(runs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    prev, cur, cy = [], [], None
    for i, (y, a, b) in enumerate(runs):
        if y != cy:
            prev = cur if cy is not None and y == cy + 1 else []
            cur, cy = [], y
        for j in prev:
            _, pa, pb = runs[j]
            if pa <= b and a <= pb:                    # overlapping or touching diagonally
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[ri] = rj
        cur.append(i)
    out = {}
    for i, r in enumerate(runs):
        out.setdefault(find(i), []).append(r)
    return list(out.values())


def boxes_from_map(prob, thresh=THRESH, box_thresh=BOX_THRESH, unclip=UNCLIP):
    """Text boxes (x0, y0, x1, y1, score) in probability-map pixels, grown back by the DBNet unclip distance
    (area * ratio / perimeter, here on the bounding box)."""
    H, W = prob.shape
    out = []
    for runs in regions(prob > thresh):
        x0 = min(r[1] for r in runs); x1 = max(r[2] for r in runs)
        y0 = min(r[0] for r in runs); y1 = max(r[0] for r in runs) + 1
        bw, bh = x1 - x0, y1 - y0
        if min(bw, bh) < MIN_BOX:
            continue
        score = float(np.mean([prob[y, a:b].mean() for y, a, b in runs]))
        if score < box_thresh:
            continue
        d = bw * bh * unclip / (2 * (bw + bh))
        out.append((max(0.0, x0 - d), max(0.0, y0 - d), min(float(W), x1 + d), min(float(H), y1 + d), score))
    return out


def reading_order(boxes):
    """Top to bottom, then left to right, rows within half a line height of each other counting as one."""
    out, rows = sorted(boxes, key=lambda b: b[1]), []
    for b in out:
        if rows and b[1] - rows[-1][0][1] < 0.5 * (rows[-1][0][3] - rows[-1][0][1]):
            rows[-1].append(b)
        else:
            rows.append([b])
    return [b for row in rows for b in sorted(row, key=lambda b: b[0])]


class Detector:
    def __init__(self, path):
        self.s = _session(path)
        self.inp = self.s.get_inputs()[0].name

    def __call__(self, im):
        """PIL RGB image -> boxes (x0, y0, x1, y1, score) in that image's pixels, in reading order."""
        W, H = im.size
        s = DET_LONG / max(W, H)
        w, h = max(32, round(W * s / 32) * 32), max(32, round(H * s / 32) * 32)
        a = np.asarray(im.resize((w, h), Image.Resampling.BILINEAR), np.float32)[:, :, ::-1] / 255.0   # BGR
        a = (a - DET_MEAN) / DET_STD
        prob = self.s.run(None, {self.inp: a.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
        fx, fy = W / w, H / h
        return reading_order([(x0 * fx, y0 * fy, x1 * fx, y1 * fy, sc)
                              for x0, y0, x1, y1, sc in boxes_from_map(prob)])


# ---------- recognition ----------

def rec_input(crop):
    """A crop as the recogniser wants it: height 48, BGR, scaled to -1..1, channels first. Tall crops (vertical
    text) are turned a quarter first."""
    w, h = crop.size
    if h > 1.5 * w:
        crop = crop.transpose(Image.Transpose.ROTATE_90)
        w, h = h, w
    nw = min(REC_MAX_W, max(16, math.ceil(REC_H * w / max(h, 1))))
    a = np.asarray(crop.convert("RGB").resize((nw, REC_H), Image.Resampling.BILINEAR), np.float32)[:, :, ::-1]
    return ((a / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)


def ctc_decode(probs, chars):
    """Greedy CTC: best class per step, repeats merged, blanks (0) dropped. -> (text, mean confidence)."""
    best, conf = probs.argmax(1), probs.max(1)
    keep = (best != 0) & np.concatenate(([True], best[1:] != best[:-1]))
    ids, cs = best[keep], conf[keep]
    return "".join(chars[i] for i in ids), (float(cs.mean()) if len(cs) else 0.0)


class Recogniser:
    def __init__(self, onnx, yml):
        self.s = _session(onnx)
        self.inp = self.s.get_inputs()[0].name
        self.chars = charset(yml.read_text(encoding="utf-8"), self.s.get_outputs()[0].shape[-1])

    def __call__(self, crops):
        """PIL crops -> [(text, confidence)], same order."""
        xs = [rec_input(c) for c in crops]
        out = [("", 0.0)] * len(xs)
        order = sorted(range(len(xs)), key=lambda i: xs[i].shape[2])     # similar widths share a batch
        for k in range(0, len(order), REC_BATCH):
            idx = order[k:k + REC_BATCH]
            x = np.zeros((len(idx), 3, REC_H, max(REC_MIN_W, max(xs[i].shape[2] for i in idx))), np.float32)
            for n, i in enumerate(idx):
                x[n, :, :, :xs[i].shape[2]] = xs[i]
            p = self.s.run(None, {self.inp: x})[0]                       # (N, T, classes), softmaxed
            for n, i in enumerate(idx):
                out[i] = ctc_decode(p[n], self.chars)
        return out


def devanagari_share(text):
    letters = text.replace(" ", "")
    return sum("ऀ" <= ch <= "ॿ" for ch in letters) / len(letters) if letters else 0.0


def choose(en, deva):
    """English result vs Devanagari result (or None, not tried) for one box -> (text, confidence, script)."""
    if deva is not None and deva[1] >= DEVA_WIN and deva[1] > en[1] and devanagari_share(deva[0]) >= 0.5:
        return deva[0], deva[1], "deva"
    return en[0], en[1], "en"


class Reader:
    """Detector + recognisers. Loads whatever is in model_dir() (Devanagari only if present)."""

    def __init__(self, d=None, detector=None, english=None, devanagari=None):
        d = d or model_dir()
        self.det = detector or Detector(_files(d, DET)[0])
        self.en = english or Recogniser(*_files(d, EN))
        if devanagari is None and all(p.is_file() for p in _files(d, DEVA)):
            devanagari = Recogniser(*_files(d, DEVA))
        self.deva = devanagari

    def __call__(self, im):
        """PIL image -> [(text, confidence, script, (x0, y0, x1, y1))] in reading order, boxes normalised 0..1."""
        im = im.convert("RGB")
        W, H = im.size
        boxes = self.det(im)
        if not boxes:
            return []
        crops = [im.crop((int(x0), int(y0), math.ceil(x1), math.ceil(y1))) for x0, y0, x1, y1, _ in boxes]
        en = self.en(crops)
        deva = self.deva(crops) if self.deva else [None] * len(crops)
        out = []
        for b, e, d in zip(boxes, en, deva):
            text, conf, script = choose(e, d)
            text = " ".join(text.split())
            if text and conf >= KEEP_CONF:
                out.append((text, conf, script, (b[0] / W, b[1] / H, b[2] / W, b[3] / H)))
        return out


def text_of(lines):
    """The searchable text of one photo: its lines, one per row."""
    return "\n".join(t for t, *_ in lines)


# ---------- the index ----------

def is_fts(db):
    """Whether ocr_text is an FTS5 table (else a plain one, searched with LIKE)."""
    r = db.execute("SELECT sql FROM sqlite_master WHERE name = 'ocr_text'").fetchone()
    return bool(r and "fts5" in (r[0] or "").lower())


def _todo(db):
    return [r[0] for r in db.execute(f"""SELECT content_hash FROM media
                                        WHERE kind = 'image' AND prev_ok = 1 AND content_hash IS NOT NULL AND {PRESENT}
                                          AND content_hash NOT IN (SELECT content_hash FROM ocr_scan)
                                        GROUP BY content_hash ORDER BY min(taken_ms) DESC""")]


def _store(db, h, text, chars):
    with db:
        db.execute("DELETE FROM ocr_text WHERE rowid IN (SELECT id FROM ocr_scan WHERE content_hash = ?)", (h,))
        db.execute("DELETE FROM ocr_scan WHERE content_hash = ?", (h,))
        sid = db.execute("INSERT INTO ocr_scan(content_hash, chars, at) VALUES (?,?,?)",
                         (h, chars, int(time.time()))).lastrowid
        if text:
            db.execute("INSERT INTO ocr_text(rowid, text) VALUES (?,?)", (sid, text))


def index(db, limit=None, preview=None, reader=None, progress=print, step=None, stop=None):
    """Read the text in every unique photo (images only) with a preview and no ocr_scan row yet, newest first.
    The models are only loaded when there is something to do. step(done, total), optional: once per photo;
    stop(), optional: checked per photo."""
    preview = preview or (lambda h: cache_paths(h)[1])
    todo = _todo(db)[:limit]
    progress(f"ocr: {len(todo)} photos to read")
    if step:
        step(0, len(todo))
    if not todo:
        return {"photos": 0, "with_text": 0, "failed": 0}
    reader = reader or Reader()
    t0, looked, with_text, failed = time.time(), 0, 0, 0
    for k, h in enumerate(todo, 1):
        if stop and stop():
            break
        looked = k
        try:
            with Image.open(preview(h)) as im:
                im.load()
                im = im.convert("RGB")
            text = text_of(reader(im))
            chars = len(text)
        except Exception as e:                       # unreadable preview: mark it, don't retry forever
            failed += 1
            text, chars = "", -1
            progress(f"ocr: {h[:12]}… {type(e).__name__}: {e}")
        _store(db, h, text, chars)
        with_text += chars > 0
        if step:
            step(k, len(todo))
        if k % 200 == 0 or k == len(todo):
            progress(f"PROGRESS {k} {len(todo)}  with text: {with_text}, {k / max(time.time() - t0, 1e-6):.1f} photos/s")
    return {"photos": looked, "with_text": with_text, "failed": failed}


def clear(db, content_hash):
    """Forget what was read in one photo (it was rotated): the next index run reads it again."""
    db.execute("DELETE FROM ocr_text WHERE rowid IN (SELECT id FROM ocr_scan WHERE content_hash = ?)", (content_hash,))
    db.execute("DELETE FROM ocr_scan WHERE content_hash = ?", (content_hash,))


def text_for(db, content_hash):
    r = db.execute("""SELECT t.text FROM ocr_scan s JOIN ocr_text t ON t.rowid = s.id
                      WHERE s.content_hash = ?""", (content_hash,)).fetchone()
    return r[0] if r else ""


def query_words(q):
    """The words of a search worth matching against photo text: split on anything that isn't a letter, digit or
    mark (as FTS5's unicode61 does), one-letter words dropped."""
    import unicodedata
    words, cur = [], []
    for ch in q or "":
        if unicodedata.category(ch)[0] in "LNM":
            cur.append(ch)
        elif cur:
            words.append("".join(cur)); cur = []
    if cur:
        words.append("".join(cur))
    return [w for w in words if len(w) > 1]


def match_expr(q):
    """FTS5 MATCH expression for a typed query: every word must be there; the last one may be unfinished
    (a prefix) once it has 3+ characters. None when nothing is worth searching."""
    words = query_words(q)
    if not words:
        return None
    parts = [f'"{w}"' for w in words]
    if len(words[-1]) >= 3 and q and not q[-1].isspace():
        parts[-1] += "*"
    return " ".join(parts)


def search(db, q, within=None, k=300):
    """Content hashes whose photo text matches q, best first (FTS5 bm25, then newest), only those in `within`
    (a set) when given. Visibility is the caller's job (server.search keeps visible files only)."""
    if within is not None and not within:
        return []
    if is_fts(db):
        expr = match_expr(q)
        if expr is None:
            return []
        rows = db.execute("""SELECT s.content_hash FROM ocr_text t JOIN ocr_scan s ON s.id = t.rowid
                             LEFT JOIN (SELECT content_hash, max(taken_ms) AS taken FROM media GROUP BY content_hash) m
                               ON m.content_hash = s.content_hash
                             WHERE ocr_text MATCH ? ORDER BY bm25(ocr_text), m.taken DESC""", (expr,))
    else:
        words = query_words(q)
        if not words:
            return []
        rows = db.execute(f"""SELECT s.content_hash FROM ocr_text t JOIN ocr_scan s ON s.id = t.rowid
                              LEFT JOIN (SELECT content_hash, max(taken_ms) AS taken FROM media GROUP BY content_hash) m
                                ON m.content_hash = s.content_hash
                              WHERE {" AND ".join(["t.text LIKE ?"] * len(words))} ORDER BY m.taken DESC""",
                          [f"%{w}%" for w in words])
    out = []
    if within is None:          # hidden and Personal text never crowds out the visible hits
        within = {h for (h,) in db.execute(f"SELECT DISTINCT content_hash FROM media WHERE {VISIBLE}")}
    for (h,) in rows:
        if h in within:
            out.append(h)
            if len(out) >= k:
                break
    return out


def stats(db):
    r = db.execute("SELECT count(*), total(chars > 0), total(chars < 0) FROM ocr_scan").fetchone()
    return {"read": r[0], "with_text": int(r[1]), "failed": int(r[2]), "to_read": len(_todo(db)),
            "fts": is_fts(db), "models": has_models()}


# ---------- command line ----------

def main(argv=None):
    ap = argparse.ArgumentParser(prog="photolib.ocr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rd = sub.add_parser("read", help="print the text found in image files")
    rd.add_argument("images", nargs="+")
    rd.add_argument("--json", action="store_true", help="one JSON line per image, with confidences and boxes")
    ix = sub.add_parser("index", help="read every photo in the library not done yet")
    ix.add_argument("--limit", type=int)
    sub.add_parser("stats")
    a = ap.parse_args(argv)
    if a.cmd == "stats":
        print(json.dumps(stats(pdb.connect())))
        return
    if not has_models():
        sys.exit(f"no OCR models in {model_dir()}")
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    if a.cmd == "index":
        print(json.dumps(index(pdb.connect(), limit=a.limit)))
        return
    reader = Reader()
    for p in a.images:
        with Image.open(p) as im:
            im.draft("RGB", (1600, 1600))
            im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((1600, 1600), Image.Resampling.LANCZOS)          # what cache/prev holds
        lines = reader(im)
        if a.json:
            print(json.dumps({"file": p, "lines": [{"text": t, "conf": round(c, 3), "script": s,
                                                    "box": [round(v, 4) for v in b]} for t, c, s, b in lines]},
                             ensure_ascii=False))
        else:
            print(f"== {p}")
            print(text_of(lines))


if __name__ == "__main__":
    main()
