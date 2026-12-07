/* check chain: the real checks from audit.checks around one core, a cloud of this scan's stocks behind them
   (each dot sits by the first check it failed), and the dom list as the source of truth */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$, esc, fin} = ISB.util;
const {pct, int, share, money, NA} = ISB.fmt;

// group colors: whatever groups the bot publishes, known ones get their own neon (red stays for fails)
const GRP = {setup: "#3fd8ff", signal: "#9887ef", safety: "#ffb547", account: "#ff6bd6", rank: "#2ee6c5", slots: "#2ee6c5", exit: "#e76624"};
const SPARE = ["#338ced", "#d28e05", "#00a888", "#e24d8b"];
const grpColor = (g, i = 0) => GRP[g] || SPARE[i % SPARE.length];
const MONO = () => (ISB.charts && ISB.charts.MONO) || "monospace";
const NEWS = {n: "neutral", c: "caution", v: "red flag", p: "positive", u: "no read yet"};

const raw = D => (D && D.raw) || ISB.store.stocks;
const rowsOf = sc => !sc || !sc.rows ? [] : sc.rows.map(r => Object.fromEntries(sc.cols.map((c, i) => [c, r[i]])));
const short = (c, p) => ({history: "HISTORY", trend: "UPTREND", ma: `ABOVE ${p.ma || ""}D`.replace(" D", " AVG"), jump: "NO SPIKE",
  high: "NEAR HIGH", liq: "LIQUID", judge: "AI JUDGE", news: "NEWS / SEC", ban: "NO BAN", market: "MARKET", rank: "RANK",
  net: "SAFETY NET"}[c.k] || String(c.label || c.k).toUpperCase());

// the value of one check for one stock, in words
function valueOf(c, x, s) {
  const v = x;
  if (v == null || v === "") return c.k === "ban" ? "none" : NA;
  switch (c.unit) {
    case "days": return `${int(v)} days of prices`;
    case "score": return `trend score ${Number(v).toFixed(2)}`;
    case "ratio": return `${share(v)} of its 52-week high`;
    case "usd_m": return `$${int(v)}M traded a day`;
    case "pctile": return `judge percentile ${Number(v).toFixed(2)}`;
    case "verdict": return NEWS[v] || String(v);
    case "date": return `ban until ${v}`;
    case "rank": return `#${int(v)}`;
    case "pct":
      if (c.k === "jump") return `biggest 1-day move ${pct(v, 0)}`;
      if (c.k === "net") return `${pct(v)} above the net`;
      if (c.k === "market") return `S&P 500 ${pct(v)} vs its average`;
      return `${pct(v)} vs its average`;
  }
  return String(v);
}
const ruleOf = c => c.rule || `${c.op} ${c.thr}`;

// ---------------------------------------------------------------- state
const S = {sym: null, touched: false, cycleT: 0, nodes: [], dots: null, key: "", data: null, judge: null, fc: null, api: null, hover: -1};

function model(D) {
  const s = raw(D), A = s && s.audit;
  if (!A || !A.checks || !A.scan) return null;
  const rows = rowsOf(A.scan), p = s.params || {};
  const held = new Set(A.scan.held || Object.keys((s.book || {}).pos || {}));
  return {s, A, p, rows, held, checks: A.checks, f: A.scan.funnel || {}, bySym: Object.fromEntries(rows.map(r => [r.sym, r]))};
}
// the stocks you can pick: holdings, planned buys, the best few not held, then near misses
function picks(M) {
  const R = M.rows, out = [], seen = new Set();
  const add = (r, g) => { if (r && !seen.has(r.sym)) { seen.add(r.sym); out.push([g, r]); } };
  R.filter(r => M.held.has(r.sym)).forEach(r => add(r, "held"));
  R.filter(r => r.act === "ENTRY").forEach(r => add(r, "buying"));
  R.filter(r => !M.held.has(r.sym) && r.rank).sort((a, b) => a.rank - b.rank).slice(0, 4).forEach(r => add(r, "top"));
  R.filter(r => r.act === "VETO" || (r.act === "SKIP" && r.why && !r.rank)).sort((a, b) => (b.s || 0) - (a.s || 0)).slice(0, 4).forEach(r => add(r, "missed"));
  return out;
}
function status(M, r) {
  const v = String(r.v || "");
  const st = M.checks.map((c, i) => v[i] === "1" ? "ok" : v[i] === "0" ? "no" : "na");
  const first = st.indexOf("no");
  return {st, first};
}
// "passed all 12" only when all 12 applied; holdings skip a couple (n/a)
function passedTxt(ST, M) {
  const na = ST.st.filter(x => x === "na").length, n = M.checks.length;
  return na ? `no check failed (${n - na} of ${n} apply)` : `passed all ${n}`;
}
// first-failure counts per check for the cloud (the scan's strict partition)
function counts(M) {
  const f = M.f, o = f.out || {}, ve = f.vetoed || {}, bl = f.blocked || {}, po = f.passed_on || {};
  const n = {};
  M.checks.forEach(c => { n[c.k] = (o[c.k] || 0) + (ve[c.k] || 0) + (bl[c.k] || 0); });
  const rk = Object.values(po).reduce((a, b) => a + (b || 0), 0);
  if ("rank" in n) n.rank += rk;
  return {n, core: (f.held || 0) + (f.entry || 0), total: f.analyzed || 0};
}

// ---------------------------------------------------------------- layout + cloud (rebuilt on width change or new scan)
function layout() {
  const fc = S.fc, M = S.data;
  if (!fc || !M || !fc.w) return;
  const W = fc.w, H = fc.h, cx = W / 2, cy = H / 2 - 6, ph = W < 520;
  const rx = W * (ph ? .36 : .40), ry = H * (ph ? .38 : .39), ctx = fc.ctx;
  ctx.font = `600 ${ph ? 8.5 : 9.5}px ${MONO()}`;
  const N = M.checks.length;
  S.core = {x: cx, y: cy, r: ph ? 34 : 46};
  S.nodes = M.checks.map((c, i) => {
    const a = -Math.PI / 2 + i * 2 * Math.PI / N, t = short(c, M.p), w = ctx.measureText(t).width + 12;
    return {c, a, t, w, h: ph ? 16 : 18, x: cx + rx * Math.cos(a), y: cy + ry * Math.sin(a), col: grpColor(c.grp, i)};
  });
  // one dot per k stocks, near the node of the first check it failed; held + bought ones circle the core
  const C = counts(M), max = ph ? 520 : 2100, k = Math.max(1, Math.ceil(C.total / max));
  const rnd = ISB.fx.rng(ISB.fx.hash(M.A.scan.id || "scan"));
  const list = [];
  S.nodes.forEach((nd, i) => {
    const m = Math.round((C.n[nd.c.k] || 0) / k);
    for (let j = 0; j < m; j++) {
      const rr = .42 + .46 * Math.pow(rnd(), .7), aa = nd.a + (rnd() - .5) * (2 * Math.PI / N) * 1.7;
      list.push([aa, rr, i, rnd() * 6.28, .3 + rnd() * .7]);
    }
  });
  for (let j = 0, m = Math.max(C.core ? 1 : 0, Math.round(C.core / k)); j < m; j++) list.push([rnd() * 6.28, .12 + rnd() * .1, -1, rnd() * 6.28, 1]);
  S.dots = list; S.k = k; S.rx = rx; S.ry = ry; S.C = C;
}

function draw(now) {
  const fc = S.fc, M = S.data;
  if (!fc || !fc.w) return;
  fc.clear();
  const ctx = fc.ctx, X = ISB.fx.colors(), FAINT = X.axis;
  if (!M) { ctx.fillStyle = X.dim; ctx.font = "11px " + MONO(); ctx.fillText("waiting for the bot's audit", 12, 20); return; }
  const r = S.sym && M.bySym[S.sym], ST = r ? status(M, r) : null, core = S.core, t = now || 0, moving = !!now;
  // cloud
  ctx.globalAlpha = 1;
  for (const d of S.dots) {
    const nd = d[2] >= 0 ? S.nodes[d[2]] : null, wob = moving ? Math.sin(t * .00035 + d[3]) * .05 : 0;
    const a = d[0] + wob, x = core.x + Math.cos(a) * S.rx * d[1], y = core.y + Math.sin(a) * S.ry * d[1];
    ctx.fillStyle = nd ? nd.col : X.txt;
    ctx.globalAlpha = (nd ? .42 : .8) * d[4] + (nd && S.hover === d[2] ? .4 : 0);
    ctx.fillRect(x, y, 1.6, 1.6);
  }
  ctx.globalAlpha = 1;
  // spokes
  S.nodes.forEach((nd, i) => {
    const s = ST ? ST.st[i] : "na", first = ST && ST.first === i;
    const dx = core.x - nd.x, dy = core.y - nd.y, L = Math.hypot(dx, dy), ex = core.x - dx / L * core.r, ey = core.y - dy / L * core.r;
    ctx.beginPath(); ctx.moveTo(nd.x, nd.y); ctx.lineTo(ex, ey);
    ctx.setLineDash(s === "na" ? [2, 4] : []);
    ctx.strokeStyle = s === "ok" ? nd.col : s === "no" ? X.down : FAINT;
    ctx.globalAlpha = s === "ok" ? .7 : s === "no" ? (first ? 1 : .55) : .5;
    ctx.lineWidth = first ? 2 : 1;
    ctx.stroke(); ctx.setLineDash([]); ctx.globalAlpha = 1;
    if (moving && s === "ok") {               // checks that pass stream into the core
      ctx.fillStyle = nd.col;
      for (let j = 0; j < 4; j++) { const q = ((t * .00045 + j / 4 + i * .07) % 1); ctx.fillRect(nd.x + (ex - nd.x) * q - 1, nd.y + (ey - nd.y) * q - 1, 2, 2); }
    }
  });
  // nodes
  ctx.font = `600 ${fc.w < 520 ? 8.5 : 9.5}px ${MONO()}`;
  S.nodes.forEach((nd, i) => {
    const s = ST ? ST.st[i] : "na", bad = s === "no" || (nd.c.k === "market" && M.A.scan.market && M.A.scan.market.ok === false && !ST);
    const x = nd.x - nd.w / 2, y = nd.y - nd.h / 2;
    ctx.fillStyle = X.bg; ctx.globalAlpha = s === "na" && ST ? .75 : 1;
    ctx.fillRect(x, y, nd.w, nd.h);
    ctx.strokeStyle = bad ? X.down : nd.col; ctx.lineWidth = 1;
    if (bad) { ctx.shadowColor = X.down; ctx.shadowBlur = 10; }
    ctx.strokeRect(x + .5, y + .5, nd.w - 1, nd.h - 1); ctx.shadowBlur = 0;
    ctx.fillStyle = bad ? X.down : nd.col; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(nd.t, nd.x, nd.y + .5); ctx.globalAlpha = 1;
  });
  // core
  ctx.beginPath(); ctx.arc(core.x, core.y, core.r, 0, 6.283);
  ctx.fillStyle = X.panel; ctx.fill();
  const okAll = ST && ST.first < 0;
  ctx.strokeStyle = !ST ? X["edge-2"] : okAll ? X.up : X.down; ctx.lineWidth = 1.5;
  ctx.shadowColor = ctx.strokeStyle; ctx.shadowBlur = 14; ctx.stroke(); ctx.shadowBlur = 0;
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillStyle = X.dim; ctx.font = `600 ${core.r > 40 ? 9 : 8}px ${MONO()}`;
  ctx.fillText("iyanstockbot", core.x, core.y - core.r * .45);
  if (r) {
    ctx.fillStyle = X.txt; ctx.font = `700 ${core.r > 40 ? 15 : 12}px ${MONO()}`;
    ctx.fillText(r.sym, core.x, core.y - 2);
    ctx.fillStyle = r.act === "HOLD" || r.act === "ENTRY" ? X.up : r.act === "VETO" || r.act === "SELL" ? X.down : X.warn;
    ctx.font = `700 ${core.r > 40 ? 10 : 9}px ${MONO()}`;
    ctx.fillText(r.act, core.x, core.y + core.r * .42);
  }
  // badge under the core, like a pill
  const badge = !ST ? null : okAll ? passedTxt(ST, M) : `first failure: ${short(M.checks[ST.first], M.p).toLowerCase()}`;
  if (badge) {
    ctx.font = "600 10px " + MONO();
    const bw = ctx.measureText(badge).width + 16, by = core.y + core.r + 10;
    ctx.fillStyle = okAll ? "rgba(43,255,136,.1)" : "rgba(255,77,106,.1)"; ctx.strokeStyle = okAll ? X.up : X.down;
    ctx.beginPath(); ctx.roundRect ? ctx.roundRect(core.x - bw / 2, by, bw, 18, 9) : ctx.rect(core.x - bw / 2, by, bw, 18); ctx.fill(); ctx.stroke();
    ctx.fillStyle = okAll ? X.up : X.down; ctx.fillText(badge, core.x, by + 9.5);
  }
  // legend, bottom left
  ctx.textAlign = "left"; ctx.font = "600 9px " + MONO();
  const gs = [...new Set(M.checks.map(c => c.grp))];
  gs.forEach((g, i) => {
    const y = fc.h - 12 - (gs.length - 1 - i) * 13;
    ctx.fillStyle = grpColor(g, i); ctx.fillRect(8, y - 1, 16, 2);
    ctx.fillStyle = X.dim; ctx.fillText(String(g).toUpperCase(), 30, y);
  });
  ctx.textAlign = "right"; ctx.fillStyle = X.dim;
  ctx.fillText(`1 dot = ${S.k} stock${S.k > 1 ? "s" : ""}`, fc.w - 8, fc.h - 12);
}

// ---------------------------------------------------------------- dom
function judgeChip() {
  const J = S.judge && S.judge.datasets;
  if (!J) return "";
  const nm = {all_4y: "all stocks, 4y", big600_9y: "600 biggest, 9y"};
  const parts = Object.entries(J).map(([k, d]) => {
    const j = (d.rows || []).find(x => x.label === "judge"), b = (d.rows || []).find(x => /trend/.test(x.label));
    if (!j) return "";
    return `<div><b>${esc(nm[k] || k)}</b>: rank correlation ${j.rank_corr >= 0 ? "+" : ""}${esc(j.rank_corr)}; its top 7 earned ` +
      `${esc(j.top7_month)}%/month vs ${b ? esc(b.top7_month) + "% for the plain trend score" : NA}</div>`;
  }).join("");
  return `<div class="ch-judge">${esc(S.judge.what || "walk-forward test")}:${parts}</div>`;
}
function renderDom() {
  const M = S.data, pick = $("chain-pick"), list = $("chain-list");
  if (!pick || !list) return;
  if (!M) { pick.innerHTML = ""; list.innerHTML = ISB.util.empty("No check data yet", "the chain shows up once the bot publishes its audit"); return; }
  const P = picks(M);
  if (!S.sym || !M.bySym[S.sym]) S.sym = P.length ? P[0][1].sym : null;
  let last = "";
  pick.innerHTML = P.map(([g, r]) => {
    const h = g !== last ? `<span class="grp">${g}</span>` : ""; last = g;
    return `${h}<button type="button" data-sym="${esc(r.sym)}" class="${r.sym === S.sym ? "on" : ""}" aria-pressed="${r.sym === S.sym}">${esc(r.sym)}<small>${esc(r.act)}</small></button>`;
  }).join("");
  const r = S.sym && M.bySym[S.sym];
  if (!r) { list.innerHTML = ""; return; }
  const ST = status(M, r), x = r.x || [];
  const head = ST.first < 0 ? passedTxt(ST, M) : `first failure: ${esc(M.checks[ST.first].label)}`;
  const act = (M.A.acts || {})[r.act] || r.act;
  const sz = (r.act === "HOLD" || r.act === "ENTRY") && fin(r.w) ? ` · ${share(r.w)} of the account` : "";
  list.innerHTML = `<div class="ch-head">${esc(r.sym)} <span class="muted">${esc(r.name || "")}</span> → ${esc(r.act)} (${esc(act)})
      <span class="sub">${head}${sz}${r.note ? " · " + esc(r.note) : ""}</span></div>
    <ul class="ch-list">${M.checks.map((c, i) => {
      const s = ST.st[i], val = c.k === "market" && M.A.scan.market ? M.A.scan.market.gap : x[i];
      return `<li data-k="${esc(c.k)}" class="${ST.first === i ? "first" : ""}"><span class="mk ${s}">${s === "ok" ? "✓" : s === "no" ? "✗" : "·"}</span>
        <span class="lb"><i style="background:${grpColor(c.grp, i)}"></i>${esc(c.label)}</span>
        <span class="vl">${s === "na" ? `<span class="muted">n/a ${M.held.has(r.sym) ? "for holdings" : "here"}</span>` : esc(valueOf(c, val, M.s))}</span>
        <span class="rl">${esc(ruleOf(c))}</span>${c.k === "judge" ? judgeChip() : ""}</li>`;
    }).join("")}</ul>`;
  const cv = $("c-chain");
  if (cv) cv.setAttribute("aria-label", `${r.sym}: ${r.act}, ${head}. the list below has every check.`);
}
function select(sym, byUser) {
  if (!S.data || !S.data.bySym[sym]) return;
  S.sym = sym; if (byUser) S.touched = true;
  renderDom(); draw(0);
}

ISB.panel({
  id: "chain",
  mount(el, api) {
    const self = this;
    S.api = api;
    S.fc = api.canvas("#c-chain");
    if (S.fc) S.fc.onResize = () => { layout(); draw(0); };
    // drift only on bigger screens; phones get the still picture (fx opt-in rule)
    const small = matchMedia("(max-width: 860px)");   // same breakpoint as the css, innerWidth lies in some emulators
    const setFrame = () => { if (self && typeof self === "object") self.frame = small.matches ? null : frame; };
    setFrame(); addEventListener("resize", setFrame, {passive: true});
    // the shared loop doesn't wake when a panel scrolls into view, so nudge it
    if (window.IntersectionObserver) new IntersectionObserver(es => { if (es.some(e => e.isIntersecting)) setTimeout(() => ISB.fx.loop.start(), 0); }).observe(el);
    const pick = $("chain-pick");
    if (pick) {
      pick.classList.add("ch-pick");
      pick.addEventListener("click", e => { const b = e.target.closest("button[data-sym]"); if (b) select(b.dataset.sym, true); });
      pick.addEventListener("keydown", e => {
        if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
        const bs = [...pick.querySelectorAll("button")], i = bs.indexOf(document.activeElement);
        if (i < 0) return;
        const n = bs[(i + (e.key === "ArrowRight" ? 1 : bs.length - 1)) % bs.length];
        n.focus(); select(n.dataset.sym, true); e.preventDefault();
      });
      pick.addEventListener("dblclick", e => { const b = e.target.closest("button[data-sym]"); if (b) ISB.openStock(b.dataset.sym); });
    }
    const cv = $("c-chain");
    if (cv) {
      const hit = e => {
        const b = cv.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top;
        return S.nodes.findIndex(n => Math.abs(x - n.x) <= n.w / 2 + 4 && Math.abs(y - n.y) <= n.h / 2 + 4);
      };
      cv.addEventListener("pointermove", e => {
        const i = hit(e);
        if (i !== S.hover) { S.hover = i; if (!api.motion()) draw(0); }
        if (i < 0 || !S.data) return api.tip(null);
        const c = S.nodes[i].c, n = S.C ? S.C.n[c.k] || 0 : 0;
        api.tip(`<b>${esc(c.label)}</b> <span class="muted">${esc(c.grp)}</span><br>${esc(ruleOf(c))}<br>` +
          `<span class="muted">${int(n)} stocks stopped here first this scan</span>`, e.clientX, e.clientY);
      });
      cv.addEventListener("pointerleave", () => { S.hover = -1; api.tip(null); if (!api.motion()) draw(0); });
      cv.addEventListener("click", e => {
        const i = hit(e);
        document.querySelectorAll("#chain-list li.hl").forEach(x => x.classList.remove("hl"));
        if (i >= 0) { const li = document.querySelector(`#chain-list li[data-k="${S.nodes[i].c.k}"]`); if (li) li.classList.add("hl"); }
      });
    }
    ISB.on("focus", sym => { if (sym) select(sym, true); });
    ISB.data.getResearch("judge.json").then(j => { S.judge = j; renderDom(); }).catch(() => {});
  },
  key: D => { const s = raw(D), A = s && s.audit; return A && A.scan ? `${A.scan.id}|${A.scan.t}|${(s.book || {}).trades ? s.book.trades.length : 0}` : "none"; },
  render(el, D, api) {
    S.data = model(D);
    const M = S.data, meta = el.querySelector(".pnl-meta"), sub = el.querySelector(".pnl-sub"), h2 = el.querySelector("h2");
    if (h2 && h2.lastChild) h2.lastChild.textContent = "Check chain:";
    if (sub) sub.textContent = "all must pass";
    if (meta && M) meta.textContent = `${M.checks.length} checks · ${int(M.f.analyzed)} stocks`;
    const dot = el.querySelector(".dot");
    if (dot) dot.className = "dot " + (M ? "live" : "idle");
    layout(); renderDom(); draw(0);
  },
});
// drift + auto-cycle through the holdings until the viewer touches a chip
function frame(now, dt) {
  if (!S.data || !S.fc) return;
  if (!S.touched) {
    S.cycleT += dt;
    if (S.cycleT > 6000) {
      S.cycleT = 0;
      const H = picks(S.data).filter(([g]) => g === "held").map(([, r]) => r.sym);
      if (H.length > 1) { S.sym = H[(H.indexOf(S.sym) + 1) % H.length]; renderDom(); }
    }
  }
  draw(now);
}
})();
