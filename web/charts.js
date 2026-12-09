/* charts: chart.js theme + plugins (scrub, baseline, hairline, touchRelease, glow), scrubChart, segGlide,
   and the account equity panel (#c-live). chart.js stays for every chart you can scrub. */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$, fin, part} = ISB.util;
const {money, signed, pct, cls, NA} = ISB.fmt;
const {TZ, ptDate, ptClock, ptMD, ptWhen, ptAt, dayLabel, nowSec} = ISB.time;
const Chart = window.Chart;
const C = {up: "#2bff88", down: "#ff4d6a", bot: "#3fd8ff", spy: "#7f8ca0", mix: "#ffb547", grid: "#151c27", axis: "#5d6b80"};
const MONO = '"JetBrains Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace';
const rgba = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; };
const fadeFill = hex => ctx => {
  const ch = ctx.chart, a = ch.chartArea;
  if (!a) return rgba(hex, 0);
  const g = ch.ctx.createLinearGradient(0, a.top, 0, a.bottom);
  g.addColorStop(0, rgba(hex, .2)); g.addColorStop(1, rgba(hex, 0));
  return g;
};
const line = (label, data, color, extra = {}) => Object.assign({label, data, borderColor: color, backgroundColor: color,
  borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, pointHoverBorderWidth: 2, pointHoverBorderColor: "#0b0f15",
  pointHoverBackgroundColor: color, tension: 0, spanGaps: true}, extra);
const tickMoney = v => v >= 100000 ? "$" + Math.round(v / 1000) + "k" : "$" + Math.round(v).toLocaleString("en-US");
const tooltip = () => ({backgroundColor: "rgba(11,15,21,.96)", borderColor: "#2a3747", borderWidth: 1, titleColor: "#7f8ca0", bodyColor: "#e6edf5",
  titleFont: {family: MONO, weight: "500", size: 11}, bodyFont: {family: MONO, weight: "600", size: 12}, padding: 9, cornerRadius: 4, caretSize: 0,
  boxWidth: 12, boxHeight: 2, boxPadding: 6, filter: it => !it.dataset.noTip,
  callbacks: {label: c => `${money(c.parsed.y)}  ${c.dataset.label}`,
              labelColor: c => ({borderColor: c.dataset.borderColor, backgroundColor: c.dataset.borderColor, borderWidth: 0})}});
let logTick = tickMoney;
const chartOpts = (log = false) => ({animation: false, maintainAspectRatio: false, interaction: {mode: "index", intersect: false},
  layout: {padding: {top: 6}},
  scales: {
    x: {grid: {display: false}, border: {display: false}, ticks: {maxTicksLimit: 6, maxRotation: 0, autoSkipPadding: 16}},
    y: log ? {type: "logarithmic", position: "right", border: {display: false}, grid: {color: C.grid}, ticks: {padding: 6, callback: logTick}}
           : {position: "right", border: {display: false}, grid: {color: C.grid}, ticks: {maxTicksLimit: 5, padding: 6, callback: tickMoney}},
  },
  plugins: {legend: {position: "bottom", align: "start", labels: {boxWidth: 16, boxHeight: 2, padding: 14, color: "#7f8ca0", font: {family: MONO, size: 11}}},
            tooltip: tooltip()}});

// press and drag on a chart: a hairline and dot follow the finger, the line to the right fades, and the numbers
// above it show that moment. lifting the finger puts them back. a mouse scrubs on hover.
function scrubChart(chart, wrap, onMove, onEnd) {
  if (!chart || !wrap) return;
  wrap.setAttribute("data-scrub", "");     // pull to refresh and the sheet drag ignore touches that start here
  wrap._scrub = {chart, onMove, onEnd};
  if (wrap._scrubOn) return;
  wrap._scrubOn = true;
  let active = false, raf = 0, px = 0;
  const nearest = (ch, x) => {
    const pts = ch.getDatasetMeta(0).data;
    let lo = 0, hi = pts.length - 1;
    if (hi < 0) return null;
    while (lo < hi) { const m = (lo + hi) >> 1; if (pts[m].x < x) lo = m + 1; else hi = m; }
    return lo > 0 && x - pts[lo - 1].x < pts[lo].x - x ? lo - 1 : lo;
  };
  const frame = () => {
    raf = 0;
    const {chart: ch, onMove: mv} = wrap._scrub;
    if (!active || !ch || !ch.ctx || !ch.chartArea) return;
    const r = ch.canvas.getBoundingClientRect(), a = ch.chartArea;
    const i = nearest(ch, Math.max(a.left, Math.min(a.right, px - r.left)));
    if (i == null || i === ch.$scrubI) return;
    ch.$scrubI = i; ch.draw();
    if (mv) mv(i);
  };
  const go = x => { px = x; if (!raf) raf = requestAnimationFrame(frame); };
  const begin = x => { active = true; wrap.classList.add("scrubbing"); go(x); };
  const stop = () => {
    if (!active) return;
    active = false; cancelAnimationFrame(raf); raf = 0;
    wrap.classList.remove("scrubbing");
    const {chart: ch, onEnd: en} = wrap._scrub;
    if (ch && ch.ctx) { ch.$scrubI = null; ch.draw(); }
    if (en) en();
  };
  wrap.addEventListener("pointerdown", e => {
    if (e.pointerType === "mouse") return;
    try { wrap.setPointerCapture(e.pointerId); } catch (_) {}
    begin(e.clientX);
  });
  wrap.addEventListener("pointermove", e => { if (e.pointerType === "mouse") begin(e.clientX); else if (active) go(e.clientX); });
  wrap.addEventListener("pointerup", e => { if (e.pointerType !== "mouse") stop(); });
  wrap.addEventListener("pointercancel", stop);              // the browser took it as a vertical scroll
  wrap.addEventListener("pointerleave", e => { if (e.pointerType === "mouse") stop(); });
}

// the soft pill behind the chosen range glides to it (#lv-range, #sx-range)
function segGlide(seg) {
  if (!seg) return;
  let g = seg.querySelector(":scope > .seg-glide");
  const fresh = !g;
  if (fresh) {
    g = document.createElement("span"); g.className = "seg-glide"; g.setAttribute("aria-hidden", "true"); seg.prepend(g);
    if (window.ResizeObserver) new ResizeObserver(() => segGlide(seg)).observe(seg);
  }
  const on = seg.querySelector("button.on");
  if (!on || !on.offsetWidth) { g.style.opacity = "0"; return; }
  const jump = fresh || g.style.opacity === "0";
  if (jump) g.style.transition = "none";
  g.style.opacity = "1"; g.style.width = on.offsetWidth + "px"; g.style.transform = `translateX(${on.offsetLeft}px)`;
  if (jump) { void g.offsetWidth; g.style.transition = ""; }
}

if (Chart) {
  Chart.defaults.color = "#7f8ca0";
  Chart.defaults.borderColor = C.grid;
  Chart.defaults.font.family = MONO;
  Chart.defaults.font.size = 10;
  const logFmt = Chart.Ticks && Chart.Ticks.formatters && Chart.Ticks.formatters.logarithmic;
  logTick = function (v, i, ticks) { return logFmt && logFmt.call(this, v, i, ticks) === "" ? "" : tickMoney(v); };
  Chart.register({id: "hairline", afterDraw(chart) {
    const act = chart.tooltip && chart.tooltip.getActiveElements ? chart.tooltip.getActiveElements() : [];
    if (!act.length) return;
    const x = act[0].element.x, a = chart.chartArea, c = chart.ctx;
    c.save(); c.beginPath(); c.moveTo(x, a.top); c.lineTo(x, a.bottom); c.lineWidth = 1; c.strokeStyle = "rgba(230,237,245,.22)"; c.stroke(); c.restore();
  }});
  Chart.register({id: "scrub", afterDatasetsDraw(chart) {
    const i = chart.$scrubI;
    if (i == null) return;
    const el = chart.getDatasetMeta(0).data[i], a = chart.chartArea, c = chart.ctx;
    if (!el || !fin(el.x) || !fin(el.y)) return;
    const x = Math.round(el.x) + .5;
    c.save();
    c.globalCompositeOperation = "destination-out";           // fade what comes after the finger
    c.fillStyle = "rgba(0,0,0,.62)";
    c.fillRect(x + 1, a.top - 10, a.right - x + 2, a.bottom - a.top + 12);
    c.globalCompositeOperation = "source-over";
    c.beginPath(); c.moveTo(x, a.top); c.lineTo(x, a.bottom);
    c.lineWidth = 1; c.strokeStyle = "rgba(230,237,245,.42)"; c.stroke();
    chart.data.datasets.forEach((ds, k) => {
      if (ds.noTip || !chart.isDatasetVisible(k)) return;
      const p = chart.getDatasetMeta(k).data[i];
      if (!p || p.skip || !fin(p.y)) return;
      c.beginPath(); c.arc(x, p.y, k ? 3.5 : 5, 0, Math.PI * 2);
      c.fillStyle = typeof ds.borderColor === "string" ? ds.borderColor : "#fff"; c.fill();
      c.lineWidth = 2; c.strokeStyle = "#0b0f15"; c.stroke();
    });
    c.restore();
  }});
  // a dotted reference line (previous close, or what was paid): options.plugins.baseline.y
  Chart.register({id: "baseline", defaults: {y: null},
    beforeDatasetsDraw(chart, args, o) {
      const sc = chart.scales.y;
      if (!o || !fin(o.y) || !sc) return;
      const a = chart.chartArea, y = Math.round(sc.getPixelForValue(o.y)) + .5, c = chart.ctx;
      if (y < a.top - 1 || y > a.bottom + 1) return;
      c.save(); c.setLineDash([1.5, 4]); c.lineCap = "round"; c.lineWidth = 1.5; c.strokeStyle = "rgba(230,237,245,.38)";
      c.beginPath(); c.moveTo(a.left, y); c.lineTo(a.right, y); c.stroke(); c.restore();
    }});
  // neon glow on the first line (options.plugins.glow.on), off when the device asks for more contrast
  const noGlow = matchMedia("(prefers-contrast: more)");
  Chart.register({id: "glow", defaults: {on: false},
    beforeDatasetDraw(chart, args, o) { if (o && o.on && args.index === 0 && !noGlow.matches) { const c = chart.ctx; c.save(); c.shadowColor = chart.data.datasets[0].borderColor; c.shadowBlur = 10; } },
    afterDatasetDraw(chart, args, o) { if (o && o.on && args.index === 0 && !noGlow.matches) chart.ctx.restore(); }});
  // sim/backtest charts keep tooltips: hide them when the finger lifts instead of leaving them stuck
  Chart.register({id: "touchRelease", afterInit(chart) {
    const offTip = () => {
      if (!chart.ctx || !chart.tooltip || !chart.tooltip.getActiveElements().length) return;
      chart.setActiveElements([]); chart.tooltip.setActiveElements([], {x: 0, y: 0}); chart.update("none");
    };
    chart.canvas.addEventListener("touchend", offTip, {passive: true});
    chart.canvas.addEventListener("touchcancel", offTip, {passive: true});
  }});
  // the scrub line lets go when the finger lifts (ios stocks) instead of sticking on the last point
  document.addEventListener("touchend", e => {
    const c = e.target instanceof HTMLCanvasElement ? e.target : null;
    if (c && Chart.getChart(c)) c.dispatchEvent(new MouseEvent("mouseout"));
  }, {passive: true});
}

ISB.charts = {C, rgba, fadeFill, line, tickMoney, tooltip, chartOpts, scrubChart, segGlide, MONO, ok: !!Chart};

// ---------------------------------------------------------------- account equity: today / 1W / all, scrubbable
let chart = null, RANGE = "today", CUR = {pts: [], t: [], span: 0, head: null, kind: null};
try { RANGE = localStorage.getItem("scanner.range") || "today"; } catch (e) {}
if (!["today", "1w", "all"].includes(RANGE)) RANGE = "today";
const raw = () => (ISB.store.D.stocks && ISB.store.D.stocks.raw) || ISB.store.stocks;

function livePoints(s) {
  const out = ((s.book || {}).equity || []).filter(p => Array.isArray(p) && p.length >= 2 && fin(p[0]) && fin(p[1]))
    .map(p => [p[0], p[1], fin(p[2]) ? p[2] : null, fin(p[3]) ? p[3] : null]);   // p[3] = alpaca's account value, when linked
  const last = out[out.length - 1];
  // end the line at the value in the head strip when the bot ran after its last chart point
  if (fin(s.equity_now) && fin(s.updated_at) && (!last || s.updated_at - last[0] > 60))
    out.push([s.updated_at, s.equity_now, fin(s.spy_now) ? s.spy_now : null, last && fin(last[3]) && fin((s.broker || {}).equity) ? s.broker.equity : null]);
  return out;
}
function pickRange(all, range, s) {
  const lastT = all[all.length - 1][0];
  if (range === "all") return {kind: "all", pts: all};
  if (range === "1w") {
    const i = all.findIndex(p => p[0] >= lastT - 7 * 86400);
    return {kind: "1w", pts: all.slice(Math.max(0, i - 1))};
  }
  // today: from the last point before today (the previous close) to now; if nothing yet today, the latest session
  let day = s.today && s.today.date, i = day ? all.findIndex(p => ptDate(p[0]) >= day) : -1;
  if (i < 0) { day = ptDate(lastT); i = all.findIndex(p => ptDate(p[0]) >= day); }
  return {kind: "today", day, pts: all.slice(Math.max(0, i - 1)), hasBase: i > 0};
}
function head() {
  const h = CUR.head;
  if (!h) return;
  $("lv-range-l").textContent = h.label;
  $("lv-range-v").innerHTML = `<span class="${cls(h.chg)}">${signed(h.chg)} (${pct(h.chgPct, 2)})</span>` +
    (h.spyChg != null ? `<span class="muted"> · S&amp;P 500 ${pct(h.spyChg, 2)}</span>` : "") +
    (h.alpChg != null ? `<span class="muted"> · Alpaca ${pct(h.alpChg, 2)}${h.alpSince || ""}</span>` : "");
}
function draw() {
  document.querySelectorAll("#lv-range button").forEach(b => {
    const on = b.dataset.range === RANGE;
    b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on));
  });
  segGlide($("lv-range"));
  const s = raw();
  if (!s || !$("c-live")) return;
  const start = s.start_cash || 10000, all = livePoints(s), real = s.equity_n ?? ((s.book || {}).equity || []).length;
  $("lv-chart-note").textContent = real ? `${real.toLocaleString("en-US")} checks so far, every 30 seconds while the market is open. Times are Pacific (PT).`
    : "The chart starts with the first check during market hours.";
  if (!all.length) { $("lv-range-v").textContent = NA; return; }
  if (!Chart) { $("lv-range-v").textContent = "chart library didn't load"; return; }
  const R = pickRange(all, RANGE, s), first = R.pts[0], last = R.pts[R.pts.length - 1], T = ISB.util.todayStats(s);
  let chg, chgPct, spyChg = null, label, base, spyBase;
  if (R.kind === "all") {
    base = start; spyBase = s.start_spy || null;
    chg = last[1] - start; chgPct = chg / start;
    label = s.start_date ? `Since ${dayLabel(s.start_date)}` : "All time";
  } else {
    spyBase = first[2] || null;
    chg = last[1] - first[1]; chgPct = first[1] ? chg / first[1] : null;
    if (R.kind === "today" && T && T.date === R.day) { chg = T.pnl; chgPct = T.pct; }
    base = last[1] - chg;
    label = R.kind === "1w" ? "Past week" : R.day >= ptDate(nowSec()) ? "Today" : `Latest session, ${dayLabel(R.day)}`;
  }
  if (spyBase && last[2]) spyChg = last[2] / spyBase - 1;
  if (R.kind === "today" && T && T.date === R.day && fin(T.spy)) spyChg = T.spy;
  // alpaca, drawn like the s&p: same % moves, starting from the bot's value where the alpaca record starts
  const ap = R.pts.find(p => fin(p[3])), alpBase = ap ? ap[3] : null, alpFrom = ap ? (ap === first ? base : ap[1]) : null;
  const lastAlp = [...R.pts].reverse().find(p => fin(p[3])), alpChg = alpBase && lastAlp ? lastAlp[3] / alpBase - 1 : null;
  // 1D: the previous close is the dotted baseline and the x axis is the whole session (6:30 AM to 1:00 PM PT)
  const day = R.kind === "today", open = day ? ptAt(R.day, "06:30") : 0, close = day ? ptAt(R.day, "13:00") : 0;
  let pts = day && R.hasBase ? R.pts.slice(1) : R.pts;
  if (day && pts[pts.length - 1][0] > close + 300) {
    const endP = pts[pts.length - 1], inSession = pts.filter(p => p[0] <= close);
    pts = inSession.concat([[close, endP[1], endP[2]]]);
  }
  CUR = {head: {label, chg, chgPct, spyChg, alpChg, alpBase, alpSince: R.kind === "all" && ap && ap !== first ? " since " + ptMD(ap[0]) : "", base, spyBase, kind: R.kind}, pts, t: pts.map(p => p[0]), span: last[0] - first[0], kind: CUR.kind};
  if (!ISB.scrubbing) head();
  const col = chg >= 0 ? C.up : C.down, sparse = pts.length < 3;
  if ($("lv-key")) $("lv-key").style.borderColor = col;
  const startW = start % 1000 === 0 ? "$" + start / 1000 + "k" : money(start);
  const spyLabel = R.kind === "all" ? `Same ${startW} in the S&P 500` : "S&P 500 from the same start";
  if ($("lv-key-spy")) $("lv-key-spy").textContent = spyLabel;
  const at = (k, y) => day ? {x: CUR.t[k], y} : y;
  const ds = [
    line("Bot's account", pts.map((p, k) => at(k, p[1])), col, {borderWidth: 2, fill: "start", backgroundColor: fadeFill(col),
      stepped: true, pointRadius: sparse ? 3 : 0}),
    line(spyLabel, pts.map((p, k) => at(k, p[2] && spyBase ? base * p[2] / spyBase : null)), "rgba(127,140,160,.85)",
      {borderWidth: 1.25, borderDash: [4, 4], pointRadius: 0}),
  ];
  if (alpBase) ds.push(line("Alpaca account", pts.map((p, k) => at(k, fin(p[3]) ? alpFrom * p[3] / alpBase : null)), C.mix,
    {borderWidth: 1.5, pointRadius: 0}));
  if ($("lv-key-alp")) $("lv-key-alp").classList.toggle("hidden", !alpBase);
  const showBase = day && R.hasBase;
  if ($("lv-key-base")) $("lv-key-base").classList.toggle("hidden", !showBase);
  const o = chartOpts();
  o.events = [];                                  // no tooltip here: press and drag scrubs instead
  o.layout = {padding: {top: 8, bottom: 2}};
  o.plugins.legend = {display: false};
  o.plugins.tooltip = {enabled: false};
  o.plugins.baseline = {y: showBase ? base : null};
  o.plugins.glow = {on: ISB.fx ? ISB.fx.motion() : false};
  o.scales.y = {position: "right", border: {display: false}, grid: {color: C.grid},
    suggestedMin: showBase ? base : undefined, suggestedMax: showBase ? base : undefined,
    ticks: {maxTicksLimit: 5, padding: 8, precision: 0, color: C.axis, callback: v => "$" + Math.round(v).toLocaleString("en-US")}};
  if (day) {
    o.scales.x = {type: "linear", min: Math.min(open, CUR.t[0]), max: close, grid: {display: false}, border: {display: false},
      afterBuildTicks: ax => { const out = []; for (let t = Math.ceil(ax.min / 3600) * 3600; t <= ax.max; t += 7200) out.push({value: t}); ax.ticks = out; },
      ticks: {maxRotation: 0, align: "inner", color: C.axis,
        callback: v => new Date(v * 1000).toLocaleTimeString("en-US", {timeZone: TZ, hour: "numeric"})}};
  } else {
    o.scales.x = {grid: {display: false}, border: {display: false},
      ticks: {maxTicksLimit: 5, maxRotation: 0, autoSkipPadding: 16, align: "inner", color: C.axis,
        callback: v => { const t = CUR.t[v]; return t == null ? "" : CUR.span < 36 * 3600 ? ptClock(t) : ptMD(t); }}};
  }
  const labels = day ? [] : CUR.t;
  if (chart && CUR.kind === R.kind) {
    chart.data.labels = labels; chart.data.datasets = ds; chart.options = o; chart.update("none");
  } else {                                        // the x axis type changes between 1D and the others: rebuild
    if (chart) chart.destroy();
    chart = new Chart($("c-live"), {type: "line", data: {labels, datasets: ds}, options: o});
  }
  CUR.kind = R.kind;
  scrubChart(chart, $("c-live").parentElement, scrubMove, scrubEnd);
  ISB.emit("equity:drawn", {range: R.kind, chart});
}
// scrubbing: the big balance, the change under it and the chart's header all follow the finger
function scrubMove(i) {
  const p = CUR.pts[i], h = CUR.head;
  if (!p || !h) return;
  ISB.scrubbing = true;
  const d = p[1] - h.base, dp = h.base ? d / h.base : null;
  const when = h.kind === "today" ? ptClock(p[0]) + " PT" : ptWhen(p[0]);
  const eq = $("lv-eq");
  if (eq) { eq.dataset.v = "scrub"; eq.textContent = money(p[1]); }
  const chip = $("lv-today");
  if (chip) { chip.className = "chip " + cls(d); chip.textContent = `${signed(d)} (${pct(dp, 2)})`; }
  if ($("lv-today-l")) $("lv-today-l").textContent = when;
  $("lv-range-l").textContent = when;
  const sp = p[2] && h.spyBase ? p[2] / h.spyBase - 1 : null;
  $("lv-range-v").innerHTML = `<span class="${cls(d)}">${signed(d)} (${pct(dp, 2)})</span>` +
    (sp != null ? `<span class="muted"> · S&amp;P 500 ${pct(sp, 2)}</span>` : "") +
    (fin(p[3]) && h.alpBase ? `<span class="muted"> · Alpaca ${pct(p[3] / h.alpBase - 1, 2)}</span>` : "");
  ISB.emit("equity:scrub", {t: p[0], eq: p[1], spy: p[2]});
}
function scrubEnd() {
  ISB.scrubbing = false;
  ISB.rerender("head");
  head();
  ISB.emit("equity:scrub", null);
}
ISB.charts.equity = {draw, points: livePoints, range: () => RANGE};

ISB.panel({
  id: "equity", tab: "live",
  mount() {
    document.querySelectorAll("#lv-range button").forEach(b => b.addEventListener("click", () => {
      if (RANGE === b.dataset.range) return;
      RANGE = b.dataset.range;
      try { localStorage.setItem("scanner.range", RANGE); } catch (e) {}
      draw();
      if (ISB.fx && ISB.fx.motion()) $("c-live").animate([{opacity: 0}, {opacity: 1}], {duration: 280, easing: "cubic-bezier(.2,.8,.2,1)"});
    }));
    draw();
  },
  key: D => D && D.at,
  render() { part("equity", draw); },
  show() { segGlide($("lv-range")); },
});
})();
