"use strict";
/* Smart Albums: the albums mediaLib makes by itself (API field `auto: true`). One config map drives how each kind
   looks (label, icon, accent, cover strategy) and, for kinds the server doesn't make yet, a clean place to add a
   generator. Globals: SMART_TYPES, smartType, smartCard, smartSection, albSection. Uses el, fmtN, span (photos.js), icon (icons.js). */

// path data for 24×24 line icons (1.75 stroke, currentColor), like icons.js
const SMART_ICON = {
  sparkle: "M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z M18.5 15.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z",
  sun: "M12 7.5a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9z M12 2.5v2 M12 19.5v2 M2.5 12h2 M19.5 12h2 M5.3 5.3l1.4 1.4 M17.3 17.3l1.4 1.4 M5.3 18.7l1.4-1.4 M17.3 6.7l1.4-1.4",
  heart: "M12 20s-7.5-4.6-7.5-10A4.3 4.3 0 0 1 12 7.4 4.3 4.3 0 0 1 19.5 10c0 5.4-7.5 10-7.5 10z",
  pin: "M12 21s-6.5-6-6.5-11a6.5 6.5 0 0 1 13 0c0 5-6.5 11-6.5 11z M12 7.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z",
  mountain: "M3 19.5 9.5 8l4 7 2-3.5 5.5 8z M8 10.5l1.5 1.5 1.5-1.5",
  gem: "M6.5 4.5h11l3.5 5-9 10-9-10z M3 9.5h18 M9.5 4.5 12 9.5l2.5-5 M12 9.5v10",
  lamp: "M12 3c2 3 4.5 4.5 4.5 8a4.5 4.5 0 0 1-9 0c0-3.5 2.5-5 4.5-8z M9 20.5h6",
  cake: "M4.5 20.5v-7a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v7z M4.5 15.5c2.5 1.5 4.5-1 7.5 0s5 1.5 7.5 0 M12 11.5v-4 M12 5.5v-.5",
  clock: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17z M12 7.5V12l3 2",
  leaf: "M5 19c0-8 5-13 14-14-1 9-6 14-14 14z M5 19l7-7",
  moon: "M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z",
  stack: "M12 4.5l8.5 4.5-8.5 4.5L3.5 9z M3.5 13l8.5 4.5 8.5-4.5",
};
function smartIcon(name) {
  const NS = "http://www.w3.org/2000/svg", s = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("class", "ic");
  s.setAttribute("aria-hidden", "true");
  p.setAttribute("d", SMART_ICON[name] || SMART_ICON.sparkle);
  s.append(p);
  return s;
}

/* type → how it looks. group: which section (and filter chip) it lives in. match(a): does a card from /api/albums belong.
   cover: "stack" (fanned 3 photos) | "single" (utility, muted).
   generator: null = made by the server today; a string names the server module a future one would live in. */
const SMART_TYPES = {
  year:     { label: "Year",        group: "years",   icon: "sun",      accent: "#f5b942", cover: "stack",
              match: a => a.best, generator: null },
  people:   { label: "People",      group: "people",  icon: "heart",    accent: "#ff7a9c", cover: "stack",
              match: a => a.people && a.id !== "gems", generator: null },
  moment:   { label: "Moments",     group: "moments", icon: "gem",      accent: "#a78bfa", cover: "stack",
              match: a => a.id === "gems", generator: null },
  festival: { label: "Festival",    group: "moments", icon: "lamp",     accent: "#ff9157", cover: "stack",
              match: a => a.occasion === "festival", generator: null },
  trip:     { label: "Outing",      group: "outings",  icon: "mountain", accent: "#5bc0ff", cover: "stack",
              match: a => a.occasion === "outing", generator: null },
  life:     { label: "Celebration", group: "moments", icon: "cake",     accent: "#c084fc", cover: "stack",
              match: a => a.occasion === "life", generator: null },
  place:    { label: "Place",       group: "places",  icon: "pin",      accent: "#2dd4bf", cover: "stack",  generator: null },
  // Season, night, utility: library_albums.py. On this day is not made yet: a generator only has to return
  // cards with `smart: "<type>"`.
  onthisday:{ label: "On this day", group: "moments", icon: "clock",    accent: "#a78bfa", cover: "stack",  generator: "memories.py" },
  season:   { label: "Season",      group: "moments", icon: "leaf",     accent: "#4ade80", cover: "stack",  generator: null },
  night:    { label: "Night shots", group: "moments", icon: "moon",     accent: "#818cf8", cover: "stack",  generator: null },
  utility:  { label: "Library",     group: "utility", icon: "stack",    accent: "#9aa0ab", cover: "single", generator: null },
  other:    { label: "Smart",       group: "moments", icon: "sparkle",  accent: "#82a9ff", cover: "stack",  match: () => true, generator: null },
};
// filter chip, then (for the page) section heading, icon, accent and order; a section without `sort` keeps the server's order
const smartNewest = (a, b) => (b.t1 || 0) - (a.t1 || 0);
const SMART_MOMENTS = ["moment", "festival", "life", "onthisday", "season", "night", "other"];      // order of the kinds in Moments
const SMART_GROUPS = [
  { id: "years",   chip: "Years",   title: "Best of years", icon: "sun",      accent: "#f5b942" },
  { id: "people",  chip: "People",  title: "People",        icon: "heart",    accent: "#ff7a9c" },
  { id: "outings", chip: "Outings", title: "Outings",       icon: "mountain", accent: "#5bc0ff", sort: smartNewest },
  { id: "places",  chip: "Places",  title: "Places",        icon: "pin",      accent: "#2dd4bf", sort: (a, b) => b.n - a.n },
  { id: "moments", chip: "Moments", title: "Moments",       icon: "gem",      accent: "#a78bfa", kinds: true,      // mixed: cards say which
    sort: (a, b) => SMART_MOMENTS.indexOf(smartType(a)) - SMART_MOMENTS.indexOf(smartType(b)) || smartNewest(a, b) },
  { id: "utility", chip: "Library", title: "Library",       icon: "stack",    accent: "#9aa0ab" },
];

function smartType(a) {
  if (a.smart && SMART_TYPES[a.smart]) return a.smart;
  return Object.keys(SMART_TYPES).find(k => SMART_TYPES[k].match?.(a)) || "other";
}

const smartReduce = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const smartThumb = h => `/thumb/${h}.webp`;

// Picked sets (Best of, the people albums) hold highlights; the rest hold everything that fits, videos too.
function smartMeta(a) {
  const one = a.best || a.people ? "highlight" : a.id === "lib-videos" ? "video" : "item";
  return `${fmtN(a.n)} ${one}${a.n === 1 ? "" : "s"}`;
}

function smartCard(a) {
  const k = smartType(a), T = SMART_TYPES[k];
  const card = el("a", `scard t-${k}${T.cover === "single" ? " muted" : ""}`);
  card.href = albHref(a.id);
  card.style.setProperty("--acc", T.accent);
  const when = span(a);
  card.setAttribute("aria-label", `Smart album: ${a.name}. ${T.label}. ${smartMeta(a)}${when ? `. ${when}` : ""}`);

  const stack = el("div", "sstack");
  const covers = (a.covers?.length ? a.covers : [a.cover]).filter(Boolean).slice(0, T.cover === "single" ? 1 : 3);
  // back to front: the cover photo is the top layer
  [...covers].reverse().forEach((h, i) => {
    const layer = el("div", `sl l${covers.length - 1 - i}`);
    const img = el("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.alt = "";
    img.width = img.height = 400;
    img.src = smartThumb(h);
    layer.append(img);
    stack.append(layer);
  });
  const top = stack.lastElementChild;                  // the cover layer (own name: a bare `top` is window.top)
  card.append(stack);

  const cap = el("div", "scap");
  const kind = el("span", "skind");
  kind.append(smartIcon(T.icon), el("span", null, T.label));
  cap.append(kind, el("b", null, a.name), el("small", null, smartMeta(a)));
  if (when) cap.append(el("small", "swhen", when));
  card.append(cap);

  // hover: Ken Burns through the album's covers on the top layer
  let timer = 0, k2 = 0;
  const img = top?.querySelector("img");
  const start = () => {
    card.classList.add("live");
    if (smartReduce() || covers.length < 2 || !img) return;
    clearInterval(timer);
    timer = setInterval(() => {
      k2 = (k2 + 1) % covers.length;
      img.classList.remove("kb");
      img.src = smartThumb(covers[k2]);
      void img.offsetWidth;
      img.classList.add("kb");
    }, 1800);
  };
  const stop = () => {
    card.classList.remove("live");
    clearInterval(timer);
    if (img && k2) { k2 = 0; img.src = smartThumb(covers[0]); }
    card.style.removeProperty("--px");
    card.style.removeProperty("--py");
  };
  card.addEventListener("pointerenter", start);
  card.addEventListener("pointerleave", stop);
  card.addEventListener("focus", start);
  card.addEventListener("blur", stop);
  card.addEventListener("pointermove", e => {           // parallax: the stack leans away from the pointer
    if (smartReduce()) return;
    const r = card.getBoundingClientRect();
    card.style.setProperty("--px", ((e.clientX - r.left) / r.width - 0.5).toFixed(3));
    card.style.setProperty("--py", ((e.clientY - r.top) / r.height - 0.5).toFixed(3));
  });
  return card;
}

/* One section of the Albums page: a heading with a count, then one row that scrolls sideways (arrows on a computer),
   or the full grid. `all`: the See all / Show less button's action; it hides while the whole row already fits.
   Where a row was scrolled to is kept (ALB_SCROLL), so coming back from an album finds it again. */
const ALB_SCROLL = {};
function albSection({ id, title, tag = "h3", ic, accent, kinds, cards, grid, all, extra }) {
  const sec = el("section", `asec${kinds ? " kinds" : ""}`);
  sec.dataset.sec = id;
  if (accent) sec.style.setProperty("--acc", accent);
  const head = el("div", "asec-head"), h = el(tag, "asec-h", title);
  h.id = `asec-${id}`;
  if (ic) h.prepend(smartIcon(ic));
  sec.setAttribute("aria-labelledby", h.id);
  const acts = el("div", "asec-acts"), box = el("div", grid ? "smart-grid" : "asec-row");
  box.append(...cards);
  head.append(h, el("span", "asec-n", fmtN(cards.length)), acts);
  sec.append(head, box);
  const more = el("button", "asec-all", grid ? "Show less" : "See all");
  more.type = "button";
  more.setAttribute("aria-label", `${more.textContent}: ${title}`);
  more.onclick = all;
  acts.append(more);
  if (!grid) {
    const arrow = (name, label, dir) => {
      const b = el("button", "asec-arr");
      b.type = "button";
      b.innerHTML = icon(name);
      b.setAttribute("aria-label", `${label}: ${title}`);
      b.onclick = () => box.scrollBy({ left: dir * box.clientWidth * 0.85, behavior: smartReduce() ? "auto" : "smooth" });
      return b;
    };
    const prev = arrow("chevron-left", "Scroll back", -1), next = arrow("chevron-right", "Scroll forward", 1);
    acts.append(prev, next);
    const sync = () => {
      const room = box.scrollWidth - box.clientWidth;
      more.hidden = prev.hidden = next.hidden = room < 4;
      prev.disabled = box.scrollLeft < 4;
      next.disabled = box.scrollLeft > room - 4;
    };
    box.addEventListener("scroll", () => { if (box.isConnected) ALB_SCROLL[id] = box.scrollLeft; sync(); }, { passive: true });
    let first = true;
    new ResizeObserver(() => {
      if (first && box.clientWidth) { first = false; if (ALB_SCROLL[id]) box.scrollLeft = ALB_SCROLL[id]; }
      sync();
    }).observe(box);
  }
  if (extra) acts.append(extra);
  return sec;
}

/* Smart Albums: heading, filter chips (only groups that have albums), then a section per group.
   All shows each group as a row; a chip, or See all, shows that group alone as a grid. */
let SMART_SHOWN = "all";                                // kept, so coming back from an album finds the same group
function smartSection(list) {
  const sec = el("section", "smart");
  sec.setAttribute("aria-labelledby", "smart-h");
  const head = el("div", "smart-head");
  const h = el("h2", "smart-h", "Smart Albums");
  h.id = "smart-h";
  h.prepend(smartIcon("sparkle"));
  head.append(h, el("p", "smart-sub", "Made for you from your photos, and they keep up as new ones arrive."));
  const groups = SMART_GROUPS.map(g => {
    const albums = list.filter(a => SMART_TYPES[smartType(a)].group === g.id);
    return { ...g, albums: g.sort ? albums.sort(g.sort) : albums };
  }).filter(g => g.albums.length);
  const chips = el("div", "smart-chips"), body = el("div", "smart-body");
  chips.setAttribute("role", "toolbar");
  chips.setAttribute("aria-label", "Filter smart albums");
  const draw = id => {
    SMART_SHOWN = groups.some(g => g.id === id) ? id : "all";
    const one = SMART_SHOWN !== "all";
    body.replaceChildren(...groups.filter(g => !one || g.id === SMART_SHOWN).map(g => albSection({
      id: g.id, title: g.title, ic: g.icon, accent: g.accent, kinds: g.kinds, grid: one,
      cards: g.albums.map(smartCard),
      all: () => {
        draw(one ? "all" : g.id);
        const s = body.querySelector(`[data-sec="${g.id}"]`);      // the section keeps its place on screen, and the keyboard its spot
        (one ? s : sec).scrollIntoView({ block: "start" });
        s.querySelector(".asec-all").focus({ preventScroll: true });
      },
    })));
    for (const c of chips.querySelectorAll(".smart-chip")) c.setAttribute("aria-pressed", String(c.dataset.g === SMART_SHOWN));
  };
  if (groups.length > 1) {
    for (const g of [{ id: "all", chip: "All" }, ...groups]) {
      const b = el("button", "smart-chip", g.chip);
      b.type = "button";
      b.dataset.g = g.id;
      b.onclick = () => draw(g.id);
      chips.append(b);
    }
    head.append(chips);
    if (typeof liquidPill === "function") liquidPill(chips, '[aria-pressed="true"]');   // photos.js
  }
  sec.append(head, body);
  draw(SMART_SHOWN);
  return sec;
}
