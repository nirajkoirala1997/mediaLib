"""Edit: rename, change place, move, leave out, put back, merge, split, and that every edit
survives a regrouping. Temp DB only; nothing on disk moves.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import os
import sqlite3
import tempfile
import threading
import unittest

import legacy_config  # noqa: F401  (folder settings these tests use)
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from photolib import db as pdb, proposals as P, server


def grouping():
    """What a grouping run would hand to replace(): a trip with two events, a lone event, a category."""
    return [
        {"key": "trip:2024-05-01", "kind": "trip", "path": "2024/2024-05 Goa trip", "name": "Goa trip", "place": "Goa"},
        {"key": "event:2024-05-01:1000", "kind": "event", "path": "2024/2024-05 Goa trip/2024-05-01 Panaji",
         "place": "Panaji", "parent": "trip:2024-05-01", "t0": 1000, "t1": 3000,
         "items": [(1, "gps"), (2, "gps"), (3, "gps · check: WhatsApp")]},
        {"key": "event:2024-05-02:5000", "kind": "event", "path": "2024/2024-05 Goa trip/2024-05-02 Calangute",
         "place": "Calangute", "parent": "trip:2024-05-01", "t0": 5000, "t1": 6000, "items": [(4, "gps"), (5, "gps")]},
        {"key": "event:2024-06-10:9000", "kind": "event", "path": "2024/2024-06-10 Home", "place": "Home",
         "t0": 9000, "t1": 9500, "items": [(6, "time only"), (7, "time only"), (8, "time only")]},
        {"key": "cat:Screenshots:2024", "kind": "category", "path": "Screenshots/2024", "name": "Screenshots",
         "items": [(9, "screenshot (name)")]},
    ]


class ReviewEdits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-edit-")
        self.db_path = Path(self.tmp.name) / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)
        times = {1: 1000, 2: 2000, 3: 3000, 4: 5000, 5: 6000, 6: 9000, 7: 9200, 8: 9500, 9: 7000, 10: 9300}
        with self.db:
            self.db.executemany("INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms) VALUES (?,?,?,?,?,?)",
                                [(i, f"Photos/camera_dump/f{i}.jpg", f"{i:064x}", "image", "jpeg", t)
                                 for i, t in times.items()])
        P.replace(self.db, grouping())

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def pid(self, key):
        return self.db.execute("SELECT id FROM proposal WHERE key = ?", (key,)).fetchone()[0]

    def where(self):
        """{media_id: proposal path} for every proposed file."""
        return {r[0]: r[1] for r in self.db.execute(
            "SELECT i.media_id, p.path FROM proposal_item i JOIN proposal p ON p.id = i.proposal_id")}

    def paths(self):
        return {r[0] for r in self.db.execute("SELECT path FROM proposal")}

    def regroup(self):
        return P.replace(self.db, grouping())

    # ---------- rename and place ----------

    def test_rename_trip_moves_its_events_and_survives_regroup(self):
        res = P.rename(self.db, self.pid("trip:2024-05-01"), "  Goa with college friends ")
        self.assertEqual(res["path"], "2024/Goa with college friends")
        want = {"2024/Goa with college friends", "2024/Goa with college friends/2024-05-01 Panaji",
                "2024/Goa with college friends/2024-05-02 Calangute", "2024/2024-06-10 Home", "Screenshots/2024"}
        self.assertEqual(self.paths(), want)
        self.regroup()
        self.assertEqual(self.paths(), want)
        self.assertEqual(self.db.execute("SELECT edited FROM proposal WHERE key = 'trip:2024-05-01'").fetchone()[0], 1)

    def test_rename_event_and_place_survive_regroup(self):
        pid = self.pid("event:2024-06-10:9000")
        P.rename(self.db, pid, "2024-06-10 Diwali at home")
        P.set_place(self.db, pid, "Mumbai")
        self.regroup()
        r = self.db.execute("SELECT path, place FROM proposal WHERE key = 'event:2024-06-10:9000'").fetchone()
        self.assertEqual(tuple(r), ("2024/2024-06-10 Diwali at home", "Mumbai"))

    def test_rename_refuses_bad_names_and_clashes(self):
        pid = self.pid("event:2024-05-02:5000")
        for bad in ("", "  ", "a/b", "a:b", ".hidden", "..", "x" * 121, None):
            with self.subTest(bad=bad), self.assertRaises(P.ProposalError):
                P.rename(self.db, pid, bad)
        with self.assertRaises(P.ProposalError):                       # same as its sibling (case-insensitive)
            P.rename(self.db, pid, "2024-05-01 PANAJI")
        self.assertIn("2024/2024-05 Goa trip/2024-05-02 Calangute", self.paths())

    # ---------- move, leave out, put back ----------

    def test_move_between_events_survives_regroup_and_clears_check_flag(self):
        P.move(self.db, [3], self.pid("event:2024-06-10:9000"))
        w = self.where()
        self.assertEqual(w[3], "2024/2024-06-10 Home")
        reason = self.db.execute("SELECT reason FROM proposal_item WHERE media_id = 3").fetchone()[0]
        self.assertEqual(reason, P.MOVED)                                # you looked at it: no longer "check"
        # Times follow the files.
        t0, t1 = self.db.execute("SELECT t0, t1 FROM proposal WHERE key = 'event:2024-06-10:9000'").fetchone()
        self.assertEqual((t0, t1), (3000, 9500))
        self.regroup()
        self.assertEqual(self.where()[3], "2024/2024-06-10 Home")
        self.assertEqual(self.db.execute("SELECT t1 FROM proposal WHERE key = 'event:2024-05-01:1000'").fetchone()[0], 2000)

    def test_moving_every_file_out_removes_the_event_and_an_empty_trip(self):
        home = self.pid("event:2024-06-10:9000")
        P.move(self.db, [4, 5], home)
        self.assertNotIn("2024/2024-05 Goa trip/2024-05-02 Calangute", self.paths())
        P.move(self.db, [1, 2, 3], home)
        self.assertNotIn("2024/2024-05 Goa trip", self.paths())            # trip without events goes too
        self.regroup()
        self.assertNotIn("2024/2024-05 Goa trip", self.paths())

    def test_move_into_category_and_refuses_trip_target(self):
        P.move(self.db, [6], self.pid("cat:Screenshots:2024"))
        self.assertEqual(self.where()[6], "Screenshots/2024")
        with self.assertRaises(P.ProposalError):
            P.move(self.db, [7], self.pid("trip:2024-05-01"))

    def test_leave_out_and_put_back(self):
        P.leave_out(self.db, [7])
        self.assertNotIn(7, self.where())
        self.regroup()
        self.assertNotIn(7, self.where())                                 # stays out after regrouping
        res = P.put_back(self.db, [7])
        self.assertEqual((res["back"], res["next_run"]), (1, 0))
        self.assertEqual(self.where()[7], "2024/2024-06-10 Home")
        self.regroup()
        self.assertEqual(self.where()[7], "2024/2024-06-10 Home")

    def test_put_back_revives_an_emptied_event_and_its_trip(self):
        home = self.pid("event:2024-06-10:9000")
        P.move(self.db, [1, 2, 3, 4, 5], home)
        self.assertNotIn("2024/2024-05 Goa trip", self.paths())
        res = P.put_back(self.db, [4, 5])
        self.assertEqual(res["back"], 2)
        self.assertEqual(self.where()[4], "2024/2024-05 Goa trip/2024-05-02 Calangute")
        trip = self.db.execute("SELECT p.id FROM proposal p WHERE p.key = 'trip:2024-05-01'").fetchone()[0]
        parent = self.db.execute("SELECT parent_id FROM proposal WHERE key = 'event:2024-05-02:5000'").fetchone()[0]
        self.assertEqual(parent, trip)

    def test_put_back_after_a_move_returns_to_the_grouped_event(self):
        P.move(self.db, [1], self.pid("event:2024-06-10:9000"))
        P.move(self.db, [1], self.pid("event:2024-05-02:5000"))           # moved twice: home is still Panaji
        P.put_back(self.db, [1])
        self.assertEqual(self.where()[1], "2024/2024-05 Goa trip/2024-05-01 Panaji")

    def test_moving_a_left_out_file_back_in(self):
        P.leave_out(self.db, [6])
        P.move(self.db, [6], self.pid("event:2024-05-02:5000"))
        self.regroup()
        self.assertEqual(self.where()[6], "2024/2024-05 Goa trip/2024-05-02 Calangute")

    # ---------- merge and split ----------

    def test_merge_events_survives_regroup(self):
        res = P.merge(self.db, self.pid("event:2024-05-02:5000"), self.pid("event:2024-05-01:1000"))
        self.assertEqual(res["merged"], 2)
        self.assertNotIn("2024/2024-05 Goa trip/2024-05-02 Calangute", self.paths())
        self.regroup()
        w = self.where()
        self.assertEqual({w[m] for m in (1, 2, 3, 4, 5)}, {"2024/2024-05 Goa trip/2024-05-01 Panaji"})
        self.assertNotIn("2024/2024-05 Goa trip/2024-05-02 Calangute", self.paths())
        with self.assertRaises(P.ProposalError):
            P.merge(self.db, self.pid("cat:Screenshots:2024"), self.pid("event:2024-06-10:9000"))

    def test_split_event_at_a_photo_survives_regroup(self):
        res = P.split(self.db, self.pid("event:2024-06-10:9000"), 7)
        self.assertEqual(res["path"], "2024/2024-06-10 Home (part 2)")
        w = self.where()
        self.assertEqual(w[6], "2024/2024-06-10 Home")
        self.assertEqual((w[7], w[8]), ("2024/2024-06-10 Home (part 2)",) * 2)
        self.regroup()
        w = self.where()
        self.assertEqual(w[6], "2024/2024-06-10 Home")
        self.assertEqual((w[7], w[8]), ("2024/2024-06-10 Home (part 2)",) * 2)
        # The new event can be renamed like any other, and that sticks too.
        P.rename(self.db, self.pid(f"split:event:2024-06-10:9000:9200"), "2024-06-10 Evening")
        self.regroup()
        self.assertEqual(self.where()[8], "2024/2024-06-10 Evening")

    def test_undo_split_and_merge_by_putting_back(self):
        res = P.split(self.db, self.pid("event:2024-06-10:9000"), 7)
        self.assertEqual(res["ids"], [7, 8])
        P.put_back(self.db, res["ids"])
        self.assertEqual({self.where()[m] for m in (6, 7, 8)}, {"2024/2024-06-10 Home"})
        self.assertEqual(self.db.execute("SELECT count(*) FROM review_pin").fetchone()[0], 0)
        res = P.merge(self.db, self.pid("event:2024-05-02:5000"), self.pid("event:2024-05-01:1000"))
        self.assertEqual(P.put_back(self.db, res["ids"])["back"], 2)            # the emptied event comes back at once
        self.assertEqual((self.where()[4], self.where()[5]), ("2024/2024-05 Goa trip/2024-05-02 Calangute",) * 2)
        self.regroup()
        self.assertEqual((self.where()[4], self.where()[5]), ("2024/2024-05 Goa trip/2024-05-02 Calangute",) * 2)

    def test_split_inside_a_trip_stays_in_the_trip(self):
        P.split(self.db, self.pid("event:2024-05-01:1000"), 2)
        self.assertIn("2024/2024-05 Goa trip/2024-05-01 Panaji (part 2)", self.paths())
        P.rename(self.db, self.pid("trip:2024-05-01"), "Goa")
        self.regroup()
        self.assertEqual(self.where()[3], "2024/Goa/2024-05-01 Panaji (part 2)")

    def test_split_refuses_first_photo_and_foreign_photo(self):
        pid = self.pid("event:2024-06-10:9000")
        with self.assertRaises(P.ProposalError):
            P.split(self.db, pid, 6)
        with self.assertRaises(P.ProposalError):
            P.split(self.db, pid, 1)

    # ---------- approved folders are locked ----------

    def test_approved_folders_and_files_are_refused(self):
        with self.db:
            self.db.execute("UPDATE proposal SET status = 'approved' WHERE key IN ('event:2024-06-10:9000')")
            self.db.execute("UPDATE proposal_item SET status = 'approved' WHERE media_id IN (6, 7, 8)")
        pid = self.pid("event:2024-06-10:9000")
        for call in (lambda: P.rename(self.db, pid, "x"), lambda: P.set_place(self.db, pid, "x"),
                     lambda: P.move(self.db, [1], pid), lambda: P.move(self.db, [6], self.pid("event:2024-05-01:1000")),
                     lambda: P.leave_out(self.db, [7]), lambda: P.split(self.db, pid, 7)):
            with self.assertRaises(P.ProposalError):
                call()
        self.assertEqual(self.where()[6], "2024/2024-06-10 Home")

    def test_bad_ids_are_refused(self):
        for bad in ([], "1", [True], ["1"], None):
            with self.subTest(bad=bad), self.assertRaises(P.ProposalError):
                P.leave_out(self.db, bad)


    def test_http_edit_endpoint(self):
        port = 19900 + os.getpid() % 1000
        httpd = ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        local, cons = threading.local(), []

        def test_db():
            if not hasattr(local, "con"):
                c = sqlite3.connect(self.db_path, check_same_thread=False)
                c.row_factory = sqlite3.Row
                local.con = c
                cons.append(c)
            return local.con

        def post(body, origin=None):
            headers = {"Content-Type": "application/json"}
            if origin:
                headers["Origin"] = origin
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/organised/edit", json.dumps(body).encode(), headers)
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                body = e.read()
                return e.code, json.loads(body) if body.startswith(b"{") else body

        try:
            with mock.patch.object(server, "PORT", port), mock.patch.object(server, "db", side_effect=test_db):
                home = self.pid("event:2024-06-10:9000")
                self.assertEqual(post({"op": "leave_out", "ids": [7]})[0], 200)
                self.assertEqual(post({"op": "rename", "id": home, "folder": "2024-06-10 Puja"})[1]["path"],
                                 "2024/2024-06-10 Puja")
                code, res = post({"op": "split", "id": home, "at": 6})
                self.assertEqual(code, 400)
                self.assertIn("first photo", res["error"])
                self.assertEqual(post({"op": "nope"})[0], 400)
                self.assertNotEqual(post({"op": "leave_out", "ids": [8]}, origin="http://evil.example")[0], 200)
        finally:
            httpd.shutdown()
            httpd.server_close()
            for c in cons:
                c.close()
        w = self.where()
        self.assertNotIn(7, w)
        self.assertEqual(w[8], "2024/2024-06-10 Puja")                   # the foreign-origin POST changed nothing


if __name__ == "__main__":
    unittest.main()
