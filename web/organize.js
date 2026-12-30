"use strict";
/* Selection + moving originals between folders.
   Uses globals from photos.js: S, SEL, LB, FOLDERS, ROOT_DIR, curFolder, curKey, route(),
   drawFolder(), buildSections(), relayout(), render(), setTile(), closeLB(), ghostAt(), $, el, fmtN. */

/* ---------- selection ---------- */
let selAnchor = null;

function toggleSelect(i, range) {
  const id = S.D.id[i];
  if (FSEL.size) { FSEL.clear(); folderSelAnchor = null; }   // photos or folders, never both
  if (range && selAnchor != null) {
    const [a, b] = selAnchor < i ? [selAnchor, i] : [i, selAnchor];
    for (let j = a; j <= b; j++) SEL.add(S.D.id[j]);
  } else if (SEL.has(id)) SEL.delete(id);
  else SEL.add(id);
  selAnchor = i;
  selChanged();
}

function selectSection(s) {
  FSEL.clear();
  let all = true;
  for (let j = s.start; j < s.end && all; j++) all = SEL.has(S.D.id[j]);
  for (let j = s.start; j < s.end; j++) all ? SEL.delete(S.D.id[j]) : SEL.add(S.D.id[j]);
  selChanged();
}

// In Organised and Memories nothing on disk moves (Memories is strictly read only).
const readOnly = () => S.view === "organised" || S.view === "memories";

function selectAll() {
  for (const id of S.D.id) SEL.add(id);
  selChanged();
}

function clearSel() {
  SEL.clear();
  FSEL.clear();
  selAnchor = folderSelAnchor = null;
  selChanged();
}

function selChanged() {
  document.body.classList.toggle("selecting", SEL.size > 0);
  document.body.classList.toggle("selecting-folders", FSEL.size > 0);
  $("#selbar").hidden = SEL.size === 0 && FSEL.size === 0;
  $("#selbar .n").textContent = FSEL.size ? `${fmtN(FSEL.size)} folder${FSEL.size > 1 ? "s" : ""} selected` : `${fmtN(SEL.size)} selected`;
  for (const c of document.querySelectorAll("#fold .fcard")) c.classList.toggle("sel", FSEL.has(c.dataset.path));
  if (typeof recentSelSync === "function") recentSelSync();   // the Recently added strip (recent.js)
  if (!S.D) return;
  for (const t of space.querySelectorAll(".tile")) t.classList.toggle("sel", SEL.has(S.D.id[+t.dataset.i]));
  for (const h of space.querySelectorAll(".head")) {
    const s = h._s;
    let all = SEL.size > 0;
    for (let j = s.start; j < s.end && all; j++) all = SEL.has(S.D.id[j]);
    h.classList.toggle("sel", all);
  }
  if (typeof mSelSync === "function") mSelSync();          // the phone's compact bar (mobile.js)
}

/* ---------- selecting folders (Folders view): the same gestures as photos, then Move to… or drag ---------- */
// Library root, Inbox and organised/ stay where they are (as with Delete folder).
const folderMovable = p => folderDeletable(p);
let folderSelAnchor = null;
const movableCards = () => [...document.querySelectorAll("#fold .fcard")].filter(c => c.querySelector(".chk"));

function toggleFolder(path, range) {
  if (SEL.size) { SEL.clear(); selAnchor = null; }
  const cards = movableCards().map(c => c.dataset.path);
  const a = cards.indexOf(folderSelAnchor), b = cards.indexOf(path);
  if (range && a >= 0 && b >= 0) for (let j = Math.min(a, b); j <= Math.max(a, b); j++) FSEL.add(cards[j]);
  else if (FSEL.has(path)) FSEL.delete(path);
  else FSEL.add(path);
  folderSelAnchor = path;
  selChanged();
}

function selectAllFolders() {
  if (SEL.size) { SEL.clear(); selAnchor = null; }
  for (const c of movableCards()) FSEL.add(c.dataset.path);
  selChanged();
}

/* A click on a folder card (photos.js asks first): the checkmark, or any click while folders are selected,
   or with Shift / ⌘ / Ctrl, selects instead of opening. Returns true when it handled the click. */
function folderClick(e, card) {
  if (S.view !== "folders" || !card.querySelector(".chk")) return false;
  if (!(e.target.closest(".chk") || FSEL.size || e.shiftKey || e.metaKey || e.ctrlKey)) return false;
  e.preventDefault(); e.stopPropagation();
  toggleFolder(card.dataset.path, e.shiftKey);
  return true;
}

$("#selbar").addEventListener("click", e => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (FSEL.size && act === "move") return openPicker([], false, [...FSEL]);
  if (FSEL.size && act === "all") return selectAllFolders();
  if (FSEL.size && act === "delete") return deleteFolders([...FSEL]);
  if (act === "clear") clearSel();
  else if (act === "all") selectAll();
  else if (act === "albumadd") openAlbPicker([...SEL]);
  else if (act === "albumrem") albRemoveSelected([...SEL]);
  else if (act === "albstart" || act === "albend") albMoveSelected([...SEL], act === "albstart");
  else if (act === "export") openExporter([...SEL]);
  else if (act === "selfav") openMenu(e.target.closest("[data-act]"), [
    { label: "Favourite", icon: "heart", run: () => rateSelected({ favourite: true }) },
    { label: "Not a favourite", run: () => rateSelected({ favourite: false }) }], { title: "Favourite" });
  else if (act === "selstar") openMenu(e.target.closest("[data-act]"), [5, 4, 3, 2, 1, 0].map(n => (
    { label: n ? "★".repeat(n) + "☆".repeat(5 - n) : "No stars", run: () => rateSelected({ rating: n }) })), { title: "Stars" });
  else if (act === "selrotate") openMenu(e.target.closest("[data-act]"), [
    { label: "Rotate right", icon: "rotate-right", run: () => rotateSelected(90) },
    { label: "Rotate left", icon: "rotate-left", run: () => rotateSelected(-90) }], { title: "Rotate" });
  else if (act === "move") openPicker([...SEL]);
  else if (act === "delete") trashIds([...SEL]);
  else if (act === "restore") restoreIds([...SEL]);
  else if (act === "orgmove") orgPickMove([...SEL]);
  else if (act === "orgout") orgLeaveOut([...SEL]);
  else if (act === "dupetrash") trashIds([...SEL]);
  else if (act === "dateaccept") orgDates("accept", [...SEL]);
  else if (act === "dateset") orgSetDate([...SEL]);
  else if (act === "datereset") orgDates("reset", [...SEL]);
});

/* ---------- batch favourite / stars / rotate (P1.2) ---------- */
const RATE_MAX = 2000, ROTATE_MAX = 50;                 // as server.py
async function rateSelected(patch) {
  const ids = [...SEL];
  if (ids.length > RATE_MAX) return toast(`Select at most ${fmtN(RATE_MAX)} items to rate at once`);
  try {
    await post("/api/rate", Object.assign({ ids }, patch));
  } catch (e) { return toast(`Couldn't save: ${e.message}`); }
  const hs = new Set(ids.map(id => S.D.h[S.D.id.indexOf(id)]));   // duplicates follow on the server: here too
  S.D.h.forEach((h, i) => {
    if (!hs.has(h)) return;
    if (patch.favourite !== undefined && S.D.f) S.D.f[i] = patch.favourite ? 1 : 0;
    if (patch.rating !== undefined && S.D.r) S.D.r[i] = patch.rating;
    const t = space.querySelector(`.tile[data-i="${i}"]`);
    if (t && patch.favourite !== undefined) t.classList.toggle("fav", !!patch.favourite);
  });
  toast(patch.favourite !== undefined ? `${fmtN(ids.length)} ${patch.favourite ? "added to" : "removed from"} Favourites`
    : `${fmtN(ids.length)} rated ${patch.rating ? "★".repeat(patch.rating) : "no stars"}`);
  if (S.view === "favourites" && patch.favourite === false) load();
}
async function rotateSelected(delta) {
  const ids = [...SEL];
  if (ids.length > ROTATE_MAX) return toast(`Select at most ${ROTATE_MAX} photos to rotate at once`);
  let j;
  try {
    toast(`Rotating ${fmtN(ids.length)}…`);
    j = await post("/api/rotate", { ids, delta });
  } catch (e) { return toast(`Couldn't rotate: ${e.message}`); }
  for (const it of j.items) {
    const h = S.D.h[S.D.id.indexOf(it.id)];
    imgBust.set(h, Date.now());
    S.D.h.forEach((hh, i) => {
      if (hh !== h) return;
      if (S.D.ro) S.D.ro[i] = it.rotation;
      if (S.D.ok) S.D.ok[i] = 1;
      const t = space.querySelector(`.tile[data-i="${i}"]`);
      if (t) setTile(t, i);
    });
  }
  const skip = j.skipped_videos ? ` · ${fmtN(j.skipped_videos)} video${j.skipped_videos > 1 ? "s" : ""} skipped` : "";
  const bad = j.failed.length ? ` · ${fmtN(j.failed.length)} failed` : "";
  toast(`Rotated ${fmtN(j.items.length)}${skip}${bad}`);
}

/* ---------- API ---------- */
async function post(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok || j.error) throw Object.assign(new Error(j.error || `HTTP ${r.status}`), { body: j });
  if (url.startsWith("/api/people/")) stRefreshPeople();
  return j;
}

const shortPath = p => p === ROOT_DIR ? "Folders" : p.slice(ROOT_DIR.length + 1).split("/").join(" › ");
const lastName = p => p === ROOT_DIR ? "Folders" : p.split("/").pop();

/* ---------- toast with Undo ---------- */
let toastTimer = 0;
function toast(msg, actionLabel, action) {
  const t = $("#toast");
  t.replaceChildren(el("span", null, msg));
  if (actionLabel) {
    const b = el("button", null, actionLabel);
    b.onclick = () => { hideToast(); action(); };
    t.append(b);
  }
  t.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, 8000);
}
function hideToast() { $("#toast").classList.remove("on"); }

/* ---------- move / undo ---------- */
let lastBatch = null, lastVerb = "Moved back";

async function moveTo(ids, dest) {
  if (!ids.length || readOnly()) return;
  if (S.view === "folders" && dest === curFolder) return toast("Already in this folder");
  let res;
  try {
    res = await moveShow({ request: () => post("/api/move", { ids, dest }), lifted: trashLift(ids, "mfx-gone"), ids,
                           total: ids.length, from: moveFromLabel(ids), to: lastName(dest), after: afterChange });
  } catch (e) {
    return toast(`Couldn't move: ${e.message}`);
  }
  lastBatch = res.batch; lastVerb = "Moved back";
  rememberDest(dest);
  const gone = await tidyEmptied(res);
  let msg = `Moved ${fmtN(res.moved)} to ${lastName(dest)}`;
  if (res.renamed.length) msg += ` (${res.renamed.length} renamed to avoid a name clash)`;
  if (res.failed.length) msg += ` · ${res.failed.length} couldn't be moved`;
  toast(msg + goneNote(gone), "Undo", () => undoMove(res.batch));
}

async function undoMove(batch = lastBatch, verb = lastVerb) {
  if (!batch) return;
  try {
    const r = await post("/api/undo", { batch });
    if (batch === lastBatch) lastBatch = null;
    // Inside a folder the undo took away (a new trip folder you opened, then ⌘Z): up to the nearest one left.
    FOLDERS = await (await fetch("/api/folders")).json();
    const at = route();
    if (at.view === "folders" && !FOLDERS[at.folder]) {
      let up = at.folder;
      while (up.includes("/") && !FOLDERS[up]) up = up.slice(0, up.lastIndexOf("/"));
      location.hash = folderHref(up);
    } else await reloadView();
    toast(r.failed.length ? `Undone, but ${r.failed.length} file(s) couldn't go back`
          : !r.undone && r.folders ? `Folder ${verb.toLowerCase()}` : `${verb} ${fmtN(r.undone)}`);
  } catch (e) {
    toast(`Couldn't undo: ${e.message}`);
  }
}

let reloadSeq = 0;
async function reloadView() {
  // Re-fetch the current view in place, keeping the scroll anchor. The newest call wins; a navigation meanwhile
  // (another load()) wins over all of them.
  const r = route(), key = curKey, seq = ++reloadSeq, ls = loadSeq;
  const [F, D] = await Promise.all([fetch("/api/folders").then(x => x.json()), fetchData(r)]);
  if (key !== curKey || seq !== reloadSeq || ls !== loadSeq) return;
  FOLDERS = F;
  if (r.view === "folders") drawFolder(r.folder, D.id.length);
  S.rawD = D;
  const FD = typeof filterData === "function" ? filterData(D) : D;
  $("#count").textContent = typeof hasFilter === "function" && hasFilter() && r.view !== "trash" && r.view !== "organised"
    ? `${fmtN(FD.id.length)} of ${fmtN(D.id.length)} items`
    : countLabel(r, FD);
  S.D = FD;
  S.n = FD.id.length;
  emptyState(r, D);
  $("#empty").hidden = S.n > 0 || (["folders", "organised", "vaults"].includes(r.view) || HUB_PAGE(r.view))
    || (r.view === "albums" && !r.albumId) || (r.view === "people" && !r.personId) || r.view === "memories";
  buildSections();
  relayout();
  if (typeof recentFetch === "function" && r.view === "photos") recentFetch();   // Hide / Delete / Move: the strip too
}

/* Runs the moment a move / trash request resolves, while its show is still closing: the grid reflows behind
   the overlay (no hole, no freeze after the fade), then the hidden tiles are released. */
async function afterChange() {
  SEL.clear(); selAnchor = null; selChanged();
  if (!LB.el.hidden) closeLB(true);
  try { await reloadView(); }
  finally { trashUnhide(); mfxUnhide(); }
}

/* Visible tiles of `ids` as lifted ghosts [[ghost, rect]] (trashShow and moveShow fly them). */
function liftIds(ids) {
  const vr = scroller.getBoundingClientRect(), out = [];
  for (const t of space.querySelectorAll(".tile")) {
    if (!ids.has(S.D.id[+t.dataset.i])) continue;
    const b = t.getBoundingClientRect();
    if (b.bottom < vr.top || b.top > vr.bottom) continue;
    out.push([ghostAt(b, t.querySelector("img")?.getAttribute("src")), b]);
    if (out.length >= 80) break;
  }
  return out;
}

/* ---------- trash: delete = journaled move into .photolib-trash, never a real delete ---------- */
const CF = { el: $("#confirm"), resolve: null };
function ask(title, html, yes, no = "Cancel") {
  // Small modal; resolves true/false. Enter = yes, Esc = no (keyboard handled below).
  $("#cf-title").textContent = title;
  $("[data-act=no]", CF.el).textContent = no;
  $(".cf-msg", CF.el).innerHTML = html;
  $("[data-act=yes]", CF.el).textContent = yes;
  CF.el.hidden = false;
  $("[data-act=yes]", CF.el).focus();
  return new Promise(r => { CF.resolve = r; });
}
function answer(v) {
  if (CF.el.hidden) return;
  CF.el.hidden = true;
  CF.resolve?.(v);
  CF.resolve = null;
}
CF.el.addEventListener("click", e => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "yes") answer(true);
  else if (act === "no" || e.target === CF.el) answer(false);
});
/* After a move or trash: dump folders it emptied are already gone (r.folders_removed); your own folders it
   emptied (r.empty_own) are asked about. Returns every removed folder; the batch's Undo brings them all back. */
async function tidyEmptied(r) {
  const gone = [...(r.folders_removed || [])], own = r.empty_own || [];
  if (own.length) {
    const one = own.length === 1;
    const ok = await ask(one ? `Remove the empty folder “${lastName(own[0])}”?` : `Remove ${own.length} empty folders?`,
      `Nothing is left in ${own.map(p => `<b>${esc(shortPath(p))}</b>`).join(", ")}. ` +
      `${one ? "It is a folder" : "They are folders"} you made, so it's your call: remove ${one ? "it" : "them"}, or keep ${one ? "it" : "them"} empty.` +
      `<p>Undo brings ${one ? "it" : "them"} back with the photos.</p>`, "Remove", "Keep");
    if (ok) {
      try { gone.push(...(await post("/api/folders/remove-empty", { batch: r.batch, paths: own })).removed); }
      catch (e) { toast(`Couldn't remove the folder: ${e.message}`); }
    }
  }
  // Called once the grid has already reflowed (afterChange), so the question sits over a clean page.
  // Looking at a folder that is gone: go to the nearest one still there and wait for it; else redraw the cards.
  const r2 = route();
  if (r2.view === "folders" && gone.some(g => r2.folder === g || r2.folder.startsWith(g + "/"))) {
    let up = r2.folder;
    while (gone.some(g => up === g || up.startsWith(g + "/"))) up = up.slice(0, up.lastIndexOf("/"));
    FOLDERS = null;
    await goHash(folderHref(up));
  } else if (gone.length && r2.view !== "organised") await reloadView();
  return gone;
}
const goneNote = g => g.length ? ` · removed empty folder${g.length > 1 ? "s" : ""} ${g.map(lastName).join(", ")}` : "";

const esc = s => s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

async function trashIds(ids, confirm = []) {
  if (ids.length && route().mode === "dupes") return orgDupesTrash(ids);   // spare dump copies (organised.js)
  if (ids.length && route().mode === "similar") return orgSimilarTrash(ids);   // similar shots (organised.js)
  if (ids.length && S.view === "organised") return orgTrash(ids);            // anything else in organised (organised.js)
  if (!ids.length || S.view === "trash" || readOnly()) return;
  let res;
  try {
    await post("/api/trash", { ids, confirm, preview: true });   // hand-made folders get asked before the show
  } catch (e) {
    const folders = e.body?.confirm;
    if (!folders) return toast(`Couldn't delete: ${e.message}`);
    // Hand-made folders: say which one, and ask again.
    const names = folders.map(f => `<b>${esc(f)}</b>`).join(", ");
    const ok = await ask(`Delete from ${folders.length > 1 ? "your own folders" : `“${folders[0]}”`}?`,
      `${names} ${folders.length > 1 ? "are folders" : "is a folder"} you organised by hand. ` +
      `The selected photos will go to the Trash, and you can restore them from there.`, "Move to Trash");
    return ok ? trashIds(ids, folders) : undefined;
  }
  try { res = await trashShow(ids, () => post("/api/trash", { ids, confirm }), trashLift(ids), { after: afterChange }); }
  catch (e) { await reloadView(); return toast(`Couldn't delete: ${e.message}`); }
  lastBatch = res.batch; lastVerb = "Restored";
  const gone = await tidyEmptied(res);
  let msg = `Moved ${fmtN(res.trashed)} to Trash`;
  if (res.failed.length) msg += ` · ${res.failed.length} couldn't be moved`;
  toast(msg + goneNote(gone), "Undo", () => undoMove(res.batch, "Restored"));
}

/* Delete a whole folder: its photos go to the Trash as one batch and the folder (with its subfolders) is
   removed in that same batch, so Undo, or restoring the batch from the Trash, brings everything back. */
const folderDeletable = p => p !== ROOT_DIR && p !== `${ROOT_DIR}/${INBOX_DIR}` && p !== `${ROOT_DIR}/organised`;
const fdPlural = (n, w) => `${fmtN(n)} ${w}${n === 1 ? "" : "s"}`;

async function deleteFolder(path) {
  if (!folderDeletable(path)) return;
  const name = lastName(path), top = path.split("/")[1];
  let pv;
  try { pv = await post("/api/folders/delete", { path, preview: true }); }
  catch (e) { return toast(`Couldn't delete: ${e.message}`); }
  const what = [pv.photos && `${fdPlural(pv.photos, "item")} (${fmtBytes(pv.bytes)})`,
                pv.subfolders && fdPlural(pv.subfolders, "subfolder"),
                pv.others && `${fdPlural(pv.others, "other file")} (${fmtBytes(pv.other_bytes)})`].filter(Boolean);
  // Name every file that isn't a photo or video, hidden ones too, so nothing goes unseen.
  const isHidden = f => f.split("/").some(p => p.startsWith("."));
  const list = pv.others ? `<p>${pv.photos ? "Also going" : "Going"} to the Trash:</p><ul class="cf-files">` +
    pv.files.map(f => `<li>${esc(f)}${isHidden(f) ? " <small>hidden</small>" : ""}</li>`).join("") +
    (pv.others > pv.files.length ? `<li><small>…and ${fmtN(pv.others - pv.files.length)} more</small></li>` : "") +
    `</ul>` : "";
  const ok = await ask(`Delete “${name}”?`,
    (what.length ? `${esc(what.join(", "))} inside <b>${esc(name)}</b> will go to the Trash, and the folder is removed. `
                 : `<b>${esc(name)}</b> is empty. It will be removed. `) + list +
    `<p>Undo, or restoring it from the Trash, brings the photos and the folder back.</p>`, "Delete folder");
  if (!ok) return;
  // You just confirmed this folder by name, so a hand-made one needs no second question.
  const request = () => post("/api/folders/delete", { path, confirm: [top], expect: { photos: pv.photos, others: pv.others } });
  // The page answers first: step out of the folder (its contents fold into its card, as on any way out),
  // then that card lifts off the grid into the bin while the server moves the files.
  const r0 = route();
  if (r0.view === "folders" && (r0.folder === path || r0.folder.startsWith(path + "/"))) {
    history.pushState(null, "", folderHref(path.slice(0, path.lastIndexOf("/"))));   // no hashchange: we load it
    await load();
    await settle();
  }
  const card = [...document.querySelectorAll("#fold .fcard")].find(c => c.dataset.path === path);
  const lifted = card ? cardGhost(card) : folderGhost(path);
  FOLDERS_GOING.add(path);                        // any redraw meanwhile leaves it out
  card?.classList.add("fcard-going");
  let res;
  const after = async () => { FOLDERS_GOING.delete(path); await afterChange(); };   // gone from the data now (or kept)
  try { res = await trashShow([], request, lifted, { total: Math.max(1, pv.photos + pv.others), after, spill: folderThumbs([path]) }); }
  catch (e) { FOLDERS_GOING.delete(path); await reloadView(); return toast(`Couldn't delete: ${e.message}`); }
  lastBatch = res.batch; lastVerb = "Restored";
  let msg = res.removed.length ? `Deleted “${name}”` : `“${name}” couldn't be removed`;
  const moved = [res.trashed && fdPlural(res.trashed, "item"), res.others && fdPlural(res.others, "other file")].filter(Boolean);
  if (moved.length) msg += ` · ${moved.join(" and ")} moved to Trash`;
  if (res.failed.length) msg += ` · ${res.failed.length} couldn't be moved`;
  toast(msg, "Undo", () => undoMove(res.batch, "Restored"));
}

/* Delete the selected folders (Folders view, #selbar): one question for all of them, then one show; each folder is
   its own batch, and Undo brings every one back. */
async function deleteFolders(paths) {
  paths = paths.filter(folderDeletable);
  if (!paths.length) return;
  if (paths.length === 1) { clearSel(); return deleteFolder(paths[0]); }
  let pvs;
  try { pvs = await Promise.all(paths.map(path => post("/api/folders/delete", { path, preview: true }))); }
  catch (e) { return toast(`Couldn't delete: ${e.message}`); }
  const photos = pvs.reduce((a, p) => a + p.photos, 0), others = pvs.reduce((a, p) => a + p.others, 0);
  const bytes = pvs.reduce((a, p) => a + p.bytes + (p.other_bytes || 0), 0);
  const what = [photos && fdPlural(photos, "item"), others && fdPlural(others, "other file")].filter(Boolean).join(" and ");
  const ok = await ask(`Delete ${fdPlural(paths.length, "folder")}?`,
    `${paths.map(p => `<b>${esc(lastName(p))}</b>`).join(", ")} will be removed` +
    (what ? `, and ${esc(what)} (${fmtBytes(bytes)}) inside go to the Trash.` : ".") +
    `<p>Undo, or restoring them from the Trash, brings the photos and the folders back.</p>`, "Delete folders");
  if (!ok) return;
  const cards = [...document.querySelectorAll("#fold .fcard")].filter(c => paths.includes(c.dataset.path));
  const lifted = cards.flatMap(cardGhost);
  paths.forEach(p => FOLDERS_GOING.add(p));
  cards.forEach(c => c.classList.add("fcard-going"));
  const done = [], failed = [];
  const request = async () => {
    for (const [k, path] of paths.entries()) {
      try { done.push(await post("/api/folders/delete", { path, confirm: [path.split("/")[1]], expect: { photos: pvs[k].photos, others: pvs[k].others } })); }
      catch (e) { failed.push(`${lastName(path)}: ${e.message}`); }
    }
    if (!done.length) throw new Error(failed[0] || "nothing deleted");
    return done;
  };
  const after = async () => { paths.forEach(p => FOLDERS_GOING.delete(p)); FOLDERS = null; await afterChange(); };
  try { await trashShow([], request, lifted, { total: Math.max(1, photos + others), after, spill: folderThumbs(paths) }); }
  catch (e) { paths.forEach(p => FOLDERS_GOING.delete(p)); await reloadView(); return toast(`Couldn't delete: ${e.message}`); }
  const batches = done.map(r => r.batch);
  lastBatch = batches[batches.length - 1]; lastVerb = "Restored";
  const n = done.reduce((a, r) => a + r.removed.length, 0), moved = done.reduce((a, r) => a + r.trashed + r.others, 0);
  let msg = `Deleted ${fdPlural(n, "folder")}` + (moved ? ` · ${fdPlural(moved, "item")} moved to Trash` : "");
  if (failed.length) msg += ` · ${failed.length} couldn't be deleted`;
  toast(msg, "Undo", async () => { for (const b of batches.reverse()) await undoMove(b, "Restored"); });
}

// The thumbnails a deleted folder pours into the bin: its cover pool (/api/folders, up to 6 per folder), which the
// cards have already cached. Without it a folder delete showed only the card's dive, then a still bin while the
// server kept going.
const folderThumbs = paths => paths.flatMap(p => FOLDERS?.[p]?.covers || []);

// Let the motion on screen (the folder exit) finish before the next one starts; never wait long.
const settle = () => Promise.race([new Promise(r => setTimeout(r, 700)), Promise.all(document.getAnimations()
  .filter(a => a.effect?.getComputedTiming().iterations !== Infinity).map(a => a.finished.catch(() => {})))]);

// A folder card as a lifted ghost for trashShow: it covers the card at once, then dives into the bin.
function cardGhost(card) {
  const cv = card.querySelector(".cv"), b = cv.getBoundingClientRect();
  if (!b.width || b.bottom < 0 || b.top > innerHeight) return [];
  const g = ghostAt(b, cv.querySelector("img")?.getAttribute("src"));
  g.style.borderRadius = getComputedStyle(cv).borderRadius;      // looks like the card it lifts off
  return [[g, b]];
}

// A folder icon where the folder is on screen (its name in the header, or its card), as a lifted ghost for trashShow.
function folderGhost(path) {
  return folderGhostAt([...document.querySelectorAll("#fold .fcard")].find(c => c.dataset.path === path)?.querySelector(".cv")
    || $("#fold .crumbs > span"));
}
function folderGhostAt(at) {
  if (!at) return [];
  const b = at.getBoundingClientRect(), w = Math.min(96, Math.max(28, b.height * 2));
  if (!b.width || b.bottom < 0 || b.top > innerHeight) return [];
  const r = new DOMRect(b.left, b.top + b.height / 2 - w / 2, w, w);
  const ink = getComputedStyle(document.body).getPropertyValue("--accent").trim() || "#7aa2ff";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="${ink}" stroke="${ink}" stroke-width="1.2" ` +
              `stroke-linejoin="round">${ICONS.folder}</svg>`;
  const g = el("div"), img = el("img");
  img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
  g.append(img);
  return [[g, r]];
}

async function restore(batch, ids) {
  const r = await post("/api/restore", ids ? { batch, ids } : { batch });
  if (batch === lastBatch) lastBatch = null;
  return r;
}

async function restoreBatch(batch) {
  try {
    const r = await restore(batch);
    await reloadView();
    toast(r.failed.length ? `Restored ${fmtN(r.undone)}, ${r.failed.length} couldn't go back` : `Restored ${fmtN(r.undone)}`);
  } catch (e) { toast(`Couldn't restore: ${e.message}`); }
}

async function restoreIds(ids) {
  // Selection can span several deletes: one request per batch.
  const at = new Map(S.D.id.map((x, i) => [x, i])), by = new Map();
  for (const id of ids) {
    const b = S.D.batches[S.D.b[at.get(id)]]?.batch;
    if (b) by.set(b, [...(by.get(b) || []), id]);
  }
  let n = 0, bad = 0;
  try {
    for (const [b, list] of by) { const r = await restore(b, list); n += r.undone; bad += r.failed.length; }
  } catch (e) { toast(`Couldn't restore: ${e.message}`); }
  SEL.clear(); selAnchor = null; selChanged();
  if (!LB.el.hidden) closeLB(true);
  await reloadView();
  if (n || bad) toast(bad ? `Restored ${fmtN(n)}, ${bad} couldn't go back` : `Restored ${fmtN(n)}`);
}

/* Empty trash, the only permanent delete. Only here in the Trash view: the person types the item
   count, and the server checks it again before anything is deleted. */
async function emptyTrash(batches, title) {
  if (S.view !== "trash" || readOnly() || !batches.length) return;
  let pv;
  try { pv = await post("/api/trash/empty", { batches, preview: true }); }
  catch (e) { return toast(`Couldn't empty: ${e.message}`); }
  const n = pv.files, what = `${fmtN(n)} item${n === 1 ? "" : "s"} (${fmtBytes(pv.bytes)})`;
  const go = ask(title || (batches.length > 1 ? "Empty the Trash?" : "Delete this batch for good?"),
    `${what} will be deleted from this drive for good. This can't be undone.` +
    (pv.companions ? ` Their ${fmtN(pv.companions)} sidecar file${pv.companions > 1 ? "s go" : " goes"} too.` : "") +
    `<br><br>Type <b>${n}</b> to confirm.` +
    `<input class="cf-type mx-input" inputmode="numeric" autocomplete="off" aria-label="Type ${n} to confirm">`,
    "Delete for good");
  const inp = $(".cf-type", CF.el), yes = $("[data-act=yes]", CF.el);
  yes.disabled = true;
  inp.addEventListener("input", () => { yes.disabled = inp.value.trim() !== String(n); });
  inp.focus();
  const ok = await go, typed = inp.value.trim();
  yes.disabled = false;
  if (!ok || typed !== String(n)) return;
  const want = new Set(batches), ids = (S.D?.id || []).filter((_, i) => want.has(S.D.batches?.[S.D.b?.[i]]?.batch));
  try {
    const r = await trashShow(ids, () => post("/api/trash/empty", { batches, files: Number(typed) }), trashLift(ids),
                              { purge: true, total: n, after: afterChange });
    let msg = `Deleted ${fmtN(r.deleted)} for good (${fmtBytes(r.bytes)})`;
    if (r.failed.length) msg += ` · ${r.failed.length} couldn't be deleted`;
    toast(msg);
  } catch (e) { await reloadView(); toast(`Couldn't empty: ${e.message}`); }
}
$("#empty-trash")?.addEventListener("click", () => emptyTrash([...new Set((S.D?.batches || []).map(b => b.batch))]));
$("#empty-old")?.addEventListener("click", () => {            // P3.5: the same typed-count confirm, only old batches
  const old = trashOldBatches();
  if (old.length) emptyTrash(old, `Delete what's older than ${TRASH_OLD_DAYS} days?`);
});

/* ---------- folder picker ---------- */
const RECENT_KEY = "moveRecent";
const recent = () => JSON.parse(localStorage[RECENT_KEY] || "[]");
function rememberDest(p) { localStorage[RECENT_KEY] = JSON.stringify([p, ...recent().filter(x => x !== p)].slice(0, 6)); }

const PK = { el: $("#picker"), ids: [], folders: [], items: [], active: 0 };
const pkQ = $("#picker .pk-q"), pkList = $("#picker .pk-list");

/* `folders`: move these folders (Folders view) instead of the media `ids`. */
async function openPicker(ids, force = false, folders = []) {
  if ((!ids.length && !folders.length) || S.view === "trash" || (readOnly() && !force)) return;
  if (!FOLDERS) FOLDERS = await (await fetch("/api/folders")).json();
  PK.ids = ids;
  PK.folders = folders;
  pkTitle();
  pkStep1();
  PK.el.hidden = false;
  pkQ.value = "";
  buildPicker();
  pkQ.focus();
}
function closePicker() { PK.el.hidden = true; PK.onGo = null; pkStep1(); }
/* Open straight at step 2 ("Check the move") for dest. onGo(ids, dest) replaces the plain move (Organised view). */
async function openPickerAt(ids, dest, onGo) {
  await openPicker(ids, true);                 // the caller (Organised) handles the move itself
  if (PK.el.hidden) return;
  PK.onGo = onGo || null;
  PK.items = [{ path: dest }];
  choose(0);
}
const pkTitle = () => {
  const n = PK.folders.length || PK.ids.length, w = PK.folders.length ? "folder" : "item";
  $("#picker h2").textContent = `Move ${fmtN(n)} ${w}${n > 1 ? "s" : ""} to…`;
};
// Not a destination: the folder you're in (nothing would move), or a moving folder itself or anything inside it.
const pkInside = p => PK.folders.some(f => p === f || p.startsWith(f + "/"));
const pkBlocked = p => (S.view === "folders" && p === curFolder) || pkInside(p);

function createTarget(q) {
  // "Goa 2026" -> inside the current folder; "Travel/Goa 2026" -> inside Travel.
  const parts = q.split("/").map(s => s.trim()).filter(Boolean);
  if (!parts.length) return null;
  const name = parts.pop();
  const parent = parts.length ? `${ROOT_DIR}/${parts.join("/")}` : (S.view === "folders" && curFolder ? curFolder : ROOT_DIR);
  if (parts.length && !FOLDERS[parent]) return null;
  if (FOLDERS[`${parent}/${name}`]) return null;
  return { parent, name };
}

function buildPicker() {
  const q = pkQ.value.trim().toLowerCase(), words = q.split(/\s+/).filter(Boolean);
  // Folders can also go up to the top level (Folders), from inside a subfolder.
  const all = Object.keys(FOLDERS).filter(p => p !== ROOT_DIR || (PK.folders.length && curFolder !== ROOT_DIR))
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" }));
  const match = p => words.every(w => (p === ROOT_DIR ? "folders" : p.slice(ROOT_DIR.length + 1)).toLowerCase().includes(w));
  const items = [];
  if (!q) for (const p of recent()) if (FOLDERS[p]) items.push({ path: p, recent: true });
  // Best match first: folder name starts with the query, then name contains it, then path contains it.
  const name = p => p.split("/").pop().toLowerCase();
  const rank = p => name(p).startsWith(q) ? 0 : name(p).includes(q) ? 1 : 2;
  const hits = all.filter(p => match(p) && !(!q && recent().includes(p)));
  if (q) hits.sort((a, b) => rank(a) - rank(b));
  for (const p of hits.slice(0, 200)) items.push({ path: p });
  const mk = createTarget(pkQ.value.trim());
  if (mk) items.push({ create: mk });                    // last: Enter should never create by accident
  PK.items = items;
  const firstOk = items.findIndex(it => it.create || !pkBlocked(it.path));
  PK.active = Math.max(0, firstOk);
  pkList.replaceChildren(...PK.items.map((it, k) => {
    const b = el("button", "pk-it");
    b.dataset.k = k;
    if (it.create) {
      b.classList.add("pk-new");
      b.append(el("b", null, `New folder “${it.create.name}”`), el("small", null, `in ${shortPath(it.create.parent)}`));
    } else {
      const here = S.view === "folders" && it.path === curFolder, inside = pkInside(it.path);
      b.disabled = here || inside;
      b.append(el("b", null, lastName(it.path)),
               el("small", null, [shortPath(it.path), `${fmtN(FOLDERS[it.path].n)} items`, it.recent ? "recent" : "",
                                  here ? "current folder" : "", inside ? "moving" : ""].filter(Boolean).join(" · ")));
    }
    return b;
  }));
  if (!PK.items.length) pkList.append(el("p", "mx-empty", "No folder matches. Type a new name to create one."));
  markActive();
}

function markActive() {
  [...pkList.children].forEach((b, k) => b.classList.toggle("on", k === PK.active));
  pkList.children[PK.active]?.scrollIntoView({ block: "nearest" });
}

/* Step 2: what moves from where to where, an optional new folder inside the chosen one, then Move.
   Nothing on disk changes until Move: a new folder is only made then (and only if the move goes ahead). */
const PC = { el: $("#picker .pk-confirm"), dest: null, create: null, seq: 0, timer: 0, ok: false };
const pcNew = $("#picker .pk-new-q"), pcGo = $("#picker [data-act=pk-go]");

function pkStep1() {
  PC.el.hidden = true;
  $("#picker .picker").classList.remove("confirming");
  clearTimeout(PC.timer);
  PC.seq++;
}

function choose(k) {
  const it = PK.items[k];
  if (!it) return;
  // A typed "Parent/New name" from step 1 becomes: dest = Parent, new folder = New name.
  PC.dest = it.create ? it.create.parent : it.path;
  PC.el.hidden = false;
  $("#picker .picker").classList.add("confirming");
  $("#picker h2").textContent = "Check the move";
  pcNew.value = it.create ? it.create.name : "";
  pkGoTo(PC.dest);
  pcNew.focus();
}

/* Browse the destination like a folder tree: the path above to go up, the subfolders to go
   deeper. Every step refreshes the summary, so "move into Family/Birthday" needs no new folder. */
const pkSort = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
function pkGoTo(dest) {
  PC.dest = dest;
  $("#picker .pk-parent").textContent = lastName(dest);
  const crumbs = $("#picker .pk-crumbs"), parts = dest.split("/");
  crumbs.replaceChildren();
  parts.forEach((_, k) => {
    const p = parts.slice(0, k + 1).join("/"), b = el("button", k === parts.length - 1 ? "cur" : null, k ? parts[k] : "Folders");
    if (k < parts.length - 1) b.addEventListener("click", () => pkGoTo(p));
    if (k) crumbs.append(el("i", null, "›"));
    crumbs.append(b);
  });
  const kids = Object.keys(FOLDERS || {}).filter(p => p.startsWith(dest + "/") && !p.slice(dest.length + 1).includes("/")).sort(pkSort);
  $("#picker .pk-subs").replaceChildren(...(kids.length ? kids.map(p => {
    const b = el("button");
    b.append(el("span", null, lastName(p)), el("small", null, FOLDERS[p].n ? fmtN(FOLDERS[p].n) : ""));
    b.title = `Move into ${shortPath(p)}`;
    b.disabled = pkInside(p);                          // a folder can't go inside itself
    b.addEventListener("click", () => { pkGoTo(p); pcNew.focus(); });
    return b;
  }) : [el("span", "none", "No subfolders")]));
  pkPreview(0);
}

function pkPreview(wait = 250) {
  clearTimeout(PC.timer);
  PC.ok = false; pcGo.disabled = true;
  const seq = ++PC.seq;
  PC.timer = setTimeout(async () => {
    const name = pcNew.value.trim();
    let r;
    try {
      r = PK.folders.length
        ? await post("/api/folders/move/preview", { paths: PK.folders, dest: PC.dest, new_folder: name || null })
        : await post("/api/move/preview", { ids: PK.ids, dest: PC.dest, new_folder: name || null });
    }
    catch (e) {
      if (seq !== PC.seq) return;
      $("#picker .pk-to").replaceChildren(pkRow(name ? `${lastName(PC.dest)} › ${name}` : lastName(PC.dest), ""));
      const n = $("#picker .pk-notes"); n.textContent = e.message; n.classList.add("bad");
      return;
    }
    if (seq !== PC.seq) return;                          // a newer keystroke won
    PK.folders.length ? pkFolderSummary(r) : pkSummary(r);
  }, wait);
}

function pkRow(label, small, cls) {
  const d = el("div", cls);
  d.append(el("span", null, label), el("small", null, small));
  return d;
}

function pkSummary(r) {
  const from = r.from.slice(0, 6).map(f => pkRow(shortPath(f.folder), fmtN(f.n)));
  if (r.from.length > 6) from.push(pkRow(`${r.from.length - 6} more folders`, fmtN(r.from.slice(6).reduce((a, f) => a + f.n, 0))));
  if (!from.length) from.push(pkRow("Nothing to move", ""));
  $("#picker .pk-from").replaceChildren(...from);
  const to = [pkRow(shortPath(r.new_folder ? PC.dest : r.to), r.new_folder ? "" : fmtN(r.files))];
  if (r.new_folder) to.push(pkRow(`└ ${lastName(r.to)}`, `new · ${fmtN(r.files)}`, "pk-made"));
  $("#picker .pk-to").replaceChildren(...to);
  const notes = [], total = r.files + r.already_there, where = lastName(r.to);
  // Picked from Photos (all dates) and some are already in the destination: say which part really moves.
  const head = !total ? "Nothing to move"
    : !r.files ? `All ${fmtN(total)} are already in ${where}: nothing to move`
    : r.already_there ? `${fmtN(r.files)} of ${fmtN(total)} will move to ${where} · ${fmtN(r.already_there)} already there, left as they are`
    : `${fmtN(r.files)} item${r.files > 1 ? "s" : ""} will move to ${where}`;
  $("#picker .pk-head").textContent = head;
  if (r.companions) notes.push(`${fmtN(r.companions)} companion file${r.companions > 1 ? "s" : ""} (Live Photo videos, sidecars) go along`);
  if (r.renamed) notes.push(`${fmtN(r.renamed)} get “(1)” to avoid a name clash`);
  if (r.from_handmade.length) notes.push(`moving out of your own folder${r.from_handmade.length > 1 ? "s" : ""} ${r.from_handmade.join(", ")}`);
  if (r.bytes) notes.push(fmtBytes(r.bytes));
  const n = $("#picker .pk-notes"); n.textContent = notes.join(" · "); n.classList.remove("bad");
  PC.ok = r.files > 0;
  pcGo.disabled = !PC.ok;
  pcGo.textContent = r.files ? `Move ${fmtN(r.files)} item${r.files > 1 ? "s" : ""}` : "Move";
}

/* Step 2 for folders: each folder with what it holds, where they go, and what else happens. */
function pkFolderSummary(r) {
  const plural = (n, w) => `${fmtN(n)} ${w}${n === 1 ? "" : "s"}`;
  const from = r.folders.slice(0, 6).map(f => pkRow(lastName(f.folder),
    [f.n ? plural(f.n, "item") : "empty", f.subfolders ? plural(f.subfolders, "subfolder") : ""].filter(Boolean).join(" · ")));
  if (r.folders.length > 6) from.push(pkRow(`${r.folders.length - 6} more folders`, fmtN(r.folders.slice(6).reduce((a, f) => a + f.n, 0))));
  for (const p of r.already_there.slice(0, 3)) from.push(pkRow(lastName(p), "already there", "pk-here"));
  $("#picker .pk-from").replaceChildren(...from);
  const to = [pkRow(shortPath(r.new_folder ? PC.dest : r.to), r.new_folder ? "" : plural(r.folders.length, "folder"))];
  if (r.new_folder) to.push(pkRow(`└ ${lastName(r.to)}`, `new · ${plural(r.folders.length, "folder")}`, "pk-made"));
  $("#picker .pk-to").replaceChildren(...to);
  const n = r.folders.length, where = lastName(r.to);
  $("#picker .pk-head").textContent = !n ? `Already in ${where}: nothing to move`
    : `${plural(n, "folder")}${r.files ? ` (${plural(r.files, "item")})` : ""} will move to ${where}`;
  const notes = [];
  if (r.already_there.length && n) notes.push(`${plural(r.already_there.length, "folder")} already there, left as ${r.already_there.length > 1 ? "they are" : "it is"}`);
  if (r.others) notes.push(`${plural(r.others, "other file")} (sidecars, notes) go along`);
  if (r.from_handmade.length) notes.push(`moving out of your own folder${r.from_handmade.length > 1 ? "s" : ""} ${r.from_handmade.join(", ")}`);
  if (r.bytes) notes.push(fmtBytes(r.bytes));
  const nt = $("#picker .pk-notes"); nt.textContent = notes.join(" · "); nt.classList.remove("bad");
  PC.ok = n > 0;
  pcGo.disabled = !PC.ok;
  pcGo.textContent = n ? `Move ${plural(n, "folder")}` : "Move";
}

async function pkGo() {
  if (!PC.ok) return;
  const name = pcNew.value.trim(), ids = PK.ids;
  let dest = PC.dest;
  pcGo.disabled = true;
  if (PK.folders.length) {                     // the move makes the new folder itself, inside its batch (Undo removes it)
    const paths = PK.folders;
    closePicker();
    return moveFolders(paths, dest, name || null);
  }
  if (name) {
    try { dest = (await post("/api/mkdir", { parent: PC.dest, name })).path; FOLDERS = null; }
    catch (e) { pcGo.disabled = false; return toast(`Couldn't create folder: ${e.message}`); }
  }
  const onGo = PK.onGo;
  closePicker();
  if (onGo) onGo(ids, dest); else moveTo(ids, dest);
}

function pkBack() {
  pkStep1();
  pkTitle();
  buildPicker();
  pkQ.focus();
}

pcNew.addEventListener("input", () => pkPreview());
pcGo.addEventListener("click", pkGo);
$("#picker [data-act=pk-back]").addEventListener("click", pkBack);
pkQ.addEventListener("input", buildPicker);
pkList.addEventListener("click", e => { const b = e.target.closest(".pk-it"); if (b && !b.disabled) choose(+b.dataset.k); });
PK.el.addEventListener("click", e => { if (e.target === PK.el) closePicker(); });

/* ---------- drag & drop onto folder cards / breadcrumbs ---------- */
const DND = "application/x-photolib-ids";
const dragBadge = el("div", "drag-badge");
document.body.append(dragBadge);

space.addEventListener("dragstart", e => {
  if (S.view === "memories" || S.view === "albums") return;
  const t = e.target.closest(".tile");
  if (!t) return;
  const id = S.D.id[+t.dataset.i];
  if (!SEL.has(id)) { SEL.clear(); SEL.add(id); selChanged(); }
  e.dataTransfer.setData(DND, JSON.stringify([...SEL]));
  e.dataTransfer.effectAllowed = "move";
  dragBadge.textContent = `${fmtN(SEL.size)}`;
  e.dataTransfer.setDragImage(dragBadge, 18, 18);
  document.body.classList.add("dragging");
});
document.addEventListener("dragend", () => document.body.classList.remove("dragging"));

// Organised: drop onto an event card or an event's section header (orgDropTarget, organised.js).
const dropTarget = e => (S.view === "memories" || S.view === "albums") ? null
  : S.view === "organised" ? orgDropTarget(e) : e.target.closest?.("#fold .fcard, #fold .crumbs a");
document.addEventListener("dragover", e => {
  const t = dropTarget(e);
  if (!t || !e.dataTransfer.types.includes(DND)) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = "move";
  for (const x of document.querySelectorAll(".drop")) if (x !== t) x.classList.remove("drop");
  t.classList.add("drop");
});
document.addEventListener("dragleave", e => { const t = dropTarget(e); if (t && !t.contains(e.relatedTarget)) t.classList.remove("drop"); });
document.addEventListener("drop", e => {
  const t = dropTarget(e);
  for (const x of document.querySelectorAll(".drop")) x.classList.remove("drop");
  if (!t || !e.dataTransfer.types.includes(DND)) return;
  e.preventDefault();
  const ids = JSON.parse(e.dataTransfer.getData(DND));
  if (S.view === "organised") return orgMove(ids, orgDropId(t));
  if (readOnly()) return;
  moveTo(ids, t.dataset.path);
});

/* Folders onto a folder card (not one being dragged) or a breadcrumb above. */
const DND_FOLDERS = "application/x-photolib-folders";
let fdrag = null;                                         // paths being dragged (dragover can't read the data)
$("#fold .cards").addEventListener("dragstart", e => {
  const c = e.target.closest?.(".fcard");
  if (!c || S.view !== "folders" || !c.querySelector(".chk")) return;
  if (!FSEL.has(c.dataset.path)) { FSEL.clear(); toggleFolder(c.dataset.path); }
  fdrag = [...FSEL];
  e.dataTransfer.setData(DND_FOLDERS, JSON.stringify(fdrag));
  e.dataTransfer.effectAllowed = "move";
  dragBadge.textContent = fdrag.length > 1 ? `${fmtN(fdrag.length)} folders` : lastName(fdrag[0]);
  e.dataTransfer.setDragImage(dragBadge, 18, 18);
  document.body.classList.add("dragging");
});
document.addEventListener("dragend", () => { fdrag = null; });
const folderDropTarget = e => {
  const t = fdrag && S.view === "folders" && e.target.closest?.("#fold .fcard, #fold .crumbs a");
  const p = t?.dataset.path;
  return p && p !== curFolder && !fdrag.some(f => p === f || p.startsWith(f + "/")) ? t : null;
};
document.addEventListener("dragover", e => {
  if (!e.dataTransfer.types.includes(DND_FOLDERS)) return;
  const t = folderDropTarget(e);
  for (const x of document.querySelectorAll(".drop")) if (x !== t) x.classList.remove("drop");
  if (!t) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = "move";
  t.classList.add("drop");
});
document.addEventListener("drop", e => {
  if (!e.dataTransfer.types.includes(DND_FOLDERS)) return;
  const t = folderDropTarget(e), paths = fdrag;
  for (const x of document.querySelectorAll(".drop")) x.classList.remove("drop");
  if (!t) return;
  e.preventDefault();
  fdrag = null;
  moveFolders(paths, t.dataset.path);
});

/* ---------- keyboard (capture phase: runs before photos.js) ---------- */
document.addEventListener("keydown", e => {
  const mod = e.metaKey || e.ctrlKey;
  if (typeof orgDialogOpen === "function" && orgDialogOpen()) return;   // organised.js's dialogs handle their own keys
  if (typeof albDialogOpen === "function" && albDialogOpen()) return;   // albums.js's picker handles its own keys
  if (EX.el && !EX.el.hidden) {
    if (e.key === "Escape") { closeExporter(); e.preventDefault(); e.stopImmediatePropagation(); }
    return;
  }
  if (!CF.el.hidden) {                                   // confirm dialog owns the keyboard
    if (e.key === "Escape") answer(false);
    else if (e.key === "Enter" && !$("[data-act=yes]", CF.el).disabled) answer(true);
    else if (e.key !== "Tab") return;
    if (e.key !== "Tab") { e.preventDefault(); e.stopImmediatePropagation(); }
    return;
  }
  if (!PK.el.hidden && !PC.el.hidden) {                 // step 2: Enter moves, Esc goes back to the folder list
    if (e.key === "Escape") pkBack();
    else if (e.key === "Enter") pkGo();
    else return;
    e.preventDefault(); e.stopImmediatePropagation();
    return;
  }
  if (!PK.el.hidden) {                                   // picker owns the keyboard
    if (e.key === "Escape") closePicker();
    else if (e.key === "ArrowDown") PK.active = Math.min(PK.items.length - 1, PK.active + 1), markActive();
    else if (e.key === "ArrowUp") PK.active = Math.max(0, PK.active - 1), markActive();
    else if (e.key === "Enter") { const b = pkList.children[PK.active]; if (b && !b.disabled) choose(PK.active); }
    else return;
    e.preventDefault(); e.stopImmediatePropagation();
    return;
  }
  // Move to Trash: ⌘⌫ on macOS (as in Finder); Delete or Ctrl+Backspace elsewhere (as in GNOME Files / Explorer).
  const trashKey = PLATFORM.os === "darwin" ? mod && e.key === "Backspace"
    : (e.key === "Delete" && !e.altKey && !e.shiftKey) || (e.ctrlKey && e.key === "Backspace");
  const typing = e.target instanceof Element && !!e.target.closest("input, textarea, select, [contenteditable]");
  if (trashKey && !typing && S.view !== "trash" && (!readOnly() || S.view === "organised")) {
    const ids = !LB.el.hidden ? [S.D.id[LB.i]] : [...SEL];
    if (ids.length) { e.preventDefault(); e.stopImmediatePropagation(); trashIds(ids); }
    return;
  }
  if (mod && e.key.toLowerCase() === "z" && !e.shiftKey && lastBatch && !readOnly()) {
    e.preventDefault(); e.stopImmediatePropagation(); undoMove(); return;
  }
  if (!LB.el.hidden) {                                   // in the viewer: M moves this photo
    if (e.key === "m" && lbMedia.querySelector("video")) return;   // in a video, m mutes (photos.js); ⇧M moves
    if (e.key.toLowerCase() === "m" && !mod && !readOnly()) { e.preventDefault(); e.stopImmediatePropagation(); openPicker([S.D.id[LB.i]]); }
    return;
  }
  if (mod && e.key.toLowerCase() === "a") {
    e.preventDefault(); e.stopImmediatePropagation();
    // In Folders: the folders, once one is selected or when the folder holds no photos of its own.
    if (S.view === "folders" && (FSEL.size || !S.n) && movableCards().length) selectAllFolders(); else selectAll();
    return;
  }
  if ((SEL.size || FSEL.size) && e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); clearSel(); return; }
  if (FSEL.size && e.key.toLowerCase() === "m" && !mod) { e.preventDefault(); e.stopImmediatePropagation(); openPicker([], false, [...FSEL]); return; }
  if (SEL.size && e.key.toLowerCase() === "m" && !mod && !readOnly()) { e.preventDefault(); e.stopImmediatePropagation(); openPicker([...SEL]); }
}, true);

$("[data-act=move]", LB.el)?.addEventListener("click", () => { if (!readOnly()) openPicker([S.D.id[LB.i]]); });
$("[data-act=delete]", LB.el)?.addEventListener("click", () => { if (!readOnly() || S.view === "organised") trashIds([S.D.id[LB.i]]); });
$("[data-act=restore]", LB.el)?.addEventListener("click", () => { if (!readOnly()) restoreIds([S.D.id[LB.i]]); });

/* ---------- export: resized or full-size JPEGs, or the original files; videos optional (P2.3) ---------- */
const EX = { el: $("#exporter"), ids: [], seq: 0 };
const EX_BIG = 2 * 1024 ** 3;                                  // past this, say so before making the ZIP
const exBody = () => {
  const kind = $("#ex-kind")?.value || "resized";
  return { ids: EX.ids, kind, max_px: +$("#ex-size").value || 1600, videos: !!$("#ex-videos")?.checked,
           personal: S.view === "personal" };          // the server checks Personal is unlocked
};
function exSync() {
  const kind = $("#ex-kind")?.value || "resized", zip = $("#ex-mode").value === "zip";
  $("#ex-size-row").hidden = kind !== "resized";
  $("#ex-folder-row").hidden = zip;
  const note = $("#ex-note");
  if (note) note.textContent = kind === "original"
    ? "Exactly as on the drive: turns you made in the app are not applied, and the files keep their location data."
    : "Turned as you see them. Camera date and colour profile are kept; location data is removed.";
  exEstimate();
}
async function exEstimate() {
  const box = $("#ex-est");
  if (!box) return;
  const k = ++EX.seq;
  box.textContent = "Working out the size…";
  box.classList.remove("big");
  let e;
  try { e = await post("/api/export/estimate", exBody()); } catch { if (k === EX.seq) box.textContent = ""; return; }
  if (k !== EX.seq) return;                                     // an option changed meanwhile
  const parts = [`${fmtN(e.photos)} photo${e.photos === 1 ? "" : "s"}`];
  if (e.videos) parts.push(`${fmtN(e.videos)} video${e.videos === 1 ? "" : "s"}`);
  let t = `About ${fmtBytes(e.bytes)} · ${parts.join(", ")}`;
  if (e.skipped) t += ` · ${fmtN(e.skipped)} left out${!$("#ex-videos")?.checked ? " (videos)" : ""}`;
  const big = $("#ex-mode").value === "zip" && e.bytes > EX_BIG;
  if (big) t += ". That's a big ZIP: it is made first, then downloaded; saving to a folder needs no extra space.";
  box.textContent = t;
  box.classList.toggle("big", big);
}
function openExporter(ids) {
  if (!ids.length || !EX.el) return;
  EX.ids = ids;
  $("#ex-title").textContent = `Export ${fmtN(ids.length)} item${ids.length > 1 ? "s" : ""}`;
  EX.el.hidden = false;
  exSync();
}
function closeExporter() { if (EX.el) { EX.el.hidden = true; EX.seq++; } }
for (const id of ["#ex-mode", "#ex-kind", "#ex-size", "#ex-videos"]) $(id)?.addEventListener("change", exSync);
EX.el?.addEventListener("click", async e => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "cancel" || e.target === EX.el) return closeExporter();
  if (act !== "go") return;
  const mode = $("#ex-mode").value, body = { ...exBody(), mode };
  if (mode === "folder") body.folder = $("#ex-folder").value.trim();
  closeExporter();
  try {
    const r = await post("/api/export", body);
    if (mode === "zip" && r.download) {
      const a = document.createElement("a");
      a.href = r.download;
      a.download = "photolib-export.zip";
      a.click();
    }
    const what = body.kind === "original" ? "files" : body.videos ? "items" : "JPEGs";
    let skip = "";
    if (r.skipped?.length) {                                    // say what was left out and why, in short
      const why = {};
      (r.skipped_why || []).forEach(w => { why[w] = (why[w] || 0) + 1; });
      skip = ` · left out ${Object.entries(why).map(([w, n]) => `${fmtN(n)} (${w === "video" ? "videos" : w})`).join(", ") || fmtN(r.skipped.length)}`;
    }
    toast(mode === "folder" ? `Exported ${fmtN(r.exported)} ${what} to ${r.folder}${skip}` : `Prepared ZIP with ${fmtN(r.exported)} ${what}${skip}`);
  } catch (err) {
    toast(`Couldn't export: ${err.message}`);
  }
});

/* ---------- Move to Trash show: a top progress bar fed by GET /api/state "trash_job", and a bin at the
   bottom centre that pulls the leaving photos in, gulps as they land and shuts its lid when the server is done.
   One bounded pool of flying thumbnails, never one node per photo. ---------- */
// Two layers, each its own <svg> inside an HTML box: WebKit (iPhone Safari) animates transforms on HTML boxes
// reliably, but not on SVG <g>/<path> children with transform-box. The lid swings on its box, the can gulps on its.
const TFX_BODY = `<svg viewBox="0 0 120 140" aria-hidden="true">
  <path class="tfx-mouth" d="M18 40 h84 l-2 6 h-80 z"/>
  <path class="tfx-can" d="M20 44 h80 l-7 84 a8 8 0 0 1 -8 7 h-50 a8 8 0 0 1 -8 -7 z"/>
  <path class="tfx-rib" d="M44 60 l2 58 M60 60 v58 M76 60 l-2 58"/></svg>`;
const TFX_LID = `<svg viewBox="0 0 120 140" aria-hidden="true"><rect x="12" y="30" width="96" height="10" rx="4"/>
  <path d="M48 30 v-6 a4 4 0 0 1 4 -4 h16 a4 4 0 0 1 4 4 v6"/></svg>`;
// Lid poses, as % of the stage box (viewBox 120 × 140), so they scale with the bin on any screen.
const TFX_LID_OPEN = "translate(-8.3%, -8.6%) rotate(-34deg)";
let tfx = null;

// Tiles hidden while their copies fly stay hidden until the caller has reloaded the grid.
// Tiles are found on screen *and* in photos.js's recycle pool, so none comes back hidden later.
function fxUnhide(cls) {
  for (const [id, c] of LEAVING) if (c === cls) LEAVING.delete(id);
  document.querySelectorAll(`.${cls}`).forEach(t => t.classList.remove(cls));
  for (const row of pool[1]) for (const t of row.children) t.classList.remove(cls);
}
const trashUnhide = () => fxUnhide("tfx-gone");

// An animation's end, never a rejection: WebKit cancels animations on nodes that leave the page.
const fxDone = a => a?.finished ? a.finished.catch(() => {}) : Promise.resolve();
const fxWait = ms => new Promise(r => setTimeout(r, ms));
/* A node's box where it settles, ignoring running transforms (the stage may still be sliding up from below the
   screen): offsets up to its stage, then the stage's resting place (translate(-50%, 0) from its left / top). */
function fxRest(node) {
  const stage = node.closest(".tfx-stage, .mfx-stage");
  let x = 0, y = 0;
  for (let n = node; n && n !== stage; n = n.offsetParent) { x += n.offsetLeft; y += n.offsetTop; }
  const root = stage.offsetParent.getBoundingClientRect();
  return new DOMRect(root.left + stage.offsetLeft - stage.offsetWidth / 2 + x, root.top + stage.offsetTop + y,
                     node.offsetWidth, node.offsetHeight);
}

function trashLift(ids, cls = "tfx-gone") {
  // What's on screen leaves from where it is: the open viewer's photo, else the visible selected tiles.
  if (!LB.el.hidden) {
    const m = lbMedia.querySelector("img, video"), b = (m || lbMedia).getBoundingClientRect();
    const r = new DOMRect(b.left + b.width * 0.2, b.top + b.height * 0.2, b.width * 0.6, b.height * 0.6);
    const g = el("div"); if (m?.tagName === "IMG") g.append(Object.assign(el("img"), { src: m.src }));
    return [[g, r]];
  }
  try {
    const want = new Set(ids), out = liftIds(want);
    for (const id of ids) LEAVING.set(id, cls);          // setTile keeps them hidden even if their row is recycled
    for (const t of space.querySelectorAll(".tile")) if (want.has(S.D.id[+t.dataset.i])) t.classList.add(cls);
    return out;
  } catch { return []; }
}

function tfxBuild() {
  const root = el("div", "tfx");
  root.setAttribute("role", "status");
  const fill = el("i"), text = el("span", "tfx-text");
  const bar = el("div", "tfx-bar");
  bar.append(text, el("div", "tfx-track"));
  bar.lastChild.append(fill);
  const stage = el("div", "tfx-stage");
  stage.innerHTML = `<div class="tfx-bodyw">${TFX_BODY}</div><div class="tfx-lidw">${TFX_LID}</div>`;
  const badge = el("b", "tfx-badge");
  stage.append(badge);
  const fly = el("div", "tfx-fly");               // under the bin, so photos drop *into* it
  root.append(el("div", "tfx-vignette"), fly, bar, stage);
  document.body.append(root);
  return { root, fly, hidden: [], bar, fill, text, stage, badge,
           body: stage.querySelector(".tfx-bodyw"), lid: stage.querySelector(".tfx-lidw") };
}

function tfxMouth(t) {   // the bin's open rim, where the bin comes to rest
  const b = fxRest(t.stage);
  return [b.left + b.width / 2, b.top + b.height * 0.3];
}

function tfxFly(t, src, from, delay = 0) {
  // One thumbnail on a curved, shrinking, tilting dive into the rim. `from` is a DOMRect-like box.
  const g = el("div", "tfx-ghost");
  Object.assign(g.style, { left: `${from.left}px`, top: `${from.top}px`, width: `${from.width}px`, height: `${from.height}px` });
  if (src) { const img = el("img"); img.alt = ""; img.decoding = "async"; img.src = src; g.append(img); }
  t.fly.append(g);
  const [mx, my] = tfxMouth(t), [x, y] = centre(from);
  const dx = mx - x, dy = my - y, s = Math.max(0.12, 26 / Math.max(from.width, 1));
  const lift = -Math.min(120, 40 + Math.abs(dx) * 0.25), spin = (dx > 0 ? 1 : -1) * (8 + Math.random() * 14);
  const a = g.animate([
    { transform: "translate(0,0) scale(1) rotate(0deg)", opacity: 1 },
    { transform: `translate(${dx * 0.3}px, ${dy * 0.15 + lift}px) scale(${0.45 + s * 0.3}) rotate(${spin}deg)`, opacity: 1, offset: 0.35 },
    { transform: `translate(${dx * 0.8}px, ${dy * 0.75}px) scale(${s * 1.6}) rotate(${spin * 1.5}deg)`, opacity: 1, offset: 0.8 },
    { transform: `translate(${dx}px, ${dy}px) scale(${s}) rotate(${spin * 1.8}deg)`, opacity: 0.2 },
  ], { duration: 820 + Math.random() * 200, delay, easing: "cubic-bezier(.45,.05,.55,.95)", fill: "forwards" });
  t.flying++;
  return a.finished.catch(() => {}).finally(() => { g.remove(); t.flying--; tfxGulp(t); });
}

function tfxGulp(t) {
  const now = performance.now();
  if (now - t.lastGulp < 160) return;             // waves, not every single landing
  t.lastGulp = now;
  t.body.animate([{ transform: "scale(1,1)" }, { transform: "scale(1.04,.95)" }, { transform: "scale(.99,1.02)" }, { transform: "scale(1,1)" }],
                 { duration: 260, easing: "ease-out" });
}

function tfxSet(t, done, total, bytes) {
  t.done = Math.max(t.done, done);
  const frac = total ? Math.min(1, t.done / total) : 0;
  t.fill.style.transform = `scaleX(${frac})`;
  t.text.textContent = (t.purge ? `Deleting ${fmtN(t.done)} / ${fmtN(total)} for good…`
                                : `Moving ${fmtN(t.done)} / ${fmtN(total)} to Trash…`) + (bytes ? ` (${fmtBytes(bytes)})` : "");
  t.badge.textContent = fmtN(Math.max(0, total - t.done));
  t.badge.hidden = t.done >= total;
}

/* Run `request()` (the trash POST) under the show. `ids`: media ids leaving; `lifted`: [[ghost, rect]] already
   on screen (liftIds), handed over so they fly into the bin instead of fading. Returns the POST result.
   `opt.purge`: Empty Trash (permanent delete) wording and look; `opt.total`: count when `ids` isn't all of it. */
async function trashShow(ids, request, lifted = [], opt = {}) {
  const still = reduceMotion.matches, total = opt.total ?? ids.length;
  const t = tfx = { ...tfxBuild(), done: 0, flying: 0, lastGulp: 0, purge: !!opt.purge };
  t.root.classList.toggle("still", still);
  t.root.classList.toggle("purge", t.purge);
  tfxSet(t, 0, total, 0);
  requestAnimationFrame(() => t.root.classList.add("on"));
  const t0 = performance.now();
  if (!still) {
    t.stage.animate([{ transform: "translate(-50%, 140%)" }, { transform: "translate(-50%, -6%)" }, { transform: "translate(-50%, 0)" }],
                    { duration: 420, easing: "cubic-bezier(.2,.9,.3,1.2)", fill: "both" });
    t.lid.animate([{ transform: "none" }, { transform: "translate(0, -10%) rotate(-6deg)", offset: 0.35 }, { transform: TFX_LID_OPEN }],
                  { duration: 520, delay: 180, easing: "cubic-bezier(.3,1.5,.5,1)", fill: "forwards" });
  }
  // Photos the user can see leave first, from where they are.
  if (still) lifted.forEach(([g]) => g.remove());
  else {
    t.pending = (t.pending || 0) + 1;              // tfxClose waits for these to take off and land
    setTimeout(() => {
      lifted.forEach(([g, b], k) => {
        const src = g.querySelector("img")?.src;
        g.remove();
        tfxFly(t, src, b, Math.min(k * 45, 900));
      });
      t.pending--;
    }, 380);
  }
  // The rest: a thin stream sampled from the batch while the server works.
  // It runs until the server answers, so the motion lasts as long as the work. A folder's spill (opt.spill: thumb
  // hashes) rises out of the folder's own spot, its lifted card, and never sends more ghosts than the folder holds.
  // A folder delete is often done before its card has landed, so the spill always sends `owed` ghosts (the bin
  // stays open for them, via t.pending) and only streams beyond that while the server is still working.
  let stream = 0, pool = [];
  if (!still && total > lifted.length && opt.spill?.length) pool = opt.spill;
  else if (!still && total > lifted.length && S.D?.id) {
    const pos = new Map(), want = new Set(ids);
    S.D.id.forEach((id, i) => { if (want.has(id) && pos.size < 400) pos.set(id, i); });
    pool = [...pos.values()].map(i => S.D.h[i]);
  }
  const origins = opt.spill ? lifted.map(([, b]) => b) : [];
  let left = opt.spill ? total - lifted.length : Infinity, owed = pool.length && opt.spill ? Math.min(left, 18) : 0;
  const spilled = owed;                             // the counter follows these landings on a fast server
  if (owed) t.pending = (t.pending || 0) + 1;
  if (pool.length) setTimeout(() => {               // a folder's contents follow its card, once the card has taken off
    if (left > 0) stream = setInterval(() => {
      if (left <= 0 || !t.root.isConnected) { clearInterval(stream); if (owed >= 0 && spilled) { owed = -1; t.pending--; } return; }
      if (t.flying > 10 || document.hidden) return;
      for (let k = 0; k < 2 && left > 0; k++, left--, owed--) {
        const h = pool[(Math.random() * pool.length) | 0], w = 64, o = origins[(Math.random() * origins.length) | 0];
        const x = o ? o.left + o.width * (0.2 + Math.random() * 0.6) : innerWidth * (0.15 + Math.random() * 0.7);
        const y = o ? o.top + o.height * (0.2 + Math.random() * 0.5) : innerHeight * (0.18 + Math.random() * 0.25);
        tfxFly(t, `/thumb/${h}.webp`, { left: x - w / 2, top: y - w / 2, width: w, height: w })
          .then(() => { if (t.landing) t.landing(); });
      }
    }, 180);
  }, opt.spill ? 520 : 0);
  const poll = setInterval(async () => {
    try {
      const j = (await (await fetch("/api/state")).json()).trash_job;
      if (j?.running && j.total) tfxSet(t, j.done, j.total, j.bytes);
    } catch {}
  }, 250);
  let res, err;
  try { res = await request(); } catch (e) { err = e; }
  clearInterval(poll);
  if (owed > 0) left = owed; else { clearInterval(stream); left = 0; if (owed >= 0 && spilled) { owed = -1; t.pending--; } }
  // The grid reflows behind the overlay at once (opt.after), while the show finishes: no hole, no freeze.
  // Not for a folder's spill: its photos rise out of the folder's slot, and a reflow would slide a neighbour in under them.
  const runAfter = () => Promise.resolve().then(() => opt.after(res)).catch(e => console.error(e));
  let after = !err && opt.after && !opt.spill ? runAfter() : null;
  if (!err && owed > 0 && spilled) {
    // Count up as the rest of the folder lands instead of jumping to the end ahead of the motion.
    let landed = 0; const base = Math.round(total * (spilled - owed) / spilled), still2go = owed;   // owed keeps falling
    t.done = 0; tfxSet(t, base, total, res?.bytes);
    t.total = total; t.bytes = res?.bytes;
    t.landing = () => tfxSet(t, Math.min(total, base + Math.round((total - base) * ++landed / still2go)), total, res?.bytes);
  } else if (!err) { t.done = 0; tfxSet(t, total, total, res?.bytes); }
  // A fast server still gets a short, readable show (a moment for still mode, so it never just blinks).
  if (!err) while (performance.now() - t0 < (still ? 700 : lifted.length ? 1700 : 1000)) await fxWait(50);
  await tfxClose(t, !err);
  if (!err && opt.after && opt.spill) after = runAfter();
  await after;
  if (err) throw err;
  return res;
}

async function tfxClose(t, ok) {
  if (!t.root.classList.contains("still")) {
    for (let k = 0; (t.pending || t.flying) && k < 80; k++) await fxWait(50);   // let the last ones drop in (max 4s: a folder's spill)
    if (ok && t.landing) { t.landing = null; t.done = 0; tfxSet(t, t.total, t.total, t.bytes); }   // all of it, as the lid shuts
    if (ok) {
      // Lid hops, then clamps shut with a small settle.
      await fxDone(t.lid.animate([{ transform: TFX_LID_OPEN }, { transform: "translate(-3.3%, -15.7%) rotate(-14deg)", offset: 0.4 },
                                  { transform: "translate(0, .7%) rotate(0)", offset: 0.75 }, { transform: "translate(0, -1.4%) rotate(0)", offset: 0.88 },
                                  { transform: "none" }], { duration: 420, easing: "cubic-bezier(.5,0,.5,1)", fill: "forwards" }));
      t.body.animate([{ transform: "scale(1,1)" }, { transform: "scale(1.05,.93)" }, { transform: "scale(1,1)" }], { duration: 220, easing: "ease-out" });
      await fxWait(240);
    }
  }
  if (!ok) trashUnhide();
  t.root.classList.remove("on");
  await fxWait(reduceMotion.matches ? 200 : 280);    // the fade out (a plain fade in still mode too)
  t.root.remove();
  if (tfx === t) tfx = null;
}

/* ---------- moving folders: select folders in Folders, Move to… (or drag onto a folder), one batch to undo ---------- */
async function moveFolders(paths, dest, newName = null) {
  if (!paths?.length || S.view !== "folders") return;
  let pv;
  try { pv = await post("/api/folders/move/preview", { paths, dest, new_folder: newName }); }
  catch (e) { return toast(`Couldn't move: ${e.message}`); }
  if (!pv.folders.length) return toast(`Already in ${lastName(pv.to)}`);
  const going = pv.folders.map(f => f.folder), one = going.length === 1;
  const cards = [...document.querySelectorAll("#fold .fcard")].filter(c => going.includes(c.dataset.path));
  const lifted = cards.flatMap(c => c.querySelector(".cv img") ? cardGhost(c) : folderGhostAt(c.querySelector(".cv")));
  cards.forEach(c => c.classList.add("mfx-gone"));
  let res;
  try {
    res = await moveShow({ request: () => post("/api/folders/move", { paths, dest, new_folder: newName }), lifted,
                           sample: pv.sample, total: pv.files + pv.others, folders: going.length,
                           from: one ? lastName(going[0]) : `${fmtN(going.length)} folders`, to: lastName(pv.to), fresh: !!newName,
                           after: async () => { clearSel(); FOLDERS = null; await afterChange(); } });
  } catch (e) {
    FOLDERS = null; await reloadView(); mfxUnhide();
    return toast(`Couldn't move: ${e.message}`);
  }
  lastBatch = res.batch; lastVerb = "Moved back";
  rememberDest(res.to);
  const gone = await tidyEmptied(res);
  let msg = `Moved ${one ? `“${lastName(going[0])}”` : `${fmtN(going.length)} folders`} to ${lastName(res.to)}`;
  if (res.failed.length) msg += ` · ${res.failed.length} file${res.failed.length > 1 ? "s" : ""} couldn't be moved`;
  toast(msg + goneNote(gone), "Undo", () => undoMove(res.batch));
}

// Where photos leave from, for the stage's source label.
const moveFromLabel = ids => S.view === "folders" && curFolder ? lastName(curFolder)
  : !LB.el.hidden ? "This photo" : `${fmtN(ids.length)} item${ids.length > 1 ? "s" : ""}`;

/* ---------- Move show: source ----> destination. A top progress bar fed by GET /api/state "move_job"; at the
   bottom centre two folders and a marching arc between them. The source folder opens and bursts its photos and
   videos out in fans, they sail across the arc, and the destination folder, open and glowing, sucks them in,
   gulping as they land; both close when the server is done, the destination with a tick. Items on screen pop up
   where they are and join the flight. Each folder is drawn twice, back and mouth under the flying thumbnails,
   flap over them, so items rise out of one and drop into the other. One bounded pool of nodes, never one per file. */
// Each folder: an HTML box (.mfx-fold: gulps and puffs) holding the drawing; the front's flap is its own HTML box
// (.mfx-flapw: opens and shuts). No transforms on SVG children: iPhone Safari drops or misplaces those.
const MFX_FOLDER_BACK = `<div class="mfx-fold"><svg class="mfx-svg" viewBox="0 0 120 100" aria-hidden="true">
  <path class="mfx-back" d="M10 24a6 6 0 0 1 6-6h24l8 8h56a6 6 0 0 1 6 6v54a6 6 0 0 1-6 6H16a6 6 0 0 1-6-6z"/>
  <rect class="mfx-mouth" x="17" y="33" width="86" height="16" rx="3"/></svg></div>`;
const MFX_FOLDER_FRONT = `<div class="mfx-fold"><div class="mfx-flapw"><svg class="mfx-svg" viewBox="0 0 120 100" aria-hidden="true">
  <path class="mfx-flap" d="M6 46h108l-6 40a6 6 0 0 1-6 6H18a6 6 0 0 1-6-6z"/></svg></div>
  <svg class="mfx-svg mfx-tickw" viewBox="0 0 120 100" aria-hidden="true"><path class="mfx-tick" d="M49 68l8 8 15-16"/></svg></div>`;
const MFX_FLOW = `<svg class="mfx-flow" viewBox="0 0 200 70" aria-hidden="true">
  <path class="mfx-path" d="M6 58C50 6 150 6 186 50"/><path class="mfx-head" d="M172 47l15 4-1-16"/></svg>`;
let mfx = null;

const mfxUnhide = () => fxUnhide("mfx-gone");

function mfxStage(layer, opt) {
  // Both layers share one skeleton so they line up exactly; each shows only its own parts.
  const st = el("div", `mfx-stage mfx-${layer}`), src = el("div", "mfx-end mfx-src"), dst = el("div", "mfx-end mfx-dst");
  src.innerHTML = dst.innerHTML = layer === "under" ? MFX_FOLDER_BACK : MFX_FOLDER_FRONT;
  src.append(el("span", "mfx-lbl", opt.from || ""));
  dst.append(el("span", "mfx-lbl", opt.to || ""));
  if (layer === "under") {                          // a few real photos peek out of the source, behind its flap
    const peek = el("div", "mfx-peek");
    (opt.thumbs || []).slice(0, 3).forEach((h, k, a) => {
      const img = el("img"); img.alt = ""; img.decoding = "async"; img.src = `/thumb/${h}.webp`;
      img.style.setProperty("--k", k - (a.length - 1) / 2);
      peek.append(img);
    });
    src.prepend(peek);
  } else {
    if (opt.fresh) dst.append(el("i", "mfx-new", "new"));
    dst.append(el("b", "mfx-badge"));
  }
  st.append(src);
  st.insertAdjacentHTML("beforeend", MFX_FLOW);
  st.append(dst);
  return st;
}

function mfxBuild(opt) {
  const root = el("div", "mfx");
  root.setAttribute("role", "status");
  const fill = el("i"), text = el("span", "mfx-text"), bar = el("div", "mfx-bar");
  bar.append(text, el("div", "mfx-track"));
  bar.lastChild.append(fill);
  const under = mfxStage("under", opt), over = mfxStage("over", opt), fly = el("div", "mfx-fly");
  root.append(el("div", "mfx-vignette"), under, fly, over, bar);
  document.body.append(root);
  const q = s => [...root.querySelectorAll(s)];
  return { root, fly, bar, fill, text, stages: [under, over], badge: over.querySelector(".mfx-badge"),
           srcBodies: q(".mfx-src .mfx-fold"), dstBodies: q(".mfx-dst .mfx-fold"),
           srcFlap: over.querySelector(".mfx-src .mfx-flapw"), dstFlap: over.querySelector(".mfx-dst .mfx-flapw"),
           srcSvg: over.querySelector(".mfx-src .mfx-fold"), dstSvg: over.querySelector(".mfx-dst .mfx-fold"),
           peek: under.querySelector(".mfx-peek") };
}

const mfxMouthOf = fold => { const b = fxRest(fold); return [b.left + b.width / 2, b.top + b.height * 0.4]; };   // settled, not mid-slide
const MFX_OPEN = "skewX(-9deg) scaleY(.62)";
const MFX_OPEN_SRC = "skewX(9deg) scaleY(.62)";

/* One item's flight. stream: rises out of the source mouth and bursts open into a fan (spread: -1..1);
   otherwise it pops up where it is on screen. Then it sails across and is sucked, shrinking and spinning,
   into the destination mouth. */
function mfxFly(t, src, from, { delay = 0, stream = false, vid = false, spread = 0, paced = false } = {}) {
  const g = el("div", "mfx-ghost" + (vid ? " vid" : ""));
  Object.assign(g.style, { left: `${from.left}px`, top: `${from.top}px`, width: `${from.width}px`, height: `${from.height}px` });
  if (src) { const img = el("img"); img.alt = ""; img.decoding = "async"; img.src = src; g.append(img); }
  t.fly.append(g);
  const [mx, my] = mfxMouthOf(t.dstSvg), [x, y] = centre(from);
  const dx = mx - x, dy = my - y, end = Math.max(0.08, 14 / Math.max(from.width, 1));
  const r = Math.random(), spin = (dx >= 0 ? 1 : -1) * (160 + r * 200);
  const near = Math.max(0.16, Math.min(0.7, 40 / Math.max(from.width, 1)));    // size just above the mouth
  const burst = 0.14 + r * 0.04;
  const out = stream
    ? { x: spread * (60 + r * 40), y: -(110 + r * 70 + (1 - Math.abs(spread)) * 30), s: 1.08, rot: spread * 26 }
    : { x: (r - 0.5) * 50, y: -(36 + r * 30), s: 1.06, rot: (r - 0.5) * 16 };
  // Streamed items arc high over from the source; on-screen ones shrink to thumbnail size as they cross.
  const crest = stream ? Math.min(out.y, dy) - 70 : dy * 0.5 - Math.min(120, 50 + Math.abs(dx) * 0.15);
  const mid = stream ? (out.s + near) / 2 : Math.min(1, 96 / Math.max(from.width, 1));
  const frames = [
    { offset: 0, transform: stream ? "translate(0,14px) scale(.35) rotate(0deg)" : "none", opacity: stream ? 0 : 1,
      easing: "cubic-bezier(.12,.9,.3,1)" },                                      // burst out fast, settle
    { offset: burst, transform: `translate(${out.x}px, ${out.y}px) scale(${out.s}) rotate(${out.rot}deg)`, opacity: 1,
      easing: "cubic-bezier(.45,.05,.55,.95)" },
    { offset: 0.6, transform: `translate(${dx * 0.55 + out.x * 0.3}px, ${crest}px) scale(${mid}) rotate(${out.rot * 0.4}deg)`,
      opacity: 1, easing: "cubic-bezier(.45,.05,.55,.95)" },
    { offset: 0.84, transform: `translate(${dx + out.x * 0.12}px, ${dy - 46}px) scale(${near}) rotate(${spin * 0.15}deg)`, opacity: 1,
      easing: "cubic-bezier(.6,0,.95,.4)" },                                      // the pull: accelerating in
    { offset: 1, transform: `translate(${dx}px, ${dy + 6}px) scale(${end}) rotate(${spin}deg)`, opacity: 0.15 },
  ];
  const dur = (stream ? 1250 : 1150) + r * 200, a = g.animate(frames, { duration: dur, delay, fill: "both" });
  if (paced) a.pause();                              // moveShow moves it along with the progress (currentTime)
  t.flying++;
  const p = a.finished.catch(() => {}).finally(() => { g.remove(); t.flying--; mfxGulp(t); });
  return Object.assign(p, { anim: a, dur });
}

/* An on-screen item is pulled into the SOURCE folder first (never straight to the destination): it lifts,
   shrinks and drops into the source mouth; the bursts then carry it across. */
function mfxGather(t, src, from, delay = 0) {
  const g = el("div", "mfx-ghost");
  Object.assign(g.style, { left: `${from.left}px`, top: `${from.top}px`, width: `${from.width}px`, height: `${from.height}px` });
  if (src) { const img = el("img"); img.alt = ""; img.src = src; g.append(img); }
  t.fly.append(g);
  const [mx, my] = mfxMouthOf(t.srcSvg), [x, y] = centre(from), dx = mx - x, dy = my - y;
  const s = Math.max(0.08, 16 / Math.max(from.width, 1)), r = Math.random();
  const a = g.animate([
    { transform: "none", opacity: 1 },
    { offset: 0.25, transform: `translate(${(r - 0.5) * 30}px, -24px) scale(1.04)`, opacity: 1 },
    { offset: 0.8, transform: `translate(${dx}px, ${dy - 40}px) scale(${Math.min(0.5, 50 / Math.max(from.width, 1))}) rotate(${(r - 0.5) * 30}deg)`, opacity: 1 },
    { transform: `translate(${dx}px, ${dy + 6}px) scale(${s})`, opacity: 0.1 },
  ], { duration: 800 + r * 150, delay, easing: "cubic-bezier(.45,.05,.55,.95)", fill: "both" });
  t.flying++;
  return a.finished.catch(() => {}).finally(() => { g.remove(); t.flying--; mfxPuff(t); });
}

function mfxPuff(t) {   // the source breathes out as a fan leaves it
  for (const b of t.srcBodies) b.animate([{ transform: "scale(1,1)" }, { transform: "scale(.95,1.06)" }, { transform: "scale(1.02,.98)" },
                                          { transform: "scale(1,1)" }], { duration: 300, easing: "ease-out" });
  t.srcFlap.animate([{ transform: MFX_OPEN_SRC }, { transform: "skewX(14deg) scaleY(.5)" }, { transform: MFX_OPEN_SRC }],
                    { duration: 300, easing: "ease-out" });
}

function mfxGulp(t) {
  const now = performance.now();
  if (now - t.lastGulp < 150) return;             // waves, not every single landing
  t.lastGulp = now;
  for (const b of t.dstBodies) b.animate([{ transform: "scale(1,1)" }, { transform: "scale(1.06,.93)" }, { transform: "scale(.98,1.03)" },
                                          { transform: "scale(1,1)" }], { duration: 280, easing: "ease-out" });
}

function mfxSet(t, done, total, bytes) {
  t.done = Math.max(t.done, done);
  const frac = total ? Math.min(1, t.done / total) : 0;
  t.fill.style.transform = `scaleX(${frac})`;
  const n = total ? `${fmtN(t.done)} / ${fmtN(total)} ` : "";
  t.text.textContent = (t.folders ? `Moving ${fmtN(t.folders)} folder${t.folders > 1 ? "s" : ""} ${total ? `(${n.trim()}) ` : ""}to ${t.to}…`
                                  : `Moving ${n}to ${t.to}…`) + (bytes ? ` (${fmtBytes(bytes)})` : "");
  t.badge.textContent = fmtN(Math.max(0, total - t.done));
  t.badge.hidden = !total || t.done >= total;
}

/* Run `opt.request()` (the move POST) under the show. opt: lifted [[ghost, rect]] already on screen; ids (photo
   moves: thumbnails sampled from S.D) or sample [[hash, isVideo]] (folder moves: what is inside them); total;
   folders (count, for folder moves); from / to labels; fresh (a new destination folder). Returns the POST result. */
async function moveShow(opt) {
  const still = reduceMotion.matches, total = opt.total ?? 0, lifted = opt.lifted || [];
  // What can fly: the folders' own photos and videos, or the moving photos' thumbnails.
  const pool = (opt.sample || []).map(([h, v]) => [h, !!v]);
  if (!pool.length && opt.ids?.length && S.D?.id) {
    const want = new Set(opt.ids);
    for (let i = 0; i < S.D.id.length && pool.length < 400; i++) if (want.has(S.D.id[i]) && S.D.ok?.[i] === 1)
      pool.push([S.D.h[i], !!S.D.v?.[i]]);
  }
  const t = mfx = { ...mfxBuild({ ...opt, thumbs: pool.slice(0, 3).map(([h]) => h) }), done: 0, flying: 0, lastGulp: 0,
                    folders: opt.folders || 0, to: opt.to || "" };
  t.root.classList.toggle("still", still);
  mfxSet(t, 0, total, 0);
  requestAnimationFrame(() => t.root.classList.add("on"));
  const t0 = performance.now();
  if (!still) {
    for (const st of t.stages) st.animate([{ transform: "translate(-50%, 140%)" }, { transform: "translate(-50%, -5%)" }, { transform: "translate(-50%, 0)" }],
                                          { duration: 460, easing: "cubic-bezier(.2,.9,.3,1.2)", fill: "both" });
    const open = (flap, to) => flap.animate([{ transform: "none" }, { transform: to }],
                                            { duration: 420, delay: 260, easing: "cubic-bezier(.3,1.5,.5,1)", fill: "forwards" });
    open(t.srcFlap, MFX_OPEN_SRC);
    open(t.dstFlap, MFX_OPEN);
    t.peek?.animate([{ transform: "translateY(10px)" }, { transform: "translateY(-12px)" }],
                    { duration: 420, delay: 300, easing: "cubic-bezier(.3,1.5,.5,1)", fill: "forwards" });
  }
  // What the person can see pops up from where it is and joins the flight.
  if (still) lifted.forEach(([g]) => g.remove());
  else {
    t.pending = 1;                                   // mfxClose waits for these to take off and land
    setTimeout(() => {
      lifted.forEach(([g, b], k) => {
        const src = g.querySelector("img")?.src;
        g.remove();
        mfxGather(t, src, b, Math.min(k * 30, 700));
      });
      t.pending = 0;
    }, 520);
  }
  // The flights follow the real move (user, iPhone 2026-12-13): one flight per moving item, each photo once, no fans of
  // copies. Item k leaves the source when its turn comes (k <= done), creeps across while the server works on it (a slow
  // move is a slow flight) and is pulled into the destination once the server counts it done.
  if (!pool.length) for (const [g] of lifted) { const m = /\/thumb\/([0-9a-f]{64})/.exec(g.querySelector("img")?.src || ""); if (m) pool.push([m[1], false]); }
  const nFly = pool.length ? total || pool.length : 0, live = new Map();   // k -> {a, dur, f}
  let next = 0, pace = 0;
  const tick = () => {
    if (!t.root.isConnected) { clearInterval(pace); return; }
    let starts = 0;                                    // catch up when far behind (a fast server), a few per tick
    while (next < nFly && next <= t.done && t.flying < 24 && starts < 3 && !document.hidden) {
      const [h, vid] = pool[next % pool.length], [sx, sy] = mfxMouthOf(t.srcSvg), w = 58;
      const p = mfxFly(t, `/thumb/${h}.webp`, { left: sx - w / 2, top: sy - w / 2, width: w, height: w },
                       { stream: true, vid, spread: nFly > 1 ? Math.random() * 1.2 - 0.6 : 0, paced: true });
      live.set(next, { a: p.anim, dur: p.dur, f: 0 });
      next++; starts++;
      mfxPuff(t);
    }
    for (const [k, fl] of live) {
      // Done: on to the end, in about 0.9 s. Working: ease towards 85 %, slower the longer it takes.
      const want = k < t.done ? 1 : 0.85, step = k < t.done ? 50 / 900 : (want - fl.f) * 0.025;
      fl.f = Math.min(want, fl.f + Math.max(0, Math.min(50 / 900, step)));
      fl.a.currentTime = fl.f * fl.dur;
      if (fl.f >= 1) { fl.a.finish(); live.delete(k); }
    }
    t.pending = next < nFly ? 1 : 0;                 // mfxClose waits for the rest to take off and land
    if (next >= nFly && !live.size) clearInterval(pace);
  };
  if (!still && nFly) {
    t.pending = 1;
    setTimeout(() => { if (t.root.isConnected) pace = setInterval(tick, 50); }, lifted.length ? 1100 : 640);
  }
  const poll = setInterval(async () => {
    try {
      const j = (await (await fetch("/api/state")).json()).move_job;
      if (j?.running && j.total) mfxSet(t, j.done, j.total, j.bytes);
    } catch {}
  }, 250);
  let res, err;
  try { res = await opt.request(); } catch (e) { err = e; }
  if (!err) t.done = Math.max(t.done, total);        // all there: the rest of the flights finish now
  // The grid reflows behind the overlay at once (opt.after), while the show finishes: no hole, no freeze.
  const after = !err && opt.after ? Promise.resolve().then(() => opt.after(res)).catch(e => console.error(e)) : null;
  // A fast server still gets a short, readable show: the flights across (a calm moment in still mode).
  if (!err) while (performance.now() - t0 < (still ? 700 : !pool.length ? 900 : lifted.length ? 2300 : 1700)) await fxWait(50);
  t.closed = true;
  clearInterval(poll);
  if (!err) { t.done = 0; mfxSet(t, total, total, res?.bytes); }
  await mfxClose(t, !err);
  await after;
  if (err) throw err;
  return res;
}

async function mfxClose(t, ok) {
  if (!t.root.classList.contains("still")) {
    t.srcFlap.animate([{ transform: MFX_OPEN_SRC }, { transform: "none" }], { duration: 300, easing: "ease-in-out", fill: "forwards" });
    t.peek?.animate([{ transform: "translateY(-12px)" }, { transform: "translateY(10px)" }], { duration: 300, fill: "forwards" });
    for (let k = 0; (t.pending || t.flying) && k < 120; k++) await fxWait(50);   // let the last ones land (max 6s)
    if (ok) {
      // Destination flap swings up past shut and settles; the folder squashes once and a tick draws on its front.
      await fxDone(t.dstFlap.animate([{ transform: MFX_OPEN }, { transform: "skewX(2deg) scaleY(1.06)", offset: 0.55 },
                                      { transform: "skewX(-1deg) scaleY(.98)", offset: 0.8 }, { transform: "none" }],
                                     { duration: 400, easing: "cubic-bezier(.5,0,.5,1)", fill: "forwards" }));
      for (const b of t.dstBodies) b.animate([{ transform: "scale(1,1)" }, { transform: "scale(1.06,.92)" }, { transform: "scale(1,1)" }],
                                             { duration: 240, easing: "ease-out" });
      t.root.classList.add("done");                   // the tick draws (a CSS transition on its dash)
      await fxWait(520);
    }
  } else if (ok) t.root.classList.add("done");
  if (!ok) mfxUnhide();
  t.root.classList.remove("on");
  await fxWait(reduceMotion.matches ? 200 : 280);    // the fade out (a plain fade in still mode too)
  t.root.remove();
  if (mfx === t) mfx = null;
}
