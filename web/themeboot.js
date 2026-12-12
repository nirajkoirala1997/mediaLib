"use strict";
/* The theme, set before first paint (index.html, mobile.html and storage.html load this in <head>, blocking).
   One list of theme keys for all three pages, so a new theme never flashes the default on reload.
   Theme families come as a day and a dusk mode (THEME_PAIR); a glass family also sets data-surface="glass",
   which the glass layer in tokens.css / photos.css keys on. With no saved choice, the Oasis family follows the
   system's light or dark setting (photos.js applyTheme keeps following it until the user picks).
   Globals: THEME_KEYS, THEME_PAIR, THEME_GLASS, themeAuto, themeSet. */

const THEME_KEYS = ["oasis-dusk", "oasis-day", "dark", "oled", "light", "warm", "slate"];
const THEME_PAIR = { "oasis-dusk": "oasis-day", "oasis-day": "oasis-dusk" };   // the sun/moon toggle's other mode
const THEME_GLASS = new Set(["oasis-dusk", "oasis-day"]);
const themeAuto = () => matchMedia("(prefers-color-scheme: light)").matches ? "oasis-day" : "oasis-dusk";
function themeSet(t) {
  if (!THEME_KEYS.includes(t)) t = themeAuto();
  const root = document.documentElement;
  root.dataset.theme = t;
  if (THEME_GLASS.has(t)) root.dataset.surface = "glass"; else delete root.dataset.surface;
  return t;
}
// Before theme families, the page saved the default theme on every visit, so a saved key didn't mean a choice.
// Once, forget it: from here on localStorage.theme is written only when the user picks (photos.js).
if (localStorage.themeV !== "2") { localStorage.removeItem("theme"); localStorage.themeV = "2"; }
themeSet(localStorage.theme);
