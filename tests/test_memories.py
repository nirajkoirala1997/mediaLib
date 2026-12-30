"""Memories ("On this day", past events and trips), tested on a temp DB.

Run:  ./run.command unittest discover -s app/tests -v
"""
import datetime
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

from photolib import db as pdb, memories, proposals, server, stories


def _ms(y, m, d, h=12):
    return int(datetime.datetime(y, m, d, h, 0).timestamp() * 1000)


def _seed_db(con):
    rows = [
        # On this day (May 14) across earlier years + same year + other day + duplicate + Live Pair + Trash
        (1, "Photos/A/IMG_2022.jpg", "a" * 64, "image", "jpeg", _ms(2022, 5, 14, 10), None),
        (2, "Photos/A/IMG_2022_dup.jpg", "a" * 64, "image", "jpeg", _ms(2022, 5, 14, 10), None),
        (3, "Photos/B/IMG_2024_a.heic", "b" * 64, "image", "heic", _ms(2024, 5, 14, 9), 4),
        (4, "Photos/B/IMG_2024_a.mov", "c" * 64, "video", "mov", _ms(2024, 5, 14, 9), 3),
        (5, "Photos/B/IMG_2024_b.jpg", "d" * 64, "image", "jpeg", _ms(2024, 5, 14, 17), None),
        (6, "Photos/.photolib-trash/b1/TRASHED.jpg", "e" * 64, "image", "jpeg", _ms(2023, 5, 14, 11), None),
        (7, "Photos/C/IMG_2025_same_year.jpg", "f" * 64, "image", "jpeg", _ms(2025, 5, 14, 15), None),
        (8, "Photos/D/IMG_other_day.jpg", "1" * 64, "image", "jpeg", _ms(2023, 5, 15, 12), None),
        # Photos inside a past trip (May 12..16, 2023) without direct May 14 photo (tests trip span matching)
        (9, "Photos/Trip/GOA_1.jpg", "2" * 64, "image", "jpeg", _ms(2023, 5, 12, 16), None),
        (10, "Photos/Trip/GOA_2.jpg", "3" * 64, "image", "jpeg", _ms(2023, 5, 16, 18), None),
        # Past screenshot category (must not appear as event/trip)
        (11, "Photos/D/SHOT.png", "4" * 64, "image", "png", _ms(2023, 5, 14, 13), None),
    ]
    with con:
        for mid, rel, h, kind, fmt, t, _pair in rows:
            con.execute(
                """INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok)
                   VALUES (?,?,?,?,?,?,1)""",
                (mid, rel, h, kind, fmt, t),
            )
        for mid, _rel, _h, _kind, _fmt, _t, pair in rows:
            if pair is not None:
                con.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (pair, mid))
        # Proposals: approved event on 2024-05-14, proposed trip spanning 2023-05-12..16,
        # proposed event on 2023-05-15, current-year event on 2025-05-14, and category on 2023-05-14.
        con.execute(
            """INSERT INTO proposal(id, key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
               VALUES (100, 'ev:2024-05-14:0', NULL, 'event', 'organised/2024/2024-05-14 Birthday',
                       'Birthday', 'Pune', ?, ?, 'approved', 0, 'r1', NULL, 1)""",
            (_ms(2024, 5, 14, 9), _ms(2024, 5, 14, 18)),
        )
        con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (3, 100, 'event', 'approved')")
        con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (4, 100, 'companion', 'approved')")
        con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (5, 100, 'event', 'approved')")

        con.execute(
            """INSERT INTO proposal(id, key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
               VALUES (101, 'trip:2023-05-12:goa', NULL, 'trip', 'organised/2023/2023-05 Goa',
                       'Goa', 'Goa', ?, ?, 'proposed', 0, 'r1', NULL, 1)""",
            (_ms(2023, 5, 12, 16), _ms(2023, 5, 16, 18)),
        )
        con.execute(
            """INSERT INTO proposal(id, key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
               VALUES (102, 'ev:2023-05-12:0', 101, 'event', 'organised/2023/2023-05 Goa/2023-05-12 Arrival',
                       'Arrival', 'Goa', ?, ?, 'proposed', 0, 'r1', NULL, 1)""",
            (_ms(2023, 5, 12, 16), _ms(2023, 5, 16, 18)),
        )
        con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (9, 102, 'event', 'proposed')")
        con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (10, 102, 'event', 'proposed')")

        con.execute(
            """INSERT INTO proposal(id, key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
               VALUES (103, 'ev:2023-05-15:0', NULL, 'event', 'organised/2023/2023-05-15 Walk',
                       'Walk', 'Mumbai', ?, ?, 'proposed', 0, 'r1', NULL, 1)""",
            (_ms(2023, 5, 15, 12), _ms(2023, 5, 15, 13)),
        )
        con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (8, 103, 'event', 'proposed')")

        con.execute(
            """INSERT INTO proposal(id, key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
               VALUES (104, 'ev:2025-05-14:0', NULL, 'event', 'organised/2025/2025-05-14 Current',
                       'Current', 'Delhi', ?, ?, 'proposed', 0, 'r1', NULL, 1)""",
            (_ms(2025, 5, 14, 15), _ms(2025, 5, 14, 16)),
        )
        con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (7, 104, 'event', 'proposed')")

        con.execute(
            """INSERT INTO proposal(id, key, parent_id, kind, path, name, place, t0, t1, status, edited, run, info, created)
               VALUES (105, 'cat:2023:Screenshots', NULL, 'category', 'organised/Screenshots/2023',
                       'Screenshots', NULL, ?, ?, 'proposed', 0, 'r1', NULL, 1)""",
            (_ms(2023, 5, 14, 13), _ms(2023, 5, 14, 13)),
        )
        con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (11, 105, 'screenshot', 'proposed')")


class MemoriesTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="photolib-memories-", ignore_cleanup_errors=True)   # Windows: a server thread's db handle
        self.db_path = Path(self.td.name) / "test.db"
        self.con = pdb.connect(self.db_path)
        _seed_db(self.con)
        small = mock.patch.object(memories, "MIN_MOMENTS", 1)   # the events here are tiny; MomentTests has the rule
        small.start()
        self.addCleanup(small.stop)

    def tearDown(self):
        self.con.close()
        self.td.cleanup()

    def test_on_this_day_photos_and_past_events_and_trips(self):
        res = memories.memories(self.con, today=datetime.date(2025, 5, 14))
        self.assertEqual(res["day"], "05-14")
        # 2024 (ids 3, 5; 4 is paired .mov) before 2022 (id 1; 2 is dup; 6 is trashed; 7 is 2025; 8 is May 15; 11 is a screenshot)
        self.assertEqual(res["id"], [3, 5, 1])
        self.assertEqual(res["l"], [1, 0, 0])
        self.assertEqual([y["year"] for y in res["years"]], [2024, 2022])
        self.assertEqual(res["years"][0]["events"], ["Birthday"])

        # Both approved (Birthday) and proposed spanning trip (Goa) on May 14; not 2025 or May 15 or category.
        self.assertEqual([e["name"] for e in res["on_this_day"]], ["Birthday", "Goa", "Arrival"])
        self.assertEqual([e["status"] for e in res["on_this_day"]], ["approved", "proposed", "proposed"])
        self.assertEqual(res["on_this_day"][1]["n"], 2)   # Goa trip rolled up 2 photos

        # All past events/trips (year < 2025), excluding category and 2025 event.
        self.assertEqual({e["id"] for e in res["events"]}, {100, 101, 102, 103})

    def test_trip_and_event_detail_is_deduped_and_read_only(self):
        trip = memories.memories(self.con, event_id=101)
        self.assertEqual(trip["event"]["name"], "Goa")
        self.assertEqual(trip["id"], [9, 10])

        ev = memories.memories(self.con, event_id=100)
        self.assertEqual(ev["event"]["status"], "approved")
        self.assertEqual(ev["id"], [3, 5])  # paired .mov (4) stays hidden

        with self.assertRaises(LookupError):
            memories.memories(self.con, event_id=105)  # category is not a memory

    def test_http_endpoint_and_ui_read_only(self):
        local = threading.local()

        def get_db():
            if not hasattr(local, "c"):
                c = sqlite3.connect(self.db_path, check_same_thread=False)
                c.row_factory = sqlite3.Row
                local.c = c
            return local.c

        with mock.patch.object(server, "db", get_db):
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                def get(path):
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                        return json.load(r)

                data = get("/api/memories?day=2025-05-14")
                self.assertEqual(data["id"], [3, 5, 1])
                self.assertEqual([e["id"] for e in data["on_this_day"]], [100, 101, 102])

                detail = get("/api/memories?event=100")
                self.assertEqual(detail["id"], [3, 5])

                with self.assertRaises(urllib.error.HTTPError) as cm:
                    get("/api/memories?day=not-a-date")
                self.assertEqual(cm.exception.code, 400)

                with self.assertRaises(urllib.error.HTTPError) as cm:
                    get("/api/memories?event=999")
                self.assertEqual(cm.exception.code, 404)

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                self.assertIn('href="#memories"', html)
                self.assertIn('src="/web/memories.js"', html)
            finally:
                httpd.shutdown()
                httpd.server_close()

        css = (server.WEB / "photos.css").read_text()
        org_js = (server.WEB / "organize.js").read_text()
        self.assertIn("body.in-memories", css)
        self.assertIn('S.view === "memories"', org_js)


class MomentTests(unittest.TestCase):
    """What counts as a memory: no forwards or documents, no copy dates, no one-picture events."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="photolib-moments-", ignore_cleanup_errors=True)
        self.con = pdb.connect(Path(self.td.name) / "test.db")
        self.vec_of, self.n = {}, 0
        with self.con:
            for pid in (1, 2):
                self.con.execute("""INSERT INTO proposal(id, key, kind, path, t0, t1, status, created)
                                    VALUES (?, ?, 'event', '2017/2017-07 July', ?, ?, 'approved', 1)""",
                                 (pid, f"ev:{pid}", _ms(2017, 7, 10 + pid), _ms(2026, 3, 22)))

    def tearDown(self):
        self.con.close()
        self.td.cleanup()

    def add(self, pid, ms, name=None, vec=None, camera="Lenovo", face=False, fav=0):
        self.n += 1
        mid = self.n
        with self.con:
            self.con.execute("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok, width, height,
                                camera_make, favourite) VALUES (?,?,?,'image','jpeg',?,1,4000,3000,?,?)""",
                             (mid, f"Photos/x/{name or f'P{mid}.jpg'}", H(mid), ms, camera, fav))
            self.con.execute("INSERT INTO proposal_item(media_id, proposal_id, status) VALUES (?, ?, 'approved')", (mid, pid))
            if face:
                self.con.execute("INSERT INTO face(media_id, x, y, w, h, source, score) VALUES (?, .1, .1, .2, .2, 'ours', .9)", (mid,))
        self.vec_of[H(mid)] = PHOTO_V if vec is None else vec
        return mid

    def get(self, **kw):
        return memories.memories(self.con, today=kw.pop("today", REF), clip_index=FakeClip(self.vec_of), **kw)

    def test_a_quote_and_a_copied_forward_are_not_a_memory(self):
        self.add(1, _ms(2017, 7, 11), vec=E[7], camera=None)
        self.add(1, _ms(2026, 3, 22), name="IMG-20170801-WA0004.jpg", camera=None)
        for _ in range(3):
            self.add(2, _ms(2017, 7, 12))
        self.assertEqual([c["id"] for c in self.get()["events"]], [2])

    def test_dates_come_from_the_photos_shown(self):
        ids = [self.add(1, _ms(2017, 7, 11, 9 + k)) for k in range(3)]
        wa = self.add(1, _ms(2026, 3, 22), name="IMG-20170712-WA0001.jpg", camera=None)
        self.add(1, _ms(2026, 3, 22))                                   # a camera photo of another year
        self.add(1, _ms(2017, 7, 11), vec=E[6])                         # a document
        card = self.get()["events"][0]
        self.assertEqual((card["n"], datetime.date.fromtimestamp(card["t1"])), (4, datetime.date(2017, 7, 12)))
        ev = self.get(event_id=1)
        self.assertEqual(ev["id"], ids + [wa])
        self.assertEqual(datetime.date.fromtimestamp(ev["t"][-1]), datetime.date(2017, 7, 12))
        self.assertEqual(ev["event"]["left_out"], 2)

    def test_on_this_day_uses_the_name_not_the_copy_date(self):
        wa = self.add(1, _ms(2026, 3, 22), name="IMG-20170801-WA0004.jpg", camera=None)
        self.assertEqual(self.get(today="2027-03-22")["id"], [])
        self.assertEqual(self.get(today="2027-08-01")["id"], [wa])

    def test_people_by_a_sign_stay_and_so_do_favourites(self):
        half = _unit(E[7] + 0.97 * E[4])                                # a little more meme than photo: p about 0.89
        sign, poster = self.add(1, _ms(2017, 7, 11), vec=half, face=True), self.add(1, _ms(2017, 7, 11), vec=half)
        loved = self.add(1, _ms(2017, 7, 11), vec=E[7], fav=1)
        ev = self.get(event_id=1)
        self.assertEqual(set(ev["id"]), {sign, loved})
        self.assertNotIn(poster, ev["id"])
        self.assertEqual([c["id"] for c in self.get()["events"]], [1])  # only two, but one is a favourite


# ---------- Stories ----------

DIM = 8
E = np.eye(DIM, dtype=np.float32)
PHOTO_V = E[4]                       # what an ordinary photo looks like to the fake CLIP


def _unit(v):
    v = np.asarray(v, np.float32)
    return v / np.linalg.norm(v)


class FakeClip:
    """Enough of clip.Index for stories.py: ids, vecs, text_vec(prompt), classes(prompts)."""
    name = "fake"

    def __init__(self, vec_of):
        self.ids = sorted(vec_of)
        self.pos = {h: i for i, h in enumerate(self.ids)}
        self.vecs = np.stack([_unit(vec_of[h]) for h in self.ids])

    def text_vec(self, prompt):
        if prompt == stories.SMILES:
            return E[0]
        if prompt in [t[2] for t in stories.THEMES]:
            return E[1]
        return E[2]

    def classes(self, prompts):
        return {"meme": E[7], "document": E[6], "screenshot": E[5], "photo": E[4]}


H = lambda i: f"{i:064x}"
REF = datetime.date(2025, 5, 14)


class StoryLib:
    """A small library with everything a story recipe needs. vec_of: content_hash -> fake CLIP vector."""

    def __init__(self, con):
        self.con, self.vec_of, self.next = con, {}, 1000
        self.burst, self.junk = [], []

    def add(self, when, kind="image", fmt="jpeg", name=None, vec=None, rel=None, **cols):
        mid = self.next
        self.next += 1
        rel = rel or f"Photos/Lib/{name or f'IMG_{mid}.jpg'}"
        self.con.execute("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok, width, height,
                            camera_make, duration_s, favourite, rating) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (mid, rel, H(mid), kind, fmt, int(when.timestamp() * 1000), cols.get("thumb_ok", 1),
                          cols.get("w", 4000), cols.get("h", 3000), cols.get("camera", "Apple"), cols.get("dur"),
                          cols.get("fav", 0), cols.get("rating")))
        self.vec_of[H(mid)] = PHOTO_V + 0.05 * E[3] * (mid % 7) if vec is None else vec
        return mid

    def face(self, mid, person=None, source="user"):
        self.con.execute("INSERT INTO face(media_id, x, y, w, h, person_id, source, score) VALUES (?,?,?,?,?,?,?,0.9)",
                         (mid, 0.1, 0.1, 0.2, 0.2, person, source))


def _seed_stories(con):
    L = StoryLib(con)
    dt = datetime.datetime
    with con:
        con.execute("INSERT INTO person(id, name, auto) VALUES (1, 'Mira Sharma', 0), (2, 'Arjun Sharma', 0), (3, 'Unnamed 1', 1)")
        # On this day, 2023: a dozen moments through the day, then a burst of 10 shots 20 s apart.
        for k in range(12):
            L.add(dt(2023, 5, 14, 7, 0) + datetime.timedelta(minutes=50 * k))
        L.burst = [L.add(dt(2023, 5, 14, 20, 0) + datetime.timedelta(seconds=20 * k), fav=1) for k in range(10)]
        # Never in a story: a screenshot (name), a meme (CLIP), a trashed photo, a paired Live video, unreadable.
        L.junk += [L.add(dt(2023, 5, 14, 9, 5), fmt="png", name="Screenshot_20230514.png", camera=None)]
        L.junk += [L.add(dt(2023, 5, 14, 11, 33), vec=E[7])]
        L.junk += [L.add(dt(2023, 5, 14, 13, 1), rel="Photos/.photolib-trash/b1/IMG_T.jpg")]
        still = L.add(dt(2023, 5, 14, 15, 2))
        mov = L.add(dt(2023, 5, 14, 15, 2), kind="video", fmt="mov", dur=3)
        con.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (mov, still))
        con.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (still, mov))
        L.junk += [mov, L.add(dt(2023, 5, 14, 17, 40), thumb_ok=0)]
        con.execute("UPDATE media SET error = 'broken' WHERE id = ?", (L.junk[-1],))
        L.still = still
        # Mira & Arjun together on 9 different days over the years; Mira alone on 6 more.
        for k in range(9):
            mid = L.add(dt(2016 + k % 8, 1 + k, 3, 12), vec=_unit(E[0] + 0.4 * E[4]))     # smiling
            L.face(mid, 1); L.face(mid, 2); L.face(mid, 3, "auto")
        for k in range(6):
            mid = L.add(dt(2017 + k, 8, 20, 10))
            L.face(mid, 1)
        # Everyday photos: most of a library matches no particular prompt.
        for k in range(120):
            L.add(dt(2014, 1, 1, 12) + datetime.timedelta(days=3 * k))
        # Selfies with faces nobody named yet (smiles).
        for k in range(8):
            mid = L.add(dt(2020, 2, 1 + 3 * k, 16), vec=_unit(E[0] + 0.3 * E[4]))
            L.face(mid, None, "ours")
        # Golden hour photos (theme), and a trip to Goa over three days.
        for k in range(8):
            L.add(dt(2019, 10, 1 + k, 18), vec=_unit(E[1] + 0.3 * E[4]))
        con.execute("""INSERT INTO proposal(id, key, kind, path, name, place, t0, t1, status, created)
                       VALUES (300, 'trip:goa', 'trip', '2022/2022-11 Goa', 'Goa', 'Goa', ?, ?, 'proposed', 1)""",
                    (_ms(2022, 11, 2, 9), _ms(2022, 11, 4, 20)))
        for d in (2, 3, 4):
            con.execute("""INSERT INTO proposal(id, key, parent_id, kind, path, name, place, t0, t1, status, created)
                           VALUES (?, ?, 300, 'event', ?, 'Beach day', 'Goa', ?, ?, 'proposed', 1)""",
                        (300 + d, f"ev:goa:{d}", f"2022/2022-11 Goa/2022-11-0{d}", _ms(2022, 11, d, 9), _ms(2022, 11, d, 20)))
            for k in range(5):
                mid = L.add(dt(2022, 11, d, 9 + 2 * k))
                con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (?, ?, 'event', 'proposed')",
                            (mid, 300 + d))
    return L


class StoriesTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="photolib-stories-", ignore_cleanup_errors=True)   # Windows: a server thread's db handle
        self.db_path = Path(self.td.name) / "test.db"
        self.con = pdb.connect(self.db_path)
        self.L = _seed_stories(self.con)
        self.clip = FakeClip(self.L.vec_of)
        stories._CACHE.clear()

    def tearDown(self):
        self.con.close()
        self.td.cleanup()

    def get(self, day=REF, clip=True):
        return memories.memories(self.con, today=day, clip_index=self.clip if clip else None)["stories"]

    def test_mute_excludes_person_from_cached_stories_and_memories(self):
        hashes = {r[0] for r in self.con.execute(
            "SELECT content_hash FROM media JOIN face ON face.media_id=media.id WHERE person_id=1")}
        def shown():
            return {h for s in self.get() for h in s["slides"]["h"]}
        self.assertTrue(hashes & shown())
        with self.con:
            self.con.execute("UPDATE person SET mute_memories=1 WHERE id=1")
        self.assertFalse(hashes & shown())
        day = memories.memories(self.con, today=REF, clip_index=self.clip)
        self.assertFalse(hashes.intersection(day["h"]))
        for event in day["events"]:
            self.assertNotIn(event["cover"], hashes)
            self.assertFalse(hashes.intersection(memories.memories(self.con, event_id=event["id"])["h"]))
        with self.con:
            self.con.execute("UPDATE person SET mute_memories=0 WHERE id=1")
        self.assertTrue(hashes & shown())

    def test_every_recipe_and_the_story_schema(self):
        st = self.get()
        kinds = [s["kind"] for s in st]
        self.assertEqual(set(kinds), {"on_this_day", "trip", "together", "person", "smiles", "theme"})
        self.assertTrue(4 <= len(st) <= stories.MAX_STORIES)
        self.assertEqual(kinds[0], "on_this_day")
        cols = ("id", "h", "t", "v", "d", "ok", "l", "f", "r", "ro", "lp", "place")
        for s in st:
            for k in ("id", "kind", "title", "subtitle", "cover", "link", "n", "slides"):
                self.assertIn(k, s)
            sl = s["slides"]
            self.assertTrue(stories.MIN_SLIDES <= s["n"] <= stories.MAX_SLIDES, s)
            for c in cols:
                self.assertEqual(len(sl[c]), s["n"], c)
            self.assertIn(s["cover"], sl["h"])
            self.assertEqual(sl["t"], sorted(sl["t"]))                  # a story plays in time order
        by = {s["kind"]: s for s in st}
        self.assertEqual(by["on_this_day"]["title"], "2 years ago")
        self.assertEqual(by["trip"]["link"], "#memories/300")
        self.assertEqual(by["trip"]["title"], "Goa")
        self.assertEqual(len({datetime.date.fromtimestamp(t) for t in by["trip"]["slides"]["t"]}), 3)   # all its days
        self.assertEqual(by["together"]["title"], "With Mira & Arjun")
        self.assertEqual(by["person"]["link"], "#people/1")
        # No photo appears in two stories.
        allh = [h for s in st for h in s["slides"]["h"]]
        self.assertEqual(len(allh), len(set(allh)))

    def test_junk_trash_live_videos_and_unreadable_never_play(self):
        st = self.get()
        ids = {i for s in st for i in s["slides"]["id"]}
        self.assertFalse(ids & set(self.L.junk), ids & set(self.L.junk))
        otd = next(s for s in st if s["kind"] == "on_this_day")
        k = otd["slides"]["id"].index(self.L.still) if self.L.still in otd["slides"]["id"] else None
        if k is not None:                                               # the still is there, marked Live, with its video
            self.assertEqual(otd["slides"]["l"][k], 1)
            self.assertEqual(otd["slides"]["lp"][k], self.L.junk[3])

    def test_bursts_are_thinned_to_one_moment(self):
        otd = self.get()[0]
        t = otd["slides"]["t"]
        self.assertTrue(all(b - a >= stories.NEAR_S for a, b in zip(t, t[1:])), t)
        self.assertLessEqual(len(set(otd["slides"]["id"]) & set(self.L.burst)), 1)
        for a in t:
            self.assertLessEqual(sum(1 for b in t if abs(a - b) < stories.WINDOW_S), stories.PER_WINDOW)

    def test_same_day_same_stories(self):
        a = self.get()
        stories._CACHE.clear()
        b = self.get()
        self.assertEqual(a, b)
        stories._CACHE.clear()
        week = self.get(datetime.date(2025, 5, 16))                     # nothing on the day: the same week instead
        self.assertEqual(week[0]["title"], "This week, 2 years ago")
        far = self.get(datetime.date(2025, 9, 1))
        self.assertNotIn("on_this_day", [s["kind"] for s in far])

    def test_favourite_updates_the_heart_without_reshuffling(self):
        a = self.get()
        sid = a[1]["slides"]["id"][0]
        with self.con:
            self.con.execute("UPDATE media SET favourite = 1 - favourite WHERE id = ?", (sid,))
        b = self.get()
        self.assertEqual([s["slides"]["id"] for s in a], [s["slides"]["id"] for s in b])
        self.assertNotEqual(a[1]["slides"]["f"][0], b[1]["slides"]["f"][0])

    def test_without_clip_or_faces_the_other_recipes_still_run(self):
        no_clip = self.get(clip=False)
        self.assertEqual({s["kind"] for s in no_clip}, {"on_this_day", "trip", "together", "person"})
        with self.con:
            self.con.execute("DELETE FROM face")
        stories._CACHE.clear()
        bare = self.get(clip=False)
        self.assertEqual({s["kind"] for s in bare}, {"on_this_day", "trip"})
        smiles_only_clip = self.get()                                   # CLIP but no faces: smiles still possible
        self.assertIn("smiles", {s["kind"] for s in smiles_only_clip})

    def test_empty_library_has_no_stories(self):
        con = pdb.connect(Path(self.td.name) / "empty.db")
        try:
            res = memories.memories(con, today=REF, clip_index=None)
            self.assertEqual(res["stories"], [])
            self.assertEqual(res["id"], [])
        finally:
            con.close()

    def test_http_payload_keeps_old_fields_and_adds_stories(self):
        local = threading.local()

        def get_db():
            if not hasattr(local, "c"):
                c = sqlite3.connect(self.db_path, check_same_thread=False)
                c.row_factory = sqlite3.Row
                local.c = c
            return local.c

        with mock.patch.object(server, "db", get_db), mock.patch.object(memories, "_clip_index", lambda: self.clip):
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/api/memories?day=2025-05-14",
                                            timeout=10) as r:
                    data = json.load(r)
            finally:
                httpd.shutdown()
                httpd.server_close()
        for k in ("id", "h", "t", "v", "d", "ok", "l", "f", "r", "ro", "day", "ref_date", "g", "years",
                  "on_this_day", "events", "stories"):
            self.assertIn(k, data)
        self.assertEqual(data["ref_date"], "2025-05-14")
        self.assertEqual(len(data["stories"]), 6)
        self.assertTrue(server.PHONE_GET.match("/api/memories"))         # the phone gets stories too


if __name__ == "__main__":
    unittest.main(verbosity=2)
