# Handoff: photolib UI polish pass
Updated: 2026-12-04 · Workstream: UI/motion polish across web/ (desktop + phone shell)

## 1. Goal
UI polish and loose-ends pass over every page of photolib (Python stdlib server `photolib/server.py`, port 8765; vanilla JS/CSS in `web/`, no framework, no build step). The main focus is motion: tokens, enter/exit parity, interruptions, reduced motion, gestures and performance.

User preferences (must respect):
- Write a findings list and show it to the user **before** changing anything. Fix only what they approve.
- Small, focused commits. Plain CSS using the tokens in `web/tokens.css`. No new dependencies, no framework. Comments explain *why*.
- UK spelling is the house style.
- Don't change backend behaviour unless a UI bug needs it.
- Run `python -m pytest tests -q` before pushing. Extend existing tests where relevant (e.g. `tests/test_gestures.py`).
- Commit and push only to branch `claude/eager-galileo-7pk3i4`. **No PR** unless asked.
- After fixing, give before/after screenshot pairs (light/dark, reduced motion on/off, desktop 1400 and ~800 px, phone 390×844).

## 2. Current state
- **Done (pushed, verified on the remote):** commit `960ce02` "Folder delete: the folder's photos fly into the bin, and the show lasts as long as the work" (`web/organize.js` only). This is the user's own reported bug. Details:
  - `trashShow` takes a new `opt.spill` (thumbnail hashes from `FOLDERS[path].covers`, via a new `folderThumbs()` helper). Thumbnails rise from the deleted folder's slot, up to 18. They are always sent, even when the server is already done, and more stream while it is still working.
  - The bin holds open via `t.pending` until they land. The counter counts up per landing (`t.landing`), and `tfxClose` sets the final total.
  - The grid reflow (`opt.after`) is deferred until the bin shuts, for spill shows only.
  - Slower dives: 820–1020 ms, 45 ms stagger. Minimum show 1700 ms with lifted ghosts.
  - Verified in Playwright: deleting a 15-photo folder takes about 3.3 s, and the counter reaches 15/15 as the last photo lands. Two folders (21 items) take about 5 s. Reduced motion gives a 1.8 s fade with no ghosts. Undo restores, with no console errors.
- **Not started:** every other item in the findings list (section 3). The user has not approved them yet.
- **Stopped at:** the user asked to commit and push. The push was confirmed already done (`960ce02` is on the remote).
- `handoff.md` itself is not committed.

## 3. Decisions and findings
- **Decision:** the folder spill uses the folder's cover pool (up to 6 hashes, repeated), not real per-file ids. This is because folder delete has no ids client-side, and the covers are already cached by the cards.
- **Open for the user:** two folders together take about 5 s. They may want the 18-photo cap lowered or faster dives.

**Findings awaiting approval:**
1. The global reduced-motion rule (`web/components.css:92`, `animation-iteration-count:1` and 1 ms) kills the busy indicators: `rs-turn` (rescan), `vlt-slide` (vaults) and `mfxFlow` (mover). Proposal: exempt them and use a slow opacity pulse instead.
2. Hard-coded durations and easings bypass the tokens. Locations: `photos.css:88–94` (view transitions), `components.css:216–217`, `photos.css:669–798` (bin/mover FX), the story `.45s`, the upload bar, and `mx-kpi`. JS: `mobile.js:327,342,394,519` and `stories.js:487` hard-code `cubic-bezier(0.2,0.8,0.2,1)`. Recommendation: keep the playful bin/mover springs in `organize.js` as they are.
3. `#toast` uses `transition: all` (`photos.css:203`). Limit it to transform and opacity.
4. Trash: the "Empty Trash…" button is enabled with 0 items.
5. Every empty state is one line of bare grey text. Proposal: a shared `.mx-empty` block (icon, title and hint).
6. The People empty state tells users to run `./run.command photolib.faces index`. The wording change needs user OK.
7. The phone calls Organised "Review" (`mobile.js:152`). Desktop says "Organised".
8. `#stopped` uses `z-index: 1000` (`photos.css:395`), outside the `--z-*` scale.

**Verified OK (no change needed):**
- Rapid nav, open/close and FLIP interruptions leave no ghosts or hidden cards and give no view-transition errors.
- Guest vs Admin on the phone match the server allow-lists.
- CSS reduced motion covers `mobile.css` and `phone.css` through the global rule in `components.css`.
- No TODO/FIXME anywhere.

**Still unchecked:** slowed-motion (CDP `Animation.setPlaybackRate`) frames of the open/close morph and the Photos↔Folders swap; pinch on the phone; a library with thousands of items and a profile; the upload/unzip flow; the "drive missing" state in `storage.html`; long breadcrumb and album names.

## 4. Files and environment
- `web/organize.js`: the folder delete path (`deleteFolder`/`deleteFolders` around lines 313–400) and the bin show (`trashShow`, `tfxClose` around lines 1048–1150).
- `web/components.css`, `web/photos.css`, `web/tokens.css`, `web/mobile.js`, `web/stories.js`: targets for the pending findings.
- The previous session's scratchpad held `findings.md`, the screenshots and the Playwright scripts (`tour.js`, `phone.js`, `del.js`, `multi.js`). Its path changed since then, so treat those files as **lost (unverified)**. Section 3 has the findings content.
- Environment: Linux container, Python 3.13, pillow, pillow-heif and numpy installed, ffmpeg present, Playwright and Chromium pre-installed (don't reinstall them).
- Setup: build a dummy library first, then start the server:
  - Generate JPEGs with PIL into `<lib>/Photos/<sub-folders>`. To add EXIF dates use `ex=im.getexif(); ex.get_ifd(0x8769)[36867]="YYYY:MM:DD 12:00:00"`.
  - Start the server:
  ```
  PHOTOLIB_DATA=<lib>/photolib PHOTOLIB_NO_AUTO_QUIT=1 python3 -m photolib.server --no-browser &
  python -m pytest tests -q
  ```
- Phone shell:
  - **Guest:** POST `/api/phone/connect` `{role:"guest"}` from the desktop page, then open the returned `url` on port 8766.
  - **Admin:** an Admin code is refused on a non-private IP, which the container has. Use the Mac preview `http://localhost:8765/web/mobile.html`, which acts as Admin.

## 5. Failed attempts and open issues
- **Tried:** `curl -XPOST /api/rescan` → `forbidden` (origin check). Restarting the server rescans instead.
- **Tried:** getting an Admin phone code via `PHOTOLIB_PHONE_IP=127.0.0.1` / `192.0.2.2` → refused with "is not a home-network address". `ip addr add` isn't available (`ip: command not found`). Use the Mac preview instead.
- **Tried:** in the first spill version the thumbnails never flew, because the server finished in about 75 ms, before the stream started. The fix is the "owed" guarantee. Later the counter jumped to the end because it divided by the falling `owed`. Fixed by capturing the value once (`still2go`).
- **Open:** 8 pytest failures that also fail on a clean tree:
  - 5 in `tests/test_group.py` (e.g. `test_trip_from_days_away`). These look like a real, existing problem.
  - 3 in `tests/test_shutdown.py::RealProcess`. Hypothesis (not tested): they clash with a dev server running on port 8765. To check, stop the server and rerun the file.

## 6. Next steps
1. Ask the user which findings in section 3 to fix and get answers to the decisions (People wording, keeping the springs, shared empty state, the 5 s multi-folder show).
2. Fix the approved items one commit each. Start with #1 (busy indicators under reduced motion) and #4 (Empty Trash disabled).
3. Verify each fix in Playwright (both themes, reduced motion on and off, desktop and phone), produce before/after pairs, run pytest, then push to `claude/eager-galileo-7pk3i4`.

**Resume here:** Start with step 1. Don't redo: the folder-delete fix (`960ce02`) or the exploration and interruption audit.
