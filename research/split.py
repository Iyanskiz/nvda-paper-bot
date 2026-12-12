"""Split round (dec 12): half the account on the live rules, half on something aggressive that trades more.
each half is its own book and compounds on its own (two bots side by side, never rebalanced between them).
engine halves: 20 timings x 2 datasets, the stable and aggressive runs paired by timing. the weekly-losers half
comes from shortterm.py at the realistic 0.15% cost.

    python research/split.py"""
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
ALL_IN = dict(vol_lev=[[9.0, 1.0]], down_lev=1.0)
V = {
    "stable (live rules, 0.75x)": {},
    "live rules at 1.0x": dict(ALL_IN),
    "aggr: 3 stocks, 1.0x": dict(ALL_IN, n=3, weight_cap=1.0),
    "aggr: 3 stocks, 1.0x, rebalance every 2 weeks": dict(ALL_IN, n=3, weight_cap=1.0, every_weeks=2),
    "aggr: 3 stocks, 1.0x, rebalance weekly": dict(ALL_IN, n=3, weight_cap=1.0, every_weeks=1),
    "aggr: 5 stocks, 1.0x, weekly, swap out of top 10": dict(ALL_IN, n=5, weight_cap=1.0, every_weeks=1, mid_rank=2),
}


def run(job):
    lab, name, d, ph = job
    p = dict(scanner.PARAMS, **J, **V[lab], rebalance_day=d, phase=ph)
    book, curve = scanner.backtest(train.panel(name), train.inds(name, p), p)
    n_tr = sum(1 for x in book["trades"] if x["side"] in ("BUY", "SELL"))
    return lab, name, (d, ph), np.array([c[1] for c in curve]), [c[0] for c in curve], n_tr


def stats(v, dates):
    s = scanner.stats(list(zip(dates, v)))
    h = len(v) // 2
    return dict(cagr=s["cagr"], maxdd=s["maxdd"], h1=scanner.stats(list(zip(dates[:h], v[:h])))["cagr"],
                h2=scanner.stats(list(zip(dates[h:], v[h:])))["cagr"])


def mean(rows):
    out = {k: round(float(np.mean([r[k] for r in rows])), 1) for k in ("cagr", "maxdd", "h1", "h2")}
    out["worst_dd"] = round(float(min(r["maxdd"] for r in rows)), 1)
    if "trades_yr" in rows[0]:
        out["trades_yr"] = round(float(np.mean([r["trades_yr"] for r in rows])))
    return out


def main():
    for name in train.DS:
        scanner.tbill_returns(train.panel(name)["C"].index)
    jobs = [(lab, name, d, ph) for lab in V for name in train.DS for d, ph in train.OFFSETS]
    with Pool(int(os.environ.get("POOL", 11))) as pl:
        res = pl.map(run, jobs, chunksize=1)
    R = {}
    for lab, name, off, v, dates, n_tr in res:
        R.setdefault(name, {}).setdefault(lab, {})[off] = (v, dates, n_tr)
    out = {}
    for name in train.DS:
        P = train.panel(name)
        C, O, liq, syms, pdates = ST.prep(P)
        rev = np.array(ST.reversal(C, liq, pdates, 0.0015, raw=True))
        rows = {}
        stable = R[name]["stable (live rules, 0.75x)"]
        for lab in V:              # each one alone, 100% of the account
            rows[f"100% {lab}"] = mean([dict(stats(v, d), trades_yr=n / (len(v) / 252)) for v, d, n in R[name][lab].values()])
        rows["100% weekly losers basket (0.15% costs)"] = mean([dict(stats(rev[-len(v):] / rev[-len(v)] * 10000, d), trades_yr=1000)
                                                               for v, d, _ in stable.values()])
        for lab in [l for l in V if l.startswith("aggr")] + ["weekly losers"]:
            mix = []
            for off, (v, d, _) in stable.items():
                a = R[name][lab][off][0] if lab in R[name] else rev[-len(v):] / rev[-len(v)] * 10000
                mix.append(stats(0.5 * v + 0.5 * a, d))
            rows[f"50/50: stable + {lab}"] = mean(mix)
        out[name] = rows
        print(f"\n== {name} (mean of 20 timings)")
        for k, x in rows.items():
            print(f"{k:62} cagr {x['cagr']:6.1f} h1 {x['h1']:6.1f} h2 {x['h2']:6.1f} dd {x['maxdd']:6.1f} wDD {x['worst_dd']:6.1f}"
                  + (f" trades/yr {x['trades_yr']}" if "trades_yr" in x else ""), flush=True)
    json.dump(out, open(os.path.join(HERE, "results", "split.json"), "w"), default=float)


if __name__ == "__main__":
    main()
