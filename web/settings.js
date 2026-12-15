"use strict";
/* Settings view (#settings, P3.3): which folders in the library are dumps, hand-made or the Inbox, and
   auto-organise (photolib/settings.py, config.json). P3.4: write XMP sidecars, preview first, undo per batch (photolib/xmp.py). Desktop only (not loaded by mobile.html).
   Uses globals from photos.js & organize.js: $, el, fmtN, post, toast, ask, load. Top-level names start with "stg". */

let stgData = null, stgDirty = false;

const STG_ROLES = [["", "Not managed"], ["source", "Dump: organise it"], ["handmade", "Hand-made: leave as is"], ["inbox", "Inbox: uploads land here"]];

function drawSettings(r, D) {
  stgData = D;
  stgDirty = false;
  const crumbs = $("#fold .crumbs"), bar = $("#fold .orgbar"), info = $("#fold .pinfo"), cards = $("#fold .cards");
  $("#fold").querySelector(".here")?.remove();
  crumbs.replaceChildren(el("span", null, "Settings"));
  bar.hidden = true;
  info.hidden = false;
  info.replaceChildren(el("p", "vlt-intro",
    `What photolib does with each folder in ${D.lib_dir}. Dumps are the only folders it proposes to organise into ` +
    "organised/. Hand-made folders are yours: it reads them but never proposes moving out of them. Nothing moves " +
    "when you save here."));
  cards.classList.add("vlt-cards");
  cards.replaceChildren(stgForm(D), stgXmpCard());
}

function stgForm(D) {
  const form = el("form", "vlt-card stg-form");
  form.append(el("b", null, "Folders"));
  const table = el("div", "stg-rows");
  for (const f of D.folders || []) {
    const row = el("label", "stg-row"), sel = el("select", "mx-sel");
    sel.dataset.name = f.name;
    for (const [v, label] of STG_ROLES) sel.append(Object.assign(el("option"), { value: v, textContent: label }));
    sel.value = f.role || "";
    sel.onchange = () => {
      if (sel.value === "inbox")              // one Inbox: the old one becomes a plain folder
        for (const o of table.querySelectorAll("select")) if (o !== sel && o.value === "inbox") o.value = "";
      stgDirty = true;
      stgButtons(form);
    };
    row.append(el("span", "stg-name", f.name + (f.missing ? " (not found)" : "")), sel);
    table.append(row);
  }
  if (!(D.folders || []).length) table.append(el("p", "vlt-none", `No folders in ${D.lib_dir} yet.`));
  const auto = el("label", "vlt-check"), box = el("input");
  box.type = "checkbox";
  box.name = "auto";
  box.checked = !!D.auto_organise;
  box.onchange = () => { stgDirty = true; stgButtons(form); };
  auto.append(box, el("span", null, "Organise automatically: dumps and new Inbox files are filed into organised/ " +
    "without a review step (every step can be undone)"));
  const acts = el("div", "vlt-acts"), save = el("button", "mx-btn small primary", "Save");
  save.type = "submit";
  save.disabled = true;
  acts.append(save);
  form.append(table, auto, acts);
  form.onsubmit = e => { e.preventDefault(); stgSave(form); };
  return form;
}

function stgButtons(form) {
  const save = form.querySelector("button[type=submit]");
  if (save) save.disabled = !stgDirty;
}

async function stgSave(form) {
  const roles = [...form.querySelectorAll(".stg-rows select")].map(s => [s.dataset.name, s.value]);
  const inbox = roles.find(([, v]) => v === "inbox")?.[0];
  if (!inbox) return toast("Choose one folder as the Inbox");
  const body = {
    sources: roles.filter(([, v]) => v === "source").map(([n]) => n),
    handmade: roles.filter(([, v]) => v === "handmade").map(([n]) => n),
    inbox_dir: inbox,
    auto_organise: form.querySelector("input[name=auto]").checked,
  };
  if (body.auto_organise && !stgData.auto_organise && !(await ask("Organise automatically?",
    "<p>Files in the dumps and new uploads are moved into organised/ without asking first. Every step is " +
    "journaled and can be undone from Clean up › Recent filing.</p>", "Turn on"))) return;
  try {
    const r = await post("/api/settings", body);
    toast("Settings saved");
    stgData = r;
    stgDirty = false;
    stgButtons(form);
    if (r.regroup) stgOfferRegroup(form);
  } catch (e) { toast(`Couldn't save: ${e.message}`); }
}

function stgOfferRegroup(form) {
  form.querySelector(".stg-regroup")?.remove();
  const box = el("div", "vlt-prog stg-regroup");
  const go = el("button", "mx-btn small primary", "Update proposals now");
  box.append(el("div", null, "The dumps or hand-made folders changed. Update the proposals in Clean up to match? " +
    "This only plans; nothing moves until you approve."), go);
  go.onclick = async () => {
    go.disabled = true;
    go.textContent = "Updating…";
    try {
      const r = await post("/api/settings/regroup", {});
      box.replaceChildren(el("div", null, `Proposals updated: ${fmtN(r.files || 0)} files in ${fmtN(r.events || 0)} events. ` +
        "Review them in Clean up."));
    } catch (e) { go.disabled = false; go.textContent = "Update proposals now"; toast(e.message); }
  };
  form.append(box);
}

/* ---------- XMP sidecars (P3.4) ---------- */

function stgXmpCard() {
  const card = el("div", "vlt-card stg-xmp");
  const out = el("div", "stg-xmp-out"), log = el("div", "stg-rows stg-xmp-log");
  const acts = el("div", "vlt-acts"), prev = el("button", "mx-btn small", "Preview"),
    write = el("button", "mx-btn small primary", "Write sidecars");
  prev.type = write.type = "button";
  write.disabled = true;
  acts.append(prev, write);
  card.append(el("b", null, "XMP sidecars"),
    el("p", "vlt-intro", "Save names, stars, event names and, where missing, place and date into .xmp files next to " +
      "photos in organised/ and the hand-made folders, so other apps (Lightroom, digiKam...) can read them. " +
      "Existing sidecars are merged, never replaced. The photos themselves are not changed. Every batch can be undone."),
    acts, out, el("b", "stg-xmp-h", "Written batches"), log);
  let stgXmpTodo = 0;                                  // files the last preview found to write
  const busy = b => { prev.disabled = b; write.disabled = b || !stgXmpTodo; };
  prev.onclick = async () => {
    busy(true);
    prev.textContent = "Checking…";
    try {
      const r = await post("/api/xmp/preview", { show: 3 });
      stgXmpTodo = r.would_create + r.would_update;
      out.replaceChildren(stgXmpSummary(r));
    } catch (e) { toast(`Couldn't preview: ${e.message}`); }
    prev.textContent = "Preview";
    busy(false);
  };
  write.onclick = async () => {
    if (!(await ask("Write XMP sidecars?", `<p>${fmtN(stgXmpTodo)} sidecar file${stgXmpTodo === 1 ? "" : "s"} ` +
      "will be created or updated. You can undo the batch below.</p>", "Write"))) return;
    busy(true);
    write.textContent = "Writing…";
    try {
      const r = await post("/api/xmp/write", {});
      stgXmpTodo = 0;
      toast(`Wrote ${fmtN(r.written)} sidecar${r.written === 1 ? "" : "s"}` + (r.error_count ? `, ${fmtN(r.error_count)} failed` : ""));
      out.replaceChildren(r.error_count ? stgXmpErrors(r.errors, r.error_count) : "");
      stgXmpLog(log, r.batches);
    } catch (e) { toast(`Couldn't write: ${e.message}`); }
    write.textContent = "Write sidecars";
    busy(false);
  };
  fetch("/api/xmp").then(r => r.ok ? r.json() : null).then(j => j && stgXmpLog(log, j.batches)).catch(() => {});
  return card;
}

function stgXmpSummary(r) {
  const box = el("div", "stg-xmp-sum");
  const n = r.would_create + r.would_update;
  box.append(el("div", null, n ? `${fmtN(r.would_create)} new sidecar${r.would_create === 1 ? "" : "s"}, ` +
    `${fmtN(r.would_update)} to update.` : "Nothing to write: the sidecars already say everything photolib knows."));
  if (r.error_count) box.append(stgXmpErrors(r.errors, r.error_count));
  for (const s of r.samples || []) {
    const d = el("details", "stg-xmp-sample");
    d.append(el("summary", null, `${s.new ? "New" : "Update"}: ${s.path}`), el("pre", null, s.xml));
    box.append(d);
  }
  return box;
}

function stgXmpErrors(errors, count) {
  const d = el("details", "stg-xmp-sample");
  d.append(el("summary", null, `${fmtN(count)} sidecar${count === 1 ? "" : "s"} skipped (unreadable or not writable)`),
    el("pre", null, errors.map(e => `${e.path}: ${e.error}`).join("\n") + (count > errors.length ? "\n…" : "")));
  return d;
}

function stgXmpLog(log, batches) {
  log.replaceChildren();
  if (!(batches || []).length) return log.append(el("p", "vlt-none", "None yet."));
  for (const b of batches) {
    const row = el("div", "stg-row"), when = new Date(b.at * 1000).toLocaleString();
    const what = b.done ? `${fmtN(b.done)} file${b.done === 1 ? "" : "s"}` : `undone (${fmtN(b.undone)})`;
    row.append(el("span", "stg-name", `${when} · ${what}` + (b.failed ? ` · ${fmtN(b.failed)} failed` : "")));
    if (b.done) {
      const undo = el("button", "mx-btn small", "Undo");
      undo.type = "button";
      undo.onclick = async () => {
        if (!(await ask("Undo this batch?", `<p>The ${fmtN(b.done)} sidecar${b.done === 1 ? "" : "s"} go back to how ` +
          "they were (new ones are removed). Any changed by another app since are left alone.</p>", "Undo"))) return;
        undo.disabled = true;
        try {
          const r = await post("/api/xmp/undo", { batch: b.batch });
          toast(`Restored ${fmtN(r.restored)}` + (r.skipped_changed.length ? `, ${fmtN(r.skipped_changed.length)} left alone (changed since)` : ""));
          stgXmpLog(log, r.batches);
        } catch (e) { undo.disabled = false; toast(`Couldn't undo: ${e.message}`); }
      };
      row.append(undo);
    }
    log.append(row);
  }
}
