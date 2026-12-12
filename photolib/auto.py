"""Organise without a review step: the first run after setup, and every new file in Inbox afterwards.

The whole organising workflow (group, approve, duplicates, cleanup, regroup) as one pipeline. Each step is journaled and can
be undone on its own, exactly as in the manual path:
  1. group.run          fresh proposals for every file in the dumps and Inbox (no AI; time and place)
  2. flatten            events inside a proposed trip get plain day folders (step 5 forms trip folders again)
  3. approve            every open proposal, files moved into organised/      undo: approve.undo BATCH
  4. spare copies       exact copies left in the dumps / Inbox (the same bytes are kept in organised/ or a
                        hand-made folder) go to the Trash, emptied dump folders are removed (Inbox stays)
  5. regroup            trips into one folder, big days keep theirs, the rest into month folders
                        (only untouched day folders; renamed ones stay)            undo: regroup.undo BATCH
  6. index              search (CLIP) and faces for the new files, when those models are installed
Hand-made folders are never touched, and nothing is deleted (Trash only).

The server runs it after uploads and Inbox imports when config.json says "auto_organise": true.
  ./run.command photolib.auto [--dry-run] [--no-index] [--index-only]
"""
import json
import sys
import threading

from . import approve, cleanup, config, dupes, group, organize, regroup
from .organize import MoveError

CHUNK = 5000                       # proposals per approval batch (approve.approve takes at most 20,000 ids)
_running = threading.Lock()        # one pipeline at a time (the server's import queue and a CLI run)
_indexing = threading.Lock()       # one indexer at a time (the import queue and a rescan share the vector files)


def _say(progress, msg):
    if progress:
        progress(msg)


def flatten(db):
    """Open events inside open trips -> plain 'YYYY/YYYY-MM-DD Place' folders; the emptied trip proposals go.
    Returns how many events were flattened."""
    taken = {r[0].lower() for r in db.execute("SELECT path FROM proposal WHERE kind <> 'trip' AND status = 'proposed'")}
    rows = db.execute("""SELECT e.id, e.path FROM proposal e JOIN proposal t ON t.id = e.parent_id
                         WHERE e.status = 'proposed' AND t.status = 'proposed' ORDER BY e.path""").fetchall()
    with db:
        for r in rows:
            year = r["path"].split("/", 1)[0]
            base = f"{year}/{r['path'].rsplit('/', 1)[1]}"
            path, k = base, 2
            while path.lower() in taken:
                path, k = f"{base} {k}", k + 1
            taken.discard(r["path"].lower())
            taken.add(path.lower())
            db.execute("UPDATE proposal SET path = ?, parent_id = NULL WHERE id = ?", (path, r["id"]))
        db.execute("""DELETE FROM proposal WHERE kind = 'trip' AND status = 'proposed'
                      AND NOT EXISTS (SELECT 1 FROM proposal c WHERE c.parent_id = proposal.id)""")
    return len(rows)


def _open_ids(db):
    return [r[0] for r in db.execute(
        """SELECT p.id FROM proposal p WHERE p.status = 'proposed' AND p.kind <> 'trip'
           AND EXISTS (SELECT 1 FROM proposal_item i WHERE i.proposal_id = p.id AND i.status = 'proposed')
           ORDER BY p.path""")]


def index_stages():
    """Which index stages _index will run: a subset of ["place_index", "search_index", "face_index", "ocr_index"] (installed
    models only)."""
    out = []
    try:
        from . import geo
        if geo.available():
            out.append("place_index")
    except Exception:
        pass
    try:
        from . import clip
        if any(clip.has_model_files(n) for n in clip.KNOWN):
            out.append("search_index")
    except Exception:
        pass
    try:
        from . import faces
        if faces.has_models():
            out.append("face_index")
            from . import face_quality
            if face_quality.has_model():
                out.append("face_quality")
    except Exception:
        pass
    try:
        from . import ocr
        if ocr.has_models():
            out.append("ocr_index")
    except Exception:
        pass
    return out


def _detail(step, stage, msg):
    """Tell step() what is happening inside a stage before there are counts (e.g. a model loading)."""
    if step:
        try:
            step(stage, 0, 0, msg)
        except TypeError:                                       # a plain step(stage, done, total)
            step(stage, 0, 0)


def _index(db, progress, step=None, stop=None):
    """Place names, CLIP, faces and text (OCR) for whatever has not been done yet. Skipped quietly when a model isn't installed,
    and a stage with nothing to do never loads its model. step(stage, done, total[, detail]), optional: stage is
    "search_index", "face_index" or "ocr_index". stop(), optional: checked per batch / photo."""
    out, quiet = {}, progress or (lambda *a: None)
    sub = (lambda stage: (lambda d, t: step(stage, d, t))) if step else (lambda stage: None)
    with _indexing:
        try:                                                   # place names: no model, quick, so first
            from . import places
            if not (stop and stop()):
                out["places"] = places.index(db, step=sub("place_index"), stop=stop)
        except Exception as e:
            out["places"] = f"skipped ({type(e).__name__}: {e})"
        try:
            from . import clip
            for name in clip.KNOWN:
                if stop and stop():
                    break
                if clip.has_model_files(name):
                    _detail(step, "search_index", "Loading search model…")
                    added, failed = clip.index(db, name, progress=quiet, step=sub("search_index"), stop=stop)
                    out[f"clip:{name}"] = added
        except Exception as e:                                 # onnxruntime missing, a bad model: the rest still works
            out["clip"] = f"skipped ({type(e).__name__}: {e})"
        try:
            from . import faces
            if not (stop and stop()) and faces.has_models():
                _detail(step, "face_index", "Loading face model…")
                out["faces"] = faces.index(db, progress=quiet, step=sub("face_index"), stop=stop)
        except Exception as e:
            out["faces"] = f"skipped ({type(e).__name__}: {e})"
        try:                                                   # head angle, eyes, smile: for the best photo
            from . import face_quality
            if not (stop and stop()) and faces.has_models() and face_quality.has_model():
                _detail(step, "face_quality", "Loading face quality model…")
                out["face_quality"] = face_quality.index(db, progress=quiet, step=sub("face_quality"), stop=stop)
        except Exception as e:
            out["face_quality"] = f"skipped ({type(e).__name__}: {e})"
        try:
            from . import ocr
            if not (stop and stop()) and ocr.has_models():
                _detail(step, "ocr_index", "Loading text model…")
                out["ocr"] = ocr.index(db, progress=quiet, step=sub("ocr_index"), stop=stop)
        except Exception as e:
            out["ocr"] = f"skipped ({type(e).__name__}: {e})"
        try:                                                   # what each folder was (Dashain, a wedding): suggestions
            from . import clip, occasion_score                 # only, never a rename
            if not (stop and stop()):
                out["occasions"] = occasion_score.refresh(db, clip.get(), stop=stop)
        except Exception as e:
            out["occasions"] = f"skipped ({type(e).__name__}: {e})"
    _say(progress, f"index: {json.dumps(out)}")
    return out


def run(db, dry_run=False, index=True, progress=print, step=None, stop=None):
    """The whole pipeline. Returns a summary with every batch id (for undo).
    step(stage, done, total[, detail]): "organise" while grouping and moving, then the index stages.
    stop(), optional: checked between steps (a step that started finishes, so the journal stays whole)."""
    stopped = lambda: bool(stop and stop())
    with _running:
        out = {"approve": [], "trash": None, "folders_removed": 0, "regroup": None, "moved": 0}
        _detail(step, "organise", "Organising events…")
        stats = group.run(db, dry_run=dry_run)[0]
        out["grouped"] = {k: stats.get(k) for k in ("files", "events", "trips")}
        _say(progress, f"grouped: {out['grouped']}")
        if dry_run or stopped():
            return out
        out["flattened"] = flatten(db)
        ids = _open_ids(db)
        moved = 0
        if ids:
            _detail(step, "organise", "Moving into folders…")
        for k in range(0, len(ids), CHUNK):
            if stopped():
                break
            r = approve.approve(db, ids[k:k + CHUNK])
            out["approve"].append(r["batch"])
            moved += r["moved"]
            if r["failed"]:
                out.setdefault("failed", []).extend(r["failed"][:20])
        out["moved"] = moved
        _say(progress, f"approved: {len(ids)} folders, {moved} files moved into organised/")
        try:
            t = dupes.trash(db)
            out["trash"] = {"batch": t.get("batch"), "files": t.get("trashed")}
            _say(progress, f"spare copies to Trash: {t.get('trashed')}")
        except MoveError:                                       # none
            pass
        try:
            out["folders_removed"] = len(cleanup.remove(db).get("removed", []))
        except MoveError:
            pass
        if moved and not stopped():
            _detail(step, "organise", "Regrouping folders…")
            p = regroup.plan(db)
            if p["folders_moving"]:
                r = regroup.apply(db)
                out["regroup"] = {"batch": r["batch"], "moved": r["moved"], "folders_after": r["folders_after"]}
                _say(progress, f"regrouped: {r['moved']} files, {r['folders_after']} folders in organised/")
        if step:
            step("organise", 1, 1)
        if index and not stopped():
            out["index"] = _index(db, progress, step, stop)
        return out


def main():
    import argparse
    from .db import connect
    ap = argparse.ArgumentParser(prog="photolib.auto", description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="group only and print what was found; nothing moves")
    ap.add_argument("--no-index", action="store_true", help="skip search and faces indexing")
    ap.add_argument("--index-only", action="store_true", help="only index search and faces; nothing moves")
    a = ap.parse_args()
    db = connect()
    if a.index_only:
        _index(db, print)
        return
    if not a.dry_run and not [s for s in config.SOURCES if s != config.INBOX_DIR] \
            and not db.execute("SELECT 1 FROM media WHERE rel_path LIKE ?", (f"{organize.LIB}/{config.INBOX_DIR}/%",)).fetchone():
        sys.exit("photolib.auto: no source folders in config.json and nothing in Inbox: nothing to organise")
    print(json.dumps(run(db, dry_run=a.dry_run, index=not a.no_index), indent=2, default=str))


if __name__ == "__main__":
    main()
