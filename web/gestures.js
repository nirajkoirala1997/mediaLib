"use strict";
/* Gesture maths for the mobile shell. Pure functions only, no DOM: mobile.js feeds them touch numbers
   and applies what comes back. tests/test_gestures.py runs them in headless Firefox. One global: G. */

const G = {
  /* Grid pinch: the column count for a pinch that started at `cols0` and has scaled by `scale`
     (fingers apart > 1 = bigger photos = fewer columns). */
  colStep(cols0, scale, min = 2, max = 7) {
    if (!(scale > 0)) return cols0;
    return Math.min(max, Math.max(min, Math.round(cols0 / scale)));
  },

  /* What is left for the live CSS scale once the grid has re-laid out at `cols` (so the step doesn't jump),
     kept subtle at the ends of the range. */
  residual(cols0, cols, scale, lo = 0.75, hi = 1.33) {
    return Math.min(hi, Math.max(lo, scale * cols / cols0));
  },

  /* Grid pinch anchor: the scrollTop that puts the same photo back under the fingers after a re-layout.
     rowY: the photo's new row top inside the grid; cell: new tile size; frac: where in the tile the fingers were
     (0 top … 1 bottom); midY: the fingers' height inside the scroller; gridTop: the grid's offset in the scroller. */
  keepUnder(rowY, cell, frac, midY, gridTop = 0) {
    return Math.max(0, gridTop + rowY + frac * cell - midY);
  },

  clampScale(s, min = 1, max = 4) { return Math.min(max, Math.max(min, s)); },

  /* Viewer zoom about a point: the pan that keeps the point under the fingers (fx, fy, measured from the
     centre of the photo's box) still under them when the scale goes from s0 to s1. */
  zoomAt(s0, px, py, fx, fy, s1) {
    const k = s1 / s0;
    return { x: fx - (fx - px) * k, y: fy - (fy - py) * k };
  },

  /* Keep a zoomed photo covering its box: w × h is the photo at scale 1, bw × bh the box. */
  clampPan(px, py, s, w, h, bw, bh) {
    const mx = Math.max(0, (w * s - bw) / 2), my = Math.max(0, (h * s - bh) / 2);
    return { x: Math.min(mx, Math.max(-mx, px)), y: Math.min(my, Math.max(-my, py)) };
  },

  /* Swipe between photos on release: -1 previous, 1 next, 0 snap back. dx in px (finger moved right > 0),
     vx in px/ms, width of the viewer. A flick counts even if short; you can't go past either end. */
  swipe(dx, vx, width, hasPrev, hasNext) {
    const far = Math.abs(dx) > width * 0.25, flick = Math.abs(vx) > 0.45 && Math.abs(dx) > 24;
    if (!(far || flick)) return 0;
    const dir = dx < 0 ? 1 : -1;
    return (dir === 1 ? hasNext : hasPrev) ? dir : 0;
  },

  /* Rubber band past the first or last photo. */
  resist(dx, free) { return free ? dx : dx * 0.3; },

  /* Drag down to close: far enough, or a downward flick. */
  dismiss(dy, vy, height) { return dy > Math.min(140, height * 0.18) || (vy > 0.5 && dy > 30); },

  /* How faded the viewer's backdrop is while dragging down (1 = solid). */
  dimFor(dy, height) { return Math.max(0.25, 1 - Math.max(0, dy) / (height * 0.6)); },
};
