"use strict";
/* Personal: the password-locked tier (#personal). Hide asks "Hidden or Personal?" (hidden.js calls perChooseTier).
   The server holds the password (scrypt) and a session cookie this page can't read. Locked, /api/personal answers
   401 and every Personal id or thumbnail answers 404, so this page only ever learns "locked".
   Desktop and Admin phones; a Guest never sees it (the server refuses it either way).
   Its dialog and panel are built here (no ids), so index.html and mobile.html need nothing but the buttons.
   Uses globals from photos.js / organize.js: S, LB, route, post, esc, toast, reloadView, closeLB, NO_ITEMS, icon, $.
   Prefix: per. */

const PER = { st: null, panel: null, dlg: null, poll: 0 };

async function perStatus() {
  try {
    const r = await fetch("/api/personal/status", { cache: "no-store" });
    PER.st = r.ok ? await r.json() : null;
  } catch { PER.st = null; }
  return PER.st;
}

/* A small modal: a title, a message, password fields or a list of choices. Resolves with
   {field: value} / the choice's key, or null on Cancel / Esc. `run(values)` may throw: the error shows, it stays open. */
function perDialog({ title, html = "", fields = [], choices = null, ok = "OK", run = null }) {
  PER.dlg?.remove();
  const scrim = document.createElement("div");
  scrim.className = "fb-scrim per-scrim";
  const box = document.createElement("form");
  box.className = "fb-dialog pc per-dialog";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  box.innerHTML = `<div class="fb-head"><h2></h2></div><div class="per-msg"></div>
    <div class="per-fields"></div><div class="per-choices"></div><p class="per-err" role="alert"></p>
    <div class="fb-foot"><span class="spacer"></span><button type="button" class="mx-btn" data-per="no">Cancel</button>
    <button type="submit" class="mx-btn primary" data-per="yes"></button></div>`;
  box.querySelector("h2").textContent = title;
  box.querySelector(".per-msg").innerHTML = html;
  const err = box.querySelector(".per-err");
  for (const f of fields) {
    const lab = document.createElement("label");
    lab.className = "per-field";
    lab.innerHTML = `<span></span><input type="password" autocomplete="off" autocapitalize="off" spellcheck="false">`;
    lab.firstChild.textContent = f.label;
    lab.lastChild.name = f.name;
    box.querySelector(".per-fields").append(lab);
  }
  const yes = box.querySelector("[data-per=yes]");
  yes.textContent = ok;
  if (choices) yes.hidden = true;
  scrim.append(box);
  document.body.append(scrim);
  PER.dlg = scrim;
  return new Promise(resolve => {
    const done = v => { scrim.remove(); if (PER.dlg === scrim) PER.dlg = null; resolve(v); };
    for (const c of choices || []) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "per-choice";
      b.innerHTML = `${icon(c.icon)}<span><b></b><small></small></span>`;
      b.querySelector("b").textContent = c.title;
      b.querySelector("small").textContent = c.text;
      b.onclick = () => done(c.key);
      box.querySelector(".per-choices").append(b);
    }
    box.querySelector("[data-per=no]").onclick = () => done(null);
    scrim.addEventListener("mousedown", e => { if (e.target === scrim) done(null); });
    box.addEventListener("keydown", e => { if (e.key === "Escape") { e.stopPropagation(); done(null); } });
    box.addEventListener("submit", async e => {
      e.preventDefault();
      const vals = Object.fromEntries([...box.querySelectorAll("input")].map(i => [i.name, i.value]));
      if (!run) return done(vals);
      yes.disabled = true;
      err.textContent = "";
      try { done(await run(vals) ?? vals); }
      catch (x) {
        err.textContent = x.message;
        yes.disabled = false;
        box.querySelector("input")?.select();
      }
    });
    (box.querySelector("input") || box.querySelector(".per-choice") || yes).focus();
  });
}

const PER_NOTE = "Personal is locked with a password everywhere in photolib: on this computer, on phones, in " +
  "search, people, albums and backups views. <b>The files themselves are not encrypted.</b> They sit on the drive in " +
  "a hidden folder, so anyone holding the drive can still open them, unless the drive itself is encrypted " +
  "(FileVault, BitLocker). Backups (Vaults &amp; Mirrors) copy them too. There is no way to recover a forgotten password " +
  "here: the photos stay on the drive, but the app can't open Personal without it.";

async function perSetup() {
  return perDialog({
    title: "Set a Personal password", ok: "Set password and unlock",
    html: `<p>${PER_NOTE}</p>`,
    fields: [{ name: "password", label: "Password" }, { name: "confirm", label: "Type it again" }],
    run: v => post("/api/personal/setup", v),
  });
}

async function perUnlock() {
  return perDialog({
    title: "Unlock Personal", ok: "Unlock",
    fields: [{ name: "password", label: "Password" }],
    run: v => post("/api/personal/unlock", v),
  });
}

// True once Personal is unlocked here (asks for the password, or to set one, if needed).
async function perEnsureUnlocked() {
  const st = await perStatus();
  if (!st) return false;
  if (st.unlocked) return true;
  const r = st.configured ? await perUnlock() : await perSetup();
  await perStatus();
  return !!r && !!PER.st?.unlocked;
}

// Hide: "Hidden" or "Personal". null when cancelled.
function perChooseTier(n) {
  return perDialog({
    title: `Hide ${n > 1 ? `${n} items` : "this item"}`,
    choices: [
      { key: "hidden", icon: "eyeoff", title: "Hidden",
        text: "Moves out of your main timeline and albums. Visible in Hidden. Not locked: guest phones never see it." },
      { key: "personal", icon: "lock", title: "Personal (locked)",
        text: "Password-protected space only you and your partner can open." },
    ],
  });
}

// ---- the #personal view: lock screen, or the unlocked bar ----
function perPanel() {
  if (PER.panel) return PER.panel;
  const p = document.createElement("section");
  p.className = "per-panel";
  p.hidden = true;
  $("#scroller").prepend(p);
  PER.panel = p;
  return p;
}

function perClear() {
  if (!LB.el.hidden) closeLB(true);
  S.rawD = S.D = NO_ITEMS();
}

function perDraw() {
  const p = perPanel(), st = PER.st;
  if (route().view !== "personal" || !st) { p.hidden = true; return; }
  p.hidden = false;
  if (st.unlocked) {
    p.className = "per-panel open";
    p.innerHTML = `${icon("lock")}<b>Personal · Unlocked</b><span class="per-sub">Locks by itself after 15 minutes ` +
      `without use</span><span class="spacer"></span><button type="button" class="mx-btn small" data-per="pw">Change ` +
      `password…</button><button type="button" class="mx-btn small primary" data-per="lock">Lock now</button>`;
    return;
  }
  p.className = "per-panel locked";
  p.innerHTML = `<div class="per-lock">${icon("lock")}<h2>${st.configured ? "Personal is locked" : "Set up Personal"}</h2>
    <p>${st.configured ? "Enter your password to see these photos." : PER_NOTE}</p>
    <form class="per-form"><input type="password" name="password" autocomplete="off" placeholder="Password"
      aria-label="Password">${st.configured ? "" : '<input type="password" name="confirm" autocomplete="off" ' +
      'placeholder="Type it again" aria-label="Type the password again">'}
    <button class="mx-btn primary" type="submit">${st.configured ? "Unlock" : "Set password"}</button></form>
    <p class="per-err" role="alert"></p></div>`;
  const f = $(".per-form", p);
  f.addEventListener("submit", async e => {
    e.preventDefault();
    const vals = Object.fromEntries([...f.querySelectorAll("input")].map(i => [i.name, i.value]));
    try {
      await post(st.configured ? "/api/personal/unlock" : "/api/personal/setup", vals);
    } catch (x) {
      $(".per-err", p).textContent = x.message;
      f.querySelector("input").select();
      return;
    }
    await perSync(true);
  });
  setTimeout(() => f.querySelector("input")?.focus(), 0);
}

async function perLock() {
  try { await post("/api/personal/lock", {}); } catch { /* locked either way once the cookie is gone */ }
  perClear();
  await perSync(true);
  toast("Personal is locked");
}

async function perChangePassword() {
  const r = await perDialog({
    title: "Change Personal password", ok: "Change",
    html: "<p>Every other device with Personal open is locked when you change it.</p>",
    fields: [{ name: "current", label: "Current password" }, { name: "password", label: "New password" },
             { name: "confirm", label: "New password again" }],
    run: v => post("/api/personal/password", v),
  });
  if (r) toast("Password changed");
}

// Read the status, redraw the panel, and (reload) the grid when it changed.
async function perSync(reload = false) {
  const was = PER.st?.unlocked;
  await perStatus();
  if (route().view === "personal" && was && !PER.st?.unlocked) { perClear(); reload = true; }   // auto-locked
  perDraw();
  if (reload && route().view === "personal") await reloadView();
}

document.addEventListener("click", e => {
  const a = e.target.closest?.("[data-per]")?.dataset.per;
  if (a === "lock") perLock();
  else if (a === "pw") perChangePassword();
});
function perRoute() {
  clearInterval(PER.poll);
  const inView = route().view === "personal";
  if (inView) {
    perSync();
    PER.poll = setInterval(() => perSync(), 60_000);       // shows the lock screen once it auto-locks
  } else {
    if (PER.inView) perClear();                            // left Personal: its photos leave memory
    perDraw();
  }
  PER.inView = inView;
}
addEventListener("hashchange", perRoute);
perRoute();

// A Guest phone has no Personal (the server refuses it): a typed #personal goes to the Library hub.
function perGuestGuard() {
  if (document.body.classList.contains("guest") && location.hash === "#personal") location.replace("#library");
}
addEventListener("hashchange", perGuestGuard);
