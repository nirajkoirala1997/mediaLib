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
  info.hidden = true;
  cards.replaceChildren();
  if (r.personId && D.person) return drawPerson(D.person, crumbs, cards);

  PPL_LIST = D.people || [];
  crumbs.append(el("span", null, "People"),
    el("small", "ppl-sub", D.faces ? `${fmtN(D.faces)} faces in ${fmtN(D.scanned)} scanned photos · ${fmtN(D.named)} named`
      : ""));                       // none yet: the empty state below explains why

  const out = [];
  let unnamedHead = false;
  for (const p of PPL_LIST) {
    if (p.auto && !unnamedHead) {
      unnamedHead = true;
      out.push(pplHead(`Who is this? ${fmtN(PPL_LIST.filter(q => q.auto).length)} groups of faces, saved once: open one and Rename it`));
    }
    const c = el("a", "fcard ppl-card"), cv = el("div", "cv");
    c.href = pplHref(p.id);
    if (p.cover) cv.append(pplFaceImg(p.cover));
    const meta = [`${fmtN(p.photos)} photo${p.photos === 1 ? "" : "s"}`,
      p.suggested ? `${fmtN(p.suggested)} to check` : ""].filter(Boolean).join(" · ");
    c.append(cv, el("b", null, p.name), el("small", null, meta));
    out.push(c);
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
  cards.replaceChildren(...out);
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
  mrg.onclick = () => askText({
    title: `Merge ${p.name} into…`, label: "The person to keep (name)", value: "", ok: "Merge",
    run: async name => {
      const people = (await (await fetch("/api/people")).json()).people || [];
      const into = people.find(q => q.name.toLowerCase() === name.trim().toLowerCase() && q.id !== p.id);
      if (!into) throw new Error(`no other person called “${name}”`);
      const res = await post("/api/people/merge", { from: p.id, into: into.id });
      toast(`Merged ${fmtN(res.moved)} faces into ${res.name}`);
      location.hash = pplHref(into.id);
    },
  });
  const find = el("button", "mx-btn small crumb-act", "Search…");
  find.title = `Search ${p.name}'s photos, e.g. “${p.name.split(" ")[0]} beach”`;
  find.onclick = () => { searchBox.value = `${p.name.split(" ")[0]} `; searchBox.focus(); };
  crumbs.append(home, el("i", null, "›"), el("span", null, p.name), find, ren, mrg);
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
  const ok = el("button", "mx-btn small primary");
  const upd = () => { ok.textContent = `Confirm ${fmtN(tiles.length - no.size)} as ${p.name}${no.size ? ` · hide ${fmtN(no.size)}` : ""}`; };
  upd();
  ok.onclick = async () => {
    const yes = p.suggested.map(s => s.face).filter(f => !no.has(f));
    if (no.size) await post("/api/people/reject", { faces: [...no] });
    if (yes.length) await pplName(yes, null, p.id);
    else load();
  };
  const more = p.suggested_total > p.suggested.length ? ` (first ${fmtN(p.suggested.length)} of ${fmtN(p.suggested_total)})` : "";
  const strip = el("div", "ppl-strip");
  strip.append(...tiles);
  cards.replaceChildren(
    pplHead(`Is this ${p.name}?${more}`, el("small", "ppl-sub", "Click the faces that aren't, then confirm."), ok),
    strip);
}
