"use strict";
/* Settings view (#settings, P3.3): which folders in the library are dumps, hand-made or the Inbox, and
   auto-organise (photolib/settings.py, config.json). Desktop only (not loaded by mobile.html).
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
  cards.replaceChildren(stgForm(D));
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
    "journaled and can be undone from Organised.</p>", "Turn on"))) return;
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
  box.append(el("div", null, "The dumps or hand-made folders changed. Update the proposals in Organised to match? " +
    "This only plans; nothing moves until you approve."), go);
  go.onclick = async () => {
    go.disabled = true;
    go.textContent = "Updating…";
    try {
      const r = await post("/api/settings/regroup", {});
      box.replaceChildren(el("div", null, `Proposals updated: ${fmtN(r.files || 0)} files in ${fmtN(r.events || 0)} events. ` +
        "Review them in Organised."));
    } catch (e) { go.disabled = false; go.textContent = "Update proposals now"; toast(e.message); }
  };
  form.append(box);
}
