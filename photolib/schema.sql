-- photolib library.db schema, keyed by content hash once the scanner fills it.
-- New columns on existing tables are added in db.connect().

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- ---------- Our model ----------
CREATE TABLE IF NOT EXISTS person (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL
  -- relation TEXT, closeness TEXT, mute_memories INTEGER: nullable preferences added by db.connect()
  -- auto INTEGER NOT NULL DEFAULT 0: added by db.connect(); 1 = "Unnamed N", a group of faces saved once, to name
  -- hidden INTEGER NOT NULL DEFAULT 0: added by db.connect(); 1 = kept off People, people albums and stories (P2.4)
);

CREATE TABLE IF NOT EXISTS media (
  id           INTEGER PRIMARY KEY,
  content_hash TEXT,                     -- sha256 hex; NULL until scanned. Not unique:
                                         -- exact duplicates at two paths share derivatives.
  rel_path     TEXT UNIQUE NOT NULL,     -- relative to the volume's library root
  size         INTEGER,
  mtime_ns     INTEGER,                  -- change detection: skip rehash if unchanged
  kind         TEXT,                     -- image | video
  format       TEXT,                     -- from magic bytes
  width INTEGER, height INTEGER, duration_s REAL,
  taken_ms     INTEGER,
  lat REAL, lon REAL,
  camera_make TEXT, camera_model TEXT,
  rating INTEGER,
  favourite INTEGER NOT NULL DEFAULT 0,
  rotation INTEGER NOT NULL DEFAULT 0,   -- clockwise degrees override (0|90|180|270)
  live_pair_id INTEGER REFERENCES media(id),  -- HEIC<->MOV Live Photo partner
  thumb_ok INTEGER DEFAULT 0, prev_ok INTEGER DEFAULT 0,
  error        TEXT,                     -- unreadable files stay, with the reason
  added_ms     INTEGER                   -- when the library first saw this content ("Added today"); NULL = before it was recorded
);
CREATE INDEX IF NOT EXISTS media_taken ON media(taken_ms);
CREATE INDEX IF NOT EXISTS media_hash ON media(content_hash);

CREATE TABLE IF NOT EXISTS face (
  id         INTEGER PRIMARY KEY,
  media_id   INTEGER NOT NULL REFERENCES media(id),
  x REAL, y REAL, w REAL, h REAL,
  landmarks  BLOB,                       -- 5x2 float32, from our detector
  person_id  INTEGER REFERENCES person(id),
  source     TEXT,                       -- 'ours' (found) | 'auto' (saved group) | 'user' (named) | 'rejected'
  vec_row    INTEGER,                    -- row in vectors/faces/faces.f16.npy
  score      REAL                        -- detector confidence
);
CREATE INDEX IF NOT EXISTS face_media ON face(media_id);
CREATE INDEX IF NOT EXISTS face_person ON face(person_id);
-- Photos the face detector has looked at, with or without faces: the index resumes from here.
-- One row per "save groups" run (people.save_groups): faces above max_face are new since then.
CREATE TABLE IF NOT EXISTS face_group_run (
  at        INTEGER NOT NULL,
  max_face  INTEGER NOT NULL,
  groups    INTEGER NOT NULL
);

-- How good each face looks (photolib/face_quality.py, buffalo_l's 3D 68-point and 2D 106-point models): for the best photo.
CREATE TABLE IF NOT EXISTS face_quality (
  face_id  INTEGER PRIMARY KEY REFERENCES face(id) ON DELETE CASCADE,
  yaw      REAL,                               -- degrees, head turned left/right (0 = facing the camera)
  pitch    REAL,                               -- degrees, head tilted up/down
  roll     REAL,                               -- degrees, head leaning sideways
  eyes     REAL,                               -- the less open eye: height / width (open about 0.25, shut 0.10-0.14)
  smile    REAL,                               -- mouth width / outer-eye distance (wider = bigger smile)
  sharp    REAL,                               -- Laplacian variance of the face at 128 px (higher = sharper)
  at       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS face_scan (
  content_hash TEXT PRIMARY KEY,
  faces        INTEGER NOT NULL,
  at           INTEGER NOT NULL
);

-- Photos OCR has read, with or without text: the index resumes from here. The text itself is in ocr_text
-- (rowid = id), made by db._migrate: an FTS5 table where SQLite has FTS5, else a plain one.
CREATE TABLE IF NOT EXISTS ocr_scan (
  id           INTEGER PRIMARY KEY,
  content_hash TEXT NOT NULL UNIQUE,
  chars        INTEGER NOT NULL,         -- characters read; 0 = no text, -1 = the preview could not be read
  at           INTEGER NOT NULL
);

-- Every file move, written BEFORE the rename ('pending') and marked after ('done').
-- Gives undo, and lets an interrupted move be reconciled: whichever of src/dst exists wins.
CREATE TABLE IF NOT EXISTS move_log (
  id       INTEGER PRIMARY KEY,
  batch    TEXT NOT NULL,                -- one user action (may move many files)
  media_id INTEGER,                      -- NULL for sidecars
  src      TEXT NOT NULL,                -- volume-relative
  dst      TEXT NOT NULL,
  state    TEXT NOT NULL,                -- pending | done | undone | failed | superseded (moved again since; approval undo left it)
  at       INTEGER NOT NULL,
  error    TEXT
);
CREATE INDEX IF NOT EXISTS move_log_batch ON move_log(batch);

CREATE TABLE IF NOT EXISTS collection (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL  -- 'folder' | 'album' | 'event'
);
CREATE TABLE IF NOT EXISTS collection_media (
  collection_id INTEGER REFERENCES collection(id), media_id INTEGER REFERENCES media(id),
  PRIMARY KEY (collection_id, media_id)
);

-- One row per "delete". Files go to Photos/.photolib-trash/<batch>/<original path>
-- through the journaled move, so move_log (same batch id) says exactly what to put back.
-- Only "Empty trash" (photolib/purge.py) deletes for good, journaled in trash_purge.
CREATE TABLE IF NOT EXISTS trash (
  batch  TEXT PRIMARY KEY,               -- = move_log.batch
  at     INTEGER NOT NULL,               -- ms epoch
  files  INTEGER NOT NULL,               -- media files trashed (companions included)
  bytes  INTEGER NOT NULL,
  state  TEXT NOT NULL                   -- trashed | restored | emptied  (partly restored stays 'trashed')
);

-- Empty trash, the only permanent delete: one row per file removed, written before the unlink.
CREATE TABLE IF NOT EXISTS trash_purge (
  id          INTEGER PRIMARY KEY,
  batch       TEXT NOT NULL,             -- = trash.batch
  move_log_id INTEGER NOT NULL,          -- the move that put it in the Trash (now state 'purged')
  media_id    INTEGER,                   -- NULL for sidecars
  path        TEXT NOT NULL,             -- volume-relative, inside .photolib-trash/
  sha256      TEXT,                      -- of the bytes deleted (NULL: already gone from disk)
  bytes       INTEGER,
  at          INTEGER NOT NULL,
  state       TEXT NOT NULL,             -- pending | done | failed | missing
  error       TEXT
);

-- Proposals for organised/. The grouping (1.3-1.5) writes them; you review and
-- approves them (1.6). They cost nothing: a new grouping run replaces every proposal that is
-- still 'proposed', and never touches an 'approved' one or its items.
CREATE TABLE IF NOT EXISTS proposal (
  id        INTEGER PRIMARY KEY,
  key       TEXT NOT NULL,               -- stable identity from the grouping, e.g. 'event:2024-05-24:3'
  parent_id INTEGER REFERENCES proposal(id),   -- an event inside a trip
  kind      TEXT NOT NULL,               -- event | trip | category
  path      TEXT NOT NULL,               -- target folder, relative to organised/ ('2024/2024-05-24 Ayodhya — Puran yatra')
  name      TEXT,
  place     TEXT,
  t0        INTEGER, t1 INTEGER,         -- ms epoch, first and last photo
  status    TEXT NOT NULL,               -- proposed | approved
  edited    INTEGER NOT NULL DEFAULT 0,  -- 1 once you changed name/place: kept across re-runs by key
  run       TEXT,                        -- grouping run that made it
  info      TEXT,                        -- JSON for review: hints from hand-made folders, how the place was found
  created   INTEGER NOT NULL,
  approved  INTEGER                      -- ms epoch
);
CREATE UNIQUE INDEX IF NOT EXISTS proposal_key_open ON proposal(key) WHERE status = 'proposed';
CREATE INDEX IF NOT EXISTS proposal_parent ON proposal(parent_id);

CREATE TABLE IF NOT EXISTS proposal_item (
  media_id    INTEGER NOT NULL UNIQUE REFERENCES media(id),   -- a file is proposed for one place only
  proposal_id INTEGER NOT NULL REFERENCES proposal(id),
  reason      TEXT,                      -- why it is here, shown in review ('same day, 2 km', 'screenshot size')
  status      TEXT NOT NULL              -- proposed | approved
);
CREATE INDEX IF NOT EXISTS proposal_item_proposal ON proposal_item(proposal_id);

-- Cheap per-picture measurements from the 320px thumbnail, cached by content.
CREATE TABLE IF NOT EXISTS look (
  content_hash TEXT PRIMARY KEY,
  paper        REAL                      -- share of bright, colourless pixels: documents score >= 0.8
);

-- Review edits. Kept apart from `proposal` so they survive every regrouping:
-- proposals.replace() applies them to each new run. Nothing here moves a file.
CREATE TABLE IF NOT EXISTS review_override (   -- a folder renamed or a place changed, by proposal key
  key     TEXT PRIMARY KEY,
  folder  TEXT,                                -- new last part of the folder path
  place   TEXT,
  updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS review_pin (        -- one photo's decision
  media_id   INTEGER PRIMARY KEY REFERENCES media(id),
  action     TEXT NOT NULL,                    -- out (leave it where it is) | to (put it in target_key)
  target_key TEXT,
  from_key   TEXT,                             -- where the grouping had it before the first edit (for "put back")
  created    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS event_occasion (    -- what a folder was (Dashain, a wedding): photolib/occasion_score.py
  key       TEXT PRIMARY KEY,                  -- the folder's proposal key (its first proposal), like review_override
  path      TEXT,                              -- the folder when last scored (for showing; the key is the identity)
  status    TEXT NOT NULL,                     -- what scoring found: labelled | none | waiting | too_close | kept_name
  occasion  TEXT,                              -- occasions.py key; NULL: nothing to say (or your own words, edited)
  name      TEXT,                              -- "Dashain", "Mira's birthday", or the name you typed
  level     TEXT,                              -- sure | likely (labelled only)
  evidence  TEXT,                              -- JSON: the clues behind it, shown as "why"
  state     TEXT NOT NULL DEFAULT 'suggested', -- suggested | accepted | edited | rejected; accepted and edited are
                                               -- never changed by a later run
  rejected  TEXT,                              -- JSON list of occasions you said "Not this" to: never suggested again
  rules     INTEGER NOT NULL,                  -- occasion_score.RULES when scored
  updated   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS review_group (      -- an event made by hand (split)
  key        TEXT PRIMARY KEY,
  kind       TEXT NOT NULL,
  folder     TEXT NOT NULL,                    -- last part of the path
  path       TEXT NOT NULL,                    -- full path when made (used if its trip is gone)
  parent_key TEXT,
  place      TEXT,
  created    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS review_stash (       -- open proposals an edit emptied, so "put back" can bring them back
  key        TEXT PRIMARY KEY,
  parent_key TEXT,
  row        TEXT NOT NULL                       -- JSON of the proposal row
);

-- Approvals: one row per approval. Its files moved in one move_log batch, so it undoes as a whole.
CREATE TABLE IF NOT EXISTS approval (
  batch  TEXT PRIMARY KEY,                       -- = move_log.batch
  at     INTEGER NOT NULL,
  state  TEXT NOT NULL,                          -- running | done | undone | partly undone
  pids   TEXT NOT NULL,                          -- JSON list of proposal ids
  dirs   TEXT NOT NULL,                          -- JSON list of folders it created (removed on undo if empty)
  files  INTEGER NOT NULL,
  failed INTEGER NOT NULL
);

-- Regrouping organised/ into trip, big-day and month folders (photolib.regroup). Files and emptied folders
-- moved under one move_log batch; paths = {proposal id: [old path, new path]} to put proposals back on undo.
CREATE TABLE IF NOT EXISTS regroup (
  batch  TEXT PRIMARY KEY,                       -- = move_log.batch
  at     INTEGER NOT NULL,
  state  TEXT NOT NULL,                          -- running | done | undone | partly undone
  big    INTEGER NOT NULL,                       -- files a day needs to keep its own folder
  paths  TEXT NOT NULL,
  dirs   TEXT NOT NULL,                          -- JSON list of folders it created (removed on undo if empty)
  files  INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0
);

-- Emptied dump folders removed. One batch per removal; Finder litter in them went to the Trash
-- under the same move_log batch. Undo recreates the folders and puts the litter back.
CREATE TABLE IF NOT EXISTS folder_removal (
  id     INTEGER PRIMARY KEY,
  batch  TEXT NOT NULL,
  path   TEXT NOT NULL,                          -- volume-relative folder that was removed
  at     INTEGER NOT NULL,
  state  TEXT NOT NULL                           -- removed | restored
);
CREATE INDEX IF NOT EXISTS folder_removal_batch ON folder_removal(batch);

-- Proposed dates for undated files. Proposals only; media.taken_ms and files stay untouched.
CREATE TABLE IF NOT EXISTS date_proposal (
  media_id    INTEGER PRIMARY KEY REFERENCES media(id),
  proposed_ms INTEGER,                   -- NULL when no date could be inferred (for organised/Undated/)
  source      TEXT NOT NULL,             -- filename | neighbours | folder | user | undated
  reason      TEXT,
  confidence  TEXT,                      -- high | medium | low | user
  status      TEXT NOT NULL DEFAULT 'proposed',  -- proposed | accepted | rejected
  updated_at  INTEGER NOT NULL
);

-- Near-duplicate detection from 320px thumbnails (detection only).
CREATE TABLE IF NOT EXISTS near_dupe_hash (
  content_hash TEXT PRIMARY KEY,
  phash        TEXT NOT NULL,            -- 16-hex-char 64-bit perceptual hash
  sharp        REAL                      -- Laplacian variance of the thumbnail: which of similar shots is sharpest
);

CREATE TABLE IF NOT EXISTS near_dupe_group (
  id         INTEGER PRIMARY KEY,
  kind       TEXT NOT NULL,              -- image | video
  created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS near_dupe_item (
  content_hash TEXT PRIMARY KEY,
  group_id     INTEGER NOT NULL REFERENCES near_dupe_group(id) ON DELETE CASCADE,
  distance     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS near_dupe_item_group ON near_dupe_item(group_id);

-- "Keep all" in Clean up: photos that look alike and all stay. By content, not group id: every near_dupes run makes
-- new groups. A set is settled while one decision covers all of its photos; a new lookalike brings it back.
CREATE TABLE IF NOT EXISTS similar_keep (
  keep_id      INTEGER NOT NULL,          -- one decision
  content_hash TEXT NOT NULL,
  at           INTEGER NOT NULL,
  PRIMARY KEY (keep_id, content_hash)
);

-- XMP sidecars written by the app: old bytes kept so undo restores them exactly.
CREATE TABLE IF NOT EXISTS xmp_log (
  id        INTEGER PRIMARY KEY,
  batch     TEXT NOT NULL,
  rel_path  TEXT NOT NULL,                 -- volume-relative sidecar path
  before    BLOB,                          -- NULL = the app created the file
  after_sha TEXT NOT NULL,                 -- sha256 of what was written: undo skips files changed since
  state     TEXT NOT NULL,                 -- pending | done | undone | failed
  at        INTEGER NOT NULL,
  error     TEXT
);
CREATE INDEX IF NOT EXISTS xmp_log_batch ON xmp_log(batch);

-- Folders moved whole in Folders (organize.move_folders). Files went through move_log under the same batch,
-- the emptied source folders through folder_removal. Undo also needs:
CREATE TABLE IF NOT EXISTS folder_move (
  batch  TEXT PRIMARY KEY,                       -- = move_log.batch
  dirs   TEXT NOT NULL,                          -- JSON list of folders it created (removed on undo if empty)
  paths  TEXT NOT NULL,                          -- JSON list of [proposal id, old path, new path] (organised/ moves)
  state  TEXT NOT NULL                           -- done | undone | partly undone
);

-- A photo you took out of a "Best of" album (photolib/best_album.py): it never comes back by itself.
CREATE TABLE IF NOT EXISTS best_removed (
  media_id INTEGER PRIMARY KEY REFERENCES media(id) ON DELETE CASCADE,
  at       INTEGER NOT NULL
);

-- A photo you took out of one of the people albums (photolib/people_albums.py: "Asha growing up", "Portraits"):
-- out of that album only, so it can still be picked for the others. Undo deletes the row.
CREATE TABLE IF NOT EXISTS smart_removed (
  album    TEXT NOT NULL,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  at       INTEGER NOT NULL,
  PRIMARY KEY (album, media_id)
);

-- Place names for geotagged photos (places.py): geo.name() is too slow to call per request. lat/lon are the values
-- the name was computed from, so a changed position (later: location edits) is noticed and named again.
CREATE TABLE IF NOT EXISTS media_geo (
  content_hash TEXT PRIMARY KEY,
  lat REAL NOT NULL, lon REAL NOT NULL,
  place   TEXT,                          -- NULL when far from any town (only state/country known)
  state   TEXT,
  country TEXT
);

-- P3.1 date correction (D2). media.taken_ms stays the date everything reads; a corrected one is kept here per
-- content (every copy of the same bytes), so a rescan or video_dates never puts the camera date back.
CREATE TABLE IF NOT EXISTS date_fix (
  content_hash TEXT PRIMARY KEY,
  camera_ms    INTEGER,                    -- the date the file itself gives (NULL: none); rescans keep it current
  fixed_ms     INTEGER NOT NULL,           -- the corrected date = media.taken_ms of every copy
  at           INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS date_fix_log (
  id           INTEGER PRIMARY KEY,
  batch        TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  before_ms    INTEGER,                    -- taken_ms before (NULL: undated)
  before_fixed INTEGER NOT NULL,           -- 1: it was already a correction (undo puts that one back)
  after_ms     INTEGER NOT NULL,           -- undo skips content whose date changed since
  state        TEXT NOT NULL,              -- done | undone
  at           INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS date_fix_log_batch ON date_fix_log(batch);
