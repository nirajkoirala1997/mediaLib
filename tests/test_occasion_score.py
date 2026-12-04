"""Occasion scoring (photolib/occasion_score.py): the rules on made-up evidence, then gathering from a temp DB.

Run:  ./run.command unittest discover -s app/tests -v
"""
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

    def test_date_and_family_is_only_a_question(self):
        r = sc.score(ev(["2024-10-12"], family=4))
        self.assertEqual((r.occasion, r.level), ("dashain", "likely"))

    def test_looks_need_enough_photos(self):
        # 2 of 40 photos look festive: below both the share and the minimum count.
        r = sc.score(ev(["2024-10-12"], looks={"dashain": 2}, text={"dashain": ["dashain"]}))
        self.assertEqual(sorted(r.clues), ["date", "text"])
        self.assertEqual(r.level, "likely")
        # A 5-photo event can't be judged by looks at all.
        r = sc.score(ev(["2024-10-12"], photos=5, looks={"dashain": 5}))
        self.assertEqual(r.status, "none")

    def test_wedding_during_tihar_is_a_wedding(self):
        r = sc.score(ev(["2024-11-01"], looks={"wedding": 20}, text={"wedding": ["शुभ विवाह"]}, crowd=20))
        self.assertEqual((r.occasion, r.level), ("wedding", "sure"))
        self.assertIn("tihar", [c[0] for c in r.candidates])       # Tihar was considered, and lost

    def test_birthday_is_someones(self):
        r = sc.score(ev(["2024-06-03"], looks={"birthday": 12}, text={"birthday": ["happy birthday"]},
                        person=("Mira", 25)))
        self.assertEqual((r.occasion, r.level, r.name), ("birthday", "sure", "Mira's birthday"))
        r = sc.score(ev(["2024-06-03"], looks={"birthday": 12}, text={"birthday": ["happy birthday"]}))
        self.assertNotEqual(r.occasion, "birthday")              # a cake but nobody named: no birthday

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
        self.assertEqual((r.occasion, r.level), ("trek", "likely"))
        r = sc.score(ev(["2023-04-10", "2023-04-11", "2023-04-12"], looks={"trek": 25}, text={"trek": ["goechala"]}))
        self.assertEqual((r.occasion, r.level), ("trek", "sure"))
        r = sc.score(ev(["2023-04-10"], looks={"trek": 25}))          # an afternoon walk is not a trek
        self.assertNotEqual(r.occasion, "trek")

    def test_company_alone_says_nothing(self):
        r = sc.score(ev(["2024-06-03"], crowd=30, family=5))
        self.assertEqual(r.status, "none")


# ---------- gathering ----------

class FakeIndex:
    """A CLIP index stand-in: Dashain prompts point one way, generic and junk prompts another, every other occasion a
    third; festive photos lie along the first, ordinary ones along the second."""
    E = np.eye(3, dtype=np.float32)

    def __init__(self, festive, plain):
        self.pos = {h: i for i, h in enumerate(festive + plain)}
        self.vecs = np.stack([self.E[0]] * len(festive) + [self.E[1]] * len(plain))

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

    def test_events_listing(self):
        self.assertEqual([r["id"] for r in sc.events(self.db, day=date(2024, 10, 12))], [1])
        self.assertEqual(sc.events(self.db, day=date(2024, 10, 13)), [])
        self.assertEqual([r["id"] for r in sc.events(self.db, year=2024)], [1])


if __name__ == "__main__":
    unittest.main()
