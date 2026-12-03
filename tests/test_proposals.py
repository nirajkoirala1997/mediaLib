"""proposal storage. Uses a temp DB only: nothing here touches files or the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import sqlite3
import tempfile
import unittest

from photolib import db as pdb, proposals as P


def groups(day_items, trip=None):
    """day_items: {day: [media ids]} -> one event per day, optionally inside a trip."""
    out = []
    if trip:
        out.append({"key": f"trip:{trip}", "kind": "trip", "path": f"2024/{trip}", "name": trip})
    for day, ids in day_items.items():
        out.append({"key": f"event:{day}", "kind": "event", "path": f"2024/{day} Home", "place": "Home",
                    "t0": 1, "t1": 2, "parent": f"trip:{trip}" if trip else None,
                    "items": [(i, "same day") for i in ids]})
    return out


class Proposals(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.assertNotEqual(os.path.realpath(self.path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.path)
        with self.db:
            self.db.executemany("INSERT INTO media(id, rel_path) VALUES (?, ?)",
                                [(i, f"Photos/dump/IMG_{i}.jpg") for i in range(1, 21)])
            self.db.execute("UPDATE media SET rel_path = 'Photos/.photolib-trash/b1/dump/IMG_20.jpg' WHERE id = 20")

    def tearDown(self):
        self.db.close()
        for s in ("", "-wal", "-shm"):
            if os.path.exists(self.path + s):
                os.unlink(self.path + s)

    def dump(self):
        return (self.db.execute("SELECT * FROM proposal ORDER BY id").fetchall(),
                self.db.execute("SELECT * FROM proposal_item ORDER BY media_id").fetchall())

    def approved(self):
        return ([tuple(r) for r in self.db.execute("SELECT * FROM proposal WHERE status='approved' ORDER BY id")],
                [tuple(r) for r in self.db.execute("SELECT * FROM proposal_item WHERE status='approved' ORDER BY media_id")])

    def approve(self, key):
        with self.db:
            pid = self.db.execute("SELECT id FROM proposal WHERE key=? AND status='proposed'", (key,)).fetchone()[0]
            self.db.execute("UPDATE proposal SET status='approved', approved=1 WHERE id=?", (pid,))
            self.db.execute("UPDATE proposal_item SET status='approved' WHERE proposal_id=?", (pid,))
        return pid

    def test_twice_in_a_row_no_duplicates(self):
        g = groups({"2024-05-24": [1, 2, 3], "2024-05-25": [4, 5]}, trip="Manali")
        a = P.replace(self.db, g)
        b = P.replace(self.db, g)
        self.assertEqual((a["proposals"], a["items"]), (3, 5))
        self.assertEqual((b["proposals"], b["items"]), (3, 5))
        self.assertEqual(self.db.execute("SELECT count(*) FROM proposal").fetchone()[0], 3)
        self.assertEqual(self.db.execute("SELECT count(*) FROM proposal_item").fetchone()[0], 5)
        self.assertEqual(self.db.execute("SELECT count(DISTINCT run) FROM proposal").fetchone()[0], 1)
        trip = self.db.execute("SELECT id FROM proposal WHERE kind='trip'").fetchone()[0]
        self.assertEqual(self.db.execute("SELECT count(*) FROM proposal WHERE parent_id=?", (trip,)).fetchone()[0], 2)

    def test_approved_never_changes(self):
        P.replace(self.db, groups({"2024-05-24": [1, 2, 3], "2024-05-25": [4, 5]}))
        self.approve("event:2024-05-24")
        before = self.approved()
        # The new run regroups the same files differently, including the approved ones.
        r = P.replace(self.db, groups({"2024-05-24": [1, 2, 3, 6], "2024-05-25": [4, 5, 7]}))
        r2 = P.replace(self.db, groups({"2024-05-24": [1, 2, 3, 6], "2024-05-25": [4, 5, 7]}))
        self.assertEqual(self.approved(), before)
        self.assertEqual((r["skipped_locked"], r2["skipped_locked"]), (3, 3))
        self.assertEqual(r2["kept_approved"], 1)
        # File 6 is proposed under a new open proposal with the same key; no file appears twice.
        rows = self.db.execute("SELECT key, status FROM proposal ORDER BY key, status").fetchall()
        self.assertEqual([tuple(x) for x in rows],
                         [("event:2024-05-24", "approved"), ("event:2024-05-24", "proposed"), ("event:2024-05-25", "proposed")])
        self.assertEqual(self.db.execute("SELECT count(*), count(DISTINCT media_id) FROM proposal_item").fetchone()[:], (7, 7))

    def test_approved_trip_keeps_receiving_events(self):
        P.replace(self.db, groups({"2024-11-03": [1, 2], "2024-11-04": [3]}, trip="Manali"))
        self.approve("event:2024-11-03")
        self.approve("trip:Manali")
        P.replace(self.db, groups({"2024-11-03": [1, 2], "2024-11-04": [3, 4]}, trip="Manali"))
        trip = self.db.execute("SELECT id FROM proposal WHERE key='trip:Manali'").fetchall()
        self.assertEqual(len(trip), 1)                                       # no second trip
        self.assertEqual(self.db.execute("SELECT parent_id FROM proposal WHERE key='event:2024-11-04'").fetchone()[0], trip[0][0])

    def test_edits_carry_over_by_key(self):
        P.replace(self.db, groups({"2024-10-12": [1, 2]}))
        pid = self.db.execute("SELECT id FROM proposal").fetchone()[0]
        P.edit(self.db, pid, name="Diwali party")
        r = P.replace(self.db, groups({"2024-10-12": [1, 2, 3]}))
        self.assertEqual(r["carried_edits"], 1)
        self.assertEqual(tuple(self.db.execute("SELECT name, place, edited FROM proposal").fetchone()), ("Diwali party", "Home", 1))

    def test_trashed_and_unknown_files_are_not_proposed(self):
        r = P.replace(self.db, groups({"2024-01-01": [19, 20, 999]}))
        self.assertEqual((r["items"], r["skipped_locked"]), (1, 2))

    def test_empty_events_and_trips_are_dropped(self):
        P.replace(self.db, groups({"2024-02-02": [20]}, trip="Nowhere"))   # only a trashed file
        self.assertEqual(self.db.execute("SELECT count(*) FROM proposal").fetchone()[0], 0)

    def test_bad_run_rolls_back(self):
        P.replace(self.db, groups({"2024-05-24": [1, 2]}))
        before = [[tuple(r) for r in t] for t in self.dump()]
        with self.assertRaises(P.ProposalError):
            P.replace(self.db, groups({"2024-05-24": [1, 2], "2024-05-25": [2]}))   # file 2 claimed twice
        with self.assertRaises(P.ProposalError):
            P.replace(self.db, [{"key": "x", "kind": "album", "path": "x"}])
        self.assertEqual([[tuple(r) for r in t] for t in self.dump()], before)

    def test_unique_index_blocks_duplicate_open_keys(self):
        P.replace(self.db, groups({"2024-05-24": [1]}))
        with self.assertRaises(sqlite3.IntegrityError), self.db:
            self.db.execute("INSERT INTO proposal(key, kind, path, status, created) VALUES ('event:2024-05-24','event','p','proposed',0)")
        with self.assertRaises(sqlite3.IntegrityError), self.db:
            pid = self.db.execute("SELECT id FROM proposal").fetchone()[0]
            self.db.execute("INSERT INTO proposal_item(media_id, proposal_id, status) VALUES (1, ?, 'proposed')", (pid,))


if __name__ == "__main__":
    unittest.main()
