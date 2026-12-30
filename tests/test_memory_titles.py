"""P5.4 display titles and isolation between phone and desktop responses."""
import datetime
import json
import tempfile
import unittest
from pathlib import Path

from photolib import db, memories, memory_titles, people
from test_memories import H, REF, StoryLib, _ms


class Titles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = db.connect(Path(tmp.name) / "titles.db")
        self.addCleanup(self.db.close)
        self.lib = StoryLib(self.db)
        with self.db:
            self.db.executemany("INSERT INTO person(id,name,relation) VALUES (?,?,?)",
                                [(1, "Amal", "Father"), (2, "Mira", "Mother"), (3, "Sam", "Me"),
                                 (4, "Tara", "Sister"), (5, "Lee", None), (6, "Noor", "Grandparent")])
            self.db.execute("""INSERT INTO proposal(id,key,kind,path,name,t0,t1,status,created)
                VALUES(1,'a','event','Outing','Lunch',?,?,'approved',1)""", (_ms(2023, 6, 1), _ms(2023, 6, 1)))

    def photo(self, *persons, year=2023):
        with self.db:
            mid = self.lib.add(datetime.datetime(year, 6, 1, self.lib.next - 1000))
            for pid in persons:
                self.lib.face(mid, pid)
            self.db.execute("INSERT INTO proposal_item(media_id,proposal_id,status) VALUES (?,1,'approved')", (mid,))
        return H(mid)

    def get(self, relations=True, event=None):
        return memories.memories(self.db, REF, event_id=event, clip_index=None, relations=relations)

    def test_card_detail_and_original(self):
        for _ in range(3):
            self.photo(1, 2)
        card = self.get()["events"][0]
        self.assertEqual(card["title"], "With Mom and Dad")
        self.assertEqual(card["name"], "Lunch")
        self.assertEqual(self.get(event=1)["event"]["title"], card["title"])
        self.assertEqual(self.get(False, 1)["event"]["title"], "With Amal & Mira")
        self.assertEqual(self.db.execute("SELECT name FROM proposal").fetchone()[0], "Lunch")

    def test_shared_plan_is_private_and_reacts_to_changes(self):
        for year in range(2015, 2023):
            self.photo(3, 4, year=year)
        def together(relations):
            return next(s for s in self.get(relations)["stories"] if s["kind"] == "together")
        local = together(True)
        self.assertEqual(local["title"], "You and your sister through the years")
        self.assertNotIn("sister", local["album_name"])
        self.assertEqual(together(False)["title"], "With Sam & Tara")
        self.assertNotIn("sister", json.dumps(self.get(False)))
        self.assertEqual(together(True), local)
        people.set_preferences(self.db, 4, {"relation": None})
        self.assertEqual(together(True)["title"], "You and Tara through the years")
        people.rename(self.db, 4, "Asha")
        self.assertEqual(together(True)["title"], "You and Asha through the years")

    def test_generations_require_explicit_roles_in_the_same_photo(self):
        mix = [self.photo(1, 3, 6), self.photo(1, 3, 5), self.photo(1, 3)]
        titles = memory_titles.Titles(self.db, True)
        self.assertEqual(titles.title(mix[:1]), "Three generations together")
        self.assertEqual(titles.title(mix), "You and Dad")
        self.assertNotIn("generation", memory_titles.Titles(self.db, False).title(mix[:1]))

    def test_hidden_muted_unnamed_and_rejected_faces(self):
        h = self.photo(1, 2, 3, 4, 5)
        with self.db:
            self.db.execute("UPDATE person SET auto=1 WHERE id=1")
            self.db.execute("UPDATE person SET hidden=1 WHERE id=2")
            self.db.execute("UPDATE person SET mute_memories=1 WHERE id=3")
            self.db.execute("UPDATE face SET source='rejected' WHERE person_id=4")
        self.assertEqual(memory_titles.Titles(self.db, True).title([h]), "With Lee")
        people.hide(self.db, 5)
        self.assertIsNone(memory_titles.Titles(self.db, True).title([h]))

    def test_unrelated_group_is_not_called_family(self):
        for year in range(2014, 2022):
            self.photo(1, 2, 5, year=year)
        guest = self.get(False)
        self.assertNotIn("Family moments", json.dumps(guest))
        self.assertNotIn("Mom", json.dumps(guest))

    def test_no_joint_title_for_separate_portraits_or_a_cameo(self):
        a, b = self.photo(1), self.photo(2)
        other = self.photo()
        titles = memory_titles.Titles(self.db, True)
        self.assertEqual(titles.title([a, b]), "With Dad")
        self.assertIsNone(titles.title([a, b, other]))
        self.assertIsNone(titles.title([]))
