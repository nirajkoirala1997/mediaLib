# Setup reference
`setup.command` asks nothing and works step by step; run it again any time, every step skips what is already done.
It makes a Python 3.12+ in `photolib/runtime/` (from a runtime zip, from PATH, or a standalone one via
[uv](https://docs.astral.sh/uv/); never the system Python, never sudo), installs the packages from `requirements.txt` into `photolib/vendor/`, checks
for `ffmpeg`, and does the downloads. It makes the library (`photolib/config.json` and `Photos/`) only when told how:
`--data PATH`, `--lib`, a `setup.json`, `--scan`, `--interactive`, or a `Photos/` folder already there. Otherwise the
app's first start asks: a new library next to the app, or a drive or folder. The downloads stay next to `app/` and
work for any library you open (each model is looked for in the library's `models/` first, then next to the app).

## What setup downloads
Pinned versions, checked by sha256, resumable, into `photolib/models/` and `photolib/geo/`. Without them the app
still works, just without smart search, People, text search or place names.

| What | Size | For | Licence |
|---|---|---|---|
| CLIP MobileCLIP-S2 (or ViT-B/32) | 400 MB | search in plain words, stories | Apple sample code licence (ViT-B/32: MIT) |
| InsightFace `buffalo_l` | 290 MB | People | **non-commercial research use only** |
| PaddleOCR PP-OCRv5 mobile (detector, English, Devanagari) | 21 MB | search the words in photos (receipts, cards, signs, screenshots) | Apache 2.0 |
| GeoNames cities1000 | 12 MB | place names on folders | CC BY 4.0 |

These are not part of this repository and keep their own licences. Skip any of them with `setup.json`
(`"clip": "none"`, `"faces": false`, `"ocr": false`, `"geo": false`).

## setup.json
```
photolib/app/setup.command --init        # writes photolib/setup.json from app/setup.example.json, then stops
$EDITOR photolib/setup.json
photolib/app/setup.command               # uses it, no questions
```
| Key | Default | Meaning |
|---|---|---|
| `lib_dir`, `sources`, `handmade`, `inbox_dir`, `auto_organise` | `"Photos"`, `[]`, `[]`, `"Inbox"`, `true` | copied into config.json (table below); folders not named count as yours |
| `clip` | `"mobileclip-s2"` | search model: `mobileclip-s2`, `clip-vit-b32`, `both`, `none` |
| `faces`, `ocr`, `geo` | `true`, `true`, `true` | download the face models / the text-reading models / GeoNames |
| `bundle` | `null` | a zip made by `--pack-bundle` (path relative to `photolib/`); `photolib/bundle.zip` is used without it |
| `background_downloads` | `false` | download in the background (as `--background`) |
| `scan` | `false` | scan and organise the library during setup |

Without setup.json: the defaults above (upload-first). Flags beat setup.json: `--config FILE`, `--lib NAME`,
`--sources "Camera roll,Old phone"`, `--handmade Travel`, `--all-dumps`, `--no-auto`, `--clip …`, `--no-faces`, `--no-ocr`,
`--no-geo`, `--scan`, `--no-organise`, `--bundle ZIP`, `--background`, `--jobs N`. `--interactive` asks the old
questions instead (folders, auto-organise, downloads, scan).

## Downloads in the background
`setup.command --background` (or `"background_downloads": true`) starts the downloads in a detached process and
finishes at once, so the app can start straight away; search, People and place names appear when the files are
there. Progress: `photolib/setup-downloads.log` (pid in `photolib/setup-downloads.pid`). Stopped or offline? Run
setup again: finished files are kept, the rest resume; a second downloader is never started while one runs.
Downloads only, in the foreground: `./run.command photolib.install --download-only`.

## Models from a drive instead of the internet
```
./run.command photolib.install --pack-bundle /Volumes/SSD/photolib-bundle.zip   # models/ + geo/ as one zip
photolib/app/setup.command --bundle /Volumes/SSD/photolib-bundle.zip            # on the new computer
```
The zip is extracted safely (only `models/` and `geo/`; a path leaving them or a link stops it before anything is
written). Every file is checked against the pinned sha256 (GeoNames: against the bundle's own `bundle.json` and a
zip check). Files that pass are never downloaded; one that fails is deleted and downloaded instead.

## Fully offline: runtime zips
A runtime zip holds Python 3.12 and the packages of `requirements.txt` for one platform (on Windows also the
Visual C++ DLLs, so no Redistributable is needed). With it and the models bundle on the drive, setup needs no
internet at all:
```
photolib/
  app/
  bundle.zip                                         models/ + geo/ (--pack-bundle, above)
  runtime-zips/photolib-runtime-windows-x64-<rid>.zip
  runtime-zips/photolib-runtime-macos-arm64-<rid>.zip
  runtime-zips/photolib-runtime-linux-x64-<rid>.zip
```
`<rid>` is the start of the sha256 of `requirements.txt` (`./run.command photolib.runtimezip rid`): a zip made for
other requirements is never used. Setup unpacks the one for this computer into `runtime/<os>-<arch>` and
`vendor/<os>-<arch>`; without one in `runtime-zips/` it downloads it from the GitHub release `runtime-<rid>` (and
keeps it there for the next computer), and only then falls back to an installed Python or uv, and pip.
CI makes the zips (`.github/workflows/runtime.yml`) whenever `requirements.txt` changes.
Supported: `windows-x64`, `macos-arm64` (Apple silicon), `linux-x64` (Ubuntu 22.04+). Others use the old way.

## What "organised automatically" means (`photolib.auto`)
Dumps are grouped into events by time and place (no AI, no cloud), every event is approved, and the files move into
`<library>/organised/YYYY/`: a trip gets one folder (`2024-03-01 Manali trip`), a day with 15+ photos keeps its own
(`2024-05-24 Goa`), the rest share a month folder (`2024-05 May`). Screenshots, forwards and documents go to
category folders, files without a date to `Undated`. An exact copy of something already kept goes to the Trash.
Your own folders are never touched. Every step is journaled and can be undone (`approve.undo`, `regroup.undo`,
Trash → Restore); nothing is ever deleted except by emptying the Trash.

With `auto_organise: true`, the same happens to new photos: uploads from the browser or a phone (Connect Phone), and
files copied into `<library>/Inbox/` (picked up when the app starts or on Rescan). With `false`, they wait in the
Organised tab for review. Re-run by hand: `./run.command photolib.auto [--dry-run]`.

## Layout
photolib expects a **volume** (an external drive, or any folder) holding your library folder and a data folder:

```
<volume>/
  Photos/              your photos (the name is `lib_dir` in config.json)
  photolib/            data folder: library.db, cache/, vectors/, models/, geo/, config.json
    app/               this repository
    runtime/, vendor/  Python and its packages (made by setup.command)
    setup.json         optional: how setup.command sets things up (`--init`)
```

The app finds its data next to the code (`<volume>/photolib/app` → `<volume>/photolib`), or, on a Mac, under
`/Volumes/*/photolib/library.db`. `PHOTOLIB_DATA=<path to the data folder>` overrides the search.

## Code on the computer, library on an external drive
The app can also run from a folder on the computer (`~/photolib.nosync/app`, with its own `runtime/` and `vendor/`)
while the library stays on the drive. It then survives the drive going away:
- **Started without the drive:** Photos opens a *Storage not found* page naming the drive it last used
  (remembered in `library-location.json` next to `app/`) and opens the library by itself when it is plugged in.
- **Drive pulled out while open:** within a few seconds background work stops (scans, imports, backups, the
  phone), every open tab switches to *Storage disconnected*, and nothing is written anywhere. Plug it back in
  (even if it mounts under another name, like `Storage-1 1`) and the tabs return to the view they were on.
- Each switch restarts the server in place (same process, terminal and port), so nothing from the old mount is
  reused. A move that was cut off is in the journal and can be undone. Quit works from the waiting page too.

**Choosing the library:** the **Library** button in the sidebar opens the picker on a running app too: pick
another drive or folder, or make a new library there. The choice is kept in `library-location.json` and wins over
a library next to `app/`; choosing that one again deletes the file. When the chosen library isn't plugged in,
the app waits for it (with the picker) instead of opening another one. From the command line:
`./setup.command --data <folder> --remember` or `setup.bat --data <folder> --remember`.
`PHOTOLIB_DATA` fixes the folder for one run, and the picker can't change it then.

**Opening a mirror as the library** (e.g. the original drive is lost): pick the mirror in the picker; it is marked
*mirror backup*. After you confirm, its newest database snapshot becomes `library.db` and its `config.json` (copied
by every sync, with its backup targets cleared) becomes the settings, in `<mirror>/photolib/`. The marker is renamed
to `.photolib-target.promoted.json`, so it is no longer a backup and the old library can't sync over it. A mirror
synced before any snapshot existed opens with an empty database, and the start-up rescan reads every photo again
(albums and names aren't in it). Vaults can't be opened this way: they keep every version, so they aren't an exact
copy. Startup never opens a backup by itself.

## Python
`./run.command` uses the Python in `runtime/` + the packages in `vendor/` next to `app/` (both made by
`setup.command`), so nothing is installed on the computer. Without a
`runtime/` it falls back to `python3` from PATH (3.12+).

## config.json
Written by `setup.command`; by hand, copy `config.example.json` to `<volume>/photolib/config.json`. Never in git.

| Key | Default | Meaning |
|---|---|---|
| `lib_dir` | `"Photos"` | the library folder, next to the data folder |
| `sources` | `[]` | unsorted dumps inside `lib_dir`: the only folders photolib organises into `organised/` |
| `handmade` | `[]` | your own folders: never reorganised; deleting from them asks first |
| `inbox_dir` | `"Inbox"` | where uploads and phone imports land (treated like a source) |
| `auto_organise` | `false` | `true`: dumps and new Inbox files are organised without review (`photolib.auto`) |

With no config.json, nothing counts as a dump, so no file is ever proposed for a move. Every move is journaled
(`move_log`) and can be undone, and deleting only moves files into `<lib_dir>/.photolib-trash/`.

## By hand (what setup runs)
```
./run.command photolib.scan all      # index the library: metadata, thumbnails, Live Photo pairs
./run.command photolib.auto          # organise the dumps, index search and faces
./run.command                        # the app on http://127.0.0.1:8765
./run.command unittest discover -s app/tests -v
```

## Windows notes
A fresh Windows may lack the Microsoft Visual C++ Redistributable, which onnxruntime (AI search, faces) needs. The
runtime zip brings its DLLs; without the zip, setup stops with "DLL load failed" if so. Install [vc_redist.x64.exe](https://aka.ms/vs/17/release/vc_redist.x64.exe)
(or `winget install Microsoft.VCRedist.2015+.x64`) and run setup again.
The first time a phone connects, Windows Firewall asks about Python: allow it, on a *Private* network (a network
marked Public blocks phones).

## Ubuntu notes
`setup.command` and `run.command` work from a terminal. Drives mounted under `/media/<you>/` and `/media/` are
found by name. On a machine without a desktop: `photolib/app/run.command photolib.server --no-browser`.

## One drive for Mac, Windows and Linux
Format the library drive as **exFAT**: all three read and write it. Each OS gets its own `runtime/<os>-<arch>`
and `vendor/<os>-<arch>`, so setup once on each computer and the same drive then runs on any of them. The
database stores paths relative to the drive, so the drive letter or mount point doesn't matter. Backups need
no extra tools (no rsync) and allow the 2 s timestamp steps of exFAT/FAT.

## Google Takeout
Drop the Takeout `.zip` files (all parts at once) on Upload. They are opened in the browser, nothing is unpacked
to disk first; each photo and video goes up on its own, and the date and place from Takeout's `.json` files are
used where a photo's own EXIF has none. Copies in album folders are skipped as duplicates.
