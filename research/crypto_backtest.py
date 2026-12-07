"""round c1: can a crypto paper sleeve pass the same kind of gate as the stock bot?

paper money only. only public, unauthenticated GET requests for market data. no keys, no wallet, no orders.

  python research/crypto_backtest.py fetch coinbase
  python research/crypto_backtest.py fetch binance
  python research/crypto_backtest.py c1     # round c1 + cost check + research/crypto_backtest.json

it logs to research/c1.log by itself. full raw results go to research/results/crypto_c1.json (gitignored).
"""
import json
import math
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.request
from datetime import datetime, timezone

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache", "crypto")
RESULTS = os.path.join(ROOT, "research", "results")
LOGFILE = os.path.join(ROOT, "research", "c1.log")
CB = "https://api.exchange.coinbase.com"
BN = "https://data-api.binance.vision"
UA = "iyanstockbot-research"
GAP = 0.22          # seconds between requests to one host, so under 5/s

# stable / wrapped / staked / gold / fiat stuff, never traded
EXCLUDE = set("""USDT USDC DAI PYUSD GUSD EURC USD1 USDS PAX MUSD UST BUSD GYEN CBETH CBBTC WBTC LSETH MSOL JITOSOL
WSTETH RETH PAXG XAUT TUSD USDP FDUSD USDE RLUSD LUSD FRAX SUSD EURI AEUR USTC EUR GBP AUD BRL TRY RUB UAH NGN ZAR
PLN RON ARS JPY MXN COP CZK IDRT BIDR BKRW BVND WBETH BETH BNSOL STETH CBXRP CBDOGE CBLTC CBADA XSGD USDB SUSDE""".split())
# my hand list for the "no memecoins" variant (today's view, so a small look-ahead)
MEMES = set("DOGE SHIB PEPE BONK WIF FLOKI FARTCOIN PENGU TRUMP POPCAT MOG BRETT TURBO SPX PNUT MEME NEIRO GIGA BOME".split())

T_CB = ("2021-12-01", "2026-12-01")
T_BN = ("2018-01-01", "2026-12-01")
T_CB_1H = ("2024-12-01", "2026-12-01")    # breakout window, limited (see log)
T_BN_1H = ("2024-12-01", "2026-12-01")


def _stdout_is_log():
    # so "c1 > research/c1.log" doesn't write every line twice
    try:
        return os.path.samestat(os.fstat(sys.stdout.fileno()), os.stat(LOGFILE))
    except (OSError, ValueError, AttributeError):
        return False


def log(msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    if not _stdout_is_log():
        with open(LOGFILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def ts(s):
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_last, CALLS, _lock = {}, {"n": 0, "retry": 0, "err": 0}, threading.Lock()


def get(url, tries=7):
    """polite GET with backoff on 429/5xx."""
    host = url.split("/")[2]
    for k in range(tries):
        with _lock:     # one shared pace per host, even with threads
            wait = _last.get(host, 0) + GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            _last[host] = time.time()
            CALLS["n"] += 1
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                CALLS["retry"] += 1
                time.sleep(min(60, 2 * 2 ** k))
                continue
            CALLS["err"] += 1
            return {"_error": e.code, "_body": e.read()[:200].decode(errors="replace")}
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            CALLS["retry"] += 1
            time.sleep(min(60, 2 * 2 ** k))
    CALLS["err"] += 1
    return {"_error": "gave up"}


def cached(path, fn):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    out = fn()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(out, f)
    os.replace(path + ".tmp", path)
    return out


# ---------------------------------------------------------------- coinbase

def cb_candles(pid, gran, t0, t1, key=None):
    """rows [t, o, h, l, c, v] oldest first. walks backward so young pairs stop early."""
    def pull():
        rows, step, e, seen = {}, 300 * gran, t1, False
        while e > t0:
            s = max(t0, e - step)
            r = get(f"{CB}/products/{pid}/candles?granularity={gran}&start={iso(s)}&end={iso(e - gran)}")
            if isinstance(r, dict):
                return {"error": r, "rows": sorted(rows.values())}
            for t, lo, hi, op, cl, v in r:
                rows[int(t)] = [int(t), op, hi, lo, cl, v]
            if r:
                seen = True
            elif seen:
                break       # walked past the listing date
            e = s
        return {"rows": sorted(rows.values())}
    return cached(os.path.join(CACHE, f"cb_{gran}", (key or pid) + ".json"), pull)["rows"]


def cb_pairs():
    prods = cached(os.path.join(CACHE, "cb_products.json"), lambda: get(f"{CB}/products"))
    out = []
    for p in prods:
        if p.get("quote_currency") != "USD" or p.get("fx_stablecoin") or p["base_currency"] in EXCLUDE:
            continue
        out.append(p["id"])
    return sorted(out), {p["id"]: p.get("status") for p in prods}


# ---------------------------------------------------------------- binance (usdt treated as usd)

def bn_klines(sym, interval, t0, t1):
    sec = {"1d": 86400, "6h": 21600, "1h": 3600}[interval]

    def pull():
        rows, s = [], t0
        while s < t1:
            r = get(f"{BN}/api/v3/klines?symbol={sym}&interval={interval}&startTime={s * 1000}"
                    f"&endTime={(t1 - 1) * 1000}&limit=1000")
            if isinstance(r, dict):
                return {"error": r, "rows": rows}
            # quote volume (usdt) goes in the volume slot, close kept for reference
            rows += [[int(k[0]) // 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7])] for k in r]
            if len(r) < 1000:
                break
            s = rows[-1][0] + sec
        return {"rows": rows}
    return cached(os.path.join(CACHE, f"bn_{interval}", sym + ".json"), pull)["rows"]


def bn_pairs():
    info = cached(os.path.join(CACHE, "bn_exchangeinfo.json"),
                  lambda: {"symbols": [dict(symbol=s["symbol"], base=s["baseAsset"], quote=s["quoteAsset"],
                                            status=s["status"]) for s in get(f"{BN}/api/v3/exchangeInfo")["symbols"]]})
    syms = info["symbols"]
    bases = {s["base"] for s in syms if s["quote"] == "USDT"}
    out = []
    for s in syms:
        b = s["base"]
        if s["quote"] != "USDT" or b in EXCLUDE or not s["symbol"].isascii():
            continue
        # leveraged tokens (BTCUP, ETHDOWN, BNBBULL...), but keep JUP and friends
        if b in ("BULL", "BEAR") or (b.endswith(("UP", "DOWN")) and b.rsplit("UP", 1)[0].rsplit("DOWN", 1)[0] in bases
                                      and len(b) > 4) or (b.endswith(("BULL", "BEAR")) and b[:-4] in bases):
            continue
        out.append(s["symbol"])
    return sorted(out), {s["symbol"]: s["status"] for s in syms}


# ---------------------------------------------------------------- panels

def to_panel(rows_by_sym, sec, t0, t1):
    """dict of float arrays O/H/L/C/V on a regular grid (bar start times). zero volume = no trading = nan."""
    grid = np.arange(t0, t1, sec)
    syms = sorted(s for s, r in rows_by_sym.items() if r)
    P = {k: np.full((len(grid), len(syms)), np.nan, dtype=np.float64) for k in "OHLCV"}
    for j, s in enumerate(syms):
        a = np.array(rows_by_sym[s], dtype=np.float64)
        a = a[(a[:, 0] >= t0) & (a[:, 0] < t1) & (a[:, 5] > 0)]
        if not len(a):
            continue
        i = ((a[:, 0] - t0) // sec).astype(int)
        for k, col in zip("OHLCV", (1, 2, 3, 4, 5)):
            P[k][i, j] = a[:, col]
    return dict(t=grid, syms=syms, sec=sec, **P)


def daily_dv(P, dollar):
    """daily dollar volume from a daily panel. coinbase volume is in coins, binance's is already usdt."""
    return P["V"] * P["C"] if not dollar else P["V"]


def pit_top(D, dollar, n, min_dv=1e6, min_age=60):
    """point-in-time liquidity rank per day: 30-day median $ volume, 60+ traded days. returns (dv30, age, rank)."""
    dv = pd.DataFrame(daily_dv(D, dollar))
    traded = dv.notna()
    age = traded.cumsum().values
    dv30 = dv.fillna(0).rolling(30, min_periods=30).median().values
    ok = (age >= min_age) & (dv30 >= min_dv)
    score = np.where(ok, dv30, -1)
    rank = (-score).argsort(axis=1).argsort(axis=1) + 1
    rank = np.where(ok, rank, 9999)
    return dv30, age, rank


def need_spans(D, dollar, win, btc, t0, t_end):
    """6h bars are only needed around the time a coin could be in the top-30 universe (memes in or out).
    span = 200 days before its first top-30 day .. 120 days after its last. saved so the engine knows."""
    dv = pd.DataFrame(daily_dv(D, dollar))
    age = dv.notna().cumsum().values
    dv30 = dv.fillna(0).rolling(30, min_periods=30).median().values
    meme = np.array([base_of(x) in MEMES for x in D["syms"]])
    top = np.zeros(dv30.shape, bool)
    for out in (np.zeros(len(meme), bool), meme):
        ok = (age >= 60) & ~out[None, :] & np.isfinite(dv30) & (dv30 > 0)
        r = (-np.where(ok, dv30, -1.0)).argsort(axis=1, kind="stable").argsort(axis=1, kind="stable") + 1
        top |= ok & (r <= 30)
    w = (D["t"] >= ts(win[0]) - 86400) & (D["t"] < ts(win[1]))
    spans = {}
    for j in np.where(top[w].any(axis=0))[0]:
        d = D["t"][w][top[w][:, j]]
        spans[D["syms"][j]] = (int(max(t0, d.min() - 200 * 86400)), int(min(t_end, d.max() + 120 * 86400)))
    spans[btc] = (t0, t_end)
    with open(os.path.join(CACHE, f"spans_{'bn' if dollar else 'cb'}.json"), "w") as f:
        json.dump(spans, f)
    return spans


def ctx_spans(D, dollar, btc, win, pre=8, post=14):
    """per coin, the stretches of days it could pass the breakout context, padded (8 days before for the
    rolling windows, 14 after for open trades), merged."""
    dv30, age, rank = pit_top(D, dollar, 30, min_dv=2e6)
    Cf = pd.DataFrame(D["C"]).ffill().values
    sc = clenow(np.log(Cf), 30)
    b = pd.Series(Cf[:, D["syms"].index(btc)])
    on = (b > b.rolling(100, min_periods=100).mean()).values
    days = {}
    for r in np.where((D["t"] + 86400 >= ts(win[0]) - 86400) & (D["t"] < ts(win[1])))[0]:
        if not on[r]:
            continue
        idx = np.where((rank[r] <= 30) & np.isfinite(sc[r]))[0]
        for j in idx[np.argsort(-sc[r, idx])][:15]:
            days.setdefault(D["syms"][j], []).append(int(D["t"][r]) + 86400)
    out = {}
    for sym, ds_ in days.items():
        iv = []
        for d in sorted(ds_):
            a, b_ = d - pre * 86400, d + post * 86400
            if iv and a <= iv[-1][1]:
                iv[-1][1] = max(iv[-1][1], b_)
            else:
                iv.append([a, b_])
        out[sym] = [(max(a, ts(win[0]) - 9 * 86400), min(b_, ts(T_END))) for a, b_ in iv]
    return out


def ctx_syms(D, dollar, btc, win):
    """coins that are ever top 15 by 30-day trend inside the top-30 universe while btc is above its 100-day,
    on daily closes at 00 utc. only these can ever trigger the breakout sleeve."""
    dv30, age, rank = pit_top(D, dollar, 30, min_dv=2e6)
    Cf = pd.DataFrame(D["C"]).ffill().values
    sc = clenow(np.log(Cf), 30)
    b = pd.Series(Cf[:, D["syms"].index(btc)])
    on = (b > b.rolling(100, min_periods=100).mean()).values
    out = {btc}
    for r in np.where((D["t"] + 86400 >= ts(win[0]) - 86400) & (D["t"] < ts(win[1])))[0]:
        if not on[r]:
            continue
        idx = np.where((rank[r] <= 30) & np.isfinite(sc[r]))[0]
        out.update(D["syms"][j] for j in idx[np.argsort(-sc[r, idx])][:15])
    return sorted(out)


def fetch(src):
    t_end = ts("2026-12-02")
    if src == "coinbase":
        pairs, status = cb_pairs()
        log(f"coinbase: {len(pairs)} usd pairs after exclusions "
            f"({sum(status[p] != 'online' for p in pairs)} not online, incl. delisted)")
        t0 = ts("2021-05-15")
        daily = {}
        for i, p in enumerate(pairs):
            daily[p] = cb_candles(p, 86400, t0, t_end)
            if i % 50 == 0:
                log(f"  cb daily {i}/{len(pairs)} calls={CALLS}")
        D = to_panel(daily, 86400, t0, t_end)
        spans = need_spans(D, False, T_CB, "BTC-USD", t0, t_end)
        log(f"coinbase: {len(spans)} pairs were ever in the point-in-time top 30 ({T_CB[0]}..{T_CB[1]}), "
            f"fetching 6h bars only from 200 days before their first top-30 day to 120 days after their last "
            f"(~{sum((b - a) // (300 * 21600) + 1 for a, b in spans.values())} calls)")
        for i, (p, (a, b)) in enumerate(sorted(spans.items())):
            cb_candles(p, 21600, a, b)
            if i % 20 == 0:
                log(f"  cb 6h {i}/{len(spans)} calls={CALLS}")
        cs = ctx_spans(D, False, "BTC-USD", T_CB_1H)
        n_calls = sum((b - a) // (300 * 3600) + 1 for v in cs.values() for a, b in v)
        log(f"coinbase: {len(cs)} pairs could ever pass the breakout context in {T_CB_1H} (top 15 by trend inside the "
            f"top 30, btc above its 100-day); fetching 1h bars only for those stretches (+8d before, +14d after), "
            f"~{n_calls} calls")
        for i, (p, iv) in enumerate(sorted(cs.items())):
            for a, b in iv:
                cb_candles(p, 3600, a, b, key=f"{p}__{a}")
            if i % 10 == 0:
                log(f"  cb 1h {i}/{len(cs)} calls={CALLS}")
    else:
        pairs, status = bn_pairs()
        log(f"binance: {len(pairs)} usdt pairs after exclusions ({sum(status[p] != 'TRADING' for p in pairs)} not trading)")
        t0 = ts("2017-07-01")
        # binance answers slowly, so a few threads share the same 5/s pace
        with ThreadPoolExecutor(5) as ex:
            daily = dict(zip(pairs, ex.map(lambda p: bn_klines(p, "1d", t0, t_end), pairs)))
        log(f"  bn daily done calls={CALLS}")
        D = to_panel(daily, 86400, t0, t_end)
        spans = need_spans(D, True, T_BN, "BTCUSDT", t0, t_end)
        log(f"binance: {len(spans)} pairs ever in the point-in-time top 30 ({T_BN[0]}..{T_BN[1]}), fetching 6h bars "
            f"for their spans")
        with ThreadPoolExecutor(5) as ex:
            list(ex.map(lambda kv: bn_klines(kv[0], "6h", kv[1][0], kv[1][1]), sorted(spans.items())))
        log(f"  bn 6h done calls={CALLS}")
        ever30 = ctx_syms(D, True, "BTCUSDT", T_BN_1H)
        log(f"binance: {len(ever30)} pairs could ever pass the breakout context in {T_BN_1H}, fetching 1h bars")
        t1h = ts(T_BN_1H[0]) - 40 * 86400
        with ThreadPoolExecutor(5) as ex:
            list(ex.map(lambda p: bn_klines(p, "1h", t1h, t_end), ever30))
        log(f"  bn 1h done calls={CALLS}")
    log(f"fetch {src} done, calls={CALLS}")



# ---------------------------------------------------------------- datasets for the backtest

DSETS = {
    "cb_5y": dict(d1="cb_86400", h6="cb_21600", h1="cb_3600", t0="2021-05-15", dollar=False, btc="BTC-USD",
                  win=T_CB, win1h=T_CB_1H),
    "bn_9y": dict(d1="bn_1d", h6="bn_6h", h1="bn_1h", t0="2017-07-01", dollar=True, btc="BTCUSDT",
                  win=T_BN, win1h=T_BN_1H),
}
T_END = "2026-12-02"
START = 2500.0
LIMITS = [
    "The core sleeve runs on 6h bars (1h history for every coin was too many calls). Daily decisions are made at "
    "00/06/12/18 UTC, and stops are checked on 6h lows and filled at min(stop, open) minus slippage.",
    "Core timings: 4 decision hours (00/06/12/18 UTC) x 5 rebalance weekdays (Mon/Tue/Wed/Fri/Sun) = 20. The live "
    "setting (00 UTC, Wed) is one of them.",
    "6h bars were fetched only for coins that were ever in the point-in-time top 30 (from 200 days before to 120 days "
    "after), so the universe-50 variant was dropped.",
    "The breakout sleeve uses 1h bars for 2024-12-01..2026-12-01 only. On Coinbase they were fetched only for coins "
    "that could pass its context (top 15 by trend inside the top 30, BTC above its 100-day). Its 20 timings are 20 "
    "start dates one week apart.",
    "Binance USDT pairs are treated as USD and priced with Coinbase's fees.",
    "Delisted pairs are included while they traded, but Coinbase/Binance listing choices are a filter of their own.",
    "The no-memecoins list is today's view (a small look-ahead).",
    "Fees are an assumption (0.6% taker; not checkable through a public API). Slippage is 2x the fitted book-walk "
    "model, with a 0.05% floor. Idle cash earns 0%.",
]
DROPPED = {"univ50": "needs 6h bars for coins outside the top 30, which were not fetched"}


def base_of(sym):
    return sym.split("-")[0] if "-" in sym else sym[:-4]


def load_dir(d):
    out, path = {}, os.path.join(CACHE, d)
    for f in os.listdir(path):
        if f.endswith(".json"):
            with open(os.path.join(path, f)) as fh:
                out.setdefault(f[:-5].split("__")[0], []).extend(json.load(fh)["rows"])
    return {k: sorted({r[0]: r for r in v}.values()) for k, v in out.items()}


def raw_panels(name):
    c = DSETS[name]
    t0, t1 = ts(c["t0"]), ts(T_END)
    return to_panel(load_dir(c["d1"]), 86400, t0, t1), to_panel(load_dir(c["h6"]), 21600, t0, t1)


def gap_of(C):
    """bars since the last real trade."""
    n = np.arange(len(C))[:, None]
    last = np.maximum.accumulate(np.where(np.isfinite(C), n, -1), axis=0)
    return np.where(last < 0, 10 ** 6, n - last)


def build(name, D, S):
    """everything the engine needs, all point-in-time."""
    c = DSETS[name]
    dvf = pd.DataFrame(daily_dv(D, c["dollar"]))
    age = dvf.notna().cumsum().values
    dv30 = dvf.fillna(0).rolling(30, min_periods=30).median().values
    dvm30 = dvf.fillna(0).rolling(30, min_periods=30).mean().values
    meme = np.array([base_of(x) in MEMES for x in D["syms"]])

    def ranks(out):
        ok = (age >= 60) & ~out[None, :] & np.isfinite(dv30) & (dv30 > 0)
        sc = np.where(ok, dv30, -1.0)
        r = (-sc).argsort(axis=1, kind="stable").argsort(axis=1, kind="stable") + 1
        return np.where(ok, r, 9999)
    rk, rk_nm = ranks(np.zeros(len(meme), bool)), ranks(meme)
    di = {x: j for j, x in enumerate(D["syms"])}
    col = [di[x] for x in S["syms"]]
    # 6h bars were only fetched around each coin's top-30 time, so "data ended" at a span end isn't a delisting
    sp_path = os.path.join(CACHE, f"spans_{'bn' if c['dollar'] else 'cb'}.json")
    spans = json.load(open(sp_path)) if os.path.exists(sp_path) else {}
    lastbar = np.array([S["t"][np.where(np.isfinite(S["C"][:, j]))[0][-1]] if np.isfinite(S["C"][:, j]).any() else 0
                        for j in range(len(S["syms"]))])
    span_end = np.array([spans[x][1] if x in spans else S["t"][-1] for x in S["syms"]], dtype=float)
    span_end = np.where(lastbar > span_end + 86400, S["t"][-1], span_end)
    return dict(name=name, t6=S["t"], syms=S["syms"], O=S["O"], H=S["H"], L=S["L"], C=S["C"], span_end=span_end,
                Cf=pd.DataFrame(S["C"]).ffill().values, gap=gap_of(S["C"]), dt=D["t"],
                dv30=dv30[:, col], dvm30=dvm30[:, col], rank=rk[:, col], rank_nm=rk_nm[:, col], btc=S["syms"].index(c["btc"]),
                win=c["win"], _c={})


# ---------------------------------------------------------------- indicators (daily bars ending at hour h, from 6h bars)

def ib(ds, h):
    key = ("base", h)
    if key not in ds["_c"]:
        t6 = ds["t6"]
        ih = np.where(((t6 + 21600) % 86400) == h * 3600)[0]
        T = t6[ih] + 21600
        Ch = ds["Cf"][ih]
        lp = np.log(Ch)
        R = np.vstack([np.full((1, Ch.shape[1]), np.nan), np.diff(lp, axis=0)])
        ds["_c"][key] = dict(ih=ih, T=T, Ch=Ch, lp=lp, R=R, okt=ds["gap"][ih] < 4,
                             vol30=pd.DataFrame(R).rolling(30, min_periods=25).std().values * math.sqrt(365),
                             urow=np.searchsorted(ds["dt"] + 86400, T, side="right") - 1,
                             wday=((T // 86400) + 3) % 7)
    return ds["_c"][key]


def score_arr(ds, h, kind, L):
    key = ("score", h, kind, L)
    if key not in ds["_c"]:
        lp = ib(ds, h)["lp"]
        if kind == "ret":
            out = np.exp(lp - pd.DataFrame(lp).shift(L).values) - 1
        else:
            out = clenow(lp, L)
        ds["_c"][key] = out
    return ds["_c"][key]


def clenow(lp, L):
    """annualized slope of log price x r^2, rolling least squares over L days."""
    y = pd.DataFrame(lp)
    i = np.arange(len(lp), dtype=float)[:, None]
    sy = y.rolling(L, min_periods=L).sum().values
    sy2 = (y ** 2).rolling(L, min_periods=L).sum().values
    siy = (y * i).rolling(L, min_periods=L).sum().values
    first = i - L + 1
    sxy = siy - first * sy
    sx, sx2 = L * (L - 1) / 2, (L - 1) * L * (2 * L - 1) / 6
    slope = (L * sxy - sx * sy) / (L * sx2 - sx ** 2)
    vx = sx2 / L - (sx / L) ** 2
    vy = sy2 / L - (sy / L) ** 2
    with np.errstate(divide="ignore", invalid="ignore"):
        r2 = np.clip(slope ** 2 * vx / vy, 0, 1)
    return (np.exp(slope * 365) - 1) * r2


def ma_arr(ds, h, m):
    key = ("ma", h, m)
    if key not in ds["_c"]:
        ds["_c"][key] = pd.DataFrame(ib(ds, h)["Ch"]).rolling(m, min_periods=m).mean().values
    return ds["_c"][key]


def jump_ok(ds, h, mx):
    key = ("jump", h, mx)
    if key not in ds["_c"]:
        Ch = pd.DataFrame(ib(ds, h)["Ch"])
        ds["_c"][key] = ((Ch / Ch.shift(1) - 1).rolling(30, min_periods=1).max() <= mx).values
    return ds["_c"][key]


def regime_arr(ds, h, kind, n):
    key = ("reg", h, kind, n)
    if key not in ds["_c"]:
        b = pd.Series(ib(ds, h)["Ch"][:, ds["btc"]])
        if kind == "none":
            out = np.ones(len(b), bool)
        elif kind == "ret30":
            out = (b / b.shift(30) > 1).values
        else:
            out = (b > b.rolling(n, min_periods=n).mean()).values
        ds["_c"][key] = out
    return ds["_c"][key]


# ---------------------------------------------------------------- costs and stats

def slip(dv, usd, mult):
    """2x the fitted book-walk model (dv in $M, order in $k, result in %), floor 0.05%."""
    m = dv / 1e6 if (dv == dv and dv > 0) else 1.0
    return max(0.0005, mult * (0.58 / math.sqrt(m) + 0.15 * (usd / 1e3) / m) / 100)


def cstats(T, v):
    T, v = np.asarray(T, float), np.asarray(v, float)
    yr = 365.25 * 86400
    yrs = (T[-1] - T[0]) / yr
    r = v[1:] / v[:-1] - 1
    m = int(np.searchsorted(T, (T[0] + T[-1]) / 2))
    mon = pd.Series(v, index=pd.to_datetime(T, unit="s")).resample("ME").last()
    mr = (mon / mon.shift(1).fillna(v[0]) - 1).values
    return dict(cagr=(v[-1] / v[0]) ** (1 / yrs) - 1, maxdd=float((v / np.maximum.accumulate(v) - 1).min()),
                sharpe=float(r.mean() / r.std() * math.sqrt(365)) if r.std() > 0 else 0.0,
                h1=(v[m] / v[0]) ** (yr / (T[m] - T[0])) - 1, h2=(v[-1] / v[m]) ** (yr / (T[-1] - T[m])) - 1,
                up_months=float((mr > 0).mean()), worst_month=float(mr.min()), final=float(v[-1]))


# ---------------------------------------------------------------- core trend sleeve

BASE = dict(universe="top", universe_n=30, min_dv=2e6, memes=True, regime="ma", btc_ma=100, lookback=30,
            score="clenow", coin_ma=20, max_jump=0.60, n=3, keep_mult=2, weight="invvol", cap=0.40,
            sizing="vt", vol_target=0.50, gross=1.0, every=7, band=0.10, trail=0.20, cooldown=14,
            sell_all_off=False, refill=False, slip_mult=2.0)

BENCH = {
    "btc_hold": dict(BASE, universe="btc", n=1, keep_mult=1, weight="equal", cap=1.0, sizing="fixed", gross=1.0,
                     regime="none", coin_ma=None, max_jump=None, trail=None, every=10 ** 6, sell_all_off=True),
    "btc_ma100": dict(BASE, universe="btc", n=1, keep_mult=1, weight="equal", cap=1.0, sizing="fixed", gross=1.0,
                      regime="ma", btc_ma=100, coin_ma=None, max_jump=None, trail=None, every=1, sell_all_off=True),
    "btc_ma200": dict(BASE, universe="btc", n=1, keep_mult=1, weight="equal", cap=1.0, sizing="fixed", gross=1.0,
                      regime="ma", btc_ma=200, coin_ma=None, max_jump=None, trail=None, every=1, sell_all_off=True),
    "ew10_monthly": dict(BASE, score="liq", n=10, keep_mult=1, weight="equal", cap=1.0, sizing="fixed", gross=1.0,
                         regime="none", coin_ma=None, max_jump=None, trail=None, every=28),
}


def core_run(ds, p, h, wd, fee, win, want=False, tl=None):
    """one timing of the core sleeve on 6h bars. decide at the close of the daily bar ending at hour h,
    fill at the next 6h bar's open. stops intrabar on 6h lows."""
    X = ib(ds, h)
    ih, T, Ch, okt, urow, wday, vol30, R = (X[k] for k in ("ih", "T", "Ch", "okt", "urow", "wday", "vol30", "R"))
    O, H, L, Cf, gap, dv30 = ds["O"], ds["H"], ds["L"], ds["Cf"], ds["gap"], ds["dv30"]
    nS, btc = len(ds["syms"]), ds["btc"]
    ks = np.where((T >= ts(win[0])) & (T < ts(win[1])))[0]
    k0, k1 = int(ks[0]), int(ks[-1])
    sc = score_arr(ds, h, p["score"], p["lookback"]) if p["score"] != "liq" else None
    ma = ma_arr(ds, h, p["coin_ma"]) if p["coin_ma"] else None
    jok = jump_ok(ds, h, p["max_jump"]) if p["max_jump"] else None
    reg = regime_arr(ds, h, p["regime"], p["btc_ma"])
    rk = ds["rank"] if p["memes"] else ds["rank_nm"]
    first = k0 if (wd is None or p["every"] == 1) else next(k for k in range(k0, k1 + 1) if wday[k] == wd)
    reb = set(range(first, k1 + 1, p["every"]))
    dec = {int(ih[k]): k for k in range(k0, k1 + 1)}
    cash, pos, pend, cool = START, {}, [], {}
    cT, cV, expo, closed = [], [], [], []
    fees, ntr, emptied, kd, r_now, span_exits = 0.0, 0, False, k0, urow[k0], 0
    sm, t6 = p["slip_mult"], ds["t6"]

    def close_out(j, px, why):
        nonlocal cash, fees, ntr, emptied, pend
        P = pos.pop(j)
        s = slip(dv30[r_now, j], P["q"] * px, sm)
        g = P["q"] * px * (1 - s)
        f = g * fee
        cash += g - f
        fees += f
        ntr += 1
        closed.append((P["out"] + g - f) / P["inn"] - 1)
        if tl is not None:
            tl.append((int(t6[i]), "sell", ds["syms"][j], px, g, why, closed[-1]))
        emptied = True
        pend = [o for o in pend if o[1] != j]
        if why == "stop":
            cool[j] = kd + p["cooldown"]

    for i in range(int(ih[k0]), int(ih[k1]) + 1):
        if pend:
            left, buys = [], []
            for o in pend:
                side, j, amt, tries = o
                px = O[i, j]
                if not np.isfinite(px):
                    if side == "sell" or tries < 4:
                        left.append((side, j, amt, tries + 1))
                    continue
                if side == "buy":
                    buys.append(o)
                    continue
                P = pos.get(j)
                if P is None:
                    continue
                if amt >= P["q"]:
                    pend_keep = pend
                    close_out(j, px, "sell")
                    pend = pend_keep
                    continue
                s = slip(dv30[r_now, j], amt * px, sm)
                g = amt * px * (1 - s)
                f = g * fee
                cash += g - f
                fees += f
                ntr += 1
                P["q"] -= amt
                P["out"] += g - f
                if tl is not None:
                    tl.append((int(t6[i]), "trim", ds["syms"][j], px, g, "", None))
            want_usd = sum(b[2] for b in buys)
            scale = min(1.0, cash / want_usd) if want_usd > 0 else 0.0
            for side, j, amt, tries in buys:
                D = amt * scale
                if D < 10:
                    continue
                px = O[i, j]
                notional = D / (1 + fee)
                s = slip(dv30[r_now, j], notional, sm)
                q = notional / (px * (1 + s))
                cash -= D
                fees += notional * fee
                ntr += 1
                if tl is not None:
                    tl.append((int(t6[i]), "add" if j in pos else "buy", ds["syms"][j], px, D, "", None))
                if j in pos:
                    pos[j]["q"] += q
                    pos[j]["inn"] += D
                else:
                    pos[j] = dict(q=q, hi=px, inn=D, out=0.0)
            assert cash > -1e-6, "cash went negative"
            pend = left
        if pos:
            for j in list(pos):
                P = pos[j]
                if p["trail"]:
                    lv = P["hi"] * (1 - p["trail"])
                    lo = L[i, j]
                    if np.isfinite(lo) and lo <= lv:
                        op = O[i, j]
                        close_out(j, min(lv, op) if np.isfinite(op) else lv, "stop")
                        continue
                hh = H[i, j]
                if np.isfinite(hh) and hh > P["hi"]:
                    P["hi"] = hh
        k = dec.get(i)
        if k is None:
            continue
        kd, r_now = k, urow[k]
        val = sum(P["q"] * Cf[i, j] for j, P in pos.items())
        eq = cash + val
        cT.append(T[k])
        cV.append(eq)
        expo.append(val / eq)
        if k == k1:
            break
        for j in list(pos):
            if gap[i, j] >= 12:          # no trades for 3 days: delisted/halted, out at last close minus 10%
                ended = t6[i - gap[i, j]] >= ds["span_end"][j] - 2 * 21600
                span_exits += ended
                close_out(j, Cf[i, j] * (1.0 if ended else 0.9), "delist")
        on = bool(reg[k])
        sells = set()
        if ma is not None:
            for j in pos:
                if Ch[k, j] < ma[k, j]:
                    sells.add(j)
        if p["sell_all_off"] and not on:
            sells.update(pos)
        if sells:
            emptied = True
        is_reb = k in reb
        refill = p["refill"] and emptied and not is_reb and on
        orders = []
        if is_reb or refill:
            if p["universe"] == "btc":
                mem = np.zeros(nS, bool)
                mem[btc] = True
                s_k = np.ones(nS)
            else:
                r = urow[k]
                mem = (rk[r] <= p["universe_n"]) & (dv30[r] >= p["min_dv"])
                s_k = sc[k] if sc is not None else -rk[r].astype(float)
            held = [j for j in pos if j not in sells]
            cand = mem.copy()
            cand[held] = True
            order = np.where(cand & np.isfinite(s_k))[0]
            order = order[np.argsort(-s_k[order], kind="stable")]
            rank = {int(j): n_ + 1 for n_, j in enumerate(order)}
            n = p["n"]
            keep = held if refill else [j for j in held if rank.get(j, 10 ** 9) <= p["keep_mult"] * n]
            new = []
            if on:
                elig = mem & np.isfinite(s_k) & okt[k] & (np.nan_to_num(vol30[k]) > 0)
                if ma is not None:
                    elig &= Ch[k] > ma[k]
                if jok is not None:
                    elig &= jok[k]
                for j in order:
                    if len(keep) + len(new) >= n:
                        break
                    j = int(j)
                    if elig[j] and j not in pos and cool.get(j, -1) < k:
                        new.append(j)
            S = keep + new
            tgt = {}
            if S:
                if p["weight"] == "invvol":
                    v = vol30[k, S]
                    v = np.where(np.isfinite(v) & (v > 0), v, 1.0)
                    w = (1 / v) / (1 / v).sum()
                else:
                    w = np.full(len(S), 1 / len(S))
                w = np.minimum(w, p["cap"])
                if p["sizing"] == "vt":
                    Rw = np.nan_to_num(R[max(0, k - 29):k + 1][:, S])
                    cov = np.atleast_2d(np.cov(Rw, rowvar=False)) * 365
                    pv = math.sqrt(max(float(w @ cov @ w), 1e-12))
                    g = min(p["gross"], p["vol_target"] / pv)
                else:
                    g = p["gross"]
                tgt = dict(zip(S, eq * w * g))
            if not refill:
                for j in held:
                    if j not in tgt:
                        sells.add(j)
                for j in keep:
                    cur, t_ = pos[j]["q"] * Cf[i, j], tgt[j]
                    if abs(cur - t_) > p["band"] * t_:
                        if t_ < cur:
                            orders.append(("sell", j, (cur - t_) / Cf[i, j], 0))
                        elif on:
                            orders.append(("buy", j, t_ - cur, 0))
            for j in new:
                orders.append(("buy", j, tgt[j], 0))
            if is_reb or len(S) >= n:
                emptied = False
        pend = [o for o in pend if o[1] not in sells] + [("sell", j, np.inf, 0) for j in sells] + orders
    st = cstats(cT, cV)
    wins = [x for x in closed if x > 0]
    loss = [x for x in closed if x <= 0]
    st.update(trades=ntr, fees_paid=fees, avg_expo=float(np.mean(expo)), cash_pct=float(np.mean(np.array(expo) < 1e-9)),
              span_exits=int(span_exits),
              closed=len(closed), win_rate=len(wins) / len(closed) if closed else None,
              avg_win=float(np.mean(wins)) if wins else None, avg_loss=float(np.mean(loss)) if loss else None)
    if want:
        st["curve"] = [(int(a), round(float(b), 2)) for a, b in zip(cT, cV)]
    return st


# ---------------------------------------------------------------- breakout sleeve (1h bars)

BO = dict(surge=2.0, win=24, risk=0.01, atr=2.0, target=3.0, trail_atr=3.0, fade=0.40, time_h=72, max_open=3,
          cap=0.25, slip_mult=2.0)


def build_1h(name, ds, P1):
    """1h arrays + daily context (core top 15 by trend, btc regime) from the 6h dataset at 00 utc."""
    c = DSETS[name]
    t = P1["t"]
    C = P1["C"]
    Vd = np.nan_to_num(P1["V"] if c["dollar"] else P1["V"] * C)
    Vf = pd.DataFrame(Vd)
    vol24 = Vf.rolling(24, min_periods=24).sum().values
    col = [ds["syms"].index(x) for x in P1["syms"]]
    drow = np.searchsorted(ds["dt"] + 86400, t + 3600, side="right") - 1
    avg30 = ds["dvm30"][drow][:, col]          # 30-day daily average $ volume, last 30 completed utc days
    i6 = np.clip((t - ds["t6"][0]) // 21600, 0, len(ds["t6"]) - 1)
    alive = ds["gap"][i6][:, col] < 12         # still trading on the 6h bars (so a 1h hole isn't a delisting)
    with np.errstate(divide="ignore", invalid="ignore"):
        surge = vol24 / avg30
    Hd, Cd = pd.DataFrame(P1["H"]), pd.DataFrame(C)
    ph = {w: Hd.rolling(w, min_periods=w // 2).max().shift(1).values for w in (24, 72)}
    r1 = (Cd / Cd.shift(1) - 1).rolling(168, min_periods=1).max().values
    r24 = (Cd / Cd.shift(24) - 1).rolling(168, min_periods=1).max().values
    guard = (np.nan_to_num(r1) <= 0.25) & (np.nan_to_num(r24) <= 0.60)
    pc = Cd.shift(1).values
    with np.errstate(invalid="ignore"):
        tr = np.fmax(np.fmax(P1["H"] - P1["L"], np.abs(P1["H"] - pc)), np.abs(P1["L"] - pc))
    atr = pd.DataFrame(tr).rolling(24, min_periods=20).mean().values
    # daily context at 00 utc (known once that daily bar closes)
    X = ib(ds, 0)
    sc = score_arr(ds, 0, "clenow", 30)
    reg = regime_arr(ds, 0, "ma", 100)
    top15 = np.zeros_like(sc, dtype=bool)
    for k in range(len(X["T"])):
        r = X["urow"][k]
        if r < 0:
            continue
        mem = (ds["rank"][r] <= 30) & (ds["dv30"][r] >= 2e6) & np.isfinite(sc[k])
        idx = np.where(mem)[0]
        top15[k, idx[np.argsort(-sc[k, idx], kind="stable")][:15]] = True
    kx = np.searchsorted(X["T"], t + 3600, side="right") - 1
    ok = kx >= 0
    ctx = np.zeros((len(t), len(col)), bool)
    ctx[ok] = top15[kx[ok]][:, col]
    regh = np.zeros(len(t), bool)
    regh[ok] = reg[kx[ok]]
    base = ctx & regh[:, None] & guard & (Vd > 0)
    return dict(name=name, t=t, syms=P1["syms"], O=P1["O"], H=P1["H"], L=P1["L"], C=C, Cf=Cd.ffill().values,
                Vd=Vd, surge=surge, ph24=ph[24], ph72=ph[72], atr=atr, avg30=avg30, base=base, reg=regh, alive=alive,
                gap=gap_of(C), win=c["win1h"], _c={})


def bo_trig(B, s, w):
    key = (s, w)
    if key not in B["_c"]:
        with np.errstate(invalid="ignore"):
            B["_c"][key] = B["base"] & (np.nan_to_num(B["surge"]) >= s) & (B["C"] > B["ph%d" % w])
    return B["_c"][key]


def bo_run(B, p, t_start, t_end, fee, want=False):
    """breakout sleeve: trigger on a 1h close, fill next 1h open, stops/targets intrabar."""
    t, O, H, L, C, Cf, Vd, atr, avg30, gap = (B[k] for k in ("t", "O", "H", "L", "C", "Cf", "Vd", "atr", "avg30", "gap"))
    trig = bo_trig(B, p["surge"], p["win"])
    i0, i1 = int(np.searchsorted(t, t_start)), int(np.searchsorted(t, t_end))
    trows = np.where(trig[i0:i1].any(axis=1))[0] + i0
    marks = np.where(((t[i0:i1] + 3600) % 86400) == 0)[0] + i0
    mpos = {int(m): n for n, m in enumerate(marks)}
    eqm = np.full(len(marks), np.nan)
    cash, pos, pin, pout = START, {}, [], set()
    fees, ntr, closed, sm = 0.0, 0, [], p["slip_mult"]

    def exit_(j, px):
        nonlocal cash, fees, ntr
        P = pos.pop(j)
        s = slip(avg30[i, j], P["q"] * px, sm)
        g = P["q"] * px * (1 - s)
        f = g * fee
        cash += g - f
        fees += f
        ntr += 1
        closed.append((g - f) / P["inn"] - 1)
        pout.discard(j)

    i = i0
    while i < i1:
        if not pos and not pin and not pout:
            nx = int(np.searchsorted(trows, i))
            stop_at = int(trows[nx]) if nx < len(trows) else i1
            a, b = np.searchsorted(marks, i), np.searchsorted(marks, stop_at)
            eqm[a:b] = cash
            if stop_at >= i1:
                break
            i = stop_at
        if pout:
            for j in list(pout):
                if np.isfinite(O[i, j]):
                    exit_(j, O[i, j])
        if pin:
            for j, sb in pin:
                px = O[i, j]
                if len(pos) >= p["max_open"] or j in pos or not np.isfinite(px):
                    continue
                eq = cash + sum(P["q"] * Cf[i - 1, jj] for jj, P in pos.items())
                a_ = atr[sb, j]
                stop = max(L[sb, j], px - p["atr"] * a_) if np.isfinite(a_) else L[sb, j]
                if not px > stop:
                    continue
                Rr = px - stop
                usd = min(p["risk"] * eq * px / Rr, p["cap"] * eq, cash)
                if usd < 10:
                    continue
                notional = usd / (1 + fee)
                s = slip(avg30[sb, j], notional, sm)
                cash -= usd
                fees += notional * fee
                ntr += 1
                pos[j] = dict(q=notional / (px * (1 + s)), entry=px, R=Rr, stop=stop, hh=px, atr=a_, bvol=Vd[sb, j],
                              i_in=i, inn=usd)
            pin = []
        for j in list(pos):
            P = pos[j]
            lv = max(P["stop"], P["hh"] - p["trail_atr"] * P["atr"]) if (p["trail_atr"] and np.isfinite(P["atr"])) else P["stop"]
            lo, hi_, op = L[i, j], H[i, j], O[i, j]
            if np.isfinite(lo) and lo <= lv:
                exit_(j, min(lv, op) if np.isfinite(op) else lv)
                continue
            if p["target"]:
                tg = P["entry"] + p["target"] * P["R"]
                if np.isfinite(hi_) and hi_ >= tg:
                    exit_(j, max(tg, op) if np.isfinite(op) else tg)
                    continue
            if np.isfinite(hi_) and hi_ > P["hh"]:
                P["hh"] = hi_
            c = C[i, j]
            if not np.isfinite(c):
                if gap[i, j] >= 72:
                    exit_(j, Cf[i, j] * (1.0 if B["alive"][i, j] else 0.9))
                continue
            upR = (c - P["entry"]) / P["R"]
            if (p["fade"] and Vd[i, j] < p["fade"] * P["bvol"] and upR < 1) or \
               (p["time_h"] and i - P["i_in"] + 1 >= p["time_h"] and upR < 1) or not B["reg"][i]:
                pout.add(j)
        if trig[i].any():
            slots = p["max_open"] - len(pos)
            js = [int(j) for j in np.where(trig[i])[0] if j not in pos]
            js.sort(key=lambda j: -B["surge"][i, j])
            pin = [(j, i) for j in js[:max(0, slots)]]
        m = mpos.get(i)
        if m is not None:
            eqm[m] = cash + sum(P["q"] * Cf[i, j] for j, P in pos.items())
        i += 1
    eqm = pd.Series(eqm).ffill().fillna(START).values
    st = cstats(t[marks] + 3600, eqm)
    wins = [x for x in closed if x > 0]
    loss = [x for x in closed if x <= 0]
    st.update(trades=ntr, fees_paid=fees, closed=len(closed), win_rate=len(wins) / len(closed) if closed else None,
              avg_win=float(np.mean(wins)) if wins else None, avg_loss=float(np.mean(loss)) if loss else None)
    if want:
        st["curve"] = [(int(a), round(float(b), 2)) for a, b in zip(t[marks] + 3600, eqm)]
    return st


# ---------------------------------------------------------------- round c1

TIMINGS = [(h, wd) for h in (0, 6, 12, 18) for wd in (0, 1, 2, 4, 6)]   # 4 decision hours x 5 rebalance weekdays
WDN = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}


def V(**kw):
    return dict(BASE, **kw)


VARIANTS = {
    "now": V(), "lb14": V(lookback=14), "lb60": V(lookback=60), "lb90": V(lookback=90), "ret_score": V(score="ret"),
    "n1": V(n=1), "n2": V(n=2), "n5": V(n=5), "n8": V(n=8),
    "regime_none": V(regime="none"), "regime_ma50": V(btc_ma=50), "regime_ma200": V(btc_ma=200),
    "regime_btc30": V(regime="ret30"), "sell_all_off": V(sell_all_off=True),
    "fixed05": V(sizing="fixed", gross=0.5), "fixed10": V(sizing="fixed", gross=1.0), "vt40": V(vol_target=0.40),
    "vt60": V(vol_target=0.60), "trail15": V(trail=0.15), "trail30": V(trail=0.30), "trail_none": V(trail=None),
    "reb3": V(every=3), "reb14": V(every=14), "refill": V(refill=True), "mindv1m": V(min_dv=1e6),
    "mindv5m": V(min_dv=5e6), "univ15": V(universe_n=15), "jump40": V(max_jump=0.40), "jump_none": V(max_jump=None),
    "no_memes": V(memes=False), "ma10": V(coin_ma=10), "ma50": V(coin_ma=50),
}
AXES = [["lb14", "now", "lb60", "lb90"], ["n1", "n2", "now", "n5", "n8"], ["regime_ma50", "now", "regime_ma200"],
        ["fixed05", "vt40", "now", "vt60", "fixed10"], ["trail15", "now", "trail30", "trail_none"],
        ["reb3", "now", "reb14"], ["mindv1m", "now", "mindv5m"], ["univ15", "now"], ["jump40", "now", "jump_none"],
        ["ma10", "now", "ma50"]]
TOGGLES = ["ret_score", "regime_none", "regime_btc30", "sell_all_off", "refill", "no_memes"]
BOV = {"bo_base": dict(BO), "bo_s3": dict(BO, surge=3.0), "bo_w72": dict(BO, win=72),
       "bo_s3_w72": dict(BO, surge=3.0, win=72), "bo_notarget": dict(BO, target=None), "bo_2r": dict(BO, target=2.0),
       "bo_nofade": dict(BO, fade=None), "bo_48h": dict(BO, time_h=48)}
BO_AXES = [["bo_base", "bo_s3"], ["bo_base", "bo_w72"], ["bo_s3", "bo_s3_w72"], ["bo_w72", "bo_s3_w72"],
           ["bo_2r", "bo_base", "bo_notarget"], ["bo_48h", "bo_base"]]
BO_TOGGLES = ["bo_nofade"]
FEES = (0.004, 0.006, 0.008)     # selection at 0.6%, the others are for the report


def neighbors(v, axes, toggles, center):
    if v in toggles:
        return [center]
    out = []
    for ax in axes:
        if v in ax:
            i = ax.index(v)
            out += [ax[k] for k in (i - 1, i + 1) if 0 <= k < len(ax)]
    if v == center:
        out += toggles
    return sorted(set(out) - {v})


def bo_starts(name):
    a = ts(DSETS[name]["win1h"][0])
    return [a + 7 * 86400 * k for k in range(20)]


_W = {}


def _init():
    import pickle
    for name in DSETS:
        with open(os.path.join(CACHE, f"ds_{name}.pkl"), "rb") as f:
            _W[name] = pickle.load(f)
        with open(os.path.join(CACHE, f"bo_{name}.pkl"), "rb") as f:
            _W["bo_" + name] = pickle.load(f)


def _task(task):
    kind, name, v, fee = task
    ds = _W[name]
    rows = []
    t_a = time.time()
    if kind in ("core", "stress"):
        p = VARIANTS.get(v) or BENCH[v]
        if kind == "stress":
            p = dict(p, slip_mult=8.0)
        for h, wd in TIMINGS:
            r = core_run(ds, p, h, wd, fee, ds["win"], want=(h == 0 and wd == 2 and fee == 0.006))
            rows.append(dict(r, timing=f"{h:02d}utc_{WDN[wd]}"))
    elif kind == "bo":
        B = _W["bo_" + name]
        end = ts(B["win"][1])
        for k, st in enumerate(bo_starts(name)):
            r = bo_run(B, BOV[v], st, end, fee, want=(v == "bo_base"))   # the 70/30 combo needs every curve
            rows.append(dict(r, timing=f"start+{k}w"))
    elif kind in ("bobench", "bocore"):
        end = DSETS[name]["win1h"][1]
        for k, st in enumerate(bo_starts(name)):
            win = (datetime.fromtimestamp(st, timezone.utc).strftime("%Y-%m-%d"), end)
            if kind == "bobench":
                r = core_run(ds, BENCH[v], 0, None, fee, win, want=(k == 0 and fee == 0.006))
            else:
                r = core_run(ds, VARIANTS[v], 0, [0, 1, 2, 4, 6][k % 5], fee, win, want=True)
            rows.append(dict(r, timing=f"start+{k}w"))
    return task, rows, time.time() - t_a


def combo_rows(core_rows, bo_rows, w=0.7):
    """70/30 split of separate core and breakout accounts, no rebalancing between them."""
    out = []
    for a, b in zip(core_rows, bo_rows):
        ca, cb_ = dict(a["curve"]), dict(b["curve"])
        T = sorted(set(ca) & set(cb_))
        v = [START * (w * ca[t] / ca[T[0]] + (1 - w) * cb_[t] / cb_[T[0]]) for t in T]
        out.append(dict(cstats(T, v), timing=a["timing"], curve=list(zip(T, v))))
    return out


KEYS = ("cagr", "maxdd", "sharpe", "h1", "h2", "up_months", "worst_month", "trades", "fees_paid", "avg_expo",
        "cash_pct", "win_rate", "avg_win", "avg_loss", "closed", "span_exits")


def summarize(rows):
    s = {}
    for k in KEYS:
        x = [r[k] for r in rows if r.get(k) is not None]
        s[k] = float(np.mean(x)) if x else None
    s["worst_cagr"] = float(min(r["cagr"] for r in rows))
    s["best_cagr"] = float(max(r["cagr"] for r in rows))
    s["worst_timing"] = min(rows, key=lambda r: r["cagr"])["timing"]
    s["worst_maxdd"] = float(min(r["maxdd"] for r in rows))
    s["n_timings"] = len(rows)
    return s


def gate(S, v, dss, bench_key, audit_ok):
    """the ship gate, written before any results were seen. S[(kind, ds, name, fee)] = summary."""
    checks = {}
    for d in dss:
        a, a8 = S[(v[0], d, v[1], 0.006)], S[(v[0], d, v[1], 0.008)]
        b100, b200, bh = (S[(bench_key, d, x, 0.006)] for x in ("btc_ma100", "btc_ma200", "btc_hold"))
        checks[f"G1a_{d}_beats_cash_and_btc_trend"] = bool(a["cagr"] > 0 and a["cagr"] > b100["cagr"] and a["cagr"] > b200["cagr"])
        checks[f"G1b_{d}_both_halves_positive"] = bool(a["h1"] > 0 and a["h2"] > 0)
        checks[f"G1c_{d}_sharpe_beats_btc_hold"] = bool(a["sharpe"] > bh["sharpe"])
        checks[f"G2_{d}_avg_maxdd_30_or_better"] = bool(a["maxdd"] >= -0.30)
        checks[f"G3_{d}_positive_at_0.8pct_fees"] = bool(a8["cagr"] > 0)
    checks["G4_lookahead_audit"] = bool(audit_ok)
    return checks


def audit(name, D, S, P1=None):
    """shift-the-future test: scramble every bar after a cut time and check nothing before it changes."""
    rng = np.random.default_rng(7)
    c = DSETS[name]
    tc = ts(c["win1h"][0]) + 200 * 86400 + 6 * 3600
    D2, S2 = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in D.items()}, \
        {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in S.items()}
    m6 = S2["t"] >= tc
    for k in "OHLCV":
        S2[k][m6] *= rng.uniform(0.5, 1.5, S2[k][m6].shape)
    md = D2["t"] + 86400 > tc
    for k in "OHLCV":
        D2[k][md] *= rng.uniform(0.5, 1.5, D2[k][md].shape)
    ds1, ds2 = build(name, D, S), build(name, D2, S2)
    res = {}
    for h, wd in ((0, 2), (12, 6)):
        a = core_run(ds1, VARIANTS["now"], h, wd, 0.006, c["win"], want=True)["curve"]
        b = core_run(ds2, VARIANTS["now"], h, wd, 0.006, c["win"], want=True)["curve"]
        pre = [(x, y) for x, y in zip(a, b) if x[0] <= tc]
        same = all(abs(x[1] - y[1]) < 1e-6 for x, y in pre)
        after = any(abs(x[1] - y[1]) > 1e-6 for x, y in zip(a, b) if x[0] > tc)
        res[f"core_{h:02d}utc_{WDN[wd]}"] = dict(points_before_cut=len(pre), identical_before=same, differs_after=after)
    if P1 is not None:
        P2 = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in P1.items()}
        m1 = P2["t"] >= tc
        for k in "OHLCV":
            P2[k][m1] *= rng.uniform(0.5, 1.5, P2[k][m1].shape)
        B1, B2 = build_1h(name, ds1, P1), build_1h(name, ds2, P2)
        st, end = ts(c["win1h"][0]), ts(c["win1h"][1])
        a = bo_run(B1, BOV["bo_base"], st, end, 0.006, want=True)["curve"]
        b = bo_run(B2, BOV["bo_base"], st, end, 0.006, want=True)["curve"]
        pre = [(x, y) for x, y in zip(a, b) if x[0] <= tc]
        res["breakout"] = dict(points_before_cut=len(pre), identical_before=all(abs(x[1] - y[1]) < 1e-6 for x, y in pre),
                               differs_after=any(abs(x[1] - y[1]) > 1e-6 for x, y in zip(a, b) if x[0] > tc))
    ok = all(r["identical_before"] for r in res.values())
    return ok, dict(cut=iso(tc), **res)


def weekly(curve):
    out, last = [], None
    for t, v in curve:
        wk = (t - curve[0][0]) // (7 * 86400)     # weeks counted from the first point
        if wk != last:
            out.append([datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d"), v])
            last = wk
    if out and out[-1][0] != datetime.fromtimestamp(curve[-1][0], timezone.utc).strftime("%Y-%m-%d"):
        out.append([datetime.fromtimestamp(curve[-1][0], timezone.utc).strftime("%Y-%m-%d"), curve[-1][1]])
    return out


def pct(x, d=1):
    return "n/a" if x is None else f"{x * 100:.{d}f}%"


def c1():
    import pickle
    from multiprocessing import Pool
    t_all = time.time()
    log("=" * 100)
    log("round c1: crypto paper sleeve. paper money only, public market data only.")
    raws, audits = {}, {}
    for name, c in DSETS.items():
        D, S = raw_panels(name)
        ds = build(name, D, S)
        t1a = ts(c["win1h"][0]) - 40 * 86400
        P1 = to_panel(load_dir(c["h1"]), 3600, t1a, ts(T_END))
        B = build_1h(name, ds, P1)
        log(f"{name}: daily {len(D['syms'])} pairs x {len(D['t'])} days; 6h {len(S['syms'])} pairs x {len(S['t'])} bars; "
            f"1h {len(P1['syms'])} pairs x {len(P1['t'])} bars ({c['win1h'][0]}..{c['win1h'][1]})")
        for k in ("_c",):
            ds[k], B[k] = {}, {}
        with open(os.path.join(CACHE, f"ds_{name}.pkl"), "wb") as f:
            pickle.dump(ds, f, protocol=pickle.HIGHEST_PROTOCOL)
        with open(os.path.join(CACHE, f"bo_{name}.pkl"), "wb") as f:
            pickle.dump(B, f, protocol=pickle.HIGHEST_PROTOCOL)
        ok, info = audit(name, D, S, P1)
        audits[name] = dict(ok=ok, **info)
        log(f"{name}: look-ahead audit {'PASS' if ok else 'FAIL'} {info}")
        del D, S, P1, ds, B
    audit_ok = all(a["ok"] for a in audits.values())

    tasks = []
    for name in DSETS:
        for fee in FEES:
            tasks += [("core", name, v, fee) for v in list(VARIANTS) + list(BENCH)]
            tasks += [("bo", name, v, fee) for v in BOV]
            tasks += [("bobench", name, v, fee) for v in ("btc_hold", "btc_ma100", "btc_ma200")]
            tasks += [("bocore", name, "now", fee)]
    log(f"running {len(tasks)} tasks x 20 timings on 3 processes")
    R = {}
    with Pool(3, initializer=_init) as pool:
        for n_, (task, rows, took) in enumerate(pool.imap_unordered(_task, tasks)):
            R[task] = rows
            if n_ % 20 == 0 or task[2] in ("now", "bo_base"):
                s_ = summarize(rows)
                log(f"  [{n_ + 1}/{len(tasks)}] {task} {took:.1f}s mean cagr {pct(s_['cagr'])} maxdd {pct(s_['maxdd'])} "
                    f"sharpe {s_['sharpe']:.2f}")
    with open(os.path.join(CACHE, "c1_raw.pkl"), "wb") as f:
        pickle.dump(R, f)
    for name in DSETS:
        for fee in FEES:
            R[("combo", name, "combo_70_30", fee)] = combo_rows(R[("bocore", name, "now", fee)], R[("bo", name, "bo_base", fee)])
    S = {k: summarize(v) for k, v in R.items()}

    # gate, decided before results
    core_names = list(VARIANTS)
    dss = list(DSETS)
    G = {}
    for v in core_names:
        G[("core", v)] = gate(S, ("core", v), dss, "core", audit_ok)
    for v in BOV:
        G[("bo", v)] = gate(S, ("bo", v), dss, "bobench", audit_ok)
    G[("combo", "combo_70_30")] = gate(S, ("combo", "combo_70_30"), dss, "bobench", audit_ok)
    base_pass = {k: all(x for n, x in g.items() if not n.startswith("G4")) for k, g in G.items()}
    for (kind, v), g in G.items():
        if kind == "core":
            nb = neighbors(v, AXES, TOGGLES, "now")
            npass = sum(base_pass[("core", x)] for x in nb)
        elif kind == "bo":
            nb = neighbors(v, BO_AXES, BO_TOGGLES, "bo_base")
            npass = sum(base_pass[("bo", x)] for x in nb)
        else:
            nb = ["now", "bo_base"]     # the combo only counts if both sleeves pass on their own
            npass = sum(base_pass[k] for k in (("core", "now"), ("bo", "bo_base")))
        need = len(nb) if kind == "combo" else 1
        g["G5_neighbors_pass"] = bool(npass >= need)
        g["_neighbors"] = f"{npass}/{len(nb)} pass (need {need}): {', '.join(nb)}"
    passed = [k for k, g in G.items() if all(x for n, x in g.items() if n.startswith("G"))]

    def score_of(k):
        # maximin: the worse of the two datasets' mean cagr (20 timings, 0.6% fees)
        kind, v = k
        return min(S[(kind, d, v, 0.006)]["cagr"] for d in dss)

    def pick(pool):
        if not pool:
            return None
        top = max(pool, key=score_of)
        if ("core", "now") in pool and score_of(("core", "now")) >= score_of(top) - 0.02:
            return ("core", "now")       # the default wins ties within 2 pts
        return top
    chosen = pick(passed)
    # best candidate for the dashboard: the winner, or else the same maximin pick among the core variants (gate ignored)
    best = chosen or pick([("core", v) for v in core_names])
    verdict = "ship" if chosen else "watch_only"
    mm = sorted(((score_of(("core", v)), v) for v in core_names), reverse=True)
    log("maximin (worse dataset's mean cagr at 0.6%), top core variants: "
        + ", ".join(f"{v} {pct(x)}" for x, v in mm[:6]) + f" ... now {pct(score_of(('core', 'now')))}")

    # stress the winner if there is one: slippage at 4x the already-doubled model
    stress = {}
    if chosen and chosen[0] == "core":
        with Pool(3, initializer=_init) as pool:
            for task, rows, took in pool.imap_unordered(_task, [("stress", d, chosen[1], 0.006) for d in dss]):
                stress[task[1]] = summarize(rows)
                log(f"slippage x4 stress {task[1]}: cagr {pct(stress[task[1]]['cagr'])} maxdd {pct(stress[task[1]]['maxdd'])}")

    # ---- log table
    log("")
    log(f"{'variant':<16}{'ds':<7}{'cagr':>8}{'maxdd':>8}{'sharpe':>7}{'h1':>8}{'h2':>8}{'worst':>8}  {'@0.8%':>8}"
        f"{'expo':>6}{'cash%':>6}{'trades':>7}  gate")
    order = [("core", v) for v in list(BENCH) + core_names] + [("bobench", v) for v in ("btc_hold", "btc_ma100", "btc_ma200")] \
        + [("bo", v) for v in BOV] + [("combo", "combo_70_30")]
    for kind, v in order:
        for d in dss:
            a = S.get((kind, d, v, 0.006))
            if a is None:
                continue
            a8 = S.get((kind, d, v, 0.008))
            g = G.get((kind, v))
            gs = "" if g is None else ("PASS" if (kind, v) in passed else "fail " + ",".join(
                n.split("_")[0] for n, x in g.items() if n.startswith("G") and not x and (d in n or n[:2] in ("G4", "G5"))))
            log(f"{(v if kind != 'bobench' else v + '(bo win)'):<16}{d:<7}{pct(a['cagr']):>8}{pct(a['maxdd']):>8}"
                f"{a['sharpe']:>7.2f}{pct(a['h1']):>8}{pct(a['h2']):>8}{pct(a['worst_cagr']):>8}  "
                f"{pct(a8['cagr']) if a8 else 'n/a':>8}{a.get('avg_expo') or 0:>6.2f}"
                f"{(a.get('cash_pct') or 0) * 100:>5.0f}%{(a.get('trades') or 0):>7.0f}  {gs}")
    log("")
    for k in passed:
        log(f"PASSED: {k}")
    log(f"decision: {verdict}; chosen: {chosen}; best candidate shown on the dashboard: {best}")

    # ---- json
    def rowtab(kind, v):
        out = {}
        for d in dss:
            for fee in (0.004, 0.006, 0.008):
                if (kind, d, v, fee) in S:
                    out[f"{d}@{fee}"] = {k: (round(x, 6) if isinstance(x, float) else x) for k, x in S[(kind, d, v, fee)].items()}
        return out
    table = {f"{kind}:{v}": rowtab(kind, v) for kind, v in order}
    raw = {f"{k[0]}:{k[1]}:{k[2]}@{k[3]}": [{kk: (round(x, 5) if isinstance(x, float) else x) for kk, x in r.items()
                                            if kk != "curve"} for r in rows] for k, rows in R.items()}
    curves = {}
    bk, bv = best
    for d in dss:
        if bk == "core":
            cur = R[("core", d, bv, 0.006)][TIMINGS.index((0, 2))]["curve"]
            bh = R[("core", d, "btc_hold", 0.006)][TIMINGS.index((0, 2))]["curve"]
            bm = R[("core", d, "btc_ma100", 0.006)][TIMINGS.index((0, 2))]["curve"]
        else:
            cur = R[(bk, d, bv, 0.006)][0]["curve"]
            bh = R[("bobench", d, "btc_hold", 0.006)][0]["curve"]
            bm = R[("bobench", d, "btc_ma100", 0.006)][0]["curve"]
        curves[d] = dict(timing="00utc_Wed (the live setting)" if bk == "core" else "first start date",
                         candidate=weekly(cur), btc_hold=weekly(bh), btc_ma100=weekly(bm))
    out = dict(
        round="c1", made=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), verdict=verdict,
        chosen=None if not chosen else dict(kind=chosen[0], name=chosen[1],
                                            params=VARIANTS.get(chosen[1]) or BOV.get(chosen[1]) or "70/30 core+breakout"),
        best_candidate=dict(kind=best[0], name=best[1], params=VARIANTS.get(best[1]) or BOV.get(best[1]),
                            rule="the winner if any; else maximin among core variants with the gate ignored, "
                                 "now wins ties within 2 pts", maximin_cagr=score_of(best)),
        maximin={f"core:{v}": round(x, 6) for x, v in mm},
        gate_rules=["G1a mean CAGR (20 timings, 0.6% fees) > 0 and > BTC-above-100d and > BTC-above-200d, both datasets",
                    "G1b mean first-half and second-half CAGR > 0, both datasets",
                    "G1c mean Sharpe > BTC buy-and-hold mean Sharpe, both datasets",
                    "G2 mean max drop -30% or better, both datasets",
                    "G3 mean CAGR > 0 at 0.8% fees, both datasets",
                    "G4 look-ahead audit passes",
                    "G5 at least one one-step neighbor passes G1-G3 (combo: both sleeves pass alone)",
                    "pick: maximin, the highest worse-dataset mean CAGR among variants passing everything; "
                    "the default (now) wins ties within 2 pts"],
        gate={f"{k[0]}:{k[1]}": g for k, g in G.items()}, passed=[f"{k[0]}:{k[1]}" for k in passed],
        audit=audits, datasets={d: dict(core_window=DSETS[d]["win"], breakout_window=DSETS[d]["win1h"]) for d in dss},
        timings=dict(core=[f"{h:02d}utc_{WDN[wd]}" for h, wd in TIMINGS], breakout="20 start dates one week apart"),
        params=dict(core_base=BASE, breakout_base=BO, start_cash=START, fees=[0.004, 0.006, 0.008]),
        limits=LIMITS, dropped=DROPPED,
        summary=table, slippage_x4_stress=stress, curves_weekly=curves, raw=raw, minutes=round((time.time() - t_all) / 60, 1))
    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "crypto_c1.json"), "w") as f:
        json.dump(out, f, default=lambda x: None if x is None else (float(x) if isinstance(x, (np.floating, np.integer)) else str(x)))
    log(f"saved research/results/crypto_c1.json ({os.path.getsize(os.path.join(RESULTS, 'crypto_c1.json')) // 1024} KB), "
        f"c1 took {(time.time() - t_all) / 60:.1f} min")
    return out


def _diag_task(task):
    name, v, fee, sm = task
    ds = _W[name]
    rows = [core_run(ds, dict(VARIANTS[v], slip_mult=sm), h, wd, fee, ds["win"]) for h, wd in TIMINGS]
    return task, summarize([dict(r, timing="") for r in rows])


def diag():
    """not part of the gate: how much of the core sleeve's result is the costs? same 20 timings, costs peeled off."""
    from multiprocessing import Pool
    tasks = [(name, v, fee, sm) for name in DSETS for v in ("now", "trail_none")
             for fee, sm in ((0.0, 0.0), (0.006, 0.0), (0.006, 1.0), (0.006, 2.0))]
    out = {}
    with Pool(3, initializer=_init) as pool:
        for (name, v, fee, sm), st in pool.imap_unordered(_diag_task, tasks):
            out[f"{name}:{v}:fee{fee}:slipx{sm}"] = {k: st[k] for k in ("cagr", "maxdd", "sharpe", "fees_paid", "trades")}
    log("cost check (diagnostic only, not part of the gate), mean of 20 timings:")
    for k in sorted(out):
        a = out[k]
        log(f"  {k:<34} cagr {pct(a['cagr']):>7}  maxdd {pct(a['maxdd']):>7}  sharpe {a['sharpe']:.2f}  trades {a['trades']:.0f}")
    path = os.path.join(RESULTS, "crypto_c1.json")
    with open(path) as f:
        J = json.load(f)
    J["diagnostic_costs"] = out
    with open(path, "w") as f:
        json.dump(J, f)

def compact():
    """research/crypto_backtest.json: the small committed file the page reads (<= 60 KB)."""
    with open(os.path.join(RESULTS, "crypto_c1.json")) as f:
        J = json.load(f)
    dss = list(DSETS)
    r4 = lambda x: None if x is None else round(float(x), 6)     # 6 places so the page rounds the same as the log
    cols = ["kind", "name", "ds", "cagr", "maxdd", "sharpe", "h1", "h2", "worst_cagr", "worst_timing", "worst_maxdd",
            "up_months", "worst_month", "trades", "avg_expo", "cash_pct", "win_rate", "avg_win", "avg_loss",
            "cagr_fee04", "cagr_fee08", "maxdd_fee08", "gate"]
    rows = []
    for key, tab in J["summary"].items():
        kind, v = key.split(":", 1)
        g = J["gate"].get(key)
        for d in dss:
            a = tab.get(f"{d}@0.006")
            if not a:
                continue
            f4, f8 = tab.get(f"{d}@0.004") or {}, tab.get(f"{d}@0.008") or {}
            if g is None:
                gs = "benchmark"
            elif key in J["passed"]:
                gs = "PASS"
            else:
                gs = ",".join(n.split("_")[0] for n, x in g.items()
                              if n.startswith("G") and not x and (d in n or n[:2] in ("G4", "G5")))
            rows.append([kind, v, d] + [r4(a.get(k)) for k in ("cagr", "maxdd", "sharpe", "h1", "h2", "worst_cagr")]
                        + [a.get("worst_timing"), r4(a.get("worst_maxdd")), r4(a.get("up_months")),
                           r4(a.get("worst_month")), None if a.get("trades") is None else round(a["trades"]),
                           r4(a.get("avg_expo")), r4(a.get("cash_pct")), r4(a.get("win_rate")), r4(a.get("avg_win")),
                           r4(a.get("avg_loss")), r4(f4.get("cagr")), r4(f8.get("cagr")), r4(f8.get("maxdd")), gs])

    # why, in numbers
    gates = J["gate"]
    fails = {}
    for k, g in gates.items():
        for n, x in g.items():
            if n.startswith("G") and not x:
                fails[n] = fails.get(n, 0) + 1
    core = [k for k in gates if k.startswith("core:")]
    bo = [k for k in gates if k.startswith("bo:")]
    cnt = lambda ks, test: {d: sum(bool(test(k, d)) for k in ks) for d in dss}
    m = lambda k, d, f=0.006: J["summary"][k][f"{d}@{f}"]
    pos = cnt(core, lambda k, d: m(k, d)["cagr"] > 0)
    beat = cnt(core, lambda k, d: gates[k][f"G1a_{d}_beats_cash_and_btc_trend"])
    ddok = cnt(core, lambda k, d: m(k, d)["maxdd"] >= -0.30)
    bestdd = {d: max(m(k, d)["maxdd"] for k in core) for d in dss}
    bobest = {d: max(m(k, d)["cagr"] for k in bo) for d in dss}
    p_ = lambda x: f"{x * 100:.1f}%"
    why = [f"{len(J['passed'])} of {len(gates)} candidates passed every check."]
    why.append(f"Core trend sleeve ({len(core)} variants, mean of 20 timings at 0.6% fees): mean CAGR above 0 on "
               f"{pos['cb_5y']}/{len(core)} (cb_5y) and {pos['bn_9y']}/{len(core)} (bn_9y); above cash and both BTC "
               f"trend rules on {beat['cb_5y']} and {beat['bn_9y']}; average max drop -30% or better on "
               f"{ddok['cb_5y']} and {ddok['bn_9y']} (best {p_(bestdd['cb_5y'])} and {p_(bestdd['bn_9y'])}).")
    why.append(f"Breakout sleeve ({len(bo)} variants, 1h bars, 2024-12..2026-12): best mean CAGR after fees "
               f"{p_(bobest['cb_5y'])} (Coinbase) and {p_(bobest['bn_9y'])} (Binance).")
    why.append("So crypto.py stays watch-only: it scans and logs, and holds nothing." if not J["passed"] else
               f"Chosen by maximin: {J['chosen']['kind']}:{J['chosen']['name']}.")

    curves = {}
    for d, c in J["curves_weekly"].items():
        bh, bm = dict(map(tuple, c["btc_hold"])), dict(map(tuple, c["btc_ma100"]))
        dates = [x[0] for x in c["candidate"]]
        curves[d] = dict(timing=c["timing"], start_cash=START, dates=dates,
                         candidate=[round(x[1]) for x in c["candidate"]],
                         btc_hold=[None if bh.get(t) is None else round(bh[t]) for t in dates],
                         btc_ma100=[None if bm.get(t) is None else round(bm[t]) for t in dates])
    bc = J["best_candidate"]
    bparams = bc.get("params") or {}
    out = dict(
        v=1, round="c1", made=J["made"], basis="Backtest, paper money, mean of 20 timings. Not a forecast.",
        gate=dict(passed=bool(J["passed"]), verdict=J["verdict"], chosen=J["chosen"], passed_list=J["passed"],
                  why=" ".join(why), rules=J["gate_rules"], fail_counts=fails,
                  lookahead_audit={d: a["ok"] for d, a in J["audit"].items()}),
        best_candidate=dict(kind=bc["kind"], name=bc["name"], rule=bc.get("rule"), maximin_cagr=r4(bc.get("maximin_cagr")),
                            params=bparams, differs_from_now={k: x for k, x in bparams.items() if BASE.get(k) != x}),
        table=dict(cols=cols, rows=rows, n=len(rows),
                   note="cagr/maxdd/sharpe/h1/h2 are means of 20 timings at 0.6% fees; worst_* is the worst timing; "
                        "kind core = 5y/9y windows, bo/bobench/combo = 2024-12..2026-12 window"),
        cost_check={k: [r4(x["cagr"]), r4(x["maxdd"]), r4(x["sharpe"])] for k, x in
                    sorted(J.get("diagnostic_costs", {}).items())},
        curves_weekly=curves, datasets=J["datasets"], timings=J["timings"], params=J["params"],
        limits=J.get("limits", LIMITS), dropped=J.get("dropped", DROPPED))
    path = os.path.join(ROOT, "research", "crypto_backtest.json")
    with open(path, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    kb = os.path.getsize(path) / 1024
    log(f"saved research/crypto_backtest.json ({kb:.1f} KB){'  OVER 60 KB' if kb > 60 else ''}")
    log("why: " + " ".join(why))
    return out


if __name__ == "__main__":
    if sys.argv[1] == "fetch":
        fetch(sys.argv[2])
    elif sys.argv[1] == "c1":
        c1()
        diag()
        compact()
    elif sys.argv[1] == "diag":
        diag()
    elif sys.argv[1] == "compact":
        compact()
