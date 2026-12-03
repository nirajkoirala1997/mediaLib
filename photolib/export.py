"""Export a selection as resized JPEGs to a folder or a zip archive."""
import io
import os
import tempfile
import zipfile
from pathlib import Path

from PIL import Image, ImageOps

from . import winfs
from . import db as pdb, media, organize
from .paths import sanitize_generated


class ExportError(Exception):
    pass


def _unique_name(used: set[str], stem: str, dest_dir: Path | None = None) -> str:
    safe_stem = sanitize_generated(stem, "photo")
    k = 0
    while True:
        cand = f"{safe_stem}.jpg" if k == 0 else f"{safe_stem} ({k}).jpg"
        if cand.lower() not in used and (dest_dir is None or not (dest_dir / cand).exists()):
            used.add(cand.lower())
            return cand
        k += 1


def _render_jpeg(row, max_px: int, quality: int, volume: Path) -> bytes | None:
    src = volume / row["rel_path"]
    rot = row["rotation"] or 0
    if row["kind"] == "image" and src.is_file():
        try:
            with Image.open(src) as im:
                im = media.apply_rotation(ImageOps.exif_transpose(im), rot)
                if im.mode != "RGB":
                    im = im.convert("RGB")
                if max_px and max(im.size) > max_px:
                    im.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=quality, optimize=True)
                return buf.getvalue()
        except Exception:
            pass
    # Fallback to viewer preview (already rotated on render).
    if row["content_hash"]:
        prev = media.cache_paths(row["content_hash"])[1]
        if prev.is_file():
            try:
                with Image.open(prev) as im:
                    if im.mode != "RGB":
                        im = im.convert("RGB")
                    if max_px and max(im.size) > max_px:
                        im.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    im.save(buf, "JPEG", quality=quality, optimize=True)
                    return buf.getvalue()
            except Exception:
                pass
    return None


def _fetch_rows(db, ids):
    if not ids or len(ids) > 10_000:
        raise ExportError("nothing selected")
    try:
        clean = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise ExportError("bad ids")
    rows = db.execute(
        f"SELECT id, rel_path, content_hash, kind, rotation FROM media WHERE id IN ({','.join('?' * len(clean))}) AND {organize.VISIBLE}",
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
                     home: Path | None = None):
    vol = pdb.VOLUME if volume is None else Path(volume)
    dest_dir = check_dest_dir(dest, vol, home)
    rows = _fetch_rows(db, ids)
    used = set()
    exported, skipped = [], []
    for r in rows:
        data = _render_jpeg(r, max_px, quality, vol)
        if data is None:
            skipped.append(r["rel_path"])
            continue
        name = _unique_name(used, os.path.splitext(os.path.basename(r["rel_path"]))[0], dest_dir)
        (dest_dir / name).write_bytes(data)
        exported.append(name)
    return {"exported": len(exported), "skipped": skipped, "folder": str(dest_dir)}


def export_to_zip(db, ids, max_px: int = 1600, quality: int = 85, volume: Path | None = None):
    vol = pdb.VOLUME if volume is None else Path(volume)
    rows = _fetch_rows(db, ids)
    fd, tmp_path = tempfile.mkstemp(prefix="photolib-export-", suffix=".zip")
    os.close(fd)
    used = set()
    exported, skipped = 0, []
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for r in rows:
                data = _render_jpeg(r, max_px, quality, vol)
                if data is None:
                    skipped.append(r["rel_path"])
                    continue
                name = _unique_name(used, os.path.splitext(os.path.basename(r["rel_path"]))[0])
                zf.writestr(name, data)
                exported += 1
        return Path(tmp_path), {"exported": exported, "skipped": skipped}
    except Exception:
        winfs.unlink(tmp_path, missing_ok=True)
        raise
