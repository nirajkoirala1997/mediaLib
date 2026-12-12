"""XMP sidecars: merge into existing sidecars without losing anything, scope, journal and undo.
A sandbox volume in a temp folder; never the real library.

Run:  ./run.command unittest discover -s app/tests -v
"""
import os
import tempfile
import unittest

import legacy_config  # noqa: F401  (folder settings these tests use)
from photolib.paths import to_rel
import xml.etree.ElementTree as ET
from pathlib import Path

from photolib import db as pdb, xmp as X

EXISTING = b"""<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 6.0.0">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:exif="http://ns.adobe.com/exif/1.0/"
    xmlns:mwg-rs="http://www.metadataworkinggroup.com/schemas/regions/"
    xmlns:stArea="http://ns.adobe.com/xmp/sType/Area#"
    xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/"
   exif:DateTimeOriginal="2019-10-19T15:56:44.449">
   <mwg-rs:Regions rdf:parseType="Resource">
    <mwg-rs:RegionList><rdf:Seq><rdf:li><rdf:Description mwg-rs:Type="Face" mwg-rs:Name="Arjun Sharma">
     <mwg-rs:Area stArea:x="0.46" stArea:y="0.43" stArea:w="0.06" stArea:h="0.14" stArea:unit="normalized"/>
    </rdf:Description></rdf:li></rdf:Seq></mwg-rs:RegionList>
   </mwg-rs:Regions>
   <Iptc4xmpExt:PersonInImage><rdf:Seq><rdf:li>Arjun Sharma</rdf:li></rdf:Seq></Iptc4xmpExt:PersonInImage>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
"""
RDFNS = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
IPTC = "{http://iptc.org/std/Iptc4xmpExt/2008-02-29/}"


class Xmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="photolib-xmp-")
        self.vol = Path(self.tmp.name)
        self.assertNotEqual(os.path.realpath(self.vol / "l.db"), os.path.realpath(pdb.DB_PATH))
        self.db = pdb.connect(self.vol / "l.db")
        L = self.vol / "Photos"
        files = {
            1: "Travel/jaipur/IMG_1.jpg",              # hand-made, a sidecar exists
            2: "organised/2024/2024-05-24 Pokhara/IMG_2.HEIC",   # Live pair: one sidecar for both
            3: "organised/2024/2024-05-24 Pokhara/IMG_2.MOV",
            4: "camera_dump/IMG_4.jpg",           # a dump: out of scope
            5: ".photolib-trash/b/Travel/IMG_5.jpg",   # trashed
            6: "Wedding/IMG_6.jpg",                   # hand-made, nothing to say about it except the date
        }
        with self.db:
            self.db.execute("INSERT INTO person(id, name) VALUES (1, 'Arjun Sharma'), (2, 'Mira Sharma')")
            self.db.execute("INSERT INTO person(id, name, auto) VALUES (3, 'Unnamed 1', 1)")   # a saved group: never written
            self.db.execute("""INSERT INTO proposal(id, key, kind, path, name, place, status, created)
                               VALUES (1, 'event:x', 'event', '2024/2024-05-24 Pokhara', 'Pokhara trip', 'Pokhara, Gandaki', 'approved', 0)""")
            for mid, rel in files.items():
                (L / rel).parent.mkdir(parents=True, exist_ok=True)
                (L / rel).write_bytes(b"x")
                self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, rating, taken_ms) VALUES (?,?,?,?,?,?)",
                                (mid, f"Photos/{rel}", f"{mid:064x}", "video" if mid == 3 else "image",
                                 4 if mid == 3 else None, 1_716_543_000_000))
            self.db.executemany("INSERT INTO face(media_id, person_id) VALUES (?, ?)", [(1, 1), (1, 2), (1, 3), (2, 2), (4, 1), (5, 1)])
            self.db.executemany("INSERT INTO proposal_item(media_id, proposal_id, status) VALUES (?, 1, 'approved')", [(2,), (3,)])
        (L / "Travel/jaipur/IMG_1.xmp").write_bytes(EXISTING)
        self.L = L

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_plan_scope_and_merge(self):
        todo, errors = X.plan(self.db, self.vol)
        self.assertEqual(errors, [])
        got = {to_rel(p, self.L): (raw, new) for p, raw, new in todo}
        self.assertEqual(set(got), {"Travel/jaipur/IMG_1.xmp", "organised/2024/2024-05-24 Pokhara/IMG_2.xmp"})
        # no dump, no trash, and no new file for IMG_6: a date alone isn't worth creating one
        raw, new = got["Travel/jaipur/IMG_1.xmp"]
        self.assertEqual(raw, EXISTING)
        root = ET.fromstring(new)
        self.assertEqual([li.text for p in root.iter(IPTC + "PersonInImage") for li in p.iter(RDFNS + "li")],
                         ["Arjun Sharma", "Mira Sharma"])                # added, not duplicated
        for keep in (b'mwg-rs:Name="Arjun Sharma"', b'exif:DateTimeOriginal="2019-10-19T15:56:44.449"', b"xmlns:mwg-rs="):
            self.assertIn(keep, new)                                            # standard data and prefixes survive
        self.assertNotIn(b"photoshop:DateCreated", new)                         # it has a date already
        self.assertNotIn(b"ns0:", new)
        self.assertNotIn(b"Unnamed", new)
        _, live = got["organised/2024/2024-05-24 Pokhara/IMG_2.xmp"]
        for want in (b'xmp:Rating="4"', b"Pokhara trip", b'photoshop:City="Pokhara"', b"Mira Sharma",
                     b"photoshop:DateCreated="):
            self.assertIn(want, live)

    def test_category_name_is_not_an_event(self):
        rel = "organised/Screenshots/2024/Screenshot_1.png"
        (self.L / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.L / rel).write_bytes(b"x")
        with self.db:
            self.db.execute("""INSERT INTO proposal(id, key, kind, path, name, status, created)
                               VALUES (2, 'cat:s', 'category', 'Screenshots/2024', 'Screenshots', 'approved', 0)""")
            self.db.execute("INSERT INTO media(id, rel_path, content_hash, kind, rating, taken_ms) VALUES (7, ?, ?, 'image', 3, 1)",
                            (f"Photos/{rel}", f"{7:064x}"))
            self.db.execute("INSERT INTO proposal_item(media_id, proposal_id, status) VALUES (7, 2, 'approved')")
        got = {to_rel(p, self.L): new for p, _, new in X.plan(self.db, self.vol)[0]}
        new = got["organised/Screenshots/2024/Screenshot_1.xmp"]                # written for its rating...
        self.assertIn(b'xmp:Rating="3"', new)
        self.assertNotIn(b"Iptc4xmpExt:Event", new)                             # ...but a category is no event

    def test_write_is_idempotent_and_undo_restores_bytes(self):
        res = X.write(self.db, self.vol, progress=lambda *a: None)
        self.assertEqual((res["written"], res["created"]), (2, 1))
        self.assertEqual(X.plan(self.db, self.vol)[0], [])                      # second run: nothing to do
        side = self.L / "Travel/jaipur/IMG_1.xmp"
        self.assertNotEqual(side.read_bytes(), EXISTING)
        changed = self.L / "organised/2024/2024-05-24 Pokhara/IMG_2.xmp"
        changed.write_bytes(changed.read_bytes() + b"<!-- edited by another app -->")
        u = X.undo(self.db, res["batch"], self.vol)
        self.assertEqual(u["restored"], 1)
        self.assertEqual(u["skipped_changed"], ["Photos/organised/2024/2024-05-24 Pokhara/IMG_2.xmp"])
        self.assertEqual(side.read_bytes(), EXISTING)                              # byte for byte
        self.assertTrue(changed.exists())                                        # edited since: kept
        again = X.undo(self.db, res["batch"], self.vol)                          # the edited one is still left alone
        self.assertEqual((again["restored"], again["skipped_changed"]), (0, ["Photos/organised/2024/2024-05-24 Pokhara/IMG_2.xmp"]))
        with self.assertRaises(X.XmpError):
            X.undo(self.db, "xmp-nope", self.vol)

    def test_undo_removes_a_created_sidecar(self):
        res = X.write(self.db, self.vol, progress=lambda *a: None)
        X.undo(self.db, res["batch"], self.vol)
        self.assertFalse((self.L / "organised/2024/2024-05-24 Pokhara/IMG_2.xmp").exists())
        self.assertFalse((self.L / "Wedding/IMG_6.xmp").exists())

    def test_preview_and_batches_for_the_app(self):
        p = X.preview(self.db, show=1, volume=self.vol)
        self.assertEqual((p["would_create"], p["would_update"], p["error_count"]), (1, 1, 0))
        self.assertEqual(len(p["samples"]), 1)
        self.assertIn("PersonInImage", p["samples"][0]["xml"])
        self.assertEqual(X.batches(self.db), [])
        self.assertEqual(X.plan(self.db, self.vol)[0][0][1] is None, p["samples"][0]["new"])   # preview wrote nothing
        res = X.write(self.db, self.vol, progress=lambda *a: None)
        X.undo(self.db, res["batch"], self.vol)
        [b] = X.batches(self.db)
        self.assertEqual((b["batch"], b["files"], b["done"], b["undone"], b["failed"]), (res["batch"], 2, 0, 2, 0))

    def test_http_endpoints(self):
        import json, sqlite3, threading, urllib.error, urllib.request
        from http.server import ThreadingHTTPServer
        from unittest import mock
        from photolib import server
        local, opened = threading.local(), []            # every handler thread's connection, closed at the end

        def get_db():
            if not hasattr(local, "c"):
                local.c = sqlite3.connect(self.vol / "l.db", timeout=60, check_same_thread=False)
                local.c.row_factory = sqlite3.Row
                opened.append(local.c)
            return local.c

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        with mock.patch.object(server, "db", get_db), mock.patch.object(server, "PORT", port), \
                mock.patch.object(pdb, "VOLUME", self.vol):
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{port}"

                def call(path, body=None):
                    req = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(),
                                                 {"Content-Type": "application/json"})
                    try:
                        with urllib.request.urlopen(req, timeout=10) as r:
                            return r.status, json.load(r)
                    except urllib.error.HTTPError as e:
                        return e.code, e.read()

                self.assertEqual(call("/api/xmp"), (200, {"batches": []}))
                code, p = call("/api/xmp/preview", {"show": 0})
                self.assertEqual((code, p["would_create"], p["would_update"], p["samples"]), (200, 1, 1, []))
                code, w = call("/api/xmp/write", {})
                self.assertEqual((code, w["written"], w["error_count"], w["batches"][0]["done"]), (200, 2, 0, 2))
                code, u = call("/api/xmp/undo", {"batch": w["batch"]})
                self.assertEqual((code, u["restored"], u["batches"][0]["undone"]), (200, 2, 2))
                self.assertEqual((self.L / "Travel/jaipur/IMG_1.xmp").read_bytes(), EXISTING)
                self.assertEqual(call("/api/xmp/undo", {"batch": w["batch"]})[0], 400)   # nothing left to undo
                self.assertEqual(call("/api/xmp/undo", {})[0], 400)
                with server._xmp_lock:                                                   # another job running
                    self.assertEqual(call("/api/xmp/write", {})[0], 409)
            finally:
                httpd.shutdown()
                httpd.server_close()
                for c in opened:                         # Windows can't delete an open l.db
                    c.close()

    def test_xpacket_wrapper_and_case_insensitive_name(self):
        side = self.L / "Travel/jaipur/IMG_1.xmp"
        side.unlink()
        upper = self.L / "Travel/jaipur/IMG_1.XMP"
        upper.write_bytes(b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>\n' + EXISTING + b'<?xpacket end="w"?>')
        todo, _ = X.plan(self.db, self.vol)
        path, raw, new = next(t for t in todo if t[0].name.lower() == "img_1.xmp")
        self.assertEqual(path.name, "IMG_1.XMP")                                # the file that is there
        self.assertTrue(new.startswith(b"<?xpacket begin="))
        self.assertTrue(new.rstrip().endswith(b'<?xpacket end="w"?>'))
        self.assertIn(b"Mira Sharma", new)

    def test_split_descriptions_and_bad_xml(self):
        two = EXISTING.replace(b"  </rdf:Description>\n </rdf:RDF>",
                            b'  </rdf:Description>\n  <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="2"/>\n </rdf:RDF>')
        w = {"people": {"Arjun Sharma"}, "rating": 2, "event": None, "city": None, "date": None}
        self.assertIsNone(X.merge(two, w))                                     # already there, in either block
        new = X.merge(two, dict(w, rating=3))
        self.assertEqual(new.count(b"xmp:Rating="), 1)                         # set where it was, not added twice
        self.assertIn(b'xmp:Rating="3"', new)
        with self.assertRaises(X.XmpError):
            X.merge(b"<not xml", w)


if __name__ == "__main__":
    unittest.main()
