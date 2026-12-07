"""Training harness on the PRODUCTION engine (scanner.backtest). Every variant runs on both datasets x 20 rebalance
timings (5 weekdays x 4 week phases), and the summary is the mean, so one lucky timing can't fool us.

    python research/train.py r9          (variants are defined in ROUNDS below)

Results go to research/results/<round>.json. "now" is always the live rules (scanner.PARAMS)."""
import json
import os
import sys
import time
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import pandas as pd
import scanner

HERE = os.path.dirname(os.path.abspath(__file__))
def _newest(prefix, fallback):
    # newest panel in cache/ (rebuild them with scanner.load_panel)
    try:
        fs = sorted((f for f in os.listdir(scanner.CACHE) if f.startswith(prefix) and f.endswith(".pkl")),
                    key=lambda f: f.rsplit("_", 1)[-1])
        return fs[-1] if fs else fallback
    except OSError:
        return fallback


DS = {"all_4y": _newest("panel_5y_", "panel_5y_2089_2026-10-20.pkl"),
      "big600_9y": _newest("panel_10y_600_", "panel_10y_600_2026-10-20.pkl")}
OFFSETS = [(day, ph) for ph in range(4) for day in range(5)]
_P, _IND = {}, {}


def panel(name):
    if name not in _P:
        _P[name] = pd.read_pickle(os.path.join(scanner.CACHE, DS[name]))
    return _P[name]


def inds(name, p):
    key = (name, p["window"], p["ma"], p["regime_ma"], p.get("judge_src"))
    if key not in _IND:
        _IND[key] = scanner.indicators(panel(name), p)
        _IND[key]["cash_ret"] = scanner.tbill_returns(panel(name)["C"].index)   # bil total return, cached by main
        if p.get("judge_src"):                  # walk-forward AI judge scores, built by judge.py / judge_exp.py
            _IND[key] = dict(_IND[key], judge=pd.read_pickle(os.path.join(HERE, f"judge_{name}_{p['judge_src']}.pkl")))
    return _IND[key]


def run(job):
    lab, name, p = job
    book, curve = scanner.backtest(panel(name), inds(name, p), p)
    v = np.array([c[1] for c in curve])
    h = len(curve) // 2
    s, s1, s2 = scanner.stats(curve), scanner.stats(curve[:h]), scanner.stats(curve[h:])
    m = v[::21]
    sells = [x for x in book["trades"] if x["side"] == "SELL"]
    return lab, name, dict(cagr=float(s["cagr"]), maxdd=float(s["maxdd"]), sharpe=float(s["sharpe"] or 0),
                           h1=float(s1["cagr"]), h2=float(s2["cagr"]), h1_dd=float(s1["maxdd"]), h2_dd=float(s2["maxdd"]),
                           h1_shp=float(s1["sharpe"] or 0), h2_shp=float(s2["sharpe"] or 0),
                           calmar=float(s["cagr"]) / max(abs(float(s["maxdd"])), 0.1),
                           expo=float(np.mean(book.get("expo") or [0.0])),
                           up_months=float((m[1:] > m[:-1]).mean() * 100),
                           worst_month=float((m[1:] / m[:-1] - 1).min() * 100),
                           trades=sum(1 for x in book["trades"] if x["side"] in ("BUY", "SELL")),
                           ma_sells=sum("below" in x["reason"] for x in sells),
                           net_sells=sum("safety net" in x["reason"] for x in sells),
                           swap_sells=sum("dropped out" in x["reason"] or "fell out" in x["reason"] for x in sells))


def evaluate(V, out, pool=int(os.environ.get("POOL", 11))):
    jobs = [(lab, name, dict(scanner.PARAMS, **p, rebalance_day=d, phase=ph))
            for lab, p in V.items() for name in DS for d, ph in OFFSETS]
    t0 = time.time()
    with Pool(pool) as pl:
        res = pl.map(run, jobs, chunksize=1)
    raw = {}
    for lab, name, s in res:
        raw.setdefault(lab, {}).setdefault(name, []).append(s)
    base = raw.get("now")
    summ = {}
    for lab, by in raw.items():
        for name, rs in by.items():
            mean = lambda k: round(float(np.mean([x[k] for x in rs])), 2)
            row = {k: mean(k) for k in ("cagr", "maxdd", "sharpe", "h1", "h2", "h1_dd", "h2_dd", "h1_shp", "h2_shp",
                                        "calmar", "expo", "up_months", "worst_month", "trades", "ma_sells", "net_sells",
                                        "swap_sells")}
            row["worst_dd"] = round(min(x["maxdd"] for x in rs), 1)
            if base:
                row["beat_now"] = round(float(np.mean([x["cagr"] > q["cagr"] for x, q in zip(rs, base[name])]) * 100))
            summ.setdefault(lab, {})[name] = row
    if all(l in raw for l in FIXED):   # the plain dial is in this round -> score everything against it
        for lab, by in frontier(raw).items():
            for name, f in by.items():
                summ[lab][name].update(f)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(dict(summary=summ, raw=raw), open(out, "w"), default=float)
    print(f"{len(jobs)} backtests in {time.time() - t0:.0f}s")
    for name in DS:
        print(f"\n== {name} (mean of 20 timings)")
        for lab in V:
            x = summ[lab][name]
            print(f"{lab:40} cagr {x['cagr']:6.1f} h1 {x['h1']:6.1f} h2 {x['h2']:6.1f} dd {x['maxdd']:6.1f} "
                  f"wDD {x['worst_dd']:6.1f} shp {x['sharpe']:4.2f} wMon {x['worst_month']:6.1f} beat {x.get('beat_now', '-')}%"
                  f" expo {x['expo']:.2f} sells ma/net/swap {x['ma_sells']:.0f}/{x['net_sells']:.0f}/{x['swap_sells']:.0f}"
                  + (f" | edge {x['edge']:+5.1f} h1 {x['edge_h1']:+5.1f} h2 {x['edge_h2']:+5.1f} above {x['above']}%"
                     if "edge" in x else ""), flush=True)
    return summ


# the plain dial: same rules, fixed share in stocks. a smarter exposure rule has to beat this line at the same drop
FIXED = ("fixed 0.4", "now", "fixed 0.6", "fixed 0.75", "fixed 1.0 (no borrowing)")


def _line(pts):
    xs, ys = zip(*sorted(pts))
    ys = np.maximum.accumulate(ys)
    return lambda x: float(np.interp(x, xs, ys)) if x <= xs[-1] else float("nan")


def frontier(raw):
    """cagr points above the plain dial (fixed 0.4-1.0) at the same average drop. calmar alone would just pick the
    riskiest one: on this bot the dial's calmar goes up with risk. nan = deeper drop than 1.0x, counts as a fail"""
    out = {}
    for name in DS:
        mean = lambda lab, k: float(np.mean([x[k] for x in raw[lab][name]]))
        for tag, c, d in (("edge", "cagr", "maxdd"), ("edge_h1", "h1", "h1_dd"), ("edge_h2", "h2", "h2_dd")):
            line = _line([(abs(mean(l, d)), mean(l, c)) for l in FIXED])
            for lab in raw:
                out.setdefault(lab, {}).setdefault(name, {})[tag] = round(mean(lab, c) - line(abs(mean(lab, d))), 2)
        for lab in raw:   # same test inside each of the 20 timings
            ok = []
            for i in range(len(OFFSETS)):
                li = _line([(abs(raw[l][name][i]["maxdd"]), raw[l][name][i]["cagr"]) for l in FIXED])
                x = raw[lab][name][i]
                ok.append(x["cagr"] - li(abs(x["maxdd"])) > 0)
            out[lab][name]["above"] = round(100 * float(np.mean(ok)))
    return out


ROUNDS = {
    "r9": {
        "now": {},
        "own form: borrow less when losing (50d)": dict(eqc_ma=50, eqc_low=1.0),
        "own form: borrow less when losing (20d)": dict(eqc_ma=20, eqc_low=1.0),
        "own form: 50d, x1.2 when winning": dict(eqc_ma=50, eqc_low=1.0, eqc_boost=1.2, eqc_cap=1.75),
        "ban swapped-out losers 30d": dict(swap_ban=30),
        "ban swapped-out losers 90d": dict(swap_ban=90),
        "safety-net ban 180d": dict(stop_ban_days=180),
        "tighter net on +50% winners (18%)": dict(trail_tiers=[[0.5, 0.18]]),
        "tighter net: +50%->20%, +100%->15%": dict(trail_tiers=[[0.5, 0.20], [1.0, 0.15]]),
        "borrow ladder 1.75/1.5/1.25/1.0": dict(vol_lev=[[0.12, 1.75], [0.20, 1.5], [0.30, 1.25], [9.0, 1.0]]),
        "borrow 1.75 calm / 1.4 / 1.0": dict(vol_lev=[[0.15, 1.75], [0.25, 1.4], [9.0, 1.0]]),
        "6 stocks": dict(n=6),
        "5 stocks": dict(n=5),
        "bet sizes score^1.5": dict(weight_pow=1.5),
        "swap at top 18 (2.5x)": dict(mid_rank=2.5),
    },
}

# round 10: spend the drawdown room the daily swaps freed up. A grid of borrowing ladders x holdings x bet sizing;
# the winner is the highest return whose average worst drop stays inside the old rules' (-44% all, -48% big).
LADDERS = {"L1.5": [[0.15, 1.5], [0.25, 1.25], [9.0, 1.0]],          # today
           "L1.75": [[0.15, 1.75], [0.25, 1.4], [9.0, 1.0]],
           "L2.0": [[0.12, 2.0], [0.18, 1.6], [0.25, 1.3], [9.0, 1.0]],
           "L2.0b": [[0.15, 2.0], [0.25, 1.5], [9.0, 1.0]]}
ROUNDS["r11"] = {   # robustness of the round-10 pick: 1.75x when calm, 1.4x normal, 7 stocks
    "now": {},
    "pick: calm<15% 1.75 / <25% 1.4": dict(vol_lev=[[0.15, 1.75], [0.25, 1.4], [9.0, 1.0]]),
    "calm line 12%": dict(vol_lev=[[0.12, 1.75], [0.25, 1.4], [9.0, 1.0]]),
    "calm line 18%": dict(vol_lev=[[0.18, 1.75], [0.25, 1.4], [9.0, 1.0]]),
    "calm 1.65x": dict(vol_lev=[[0.15, 1.65], [0.25, 1.4], [9.0, 1.0]]),
    "calm 1.85x": dict(vol_lev=[[0.15, 1.85], [0.25, 1.4], [9.0, 1.0]]),
    "normal 1.3x": dict(vol_lev=[[0.15, 1.75], [0.25, 1.3], [9.0, 1.0]]),
    "normal 1.5x": dict(vol_lev=[[0.15, 1.75], [0.25, 1.5], [9.0, 1.0]]),
    "now @ 10% margin interest": dict(margin_rate=0.10),
    "pick @ 10% margin interest": dict(vol_lev=[[0.15, 1.75], [0.25, 1.4], [9.0, 1.0]], margin_rate=0.10),
}
ROUNDS["r12"] = {   # retune everything else on top of the 2x setting
    "now": {},
    "bet sizes score^1.5": dict(weight_pow=1.5),
    "max 50% in one stock": dict(weight_cap=0.5),
    "rebalance every 3 weeks": dict(every_weeks=3),
    "keep top 21 at rebalance": dict(exit_rank=3),
    "safety net 30%": dict(trail_pct=0.30),
    "safety net 20%": dict(trail_pct=0.20),
    "jump filter 25%": dict(max_gap=0.25),
    "within 15% of 52w high": dict(near_high=0.85),
    "trend window 120d": dict(window=120),
    "trend window 70d": dict(window=70),
    "swap at top 24": dict(mid_rank=3.5),
    "$100M+ traded a day": dict(min_dollar_vol=100e6),
}
ROUNDS["r13"] = {   # the AI judge (walk-forward LightGBM), every way it could steer the bot
    "now": {},
    "judge ranks (top10%)": dict(judge_src="top10", rank_by="judge"),
    "blend 50/50 (top10%)": dict(judge_src="top10", rank_by="blend"),
    "veto worst 20% (top10%)": dict(judge_src="top10", judge_veto=0.2),
    "veto worst 40% (top10%)": dict(judge_src="top10", judge_veto=0.4),
    "rerank top40 by judge": dict(judge_src="top10_rerank_top40", rank_by="blend", judge_w=1.0),
    "blend 50/50 (rerank top40)": dict(judge_src="top10_rerank_top40", rank_by="blend"),
    "veto worst 30% of top40": dict(judge_src="top10_rerank_top40", judge_veto=0.3),
    "blend 50/50 (return model)": dict(judge_src="ret", rank_by="blend"),
    "veto worst 30% (return model)": dict(judge_src="ret", judge_veto=0.3),
}
NB = [[9.0, 1.0]]
DEF = [[0.15, 1.0], [0.25, 0.6], [9.0, 0.3]]
ROUNDS["r14"] = {   # Iyan, Nov 5 after -28% in a week at 2x: the smallest drops that still beat the S&P 500
    "now": {},
    "no borrowing": dict(vol_lev=NB),
    "no borrowing, 10 stocks": dict(vol_lev=NB, n=10),
    "no borrowing, 15 equal stocks": dict(vol_lev=NB, n=15, weight="equal"),
    "no borrowing, net 15%": dict(vol_lev=NB, trail_pct=0.15),
    "no borrowing, net 10%": dict(vol_lev=NB, trail_pct=0.10),
    "half stocks / half T-bills": dict(vol_lev=[[9.0, 0.5]], down_lev=0.5),
    "no borrowing, T-bills in downtrend": dict(vol_lev=NB, down_lev=0.0),
    "defensive: 1.0 calm / 0.6 / 0.3": dict(vol_lev=DEF, down_lev=0.3),
    "no borrowing + losing-streak brake": dict(vol_lev=NB, eqc_ma=20, eqc_low=0.5),
    "defensive + brake + 10 stocks + net 15%": dict(vol_lev=DEF, down_lev=0.3, eqc_ma=20, eqc_low=0.5, n=10, trail_pct=0.15),
}
# round 15 (dec 2026): every row runs with the live AI judge and t-bill interest, so "now" really is the live bot.
# first: python research/judge_exp.py "top10%"
J = dict(judge_src="top10")
fx = lambda k: dict(vol_lev=[[9.0, k]], down_lev=k)
OWN = dict(risk_days=63, lev_lo=0.3, lev_hi=1.0)
R15A = {   # how much goes into stocks. judged vs the plain dial (fixed 0.4-1.0) at the same drop, see frontier()
    "now": {},
    "now, cash earns 0 (old math)": dict(tbill_interest=False),
    "fixed 0.4": fx(0.4), "fixed 0.6": fx(0.6), "fixed 0.75": fx(0.75), "fixed 1.0 (no borrowing)": fx(1.0),
    "spy-vol target 6%": dict(spy_target=0.06, lev_lo=0.3, lev_hi=1.0),
    "spy-vol target 8%": dict(spy_target=0.08, lev_lo=0.3, lev_hi=1.0),
    "own-vol 18%": dict(OWN, risk_target=0.18),
    "own-vol 22%": dict(OWN, risk_target=0.22),
    "own-vol 26%": dict(OWN, risk_target=0.26),
    "own-vol 22%, 126 days": dict(OWN, risk_target=0.22, risk_days=126),
    "own-vol 22%, 0.4-0.75": dict(OWN, risk_target=0.22, lev_lo=0.4, lev_hi=0.75),
    "own-vol 22%, 0.4 if wild/down": dict(OWN, risk_target=0.22, risk_cap_ladder=True,
                                          vol_lev=[[0.25, 1.0], [9.0, 0.4]], down_lev=0.4),
    "own-vol 22% + daily trim": dict(OWN, risk_target=0.22, lev_sync=0.25),
    "ladder .8 calm/.6/.3, down .3": dict(vol_lev=[[0.15, 0.8], [0.25, 0.6], [9.0, 0.3]], down_lev=0.3),
}
R15B = {   # picks, bet sizes and exits on top of the half-and-half rule
    "now": {},
    "ref: no judge (r14 rules)": dict(judge_veto=0),
    "holdings may jump up": dict(up_jumps="hold"),
    "trend break = 2 closes under": dict(ma_confirm=2),
    "judge blocks buys only": dict(judge_hold="keep"),
    "judge veto 30%": dict(judge_veto=0.3),
    "max 25% in one stock": dict(weight_cap=0.25),
    "bet sizes score^0.5": dict(weight_pow=0.5),
    "score per unit of risk": dict(weight="score_atr"),
    "risk parity 1/ATR (clenow)": dict(weight="inv_atr"),
    "5 stocks": dict(n=5),
    "max 25% @0.54x (same risk)": dict(weight_cap=0.25, vol_lev=[[9.0, 0.54]], down_lev=0.54),
    "score/risk @0.55x (same risk)": dict(weight="score_atr", vol_lev=[[9.0, 0.55]], down_lev=0.55),
    "hold loose: jumps + 2 closes": dict(up_jumps="hold", ma_confirm=2),
    "hold loose + judge buys only": dict(up_jumps="hold", ma_confirm=2, judge_hold="keep"),
    "hold loose + judge buys only + max 25%": dict(up_jumps="hold", ma_confirm=2, judge_hold="keep", weight_cap=0.25),
}
ROUNDS["r15a"] = {k: dict(J, **v) for k, v in R15A.items()}
ROUNDS["r15b"] = {k: dict(J, **v) for k, v in R15B.items()}
ROUNDS["r15_regress"] = {"now": dict(tbill_interest=False)}   # old math, no judge: must equal r14_refresh "now" exactly
ROUNDS["r15_det"] = {"now": J, "own-vol 22%": dict(J, **OWN, risk_target=0.22)}   # must equal r15a's rows exactly
ROUNDS["r10"] = {"now": {}}
for lname, lad in LADDERS.items():
    for n in (5, 6, 7):
        for pw in (1.0, 1.5):
            if lname == "L1.5" and n == 7 and pw == 1.0:
                continue                                   # that's "now"
            ROUNDS["r10"][f"{lname} n{n} pow{pw}"] = dict(vol_lev=lad, n=n, weight_pow=pw)

if __name__ == "__main__":
    rnd = sys.argv[1]
    for name in DS:   # fetch bil once here, not in every worker at the same time
        scanner.tbill_returns(panel(name)["C"].index)
    evaluate(ROUNDS[rnd], os.path.join(HERE, "results", f"{rnd}.json"))
