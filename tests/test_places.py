"""Places (P2.1). Temp DB only, no files touched (uses the GeoNames data in geo/, like test_group)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import legacy_config  # noqa: F401  (folder settings these tests use)

from photolib import auto, db as pdb, geo, places, server
from photolib.organize import HIDDEN, LIB, TRASH

KATHMANDU = (27.7172, 85.3240)
GANGTOK = (27.3314, 88.6138)
HAS_GEO = geo.available()


class Fixture(unittest.TestCase):
    """A temp DB with add() and named(); no tests of its own."""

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



class PlaceNames(Fixture):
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


FAKE = {KATHMANDU: ("Kathmandu", "Bagmati Province", "Nepal"), (27.75, 85.32): ("near Kathmandu", "Bagmati Province", "Nepal"),
        GANGTOK: ("Gangtok", "Sikkim", "India"), (-17.0, 179.9): ("Lautoka", "Western", "Fiji"),
        (-17.0, -179.9): (None, "Eastern", "Fiji")}


def fake_name(lat, lon):
    p, s, c = FAKE[(lat, lon)]
    return {"place": p, "state": s, "country": c, "km": 1}


class Api(Fixture):
    """/api/places and /api/places/items, through the server's own timeline() on the temp DB."""

    def setUp(self):
        super().setUp()
        self.ids = {}
        for name, pos, folder in [("ktm1", KATHMANDU, f"{LIB}/a"), ("ktm2", KATHMANDU, f"{LIB}/b"),
                                  ("near", (27.75, 85.32), f"{LIB}/a"), ("gtk", GANGTOK, f"{LIB}/a"),
                                  ("west", (-17.0, 179.9), f"{LIB}/a"), ("east", (-17.0, -179.9), f"{LIB}/a"),
                                  ("hidden", KATHMANDU, f"{HIDDEN}/x"), ("trashed", KATHMANDU, f"{TRASH}/x"),
                                  ("nogps", None, f"{LIB}/a")]:
            self.add(pos, folder=folder, h=name)
            self.ids[name] = self.n
        with self.db:                                    # ktm1 is a Live Photo: its video never shows on its own
            self.add(KATHMANDU, h="ktm1-video")
            self.ids["ktm1-video"] = self.n
            self.db.execute("UPDATE media SET kind = 'video', live_pair_id = ? WHERE id = ?", (self.ids["ktm1"], self.n))
            self.db.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (self.n, self.ids["ktm1"]))
            self.db.execute("UPDATE media SET taken_ms = id * 1000")
        with mock.patch.object(geo, "available", return_value=True), mock.patch.object(geo, "name", fake_name):
            places.index(self.db)
        self.p = mock.patch.object(server, "db", lambda: self.db)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def items(self, **q):
        extra, args = places.items_filter({k: [str(v)] for k, v in q.items()})
        return set(server.timeline(extra=extra, args=args)["h"])

    def test_summary_cards_and_points(self):
        s = places.summary(self.db)
        self.assertEqual(s["count"], 6)
        self.assertEqual(set(s["points"]["h"]), {"ktm1", "ktm2", "near", "gtk", "west", "east"})
        nepal = next(c for c in s["countries"] if c["country"] == "Nepal")
        self.assertEqual((nepal["count"], nepal["t0"], nepal["t1"]), (3, 1, 3))
        self.assertIn(nepal["cover"], {"ktm1", "ktm2", "near"})
        self.assertEqual(s["countries"][0]["country"], "Nepal")             # biggest first
        ktm = next(c for c in s["cities"] if c["city"] == "Kathmandu")     # "near Kathmandu" counts as Kathmandu
        self.assertEqual((ktm["count"], ktm["state"]), (3, "Bagmati Province"))
        self.assertAlmostEqual(ktm["lat"], (2 * KATHMANDU[0] + 27.75) / 3, places=3)
        self.assertNotIn(None, [c["city"] for c in s["cities"]])          # only a state known: no city card
        self.assertEqual(next(c for c in s["countries"] if c["country"] == "Fiji")["count"], 2)

    def test_items_by_place(self):
        self.assertEqual(self.items(country="Nepal"), {"ktm1", "ktm2", "near"})
        self.assertEqual(self.items(country="Nepal", state="Bagmati Province", city="Kathmandu"),
                         {"ktm1", "ktm2", "near"})
        self.assertEqual(self.items(country="India", city="Kathmandu"), set())
        cols = server.timeline(*(), **dict(zip(("extra", "args"), places.items_filter({"country": ["India"]}))))
        self.assertEqual(set(cols), {"id", "h", "t", "v", "d", "ok", "l", "f", "r", "ro"})   # /api/timeline shape
        self.assertEqual(cols["l"], [0])

    def test_items_in_a_box_and_across_the_180_line(self):
        self.assertEqual(self.items(min_lat=27, max_lat=28, min_lon=85, max_lon=86), {"ktm1", "ktm2", "near"})
        self.assertEqual(self.items(min_lat=-18, max_lat=-16, min_lon=179, max_lon=-179), {"west", "east"})
        self.assertEqual(self.items(min_lat=-18, max_lat=-16, min_lon=-179, max_lon=179), set())
        for bad in ({}, {"min_lat": ["x"], "max_lat": ["1"], "min_lon": ["1"], "max_lon": ["1"]},
                    {"min_lat": ["2"], "max_lat": ["1"], "min_lon": ["1"], "max_lon": ["1"]},
                    {"min_lat": ["nan"], "max_lat": ["1"], "min_lon": ["1"], "max_lon": ["1"]}):
            with self.assertRaises(ValueError):
                places.items_filter(bad)

    def test_hidden_trashed_and_live_videos_never_appear(self):
        s = places.summary(self.db)
        every = set(s["points"]["h"]) | self.items(country="Nepal") | self.items(min_lat=-90, max_lat=90,
                                                                                   min_lon=-180, max_lon=180)
        every |= {h for c in s["countries"] + s["cities"] for h in c["pool"]}
        self.assertFalse(every & {"hidden", "trashed", "ktm1-video", "nogps"})

    def test_cached_and_open_to_phones(self):
        for path in ("/api/places", "/api/places/items"):
            self.assertTrue(server.REUSABLE_JSON.match(path), path)         # gzip + ETag/304
            self.assertTrue(server.PHONE_GET.match(path), path)             # Guest and Admin phones


class PlaceAlbums(Api):
    def setUp(self):
        super().setUp()
        self.m = mock.patch.object(places, "ALBUM_MIN", 2)
        self.m.start()

    def tearDown(self):
        self.m.stop()
        super().tearDown()

    def test_slugs_are_stable_and_unique(self):
        self.assertEqual(places.slug("India", "Sikkim", "Gangtok"), "place-india-sikkim-gangtok")
        self.assertNotEqual(places.slug("India", "Bihar", "Aurangabad"), places.slug("India", "Maharashtra", "Aurangabad"))
        self.assertEqual(places.slug("Côte d'Ivoire", "", "Abidjan"), "place-cote-d-ivoire-abidjan")
        self.assertTrue(places.SLUG.match(places.slug("Côte d'Ivoire", "", "Abidjan")))

    def test_only_cities_with_enough_photos(self):
        cards = places.albums(self.db)
        self.assertEqual([c["id"] for c in cards], ["place-nepal-bagmati-province-kathmandu"])
        c = cards[0]
        self.assertEqual((c["name"], c["n"], c["smart"], c["auto"], c["t0"], c["t1"]),
                         ("Kathmandu", 3, "place", True, 1, 3))
        self.assertIn(c["cover"], {"ktm1", "ktm2", "near"})
        self.assertIn("covers", c)                       # smart_meta.enrich ran
        with mock.patch.object(places, "ALBUM_MIN", 4):
            self.assertEqual(places.albums(self.db), [])

    def test_cards_follow_library_changes(self):
        self.assertEqual(places.albums(self.db)[0]["n"], 3)
        with self.db:                                    # hide one: the card must not come from the cache
            self.db.execute("UPDATE media SET rel_path = ? WHERE id = ?", (f"{HIDDEN}/x/n.jpg", self.ids["near"]))
        self.assertEqual(places.albums(self.db)[0]["n"], 2)
        places.albums(self.db)[0]["n"] = 99              # callers get copies
        self.assertEqual(places.albums(self.db)[0]["n"], 2)

    def test_album_photos_and_unknown_id(self):
        meta, extra, args = places.album(self.db, "place-nepal-bagmati-province-kathmandu")
        self.assertEqual((meta["name"], meta["n"]), ("Kathmandu", 3))
        self.assertEqual(set(server.timeline(extra=extra, args=args)["h"]), {"ktm1", "ktm2", "near"})
        with self.assertRaises(LookupError):
            places.album(self.db, "place-india-sikkim-gangtok")          # one photo: no album

    def test_routes_reach_place_albums(self):
        aid = "/api/albums/place-nepal-bagmati-province-kathmandu"
        self.assertTrue(server.PHONE_GET.match(aid))
        self.assertTrue(server.REUSABLE_JSON.match(aid))
        js = (server.WEB / "photos.js").read_text()
        self.assertIn("place-[a-z0-9-]+|", js)          # route() opens #albums/place-…


class TripStops(Fixture):
    def setUp(self):
        super().setUp()
        trip = [("a", KATHMANDU), ("b", (27.75, 85.32)), ("c", None), ("d", GANGTOK), ("e", GANGTOK), ("f", KATHMANDU)]
        for k, (h, pos) in enumerate(trip):
            self.add(pos, h=h)
            with self.db:
                self.db.execute("UPDATE media SET taken_ms = ? WHERE content_hash = ?", ((k + 1) * 1000, h))
        with mock.patch.object(geo, "available", return_value=True), mock.patch.object(geo, "name", fake_name):
            places.index(self.db)

    def test_runs_at_one_place_merge_in_time_order(self):
        got = places.stops(self.db, ["a", "b", "c", "d", "e", "f"])
        # "near Kathmandu" is Kathmandu; c has no place and doesn't break the run; a return trip is a new stop
        self.assertEqual([(s["place"], s["count"], s["t"], s["cover_h"]) for s in got],
                         [("Kathmandu", 2, 1, "a"), ("Gangtok", 2, 4, "d"), ("Kathmandu", 1, 6, "f")])
        self.assertAlmostEqual(got[0]["lat"], (KATHMANDU[0] + 27.75) / 2, places=4)
        self.assertEqual(set(got[0]), {"lat", "lon", "place", "t", "cover_h", "count"})

    def test_one_place_is_not_a_route(self):
        self.assertEqual(places.stops(self.db, ["a", "b", "c"]), [])
        self.assertEqual(places.stops(self.db, []), [])

    def test_the_memory_page_carries_the_route(self):
        from photolib import memories
        with self.db:
            self.db.execute("INSERT INTO proposal (id, key, kind, path, name, t0, t1, status, created) "
                            "VALUES (1, 'trip:x', 'trip', 'x/Trip', 'Trip', 1000, 6000, 'proposed', 0)")
            self.db.executemany("INSERT INTO proposal_item (proposal_id, media_id, status) VALUES (1, ?, 'proposed')",
                                [(i,) for i in range(1, 7)])
        ev = memories.memories(self.db, event_id=1, clip_index=None)["event"]
        self.assertEqual([s["place"] for s in ev["route"]], ["Kathmandu", "Gangtok", "Kathmandu"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
