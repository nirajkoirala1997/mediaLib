"use strict";
/* Virtual albums view: create, rename, add selection, remove, delete album (never files).
   Uses globals from photos.js & organize.js: S, SEL, $, el, fmtN, span, post, toast, ask,
   clearSel, load, route, askText (organised.js). */

let ALB_LIST = null;
let ALB_MINE_ALL = false;                               // My albums shown as a full grid (See all)
// Smart Albums (API: auto: true) of photos, not folders (Best of, the people albums): Remove takes out the photo only.
const albByPhoto = id => typeof id === "string" && !id.startsWith("occ-") && !id.startsWith("place-")
  && !/^(lib-[a-z]+|season-[a-z]+|night)$/.test(id);          // these follow a rule (library_albums.py): no Remove
const ALB_PEOPLE_TEXT = {
  grow: "The best few photos of them from each year, picked automatically, oldest to newest as they grow.",
  pair: "The best photos of the two of them together, both in the picture as the main faces.",
  family: "The people you photograph most, at least three of them together, in their best photos.",
  portraits: "One person filling the frame, facing the camera, eyes open and sharp.",
  gems: "Strong photos over a year old that you never starred, rated or put in an album.",
};
const albHref = id => (id ? `#albums/${id}` : "#albums");

async function loadAlbums(force) {
  if (ALB_LIST && !force) return ALB_LIST;
  const d = await (await fetch("/api/albums")).json();
  ALB_LIST = d.albums || [];
  return ALB_LIST;
}

function drawAlbums(r, D) {
  const crumbs = $("#fold .crumbs"), bar = $("#fold .orgbar"), info = $("#fold .pinfo"), cards = $("#fold .cards");
  $("#fold").querySelector(".here")?.remove();
  crumbs.replaceChildren();
  bar.hidden = true;
  info.hidden = true;
  cards.replaceChildren();

  if (r.albumId && D.album) {
    const a = D.album;
    ALB_LIST = null;
    const home = el("a", null, "Albums");
    home.href = "#albums";
    // Remove from album: an occasion album takes out whole folders, and only an admin may (the server refuses a
    // guest), so the button says so, or isn't there.
    const rem = document.querySelector("[data-act=albumrem]");
    const occ = typeof a.id === "string" && a.id.startsWith("occ-");
    if (rem) {
      rem.textContent = occ ? "Remove their folders" : "Remove from album";
      rem.title = occ ? "Takes the whole folder of each selected photo out of this album (keeps files untouched)"
                      : "Remove from this album (keeps files untouched)";
      rem.classList.toggle("admin-only", occ);
      rem.hidden = a.smart === "place";               // a place album follows where photos were taken: nothing to remove
    }
    if (a.auto) {                                       // a Smart Album, made automatically: nothing to rename or delete
      const sb = el("span", "sbadge inline");
      sb.append(smartIcon("sparkle"), el("span", null, "Smart Album"));
      crumbs.append(home, el("i", null, "›"), el("span", null, a.name), sb);
      info.hidden = false;
      const kind = a.people && String(a.id).split("-")[0];
      info.replaceChildren(el("p", "pi-lead", kind
        ? `${ALB_PEOPLE_TEXT[kind] || ""}${["grow", "pair", "family"].includes(kind) ? " Only people you've named count." : ""} A photo that shouldn't be here? ` +
          "Remove it: it leaves this album only, and the next best takes its place."
        : a.smart === "place"
        ? `Every photo taken in or near ${a.name}${a.state ? `, ${a.state}` : ""}${a.country ? `, ${a.country}` : ""}, ` +
          "from where your camera or phone recorded it. It fills itself as new photos are indexed."
        : a.best
        ? "The year's best photos of people, picked automatically: faces to the camera, eyes open, sharp, one per " +
          "moment, and no one person filling it. Your favourites come first. A photo that shouldn't be here? " +
          "Remove it: only that photo leaves, and the next best takes its place."
        : "Made automatically from what your folders look like and when they were: " +
          "it fills itself as new photos are indexed. A folder that doesn't belong here? Select any of its photos and " +
          "remove them: the whole folder leaves this album and isn't suggested for it again."));
      return;
    }
    const sort = el("select", "mx-sel crumb-act alb-sort");       // P3.2: the album's order, kept per album
    sort.setAttribute("aria-label", "Album order");
    sort.title = "Order of this album";
    for (const [v, label] of [["newest", "Newest first"], ["oldest", "Oldest first"], ["custom", "Custom order"]])
      sort.append(Object.assign(el("option"), { value: v, textContent: label }));
    sort.value = a.sort || "newest";
    sort.onchange = () => albSetSort(a, sort.value);
    const ren = el("button", "mx-btn small crumb-act", "Rename");
    ren.onclick = () => albRenamePrompt(a);
    const del = el("button", "mx-btn small crumb-act", "Delete album");
    del.onclick = () => albDeleteConfirm(a);
    crumbs.append(home, el("i", null, "›"), el("span", null, a.name), sort, ren, del);
    if (a.sort === "custom") {
      info.hidden = false;
      info.replaceChildren(el("p", "pi-lead", "Custom order: select photos and choose Move to start or Move to end. " +
        "Photos added later go after the ones you've placed."));
    }
    return;
  }

  const albs = D.albums || [];
  ALB_LIST = albs;
  const createBtn = el("button", "mx-btn small primary crumb-act", "+ New album");
  createBtn.onclick = () => albCreatePrompt(null);
  crumbs.append(el("span", null, "Albums"));
  if (D.quality_missing?.length) {                     // otherwise Best of and the people albums just never appear
    info.hidden = false;
    info.replaceChildren(el("p", "pi-lead", "Best of and the people albums need two face quality models that " +
      "aren't installed on this computer. Run setup again to download them; your photos aren't touched."));
  }

  const smart = albs.filter(a => a.auto), mine = albs.filter(a => !a.auto);
  const mineCards = () => mine.map(a => {
    const cardEl = el("a", "fcard"), cv = el("div", "cv");
    cardEl.href = albHref(a.id);
    if (a.cover) {
      const img = el("img");
      img.loading = "lazy";
      img.decoding = "async";
      img.alt = "";
      img.src = `/thumb/${a.cover}.webp`;
      cv.append(img);
    }
    const meta = a.n ? [`${fmtN(a.n)} item${a.n === 1 ? "" : "s"}`, span(a)].filter(Boolean).join(" · ") : "Empty album";
    cardEl.append(cv, el("b", null, a.name), el("small", null, meta));
    return cardEl;
  });
  // Your own albums first (smart_albums.js draws both parts).
  const mineSection = grid => {
    const s = albSection({ id: "mine", title: "My albums", tag: "h2", cards: mineCards(), grid, extra: createBtn, all: () => {
      ALB_MINE_ALL = !grid;
      const n = mineSection(!grid);
      s.replaceWith(n);
      n.querySelector(".asec-all").focus({ preventScroll: true });
    } });
    s.classList.add("mine");
    if (!mine.length) s.append(el("p", "albums-empty", "Albums you make show up here. Select photos and choose Add to album, or use + New album."));
    return s;
  };
  cards.replaceChildren(mineSection(ALB_MINE_ALL && mine.length > 0), ...(smart.length ? [smartSection(smart)] : []));
}

function albCreatePrompt(seedIds) {
  askText({
    title: "New album",
    label: seedIds?.length ? `Album name (${fmtN(seedIds.length)} selected)` : "Album name",
    value: "",
    ok: "Create",
    run: async name => {
      const res = await post("/api/albums/create", { name, ids: seedIds || [] });
      ALB_LIST = null;
      if (seedIds?.length) {
        clearSel();
        toast(`Created “${res.name}” (${fmtN(res.added)} added)`, "Open", () => { location.hash = albHref(res.id); });
      } else {
        toast(`Created album “${res.name}”`);
      }
      if (S.view === "albums") load();
    },
  });
}

function albRenamePrompt(a) {
  askText({
    title: "Rename album",
    label: "Album name",
    value: a.name,
    ok: "Rename",
    run: async name => {
      const res = await post("/api/albums/rename", { id: a.id, name });
      ALB_LIST = null;
      toast(`Renamed to “${res.name}”`);
      load();
    },
  });
}

async function albDeleteConfirm(a) {
  const ok = await ask(
    `Delete album “${a.name}”?`,
    "Only the virtual album is removed. Your photos and files on disk stay untouched.",
    "Delete album"
  );
  if (!ok) return;
  try {
    await post("/api/albums/delete", { id: a.id });
    ALB_LIST = null;
    toast(`Deleted album “${a.name}”`);
    location.hash = "#albums";
  } catch (e) {
    toast(`Couldn't delete album: ${e.message}`);
  }
}

async function albAddToExisting(albumId, albumName, ids) {
  try {
    const res = await post("/api/albums/add", { id: albumId, ids });
    ALB_LIST = null;
    clearSel();
    toast(`Added ${fmtN(res.added)} to “${albumName}”`, "Open", () => { location.hash = albHref(albumId); });
    if (S.view === "albums" && route().albumId === albumId) load();
  } catch (e) {
    toast(`Couldn't add to album: ${e.message}`);
  }
}

/* ---------- cover and order of your own albums (P3.2) ---------- */
const albOwn = () => S.view === "albums" && typeof route().albumId === "number" && S.D?.album;

function albCoverPaint(i) {
  const b = document.querySelector(".lightbox [data-act=albumcover]");
  if (!b || !albOwn()) return;
  const on = S.D.album.cover_set && S.D.h[i] === S.D.album.cover;
  b.classList.toggle("on", !!on);
  $("span", b).textContent = on ? "Album cover ✓" : "Use as album cover";
  b.title = on ? "This is the album's cover. Click to go back to the newest photo" : "Use this photo as the album's cover";
}

async function albSetCover(i) {
  if (!albOwn() || i < 0) return;
  const a = S.D.album, on = a.cover_set && S.D.h[i] === a.cover;
  try {
    const r = await post("/api/albums/cover", { id: a.id, media: on ? null : S.D.id[i] });
    Object.assign(a, { cover: r.cover, cover_set: r.cover_set });
    ALB_LIST = null;
    albCoverPaint(i);
    toast(r.cover_set ? `Cover of “${a.name}” set` : `“${a.name}” uses its newest photo as the cover again`);
  } catch (e) { toast(`Couldn't set the cover: ${e.message}`); }
}

async function albSetSort(a, sort) {
  try {
    await post("/api/albums/sort", { id: a.id, sort });
    load();
  } catch (e) { toast(`Couldn't change the order: ${e.message}`); }
}

async function albMoveSelected(ids, toStart) {
  if (!albOwn() || !ids.length) return;
  const picked = new Set(ids), rest = S.D.id.filter(id => !picked.has(id)), mine = S.D.id.filter(id => picked.has(id));
  try {
    await post("/api/albums/order", { id: S.D.album.id, ids: toStart ? [...mine, ...rest] : [...rest, ...mine] });
    clearSel();
    load();
    toast(`Moved ${fmtN(mine.length)} to the ${toStart ? "start" : "end"}`);
  } catch (e) { toast(`Couldn't reorder: ${e.message}`); }
}

async function albRemoveSelected(ids) {
  const r = route();
  if (r.view !== "albums" || !r.albumId || !ids.length) return;
  if (albByPhoto(r.albumId)) {                        // Best of, people albums: those photos only
    try {
      const res = await post("/api/albums/remove", { id: r.albumId, ids });
      ALB_LIST = null;
      clearSel();
      await reloadView();
      toast(`Removed ${fmtN(res.removed)} from “${res.name}”`, "Undo", async () => {
        await post("/api/albums/restore", { id: r.albumId, undo: res.undo });
        ALB_LIST = null;
        load();
      });
    } catch (e) {
      toast(`Couldn't remove: ${e.message}`);
    }
    return;
  }
  if (typeof r.albumId === "string") {                // a Smart (occasion) album: "Not this" for those photos' folders
    try {
      const res = await post("/api/albums/remove", { id: r.albumId, ids });
      ALB_LIST = null;
      clearSel();
      await reloadView();
      toast(`${fmtN(res.removed)} day${res.removed === 1 ? "" : "s"} taken out of “${res.name}”`, "Undo", async () => {
        await post("/api/albums/restore", { undo: res.undo });
        ALB_LIST = null;
        load();
      });
    } catch (e) {
      toast(`Couldn't remove: ${e.message}`);
    }
    return;
  }
  try {
    const res = await post("/api/albums/remove", { id: r.albumId, ids });
    ALB_LIST = null;
    clearSel();
    await reloadView();                                 // in place: the grid closes up, the scroll position stays
    toast(`Removed ${fmtN(res.removed)} from “${res.name}”`, "Undo", async () => {
      await post("/api/albums/add", { id: r.albumId, ids });
      ALB_LIST = null;
      load();
    });
  } catch (e) {
    toast(`Couldn't remove from album: ${e.message}`);
  }
}

// The viewer: this photo into an album (desktop button; the phone's Options sheet clicks the same button).
LB.el.addEventListener("click", e => { if (e.target.closest("[data-act=albumadd]") && LB.i >= 0) openAlbPicker([S.D.id[LB.i]]); });

/* ---------- album picker modal ---------- */
const ALBP = { el: $("#albpicker"), ids: [], items: [], active: 0 };
const albQ = $(".pk-q", ALBP.el);
const albListEl = $(".pk-list", ALBP.el);
const albDialogOpen = () => !ALBP.el.hidden;

async function openAlbPicker(ids) {
  if (!ids.length) return;
  ALBP.ids = ids;
  await loadAlbums(true);
  albQ.value = "";
  buildAlbPicker();
  ALBP.el.hidden = false;
  albQ.focus();
}

function closeAlbPicker() {
  ALBP.el.hidden = true;
}

function buildAlbPicker() {
  const q = albQ.value.trim();
  const ql = q.toLowerCase();
  const r = route();
  const curId = r.view === "albums" ? r.albumId : null;
  const list = (ALB_LIST || []).filter(a => !a.auto && (!ql || a.name.toLowerCase().includes(ql)));   // can't add to Smart Albums
  const items = [];
  for (const a of list) {
    items.push({ album: a, here: a.id === curId });
  }
  const exact = (ALB_LIST || []).some(a => a.name.toLowerCase() === ql);
  if (q && !exact) {
    items.push({ create: q });
  } else if (!q) {
    items.push({ promptCreate: true });
  }
  ALBP.items = items;
  ALBP.active = Math.max(0, items.findIndex(it => !it.here));
  albListEl.replaceChildren(...items.map((it, k) => {
    const b = el("button", `pk-it${k === ALBP.active ? " active" : ""}${it.create || it.promptCreate ? " create" : ""}`);
    b.type = "button";
    b.dataset.k = k;
    if (it.create) {
      b.append(el("span", null, `+ New album “${it.create}”`), el("em", null, `${fmtN(ALBP.ids.length)} selected`));
    } else if (it.promptCreate) {
      b.append(el("span", null, "+ New album…"), el("em", null, `${fmtN(ALBP.ids.length)} selected`));
    } else {
      b.disabled = it.here;
      b.append(
        el("span", null, it.album.name),
        el("em", null, it.here ? "current album" : `${fmtN(it.album.n)} items`)
      );
    }
    return b;
  }));
}

function markAlbActive() {
  for (const b of albListEl.children) b.classList.toggle("active", +b.dataset.k === ALBP.active);
  albListEl.children[ALBP.active]?.scrollIntoView({ block: "nearest" });
}

async function chooseAlb(k) {
  const it = ALBP.items[k];
  const ids = ALBP.ids;
  if (!it || it.here) return;
  closeAlbPicker();
  if (it.promptCreate) return albCreatePrompt(ids);
  if (it.create) {
    try {
      const res = await post("/api/albums/create", { name: it.create, ids });
      ALB_LIST = null;
      clearSel();
      toast(`Created “${res.name}” (${fmtN(res.added)} added)`, "Open", () => { location.hash = albHref(res.id); });
      if (S.view === "albums") load();
    } catch (e) {
      toast(`Couldn't create album: ${e.message}`);
    }
    return;
  }
  await albAddToExisting(it.album.id, it.album.name, ids);
}

albQ?.addEventListener("input", buildAlbPicker);
albListEl?.addEventListener("click", e => {
  const b = e.target.closest(".pk-it");
  if (b && !b.disabled) chooseAlb(+b.dataset.k);
});
ALBP.el?.addEventListener("click", e => { if (e.target === ALBP.el) closeAlbPicker(); });

document.addEventListener("keydown", e => {
  if (!ALBP.el || ALBP.el.hidden) return;
  if (e.key === "Escape") closeAlbPicker();
  else if (e.key === "ArrowDown") { ALBP.active = Math.min(ALBP.items.length - 1, ALBP.active + 1); markAlbActive(); }
  else if (e.key === "ArrowUp") { ALBP.active = Math.max(0, ALBP.active - 1); markAlbActive(); }
  else if (e.key === "Enter") { const b = albListEl.children[ALBP.active]; if (b && !b.disabled) chooseAlb(ALBP.active); }
  else return;
  e.preventDefault();
  e.stopImmediatePropagation();
}, true);
