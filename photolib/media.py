"""Per-file work: type sniffing, hashing, metadata, and WebP derivatives.

Pure functions, safe to run in worker processes. No DB access here.
"""
import calendar
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from . import winfs
from . import db as _db
from .db import ROOT

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 300_000_000  # panoramas are legit; still guards against bombs

THUMB_PX, PREV_PX = 320, 1600
THUMB_Q, PREV_Q = 72, 80
CACHE = ROOT / "cache"

SKIP_NAMES = {".DS_Store", ".Spotlight-V100", ".Trashes", ".fseventsd",
              ".TemporaryItems", ".DocumentRevisions-V100",
              "Thumbs.db", "desktop.ini", "$RECYCLE.BIN", "System Volume Information"}   # Windows

IMAGE = {"jpeg", "png", "gif", "webp", "heic", "cr3"}
VIDEO = {"mp4", "mov", "3gp", "avi", "wmv"}


def tool(name):
    """Prefer the bundled binary on the SSD; fall back to PATH during development."""
    for n in ((name + ".exe", name) if sys.platform == "win32" else (name,)):
        p = ROOT / "bin" / n
        if p.exists():
            return str(p)
    return shutil.which(name) or name


# ---------- identity ----------

def sniff(path) -> str:
    with open(path, "rb") as f:
        h = f.read(32)
    if h[:3] == b"\xff\xd8\xff": return "jpeg"
    if h[:4] == b"\x89PNG": return "png"
    if h[:4] == b"GIF8": return "gif"
    if h[:4] == b"RIFF":
        return {b"WEBP": "webp", b"AVI ": "avi"}.get(h[8:12], "unknown")
    if h[:4] == b"\x30\x26\xb2\x75": return "wmv"
    if h[:4] == b"%PDF": return "pdf"
    if h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc", b"heim", b"heis"): return "heic"
        if brand == b"crx ": return "cr3"
        if brand == b"qt  ": return "mov"
        if brand.startswith(b"3g"): return "3gp"
        return "mp4"
    if h[4:8] in (b"wide", b"mdat", b"moov", b"free", b"skip", b"pnot"):
        return "mov"   # older QuickTime: no ftyp box, starts straight with wide/mdat/moov
    if h.lstrip()[:9] in (b"<?xpacket", b"<x:xmpmet"): return "xmp"
    return "unknown"


def kind_of(fmt):
    return "image" if fmt in IMAGE else "video" if fmt in VIDEO else None


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def cache_paths(content_hash):
    sub = content_hash[:2]
    return (CACHE / "thumb" / sub / f"{content_hash}.webp",
            CACHE / "prev" / sub / f"{content_hash}.webp")


# ---------- metadata ----------

def _exif_time(s, offset=None):
    """EXIF 'YYYY:MM:DD HH:MM:SS' -> UTC ms. Without an offset, assume this Mac's local zone."""
    try:
        dt = datetime.strptime(s.strip()[:19], "%Y:%m:%d %H:%M:%S")
    except (ValueError, AttributeError):
        return None
    if offset and len(offset) >= 6 and offset[0] in "+-":
        sign = 1 if offset[0] == "+" else -1
        mins = int(offset[1:3]) * 60 + int(offset[4:6])
        return (calendar.timegm(dt.timetuple()) - sign * mins * 60) * 1000
    return int(time.mktime(dt.timetuple())) * 1000


def _gps(g):
    def deg(v, ref):
        d, m, s = (float(x) for x in v)
        out = d + m / 60 + s / 3600
        return -out if ref in ("S", "W") else out
    try:
        lat, lon = deg(g[2], g[1]), deg(g[4], g[3])
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None, None
    return (lat, lon) if (lat or lon) else (None, None)


def image_meta(im):
    ex = im.getexif()
    sub = ex.get_ifd(0x8769)
    taken = _exif_time(sub.get(0x9003) or ex.get(0x0132), sub.get(0x9011) or sub.get(0x9010))
    lat, lon = _gps(ex.get_ifd(0x8825))
    return {"taken_ms": taken, "lat": lat, "lon": lon,
            "camera_make": (ex.get(0x010F) or "").strip("\x00 ") or None,
            "camera_model": (ex.get(0x0110) or "").strip("\x00 ") or None}


# ---------- decoding ----------

def _cr3_preview(path):
    """CR3 isn't decodable by Pillow; use its embedded ~1620px JPEG preview (PRVW box)."""
    with open(path, "rb") as f:
        data = f.read(16 << 20)
    i = data.find(b"PRVW")
    s = data.find(b"\xff\xd8\xff", i if i >= 0 else 0)
    e = data.find(b"\xff\xd9", s)
    if s < 0 or e < 0:
        raise ValueError("no embedded JPEG preview in CR3")
    return Image.open(io.BytesIO(data[s:e + 2]))


APPLE_DATE = "com.apple.quicktime.creationdate"


def video_taken_ms(tags):
    """When a video was filmed, from its container tags (ffprobe format tags), or None.
    iPhone: com.apple.quicktime.creationdate is the capture time with its UTC offset ("2026-12-06T14:03:30+0530").
    creation_time is only the fallback: iOS resets it when it exports a copy (e.g. "Compatible" H.264 sent from the
    phone), so for those it is the transfer time, a day or more after the video was filmed."""
    for key in (APPLE_DATE, "creation_time"):
        s = tags.get(key)
        if not isinstance(s, str) or not s.strip() or s.startswith(("1970", "1904")):
            continue
        try:
            return int(datetime.fromisoformat(s.strip().replace("Z", "+00:00")).timestamp() * 1000)
        except (ValueError, OverflowError, OSError):
            continue
    return None


def _video(path):
    probe = json.loads(subprocess.run(
        [tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
         str(path)], capture_output=True, check=True, timeout=60).stdout)
    v = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), None)
    if v is None:
        raise ValueError("no video stream")
    dur = float(probe.get("format", {}).get("duration") or v.get("duration") or 0)
    rot = int(v.get("tags", {}).get("rotate", 0) or 0)
    for sd in v.get("side_data_list", []):
        rot = int(sd.get("rotation", rot) or rot)
    w, h = v.get("width"), v.get("height")
    if rot % 180:
        w, h = h, w
    meta = {"width": w, "height": h, "duration_s": dur or None, "codec": v.get("codec_name")}
    taken = video_taken_ms(probe.get("format", {}).get("tags", {}) or {})
    if taken is not None:
        meta["taken_ms"] = taken
    # ffmpeg applies rotation itself when decoding.
    png = b""
    # Seek to ~1s (skips black first frames); some files can't seek there, so retry at 0.
    # Some Android phones mis-tag colour space as 'ycgco', which ffmpeg can't convert to RGB;
    # as a last resort, override the tag to standard bt470bg (verified visually correct).
    seek1 = f"{min(1.0, dur / 2) if dur else 0:.2f}"
    for seek, vf in ((seek1, None), ("0", None), (seek1, "setparams=colorspace=bt470bg")):
        png = subprocess.run(
            [tool("ffmpeg"), "-v", "error", "-ss", seek, "-i", str(path), "-frames:v", "1",
             *(["-vf", vf] if vf else []), "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True, timeout=120).stdout
        if png:
            break
    if not png:
        raise ValueError("ffmpeg produced no frame")
    return Image.open(io.BytesIO(png)), meta


def _save(im, dest, q):
    _db.makedirs(dest.parent)
    tmp = dest.with_suffix(".tmp")
    im.save(tmp, "WEBP", quality=q, method=4)
    winfs.replace(tmp, dest)


_ROTATE_TRANSPOSE = {
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def apply_rotation(im: Image.Image, rotation: int) -> Image.Image:
    """Apply clockwise DB orientation override (0|90|180|270) without modifying originals."""
    op = _ROTATE_TRANSPOSE.get((rotation or 0) % 360)
    return im.transpose(op) if op is not None else im


SHARE_Q = 92
_GPS_IFD, _ORIENTATION = 0x8825, 0x0112


def _jpeg_ready(abs_path, fmt, rotation, max_px, quality):
    """(RGB image turned upright, save kwargs) for a JPEG copy: camera EXIF minus GPS and Orientation, colour
    profile kept. max_px: fit the long side (None = full size)."""
    if fmt in VIDEO:
        raise ValueError("videos have no JPEG copy: download the original")
    with (_cr3_preview(abs_path) if fmt == "cr3" else Image.open(abs_path)) as src:
        try:
            exif = src.getexif()
        except Exception:
            exif = None
        icc = src.info.get("icc_profile")
        im = apply_rotation(ImageOps.exif_transpose(src), rotation)
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))   # JPEG has no transparency: white, as most viewers show it
        bg.paste(im, mask=im.getchannel("A"))
        im = bg
    elif im.mode != "RGB":
        im = im.convert("RGB")
    if max_px and max(im.size) > max_px:
        im.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    kw = {"quality": quality, "optimize": True}
    if icc:
        kw["icc_profile"] = icc
    if exif is not None:
        for tag in (_GPS_IFD, _ORIENTATION):
            exif.pop(tag, None)
        try:
            kw["exif"] = exif.tobytes()
        except Exception:
            pass
    return im, kw


def jpeg_bytes(abs_path, fmt, rotation=0, max_px=None, quality=SHARE_Q):
    """share_jpeg() as bytes, optionally resized (exports). Raises ValueError for a video."""
    im, kw = _jpeg_ready(abs_path, fmt, rotation, max_px, quality)
    buf = io.BytesIO()
    im.save(buf, "JPEG", **kw)
    return buf.getvalue()


def share_jpeg(abs_path, fmt, dest, rotation=0):
    """A full-size JPEG copy of a photo that any phone or app opens (HEIC on Android, WhatsApp).
    Turned as the viewer shows it (EXIF orientation, then the app's own rotation), so it needs no Orientation tag.
    Keeps the camera EXIF (date, camera) and the colour profile, drops the GPS block: a copy made to send to
    someone shouldn't carry where it was taken. Written atomically to dest. The original is never touched."""
    im, kw = _jpeg_ready(abs_path, fmt, rotation, None, SHARE_Q)
    dest = Path(dest)
    _db.makedirs(dest.parent)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    try:
        im.save(tmp, "JPEG", **kw)
        winfs.replace(tmp, dest)
    finally:
        winfs.unlink(tmp, missing_ok=True)
    return dest


_VIDEO_ROTATE_VF = {
    90: "transpose=1",
    180: "transpose=1,transpose=1",
    270: "transpose=2",
}


# Fit within 1920x1080 (1080x1920 for portrait), never upscale, keep even dimensions for yuv420p.
# Runs after ffmpeg's autorotate and the rotation override, so iw/ih are the displayed orientation.
_VIDEO_SCALE_VF = ("scale=w='min(iw,if(gte(iw,ih),1920,1080))':h='min(ih,if(gte(iw,ih),1080,1920))'"
                   ":force_original_aspect_ratio=decrease:force_divisible_by=2")
_VT_ARGS = ["-c:v", "h264_videotoolbox", "-profile:v", "high", "-b:v", "8M", "-maxrate", "12M", "-bufsize", "16M"]
_X264_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"]
# The phone copy: 720p at about 3 Mbit/s, so it plays over a weak Wi-Fi link (the originals need 17 to 55).
_SMALL_SCALE_VF = _VIDEO_SCALE_VF.replace("1920", "1280").replace("1080", "720")
_VT_SMALL_ARGS = ["-c:v", "h264_videotoolbox", "-profile:v", "high", "-b:v", "3M", "-maxrate", "4M", "-bufsize", "6M"]
_X264_SMALL_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-maxrate", "4M", "-bufsize", "6M"]
_encoders_seen = {}


class Cancelled(Exception):
    """The caller's `progress` said to stop."""


def _has_encoder(ffmpeg, name):
    """Whether this ffmpeg build has encoder `name` (checked once per binary)."""
    if ffmpeg not in _encoders_seen:
        try:
            out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 timeout=15).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        _encoders_seen[ffmpeg] = out
    return f" {name} " in _encoders_seen[ffmpeg]


def _run_ffmpeg(cmd, timeout, progress=None):
    """(exit code, stderr). With `progress`, it is called about twice a second with the seconds of video written so
    far; when it returns False, ffmpeg is stopped and Cancelled raised."""
    if progress is None:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, res.stderr or ""
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err:
        p = subprocess.Popen(cmd[:1] + ["-progress", "pipe:1", "-stats_period", "0.5"] + cmd[1:],
                             stdout=subprocess.PIPE, stderr=err, text=True)
        killer = threading.Timer(timeout, p.kill)
        killer.start()
        try:
            for line in p.stdout:
                k, _, v = line.strip().partition("=")
                if k == "out_time_us" and progress(int(v) / 1e6 if v.isdigit() else 0) is False:
                    raise Cancelled()
            code = p.wait()
        finally:
            killer.cancel()
            if p.poll() is None:
                p.kill()
                p.wait()
            p.stdout.close()
        err.seek(0)
        return code, err.read()


def transcode_video(abs_path, dest, rotation=0, small=False, progress=None):
    """Transcode a video to a browser-playable H.264/AAC MP4 (8-bit yuv420p, faststart) at `dest`,
    at most 1920x1080 (1080x1920 portrait), or 1280x720 at a low bitrate when `small` (phones). Uses the Mac's hardware encoder (VideoToolbox) when this ffmpeg
    has it, else libx264. Written atomically; the original file at `abs_path` is never touched.
    """
    dest = Path(dest)
    _db.makedirs(dest.parent)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp.mp4")
    rot = (rotation or 0) % 360
    base_vf = ([_VIDEO_ROTATE_VF[rot]] if rot in _VIDEO_ROTATE_VF else []) + [_SMALL_SCALE_VF if small else _VIDEO_SCALE_VF]
    ffmpeg = tool("ffmpeg")
    hw, sw = (_VT_SMALL_ARGS, _X264_SMALL_ARGS) if small else (_VT_ARGS, _X264_ARGS)
    encoders = ([hw] if _has_encoder(ffmpeg, "h264_videotoolbox") else []) + [sw]
    hwdec = ["-hwaccel", "videotoolbox"] if small else []   # 4K: 3x faster; ffmpeg decodes in software if it can't
    last_err = ""
    try:
        # Hardware first, libx264 if it is missing or refuses the clip. Each encoder also retries with a
        # bt470bg colorspace override for Android videos mis-tagged as 'ycgco' (see _video).
        for enc in encoders:
            for prefix in ([], ["setparams=colorspace=bt470bg"]):
                vf = ",".join(prefix + base_vf)
                code, err = _run_ffmpeg(
                    [ffmpeg, "-y", "-v", "error", "-nostdin", *(hwdec if enc is hw else []), "-i", str(abs_path),
                     "-map", "0:v:0", "-map", "0:a:0?",
                     "-vf", vf, *enc, "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-b:a", "160k", "-ac", "2",
                     "-movflags", "+faststart", "-f", "mp4", str(tmp)],
                    1800 if small else 600, progress,
                )
                if code == 0 and tmp.exists() and tmp.stat().st_size > 0:
                    winfs.replace(tmp, dest)
                    return dest
                last_err = err.strip() or f"exit {code}"
        raise RuntimeError(f"ffmpeg failed: {last_err}"[:300])
    finally:
        winfs.unlink(tmp, missing_ok=True)


def render(abs_path, fmt, content_hash, rotation=0):
    """Make both WebP tiers. Returns metadata dict, or {'error': ...}. Never raises."""
    thumb, prev = cache_paths(content_hash)
    src = None                                  # the opened file, closed at the end: Windows locks it while open
    try:
        meta = {}
        if fmt in VIDEO:
            im, meta = _video(abs_path)
        else:
            im = src = _cr3_preview(abs_path) if fmt == "cr3" else Image.open(abs_path)
            meta = image_meta(im)
            meta["width"], meta["height"] = im.size        # pre-draft, pre-rotation
            if im.format == "JPEG":
                im.draft("RGB", (PREV_PX, PREV_PX))         # DCT-domain downscale: the big win
            if (im.getexif().get(0x0112) or 1) in (5, 6, 7, 8):
                meta["width"], meta["height"] = meta["height"], meta["width"]
            im = ImageOps.exif_transpose(im)
        rot = (rotation or 0) % 360
        if rot in _ROTATE_TRANSPOSE:
            im = apply_rotation(im, rot)
            if rot in (90, 270) and meta.get("width") and meta.get("height"):
                meta["width"], meta["height"] = meta["height"], meta["width"]
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "transparency" in im.info or im.mode in ("LA", "PA") else "RGB")
        im.thumbnail((PREV_PX, PREV_PX), Image.LANCZOS)
        _save(im, prev, PREV_Q)
        _save(ImageOps.fit(im, (THUMB_PX, THUMB_PX), Image.LANCZOS), thumb, THUMB_Q)
        return meta
    except Exception as e:  # unreadable files stay in the library with a reason
        return {"error": f"{type(e).__name__}: {e}"[:300]}
    finally:
        if src is not None:
            src.close()
