/* fx: raw canvas helper, the one rAF loop, motion flag + FX toggle, little animation helpers */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$, fin} = ISB.util;
const RM = matchMedia("(prefers-reduced-motion: reduce)");
const phone = () => innerWidth <= 860;
let fxOn = true;
try { fxOn = localStorage.getItem("isb.fx") !== "0"; } catch (e) {}
const C = {frames: 0, allocs: 0};
const motion = () => fxOn && !RM.matches && !document.hidden;

// ---------------------------------------------------------------- canvas: made once, resized only when its width changes
const CANVASES = [];
function canvas(el) {
  if (!el) return null;
  if (el._fx) return el._fx;
  const ctx = el.getContext("2d");
  const fc = {el, ctx, w: 0, h: 0, dpr: 1, lastW: -1,
    clear() { ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, el.width, el.height); ctx.setTransform(fc.dpr, 0, 0, fc.dpr, 0, 0); },
    resize(force = false) {
      const hidden = !!(el.closest(".view") && el.closest(".view").classList.contains("hidden"));
      if (hidden) { if (el.width || el.height) { el.width = el.height = 0; fc.lastW = 0; } return false; }
      const r = el.getBoundingClientRect(), w = Math.round(r.width);
      if (!force && w === fc.lastW) return false;          // height-only changes (ios url bar) do nothing
      const h = Math.round(el.clientHeight || r.height || Number(el.dataset.h) || 120);
      fc.dpr = Math.min(2, window.devicePixelRatio || 1);
      el.width = Math.max(1, Math.round(w * fc.dpr)); el.height = Math.max(1, Math.round(h * fc.dpr));
      fc.w = w; fc.h = h; fc.lastW = w; C.allocs++;
      ctx.setTransform(fc.dpr, 0, 0, fc.dpr, 0, 0);
      if (fc.onResize) fc.onResize(fc);
      return true;
    }};
  el._fx = fc;
  CANVASES.push(fc);
  if (window.ResizeObserver) new ResizeObserver(() => fc.resize()).observe(el);
  fc.resize(true);
  return fc;
}
ISB.on("tab", () => requestAnimationFrame(() => CANVASES.forEach(fc => fc.resize())));

// ---------------------------------------------------------------- the one rAF loop: only visible, on-screen panels, only with motion on
let raf = 0, last = 0;
function tick(now) {
  raf = 0;
  const ps = motion() ? ISB.visiblePanels().filter(p => p.frame) : [];
  if (!ps.length) { last = 0; return; }
  const dt = last ? Math.min(100, now - last) : 16;
  last = now; C.frames++;
  ps.forEach(p => ISB.util.part(p.id + " frame", () => p.frame(now, dt, p.api)));
  raf = requestAnimationFrame(tick);
}
const loop = {start() { if (!raf && motion()) raf = requestAnimationFrame(tick); }, stop() { cancelAnimationFrame(raf); raf = 0; last = 0; },
              running: () => !!raf};
["data", "tab", "boot", "fx", "visibility"].forEach(e => ISB.on(e, () => { loop.stop(); loop.start(); }));
addEventListener("scroll", () => loop.start(), {passive: true});
RM.addEventListener && RM.addEventListener("change", () => { setFx(fxOn); });

// ---------------------------------------------------------------- fx toggle (the "fx" button in the top bar)
function setFx(on) {
  fxOn = !!on;
  try { localStorage.setItem("isb.fx", fxOn ? "1" : "0"); } catch (e) {}
  document.documentElement.classList.toggle("fx-off", !motion());
  const b = $("fx-toggle");
  if (b) {
    b.setAttribute("aria-pressed", String(fxOn && !RM.matches));
    b.title = RM.matches ? "motion is off because your device asks for reduced motion" : fxOn ? "turn motion off" : "turn motion on";
    b.disabled = RM.matches;
  }
  ISB.emit("fx", motion());
}
ISB.on("boot", () => {
  const b = $("fx-toggle");
  if (b) b.addEventListener("click", () => setFx(!fxOn));
  setFx(fxOn);
});

// ---------------------------------------------------------------- small helpers
function rng(seed) {   // mulberry32
  let a = (seed >>> 0) || 1;
  return () => { a |= 0; a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
function hash(str) { let h = 2166136261; for (const c of String(str)) { h ^= c.charCodeAt(0); h = Math.imul(h, 16777619); } return h >>> 0; }
// a number glides to its new value instead of jumping
function tween(el, to, fmt = ISB.fmt.money, dur = 900) {
  if (!el) return;
  const from = Number(el.dataset.v);
  el.dataset.v = to;
  if (!fin(from) || !fin(to) || from === to || !motion()) { el.textContent = fmt(to); return; }
  const t0 = performance.now();
  const step = now => {
    const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 4);
    el.textContent = fmt(from + (to - from) * e);
    if (k < 1 && Number(el.dataset.v) === to) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
function flash(el, dir) {
  if (!el || !motion()) return;
  el.classList.remove("flash-up", "flash-down"); void el.offsetWidth;
  el.classList.add(dir > 0 ? "flash-up" : "flash-down");
}
// typewriter for new log lines: 4 ms a character, at most 400 ms a line
function type(el, text) {
  if (!el) return;
  if (!motion()) { el.textContent = text; return; }
  const per = Math.min(4, 400 / Math.max(1, text.length)), t0 = performance.now();
  const step = now => {
    const n = Math.min(text.length, Math.floor((now - t0) / per));
    el.textContent = text.slice(0, n);
    if (n < text.length) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
// scrub on a raw canvas: onMove(i) with the index under the finger, onEnd() on release
function scrub(cv, o) {
  if (!cv || cv._scrubOn) return;
  cv._scrubOn = true;
  cv.setAttribute("data-scrub", "");
  cv.style.touchAction = "pan-y";
  let active = false;
  const at = x => {
    const r = cv.getBoundingClientRect(), n = typeof o.count === "function" ? o.count() : o.count;
    if (!n) return null;
    if (o.xAt) {
      let best = 0, bd = Infinity;
      for (let i = 0; i < n; i++) { const d = Math.abs(o.xAt(i) - (x - r.left)); if (d < bd) { bd = d; best = i; } }
      return best;
    }
    return Math.max(0, Math.min(n - 1, Math.round((x - r.left) / r.width * (n - 1))));
  };
  const move = e => { const i = at(e.clientX); if (i != null && o.onMove) o.onMove(i, e); };
  const stop = () => { if (!active) return; active = false; if (o.onEnd) o.onEnd(); };
  cv.addEventListener("pointerdown", e => { if (e.pointerType === "mouse") return; active = true; try { cv.setPointerCapture(e.pointerId); } catch (_) {} move(e); });
  cv.addEventListener("pointermove", e => { if (e.pointerType === "mouse") { active = true; move(e); } else if (active) move(e); });
  cv.addEventListener("pointerup", e => { if (e.pointerType !== "mouse") stop(); });
  cv.addEventListener("pointercancel", stop);
  cv.addEventListener("pointerleave", e => { if (e.pointerType === "mouse") stop(); });
}
// one floating tooltip for every raw canvas
let tipEl = null;
function tip(html, x, y) {
  if (!tipEl) { tipEl = document.createElement("div"); tipEl.className = "fx-tip"; tipEl.setAttribute("role", "tooltip"); document.body.appendChild(tipEl); }
  if (html == null) { tipEl.hidden = true; return; }
  tipEl.hidden = false; tipEl.innerHTML = html;
  const w = tipEl.offsetWidth, h = tipEl.offsetHeight;
  tipEl.style.left = Math.max(6, Math.min(innerWidth - w - 6, x + 12)) + "px";
  tipEl.style.top = Math.max(6, Math.min(innerHeight - h - 6, y - h - 10)) + "px";
}
// the css tokens as strings for canvas code
let COLORS = null;
function colors() {
  if (COLORS) return COLORS;
  const cs = getComputedStyle(document.documentElement), g = n => cs.getPropertyValue("--" + n).trim();
  COLORS = {};
  ["bg", "panel", "panel-2", "edge", "edge-2", "grid", "axis", "txt", "txt-2", "dim", "up", "down", "warn", "info", "ai",
   "cat-1", "cat-2", "cat-3", "cat-4", "cat-5", "cat-6", "cat-pass", "mono"].forEach(n => COLORS[n] = g(n));
  return COLORS;
}
ISB.fx = {canvas, loop, motion, phone, rng, hash, tween, flash, type, scrub, tip, colors, setFx,
          counters: () => ({frames: C.frames, allocs: C.allocs})};
})();
