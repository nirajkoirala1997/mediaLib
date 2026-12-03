"""Non-event files: rules that send screenshots, screen recordings, forwards and scanned
documents to category folders instead of events. Rules only; what they can't decide is flagged
'unsure' for Claude to check from the picture.

classify(name, kind, fmt, width, height, camera) -> (category or None, reason, unsure)
"""
import re

import numpy as np
from PIL import Image

from .media import cache_paths

SCREENSHOTS, RECORDINGS = "Screenshots", "Screen recordings"
FORWARDS, DOCUMENTS = "Forwards & memes", "Documents & receipts"
CATEGORIES = (SCREENSHOTS, RECORDINGS, FORWARDS, DOCUMENTS)

# Phone and monitor screens, portrait (landscape is checked too).
SCREENS = {(640, 1136), (750, 1334), (828, 1792), (1125, 2436), (1242, 2208), (1242, 2688), (1170, 2532),
           (1179, 2556), (1284, 2778), (1290, 2796), (1080, 2556), (720, 1280), (720, 1440), (720, 1520), (720, 1560),
           (720, 1600), (1080, 1920), (1080, 2160), (1080, 2220), (1080, 2280), (1080, 2340), (1080, 2400),
           (1080, 2408), (1440, 2560), (1440, 2960), (1440, 3040), (1440, 3200), (768, 1366), (800, 1280),
           (900, 1440), (1600, 2560), (1800, 2880)}

_rx = lambda *p: re.compile("|".join(p), re.I)
SHOT_NAME = _rx(r"^screenshot", r"^screen shot", r"^scr_?\d{8}", r"^capture\d")
REC_NAME = _rx(r"^screen_?record", r"^rpreplay", r"^screen recording", r"^record_\d{8}")
WA_NAME = _rx(r"^(img|vid|aud|ptt|doc|stk)-\d{8}-wa\d+", r"-wa\d{4}\b")
FB_NAME = _rx(r"^fb_img_\d+", r"^received_\d+", r"^\d{6,}_\d{6,}_\d{6,}_[no]\.(jpe?g|mp4)$", r"^10000000_\d+_\d+_n\.mp4$")
WEB_NAME = _rx(r"^images(-\d+)?\.(jpe?g|png)$", r"^download(\s?\(\d+\))?\.", r"^unnamed", r"^motivational",
               r"^whatsapp image", r"^whatsapp video", r"^telegram", r"^snapchat-\d+")
DOC_NAME = _rx(r"^new doc \d{4}", r"^docs?_\d+", r"^camscanner", r"^adobe scan", r"^scanned", r"^scan[_ \-]?\d",
               r"^doc\d{8}", r"_scan\.", r"^receipt", r"^invoice")


def classify(name, kind, fmt, width, height, camera):
    n = name.lower()
    if REC_NAME.search(n):
        return RECORDINGS, "screen recording (name)", False
    if SHOT_NAME.search(n):
        return SCREENSHOTS, "screenshot (name)", False
    if DOC_NAME.search(n):
        return DOCUMENTS, "scanner app (name)", False
    if WA_NAME.search(n):
        # On this library WhatsApp files are mostly real photos of friends and events, not memes:
        # they stay with their day, and Claude sorts out the memes.
        return None, "WhatsApp", True
    if FB_NAME.search(n):
        return FORWARDS, "Facebook/Messenger (name)", False
    if WEB_NAME.search(n):
        return FORWARDS, "web download (name)", False
    if kind != "image" or camera:
        return None, "", False                                    # videos and camera photos: events
    if fmt in ("webp", "gif"):
        return FORWARDS, f"{fmt.upper()} without camera data", False
    if width and height and max(width, height) < 400:
        return FORWARDS, "tiny image without camera data", False
    wh = (min(width or 0, height or 0), max(width or 0, height or 0))
    if fmt == "png":
        # iPhone screenshots are PNGs at the screen size; other PNGs are less sure.
        return SCREENSHOTS, "PNG without camera data", wh not in SCREENS
    # JPEGs at a screen size were mostly webcam shots on real data: not a rule, only a flag.
    return None, "no camera data", True                           # an event, but Claude should look (1.5)


PAPER = 0.8


def paper_score(content_hash):
    """Share of bright, colourless pixels in the thumbnail. Photos of documents score >= PAPER."""
    with Image.open(cache_paths(content_hash)[0]) as im:      # closed now: Windows can't delete an open file
        a = np.asarray(im.convert("RGB"), np.float32) / 255
    mx, mn = a.max(2), a.min(2)
    return float(((mx > 0.6) & ((mx - mn) / np.maximum(mx, 1e-3) < 0.12)).mean())


def paper_scores(db, hashes, progress=None):
    """{content_hash: score}, computed once per hash and cached in the look table."""
    have = {}
    hs = list(hashes)
    for k in range(0, len(hs), 900):
        chunk = hs[k:k + 900]
        have.update(db.execute(f"SELECT content_hash, paper FROM look WHERE content_hash IN ({','.join('?' * len(chunk))})",
                               chunk).fetchall())
    todo = [h for h in hs if h not in have]
    rows = []
    for n, h in enumerate(todo, 1):
        try:
            rows.append((h, paper_score(h)))
        except Exception:
            rows.append((h, None))                                # no thumbnail yet: try next time
        if progress and n % 2000 == 0:
            progress(n, len(todo))
    with db:
        db.executemany("INSERT OR REPLACE INTO look(content_hash, paper) VALUES (?, ?)", [r for r in rows if r[1] is not None])
    have.update(rows)
    return have
