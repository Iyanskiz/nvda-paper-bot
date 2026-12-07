/* search sheet: any stock, its page (range seg + scrub), the bot's verdict, the crowd, and the position card.
   ISB.search.open(sym) opens straight onto a stock page. the sheet keeps a real history stack (search -> stock). */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$, esc, fin, nameOf, newsBlock, roomCls, roomBar} = ISB.util;
const {money, signed, pct, int, compact, share, cls, NA, MINUS} = ISB.fmt;
const {ptShort, ptWhen, dayLabel, ymd, ago, nowSec} = ISB.time;
const getJSON = ISB.data.getJSON, STOCK_API = ISB.data.STOCK_API;
const CH = () => ISB.charts;
const REDUCED = () => !(ISB.fx && ISB.fx.motion());
const SX = {chart: null, timer: 0, seq: 0, range: "6mo", sym: null};
const NAV = {skip: false, edgeT: 0, kbd: false, ms: 480, ease: "cubic-bezier(.32,.72,0,1)"};
const live = () => ISB.store.stocks;
const uni = () => ISB.store.uni || {rows: [], map: {}};
const universe = () => ISB.data.loadUniverse();

function botBadge(sym) {
  const s = live(), own = s && s.book && s.book.pos && s.book.pos[sym], u = uni().map[sym];
  if (own) return `<span class="bv own">Owned</span>`;
  if (u && u.rank) return `<span class="bv ${u.rank <= ((s && s.params && s.params.n) || 7) ? "buy" : "ok"}">#${esc(u.rank)}</span>`;
  if (u) return `<span class="bv no">Skipped</span>`;
  return `<span class="bv">Not scanned</span>`;
}
const sxRow = (sym, name, extra = "") => `<button class="sx-row" type="button" data-sym="${esc(sym)}"><div class="who">
  <div class="t1"><span class="sym">${esc(sym)}</span></div><div class="name">${esc(name || "")}${extra ? " · " + esc(extra) : ""}</div></div>${botBadge(sym)}</button>`;
function sxHome() {
  const s = live(), pos = Object.keys((s && s.book && s.book.pos) || {});
  const top = uni().rows.filter(x => x.rank).sort((a, b) => a.rank - b.rank).slice(0, 10);
  $("sx-body").innerHTML = (pos.length ? `<div class="sx-sec">Iyan's holdings</div><div class="sx-list">${pos.map(x => sxRow(x, nameOf(s, x))).join("")}</div>` : "") +
    (top.length ? `<div class="sx-sec">Bot's top picks right now</div><div class="sx-list">${top.map(x => sxRow(x.sym, x.name, x.sector)).join("")}</div>` : "") +
    `<p class="sx-hint">Search any stock in the world by ticker or company name.<br>Badges show what the bot thinks: Owned, its rank (#), Skipped, or Not scanned.</p>`;
}
async function sxSearch(q) {
  const my = ++SX.seq;
  q = q.trim();
  if (!q) return sxHome();
  const Q = q.toUpperCase(), ql = q.toLowerCase();
  const local = uni().rows.filter(x => x.sym.startsWith(Q) || (x.name || "").toLowerCase().includes(ql))
    .sort((a, b) => (b.sym === Q) - (a.sym === Q) || (b.sym.startsWith(Q)) - (a.sym.startsWith(Q)) || (a.rank || 1e9) - (b.rank || 1e9)).slice(0, 8);
  const draw = (remote = [], loading = false) => {
    if (my !== SX.seq) return;
    const seen = new Set(local.map(x => x.sym));
    const more = remote.filter(x => !seen.has(x.sym)).slice(0, 8);
    $("sx-body").innerHTML = (local.length ? `<div class="sx-sec">On the bot's list</div><div class="sx-list">${local.map(x => sxRow(x.sym, x.name, x.sector)).join("")}</div>` : "") +
      (more.length ? `<div class="sx-sec">Worldwide</div><div class="sx-list">${more.map(x => sxRow(x.sym, x.name, x.exchange)).join("")}</div>` : "") +
      (loading ? `<p class="sx-hint">Searching worldwide...</p>` : !local.length && !more.length ? `<p class="sx-hint">No stocks match "${esc(q)}".</p>` : "");
  };
  draw([], true);
  try { const r = await getJSON(`${STOCK_API}?q=${encodeURIComponent(q)}`); draw(r.quotes || []); } catch (e) { draw([]); }
}
// what traders, the calendar and wall street say (context only; the bot's trades follow its tested rules)
function crowdFor(sym, liveCrowd) {
  const s = live(), bot = (s && s.news && s.news[sym] && s.news[sym].crowd) || {}, u = uni().map[sym];
  const out = Object.assign({}, bot, liveCrowd || {});
  if (!out.earnings && bot.earnings) out.earnings = bot.earnings;
  if (!out.analysts && bot.analysts) out.analysts = bot.analysts;
  if (!out.buzz && bot.buzz) out.buzz = Object.assign({mood: bot.mood}, bot.buzz);
  if (!out.earnings && u && u.earn) { const [date, when] = String(u.earn).split("|"); out.earnings = {date, when}; }
  if (!out.earnings && s && s.earnings_next && s.earnings_next[sym]) out.earnings = s.earnings_next[sym];
  return out;
}
function crowdCard(c, price) {
  if (!c || !(c.buzz || c.earnings || c.analysts)) return "";
  const rows = [];
  if (c.buzz) {
    const b = c.buzz, mood = b.mood ? `<b class="${b.mood === "bullish" ? "up" : b.mood === "bearish" ? "down" : ""}">${esc(b.mood)}</b>` : "quiet";
    rows.push(`<div><dt>Traders on StockTwits</dt><dd>${mood} · ${int(b.bull)} bullish / ${int(b.bear)} bearish of the last ${int(b.n)} posts${fin(b.watchers) ? ` · ${int(b.watchers)} watching` : ""}</dd></div>`);
  }
  if (c.earnings) {
    const days = Math.round((new Date(c.earnings.date + "T12:00") - new Date()) / 86400000);
    rows.push(`<div><dt>Next earnings report</dt><dd>${dayLabel(c.earnings.date)}${c.earnings.when ? ", " + esc(c.earnings.when) : ""}${days >= 0 ? ` <span class="muted">(in ${days} day${days === 1 ? "" : "s"})</span>` : ""}</dd></div>`);
  }
  if (c.analysts) {
    const a = c.analysts, up = fin(price) && price > 0 ? a.target / price - 1 : null;
    rows.push(`<div><dt>Wall Street target</dt><dd>${money(a.target)}${up != null ? ` <span class="${cls(up)}">(${pct(up)} from here)</span>` : ""} · ${int(a.buy)} buy, ${int(a.hold)} hold, ${int(a.sell)} sell</dd></div>`);
  }
  return `<div class="sx-sec">The crowd</div><dl class="crowd">${rows.join("")}</dl>`;
}
// the check chain for one stock, when derive.js provides it
function chainLine(sym) {
  const D = ISB.store.D.stocks;
  if (!D || typeof D.chain !== "function") return "";
  let c = null;
  try { c = D.chain(sym); } catch (e) { return ""; }
  if (!c) return "";
  const first = c.first && (c.first.label || c.first);
  return `<p class="sx-chain">${first ? `first failure: <b class="down">${esc(first)}</b>` : c.passed ? `<b class="up">${fin(c.applied) && c.applied < c.total ? `no check failed (${int(c.applied)} of ${int(c.total)} apply)` : `passed all ${int(c.total)} checks`}</b>` : ""}</p>`;
}
function botVerdict(sym) {
  const s = live(), own = s && s.book && s.book.pos && s.book.pos[sym], U = uni(), u = U.map[sym], n = (s && s.params && s.params.n) || 7;
  let headTxt, body;
  if (own) {
    const v = own.shares * own.last, g = own.last / own.entry - 1;
    headTxt = `<span class="bv own">Owned</span> Iyan's bot owns this`;
    body = `${Number(own.shares).toFixed(2)} shares worth ${money(v)} (${pct(g)} since ${dayLabel(own.date)}). ` +
      (fin(own.stop) ? `Safety net at ${money(own.stop)}. ` : "") + `Bought because: ${esc(own.reason)}`;
  } else if (u && u.rank) {
    headTxt = `<span class="bv ${u.rank <= n ? "buy" : "ok"}">#${esc(u.rank)}</span> ` + (u.rank <= n ? "A top pick" : "Passes every filter");
    body = u.rank <= n ? `One of the ${n} strongest steady uptrends in the market right now. If it's still in the top ${n} at the next rebalance, the bot buys it.`
      : `Ranked #${u.rank} of ${int(U.passed)} stocks that pass every filter. The bot buys only the top ${n}.`;
  } else if (u) {
    headTxt = `<span class="bv no">Skipped</span> The bot won't buy this now`;
    body = `Reason: ${esc(u.why_not || "outside the ranking")}.`;
  } else {
    headTxt = `<span class="bv">Not scanned</span> Outside the bot's list`;
    body = "The bot only trades US-listed companies worth $2B+, priced $5+, with $50M+ traded a day.";
  }
  const facts = u ? `<p class="sx-facts">90-day move <b class="${cls(u.gain90)}">${pct(u.gain90)}</b> · smoothness ${fin(u.smooth) ? u.smooth.toFixed(2) : NA} of 1 · ` +
    `${fin(u.of_high) ? Math.round(u.of_high * 100) + "% of its 52-week high" : ""} · 100-day average ${money(u.ma100)}` +
    (U.date ? ` <span class="muted">(scan of ${dayLabel(U.date)})</span>` : "") + `</p>` : "";
  const j = s && s.judge && s.judge[sym];
  const jl = j ? `<p class="sx-facts"><b>AI judge: ${Math.round(j.score * 100)}/100</b> <span class="muted">(a weak return model, vs every other stock that passed today)</span>` +
    (j.pros.length ? ` · likes its ${j.pros.map(esc).join(" and ")}` : "") + (j.cons.length ? ` · worried about its ${j.cons.map(esc).join(" and ")}` : "") + `</p>` : "";
  return `<div class="sx-bot"><h3>${headTxt}</h3><p>${body}</p>${chainLine(sym)}${facts}${jl}</div>`;
}
async function sxOpenStock(sym, range = SX.range) {
  SX.sym = sym; SX.range = range;
  const my = ++SX.seq, u = uni().map[sym], s = live();
  if (!$("sx-detail") || $("sx-detail").dataset.sym !== sym) {
    const push = !$("sx-detail");
    if (push) { SX.list = $("sx-body").innerHTML; SX.listTop = $("sx-body").scrollTop; SX.listQ = $("sx-q").value; navPush(); }
    $("sx-body").innerHTML = `<div class="sx-d" id="sx-detail" data-sym="${esc(sym)}"><button class="sx-back" type="button" id="sx-back">‹ Search</button>
      <div class="sx-title"><h2 tabindex="-1">${esc(sym)}</h2><span id="sx-name">${esc(u ? u.name : "")}</span></div><div id="sx-pos"></div>
      ${s && s.book && s.book.pos && s.book.pos[sym] ? `<div class="sx-sec">The stock</div>` : ""}
      <div class="sx-price" id="sx-price">&nbsp;</div><div class="sx-chg" id="sx-chg">&nbsp;</div>
      <div class="seg" id="sx-range" role="group" aria-label="Chart range">${["1d", "5d", "1mo", "6mo", "1y", "5y"].map(r =>
        `<button type="button" data-r="${r}">${r.replace("mo", "M").replace("d", "D").replace("y", "Y")}</button>`).join("")}</div>
      <div class="sx-chart"><canvas id="sx-c"></canvas></div><div id="sx-stats"></div>${botVerdict(sym)}<div id="sx-crowd"></div><div id="sx-news"></div></div>`;
    $("sx-body").scrollTop = 0;
    if (push) sxPushAnim();
    $("sx-detail").querySelector("h2").focus({preventScroll: true});
    positionCard(sym).then(h => { const el = $("sx-pos"); if (el) el.innerHTML = h; });
    $("sx-back").onclick = () => sxPop();
    $("sx-range").onclick = e => { const b = e.target.closest("button"); if (b) sxOpenStock(sym, b.dataset.r); };
  }
  document.querySelectorAll("#sx-range button").forEach(b => b.classList.toggle("on", b.dataset.r === range));
  CH().segGlide($("sx-range"));
  let d;
  try { d = await getJSON(`${STOCK_API}?s=${encodeURIComponent(sym)}&range=${range}`); }
  catch (e) { if (my === SX.seq) $("sx-chg").innerHTML = `<span class="muted">Couldn't load prices right now. Try again in a moment.</span>`; return; }
  if (my !== SX.seq) return;
  const pts = d.points || [], first = range === "1d" ? d.prev : pts.length ? pts[0][1] : d.prev, chg = fin(first) ? d.price - first : null;
  const fmt = v => Number(v).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const cur = d.currency && d.currency !== "USD" ? d.currency + " " : "";
  $("sx-name").textContent = `${d.name || ""}${d.exchange ? " · " + d.exchange : ""}`;
  $("sx-price").textContent = cur + fmt(d.price);
  const lbl = {"1d": "today", "5d": "past 5 days", "1mo": "past month", "6mo": "past 6 months", "1y": "past year", "5y": "past 5 years"}[range];
  $("sx-chg").innerHTML = fin(chg) ? `<span class="${cls(chg)}">${chg >= 0 ? "+" : MINUS}${fmt(Math.abs(chg))} (${pct(chg / first, 2)})</span> <span class="muted">${lbl}</span>` : "";
  const f = v => fin(v) ? fmt(v) : NA;
  $("sx-crowd").innerHTML = crowdCard(crowdFor(sym, d.crowd), d.price);
  $("sx-stats").innerHTML = `<dl class="sx-stats"><div><dt>Day range</dt><dd>${f(d.dayLow)} – ${f(d.dayHigh)}</dd></div>
    <div><dt>52-week range</dt><dd>${f(d.low52)} – ${f(d.high52)}</dd></div><div><dt>Volume</dt><dd>${compact(d.volume)}</dd></div></dl>`;
  $("sx-news").innerHTML = (d.news || []).length ? `<div class="sx-sec">News</div><div class="sx-list sx-news">${d.news.map(n =>
    `<a href="${esc(ISB.util.safeUrl(n.link))}" target="_blank" rel="noopener">${esc(n.title)}<span>${esc(n.publisher || "")}${n.t ? " · " + ago(n.t) : ""}</span></a>`).join("")}</div>` : "";
  if (!window.Chart) return;
  const {C, chartOpts, line, fadeFill, scrubChart} = CH();
  const col = !fin(chg) || chg >= 0 ? C.up : C.down, base = range === "1d" && fin(d.prev) ? d.prev : undefined;
  if (SX.chart) SX.chart.destroy();
  const o = chartOpts();
  Object.assign(o, {events: [], animation: false, layout: {padding: {top: 8, bottom: 4}}});
  o.plugins = {legend: {display: false}, tooltip: {enabled: false}, baseline: {y: base ?? null}};
  o.scales = {x: {display: false}, y: {position: "right", border: {display: false}, grid: {display: false},
    suggestedMin: base, suggestedMax: base, ticks: {maxTicksLimit: 4, padding: 8, color: C.axis}}};
  SX.chart = new Chart($("sx-c"), {type: "line", data: {labels: pts.map(p => p[0]),
    datasets: [line(d.sym, pts.map(p => p[1]), col, {borderWidth: 2, fill: "start", backgroundColor: fadeFill(col)})]}, options: o});
  if (!REDUCED()) $("sx-c").animate([{opacity: 0}, {opacity: 1}], {duration: 260, easing: "ease-out"});
  const keep = [$("sx-price").textContent, $("sx-chg").innerHTML];
  scrubChart(SX.chart, $("sx-c").parentElement, i => {
    const p = pts[i];
    if (!p) return;
    $("sx-price").textContent = cur + fmt(p[1]);
    if (!fin(first)) return;
    const c = p[1] - first, when = range === "1d" || range === "5d" ? ptShort(p[0]) + " PT" : ymd(new Date(p[0] * 1000).toISOString().slice(0, 10));
    $("sx-chg").innerHTML = `<span class="${cls(c)}">${c >= 0 ? "+" : MINUS}${fmt(Math.abs(c))} (${pct(c / first, 2)})</span> <span class="muted">${esc(when)}</span>`;
  }, () => { $("sx-price").textContent = keep[0]; $("sx-chg").innerHTML = keep[1]; });
}

// ---------------------------------------------------------------- open / close
function sxOpen(arg) {   // arg is a symbol when the sheet opens straight onto a stock page (the keyboard stays down)
  const sh = $("sx"), bg = $("sx-bg"), toStock = typeof arg === "string";
  try { if (!navDepth()) history.pushState({sx: 1}, ""); } catch (e) {}
  if (!sh.classList.contains("on")) { SX.openT = performance.now(); SX.opener = document.activeElement; }
  sh.hidden = false; bg.hidden = false; document.body.classList.add("sx-lock"); sxInert(true); sxClearSync();
  requestAnimationFrame(() => requestAnimationFrame(() => { sh.classList.add("on"); bg.classList.add("on"); }));
  if (!toStock) setTimeout(() => $("sx-q").focus({preventScroll: true}), 120);
  if (!SX.sym) universe().then(() => { if (!SX.sym) sxSearch($("sx-q").value); });
}
function sxClose(e) {   // e === "pop" when the browser's back already removed our history entry
  const sh = $("sx"), bg = $("sx-bg");
  if (e !== "pop") navUnwind(0);
  $("sx-q").blur();
  sh.classList.remove("on"); bg.classList.remove("on"); document.body.classList.remove("sx-lock"); sxInert(false);
  if (NAV.kbd && SX.opener && SX.opener.isConnected) SX.opener.focus({preventScroll: true});
  SX.opener = null;
  setTimeout(() => {
    if (sh.classList.contains("on")) return;
    sh.hidden = true; bg.hidden = true;
    SX.sym = null; SX.list = null; SX.popping = false;
    const u = $("sx-under"); if (u) u.remove();
  }, 450);
}
const openStock = sym => { sxOpen(sym); universe().then(() => sxOpenStock(sym)); };

// ---------------------------------------------------------------- the sheet's history stack (safari back / android back pop it)
const navDepth = () => (history.state && history.state.sx) || 0;
function navPush() { try { if (navDepth() === 1) history.pushState({sx: 2}, ""); } catch (e) {} }
function navUnwind(to) {
  const d = navDepth();
  if (d <= to) return;
  NAV.skip = true; setTimeout(() => { NAV.skip = false; }, 700);
  try { history.go(to - d); } catch (e) {}
}
function sxUnder() {   // a still copy of the results, parked behind the stock page while it slides
  let u = $("sx-under");
  if (!u) {
    u = document.createElement("div");
    u.id = "sx-under"; u.className = "sx-under"; u.setAttribute("aria-hidden", "true"); u.inert = true;
    $("sx").insertBefore(u, $("sx-body"));
  }
  u.style.top = $("sx-body").offsetTop + "px";
  u.innerHTML = SX.list || "";
  u.scrollTop = SX.listTop || 0;
  return u;
}
function sxPushAnim() {
  if (REDUCED() || SX.list == null || performance.now() - (SX.openT || 0) < 450) return;
  const b = $("sx-body"), u = sxUnder(), w = b.offsetWidth, o = {duration: NAV.ms, easing: NAV.ease};
  $("sx").classList.add("nav");
  b.animate([{transform: `translateX(${w}px)`}, {transform: "translateX(0)"}], o);
  u.animate([{transform: "translateX(0)", opacity: 1}, {transform: `translateX(${-.3 * w}px)`, opacity: .55}], o).onfinish = () => {
    $("sx").classList.remove("nav"); u.remove();
  };
}
function sxPop(o = {}) {   // back to the results, exactly where they were
  if (!SX.sym || SX.popping) return;
  SX.popping = true;
  if (!o.fromPop) navUnwind(1);
  const sh = $("sx"), b = $("sx-body"), sym = SX.sym;
  const finish = () => {
    SX.popping = false; SX.sym = null; SX.seq++;
    b.getAnimations().forEach(a => a.cancel()); b.style.transform = "";
    const u = $("sx-under"); if (u) u.remove();
    sh.classList.remove("nav");
    const q = $("sx-q").value;
    if (SX.list != null && SX.listQ === q && !/Searching worldwide/.test(SX.list)) { b.innerHTML = SX.list; b.scrollTop = SX.listTop; }
    else sxSearch(q);
    SX.list = null;
    const row = b.querySelector(`.sx-row[data-sym="${CSS.escape(sym)}"]`);
    if (row && NAV.kbd) row.focus({preventScroll: true});
  };
  if (REDUCED() || o.instant || SX.list == null) return finish();
  const u = sxUnder(), w = b.offsetWidth, x = Math.max(0, o.from || 0), k = 1 - x / w;
  const opt = {duration: Math.max(200, NAV.ms * k), easing: NAV.ease, fill: "forwards"};
  sh.classList.add("nav"); b.style.transform = ""; u.style.transform = ""; u.style.opacity = "";
  b.animate([{transform: `translateX(${x}px)`}, {transform: `translateX(${w}px)`}], opt);
  u.animate([{transform: `translateX(${-.3 * w * k}px)`, opacity: 1 - .45 * k}, {transform: "translateX(0)", opacity: 1}], opt).onfinish = finish;
}
// the sheet is a real modal for voiceover and keyboards
const sxInert = on => document.querySelectorAll(".top, main > .view, .foot").forEach(el => { el.inert = on; });
const sxClearSync = () => { $("sx-clear").hidden = !$("sx-q").value; };

// ---------------------------------------------------------------- the holding page: your money in that stock over time
function sharesTimeline(s, sym) {
  const tr = ((s.book && s.book.trades) || []).filter(t => t.sym === sym);
  const i = tr.map(t => t.side).lastIndexOf("BUY");
  const ev = []; let sh = 0;
  for (const t of tr.slice(Math.max(0, i))) {
    sh += t.side === "BUY" || t.side === "ADD" ? t.shares : t.side === "TRIM" ? -t.shares : 0;
    ev.push([t.at || Date.parse(t.date + "T13:30:00Z") / 1000, sh, t]);
  }
  return ev;
}
function judgeLine(s, sym) {
  const j = s && s.judge && s.judge[sym];
  if (!j) return "";
  return `<p class="pos-why"><b>AI judge today: ${Math.round(j.score * 100)}/100</b> <span class="muted">(a weak return model)</span>` +
    (j.pros.length ? `. Likes its ${j.pros.map(esc).join(" and ")}` : "") + (j.cons.length ? `; worried about its ${j.cons.map(esc).join(" and ")}` : "") + `.</p>`;
}
async function positionCard(sym) {
  const s = live(), h = s && s.book && s.book.pos && s.book.pos[sym];
  if (!h) return "";
  const ev = sharesTimeline(s, sym), since = ev.length ? ev[0][0] : Date.parse(h.date + "T13:30:00Z") / 1000;
  const cost = h.shares * h.entry, val = h.shares * h.last, g = val - cost;
  const L = ((s.check || {}).rows || []).find(r => r.sym === sym) || {};
  const held = Math.max(1, Math.round((nowSec() - since) / 86400));
  const id = "pos-c-" + sym.replace(/[^A-Za-z0-9]/g, "");
  const html = `<div class="pos-card"><div class="pos-top"><div><div class="pos-l">YOUR POSITION</div><div class="pos-v">${money(val)}</div></div>
      <div class="pos-g ${cls(g)}">${signed(g)} (${pct(g / cost, 2)})</div></div>
      <div class="pos-l">Value of the bot's ${Number(h.shares).toFixed(2)} shares since ${dayLabel(h.date)} · ${held} day${held > 1 ? "s" : ""}</div>
      <div class="pos-chart"><canvas id="${id}"></canvas></div>
      <dl class="pos-grid"><div><dt>Put in</dt><dd>${money(cost)}</dd></div><div><dt>Worth now</dt><dd>${money(val)}</dd></div>
        <div><dt>Bought at</dt><dd>${money(h.entry)}</dd></div><div><dt>Price now</dt><dd>${money(h.last)}</dd></div>
        <div><dt>Share of account</dt><dd>${fin(s.equity_now) ? share(val / s.equity_now) : NA}</dd></div>
        <div><dt>Best close since buying</dt><dd>${money(h.high)}</dd></div></dl>
      <div class="gauge"><div class="gauge-h"><span>Room above the safety net (${money(h.stop)})</span><b class="${roomCls(L.stop_room)}">${fin(L.stop_room) ? pct(L.stop_room) : NA}</b></div>${roomBar(L.stop_room, true)}</div>
      <div class="gauge"><div class="gauge-h"><span>Room above the sell line (${money(L.line)})</span><b class="${roomCls(L.room)}">${fin(L.room) ? pct(L.room) : NA}</b></div>${roomBar(L.room, true)}</div>
      <p class="pos-why"><b>Why it was bought:</b> ${esc(h.reason)}</p>${judgeLine(s, sym)}${newsBlock(s, sym)}</div>`;
  setTimeout(() => drawPosition(sym, id, ev, h, held), 0);
  return html;
}
async function drawPosition(sym, id, ev, h, held) {
  if (!window.Chart) return;
  const range = held <= 4 ? "5d" : held <= 25 ? "1mo" : held <= 150 ? "6mo" : "1y";
  let d; try { d = await getJSON(`${STOCK_API}?s=${encodeURIComponent(sym)}&range=${range}&crowd=0`); } catch (e) { return; }
  const el = $(id); if (!el) return;
  const {C, chartOpts, line, fadeFill, scrubChart, tickMoney} = CH();
  const t0 = ev.length ? ev[0][0] : 0;
  const pts = (d.points || []).filter(p => p[0] >= t0 - 1800);
  const sharesAt = t => { let sh = ev.length ? ev[0][1] : h.shares; for (const e of ev) if (e[0] <= t) sh = e[1]; return sh; };
  const vals = pts.map(p => sharesAt(p[0]) * p[1]);
  if (ev.length) { pts.unshift([ev[0][0], ev[0][2].price]); vals.unshift(ev[0][1] * ev[0][2].price); }
  pts.push([nowSec(), h.last]); vals.push(h.shares * h.last);
  const cost = h.shares * h.entry, col = vals[vals.length - 1] >= cost ? C.up : C.down;
  const o = chartOpts();
  Object.assign(o, {events: [], animation: false, layout: {padding: {top: 8, bottom: 4}}});
  o.plugins = {legend: {display: false}, tooltip: {enabled: false}, baseline: {y: cost}};   // dotted line = what it cost
  o.scales = {x: {display: false}, y: {position: "right", border: {display: false}, grid: {display: false}, suggestedMin: cost, suggestedMax: cost,
    ticks: {maxTicksLimit: 4, padding: 8, color: C.axis, callback: tickMoney}}};
  const ch = new Chart(el, {type: "line", data: {labels: pts.map(p => p[0]),
    datasets: [line("Value", vals, col, {borderWidth: 2, fill: "start", backgroundColor: fadeFill(col)})]}, options: o});
  const card = el.closest(".pos-card"), pv = card.querySelector(".pos-v"), pg = card.querySelector(".pos-g"), pl = card.querySelector(".pos-top .pos-l");
  const keep = [pv.textContent, pg.textContent, pg.className, pl.textContent];
  scrubChart(ch, el.parentElement, i => {
    const v = vals[i], gg = v - cost;
    pv.textContent = money(v);
    pg.className = "pos-g " + cls(gg); pg.textContent = `${signed(gg)} (${pct(gg / cost, 2)})`;
    pl.textContent = ptWhen(pts[i][0]).toUpperCase();
  }, () => { pv.textContent = keep[0]; pg.textContent = keep[1]; pg.className = keep[2]; pl.textContent = keep[3]; });
}

// ---------------------------------------------------------------- wiring
ISB.on("boot", () => {
  if (!$("sx")) return;
  $("sx-open").onclick = () => sxOpen();
  $("sx-close").onclick = sxClose;
  $("sx-bg").onclick = sxClose;
  $("sx-q").oninput = e => {
    clearTimeout(SX.timer);
    if (SX.sym) { navUnwind(1); SX.list = null; }   // typing on a stock page goes back to results
    SX.sym = null; SX.timer = setTimeout(() => sxSearch(e.target.value), 180);
  };
  // the search key drops the keyboard; it opens a stock only on an exact ticker or a single match (enter on a laptop opens the top one)
  $("sx-q").onkeydown = e => {
    if (e.key !== "Enter") return;
    e.preventDefault(); clearTimeout(SX.timer);
    const q = e.target.value.trim();
    if (SX.sym || !q) { e.target.blur(); return; }
    sxSearch(q);
    const rows = [...$("sx-body").querySelectorAll(".sx-row")];
    const hit = rows.find(r => r.dataset.sym === q.toUpperCase()) || (rows.length === 1 || !matchMedia("(hover: none)").matches ? rows[0] : null);
    e.target.blur();
    if (hit) hit.click();
  };
  $("sx-body").onclick = e => { const r = e.target.closest(".sx-row"); if (r) { $("sx-q").blur(); sxOpenStock(r.dataset.sym); } };
  $("sx-q").addEventListener("input", sxClearSync);
  $("sx-clear").addEventListener("pointerdown", e => e.preventDefault());   // keeps the keyboard up
  $("sx-clear").onclick = () => { const q = $("sx-q"); q.value = ""; q.dispatchEvent(new Event("input")); q.focus({preventScroll: true}); };
  let y0 = 0;   // dragging the results drops the keyboard
  $("sx-body").addEventListener("touchstart", e => { y0 = e.touches[0].clientY; }, {passive: true});
  $("sx-body").addEventListener("touchmove", e => {
    if (document.activeElement === $("sx-q") && Math.abs(e.touches[0].clientY - y0) > 10) $("sx-q").blur();
  }, {passive: true});
  if (window.visualViewport) {   // ios lays the keyboard over the page; pad the list so the last results scroll above it
    const kb = () => $("sx").style.setProperty("--kb", Math.max(0, innerHeight - visualViewport.height - visualViewport.offsetTop) + "px");
    visualViewport.addEventListener("resize", kb); visualViewport.addEventListener("scroll", kb);
  }
  try { if (navDepth()) history.replaceState(null, "", location.href); } catch (e) {}   // a reload never reopens the sheet
});
document.addEventListener("keydown", e => {
  if (!$("sx")) return;
  if (e.key === "Escape" && $("sx").classList.contains("on")) sxClose();
  else if (e.key === "/" && !/input|textarea|select/i.test(document.activeElement.tagName)) { e.preventDefault(); sxOpen(); }
});
// open a stock from anywhere: any element with data-open-stock
document.addEventListener("click", e => { const el = e.target.closest("[data-open-stock]"); if (el) openStock(el.dataset.openStock); });
// tapping a holding opens its own page instead of a drop-down
document.addEventListener("click", e => {
  const sum = e.target.closest("#lv-hold details > summary");
  if (!sum || !sum.parentElement.dataset.k) return;
  e.preventDefault(); e.stopImmediatePropagation();
  openStock(sum.parentElement.dataset.k.replace(/^h-/, ""));
}, true);
addEventListener("popstate", e => {
  if (NAV.skip) { NAV.skip = false; return; }
  if (!$("sx") || !$("sx").classList.contains("on")) return;
  const d = (e.state && e.state.sx) || 0, instant = Date.now() - NAV.edgeT < 1000;   // safari's own edge swipe already animated it
  if (d < 2 && SX.sym) sxPop({fromPop: true, instant});
  if (d < 1) sxClose("pop");
});
addEventListener("touchstart", e => { if (e.touches[0].clientX < 24) NAV.edgeT = Date.now(); }, {passive: true, capture: true});
addEventListener("keydown", () => { NAV.kbd = true; }, true);
addEventListener("pointerdown", () => { NAV.kbd = false; }, true);

ISB.search = {open: openStock, openSheet: sxOpen, close: sxClose, openStock: sxOpenStock, pop: sxPop, under: sxUnder, state: SX, nav: NAV};
})();
