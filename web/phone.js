"use strict";
/* Connect Phone.
   On the computer: the ▯ button opens a QR code for http://<this computer's address>:8766/?t=<token> (photolib/phone.py).
   Scanning it on a phone on the same Wi-Fi or hotspot opens the mobile shell there (mobile.html).
   Uses globals from photos.js / organize.js / qr.js: $, post, toast, qrSVG. */

const PH = { el: $("#phonebox"), timer: 0, st: null, role: "guest", admins: 0, err: null };   // role: which code is shown (2.7d)

async function phOpen() {
  PH.el.hidden = false;
  try { PH.st = await (await fetch("/api/phone")).json(); } catch { PH.st = { on: false }; }
  if (!PH.st.on) return phConnect();
  phDraw();
  phPoll();
}

async function phConnect() {
  PH.err = null;
  try { PH.st = await post("/api/phone/connect", { role: PH.role }); }
  catch (e) { PH.st = e.body?.on ? e.body : { on: false, error: e.message }; PH.err = e.message; }   // Admin refused: still on, as Guest
  phDraw();
  phPoll();
}

// Switching to Admin makes a new single-use code; nobody already connected is disconnected.
async function phRole(role) {
  PH.role = role;
  PH.err = null;
  for (const b of PH.el.querySelectorAll("[data-role]")) b.setAttribute("aria-pressed", String(b.dataset.role === role));
  if (role === "admin" && PH.st?.on && !PH.st.admin_url) {
    try { PH.st = await post("/api/phone/code", { role }); }
    catch (e) { PH.st = e.body?.on ? e.body : PH.st; PH.err = e.message; }
  }
  phDraw();
}

function phPoll() {
  clearTimeout(PH.timer);
  if (PH.el.hidden) return;
  PH.timer = setTimeout(async () => {
    try { PH.st = await (await fetch("/api/phone")).json(); phDraw(); } catch { /* server stopped */ }
    phPoll();
  }, 3000);
}

function phDraw() {
  const s = PH.st || {}, qr = $("#ph-qr"), admin = PH.role === "admin";
  const url = admin ? s.admin_url : s.url;
  $("[data-act=disconnect]", PH.el).hidden = !s.on;
  $("[data-act=connect]", PH.el).hidden = s.on;
  $("#ph-warn").hidden = !(s.on && s.private === false);
  if (!s.on) {
    qr.replaceChildren();
    $("#ph-url").textContent = "";
    $("#ph-lead").textContent = s.error || "Not connected. Press Connect to show a new code.";
    $("#ph-status").textContent = "";
    return;
  }
  if (!url) {                                           // Admin: refused here, or the code was just used / lapsed
    qr.replaceChildren(); qr.dataset.url = "";
    if (s.admins > PH.admins) toast("Admin phone connected");
    $("#ph-lead").textContent = PH.err || (s.admins ? "The Admin code was used: that phone is connected as Admin. " +
      "Press Admin again for a code for another phone." : "The Admin code lapsed. Press Admin again for a new one.");
  } else {
    if (qr.dataset.url !== url) { qr.replaceChildren(qrSVG(url)); qr.dataset.url = url; }
    $("#ph-lead").textContent = (admin
      ? "Admin: this code works once, for the next phone that scans it, within " +
        `${Math.ceil((s.admin_expires_in || 0) / 60)} min. That phone can also move, delete, restore and approve ` +
        `(all undoable). Shutdown, Rescan, ${PLATFORM.file_manager} and Export stay on this computer.`
      : "Guest: scan this with the phone's camera. It can look through the library, favourite, rate, rotate, " +
        "keep albums and upload into Inbox; it can't move or delete anything.") +
      " The phone must be on the same Wi-Fi as this computer, or this computer on the phone's hotspot." +
      (PLATFORM.os === "win32" ? " On Windows, allow Python through the firewall when asked, and set this Wi-Fi " +
        "to a Private network: a Public one blocks phones." : "");
  }
  PH.admins = s.admins || 0;
  $("#ph-url").textContent = `http://${s.ip}:${s.port}/`;
  $("#ph-warn").textContent = `${s.ip} is not a home-network address, and the connection isn't encrypted. ` +
    "Use this only on your own Wi-Fi or your own hotspot.";
  const n = (k, w) => `${k} ${w}${k === 1 ? "" : "s"}`;
  $("#ph-status").textContent = (s.phones ? [s.guests && n(s.guests, "guest"), s.admins && n(s.admins, "admin")]
    .filter(Boolean).join(" · ") + " connected" : "No phone connected yet") +
    ` · stops after ${s.idle_minutes} minutes without use, or when you press Disconnect`;
}

PH.el.addEventListener("click", async e => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  const role = e.target.closest("[data-role]")?.dataset.role;
  if (role) return phRole(role);
  if (act === "close" || e.target === PH.el) { PH.el.hidden = true; clearTimeout(PH.timer); }
  else if (act === "connect") phConnect();
  else if (act === "disconnect") {
    try { PH.st = await post("/api/phone/disconnect", {}); } catch (err) { toast(`Couldn't disconnect: ${err.message}`); }
    phDraw();
    toast("Disconnected: the phone's page stops working");
  }
});
$("#phone").addEventListener("click", phOpen);
window.addEventListener("keydown", e => {             // the window holds the keyboard while it is open
  if (PH.el.hidden) return;
  if (e.key === "Escape") { PH.el.hidden = true; clearTimeout(PH.timer); }
  e.stopImmediatePropagation();
}, true);
