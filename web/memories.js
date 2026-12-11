"use strict";
/* Memories view: read-only "On this day" photos and past events/trips.
   Uses globals from photos.js: S, $, el, fmtN, MONTH, DAYF (organised.js); stMemoriesStrip (stories.js). */

const MEM_DAYF = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "long" });
const memHref = id => `#memories/${id}`;

function memSpan(ev) {
  if (!ev.t0) return "";
  const fmt = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
  const a = fmt.format(new Date(ev.t0 * 1000));
  const b = ev.t1 ? fmt.format(new Date(ev.t1 * 1000)) : a;
  return a === b ? a : `${a} – ${b}`;
}

function memCard(ev, isOtd) {
  const cls = `fcard${ev.status === "approved" ? " approved" : " prop"}`;
  const a = el("a", cls), cv = el("div", "cv");
  a.href = memHref(ev.id);
  if (ev.cover) {
    const img = el("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.alt = "";
    img.src = `/thumb/${ev.cover}.webp`;
    cv.append(img);
  }
  const kind = ev.kind === "trip" ? "Trip" : "Event";
  cv.append(el("span", "badge", isOtd ? `On this day · ${kind}` : kind));
  const meta = [`${fmtN(ev.n)} items`, ev.place || null, memSpan(ev)].filter(Boolean).join(" · ");
  a.append(cv, el("b", null, ev.name), el("small", null, meta));
  return a;
}

function drawMemories(r, D) {
  const crumbs = $("#fold .crumbs"), bar = $("#fold .orgbar"), info = $("#fold .pinfo"), cards = $("#fold .cards");
  $("#fold").querySelector(".here")?.remove();
  $("#fold").querySelector(".st-mem")?.remove();
  crumbs.replaceChildren();
  bar.hidden = true;
  info.hidden = true;
  cards.replaceChildren();

  if (r.eventId && D.event) {
    const ev = D.event;
    const home = el("a", null, "Memories");
    home.href = "#memories";
    crumbs.append(home, el("i", null, "›"), el("span", null, ev.name));
    bar.replaceChildren(el("span", "mem-note", "Read only"));
    bar.hidden = false;

    const dl = el("dl");
    const row = (k, v) => {
      const wrap = el("div");
      wrap.append(el("dt", null, k), el("dd", null, v));
      return wrap;
    };
    dl.append(
      row("Type", ev.kind === "trip" ? "Trip" : "Event"),
      row("Status", ev.status === "approved" ? "Approved (in your folders)" : "Proposed (not yet approved)"),
      row("Dates", memSpan(ev) || "—"),
      row("Place", ev.place || "—"),
      row("Items", `${fmtN(ev.n)}`)
    );
    info.replaceChildren(dl);
    if (ev.route?.length > 1 && typeof plTrip === "function") info.append(plTrip(ev.route));   // places.js
    info.hidden = false;
    return;
  }

  crumbs.append(el("span", null, "Memories"));
  const dayLabel = D.ref_date ? MEM_DAYF.format(new Date(`${D.ref_date}T12:00:00`)) : "Today";
  bar.replaceChildren(
    el("span", "mem-note", `On this day · ${dayLabel} · Read only`)
  );
  bar.hidden = false;

  const strip = stMemoriesStrip(D);                     // today's stories first (stories.js)
  if (strip) cards.before(strip);

  const otd = D.on_this_day || [];
  const otdIds = new Set(otd.map(c => c.id));
  const rest = (D.events || []).filter(c => !otdIds.has(c.id)).slice(0, 48);
  const allCards = [...otd.map(ev => memCard(ev, true)), ...rest.map(ev => memCard(ev, false))];
  cards.replaceChildren(...allCards);
  if (allCards.length && D.id?.length) {
    $("#fold").append(el("p", "here", `Photos on ${dayLabel} in earlier years · ${fmtN(D.id.length)}`));
  }
}

function buildMemorySections() {
  if (!S.n) { S.secs = []; return; }
  if (S.rawD?.event || !S.D?.g || !S.D?.years?.length) {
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
    return;
  }
  const { g, years } = S.D, secs = [];
  for (let i = 0; i < S.n; i++) {
    const last = secs[secs.length - 1];
    const yi = g[i];
    if (last && last.key === yi) { last.end = i + 1; continue; }
    const Y = years[yi];
    secs.push({
      key: yi,
      start: i,
      end: i + 1,
      year: Y.year,
      label: Y.label,
      info: Y.events?.length ? Y.events.join(" · ") : "",
    });
  }
  S.secs = secs;
}
