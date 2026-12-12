/* Keyboard shortcut sheet (P1.4): "?" or the sidebar's Shortcuts button.
   SHORTCUTS is the one list of the keys photos.js, organize.js and stories.js handle; tests/test_shortcuts.py
   checks each entry against those handlers, so a key added or removed there must be added or removed here. */
const SHORTCUTS = [
  ["Everywhere", [
    ["/", "Search"],
    ["Esc", "Close, or go up a level"],
    ["+ / −", "Bigger or smaller tiles"],
    ["?", "This list"],
  ]],
  ["Selecting", [
    ["MOD A", "Select all"],
    ["Esc", "Clear the selection"],
    ["M", "Move the selection to…"],
    ["TRASH", "Move to Trash"],
    ["MOD Z", "Undo the last move"],
  ]],
  ["Viewer", [
    ["← →", "Previous / next"],
    ["I", "Info"],
    ["Z", "Zoom"],
    ["S", "Slideshow"],
    ["F", "Favourite"],
    ["0 – 5", "Star rating"],
    ["R", "Rotate right"],
    ["⇧R or L", "Rotate left"],
    ["W", "Who is this?"],
    ["M", "Move to…"],
    ["TRASH", "Move to Trash"],
  ]],
  ["Videos in the viewer", [
    ["Space", "Play / pause"],
    ["M", "Mute"],
    ["← →", "Back / forward 5 s"],
    ["⇧← ⇧→", "Previous / next"],
    ["⇧M", "Move to…"],
  ]],
  ["Stories", [
    ["Space", "Pause / play"],
    ["← →", "Previous / next"],
    ["F", "Favourite"],
    ["M", "Mute"],
    ["Esc", "Close"],
  ]],
];

function shortcutLabel(k) {                    // the computer Photos runs on decides ⌘ or Ctrl (photos.js PLATFORM)
  const mac = PLATFORM.os === "darwin";
  return k === "TRASH" ? trashKeyLabel() : k.replace("MOD ", mac ? "⌘" : "Ctrl+");
}

let shortcutSheet = null;
function toggleShortcuts(open = !shortcutSheet) {
  if (!open) { shortcutSheet?.remove(); shortcutSheet = null; return; }
  if (shortcutSheet) return;
  const box = el("div", "kb-sheet");
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-label", "Keyboard shortcuts");
  const card = el("div", "kb-card");
  const head = el("div", "kb-head");
  head.append(el("h2", null, "Keyboard shortcuts"));
  const x = el("button", "mx-icon");
  x.setAttribute("aria-label", "Close");
  x.innerHTML = icon("x");
  x.onclick = () => toggleShortcuts(false);
  head.append(x);
  card.append(head);
  const cols = el("div", "kb-cols");
  for (const [title, rows] of SHORTCUTS) {
    const sec = el("section");
    sec.append(el("h3", null, title));
    const dl = el("dl");
    for (const [k, what] of rows) dl.append(el("dt", null, shortcutLabel(k)), el("dd", null, what));
    sec.append(dl);
    cols.append(sec);
  }
  card.append(cols);
  box.append(card);
  box.addEventListener("click", e => { if (e.target === box) toggleShortcuts(false); });
  document.body.append(box);
  shortcutSheet = box;
  x.focus();
}

document.addEventListener("keydown", e => {
  if (shortcutSheet) {                         // the sheet owns the keyboard while open
    if (e.key === "Escape" || e.key === "?") { toggleShortcuts(false); e.preventDefault(); e.stopImmediatePropagation(); }
    return;
  }
  if (e.key !== "?" || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.target instanceof Element && e.target.closest("input, textarea, select, [contenteditable]")) return;
  if (!STP.hidden) return;                     // a story is playing: its keys
  e.preventDefault();
  toggleShortcuts(true);
}, true);
$("#shortcuts")?.addEventListener("click", () => toggleShortcuts());
