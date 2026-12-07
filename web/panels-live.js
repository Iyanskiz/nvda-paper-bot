/* portfolio panels: head strip, ticker, wallet + daily-moves grid, equity callout, vs oscillator, risk, session stats,
   score ladder, trade tape, decision log. numbers come from D (derive.js), never typed in here */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$, esc, fin, empty} = ISB.util;
const {money, signed, pct, int, cls, NA, MINUS} = ISB.fmt;
const {dayLabel, ptClock, ptMD, ptDate, nowSec, ptStamp} = ISB.time;
const pts = v => !fin(v) ? NA : `${v * 100 > 0.005 ? "+" : v * 100 < -0.005 ? MINUS : ""}${Math.abs(v * 100).toFixed(2)} pts`;
const X = v => fin(v) ? Number(v).toFixed(2) + "x" : NA;
const md = d => d ? dayLabel(d).replace(/^\w+, /, "") : NA;
const meta = (el, html) => { const m = el.querySelector(".pnl-meta"); if (m) m.innerHTML = html; };
const C = () => ISB.fx ? ISB.fx.colors() : {};
const lbl = (D, k) => { const c = (D.checks || []).find(x => x.k === k); return c ? c.label : k; };
// tiny inline svg sparkline (no canvas: cheap on phones, nothing to reallocate)
function spark(vals, w = 44, h = 14, cl) {
  vals = (vals || []).filter(fin);
  if (vals.length < 2) return "";
  const lo = Math.min(...vals), hi = Math.max(...vals), k = (w - 2) / (vals.length - 1);
  const d = vals.map((v, i) => `${i ? "L" : "M"}${(1 + i * k).toFixed(1)} ${(hi === lo ? h / 2 : 1 + (hi - v) / (hi - lo) * (h - 2)).toFixed(1)}`).join("");
  return `<svg class="spk ${cl || (vals[vals.length - 1] >= vals[0] ? "up" : "down")}" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><path d="${d}"/></svg>`;
}
ISB.spark = spark;

// ================================================================ head strip
ISB.panel({
  id: "head", tab: "live",
  mount(el) {
    const bal = $("lv-eq");
    if (bal && !$("p-head-sub")) bal.insertAdjacentHTML("afterend", `<div class="head-sub num" id="p-head-sub"></div>`);
    const m = $("p-head-meta");
    if (m && !$("p-head-day")) m.insertAdjacentHTML("beforeend", `<span id="p-head-day"></span>`);
  },
  render(el, D) {
    const s = D.raw, M = D.money, c = D.counts, F = D.funnel;
    if (!ISB.scrubbing) {
      const eq = $("lv-eq");
      if (eq && fin(M.equity)) {
        eq.classList.remove("skel");
        eq.classList.toggle("down", fin(M.pnl) && M.pnl < 0);
        if (ISB.fx) ISB.fx.tween(eq, M.equity); else eq.textContent = money(M.equity);
      }
      const T = M.today, chip = $("lv-today");
      if (chip) {
        const now = ptDate(nowSec()), isToday = !T.date || T.date >= now;
        chip.className = "chip " + cls(T.pnl);
        chip.textContent = fin(T.pnl) ? `${signed(T.pnl)} (${pct(T.pct, 2)})` : "today's change shows after the next update";
        $("lv-today-l").textContent = fin(T.pnl) ? (isToday ? "today" : `on ${md(T.date)}`) : "";
        $("lv-today-spy").textContent = fin(T.spy) ? `S&P 500 ${pct(T.spy, 2)}` : "";
      }
    }
    const sub = $("p-head-sub");
    if (sub) sub.innerHTML = [fin(M.pnlPct) ? `<span class="${cls(M.pnl)}">${pct(M.pnlPct, 2)}</span> since ${md(D.start.date)}` : "",
      `${int(c.trades)} trades`, c.closed != null ? `${int(c.wins)}W/${int(c.losses)}L` : ""].filter(Boolean).join(" · ");
    const day = D.start.date ? Math.round((Date.parse(ptDate(nowSec()) + "T12:00Z") - Date.parse(D.start.date + "T12:00Z")) / 864e5) : null;
    const dd = $("p-head-day");
    if (dd) dd.textContent = [day != null ? `day ${day}` : "", `${Object.keys(s.days || {}).length} sessions`,
      D.checks.length ? `${D.checks.length} checks per stock, all must pass` : "", "paper money"].filter(Boolean).join(" · ");
    const mk = F && F.market, gap = mk && fin(mk.gap) ? mk.gap : fin(s.spy_close) && fin(s.spy_ma) ? s.spy_close / s.spy_ma - 1 : null;
    const up = mk ? mk.ok : s.regime;
    const cell = (l, v, k = "", t = "") => `<div class="hs"${t ? ` title="${esc(t)}"` : ""}><span class="lbl">${l}</span><b class="num ${k}">${v}</b></div>`;
    const ticksLbl = c.ticksDay && c.ticksDay !== ptDate(nowSec()) ? `checks ${md(c.ticksDay).toLowerCase()}` : "checks today";
    $("p-head-stats").innerHTML = `<div class="hstats">` + [
      cell("trades", int(c.trades), "", "every fill since the start, incl. trims and adds"),
      cell("w / l", c.closed != null ? `${int(c.wins)}/${int(c.losses)}` : NA, "", "closed round trips (the ledger), not single fills"),
      cell(ticksLbl, int(c.ticksToday)),
      cell("vs s&p today", pts(M.today.vsSpy), cls(M.today.vsSpy), "the bot's day minus the S&P 500's day, in percentage points"),
      cell(`vs ${esc(M.mixLabel)} today`, pts(M.today.vsMix), cls(M.today.vsMix), M.mixHow),
      cell("exposure", `${X(M.exposure)}<i class="dim"> / ${X(M.target)}</i>`, "", M.riskNote),
      cell("trend", up == null ? NA : `${up ? "UP" : "DOWN"} ${pct(gap)}`, up ? "up" : "down", "S&P 500 vs its 200-day average; under it, no new buys"),
      cell("scanned", F ? `${int(F.analyzed)}→${int(F.ranked)}` : `${int(s.universe_size)}→${int(s.passed)}`, "", "stocks checked → ranked (passed every price check)"),
      cell("next rebal", md(s.next_rebalance).toUpperCase()),
    ].join("") + `</div>` + (D.inferred ? `<span class="tag warn">inferred</span>` : "");
    const chk = s.check || {}, alert = /below the sell line/.test(chk.verdict || "");
    $("lv-check").textContent = chk.verdict ? `${chk.verdict}${fin(chk.t) ? ` (${ptStamp(chk.t)})` : ""}` : "";
    $("lv-check-wrap").classList.toggle("alert", alert);
  },
});

// ================================================================ ticker tape with the LIVE pill (css marquee, static with fx off)
ISB.panel({
  id: "feed", tab: "live",
  mount(el) {
    el.insertAdjacentHTML("beforeend", `<button class="feed-pause" type="button" aria-label="pause the ticker" aria-pressed="false">❚❚</button>`);
    el.querySelector(".feed-pause").addEventListener("click", e => {
      const on = el.classList.toggle("paused");
      e.currentTarget.setAttribute("aria-pressed", String(on));
      e.currentTarget.textContent = on ? "▶" : "❚❚";
    });
  },
  render(el, D) {
    const pill = el.querySelector(".live-pill");
    if (pill) {
      pill.className = "live-pill " + D.fresh;
      pill.innerHTML = `<i class="dot${D.fresh === "live" ? " live" : ""}"></i>` +
        (D.fresh === "live" ? "LIVE" : D.fresh === "stale" ? `STALE ${D.staleMin} MIN` : D.fresh === "error" ? "ERROR" : "CLOSED");
    }
    const items = D.feed.map(f => `<span class="fi ${f.tone}"${f.sym ? ` data-open-stock="${esc(f.sym)}"` : ""}>${esc(f.text)}</span>`).join(`<i class="fsep">◆</i>`);
    const body = $("p-feed");
    body.innerHTML = `<div class="feed-track" aria-hidden="true" style="--dur:${Math.max(30, D.feed.length * 5)}s"><span class="feed-run">${items}<i class="fsep">◆</i></span><span class="feed-run">${items}<i class="fsep">◆</i></span></div>` +
      `<ul class="sr">${D.feed.map(f => `<li>${esc(f.text)}</li>`).join("")}</ul>`;
  },
});

// ================================================================ wallet + daily-moves grid
ISB.panel({
  id: "wallet", tab: "live",
  render(el, D) {
    const M = D.money, c = D.counts, F = D.funnel, s = D.raw;
    const nh = D.holdings.length;
    const st = F && F.market && F.market.ok === false ? ["TREND DOWN", "warn"] : nh ? ["ACTIVE", "up"] : ["IN CASH", "dim"];
    meta(el, `<span class="${st[1]}">● ${st[0]}</span>`);
    const sub = el.querySelector(".pnl-sub");
    if (sub) sub.textContent = `paper · since ${md(D.start.date).toLowerCase()}`;
    const part = (l, v, t = "") => `<div class="wl"${t ? ` title="${esc(t)}"` : ""}><span>${l}</span><b class="num ${cls(v)}">${signed(v)}</b></div>`;
    const best = D.best, worst = D.worst;
    const notBought = F && F.src === "audit" ? F.passed + (F.vetoed ? Object.values(F.vetoed).reduce((a, b) => a + b, 0) : 0) : null;
    const bench = (l, v) => `<div class="wb"><span class="lbl">${l}</span><b class="num">${money(v)}</b>
      <span class="num ${cls(fin(v) && D.start.cash ? v - D.start.cash : null)}">${fin(v) && D.start.cash ? signed(v - D.start.cash) : NA}</span>
      <span class="dim">bot ${fin(v) && fin(M.equity) ? (M.equity >= v ? "ahead " : "behind ") + money(Math.abs(M.equity - v)) : NA}</span></div>`;
    // shares actually used up to the last session vs the one that starts later (from the audit's mix parts)
    const lastSess = D.vs && D.vs.days.length ? D.vs.days[D.vs.days.length - 1].d : null, pc = x => Math.round(x * 100) + "%";
    const mParts = (M.mixParts || []).filter(x => Array.isArray(x) && fin(x[1])), usedP = mParts.filter(x => !lastSess || x[0] <= lastSess), nextP = mParts.filter(x => lastSess && x[0] > lastSess);
    const usedW = usedP.length ? `stock share used so far: ${usedP.map(x => pc(x[1])).join(", then ")}${nextP.length ? `; ${nextP.map(x => pc(x[1]) + " from " + md(x[0])).join(", ")}` : ""}`
      : M.mixTargets && M.mixTargets.length ? `stock share used so far: ${M.mixTargets.map(pc).join(", then ")}` : "";
    const startW = D.start.cash && D.start.cash % 1000 === 0 ? "$" + D.start.cash / 1000 + "k" : money(D.start.cash);
    $("p-wallet").innerHTML = `
      <div class="lbl">all-time p&amp;l</div>
      <div class="w-big num ${cls(M.pnl)}">${signed(M.pnl)} <span class="w-pc">(${pct(M.pnlPct, 2)})</span></div>
      <div class="w-grid">
        <div title="${worst ? esc(`biggest loss: ${worst.sym} ${signed(worst.pnl)} (${pct(worst.ret)})`) : ""}"><span class="lbl">biggest win</span><b class="num up">${best ? signed(best.pnl) : NA}</b><span class="dim">${best ? `${esc(best.sym)} ${pct(best.ret)}` : "no winning trip yet"}</span></div>
        <div><span class="lbl">closed</span><b class="num">${int(c.closed)}</b><span class="dim">round trips</span></div>
        <div><span class="lbl">w / l</span><b class="num">${c.closed != null ? `${int(c.wins)}/${int(c.losses)}` : NA}</b><span class="dim">${fin(c.avgWin) ? `avg ${pct(c.avgWin / 100)} / ${pct(c.avgLoss / 100)}` : ""}</span></div>
        <div title="latest scan: vetoed by the AI judge or news, or blocked (market trend, rebuy ban), or passed on"><span class="lbl">not bought</span><b class="num">${int(notBought)}</b><span class="dim">latest scan</span></div>
      </div>
      ${M.realized != null ? `<div class="w-parts">
        ${part("realized (closed trips)", M.realized)}
        ${part("open positions", M.unrealized, M.unrealizedNote)}
        ${part("T-bill interest", M.tbillIncome)}
        ${part("T-bill trading costs", M.tbillFees)}
        ${part("BIL price drift", M.bilDrift, "BIL's price move on the parked cash")}
        ${part("other (rounding)", M.other)}
        <div class="wl tot"><span>= total</span><b class="num ${cls(M.total)}">${signed(M.total)}</b></div></div>`
      : `<p class="note">the realized / open split shows once the bot publishes its audit ledger.</p>`}
      <div class="w-bench">${bench(`same ${startW} in the S&amp;P 500`, M.same)}${bench(`in the ${esc(M.mixLabel)}`, M.mix)}</div>
      <p class="note">${esc(M.mixLabel)} = the stock share in force each day x the S&amp;P 500, the rest in T-bills (BIL), rebalanced daily${usedW ? ` (${usedW})` : ""}.${M.mixSplit ? ` the target from now on is ${esc(M.mixSplit)}.` : ""}</p>`;
    // daily-moves grid
    const H = D.heat, ph = $("p-heat");
    if (!H || !H.rows.length) { ph.innerHTML = H ? "" : `<p class="note">the daily-moves grid needs px_hist (published by the morning scan).</p>`; return; }
    const cols = H.days.concat(H.rows.some(r => r.cells.length > H.days.length) ? ["now"] : []);
    const cell = (r, x) => {
      if (!x) return `<td class="hc nil"></td>`;
      const v = x.pct, k = !x.held ? "nil" : !fin(v) ? "nil" : v > 0 ? "pos" : v < 0 ? "neg" : "zero";
      const a = fin(v) ? Math.min(1, Math.abs(v) / 0.06) : 0, txt = x.held && fin(v) ? `${v > 0 ? "+" : v < 0 ? MINUS : ""}${Math.abs(v * 100).toFixed(0)}` : "·";
      const tip = `${r.sym} · ${x.d === "now" ? "now (live)" : md(x.d)} · ${pct(v)} · ${x.held ? (x.buy ? "bought that day" : x.sell ? "sold that day" : "held") : "not held"}`;
      return `<td class="hc ${k}${x.buy ? " buy" : ""}${x.sell ? " sell" : ""}" style="--a:${(0.15 + a * 0.75).toFixed(2)}" title="${esc(tip)}">${txt}</td>`;
    };
    ph.innerHTML = `<div class="mini-h heat-h"><i class="dot"></i>daily moves · ${H.rows.length} stocks × ${H.days.length} days · % · outlined = bought that day</div>
      <div class="tbl-wrap"><table class="heat num"><thead><tr><th></th>${cols.map(d => `<th>${d === "now" ? "NOW" : esc(md(d).replace(/^(\w{3}) (\d+)$/, (m, a, b) => a[0] + b))}</th>`).join("")}</tr></thead><tbody>
      ${H.rows.map(r => `<tr class="${r.sold ? "sold" : ""}"><th data-open-stock="${esc(r.sym)}">${esc(r.sym)}${r.sold ? ` <i class="tag">SOLD</i>` : ""}</th>${cols.map((d, i) => cell(r, r.cells[i])).join("")}</tr>`).join("")}
      </tbody></table></div>`;
  },
});

// ================================================================ equity: closed-trade callout + price tag on the right side
let EQX = null;
function placeTag(info) {
  if (!EQX || !info || !info.chart) return;
  const ch = info.chart, ds = ch.data.datasets[0], tag = EQX.querySelector(".eqx-tag"), wrap = ch.canvas.parentElement;
  if (!tag || !ds || !ds.data.length) return;
  const last = ds.data[ds.data.length - 1], y = typeof last === "object" ? last.y : last;
  if (!fin(y) || !ch.scales.y) { tag.hidden = true; return; }
  tag.hidden = false;
  tag.textContent = money(y);
  tag.className = "eqx-tag num " + (ISB.charts && ds.borderColor === ISB.charts.C.down ? "down" : "up");
  tag.style.top = (wrap.offsetTop + ch.scales.y.getPixelForValue(y) - 9) + "px";
}
ISB.on("equity:drawn", placeTag);
ISB.panel({
  id: "equity-x", tab: "live",
  mount(el) { EQX = el; },
  render(el, D) {
    const L = D.lastClosed;
    el.innerHTML = (L ? `<div class="eqx-call ${L.pnl > 0 ? "up" : "down"}"><span class="lbl">closed · ${esc(L.sym)} · ${int(L.days)}d · ${esc(md(L.closed))}</span>
        <b class="num">${signed(L.pnl)}</b><span class="num">${pct(L.ret)}</span></div>` : "") + `<span class="eqx-tag num" hidden></span>`;
    if (ISB.charts && ISB.charts.equity) requestAnimationFrame(() => { const ch = document.getElementById("c-live"); const c = ch && window.Chart && Chart.getChart(ch); if (c) placeTag({chart: c}); });
  },
});

// ================================================================ vs oscillator: bot minus the mix (filled wave), bot minus the S&P (line)
let VS_MODE = null;
ISB.panel({
  id: "vs", tab: "live",
  mount(el, api) {
    const b = api.body, cv = $("c-vs");
    b.insertAdjacentHTML("afterbegin", `<div class="vs-top"><div class="seg seg-sm" id="vs-mode" role="group" aria-label="range"><button type="button" data-m="days">DAYS</button><button type="button" data-m="today">TODAY</button></div><div class="vs-read num" id="vs-read"></div></div>`);
    b.insertAdjacentHTML("beforeend", `<div class="vs-key"><span><i class="k-fill"></i><span id="vs-k1">vs mix</span></span><span><i class="k-line"></i>vs S&amp;P 500</span></div><p class="note" id="vs-note"></p>`);
    b.querySelectorAll("#vs-mode button").forEach(x => x.addEventListener("click", () => { VS_MODE = x.dataset.m; api.invalidate(); }));
    const fc = api.canvas(cv);
    if (fc) fc.onResize = () => this._draw && this._draw();
    ISB.fx && ISB.fx.scrub(cv, {count: () => (this._pts || []).length, xAt: i => this._x ? this._x(i) : 0,
      onMove: (i, e) => { const p = this._pts[i]; if (!p) return; this._hi = i; this._draw();
        api.tip(`<b>${p.lab}</b><br>bot ${pct(p.bot, 2)} · S&amp;P ${pct(p.spy, 2)}<br>vs mix ${pts(p.vsMix)} · vs S&amp;P ${pts(p.vsSpy)}${p.gap ? `<br><span class="warn">spans ${p.gap} missed session${p.gap > 1 ? "s" : ""} (bot offline)</span>` : ""}`, e.clientX, e.clientY); },
      onEnd: () => { this._hi = null; this._draw(); api.tip(null); }});
  },
  render(el, D, api) {
    const mode = VS_MODE || (D.open && D.vs.intraday.length > 2 ? "today" : "days");
    el.querySelectorAll("#vs-mode button").forEach(x => x.classList.toggle("on", x.dataset.m === mode));
    const P = mode === "today" ? D.vs.intraday.map(x => Object.assign({lab: ptClock(x.t) + " PT"}, x))
      : D.vs.days.map(x => Object.assign({lab: md(x.d)}, x));
    this._pts = P;
    $("vs-k1").textContent = "vs " + D.money.mixLabel;
    const T = D.money.today;
    $("vs-read").innerHTML = `<span>today <b class="${cls(T.vsMix)}">${pts(T.vsMix)}</b> vs mix · <b class="${cls(T.vsSpy)}">${pts(T.vsSpy)}</b> vs S&amp;P</span>
      <span>since start <b class="${cls(D.vs.sinceMix)}">${pts(D.vs.sinceMix)}</b> vs ${esc(D.money.mixLabel)} · <b class="${cls(D.vs.sinceSpy)}">${pts(D.vs.sinceSpy)}</b> vs S&amp;P</span>`;
    const sw = fin(D.money.target) ? ISB.util.shareWords(D.money.target) : D.share, ex = D.money.exposure;
    $("vs-note").textContent = (sw && sw.bills > 0 ? `the bot aims for ${sw.words}${fin(ex) ? ` (invested ${ex.toFixed(2)}x the account now)` : ""}, so it falls less than the S&P on down days by design. ` : "") + D.vs.mixNote +
      (mode === "days" && P.some(p => p.gap) ? " hollow points span days the bot was offline." : "");
    const cv = $("c-vs"); cv.setAttribute("aria-label", `bot minus the ${D.money.mixLabel} and minus the S&P 500, ${mode}; since start ${pts(D.vs.sinceMix)} and ${pts(D.vs.sinceSpy)}`);
    const self = this;
    this._draw = () => {
      const fc = api.canvas(cv); if (!fc || !fc.w) return;
      const g = fc.ctx, W = fc.w, H = fc.h, col = C(), P2 = self._pts || [];
      fc.clear();
      if (P2.length < 2) { g.fillStyle = col.dim; g.font = "11px " + col.mono; g.fillText(P2.length ? "one day so far" : "no data yet", 8, H / 2); return; }
      const ys = P2.flatMap(p => [p.vsMix, p.vsSpy]).filter(fin), m = Math.max(0.002, ...ys.map(Math.abs)) * 1.15;
      const L = 6, R = W - 6, xAt = i => L + i * (R - L) / (P2.length - 1), yAt = v => H / 2 - v / m * (H / 2 - 10);
      self._x = xAt;
      g.strokeStyle = col.axis; g.lineWidth = 1; g.beginPath(); g.moveTo(0, H / 2 + .5); g.lineTo(W, H / 2 + .5); g.stroke();
      const path = key => { g.beginPath(); let on = false;
        P2.forEach((p, i) => { const v = p[key]; if (!fin(v)) return; const x = xAt(i), y = yAt(v);
          if (!on) { g.moveTo(x, y); on = true; } else { const px = xAt(i - 1), py = yAt(P2[i - 1][key] || 0); const cx = (px + x) / 2; g.bezierCurveTo(cx, py, cx, y, x, y); } }); };
      // filled wave: two clipped passes, green above zero and red below
      [["up", 0, H / 2], ["down", H / 2, H]].forEach(([k, y0, y1]) => {
        g.save(); g.beginPath(); g.rect(0, y0, W, y1 - y0); g.clip();
        path("vsMix"); g.lineTo(xAt(P2.length - 1), H / 2); g.lineTo(xAt(0), H / 2); g.closePath();
        g.fillStyle = k === "up" ? "rgba(43,255,136,.16)" : "rgba(255,77,106,.16)"; g.fill();
        path("vsMix"); g.strokeStyle = col[k]; g.lineWidth = 1.8; g.stroke(); g.restore();
      });
      path("vsSpy"); g.setLineDash([3, 3]); g.strokeStyle = col.info; g.lineWidth = 1.2; g.stroke(); g.setLineDash([]);
      P2.forEach((p, i) => { if (!p.gap || !fin(p.vsMix)) return; g.beginPath(); g.arc(xAt(i), yAt(p.vsMix), 3.5, 0, 7); g.fillStyle = col.bg; g.fill(); g.strokeStyle = col.warn; g.lineWidth = 1.2; g.stroke(); });
      if (self._hi != null && P2[self._hi]) { const x = xAt(self._hi); g.strokeStyle = col["txt-2"]; g.globalAlpha = .5; g.beginPath(); g.moveTo(x, 0); g.lineTo(x, H); g.stroke(); g.globalAlpha = 1; }
      g.fillStyle = col.dim; g.font = "10px " + col.mono; g.textAlign = "left"; g.fillText(P2[0].lab, L, H - 2); g.textAlign = "right"; g.fillText(P2[P2.length - 1].lab, R, H - 2); g.textAlign = "left";
    };
    this._draw();
  },
  hide() { ISB.fx && ISB.fx.tip(null); },
});

// ================================================================ risk: target vs actual exposure, swings, history
ISB.panel({
  id: "risk", tab: "live",
  render(el, D) {
    const R = D.risk, sw = D.share, tb = D.tbill || {}, w = v => fin(v) ? Math.max(0, Math.min(100, v * 100)).toFixed(1) + "%" : "0";
    const hist = R.hist || [];
    const swNow = fin(R.target) ? ISB.util.shareWords(R.target) : sw, nextUp = sw && fin(R.target) && fin(R.lev) && R.lev !== R.target;
    meta(el, swNow ? esc(swNow.words) + (nextUp ? ` → ${esc(sw.words)}` : "") : "");
    const eT = fin(R.target) ? R.target : R.lev;
    const capTxt = fin(R.cap) && fin(eT) ? `no stock over ${Math.round(R.cap * 100)}% of the stock part (${Math.round(R.cap * eT * 100)}% of the account at the current target${nextUp ? `, ${Math.round(R.cap * R.lev * 100)}% after the switch` : ""})` : "";
    $("p-risk").innerHTML = `
      <div class="rk-meter" title="${esc(R.note)}"><i class="rk-in" style="width:${w(R.exposure)}"></i><i class="rk-tg" style="left:${w(R.target)}"></i>${fin(R.lev) && R.lev !== R.target ? `<i class="rk-tg nx" style="left:${w(R.lev)}"></i>` : ""}</div>
      <div class="rk-row num"><span>invested <b>${X(R.exposure)}</b></span><span>target now <b>${X(R.target)}</b></span>${fin(R.lev) && R.lev !== R.target ? `<span class="warn">params say <b>${X(R.lev)}</b> (next rebalance)</span>` : ""}</div>
      <dl class="kvs">
        ${R.mode ? `<div><dt>mode</dt><dd>${esc(R.mode)}</dd></div>` : ""}
        <div><dt>picks' swing</dt><dd class="num">${fin(R.sleeveVol) ? pct(R.sleeveVol, 0) + " a year" : `${NA} <span class="dim">(not published yet)</span>`}</dd></div>
        <div><dt>S&amp;P 500 swing</dt><dd class="num">${fin(R.spyVol) ? pct(R.spyVol, 0).replace("+", "") + " a year" : NA}</dd></div>
        <div><dt>T-bills (${esc(tb.sym || "BIL")})</dt><dd class="num">${money(tb.value)}</dd></div>
        <div><dt>T-bill interest received</dt><dd class="num ${cls(tb.paid)}">${signed(tb.paid)}</dd></div>
        <div><dt>T-bill trading costs</dt><dd class="num">${fin(tb.fees) ? signed(-tb.fees) : NA}</dd></div>
      </dl>
      ${hist.length > 1 ? `<div class="rk-h"><span class="lbl">target share</span>${spark(hist.map(x => x[1]), 120, 18, "info")}<span class="lbl">S&amp;P swing</span>${spark(hist.map(x => x[3]), 120, 18, "warn")}<span class="dim num">${md(hist[0][0])} → ${md(hist[hist.length - 1][0])}</span></div>` : ""}
      ${capTxt ? `<p class="note">${capTxt}.</p>` : ""}
      ${(R.shadows || []).map(x => `<p class="note">shadow test of ${esc(x.label)} since ${md(x.since)}: <span class="${cls(x.pct)}">${pct(x.pct)}</span> vs live <span class="${cls(x.live_pct)}">${pct(x.live_pct)}</span> (not traded)</p>`).join("")}
      ${R.note ? `<p class="note">${esc(R.note)}</p>` : ""}`;
  },
});

// ================================================================ session stats, post-style, real numbers
let ST_MODE = "scan";
ISB.panel({
  id: "stats", tab: "live",
  mount(el, api) {
    const h = el.querySelector(".pnl-meta");
    if (h) { h.innerHTML = `<span class="seg seg-sm" id="st-mode"><button type="button" data-m="scan">LAST SCAN</button><button type="button" data-m="all">ALL TIME</button></span>`;
      h.querySelectorAll("button").forEach(b => b.addEventListener("click", () => { ST_MODE = b.dataset.m; api.invalidate(); })); }
  },
  render(el, D) {
    el.querySelectorAll("#st-mode button").forEach(b => b.classList.toggle("on", b.dataset.m === ST_MODE));
    const F = D.funnel, A = D.allTime, c = D.counts, s = D.raw, li = (t, k = "") => `<li class="${k}"><span class="ar">-&gt;</span>${t}</li>`;
    const byK = o => Object.entries(o || {}).filter(([, v]) => v).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${esc(lbl(D, k).toLowerCase())} ${int(v)}`).join(" · ");
    let out = "";
    if (ST_MODE === "scan") {
      if (!F) { $("p-stats").innerHTML = empty("no scan breakdown yet"); return; }
      if (F.src !== "audit") out = `<ul class="post">${li(`${int(F.analyzed)} stocks in the list, ${int(F.ranked)} ranked`)}${li(`filtered ${int(F.filtered)}: ${byK(F.out)}`)}</ul><p class="note"><span class="tag warn">inferred</span> ${esc(F.note)}</p>`;
      else {
        const T = D.todayStats || {};
        out = `<ul class="post">
          ${li(`scanned <b>${int(F.analyzed)}</b> stocks at the ${md(F.day)} close · ${int(F.held)} held → <b>${int(F.setups)}</b> setups`)}
          ${li(`filtered <b>${int(F.filtered)}</b> <span class="dim">(first check failed: ${byK(F.out)}${Object.values(F.vetoed).some(Boolean) ? ` · vetoed: ${byK(F.vetoed)}` : ""})</span>`)}
          ${li(`passed the price checks, not bought <b>${int(F.passed)}</b> <span class="dim">(${byK(Object.assign({}, F.blocked, F.passed_on)) || "none"})</span>`)}
          ${li(`executed <b>${int(F.executed)}</b> · exec rate <b>${fin(F.exec_rate) ? (F.exec_rate * 100).toFixed(2) + "%" : NA}</b> of setups`)}
          ${li(`check: ${int(F.setups)} = ${int(F.filtered)} + ${int(F.passed)} + ${int(F.executed)} ${F.ok ? '<span class="up">✓</span>' : '<span class="down">audit mismatch</span>'}`, F.ok ? "" : "down")}
          ${fin(T.checks) ? li(`that session: ${int(T.checks)} checks · rescanned ${int(T.rescanned)} · fills ${Object.entries(T.fills || {}).filter(([, v]) => v).map(([k, v]) => `${v} ${k.toLowerCase()}`).join(", ") || "none"} · bot ${pct(T.pct, 2)} vs S&amp;P ${pct(T.spy_pct, 2)}`) : ""}
        </ul>${F.note ? `<p class="note">${esc(F.note)}</p>` : ""}`;
      }
    } else {
      if (!A) { $("p-stats").innerHTML = empty("all-time counts start once the bot publishes its audit"); return; }
      const fl = A.fills || {};
      const days = Object.entries(s.days || {}).filter(([, v]) => Array.isArray(v) && fin(v[0]));
      const lo = days.reduce((a, b) => !a || b[1][0] < a[1][0] ? b : a, null), hi = days.reduce((a, b) => !a || b[1][0] > a[1][0] ? b : a, null);
      const ex = Object.entries(A.exits || {}).map(([k, v]) => `${esc(((D.A || {}).exits || {})[k] || k)}: ${int(v.n)} (${signed(v.pnl)})`).join(" · ");
      const sl = A.slip;
      out = `<ul class="post">
        ${li(`<b>${int(A.scans)}</b> scans × ~${int(F && F.analyzed)} stocks = <b>${int(A.stockDays)}</b> stock-days (${int(A.distinct)} distinct stocks, ${int(A.closes)} closes)`)}
        ${li(`filtered ${int(A.out)} · vetoed ${int(A.vetoed)} · blocked ${int(A.blocked)} · passed on ${int(A.passed_on)} <span class="dim">stock-days</span>`)}
        ${li(`entries ${int(A.entry)} · held ${int(A.held)} stock-days`)}
        ${li(`executed <b>${int(c.trades)}</b> fills: ${int(fl.BUY)} buys · ${int(fl.ADD)} adds · ${int(fl.TRIM)} trims · ${int(fl.SELL)} sells`)}
        ${li(`closed <b>${int(c.closed)}</b>: <span class="up">${int(c.wins)} win${c.wins === 1 ? "" : "s"}</span> · <span class="down">${int(c.losses)} loss${c.losses === 1 ? "" : "es"}</span>`)}
        ${ex ? li(`exits: ${ex}`) : ""}
      </ul>
      <div class="post-k num">
        <span>win rate <b>${fin(c.winRate) ? c.winRate.toFixed(1) + "%" : NA}</b> (${int(c.wins)} of ${int(c.closed)})</span>
        <span>avg win <b class="up">${fin(c.avgWin) ? pct(c.avgWin / 100) : NA}</b> · avg loss <b class="down">${fin(c.avgLoss) ? pct(c.avgLoss / 100) : NA}</b></span>
        <span>realized <b class="${cls(D.money.realized)}">${signed(D.money.realized)}</b></span>
      </div>
      <p class="note">balance ${money(D.start.cash)} → ${lo ? `${money(lo[1][0])} (low, ${md(lo[0])})` : NA} → ${hi ? `${money(hi[1][0])} (high, ${md(hi[0])})` : NA} → ${money(D.money.equity)} now</p>
      ${sl && fin(sl.mean) ? `<p class="note">${esc(sl.note || "fill vs the close the decision used")}: mean ${pct(sl.mean, 2)}, worst ${pct(sl.worst, 1)} over ${int(sl.n)} fills${sl.bf ? ` (${int(sl.bf)} plans backfilled)` : ""}</p>` : ""}
      ${A.dark.length ? `<p class="note warn">no data (bot offline): ${A.dark.map(md).join(", ")}${A.partial.length ? ` · partial: ${A.partial.map(md).join(", ")}` : ""} (inferred from the equity points)</p>` : ""}`;
    }
    $("p-stats").innerHTML = out + `<p class="note">losers and skipped setups matter as much as winners. <a href="#how" data-tab-link="how">how to judge any trading bot</a></p>`;
    const a = el.querySelector("[data-tab-link]");
    if (a) a.onclick = e => { e.preventDefault(); ISB.tabs.go("how"); };
  },
});

// ================================================================ score ladder (the audit's ranked rows + its buy/keep lines)
ISB.panel({
  id: "ladder", tab: "live",
  render(el, D) {
    const Ld = D.ladder, Ln = D.lines || {};
    if (!Ld.length) { $("p-ladder").innerHTML = empty("no ranked stocks in the latest scan", D.hasAudit ? "" : "the ladder needs the audit block"); return; }
    meta(el, fin(Ln.buy) ? `buy ≥ ${Ln.buy.toFixed(2)} · keep ≥ ${fin(Ln.keep) ? Ln.keep.toFixed(2) : NA}` : "");
    const sub = el.querySelector(".pnl-sub"); if (sub) sub.textContent = `score: display convention (cap ${int(Ln.cap)}), higher = stronger trend`;
    const ss = Ld.map(r => r.s).concat([Ln.keep]).filter(fin), lo = Math.min(...ss) - 0.6, hi = Math.max(100, ...ss);
    const bw = v => fin(v) ? Math.max(3, (v - lo) / (hi - lo) * 100).toFixed(1) : 0;
    const tone = a => ({HOLD: "up", ENTRY: "info", BUY: "info", SWAP: "warn", SELL: "warn", EXIT: "warn", SKIP: "dim", VETO: "down"})[a] || "dim";
    const row = (r, i) => {
      const cl = D.closes(r.sym), w = cl ? spark(cl.slice(-20).map(x => x[1])) : "";
      const right = r.held ? `<b class="num ${cls(r.unreal)}">${signed(r.unreal)}</b>` : `<span class="num ${cls(r.g90)}">${pct(r.g90, 0)}<i class="dim"> 90d</i></span>`;
      return `<div class="lr ${tone(r.act)}${r.held ? " held" : ""}" data-open-stock="${esc(r.sym)}" tabindex="0" title="${esc(r.note || "")}">
        <span class="lr-s num">${fin(r.s) ? r.s.toFixed(1) : "#" + r.rank}</span>
        <span class="lr-a">${esc(r.act || "")}</span>
        <span class="lr-w"><b>${esc(r.sym)}</b><i>#${int(r.rank)} ${esc(r.name || "")}</i></span>
        <span class="lr-bar"><i style="width:${bw(r.s)}%"></i></span>
        <span class="lr-sp">${w}</span>
        ${fin(r.judge) ? `<span class="lr-j" title="AI judge percentile among passing stocks (a weak return model)">AI ${Math.round(r.judge * 100)}</span>` : `<span class="lr-j"></span>`}
        <span class="lr-v">${right}</span></div>`;
    };
    let out = "", buyDone = false, keepDone = false;
    Ld.forEach((r, i) => {
      if (!buyDone && fin(Ln.buy_rank) && r.rank > Ln.buy_rank) { buyDone = true; out += `<div class="lr-line info">── BUY LINE ${fin(Ln.buy) ? Ln.buy.toFixed(2) : ""} · top ${int(Ln.buy_rank)} are bought at a rebalance (${md(D.funnel && D.funnel.next_rebalance)}) ──</div>`; }
      if (!keepDone && fin(Ln.keep_rank) && r.rank > Ln.keep_rank) { keepDone = true; out += `<div class="lr-line warn">── KEEP LINE ${fin(Ln.keep) ? Ln.keep.toFixed(2) : ""} · below #${int(Ln.keep_rank)} a holding is swapped out ──</div>`; }
      out += row(r, i);
    });
    if (!keepDone && fin(Ln.keep_rank)) out += `<div class="lr-line warn">── KEEP LINE ${fin(Ln.keep) ? Ln.keep.toFixed(2) : ""} · below #${int(Ln.keep_rank)} a holding is swapped out ──</div>`;
    if (D.ladderFails.length) out += `<div class="lr-line dim">── strong, but failed a check ──</div>` + D.ladderFails.map(r => `<div class="lr fail" data-open-stock="${esc(r.sym)}" tabindex="0">
        <span class="lr-s num">${fin(r.s) ? r.s.toFixed(1) : NA}</span><span class="lr-a">${esc(r.act || "SKIP")}</span>
        <span class="lr-w"><b>${esc(r.sym)}</b><i>${esc(r.name || "")}</i></span><span class="lr-why">first failure: ${esc(r.first || NA)}${r.note ? ` · ${esc(r.note)}` : ""}</span></div>`).join("");
    $("p-ladder").innerHTML = out;
    $("p-ladder").querySelectorAll(".lr").forEach(x => x.addEventListener("pointerenter", () => ISB.focus(x.dataset.openStock)));
  },
});

// ================================================================ trade tape: every fill as a dot on the account-value wave, T-bill moves below
ISB.panel({
  id: "tape", tab: "live",
  mount(el, api) {
    const cv = $("c-tape"), fc = api.canvas(cv);
    if (fc) fc.onResize = () => this._draw && this._draw();
    ISB.fx && ISB.fx.scrub(cv, {count: () => (this._ev || []).length, xAt: i => this._x ? this._x(i) : 0,
      onMove: (i, e) => { const x = this._ev[i]; if (!x) return; this._hi = i; this._draw(); api.tip(x.tip, e.clientX, e.clientY); },
      onEnd: () => { this._hi = null; this._draw(); api.tip(null); }});
  },
  render(el, D, api) {
    const tb = (D.tbill || {}).moves || [];
    const ev = D.trades.filter(x => fin(x.at)).map(x => {
      const v = fin(x.shares) && fin(x.price) ? x.shares * x.price : null;
      return {t: x.at, y: fin(x.eq) ? x.eq : null, v, side: x.side, sym: x.sym, pnl: x.pnl,
        tip: `<b>${esc(x.side)} ${esc(x.sym)}</b> · ${ptStamp(x.at)}<br>${fin(x.shares) ? Number(x.shares).toFixed(2) : NA} sh @ ${money(x.price)} = ${money(v)}` +
          (x.pnl != null ? `<br>trade p&amp;l <span class="${cls(x.pnl)}">${signed(x.pnl)}</span>${fin(x.ret) ? ` (${pct(x.ret)})` : ""}` : "") +
          (fin(x.eq) ? `<br>account after: ${money(x.eq)}` : "") + `<br><span class="dim">${esc(x.reason || "")}</span>`};
    }).concat(tb.map(m => ({t: m[0], tbill: true, v: Math.abs(m[1]), dir: m[1],
      tip: `<b>T-bills ${m[1] > 0 ? "in" : "out"}</b> · ${ptStamp(m[0])}<br>${signed(m[1])} · cost ${pct(m[2], 2).replace("+", "")} a side`}))).sort((a, b) => a.t - b.t || (a.tbill ? 1 : -1));
    this._ev = ev;
    meta(el, `${int(D.trades.length)} fills · ${int(tb.length)} T-bill moves`);
    const cv = $("c-tape");
    cv.setAttribute("aria-label", `${D.trades.length} fills as dots on the account value; the every trade list below has the numbers`);
    const self = this;
    this._draw = () => {
      const fc = api.canvas(cv); if (!fc || !fc.w) return;
      const g = fc.ctx, W = fc.w, H = fc.h, col = C(), E = self._ev || [];
      fc.clear();
      if (!E.length) { g.fillStyle = col.dim; g.font = "11px " + col.mono; g.fillText("no fills yet", 8, H / 2); return; }
      const ys = E.filter(e => !e.tbill && fin(e.y)).map(e => e.y), lo = Math.min(...ys), hi = Math.max(...ys);
      const top = 14, bot = H - 40, lane = H - 22, L = 14, R = W - 14;
      const xAt = i => E.length === 1 ? W / 2 : L + i * (R - L) / (E.length - 1), yAt = v => hi === lo ? (top + bot) / 2 : bot - (v - lo) / (hi - lo) * (bot - top);
      self._x = xAt;
      const vmax = Math.max(...E.filter(e => !e.tbill).map(e => e.v || 0), 1);
      g.strokeStyle = col["edge-2"]; g.lineWidth = 1; g.beginPath();
      let first = true; E.forEach((e, i) => { if (e.tbill || !fin(e.y)) return; const x = xAt(i), y = yAt(e.y); if (first) { g.moveTo(x, y); first = false; } else g.lineTo(x, y); }); g.stroke();
      g.fillStyle = col.dim; g.font = "9px " + col.mono; g.fillText("T-BILLS", 2, lane - 9);
      g.strokeStyle = col.grid; g.beginPath(); g.moveTo(0, lane + .5); g.lineTo(W, lane + .5); g.stroke();
      let lastD = null;
      E.forEach((e, i) => {
        const x = xAt(i), d = ptDate(e.t);
        if (d !== lastD) { g.fillStyle = col.dim; g.font = "9px " + col.mono; g.textAlign = "center"; g.fillText(ptMD(e.t), x, H - 3); g.textAlign = "left"; lastD = d; }
        if (e.tbill) { g.save(); g.translate(x, lane); g.rotate(Math.PI / 4); g.fillStyle = col.dim; g.fillRect(-2.5, -2.5, 5, 5); g.restore(); return; }
        if (!fin(e.y)) return;
        const r = 3.5 + 5.5 * Math.sqrt((e.v || 0) / vmax), k = e.side === "SELL" ? (e.pnl > 0 ? col.up : col.down) : e.side === "TRIM" ? col.warn : col.info;
        g.beginPath(); g.arc(x, yAt(e.y), r, 0, 7); g.fillStyle = k; g.globalAlpha = self._hi == null || self._hi === i ? 1 : .55; g.fill(); g.globalAlpha = 1;
        if (self._hi === i) { g.strokeStyle = col.txt; g.lineWidth = 1.5; g.stroke(); }
      });
    };
    this._draw();
  },
  hide() { ISB.fx && ISB.fx.tip(null); },
});

// ================================================================ decision log: tail -f with colored chips and real reasons
let LOG_F = "all";
const LOG_FS = [["all", "All"], ["trade", "Trades"], ["skip", "Skips"], ["alert", "Alerts"], ["other", "Other"]];
const logKeep = e => LOG_F === "all" ? true : LOG_F === "trade" ? ["BUY", "SELL", "ADD", "TRIM", "TBILL"].includes(e.tag)
  : LOG_F === "skip" ? ["SKIP", "VETO"].includes(e.tag) : LOG_F === "alert" ? e.tag === "ALERT"
  : !["BUY", "SELL", "ADD", "TRIM", "TBILL", "SKIP", "VETO", "ALERT"].includes(e.tag);
let LOG_SEEN = 0;
ISB.panel({
  id: "log", tab: "live",
  mount(el, api) {
    const f = $("lv-log-f");
    f.innerHTML = LOG_FS.map(([k, l]) => `<button type="button" data-k="${k}"${k === LOG_F ? ' class="on"' : ""}>${l}</button>`).join("");
    f.addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; LOG_F = b.dataset.k;
      f.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); api.invalidate(); });
  },
  render(el, D) {
    let rows = D.log.filter(logKeep);
    // in "all", one summary line per scan's skips so 40 skip lines don't bury the trades; the Skips filter lists them all
    if (LOG_F === "all") {
      const g = {};
      rows = rows.filter(e => { if (e.kind !== "skip") return true; const k = e.t; (g[k] = g[k] || []).push(e); return false; });
      Object.entries(g).forEach(([t, es]) => {
        const by = {}; es.forEach(e => by[e.why] = (by[e.why] || 0) + 1);
        rows.push({t: +t, tag: "SKIP", tone: "warn", kind: "skipsum", text: `${es.length} strong stocks not bought: ` +
          Object.entries(by).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n} ${((D.A || {}).whys || {})[k] || k}`).join(" · ") + " (Skips filter lists each one)"});
      });
      rows.sort((a, b) => b.t - a.t);
    }
    rows = rows.slice(0, 200);
    $("lv-log-n").textContent = `${int(D.logN)} logged · ${D.log.filter(e => e.kind === "skip").length} skips · newest first`;
    let day = null, out = D.fresh === "live" ? `<div class="ll cur"><span class="lt">$</span><span>watching ${D.holdings.length} holdings<i class="caret"></i></span></div>` : "";
    const newest = rows.length ? rows[0].t : 0;
    rows.forEach(e => {
      const d = ptDate(e.t);
      if (d !== day) { day = d; out += `<div class="ll-day">── ${esc(dayLabel(d).toLowerCase())} ──</div>`; }
      out += `<div class="ll${LOG_SEEN && e.t > LOG_SEEN ? " new" : ""}"><time class="lt">${ptClock(e.t)}</time><span class="lc ${e.tone}">${e.tag}</span><span class="lx"${e.sym ? ` data-open-stock="${esc(e.sym)}"` : ""}>${esc(e.text)}</span></div>`;
    });
    $("lv-log").innerHTML = out || empty("nothing logged here yet");
    LOG_SEEN = Math.max(LOG_SEEN, newest);
  },
});
})();
