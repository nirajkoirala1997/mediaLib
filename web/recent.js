/* ---------- Recently added (desktop and phone) ----------
   Photos the library first indexed in the last 48 hours (server.RECENT_H), newest first, in a strip above the dated grid. The grid below
   is untouched: a new photo shows in both places, here by when it arrived and below by when it was taken.
   The server's own minute check indexes files copied in by Finder; this polls once a minute to show them, and
   not at all while the tab is hidden (it catches up the moment the tab is visible again). */
const RC = { data: null, stamp: "", day: "", all: false, seen: new Set(), timer: 0 };
const RC_POLL_MS = 60000;
const RC_ROWS = 2;                                      // collapsed: two rows, then "Show all"
const rcHome = $("#recent");

async function recentFetch() {
  if (!rcHome) return;
  try {
    const r = await fetch("/api/recent");
    if (!r.ok) return;
    const D = await r.json();
    if (D.stamp === RC.stamp && D.day === RC.day) return;          // nothing new: no redraw
    const grew = RC.data && D.id.some(x => !RC.data.id.includes(x));
    if (D.day !== RC.day) RC.all = false;                          // a new day starts collapsed, and empty
    Object.assign(RC, { data: D, stamp: D.stamp, day: D.day });
    // New photos also belong in the dated grid below: the usual quiet refresh keeps the top photo in place.
    if (grew && S.view === "photos" && typeof refreshSoon === "function") refreshSoon(true);
    recentSync();
  } catch { /* server stopped or restarting: the next poll retries */ }
}

function recentPoll() {
  clearTimeout(RC.timer);
  RC.timer = setTimeout(() => { if (!document.hidden) recentFetch(); recentPoll(); }, RC_POLL_MS);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) { recentFetch(); recentPoll(); } });

/* Show or hide the strip for the current view. Same scroll care as storiesSync: the grid is measured from
   space.offsetTop, so the strip growing while scrolled moves scrollTop by the same amount (no jump). */
function recentSync(fromLoad) {
  if (!rcHome) return;
  const n = RC.data?.id.length || 0;
  const want = route().view === "photos" && !hasFilter() && n > 0;
  const before = space.offsetTop, top0 = scroller.scrollTop;
  if (want) rcDraw(); else { rcHome.replaceChildren(); RC.cols = 0; }
  rcHome.hidden = !want;
  if (fromLoad) {                                       // photos.js lays out and restores scroll itself
    if (want) recentFetch();                             // after Hide / Delete / Move the strip drops them now
    return;
  }
  const delta = space.offsetTop - before;
  if (delta && top0 > 0) scroller.scrollTop = top0 + delta;
  if (delta && S.D) { render(); drawMarks(); }
}

function rcCols() {                                     // the grid's own columns and cell, so tiles line up
  const W = rcHome.clientWidth || space.clientWidth;
  return S.cols && S.cell ? { cols: S.cols, cell: S.cell }
    : { cols: Math.max(2, Math.round((W + GAP) / (ZOOM[S.zoom] + GAP))), cell: 0 };
}

function rcDraw() {
  const D = RC.data, n = D.id.length, { cols, cell } = rcCols();
  Object.assign(RC, { cols, cell });
  const cap = cols * RC_ROWS, shown = RC.all ? n : Math.min(n, cap);
  const head = el("div", "rc-head");
  head.append(el("h2", null, "Recently added"), el("small", null, "last 48 hours ·"), el("small", null, fmtN(n)));
  if (n > cap) {
    const more = el("button", "mx-btn small rc-more", RC.all ? "Show less" : `Show all ${fmtN(n)}`);
    more.type = "button";
    more.setAttribute("aria-expanded", String(RC.all));
    more.onclick = () => { RC.all = !RC.all; recentSync(); };
    head.append(more);
  }
  const grid = el("div", "rc-grid");
  grid.setAttribute("role", "list");
  grid.style.setProperty("--rc-cols", cols);
  if (cell) grid.style.setProperty("--rc-cell", `${cell}px`);
  const first = RC.seen.size === 0;                     // the first draw is not "new": only later arrivals fade in
  for (let k = 0; k < shown; k++) {
    const t = el("button", "tile rc-tile"), img = el("img");
    t.type = "button";
    t.dataset.id = D.id[k];
    t.setAttribute("role", "listitem");
    t.setAttribute("aria-label", D.v[k] ? "Video" : "Photo");
    img.alt = ""; img.decoding = "async"; img.draggable = false;
    img.onerror = () => t.classList.add("err");
    t.classList.toggle("pending", D.ok[k] === 0);
    t.classList.toggle("err", D.ok[k] === 2);
    t.classList.toggle("vid", !!D.v[k]);
    if (D.ok[k] === 1) img.src = `/thumb/${D.h[k]}.webp${D.ro?.[k] ? `?r=${D.ro[k]}` : ""}`;
    const chk = el("span", "chk");                      // a span: a button can't sit inside the tile's button
    chk.setAttribute("aria-hidden", "true");
    t.classList.toggle("sel", SEL.has(D.id[k]));
    t.append(img, el("span", "dur", D.v[k] ? dur(D.d[k]) : ""), chk);
    if (!first && !RC.seen.has(D.id[k])) t.classList.add("rc-new");
    grid.append(t);
  }
  for (const id of D.id) RC.seen.add(id);
  rcHome.replaceChildren(head, grid);
}

/* Selecting works as in the grid: the checkmark, Shift / ⌘ / Ctrl, or any click once something is selected adds to
   the same selection (SEL), so the selection bar's Hide, Delete, Move… act on strip photos too. Shift selects a run
   of the strip itself. Otherwise a click opens the usual viewer at that photo's place in the dated grid. */
let rcAnchor = null;
function recentToggle(id, range) {
  if (FSEL.size) FSEL.clear();
  const ids = RC.data?.id || [], a = ids.indexOf(rcAnchor), b = ids.indexOf(id);
  if (range && a >= 0 && b >= 0) for (let j = Math.min(a, b); j <= Math.max(a, b); j++) SEL.add(ids[j]);
  else if (SEL.has(id)) SEL.delete(id);
  else SEL.add(id);
  rcAnchor = id;
  selChanged();
}

function recentSelSync() {                              // organize.js selChanged() calls this
  for (const t of rcHome?.querySelectorAll(".rc-tile") || []) t.classList.toggle("sel", SEL.has(+t.dataset.id));
}

rcHome?.addEventListener("click", async e => {
  const t = e.target.closest(".rc-tile");
  if (!t) return;
  const id = +t.dataset.id;
  if (e.target.closest(".chk") || SEL.size || e.shiftKey || e.metaKey || e.ctrlKey) return recentToggle(id, e.shiftKey);
  let i = S.D?.id.indexOf(id) ?? -1;
  if (i < 0) { await refreshReady(); i = S.D?.id.indexOf(id) ?? -1; }   // arrived since the grid was fetched
  if (i >= 0) openLB(i);
  else toast("This photo is still being added. Try again in a moment.");
});

// photos.js calls this after every layout: zoom or a resize changes the grid's columns and cell, and the strip
// follows so its tiles stay the same size as the grid's and two rows still means two rows.
function recentFit() {
  if (!rcHome || rcHome.hidden || !RC.data) return;
  const { cols, cell } = rcCols();
  if (cols !== RC.cols || cell !== RC.cell) recentSync();
}

recentFetch();
recentPoll();
