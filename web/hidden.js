"use strict";
/* Hidden photos (PLAN 3.5): Hide from the viewer (H) or a selection, Un-hide in the Hidden view (#hidden).
   Hidden files move into Photos/.photolib-hidden/ (journaled, Undo in the toast) and leave every other view.
   This computer and Admin phones only; the server refuses Guests either way.
   Hide asks where: Hidden, or Personal (password-locked, personal.js). From Hidden, "Move to Personal…"; from
   Personal, "Move to Hidden" and Un-hide.
   Uses globals from photos.js / organize.js / personal.js (perChooseTier, perEnsureUnlocked): S, SEL, LB, route, post, ask, esc, toast, fmtN, reloadView, closeLB,
   selChanged, selAnchor, tidyEmptied, goneNote, undoMove, lastBatch, lastVerb, readOnly, $. Prefix: hid. */

// Where Hide makes sense: not in the Hidden view itself, the Trash, Memories (read only) or Organised (proposals).
const hidCanHide = () => !["hidden", "personal", "trash", "memories", "organised"].includes(S.view);
const hidInTier = () => S.view === "hidden" || S.view === "personal";

// target: "hidden" | "personal"; none: ask (Hide from a normal view). Across tiers: Hidden <-> Personal.
async function hidHide(ids, confirm = [], target = null) {
  if (!ids.length) return;
  const across = target && hidInTier() && target !== S.view;
  if (!across && !hidCanHide()) return;
  if (!target) {
    target = await perChooseTier(ids.length);
    if (!target) return;
  }
  if (target === "personal" && !(await perEnsureUnlocked())) return;
  let pv;
  try { pv = await post("/api/hide", { ids, confirm, preview: true, target }); }
  catch (e) {
    const folders = e.body?.confirm;
    if (!folders) return toast(`Couldn't hide: ${e.message}`);
    const names = folders.map(f => `<b>${esc(f)}</b>`).join(", ");
    const ok = await ask(`Hide from ${folders.length > 1 ? "your own folders" : `“${folders[0]}”`}?`,
      `${names} ${folders.length > 1 ? "are folders" : "is a folder"} you organised by hand. The photos move into ` +
      `the hidden folder; Un-hide puts them back exactly where they were.`, "Hide");
    return ok ? hidHide(ids, folders, target) : undefined;
  }
  let res;
  try { res = await post("/api/hide", { ids, confirm, target }); }
  catch (e) { await reloadView(); return toast(`Couldn't hide: ${e.message}`); }
  lastBatch = res.batch; lastVerb = "Un-hid";
  SEL.clear(); selAnchor = null; selChanged();
  if (!LB.el.hidden) closeLB(true);
  await reloadView();                                   // reflow first: the empty-folder question sits over a clean grid
  const gone = await tidyEmptied(res);
  let msg = target === "personal" ? `Moved ${fmtN(res.hidden)} to Personal` : across
    ? `Moved ${fmtN(res.hidden)} to Hidden` : `Hid ${fmtN(res.hidden)}`;
  if (pv.copies) msg += ` (with ${fmtN(pv.copies)} cop${pv.copies > 1 ? "ies" : "y"})`;
  if (res.failed.length) msg += ` · ${res.failed.length} couldn't be moved`;
  toast(msg + goneNote(gone), "Undo", () => undoMove(res.batch, "Un-hid"));
}

async function hidUnhide(ids) {
  if (!ids.length || !hidInTier()) return;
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
  else if (act === "topersonal") hidHide([...SEL], [], "personal");
  else if (act === "tohidden") hidHide([...SEL], [], "hidden");
});
$("[data-act=hide]", LB.el)?.addEventListener("click", () => hidHide([S.D.id[LB.i]]));
$("[data-act=unhide]", LB.el)?.addEventListener("click", () => hidUnhide([S.D.id[LB.i]]));
$("[data-act=topersonal]", LB.el)?.addEventListener("click", () => hidHide([S.D.id[LB.i]], [], "personal"));
$("[data-act=tohidden]", LB.el)?.addEventListener("click", () => hidHide([S.D.id[LB.i]], [], "hidden"));
document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey || e.key.toLowerCase() !== "h" || e.target.closest?.("input, textarea")) return;
  if (document.body.classList.contains("guest")) return;
  const ids = !LB.el.hidden ? [S.D.id[LB.i]] : [...SEL];
  if (!ids.length) return;
  e.preventDefault(); e.stopImmediatePropagation();
  hidInTier() ? hidUnhide(ids) : hidHide(ids);
}, true);

// A Guest phone has no Hidden view (the server refuses /api/hidden): a typed #hidden goes to the Library hub.
function hidGuestGuard() {
  if (document.body.classList.contains("guest") && location.hash === "#hidden") location.replace("#library");
}
addEventListener("hashchange", hidGuestGuard);    // and once the role is known (mobile.js)
