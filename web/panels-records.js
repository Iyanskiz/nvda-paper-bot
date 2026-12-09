/* ported panels (positions, orders, rescan, news, strongest trends, day by day, every trade, monthly review, trade review,
   brokerage link) restyled for the terminal look, plus the crypto tab (research result only, no crypto bot runs) */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {$, esc, fin, empty, setHTML, sideTag, nameOf, newsBadge, newsBlock, roomBar, roomCls, VERDICT} = ISB.util;
const {money, signed, pct, pnum, int, share, cls, NA, MINUS} = ISB.fmt;
const {dayLabel, ymd, ptStamp, ptTime, ptDate, nowSec, ago} = ISB.time;
const S = D => D.raw;

// ================================================================ positions: watchlist rows (sparkline from px_hist since bought, room bar, change pill)
function chgPill(g, gain, val) {
  const m = ISB.chgMode || "pct", t = m === "usd" ? signed(gain) : m === "value" ? money(val) : pct(g, 2);
  const what = m === "usd" ? "Gain since bought, in dollars" : m === "value" ? "Market value" : "Gain since bought";
  return `<span class="pill chg-pill ${m === "value" ? "" : cls(g)}${t.length > 9 ? " long" : ""}" role="button" tabindex="0" data-chg aria-label="${what}: ${t}. Tap to switch.">${t}</span>`;
}
ISB.on("chg", () => ISB.rerender("pos"));
ISB.panel({
  id: "pos", tab: "live",
  render(el, D) {
    const s = S(D), P = D.params, H = D.holdings, m = ISB.chgMode || "pct";
    // the parked cash (BIL) gets its own row at the bottom, so the list adds up to the whole account
    const pk = (s.book || {}).parked, tb = D.tbill || {}, eqNow = fin(s.equity_now) ? s.equity_now : null;
    const bil = pk && pk.shares > 1e-6 && fin(pk.last) ? {sym: pk.sym || "BIL", shares: pk.shares, last: pk.last, since: pk.since, value: pk.shares * pk.last} : null;
    const total = H.reduce((a, h) => a + (h.value || 0), 0) + (bil ? bil.value : 0);
    $("lv-hold-s").textContent = H.length || bil ? `${H.length} stocks${bil ? " + T-bills" : ""} · ${money(total)} · ${m === "value" ? "market value" : "gain since bought"}` : "";
    const bilRow = !bil ? "" : `<details class="item" data-k="h-tbill"><summary class="hrow">
        <div class="who"><div class="t1"><span class="sym">${esc(bil.sym)}</span><span class="tag info">T-BILLS</span></div>
          <div class="name">idle cash, earning T-bill interest</div></div>
        <div class="room-col"></div><span class="spark-w"></span>
        <div class="end"><span class="px-now num">${money(bil.last)}</span><span class="num dim">${money(bil.value)}</span></div>
        <span class="chev" aria-hidden="true"></span></summary>
      <div class="drawer">
        <dl class="facts">
          <div><dt>Parked since</dt><dd>${bil.since ? dayLabel(bil.since) : NA}</dd></div>
          <div><dt>Now</dt><dd>${money(bil.last)}</dd></div>
          <div><dt>Shares</dt><dd>${Number(bil.shares).toFixed(2)}</dd></div>
          <div><dt>Value</dt><dd>${money(bil.value)}</dd></div>
          <div><dt>Share of account</dt><dd>${eqNow ? share(bil.value / eqNow) : NA}</dd></div>
          <div><dt>Interest received</dt><dd class="${cls(tb.paid)}">${fin(tb.paid) ? signed(tb.paid) : NA}</dd></div>
          <div><dt>Trading costs</dt><dd>${fin(tb.fees) ? signed(-tb.fees) : NA}</dd></div>
        </dl>
        <p class="hint">BIL is a fund of US Treasury bills that mature in 1-3 months. Money not in stocks waits here and earns interest, paid out monthly. The bot sells some whenever it needs cash for a stock buy.</p>
      </div></details>`;
    const tone = {HOLD: "up", SWAP: "warn", EXIT: "warn", SELL: "warn"};
    setHTML($("lv-hold"), H.map(h => {
      const cl = D.closes(h.sym), since = cl ? cl.filter(x => x[0] >= h.since).map(x => x[1]) : [];
      if (since.length && fin(h.last)) since.push(h.last);
      return `<details class="item" data-k="h-${esc(h.sym)}"><summary class="hrow">
        <div class="who"><div class="t1"><span class="sym">${esc(h.sym)}</span><span class="tag ${tone[h.label] || ""}">${esc(h.label)}</span>${fin(h.judge) ? `<span class="tag ai" title="AI judge percentile (a weak return model)">AI ${Math.round(h.judge * 100)}</span>` : ""}${newsBadge(s, h.sym)}</div>
          <div class="name">${esc(h.name)}</div></div>
        <div class="room-col">${roomBar(h.room)}</div>
        <span class="spark-w">${ISB.spark ? ISB.spark(since, 56, 22) : ""}</span>
        <div class="end"><span class="px-now num">${money(h.last)}</span>${chgPill(h.gainPct, h.gain, h.value)}</div>
        <span class="chev" aria-hidden="true"></span></summary>
      <div class="drawer">
        <dl class="facts">
          <div><dt>Bought</dt><dd>${dayLabel(h.since)} @ ${money(h.entry)}</dd></div>
          <div><dt>Now</dt><dd>${money(h.last)}</dd></div>
          <div><dt>Gain</dt><dd class="${cls(h.gain)}">${signed(h.gain)}</dd></div>
          <div><dt>Value</dt><dd>${money(h.value)}</dd></div>
          <div><dt>Shares</dt><dd>${fin(h.shares) ? Number(h.shares).toFixed(2) : NA}</dd></div>
          <div><dt>Sell line</dt><dd>${fin(h.line) ? money(h.line) : NA}</dd></div>
          <div><dt>Safety net</dt><dd>${fin(h.stop) ? money(h.stop) : NA}</dd></div>
          <div><dt>Share of account</dt><dd>${share(h.weight)}</dd></div>
          ${fin(h.rank) ? `<div><dt>Rank</dt><dd>#${int(h.rank)}</dd></div>` : ""}
        </dl>
        <div class="roomx"><div class="roomx-h"><span>Room above the sell line</span><b class="num ${roomCls(h.room)}">${fin(h.room) ? pct(h.room) : NA}</b></div>
          ${roomBar(h.room, true)}<p class="hint">The sell line is the ${esc(P.ma || NA)}-day average: a close below it means sell at the next open.${fin(P.trail_pct) ? ` The safety net sells the moment the price falls ${Math.round(P.trail_pct * 100)}% under its best close since buying.` : ""}</p></div>
        ${h.status ? `<p class="kv"><span>Latest scan</span>${esc(h.status)}</p>` : ""}
        <p class="kv"><span>Why it was bought</span>${esc(h.reason)}</p>
        <button class="btn wide" type="button" data-open-stock="${esc(h.sym)}">Chart, stats and news for ${esc(h.sym)}</button>
        ${newsBlock(s, h.sym)}
      </div></details>`;
    }).join("") + bilRow || `<div class="item">${empty("Nothing owned yet", D.funnel && D.funnel.market && D.funnel.market.ok === false ? "The market trend is down, so no new buys." : "Buys happen at the next market open.")}</div>`);
  },
});

// ================================================================ orders for the next open
function orderItem(o, name, s) {
  const news = s ? newsBlock(s, o.sym) : "";
  const head = `${sideTag(o.side)}<div class="who"><div class="t1"><span class="sym">${esc(o.sym)}</span>${s ? newsBadge(s, o.sym) : ""}</div>
    ${name ? `<div class="name">${esc(name)}</div>` : ""}<div class="why">${esc(o.reason)}</div></div>`;
  return news ? `<details class="item" data-k="o-${esc(o.side)}-${esc(o.sym)}"><summary class="orow">${head}<span class="chev" aria-hidden="true"></span></summary><div class="drawer">${news}</div></details>`
    : `<div class="item"><div class="orow plain">${head}</div></div>`;
}
ISB.orderItem = orderItem;
ISB.panel({
  id: "orders", tab: "live",
  render(el, D) {
    const s = S(D), pend = D.pending;
    $("lv-pending-s").textContent = pend.length ? `${pend.length} planned` : "";
    const mk = D.funnel && D.funnel.market;
    setHTML($("lv-pending"), pend.map(o => orderItem(o, nameOf(s, o.sym), s)).join("") ||
      `<div class="item">${empty("No changes planned.", mk && mk.ok === false ? "The S&P 500 is under its 200-day average, so no new buys while that holds." : "")}</div>`);
  },
});

// ================================================================ live rescan
ISB.panel({
  id: "rescan", tab: "live",
  render(el, D) {
    const s = S(D), RS = s.rescan;
    el.classList.toggle("hidden", !RS);
    if (!RS) return;
    const when = fin(RS.t) ? (ptDate(RS.t) === ptDate(nowSec()) ? ptTime(RS.t) : ptStamp(RS.t)) : "";
    const meta = el.querySelector(".pnl-meta");
    if (meta) meta.innerHTML = `<i class="dot ${fin(RS.t) && nowSec() - RS.t < 600 ? "live" : "idle"}"></i>`;
    const icon = c => /^swap/i.test(c) ? ["⇄", ""] : /^skip|veto/i.test(c) ? ["⊘", "down"] : /^(sold|sell)/i.test(c) ? ["↓", "down"] : /^(bought|buy|added)/i.test(c) ? ["↑", "up"] : ["•", ""];
    $("lv-rescan").innerHTML = `<p class="rs-line">Rescanned <b>${int(RS.scanned)}</b> stocks${when ? ` at <b>${esc(when)}</b>` : ""}${fin(RS.took_s) ? ` in ${esc(RS.took_s)}s` : ""}${fin(RS.t) ? ` <span class="muted">(${ago(RS.t)})</span>` : ""}</p>
      <ul class="rs-ch">${(RS.changes || []).map(c => { const [g, k] = icon(String(c)); return `<li><span class="${k}" aria-hidden="true">${g}</span><span>${esc(c)}</span></li>`; }).join("") ||
        `<li><span aria-hidden="true">✓</span><span>No changes on the last rescan.</span></li>`}</ul>
      ${(RS.top || []).map(r => `<div class="lb" data-open-stock="${esc(r.sym)}"><span class="rk num">${esc(r.rank)}</span>
        <div class="who"><div class="t1"><span class="sym">${esc(r.sym)}</span>${(s.book.pos || {})[r.sym] ? '<span class="tag up">owned</span>' : ""}${newsBadge(s, r.sym)}</div><div class="name">${esc(r.name)}</div></div>
        <span class="num">${money(r.live_price)}</span><span class="pill ${cls(r.live_change)}">${pct(r.live_change, 2)}</span></div>`).join("") || empty("No leaderboard yet.")}`;
  },
});

// ================================================================ news check
const SEVERITY = {veto: 0, caution: 1, positive: 2, neutral: 3};
ISB.panel({
  id: "news", tab: "live",
  render(el, D) {
    const s = S(D), N = s.news || {}, syms = Object.keys(N);
    el.classList.toggle("hidden", !syms.length);
    if (!syms.length) return;
    syms.sort((a, b) => (SEVERITY[N[a].verdict] ?? 4) - (SEVERITY[N[b].verdict] ?? 4) || a.localeCompare(b));
    const counts = {};
    syms.forEach(k => counts[N[k].verdict] = (counts[N[k].verdict] || 0) + 1);
    $("lv-news-s").innerHTML = Object.keys(VERDICT).filter(k => counts[k]).map(k => `${counts[k]} ${VERDICT[k].label.toLowerCase()}`).join(" · ");
    const pos = (s.book || {}).pos || {};
    setHTML($("lv-news"), syms.map(sym => {
      const n = N[sym], head = `<div class="who"><div class="t1"><span class="sym">${esc(sym)}</span>${newsBadge(s, sym)}${pos[sym] ? '<span class="tag up">owned</span>' : ""}</div><div class="name">${esc(n.summary || nameOf(s, sym))}</div></div>`;
      return (n.items || []).length || n.verdict === "veto" || n.verdict === "caution"
        ? `<details class="item" data-k="n-${esc(sym)}"><summary class="nrow">${head}<span class="chev" aria-hidden="true"></span></summary>
            <div class="drawer">${nameOf(s, sym) ? `<div class="sub">${esc(nameOf(s, sym))}</div>` : ""}${newsBlock(s, sym, false)}</div></details>`
        : `<div class="item"><div class="nrow">${head}</div></div>`;
    }).join(""));
  },
});

// ================================================================ strongest trends, grouped by rank with the backtest's track record
let TRACK = null, TRACK_P = null, TOP_ALL = false;
const bucketOf = (rank, n) => rank <= n ? `Top ${n} (what it buys)` : rank <= 25 ? `Ranked ${n + 1}-25` : rank <= 100 ? "Ranked 26-100" : "Passed filters, ranked lower";
function trackFor(rank, n) {
  if (!TRACK || !TRACK.buckets) return "";
  const b = TRACK.buckets[bucketOf(rank, n)], avg = TRACK.buckets["Average stock"];
  return b && avg ? `rose ${Math.round(b.up)}% of months, avg ${pnum(b.avg)} (avg stock ${pnum(avg.avg)})` : "";
}
function trendList(rows, s, n) {
  let out = "", cur = null;
  for (const r of rows || []) {
    const k = bucketOf(r.rank, n);
    if (k !== cur) {
      cur = k;
      const t = trackFor(r.rank, n);
      out += `<div class="grp"><span class="grp-t">${esc(k)}</span>${t ? `<span class="grp-s">next month at this rank, backtest on today's stock list (too rosy): ${esc(t)}</span>` : ""}</div>`;
    }
    const bits = [r.sector, r.judge ? `AI judge ${Math.round(r.judge.score * 100)}/100` : "", fin(r.smooth) ? `smoothness ${Number(r.smooth).toFixed(2)}` : "", fin(r.of_high) ? `${Math.round(r.of_high * 100)}% of 52-wk high` : ""].filter(Boolean);
    out += `<div class="trow" data-open-stock="${esc(r.sym)}"><span class="rk num">${esc(r.rank)}</span>
      <div class="who"><div class="t1"><span class="sym">${esc(r.sym)}</span>${(s.book.pos || {})[r.sym] ? '<span class="tag up">owned</span>' : ""}${newsBadge(s, r.sym)}</div>
        <div class="name">${esc(r.name)}</div>${bits.length ? `<div class="meta">${bits.map(esc).join(" · ")}</div>` : ""}</div>
      <div class="end"><span class="pill ${cls(r.gain90)}">${pct(r.gain90, 0)}</span><span class="cap">last 90 days</span></div></div>`;
  }
  return out;
}
ISB.panel({
  id: "top", tab: "live",
  mount(el, api) {
    TRACK_P = TRACK_P || ISB.data.getStatic("scanner_backtest.json").then(d => { TRACK = ((d.tests || {}).big600_10y || {}).predictions || null; api.invalidate(); }).catch(() => {});
    el.addEventListener("click", e => { if (e.target.closest(".top-more")) { TOP_ALL = !TOP_ALL; api.invalidate(); } });
  },
  render(el, D) {
    const s = S(D), top = s.top || [], n = D.params.n || 7;
    $("lv-top-s").textContent = top.length ? `top ${top.length} of ${int(s.passed)} that passed every filter (${dayLabel(s.scan_date)} scan)` : "";
    $("lv-top").innerHTML = (trendList(TOP_ALL ? top : top.slice(0, 10), s, n) || empty("No ranking yet", "It appears after the first scan.")) +
      (top.length > 10 ? `<button class="btn wide top-more" type="button">${TOP_ALL ? "Show fewer" : `Show all ${top.length}`}</button>` : "");
  },
});

// ================================================================ day by day
ISB.panel({
  id: "days", tab: "live",
  render(el, D) {
    const s = S(D), start = D.start.cash;
    const days = Object.entries(s.days || {}).filter(([, v]) => Array.isArray(v)).sort((x, y) => x[0] < y[0] ? 1 : -1);
    const gap = Object.fromEntries(D.vs.days.map(x => [x.d, x.gap]));
    $("lv-days").innerHTML = `<table class="tbl"><thead><tr><th>Day</th><th>Account</th><th>Day change</th><th>S&amp;P 500</th><th>Same $ in S&amp;P</th><th>Bot vs S&amp;P</th></tr></thead><tbody>` +
      (days.map(([d, [eq, spy]], k) => {
        const prev = days[k + 1] ? days[k + 1][1][0] : start, hold = s.start_spy && fin(spy) ? start * spy / s.start_spy : null;
        return `<tr><td>${dayLabel(d)}${gap[d] ? ` <span class="warn" title="the change spans ${gap[d]} missed session(s): bot offline">*</span>` : ""}</td><td>${money(eq)}</td><td class="${cls(eq - prev)}">${signed(eq - prev)}</td>
          <td>${money(spy)}</td><td>${hold ? money(hold) : NA}</td><td class="${hold ? cls(eq - hold) : ""}">${hold ? signed(eq - hold) : NA}</td></tr>`;
      }).join("") || `<tr><td colspan="6" class="muted">The first row appears after its first trading day.</td></tr>`) + "</tbody></table>" +
      (D.vs.days.some(x => x.gap) ? `<p class="note">* the change spans sessions the bot missed (offline).</p>` : "");
  },
});

// ================================================================ every trade
ISB.panel({
  id: "trades", tab: "live",
  render(el, D) {
    const tr = D.trades.slice().reverse();
    $("lv-trades-s").textContent = tr.length ? `${tr.length} fills` : "";
    $("lv-trades").innerHTML = tr.map(x => `<div class="xrow">${sideTag(x.side)}
      <div class="who"><div class="t1"><span class="sym" data-open-stock="${esc(x.sym)}">${esc(x.sym)}</span><span class="num muted">@ ${money(x.price)}</span>${x.cat ? `<span class="tag">${esc(String(x.cat).replace("_", " "))}</span>` : ""}</div>
        <div class="meta">${x.at ? ptStamp(x.at) : dayLabel(x.date)}${fin(x.slip) ? ` · fill vs plan ${pct(x.slip, 2)}${x.bf ? " (plan backfilled)" : ""}` : ""}</div><div class="why">${esc(x.reason)}</div></div>
      <div class="end">${x.pnl == null ? (fin(x.shares) && fin(x.price) ? `<span class="num muted">${money(x.shares * x.price)}</span>` : "")
        : `<span class="num ${cls(x.pnl)}">${signed(x.pnl)}</span>${x.ret != null ? `<span class="pill ${cls(x.pnl)}">${pct(x.ret)}</span>` : ""}`}</div></div>`).join("") || empty("No trades yet.");
  },
});

// ================================================================ monthly review (the bot's own grid search; numbers from s.learned)
ISB.panel({
  id: "learn", tab: "live",
  render(el, D) {
    const L = S(D).learned, P = D.params;
    if (!L || !L.best) { $("lv-learn").innerHTML = empty("No review yet."); return; }
    const bb = L.best, tbl = L.table || [], cur = tbl.find(x => x.n === P.n && x.window === P.window && x.every_weeks === P.every_weeks);
    $("lv-learn-s").textContent = `${ymd(L.since)} to ${ymd(L.until)}`;
    $("lv-learn").innerHTML = `<p class="prose">Reviewed ${ptStamp(L.at)}. The best combo on the past year was <b>${esc(bb.n)}</b> stocks, <b>${esc(bb.window)}</b>-day trends, every <b>${esc(bb.every_weeks)}</b> weeks:
      <b class="${cls(bb.ret)}">${pnum(bb.ret)}</b>${cur ? `; the bot's own rules made <b class="${cls(cur.ret)}">${pnum(cur.ret)}</b>` : ""}. It keeps its rules (one year of hindsight is not a reason to switch).
      Next review about ${dayLabel(new Date((L.at + 28 * 86400) * 1000).toISOString().slice(0, 10))}.</p>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Stocks</th><th>Trend days</th><th>Rebalance</th><th>Past year</th><th>Worst drop</th></tr></thead><tbody>` +
      tbl.slice(0, 10).map((x, k) => `<tr${k === 0 ? ' class="hl"' : ""}><td>${esc(x.n)}</td><td>${esc(x.window)}</td><td>every ${esc(x.every_weeks)} wks</td><td class="${cls(x.ret)}">${pnum(x.ret)}</td><td>${pnum(x.maxdd)}</td></tr>`).join("") +
      `</tbody></table></div><p class="note">in-sample: the same year it's graded on, without the AI judge or T-bill interest.</p>`;
  },
});

// ================================================================ its own trade review (D8: the counts come from the audit ledger when there is one)
ISB.panel({
  id: "journal", tab: "live",
  render(el, D) {
    const J = S(D).journal, c = D.counts;
    const n = c.closed != null ? c.closed : J && J.trades, wr = c.closed != null ? c.winRate : J && J.win_rate;
    const aw = c.closed != null ? c.avgWin : J && J.avg_win, al = c.closed != null ? c.avgLoss : J && J.avg_loss;
    // an older per-sell journal can't sit next to ledger numbers (D8): keep only its lessons without a % in them
    const les = ((J && J.lessons) || []).filter(l => !(c.closed != null && J.src !== "ledger" && /%/.test(l)));
    $("lv-journal").innerHTML = (n ? `<div class="jstats">
        <div><b class="num">${int(n)}</b><span>closed trips</span></div>
        <div><b class="num">${fin(wr) ? Number(wr).toFixed(1) + "%" : NA}</b><span>winners${c.closed != null ? ` (${int(c.wins)} of ${int(c.closed)})` : ""}</span></div>
        <div><b class="num up">${pnum(aw)}</b><span>average win</span></div>
        <div><b class="num down">${pnum(al)}</b><span>average loss</span></div></div>` : "") +
      (les.length ? `<ul class="lessons">${les.map(l => `<li>${esc(l)}</li>`).join("")}</ul>` : empty("No lessons yet.")) +
      (c.closed != null ? `<p class="note">counts and lessons from the audit ledger (a trip = buy to final sell, trims included).</p>` : "");
  },
});

// ================================================================ brokerage link (paper only)
ISB.panel({
  id: "broker", tab: "live",
  render(el, D) {
    const s = S(D), B = s.broker || {};
    // alpaca won't load inside another site (login + frame blocking), so it's a button that opens it in a new tab
    const url = B.mode === "live" ? "https://app.alpaca.markets/" : "https://app.alpaca.markets/paper/dashboard/overview";
    const btn = `<p style="margin-top:10px"><a class="btn" href="${url}" target="_blank" rel="noopener">Open Alpaca dashboard ↗</a></p>`;
    $("lv-broker-sub").textContent = B.connected ? `Alpaca ${B.mode || "paper"} account` : "not connected";
    if (!B.connected) { $("lv-broker").innerHTML = "Not connected. The bot trades paper money only." + btn; return; }
    const ord = (B.orders || []).map(o => `${esc(o.side)} ${esc(o.symbol)}${o.error ? " (failed)" : ""}`).join(", ");
    // bot vs alpaca, as % of each account. they should line up within a few %
    const book = s.book || {}, bot = {};
    for (const [k, h] of Object.entries(book.pos || {})) bot[k] = h.shares * h.last;
    if (book.parked && book.parked.shares > 1e-6) bot[book.parked.sym] = (bot[book.parked.sym] || 0) + book.parked.shares * book.parked.last;
    const botEq = (book.cash || 0) + Object.values(bot).reduce((a, b) => a + b, 0);   // book.equity is the history, not a number
    let cmp = "";
    if (B.positions && fin(B.equity) && B.equity > 0 && botEq > 0) {
      const syms = [...new Set([...Object.keys(bot), ...Object.keys(B.positions)])].sort((a, b) => (bot[b] || 0) - (bot[a] || 0));
      const pct = v => (v * 100).toFixed(1) + "%";
      cmp = `<table class="tbl" style="margin-top:10px;width:100%"><thead><tr><th style="text-align:left">Stock</th><th style="text-align:right">Bot</th><th style="text-align:right">Alpaca</th></tr></thead><tbody>` +
        syms.map(k => { const a = (bot[k] || 0) / botEq, b = (B.positions[k] || 0) / B.equity, off = Math.abs(a - b) > .03;
          return `<tr><td>${esc(k)}</td><td style="text-align:right">${pct(a)}</td><td style="text-align:right"${off ? ' class="warn"' : ""}>${pct(b)}</td></tr>`; }).join("") +
        `</tbody></table><div class="pnl-sub" style="margin-top:4px">Alpaca's side is from the last sync, before that sync's orders filled.</div>`;
    }
    $("lv-broker").innerHTML = `Copying this portfolio into the Alpaca ${esc(B.mode || "paper")} account` + (fin(B.equity) ? `: account value <b>${money(B.equity)}</b>, cash ${money(B.cash)}.` : ".") +
      (B.t ? ` Last sync ${ptStamp(B.t)}.` : "") + (ord ? ` Orders: ${ord}.` : "") + (B.note ? ` ${esc(B.note)}` : "") + (B.error ? ` <span class="down">Problem: ${esc(B.error)}</span>` : "") +
      cmp + btn;
  },
});

// ================================================================ crypto tab: the research round's result; no crypto bot is running
let CB = null, CB_P = null;
const dsName = k => { const m = /^(cb|bn)_(\d+)y$/.exec(k || ""); return m ? `${m[1] === "cb" ? "Coinbase" : "Binance"}, ${m[2]} years` : k; };
ISB.on("data:crypto", () => ISB.rerender("crypto"));
ISB.panel({
  id: "crypto", tab: "crypto", src: "static",
  mount(el, api) { CB_P = CB_P || ISB.data.getResearch("crypto_backtest.json").then(d => { CB = d; api.invalidate(); }).catch(() => { CB = false; api.invalidate(); }); },
  render(el) {
    const live = ISB.deriveCrypto ? ISB.deriveCrypto(ISB.store.crypto) : null;
    const meta = el.querySelector(".pnl-meta");
    if (meta) meta.innerHTML = `<span class="chip paper">PAPER · no wallet connected, ever</span>`;
    let top;
    if (!live) top = `<div class="cx-off"><div class="mini-h"><i class="dot idle"></i> crypto bot · offline</div>
      <p class="prose">No crypto bot is running. It hasn't published anything, so nothing here is live, simulated or guessed.</p></div>`;
    else top = `<div class="cx-off"><div class="mini-h"><i class="dot ${live.stale ? "stale" : "live"}"></i> crypto bot · ${live.mode === "watch" ? "WATCH-ONLY" : esc(live.mode)}${live.stale ? ` · stale (${fin(live.ageMin) ? Math.round(live.ageMin) + " min" : "?"})` : ""}</div>
      <p class="prose">${live.started ? "Paper account open." : "Not started: no crypto paper account was opened. It scans and logs, and holds nothing."} ${int(live.setups)} setups in the last file${live.updated ? `, updated ${ptStamp(live.updated)}` : ""}.</p>
      ${live.note ? `<p class="note">${esc(live.note)}</p>` : ""}</div>`;
    let res = "";
    if (CB === null) res = `<p class="note">loading the research result…</p>`;
    else if (!CB) res = `<p class="note">the crypto research file isn't on this build.</p>`;
    else {
      const g = CB.gate || {}, t = CB.table || {}, ci = k => (t.cols || []).indexOf(k);
      const rows = (t.rows || []).filter(r => r[ci("kind")] === "core" && ["now", "btc_hold"].includes(r[ci("name")]));
      const nCand = Math.max(0, ...Object.values(g.fail_counts || {}));
      res = `<div class="cx-res">
        <div class="mini-h"><i class="dot ${g.passed ? "live" : "err"}"></i> crypto round ${esc(CB.round || "")} · exploratory backtest${CB.made ? `, ${esc(CB.made)}` : ""}</div>
        <p class="cx-v ${g.passed ? "up" : "down"}">${g.passed ? "passed its gate" : `failed its gate: ${int((g.passed_list || []).length)} of ${int(nCand)} variants passed. the default config failed the gate.`}</p>
        <p class="prose">${esc(String(g.why || "").replace(/\s*So crypto\.py.*$/, ""))}</p>
        ${rows.length ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>config</th><th>data</th><th>yearly (mean)</th><th>worst drop</th><th>sharpe</th><th>trades</th><th>gate</th></tr></thead><tbody>
          ${rows.map(r => `<tr><td>${r[ci("name")] === "now" ? "default trend config" : "BTC buy and hold"}</td><td>${esc(dsName(r[ci("ds")]))}</td>
            <td class="${cls(r[ci("cagr")])}">${pct(r[ci("cagr")])}</td><td class="down">${pct(r[ci("maxdd")], 0)}</td><td>${fin(r[ci("sharpe")]) ? r[ci("sharpe")].toFixed(2).replace("-", MINUS) : NA}</td>
            <td>${int(r[ci("trades")])}</td><td>${r[ci("gate")] === "benchmark" ? "benchmark" : `<span class="down">failed ${esc(r[ci("gate")])}</span>`}</td></tr>`).join("")}</tbody></table></div>` : ""}
        <p class="note">${esc(CB.basis || "")} ${esc(t.note || "")} the breakout sleeve was tested on 2 years only.</p>
        <details class="item"><summary>the gate's rules and the test's limits</summary><div class="drawer"><ul class="lessons">${(g.rules || []).concat(CB.limits || []).map(x => `<li>${esc(x)}</li>`).join("")}</ul></div></details>
      </div>`;
    }
    $("p-crypto").innerHTML = top + res;
  },
});
})();
