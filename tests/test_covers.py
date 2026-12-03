"""Folder and Organised covers: a pool of the best moments (smiles, faces, favourites), never junk when anything
better is there, never hidden or trashed, thinned against bursts; fast with cached signals. Temp DBs only.

Run:  ./run.command unittest discover -s app/tests -v
"""
import datetime
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from photolib import covers, db as pdb, review, server, stories
from test_memories import E, PHOTO_V, FakeClip, _unit

H = lambda i: f"{i:064x}"
T0 = datetime.datetime(2024, 3, 2, 9, 0)
SMILE_V = _unit(E[0] + 0.3 * E[4])


class Lib:
    def __init__(self, con):
        self.con, self.vec_of, self.next = con, {}, 1

    def add(self, rel, minutes, vec=None, kind="image", fmt="jpeg", fav=0, rating=None, faces=0, person=None,
            paper=None, thumb_ok=1, h=None):
        mid = self.next
        self.next += 1
        h = h or H(mid)
        self.con.execute("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok, width, height,
                            camera_make, favourite, rating) VALUES (?,?,?,?,?,?,?,4000,3000,'Apple',?,?)""",
                         (mid, rel, h, kind, fmt, int((T0 + datetime.timedelta(minutes=minutes)).timestamp() * 1000),
                          thumb_ok, fav, rating))
        self.vec_of.setdefault(h, PHOTO_V + 0.05 * E[3] * (mid % 7) if vec is None else vec)
        for k in range(faces):
            self.con.execute("INSERT INTO face(media_id, x, y, w, h, person_id, source, score) VALUES (?,?,?,?,?,?,?,0.9)",
                             (mid, 0.1, 0.1, 0.2, 0.2, person if k == 0 else None, "ours"))
        if paper is not None:
            self.con.execute("INSERT OR REPLACE INTO look(content_hash, paper) VALUES (?, ?)", (h, paper))
        return mid


def seed(con):
    L = Lib(con)
    with con:
        con.execute("INSERT INTO person(id, name, auto) VALUES (1, 'Mira', 0)")
        # Party: ordinary shots an hour apart, smiling faces, a burst of 8 smiles in one minute, junk that would
        # otherwise win (a favourite document, a 5-star meme, a screenshot), and a paired Live video.
        L.plain = [L.add(f"Photos/Party/IMG_{k}.jpg", 60 * k) for k in range(12)]
        L.smiles = [L.add(f"Photos/Party/SMILE_{k}.jpg", 60 * k + 30, vec=SMILE_V, faces=2, person=1 if k < 2 else None)
                    for k in range(6)]
        L.burst = [L.add(f"Photos/Party/BURST_{k}.jpg", 900 + k / 10, vec=SMILE_V, faces=2) for k in range(8)]
        L.junk = [L.add("Photos/Party/receipt.jpg", 5, fav=1, rating=5, paper=0.95),
                  L.add("Photos/Party/meme.jpg", 7, vec=E[7], fav=1, rating=5),
                  L.add("Photos/Party/Screenshot_2024.png", 9, fmt="png", fav=1, rating=5)]
        # Never covers: hidden, trashed, a hash both visible here and hidden, a Live companion video, no thumbnail.
        L.secret = [L.add("Photos/.photolib-hidden/Party/IMG_H.jpg", 11, vec=SMILE_V, fav=1, rating=5, faces=3, person=1),
                    L.add("Photos/.photolib-trash/b1/Photos/Party/IMG_T.jpg", 13, vec=SMILE_V, fav=1, rating=5, faces=3),
                    L.add("Photos/Party/nothumb.jpg", 15, vec=SMILE_V, fav=1, faces=3, thumb_ok=0)]
        still = L.add("Photos/Party/LIVE.heic", 17, fmt="heic")
        mov = L.add("Photos/Party/LIVE.mov", 17, kind="video", fmt="mov", fav=1, rating=5, faces=3)
        con.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (mov, still))
        con.execute("UPDATE media SET live_pair_id = ? WHERE id = ?", (still, mov))
        L.secret.append(mov)
        # Favourite with no faces, in its own folder with plain shots.
        L.fav = L.add("Photos/Walk/IMG_fav.jpg", 3000, fav=1)
        L.walk = [L.add(f"Photos/Walk/IMG_{k}.jpg", 3000 + 30 * (k + 1)) for k in range(5)]
        # Documents only: the pool falls back to them rather than staying empty.
        L.docs = [L.add(f"Photos/Docs/scan_{k}.jpg", 5000 + 60 * k, paper=0.9) for k in range(3)]
        # Organised proposals: an event per folder, a trip over two of them.
        con.execute("""INSERT INTO proposal(id, key, parent_id, kind, path, name, status, created)
                       VALUES (1, 'trip:x', NULL, 'trip', '2024/2024-03 Trip', 'Trip', 'proposed', 1),
                              (2, 'ev:a', 1, 'event', '2024/2024-03 Trip/2024-03-02', 'A', 'proposed', 1),
                              (3, 'ev:b', 1, 'event', '2024/2024-03 Trip/2024-03-04', 'B', 'proposed', 1)""")
        party = L.plain + L.smiles + L.burst + L.junk + L.secret
        for mid in party:
            con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (?, 2, 'event', 'proposed')", (mid,))
        for mid in [L.fav] + L.walk:
            con.execute("INSERT INTO proposal_item(media_id, proposal_id, reason, status) VALUES (?, 3, 'event', 'proposed')", (mid,))
    return L


class CoverTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="photolib-covers-")
        self.vol = Path(self.td.name)
        self.con = pdb.connect(self.vol / "test.db")
        self.L = seed(self.con)
        self.clip = FakeClip(self.L.vec_of)
        covers.reset()
        self.patches = [mock.patch.object(server, "db", lambda: self.con), mock.patch.object(server, "VOLUME", self.vol),
                        mock.patch.object(covers, "INDEX", None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        covers.reset()
        self.con.close()
        self.td.cleanup()

    def with_clip(self):
        covers.INDEX = self.clip
        self.assertIsNotNone(covers.clip_scores(self.clip, wait=True))

    def hashes(self, ids):
        return {H(i) for i in ids}

    def check_safe(self, pool):
        self.assertFalse(set(pool) & self.hashes(self.L.secret), pool)

    def test_smiles_and_faces_lead_junk_never_shows(self):
        self.with_clip()
        f = server.folders()["Photos/Party"]
        self.assertEqual(len(f["covers"]), covers.POOL_K)
        self.assertEqual(f["cover"], f["covers"][0])
        good = self.hashes(self.L.smiles + self.L.burst)
        self.assertTrue(set(f["covers"]) <= good, f["covers"])
        self.assertIn(f["cover"], self.hashes(self.L.smiles[:2]))        # named faces rank first
        self.check_safe(f["covers"])
        self.assertFalse(set(f["covers"]) & self.hashes(self.L.junk))

    def test_without_clip_faces_and_favourites_still_lead(self):
        f = server.folders()
        pool = set(f["Photos/Party"]["covers"])
        # Only CLIP recognises the meme (a 5-star favourite to every other signal); the receipt (paper) and the
        # screenshot (name rule) stay out without it, and the rest of the pool is faces.
        self.assertFalse(pool & self.hashes(self.L.junk[0::2]))
        self.assertTrue(pool - {H(self.L.junk[1])} <= self.hashes(self.L.smiles + self.L.burst), pool)
        self.assertEqual(f["Photos/Walk"]["cover"], H(self.L.fav))                    # no faces: the favourite
        self.assertEqual(len(f["Photos/Walk"]["covers"]), covers.POOL_K)
        self.assertEqual(set(f["Photos/Docs"]["covers"]), self.hashes(self.L.docs))   # only documents: still a cover

    def test_bursts_are_thinned(self):
        self.with_clip()
        for pool in (server.folders()["Photos/Party"]["covers"], review.tree(self.con)["p"][1]["covers"]):
            self.assertLessEqual(len(set(pool) & self.hashes(self.L.burst)), 1, pool)
            self.assertEqual(len(pool), len(set(pool)))

    def test_hidden_and_trashed_never_leak(self):
        self.with_clip()
        F = server.folders()
        for key, f in F.items():
            self.check_safe(f["covers"])
            self.assertNotIn(".photolib-", key)
        T = review.tree(self.con)
        for p in T["p"]:
            self.check_safe(p["covers"])
        # Hiding the best photo drops it from the pool at once (the state key changes, no stale cache).
        best = F["Photos/Party"]["cover"]
        mid = self.con.execute("SELECT id FROM media WHERE content_hash = ?", (best,)).fetchone()[0]
        with self.con:
            self.con.execute("UPDATE media SET rel_path = 'Photos/.photolib-hidden/Party/x.jpg' WHERE id = ?", (mid,))
        self.assertNotIn(best, server.folders()["Photos/Party"]["covers"])
        self.assertNotIn(best, [h for p in review.tree(self.con)["p"] for h in p["covers"]])

    def test_organised_pools_and_scores(self):
        self.with_clip()
        P = {p["id"]: p for p in review.tree(self.con)["p"]}
        self.assertEqual(P[1]["covers"], [])                               # the trip itself holds no files
        a, b = P[2], P[3]
        self.assertEqual(len(a["covers"]), len(a["cs"]))
        self.assertEqual(a["cs"], sorted(a["cs"], reverse=True))
        self.assertTrue(set(a["covers"]) <= self.hashes(self.L.smiles + self.L.burst))
        self.assertEqual(b["cover"], H(self.L.fav))
        self.assertGreater(a["cs"][0], b["cs"][-1])

    def test_rotation_has_variety(self):
        """The page picks from the pool per visit (photos.js pickCover): several distinct moments to pick from,
        and the same pool for the same library, so a visit costs no new work."""
        self.with_clip()
        one = server.folders()["Photos/Party"]["covers"]
        self.assertEqual(server.folders()["Photos/Party"]["covers"], one)
        times = sorted(r[0] for r in self.con.execute(f"SELECT taken_ms FROM media WHERE content_hash IN ({','.join('?' * len(one))})",
                                        one).fetchall())
        self.assertTrue(all(b - a >= covers.NEAR_MS for a, b in zip(times, times[1:])))
        js = (server.WEB / "photos.js").read_text()
        self.assertIn("function pickCover(", js)
        self.assertIn("pickCover(`org:${n.path}`, n.covers, n.cover)", (server.WEB / "organised.js").read_text())

    def test_clip_waits_in_background_never_in_a_request(self):
        slow = FakeClip(self.L.vec_of)
        started = []

        def text_vec(prompt, _orig=slow.text_vec):
            started.append(prompt)
            time.sleep(0.5)
            return _orig(prompt)
        slow.text_vec = text_vec
        covers.INDEX = slow
        t = time.perf_counter()
        f = server.folders()
        self.assertLess(time.perf_counter() - t, 0.4)                     # answered without waiting on CLIP
        self.assertIn("Photos/Party", f)
        for _ in range(50):
            if covers.clip_scores(slow) is not None:
                break
            time.sleep(0.05)
        self.assertIsNotNone(covers.clip_scores(slow))
        self.assertIn(stories.SMILES, started)

    def test_sandbox_db_never_loads_the_library_clip(self):
        with mock.patch.object(covers, "_default_index", side_effect=AssertionError("loaded the real CLIP")):
            server.folders()
            review.tree(self.con)

    def test_folders_stays_fast(self):
        rnd = random.Random(7)
        with self.con:
            rows = [(100000 + k, f"Photos/Big/{2010 + k % 12}/{k % 40:02d}/IMG_{k}.jpg", H(100000 + k), "image", "jpeg",
                     1_300_000_000_000 + k * 600_000, 1, rnd.random() < 0.05, rnd.choice([None, 0, 3, 5]))
                    for k in range(40000)]
            self.con.executemany("""INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok,
                                    favourite, rating) VALUES (?,?,?,?,?,?,?,?,?)""", rows)
            self.con.executemany("INSERT INTO face(media_id, x, y, w, h, source, score) VALUES (?,0.1,0.1,0.2,0.2,'ours',0.9)",
                                 [(100000 + k,) for k in range(0, 40000, 3)])
        server.folders()                                                   # fills the signal cache
        t = time.perf_counter()
        F = server.folders()
        dt = time.perf_counter() - t
        self.assertLess(dt, 2.5, f"/api/folders took {dt:.2f}s")
        self.assertEqual(len(F["Photos/Big"]["covers"]), covers.POOL_K)
        self.assertEqual(len(covers._SIG), 1)                             # the second call reused the signals


if __name__ == "__main__":
    unittest.main()
