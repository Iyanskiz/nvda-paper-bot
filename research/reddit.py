"""Reddit round (dec 8): ideas from two "how do people get rich in stocks" threads, tried on the same engine and data
as everything else. every engine variant = 2 datasets x 20 rebalance timings, mean, same as train.py.

    python research/reddit.py

ideas I couldn't test here: copying Pelosi's trades, selling options for 1%/month, reading earnings calls,
"go to the mall", earnings run-ups (no history of past earnings dates), monthly DCA (that's about adding new money,
not a trading rule). the 52-week-low trick is its own little backtest at the bottom since it's not momentum at all.
careful: both datasets are today's survivors, which flatters anything that buys beaten-down stocks the most."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import pandas as pd
import train
from train import scanner, J

HERE = os.path.dirname(os.path.abspath(__file__))
FEE = 0.0005

V = {
    "now (live rules, 0.75x)": {},
    "buy the blood: also buy when S&P is 20%+ off its high": dict(blood=0.20),
    "ignore the market: always buy": dict(regime_ma=0),
    "don't sell winners: never trim, no 35% cap": dict(band=99.0, weight_cap=1.0),
    "diamond hands: no safety net, slow exits, no swaps": dict(trail_pct=None, ma_confirm=20, exit_rank=50, mid_rank=None),
    "diversify: 20 stocks": dict(n=20),
    "conviction: 3 stocks": dict(n=3, weight_cap=1.0),
    "all in: 1 stock": dict(n=1, weight_cap=1.0),
    "YOLO: 1 stock, whole account, no filter, no net": dict(n=1, weight_cap=1.0, vol_lev=[[9.0, 1.0]], down_lev=1.0,
                                                           regime_ma=0, trail_pct=None),
}


def run(job):
    lab, name, p = job
    if not p.get("blood"):
        return train._run0(job)
    orig = train.inds

    def patched(n, q):   # market filter = above the 200-day OR 20%+ below its 1-year high ("blood in the streets")
        ind = orig(n, q)
        spy = train.panel(n)["C"]["SPY"]
        crash = spy / spy.rolling(252, min_periods=200).max() <= 1 - q["blood"]
        return dict(ind, regime=ind["regime"] | crash)
    train.inds = patched
    try:
        return train._run0(job)
    finally:
        train.inds = orig


train._run0 = train.run
train.run = run


def low_bounce(P, target, wd, n=10, start=260):
    """Substantial-Trust174's swing: buy stocks sitting at their 52-week low, sell each at +target, no stop loss."""
    C, O, H = P["C"], P["O"], P["H"]
    lo = C.rolling(252, min_periods=200).min()
    dvol = (C * P["V"]).rolling(20).mean() if "V" in P else None
    cash, pos, curve, queue = scanner.bot.START_CASH, {}, [], []
    dates = C.index
    wdays = pd.to_datetime(dates).day_of_week
    for t in range(start, len(dates)):
        o, h, c = O.iloc[t], H.iloc[t], C.iloc[t]
        for s in queue:                         # buys decided last close, filled at this open
            px = o.get(s)
            slot = (cash + sum(sh * pos_px for sh, _, pos_px in pos.values())) / n
            if px and np.isfinite(px) and cash >= slot * 0.5 and len(pos) < n:
                amt = min(slot, cash)
                pos[s] = [amt * (1 - FEE) / px, px, px]
                cash -= amt
        queue = []
        for s in list(pos):
            sh, entry, last = pos[s]
            tgt = entry * (1 + target)
            if np.isfinite(h.get(s, np.nan)) and h[s] >= tgt:
                cash += sh * max(tgt, o[s] if np.isfinite(o[s]) else tgt) * (1 - FEE)
                del pos[s]
            elif np.isfinite(c.get(s, np.nan)):
                pos[s][2] = c[s]
        eq = cash + sum(sh * last for sh, _, last in pos.values())
        curve.append((dates[t], eq))
        if wdays[t] == wd and len(pos) < n:
            near = (c / lo.iloc[t]).drop("SPY", errors="ignore")
            ok = near[(near <= 1.03) & c.drop("SPY", errors="ignore").ge(5)]
            if dvol is not None:
                ok = ok[dvol.iloc[t].reindex(ok.index).fillna(0) >= 50e6]
            queue = [s for s in ok.sort_values().index if s not in pos][: n - len(pos)]
    return curve


def side_tests():
    out = {}
    for name in train.DS:
        P = train.panel(name)
        spy, ew = scanner.benchmarks(P)
        rows = {"S&P 500 buy and hold (VOO)": scanner.stats(spy), "every stock, equal amounts, held": scanner.stats(ew)}
        for tg in (0.05, 0.10):
            runs = [scanner.stats(low_bounce(P, tg, wd)) for wd in range(5)]
            rows[f"52-week low, sell at +{tg:.0%}, no stop"] = {k: round(float(np.mean([r[k] for r in runs])), 1)
                                                                  for k in ("cagr", "maxdd", "worst_year")}
            rows[f"52-week low, sell at +{tg:.0%}, no stop"]["worst_dd"] = min(r["maxdd"] for r in runs)
        out[name] = rows
        print(f"\n== {name}: outside the engine")
        for k, r in rows.items():
            print(f"{k:45} cagr {r['cagr']:6.1f} dd {r['maxdd']:6.1f} worst year {r['worst_year']:6.1f}", flush=True)
    return out


if __name__ == "__main__":
    for name in train.DS:
        scanner.tbill_returns(train.panel(name)["C"].index)
    summ = train.evaluate({k: dict(J, **v) for k, v in V.items()}, os.path.join(HERE, "results", "reddit.json"))
    side = side_tests()
    res = json.load(open(os.path.join(HERE, "results", "reddit.json")))
    res["side"] = side
    json.dump(res, open(os.path.join(HERE, "results", "reddit.json"), "w"), default=float)
