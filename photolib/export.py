"""Export a selection to a folder or a zip archive (plan P2.3), as one of three kinds:

  resized   JPEGs fitted to max_px (the default)
  full      full-size JPEGs
  original  the files themselves, byte for byte (the app's own rotation is not applied: the dialog says so)

Both JPEG kinds are turned as the viewer shows them and keep the camera EXIF (date, camera) and the colour profile,
without GPS (media.jpeg_bytes, as Share does). Videos are skipped unless `videos` is on; then the original video file
goes in, whatever the kind. Every skipped item is reported with why.
"""
import io
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from PIL import Image

from . import winfs
from . import db as pdb, media, organize
from .paths import sanitize_generated

KINDS = ("resized", "full", "original")


class ExportError(Exception):
    pass


def _unique_name(used: set[str], stem: str, dest_dir: Path | None = None, ext: str = ".jpg") -> str:
    safe_stem = sanitize_generated(stem, "photo")
    k = 0
    while True:
        cand = f"{safe_stem}{ext}" if k == 0 else f"{safe_stem} ({k}){ext}"
        if cand.lower() not in used and (dest_dir is None or not (dest_dir / cand).exists()):
            used.add(cand.lower())
            return cand
        k += 1


def _render_jpeg(row, max_px: int | None, quality: int, volume: Path) -> bytes | None:
    """A JPEG of a photo, or None. Falls back to the viewer's preview when the original can't be decoded."""
    src = volume / row["rel_path"]
    if row["kind"] == "image" and src.is_file():
        try:
            return media.jpeg_bytes(src, row["format"], row["rotation"] or 0, max_px or None, quality)
        except Exception:
            pass
    if row["kind"] == "image" and row["content_hash"]:
        prev = media.cache_paths(row["content_hash"])[1]       # already turned
        if prev.is_file():
            try:
                with Image.open(prev) as im:
                    im = im.convert("RGB")
                    if max_px and max(im.size) > max_px:
                        im.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    im.save(buf, "JPEG", quality=quality, optimize=True)
                    return buf.getvalue()
            except Exception:
                pass
    return None


def _plan(rows, kind, videos, volume):
    """[(row, what)] with what = "jpeg" | "copy", and [(rel_path, why)] for what is left out."""
    out, skipped = [], []
    for r in rows:
        src = volume / r["rel_path"]
        if r["kind"] == "video" and not videos:
            skipped.append((r["rel_path"], "video"))
        elif r["kind"] == "video" or kind == "original":
            if src.is_file():
                out.append((r, "copy"))
            else:
                skipped.append((r["rel_path"], "file not found"))
        else:
            out.append((r, "jpeg"))
    return out, skipped


def _check(kind, max_px):
    if kind not in KINDS:
        raise ExportError("bad export kind")
    return max_px if kind == "resized" else None


def estimate(db, ids, kind="resized", max_px=1600, videos=False, volume: Path | None = None, personal=False):
    """Roughly how big the export will be, before making it: {photos, videos, skipped, bytes}.
    Copies count their file size; JPEGs about a quarter of a byte per pixel (q85-92 photos), capped by max_px."""
    vol = pdb.VOLUME if volume is None else Path(volume)
    cap = _check(kind, max_px)
    plan, skipped = _plan(_fetch_rows(db, ids, personal), kind, videos, vol)
    total, nv = 0, 0
    for r, what in plan:
        if what == "copy":
            total += r["size"] or 0
            nv += r["kind"] == "video"
            continue
        w, h = r["width"] or 0, r["height"] or 0
        if cap and max(w, h) > cap:
            f = cap / max(w, h)
            w, h = w * f, h * f
        total += int(w * h * 0.25) if w and h else 300_000
    return {"photos": len(plan) - nv, "videos": nv, "skipped": len(skipped), "bytes": total}


def _result(n, skipped):
    return {"exported": n, "skipped": [p for p, _ in skipped], "skipped_why": [w for _, w in skipped]}


def _fetch_rows(db, ids, personal=False):
    """Visible files only; `personal`: Personal files too (the caller checked Personal is unlocked)."""
    if not ids or len(ids) > 10_000:
        raise ExportError("nothing selected")
    try:
        clean = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise ExportError("bad ids")
    pred = f"({organize.VISIBLE} OR {organize.PERSONAL_SQL})" if personal else organize.VISIBLE
    rows = db.execute(
        f"SELECT id, rel_path, content_hash, kind, format, rotation, size, width, height FROM media WHERE id IN ({','.join('?' * len(clean))}) AND {pred}",
        clean,
    ).fetchall()
    by_id = {r["id"]: r for r in rows}
    return [by_id[i] for i in clean if i in by_id]


def _within(p: Path, base: Path) -> bool:
    return p == base or base in p.parents


def check_dest_dir(dest: str, volume: Path, home: Path | None = None) -> Path:
    """Exports go to a folder under your home folder, never onto the photo drive: JPEGs written
    there would bypass the move journal, land in read-only hand-made folders, and be picked up
    by the next ingest as new library items. The app's own code folder is refused too."""
    if not isinstance(dest, str) or not dest.strip():
        raise ExportError("destination folder required")
    p = Path(dest).expanduser().resolve()
    home = (Path.home() if home is None else Path(home)).resolve()
    if _within(p, volume.resolve()):
        raise ExportError("cannot export onto the photo drive; pick a folder in your home folder")
    if _within(p, pdb.APP.resolve()):
        raise ExportError("cannot export into the app folder")
    if not _within(p, home) or p == home:
        raise ExportError("destination must be a folder inside your home folder")
    p.mkdir(parents=True, exist_ok=True)
    return p


def export_to_folder(db, ids, dest: str, max_px: int = 1600, quality: int = 85, volume: Path | None = None,
                     home: Path | None = None, kind: str = "resized", videos: bool = False, personal=False):
    vol = pdb.VOLUME if volume is None else Path(volume)
    cap = _check(kind, max_px)
    dest_dir = check_dest_dir(dest, vol, home)
    plan, skipped = _plan(_fetch_rows(db, ids, personal), kind, videos, vol)
    q = quality if kind == "resized" else media.SHARE_Q
    used, n = set(), 0
    for r, what in plan:
        stem, ext = os.path.splitext(os.path.basename(r["rel_path"]))
        if what == "copy":
            name = _unique_name(used, stem, dest_dir, ext.lower())
            try:
                shutil.copy2(vol / r["rel_path"], dest_dir / name)
            except OSError:
                skipped.append((r["rel_path"], "couldn't copy"))
                continue
        else:
            data = _render_jpeg(r, cap, q, vol)
            if data is None:
                skipped.append((r["rel_path"], "couldn't read"))
                continue
            name = _unique_name(used, stem, dest_dir)
            (dest_dir / name).write_bytes(data)
        n += 1
    return {**_result(n, skipped), "folder": str(dest_dir)}


def export_to_zip(db, ids, max_px: int = 1600, quality: int = 85, volume: Path | None = None,
                  kind: str = "resized", videos: bool = False, personal=False):
    vol = pdb.VOLUME if volume is None else Path(volume)
    cap = _check(kind, max_px)
    plan, skipped = _plan(_fetch_rows(db, ids, personal), kind, videos, vol)
    q = quality if kind == "resized" else media.SHARE_Q
    fd, tmp_path = tempfile.mkstemp(prefix="photolib-export-", suffix=".zip")
    os.close(fd)
    used, n = set(), 0
    try:
        # Photos and videos are compressed already: store them, which is quick and no bigger.
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            for r, what in plan:
                stem, ext = os.path.splitext(os.path.basename(r["rel_path"]))
                if what == "copy":
                    name = _unique_name(used, stem, None, ext.lower())
                    try:
                        zf.write(vol / r["rel_path"], name)       # streamed from disk, never read whole
                    except OSError:
                        skipped.append((r["rel_path"], "couldn't copy"))
                        continue
                else:
                    data = _render_jpeg(r, cap, q, vol)
                    if data is None:
                        skipped.append((r["rel_path"], "couldn't read"))
                        continue
                    zf.writestr(_unique_name(used, stem), data)
                n += 1
        return Path(tmp_path), _result(n, skipped)
    except Exception:
        winfs.unlink(tmp_path, missing_ok=True)
        raise
