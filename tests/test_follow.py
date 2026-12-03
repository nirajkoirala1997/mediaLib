"""Approved events follow their files (proposals.follow), on the same throwaway sandbox as test_approve.

Moving, trashing and undoing approved photos in Folders keeps proposal_item in step with where the files are;
an approval undo leaves photos moved since where they are; the Organised view shows pending work only.
Every test puts everything back; tearDown checks the library is byte-identical and organised/ is gone.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import io
import unittest

import test_approve as T

PANAJI = "2024/2024-05 Goa trip/2024-05-01 Panaji"
HOME = "2024/2024-06-10 Home"


def setUpModule():
    T.IDS.clear()
    T.setUpModule()


def tearDownModule():
    T.tearDownModule()


class Follow(unittest.TestCase):
    def setUp(self):
        self.P = T.P
        self.db = self.P.db.connect()
        with contextlib.redirect_stdout(io.StringIO()):
            self.P.proposals.replace(self.db, T.groups(self.db))
        self.before = T.files()
        self.A, self.O = self.P.approve, self.P.organize
        self.batches = []

    def tearDown(self):
        for b in reversed(self.batches):
            self.A.undo(self.db, b)
        self.assertEqual(T.files(), self.before)
        self.assertFalse((T.SB / "Photos/organised").exists())
        with self.db:
            self.db.execute("DELETE FROM proposal_item")
            self.db.execute("DELETE FROM proposal")
        self.db.close()

    # helpers
    def pid(self, key):
        return self.db.execute("SELECT id FROM proposal WHERE key = ?", (key,)).fetchone()[0]

    def approve(self, key):
        r = self.A.approve(self.db, [self.pid(key)])
        self.batches.append(r["batch"])
        return r

    def item(self, media_id):
        r = self.db.execute("SELECT proposal_id, status, reason FROM proposal_item WHERE media_id = ?", (media_id,)).fetchone()
        return tuple(r) if r else None

    def m(self, rel):
        return T.mid(self.db, rel)

    def hashes_under(self, path):
        return self.P.server._proposal_hashes(self.db, under=path)

    def h(self, media_id):
        return self.db.execute("SELECT content_hash FROM media WHERE id = ?", (media_id,)).fetchone()[0]

    # tests
    def test_move_between_approved_events_follows_and_undo_brings_it_back(self):
        self.approve("event:2024-05-01:1")
        self.approve("event:2024-06-10:1")
        x = self.m(f"organised/{PANAJI}/IMG_0002.jpg")
        panaji, home = self.pid("event:2024-05-01:1"), self.pid("event:2024-06-10:1")
        self.assertEqual(self.item(x)[:2], (panaji, "approved"))
        mv = self.O.move(self.db, [x], f"Photos/organised/{HOME}")
        self.assertEqual(self.item(x), (home, "approved", self.P.proposals.MOVED))
        self.assertIn(self.h(x), self.hashes_under(HOME))                   # Search's under= follows
        self.assertNotIn(self.h(x), self.hashes_under(PANAJI))
        self.O.undo(self.db, mv["batch"])
        self.assertEqual(self.item(x)[:2], (panaji, "approved"))

    def test_trash_leaves_the_event_and_restore_rejoins(self):
        self.approve("event:2024-05-01:1")
        x = self.m(f"organised/{PANAJI}/IMG_0002.jpg")
        t = self.O.trash(self.db, [x])
        self.assertIsNone(self.item(x))
        self.O.undo(self.db, t["batch"])
        self.assertEqual(self.item(x)[:2], (self.pid("event:2024-05-01:1"), "approved"))

    def test_move_out_to_a_handmade_folder_and_back(self):
        self.approve("event:2024-05-01:1")
        x = self.m(f"organised/{PANAJI}/IMG_0002.jpg")
        out = self.O.move(self.db, [x], "Photos/Travel/Goa")
        self.assertIsNone(self.item(x))                                      # no longer in any approved folder
        self.O.move(self.db, [x], f"Photos/organised/{PANAJI}")
        self.assertEqual(self.item(x)[:2], (self.pid("event:2024-05-01:1"), "approved"))
        self.assertTrue(out["batch"])

    def test_a_proposed_dump_file_moved_into_an_approved_folder_joins_it(self):
        self.approve("event:2024-05-01:1")
        x = self.m("camera_dump/B/IMG_0004.jpg")
        self.assertEqual(self.item(x)[1], "proposed")
        mv = self.O.move(self.db, [x], f"Photos/organised/{PANAJI}")
        self.assertEqual(self.item(x)[:2], (self.pid("event:2024-05-01:1"), "approved"))
        self.O.undo(self.db, mv["batch"])                                    # back in the dump: not approved any more
        self.assertIsNone(self.item(x))
        with contextlib.redirect_stdout(io.StringIO()):                      # the next grouping run proposes it again
            self.P.proposals.replace(self.db, T.groups(self.db))
        self.assertEqual(self.item(x)[1], "proposed")

    def test_approval_undo_leaves_photos_moved_since_where_they_are(self):
        r = self.A.approve(self.db, [self.pid("event:2024-05-01:1")])
        x = self.m(f"organised/{PANAJI}/IMG_0002.jpg")
        self.O.move(self.db, [x], "Photos/Travel/Goa")
        u = self.A.undo(self.db, r["batch"])
        self.assertEqual((u["failed"], u["moved_since"]), ([], 1))
        self.assertEqual(self.db.execute("SELECT state FROM approval WHERE batch = ?", (r["batch"],)).fetchone()[0], "undone")
        self.assertEqual(self.db.execute("SELECT status FROM proposal WHERE key = 'event:2024-05-01:1'").fetchone()[0], "proposed")
        self.O.move(self.db, [x], "Photos/camera_dump/A")                   # put it back for the byte check

    def test_organised_view_shows_pending_only(self):
        self.approve("event:2024-05-01:1")
        t = self.P.review.tree(self.db)
        keys = {p["key"]: p for p in t["p"]}
        self.assertNotIn("event:2024-05-01:1", keys)                         # approved: lives in Folders now
        self.assertIn("event:2024-05-02:1", keys)
        self.assertTrue(keys["trip:2024-05-01"]["container"])               # approved trip with an open day
        self.assertEqual(t["approved"], 1)
        panaji_files = {self.m(f"organised/{PANAJI}/IMG_0001.jpg"), self.m(f"organised/{PANAJI}/IMG_0002.jpg")}
        self.assertFalse(panaji_files & set(self.P.review.items(self.db)["id"]))

    def test_follow_all_dry_run_changes_nothing(self):
        self.approve("event:2024-05-01:1")
        x = self.m(f"organised/{PANAJI}/IMG_0002.jpg")
        with self.db:                                                        # simulate old drift: record lost
            self.db.execute("DELETE FROM proposal_item WHERE media_id = ?", (x,))
        self.assertEqual(self.P.proposals.follow_all(self.db)["joined"], 1)
        self.assertIsNone(self.item(x))                                      # dry run rolled back
        self.assertEqual(self.P.proposals.follow_all(self.db, apply=True)["joined"], 1)
        self.assertEqual(self.item(x)[:2], (self.pid("event:2024-05-01:1"), "approved"))


if __name__ == "__main__":
    unittest.main()
