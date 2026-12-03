"use strict";
/* Hidden photos (PLAN 3.5): Hide from the viewer (H) or a selection, Un-hide in the Hidden view (#hidden).
   Hidden files move into Photos/.photolib-hidden/ (journaled, Undo in the toast) and leave every other view.
   This computer and Admin phones only; the server refuses Guests either way.
   Uses globals from photos.js / organize.js: S, SEL, LB, route, post, ask, esc, toast, fmtN, reloadView, closeLB,
   selChanged, selAnchor, tidyEmptied, goneNote, undoMove, lastBatch, lastVerb, readOnly, $. Prefix: hid. */

const HID_NOTE = "hiddenNoteSeen";

// Where Hide makes sense: not in the Hidden view itself, the Trash, Memories (read only) or Organised (proposals).
const hidCanHide = () => !["hidden", "trash", "memories", "organised"].includes(S.view);

async function hidFirstUse() {
  if (localStorage[HID_NOTE]) return true;
  const ok = await ask("Hide photos?",
    "Hidden photos leave Photos, Search, Memories, Stories, People, Albums and Folders, and phones connected as " +
    "Guest never see them. You find them under <b>Hidden</b>.<p><b>Hidden is not locked.</b> The files stay on the " +
    "drive in a hidden folder: anyone with the drive and a file manager's “show hidden files” can open them.</p>",
    "Hide", "Cancel");
  if (ok) localStorage[HID_NOTE] = "1";
  return ok;
}

async function hidHide(ids, confirm = []) {
  if (!ids.length || !hidCanHide()) return;
  if (!confirm.length && !(await hidFirstUse())) return;
  let pv;
  try { pv = await post("/api/hide", { ids, confirm, preview: true }); }
  catch (e) {
    const folders = e.body?.confirm;
    if (!folders) return toast(`Couldn't hide: ${e.message}`);
    const names = folders.map(f => `<b>${esc(f)}</b>`).join(", ");
    const ok = await ask(`Hide from ${folders.length > 1 ? "your own folders" : `“${folders[0]}”`}?`,
      `${names} ${folders.length > 1 ? "are folders" : "is a folder"} you organised by hand. The photos move into ` +
      `the hidden folder; Un-hide puts them back exactly where they were.`, "Hide");
    return ok ? hidHide(ids, folders) : undefined;
  }
  let res;
  try { res = await post("/api/hide", { ids, confirm }); }
  catch (e) { await reloadView(); return toast(`Couldn't hide: ${e.message}`); }
  lastBatch = res.batch; lastVerb = "Un-hid";
  SEL.clear(); selAnchor = null; selChanged();
  if (!LB.el.hidden) closeLB(true);
  await reloadView();                                   // reflow first: the empty-folder question sits over a clean grid
  const gone = await tidyEmptied(res);
  let msg = `Hid ${fmtN(res.hidden)}`;
  if (pv.copies) msg += ` (with ${fmtN(pv.copies)} cop${pv.copies > 1 ? "ies" : "y"})`;
  if (res.failed.length) msg += ` · ${res.failed.length} couldn't be moved`;
  toast(msg + goneNote(gone), "Undo", () => undoMove(res.batch, "Un-hid"));
}

async function hidUnhide(ids) {
  if (!ids.length || S.view !== "hidden") return;
  let res;
  try { res = await post("/api/unhide", { ids }); }
  catch (e) { await reloadView(); return toast(`Couldn't un-hide: ${e.message}`); }
  lastBatch = res.batch; lastVerb = "Hid again";
  SEL.clear(); selAnchor = null; selChanged();
  if (!LB.el.hidden) closeLB(true);
  await reloadView();
  let msg = `Back in your library: ${fmtN(res.unhidden)}`;
  if (res.failed.length) msg += ` · ${res.failed.length} couldn't be moved`;
  toast(msg, "Undo", () => undoMove(res.batch, "Hid again"));
}

$("#selbar").addEventListener("click", e => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "hide") hidHide([...SEL]);
  else if (act === "unhide") hidUnhide([...SEL]);
});
$("[data-act=hide]", LB.el)?.addEventListener("click", () => hidHide([S.D.id[LB.i]]));
$("[data-act=unhide]", LB.el)?.addEventListener("click", () => hidUnhide([S.D.id[LB.i]]));
document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey || e.key.toLowerCase() !== "h" || e.target.closest?.("input, textarea")) return;
  if (document.body.classList.contains("guest")) return;
  const ids = !LB.el.hidden ? [S.D.id[LB.i]] : [...SEL];
  if (!ids.length) return;
  e.preventDefault(); e.stopImmediatePropagation();
  S.view === "hidden" ? hidUnhide(ids) : hidHide(ids);
}, true);

// A Guest phone has no Hidden view (the server refuses /api/hidden): a typed #hidden goes to the Library hub.
function hidGuestGuard() {
  if (document.body.classList.contains("guest") && location.hash === "#hidden") location.replace("#library");
}
addEventListener("hashchange", hidGuestGuard);    // and once the role is known (mobile.js)
