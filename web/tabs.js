/* the other tabs: simulator (real past markets), backtest (the menu i picked from + replay + past rounds), how it works */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$, esc, fin, empty} = ISB.util;
const {money, signed, pct, pnum, int, cls, NA} = ISB.fmt;
const {ymd, dayLabel} = ISB.time;
const raw = D => (D && D.raw) || ISB.store.stocks;
const CH = () => ISB.charts || {};
const words = p => ISB.util.shareWords(ISB.util.targetLev(p || {}));
const num = (v, d = 1, u = "") => fin(v) ? Number(v).toFixed(d) + u : NA;
const segBtns = (name, opts, on) => `<div class="seg seg-sm" role="group" aria-label="${esc(name)}" data-seg="${esc(name)}">` +
  opts.map(([v, l]) => `<button type="button" data-v="${esc(v)}" class="${v === on ? "on" : ""}">${esc(l)}</button>`).join("") + "</div>";

// ================================================================ simulator
const SIM = {index: null, frames: null, i: 0, run: 0, timer: null, chart: null, kind: "bull", months: "3", entry: null};
// the replay files are built together with scanner_backtest.json, so its params say what share they ran at
function cashNote(bp) {
  const w = words(bp), rest = w && w.bills > 0 ? (w.bills === .5 ? "idle half" : w.bills === .25 ? "idle quarter" : "idle part") : "idle cash";
  return bp && bp.tbill_interest ? `the ${rest} earns T-bill interest` : `the ${rest} earns 0% here`;
}
function simAbout(bp, p) {
  const w = words(bp), live = words(p);
  return `replays at the stock share of the last site build${w ? ` (${esc(w.words)})` : ""}; ${cashNote(bp)}.` +
    (live && w && live.words !== w.words ? ` live today: ${esc(live.words)}.` : "") + ` backtest, today's stock list (too rosy), without the AI judge.`;
}
async function loadSim(next = false) {
  stopSim();
  const about = $("sm-about");
  try { SIM.index = SIM.index || await ISB.data.getStatic("scansim_index.json"); }
  catch (e) { about.innerHTML = `<span class="down">simulator data isn't built here yet</span> (it comes with the site build)`; return; }
  const entry = SIM.index[`${SIM.kind}_${SIM.months}`];
  if (!entry || !entry.runs || !entry.runs.length) { about.textContent = "no real period of this type and length in the data"; return; }
  SIM.run = next ? (SIM.run + 1) % entry.runs.length : 0;
  const run = entry.runs[SIM.run];
  let data;
  try { data = await ISB.data.getStatic(run.file); } catch (e) { about.innerHTML = `<span class="down">couldn't load this period</span>`; return; }
  SIM.frames = data.frames; SIM.i = 0; SIM.entry = entry;
  let bp = null;
  try { bp = (await ISB.data.getStatic("scanner_backtest.json")).params; } catch (e) {}
  about.innerHTML = `real period ${SIM.run + 1} of ${entry.runs.length}: <b>${ymd(run.start)} to ${ymd(run.end)}</b> (${esc(entry.about || "")}). ` +
    `the bot only sees data up to each day. ` + simAbout(bp, (ISB.store.stocks || {}).params);
  $("sm-scrub").max = SIM.frames.length - 1;
  const sm = entry.summary;
  $("sm-summary").innerHTML = sm ? `<p class="note" style="margin:0 0 6px">across all ${esc(sm.windows)} real ${esc(SIM.months)}-month ${esc(entry.kind || SIM.kind)} periods in the data (backtest):</p>
    <div class="tb-tiles"><div><div class="lbl">made money</div><div class="v ${sm.profitable >= 50 ? "up" : "down"}">${esc(sm.profitable)}%</div></div>
      <div><div class="lbl">beat the S&amp;P 500</div><div class="v ${sm.beat_spy >= 50 ? "up" : "down"}">${esc(sm.beat_spy)}%</div></div>
      <div><div class="lbl">typical result</div><div class="v ${cls(sm.median)}">${pnum(sm.median)}</div></div>
      <div><div class="lbl">worst 1 in 10</div><div class="v down">${pnum(sm.p10)}</div></div>
      <div><div class="lbl">best 1 in 10</div><div class="v up">${pnum(sm.p90)}</div></div></div>` : empty("no summary for this kind of period");
  drawSim();
}
function drawSim() {
  const F = SIM.frames, i = SIM.i, f = F && F[i];
  if (!f) return;
  const {line, chartOpts, C} = CH(), start = F[0].eq;
  if (window.Chart && line) {
    const upto = k => F.map((x, j) => j <= i ? x[k] : null), labels = F.map(x => dayLabel(x.date));
    const ds = [line("Bot (replay)", upto("eq"), C.bot, {borderWidth: 2.2, stepped: true}),
                line("Same money in the S&P 500", upto("spy"), C.spy, {borderDash: [4, 4]}),
                line("Equal amounts in every stock", upto("ew"), C.mix, {borderWidth: 1.3})];
    if (SIM.chart) { SIM.chart.data.labels = labels; SIM.chart.data.datasets = ds; SIM.chart.update("none"); }
    else SIM.chart = new Chart($("c-sim"), {type: "line", data: {labels, datasets: ds}, options: chartOpts()});
  }
  const n = ((ISB.store.stocks || {}).params || {}).n;
  $("sm-day").textContent = `${dayLabel(f.date)} · ${i + 1}/${F.length}`;
  $("sm-eq").innerHTML = `<span class="${cls(f.eq - start)}">${money(f.eq)}</span>`;
  $("sm-spy").textContent = money(f.spy);
  $("sm-vs").innerHTML = `<span class="${cls(f.eq - f.spy)}">${signed(f.eq - f.spy)}</span>`;
  $("sm-n").textContent = `${f.hold.length}${n ? " / " + n : ""}`;
  $("sm-regime").innerHTML = f.regime ? `<span class="up">up: buying</span>` : `<span class="down">down: waiting</span>`;
  $("sm-hold").innerHTML = f.hold.slice().sort((a, b) => b.gain - a.gain).map(h => `<div><span><b>${esc(h.sym)}</b> <span class="muted">since ${esc(dayLabel(h.since))}</span></span>
      <span>${money(h.value)} <span class="${cls(h.gain)}">${pct(h.gain)}</span></span></div>`).join("") ||
    `<div><span class="muted">${f.regime ? "in cash" : "in cash: the market is falling, so it waits"}</span></div>`;
  $("sm-plan").innerHTML = (f.plan || []).map(o => `<div><span>${ISB.util.sideTag(o.side)} <b>${esc(o.sym)}</b></span><span class="muted">${esc(o.reason || "")}</span></div>`).join("") ||
    `<div><span class="muted">hold everything</span></div>`;
  $("sm-preds").innerHTML = (f.preds || []).slice(0, 10).map((p, k) => `<div><span class="muted">#${k + 1}</span><span><b>${esc(p.sym)}</b> <span class="muted">${esc(p.name || "")}</span></span>
      <span>${f.hold.some(h => h.sym === p.sym) ? `<span class="tag info">HOLD</span>` : k < (n || 0) ? `<span class="tag up">NEXT</span>` : `<span class="tag">WATCH</span>`}</span></div>`).join("") ||
    `<div><span class="muted">no picks that day</span></div>`;
  const trades = F.slice(0, i + 1).flatMap(x => (x.trades || []).map(t => [x.date, t])).reverse();
  $("sm-log").innerHTML = trades.map(([d, t]) => `<div><time>${esc(dayLabel(d))}</time><b class="${t.side === "BUY" || t.side === "ADD" ? "info" : cls(t.pnl || 0)}">${esc(t.side)} ${esc(t.sym)}</b>
      @ ${money(t.price)}${t.ret != null ? ` (${pct(t.ret)})` : ""}: ${esc(t.reason || "")}</div>`).join("") || `<div class="muted">no trades yet. press play.</div>`;
  $("sm-scrub").value = i;
}
function stopSim() { clearInterval(SIM.timer); SIM.timer = null; const b = $("sm-play"); if (b) b.textContent = "▶ play"; }
function playSim() {
  if (SIM.timer) return stopSim();
  if (!SIM.frames) return;
  if (SIM.i >= SIM.frames.length - 1) SIM.i = 0;
  $("sm-play").textContent = "❚❚ pause";
  SIM.timer = setInterval(() => { if (SIM.i >= SIM.frames.length - 1 || document.hidden) return stopSim(); SIM.i++; drawSim(); }, 1000 / Number($("sm-speed").value));
}
ISB.panel({
  id: "sim", tab: "sim", src: "static",
  mount(el) {
    $("p-sim").innerHTML = `<div class="tb-ctrl">
        <span class="lbl">market</span>${segBtns("market", [["bull", "bull"], ["choppy", "choppy"], ["bear", "bear"]], SIM.kind)}
        <span class="lbl">length</span>${segBtns("length", [["1", "1m"], ["3", "3m"], ["6", "6m"]], SIM.months)}
        <button class="tb-btn primary" id="sm-play" type="button">▶ play</button><button class="tb-btn" id="sm-step" type="button">⏭ next day</button>
        <button class="tb-btn" id="sm-next" type="button">⟳ another real period</button>
        <label class="lbl">speed <input class="tb-range" id="sm-speed" type="range" min="1" max="20" value="6"></label></div>
      <p class="note" id="sm-about">loading…</p>
      <div class="tb-kpis"><div><div class="lbl">day</div><div class="v" id="sm-day">–</div></div><div><div class="lbl">bot (replay)</div><div class="v" id="sm-eq">–</div></div>
        <div><div class="lbl">same in the S&amp;P</div><div class="v" id="sm-spy">–</div></div><div><div class="lbl">bot vs S&amp;P</div><div class="v" id="sm-vs">–</div></div>
        <div><div class="lbl">holdings</div><div class="v" id="sm-n">–</div></div><div><div class="lbl">market trend</div><div class="v" id="sm-regime">–</div></div></div>
      <div class="tb-chart"><canvas id="c-sim" role="img" aria-label="replayed account vs the S&amp;P 500 and an equal-weight mix"></canvas></div>
      <input class="tb-scrub" id="sm-scrub" type="range" min="0" max="0" value="0" aria-label="scrub through the period">
      <div class="tb-two"><div><div class="tb-h">what it owns that day</div><div class="tb-list" id="sm-hold"></div>
          <div class="tb-h">plan for the next open</div><div class="tb-list" id="sm-plan"></div></div>
        <div><div class="tb-h">its ranking that day (top 10)</div><div class="tb-list" id="sm-preds"></div></div></div>
      <div class="tb-two"><div><div class="tb-h">trades so far</div><div class="tb-log" id="sm-log"></div></div>
        <div><div class="tb-h">is this period typical?</div><div id="sm-summary"></div></div></div>
      <p class="note">real past markets from the data (the 600 biggest US companies), picked by how the S&amp;P 500 behaved. the bot only sees prices up
        to each day, decides after each close and trades at the next open. this is a replay, not the live account.</p>`;
    el.querySelectorAll("[data-seg]").forEach(g => g.addEventListener("click", e => {
      const b = e.target.closest("button[data-v]");
      if (!b) return;
      g.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
      if (g.dataset.seg === "market") SIM.kind = b.dataset.v; else SIM.months = b.dataset.v;
      loadSim();
    }));
    $("sm-play").onclick = playSim;
    $("sm-step").onclick = () => { stopSim(); if (SIM.frames && SIM.i < SIM.frames.length - 1) { SIM.i++; drawSim(); } };
    $("sm-next").onclick = () => loadSim(true);
    $("sm-speed").oninput = () => { if (SIM.timer) { stopSim(); playSim(); } };
    $("sm-scrub").oninput = () => { if (!SIM.frames) return; stopSim(); SIM.i = Number($("sm-scrub").value); drawSim(); };
  },
  key: () => "1",
  render() { if (!SIM.frames) loadSim(); },
  hide: stopSim,
});

// ================================================================ backtest tab: the menu i picked from
const DS = {all_4y: "all stocks, 4 years", big600_9y: "600 biggest, 9 years"};
function liveRecord(s) {
  const a = s && s.audit && s.audit.stats && s.audit.stats.all;
  if (!a) return `<p class="note">the live record shows up once the bot publishes its audit</p>`;
  const base = fin(s.start_cash) ? s.start_cash : (a.balance_path && a.balance_path[0] ? a.balance_path[0][1] : null);
  const mix = a.mix || {}, row = (l, v, sub) => `<div><div class="lbl">${l}</div><div class="v ${fin(base) ? cls(v - base) : ""}">${money(v)}</div><div class="note" style="margin:2px 0 0">${sub}</div></div>`;
  return `<div class="tb-h">live record since ${esc(ymd(a.since))} (paper, the only out-of-sample evidence)</div>
    <div class="tb-rec">${row("the bot", a.equity, `${a.closed} closed: ${a.wins}W / ${a.losses}L · avg win ${pnum(a.avg_win)} · avg loss ${pnum(a.avg_loss)}`)}
      ${row("same money in the S&amp;P 500", a.bench_same, `bot vs S&amp;P ${signed(a.equity - a.bench_same)}`)}
      ${row("vs " + esc(mix.label || "mix"), a.bench_mix, `bot vs mix ${signed(a.equity - a.bench_mix)} · ${esc(mix.how || "")}`)}</div>`;
}
function menuTable(rows) {
  return `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>setting</th><th>stocks</th><th>per year</th><th>1st half</th><th>2nd half</th>
    <th>avg worst drop</th><th>worst timing</th><th>worst month</th><th>sharpe</th></tr></thead><tbody>` +
    rows.map(r => { const w = ISB.util.shareWords(r.share);
      return `<tr class="${r.live ? "live" : ""}"><td>${esc(r.shown || r.label)} ${r.live ? `<span class="tag info">LIVE · my pick</span>` : ""}</td>
      <td>${esc(w ? w.words : NA)}</td><td class="up">${num(r.cagr, 1, "%")}</td><td>${num(r.h1, 1, "%")}</td><td>${num(r.h2, 1, "%")}</td>
      <td class="down">${num(r.dd, 1, "%")}</td><td class="down">${num(r.wdd, 1, "%")}</td><td class="down">${num(r.wmon, 1, "%")}</td><td>${num(r.shp, 2)}</td></tr>`; }).join("") +
    "</tbody></table></div>";
}
ISB.panel({
  id: "menu", tab: "bt",
  key: D => { const s = raw(D); return s ? `${s.audit && s.audit.stats && s.audit.stats.all ? s.audit.stats.all.equity : ""}` : ""; },
  async render(el, D) {
    const s = raw(D), body = $("p-menu");
    let M = null, FR = null;
    try { M = await ISB.data.getResearch("menu.json"); } catch (e) {}
    try { FR = await ISB.data.getResearch("frontier.json"); } catch (e) {}
    const sub = el.querySelector(".pnl-sub");
    if (sub && M) sub.textContent = M.label;
    body.innerHTML = liveRecord(s) + (!M ? empty("menu not built", "docs/research/menu.json comes with the site build") :
      `<p class="note">${esc(M.live_desc || "")}. ${esc(M.now_note || "")}. ${esc(M.basis || "")}.</p>` +
      Object.entries(M.rows || {}).map(([k, rows]) => `<div class="tb-h">${esc(DS[k] || k)}</div>${menuTable(rows)}`).join("") +
      `<div class="tb-cave"><b>exploratory:</b> these rows are from a run whose code wasn't committed first, so they're a menu, not proof.
        more stocks = more return and deeper drops; it's a dial, not a free lunch.
        many rounds tuned on the same data can overfit.</div>`) +
      (FR && FR.note ? `<p class="note">frontier and risk dial: ${esc(FR.note)}.</p>` : "");
  },
});

// ================================================================ backtest tab: replay + past rounds
let BT = null, btChart = null, btPick = "all_5y";
function drawBt() {
  const T = BT && BT.tests && BT.tests[btPick], out = $("bt-replay");
  if (!out) return;
  if (!T) { out.innerHTML = empty("no replay for this test"); return; }
  const rows = [["scanner", "the bot (no AI judge)"], ["spy", "S&P 500"], ["equal_weight", "equal amounts in every stock"]];
  const cols = [["total", "total"], ["cagr", "per year"], ["maxdd", "worst drop"], ["worst_year", "worst year"], ["sharpe", "sharpe"], ["final", "$10k became"]];
  const w = words(BT.params);
  out.innerHTML = `<p class="note" style="margin-top:0">${int(T.stocks)} stocks, ${ymd(T.start)} to ${ymd(T.end)} · ${int(T.trades)} trades, ${esc(T.win_rate)}% winners ·
      replays at the stock share it was built with${w ? ` (${esc(w.words)})` : ""}; ${cashNote(BT.params)}; without the AI judge.
      before Dec 2026 this tab replayed at 1.0x</p>
    <div class="tbl-wrap"><table class="tbl"><thead><tr><th></th>${cols.map(c => `<th>${c[1]}</th>`).join("")}</tr></thead><tbody>` +
    rows.map(([k, l]) => `<tr class="${k === "scanner" ? "live" : ""}"><td>${esc(l)}</td>${cols.map(([c]) => { const v = T.stats[k] && T.stats[k][c];
      return `<td>${v == null ? NA : c === "final" ? money(v) : c === "sharpe" ? esc(v) : esc(v) + "%"}</td>`; }).join("")}</tr>`).join("") +
    `</tbody></table></div><div class="tb-chart"><canvas id="c-bt" role="img" aria-label="replay growth, log scale"></canvas></div>
    <p class="note">log scale: equal heights are equal % moves.</p>`;
  const {line, chartOpts, C} = CH();
  if (btChart) { btChart.destroy(); btChart = null; }
  if (window.Chart && line && T.curves) {
    const lb = T.curves.scanner.map(x => x[0]);
    btChart = new Chart($("c-bt"), {type: "line", data: {labels: lb, datasets: [
      line("the bot (no AI judge)", T.curves.scanner.map(x => x[1]), C.bot, {borderWidth: 2.2}),
      line("S&P 500", T.curves.spy.map(x => x[1]), C.spy, {borderDash: [4, 4]}),
      line("equal amounts in every stock", T.curves.equal_weight.map(x => x[1]), C.mix, {borderWidth: 1.3})]}, options: chartOpts(true)});
  }
}
function pastRounds(P) {
  if (!P || !P.rounds || !P.rounds.length) return empty("no past rounds file");
  return P.rounds.map(r => {
    const ds = Object.entries(r.rows || {});
    const base = ds.map(([k, rows]) => { const n = rows.find(x => x.label === "now"); return n ? `${esc(DS[k] || k)}: ${num(n.cagr, 1, "%")}/yr, ${num(n.dd, 1, "%")} drop` : ""; }).filter(Boolean).join(" · ");
    return `<details class="tb-round"><summary><b>round ${esc(r.round)}</b><span class="muted">${int(r.backtests)} backtests · ${ds.reduce((a, [, x]) => a + x.length, 0)} rows</span>
      <span class="muted">baseline then: ${base || NA}</span><span class="warn">${esc(r.caveat || "")}</span></summary>` +
      ds.map(([k, rows]) => `<div class="tb-h">${esc(DS[k] || k)}</div><div class="tbl-wrap"><table class="tbl"><thead><tr><th>setting</th><th>per year</th>
        <th>avg worst drop</th><th>worst timing</th><th>worst month</th><th>sharpe</th><th>beat the baseline</th></tr></thead><tbody>` +
        rows.map(x => `<tr><td>${esc(x.label)}</td><td>${num(x.cagr, 1, "%")}</td><td>${num(x.dd, 1, "%")}</td><td>${num(x.wdd, 1, "%")}</td>
          <td>${num(x.wmon, 1, "%")}</td><td>${num(x.shp, 2)}</td><td>${num(x.beat, 0, "%")}</td></tr>`).join("") + "</tbody></table></div>").join("") + "</details>";
  }).join("");
}
ISB.panel({
  id: "bt", tab: "bt", src: "static",
  mount() {
    $("p-bt").innerHTML = `<div class="tb-h">replay of the bot's rules, without the AI judge</div>
      ${segBtns("test", [["all_5y", "all stocks · 4y"], ["big600_10y", "600 biggest · 9y"]], btPick)}
      <div id="bt-replay"><p class="note">loading…</p></div>
      <div class="tb-h">past rounds (r9 to r14)</div><p class="note" style="margin-top:0">each round used its own baseline and data, so rows don't compare across rounds.</p>
      <div id="bt-past"><p class="note">loading…</p></div>
      <div class="tb-cave" id="bt-cave"><b>caveat:</b> backtest, today's stock list (too rosy: it leaves out companies that went bust or shrank), mean of
        rebalance timings. many rounds tuned on the same data can overfit. T-bill interest is counted from round 15 on. the live record
        on the menu above is the only out-of-sample evidence.</div>`;
    $("p-bt").querySelector("[data-seg]").addEventListener("click", e => {
      const b = e.target.closest("button[data-v]");
      if (!b) return;
      btPick = b.dataset.v;
      b.parentNode.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
      drawBt();
    });
  },
  key: () => "1",
  async render() {
    if (!BT) {
      try { BT = await ISB.data.getStatic("scanner_backtest.json"); drawBt(); }
      catch (e) { $("bt-replay").innerHTML = empty("replay data isn't built here yet", "docs/static/scanner_backtest.json comes with the site build"); }
    }
    try { $("bt-past").innerHTML = pastRounds(await ISB.data.getResearch("past_rounds.json")); }
    catch (e) { $("bt-past").innerHTML = empty("no past rounds file"); }
  },
});

// ================================================================ how it works
const HW = {open: null, filt: "all", q: "", rules: null, crypto: null, dip: null, judge: null};
function pipeline(s) {
  const A = s.audit || {}, sc = A.scan || {}, f = sc.funnel || {}, all = (A.stats || {}).all || {}, p = s.params || {}, sz = sc.sizing || {};
  const sum = o => Object.values(o || {}).reduce((a, b) => a + (b || 0), 0);
  const slip = all.slip || {}, ex = A.exits || {}, w = words(p), tp = fin(p.trail_pct) ? Math.round(p.trail_pct * 100) + "%" : NA;
  return [
    ["SCANNER", `${int(f.analyzed)} stocks`, `every US stock that trades enough, after each close; the open positions get rechecked every 30 s while the market is open.`],
    ["CHECKS", `${int(f.ranked)} passed`, `${(A.checks || []).length} checks in a chain: every one must pass, the first failure knocks a stock out. ${int(sum(f.out))} filtered out this scan.`],
    ["SAFETY", `${int(sum(f.vetoed))} vetoed`, `AI judge veto (a weak return model, numbers below), news + SEC red flags, the rebuy ban, and no new buys while the S&P 500 is under its ${esc(p.regime_ma || "")}-day average (${int(sum(f.blocked))} blocked).`],
    ["SIZING", esc(sz.split || (w ? w.words : NA)), `top ${esc(p.n || "")} by score, weighted by score, at most ${fin(sz.cap) ? Math.round(sz.cap * 100) + "%" : NA} of the stock part each; the rest sits in T-bills (BIL). no borrowing.`],
    ["EXECUTION", `${int(Object.values(all.fills || {}).reduce((a, b) => a + b, 0))} fills`, `market orders at the next open on the Alpaca paper account. fill vs the close the decision used: mean ${pct(slip.mean, 2)}, worst ${pct(slip.worst, 2)} over ${int(slip.n)} fills${slip.bf ? " (older ones backfilled)" : ""}. gap guard: not tested yet (R16).`],
    ["EXITS", `${int(all.closed)} closed`, `${Object.entries(ex).filter(([k]) => k !== "other").map(([, v]) => esc(v)).join(" · ")}. safety net ${tp} under the best close since buying. volume-fade exit: considered, not used (Lee &amp; Swaminathan 2000 found low-volume winners keep running longer, so it would cut the wrong stocks).`],
    ["LOGS & AUDIT", `${int(s.log_n)} log lines`, `every decision is logged, and the account file is committed to git as it runs, so the history is checkable on GitHub. this page shows the audit the bot writes.`],
  ];
}
function rulesHtml() {
  const R = HW.rules;
  if (!R) return `<p class="note">loading the rules…</p>`;
  const st = x => x.status || (x.kept ? "live" : "dropped");
  const all = R.rules || [], stats = [...new Set(all.map(st))];
  const q = HW.q.toLowerCase();
  const list = all.filter(x => (HW.filt === "all" || st(x) === HW.filt) && (!q || JSON.stringify(x).toLowerCase().includes(q)));
  const tag = {live: "up", replaced: "warn", dropped: "down", untested: "", considered: "ai"};
  return `<div class="hw-filt">${segBtns("rules", [["all", `all ${all.length}`]].concat(stats.map(x => [x, `${x} ${all.filter(r => st(r) === x).length}`])), HW.filt)}
      <input id="hw-q" type="search" placeholder="filter rules" value="${esc(HW.q)}" aria-label="filter rules"></div>
    <div class="hw-rules" id="rules">${list.map(x => `<div class="hw-rule"><span class="tag ${tag[st(x)] || ""}">[${esc(st(x).toUpperCase())}]</span>
      <p>${esc(x.rule)}</p><p class="ev">${esc(x.source || "")}</p><p class="ev">${esc(x.evidence || "")}</p></div>`).join("") || empty("no rules match")}</div>`;
}
function judgeHtml() {
  const J = HW.judge && HW.judge.datasets;
  if (!J) return "";
  return `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>walk-forward test</th><th>ranking</th><th>top 7, per month</th><th>rank correlation</th><th>days</th></tr></thead><tbody>` +
    Object.entries(J).flatMap(([k, d]) => (d.rows || []).map(r => `<tr class="${r.label === "judge" ? "live" : ""}"><td>${esc(DS[k] || k)}</td><td>${esc(r.label)}</td>
      <td>${num(r.top7_month, 2, "%")}</td><td>${num(r.rank_corr, 3)}</td><td>${int(r.days)}</td></tr>`)).join("") + "</tbody></table></div>";
}
function howHtml(s) {
  const A = s.audit || {}, p = s.params || {}, w = words(p), mix = ((A.stats || {}).all || {}).mix || {};
  const all = (A.stats || {}).all || {}, cg = HW.crypto && HW.crypto.gate, dip = HW.dip;
  const P = pipeline(s);
  return `<div class="hw-pipe">${P.map(([t, n, d], i) => `<button type="button" class="hw-box" data-i="${i}" aria-expanded="${HW.open === i}">
      <div class="t">${esc(t)}</div><div class="n">${n}</div></button>`).join("")}</div>
    <div id="how-more">${HW.open != null ? `<div class="hw-more"><b>${esc(P[HW.open][0])}</b>: ${P[HW.open][2]}</div>` : `<p class="note">tap a box for the real rule.</p>`}</div>

    <div class="tb-h">the checks (all must pass)</div>
    <ul class="hw-ck" id="how-checks">${(A.checks || []).map(c => `<li><b>${esc(c.label)}</b> <span>[${esc(c.grp)}]</span> ${esc(c.rule)}</li>`).join("") || "<li>waiting for the audit</li>"}</ul>
    <p class="note">it's a chain: a stock needs every single check, and the page shows the first one it failed.</p>

    <div class="tb-h">the AI judge: a weak return model</div>
    <p class="prose">it ranks stocks by how much they might return next month. in a walk-forward test (it only ever saw the past) its ranking
      barely lines up with what happened, so it's used only to block its worst ${fin(p.judge_veto) ? Math.round(p.judge_veto * 100) + "%" : NA}, never to pick. both datasets shown, the bad one and the good one:</p>
    ${judgeHtml() || `<p class="note">judge numbers not built</p>`}

    <div class="tb-h">money and risk</div>
    <p class="prose">paper money only, on an Alpaca <b>paper</b> account. ${w ? esc(w.words) : NA}, no borrowing. the benchmark is the same money in the
      S&amp;P 500 and a ${esc(mix.label || (w ? w.mix : "mix"))} (${esc(mix.how || "")}).</p>

    <div class="tb-h">what isn't running</div>
    <ul class="hw-ck"><li><b>crypto: research only, WATCH-ONLY</b> <span>${cg ? (cg.passed ? "the round passed its gate" : "the crypto round failed its gate: " + esc(String(cg.why || "").split(". ")[0]) + " (exploratory, in-sample).") : "no result file"} no crypto bot is running.</span></li>
      <li><b>buy-the-dip add-on: rejected</b> <span>${dip ? (/^REJECT/.test(dip.final || "") ? "tested Dec 6 (exploratory); every finalist failed its first gate on both datasets, so the idle part stays in T-bills." : esc(dip.final || "")) : "tested Dec 6 (exploratory), rejected."}</span></li></ul>

    <div class="tb-h">how to judge any trading bot</div>
    <ul class="hw-ck" id="how-judge">
      <li><b>count the skips</b> <span>· ${int(all.stock_days)} stock-days checked, ${int(all.entry)} buys. the funnel river shows where every stock stopped.</span></li>
      <li><b>look at the losers</b> <span>· ${int(all.losses)} of ${int(all.closed)} closed trades lost (avg win ${pnum(all.avg_win)}, avg loss ${pnum(all.avg_loss)}).</span></li>
      <li><b>check the sizing</b> <span>· positions show each one's share of the account.</span></li>
      <li><b>check the exits</b> <span>· exit lines show the sell line and safety net for every holding.</span></li>
      <li><b>check the balance path</b> <span>· the account chart, vs the S&amp;P and the mix, dark days listed (${esc((all.dark || []).length)}).</span></li>
      <li><b>ask what it was tested on</b> <span>· backtests use today's stock list (too rosy). the round 15 ideas "holdings may jump" and "2 closes under" came from in-sample event studies (neither shipped).</span></li>
      <li><b>a balance screenshot proves nothing</b> <span>· without the log and every fill, you can't check it.</span></li></ul>

    <div class="tb-h">about a viral trading-bot post</div>
    <p class="prose">its funnel adds up (82 = 17 + 8 + 57), but 41 wins + 19 losses = 60 outcomes from 57 executed trades doesn't, and
      73.7x in 7 hours with no ledger proves nothing. a real bot shows every skip, every loser and every fill.</p>

    <div class="tb-h">rules: what's live, replaced, dropped, considered</div>
    <p class="note" id="reality">${HW.rules && HW.rules.reality ? "<b>reality check:</b> " + esc(HW.rules.reality) : ""}</p>
    <div id="how-rules">${rulesHtml()}</div>
    <p class="note">many rounds of tests on two overlapping sets of past prices can overfit. the live paper record is the only out-of-sample evidence.</p>`;
}
ISB.panel({
  id: "how", tab: "how",
  mount(el) {
    const load = (k, name) => ISB.data.getResearch(name).then(x => { HW[k] = x; ISB.rerender("how"); }).catch(() => {});
    load("crypto", "crypto_backtest.json"); load("dip", "sleeve_decision.json"); load("judge", "judge.json");
    ISB.data.getRules().then(r => { HW.rules = r; ISB.rerender("how"); }).catch(() => { HW.rules = {rules: [], reality: ""}; });
    el.addEventListener("click", e => {
      const b = e.target.closest(".hw-box");
      if (b) { const i = Number(b.dataset.i); HW.open = HW.open === i ? null : i; ISB.rerender("how"); return; }
      const r = e.target.closest("[data-seg='rules'] button[data-v]");
      if (r) { HW.filt = r.dataset.v; $("how-rules").innerHTML = rulesHtml(); }
    });
    el.addEventListener("input", e => { if (e.target.id === "hw-q") { HW.q = e.target.value; const c = e.target.selectionStart;
      $("how-rules").innerHTML = rulesHtml(); const q = $("hw-q"); q.focus(); q.setSelectionRange(c, c); } });
  },
  key: D => { const s = raw(D); return s && s.audit && s.audit.scan ? s.audit.scan.id + "|" + s.log_n : ""; },
  render(el, D) { const s = raw(D); if (s) $("p-how").innerHTML = howHtml(s); },
});
})();
