"use strict";
/* "Clean up" (it was called Organised; the hashes and names in the code still are): similar photos to compare one set
   after another, occasions to confirm, and leftovers (spare copies, undated files, empty folders) while there are any.
   With automatic organising off it is also where the proposed organised/ tree is approved: those tabs show only while
   something is proposed. Nothing proposed is on disk yet, so those folders are drawn dimmed, with a badge.
   The modes, all on the shared #fold + windowed grid from photos.js:
     #cleanup                     no page of its own: goes on to what waits (orgNormalise)
     #organised[/path]            folder tree: cards for what's inside, files of an event/category/trip below
     #organised-check             "Needs a look": only files whose reason carries a check flag, by folder
     #organised-day/YYYY-MM-DD    one day's events, for checking the grouping (1.3) by eye
     #organised-dupes             "Already in your folders": dump copies kept elsewhere, to send to the Trash (1.7)
     #organised-empty             "Empty folders": dump folders that moves emptied, to remove (1.9)
     #organised-undated           "Undated": files with no date, a proposed one to accept, or set by hand (1.8)
     #organised-similar[/path]    "Similar shots": sets of near-identical photos inside one event, keep the best (1.7)
     #organised-similar-all[/gid] the same over the whole library; one set opens the compare strip (P2.2)
   Uses globals from photos.js: S, FOLDERS, ROOT_DIR, $, el, fmtN, span, folderHref. */

const ORG_ROOT = "ORG";               // pseudo folder prefix: lets the folder fan-in/out motion work here too
let ORG = null;

const orgHref = path => "#organised" + (path ? "/" + path.split("/").map(encodeURIComponent).join("/") : "");
const dayHref = day => `#organised-day/${day}`;
const natural = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
const HM = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });
const DAYF = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
const dayDate = d => new Date(`${d}T12:00:00`);

/* ---------- data: proposals -> a tree of nodes (years and category roots are virtual) ---------- */
async function loadOrg(force) {
  if (ORG && (!force || performance.now() - ORG.at < 3000)) return;   // a redirect right after loading reuses it
  const T = await (await fetch("/api/organised")).json();
  const nodes = new Map(), byId = new Map();
  const node = path => {
    let n = nodes.get(path);
    if (!n) {
      n = { path, name: path ? path.split("/").pop() : "Organised", prop: null, kids: [], n: 0, check: 0, t0: null, t1: null, cover: null, covers: [], cand: [] };
      nodes.set(path, n);
      if (path) node(path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "").kids.push(n);
    }
    return n;
  };
  node("");
  for (const p of T.p) {
    byId.set(p.id, p);
    const n = node(p.path);
    n.prop = p;
    const pool = (p.covers || (p.cover ? [p.cover] : [])).map((h, k) => [p.cs?.[k] ?? 0, h, p.id]);
    // Counts, dates and cover pools roll up to every ancestor.
    for (let a = n; a; a = a.path ? nodes.get(a.path.includes("/") ? a.path.slice(0, a.path.lastIndexOf("/")) : "") : null) {
      a.n += p.n; a.check += p.check;
      if (p.t0 != null) { a.t0 = a.t0 == null ? p.t0 : Math.min(a.t0, p.t0); a.t1 = a.t1 == null ? p.t1 : Math.max(a.t1, p.t1); }
      a.cand.push(...pool);
    }
  }
  // A folder's pool: the best of its events' pools, at most two from any one event (a year shows several days).
  for (const n of nodes.values()) {
    const per = new Map(), seen = new Set();
    for (const [, h, pid] of n.cand.sort((a, b) => b[0] - a[0])) {
      if (n.covers.length >= 6) break;
      if (seen.has(h) || (per.get(pid) || 0) >= (n.prop && !n.kids.length ? 6 : 2)) continue;
      seen.add(h); per.set(pid, (per.get(pid) || 0) + 1); n.covers.push(h);
    }
    n.cover = n.covers[0] || null;
    n.cand = null;
  }
  for (const n of nodes.values()) n.kids.sort((a, b) => natural(a.name, b.name));
  const days = [...new Set(T.p.filter(p => p.kind === "event").map(p => p.key.split(":")[1]))].sort();
  const kinds = {};
  for (const p of T.p) if (!p.container) kinds[p.kind] = (kinds[p.kind] || 0) + 1;
  ORG = { nodes, byId, days, kinds, n: T.n, check: T.check, approved: T.approved || 0, dupes: T.dupes || { n: 0, bytes: 0, held: 0 }, sim: T.similar || {}, empty: T.empty || 0,
          simAll: T.similar_all || 0, occ: T.occasions || 0, undated: nodes.get("Undated")?.n || 0, at: performance.now() };
  orgBadge(T);
}

/* The sidebar's number: the quick jobs only (the similar sets are a long list, not something due). */
function orgBadge(T) {
  const a = document.querySelector('#views a[data-view="organised"]');
  if (!a) return;
  const undated = T.p.filter(p => p.path === "Undated" || p.path.startsWith("Undated/")).reduce((n, p) => n + p.n, 0);
  const n = (T.occasions || 0) + (T.dupes?.n || 0) + (T.empty || 0) + undated;
  a.querySelector(".sb-n")?.remove();
  if (n) a.append(el("span", "sb-n", fmtN(n)));
}

/* Fix up a route that names no specific day, or a day without events. True if it redirected. */
async function orgNormalise(r) {
  if (r.mode === "start") {                                // Clean up: folders to approve, else similar sets, else occasions
    let hash = "#organised";
    if (!ORG.n) {
      const gid = await cmpNext(null).catch(() => null);
      hash = gid ? cmpHref(gid) : ORG.occ && !ORG.simAll ? "#organised-occasions" : "#organised-similar-all";
    }
    if (route().mode !== "start") return true;              // clicked elsewhere meanwhile: that load is on its way
    history.replaceState(null, "", hash);
    load();
    return true;
  }
  if (r.mode !== "day" || !ORG.days.length) return false;
  if (r.day && ORG.days.includes(r.day)) return false;
  history.replaceState(null, "", dayHref(nearestDay(r.day)));
  load();
  return true;
}
function nearestDay(day) {
  const D = ORG.days;
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return D[D.length - 1];
  const k = D.findIndex(d => d >= day);
  return k < 0 ? D[D.length - 1] : D[k];
}

function orgDataURL(r) {
  if (r.mode === "check") return "/api/organised/items?check=1";
  if (r.mode === "dupes") return "/api/organised/dupes";
  if (r.mode === "occasions") return "/api/organised/occasions";
  if (r.mode === "undated") return "/api/organised/undated";
  if (r.mode === "similar" && r.all) return `/api/similar${r.gid ? "?gid=" + r.gid : ""}`;
  if (r.mode === "similar") return `/api/organised/similar${r.spath ? "?under=" + encodeURIComponent(r.spath) : ""}`;
  if (r.mode === "day") return `/api/organised/items?day=${r.day}`;
  const n = ORG.nodes.get(r.opath);
  // Years and category roots show cards only; a trip shows its events' files below the cards.
  return n?.prop ? `/api/organised/items?under=${encodeURIComponent(r.opath)}` : null;
}

function orgCountLabel(r, D) {
  if (r.mode === "check") return `${fmtN(D.id.length)} to look at`;
  if (r.mode === "empty") return `${fmtN(ORG.empty)} empty folder${ORG.empty === 1 ? "" : "s"}`;
  if (r.mode === "undated") return `${fmtN(D.id.length)} file${D.id.length === 1 ? "" : "s"}`;
  if (r.mode === "similar") return D.sets.length ? `${fmtN(D.sets.length)} set${D.sets.length === 1 ? "" : "s"} · ${fmtN(D.id.length)} photos` : "No similar shots";
  if (r.mode === "dupes") return D.id.length ? `${fmtN(D.id.length)} spare copies · ${fmtBytes(D.bytes)}` : "No spare copies";
  if (r.mode === "occasions") return D.secs.length ? `${fmtN(D.secs.length)} folder${D.secs.length === 1 ? "" : "s"}` : "Nothing suggested yet";
  const n = r.mode === "day" ? D.id.length : ORG.nodes.get(r.opath)?.n ?? 0;
  return `${fmtN(n)} item${n === 1 ? "" : "s"}`;
}

/* ---------- how a place was found ---------- */
function howShort(p) {
  if (p.kind === "trip") return `${p.info.days} days`;
  if (p.kind === "category") return p.info.unsure ? `${fmtN(p.info.unsure)} unsure` : "";
  const h = p.info.how || {};
  if (p.info.assumed) return "assumed";
  if (h.gps) return "GPS";
  if (h.borrowed || h["same day"]) return "borrowed";
  return p.place ? "place tag" : "no place";
}
const HOW_WORDS = { gps: "own GPS", borrowed: "borrowed (same time, other photo)", "same day": "borrowed (same day)", none: "no position" };
const howLong = h => Object.entries(h || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${HOW_WORDS[k] || k} ${fmtN(v)}`).join(" · ");
const hintLine = h => `You also have ${fmtN(h.n)} photo${h.n > 1 ? "s" : ""} of this time in ${h.folder}`;
const timeRange = p => p.t0 == null ? "" : p.t0 === p.t1 ? HM.format(new Date(p.t0 * 1000))
  : `${HM.format(new Date(p.t0 * 1000))} – ${HM.format(new Date(p.t1 * 1000))}`;

/* ---------- drawing the top part (#fold) ---------- */
function drawOrg(r, D) {
  const crumbs = $("#fold .crumbs"), bar = $("#fold .orgbar"), info = $("#fold .pinfo"), cards = $("#fold .cards");
  fold.querySelector(".here")?.remove();
  // Breadcrumb
  crumbs.replaceChildren();
  const trail = [["Clean up", "#cleanup"]];
  if (r.mode === "tree") trail.push([ORG.n ? "To approve" : "Recent filing", ""]);
  if (r.mode === "tree" && r.opath) r.opath.split("/").forEach((s, k, a) => trail.push([s, a.slice(0, k + 1).join("/")]));
  if (r.mode === "check") trail.push(["Needs a look", null]);
  if (r.mode === "dupes") trail.push(["Spare copies", null]);
  if (r.mode === "occasions") trail.push(["Occasions", null]);
  if (r.mode === "undated") trail.push(["Undated", null]);
  if (r.mode === "empty") trail.push(["Empty folders", null]);
  if (r.mode === "similar" && r.all) {
    trail.push(["Similar photos", "#organised-similar-all"]);
    if (r.gid) trail.push(["Compare", null]);
  } else if (r.mode === "similar") {                       // the last crumb is never a link
    trail.push(["Similar shots", "#organised-similar"]);
    if (r.spath) trail.push([r.spath, null]);
  }
  if (r.mode === "day") trail.push([DAYF.format(dayDate(r.day)), null]);
  trail.forEach(([label, p], k) => {
    if (k) crumbs.append(el("i", null, "›"));
    if (k === trail.length - 1) crumbs.append(el("span", null, label));
    else if (typeof p === "string" && p.startsWith("#")) { const a = el("a", null, label); a.href = p; crumbs.append(a); }
    else { const a = el("a", null, label); a.href = orgHref(p); a.dataset.path = ORG_ROOT + (p ? "/" + p : ""); crumbs.append(a); }
  });

  // Mode switch + the "nothing on disk yet" note
  bar.hidden = false;
  const chips = el("div", "mx-chips");
  const cur = r.all ? "similarAll" : r.mode;
  // [mode, label, count, href, show]: a tab with nothing in it stays away (unless it is the page on screen).
  for (const [mode, label, n, href, show] of [["tree", "To approve", ORG.n, orgHref(""), ORG.n],
                                         ["check", "Needs a look", ORG.check, "#organised-check", ORG.check],
                                         ["day", "By day", null, "#organised-day", ORG.days.length],
                                         ["similar", "Similar shots", simCount(""), "#organised-similar", simCount("")],
                                         ["similarAll", "Similar photos", ORG.simAll, r.gid ? "#organised-similar-all" : "#cleanup", true],
                                         ["occasions", "Occasions", ORG.occ, "#organised-occasions", true],
                                         ["dupes", "Spare copies", ORG.dupes.n, "#organised-dupes", ORG.dupes.n],
                                         ["undated", "Undated", ORG.undated, "#organised-undated", ORG.undated],
                                         ["empty", "Empty folders", ORG.empty, "#organised-empty", ORG.empty]]) {
    if (!show && (cur !== mode || (mode === "tree" && !ORG.n))) continue;
    const b = el("button", null, label);
    b.setAttribute("aria-pressed", cur === mode);
    if (n) b.append(el("em", null, fmtN(n)));
    b.onclick = () => { if (cur !== mode || r.gid) location.hash = href; };
    chips.append(b);
  }
  const nApproved = ORG.approved, note = el("span", "org-note");
  if (nApproved) {                                          // approved folders live in Folders › organised now
    const a = el("a", null, "Folders › organised");
    a.href = folderHref(`${ROOT_DIR}/organised`);
    if (ORG.n) note.append(`Only what's still proposed · ${fmtN(nApproved)} approved folder${nApproved > 1 ? "s are" : " is"} in `, a);
    else {                                                  // all filed: only the way to the folders, and to undo
      const u = el("a", null, "Recent filing");
      u.href = "#organised";
      u.title = "What was filed into folders lately, with Undo";
      note.classList.add("plain");
      note.append(a, ...(r.mode === "tree" ? [] : [u]));
    }
  } else if (ORG.n) note.append("Proposed · nothing has moved yet");
  bar.replaceChildren(chips, el("span", "spacer"), ...(note.childNodes.length ? [note] : []));
  if (r.mode === "day") drawDayNav(r, D, info);
  else if (r.mode === "check") {
    info.hidden = false;
    info.replaceChildren(el("p", "pi-lead", "Files the rules weren't sure about: WhatsApp images, pictures without camera data, " +
      "and photos that look like paper. Each section is the folder it's proposed for."));
    drawGuessChips(D, info);
  } else if (r.mode === "dupes") drawDupesInfo(D, info);
  else if (r.mode === "occasions") drawOccasionsInfo(D, info);
  else if (r.mode === "similar") drawSimilarInfo(r, D, info);
  else if (r.mode === "undated") drawUndatedInfo(D, info);
  else if (r.mode === "empty") drawEmptyInfo(info);
  else drawNodeInfo(ORG.nodes.get(r.opath), info);
  if (r.mode !== "check") ORG.cl = null;

  // Cards: what's inside this folder
  const n = r.mode === "tree" ? ORG.nodes.get(r.opath) : null;
  cards.replaceChildren(...(n ? n.kids.map(card) : []));
  if (n?.kids.length && D.id.length) fold.append(el("p", "here", `All files in this ${n.prop?.kind === "trip" ? "trip" : "folder"} · ${fmtN(D.id.length)}`));
  if (r.mode === "tree" && !n) info.hidden = false, info.replaceChildren(el("p", "pi-lead", "This folder is no longer proposed. A new grouping run may have renamed it."));
}

function card(n) {
  const a = el("a", "fcard org"), cv = el("div", "cv"), p = n.prop;
  a.href = orgHref(n.path);
  a.dataset.path = `${ORG_ROOT}/${n.path}`;
  if (p) a.classList.add("prop", p.status);
  const cover = pickCover(`org:${n.path}`, n.covers, n.cover);
  if (cover) { const img = el("img"); img.loading = "lazy"; img.decoding = "async"; img.alt = ""; img.src = `/thumb/${cover}.webp`; cv.append(img); }
  if (n.kids.length) cv.append(el("span", "sub", `${n.kids.length} folder${n.kids.length > 1 ? "s" : ""}`));
  if (p) cv.append(el("span", "badge", p.container ? "Approved trip" : "Proposed"));
  if (n.check) { const f = el("span", "flag"); f.innerHTML = icon("flag"); f.append(fmtN(n.check)); f.title = `${fmtN(n.check)} file${n.check > 1 ? "s" : ""} need a look`; cv.append(f); }
  const meta = [`${fmtN(n.n)} item${n.n === 1 ? "" : "s"}`];
  if (p?.kind === "event") meta.push(howShort(p));
  else if (p) { const h = howShort(p); if (h) meta.push(h); }
  else { const s = n.t0 && span(n); if (s) meta.push(s); }
  a.append(cv, el("b", null, n.name), el("small", null, meta.join(" · ")));
  const o = p?.occasion;
  if (o && o.state === "suggested") a.append(el("small", "occ-chip", o.level === "sure" ? o.name : `${o.name}?`));
  const hint = p?.info?.hints?.[0];
  if (hint) { const h = el("small", "hint"); h.innerHTML = icon("arrow-up-right"); h.append(hint.folder); h.title = hintLine(hint); a.append(h); }
  return a;
}

/* ---------- "Needs a look": CLIP's guess per file ---------- */
const GUESS = [["meme", "Memes"], ["document", "Documents"], ["screenshot", "Screenshots"], ["photo", "Photos"]];
function orgFilter(raw) {
  // Only "Needs a look" filters, and only by CLIP's guess; the date/type filters stay off in Organised.
  if (!ORG?.cl || !raw.cl || route().mode !== "check") return raw;
  const keys = Object.keys(raw).filter(k => Array.isArray(raw[k]) && raw[k].length === raw.id.length);
  const out = Object.assign({}, raw);
  for (const k of keys) out[k] = [];
  for (let i = 0; i < raw.id.length; i++) {
    if (raw.cl[i] !== ORG.cl) continue;
    for (const k of keys) out[k].push(raw[k][i]);
  }
  return out;
}
function drawGuessChips(D, box) {
  box.querySelector(".guess")?.remove();
  if (!D.cl) return;                                       // no CLIP index yet
  const count = {};
  for (const c of D.cl) if (c) count[c] = (count[c] || 0) + 1;
  const chips = el("div", "mx-chips guess");
  chips.title = "What the local CLIP model thinks each file is. A guess, to sort them faster.";
  for (const [key, label] of [[null, "All"], ...GUESS]) {
    const n = key ? count[key] || 0 : D.id.length;
    const b = el("button", null, label);
    b.append(el("em", null, fmtN(n)));
    b.setAttribute("aria-pressed", (ORG.cl ?? null) === key);
    b.disabled = key !== null && !n;
    b.onclick = () => { ORG.cl = key; drawGuessChips(D, box); applyFilters(); };
    chips.append(b);
  }
  box.append(chips);
}

/* Name ideas for an event or trip: a few words CLIP thinks fit its photos. Fetched after drawing. */
async function addTagIdeas(path, dl) {
  try {
    const { tags } = await (await fetch(`/api/organised/tags?under=${encodeURIComponent(path)}`)).json();
    if (!tags?.length || route().opath !== path) return;
    const d = el("div");
    d.append(el("dt", null, "Ideas"), el("dd", "tags", tags.join(" · ")));
    d.title = "Words the local CLIP model thinks fit these photos: ideas for a name";
    dl.append(d);
  } catch { /* no index or server stopped: no ideas */ }
}

/* Details for the folder being looked at: place, how it was found, hints from hand-made folders. */
function drawNodeInfo(n, box) {
  if (!n) return;
  box.hidden = false;
  const dl = el("dl"), row = (k, v) => { if (!v) return; const d = el("div"); d.append(el("dt", null, k)); d.append(v instanceof Node ? v : el("dd", null, v)); dl.append(d); };
  const dd = (...kids) => { const d = el("dd"); d.append(...kids); return d; };
  const link = (text, href, ext) => { const a = el("a", null, text); a.href = href; if (ext) a.target = "_blank", a.rel = "noopener"; return a; };
  const p = n.prop;
  if (!p) {                                                   // the root, a year, or a category root
    if (!n.path && !ORG.n) {                                  // nothing proposed: this page is the filing log
      box.replaceChildren(el("p", "pi-lead", "Nothing is waiting for your approval. What was filed into folders lately is " +
        "listed here: Undo puts those files back where they came from."));
      addRecentApprovals(box);
      return;
    }
    if (!n.path) {
      const k = ORG.kinds;
      box.replaceChildren(el("p", "pi-lead", `Folders the app proposes for organised/. Nothing here has moved yet: ` +
        `approving creates the folder and moves the originals in. Approved folders leave this view; find and ` +
        `rearrange them in Folders › organised.`));
      row("Proposed", [`${fmtN(k.event || 0)} events`, `${fmtN(k.trip || 0)} trips`, `${fmtN(k.category || 0)} category folders`].join(" · "));
      row("Files", `${fmtN(ORG.n)} · ${fmtN(ORG.check)} need a look`);
      box.append(dl);
      addRecentApprovals(box);
    } else {
      row("Files", `${fmtN(n.n)}${n.check ? ` · ${fmtN(n.check)} need a look` : ""}`);
      row("Dates", n.t0 ? span(n) : "");
      box.replaceChildren(dl);
      box.append(rootApproveButtons(n));
    }
    return;
  }
  const when = p.t0 == null ? "" : p.kind === "event" ? `${DAYF.format(new Date(p.t0 * 1000))}, ${timeRange(p)}` : span(p);
  if (p.kind === "event") {
    const day = p.key.split(":")[1], I = p.info;
    row("When", dd(el("span", null, when + "  "), link("See the whole day", dayHref(day))));
    row("Place", p.place ? `${p.place}${I.home ? " (home base)" : ""}${I.state ? ` · ${[I.state, I.country].filter(Boolean).join(", ")}` : ""}`
                         : "Not known: only the date is. Rename by hand in a later step.");
    row("Found by", I.assumed ? `assumed home, ${I.assumed} (no photo had a position that day)` : howLong(I.how));
    if (I.pos) row("Map", dd(link(`${I.pos[0].toFixed(4)}, ${I.pos[1].toFixed(4)}`,
      `https://www.openstreetmap.org/?mlat=${I.pos[0]}&mlon=${I.pos[1]}#map=13/${I.pos[0]}/${I.pos[1]}`, true)));
    if (I.hints?.length) row("Hints", dd(...I.hints.map(h => {
      const d = el("div", null, `You also have ${fmtN(h.n)} photo${h.n > 1 ? "s" : ""} of this time in `);
      d.append(link(h.folder, folderHref(`${ROOT_DIR}/${h.folder}`)));
      return d;
    })));
  } else if (p.kind === "trip") {
    row("When", `${when} · ${p.info.days} days`);
    row("Places", Object.entries(p.info.places || {}).map(([k, v]) => `${k} ${fmtN(v)}`).join(" · "));
    row("Regions", Object.entries(p.info.regions || {}).map(([k, v]) => `${k} ${fmtN(v)}`).join(" · "));
  } else {
    row("When", when);
    row("Why here", Object.entries(p.info.why || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k} ${fmtN(v)}`).join(" · "));
  }
  row("Files", `${fmtN(n.n)}${n.check ? ` · ${fmtN(n.check)} need a look` : ""}`);
  const sim = simCount(p.path);
  if (sim) row("Similar", dd(link(`${fmtN(sim)} set${sim > 1 ? "s" : ""} of similar shots: keep the best?`, `#organised-similar/${p.path.split("/").map(encodeURIComponent).join("/")}`)));
  row("Folder", `organised/${p.path}`);
  box.replaceChildren(dl);
  if (p.kind !== "category") addTagIdeas(p.path, dl);
  if (p.status === "proposed" && p.occasion) box.append(occasionBox(p));
  if (p.status === "proposed") box.append(editButtons(p));
  else {                                                    // an approved trip that later runs added open days to
    const d = el("div", "actions"), a = el("a", "mx-btn small", "Open the trip folder");
    a.href = folderHref(`${ROOT_DIR}/organised/${p.path}`);
    d.append(a);
    box.append(d);
  }
}

function drawDayNav(r, D, box) {
  box.hidden = false;
  const k = ORG.days.indexOf(r.day), prev = ORG.days[k - 1], next = ORG.days[k + 1];
  const btn = (label, day, title) => {
    const b = el("button", "mx-btn small", label);
    b.insertAdjacentHTML(label === "Earlier" ? "afterbegin" : "beforeend", icon(label === "Earlier" ? "chevron-left" : "chevron-right"));
    b.title = title; b.disabled = !day;
    b.onclick = () => { location.hash = dayHref(day); };
    return b;
  };
  const pick = el("input", "day-pick");
  Object.assign(pick, { type: "date", value: r.day, min: ORG.days[0], max: ORG.days[ORG.days.length - 1] });
  pick.onchange = () => { if (pick.value) location.hash = dayHref(nearestDay(pick.value)); };
  const evs = [...new Set(D.p)].length;
  const nav = el("div", "day-nav");
  nav.append(btn("Earlier", prev, "Previous day with photos (←)"), pick, btn("Later", next, "Next day with photos (→)"),
             el("span", "pi-lead", `${evs} event${evs === 1 ? "" : "s"} · ${fmtN(D.id.length)} file${D.id.length === 1 ? "" : "s"} · day ${fmtN(k + 1)} of ${fmtN(ORG.days.length)}`));
  box.replaceChildren(nav);
}

/* ---------- grid sections: one per proposal ---------- */
function buildOrgSections() {
  const { p: P, t } = S.D, secs = [], r = route();
  const leaf = r.mode === "tree" ? ORG.nodes.get(r.opath)?.prop : null;
  for (let i = 0; i < S.n; i++) {
    const last = secs[secs.length - 1];
    if (last && last.key === P[i]) { last.end = i + 1; continue; }
    if (r.mode === "undated") {                               // one section per file: its name, date and why
      const st = S.D.s[i], when = t[i] != null ? DAYF.format(new Date(t[i] * 1000)) : null;
      secs.push({ key: P[i], start: i, end: i + 1, year: null,
                  label: `${S.D.name[i]} · ${st === 2 ? `dated ${when}` : when ? `proposed ${when}` : "no date found"}`,
                  info: S.D.why[i].includes(S.D.from[i]) ? S.D.why[i] : `${S.D.why[i]} · in ${S.D.from[i]}` });
      continue;
    }
    if (r.mode === "similar" && r.all) {                      // whole library: a set's label opens its compare strip
      const x = S.D.sets[P[i]], when = t[i] != null ? DAYF.format(new Date(t[i] * 1000)) : "";
      secs.push({ key: P[i], start: i, end: i + 1, year: null, label: x.path.slice(ROOT_DIR.length + 1) || ROOT_DIR,
                  info: r.gid ? when : [when, `${x.n} alike · compare`].filter(Boolean).join(" · "),
                  href: r.gid ? folderHref(x.path) : `#organised-similar-all/${x.gid}` });
      continue;
    }
    if (r.mode === "similar") {                               // P[i] is a set index here, not a proposal id
      const x = S.D.sets[P[i]], prev = S.D.sets[P[i] - 1];
      secs.push({ key: P[i], start: i, end: i + 1, year: null, label: prev?.path === x.path ? "Another set in this event" : x.path,
                  info: t[i] != null ? HM.format(new Date(t[i] * 1000)) : "", href: orgHref(x.path) });
      continue;
    }
    if (r.mode === "occasions") {                             // P[i] is a section index here, not a proposal id
      const x = S.D.secs[P[i]];
      secs.push({ key: P[i], start: i, end: i + 1, year: null,
                  label: x.state === "suggested" ? `${x.name}${x.level === "sure" ? "" : "?"}` : `${x.name} ✓`,
                  info: `organised/${x.path}`, href: folderHref(`${ROOT_DIR}/organised/${x.path}`) });
      continue;
    }
    if (r.mode === "dupes") {                                 // P[i] is a section index here, not a proposal id
      const x = S.D.secs[P[i]];
      secs.push({ key: P[i], start: i, end: i + 1, year: null, label: `${x.from} → also in ${x.kept}`,
                  info: fmtBytes(x.bytes), href: folderHref(`${ROOT_DIR}/${x.kept}`) });
      continue;
    }
    const p = ORG.byId.get(P[i]) || { path: "?", info: {}, kind: "event" };
    const s = { key: P[i], start: i, end: i + 1, year: (p.t0 ? new Date(p.t0 * 1000) : t[i] ? new Date(t[i] * 1000) : null)?.getFullYear() ?? null };
    if (r.mode === "day") {
      s.label = `${timeRange(p)} · ${p.place || "Place not known"}`;
      s.info = [`organised/${p.path}`, howShort(p), p.info.hints?.[0] && `↗ ${p.info.hints[0].folder}`].filter(Boolean).join(" · ");
      s.href = orgHref(p.path);
    } else if (r.mode === "check") {
      s.label = p.path;
      s.href = orgHref(p.path);
    } else if (leaf && leaf.id === p.id) {
      s.label = p.kind === "event" ? `${DAYF.format(new Date(p.t0 * 1000))} · ${timeRange(p)}` : p.path.split("/").pop();
    } else {                                                  // an event inside the trip being looked at
      s.label = p.path.split("/").pop();
      s.info = [timeRange(p), howShort(p)].filter(Boolean).join(" · ");
      s.href = orgHref(p.path);
    }
    secs.push(s);
  }
  S.secs = secs;
}

/* ---------- keys: Esc goes up; ← → step through days ---------- */
function orgUp() {
  const r = route();
  if (r.mode === "similar" && r.all && r.gid) { location.hash = "#organised-similar-all"; return true; }   // back to the list
  if (r.mode === "similar" && r.spath) { location.hash = orgHref(r.spath); return true; }   // back to that event
  if (r.mode === "tree" ? !r.opath : !(ORG?.n && ["check", "day", "similar"].includes(r.mode) && !r.all)) return false;   // a top page
  if (r.mode !== "tree") { location.hash = "#organised"; return true; }
  location.hash = orgHref(r.opath.includes("/") ? r.opath.slice(0, r.opath.lastIndexOf("/")) : "");
  return true;
}

document.addEventListener("keydown", e => {
  if (S.view !== "organised" || !LB.el.hidden || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.target.closest?.("input, textarea")) return;
  const r = route();
  if (r.mode !== "day" || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
  const k = ORG.days.indexOf(r.day), d = ORG.days[k + (e.key === "ArrowLeft" ? -1 : 1)];
  if (d) { e.preventDefault(); location.hash = dayHref(d); }
});

/* ---------- editing: proposals only, nothing on disk moves ---------- */
const orgPost = body => post("/api/organised/edit", body);
const lastPart = p => p.split("/").pop();

async function orgAfterEdit(newPath) {
  SEL.clear(); selChanged();
  if (!LB.el.hidden) closeLB(true);
  ORG = null;
  await loadOrg(true);
  const r = route();
  let target = r.mode === "tree" ? (newPath ?? r.opath) : null;
  // The folder being looked at may be gone (merged, emptied): go to the nearest one that still exists.
  while (target && !ORG.nodes.has(target)) target = target.includes("/") ? target.slice(0, target.lastIndexOf("/")) : "";
  let hash = target != null ? orgHref(target) : location.hash;
  if (r.gid && CMP.leaving === r.gid) {                  // Compare: that set is sorted, on to the next one
    CMP.done.set(r.gid, "trashed");
    const next = await cmpNext(r.gid).catch(() => null);
    hash = next ? cmpHref(next) : "#organised-similar-all";
  }
  await goHash(hash);                                   // resolves once the view is redrawn (no hashchange race)
}

async function orgPutBack(ids) {
  try {
    const r = await orgPost({ op: "put_back", ids });
    await orgAfterEdit();
    toast(r.next_run ? `Put back ${fmtN(r.back)} · ${fmtN(r.next_run)} return with the next grouping` : `Put back ${fmtN(r.back)}`);
  } catch (e) { toast(`Couldn't put back: ${e.message}`); }
}

async function orgMove(ids, toId) {
  const t = ORG.byId.get(toId);
  if (!ids.length || !t) return;
  try { await orgPost({ op: "move", ids, to: toId }); }
  catch (e) { return toast(`Couldn't move: ${e.message}`); }
  try { await orgAfterEdit(); } finally { trashUnhide(); }
  toast(`Moved ${fmtN(ids.length)} to ${lastPart(t.path)}`, "Undo", () => orgPutBack(ids));
}

async function orgLeaveOut(ids) {
  if (!ids.length) return;
  try { await orgPost({ op: "leave_out", ids }); }
  catch (e) { return toast(`Couldn't leave out: ${e.message}`); }
  await orgAfterEdit();
  toast(`Left out ${fmtN(ids.length)}: ${ids.length > 1 ? "they stay" : "it stays"} where ${ids.length > 1 ? "they are" : "it is"}`,
        "Undo", () => orgPutBack(ids));
}

async function orgSplit(pid, at) {
  try {
    const r = await orgPost({ op: "split", id: pid, at });
    await orgAfterEdit();
    toast(`Split: ${fmtN(r.moved)} file${r.moved > 1 ? "s" : ""} now in ${lastPart(r.path)}`, "Undo", () => orgPutBack(r.ids));
  } catch (e) { toast(`Couldn't split: ${e.message}`); }
}

/* Drop targets: an event's section header in the grid, or an event card at the top. */
function orgDropTarget(e) {
  const t = e.target.closest?.("#space .head, #fold .fcard.prop");
  return t && orgDropId(t) != null ? t : null;
}
function orgDropId(t) {
  if (["dupes", "similar", "undated", "occasions"].includes(route().mode)) return null;   // nothing to drop onto there
  const id = t.classList.contains("head") ? t._s?.key : ORG?.nodes.get(t.dataset.path.slice(ORG_ROOT.length + 1))?.prop?.id;
  const p = ORG?.byId.get(id);
  return p && p.status === "proposed" && p.kind !== "trip" ? id : null;
}

/* ---------- a one-line question (rename, place) ---------- */
const ASK = { el: $("#asker"), run: null };
const askIn = $("#ask-in"), askErr = $("#ask-err");
function askText({ title, label, value, ok = "Save", run }) {
  $("#ask-title").textContent = title;
  $("#ask-label").textContent = label;
  $("[data-act=ok]", ASK.el).textContent = ok;
  askIn.value = value || "";
  askErr.textContent = "";
  ASK.run = run;
  ASK.el.hidden = false;
  askIn.focus(); askIn.select();
}
function closeAsk() { ASK.el.hidden = true; ASK.run = null; }
async function submitAsk() {
  const v = askIn.value.trim();
  if (!v || !ASK.run) return;
  try { await ASK.run(v); closeAsk(); }
  catch (e) { askErr.textContent = e.message; askIn.focus(); }   // stays open: fix and try again
}
$("#ask-form").addEventListener("submit", e => { e.preventDefault(); submitAsk(); });
ASK.el.addEventListener("click", e => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "ok") submitAsk();
  else if (act === "cancel" || e.target === ASK.el) closeAsk();
});

/* What the folder was (Dashain, a school event): a suggestion from photolib/occasion_score.py with its reasons.
   Accept renames the folder ("2025-10-02 Dashain at Gangtok"); nothing is renamed without this click. */
function occasionBox(p, folder) {
  const o = p.occasion, box = el("div", "occasion");
  if (folder) box.append(el("small", "occ-folder", `organised/${folder}`));
  const done = o.state === "accepted" || o.state === "edited";
  const head = el("p", "occ-head");
  head.append(el("span", "occ-q", done ? "What it was: " : o.level === "sure" ? "This looks like " : "Was this "),
              el("b", null, o.name), el("span", "occ-q", done ? "" : o.level === "sure" ? "" : "?"));
  box.append(head);
  if (!done && o.why?.length) {
    const ul = el("ul", "occ-why");
    for (const w of o.why) ul.append(el("li", null, w));
    box.append(ul);
  }
  if (done) return box;
  const row = el("div", "actions"), act = async (action, name) => {
    const r = await orgPost({ op: "occasion", id: p.id, action, name });
    await orgAfterEdit(r.path);
    return r;
  };
  const b = (label, title, fn, cls = "") => { const x = el("button", `mx-btn small ${cls}`, label); x.title = title; x.onclick = fn; row.append(x); };
  b("Accept", "Name the folder after it", async () => {
    try { const r = await act("accept"); toast(`Renamed to ${lastPart(r.path)}`); }
    catch (e) { toast(`Couldn't rename: ${e.message}`); }
  }, "primary");
  b("Edit…", "Say what it was in your own words", () => askText({
    title: "What was it?", label: "For example: Didi's wedding", value: o.name, ok: "Save",
    run: async v => { const r = await act("edit", v); toast(`Renamed to ${lastPart(r.path)}`); },
  }));
  b("Not this", "Don't suggest this again for this folder", async () => {
    try { await act("reject"); toast(`Won't suggest ${o.name} here again`); }
    catch (e) { toast(e.message); }
  });
  box.append(row);
  return box;
}

function editButtons(p) {
  const box = el("div", "actions");
  const b = (label, title, fn, cls = "") => { const x = el("button", `mx-btn small ${cls}`, label); x.title = title; x.onclick = fn; box.append(x); };
  b("Approve…", "Create this folder and move the original files into it (you can undo)",
    () => orgApprove({ ids: [p.id] }, `“${lastPart(p.path)}”`), "primary");
  if (p.kind === "category") return box;
  b("Rename…", "Change this folder's name", () => askText({
    title: `Rename ${p.kind}`, label: `Folder name (inside ${p.path.includes("/") ? p.path.slice(0, p.path.lastIndexOf("/")) : "organised"})`,
    value: lastPart(p.path), ok: "Rename",
    run: async v => { const r = await orgPost({ op: "rename", id: p.id, folder: v }); await orgAfterEdit(r.path); toast(`Renamed to ${lastPart(r.path)}`); },
  }));
  b("Change place…", "The place this folder is about (doesn't rename it)", () => askText({
    title: "Change place", label: "Place", value: p.place || "", ok: "Save",
    run: async v => { await orgPost({ op: "place", id: p.id, place: v }); await orgAfterEdit(); toast("Place saved"); },
  }));
  if (p.kind === "event") b("Merge into…", "Put all of this event's files into another event", () =>
    openEvPicker({ title: `Merge ${lastPart(p.path)} into…`, ref: p.t0, exclude: p.id, eventsOnly: true,
                   pick: async t => {
                     let r;
                     try { r = await orgPost({ op: "merge", id: p.id, into: t.id }); }
                     catch (e) { return toast(`Couldn't merge: ${e.message}`); }
                     await orgAfterEdit(t.path);
                     toast(`Merged into ${lastPart(t.path)}`, "Undo", () => orgPutBack(r.ids));
                   } }));
  return box;
}

/* ---------- event picker: move files, or merge ---------- */
const EVP = { el: $("#evpicker"), items: [], active: 0, opts: null };
const evpQ = $("#evpicker .pk-q"), evpList = $("#evpicker .pk-list");

/* Your own (hand-made) folders as move targets: a real, journaled move on disk, unlike events (proposals only).
   The files are also left out of organised/ so a later approve or grouping run doesn't pull them back out. */
let HANDMADE_DIRS = null, LIB_DIR = "Photos";
async function orgHandmadeDirs() {
  if (!HANDMADE_DIRS) {
    const s = await (await fetch("/api/state")).json();
    HANDMADE_DIRS = s.handmade || [];
    LIB_DIR = s.lib_dir || LIB_DIR;
  }
  if (!FOLDERS) FOLDERS = await (await fetch("/api/folders")).json();
  return Object.keys(FOLDERS).filter(p => { const [lib, top] = p.split("/"); return lib === LIB_DIR && HANDMADE_DIRS.includes(top); })
    .map(p => ({ id: `dir:${p}`, dir: p, path: p.slice(LIB_DIR.length + 1), kind: "folder", n: FOLDERS[p].n }));
}

function orgMoveToDir(ids, dir) {
  if (ids.length) openPickerAt(ids, dir, orgMoveToDirGo);
}

async function orgMoveToDirGo(ids, dir) {
  let r;
  try {
    await orgPost({ op: "leave_out", ids });
    r = await post("/api/move", { ids, dest: dir });
  } catch (e) { return toast(`Couldn't move: ${e.message}`); }
  const gone = await tidyEmptied(r);
  FOLDERS = null;
  await orgAfterEdit();
  let msg = `Moved ${fmtN(r.moved)} to ${lastPart(dir)}`;
  if (r.failed?.length) msg += ` · ${r.failed.length} couldn't move`;
  toast(msg + goneNote(gone), "Undo", async () => {
    try { await post("/api/undo", { batch: r.batch }); await orgPost({ op: "put_back", ids }); }
    catch (e) { return toast(`Couldn't undo: ${e.message}`); }
    FOLDERS = null; await orgAfterEdit(); toast(`Put back ${fmtN(ids.length)}`);
  });
}

async function orgPickMove(ids) {
  if (!ids.length) return;
  let dirs = [];
  try { dirs = await orgHandmadeDirs(); } catch { /* events only */ }
  const at = new Map(S.D.id.map((x, i) => [x, i]));
  const ts = ids.map(id => S.D.t[at.get(id)]).filter(t => t != null);
  const here = new Set(ids.map(id => S.D.p?.[at.get(id)]));
  openEvPicker({ title: `Move ${fmtN(ids.length)} item${ids.length > 1 ? "s" : ""} to…`,
                 ref: ts.length ? ts[0] : null, exclude: here.size === 1 ? [...here][0] : null,
                 dirs, pick: t => t.dir ? orgMoveToDir(ids, t.dir) : orgMove(ids, t.id) });
}

function openEvPicker(opts) {
  EVP.opts = opts;
  $("#evp-title").textContent = opts.title;
  evpQ.value = "";
  EVP.el.hidden = false;
  buildEvPicker();
  evpQ.focus();
}
function closeEvPicker() { EVP.el.hidden = true; EVP.opts = null; }

function buildEvPicker() {
  const o = EVP.opts, words = evpQ.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const all = [...ORG.byId.values()].filter(p => p.status === "proposed" && p.id !== o.exclude &&
    (o.eventsOnly ? p.kind === "event" : p.kind !== "trip"));
  const hay = p => `${p.path} ${p.place || ""}`.toLowerCase();
  all.push(...(o.dirs || []));
  const hits = all.filter(p => words.every(w => hay(p).includes(w)));
  // Nearest in time to the photos being moved first; categories after events, your own folders last.
  const dist = p => p.kind === "folder" ? 2e300 : p.kind === "category" ? 1e300 : o.ref == null || p.t0 == null ? 1e15 : Math.abs(p.t0 - o.ref);
  hits.sort((a, b) => dist(a) - dist(b) || a.path.localeCompare(b.path));
  EVP.items = hits.slice(0, 150);
  EVP.active = 0;
  evpList.replaceChildren(...EVP.items.map((p, k) => {
    const btn = el("button", "pk-it");
    btn.dataset.k = k;
    const n = p.dir ? p.n : ORG.nodes.get(p.path)?.n ?? 0;
    btn.append(el("b", null, lastPart(p.path)),
               el("small", null, [p.dir ? `${p.dir} · your folder, moves now` : `organised/${p.path}`, `${fmtN(n)} item${n === 1 ? "" : "s"}`].join(" · ")));
    return btn;
  }));
  if (!EVP.items.length) evpList.append(el("p", "mx-empty", "Nothing matches."));
  markEvActive();
}
function markEvActive() {
  [...evpList.children].forEach((b, k) => b.classList?.toggle("on", k === EVP.active));
  evpList.children[EVP.active]?.scrollIntoView?.({ block: "nearest" });
}
function chooseEv(k) {
  const p = EVP.items[k], pick = EVP.opts?.pick;
  closeEvPicker();
  if (p && pick) pick(p);
}
evpQ.addEventListener("input", buildEvPicker);
evpList.addEventListener("click", e => { const b = e.target.closest(".pk-it"); if (b) chooseEv(+b.dataset.k); });
EVP.el.addEventListener("click", e => { if (e.target === EVP.el) closeEvPicker(); });

/* ---------- viewer buttons ---------- */
$("[data-act=split]", LB.el).addEventListener("click", () => {
  const i = LB.i;
  if (S.view === "organised" && S.D.p) orgSplit(S.D.p[i], S.D.id[i]);
});
$("[data-act=orgout]", LB.el).addEventListener("click", () => {
  if (S.view === "organised") orgLeaveOut([S.D.id[LB.i]]);
});

const orgDialogOpen = () => !ASK.el.hidden || !EVP.el.hidden;

/* Dialogs own the keyboard while open (capture phase, before photos.js and organize.js). */
document.addEventListener("keydown", e => {
  if (!ASK.el.hidden) {
    if (e.key === "Escape") { closeAsk(); e.preventDefault(); }
    if (e.key !== "Tab") e.stopImmediatePropagation();
    return;
  }
  if (!EVP.el.hidden) {
    if (e.key === "Escape") closeEvPicker();
    else if (e.key === "ArrowDown") EVP.active = Math.min(EVP.items.length - 1, EVP.active + 1), markEvActive();
    else if (e.key === "ArrowUp") EVP.active = Math.max(0, EVP.active - 1), markEvActive();
    else if (e.key === "Enter") chooseEv(EVP.active);
    else { if (e.key !== "Tab") e.stopImmediatePropagation(); return; }
    e.preventDefault(); e.stopImmediatePropagation();
  }
}, true);

/* ---------- approve: the one step here that moves original files ---------- */
async function orgApprove(body, what) {
  let pv;
  try { pv = await post("/api/organised/approve", { ...body, preview: true }); }
  catch (e) { return toast(`Can't approve: ${e.message}`); }
  if (!pv.files) return toast("Nothing left to move there");
  const from = Object.entries(pv.from).map(([k, v]) => `${esc(k)} (${fmtN(v)})`).join(", ");
  const folders = pv.folders.map(f => `<div><code>organised/${esc(f)}</code></div>`).join("")
    + (pv.more_folders ? `<div>… and ${fmtN(pv.more_folders)} more folders</div>` : "");
  const ok = await ask(`Approve ${what}?`,
    `This <b>moves ${fmtN(pv.files)} original file${pv.files > 1 ? "s" : ""}</b>, with their Live Photo, RAW and ` +
    `.xmp companions, out of ${from} into:<div class="ap-folders">${folders}</div>` +
    (pv.handmade_skipped ? `<p>${fmtN(pv.handmade_skipped)} file${pv.handmade_skipped > 1 ? "s" : ""} in your hand-made folders stay where they are.</p>` : "") +
    `<p>Every move is journaled. You can undo this approval, and the files go back where they were.</p>`,
    `Move ${fmtN(pv.files)} file${pv.files > 1 ? "s" : ""}`);
  if (!ok) return;
  toast(`Moving ${fmtN(pv.files)} files…`);
  let r;
  try { r = await post("/api/organised/approve", body); }
  catch (e) { return toast(`Couldn't approve: ${e.message}`); }
  FOLDERS = null;                                           // the Folders view gains organised/
  await orgAfterEdit();
  let msg = `Approved: moved ${fmtN(r.moved)} file${r.moved === 1 ? "" : "s"} into organised/`;
  if (r.renamed.length) msg += ` (${r.renamed.length} renamed to avoid a name clash)`;
  if (r.failed.length) msg += ` · ${r.failed.length} couldn't move and stay proposed`;
  if (ORG.empty) msg += ` · ${fmtN(ORG.empty)} dump folder${ORG.empty > 1 ? "s are" : " is"} now empty (see Empty folders)`;
  toast(msg, "Undo", () => orgUnapprove(r.batch));
}

async function orgUnapprove(batch) {
  try {
    const r = await post("/api/organised/unapprove", { batch });
    FOLDERS = null;
    await orgAfterEdit();
    const since = r.moved_since ? ` · ${fmtN(r.moved_since)} you'd moved since stay where they are` : "";
    toast((r.failed.length ? `Put back ${fmtN(r.undone)}, ${r.failed.length} couldn't go back`
                           : `Approval undone: ${fmtN(r.undone)} file${r.undone === 1 ? "" : "s"} back where they were`) + since);
  } catch (e) { toast(`Couldn't undo: ${e.message}`); }
}

/* "Recent approvals" on the Organised root: approved folders leave this view, so their Undo lives here. */
async function addRecentApprovals(box) {
  try {
    const { approvals } = await (await fetch("/api/organised/approvals")).json();
    const open = approvals.filter(a => a.state === "done").slice(0, 5);
    if (!open.length || route().mode !== "tree" || route().opath) return;
    const det = el("details", "recent-approvals");
    det.append(el("summary", null, `${ORG.n ? "Recent approvals" : "Recent filing"} · ${open.length}`));
    det.open = !ORG.n;
    for (const a of open) {
      const row = el("div", "ra-row"), names = a.paths.map(p => p.split("/").pop());
      const what = names.slice(0, 3).join(", ") + (names.length > 3 ? ` and ${fmtN(names.length - 3)} more` : "");
      row.append(el("span", null, `${DAYF.format(new Date(a.at))} · ${fmtN(a.files)} file${a.files === 1 ? "" : "s"} · ${what}`));
      const x = el("button", "mx-btn small", "Undo");
      x.title = "Put the files of this approval back where they came from (photos you moved since stay where they are)";
      x.onclick = () => orgUnapprove(a.batch);
      row.append(x);
      det.append(row);
    }
    box.append(det);
  } catch { /* server stopped: nothing to offer */ }
}

function rootApproveButtons(n) {
  const box = el("div", "actions");
  const open = [...ORG.byId.values()].filter(p => p.status === "proposed" && (p.path === n.path || p.path.startsWith(n.path + "/")));
  if (!open.length) return box;
  const all = el("button", "mx-btn small primary", `Approve all of ${n.name}…`);
  all.title = "Create every folder here and move the original files in (you can undo)";
  all.onclick = () => orgApprove({ under: n.path }, `all of ${n.name}`);
  box.append(all);
  if (/^\d{4}$/.test(n.path)) {                              // a year: one month at a time is easier to check
    const months = [...new Set(open.filter(p => p.kind === "event").map(p => p.key.match(/(\d{4}-\d{2})-\d{2}/)?.[1]).filter(Boolean))].sort();
    if (months.length > 1) {
      const sel = el("select", "ap-month");
      sel.append(Object.assign(document.createElement("option"), { value: "", textContent: "Approve a month…" }));
      for (const m of months) sel.append(Object.assign(document.createElement("option"), {
        value: m, textContent: MONTHF.format(new Date(m + "-15T12:00:00")) }));
      sel.onchange = () => { const m = sel.value; sel.value = ""; if (m) orgApprove({ month: m }, MONTHF.format(new Date(m + "-15T12:00:00"))); };
      box.append(sel);
    }
  }
  return box;
}
const MONTHF = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric" });

/* ---------- Occasions: what each folder was, approved folders too (auto mode approves without Review).
   Accepting keeps the label; an approved folder keeps its name on disk. ---------- */
function drawOccasionsInfo(D, box) {
  box.hidden = false;
  box.replaceChildren(el("p", "pi-lead", "What the app thinks some of your folders were: a festival on its date, a school " +
    "event, a concert. Only clear cases are suggested. Accept keeps the label; folders already approved keep their names."));
  if (!D.secs.length) { box.append(el("p", "pi-lead", "Nothing suggested yet: suggestions appear after the next indexing run.")); return; }
  const list = el("div", "occ-list");
  for (const x of D.secs) list.append(occasionBox({ id: x.id, path: x.path, occasion: x }, x.path));
  box.append(list);
}

/* ---------- "Already in your folders": spare dump copies go to the Trash ---------- */
function drawDupesInfo(D, box) {
  box.hidden = false;
  const dl = el("dl"), row = (k, v) => { const d = el("div"); d.append(el("dt", null, k), el("dd", null, v)); dl.append(d); };
  box.replaceChildren(el("p", "pi-lead", "Files in the dumps whose exact copy (same bytes) is already in one of your own folders " +
    "or in organised/. The copy in your folder stays; the dump copy can go to the Trash, where you can restore it."));
  row("Spare copies", D.id.length ? `${fmtN(D.id.length)} · ${fmtBytes(D.bytes)} · in ${fmtN(D.secs.length)} groups` : "None left");
  if (D.held) row("Kept back", `${fmtN(D.held)}: a Live Photo or RAW partner that would go with ${D.held > 1 ? "them" : "it"} exists only in the dump`);
  box.append(dl);
  if (!D.id.length) return;
  const act = el("div", "actions"), all = el("button", "mx-btn small primary", `Move all ${fmtN(D.id.length)} to Trash…`);
  all.title = "Every spare copy listed here goes to the Trash (you can restore them)";
  all.onclick = () => orgDupesTrash(null);
  act.append(all);
  box.append(act);
}

async function orgDupesTrash(ids) {
  const D = S.rawD, n = ids ? ids.length : D.id.length;
  if (!n) return;
  const what = ids ? `${fmtN(n)} selected spare cop${n > 1 ? "ies" : "y"}` : `all ${fmtN(n)} spare copies (${fmtBytes(D.bytes)})`;
  const ok = await ask("Move dump copies to Trash?",
    `This moves <b>${what}</b> out of the dumps into the Trash, with their Live Photo and .xmp companions. ` +
    `The same photos stay in your own folders. Before moving, the app checks each kept copy is on disk with the same size.` +
    `<p>Nothing is deleted: the Trash view can restore them.</p>`, "Move to Trash");
  if (!ok) return;
  let r;
  const leaving = ids || D.id;
  const after = async () => { try { await orgAfterEdit(); } finally { trashUnhide(); } };   // behind the closing show
  try { r = await trashShow(leaving, () => post("/api/organised/dupes/trash", ids ? { ids } : {}), ids ? trashLift(ids) : [], { after }); }
  catch (e) { return toast(`Couldn't move: ${e.message}`); }
  let msg = `Moved ${fmtN(r.trashed)} spare cop${r.trashed === 1 ? "y" : "ies"} (${fmtBytes(r.bytes)}) to Trash`;
  if (r.not_verified) msg += ` · ${fmtN(r.not_verified)} left: kept copy not found as recorded`;
  if (r.failed.length) msg += ` · ${r.failed.length} couldn't be moved`;
  toast(msg, "Undo", async () => {
    try { const u = await post("/api/undo", { batch: r.batch }); await orgAfterEdit(); toast(`Restored ${fmtN(u.undone)}`); }
    catch (e) { toast(`Couldn't undo: ${e.message}`); }
  });
}

/* ---------- "Similar shots": near-identical photos inside one event, keep the best ---------- */
function simCount(path) {
  let n = 0;
  for (const [pid, c] of Object.entries(ORG.sim)) {
    const p = ORG.byId.get(+pid);
    if (p && (!path || p.path === path || p.path.startsWith(path + "/"))) n += c;
  }
  return n;
}

function drawSimilarInfo(r, D, box) {
  box.hidden = false;
  if (r.all && r.gid) return drawCompare(r, box);
  box.replaceChildren(el("p", "pi-lead", r.all ? "Photos that look almost the same, anywhere in your library. " +
    "In each set the sharpest one comes first; open a set to compare them side by side and keep the best. " +
    "The rest go to the Trash, where you can restore them. Nothing is removed on its own." : "Photos taken moments apart that look almost the same, inside one event. " +
    "In each set the sharpest one comes first. Keep the best: select the others and move them to the Trash, " +
    "where you can restore them. Nothing is removed on its own."));
  if (!D.id.length) return;
  const extra = D.id.length - D.sets.length;
  const act = el("div", "actions"), b = el("button", "mx-btn small primary", `Select all but the sharpest (${fmtN(extra)})`);
  b.title = "Selects every photo except the one marked Sharpest in each set. Check the selection, then Move to Trash";
  b.onclick = () => {
    SEL.clear();
    S.D.id.forEach((id, i) => { if (!S.D.b[i]) SEL.add(id); });
    selChanged();
    toast(`Selected ${fmtN(SEL.size)}: look them over, then Move to Trash`);
  };
  act.append(b);
  box.append(act);
}

async function orgSimilarTrash(ids) {
  const want = new Set(ids), D = S.D;
  // Never let a click remove a whole set by accident: say so first.
  const whole = D.sets.filter((s, k) => D.p.every((x, i) => x !== k || want.has(D.id[i]))).length;
  const n = ids.length;
  const ok = await ask(`Move ${fmtN(n)} photo${n > 1 ? "s" : ""} to Trash?`,
    (route().all ? `They go to the Trash with their Live Photo, RAW and .xmp companions.`
      : `They leave the dump${n > 1 ? "s" : ""} for the Trash, with their Live Photo and .xmp companions, and drop out of organised/.`) +
    (whole ? `<p><b>${fmtN(whole)} set${whole > 1 ? "s are" : " is"} selected in full</b>: no shot of ${whole > 1 ? "those" : "that"} would stay.</p>` : "") +
    `<p>Nothing is deleted: the Trash view can restore them.</p>`, "Move to Trash");
  if (!ok) return;
  return orgTrash(ids, [], true);   // asks again only if some are in your own folders
}

/* ---------- Compare (P2.2): one similar set side by side, synced zoom, "Keep this, trash the others" ---------- */
/* Clean up goes through the sets one after another. CMP.gids: the open sets' ids as they were at the start, newest
   first; done: sorted, kept or skipped since (gid → what). Group ids change when the sets are worked out anew, so the
   list is fetched again once it is used up, or when a set turns out to be gone. */
const CMP = { gids: null, done: new Map(), leaving: null };
const cmpHref = gid => `#organised-similar-all/${gid}`;
async function cmpLoad() {
  const res = await fetch("/api/similar?gids=1");
  if (!res.ok) throw new Error("no answer");
  CMP.gids = (await res.json()).gids;
  CMP.done.clear();
}
/* The set after `gid` that still waits, going round to the start; null when there is none. */
async function cmpNext(gid) {
  if (!CMP.gids) await cmpLoad();
  const at = CMP.gids.indexOf(gid), L = CMP.gids;
  for (let k = 1; k <= L.length; k++) {
    const g = L[(at + k) % L.length];
    if (g !== gid && !CMP.done.has(g)) return g;
  }
  CMP.gids = null;                                          // all seen: a later visit starts over with what is left
  return null;
}
async function cmpGo(gid, what) {
  if (what) CMP.done.set(gid, what);
  let next;
  try { next = await cmpNext(gid); } catch (e) { return toast(`Couldn't load the next set: ${e.message}`); }
  if (route().gid !== gid) return;
  location.hash = next ? cmpHref(next) : "#organised-similar-all";
  if (!next) toast("That was the last set. Skipped ones are still in the list.");
}
async function cmpKeepAll(gid, items) {
  let r;
  try { r = await post("/api/similar/keep", { ids: items.map(i => i.id) }); }
  catch (e) { return toast(`Couldn't save that: ${e.message}`); }
  if (ORG) ORG.simAll = Math.max(0, ORG.simAll - 1);
  await cmpGo(gid, "kept");
  toast(`Kept all ${fmtN(items.length)}`, "Undo", async () => {
    try { await post("/api/similar/keep", { undo: r.keep }); } catch (e) { return toast(`Couldn't undo: ${e.message}`); }
    if (ORG) ORG.simAll++;
    CMP.done.delete(gid);
    location.hash = cmpHref(gid);
  });
}
const CMP_MAX = 4;                                          // more than four side by side is too small to judge
async function drawCompare(r, box) {
  box.replaceChildren(el("p", "pi-lead", "Loading…"));
  let C;
  try { const res = await fetch(`/api/similar/${r.gid}`); C = res.ok ? await res.json() : null; } catch { C = null; }
  if (route().gid !== r.gid) return;                        // moved on while loading
  if (!C) {
    const b = el("button", "mx-btn small primary", "Next set"), act = el("div", "actions");
    b.onclick = () => { CMP.gids = null; cmpGo(r.gid); };   // the list is out of date: fetch it again
    act.append(b);
    return box.replaceChildren(el("p", "pi-lead", "This set is sorted: fewer than two of its photos are left."), act);
  }
  const items = C.items.slice(0, CMP_MAX), best = C.items[0];
  if (!CMP.gids) await cmpLoad().catch(() => {});
  if (route().gid !== r.gid) return;
  const pos = CMP.gids?.indexOf(r.gid) ?? -1, top = el("div", "cmp-bar");
  const btn = (label, title, fn) => {
    const b = el("button", "mx-btn small", label);
    b.title = title;
    b.onclick = async () => { b.disabled = true; try { await fn(); } finally { b.disabled = false; } };
    return b;
  };
  const list = el("a", null, "See all sets");
  list.href = "#organised-similar-all";
  top.append(el("b", null, pos < 0 ? "Similar photos" : `Set ${fmtN(pos + 1)} of ${fmtN(CMP.gids.length)}`), list, el("span", "spacer"),
    btn("Keep all", "They only look alike: keep every photo, and don't show this set again", () => cmpKeepAll(r.gid, C.items)),
    btn("Skip", "Decide later: go to the next set", () => cmpGo(r.gid, "skipped")));
  const lead = el("p", "pi-lead", `${C.items.length} photos that look almost the same. Sharpest first. ` +
    `Scroll or pinch to zoom (all of them follow), drag to look around, double-click to zoom to that spot.`);
  if (C.items.length > CMP_MAX) lead.append(` Showing the ${CMP_MAX} sharpest of ${C.items.length}: the rest are in the grid below.`);
  const row = el("div", "cmp-row");
  row.style.setProperty("--cmp-n", items.length);
  const z = { s: 1, x: .5, y: .5 }, imgs = [];
  const apply = () => imgs.forEach(im => { im.style.transformOrigin = `${z.x * 100}% ${z.y * 100}%`; im.style.transform = `scale(${z.s})`; });
  const zoomAt = (f, fx, fy) => {
    const s = Math.min(8, Math.max(1, z.s * f));
    // keep the image point under the pointer still: with scale s about origin o a point p shows at o + (p - o)·s,
    // so the new origin o' solves o' + (p - o')·s' = f, where p is the point now under f
    const o2 = (o, f) => { const p = o + (f - o) / z.s; return (f - s * p) / (1 - s); };
    if (s > 1) { z.x = o2(z.x, fx); z.y = o2(z.y, fy); } else { z.x = z.y = .5; }
    z.x = Math.min(1, Math.max(0, z.x)); z.y = Math.min(1, Math.max(0, z.y)); z.s = s; apply();
  };
  const rel = (e, v) => { const b = v.getBoundingClientRect(); return [(e.clientX - b.left) / b.width, (e.clientY - b.top) / b.height]; };
  const sharpBest = best.sharp || 0;
  for (const it of items) {
    const card = el("div", "cmp-card" + (it.best ? " best" : "")), view = el("div", "cmp-view"), im = new Image();
    const i = S.D.id.indexOf(it.id);
    im.src = i >= 0 ? prevURL(i) : `/prev/${it.h}.webp`;
    im.alt = it.name; im.draggable = false;
    imgs.push(im); view.append(im);
    view.addEventListener("wheel", e => { e.preventDefault(); zoomAt(Math.exp(-e.deltaY / 300), ...rel(e, view)); }, { passive: false });
    view.addEventListener("dblclick", e => zoomAt(z.s > 1 ? 1 / z.s : 3, ...rel(e, view)));
    const pts = new Map();
    let pinch = 0;
    view.addEventListener("pointerdown", e => { view.setPointerCapture(e.pointerId); pts.set(e.pointerId, [e.clientX, e.clientY]); });
    view.addEventListener("pointermove", e => {
      const p = pts.get(e.pointerId);
      if (!p) return;
      if (pts.size === 2) {                                   // pinch
        pts.set(e.pointerId, [e.clientX, e.clientY]);
        const [a, b] = [...pts.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        if (pinch) { const bx = view.getBoundingClientRect(); zoomAt(d / pinch, ((a[0] + b[0]) / 2 - bx.left) / bx.width, ((a[1] + b[1]) / 2 - bx.top) / bx.height); }
        pinch = d;
        return;
      }
      if (z.s > 1) {                                          // drag to look around (the origin moves against the drag)
        const b = view.getBoundingClientRect(), k = z.s / (z.s - 1);
        z.x = Math.min(1, Math.max(0, z.x - (e.clientX - p[0]) / b.width * k / z.s));
        z.y = Math.min(1, Math.max(0, z.y - (e.clientY - p[1]) / b.height * k / z.s));
        apply();
      }
      pts.set(e.pointerId, [e.clientX, e.clientY]);
    });
    const up = e => { pts.delete(e.pointerId); pinch = 0; };
    view.addEventListener("pointerup", up); view.addEventListener("pointercancel", up);
    const dl = el("dl", "cmp-facts");
    const fact = (k, v, hint) => { if (v == null || v === "") return; const dt = el("dt", null, k), dd = el("dd", null, v); if (hint) dd.title = hint; dl.append(dt, dd); };
    fact("Size", it.w && it.hgt ? `${it.w} × ${it.hgt} · ${(it.w * it.hgt / 1e6).toFixed(1)} MP` : "");
    fact("File", [it.size != null ? fmtBytes(it.size) : "", (it.format || "").toUpperCase(), it.live ? "Live" : ""].filter(Boolean).join(" · "));
    fact("Sharpness", it.sharp ? (it.best ? "Sharpest" : `${Math.round(100 * it.sharp / (sharpBest || it.sharp))}% of the sharpest`) : "Not measured",
         "Edge detail in the preview; higher is sharper");
    fact("Faces", it.face != null ? `${Math.round(it.face * 100)} / 100` : "", "Eyes open, faces sharp and facing the camera, smiles");
    fact("Taken", it.t != null ? `${DAYF.format(new Date(it.t * 1000))} ${HM.format(new Date(it.t * 1000))}` : "");
    const fa = el("a", null, it.folder.slice(ROOT_DIR.length + 1) || ROOT_DIR);
    fa.href = folderHref(it.folder);
    const fdd = el("dd"); fdd.append(fa, el("span", "cmp-name", ` · ${it.name}`));
    dl.append(el("dt", null, "Folder"), fdd);
    const keep = el("button", "mx-btn small" + (it.best ? " primary" : ""), "Keep this, trash the others");
    keep.onclick = () => cmpKeep(it, C.items, r.gid);
    const head = el("div", "cmp-head");
    head.append(el("b", null, it.best ? "Sharpest" : it.fav ? "★ Favourite" : ""), keep);
    card.append(view, head, dl);
    row.append(card);
  }
  const reset = el("button", "mx-btn small", "Reset zoom");
  reset.onclick = () => { z.s = 1; z.x = z.y = .5; apply(); };
  const act = el("div", "actions");
  act.append(reset);
  box.replaceChildren(top, lead, row, act);
}

async function cmpKeep(it, all, gid) {
  const others = all.filter(o => o.id !== it.id), n = others.length;
  const favs = others.filter(o => o.fav || o.rating).length;
  const ok = await ask(`Keep “${it.name}” and move ${n} to Trash?`,
    `The other ${n > 1 ? `${fmtN(n)} photos go` : "photo goes"} to the Trash with ${n > 1 ? "their" : "its"} Live Photo, RAW and .xmp companions.` +
    (favs ? `<p><b>${fmtN(favs)} of them ${favs > 1 ? "are" : "is"} a favourite or rated.</b></p>` : "") +
    `<p>Nothing is deleted: the Trash view can restore them.</p>`, "Move to Trash");
  if (!ok) return;
  CMP.leaving = gid;                                        // orgAfterEdit goes on to the next set
  try { await orgTrash(others.map(o => o.id), [], true); }  // asks again only if some are in your own folders
  finally { CMP.leaving = null; }
}

/* Delete from any organised view: to the Trash (journaled, restorable), and out of organised/ with it. */
async function orgTrash(ids, confirm = [], asked = false) {
  const n = ids.length, from = CMP.leaving;
  if (!confirm.length && !asked) {
    const ok = await ask(`Move ${fmtN(n)} item${n > 1 ? "s" : ""} to Trash?`,
      `${n > 1 ? "They go" : "It goes"} to the Trash with ${n > 1 ? "their" : "its"} Live Photo and .xmp companions, and drop out of organised/.` +
      `<p>Nothing is deleted: the Trash view can restore them.</p>`, "Move to Trash");
    if (!ok) return;
  }
  let r;
  try { await post("/api/trash", { ids, confirm, preview: true }); }   // hand-made folders: ask before the show
  catch (e) {
    const folders = e.body?.confirm;
    if (!folders) return toast(`Couldn't delete: ${e.message}`);
    const ok = await ask(`Delete from ${folders.length > 1 ? "your own folders" : `“${folders[0]}”`}?`,
      `${folders.map(f => `<b>${esc(f)}</b>`).join(", ")} ${folders.length > 1 ? "are folders" : "is a folder"} you organised by hand. ` +
      `The selected photos will go to the Trash, and you can restore them from there.`, "Move to Trash");
    return ok ? orgTrash(ids, folders, true) : undefined;
  }
  const after = async () => { FOLDERS = null; try { await orgAfterEdit(); } finally { trashUnhide(); } };   // behind the closing show
  try { r = await trashShow(ids, () => post("/api/trash", { ids, confirm }), trashLift(ids), { after }); }
  catch (e) { return toast(`Couldn't delete: ${e.message}`); }
  const gone = await tidyEmptied(r);
  let msg = `Moved ${fmtN(r.trashed)} to Trash`;
  if (r.failed.length) msg += ` · ${r.failed.length} couldn't be moved`;
  toast(msg + goneNote(gone), "Undo", async () => {
    try { const u = await post("/api/undo", { batch: r.batch }); FOLDERS = null; CMP.done.delete(from); await orgAfterEdit(); if (from) location.hash = cmpHref(from); toast(`Restored ${fmtN(u.undone)}`); }
    catch (e) { toast(`Couldn't undo: ${e.message}`); }
  });
}

/* ---------- "Undated": accept a proposed date, or set one; the rest go to organised/Undated ---------- */
function drawUndatedInfo(D, box) {
  box.hidden = false;
  const n = k => D.s.filter(s => s === k).length;
  box.replaceChildren(el("p", "pi-lead", "Files with no date in their metadata. Where a date could be worked out (from the file " +
    "name or the files around it) it is proposed below with the reason. Accept it, or set a date by hand: the file then " +
    "joins that day's event. The rest are proposed for organised/Undated. Nothing on disk changes here."));
  const dl = el("dl"), row = (k, v) => { const d = el("div"); d.append(el("dt", null, k), el("dd", null, v)); dl.append(d); };
  row("Files", [`${fmtN(n(0))} with a proposed date`, `${fmtN(n(1))} with none`, `${fmtN(n(2))} dated by you`].join(" · "));
  box.append(dl);
  const ids = D.id.filter((_, i) => D.s[i] === 0);
  if (!ids.length) return;
  const act = el("div", "actions"), b = el("button", "mx-btn small primary", `Accept all ${fmtN(ids.length)} proposed dates`);
  b.title = "Each file joins the event of its proposed day (you can clear a date again)";
  b.onclick = () => orgDates("accept", ids);
  act.append(b);
  box.append(act);
}

async function orgDates(op, ids, day) {
  if (!ids.length) return;
  toast(op === "accept" ? "Accepting… regrouping" : op === "set" ? "Setting the date… regrouping" : "Clearing… regrouping");
  let r;
  try { r = await post("/api/organised/undated", { op, ids, day }); }
  catch (e) { toast(`Couldn't change the date: ${e.message}`); throw e; }
  await orgAfterEdit();
  const n = `${fmtN(r.changed)} file${r.changed === 1 ? "" : "s"}`;
  if (op === "reset") return toast(`Cleared the date of ${n}: back in Undated`);
  toast(`Dated ${n}: now in ${r.changed === 1 ? "its" : "their"} day's event`, "Undo", () => orgDates("reset", ids).catch(() => {}));
}

function orgSetDate(ids) {
  if (!ids.length) return;
  const at = new Map(S.D.id.map((x, i) => [x, i])), k = at.get(ids[0]);
  const t = S.D.t[k], gy = S.D.gy[k];
  const d = t != null ? new Date(t * 1000) : null, pad = x => String(x).padStart(2, "0");
  const value = d ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` : gy ? `${gy}-` : "";
  askText({ title: `Set the date of ${fmtN(ids.length)} file${ids.length > 1 ? "s" : ""}`,
            label: `Date, YYYY-MM-DD${gy ? ` (Google filed ${ids.length > 1 ? "the first" : "it"} under ${gy})` : ""}`,
            value, ok: "Set date",
            run: v => orgDates("set", ids, v) });
}

/* ---------- "Empty folders": dump folders that approvals and trashing emptied ---------- */
async function drawEmptyInfo(box) {
  box.hidden = false;
  box.replaceChildren(el("p", "pi-lead", "Folders in the dumps that hold nothing any more: every photo and video moved to " +
    "organised/ or the Trash, and no .xmp or other file is left (only hidden system files like .DS_Store, ._* or Thumbs.db, which go to the Trash). " +
    "Removing them tidies the dumps; Undo brings the folders back."));
  let folders;
  try { ({ folders } = await (await fetch("/api/organised/empty")).json()); }
  catch { return; }
  if (route().mode !== "empty") return;
  if (!folders.length) return box.append(el("p", "pi-lead", "No empty dump folders right now."));
  const list = el("div", "empty-list");
  for (const f of folders) {
    const d = el("div");
    d.append(el("code", null, f.path.replace(/^[^/]+\//, "")),
             el("small", null, f.litter ? ` · ${fmtN(f.litter)} system file${f.litter > 1 ? "s" : ""}` : " · nothing inside"));
    list.append(d);
  }
  const act = el("div", "actions"), b = el("button", "mx-btn small primary", `Remove ${fmtN(folders.length)} empty folder${folders.length > 1 ? "s" : ""}…`);
  b.onclick = () => orgRemoveEmpty(folders);
  act.append(b);
  box.append(list, act);
}

async function orgRemoveEmpty(folders) {
  const n = folders.length;
  const ok = await ask(`Remove ${fmtN(n)} empty folder${n > 1 ? "s" : ""}?`,
    `<div class="ap-folders">${folders.slice(0, 12).map(f => `<div><code>${esc(f.path.replace(/^[^/]+\//, ""))}</code></div>`).join("")}` +
    (n > 12 ? `<div>… and ${fmtN(n - 12)} more</div>` : "") + `</div>` +
    `<p>Each one is checked again first: a folder that has gained a file stays. Undo brings them back.</p>`, "Remove");
  if (!ok) return;
  let r;
  const lifted = [...document.querySelectorAll(".empty-list > div")].slice(0, 12).flatMap(d => folderGhostAt(d.firstChild));
  const fade = [...document.querySelectorAll(".empty-list, .empty-list + .actions")].map(x =>   // the page answers first
    x.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 200, easing: "ease-out", fill: "forwards" }));
  try { r = await trashShow([], () => post("/api/organised/empty/remove", { paths: folders.map(f => f.path) }), lifted, { total: n }); }
  catch (e) { fade.forEach(a => a.cancel()); return toast(`Couldn't remove: ${e.message}`); }
  FOLDERS = null;
  await orgAfterEdit();
  let msg = `Removed ${fmtN(r.removed.length)} empty folder${r.removed.length === 1 ? "" : "s"}`;
  if (r.kept.length) msg += ` · ${fmtN(r.kept.length)} kept (not empty any more)`;
  toast(msg, "Undo", async () => {
    try { const u = await post("/api/organised/empty/undo", { batch: r.batch }); FOLDERS = null; await orgAfterEdit();
          toast(`Brought back ${fmtN(u.folders)} folder${u.folders === 1 ? "" : "s"}`); }
    catch (e) { toast(`Couldn't undo: ${e.message}`); }
  });
}
