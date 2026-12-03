"""Local CLIP: text search, scores for flagged files, and tag suggestions per event.

Everything runs on this Mac with onnxruntime, from the 320px thumbnails in cache/thumb. Nothing leaves the Mac.

  ./run.command photolib.clip index [--model NAME] [--limit N]   embed every thumbnail (resumable)
  ./run.command photolib.clip search "a cat on a sofa" [--model NAME] [-k 20]
  ./run.command photolib.clip models                              which models and indexes exist

Models live in ROOT/models/<name>/, else next to the app in <app's folder>/models/<name>/ (db.asset_dir; Hugging
Face layout: onnx/vision_model.onnx, onnx/text_model.onnx, tokenizer.json, preprocessor_config.json). Vectors live in ROOT/vectors/<name>/clip.f16.npy (N x D, L2-normalised)
next to clip.ids.npy (the content_hash of each row).
"""
import argparse

import json
import os
import re
import sys
import threading
import time
import unicodedata
from pathlib import Path

import numpy as np
from PIL import Image

from . import winfs
from . import db as pdb
from .media import cache_paths

MODELS_DIR = pdb.ROOT / "models"
VECTORS_DIR = pdb.ROOT / "vectors"
# Known models, best first: the first one with an index is the default for search.
KNOWN = ("mobileclip-s2", "clip-vit-b32")
CONTEXT = 77
SOT, EOT, PAD = 49406, 49407, 0


# ---------- tokenizer: CLIP byte-level BPE, pure Python ----------

def _bytes_to_unicode():
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, map(chr, cs)))


# tokenizer.json's split pattern, with \p{L} / \p{N} written for Python's re (text is lowercased first).
_SPLIT = re.compile(r"<\|startoftext\|>|<\|endoftext\|>|'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|\d|(?:[^\s\w]|_)+")


class Tokenizer:
    def __init__(self, tokenizer_json: Path):
        m = json.loads(Path(tokenizer_json).read_text(encoding="utf-8"))["model"]
        self.vocab = m["vocab"]
        merges = [tuple(x.split(" ")) if isinstance(x, str) else tuple(x) for x in m["merges"]]
        self.ranks = {pair: i for i, pair in enumerate(merges)}
        self.byte_enc = _bytes_to_unicode()
        self._cache = {}

    def _bpe(self, token):
        if token in self._cache:
            return self._cache[token]
        word = list(token[:-1]) + [token[-1] + "</w>"]
        while len(word) > 1:
            pairs = [(self.ranks.get((a, b), 1 << 30), i) for i, (a, b) in enumerate(zip(word, word[1:]))]
            rank, at = min(pairs)
            if rank == 1 << 30:
                break
            a, b = word[at], word[at + 1]
            out, i = [], 0
            while i < len(word):
                if i < len(word) - 1 and word[i] == a and word[i + 1] == b:
                    out.append(a + b)
                    i += 2
                else:
                    out.append(word[i])
                    i += 1
            word = out
        self._cache[token] = word
        return word

    def encode(self, text):
        text = unicodedata.normalize("NFC", text)
        text = re.sub(r"\s+", " ", text).strip().lower()
        ids = []
        for piece in _SPLIT.findall(text):
            if piece == "<|startoftext|>":
                ids.append(SOT)
                continue
            if piece == "<|endoftext|>":
                ids.append(EOT)
                continue
            mapped = "".join(self.byte_enc[b] for b in piece.encode("utf-8"))
            ids.extend(self.vocab[t] for t in self._bpe(mapped) if t in self.vocab)
        return ids

    def __call__(self, texts):
        """Batch of strings -> int64 array (n, 77): SOT, tokens, EOT, then padding (0)."""
        out = np.full((len(texts), CONTEXT), PAD, np.int64)
        for row, t in enumerate(texts):
            ids = [SOT] + self.encode(t)[:CONTEXT - 2] + [EOT]
            out[row, :len(ids)] = ids
        return out


# ---------- model ----------

class Model:
    """One CLIP model on disk. Encoders load lazily, so the server can search without
    paying for the vision encoder, and indexing without the text encoder."""

    def __init__(self, name, models_dir=None):
        self.name = name
        self.dir = model_dir(name, models_dir)
        if not (self.dir / "onnx" / "vision_model.onnx").is_file():
            raise FileNotFoundError(f"CLIP model not found: {self.dir}")
        pp = json.loads((self.dir / "preprocessor_config.json").read_text())
        size = pp.get("size", {})
        self.short = size.get("shortest_edge") or size.get("height") or 224
        crop = pp.get("crop_size", {})
        self.crop = crop.get("height", self.short) if isinstance(crop, dict) else crop
        self.resample = pp.get("resample", 3)
        self.rescale = pp.get("rescale_factor", 1 / 255) if pp.get("do_rescale", True) else 1.0
        self.mean = np.array(pp["image_mean"], np.float32)[:, None, None] if pp.get("do_normalize") else None
        self.std = np.array(pp["image_std"], np.float32)[:, None, None] if pp.get("do_normalize") else None
        self._vision = self._text = self._tok = None
        self._lock = threading.Lock()

    def _session(self, which):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        # Leave CPU headroom for the HTTP server and the browser while indexing in the background.
        opts.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
        opts.inter_op_num_threads = 1
        return ort.InferenceSession(str(self.dir / "onnx" / f"{which}_model.onnx"), opts,
                                    providers=["CPUExecutionProvider"])

    @property
    def vision(self):
        with self._lock:
            if self._vision is None:
                self._vision = self._session("vision")
            return self._vision

    @property
    def text(self):
        with self._lock:
            if self._text is None:
                self._text = self._session("text")
                self._tok = Tokenizer(self.dir / "tokenizer.json")
            return self._text

    def pixels(self, im):
        """PIL image -> (3, crop, crop) float32, as the model's preprocessor_config says."""
        im = im.convert("RGB")
        w, h = im.size
        s = self.short / min(w, h)
        im = im.resize((max(self.crop, round(w * s)), max(self.crop, round(h * s))), self.resample)
        w, h = im.size
        left, top = (w - self.crop) // 2, (h - self.crop) // 2
        im = im.crop((left, top, left + self.crop, top + self.crop))
        a = np.asarray(im, np.float32).transpose(2, 0, 1) * self.rescale
        if self.mean is not None:
            a = (a - self.mean) / self.std
        return a

    @staticmethod
    def _norm(v):
        v = np.asarray(v, np.float32)
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)

    def embed_images(self, images):
        sess = self.vision
        batch = np.stack([self.pixels(im) for im in images])
        out = sess.run(None, {sess.get_inputs()[0].name: batch})
        return self._norm(_pick(sess, out, "image_embeds"))

    def embed_texts(self, texts):
        sess = self.text
        ids = self._tok(list(texts))
        feeds = {}
        for inp in sess.get_inputs():
            if inp.name == "attention_mask":
                feeds[inp.name] = (ids != PAD).astype(np.int64)
            else:
                feeds[inp.name] = ids
        out = sess.run(None, feeds)
        return self._norm(_pick(sess, out, "text_embeds"))


def _pick(sess, out, want):
    names = [o.name for o in sess.get_outputs()]
    return out[names.index(want)] if want in names else out[0]


# ---------- index ----------

def _paths(name, vectors_dir=None):
    d = Path(vectors_dir or VECTORS_DIR) / name
    return d, d / "clip.f16.npy", d / "clip.ids.npy"


def load_index(name, vectors_dir=None):
    """(ids: list[str], vecs: float16 (N, D)) or ([], None) when there is no index yet."""
    _, vf, idf = _paths(name, vectors_dir)
    if not (vf.is_file() and idf.is_file()):
        return [], None
    vecs = np.load(vf)
    ids = np.load(idf).tolist()
    if len(ids) != len(vecs):
        raise ValueError(f"{name}: index files disagree ({len(ids)} ids, {len(vecs)} vectors)")
    return ids, vecs


def _save_index(name, ids, vecs, vectors_dir=None):
    d, vf, idf = _paths(name, vectors_dir)
    pdb.makedirs(d)
    for path, arr in ((vf, np.asarray(vecs, np.float16)), (idf, np.asarray(ids, dtype="<U64"))):
        tmp = path.with_name(path.name + ".tmp.npy")
        np.save(tmp, arr)
        winfs.replace(tmp, path)


def index(db, name, models_dir=None, vectors_dir=None, limit=None, batch=32, thumb=None, progress=print, step=None,
          stop=None):
    """Embed every unique content_hash that has a thumbnail and is not indexed yet. Resumable:
    saves every ~2,000 files, and a re-run only does what is missing. Returns (added, failed).
    The model is only loaded when there is something to do; stop(), optional, is checked per batch."""
    thumb = thumb or (lambda h: cache_paths(h)[0])
    ids, vecs = load_index(name, vectors_dir)
    have = set(ids)
    todo = [r[0] for r in db.execute(
        "SELECT DISTINCT content_hash FROM media WHERE content_hash IS NOT NULL AND thumb_ok = 1 ORDER BY content_hash")
        if r[0] not in have][:limit]
    progress(f"clip index [{name}]: {len(have)} done, {len(todo)} to do")
    if step:                                   # step(done, total), optional: once per batch
        step(0, len(todo))
    if not todo:
        return 0, 0
    model = Model(name, models_dir)
    new_ids, new_vecs, failed, t0, last_save = [], [], 0, time.time(), 0

    def flush():
        nonlocal ids, vecs, new_ids, new_vecs
        if not new_ids:
            return
        add = np.concatenate(new_vecs).astype(np.float16)
        vecs = add if vecs is None else np.concatenate([vecs, add])
        ids = ids + new_ids
        _save_index(name, ids, vecs, vectors_dir)
        new_ids, new_vecs = [], []

    done = 0
    for k in range(0, len(todo), batch):
        if stop and stop():
            break
        hs, ims = [], []
        for h in todo[k:k + batch]:
            try:
                with Image.open(thumb(h)) as im:
                    im.load()
                    ims.append(im.copy())
                hs.append(h)
            except Exception:
                failed += 1
        if ims:
            new_vecs.append(model.embed_images(ims))
            new_ids.extend(hs)
        done = k + batch
        if step:
            step(min(done, len(todo)), len(todo))
        if done - last_save >= 2000 or done >= len(todo):
            flush()
            last_save = done
            rate = min(done, len(todo)) / max(time.time() - t0, 1e-6)
            progress(f"clip index [{name}]: {min(done, len(todo))}/{len(todo)} ({rate:.0f}/s)")
    flush()
    return min(done, len(todo)) - failed, failed


# ---------- search and scores ----------

class Index:
    """An index in memory, plus its model's text encoder. Cosine similarity = dot product."""

    def __init__(self, name, models_dir=None, vectors_dir=None):
        self.name = name
        self.model = Model(name, models_dir)
        ids, vecs = load_index(name, vectors_dir)
        if vecs is None:
            raise FileNotFoundError(f"no CLIP index for {name}; run: photolib.clip index --model {name}")
        self.ids = ids
        self.pos = {h: i for i, h in enumerate(ids)}
        self.vecs = vecs.astype(np.float32)
        self._text_cache = {}

    def text_vec(self, text):
        if text not in self._text_cache:
            self._text_cache[text] = self.model.embed_texts([text])[0]
        return self._text_cache[text]

    def search(self, text, k=500, within=None):
        """[(content_hash, score)] best first. `within`: optional set of hashes to rank."""
        q = self.text_vec(text)
        if within is not None:
            rows = [self.pos[h] for h in within if h in self.pos]
            if not rows:
                return []
            sims = self.vecs[rows] @ q
            order = np.argsort(-sims)[:k]
            return [(self.ids[rows[i]], float(sims[i])) for i in order]
        sims = self.vecs @ q
        k = min(k, len(sims))
        top = np.argpartition(-sims, k - 1)[:k] if k < len(sims) else np.arange(len(sims))
        top = top[np.argsort(-sims[top])]
        return [(self.ids[i], float(sims[i])) for i in top]

    def classes(self, prompts):
        """{label: unit vector}: the mean of each label's prompt embeddings."""
        key = json.dumps(prompts, sort_keys=True)
        if key not in self._text_cache:
            out = {}
            for label, ps in prompts.items():
                v = self.model.embed_texts(ps).mean(0)
                out[label] = v / np.linalg.norm(v)
            self._text_cache[key] = out
        return self._text_cache[key]

    def classify(self, hashes, prompts, scale=100.0):
        """{content_hash: (best label, probability, {label: probability})} by zero-shot softmax."""
        cls = self.classes(prompts)
        labels = list(cls)
        M = np.stack([cls[l] for l in labels])
        out = {}
        for h in hashes:
            i = self.pos.get(h)
            if i is None:
                continue
            logits = scale * (M @ self.vecs[i])
            p = np.exp(logits - logits.max())
            p /= p.sum()
            j = int(p.argmax())
            out[h] = (labels[j], float(p[j]), {l: float(x) for l, x in zip(labels, p)})
        return out

    def tags(self, hashes, vocab, n=3, margin=0.01):
        """Up to n words from vocab that fit this set of photos best (mean image vector vs each word)."""
        rows = [self.pos[h] for h in hashes if h in self.pos]
        if not rows:
            return []
        mean = self.vecs[rows].mean(0)
        mean /= np.linalg.norm(mean)
        words = self.classes({w: [f"a photo of {w}."] for w in vocab})
        sims = sorted(((float(v @ mean), w) for w, v in words.items()), reverse=True)
        # Only words clearly above the typical word, so a vague event gets no tags rather than noise.
        base = float(np.median([s for s, _ in sims]))
        return [w for s, w in sims[:n] if s - base >= margin]


# What a flagged file in "Needs a look" probably is. Several prompts per label, averaged.
FLAG_PROMPTS = {
    "meme": ["a meme.", "an internet meme with text on a picture.", "a funny forwarded image with a caption.",
             "a motivational quote image.", "a greeting card image with text."],
    "document": ["a photo of a document.", "a scanned paper document.", "a receipt.", "a page of printed text.",
                 "an id card.", "a handwritten note."],
    "screenshot": ["a screenshot of a phone screen.", "a screenshot of a chat conversation.",
                   "a screenshot of an app.", "a screenshot of a web page."],
    "photo": ["a photo of people.", "a selfie.", "a photo taken with a camera.", "a photo of a place.",
              "a group photo of friends.", "a photo of food."],
}

# Words offered as event name ideas. Kept short and concrete.
TAGS = ("a wedding", "a birthday party", "a festival", "a temple", "a puja", "mountains", "snow", "a beach", "a river",
        "a lake", "a waterfall", "a forest", "a garden", "a city street", "a market", "a restaurant", "food",
        "a classroom", "a college campus", "a graduation", "an office", "a concert", "a stadium", "a cricket match",
        "a football match", "a road trip", "a train", "an airport", "an aeroplane", "a boat", "a hotel room",
        "a home", "a family gathering", "friends", "a baby", "children", "a dog", "a cat", "flowers", "a sunset",
        "night lights", "a monument", "a museum", "a zoo", "a park", "a hike", "a farm", "a village", "rain",
        "a car", "a bike", "a dance", "a stage performance", "a selfie")


_loaded = {}
_load_lock = threading.Lock()


def _cached(name, models_dir, vectors_dir):
    """One Index per model, reloaded when its files change (e.g. an index run still adding vectors)."""
    _, vf, idf = _paths(name, vectors_dir)
    stamp = (vf.stat().st_mtime_ns, idf.stat().st_mtime_ns)
    key = (name, models_dir, vectors_dir)
    with _load_lock:
        got = _loaded.get(key)
        if got is None or got[0] != stamp:
            old = got[1] if got else None
            ix = Index(name, models_dir, vectors_dir)
            if old is not None:                   # keep the loaded encoder and cached prompt vectors
                ix.model, ix._text_cache = old.model, old._text_cache
            _loaded[key] = got = (stamp, ix)
        return got[1]


_runtime_error = None
_runtime_checked = False


def runtime_error():
    """Why onnxruntime can't be used here (str), or None if it imports. Checked once; the reason is printed once,
    so a missing library (e.g. the VC++ runtime on Windows) doesn't put a traceback in every request."""
    global _runtime_error, _runtime_checked
    if not _runtime_checked:
        _runtime_checked = True
        try:
            import onnxruntime  # noqa: F401
        except Exception as e:
            _runtime_error = f"{type(e).__name__}: {e}"
            hint = ""
            if sys.platform == "win32" and "DLL load failed" in str(e):
                hint = (" Install the Microsoft Visual C++ Redistributable (x64): "
                        "https://aka.ms/vs/17/release/vc_redist.x64.exe, then restart photolib.")
            print(f"photolib: AI search and CLIP Stories are off: onnxruntime doesn't load ({_runtime_error}).{hint}",
                  file=sys.stderr, flush=True)
    return _runtime_error


def model_dir(name, models_dir=None):
    """The folder of model `name`: under models_dir when given (tests), else in the library or next to the app
    (db.asset_dir)."""
    if models_dir:
        return Path(models_dir) / name
    return pdb.asset_dir("models", name, "onnx/vision_model.onnx")


def has_model_files(name, models_dir=None):
    return (model_dir(name, models_dir) / "onnx" / "vision_model.onnx").is_file()


def available(models_dir=None, vectors_dir=None):
    """Names of models that have both the model files and an index, best first. None of them if onnxruntime
    can't be loaded (runtime_error())."""
    if runtime_error():
        return []
    out = []
    for name in KNOWN:
        md = model_dir(name, models_dir)
        _, vf, idf = _paths(name, vectors_dir)
        if (md / "onnx" / "text_model.onnx").is_file() and vf.is_file() and idf.is_file():
            out.append(name)
    return out


def get(name=None, models_dir=None, vectors_dir=None):
    """The Index for `name` (or the best available), loaded once per process. None if there is none."""
    names = available(models_dir, vectors_dir)
    if name is None:
        name = names[0] if names else None
    if name not in names:
        return None
    return _cached(name, str(models_dir) if models_dir else None, str(vectors_dir) if vectors_dir else None)


def main():
    ap = argparse.ArgumentParser(prog="photolib.clip")
    ap.add_argument("step", choices=["index", "search", "models"])
    ap.add_argument("query", nargs="?")
    ap.add_argument("--model", default=None)
    ap.add_argument("--limit", type=int)
    ap.add_argument("-k", type=int, default=20)
    a = ap.parse_args()
    if a.step == "models":
        for name in KNOWN:
            has_model = has_model_files(name)
            ids, _ = load_index(name)
            print(f"{name:16} model: {'yes' if has_model else 'no':3}  indexed: {len(ids)}")
        return
    db = pdb.connect()
    if a.step == "index":
        names = [a.model] if a.model else [n for n in KNOWN if has_model_files(n)]
        for name in names:
            added, failed = index(db, name, limit=a.limit)
            print(f"clip index [{name}]: added {added}, failed {failed}")
    elif a.step == "search":
        if not a.query:
            sys.exit("search needs a query")
        ix = get(a.model)
        if ix is None:
            sys.exit("no CLIP index yet: run photolib.clip index")
        for h, s in ix.search(a.query, a.k):
            rel = db.execute("SELECT min(rel_path) FROM media WHERE content_hash = ?", (h,)).fetchone()[0]
            print(f"{s:.3f}  {rel}")


if __name__ == "__main__":
    main()
