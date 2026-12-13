"""Write what the app knows into XMP sidecars that other apps read.

  ./run.command photolib.xmp plan [--show N]      dry run: what would be created / updated (writes nothing)
  ./run.command photolib.xmp write --yes          write, as one journaled batch
  ./run.command photolib.xmp log                  the batches written
  ./run.command photolib.xmp undo BATCH           put every sidecar of a batch back (skips ones changed since)

Where: files under organised/ and the hand-made folders. Dumps are left alone.
Sidecar = `<stem>.xmp` next to the file (a Live Photo's still and video share one).
Merge, never replace: everything already in the file stays. What is added:
  Iptc4xmpExt:PersonInImage   named people, added to the names already there (none removed)
  xmp:Rating                  our stars, when set
  Iptc4xmpExt:Event           the approved event's name (organised/ only)
  photoshop:City / DateCreated  only when the sidecar has none, and never as the only reason to create one
                              (a date corrected in the app, P3.1, replaces DateCreated and may create the file)
Before every write the old bytes go into `xmp_log`, so undo restores them exactly.
"""
import argparse
import hashlib
import io
import json
import os
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import winfs
from . import db as pdb
from .organize import HANDMADE, VISIBLE
from .paths import to_rel

LIB = pdb.LIB_DIR
NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "Iptc4xmpExt": "http://iptc.org/std/Iptc4xmpExt/2008-02-29/",
    "xml": "http://www.w3.org/XML/1998/namespace",
}
RDF = "{%s}" % NS["rdf"]
q = lambda p, n: "{%s}%s" % (NS[p], n)
EMPTY = ('<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="photolib"><rdf:RDF '
         'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about=""/></rdf:RDF></x:xmpmeta>')


class XmpError(ValueError):
    pass


def in_scope(rel):
    parts = rel.split("/")
    return len(parts) > 2 and parts[0] == LIB and (parts[1] == "organised" or parts[1] in HANDMADE)


def sidecar_of(rel):
    p = PurePosixPath(rel)
    return str(p.with_name(p.stem + ".xmp"))


# ---------- what we know, per sidecar ----------

def wanted(db):
    """{sidecar rel path: {"people": set, "rating": int|None, "event": str|None, "city": str|None, "date": str|None}}"""
    out = {}
    rows = db.execute(f"""
        SELECT m.id, m.rel_path, m.content_hash, m.rating, m.taken_ms,
               m.content_hash IN (SELECT content_hash FROM date_fix) AS fixed,
               CASE WHEN p.kind = 'category' THEN NULL ELSE p.name END AS event, p.place, p.status AS pstatus
        FROM media m LEFT JOIN proposal_item pi ON pi.media_id = m.id AND pi.status = 'approved'
        LEFT JOIN proposal p ON p.id = pi.proposal_id
        WHERE {VISIBLE.replace('rel_path', 'm.rel_path')}""").fetchall()
    names = {}
    for h, n in db.execute("""SELECT DISTINCT m.content_hash, pe.name FROM face f JOIN media m ON m.id = f.media_id
                              JOIN person pe ON pe.id = f.person_id
                              WHERE m.content_hash IS NOT NULL AND pe.auto = 0 AND f.source IS NOT 'rejected'"""):  # no "Unnamed N"
        names.setdefault(h, set()).add(n)
    for r in rows:
        rel = r["rel_path"]
        if not in_scope(rel) or rel.lower().endswith(".xmp"):
            continue
        w = out.setdefault(sidecar_of(rel), {"people": set(), "rating": None, "event": None, "city": None, "date": None,
                                       "fixed": False})
        w["people"] |= names.get(r["content_hash"], set())
        if r["rating"]:
            w["rating"] = max(w["rating"] or 0, int(r["rating"]))
        organised = rel.split("/")[1] == "organised"
        if organised and r["event"]:
            w["event"] = r["event"]
        if organised and r["place"] and not w["city"]:
            w["city"] = r["place"].split(",")[0].strip() or None
        if r["taken_ms"] is not None and (not w["date"] or (r["fixed"] and not w["fixed"])):
            w["date"] = datetime.fromtimestamp(r["taken_ms"] / 1000).strftime("%Y-%m-%dT%H:%M:%S")
            w["fixed"] = bool(r["fixed"])
    return out


# ---------- XML merge ----------

def _register(raw):
    """Keep the file's own prefixes (ElementTree would otherwise invent ns0, ns1...)."""
    for _, (prefix, uri) in ET.iterparse(io.BytesIO(raw), events=("start-ns",)):
        if prefix:
            ET.register_namespace(prefix, uri)
    for p, uri in NS.items():
        if p != "xml":
            ET.register_namespace(p, uri)


class _Desc:
    """All rdf:Description blocks of a packet seen as one (XMP may split properties across several).
    Reads look in every block; new properties go to the block that has them, else the first."""

    def __init__(self, root):
        rdf = root if root.tag == RDF + "RDF" else root.find(RDF + "RDF")
        if rdf is None:
            raise XmpError("no rdf:RDF")
        self.all = rdf.findall(RDF + "Description") or [ET.SubElement(rdf, RDF + "Description", {RDF + "about": ""})]
        self.attrib = {k: v for d in self.all for k, v in d.attrib.items()}

    def _owner(self, tag):
        for d in self.all:
            if tag in d.attrib or d.find(tag) is not None:
                return d
        return self.all[0]

    def find(self, tag):
        for d in self.all:
            c = d.find(tag)
            if c is not None:
                return c
        return None

    def remove(self, child):
        for d in self.all:
            if child in list(d):
                d.remove(child)

    def set(self, tag, value):
        self._owner(tag).set(tag, value)
        self.attrib[tag] = value

    def sub(self, tag):
        return ET.SubElement(self._owner(tag), tag)


def _get(d, tag):
    """A simple property, as attribute or child element text."""
    if tag in d.attrib:
        return d.attrib[tag]
    c = d.find(tag)
    return None if c is None else (c.text or "") if len(c) == 0 else ""


def _set(d, tag, value):
    c = d.find(tag)
    if c is not None:
        d.remove(c)
    d.set(tag, value)


def _list_items(d, tag):
    c = d.find(tag)
    if c is None:
        return None, []
    arr = next(iter(c), None)
    return arr, ([li.text or "" for li in arr.findall(RDF + "li")] if arr is not None else [])


def merge(raw, w):
    """New bytes for a sidecar (raw = current bytes or None), or None when nothing would change."""
    src = raw if raw else EMPTY.encode()
    head = tail = b""
    if src.lstrip().startswith(b"<?xpacket"):                       # keep an xpacket wrapper as it was
        a = src.index(b"?>") + 2
        b = src.rfind(b"<?xpacket")
        head, tail, src = src[:a] + b"\n", b"\n" + src[b:], src[a:b]
    try:
        _register(src)
        root = ET.fromstring(src)
    except ET.ParseError as e:
        raise XmpError(f"unreadable XMP: {e}") from e
    d = _Desc(root)
    changed = False

    if w["people"]:
        tag = q("Iptc4xmpExt", "PersonInImage")
        arr, have = _list_items(d, tag)
        add = sorted(n for n in w["people"] if n.casefold() not in {h.casefold() for h in have})
        if add:
            if arr is None:
                c = d.find(tag)
                arr = ET.SubElement(d.sub(tag) if c is None else c, RDF + "Bag")
            for n in add:
                ET.SubElement(arr, RDF + "li").text = n
            changed = True
    if w["rating"] and _get(d, q("xmp", "Rating")) != str(w["rating"]):
        _set(d, q("xmp", "Rating"), str(w["rating"]))
        changed = True
    if w["event"]:
        tag = q("Iptc4xmpExt", "Event")
        arr, have = _list_items(d, tag)
        if have != [w["event"]]:
            c = d.find(tag)
            if c is not None:
                d.remove(c)
            alt = ET.SubElement(d.sub(tag), RDF + "Alt")
            ET.SubElement(alt, RDF + "li", {q("xml", "lang"): "x-default"}).text = w["event"]
            changed = True
    if w["city"] and not _get(d, q("photoshop", "City")):
        _set(d, q("photoshop", "City"), w["city"])
        changed = True
    if w.get("fixed") and w["date"] and _get(d, q("photoshop", "DateCreated")) != w["date"]:
        _set(d, q("photoshop", "DateCreated"), w["date"])       # corrected in the app: replaces what was there
        changed = True
    elif w["date"] and not (_get(d, q("photoshop", "DateCreated")) or _get(d, "{http://ns.adobe.com/exif/1.0/}DateTimeOriginal")):
        _set(d, q("photoshop", "DateCreated"), w["date"])
        changed = True
    if not changed:
        return None
    _set(d, q("xmp", "MetadataDate"), datetime.now().astimezone().isoformat(timespec="seconds"))
    ET.indent(root, " ")
    return head + ET.tostring(root, encoding="utf-8", xml_declaration=False) + b"\n" + tail


# ---------- files ----------

def _actual(volume, rel):
    """The sidecar's real path, matching case-insensitively (the SSD's APFS is), or the wanted path."""
    p = volume / rel
    try:
        with os.scandir(p.parent) as it:             # closed even when we return from inside the loop
            for e in it:
                if e.name.casefold() == p.name.casefold():
                    return p.parent / e.name
    except FileNotFoundError:
        pass
    return p


def plan(db, volume=None):
    """[(sidecar path, old bytes or None, new bytes)] for every sidecar that would change. Writes nothing."""
    volume = volume or pdb.VOLUME
    out, errors = [], []
    want = wanted(db)
    paths = {}                                          # real path -> what we know
    for rel, w in want.items():
        if w["people"] or w["rating"] or w["event"] or w["city"] or w["date"]:
            p = _actual(volume, rel)
            paths[str(p)] = w
    for path, w in sorted(paths.items()):
        path = Path(path)
        raw = path.read_bytes() if path.exists() else None
        if raw is None and not (w["people"] or w["rating"] or w["event"] or w.get("fixed")):
            continue                    # a date or city alone isn't worth a new file: the photo has its own EXIF
        try:
            new = merge(raw, w)
        except XmpError as e:
            errors.append((to_rel(path, volume), str(e)))
            continue
        if new is not None:
            out.append((path, raw, new))
    return out, errors


def write(db, volume=None, progress=print):
    volume = volume or pdb.VOLUME
    todo, errors = plan(db, volume)
    batch = f"xmp-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    done = 0
    for path, raw, new in todo:
        rel = to_rel(path, volume)
        with db:                                     # journal first: undo works even if the write is cut short
            lid = db.execute("""INSERT INTO xmp_log(batch, rel_path, before, after_sha, state, at)
                                VALUES (?,?,?,?, 'pending', ?)""",
                             (batch, rel, raw, hashlib.sha256(new).hexdigest(), int(time.time()))).lastrowid
        tmp = path.with_name(f".{path.name}.photolib-tmp")
        try:
            tmp.write_bytes(new)
            winfs.replace(tmp, path)
        except OSError as e:
            winfs.unlink(tmp, missing_ok=True)
            with db:
                db.execute("UPDATE xmp_log SET state = 'failed', error = ? WHERE id = ?", (str(e), lid))
            errors.append((rel, str(e)))
            continue
        with db:
            db.execute("UPDATE xmp_log SET state = 'done' WHERE id = ?", (lid,))
        done += 1
        if done % 500 == 0:
            progress(f"PROGRESS {done} {len(todo)}")
    return {"batch": batch if done else None, "written": done,
            "created": sum(1 for _, raw, _ in todo if raw is None), "errors": errors}


def undo(db, batch, volume=None):
    volume = volume or pdb.VOLUME
    rows = db.execute("SELECT id, rel_path, before, after_sha FROM xmp_log WHERE batch = ? AND state = 'done' ORDER BY id DESC",
                      (batch,)).fetchall()
    if not rows:
        raise XmpError(f"nothing to undo in {batch}")
    restored, skipped = 0, []
    for r in rows:
        path = volume / r["rel_path"]
        cur = path.read_bytes() if path.exists() else None
        if cur is None or hashlib.sha256(cur).hexdigest() != r["after_sha"]:
            skipped.append(r["rel_path"])               # changed by someone since: leave it
            continue
        if r["before"] is None:
            winfs.unlink(path)
        else:
            tmp = path.with_name(f".{path.name}.photolib-tmp")
            tmp.write_bytes(r["before"])
            winfs.replace(tmp, path)
        with db:
            db.execute("UPDATE xmp_log SET state = 'undone' WHERE id = ?", (r["id"],))
        restored += 1
    return {"batch": batch, "restored": restored, "skipped_changed": skipped}


# ---------- for the app (Settings page, P3.4) ----------

def preview(db, show=3, volume=None):
    """What a write would do, as JSON: counts, unreadable sidecars and the first `show` new contents. Writes nothing."""
    volume = volume or pdb.VOLUME
    todo, errors = plan(db, volume)
    return {"would_create": sum(1 for _, r, _ in todo if r is None),
            "would_update": sum(1 for _, r, _ in todo if r is not None),
            "errors": [{"path": p, "error": e} for p, e in errors[:20]], "error_count": len(errors),
            "samples": [{"path": to_rel(p, volume), "new": raw is None, "xml": new.decode("utf-8", "replace")}
                        for p, raw, new in todo[:max(0, int(show))]]}


def batches(db, limit=20):
    """The batches written, newest first, with how many files each still has to undo."""
    return [{"batch": r[0], "at": r[1], "files": r[2], "done": r[3], "undone": r[4], "failed": r[5]}
            for r in db.execute("""SELECT batch, min(at), count(*), sum(state='done'), sum(state='undone'),
                                          sum(state='failed')
                                   FROM xmp_log GROUP BY batch ORDER BY 2 DESC, batch DESC LIMIT ?""", (limit,))]


def main():
    ap = argparse.ArgumentParser(prog="photolib.xmp")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan").add_argument("--show", type=int, default=3)
    sub.add_parser("write").add_argument("--yes", action="store_true")
    sub.add_parser("log")
    sub.add_parser("undo").add_argument("batch")
    a = ap.parse_args()
    db = pdb.connect()
    if a.cmd == "plan":
        todo, errors = plan(db)
        print(json.dumps({"would_create": sum(1 for _, r, _ in todo if r is None),
                          "would_update": sum(1 for _, r, _ in todo if r is not None), "errors": errors[:20]}, indent=2))
        for path, raw, new in todo[:a.show]:
            print(f"\n--- {path}  ({'new' if raw is None else 'update'})\n{new.decode()}")
    elif a.cmd == "write":
        if not a.yes:
            raise SystemExit("photolib.xmp write changes sidecar files: run `plan` first, then add --yes")
        print(json.dumps(write(db), indent=2))
    elif a.cmd == "log":
        for r in db.execute("""SELECT batch, min(at), count(*), sum(state='done'), sum(state='undone'), sum(state='failed')
                               FROM xmp_log GROUP BY batch ORDER BY 2 DESC"""):
            print(f"{r[0]}  {datetime.fromtimestamp(r[1]):%Y-%m-%d %H:%M}  files {r[2]}  done {r[3]}  undone {r[4]}  failed {r[5]}")
    else:
        print(json.dumps(undo(db, a.batch), indent=2))


if __name__ == "__main__":
    main()
