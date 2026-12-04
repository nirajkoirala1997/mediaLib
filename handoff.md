# Handoff: photolib (best photo score and "Best of" albums)
Updated: 2026-12-04 · Workstream: smart albums built on face quality; earlier UI and Undo work is finished

## 1. Goal
photolib: a Python stdlib server (`photolib/server.py`, port 8765) with vanilla JS/CSS in `web/`. No framework, no build step. It runs on macOS, Windows and Linux.

Current direction, from the user: smart albums should come from the people in the photos and from how good each photo is, not from dates. Memories already covers festivals and dates. The best photo is one where every face is clear: facing the camera, eyes open, sharp, a smile is a plus. The first album built on this is "Best of <year>". Further album ideas the user liked (not started): "<person> growing up", "You and <person>", "The whole family", portraits, "Hidden gems", trips by place, and clean-up of likely non-keepers.

User preferences (must respect):
- Show findings to the user **before** changing anything, and fix only what they approve.
- Small, focused commits. Plain CSS using `web/tokens.css`. No new dependencies; extra model files from the existing InsightFace pack were approved. Comments explain *why*. UK spelling.
- Run `python -m pytest tests -q` before pushing, and extend existing tests.
- Commit and push only to `claude/eager-galileo-7pk3i4`. **No PR** unless asked.
- Don't add skip markers to the 5 GeoNames tests in `tests/test_group.py`.
- Be honest about confidence; untested accuracy must be said plainly.

## 2. Current state
- **Done, pushed and verified** (the branch is at `eceb609` on origin; full suite: 636 passed, only the 5 GeoNames failures):
  - `e0259db` Occasion album Undo restores each folder's previous state (it did nothing after a refresh, and it reset accepted or edited labels).
  - `73e111c` Setup keeps two more files from `buffalo_l.zip`: `1k3d68.onnx` (68 points in 3D, 143,607,619 bytes) and `2d106det.onnx` (106 points in 2D, 5,030,888 bytes). Their sha256s are in `photolib/install.py` `FACES`. Existing installs download the 288 MB zip once more on the next setup run.
  - `4f6e075`, `abaeefe`, `51add3f`, `7b59fa1` `photolib/face_quality.py`:
    - Per face it stores yaw, pitch, roll, eye openness, smile and face sharpness in the new `face_quality` table.
    - `scores(db)` gives a per-photo score: the weakest main face counts most; background faces don't count; a small smile bonus and finer tie-breakers. A favourite adds 1.5, above anything the maths can reach.
    - `best(db, ...)` picks the top photos: one per near-duplicate burst or 2-minute window, an optional date range, and an optional per-person limit. The per-person limit also covers unnamed faces, grouped by vector.
    - `report` writes an HTML check page of the best and worst photos.
  - `6ee2c14` Background indexing (`photolib/auto.py`) runs face quality after faces. The upload progress shows it as "Face quality".
  - `eceb609` `photolib/best_album.py`, the "Best of <year>" album:
    - Shown when a year has at least 8 photos scoring 0.7 or more: 40 photos, no person in more than 25%, the best photo as cover, newest first.
    - Remove takes out that photo only, stored in the `best_removed` table; Undo deletes the row.
    - Server routes: `/api/albums` and `/api/albums/best-YYYY`; `/api/albums/remove` and `/api/albums/restore` with `id` starting `best-`. Phone GET is allowed for `best-YYYY`.
    - Browser: `web/albums.js` and `web/photos.js`. Checked in Playwright: the album card shows, the album opens, Remove and Undo work, and the console shows no errors.
- **Not started:** the other people-based albums in section 1, and CLIP "how good it looks" as a non-face signal.
- **Stopped at:** the user asked for this handoff after the "Best of" album was pushed. These three open items were offered and not yet approved (details in section 5): score caching, guest Undo, occasion albums on phones.

## 3. Decisions and findings
- **Decision:** head angle and smile come from the 3D model; eyes come from the 2D 106-point model. **Finding:** the 3D model's eye points barely change on shut eyes. Two women looking down with eyes nearly shut read 0.21–0.23 on it, while open eyes read 0.25–0.29. The 106-point model reads shut or downcast eyes at 0.10–0.14.
- **Finding:** both models take a 192 px crop centred on the face box, 1.5× its larger side, as **raw 0–255 RGB** (no mean or std scaling). Evidence: the eye positions match the detector's within about 2% of face width; with (x−127.5)/128 the error was about 30%.
- **Finding:** InsightFace's own head-angle code needs `meanshape_68.pkl` from its Python package, which isn't in the zip. Head angle here is plain geometry on the 3D points: yaw from the outer eye corners 36→45, pitch from nose bridge 27 to chin 8 minus `PITCH_LEVEL=4`, roll from the eye line.
- **Calibration**, from 174 faces in 92 public photos, judged by eye (no labelled data):
  - Eyes count as open from 0.15 to 0.24.
  - A real grin (smile 0.64–0.72) excuses narrowed eyes, because a laughing squint reads like a blink. Smile runs about 0.55 neutral and 0.70–0.93 for a big grin.
  - Detections below 0.6 confidence are not faces (the back of a head, a camera); real faces had a median of 0.87.
  - A face counts as background if it is under a third of the biggest face, under a fifth of the sharpest face's sharpness, or cut off at the frame edge while not the main face.
- **Finding:** on the public photos, the top 24 were all sharp, frontal, smiling portraits, and about 14 of the bottom 16 were genuinely weaker. The score is blind to non-face merit: a sharp Messi action shot ranked near the bottom.
- **Decision:** "Best of" albums hold photos, not folders, so removal is per photo. The occasion albums still work per folder.
- **Licence:** InsightFace buffalo_l is for non-commercial use only (`FACES_LICENCE` in `install.py`).

## 4. Files and environment
- `photolib/face_quality.py`: the models, geometry, index, `scores`, `best`, `_people` and `report`.
- `photolib/best_album.py`: the "Best of" album.
- `photolib/schema.sql`: the `face_quality` and `best_removed` tables.
- `photolib/occasion_score.py`: the occasion albums and Undo.
- `photolib/install.py`: `FACES`.
- Changed files: `photolib/server.py`, `photolib/auto.py`, `web/albums.js`, `web/photos.js`, `web/upload.js`.
- Tests: `tests/test_face_quality.py` (19), `tests/test_best_album.py` (7), and the album tests in `tests/test_occasion_score.py`.
- Environment: Linux container, Python 3.13, onnxruntime 1.29, Playwright and Chromium pre-installed (don't reinstall them).
  - Network: `huggingface.co`, `vis-www.cs.umass.edu`, `codeload.github.com` and `download.geonames.org` are blocked (403).
  - `github.com` release downloads and `raw.githubusercontent.com` work.
  - The GitHub API only reaches this repository.
- Sandbox (scratchpad, may be gone): `/tmp/claude-0/s/183257739626/scratchpad/lib2` has 92 public photos, the models in `photolib/models/buffalo_l/`, and dates set across 2025. Rebuild and run, from the repository root:
  ```
  export PHOTOLIB_DATA=<lib>/photolib
  python -m photolib.scan all
  python -m photolib.auto --index-only
  python -m photolib.face_quality report check.html -n 24
  PHOTOLIB_NO_AUTO_QUIT=1 python3 -m photolib.server --no-browser &
  ```
  - Get the models from `https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip`.
  - Get the photos from `raw.githubusercontent.com`: `serengil/deepface/master/tests/unit/dataset/img1..80.jpg`, `davisking/dlib/master/examples/faces/*.jpg`, `ageitgey/face_recognition/master/examples/*.jpg`, `TadasBaltrusaitis/OpenFace/master/samples/sample1.jpg`, `opencv/opencv/master/samples/data/{lena,messi5}.jpg`, `deepinsight/insightface/master/python-package/insightface/data/images/t1.jpg`.
- Test: `python -m pytest tests -q` (about 2 minutes; expect only the 5 `test_group` GeoNames failures).

## 5. Failed attempts and open issues
- **Tried:** public face datasets with labels (WIDER FACE and AFLW2000 on Hugging Face, LFW) → `curl: (56) CONNECT tunnel failed, response 403` → blocked by the network policy. The calibration therefore rests on my visual judgement, not on labels.
- **Tried:** eye openness from the 3D model → it can't tell shut from open (see section 3) → replaced by the 106-point model.
- **Open: real-library check.** Nothing has been tested on the user's own photos. Children, low light, glasses and selfies are untested. The user was going to ask a remote session for real photos. On their machine:
  ```
  ./run.command photolib.install
  ./run.command photolib.face_quality index
  ./run.command photolib.face_quality report best-photo-check.html -n 20
  ```
  The target: 8 or more of the top 10 match the user's own choice.
- **Open: speed (offered, not approved).** `scores()` reruns on every `/api/albums` request: 8 ms for 92 photos. Hypothesis: about a second or more at 50,000 faces (not measured). The fix would be a cache invalidated after indexing and by favourite or rating changes.
- **Open: guest Undo (offered, not approved).** Phone guests can remove from "Best of", but `/api/albums/restore` is admin-only (`PHONE_POST_ADMIN`), so their Undo fails.
- **Open: occasion albums on phones (offered, not approved).** This predates this session: `PHONE_GET` in `server.py` allows `api/albums/\d+` and `best-\d{4}`, not `occ-...`.
- **Open: earlier review findings on occasion albums (never approved):**
  - The Remove button and tooltip don't say that one photo removes its whole folder.
  - The Remove button shows for guests although it's admin-only.
  - Restore doesn't check that the occasion is still in the "Not this" list, and doesn't limit the name's length.
  - The toast says "folders" where the album card says "days".
- **Open:** the phone layout of "Best of" hasn't been checked.

## 6. Next steps
1. Ask the user which of these to do first: the speed cache, the guest Undo, occasion albums on phones, or the next people album ("Growing up" or "You and <person>", built on `face_quality.best` with `only=` and a person filter).
2. If real photos become available, run the check page and adjust the levels in `face_score` and `_finish` (`photolib/face_quality.py`). Extend `tests/test_face_quality.py` with each change.
3. Verify every change with `python -m pytest tests -q` and a Playwright run against the sandbox server, then push to `claude/eager-galileo-7pk3i4`.

**Resume here:** Start with step 1. Don't redo: the face-quality models, the calibration, the "Best of" album, or the occasion Undo fix. Keep the decisions in section 3 unless real-library evidence contradicts them.
