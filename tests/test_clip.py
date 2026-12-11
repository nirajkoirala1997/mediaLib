"""Local CLIP. Temp DB, temp thumbnails and a fake encoder: never the real library or models.
One optional check runs the real tokenizer if the model files are present.

Run:  ./run.command unittest discover -s app/tests -v
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from photolib import clip, db as pdb, server

COLOURS = {"red": (220, 30, 30), "green": (30, 200, 40), "blue": (30, 40, 220), "white": (245, 245, 245)}
AXES = ("red", "green", "blue", "white")


def _unit(v):
    v = np.asarray(v, np.float32)
    return v / np.linalg.norm(v)


class FakeModel:
    """Embeds an image by its mean colour and a text by the colour words in it (4 dims)."""
    instances = 0

    def __init__(self, name, models_dir=None):
        self.name = name
        FakeModel.instances += 1

    def embed_images(self, images):
        out = []
        for im in images:
            r, g, b = np.asarray(im.convert("RGB"), np.float32).reshape(-1, 3).mean(0) / 255
            white = min(r, g, b)
            out.append(_unit([r - white, g - white, b - white, white + 1e-3]))
        return np.stack(out)

    def embed_texts(self, texts):
        out = []
        for t in texts:
            v = [1.0 if a in t else 0.0 for a in AXES]
            if not any(v):
                v = [0.25] * 4
            out.append(_unit(v))
        return np.stack(out)


class ClipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-clip-")
        self.root = Path(self.tmp.name)
        self.thumbs = self.root / "thumb"
        self.thumbs.mkdir()
        self.vectors = self.root / "vectors"
        self.db_path = self.root / "library.db"
        self.assertNotEqual(os.path.realpath(self.db_path), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.db_path)
        rows = [
            # id, rel_path, colour, kind
            (1, "Photos/A/red1.jpg", "red", "image"),
            (2, "Photos/A/red2.jpg", "red", "image"),
            (3, "Photos/A/green.jpg", "green", "image"),
            (4, "Photos/B/blue.jpg", "blue", "image"),
            (5, "Photos/B/doc.jpg", "white", "image"),
            (6, "Photos/.photolib-trash/x/A/red3.jpg", "red", "image"),     # trashed: never shown
            (7, "Photos/A/red1_copy.jpg", "red", "image"),                 # same content as 1
            (8, "Photos/A/LIVE.heic", "green", "image"),
            (9, "Photos/A/LIVE_3.mov", "green", "video"),                  # hidden behind 8
        ]
        self.hash = {}
        with self.db:
            for mid, rel, col, kind in rows:
                h = f"{(1 if mid == 7 else mid):064x}"
                self.hash[mid] = h
                Image.new("RGB", (320, 240), COLOURS[col]).save(self.thumbs / f"{h}.webp", "WEBP")
                self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, format, taken_ms, thumb_ok) "
                                "VALUES (?,?,?,?,?,?,1)", (mid, rel, h, kind, "jpeg", mid * 1000))
            self.db.execute("UPDATE media SET live_pair_id = 9 WHERE id = 8")
            self.db.execute("UPDATE media SET live_pair_id = 8 WHERE id = 9")
        self.patch = mock.patch.object(clip, "Model", FakeModel)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.db.close()
        self.tmp.cleanup()

    def _index(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return clip.index(self.db, "fake", vectors_dir=self.vectors, thumb=lambda h: self.thumbs / f"{h}.webp",
                              progress=lambda *_: None, **kw)

    def _ix(self):
        self._index()
        return clip.Index("fake", vectors_dir=self.vectors)

    # ---------- tokenizer ----------

    def test_tokenizer_bpe_on_a_tiny_vocab(self):
        tj = self.root / "tokenizer.json"
        enc = clip._bytes_to_unicode()
        vocab = {enc[b]: i for i, b in enumerate(range(256))}
        vocab.update({enc[b] + "</w>": 256 + i for i, b in enumerate(range(256))})
        vocab.update({"ca": 600, "cat</w>": 601, "!</w>": 602})
        tj.write_text(json.dumps({"model": {"vocab": vocab, "merges": ["c a", "ca t</w>"]}}))
        tok = clip.Tokenizer(tj)
        self.assertEqual(tok.encode("CAT"), [601])                      # lowercased, merged to one token
        self.assertEqual(tok.encode("cat!"), [601, vocab["!</w>"]])     # punctuation splits off
        self.assertEqual(tok.encode("  cat \n cat "), [601, 601])        # whitespace collapses
        ids = tok(["cat", "x" * 200])
        self.assertEqual(ids.shape, (2, clip.CONTEXT))
        self.assertEqual(ids[0, :3].tolist(), [clip.SOT, 601, clip.EOT])
        self.assertEqual(ids[0, 3:].tolist(), [clip.PAD] * (clip.CONTEXT - 3))
        self.assertEqual(ids[1, -1], clip.EOT)                            # long text is cut, EOT kept

    @unittest.skipUnless((clip.MODELS_DIR / "clip-vit-b32" / "tokenizer.json").is_file(), "model files not present")
    def test_real_tokenizer_matches_reference_ids(self):
        tok = clip.Tokenizer(clip.MODELS_DIR / "clip-vit-b32" / "tokenizer.json")
        # Reference ids from the openai/clip-vit-base-patch32 tokenizer.
        self.assertEqual(tok.encode("a photo of a cat"), [320, 1125, 539, 320, 2368])

    # ---------- index ----------

    def test_index_is_resumable_and_skips_missing_thumbnails(self):
        (self.thumbs / f"{self.hash[5]}.webp").unlink()                   # no thumbnail on disk
        added, failed = self._index(limit=3)
        self.assertEqual((added, failed), (3, 0))
        ids, vecs = clip.load_index("fake", self.vectors)
        self.assertEqual(len(ids), 3)
        self.assertEqual(vecs.dtype, np.float16)
        added, failed = self._index()                                    # second run: only the rest
        ids2, _ = clip.load_index("fake", self.vectors)
        self.assertEqual(ids2[:3], ids)
        self.assertEqual(failed, 1)
        self.assertEqual(sorted(ids2), sorted(set(self.hash.values()) - {self.hash[5]}))
        self.assertEqual(self._index(), (0, 1))                          # only the missing thumbnail, retried each run
        self.assertFalse(list((self.vectors / "fake").glob("*.tmp*")))  # atomic saves leave no temp files

    def test_search_ranks_by_similarity(self):
        ix = self._ix()
        hits = ix.search("something red", k=3)
        # The index holds every content hash (the trashed one too); views filter later.
        self.assertEqual({h for h, _ in hits}, {self.hash[1], self.hash[2], self.hash[6]})
        self.assertGreaterEqual(hits[0][1], hits[-1][1])
        within = ix.search("red", k=10, within={self.hash[3], self.hash[4], self.hash[2]})
        self.assertEqual(within[0][0], self.hash[2])
        self.assertEqual(len(within), 3)

    # ---------- server ----------

    def test_server_search_returns_visible_tiles_only(self):
        ix = self._ix()
        out = server.search(self.db, "red", k=10, index=ix)
        self.assertNotIn(6, out["id"])                    # trashed
        self.assertNotIn(7, out["id"])                    # duplicate content: one tile (id 1, first path)
        self.assertNotIn(9, out["id"])                    # Live Photo video hidden behind its still
        self.assertEqual(set(out["id"][:2]), {1, 2})
        self.assertEqual(out["s"], sorted(out["s"], reverse=True))
        self.assertEqual(len(out["s"]), len(out["id"]))
        self.assertEqual(out["l"][out["id"].index(8)], 1)
        for k in ("h", "t", "v", "d", "ok", "f", "r", "ro"):
            self.assertEqual(len(out[k]), len(out["id"]), k)
        self.assertEqual(server.search(self.db, "red", k=1, index=ix)["id"], out["id"][:1])

    def test_server_search_filters_by_organised_path_and_place(self):
        ix = self._ix()
        with self.db:
            self.db.execute("INSERT INTO proposal(id, key, kind, path, place, status, created) "
                            "VALUES (1, 'event:a', 'event', '2024/2024-01-01 Pokhara', 'Pokhara, Nepal', 'proposed', 0)")
            self.db.execute("INSERT INTO proposal(id, key, kind, path, place, status, created) "
                            "VALUES (2, 'event:b', 'event', '2024_x/other', 'Delhi', 'proposed', 0)")
            self.db.executemany("INSERT INTO proposal_item(media_id, proposal_id, status) VALUES (?, ?, 'proposed')",
                                [(2, 1), (3, 1), (1, 2)])
        out = server.search(self.db, "red", under="2024/2024-01-01 Pokhara", index=ix)
        self.assertEqual(out["id"][0], 2)
        self.assertEqual(set(out["id"]), {2, 3})
        # under= is a path prefix, not a LIKE pattern ('_' must not match '/').
        self.assertEqual(server.search(self.db, "red", under="2024_x", index=ix)["id"], [1])
        self.assertEqual(set(server.search(self.db, "red", place="pokhara", index=ix)["id"]), {2, 3})
        self.assertEqual(server.search(self.db, "red", place="Mumbai", index=ix)["id"], [])

    def test_server_search_ranks_only_inside_a_date_range(self):
        ix = self._ix()
        # Taken times are id * 1000 ms: ids 3..5 fall in 3..5 s. Only the best matches *inside* the range come back.
        out = server.search(self.db, "red", k=2, t0=3, t1=5, index=ix)
        self.assertEqual(len(out["id"]), 2)
        self.assertTrue(set(out["id"]) <= {3, 4, 5})
        self.assertEqual(server.search(self.db, "red", t0=2, t1=2, index=ix)["id"], [2])
        self.assertEqual(set(server.search(self.db, "red", t0=8, index=ix)["id"]), {8})   # 9 is a hidden Live video
        self.assertEqual(server.search(self.db, "red", t1=0, index=ix)["id"], [])

    def test_server_search_by_person(self):
        """names in the query filter to that person's photos; names alone list them by date."""
        ix = self._ix()
        with self.db:
            self.db.executemany("INSERT INTO person(id, name) VALUES (?, ?)", [(1, "Mira Sharma"), (2, "Arjun Sharma")])
            self.db.executemany("INSERT INTO face(media_id, person_id) VALUES (?, ?)",
                                [(2, 1), (3, 1), (4, 1), (3, 2), (6, 1)])          # 6 is trashed
        out = server.search(self.db, "mira red", index=ix)
        self.assertEqual(out["id"][0], 2)
        self.assertEqual(set(out["id"]), {2, 3, 4})
        self.assertEqual(out["people"], ["Mira Sharma"])
        self.assertEqual(server.search(self.db, "Mira", index=ix)["id"], [4, 3, 2])          # newest first
        self.assertEqual(server.search(self.db, "Arjun Sharma and Mira", index=ix)["id"], [3])
        self.assertEqual(server.search(self.db, "mira's", index=ix)["id"], [4, 3, 2])
        # "Sharma" alone is shared, so it isn't taken as a name; nor is a name inside a word.
        from photolib import people
        self.assertEqual(people.split_names(self.db, "sharma red"), ([], "sharma red"))
        self.assertEqual(people.split_names(self.db, "miralika"), ([], "miralika"))
        with mock.patch.object(clip, "get", return_value=None):                    # names alone need no CLIP
            self.assertEqual(server.search(self.db, "arjun")["id"], [3])

    def test_server_search_rejects_bad_input_and_reports_missing_index(self):
        ix = self._ix()
        with self.assertRaises(ValueError):
            server.search(self.db, "  ", index=ix)
        with self.assertRaises(ValueError):
            server.search(self.db, "red", k=0, index=ix)
        with mock.patch.object(clip, "get", return_value=None):                    # no index: empty, and says so
            out = server.search(self.db, "red")
        self.assertEqual((out["id"], out["clip"], out["model"]), ([], False, None))

    def test_flag_labels_and_event_tags(self):
        ix = self._ix()
        prompts = {"redthing": ["a red thing"], "paper": ["a white page"], "plant": ["a green plant"]}
        got = ix.classify({self.hash[1], self.hash[5], self.hash[3], "f" * 64}, prompts)
        self.assertEqual(got[self.hash[1]][0], "redthing")
        self.assertEqual(got[self.hash[5]][0], "paper")
        self.assertEqual(got[self.hash[3]][0], "plant")
        self.assertNotIn("f" * 64, got)                                  # not indexed: no guess
        self.assertAlmostEqual(sum(got[self.hash[1]][2].values()), 1.0, places=5)

        D = {"id": [1, 5], "h": [self.hash[1], self.hash[5]]}
        with mock.patch.object(clip, "FLAG_PROMPTS", prompts):
            out = server.flag_labels(dict(D), index=ix)
        self.assertEqual(out["cl"], ["redthing", "paper"])
        self.assertTrue(all(0 < p <= 1 for p in out["cp"]))
        with mock.patch.object(clip, "get", return_value=None):
            self.assertEqual(server.flag_labels(dict(D)), D)              # no index: unchanged

        tags = ix.tags([self.hash[1], self.hash[2]], ("red", "green", "blue", "white", "a dog", "a cat"), n=2)
        self.assertEqual(tags[0], "red")
        self.assertNotIn("green", tags)
        self.assertEqual(ix.tags(["0" * 64], ("red",)), [])

    def test_available_needs_model_and_index(self):
        models = self.root / "models"
        (models / "clip-vit-b32" / "onnx").mkdir(parents=True)
        (models / "clip-vit-b32" / "onnx" / "text_model.onnx").write_bytes(b"x")
        self.assertEqual(clip.available(models, self.vectors), [])        # model, no index
        clip._save_index("clip-vit-b32", ["a" * 64], np.ones((1, 4)), self.vectors)
        clip._save_index("mobileclip-s2", ["a" * 64], np.ones((1, 4)), self.vectors)
        self.assertEqual(clip.available(models, self.vectors), ["clip-vit-b32"])   # index, no model: left out

    def test_get_reloads_when_the_index_grows(self):
        models = self.root / "models"
        (models / "clip-vit-b32" / "onnx").mkdir(parents=True)
        (models / "clip-vit-b32" / "onnx" / "text_model.onnx").write_bytes(b"x")
        clip._save_index("clip-vit-b32", ["a" * 64], np.ones((1, 4)), self.vectors)
        ix = clip.get(models_dir=models, vectors_dir=self.vectors)
        self.assertIs(clip.get(models_dir=models, vectors_dir=self.vectors), ix)          # cached
        os.utime(self.vectors / "clip-vit-b32" / "clip.ids.npy", ns=(1, 1))              # make sure the stamp differs
        clip._save_index("clip-vit-b32", ["a" * 64, "b" * 64], np.ones((2, 4)), self.vectors)
        ix2 = clip.get(models_dir=models, vectors_dir=self.vectors)
        self.assertEqual(len(ix2.ids), 2)
        self.assertIs(ix2.model, ix.model)                                                # encoder kept

    def test_ui_has_search_box_and_view(self):
        html = (server.WEB / "index.html").read_text()
        js = (server.WEB / "photos.js").read_text()
        self.assertIn('id="search"', html)
        self.assertIn('"search"', js)
        self.assertIn("/api/search?q=", js)


if __name__ == "__main__":
    unittest.main()
