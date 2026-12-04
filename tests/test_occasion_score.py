"""Occasion scoring (photolib/occasion_score.py): the rules on made-up evidence, then gathering from a temp DB.

Run:  ./run.command unittest discover -s app/tests -v
"""
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import numpy as np

from photolib import db as pdb
from photolib import occasion_score as sc
from photolib import occasions as oc

D = date.fromisoformat


def ev(days, photos=40, indexed=None, looks=None, text=None, family=0, crowd=0, person=None, region=None,
       has_index=True):
    """Evidence with `family` named people in 3 photos each, `crowd` photos with 6 faces, and `person`
    (name, photos) named in that many photos."""
    hs = [f"h{i}" for i in range(photos)]
    named, names, faces = {}, {}, {}
    for p in range(family):
        names[p + 1] = f"P{p + 1}"
        for h in hs[p * 3:p * 3 + 3]:
            named.setdefault(h, set()).add(p + 1)
    for h in hs[:crowd]:
        faces[h] = 6
    if person:
        names[99] = person[0]
        for h in hs[:person[1]]:
            named.setdefault(h, set()).add(99)
    return sc.Evidence(days=[D(d) for d in days], photos=photos, indexed=photos if indexed is None else indexed,
                       has_index=has_index, looks=looks or {}, text={k: {"t1": w} for k, w in (text or {}).items()},
                       faces=faces, named=named, names=names, region=region)


class ScoreRules(unittest.TestCase):
    def test_dashain_sure_with_three_kinds(self):
        r = sc.score(ev(["2024-10-12"], looks={"dashain": 15}, text={"dashain": ["विजया दशमी"]}, family=4))
        self.assertEqual((r.status, r.occasion, r.level, r.name), ("labelled", "dashain", "sure", "Dashain"))
        self.assertEqual(sorted(r.clues), ["date", "faces", "looks", "text"])
        self.assertEqual(r.clues["date"]["fit"], "main")
        self.assertEqual(r.clues["faces"]["named"], 4)

    def test_region_names_it(self):
        r = sc.score(ev(["2024-10-12"], looks={"dashain": 15}, family=4, region=oc.INDIA))
        self.assertEqual(r.name, "Dussehra")
        r = sc.score(ev(["2024-11-01"], looks={"tihar": 12}, family=4, region=oc.NEPALI))
        self.assertEqual(r.name, "Tihar")

    def test_festival_needs_its_date(self):
        """Festive photos (tika, red clothes) in March are not Dashain, however festive."""
        r = sc.score(ev(["2024-03-12"], looks={"dashain": 30}, text={"dashain": ["dashain"]}, family=5))
        self.assertNotEqual(r.occasion, "dashain")
        self.assertNotIn("dashain", [c[0] for c in r.candidates])

    def test_date_alone_labels_nothing(self):
        r = sc.score(ev(["2024-10-12"]))
        self.assertEqual(r.status, "none")

    def test_date_and_company_is_just_a_family_day(self):
        """The real library had Saga Dawa for 1 photo and Losoong for a trip, on date and faces alone."""
        self.assertEqual(sc.score(ev(["2024-10-12"], family=4)).status, "none")
        self.assertEqual(sc.score(ev(["2024-05-23"], crowd=30)).status, "none")

    def test_looks_need_enough_photos(self):
        # 2 of 40 photos look festive: below both the share and the minimum count.
        r = sc.score(ev(["2024-10-12"], looks={"dashain": 2}, text={"dashain": ["dashain"]}))
        self.assertEqual(sorted(r.clues), ["date", "text"])
        self.assertEqual(r.level, "likely")
        # A 5-photo event can't be judged by looks at all.
        r = sc.score(ev(["2024-10-12"], photos=5, looks={"dashain": 5}))
        self.assertEqual(r.status, "none")

    def test_wedding_during_tihar_is_a_wedding(self):
        r = sc.score(ev(["2024-11-01"], looks={"wedding": 20, "tihar": 12}, text={"wedding": ["शुभ विवाह"]}, crowd=20))
        self.assertEqual((r.occasion, r.level), ("wedding", "sure"))
        self.assertIn("tihar", [c[0] for c in r.candidates])       # Tihar was considered, and lost

    def test_birthday_is_someones(self):
        r = sc.score(ev(["2024-06-03"], looks={"birthday": 12}, text={"birthday": ["happy birthday"]},
                        person=("Mira", 25)))
        self.assertEqual((r.occasion, r.level, r.name), ("birthday", "sure", "Mira's birthday"))
        r = sc.score(ev(["2024-06-03"], looks={"birthday": 12}, text={"birthday": ["happy birthday"]}))
        self.assertNotEqual(r.occasion, "birthday")              # a cake but nobody named: no birthday
        # The real library: "Niraj's birthday" from looks and one person (the owner) in most photos. Wrong.
        r = sc.score(ev(["2021-07-02"], photos=15, looks={"birthday": 8}, person=("Niraj", 12)))
        self.assertNotEqual(r.occasion, "birthday")

    def test_no_image_index_caps_at_likely(self):
        r = sc.score(ev(["2024-10-12"], text={"dashain": ["dashain"]}, family=4, indexed=0, has_index=False))
        self.assertEqual((r.occasion, r.level), ("dashain", "likely"))

    def test_waiting_for_index(self):
        r = sc.score(ev(["2024-10-12"], text={"dashain": ["dashain"]}, family=4, indexed=5))
        self.assertEqual(r.status, "waiting")
        r = sc.score(ev(["2024-10-12"], text={"dashain": ["dashain"]}, family=4, indexed=30, looks={"dashain": 10}))
        self.assertEqual(r.status, "labelled")

    def test_too_close_to_call(self):
        """Losar and Sonam Lhosar fell on the same day in 2024: equal evidence for both suggests neither."""
        r = sc.score(ev(["2024-02-10"], text={"losar": ["losar"], "sonam_lhosar": ["sonam lhosar"]}))
        self.assertEqual(r.status, "too_close")
        self.assertIsNone(r.occasion)

    def test_trek(self):
        r = sc.score(ev(["2023-04-10", "2023-04-11", "2023-04-12"], looks={"trek": 25}))
        self.assertEqual(r.status, "none")                           # two days of hills: not evidence enough
        r = sc.score(ev(["2023-04-10", "2023-04-11", "2023-04-12"], looks={"trek": 25}, text={"trek": ["goechala"]}))
        self.assertEqual((r.occasion, r.level), ("trek", "likely"))
        r = sc.score(ev(["2023-04-10"], looks={"trek": 25}))          # an afternoon walk is not a trek
        self.assertNotEqual(r.occasion, "trek")

    def test_regional_festival_only_in_its_region(self):
        """Losoong is a Sikkim festival: the same December day in Guwahati is not Losoong."""
        e = dict(looks={"losoong": 12}, text={"losoong": ["losoong"]}, crowd=20)
        self.assertEqual(sc.score(ev(["2024-12-31"], region=oc.INDIA, **e)).status, "none")
        self.assertEqual(sc.score(ev(["2024-12-31"], region=oc.NEPALI, **e)).occasion, "losoong")
        self.assertEqual(sc.score(ev(["2024-12-31"], region=None, **e)).occasion, "losoong")    # no GPS: home
        # A festival of both regions still counts away from home, under the local name.
        r = sc.score(ev(["2024-11-01"], region=oc.INDIA, looks={"tihar": 12}, family=4))
        self.assertEqual(r.name, "Diwali")

    def test_named_folder_needs_sure(self):
        e = dict(looks={"wedding": 12}, crowd=20)
        self.assertEqual(sc.score(ev(["2024-03-30"], **e)).occasion, "wedding")
        r = sc.score(sc.Evidence(**{**ev(["2024-03-30"], **e).__dict__, "folder_named": True}))
        self.assertEqual((r.status, r.candidates[0][0]), ("kept_name", "wedding"))
        e["text"] = {"wedding": ["wedding"]}
        r = sc.score(sc.Evidence(**{**ev(["2024-03-30"], **e).__dict__, "folder_named": True}))
        self.assertEqual((r.status, r.level), ("labelled", "sure"))

    def test_graduation_or_school_event_is_a_school_event(self):
        r = sc.score(ev(["2025-08-13"], looks={"graduation": 12, "school_event": 12}, crowd=20))
        self.assertEqual((r.status, r.occasion), ("labelled", "school_event"))
        self.assertEqual(r.runner_up, "graduation")

    def test_looks_must_be_unusual_for_this_library(self):
        """The real library: 'traditional clothes' made 73% of an ordinary family day look like Losar. When a third
        of all your photos look like Losar, an event needs twice that before its looks count."""
        e = ev(["2025-02-28"], looks={"losar": 24}, text={"losar": ["losar"]})        # 60% of 40 photos
        self.assertEqual(sorted(sc.score(e).clues), ["date", "looks", "text"])
        e.looks_base = {"losar": 0.35}
        r = sc.score(e)
        self.assertEqual(sorted(r.clues), ["date", "text"])
        e.looks_base = {"losar": 0.2}
        r = sc.score(e)
        self.assertEqual((sorted(r.clues), r.clues["looks"]["lift"]), (["date", "looks", "text"], 3.0))

    def test_dateless_occasion_must_be_the_top_look(self):
        """The real library, 2024-08-12: festive clothes lift every prompt; temple 7.9x, teej 4.6x, puja and wedding
        lower, and puja vs wedding came out too close. Neither is the day's clear look: say nothing."""
        base = {"temple": 0.07, "teej": 0.14, "puja": 0.12, "wedding": 0.10, "losar": 0.24}
        e = ev(["2024-08-12"], photos=100, looks={"temple": 55, "teej": 65, "puja": 40, "wedding": 35, "losar": 73},
               crowd=40)
        e.looks_base = base
        self.assertEqual(sc.score(e).status, "none")
        # 2025-08-01: school event 100% vs 5% of the library (20x), the next 7x: a school event.
        e = ev(["2025-08-01"], photos=24, looks={"school_event": 24, "janai_purnima": 22, "losar": 16}, crowd=9)
        e.looks_base = {"school_event": 0.05, "janai_purnima": 0.13, "losar": 0.24}
        self.assertEqual(sc.score(e).occasion, "school_event")
        # A festival's look needn't be the top one: its date says which festival (Dashain 2022-10-05: 3.8x, puja 6.7x).
        e = ev(["2022-10-05"], photos=100, looks={"dashain": 83, "puja": 80}, family=5)
        e.looks_base = {"dashain": 0.22, "puja": 0.12}
        r = sc.score(e)
        self.assertEqual((r.occasion, r.level), ("dashain", "sure"))

    def test_rare_look_does_not_win_on_noise(self):
        """Run 4: graduation (2.5% of the library) took three school events from school event (5%) on the same looks."""
        e = ev(["2024-02-17"], photos=111, looks={"graduation": 42, "school_event": 40, "losar": 30}, crowd=40)
        e.looks_base = {"graduation": 0.025, "school_event": 0.05, "losar": 0.24}
        self.assertEqual(sc.score(e).occasion, "school_event")

    def test_company_alone_says_nothing(self):
        r = sc.score(ev(["2024-06-03"], crowd=30, family=5))
        self.assertEqual(r.status, "none")


class Folders(unittest.TestCase):
    def test_folder_for(self):
        self.assertEqual(sc.folder_for("2025/2025-10-02 Gangtok", "Dashain", "Gangtok"), "2025-10-02 Dashain at Gangtok")
        self.assertEqual(sc.folder_for("2025/2025-10-02", "Dashain", None), "2025-10-02 Dashain")
        self.assertEqual(sc.folder_for("2025/2025-10-02 Singtam", "Dashain", "Singtam, Sikkim"),
                         "2025-10-02 Dashain at Singtam")
        self.assertEqual(sc.folder_for("2024/2024-10-31 Guwahati", "Diwali in Guwahati", "Guwahati"),
                         "2024-10-31 Diwali in Guwahati")

    def test_why_never_shows_other_text(self):
        w = sc.why({"date": {"fit": "main", "festival": "dashain"}, "text": {"photos": 2, "words": ["विजया दशमी"]},
                    "looks": {"photos": 21, "of": 24, "share": 0.88, "lift": 3.8},
                    "faces": {"kind": "family", "named": 5, "who": ["Aama", "Baba", "Didi", "Bhai", "Mama"]}})
        self.assertEqual(w, ["Its date: Dashain (the main day)", "Words in the photos: “विजया दशमी”",
                             "How the photos look: 21 of 24, 3.8× more than usual for you",
                             "Family: Aama, Baba, Didi, Bhai and others"])

    def test_label(self):
        self.assertEqual(sc.folder_label("2024/2024-03-30 Meghalaya trip"), "Meghalaya trip")
        self.assertEqual(sc.folder_label("2024/2024-08-12"), "")
        self.assertEqual(sc.folder_label("2017/2017-07 July"), "July")

    def test_month_folders(self):
        self.assertTrue(sc.month_folder("2017/2017-07 July"))
        self.assertTrue(sc.month_folder("2017/2017-07"))
        self.assertFalse(sc.month_folder("2017/2017-07-23"))
        self.assertFalse(sc.month_folder("2017/2017-07-23 July"))
        self.assertFalse(sc.month_folder("2017/2017-07 Goa trip"))

    def test_day(self):
        self.assertEqual(sc.folder_day("2018/2018-05-01 Singtam"), date(2018, 5, 1))
        self.assertIsNone(sc.folder_day("2017/2017-07 July"))

    def test_named(self):
        self.assertTrue(sc.is_named("2024/2024-03-30 Meghalaya trip", None))
        self.assertTrue(sc.is_named("2022/2022-12-19 Tamil Nadu & Meghalaya trip", "Chennai"))
        self.assertFalse(sc.is_named("2024/2024-10-31 Guwahati", "Guwahati"))
        self.assertFalse(sc.is_named("2024/2024-10-31 Singtam, Sikkim", "Singtam, Sikkim"))
        self.assertFalse(sc.is_named("2024/2024-08-12", None))
        self.assertTrue(sc.is_named("2024/2024-08-12", None, edited=1))


# ---------- gathering ----------

class FakeIndex:
    """A CLIP index stand-in: Dashain prompts point one way, generic and junk prompts another, every other occasion a
    third; festive photos lie along the first, ordinary ones along the second."""
    E = np.eye(3, dtype=np.float32)

    def __init__(self, festive, plain, rest=40):
        """rest: other ordinary photos in the library (the rest of the index), for the library-wide baseline."""
        self.pos = {h: i for i, h in enumerate(festive + plain)}
        self.vecs = np.stack([self.E[0]] * len(festive) + [self.E[1]] * (len(plain) + rest))

    def classes(self, prompts):
        base = set(oc.GENERIC_PROMPTS + oc.JUNK_PROMPTS)
        return {k: self.E[0] if k == "dashain" else self.E[1] if k in base else self.E[2] for k in prompts}


def _ms(y, m, d, hh=12):
    return int(datetime(y, m, d, hh).timestamp() * 1000)


class Gathering(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="photolib-occ-", ignore_cleanup_errors=True)
        self.db = pdb.connect(Path(self.td.name) / "t.db")
        db = self.db
        with db:
            for i in range(1, 13):
                h = f"{i:064x}"
                db.execute("""INSERT INTO media(id, rel_path, content_hash, kind, format, width, height, taken_ms,
                              lat, lon, thumb_ok, camera_make) VALUES (?,?,?,?,?,?,?,?,?,?,1,'Apple')""",
                           (i, f"Photos/dump/IMG_{i}.jpg", h, "image", "jpeg", 4032, 3024,
                            _ms(2024, 10, 12, 9 + i % 8), 27.33, 88.61))
            # 13: a copy of 1 at another path (counts once); 14: trashed; 15: a screenshot (junk)
            db.execute("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok)
                          VALUES (13, 'Photos/other/IMG_1.jpg', ?, 'image', 'jpeg', ?, 1)""", (f"{1:064x}", _ms(2024, 10, 12)))
            db.execute("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok)
                          VALUES (14, 'Photos/.photolib-trash/b/IMG_14.jpg', ?, 'image', 'jpeg', ?, 1)""",
                       (f"{14:064x}", _ms(2024, 10, 12)))
            db.execute("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok)
                          VALUES (15, 'Photos/dump/Screenshot_1.png', ?, 'image', 'png', ?, 1)""",
                       (f"{15:064x}", _ms(2024, 10, 12)))
            db.execute("""INSERT INTO proposal(id, key, kind, path, name, place, t0, t1, status, created)
                          VALUES (1, 'event:2024-10-12:1', 'event', '2024/2024-10-12 Gangtok', NULL, 'Gangtok', ?, ?,
                          'proposed', 0)""", (_ms(2024, 10, 12, 9), _ms(2024, 10, 12, 17)))
            for mid in range(1, 16):
                db.execute("INSERT INTO proposal_item(media_id, proposal_id, status) VALUES (?, 1, 'proposed')", (mid,))
            # Text: a banner in photo 2.
            sid = db.execute("INSERT INTO ocr_scan(content_hash, chars, at) VALUES (?, 20, 0)", (f"{2:064x}",)).lastrowid
            db.execute("INSERT INTO ocr_text(rowid, text) VALUES (?, ?)", (sid, "शुभ विजया दशमी २०८१"))
            # Faces: Aama, Baba, Didi in photos 1-4 (Didi's face in photo 4 marked "not a face": ignored).
            for pid, nm in ((1, "Aama"), (2, "Baba"), (3, "Didi")):
                db.execute("INSERT INTO person(id, name) VALUES (?, ?)", (pid, nm))
            fid = 0
            for mid, pid, src in ((1, 1, "user"), (2, 1, "user"), (2, 2, "user"), (3, 2, "user"), (3, 3, "user"),
                                  (4, 3, "rejected"), (5, 3, "user"), (6, None, "ours")):
                fid += 1
                db.execute("INSERT INTO face(id, media_id, person_id, source) VALUES (?,?,?,?)", (fid, mid, pid, src))

    def tearDown(self):
        self.db.close()
        self.td.cleanup()

    def junk(self, row, paper):
        return row["rel_path"].rsplit("/", 1)[1].lower().startswith("screenshot")

    def test_evidence_and_label(self):
        festive = [f"{i:064x}" for i in (1, 2, 3, 4, 5)]
        plain = [f"{i:064x}" for i in range(6, 13)]
        e = sc.evidence(self.db, 1, FakeIndex(festive, plain), junk=self.junk,
                        geo_name=lambda lat, lon: {"state": "Sikkim", "country": "India"})
        self.assertEqual(e.photos, 12)                          # 12 hashes: copy once, no trash, no screenshot
        self.assertEqual((e.indexed, e.has_index), (12, True))
        self.assertEqual(e.days, [date(2024, 10, 12)])
        self.assertEqual(e.region, oc.NEPALI)
        self.assertEqual(e.looks, {"dashain": 5})
        self.assertEqual(e.text, {"dashain": {f"{2:064x}": ["विजया दशमी"]}})
        self.assertEqual(e.named[f"{3:064x}"], {2, 3})
        self.assertNotIn(f"{4:064x}", e.named)                  # the rejected face doesn't count
        self.assertEqual(e.faces[f"{6:064x}"], 1)
        r = sc.score(e)
        self.assertEqual((r.status, r.occasion, r.level, r.name), ("labelled", "dashain", "sure", "Dashain"))
        self.assertEqual(r.clues["faces"]["who"], ["Aama", "Baba", "Didi"])

    def test_no_index_no_gps(self):
        with self.db:
            self.db.execute("UPDATE media SET lat = NULL, lon = NULL")
        e = sc.evidence(self.db, 1, None, junk=self.junk, geo_name=lambda lat, lon: self.fail("no GPS: no lookup"))
        self.assertEqual((e.indexed, e.has_index, e.looks, e.region), (0, False, {}, None))
        r = sc.score(e)
        self.assertEqual((r.occasion, r.level, r.name), ("dashain", "likely", "Dashain"))

    def test_folder_is_one_unit(self):
        """Two proposals for one approved folder (the real library split 'Meghalaya trip' this way) are scored as one."""
        with self.db:
            self.db.execute("""INSERT INTO proposal(id, key, kind, path, place, t0, t1, status, created)
                               VALUES (2, 'event:2024-10-12:2', 'event', '2024/2024-10-12 Gangtok', 'Gangtok', ?, ?,
                               'approved', 0)""", (_ms(2024, 10, 12, 18), _ms(2024, 10, 12, 19)))
            self.db.execute("UPDATE proposal_item SET proposal_id = 2 WHERE media_id IN (11, 12)")
            self.db.execute("""INSERT INTO proposal(id, key, kind, path, t0, t1, status, created)
                               VALUES (3, 'event:2017-07-23:1', 'event', '2017/2017-07 July', ?, ?, 'approved', 0)""",
                            (_ms(2017, 7, 23), _ms(2026, 3, 22)))
        units = sc.events(self.db)
        self.assertEqual([(u["ids"], u["named"]) for u in units], [([1, 2], False)])    # the month folder left out
        e = sc.evidence(self.db, units[0]["ids"], None, junk=self.junk, geo_name=lambda lat, lon: {})
        self.assertEqual(e.photos, 12)

    def test_readonly_connection(self):
        """The dry run must not upgrade or write the library (it once would have added the text tables)."""
        from unittest import mock
        path = Path(self.td.name) / "t.db"
        with self.db:
            self.db.execute("DROP TABLE ocr_text")
            self.db.execute("DROP TABLE ocr_scan")
        self.db.close()                                              # the app has quit: its -wal and -shm are gone
        self.db = pdb.connect(path)
        self.db.close()
        before = path.read_bytes()
        with mock.patch.object(pdb, "DB_PATH", path), mock.patch.object(pdb, "FOUND", True):
            con = sc.connect_readonly()
        try:
            e = sc.evidence(con, 1, None, junk=self.junk, geo_name=lambda lat, lon: {})
            self.assertEqual(e.text, {})                             # no text tables: no text clue, no error
            with self.assertRaises(Exception):
                con.execute("CREATE TABLE x(y)")
        finally:
            con.close()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["t.db"])   # no -wal or -shm left behind

    def test_events_listing(self):
        self.assertEqual([r["id"] for r in sc.events(self.db, day=date(2024, 10, 12))], [1])
        self.assertEqual(sc.events(self.db, day=date(2024, 10, 13)), [])
        self.assertEqual([r["id"] for r in sc.events(self.db, year=2024)], [1])


class Storing(unittest.TestCase):
    """event_occasion: refresh after indexing, and your decisions (accept, edit, "Not this") surviving it."""
    setUp, tearDown, junk = Gathering.setUp, Gathering.tearDown, Gathering.junk
    KEY = "event:2024-10-12:1"

    def refresh(self):
        ix = FakeIndex([f"{i:064x}" for i in (1, 2, 3, 4, 5)], [f"{i:064x}" for i in range(6, 13)])
        return sc.refresh(self.db, ix, junk=self.junk, geo_name=lambda lat, lon: {"state": "Sikkim", "country": "India"})

    def row(self):
        return self.db.execute("SELECT * FROM event_occasion WHERE key = ?", (self.KEY,)).fetchone()

    def regroup(self):
        """A grouping run: the proposed proposal is replaced by a new one with the same key."""
        with self.db:
            self.db.execute("DELETE FROM proposal_item WHERE proposal_id = 1")
            self.db.execute("DELETE FROM proposal WHERE id = 1")
            self.db.execute("""INSERT INTO proposal(id, key, kind, path, place, t0, t1, status, created)
                               VALUES (7, ?, 'event', '2024/2024-10-12 Gangtok', 'Gangtok', ?, ?, 'proposed', 0)""",
                            (self.KEY, _ms(2024, 10, 12, 9), _ms(2024, 10, 12, 17)))
            for mid in range(1, 16):
                self.db.execute("INSERT INTO proposal_item(media_id, proposal_id, status) VALUES (?, 7, 'proposed')",
                                (mid,))

    def test_refresh_stores_and_is_quiet_the_second_time(self):
        self.assertEqual(self.refresh(), {"scored": 1, "changed": 1, "removed": 0})
        r = self.row()
        self.assertEqual((r["occasion"], r["name"], r["level"], r["state"], r["rules"]),
                         ("dashain", "Dashain", "sure", "suggested", sc.RULES))
        self.assertIn("date", json.loads(r["evidence"]))
        updated = r["updated"]
        self.assertEqual(self.refresh()["changed"], 0)
        self.assertEqual(self.row()["updated"], updated)

    def test_accepted_survives_a_regroup_and_new_evidence(self):
        self.refresh()
        sc.accept(self.db, self.KEY)
        self.regroup()
        with self.db:
            self.db.execute("DELETE FROM face")                        # the evidence changes: the label doesn't
        self.refresh()
        r = self.row()
        self.assertEqual((r["state"], r["occasion"], r["level"]), ("accepted", "dashain", "sure"))

    def test_not_this_is_never_suggested_again(self):
        self.refresh()
        self.assertEqual(sc.reject(self.db, self.KEY)["rejected"], ["dashain"])
        self.regroup()
        self.refresh()
        r = self.row()
        self.assertNotEqual(r["occasion"], "dashain")
        self.assertEqual((r["state"], json.loads(r["rejected"])), ("rejected", ["dashain"]))

    def test_edit_and_undo(self):
        self.refresh()
        with self.assertRaises(sc.LabelError):
            sc.edit(self.db, self.KEY, "  ")
        with self.assertRaises(sc.LabelError):
            sc.edit(self.db, self.KEY, "Didi's wedding", occasion="not_an_occasion")
        sc.edit(self.db, self.KEY, "  Didi's   wedding ", occasion="wedding")
        self.refresh()
        r = self.row()
        self.assertEqual((r["state"], r["name"], r["occasion"]), ("edited", "Didi's wedding", "wedding"))
        sc.undo(self.db, self.KEY)
        self.refresh()
        self.assertEqual((self.row()["state"], self.row()["name"]), ("suggested", "Dashain"))

    def test_gone_folders(self):
        """A suggestion for a folder that no longer exists goes; a decision stays (the key may come back)."""
        self.refresh()
        with self.db:
            self.db.execute("DELETE FROM proposal_item")
            self.db.execute("DELETE FROM proposal")
        self.assertEqual(self.refresh()["removed"], 1)
        self.assertIsNone(self.row())
        self.regroup()
        self.refresh()
        sc.accept(self.db, self.KEY)
        with self.db:
            self.db.execute("DELETE FROM proposal_item")
            self.db.execute("DELETE FROM proposal")
        self.refresh()
        self.assertEqual(self.row()["state"], "accepted")

    def p(self):
        return self.db.execute("SELECT id, key, path, place FROM proposal WHERE key = ?", (self.KEY,)).fetchone()

    def test_review_accept_renames_the_folder(self):
        self.refresh()
        shown = sc.for_review(self.db, [self.KEY])[self.KEY]
        self.assertEqual((shown["name"], shown["state"]), ("Dashain", "suggested"))
        self.assertTrue(shown["why"][0].startswith("Its date: Dashain"))
        r = sc.review_edit(self.db, self.p(), "accept")
        self.assertEqual(r["path"], "2024/2024-10-12 Dashain at Gangtok")
        over = self.db.execute("SELECT folder FROM review_override WHERE key = ?", (self.KEY,)).fetchone()
        self.assertEqual(over[0], "2024-10-12 Dashain at Gangtok")        # kept across regroups like any rename
        self.assertEqual(sc.for_review(self.db, [self.KEY])[self.KEY]["state"], "accepted")

    def test_review_edit_and_reject(self):
        self.refresh()
        r = sc.review_edit(self.db, self.p(), "edit", "Didi's wedding")
        self.assertEqual(r["path"], "2024/2024-10-12 Didi's wedding at Gangtok")
        self.assertEqual(self.row()["state"], "edited")
        sc.undo(self.db, self.KEY)
        self.refresh()
        sc.review_edit(self.db, self.p(), "reject")
        self.assertEqual(sc.for_review(self.db, [self.KEY]), {})                # nothing left to show
        with self.assertRaises(sc.LabelError):
            sc.review_edit(self.db, self.p(), "accept")

    def test_occasions_listing_and_approved_folders(self):
        """Auto mode approves without Review: the Occasions list shows approved folders too, and accepting there
        keeps the label without renaming the folder on disk."""
        with self.db:
            self.db.execute("UPDATE proposal SET status = 'approved'")
        self.refresh()
        L = sc.listing(self.db)
        self.assertEqual([(x["name"], x["state"], x["path"]) for x in L["secs"]],
                         [("Dashain", "suggested", "2024/2024-10-12 Gangtok")])
        self.assertEqual(len(L["id"]), 13)                                    # visible photos (no trash, one per copy)
        self.assertEqual(set(L["p"]), {0})
        p = self.db.execute("SELECT id, key, path, place, status FROM proposal WHERE key = ?", (self.KEY,)).fetchone()
        r = sc.review_edit(self.db, p, "accept")
        self.assertEqual(r["path"], "2024/2024-10-12 Gangtok")                   # not renamed
        self.assertIsNone(self.db.execute("SELECT 1 FROM review_override").fetchone())
        self.assertEqual(sc.listing(self.db)["secs"][0]["state"], "accepted")
        sc.reject(self.db, self.KEY)
        self.assertEqual(sc.listing(self.db)["secs"], [])

    def test_automatic_albums(self):
        """One album per occasion, filled without approving anything; removing photos is "Not this" for their folder."""
        with self.db:
            self.db.execute("UPDATE proposal SET status = 'approved'")
        self.refresh()
        A = sc.albums(self.db)
        self.assertEqual([(a["id"], a["name"], a["n"], a["folders"], a["auto"]) for a in A],
                         [("occ-dashain", "Dashain", 13, 1, True)])
        D = sc.album(self.db, "occ-dashain")
        self.assertEqual((D["album"]["name"], len(D["id"])), ("Dashain", 13))
        with self.assertRaises(LookupError):
            sc.album(self.db, "occ-nope")
        r = sc.album_remove(self.db, "occ-dashain", [D["id"][0]])
        self.assertEqual((r["removed"], r["keys"]), (1, [self.KEY]))
        self.assertEqual(sc.albums(self.db), [])
        self.refresh()                                                 # stays out after the next indexing run
        self.assertEqual(sc.albums(self.db), [])
        self.assertEqual(json.loads(self.row()["rejected"]), ["dashain"])

    def test_album_remove_undo(self):
        self.refresh()
        D = sc.album(self.db, "occ-dashain")
        r = sc.album_remove(self.db, "occ-dashain", D["id"][:2])
        sc.album_restore(self.db, r["keys"])                                   # older clients send keys
        self.assertEqual([a["id"] for a in sc.albums(self.db)], ["occ-dashain"])
        self.assertIsNone(self.row()["rejected"])
        self.assertEqual(sc.album_remove(self.db, "occ-dashain", [999999])["removed"], 0)   # not in it: nothing

    def test_album_undo_after_a_refresh(self):
        """Indexing runs every few minutes: one between Remove and Undo must not make Undo a no-op."""
        self.refresh()
        D = sc.album(self.db, "occ-dashain")
        r = sc.album_remove(self.db, "occ-dashain", D["id"][:1])
        self.refresh()
        sc.album_restore(self.db, r["undo"])
        self.assertEqual([a["id"] for a in sc.albums(self.db)], ["occ-dashain"])

    def test_album_undo_keeps_your_own_label(self):
        """A label you edited comes back as yours, not as a plain suggestion the next refresh may change."""
        self.refresh()
        sc.edit(self.db, self.KEY, "Dashain at Mama's", occasion="dashain")
        D = sc.album(self.db, "occ-dashain")
        r = sc.album_remove(self.db, "occ-dashain", D["id"][:1])
        sc.album_restore(self.db, r["undo"])
        row = self.row()
        self.assertEqual((row["state"], row["name"], row["occasion"]), ("edited", "Dashain at Mama's", "dashain"))
        self.assertEqual([a["id"] for a in sc.albums(self.db)], ["occ-dashain"])

    def test_album_restore_only_undoes_a_remove(self):
        """Restore takes its list from the client: it may only put back an occasion this folder said "Not this" to,
        with a name no longer than a rename allows."""
        self.refresh()
        before = dict(self.row())
        sc.album_restore(self.db, [{"key": self.KEY, "state": "edited", "occasion": "tihar", "name": "Forged"}])
        self.assertEqual(dict(self.row()), before)                            # never removed from Tihar: untouched
        D = sc.album(self.db, "occ-dashain")
        r = sc.album_remove(self.db, "occ-dashain", D["id"][:1])
        sc.album_restore(self.db, [u | {"name": "x" * 500} for u in r["undo"]])
        self.assertEqual(sc.albums(self.db), [])                              # too long a name: not restored
        sc.album_restore(self.db, r["undo"])
        self.assertEqual([a["id"] for a in sc.albums(self.db)], ["occ-dashain"])

    def test_nothing_to_accept(self):
        with self.assertRaises(sc.LabelError):
            sc.accept(self.db, "event:nope")


if __name__ == "__main__":
    unittest.main()
