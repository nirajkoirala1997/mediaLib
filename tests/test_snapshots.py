"""Snapshot rotation. Uses a temp DB and temp folder only, never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import datetime
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from photolib import db as pdb, server


def _read_meta(path: Path, key: str):
    con = sqlite3.connect(f"file:{path}?immutable=1", uri=True)
    try:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None
    finally:
        con.close()


class SnapshotRotation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-snap-")
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "library.db"
        self.snap_dir = self.root / "snapshots"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)
        self.db.execute("PRAGMA journal_mode=WAL")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def _set_marker(self, value: str):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('marker', ?)", (value,))

    def test_daily_rotation_keeps_last_7_and_preserves_past_contents(self):
        start = datetime.date(2026, 12, 1)
        for i in range(10):
            day = start + datetime.timedelta(days=i)
            self._set_marker(f"day-{i}")
            server.snapshot(self.db_path, self.snap_dir, today=day)

        dailies = sorted(p.name for p in self.snap_dir.glob("library-daily-*.db"))
        expected = [f"library-daily-{(start + datetime.timedelta(days=i)).isoformat()}.db" for i in range(3, 10)]
        self.assertEqual(dailies, expected)
        self.assertTrue((self.snap_dir / "library.db").is_file())
        self.assertEqual(list(self.snap_dir.glob("*.tmp")), [])

        # Earlier daily files kept their own historical state, and latest matches day-9.
        self.assertEqual(_read_meta(self.snap_dir / "library.db", "marker"), "day-9")
        self.assertEqual(_read_meta(self.snap_dir / expected[0], "marker"), "day-3")
        self.assertEqual(_read_meta(self.snap_dir / expected[-1], "marker"), "day-9")

    def test_same_day_updates_latest_daily_and_weekly(self):
        day = datetime.date(2026, 12, 1)  # ISO 2026-W49
        self._set_marker("morning")
        server.snapshot(self.db_path, self.snap_dir, today=day)
        self.assertEqual(_read_meta(self.snap_dir / "library-daily-2026-12-01.db", "marker"), "morning")
        self.assertEqual(_read_meta(self.snap_dir / "library-weekly-2026-W49.db", "marker"), "morning")

        self._set_marker("evening")
        server.snapshot(self.db_path, self.snap_dir, today=day)
        self.assertEqual(_read_meta(self.snap_dir / "library.db", "marker"), "evening")
        self.assertEqual(_read_meta(self.snap_dir / "library-daily-2026-12-01.db", "marker"), "evening")
        self.assertEqual(_read_meta(self.snap_dir / "library-weekly-2026-W49.db", "marker"), "evening")

    def test_weekly_rotation_keeps_last_4_across_year_boundary(self):
        # 2025-12-22 -> 2025-W52; 2025-12-29 & 2025-12-31 -> 2026-W01; then 2026-W02..W05
        dates = [
            (datetime.date(2025, 12, 22), "w52"),
            (datetime.date(2025, 12, 29), "w01-mon"),
            (datetime.date(2025, 12, 31), "w01-wed"),
            (datetime.date(2026, 1, 5), "w02"),
            (datetime.date(2026, 1, 12), "w03"),
            (datetime.date(2026, 1, 19), "w04"),
            (datetime.date(2026, 1, 26), "w05"),
        ]
        for day, tag in dates:
            self._set_marker(tag)
            server.snapshot(self.db_path, self.snap_dir, today=day)

        weeklies = sorted(p.name for p in self.snap_dir.glob("library-weekly-*.db"))
        self.assertEqual(weeklies, [
            "library-weekly-2026-W02.db",
            "library-weekly-2026-W03.db",
            "library-weekly-2026-W04.db",
            "library-weekly-2026-W05.db",
        ])
        self.assertEqual(_read_meta(self.snap_dir / "library-weekly-2026-W02.db", "marker"), "w02")
        self.assertEqual(_read_meta(self.snap_dir / "library-weekly-2026-W05.db", "marker"), "w05")

    def test_unrelated_and_invalid_entries_are_untouched(self):
        self.snap_dir.mkdir(parents=True)
        keep_files = [
            self.snap_dir / "notes.txt",
            self.snap_dir / "library-daily-2026-02-30.db",
            self.snap_dir / "library-weekly-2026-W99.db",
        ]
        for p in keep_files:
            p.write_text("keep")
        (self.snap_dir / "subdir").mkdir()

        for i in range(9):
            self._set_marker(f"d-{i}")
            server.snapshot(self.db_path, self.snap_dir, today=datetime.date(2026, 5, 1) + datetime.timedelta(days=i))

        for p in keep_files:
            self.assertTrue(p.is_file(), f"{p.name} should not be removed")
        self.assertTrue((self.snap_dir / "subdir").is_dir())

    def test_copy_fallback_when_hardlink_unavailable(self):
        self._set_marker("copied")
        with mock.patch("photolib.server.os.link", side_effect=OSError("EXDEV")):
            server.snapshot(self.db_path, self.snap_dir, today=datetime.date(2026, 12, 1))
        self.assertEqual(_read_meta(self.snap_dir / "library-daily-2026-12-01.db", "marker"), "copied")
        self.assertEqual(_read_meta(self.snap_dir / "library-weekly-2026-W49.db", "marker"), "copied")


if __name__ == "__main__":
    unittest.main()
