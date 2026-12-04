# Windows port (branch `windows-port`)

## Goal

photolib should run on Windows as well as macOS and Ubuntu, including **one library drive (exFAT) used on all
three**.

Before this work it ran only on macOS. It ran on Linux only when the code was on the same drive as the library.

Decisions:
- **Backups:** a sync written in Python on every OS, replacing rsync. Robocopy was rejected: odd exit codes, no
  dry-run or progress output we can use, and `/MIR` is risky.
- **Python runtime:** `runtime/` and `vendor/` get one folder per platform and CPU, so one drive can hold a copy
  for each OS without them overwriting each other.
- **Launchers:** `setup.bat` and `run.bat` on top of a Python launcher (`photolib/launch.py`). No packaged
  installer yet.
- **Tests:** CI on macos-latest, ubuntu-latest and windows-latest.

**The rule every phase keeps:** `rel_path` in the database is always NFC, uses forward slashes, and is relative to
VOLUME, whatever OS wrote it.

## Status

| Phase | State |
|---|---|
| 0 CI | done. The Windows job is required (no `continue-on-error`) since 2026-12-03 |
| 1 Paths and names | done |
| 2 Startup and processes | done (CI green on all three) |
| 3 Finding drives | done (CI green). Plus: /media/<name> on Linux, the remembered folder opened directly, storage picker (`storage.py`, `/api/storage/browse`, `/api/storage/select`), `setup.command --data/--remember` |
| 4 Windows file safety | written: `photolib/winfs.py` (locked-file retry on winerror 5/32/33, `\\?\` for 240+ chars, hidden attribute) used for every rename/replace/unlink; `Image.open` closed in `media.render` and `categories.paper_score`; `.photolib-hidden` hidden on Windows; 2 s mtime slack in `scan.ingest` and `mirror.status`. exFAT measured on macOS, Ubuntu and Windows 11 (identical: 10 ms steps, no hour shift) |
| 5 Backup sync in Python | done: `mirror._sync_tree` (rsync rules, no rsync), `tests/test_sync_tree.py` |
| 6 UI and docs | done: `platform` in /api/state and /api/storage, OS-neutral wording, Linux reveal over D-Bus, Delete / Ctrl+Backspace for Trash, Ctrl+ shortcut titles, per-OS path placeholders, Windows Firewall note on Connect Phone, README "One drive for Mac, Windows and Linux" |

## Phase 0: CI (done)

[.github/workflows/tests.yml](../.github/workflows/tests.yml):
- **Layout:** the repo is checked out as `photolib/app`, with packages in `photolib/vendor`, the same layout as on a
  drive.
- **ffmpeg** is installed on every runner.
- **GeoNames data** is downloaded with the app's own installer and cached; the grouping tests need it for place
  names.

Changes to the tests:
- `PYTHONPATH` is joined with `os.pathsep`, not `:`.
- The `test_storage` wait for server start is 60 s, because the macOS runners are slow.
- Skipped on Windows until phase 2:
  - the SIGKILL test in `test_shutdown`
  - the bash `SetupCommand` tests in `test_install`

## Phase 1: Paths and names (done)

[photolib/paths.py](../photolib/paths.py) has no imports from photolib, because `config.py` needs it.

| Helper | What it does |
|---|---|
| `to_rel` | path → stored form (NFC, `/`). Only the OS separator is converted, so a `\` inside a POSIX file name is kept |
| `safe_rel` / `safe_join` | refuses `..`, absolute paths, `C:`/`E:foo`, `//server`, NUL; on Windows also `\` and `:`. `allow_dot=False` keeps callers out of `.photolib-trash` and `.photolib-hidden` |
| `check_new_name` | names the user types: no `<>:"/\|?*`, control characters, trailing dot or space, leading dot, or `CON`/`NUL`/`COM1`… Limits are parameters: folders 120 characters, uploads 240 bytes |
| `sanitize_generated` | names the app makes up: cleaned, never refused (`CON` → `CON_`) |
| `is_litter` / `only_litter` / `remove_if_empty` | .DS_Store, Thumbs.db, desktop.ini, `._*`. A *folder* with such a name is never removed |

Where these are used:
- **Paths the app builds:** scan, server, organize, approve, cleanup, xmp and mirror use `to_rel`.
- **Paths a request supplies:** `check_folder`, `reveal_folder` and `_in_inbox` use `safe_rel(allow_dot=False)`.
- **Typed names:** `folder_name` and `proposals._folder_name` use `check_new_name`.
- **Generated names:** `group._safe` (which regroup also uses) and `export._unique_name` use `sanitize_generated`.
- **Junk files:** the hardcoded `.DS_Store` checks in approve, organize and regroup became `remove_if_empty`.
  Windows system folders were added to the skip lists.

Bugs fixed:
- `_plans` compares names case-insensitively. Before, `IMG.jpg` and `img.jpg` moved in one batch were planned for
  the same target.
- `rename_excl` passes `str` paths on Windows, and `EINVAL` (exFAT) takes the fallback.

Choices that differ from the first plan:
- **Uploads clean bad names instead of refusing them.** A phone file `Shot 12:30?.jpg` becomes `Shot 12-30-.jpg`.
- **`config._name` is unchanged.** It checks folders that already exist, and a stricter check could stop an
  existing library from loading.

Tests: [tests/test_paths.py](../tests/test_paths.py).

## Phase 2: Startup and processes (done)

### What was done

| Item | Where |
|---|---|
| Signals: `SIGHUP` only where it exists, `SIGBREAK` on Windows, console-close handler (4.5 s for the snapshot) | `server._install_signals` |
| Restart without `os.execve`: exit codes 75 (lost) / 76 (found), restarted by the launcher loop | `photolib/launch.py`, `server._restart`; `run.command` starts the launcher |
| `/api/state` `pid` is the launcher's, stable across restarts | `server._terminal_pid` |
| One opener for folders, files and the browser | `photolib/opener.py` |
| `_live_pid` no longer uses `os.kill(pid, 0)` on Windows; background downloads detach with Windows flags | `install._pid_alive`, `install._detached` |
| `bin/ffmpeg.exe`; no macOS `ipconfig` elsewhere | `media.tool`, `phone.py` |
| Exclusive port bind on Windows (SO_REUSEADDR there lets a second program take the port) | `photolib/listen.py`, server and phone |
| Spawned scan workers get `PHOTOLIB_DATA` | `server.main` |
| `db.remembered` accepts any absolute path (phase 3 replaces it with `{volume, subpath}`) | `db.py` |
| Tests: server processes can't hang a run (`tests/serverproc.py`), snapshots use `/`, launcher loop tested | `tests/` |

At the end of phase 2, two things waited for later phases: the rsync mirror tests (they run on Windows since
phase 5) and `test_mirror.Targets.test_rejects_library_data_and_their_parents` (passes since phase 3). The pulled-drive
test is still skipped on Windows (see "Windows results").

| `setup.bat` / `run.bat`; setup's Python part shared with `setup.command` | `photolib.launch setup` |
| `runtime/<os>-<arch>`, `vendor/<os>-<arch>`; a flat one that works here is still used, and is never moved aside | `launch.platform_tag`, `launch.vendor_dir`, the four scripts |
| Finding Python on Windows: `py -3.12`/`-3.13`, `python.exe` on PATH but not the Store stub, else uv | `setup.bat` |

Choices that differ from the first plan:
- **`setup.bat` doesn't move a direct clone into `app\`.** cmd reads a batch file while running it, so it can't
  move its own folder. It stops and prints the commands instead.
- **CI also runs the setup and run scripts** on every OS, up to the packages step.


### What CI showed (run 47085154011, 2026-12-03)

- **ubuntu-latest:** all pass.
- **macos-latest:** 1 failure, `test_storage.test_pulled_out_while_running_then_back`. After `restarting (found)`
  the server never came back within 60 s. This is the `os.execve` restart that this phase replaces.
- **windows-latest:** hung at `test_shutdown.RealProcess.test_closing_the_browser_tab_stops_the_server` and was
  cancelled after 17 min. The unit-test step now has `timeout-minutes: 25`. There are no tracebacks, because
  unittest prints them only at the end. Up to the hang, these failed:
  - starts a real server (most likely the `SIGHUP` crash): `test_albums` http, `test_auto` 2–4, `test_dupes`
    http + trash/undo, `test_folder_move` http + preview, `test_general_library` (group/approve, MovePreview ×3),
    `test_hidden` (backups, hide/unhide ×2), `test_memories` http ×2, `test_mirror` background job + moves,
    `test_purge` ×2, `test_rescan` ctrl-c + startup
  - `test_install.Background.test_stale_pidfile_is_replaced`: `os.kill(pid, 0)`
  - `test_mirror.Targets.test_rejects_library_data_and_their_parents`: Windows paths in `validate_path` (phase 3)
  - `test_phone.test_port_in_use`: probably because Windows lets two sockets share a port unless `SO_EXCLUSIVEADDRUSE` is set
  - not reached: everything after `test_shutdown`, up to `test_xmp`

- **Setup bootstrap:** `setup.command` / `setup.bat` still do the layout step and create the Python runtime,
  because there is no Python on a fresh machine. After that, a new `photolib/launch.py` does the rest: packages,
  the ffmpeg check, `photolib.install`, and the run/restart loop.
- **Per-platform folders:** `runtime/<platform>-<arch>` and `vendor/<platform>-<arch>`, falling back to the current
  flat layout.
- **Finding Python on Windows:**
  - try `py -3.12` first;
  - skip the Microsoft Store `python3.exe` stub;
  - uv installs `python.exe` with no `bin/`, and a venv uses `Scripts\python.exe`.
- **Restart without `os.execve`** (`server._restart`). On Windows, execve starts a new process while the old one
  still holds port 8765. Instead, the server exits with a dedicated code, and the launcher loop starts a fresh
  server in the same terminal.
- **Signals:**
  - `SIGHUP` only where it exists; today it crashes server startup on Windows.
  - On Windows, a console close handler (the callback kept in a module-level global so it isn't garbage-collected)
    waits up to 4.5 s on `_stop_done`, so the database snapshot finishes.
- **`install._live_pid`:** `os.kill(pid, 0)` **kills** the process on Windows. Use a check that only looks.
- **Background downloads:** `start_new_session` is ignored on Windows; detach with Windows process flags instead.
- **One opener module** for files, folders and the browser:
  - macOS: `open` / `open -R`
  - Linux: `xdg-open`, only when `DISPLAY` or `WAYLAND_DISPLAY` is set
  - Windows: `os.startfile`, and `explorer /select,` without `check=True` (it exits 1 even when it works)
  - Used by server.py (reveal, reveal_folder, opening the browser) and install.py; `test_reveal` updated.
- **ffmpeg:** look for `ffmpeg.exe` too (`media.py`).
- **Scan workers:** set `PHOTOLIB_DATA` before starting them, so they don't scan the drives again when they import
  `db.py`.
- **phone.py:** skip the `ipconfig getifaddr` fallback on Windows.

## Phase 3: Finding drives (written, waiting for CI)

Done: `photolib/drives.py` (`mounted`, `drive_of`, `where`, `is_drive_list`; tests set `drives.ROOTS`), used by
`db.find_root` / `remember` / `remembered`, `mirror.mounted` / `_volume_of` / `locate` / `validate_path`,
`browse_folders` and the "not found" messages. Tests: `tests/test_drives.py`.

Still open: the pulled-drive storage test is skipped on Windows. It renames the drive folder, which Windows refuses
while the server has the database open; a real unplug isn't a rename, so this needs another way to simulate it.

The plan was:


- **One `drives.mounted()`** used by `db.find_root`, `mirror.locate` / `_volume_of` and `browse_folders`:
  - macOS: `/Volumes`
  - Linux: `/media/$USER`, `/run/media/$USER`, `/mnt`
  - Windows: drive letters, filtered with `GetDriveTypeW` and `SetErrorMode(SEM_FAILCRITICALERRORS)`, so empty
    card readers don't hang or show dialogs. Labels come from `GetVolumeInformationW`.
- **Matching drives:** by volume label, with a fallback that searches mounted drives for the marker file.
- **Stored locations:** `library-location.json` and backup targets store `{volume, subpath}`, not a fixed path.
- **`mirror.validate_path`:** accept Windows absolute paths, refuse `E:foo`, and fix the "starting with /" message.

## Phase 4: Windows file safety

- **Locked files:** short retry on rename, unlink and replace, only on `PermissionError` (WinError 5 / 32), never on
  `FileExistsError`.
- **Long paths:** the `\\?\` prefix only in low-level file I/O, and only for paths of 240+ characters. It must
  never reach explorer, `os.startfile` or ffmpeg.
- **Open files:** close every `Image.open` explicitly, e.g. `media.py` `_render`, and `categories.py`.
- **Hidden folder:** set the Windows hidden attribute on it.
- **exFAT timestamps:** first measure modification times on a real exFAT drive under macOS, Linux and Windows.
  Then allow a 2 s difference in `scan.py` (the size + mtime check) and `mirror.status` (the edits count). Handle
  whole-hour shifts (DST or timezone) only if the measurement shows them. Without this, moving the drive to
  another OS may re-hash the whole library.

  **Measured (exFAT, `tools/mtime_probe.py`; macOS writes, macOS and Ubuntu 22.04 read identically):** times are kept in 10 ms steps, truncated; odd seconds and DST/winter dates come back unchanged, also after a remount. Windows 11 reads the same values, so no hour handling was added; the 2 s slack stays.

## Phase 5: Backup sync in Python, replacing rsync

- **Copy:** an `os.scandir` diff that skips symlinks, writes to a `.part` file then `os.replace`, and allows a 2 s
  time difference.
- **Delete:** the list of files to delete compares names case-insensitively on case-insensitive targets.
- **Same behaviour as today:** dry run, progress and cancel. The existing `test_mirror` cases must pass unchanged on
  all three OSes.

## Phase 6: UI and docs

- **UI:** `/api/storage` reports the OS. The page then switches:
  - Finder / Explorer labels
  - ⌘ / Ctrl shortcuts, plus the Delete key for Move to Trash (`organize.js`)
  - the path placeholder in `vaults.js`
- **Connect Phone:** a Windows Firewall note. The first listen on port 8766 triggers a firewall prompt, and a
  network marked "Public" blocks phones.
- **README:** sections for Windows and Ubuntu, and exFAT for a drive shared between computers.

## Windows results (2026-12-03, Windows 11 VM, test drive `mdialibTest` on exFAT)

Verified:
- `setup.bat` on a PC with nothing installed: uv downloads Python to `%TEMP%` (NTFS), then robocopy copies it to
  `runtime\windows-x64`. Installing straight onto exFAT failed, most likely because uv makes junctions there.
- `run.bat` starts the server from the drive; `/api/storage`, `/api/memories` and `/api/state` answer, and the drive
  name comes from the volume label (`F:\` has no folder name).
- onnxruntime 1.32 loads once the **VC++ Redistributable** is installed. Without it the import fails with
  `DLL load failed while importing onnxruntime_pybind11_state`; setup then explains the cause, and the AI features
  turn off with one message instead of failing on every request.
- Connect Phone from a real phone: token, session cookie and the firewall prompt all work.
- CI: unit tests and the setup/run scripts pass on windows-latest.

Real library (2026-12-04, Windows 11 VM, library on the VM's own NTFS disk at `C:\Users\niraj\photolib`,
on purpose: this tests Windows itself, not the shared exFAT drive): 1,449 files (9.8 GB) uploaded from Edge with
0 errors. The library then held 1,533 items, all with thumbnails; all but 24 were organised out of `Inbox`; the
search index covered all 1,533; face indexing found 1,141 faces in 596 photos before the server was quit.
Found and fixed: empty-library and "no faces" messages told Windows users to run `./run.command`; they now name
`run.bat` there, and the empty library points to Upload and Rescan.

Also fixed (all OSes): **Switch library** was refused on a running app. The server put the library it found into
`PHOTOLIB_DATA` for its workers, which the picker reads as "fixed by the user". The server now uses
`PHOTOLIB_FOUND_ROOT`, and a restart drops it. `setup.bat` now takes `--data PATH --remember` like setup.command.

Checked by hand in the browser on the Windows 11 VM (2026-12-04), all working: the first-start page (choosing
the library), backup to a second drive, the photo grid, AI search, People, Memories, video playback, Show in File
Explorer, Rescan, uploads from the phone, and move/trash/undo.

Not yet verified on Windows: move/trash/undo while a file is locked by another program, and the automatic Wi-Fi
address on a real PC (the VM's address was set by hand, see below).

Notes for testing:
- **Moving the drive from Ubuntu:** run `sync` and unmount first. A drive pulled right after `git pull` once left
  `launch.py` empty, and setup then exited silently.
- **Phone test from the VM:** the VM is on libvirt NAT (`192.168.122.x`), which a phone can't reach. Forward the
  port on the host (`socat TCP-LISTEN:8766,fork,reuseaddr TCP:<vm-ip>:8766`) and start the app with
  `PHOTOLIB_PHONE_IP=<host LAN IP>`. The variable is required: the phone server only accepts the Host it
  advertised.

Still open:
- `test_storage.test_pulled_out_while_running_then_back` is skipped on Windows: renaming the drive folder fails
  (`WinError 5`) while the database is open, so the unplug needs another way to be simulated.
- Setup could check for the VC++ runtime (`msvcp140.dll`) before installing packages, not only after the import fails.

## Offline setup from runtime zips (2026-12-04, Windows 11 VM, branch `runtime-zips`)
Release `runtime-5ca335660b74` (CI): windows-x64 75 MB, macos-arm64 89 MB, linux-x64 138 MB.
A folder with only `app\`, `bundle.zip` and `runtime-zips\photolib-runtime-windows-x64-5ca335660b74.zip`; `setup.bat`
run with HTTP(S)_PROXY pointing at a dead port (no internet), no Python on PATH:
- Python 3.12.16 unpacked from the zip; packages kept (the zip's stamp matched); models + GeoNames from the bundle,
  nothing fetched. Exit 0.
- onnxruntime 1.32.0 ran `det_10g.onnx`. Every VC++ DLL loaded came from `runtime\windows-x64\` (MSVCP140,
  MSVCP140_1, VCRUNTIME140, VCRUNTIME140_1) or numpy's own copy; none from System32, so a Windows without the
  VC++ Redistributable works.

## How to check

- **Locally:**
  ```
  ./run.command unittest discover -s app/tests -v
  ```
- **CI:** with `gh` logged in, list the runs:
  ```
  gh run list --branch windows-port
  ```
  To read one job's log, use the API (the plain log command only works once the whole run has finished):
  ```
  gh api --allow-escape-sequences repos/nirajkoirala1997/mediaLib/actions/jobs/<job-id>/logs
  ```
