"""Short-term round (dec 8): the well-known quick-money ideas, hours to two weeks per trade, on the same price data
as the bot. daily bars only (open/high/low/close), so nothing faster than a day: no scalping, no minute charts.

    python research/shortterm.py

what's in here, and where the idea comes from:
  rsi2 dip      Connors: stock above its 200-day average, 2-day RSI under 10 -> buy the close, sell when it closes
                above its 5-day average (or after 10 days)
  reversal      Lehmann 1990 / Jegadeesh 1990: last week's biggest losers bounce the next week
  overnight     Lou, Polk & Skouras 2019: most of the market's gains happen between the close and the next open
  gap fade      buy stocks that open 3%+ down, sell the same day's close
  chase         buy yesterday's biggest gainers, sell tomorrow (what a lot of day traders do)
  turn of month Lakonishok & Smidt 1988: stocks do best on the last day + first 3 days of the month
every one costs a fee per buy and per sell. two cost levels: 0.05% (what the bot assumes) and 0.15% (closer to a
small account trading smaller stocks: the bid/ask spread, not commissions). idle cash earns nothing here.
careful: both datasets are today's survivors. that flatters anything that buys losers (dip, reversal, gap fade)
the most, since the stocks that kept falling and died aren't in the data."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import pandas as pd
import train
from train import scanner

HERE = os.path.dirname(os.path.abspath(__file__))
START, N = 260, 10


def prep(P):
    C, O = P["C"], P["O"]
    dv = (C * P["V"]).rolling(20).mean()
    liq = (dv >= 50e6) & (C >= 5)
    if "SPY" in liq:
        liq["SPY"] = False
    return C.to_numpy(float), O.to_numpy(float), liq.to_numpy(bool), list(C.columns), list(C.index)


def summ(vals, dates, trades=None, inv=None):
    s = scanner.stats(list(zip(dates, vals)))
    out = dict(cagr=float(s["cagr"]), maxdd=float(s["maxdd"]), worst_year=float(s["worst_year"]))
    if trades is not None:
        out["trades_yr"] = round(trades / (len(vals) / 252))
    if inv is not None:
        out["invested"] = round(float(np.mean(inv)) * 100)
    return out


def from_rets(r, dates, trades, inv):
    return summ(10000 * np.cumprod(1 + np.nan_to_num(r)), dates, trades, inv)


def rsi(C, k=2):
    d = np.diff(C, axis=0, prepend=np.nan)
    up = pd.DataFrame(np.where(d > 0, d, 0.0)).ewm(alpha=1 / k, adjust=False).mean().to_numpy()
    dn = pd.DataFrame(np.where(d < 0, -d, 0.0)).ewm(alpha=1 / k, adjust=False).mean().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        return 100 - 100 / (1 + up / dn)


def slots(C, liq, dates, pick, exit_now, fee, raw=False):
    """n equal slots. pick(t, held) -> stock columns to buy at today's close; exit_now(t, j, t_in) -> sell at close"""
    cash, pos, vals, trades, inv = 10000.0, {}, [], 0, []
    last = np.copy(C)
    last = pd.DataFrame(last).ffill().to_numpy()
    for t in range(START, len(dates)):
        px = last[t]
        for j in list(pos):
            if exit_now(t, j, pos[j][1]) and np.isfinite(C[t, j]):
                cash += pos[j][0] * C[t, j] * (1 - fee)
                del pos[j]
                trades += 1
        eq = cash + sum(sh * px[j] for j, (sh, _) in pos.items())
        if len(pos) < N:
            for j in pick(t, pos)[: N - len(pos)]:
                amt = min(eq / N, cash)
                if amt < eq / N * 0.5:
                    break
                pos[j] = (amt * (1 - fee) / C[t, j], t)
                cash -= amt
                trades += 1
        eq = cash + sum(sh * px[j] for j, (sh, _) in pos.items())
        vals.append(eq)
        inv.append(1 - cash / eq if eq else 0)
    if raw:
        return vals
    return summ(vals, dates[START:], trades, inv)


def rsi2_dip(C, liq, dates, fee):
    ma200 = pd.DataFrame(C).rolling(200).mean().to_numpy()
    ma5 = pd.DataFrame(C).rolling(5).mean().to_numpy()
    R = rsi(C)

    def pick(t, held):
        ok = liq[t] & (C[t] > ma200[t]) & (R[t] < 10)
        js = [j for j in np.where(ok)[0] if j not in held]
        return sorted(js, key=lambda j: R[t, j])
    return slots(C, liq, dates, pick, lambda t, j, t0: C[t, j] > ma5[t, j] or t - t0 >= 10, fee)


def reversal(C, liq, dates, fee, raw=False):
    r5 = C / np.roll(C, 5, axis=0) - 1

    def pick(t, held):
        if held:
            return []          # weekly basket: wait until the last one is sold
        ok = liq[t] & np.isfinite(r5[t]) & (r5[t] < -0.05)
        js = np.where(ok)[0]
        return list(js[np.argsort(r5[t, js])])
    return slots(C, liq, dates, pick, lambda t, j, t0: t - t0 >= 5, fee, raw)


def overnight(C, O, liq, dates, fee):
    r, n_tr = np.full(len(dates), np.nan), 0
    for t in range(START, len(dates)):
        js = np.where(liq[t - 1] & np.isfinite(O[t]) & np.isfinite(C[t - 1]))[0]
        r[t] = np.mean(O[t, js] / C[t - 1, js] - 1) - 2 * fee if len(js) else 0
        n_tr += 2 * len(js)
    return from_rets(r[START:], dates[START:], n_tr, [1.0])


def spy_overnight(C, O, sp, dates, fee):
    r = O[START:, sp] / C[START - 1:-1, sp] - 1 - 2 * fee
    return from_rets(r, dates[START:], 2 * len(r), [1.0])


def gap_fade(C, O, liq, dates, fee):
    r, n_tr, inv = np.zeros(len(dates) - START), 0, []
    for k, t in enumerate(range(START, len(dates))):
        g = O[t] / C[t - 1] - 1
        ok = liq[t - 1] & np.isfinite(g) & (g <= -0.03) & np.isfinite(C[t])
        js = np.where(ok)[0]
        js = js[np.argsort(g[js])][:N]
        if len(js):
            r[k] = (np.sum(C[t, js] / O[t, js] - 1) - 2 * fee * len(js)) / N
            n_tr += 2 * len(js)
        inv.append(len(js) / N)
    return from_rets(r, dates[START:], n_tr, inv)


def chase(C, liq, dates, fee):
    r1 = C / np.roll(C, 1, axis=0) - 1
    r, n_tr = np.zeros(len(dates) - START - 1), 0
    for k, t in enumerate(range(START, len(dates) - 1)):
        ok = liq[t] & np.isfinite(r1[t]) & np.isfinite(C[t + 1])
        js = np.where(ok)[0]
        js = js[np.argsort(-r1[t, js])][:N]
        r[k] = np.mean(C[t + 1, js] / C[t, js] - 1) - 2 * fee
        n_tr += 2 * len(js)
    return from_rets(r, dates[START:-1], n_tr, [1.0])


def turn_of_month(C, sp, dates, fee):
    d = pd.to_datetime(pd.Index(dates))
    m = d.year * 12 + d.month
    first = pd.Series(range(len(d))).groupby(np.asarray(m)).cumcount().to_numpy()
    last = pd.Series(range(len(d)))[::-1].groupby(np.asarray(m)[::-1]).cumcount()[::-1].to_numpy()
    held = (last == 0) | (first <= 2)           # in the market for the last day and the first 3 of each month
    r = np.zeros(len(dates))
    r[1:] = np.where(held[1:], C[1:, sp] / C[:-1, sp] - 1, 0.0)
    flips = np.abs(np.diff(held.astype(int), prepend=0))
    r -= flips * fee
    return from_rets(r[START:], dates[START:], int(flips[START:].sum()), held[START:].astype(float))


def run():
    out = {}
    for name in train.DS:
        P = train.panel(name)
        C, O, liq, syms, dates = prep(P)
        sp = syms.index("SPY")
        spy = scanner.stats(scanner.benchmarks(P)[0])
        rows = {"S&P 500 buy and hold": dict(cagr=float(spy["cagr"]), maxdd=float(spy["maxdd"]), worst_year=float(spy["worst_year"]))}
        for fee in (0.0005, 0.0015):
            tag = f" @{fee * 100:.2f}%"
            rows["RSI(2) dip buy, sell above 5-day avg" + tag] = rsi2_dip(C, liq, dates, fee)
            rows["last week's losers, hold a week" + tag] = reversal(C, liq, dates, fee)
            rows["overnight: every liquid stock, close->open" + tag] = overnight(C, O, liq, dates, fee)
            rows["overnight: S&P 500 only, close->open" + tag] = spy_overnight(C, O, sp, dates, fee)
            rows["gap fade: opens 3%+ down, sell the close" + tag] = gap_fade(C, O, liq, dates, fee)
            rows["chase yesterday's top gainers, 1 day" + tag] = chase(C, liq, dates, fee)
            rows["turn of the month, S&P 500" + tag] = turn_of_month(C, sp, dates, fee)
        out[name] = rows
        print(f"\n== {name}")
        for k, v in rows.items():
            print(f"{k:52} cagr {v['cagr']:7.1f} dd {v['maxdd']:6.1f} worst yr {v['worst_year']:6.1f}"
                  + (f" trades/yr {v['trades_yr']:6}" if "trades_yr" in v else "")
                  + (f" invested {v['invested']}%" if "invested" in v else ""), flush=True)
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    json.dump(out, open(os.path.join(HERE, "results", "shortterm.json"), "w"), default=float)


if __name__ == "__main__":
    run()
