# OCR: search the words in photos (plan)

Status: **steps 0–6 done on branch `ocr`**. Next: step 7, CI on all three OSes and manual checks in the browser. Decided 2026-12-04: OCR is the only new model worth adding now. Captions
(Florence-2), speech in videos (Whisper) and an aesthetic scorer were looked at and left out for now (see
"Not in this plan").

## Goal

Typing words that appear *in* a photo finds it: a receipt ("Bhatbhateni"), a passport or ID scan, a Wi-Fi password
screenshot, a shop sign, a wedding card. CLIP can't do this: it knows what a photo looks like, not what it says.

## Rules this work keeps

- **requirements.txt doesn't change.** Only pillow, numpy and onnxruntime. Any new package means new runtime zips
  for every platform (see setup.md, "Fully offline: runtime zips"). So no `rapidocr-onnxruntime`, which pulls in
  opencv, pyclipper, shapely and pyyaml. Pre- and post-processing is written in numpy, as in `faces.py`.
- **Optional, like the other models.** No models: the app works as before. Setup key `"ocr"`, flag `--no-ocr`.
- **Local only.** Nothing leaves the computer.
- **Resumable background indexing**, a third stage after `search_index` and `face_index`, with the same
  `step` / `stop` hooks and CPU limits.
- Works the same on macOS, Windows and Ubuntu, and from `bundle.zip` with no internet.

## Models

PaddleOCR PP-OCRv5 mobile, the ONNX exports PaddlePaddle publishes itself on Hugging Face (Apache 2.0). All three
come from the same release, so nothing has to be converted. Each repo has `inference.onnx` and `inference.yml`.
The character list is inside the yml (`PostProcess.character_dict`), with a blank first and a space last.

| Repo (pinned revision) | Job | `inference.onnx` sha256, bytes | `inference.yml` sha256, bytes |
|---|---|---|---|
| `PaddlePaddle/PP-OCRv5_mobile_det_onnx` @ `e6f4fa85f00e168c862bc462aebca69eef9b3d3d` | finds text, any script | `a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d`, 4826518 | `98069072e1b6b37d727fd9d9f11725faa46d6ea0de012f2ed26caea011c37699`, 903 |
| `PaddlePaddle/en_PP-OCRv5_mobile_rec_onnx` @ `3fafbc3b5dcf93dd72add9f48368be8a3a2cd33b` | reads English | `b5f833dfc5d0eb71da397b4efa06ebeee9b431b690a47d6af40d77d8eabc557f`, 7848423 | `27e91d0582f40168aa218303c76e184bc78fa7a5d105aad0cfbad8458b441067`, 3964 |
| `PaddlePaddle/devanagari_PP-OCRv5_mobile_rec_onnx` @ `251aec19e36739540d35e2cc943f6aa7503b98e5` | reads Nepali / Hindi (also digits and Latin) | `cb789212ce96c69d3e74728ae4309d179281d68cb3945d0616b67cafab41c986`, 7912311 | `9bd172dd26440c8ce94d1cde5d5baea6aefdc7cf3c5c8492e0beedef656d4e54`, 5027 |

Total 20.6 MB. The text-angle classifier (`cls`) is left out: previews are already upright.

## Step 0 results (2026-12-04, Apple M1, onnxruntime 1.32.0 from the app's own vendor/)

Prototype: `photolib.nosync/ocr-prototype/proto.py` (pillow + numpy + onnxruntime only). 56 real images from
Downloads/Desktop (WhatsApp photos, screenshots, forms, ID cards, HEIC photos) plus one generated test image.

- **Works with no new packages.** The detector post-processing (row runs + union-find for connected regions, box
  "unclip") and the CTC decoding are about 80 lines of numpy. Reading the yml's character list needs no yaml
  package: a plain line parser works, and its length matches the model's output size exactly.
- **Speed, per photo, 4 threads:** detector 0.11 s on every photo; English reader median 0.07 s, mean 0.26 s
  (text-heavy forms up to 2 s); the Devanagari reader on the same boxes costs about the same again. Photos without
  text cost only the detector. Estimate: 10,000 photos in well under 2 hours on an M1, less for ordinary family
  photos than for this document-heavy set.
- **Windows 11 VM (i5-12500, 1 core given to the VM), same 56 images, same onnxruntime 1.32.0:** the text read is
  **identical to the Mac's on all 56**. Detector 0.47 s per photo; English reader median 0.14 s, mean 0.66 s;
  Devanagari about the same again where it runs. With one core that is roughly 0.6–1.2 s per photo, so 10,000
  photos in about 2–3.5 hours in the background. More cores bring it near the Mac's numbers.
- **Quality:**
  - Printed text (generated image, screenshots, printed forms and cards): read correctly, including "WiFi
    password: Sunrise2024!" and "Total Rs. 1,250.00".
  - Devanagari printed text: read correctly ("नेपाल राष्ट्र बैंक", "भारत निर्वाचन आयोग", "मेरा आधार, मेरी पहचान").
    The English reader turns it into nonsense ("4T", "2gH afaTE") at low confidence (0.0–0.73).
  - Handwriting: weak in both readers. Expected; not a goal.
  - Some words come out short at a line's end. More padding (unclip 2.0, or extra room at line ends) didn't help
    overall; a 1280 px detector input helped a little (+2% dictionary words) at twice the detector time. Keep 960.
- **Devanagari routing, decided** (changed after a Linux test, see below):
  - Every box is read by both readers. The Devanagari result is kept when at least half its characters are
    Devanagari, its confidence is at least 0.8, and it is surer than the English one. Otherwise English is kept.
  - First rule (dropped): try Devanagari only when English was below 0.8. In the photo tests all 13 Devanagari
    lines scored at most 0.73 in English, but on Ubuntu "नेपाल" set in Lohit Devanagari came out of the English
    reader as "741" at 0.85, so Devanagari never got a turn. Reading every box costs about a quarter more
    reading time on photos with text (none on photos without) and, on the 57 test images, changed no English line.
  - English first, not the Devanagari reader for everything: it reads English a little worse ("Govemment",
    "Schnned").
- **Decision: ship both recognisers.** It works, and ID cards, forms, wedding cards and signs in Nepali/Hindi are
  exactly the photos worth finding.

## How it fits the code

### Downloads: `photolib/install.py`
- `OCR = {file: (sha256, bytes)}`, with repo and revision, licence `"PaddleOCR PP-OCRv5, Apache 2.0"`.
- `ocr_jobs(models)` builds the same `Job` objects that `clip_jobs` does, from the three pinned repos above. Files go
  in `models/ppocr-v5/det/`, `models/ppocr-v5/en/`, `models/ppocr-v5/devanagari/`.
- `SETUP_DEFAULTS["ocr"] = True`, `--no-ocr`, `read_setup`, `plan_downloads`, `all_jobs`, `downloads`.
- `--pack-bundle` / `--bundle` take `models/ppocr-v5/` along with the rest. Check this rather than assume it.
- Add the key to `setup.example.json` and to the tables in `docs/setup.md`.

### The model code: new `photolib/ocr.py`
Same shape as `faces.py`:
- `model_dir()` via `db.asset_dir("models", "ppocr-v5", <probe file>)`, plus `has_models()`.
- `_session(path)`: the CPU-limited onnxruntime session `faces.py` uses (at most 4 threads, half the cores).
- **Detector:**
  1. Resize the 1600 px preview so each side is a multiple of 32, normalise, run.
  2. Threshold the probability map. Find connected regions in numpy. A simple flood fill or two-pass labelling
     is enough, no opencv.
  3. Take each region's bounding box, grow it by the "unclip" ratio, drop tiny ones.
  4. Axis-aligned boxes only at first. Tilted text gets a slightly loose box, which recognition tolerates.
     Rotated boxes are a later improvement, if tests ask for them.
- **Recogniser:**
  1. Crop each box with Pillow, resize to height 48 keeping the aspect ratio, and batch by width.
  2. Run, then CTC-decode in numpy: take the best character per step, drop repeats and blanks, and map indexes
     to characters through the character list.
  3. Keep lines with a confidence of at least ~0.5.
- **Both scripts:** every box is read in English and in Devanagari; the Devanagari result is kept when it is
  mostly Devanagari, at least 0.8 sure and surer than English (see "Step 0 results").
- **Detector settings** (from step 0, the values in the model's own yml): longest side 960 px rounded to multiples
  of 32, BGR channel order, ImageNet mean/std; threshold 0.3, box score 0.6, unclip 1.5 on the bounding box.
  Recogniser: height 48, BGR, (x/255 − 0.5)/0.5, batches of 8 sorted by width; keep lines with confidence ≥ 0.5.
- **Command line:** `./run.command photolib.ocr index [--limit N]`, `photolib.ocr stats`,
  `photolib.ocr show <hash>` (prints the text, for testing).

### Which photos
- Images only (`kind = 'image'`), from `cache/prev` (`prev_ok = 1`). OCR on the 320 px thumbnail is too small to read.
- One row per `content_hash`, like `face_scan`. Duplicates are read once.
- Newest first, the same order as faces.
- **Possible speed-up, decide after measuring:** run the detector on every photo and the recogniser only where
  text was found. Most family photos have none, so this is cheap. Don't skip photos by the CLIP "document" score:
  signs and cards inside ordinary photos are the point.
- Videos: not in v1.

### Database: `photolib/schema.sql`
```sql
-- Photos OCR has read, with or without text: the index resumes from here.
CREATE TABLE IF NOT EXISTS ocr_scan (
  content_hash TEXT PRIMARY KEY,
  chars        INTEGER NOT NULL,   -- 0 = no text found
  at           INTEGER NOT NULL
);
-- The text itself, searchable. unicode61 + remove_diacritics 0 keeps Devanagari intact.
CREATE VIRTUAL TABLE IF NOT EXISTS ocr_text USING fts5(
  content_hash UNINDEXED, text, tokenize = 'unicode61 remove_diacritics 0'
);
```
- Boxes aren't stored in v1. Add them later if the viewer should highlight where the word is.
- **Check:** the SQLite in every Python we ship (python.org / uv builds on all three OSes) has FTS5. A test fails
  clearly if it doesn't. Fallback: a plain table and `LIKE`, which is slower but still works.
- **Rotation:** `cache/prev` includes both the camera's orientation and the user's rotation (`media.render`).
  `/api/rotate` rebuilds the preview immediately, so after it does, delete the photo's `ocr_scan` and `ocr_text`
  rows; the next index run reads it again upright. That is also why the text-angle classifier can wait.
- **Trash and purge:** text rows go when the hash has no media left, as the other per-hash tables do. Check
  `purge.py` and `cleanup.py`.

### Indexing: `photolib/auto.py`
- `index_stages()` adds `"ocr_index"` when `ocr.has_models()`.
- `_index()` runs it after faces: `_detail(step, "ocr_index", "Loading text model…")`, the same `try/except`, so a
  broken model skips the stage and nothing else.
- Check that the progress UI shows the third stage. The server's index status and the page that shows
  "search_index" / "face_index" may need a label like "Reading text in photos".

### Search: `photolib/server.py` `search()`
- Run the FTS query alongside CLIP: `SELECT content_hash, bm25(ocr_text) FROM ocr_text WHERE ocr_text MATCH ?`.
  Escape the user's words: quote each word and add a prefix `*` to the last, so typing works mid-word.
- **Merging:** photos whose text matches come first, ordered by bm25 then date. CLIP results follow, without
  repeating those photos. The same filters apply: `within` (folder, place, dates, people).
- **Search works with OCR alone.** Today `search()` raises `LookupError` when there is no CLIP index. With OCR
  text, return the text matches instead.
- The response gets `"text": [0|1, …]` per result, so the page can mark "matched text in photo".
- Guest / hidden rules: no new paths. The results go through the same `_tiles_for_hashes` / `VISIBLE` as now.
  A test confirms hidden photos don't leak through OCR text.

### Page
- A small "Text" badge on results matched by OCR.
- Info drawer in the viewer: a "Text in photo" section showing the text read, if any. It can be copied, which is
  handy for Wi-Fi passwords and account numbers.

## Tests (`tests/test_ocr.py` and existing files)
- CTC decode, box growing and region finding on small numpy arrays (no model needed).
- With the models, skipped when they're missing, as `test_faces` does: a generated image with known words
  (Pillow `ImageDraw`) is read back correctly.
- Index: resumable, one row per hash, a failure is marked and not retried forever, `stop()` is respected.
- Search: text-only match, text + CLIP merge, filters, hidden photos stay hidden, no CLIP index but OCR present.
- Rotate clears the OCR rows. Purge removes them.
- `install`: the jobs, `--no-ocr`, the bundle round trip.
- `test_web_globals.py` for any new page IDs.

## Steps
0. **Prototype and measure:** done on the Mac and the Windows VM (see "Step 0 results").
1. `ocr.py` model code + unit tests. **Done:** `Reader`, `photolib.ocr read IMAGE…`, 20 tests (3 need the
   models and are skipped without them).
2. Schema, index stage, `auto.py`. **Done:**
   - `ocr_scan` in schema.sql (`chars` −1 marks an unreadable preview, never retried).
   - `ocr_text` made in `db._migrate`: FTS5 (checked: SQLite 3.54.1 on the Mac and Windows runtimes), else a plain
     table; rowid = `ocr_scan.id`.
   - `ocr.index` / `clear` / `text_for` / `stats`; `photolib.ocr index|stats`.
   - `ocr_index` stage after `face_index` in `auto.index_stages` / `_index`; labels in upload.js ("Reading text")
     and the rescan pill ("Text in photos").
   - `server.rotate` clears the photo's text.
   - Purge: like `face_scan`, OCR rows stay; search only returns visible media.
3. `install.py` downloads, setup.json, bundle. **Done:** `install.OCR` (pinned as in "Models"), `ocr_jobs`,
   `"ocr": true` / `--no-ocr`, bundle pins, setup.md tables. A real download from Hugging Face passed every
   sha256. CI downloads and caches the models, so the real-model tests run on all three OSes.
4. Search merge + API + tests. **Done:** `ocr.search` (FTS5 MATCH, bm25 then newest; LIKE without FTS5).
   Words of one letter are ignored; the last word is a prefix once it has 3+ letters and the user hasn't typed a
   space after it. `server.search`: text matches first (`s` = 1, `tx` = 1), then CLIP without repeats; the same
   folder/place/date/people filters; works with no CLIP index when the text matches; hidden photos never come
   back through their text (a visible copy stands in, as elsewhere).
5. Page: badge and Info drawer text. **Done:** search tiles found by their text show a "Text" pill (the "Sharpest"
   style); `/api/item/<id>` returns `text`; the Info panel shows "Text in photo" (scrolls past 12 lines, selectable)
   with a Copy button where the browser allows the clipboard (not on a plain-http phone: select instead).
6. Docs: setup.md tables, README feature line. **Done.**
7. CI green on all three. Then manual checks on the Mac and the Windows VM, offline from `bundle.zip` too.

Branch: `ocr` (bigger change), merged only when the user asks.

## Open questions
- Index videos (a few frames each) later?
- Store boxes to highlight matched words in the viewer?

## Not in this plan (and why)
- **Florence-2 captions:** CLIP already covers most scene searches. Captions need a word-by-word decoder and
  tokenizer written in plain Python, 0.5–1.5 GB, and slow CPU indexing. Look again if real searches keep
  failing on scenes.
- **Whisper:** probably weak on Nepali, large, and ffmpeg isn't shipped (it's optional).
- **Aesthetic scorer:** the small free ones need OpenAI CLIP vectors and don't fit the default MobileCLIP-S2.
  Sharpness (`near_dupes.py`) and cover ranking (`covers.py`) already cover most of it.
