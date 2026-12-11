"""Video capture dates: the iPhone's com.apple.quicktime.creationdate wins over creation_time (reset by iOS when it
exports a copy). Uses a temp DB only, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from photolib import db as pdb, media, scan

FILMED = "2026-12-06T14:03:30+0530"                   # 08:33:30 UTC
FILMED_MS = int(datetime(2026, 12, 6, 8, 33, 30, tzinfo=timezone.utc).timestamp() * 1000)
SENT = "2026-12-07T12:10:52.000000Z"                  # when iOS exported the "Compatible" copy
SENT_MS = int(datetime(2026, 12, 7, 12, 10, 52, tzinfo=timezone.utc).timestamp() * 1000)


class VideoTakenMs(unittest.TestCase):
    def test_apple_capture_date_wins_and_keeps_its_offset(self):
        self.assertEqual(media.video_taken_ms({"creation_time": SENT, media.APPLE_DATE: FILMED}), FILMED_MS)

    def test_creation_time_is_the_fallback(self):
        self.assertEqual(media.video_taken_ms({"creation_time": SENT}), SENT_MS)

    def test_bad_or_zero_values_are_skipped(self):
        self.assertEqual(media.video_taken_ms({media.APPLE_DATE: "garbage", "creation_time": SENT}), SENT_MS)
        self.assertEqual(media.video_taken_ms({media.APPLE_DATE: "1904-01-01T00:00:00Z", "creation_time": SENT}),
                         SENT_MS)
        self.assertIsNone(media.video_taken_ms({"creation_time": "1970-01-01T00:00:00.000000Z"}))
        self.assertIsNone(media.video_taken_ms({media.APPLE_DATE: "  ", "creation_time": None}))
        self.assertIsNone(media.video_taken_ms({}))

    @unittest.skipUnless(shutil.which(media.tool("ffmpeg")) or os.path.exists(media.tool("ffmpeg")), "no ffmpeg")
    def test_real_file_from_ffmpeg(self):
        with tempfile.TemporaryDirectory(prefix="photolib-vdate-") as d:
            p = Path(d) / "IMG_0120.mov"
            subprocess.run([media.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=red:s=64x64:d=0.5", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-movflags", "use_metadata_tags", "-metadata", f"creation_time={SENT}",
                            "-metadata", f"{media.APPLE_DATE}={FILMED}", str(p)], check=True, timeout=60)
            self.assertEqual(media.video_taken_ms(scan._video_tags(p)), FILMED_MS)
            im, meta = media._video(p)
            im.close()
            self.assertEqual(meta["taken_ms"], FILMED_MS)


class VideoDatesCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-vdates-")
        self.db_path = Path(self.tmp.name) / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)
        rows = [
            # filed by the transfer day: wrong date, folder named for 7 Dec
            (1, "Photos/organised/2026/2026-12-07 Singtam/IMG_0107 (1).mov", "a", "video", SENT_MS),
            (2, "Photos/organised/2026/2026-12-07 Singtam/copy.mov", "a", "video", SENT_MS),   # same bytes
            # wrong date but a hand-made folder: no folder note
            (3, "Photos/Travel/IMG_0200.mov", "b", "video", SENT_MS),
            # already right (within 2 min)
            (4, "Photos/organised/2026/2026-12-06 Singtam/IMG_0121.mov", "c", "video", FILMED_MS + 60_000),
            # month folder that still matches the new date
            (5, "Photos/organised/2026/2026-12 December/IMG_0300.mov", "d", "video", SENT_MS),
            # no tags at all: left alone
            (6, "Photos/organised/2026/2026-12-07 Singtam/IMG_0400.mov", "e", "video", SENT_MS),
            # in the Trash: not checked
            (7, "Photos/.photolib-trash/b1/organised/2026/2026-12-07 Singtam/IMG_0120.mov", "f", "video", SENT_MS),
            # a photo: never touched
            (8, "Photos/organised/2026/2026-12-07 Singtam/IMG_0500.heic", "g", "image", SENT_MS),
            # no date yet: gets one
            (9, "Photos/Inbox/IMG_0600.mov", "h", "video", None),
            # trip folder named for its first day: the date moves within the trip, no folder note
            (10, "Photos/organised/2026/2026-12-05 Sikkim trip/IMG_0700.mov", "i", "video", SENT_MS),
        ]
        with self.db:
            self.db.executemany(
                "INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok) VALUES (?,?,?,?,?,?,1)",
                [(i, rel, h * 64, k, "mov" if k == "video" else "heic", t) for i, rel, h, k, t in rows])
        self.tags = {"IMG_0107 (1).mov": {"creation_time": SENT, media.APPLE_DATE: FILMED},
                     "copy.mov": {"creation_time": SENT, media.APPLE_DATE: FILMED},
                     "IMG_0200.mov": {media.APPLE_DATE: FILMED},
                     "IMG_0121.mov": {media.APPLE_DATE: FILMED},
                     "IMG_0300.mov": {media.APPLE_DATE: FILMED},
                     "IMG_0400.mov": {},
                     "IMG_0120.mov": {media.APPLE_DATE: FILMED},
                     "IMG_0500.heic": {media.APPLE_DATE: FILMED},
                     "IMG_0600.mov": {media.APPLE_DATE: FILMED},
                     "IMG_0700.mov": {media.APPLE_DATE: FILMED}}

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def _run(self, apply):
        with mock.patch.object(scan, "VOLUME", Path("/nonexistent")):
            return scan.video_dates(self.db, apply=apply, tags=lambda p: self.tags[p.name])

    def _taken(self):
        return dict(self.db.execute("SELECT id, taken_ms FROM media"))

    def test_lists_without_changing_anything(self):
        before = self._taken()
        res = self._run(apply=False)
        self.assertEqual(res["checked"], 7)              # distinct live video hashes a,b,c,d,e,h,i; not the Trash, not photos
        got = {c["rel_path"].rsplit("/", 1)[1]: c for c in res["changed"]}
        self.assertEqual(set(got), {"IMG_0107 (1).mov", "IMG_0200.mov", "IMG_0300.mov", "IMG_0600.mov",
                                    "IMG_0700.mov"})
        self.assertIsNone(got["IMG_0700.mov"]["folder"])  # trip folder: already differed from the old date
        self.assertEqual(got["IMG_0107 (1).mov"]["folder"], "Photos/organised/2026/2026-12-07 Singtam")
        self.assertIsNone(got["IMG_0200.mov"]["folder"])  # not an organised folder
        self.assertIsNone(got["IMG_0300.mov"]["folder"])  # '2026-12' still matches 6 Dec
        self.assertIsNone(got["IMG_0600.mov"]["old_ms"])
        self.assertEqual(self._taken(), before)

    def test_apply_stores_taken_ms_on_every_copy_and_nothing_else(self):
        paths = dict(self.db.execute("SELECT id, rel_path FROM media"))
        self._run(apply=True)
        t = self._taken()
        for i in (1, 2, 3, 5, 9, 10):
            self.assertEqual(t[i], FILMED_MS, i)
        self.assertEqual(t[4], FILMED_MS + 60_000)       # within tolerance: untouched
        self.assertEqual((t[6], t[7], t[8]), (SENT_MS, SENT_MS, SENT_MS))
        self.assertEqual(dict(self.db.execute("SELECT id, rel_path FROM media")), paths)   # no file moved
        self.assertEqual(self._run(apply=False)["changed"], [])                          # second run: nothing left


if __name__ == "__main__":
    unittest.main()
