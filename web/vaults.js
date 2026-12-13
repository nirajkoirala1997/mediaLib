"use strict";
/* Vaults & Mirrors view (#vaults): backup targets on folders or drives you choose (photolib/mirror.py).
   Mirror = exact copy (deletes follow), Vault = keep-forever copy (never deletes or overwrites).
   Desktop only (not loaded by mobile.html). Uses globals from photos.js & organize.js: $, el, fmtN, post, toast,
   ask, load, route. Every top-level name starts with "vlt" (tests/test_web_globals.py). */

let vltData = null, vltTimer = 0, vltForm = null;     // vltForm: {mode: "add"|"edit", target?}

const vltWhen = s => s ? new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric",
  hour: "numeric", minute: "2-digit" }).format(new Date(s * 1000)) : "Never";
const vltEsc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function drawVaults(r, D) {
  vltData = D;
  const crumbs = $("#fold .crumbs"), bar = $("#fold .orgbar"), info = $("#fold .pinfo"), cards = $("#fold .cards");
  $("#fold").querySelector(".here")?.remove();
  crumbs.replaceChildren();
  bar.hidden = true;
  info.hidden = false;
  const add = el("button", "mx-btn small primary crumb-act", "+ Add backup");
  add.onclick = () => { vltForm = { mode: "add" }; vltRender(); };
  crumbs.append(el("span", null, "Vaults & Mirrors"), add);
  info.replaceChildren(el("p", "vlt-intro",
    "Mirror: an exact copy of the library; moves and deletions follow. " +
    "Vault: a keep-forever copy; it never deletes or overwrites, and a changed file is kept beside the old one. " +
    "Backups run when you press Sync now, or by themselves when the drive is plugged in if you turn that on."));
  cards.classList.add("vlt-cards");
  vltRender();
  vltPoll(D.progress);
}

function vltRender() {
  const cards = $("#fold .cards"), D = vltData;
  if (!cards || !D) return;
  const out = [];
  if (vltForm) out.push(vltFormEl());
  const p = D.progress || {};
  for (const t of D.targets || []) out.push(vltCard(t, p));
  if (!(D.targets || []).length && !vltForm)
    out.push(el("div", "vlt-none", "No backups yet. Add a Mirror or a Vault on another drive or folder."));
  cards.replaceChildren(...out);
}

function vltCard(t, p) {
  const s = t.status || {}, busy = p.running, mine = p.target_id === t.id;
  const c = el("div", "vlt-card" + (s.attached ? "" : " off"));
  const head = el("div", "vlt-head");
  head.append(el("span", `vlt-kind ${t.kind}`, t.kind === "mirror" ? "Mirror" : "Vault"), el("b", null, t.name),
    el("span", `vlt-dot ${s.attached ? "on" : ""}`, s.attached ? "Attached" : "Not attached"));
  c.append(head, el("div", "vlt-path", s.resolved_path || t.path));
  const meta = [`Last sync: ${vltWhen(s.last_sync_at)}`];
  if (!s.never_synced) meta.push(s.pending_changes ? `${fmtN(s.pending_changes)} change${s.pending_changes === 1 ? "" : "s"} since` : "Up to date");
  if (s.last_verified?.checked) meta.push(`checked ${s.last_verified.ok}/${s.last_verified.checked}`);
  c.append(el("div", "vlt-meta", meta.join(" · ")));
  if (s.stale) c.append(el("div", "vlt-due", s.days_since == null ? "Never backed up yet. Plug in the drive and press Sync now."
    : `Last backed up ${fmtN(s.days_since)} days ago, and ${fmtN(s.pending_changes)} change${s.pending_changes === 1 ? " is" : "s are"} waiting.`
      + (s.attached ? "" : " Plug in the drive to sync.")));
  if (s.last_error) c.append(el("div", "vlt-err", `Last attempt: ${s.last_error}`));
  if (mine && (busy || p.result || p.error)) c.append(vltProgressEl(p));
  const acts = el("div", "vlt-acts");
  const btn = (label, cls, fn, off) => { const b = el("button", `mx-btn small ${cls}`, label); b.disabled = !!off; b.onclick = fn; acts.append(b); };
  btn("Preview", "", () => vltSync(t, true), busy || !s.attached);
  btn("Sync now", "primary", () => vltSync(t, false), busy || !s.attached);
  btn("Edit", "", () => { vltForm = { mode: "edit", target: t }; vltRender(); }, busy && mine);
  btn("Remove", "", () => vltRemove(t), busy && mine);
  c.append(acts);
  // Opt-in (P3.5): sync once each time this drive is attached. Off unless turned on here.
  const auto = el("label", "vlt-check vlt-auto"), box = el("input");
  box.type = "checkbox";
  box.checked = !!t.auto_sync;
  box.onchange = () => vltAuto(t, box);
  auto.append(box, el("span", null, t.kind === "mirror"
    ? "Sync by itself when this drive is plugged in (deletions follow, as with Sync now)"
    : "Sync by itself when this drive is plugged in"));
  c.append(auto);
  return c;
}

function vltProgressEl(p) {
  const box = el("div", "vlt-prog");
  if (p.running) {
    const pct = p.total ? Math.round(100 * p.done / p.total) : 0;
    const barEl = el("div", "vlt-bar"), fill = el("i");
    if (p.total) fill.style.transform = `scaleX(${pct / 100})`;   // busy (no total): an 8 % block slides instead
    else fill.style.width = "8%";
    if (!p.total) barEl.classList.add("busy");
    barEl.append(fill);
    const cancel = el("button", "mx-btn small", "Cancel");
    cancel.onclick = async () => { try { await post("/api/vaults/cancel", {}); } catch (e) { toast(e.message); } };
    box.append(el("div", null, `${p.dry_run ? "Preview" : p.auto ? "Automatic sync" : "Sync"}: ${p.step || "…"}${p.total ? ` · ${fmtN(p.done)} of ${fmtN(p.total)}` : ""}`), barEl, cancel);
  } else if (p.error) {
    box.append(el("div", "vlt-err", p.error === "cancelled" ? "Cancelled." : `Failed: ${p.error}`));
  } else if (p.result) {
    box.append(el("div", null, vltSummary(p.result)));
    if (p.result.sample?.length) {
      const d = el("details"), pre = el("pre");
      pre.textContent = p.result.sample.join("\n");
      d.append(el("summary", null, "Show some of the files"), pre);
      box.append(d);
    }
  }
  return box;
}

function vltSummary(r) {
  const n = (k, w) => `${fmtN(r[k] || 0)} ${w}`;
  const parts = r.kind === "mirror" ? [n("renames", "renames"), n("copies", "to copy"), n("deletes", "to delete")]
    : [n("copies", "new"), r.dry_run ? n("changed", "changed (checked by content on sync)") : n("versions", "new versions kept"),
       n("unchanged", "unchanged")];
  if (r.failed) parts.push(n("failed", "failed"));
  let s = (r.dry_run ? "Preview: " : "Done: ") + parts.join(" · ");
  if (r.verified) s += ` · checked ${r.verified.ok}/${r.verified.checked} by sha256`;
  return s;
}

async function vltSync(t, dry) {
  if (!dry && t.kind === "mirror" && !(await ask("Sync mirror?",
    `<p>${vltEsc(t.name)} will be made an exact copy of the library. Files that are no longer in the library ` +
    "are deleted from it.</p><p>Run Preview first to see what changes.</p>", "Sync now"))) return;
  try {
    const p = await post("/api/vaults/sync", { id: t.id, dry_run: dry });
    vltData.progress = p;
    vltRender();
    vltPoll(p);
  } catch (e) { toast(e.message); }
}

function vltPoll(p) {
  clearTimeout(vltTimer);
  if (!p?.running) return;
  vltTimer = setTimeout(async () => {
    if (route().view !== "vaults") return;            // coming back to #vaults reloads and picks it up again
    try {
      const q = await (await fetch("/api/vaults/progress")).json();
      if (!q.running) return load();                  // finished: fresh status for every card
      vltData.progress = q;
      vltRender();
      vltPoll(q);
    } catch { vltPoll(p); }
  }, 700);
}

async function vltAuto(t, box) {
  const on = box.checked;
  if (on && t.kind === "mirror" && !(await ask("Sync this mirror by itself?",
    `<p>Each time ${vltEsc(t.name)} is plugged in, it is made an exact copy of the library, without asking. ` +
    "Files no longer in the library are deleted from it.</p>", "Turn on"))) { box.checked = false; return; }
  try {
    const r = await post("/api/vaults/edit", { id: t.id, auto_sync: on });
    t.auto_sync = !!r.target?.auto_sync;
    toast(on ? `${t.name} syncs by itself when plugged in` : `${t.name} syncs only when you press Sync now`);
  } catch (e) { box.checked = !on; toast(e.message); }
}

function vltDue(due) {
  const a = document.querySelector('.sb-views a[data-view="vaults"]');
  if (!a) return;
  const list = Array.isArray(due) ? due : [];
  a.classList.toggle("due", list.length > 0);
  a.title = list.length ? `Vaults & Mirrors · backup overdue: ${list.map(d => d.days == null ? `${d.name} (never synced)`
    : `${d.name} (${d.days} days)`).join(", ")}` : "Vaults & Mirrors";
}

async function vltRemove(t) {
  if (!(await ask(`Remove ${t.name}?`,
    "<p>The app stops backing up there. <b>The backed-up files on the drive are not touched</b>; " +
    "you can add the folder again later.</p>", "Remove"))) return;
  try { await post("/api/vaults/remove", { id: t.id }); load(); } catch (e) { toast(e.message); }
}

/* ---------- add / edit form with a folder browser ---------- */
function vltFormEl() {
  const f = vltForm, t = f.target, form = el("form", "vlt-card vlt-form");
  form.append(el("b", null, f.mode === "add" ? "Add a backup" : `Edit ${t.name}`));
  const name = el("input", "mx-in");
  name.placeholder = "Name, e.g. Second drive";
  name.value = t?.name || "";
  name.required = true;
  form.append(vltRow("Name", name));
  let kindSel = null;
  if (f.mode === "add") {
    kindSel = el("select", "mx-sel");
    kindSel.append(new Option("Mirror: exact copy (deletions follow)", "mirror"), new Option("Vault: keep forever (never deletes)", "vault"));
    form.append(vltRow("Kind", kindSel));
  }
  const path = el("input", "mx-in vlt-pathin");
  path.placeholder = PLATFORM.os === "darwin" ? "/Volumes/Backup/Photo backup"
    : PLATFORM.os === "win32" ? "E:\\Photo backup" : "/media/user/Backup/Photo backup";
  path.value = t?.path || "";
  path.required = true;
  const browseBtn = el("button", "mx-btn small", "Browse…");
  browseBtn.type = "button";
  const browser = el("div", "vlt-browser");
  browser.hidden = true;
  browseBtn.onclick = () => { browser.hidden = !browser.hidden; if (!browser.hidden) vltBrowse(browser, path, path.value.trim()); };
  const pr = vltRow("Folder", path);
  pr.append(browseBtn);
  form.append(pr, browser);
  let legacy = null;
  if (f.mode === "add" && vltData?.legacy_state) {
    legacy = el("input");
    legacy.type = "checkbox";
    const lab = el("label", "vlt-check");
    lab.append(legacy, el("span", null, " Import existing mirror watermark (this folder already holds an up-to-date mirror, so it isn't copied again from scratch)"));
    const sync = () => { lab.hidden = kindSel.value !== "mirror"; };
    kindSel.addEventListener("change", sync);
    sync();
    form.append(lab);
  }
  form.append(el("small", "vlt-note", "Pick a folder on another drive. It may already hold an earlier backup. It can't be on the library's own drive."));
  const err = el("div", "vlt-err");
  err.hidden = true;
  const acts = el("div", "vlt-acts"), save = el("button", "mx-btn small primary", f.mode === "add" ? "Add" : "Save"),
    cancel = el("button", "mx-btn small", "Cancel");
  cancel.type = "button";
  cancel.onclick = () => { vltForm = null; vltRender(); };
  acts.append(save, cancel);
  form.append(err, acts);
  form.onsubmit = async e => {
    e.preventDefault();
    save.disabled = true;
    try {
      if (f.mode === "add") await post("/api/vaults/add", { name: name.value, kind: kindSel.value, path: path.value.trim(),
        import_legacy_watermark: !!(legacy && legacy.checked && kindSel.value === "mirror") });
      else await post("/api/vaults/edit", { id: t.id, name: name.value, path: path.value.trim() });
      vltForm = null;
      load();
    } catch (x) {
      err.textContent = x.message;
      err.hidden = false;
      save.disabled = false;
    }
  };
  setTimeout(() => name.focus(), 0);
  return form;
}

function vltRow(label, input) {
  const row = el("label", "vlt-row");
  row.append(el("span", null, label), input);
  return row;
}

async function vltBrowse(box, input, at) {
  let d;
  try { d = await (await fetch(`/api/vaults/browse?path=${encodeURIComponent(at || "")}`)).json(); }
  catch (e) { box.replaceChildren(el("div", "vlt-err", e.message)); return; }
  const top = el("div", "vlt-bhead");
  for (const r of d.roots || []) {
    const b = el("button", "mx-btn small", r.name);
    b.type = "button";
    b.onclick = () => vltBrowse(box, input, r.path);
    top.append(b);
  }
  const list = el("div", "vlt-blist");
  if (d.path) {
    const here = el("div", "vlt-here");
    const use = el("button", "mx-btn small primary", "Use this folder");
    use.type = "button";
    use.onclick = () => { input.value = d.path; box.hidden = true; };
    here.append(el("code", null, d.path), use);
    list.append(here);
    if (d.parent) {
      const up = el("button", "vlt-dir", "↑ ..");
      up.type = "button";
      up.onclick = () => vltBrowse(box, input, d.parent);
      list.append(up);
    }
  }
  if (d.error) list.append(el("div", "vlt-err", d.error));
  for (const x of d.dirs || []) {
    const b = el("button", "vlt-dir", `📁 ${x.name}`);
    b.type = "button";
    b.onclick = () => vltBrowse(box, input, x.path);
    list.append(b);
  }
  if (d.path && !d.error && !(d.dirs || []).length) list.append(el("small", "vlt-note", "No folders inside."));
  box.replaceChildren(top, list);
}
