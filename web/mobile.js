"use strict";
/* Mobile shell: the page Connect Phone serves at /. It owns only layout and navigation:
   the bottom tabs, the header (title, back, filter chips, search bar), the Library hub (#library), a fixed column count,
   the touch date scrubber, and the phone's Back gesture closing whatever is open.
   The views themselves are photos.js / memories.js / albums.js / people.js / organised.js, unchanged.
   Gestures (2.7b): grid pinch for 2–7 columns; in the viewer a swipe carousel, drag down to close, pinch and
   double-tap zoom with pan, long-press for Live Photos, tap to hide the buttons. The maths is in gestures.js (G).
   Uses globals from photos.js: $, el, S, LB, route, load, goUp, pollStatus, relayout, render, drawMarks, anchor, show,
   closeLB, toggleLive, prevURL, lbMedia, space, searchBox, searchForm, scroller, scrub, reduceMotion;
   toggleSelect / SEL from organize.js, and UP from upload.js. Top-level names here start with M / m. */

const M = { session: null, role: null, searchOpen: false, cols: 4 };

/* ---------- session expired (P1.6) ----------
   The phone listener answers 401 + X-Photolib-Session: expired once the session is gone (idle timeout, Disconnect
   on the Mac, a new code). The first such answer, from any request or upload, replaces the page with one screen. */
function mExpired() {
  if (document.getElementById("m-expired")) return;
  const box = el("div", "m-expired");
  box.id = "m-expired";
  box.setAttribute("role", "alertdialog");
  box.setAttribute("aria-modal", "true");
  box.setAttribute("aria-labelledby", "m-expired-t");
  box.innerHTML = `<div class="m-expired-in">${icon("phone")}
    <h2 id="m-expired-t">This phone is no longer connected</h2>
    <p>Scan the QR code on the computer again: on the computer, open Photos and press <b>Connect Phone</b>.</p>
    <button type="button" class="mx-btn primary">I've scanned it · Reload</button></div>`;
  box.querySelector("button").onclick = () => location.replace("/");
  document.body.append(box);
  document.body.classList.add("m-is-expired");
  for (const v of document.querySelectorAll("video")) v.pause();
}
const mIsExpired = (status, header) => status === 401 && header === "expired";
{
  const f = window.fetch;
  window.fetch = async (...a) => {
    const r = await f(...a);
    if (mIsExpired(r.status, r.headers.get("X-Photolib-Session"))) mExpired();
    return r;
  };
  const send = XMLHttpRequest.prototype.send;                 // uploads (upload.js) use XHR
  XMLHttpRequest.prototype.send = function (...a) {
    this.addEventListener("loadend", () => {
      if (mIsExpired(this.status, this.getResponseHeader("X-Photolib-Session"))) mExpired();
    });
    return send.apply(this, a);
  };
}
const M_COLS = [2, 7];                                   // pinch range (2.7b steps through it)
const M_TITLES = { photos: "Photos", search: "Search", favourites: "Favourites", albums: "Albums", people: "People", places: "Places",
                   memories: "Memories", folders: "Folders", organised: "Clean up", trash: "Trash", hidden: "Hidden", personal: "Personal", library: "More", pp: "Places & People", unreadable: "Can't be read" };
// Bottom tabs (P4.A1): Photos · Albums · Places & People · Favourites · More. More holds the #library hub and
// every view it opens (photos.js HUB_KIDS, Folders too).
const M_PP = new Set(["pp", "people", "places"]);

/* ---------- columns: a fixed count instead of the desktop's target tile size ---------- */
function mSetCols(n, keepAnchor = true) {
  n = Math.min(M_COLS[1], Math.max(M_COLS[0], Math.round(n) || 4));
  M.cols = S.fixedCols = n;
  localStorage.mobileCols = n;
  if (S.D) relayout(!keepAnchor);
}
M.cols = S.fixedCols = Math.min(M_COLS[1], Math.max(M_COLS[0], +localStorage.mobileCols || 4));
LB.info = false;                                         // on a phone the Info sheet covers the buttons: start closed
// --lbbar (the height the button bar takes) is measured by photos.js.

/* ---------- filter chips drive the hidden selects photos.js already listens to ---------- */
const mChips = $("#filters");
function mSyncChips() {
  const type = $("#ftype").value, fav = $("#ffav").checked, star = $("#fstars").value !== "0";
  for (const b of mChips.querySelectorAll("[data-chip]")) {
    const c = b.dataset.chip;
    const on = c === "all" ? type === "all" && !fav && !star : c === "fav" ? fav : c === "star" ? star : type === c;
    b.setAttribute("aria-pressed", String(on));
  }
  // A dot on 🔍 while a filter or date range is on: the chips live in the closed search sheet.
  const dated = Boolean($("#ffrom").value || $("#fto").value);
  $("#m-search").classList.toggle("m-dot", fav || star || type !== "all" || dated);
}
mChips.addEventListener("click", e => {
  const c = e.target.closest("[data-chip]")?.dataset.chip;
  if (!c) return;
  const set = (node, prop, v) => { if (node[prop] !== v) { node[prop] = v; node.dispatchEvent(new Event("change")); } };
  if (c === "all") { set($("#ffav"), "checked", false); set($("#fstars"), "value", "0"); set($("#ftype"), "value", "all"); }
  else if (c === "fav") set($("#ffav"), "checked", !$("#ffav").checked);
  else if (c === "star") set($("#fstars"), "value", $("#fstars").value === "0" ? "1" : "0");
  else set($("#ftype"), "value", $("#ftype").value === c ? "all" : c);
  mSyncChips();
});

/* ---------- header and tabs follow the route ---------- */
function mTab(r) {
  if (M_PP.has(r.view)) return "pp";
  if (r.view === "albums" || r.view === "favourites") return r.view;
  if (r.view === "library" || r.view === "folders" || HUB_KIDS.has(r.view)) return "more";
  return "photos";                                       // the timeline and search results
}
// m-sub: below a view's top level (an album, a person, a folder): the view's own breadcrumbs show.
function mSub(r) {
  return Boolean(r.albumId || r.personId || r.eventId || r.view === "search"
    || (r.view === "folders" && r.folder !== ROOT_DIR) || (r.view === "organised" && r.mode !== "tree")
    || (r.view === "organised" && r.opath));
}
// m-deep: Back shows. Also at the top of a view opened from the Library hub (Back returns to the hub).
const mDeep = r => mSub(r) || (HUB_KIDS.has(r.view) && !HUB_TABS.has(r.view));
function mSync() {
  const r = route(), tab = mTab(r);
  for (const a of document.querySelectorAll("#m-tabs a")) {
    a.classList.toggle("on", a.dataset.tab === tab);
    if (a.dataset.tab === tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  $("#m-title").textContent = M_TITLES[r.view] || "Photos";
  const deep = mDeep(r);
  $("#m-back").hidden = !deep;
  document.body.classList.toggle("m-deep", deep);
  document.body.classList.toggle("m-sub", mSub(r));
  $("#searchform").hidden = !M.searchOpen;
  document.body.classList.toggle("m-searching", M.searchOpen);
  $("#m-search").setAttribute("aria-expanded", String(M.searchOpen));
  document.body.dataset.view = r.view;
  mSyncChips();
  mHubShow(HUB_PAGE(r.view) ? r.view : null);
}
window.addEventListener("hashchange", () => { M.searchOpen = false; mSync(); });
$("#m-back").addEventListener("click", () => goUp());

/* ---------- search sheet: 🔍 opens the search box, Dates and the filter chips over the whole screen ---------- */
function mSearch(open) {
  if (open && searchBox.hidden) return toast("Search isn't ready: the library has no photos yet");
  M.searchOpen = open;
  mSync();
  if (open) searchBox.focus(); else searchBox.blur();
}
$("#m-search").addEventListener("click", () => mSearch(!M.searchOpen));
$("#m-sclose").addEventListener("click", () => mSearch(false));

$("#m-tabs").addEventListener("click", e => {
  const a = e.target.closest("a[data-tab]");
  if (!a) return;
  M.searchOpen = false;
  // Tapping the tab you're on goes to its top (Google Photos does the same).
  const here = mTab(route()) === a.dataset.tab;
  if (here && location.hash === a.getAttribute("href").replace(/^#$/, "")) {
    e.preventDefault();
    scroller.scrollTo({ top: 0, behavior: reduceMotion.matches ? "auto" : "smooth" });
  }
  mSync();
});
searchBox.addEventListener("keydown", e => {
  if (e.key === "Escape") mSearch(false);
});
searchForm.addEventListener("submit", () => mSearch(false));         // close the sheet; photos.js routes the query

/* ---------- the phone's hub pages, both in #m-hub ----------
   More (#library): quick tiles (Folders, Memories, Hidden, Personal, Trash, Theme), then Memories & trips.
   Places & People (#pp): a People row and a Places row, each with View all. */
const mHub = $("#m-hub");
const mJSON = u => fetch(u, { signal: vcTimeout(30000) }).then(r => r.ok ? r.json() : null).catch(() => null);
let mHubSeq = 0;
function mHubShow(view) {
  mHub.hidden = !view;
  if (view === "pp") mPPDraw();
  else if (view) mHubDraw();
}
function mHubSection(title, href, cls, extra) {
  const sec = el("section", `hub-sec ${cls}`), head = el("header", "hub-head"), row = el("div", "hub-row");
  head.append(el("h2", null, title));
  if (extra) head.append(extra);
  const all = el("a", "hub-all", "View all");
  all.href = href;
  all.setAttribute("aria-label", `View all ${title.toLowerCase()}`);
  head.append(all);
  row.append(...Array.from({ length: 3 }, () => el("span", "hub-skel")));   // until the data is in
  sec.append(head, row);
  return [sec, row];
}
function mHubTile(href, ic, label, sub, cls = "") {
  const a = el("a", `hub-tile ${cls}`);
  a.href = href;
  const badge = el("span", "hub-ic");
  badge.innerHTML = icon(ic);
  const txt = el("span", "hub-txt");
  txt.append(el("b", null, label), el("small", null, sub));
  a.append(badge, txt);
  return a;
}
const mPlural = (n, one, many) => `${fmtN(n)} ${n === 1 ? one : many}`;
async function mHubDraw() {
  const seq = ++mHubSeq;
  const st = M.state || {};
  const quick = el("div", "hub-quick");
  const memTile = mHubTile("#memories", "sparkle", "Memories", "Stories and trips");
  // Each tile by name, never by position: the order can change, the counts must not land on the wrong one.
  const mCount = (n, none) => n ? mPlural(n, "item", "items") : none;
  const hidTile = mHubTile("#hidden", "eyeoff", "Hidden", st.hidden != null ? mCount(st.hidden, "Nothing hidden") : "Out of sight", "admin-only");
  const trashTile = mHubTile("#trash", "trash", "Trash", st.trash != null ? mCount(st.trash, "Empty") : "Deleted items", "admin-only");
  const pst = st.personal;                              // no count until unlocked (the server sends none)
  const perTile = mHubTile("#personal", "lock", "Personal", pst?.unlocked ? mCount(pst.count, "Unlocked") : "Locked", "admin-only");
  // Theme: the full list (the top bar's ☀/🌙 only flips day and night).
  const themeTile = mHubTile("#", "theme", "Theme", THEMES.find(t => t[0] === document.documentElement.dataset.theme)?.[1] || "Colours");
  themeTile.classList.add("hub-theme");
  themeTile.setAttribute("aria-haspopup", "menu");
  themeTile.onclick = e => { e.preventDefault(); themeMenu(themeTile); };
  // P4.A3: no Clean up tile: sorting folders, duplicates and Inbox review are computer work.
  quick.append(mHubTile("#folders", "folder", "Folders", "As on the disk"), memTile, hidTile, perTile, trashTile, themeTile);
  const [memSec, memRow] = mHubSection("Memories & trips", "#memories", "hub-mem");
  mHub.replaceChildren(quick, memSec);

  mJSON("/api/state").then(s => {
    if (seq !== mHubSeq || !s) return;
    M.state = s;
    if (s.hidden != null) hidTile.querySelector("small").textContent = mCount(s.hidden, "Nothing hidden");   // null: Guest
    trashTile.querySelector("small").textContent = mCount(s.trash, "Empty");
    if (s.personal) perTile.querySelector("small").textContent = s.personal.unlocked ? mCount(s.personal.count, "Unlocked") : "Locked";
  });
  stLoad().then(data => {
    if (seq !== mHubSeq) return;
    const stories = data?.stories || [];
    memTile.querySelector("small").textContent = !stories.length ? "Stories and trips"
      : stAllSeen() ? "All caught up" : mPlural(stories.length, "story today", "stories today");
    const trips = (data?.events || []).filter(e => e.kind === "trip").slice(0, 10).map(e => {
      const c = el("a", "hub-cover trip");
      c.href = `#memories/${e.id}`;
      if (e.cover) { const img = el("img"); img.alt = ""; img.loading = "lazy"; img.decoding = "async"; img.src = `/thumb/${e.cover}.webp`; c.append(img); }
      const cap = el("span", "hub-cap");
      cap.append(el("b", null, e.title || e.name), el("small", null, [e.title && e.name, e.year, e.place && !e.name.includes(e.place) ? e.place : null].filter(Boolean).join(" · ")));
      c.append(cap);
      return c;
    });
    memRow.replaceChildren(...stories.map((s, k) => stCard(s, k, "hub")), ...trips);
    memRow.classList.add("st-row");
    memRow.dataset.size = "hub";
    if (!stories.length && !trips.length) {
      const hint = el("a", "hub-hint");
      hint.href = "#memories";
      hint.innerHTML = `<span class="hub-ic">${icon("sparkle")}</span>`;
      hint.append(el("b", null, "No stories today"), el("small", null, "Past trips and this day in earlier years show here"));
      memRow.replaceChildren(hint);
    }
    stPaintSeen();
  });
}
// Places & People (#pp): People first (named only), then the places with the most photos.
function mPPDraw() {
  const seq = ++mHubSeq;
  const [pplSec, pplRow] = mHubSection("People", "#people", "hub-people");
  const [plSec, plRow] = mHubSection("Places", "#places", "hub-places");
  mHub.replaceChildren(pplSec, plSec);
  vcData({ view: "people" }).then(d => {
    if (seq !== mHubSeq) return;
    const named = (d?.people || []).filter(p => !p.auto && !p.hidden);
    pplRow.replaceChildren(...named.slice(0, 16).map(p => {
      const c = el("a", "hub-person");
      c.href = `#people/${p.id}`;
      const face = el("span", "hub-face");
      if (p.cover) { const img = el("img"); img.alt = ""; img.loading = "lazy"; img.decoding = "async"; img.src = `/face/${pickCover(`person:${p.id}`, p.covers, p.cover)}.webp`; face.append(img); }
      c.append(face, el("b", null, p.name), el("small", null, mPlural(p.photos, "photo", "photos")));
      return c;
    }));
    if (!named.length) {
      const hint = el("a", "hub-hint");
      hint.href = "#people";
      hint.innerHTML = `<span class="hub-ic">${icon("people")}</span>`;
      hint.append(el("b", null, d?.faces ? "Name the people you see most" : "No faces found yet"),
                  el("small", null, d?.faces ? "Open People and give a group a name" : "The computer's face scan finds them"));
      pplRow.replaceChildren(hint);
    }
  }).catch(() => {
    if (seq !== mHubSeq) return;
    const retry = el("button", "mx-btn", "Retry People");
    retry.onclick = mPPDraw;
    pplRow.replaceChildren(retry);
  });
  mJSON("/api/places").then(d => {
    if (seq !== mHubSeq) return;
    const cities = (d?.cities || []).slice().sort((a, b) => b.count - a.count).slice(0, 12);
    const list = cities.length ? cities : (d?.countries || []).slice(0, 12);
    plRow.replaceChildren(...list.map(c => {
      const a = el("a", "hub-cover");
      a.href = c.city ? plHref(c.country, c.city) : plHref(c.country);
      if (c.cover) { const img = el("img"); img.alt = ""; img.loading = "lazy"; img.decoding = "async"; img.src = `/thumb/${c.cover}.webp`; a.append(img); }
      else a.classList.add("blank");
      const cap = el("span", "hub-cap");
      cap.append(el("b", null, c.city || c.country), el("small", null, [c.city ? c.country : null, mPlural(c.count, "item", "items")].filter(Boolean).join(" · ")));
      a.append(cap);
      return a;
    }));
    if (!list.length) {
      const hint = el("a", "hub-hint");
      hint.href = "#places";
      hint.innerHTML = `<span class="hub-ic">${icon("pin")}</span>`;
      hint.append(el("b", null, "No places yet"), el("small", null, "Photos with a location show here"));
      plRow.replaceChildren(hint);
    }
  });
}
mHub.addEventListener("click", e => {
  const c = e.target.closest(".st-card[data-k]");
  if (c) stOpen(+c.dataset.k, c);
});

/* ---------- Back gesture: closes the viewer, a sheet or a story before it leaves the view ---------- */
const M_OVERLAYS = [LB.el, STP, ...document.querySelectorAll(".fb-scrim")];
const mOpen = () => M_OVERLAYS.filter(o => !o.hidden);
let mPopped = 0;                                         // Back presses whose overlay hasn't finished closing
const mWatch = new MutationObserver(recs => {
  for (const rec of recs) {
    const nowOpen = !rec.target.hidden, wasOpen = rec.oldValue === null;
    if (nowOpen === wasOpen) continue;
    if (nowOpen) history.pushState({ mOverlay: true }, "");
    else if (mPopped) mPopped--;                         // closed by Back: its entry is already gone
    else if (history.state?.mOverlay) history.back();    // closed by a button or Escape: drop our entry
  }
});
for (const o of M_OVERLAYS) mWatch.observe(o, { attributes: true, attributeFilter: ["hidden"], attributeOldValue: true });
window.addEventListener("popstate", () => {
  if (!mOpen().length) return;
  mPopped++;
  // Each module closes its own overlay (topmost first) on Escape: one code path for the keyboard and Back.
  document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
});

/* ---------- date scrubber: shown while scrolling or dragging, bubble while dragging ---------- */
let mScrollTimer = 0;
scroller.addEventListener("scroll", () => {
  document.body.classList.add("m-scrolling");
  clearTimeout(mScrollTimer);
  mScrollTimer = setTimeout(() => { if (!scrub.classList.contains("drag")) document.body.classList.remove("m-scrolling"); }, 1400);
}, { passive: true });
scrub.addEventListener("pointerdown", () => { scrub.classList.add("drag"); document.body.classList.add("m-scrolling"); });
for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) scrub.addEventListener(ev, () => {
  scrub.classList.remove("drag");
  $(".tip", scrub).hidden = true;
  clearTimeout(mScrollTimer);
  mScrollTimer = setTimeout(() => document.body.classList.remove("m-scrolling"), 1400);
});

/* ---------- grid pinch: 2 … 7 columns, the photo under the fingers stays put ---------- */
const mTouchMid = ts => ({ x: (ts[0].clientX + ts[1].clientX) / 2, y: (ts[0].clientY + ts[1].clientY) / 2 });
const mTouchDist = ts => Math.hypot(ts[0].clientX - ts[1].clientX, ts[0].clientY - ts[1].clientY) || 1;
let mPinch = null;

function mGridAnchor(mid) {
  // The tile under the fingers, and how far down it they are, so the re-layout can put it back.
  const t = document.elementFromPoint(mid.x, mid.y)?.closest?.(".tile");
  if (t) {
    const b = t.getBoundingClientRect();
    return { i: +t.dataset.i, frac: Math.min(1, Math.max(0, (mid.y - b.top) / b.height)) };
  }
  const a = anchor();                                    // between rows or on a header: the top photo
  return a ? { i: a.i, frac: 0 } : null;
}

function mGridCommit(cols, mid) {
  const a = mGridAnchor(mid), sr = scroller.getBoundingClientRect();
  M.cols = S.fixedCols = cols;
  localStorage.mobileCols = cols;
  relayout(true);
  if (a && S.rows.length) {
    scroller.scrollTop = G.keepUnder(S.rows[S.rowOf[a.i]].y, S.cell, a.frac, mid.y - sr.top, space.offsetTop);
    render();
    drawMarks();
  }
}

scroller.addEventListener("touchstart", e => {
  if (e.touches.length !== 2 || !S.D || !S.n || !space.offsetHeight) return;
  if ([...e.touches].some(t => t.target.closest?.(".pl-map"))) return;   // two fingers on the map zoom the map
  mPinch = { d0: mTouchDist(e.touches), cols0: M.cols, cols: M.cols };
  space.style.transition = "none";
}, { passive: true });
scroller.addEventListener("touchmove", e => {
  if (!mPinch || e.touches.length !== 2) return;
  e.preventDefault();                                    // no page zoom, no scroll while pinching
  const scale = mTouchDist(e.touches) / mPinch.d0, mid = mTouchMid(e.touches);
  const cols = G.colStep(mPinch.cols0, scale, M_COLS[0], M_COLS[1]);
  if (cols !== mPinch.cols) { mPinch.cols = cols; mGridCommit(cols, mid); }
  const sb = space.getBoundingClientRect();
  space.style.transformOrigin = `${mid.x - sb.left}px ${mid.y - sb.top}px`;
  space.style.transform = `scale(${G.residual(mPinch.cols0, mPinch.cols, scale)})`;
}, { passive: false });
function mPinchEnd(e) {
  if (!mPinch || e.touches.length) return;
  mPinch = null;
  space.style.transition = reduceMotion.matches ? "none" : `transform 200ms ${EASE_OUT}`;
  space.style.transform = "";
}
scroller.addEventListener("touchend", mPinchEnd);
scroller.addEventListener("touchcancel", mPinchEnd);

/* ---------- viewer: swipe carousel, drag down to close, pinch / double-tap zoom, pan, long-press Live ---------- */
const MV = { z: 1, px: 0, py: 0, mode: null, t0: null, last: null, strip: null, tapAt: 0, tapTimer: 0,
             pressTimer: 0, pressedLive: false, busy: false };
const mvImg = () => lbMedia.querySelector("img");
const mvEase = EASE_OUT;

function mvApply(animate) {
  const img = mvImg();
  if (!img) return;
  img.style.transition = animate && !reduceMotion.matches ? `transform 220ms ${mvEase}` : "none";
  img.style.transform = MV.z === 1 && !MV.px && !MV.py ? "" : `translate(${MV.px}px, ${MV.py}px) scale(${MV.z})`;
  LB.el.classList.toggle("m-zoomed", MV.z > 1);
}
function mvClamp() {
  const img = mvImg(), box = lbMedia.getBoundingClientRect();
  if (!img) return;
  MV.z = G.clampScale(MV.z);
  if (MV.z < 1.04) { MV.z = 1; MV.px = MV.py = 0; return; }
  // A turned Original (mOrigFit) is drawn sideways: its on-screen width is its layout height.
  const side = /^(90|270)deg$/.test(img.style.rotate), w = side ? img.clientHeight : img.clientWidth, h = side ? img.clientWidth : img.clientHeight;
  Object.assign(MV, (({ x, y }) => ({ px: x, py: y }))(G.clampPan(MV.px, MV.py, MV.z, w, h, box.width, box.height)));
}
// A new photo (show(), Live, closing) starts unzoomed, and the drag styles go.
new MutationObserver(() => {
  MV.z = 1; MV.px = MV.py = 0;
  LB.el.classList.remove("m-zoomed");
}).observe(lbMedia, { childList: true });
const mvFocal = p => {                                   // a point relative to the centre of the photo's box
  const b = lbMedia.getBoundingClientRect();
  return { x: p.x - (b.left + b.width / 2), y: p.y - (b.top + b.height / 2) };
};

function mvZoomTo(z, p) {
  const f = mvFocal(p), n = G.zoomAt(MV.z, MV.px, MV.py, f.x, f.y, z);
  MV.z = z; MV.px = n.x; MV.py = n.y;
  mvClamp();
  mvApply(true);
}

/* Neighbours ride along while swiping, so the next photo slides in rather than popping in. */
function mvGhost(j) {
  const g = el("div", "m-ghost");
  if (j < 0 || j >= S.n) return g;
  if (S.D.ok[j] === 1) {
    const img = new Image();
    img.alt = ""; img.draggable = false; img.src = prevURL(j);
    g.append(img);
  }
  return g;
}
function mvStrip() {
  if (MV.strip) return MV.strip;
  const prev = mvGhost(LB.i - 1), next = mvGhost(LB.i + 1);
  for (const g of [prev, next]) Object.assign(g.style, {             // the same box as the photo
    top: `${lbMedia.offsetTop}px`, left: `${lbMedia.offsetLeft}px`,
    width: `${lbMedia.clientWidth}px`, height: `${lbMedia.clientHeight}px`, paddingTop: getComputedStyle(lbMedia).paddingTop });
  MV.strip = { prev, next };
  LB.el.append(prev, next);
  return MV.strip;
}
function mvSlide(dx, animate) {
  const W = lbMedia.clientWidth, tr = animate && !reduceMotion.matches ? `transform 240ms ${mvEase}` : "none";
  lbMedia.style.transition = tr;
  lbMedia.style.transform = dx ? `translateX(${dx}px)` : "";
  if (!MV.strip) return;
  for (const [g, off] of [[MV.strip.prev, -W - 16], [MV.strip.next, W + 16]]) {
    g.style.transition = tr;
    g.style.transform = `translateX(${dx + off}px)`;
  }
}
function mvDropStrip() {
  if (!MV.strip) return;
  MV.strip.prev.remove(); MV.strip.next.remove();
  MV.strip = null;
}
function mvSettle(dir) {
  const W = lbMedia.clientWidth;
  MV.busy = true;
  mvSlide(dir ? -dir * (W + 16) : 0, true);
  setTimeout(() => {
    const ghost = dir && (dir > 0 ? MV.strip?.next : MV.strip?.prev)?.querySelector("img");
    if (dir) show(LB.i + dir, ghost?.complete && ghost.naturalWidth ? ghost : undefined);   // the ghost becomes the photo
    mvSlide(0, false);
    mvDropStrip();
    MV.busy = false;
  }, reduceMotion.matches ? 0 : 240);     // = mvSlide's transition: unlock as soon as it lands
}

function mvDim(a) {
  LB.el.style.background = a == null ? "" : `rgba(11, 11, 14, ${0.97 * a})`;
  LB.el.classList.toggle("m-dragging", a != null);
}

function mvEnd() {
  clearTimeout(MV.pressTimer);
  if (MV.pressedLive) { MV.pressedLive = false; if (LB.livePlaying) show(LB.i); }
}

/* A video swipes and drags like a photo, except where its own controls are: the bottom strip (play, scrubber,
   volume, full screen) belongs to the player. */
function mvOnControls(target, p) {
  const v = target.closest?.("video");
  if (!v) return false;
  const b = v.getBoundingClientRect();
  return p.y > b.bottom - Math.min(72, b.height * 0.3);
}

LB.el.addEventListener("touchstart", e => {
  if (MV.busy || e.target.closest(".bar, .info, .close, .m-ghost")) return;
  clearTimeout(MV.pressTimer);
  if (e.touches.length === 2) {
    if (S.D.v[LB.i] || !mvImg()) return (MV.mode = null);
    if (MV.mode === "swipe") mvSettle(0);
    if (MV.mode === "dismiss") { lbMedia.style.transform = ""; mvDim(null); }
    MV.mode = "pinch";
    MV.t0 = { d: mTouchDist(e.touches), z: MV.z, px: MV.px, py: MV.py, mid: mTouchMid(e.touches) };
    return;
  }
  if (e.touches.length !== 1) return;
  const t = e.touches[0];
  MV.mode = "tap";
  MV.t0 = { x: t.clientX, y: t.clientY, px: MV.px, py: MV.py, time: e.timeStamp };
  MV.last = { x: t.clientX, y: t.clientY, time: e.timeStamp, vx: 0, vy: 0 };
  // Long-press plays a Live Photo for as long as the finger stays down.
  if (LB.pairId && !LB.livePlaying && MV.z === 1)
    MV.pressTimer = setTimeout(() => { if (MV.mode === "tap") { MV.mode = "press"; MV.pressedLive = true; toggleLive(); } }, 450);
}, { passive: true });

LB.el.addEventListener("touchmove", e => {
  if (!MV.mode || MV.mode === "press") return;
  if (MV.mode === "pinch") {
    if (e.touches.length !== 2) return;
    e.preventDefault();
    const s = MV.t0, mid = mTouchMid(e.touches), z = Math.min(5, Math.max(0.8, s.z * mTouchDist(e.touches) / s.d));
    const f = mvFocal(s.mid), n = G.zoomAt(s.z, s.px, s.py, f.x, f.y, z);
    MV.z = z; MV.px = n.x + (mid.x - s.mid.x); MV.py = n.y + (mid.y - s.mid.y);
    return mvApply(false);
  }
  const t = e.touches[0], dx = t.clientX - MV.t0.x, dy = t.clientY - MV.t0.y;
  const dt = Math.max(1, e.timeStamp - MV.last.time);
  MV.last = { x: t.clientX, y: t.clientY, time: e.timeStamp,
              vx: (t.clientX - MV.last.x) / dt, vy: (t.clientY - MV.last.y) / dt };
  if (MV.mode === "tap") {
    if (Math.hypot(dx, dy) < 10) return;
    clearTimeout(MV.pressTimer);
    if (mvOnControls(e.target, MV.t0)) return (MV.mode = null);    // the video's own controls (scrubbing, volume)
    MV.mode = MV.z > 1 ? "pan" : Math.abs(dx) > Math.abs(dy) ? "swipe" : dy > 0 ? "dismiss" : null;
    if (!MV.mode) return;
  }
  e.preventDefault();
  if (MV.mode === "pan") {
    MV.px = MV.t0.px + dx; MV.py = MV.t0.py + dy;
    return mvApply(false);
  }
  if (MV.mode === "swipe") {
    mvStrip();
    const free = dx < 0 ? LB.i < S.n - 1 : LB.i > 0;
    return mvSlide(G.resist(dx, free), false);
  }
  if (MV.mode === "dismiss") {
    const k = Math.max(0.7, 1 - Math.max(0, dy) / 1400);
    lbMedia.style.transition = "none";
    lbMedia.style.transform = `translate(${dx * 0.5}px, ${Math.max(0, dy)}px) scale(${k})`;
    mvDim(G.dimFor(dy, lbMedia.clientHeight));
  }
}, { passive: false });

LB.el.addEventListener("touchend", e => {
  const mode = MV.mode;
  if (mode === "pinch") {
    if (e.touches.length) return;                       // one finger still down: wait for it
    MV.mode = null;
    mvClamp();
    return mvApply(true);
  }
  mvEnd();
  MV.mode = null;
  if (!mode || mode === "press") return;
  const t = e.changedTouches[0], dx = t.clientX - MV.t0.x, dy = t.clientY - MV.t0.y;
  if (mode === "swipe") return mvSettle(G.swipe(dx, MV.last.vx, lbMedia.clientWidth, LB.i > 0, LB.i < S.n - 1));
  if (mode === "dismiss") {
    if (G.dismiss(dy, MV.last.vy, lbMedia.clientHeight)) {
      lbMedia.style.transition = "none";
      closeLB(false);                                    // the photo shrinks into its tile from where it was dropped
      setTimeout(() => { lbMedia.style.transform = ""; mvDim(null); }, 400);
    } else {
      lbMedia.style.transition = reduceMotion.matches ? "none" : `transform 220ms ${mvEase}`;
      lbMedia.style.transform = "";
      mvDim(null);
    }
    return;
  }
  if (mode === "pan") { mvClamp(); return mvApply(true); }
  // A tap. Not on a video (its controls need the click: play/pause anywhere on it), and the browser's own
  // click/dblclick is stopped.
  if (e.target.closest("video, .lb-buf button")) return;
  e.preventDefault();
  const now = e.timeStamp, p = { x: t.clientX, y: t.clientY };
  if (now - MV.tapAt < 300 && Math.hypot(p.x - MV.tapP.x, p.y - MV.tapP.y) < 40) {
    clearTimeout(MV.tapTimer);
    MV.tapAt = 0;
    if (S.D.v[LB.i] || !mvImg()) return;
    return MV.z > 1 ? (MV.z = 1, MV.px = MV.py = 0, mvApply(true)) : mvZoomTo(2.5, p);
  }
  MV.tapAt = now; MV.tapP = p;
  if (!lbInfo.hidden) { clearTimeout(MV.tapTimer); return toggleInfo(); }   // a tap on the photo closes Info first
  // One tap shows or hides the buttons (after a pause, so a double tap doesn't flicker them).
  MV.tapTimer = setTimeout(() => LB.el.classList.toggle("m-bare"), 300);
}, { passive: false });
LB.el.addEventListener("touchcancel", () => {
  mvEnd();
  if (MV.mode === "swipe") mvSettle(0);
  if (MV.mode === "dismiss") { lbMedia.style.transform = ""; mvDim(null); }
  if (MV.mode === "pinch" || MV.mode === "pan") { mvClamp(); mvApply(true); }
  MV.mode = null;
});
// iOS Safari's own page pinch would fight the photo's.
for (const ev of ["gesturestart", "gesturechange"]) document.addEventListener(ev, e => e.preventDefault());

/* ---------- Original: the full-resolution file, loaded in place over the preview (not a new tab) ---------- */
const mOrigBtn = $("[data-act=original]", LB.el);
mOrigBtn.removeAttribute("target");
function mOrigReset() { mOrigBtn.classList.remove("on", "busy"); mOrigBtn.textContent = "Original"; }
LB.el.addEventListener("click", async e => {
  if (!e.target.closest("[data-act=original]")) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  const i = LB.i, img = mvImg();
  if (i < 0 || S.D.v[i]) {
    const vid = lbMedia.querySelector("video");
    if (vid?.switchQuality && !vid.dataset.fallback)
      return toast(vid.switchQuality() === "original" ? "Playing the original. It may stop to load on slow Wi-Fi" : "Back to the lighter copy");
    return toast(vid?.dataset.fallback ? "Converted for browser playback — use Download for the original" : "This is already the original video");
  }
  if (!img || mOrigBtn.classList.contains("on") || mOrigBtn.classList.contains("busy")) return;
  mOrigBtn.classList.add("busy");
  mOrigBtn.textContent = "Loading…";
  const full = new Image();
  full.src = `/original/${S.D.id[i]}`;
  try { await full.decode(); }
  catch {
    if (LB.i === i) mOrigReset();
    return toast("This browser can't show the original's format (HEIC on Android?): the preview stays");
  }
  if (LB.i !== i || mvImg() !== img) return;          // moved on meanwhile
  // The preview has the app's own rotation baked in; the original doesn't, so turn it the same way.
  const ro = (S.D.ro?.[i] || 0) % 360;
  if (ro) { img.style.rotate = `${ro}deg`; mOrigFit(img); }
  img.src = full.src;                                  // same element: zoom and pan carry on
  mOrigBtn.classList.remove("busy");
  mOrigBtn.classList.add("on");
  mOrigBtn.textContent = `Original · ${full.naturalWidth}×${full.naturalHeight}`;
}, true);
new MutationObserver(mOrigReset).observe(lbMedia, { childList: true });
/* A sideways Original: the space it may fill is the viewer's box with width and height swapped. Measured from the box
   (minus its top padding), again whenever the phone turns or the bar changes height. */
function mOrigFit(img) {
  if (!/^(90|270)deg$/.test(img.style.rotate)) return;
  const cs = getComputedStyle(lbMedia), w = lbMedia.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight),
        h = lbMedia.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
  img.style.maxWidth = `${Math.max(0, h)}px`;
  img.style.maxHeight = `${Math.max(0, w)}px`;
}
new ResizeObserver(() => {
  const img = mvImg();
  if (!img) return;
  mOrigFit(img);
  if (MV.z > 1) { mvClamp(); mvApply(false); }
}).observe(lbMedia);   // a new photo starts at the preview

/* ---------- long-press a photo to start selecting (then taps select, as on the desktop) ---------- */
let mHold = null, mHeld = false;
// Long-press a folder card in Folders (not as Guest) to start selecting folders, then taps select them.
const mFolderCard = e => S.view === "folders" && M.role !== "guest" && e.target.closest(".fcard")?.querySelector(".chk")
  ? e.target.closest(".fcard") : null;
scroller.addEventListener("touchstart", e => {
  const one = e.touches.length === 1, t = one && e.target.closest(".tile"), c = one && !t && mFolderCard(e);
  clearTimeout(mHold?.timer);
  mHold = null;
  if (!(t && !SEL.size) && !(c && !FSEL.size)) return;
  const p = e.touches[0];
  mHold = { x: p.clientX, y: p.clientY, timer: setTimeout(() => {
    mHeld = true;
    if (t?.classList.contains("rc-tile")) recentToggle(+t.dataset.id);   // the Recently added strip
    else if (t) toggleSelect(+t.dataset.i); else toggleFolder(c.dataset.path);
    navigator.vibrate?.(12);
  }, 450) };
}, { passive: true });
scroller.addEventListener("touchmove", e => {
  if (mHold && Math.hypot(e.touches[0].clientX - mHold.x, e.touches[0].clientY - mHold.y) > 10) {
    clearTimeout(mHold.timer); mHold = null;
  }
}, { passive: true });
scroller.addEventListener("touchend", () => { clearTimeout(mHold?.timer); mHold = null; });
scroller.addEventListener("click", e => {             // the click that ends a long-press doesn't open the photo
  if (mHeld) { mHeld = false; e.stopPropagation(); e.preventDefault(); }
}, true);
scroller.addEventListener("contextmenu", e => { if (e.target.closest(".tile") || mFolderCard(e)) e.preventDefault(); });

/* ---------- what this session may do ---------- */
async function mSession() {
  let s = {};
  try {
    const res = await fetch("/api/state", { signal: vcTimeout(20000) });
    if (!res.ok) throw new Error("Session unavailable");
    s = await res.json();
  } catch {
    if (!document.body.classList.contains("m-is-expired")) toast("Couldn’t connect to the library.", "Retry", mStart);
    return false;
  }
  M.state = s;
  M.session = s.session || "local";
  // The server decides and enforces the role; the page only hides what it would refuse. The computer's own preview acts as Admin.
  M.role = s.role || (M.session === "local" ? "admin" : "guest");
  document.body.classList.add(M.role);
  hidGuestGuard();                                       // hidden.js: no Hidden view for a Guest
  perGuestGuard();                                       // personal.js: nor Personal
  if (M.session === "phone") document.body.classList.add("phone");
  UP.phone = M.role !== "admin";                       // a Guest uploads into Inbox only
  UP.handheld = M.session === "phone";                 // any phone, Admin too: 2 files at a time (upload.js)
  // Keep "image/*" in the list. iOS WebKit (WKFileUploadPanel _preferredAssetRepresentationMode) asks Photos for the
  // original ("Current") only when accept is empty, "*/*" or holds "image/*"; named types such as "image/heic,image/jpeg"
  // make it ask for "Compatible", and iOS converts every HEIC photo to JPEG after the picker's Done, before the page
  // gets a single file: minutes for a big pick, and the originals are lost.
  $("#up-files").accept = "image/*,video/*";
  $("#up-note").textContent = "Keep this screen on until the uploads finish: a phone stops them when it locks. " +
    "If that happens, pick the same photos again: the ones that already arrived are skipped.";
  if (UP.phone) $("#up-title").textContent = `Upload to ${INBOX_DIR}`;
}

async function mStart() {
  if (await mSession() === false) return;
  mSync(); load(); pollStatus();
}
mStart();
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && M.session && !document.body.classList.contains("m-is-expired")) {
    vcWarm();
  }
});

/* ---------- no keyboard unless asked: scripts focus a field when a sheet opens (album name, search, rename…);
   on a phone that pops the keyboard over the sheet. Typing fields get focus only from the user's own tap. */
const M_TYPING = n => n.matches?.("textarea, [contenteditable=''], [contenteditable=true], input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=button]):not([type=submit]):not([type=file]):not([type=color])");
const mFocus = HTMLElement.prototype.focus;
HTMLElement.prototype.focus = function (...a) { if (M_TYPING(this)) return; return mFocus.apply(this, a); };
// select() on iOS focuses the field too (Fix date, Rename…): on a phone it does nothing until the user taps in.
for (const C of [HTMLInputElement, HTMLTextAreaElement]) {
  const sel = C.prototype.select;
  C.prototype.select = function () { if (document.activeElement === this) sel.call(this); };
}
for (const n of document.querySelectorAll("[autofocus]")) n.removeAttribute("autofocus");

/* ---------- selecting on a phone: top keeps ×, the count and "Select all"; the actions sit along the bottom ----------
   Which buttons a view offers is decided by photos.css (body.in-*, .guest, selecting-folders); this only picks, among
   the ones that are on, up to three for the bottom bar (#m-selacts, in place of the tabs) and lists the rest in More.
   The bottom buttons click the (out of sight) #selbar buttons, so the same handlers run as on the desktop. */
// A view's own main action (Restore, Un-hide…) comes first; then Add to album · Delete.
const M_SEL_FIRST = ["restore", "unhide", "dateaccept", "dupetrash", "orgmove", "albumadd", "delete", "move"];
const mSelBar = $("#selbar"), mSelActs = $("#m-selacts");
function mSelOffered() {
  mSelBar.classList.add("m-measure");                      // the desktop's rules alone: what this view offers
  const on = [...mSelBar.querySelectorAll(".mx-btn[data-act]")].filter(b => !b.hidden && getComputedStyle(b).display !== "none");
  mSelBar.classList.remove("m-measure");
  return on;
}
function mSelAct(label, iconId, run, act) {
  const b = el("button", "m-act");
  b.type = "button";
  if (act) b.dataset.act = act;
  b.innerHTML = (iconId ? icon(iconId) : "") + "<span></span>";
  b.querySelector("span").textContent = label;
  b.onclick = run;
  return b;
}
function mSelSync() {
  document.body.classList.toggle("m-sel", !mSelBar.hidden);
  mSelActs.hidden = mSelBar.hidden;
  if (mSelBar.hidden) return;
  const on = mSelOffered(), rank = b => { const k = M_SEL_FIRST.indexOf(b.dataset.act); return k < 0 ? 99 : k; };
  const all = on.find(b => b.dataset.act === "all");
  $("[data-act=all]", mSelBar).classList.toggle("m-top", !!all);
  const acts = on.filter(b => b !== all);
  const pri = acts.filter(b => rank(b) < 99).sort((a, b) => rank(a) - rank(b)).slice(0, 3);
  const rest = acts.filter(b => !pri.includes(b));
  const label = b => b.textContent.trim().replace(/…$/, "");
  mSelActs.replaceChildren(...pri.map(b => mSelAct(label(b), mIconOf(b), () => b.click(), b.dataset.act)));
  if (rest.length) mSelActs.append(mSelAct("More", "more", e =>
    openMenu(e.currentTarget, rest.map(b => ({ label: label(b), icon: mIconOf(b), danger: b.dataset.act === "delete", run: () => b.click() })),
             { title: $(".n", mSelBar).textContent }), "more"));
}
const mIconOf = b => b.querySelector("use")?.getAttribute("href")?.slice(3) || null;

/* ---------- the viewer's Options (•••): rating, rotate, Who is this?, Info, Hide, Live, downloads, Review edits ----------
   Each row clicks the matching (out of sight) button in .m-more, so the same handlers run as on the desktop. */
const mMore = $(".m-more", LB.el);
const M_LB_LABEL = { move: "Move to folder", tohidden: "Move to Hidden", albumadd: "Add to album", info: "Info", faces: "Who is this?", hide: "Hide", live: "Live Photo",
                     datefix: "Fix date", split: "Split here", orgout: "Leave out", download: "Original file", sharejpg: "JPEG copy" };
function mLbMore(btn) {
  mMore.classList.add("m-measure");
  const shown = n => !n.hidden && getComputedStyle(n).display !== "none";
  const kids = [...mMore.children].filter(shown);
  const starsOn = kids.some(k => k.classList.contains("stars"));
  mMore.classList.remove("m-measure");
  let close = null;
  const items = [];
  if (starsOn) {                                           // a row of five, the lit ones as in the viewer
    const row = el("div", "mx-menu-stars");
    row.setAttribute("role", "group");
    row.setAttribute("aria-label", "Rating");
    for (const o of mMore.querySelectorAll("[data-star]")) {
      const b = el("button");
      b.type = "button";
      b.innerHTML = icon("star", "fillable");
      b.setAttribute("aria-label", o.getAttribute("aria-label"));
      b.classList.toggle("on", o.classList.contains("on"));
      b.onclick = () => { close?.(); o.click(); };
      row.append(b);
    }
    items.push({ node: row });
  }
  for (const k of kids) {
    const act = k.dataset.act;
    if (!act) continue;
    const label = act === "rotate" ? (+k.dataset.delta < 0 ? "Rotate left" : "Rotate right") : M_LB_LABEL[act] || k.title;
    const n = act === "faces" ? LB.faces?.length || 0 : 0;
    items.push({ label: n ? `${label} (${n})` : label, on: act === "info" && LB.info, icon: mIconOf(k), run: () => k.click() });
  }
  close = openMenu(btn, items, { title: $(".meta", LB.el).textContent, grid: true });
}
$("[data-act=more]", LB.el).addEventListener("click", e => mLbMore(e.currentTarget));
// Save: the original file (iOS asks where to put it). Same link as Options › Original file.
$("[data-act=save]", LB.el).addEventListener("click", () => $("[data-act=download]", mMore).click());
