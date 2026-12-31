"use strict";
/* photolib grid + viewer.
   The grid is windowed: only rows within ~1 screen of the viewport exist in the DOM, and row
   elements are recycled. 44k items cost the same as 400. */

const $ = (s, r = document) => r.querySelector(s);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const fmtN = n => n.toLocaleString();
const MONTH = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric" });
const WHEN = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
const dur = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
const fmtBytes = b => b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(b >= 1e8 ? 0 : 1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`;

const ZOOM = [96, 132, 180, 240, 320];   // target tile size, px
const GAP = 3, HEAD = 58, SEC_PAD = 10;

const S = { D: null, n: 0, secs: [], rows: [], rowOf: null, height: 0, cols: 0, cell: 0,
            zoom: Math.min(ZOOM.length - 1, Math.max(0, +(localStorage.zoom ?? 2))) };
const scroller = $("#scroller"), space = $("#space"), scrub = $("#scrub");
const SEL = new Set();                 // selected media ids (organize.js drives selection UI)
const FSEL = new Set();                // selected folder paths (Folders view only; never together with SEL)
// Media ids flying off the grid in a Move / Trash show (organize.js trashLift): id -> "tfx-gone" | "mfx-gone".
// setTile reads it, so a recycled tile never keeps a stale hidden state and a fresh one never misses it.
const LEAVING = new Map();
const topHeader = $("header.topbar");
if (topHeader) new ResizeObserver(() => {
  const h = Math.round(topHeader.getBoundingClientRect().bottom);   // bottom, not height: a glass theme floats the bar
  if (h > 0 && document.documentElement.style.getPropertyValue("--top") !== `${h}px`)
    requestAnimationFrame(() => document.documentElement.style.setProperty("--top", `${h}px`));
}).observe(topHeader);

/* ---------- routing: #  = all photos, #folders[/path] = folder browser, #trash,
   #cleanup = "Clean up": goes to the first similar set, or whatever waits (the #organised… pages below are its parts)
   #organised[/path] | #organised-check | #organised-day[/YYYY-MM-DD] | #organised-dupes | #organised-similar[/path] | #organised-similar-all[/group] | #organised-undated | #organised-empty = proposed organised/ (organised.js) ---------- */
// Library root and upload folder: the server writes them into the page (config.json "lib_dir", "inbox_dir"),
// so they are known before the first route().
const ROOT_DIR = document.querySelector('meta[name="photolib-lib"]')?.content || "Photos";
const INBOX_DIR = document.querySelector('meta[name="photolib-inbox"]')?.content || "Inbox";
let FOLDERS = null, loadSeq = 0, navWaitT = 0;
// Folder covers rotate: each time a card is drawn it takes a random cover from the pool the server sends (the
// folder's best moments: smiles, faces, favourites; see covers.py), never the one it showed last time. Drawn
// covers are not swapped on refresh, so nothing flickers while you look.
const COVER_SHOWN = new Map();
function pickCover(key, pool, fallback) {
  pool = pool?.length ? pool : fallback ? [fallback] : [];
  if (!pool.length) return null;
  const last = COVER_SHOWN.get(key), opts = pool.length > 1 ? pool.filter(h => h !== last) : pool;
  const h = opts[Math.floor(Math.random() * opts.length)];
  COVER_SHOWN.set(key, h);
  return h;
}

// Phone hub pages (mobile.js draws them): no grid, no items.
const HUB_PAGE = v => v === "library" || v === "pp";
function route(hash = location.hash) {           // a link's hash too: the hover prefetch routes before navigating
  const h = decodeURIComponent(hash.slice(1));
  if (h === "favourites") return { view: "favourites" };
  if (h === "unreadable") return { view: "unreadable" };
  if (h === "library") return { view: "library" };                     // the phone's More hub (mobile.js)
  if (h === "pp") return { view: "pp" };                               // the phone's Places & People hub (mobile.js)
  const pl = typeof plRoute === "function" && plRoute(h);              // #places… (places.js)
  if (pl) return pl;
  if (h === "memories") return { view: "memories", eventId: null, folder: "MEM" };
  if (h.startsWith("memories/")) return { view: "memories", eventId: Number(h.slice(9)) || null, folder: h };
  if (h === "albums") return { view: "albums", albumId: null, folder: "ALB" };
  if (h.startsWith("albums/")) {                // a number, or "occ-dashain" / "best-2025" / "place-india-sikkim-gangtok" / "lib-videos" / "season-monsoon" (an automatic album)
    const a = h.slice(7);
    return { view: "albums", albumId: /^(occ-[a-z_]+|place-[a-z0-9-]+|lib-[a-z]+|season-[a-z]+|night|best-\d{4}|family|portraits|gems|grow-\d+|pair-\d+-\d+)$/.test(a) ? a : Number(a) || null, folder: h };
  }
  if (h === "people") return { view: "people", personId: null, folder: "PPL" };
  if (h.startsWith("people/")) return { view: "people", personId: Number(h.slice(7)) || null, folder: h };
  if (h.startsWith("search/")) return { view: "search", q: h.slice(7) };
  if (h === "folders" || h.startsWith("folders/")) return { view: "folders", folder: h.slice(8) ? `${ROOT_DIR}/${h.slice(8)}` : ROOT_DIR };
  if (h === "trash") return { view: "trash" };
  if (h === "hidden") return { view: "hidden" };                       // hidden photos (hidden.js), Mac + Admin
  if (h === "personal") return { view: "personal" };                   // password-locked (personal.js), Mac + Admin
  if (h === "vaults") return { view: "vaults", folder: "VLT" };        // Vaults & Mirrors (vaults.js, desktop only)
  if (h === "settings") return { view: "settings", folder: "STG" };    // Settings (settings.js, desktop only)
  if (h === "cleanup") return { view: "organised", mode: "start", folder: ORG_ROOT + ":start" };   // goes on to what waits (orgNormalise)
  if (h === "organised" || h.startsWith("organised/")) return { view: "organised", mode: "tree", opath: h.slice(10), folder: ORG_ROOT + (h.length > 10 ? h.slice(9) : "") };
  if (h === "organised-check") return { view: "organised", mode: "check", folder: ORG_ROOT + ":check" };
  if (h === "organised-empty") return { view: "organised", mode: "empty", folder: ORG_ROOT + ":empty" };
  if (h === "organised-undated") return { view: "organised", mode: "undated", folder: ORG_ROOT + ":undated" };
  if (h === "organised-dupes") return { view: "organised", mode: "dupes", folder: ORG_ROOT + ":dupes" };
  if (h === "organised-occasions") return { view: "organised", mode: "occasions", folder: ORG_ROOT + ":occasions" };
  if (h === "organised-similar-all" || h.startsWith("organised-similar-all/"))   // the whole library (P2.2)
    return { view: "organised", mode: "similar", all: true, gid: Number(h.slice(22)) || null, spath: "",
             folder: ORG_ROOT + ":similar-all" + (h.length > 22 ? "/" + h.slice(22) : "") };
  if (h === "organised-similar" || h.startsWith("organised-similar/"))
    return { view: "organised", mode: "similar", spath: h.slice(18), folder: ORG_ROOT + ":similar" + (h.length > 18 ? "/" + h.slice(18) : "") };
  if (h === "organised-day" || h.startsWith("organised-day/")) return { view: "organised", mode: "day", day: h.slice(14) || null, folder: ORG_ROOT + ":day" };
  return { view: "photos" };
}
const dataURL = r => r.view === "folders" ? `/api/timeline?folder=${encodeURIComponent(r.folder)}`
  : r.view === "favourites" ? "/api/timeline?fav=1"
  : r.view === "memories" ? `/api/memories${r.eventId ? "?event=" + encodeURIComponent(r.eventId) : ""}`
  : r.view === "albums" ? (r.albumId ? `/api/albums/${encodeURIComponent(r.albumId)}` : "/api/albums")
  : r.view === "people" ? (r.personId ? `/api/people/${encodeURIComponent(r.personId)}` : "/api/people")
  : r.view === "search" ? `/api/search?q=${encodeURIComponent(r.q)}${localStorage.clipModel ? "&model=" + encodeURIComponent(localStorage.clipModel) : ""}${dateQuery()}`
  : r.view === "vaults" ? "/api/vaults"
  : r.view === "settings" ? "/api/settings"
  : r.view === "hidden" ? "/api/hidden"
  : r.view === "personal" ? "/api/personal"
  : r.view === "unreadable" ? "/api/unreadable"
  : r.view === "trash" ? "/api/trash" : r.view === "organised" ? orgDataURL(r) : HUB_PAGE(r.view) ? null : "/api/timeline";
// A view with nothing to show in the grid (e.g. a year in Organised: cards only) has no URL.
const NO_ITEMS = () => ({ id: [], h: [], t: [], v: [], d: [], ok: [], l: [], f: [], r: [], ro: [], p: [] });
const imgBust = new Map();
const imgQuery = i => {
  const b = imgBust.get(S.D.h[i]) || S.D.ro?.[i] || 0;
  return b ? `?r=${b}` : "";
};
const thumbURL = i => `/thumb/${S.D.h[i]}.webp${imgQuery(i)}`;
const prevURL = i => `/prev/${S.D.h[i]}.webp${imgQuery(i)}`;
// Older mobile Safari versions support AbortController but not AbortSignal.timeout.
function vcTimeout(ms) {
  if (AbortSignal.timeout) return AbortSignal.timeout(ms);
  const controller = new AbortController();
  setTimeout(() => controller.abort(), ms);
  return controller.signal;
}
const fetchData = async r => {
  if (r.view === "places") return plFetch(r);
  const u = dataURL(r);
  if (!u) return NO_ITEMS();
  const res = await fetch(u, document.body.classList.contains("mobile") ? { signal: vcTimeout(30000) } : undefined);
  if (r.view === "personal" && !res.ok) return Object.assign(NO_ITEMS(), { locked: true });   // personal.js asks
  if (r.view === "search" && !res.ok) {
    const msg = res.status === 503 ? (await res.json()).error : await res.text();
    return Object.assign(NO_ITEMS(), { error: msg });
  }
  if (!res.ok && document.body.classList.contains("mobile")) throw new Error(`HTTP ${res.status}`);
  const j = await res.json();
  return (r.view === "albums" && !r.albumId) || (r.view === "people" && !r.personId) || r.view === "vaults" || r.view === "settings"
    ? Object.assign(NO_ITEMS(), j) : j;
};

/* ---------- view data cache: a tab switch shouldn't wait on the server ----------
   Hovering a sidebar view starts its fetch, and a few main views are fetched quietly once the first one is on
   screen, so a click usually finds its data ready. Entries live 30 s. Any change the page sends (a non-GET fetch,
   from any script) empties the cache before and after it, uploads from another device do too, and reloading the
   view already on screen always asks the server: a cached copy is only ever used when moving to another view. */
const VC = new Map();                                  // data URL -> { at, p }
const VC_TTL = 30000;
const vcKey = r => (r.view === "search" || r.view === "personal" || r.view === "organised" || r.view === "places") ? null : dataURL(r);
function vcClear() { VC.clear(); }
function vcData(r, fresh) {
  const k = vcKey(r);
  if (!k) return fetchData(r);
  const hit = VC.get(k);
  // While the phone is sending files, reuse only the two overview lists. The upload's
  // completion clears them. A mutation such as Hide still invalidates them immediately.
  const overview = k === "/api/albums" || k === "/api/people";
  const ttl = overview && document.body.classList.contains("mobile") && UP.mode === "run" ? 120000 : VC_TTL;
  if (!fresh && hit && performance.now() - hit.at < ttl) return hit.p;
  const p = fetchData(r);
  const e = { at: performance.now(), p };
  VC.set(k, e);
  p.then(() => { e.at = performance.now(); }, () => { if (VC.get(k) === e) VC.delete(k); });   // a failed fetch isn't remembered
  return p;
}
function vcPrefetch(hash) {
  const r = route(hash), k = vcKey(r);
  if (!k || (location.hash || "#") === (hash || "#")) return;
  if (r.view === "folders" && !FOLDERS) return;           // the folder tree loads with the view itself
  const hit = VC.get(k);
  if (!hit || performance.now() - hit.at >= VC_TTL) vcData(r, true).catch(() => {});
}
{
  const vcFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const m = String(init?.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
    if (m === "GET" || m === "HEAD" || (m === "POST" && typeof input === "string"
        && input.startsWith("/api/upload/status?"))) return vcFetch(input, init);
    vcClear();                                             // a prefetch started while this runs could be stale:
    const p = vcFetch(input, init);
    p.finally(vcClear).catch(() => {});                    // so clear again once it's done
    return p;
  };
}
addEventListener("photolib:uploads", vcClear);
// Hover (or keyboard focus) on a view link: fetch after a short pause, so sweeping the pointer past doesn't.
{
  let t = 0;
  const arm = e => {
    const a = e.target.closest?.("#views a[href]");
    if (!a) return;
    clearTimeout(t);
    t = setTimeout(() => vcPrefetch(a.getAttribute("href")), 60);
  };
  document.addEventListener("pointerover", arm);
  document.addEventListener("focusin", arm);
  document.addEventListener("pointerout", e => { if (e.target.closest?.("#views a[href]")) clearTimeout(t); });
}
// Once the first view is up and the page is idle, warm the main views one at a time.
// The phone's two expensive lists should never queue behind Memories or each other.
function vcWarmLists() {
  if (document.hidden) return;
  for (const view of ["albums", "people"]) vcData({ view }).catch(() => {});
}
let vcWarmed = false;
function vcWarm() {
  if (document.hidden) return;
  if (vcWarmed) {
    if (document.body.classList.contains("mobile")) vcWarmLists();
    return;
  }
  vcWarmed = true;
  const mobile = document.body.classList.contains("mobile");
  if (mobile) vcWarmLists();
  const idle = window.requestIdleCallback || (f => setTimeout(f, 200));
  const todo = mobile ? ["#", "#favourites"] : ["#", "#memories", "#albums", "#people", "#favourites"];
  const next = () => {
    const h = todo.shift();
    if (h === undefined) {
      // Last, the Folders list: only so the server has it cached. The answer is dropped, not kept in FOLDERS,
      // which moves reset; a late answer could bring back an old list.
      // Places and Organised the same way, one after another so they don't crowd out a click. Desktop only:
      // the phone would download the map data for nothing.
      if (!document.hidden && document.body.classList.contains("desk")) ["/api/folders", "/api/places", "/api/organised"].reduce(
        (p, u) => p.then(() => (u !== "/api/folders" || !FOLDERS) && fetch(u))
          .then(res => u === "/api/organised" && res?.ok ? res.json().then(orgBadge) : 0).catch(() => {}), Promise.resolve());
      return;
    }
    if (document.hidden) { vcWarmed = false; return; }
    const r = route(h), k = vcKey(r);
    const p = k && (location.hash || "#") !== h ? vcData(r) : null;
    Promise.resolve(p).catch(() => {}).then(() => idle(next, { timeout: 2000 }));
  };
  setTimeout(() => idle(next, { timeout: 2000 }), 2500);
}

function countLabel(r, D) {
  if (HUB_PAGE(r.view)) return "";
  if (r.view === "places") return plCount(r, D);
  if (r.view === "settings") return "";
  if (r.view === "vaults") return `${fmtN(D.targets?.length || 0)} backup${(D.targets?.length || 0) === 1 ? "" : "s"}`;
  if (r.view === "trash") {
    const bytes = (D.batches || []).reduce((a, b) => a + b.bytes, 0);
    const others = (D.batches || []).reduce((a, b) => a + (b.others || 0), 0);   // deleted folders without photos
    const parts = [D.id.length && `${fmtN(D.id.length)} items`, others && `${fmtN(others)} other file${others === 1 ? "" : "s"}`];
    return parts.some(Boolean) ? [...parts, fmtBytes(bytes)].filter(Boolean).join(" · ") : "Empty";
  }
  if (r.view === "organised") return orgCountLabel(r, D);
  if (r.view === "hidden") return D.id.length ? `${fmtN(D.id.length)} hidden` : "Nothing hidden";
  if (r.view === "personal") return D.locked ? "Locked" : `Unlocked · ${fmtN(D.id.length)} item${D.id.length === 1 ? "" : "s"}`;
  if (r.view === "albums") return r.albumId ? `${fmtN(D.id.length)} items`
    : `${fmtN(D.albums?.length || 0)} album${(D.albums?.length || 0) === 1 ? "" : "s"}`;
  if (r.view === "people") return r.personId ? `${fmtN(D.id.length)} photos`
    : `${fmtN(D.people?.length || 0)} ${(D.people?.length || 0) === 1 ? "person" : "people"}`;
  if (r.view === "memories") return r.eventId ? `${fmtN(D.id.length)} items`
    : `${fmtN(D.id.length)} on this day${D.events?.length ? ` · ${fmtN(D.events.length)} past events` : ""}`;
  if (r.view === "unreadable") return `${fmtN(D.id.length)} file${D.id.length === 1 ? "" : "s"} couldn't be read · hover one for why`;
  if (r.view === "search") return D.error ? "Search unavailable"
    : D.people?.length ? `${D.people.join(" & ")}${D.model ? " · best matches" : ""} · ${fmtN(D.id.length)}`
    : D.clip === false ? `${fmtN(D.id.length)} text match${D.id.length === 1 ? "" : "es"}`
    : `${fmtN(D.id.length)} best matches`;
  return `${fmtN(r.view === "folders" ? FOLDERS[r.folder]?.n ?? 0 : D.id.length)} items`;
}
const folderHref = p => "#folders" + (p === ROOT_DIR ? "" : "/" + p.slice(ROOT_DIR.length + 1).split("/").map(encodeURIComponent).join("/"));

/* ---------- motion: View Transitions, skipped if unsupported or "Reduce motion" is on ---------- */
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
function transition(kind, fn) {
  if (!document.startViewTransition || reduceMotion.matches || document.hidden) {
    const r = fn();
    return { finished: Promise.resolve(r), updateCallbackDone: Promise.resolve(r) };
  }
  document.documentElement.dataset.nav = kind;           // picks the CSS animation set
  const t = document.startViewTransition(fn);
  t.finished.finally(() => { if (document.documentElement.dataset.nav === kind) delete document.documentElement.dataset.nav; });
  return t;
}

/* ---------- liquid pill: one indicator that glides to a group's active item ----------
   Used by the sidebar views, the Smart Albums chips and segmented controls. A single element under the items is
   clipped to the active one with clip-path: inset(… round r). On a move, the edge going ahead leads (340 ms) and
   the edge behind catches up (500 ms), so the pill stretches toward its target and settles there. It re-snaps when
   the group resizes and once the web font has loaded; under reduced motion it jumps. */
const LQ_LEAD = 340, LQ_TRAIL = 500;
function lqBezier(x1, y1, x2, y2) {          // CSS cubic-bezier(x1, y1, x2, y2) as a function of time 0..1
  const c = (a, b, t) => 3 * a * t * (1 - t) ** 2 + 3 * b * t * t * (1 - t) + t ** 3;
  return x => {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    let lo = 0, hi = 1, t = x;
    for (let i = 0; i < 24; i++) { t = (lo + hi) / 2; if (c(x1, x2, t) < x) lo = t; else hi = t; }
    return c(y1, y2, t);
  };
}
const lqEase = lqBezier(0.22, 1, 0.36, 1);
// The pill's box `ms` into a move from `a` to `b`: the leading edges on the short clock, the trailing on the long.
function lqAt(a, b, ms) {
  const lead = lqEase(ms / LQ_LEAD), trail = lqEase(ms / LQ_TRAIL);
  const dy = (b.t + b.b) - (a.t + a.b), dx = (b.l + b.r) - (a.l + a.r);
  const mix = (k, p) => a[k] + (b[k] - a[k]) * p;
  return { t: mix("t", dy < 0 ? lead : trail), b: mix("b", dy > 0 ? lead : trail),
           l: mix("l", dx < 0 ? lead : trail), r: mix("r", dx > 0 ? lead : trail) };
}
function liquidPill(box, activeSel) {
  if (!box || box.lqPill) return;
  const pill = el("i", "lq-pill");
  pill.setAttribute("aria-hidden", "true");
  box.prepend(pill);
  box.lqPill = pill;
  box.classList.add("lq");
  let cur = null, anim = null, from = null, to = null, queued = false;
  const place = animate => {
    const a = box.querySelector(activeSel);
    if (!a || !box.isConnected || !a.offsetWidth) { if (!a) { pill.style.opacity = "0"; cur = null; } return; }
    const W = box.scrollWidth, H = box.scrollHeight;
    const rad = parseFloat(getComputedStyle(a).borderTopLeftRadius) || 8;
    const next = { t: a.offsetTop, l: a.offsetLeft, b: a.offsetTop + a.offsetHeight, r: a.offsetLeft + a.offsetWidth };
    const clip = q => `inset(${q.t}px ${W - q.r}px ${H - q.b}px ${q.l}px round ${rad}px)`;
    pill.style.width = `${W}px`;
    pill.style.height = `${H}px`;
    pill.style.opacity = "1";
    // From wherever it is now: mid-move, that's the in-between box, so a quick second click bends, not jumps.
    let start = cur;
    if (anim && anim.playState === "running" && from && to) start = lqAt(from, to, anim.currentTime || 0);
    anim?.cancel();
    anim = null;
    pill.style.clipPath = clip(next);
    const moved = start && ["t", "l", "b", "r"].some(k => Math.abs(start[k] - next[k]) > 0.5);
    if (animate && moved && !reduceMotion.matches) {
      const frames = [];
      for (let i = 0; i <= 20; i++) frames.push({ clipPath: clip(lqAt(start, next, (i / 20) * LQ_TRAIL)) });
      anim = pill.animate(frames, { duration: LQ_TRAIL, easing: "linear" });
      from = start;
      to = next;
    }
    cur = next;
  };
  const soon = animate => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; place(animate); });
  };
  new MutationObserver(() => soon(true)).observe(box, { subtree: true, attributes: true, attributeFilter: ["class", "aria-pressed"] });
  new ResizeObserver(() => soon(false)).observe(box);
  document.fonts?.ready.then(() => soon(false));
  soon(false);
}
liquidPill(document.getElementById("views"), "a.on");
liquidPill(document.querySelector(".ph-roles"), '[aria-pressed="true"]');

/* ---------- view entrance: what a tab switch brings in ----------
   The page title wipes in from the left; the cards on screen (folders, albums, people, vaults) fade and rise one
   after another. Only what is in view, at most 12 cards, and never the photo grid: compositor-only properties
   (opacity, transform; clip-path on the one title). Slow enough to see, done in about 0.9 s (user preference). */
const VE_EASE = "cubic-bezier(0.22, 1, 0.36, 1)";
const VE_CARDS = ".fcard, .scard, .vlt-card, .kb-card, .cmp-card";
function viewEnter() {
  if (reduceMotion.matches || document.hidden) return;
  const fold = document.getElementById("fold");
  if (!fold || fold.hidden) return;
  const vh = innerHeight;
  const seen = el => { const r = el.getBoundingClientRect(); return r.bottom > 0 && r.top < vh && r.width > 0; };
  const title = [...fold.querySelectorAll("h1, .smart-h, .here")].find(seen);
  title?.animate([{ clipPath: "inset(0 100% 0 0)", opacity: 0.4 }, { clipPath: "inset(0 0 0 0)", opacity: 1 }],
                 { duration: 550, easing: VE_EASE });
  let i = 0;
  for (const c of fold.querySelectorAll(VE_CARDS)) {
    if (i >= 12) break;
    if (!seen(c)) continue;
    c.animate([{ opacity: 0, transform: "translateY(16px) scale(0.985)" }, { opacity: 1, transform: "none" }],
              { duration: 500, delay: 60 + i * 35, easing: VE_EASE, fill: "backwards" });
    i++;
  }
}

/* ---------- popovers grow out of their button, and shrink back into it before they go ----------
   transform-origin is the button's centre as seen from the popover, so the menu seems to come from what was
   clicked. Quick both ways (menus open often): in 300 ms from 92 %, out in 180 ms. popOut resolves once it has played, and the caller removes it then. */
const ENTER = "cubic-bezier(0.22, 1, 0.36, 1)";     // ui-animation's enter curve: fast start, no overshoot
function popOrigin(pop, btn) {
  if (!btn?.getBoundingClientRect) return;
  const b = btn.getBoundingClientRect(), p = pop.getBoundingClientRect();
  pop.style.transformOrigin = `${Math.round(b.left + b.width / 2 - p.left)}px ${Math.round(b.top + b.height / 2 - p.top)}px`;
}
function popIn(pop, btn) {
  popOrigin(pop, btn);
  if (reduceMotion.matches) return;
  pop.animate([{ opacity: 0, transform: "scale(0.92)" }, { opacity: 1, transform: "none" }], { duration: 300, easing: ENTER });
}
function popOut(pop) {
  pop.classList.add("closing");
  pop.style.pointerEvents = "none";
  if (reduceMotion.matches || !pop.isConnected) return Promise.resolve();
  return pop.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "scale(0.96)" }],
                     { duration: 180, easing: "ease-out", fill: "forwards" }).finished.catch(() => {});
}

/* ---------- dialogs grow out of the button that opened them, and shrink back when they close ----------
   One watcher for every dialog (.fb-scrim > .fb-dialog, and the shortcuts .kb-sheet > .kb-card), however it opens or closes: shown (hidden removed) or
   added to <body>, and hidden or removed. Closing has already happened when we hear of it, so the exit plays on a
   copy: inert, aria-hidden, no ids or names (it can't take a radio's checked state or an id's place), gone at the
   end. Desktop only (the phone's dialogs are bottom sheets with their own slide); none under reduced motion. */
const DLG_BOX = ".fb-dialog, .kb-card";      // the card inside a .fb-scrim / the shortcuts .kb-sheet
let dlgTrigger = null, dlgTriggerAt = 0;
const dlgNote = e => { const t = e.target.closest?.("button, a, [role='button'], [role='menuitem']"); if (t) { dlgTrigger = t; dlgTriggerAt = performance.now(); } };
document.addEventListener("pointerdown", dlgNote, true);
document.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") dlgNote(e); }, true);
function dlgOrigin(box) {
  const t = performance.now() - dlgTriggerAt < 1500 && dlgTrigger?.isConnected ? dlgTrigger.getBoundingClientRect() : null;
  if (!t || !t.width) return null;
  return { x: t.left + t.width / 2, y: t.top + t.height / 2 };
}
function dlgIn(scrim) {
  const box = scrim.querySelector(DLG_BOX);
  if (!box) return;
  const o = dlgOrigin(box), r = box.getBoundingClientRect();
  scrim.dlgFrom = o;
  box.style.transformOrigin = o ? `${Math.round(o.x - r.left)}px ${Math.round(o.y - r.top)}px` : "50% 50%";
  scrim.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 380, easing: ENTER });          // the pair shares timing
  box.animate([{ opacity: 0, transform: "scale(0.9)" }, { opacity: 1, transform: "none" }], { duration: 380, easing: ENTER });
}
function dlgOut(scrim) {
  const box = scrim.querySelector(DLG_BOX);
  if (!box) return;
  const ghost = scrim.cloneNode(true);
  ghost.hidden = false;
  ghost.classList.add("fb-ghost");
  ghost.inert = true;
  ghost.setAttribute("aria-hidden", "true");
  for (const n of [ghost, ...ghost.querySelectorAll("[id], [name]")]) { n.removeAttribute("id"); n.removeAttribute("name"); }
  const src = scrim.querySelectorAll("canvas"), dst = ghost.querySelectorAll("canvas");   // a canvas copies blank
  dst.forEach((c, i) => { try { c.getContext("2d")?.drawImage(src[i], 0, 0); } catch { /* sized 0 */ } });
  document.body.append(ghost);
  const gbox = ghost.querySelector(DLG_BOX), r = gbox.getBoundingClientRect(), o = scrim.dlgFrom;
  gbox.style.transformOrigin = o ? `${Math.round(o.x - r.left)}px ${Math.round(o.y - r.top)}px` : "50% 50%";
  const done = Promise.allSettled([
    ghost.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 200, easing: "ease-out", fill: "forwards" }).finished,
    gbox.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "scale(0.95)" }], { duration: 200, easing: "ease-out", fill: "forwards" }).finished,
  ]);
  done.then(() => ghost.remove());
  setTimeout(() => ghost.remove(), 800);
}
if (document.body.classList.contains("desk")) {
  const isDlg = n => n?.nodeType === 1 && (n.classList.contains("fb-scrim") || n.classList.contains("kb-sheet")) && !n.classList.contains("fb-ghost");
  // Two watchers: dialogs built on the fly are children of <body> (no subtree: the grid's tiles never wake it);
  // the ones in the page are shown and hidden by their `hidden` attribute.
  new MutationObserver(recs => {
    if (reduceMotion.matches) return;
    for (const m of recs) {
      for (const n of m.addedNodes) if (isDlg(n) && !n.hidden) dlgIn(n);
      for (const n of m.removedNodes) if (isDlg(n) && !n.hidden) dlgOut(n);
    }
  }).observe(document.body, { childList: true });
  new MutationObserver(recs => {
    if (reduceMotion.matches) return;
    for (const m of recs) {
      if (!isDlg(m.target)) continue;
      if (m.oldValue === null && m.target.hidden) dlgOut(m.target);          // was shown, now hidden
      else if (m.oldValue !== null && !m.target.hidden) dlgIn(m.target);    // was hidden, now shown
    }
  }).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["hidden"], attributeOldValue: true });
}

/* ---------- magnetic main buttons: on a mouse or trackpad, they lean a few pixels toward the pointer ---------- */
const MAGNET_SEL = ".mx-btn.primary, #upload";
if (matchMedia("(pointer: fine)").matches) {
  let mag = null;
  const release = () => { if (mag) { mag.classList.remove("magnet-on"); mag.style.translate = ""; mag = null; } };
  document.addEventListener("pointermove", e => {
    const b = e.target.closest?.(MAGNET_SEL);
    if (b !== mag) release();
    if (!b || b.disabled || reduceMotion.matches) return;
    mag = b;
    const r = b.getBoundingClientRect();
    const dx = Math.max(-6, Math.min(6, (e.clientX - (r.left + r.width / 2)) * 0.22));
    const dy = Math.max(-4, Math.min(4, (e.clientY - (r.top + r.height / 2)) * 0.3));
    b.classList.add("magnet-on");
    b.style.translate = `${dx.toFixed(1)}px ${dy.toFixed(1)}px`;
  }, { passive: true });
  document.addEventListener("pointerleave", release);
  addEventListener("blur", release);
}

/* ---------- data ---------- */
const scrollMem = new Map();          // route -> scrollTop, so "back" lands where you were
let curKey = null, curFolder = null;

function direction(r) {
  if (curKey === null) return null;                                    // first paint: no animation
  if (r.folder && curFolder) {
    if (r.folder.startsWith(curFolder + "/")) return "in";
    if (curFolder.startsWith(r.folder + "/")) return "out";
  }
  return "swap";
}

const fType = $("#ftype"), fStars = $("#fstars"), fFrom = $("#ffrom"), fTo = $("#fto"), fClear = $("#fclear");
const fFav = $("#ffav");                // only in mobile.html (the ♡ chip); the desktop has the Favourites view
// Search ranks only photos inside the date range (server side), so a narrow range still gets its best matches.
function dateQuery() {
  const t0 = fFrom?.value ? Math.floor(new Date(fFrom.value + "T00:00:00").getTime() / 1000) : null;
  const t1 = fTo?.value ? Math.floor(new Date(fTo.value + "T23:59:59").getTime() / 1000) : null;
  return (t0 != null ? `&from=${t0}` : "") + (t1 != null ? `&to=${t1}` : "");
}
function hasFilter() {
  return (fType && fType.value !== "all") || (fStars && fStars.value !== "0") || Boolean(fFav?.checked) || Boolean(fFrom?.value) || Boolean(fTo?.value);
}
function filterData(raw) {
  if (raw && S.view === "organised") return orgFilter(raw);
  if (!raw || !hasFilter() || S.view === "trash" || S.view === "memories") return raw;
  const tp = fType.value, stars = +(fStars?.value || 0);
  const t0 = fFrom.value ? Math.floor(new Date(fFrom.value + "T00:00:00").getTime() / 1000) : null;
  const t1 = fTo.value ? Math.floor(new Date(fTo.value + "T23:59:59").getTime() / 1000) : null;
  const keys = Object.keys(raw).filter(k => Array.isArray(raw[k]) && raw[k].length === raw.id.length);
  const out = Object.assign({}, raw);
  for (const k of keys) out[k] = [];
  for (let i = 0; i < raw.id.length; i++) {
    if (tp === "photo" && raw.v[i]) continue;
    if (tp === "video" && !raw.v[i]) continue;
    if (stars && !((raw.r?.[i] || 0) >= stars)) continue;
    if (fFav?.checked && !raw.f?.[i]) continue;
    if ((t0 != null || t1 != null) && raw.t[i] == null) continue;
    if (t0 != null && raw.t[i] < t0) continue;
    if (t1 != null && raw.t[i] > t1) continue;
    for (const k of keys) out[k].push(raw[k][i]);
  }
  return out;
}
function applyFilters() {
  syncDates();
  if (!S.rawD) return;
  const r = route();
  const D = filterData(S.rawD);
  if (fClear) fClear.hidden = !hasFilter();
  S.D = D;
  S.n = D.id.length;
  $("#count").textContent = hasFilter() && S.view !== "trash" && S.view !== "organised"
    ? `${fmtN(S.n)} of ${fmtN(S.rawD.id.length)} items`
    : countLabel(r, D);
  emptyState(r, S.rawD);
  $("#empty").hidden = S.n > 0 || r.view === "folders" || r.view === "organised" || HUB_PAGE(r.view);
  storiesSync(true);                                     // a filter hides today's stories; clearing it brings them back
  if (typeof recentSync === "function") recentSync(true);   // and "Added today" (recent.js)
  buildSections();
  relayout(true);
}
for (const c of [fType, fStars, fFav]) c?.addEventListener("change", applyFilters);
// Dates: in search they change which photos are ranked, so fetch again; elsewhere they filter in the page.
for (const c of [fFrom, fTo]) c?.addEventListener("change", () => S.view === "search" ? (syncDates(), load()) : applyFilters());
fClear?.addEventListener("click", () => {
  const hadDates = Boolean(fFrom.value || fTo.value);
  fType.value = "all"; fStars.value = "0"; fFrom.value = ""; fTo.value = "";
  if (fFav) fFav.checked = false;
  if (S.view === "search" && hadDates) { syncDates(); return load(); }
  applyFilters();
});

async function load() {
  const seq = ++loadSeq, r = route(), key = location.hash || "#";
  if (curKey !== null) scrollMem.set(curKey, scroller.scrollTop);
  let D;
  // The click answers at once: the sidebar marks the view now, and if the data takes a moment the old view dims
  // (after 120 ms, so a cached view never flickers). The fetch runs while the old view stays on screen; then the
  // DOM swaps inside one transition.
  const moving = key !== curKey;
  if (moving && curKey !== null) {
    for (const a of document.querySelectorAll("#views a")) a.classList.toggle("on", a.dataset.view === r.view);
    clearTimeout(navWaitT);
    navWaitT = setTimeout(() => { if (seq === loadSeq) document.body.classList.add("nav-wait"); }, 120);
  }
  const settled = () => { if (seq === loadSeq) { clearTimeout(navWaitT); document.body.classList.remove("nav-wait"); } };
  try {
    if (r.view === "folders" && !FOLDERS) FOLDERS = await (await fetch("/api/folders", { signal: vcTimeout(30000) })).json();
    if (r.view === "organised") {
      await loadOrg(curKey === null || !String(curKey).startsWith("#organised"));   // fresh on entering the tab
      if (await orgNormalise(r)) return;                                                   // e.g. #organised-day → latest day
    }
    D = await vcData(r, !moving);                      // reloading the view on screen always asks the server
  } catch (error) {
    if (!document.body.classList.contains("mobile")) throw error;
    if (seq === loadSeq && !document.body.classList.contains("m-is-expired")) {
      toast("Couldn’t load this view. Check your connection.", "Retry", () => {
        if (seq === loadSeq) load();
      });
    }
    return;
  } finally {
    settled();
  }
  if (seq !== loadSeq) return;
  vcWarm();
  const dir = direction(r);
  const leaving = curFolder;
  const apply = () => {
    if (seq !== loadSeq) return;
    if (!LB.el.hidden) closeLB(true);
    if (key !== curKey) { SEL.clear(); FSEL.clear(); selChanged(); }   // selection belongs to one view
    for (const a of document.querySelectorAll("#views a")) a.classList.toggle("on", a.dataset.view === r.view);
    $("#fold").hidden = r.view !== "folders" && r.view !== "organised" && r.view !== "memories" && r.view !== "albums" && r.view !== "people" && r.view !== "vaults" && r.view !== "settings" && r.view !== "places";
    $("#fold .cards").classList.toggle("vlt-cards", r.view === "vaults" || r.view === "settings");
    const plRoot = r.view === "places" && !r.country && !r.area;       // Places: map and cards only
    const perLocked = r.view === "personal" && !!D.locked;              // Personal's lock screen: nothing to filter
    $("#filters").hidden = plRoot || perLocked || r.view === "vaults" || r.view === "settings" || r.view === "trash" || r.view === "organised" || r.view === "memories" || HUB_PAGE(r.view) || (r.view === "albums" && !r.albumId) || (r.view === "people" && !r.personId);
    sDates.hidden = plRoot || perLocked || r.view === "vaults" || r.view === "settings" || r.view === "trash" || r.view === "organised" || r.view === "memories" || HUB_PAGE(r.view) || (r.view === "albums" && !r.albumId) || (r.view === "people" && !r.personId);   // date filter doesn't apply there
    if (sDates.hidden) closeDates();
    syncDates();
    if (fClear) fClear.hidden = !hasFilter();
    if (r.view === "folders") drawFolder(r.folder, D.id.length);
    if (r.view === "organised") drawOrg(r, D);
    if (r.view === "memories") drawMemories(r, D);
    if (r.view === "albums") drawAlbums(r, D);
    if (r.view === "people") drawPeople(r, D);
    if (r.view === "places") plDrawPage(r, D); else plLeave();
    if (r.view === "vaults" && typeof drawVaults === "function") drawVaults(r, D);
    if (r.view === "settings" && typeof drawSettings === "function") drawSettings(r, D);   // not loaded on the phone
    S.view = r.view;
    S.rawD = D;
    const FD = filterData(D);
    $("#count").textContent = hasFilter() && !$("#filters").hidden
      ? `${fmtN(FD.id.length)} of ${fmtN(D.id.length)} items`
      : countLabel(r, FD);
    S.D = FD;
    S.n = FD.id.length;
    document.body.classList.toggle("in-trash", r.view === "trash");
    document.body.classList.toggle("in-hidden", r.view === "hidden");
    document.body.classList.toggle("in-personal", r.view === "personal");
    document.body.classList.toggle("in-org", r.view === "organised");
    document.body.classList.toggle("in-memories", r.view === "memories");
    document.body.classList.toggle("in-albums", r.view === "albums");
    document.body.classList.toggle("in-places", r.view === "places");
    document.body.classList.toggle("in-album", r.view === "albums" && !!r.albumId);
    // P3.2: one of your own albums (cover, order), and whether it is in custom order (Move to start / end)
    const ownAlbum = r.view === "albums" && typeof r.albumId === "number" && !!D?.album;
    document.body.classList.toggle("own-album", ownAlbum);
    document.body.classList.toggle("album-custom", ownAlbum && D.album.sort === "custom");
    document.body.classList.toggle("in-undated", r.view === "organised" && r.mode === "undated");
    document.body.classList.toggle("in-dupes", r.view === "organised" && (r.mode === "dupes" || r.mode === "similar"));
    emptyState(r, D);
    if (r.view === "search") syncSearch(r, D);
    else if (document.activeElement !== searchBox) searchBox.value = "";
    $("#empty").hidden = S.n > 0 || r.view === "vaults" || r.view === "settings" || r.view === "folders" || r.view === "organised" || HUB_PAGE(r.view)
      || (r.view === "memories" && ((D.on_this_day?.length || 0) + (D.events?.length || 0) > 0))
      || (r.view === "albums" && !r.albumId && (D.albums?.length || 0) > 0)
      || (plRoot && (D.places?.count || 0) > 0)
      || (r.view === "people" && !r.personId && ((D.people?.length || 0) + (D.groups?.length || 0)) > 0);
    storiesSync(true);                                   // today's stories above the grid (stories.js), before layout
    if (typeof recentSync === "function") recentSync(true);   // and "Added today" (recent.js)
    buildSections();
    scroller.scrollTop = 0;
    relayout(true);
    scroller.scrollTop = dir === "in" ? 0 : (scrollMem.get(key) ?? 0);   // going in starts at top
    render();
    curKey = key;
    curFolder = r.folder ?? null;
    if (dir === "swap") viewEnter();
  };
  const opened = pendingOpen;
  pendingOpen = null;
  if ((dir === "in" || dir === "out") && !reduceMotion.matches && !document.hidden) {
    if (dir === "in") {
      // Fan out from the card that was clicked (or the viewport centre if we got here another way).
      const from = opened && opened.path === r.folder ? opened : null;
      const ghost = from && ghostAt(from.rect, from.src);
      apply();
      fanOut(from?.rect, ghost);
    } else {
      // Converge into the card of the folder we just left (the child of the new folder on that path).
      const target = leaving.split("/").slice(0, r.folder.split("/").length + 1).join("/");
      const lifted = liftVisible();
      apply();
      converge(lifted, target);
    }
    return;
  }
  // The swap runs inside the transition's callback, which the browser calls later: wait for it, so whoever awaits
  // load() (a reload after a move or delete) sees the new grid.
  // A tab switch slides with the sidebar: to a view lower in the list the page comes up from below, higher, down.
  if (dir === "swap") {
    const order = v => [...document.querySelectorAll("#views a")].findIndex(a => a.dataset.view === v);
    document.documentElement.dataset.navdir = order(r.view) >= order(S.view) ? "down" : "up";
  }
  if (dir) await transition(dir, apply).updateCallbackDone.catch(() => {}); else apply();
}

/* ---------- spatial folder motion (FLIP on on-screen nodes only) ---------- */
// From tokens.css, so the JS-driven motion (FLIP, swipes, story slides) eases like the CSS does.
const EASE_OUT = getComputedStyle(document.documentElement).getPropertyValue("--ease-out").trim() || "cubic-bezier(0.2, 0.8, 0.2, 1)";
let pendingOpen = null;               // {path, rect, src} of the folder card just clicked

$("#fold .cards").addEventListener("click", e => {
  const a = e.target.closest(".fcard");
  if (!a) return;
  if (typeof folderClick === "function" && folderClick(e, a)) return;   // selecting folders (organize.js)
  const cv = a.querySelector(".cv");
  pendingOpen = { path: a.dataset.path, rect: cv.getBoundingClientRect(), src: cv.querySelector("img")?.getAttribute("src") };
});

function visibleNodes(max = 90) {
  const vr = scroller.getBoundingClientRect(), out = [];
  for (const n of document.querySelectorAll("#fold .fcard, #space .tile")) {
    const box = (n.classList.contains("fcard") ? n.querySelector(".cv") : n).getBoundingClientRect();
    if (box.bottom > vr.top && box.top < vr.bottom && box.right > vr.left && box.left < vr.right) {
      out.push([n, box]);
      if (out.length >= max) break;
    }
  }
  return out;
}

const centre = b => [b.left + b.width / 2, b.top + b.height / 2];
function fallbackRect() {
  const vr = scroller.getBoundingClientRect();
  return new DOMRect(vr.left + vr.width / 2 - 50, vr.top + vr.height / 2 - 50, 100, 100);
}

let layer = null;                     // fixed overlay for ghosts; below the top bar
function flipLayer() {
  if (!layer) { layer = el("div", "flip-layer"); document.body.append(layer); }
  return layer;
}

function ghostAt(rect, src) {
  const g = el("div", "flip-ghost");
  Object.assign(g.style, { left: `${rect.left}px`, top: `${rect.top}px`, width: `${rect.width}px`, height: `${rect.height}px` });
  if (src) { const img = el("img"); img.alt = ""; img.src = src; g.append(img); }
  flipLayer().append(g);
  return g;
}

function fanOut(rect, ghost) {
  rect = rect || fallbackRect();
  const [cx, cy] = centre(rect), nodes = visibleNodes();
  const far = Math.max(1, ...nodes.map(([, b]) => Math.hypot(centre(b)[0] - cx, centre(b)[1] - cy)));
  for (const [n, b] of nodes) {
    const [x, y] = centre(b), s = Math.min(1, rect.width / b.width) * 0.5;
    n.animate(
      [{ transform: `translate(${cx - x}px, ${cy - y}px) scale(${s})`, opacity: 0 }, { transform: "none", opacity: 1 }],
      { duration: 270, delay: Math.hypot(x - cx, y - cy) / far * 50, easing: EASE_OUT, fill: "backwards" });
  }
  $("#fold .crumbs").animate([{ opacity: 0, transform: "translateY(-4px)" }, { opacity: 1, transform: "none" }], { duration: 220, easing: EASE_OUT });
  if (ghost) {
    ghost.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "scale(1.18)" }], { duration: 220, easing: EASE_OUT })
      .finished.finally(() => ghost.remove());
  }
}

function liftVisible() {
  // Copy what's on screen into the overlay so it can fly into the parent's card after the swap.
  return visibleNodes(80).map(([n, b]) => {
    const src = (n.classList.contains("fcard") ? n.querySelector(".cv img") : n.querySelector("img"))?.getAttribute("src");
    return [ghostAt(b, n.classList.contains("pending") || n.classList.contains("err") ? null : src), b];
  });
}

function converge(lifted, targetPath) {
  const vr = scroller.getBoundingClientRect();
  const card = [...document.querySelectorAll("#fold .fcard")].find(a => a.dataset.path === targetPath);
  let rect = card?.querySelector(".cv").getBoundingClientRect();
  if (rect && (rect.top < vr.top || rect.bottom > vr.bottom)) {     // bring the card on screen first
    scroller.scrollTop += rect.top - vr.top - (vr.height - rect.height) / 2;
    render();
    rect = card.querySelector(".cv").getBoundingClientRect();
  }
  rect = rect || fallbackRect();
  const [cx, cy] = centre(rect);
  const far = Math.max(1, ...lifted.map(([, b]) => Math.hypot(centre(b)[0] - cx, centre(b)[1] - cy)));
  const done = lifted.map(([g, b]) => {
    const [x, y] = centre(b), s = Math.min(1, rect.width / b.width) * 0.35;
    const d = Math.hypot(x - cx, y - cy) / far;
    return g.animate(
      [{ transform: "none", opacity: 1 }, { transform: `translate(${cx - x}px, ${cy - y}px) scale(${s})`, opacity: 0 }],
      { duration: 280, delay: (1 - d) * 40, easing: "cubic-bezier(0.4, 0, 0.6, 1)", fill: "forwards" }).finished;
  });
  scroller.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 240, easing: EASE_OUT });
  card?.querySelector(".cv").animate([{ transform: "scale(0.94)" }, { transform: "scale(1.02)", offset: 0.6 }, { transform: "none" }],
                                     { duration: 260, delay: 160, easing: EASE_OUT });
  const cleanup = () => lifted.forEach(([g]) => g.remove());
  Promise.allSettled(done).then(cleanup);
  setTimeout(cleanup, 800);            // belt and braces if an animation is interrupted
}
let loadDone = Promise.resolve();        // the load() a hash change started, for goHash
window.addEventListener("hashchange", () => { loadDone = load(); });
/* Go to `hash` and resolve once that view is on screen (location.hash alone only queues a hashchange). */
function goHash(hash) {
  if (hash === location.hash) return (loadDone = load());
  return new Promise(res => {
    addEventListener("hashchange", () => res(loadDone.catch(() => {})), { once: true });   // runs after the listener above
    location.hash = hash;
  });
}

/* On the phone, the More hub (#library) is the level above Favourites, Memories, Albums, People, Review and Trash. */
const HUB_KIDS = new Set(["favourites", "memories", "albums", "people", "organised", "trash", "hidden", "personal", "unreadable", "places"]);
// Phone: Albums and Favourites are bottom tabs (no level above); People and Places sit under the #pp hub.
const HUB_TABS = new Set(["albums", "favourites"]);
const HUB_UP = { people: "#pp", places: "#pp" };
function goUp() {
  if (goUpView()) return true;
  if (!document.body.classList.contains("mobile") || !HUB_KIDS.has(S.view) || HUB_TABS.has(S.view)) return false;
  location.hash = HUB_UP[S.view] || "#library";
  return true;
}
function goUpView() {
  if (S.view === "organised") return orgUp();
  if (S.view === "memories") { if (!route().eventId) return false; location.hash = "#memories"; return true; }
  if (S.view === "albums") { if (!route().albumId) return false; location.hash = "#albums"; return true; }
  if (S.view === "people") { if (!route().personId) return false; location.hash = "#people"; return true; }
  if (S.view === "places") return plUp();
  if (S.view === "search") { searchBox.value = ""; location.hash = searchFrom || "#"; return true; }
  if (S.view !== "folders" || !curFolder || curFolder === ROOT_DIR) return false;
  location.hash = folderHref(curFolder.slice(0, curFolder.lastIndexOf("/")));
  return true;
}

const RANGE = new Intl.DateTimeFormat(undefined, { month: "short", year: "numeric" });
function span(f) {
  if (!f.t0) return "";
  const a = RANGE.format(new Date(f.t0 * 1000)), b = RANGE.format(new Date(f.t1 * 1000));
  return a === b ? a : `${a} – ${b}`;
}

const FOLDERS_GOING = new Set();       // folders on their way to the Trash: drawn as gone already
function drawFolder(path, direct) {
  // Breadcrumb
  const crumbs = $("#fold .crumbs");
  crumbs.replaceChildren();
  const parts = path.split("/");
  parts.forEach((name, k) => {
    const p = parts.slice(0, k + 1).join("/");
    if (k) crumbs.append(el("i", null, "›"));
    const label = k === 0 ? "Folders" : name;
    if (k === parts.length - 1) crumbs.append(el("span", null, label));
    else { const a = el("a", null, label); a.href = folderHref(p); a.dataset.path = p; crumbs.append(a); }
  });
  const fin = el("button", "mx-btn small crumb-act", `Show in ${PLATFORM.file_manager}`);
  fin.dataset.act = "reveal";                     // the phone hides every [data-act=reveal] (mobile.css)
  fin.title = `Open this folder in ${PLATFORM.file_manager}`;
  fin.onclick = () => revealFolder(path);
  crumbs.append(fin);
  if (typeof deleteFolder === "function" && folderDeletable(path)) {
    const del = el("button", "mx-btn small crumb-act crumb-del", "Delete folder");
    del.title = "Move this folder's photos to the Trash and remove the folder (Undo brings it all back)";
    del.onclick = () => deleteFolder(path);
    crumbs.append(del);
    // The phone: one Options button instead of pills beside the title (mobile.css shows it, hides .crumb-del).
    const opt = el("button", "mx-icon crumb-opt");
    opt.type = "button";
    opt.innerHTML = icon("more");
    opt.setAttribute("aria-label", "Folder options");
    opt.setAttribute("aria-haspopup", "menu");
    opt.title = "Folder options";
    opt.onclick = () => openMenu(opt, [{ label: "Delete folder", icon: "trash", danger: true, run: () => deleteFolder(path) }]);
    crumbs.append(opt);
  }
  // Immediate subfolders
  const depth = parts.length;
  const going = p => [...FOLDERS_GOING].some(g => p === g || p.startsWith(g + "/"));   // being deleted (organize.js)
  const subs = Object.keys(FOLDERS).filter(p => p.startsWith(path + "/") && p.split("/").length === depth + 1 && !going(p))
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" }));
  const cards = $("#fold .cards");
  cards.replaceChildren(...subs.map(p => {
    const f = FOLDERS[p], a = el("a", "fcard"), cv = el("div", "cv");
    a.href = folderHref(p);
    a.dataset.path = p;
    const cover = pickCover(p, f.covers, f.cover);
    if (cover) { const img = el("img"); img.loading = "lazy"; img.decoding = "async"; img.alt = ""; img.src = `/thumb/${cover}.webp`; cv.append(img); }
    const nsub = Object.keys(FOLDERS).filter(q => q.startsWith(p + "/") && q.split("/").length === depth + 2 && !going(q)).length;
    if (nsub) cv.append(el("span", "sub", `${nsub} folder${nsub > 1 ? "s" : ""}`));
    if (typeof folderMovable === "function" && route().view === "folders" && folderMovable(p)) {
      const chk = el("button", "chk");
      chk.type = "button";
      chk.setAttribute("aria-label", `Select ${p.split("/").pop()}`);
      cv.append(chk);
      a.draggable = !document.body.classList.contains("mobile");   // the phone selects by long-press instead
      a.classList.toggle("sel", FSEL.has(p));
    }
    a.append(cv, el("b", null, p.split("/").pop()), el("small", null, [`${fmtN(f.n)} item${f.n === 1 ? "" : "s"}`, span(f)].filter(Boolean).join(" · ")));
    return a;
  }));
  cards.querySelector(".here")?.remove();
  fold.querySelector(".here")?.remove();
  for (const x of fold.querySelectorAll(".orgbar, .pinfo")) x.hidden = true;
  if (subs.length && direct) fold.append(el("p", "here", `In this folder · ${fmtN(direct)}`));
}
const fold = $("#fold");

/* One empty state for every grid view: an icon, what is missing, and what to do about it. The page's own
   #empty carries the Photos hint in data-hint (the desktop mentions Upload and Rescan; the phone has neither). */
const EMPTY_HINT = $("#empty").dataset.hint || "";
function emptyState(r, D) {
  const [ic, title, hint] =
    hasFilter() && !["trash", "search", "memories"].includes(r.view) ? ["search", "Nothing matches these filters", "Clear the filters to see everything."]
    : r.view === "trash" ? ["trash", "Trash is empty", "Deleted photos wait here until you restore them."]
    : r.view === "hidden" ? ["eyeoff", "Nothing hidden", "Select photos, or press H in the viewer, and choose Hide."]
    : r.view === "personal" ? (D.locked ? ["lock", "Personal is locked", "Enter your password above to open it."]
      : ["lock", "Nothing in Personal", "Select photos, choose Hide, then Personal."])
    : r.view === "favourites" ? ["heart", "No favourites yet", "Use the heart in the viewer to mark photos."]
    : r.view === "unreadable" ? ["library", "Every file can be read", "Nothing here: all files in the library opened fine."]
    : r.view === "memories" ? ["sparkle", "No memories today", "Photos taken on this day in past years show up here."]
    : r.view === "albums" ? (r.albumId ? ["album", "This album is empty", "Select photos anywhere in your library to add them."]
      : ["album", "No albums yet", "Choose + New album, or select photos and choose Add to album…"])
    : r.view === "people" ? (r.personId ? ["people", "No photos of this person yet", ""]
      : ["people", "No people yet", D?.face_models ? PEOPLE_WAIT : PEOPLE_NO_MODELS])
    : r.view === "places" ? plEmpty(r, D)
    : r.view === "search" ? ["search", D?.error || "Nothing matched", D?.error ? ""
      : D?.clip === false ? SEARCH_NO_CLIP + " Try a name, words written in a photo, or file:IMG_01."
      : "Try other words, or clear the date and type filters."]
    : ["library", "No photos yet", EMPTY_HINT];
  const box = $("#empty"), i = el("span", "mx-empty-ic");
  i.innerHTML = icon(ic);
  box.replaceChildren(i, el("b", null, title), ...(hint ? [el("span", "mx-empty-hint", hint)] : []));
}
const DELETED = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });

function buildSections() {
  if (S.view === "trash") return buildTrashSections();
  if (S.view === "organised") return buildOrgSections();
  if (S.view === "memories") return buildMemorySections();
  if (S.view === "search") {
    // Ranked by how well each photo fits, not by date: one section, best first.
    const q = route().q || "";
    S.secs = S.n ? [{ key: "search", start: 0, end: S.n, year: null, label: `Best matches for “${q}”`,
                      info: S.rawD?.model ? `CLIP: ${S.rawD.model}` : "" }] : [];
    return;
  }
  const { t } = S.D, secs = [];
  let cur = null;
  for (let i = 0; i < S.n; i++) {
    const d = t[i] == null ? null : new Date(t[i] * 1000);
    const key = d ? d.getFullYear() * 12 + d.getMonth() : "undated";
    if (!cur || cur.key !== key) {
      cur = { key, start: i, end: i + 1, year: d ? d.getFullYear() : null, label: d ? MONTH.format(d) : "Undated" };
      secs.push(cur);
    } else cur.end = i + 1;
  }
  S.secs = secs;
}

const TRASH_OLD_DAYS = 30;              // P3.5: "Empty older than 30 days"
const trashAgeDays = at => Math.floor((Date.now() / 1000 - at) / 86400);
const trashAgeLabel = d => d < 1 ? "today" : d === 1 ? "yesterday" : `${fmtN(d)} days ago`;
const trashOldBatches = () => (S.D?.batches || []).filter(B => trashAgeDays(B.at) >= TRASH_OLD_DAYS).map(B => B.batch);

function buildTrashSections() {
  // One section per delete, newest first: "Deleted Mon 1 Dec, 15:40" · count · size · where from.
  const { b, batches } = S.D, secs = [];
  // Every Trash refresh passes through here: an empty Trash has nothing to empty, so the button says so.
  const empty = $("#empty-trash");
  if (empty) {
    empty.disabled = !S.n;
    empty.title = S.n ? "Delete everything in the Trash for good" : "The Trash is empty";
  }
  const old = $("#empty-old");
  if (old) {
    const n = trashOldBatches().length;
    old.disabled = !n;
    old.title = n ? `Delete the ${fmtN(n)} batch${n === 1 ? "" : "es"} put in the Trash more than ${TRASH_OLD_DAYS} days ago, for good`
      : `Nothing in the Trash is older than ${TRASH_OLD_DAYS} days`;
  }
  for (let i = 0; i < S.n; i++) {
    const last = secs[secs.length - 1];
    if (last && last.key === b[i]) { last.end = i + 1; continue; }
    const B = batches[b[i]], at = new Date(B.at * 1000);
    secs.push({ key: b[i], start: i, end: i + 1, year: at.getFullYear(), batch: B.batch,
                label: `Deleted ${DELETED.format(at)} · ${trashAgeLabel(trashAgeDays(B.at))}`,
                info: [`${fmtN(B.files)} item${B.files > 1 ? "s" : ""}`, fmtBytes(B.bytes), `from ${B.from.join(", ")}`].join(" · ") });
  }
  S.secs = secs;
}

/* ---------- layout ---------- */
function rowAt(y) {                 // first row whose bottom is below y
  const R = S.rows;
  let lo = 0, hi = R.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (R[mid].y + R[mid].h <= y) lo = mid + 1; else hi = mid;
  }
  return lo;
}

const gridTop = () => scroller.scrollTop - space.offsetTop;   // scroll position inside the grid

function anchor() {
  if (!S.rows.length) return null;
  const top = gridTop();
  if (top < 0) return null;
  for (let r = rowAt(top); r < S.rows.length; r++)
    if (S.rows[r].k === 1) return { i: S.rows[r].a, off: S.rows[r].y - top };
  return null;
}

function relayout(fresh) {
  const a = fresh ? null : anchor();
  const W = space.clientWidth, target = ZOOM[S.zoom];
  const cols = S.fixedCols || Math.max(2, Math.round((W + GAP) / (target + GAP)));   // fixedCols: mobile.js
  const cell = Math.floor((W - GAP * (cols - 1)) / cols);
  const rows = [], rowOf = new Int32Array(S.n);
  let y = 0;
  for (const s of S.secs) {
    s.row = rows.length;
    rows.push({ k: 0, y, h: HEAD, s });
    y += HEAD;
    for (let i = s.start; i < s.end; i += cols) {
      const b = Math.min(i + cols, s.end);
      for (let j = i; j < b; j++) rowOf[j] = rows.length;
      rows.push({ k: 1, y, h: cell, a: i, b });
      y += cell + GAP;
    }
    y += SEC_PAD;
  }
  Object.assign(S, { rows, rowOf, cols, cell, height: y + 40 });
  space.style.height = `${S.height}px`;
  for (const [, e] of active) { e.remove(); pool[e._k].push(e); }
  active.clear();
  // Keep the top photo where it was. Its row may be gone (e.g. Trash just emptied, or the anchor was deleted):
  // then stay put, clamped to the new, maybe shorter grid.
  const maxTop = Math.max(0, space.offsetTop + S.height - scroller.clientHeight);
  if (a && a.i < S.n && rows[rowOf[a.i]]) scroller.scrollTop = Math.min(maxTop, Math.max(0, space.offsetTop + rows[rowOf[a.i]].y - a.off));
  else if (scroller.scrollTop > maxTop) scroller.scrollTop = maxTop;
  render();
  drawMarks();
  if (typeof recentFit === "function") recentFit();   // the "Added today" strip keeps the grid's tile size
}

/* ---------- windowed render ---------- */
const active = new Map();           // row index -> element
const pool = { 0: [], 1: [] };      // recycled elements by kind

function render() {
  if (!S.rows.length) { for (const [, e] of active) e.remove(); active.clear(); return; }
  const top = gridTop(), vh = scroller.clientHeight;
  const need = [];
  for (let r = rowAt(top - vh); r < S.rows.length && S.rows[r].y < top + 2 * vh; r++) need.push(r);
  const keep = new Set(need);
  for (const [r, e] of active) if (!keep.has(r)) { active.delete(r); e.remove(); pool[e._k].push(e); }
  const frag = document.createDocumentFragment();
  for (const r of need) if (!active.has(r)) {
    const row = S.rows[r], e = fill(row, pool[row.k].pop());
    active.set(r, e);
    frag.appendChild(e);
  }
  space.appendChild(frag);
  movePos();
}

function fill(row, e) {
  if (row.k === 0) {
    e = e || Object.assign(el("div", "head"), { _k: 0 });
    const chk = el("button", "hchk");
    chk.setAttribute("aria-label", `Select ${row.s.label}`);
    e._s = row.s;
    if (row.s.batch) {
      const btn = el("button", "mx-btn small hrestore", "Restore");
      btn.title = "Put these back where they were";
      const del = el("button", "mx-btn small hpurge", "Delete…");
      del.title = "Delete this batch for good";
      e.replaceChildren(chk, el("span", null, row.s.label), el("small", "hinfo", row.s.info), btn, del);
    } else {
      // Organised sections link to their proposal and carry a one-line summary.
      const label = row.s.href ? Object.assign(el("a", "hlink", row.s.label), { href: row.s.href }) : el("span", null, row.s.label);
      e.replaceChildren(chk, label, el("small", null, fmtN(row.s.end - row.s.start)));
      if (row.s.info) e.append(el("small", "hinfo", row.s.info));
    }
    let all = true;
    for (let j = row.s.start; j < row.s.end && all; j++) all = SEL.has(S.D.id[j]);
    e.classList.toggle("sel", all && SEL.size > 0);
  } else {
    e = e || Object.assign(el("div", "row"), { _k: 1 });
    const want = row.b - row.a;
    while (e.children.length < want) e.appendChild(newTile());
    while (e.children.length > want) e.lastChild.remove();
    for (let j = 0; j < want; j++) setTile(e.children[j], row.a + j);
  }
  e.style.transform = `translateY(${row.y}px)`;
  e.style.height = `${row.h}px`;
  return e;
}

function newTile() {
  const t = el("div", "tile"), img = el("img"), chk = el("button", "chk");
  img.decoding = "async"; img.draggable = false; img.alt = "";
  img.onerror = () => t.classList.add("err");
  chk.setAttribute("aria-label", "Select");
  t.draggable = true;                  // drag onto a folder card / breadcrumb to move
  t.append(img, el("span", "dur"), el("span", "live", "Live"), el("span", "fav-mark"), chk);
  t.querySelector(".fav-mark").innerHTML = icon("heart", "fillable");
  return t;
}

function setTile(t, i) {
  const { h, ok, v, d, l, f } = S.D, img = t.firstChild;
  t.style.width = t.style.height = `${S.cell}px`;
  t.dataset.i = i;
  t.classList.toggle("err", ok[i] === 2);
  if (S.D.err) t.title = `${S.D.path?.[i]?.split("/").pop() || ""}: ${S.D.err[i] || "could not be read"}`;
  t.classList.toggle("pending", ok[i] === 0);
  t.classList.toggle("vid", !!v[i]);
  t.classList.toggle("live", !!(l?.[i] && !v[i]));
  t.classList.toggle("fav", !!f?.[i]);
  t.classList.toggle("best", !!S.D.b?.[i]);
  t.classList.toggle("txt", !!(S.D.tx?.[i] && !v[i]));          // search: found by the words in the photo
  t.children[1].textContent = v[i] ? dur(d[i]) : S.D.b?.[i] ? "Sharpest" : S.D.tx?.[i] ? "Text" : "";
  t.classList.toggle("sel", SEL.has(S.D.id[i]));
  const going = LEAVING.get(S.D.id[i]);                 // never a stale hidden tile from the pool
  t.classList.toggle("tfx-gone", going === "tfx-gone");
  t.classList.toggle("mfx-gone", going === "mfx-gone");
  const src = ok[i] === 1 ? thumbURL(i) : "";
  if (img.getAttribute("src") !== src) src ? (img.src = src) : img.removeAttribute("src");
}

let raf = 0;
scroller.addEventListener("scroll", () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; render(); }); }, { passive: true });
new ResizeObserver(() => S.D && relayout()).observe(scroller);
space.addEventListener("click", e => {
  const h = e.target.closest(".hchk");
  if (h) return selectSection(h.parentElement._s);
  const rb = e.target.closest(".hrestore");
  if (rb) return restoreBatch(rb.parentElement._s.batch);
  const pb = e.target.closest(".hpurge");
  if (pb) return emptyTrash([pb.parentElement._s.batch]);
  const t = e.target.closest(".tile");
  if (!t) return;
  const i = +t.dataset.i;
  // Once anything is selected, clicks select (like Google Photos); shift = range, ⌘/ctrl = toggle.
  if (e.target.closest(".chk") || SEL.size || e.shiftKey || e.metaKey || e.ctrlKey) return toggleSelect(i, e.shiftKey);
  openLB(i);
});

function setZoom(z) {
  z = Math.min(ZOOM.length - 1, Math.max(0, z));
  if (z === S.zoom) return;
  S.zoom = z; localStorage.zoom = z; relayout();
}
$("#zin").onclick = () => setZoom(S.zoom + 1);
// Quit: the same as Ctrl-C in the terminal. The server stops in steps (background work, phone, backup, snapshot);
// #stopped shows each one live from GET /api/shutdown/status and says "safe to close" only once the server reports
// ready_to_close, i.e. every step is finished and the process is about to exit. If the connection drops before
// that, the page says so instead of claiming a clean stop.
const QUIT = { on: false, t0: 0, step: "", stepAt: 0 };
const qsPart = s => $("#stopped").querySelector(s);          // the phone's #stopped is an empty stub: may be null
const quitSleep = ms => new Promise(r => setTimeout(r, ms));

function quitList(sel, items) {
  const ul = qsPart(sel);
  if (!ul) return;
  ul.replaceChildren(...items.map(t => el("li", null, t)));
  ul.hidden = !items.length;
}

function quitRender(st) {
  const now = Date.now();
  const step = st?.step || "Stopping Photos…";
  if (step !== QUIT.step) { QUIT.step = step; QUIT.stepAt = now; }
  const slow = now - QUIT.stepAt > 3000 ? ` — still working (${Math.round((now - QUIT.stepAt) / 1000)} s)` : "";
  const line = qsPart(".qs-step");
  if (line) line.textContent = step + (st?.detail ? ` (${st.detail})` : "") + slow;
  quitList(".qs-done", st?.done || []);
  quitList(".qs-warn", st?.warnings || []);
  const force = qsPart(".qs-force");
  if (force && now - QUIT.t0 > 3000 && !st?.forced) force.hidden = false;
  if (force && st?.forced) { force.disabled = true; force.textContent = "Forcing stop…"; }
}

function quitEnd(kind, st) {
  const box = $("#stopped");
  box.classList.add(kind === "done" ? "is-done" : "is-lost");
  const title = qsPart(".qs-title"), line = qsPart(".qs-step"), note = qsPart(".qs-note"), force = qsPart(".qs-force");
  if (force) force.hidden = true;
  if (note) note.hidden = false;
  if (kind === "done") {
    if (title) title.textContent = "Photos has stopped — safe to close this browser tab.";
    if (line) line.textContent = st?.warnings?.length ? "Stopped, with the warnings below." : "Everything was saved.";
    document.title = "Photos (stopped)";
  } else {
    // Refused at once: the listener is gone, so the server exited (or crashed) before confirming every step.
    // Timed out: it is still there but not answering.
    if (title) title.textContent = kind === "timeout" ? "Photos isn't responding" : "Connection closed";
    if (line) line.textContent = (kind === "timeout"
      ? "Photos stopped answering before it confirmed every step finished."
      : "Photos exited before confirming every step finished.")
      + " Check the terminal if anything is still running." + (st?.step ? ` Last step: ${st.step}` : "");
    document.title = kind === "timeout" ? "Photos (not responding)" : "Photos (connection closed)";
  }
  quitList(".qs-warn", st?.warnings || []);
}

async function quitStatus() {
  const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 2000);
  try {
    const r = await fetch("/api/shutdown/status", { cache: "no-store", signal: ctl.signal });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return { st: await r.json() };
  } catch (e) {
    return { fail: ctl.signal.aborted ? "timeout" : "closed" };
  } finally { clearTimeout(t); }
}

// Show the shutdown screen and follow the server until it is done (st: the answer to POST /api/shutdown, if any).
async function quitWatch(st) {
  if (QUIT.on) return;
  QUIT.on = true;
  QUIT.t0 = Date.now();
  deskPresence.close();                                       // this tab no longer counts as "Photos is open"
  clearTimeout(statusTimer);
  $("#power").disabled = true;
  document.body.classList.add("is-stopped");
  $("#stopped").hidden = false;
  document.title = "Photos (stopping…)";
  let misses = 0, fail = null;
  for (;;) {
    quitRender(st);
    if (st?.ready_to_close) return quitEnd("done", st);
    await quitSleep(250);
    const got = await quitStatus();
    if (got.st) { st = got.st; misses = 0; continue; }
    fail = got.fail;
    if (++misses >= 3) return quitEnd(fail, st);
  }
}

$("#power").onclick = async () => {
  $("#power").disabled = true;
  let st = null;
  try {
    const r = await fetch("/api/shutdown", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (r.status === 403) { $("#power").disabled = false; return toast("Quit works only on the computer running Photos"); }
    if (r.ok) st = await r.json();
  } catch { /* already gone: quitWatch finds out */ }
  quitWatch(st);
};

const qsForce = qsPart(".qs-force");
if (qsForce) qsForce.onclick = async () => {
  qsForce.disabled = true;
  qsForce.textContent = "Forcing stop…";
  try {
    await fetch("/api/shutdown", { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"force":true}' });
  } catch { /* the poll reports what happened */ }
};

// Closing every Photos tab quits Photos too (server.Presence). Each desktop tab holds an EventSource on /api/client:
// a closed tab, a quit or crashed browser all close it, so the server notices even when pagehide never fires.
// A reload is fine: the server waits a few seconds for a tab to come back. The stream also tells this tab when a
// shutdown starts elsewhere (Ctrl-C, another tab's Quit), so it shows the shutdown screen too. Not on the phone.
const deskPresence = (() => {
  if (!document.body.classList.contains("desk") || !window.EventSource) return { close() {} };
  const tab = (crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2) + Date.now().toString(36))
    .replace(/[^A-Za-z0-9_-]/g, "");
  let es = null, closed = false;
  const open = () => {
    es = new EventSource(`/api/client?tab=${tab}`);
    es.addEventListener("stopping", () => quitWatch(null));
    // Uploads arriving from any device (a phone): incoming.js shows them next to ⇧.
    es.addEventListener("uploads", e => { try { dispatchEvent(new CustomEvent("photolib:uploads", { detail: JSON.parse(e.data) })); } catch { /* a torn event: the next one comes within a second */ } });
    // The library drive was pulled out (or isn't there): the server restarts into its Storage not found page,
    // which brings this view back (the hash) once the drive is plugged in again.
    es.addEventListener("storage", () => {
      if (closed) return;
      closed = true;
      es.close();
      sessionStorage.photolibReturn = location.hash;
      location.replace("/");
    });
  };
  const bye = () => {
    const body = JSON.stringify({ tab });
    try {
      fetch("/api/client/bye", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body })
        .catch(() => {});
    } catch {
      navigator.sendBeacon?.("/api/client/bye", new Blob([body], { type: "application/json" }));
    }
  };
  addEventListener("pagehide", () => { if (!closed) bye(); });
  addEventListener("pageshow", e => { if (e.persisted && !closed) { es?.close(); open(); } });   // back from bfcache
  open();
  return { close() { closed = true; es?.close(); } };
})();
$("#zout").onclick = () => setZoom(S.zoom - 1);
/* Themes: a menu under the theme button (tokens.css holds the colours, themeboot.js the keys and day/dusk pairs). */
const THEMES = [
  // key, name, line, canvas, accent (the swatch)
  ["oasis-dusk", "Oasis Dusk", "Warm glass, lime accent", "#24231b", "#d4f34a"],
  ["oasis-day", "Oasis Daylight", "Cream glass, ink buttons", "#efebe1", "#1d1c17"],
  ["analog-day", "Analog", "Baskerville · Ivory prints", "#efe1ca", "#94351f"],
  ["analog-dusk", "Analog", "Baskerville · Darkroom", "#1c1512", "#ffab75"],
  ["cafe-day", "Chameleon Café", "Avenir Next · Rose", "#f6dada", "#762020"],
  ["cafe-dusk", "Chameleon Café", "Avenir Next · Burgundy", "#271415", "#f69a9a"],
  ["oled-day", "Obsidian", "Monochrome white", "#fff", "#111"],
  ["slate-day", "Nordic Slate", "Pale blue-grey", "#e8f0f5", "#21627a"],
  ["oled", "Obsidian", "True black for OLED", "#000", "#f4f4f6"],
  ["slate", "Nordic Slate", "Cool blue-grey", "#141a22", "#8ccbe0"],
];
// `pick`: the user chose it (menu or sun/moon), so it is saved; otherwise (no choice yet) the Oasis family
// follows the system's light/dark setting, live.
function applyTheme(t, pick) {
  t = themeSet(t);
  if (pick) localStorage.theme = t;
  const m = document.querySelector('meta[name="theme-color"]');
  if (m) m.content = getComputedStyle(document.documentElement).getPropertyValue("--paper").trim();
  const dn = document.getElementById("daynight");
  const tile = document.querySelector(".hub-theme small");
  if (tile) tile.textContent = THEMES.find(row => row[0] === t)[1];
  if (dn) {
    const day = document.documentElement.dataset.mode === "light";
    dn.innerHTML = icon(day ? "moon" : "sun");
    dn.setAttribute("aria-label", day ? "Switch to dark mode" : "Switch to light mode");
    dn.title = day ? "Dark mode" : "Light mode";
  }
}
function themeFlip(e) {
  themeReveal(THEME_PAIR[document.documentElement.dataset.theme], e?.currentTarget);
}
// A picked theme spreads out from what was clicked: the new page is revealed through a growing circle
// (a View Transition: the old page is a still underneath). Resolves when it's done.
function themeReveal(t, from) {
  if (!document.startViewTransition || reduceMotion.matches || document.hidden || !from?.getBoundingClientRect) {
    applyTheme(t, true);
    return Promise.resolve();
  }
  const r = from.getBoundingClientRect(), x = Math.round(r.left + r.width / 2), y = Math.round(r.top + r.height / 2);
  const R = Math.ceil(Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y)));
  const root = document.documentElement;
  root.dataset.nav = "theme";
  const vt = document.startViewTransition(() => applyTheme(t, true));
  vt.ready.then(() => root.animate({ clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${R}px at ${x}px ${y}px)`] },
                                   { duration: 720, easing: "cubic-bezier(0.65, 0, 0.35, 1)", pseudoElement: "::view-transition-new(root)" }))
    .catch(() => {});
  return vt.finished.catch(() => {}).finally(() => { if (root.dataset.nav === "theme") delete root.dataset.nav; });
}
matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => { if (!localStorage.theme) applyTheme(themeAuto()); });
function themeMenu(btn) {
  const old = $(".th-pop:not(.closing)");
  if (old) { popOut(old).then(() => old.remove()); btn.setAttribute("aria-expanded", "false"); return; }
  const pop = el("div", "th-pop");
  pop.setAttribute("role", "menu");
  pop.setAttribute("aria-label", "Theme");
  const light = document.documentElement.dataset.mode === "light";
  pop.append(el("h3", null, light ? "Light themes" : "Dark themes"));
  const cur = document.documentElement.dataset.theme;
  for (const pair of THEME_FAMILIES) {
    const [k, name, sub, bg, fg] = THEMES.find(row => row[0] === pair[light ? 0 : 1]);
    const b = el("button");
    b.type = "button";
    b.setAttribute("role", "menuitemradio");
    b.setAttribute("aria-checked", String(k === cur));
    b.dataset.theme = k;
    b.innerHTML = `<i class="th-sw" style="background:${bg};--sw2:${fg}"></i><span></span>${icon("check")}`;
    b.querySelector("span").append(name, el("small", null, sub));
    pop.append(b);
  }
  const flip = el("button", "th-flip", light ? "Switch to dark mode" : "Switch to light mode");
  flip.type = "button";
  flip.setAttribute("role", "menuitem");
  pop.append(flip);
  document.body.append(pop);
  // Open into the window: a button on the left (the sidebar) grows rightward; one near the bottom grows upward.
  const r = btn.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight, onLeft = r.left < innerWidth / 2;
  pop.style.left = `${Math.round(Math.max(8, Math.min(innerWidth - w - 8, onLeft ? r.left : r.right - w)))}px`;
  const below = r.bottom + 8 + h <= innerHeight - 8, above = r.top - 8 >= h;
  if (!below && (above || r.top > innerHeight - r.bottom)) {
    pop.style.top = "auto";
    pop.style.bottom = `${Math.round(innerHeight - r.top + 8)}px`;
    pop.style.maxHeight = `${r.top - 16}px`;
    pop.style.overflowY = "auto";
    pop.style.transformOrigin = onLeft ? "bottom left" : "bottom right";
  } else {
    pop.style.top = `${Math.round(r.bottom + 8)}px`;
    pop.style.maxHeight = `${Math.max(120, innerHeight - r.bottom - 16)}px`;
    pop.style.overflowY = "auto";
    pop.style.transformOrigin = onLeft ? "top left" : "top right";
  }
  btn.setAttribute("aria-expanded", "true");
  popIn(pop, btn);
  pop.querySelector('[aria-checked="true"]')?.focus({ preventScroll: true });
  const close = () => { popOut(pop).then(() => pop.remove()); btn.setAttribute("aria-expanded", "false"); removeEventListener("pointerdown", away, true); removeEventListener("keydown", key, true); };
  const away = e => { if (!pop.contains(e.target) && !btn.contains(e.target)) close(); };
  const key = e => {
    if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); btn.focus(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const bs = [...pop.querySelectorAll("button")], k = bs.indexOf(document.activeElement);
      bs[(k + (e.key === "ArrowDown" ? 1 : bs.length - 1)) % bs.length].focus();
      e.preventDefault(); e.stopPropagation();
    }
  };
  pop.addEventListener("click", e => {
    if (flip.contains(e.target)) {
      themeReveal(THEME_PAIR[cur], flip).finally(() => setTimeout(close, 120));
      return;
    }
    const b = e.target.closest("button[data-theme]");
    if (!b) return;
    for (const x of pop.querySelectorAll("[data-theme]")) x.setAttribute("aria-checked", String(x === b));
    themeReveal(b.dataset.theme, b.querySelector(".th-sw") || b).finally(() => setTimeout(close, 120));
  });
  addEventListener("pointerdown", away, true);
  addEventListener("keydown", key, true);
}
applyTheme(localStorage.theme);
const dayNight = document.getElementById("daynight");
if (dayNight) dayNight.onclick = themeFlip;

/* ---------- Options menu (•••): a popover by its button on the desktop, a bottom sheet on the phone ----------
   items: {label, icon?, img?, sub?, danger?, on?, run} | {sep: true} | {node} (own content, e.g. the star row) | null.
   opt: {title, grid, filter: placeholder, onEnter(text)}: a filter box (Enter picks the first match, else onEnter).
   One menu at a time; Esc, a tap outside or a pick closes it. Returns the close function. */
let menuClose = null;
function openMenu(btn, items, opt = {}) {
  if (menuClose) { const was = menuClose.btn; menuClose(); if (was === btn) return null; }
  const sheet = document.body.classList.contains("mobile");
  const pop = el("div", `mx-menu${sheet ? " sheet" : ""}${btn?.closest?.(".lightbox") ? " in-lb" : ""}`);
  pop.setAttribute("role", "menu");
  if (opt.title) { pop.append(el("h3", null, opt.title)); pop.setAttribute("aria-label", opt.title); }
  let q = null;
  if (opt.filter) {
    q = el("input", "mx-menu-q");
    Object.assign(q, { type: "text", placeholder: opt.filter, autocomplete: "off", spellcheck: false, enterKeyHint: "done" });
    q.setAttribute("aria-label", opt.filter);
    pop.append(q);
  }
  const list = el("div", `mx-menu-list${opt.grid ? " grid" : ""}`), rows = [];   // grid: icon tiles (the viewer's Options)
  for (const it of items) {
    if (!it) continue;
    if (it.sep) { list.append(el("hr")); continue; }
    if (it.node) { list.append(it.node); continue; }
    const b = el("button", it.danger ? "danger" : null);
    b.type = "button";
    b.setAttribute("role", "menuitem");
    if (it.img) { const im = el("img", "mx-menu-img"); im.alt = ""; im.src = it.img; b.append(im); }
    else b.insertAdjacentHTML("beforeend", it.icon ? icon(it.icon, it.fill ? "fillable" : "") : '<i class="ic"></i>');
    const t = el("span", null, it.label);
    if (it.sub) t.append(el("small", null, it.sub));
    b.append(t);
    if (it.on) b.classList.add("on");
    b._text = `${it.label} ${it.sub || ""}`.toLowerCase();
    b._keep = !!it.keep;                                  // stays while filtering (e.g. "Hide this face")
    b.onclick = () => { close(); it.run(); };
    rows.push(b);
    list.append(b);
  }
  pop.append(list);
  const scrim = sheet ? el("div", "mx-menu-scrim") : null;
  if (scrim) { scrim.onclick = () => close(); document.body.append(scrim); }
  document.body.append(pop);
  if (!sheet && btn) {
    // Open into the window, like the theme menu: below the button if it fits, else above it.
    const r = btn.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
    pop.style.left = `${Math.round(Math.max(8, Math.min(innerWidth - w - 8, r.right - w)))}px`;
    if (r.bottom + 8 + h <= innerHeight - 8 || r.top - 8 < h) {
      pop.style.top = `${Math.round(r.bottom + 8)}px`;
      pop.style.maxHeight = `${Math.max(160, innerHeight - r.bottom - 16)}px`;
    } else {
      pop.style.bottom = `${Math.round(innerHeight - r.top + 8)}px`;
      pop.style.maxHeight = `${Math.max(160, r.top - 16)}px`;
    }
  }
  if (sheet) requestAnimationFrame(() => pop.classList.add("on"));
  else { pop.classList.add("on"); popIn(pop, btn); }      // grows out of the button that opened it
  btn?.setAttribute("aria-expanded", "true");
  if (q) {
    q.addEventListener("input", () => {
      const w = q.value.trim().toLowerCase();
      for (const b of rows) b.hidden = !!w && !b._keep && !b._text.includes(w);
    });
    q.addEventListener("keydown", e => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      const b = q.value.trim() && rows.find(x => !x.hidden && !x._keep);
      if (b) b.click();
      else if (q.value.trim() && opt.onEnter) { const v = q.value.trim(); close(); opt.onEnter(v); }
    });
  }
  const away = e => { if (!pop.contains(e.target) && !btn?.contains(e.target) && e.target !== scrim) close(); };
  const key = e => {
    if (!pop.contains(e.target) && e.key !== "Escape") return;
    e.stopImmediatePropagation();                         // typing a name never fires the viewer's shortcuts
    if (e.key === "Escape") { e.preventDefault(); close(); btn?.focus?.({ preventScroll: true }); }
    else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && e.target !== q) {
      const bs = rows.filter(b => !b.hidden), k = bs.indexOf(document.activeElement);
      bs[(k + (e.key === "ArrowDown" ? 1 : bs.length - 1)) % bs.length]?.focus();
      e.preventDefault();
    }
  };
  function close() {
    if (sheet) pop.remove(); else popOut(pop).then(() => pop.remove());   // shrinks back first
    scrim?.remove();
    btn?.setAttribute("aria-expanded", "false");
    removeEventListener("pointerdown", away, true);
    removeEventListener("keydown", key, true);
    if (menuClose === close) menuClose = null;
  }
  close.btn = btn;
  menuClose = close;
  addEventListener("pointerdown", away, true);
  addEventListener("keydown", key, true);
  (q && !sheet ? q : rows[0])?.focus({ preventScroll: true });
  return close;
}
$("#theme").setAttribute("aria-haspopup", "menu");
$("#theme").setAttribute("aria-expanded", "false");
$("#theme").onclick = e => themeMenu(e.currentTarget);

/* Desktop sidebar (index.html only; the phone shell has no sidebar, so there is no button to wire).
   Open on wide windows by default; once the user has picked, that choice is kept in localStorage.sidebar. */
const sbToggle = document.getElementById("sbtoggle");
// Opening or closing the sidebar never animates layout (width, left): the state flips in one step, and the
// difference is played back with the compositor. The pane is clipped (clip-path) from its old width to its new one,
// the canvas (grid, top bar, selection bar) slides by the same amount (transform), and the labels fade in one
// after another. Closing plays on the wide layout first and flips at the end; opening flips first.
const SB_EASE = "cubic-bezier(0.16, 1, 0.3, 1)", SB_DUR = 720;
function sidebarState(open) {
  document.body.classList.toggle("side-open", open);
  if (!sbToggle) return;
  sbToggle.setAttribute("aria-expanded", String(open));
  sbToggle.setAttribute("aria-label", open ? "Collapse sidebar" : "Expand sidebar");
  sbToggle.title = open ? "Collapse sidebar" : "Expand sidebar";
}
function sidebarSet(open, animate) {
  const side = document.getElementById("sidebar");
  if (!animate || !side || reduceMotion.matches || document.body.classList.contains("side-open") === open) return sidebarState(open);
  const canvas = [...document.querySelectorAll("#scroller, header.topbar, #selbar")];
  const R = getComputedStyle(side).borderTopRightRadius || "0px";
  const wide = open ? null : side.offsetWidth;
  const opts = { duration: SB_DUR, easing: SB_EASE };
  if (open) {
    const w0 = side.offsetWidth;
    sidebarState(true);
    const d = side.offsetWidth - w0;
    side.animate([{ clipPath: `inset(0 ${d}px 0 0 round ${R})` }, { clipPath: `inset(0 0 0 0 round ${R})` }], opts);
    for (const c of canvas) c.animate([{ transform: `translateX(${-d}px)` }, { transform: "none" }], opts);
    let i = 0;
    for (const l of side.querySelectorAll(".lbl, .sb-word, .sb-lib #status")) {
      l.animate([{ opacity: 0, transform: "translateX(-8px)" }, { opacity: 1, transform: "none" }],
                { duration: 520, delay: 150 + Math.min(i++, 14) * 30, easing: SB_EASE, fill: "backwards" });
    }
    return;
  }
  // Closing: how narrow it will be (flip, measure, flip back: one layout), then play it on the wide layout.
  sidebarState(false);
  const d = wide - side.offsetWidth;
  sidebarState(true);
  const fwd = { ...opts, duration: 580, fill: "forwards" };
  const anims = [side.animate([{ clipPath: `inset(0 0 0 0 round ${R})` }, { clipPath: `inset(0 ${d}px 0 0 round ${R})` }], fwd)];
  for (const c of canvas) anims.push(c.animate([{ transform: "none" }, { transform: `translateX(${-d}px)` }], fwd));
  for (const l of side.querySelectorAll(".lbl, .sb-word, .sb-lib #status")) anims.push(l.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 220, fill: "forwards" }));
  anims[0].finished.catch(() => {}).then(() => { sidebarState(false); for (const a of anims) a.cancel(); });
}
// Collapsed rail: hovering or focusing a view shows its name beside the icon. The name moves from title to data-tip,
// so the browser's own slower tooltip doesn't show as well (the link's label still names it for screen readers).
if (sbToggle) {
  const railViews = document.getElementById("views");
  let tip = null;
  const hideTip = () => { tip?.remove(); tip = null; };
  for (const a of document.querySelectorAll("#views a[title]")) { a.dataset.tip = a.title; a.removeAttribute("title"); }
  const showTip = e => {
    const a = e.target.closest?.("#views a[data-tip]");
    if (!a || document.body.classList.contains("side-open")) return hideTip();
    const r = a.getBoundingClientRect(), side = document.getElementById("sidebar").getBoundingClientRect();
    tip ??= document.body.appendChild(el("div", "rail-tip"));
    tip.setAttribute("aria-hidden", "true");
    tip.textContent = a.dataset.tip;
    tip.style.left = `${Math.round(side.right + 8)}px`;
    tip.style.top = `${Math.round(r.top + r.height / 2)}px`;
  };
  railViews.addEventListener("pointerover", showTip);
  railViews.addEventListener("focusin", showTip);
  railViews.addEventListener("pointerleave", hideTip);
  railViews.addEventListener("focusout", hideTip);
  railViews.addEventListener("scroll", hideTip, { passive: true });
  railViews.addEventListener("click", hideTip);
}
if (sbToggle) {
  sidebarSet(localStorage.sidebar ? localStorage.sidebar === "open" : innerWidth >= 1200);
  sbToggle.onclick = () => {
    const open = !document.body.classList.contains("side-open");
    localStorage.sidebar = open ? "open" : "closed";
    sidebarSet(open, true);
  };
}
$("#rescan").onclick = async () => {
  const btn = $("#rescan");
  btn.disabled = true;
  try {
    const r = await fetch("/api/rescan", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      btn.disabled = false;
      return toast(d.error || "Cannot rescan right now");
    }
    pollStatus();
  } catch {
    btn.disabled = false;
    toast("Rescan failed");
  }
};

/* ---------- date scrubber ---------- */
function drawMarks() {
  const H = scrub.clientHeight, marks = $(".marks", scrub);
  marks.replaceChildren();
  scrub.hidden = (S.view === "folders" || S.view === "organised") && S.height < scroller.clientHeight * 3;   // not worth it for small folders
  let lastY = -99, lastYear;
  for (const s of S.secs) {
    if (s.year === lastYear) continue;
    lastYear = s.year;
    const y = S.rows[s.row].y / S.height * H;
    if (y - lastY < 16) continue;
    const m = el("span", null, s.year ?? "—");
    m.style.top = `${y}px`;
    marks.appendChild(m);
    lastY = y;
  }
  movePos();
}

function movePos() {
  const max = scroller.scrollHeight - scroller.clientHeight;
  const f = max > 0 ? Math.min(1, scroller.scrollTop / max) : 0;
  $(".pos", scrub).style.transform = `translateY(${f * (scrub.clientHeight - 2)}px)`;
}

function scrubTo(e, jump) {
  const r = scrub.getBoundingClientRect();
  const f = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
  const y = f * Math.max(0, scroller.scrollHeight - scroller.clientHeight);
  const row = S.rows[rowAt(Math.max(0, y - space.offsetTop))];
  const tip = $(".tip", scrub);
  if (row) {
    tip.hidden = false;
    tip.style.top = `${e.clientY - r.top}px`;
    tip.textContent = (row.k === 0 ? row.s : S.secs.find(s => row.a >= s.start && row.a < s.end)).label;
  }
  if (jump) scroller.scrollTop = y;
}
scrub.addEventListener("pointermove", e => scrubTo(e, e.buttons === 1));
scrub.addEventListener("pointerdown", e => { scrub.setPointerCapture(e.pointerId); scrubTo(e, true); });
scrub.addEventListener("pointerleave", () => { $(".tip", scrub).hidden = true; });

/* ---------- lightbox (keys/flow adapted from claude-photo-sorter app.js, MIT) ---------- */
const LB = { el: $(".lightbox"), i: -1, info: false, pairId: null, livePlaying: false,
             zoom: false, panX: 0, panY: 0, slideTimer: 0 };
const lbMedia = $(".media", LB.el), lbInfo = $(".info", LB.el), lbStrip = $(".lb-strip", LB.el);

const tileImg = i => space.querySelector(`.tile[data-i="${i}"] img`);
const HERO = "photo";
const setHero = (node, on) => { if (node) node.style.viewTransitionName = on ? HERO : ""; };

function decoded(i, ms = 300, url = prevURL(i)) {
  // An image, decoded (or given up on after `ms` so a slow file never stalls the click).
  const img = new Image();
  img.alt = "";
  img.src = url;
  if (img.complete && img.naturalWidth) return Promise.resolve(img);      // already in memory cache
  return Promise.race([img.decode().catch(() => {}), new Promise(r => setTimeout(r, ms))]).then(() => img);
}

async function openLB(i) {
  const { v, ok } = S.D;
  const from = tileImg(i);
  // Open at once on the grid's already-decoded thumbnail; show() swaps in the 1600px preview when it is ready.
  const img = !v[i] && ok[i] === 1 ? await decoded(i, 40, from?.currentSrc || thumbURL(i)) : null;
  const open = () => {
    setHero(from, false);
    LB.el.hidden = false;
    lbInfo.hidden = !LB.info;
    show(i, img, true);
    setHero(img, true);
  };
  setHero(from, !!img);                 // the thumbnail grows into the full photo
  await transition("lb", open).finished;
  setHero(img, false);                  // arrowing between photos shouldn't morph
}

function stopSlideshow() {
  if (LB.slideTimer) { clearInterval(LB.slideTimer); LB.slideTimer = 0; }
  lbSlidePaint(false);
}

// The bar's More button stays lit while a slideshow started from its menu runs.
function lbSlidePaint(on) {
  const b = $("[data-act=slide]", LB.el);
  b?.classList.toggle("on", on);
  if (!lbMore) return;
  $("span", b).textContent = on ? "Stop slideshow" : "Slideshow";
  $("[data-act=more]", LB.el).classList.toggle("on", on);
}

function toggleSlideshow() {
  if (LB.slideTimer) return stopSlideshow();
  if (S.n < 2) return;
  lbSlidePaint(true);
  LB.slideTimer = setInterval(() => {
    if (LB.el.hidden) return stopSlideshow();
    show((LB.i + 1) % S.n);
  }, 4000);
}

function applyLBTransform() {
  const img = lbMedia.querySelector("img");
  if (!img) return;
  if (!LB.zoom) {
    img.style.transform = "";
    return;
  }
  const vr = lbMedia.getBoundingClientRect();
  const scale = Math.max(2, (img.naturalWidth || 1600) / Math.max(1, img.clientWidth || vr.width));
  const maxX = Math.max(0, ((img.clientWidth || vr.width) * scale - vr.width) / 2 + 40);
  const maxY = Math.max(0, ((img.clientHeight || vr.height) * scale - vr.height) / 2 + 40);
  LB.panX = Math.max(-maxX, Math.min(maxX, LB.panX));
  LB.panY = Math.max(-maxY, Math.min(maxY, LB.panY));
  img.style.transform = `translate(${LB.panX}px, ${LB.panY}px) scale(${scale})`;
}

function setLBZoom(on) {
  const img = lbMedia.querySelector("img");
  if (!img || S.D.v[LB.i]) on = false;
  LB.zoom = !!on;
  LB.panX = 0; LB.panY = 0;
  lbMedia.classList.toggle("zoomed", LB.zoom);
  $("[data-act=zoom]", LB.el)?.classList.toggle("on", LB.zoom);
  applyLBTransform();
}

function clearLBVideo() {
  const prev = lbMedia.querySelector("video");
  if (prev) { prev.pause(); prev.removeAttribute("src"); prev.load(); }
}

/* The layer over a viewer video that is waiting for data: a spinner and what it is waiting for. Taps go through to
   the player, except on "Try again". (iPhone full screen is the system's player, with its own spinner.) */
const VB_SHOW_MS = 350;                 // a shorter wait shows nothing
const VB_FROZEN_MS = 700;               // playing, but the time stands still for this long
const VB_SLOW_MS = 8000;                // then say that the connection is slow
const VB_STUCK_MS = 20000;              // no data at all for this long: ask for the video again
const VB_STUCK_OPEN_MS = 30000;         // the same before the video has opened: some browsers report no progress until then
const VB_RETRY_MS = 15000;              // and when that brings nothing either
const VB_TRIES = 3;                     // reconnects in a row without playing on, then "Try again"

function makeLBVideo(mediaId, { poster = null, live = false, guard }) {
  const vid = el("video");
  vid.controls = vid.autoplay = vid.playsInline = true;
  vid.addEventListener("focus", () => vid.blur());   // the viewer's keys (Space, m, ← →) drive it, never twice
  if (poster) vid.poster = poster;
  const what = live ? "Live Photo" : "video";
  let layer = null, note = null;
  // Phones play a lighter copy of a heavy video. preparing: the computer is making it (pct: how far).
  const phone = !live && document.body.classList.contains("mobile");
  let preparing = false, pct = -1;       // -1: not known yet whether it needs one
  let converting = false, failed = false, dead = false;   // dead: neither the original nor the copy plays
  let retryTimer = 0, tries = 0;
  let pos = 0, resume = null;           // resume: { at, play } while a reconnect is under way
  let waitFrom = 0, dataAt = performance.now(), ahead = 0;
  let clock = 0, movedAt = performance.now();        // the last playback time seen, and when it last changed

  const bufferedTo = () => {            // the end of the buffered part being played
    const b = vid.buffered;
    for (let k = 0; k < b.length; k++) if (b.start(k) <= vid.currentTime + 0.2 && b.end(k) >= vid.currentTime) return b.end(k);
    return 0;
  };
  const gotData = () => { dataAt = performance.now(); };
  // Not while it is paused with a picture, or while the browser has chosen not to load yet (iPhone before a tap).
  // Once play is pressed, `paused` decides: an iPhone doesn't always report networkState LOADING while it loads.
  // WebKit can also claim enough data (readyState 3) while the picture stands still, so the clock is checked too.
  const frozen = () => !!vid.dataset.ready && !vid.paused && !vid.ended && performance.now() - movedAt > VB_FROZEN_MS;
  const waiting = () => preparing || converting || frozen() || !!resume || vid.seeking && vid.readyState < 3
    || (vid.readyState < 3 && !vid.ended && (!vid.paused || (!vid.dataset.ready && vid.networkState === 2)));

  const paint = () => {
    if (!guard()) return;
    const now = performance.now(), on = !dead && (failed || waiting());
    if (!on) waitFrom = 0;
    else if (!waitFrom) waitFrom = now;
    if (!on || (!failed && now - waitFrom < VB_SHOW_MS)) {
      layer?.remove(); layer = null;
      return;
    }
    if (!layer) {
      layer = el("div", "lb-buf");
      layer.setAttribute("role", "status");
      layer.append(el("i", "lb-buf-spin"), el("p"));
    }
    if (!layer.isConnected) lbMedia.append(layer);
    const text = failed ? `The ${what} stopped loading. Check the Wi-Fi connection.`
      : preparing && pct >= 0 ? `Preparing a lighter copy for your phone…${pct > 0 ? ` ${pct}%` : ""}`
      : converting ? (live ? "Converting Live Photo for browser playback…" : "Converting video for browser playback…")
      : resume ? "Reconnecting…"
      : now - waitFrom > VB_SLOW_MS ? "Slow connection, still loading…"
      : !vid.dataset.ready ? `Loading ${what}…` : "Buffering…";
    const p = layer.querySelector("p");
    if (p.textContent !== text) p.textContent = text;
    layer.classList.toggle("failed", failed);
    let btn = layer.querySelector("button");
    if (failed && !btn) {
      btn = el("button", "mx-btn primary", "Try again");
      btn.type = "button";
      btn.onclick = e => { e.stopPropagation(); failed = false; tries = 0; vid.hasAttribute("src") ? reconnect() : prepare(); };
      layer.append(btn);
    } else if (!failed) btn?.remove();
  };

  // Ask for the same file again and carry on from the same second.
  const reconnect = () => {
    clearTimeout(retryTimer); retryTimer = 0;
    if (!guard()) return;
    resume ||= { at: pos, play: !vid.paused || !vid.dataset.ready };
    if (tries >= VB_TRIES) {
      failed = true;
      // An ended phone session looks like a dead connection to <video>; fetch shows the "scan again" screen for it.
      fetch(vid.currentSrc || vid.src, { headers: { Range: "bytes=0-0" } }).then(r => r.body?.cancel()).catch(() => {});
      return paint();
    }
    tries++;
    gotData();
    vid.src = vid.getAttribute("src");
    vid.load();
    paint();
  };
  const reconnectSoon = () => {
    if (retryTimer || failed) return;
    resume ||= { at: pos, play: !vid.paused || !vid.dataset.ready };
    retryTimer = setTimeout(reconnect, tries ? 1000 * 2 ** tries : 300);
    paint();
  };

  // Phones: ask what to play until the lighter copy is there. The original when it is light enough, or no copy can be made.
  const prepare = async () => {
    preparing = true; pct = -1;
    for (let misses = 0; ;) {
      let j = null;
      try {
        const r = await fetch(`/video/${mediaId}.mp4?size=phone`, { cache: "no-store" });
        j = r.ok ? await r.json() : r.status === 401 ? null : { play: "original" };
      } catch {}
      if (!guard() || !preparing) return;
      if (j?.play) { preparing = false; return playFile(j.play === "small"); }
      if (j) { misses = 0; pct = j.pct || 0; }
      else if (++misses >= 8) { preparing = false; failed = true; return paint(); }
      paint();
      await new Promise(done => setTimeout(done, 1000));
      if (!guard() || !preparing) return;
    }
  };
  const playFile = small => {
    vid.dataset.small = small ? "1" : "";
    vid.src = small ? `/video/${mediaId}.mp4?size=720` : `/original/${mediaId}`;
    gotData();
    vid.load();
    paint();
  };
  // The phone's Original button (mobile.js): full quality and back, from the same second. Returns what plays now.
  vid.switchQuality = () => {
    const small = !preparing && vid.dataset.small !== "1";
    if (vid.dataset.ready) resume = { at: pos, play: !vid.paused };
    clearTimeout(retryTimer); retryTimer = 0;
    tries = 0; failed = converting = false;
    if (small) { vid.pause(); vid.removeAttribute("src"); vid.load(); prepare(); paint(); }
    else { preparing = false; playFile(false); }
    return small ? "small" : "original";
  };

  const fallback = () => {
    if (!guard()) return;
    if (vid.dataset.small) return playFile(false);     // the lighter copy doesn't play: the original might
    if (!vid.dataset.fallback) {
      vid.dataset.fallback = "1";
      converting = true;
      vid.src = `/video/${mediaId}.mp4`;
      vid.load();
      paint();
    } else {
      dead = true; converting = false; resume = null;
      paint();
      if (!note) { note = el("p", "lb-note"); lbMedia.append(note); }
      note.textContent = live
        ? "This Live Photo video can't play in the browser. Use “Original” to open it."
        : "This video format can't play in the browser. Use “Original” to open it.";
    }
  };
  vid.onerror = () => {
    if (!guard() || dead || !vid.hasAttribute("src")) return;
    // A lost connection (2), or any load error once it has played, is not a format problem: don't convert for it.
    const code = vid.error?.code;
    if (code === 2 || (vid.dataset.ready && code !== 3)) reconnectSoon();
    else fallback();
  };
  vid.onloadedmetadata = () => {
    gotData();
    converting = false;
    if (guard() && resume?.at) vid.currentTime = resume.at;
  };
  vid.onloadeddata = () => { if (guard() && vid.videoWidth === 0) fallback(); };
  vid.oncanplay = () => {
    if (!guard() || vid.videoWidth === 0) return;
    const r = resume;
    resume = null; failed = false;
    if (!vid.dataset.ready || r) {
      vid.dataset.ready = "1";
      if (r && !r.play) vid.pause();
      else if (vid.paused) vid.play().catch(() => {});
    }
    paint();
  };
  vid.ontimeupdate = () => {
    if (resume || vid.readyState < 2) return;       // a reload jumps to 0 for a moment
    if (vid.currentTime > pos && !vid.seeking) tries = 0;
    pos = vid.currentTime;
  };
  vid.onseeking = () => { if (!resume && vid.readyState) pos = vid.currentTime; gotData(); };
  vid.onprogress = gotData;
  for (const e of ["waiting", "playing", "pause", "play", "seeked", "suspend", "ended", "stalled"]) vid.addEventListener(e, paint);

  let mounted = false;
  const tick = setInterval(() => {
    if (!vid.isConnected) {
      if (mounted) { clearInterval(tick); clearTimeout(retryTimer); }
      return;
    }
    mounted = true;
    if (vid.paused || vid.ended || vid.currentTime !== clock) { clock = vid.currentTime; movedAt = performance.now(); }
    const to = bufferedTo();
    if (to !== ahead) { ahead = to; gotData(); }
    paint();
    // Slow is fine as long as data comes in. Silence is not: the connection is gone and the browser didn't notice.
    if (!failed && !dead && !converting && !preparing && !retryTimer && waiting() && performance.now() - dataAt > (tries ? VB_RETRY_MS : vid.readyState ? VB_STUCK_MS : VB_STUCK_OPEN_MS)) reconnect();
  }, 250);
  if (phone) queueMicrotask(prepare);   // after the caller has put it on the page
  else vid.src = `/original/${mediaId}`;
  return vid;
}

function closeLB(quiet) {
  menuClose?.();                        // an Options sheet or face menu belongs to the photo
  stopSlideshow();
  setLBZoom(false);
  lbMoreOpen(false);
  if (lbMore && LB.info) toggleInfo();  // desktop: every photo opens clean, Info only when asked for
  const i = LB.i;
  const close = () => {
    setHero(lbMedia.querySelector("img"), false);
    LB.el.hidden = true;
    clearLBVideo();
    lbMedia.replaceChildren();          // stops any playing video
    LBS.box?.replaceChildren();
    const r = quiet ? null : S.rows[S.rowOf[i]], top = gridTop(), vh = scroller.clientHeight;
    if (r && (r.y < top || r.y + r.h > top + vh)) {
      scroller.scrollTop = space.offsetTop + r.y - (vh - r.h) / 2;
      render();                         // make sure the tile exists to shrink back into
    }
    LB.i = -1;
    if (!quiet) setHero(tileImg(i), true);
  };
  if (quiet) return close();
  setHero(lbMedia.querySelector("img"), true);   // the photo shrinks back into its tile
  transition("lb", close).finished.then(() => setHero(tileImg(i), false));
}

// The photo gets the height the button bar leaves (the bar can wrap on a narrow window or with Info open).
// The filmstrip above the bar counts too (0 when hidden, as on the phone).
const lbBar = $(".bar", LB.el);
const lbChrome = new ResizeObserver(() => LB.el.style.setProperty("--lbbar",
  `${Math.ceil(lbBar.getBoundingClientRect().height + lbStrip.getBoundingClientRect().height)}px`));
lbChrome.observe(lbBar);
lbChrome.observe(lbStrip);

/* ---------- filmstrip (P3.8): thumbnails around the current photo, click one to go there; desktop only ---------- */
const STRIP_SIDE = 15;                  // photos each side of the current one
function paintStrip(i) {
  lbStrip.hidden = S.n < 2 || document.body.classList.contains("mobile");
  if (lbStrip.hidden) return lbStrip.replaceChildren();
  const { v, ok } = S.D, cells = [];
  for (let j = Math.max(0, i - STRIP_SIDE), end = Math.min(S.n, i + STRIP_SIDE + 1); j < end; j++) {
    const c = el("button", `lb-cell${j === i ? " on" : ""}${v[j] ? " vid" : ""}`);
    c.type = "button";
    c.tabIndex = -1;                    // the arrow keys already step; Tab stays on the bar's buttons
    c.dataset.strip = j;
    c.setAttribute("aria-label", `${v[j] ? "Video" : "Photo"} ${fmtN(j + 1)} of ${fmtN(S.n)}`);
    if (j === i) c.setAttribute("aria-current", "true");
    if (ok[j] === 1) {
      const im = new Image();
      im.alt = ""; im.decoding = "async"; im.src = thumbURL(j);
      c.append(im);
    }
    cells.push(c);
  }
  lbStrip.replaceChildren(...cells);
  const cur = lbStrip.querySelector(".on");
  if (cur) lbStrip.scrollLeft = cur.offsetLeft + cur.offsetWidth / 2 - lbStrip.clientWidth / 2;
}

/* ---------- neighbours (desktop): the previous and next photo, blurred, always beside the current one ----------
   [previous] [photo] [next]. Stepping slides the row by one: the sharp photo blurs into its place at the side while
   the neighbour comes into focus. A side photo has the same box as the main one, scaled down, so it lands exactly.
   Clicking one goes there (lbMedia's click handler). The phone fills its screen and has its own swipe (mobile.js). */
const LBS = { box: null, prev: null, next: null, x: { prev: 0, next: 0 }, anims: [] };
const LBS_SCALE = 0.8, LBS_GAP = 28, LBS_MS = 420;
if (document.body.classList.contains("desk")) {
  LBS.box = el("div", "lb-sides");
  LBS.box.setAttribute("aria-hidden", "true");             // the arrows are the accessible way
  LB.el.prepend(LBS.box);
  const ro = new ResizeObserver(() => lbSidesPlace());
  const watch = () => { ro.disconnect(); ro.observe(lbMedia); const m = lbMain(); if (m) ro.observe(m); };
  new MutationObserver(watch).observe(lbMedia, { childList: true });
}
const lbMain = () => lbMedia.querySelector("img, video");
const lbIsPreview = (img, i) => img?.tagName === "IMG" && img.complete && img.naturalWidth > 0 && img.src === new URL(prevURL(i), location).href;

// Before show(i): what can be reused (the loaded neighbour becomes the photo, the photo becomes the neighbour).
function lbSidesTake(i) {
  if (!LBS.box) return null;
  const from = LB.i, dir = from < 0 || LB.el.hidden ? 0 : Math.sign(i - from), near = Math.abs(i - from) === 1;
  for (const a of LBS.anims) a.cancel();
  LBS.anims = [];
  const side = (near && dir ? (dir > 0 ? LBS.next : LBS.prev) : null)?.querySelector("img");
  const main = lbMain();
  return { dir, near, x: { ...LBS.x }, old: near && from >= 0 && lbIsPreview(main, from) ? main : null,
           ready: !S.D.v[i] && S.D.ok[i] === 1 && lbIsPreview(side, i) ? side : null };
}

function lbSide(j, reuse) {
  if (j < 0 || j >= S.n || S.D.ok[j] !== 1) return null;
  const d = el("div", "lb-side");
  let img = reuse;
  if (img) { img.removeAttribute("style"); img.className = ""; }
  else { img = new Image(); img.decoding = "async"; img.src = prevURL(j); }
  img.alt = "";
  if (!img.complete) img.addEventListener("load", lbSidesPlace, { once: true });
  d.append(img);
  d.dataset.side = j;
  return d;
}

function lbSidesPaint(i, step) {
  if (!LBS.box) return;
  const old = step?.old, dir = step?.dir || 0;
  LBS.prev = lbSide(i - 1, dir > 0 ? old : null);
  LBS.next = lbSide(i + 1, dir < 0 ? old : null);
  LBS.box.replaceChildren(...[LBS.prev, LBS.next].filter(Boolean));
  lbSidesPlace();
  if (!dir || reduceMotion.matches || document.hidden) return;
  const opt = { duration: LBS_MS, easing: "cubic-bezier(0.32, 0.72, 0.24, 1)" };
  const run = (node, frames) => { if (node) LBS.anims.push(node.animate(frames, opt)); };
  const main = lbMain(), soft = { opacity: 0.45, filter: "blur(14px)" }, sharp = { opacity: 1, filter: "blur(0px)" };
  const out = dir > 0 ? "prev" : "next", inn = dir > 0 ? "next" : "prev";
  const far = dir * 180, at = x => `translateX(${x}px) scale(${LBS_SCALE})`;
  if (step.near) {
    run(main, [{ transform: at(step.x[inn] || dir * lbMedia.clientWidth / 2), ...soft }, { transform: "none", ...sharp }]);
    run(LBS[out], [{ transform: "none", ...sharp }, { transform: at(LBS.x[out]), ...soft }]);
  } else {                                                  // a jump from the filmstrip: a shorter slide from that side
    run(main, [{ transform: at(far), ...soft, opacity: 0 }, { transform: "none", ...sharp }]);
    run(LBS[out], [{ transform: at(LBS.x[out] + far), ...soft, opacity: 0 }, { transform: at(LBS.x[out]), ...soft }]);
  }
  run(LBS[inn], [{ transform: at(LBS.x[inn] + far), ...soft, opacity: 0 }, { transform: at(LBS.x[inn]), ...soft }]);
}

// Each side photo's near edge sits LBS_GAP from the photo's edge, whatever their shapes.
function lbSidesPlace() {
  if (!LBS.box || LB.i < 0) return;
  const m = lbMain(), turned = /^(90|270)deg$/.test(m?.style.rotate || "");
  const half = (m ? (turned ? m.offsetHeight : m.offsetWidth) : 0) / 2;
  for (const [k, dir] of [["prev", -1], ["next", 1]]) {
    const d = LBS[k];
    if (!d) { LBS.x[k] = 0; continue; }
    LBS.x[k] = dir * (half + LBS_GAP + d.offsetWidth * LBS_SCALE / 2);
    d.style.transform = `translateX(${LBS.x[k]}px) scale(${LBS_SCALE})`;
  }
}
// The side photo under a point: lbMedia lies over them, so its click handler asks.
function lbSideAt(x, y) {
  for (const d of [LBS.prev, LBS.next]) {
    const b = d?.getBoundingClientRect();
    if (b && x >= b.left && x <= b.right && y >= b.top && y <= b.bottom) return +d.dataset.side;
  }
  return -1;
}

/* Two-finger sideways swipe on a trackpad: one photo per swipe. The swipe's momentum keeps sending events, so the
   next step waits for a pause or for a clearly new push. */
if (LBS.box) {
  const W = { sum: 0, at: 0, last: 0, locked: false, stepAt: 0 };
  LB.el.addEventListener("wheel", e => {
    if (e.ctrlKey || e.target.closest(".lb-strip, .info, .lb-more") || Math.abs(e.deltaX) <= Math.abs(e.deltaY)) return;
    e.preventDefault();                                     // not the browser's Back
    if (LB.zoom) return;
    const now = e.timeStamp, d = Math.abs(e.deltaX);
    if (now - W.at > 120 || (W.locked && now - W.stepAt > 350 && d > W.last * 1.6 + 6)) { W.sum = 0; W.locked = false; }
    W.at = now; W.last = d;
    if (W.locked) return;
    W.sum += e.deltaX;
    if (Math.abs(W.sum) < 50) return;
    W.locked = true; W.stepAt = now;
    show(LB.i + Math.sign(W.sum));
  }, { passive: false });
}

// Video keys (P3.8): skip within the playing video; clamp to its length when it is known.
function seekLBVideo(vid, d) {
  const end = Number.isFinite(vid.duration) ? vid.duration : Infinity;
  vid.currentTime = Math.max(0, Math.min(end, vid.currentTime + d));
}

function paintRating(fav, rating) {
  const fb = $("[data-act=fav]", LB.el);
  if (fb) {
    fb.classList.toggle("on", !!fav);
    fb.setAttribute("aria-pressed", fav ? "true" : "false");
    fb.title = fav ? "Remove from Favourites (f)" : "Favourite (f)";
  }
  for (const b of LB.el.querySelectorAll("[data-star]")) {
    b.classList.toggle("on", +b.dataset.star <= (rating || 0));
  }
}

function show(i, ready, placeholder = false) {
  if (i < 0 || i >= S.n) return;
  if (LB.i !== i) { menuClose?.(); lbMoreOpen(false); }
  const step = lbSidesTake(i);          // desktop: the neighbours beside the photo, and the slide between them
  if (!ready && step?.ready) ready = step.ready;
  LB.i = i;
  LB.pairId = null;
  LB.livePlaying = false;
  setLBZoom(false);
  const { id, v, ok, t, l, f, r } = S.D;
  const liveBtn = $("[data-act=live]", LB.el);
  if (liveBtn) { liveBtn.hidden = !l?.[i]; liveBtn.classList.remove("on"); }
  const zoomBtn = $("[data-act=zoom]", LB.el);
  if (zoomBtn) zoomBtn.hidden = !!v[i] || ok[i] !== 1;
  for (const rotBtn of LB.el.querySelectorAll("[data-act=rotate]")) rotBtn.hidden = !!v[i];   // Rotate Left and Right
  LB.faces = [];
  paintRating(!!f?.[i], r?.[i] || 0);
  if (typeof albCoverPaint === "function") albCoverPaint(i);       // P3.2 (albums.js)
  $(".nav.prev", LB.el).disabled = i === 0;
  $(".nav.next", LB.el).disabled = i === S.n - 1;
  $(".name", LB.el).textContent = "";
  $(".meta", LB.el).textContent = `${t[i] ? WHEN.format(new Date(t[i] * 1000)) + " · " : ""}${fmtN(i + 1)} of ${fmtN(S.n)}`;
  $("[data-act=original]", LB.el).href = `/original/${id[i]}`;
  // Download: the original as it is (videos too), or a JPEG copy any phone opens (photos only).
  const dlBtn = $("[data-act=download]", LB.el), jpgBtn = $("[data-act=sharejpg]", LB.el);
  if (dlBtn) dlBtn.href = `/original/${id[i]}?dl=1`;
  if (jpgBtn) { jpgBtn.href = `/share/${id[i]}.jpg`; jpgBtn.hidden = !!v[i]; }

  clearLBVideo();
  if (v[i]) {
    const vid = makeLBVideo(id[i], {
      poster: ok[i] === 1 ? prevURL(i) : null,
      guard: () => LB.i === i && vid.isConnected,
    });
    lbMedia.replaceChildren(vid);
  } else if (ready && !placeholder) {
    lbMedia.replaceChildren(ready);     // the full preview, already decoded (mobile swipe ghost)
  } else if (ok[i] === 1) {
    const img = new Image();
    img.alt = "";
    img.src = prevURL(i);
    if (img.complete && img.naturalWidth) lbMedia.replaceChildren(img);   // warm cache: no placeholder step
    else {
      // Instant feedback: the small thumbnail (usually cached by the grid), then the preview once decoded.
      let ph = ready;
      if (!ph) { ph = new Image(); ph.alt = ""; ph.src = thumbURL(i); }
      ph.classList.add("lb-ph");
      lbMedia.replaceChildren(ph);
      img.decode().catch(() => {}).then(() => { if (LB.i === i && ph.isConnected) lbMedia.replaceChildren(img); });
    }
  } else if (ok[i] === 0) {
    // No preview yet (still rendering): show the original file. Browsers can't show every format
    // (HEIC outside Safari, RAW), so fall back to the note if it doesn't decode.
    const img = new Image();
    img.alt = "";
    img.src = `/original/${id[i]}`;
    // Previews have the app's own rotation baked in; the original doesn't, so turn it the same way
    // (the browser already applies the file's EXIF orientation, as the renderer does).
    const ro = (S.D.ro?.[i] || 0) % 360;
    if (ro) img.style.rotate = `${ro}deg`;
    img.decode().then(() => {
      if (LB.i !== i) return;
      lbMedia.replaceChildren(img);
      if (ro === 90 || ro === 270) fitSideways(img);
    },
      () => { if (LB.i === i) lbMedia.replaceChildren(el("p", "lb-note", "Preview not generated yet, and this format can't show in the browser. Use “Original” to open it.")); });
  } else {
    lbMedia.replaceChildren(el("p", "lb-note", "This file couldn't be read."));
  }

  lbSidesPaint(i, step);
  paintStrip(i);
  prefetchAround(i);
  loadInfo(i);
}

let prefetchTimer = 0;
const PREFETCHED = [];
function prefetchAround(i) {
  // Warm the cache both ways, once stepping pauses briefly (rapid arrowing doesn't queue dozens of downloads).
  clearTimeout(prefetchTimer);
  prefetchTimer = setTimeout(() => {
    if (LB.i !== i || LB.el.hidden) return;
    const { v, ok } = S.D;
    for (const d of [1, -1, 2, -2]) {
      const j = i + d;
      if (j < 0 || j >= S.n || v[j] || ok[j] !== 1) continue;
      const im = new Image(); im.decoding = "async"; im.src = prevURL(j);
      PREFETCHED.push(im);                  // keep a reference so the decoded image stays in memory
    }
    PREFETCHED.splice(0, Math.max(0, PREFETCHED.length - 8));
  }, 120);
}

/* A sideways original: it may fill the viewer's box with width and height swapped (`rotate` doesn't change layout). */
function fitSideways(img) {
  img.style.maxWidth = img.style.maxHeight = "";          // measure against the stylesheet's limits again
  const cs = getComputedStyle(lbMedia);
  const w = lbMedia.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  const h = Math.min(lbMedia.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom),
                     parseFloat(getComputedStyle(img).maxHeight) || Infinity);
  img.style.maxWidth = `${Math.max(0, h)}px`;
  img.style.maxHeight = `${Math.max(0, w)}px`;
}

new ResizeObserver(() => {
  const img = lbMedia.querySelector("img");
  if (img && /^(90|270)deg$/.test(img.style.rotate)) fitSideways(img);
}).observe(lbMedia);

let infoCtl = null, infoTimer = 0;
async function loadInfo(i) {
  // Rapid stepping: cancel the previous request, and with Info closed wait for the photo to settle first.
  infoCtl?.abort();
  clearTimeout(infoTimer);
  const ctl = infoCtl = new AbortController();
  if (!LB.info) await new Promise(r => { infoTimer = setTimeout(r, 180); });
  if (ctl.signal.aborted || LB.i !== i) return;
  let it;
  try { it = await (await fetch(`/api/item/${S.D.id[i]}`, { signal: ctl.signal })).json(); }
  catch { return; }                                  // aborted, or the server went away
  if (LB.i !== i || ctl.signal.aborted) return;
  LB.faces = it.faces || [];
  LB.pairId = it.live_pair_id || null;
  const liveBtn = $("[data-act=live]", LB.el);
  if (liveBtn) liveBtn.hidden = !LB.pairId;
  paintRating(!!it.favourite, it.rating || 0);
  $(".name", LB.el).textContent = it.name;
  const rows = [
    ["Date", it.taken_ms ? WHEN.format(new Date(it.taken_ms)) : "Unknown"],
    ["Rating", it.rating ? `${it.rating} of 5 stars` : ""],
    ["Favourite", it.favourite ? "Yes" : ""],
    ["People", LB.faces.length ? "" : it.people.join(", ")],      // with faces: the "Who is this?" chips below
    ["Text in photo", it.text || ""],                              // read by OCR, one line per row
    ["File", it.rel_path],
    ["Proposed folder", it.proposal ? `organised/${it.proposal.path}${it.proposal.status === "approved" ? " (approved)" : ""}` : ""],
    ["Why there", it.proposal?.reason || ""],
    ["Also stored at", it.copies.join("\n")],
    ["Size", [it.width && `${it.width} × ${it.height}`, it.size && `${(it.size / 1048576).toFixed(1)} MB`,
              it.duration_s && dur(Math.round(it.duration_s)), it.format?.toUpperCase()].filter(Boolean).join(" · ")],
    ["Camera", [it.camera_make, it.camera_model].filter(Boolean).join(" ")],
    ["Location", it.lat != null ? `${it.lat.toFixed(5)}, ${it.lon.toFixed(5)}` : ""],
    ["Problem", it.error || ""],
  ].filter(r => r[1]);
  const dl = el("dl");
  for (const [k, val] of rows) {
    const d = el("div");
    d.append(el("dt", null, k));
    const dd = el("dd", null, val);
    if (k === "Location") {
      const a = el("a", null, val);
      a.href = `https://www.openstreetmap.org/?mlat=${it.lat}&mlon=${it.lon}#map=15/${it.lat}/${it.lon}`;
      a.target = "_blank"; a.rel = "noopener";
      dd.replaceChildren(a);
    }
    if (k === "Text in photo") {
      dd.classList.add("ocr-text");
      if (navigator.clipboard) {                                    // not on a plain-http phone: select the text instead
        const b = el("button", "ocr-copy", "Copy");
        b.onclick = async () => {
          try { await navigator.clipboard.writeText(val); toast("Text copied"); } catch { toast("Couldn't copy"); }
        };
        d.append(dd, b);
        dl.append(d);
        continue;
      }
    }
    d.append(dd);
    dl.append(d);
  }
  lbInfo.replaceChildren(...[lbMore && lbInfoHead(), lbFaceSection(i), dl].filter(Boolean));
  lbFaceBoxes();
}

/* ---------- "Who is this?": the faces found on this photo, in the Info panel. Mac and Admin phones name them,
   pick someone else, or hide a false face (Undo in the toast); a Guest phone only sees them. ---------- */
const canNameFaces = () => !document.body.classList.contains("guest");
const faceLabel = f => f.name && !f.auto ? f.name : "Who is this?";
function lbFaceSection(i) {
  if (!LB.faces.length) return null;
  const sec = el("section", "lb-faces"), row = el("div", "lb-face-row");
  sec.setAttribute("aria-label", "People in this photo");
  const unnamed = LB.faces.filter(f => !f.name || f.auto).length;
  sec.append(el("h4", null, unnamed ? `People · ${fmtN(unnamed)} to name` : "People"));
  for (const f of LB.faces) {
    const chip = el(canNameFaces() ? "button" : "div", `lb-face${f.name && !f.auto ? "" : " ask"}`);
    if (canNameFaces()) { chip.type = "button"; chip.setAttribute("aria-haspopup", "menu"); chip.title = f.name && !f.auto ? `${f.name}: change or hide` : "Name this face"; }
    const img = el("img"); img.alt = ""; img.loading = "lazy"; img.decoding = "async"; img.src = `/face/${f.id}.webp`;
    chip.dataset.face = f.id;
    chip.onmouseenter = chip.onfocus = () => lbFaceHot(f.id, true);
    chip.onmouseleave = chip.onblur = () => lbFaceHot(f.id, false);
    const txt = el("span", null, faceLabel(f));
    if (f.auto && f.name) txt.append(el("small", null, f.name));        // "Unnamed 3": the group it was put in
    chip.append(img, txt);
    if (canNameFaces()) chip.onclick = () => faceMenu(chip, f, i);
    row.append(chip);
  }
  sec.append(row);
  return sec;
}

let facePeople = { at: 0, list: [] };                // /api/people, briefly cached while naming a few faces
async function facePeopleList() {
  if (Date.now() - facePeople.at < 15000) return facePeople.list;
  try {
    const d = await (await fetch("/api/people")).json();
    facePeople = { at: Date.now(), list: (d.people || []).filter(p => !p.auto) };
  } catch { /* offline: offer New person only */ }
  return facePeople.list;
}

async function faceMenu(chip, f, i) {
  const people = await facePeopleList();
  if (LB.i !== i) return;
  const named = f.name && !f.auto;
  openMenu(chip, [
    ...people.filter(p => p.id !== f.person_id).map(p => ({
      label: p.name, img: p.cover ? `/face/${p.cover}.webp` : null, icon: "people",
      sub: p.photos ? `${fmtN(p.photos)} photo${p.photos === 1 ? "" : "s"}` : "", run: () => faceSave(f, i, { person: p.id }) })),
    people.length ? { sep: true } : null,
    { label: "New person…", icon: "plus", keep: true, run: () => askText({ title: "Who is this?", label: "Name", value: "", ok: "Name",
        run: name => faceSave(f, i, { name }, true) }) },
    { label: named ? `Not ${f.name} · hide this face` : "Not a face · hide it", icon: "eyeoff", danger: true, keep: true,
      run: () => faceSave(f, i, null) },
  ], { title: named ? f.name : f.auto ? `Who is this? (${f.name})` : "Who is this?", filter: "Type a name",
       onEnter: name => faceSave(f, i, { name }) });
}

/* Name (to {person} or {name}) or hide (null) one face, refresh the chips in place, Undo in the toast.
   rethrow: askText keeps its dialog open with the error. */
async function faceSave(f, i, to, rethrow = false) {
  const id = S.D.id[i];
  let res;
  try { res = await post(to ? "/api/people/name" : "/api/people/reject", to ? { faces: [f.id], ...to } : { faces: [f.id] }); }
  catch (e) { if (rethrow) throw e; return toast(`Couldn't ${to ? "name" : "hide"} the face: ${e.message}`); }
  facePeople.at = 0;
  const again = () => { if (LB.i >= 0 && S.D.id[LB.i] === id) loadInfo(LB.i); };
  again();
  toast(to ? `This is ${res.person.name}${res.created ? " (new person)" : ""}` : "Face hidden: it won't be suggested again", "Undo", async () => {
    try { await post("/api/people/restore", { undo: res.undo }); facePeople.at = 0; again(); }
    catch (e) { toast(`Couldn't undo: ${e.message}`); }
  });
}

/* "Who is this?" in the phone's Options: opens Info at the faces (or says there are none). On the desktop Info is enough. */
function showFaces() {
  if (LB.i < 0) return;
  if (!LB.faces?.length) return toast(S.D.v[LB.i] ? "Faces are found in photos only" : "No faces found in this photo");
  if (!LB.info) toggleInfo();
  const first = lbInfo.querySelector(".lb-face.ask") || lbInfo.querySelector(".lb-face");
  lbInfo.scrollTop = 0;
  first?.focus({ preventScroll: true });
}

/* The desktop bar's More panel (index.html .lb-more; the phone has Options instead). Its rows are the real buttons,
   so every script keeps finding them by data-act. One of Info and More is open at a time. */
const lbMore = document.getElementById("lb-more");
function lbMoreOpen(on) {
  if (!lbMore || lbMore.hidden === !on) return;
  if (on && LB.info) toggleInfo();
  lbMore.hidden = !on;
  $("[data-act=more]", LB.el).setAttribute("aria-expanded", String(on));
  if (!on) return;
  for (const sec of lbMore.querySelectorAll("section")) {       // a group with nothing to offer here goes away
    sec.hidden = false;
    sec.hidden = ![...sec.querySelectorAll(".lb-mi")].some(b => b.offsetParent);
  }
}
if (lbMore) {
  $("[data-act=more]", LB.el).addEventListener("click", () => lbMoreOpen(lbMore.hidden));
  lbMore.addEventListener("click", e => {
    const b = e.target.closest(".lb-mi");
    if (b && b.dataset.act !== "rotate") lbMoreOpen(false);      // rotate stays: often clicked twice
  });
  addEventListener("pointerdown", e => {
    if (lbMore.hidden || e.target.closest(".lb-more, [data-act=more]")) return;
    lbMoreOpen(false);
    if (!lbMedia.contains(e.target)) return;                    // a click beside the panel only closes it, never the photo
    const eat = c => c.stopPropagation();
    addEventListener("click", eat, { capture: true, once: true });
    addEventListener("pointerup", () => setTimeout(() => removeEventListener("click", eat, true)), { once: true });
  }, true);
}
function lbInfoHead() {
  const h = el("header", "lb-info-head"), x = el("button");
  x.type = "button";
  x.dataset.act = "info";
  x.title = "Close Info (Esc)";
  x.setAttribute("aria-label", "Close Info");
  x.innerHTML = icon("x");
  h.append(el("h2", null, "Info"), x);
  h.title = "Drag to move, double-click to put back";
  return h;
}
/* Desktop: hold Info by its title bar to move it off the photo. It stays there for the next photos (until the page
   reloads) and always inside the window, above the filmstrip. Double-click the bar: back to its corner. */
const INF = { x: 0, y: 0, drag: null };
function lbInfoPlace() {
  if (!lbMore || lbInfo.hidden) return;
  const left = lbInfo.offsetLeft, top = lbInfo.offsetTop, m = 8;       // offset*: where it sits without the move
  const bar = parseFloat(LB.el.style.getPropertyValue("--lbbar")) || 64;
  INF.x = Math.max(m - left, Math.min(innerWidth - m - left - lbInfo.offsetWidth, INF.x));
  INF.y = Math.max(m - top, Math.min(innerHeight - bar - m - top - lbInfo.offsetHeight, INF.y));
  lbInfo.style.translate = `${INF.x}px ${INF.y}px`;
}
if (lbMore) {
  const head = e => e.target.closest(".lb-info-head") && !e.target.closest("button");
  lbInfo.addEventListener("pointerdown", e => {
    if (e.button || !head(e)) return;
    e.preventDefault();                                     // no text selection
    INF.drag = { id: e.pointerId, x: e.clientX - INF.x, y: e.clientY - INF.y };
    lbInfo.setPointerCapture(e.pointerId);
    lbInfo.classList.add("moving");
  });
  lbInfo.addEventListener("pointermove", e => {
    if (INF.drag?.id !== e.pointerId) return;
    INF.x = e.clientX - INF.drag.x;
    INF.y = e.clientY - INF.drag.y;
    lbInfoPlace();
  });
  for (const t of ["pointerup", "pointercancel", "lostpointercapture"])
    lbInfo.addEventListener(t, () => { INF.drag = null; lbInfo.classList.remove("moving"); });
  lbInfo.addEventListener("dblclick", e => { if (head(e)) { INF.x = INF.y = 0; lbInfoPlace(); } });
  new ResizeObserver(() => { if (!INF.drag) lbInfoPlace(); }).observe(lbInfo);   // opened, or another photo's details
  addEventListener("resize", lbInfoPlace);
}

function toggleInfo() {
  LB.info = !LB.info;
  lbInfo.hidden = !LB.info;
  if (LB.info) lbMoreOpen(false);
  const b = $(".bar [data-act=info]", LB.el);
  if (lbMore) { b.classList.toggle("on", LB.info); b.setAttribute("aria-pressed", String(LB.info)); }
  lbFaceBoxes();
}

/* ---------- Face boxes over the photo while Info is open (P2.4), linked to the "Who is this?" chips both ways.
   Boxes are stored 0..1 of the upright preview, already turned with the app's rotation (faces.rotate_boxes),
   and the <img> is sized to the picture (object-fit: contain never letterboxes it), so a layer laid over the
   <img> box takes %-placed boxes; it copies the img's zoom/pan transform (Mac zoom, phone pinch) as it changes. */
const LBF = { layer: null, obs: null };
function lbFaceBoxes() {
  LBF.obs?.disconnect();
  LBF.layer?.remove();
  LBF.layer = LBF.obs = null;
  if (!LB.info || LB.i < 0 || S.D.v[LB.i] || !LB.faces?.length) return;
  const img = lbMedia.querySelector("img");
  if (!img) return;
  if (!img.complete || !img.naturalWidth) { img.addEventListener("load", lbFaceBoxes, { once: true }); return; }
  const layer = el("div", "lb-boxes");
  layer.setAttribute("aria-hidden", "true");                // the chips in Info are the accessible way in
  for (const f of LB.faces) {
    if (f.x == null) continue;
    const b = el("div", `lb-box${f.name && !f.auto ? "" : " ask"}`);
    b.dataset.face = f.id;
    Object.assign(b.style, { left: `${f.x * 100}%`, top: `${f.y * 100}%`, width: `${f.w * 100}%`, height: `${f.h * 100}%` });
    b.append(el("span", null, faceLabel(f)));
    b.onmouseenter = () => lbFaceHot(f.id, true);
    b.onmouseleave = () => lbFaceHot(f.id, false);
    b.onclick = e => {
      e.stopPropagation();                                  // not the img's click-to-zoom
      const chip = lbInfo.querySelector(`.lb-face[data-face="${f.id}"]`);
      chip?.scrollIntoView({ block: "nearest" });
      if (chip?.tagName === "BUTTON") chip.click(); else chip?.focus();
    };
    layer.append(b);
  }
  const place = () => {
    Object.assign(layer.style, { left: `${img.offsetLeft}px`, top: `${img.offsetTop}px`,
                                 width: `${img.offsetWidth}px`, height: `${img.offsetHeight}px`, transform: img.style.transform });
  };
  place();
  lbMedia.append(layer);
  LBF.layer = layer;
  LBF.obs = new MutationObserver(place);
  LBF.obs.observe(img, { attributes: true, attributeFilter: ["style", "src", "class"] });
}
function lbFaceHot(id, on) {
  for (const n of LB.el.querySelectorAll(`[data-face="${id}"]`)) n.classList.toggle("hot", on);
}
addEventListener("resize", () => { if (LBF.layer) lbFaceBoxes(); });
// The viewer swaps placeholder → full preview, or the next photo, by replacing .media's children: redraw then.
new MutationObserver(() => { if (LB.info && LB.faces?.length && !LBF.layer?.isConnected) lbFaceBoxes(); })
  .observe(lbMedia, { childList: true });

async function revealFolder(folder) {
  try { await post("/api/reveal", { folder }); }
  catch (e) { toast(`Couldn't show in ${PLATFORM.file_manager}: ${e.message}`); }
}

async function revealCurrent() {
  if (LB.i < 0) return;
  const id = S.D.id[LB.i];
  try {
    const r = await fetch("/api/reveal", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      if (typeof toast === "function") toast(`Couldn't show in ${PLATFORM.file_manager}: ${j.error || `HTTP ${r.status}`}`);
    }
  } catch (e) {
    if (typeof toast === "function") toast(`Couldn't show in ${PLATFORM.file_manager}: ${e.message}`);
  }
}

function toggleLive() {
  if (LB.i < 0 || !LB.pairId) return;
  const liveBtn = $("[data-act=live]", LB.el);
  if (LB.livePlaying) return show(LB.i);
  const i = LB.i;
  LB.livePlaying = true;
  if (liveBtn) liveBtn.classList.add("on");
  clearLBVideo();
  const vid = makeLBVideo(LB.pairId, {
    poster: S.D.ok[i] === 1 ? prevURL(i) : null,
    live: true,
    guard: () => LB.i === i && LB.livePlaying && vid.isConnected,
  });
  vid.onended = () => { if (LB.i === i && LB.livePlaying) show(i); };
  lbMedia.replaceChildren(vid);
}

async function setRate(patch) {
  if (LB.i < 0 || S.view === "memories") return;
  const i = LB.i, id = S.D.id[i];
  try {
    const r = await fetch("/api/rate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({ id }, patch)),
    });
    const j = await r.json();
    if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
    if (S.D.f) S.D.f[i] = j.favourite;
    if (S.D.r) S.D.r[i] = j.rating;
    const tile = space.querySelector(`.tile[data-i="${i}"]`);
    if (tile) tile.classList.toggle("fav", !!j.favourite);
    if (LB.i === i) { paintRating(j.favourite, j.rating); loadInfo(i); }
  } catch (e) {
    if (typeof toast === "function") toast(`Couldn't save rating: ${e.message}`);
  }
}

async function rotateCurrent(delta = 90) {      // 90 = Rotate Right (clockwise), -90 = Rotate Left
  if (LB.i < 0 || S.D.v[LB.i]) return;
  if (S.view === "memories") return;
  const i = LB.i, id = S.D.id[i], h = S.D.h[i];
  try {
    const r = await fetch("/api/rotate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, delta }),
    });
    const j = await r.json();
    if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
    if (S.D.ro) S.D.ro[i] = j.rotation;
    if (S.D.ok) S.D.ok[i] = 1;
    imgBust.set(h, Date.now());
    const tile = space.querySelector(`.tile[data-i="${i}"]`);
    if (tile) setTile(tile, i);
    if (LB.i === i) show(i);
  } catch (e) {
    if (typeof toast === "function") toast(`Couldn't rotate: ${e.message}`);
  }
}

LB.el.addEventListener("click", e => {
  const cell = e.target.closest("[data-strip]");
  if (cell) return show(+cell.dataset.strip);
  const star = e.target.closest("[data-star]")?.dataset.star;
  if (star) {
    const cur = S.D.r?.[LB.i] || 0;
    return setRate({ rating: +star === cur ? 0 : +star });
  }
  const actEl = e.target.closest("[data-act]"), act = actEl?.dataset.act;
  if (act === "prev") show(LB.i - 1);
  else if (act === "next") show(LB.i + 1);
  else if (act === "close") closeLB(false);
  else if (act === "info") toggleInfo();
  else if (act === "zoom") setLBZoom(!LB.zoom);
  else if (act === "rotate") rotateCurrent(+actEl.dataset.delta || 90);
  else if (act === "faces") showFaces();
  else if (act === "slide") toggleSlideshow();
  else if (act === "live") toggleLive();
  else if (act === "fav") setRate({ favourite: S.D.f?.[LB.i] ? 0 : 1 });
  else if (act === "reveal") revealCurrent();
  else if (act === "albumcover" && typeof albSetCover === "function") albSetCover(LB.i);
  else if (e.target === lbMedia && !LB.zoom) {
    const j = lbSideAt(e.clientX, e.clientY);
    if (j >= 0) show(j); else closeLB(false);              // a blurred neighbour, or the dark backdrop
  }
});

let panDrag = null;
lbMedia.addEventListener("dblclick", e => {
  if (e.target.tagName === "IMG") setLBZoom(!LB.zoom);
});
lbMedia.addEventListener("pointerdown", e => {
  if (!LB.zoom || e.target.tagName !== "IMG") return;
  panDrag = { id: e.pointerId, x: e.clientX - LB.panX, y: e.clientY - LB.panY };
  e.target.classList.add("panning");
  e.target.setPointerCapture(e.pointerId);
  e.preventDefault();
});
lbMedia.addEventListener("pointermove", e => {
  if (!panDrag || e.pointerId !== panDrag.id) return;
  LB.panX = e.clientX - panDrag.x;
  LB.panY = e.clientY - panDrag.y;
  applyLBTransform();
});
lbMedia.addEventListener("pointerup", e => {
  if (!panDrag || e.pointerId !== panDrag.id) return;
  lbMedia.querySelector("img")?.classList.remove("panning");
  panDrag = null;
});

/* ---------- search: local CLIP, shown once an index exists ---------- */
const searchForm = $("#searchform"), searchBox = $("#search"), searchModel = $("#smodel");

/* Date range: a filter that opens under the search box. It narrows whatever view is shown, search results too. */
const sDates = $("#sdates"), sPanel = $("#spanel");
const DATEF = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
function syncDates() {
  if ("all" in sDates.dataset) return barSync();          // desktop: one Filters button and chips (topbar.js)
  const f = d => d ? DATEF.format(new Date(d + "T00:00:00")) : "…";
  const on = Boolean(fFrom.value || fTo.value);
  sDates.innerHTML = icon("calendar");
  sDates.append(el("span", null, on ? `${f(fFrom.value)} – ${f(fTo.value)}` : "Dates"));
  sDates.classList.toggle("on", on);
}
function closeDates() { sPanel.hidden = true; sDates.setAttribute("aria-expanded", "false"); }
sDates.addEventListener("click", () => {
  sPanel.hidden = !sPanel.hidden;
  sDates.setAttribute("aria-expanded", String(!sPanel.hidden));
  if (!sPanel.hidden) (sPanel.querySelector(".sp-seg [aria-pressed=true]") || fFrom).focus({ preventScroll: true });
});
$("#sdclear")?.addEventListener("click", () => {
  fFrom.value = fTo.value = "";
  S.view === "search" ? (syncDates(), load()) : applyFilters();
  closeDates(); sDates.focus();
});
document.addEventListener("click", e => { if (!sPanel.hidden && !e.target.closest("#searchform")) closeDates(); });
sPanel.addEventListener("keydown", e => {
  if (e.key === "Escape") { closeDates(); sDates.focus(); e.preventDefault(); e.stopPropagation(); }
  else if (e.key === "Enter") { e.preventDefault(); closeDates(); }      // Enter in a date box: done, not a search
});
let searchFrom = null;                    // the view to go back to (Esc) when leaving search
searchForm.addEventListener("submit", e => {
  e.preventDefault();
  const q = searchBox.value.trim();
  if (!q) return;
  if (S.view !== "search") searchFrom = location.hash || "#";
  location.hash = "#search/" + encodeURIComponent(q);
});
searchModel.addEventListener("change", () => {
  localStorage.clipModel = searchModel.value;
  load();
});
// Search without a CLIP index: names, file:/camera:/type: filters and words written in photos still work.
const SEARCH_NO_CLIP = "Searching by what is in a photo isn't set up on this computer, so only names, file names and text in photos are searched.";
function syncSearch(r, D) {
  if (document.activeElement !== searchBox) searchBox.value = r.q;
  const models = D.models || [];
  // While two models are indexed, a switch lets you compare them on the same query.
  searchModel.hidden = models.length < 2;
  if (models.length > 1) {
    searchModel.replaceChildren(...models.map(m => Object.assign(document.createElement("option"), { value: m, textContent: m })));
    searchModel.value = D.model || models[0];
  }
}

document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (!LB.el.hidden) {
    if (e.target.closest?.(LB_TYPING)) return;   // typing in a dialog over the viewer (Move to…, album name) is just typing
    const vid = lbMedia.querySelector("video");
    if (e.key === " ") {                // Space plays or pauses a video, and never scrolls the grid behind or presses a button
      e.preventDefault();
      if (vid) vid.paused ? vid.play().catch(() => {}) : vid.pause();
      return;
    }
    if (vid && e.key === "m") { vid.muted = !vid.muted; e.preventDefault(); return; }   // ⇧M still moves (organize.js)
    if (vid && S.D.v[LB.i] && !e.shiftKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
      seekLBVideo(vid, e.key === "ArrowLeft" ? -5 : 5);                                   // ⇧← ⇧→ step instead
      e.preventDefault();
      return;
    }
    if (e.key === "ArrowLeft") { show(LB.i - 1); e.preventDefault(); }
    else if (e.key === "ArrowRight") { show(LB.i + 1); e.preventDefault(); }
    else if (e.key === "Escape") {          // one layer at a time: More, then Info, then the photo
      if (lbMore && !lbMore.hidden) { lbMoreOpen(false); $("[data-act=more]", LB.el).focus({ preventScroll: true }); }
      else if (lbMore && LB.info) toggleInfo();
      else closeLB(false);
    }
    else if (e.key === "i") toggleInfo();
    else if (e.key.toLowerCase() === "z") setLBZoom(!LB.zoom);
    else if (e.key === "r" && !S.D.v[LB.i]) rotateCurrent(90);                       // r: Rotate Right
    else if ((e.key === "R" || e.key === "l") && !S.D.v[LB.i]) rotateCurrent(-90);  // ⇧R or l: Rotate Left
    else if (e.key.toLowerCase() === "s") toggleSlideshow();
    else if (e.key.toLowerCase() === "f") setRate({ favourite: S.D.f?.[LB.i] ? 0 : 1 });
    else if (e.key >= "0" && e.key <= "5") setRate({ rating: +e.key });
    return;
  }
  if (e.target === searchBox && e.key === "Escape") { searchBox.blur(); if (S.view === "search") goUp(); return; }
  if (e.target.closest?.("input, textarea")) return;
  if (e.key === "/" && !searchBox.hidden) { searchBox.focus(); searchBox.select(); e.preventDefault(); return; }
  if (e.key === "Escape" || e.key === "Backspace") { if (goUp()) e.preventDefault(); }
  else if (e.key === "+" || e.key === "=") setZoom(S.zoom + 1);
  else if (e.key === "-") setZoom(S.zoom - 1);
});

// Space activates a focused button on keyup: in the viewer it belongs to the video (above), never to the bar.
const LB_TYPING = "input, textarea, select, [contenteditable]";
document.addEventListener("keyup", e => {
  if (e.key === " " && !LB.el.hidden && !e.target.closest?.(`${LB_TYPING}, .mx-menu`)) e.preventDefault();
});

/* ---------- the computer Photos runs on (GET /api/state "platform"): wording, shortcuts, reveal buttons ----------
   Guessed from the browser until the server says; the server's answer wins (a phone browses another computer). */
const PLATFORM = {
  os: /Mac/i.test(navigator.platform) ? "darwin" : /Win/i.test(navigator.platform) ? "win32" : "linux",
  file_manager: /Mac/i.test(navigator.platform) ? "Finder" : /Win/i.test(navigator.platform) ? "File Explorer" : "Files",
  can_reveal: true,
};
const trashKeyLabel = () => PLATFORM.os === "darwin" ? "⌘⌫" : "Delete";
/* A command for the terminal on the computer Photos runs on: run.bat on Windows, ./run.command elsewhere. */
// People with no faces yet. Every rescan looks for faces by itself once the face models are installed.
const PEOPLE_WAIT = "Photos finds faces in the background after each scan. Check back soon.";
const PEOPLE_NO_MODELS = "Finding faces needs the face models, which aren't installed on this computer.";
function applyPlatform(p) {
  if (p && typeof p === "object") Object.assign(PLATFORM, p);
  const fm = PLATFORM.file_manager || "Finder";
  document.body.classList.toggle("no-reveal", PLATFORM.can_reveal === false);
  document.querySelectorAll("[data-act=reveal]").forEach(b => {
    b.title = b.classList.contains("crumb-act") ? `Open this folder in ${fm}` : `Show in ${fm}`;
    if (b.hasAttribute("aria-label")) b.setAttribute("aria-label", `Show in ${fm}`);
    if (b.classList.contains("crumb-act")) b.textContent = `Show in ${fm}`;
    if (b.classList.contains("lb-mi")) $("span", b).textContent = `Show in ${fm}`;
  });
  document.querySelectorAll("[data-act=delete]").forEach(b => { b.title = `Move to Trash (${trashKeyLabel()})`; });
  const mod = PLATFORM.os === "darwin" ? "⌘" : "Ctrl+";
  document.querySelectorAll("[data-act=all]").forEach(b => { b.title = `Select all (${mod}A)`; });
  document.querySelectorAll("[data-act=dupetrash]").forEach(b => {
    b.title = `Move the selected files to the Trash; you can restore them there (${trashKeyLabel()})`;
  });
  document.querySelectorAll(".qs-launcher").forEach(c => { c.textContent = PLATFORM.os === "win32" ? "run.bat" : "run.command"; });
  const ex = document.getElementById("ex-folder");
  if (ex) ex.placeholder = PLATFORM.os === "win32" ? "~\\Desktop\\photolib-export" : "~/Desktop/photolib-export";
}
applyPlatform();

/* ---------- scan progress ---------- */
let lastReady = null, lastMedia = null, wasRescanning = false, statusTimer = null;
async function pollStatus() {
  clearTimeout(statusTimer);
  try {
    const s = await (await fetch("/api/state")).json();
    if (s.storage) return;                     // no drive: the tab stream's "storage" event takes this tab over
    if (s.platform) applyPlatform(s.platform);
    const sw = document.getElementById("switchlib");
    if (sw) sw.hidden = s.session !== "local";
    searchBox.hidden = !s.media;                // names, file:, photo text work without a CLIP index
    const pill = $("#status");
    const rs = s.rescan || {};
    const rbtn = $("#rescan");
    if (rbtn) {
      rbtn.disabled = !!rs.running;
      (rbtn.querySelector(".lbl") || rbtn).textContent = rs.running ? "Rescanning…" : "Rescan";
      // Progress ring (desktop sidebar): the current phase's share done, or a turning arc when there is no total yet.
      const frac = !rs.running ? null : rs.phase_total ? (rs.phase_done || 0) / rs.phase_total
        : rs.phase === "derive" && s.media ? s.ready / s.media : null;
      rbtn.classList.toggle("rs-busy", !!rs.running);
      rbtn.classList.toggle("rs-indet", !!rs.running && frac === null);
      const arc = rbtn.querySelector(".rs-ring .a");
      if (arc) arc.style.strokeDashoffset = String(100 - 100 * Math.max(0, Math.min(1, frac ?? 0.25)));
    }
    if (rs.running) {
      pill.hidden = false;
      const label = { derive: "Previews", place_index: "Place names", search_index: "Search index", face_index: "Face index", face_quality: "Face quality", ocr_index: "Text in photos" }[rs.phase];
      pill.textContent = label && rs.phase_total ? `Rescan · ${label} ${fmtN(rs.phase_done || 0)} / ${fmtN(rs.phase_total)}`
        : rs.phase === "derive" && s.ready < s.media ? `Rescan · Previews ${fmtN(s.ready)} / ${fmtN(s.media)}`
        : label ? `Rescan · ${label}…` : rs.phase === "index" ? "Rescan · Indexing…" : "Rescanning…";
    } else {
      pill.hidden = s.ready >= s.media;
      pill.textContent = `Previews ${fmtN(s.ready)} / ${fmtN(s.media)}`;
    }
    if (typeof vltDue === "function") vltDue(s.backup_due);   // P3.5 (vaults.js: desktop only): a dot on Vaults & Mirrors when a backup is overdue
    const bad = $("#unreadable");                 // P1.3: files that could not be read (not on Guest phones)
    if (bad) {
      bad.hidden = !s.errors || s.role === "guest";
      bad.textContent = `${fmtN(s.errors || 0)} can't be read`;
    }
    if (rbtn) rbtn.title = pill.hidden ? "Rescan library for new or changed files" : pill.textContent;   // the sidebar collapses to an icon: keep the progress in the tooltip
    const changed = (lastReady !== null && s.ready !== lastReady)
      || (lastMedia !== null && s.media !== lastMedia)
      || (wasRescanning && !rs.running && (rs.added || rs.done || rs.missing));
    if (changed) refreshSoon(!rs.running);
    if (wasRescanning && !rs.running) {
      if (rs.error) toast("Rescan error: " + rs.error);
      else if (rs.added || rs.done) toast(`Rescan done: ${fmtN(rs.added)} updated`);
    }
    lastReady = s.ready;
    lastMedia = s.media;
    wasRescanning = !!rs.running;
    if (rs.running || s.ready < s.media) statusTimer = setTimeout(pollStatus, rs.running ? 1500 : 5000);
    else if (!pill.hidden) statusTimer = setTimeout(pollStatus, 20000);
  } catch { /* server stopped */ }
}

/* While background work runs, pull fresh flags at most every 6s, and never while the user is mid-gesture,
   has the lightbox open, or is selecting: a deferred refresh runs once things are quiet again. */
let refreshAt = 0, refreshTimer = 0, lastInput = 0;
for (const ev of ["pointerdown", "keydown", "wheel"]) addEventListener(ev, () => { lastInput = Date.now(); }, { passive: true, capture: true });
function refreshSoon(now = false) {
  clearTimeout(refreshTimer);
  const wait = Math.max(now ? 0 : refreshAt + 6000 - Date.now(), lastInput + 1200 - Date.now(), 0);
  refreshTimer = setTimeout(async () => {
    if (!LB.el.hidden || SEL.size > 0 || Date.now() - lastInput < 1200) {
      refreshTimer = setTimeout(() => refreshSoon(true), 1500);
      return;
    }
    refreshAt = Date.now();
    try { await refreshReady(); } catch { /* next poll retries */ }
  }, wait);
}

async function refreshReady() {
  // While a scan runs: pull fresh ready flags and repaint on-screen tiles in place (no reload, no scroll jump).
  if (!S.D || !LB.el.hidden) return;
  const key = curKey, r = route();
  const D = await fetchData(r);
  if (key !== curKey || !S.D) return;                                   // navigated meanwhile
  const same = D.id.length === S.D.id.length && D.id.every((x, k) => x === S.D.id[k]);
  if (same && !hasFilter()) {
    S.rawD = D;
    S.D.ok = D.ok;
    S.D.d = D.d;
    S.D.l = D.l;
    S.D.f = D.f;
    S.D.r = D.r;
    S.D.ro = D.ro;
    S.D.batches = D.batches;
    for (const t of space.querySelectorAll(".tile")) setTile(t, +t.dataset.i);
  } else {
    // Order changed (newly scanned files got their real dates): rebuild, keeping the top item in place.
    S.rawD = D;
    const FD = filterData(D);
    S.D = FD;
    S.n = FD.id.length;
    // New files arrived (a scan, "Added today"): the count in the bar has to follow, as load() would set it.
    $("#count").textContent = hasFilter() && !$("#filters").hidden
      ? `${fmtN(S.n)} of ${fmtN(D.id.length)} items` : countLabel(r, FD);
    buildSections();
    relayout();
  }
  if (r.view === "folders") {                                           // new covers for blank cards
    FOLDERS = await (await fetch("/api/folders")).json();
    if (key === curKey) for (const a of document.querySelectorAll("#fold .fcard")) {
      const f = FOLDERS[a.dataset.path], cv = a.querySelector(".cv");
      const cover = f && !cv.querySelector("img") && pickCover(a.dataset.path, f.covers, f.cover);
      if (cover) {
        const img = el("img"); img.alt = ""; img.decoding = "async"; img.src = `/thumb/${cover}.webp`;
        cv.prepend(img);
      }
    }
  }
}

// load() and pollStatus() start from index.html, once organize.js and organised.js are in.
