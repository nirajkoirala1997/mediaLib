# Handoff: photolib (UI polish, "Added today", smart album undo)
Updated: 2026-12-04 · Workstream: smart (occasion) album Undo bug; earlier UI work is finished

## 1. Goal
photolib: Python stdlib server `photolib/server.py` (port 8765) plus vanilla JS/CSS in `web/`. No framework, no build step.

User preferences (must respect):
- Show findings to the user **before** changing anything, and fix only what they approve.
- Small, focused commits. Plain CSS using `web/tokens.css`. No new dependencies. Comments explain *why*. UK spelling.
- Change backend behaviour only when a UI bug or feature needs it.
- Run `python -m pytest tests -q` before pushing, and extend existing tests.
- Commit and push only to `claude/eager-galileo-7pk3i4`. **No PR** unless asked.
- The user said "skip that" about the 5 GeoNames tests: **don't** add skip markers to them.

## 2. Current state
- **Done, pushed and verified** (in Playwright and pytest; the branch is in sync with origin at `3887e27`):
  - **"Added today":**
    - Backend: `b074e87`. New `media.added_ms`, `/api/recent`, and a once-a-minute folder-mtime watcher that starts a rescan.
    - UI: `572e6e8` (`web/recent.js`, used by desktop and phone).
    - Count fix: `505457f`. Its message is mislabelled: that commit holds one line of the strip, and the count fix is in `572e6e8`. It's already pushed, so it was left as is.
  - **The 8 approved UI findings**, one commit each, `d7fd91e`..`591fa9b`:
    - busy indicators under reduced motion
    - Empty Trash disabled when empty
    - toast transition
    - `--z-top` token
    - phone "Organised" label
    - People empty state, with a new `face_models` flag on `/api/people`
    - shared `.mx-empty.block` empty state
    - motion tokens (`--dur-nav`, `--ease-out`)
  - **Shutdown fix** (`3887e27`): request-thread database connections are now closed in `Handler.finish` via `close_db()`, and startup uses `contextlib.closing`. All of `test_shutdown` passes.
- **In progress (uncommitted):** `tests/test_occasion_score.py` has 2 new tests that **fail on purpose** and reproduce the bugs:
  - `test_album_undo_after_a_refresh`
  - `test_album_undo_keeps_your_own_label`
- **Stopped at:** about to change Undo so it restores exactly what was there before. The user asked for this handoff before that fix was written.

## 3. Decisions and findings
- **Finding, the smart album Undo bugs** (code in `photolib/occasion_score.py`, around lines 730–845):
  1. `album_remove` calls `reject()`, which sets state to `rejected`. Any `refresh()` that runs before Undo re-scores the folder with that occasion excluded and overwrites `occasion`. Then `album_restore` hits `occasion` None or a state other than `rejected`, and does nothing. Refresh runs after every indexing pass, which is more often now because of the new minute watcher.
  2. `album_restore` always sets `state='suggested'`. A label you accepted or edited loses its state, and an edited label whose `status` isn't `labelled` doesn't come back to the album.
  - Evidence: the 2 new tests fail with `[] != ['occ-dashain']` and `('suggested', ...) != ('edited', ...)`.
- **Planned fix (not written yet):**
  - `album_remove` captures each hit folder's prior `{key, state, status, occasion, name}` and returns it as `undo`.
  - `album_restore` takes that list. It validates `occasion in oc.BY_KEY` and `state in (suggested, accepted, edited)`, writes those fields back, and removes the occasion from `rejected`.
  - Update the server (`/api/albums/restore`, around `server.py:1548`, which currently reads `body.get("keys")`) and `web/albums.js:143` (currently `{ keys: res.keys }`) to send `undo`.
  - Keep accepting `keys` for back-compatibility, or update the existing `test_album_remove_undo`, which passes `r["keys"]`.
- **Finding, the 5 `test_group` failures** are caused by missing GeoNames data in this container, not by a code bug. With a stand-in `/home/user/geo` holding 3 towns, all 12 tests pass. The stand-in was removed afterwards.
- **Decision:** "Added today" uses index time and local midnight. Existing rows and a library's first scan stay NULL. A copy, Finder move or edit inherits the content's time.

## 4. Files and environment
- `photolib/occasion_score.py` (`album_remove`, `album_restore`, `reject`, `refresh`), `photolib/server.py`, `web/albums.js`, and `tests/test_occasion_score.py` (album tests around line 490).
- Environment: Linux container, Python 3.13, Playwright and Chromium pre-installed (don't reinstall them). `download.geonames.org` returns 403 from the proxy.
- Sandbox library: the session scratchpad `lib/` held one. It may be gone (unverified). To rebuild, make JPEGs with PIL under `<lib>/Photos/...`, `mkdir <lib>/photolib`, then run:
  ```
  PHOTOLIB_DATA=<lib>/photolib PHOTOLIB_NO_AUTO_QUIT=1 python3 -m photolib.server --no-browser &
  python -m pytest tests/test_occasion_score.py -q -k album
  python -m pytest tests -q        # expect only the 5 test_group GeoNames failures
  ```

## 5. Failed attempts and open issues
- **Tried:** downloading GeoNames → `curl: (22) The requested URL returned error: 403` (network policy).
- **Open:** the before/after screenshot pairs for the 8 UI fixes were never produced as a full set (both themes, reduced motion on and off, 1400 px, 800 px, phone). Offered to the user, not requested yet.
- **Open:** the JS durations in `mobile.js`, `stories.js` and `photos.js` are still numbers. Only the easing was moved to a token.

## 6. Next steps
1. Implement the planned fix in section 3. Then run `python -m pytest tests/test_occasion_score.py -q`. Expected: everything passes, including the 2 new tests and the existing `test_album_remove_undo`.
2. Update `server.py` and `albums.js` to send `undo`. Check in Playwright: in an occasion album, select photos, choose Remove, then Undo from the toast, and the album should come back.
3. Run the full suite (only the 5 GeoNames failures are expected). Commit one fix plus its tests, push, and report to the user. Then tell them whether anything else in the smart albums looks wrong.

**Resume here:** Start with step 1. Don't redo: the "Added today" feature, the 8 UI fixes, the shutdown fix, or the GeoNames investigation.
