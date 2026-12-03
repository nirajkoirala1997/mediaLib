# photolib

**A private, local photo library for a folder of photos and videos.** A fast, Google-Photos-style app (timeline,
folders, search, people, memories, a phone view) that also *organises* unsorted dumps into dated event folders,
moves things safely, and backs everything up to drives you choose. It runs on your own computer, on a drive you
pick; nothing is ever uploaded anywhere.

![Timeline, stories and themes](docs/media/01-timeline-stories.gif)

*Every picture in these clips is a drawn dummy image: no real photos or people.*

## Highlights

### Organise a mess of folders, with a review first
Dumps (a camera roll copy, an old phone backup) are grouped into events by **time and place**, with no AI and no
cloud: trips get one folder (`2023-10 Manali trip/2023-10-14 Manali`), ordinary days their own or a month folder,
screenshots and forwards go to category folders. You see the proposed tree from previews first, rename, merge, split
or leave things out, then approve per event, month or year. Folders you made yourself are never touched.

![Similar shots to the Trash, restore, then approve a trip](docs/media/03-organise-trash.gif)

### Deleting is never permanent by accident
Delete moves files into a Trash folder inside the library, journaled like every other move: restore a whole batch or
one photo. Exact duplicates (the same bytes in two places) are found and offered for the Trash with the copy to keep
chosen for you. Only **Empty Trash** removes files for good, and only after the backup has seen them.


### Vaults & Mirrors: backups to drives you choose
Add a folder or an external drive as a backup target. A sync replays your moves and renames on the target first
(so reorganising doesn't re-copy everything), then copies what changed (a built-in sync, no rsync needed), the database snapshots
included. Preview a sync before it runs; see progress live; cancel at any time.


### And the rest
- **Timeline and folders**: one tile per photo however many copies exist, a year scrubber, Live Photos, video.
- **Search** in plain words (on-device CLIP: "sunset at the beach"), by person, place and date.
- **People**: on-device face recognition; name a face once, find every photo.

  ![People, memories, favourites and albums](docs/media/02-people-memories.gif)

- **Memories and stories**: on this day, trips and people from past years.
- **Connect Phone**: a QR code opens the library on a phone on the same Wi-Fi: browse, rate, upload,
  download (HEIC as JPEG too). Guest codes can't move or delete anything; a one-time Admin code can.

  ![Connect your phone over local Wi-Fi](docs/media/connect-phone.png)

- **Upload** from the browser or a phone into an Inbox, organised automatically if you like.
- **Google Takeout**: drop the Takeout `.zip` files (all parts at once) on Upload. They are opened in the browser,
  nothing is unpacked to disk first; each photo and video goes up on its own, and the date and place from Takeout's
  `.json` files are used where a photo's own EXIF has none. Copies in album folders are skipped as duplicates.
- **Undo everywhere**: every move, approval, cleanup and trash is journaled and reversible.
- **Quit** shows each shutdown step live; closing the last Photos tab stops the server too.

## Quick start
macOS, Windows 10/11 or Linux (Ubuntu 22.04+). Python 3.12+ is set up for you if missing; `ffmpeg` is optional (video thumbnails).
```
mkdir -p ~/PhotoDrive && cd ~/PhotoDrive          # or the root of an external drive
git clone https://github.com/nirajkoirala1997/mediaLib.git photolib/app
photolib/app/setup.command                        # or double-click it in Finder
photolib/app/run.command                          # opens http://127.0.0.1:8765
```
No photos needed first: setup makes `Photos/` and `Photos/Inbox/` next to `photolib/`, and you upload in the app.
To bring an existing collection, put it in `Photos/` and say which folders are unsorted dumps in `setup.json`
(below). On a machine without a desktop: `photolib/app/run.command photolib.server --no-browser`.

**Windows:** the same steps in Command Prompt, with `setup.bat` and `run.bat` (or double-click them):
```
cd /d E:\                                         & rem or any folder
git clone https://github.com/nirajkoirala1997/mediaLib.git photolib\app
photolib\app\setup.bat
photolib\app\run.bat
```
A fresh Windows may lack the Microsoft Visual C++ Redistributable, which onnxruntime (AI search, faces) needs:
setup stops with "DLL load failed" if so. Install [vc_redist.x64.exe](https://aka.ms/vs/17/release/vc_redist.x64.exe)
(or `winget install Microsoft.VCRedist.2015+.x64`) and run setup again.
The first time a phone connects, Windows Firewall asks about Python: allow it, on a *Private* network (a network
marked Public blocks phones).

**Ubuntu:** `setup.command` and `run.command` work from a terminal. Drives mounted under `/media/<you>/` and
`/media/` are found by name.

### One drive for Mac, Windows and Linux
Format the library drive as **exFAT**: all three read and write it. Each OS gets its own `runtime/<os>-<arch>`
and `vendor/<os>-<arch>`, so setup once on each computer and the same drive then runs on any of them. The
database stores paths relative to the drive, so the drive letter or mount point doesn't matter. Backups need
no extra tools (no rsync) and allow the 2 s timestamp steps of exFAT/FAT.

## What setup downloads (once, optional)
Pinned versions, checked by sha256, resumable, into `photolib/models/` and `photolib/geo/`. Without them the app
still works, just without smart search, People or place names.

| What | Size | For | Licence |
|---|---|---|---|
| CLIP MobileCLIP-S2 (or ViT-B/32) | 400 MB | search in plain words, stories | Apple sample code licence (ViT-B/32: MIT) |
| InsightFace `buffalo_l` | 290 MB | People | **non-commercial research use only** |
| GeoNames cities1000 | 12 MB | place names on folders | CC BY 4.0 |

These are not part of this repository and keep their own licences. Skip any of them with `setup.json`
(`"clip": "none"`, `"faces": false`, `"geo": false`).

## Safety and privacy
- The app listens on `127.0.0.1` only. The phone listener starts only when you press Connect Phone, needs a fresh
  random code from the QR, and stops on Disconnect, after 30 idle minutes, or when the app quits.
- Nothing leaves the computer except the one-time downloads above.
- Originals are never re-encoded or edited: rotation, ratings and names live in the database (and, if you choose,
  in XMP sidecars other apps read). Moves never overwrite a file.
- The database is snapshotted on every quit (7 daily and 4 weekly copies kept).

## Setup reference
`setup.command` asks nothing and works step by step; run it again any time, every step skips what is already done.
It makes a Python 3.12+ in `photolib/runtime/` (from PATH, or a standalone one via [uv](https://docs.astral.sh/uv/);
never the system Python, never sudo), installs the packages from `requirements.txt` into `photolib/vendor/`, checks
for `ffmpeg`, writes `photolib/config.json`, and does the downloads.

### setup.json
```
photolib/app/setup.command --init        # writes photolib/setup.json from app/setup.example.json, then stops
$EDITOR photolib/setup.json
photolib/app/setup.command               # uses it, no questions
```
| Key | Default | Meaning |
|---|---|---|
| `lib_dir`, `sources`, `handmade`, `inbox_dir`, `auto_organise` | `"Photos"`, `[]`, `[]`, `"Inbox"`, `true` | copied into config.json (table below); folders not named count as yours |
| `clip` | `"mobileclip-s2"` | search model: `mobileclip-s2`, `clip-vit-b32`, `both`, `none` |
| `faces`, `geo` | `true`, `true` | download the face models / GeoNames |
| `bundle` | `null` | a zip made by `--pack-bundle` (path relative to `photolib/`); `photolib/bundle.zip` is used without it |
| `background_downloads` | `false` | download in the background (as `--background`) |
| `scan` | `false` | scan and organise the library during setup |

Without setup.json: the defaults above (upload-first). Flags beat setup.json: `--config FILE`, `--lib NAME`,
`--sources "Camera roll,Old phone"`, `--handmade Travel`, `--all-dumps`, `--no-auto`, `--clip …`, `--no-faces`,
`--no-geo`, `--scan`, `--no-organise`, `--bundle ZIP`, `--background`, `--jobs N`. `--interactive` asks the old
questions instead (folders, auto-organise, downloads, scan).

### Downloads in the background
`setup.command --background` (or `"background_downloads": true`) starts the downloads in a detached process and
finishes at once, so the app can start straight away; search, People and place names appear when the files are
there. Progress: `photolib/setup-downloads.log` (pid in `photolib/setup-downloads.pid`). Stopped or offline? Run
setup again: finished files are kept, the rest resume; a second downloader is never started while one runs.
Downloads only, in the foreground: `./run.command photolib.install --download-only`.

### Models from a drive instead of the internet
```
./run.command photolib.install --pack-bundle /Volumes/SSD/photolib-bundle.zip   # models/ + geo/ as one zip
photolib/app/setup.command --bundle /Volumes/SSD/photolib-bundle.zip            # on the new computer
```
The zip is extracted safely (only `models/` and `geo/`; a path leaving them or a link stops it before anything is
written). Every file is checked against the pinned sha256 (GeoNames: against the bundle's own `bundle.json` and a
zip check). Files that pass are never downloaded; one that fails is deleted and downloaded instead.

### What "organised automatically" means (`photolib.auto`)
Dumps are grouped into events by time and place (no AI, no cloud), every event is approved, and the files move into
`<library>/organised/YYYY/`: a trip gets one folder (`2024-03-01 Manali trip`), a day with 15+ photos keeps its own
(`2024-05-24 Goa`), the rest share a month folder (`2024-05 May`). Screenshots, forwards and documents go to
category folders, files without a date to `Undated`. An exact copy of something already kept goes to the Trash.
Your own folders are never touched. Every step is journaled and can be undone (`approve.undo`, `regroup.undo`,
Trash → Restore); nothing is ever deleted except by emptying the Trash.

With `auto_organise: true`, the same happens to new photos: uploads from the browser or a phone (Connect Phone), and
files copied into `<library>/Inbox/` (picked up when the app starts or on Rescan). With `false`, they wait in the
Organised tab for review. Re-run by hand: `./run.command photolib.auto [--dry-run]`.

### Layout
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

### Code on the computer, library on an external drive
The app can also run from a folder on the computer (`~/photolib.nosync/app`, with its own `runtime/` and `vendor/`)
while the library stays on the drive. It then survives the drive going away:
- **Started without the drive:** Photos opens a *Storage not found* page naming the drive it last used
  (remembered in `library-location.json` next to `app/`) and opens the library by itself when it is plugged in.
- **Drive pulled out while open:** within a few seconds background work stops (scans, imports, backups, the
  phone), every open tab switches to *Storage disconnected*, and nothing is written anywhere. Plug it back in
  (even if it mounts under another name, like `Storage-1 1`) and the tabs return to the view they were on.
- Each switch restarts the server in place (same process, terminal and port), so nothing from the old mount is
  reused. A move that was cut off is in the journal and can be undone. Quit works from the waiting page too.

### Python
`./run.command` uses the Python in `runtime/` + the packages in `vendor/` next to `app/` (both made by
`setup.command`), so nothing is installed on the computer. Without a
`runtime/` it falls back to `python3` from PATH (3.12+).

### config.json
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

### By hand (what setup runs)
```
./run.command photolib.scan all      # index the library: metadata, thumbnails, Live Photo pairs
./run.command photolib.auto          # organise the dumps, index search and faces
./run.command                        # the app on http://127.0.0.1:8765
./run.command unittest discover -s app/tests -v
```

## Working on the code
- Run with `./run.command <module>` from the folder holding `app/` (or `app/run.command`). Tests build their own
  sandboxes in temp folders and never touch a real library:
  `./run.command unittest discover -s app/tests -v`
- Run only one copy of the app at a time against one library: they share `library.db`.
- On a Mac, keep a working copy out of iCloud-synced folders (e.g. name it `*.nosync`): iCloud damages git repos.

## Credits and licence
MIT, see [LICENSE](LICENSE). The UI CSS in `web/` and the server skeleton are adapted from
[kairothq/claude-photo-sorter](https://github.com/kairothq/claude-photo-sorter) (MIT), see
`third_party/claude-photo-sorter.LICENSE`. Place names: GeoNames (CC BY 4.0). The downloaded models keep their own
licences (table above).
