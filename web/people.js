"use strict";
/* People view: #people = named people + unnamed groups to name, #people/<id> = one person's photos,
   with suggested faces to confirm. Only names in the database change; files are never touched.
   Uses globals from photos.js, organize.js, organised.js: S, $, el, fmtN, post, toast, load, route, askText. */

const pplFace = id => `/face/${id}.webp`;
const pplHref = id => (id ? `#people/${id}` : "#people");
let PPL_LIST = [];

function pplFaceImg(id, cls) {
  const img = el("img", cls);
  img.loading = "lazy";
  img.decoding = "async";
  img.alt = "";
  img.src = pplFace(id);
  return img;
}

function pplHead(text, ...extra) {
  const h = el("div", "ppl-head");
  h.append(el("h3", null, text), ...extra);
  return h;
}

// Name some faces, then offer Undo (puts every face back exactly as it was).
async function pplName(faces, name, personId) {
  try {
    const res = await post("/api/people/name", personId ? { faces, person: personId } : { faces, name });
    toast(`${fmtN(res.named)} face${res.named === 1 ? "" : "s"} → ${res.person.name}`, "Undo", async () => {
      await post("/api/people/restore", { undo: res.undo });
      load();
    });
    load();
    return res;
  } catch (e) {
    toast(`Couldn't name: ${e.message}`);
  }
}

async function pplReject(faces, msg) {
  try {
    const res = await post("/api/people/reject", { faces });
    toast(msg || `Hid ${fmtN(res.rejected)} face${res.rejected === 1 ? "" : "s"}`, "Undo", async () => {
      await post("/api/people/restore", { undo: res.undo });
      load();
    });
    load();
  } catch (e) {
    toast(`Couldn't hide: ${e.message}`);
  }
}

function pplAskName(title, faces) {
  askText({
    title,
    label: PPL_LIST.some(p => !p.auto) ? `Name (existing: ${PPL_LIST.filter(p => !p.auto).map(p => p.name).join(", ")})` : "Name",
    value: "",
    ok: "Name",
    run: name => pplName(faces, name),
  });
}

function drawPeople(r, D) {
  const crumbs = $("#fold .crumbs"), bar = $("#fold .orgbar"), info = $("#fold .pinfo"), cards = $("#fold .cards");
  $("#fold").querySelector(".here")?.remove();
  crumbs.replaceChildren();
  bar.hidden = true;
  bar.replaceChildren();
  info.hidden = true;
  cards.replaceChildren();
  if (r.personId && D.person) {
    if (!D.person.auto && D.person.preferences) {
      bar.replaceChildren(pplPreferences(D));
      bar.hidden = false;
    }
    return drawPerson(D.person, crumbs, cards);
  }

  PPL_LIST = D.people || [];
  crumbs.append(el("span", null, "People"),
    el("small", "ppl-sub", D.faces ? `${fmtN(D.faces)} faces in ${fmtN(D.scanned)} scanned photos · ${fmtN(D.named)} named`
      : ""));                       // none yet: the empty state below explains why

  const out = [], shown = PPL_LIST.filter(p => !p.hidden), hidden = PPL_LIST.filter(p => p.hidden);
  const search = shown.length > 6 ? pplSearch(cards) : null;
  const mobile = document.body.classList.contains("mobile");
  if (search && mobile) {
    bar.replaceChildren(search);
    bar.hidden = false;
  } else if (search) crumbs.append(search);
  const unnamed = shown.filter(p => p.auto).length;
  function personCard(p) {
    const c = el("a", "fcard ppl-card"), cv = el("div", "cv");
    c.href = pplHref(p.id);
    if (p.cover) cv.append(pplFaceImg(pickCover(`person:${p.id}`, p.covers, p.cover)));   // a fresh one per visit
    const meta = [`${fmtN(p.photos)} photo${p.photos === 1 ? "" : "s"}`,
      p.suggested ? `${fmtN(p.suggested)} to check` : ""].filter(Boolean).join(" · ");
    c.append(cv, el("b", null, p.name), el("small", null, meta));
    c.dataset.name = p.name.toLowerCase();
    return c;
  }
  // A phone may have thousands of unnamed groups. Search the full list, but only
  // create the cards needed for the current page. Desktop keeps its existing grid.
  const more = el("button", "mx-btn small");
  more.style.gridColumn = "1 / -1";
  function showPeople(query = "") {
    const matches = query ? shown.filter(p => p.name.toLowerCase().includes(query)) : shown;
    let index = 0, unnamedHead = false;
    function appendPage() {
      const end = mobile ? Math.min(index + 60, matches.length) : matches.length;
      const batch = document.createDocumentFragment();
      for (; index < end; index++) {
        const p = matches[index];
        if (p.auto && !unnamedHead && !query) {
          unnamedHead = true;
          batch.append(pplHead(`Who is this? ${fmtN(unnamed)} groups · Most photos first · Open a group to name it`));
        }
        batch.append(personCard(p));
      }
      more.before(batch);
      more.hidden = index >= matches.length;
      more.textContent = `Show more people (${fmtN(matches.length - index)} left)`;
    }
    cards.replaceChildren(more, ...out);
    for (const node of out) node.hidden = !!query;
    more.onclick = appendPage;
    appendPage();
  }
  if (hidden.length) {                    // folded away at the end; each one's own page has Unhide
    const d = el("details", "ppl-hidden"), list = el("div", "ppl-hidden-list");
    d.append(el("summary", null, `Hidden people (${fmtN(hidden.length)})`), list);
    for (const p of hidden) {
      const c = el("a", "fcard ppl-card"), cv = el("div", "cv");
      c.href = pplHref(p.id);
      if (p.cover) cv.append(pplFaceImg(pickCover(`person:${p.id}`, p.covers, p.cover)));   // a fresh one per visit
      c.append(cv, el("b", null, p.name), el("small", null, `${fmtN(p.photos)} photo${p.photos === 1 ? "" : "s"}`));
      list.append(c);
    }
    out.push(d);
  }
  if (D.loose > 0 || (D.never_grouped && D.faces)) {
    const g = el("button", "mx-btn small", D.never_grouped ? "Group unnamed faces…" : `Group ${fmtN(D.loose)} new faces…`);
    g.title = "Faces found since the last grouping that match nobody: put them in new “Unnamed” groups (takes a minute or two)";
    g.onclick = async () => {
      g.disabled = true;
      toast("Grouping new faces… this takes a minute or two");
      clearTimeout(toastTimer);
      try { const r = await post("/api/people/group", {}); toast(`Saved ${fmtN(r.groups)} new group${r.groups === 1 ? "" : "s"} (${fmtN(r.faces)} faces)`); load(); }
      catch (e) { g.disabled = false; toast(`Couldn't group: ${e.message}`); }
    };
    crumbs.append(g);
  }
  if (D.groups?.length) {
    out.push(pplHead(`Who is this? ${fmtN(D.groups_total)} group${D.groups_total === 1 ? "" : "s"} of unnamed faces`));
    for (const g of D.groups) {
      const c = el("div", "fcard ppl-group"), cv = el("div", "cv ppl-mosaic");
      cv.append(...g.show.map(id => pplFaceImg(id)));
      const nameBtn = el("button", "mx-btn small primary", "Name…");
      nameBtn.onclick = () => pplAskName(`Name these ${fmtN(g.n)} faces`, g.faces);
      const hide = el("button", "mx-btn small", "Hide");
      hide.title = "Not someone to name (strangers, posters, statues). Never shown again.";
      hide.onclick = () => pplReject(g.faces, `Hid a group of ${fmtN(g.n)} faces`);
      const acts = el("div", "ppl-acts");
      acts.append(nameBtn, hide);
      c.append(cv, el("small", null, `${fmtN(g.n)} faces`), acts);
      out.push(c);
    }
  }
  showPeople();
  if (mobile && search) search.oninput = () => showPeople(search.value.trim().toLowerCase());
}

function pplPreferences({ person, relations, closeness }) {
  const form = el("form", "ppl-prefs");
  form.setAttribute("aria-label", "Memory preferences");
  const pref = person.preferences;
  function choice(label, values, current) {
    const wrap = el("label", null, label), select = el("select");
    for (const value of values) select.add(new Option(value || "Not set", value || ""));
    select.value = current || "";
    wrap.append(select);
    form.append(wrap);
    return select;
  }
  const relation = choice("Relation", [null, ...relations], pref.relation);
  const level = choice("Closeness", closeness, pref.closeness);
  const mute = el("input"), label = el("label"), save = el("button", "mx-btn small primary", "Save");
  mute.type = "checkbox";
  mute.checked = pref.mute_memories;
  label.append(mute, "Don’t show in Memories");
  label.title = "Exclude photos of this person from Memories and Stories. Keep them in People and albums.";
  form.append(label, save);
  const changes = () => {
    const values = { relation: relation.value || null, closeness: level.value, mute_memories: mute.checked };
    return Object.fromEntries(Object.entries(values).filter(([key, value]) => pref[key] !== value));
  };
  const sync = () => { save.disabled = !Object.keys(changes()).length; };
  form.onchange = sync;
  sync();
  form.onsubmit = async event => {
    event.preventDefault();
    const delta = changes();
    if (save.disabled || !Object.keys(delta).length) return;
    for (const control of form.elements) control.disabled = true;
    try {
      const result = await post("/api/people/preferences", { id: person.id, changes: delta });
      Object.assign(pref, result.preferences);
      toast("Memory preferences saved");
    } catch (e) { toast(e.message); }
    finally {
      for (const control of form.elements) control.disabled = false;
      sync();
    }
  };
  return form;
}

function drawPerson(p, crumbs, cards) {
  const home = el("a", null, "People");
  home.href = "#people";
  const ren = el("button", "mx-btn small crumb-act", "Rename");
  ren.onclick = () => askText({
    title: "Rename", label: "Name", value: p.name, ok: "Rename",
    run: async name => { await post("/api/people/rename", { id: p.id, name }); toast(`Renamed to “${name}”`); load(); },
  });
  const mrg = el("button", "mx-btn small crumb-act", "Merge into…");
  mrg.onclick = () => pplPickMerge(p);
  const hid = el("button", "mx-btn small crumb-act", p.hidden ? "Unhide" : "Hide");
  hid.title = p.hidden ? "Show this person on People, in people albums and stories again"
    : "Keep this person off People, people albums and stories. Their photos and names stay as they are.";
  hid.onclick = () => pplSetHidden(p, !p.hidden);
  const find = el("button", "mx-btn small crumb-act", "Search…");
  find.title = `Search ${p.name}'s photos, e.g. “${p.name.split(" ")[0]} beach”`;
  find.onclick = () => { searchBox.value = `${p.name.split(" ")[0]} `; searchBox.focus(); };
  crumbs.append(home, el("i", null, "›"), el("span", null, p.name + (p.hidden ? " (hidden)" : "")), find, ren, mrg, hid);
  if (!p.suggested?.length) return;

  // Suggestions: click a face to mark "not them", then Confirm names the rest and hides the marked ones.
  const no = new Set();
  const tiles = p.suggested.map(s => {
    const b = el("button", "ppl-face");
    b.type = "button";
    b.title = `similarity ${s.score}`;
    b.append(pplFaceImg(s.face));
    b.onclick = () => { no.has(s.face) ? no.delete(s.face) : no.add(s.face); b.classList.toggle("no", no.has(s.face)); upd(); };
    return b;
  });
  const oks = [0, 1].map(() => el("button", "mx-btn small primary"));      // above the faces and again below them
  const upd = () => { for (const b of oks) b.textContent = `Confirm ${fmtN(tiles.length - no.size)} as ${p.name}${no.size ? ` · hide ${fmtN(no.size)}` : ""}`; };
  upd();
  const confirm = async () => {
    for (const b of oks) b.disabled = true;                                // one click, whichever button
    try {
      const yes = p.suggested.map(s => s.face).filter(f => !no.has(f));
      if (no.size) await post("/api/people/reject", { faces: [...no] });
      if (yes.length) await pplName(yes, null, p.id);
      else load();
    } finally { for (const b of oks) b.disabled = false; }
  };
  for (const b of oks) b.onclick = confirm;
  const more = p.suggested_total > p.suggested.length ? ` (first ${fmtN(p.suggested.length)} of ${fmtN(p.suggested_total)})` : "";
  const strip = el("div", "ppl-strip");
  strip.append(...tiles);
  const foot = el("div", "ppl-foot");
  foot.append(oks[1]);
  cards.replaceChildren(
    pplHead(`Is this ${p.name}?${more}`, el("small", "ppl-sub", "Click the faces that aren't, then confirm."), oks[0]),
    strip, foot);
}

/* ---------- People page search, hide, merge by picking (P2.4) ---------- */
function pplSearch(cards) {
  const q = el("input", "ppl-search");
  q.type = "search"; q.placeholder = "Find a person"; q.autocomplete = "off"; q.spellcheck = false;
  q.setAttribute("aria-label", "Find a person");
  q.oninput = () => {
    const t = q.value.trim().toLowerCase();
    for (const c of cards.querySelectorAll(".ppl-card[data-name]")) c.hidden = !!t && !c.dataset.name.includes(t);
    for (const h of cards.querySelectorAll(".ppl-head, .ppl-group, .ppl-hidden")) h.hidden = !!t;
  };
  return q;
}

async function pplSetHidden(p, hidden) {
  try {
    await post("/api/people/hide", { id: p.id, hidden });
    toast(hidden ? `Hid ${p.name}` : `${p.name} is back on People`, "Undo", async () => {
      await post("/api/people/hide", { id: p.id, hidden: !hidden });
      load();
    });
    if (hidden) location.hash = "#people"; else load();
  } catch (e) {
    toast(`Couldn't ${hidden ? "hide" : "unhide"}: ${e.message}`);
  }
}

// Merge: pick the person to keep from a list of faces (named first), instead of typing the exact name.
async function pplPickMerge(p) {
  let people;
  try { people = ((await (await fetch("/api/people")).json()).people || []).filter(q => q.id !== p.id); }
  catch (e) { return toast(`Couldn't load people: ${e.message}`); }
  if (!people.length) return toast("There is no one else to merge into");
  const scrim = el("div", "fb-scrim"), dlg = el("div", "fb-dialog pc ppl-pick");
  dlg.setAttribute("role", "dialog"); dlg.setAttribute("aria-modal", "true");
  const head = el("div", "fb-head"), q = el("input", "ppl-search"), list = el("div", "ppl-pick-list");
  head.append(el("h2", null, `Merge ${p.name} into…`));
  q.type = "search"; q.placeholder = "Find a person"; q.autocomplete = "off"; q.spellcheck = false;
  const close = () => { scrim.remove(); document.removeEventListener("keydown", key, true); };
  const key = e => { if (e.key === "Escape" && !scrim.hidden) { e.stopImmediatePropagation(); close(); } };
  const draw = () => {
    const t = q.value.trim().toLowerCase();
    list.replaceChildren(...people.filter(x => !t || x.name.toLowerCase().includes(t)).slice(0, 200).map(x => {
      const b = el("button", "ppl-pick-row");
      b.type = "button";
      const cv = el("span", "ppl-pick-face");
      if (x.cover) cv.append(pplFaceImg(x.cover));
      b.append(cv, el("b", null, x.name), el("small", null, `${fmtN(x.photos)} photo${x.photos === 1 ? "" : "s"}${x.hidden ? " · hidden" : ""}`));
      b.onclick = async () => {
        scrim.hidden = true;                           // the list would cover the question (same layer)
        const ok = await ask(`Merge ${p.name} into ${x.name}?`,
          `All of ${esc(p.name)}'s faces become ${esc(x.name)}'s, and “${esc(p.name)}” goes away. Photos are not touched.`, "Merge");
        if (!ok) { scrim.hidden = false; b.focus(); return; }          // back to the list, search kept
        close();
        try {
          const res = await post("/api/people/merge", { from: p.id, into: x.id });
          toast(`Merged ${fmtN(res.moved)} faces into ${res.name}`);
          location.hash = pplHref(x.id);
        } catch (e) { toast(`Couldn't merge: ${e.message}`); }
      };
      return b;
    }));
  };
  q.oninput = draw;
  const foot = el("div", "fb-foot"), cancel = el("button", "mx-btn", "Cancel");
  cancel.onclick = close;
  foot.append(el("span", "spacer"), cancel);
  const body = el("div", "ex-body");
  body.append(q, list);
  dlg.append(head, body, foot);
  scrim.append(dlg);
  scrim.onclick = e => { if (e.target === scrim) close(); };
  document.addEventListener("keydown", key, true);
  document.body.append(scrim);
  draw();
  q.focus();
}
