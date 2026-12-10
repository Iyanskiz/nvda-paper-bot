"""Idle-cash round (dec 9): the bot keeps the money it doesn't have in stocks in T-bills (72% right now). what if part
of that idle cash ran the weekly reversal trade instead (buy last week's 10 biggest losers, sell a week later)?

how: the production engine runs as usual (20 timings x 2 datasets). each day, the slice of the account that was
sitting in T-bills earns the reversal basket's return instead, times k (the share of idle cash used). resizing the
slice as the bot buys and sells costs the fee too. the main bot's stocks are untouched.
that's a daily-resized approximation: live, the basket would be resized weekly.

    python research/idle_reversal.py"""
import json
import os
import sys
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import train
import shortterm as ST
from train import scanner, J

HERE = os.path.dirname(os.path.abspath(__file__))


def bot_run(job):
    name, d, ph = job
    p = dict(scanner.PARAMS, **J, rebalance_day=d, phase=ph)
    ind = train.inds(name, p)
    book, curve = scanner.backtest(train.panel(name), ind, p)
    cr = ind["cash_ret"].to_numpy()[-len(curve):]
    return name, np.array([c[1] for c in curve]), np.array(book["expo"]), cr, [c[0] for c in curve]


def rev_rets(name, fee):
    P = train.panel(name)
    C, O, liq, syms, dates = ST.prep(P)
    vals = ST.reversal(C, liq, dates, fee, raw=True)
    v = np.array(vals)
    return np.concatenate([[0.0], v[1:] / v[:-1] - 1])


def combine(v, expo, cr, rr, k, fee, cap=1.0):
    r_bot = np.concatenate([[0.0], v[1:] / v[:-1] - 1])
    idle = np.clip(1 - expo, 0, 1)
    sl = np.minimum(idle * k, cap)                       # share of the account in the reversal basket
    prev = np.concatenate([[0.0], sl[:-1]])
    r = r_bot + prev * (rr - cr) - np.abs(sl - prev) * fee
    return 10000 * np.cumprod(1 + r)


def main():
    jobs = [(name, d, ph) for name in train.DS for d, ph in train.OFFSETS]
    for name in train.DS:
        scanner.tbill_returns(train.panel(name)["C"].index)
    with Pool(int(os.environ.get("POOL", 11))) as pl:
        runs = pl.map(bot_run, jobs, chunksize=1)
    out = {}
    V = [("now: idle cash in T-bills", 0, 1.0), ("half the idle cash in the reversal basket", 0.5, 1.0),
         ("all idle cash in the reversal basket", 1.0, 1.0), ("idle cash in it, max 25% of the account", 1.0, 0.25)]
    for name in train.DS:
        rows = {}
        for fee in (0.0005, 0.0015):
            rr = rev_rets(name, fee)
            for lab, k, cap in V:
                if k == 0 and fee != 0.0005:
                    continue
                st = []
                for nm, v, expo, cr, dates in runs:
                    if nm != name:
                        continue
                    n = len(v)
                    cv = combine(v, expo[-n:], cr, rr[-n:], k, fee, cap)
                    s = scanner.stats(list(zip(dates, cv)))
                    h = n // 2
                    s1, s2 = scanner.stats(list(zip(dates[:h], cv[:h]))), scanner.stats(list(zip(dates[h:], cv[h:])))
                    st.append(dict(cagr=s["cagr"], maxdd=s["maxdd"], h1=s1["cagr"], h2=s2["cagr"]))
                key = lab if k == 0 else f"{lab} @{fee * 100:.2f}%"
                rows[key] = {m: round(float(np.mean([x[m] for x in st])), 1) for m in ("cagr", "maxdd", "h1", "h2")}
                rows[key]["worst_dd"] = round(float(min(x["maxdd"] for x in st)), 1)
        out[name] = rows
        print(f"\n== {name} (mean of 20 timings)")
        for lab, x in rows.items():
            print(f"{lab:52} cagr {x['cagr']:6.1f} h1 {x['h1']:6.1f} h2 {x['h2']:6.1f} dd {x['maxdd']:6.1f} wDD {x['worst_dd']:6.1f}", flush=True)
    json.dump(out, open(os.path.join(HERE, "results", "idle_reversal.json"), "w"), default=float)


if __name__ == "__main__":
    main()
