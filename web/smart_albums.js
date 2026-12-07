"use strict";
/* Smart Albums: the albums mediaLib makes by itself (API field `auto: true`). One config map drives how each kind
   looks (label, icon, accent, cover strategy) and, for kinds the server doesn't make yet, a clean place to add a
   generator. Globals: SMART_TYPES, smartType, smartCard, smartSection. Uses el, fmtN, span (photos.js). */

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

/* type → how it looks. group: which filter chip it lives under. match(a): does a card from /api/albums belong.
   cover: "stack" (fanned 3 photos) | "single" (utility, muted). big: the big typographic overlay text, if any.
   generator: null = made by the server today; a string names the server module a future one would live in. */
const SMART_TYPES = {
  year:     { label: "Year",        group: "years",   icon: "sun",      accent: "#f5b942", cover: "stack",
              match: a => a.best, big: a => String(a.id).slice(5), generator: null },
  people:   { label: "People",      group: "people",  icon: "heart",    accent: "#ff7a9c", cover: "stack",
              match: a => a.people && a.id !== "gems", generator: null },
  moment:   { label: "Moments",     group: "moments", icon: "gem",      accent: "#a78bfa", cover: "stack",
              match: a => a.id === "gems", generator: null },
  festival: { label: "Festival",    group: "moments", icon: "lamp",     accent: "#ff9157", cover: "stack",
              match: a => a.occasion === "festival", generator: null },
  trip:     { label: "Trip",        group: "trips",   icon: "mountain", accent: "#5bc0ff", cover: "stack",
              match: a => a.occasion === "outing", generator: null },
  life:     { label: "Celebration", group: "moments", icon: "cake",     accent: "#c084fc", cover: "stack",
              match: a => a.occasion === "life", generator: null },
  // Not made by the server yet: listed so a generator only has to return cards with `smart: "<type>"`.
  place:    { label: "Place",       group: "places",  icon: "pin",      accent: "#2dd4bf", cover: "stack",  generator: "geo clusters (media.lat/lon)" },
  onthisday:{ label: "On this day", group: "moments", icon: "clock",    accent: "#a78bfa", cover: "stack",  generator: "memories.py" },
  season:   { label: "Season",      group: "moments", icon: "leaf",     accent: "#4ade80", cover: "stack",  generator: "taken_ms by month" },
  night:    { label: "Night shots", group: "moments", icon: "moon",     accent: "#818cf8", cover: "stack",  generator: "EXIF time" },
  utility:  { label: "Library",     group: "utility", icon: "stack",    accent: "#9aa0ab", cover: "single", generator: "recent / videos / screenshots" },
  other:    { label: "Smart",       group: "moments", icon: "sparkle",  accent: "#82a9ff", cover: "stack",  match: () => true, generator: null },
};
const SMART_GROUPS = [["all", "All"], ["years", "Years"], ["people", "People"], ["places", "Places"], ["trips", "Trips"], ["moments", "Moments"]];

function smartType(a) {
  if (a.smart && SMART_TYPES[a.smart]) return a.smart;
  return Object.keys(SMART_TYPES).find(k => SMART_TYPES[k].match?.(a)) || "other";
}

const smartReduce = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const smartThumb = h => `/thumb/${h}.webp`;

function smartMeta(a) {
  const p = [`${fmtN(a.n)} highlight${a.n === 1 ? "" : "s"}`];
  if (a.n_people) p.push(`${fmtN(a.n_people)} ${a.n_people === 1 ? "person" : "people"}`);
  if (a.n_places) p.push(`${fmtN(a.n_places)} place${a.n_places === 1 ? "" : "s"}`);
  return p.join(" · ");
}

function smartCard(a, hero) {
  const k = smartType(a), T = SMART_TYPES[k];
  const card = el("a", `scard t-${k}${hero ? " hero" : ""}${T.cover === "single" ? " muted" : ""}`);
  card.href = albHref(a.id);
  card.style.setProperty("--acc", T.accent);
  const big = T.big?.(a);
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
  const top = stack.lastElementChild;
  if (big) top?.append(el("span", "sbig", big));
  const badge = el("span", "sbadge");
  badge.append(smartIcon("sparkle"), el("span", null, "Smart"));
  top?.append(badge);
  card.append(stack);

  const cap = el("div", "scap");
  const kind = el("span", "skind");
  kind.append(smartIcon(T.icon), el("span", null, T.label));
  cap.append(kind, el("b", null, a.name), el("small", null, smartMeta(a) + (when && !hero ? "" : when ? ` · ${when}` : "")));
  if (!hero && when) cap.append(el("small", "swhen", when));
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

/* The section: heading, filter chips (only groups that have albums), bento grid / phone carousel. */
function smartSection(list) {
  const sec = el("section", "smart");
  sec.setAttribute("aria-labelledby", "smart-h");
  const head = el("div", "smart-head");
  const h = el("h2", "smart-h", "Smart Albums");
  h.id = "smart-h";
  h.prepend(smartIcon("sparkle"));
  head.append(h, el("p", "smart-sub", "Made for you from your photos, and they keep up as new ones arrive."));
  const have = new Set(list.map(a => SMART_TYPES[smartType(a)].group));
  const groups = SMART_GROUPS.filter(([g]) => g === "all" || have.has(g));
  const chips = el("div", "smart-chips");
  chips.setAttribute("role", "toolbar");
  chips.setAttribute("aria-label", "Filter smart albums");
  const grid = el("div", "smart-grid");
  const draw = g => {
    const shown = g === "all" ? list : list.filter(a => SMART_TYPES[smartType(a)].group === g);
    // hero: the newest year album, else the first
    const hi = Math.max(0, shown.findIndex(a => a.best));
    grid.replaceChildren(...shown.map((a, i) => smartCard(a, i === hi && shown.length > 2)));
    if (shown[hi] && shown.length > 2) grid.prepend(grid.children[hi]);
    for (const c of chips.children) c.setAttribute("aria-pressed", String(c.dataset.g === g));
  };
  if (groups.length > 2) {
    for (const [g, label] of groups) {
      const b = el("button", "smart-chip", label);
      b.type = "button";
      b.dataset.g = g;
      b.onclick = () => draw(g);
      chips.append(b);
    }
    head.append(chips);
  }
  sec.append(head, grid);
  draw("all");
  return sec;
}
