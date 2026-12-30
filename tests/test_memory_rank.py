"""Synthetic people, dates, and events. No model or photo library required."""
import datetime
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from photolib import db, memories, memory_rank as rank, people, stories
from test_memories import REF, StoryLib, _ms


class Ranking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = db.connect(Path(tmp.name) / "scratch.db")
        self.addCleanup(self.db.close)
        self.lib = StoryLib(self.db)
        with self.db:
            self.db.executemany("INSERT INTO person(id, name, auto) VALUES (?, ?, ?)",
                                [(1, "A", 0), (2, "B", 0), (3, "C", 0), (4, "Unnamed 1", 1)])

    def add_event(self, pid, person, count=6):
        start = datetime.datetime(2020 + pid, 5, 14, 8)
        with self.db:
            self.db.execute("""INSERT INTO proposal(id,key,kind,path,name,t0,t1,status,created)
                            VALUES (?,?,'event',?,?,?,?,'approved',1)""",
                            (pid, f"ev:{pid}", str(pid), str(pid), _ms(start.year, 5, 14), _ms(start.year, 5, 14)))
            for k in range(count):
                mid = self.lib.add(start + datetime.timedelta(hours=2*k))
                if person:
                    self.lib.face(mid, person)
                self.db.execute("INSERT INTO proposal_item(media_id,proposal_id,status) VALUES (?,?,'approved')",
                                (mid, pid))

    def get(self):
        return memories.memories(self.db, today=REF, clip_index=None)

    def test_levels_and_overrides(self):
        for level, values in [(4, ("Partner", "Mother", "Father", "Brother", "Sister", "Child")),
                              (3, ("Grandparent", "Relative")), (2, ("Friend", "Colleague", "Other", None))]:
            for rel in values:
                self.assertEqual(rank.priority(rel, "Normal"), level)
                self.assertEqual(rank.priority(rel, "Close"), 4)
                self.assertEqual(rank.priority(rel, "Show less"), 1)

    def test_self_scenes_unnamed_and_rejected(self):
        people.set_preferences(self.db, 1, {"relation": "Me"})
        self.add_event(1, 1)
        self.add_event(2, 4)
        self.lib.face(1000, 4)
        self.lib.face(1001, None, "rejected")
        self.lib.face(1002, None, "ours")
        scores = rank.photo_scores(self.db, rank.preferences(self.db))
        level = lambda i: rank.event(scores, [f"{i:064x}"], 0)
        self.assertEqual(level(1001), rank.event(scores, ["landscape"], 0))
        self.assertEqual(int(level(1000)), rank.RARE)
        self.assertEqual(int(level(1002)), rank.RARE)
        self.assertLess(level(1006), level(1001))

    def test_coverage_and_favourites(self):
        scores = {"a": 4, "b": 4, "c": 3}
        score = lambda s, f=0: rank.event(scores, s, f)
        self.assertGreater(score("ab"), score("ac"))
        self.assertGreater(score("ac", 1), score("ac"))
        self.assertGreater(score("ac"), score("c", 1))

    def test_legacy_order_stars_and_mute(self):
        for pid in range(1, 5):
            self.add_event(pid, pid)
        ids = lambda key: [c["id"] for c in self.get()[key]]
        before = self.get()
        self.assertEqual(ids("events"), [4, 3, 2, 1])
        people.set_preferences(self.db, 3, {"closeness": "Normal"})
        self.assertEqual(before, self.get())
        people.set_preferences(self.db, 1, {"relation": "Mother"})
        people.set_preferences(self.db, 2, {"relation": "Relative"})
        people.set_preferences(self.db, 3, {"relation": "Friend"})
        for key in ("events", "on_this_day"):
            self.assertEqual(ids(key), [1, 2, 3, 4])
        first = self.get()
        self.assertEqual(first["stories"][0]["slides"]["id"][0], 1000)
        self.assertEqual(first["stories"][0]["id"], "on_this_day:2021")
        with self.db:
            self.db.execute("UPDATE media SET rating=5 WHERE id>1005")
        stories._CACHE.clear()
        self.assertEqual([s["id"] for s in first["stories"]], [s["id"] for s in self.get()["stories"]])
        self.assertEqual(ids("events"), [1, 2, 3, 4])
        people.set_preferences(self.db, 3, {"closeness": "Close"})
        people.set_preferences(self.db, 1, {"closeness": "Show less"})
        self.assertEqual(ids("events")[:2], [3, 2])
        self.assertEqual(self.get()["stories"][0]["slides"]["id"][0], 1012)
        people.set_preferences(self.db, 3, {"mute_memories": True})
        self.assertNotIn(3, ids("events"))
        self.assertEqual(self.get()["stories"][0]["slides"]["id"][0], 1006)

    def test_person_recipe_rotates_people_at_different_frequencies(self):
        with self.db:
            for pid in (1, 2):
                for k in range(8):
                    self.lib.face(self.lib.add(datetime.datetime(2018, 1, 1 + k, pid)), pid)
        people.set_preferences(self.db, 1, {"closeness": "Close"})
        people.set_preferences(self.db, 2, {"closeness": "Show less"})
        counts = Counter()
        for day in range(60):
            plans = stories.build(self.db, REF + datetime.timedelta(days=day))
            counts.update(s["link"] for s in plans if s["kind"] == "person")
        self.assertGreater(counts["#people/1"], counts["#people/2"])
        self.assertGreater(counts["#people/2"], 0)

    def test_daily_mix_keeps_every_card_and_weights_story_frequency(self):
        cards = [{"id": i} for i in range(60)]
        scores = {i: 4 if i < 40 else 1 for i in range(60)}
        picks = set()
        counts = Counter()
        for day in range(365):
            mixed = rank.order(cards, scores, day)
            self.assertEqual(mixed, rank.order(cards, scores, day))
            self.assertCountEqual(mixed, cards)
            self.assertEqual(mixed[:4], cards[:4])
            picks.add(mixed[4]["id"])
            counts[rank.rotate([1, 2, 3, 4], day, "person", lambda i: i)[0]] += 1
        self.assertEqual(picks, set(range(40, 60)))
        self.assertGreater(counts[4], counts[3])
        self.assertGreater(counts[3], counts[2])
        self.assertGreater(counts[2], counts[1])
        self.assertGreater(counts[1], 0)
