/* derive: scanner.json (+ universe.json) -> one object D the panels only format. every formula lives here */
(() => {
"use strict";
const ISB = window.ISB;
ISB.need(/*build*/"dev");
const {fin, shareWords, targetLev, nameOf} = ISB.util;
const {ptDate, nowSec, marketOpenNow, isTradingDay} = ISB.time;
const sum = o => Object.values(o || {}).reduce((a, v) => a + (fin(v) ? Number(v) : 0), 0);
const objs = t => t && t.cols && t.rows ? t.rows.map(r => Object.fromEntries(t.cols.map((c, i) => [c, r[i]]))) : [];
const r2 = v => Math.round(v * 100) / 100;

// log line -> tag + tone (same kinds the old page used, tags like the reference's chips)
function logTag(e) {
  const t = e[1] || "", k = e[2] || "";
  if (/^(Parked|Moved|Took back) \$/.test(t)) return ["TBILL", "dim"];
  const m = /^(BUY|SELL|ADD|TRIM)\b/.exec(t);
  if (m) return [m[1], m[1] === "SELL" ? (/profit -/.test(t) ? "down" : "up") : m[1] === "TRIM" ? "warn" : "info"];
  if (k === "alert") return ["ALERT", "down"];
  if (k === "check") return /below the sell line/.test(t) ? ["ALERT", "down"] : ["CHECK", "dim"];
  if (k === "risk") return ["RISK", "warn"];
  if (k === "scan" || /^Scanned/.test(t)) return ["SCAN", "info"];
  if (k === "news" || /^News/.test(t)) return /^Skipped buying/.test(t) ? ["VETO", "down"] : ["NEWS", "ai"];
  if (k === "learn" || /review/.test(t)) return ["LEARN", "ai"];
  if (k === "dip") return ["DIP", "info"];
  return ["SYS", "dim"];
}
const symIn = t => { const m = /^(?:BUY|SELL|ADD|TRIM) ([A-Z][A-Z0-9.\-]*)/.exec(t || ""); return m ? m[1] : null; };

function derive(s, uni) {
  const p = s.params || s.params_used || {}, A = s.audit && s.audit.checks ? s.audit : null;
  const book = s.book || {}, pos = book.pos || {}, trades = book.trades || [];
  const start = {cash: fin(s.start_cash) ? s.start_cash : null, date: s.start_date || null, spy: s.start_spy || null};
  const open = marketOpenNow(), age = fin(s.updated_at) ? (nowSec() - s.updated_at) / 60 : null;
  const fresh = age == null ? "error" : open && age > 5 ? "stale" : open ? "live" : "closed";
  const lev = targetLev(p), share = shareWords(lev);
  const all = A && A.stats ? A.stats.all || {} : {}, today0 = A && A.stats ? A.stats.today || {} : {};
  const scan = A ? A.scan || {} : {};
  const D = {src: "stocks", at: s.updated_at, raw: s, fresh, open, staleMin: fresh === "stale" ? Math.round(age) : null,
             params: p, start, lev, share, hasAudit: !!A, inferred: !A, A};

  // ---------------------------------------------------------------- money (D8: realized/W/L only from the audit ledger)
  const eq = fin(s.equity_now) ? s.equity_now : null, pnl = eq != null && start.cash != null ? r2(eq - start.cash) : null;
  const P = all.pnl || {}, mix = all.mix || {};
  const T = ISB.util.todayStats(s) || {};
  const today = {pnl: fin(T.pnl) ? T.pnl : null, pct: fin(T.pct) ? T.pct : null, date: T.date || (s.today || {}).date || null,
                 spy: fin((s.today || {}).spy_pct) ? s.today.spy_pct : fin(T.spy) ? T.spy : null,
                 mix: fin(today0.mix_pct) ? today0.mix_pct : null};
  today.vsSpy = fin(today.pct) && fin(today.spy) ? today.pct - today.spy : null;
  today.vsMix = fin(today.pct) && fin(today.mix) ? today.pct - today.mix : null;
  const R = s.risk || {};
  D.money = {equity: eq, pnl, pnlPct: pnl != null && start.cash ? pnl / start.cash : null,
    realized: fin(P.realized) ? P.realized : null, unrealized: fin(P.unrealized) ? P.unrealized : null,
    unrealizedNote: P.unrealized_note || "", tbillIncome: fin(P.tbill_income) ? P.tbill_income : null,
    tbillFees: fin(P.tbill_fees) ? P.tbill_fees : null, bilDrift: fin(P.bil_drift) ? P.bil_drift : null,
    other: fin(P.other) ? P.other : null, total: fin(P.total) ? P.total : pnl, ok: P.ok !== false,
    same: fin(all.bench_same) ? all.bench_same : start.cash && start.spy && fin(s.spy_now || s.spy_close) ? start.cash * (s.spy_now || s.spy_close) / start.spy : null,
    mix: fin(all.bench_mix) ? all.bench_mix : null,
    // the mix is named from the shares it really used each day (audit), so the label changes after a switch
    mixLabel: mix.label || (share && share.mix) || "mix", mixSplit: (share && share.words) || mix.split || "", mixHow: mix.how || "",
    mixTargets: mix.targets_used || null, mixParts: mix.parts || null,
    today, exposure: fin(R.exposure) ? R.exposure : null, target: fin(R.target) ? R.target : null, riskNote: R.note || ""};
  const M = D.money;
  M.vsSame = eq != null && M.same != null ? eq - M.same : null;
  M.vsMix = eq != null && M.mix != null ? eq - M.mix : null;

  // ---------------------------------------------------------------- ledger, counts, best/worst
  const ledger = objs(A && A.ledger);
  D.ledger = ledger;
  const fills = {BUY: 0, SELL: 0, TRIM: 0, ADD: 0};
  trades.forEach(x => { if (x.side in fills) fills[x.side]++; });
  const wins = ledger.filter(x => x.pnl > 0), losses = ledger.filter(x => !(x.pnl > 0));
  D.counts = {trades: trades.length, fills, closed: A ? (fin(all.closed) ? all.closed : ledger.length) : null,
    wins: A ? (fin(all.wins) ? all.wins : wins.length) : null, losses: A ? (fin(all.losses) ? all.losses : losses.length) : null,
    winRate: fin(all.win_rate) ? all.win_rate : null, avgWin: fin(all.avg_win) ? all.avg_win : null, avgLoss: fin(all.avg_loss) ? all.avg_loss : null,
    ticksToday: fin(s.checks_today) ? s.checks_today : null, ticksDay: s.opened_day || null,
    scans: fin(all.scans) ? all.scans : null, closes: fin(all.closes) ? all.closes : null};
  const byPnl = ledger.slice().sort((a, b) => b.pnl - a.pnl);
  D.best = byPnl.length && byPnl[0].pnl > 0 ? byPnl[0] : null;
  D.worst = byPnl.length && byPnl[byPnl.length - 1].pnl < 0 ? byPnl[byPnl.length - 1] : null;
  D.lastClosed = ledger.slice().sort((a, b) => (b.at || 0) - (a.at || 0))[0] || null;

  // ---------------------------------------------------------------- funnel + post-style tiles (3.1.2), per scan only
  const F = scan.funnel || null;
  if (F) {
    const setups = F.analyzed - F.held, filtered = sum(F.out) + sum(F.vetoed), passed = sum(F.blocked) + sum(F.passed_on), executed = F.entry || 0;
    D.funnel = {src: "audit", day: scan.id || null, kind: scan.kind || null, analyzed: F.analyzed, held: F.held, ranked: F.ranked,
      out: F.out || {}, vetoed: F.vetoed || {}, blocked: F.blocked || {}, passed_on: F.passed_on || {}, entry: executed,
      setups, filtered, passed, executed, exec_rate: setups > 0 ? executed / setups : null, ok: setups === filtered + passed + executed,
      sum_ok: F.sum_ok !== false, note: scan.note || "", market: scan.market || null, lines: scan.lines || null, slots: scan.slots || null,
      keep_rank: scan.keep_rank || null, next_rebalance: scan.next_rebalance || s.next_rebalance || null, sizing: scan.sizing || null};
  } else if (uni && uni.rows && uni.rows.length) {
    // before the audit block existed: count the universe file's "why not" reasons (inferred, not the bot's own count)
    const out = {};
    uni.rows.forEach(r => { if (r.why_not) out[r.why_not] = (out[r.why_not] || 0) + 1; });
    D.funnel = {src: "inferred", day: uni.date, analyzed: uni.rows.length, ranked: uni.passed, out, vetoed: {}, blocked: {}, passed_on: {},
      setups: null, filtered: sum(out), passed: null, executed: null, exec_rate: null, ok: true, sum_ok: true,
      note: "inferred from universe.json (the bot didn't publish its own count yet)"};
  } else D.funnel = null;
  D.allTime = A ? {since: all.since, scans: all.scans, closes: all.closes, backfilled: all.backfilled, stockDays: all.stock_days,
    distinct: all.distinct, out: all.out, vetoed: all.vetoed, blocked: all.blocked, passed_on: all.passed_on, entry: all.entry, held: all.held,
    fills: all.fills || fills, dark: all.dark || [], partial: all.partial || [], exits: all.exits || {}, slip: all.slip || null,
    path: all.balance_path || []} : null;
  D.hist = objs(A && A.hist);
  D.todayStats = A ? today0 : null;

  // ---------------------------------------------------------------- checks + rows, chain(sym)
  D.checks = A ? A.checks : [];
  const rows = objs(scan.cols ? {cols: scan.cols, rows: scan.rows} : null);
  D.rows = rows;
  const rowOf = Object.fromEntries(rows.map(r => [r.sym, r]));
  D.rowOf = sym => rowOf[sym] || null;
  D.chain = sym => {
    const r = rowOf[sym];
    if (r && typeof r.v === "string" && D.checks.length) {
      const i = r.v.indexOf("0");
      return {first: i >= 0 ? D.checks[i].label : null, k: i >= 0 ? D.checks[i].k : null, passed: i < 0, total: D.checks.length,
              applied: (r.v.slice(0, D.checks.length).match(/[01]/g) || []).length, act: r.act, why: r.why, note: r.note, rank: r.rank, s: r.s, v: r.v};
    }
    const u = uni && uni.map && uni.map[sym];
    if (u) return {first: u.why_not || null, passed: !u.why_not, total: D.checks.length || null, inferred: true};
    return null;
  };

  // ---------------------------------------------------------------- holdings
  const chk = Object.fromEntries(((s.check || {}).rows || []).map(r => [r.sym, r]));
  const pend = book.pending || [];
  D.holdings = Object.entries(pos).map(([sym, h]) => {
    const r = rowOf[sym] || {}, L = chk[sym] || {}, value = fin(h.shares) && fin(h.last) ? h.shares * h.last : null;
    const line = fin(L.line) ? L.line : (s.sell_line || {})[sym];
    const exit = pend.find(o => o.sym === sym && o.side === "SELL");
    const tj = (s.top || []).find(t => t.sym === sym && t.judge), j = (s.judge || {})[sym] || (tj && tj.judge);
    return {sym, name: nameOf(s, sym), shares: h.shares, entry: h.entry, last: h.last, high: h.high, stop: h.stop, since: h.date,
      reason: h.reason, value, weight: fin(r.w) ? r.w : value != null && eq ? value / eq : null,
      gain: value != null && fin(h.entry) ? value - h.shares * h.entry : null, gainPct: fin(h.last) && h.entry ? h.last / h.entry - 1 : null,
      line: fin(line) ? line : null, room: fin(L.room) ? L.room : fin(line) && line > 0 && fin(h.last) ? h.last / line - 1 : null,
      stopRoom: fin(L.stop_room) ? L.stop_room : null, rank: fin(r.rank) ? r.rank : null,
      judge: j && fin(j.score) ? j.score : null, label: exit ? "EXIT" : r.act || "HOLD", status: (s.holding_status || {})[sym] || ""};
  }).sort((a, b) => (b.weight || 0) - (a.weight || 0));
  D.pending = pend;
  D.trades = trades;

  // ---------------------------------------------------------------- px_hist -> sparklines + daily-moves grid
  const PH = s.px_hist && s.px_hist.days ? s.px_hist : null;
  D.closes = sym => {
    if (!PH || !PH.c || !PH.c[sym]) return null;
    const c = PH.c[sym], off = PH.days.length - c.length;
    return c.map((v, i) => [PH.days[off + i], v]);
  };
  if (PH) {
    const days = PH.days.slice(-10), first = days[0];
    const rowsH = D.holdings.map(h => ({sym: h.sym, opened: h.since, closed: null, sold: false}));
    ledger.filter(x => x.closed >= first && !pos[x.sym]).sort((a, b) => (a.closed < b.closed ? 1 : -1))
      .forEach(x => { if (!rowsH.some(r => r.sym === x.sym)) rowsH.push({sym: x.sym, opened: x.opened, closed: x.closed, sold: true}); });
    const lastDay = PH.days[PH.days.length - 1];
    D.heat = {days, now: open && Object.keys(s.prices || {}).length ? "NOW" : null, rows: rowsH.map(r => {
      const cl = D.closes(r.sym) || [], map = Object.fromEntries(cl.map(([d, v], i) => [d, i ? v / cl[i - 1][1] - 1 : null]));
      const cells = days.map(d => ({d, pct: fin(map[d]) ? map[d] : null, held: d >= r.opened && (!r.closed || d <= r.closed), buy: d === r.opened, sell: d === r.closed}));
      if (open && !r.sold && fin((s.prices || {})[r.sym]) && cl.length && cl[cl.length - 1][0] === lastDay)
        cells.push({d: "now", pct: s.prices[r.sym] / cl[cl.length - 1][1] - 1, held: true, live: true});
      return Object.assign(r, {cells});
    })};
  } else D.heat = null;

  // ---------------------------------------------------------------- ladder (audit rows), with rule lines
  const lines = scan.lines || {};
  D.ladder = rows.filter(r => fin(r.rank) && (r.rank <= (scan.keep_rank || 21) || pos[r.sym])).sort((a, b) => a.rank - b.rank)
    .map(r => {
      const h = D.holdings.find(x => x.sym === r.sym);
      return {rank: r.rank, sym: r.sym, name: r.name, s: r.s, act: r.act, why: r.why, note: r.note, g90: r.g90, held: !!h,
              unreal: h ? h.gain : null, judge: Array.isArray(r.x) && fin(r.x[6]) ? r.x[6] : null};
    });
  D.ladderFails = rows.filter(r => !fin(r.rank) && typeof r.v === "string" && r.v.indexOf("0") >= 0)
    .sort((a, b) => (b.s || 0) - (a.s || 0)).slice(0, 6)
    .map(r => ({sym: r.sym, name: r.name, s: r.s, act: r.act, why: r.why, note: r.note, first: D.chain(r.sym).first}));
  D.lines = lines;

  // ---------------------------------------------------------------- vs benchmarks: daily (s.days) and today (book.equity)
  const dayRows = Object.entries(s.days || {}).filter(([, v]) => Array.isArray(v) && fin(v[0])).sort((a, b) => a[0] < b[0] ? -1 : 1);
  const rh = (s.risk_hist || []).slice().sort((a, b) => a[0] < b[0] ? -1 : 1);
  // share in force on day d: the audit's mix parts first, risk_hist only if those are missing. never use a later row
  const mp = (Array.isArray(mix.parts) ? mix.parts : []).filter(x => Array.isArray(x) && fin(x[1])).slice().sort((a, b) => a[0] < b[0] ? -1 : 1);
  const eOn = d => { let e = null; (mp.length ? mp : rh).forEach(x => { if (x[0] <= d && fin(x[1])) e = x[1]; }); return e; };
  let pe = start.cash, ps = start.spy, pd = start.date;
  D.vs = {days: dayRows.map(([d, [e, sp]]) => {
    const bot = pe ? e / pe - 1 : null, spy = fin(sp) && ps ? sp / ps - 1 : null, ex = eOn(d);
    let gap = 0;
    if (pd) { gap = ISB.time.tradingDaysBetween(pd, d) - 1; }
    const row = {d, bot, spy, e: ex, mix: fin(spy) && fin(ex) ? ex * spy : null, gap: Math.max(0, gap)};
    row.vsSpy = fin(bot) && fin(spy) ? bot - spy : null;
    row.vsMix = fin(bot) && fin(row.mix) ? bot - row.mix : null;
    pe = e; if (fin(sp)) ps = sp; pd = d;
    return row;
  })};
  const eqPts = (book.equity || []).filter(x => Array.isArray(x) && fin(x[0]) && fin(x[1]));
  const tday = today.date || (eqPts.length ? ptDate(eqPts[eqPts.length - 1][0]) : null);
  const iT = tday ? eqPts.findIndex(x => ptDate(x[0]) >= tday) : -1;
  if (iT >= 0) {
    const base = iT > 0 ? eqPts[iT - 1] : eqPts[iT], eD = eOn(tday), eT = fin(eD) ? eD : M.target != null ? M.target : lev;
    D.vs.intraday = eqPts.slice(iT).map(x => {
      const bot = x[1] / base[1] - 1, spy = fin(x[2]) && fin(base[2]) ? x[2] / base[2] - 1 : null;
      return {t: x[0], bot, spy, vsSpy: fin(spy) ? bot - spy : null, vsMix: fin(spy) && fin(eT) ? bot - eT * spy : null};
    });
  } else D.vs.intraday = [];
  D.vs.sinceSpy = eq != null && M.same != null && start.cash ? (eq - M.same) / start.cash : null;
  D.vs.sinceMix = eq != null && M.mix != null && start.cash ? (eq - M.mix) / start.cash : null;
  D.vs.mixNote = "mix line per day = target share x the S&P's move; the T-bill part isn't in this file yet, so it counts as 0 here. the since-start numbers use the bot's own mix value.";

  // ---------------------------------------------------------------- feed (newest first, max 24, deduped)
  const feed = [], add = (t, kind, text, sym, tone) => { if (text && !feed.some(f => f.text === text)) feed.push({t: t || 0, kind, text, sym: sym || null, tone: tone || ""}); };
  const fm = ISB.fmt;
  // newest fills first; a closing sell shows the ledger's trip numbers so it matches the wallet
  trades.slice(-8).sort((a, b) => (b.at || 0) - (a.at || 0)).forEach(x => {
    const v = fin(x.shares) && fin(x.price) ? x.shares * x.price : null;
    const trip = x.side === "SELL" ? ledger.find(r => r.sym === x.sym && r.at === x.at) : null;
    const tp = trip ? trip.pnl : x.pnl, tr = trip ? trip.ret : x.ret;
    if (x.side === "SELL") add(x.at, "fill", `SELL ${x.sym} ${fm.signed(tp)}${fin(tr) ? " " + fm.pct(tr) : ""}`, x.sym, tp > 0 ? "up" : "down");
    else add(x.at, "fill", `${x.side} ${x.sym} ${fin(x.shares) ? Number(x.shares).toFixed(2) + " sh" : ""} ${fm.money(v)}`, x.sym, x.side === "TRIM" ? "warn" : "info");
  });
  const logs = s.log || [];
  const lastScan = logs.slice().reverse().find(e => e[2] === "scan");
  if (D.funnel && D.funnel.src === "audit") {
    const f = D.funnel;
    add(scan.t, "scan", `SCAN ${fm.int(f.analyzed)} → ${fm.int(f.filtered)} filtered · ${fm.int(f.passed)} not bought · ${fm.int(f.executed)} bought`, null, "info");
    if (sum(f.vetoed)) add(scan.t, "skip", `AI JUDGE VETOED ${fm.int(f.vetoed.judge || 0)} AT THE LAST CLOSE`, null, "down");
    if (f.market && f.market.ok === false) add(scan.t, "mkt", `S&P 500 ${fm.pct(f.market.gap)} VS ITS 200-DAY: NO NEW BUYS`, null, "warn");
  } else if (lastScan) add(lastScan[0], "scan", lastScan[1].split(". ")[0].toUpperCase(), null, "info");
  (s.alerts || []).forEach(a => add(nowSec(), "alert", "ALERT " + String(a.text || a).toUpperCase(), a.sym, "down"));
  logs.filter(e => e[2] === "alert").slice(-3).forEach(e => add(e[0], "alert", "ALERT " + e[1], null, "down"));
  const tb = s.tbill || {};
  (tb.moves || []).slice(-2).forEach(m => add(m[0], "tbill", `T-BILLS ${m[1] > 0 ? "+" : ""}${fm.money(m[1])}`, null, "dim"));
  if (fin(today.pct)) add(s.updated_at, "today", `BOT ${fm.pct(today.pct, 2)} · S&P ${fm.pct(today.spy, 2)}${fin(today.mix) ? ` · ${M.mixLabel.toUpperCase()} ${fm.pct(today.mix, 2)}` : ""} ${today.date && today.date < ptDate(nowSec()) ? "ON " + ISB.time.dayLabel(today.date).toUpperCase() : "TODAY"}`, null, fin(today.vsSpy) ? (today.vsSpy >= 0 ? "up" : "down") : "");
  const RS = s.rescan || {};
  if (open && RS.gainers && RS.gainers[0]) add(RS.t, "mover", `${RS.gainers[0].sym} ${fm.pct(RS.gainers[0].change)} TOP GAINER OF ${fm.int(RS.scanned)}${pos[RS.gainers[0].sym] ? "" : " (not held)"}`, RS.gainers[0].sym, "up");
  if (open && RS.losers && RS.losers[0]) add(RS.t, "mover", `${RS.losers[0].sym} ${fm.pct(RS.losers[0].change)} TOP LOSER`, RS.losers[0].sym, "down");
  D.holdings.forEach(h => add(s.updated_at, "hold", `${h.sym} ${fm.money(h.last)} ${fm.pct(h.gainPct)} SINCE BOUGHT`, h.sym, h.gainPct >= 0 ? "up" : "down"));
  Object.entries(s.earnings_next || {}).forEach(([sym, e]) => add(0, "cal", `${sym} EARNINGS ${ISB.time.dayLabel(e.date).toUpperCase()}${e.when ? ` (${String(e.when).toUpperCase()})` : ""}`, sym, "warn"));
  if (s.next_rebalance) add(0, "cal", `NEXT REBALANCE ${ISB.time.dayLabel(s.next_rebalance).toUpperCase()}`, null, "dim");
  D.feed = feed.slice(0, 24);

  // ---------------------------------------------------------------- log: bot lines + audit skips, newest first
  const L = logs.map(e => { const [tag, tone] = logTag(e); return {t: e[0], tag, tone, text: e[1], sym: symIn(e[1]), kind: e[2] || ""}; });
  objs(A && A.skips).forEach(x => L.push({t: x.t, tag: x.act === "VETO" ? "VETO" : "SKIP", tone: x.act === "VETO" ? "down" : "warn",
    text: `${x.sym}${fin(x.rank) ? " #" + x.rank : ""}: ${x.note || (A.whys || {})[x.why] || x.why}`, sym: x.sym, kind: "skip", why: x.why}));
  D.log = L.sort((a, b) => b.t - a.t);
  D.logN = fin(s.log_n) ? s.log_n : logs.length;

  // ---------------------------------------------------------------- risk + tbill
  D.risk = {exposure: M.exposure, target: M.target, lev, note: R.note || "", spyVol: fin(R.spy_vol) ? R.spy_vol : fin(s.spy_vol) ? s.spy_vol : null,
    sleeveVol: fin(R.sleeve_vol) ? R.sleeve_vol : null, mode: R.mode || null, hist: rh, cap: fin(p.weight_cap) ? p.weight_cap : null,
    shadows: s.shadows || []};
  D.tbill = s.tbill || null;

  // ---------------------------------------------------------------- ?audit invariants
  const au = [];
  if (A) {
    au.push({name: "W+L = closed", ok: D.counts.wins + D.counts.losses === D.counts.closed, detail: `${D.counts.wins}+${D.counts.losses} vs ${D.counts.closed}`});
    au.push({name: "ledger rows = closed", ok: ledger.length === D.counts.closed, detail: `${ledger.length} vs ${D.counts.closed}`});
    const lr = r2(ledger.reduce((a, x) => a + (x.pnl || 0), 0));
    au.push({name: "ledger sum = realized", ok: M.realized == null || Math.abs(lr - M.realized) < 0.02, detail: `${lr} vs ${M.realized}`});
    if (D.funnel && D.funnel.src === "audit")
      au.push({name: "partition sums", ok: D.funnel.ok && D.funnel.sum_ok, detail: `${D.funnel.setups} = ${D.funnel.filtered}+${D.funnel.passed}+${D.funnel.executed}`});
    au.push({name: "|other| < $1", ok: M.other == null || Math.abs(M.other) < 1, detail: String(M.other)});
    const parts = [M.realized, M.unrealized, M.tbillIncome, M.tbillFees, M.bilDrift, M.other];
    if (parts.every(fin)) au.push({name: "parts add to total", ok: Math.abs(r2(parts.reduce((a, b) => a + b, 0)) - M.total) < 0.02});
    au.push({name: "total = equity - start", ok: pnl == null || M.total == null || Math.abs(M.total - pnl) < 0.02, detail: `${M.total} vs ${pnl}`});
    if (A.error) au.push({name: "audit error from the bot", ok: false, detail: String(A.error)});
  } else au.push({name: "no audit block yet (inferred numbers)", ok: true});
  D.audit = au;
  return D;
}
ISB.derive = derive;

// crypto adapter (3.3): a null account means the paper account was never opened, so "not started", no zeros
ISB.deriveCrypto = c => {
  if (!c) return null;
  const acct = c.account || {}, opened = Object.values(acct).some(v => fin(v));
  const age = fin(c.updated_at) ? (nowSec() - c.updated_at) / 60 : null;
  return {mode: c.mode || "watch", started: opened, note: acct.note || "", stale: age == null || age > 12, ageMin: age,
          setups: (c.setups || []).length, updated: c.updated_at || null, log: (c.log || []).slice(-20).reverse(), raw: c};
};
})();
