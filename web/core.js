/* iyanstockbot core: the ISB namespace every other web/*.js codes against. loads first.

   panel ids. each is <section class="pnl" data-panel="ID"> in dashboard.html; register with ISB.panel({id, ...}).
   the file in brackets fills it (UI1 = core/charts/search/gestures, UI2 = derive/panels-live/panels-records/live.css,
   UI3 = panel-chain/panel-canvas/tabs/viz.css). mount(el, api) gets the <section>; api.body is its .pnl-b.

   tab "live" (#live)
     head     #p-head   balance, stats strip, status line. keeps #lv-eq #lv-today #lv-today-l #lv-today-spy
                        #status-wrap #status #lv-check-wrap #lv-check            [UI2 panels-live.js]
                        check ISB.scrubbing before touching #lv-eq/#lv-today (the equity scrub owns them then)
                        fill #p-head-stats and those ids; don't replace #p-head's innerHTML (status lives there)
     feed     #p-feed   ticker tape with the LIVE pill                            [UI2 panels-live.js]
     wallet   #p-wallet + #p-heat (daily-moves grid)                            [UI2 panels-live.js]
     equity   #c-live, #lv-range, #lv-range-l, #lv-range-v, #lv-key*, #lv-chart-note: scrub chart [UI1 charts.js]
              #p-equity-x: free slot for the closed-trade callout              [UI2 panels-live.js, own panel id "equity-x"]
     vs       #p-vs (canvas #c-vs) oscillator vs the mix + S&P                [UI2 panels-live.js]
     chain    #p-chain (canvas #c-chain, #chain-pick, #chain-list) 12 checks  [UI3 panel-chain.js]
     ladder   #p-ladder score ladder                                          [UI2 panels-live.js]
     exit     #p-exit   exit facts per holding (DOM)                          [UI3 panel-canvas.js]
     river    #p-river  (canvas #c-river) funnel river                        [UI3 panel-canvas.js]
     tape     #p-tape   (canvas #c-tape) dot trade tape                       [UI2 panels-live.js]
     log      #lv-log, #lv-log-f, #lv-log-n decision log                      [UI2 panels-live.js]
     risk     #p-risk   exposure, swings, risk_hist sparkline                 [UI2 panels-live.js]
     stats    #p-stats  session stats                                         [UI2 panels-live.js]
     pos      #lv-hold, #lv-hold-s (details[data-k="h-SYM"] for paging)       [UI2 panels-records.js]
     orders   #lv-pending, #lv-pending-s                                      [UI2 panels-records.js]
     rescan   #lv-rescan                                                      [UI2 panels-records.js]
     news     #lv-news, #lv-news-s                                            [UI2 panels-records.js]
     top      #lv-top, #lv-top-s     days #lv-days     trades #lv-trades, #lv-trades-s
     learn    #lv-learn  journal #lv-journal  broker #lv-broker, #lv-broker-sub  (records row) [UI2 panels-records.js]
     minis    #p-minis  (canvases #c-mini-1, #c-mini-2, #c-mini-3) footer mini charts [UI3 panel-canvas.js]
   helpers panels can use: ISB.util.shareWords(ISB.util.targetLev(params)) -> {words: "3/4 stocks, 1/4 T-bills", mix: "75/25 mix"}
   (never hardcode the stock share), ISB.chgMode (holdings pill mode, re-render "pos" on the "chg" event), ISB.data.getResearch(name)
   for docs/research/*.json (menu.json, judge.json, frontier.json, past_rounds.json, crypto_backtest.json, sleeve_decision.json).
   tab "crypto" (#crypto)  crypto  #p-crypto  research result only, no bot running [UI2 panels-records.js]
   tab "sim"    (#sim)     sim     #p-sim     simulator (#sm-* ids inside)          [UI3 tabs.js]
   tab "bt"     (#bt)      menu    #p-menu    the menu i picked from (research/menu.json) [UI3 tabs.js]
                           bt      #p-bt      replay + past rounds (#bt-* ids inside) [UI3 tabs.js]
   tab "how"    (#how)     how     #p-how     pipeline, checks, exits, rules (#rules, #reality, #how-*) [UI3 tabs.js]
*/
(() => {
"use strict";
const BUILD = /*build*/"dev";
const ISB = window.ISB = window.ISB || {};
const off = [];
ISB.need = id => { if (id !== window.ISB_BUILD) off.push(id); };
ISB.need(BUILD);
const Q = new URLSearchParams(location.search);
ISB.flags = {local: Q.has("local"), audit: Q.has("audit")};

// ---------------------------------------------------------------- helpers
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fin = v => v != null && v !== "" && isFinite(v);
const NA = "–", MINUS = "−";
const money = v => !fin(v) ? NA : (v < 0 ? MINUS : "") + "$" + Math.abs(Number(v)).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const signed = v => { if (!fin(v)) return NA; const m = money(Math.abs(v)); return (m === "$0.00" ? "" : v < 0 ? MINUS : "+") + m; };
const pct = (v, d = 1) => { if (!fin(v)) return NA; const s = Math.abs(v * 100).toFixed(d); return (Number(s) === 0 ? "" : v < 0 ? MINUS : "+") + s + "%"; };
const compact = v => fin(v) ? new Intl.NumberFormat("en-US", {notation: "compact", maximumFractionDigits: 2}).format(v) : NA;
const share = v => fin(v) ? (v * 100).toFixed(1) + "%" : NA;
const pnum = (v, d = 1) => !fin(v) ? NA : `${v > 0 ? "+" : v < 0 ? MINUS : ""}${Math.abs(Number(v)).toFixed(d)}%`;
const int = v => fin(v) ? Math.round(v).toLocaleString("en-US") : NA;
const cls = v => !fin(v) || Math.abs(v) < 5e-5 ? "" : v > 0 ? "up" : "down";
ISB.fmt = {money, signed, pct, pnum, int, compact, share, cls, NA, MINUS};

// every time on the page is pacific
const TZ = "America/Los_Angeles";
const ptStamp = t => new Date(t * 1000).toLocaleString("en-US", {timeZone: TZ, weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit"}) + " PT";
const ptShort = t => new Date(t * 1000).toLocaleString("en-US", {timeZone: TZ, month: "short", day: "numeric", hour: "numeric", minute: "2-digit"});
const ptWhen = t => ptShort(t) + " PT";
const ptTime = t => new Date(t * 1000).toLocaleTimeString("en-US", {timeZone: TZ, hour: "numeric", minute: "2-digit", second: "2-digit"}) + " PT";
const ptClock = t => new Date(t * 1000).toLocaleTimeString("en-US", {timeZone: TZ, hour: "numeric", minute: "2-digit"});
const ptMD = t => new Date(t * 1000).toLocaleDateString("en-US", {timeZone: TZ, month: "short", day: "numeric"});
const PT_DAY = new Intl.DateTimeFormat("en-US", {timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit"});
const ptDate = t => { const p = {}; PT_DAY.formatToParts(new Date(t * 1000)).forEach(x => p[x.type] = x.value); return `${p.year}-${p.month}-${p.day}`; };
const nowSec = () => Date.now() / 1000;
const ago = t => {
  const d = nowSec() - t;
  if (d < 90) return "just now";
  if (d < 3600) return `${Math.round(d / 60)} min ago`;
  if (d < 86400) return `${Math.round(d / 3600)} h ago`;
  return `${Math.round(d / 86400)} d ago`;
};
const dayLabel = d => d ? new Date(d + "T12:00").toLocaleDateString("en-US", {weekday: "short", month: "short", day: "numeric"}) : NA;
const ymd = d => d ? new Date(d + "T12:00").toLocaleDateString("en-US", {year: "numeric", month: "short", day: "numeric"}) : NA;
// epoch seconds of a pacific wall-clock time on a date, right in both PST and PDT
function ptAt(day, hm) {
  for (const o of ["-07:00", "-08:00"]) {
    const t = Date.parse(`${day}T${hm}:00${o}`) / 1000;
    if (new Date(t * 1000).toLocaleTimeString("en-GB", {timeZone: TZ, hour: "2-digit", minute: "2-digit"}) === hm) return t;
  }
  return Date.parse(`${day}T${hm}:00-08:00`) / 1000;
}
// nyse calendar: weekends + the regular holidays (observed dates), good friday from easter
const HOL = {};
const iso = (y, m, d) => new Date(Date.UTC(y, m - 1, d)).toISOString().slice(0, 10);
const nth = (y, m, wd, n) => { const f = new Date(Date.UTC(y, m - 1, 1)).getUTCDay(); return iso(y, m, 1 + ((wd - f + 7) % 7) + 7 * (n - 1)); };
const lastWd = (y, m, wd) => { const d = new Date(Date.UTC(y, m, 0)); return iso(y, m, d.getUTCDate() - ((d.getUTCDay() - wd + 7) % 7)); };
const observed = (y, m, d) => { const w = new Date(Date.UTC(y, m - 1, d)).getUTCDay(); return w === 6 ? iso(y, m, d - 1) : w === 0 ? iso(y, m, d + 1) : iso(y, m, d); };
function holidays(y) {
  if (HOL[y]) return HOL[y];
  const a = y % 19, b = Math.floor(y / 100), c = y % 100, d = Math.floor(b / 4), e = b % 4, f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3), h = (19 * a + b - d - g + 15) % 30, i = Math.floor(c / 4), k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7, m = Math.floor((a + 11 * h + 22 * l) / 451);
  const em = Math.floor((h + l - 7 * m + 114) / 31), ed = ((h + l - 7 * m + 114) % 31) + 1;
  const gf = new Date(Date.UTC(y, em - 1, ed - 2)).toISOString().slice(0, 10);
  const s = new Set([observed(y, 1, 1), nth(y, 1, 1, 3), nth(y, 2, 1, 3), gf, lastWd(y, 5, 1), observed(y, 6, 19),
    observed(y, 7, 4), nth(y, 9, 1, 1), nth(y, 11, 4, 4), observed(y, 12, 25)]);
  return HOL[y] = s;
}
const isTradingDay = day => { const w = new Date(day + "T12:00Z").getUTCDay(); return w > 0 && w < 6 && !holidays(+day.slice(0, 4)).has(day); };
function tradingDaysBetween(a, b) {   // sessions after a, up to and including b
  let n = 0;
  for (let t = Date.parse(a + "T12:00Z") + 864e5, end = Date.parse(b + "T12:00Z"); t <= end; t += 864e5)
    if (isTradingDay(new Date(t).toISOString().slice(0, 10))) n++;
  return n;
}
const marketOpenNow = () => {
  const p = {}; new Intl.DateTimeFormat("en-US", {timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit",
    weekday: "short", hour: "numeric", minute: "numeric", hour12: false}).formatToParts(new Date()).forEach(x => p[x.type] = x.value);
  const m = (+p.hour % 24) * 60 + (+p.minute);
  return isTradingDay(`${p.year}-${p.month}-${p.day}`) && m >= 9 * 60 + 25 && m <= 16 * 60 + 5;
};
ISB.time = {TZ, ptStamp, ptShort, ptWhen, ptTime, ptClock, ptMD, ptDate, ptAt, dayLabel, ymd, ago, nowSec,
            isTradingDay, tradingDaysBetween, marketOpenNow};

const empty = (title, sub = "") => `<div class="empty"><div class="empty-t">${title}</div>${sub ? `<div class="empty-s">${sub}</div>` : ""}</div>`;
const sideTag = side => `<span class="side ${side === "BUY" || side === "ADD" ? "buy" : "sell"}">${esc(side)}</span>`;
// run one part of the page; a bad field in old data should not blank the rest
const part = (name, fn) => { try { fn(); } catch (e) { console.warn("render " + name, e); } };
// re-render a list without collapsing the rows the viewer opened
function setHTML(el, html) {
  const open = new Set([...el.querySelectorAll("details[open][data-k]")].map(d => d.dataset.k));
  el.innerHTML = html;
  el.querySelectorAll("details[data-k]").forEach(d => { if (open.has(d.dataset.k)) d.open = true; });
}
const safeUrl = u => /^https?:\/\//i.test(String(u || "")) ? String(u) : "";
function nameOf(s, sym) {
  if (s && s.names && s.names[sym]) return s.names[sym];
  const hit = ((s && s.top) || []).find(r => r.sym === sym) || (((s && s.rescan) || {}).top || []).find(r => r.sym === sym);
  return hit ? hit.name : "";
}
// today's profit: the bot sends s.today; older data falls back to the last finished day in s.days
function todayStats(s) {
  if (s.today && fin(s.today.pnl)) return s.today;
  const now = fin(s.updated_at) ? ptDate(s.updated_at) : null;
  const prior = Object.entries(s.days || {}).filter(([d, v]) => Array.isArray(v) && (!now || d < now)).sort((a, b) => a[0] < b[0] ? 1 : -1)[0];
  if (!prior || !fin(prior[1][0])) return null;
  const [eq, spy] = prior[1], spyNow = s.spy_now || s.spy_close;
  return {pnl: s.equity_now - eq, pct: s.equity_now / eq - 1, spy: fin(spy) && fin(spyNow) ? spyNow / spy - 1 : null, date: now};
}
const VERDICT = {
  veto: {label: "Veto", c: "down", i: "×"}, caution: {label: "Caution", c: "warn", i: "!"},
  positive: {label: "Positive", c: "up", i: "↑"}, neutral: {label: "Neutral", c: "flat", i: "•"},
};
const newsOf = (s, sym) => (s && s.news && s.news[sym]) || null;
function newsBadge(s, sym) {
  const n = newsOf(s, sym), v = n && VERDICT[n.verdict];
  return v ? `<span class="nb ${v.c}" title="News check: ${esc(n.summary || v.label)}"><i aria-hidden="true">${v.i}</i>${v.label}</span>` : "";
}
function newsItem(it) {
  const url = safeUrl(it.url), tone = it.tone === "positive" ? "up" : it.tone === "negative" ? "down" : "flat";
  const toneWord = it.tone ? it.tone.charAt(0).toUpperCase() + it.tone.slice(1) : "";
  const meta = [toneWord, it.source, fin(it.published) ? `${ago(it.published)}, ${ptWhen(it.published)}` : ""].filter(Boolean).map(esc).join(" · ");
  const title = esc(it.title || "Untitled headline");
  const flags = (it.flags || []).map(f => `<span class="flag">${esc(f)}</span>`).join("");
  return `<li><span class="tone ${tone}" aria-hidden="true"></span><div class="news-b">
    ${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${title} <span class="ext" aria-hidden="true">↗</span></a>` : `<span class="news-t">${title}</span>`}
    ${meta ? `<div class="meta">${meta}</div>` : ""}${flags ? `<div class="flags">${flags}</div>` : ""}</div></li>`;
}
function newsBlock(s, sym, withHead = true) {
  const n = newsOf(s, sym);
  if (!n) return "";
  const v = VERDICT[n.verdict];
  const meaning = n.verdict === "veto" ? "News veto: the bot won't buy this stock, and sells it if it owns it, because of this news."
    : n.verdict === "caution" ? "Caution: a warning sign in the news, not serious enough for a veto." : "";
  const items = (n.items || []).slice().sort((a, b) => (b.published || 0) - (a.published || 0));
  return `<div class="news">
    ${withHead ? `<div class="news-h"><span class="mini-h">News</span>${newsBadge(s, sym)}<span>${esc(n.summary || "")}</span></div>` : ""}
    ${meaning ? `<p class="news-m ${v ? v.c : ""}">${meaning}</p>` : ""}
    ${items.length ? `<ul class="news-l">${items.map(newsItem).join("")}</ul>` : `<p class="empty-s">No headlines to show.</p>`}</div>`;
}
const roomCls = r => !fin(r) ? "" : r < 0 ? "down" : r < 0.05 ? "warn" : "up";
const roomBar = (r, big = false) => !fin(r) ? `<span class="muted">${NA}</span>` :
  `<span class="rbar${big ? " big" : ""}"><i class="${roomCls(r)}" style="width:${r < 0 ? 100 : Math.max(4, Math.min(100, r / 0.5 * 100)).toFixed(0)}%"></i></span>` +
  (big ? "" : `<span class="rv num ${roomCls(r)}">${pct(r)}</span>`);
// the stock share wording comes from the params, never a hardcoded "half"
const FRAC = {0.25: "1/4", 0.5: "1/2", 0.75: "3/4", 1: "all"};
function shareWords(lev) {
  if (!fin(lev)) return null;
  const st = Number(lev), rest = Math.round((1 - st) * 100) / 100, f = x => FRAC[x] || Math.round(x * 100) + "%";
  return {stocks: st, bills: rest, words: rest > 0 ? `${f(st)} stocks, ${f(rest)} T-bills` : `${f(st)} stocks`,
          mix: `${Math.round(st * 100)}/${Math.round(rest * 100)} mix`};
}
// the live target exposure: the smallest vol_lev level, else down_lev, else leverage (never borrows)
function targetLev(p) {
  p = p || {};
  const lv = (p.vol_lev || []).map(x => Array.isArray(x) ? Number(x[1]) : NaN).filter(fin);
  const v = lv.length ? Math.min(...lv) : fin(p.down_lev) ? Number(p.down_lev) : fin(p.leverage) ? Number(p.leverage) : null;
  return v == null ? null : Math.min(1, v);
}
ISB.util = {$, esc, fin, part, setHTML, empty, safeUrl, sideTag, nameOf, todayStats, VERDICT, newsOf, newsBadge, newsItem,
            newsBlock, roomCls, roomBar, shareWords, targetLev};

// ---------------------------------------------------------------- events
const EV = {};
ISB.on = (evt, fn) => { (EV[evt] = EV[evt] || []).push(fn); };
ISB.emit = (evt, payload) => (EV[evt] || []).forEach(fn => part("on " + evt, () => fn(payload)));
ISB.focused = null;
ISB.focus = sym => { ISB.focused = sym || null; ISB.emit("focus", ISB.focused); };
ISB.openStock = sym => { if (ISB.search && ISB.search.open) ISB.search.open(sym); };
ISB.scrubbing = false;   // true while a finger is on the equity chart

// ---------------------------------------------------------------- data
// live numbers come from the data branch (pushed every 30 s). vercel's live.js first (newest commit, edge cached),
// then the github api, raw and the copy published with the page; whichever is newest wins
const OWNER = "Iyanskiz/nvda-paper-bot";
const DATA_API = `https://api.github.com/repos/${OWNER}/contents/scanner.json?ref=data`;
const RAW = (branch, f) => `https://raw.githubusercontent.com/${OWNER}/${branch}/${f}`;
const LIVE_API = /vercel\.app$/.test(location.hostname) ? "/api/live" : "https://iyanstockbot.vercel.app/api/live";
const STOCK_API = /vercel\.app$/.test(location.hostname) ? "/api/stock" : "https://iyanstockbot.vercel.app/api/stock";
async function getJSON(url, headers = {}) {
  const r = await fetch(url, {cache: "no-store", headers});
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
async function getLive() {
  if (ISB.flags.local) return getJSON("scanner.json?t=" + Date.now());
  try { const d = await getJSON(LIVE_API + "?t=" + Math.floor(Date.now() / 5000)); if (d && d.book) return d; } catch (e) {}
  const tries = await Promise.allSettled([
    getJSON(DATA_API, {Accept: "application/vnd.github.raw+json"}),
    getJSON(RAW("data", "scanner.json") + "?t=" + Date.now()),
    getJSON("scanner.json?t=" + Date.now()),
  ]);
  const got = tries.filter(t => t.status === "fulfilled" && t.value && t.value.book).map(t => t.value);
  if (!got.length) throw new Error("no data");
  return got.reduce((a, b) => (b.updated_at || 0) > (a.updated_at || 0) ? b : a);
}
const store = ISB.store = {stocks: null, uni: null, crypto: null, hist: null, D: {stocks: null, crypto: null}, lastFetch: 0};
let deriveKey = null;
function deriveStocks() {
  const s = store.stocks;
  if (!s) return null;
  const k = `${s.updated_at}|${store.uni ? store.uni.date : ""}|${store.hist ? store.hist.t : ""}`;
  if (k === deriveKey && store.D.stocks) return store.D.stocks;
  let D = null;
  if (typeof ISB.derive === "function") {
    try { D = ISB.derive(s, store.uni, store.hist); } catch (e) { console.warn("derive", e); }
  }
  D = D || {src: "stocks", at: s.updated_at};
  if (!D.raw) D.raw = s;
  deriveKey = k;
  return store.D.stocks = D;
}
function setStatus(text, kind = "") {
  const t = $("status"), w = $("status-wrap");
  if (t) t.textContent = text;
  if (w) w.className = "status" + (kind ? " " + kind : "");
}
ISB.status = setStatus;
async function loadLive() {
  let s;
  store.lastFetch = Date.now();
  try { s = await getLive(); } catch (e) { setStatus(store.stocks ? "update failed, showing the last data" : "no data yet", "err"); return; }
  if (!s || !s.book) { setStatus((s && s.error) || "no data yet", "err"); return; }
  const fresh = !store.stocks || store.stocks.updated_at !== s.updated_at;
  store.stocks = s;
  setStatus("bot last ran " + ptStamp(s.updated_at), nowSec() - s.updated_at < 600 ? "live" : "");
  if (fresh || !store.D.stocks) { deriveStocks(); ISB.emit("data", store.D.stocks); renderTab(); }
  if (store.uni && store.uni.date !== s.last_scan && s.last_scan) loadUniverse(true);
}
// universe.json is 200 KB: load it on idle only on wifi (or when search / the ladder asks)
let uniP = null;
function universeRows(d) {
  return d && d.rows && d.cols ? d.rows.map(r => Object.fromEntries(d.cols.map((c, i) => [c, r[i]]))) : [];
}
function loadUniverse(force = false) {
  if (uniP && !force) return uniP;
  const urls = ISB.flags.local ? ["universe.json"]
    : [LIVE_API + "?f=universe.json", RAW("data", "universe.json") + "?t=" + Math.floor(Date.now() / 600000), "universe.json"];
  return uniP = (async () => {
    for (const u of urls) {
      try {
        const d = await getJSON(u);
        if (!d || !d.rows) continue;
        const rows = universeRows(d);
        store.uni = {date: d.date, passed: d.passed, rows, map: Object.fromEntries(rows.map(x => [x.sym, x])), raw: d};
        deriveKey = null;
        if (store.stocks) { deriveStocks(); ISB.emit("data", store.D.stocks); renderTab(); }
        ISB.emit("universe", store.uni);
        return store.uni;
      } catch (e) {}
    }
    store.uni = store.uni || {date: null, passed: null, rows: [], map: {}};
    return store.uni;
  })();
}
// crypto: the deployed live.js answers unknown files with scanner.json, so check it really is the crypto file
const isCrypto = d => !!(d && (d.bot === "crypto" || d.kind === "crypto" || (d.audit && d.audit.bot === "crypto")));
let cryptoP = null;
function loadCrypto(force = false) {
  if (cryptoP && !force) return cryptoP;
  const urls = ISB.flags.local ? ["crypto.json"]
    : [LIVE_API + "?f=crypto.json&t=" + Math.floor(Date.now() / 60000), RAW("crypto-data", "crypto.json") + "?t=" + Math.floor(Date.now() / 60000), "crypto.json"];
  return cryptoP = (async () => {
    for (const u of urls) {
      try { const d = await getJSON(u); if (isCrypto(d)) { store.crypto = d; ISB.emit("data:crypto", d); return d; } } catch (e) {}
    }
    store.crypto = null;
    ISB.emit("data:crypto", null);
    return null;
  })();
}
const CACHE = {};
const getStatic = name => CACHE["static/" + name] ??= getJSON("static/" + name).catch(e => { delete CACHE["static/" + name]; throw e; });
const getResearch = name => CACHE["research/" + name] ??= getJSON("research/" + name).catch(e => { delete CACHE["research/" + name]; throw e; });
const getRules = () => CACHE.rules ??= getJSON("rules.json?t=" + Math.floor(Date.now() / 60000)).catch(e => { delete CACHE.rules; throw e; });
async function dailyCloses(sym, range = "6mo") {
  const d = await getJSON(`${STOCK_API}?s=${encodeURIComponent(sym)}&range=${range}&crowd=0`);
  return (d.points || []).map(p => [p[0], p[1]]);
}
ISB.data = {getJSON, getLive, loadLive, loadUniverse, loadCrypto, getStatic, getResearch, getRules, dailyCloses, isCrypto,
            LIVE_API, STOCK_API, RAW};

// ---------------------------------------------------------------- panel registry
const PANELS = [];
const TABS = ["live", "crypto", "sim", "bt", "how"];
let TAB = "live";
ISB.panel = def => {
  if (!def || !def.id) return;
  PANELS.push(Object.assign({tab: "live", src: "stocks", mounted: false, lastKey: undefined, dirty: true, vis: true}, def));
};
const io = window.IntersectionObserver ? new IntersectionObserver(es => es.forEach(e => {
  PANELS.forEach(p => { if (p.el === e.target) p.vis = e.isIntersecting; });
}), {rootMargin: "100px"}) : null;
function apiFor(p) {
  return p.api = p.api || {
    el: p.el, id: p.id, body: p.el.querySelector(".pnl-b") || p.el,
    motion: () => !!(ISB.fx && ISB.fx.motion()),
    onScreen: () => p.vis && TAB === p.tab && !document.hidden,
    canvas: sel => ISB.fx ? ISB.fx.canvas(typeof sel === "string" ? p.el.querySelector(sel) : sel) : null,
    tip: (html, x, y) => ISB.fx && ISB.fx.tip(html, x, y),
    invalidate: () => { p.lastKey = undefined; renderPanel(p, true); },
  };
}
function mount(p) {
  if (p.mounted) return;
  p.el = document.querySelector(`[data-panel="${p.id}"]`);
  if (!p.el) { p.mounted = true; p.missing = true; console.info("no container for panel " + p.id); return; }
  p.mounted = true;
  if (io) io.observe(p.el);
  if (p.mount) part(p.id + " mount", () => p.mount(p.el, apiFor(p)));
}
function dataFor(p) {
  return p.src === "crypto" ? store.crypto : p.src === "static" ? {} : store.D.stocks;
}
function renderPanel(p, force = false) {
  if (p.missing || !p.render) return;
  const D = dataFor(p);
  if (D == null && p.src !== "crypto") return;
  let k;
  try { k = p.key ? p.key(D) : undefined; } catch (e) { k = undefined; }
  if (!force && p.key && k === p.lastKey && !p.dirty) return;
  p.lastKey = k; p.dirty = false;
  part(p.id, () => p.render(p.el, D, apiFor(p)));
}
function renderTab(force = false) {
  PANELS.forEach(p => {
    if (p.tab !== TAB) { p.dirty = true; return; }
    mount(p);
    renderPanel(p, force);
  });
  if (ISB.flags.audit) auditBar();
}
ISB.rerender = id => PANELS.filter(p => p.id === id && p.mounted && p.tab === TAB).forEach(p => renderPanel(p, true));
ISB.panels = () => PANELS.map(p => ({id: p.id, tab: p.tab, mounted: p.mounted, missing: !!p.missing, vis: p.vis}));
ISB.visiblePanels = () => PANELS.filter(p => p.mounted && !p.missing && p.tab === TAB && p.vis && !document.hidden);

// ---------------------------------------------------------------- tabs
function showTab(name) {
  if (!TABS.includes(name)) name = "live";
  const prev = TAB;
  TAB = name;
  document.querySelectorAll(".tabs button[data-tab]").forEach(x => {
    const on = x.dataset.tab === name;
    x.classList.toggle("on", on);
    if (on) x.setAttribute("aria-current", "page"); else x.removeAttribute("aria-current");
  });
  for (const id of TABS) { const v = $(id); if (v) v.classList.toggle("hidden", id !== name); }
  PANELS.forEach(p => { if (p.mounted && !p.missing && p.tab !== name && p.hide) part(p.id + " hide", () => p.hide()); });
  if (name === "crypto") loadCrypto();
  renderTab();
  PANELS.forEach(p => { if (p.mounted && !p.missing && p.tab === name && p.show) part(p.id + " show", () => p.show()); });
  ISB.emit("tab", {tab: name, prev});
}
ISB.tabs = {list: TABS, show: showTab, current: () => TAB};
const TAB_Y = {};   // like an ios tab bar, every tab keeps its own scroll position
function goTab(name) {
  const cur = TAB;
  if (cur === name) return false;
  TAB_Y[cur] = scrollY;
  const v = $(cur); if (v) v.classList.add("seen");
  showTab(name);
  try { history.replaceState(null, "", location.pathname + location.search + (name === "live" ? "" : "#" + name)); } catch (e) {}
  window.scrollTo(0, TAB_Y[name] || 0);
  return true;
}
ISB.tabs.go = goTab;

// ---------------------------------------------------------------- polling: 15 s while the market is open, 2 min otherwise, paused in the background
let timer = 0;
function schedule() {
  clearTimeout(timer);
  timer = setTimeout(async () => { if (!document.hidden) { try { await loadLive(); } catch (e) {} } schedule(); },
                     marketOpenNow() ? 15000 : 120000);
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && Date.now() - store.lastFetch > 15000) { loadLive(); schedule(); }
  ISB.emit("visibility", !document.hidden);
});

// ---------------------------------------------------------------- ?audit: invariants from derive + no NaN anywhere in D
function hasNaN(x, depth = 0) {
  if (typeof x === "number") return Number.isNaN(x);
  if (!x || typeof x !== "object" || depth > 6 || x === store.stocks) return false;
  for (const k in x) { if (k !== "raw" && hasNaN(x[k], depth + 1)) return true; }
  return false;
}
function auditBar() {
  let bar = $("audit-bar");
  if (!bar) { bar = document.createElement("div"); bar.id = "audit-bar"; bar.className = "audit-bar"; bar.setAttribute("role", "status"); document.body.appendChild(bar); }
  const D = store.D.stocks, checks = (D && Array.isArray(D.audit) ? D.audit : []).slice();
  if (D) checks.push({name: "no NaN in D", ok: !hasNaN(D)});
  const bad = checks.filter(c => !c.ok), fx = ISB.fx && ISB.fx.counters ? ISB.fx.counters() : null;
  bar.classList.toggle("bad", bad.length > 0);
  bar.textContent = (bad.length ? "audit: " + bad.map(c => c.name + (c.detail ? ` (${c.detail})` : "")).join(" · ")
    : `audit ok · ${checks.length} checks`) + (fx ? ` · rAF ${fx.frames} · canvas allocs ${fx.allocs}` : "") + ` · build ${window.ISB_BUILD}`;
}
ISB.auditBar = auditBar;

// ---------------------------------------------------------------- boot (DOMContentLoaded fires after every deferred file ran)
function boot() {
  if (off.length && window.ISB_BUILD !== "dev") {
    let tried = null; try { tried = sessionStorage.getItem("isb.reload"); } catch (e) {}
    if (tried !== window.ISB_BUILD) {
      try { sessionStorage.setItem("isb.reload", window.ISB_BUILD); } catch (e) {}
      setStatus("updating…");
      location.reload();
      return;
    }
  }
  document.querySelectorAll(".tabs button[data-tab]").forEach(b => b.addEventListener("click", () => {
    if (!goTab(b.dataset.tab)) ISB.emit("tab:again", b.dataset.tab);
  }));
  addEventListener("keydown", e => {
    if (e.metaKey || e.ctrlKey || e.altKey || /input|textarea|select/i.test((document.activeElement || {}).tagName || "")) return;
    const i = "12345".indexOf(e.key);
    if (i >= 0 && TABS[i]) { const b = document.querySelector(`.tabs button[data-tab="${TABS[i]}"]`); if (b) b.click(); }
  });
  showTab(location.hash.slice(1) || "live");
  ISB.emit("boot");
  loadLive().then(() => {
    schedule();
    const c = navigator.connection, wifi = !c || (!c.saveData && !/cellular/.test(c.type || "") && !/(^|-)2g|3g/.test(c.effectiveType || ""));
    const idle = window.requestIdleCallback || (f => setTimeout(f, 1500));
    if (wifi) idle(() => loadUniverse());
  });
}
if (document.readyState === "complete") setTimeout(boot, 0); else document.addEventListener("DOMContentLoaded", boot);
})();
