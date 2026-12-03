"""Runtime zips: Python + its packages for one platform, so setup needs no internet.

A runtime zip holds runtime/<tag>/ (a relocatable standalone Python, no symlinks) and vendor/<tag>/ (the packages of
requirements.txt, with their .photolib-requirements stamp), in the same layout setup makes, plus runtime.json.
It is named photolib-runtime-<tag>-<rid>.zip, where <rid> is the first 12 hex digits of sha256(requirements.txt):
a zip made for other requirements is never used. (Not "bundle": that name is for models/ + geo/, photolib.install.)

Where setup looks, in order:
  1. <photolib>/runtime-zips/photolib-runtime-<tag>-<rid>.zip   (kept on the drive: other computers set up offline)
  2. the GitHub release runtime-<rid> (downloaded into runtime-zips/, then as 1.)
  3. otherwise the old way: an installed Python or uv, and pip.
setup.command / setup.bat unpack runtime/<tag> before any Python exists; vendor/<tag> comes from here
(launch.install_packages), so a stale vendor/<tag> is refreshed from the zip too.

CI (.github/workflows/runtime.yml) makes the zips:  python -m photolib.runtimezip pack --tag TAG --out DIR
"""
import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = "nirajkoirala1997/mediaLib"
ZIP_DIR = "runtime-zips"
STAMP = ".photolib-requirements"
UA = "photolib-setup"


def rid(requirements):
    """The requirements id in zip and release names. setup.command and setup.bat compute the same."""
    return hashlib.sha256(Path(requirements).read_bytes()).hexdigest()[:12]


def zip_name(tag, r):
    return f"photolib-runtime-{tag}-{r}.zip"


def release_url(tag, r):
    base = os.environ.get("PHOTOLIB_RUNTIME_URL") or f"https://github.com/{REPO}/releases/download"
    return f"{base.rstrip('/')}/runtime-{r}/{zip_name(tag, r)}"


def local_zip(base, tag, r):
    p = Path(base) / ZIP_DIR / zip_name(tag, r)
    return p if p.is_file() else None


def download(base, tag, r, opener=urllib.request.urlopen, say=print):
    """The release zip into runtime-zips/ (kept there); None when offline or there is none for these requirements."""
    if os.environ.get("PHOTOLIB_NO_RUNTIME_DOWNLOAD"):
        return None
    dest = Path(base) / ZIP_DIR / zip_name(tag, r)
    part = dest.with_name(dest.name + ".part")
    url = release_url(tag, r)
    try:
        resp = opener(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30)
    except (urllib.error.URLError, OSError, ValueError) as e:
        code = getattr(e, "code", None)
        say(f"Runtime zip: none to download ({'not published' if code == 404 else e})")
        return None
    say(f"Runtime zip: downloading {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with resp, open(part, "wb") as f:
            shutil.copyfileobj(resp, f, 1 << 20)
        with zipfile.ZipFile(part) as z:
            if z.testzip() is not None:
                raise zipfile.BadZipFile("damaged member")
        os.replace(part, dest)
    except (OSError, zipfile.BadZipFile, urllib.error.URLError) as e:
        part.unlink(missing_ok=True)
        say(f"Runtime zip: download failed ({e})")
        return None
    return dest


# ---------- packing (CI) ----------

def pack(base, tag, requirements, out_dir):
    """runtime/<tag> + vendor/<tag> under base -> out_dir/photolib-runtime-<tag>-<rid>.zip. Links are followed:
    the zip holds plain files only (exFAT keeps no symlinks). Returns the path."""
    base, r = Path(base), rid(requirements)
    roots = [Path("runtime") / tag, Path("vendor") / tag]
    for top in roots:
        if not (base / top).is_dir():
            raise SystemExit(f"pack: no {base / top}")
    if not (base / roots[1] / STAMP).is_file():
        raise SystemExit(f"pack: {base / roots[1] / STAMP} missing")
    out = Path(out_dir) / zip_name(tag, r)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    n = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for top in roots:
            for d, dirs, files in os.walk(base / top, followlinks=True):
                dirs.sort()                         # __pycache__ kept: the app runs with PYTHONDONTWRITEBYTECODE
                for f in sorted(files):
                    p = Path(d) / f
                    if not p.is_file():                                   # a dangling link
                        continue
                    z.write(p, p.relative_to(base).as_posix())            # stat follows links: content + mode
                    n += 1
        z.writestr("runtime.json", json.dumps({"tag": tag, "rid": r, "python": sys.version.split()[0],
                                               "stamp": (base / roots[1] / STAMP).read_text().strip()}, indent=1))
    os.replace(tmp, out)
    print(f"wrote {out}: {n} files, {out.stat().st_size / 1e6:,.0f} MB")
    return out


# ---------- unpacking vendor/<tag> (launch.install_packages) ----------

def zip_stamp(path, tag):
    try:
        with zipfile.ZipFile(path) as z:
            return z.read(f"vendor/{tag}/{STAMP}").decode().strip()
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError):
        return None


def _members(z, prefix):
    out = []
    for i in z.infolist():
        name = i.filename
        if not name.startswith(prefix) or name.endswith("/"):
            continue
        rel = name[len(prefix):].split("/")
        if "\\" in name or any(p in ("", ".", "..") for p in rel) or ":" in name:
            raise ValueError(f"unsafe path in runtime zip: {name!r}")
        if stat.S_ISLNK(i.external_attr >> 16):
            raise ValueError(f"link in runtime zip: {name!r}")
        out.append((i, rel))
    return out


def extract_vendor(path, base, tag, say=print):
    """vendor/<tag> from the zip replaces base/vendor/<tag> (unpacked next to it first, then swapped).
    Returns the folder, None when the zip can't be used."""
    base = Path(base)
    dest = base / "vendor" / tag
    tmp = base / "vendor" / f".{tag}.unzip"
    try:
        with zipfile.ZipFile(path) as z:
            members = _members(z, f"vendor/{tag}/")
            if not members:
                return None
            shutil.rmtree(tmp, ignore_errors=True)
            for info, rel in members:
                target = tmp.joinpath(*rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "wb") as f:
                    shutil.copyfileobj(src, f, 1 << 20)
                mode = (info.external_attr >> 16) & 0o777
                if mode and os.name != "nt":
                    os.chmod(target, mode | 0o600)
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        say(f"Runtime zip: {path} can't be used ({e})")
        return None
    if dest.exists():
        old = dest.with_name(f".{tag}.old-{time.strftime('%Y%m%d-%H%M%S')}")
        os.replace(dest, old)
        shutil.rmtree(old, ignore_errors=True)
    os.replace(tmp, dest)
    return dest


def vendor_from_zip(base, tag, requirements, want, opener=urllib.request.urlopen, say=print):
    """The packages from a runtime zip whose stamp is `want` (same requirements, same Python): the local one, else
    downloaded. Returns vendor/<tag> or None (then pip)."""
    r = rid(requirements)
    for get in (lambda: local_zip(base, tag, r), lambda: download(base, tag, r, opener, say)):
        path = get()
        if path is None:
            continue
        have = zip_stamp(path, tag)
        if have != want:
            say(f"Runtime zip: {path.name} was made for another Python ({have and have.split()[1]}); not used")
            continue
        say(f"Packages: from {path}")
        got = extract_vendor(path, base, tag, say)
        if got:
            return got
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m photolib.runtimezip")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack", help="runtime/<tag> + vendor/<tag> into a runtime zip")
    p.add_argument("--base", default=str(Path(__file__).resolve().parents[2]))
    p.add_argument("--tag", required=True)
    p.add_argument("--requirements", default=str(Path(__file__).resolve().parents[1] / "requirements.txt"))
    p.add_argument("--out", required=True)
    sub.add_parser("rid", help="print the requirements id")
    a = ap.parse_args(argv)
    if a.cmd == "rid":
        print(rid(Path(__file__).resolve().parents[1] / "requirements.txt"))
        return 0
    pack(a.base, a.tag, a.requirements, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
