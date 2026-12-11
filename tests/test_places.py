"""Places (P2.1). Temp DB only, no files touched (uses the GeoNames data in geo/, like test_group)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import legacy_config  # noqa: F401  (folder settings these tests use)

from photolib import auto, db as pdb, geo, places
from photolib.organize import HIDDEN, LIB, TRASH

KATHMANDU = (27.7172, 85.3240)
GANGTOK = (27.3314, 88.6138)
HAS_GEO = geo.available()


class PlaceNames(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.assertNotEqual(os.path.realpath(self.path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.path)
        self.n = 0

    def tearDown(self):
        self.db.close()
        for s in ("", "-wal", "-shm"):
            if os.path.exists(self.path + s):
                os.unlink(self.path + s)

    def add(self, pos, folder=f"{LIB}/2024", h=None):
        self.n += 1
        with self.db:
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, lat, lon) VALUES (?,?,?,?,?,?)",
                            (self.n, f"{folder}/IMG_{self.n:05d}.jpg", h or f"h{self.n}", "image",
                             pos[0] if pos else None, pos[1] if pos else None))
        return f"h{self.n}" if h is None else h

    def named(self):
        return {r[0]: (r[1], r[2], r[3]) for r in self.db.execute("SELECT content_hash, place, state, country FROM media_geo")}

    @unittest.skipUnless(HAS_GEO, "GeoNames data not installed")
    def test_names_visible_geotagged_items_once(self):
        k = self.add(KATHMANDU)
        g = self.add(GANGTOK)
        self.add(None)                                   # no GPS
        self.add((0.0, 0.0))                             # "no position" written as 0, 0
        hid = self.add(KATHMANDU, folder=f"{HIDDEN}/x")
        gone = self.add(KATHMANDU, folder=f"{TRASH}/x")
        steps = []
        self.assertEqual(places.index(self.db, step=lambda d, t: steps.append((d, t))), 2)
        got = self.named()
        self.assertEqual(set(got), {k, g})
        self.assertEqual(got[k], ("Kathmandu", "Bagmati Province", "Nepal"))
        self.assertEqual(got[g][2], "India")
        self.assertNotIn(hid, got)
        self.assertNotIn(gone, got)
        self.assertEqual(steps[-1], (2, 2))
        self.assertEqual(places.index(self.db), 0)       # a rerun does nothing

    @unittest.skipUnless(HAS_GEO, "GeoNames data not installed")
    def test_a_changed_position_is_named_again(self):
        h = self.add(KATHMANDU)
        places.index(self.db)
        with self.db:
            self.db.execute("UPDATE media SET lat = ?, lon = ?", GANGTOK)
        self.assertEqual(places.index(self.db), 1)
        self.assertEqual(self.named()[h][2], "India")

    @unittest.skipUnless(HAS_GEO, "GeoNames data not installed")
    def test_copies_of_one_photo_are_one_row_and_one_spot_is_one_lookup(self):
        self.add(KATHMANDU, h="same")
        self.add(KATHMANDU, folder=f"{LIB}/other", h="same")
        self.add((KATHMANDU[0] + 0.0001, KATHMANDU[1]))   # ~10 m away: same rounded spot
        with mock.patch.object(geo, "name", wraps=geo.name) as name:
            self.assertEqual(places.index(self.db), 2)
        self.assertEqual(name.call_count, 1)

    def test_stop_keeps_what_is_written(self):
        for _ in range(3):
            self.add(KATHMANDU)
        with mock.patch.object(geo, "available", return_value=True), \
                mock.patch.object(geo, "name", return_value={"place": "P", "state": "S", "country": "C", "km": 1}), \
                mock.patch.object(places, "BATCH", 2):
            calls = iter([False, True])
            self.assertEqual(places.index(self.db, stop=lambda: next(calls)), 2)
        self.assertEqual(len(self.named()), 2)

    def test_without_geonames_nothing_and_no_error(self):
        self.add(KATHMANDU)
        with tempfile.TemporaryDirectory() as empty, mock.patch.object(geo, "GEO", Path(empty)), \
                mock.patch.object(geo, "_idx", None):
            self.assertEqual(places.index(self.db), 0)
            self.assertNotIn("place_index", auto.index_stages())
        self.assertEqual(self.named(), {})

    def test_place_index_is_a_stage_when_geonames_is_there(self):
        with mock.patch.object(geo, "available", return_value=True):
            self.assertEqual(auto.index_stages()[0], "place_index")


if __name__ == "__main__":
    unittest.main(verbosity=2)
