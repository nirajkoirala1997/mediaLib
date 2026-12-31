"use strict";
/* Places (P2.1d): where photos were taken. A pan-and-zoom map (offline by default: the world outline in pl_world.js
   and GeoNames city dots; OpenStreetMap tiles only behind the "Map tiles" switch, D6) with clustered pins, then
   Country and City cards. Routes: #places, #places/<country>, #places/<country>/<city>, #places/@lat0,lat1,lon0,lon1
   (a map area). The photos of a city or an area use the standard grid and viewer.
   On the phone the map fills the screen above a strip of photos and shrinks as they scroll up (plPhone…).
   Globals: PL, plRoute, plFetch, plDrawPage, plLeave, plUp, plCount, plEmpty. Uses el, $, fmtN, span, pickCover, icon,
   load (photos.js) and PL_WORLD (pl_world.js). */

const PL = { sum: null, sumAt: 0, map: null };
const PL_TILE_KEY = "plTiles";                      // "1": OSM tiles on (this browser only)
const PL_CELL = 64;                                  // cluster cell, CSS px
const PL_MAX_Z = 18;                                 // deepest zoom (OSM's limit)
const PL_TILE = 256;

const plEnc = s => encodeURIComponent(s);
const plGuest = () => document.body.classList.contains("guest");
const plTilesOn = () => !plGuest() && localStorage.getItem(PL_TILE_KEY) === "1";

function plRoute(h) {
  // h: the hash without "#", decoded. null when it isn't a Places route.
  if (h !== "places" && !h.startsWith("places/")) return null;
  const rest = h.slice(7);
  if (rest.startsWith("@")) {
    const b = rest.slice(1).split(",").map(Number);
    if (b.length === 4 && b.every(Number.isFinite)) return { view: "places", area: b, folder: "PLC/@" };
    return { view: "places", folder: "PLC" };
  }
  const [country, city] = rest ? rest.split("/") : [];
  return { view: "places", country: country || null, city: city || null,
           folder: ["PLC", country, city].filter(Boolean).join("/") };
}
const plHref = (country, city) => "#places" + (country ? "/" + plEnc(country) : "") + (city ? "/" + plEnc(city) : "");

async function plSummary() {
  // /api/places carries an ETag: asking again costs a 304 when nothing changed.
  if (!PL.sum || Date.now() - PL.sumAt > 60000) {
    const res = await fetch("/api/places", { signal: vcTimeout(30000) });
    if (res.ok) { PL.sum = await res.json(); PL.sumAt = Date.now(); }
  }
  return PL.sum || { count: 0, countries: [], cities: [], points: { id: [], h: [], lat: [], lon: [], t: [] }, refs: [], geo: false };
}

async function plFetch(r) {
  const sum = await plSummary();
  let q = null;
  if (r.area) q = `min_lat=${r.area[0]}&max_lat=${r.area[1]}&min_lon=${r.area[2]}&max_lon=${r.area[3]}`;
  else if (r.country) q = `country=${plEnc(r.country)}` + (r.city ? `&city=${plEnc(r.city)}` : "");
  const items = q ? await (await fetch(`/api/places/items?${q}`, { signal: vcTimeout(30000) })).json() : NO_ITEMS();
  return Object.assign(items, { places: sum });
}

function plCount(r, D) {
  if (r.country || r.area) return `${fmtN(D.id.length)} items`;
  const n = D.places?.count || 0;
  return `${fmtN(n)} photo${n === 1 ? "" : "s"} with a place`;
}

function plEmpty(r, D) {
  if (r.country || r.area) return ["pin", "No photos here", "Zoom out, or try another place."];
  return D?.places?.geo === false
    ? ["pin", "No place names", "Places needs the GeoNames data. Run setup again to download it; your photos aren't touched."]
    : ["pin", "No places yet", "Photos with a location show up here once the library has indexed them."];
}

function plUp() {
  const r = route();
  if (r.city) { location.hash = plHref(r.country); return true; }
  if (r.country || r.area) { location.hash = "#places"; return true; }
  return false;
}

/* ---------- the page: crumbs, map, cards ---------- */

function plDrawPage(r, D) {
  const crumbs = $("#fold .crumbs"), bar = $("#fold .orgbar"), info = $("#fold .pinfo"), cards = $("#fold .cards");
  $("#fold").querySelector(".here")?.remove();
  bar.hidden = true;
  info.hidden = true;
  const sum = D.places || {};
  const home = el("a", null, "Places");
  home.href = "#places";
  const trail = [home];
  if (r.country) {
    const c = el("a", null, r.country);
    c.href = plHref(r.country);
    trail.push(el("i", null, "›"), r.city ? c : el("span", null, r.country));
    if (r.city) trail.push(el("i", null, "›"), el("span", null, r.city));
  } else if (r.area) trail.push(el("i", null, "›"), el("span", null, "This area"));
  crumbs.replaceChildren(...(r.country || r.area ? trail : [el("span", null, "Places")]));
  plLeave();
  if (!sum.count) { cards.replaceChildren(); return; }

  const wrap = plMapEl(r, sum);
  const list = !r.country && !r.area ? sum.countries.map(c => plCard(c, plHref(c.country), c.country, `country:${c.country}`))
    : r.country && !r.city ? sum.cities.filter(c => c.country === r.country)
        .map(c => plCard(c, plHref(c.country, c.city), c.city, `city:${c.country}/${c.state}/${c.city}`, c.state))
    : [];
  const phone = document.body.classList.contains("mobile");
  const rows = phone ? [] : [wrap];
  if (list.length) rows.push(el("h2", "albums-h", r.country ? "Cities" : "Countries"), ...list);
  if (!r.country && !r.area && sum.cities.length) {
    rows.push(el("h2", "albums-h", "Cities"),
      ...sum.cities.slice(0, 24).map(c => plCard(c, plHref(c.country, c.city), c.city, `city:${c.country}/${c.state}/${c.city}`, c.country)));
  }
  cards.replaceChildren(...rows);
  if (phone) plPhoneMap(wrap);
  plMapStart(wrap, r, sum);
}

function plCard(c, href, name, key, sub) {
  const a = el("a", "fcard"), cv = el("div", "cv");
  a.href = href;
  const h = pickCover(key, c.pool, c.cover);
  if (h) {
    const img = el("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.alt = "";
    img.src = `/thumb/${h}.webp`;
    cv.append(img);
  }
  a.append(cv, el("b", null, name), el("small", null, [sub, `${fmtN(c.count)} item${c.count === 1 ? "" : "s"}`, span(c)].filter(Boolean).join(" · ")));
  return a;
}

function plMapEl(r, sum) {
  const wrap = el("div", "pl-map");
  const cv = el("canvas", "pl-canvas");
  cv.setAttribute("role", "img");
  cv.setAttribute("aria-label", "Map of where your photos were taken. Drag to move, scroll or pinch to zoom, click a pin to open its photos.");
  const tools = el("div", "pl-tools");
  const area = el("button", "mx-btn small", "Search this area");
  area.type = "button";
  area.onclick = () => {
    const b = plBounds();
    if (b) location.hash = `#places/@${b.map(x => x.toFixed(4)).join(",")}`;
  };
  const zin = el("button", "mx-btn small pl-z", "+"), zout = el("button", "mx-btn small pl-z", "−");
  zin.type = zout.type = "button";
  zin.setAttribute("aria-label", "Zoom in");
  zout.setAttribute("aria-label", "Zoom out");
  zin.onclick = () => plZoomBy(2);
  zout.onclick = () => plZoomBy(0.5);
  tools.append(zout, zin, area);
  if (!plGuest()) {                                  // D6: no tiles toggle on Guest phones
    const lab = el("label", "pl-tiles"), box = el("input");
    box.type = "checkbox";
    box.checked = plTilesOn();
    box.onchange = () => { localStorage.setItem(PL_TILE_KEY, box.checked ? "1" : "0"); plDraw(); };
    lab.title = "Show OpenStreetMap under the pins. Off: the map works offline and nothing leaves this computer.";
    lab.append(box, el("span", null, "Map tiles"));
    tools.append(lab);
  }
  const attr = el("div", "pl-attr");
  attr.innerHTML = '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors';
  wrap.append(cv, tools, attr);
  return wrap;
}

/* ---------- the phone's map: big, small while the photos scroll, big again ----------
   The map is a sticky child of the scroller, `big` px tall, whose sticky top is negative: scrolling slides it up until
   its last `small` px stay on screen, so the browser does the shrinking and the layout never changes. The canvas moves
   down by half of what is hidden, which keeps the map's middle in the middle.
   Touching the small map far down the photos slides it over them (`over`), so the place in the photos is kept. */
const PLP = { wrap: null, big: 0, small: 0, over: false, last: 0, dir: 0, touch: false, idle: 0, anim: 0, wired: false };
const PL_PEEK = 140;                                 // the strip of photos under the big map, px
const PL_GROW_MS = 420;
const plpRange = () => PLP.big - PLP.small;

function plLeave() {
  PLP.wrap?.remove();
  PLP.wrap = null;
  PLP.over = false;
  clearTimeout(PLP.idle);
}

function plPhoneMap(wrap) {
  const grip = el("button", "pl-grip");
  grip.type = "button";
  grip.onclick = () => {
    if (plPhoneGrow()) return;
    if (PLP.over) plPhoneOver(false);
    else plPhoneTo(plpRange());
  };
  wrap.append(grip);
  PLP.wrap = wrap;
  PLP.last = PLP.dir = 0;
  scroller.prepend(wrap);
  plPhoneSize();
  if (PLP.wired) return;
  PLP.wired = true;
  new ResizeObserver(plPhoneSize).observe(scroller);
  scroller.addEventListener("scroll", plPhoneScroll, { passive: true });
  scroller.addEventListener("touchstart", () => { PLP.touch = true; clearTimeout(PLP.idle); }, { passive: true });
  for (const ev of ["touchend", "touchcancel"]) scroller.addEventListener(ev, e => {
    if (e.touches.length) return;
    PLP.touch = false;
    plPhoneIdle();
  }, { passive: true });
}

function plPhoneSize() {
  const h = scroller.clientHeight;
  if (!PLP.wrap || !h) return;
  PLP.small = Math.round(Math.min(Math.max(240, Math.min(420, innerWidth * 0.58)), h * 0.45));
  PLP.big = Math.max(PLP.small, h - Math.round(Math.min(PL_PEEK, h * 0.22)));   // sideways: a thinner strip
  PLP.wrap.style.height = `${PLP.big}px`;
  PLP.wrap.style.top = `${-plpRange()}px`;
  document.body.style.setProperty("--pl-small", `${PLP.small}px`);
  plPhonePlace();
}

function plPhonePlace(animate) {
  const w = PLP.wrap;
  if (animate && !reduceMotion.matches) {
    w.classList.add("pl-anim");
    clearTimeout(PLP.anim);
    PLP.anim = setTimeout(() => w.classList.remove("pl-anim"), PL_GROW_MS + 40);
  }
  const up = Math.max(0, Math.min(plpRange(), scroller.scrollTop));      // px of the map above the screen's top
  w.style.transform = PLP.over ? `translateY(${up}px)` : "";
  w.querySelector("canvas").style.transform = PLP.over ? "" : `translateY(${up / 2}px)`;
  const big = PLP.over || up < plpRange() / 2;
  w.querySelector(".pl-grip").setAttribute("aria-label", big ? "Show the photos" : "Show the big map");
}

function plPhoneScroll() {
  if (!PLP.wrap) return;
  const y = scroller.scrollTop, d = y - PLP.last;
  PLP.last = y;
  if (d) PLP.dir = Math.sign(d);
  if (PLP.over && (d > 0 || y <= 0)) plPhoneOver(false);                 // on to the photos: small again
  else plPhonePlace();
  plPhoneIdle();
}

function plPhoneOver(on) {
  PLP.over = on;
  plPhonePlace(true);
}

const plPhoneTo = top => scroller.scrollTo({ top, behavior: reduceMotion.matches ? "auto" : "smooth" });

// Small (or part-way) → big. False when it already is big, or on the desktop.
function plPhoneGrow() {
  const y = scroller.scrollTop;
  if (!PLP.wrap || PLP.over || plpRange() < 1 || y < 2) return false;
  if (y > plpRange() + 8) { PLP.last = y; plPhoneOver(true); }
  else plPhoneTo(0);
  return true;
}

// Let go part-way: finish in the direction of the swipe, so the map never rests half-sized.
function plPhoneIdle() {
  clearTimeout(PLP.idle);
  if (!PLP.wrap || PLP.touch) return;
  PLP.idle = setTimeout(() => {
    const y = scroller.scrollTop;
    if (!PLP.wrap || PLP.over || PLP.touch || y < 2 || y > plpRange() - 2) return;
    plPhoneTo(PLP.dir < 0 ? 0 : plpRange());
  }, 140);
}

/* ---------- map: Web Mercator, world units 0..1 ---------- */

const plX = lon => (lon + 180) / 360;
const plY = lat => {
  const s = Math.sin(Math.max(-85, Math.min(85, lat)) * Math.PI / 180);
  return 0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI);
};
const plLon = x => x * 360 - 180;
const plLat = y => Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) * 180 / Math.PI;
const plWrap = lon => ((lon + 540) % 360 + 360) % 360 - 180;

function plCss(name, fallback) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

function plMapStart(wrap, r, sum) {
  PL.map?.ro?.disconnect();
  const cv = wrap.querySelector("canvas");
  const P = sum.points;
  const n = P.id.length;
  const xs = new Float64Array(n), ys = new Float64Array(n), keep = new Uint8Array(n);
  let inCountry = null;
  if (r.country) {                                   // the country's (or city's) own points frame the view
    const ids = new Set();
    for (const c of sum.cities) if (c.country === r.country && (!r.city || c.city === r.city)) ids.add(c);
    inCountry = ids;
  }
  for (let i = 0; i < n; i++) { xs[i] = plX(P.lon[i]); ys[i] = plY(P.lat[i]); keep[i] = 1; }
  PL.map = { cv, wrap, P, xs, ys, keep, sum, r, cx: 0.5, cy: 0.5, z: 1, imgs: new Map(), tiles: new Map(), clusters: [], raf: 0 };
  plFit(r, sum, inCountry);
  const ro = new ResizeObserver(() => plDraw());
  ro.observe(wrap);
  PL.map.ro = ro;
  plGestures(cv);
  plDraw();
}

function plFit(r, sum, cities) {
  const M = PL.map;
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  const take = (lat, lon) => {
    const x = plX(lon), y = plY(lat);
    x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
  };
  if (r.area) { take(r.area[0], r.area[2]); take(r.area[1], r.area[3]); }
  else if (cities?.size) for (const c of cities) take(c.lat, c.lon);
  else if (r.country) for (const c of sum.countries.filter(c => c.country === r.country)) take(c.lat, c.lon);
  else for (let i = 0; i < M.xs.length; i++) { x0 = Math.min(x0, M.xs[i]); x1 = Math.max(x1, M.xs[i]); y0 = Math.min(y0, M.ys[i]); y1 = Math.max(y1, M.ys[i]); }
  if (!Number.isFinite(x0)) { M.cx = 0.5; M.cy = 0.45; M.z = 1; return; }
  if (x1 - x0 < 1e-9 && y1 - y0 < 1e-9 && !r.area) {   // one spot: a city, or a country known only by its centre
    M.cx = x0; M.cy = y0; M.z = r.city ? 11 : 5; return;
  }
  M.cx = (x0 + x1) / 2;
  M.cy = (y0 + y1) / 2;
  const w = M.cv.clientWidth || 600, h = M.cv.clientHeight || 360;
  const span = Math.max((x1 - x0) / (w / PL_TILE), (y1 - y0) / (h / PL_TILE), 1e-6);
  // world size in px = PL_TILE * 2^z; fit the box with a margin, never past city level for a single spot
  M.z = Math.max(0, Math.min(r.area ? 16 : r.city || cities?.size === 1 ? 11 : 14, Math.log2(0.7 / span)));
}

const plScale = () => PL_TILE * 2 ** PL.map.z;     // world (0..1) → CSS px
function plToScreen(x, y) {
  const M = PL.map, s = plScale(), w = M.cv.clientWidth, h = M.cv.clientHeight;
  return [(x - M.cx) * s + w / 2, (y - M.cy) * s + h / 2];
}
function plToWorld(px, py) {
  const M = PL.map, s = plScale(), w = M.cv.clientWidth, h = M.cv.clientHeight;
  return [(px - w / 2) / s + M.cx, (py - h / 2) / s + M.cy];
}
function plBounds() {
  const M = PL.map;
  if (!M) return null;
  const [x0, y0] = plToWorld(0, 0), [x1, y1] = plToWorld(M.cv.clientWidth, M.cv.clientHeight);
  // The world repeats sideways: wrap both edges; lon0 > lon1 is a box across the 180° line (the server handles it).
  const [lon0, lon1] = x1 - x0 >= 1 ? [-180, 180] : [plWrap(plLon(x0)), plWrap(plLon(x1))];
  return [plLat(Math.min(1, y1)), plLat(Math.max(0, y0)), lon0, lon1];
}
function plZoomAt(f, px, py) {
  const M = PL.map;
  const [wx, wy] = plToWorld(px, py);
  M.z = Math.max(0, Math.min(PL_MAX_Z, M.z + Math.log2(f)));
  const s = plScale(), w = M.cv.clientWidth, h = M.cv.clientHeight;
  M.cx = wx - (px - w / 2) / s;
  M.cy = wy - (py - h / 2) / s;
  plClamp();
  plDraw();
}
function plZoomBy(f) {
  const M = PL.map;
  if (M) plZoomAt(f, M.cv.clientWidth / 2, M.cv.clientHeight / 2);
}
function plClamp() {
  const M = PL.map;
  M.cy = Math.max(0, Math.min(1, M.cy));
  M.cx = ((M.cx % 1) + 1) % 1 || M.cx;              // the world wraps sideways
}

function plGestures(cv) {
  const pts = new Map();
  let moved = 0, pinch = null, grew = false;           // grew: this touch enlarged the phone's small map
  cv.addEventListener("wheel", e => {
    e.preventDefault();
    const r = cv.getBoundingClientRect();
    plZoomAt(Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.002)), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  cv.addEventListener("pointerdown", e => {
    cv.setPointerCapture(e.pointerId);
    pts.set(e.pointerId, [e.clientX, e.clientY]);
    moved = 0;
    if (pts.size === 1) grew = plPhoneGrow();
    if (pts.size === 2) {
      const [a, b] = [...pts.values()];
      pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]) };
    }
  });
  cv.addEventListener("pointermove", e => {
    const p = pts.get(e.pointerId);
    if (!p) return;
    const M = PL.map, s = plScale();
    if (pts.size === 1) {
      M.cx -= (e.clientX - p[0]) / s;
      M.cy -= (e.clientY - p[1]) / s;
      moved += Math.abs(e.clientX - p[0]) + Math.abs(e.clientY - p[1]);
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      plClamp();
      plDraw();
    } else if (pts.size === 2 && pinch) {
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      const [a, b] = [...pts.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      const r = cv.getBoundingClientRect();
      plZoomAt(d / pinch.d, (a[0] + b[0]) / 2 - r.left, (a[1] + b[1]) / 2 - r.top);
      pinch.d = d;
      moved = 99;
    }
  });
  const up = e => {
    const was = pts.size;
    pts.delete(e.pointerId);
    if (pts.size < 2) pinch = null;
    if (was === 1 && moved < 6 && !grew && e.type === "pointerup") {
      const r = cv.getBoundingClientRect();
      plClick(e.clientX - r.left, e.clientY - r.top);
    }
  };
  cv.addEventListener("pointerup", up);
  cv.addEventListener("pointercancel", up);
}

function plClick(px, py) {
  // Opens the pin's own area: its photos in the grid, and the map closer in, where the pin splits into smaller ones.
  const M = PL.map;
  const c = [...M.clusters].reverse().find(c => Math.hypot(c.sx - px, c.sy - py) <= c.r);   // the pin drawn on top
  if (!c) return;
  const pad = 0.00001;                               // degrees (~1 m): points are rounded to 5 decimals
  const b = [plLat(c.y1) - pad, plLat(c.y0) + pad, plWrap(plLon(c.x0) - pad), plWrap(plLon(c.x1) + pad)];
  location.hash = `#places/@${b.map(x => x.toFixed(5)).join(",")}`;
}

function plDraw() {
  const M = PL.map;
  if (!M || M.raf) return;
  M.raf = requestAnimationFrame(() => { M.raf = 0; plPaint(); });
}

function plPaint() {
  const M = PL.map, cv = M.cv;
  if (!cv.isConnected) { M.ro?.disconnect(); return; }
  const dpr = devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  if (!w || !h) return;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const sea = plCss("--paper", "#121215"), land = plCss("--surface", "#1b1b20"), line = plCss("--border", "#303038");
  const ink = plCss("--ink-2", "#c6c6ce"), faint = plCss("--faint", "#8e8e99"), acc = plCss("--accent", "#82a9ff");
  g.fillStyle = sea;
  g.fillRect(0, 0, w, h);
  const s = plScale();
  const tiles = plTilesOn();
  M.wrap.classList.toggle("tiles", tiles);
  if (tiles) plPaintTiles(g, w, h);
  else plPaintWorld(g, s, w, h, land, line);
  plPaintRefs(g, s, w, h, faint);
  plPaintPins(g, s, w, h, ink, acc, sea);
}

function plOffsets(s, w) {
  // The world repeats sideways: which copies (−1, 0, +1 world widths) are on screen.
  const out = [];
  for (const k of [-1, 0, 1]) {
    const left = (k - PL.map.cx) * s + w / 2;
    if (left < w && left + s > 0) out.push(k);
  }
  return out;
}

function plPaintWorld(g, s, w, h, land, line) {
  const M = PL.map;
  g.fillStyle = land;
  g.strokeStyle = line;
  g.lineWidth = 0.75;
  g.lineJoin = "round";
  for (const k of plOffsets(s, w)) {
    g.beginPath();
    for (const ring of PL_WORLD) {
      for (let i = 0; i < ring.length; i += 2) {
        const x = (plX(ring[i] / 10) + k - M.cx) * s + w / 2, y = (plY(ring[i + 1] / 10) - M.cy) * s + h / 2;
        if (i) g.lineTo(x, y); else g.moveTo(x, y);
      }
      g.closePath();
    }
    g.fill();
    g.stroke();
  }
}

function plPaintTiles(g, w, h) {
  // Only the tiles on screen, at the current zoom; no prefetching (OSM tile usage policy, D6).
  const M = PL.map, z = Math.max(0, Math.min(PL_MAX_Z, Math.round(M.z))), n = 2 ** z;
  const s = plScale(), ts = s / n;
  const [wx0, wy0] = plToWorld(0, 0), [wx1, wy1] = plToWorld(w, h);
  const tx0 = Math.floor(wx0 * n), tx1 = Math.floor(wx1 * n), ty0 = Math.max(0, Math.floor(wy0 * n)), ty1 = Math.min(n - 1, Math.floor(wy1 * n));
  for (let ty = ty0; ty <= ty1; ty++) {
    for (let tx = tx0; tx <= tx1; tx++) {
      const x = ((tx % n) + n) % n, key = `${z}/${x}/${ty}`;
      let im = M.tiles.get(key);
      if (!im) {
        im = new Image();
        im.onload = () => plDraw();
        im.referrerPolicy = "strict-origin-when-cross-origin";
        im.src = `https://tile.openstreetmap.org/${key}.png`;
        M.tiles.set(key, im);
        if (M.tiles.size > 300) M.tiles.delete(M.tiles.keys().next().value);
      }
      if (im.complete && im.naturalWidth) {
        const [sx, sy] = plToScreen(tx / n, ty / n);
        g.drawImage(im, sx, sy, ts + 0.5, ts + 0.5);
      }
    }
  }
}

function plPaintRefs(g, s, w, h, faint) {
  // GeoNames cities as reference dots; names once zoomed in enough to have room.
  const M = PL.map, refs = M.sum.refs || [];
  const minPop = M.z < 3 ? 5e6 : M.z < 5 ? 1e6 : M.z < 7 ? 3e5 : 0;
  g.fillStyle = faint;
  g.font = "11px system-ui, sans-serif";
  g.textBaseline = "middle";
  const placed = [];
  for (const [name, lat, lon, pop] of refs) {
    if (pop < minPop) continue;
    for (const k of plOffsets(s, w)) {
      const x = (plX(lon) + k - M.cx) * s + w / 2, y = (plY(lat) - M.cy) * s + h / 2;
      if (x < -20 || y < -20 || x > w + 20 || y > h + 20) continue;
      g.beginPath();
      g.arc(x, y, 1.75, 0, 2 * Math.PI);
      g.fill();
      if (M.z >= 4 && !placed.some(([px, py]) => Math.abs(px - x) < 70 && Math.abs(py - y) < 14)) {
        g.fillText(name, x + 5, y);
        placed.push([x, y]);
      }
    }
  }
}

function plThumb(hash) {
  const M = PL.map;
  let im = M.imgs.get(hash);
  if (!im) {
    im = new Image();
    im.onload = () => plDraw();
    im.src = `/thumb/${hash}.webp`;
    M.imgs.set(hash, im);
  }
  return im.complete && im.naturalWidth ? im : null;
}

function plPaintPins(g, s, w, h, ink, acc, sea) {
  const M = PL.map, P = M.P, cells = new Map();
  const offs = plOffsets(s, w);
  for (let i = 0; i < M.xs.length; i++) {
    for (const k of offs) {
      const x = (M.xs[i] + k - M.cx) * s + w / 2, y = (M.ys[i] - M.cy) * s + h / 2;
      if (x < -PL_CELL || y < -PL_CELL || x > w + PL_CELL || y > h + PL_CELL) continue;
      const key = Math.floor(x / PL_CELL) + ":" + Math.floor(y / PL_CELL);
      let c = cells.get(key);
      if (!c) cells.set(key, c = { n: 0, sx: 0, sy: 0, first: i, x0: Infinity, x1: -Infinity, y0: Infinity, y1: -Infinity });
      c.n++;
      c.sx += x;
      c.sy += y;
      const wx = M.xs[i] + k;
      c.x0 = Math.min(c.x0, wx); c.x1 = Math.max(c.x1, wx); c.y0 = Math.min(c.y0, M.ys[i]); c.y1 = Math.max(c.y1, M.ys[i]);
    }
  }
  M.clusters = [];
  g.font = "600 11px system-ui, sans-serif";
  g.textAlign = "center";
  g.textBaseline = "middle";
  for (const c of [...cells.values()].sort((a, b) => a.n - b.n)) {
    const x = c.sx / c.n, y = c.sy / c.n, r = c.n > 999 ? 24 : c.n > 99 ? 21 : c.n > 1 ? 18 : 15;
    g.save();
    g.beginPath();
    g.arc(x, y, r + 2, 0, 2 * Math.PI);
    g.fillStyle = acc;
    g.fill();
    g.beginPath();
    g.arc(x, y, r, 0, 2 * Math.PI);
    g.fillStyle = sea;
    g.fill();
    const im = plThumb(P.h[c.first]);
    if (im) {
      g.clip();
      const side = Math.min(im.naturalWidth, im.naturalHeight);
      g.drawImage(im, (im.naturalWidth - side) / 2, (im.naturalHeight - side) / 2, side, side, x - r, y - r, 2 * r, 2 * r);
    }
    g.restore();
    if (c.n > 1) {
      const label = c.n > 9999 ? `${Math.round(c.n / 1000)}k` : fmtN(c.n);
      const tw = Math.max(18, g.measureText(label).width + 10);
      g.fillStyle = acc;
      g.beginPath();
      g.roundRect(x + r * 0.45, y - r - 4, tw, 16, 8);
      g.fill();
      g.fillStyle = sea;
      g.fillText(label, x + r * 0.45 + tw / 2, y - r + 4);
    }
    M.clusters.push({ sx: x, sy: y, r: r + 4, n: c.n, x0: c.x0, x1: c.x1, y0: c.y0, y1: c.y1 });
  }
  g.textAlign = "start";
}

/* ---------- trip route on #memories/<id> (P2.1e): a small, still map of the stops in time order ---------- */

function plTrip(stops) {
  const box = el("details", "pl-trip");
  box.open = localStorage.getItem("plTripOpen") !== "0";
  box.ontoggle = () => { localStorage.setItem("plTripOpen", box.open ? "1" : "0"); if (box.open) paint(); };
  const sum = el("summary", null, `Route · ${stops.length} stops`);
  const cv = el("canvas", "pl-trip-map");
  cv.setAttribute("role", "img");
  cv.setAttribute("aria-label", "Route: " + stops.map(s => s.place || "?").join(" → "));
  const list = el("ol", "pl-trip-list");
  for (const s of stops) list.append(el("li", null, `${s.place || "Somewhere"} · ${fmtN(s.count)}`));
  box.append(sum, cv, list);
  const paint = () => {
    const w = cv.clientWidth, h = cv.clientHeight;
    if (!w || !h) return;
    const dpr = devicePixelRatio || 1;
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
    const g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const xs = stops.map(s => plX(s.lon)), ys = stops.map(s => plY(s.lat));
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    // fit the stops with a margin; a short hop still shows its surroundings (never closer than ~city level)
    const s = Math.min((w - 48) / Math.max(x1 - x0, 1e-4), (h - 40) / Math.max(y1 - y0, 1e-4), PL_TILE * 2 ** 12);
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    const P = (x, y) => [(x - cx) * s + w / 2, (y - cy) * s + h / 2];
    g.fillStyle = plCss("--paper", "#121215");
    g.fillRect(0, 0, w, h);
    g.fillStyle = plCss("--surface", "#1b1b20");
    g.strokeStyle = plCss("--border", "#303038");
    g.lineWidth = 0.75;
    g.beginPath();
    for (const ring of PL_WORLD) {
      for (let i = 0; i < ring.length; i += 2) {
        const [x, y] = P(plX(ring[i] / 10), plY(ring[i + 1] / 10));
        if (i) g.lineTo(x, y); else g.moveTo(x, y);
      }
      g.closePath();
    }
    g.fill();
    g.stroke();
    const acc = plCss("--accent", "#82a9ff"), paper = plCss("--paper", "#121215");
    g.strokeStyle = acc;
    g.lineWidth = 2.5;
    g.lineJoin = g.lineCap = "round";
    g.beginPath();
    stops.forEach((st, i) => { const [x, y] = P(xs[i], ys[i]); if (i) g.lineTo(x, y); else g.moveTo(x, y); });
    g.stroke();
    g.font = "600 10px system-ui, sans-serif";
    g.textAlign = "center";
    g.textBaseline = "middle";
    stops.forEach((st, i) => {
      const [x, y] = P(xs[i], ys[i]);
      g.fillStyle = acc;
      g.beginPath();
      g.arc(x, y, 8, 0, 2 * Math.PI);
      g.fill();
      g.fillStyle = paper;
      g.fillText(String(i + 1), x, y + 0.5);
    });
  };
  new ResizeObserver(() => box.open && paint()).observe(cv);
  return box;
}
