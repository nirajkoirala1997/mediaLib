# Handoff: photolib (smart albums built on people and photo quality)
Updated: 2026-12-07 · Workstream: automatic albums. The "Best of" and people albums are done and merged into `main`.

## 1. Goal
photolib is a Python stdlib server (`photolib/server.py`, port 8765) with vanilla JS/CSS in `web/`. There is no framework and no build step, and it runs on macOS, Windows and Linux.

Direction from the user: smart albums should come from the people in the photos and from how good each photo is, not from dates. Memories already covers festivals and dates. The best photo is one where every face is clear: facing the camera, eyes open, sharp, and a smile is a plus.

User preferences (must respect):
- Show findings to the user **before** changing anything, and fix only what they approve. "Go ahead in one go" was given for the albums work only.
- Small, focused commits. Plain CSS using `web/tokens.css`. No new dependencies. Comments explain *why*. UK spelling.
- Run `python -m pytest tests -q` before pushing, and extend the existing tests.
- Work on `claude/eager-galileo-7pk3i4`. The user has twice asked to merge into `main`; both times this was done as a PR merged through the API. Don't merge without asking again.
- Don't add skip markers to the 5 GeoNames tests in `tests/test_group.py`.
- Don't let `handoff.md` reach `main`: the user had it removed before the first merge. Delete it on the branch before any merge.
- Be honest about confidence; untested accuracy must be said plainly.

## 2. Current state
- **Done and merged into `main`:**
  - [nirajkoirala1997/mediaLib#1](https://github.com/nirajkoirala1997/mediaLib/pull/1) (merge commit `09d262f`):
    - Face-quality scoring in `photolib/face_quality.py`, with its two models.
    - The "Best of <year>" album (`photolib/best_album.py`).
    - A fix so occasion album Undo restores each folder's previous state.
  - [nirajkoirala1997/mediaLib#2](https://github.com/nirajkoirala1997/mediaLib/pull/2) (merge commit `550a7cd`), in 3 commits:
    - `2cb76c9`: `face_quality.scores()` is cached and only worked out again when `_stamp()` changes (faces measured or measured again, faces rejected or moved between people, favourites, ratings). Each score's detail now also gives `main` (the face ids that count) and `lead_w`.
    - `33a4676`: occasion `album_restore` only undoes a real remove (the occasion must be on the folder's `rejected` list), and refuses a name over `NAME_MAX = 120`.
    - `2aaaa8b`: `photolib/people_albums.py`, the people albums:
      - `grow-<pid>` "<Name> growing up": 6 photos per year, needs 3 years.
      - `pair-<a>-<b>` "<A> and <B>": the top 3 pairs, each with at least 8 photos together.
      - `family` "The whole family".
      - `portraits` "Portraits".
      - `gems` "Hidden gems".
    - Also in `2aaaa8b`:
      - Remove is per album, stored in the `smart_removed` table, and Undo deletes the row.
      - Phones can open every automatic album, and guests may call `/api/albums/restore` except for occasion albums.
      - The occasion album's Remove button reads "Remove their folders" and is `admin-only`.
      - Each album card gets a cover not already used by another card.
  - Evidence:
    - The last full suite run here: 647 passed and only the 5 GeoNames failures. One test was added after that run, and only the targeted tests were run again (34 passed).
    - Playwright on the sample library: "Best of 2025", "Portraits" and "Hidden gems" show and open with no console errors at desktop and phone width, and Remove then Undo works.
- **Merged without CI:** both PRs were merged without waiting for GitHub Actions. Whether CI passes on `main` is not checked.
- **Not started:**
  - Trips by place (blocked: GeoNames can't be downloaded here).
  - Clean-up of likely non-keepers. It suggests deletions, so it needs the user's go-ahead on how it works.
  - A "This is me" person, which would make a real "You and <person>" album possible.
  - CLIP "how good it looks" as a signal for photos without faces.
- **Stopped at:** PR #2 merged; the user asked for this handoff.

## 3. Decisions and findings
- **Decision:** only named people (`person.auto = 0`) and main faces count in the people albums. An "Unnamed N" guess could put strangers in a family album.
- **Decision:** "You and <person>" became pairs, because there is no "me" person in the schema.
- **Decision:** people albums need a score of at least `OK = 0.5`. Portraits and gems need `best_album.GOOD = 0.7`. Every album needs at least 6 photos before it shows.
- **Finding:** `collection` also holds folders and events, so "Hidden gems" excludes only photos in `kind = 'album'` collections. A first version excluded every photo; a test caught it.
- **Finding:** the cache key includes `id(db)`, because every in-memory database has an empty path.
- **Earlier decisions still hold:**
  - Head angle and smile come from `1k3d68.onnx`; eyes come from `2d106det.onnx`.
  - The scoring levels were set by eye from 92 public photos; no labelled data was available.
  - The buffalo_l models are for non-commercial use only.

## 4. Files and environment
- `photolib/face_quality.py`: the scores (`_scores`), the cache (`scores`, `_stamp`), `best`, `_people`, and the check-page `report`.
- `photolib/people_albums.py`: the new albums. `KINDS` sets the order they show in.
- `photolib/best_album.py`: "Best of"; `columns()` and `_rows()` are shared with the people albums.
- `photolib/occasion_score.py`: the occasion albums.
- `photolib/schema.sql`: the `best_removed` and `smart_removed` tables.
- `photolib/server.py`:
  - The `/api/albums*` routes.
  - `people_albums_id()` recognises a people-album id.
  - `PHONE_GET`, `PHONE_POST_GUEST` and `PHONE_POST_ADMIN` set what phones may do.
- `web/albums.js`: `albByPhoto` (albums where Remove takes out photos) and `ALB_PEOPLE_TEXT` (the album descriptions).
- `web/photos.js`: the route regex for album ids.
- Tests: `tests/test_people_albums.py` (11), `tests/test_best_album.py`, `tests/test_face_quality.py`, `tests/test_occasion_score.py`, `tests/test_phone.py`.
- Environment: Linux container, Python 3.13, Playwright and Chromium pre-installed (don't reinstall them).
  - Blocked by the network policy: `huggingface.co`, `codeload.github.com`, `download.geonames.org`.
  - `github.com` release downloads and `raw.githubusercontent.com` work.
- Sample library (may be gone): `/tmp/claude-0/s/183257739626/scratchpad/lib2`. It holds 92 public photos dated across 2025, with no named people.
  - Rebuild steps are in git history: `git show 00a230d:handoff.md`, section 4.
  - Run the server, from the repository root:
  ```
  export PHOTOLIB_DATA=/tmp/claude-0/s/183257739626/scratchpad/lib2/photolib
  PHOTOLIB_NO_AUTO_QUIT=1 python3 -m photolib.server --no-browser &
  ```
  - The Albums page is at `http://localhost:8765/#albums`. The phone-width check used a narrow desktop browser, not the real phone app.
- Test: `python -m pytest tests -q` takes about 2 minutes; expect only the 5 `test_group` GeoNames failures.

## 5. Failed attempts and open issues
- **Tried:** labelled face datasets (WIDER FACE, AFLW2000, LFW) → `curl: (56) CONNECT tunnel failed, response 403` → blocked, so the calibration rests on visual judgement.
- **Open: not seen with real people.**
  - "Growing up", the pair albums and "The whole family" are covered by tests only. The sample library has no named people.
  - Nothing has been checked on the user's own library: children, low light, glasses and selfies are untested.
  - On their machine:
  ```
  ./run.command photolib.face_quality index
  ./run.command photolib.face_quality report best-photo-check.html -n 20
  ```
- **Open: is the cache fast enough?** It helps after the first visit, but people albums still run `best()` per album on each request. Hypothesis: slow on a library with many named people (not measured).
- **Open:** whether CI passes on `main` is not checked.

## 6. Next steps
1. Check the GitHub Actions result on `main` (commit `550a7cd`). Fix anything that fails, on the branch.
2. Ask the user which to do next: a "This is me" person (for "You and <person>"), the clean-up of likely non-keepers (agree how it works first), or a check on their own library.
3. Verify with `python -m pytest tests -q` and a Playwright run, push to `claude/eager-galileo-7pk3i4`, and remove `handoff.md` before any merge.

**Resume here:** Start with step 1. Don't redo: the face-quality models, the calibration, the "Best of" or people albums, the score cache, guest Undo, phone access, or the occasion restore fix.
