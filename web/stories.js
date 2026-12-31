"use strict";
/* Stories: today's curated slideshows from /api/memories → stories (photolib/stories.py).
   - a strip of story cards at the top of #photos (dismissible for the day), and in the phone's Library;
   - a full-screen player: segmented progress, tap left/right, hold to pause, swipe between stories, swipe down
     or Esc to close, muted video and Live Photo playback, Favourite, "See all", and an "All caught up" card.
   Which stories were watched is kept per day in localStorage, shared by the strip and the phone's Library.
   Uses globals from photos.js / organize.js: $, el, fmtN, S, space, scroller, route, hasFilter, render, drawMarks,
   reduceMotion, icon, toast. Top-level names here start with st / ST. */

const ST = { data: null, loading: null, list: [], k: 0, i: 0, t0: 0, elapsed: 0, dur: 4500, raf: 0,
             paused: false, hold: false, waiting: true, muted: true, ptr: null, holdTimer: 0, slides: 0 };
const ST_SLIDE_MS = 4500, ST_VIDEO_MAX_MS = 15000;
const ST_WHEN = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "long", year: "numeric" });

/* ---------- data and "watched" state ---------- */
function stLoad(force) {
  if (ST.loading && !force) return ST.loading;
  const pending = fetch("/api/memories").then(r => r.ok ? r.json() : null).then(d => {
    if (d && pending === ST.loading) stUse(d);
    return ST.data;
  }).catch(() => ST.data);
  ST.loading = pending;
  return pending;
}
function stRefreshPeople() {
  ST.data = null;
  storiesSync();
  stLoad(true).then(() => storiesSync());
}
function stUse(D) {                                     // memories.js hands over what it fetched too
  if (!D || !Array.isArray(D.stories)) return;
  ST.data = { ref: D.ref_date, stories: D.stories, events: D.events || [] };
}
const stRef = () => ST.data?.ref || "";
function stSeen() {
  try {
    const s = JSON.parse(localStorage.storiesSeen || "{}");
    return new Set(s.ref === stRef() ? s.ids : []);
  } catch { return new Set(); }
}
function stMarkSeen(id) {
  const seen = stSeen();
  if (seen.has(id)) return;
  seen.add(id);
  localStorage.storiesSeen = JSON.stringify({ ref: stRef(), ids: [...seen] });
  stPaintSeen();
}
const stAllSeen = () => { const s = stSeen(); return (ST.data?.stories || []).every(x => s.has(x.id)); };
const stThumb = h => `/thumb/${h}.webp`;

/* ---------- cards and strips ---------- */
function stCard(story, k, size) {
  const b = el("button", `st-card${size ? " " + size : ""}`);
  b.type = "button";
  b.dataset.k = k;
  b.dataset.sid = story.id;
  b.setAttribute("aria-label", `${story.title}. ${story.subtitle || ""}. ${story.n} photos`);
  const img = el("img");
  img.alt = ""; img.loading = "lazy"; img.decoding = "async"; img.src = stThumb(story.cover);
  img.srcset = `${stThumb(story.cover)} 320w, /prev/${story.cover}.webp 1600w`;  /* sharp on Retina at the big card sizes */
  img.sizes = "300px";
  const ticks = el("span", "st-ticks");
  for (let j = 0; j < Math.min(story.n, 14); j++) ticks.append(el("i"));
  const cap = el("span", "st-cap");
  cap.append(el("b", null, story.title), el("small", null, story.subtitle || ""));
  b.append(img, ticks, cap);
  return b;
}
function stDoneCard(size) {
  const d = el("div", `st-card st-caught${size ? " " + size : ""}`);
  d.setAttribute("role", "note");
  d.innerHTML = `<span class="st-badge">${icon("check")}</span>`;
  d.append(el("b", null, "All caught up"), el("small", null, "New stories tomorrow"));
  return d;
}
function stPaintSeen() {
  const seen = stSeen(), all = stAllSeen();
  for (const c of document.querySelectorAll(".st-card[data-sid]")) c.classList.toggle("seen", seen.has(c.dataset.sid));
  for (const row of document.querySelectorAll(".st-row")) {
    row.querySelector(".st-caught")?.remove();
    if (all && row.children.length) row.append(stDoneCard(row.dataset.size));
  }
  for (const b of document.querySelectorAll(".st-state")) b.hidden = !all;
}
/* A strip: heading, an optional "hide for today" button, a row of cards. Clicking a card opens the player there. */
function stStrip(title, { size = "", dismiss = false } = {}) {
  const wrap = el("div", "st-strip");
  const head = el("div", "st-head");
  const state = el("span", "st-state", "All caught up");
  head.append(el("h2", null, title), state);
  if (dismiss) {
    const x = el("button", "st-x");
    x.type = "button";
    x.title = "Hide today's stories";
    x.setAttribute("aria-label", "Hide today's stories until tomorrow");
    x.innerHTML = icon("x");
    x.onclick = () => { localStorage.storiesHidden = stRef(); storiesSync(); };
    head.append(x);
  }
  const row = el("div", "st-row");
  row.dataset.size = size;
  row.setAttribute("role", "list");
  row.append(...ST.data.stories.map((s, k) => stCard(s, k, size)));
  if (stMusicOn && ST.data.stories.length && !navigator.connection?.saveData)
    stWarmTrack(stMood(ST.data.stories[0]));
  function warmCard(e) {
    const card = e.target.closest(".st-card[data-k]");
    if (card && stMusicOn) stWarmTrack(stAutoTrack(ST.data.stories, +card.dataset.k));
  }
  row.addEventListener("pointerdown", warmCard);
  row.addEventListener("focusin", warmCard);
  row.addEventListener("click", e => {
    const c = e.target.closest(".st-card[data-k]");
    if (c) stOpen(+c.dataset.k, c);
  });
  wrap.append(head, row);
  return wrap;
}

/* The #photos strip lives in <main> just above #space, so it scrolls with the grid; photos.js measures the grid
   from space.offsetTop, so a strip appearing while scrolled moves scrollTop by the same amount (no jump). */
const stHome = $("#stories");
function storiesSync(fromLoad) {
  if (!stHome) return;
  const r = route();
  const want = r.view === "photos" && !hasFilter() && !!ST.data?.stories?.length && localStorage.storiesHidden !== stRef();
  const before = space.offsetTop, top0 = scroller.scrollTop;
  if (want && !stHome.firstChild) {
    const n = ST.data.stories.length;
    stHome.replaceChildren(stStrip(n === 1 ? "Today's story" : "Today's stories", { size: "compact", dismiss: true }));
  }
  if (!want) stHome.replaceChildren();
  stHome.hidden = !want;
  stPaintSeen();
  if (fromLoad) return;                                  // photos.js lays out and restores scroll itself
  // Set, not add: the browser's own scroll anchoring may already have moved scrollTop by some of this.
  const delta = space.offsetTop - before;
  if (delta && top0 > 0) scroller.scrollTop = top0 + delta;
  if (delta && S.D) { render(); drawMarks(); }
}

/* ---------- player ---------- */
const STP = el("div", "st-player");
STP.hidden = true;
STP.setAttribute("role", "dialog");
STP.setAttribute("aria-modal", "true");
STP.setAttribute("aria-label", "Story");
STP.innerHTML = `
  <div class="st-bg"><img alt=""></div>
  <div class="st-stage"></div>
  <div class="st-top">
    <div class="st-prog"></div>
    <div class="st-meta">
      <div class="st-title"><b></b><small></small></div>
      <button type="button" class="st-btn" data-st="music" aria-label="Music">♫</button>
      <button type="button" class="st-btn" data-st="mute" aria-label="Unmute" title="Sound (m)" hidden>${icon("mute")}</button>
      <button type="button" class="st-btn" data-st="pause" aria-label="Pause" title="Pause (Space)">${icon("pause")}</button>
      <button type="button" class="st-btn" data-st="close" aria-label="Close" title="Close (Esc)">${icon("x")}</button>
    </div>
  </div>
  <div class="st-bottom">
    <span class="st-when"></span>
    <button type="button" class="st-btn st-fav" data-st="fav" aria-label="Favourite" aria-pressed="false" title="Favourite (f)">${icon("heart", "fillable")}</button>
    <button type="button" class="st-pill" data-st="album" title="Keep this story's photos as an album">Save as album</button>
    <button type="button" class="st-pill" data-st="all">See all</button>
  </div>
  <button type="button" class="st-arrow prev" data-st="prevstory" aria-label="Previous story">${icon("chevron-left")}</button>
  <button type="button" class="st-arrow next" data-st="nextstory" aria-label="Next story">${icon("chevron-right")}</button>
  <div class="st-end" hidden>
    <div class="st-end-in">
      <span class="st-end-badge"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg></span>
      <h2>You're all caught up for today</h2>
      <p class="st-end-sum"></p>
      <div class="st-end-covers"></div>
      <div class="st-end-acts">
        <button type="button" class="mx-btn" data-st="replay">${icon("replay")}Replay</button>
        <button type="button" class="mx-btn primary" data-st="done">Done</button>
      </div>
    </div>
  </div>`;
document.body.append(STP);
const stStage = $(".st-stage", STP), stProg = $(".st-prog", STP), stEnd = $(".st-end", STP);
let stOpener = null;

const stStory = () => ST.list[ST.k];
const stPrev = (s, i) => `/prev/${s.slides.h[i]}.webp${s.slides.ro[i] ? `?r=${s.slides.ro[i]}` : ""}`;

// Stable theme IDs survive personalized titles. More specific cues override generic story types.
function stMood(s) {
  const theme = { golden: "sun", mountains: "wild", food: "home", celebrations: "party",
                  night: "night", pets: "play" }[s.id.split(":")[1]];
  if (s.kind === "theme" && theme) return theme;
  const words = [s.title, s.subtitle].join(" ");
  if (/\b(birthday|wedding|party|festival|celebrations?|graduation)\b/i.test(words)) return "party";
  if (/\b(beach|sunset|sunrise|ocean|coast|island)\b/i.test(words)) return "sun";
  if (/\b(night|midnight|after dark|skyline)\b/i.test(words)) return "night";
  if (/\b(mountains?|forest|hiking|trails?|waterfalls?|lake)\b/i.test(words)) return "wild";
  if (/\b(pets?|puppy|kittens?|playtime)\b/i.test(words)) return "play";
  return ({ trip: "away", on_this_day: "years", smiles: "play" })[s.kind] || "home";
}

const stTracks = { home: "Around the Table", away: "Open Road", years: "Back Then",
  party: "Confetti", wild: "Still Pines", sun: "Salt Air", night: "City Glow", play: "Skip Along" };
const stMusicButton = $("[data-st=music]", STP);
let stMusicOn = true, stChoice = "", stContext, stGain, stSource, stLoading;
try { stMusicOn = localStorage.getItem("storyMusic") !== "off"; } catch {}

// Alternate repeated moods consistently, including when navigating backwards.
function stAutoTrack(list, index) {
  const alternate = { home: "years", years: "home", away: "wild", wild: "away",
                      party: "play", play: "party", sun: "away", night: "sun" };
  let last;
  for (let i = 0; i <= index; i++) {
    const mood = stMood(list[i]);
    last = mood === last ? alternate[mood] : mood;
  }
  return last;
}

// Share pending decodes with the player. Keep only a small window of decoded audio.
const stBuffers = new Map();
let stDecoder;
function stBuffer(key) {
  let pending = stBuffers.get(key);
  if (!pending) {
    pending = fetch("/web/story-" + key + ".mp3").then(async response => {
      if (!response.ok) throw Error("Music unavailable");
      const bytes = await response.arrayBuffer();
      stDecoder ||= new OfflineAudioContext(2, 1, 44100);
      return stDecoder.decodeAudioData(bytes);
    }).catch(err => {
      if (stBuffers.get(key) === pending) stBuffers.delete(key);
      throw err;
    });
  }
  stBuffers.delete(key);
  stBuffers.set(key, pending);
  if (stBuffers.size > 3) stBuffers.delete(stBuffers.keys().next().value);
  return pending;
}
function stWarmTrack(key) {
  stBuffer(key).catch(() => {}); // Retry on playback if preloading failed.
}

function stStopMusic() {
  stLoading = null;
  stSource = null;
  stContext?.close().catch(() => {});
  stContext = stGain = null;
}

function stVolume() {
  if (!stGain) return;
  const sl = stStory().slides;
  const duck = !ST.muted && (sl.v[ST.i] || sl.l[ST.i]);
  stGain.gain.setTargetAtTime(duck ? 0.09 : 0.5, stContext.currentTime, 0.08);
}

async function stMusic() {
  if (STP.hidden || !stEnd.hidden) return;
  const key = stChoice || stAutoTrack(ST.list, ST.k);
  stMusicButton.title = "Music · " + (stMusicOn ? stTracks[key] : "Off");
  stMusicButton.setAttribute("aria-label", stMusicButton.title);
  stMusicButton.setAttribute("aria-expanded", String(!stMenu.hidden));
  stMusicButton.style.opacity = stMusicOn ? "1" : "0.55";
  if (!stMusicOn) return stStopMusic();
  let request;
  try {
    if (!stContext) {
      stContext = new AudioContext();
      stGain = stContext.createGain();
      stGain.gain.value = 0;
      stGain.connect(stContext.destination);
    }
    const ctx = stContext;
    stVolume();
    if (stPausedNow()) ctx.suspend().catch(() => {});
    else ctx.resume().catch(() => {});
    if (stLoading?.key === key && stLoading.index === ST.k) return;
    request = stLoading = { key, index: ST.k };
    if (stSource) {
      const { source, fade } = stSource;
      const now = ctx.currentTime;
      const level = fade.gain.value;
      fade.gain.cancelScheduledValues(now);
      fade.gain.setValueAtTime(level, now);
      fade.gain.linearRampToValueAtTime(0, now + 0.12);
      source.stop(now + 0.12);
      stSource = null;
    }
    const buffer = await stBuffer(key);
    if (request !== stLoading) return;
    const source = ctx.createBufferSource(), fade = ctx.createGain();
    source.buffer = buffer;
    source.loop = true;
    source.connect(fade).connect(stGain);
    source.onended = () => { source.disconnect(); fade.disconnect(); };
    fade.gain.setValueAtTime(0, ctx.currentTime);
    fade.gain.linearRampToValueAtTime(1, ctx.currentTime + 0.12);
    source.start();
    stSource = { source, fade };
    if (ST.k + 1 < ST.list.length && !navigator.connection?.saveData)
      stWarmTrack(stAutoTrack(ST.list, ST.k + 1));
  } catch (err) {
    if (err.name === "AbortError" || (request && request !== stLoading)) return;
    stMusicOn = false;
    stMusic();
    toast("Music unavailable. Choose another track to try again.");
  }
}

const stMenu = el("div");
stMenu.className = "st-music-menu";
stMenu.hidden = true;
$(".st-top", STP).append(stMenu);
for (const [key, label] of Object.entries({ auto: "Automatic", off: "Music off", ...stTracks })) {
  const b = el("button");
  b.type = "button";
  b.textContent = label;
  b.onclick = () => {
    stMusicOn = key !== "off";
    stChoice = stTracks[key] ? key : "";
    try { localStorage.setItem("storyMusic", stMusicOn ? "on" : "off"); } catch {}
    stMenu.hidden = true;
    stMusicButton.focus({ preventScroll: true });
    stMusic();
  };
  b.dataset.track = key;
  stMenu.append(b);
}
function stToggleMusic() {
  stMenu.hidden = !stMenu.hidden;
  stMenu.firstElementChild.textContent = "Auto · " + stTracks[stAutoTrack(ST.list, ST.k)];
  for (const b of stMenu.children)
    b.setAttribute("aria-pressed", String(b.dataset.track === (stMusicOn ? stChoice || "auto" : "off")));
  stMusic();
}

function stOpen(k, from) {
  if (!ST.data?.stories?.length) return;
  ST.hold = false;
  stChoice = "";
  ST.list = ST.data.stories;
  ST.slides = 0;
  stOpener = from || document.activeElement;
  STP.hidden = false;
  document.body.classList.add("st-open");
  stEnd.hidden = true;
  if (!reduceMotion.matches) STP.animate([{ opacity: 0, transform: "scale(0.96)" }, { opacity: 1, transform: "none" }],
                                         { duration: 260, easing: EASE_OUT });
  stPause(false, false);
  stGo(k, 0);
  $("[data-st=close]", STP).focus({ preventScroll: true, focusVisible: false });
}
function stClose() {
  if (STP.hidden) return;
  stMenu.hidden = true;
  stStopMusic();
  cancelAnimationFrame(ST.raf);
  stStage.replaceChildren();
  STP.hidden = true;
  document.body.classList.remove("st-open");
  stPaintSeen();
  stOpener?.focus?.({ preventScroll: true });
}

function stBars(s) {
  stProg.replaceChildren(...s.slides.id.map(() => { const i = el("i"); i.append(el("b")); return i; }));
}
function stPaintBars() {
  const bars = stProg.children;
  for (let j = 0; j < bars.length; j++) {
    const f = j < ST.i ? 1 : j > ST.i ? 0 : Math.min(1, ST.elapsed / ST.dur);
    bars[j].firstChild.style.transform = `scaleX(${f})`;
  }
}

function stGo(k, i) {
  const s = ST.list[k];
  if (!s) return;
  const newStory = k !== ST.k || !stProg.children.length || stProg.children.length !== s.n;
  if (newStory) { stChoice = ""; stMenu.hidden = true; }
  ST.k = k; ST.i = i;
  if (newStory) {
    stBars(s);
    $(".st-title b", STP).textContent = s.title;
    $(".st-title small", STP).textContent = s.subtitle || "";
    $("[data-st=all]", STP).hidden = !s.link;
  }
  $(".st-arrow.prev", STP).disabled = k === 0;
  stEnd.hidden = true;
  stShow();
  stMusic();
  if (i === s.n - 1) stMarkSeen(s.id);
}

function stShow() {
  const s = stStory(), i = ST.i, sl = s.slides, vid = !!sl.v[i];
  ST.elapsed = 0; ST.dur = ST_SLIDE_MS; ST.waiting = true;
  ST.slides++;
  const when = sl.t[i] ? ST_WHEN.format(new Date(sl.t[i] * 1000)) : "";
  $(".st-when", STP).textContent = [when, sl.place?.[i]].filter(Boolean).join(" · ");
  stPaintFav();
  $("[data-st=mute]", STP).hidden = !(vid || sl.l[i]);
  stPaintMute();
  $(".st-bg img", STP).src = stThumb(sl.h[i]);
  const k = ST.k;
  const ready = node => {
    if (ST.k !== k || ST.i !== i || STP.hidden) return;
    node.classList.add("st-media");
    const old = [...stStage.children];
    stStage.append(node);
    if (!reduceMotion.matches) node.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 220, easing: "ease-out" })
      .finished.then(() => old.forEach(o => o.remove()));
    else old.forEach(o => o.remove());
    ST.waiting = false;
    ST.t0 = performance.now();
    stTick();
  };
  if (vid) {
    const v = el("video");
    v.muted = ST.muted; v.playsInline = true; v.preload = "auto";
    v.setAttribute("playsinline", "");
    v.poster = stPrev(s, i);
    let timer = null;
    const giveUp = () => {
      if (v.dataset.go || ST.k !== k || ST.i !== i || STP.hidden) return;
      v.dataset.go = 1;
      const img = new Image(); img.alt = ""; img.src = stPrev(s, i); img.onload = img.onerror = () => ready(img);
    };
    const fallback = () => {
      if (v.dataset.go || ST.k !== k || ST.i !== i || STP.hidden) return;
      clearTimeout(timer);
      if (!v.dataset.fallback) {
        v.dataset.fallback = "1";
        timer = setTimeout(giveUp, 15000);
        v.src = `/video/${sl.id[i]}.mp4`;
        v.load();
      } else giveUp();
    };
    timer = setTimeout(fallback, 6000);   // a format the browser can't play
    v.onloadedmetadata = () => { ST.dur = Math.min(ST_VIDEO_MAX_MS, (v.duration || 4.5) * 1000); };
    v.onloadeddata = () => { if (!v.dataset.go && ST.k === k && ST.i === i && v.videoWidth === 0) fallback(); };
    v.oncanplay = () => {
      if (!v.dataset.go && ST.k === k && ST.i === i && v.videoWidth > 0) {
        clearTimeout(timer);
        v.dataset.go = 1;
        ready(v);
        if (!stPausedNow()) v.play().catch(() => {});
      }
    };
    v.onerror = fallback;
    v.onended = () => { if (ST.k === k && ST.i === i) stNext(); };
    v.src = `/original/${sl.id[i]}`;
  } else {
    const img = new Image();
    img.alt = "";
    img.src = stPrev(s, i);
    img.decode().catch(() => {}).then(() => {
      const box = el("div", "st-still");
      box.append(img);
      ready(box);
      if (sl.l[i] && sl.lp?.[i]) stLive(box, sl.lp[i], k, i);
    });
  }
  // Warm the next slide (and the next story's first) so tapping on never waits.
  const nx = i + 1 < s.n ? [s, i + 1] : ST.list[k + 1] ? [ST.list[k + 1], 0] : null;
  if (nx && !nx[0].slides.v[nx[1]]) new Image().src = stPrev(nx[0], nx[1]);
}
function stLive(box, pairId, k, i) {                    // a Live Photo moves once, muted unless sound is on
  const v = el("video");
  v.muted = ST.muted; v.playsInline = true;
  v.setAttribute("playsinline", "");
  v.className = "st-live";
  const fallback = () => {
    if (ST.k !== k || ST.i !== i || v.dataset.go || v.dataset.fallback) return;
    v.dataset.fallback = "1";
    v.src = `/video/${pairId}.mp4`;
    v.load();
  };
  v.onerror = fallback;
  v.onloadeddata = () => { if (ST.k === k && ST.i === i && !v.dataset.go && v.videoWidth === 0) fallback(); };
  v.oncanplay = () => {
    if (ST.k !== k || ST.i !== i || v.dataset.go || v.videoWidth === 0) return;
    v.dataset.go = 1;
    box.append(v);
    if (!stPausedNow()) v.play().catch(() => {});
  };
  v.onended = () => v.classList.add("done");
  v.src = `/original/${pairId}`;
}

const stPausedNow = () => ST.paused || ST.hold || document.hidden;
function stTick() {
  cancelAnimationFrame(ST.raf);
  let last = performance.now();
  const step = now => {
    if (STP.hidden) return;
    const dt = now - last;
    last = now;
    const media = stStage.lastElementChild;
    const vid = media?.tagName === "VIDEO" ? media : null;
    if (!ST.waiting && !stPausedNow()) {
      if (vid) {
        if (vid.paused && !vid.ended) vid.play().catch(() => {});
        ST.elapsed = vid.currentTime * 1000;
        if (vid.readyState < 3 && !vid.ended) ST.elapsed = Math.min(ST.elapsed, ST.dur);   // buffering: hold
      } else ST.elapsed += dt;
    } else if (vid && !vid.paused) vid.pause();
    const live = media?.querySelector?.(".st-live");
    if (live) stPausedNow() ? live.pause() : (live.paused && !live.ended && live.play().catch(() => {}));
    STP.classList.toggle("paused", stPausedNow() && !ST.waiting);
    if (media && !vid) media.style.animationPlayState = stPausedNow() ? "paused" : "running";
    stPaintBars();
    if (!ST.waiting && ST.elapsed >= ST.dur) return stNext();
    ST.raf = requestAnimationFrame(step);
  };
  ST.raf = requestAnimationFrame(step);
}

function stNext() {
  const s = stStory();
  if (ST.i < s.n - 1) return stGo(ST.k, ST.i + 1);
  stMarkSeen(s.id);
  if (ST.k < ST.list.length - 1) return stGo(ST.k + 1, 0);
  stFinish();
}
function stPrevSlide() {
  if (!stEnd.hidden) return stGo(ST.k, stStory().n - 1);
  if (ST.i > 0) return stGo(ST.k, ST.i - 1);
  if (ST.k > 0) return stGo(ST.k - 1, 0);
  stGo(ST.k, 0);                                         // first slide of the first story: start it again
}
function stNextStory() {
  if (!stEnd.hidden) return;
  if (ST.k < ST.list.length - 1) return stGo(ST.k + 1, 0);
  stMarkSeen(stStory().id);
  stFinish();
}
function stPrevStory() { if (ST.k > 0) stGo(ST.k - 1, 0); else stGo(0, 0); }

function stFinish() {
  stMenu.hidden = true;
  stStopMusic();
  cancelAnimationFrame(ST.raf);
  for (const v of stStage.querySelectorAll("video")) v.pause();
  ST.i = stStory().n - 1;
  ST.elapsed = ST.dur;
  stPaintBars();
  const seen = stSeen(), list = ST.data.stories.filter(s => seen.has(s.id));
  const moments = list.reduce((a, s) => a + s.n, 0);
  $(".st-end-sum", STP).textContent = `${fmtN(list.length)} ${list.length === 1 ? "story" : "stories"} · ${fmtN(moments)} moments revisited`;
  $(".st-end-covers", STP).replaceChildren(...list.slice(0, 7).map((s, j) => {
    const im = el("img");
    im.alt = ""; im.src = stThumb(s.cover);
    im.style.setProperty("--j", j - (Math.min(list.length, 7) - 1) / 2);
    return im;
  }));
  stEnd.hidden = false;
  if (!reduceMotion.matches) stEnd.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 320, easing: "ease-out" });
  $("[data-st=done]", STP).focus({ preventScroll: true, focusVisible: false });
}

/* ---------- favourite, sound, pause, see all ---------- */
function stPaintFav() {
  const s = stStory(), on = !!s.slides.f[ST.i], b = $("[data-st=fav]", STP);
  b.classList.toggle("on", on);
  b.setAttribute("aria-pressed", String(on));
  b.setAttribute("aria-label", on ? "Remove from Favourites" : "Favourite");
}
async function stFav() {
  const s = stStory(), i = ST.i, id = s.slides.id[i], want = s.slides.f[i] ? 0 : 1;
  s.slides.f[i] = want;                                  // optimistic: the heart answers at once
  stPaintFav();
  try {
    const r = await fetch("/api/rate", { method: "POST", headers: { "Content-Type": "application/json" },
                                          body: JSON.stringify({ id, favourite: want }) });
    const j = await r.json();
    if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
    s.slides.f[i] = j.favourite;
    // The same photo in the grid behind (any view) gets its heart too.
    for (const D of new Set([S.D, S.rawD])) {
      const k = D?.id ? D.id.indexOf(id) : -1;
      if (k >= 0 && D.f) D.f[k] = j.favourite;
    }
    const k = S.D?.id ? S.D.id.indexOf(id) : -1;
    if (k >= 0) space.querySelector(`.tile[data-i="${k}"]`)?.classList.toggle("fav", !!j.favourite);
    toast(j.favourite ? "Added to Favourites" : "Removed from Favourites");
  } catch (e) {
    s.slides.f[i] = want ? 0 : 1;
    toast(`Couldn't save favourite: ${e.message}`);
  }
  if (stStory() === s && ST.i === i) stPaintFav();
}
/* P1.5: keep a story as an ordinary album (its photos, in story order; prefer a suggestion without private relationship labels). */
function stSaveAlbum() {
  const s = stStory(), ids = [...s.slides.id];
  if (!ids.length) return;
  const was = ST.paused;
  stPause(true);                                         // the story waits while the name is typed
  askText({
    title: "Save story as album",
    label: `Album name (${fmtN(ids.length)} ${ids.length === 1 ? "item" : "items"})`,
    value: s.album_name || [s.title, s.subtitle].filter(Boolean).join(" · "),
    ok: "Save",
    run: async name => {
      const res = await post("/api/albums/create", { name, ids });
      if (typeof ALB_LIST !== "undefined") ALB_LIST = null;
      toast(`Saved “${res.name}” (${fmtN(res.added)} item${res.added === 1 ? "" : "s"})`, "Open",
            () => { stClose(); location.hash = albHref(res.id); });
      if (!was) stPause(false);
    },
  });
  const resume = () => { if (ASK.el.hidden) { if (!was && ST.paused) stPause(false); } else setTimeout(resume, 200); };
  setTimeout(resume, 200);                               // Cancel: play on where it was
}
function stPaintMute() {
  const b = $("[data-st=mute]", STP);
  b.innerHTML = icon(ST.muted ? "mute" : "volume");
  b.setAttribute("aria-label", ST.muted ? "Unmute" : "Mute");
}
function stMute() {
  ST.muted = !ST.muted;
  stVolume();
  for (const v of stStage.querySelectorAll("video")) v.muted = ST.muted;
  stPaintMute();
}
function stPause(on = !ST.paused, syncMusic = true) {
  ST.paused = on;
  if (syncMusic) stMusic();
  const b = $("[data-st=pause]", STP);
  b.innerHTML = icon(on ? "play" : "pause");
  b.setAttribute("aria-label", on ? "Play" : "Pause");
}

STP.addEventListener("click", e => {
  const a = e.target.closest("[data-st]")?.dataset.st;
  if (!a) return;
  if (a === "close" || a === "done") stClose();
  else if (a === "pause") stPause();
  else if (a === "music") stToggleMusic();
  else if (a === "mute") stMute();
  else if (a === "fav") stFav();
  else if (a === "prevstory") stPrevStory();
  else if (a === "nextstory") stNextStory();
  else if (a === "replay") stGo(0, 0);
  else if (a === "album") stSaveAlbum();
  else if (a === "all") { const link = stStory().link; stClose(); if (link) location.hash = link; }
});

/* ---------- touch and mouse: tap left 30 % / right 70 %, hold to pause, swipe sideways or down ---------- */
STP.addEventListener("pointerdown", e => {
  if (!stMenu.hidden && !e.target.closest(".st-music-menu, [data-st=music]")) { stToggleMusic(); return; }
  if (e.button > 0 || e.target.closest("button, .st-end")) return;
  ST.ptr = { id: e.pointerId, x: e.clientX, y: e.clientY, t: e.timeStamp, mode: null };
  clearTimeout(ST.holdTimer);
  ST.holdTimer = setTimeout(() => { if (ST.ptr && !ST.ptr.mode) { ST.hold = true; stMusic(); ST.ptr.mode = "hold"; } }, 200);
  STP.setPointerCapture?.(e.pointerId);
});
STP.addEventListener("pointermove", e => {
  const p = ST.ptr;
  if (!p || p.id !== e.pointerId) return;
  const dx = e.clientX - p.x, dy = e.clientY - p.y;
  if (!p.mode || p.mode === "hold") {
    if (Math.hypot(dx, dy) < 12) return;
    p.mode = Math.abs(dx) > Math.abs(dy) ? "swipe" : dy > 0 ? "down" : "hold";
    if (!ST.hold) { ST.hold = true; stMusic(); }
  }
  stStage.style.transition = "none";
  if (p.mode === "swipe") stStage.style.transform = `translateX(${dx}px)`;
  if (p.mode === "down") {
    stStage.style.transform = `translateY(${Math.max(0, dy)}px) scale(${Math.max(0.8, 1 - dy / 1600)})`;
    STP.style.setProperty("--st-fade", String(Math.max(0.35, 1 - dy / 500)));
  }
});
function stPointerEnd(e) {
  const p = ST.ptr;
  if (!p || p.id !== e.pointerId) return;
  ST.ptr = null;
  clearTimeout(ST.holdTimer);
  ST.hold = false;
  stMusic();
  const dx = e.clientX - p.x, dy = e.clientY - p.y, back = () => {
    stStage.style.transition = reduceMotion.matches ? "none" : `transform 220ms ${EASE_OUT}`;
    stStage.style.transform = "";
    STP.style.removeProperty("--st-fade");
  };
  if (e.type === "pointercancel") return back();
  if (p.mode === "swipe") { back(); if (Math.abs(dx) > 60) dx < 0 ? stNextStory() : stPrevStory(); return; }
  if (p.mode === "down") { if (dy > 100) { back(); return stClose(); } return back(); }
  if (p.mode === "hold" || e.timeStamp - p.t > 450) return;
  if (!stEnd.hidden) return;
  const r = STP.getBoundingClientRect();
  (e.clientX - r.left) < r.width * 0.3 ? stPrevSlide() : stNext();
}
STP.addEventListener("pointerup", stPointerEnd);
STP.addEventListener("pointercancel", stPointerEnd);
STP.addEventListener("contextmenu", e => e.preventDefault());

document.addEventListener("keydown", e => {
  if (STP.hidden || e.metaKey || e.ctrlKey || e.altKey) return;
  if (!ASK.el.hidden) return;                            // typing an album name (Save as album): the dialog's keys
  const k = e.key;
  if (k === "Escape" && !stMenu.hidden) stToggleMusic();
  else if (k === "Escape") stClose();
  else if (k === "ArrowRight") stEnd.hidden ? stNext() : null;
  else if (k === "ArrowLeft") stPrevSlide();
  else if (k === " " || k === "Spacebar") { if (stEnd.hidden && !e.target.closest?.("button")) stPause(); else return; }
  else if (k.toLowerCase() === "f" && stEnd.hidden) stFav();
  else if (k.toLowerCase() === "m") stMute();
  else if (k === "Tab") return;                          // focus moves between the player's buttons
  else return;
  e.preventDefault();
  e.stopImmediatePropagation();                          // the grid's own keys (Esc goes up a level) wait
}, true);
document.addEventListener("visibilitychange", () => { stMusic(); if (!STP.hidden) STP.classList.toggle("paused", stPausedNow()); });
window.addEventListener("hashchange", () => { if (!STP.hidden) stClose(); });   // photos.js calls storiesSync once the view is in

stLoad().then(() => storiesSync());
