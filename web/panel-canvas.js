/* raw canvas panels: exit lines per holding, the funnel river, the footer minis. all from scanner.json, nothing made up */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$, esc, fin} = ISB.util;
const {money, signed, pct, int, NA} = ISB.fmt;
const MONO = () => (ISB.charts && ISB.charts.MONO) || "monospace";
const raw = D => (D && D.raw) || ISB.store.stocks;
const X = () => ISB.fx.colors();
const md = d => d ? new Date(d + "T12:00").toLocaleDateString("en-US", {month: "short", day: "numeric"}) : "";

// ================================================================ exit lines (facts only: where the sell lines are, how much room is left)
const EX = {cards: {}};
function closesSince(s, sym, from) {
  const H = s.px_hist;
  if (!H || !H.c || !H.c[sym]) return [];
  const c = H.c[sym], days = H.days.slice(-c.length), out = [];
  c.forEach((v, i) => { if (fin(v) && (!from || days[i] >= from)) out.push([days[i], v]); });
  return out;
}
function exitFacts(s, sym) {
  const pos = s.book.pos[sym], f = (s.exit_facts || {})[sym], px = (s.prices || {})[sym] ?? pos.last;
  const line = f ? f.line : (s.sell_line || {})[sym], net = f ? f.net : pos.stop;
  return {px, line, net, line_room: f ? f.line_room : fin(px) && fin(line) ? px / line - 1 : null,
          net_room: f ? f.net_room : fin(px) && fin(net) ? px / net - 1 : null,
          trips: f ? f.net_trips_2y : null, sessions: f ? f.sessions : null, real: !!f};
}
function drawExit(sym) {
  const card = EX.cards[sym];
  if (!card || !card.fc || !card.fc.w || !card.s) return;
  const {fc, s} = card, ctx = fc.ctx, C = X(), pos = s.book.pos[sym];
  if (!pos) return;
  // since entry; a fresh buy gets the last few weeks so there's a line to look at (entry day gets a tick)
  const F = exitFacts(s, sym), all = closesSince(s, sym, null);
  let pts = closesSince(s, sym, pos.date);
  if (pts.length < 10) pts = all.slice(-20);
  if (fin(F.px) && (!pts.length || pts[pts.length - 1][1] !== F.px)) pts.push(["now", F.px]);
  fc.clear();
  if (pts.length < 2) { ctx.fillStyle = C.dim; ctx.font = "10px " + MONO(); ctx.fillText("not enough price history yet", 4, 14); return; }
  const lv = [F.line, F.net, pos.entry].filter(fin), ys = pts.map(p => p[1]).concat(lv);
  let lo = Math.min(...ys), hi = Math.max(...ys); const pad = (hi - lo) * .12 || 1; lo -= pad; hi += pad;
  const W = fc.w - 66, H = fc.h, y = v => H - 6 - (v - lo) / (hi - lo) * (H - 14), x = i => 2 + i / (pts.length - 1) * (W - 4);
  const labs = [];
  const hline = (v, col, label, dash) => {
    if (!fin(v)) return;
    ctx.strokeStyle = col; ctx.setLineDash(dash || []); ctx.globalAlpha = .9; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(0, Math.round(y(v)) + .5); ctx.lineTo(W, Math.round(y(v)) + .5); ctx.stroke(); ctx.setLineDash([]);
    ctx.globalAlpha = 1; labs.push({v, col, label, at: y(v), ly: y(v)});
  };
  hline(pos.entry, C.dim, "PAID", [2, 3]);
  hline(F.line, C.warn, "SELL LINE", [5, 3]);
  hline(F.net, C.down, "NET", []);
  // labels stack apart when the lines sit close together
  labs.sort((a, b) => a.at - b.at);
  labs.forEach((l, i) => { l.ly = Math.max(l.at, 9, i ? labs[i - 1].ly + 20 : 0); });
  for (let i = labs.length - 1; i >= 0; i--) labs[i].ly = Math.min(labs[i].ly, (i < labs.length - 1 ? labs[i + 1].ly - 20 : H - 10));
  labs.forEach(l => {
    ctx.fillStyle = ctx.strokeStyle = l.col; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    if (Math.abs(l.ly - l.at) > 2) { ctx.globalAlpha = .6; ctx.beginPath(); ctx.moveTo(W, l.at); ctx.lineTo(W + 3, l.ly); ctx.stroke(); ctx.globalAlpha = 1; }
    ctx.font = "600 8.5px " + MONO(); ctx.fillText(l.label, W + 5, l.ly - 5);
    ctx.font = "8.5px " + MONO(); ctx.fillText(money(l.v), W + 5, l.ly + 5);
  });
  const up = F.px >= pos.entry, col = up ? C.up : C.down;
  ctx.beginPath(); pts.forEach((p, i) => i ? ctx.lineTo(x(i), y(p[1])) : ctx.moveTo(x(i), y(p[1])));
  ctx.strokeStyle = col; ctx.lineWidth = 1.6; if (ISB.fx.motion()) { ctx.shadowColor = col; ctx.shadowBlur = 6; }
  ctx.stroke(); ctx.shadowBlur = 0;
  ctx.fillStyle = col; ctx.beginPath(); ctx.arc(x(pts.length - 1), y(F.px), 2.5, 0, 6.3); ctx.fill();
  const ei = pts.findIndex(p => p[0] >= pos.date);
  if (ei > 0) { ctx.strokeStyle = C.info; ctx.beginPath(); ctx.moveTo(x(ei) + .5, H - 12); ctx.lineTo(x(ei) + .5, H); ctx.stroke();
    const nearEnd = x(ei) + 40 > W;
    ctx.fillStyle = C.info; ctx.font = "8px " + MONO(); ctx.textAlign = nearEnd ? "right" : "left"; ctx.textBaseline = "alphabetic"; ctx.fillText("BOUGHT", x(ei) + (nearEnd ? -3 : 3), H - 2); }
}
ISB.panel({
  id: "exit",
  key: D => { const s = raw(D); return s ? `${s.updated_at}` : ""; },
  render(el, D, api) {
    const s = raw(D), body = $("p-exit") || api.body;
    const syms = Object.keys(((s || {}).book || {}).pos || {});
    const meta = el.querySelector(".pnl-meta");
    if (!syms.length) { body.innerHTML = ISB.util.empty("Nothing held", "exit lines show up for each holding"); EX.cards = {}; return; }
    const p = s.params || {}, tp = fin(p.trail_pct) ? Math.round(p.trail_pct * 100) : null;
    if (meta) meta.textContent = s.exit_facts ? `${syms.length} holdings` : "facts from the morning scan";
    let grid = body.querySelector(".ex-grid");
    if (!grid) { body.innerHTML = `<div class="ex-grid"></div><p class="note">lines the bot already uses: it sells on a close under the
      sell line (its ${esc(p.ma || "")}-day average) and on the safety net (${tp != null ? tp + "%" : NA} under the best close since buying). no forecasts here.</p>`;
      grid = body.querySelector(".ex-grid"); EX.cards = {}; }
    Object.keys(EX.cards).forEach(k => { if (!syms.includes(k)) { EX.cards[k].el.remove(); delete EX.cards[k]; } });
    syms.forEach(sym => {
      let c = EX.cards[sym];
      if (!c) {
        const div = document.createElement("div");
        div.className = "ex-card"; div.innerHTML = `<div class="ex-top"></div><canvas role="img"></canvas><div class="ex-f"></div><div class="ex-trips"></div>`;
        grid.appendChild(div);
        c = EX.cards[sym] = {el: div};
        c.fc = api.canvas(div.querySelector("canvas"));
        if (c.fc) c.fc.onResize = () => drawExit(sym);
      }
      c.s = s;
      const F = exitFacts(s, sym), pos = s.book.pos[sym], yrs = fin(F.sessions) ? Math.round(F.sessions / 252) : null;
      c.el.querySelector(".ex-top").innerHTML = `<span class="sym">${esc(sym)}</span><span class="nm">${esc(ISB.util.nameOf(s, sym) || "")}</span>
        <span class="px num">${money(F.px)}</span>`;
      c.el.querySelector(".ex-f").innerHTML =
        `<span class="k">sell line</span><span class="num">${money(F.line)}</span><span class="r num ${F.line_room < .05 ? "warn" : ""}">${F.line_room == null ? NA : pct(F.line_room) + " room"}</span>
         <span class="k">safety net</span><span class="num">${money(F.net)}</span><span class="r num">${F.net_room == null ? NA : pct(F.net_room) + " room"}</span>
         <span class="k">since</span><span>${esc(md(pos.date))}</span><span class="r num ${F.px >= pos.entry ? "up" : "down"}">${pct(fin(F.px) && pos.entry ? F.px / pos.entry - 1 : null)}</span>`;
      c.el.querySelector(".ex-trips").textContent = F.trips != null && tp != null
        ? `a ${tp}% net would have tripped ${F.trips} time${F.trips === 1 ? "" : "s"} in the last ${yrs || NA} year${yrs === 1 ? "" : "s"} (${int(F.sessions)} sessions)`
        : "net trip count comes with the next morning scan";
      c.el.querySelector("canvas").setAttribute("aria-label", `${sym} price since ${pos.date} with its sell line and safety net`);
      drawExit(sym);
    });
  },
});

// ================================================================ funnel river: one stacked bar per scan, each check its own color
const SEG = [
  ["history", "history", "#5d6b80"], ["trend", "no uptrend", "#338ced"], ["ma", "under avg", "#e76624"], ["jump", "spike", "#00a888"],
  ["high", "far from high", "#d28e05"], ["liq", "thin", "#e24d8b"], ["judge", "AI judge", "#9887ef"], ["news", "news", "#ffb547"],
  ["ban", "rebuy ban", "#ff8fa3"], ["market", "market down", "#ff4d6a"], ["passed", "passed on", "#d7e0ea"], ["entry", "bought", "#2bff88"],
  ["held", "held", "#3fd8ff"]];
const RV = {mode: "share", rows: [], tags: [], fc: null, bars: []};
function riverRows(s) {
  const h = s && s.audit && s.audit.hist;
  if (!h || !h.rows) return [];
  return h.rows.map(r => {
    const o = Object.fromEntries(h.cols.map((c, i) => [c, r[i]]));
    o.passed = (o.wait || 0) + (o.full || 0) + (o.rank || 0);
    return o;
  });
}
function riverTags(s, rows) {
  // fills land on the scan they followed: the last scan that ran on or before the fill date
  const out = rows.map(() => []);
  ((s.book || {}).trades || []).forEach(t => {
    if (t.side !== "BUY" && t.side !== "SELL") return;
    let k = -1;
    rows.forEach((r, i) => { if (r.day <= t.date) k = i; });
    if (k >= 0) out[k].push(`${t.side} ${t.sym}`);
  });
  return out;
}
function drawRiver() {
  const fc = RV.fc;
  if (!fc || !fc.w) return;
  fc.clear();
  const ctx = fc.ctx, C = X(), R = RV.rows, n = R.length;
  if (!n) { ctx.fillStyle = C.dim; ctx.font = "11px " + MONO(); ctx.fillText("no scans in the audit yet", 8, 20); return; }
  const top = 52, bot = 18, H = fc.h - top - bot, gap = Math.max(2, Math.min(8, fc.w / n * .25)), bw = (fc.w - gap * (n - 1)) / n;
  const mx = Math.max(...R.map(r => r.analyzed || 0)) || 1;
  RV.bars = [];
  R.forEach((r, i) => {
    const x = i * (bw + gap), tot = RV.mode === "share" ? (r.analyzed || 1) : mx;
    let y = top + H;
    ctx.globalAlpha = r.bf ? .72 : 1;
    SEG.forEach(([k, , col]) => {
      const v = r[k] || 0;
      if (!v) return;
      const h = v / tot * H;
      ctx.fillStyle = col; ctx.fillRect(x, y - h, bw, Math.max(.8, h - (h > 3 ? 1 : 0)));
      y -= h;
    });
    ctx.globalAlpha = 1;
    RV.bars.push([x, bw, y]);
    if (i % Math.ceil(n / Math.max(1, Math.floor(fc.w / 60))) === 0 || i === n - 1) {
      ctx.fillStyle = r.bf ? C.dim : C["txt-2"]; ctx.font = "9px " + MONO(); ctx.textAlign = i === n - 1 ? "right" : "left";
      ctx.fillText(md(r.id || r.day), i === n - 1 ? x + bw : x, fc.h - 4);
    }
  });
  // callouts at real buys and sells, like price tags
  ctx.font = "600 8.5px " + MONO(); ctx.textAlign = "left"; ctx.textBaseline = "middle";
  const ends = [-1e9, -1e9, -1e9];   // where the last tag in each lane ends
  RV.tags.forEach((tg, i) => {
    if (!tg.length) return;
    const t = tg.length > 2 ? tg.slice(0, 2).join(" · ") + ` +${tg.length - 2}` : tg.join(" · ");
    const [x, w, yTop] = RV.bars[i], tw = ctx.measureText(t).width + 8;
    const tx = Math.max(0, Math.min(fc.w - tw, x + w / 2 - tw / 2));
    let ln = ends.findIndex(e => tx > e + 4);
    if (ln < 0) ln = ends.indexOf(Math.min(...ends));
    ends[ln] = tx + tw;
    const ty = 4 + ln * 15;
    ctx.strokeStyle = C.warn; ctx.globalAlpha = .55; ctx.beginPath(); ctx.moveTo(x + w / 2, ty + 12); ctx.lineTo(x + w / 2, yTop); ctx.stroke(); ctx.globalAlpha = 1;
    ctx.fillStyle = "rgba(255,181,71,.14)"; ctx.fillRect(tx, ty, tw, 12);
    ctx.strokeStyle = C.warn; ctx.strokeRect(tx + .5, ty + .5, tw - 1, 11);
    ctx.fillStyle = C.warn; ctx.fillText(t, tx + 4, ty + 6.5);
  });
  ctx.textBaseline = "alphabetic";
}
function riverTip(i) {
  const r = RV.rows[i];
  if (!r) return "";
  return `<b>scan of the ${esc(md(r.id))} close</b> <span class="muted">${esc(r.kind || "")}${r.bf ? " · backfilled from the log" : ""}</span><br>` +
    SEG.map(([k, l, c]) => `<span style="color:${c}">■</span> ${esc(l)} ${int(r[k] || 0)}`).join("<br>") +
    `<br><span class="muted">${int(r.analyzed)} checked · ${int(r.ranked)} passed the price checks</span>` +
    (RV.tags[i].length ? `<br>${esc(RV.tags[i].join(", "))}` : "");
}
ISB.panel({
  id: "river",
  mount(el, api) {
    const body = $("p-river") || api.body, cv = $("c-river");
    const bar = document.createElement("div");
    bar.className = "rv-bar";
    bar.innerHTML = `<div class="seg seg-sm" role="group" aria-label="River scale"><button type="button" data-m="share" class="on">share</button><button type="button" data-m="count">count</button></div>
      <span class="note" style="margin:0">first check each stock failed, in the order the bot checks them</span>`;
    body.insertBefore(bar, cv);
    const leg = document.createElement("div");
    leg.className = "vz-legend"; leg.id = "rv-legend";
    body.appendChild(leg);
    const tbl = document.createElement("table");
    tbl.id = "rv-table";
    const sr = document.createElement("div");   // tables ignore width:1px, so the hidden box has to be a div or phones scroll sideways
    sr.className = "viz-sr";
    sr.appendChild(tbl);
    body.appendChild(sr);
    bar.addEventListener("click", e => {
      const b = e.target.closest("button[data-m]");
      if (!b) return;
      RV.mode = b.dataset.m;
      bar.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
      drawRiver();
    });
    RV.fc = api.canvas(cv);
    if (RV.fc) RV.fc.onResize = drawRiver;
    if (cv) {
      const at = e => { const b = cv.getBoundingClientRect(), x = e.clientX - b.left; return RV.bars.findIndex(([bx, w]) => x >= bx - 1 && x <= bx + w + 1); };
      cv.addEventListener("pointermove", e => { const i = at(e); api.tip(i >= 0 ? riverTip(i) : null, e.clientX, e.clientY); });
      cv.addEventListener("pointerleave", () => api.tip(null));
    }
  },
  key: D => { const s = raw(D), h = s && s.audit && s.audit.hist; return h ? `${h.n}|${(h.rows || []).length}|${(s.book.trades || []).length}|${s.audit.scan && s.audit.scan.t}` : "none"; },
  render(el, D) {
    const s = raw(D);
    RV.rows = riverRows(s); RV.tags = riverTags(s || {}, RV.rows);
    const meta = el.querySelector(".pnl-meta");
    if (meta) meta.textContent = RV.rows.length ? `${RV.rows.length} scans · paper` : "";
    const leg = $("rv-legend");
    const last = RV.rows[RV.rows.length - 1] || {};
    if (leg) leg.innerHTML = SEG.map(([k, l, c]) => `<span><i style="background:${c}"></i>${esc(l)}<b>${int(last[k] || 0)}</b></span>`).join("") +
      (RV.rows.some(r => r.bf) ? `<span>faded bars + dim dates: backfilled from the log</span>` : "");
    const tb = $("rv-table");
    if (tb) tb.innerHTML = `<caption>stocks stopped by each check, per scan</caption><tr><th>scan</th>${SEG.map(x => `<th>${esc(x[1])}</th>`).join("")}</tr>` +
      RV.rows.map(r => `<tr><td>${esc(r.id)}</td>${SEG.map(([k]) => `<td>${int(r[k] || 0)}</td>`).join("")}</tr>`).join("");
    drawRiver();
  },
});

// ================================================================ footer minis
const MN = {fc: [], s: null};
function miniData(s) {
  const A = s.audit || {}, h = A.hist && A.hist.rows ? A.hist : null;
  const ranked = h ? h.rows.map(r => r[h.cols.indexOf("ranked")]).map(v => fin(v) ? v : null) : [];
  const sc = A.scan, rows = sc && sc.rows ? sc.rows.map(r => r[sc.cols.indexOf("s")]).filter(fin) : [];
  const start = s.start_cash || (A.stats && A.stats.all && A.stats.all.balance_path ? A.stats.all.balance_path[0][1] : null);
  const days = Object.entries(s.days || {}).sort((a, b) => a[0] < b[0] ? -1 : 1).map(([d, v]) => [d, v[0] - start]);
  if (fin(s.equity_now) && fin(start)) days.push(["now", s.equity_now - start]);
  return {ranked, scores: rows, pnl: fin(start) ? days : [], n: rows.length};
}
function drawMini(i) {
  const fc = MN.fc[i], s = MN.s;
  if (!fc || !fc.w || !s) return;
  fc.clear();
  const ctx = fc.ctx, C = X(), d = miniData(s), W = fc.w, H = fc.h;
  if (i === 0) {
    const v = d.ranked.filter(fin), n = d.ranked.length;
    if (!n) return;
    const mx = Math.max(...v) || 1, bw = W / n;
    d.ranked.forEach((r, k) => {
      if (!fin(r)) return;
      const h = r / mx * (H - 4);
      ctx.fillStyle = k === n - 1 ? C.up : "rgba(43,255,136,.55)"; ctx.fillRect(k * bw + 1, H - h, Math.max(1, bw - 2), h);
    });
  } else if (i === 1) {
    if (!d.scores.length) return;
    const lo = Math.min(...d.scores), hi = Math.max(...d.scores), nb = 18, wd = (hi - lo) / nb || 1, bins = new Array(nb).fill(0);
    d.scores.forEach(v => bins[Math.min(nb - 1, Math.max(0, Math.floor((v - lo) / wd)))]++);
    const mx = Math.max(...bins) || 1, bw = W / nb;
    bins.forEach((b, k) => {
      const h = b / mx * (H - 4), q = k / Math.max(1, nb - 1);
      ctx.fillStyle = q > .66 ? C.up : q > .33 ? C.warn : C.down; ctx.globalAlpha = b ? 1 : .25;
      ctx.fillRect(k * bw + 1, H - Math.max(1, h), Math.max(1, bw - 2), Math.max(1, h));
    });
    ctx.globalAlpha = 1;
  } else {
    const p = d.pnl;
    if (p.length < 2) return;
    const ys = p.map(x => x[1]).concat([0]), lo = Math.min(...ys), hi = Math.max(...ys), r = hi - lo || 1;
    const y = v => H - 3 - (v - lo) / r * (H - 6), x = k => k / (p.length - 1) * (W - 2) + 1;
    ctx.strokeStyle = C.axis; ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(0, y(0)); ctx.lineTo(W, y(0)); ctx.stroke(); ctx.setLineDash([]);
    const col = p[p.length - 1][1] >= 0 ? C.up : C.down;
    ctx.strokeStyle = col; ctx.lineWidth = 1.5; ctx.beginPath();
    p.forEach((q, k) => k ? ctx.lineTo(x(k), y(q[1])) : ctx.moveTo(x(k), y(q[1]))); ctx.stroke();
    ctx.fillStyle = col; ctx.beginPath(); ctx.arc(x(p.length - 1), y(p[p.length - 1][1]), 2.2, 0, 6.3); ctx.fill();
  }
}
ISB.panel({
  id: "minis",
  mount(el, api) {
    [1, 2, 3].forEach((k, i) => {
      const fc = MN.fc[i] = api.canvas($("c-mini-" + k));
      if (fc) fc.onResize = () => drawMini(i);
    });
  },
  key: D => { const s = raw(D); return s ? `${s.updated_at}` : ""; },
  render(el, D) {
    const s = MN.s = raw(D);
    if (!s) return;
    const d = miniData(s), A = s.audit || {}, lbl = (id, t, v) => { const e = $(id); if (e) e.innerHTML = `<span>${t}</span><b>${v}</b>`; };
    lbl("mini-1-l", "passed price checks · per scan", d.ranked.length ? int(d.ranked.filter(fin).slice(-1)[0]) : NA);
    lbl("mini-2-l", `score mix · top ${d.n} rows`, A.scan && A.scan.lines && fin(A.scan.lines.buy) ? "buy line " + Number(A.scan.lines.buy).toFixed(1) : NA);
    lbl("mini-3-l", "p&l · since start", d.pnl.length ? `<span class="${d.pnl[d.pnl.length - 1][1] >= 0 ? "up" : "down"}">${signed(d.pnl[d.pnl.length - 1][1])}</span>` : NA);
    [0, 1, 2].forEach(drawMini);
  },
});
})();
