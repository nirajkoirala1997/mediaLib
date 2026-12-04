"""First-time setup on a new computer or a new library (run by app/setup.command, after Python and the packages).

  ./run.command photolib.install [--init] [--config FILE] [--interactive]
                                 [--lib NAME] [--sources A,B] [--handmade C,D] [--all-dumps] [--no-auto]
                                 [--clip mobileclip-s2|clip-vit-b32|both|none] [--no-faces] [--no-ocr] [--no-geo]
                                 [--scan] [--no-organise] [--bundle ZIP] [--background] [--jobs N]
  ./run.command photolib.install --download-only [...]      only the downloads (what --background runs)
  ./run.command photolib.install --pack-bundle OUT.zip      models/ + geo/ into one zip (e.g. kept on the SSD)

Settings come from, strongest first: the flags, --config FILE, <data folder>/setup.json (`--init` writes one from
app/setup.example.json), then upload-first defaults. Nothing is asked unless --interactive.

  1. config.json   which folder is the library (made, with Inbox/, if missing), which folders inside it are unsorted
                   dumps (organised by the app) and which are your own (never touched); whether new photos are
                   organised automatically. An existing config.json is always kept.
  2. downloads     the CLIP search model, the face models, the text-reading (OCR) models and the GeoNames place names, into the data folder, in
                   parallel. Pinned versions, checked by sha256 (GeoNames changes daily: size + zip check instead).
                   Resumable (.part files): run setup again after a broken connection. A bundle zip (--pack-bundle)
                   is used first, so verified files are never downloaded. --background: in a detached process,
                   logging to setup-downloads.log, so the app can start right away.
  3. first build   only with "scan": true / --scan, and only when the library has files: scan (thumbnails, dates,
                   Live Photos), organise the dumps (photolib.auto), search, faces and text index.

Layout (README "Setup"):  <folder>/<library>/   and   <folder>/photolib/app/  (this repository).
Uses only the standard library (and photolib.config), so it runs before anything else works.
"""
import argparse
import atexit
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from . import winfs
from . import config, opener

APP = Path(__file__).resolve().parents[1]
ROOT = Path(os.environ["PHOTOLIB_DATA"]).resolve() if os.environ.get("PHOTOLIB_DATA") else APP.parent
VOLUME = ROOT.parent
UA = "photolib-setup"

HF = "https://huggingface.co/{repo}/resolve/{rev}/{path}"
# name -> (Hugging Face repo, pinned revision, licence, {file: (sha256, bytes)})
CLIP = {
    "mobileclip-s2": ("Xenova/mobileclip_s2", "0c311c620b36a2270b851db7bef9135f3eaae5d7",
                      "Apple sample code licence (see models/mobileclip-s2/LICENSE)", {
        "onnx/vision_model.onnx": ("d28b92d7a3a6ba99bd000cce5c91678c0e279dc934c887a3785908a811872a6c", 143020962),
        "onnx/text_model.onnx": ("ff82e945c6c652c51df687e10f102a8e43c87d37c9108ff692468be3732f3710", 253894023),
        "config.json": ("9653c701b559b191c969929f640615ea386afb9d16deb08ba1520078bf4be23a", 240),
        "preprocessor_config.json": ("b031f09fbd69e22a605b6cc7433993249ee893b7fc1b79321f669cd015493dd4", 382),
        "tokenizer.json": ("72ed5c96db5729294468543e4bc75fce14ca63f58e37300290189ba1c1e52b85", 2224081),
        "tokenizer_config.json": ("a7d9d24f248071b792e4a3b56ab0539c2f40eec8da56d6fd91fb3a50058acebd", 763),
        "LICENSE": ("18e4e6b95d7272051fabdad125ba0467549c181ef20b7fa0eafbac3825471483", None),
    }),
    "clip-vit-b32": ("Xenova/clip-vit-base-patch32", "6b7c523703ae26e39be4b03774966f8571c7f523", "MIT (OpenAI CLIP)", {
        "onnx/vision_model.onnx": ("fd6e1402a588279d1723c7534d4bcba5bc0b14b47dfab0e46f8c47b8270d7d40", 351685709),
        "onnx/text_model.onnx": ("3f6571f5bad13a97c469c1622e1cfc4d9aef78b79fdbfcff804ca357bfada8cc", 254058553),
        "config.json": ("493ef57ff783e42d1530c91b53469b7fdf8db8a9c1408e86998fcb7899a4f495", 4524),
        "preprocessor_config.json": ("6f638fb9401a6d6296feff533ee7efe657b787c49f954f82f5906b36ef2a1b1f", 520),
        "tokenizer.json": ("f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd", 2224119),
        "vocab.json": ("5047b556ce86ccaf6aa22b3ffccfc52d391ea4accdab9c2f2407da5b742d4363", 862328),
        "merges.txt": ("9fd691f7c8039210e0fced15865466c65820d09b63988b0174bfe25de299051a", 524619),
    }),
}
FACES_ZIP = ("https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip", 288621354)
FACES = {   # the files photolib uses from buffalo_l.zip
    "det_10g.onnx": ("5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91", 16923827),
    "w600k_r50.onnx": ("4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43", 174383860),
    # face_quality.py, for picking the best photo: 68 points in 3D (head angle, smile), 106 in 2D (eyes open).
    # A library set up before these lacks them, so setup fetches the zip once more; faces work meanwhile.
    "1k3d68.onnx": ("df5c06b8a0c12e422b2ed8947b8869faa4105387f199c477af038aa01f9a45cc", 143607619),
    "2d106det.onnx": ("f001b856447c413801ef5c42091ed0cd516fcd21f2d6b79635b1e733a7109dbf", 5030888),
}
FACES_LICENCE = "InsightFace buffalo_l: non-commercial research use only (personal libraries are fine)"
# Text in photos (ocr.py): PaddleOCR PP-OCRv5 mobile, PaddlePaddle's own ONNX exports, into models/ppocr-v5/<part>/.
# part -> (Hugging Face repo, pinned revision, {file: (sha256, bytes)}). inference.yml holds the character list.
OCR_DIR = "ppocr-v5"
OCR = {
    "det": ("PaddlePaddle/PP-OCRv5_mobile_det_onnx", "e6f4fa85f00e168c862bc462aebca69eef9b3d3d", {
        "inference.onnx": ("a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d", 4826518),
        "inference.yml": ("98069072e1b6b37d727fd9d9f11725faa46d6ea0de012f2ed26caea011c37699", 903),
    }),
    "en": ("PaddlePaddle/en_PP-OCRv5_mobile_rec_onnx", "3fafbc3b5dcf93dd72add9f48368be8a3a2cd33b", {
        "inference.onnx": ("b5f833dfc5d0eb71da397b4efa06ebeee9b431b690a47d6af40d77d8eabc557f", 7848423),
        "inference.yml": ("27e91d0582f40168aa218303c76e184bc78fa7a5d105aad0cfbad8458b441067", 3964),
    }),
    "devanagari": ("PaddlePaddle/devanagari_PP-OCRv5_mobile_rec_onnx", "251aec19e36739540d35e2cc943f6aa7503b98e5", {
        "inference.onnx": ("cb789212ce96c69d3e74728ae4309d179281d68cb3945d0616b67cafab41c986", 7912311),
        "inference.yml": ("9bd172dd26440c8ce94d1cde5d5baea6aefdc7cf3c5c8492e0beedef656d4e54", 5027),
    }),
}
OCR_LICENCE = "PaddleOCR PP-OCRv5, Apache 2.0"
GEO = {"cities1000.zip": 9_000_000, "admin1CodesASCII.txt": 100_000, "countryInfo.txt": 20_000}   # minimum sizes
GEO_URL = "https://download.geonames.org/export/dump/{name}"
GEO_LICENCE = "GeoNames, CC BY 4.0"

SKIP_TOP = {"organised"}   # made by the app: neither a dump nor yours
CONFIG_KEYS = ("lib_dir", "sources", "handmade", "inbox_dir", "auto_organise")
# setup.json = config.json's keys + how to set up. Same values as app/setup.example.json (upload-first).
SETUP_DEFAULTS = {"lib_dir": "Photos", "sources": [], "handmade": [], "inbox_dir": "Inbox", "auto_organise": True,
                  "clip": "mobileclip-s2", "faces": True, "ocr": True, "geo": True, "bundle": None,
                  "background_downloads": False, "scan": False}
JOBS = 4                   # downloads at once
LOG_NAME, PID_NAME, BUNDLE_NAME = "setup-downloads.log", "setup-downloads.pid", "bundle.zip"


class SetupError(SystemExit):
    pass


# ---------- asking ----------

def ask(q, default=True, yes=False):
    if yes:
        return default
    hint = "[Y/n]" if default else "[y/N]"
    while True:
        try:
            a = input(f"{q} {hint} ").strip().lower()
        except EOFError:
            return default
        if not a:
            return default
        if a in ("y", "yes", "n", "no"):
            return a.startswith("y")


def choose(q, options, default, yes=False):
    if yes:
        return default
    while True:
        try:
            a = input(f"{q} ({'/'.join(options)}) [{default}] ").strip().lower()
        except EOFError:
            return default
        if not a:
            return default
        if a in options:
            return a


# ---------- settings: flags > --config > setup.json > defaults ----------

def _parser():
    ap = argparse.ArgumentParser(prog="photolib.install", description="First-time setup (see the module docstring).")
    ap.add_argument("--interactive", action="store_true", help="ask instead of using setup.json / the defaults")
    ap.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)   # old name for the default (no questions)
    ap.add_argument("--init", action="store_true", help="write setup.json from app/setup.example.json and stop")
    ap.add_argument("--config", help="a setup.json to use (default: setup.json in the data folder, if there)")
    ap.add_argument("--lib", help="the library folder's name (next to the photolib/ folder; made if missing)")
    ap.add_argument("--sources", help="comma-separated dump folders inside the library")
    ap.add_argument("--handmade", help="comma-separated folders of your own")
    ap.add_argument("--all-dumps", action="store_true", help="unnamed folders count as dumps (default: yours)")
    ap.add_argument("--no-auto", action="store_true", help="new photos wait for review instead of being organised")
    ap.add_argument("--clip", choices=[*CLIP, "both", "none"])
    ap.add_argument("--no-faces", action="store_true")
    ap.add_argument("--no-ocr", action="store_true", help="no text-in-photos models")
    ap.add_argument("--no-geo", action="store_true")
    ap.add_argument("--scan", action="store_true", help="scan and organise the library now (when it has files)")
    ap.add_argument("--no-organise", action="store_true", help="stop after config and downloads")
    ap.add_argument("--bundle", help="a zip made by --pack-bundle: models/ + geo/ from it, no downloads")
    ap.add_argument("--pack-bundle", metavar="OUT", help="pack models/ + geo/ into OUT.zip and stop")
    ap.add_argument("--background", action="store_true", help=f"download in a detached process (log: {LOG_NAME})")
    ap.add_argument("--download-only", action="store_true", help="only the downloads (what --background runs)")
    ap.add_argument("--jobs", type=int, default=None, help=f"downloads at once (default {JOBS})")
    return ap


def _split(v):
    return None if v is None else [x.strip() for x in v.split(",") if x.strip()]


def read_setup(path):
    """A setup.json -> dict of its keys (validated). Keys starting with "_" are comments."""
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise SetupError(f"setup: can't read {path} ({e})")
    except ValueError as e:
        raise SetupError(f"setup: {path} is not valid JSON ({e})")
    if not isinstance(raw, dict):
        raise SetupError(f"setup: {path} must hold a JSON object")
    raw = {k: v for k, v in raw.items() if not k.startswith("_")}
    unknown = set(raw) - set(SETUP_DEFAULTS)
    if unknown:
        raise SetupError(f"setup: unknown key(s) {', '.join(sorted(unknown))} in {path} "
                         f"(known: {', '.join(SETUP_DEFAULTS)})")
    try:
        config.read_dict({k: raw[k] for k in CONFIG_KEYS if k in raw}, str(path))
    except config.ConfigError as e:
        raise SetupError(f"setup: {e}")
    if "clip" in raw and raw["clip"] not in (*CLIP, "both", "none"):
        raise SetupError(f"setup: clip in {path} must be one of {', '.join([*CLIP, 'both', 'none'])}")
    for k in ("faces", "ocr", "geo", "background_downloads", "scan"):
        if k in raw and not isinstance(raw[k], bool):
            raise SetupError(f"setup: {k} in {path} must be true or false")
    if raw.get("bundle") is not None and (not isinstance(raw["bundle"], str) or not raw["bundle"].strip()):
        raise SetupError(f"setup: bundle in {path} must be a path or null")
    return raw


def load_settings(argv=None):
    """Flags + setup file -> one namespace (see the module docstring for the order)."""
    a = _parser().parse_args(argv)
    if a.jobs is not None and a.jobs < 1:
        raise SetupError("setup: --jobs must be 1 or more")
    file = Path(a.config) if a.config else (ROOT / "setup.json" if (ROOT / "setup.json").is_file() else None)
    if a.config and not file.is_file():
        raise SetupError(f"setup: no file {file}")
    raw = read_setup(file) if file else {}
    f = {**SETUP_DEFAULTS, **raw}
    bundle = a.bundle or f["bundle"]
    if bundle and not a.bundle and not Path(bundle).is_absolute():
        bundle = ROOT / bundle                                    # setup.json: relative to the data folder
    return SimpleNamespace(
        interactive=a.interactive and not a.download_only,
        file=file, explicit_config=bool(a.config),
        file_config={k: raw[k] for k in CONFIG_KEYS if k in raw},
        lib=a.lib or raw.get("lib_dir"),
        sources=_split(a.sources) if a.sources is not None else raw.get("sources"),
        handmade=_split(a.handmade) if a.handmade is not None else raw.get("handmade"),
        inbox=f["inbox_dir"],
        all_dumps=a.all_dumps,
        auto_organise=False if a.no_auto else raw.get("auto_organise"),     # None: ask / default true
        clip=a.clip or f["clip"],
        faces=f["faces"] and not a.no_faces,
        ocr=f["ocr"] and not a.no_ocr,
        geo=f["geo"] and not a.no_geo,
        bundle=Path(bundle) if bundle else None,
        background=(a.background or f["background_downloads"]) and not a.download_only,
        scan=True if a.scan else raw.get("scan"),                           # None: ask / default false
        organise=not a.no_organise,
        jobs=a.jobs or JOBS,
        init=a.init, pack_bundle=a.pack_bundle, download_only=a.download_only,
    )


def init_setup_json():
    """setup.example.json -> <ROOT>/setup.json (an existing one is kept). Returns its path."""
    dst = ROOT / "setup.json"
    if dst.is_file():
        print(f"setup.json already there, kept: {dst}")
        return dst
    ROOT.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(APP / "setup.example.json", dst)
    print(f"wrote {dst}\nEdit it (README \"Setup\"), then run setup.command again.")
    return dst


# ---------- step 1: config.json ----------

def _folders(p):
    return sorted(d.name for d in Path(p).iterdir() if d.is_dir() and not d.name.startswith(".")) if Path(p).is_dir() else []


def _check_name(v, key):
    try:
        config.read_dict({key: v})
    except config.ConfigError as e:
        raise SetupError(f"setup: {e}")


def make_config(s):
    """Write <ROOT>/config.json (kept if it exists). Makes the library folder and its Inbox when missing.
    Returns the settings."""
    path = ROOT / "config.json"
    if path.is_file():
        c = json.loads(path.read_text(encoding="utf-8"))
        print(f"config.json already there, kept: {json.dumps(c)}")
        differ = {k: v for k, v in s.file_config.items() if c.get(k, config.DEFAULTS[k]) != v}
        if differ:
            print(f"  note: {s.file.name} says {json.dumps(differ)}; config.json wins. "
                  f"Edit {path} (or delete it and run setup again) to change that.")
        return c
    lib = s.lib
    if not lib:
        lib = "Photos"
        cands = [d for d in _folders(VOLUME) if d != ROOT.name]
        if s.interactive:
            if "Photos" not in cands and len(cands) == 1:
                lib = cands[0]
            if cands:
                print(f"Folders next to {ROOT.name}/ in {VOLUME}: {', '.join(cands)}")
            lib = input(f"Which one holds your photos (made if missing)? [{lib}] ").strip() or lib
    inbox = s.inbox
    _check_name(lib, "lib_dir")
    _check_name(inbox, "inbox_dir")
    libp = VOLUME / lib
    if not libp.is_dir():
        libp.mkdir(parents=True)
        print(f"made {libp} (empty: upload photos in the app, or copy them into {libp / inbox})")
    tops = [d for d in _folders(libp) if d not in SKIP_TOP and d != inbox]
    sources, handmade = list(s.sources or []), list(s.handmade or [])
    for x in sources + handmade:
        if x not in tops:
            raise SetupError(f"setup: no folder {lib}/{x}")
    rest = [t for t in tops if t not in sources and t not in handmade]
    if rest and s.interactive:
        print(f"\nFolders in {lib}/. For each, say what it is:\n"
              "  d = a dump (camera roll, phone backup, unsorted): photolib organises it into organised/\n"
              "  m = mine (sorted by hand): never moved or changed\n")
    for t in rest:
        if choose(f"  {t}:", ["d", "m"], "d" if s.all_dumps else "m", yes=not s.interactive) == "d":
            sources.append(t)
        else:
            handmade.append(t)
    auto = s.auto_organise
    if auto is None:
        auto = ask("\nOrganise new photos (uploads, Inbox) automatically, without reviewing them?",
                   True, not s.interactive)
    c = {"lib_dir": lib, "sources": sources, "handmade": handmade, "inbox_dir": inbox, "auto_organise": auto}
    try:
        config.read_dict(c, str(path))
    except config.ConfigError as e:
        raise SetupError(f"setup: {e}")
    ROOT.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(c, indent=2) + "\n", encoding="utf-8")
    (libp / inbox).mkdir(exist_ok=True)
    print(f"wrote {path}: {json.dumps(c)}")
    return c


def wants_library(s):
    """Setup makes the library only when something says where or how: an existing config.json, a data folder given
    (--data / PHOTOLIB_DATA), a setup.json or --config, library flags, --scan, --interactive, or a library folder
    already next to the data folder. Otherwise the app's first start lets the user choose (web/storage.html).
    The downloads go to ROOT either way: next to app/ when no data folder was given, where clip.py and faces.py
    find them for any library."""
    return ((ROOT / "config.json").is_file() or bool(os.environ.get("PHOTOLIB_DATA")) or s.file is not None
            or s.lib is not None or s.sources is not None or s.handmade is not None or s.all_dumps
            or s.auto_organise is False or bool(s.scan) or s.interactive
            or (VOLUME / config.DEFAULTS["lib_dir"]).is_dir())


def init_library(root, lib="Photos", inbox="Inbox"):
    """A new, empty library at the data folder `root`: root/config.json (defaults) and <root's parent>/lib/inbox.
    An existing config.json is kept. Used by the storage picker; setup's make_config asks the questions instead."""
    root = Path(root)
    path = root / "config.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    c = {"lib_dir": lib, "sources": [], "handmade": [], "inbox_dir": inbox, "auto_organise": True}
    try:
        config.read_dict(c, str(path))
    except config.ConfigError as e:
        raise SetupError(f"setup: {e}")
    root.mkdir(parents=True, exist_ok=True)
    (root.parent / lib / inbox).mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, indent=2) + "\n", encoding="utf-8")
    winfs.replace(tmp, path)
    return c


# ---------- step 2: downloads ----------

def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


class Progress:
    """Bytes and files over all downloads at once (thread-safe). One rewritten line on a terminal; in a log
    (--background) a line every 5% or 15 s."""

    def __init__(self, total, files, out=None):
        self.total, self.files, self.out = total or 0, files, out or sys.stdout
        self.got, self.done = 0, 0
        self.lock = threading.Lock()
        self.tty = getattr(self.out, "isatty", lambda: False)()
        self._pct, self._t = -1, time.monotonic()

    def add(self, n):
        with self.lock:
            self.got += n
            self._show()

    def file_done(self):
        with self.lock:
            self.done += 1
            self._show(force=not self.tty)

    def _line(self):
        pct = min(99, int(self.got * 100 / self.total)) if self.total else 0
        if self.done == self.files:
            pct = 100
        return pct, (f"  downloads: {self.got / 1e6:,.0f} of ~{self.total / 1e6:,.0f} MB ({pct}%), "
                     f"{self.done} of {self.files} files")

    def _show(self, force=False):
        pct, line = self._line()
        now = time.monotonic()
        if self.tty:
            if pct != self._pct or force:
                print("\r" + line, end="", file=self.out, flush=True)
        elif force or pct >= self._pct + 5 or now - self._t >= 15:
            print(f"{datetime.now():%H:%M:%S}{line}", file=self.out, flush=True)
            self._t = now
        else:
            return
        self._pct = pct

    def finish(self):
        if self.tty:
            print(file=self.out, flush=True)


def fetch(url, dest, size=None, opener=urllib.request.urlopen, progress=None):
    """url -> dest, resuming a .part file. `progress(n)` gets every n bytes added. Returns dest."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if size and have > size:                                    # not this file: start over
        winfs.unlink(part)
        have = 0
    add = progress or (lambda n: None)
    add(have)
    if not (size and have == size):                             # complete .part: asking for more would be HTTP 416
        req = urllib.request.Request(url, headers={"User-Agent": UA, **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with opener(req, timeout=60) as r:
                if have and getattr(r, "status", 200) != 206:   # server ignored the range: start over
                    add(-have)
                    have = 0
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        b = r.read(1 << 20)
                        if not b:
                            break
                        f.write(b)
                        add(len(b))
        except urllib.error.HTTPError as e:
            if not (e.code == 416 and have):                    # 416 on a resume: nothing left to send
                raise
    winfs.replace(part, dest)
    return dest


def _ok(p, want, size=None):
    p = Path(p)
    return p.is_file() and (size is None or p.stat().st_size == size) and sha256(p) == want


class Job:
    """One file to download. done(): already there and checked. verify(): after the download; returns an error
    message (and removes what is wrong) or None."""

    def __init__(self, label, url, dest, size, done, verify):
        self.label, self.url, self.dest, self.size, self.done, self.verify = label, url, Path(dest), size, done, verify


def _hf_jobs(label, repo, rev, files, out):
    """One job per pinned Hugging Face file, into `out`; label/<file> names it in messages."""
    jobs = []
    for rel, (want, size) in files.items():
        dest = out / rel

        def verify(dest=dest, want=want, size=size, rel=rel):
            if _ok(dest, want, size):
                return None
            winfs.unlink(dest, missing_ok=True)
            return f"{label}/{rel} failed its sha256 check (deleted; run setup again)"
        jobs.append(Job(f"{label}/{rel}", HF.format(repo=repo, rev=rev, path=rel), dest, size,
                        lambda dest=dest, want=want, size=size: _ok(dest, want, size), verify))
    return jobs


def clip_jobs(name, models):
    repo, rev, _, files = CLIP[name]
    return _hf_jobs(name, repo, rev, files, models / name)


def ocr_jobs(models):
    return [j for part, (repo, rev, files) in OCR.items()
            for j in _hf_jobs(f"{OCR_DIR}/{part}", repo, rev, files, models / OCR_DIR / part)]


def faces_job(models):
    out = models / "buffalo_l"
    url, size = FACES_ZIP
    z = models / ".downloads" / "buffalo_l.zip"          # kept between runs, so a broken download resumes

    def done():
        return all(_ok(out / n, w, s) for n, (w, s) in FACES.items())

    def verify():
        try:
            with zipfile.ZipFile(z) as zf:
                for n in FACES:
                    member = next((m for m in zf.namelist() if m.rsplit("/", 1)[-1] == n), None)
                    if member is None:
                        winfs.unlink(z, missing_ok=True)
                        return f"{n} is not in buffalo_l.zip (deleted; run setup again)"
                    out.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, open(out / (n + ".part"), "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    winfs.replace(out / (n + ".part"), out / n)
        except zipfile.BadZipFile:
            winfs.unlink(z, missing_ok=True)
            return "buffalo_l.zip is damaged (deleted; run setup again)"
        winfs.unlink(z, missing_ok=True)
        try:
            z.parent.rmdir()
        except OSError:
            pass
        for n, (w, s) in FACES.items():
            if not _ok(out / n, w, s):
                winfs.unlink(out / n, missing_ok=True)
                return f"buffalo_l/{n} failed its sha256 check (deleted; run setup again)"
        return None
    return Job("buffalo_l.zip", url, z, size, done, verify)


def _geo_good(p, minimum):
    p = Path(p)
    if not p.is_file() or p.stat().st_size < minimum:
        return False
    if p.suffix == ".zip":
        try:
            with zipfile.ZipFile(p) as z:
                return z.testzip() is None and p.stem + ".txt" in z.namelist()
        except zipfile.BadZipFile:
            return False
    return True


def geo_jobs(geo):
    jobs = []
    for name, minimum in GEO.items():
        dest = geo / name

        def verify(dest=dest, minimum=minimum, name=name):
            if _geo_good(dest, minimum):
                return None
            winfs.unlink(dest, missing_ok=True)
            return f"{name} is too small or damaged (deleted; run setup again)"
        jobs.append(Job(f"geonames/{name}", GEO_URL.format(name=name), dest, None,
                        lambda dest=dest, minimum=minimum: _geo_good(dest, minimum), verify))
    return jobs


def _download_one(job, opener, progress):
    fetch(job.url, job.dest, job.size, opener, progress.add)
    return job.verify()


def run_jobs(jobs, opener=urllib.request.urlopen, workers=JOBS, out=None):
    """Download every job not done yet, `workers` at once. Raises SetupError naming every failure after the rest
    finished. Returns the Progress (totals), or None when there was nothing to do."""
    todo = [j for j in jobs if not j.done()]
    if not todo:
        return None
    prog = Progress(sum(j.size or GEO.get(j.dest.name, 0) for j in todo), len(todo), out)
    errors = []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(todo))), thread_name_prefix="download") as ex:
        futs = {ex.submit(_download_one, j, opener, prog): j for j in todo}
        for fut in as_completed(futs):
            j = futs[fut]
            try:
                err = fut.result()
            except Exception as e:                                # network, disk: the .part stays for a resume
                err = f"{type(e).__name__}: {e}"
            if err:
                errors.append(f"{j.label}: {err}")
            else:
                prog.file_done()
    prog.finish()
    if errors:
        raise SetupError("setup: download failed (run setup again; finished files are kept, the rest resume):\n  "
                         + "\n  ".join(sorted(errors)))
    return prog


def get_clip(name, models, opener=urllib.request.urlopen, workers=JOBS):
    run_jobs(clip_jobs(name, models), opener, workers)
    print(f"  {name}: ok")


def get_faces(models, opener=urllib.request.urlopen):
    Path(models).mkdir(parents=True, exist_ok=True)
    run_jobs([faces_job(Path(models))], opener)
    print("  buffalo_l: ok")


def get_geo(geo, opener=urllib.request.urlopen, workers=JOBS):
    run_jobs(geo_jobs(Path(geo)), opener, workers)
    print("  geonames: ok")


def _clips(s):
    return [] if s.clip == "none" else list(CLIP) if s.clip == "both" else [s.clip]


def plan_downloads(s):
    clips = _clips(s)
    items = [(f"CLIP {n} (smart search, stories)", sum(sz or 0 for _, sz in CLIP[n][3].values()), CLIP[n][2])
             for n in clips]
    if s.faces:
        items.append(("faces buffalo_l (People)", FACES_ZIP[1], FACES_LICENCE))
    if s.ocr:
        items.append(("text in photos PP-OCRv5 (search)", sum(sz for *_, f in OCR.values() for _, sz in f.values()),
                      OCR_LICENCE))
    if s.geo:
        items.append(("GeoNames cities (place names)", 11_500_000, GEO_LICENCE))
    return clips, items


def all_jobs(s):
    models = ROOT / "models"
    jobs = [j for n in _clips(s) for j in clip_jobs(n, models)]
    if s.faces:
        jobs.append(faces_job(models))
    if s.ocr:
        jobs += ocr_jobs(models)
    if s.geo:
        jobs += geo_jobs(ROOT / "geo")
    return jobs


def _bundle(s):
    if s.bundle:
        if not Path(s.bundle).is_file():
            raise SetupError(f"setup: no bundle {s.bundle}")
        return Path(s.bundle)
    auto = ROOT / BUNDLE_NAME
    return auto if auto.is_file() else None


def downloads(s, opener=urllib.request.urlopen):
    """Bundle first (if any), then the network for what is still missing. Returns True when all is there."""
    clips, items = plan_downloads(s)
    jobs = all_jobs(s)
    if not jobs:
        return True
    todo = [j for j in jobs if not j.done()]
    if not todo:
        print("Downloads: all there and checked.")
        return True
    print("\nDownloads (once; nothing else leaves this computer):")
    for what, size, lic in items:
        print(f"  {what:40s} {size / 1e6:7,.0f} MB   {lic}")
    if not ask(f"Download about {sum(sz for _, sz, _ in items) / 1e6:,.0f} MB now?", True, not s.interactive):
        print("skipped: run setup again any time to download them. The app works without them "
              "(no smart search, no People, no place names).")
        return False
    b = _bundle(s)
    if b:
        unpack_bundle(b)
        todo = [j for j in todo if not j.done()]
        if not todo:
            print("Downloads: all taken from the bundle, nothing fetched.")
    if todo:
        run_jobs(todo, opener, s.jobs)
    for n in clips:
        print(f"  {n}: ok")
    if s.faces:
        print("  buffalo_l: ok")
    if s.ocr:
        print(f"  {OCR_DIR}: ok")
    if s.geo:
        print("  geonames: ok")
    return True


# ---------- bundles: models/ + geo/ as one zip (e.g. kept on the SSD) ----------

TOPS = ("models", "geo")
STORED = {".onnx", ".zip", ".npy"}       # already dense: no point deflating 700 MB


def _bundle_files():
    out = []
    for top in TOPS:
        base = ROOT / top
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            rel = p.relative_to(ROOT)
            if any(x.startswith(".") for x in rel.parts) or p.name.endswith(".part") or p.is_symlink() \
                    or not p.is_file():
                continue
            out.append(rel)
    return out


def pack_bundle(out):
    """ROOT/models + ROOT/geo -> `out` (zip, with bundle.json: sha256 of every file). Returns the path."""
    out = Path(out).resolve()
    for top in TOPS:
        if out.is_relative_to((ROOT / top).resolve()):
            raise SetupError(f"setup: put the bundle outside {ROOT / top}")
    files = _bundle_files()
    if not files:
        raise SetupError(f"setup: nothing to pack: {ROOT / 'models'} and {ROOT / 'geo'} are empty")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    manifest = {}
    with zipfile.ZipFile(tmp, "w") as z:
        for rel in files:
            p = ROOT / rel
            manifest[rel.as_posix()] = sha256(p)
            z.write(p, rel.as_posix(), compress_type=zipfile.ZIP_STORED if p.suffix in STORED else zipfile.ZIP_DEFLATED)
        z.writestr("bundle.json", json.dumps({"files": manifest}, indent=1) + "\n")
    winfs.replace(tmp, out)
    print(f"wrote {out}: {len(files)} files, {out.stat().st_size / 1e6:,.0f} MB")
    return out


def _pinned():
    """bundle path -> sha256 for every file whose hash is pinned here."""
    want = {f"models/{n}/{rel}": sha for n, (_, _, _, files) in CLIP.items() for rel, (sha, _) in files.items()}
    want.update({f"models/buffalo_l/{n}": sha for n, (sha, _) in FACES.items()})
    want.update({f"models/{OCR_DIR}/{part}/{rel}": sha for part, (_, _, files) in OCR.items()
                 for rel, (sha, _) in files.items()})
    return want


def _member_dest(info):
    """The file a zip member may be extracted to, None to skip it quietly; SetupError when it is unsafe."""
    name = info.filename
    parts = name.split("/")
    segs = parts[:-1] if name.endswith("/") else parts               # "models/x/" is a folder entry
    if not name or "\\" in name or name.startswith("/") or (len(name) > 1 and name[1] == ":") \
            or any(p in ("", ".", "..") for p in segs):
        raise SetupError(f"setup: unsafe path in bundle: {name!r} (nothing extracted)")
    if stat.S_ISLNK(info.external_attr >> 16):
        raise SetupError(f"setup: link in bundle: {name!r} (nothing extracted)")
    if parts[0] not in TOPS or len(parts) < 2:
        raise SetupError(f"setup: bundle holds {name!r}: only models/ and geo/ belong there (nothing extracted)")
    if info.is_dir() or any(p.startswith(".") for p in parts) or name.endswith(".part"):
        return None
    base = (ROOT / parts[0]).resolve()
    dest = (ROOT / name).resolve()
    if not dest.is_relative_to(base):
        raise SetupError(f"setup: unsafe path in bundle: {name!r} (nothing extracted)")
    return ROOT.joinpath(*parts)


def unpack_bundle(path):
    """Safely extract models/ + geo/ from a bundle into ROOT; files already there and matching are skipped.
    Every file is checked against the pinned hashes, else bundle.json; a file that fails is deleted (and then
    downloaded). Returns (extracted, kept, bad)."""
    path = Path(path)
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise SetupError(f"setup: {path} is not a usable zip ({e})")
    print(f"Bundle: {path}")
    extracted = kept = 0
    bad = []
    with z:
        infos = [i for i in z.infolist() if i.filename != "bundle.json"]
        plan = [(i, _member_dest(i)) for i in infos]                 # every path checked before anything is written
        manifest = {}
        if "bundle.json" in z.namelist():
            try:
                manifest = json.loads(z.read("bundle.json")).get("files", {})
            except (ValueError, AttributeError, zipfile.BadZipFile):
                manifest = {}
            if not isinstance(manifest, dict):
                manifest = {}
        pinned = _pinned()
        for info, dest in plan:
            if dest is None:
                continue
            want = pinned.get(info.filename) or manifest.get(info.filename)
            if dest.is_file() and dest.stat().st_size == info.file_size and (want is None or sha256(dest) == want):
                kept += 1
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".part")
            try:
                with z.open(info) as src, open(part, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 22)
            except (zipfile.BadZipFile, OSError, EOFError) as e:      # CRC error, truncated file
                winfs.unlink(part, missing_ok=True)
                bad.append(f"{info.filename} ({e})")
                continue
            winfs.replace(part, dest)
            if want and sha256(dest) != want:
                winfs.unlink(dest)
                bad.append(f"{info.filename} (sha256 differs)")
                continue
            extracted += 1
    for name, minimum in GEO.items():                               # GeoNames is not pinned: size + zip check
        p = ROOT / "geo" / name
        if p.exists() and not _geo_good(p, minimum):
            winfs.unlink(p)
            bad.append(f"geo/{name} (too small or damaged)")
    print(f"  {extracted} extracted, {kept} already there" + (f", {len(bad)} bad (deleted, will be downloaded): "
                                                               + "; ".join(bad) if bad else ""))
    return extracted, kept, bad


# ---------- background downloads ----------

def _live_pid(pidfile):
    try:
        pid = int(Path(pidfile).read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if _pid_alive(pid) else None


def _pid_alive(pid):
    """Only looks: on Windows os.kill(pid, 0) would end the process, so ask the kernel for its exit code."""
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x1000, False, pid)         # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5         # access denied: it exists, owned by someone else
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _detached():
    """Popen arguments for a process that outlives this terminal. Windows ignores start_new_session."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def _forward(s):
    args = ["--clip", s.clip, "--jobs", str(s.jobs)]
    if not s.faces:
        args.append("--no-faces")
    if not s.ocr:
        args.append("--no-ocr")
    if not s.geo:
        args.append("--no-geo")
    if s.bundle:
        args += ["--bundle", str(Path(s.bundle).resolve())]
    if s.explicit_config:
        args += ["--config", str(Path(s.file).resolve())]
    return args


def spawn_background(s, popen=None):
    """Start `photolib.install --download-only` detached, logging to ROOT/setup-downloads.log. Returns its pid
    (or the pid already running)."""
    pidfile, log = ROOT / PID_NAME, ROOT / LOG_NAME
    pid = _live_pid(pidfile)
    if pid:
        print(f"Downloads already running in the background (pid {pid}); progress: {log}")
        return pid
    popen = popen or subprocess.Popen
    ROOT.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "photolib.install", "--download-only", *_forward(s)]
    env = {**os.environ, "PHOTOLIB_DATA": str(ROOT), "PYTHONUNBUFFERED": "1"}
    with open(log, "ab") as lf:
        lf.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} {' '.join(cmd)}\n".encode())
        lf.flush()
        p = popen(cmd, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT, env=env, cwd=str(ROOT),
                  **_detached())
    pidfile.write_text(f"{p.pid}\n")
    print(f"Downloads started in the background (pid {p.pid}); progress: {log}\n"
          "  The app works meanwhile; search, People and place names appear when they finish.\n"
          "  Interrupted? Run setup again: finished files are kept, the rest resume.")
    return p.pid


def _download_child(s):
    """--download-only: what the background process runs (also fine in the foreground)."""
    pidfile = ROOT / PID_NAME
    other = _live_pid(pidfile)
    if other and other != os.getpid():
        print(f"Downloads already running (pid {other}); progress: {ROOT / LOG_NAME}")
        return
    ROOT.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(f"{os.getpid()}\n")

    def _clear():
        try:
            if pidfile.read_text().strip() == str(os.getpid()):
                winfs.unlink(pidfile)
        except OSError:
            pass
    atexit.register(_clear)
    print(f"{datetime.now():%H:%M:%S} downloads into {ROOT}", flush=True)
    downloads(s)
    print(f"{datetime.now():%H:%M:%S} downloads finished", flush=True)


# ---------- step 3: first build ----------

def _run(*mod):
    env = {**os.environ, "PHOTOLIB_DATA": str(ROOT)}
    print(f"\n$ photolib {' '.join(mod)}", flush=True)
    subprocess.run([sys.executable, "-m", *mod], check=True, env=env)


def _has_media(lib):
    """Any visible file anywhere in the library?"""
    for _, dirs, files in os.walk(lib):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        if any(not f.startswith(".") for f in files):
            return True
    return False


def first_build(c, s, models_pending=False):
    if not s.organise:
        return
    scan = s.scan
    if scan is None:
        scan = s.interactive and ask("\nScan the library now (thumbnails for every photo; can take a while)?", True)
    if not scan:
        print("\nFirst scan: skipped (\"scan\": false). Start the app and upload, or run setup with --scan later.")
        return
    lib = VOLUME / c["lib_dir"]
    if not _has_media(lib):
        print(f"\nFirst scan: skipped, {lib} is empty. Upload photos in the app (they go to {c['lib_dir']}/"
              f"{c.get('inbox_dir', 'Inbox')}/), or copy them in and press Rescan.")
        return
    _run("photolib.scan", "all")
    if c.get("sources"):
        print(f"\nDumps to organise: {', '.join(c['sources'])}. Files move into {c['lib_dir']}/organised/; "
              "hand-made folders are never touched; every step can be undone.")
        if ask("Organise them now?", True, not s.interactive):
            _run("photolib.auto", *(["--no-index"] if models_pending else []))
            return
    if not models_pending:
        _run("photolib.auto", "--index-only")


def main(argv=None):
    s = load_settings(argv)
    if s.init:
        init_setup_json()
        return
    if s.pack_bundle:
        pack_bundle(s.pack_bundle)
        return
    if s.download_only:
        _download_child(s)
        return
    print(f"photolib setup\n  data folder: {ROOT}\n  volume:      {VOLUME}\n"
          f"  settings:    {s.file or 'defaults (upload-first)'}{' + questions' if s.interactive else ''}")
    c = make_config(s) if wants_library(s) else None
    if c is None:
        print("Library: none made. The first time the app starts it asks where the library goes: a drive, a "
              "folder,\n  or a new library next to the app. (setup --data PATH, --lib or a setup.json make it now.)")
    pending = False
    if s.background:
        if [j for j in all_jobs(s) if not j.done()]:
            if s.interactive and not ask("Download the models in the background now?", True):
                print("skipped: run setup again any time to download them.")
            else:
                spawn_background(s)
                pending = True
        else:
            print("Downloads: all there and checked.")
    else:
        downloads(s)
    if c is not None:
        first_build(c, s, models_pending=pending)
    start = APP / ("run.bat" if sys.platform == "win32" else "run.command")
    print(f"\nDone. Start the app with {start} (http://127.0.0.1:8765).")
    if not opener.available():
        print(f"  No desktop browser opener (e.g. Ubuntu server)? {start} photolib.server --no-browser, "
              "then open http://127.0.0.1:8765 yourself.")


if __name__ == "__main__":
    main()
