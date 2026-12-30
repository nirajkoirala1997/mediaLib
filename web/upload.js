"use strict";
/* Upload from the computer: the ⇧ button in the top bar.
   Drop files or whole folders (a dropped folder keeps its name and subfolders), or choose them; pick where they go.
   A .zip (a Google Takeout export, or any zip of photos) is opened in the browser (unzip.js) and each photo or video in
   it goes up as its own file, keeping the folders inside the zip (Takeout's "Takeout/Google Photos/" is dropped). The
   Takeout .json next to a photo gives its date and place, sent as taken/lat/lon: the app uses them only where the
   photo's own EXIF has none (upload.py). The .json files themselves are not uploaded
   (Inbox by default); they go up 6 at a time (2 on a phone) through POST /api/upload (photolib/upload.py), each with its own progress.
   The summary lists what was uploaded, what was already in the library (with a link), what is in the Trash
   (with Restore) and what was refused.
   Lifecycle (UP.mode): setup (this window) → run (the window folds away; the ⇧ button becomes a progress ring
   over uploading, optimising, search and face indexing; a click shows the steps) → done (a check, or "!" when
   something was refused; a click shows the summary) → dismissing the summary → setup again, with the plain ⇧.
   Uses globals from photos.js / organize.js / organised.js: $, el, fmtN, fmtBytes, ROOT_DIR, INBOX_DIR, FOLDERS, folderHref,
   load, post, ask, esc, toast, askText; from unzip.js: unzipList, unzipBlob. */

const UP_INBOX = `${ROOT_DIR}/${INBOX_DIR}`;
const UP = { el: $("#uploader"), items: [], dirs: new Map(), confirm: "", active: false, handmade: [], stop: false,
             phone: false, handheld: false, mode: "setup", pct: 0, imp: null, title: "",
             xhrs: new Set(), cancelled: false };   // in-flight requests (aborted on Cancel); the run was cancelled
// Nothing here is saved across page loads: after a browser restart ⇧ opens fresh, and Rescan finishes
// whatever the server had left (previews, search and face indexing).                       // phone.js sets it on a phone: one upload at a time, Inbox only
const upList = $("#up-list"), upDestIn = $("#up-dest-in");

const upShort = p => p === ROOT_DIR ? "Folders" : p.slice(ROOT_DIR.length + 1);
const upFull = s => {
  s = s.trim().replace(/^\/+|\/+$/g, "");
  return !s || s === "Folders" ? ROOT_DIR : s.startsWith(ROOT_DIR + "/") ? s : `${ROOT_DIR}/${s}`;
};

// iPhone and iPad Safari can't pick a folder (webkitdirectory opens a plain file picker): offer files only.
const UP_IOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
if (UP_IOS) $("#uploader [data-act=folder]")?.remove();

async function upOpen() {
  if (UP.mode !== "setup") return upPop();
  UP.el.hidden = false;
  UP.el.classList.remove("up-pop");
  if (!UP.active && UP.items.length && UP.items.every(it => it.state !== "queued")) upReset();
  if (!upDestIn.value) upDestIn.value = upShort(UP_INBOX);
  if (UP.phone) return upDraw();
  try {
    await upFolders();
    const s = await (await fetch("/api/state", { signal: vcTimeout(20000) })).json();
    UP.handmade = s.handmade || [];
  } catch { /* server stopped: the uploads will say so */ }
  const dl = $("#up-dests");
  dl.replaceChildren(...[UP_INBOX, ...Object.keys(FOLDERS || {}).filter(p => p !== ROOT_DIR && p !== UP_INBOX).sort()]
    .map(p => Object.assign(document.createElement("option"), { value: upShort(p) })));
  upDraw();
}

async function upClose() {
  if (UP.active && !(await ask("Stop uploading?", "Uploads are still running. Files already uploaded stay; the rest are not sent.", "Stop and close"))) return;
  if (UP.active) upCancel();
  UP.el.hidden = true;
}

function upCancel() {                                // stop now: abort what is in flight, the queue is not sent
  UP.stop = true;
  UP.cancelled = true;
  for (const it of UP.items) if (it.state === "queued") { it.state = "cancelled"; upRow(it); }
  for (const x of [...UP.xhrs]) x.abort();
  upDraw();
}

function upReset() {
  UP.items = []; UP.dirs.clear(); UP.confirm = ""; UP.stop = false; UP.cancelled = false;
  upList.replaceChildren();
}

/* ---------- run / done: the ring on the ⇧ button, and the popover (a sheet on the phone) ---------- */
const UP_STEPS = { upload: ["Uploading", "Sending the files to the library"],
                   optimise: ["Optimising", "Previews, thumbnails and Live Photos"],
                   organise: ["Organising", "Events and folders"],
                   place_index: ["Naming places", "So you can browse them by where they were taken"],
                   search_index: ["Search indexing", "So you can find them by what's in them"],
                   face_index: ["Face indexing", "Finding faces for People"],
                   face_quality: ["Face quality", "Eyes, smiles and angles, for your best photos"],
                   ocr_index: ["Reading text", "So you can find them by the words in them"] };
const UP_WEIGHT = { upload: 50, optimise: 25, organise: 5, place_index: 1, search_index: 10, face_index: 10, face_quality: 5, ocr_index: 5 };
const upBtn = $("#upload");

function upMode(m) {
  UP.mode = m;
  UP.el.dataset.mode = m;
  const body = UP.el.querySelector(".up-progress-body");
  if (body) body.scrollTop = 0;
  if (m === "setup") { UP.el.classList.remove("up-pop"); if (UP.title) $("#up-title").textContent = UP.title; }
  upRing();
}

function upRing() {
  let ring = upBtn.querySelector(".up-ring");
  if (!ring) {
    upBtn.insertAdjacentHTML("beforeend", `<svg class="up-ring" viewBox="0 0 36 36" aria-hidden="true">
      <circle class="t" cx="18" cy="18" r="16.75"/><circle class="a" cx="18" cy="18" r="16.75" pathLength="100"/></svg>
      <svg class="up-glyph" viewBox="0 0 24 24" aria-hidden="true"><path class="ok" d="M6.5 12.5l3.6 3.6 7.4-8.2"/>
      <path class="bad" d="M12 6.5v7M12 17.3v.2"/></svg>`);
    ring = upBtn.querySelector(".up-ring");
  }
  const m = UP.mode, stopped = UP.cancelled || UP.items.some(it => it.state === "cancelled");
  const warn = m === "done" && (stopped || !!UP.imp?.error || UP.items.some(it => it.state === "refused" || it.state === "error"));
  upBtn.classList.toggle("up-busy", m === "run");
  upBtn.classList.toggle("up-done", m === "done" && !warn);
  upBtn.classList.toggle("up-warn", warn);
  ring.querySelector(".a").style.strokeDashoffset = String(100 - (m === "done" ? 100 : UP.pct));
  const label = m === "run" ? `Uploading: ${Math.round(UP.pct)}%. Show progress`
    : m === "done" ? (warn ? (stopped ? "Upload stopped, some files were not sent. Show summary" : UP.imp?.error ? `Upload finished with a problem: ${UP.imp.error}. Show summary` : "Upload finished, some files were refused. Show summary") : "Upload finished. Show summary")
    : "Upload photos";
  upBtn.setAttribute("aria-label", label);
  upBtn.title = m === "setup" ? (UP.phone ? "Upload to Inbox" : "Upload photos and videos into the library") : label;
  upBtn.setAttribute("aria-expanded", String(m !== "setup" && !UP.el.hidden));
}

function upPop() {                                   // the popover, anchored under the button (a sheet on the phone)
  UP.el.classList.add("up-pop");
  const r = upBtn.getBoundingClientRect();
  UP.el.style.setProperty("--up-top", `${Math.round(r.bottom + 8)}px`);
  UP.el.style.setProperty("--up-right", `${Math.max(12, Math.round(innerWidth - r.right))}px`);
  UP.el.hidden = false;
  upDraw();
}

function upHide() {                                  // outside click, Esc, Minimise: the upload keeps going
  if (UP.mode === "done") return upDismiss();
  UP.el.hidden = true;
  upRing();
}

function upDismiss() {                               // the summary was read: back to the plain ⇧
  UP.el.hidden = true;
  upReset();
  upMode("setup");
  upDraw();
}

function upKind(it) {                                // the server's word when there is one (.heic/.cr3 have no file.type)
  if (it.res?.kind) return it.res.kind;
  const ext = it.file.name.split(".").pop().toLowerCase();
  return ext === "xmp" || ext === "aae" ? "sidecar" : it.file.type.startsWith("video/") ? "video" : "image";
}

function upExpect() {                               // how many new files this run will hand to the import queue
  const n = UP.items.filter(it => it.state === "uploaded").length;
  return UP.active ? n + UP.items.filter(it => ["queued", "unpacking", "uploading"].includes(it.state)).length : n;
}

const upSent = it => it.state === "uploading" ? it.loaded : ["queued", "unpacking", "cancelled"].includes(it.state) ? 0 : it.file.size;

function upFracs() {                                 // {step: 0..1} across the whole upload run, never one batch
  const I = UP.imp, items = UP.items.filter(it => it.state !== "cancelled");  // cancelled bytes never count
  const total = items.reduce((a, it) => a + it.file.size, 0), sent = items.reduce((a, it) => a + upSent(it), 0);
  const out = { upload: total ? sent / total : 1 };
  const want = Math.max(1, upExpect()), cur = I.stages.indexOf(I.stage);
  I.stages.forEach((st, i) => {
    let f;
    if (I.stage === "end") f = 1;
    else if (st === "optimise") {                    // derive batches: files rendered so far + this batch's share
      const inBatch = I.running && !I.finishing && I.stage === "optimise" && I.st ? I.batch * I.sd / I.st : 0;
      f = (I.settled + inBatch) / want;
    } else {                                         // the finishing batch: organise, then the indexes
      const inBatch = !I.finishing || cur < 0 ? 0 : i < cur ? I.batch : i > cur ? 0 : I.st ? I.batch * I.sd / I.st : 0;
      f = (I.finished + inBatch) / want;
    }
    f = Math.min(1, f);
    if (I.stage !== "end" && (UP.active || I.running || I.pending || I.dirty)) f = Math.min(f, 0.99);  // more may still come
    out[st] = I.max[st] = Math.max(I.max[st] || 0, f);
  });
  return out;
}

function upSteps() {
  const I = UP.imp, f = upFracs();
  const w = Object.keys(f).reduce((a, k) => a + UP_WEIGHT[k], 0);
  UP.pct = Math.max(UP.pct, 100 * Object.keys(f).reduce((a, k) => a + UP_WEIGHT[k] * f[k], 0) / w);
  if (UP.el.hidden) return upRing();
  const n = s => UP.items.filter(it => s.includes(it.state)).length;
  const sentN = n(["uploaded", "duplicate", "trash", "restored", "refused", "error"]), notSent = n(["cancelled"]);
  $("#up-steps").replaceChildren(...Object.keys(f).map(k => {
    const li = el("li", "up-step"), p = f[k];
    const stopped = k === "upload" && UP.cancelled && !UP.active;
    const state = stopped ? "stopped" : p >= 1 ? "done" : (k === "upload" ? UP.active : I.stage === k) ? "now" : "wait";
    li.dataset.state = state;
    const count = k === "upload"
      ? (UP.cancelled ? `Cancelled · ${fmtN(n(["uploaded"]))} uploaded, ${fmtN(notSent)} not sent`
                      : `${fmtN(sentN)} / ${fmtN(UP.items.length - notSent)}`)
      : state === "now" && I.st ? `${fmtN(I.sd)} / ${fmtN(I.st)}` : state === "now" && I.detail ? I.detail
      : state === "now" ? "Starting…" : state === "done" ? "Done" : "Waiting";
    const bar = el("span", "up-step-bar"); bar.append(el("i")); bar.firstChild.style.transform = `scaleX(${p})`;
    li.append(el("span", "up-step-name", UP_STEPS[k]?.[0] || k), el("span", "up-step-n", count),
              el("small", null, UP_STEPS[k]?.[1] || ""), bar);
    return li;
  }), ...(I.lost ? [el("li", "up-lost", "Can't reach the app. Still trying; keep this tab open.")] : []));
  upRing();
}

function upSummary() {
  const I = UP.imp, by = s => UP.items.filter(it => s.includes(it.state));
  const kept = by(["uploaded", "duplicate", "trash", "restored"]);
  const k = t => kept.filter(it => upKind(it) === t).length;
  const size = a => fmtBytes(a.reduce((n, it) => n + it.file.size, 0));
  const plural = (n, w, ws = w + "s") => `${fmtN(n)} ${n === 1 ? w : ws}`;
  const mix = [[k("image"), "photo"], [k("video"), "video"], [k("sidecar"), "sidecar"], [I.live, "Live Photo"]]
    .filter(([n]) => n).map(([n, w]) => plural(n, w)).join(", ");
  const head = el("div", "up-sum-head");
  head.append(el("strong", null, size(UP.items)), el("span", null, `${plural(UP.items.length, "file")}${mix ? ` · ${mix}` : ""}`));
  const rows = [
    [by(["uploaded"]), "New in the library", "ok"],
    [by(["duplicate"]), "Already in the library, skipped", ""],
    [by(["trash", "restored"]), "In the Trash", ""],
    [by(["refused", "error"]), "Refused or failed", "bad"],
    [by(["cancelled"]), "Not sent", ""],
  ].filter(([a]) => a.length);
  const dl = el("dl", "up-sum-list");
  for (const [a, label, cls] of rows) {
    const dt = el("dt", cls, label), dd = el("dd", null, `${fmtN(a.length)}`);
    dd.append(el("small", null, size(a)));
    dl.append(dt, dd);
  }
  const tk = by(["uploaded"]).filter(it => it.takeout).length;
  if (tk) dl.append(el("dt", null, "Dated from Google Takeout"), el("dd", null, `${fmtN(tk)}`));
  if (I.auto && (I.events || I.organised))
    dl.append(el("dt", null, "Organised"), el("dd", null, `${plural(I.organised, "file")} into ${plural(I.events, "event")}`));
  const parts = [head, dl];
  if (I.error) parts.push(el("p", "up-err", `Some files weren't optimised: ${I.error}. Run Rescan to try them again.`));
  $("#up-summary").replaceChildren(...parts);
}

/* ---------- zips (Google Takeout): one upload item per photo or video inside ---------- */
const UP_SKIP_EXT = new Set(["json", "html", "htm", "txt", "csv", "md", "pdf"]);   // Takeout's metadata and notes
const UP_VIDEO_EXT = new Set(["mp4", "m4v", "mov", "3gp", "avi", "wmv", "mkv", "webm"]);
const upExt = n => n.includes(".") ? n.slice(n.lastIndexOf(".") + 1).toLowerCase() : "";

/* Takeout names a photo's metadata IMG.jpg.json, IMG.jpg.supplemental-metadata.json (newer exports), cut short when
   the name is long (IMG_….jpg.suppl.json, or even IMG_long_na.json), and IMG(1).jpg's as IMG.jpg(1).json. An edited
   copy (IMG-edited.jpg) has none of its own, and the video half of a Live Photo shares the photo's. */
function upTakeoutIndex(entries) {                   // dir → {exact: Map(lower name → json entry), cut: [[lower prefix, entry]]}
  const idx = new Map();
  for (const e of entries) {
    if (upExt(e.name) !== "json") continue;
    let k = e.name.slice(0, -5);
    const cnt = /\((\d+)\)$/.exec(k);
    if (cnt) k = k.slice(0, -cnt[0].length);
    const dot = k.lastIndexOf(".");
    if (dot > 0 && dot < k.length - 1 && "supplemental-metadata".startsWith(k.slice(dot + 1).toLowerCase())) k = k.slice(0, dot);
    if (cnt) { const d = k.lastIndexOf("."); k = d > 0 ? `${k.slice(0, d)}(${cnt[1]})${k.slice(d)}` : `${k}(${cnt[1]})`; }
    if (!idx.has(e.dir)) idx.set(e.dir, { exact: new Map(), cut: [] });
    const at = idx.get(e.dir);
    at.exact.set(k.toLowerCase(), e);
    if (k.length >= 30) at.cut.push([k.toLowerCase(), e]);
  }
  return idx;
}

function upTakeoutJson(idx, e) {
  const at = idx.get(e.dir);
  if (!at) return null;
  const name = e.name.toLowerCase(), names = [name, name.replace(/-edited(?=\.[^.]+$)/, "")];
  if (UP_VIDEO_EXT.has(upExt(name))) {               // a Live Photo's video: the photo's .json
    const stem = name.slice(0, name.lastIndexOf("."));
    names.push(...["heic", "jpg", "jpeg"].map(x => `${stem}.${x}`));
  }
  for (const n of names) if (at.exact.has(n)) return at.exact.get(n);
  let best = null;
  for (const [k, j] of at.cut) if (names[1].startsWith(k) && (!best || k.length > best[0].length)) best = [k, j];
  return best?.[1] || null;
}

async function upTakeoutMeta(j) {                    // {taken, lat, lon} from a Takeout .json (missing parts left out)
  const d = JSON.parse(await (await unzipBlob(j)).text());
  const out = {}, t = Number(d?.photoTakenTime?.timestamp);
  if (t > 0) out.taken = Math.round(t * 1000);
  for (const g of [d?.geoData, d?.geoDataExif]) {
    const lat = Number(g?.latitude), lon = Number(g?.longitude);
    if (lat && lon && Math.abs(lat) <= 90 && Math.abs(lon) <= 180) { out.lat = lat; out.lon = lon; break; }
  }
  return out;
}

async function upFromZip(zip, sub) {                 // the upAdd entries for one zip
  const all = await unzipList(zip), idx = upTakeoutIndex(all);
  const out = [];
  let skipped = 0, dated = 0;
  for (const e of all) {
    const parts = e.path.split("/");
    if (e.name.startsWith(".") || parts.includes("__MACOSX") || UP_SKIP_EXT.has(upExt(e.name))) { skipped++; continue; }
    let dir = e.dir;
    if (parts.length >= 3 && parts[0] === "Takeout") dir = parts.slice(2, -1).join("/");   // "Takeout/Google Photos/…"
    const json = upTakeoutJson(idx, e);
    if (json) dated++;
    const ext = upExt(e.name);
    const file = { name: e.name, size: e.size, lastModified: e.date, zentry: e, json,
                   type: UP_VIDEO_EXT.has(ext) ? `video/${ext}` : "" };
    out.push({ file, sub: UP.phone ? "" : [sub, dir].filter(Boolean).join("/") });
  }
  return { out, skipped, dated };
}

/* ---------- adding files: input, folder input, drag and drop (folders through webkitGetAsEntry) ---------- */
async function upAddAll(entries) {                   // like upAdd, with every .zip opened into its photos
  if (UP.active) return toast("Wait for these uploads to finish, then add more");
  const zips = entries.filter(({ file }) => upExt(file.name) === "zip" && !file.zentry);
  if (!zips.length) return upAdd(entries);
  const out = entries.filter(x => !zips.includes(x)), notes = [];
  toast(`Opening ${zips.length === 1 ? zips[0].file.name : `${fmtN(zips.length)} zips`}…`);
  for (const { file, sub } of zips) {
    try {
      const r = await upFromZip(file, sub);
      out.push(...r.out);
      notes.push(`${file.name}: ${fmtN(r.out.length)} file${r.out.length === 1 ? "" : "s"}` +
                 (r.dated ? `, ${fmtN(r.dated)} with Takeout dates` : "") + (r.skipped ? `, ${fmtN(r.skipped)} other files left out` : ""));
    } catch (err) { notes.push(`${file.name}: couldn't open it (${err.message})`); }
  }
  // An album folder holds a copy of a photo whose .json is in "Photos from YYYY" (maybe in another part of the
  // export): same name and size, so it gets that date too, whichever copy goes up first.
  const known = new Map(out.filter(x => x.file.json).map(x => [`${x.file.name}\0${x.file.size}`, x.file.json]));
  for (const x of out) if (x.file.zentry && !x.file.json) x.file.json = known.get(`${x.file.name}\0${x.file.size}`) || null;
  upAdd(out);
  toast(notes.join(" · "));
}

function upAdd(entries) {                            // [{file, sub: "Trip/day 1" | ""}]
  if (UP.active) return toast("Wait for these uploads to finish, then add more");
  if (UP.items.length && UP.items.every(it => it.state !== "queued")) upReset();
  const rows = document.createDocumentFragment();             // one layout for the whole pick, not one per file
  for (const { file, sub } of entries) {
    if (file.name.startsWith(".")) continue;                   // .DS_Store and friends
    const it = { file, sub, state: "queued", loaded: 0, res: null, err: "", row: el("div", "up-row") };
    UP.items.push(it);
    upRow(it);
    rows.append(it.row);
  }
  upList.append(rows);
  upDraw();
}

$("#up-files").addEventListener("change", e => { upAddAll([...e.target.files].map(file => ({ file, sub: "" }))); e.target.value = ""; });
$("#up-folder").addEventListener("change", e => {
  upAddAll([...e.target.files].map(file => ({ file, sub: (file.webkitRelativePath || "").split("/").slice(0, -1).join("/") })));
  e.target.value = "";
});

async function upWalk(entry, sub, out) {
  if (entry.isFile) {
    out.push({ file: await new Promise((ok, bad) => entry.file(ok, bad)), sub });
  } else if (entry.isDirectory && !entry.name.startsWith(".")) {
    const reader = entry.createReader(), here = sub ? `${sub}/${entry.name}` : entry.name;
    for (;;) {                                                 // readEntries hands them out in pieces
      const batch = await new Promise((ok, bad) => reader.readEntries(ok, bad));
      if (!batch.length) break;
      for (const e of batch) await upWalk(e, here, out);
    }
  }
}

const upDrop = $("#up-drop");
upDrop.addEventListener("dragover", e => { e.preventDefault(); e.stopPropagation(); upDrop.classList.add("on"); });
upDrop.addEventListener("dragleave", () => upDrop.classList.remove("on"));
upDrop.addEventListener("drop", async e => {
  e.preventDefault(); e.stopPropagation();
  upDrop.classList.remove("on");
  const entries = [...e.dataTransfer.items].map(i => i.webkitGetAsEntry?.()).filter(Boolean);
  const out = [];
  try { for (const en of entries) await upWalk(en, "", out); }
  catch (err) { toast(`Couldn't read what was dropped: ${err.message}`); }
  if (!entries.length) for (const file of e.dataTransfer.files) out.push({ file, sub: "" });
  upAddAll(out);
});
// Files dropped anywhere else on the page while the window is open must not make the browser open them.
for (const t of ["dragover", "drop"]) UP.el.addEventListener(t, e => { if (e.dataTransfer?.types.includes("Files")) e.preventDefault(); });

/* ---------- drawing ---------- */
const UP_LABEL = { queued: "Waiting", unpacking: "Unpacking…", uploading: "", uploaded: "Uploaded", duplicate: "Already in the library",
                   trash: "In the Trash", refused: "Refused", error: "Failed", restored: "Restored from the Trash",
                   cancelled: "Not sent" };

function upRow(it) {
  if (UP.mode === "run" && it.state === "uploading") return;   // per-file rows are hidden during the run
  const r = it.row, name = it.sub ? `${it.sub}/${it.file.name}` : it.file.name;
  r.className = `up-row ${it.state}`;
  const state = el("span", "up-state", it.state === "uploading" ? `${Math.round(100 * it.loaded / (it.file.size || 1))}%` : UP_LABEL[it.state]);
  if (it.err) state.title = it.err;
  const bits = [el("span", "up-name", name), el("small", null, fmtBytes(it.file.size)), state];
  if (it.state === "uploading") { const b = el("span", "up-mini"); b.append(el("i")); b.firstChild.style.transform = `scaleX(${Math.min(1, it.loaded / (it.file.size || 1))})`; bits.push(b); }
  if (it.state === "refused" || it.state === "error") bits.push(el("small", "up-err", it.err));
  if (it.state === "duplicate" && it.res?.existing_path) {
    const a = el("a", null, "See it");
    a.href = folderHref(it.res.existing_path.slice(0, it.res.existing_path.lastIndexOf("/")));
    a.title = upShort(it.res.existing_path);
    a.onclick = () => { UP.el.hidden = true; };
    bits.push(a);
  }
  if (it.state === "trash" && UP.phone) bits.push(el("small", null, "restore it on the computer"));
  else if (it.state === "trash" && it.res?.trash_batch) {
    const b = el("button", "mx-btn small", "Restore");
    b.title = "Put the copy from the Trash back where it was";
    b.onclick = async () => {
      try { await post("/api/restore", { batch: it.res.trash_batch, ids: [it.res.id] }); it.state = "restored"; upRow(it); upDraw(); }
      catch (e) { toast(`Couldn't restore: ${e.message}`); }
    };
    bits.push(b);
  }
  r.replaceChildren(...bits);
}

function upDraw() {
  if (UP.mode === "run" && UP.el.hidden && UP.imp) return upSteps();
  const n = s => UP.items.filter(it => it.state === s).length;
  const total = UP.items.reduce((a, it) => a + it.file.size, 0);
  const sent = UP.items.reduce((a, it) => a + upSent(it), 0);
  $("#up-total").textContent = UP.items.length ? `${fmtN(UP.items.length)} file${UP.items.length > 1 ? "s" : ""} · ${fmtBytes(total)}` : "";
  const bar = $("#up-bar");
  bar.hidden = !UP.active && !UP.items.some(it => it.state !== "queued");
  bar.firstChild.style.transform = `scaleX(${total ? Math.min(1, sent / total) : 0})`;
  const go = $("[data-act=go]", UP.el);
  go.disabled = UP.active || !n("queued");
  go.textContent = UP.active ? "Uploading…" : n("queued") ? `Upload ${fmtN(n("queued"))}` : "Upload";
  const parts = [[n("uploaded"), "uploaded"], [n("duplicate"), "already in the library"], [n("trash") + n("restored"), "in the Trash"],
                 [n("refused") + n("error"), "refused"], [n("cancelled"), "not sent"]].filter(([k]) => k).map(([k, w]) => `${fmtN(k)} ${w}`);
  $("#up-sum").textContent = parts.join(" · ");
  $("#up-note").hidden = UP.items.length > 0 && !((UP.phone || document.body.classList.contains("mobile")) && UP.mode === "run");   // the phone: keep the screen on
  if (UP.mode === "run" && UP.imp) upSteps();
  else if (UP.mode === "done" && UP.imp) { upSummary(); upRing(); }
}

// Progress events come many times a second per file: redraw the changed rows and the totals once a frame.
const upDirty = new Set();
let upFrame = 0;
function upSoon(it) {
  upDirty.add(it);
  upFrame ||= requestAnimationFrame(() => {
    upFrame = 0;
    for (const x of upDirty) if (x.state === "uploading") upRow(x);
    upDirty.clear();
    upDraw();
  });
}

/* ---------- sending ---------- */
function upId() {                                    // per file; crypto.randomUUID needs https, which the phone page isn't
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  return Array.from(b, x => x.toString(16).padStart(2, "0")).join("");
}

function upSend(it, dir, body = it.file, meta = {}, offset = 0) {   // resumable: bytes offset.. of body (P3.7)
  return new Promise(resolve => {
    const q = new URLSearchParams({ dest: dir, name: it.file.name, upload_id: it.uid, size: String(body.size), offset: String(offset) });
    const mtime = meta.taken || it.file.lastModified;
    if (mtime) q.set("mtime", String(mtime));
    if (meta.taken) q.set("taken", String(meta.taken));
    if (meta.lat !== undefined) { q.set("lat", String(meta.lat)); q.set("lon", String(meta.lon)); }
    if (UP.confirm) q.set("confirm", UP.confirm);
    const x = new XMLHttpRequest();
    UP.xhrs.add(x);
    // Inactivity, not total transfer duration: a large video may legitimately take minutes.
    let timer, stalled = false;
    const watch = () => {
      clearTimeout(timer);
      timer = setTimeout(() => { stalled = true; x.abort(); }, 90000);
    };
    const done = r => { clearTimeout(timer); UP.xhrs.delete(x); resolve(r); };
    x.open("POST", `/api/upload?${q}`);
    x.setRequestHeader("X-Photolib-Upload", "1");
    x.upload.onprogress = e => { watch(); it.loaded = offset + e.loaded; upSoon(it); };
    x.onload = () => {
      let j;
      try { j = JSON.parse(x.responseText); } catch { j = { error: x.responseText || `HTTP ${x.status}` }; }
      done({ status: x.status, j });
    };
    x.onerror = () => done({ status: 0, j: { error: "the connection to the app was lost" } });
    x.onabort = () => done({ status: 0, aborted: !stalled, j: { error: stalled ? "upload stalled" : "cancelled" } });
    watch();
    x.send(offset ? body.slice(offset) : body);
  });
}

async function upResume(it, dir) {                   // bytes of it.uid already on the app, or null if it can't say
  try {
    const r = await fetch(`/api/upload/status?${new URLSearchParams({ dest: dir, upload_id: it.uid })}`,
      { method: "POST", headers: { "X-Photolib-Upload": "1" }, signal: vcTimeout(12000) });
    const j = await r.json();
    return r.ok && typeof j.offset === "number" ? j.offset : null;
  } catch { return null; }
}

const UP_TRIES = 8;                                  // a lost connection is retried this many times, resuming each time

async function upSendResumable(it, dir, body, meta) {
  it.uid ||= upId();
  let offset = 0, res;
  for (let tries = 1; ; tries++) {
    res = await upSend(it, dir, body, meta, offset);
    const retry = !res.aborted && !UP.cancelled && !UP.stop && tries < UP_TRIES &&
      (res.status === 0 || (res.status === 409 && !res.j.confirm));   // lost, or the old request is still ending
    if (!retry) return res;
    if (typeof res.j.offset === "number") { offset = res.j.offset; continue; }   // the app said where to go on
    it.err = "connection lost, resuming…";
    upRow(it);
    await new Promise(r => setTimeout(r, Math.min(1500 * tries, 10000)));
    if (UP.cancelled || UP.stop) return { status: 0, aborted: true, j: { error: "cancelled" } };
    const have = await upResume(it, dir);
    if (have !== null) offset = Math.min(have, body.size - 1);   // the last byte always comes in a request
    it.err = "";
  }
}

function upDir(dest, sub) {                          // make dest/sub (one level at a time), once per run
  if (!sub) return Promise.resolve(dest);
  if (!UP.dirs.has(sub)) {
    const i = sub.lastIndexOf("/");
    UP.dirs.set(sub, upDir(dest, i < 0 ? "" : sub.slice(0, i))
      .then(parent => post("/api/mkdir", { parent, name: i < 0 ? sub : sub.slice(i + 1) }))
      .then(r => r.path));
  }
  return UP.dirs.get(sub);
}

async function upFolders() {                         // the folder list, fetched again after it was cleared
  if (!FOLDERS) FOLDERS = await (await fetch("/api/folders", { signal: vcTimeout(30000) })).json();
  return FOLDERS;
}

async function upStart() {
  const dest = UP.phone ? UP_INBOX : upFull(upDestIn.value);
  if (dest !== UP_INBOX) {
    try { await upFolders(); }
    catch { return toast("Couldn't check the destination. Try Upload again."); }
  }
  if (!(dest === UP_INBOX || FOLDERS?.[dest] || dest === ROOT_DIR))
    return toast(`There is no folder “${upShort(dest)}”. Pick one from the list, or make it with New folder…`);
  const top = dest.split("/")[1];
  if (UP.handmade.includes(top)) {
    const ok = await ask(`Upload into “${top}”?`, `<b>${esc(top)}</b> is a folder you organised by hand. ` +
      `The files will be added to <code>${esc(upShort(dest))}</code>.`, "Upload there");
    if (!ok) return;
    UP.confirm = top;
  }
  let st = null;
  try { st = (await (await fetch("/api/upload/progress", { signal: vcTimeout(12000) })).json()).import; } catch { /* the uploads will say so */ }
  UP.imp = { base: st?.batches || 0, seen: st?.batches || 0, stages: st?.stages?.length ? st.stages : ["optimise"], stage: "", sd: 0, st: 0, max: {},
             live: 0, events: 0, organised: 0, auto: false, error: "", lost: false, detail: "",
             settledBase: st?.settled || 0, settled: 0, finishedBase: st?.finished || 0, finished: 0,
             finishing: false, dirty: 0, batch: 0, running: false, pending: 0, known: st?.stages?.length ? st.stages : ["optimise"] };
  UP.active = true; UP.stop = false; UP.cancelled = false; UP.pct = 0;
  UP.title = UP.title || $("#up-title").textContent;
  $("#up-title").textContent = "Uploading";
  upMode("run");
  if (UP.handheld) vcWarmLists();
  UP.el.hidden = true;                               // fold away: keep browsing while it runs
  upRing();
  upDraw();
  const queue = UP.items.filter(it => it.state === "queued");
  const worker = async () => {
    while (queue.length && !UP.stop) {
      const it = queue.shift();
      let dir;
      try { dir = await upDir(dest, it.sub); }
      catch (e) { it.state = "error"; it.err = `couldn't make its folder: ${e.message}`; upRow(it); upDraw(); continue; }
      if (UP.stop) { it.state = "cancelled"; upRow(it); continue; }
      let body = it.file, meta = {};
      if (it.file.zentry) {                                      // from a zip: unpack it now, one at a time per worker
        it.state = "unpacking"; upRow(it); upDraw();
        try {
          body = await unzipBlob(it.file.zentry);
          if (it.file.json) try { meta = await upTakeoutMeta(it.file.json); it.takeout = !!meta.taken; } catch { /* no date then */ }
        } catch (e) { it.state = "error"; it.err = `couldn't unpack it: ${e.message}`; upRow(it); upDraw(); continue; }
        if (UP.stop) { it.state = "cancelled"; upRow(it); continue; }
      }
      it.state = "uploading"; upRow(it);
      const { status, j, aborted } = await upSendResumable(it, dir, body, meta);
      if (aborted || (UP.cancelled && status !== 200)) it.state = "cancelled", it.loaded = 0, it.err = "";
      else if (status === 200) it.res = j, it.state = j.status === "uploaded" ? "uploaded" : j.in_trash ? "trash" : "duplicate";
      else {
        it.state = status && status !== 500 ? "refused" : "error";
        it.err = j.error || `HTTP ${status}`;
        if (status === 507) UP.stop = true;                     // the SSD is full: stop here
      }
      upRow(it); upDraw();
    }
  };
  const sending = Promise.all(Array.from({ length: UP.phone || UP.handheld ? 2 : 6 }, worker));   // a phone: 2, its Wi-Fi stays busy between files
  const tracking = upTrack(sending);                 // the import queue starts while later files still go up
  await sending;
  for (const it of UP.items) if (it.state === "queued") it.state = "cancelled", upRow(it);
  const stopped = UP.items.some(it => it.state === "cancelled");
  UP.active = false;
  FOLDERS = null;
  const done = UP.items.filter(it => it.state === "uploaded").length;
  if (done) { upDraw(); await tracking; }
  else UP.imp.stages = [];                           // nothing new: no optimising or indexing to show
  UP.imp.stage = "end";
  upDraw();
  $("#up-title").textContent = stopped ? "Upload stopped" : "Upload finished";
  upMode("done");
  upDraw();
  if (done) { vcClear(); load(); pollStatus(); }
  const tap = document.body.classList.contains("mobile") ? "Tap" : "Click";
  if (stopped) toast(`Upload stopped · ${fmtN(done)} uploaded, ${fmtN(UP.items.filter(it => it.state === "cancelled").length)} not sent. ${tap} ! for the summary`);
  else if (UP.el.hidden) toast(done ? `Uploaded ${fmtN(done)}. ${tap} ✓ for the summary` : `Upload finished. ${tap} ✓ for the summary`);
}

async function upTrack(sending) {                    // follow the import queue until every file sent here is processed
  const I = UP.imp;
  let sent = false, fails = 0, wait = 800;
  sending.then(() => { sent = true; });
  const t0 = Date.now();
  while (Date.now() - t0 < 3600e3) {                 // ~1 hour at most
    await new Promise(r => setTimeout(r, wait));
    let s;
    try {
      const r = await fetch("/api/upload/progress", { signal: vcTimeout(12000) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      s = (await r.json()).import;
    } catch {                                        // one missed poll is not the end: back off and try again
      fails++;
      wait = Math.min(8000, 800 * 2 ** Math.min(fails, 4));
      if (fails >= 4 && !I.lost) { I.lost = true; if (UP.mode === "run") upDraw(); }
      if (fails >= 40) { I.error = "Lost the connection to the app before the new files were processed"; return; }
      continue;
    }
    fails = 0; wait = 800; I.lost = false;
    if (!s) return;
    if (s.batches > I.seen) {
      I.seen = s.batches;
      if (s.last) {
        I.live += s.last.live || 0; I.events += s.last.events || 0; I.organised += s.last.organised || 0;
        I.auto ||= "organised" in s.last;
      }
      if (s.error) I.error = s.error;                // kept for the run: a later clean batch doesn't hide it
    }
    Object.assign(I, { running: !!s.running, pending: s.pending || 0, batch: s.batch || 0, dirty: s.dirty || 0,
                       finishing: !!s.finishing, detail: s.stage_detail || "",
                       settled: Math.max(0, (s.settled || 0) - I.settledBase),
                       finished: Math.max(0, (s.finished || 0) - I.finishedBase) });
    if (s.running || s.pending || s.dirty) I.stages = s.running ? s.stages : I.stages.length ? I.stages : I.known;
    if (s.running) Object.assign(I, { stage: s.stage, sd: s.stage_done, st: s.stage_total });
    if (sent) {
      const want = UP.items.filter(it => it.state === "uploaded").length;
      if (!want) return;
      if (!s.pending && !s.running && !s.dirty && (s.settled === undefined ? s.batches > I.base : I.settled >= want)) return;
    }
    if (UP.mode === "run") upDraw();
  }
  I.error ||= "The new files were still being processed after an hour";
}

UP.el.addEventListener("click", async e => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "files") $("#up-files").click();
  else if (act === "folder") $("#up-folder").click();
  else if (act === "go" && !UP.starting && UP.mode === "setup") {
    UP.starting = true;
    upStart().finally(() => { UP.starting = false; });
  }
  else if (act === "min") upHide();
  else if (act === "dismiss") upDismiss();
  else if (act === "stop") {
    if (await ask("Cancel the remaining files?", "Files already uploaded stay and are still optimised. The rest are not sent.", "Cancel remaining")) upCancel();
  }
  else if (act === "close" || e.target === UP.el) {
    if (UP.mode !== "setup") return upHide();
    await upClose(); if (UP.el.hidden && !UP.active) load();
  }
  else if (act === "mkdir") {
    const parent = upFull(upDestIn.value);
    await upFolders();
    if (!FOLDERS?.[parent] && parent !== ROOT_DIR && parent !== UP_INBOX) return toast("Pick an existing folder first, then make one inside it");
    askText({ title: "New folder", label: `Name (inside ${upShort(parent)})`, value: "", ok: "Make folder",
              run: async v => {
                const r = await post("/api/mkdir", { parent, name: v });
                FOLDERS = await (await fetch("/api/folders")).json();
                FOLDERS[r.path] = FOLDERS[r.path] || { n: 0 };         // empty folders aren't listed: still a valid target
                upDestIn.value = upShort(r.path);
              } });
  }
});
upBtn.addEventListener("click", () => UP.mode !== "setup" && !UP.el.hidden ? upHide() : upOpen());
// The popover doesn't block the page: a press anywhere else folds it back into the ring (or ends the summary).
document.addEventListener("pointerdown", e => {
  if (UP.mode === "setup" || UP.el.hidden || !$("#confirm").hidden || !$("#asker").hidden) return;
  if (e.target.closest?.(".up-dialog, #upload")) return;
  upHide();
}, true);
window.addEventListener("beforeunload", e => { if (UP.active) e.preventDefault(); });

/* The window owns the keyboard while it is open (window capture runs before organize.js's document listener),
   except when a confirm or name dialog is open on top of it. */
window.addEventListener("keydown", e => {
  if (UP.el.hidden || !$("#confirm").hidden || !$("#asker").hidden) return;
  if (UP.mode !== "setup") {                         // the popover: Esc folds it away, other keys reach the page
    if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); upHide(); }
    return;
  }
  if (e.key === "Escape") { e.preventDefault(); upClose(); }
  if (!e.target.closest?.("input")) e.stopImmediatePropagation();
  else e.stopPropagation();
}, true);
