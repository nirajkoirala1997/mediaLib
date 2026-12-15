"use strict";
/* One line-icon set for the desktop and the phone (24 × 24, 1.75 px round strokes, currentColor).
   Loaded first, right after <body>: it puts an SVG sprite in the page, so HTML writes
   <svg class="ic"><use href="#i-heart"/></svg> and scripts call icon("heart"). Filled states (favourite, stars)
   are CSS: `.on > .ic { fill: currentColor }`. Globals: ICONS, icon. */

const ICONS = {
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.75v2M12 19.25v2M2.75 12h2M19.25 12h2M5.46 5.46l1.41 1.41M17.13 17.13l1.41 1.41M5.46 18.54l1.41-1.41M17.13 6.87l1.41-1.41"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
  calendar: '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
  phone: '<rect x="6.5" y="2.75" width="11" height="18.5" rx="2.5"/><path d="M10.5 18h3"/>',
  upload: '<path d="M12 15.5V4M7.5 8.5 12 4l4.5 4.5"/><path d="M4.5 14.5v3a2.5 2.5 0 0 0 2.5 2.5h10a2.5 2.5 0 0 0 2.5-2.5v-3"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  drive: '<rect x="3.5" y="13" width="17" height="7" rx="2"/><path d="M5.5 13 8 5.5h8L18.5 13"/><path d="M16.5 16.5h.01"/>',
  minus: '<path d="M5.5 12h13"/>',
  pin: '<path d="M12 21s-6.5-6-6.5-11a6.5 6.5 0 0 1 13 0c0 5-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.5"/>',
  plus: '<path d="M12 5.5v13M5.5 12h13"/>',
  theme: '<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5a8.5 8.5 0 0 1 0 17z" fill="currentColor" stroke="none"/>',
  power: '<path d="M12 3.5v8"/><path d="M7.2 6.3a7.5 7.5 0 1 0 9.6 0"/>',
  x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  keyboard: '<rect x="2.75" y="6" width="18.5" height="12" rx="2.5"/><path d="M6.5 10h.01M10 10h.01M14 10h.01M17.5 10h.01M8 14.5h8"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  search: '<circle cx="10.75" cy="10.75" r="6.25"/><path d="m15.5 15.5 4.5 4.5"/>',
  library: '<rect x="3.5" y="7.5" width="13" height="13" rx="2.5"/><path d="M7.5 4.5h9.5a3 3 0 0 1 3 3V17"/>',
  folder: '<path d="M3.5 7.5A2 2 0 0 1 5.5 5.5h4l2 2.5h7a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
  move: '<path d="M3.5 7.5A2 2 0 0 1 5.5 5.5h4l2 2.5h7a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><path d="M9.5 13.5h6M13 11l2.5 2.5L13 16"/>',
  trash: '<path d="M4.5 7h15M9.5 7V4.75h5V7M6.5 7l.9 12.2a1.5 1.5 0 0 0 1.5 1.3h6.2a1.5 1.5 0 0 0 1.5-1.3L17.5 7"/><path d="M10.25 11v6M13.75 11v6"/>',
  eye: '<path d="M2.75 12S6.25 5.5 12 5.5 21.25 12 21.25 12 17.75 18.5 12 18.5 2.75 12 2.75 12z"/><circle cx="12" cy="12" r="3"/>',
  lock: '<rect x="5" y="10.5" width="14" height="10" rx="2.5"/><path d="M8.5 10.5V7.75a3.5 3.5 0 0 1 7 0v2.75M12 14.5v2.5"/>',
  eyeoff: '<path d="M9.9 5.75A9.3 9.3 0 0 1 12 5.5c5.75 0 9.25 6.5 9.25 6.5a16.6 16.6 0 0 1-2.6 3.35M6.4 7.4C4 9.05 2.75 12 2.75 12S6.25 18.5 12 18.5a9 9 0 0 0 4.6-1.25"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2M3.5 3.5l17 17"/>',
  restore: '<path d="M4.5 9.5h10a5 5 0 0 1 0 10H9"/><path d="M8 5.5 4.5 9.5 8 13.5"/>',
  heart: '<path d="M12 19.75s-7.75-4.5-7.75-10.25A4.25 4.25 0 0 1 12 7.1a4.25 4.25 0 0 1 7.75 2.4c0 5.75-7.75 10.25-7.75 10.25z"/>',
  star: '<path d="m12 3.75 2.5 5.2 5.7.75-4.15 3.95 1.05 5.65L12 16.55 6.9 19.3l1.05-5.65L3.8 9.7l5.7-.75z"/>',
  info: '<circle cx="12" cy="12" r="8.75"/><path d="M12 11v5.5"/><circle cx="12" cy="7.75" r=".6" fill="currentColor"/>',
  zoom: '<circle cx="10.75" cy="10.75" r="6.25"/><path d="m15.5 15.5 4.5 4.5M10.75 8.25v5M8.25 10.75h5"/>',
  rotate: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.8 3.8v4.6h-4.6"/>',
  "rotate-left": '<path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3"/><path d="M4.2 3.8v4.6h4.6"/><rect x="9.5" y="10" width="5" height="5" rx="1"/>',
  "rotate-right": '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.8 3.8v4.6h-4.6"/><rect x="9.5" y="10" width="5" height="5" rx="1"/>',
  clock: '<circle cx="12" cy="12" r="8.25"/><path d="M12 7.5V12l3 2"/>',
  more: '<circle cx="5.5" cy="12" r="1.4" fill="currentColor"/><circle cx="12" cy="12" r="1.4" fill="currentColor"/><circle cx="18.5" cy="12" r="1.4" fill="currentColor"/>',
  face: '<circle cx="12" cy="9.5" r="3.75"/><path d="M5 20a7 7 0 0 1 14 0"/><path d="M3.5 7V5a1.5 1.5 0 0 1 1.5-1.5h2M17 3.5h2A1.5 1.5 0 0 1 20.5 5v2"/>',
  play: '<path d="M7.5 5.2v13.6a.8.8 0 0 0 1.2.7l10.6-6.8a.8.8 0 0 0 0-1.4L8.7 4.5a.8.8 0 0 0-1.2.7z"/>',
  live: '<circle cx="12" cy="12" r="3"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="9" stroke-dasharray="1.2 2.6"/>',
  finder: '<path d="M3.5 7.5A2 2 0 0 1 5.5 5.5h4l2 2.5h7a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><circle cx="11.5" cy="13.25" r="2.5"/><path d="m13.4 15.1 1.9 1.9"/>',
  external: '<path d="M13.5 4.5h6v6M19.5 4.5 11 13"/><path d="M17.5 14v3.5a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2H10"/>',
  "chevron-left": '<path d="m14.5 5.5-6.5 6.5 6.5 6.5"/>',
  "chevron-right": '<path d="m9.5 5.5 6.5 6.5-6.5 6.5"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  flag: '<path d="M5.5 20.5V4.5M5.5 4.5h11l-2.5 4 2.5 4h-11"/>',
  "arrow-up-right": '<path d="M7.5 16.5 16.5 7.5M9 7.5h7.5V15"/>',
  scissors: '<circle cx="6.5" cy="7" r="2.5"/><circle cx="6.5" cy="17" r="2.5"/><path d="M8.6 8.4 19.5 17M8.6 15.6 19.5 7"/>',
  album: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="m3.5 16 4.6-4.6a1.5 1.5 0 0 1 2.1 0L15 16.2M13.5 14.6l1.6-1.6a1.5 1.5 0 0 1 2.1 0l3.3 3.3"/><circle cx="15.5" cy="8.75" r="1.25"/>',
  download: '<path d="M12 4v11.5M7.5 11 12 15.5l4.5-4.5"/><path d="M4.5 14.5v3a2.5 2.5 0 0 0 2.5 2.5h10a2.5 2.5 0 0 0 2.5-2.5v-3"/>',
  sparkle: '<path d="M11 3.5l1.9 5.2 5.1 1.9-5.1 1.9L11 17.7l-1.9-5.2L4 10.6l5.1-1.9z"/><path d="M18.25 15.25l.75 1.95 1.95.75-1.95.75-.75 1.95-.75-1.95-1.95-.75 1.95-.75z"/>',
  pause: '<path d="M8.5 5.5v13M15.5 5.5v13"/>',
  volume: '<path d="M4.5 9.5h3l4.5-4v13l-4.5-4h-3z"/><path d="M15.5 9a4.5 4.5 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11"/>',
  mute: '<path d="M4.5 9.5h3l4.5-4v13l-4.5-4h-3z"/><path d="m15.75 9.75 4.5 4.5M20.25 9.75l-4.5 4.5"/>',
  review: '<rect x="5" y="4.5" width="14" height="16" rx="2.5"/><path d="M9.25 4.5V3.25h5.5V4.5"/><path d="m9 12.75 2.1 2.1L15.25 10.5"/>',
  replay: '<path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3"/><path d="M4.2 3.8v4.6h4.6"/>',
  sliders: '<path d="M4 7.5h8.5M17.5 7.5H20M4 16.5h2.5M11.5 16.5H20"/><circle cx="15" cy="7.5" r="2.5"/><circle cx="9" cy="16.5" r="2.5"/>',
  sidebar: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M9.25 4.5v15"/>',
  people: '<circle cx="9" cy="8.5" r="3.25"/><path d="M3.5 19.25a5.5 5.5 0 0 1 11 0"/><circle cx="16.75" cy="9.25" r="2.5"/><path d="M16 14.3a4.5 4.5 0 0 1 4.75 4.95"/>',
};

/* Markup for one icon, for scripts building buttons: `${icon("heart")}` */
function icon(name, cls = "") {
  return `<svg class="ic${cls ? " " + cls : ""}" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><use href="#i-${name}"/></svg>`;
}

document.body.insertAdjacentHTML("afterbegin",
  '<svg xmlns="http://www.w3.org/2000/svg" style="position:absolute;width:0;height:0;overflow:hidden" aria-hidden="true">' +
  Object.entries(ICONS).map(([k, v]) => `<symbol id="i-${k}" viewBox="0 0 24 24">${v}</symbol>`).join("") + "</svg>");
