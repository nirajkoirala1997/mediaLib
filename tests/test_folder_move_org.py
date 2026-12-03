"""Moving approved organised/ folders whole (organize.move_folders), on the same throwaway sandbox as test_approve.

Inside organised/, the approved proposals follow the folder (their path changes), so membership, Search's
under= and Memories stay; Undo puts the paths back. Out of organised/, the files leave their event, as when
single photos move. tearDown checks the library is byte-identical and organised/ is gone.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import io
import unittest

import test_approve as T

TRIP = "2024/2024-05 Goa trip"
PANAJI = f"{TRIP}/2024-05-01 Panaji"


def setUpModule():
    T.IDS.clear()
    T.setUpModule()


def tearDownModule():
    T.tearDownModule()


class OrgFolderMove(unittest.TestCase):
    def setUp(self):
        self.P = T.P
        self.db = self.P.db.connect()
        with contextlib.redirect_stdout(io.StringIO()):
            self.P.proposals.replace(self.db, T.groups(self.db))
        self.before = T.files()
        self.A, self.O = self.P.approve, self.P.organize
        self.r = self.A.approve(self.db, [self.pid("event:2024-05-01:1")])

    def tearDown(self):
        self.A.undo(self.db, self.r["batch"])
        self.assertEqual(T.files(), self.before)
        self.assertFalse((T.SB / "Photos/organised").exists())
        with self.db:
            self.db.execute("DELETE FROM proposal_item")
            self.db.execute("DELETE FROM proposal")
        self.db.close()

    def pid(self, key):
        return self.db.execute("SELECT id FROM proposal WHERE key = ?", (key,)).fetchone()[0]

    def path(self, key):
        return self.db.execute("SELECT path FROM proposal WHERE key = ?", (key,)).fetchone()[0]

    def item(self, media_id):
        r = self.db.execute("SELECT proposal_id, status FROM proposal_item WHERE media_id = ?", (media_id,)).fetchone()
        return tuple(r) if r else None

    def h(self, media_id):
        return self.db.execute("SELECT content_hash FROM media WHERE id = ?", (media_id,)).fetchone()[0]

    def test_moving_an_approved_trip_inside_organised_keeps_its_events(self):
        x = T.mid(self.db, f"organised/{PANAJI}/IMG_0002.jpg")
        panaji = self.pid("event:2024-05-01:1")
        r = self.O.move_folders(self.db, [f"Photos/organised/{TRIP}"], "Photos/organised/2024", "Trips")
        self.assertEqual(r["failed"], [])
        self.assertEqual(self.path("trip:2024-05-01"), "2024/Trips/2024-05 Goa trip")
        self.assertEqual(self.path("event:2024-05-01:1"), "2024/Trips/2024-05 Goa trip/2024-05-01 Panaji")
        self.assertEqual(self.path("event:2024-05-02:1"), "2024/Trips/2024-05 Goa trip/2024-05-02 Calangute")   # open child
        self.assertEqual(self.item(x), (panaji, "approved"))                                     # still in its event
        self.assertIn(self.h(x), self.P.server._proposal_hashes(self.db, under="2024/Trips/2024-05 Goa trip"))
        u = self.O.undo_folder_move(self.db, r["batch"])
        self.assertEqual(u["failed"], [])
        self.assertEqual(self.path("trip:2024-05-01"), TRIP)
        self.assertEqual(self.path("event:2024-05-01:1"), PANAJI)
        self.assertEqual(self.path("event:2024-05-02:1"), f"{TRIP}/2024-05-02 Calangute")
        self.assertEqual(self.item(x), (panaji, "approved"))
        self.assertFalse((T.SB / "Photos/organised/2024/Trips").exists())

    def test_moving_an_approved_event_out_of_organised_detaches_and_undo_rejoins(self):
        x = T.mid(self.db, f"organised/{PANAJI}/IMG_0002.jpg")
        panaji = self.pid("event:2024-05-01:1")
        r = self.O.move_folders(self.db, [f"Photos/organised/{PANAJI}"], "Photos/Travel")
        self.assertTrue((T.SB / "Photos/Travel/2024-05-01 Panaji/IMG_0001.mov").is_file())   # Live Photo video too
        self.assertTrue((T.SB / "Photos/Travel/2024-05-01 Panaji/IMG_0001.xmp").is_file())
        self.assertIsNone(self.item(x))
        self.assertEqual(self.path("event:2024-05-01:1"), PANAJI)                              # out: path stays
        self.O.undo_folder_move(self.db, r["batch"])
        self.assertEqual(self.item(x), (panaji, "approved"))


if __name__ == "__main__":
    unittest.main()
