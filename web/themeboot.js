"use strict";
/* The theme, set before first paint (index.html, mobile.html and storage.html load this in <head>, blocking).
   One list of theme keys for all three pages, so a new theme never flashes the default on reload.
   Theme families come as a day and a dusk mode (THEME_PAIR); a glass family also sets data-surface="glass",
   which the glass layer in tokens.css / photos.css keys on. With no saved choice, the Oasis family follows the
   system's light or dark setting (photos.js applyTheme keeps following it until the user picks).
*/

// Each row contains the light and dark keys in that order. Keep saved keys stable.
const THEME_FAMILIES = [
  ["oasis-day", "oasis-dusk"],
  ["analog-day", "analog-dusk"],
  ["cafe-day", "cafe-dusk"],
  ["oled-day", "oled"],
  ["slate-day", "slate"],
];
const THEME_KEYS = THEME_FAMILIES.flat();
const THEME_PAIR = Object.fromEntries(THEME_FAMILIES.flatMap(([a, b]) => [[a, b], [b, a]]));
const THEME_GLASS = new Set(["oasis-day", "oasis-dusk", "analog-day", "analog-dusk", "cafe-day", "cafe-dusk"]);
const themeAuto = () => matchMedia("(prefers-color-scheme: light)").matches ? "oasis-day" : "oasis-dusk";
function themeSet(t) {
  if (!THEME_KEYS.includes(t)) t = themeAuto();
  const root = document.documentElement;
  root.dataset.theme = t;
  root.dataset.mode = THEME_FAMILIES.some(([light]) => light === t) ? "light" : "dark";
  if (THEME_GLASS.has(t)) root.dataset.surface = "glass"; else delete root.dataset.surface;
  return t;
}
// Before theme families, the page saved the default theme on every visit, so a saved key didn't mean a choice.
// Once, forget it: from here on localStorage.theme is written only when the user picks (photos.js).
if (localStorage.themeV !== "2") { localStorage.removeItem("theme"); localStorage.themeV = "2"; }
// Keep the preferred brightness when migrating retired palettes, including on the storage screen.
const RETIRED_THEMES = new Map([
  ["light", "oled-day"], ["dark", "oled"],
  ["warm", "analog-day"], ["warm-dusk", "analog-dusk"],
]);
if (RETIRED_THEMES.has(localStorage.theme)) localStorage.theme = RETIRED_THEMES.get(localStorage.theme);
themeSet(localStorage.theme);
