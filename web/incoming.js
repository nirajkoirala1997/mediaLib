"use strict";
/* Incoming uploads from other devices (a phone above all), on the desktop. The server sends a snapshot of every upload
   in progress and the last few finished (upload.TRANSFERS) over this tab's /api/client stream, as an "uploads" event,
   which photos.js passes on as a "photolib:uploads" window event. The ↓ button next to ⇧ appears while files arrive
   (a ring for their share received) and stays a while after, with what came in; a click lists them.
   Uploads this Mac sends show in its own ⇧ popover, so they are left out here while this tab is uploading.
   Uses globals from photos.js: $, el, fmtN, fmtBytes, toast, pollStatus, folderHref; from upload.js: UP. */

const IN = { snap: null, burst: null, seen: new Map(), btn: null, pop: null, linger: null };
const IN_WHO = w => w?.role === "guest" ? "Phone" : w?.role === "admin" ? "Phone (admin)" : "This Mac";
const inFrom = who => who === "This Mac" ? "another tab on this Mac" : who === "Phone" ? "a phone" : "a phone (admin)";
const IN_STATUS = { uploaded: "Received", duplicate: "Already in the library", failed: "Failed" };

function inMine(e) { return e.who?.role === "mac" && UP.active; }   // this tab's own run: its ⇧ popover shows it

function inSetup() {
  const up = $("#upload");
  if (!up || IN.btn) return;
  IN.btn = el("button", "mx-icon in-btn");
  IN.btn.id = "incoming";
  IN.btn.hidden = true;
  IN.btn.innerHTML = `<svg class="in-ring" viewBox="0 0 36 36" aria-hidden="true"><circle class="t" cx="18" cy="18" r="16.75"/>
    <circle class="a" cx="18" cy="18" r="16.75" pathLength="100"/></svg>
    <svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v12M6.5 11l5.5 5.5 5.5-5.5M5 20h14"/></svg>
    <span class="in-n"></span>`;
  up.after(IN.btn);
  IN.pop = el("div", "in-pop");
  IN.pop.hidden = true;
  IN.pop.setAttribute("role", "dialog");
  IN.pop.setAttribute("aria-label", "Incoming uploads");
  document.body.append(IN.pop);
  IN.btn.onclick = e => { e.stopPropagation(); IN.pop.hidden ? inOpen() : (IN.pop.hidden = true); };
  document.addEventListener("click", e => { if (!IN.pop.hidden && !IN.pop.contains(e.target)) IN.pop.hidden = true; });
  document.addEventListener("keydown", e => { if (e.key === "Escape") IN.pop.hidden = true; });
}

function inOpen() {
  const r = IN.btn.getBoundingClientRect();
  IN.pop.style.top = `${Math.round(r.bottom + 8)}px`;
  IN.pop.style.right = `${Math.max(12, Math.round(innerWidth - r.right))}px`;
  IN.pop.hidden = false;
  inDraw();
}

function inSpeed(e) {                                // bytes a second, from the last two snapshots of this file
  const now = Date.now(), p = IN.seen.get(e.id);
  IN.seen.set(e.id, { got: e.got, t: now, bps: p ? (p.t < now ? (e.got - p.got) / ((now - p.t) / 1000) : p.bps) : 0 });
  return IN.seen.get(e.id).bps;
}

function inOn(snap) {
  inSetup();
  if (!IN.btn) return;
  const prev = IN.snap;
  IN.snap = snap;
  const act = snap.active.filter(e => !inMine(e));
  for (const id of IN.seen.keys()) if (!act.some(e => e.id === id)) IN.seen.delete(id);
  for (const e of act) e.bps = inSpeed(e);
  if (act.length && !IN.burst) {                     // a new burst: from the first file in, until the last is done
    IN.burst = { t0: Math.min(...act.map(e => e.started)), who: IN_WHO(act[0].who) };
    clearTimeout(IN.linger);
    toast(`Receiving photos from ${inFrom(IN.burst.who)}…`);
  }
  const done = IN.burst ? snap.recent.filter(e => e.ended >= IN.burst.t0 && !inMine(e)) : [];
  if (prev && prev.version !== snap.version && done.length) pollStatus();   // new photos: previews, counts, refresh
  if (IN.burst && !act.length) {
    const n = k => done.filter(e => e.status === k).length;
    const parts = [[n("uploaded"), "received"], [n("duplicate"), "already in the library"], [n("failed"), "failed"]]
      .filter(([k]) => k).map(([k, w]) => `${fmtN(k)} ${w}`);
    if (parts.length) toast(`From ${inFrom(IN.burst.who)}: ${parts.join(" · ")}`);
    IN.last = IN.burst;
    IN.burst = null;
    clearTimeout(IN.linger);
    IN.linger = setTimeout(() => { if (!IN.burst && IN.pop.hidden) IN.btn.hidden = true; }, 5 * 60e3);
  }
  inDraw();
}

function inDraw() {
  const s = IN.snap;
  if (!s || !IN.btn) return;
  const act = s.active.filter(e => !inMine(e));
  const t0 = (IN.burst || IN.last)?.t0 ?? Infinity;
  const done = s.recent.filter(e => e.ended >= t0 && !inMine(e));
  const size = act.reduce((a, e) => a + e.size, 0) + done.reduce((a, e) => a + e.size, 0);
  const got = act.reduce((a, e) => a + e.got, 0) + done.reduce((a, e) => a + e.size, 0);
  const pct = size ? 100 * got / size : 0;
  IN.btn.hidden = !act.length && !done.length && IN.pop.hidden;
  IN.btn.classList.toggle("in-busy", !!act.length);
  IN.btn.querySelector(".a").style.strokeDashoffset = String(100 - (act.length ? pct : 100));
  IN.btn.querySelector(".in-n").textContent = act.length ? fmtN(act.length) : "";
  const label = act.length ? `Receiving ${fmtN(act.length)} file${act.length > 1 ? "s" : ""}: ${Math.round(pct)}%. Show them`
    : `Received ${fmtN(done.length)} file${done.length === 1 ? "" : "s"}. Show them`;
  IN.btn.title = label;
  IN.btn.setAttribute("aria-label", label);
  IN.btn.setAttribute("aria-expanded", String(!IN.pop.hidden));
  if (IN.pop.hidden) return;

  const bps = act.reduce((a, e) => a + (e.bps || 0), 0);
  const head = el("div", "fb-head");
  head.append(el("h2", null, act.length ? "Incoming from other devices" : "Received"),
              el("small", "up-total", act.length ? `${fmtBytes(got)} of ${fmtBytes(size)}${bps > 0 ? ` · ${fmtBytes(bps)}/s` : ""}` : ""));
  const bar = el("div", "up-bar"); bar.append(el("i")); bar.firstChild.style.transform = `scaleX(${pct / 100})`;
  const list = el("div", "up-list");
  for (const e of act) {
    const r = el("div", "up-row uploading"), b = el("span", "up-mini");
    b.append(el("i")); b.firstChild.style.transform = `scaleX(${Math.min(1, e.got / (e.size || 1))})`;
    r.append(el("span", "up-name", e.name), el("small", null, `${IN_WHO(e.who)} · ${fmtBytes(e.size)}`),
             el("span", "up-state", `${Math.round(100 * e.got / (e.size || 1))}%`), b);
    list.append(r);
  }
  const rec = s.recent.filter(e => !inMine(e));
  if (rec.length) {
    const d = document.createElement("details");
    d.open = !act.length;
    d.append(el("summary", "in-sum", `Recently received (${fmtN(rec.length)})`));
    for (const e of rec) {
      const r = el("div", `up-row ${e.status === "uploaded" ? "uploaded" : e.status === "failed" ? "error" : "duplicate"}`);
      r.append(el("span", "up-name", e.name), el("small", null, `${IN_WHO(e.who)} · ${fmtBytes(e.size)}`),
               el("span", "up-state", IN_STATUS[e.status] || e.status));
      if (e.error) r.append(el("small", "up-err", e.error));
      else if (e.path && e.path.includes("/")) {
        const a = el("a", null, "See it");
        a.href = folderHref(e.path.slice(0, e.path.lastIndexOf("/")));
        a.onclick = () => { IN.pop.hidden = true; };
        r.append(a);
      }
      d.append(r);
    }
    list.append(d);
  }
  if (!act.length && !rec.length) list.append(el("p", "up-note", "Nothing received yet."));
  IN.pop.replaceChildren(head, ...(act.length ? [bar] : []), list);
}

addEventListener("photolib:uploads", e => inOn(e.detail));
