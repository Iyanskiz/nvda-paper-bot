/* gestures: tab slide + glide, accordions, sheet drag-to-dismiss / edge-swipe back / holding paging, pull to refresh,
   compact bar, touch feedback, segmented thumbs, the holdings change pill. loads last. */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$} = ISB.util;
const REDUCED = () => !(ISB.fx && ISB.fx.motion());
const S = () => ISB.search || {};

// haptic tick: android vibrates; ios 18+ safari ticks when a switch flips. only inside a tap handler
function haptic() {
  try {
    if (navigator.vibrate) { navigator.vibrate(8); return; }
    const l = document.createElement("label"), i = document.createElement("input");
    i.type = "checkbox"; i.setAttribute("switch", ""); i.tabIndex = -1;
    l.setAttribute("aria-hidden", "true"); l.style.display = "none";
    l.appendChild(i); document.head.appendChild(l); l.click(); l.remove();
  } catch (e) {}
}
ISB.haptic = haptic;

// holdings change pill cycles gain % -> gain $ -> value (panels-records reads ISB.chgMode and re-renders on "chg")
const CHG = ["pct", "usd", "value"];
ISB.chgMode = "pct";
try { ISB.chgMode = localStorage.getItem("scanner.chg") || "pct"; } catch (e) {}
if (!CHG.includes(ISB.chgMode)) ISB.chgMode = "pct";
addEventListener("click", e => {
  const p = e.target.closest && e.target.closest("#lv-hold [data-chg]");
  if (!p) return;
  e.preventDefault(); e.stopPropagation();
  ISB.chgMode = CHG[(CHG.indexOf(ISB.chgMode) + 1) % CHG.length];
  try { localStorage.setItem("scanner.chg", ISB.chgMode); } catch (_) {}
  ISB.emit("chg", ISB.chgMode);
  ISB.rerender("pos");
  if (!REDUCED()) document.querySelectorAll("#lv-hold [data-chg]").forEach(x => x.classList.add("flip"));
}, true);
addEventListener("keydown", e => {
  if ((e.key === "Enter" || e.key === " ") && e.target.matches && e.target.matches("#lv-hold [data-chg]")) { e.preventDefault(); e.target.click(); }
}, true);

// 1) tabs slide in from the side you tapped; tapping the current tab scrolls to the top
ISB.on("tab", ({tab, prev}) => {
  const L = ISB.tabs.list, i = L.indexOf(tab), j = L.indexOf(prev), v = $(tab);
  const b = document.querySelector(`.tabs button[data-tab="${tab}"]`);
  if (b) { b.classList.remove("pop"); void b.offsetWidth; b.classList.add("pop"); }
  if (!v || prev == null || i === j || REDUCED()) return;
  v.classList.remove("in-right", "in-left"); void v.offsetWidth;
  v.classList.add(i > j ? "in-right" : "in-left");
});
ISB.on("tab:again", () => window.scrollTo({top: 0, behavior: REDUCED() ? "auto" : "smooth"}));

// 2) accordions animate their height instead of snapping
document.addEventListener("click", e => {
  const sum = e.target.closest("details.item > summary");
  if (!sum || REDUCED()) return;
  const d = sum.parentElement, dr = d.querySelector(":scope > .drawer");
  if (!dr || d.classList.contains("anim")) return;
  e.preventDefault();
  d.classList.add("anim");
  const opts = {duration: 380, easing: "cubic-bezier(.32,.72,0,1)"};
  if (!d.open) {
    d.open = true;
    const h = dr.scrollHeight;
    dr.animate([{height: "0px", opacity: 0}, {height: h + "px", opacity: 1}], opts).onfinish = () => d.classList.remove("anim");
  } else {
    const h = dr.scrollHeight;
    dr.animate([{height: h + "px", opacity: 1}, {height: "0px", opacity: 0}], Object.assign({}, opts, {duration: 300})).onfinish = () => {
      d.open = false; d.classList.remove("anim"); };
  }
});

// 3) sheet gestures, uikit style: the first few pixels decide who owns the touch.
//    down (grabber/header, or the list at its top) = dismiss; from the left edge of a stock page = back to results;
//    sideways anywhere else on a holding's page = previous / next holding
function sheetGestures() {
  const sh = $("sx"), bg = $("sx-bg"), body = $("sx-body"), EDGE = 28, SLOP = 8;
  if (!sh) return;
  const SX = () => S().state || {}, NAV = () => S().nav || {ease: "cubic-bezier(.32,.72,0,1)"};
  const proj = (p, v) => p + v * 499;                       // where a flick would coast to (decelerationRate .998)
  const band = (x, d) => (1 - 1 / (x * .55 / d + 1)) * d;   // rubber band
  const holdSyms = () => [...document.querySelectorAll("#lv-hold details[data-k^='h-']")].map(d => d.dataset.k.slice(2));
  let g = null;
  sh.addEventListener("touchstart", e => {
    g = null;
    const st = SX();
    if (innerWidth > 860 || !sh.classList.contains("on") || e.touches.length > 1 || st.popping) return;
    if (e.target.closest("[data-scrub]")) return;           // a chart scrub is not a sheet gesture
    const t = e.touches[0], el = e.target, inBody = !!el.closest("#sx-body");
    const onTop = !!el.closest(".sheet-grab, .sx-head") && !el.closest("input, button");
    const hs = st.sym && inBody ? holdSyms() : [];
    g = {x0: t.clientX, y0: t.clientY, lx: t.clientX, ly: t.clientY, lt: e.timeStamp, vx: 0, vy: 0, dx: 0, dy: 0, px: 0, mode: null,
         canDown: onTop || (inBody && body.scrollTop <= 0),
         canBack: !!st.sym && st.list != null && t.clientX < EDGE,
         canPage: hs.length > 1 && hs.includes(st.sym) && !el.closest("canvas, .seg, a, .tbl-wrap")};
  }, {passive: true});
  sh.addEventListener("touchmove", e => {
    if (!g) return;
    const t = e.touches[0], dt = Math.max(1, e.timeStamp - g.lt);
    g.vx = .8 * (t.clientX - g.lx) / dt + .2 * g.vx; g.vy = .8 * (t.clientY - g.ly) / dt + .2 * g.vy;
    g.lx = t.clientX; g.ly = t.clientY; g.lt = e.timeStamp; g.dx = t.clientX - g.x0; g.dy = t.clientY - g.y0;
    if (!g.mode) {
      const horiz = Math.abs(g.dx) > Math.abs(g.dy);
      // claim the touch on the first move, or ios starts a native scroll we can't cancel
      if (e.cancelable && (horiz ? (g.canBack && g.dx > 0) || g.canPage : g.canDown && g.dy > 0)) e.preventDefault();
      if (Math.abs(g.dx) < SLOP && Math.abs(g.dy) < SLOP) return;
      g.mode = horiz ? (g.canBack && g.dx > 0 ? "back" : g.canPage ? "page" : "none") : (g.canDown && g.dy > 0 ? "down" : "none");
      g.w = body.offsetWidth; g.h = sh.offsetHeight;
      if (g.mode === "down") { sh.classList.add("drag"); bg.classList.add("drag"); }
      if (g.mode === "back") { S().under(); sh.classList.add("nav"); }
      if (g.mode !== "none" && document.activeElement === $("sx-q")) $("sx-q").blur();
    }
    if (g.mode === "none") return;
    if (e.cancelable) e.preventDefault();
    if (g.mode === "down") {
      const y = g.dy >= 0 ? g.dy : -band(-g.dy, g.h);
      sh.style.transform = `translateY(${y}px)`;
      bg.style.opacity = String(1 - Math.max(0, y) / g.h);
    } else if (g.mode === "back") {
      const x = Math.max(0, g.dx), k = 1 - x / g.w, u = $("sx-under");
      body.style.transform = `translateX(${x}px)`;
      if (u) { u.style.transform = `translateX(${-.3 * g.w * k}px)`; u.style.opacity = String(1 - .45 * k); }
    } else {
      const list = holdSyms(), i = list.indexOf(SX().sym), atEnd = g.dx > 0 ? i <= 0 : i >= list.length - 1;
      g.px = atEnd ? Math.sign(g.dx) * band(Math.abs(g.dx), g.w) : g.dx;
      const d = $("sx-detail");
      if (d) { d.style.transform = `translateX(${g.px}px)`; d.style.opacity = String(1 - Math.min(.4, Math.abs(g.px) / g.w)); }
    }
  }, {passive: false});
  const end = e => {
    const G = g; g = null;
    if (!G || !G.mode || G.mode === "none") return;
    const cancel = e.type === "touchcancel", ease = NAV().ease;
    if (e.timeStamp - G.lt > 60) G.vx = G.vy = 0;              // the finger stopped before lifting: no flick
    if (G.mode === "down") {
      sh.classList.remove("drag"); bg.classList.remove("drag"); sh.style.transform = ""; bg.style.opacity = "";
      if (!cancel && G.dy > 24 && proj(G.dy, G.vy) > G.h * .35) S().close();   // otherwise the css spring settles it back
    } else if (G.mode === "back") {
      const x = Math.max(0, G.dx);
      if (!cancel && proj(x, G.vx) > G.w / 2) { S().pop({from: x}); return; }
      const u = $("sx-under"), k = 1 - x / G.w, o = {duration: 360, easing: ease};
      body.style.transform = "";
      body.animate([{transform: `translateX(${x}px)`}, {transform: "translateX(0)"}], o);
      if (u) {
        u.style.transform = ""; u.style.opacity = "";
        u.animate([{transform: `translateX(${-.3 * G.w * k}px)`, opacity: 1 - .45 * k}, {transform: `translateX(${-.3 * G.w}px)`, opacity: .55}], o)
          .onfinish = () => { u.remove(); sh.classList.remove("nav"); };
      } else sh.classList.remove("nav");
    } else {
      const d = $("sx-detail"), list = holdSyms(), i = list.indexOf(SX().sym), p = cancel ? 0 : proj(G.dx, G.vx);
      const dir = p < -G.w / 3 ? 1 : p > G.w / 3 ? -1 : 0, next = dir ? list[i + dir] : null;
      if (!d) return;
      const from = {transform: `translateX(${G.px}px)`, opacity: 1 - Math.min(.4, Math.abs(G.px) / G.w)};
      d.style.transform = ""; d.style.opacity = "";
      if (!next) { d.animate([from, {transform: "translateX(0)", opacity: 1}], {duration: 360, easing: ease}); return; }
      haptic();
      d.animate([from, {transform: `translateX(${-dir * G.w}px)`, opacity: 0}], {duration: 200, easing: "cubic-bezier(.4,0,1,1)", fill: "forwards"})
        .onfinish = () => {
          S().openStock(next);
          const nd = $("sx-detail");
          if (nd) nd.animate([{transform: `translateX(${dir * G.w * .5}px)`, opacity: 0}, {transform: "translateX(0)", opacity: 1}], {duration: 420, easing: ease});
        };
    }
  };
  sh.addEventListener("touchend", end);
  sh.addEventListener("touchcancel", end);
}

// 4) pull to refresh on phones
function pullToRefresh() {
  const ind = document.createElement("div");
  ind.className = "ptr"; ind.setAttribute("aria-hidden", "true");
  ind.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M20 12a8 8 0 1 1-2.34-5.66"/><polyline points="20 4 20 9 15 9"/></svg>`;
  document.body.appendChild(ind);
  let y0 = null, d = 0, busy = false;
  addEventListener("touchstart", e => { if (scrollY <= 0 && !busy && !document.body.classList.contains("sx-lock") && !e.target.closest("[data-scrub]")) { y0 = e.touches[0].clientY; d = 0; } }, {passive: true});
  addEventListener("touchmove", e => {
    if (y0 == null) return;
    d = Math.max(0, e.touches[0].clientY - y0);
    const k = Math.min(1, d / 90);
    ind.classList.remove("back");
    ind.style.opacity = k; ind.style.transform = `translateY(${-40 + 70 * k}px) scale(${.6 + .4 * k}) rotate(${d * 3}deg)`;
    ind.classList.toggle("armed", d >= 90);
  }, {passive: true});
  addEventListener("touchend", async () => {
    if (y0 == null) return;
    y0 = null;
    ind.classList.add("back");
    if (d < 90) { ind.classList.remove("armed"); ind.style.opacity = 0; ind.style.transform = ""; return; }
    haptic();
    busy = true; ind.classList.remove("armed"); ind.classList.add("spin"); ind.style.transform = "translateY(30px) scale(1)";
    try { await ISB.data.loadLive(true); } catch (e) {}
    ind.classList.remove("spin"); ind.style.opacity = 0; ind.style.transform = ""; busy = false;
  });
}

// 5) floating tab bar on phones: a pill glides to the active tab
function tabGlide() {
  const bar = document.querySelector(".tabs");
  if (!bar) return;
  const glide = document.createElement("span");
  glide.className = "glide"; bar.prepend(glide);
  const place = () => {
    const on = bar.querySelector("button.on"); if (!on) return;
    glide.style.width = on.offsetWidth + "px"; glide.style.transform = `translateX(${on.offsetLeft}px)`;
  };
  ISB.on("tab", () => requestAnimationFrame(place));
  addEventListener("resize", place); requestAnimationFrame(place); setTimeout(place, 300);
  if (window.ResizeObserver) new ResizeObserver(place).observe(bar);
}

// 6) compact bar on phones: once the head strip scrolls under the top bar it shows the balance
function compactBar() {
  const top = document.querySelector(".top"), cb = $("top-compact");
  if (!top) return;
  let raf = 0;
  const update = () => {
    raf = 0;
    top.classList.toggle("scrolled", scrollY > 1);
    const hs = document.querySelector('[data-panel="head"]');
    const under = innerWidth <= 860 && ISB.tabs.current() === "live" && hs && hs.getBoundingClientRect().bottom < top.getBoundingClientRect().bottom + 8;
    top.classList.toggle("titled", !!under);
    if (cb && under) {
      const eq = $("lv-eq"), t = $("lv-today");
      cb.textContent = `${eq ? eq.textContent : ""}  ${t ? t.textContent : ""}`.trim();
    }
  };
  const queue = () => { if (!raf) raf = requestAnimationFrame(update); };
  addEventListener("scroll", queue, {passive: true});
  addEventListener("resize", queue);
  ISB.on("tab", queue); ISB.on("data", queue);
  update();
}

// 7) touch feedback like uikit: wait a beat, and never light up a touch that turns into a scroll
function touchFeedback() {
  const SEL = ".sx-row, details.item > summary, .lb, .btn, .sx-btn, .sx-back, .sx-cancel, .sx-clear, .tabs button";
  let el = null, x0 = 0, y0 = 0, timer = 0;
  const reset = () => { clearTimeout(timer); if (el) el.classList.remove("press"); el = null; };
  addEventListener("touchstart", e => {
    reset();
    const t = e.target.closest && e.target.closest(SEL);
    if (!t || e.touches.length > 1) return;
    el = t; x0 = e.touches[0].clientX; y0 = e.touches[0].clientY;
    timer = setTimeout(() => { if (el) el.classList.add("press"); }, 60);
  }, {passive: true, capture: true});
  addEventListener("touchmove", e => {
    if (el && Math.hypot(e.touches[0].clientX - x0, e.touches[0].clientY - y0) > 10) reset();
  }, {passive: true, capture: true});
  addEventListener("touchend", () => {
    if (!el) return;
    clearTimeout(timer);
    const t = el; el = null;
    t.classList.add("press");
    setTimeout(() => t.classList.remove("press"), 110);
  }, {passive: true, capture: true});
  addEventListener("touchcancel", reset, {passive: true, capture: true});
}

// 8) segmented controls: one thumb slides between segments; press the selected one and slide to change
function segInit(seg) {
  if (seg.dataset.thumb) return;
  seg.dataset.thumb = "1"; seg.classList.add("thumbed");
  const th = document.createElement("span");
  th.className = "seg-thumb"; th.setAttribute("aria-hidden", "true"); seg.prepend(th);
  const btns = () => [...seg.querySelectorAll(":scope > button")];
  const put = (b, instant) => {
    if (!b) { th.style.opacity = "0"; return; }
    if (!b.offsetWidth) return;
    if (instant) th.style.transition = "none";
    th.style.opacity = "1"; th.style.width = b.offsetWidth + "px"; th.style.setProperty("--x", b.offsetLeft + "px");
    if (instant) { void th.offsetWidth; th.style.transition = ""; }
  };
  const cur = () => seg.querySelector(":scope > button.on");
  new MutationObserver(() => put(cur())).observe(seg, {subtree: true, attributes: true, attributeFilter: ["class"]});
  if (window.ResizeObserver) new ResizeObserver(() => put(cur(), true)).observe(seg);
  put(cur(), true);
  let drag = false, target = null, swallow = false;
  seg.addEventListener("pointerdown", e => {
    const b = e.target.closest("button");
    if (b && b.classList.contains("on")) { drag = true; target = b; seg.classList.add("press"); }
  });
  seg.addEventListener("pointermove", e => {
    if (!drag) return;
    const b = btns().find(x => { const r = x.getBoundingClientRect(); return e.clientX >= r.left && e.clientX < r.right; });
    if (b && b !== target) { target = b; put(b); }
  });
  const up = e => {
    if (!drag) return;
    drag = false; seg.classList.remove("press");
    if (e.type === "pointerup" && target && target !== cur()) {
      target.click();
      swallow = true; setTimeout(() => { swallow = false; }, 350);   // eat the browser's own click on the old segment
    } else put(cur());
  };
  seg.addEventListener("pointerup", up); seg.addEventListener("pointercancel", up);
  seg.addEventListener("click", e => { if (swallow && e.isTrusted) { swallow = false; e.stopPropagation(); e.preventDefault(); } }, true);
}
ISB.segInit = segInit;

ISB.on("boot", () => {
  sheetGestures();
  pullToRefresh();
  tabGlide();
  compactBar();
  touchFeedback();
  // every .seg gets the sliding thumb (the css hides segGlide's pill once a thumb is on)
  const thumbs = root => root.querySelectorAll(".seg").forEach(segInit);
  thumbs(document);
  new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(n => { if (n.nodeType === 1) { if (n.matches(".seg")) thumbs(n.parentElement || n); else thumbs(n); } })))
    .observe(document.querySelector("main") || document.body, {childList: true, subtree: true});
});
})();
