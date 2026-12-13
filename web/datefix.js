/* Fix date (P3.1): one box takes a new date ("2019-07-04 18:30") or a shift ("+5h30m", "-1d") for the photo in the
   viewer or the selection. Files stay where they are; the toast's Undo puts the dates back. */
const dfxPad = x => String(x).padStart(2, "0");

function dfxOpen(ids) {
  if (!ids.length) return;
  const k = S.D.id.indexOf(ids[0]), t = k >= 0 ? S.D.t[k] : null;      // S.D.t: seconds
  const d = t != null ? new Date(t * 1000) : null, n = ids.length;
  askText({
    title: n > 1 ? `Fix the date of ${fmtN(n)} items` : "Fix the date",
    label: "A new date (2019-07-04 18:30) or a shift (+5h30m, -1d)" + (n > 1 ? ". A shift keeps their order." : ""),
    value: d ? `${d.getFullYear()}-${dfxPad(d.getMonth() + 1)}-${dfxPad(d.getDate())} ${dfxPad(d.getHours())}:${dfxPad(d.getMinutes())}` : "",
    ok: "Fix date",
    run: async v => {
      const r = await post("/api/date/fix", { ids, ...(/^[+-]/.test(v) ? { shift: v } : { date: v }) });
      if (!r.changed) {
        toast(r.undated ? "No date to shift: give them a date instead" : "Nothing changed");
        return;
      }
      const skipped = r.undated + r.out_of_range;
      toast(`Date fixed on ${fmtN(r.changed)} item${r.changed > 1 ? "s" : ""}` + (skipped ? ` (${fmtN(skipped)} skipped)` : ""),
        "Undo", async () => {
          try { await post("/api/date/undo", { batch: r.batch }); toast("Dates put back"); }
          catch (e) { toast(`Couldn't undo: ${e.message}`); }
          reloadView();
        });
      reloadView();
    },
  });
}

LB.el.addEventListener("click", e => {
  if (e.target.closest("[data-act=datefix]") && LB.i >= 0) dfxOpen([S.D.id[LB.i]]);
});
$("#selbar").addEventListener("click", e => {
  if (e.target.closest("[data-act=datefix]")) dfxOpen([...SEL]);
});
