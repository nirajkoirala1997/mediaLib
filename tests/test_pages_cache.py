"""server.cached_page: /api/albums, /api/people, /api/folders, /api/places and /api/organised are reused until the library changes."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from photolib import people, server


class PagesCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        con = sqlite3.connect(str(Path(self.tmp.name) / "library.db"), check_same_thread=False)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE t (x)")
        con.commit()
        self.con = con
        self.addCleanup(con.close)
        server._local.con = con
        self.addCleanup(server._local.__dict__.pop, "con", None)
        server._PAGES.clear()
        self.addCleanup(server._PAGES.clear)
        self.builds = 0

    def build(self):
        self.builds += 1
        return [{"n": self.con.execute("SELECT count(*) FROM t").fetchone()[0]}]

    def test_reused_until_a_write(self):
        self.assertEqual(server.cached_page("albums", self.build), [{"n": 0}])
        self.assertEqual(server.cached_page("albums", self.build), [{"n": 0}])
        self.assertEqual(self.builds, 1)
        self.con.execute("INSERT INTO t VALUES (1)")
        self.con.commit()
        self.assertEqual(server.cached_page("albums", self.build), [{"n": 1}])
        self.assertEqual(self.builds, 2)

    def test_pages_are_separate(self):
        server.cached_page("albums", self.build)
        server.cached_page("people", self.build)
        self.assertEqual(self.builds, 2)

    def test_background_refresh_counts(self):
        """People suggestions are swapped in memory, with no write: the page must be built again."""
        old = people._cache.get("val")
        self.addCleanup(people._cache.__setitem__, "val", old)
        server.cached_page("people", self.build)
        people._cache["val"] = ({}, [])
        server.cached_page("people", self.build)
        self.assertEqual(self.builds, 2)

    def test_in_memory_database_never_cached(self):
        mem = sqlite3.connect(":memory:")
        self.addCleanup(mem.close)
        server._local.con = mem
        bump = lambda: setattr(self, "builds", self.builds + 1)
        server.cached_page("albums", bump)
        server.cached_page("albums", bump)
        self.assertEqual(self.builds, 2)

    def test_folders_cached_but_empty_folders_always_fresh(self):
        """/api/folders: the database part is cached; a folder made on disk shows at once; callers can't
        change the cached copy."""
        vol = Path(self.tmp.name) / "vol"
        (vol / "Photos" / "a").mkdir(parents=True)
        db_part = lambda: (self.build(), {"Photos/a": {"n": 3}})[1]
        with mock.patch.object(server, "VOLUME", vol), mock.patch.object(server.organize, "LIB", "Photos"), \
                mock.patch.object(server, "_folders_from_db", db_part):
            first = server.folders()
            self.assertEqual(first["Photos/a"], {"n": 3})
            first["junk"] = 1
            (vol / "Photos" / "new").mkdir()
            second = server.folders()
            self.assertEqual(self.builds, 1)
            self.assertNotIn("junk", second)
            self.assertEqual(second["Photos/new"]["n"], 0)
            self.assertEqual(second["Photos/a"], {"n": 3})        # a folder the database knows keeps its counts

    def test_places_and_organised_cached_but_disk_parts_fresh(self):
        """Places: the "place names installed" flag is asked each time. Organised: so is the empty-folder count."""
        from photolib import cleanup, dupes, geo, occasion_score, places, review, similar
        geo_on, empties = [False], [[]]
        with mock.patch.object(places, "summary", lambda db: (self.build(), {"count": 5, "geo": "stale"})[1]), \
                mock.patch.object(geo, "available", lambda: geo_on[0]), \
                mock.patch.object(review, "tree", lambda db: (self.build(), {"p": [], "n": 0})[1]), \
                mock.patch.object(dupes, "summary", lambda db: {}), \
                mock.patch.object(review, "similar_counts", lambda db: {}), \
                mock.patch.object(similar, "open_sets", lambda db: [[], []]), \
                mock.patch.object(occasion_score, "open_count", lambda db: 3), \
                mock.patch.object(cleanup, "empty_folders", lambda db: empties[0]):
            self.assertEqual(server.places_page(), {"count": 5, "geo": False})
            self.assertEqual(server.organised_page()["empty"], 0)
            geo_on[0], empties[0] = True, [{"path": "Photos/x", "litter": 0}]
            self.assertEqual(server.places_page(), {"count": 5, "geo": True})
            self.assertEqual(server.organised_page(), {"p": [], "n": 0, "dupes": {}, "similar": {},
                                                       "similar_all": 2, "occasions": 3, "empty": 1})
            self.assertEqual(self.builds, 2)                      # each built once


if __name__ == "__main__":
    unittest.main()
