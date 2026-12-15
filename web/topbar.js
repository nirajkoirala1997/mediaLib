/* Desktop top bar: search rests as an icon and opens on hover (a click, "/" or Tab open it too), with one Filters
   panel inside it. Whatever is active shows as chips beside the closed icon; a chip's ✕ removes it.
   photos.js owns search and the filter values (#ftype, #fstars, #ffrom, #fto) and calls barSync() when they change. */
const BAR_IN = 100, BAR_OUT = 500;       // ms: a pointer passing by doesn't open it; a short slip off doesn't close it
const barRest = $(".tb-rest"), barChips = $("#fchips");
let barT = 0;

function barOpen() {
  clearTimeout(barT);
  searchForm.classList.add("open");
}
// Open stays open under the pointer, with the panel open, while typing or on a keyboard-focused control.
function barHeld() {
  return !sPanel.hidden || searchForm.matches(":hover") || document.activeElement === searchModel || Boolean(searchForm.querySelector(":focus-visible"));
}
function barLater() {
  clearTimeout(barT);
  barT = setTimeout(() => { if (!barHeld()) searchForm.classList.remove("open"); }, BAR_OUT);
}
searchForm.addEventListener("pointerenter", e => {
  if (e.pointerType !== "mouse") return;
  clearTimeout(barT);
  if (!searchForm.classList.contains("open")) barT = setTimeout(barOpen, BAR_IN);
});
searchForm.addEventListener("pointerleave", barLater);
searchForm.addEventListener("focusin", barOpen);
searchForm.addEventListener("focusout", barLater);
new MutationObserver(barLater).observe(sPanel, { attributes: true, attributeFilter: ["hidden"] });
$("#sopen").addEventListener("click", () => {
  barOpen();
  if (!searchBox.hidden) searchBox.focus();
});
// After a search the field lets go, so it can fold into its chip.
searchForm.addEventListener("submit", () => { if (searchBox.value.trim()) searchBox.blur(); });
searchModel.addEventListener("change", () => searchModel.blur());

/* ---------- panel: buttons that set the hidden selects ---------- */
const barSet = (node, v) => { node.value = v; node.dispatchEvent(new Event("change")); };
for (const seg of sPanel.querySelectorAll(".sp-seg")) {
  const sel = document.getElementById(seg.dataset.for);
  for (const o of sel.options) {
    const b = el("button", null, sel === fStars && o.value !== "0" ? `${o.text} ★` : o.text);
    b.type = "button";
    b.dataset.v = o.value;
    b.onclick = () => barSet(sel, o.value);
    seg.append(b);
  }
}

/* ---------- chips ---------- */
function barChip(text, what, clear, cls = "one") {
  const b = el("button", `tb-chip ${cls}`);
  b.type = "button";
  b.append(el("span", null, text));
  b.insertAdjacentHTML("beforeend", icon("x"));
  b.title = `Remove ${what}: ${text}`;
  b.setAttribute("aria-label", b.title);
  b.onclick = clear;
  return b;
}
function barDates() {
  const f = d => DATEF.format(new Date(d + "T00:00:00")), a = fFrom.value, b = fTo.value;
  return a && b ? (a === b ? f(a) : `${f(a)} – ${f(b)}`) : a ? `From ${f(a)}` : `Until ${f(b)}`;
}
function barSync() {
  for (const b of sPanel.querySelectorAll(".sp-seg button"))
    b.setAttribute("aria-pressed", String(document.getElementById(b.parentNode.dataset.for).value === b.dataset.v));
  const r = route(), chips = [];
  if (!sDates.hidden) {                                    // views without filters (Albums, Settings…) show none
    if (fType.value !== "all") chips.push(barChip(fType.selectedOptions[0].text, "filter", () => barSet(fType, "all")));
    if (fStars.value !== "0") chips.push(barChip(`${fStars.selectedOptions[0].text} ★`, "filter", () => barSet(fStars, "0")));
    if (fFrom.value || fTo.value) chips.push(barChip(barDates(), "dates", () => { fFrom.value = ""; barSet(fTo, ""); }));
  }
  if (chips.length) {                                      // no room for them all: one button that opens the panel
    const few = el("button", "tb-chip few", `Filters · ${chips.length}`);
    few.type = "button";
    few.onclick = e => { e.stopPropagation(); barOpen(); if (sPanel.hidden) sDates.click(); };
    chips.push(few);
  }
  if (r.view === "search") chips.unshift(barChip(r.q, "search", goUpView, "q"));
  barChips.replaceChildren(...chips);
  requestAnimationFrame(barFit);                           // after the caller has set the count
}
function barFit() {
  barChips.classList.remove("tight");
  barChips.classList.toggle("tight", barRest.scrollWidth > barRest.clientWidth + 1);
}
new ResizeObserver(barFit).observe(barRest);
