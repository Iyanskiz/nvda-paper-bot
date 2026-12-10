"""Momentum stock scanner: ranks the whole US market every day, holds the strongest trends, sells when they break.

    python scanner.py --backtest            # test the rules on 5 years of history
    python scanner.py --scan                # today's ranking, printed

Based on Clenow ("Stocks on the Move"), Jegadeesh & Titman (momentum), George & Hwang (52-week high) and
Da, Gurun & Warachka (smooth trends). Paper trading only.
"""
import argparse
import json
import math
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import numpy as np
import pandas as pd

import bot

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.environ.get("ISB_CACHE") or os.path.join(HERE, "cache")   # tests can point this somewhere else
FEE = bot.FEE
PARK_FEE = 0.0001   # bil's spread is ~1 cent on ~$91, so 1 basis point a side, not the 5 a stock costs

PARAMS = dict(
    n=7,                 # how many stocks to hold: 7 beat 10 in both backtests (5 earned more but swung harder)
    window=90,           # days in the trend regression
    ma=100,              # must close above this moving average to buy or keep
    max_gap=0.25,        # skip stocks that moved more than 25% in one day lately (round 12: 25% beat 20% at 2x borrowing)
    near_high=0.75,      # must be within 25% of the 52-week high
    min_dollar_vol=50e6, # $50M+ traded a day: real, liquid trends (beat $20M in testing on both datasets)
    regime_ma=200,       # new buys only while SPY is above its 200-day average
    exit_rank=2,         # sell if it falls out of the top n * exit_rank at a rebalance
    rebalance_day=2,     # 0=Mon ... 2=Wed (Clenow trades on Wednesdays)
    every_weeks=4,       # full rebalance every 4th week: weekly churned and earned far less in testing
    trail_atr=None,      # optional trailing stop, k x ATR(20) under the highest close
    trail_pct=0.25,      # safety net: sell if a holding falls 25% under its best close since buying (checked every 30s)
    weight="score",      # put more money in the strongest trends (score-weighted) instead of equal amounts
    weight_cap=0.35,     # ...but never more than 35% of the stock part in one stock (x the stock share = of the account)
    band=0.10,           # only resize a holding at a rebalance if it's 10%+ off its target (saves fees)
    phase=0,             # which week of the cycle it rebalances in
    leverage=0.75,       # only used when there's no vol_lev ladder. was 1.25 (borrowing); no borrowing anymore
    vol_lev=[[9.0, 0.75]],  # share of the account in stocks, the rest in T-bills, always. my pick from the round 15
                         # menu (dec 6); its numbers are exploratory, see the r15-dial-075 rule. no borrowing
    down_lev=0.75,       # same split when the S&P 500 trend is down
    margin_rate=0.06,    # yearly interest on borrowed money
    cooldown_days=90,    # after selling on a broken trend, move on: no rebuy for 90 days (free in tests; "forever" cost 2-4%/yr)
    mid_rank=3,          # between rebalances, a holding that drops out of the top n x 3 (21) is sold at the next open and its
                         # money moves to the best-ranked stock not held (all stocks 81% -> 99%/yr, worst drop -44% -> -38%)
    park="BIL",          # idle cash waits in a T-bill ETF instead of earning nothing
    park_band=0.02,      # only move cash in or out of T-bills when the change is 2%+ of the account
    tbill_interest=True, # bil's price sits flat at ~$91, its interest comes as monthly payouts. count them (live + backtest)
    judge_veto=0.2,      # the AI judge (judge.py) blocks the 20% of passing stocks it rates worst. Round 13: giving it
                         # more say (ranking, blending, bigger vetoes) lost money; this level was free or slightly better
)


# ---------------------------------------------------------------- data

UNIVERSE_PRE = None


def universe(min_cap=2e9, min_price=5.0):
    """Every NYSE/Nasdaq/AMEX stock from Nasdaq's screener, filtered to real companies.
    The raw list is cached for the day: the 30-second rescans don't need to download it again (and a flaky
    download would otherwise cost a rescan)."""
    day = datetime.now(bot.ET).date().isoformat()
    path = os.path.join(CACHE, f"screener_{day}.json")
    rows = None
    if os.path.exists(path):
        try:
            rows = json.load(open(path))
        except Exception:
            rows = None
    if rows is None:
        req = urllib.request.Request("https://api.nasdaq.com/api/screener/stocks?tableonly=true&download=true",
                                     headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        for k in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    rows = json.load(r)["data"]["rows"]
                break
            except Exception:
                if k == 2:
                    raise
                time.sleep(2 + 3 * k)
        os.makedirs(CACHE, exist_ok=True)
        _dump(path, rows)
    num = lambda s: float(str(s).replace("$", "").replace(",", "") or 0)
    out, plain, big = [], 0, 0
    for r in rows:
        sym = r["symbol"].strip()
        if not sym.isalpha():
            continue
        plain += 1
        if num(r["marketCap"]) >= min_cap:
            big += 1
            if num(r["lastsale"]) >= min_price:
                out.append(dict(symbol=sym, name=_short_name(r["name"]), sector=r["sector"] or "", cap=num(r["marketCap"])))
    global UNIVERSE_PRE   # the audit's "before the scan" counts: listed -> plain symbols -> $2B+ -> $5+
    UNIVERSE_PRE = dict(listed=len(rows), plain=plain, big=big, universe=len(out))
    return sorted(out, key=lambda x: -x["cap"])


def earnings_calendar(days_ahead=35):
    """Who reports earnings in the coming weeks (Nasdaq calendar): {symbol: {"date", "when"}}, cached for the day."""
    day = datetime.now(bot.ET).date()
    path = os.path.join(CACHE, f"earncal_{day.isoformat()}.json")
    if os.path.exists(path):
        try:
            return json.load(open(path))
        except Exception:
            pass
    dates = [day + pd.Timedelta(days=k) for k in range(days_ahead)]
    dates = [d for d in dates if d.weekday() < 5]

    def get(d):
        url = f"https://api.nasdaq.com/api/calendar/earnings?date={d.isoformat()}"
        for k in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    return d.isoformat(), (json.load(r).get("data") or {}).get("rows") or []
            except Exception:
                time.sleep(1 + 2 * k)
        return d.isoformat(), None
    with ThreadPoolExecutor(3) as ex:
        got = list(ex.map(get, dates))
    out = {}
    for d, rows in got:
        for r in rows or []:
            sym = (r.get("symbol") or "").strip()
            if sym and sym not in out:
                tm = r.get("time") or ""
                out[sym] = dict(date=d, when="before the open" if "pre-market" in tm else "after the close" if "after-hours" in tm else "")
    if all(rows is not None for _, rows in got):
        os.makedirs(CACHE, exist_ok=True)
        _dump(path, out)
    return out


def _short_name(name):
    """'Marathon Petroleum Corporation Common Stock' -> 'Marathon Petroleum'."""
    import re
    name = re.split(r"\s+(?:common stock|ordinary shares|american depositary|capital stock|class [a-z]\b)", name, flags=re.I)[0]
    name = re.sub(r"\s*\((?:DE|The)\)|,?\s+(?:Inc\.?|Corporation|Corp\.?|Ltd\.?|plc|N\.V\.|S\.A\.)$", "", name, flags=re.I)
    return name.strip(" ,")[:40]


def load_panel(symbols, rng="2y", cache_tag=None):
    """Daily bars for many symbols, aligned to SPY's trading days. Returns dict of DataFrames O/H/L/C/V."""
    tag = cache_tag or datetime.now(bot.ET).date().isoformat()
    path = os.path.join(CACHE, f"panel_{rng}_{len(symbols)}_{tag}.pkl")
    if os.path.exists(path):
        return pd.read_pickle(path)

    def get(sym):
        for attempt in range(3):
            try:
                bars, _ = bot.fetch_bars(sym, "1d", rng)
                return sym, bars
            except Exception:
                time.sleep(1 + attempt)
        return sym, None

    with ThreadPoolExecutor(12) as ex:
        got = dict(ex.map(get, ["SPY"] + list(symbols)))
    day = lambda t: datetime.fromtimestamp(t, bot.ET).date().isoformat()
    dates = [day(b["t"]) for b in got["SPY"]]
    frames = {}
    for k in "ohlcv":
        cols = {}
        for sym, bars in got.items():
            if bars:
                cols[sym] = pd.Series({day(b["t"]): b[k] for b in bars})
        frames[k.upper()] = pd.DataFrame(cols).reindex(dates).astype(float)
    os.makedirs(CACHE, exist_ok=True)
    pd.to_pickle(frames, path)
    return frames


def tbill_returns(dates, sym="BIL"):
    """bil's daily total return (price + monthly payouts) lined up with the panel's days. cached per panel end date"""
    path = os.path.join(CACHE, f"tbill_{sym}_{dates[-1]}.json")
    if os.path.exists(path):
        with open(path) as f:
            adj = pd.Series(json.load(f))
    else:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=10y"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.load(r)["chart"]["result"][0]
        day = lambda t: datetime.fromtimestamp(t, bot.ET).date().isoformat()
        adj = pd.Series({day(t): a for t, a in zip(res["timestamp"], res["indicators"]["adjclose"][0]["adjclose"]) if a})
        os.makedirs(CACHE, exist_ok=True)
        _dump(path, adj.to_dict())
    return adj.reindex(list(dates)).ffill().pct_change().fillna(0.0)


def tbill_payouts(sym="BIL"):
    """[(ex-date, $ a share)] for the last 3 months"""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=3mo&events=div"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        ev = (json.load(r)["chart"]["result"][0].get("events") or {}).get("dividends") or {}
    day = lambda t: datetime.fromtimestamp(int(t), bot.ET).date().isoformat()
    return sorted((day(v["date"]), float(v["amount"])) for v in ev.values())


# ---------------------------------------------------------------- indicators (all stocks at once)

def indicators(P, p=PARAMS):
    C, O, H, L, V = P["C"], P["O"], P["H"], P["L"], P["V"]
    w = p["window"]
    y = np.log(C)
    t = pd.Series(np.arange(len(C), dtype=float), index=C.index)
    Sy = y.rolling(w).sum()
    Sty = y.mul(t, axis=0).rolling(w).sum()
    Syy = (y * y).rolling(w).sum()
    start = t - (w - 1)
    Sxy = Sty - Sy.mul(start, axis=0)            # sum of k * y over the window, k = 0..w-1
    xbar, Sxx = (w - 1) / 2, w * (w * w - 1) / 12
    slope = (Sxy - xbar * Sy) / Sxx               # log-price change per day
    var = Syy - Sy * Sy / w
    r2 = (slope * slope * Sxx / var).clip(0, 1)
    trend = np.exp(slope * 252) - 1               # annualized pace of the trend
    prev = C.shift(1)
    tr = pd.concat([(H - L), (H - prev).abs(), (L - prev).abs()]).groupby(level=0, sort=False).max().reindex(C.index)
    jump = pd.concat([(C / prev - 1).abs(), (O / prev - 1).abs()]).groupby(level=0, sort=False).max().reindex(C.index)
    fall = pd.concat([(1 - C / prev), (1 - O / prev)]).groupby(level=0, sort=False).max().reindex(C.index)
    atr = tr.rolling(20).mean()
    spy = C["SPY"]
    return dict(
        score=trend * r2, trend=trend, r2=r2,
        mom12=C.shift(21) / C.shift(252) - 1,      # classic 12-1 month momentum (skip the last month)
        mom6=C / C.shift(126) - 1,
        high52=C / C.rolling(252, min_periods=200).max(),
        ma=C.rolling(p["ma"]).mean(),
        hi=C.rolling(252, min_periods=200).max(),
        gap=jump.rolling(w).max(),
        gap_dn=fall.rolling(w).max(),              # biggest one-day drop lately (jumps up don't count)
        atr=atr,
        atrp=atr / C,                              # daily range as a share of the price, for risk-based sizes
        dvol=(C * V).rolling(20).mean(),
        regime=(spy > spy.rolling(p["regime_ma"]).mean()) if p["regime_ma"] else pd.Series(True, index=spy.index),
        spy_ma=spy.rolling(p["regime_ma"] or 200).mean(),
        spy_vol=spy.pct_change().rolling(20).std() * math.sqrt(252),
    )


def ranking(P, ind, t, p=PARAMS, exclude=("SPY",), held=()):
    """Stocks passing every filter on day index t, best first, with the numbers behind each pick.
    held = what it owns; the round 15 switches can judge those a bit looser than new buys."""
    C = P["C"].iloc[t]
    gap_ok = ind["gap"].iloc[t] < p["max_gap"]
    ma_ok = C > ind["ma"].iloc[t]
    hs = [s for s in held if s in C.index]
    if hs and p.get("up_jumps") == "hold":     # a holding that jumped UP keeps its spot, only a big drop counts
        gap_ok[hs] = ind["gap_dn"].iloc[t][hs] < p["max_gap"]
    if hs and p.get("ma_confirm", 1) > 1:      # a holding only breaks its trend after k closes under the line
        ma_ok[hs] = ~_under_ma(P, ind, t, hs, p["ma_confirm"])
    ok = (ind["score"].iloc[t] > 0) & ma_ok & gap_ok \
        & (C >= p["near_high"] * ind["hi"].iloc[t]) & (ind["dvol"].iloc[t] >= p["min_dollar_vol"])
    ok = ok.drop(list(exclude), errors="ignore")
    if "judge" in ind and p.get("judge_veto"):
        j = ind["judge"].iloc[t].reindex(ok.index)
        veto = j < p["judge_veto"]
        if p.get("judge_hold") == "keep":       # the judge only blocks buys, it never sells something i own
            veto &= ~veto.index.isin(hs)
        ok &= ~veto                             # the AI judge blocks the stocks it rates worst (unjudged ones pass)
    if p.get("rank_by") == "blend" and "judge" in ind:
        sc = ind["score"].iloc[t][ok[ok].index].rank(pct=True)
        scores = (sc + p.get("judge_w", 0.5) * ind["judge"].iloc[t].reindex(sc.index).fillna(0)).dropna()
    else:
        scores = ind[p.get("rank_by", "score")].iloc[t][ok[ok].index].dropna()
    return list(scores.sort_values(ascending=False).index)


def _under_ma(P, ind, t, syms, k):
    """closed under its moving average k days in a row, per stock"""
    return (P["C"][syms].iloc[t - k + 1:t + 1] < ind["ma"][syms].iloc[t - k + 1:t + 1]).all()


def why_filtered(P, ind, t, sym, p=PARAMS):
    """Plain-language reason a stock didn't make the list."""
    c = P["C"][sym].iloc[t]
    if not np.isfinite(c):
        return "no price data"
    if not ind["score"][sym].iloc[t] > 0:
        return "not in an uptrend"
    if not c > ind["ma"][sym].iloc[t]:
        return f"below its {p['ma']}-day average"
    if not ind["gap"][sym].iloc[t] < p["max_gap"]:
        return f"jumped more than {p['max_gap']:.0%} in one day recently"
    if not c >= p["near_high"] * ind["hi"][sym].iloc[t]:
        return "too far below its 52-week high"
    if not ind["dvol"][sym].iloc[t] >= p["min_dollar_vol"]:
        return "too thinly traded"
    return None


# ---------------------------------------------------------------- portfolio engine (shared by backtest and live)

WEIGHTED = ("score", "score_atr", "inv_atr")   # weight modes that size by target weights at a rebalance

def new_book(cash=bot.START_CASH):
    return dict(cash=cash, pos={}, trades=[], equity=[], pending=[])


def equity_of(book, prices):
    return (book["cash"] + sum(h["shares"] * prices.get(s, h["last"]) for s, h in book["pos"].items())
            + parked_value(book, prices))


def parked_value(book, prices):
    sl = book.get("parked")
    return sl["shares"] * prices.get(sl["sym"], sl["last"]) if sl else 0.0


def unpark(book, prices, need=None):
    """Sell the T-bill ETF back to cash (before buying stocks): all of it, or just enough for `need` dollars.
    Returns the dollars freed."""
    sl = book.get("parked")
    if not sl or (need is not None and need <= 0):
        return 0.0
    px = prices.get(sl["sym"], sl["last"])
    sh = sl["shares"] if need is None else min(sl["shares"], need / (px * (1 - PARK_FEE)))
    got = sh * px * (1 - PARK_FEE)
    book["cash"] += got
    if sl["shares"] - sh < 1e-6 or (sl["shares"] - sh) * px < 1:
        book.pop("parked")
    else:
        sl.update(shares=sl["shares"] - sh, last=px)
    return got


def cash_needed(book, prices, eq, p=PARAMS):
    """dollars the pending orders need beyond the cash on hand after the sells (with a little room for fees).
    None = can't tell (a price is missing), so the caller frees everything like before"""
    has = lambda s: prices.get(s) is not None and np.isfinite(prices[s])
    cash = book["cash"]
    for o in book["pending"]:
        if o["side"] == "SELL" and o["sym"] in book["pos"]:
            if not has(o["sym"]):
                return None
            cash += book["pos"][o["sym"]]["shares"] * prices[o["sym"]] * (1 - FEE)
    w = book.get("pending_w")
    lev = book.get("pending_lev", p.get("lev_now", 1.0)) if w is not None else swap_lev(book, p)
    spend = 0.0
    if w is not None and p.get("weight") in WEIGHTED:
        selling, band = {o["sym"] for o in book["pending"] if o["side"] == "SELL"}, p.get("band", 0.10)
        for s, x in w.items():
            h = book["pos"].get(s)
            if h and s in selling:
                continue
            if h and not has(s):
                return None
            tgt, val = x * eq * lev, (h["shares"] * prices[s] if h else 0.0)
            if h and val - tgt > band * tgt:
                cash += (val - tgt) * (1 - FEE)   # the trim pays for part of the buys
            elif h and tgt - val <= band * tgt:
                continue                          # inside the band: _execute_weighted leaves it alone
            else:
                spend += max(0.0, tgt - val)
    else:
        slot = eq * lev / p["n"]
        spend = sum(o.get("value") or slot for o in book["pending"] if o["side"] == "BUY" and o["sym"] not in book["pos"])
    return spend * (1 + 2 * FEE) + 0.002 * eq - cash


def park(book, prices, equity_now, p=PARAMS, today=None):
    """Idle cash waits in a T-bill ETF (BIL) instead of earning nothing. Never on borrowed money.
    Returns the dollar change (+ bought, - sold), 0 when inside the band."""
    sym = p.get("park")
    px = prices.get(sym) if sym else None
    if not sym or px is None or not np.isfinite(px) or equity_now <= 0:
        return 0.0
    sl = book.get("parked")
    have = sl["shares"] * px if sl else 0.0
    want = max(0.0, book["cash"] + have)          # all idle cash, none if the account is borrowing
    if want < p.get("park_band", 0.02) * equity_now:
        want = 0.0
    if abs(want - have) < p.get("park_band", 0.02) * equity_now and not (want == 0 and have > 0):
        return 0.0
    delta = want - have
    if delta > 0:
        sh = delta / (px * (1 + PARK_FEE))
        book["cash"] -= sh * px * (1 + PARK_FEE)
        book["parked"] = dict(sym=sym, shares=(sl["shares"] if sl else 0.0) + sh, last=px,
                              since=(sl or {}).get("since") or today)
    else:
        sh = min(-delta / px, sl["shares"])
        book["cash"] += sh * px * (1 - PARK_FEE)
        left = sl["shares"] - sh
        if left * px < 1:
            book.pop("parked")
        else:
            sl.update(shares=left, last=px)
    return delta


def is_rebalance_day(date, p=PARAMS):
    d = datetime.fromisoformat(date)
    return d.weekday() == p["rebalance_day"] and (p.get("every_weeks", 1) == 1 or
                                                  d.isocalendar()[1] % p["every_weeks"] == p.get("phase", 0) % p["every_weeks"])


def decide(book, P, ind, t, p=PARAMS, force_rebalance=False):
    """At the close of day t: queue sells and buys for the next open. Returns the ranking used."""
    C = P["C"].iloc[t]
    date = P["C"].index[t]
    orders = []
    k = p.get("ma_confirm", 1)
    for s, h in book["pos"].items():
        c = C.get(s)
        if c is not None and np.isfinite(c) and c < ind["ma"][s].iloc[t] and (k == 1 or bool(_under_ma(P, ind, t, [s], k)[s])):
            orders.append(dict(side="SELL", sym=s, reason=f"closed below its {p['ma']}-day average"
                                                         + (f" {k} days in a row" if k > 1 else "")))
    ranks = ranking(P, ind, t, p, held=tuple(book["pos"]))
    is_rebalance = force_rebalance or is_rebalance_day(date, p)
    if is_rebalance:
        keep = set(ranks[: p["n"] * p["exit_rank"]])
        for s in book["pos"]:
            if s not in keep and not any(o["sym"] == s for o in orders):
                orders.append(dict(side="SELL", sym=s, reason=f"fell out of the top {p['n'] * p['exit_rank']}"))
        if bool(ind["regime"].iloc[t]):
            selling = {o["sym"] for o in orders}
            slots = p["n"] - (len(book["pos"]) - len(selling))
            for s in ranks:
                if slots <= 0:
                    break
                if s in book["pos"] or s in selling or book.get("banned", {}).get(s, "") > date:
                    continue
                rank = ranks.index(s) + 1
                gain = P["C"][s].iloc[t] / P["C"][s].iloc[t - p["window"] + 1] - 1
                orders.append(dict(side="BUY", sym=s, rank=rank,
                                   reason=f"#{rank} strongest steady uptrend: {gain:+.0%} in {p['window']} trading days, "
                                          f"smoothness {ind['r2'][s].iloc[t]:.2f} out of 1"))
                slots -= 1
        if p.get("weight") in WEIGHTED:
            selling = {o["sym"] for o in orders if o["side"] == "SELL"}
            kept = [s for s in ranks if s in book["pos"] and s not in selling]
            kept += [s for s in book["pos"] if s not in selling and s not in kept]
            book["pending_w"] = target_weights(ind, t, kept + [o["sym"] for o in orders if o["side"] == "BUY"], p)
            book["pending_lev"], book["risk_vol"] = target_lev(P, ind, t, book["pending_w"], p)
    elif p.get("mid_rank") and book["pos"]:
        # mid-cycle swap: a holding that fell far out of the ranking (but hasn't broken its trend, that's sold above)
        # goes; its money moves to the strongest stock not held, if the market trend is up
        top_k = int(round(p["n"] * p["mid_rank"]))
        # judged on the full ranking, liquidity included: letting holdings slide to $20M a day tested worse
        # (all stocks 113% -> 95%/yr in the same backtest), fading trading interest is a real warning sign
        held_ranks = ranks
        top = set(held_ranks[:top_k])
        selling = {o["sym"] for o in orders}
        cand = [s for s in ranks if s not in book["pos"] and s not in selling and book.get("banned", {}).get(s, "") <= date]
        for s in [s for s in book["pos"] if s not in top and s not in selling]:
            where = (f"now #{held_ranks.index(s) + 1}" if s in held_ranks else
                     (why_filtered(P, ind, t, s, p) or "no longer passes the filters"))
            orders.append(dict(side="SELL", sym=s, reason=f"dropped out of the top {top_k} ({where}): swapping it for a stronger stock"))
            if bool(ind["regime"].iloc[t]) and cand:
                j = cand.pop(0)
                rank = ranks.index(j) + 1
                gain = P["C"][j].iloc[t] / P["C"][j].iloc[t - p["window"] + 1] - 1
                orders.append(dict(side="BUY", sym=j, rank=rank, value=float(book["pos"][s]["shares"] * C.get(s, book["pos"][s]["last"])),
                                   reason=f"#{rank} strongest steady uptrend: {gain:+.0%} in {p['window']} trading days "
                                          f"(replacing {s}, which faded)"))
    if not is_rebalance:
        book["pending_w"] = None
        book.pop("pending_lev", None)
        if p.get("lev_sync") and book["pos"] and not orders:
            # between rebalances: holdings got wilder than the target allows -> trim all of them evenly at the open
            vals = {s: h["shares"] * h["last"] for s, h in book["pos"].items()}
            gross, eq = sum(vals.values()), equity_of(book, {})
            full = min(len(vals) / p["n"], 1.0)
            w = {s: v / gross * full for s, v in vals.items()} if gross > 0 else {}
            lv, vol = target_lev(P, ind, t, w, p)
            if w and eq > 0 and gross / eq > lv * full * (1 + p["lev_sync"]):
                book.update(pending_w=w, pending_lev=lv, risk_vol=vol,
                            pending_why=f"risk trim: holdings swing {vol or 0:.0%} a year, cutting stocks to {lv * full:.0%} of the account")
    book["pending"] = orders
    return ranks


def target_weights(ind, t, syms, p=PARAMS):
    """Share of the account for each stock: proportional to its trend score, capped at weight_cap.
    The weights add up to (stocks held / n), so empty slots stay in cash."""
    if not syms:
        return {}
    sc = ind["score"].iloc[t]
    raw = np.array([max(float(sc.get(s, np.nan)), 1e-9) if np.isfinite(sc.get(s, np.nan)) else 1e-9 for s in syms])
    raw = raw ** p.get("weight_pow", 1.0)
    if p.get("weight") in ("score_atr", "inv_atr"):   # size by risk like clenow: calm stocks get more, wild ones less
        ap = ind["atrp"].iloc[t]
        a = np.array([float(ap.get(s, np.nan)) for s in syms])
        a = np.where(np.isfinite(a) & (a > 0), a, np.nanmedian(a) if np.isfinite(a).any() else 1.0)
        raw = (raw if p["weight"] == "score_atr" else 1.0) / a
    w = raw / raw.sum() * min(len(syms) / p["n"], 1.0)
    cap = p.get("weight_cap")
    for _ in range(20):
        over = w > cap + 1e-12 if cap else np.zeros(len(w), bool)
        if not over.any():
            break
        extra = (w[over] - cap).sum()
        w[over] = cap
        under = w < cap
        if not under.any():
            break
        w[under] += extra * w[under] / w[under].sum()
    return {s: round(float(x), 6) for s, x in zip(syms, w)}


def execute(book, prices, date, equity_now, p=PARAMS, atr=None, retry=False):
    """Fill pending orders at the given prices (the next open, or the live price). Sells first, then buys.
    retry=True (live): an order whose stock has no live price yet (the first seconds after the open) stays pending
    for the next check instead of being dropped, and buys wait until the sells that fund them have filled."""
    has = lambda s: prices.get(s) is not None and np.isfinite(prices[s])
    waiting = []
    for o in [o for o in book["pending"] if o["side"] == "SELL"]:
        h = book["pos"].get(o["sym"])
        if h is None:
            continue
        if not has(o["sym"]):
            if retry:
                waiting.append(o)
            continue
        _sell(book, o["sym"], prices[o["sym"]], date, o["reason"], p)
    lev = p.get("lev_now", 1.0)
    w = book.pop("pending_w", None)
    if retry and (waiting or (w is not None and any(not has(s) for s in w if s in book["pos"] or
                                                     any(o["sym"] == s for o in book["pending"] if o["side"] == "BUY")))):
        if w is not None:
            book["pending_w"] = w             # the rebalance waits until every price it needs is in
        book["pending"] = waiting + [o for o in book["pending"] if o["side"] == "BUY"]
        return
    if w is not None and p.get("weight") in WEIGHTED:
        pl = book.pop("pending_lev", None)
        if pl is not None and not p.get("eqc_ma"):   # eqc_* (rejected brakes) keep their old path so old rounds reproduce
            lev = pl
        book.update(lev_set=lev, lev_set_on=date)
        _execute_weighted(book, prices, date, w, lev, p, why=book.pop("pending_why", None))
        book["pending"] = []
        return
    lev = swap_lev(book, p)
    slot = equity_now * lev / p["n"]
    borrow_room = equity_now * (lev - 1.0)
    pv = parked_value(book, prices)   # live keeps the held-back part in t-bills, not cash, so it counts as room too
    for o in [o for o in book["pending"] if o["side"] == "BUY"]:
        px = prices.get(o["sym"])
        if o["sym"] in book["pos"]:
            continue
        if px is None or not np.isfinite(px):
            if retry:
                waiting.append(o)
            continue
        target = o.get("value") or slot   # a mid-cycle replacement gets the money of the stock it replaces
        alloc = min(book["cash"] + pv + borrow_room, target)
        if lev <= 1:
            alloc = min(alloc, book["cash"])   # no borrowing: only spend cash that's actually there
        if alloc < 0.25 * target:
            break
        sh = alloc / (px * (1 + FEE))
        book["cash"] -= sh * px * (1 + FEE)
        a = atr.get(o["sym"]) if atr else None
        stop = px - p["trail_atr"] * a if p["trail_atr"] and a else px * (1 - p["trail_pct"]) if p.get("trail_pct") else None
        book["pos"][o["sym"]] = dict(shares=sh, entry=px, date=date, high=px, stop=stop, last=px, reason=o["reason"])
        book["trades"].append(dict(date=date, side="BUY", sym=o["sym"], price=round(px, 4), shares=round(sh, 4),
                                   reason=o["reason"]))
    book["pending"] = waiting


def _execute_weighted(book, prices, date, w, lev, p, why=None):
    """Rebalance to target weights: trim holdings that grew too big, top up ones that are too small, buy new ones."""
    ok = lambda s: prices.get(s) is not None and np.isfinite(prices[s])
    eq = equity_of(book, {s: prices[s] for s in book["pos"] if ok(s)})
    band, buys = p.get("band", 0.10), {o["sym"]: o for o in book["pending"] if o["side"] == "BUY"}
    for s, h in book["pos"].items():
        if s in w and ok(s):
            tgt, val = w[s] * eq * lev, h["shares"] * prices[s]
            if val - tgt > band * tgt:
                sh = (val - tgt) / prices[s]
                h["shares"] -= sh
                book["cash"] += sh * prices[s] * (1 - FEE)
                book["trades"].append(dict(date=date, side="TRIM", sym=s, price=round(prices[s], 4), shares=round(sh, 4),
                                           reason=why or f"grew past its target ({w[s] * lev:.0%} of the account): taking some profit"))
    avg_w = float(np.mean(list(w.values()))) if w else 1.0 / p["n"]
    pv = parked_value(book, prices)   # see execute(): the held-back part may sit in t-bills
    for s in list(w) + [x for x in buys if x not in w]:
        if not ok(s):
            continue
        px, h = prices[s], book["pos"].get(s)
        if h is None and s not in buys:
            continue
        tgt = w.get(s, avg_w) * eq * lev
        val = h["shares"] * px if h else 0.0
        if h and tgt - val <= band * tgt:
            continue
        alloc = min(book["cash"] + pv + (lev - 1.0) * eq, tgt - val)
        if lev <= 1:
            alloc = min(alloc, book["cash"])
        if alloc < (0.1 if h else 0.25) * tgt:
            continue
        sh = alloc / (px * (1 + FEE))
        book["cash"] -= sh * px * (1 + FEE)
        if h:
            h["entry"] = (h["entry"] * h["shares"] + px * sh) / (h["shares"] + sh)
            h["shares"] += sh
            book["trades"].append(dict(date=date, side="ADD", sym=s, price=round(px, 4), shares=round(sh, 4),
                                       reason=f"strong trend, below its target ({w.get(s, avg_w) * lev:.0%} of the account): adding"))
        else:
            book["pos"][s] = dict(shares=sh, entry=px, date=date, high=px, stop=px * (1 - p["trail_pct"]) if p.get("trail_pct") else None,
                                  last=px, reason=buys[s]["reason"])
            book["trades"].append(dict(date=date, side="BUY", sym=s, price=round(px, 4), shares=round(sh, 4),
                                       reason=buys[s]["reason"] + f"; sized at {w.get(s, avg_w) * lev:.0%} of the account"))


def _sell(book, s, px, date, reason, p=PARAMS):
    h = book["pos"].pop(s)
    cd = p.get("cooldown_days")
    if "safety net" in reason and p.get("stop_ban_days"):
        cd = p["stop_ban_days"]
    if cd and ("below" in reason or "safety net" in reason):  # the trend broke: move on, don't chase it back
        until = "9999-12-31" if cd == "forever" else (datetime.fromisoformat(date) + pd.Timedelta(days=cd)).date().isoformat()
        book.setdefault("banned", {})[s] = until
    elif p.get("swap_ban") and "dropped out of the top" in reason and px < h["entry"]:
        # a swap that lost money: don't buy that stock back for a while
        book.setdefault("banned", {})[s] = (datetime.fromisoformat(date) + pd.Timedelta(days=p["swap_ban"])).date().isoformat()
    book["cash"] += h["shares"] * px * (1 - FEE)
    pnl = h["shares"] * (px * (1 - FEE) - h["entry"] * (1 + FEE))
    book["trades"].append(dict(date=date, side="SELL", sym=s, price=round(px, 4), shares=round(h["shares"], 4),
                               pnl=round(pnl, 2), ret=round(px / h["entry"] - 1, 4), held_since=h["date"], reason=reason))


def check_stops(book, lows, opens, date):
    """Trailing stops as resting orders: fill at the stop, or the open if price gapped under it."""
    for s, h in list(book["pos"].items()):
        lo = lows.get(s)
        if h.get("stop") and lo is not None and np.isfinite(lo) and lo <= h["stop"]:
            op = opens.get(s, h["stop"])
            drop = 1 - h["stop"] / h["high"] if h.get("high") else 0
            _sell(book, s, min(op, h["stop"]) if np.isfinite(op) else h["stop"], date,
                  f"safety net: fell {drop:.0%} under its best close since buying")


def mark(book, closes, atr, p=PARAMS):
    for s, h in book["pos"].items():
        c = closes.get(s)
        if c is not None and np.isfinite(c):
            h["last"] = c
            h["high"] = max(h["high"], c)
            a = atr.get(s)
            if p["trail_atr"] and a and np.isfinite(a):
                h["stop"] = max(h["stop"] or 0, h["high"] - p["trail_atr"] * a)
            elif p.get("trail_pct"):
                tp = p["trail_pct"]
                for gain, tighter in p.get("trail_tiers") or []:   # e.g. [[0.5, 0.18]]: after +50%, an 18% net
                    if h["high"] >= h["entry"] * (1 + gain):
                        tp = min(tp, tighter)
                h["stop"] = max(h.get("stop") or 0, h["high"] * (1 - tp))


# ---------------------------------------------------------------- backtest

def own_form(lev, equity_hist, p=PARAMS):
    """The bot judges its own recent results: when its account is below its own N-day average (a losing stretch),
    it borrows less; when it is above, it may borrow a bit more. Off unless eqc_ma is set."""
    n = p.get("eqc_ma")
    if not n or len(equity_hist) < n:
        return lev
    avg = sum(equity_hist[-n:]) / n
    if equity_hist[-1] < avg:
        return min(lev, p.get("eqc_low", 1.0))
    return min(lev * p.get("eqc_boost", 1.0), p.get("eqc_cap", 2.0))


def lev_for(regime, spy_vol, p=PARAMS):
    """How much of the account to invest: no borrowing in a downtrend, more in calm markets, less in wild ones."""
    v = float(spy_vol) if spy_vol is not None else float("nan")
    if not np.isfinite(v):
        # no s&p swing number (a missing close, or a fresh state): take the most careful level, never borrow
        return float(min([L for _, L in p.get("vol_lev") or []] + [p.get("down_lev", 1.0), 1.0]))
    if p.get("spy_target"):   # r15 control: smooth version of the ladder, ignores the trend
        return float(np.clip(p["spy_target"] / max(v, 1e-6), p.get("lev_lo", 0.3), p.get("lev_hi", 1.0)))
    if not regime:
        return p.get("down_lev", 1.0)
    if p.get("vol_lev"):
        return next(L for thr, L in p["vol_lev"] if v < thr)
    return p.get("leverage", 1.0)


def swap_lev(book, p=PARAMS):
    """stock share for buys outside a rebalance (swaps, news replacements): with own-vol sizing that's the share set at
    the last rebalance, not the ladder's"""
    return book.get("lev_set", p.get("lev_now", 1.0)) if p.get("risk_target") else p.get("lev_now", 1.0)


def sleeve_vol(P, t, w, days=63):
    """how much the picks swing in a year if they were 100% of the account (last `days` of daily moves, correlations in)"""
    syms = [s for s in w if w[s] > 0 and s in P["C"].columns]
    if not syms:
        return None
    wv = np.array([w[s] for s in syms])
    wv = wv / wv.sum()
    X = P["C"][syms].iloc[max(t - days, 0):t + 1].pct_change().iloc[1:].fillna(0.0)
    v = float(np.sqrt(max(wv @ (X.cov().values * 252) @ wv, 0.0)))
    return v if np.isfinite(v) and v > 0 else None


def target_lev(P, ind, t, w, p=PARAMS):
    """share of the account for stocks: the fixed ladder (lev_for), or with risk_target set, whatever keeps the picks'
    swing at risk_target a year (barroso & santa-clara 2015), between lev_lo and lev_hi. returns (share, picks' swing)"""
    k = lev_for(bool(ind["regime"].iloc[t]), float(ind["spy_vol"].iloc[t]), p)
    v = sleeve_vol(P, t, w, p.get("risk_days", 63)) if p.get("risk_target") else None
    if v is None:
        return float(k), None
    own = float(np.clip(p["risk_target"] / v, p.get("lev_lo", 0.3), p.get("lev_hi", 1.0)))
    return (min(own, float(k)) if p.get("risk_cap_ladder") else own), round(v, 4)


def backtest(P, ind, p=PARAMS, start=260):
    book = new_book()
    dates = P["C"].index
    curve = []
    p = dict(p)
    cr = ind.get("cash_ret") if p.get("tbill_interest") else None
    cr = cr.to_numpy() if cr is not None else None
    for t in range(start, len(dates)):
        p["lev_now"] = own_form(lev_for(bool(ind["regime"].iloc[t - 1]), float(ind["spy_vol"].iloc[t - 1]), p),
                                [c[1] for c in curve], p)
        if book["cash"] < 0:  # interest on borrowed money, one trading day
            book["cash"] -= -book["cash"] * p.get("margin_rate", 0.06) / 252
        elif cr is not None:  # idle cash sits in bil like live, payouts included
            book["cash"] *= 1 + float(cr[t])
        row = lambda k: P[k].iloc[t].to_dict()
        opens, lows, closes = row("O"), row("L"), row("C")
        eq_prev = curve[-1][1] if curve else book["cash"]
        if book["pending"] or book.get("pending_w"):
            execute(book, opens, dates[t], eq_prev, p, ind["atr"].iloc[t - 1].to_dict())
        check_stops(book, lows, opens, dates[t])
        mark(book, closes, ind["atr"].iloc[t].to_dict(), p)
        curve.append((dates[t], equity_of(book, closes)))
        book.setdefault("expo", []).append(sum(h["shares"] * h["last"] for h in book["pos"].values()) / curve[-1][1])
        if t < len(dates) - 1:
            decide(book, P, ind, t, p, force_rebalance=(t == start))
    return book, curve


PRED_BUCKETS = [("Top 7 (what it buys)", 1, 7), ("Ranked 8-25", 8, 25), ("Ranked 26-100", 26, 100),
                ("Passed filters, ranked lower", 101, 10**6)]


def prediction_stats(P, ind, p=PARAMS, start=260, step=5, horizon=21):
    """How often stocks at each rank really rose over the next month, vs an average stock.
    This is the honest track record behind the bot's 'predictions'."""
    C = P["C"]
    fwd = (C.shift(-horizon) / C - 1)
    out = {name: [] for name, _, _ in PRED_BUCKETS}
    everyone = []
    for t in range(start, len(C) - horizon, step):
        ranks = ranking(P, ind, t, p)
        f = fwd.iloc[t]
        everyone.extend(f.drop("SPY").dropna().clip(-0.9, 3).tolist())
        for name, lo, hi in PRED_BUCKETS:
            out[name].extend(f[ranks[lo - 1:hi]].dropna().clip(-0.9, 3).tolist())
    summary = lambda xs: dict(n=len(xs), up=round(float(np.mean([x > 0 for x in xs])) * 100, 1),
                              avg=round(float(np.mean(xs)) * 100, 2), median=round(float(np.median(xs)) * 100, 2))
    res = {name: summary(xs) for name, xs in out.items() if xs}
    res["Average stock"] = summary(everyone)
    return dict(horizon_days=horizon, buckets=res)


# ---------------------------------------------------------------- simulator: replay real past markets

MARKETS = {  # by the S&P 500's average monthly move over the window
    "bull": "S&P 500 rose more than 1.5% a month",
    "choppy": "S&P 500 moved less than 1.5% a month either way",
    "bear": "S&P 500 fell more than 1.5% a month",
}
SIM_MONTHS = (1, 3, 6)


def classify(P, t0, days):
    spy = P["C"]["SPY"]
    monthly = (spy.iloc[t0 + days] / spy.iloc[t0]) ** (21 / days) - 1
    return "bull" if monthly > 0.015 else "bear" if monthly < -0.015 else "choppy"


def windows(P, months, start=260, step=5):
    """Every real past window of this length (starting each week), grouped by market type."""
    days = months * 21
    out = {k: [] for k in MARKETS}
    for t0 in range(start, len(P["C"]) - days - 1, step):
        out[classify(P, t0, days)].append(t0)
    return out


def run_window(P, ind, t0, days, names, p=PARAMS, pred=None):
    """Trade one real past window with $10,000, recording each day like the live dashboard would show it.
    The bot only uses data up to each day; the next days are hidden from it."""
    book = new_book()
    dates = P["C"].index
    spy0 = P["C"]["SPY"].iloc[t0]
    rets = P["C"].drop(columns=["SPY"]).pct_change().clip(-0.5, 1.0)
    ew = bot.START_CASH
    frames = []
    p = dict(p)   # replays at the live stock share, with idle cash in t-bills like backtest() (it used to run at 1.0x)
    cr = ind.get("cash_ret") if p.get("tbill_interest") else None
    cr = cr.to_numpy() if cr is not None else None
    decide(book, P, ind, t0, p, force_rebalance=True)
    for t in range(t0 + 1, t0 + days + 1):
        p["lev_now"] = lev_for(bool(ind["regime"].iloc[t - 1]), float(ind["spy_vol"].iloc[t - 1]), p)
        if cr is not None and book["cash"] > 0:
            book["cash"] *= 1 + float(cr[t])
        row = lambda k: P[k].iloc[t].to_dict()
        opens, lows, closes = row("O"), row("L"), row("C")
        eq_prev = frames[-1]["eq"] if frames else bot.START_CASH
        n_before = len(book["trades"])
        if book["pending"] or book.get("pending_w"):
            execute(book, opens, dates[t], eq_prev, p, ind["atr"].iloc[t - 1].to_dict())
        check_stops(book, lows, opens, dates[t])
        mark(book, closes, ind["atr"].iloc[t].to_dict(), p)
        ew *= 1 + float(np.nan_to_num(rets.iloc[t].mean()))
        eq = equity_of(book, closes)
        ranks = decide(book, P, ind, t, p) if t < t0 + days else ranking(P, ind, t, p)
        preds = []
        for i, s in enumerate(ranks[:10], 1):
            preds.append(dict(rank=i, sym=s, name=names.get(s, ""), gain90=round(float(P["C"][s].iloc[t] / P["C"][s].iloc[t - p["window"] + 1] - 1), 3),
                              smooth=round(float(ind["r2"][s].iloc[t]), 2)))
        frames.append(dict(
            date=dates[t], eq=round(eq, 2), spy=round(float(bot.START_CASH * P["C"]["SPY"].iloc[t] / spy0), 2), ew=round(ew, 2),
            regime=bool(ind["regime"].iloc[t]),
            hold=[dict(sym=s, name=names.get(s, ""), value=round(h["shares"] * h["last"], 2), gain=round(h["last"] / h["entry"] - 1, 4),
                       since=h["date"]) for s, h in book["pos"].items()],
            trades=[dict(x, name=names.get(x["sym"], "")) for x in book["trades"][n_before:]],
            plan=[dict(side=o["side"], sym=o["sym"], name=names.get(o["sym"], ""), reason=o["reason"]) for o in book["pending"]],
            preds=preds))
    return frames


def sim_summary(P, ind, ts, days, p=PARAMS):
    """How the bot did across every real past window of a type: the honest 'is this typical' numbers."""
    res, beat = [], 0
    p = dict(p)   # same stock share and t-bill interest as run_window
    cr = ind.get("cash_ret") if p.get("tbill_interest") else None
    cr = cr.to_numpy() if cr is not None else None
    for t0 in ts:
        book = new_book()
        decide(book, P, ind, t0, p, force_rebalance=True)
        eq = bot.START_CASH
        for t in range(t0 + 1, t0 + days + 1):
            p["lev_now"] = lev_for(bool(ind["regime"].iloc[t - 1]), float(ind["spy_vol"].iloc[t - 1]), p)
            if cr is not None and book["cash"] > 0:
                book["cash"] *= 1 + float(cr[t])
            row = lambda k: P[k].iloc[t].to_dict()
            if book["pending"] or book.get("pending_w"):
                execute(book, row("O"), P["C"].index[t], eq, p)
            check_stops(book, row("L"), row("O"), P["C"].index[t])
            mark(book, row("C"), ind["atr"].iloc[t].to_dict(), p)
            eq = equity_of(book, row("C"))
            if t < t0 + days:
                decide(book, P, ind, t, p)
        r = eq / bot.START_CASH - 1
        spy = P["C"]["SPY"].iloc[t0 + days] / P["C"]["SPY"].iloc[t0] - 1
        res.append(r)
        beat += r > spy
    res = sorted(res)
    q = lambda f: round(res[int(f * (len(res) - 1))] * 100, 1)
    return dict(windows=len(res), profitable=round(100 * sum(x > 0 for x in res) / len(res)), beat_spy=round(100 * beat / len(res)),
                median=q(0.5), p10=q(0.1), p90=q(0.9)) if res else None


def build_sim(P, ind, names, out, per_type=6):
    """Pre-build simulator runs for the hosted dashboard: market type x length, a few real windows each."""
    index = {}
    for months in SIM_MONTHS:
        days = months * 21
        groups = windows(P, months)
        for kind, ts in groups.items():
            if not ts:
                continue
            pick = [ts[int(i * (len(ts) - 1) / max(per_type - 1, 1))] for i in range(min(per_type, len(ts)))]
            pick = sorted(set(pick))
            summary = sim_summary(P, ind, ts, days)
            runs = []
            for k, t0 in enumerate(pick, 1):
                frames = run_window(P, ind, t0, days, names)
                name = f"scansim_{kind}_{months}_{k}.json"
                _dump(os.path.join(out, name), dict(kind=kind, months=months, start=P["C"].index[t0], frames=frames),
                      default=float, separators=(",", ":"))
                runs.append(dict(file=name, start=P["C"].index[t0], end=frames[-1]["date"],
                                 bot=round(frames[-1]["eq"] / bot.START_CASH * 100 - 100, 1),
                                 spy=round(frames[-1]["spy"] / bot.START_CASH * 100 - 100, 1)))
            index[f"{kind}_{months}"] = dict(kind=kind, months=months, about=MARKETS[kind], runs=runs, summary=summary)
    return index


def benchmarks(P, start=260):
    """SPY buy-and-hold, and an equal-weight index of the same universe (carries the same survivorship bias)."""
    C = P["C"].iloc[start:]
    spy = C["SPY"] / C["SPY"].iloc[0] * bot.START_CASH
    rets = C.drop(columns=["SPY"]).pct_change().clip(-0.5, 1.0)
    ew = (1 + rets.mean(axis=1).fillna(0)).cumprod() * bot.START_CASH
    return list(zip(C.index, spy)), list(zip(C.index, ew))


def stats(curve):
    v = np.array([x[1] for x in curve], dtype=float)
    r = np.diff(v) / v[:-1]
    years = len(v) / 252
    peak = np.maximum.accumulate(v)
    yearly = {}
    for (d, x) in curve:
        yearly.setdefault(d[:4], [x, x])[1] = x
    return dict(total=round((v[-1] / v[0] - 1) * 100, 1), cagr=round(((v[-1] / v[0]) ** (1 / years) - 1) * 100, 1),
                maxdd=round(((v / peak) - 1).min() * 100, 1),
                sharpe=round(r.mean() / r.std() * math.sqrt(252), 2) if r.std() else None,
                worst_year=round(min((b / a - 1) * 100 for a, b in yearly.values()), 1),
                final=round(v[-1], 2))


# ---------------------------------------------------------------- learning: re-tune itself from the past year

LEARN_GRID = [(n, w, ew) for n in (5, 7, 10) for w in (60, 90, 120) for ew in (3, 4, 6)]  # stocks, trend days, weeks
LEARN_LOOKBACK = 252   # trading days of experience it learns from (12 months tested best; 6 and 24 were unreliable)
LEARN_EVERY = 28       # calendar days between re-tunes (monthly)


def learn(P=None, base=PARAMS):
    """Replay the last 12 months with each of 27 setting combos and pick the one that made the most.
    Walk-forward tested on 9 years: 50.5%/yr vs 41.3% fixed (600 biggest), 33.9% vs 32.8% (all stocks)."""
    if P is None:
        P = load_panel([u["symbol"] for u in universe()], "5y")
    start = len(P["C"]) - LEARN_LOOKBACK - 1
    inds, table = {}, []
    for n, w, ew in LEARN_GRID:
        p = dict(base, n=n, window=w, every_weeks=ew)
        if w not in inds:
            inds[w] = indicators(P, p)
        book, curve = backtest(P, inds[w], p, start=start)
        v = np.array([c[1] for c in curve])
        r = v[1:] / v[:-1] - 1
        table.append(dict(n=n, window=w, every_weeks=ew, ret=round(float(v[-1] / v[0] - 1) * 100, 1),
                          maxdd=round(float((v / np.maximum.accumulate(v) - 1).min()) * 100, 1),
                          sharpe=round(float(r.mean() / r.std() * math.sqrt(252)), 2) if r.std() else None))
    table.sort(key=lambda x: -x["ret"])
    return dict(at=int(time.time()), since=P["C"].index[start], until=P["C"].index[-1], best=table[0], table=table)


def journal(book):
    """Look back at its own closed trades: what worked, what didn't, and the patterns behind the losses.
    one definition (D8): a trade is a round trip from the audit ledger (buy to final sell, trims included)"""
    try:
        import audit
        rows = audit.ledger(book["trades"], FEE)["rows"]
        names = audit.exits_for(PARAMS)
    except Exception:
        return dict(trades=0, lessons=["The trade review is unavailable right now (the audit ledger didn't load)."])
    if not rows:
        return dict(trades=0, lessons=["No closed trades yet. Lessons appear after its first sells."])
    # ledger row: sym, opened, closed, days, cost, entry, exit, pnl, ret, exit kind, ...
    rets = lambda rs: [r[8] for r in rs if r[8] is not None]
    avg = lambda rs: round(float(np.mean(rets(rs))) * 100, 1) if rets(rs) else None
    wins = [r for r in rows if r[7] > 0]
    losses = [r for r in rows if r[7] <= 0]
    quick = [r for r in losses if r[3] <= 10]
    by_kind = {}
    for r in rows:
        by_kind.setdefault(r[9], []).append(r)
    lessons = []
    if wins and losses:
        lessons.append(f"Average win {avg(wins):+.1f}% vs average loss {avg(losses):+.1f}%: momentum works by letting winners run.")
    if quick:
        lessons.append(f"{len(quick)} of {len(losses)} losses were sold within 10 days of buying: trends that broke right "
                       "away. The 90-day rebuy ban stops it chasing those stocks again.")
    for k, rs in by_kind.items():
        if avg(rs) is not None:
            lessons.append(f"Closed because '{names.get(k, k)}': {len(rs)} time{'s' if len(rs) != 1 else ''}, average trip {avg(rs):+.1f}%.")
    trip = lambda r: dict(sym=r[0], held_since=r[1], date=r[2], pnl=r[7], ret=r[8], reason=names.get(r[9], r[9]))
    ok = [r for r in rows if r[8] is not None]
    return dict(trades=len(rows), win_rate=round(100 * len(wins) / len(rows), 1), avg_win=avg(wins), avg_loss=avg(losses),
                best=[trip(r) for r in sorted(ok, key=lambda r: -r[8])[:3]],
                worst=[trip(r) for r in sorted(ok, key=lambda r: r[8])[:3]], lessons=lessons, src="ledger")


def stock_share(p=PARAMS):
    """the fixed stock share when every ladder level and the downtrend level agree, else None"""
    lv = {float(L) for _, L in p.get("vol_lev") or []} | {float(p.get("down_lev", 1.0))}
    return lv.pop() if len(lv) == 1 else None


def share_words(x):
    """0.75 -> ("3/4", "1/4"): the stock share in words, from the number"""
    from fractions import Fraction
    if x is None:
        return None, None
    if x >= 1:
        return "all", "none"
    f = Fraction(x).limit_denominator(10)
    return f"{f.numerator}/{f.denominator}", f"{f.denominator - f.numerator}/{f.denominator}"


_SH = stock_share()
_SW, _RW = share_words(_SH)
_EXPL = "exploratory backtest, Dec 6 (code not committed first)"

RULES = [
    dict(id="r15-dial-075", status="live", kept=True,
         rule=f"{_SW} of the account in stocks, {_RW} in T-bills, no borrowing. My pick from the round 15 menu on Dec 6, for more "
              "profit with deeper drops. It takes effect at the next full rebalance.",
         source="Round 15 menu, Dec 6 2026: the fixed rows (0.4x to 1.0x of the account in stocks) of research/exploratory/r15a.log, "
                "mean of 20 timings x 2 datasets, AI judge and T-bill interest on",
         evidence=f"{_EXPL}; today's stock list (too rosy). 0.75x row: all stocks 61.9%/yr, 600 biggest 34.5%/yr, average worst "
                  "drop -22.9% / -24.9%, worst month -16.1% / -19.4%. The old 0.5x row: 41.9% / 23.9%/yr with -15.6% / -16.9% drops. "
                  "More profit for deeper drops, not a free lunch. A proper confirmation round comes later."),
    dict(id="r15-tbill-interest", status="live", kept=True, rule="Count the T-bill interest: BIL's price stays flat at about $91 and pays its interest as a monthly cash payout. The paper account now collects those payouts, and only moves as much out of T-bills as the day's buys need (it used to pull everything out and park it straight back, paying the spread twice).",
         source="Found by checking BIL's real payouts, Dec 6 2026",
         evidence="Accounting, not a strategy change: a real account gets these payouts. How much it adds: tested in round 15 (exploratory), not confirmed yet. Before this fix the T-bill part earned about 0% on paper."),
    dict(id="r15-exposure-rules", status="dropped", kept=False, rule="Smarter exposure: size the stock part by how much the picks themselves swing (Barroso & Santa-Clara), by how much the S&P 500 swings (Moreira & Muir), or with a calm / normal / wild ladder, instead of a fixed share.",
         source="Round 15, Dec 6 2026 (exploratory)", evidence="Tested in round 15 (exploratory), not shipped."),
    dict(id="r15-hold-up-jumps", status="dropped", kept=False, rule="Let a holding that jumped UP 25%+ in a day (usually earnings) keep its spot instead of being swapped out the next morning.",
         source="Round 15, Dec 6 2026 (exploratory)", evidence="Tested in round 15 (exploratory), not shipped."),
    dict(id="r15-picks-sizes-exits", status="dropped", kept=False, rule="Other picks, bet sizes and exits: hold 5 stocks; max 25% in one stock; gentler bets (score^0.5); size by risk (score per ATR, or Clenow's 1/ATR); sell only after 2 closes under the 100-day line; AI judge veto 30%; judge blocks buys only.",
         source="Round 15, Dec 6 2026 (exploratory)", evidence="Tested in round 15 (exploratory), not shipped."),
    dict(id="dip-sleeve", status="considered", kept=False, rule="Buy-the-dip add-on: use part of the idle T-bill money to buy short dips in strong stocks.",
         source="research/sleeve.py, Dec 6 2026 (exploratory); research/sleeve_decision.json",
         evidence="Buy-the-dip add-on: tested Dec 6 (exploratory), rejected. Every finalist failed its first gate on both datasets, so the idle part stays in T-bills."),
    dict(id="stock-volume-fade-exit", status="considered", kept=False, rule="Volume-fade exit (from a viral trading-bot post): sell a holding when its 5-day average dollar volume falls 60%+ under its 20-day average at entry.",
         source="Lee & Swaminathan (2000)",
         evidence="Considered, not used, not tested: low-volume winners tend to keep running longer (Lee & Swaminathan 2000), so this would likely cut the wrong stocks."),
    dict(id="r16-gap-guard", status="untested", kept=False, rule="Gap guard: skip (or wait a day on) a buy whose open is more than 3-8% above the close the decision used.",
         source="Queued for the next round (R16)", evidence="Not tested yet. The backtest has opens, so it can be tested."),
    dict(id="r14-half-tbills", status="replaced", kept=False, rule=f"(Replaced Dec 6 by {_SW} stocks.) Safety first: half the account in stocks, half in T-bills, no borrowing.",
         source="Training round 14, Nov 5 2026 (440 backtests on the live engine), after the account fell 28% in a week at 2x",
         evidence="Half stocks / half T-bills: all stocks 36%/yr, 600 biggest 24%/yr (S&P 500 about 15%), average worst drop -17% (was -53% / -51%), worst month -12% / -10% (was -45% / -38%). No setup avoided down months: even this one was down in 36-43% of months. Tighter safety nets (10%, 15%) made things worse, not safer: they sell on normal dips and miss the rebound. No borrowing at full size: 48-76%/yr with -31% drops (the next step up if more risk is wanted)."),
    dict(id="r13-judge-veto", status="live", kept=True, rule="AI judge veto: a machine-learning model (LightGBM, 17 signals per stock, trained on about 200,000 past stock-months) rates every stock that passes the filters, and the bot won't buy or keep the 20% it rates worst.",
         source="Training round 13, Oct 29 2026 (400 backtests on the live engine, judge trained walk-forward so it never saw the future it was graded on)",
         evidence="Veto worst 20%: all stocks 135% to 136%/yr (ahead in 65% of timings), 600 biggest 83.2% to 83.1% (a tie), worst drops unchanged. Letting the judge pick the stocks itself collapsed returns (all stocks 135% to 7%/yr, worst drop -73%): it learned that wild stocks land in the top 10% most often, but they also crash most often. Blends of judge and trend score: 72-113%/yr, all worse. A bigger veto (40%) helped all stocks (+7) but hurt the 600 biggest (-2), so it was rejected."),
    dict(id="base-universe", status="live", kept=True, rule="Scan every US stock worth $2B+ and priced $5+ each morning (~2,100 stocks).",
         source="Nasdaq's full stock list", evidence="Covers the whole market, not one company."),
    dict(id="base-rank", status="live", kept=True, rule="Rank by how fast and how steadily each stock climbed over 90 trading days.",
         source="Clenow, 'Stocks on the Move'; Jegadeesh & Titman (momentum); Da, Gurun & Warachka ('frog in the pan')",
         evidence="Its top picks gained +2.8% to +3.4% a month on average vs +1.6% to +1.8% for an average stock."),
    dict(id="base-uptrend-filters", status="live", kept=True, rule="Only buy stocks above their 100-day average, within 25% of their 52-week high, with enough trading.",
         source="Clenow; George & Hwang (52-week high)", evidence="Keeps it to stocks already in healthy uptrends."),
    dict(id="base-liquidity-jump", status="live", kept=True, rule="Only stocks trading $50M+ a day, and skip any that jumped 25%+ in a single day lately (news spikes, not trends).",
         source="Clenow (jump filter); training round, Oct 20 2026",
         evidence="Mean over 20 rebalance timings, with leverage: all stocks 35% to 70%/yr (ahead in 95% of timings, both halves of the test, smaller worst drop); 600 biggest 46% to 51%/yr (ahead in 80%). The middle setting was chosen, not the luckiest one."),
    dict(id="regime-200d", status="live", kept=True, rule="Only buy while the S&P 500 is above its 200-day average; otherwise wait in cash.",
         source="Faber's 10-month rule; O'Neil's 'M' in CAN SLIM; Daniel & Moskowitz on momentum crashes",
         evidence="Without it the worst year in the 9-year test went from -9% to -30%."),
    dict(id="hold-7-rebalance", status="live", kept=True, rule="Hold the 7 strongest and rebalance every 4 weeks. More holdings earned less: 10, 15 and 20 stocks made 15%, 16% and 13% a year vs 22% for 7 (all stocks), and 23%, 16% and 14% vs 33% (600 biggest).",
         source="Tested here, averaged over 20 rebalance timings", evidence="Weekly rebalancing earned far less (12%). 'As many as it needs' (holding every stock above a score bar) also earned less than 7."),
    dict(id="score-weights", status="live", kept=True, rule=f"Bet more on the strongest: each stock's share follows its trend score, capped at {PARAMS['weight_cap']:.0%} of the stock part in one stock"
              + (f" (at most {PARAMS['weight_cap'] * _SH:.1%} of the account)" if _SH else "") + ", resized at every rebalance.",
         source="Tested here, averaged over 20 rebalance timings", evidence="Beat equal amounts in 85% of timings (all stocks: 21.7% to 25.8%/yr) and 100% (600 biggest: 33.4% to 36.9%). Still ahead with 3x the trading costs."),
    dict(id="daily-swap-top21", status="live", kept=True, rule="Swap out fading stocks between rebalances: each morning, a holding that dropped out of the top 21 is sold at the open and its money goes straight into the strongest stock the bot doesn't own.",
         source="Research workflow, Oct 22 2026 (entries and exits); code audited for look-ahead",
         evidence="Mean of 20 timings vs the rules before it: all stocks 81% to 99%/yr with the worst drop -44% to -38%; 600 biggest 57% to 59%/yr with the worst drop -48% to -44%. Losses shrank at every nearby setting on both datasets; the profit gain is large on all stocks and small on the 600 biggest."),
    dict(id="park-tbills", status="live", kept=True, rule="Idle cash never sits still: whenever money is waiting (empty slots, or the market trend is down), it goes into a T-bill ETF (BIL) and comes back out the moment the bot needs it to buy stocks.",
         source="Research workflow, Oct 22 2026 (defensive assets); audit and robustness checks passed",
         evidence="The first test left out BIL's monthly payouts, so it undercounted the interest. How much it adds with them: tested in round 15 (exploratory), not confirmed yet. Rotating into bonds or gold instead helped on one dataset only, so it was left out."),
    dict(id="safety-net-25", status="live", kept=True, rule="Safety net, checked every 30 seconds: sell a holding the moment it falls 25% under its best close since buying, then don't rebuy it for 90 days.",
         source="Tested here, averaged over 20 rebalance timings", evidence="With score weights: 25.8% to 29.8%/yr and worst drop -51% to -41% (all stocks); 36.9% to 39.2%/yr (600 biggest). It triggers only a few times a year."),
    dict(id="monthly-learning-switch", status="dropped", kept=False, rule="Monthly learning that switches to whatever settings won over the last 12 months.",
         source="Walk-forward test over 4 rebalance timings", evidence="30-31%/yr vs 49% for the fixed rules (all stocks) and 37-39% vs 39% (600 biggest). Its earlier win was luck of one timing. It now runs as a monthly report only."),
    dict(id="r11-smart-borrow-1.5x", status="replaced", kept=False, rule="(Replaced by round 14: no borrowing.) Smart borrowing: while the S&P 500 trend is up, invest 1.5x the account when the market is calm (S&P 500 20-day swings under 15% a year), 1.25x when normal, and no borrowing when it's wild (over 25%) or the trend is down. 6% a year interest on what's borrowed.",
         source="Training round, Oct 21 2026 (mean over 20 rebalance timings)",
         evidence="vs flat 1.25x: all stocks 70% to 81%/yr, 600 biggest 51% to 58%/yr, ahead in 100% of timings. Average worst drop deepens from -39%/-44% to -44%/-48%: more profit for more risk, taken only when markets are calm. Flat 1.5x made about the same but with deeper drops."),
    dict(id="sector-limits", status="dropped", kept=False, rule="Sector limits (at most 2-3 stocks from one industry).", source="Training round, Oct 21 2026",
         evidence="Helped on all stocks (+3%/yr with a cap of 3) but hurt on the 600 biggest (-2%/yr). Not reliable."),
    dict(id="news-check", status="live", kept=True, rule="Read company news and SEC filings for every holding and the next candidates: serious red flags (bankruptcy, delisting, restatement, going concern, fraud action, FDA rejection) block buys and sell holdings; warnings (offerings, guidance cuts, short reports) block buys and sell only if the price falls 5%+ vs the market.",
         source="Chan 2003; Tetlock et al. 2008; Loughran & McDonald 2011; event studies on offerings, restatements, bankruptcy",
         evidence="Bad news drifts for weeks; good news is priced in within hours, so good news only breaks ties. Not backtested here (no free headline history); a protective rule."),
    dict(id="live-rescan-30s", status="live", kept=True, rule="Rescan all ~2,100 stocks (including 440+ foreign companies listed in the US) with live prices every 30 seconds: live leaderboard, today's movers, sell-line and safety-net warnings.",
         source="Your request", evidence="Re-ranking or swapping buys at the open did not beat the tested daily rules (24-26% vs 24%/yr; 35-41% vs 38%), so the rescan watches and reports but the daily rules decide."),
    dict(id="check-holdings-30s", status="live", kept=True, rule="Check every holding every 30 seconds during market hours using live prices.",
         source="Your request", evidence="Fast fills at the open and the safety net acts within 30 seconds; buys and rebalances still follow the tested daily rules."),
    dict(id="exit-ma-ban", status="live", kept=True, rule="Sell the morning after a holding closes below its 100-day average, then move on: no rebuying it for 90 days.",
         source="Clenow's exit; tested here", evidence="The 90-day ban cost nothing; banning forever cost 2-4% a year."),
    dict(id="tight-stops", status="dropped", kept=False, rule="Tight stops: sell on a 10-20% dip from the high, a 5-12% drop in one day, or an 8-15% loss from the buy price.", source="Common trading advice",
         evidence="Every version earned less, most of them far less (3-18% a year vs 22% on all stocks): strong stocks dip and recover, and the bot ends up selling low."),
    dict(id="refill-slots", status="dropped", kept=False, rule="Refill a freed slot right away with the next-best stock instead of waiting for the rebalance.", source="Tested here",
         evidence="About the same return with a deeper worst drop (-39% vs -35%)."),
    dict(id="portfolio-stop", status="dropped", kept=False, rule="Portfolio stop: sell everything after the account falls 15-20% from its peak.", source="Tested here",
         evidence="15%: 24% to 15%/yr; 20%: 24% to 23%/yr. It sold near bottoms and missed the rebounds."),
    dict(id="rank-52w-high", status="dropped", kept=False, rule="Rank by nearness to the 52-week high alone.", source="George & Hwang",
         evidence="About 0% a year as a stand-alone ranking."),
    dict(id="borrow-flat", status="dropped", kept=False, rule="Borrow 1.5x or 1.75x all the time, whatever the market mood.", source="Training round, Oct 20 2026",
         evidence="More profit (all stocks 35% to 39-42%/yr) but the average worst drop went from -42% to -48% and -54%. Too much risk."),
    dict(id="more-stocks", status="dropped", kept=False, rule="Hold many more stocks (10, 15, 20, 30), also with extra weight on the strongest.", source="Training rounds, Oct 20-21 2026",
         evidence="Every step up earned less with today's rules: 72%, 65%, 58%, 48% vs 81%/yr (all stocks); 52%, 46%, 41%, 35% vs 58% (600 biggest). Losses shrink a little too, but 7 makes the most money."),
    dict(id="drawdown-brake", status="dropped", kept=False, rule="Brake: stop borrowing after the account falls 10-20% from its peak.", source="Training round, Oct 21 2026",
         evidence="Cut the average worst drop from -44% to -37/-40% but gave up 16-18 points a year (all stocks) and 7-10 (600 biggest)."),
    dict(id="profit-lock", status="dropped", kept=False, rule="Profit lock: once the account reaches a new high, never let it fall back below it (or below 50-90% of the gain): sell everything when it dips under that line.",
         source="Training round, Oct 22 2026 (your request)",
         evidence="Locking 100% of gains: 81% to 26%/yr (all stocks) and 58% to 20% (600 biggest), and the worst drop barely improved. It sold on every dip, sat in cash, and missed the rebounds. Locking 50% only after a +10% gain cost 6-10 points a year. The 25% safety net per stock is the version that tested well."),
    dict(id="r10-borrow-2x", status="replaced", kept=False, rule="(Replaced by round 14 after the -28% week.) Higher risk, chosen by Iyan (Oct 27): borrow 2x when the S&P 500 swings under 15% a year, 1.5x up to 25%, none above that or in a downtrend.",
         source="Training round 10 (960 backtests on the live engine)",
         evidence="vs 1.5x/1.25x: all stocks 97% to 124%/yr, 600 biggest 59% to 72%/yr, ahead in 100% of timings, same return per unit of risk. The cost: average worst drop -38% to -47% (all) and -44% to -54% (600 biggest), worst single month about -35%. 2x is the most a US broker lends overnight."),
    dict(id="r12-jump-25", status="live", kept=True, rule="Jump filter loosened to 25% (was 20%): stocks that jumped up to 25% in one day can still be bought.",
         source="Training round 12, Oct 28 2026 (520 backtests on the live engine, with 2x borrowing)",
         evidence="All stocks 124% to 135%/yr (ahead in 75% of timings), 600 biggest 72% to 83% (100%); return per unit of risk rose on both. Worst drop -47% to -53% on all stocks but -54% to -51% on the 600 biggest. Rejected in the same round: 20% or 30% safety nets, 70/120-day trends, stricter liquidity or 52-week-high filters, swapping later (top 24)."),
    dict(id="r11-borrow-1.75", status="dropped", kept=False, rule="More borrowing in calm markets: 1.75x when the S&P 500 swings under 15% a year, 1.4x up to 25%, none above that or in a downtrend.",
         source="Training rounds 10-11, Oct 26-27 2026 (1,360 backtests on the live engine)",
         evidence="vs 1.5x/1.25x: all stocks 97% to 111%/yr, 600 biggest 59% to 66%/yr, ahead in 100% of timings; average worst drop -38% to -43% and -44% to -50%, back to about the risk level before the daily swaps. Every nearby setting also won, and it still wins at 10% interest on borrowed money. Borrowing 2x with 5 stocks earned more (135%) but with -52% to -57% drops: rejected."),
    dict(id="r9-self-correction", status="dropped", kept=False, rule="Self-correction by results: borrow less after a losing stretch, ban stocks that lost money, tighten the net on big winners.",
         source="Training round 9, Oct 25 2026", evidence="Each cost more profit than it saved (e.g. borrowing less when losing: 97% to 83-85%/yr). The bot learns through the rules that tested well: the 90-day ban after a broken trend, the safety net, and daily swaps out of fading stocks."),
    dict(id="earnings-dodge", status="dropped", kept=False, rule="Dodge earnings: sell a holding before its earnings report (or don't buy one that reports within days), or favor stocks that just beat estimates / drop ones that just missed.",
         source="Training round, Oct 23 2026, using 10 years of Nasdaq earnings dates and surprises (137,846 reports)",
         evidence="Selling before earnings cut returns from 99% to 59%/yr (all stocks) and 59% to 40% (600 biggest): momentum stocks make much of their money on earnings day. Skipping buys near earnings, chasing beats and dropping misses all did the same or worse. The bot holds through earnings and shows the next report date."),
    dict(id="breadth-residual-volscale", status="dropped", kept=False, rule="Market breadth (share of stocks above their 200-day average) as the regime or the borrowing signal; ranking by a stock's own move after removing the market's (residual momentum); scaling exposure by the bot's own recent volatility.",
         source="Research workflow, Oct 22 2026",
         evidence="None beat the current rules on both datasets. Volatility scaling cut losses on all stocks but cost profit; breadth-based borrowing only added risk; residual momentum lost on the 600 biggest."),
    dict(id="blend-windows", status="dropped", kept=False, rule="Blend 60, 90 and 120-day trends into one ranking.", source="Training round, Oct 22 2026",
         evidence="Lost on all stocks (61-75% vs 81%/yr) and was mixed on the 600 biggest (56-59% vs 58%)."),
    dict(id="regime-sell-all", status="dropped", kept=False, rule="Sell everything the day the S&P 500 drops below its 200-day average.", source="Training round, Oct 21 2026",
         evidence="Earned less (78% vs 81%/yr, 52% vs 58%) with the same or deeper drops: it sold into dips that recovered."),
    dict(id="reddit-hold-style", status="dropped", kept=False, rule="Reddit advice on top of the live rules: buy when the S&P is 20%+ off its high, ignore the market trend, never trim winners, hold through drops (no safety net, slow exits), or spread over 20 stocks.",
         source="Reddit round, Dec 8 2026 (r/StockMarket, r/investing_discussion)",
         evidence="Every one earned less than the live rules (62%/yr all stocks, 35%/yr 600 biggest): 60/32, 46/31, 51/32 and 40/24%/yr. Holding through drops also took the worst drop from -29% to -43%. Buying in crashes changed nothing."),
    dict(id="reddit-concentrate", status="dropped", kept=False, rule="Concentrate: hold 3 stocks, 1 stock, or the full YOLO (1 stock, the whole account, no market filter, no safety net).",
         source="Reddit round, Dec 8 2026",
         evidence="3 stocks: 58%/yr (worse) and 42%/yr (better) with the worst drop -37%. 1 stock: 73% and 34%/yr, worst drop -67%. YOLO: 131% and 39%/yr, but lost up to 70% along the way, and that's on data that leaves out companies that went bust."),
    dict(id="idle-reversal", status="dropped", kept=False, rule="Put the idle T-bill cash into a weekly 'buy last week's 10 biggest losers' trade instead.",
         source="Short-term round, Dec 9 2026",
         evidence="More gain (69% vs 62%/yr all stocks, 39% vs 35%/yr 600 biggest, capped at 25% of the account, realistic costs) but the worst drop went from -29% to -33% and -40%. Just putting more of the account into the bot's own picks (1.0x) gains more for a smaller drop, so this was dropped."),
    dict(id="reddit-52w-low", status="dropped", kept=False, rule="Buy stocks sitting at their 52-week low, sell each at +5% or +10%, no stop loss.",
         source="Reddit round, Dec 8 2026",
         evidence="11-13%/yr on all stocks and 7-8%/yr on the 600 biggest: less than just holding the S&P 500 (18% and 12%/yr), and that's before counting the bankrupt stocks the data leaves out."),
]
REALITY = ("Paper money only. The tests use today's list of stocks, which leaves out companies that collapsed, so real "
           "results would be lower. The bot's top picks rose about as often as an average stock (54-57% of months); "
           "what sets it apart is that its winners win bigger. A study of 19,646 day traders (Chague et al.) found 97% of those "
           "who kept at it lost money: be skeptical of any strategy, including this one.")


# ---------------------------------------------------------------- live paper trading (run every few minutes)

STATE_FILE = os.environ.get("ISB_STATE") or os.path.join(HERE, "scanner_state.json")   # local test runs point this at a copy
FLAGS = os.path.dirname(os.path.abspath(STATE_FILE)) if os.environ.get("ISB_STATE") else HERE   # .alert/.changed live next to the state, so test copies never touch the repo
CI = os.environ.get("GITHUB_ACTIONS") == "true"


def _live_prices(symbols):
    """Latest price and today's low for each symbol, from 5-minute bars."""
    def get(sym):
        try:
            bars, quote = bot.fetch_bars(sym, "1m", "1d")  # 1-minute bars: the freshest free price
            if not bars:
                return sym, None
            return sym, dict(price=quote or bars[-1]["c"], low=min(b["l"] for b in bars), open=bars[0]["o"],
                             t=bars[-1]["t"])
        except Exception:
            return sym, None
    with ThreadPoolExecutor(8) as ex:
        return {s: v for s, v in ex.map(get, symbols) if v}


def market_snapshot(symbols, batch=20, threads=10):
    """Live price and today's high/low for every symbol, ~20 per request via Yahoo's spark endpoint
    (about 3 seconds for all ~2,100). Nasdaq's all-stocks list is a day stale, so it isn't used for live prices."""
    def get(chunk):
        url = ("https://query1.finance.yahoo.com/v8/finance/spark?symbols=" + ",".join(chunk) +
               "&range=1d&interval=1m")
        for k in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    data = json.load(r)
                out = {}
                for sym, v in data.items():
                    closes = [c for c in (v.get("close") or []) if c is not None]
                    if closes:
                        out[sym] = dict(price=closes[-1], prev=v.get("chartPreviousClose"),
                                        high=max(closes), low=min(closes), t=(v.get("timestamp") or [0])[-1])
                return out
            except Exception:
                time.sleep(1 + k)
        return {}
    chunks = [symbols[i:i + batch] for i in range(0, len(symbols), batch)]
    with ThreadPoolExecutor(threads) as ex:
        res = list(ex.map(get, chunks))
    return {k: v for r in res for k, v in r.items()}


def _today_numbers(st, eq, spy_now, today):
    """Today's profit: equity now vs. the last equity recorded on an earlier day (or the starting cash)."""
    prev_days = sorted(d for d in st.get("days", {}) if d < today)
    start_eq = st["days"][prev_days[-1]][0] if prev_days else bot.START_CASH
    prev_spy = st["days"][prev_days[-1]][1] if prev_days else (st.get("spy_close") if st.get("scan_date", today) < today else None)
    spy_pct = (spy_now / prev_spy - 1) if (spy_now and prev_spy) else None
    return dict(date=today, start_equity=round(start_eq, 2), pnl=round(eq - start_eq, 2),
                pct=round(eq / start_eq - 1, 5), spy_pct=round(spy_pct, 5) if spy_pct is not None else None)


def prices_spy_pct(live, st):
    spy = live.get("SPY")
    prev = st.get("spy_close") if st.get("scan_date", "") < datetime.now(bot.ET).date().isoformat() else None
    return (spy["price"] / prev - 1) if spy and prev else None


def next_rebalance(day, p=PARAMS):
    """The next date (after today) when the bot does its full rebalance."""
    d = datetime.fromisoformat(day)
    for k in range(1, 7 * max(1, p.get("every_weeks", 1)) + 8):
        x = d + pd.Timedelta(days=k)
        if x.weekday() == p["rebalance_day"] and (p.get("every_weeks", 1) == 1 or
                                                   x.isocalendar()[1] % p["every_weeks"] == p.get("phase", 0) % p["every_weeks"]):
            return x.date().isoformat()
    return None


def tbill_move(st, dollars):
    """log a t-bill move (+ into bil, - out) and its modeled cost: [t, dollars, fee rate]"""
    st.setdefault("tbill_moves", []).append([int(time.time()), round(dollars, 2), PARK_FEE])
    st["tbill_moves"] = st["tbill_moves"][-500:]
    st["tbill_fees"] = round(st.get("tbill_fees", 0.0) + abs(dollars) * PARK_FEE, 2)


def credit_payouts(st, book, payouts, today, sym, note):
    """credit each bil ex-date with the shares held at the close before it (st.bil_sh). payout_last only moves
    after an event is handled, so a late yahoo listing still gets paid at a later check"""
    bs = st.get("bil_sh") or {}
    for d, amt in sorted(payouts):
        if not (st.get("payout_last", st.get("start_date", today)) < d <= today):
            continue
        prior = [k for k in bs if k < d]
        sh = float(bs[max(prior)]) if prior else 0.0
        got = sh * amt
        if got > 0:
            book["cash"] += got
            st["tbill_paid"] = round(st.get("tbill_paid", 0.0) + got, 2)
            st.setdefault("payouts", []).append(dict(date=today, ex_date=d, sym=sym, per_share=round(amt, 4),
                                                     shares=round(sh, 4), shares_day=max(prior), amount=round(got, 2)))
            st["payouts"] = st["payouts"][-60:]
            note(f"{sym} paid ${got:,.2f} of T-bill interest (${amt:.3f} a share, ex-date {d}).", "trade")
        st["payout_last"] = d


def compact_equity(points, now=None):
    """thin the saved account history so it never has to be cut: every 30 s for the last 7 days, one per 5 min up to
    60 days back, one per 30 min before that. first and last points always stay. running it twice changes nothing"""
    if len(points) < 3:
        return points
    now = now or points[-1][0]
    out, last_b = [points[0]], None
    for pt in points[1:-1]:
        age = now - pt[0]
        step = 0 if age <= 7 * 86400 else 300 if age <= 60 * 86400 else 1800
        if not step:
            out.append(pt)
            continue
        b = (step, pt[0] // step)
        if b == last_b:
            out[-1] = pt          # keep the newest point in each bucket
        else:
            out.append(pt)
        last_b = b
    out.append(points[-1])
    return out


def net_trips(closes, pct):
    """how often a pct safety net would have tripped: walk the closes, trip when one is pct under the running peak,
    then start the peak over at that close"""
    if not pct:
        return None
    n, peak = 0, None
    for x in closes:
        if x is None or not np.isfinite(x):
            continue
        peak = x if peak is None else max(peak, x)
        if x <= peak * (1 - pct):
            n += 1
            peak = x
    return n


def exit_facts(P, ind, t, book, p=PARAMS):
    """facts only, per holding: how far it is above its sell line and its safety net, and how often a net like it
    would have tripped in the stock's last 2 years (504 sessions). no odds, no projections"""
    out = {}
    C = P["C"]
    for s, h in book["pos"].items():
        if s not in C.columns:
            continue
        c = C[s].iloc[max(0, t - 503): t + 1].dropna().to_numpy()
        px, line, net = float(C[s].iloc[t]), float(ind["ma"][s].iloc[t]), h.get("stop")
        ok = lambda v: v is not None and np.isfinite(v) and v > 0
        out[s] = dict(line=round(line, 2) if ok(line) else None,
                      line_room=round(px / line - 1, 4) if ok(line) and ok(px) else None,
                      net=round(net, 2) if ok(net) else None,
                      net_room=round(px / net - 1, 4) if ok(net) and ok(px) else None,
                      net_trips_2y=net_trips(c, p.get("trail_pct")), sessions=int(len(c)))
    return out


def px_hist(P, t, book, ranks):
    """closes for the site's sparklines: 121 days for holdings, planned orders and anything sold in the last 10
    sessions, 30 days for the rest of the top 21. arrays end on the scan's close"""
    days = list(P["C"].index[max(0, t - 120): t + 1])
    cut = days[-10] if len(days) >= 10 else days[0]
    recent = {x["sym"] for x in book["trades"] if x["side"] == "SELL" and x["date"] >= cut}
    full = set(book["pos"]) | {o["sym"] for o in book["pending"]} | recent
    r2 = lambda v: round(float(v), 2) if np.isfinite(v) else None
    c = {}
    for s in sorted(full) + [x for x in ranks[:21] if x not in full]:
        if s not in P["C"].columns:
            continue
        n = 121 if s in full else 30
        c[s] = [r2(v) for v in P["C"][s].iloc[max(0, t - n + 1): t + 1]]
    return dict(days=days, c=c)


def _audit(st, note, what, fn, *a):
    """reporting only: an audit hook that breaks never stops a trade. one system note a day about it.
    fn can be the name of an audit.py function, so even a broken audit.py can't stop a tick"""
    try:
        if isinstance(fn, str):
            import audit
            fn = getattr(audit, fn)
        return fn(*a)
    except Exception as e:
        _audit_failed(st, note, what, e)
        return None


def _audit_failed(st, note, what, e):
    day = datetime.now(bot.ET).date().isoformat()
    st["audit_error"] = f"{what}: {type(e).__name__}: {e}"[:200]
    if note and st.get("audit_note_day") != day:
        st["audit_note_day"] = day
        note(f"audit failed ({what}: {type(e).__name__}); trading unaffected.", "system")


def _safe(o):
    """nan/inf -> null all the way down, so the browser's JSON.parse never chokes"""
    if isinstance(o, float):
        return o if np.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_safe(v) for v in o]
    if isinstance(o, np.generic):
        return _safe(o.item())
    return o


SCANNER_ONLY = ("audit_note_day", "bil_sh_bf")   # bookkeeping that never goes on the site


def publish(st, eq, prices, p, note=None):
    """the scanner.json dict: audit.publish_view, or if that breaks, the old view (state-only keys out, no nan)"""
    try:
        import audit
        out = audit.publish_view(st, eq, prices, p, bot.START_CASH)
    except Exception as e:
        _audit_failed(st, note, "view", e)
        try:
            import audit
            drop = set(audit.STATE_ONLY)
        except Exception:
            drop = {"audit_scan", "audit_hist", "audit_skips", "audit_last", "tbill_paid", "payouts", "payout_last",
                    "payout_check", "tbill_fees", "tbill_moves", "bil_sh", "bil_tr", "sleeve_vol_now", "_universe"}
        pts, old, b_ = st["book"].get("equity") or [], [], None
        for e in pts[:-900]:   # emergency thinning: the last ~session as is, hourly before it
            if e[0] // 3600 != b_:
                old.append(e)
                b_ = e[0] // 3600
        out = dict({k: v for k, v in st.items() if k not in drop}, book=dict(st["book"], equity=old + pts[-900:]),
                   log=st.get("log", [])[-300:], equity_now=round(eq, 2), start_cash=bot.START_CASH, params=p,
                   spy_now=prices.get("SPY"), prices={s: round(v, 4) for s, v in prices.items()})
    try:   # always the ledger definition (D8), even if the state still holds an older per-sell journal
        out["journal"] = journal(st["book"])
    except Exception:
        pass
    for k in SCANNER_ONLY:
        out.pop(k, None)
    return _safe(out)


def _market_open(now):
    return now.weekday() < 5 and (9, 30) <= (now.hour, now.minute) < (16, 0)


def live_tick(p=PARAMS, out_dir=None):
    """One pass: morning scan once a day, buy/sell at the first run after the open, watch stops, publish."""
    now = datetime.now(bot.ET)
    today = now.date().isoformat()
    st = json.load(open(STATE_FILE)) if os.path.exists(STATE_FILE) else dict(book=new_book(), days={}, log=[])
    book = st["book"]
    before = (len(book["trades"]), len(st["log"]))
    note = lambda msg, kind="info": st["log"].append([int(time.time()), msg, kind])
    alert = os.path.join(FLAGS, ".alert")
    if os.path.exists(alert):   # written by the loop (a restored state, a changed judge file...)
        try:
            for line in open(alert).read().splitlines():
                if line.strip():
                    note(line.strip(), "system")
        finally:
            os.remove(alert)

    # monthly review (outside market hours): replay the past year with 27 setting combos and report what would have won.
    # It does NOT switch settings: in walk-forward tests, chasing last year's winner earned 30-39%/yr vs 39-49% for
    # the fixed rules (averaged over 4 rebalance timings), so the bot adapts through its rules instead.
    learned = st.get("learned")
    if (not learned or time.time() - learned["at"] > LEARN_EVERY * 86400 or learned.get("v") != 2) and now.hour >= 16:
        try:
            learned = st["learned"] = dict(learn(base=p), v=2)
            b = learned["best"]
            mine = next((r for r in learned["table"] if (r["n"], r["window"], r["every_weeks"]) ==
                         (p["n"], p["window"], p["every_weeks"])), None)
            note(f"Monthly review of the last 12 months ({learned['since']} to {learned['until']}): the best combo was "
                 f"{b['n']} stocks, {b['window']}-day trends, every {b['every_weeks']} weeks ({b['ret']:+.1f}%); the current "
                 f"rules made {mine['ret']:+.1f}% (a quick replay without the AI judge or T-bill interest). Keeping the current "
                 "rules: switching to last year's winner lost in testing."
                 if mine else "Monthly review done.", "learn")
        except Exception as e:
            note(f"Monthly review failed ({type(e).__name__}); rules unchanged.")

    if st.get("last_scan") != today or st.get("params_used") != p:  # new day, or the rules changed
        if st.get("last_scan") == today:
            note("Rules were updated, rescanning with the new settings.", "scan")
        uni = universe()
        names = {u["symbol"]: u for u in uni}
        P = load_panel([u["symbol"] for u in uni], "2y")
        if P["C"].index[-1] == today and now.hour < 16:  # today's bar is still forming: decide on yesterday's close
            P = {k: v.iloc[:-1] for k, v in P.items()}
        ind = indicators(P, p)
        t = len(P["C"]) - 1
        try:                                   # the AI judge's verdict on every stock that passes the filters
            import judge as JUDGE
            jv = JUDGE.live_scores(P, ind, p, t)
        except Exception as e:
            jv = None
            note(f"AI judge failed ({type(e).__name__}); ranking on trend score alone.", "scan")
        if jv:
            ind = dict(ind, judge=pd.DataFrame({s: [v["score"]] for s, v in jv.items()}, index=[P["C"].index[t]])
                       .reindex(index=P["C"].index, columns=P["C"].columns))
        closes = P["C"].iloc[t].to_dict()
        stops_before = {s: h.get("stop") for s, h in book["pos"].items()}
        mark(book, closes, ind["atr"].iloc[t].to_dict(), p)
        raised = [s for s in book["pos"] if book["pos"][s].get("stop") and stops_before.get(s) and
                  book["pos"][s]["stop"] > stops_before[s] + 0.005]
        if raised:
            note("Safety nets raised after new highs: " + ", ".join(f"{s} to ${book['pos'][s]['stop']:,.2f}" for s in raised), "risk")
        first = not book["trades"] and not book["pos"]
        missed = [d for d in P["C"].index[:t] if st.get("scan_date", d) < d and is_rebalance_day(d, p)]
        if missed and not is_rebalance_day(P["C"].index[t], p):
            note(f"The bot was down on rebalance day {missed[-1]}, so it rebalances now instead of waiting 4 weeks.", "scan")
        ranks = decide(book, P, ind, t, p, force_rebalance=first or bool(missed))
        regime = bool(ind["regime"].iloc[t])
        st["judge"] = {s: jv[s] for s in set(ranks[:60]) | set(book["pos"]) if jv and s in jv}
        st["atr"] = {o["sym"]: float(ind["atr"][o["sym"]].iloc[t]) for o in book["pending"] if o["side"] == "BUY"}
        # the 100-day average each holding has to stay above (checked every run, acted on at the close)
        watch = set(book["pos"]) | {o["sym"] for o in book["pending"] if o["side"] == "BUY"}
        st["sell_line"] = {s: round(float(ind["ma"][s].iloc[t]), 4) for s in watch if np.isfinite(ind["ma"][s].iloc[t])}
        st.update(last_scan=today, params_used=dict(p), scan_date=P["C"].index[t], regime=regime, universe_size=len(uni),
                  passed=len(ranks), spy_close=float(P["C"]["SPY"].iloc[t]), spy_ma=float(ind["spy_ma"].iloc[t]),
                  spy_vol=float(ind["spy_vol"].iloc[t]))
        rows = []
        for i, s in enumerate(ranks[:40], 1):
            rows.append(dict(rank=i, sym=s, name=names.get(s, {}).get("name", ""), sector=names.get(s, {}).get("sector", ""),
                             price=round(closes[s], 2), gain90=round(float(P["C"][s].iloc[t] / P["C"][s].iloc[t - p["window"] + 1] - 1), 4),
                             smooth=round(float(ind["r2"][s].iloc[t]), 2), of_high=round(float(ind["high52"][s].iloc[t]), 3),
                             held=s in book["pos"], judge=(jv or {}).get(s)))
        st["top"] = rows
        # the bot's view of every stock it scanned, for the website's search (published once a day)
        rank_of = {s: i for i, s in enumerate(ranks, 1)}
        cut = lambda x, k=4: round(float(x), k) if np.isfinite(x) else None
        allv = []
        for s in P["C"].columns:
            if s == "SPY" or not np.isfinite(closes.get(s, np.nan)):
                continue
            allv.append([s, names.get(s, {}).get("name", ""), names.get(s, {}).get("sector", ""), cut(closes[s], 2),
                         rank_of.get(s), cut(P["C"][s].iloc[t] / P["C"][s].iloc[t - p["window"] + 1] - 1),
                         cut(ind["r2"][s].iloc[t], 2), cut(ind["high52"][s].iloc[t], 3), cut(ind["ma"][s].iloc[t], 2),
                         None if s in rank_of else why_filtered(P, ind, t, s, p)])
        try:
            cal = earnings_calendar()
        except Exception:
            cal = {}
        for row in allv:
            e = cal.get(row[0])
            row.append(f"{e['date']}|{e['when']}" if e else None)
        st["earnings_next"] = {s: cal[s] for s in book["pos"] if s in cal}
        st["_universe"] = dict(date=P["C"].index[t], cols=["sym", "name", "sector", "price", "rank", "gain90", "smooth",
                                                          "of_high", "ma100", "why_not", "earn"], rows=allv, passed=len(ranks))
        st["holding_status"] = {s: (f"rank #{ranks.index(s) + 1}" if s in ranks else
                                    why_filtered(P, ind, t, s, p) or "outside the ranking") for s in book["pos"]}
        st["names"] = {s: names.get(s, {}).get("name", "") for s in set(book["pos"]) | {o["sym"] for o in book["pending"]}}
        # reporting only from here to the note: none of it changes an order
        held_v = {s: h["shares"] * h["last"] for s, h in book["pos"].items()}
        st["sleeve_vol_now"] = _audit(st, note, "picks swing", sleeve_vol, P, t, held_v, p.get("risk_days", 63)) if held_v else None
        st["exit_facts"] = _audit(st, note, "exit facts", exit_facts, P, ind, t, book, p) or {}
        st["px_hist"] = _audit(st, note, "price history", px_hist, P, t, book, ranks)
        if p.get("park"):
            try:   # bil's daily total return (payouts in), for the mix benchmark
                br = tbill_returns(P["C"].index, p["park"])
                since = st.get("start_date") or P["C"].index[t]
                btr = st.setdefault("bil_tr", {})
                btr.update({d: round(float(v), 6) for d, v in br.items() if d >= since and np.isfinite(v)})
            except Exception:
                pass   # no yahoo today: the mix just doesn't get those days' t-bill part until the next scan
        if "audit_hist" not in st:   # first run: rebuild the scans since nov 5 from the saved prices (once, ~15 s)
            _audit(st, note, "backfill", "backfill", st, P, ind, p)
        scan = _audit(st, note, "scan", "scan_stocks", P, ind, t, ranks, book, p, names, UNIVERSE_PRE)
        if scan:
            st["audit_scan"] = scan
            _audit(st, note, "history", "put_hist", st, scan, today)
        else:
            st.pop("audit_scan", None)   # better no table than yesterday's passed off as today's
        orders =", ".join(f"{o['side']} {o['sym']}" for o in book["pending"]) or "no changes"
        note(f"Scanned {len(uni)} stocks ({len(ranks)} passed every filter). Market trend "
             f"{'OK' if regime else 'DOWN: no new buys'}. Plan for the open: {orders}.", "scan")
        if "start_spy" not in st:
            st["start_spy"], st["start_date"] = st["spy_close"], st["scan_date"]

    if "tbill_moves" not in st:   # one time: rebuild the t-bill moves from the log (they cost 0.05% a side back then)
        mv = []
        for t_, msg, *_ in st["log"]:
            m = re.match(r"(Moved|Parked|Took back) \$([\d,]+\.\d\d)", msg)
            if m and "T-bills" in msg:
                mv.append([t_, (1 if m.group(1) == "Parked" else -1) * float(m.group(2).replace(",", "")), 0.0005])
        st["tbill_moves"], st["tbill_fees"] = mv, round(sum(abs(x[1]) for x in mv) * 0.0005, 2)
        if book.get("parked") and not book["parked"].get("since") and mv:
            book["parked"]["since"] = datetime.fromtimestamp(mv[0][0], bot.ET).date().isoformat()

    for m in st["tbill_moves"]:
        if len(m) == 2:
            m.append(0.0005)   # moves before the fee change cost 0.05% a side
    if "bil_sh" not in st:   # one time: bil shares held at each close before the snapshots existed (flagged)
        sl = book.get("parked")
        since = (sl or {}).get("since") or "9"
        st["bil_sh"] = {d: (round(sl["shares"], 4) if sl and d >= since else 0.0) for d in sorted(st.get("days", {}))}
        st["bil_sh_bf"] = max(st["bil_sh"]) if st["bil_sh"] else None

    # bil's price stays flat, its interest comes as a monthly payout: the paper book collects it too. yahoo posts the
    # events late, so it looks again every hour until it's credited
    hour = now.strftime("%Y-%m-%dT%H")
    if p.get("tbill_interest") and p.get("park") and st.get("payout_check") != hour:
        st["payout_check"] = hour
        try:
            payouts = tbill_payouts(p["park"])
        except Exception:
            payouts = []
        credit_payouts(st, book, payouts, today, p["park"], note)

    # ---- news: holdings, planned buys and the next candidates (cached 15 min; failures never block trading)
    import news as NEWS
    cand = [r["sym"] for r in st.get("top", [])[:15]]
    watch_news = sorted(set(book["pos"]) | {o["sym"] for o in book["pending"]} | set(cand))
    try:
        st["news"] = NEWS.check(watch_news)
    except Exception as e:
        st.setdefault("news", {})
        note(f"News check failed ({type(e).__name__}); trading on price rules only.")
    nv = st.get("news", {})
    seen = st.setdefault("news_seen", {})
    for sym in book["pos"]:
        v = nv.get(sym, {}).get("verdict")
        if v and seen.get(sym) and v != seen[sym]:
            note(f"News on {sym} changed from {seen[sym]} to {v}: {nv[sym].get('summary', '')}", "news")
        if v:
            seen[sym] = v
    bad = lambda sym, levels=("veto", "caution"): nv.get(sym, {}).get("verdict") in levels
    # planned buys hit by bad news are swapped for the next clean candidate
    if book["pending"] and any(o["side"] == "BUY" and bad(o["sym"]) for o in book["pending"]):
        keep = [o for o in book["pending"] if not (o["side"] == "BUY" and bad(o["sym"]))]
        dropped = [o["sym"] for o in book["pending"] if o["side"] == "BUY" and bad(o["sym"])]
        values = [o.get("value") for o in book["pending"] if o["side"] == "BUY" and bad(o["sym"])]
        taken = set(book["pos"]) | {o["sym"] for o in keep}
        for sym in cand:
            if len(keep) - sum(o["side"] == "SELL" for o in keep) >= len(book["pending"]) - sum(o["side"] == "SELL" for o in book["pending"]):
                break
            if sym in taken or bad(sym) or book.get("banned", {}).get(sym, "") > today:
                continue
            row = next(r for r in st["top"] if r["sym"] == sym)
            o = dict(side="BUY", sym=sym, rank=row["rank"], reason=f"#{row['rank']} strongest steady uptrend "
                     f"(replacing a buy blocked by news): {row['gain90']:+.0%} in {p['window']} trading days")
            v = values.pop(0) if values else None
            if v:
                o["value"] = v   # a swap's replacement gets the faded stock's money, same as the buy it replaces
            keep.append(o)
            taken.add(sym)
        book["pending"] = keep
        for sym in dropped:
            note(f"Skipped buying {sym}: {nv[sym]['summary']}", "news")
            _audit(st, None, "skip", "skip", st, sym, "VETO", "news", nv[sym].get("summary") or "")
    # holdings with a serious red flag are sold; a warning sells only if the price confirms (down 5%+ vs the market)
    for sym in list(book["pos"]):
        v = nv.get(sym, {})
        if v.get("verdict") == "veto" and not any(o["sym"] == sym and o["side"] == "SELL" for o in book["pending"]):
            book["pending"].append(dict(side="SELL", sym=sym, reason="news veto: " + ", ".join(v.get("red_flags") or ["red flag"])))

    syms = sorted(set(book["pos"]) | {o["sym"] for o in book["pending"]} | {"SPY"} | ({p["park"]} if p.get("park") else set()))
    live = _live_prices(syms)
    prices = {s: v["price"] for s, v in live.items()}
    spy_t = (live.get("SPY") or {}).get("t") or 0
    open_now = _market_open(now) and time.time() - spy_t < 900
    if _market_open(now) and not open_now and (now.hour, now.minute) >= (9, 45) and st.get("holiday_note") != today:
        st["holiday_note"] = today
        note("The clock says the market is open but there are no fresh prices (a market holiday or a data outage). "
             "No orders until live prices return.", "system")
    p = dict(p, lev_now=lev_for(bool(st.get("regime")), st.get("spy_vol", float("nan")), p))
    mood = (f"the market is calm (S&P 500 swings {st['spy_vol']:.0%} a year)" if st.get("spy_vol", 1) < 0.15 else
            f"the market is normal (S&P 500 swings {st['spy_vol']:.0%} a year)" if st.get("spy_vol", 1) < 0.25 else
            "the market is wild")
    gross = sum(h["shares"] * prices.get(s, h["last"]) for s, h in book["pos"].items())
    eq_now = equity_of(book, prices)
    actual = gross / eq_now if eq_now > 0 else 0.0
    target_note = (f"target {p['lev_now']:.2f}x (borrowing {p['lev_now'] - 1:.0%} at {p.get('margin_rate', 0.06):.0%} a year) "
                   f"because the trend is up and {mood}" if p["lev_now"] > 1 else
                   "target 1.00x, no borrowing, because " + ("the market trend is down" if not st.get("regime") else mood)
                   if p["lev_now"] == 1 else
                   f"target {p['lev_now']:.2f}x: {share_words(p['lev_now'])[0]} of the account in stocks, the rest in T-bills")
    if st.get("audit_e0") is None and not st.get("risk_hist"):
        # the share in force before the history starts (0.5 since nov 5), so the mix benchmark doesn't redo the past at the new one
        st["audit_e0"] = (st.get("risk") or {}).get("target", p["lev_now"])
    pv = parked_value(book, prices)
    fin = lambda v, k=4: round(float(v), k) if v is not None and np.isfinite(v) else None
    st["risk"] = dict(exposure=round(actual, 3), target=p["lev_now"], mode="vol target" if p.get("risk_target") else "fixed",
                      sleeve_vol=fin(book.get("risk_vol")), sleeve_vol_now=fin(st.get("sleeve_vol_now")),
                      risk_target=p.get("risk_target"), lo=p.get("lev_lo"), hi=p.get("lev_hi"), spy_vol=fin(st.get("spy_vol")),
                      parts=dict(stocks=round(gross, 2), dip=None, bills=round(pv, 2), cash=round(book["cash"], 2)),
                      note=f"Invested {actual:.2f}x the account now; {target_note}. New sizes apply at the next rebalance.")
    if now.weekday() < 5:   # one row a weekday: [day, target, picks' swing, s&p swing]
        rh = st.setdefault("risk_hist", [])
        row = [today, p["lev_now"], st["risk"]["sleeve_vol_now"], st["risk"]["spy_vol"]]
        if rh and rh[-1][0] == today:
            rh[-1] = row
        else:
            rh.append(row)
        st["risk_hist"] = rh[-300:]
    if st.get("last_target") is not None and st["last_target"] != p["lev_now"]:
        note(f"Risk level changed: {target_note}.", "risk")
    st["last_target"] = p["lev_now"]
    if st.get("interest_day") != today and now.weekday() < 5 and book["cash"] < 0:
        interest = -book["cash"] * p.get("margin_rate", 0.06) / 252
        book["cash"] -= interest
        st["interest_paid"] = round(st.get("interest_paid", 0) + interest, 2)
    st["interest_day"] = today
    if open_now:
        # live rescan of every stock: fresh prices for the whole market each minute
        try:
            t0 = time.time()
            snap = market_snapshot([u["symbol"] for u in universe()])
            took = time.time() - t0
            changes = []
            for sym in list(book["pos"]):  # caution news + a 5% drop vs the market = sell now
                v, q, spy = nv.get(sym, {}), snap.get(sym), live.get("SPY")
                if v.get("verdict") == "caution" and q and q.get("prev") and spy:
                    rel = (q["price"] / q["prev"] - 1) - (prices_spy_pct(live, st) or 0)
                    if rel <= -0.05 and not any(o["sym"] == sym for o in book["pending"]):
                        book["pending"].append(dict(side="SELL", sym=sym, reason="bad news confirmed by the price: "
                                                    + ", ".join(v.get("warnings") or ["warning"])))
                        changes.append(f"Selling {sym}: {v.get('summary', '')} and it's down {rel:.0%} vs the market")
            top = []
            for r in st.get("top", [])[:10]:
                q = snap.get(r["sym"], {})
                chg = q["price"] / q["prev"] - 1 if q.get("prev") else None
                top.append(dict(rank=r["rank"], sym=r["sym"], name=r["name"], live_price=q.get("price"),
                                live_change=round(chg, 4) if chg is not None else None, held=r["sym"] in book["pos"]))
            movers = sorted(((v["price"] / v["prev"] - 1, k) for k, v in snap.items() if v.get("prev")), reverse=True)
            for sym in book["pos"]:
                line = st.get("sell_line", {}).get(sym)
                if line and snap.get(sym) and snap[sym]["price"] < line:
                    changes.append(f"{sym} is below its sell line right now; sells at tomorrow's open if it closes there")
            st["rescan"] = dict(t=int(time.time()), scanned=len(snap), took_s=round(took, 1), changes=changes, top=top,
                                gainers=[dict(sym=k, change=round(c, 4)) for c, k in movers[:5]],
                                losers=[dict(sym=k, change=round(c, 4)) for c, k in movers[-5:][::-1]])
        except Exception as e:
            note(f"Live rescan failed ({type(e).__name__}); using the morning scan.", "system")
        if book["pending"] or book.get("pending_w"):
            done = len(book["trades"])
            # T-bill cash comes back first, but only what the buys need (sell-only days don't touch it). Dec 1 moved
            # $6,385 out and straight back in the same second, paying the spread twice for nothing
            buying = any(o["side"] == "BUY" for o in book["pending"]) or book.get("pending_w") is not None
            need = cash_needed(book, prices, equity_of(book, prices), p) if buying else 0.0
            freed = unpark(book, prices, None if need is None else need)
            if freed:
                tbill_move(st, -freed)
                note(f"Moved ${freed:,.2f} out of T-bills ({p['park']}) to fund today's trades.", "trade")
            execute(book, prices, today, equity_of(book, prices), p, st.get("atr"), retry=True)
            if book["pending"] or book.get("pending_w"):
                tries = st["fill_tries"] = st.get("fill_tries", 0) + 1
                waiting = ", ".join(f"{o['side']} {o['sym']}" for o in book["pending"]) or "the rebalance"
                if tries == 1:
                    note(f"Waiting for live prices before filling: {waiting}. Retrying every 30 seconds.", "system")
                if tries >= 60:   # 30 minutes without a price: something is wrong with that stock's data
                    note(f"Gave up on {waiting} after 30 minutes without a live price; the next scan will re-plan.", "system")
                    for o in book["pending"]:
                        _audit(st, None, "skip", "skip", st, o["sym"], "SKIP", "noprice",
                               f"{o['side']} not filled: no live price for 30 min")
                    book["pending"], book["pending_w"], st["fill_tries"] = [], None, 0
            else:
                st["fill_tries"] = 0
            plan = {r[0]: r[2] for r in (st.get("audit_scan") or {}).get("rows", [])}
            for r in st.get("top", []):
                plan.setdefault(r["sym"], r.get("price"))
            eq_after = round(equity_of(book, prices), 2)
            for x in book["trades"][done:]:
                x["at"] = int(time.time())
                x["eq"], x["plan"] = eq_after, plan.get(x["sym"])   # for the audit: account after, the close it decided on
                note(f"{x['side']} {x['sym']}: {x['shares']:.2f} shares @ ${x['price']:,.2f} = ${x['shares'] * x['price']:,.2f}"
                     + (f", profit {'+' if x['pnl'] >= 0 else '-'}${abs(x['pnl']):,.2f}" if x.get("pnl") is not None else "")
                     + f". Why: {x['reason']}", "trade")
        lows = {s: v["low"] for s, v in live.items()}
        opens = {s: v["open"] for s, v in live.items()}
        done = len(book["trades"])
        check_stops(book, lows, opens, today)
        for x in book["trades"][done:]:
            x["at"] = int(time.time())
            x["eq"] = round(equity_of(book, prices), 2)   # a safety-net sale has no planning close
            note(f"SELL {x['sym']}: {x['shares']:.2f} shares @ ${x['price']:,.2f}, profit "
                 f"{'+' if x['pnl'] >= 0 else '-'}${abs(x['pnl']):,.2f}. Why: {x['reason']}", "trade")
        # idle cash earns the T-bill rate, but not while buys are still waiting to fill: parking it then means paying
        # trading costs twice in minutes (Nov 6: $10,000 parked before the open, pulled back out at 9:30)
        waiting_buys = any(o["side"] == "BUY" for o in book["pending"]) or book.get("pending_w")
        moved = 0.0 if waiting_buys else park(book, prices, equity_of(book, prices), p, today=today)
        if moved:
            tbill_move(st, moved)
            note(f"{'Parked' if moved > 0 else 'Took back'} ${abs(moved):,.2f} of idle cash "
                 f"{'in' if moved > 0 else 'from'} T-bills ({p['park']}): cash waiting for the next buy earns interest "
                 "instead of nothing.", "trade")
    if book.get("parked") and book["parked"]["sym"] in prices:
        book["parked"]["last"] = prices[book["parked"]["sym"]]
    if now.weekday() < 5 and (now.hour, now.minute) >= (9, 30):
        bs = st.setdefault("bil_sh", {})
        bs[today] = round(book["parked"]["shares"], 4) if book.get("parked") else 0.0
        for d in sorted(bs)[:-90]:
            bs.pop(d)
    for s, h in book["pos"].items():
        if s in prices:
            h["last"] = prices[s]
    eq = equity_of(book, prices)

    # optional brokerage copy (Alpaca): only when keys are set as GitHub secrets; never blocks the bot
    import broker
    if broker.configured() and (open_now or st.get("broker", {}).get("t", 0) < time.time() - 1800):
        st["broker"] = broker.sync(book, prices, lambda m: note(m, "trade"))
    elif not broker.configured():
        st["broker"] = dict(connected=False)

    # the 30-second check: where every holding stands against its sell line and safety net, and what the bot will do
    rows, warn = [], []
    for s, h in book["pos"].items():
        line = st.get("sell_line", {}).get(s)
        px = prices.get(s, h["last"])
        room = px / line - 1 if line else None
        if room is not None and room < 0:
            warn.append(s)
        rows.append(dict(sym=s, price=round(px, 2), line=line, room=round(room, 4) if room is not None else None,
                         stop=round(h["stop"], 2) if h.get("stop") else None,
                         stop_room=round(px / h["stop"] - 1, 4) if h.get("stop") else None))
    ef = st.get("exit_facts") or {}
    for k in [k for k in ef if k not in book["pos"]]:
        del ef[k]   # sold
    for r in rows:   # the distances move with the live price; the 2-year trip count stays from the morning scan
        if r["sym"] in ef:
            ef[r["sym"]].update(line=round(r["line"], 2) if r["line"] else None, line_room=r["room"], net=r["stop"],
                                net_room=r["stop_room"])
    if not open_now:
        verdict = ("Market closed. " + (f"{len(book['pending'])} orders ready for the next open."
                                         if book["pending"] else "Nothing planned for the open."))
    elif not book["pos"]:
        verdict = "No holdings yet. " + ("Waiting for the market trend to turn up before buying."
                                         if not st.get("regime") else "Buys happen at the next scan's rebalance.")
    elif warn:
        verdict = (f"{', '.join(warn)} below the sell line right now. If still below at the 4pm close, "
                   f"it's sold at tomorrow's open. Everything else: hold.")
    else:
        verdict = (f"All {len(book['pos'])} holdings above their sell lines and safety nets. Decision: hold. "
                   f"A holding is sold instantly if it falls {p['trail_pct']:.0%} under its best close since buying.")
    acted = book["trades"][before[0]:]
    nr = next_rebalance(today, p)
    if open_now and acted:
        verdict = "Decision: " + ", ".join(f"{x['side']} {x['sym']}" for x in acted) + ". Details in the bot log."
    elif open_now and book["pos"] and not warn:
        scanned = st.get("rescan", {}).get("scanned")
        verdict = (f"Decision: WAIT, hold all {len(book['pos'])}. "
                   + (f"Rescanned {scanned:,} stocks: " if scanned else "")
                   + "no holding is breaking down and none is near its safety net"
                   + (f"; a holding that drops out of the top {int(round(p['n'] * p.get('mid_rank', 3)))} gets swapped the next "
                      f"morning, and the full resize happens at the {datetime.fromisoformat(nr):%a %b} {datetime.fromisoformat(nr).day} rebalance."
                      if nr else "."))
    st["next_rebalance"] = nr
    st["check"] = dict(t=int(time.time()), verdict=verdict, rows=rows)

    # monitoring: open/close, hourly summaries, and alerts the moment something changes
    if open_now:
        if st.get("opened_day") != today:
            st.update(opened_day=today, checks_today=0, hb_hour=now.hour, hb_n=0, trades_at_open=len(book["trades"]))
            note(f"Market open. Watching {len(book['pos'])} holdings and rescanning every stock every 30 seconds. "
                 f"Account ${eq:,.2f}.", "check")
        st["checks_today"] = st.get("checks_today", 0) + 1
        st["hb_n"] = st.get("hb_n", 0) + 1
        if now.hour != st.get("hb_hour"):
            nets = [(r["stop_room"], r["sym"]) for r in rows if r.get("stop_room") is not None]
            close_one = min(nets) if nets else None
            T = _today_numbers(st, eq, prices.get("SPY"), today)
            h0 = datetime(now.year, now.month, now.day, st.get("hb_hour", now.hour - 1)).replace(tzinfo=bot.ET)
            span = f"{h0.astimezone(bot.PT):%I:%M %p}".lstrip("0") + " PT"
            note(f"Hourly check since {span}: {st['hb_n']} checks, every holding watched each time"
                 + (f", {st.get('rescan', {}).get('scanned', 0):,} stocks rescanned each time" if st.get("rescan") else "")
                 + (f". Closest to its safety net: {close_one[1]}, {close_one[0]:.0%} above it" if close_one else "")
                 + f". Account ${eq:,.2f} ({'+' if T['pnl'] >= 0 else '-'}${abs(T['pnl']):,.2f} today).", "check")
            st.update(hb_hour=now.hour, hb_n=0)
        alerts = set()
        for r in rows:
            if r.get("room") is not None and r["room"] < 0:
                alerts.add(f"{r['sym']} is below its sell line (${r['line']:,.2f})")
            if r.get("stop_room") is not None and r["stop_room"] < 0.05:
                alerts.add(f"{r['sym']} is within 5% of its safety net (${r['stop']:,.2f})")
        old = set(st.get("alerts", []))
        for a in sorted(alerts - old):
            note("Alert: " + a + ".", "alert")
        for a in sorted(old - alerts):
            note("Cleared: " + a.replace(" is ", " is no longer ") + ".", "alert")
        st["alerts"] = sorted(alerts)
    elif st.get("opened_day") == today and st.get("closed_day") != today and not _market_open(now):
        st["closed_day"] = today
        T = _today_numbers(st, eq, prices.get("SPY"), today)
        n_tr = len(book["trades"]) - st.get("trades_at_open", len(book["trades"]))
        note(f"Market closed. Today {'+' if T['pnl'] >= 0 else '-'}${abs(T['pnl']):,.2f} ({T['pct'] * 100:+.2f}%)"
             + (f" vs the S&P 500 {T['spy_pct'] * 100:+.2f}%" if T.get("spy_pct") is not None else "")
             + f". Account ${eq:,.2f}. {st.get('checks_today', 0)} checks, {n_tr} trade{'s' if n_tr != 1 else ''}.", "check")
    if live.get("SPY") and (open_now or st.get("opened_day") == today) and now.hour >= 9:
        pt = [int(time.time()), round(eq, 2), round(live["SPY"]["price"], 2)]
        B = st.get("broker") or {}
        if B.get("connected") and not B.get("error") and B.get("equity") and B.get("t", 0) > time.time() - 300:
            pt.append(round(float(B["equity"]), 2))   # alpaca's account value too, so the chart can draw it like the s&p
        book["equity"].append(pt)
        st["equity_n"] = st.get("equity_n", len(book["equity"]) - 1) + 1
        book["equity"] = compact_equity(book["equity"])   # was a 20,000-point cap, which would have started deleting nov 6
        st["days"][today] = [round(eq, 2), round(live["SPY"]["price"], 2)]
    _audit(st, note, "tick", "tick", st, book, nv, today, eq, p)
    st["journal"] = journal(book)
    if now.weekday() < 5:
        st["today"] = _today_numbers(st, eq, prices.get("SPY"), today)
    st["updated_at"] = int(time.time())
    if (len(book["trades"]), len(st["log"])) != before:  # something worth saving right away (the loop checks this)
        open(os.path.join(FLAGS, ".changed"), "w").close()
    st["log"] = st["log"][-1500:]
    uni_view = st.pop("_universe", None)
    view = publish(st, eq, prices, p, note) if out_dir else None   # before the save, so a failure note gets saved too
    _dump(STATE_FILE, st, default=float)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        if uni_view:
            _dump(os.path.join(out_dir, "universe.json"), uni_view, default=float, separators=(",", ":"))
        if not CI:   # in the cloud a tick only writes the data; the site files come from --site
            if not os.path.exists(os.path.join(out_dir, "index.html")):
                import site_build
                site_build.copy_site(out_dir, HERE)
            _dump(os.path.join(out_dir, "rules.json"), dict(rules=RULES, reality=REALITY, params=p))
        _dump(os.path.join(out_dir, "scanner.json"), view, allow_nan=False, separators=(",", ":"))
    print(f"{bot.fmt(time.time())} scanner ok: {len(book['pos'])} holdings, equity ${eq:,.2f}")
    return st


def _dump(path, obj, **kw):
    """write json to a temp file next to it, then swap it in: a run killed mid-write never leaves half a file"""
    if not isinstance(path, (str, os.PathLike)) and isinstance(obj, (str, os.PathLike)):
        path, obj = obj, path   # tolerate the old (obj, path) order
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(obj, f, **kw)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _copy(src, dst):
    """same idea for a plain file copy"""
    tmp = f"{dst}.{os.getpid()}.tmp"
    try:
        with open(src, "rb") as a, open(tmp, "wb") as b:
            b.write(a.read())
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def guard(keep):
    """after a git pull: if the state file is broken or older than the copy kept after the last good tick, put the
    copy back. exit code 3 tells the loop to commit the restore"""
    if not keep or not os.path.exists(keep):
        return 0
    try:
        k = json.load(open(keep))
        kt, kn = k.get("updated_at") or 0, len(k["book"]["trades"])
    except Exception:
        return 0   # nothing good to compare against
    try:
        s = json.load(open(STATE_FILE))
        bad = (s.get("updated_at") or 0) < kt or len(s["book"]["trades"]) < kn
        why = f"older than the last good copy ({s.get('updated_at')} < {kt} or {len(s['book']['trades'])} < {kn} trades)"
    except Exception as e:
        bad, why = True, f"unreadable ({type(e).__name__})"
    if not bad:
        return 0
    _copy(keep, STATE_FILE)
    with open(os.path.join(FLAGS, ".alert"), "a") as f:
        f.write(f"The account file pulled from git was {why}; restored the last good copy.\n")
    print("state guard: restored the last good state:", why)
    return 3


def view():
    """What the dashboard shows, from the saved state (no network)."""
    if not os.path.exists(STATE_FILE):
        return dict(error="The scanner hasn't run yet. Its first scan happens on the next weekday morning.")
    st = json.load(open(STATE_FILE))
    prices = {s: h["last"] for s, h in st["book"]["pos"].items()}
    sl = st["book"].get("parked")
    if sl and sl.get("last"):
        prices[sl["sym"]] = sl["last"]
    if st.get("audit_e0") is None and not st.get("risk_hist"):
        st["audit_e0"] = (st.get("risk") or {}).get("target")   # same as the tick does, in memory only
    return publish(st, equity_of(st["book"], prices), prices, PARAMS)


def build_backtest(out_path):
    """Backtest results for the dashboard: all tradeable stocks (5y) and the 600 biggest (10y),
    the honest track record of the rankings, and the real-past-market simulator runs."""
    uni = universe()
    names = {u["symbol"]: u["name"] for u in uni}
    res = dict(built_at=int(time.time()), params=PARAMS, tests={})
    for key, syms, rng in (("all_5y", [u["symbol"] for u in uni], "5y"),
                           ("big600_10y", [u["symbol"] for u in uni][:600], "10y")):
        P = load_panel(syms, rng)
        ind = indicators(P)
        try:
            ind["cash_ret"] = tbill_returns(P["C"].index)
        except Exception:
            pass   # no yahoo -> idle cash earns 0 like before
        book, curve = backtest(P, ind)
        spy, ew = benchmarks(P)
        thin = lambda c: [[d, round(float(v), 2)] for d, v in c[::5]] + [[c[-1][0], round(float(c[-1][1]), 2)]]
        sells = [x for x in book["trades"] if x["side"] == "SELL"]
        res["tests"][key] = dict(
            stocks=len(P["C"].columns) - 1, start=P["C"].index[260], end=P["C"].index[-1],
            stats=dict(scanner=stats(curve), spy=stats(spy), equal_weight=stats(ew)),
            curves=dict(scanner=thin(curve), spy=thin(spy), equal_weight=thin(ew)),
            trades=len(sells), win_rate=round(float(np.mean([x["pnl"] > 0 for x in sells])) * 100) if sells else None,
            best=sorted(sells, key=lambda x: -x["ret"])[:5], worst=sorted(sells, key=lambda x: x["ret"])[:5])
        res["tests"][key]["predictions"] = prediction_stats(P, ind)
        if key == "big600_10y":  # the simulator replays real past windows from the 9-year data
            index = build_sim(P, ind, names, os.path.dirname(out_path))
            _dump(os.path.join(os.path.dirname(out_path), "scansim_index.json"), index, default=float, separators=(",", ":"))
    _dump(out_path, res, default=float, separators=(",", ":"))
    return res


# ---------------------------------------------------------------- cli

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--range", default="5y")
    ap.add_argument("--top", type=int, default=0, help="only the N biggest companies (0 = all)")
    ap.add_argument("--tick", action="store_true", help="cloud mode: one live pass, writes docs/scanner.json")
    ap.add_argument("--site", action="store_true", help="write the dashboard files to docs/ without trading")
    ap.add_argument("--build-static", action="store_true", help="write docs/static/scanner_backtest.json")
    ap.add_argument("--guard", metavar="KEEP", help="after a pull: restore the state from KEEP if it went backwards")
    args = ap.parse_args()
    if args.guard is not None:
        sys.exit(guard(args.guard))
    if args.tick:
        if not (CI or os.environ.get("ISB_STATE")):
            # the real account only gets ticked in the cloud. locally, point ISB_STATE at a copy
            print("refusing to touch the live account: set ISB_STATE to a copy", file=sys.stderr)
            sys.exit(2)
        live_tick(out_dir=os.environ.get("ISB_DOCS") or os.path.join(HERE, "docs"))
        return
    if args.site:
        docs = os.environ.get("ISB_DOCS") or os.path.join(HERE, "docs")
        os.makedirs(docs, exist_ok=True)
        _dump(os.path.join(docs, "rules.json"), dict(rules=RULES, reality=REALITY, params=PARAMS))
        _dump(os.path.join(docs, "scanner.json"), view(), allow_nan=False, separators=(",", ":"))
        import site_build   # shell, web/<build id>/, classic/, icons, manifest, research files. never raises
        site_build.copy_site(docs, HERE)
        print(f"{bot.fmt(time.time())} site files written")
        return
    if args.build_static:
        os.makedirs(os.path.join(HERE, "docs", "static"), exist_ok=True)
        build_backtest(os.path.join(HERE, "docs", "static", "scanner_backtest.json"))
        print(f"{bot.fmt(time.time())} scanner backtest built")
        return
    uni = universe()
    syms = [u["symbol"] for u in uni][: args.top or None]
    t0 = time.time()
    P = load_panel(syms, args.range)
    ind = indicators(P)
    print(f"{len(P['C'].columns) - 1} stocks, {len(P['C'])} days, loaded in {time.time() - t0:.0f}s")
    if args.scan:
        names = {u["symbol"]: u for u in uni}
        t = len(P["C"]) - 1
        for i, s in enumerate(ranking(P, ind, t)[:20], 1):
            print(f"{i:>3} {s:6} {names[s]['name'][:32]:32} trend {ind['trend'][s].iloc[t]:+.0%}/yr  "
                  f"R2 {ind['r2'][s].iloc[t]:.2f}  {P['C'][s].iloc[t] / ind['hi'][s].iloc[t]:.0%} of 52w high")
    if args.backtest:
        book, curve = backtest(P, ind)
        spy, ew = benchmarks(P)
        for name, c in (("scanner", curve), ("SPY", spy), ("equal-weight universe", ew)):
            print(f"{name:24}", stats(c))
        sells = [x for x in book["trades"] if x["side"] == "SELL"]
        print(f"{len(sells)} round trips, win rate {np.mean([x['pnl'] > 0 for x in sells]):.0%}")


if __name__ == "__main__":
    main()
