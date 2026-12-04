# photolib

**A private photo library that runs on your own computer.** Timeline, search, people and memories like Google
Photos, but nothing is uploaded anywhere. Works on **macOS, Windows and Linux**, and one drive can move between them.

![Connect your phone over local Wi-Fi](docs/media/connect-phone.png)

**Open it on your phone in one scan.** Press *Connect Phone*, scan the QR code, and your library opens on the phone
over your home Wi-Fi: browse, rate, upload and download (HEIC as JPEG too). No app, no account, no cloud.
Guest codes can't move or delete anything.

*Every picture shown here is a drawn dummy image: no real photos or people.*

## What it does

![Timeline, stories and themes](docs/media/01-timeline-stories.gif)

- **Timeline, folders and stories**: one tile per photo, a year scrubber, Live Photos and video.
- **Search in plain words** ("sunset at the beach"), by person, place and date. All AI runs on your computer.
- **Search the words in photos**: receipts, ID cards, wedding cards, signs and screenshots, in English and
  Nepali/Hindi. Copy the text from the photo's Info.
- **People**: name a face once, find every photo of them.
- **Organise the mess**: camera-roll dumps are grouped into dated trips and events. You review the proposed
  folders first; your own folders are never touched.
- **Safe by design**: delete goes to a Trash you can restore from, and every move can be undone.
- **Backups**: sync to external drives or folders you choose, with a preview before it runs.
- **Upload** from the browser, a phone or Google Takeout zips.

![Similar shots to the Trash, restore, then approve a trip](docs/media/03-organise-trash.gif)

![People, memories, favourites and albums](docs/media/02-people-memories.gif)

## Quick start

Needs nothing installed beforehand: setup fetches Python 3.12 if missing. `ffmpeg` is optional (video thumbnails).

**macOS / Linux**
```
mkdir -p ~/PhotoDrive && cd ~/PhotoDrive          # or the root of an external drive
git clone https://github.com/nirajkoirala1997/mediaLib.git photolib/app
photolib/app/setup.command
photolib/app/run.command                          # opens http://127.0.0.1:8765
```

**Windows** (Command Prompt, or double-click the `.bat` files)
```
cd /d E:\
git clone https://github.com/nirajkoirala1997/mediaLib.git photolib\app
photolib\app\setup.bat
photolib\app\run.bat
```

The first time the app starts it asks where your library goes: **Create library next to the app** makes a `Photos/`
folder next to `photolib/`, or choose a drive or folder (an existing library opens as it is). Then upload in the app,
or put an existing collection in `Photos/` and press Rescan.
Format the drive as **exFAT** to use the same library on Mac, Windows and Linux.

Optional downloads (AI search ~400 MB, faces ~290 MB, text in photos 21 MB, place names 12 MB) make search, People,
text search and place names work.
The face models are for **non-commercial use only**. Details, options and Windows notes: [docs/setup.md](docs/setup.md).

## Privacy
- Runs on `127.0.0.1` only. The phone connection starts only when you press Connect Phone and stops on Disconnect,
  after 30 idle minutes, or when you quit.
- Nothing leaves your computer except the optional one-time downloads.
- Originals are never edited or re-encoded.

## Development
```
./run.command unittest discover -s app/tests -v
```
Run from the `photolib/` folder (the one holding `app/`). Tests use temporary folders and never touch a real library.

## Licence
MIT, see [LICENSE](LICENSE). UI CSS and server skeleton adapted from
[kairothq/claude-photo-sorter](https://github.com/kairothq/claude-photo-sorter) (MIT). Place names: GeoNames
(CC BY 4.0). Downloaded models keep their own licences ([docs/setup.md](docs/setup.md#what-setup-downloads)).
