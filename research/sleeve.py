"""second stock sleeve for the idle half of the account. the live bot keeps 0.5x in momentum stocks and parks the rest
in bil (t-bills). this tests putting part of that idle half into a "dip sleeve" (buy short rsi(2) dips in the 500 most
traded stocks above their 200-day average, sell on the bounce) and, as the fallback, a month-turn spy sleeve. both run
next to the live momentum bot from the production engine, 20 timings x 2 datasets like train.py, and get a pass/fail
from the ship gate in gate() below (build spec 2.6 = sleeve spec section 9 with the new G2, set before this run).
base B = what round 15 shipped. it shipped nothing, so B = NOW15 = live params + judge top10 + bil interest.

    python research/sleeve.py          # everything, ~25-35 min on 3 processes (POOL=1..3, FRESH=1 redoes stage 1)

how the two sleeves share one account (scanner.py stays untouched, so this is an overlay on its output):
  - momentum = scanner.backtest(train.panel(name), train.inds(name, p), p) with the live params (judge on, bil interest
    on), once per timing. from it i use the curve M, its cash cm at each close (from book["expo"]), its cash right after
    the open trades, and the trade list
  - account A = k * M + X + V. k * M = momentum's own run scaled to the account, X = extra cash (every sleeve buy and
    sell goes through it and it earns bil, so dollars in dips give up bil's yield), V = the sleeve's positions at the
    close. real cash = k * cm + X
  - the sleeve buys from the bil pile, sized off A at the previous close: room = min(cash, share * A - dips held)
  - after every close k = A / M, so momentum keeps the share of the whole account it has alone (0.5x target) and the
    sleeve's wins or losses don't dilute it. live that resize happens at the 4-weekly rebalance, here it's daily and
    free (a hair rosy). k only grows as far as cash still covers momentum's buys up to its 0.5x target, which is what
    the one-book engine does when it blocks momentum for lack of cash. so stocks never top 1.0x and nothing's borrowed
  - if momentum's open trades still need cash the dips are using (a gap down, a bil payout day) the dips give way: a
    slice of every dip is sold at that open. counted as "gave", R4 checks cash never goes under 0
  - share = 0 gives X = 0 and V = 0, k stays 1.0 and the account is momentum's curve bit for bit (R1, asserted)
  - "momentum has it" = momentum holds it at the close or its trade list shows a buy of it at the next open
fills: a dip buy is a limit at the signal day's close, filled the next day only if that day's low <= the limit, at the
open if it opened lower. exits at the next open. 0.05% a side (scanner.FEE), plus a 2x run. signals only use data up
to day t's close (R2). the panels use today's stock list, so every long-stock result here is too rosy (survivorship).
"""
import json
import math
import os
import pickle
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from multiprocessing import Pool

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import bot  # noqa: E402
import scanner  # noqa: E402
import train as T  # noqa: E402

FEE, START, MARGIN = scanner.FEE, 260, scanner.PARAMS["margin_rate"]
SHARES = (0.25, 0.35, 0.5)
POOL = max(1, min(int(os.environ.get("POOL", 3)), 3))   # the box is shared, 3 processes max
ARR = os.path.join(scanner.CACHE, "sleeve")
LOG = os.path.join(HERE, "sleeve.log")
OUT = os.path.join(HERE, "results", "sleeve.json")
DEC = os.path.join(HERE, "sleeve_decision.json")
BT = os.path.join(HERE, "sleeve_backtest.json")
R15 = os.path.join(HERE, "r15_decision.json")
NOW = dict(scanner.PARAMS, judge_src="top10")            # the live bot
LEV = max([v for _, v in NOW["vol_lev"]] + [NOW["down_lev"]])   # momentum's stock target, 0.5x
BUF = 0.002                                              # a hair of slack for a gap or a bil payout at the open
KEYS = ("O", "L", "C", "rsi2", "ma3", "ma5", "ma10", "tma", "liq", "worst3", "drop3", "atr")

# dip sleeve v1 (spec section 3) and the one-step variants around it. first value = the default
KNOBS = dict(rsi=[5, 2, 10], exit=["ma5", "ma3", "ma10", "rsi70"], max_days=[10, 5, 15],
             entry=[0.0, "open", 0.01, 0.02, 0.03], slots=[10, 5, 15], max_new=[None, 2, 3, 5],
             regime=["on", "off", "exit"], shock=[-0.08, None, -0.06, -0.10], liq=[500, 300, 1000],
             stop=[None, 0.10, 0.15], sizing=["equal", "atr"])
EXTRA = dict(split=["fixed", "borrow", "volcut"], fill=["touch", "through"])   # account split + fill tests, not neighbors
BASE = dict({k: v[0] for k, v in KNOBS.items()}, **{k: v[0] for k, v in EXTRA.items()})
FAMILY = [BASE] + [dict(BASE, **{k: v}) for k, vals in KNOBS.items() for v in vals[1:]]
EXTRAS = [dict(BASE, split="borrow"), dict(BASE, split="volcut"), dict(BASE, fill="through")]
TOM0 = dict(tin=-2, tout=4, regime=False)                 # month-turn default: in 2nd-to-last day, out on day 4

_LOG = []


def log(s=""):
    print(s, flush=True)
    _LOG.append(s)
    with open(LOG, "w", encoding="utf-8") as f:
        f.write("\n".join(_LOG) + "\n")


def label(c):
    if "tin" in c:
        return f"month-turn in {c['tin']} out +{c['tout']}" + (" (spy>200d)" if c["regime"] else "")
    if c.get("placebo"):
        return f"placebo seed {c['placebo']}"
    d = [f"{k} {c[k]}" for k in list(KNOBS) + list(EXTRA) if c[k] != BASE[k]]
    return ", ".join(d) or "default"


def ckey(c):
    return tuple(sorted((k, v) for k, v in c.items() if k != "q"))


def neighbors(c):
    return [dict(c, **{k: v}) for k, vals in KNOBS.items() for v in vals if v != c[k]]


# ---------------------------------------------------------------- data

def build(P, cr=None):
    """what the dip sleeve looks at, stocks only (spy split out). all causal: row t only uses rows <= t"""
    st = [c for c in P["C"].columns if c != "SPY"]
    C, O, H, L, V = (P[k][st] for k in "COHLV")
    d = C.diff()
    up = d.clip(lower=0).ewm(alpha=0.5, adjust=False).mean()      # wilder smoothing, n=2
    dn = (-d.clip(upper=0)).ewm(alpha=0.5, adjust=False).mean()
    rsi = (100 - 100 / (1 + up / dn)).where(dn > 0, 100.0).where(C.notna())
    prev = C.shift(1)
    tr = np.fmax(np.fmax(H - L, (H - prev).abs()), (L - prev).abs())
    A = dict(O=O, L=L, C=C, rsi2=rsi, ma3=C.rolling(3).mean(), ma5=C.rolling(5).mean(), ma10=C.rolling(10).mean(),
             tma=C.rolling(200).mean(), liq=(C * V).rolling(20).mean().rank(axis=1, ascending=False),
             worst3=(C / prev - 1).rolling(3).min(), drop3=C / C.shift(3) - 1, atr=tr.rolling(20).mean())
    A = {k: np.ascontiguousarray(v.to_numpy(dtype=float)) for k, v in A.items()}
    spy = P["C"]["SPY"]
    if cr is None:
        cr = scanner.tbill_returns(P["C"].index).to_numpy()
    meta = dict(dates=list(P["C"].index), cols=st, cr=np.asarray(cr, float),
                spy_o=P["O"]["SPY"].to_numpy(float), spy_l=P["L"]["SPY"].to_numpy(float), spy_c=spy.to_numpy(float),
                regime=(spy > spy.rolling(200).mean()).to_numpy(),
                spy_vol=(spy.pct_change().rolling(20).std() * math.sqrt(252)).to_numpy())
    return A, meta


def save_arrays():
    os.makedirs(ARR, exist_ok=True)
    for name, f in T.DS.items():
        tag = os.path.join(ARR, f"{name}_meta.pkl")
        if os.path.exists(tag) and pickle.load(open(tag, "rb")).get("src") == f:
            continue
        A, meta = build(T.panel(name))
        for k, v in A.items():
            np.save(os.path.join(ARR, f"{name}_{k}.npy"), v)
        with open(tag, "wb") as fh:
            pickle.dump(dict(meta, src=f), fh)


_D = {}


def data(name):
    if name not in _D:
        with open(os.path.join(ARR, f"{name}_meta.pkl"), "rb") as f:
            D = pickle.load(f)
        D.update({k: np.load(os.path.join(ARR, f"{name}_{k}.npy"), mmap_mode="r") for k in KEYS})
        _D[name] = D
    return _D[name]


def yahoo_daily(sym):
    """daily bars since the start (spy from 1993). range=max comes back monthly, so it asks for period1=0"""
    path = os.path.join(scanner.CACHE, f"long_{sym.replace('^', '')}_{datetime.now().date()}.json")
    if not os.path.exists(path):
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
               f"?interval=1d&period1=0&period2={int(time.time())}")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.load(r)["chart"]["result"][0]
        q, adj = res["indicators"]["quote"][0], res["indicators"]["adjclose"][0]["adjclose"]
        day = lambda t: datetime.fromtimestamp(t, bot.ET).date().isoformat()
        rows = {day(t): [q["open"][i], q["high"][i], q["low"][i], q["close"][i], adj[i]]
                for i, t in enumerate(res["timestamp"]) if q["close"][i] is not None}
        os.makedirs(scanner.CACHE, exist_ok=True)
        with open(path, "w") as f:
            json.dump(rows, f)
    with open(path) as f:
        rows = json.load(f)
    return pd.DataFrame.from_dict(rows, orient="index", columns=["O", "H", "L", "C", "A"]).astype(float).sort_index()


def long_data():
    """spy since 1993 as a one-stock 'panel' + cash: bil's total return from mid 2007, 13-week t-bill yield before"""
    spy, bil, irx = yahoo_daily("SPY"), yahoo_daily("BIL"), yahoo_daily("^IRX")
    spy = spy[spy[["O", "H", "L", "C"]].notna().all(axis=1)]
    dates = list(spy.index)
    b = bil["A"].reindex(dates).ffill().pct_change(fill_method=None)
    i = irx["C"].reindex(dates).ffill().shift(1) / 100 / 252
    cr = b.where(pd.Index(dates) > bil.index[0], i).fillna(0.0)
    P = {k: pd.DataFrame({"SPY": spy[k], "X": spy[k]}) for k in "OHLC"}
    P["V"] = pd.DataFrame({"SPY": 1.0, "X": 1.0}, index=spy.index)
    A, meta = build(P, cr=cr.to_numpy())
    return dict(meta, **A)


# ---------------------------------------------------------------- the account (overlay on momentum's run)

def bills(D):
    """no momentum: the whole account in bil"""
    M = 10000.0 * np.cumprod(1 + D["cr"][START:])
    return dict(M=M, cm=M, cmo=M, expo=np.zeros(len(M)), held=None, lev=0.0)


def resize(k, X, A, vd, M, mv, lev):
    """after the close: momentum back to its share of the whole account (k = A / M), but only as far as cash covers its
    buys up to its target. returns (k, X, capped)"""
    if X == 0.0 and vd == 0.0:
        return k, X, False                                    # nothing in the sleeve: exactly momentum's day
    k2, d = A / M, max(lev * M, mv) * (1 + BUF)
    cap = d > 0 and k2 > (A - vd) / d
    if cap:
        k2 = (A - vd) / d
    return k2, A - k2 * M - vd, cap


def bil_day(k, X, cm0, cr):
    """the day's bil (or margin) on the real cash, minus what momentum's own cash already earns inside M"""
    cp = k * cm0 + X
    if X == 0.0 and cp >= 0:
        return 0.0, 0.0
    tot = cp * cr if cp >= 0 else cp * MARGIN / 252
    return tot - k * cm0 * cr, (-tot if cp < 0 else 0.0)


class Acct:
    """the account = k * momentum's run + extra cash X + the sleeve's positions, one cash pool"""

    def __init__(s, mom, cr):
        s.M, s.cm, s.cmo, s.cr, s.lev = mom["M"], mom["cm"], mom["cmo"], cr, mom["lev"]
        s.mv = s.M - s.cm                                     # momentum's stocks at each close
        s.k, s.X, s.vd, s.A = 1.0, 0.0, 0.0, [float(s.M[0])]
        s.low, s.neg, s.margin, s.bad, s.capped, s.gave = 0.0, 0, 0.0, False, 0, 0.0
        s.ex = [float(s.mv[0] / s.M[0])]                     # stocks / account at each close

    def open(s, i):
        x, m = bil_day(s.k, s.X, s.cm[i - 1], s.cr[START + i])
        s.X += x
        s.margin += m
        s.cash = s.k * s.cmo[i] + s.X                         # real cash after momentum's own trades at the open
        s.bad = False

    def trade(s, x):                                          # + money in (a sell), - money out (a buy)
        s.cash += x
        s.X += x

    def mid(s):
        s._chk(s.cash)

    def _chk(s, c):
        if c < -0.01:
            s.bad = True
        s.low = min(s.low, c / s.A[-1])

    def close(s, i, vd):
        A = s.k * s.M[i] + s.X + vd
        s.ex.append((s.k * s.mv[i] + vd) / A)
        s.k, s.X, cap = resize(s.k, s.X, A, vd, s.M[i], s.mv[i], s.lev)
        s.capped += cap
        s.vd = vd
        s.A.append(A)
        s._chk(s.k * s.cm[i] + s.X)
        s.neg += s.bad


def give_way(acct, pos, px, i, fee, trades, done):
    """momentum comes first: if its open trades need cash the dips are using, sell the same slice of every dip at the
    open. px(j) = today's open or None"""
    ok = {j: px(j) for j in pos if px(j) is not None}
    v = sum(pos[j][0] * p * (1 - fee) for j, p in ok.items())
    if v <= 0:
        return
    f = min(1.0, -acct.cash * (1 + 1e-9) / v)
    for j, p in ok.items():
        h = pos[j]
        sh = h[0] if f >= 1.0 else h[0] * f
        acct.trade(sh * p * (1 - fee))
        acct.gave += sh * p
        trades.append((i, "P", j, sh, p))
        h[0] -= sh
        if f >= 1.0:
            pos.pop(j)
            done.append((p * (1 - fee) / (h[1] * (1 + fee)) - 1, i - h[2], "gave way to momentum"))


def replay(D, mom, trades, fee):
    """R3: rebuild the account from the trade list + closes + bills only, none of sim()'s state"""
    C, cr, M, cm, sc = D["C"], D["cr"], mom["M"], mom["cm"], D["spy_c"]
    mv = M - cm
    by = {}
    for x in trades:
        by.setdefault(x[0], []).append(x)
    hold, last = {}, {}
    k, X, A = 1.0, 0.0, [float(M[0])]
    for i in range(1, len(M)):
        t = START + i
        X += bil_day(k, X, cm[i - 1], cr[t])[0]
        for _, side, j, sh, px in by.get(i, ()):
            if side == "B":
                hold[j], last[j] = sh, px
                X -= sh * px * (1 + fee)
            elif side == "S":
                del hold[j]
                X += sh * px * (1 - fee)
            else:                                             # a slice sold to make room for momentum
                hold[j] -= sh
                X += sh * px * (1 - fee)
        v = 0.0
        for j, sh in hold.items():
            c = sc[t] if j < 0 else C[t, j]
            if c == c:
                last[j] = c
            v += sh * last[j]
        a = k * M[i] + X + v
        k, X, _ = resize(k, X, a, v, M[i], mv[i], mom["lev"])
        A.append(a)
    return np.array(A)


def row(A, dates):
    curve = list(zip(dates, (float(x) for x in A)))
    h = len(curve) // 2
    s, s1, s2 = scanner.stats(curve), scanner.stats(curve[:h]), scanner.stats(curve[h:])
    m = np.asarray(A)[::21]
    return dict(cagr=float(s["cagr"]), maxdd=float(s["maxdd"]), sharpe=float(s["sharpe"] or 0), h1=float(s1["cagr"]),
                h2=float(s2["cagr"]), worst_month=float((m[1:] / m[:-1] - 1).min() * 100),
                up_months=float((m[1:] > m[:-1]).mean() * 100), final=round(float(A[-1]), 2))


def finish(D, mom, acct, done, trades, n, fee, vds, r3, curve, rets, F=None):
    A = np.array(acct.A)
    r = row(A, D["dates"][START:])
    rt = [x[0] for x in done]
    win, loss = [x for x in rt if x > 0], [x for x in rt if x <= 0]
    vd = np.array(vds)
    te = np.array(acct.ex)
    ex = {}
    for x in done:
        ex[x[2]] = ex.get(x[2], 0) + 1
    r.update(dip_trades=len(done), dip_trades_yr=len(done) / (n / 252),
             dip_win=100 * len(win) / len(rt) if rt else 0.0,
             dip_avg_win=100 * float(np.mean(win)) if win else 0.0, dip_avg_loss=100 * float(np.mean(loss)) if loss else 0.0,
             dip_avg_ret=100 * float(np.mean(rt)) if rt else 0.0,
             dip_avg_days=float(np.mean([x[1] for x in done])) if done else 0.0,
             dip_in_market=100 * float((vd > 0).mean()), dip_expo=float((vd / A).mean()), tot_expo=float(te.mean()),
             max_expo=float(te.max()), exits=ex, neg_days=int(acct.neg), low_cash=100 * acct.low,
             margin=round(acct.margin, 2), capped=int(acct.capped), gave=100 * acct.gave / float(np.mean(A)))
    if F is not None:
        r["funnel"] = F
    if r3:
        r["r3"] = float(np.max(np.abs(replay(D, mom, trades, fee) - A)))
    if curve:
        r["A"] = A
    if rets:
        r["rets"] = np.diff(A) / A[:-1]
    return r


# ---------------------------------------------------------------- dip sleeve

_SET = {}


def setups(name, D, c):
    """per day: the dips, best first (lowest rsi2, then the bigger 3-day drop). placebo: random picks, same filters"""
    key = (name, c["rsi"], c["liq"], c.get("placebo"), c.get("q"))
    if name is not None and key in _SET:
        return _SET[key]
    C = D["C"]
    with np.errstate(invalid="ignore"):
        ok = (D["liq"] <= c["liq"]) & (C >= 10) & (C > D["tma"])
        if c.get("placebo"):
            srt = np.random.default_rng(c["placebo"]).random(C.shape)
            hit = ok & (srt < c["q"])
        else:
            srt = D["rsi2"]
            hit = ok & (srt < c["rsi"])
    out = []
    for t in range(len(C)):
        js = np.flatnonzero(hit[t])
        if len(js) > 1:
            js = js[np.lexsort((D["drop3"][t, js], srt[t, js]))]
        out.append(js.tolist())
    if name is not None:
        _SET[key] = out
    return out


def sim(D, c, share, mom=None, fee=FEE, cand=None, r3=False, curve=False, rets=False):
    """one run: the dip sleeve at `share` of the account next to one momentum run (mom=None: the sleeve alone, the
    rest in bills). signals at day t's close, orders fill on t+1"""
    O, L, C = D["O"], D["L"], D["C"]
    n = len(C) - START
    mom = mom or bills(D)
    held = mom.get("held")
    acct = Acct(mom, D["cr"])
    slots, entry, stop, shock, split = c["slots"], c["entry"], c["stop"], c["shock"], c["split"]
    ex_rsi = c["exit"] == "rsi70"
    EX = D["rsi2"] if ex_rsi else D[c["exit"]]
    reg, vol, W3, ATR = D["regime"], D["spy_vol"], D["worst3"], D["atr"]
    through = c["fill"] == "through"
    pos, sells, buys = {}, {}, []                    # pos[j] = [shares, entry px, entry day, stop px, last close]
    F = dict(setups=0, skipped={}, no_slot=0, ordered=0, filled=0, expired=0)
    sk = F["skipped"]
    done, trades, vds = [], [], [0.0]
    for i in range(n):
        t = START + i
        Ct = C[t]
        if i:
            acct.open(i)
            Ot, Lt = O[t], L[t]
            for j in list(sells):                    # exits at the open. they never expire
                px = Ot[j]
                if px == px:
                    h = pos.pop(j)
                    acct.trade(h[0] * px * (1 - fee))
                    done.append((px * (1 - fee) / (h[1] * (1 + fee)) - 1, i - h[2], sells.pop(j)))
                    trades.append((i, "S", j, h[0], px))
            if acct.cash < 0 and pos:
                give_way(acct, pos, lambda j: Ot[j] if Ot[j] == Ot[j] else None, i, fee, trades, done)
            if buys:
                eq = acct.A[-1]
                slot = share * eq / slots
                if split == "borrow":
                    room = acct.cash
                else:
                    vo = sum(h[0] * (Ot[j] if Ot[j] == Ot[j] else h[4]) for j, h in pos.items())
                    room = min(acct.cash, share * eq - vo)
                for j, lim, w in buys:
                    op, lo = Ot[j], Lt[j]
                    if j in pos or op != op or lo != lo:
                        F["expired"] += 1
                        continue
                    if lim is None:
                        px = op
                    elif (lo < lim * 0.999) if through else (lo <= lim):
                        px = max(min(op, lim), lo)       # never under the day's low (bad ticks)
                    else:
                        F["expired"] += 1                # it bounced before we got in
                        continue
                    alloc = min(w * eq, room)
                    if alloc < 0.5 * slot:
                        F["expired"] += 1
                        continue
                    sh = alloc / (px * (1 + fee))
                    acct.trade(-alloc)
                    room -= alloc
                    pos[j] = [sh, px, i, px * (1 - stop) if stop else 0.0, px]
                    F["filled"] += 1
                    trades.append((i, "B", j, sh, px))
                buys = []
            acct.mid()
            if stop:                                 # catastrophe stop: the stop price, or the open if it gapped under
                for j in list(pos):
                    h = pos[j]
                    lo = Lt[j]
                    if lo == lo and lo <= h[3]:
                        op = Ot[j]
                        px = h[3] if (h[2] == i or op != op) else min(op, h[3])
                        pos.pop(j)
                        sells.pop(j, None)
                        acct.trade(h[0] * px * (1 - fee))
                        done.append((px * (1 - fee) / (h[1] * (1 + fee)) - 1, i - h[2], "stop"))
                        trades.append((i, "S", j, h[0], px))
            vd = 0.0
            for j, h in pos.items():
                x = Ct[j]
                if x == x:
                    h[4] = x
                vd += h[0] * h[4]
            acct.close(i, vd)
            vds.append(vd)
        if i == n - 1 or share <= 0:
            continue
        # after the close: exits, then new dips for tomorrow
        if c["regime"] == "exit" and not reg[t]:
            for j in pos:
                sells.setdefault(j, "spy under its 200-day")
        for j, h in pos.items():
            if j in sells:
                continue
            x, e = Ct[j], EX[t, j]
            if x == x and ((e > 70) if ex_rsi else (x > e)):
                sells[j] = "bounced"
            elif i - h[2] >= c["max_days"]:
                sells[j] = "no bounce, time stop"
        js = cand[t]
        if not js:
            continue
        F["setups"] += len(js)
        if c["regime"] != "off" and not reg[t]:
            sk["market trend down"] = sk.get("market trend down", 0) + len(js)
            continue
        cap = int(round(slots / share)) if split == "borrow" else (slots // 2 if split == "volcut" and vol[t] > 0.25 else slots)
        free = cap - len(pos) + len(sells)
        left = c["max_new"] or 10 ** 6
        hs = held[i] if held else ()
        for j in js:
            why = ("news-sized drop" if shock is not None and W3[t, j] <= shock else
                   "already own it" if j in pos else "momentum has it" if j in hs else None)
            if why:
                sk[why] = sk.get(why, 0) + 1
            elif free <= 0 or left <= 0:
                F["no_slot"] += 1
            else:
                x = Ct[j]
                w = share / slots
                if c["sizing"] == "atr":
                    a = ATR[t, j]
                    if a == a and a > 0:
                        w = min(1.5 * share / slots, 0.005 * x / a)
                buys.append((j, None if entry == "open" else x * (1 - entry), w))
                F["ordered"] += 1
                free -= 1
                left -= 1
    return finish(D, mom, acct, done, trades, n, fee, vds, r3, curve, rets, F)


# ---------------------------------------------------------------- month-turn spy sleeve (fallback)

def tom_pairs(dates, tin, tout):
    """{entry day: exit day}: in at the open of trading day `tin` from the month's end, out at the open of trading
    day `tout` of the next month. the calendar is known ahead of time"""
    months = {}
    for t, d in enumerate(dates):
        months.setdefault(d[:7], []).append(t)
    ms = sorted(months)
    return {months[a][tin]: months[b][tout - 1] for a, b in zip(ms, ms[1:])
            if len(months[a]) >= -tin and len(months[b]) >= tout}


def sim_tom(D, c, share, mom=None, fee=FEE, cand=None, r3=False, curve=False, rets=False):
    so, sc, reg = D["spy_o"], D["spy_c"], D["regime"]
    pairs = tom_pairs(D["dates"], c["tin"], c["tout"])
    n = len(sc) - START
    mom = mom or bills(D)
    acct = Acct(mom, D["cr"])
    h, buy, sell = None, None, False
    done, trades, vds = [], [], [0.0]
    for i in range(n):
        t = START + i
        if i:
            acct.open(i)
            if sell and h:
                px = so[t]
                acct.trade(h[0] * px * (1 - fee))
                done.append((px * (1 - fee) / (h[1] * (1 + fee)) - 1, i - h[2], "window over"))
                trades.append((i, "S", -1, h[0], px))
                h, sell = None, False
            if acct.cash < 0 and h:
                ph = {-1: h}
                give_way(acct, ph, lambda j: so[t], i, fee, trades, done)
                if not ph:
                    h, sell = None, False
            if buy is not None:
                eq, px = acct.A[-1], so[t]
                alloc = min(share * eq, acct.cash)
                if alloc >= 0.5 * share * eq:
                    sh = alloc / (px * (1 + fee))
                    acct.trade(-alloc)
                    h = [sh, px, i, buy, px]
                    trades.append((i, "B", -1, sh, px))
                buy = None
            acct.mid()
            if h:
                h[4] = sc[t]
            vd = h[0] * h[4] if h else 0.0
            acct.close(i, vd)
            vds.append(vd)
        if i == n - 1 or share <= 0:
            continue
        if h and t + 1 >= h[3]:
            sell = True
        elif h is None and (t + 1) in pairs and (not c["regime"] or reg[t]):
            buy = pairs[t + 1]
    return finish(D, mom, acct, done, trades, n, fee, vds, r3, curve, rets)


# ---------------------------------------------------------------- jobs (worker side)

_MOM, _HELD = None, {}


def momo(name, d, ph):
    """momentum run (live rules, one timing) with the 'momentum has it' sets built per day"""
    global _MOM
    if _MOM is None:
        with open(os.path.join(ARR, "mom.pkl"), "rb") as f:
            _MOM = pickle.load(f)
    key = (name, d, ph)
    if key not in _HELD:
        m = _MOM[key]
        n = len(m["M"])
        held = [set() for _ in range(n)]
        for j, lo, hi in m["blocks"]:
            for t in range(max(lo, START), min(hi, START + n)):
                held[t - START].add(j)
        _HELD[key] = dict(m, held=held)
    return _HELD[key]


def mom_job(job):
    """the live momentum bot from the production engine, one timing"""
    name, d, ph, carry = job
    p = dict(NOW, rebalance_day=d, phase=ph, tbill_interest=carry)
    P = T.panel(name)
    book, curve = scanner.backtest(P, T.inds(name, p), p)
    dates = list(P["C"].index)
    M = np.array([x[1] for x in curve], float)
    out = dict(name=name, d=d, ph=ph, carry=carry, row=row(M, dates[START:]), expo_mean=float(np.mean(book["expo"])))
    if not carry:
        return out
    expo = np.array(book["expo"], float)
    col = {s: j for j, s in enumerate(c for c in P["C"].columns if c != "SPY")}
    tix = {x: t for t, x in enumerate(dates)}
    stopcash = np.zeros(len(M))
    openb, blocks = {}, []
    for x in book["trades"]:
        if x["side"] == "BUY":
            openb[x["sym"]] = tix[x["date"]]
        elif x["side"] == "SELL":
            if x["sym"] in openb:      # held from the buy day, blocked from the close before it (buying next open)
                blocks.append((col[x["sym"]], openb.pop(x["sym"]) - 1, tix[x["date"]]))
            if x["reason"].startswith("safety net"):      # stops fill after the open trades
                stopcash[tix[x["date"]] - START] += x["shares"] * x["price"] * (1 - FEE)
    blocks += [(col[s], t0 - 1, len(dates)) for s, t0 in openb.items()]
    cm = M * (1 - expo)
    out.update(M=M, expo=expo, cm=cm, cmo=cm - stopcash, blocks=blocks, lev=LEV)
    return out


def dip_job(job):
    """one config on one dataset: the sleeve alone (0.5 of the account, rest in bills) + next to momentum at each
    share x 20 timings"""
    name, c, fee, shares, o = job
    D = data(name)
    tom = "tin" in c
    run = sim_tom if tom else sim
    cand = None if tom else setups(name, D, c)
    out = dict(name=name, cfg=c, key=ckey(c), fee=fee, combo={}, curve={})
    if o.get("alone"):
        out["alone"] = run(D, c, 0.5, None, fee, cand, r3=True, rets=True)
    for s in shares:
        rows, curves = [], []
        for d, ph in T.OFFSETS:
            m = momo(name, d, ph)
            r = run(D, c, s, m, fee, cand, r3=o.get("r3", True), curve=o.get("curve") or o.get("r1"))
            if o.get("r1"):
                r["r1"] = bool(np.array_equal(r.pop("A"), m["M"]))
            elif "A" in r:
                A = r.pop("A")
                curves.append(A / A[0] * 10000)
            rows.append(r)
        out["combo"][s] = rows
        if curves:
            out["curve"][s] = np.mean(curves, axis=0)
    return out


def r2_job(job):
    """R2 no look-ahead: rebuild from the panel cut at day t, day t's numbers and setups must match the full build.
    cut runs: the sleeve alone on a cut panel must give the same curve up to the cut as on the full panel"""
    name, ts, cuts = job
    P, full = T.panel(name), data(name)
    cut = lambda t: {k: v.iloc[:t + 1] for k, v in P.items()}
    bad, diff = 0, 0.0
    c0 = dict(BASE)
    for t in ts:
        A, meta = build(cut(t), cr=full["cr"][:t + 1])
        for k in KEYS:
            a, b = A[k][t], np.asarray(full[k][t])
            if not np.array_equal(a, b, equal_nan=True):
                diff = max(diff, float(np.nanmax(np.abs(a - b))))
        if meta["regime"][t] != full["regime"][t] or not np.array_equal(meta["spy_vol"][t], full["spy_vol"][t], equal_nan=True):
            diff = max(diff, 1.0)
        bad += setups(None, dict(meta, **A), c0)[t] != setups(name, full, c0)[t]
    runs = []
    if cuts:
        ref = sim(full, c0, 0.5, None, FEE, setups(name, full, c0), curve=True)["A"]
        for t in cuts:
            A, meta = build(cut(t), cr=full["cr"][:t + 1])
            Dt = dict(meta, **A)
            a = sim(Dt, c0, 0.5, None, FEE, setups(None, Dt, c0), curve=True)["A"]
            runs.append((t, float(np.max(np.abs(a - ref[:len(a)])))))
    return name, len(ts), bad, diff, runs


# ---------------------------------------------------------------- scoring (parent side)

def episodes(v):
    """peak-to-trough drops, deepest first: [(peak day, trough day)]"""
    out, pk, tr = [], 0, None
    for i in range(1, len(v)):
        if v[i] >= v[pk]:
            if tr is not None:
                out.append((pk, tr))
                tr = None
            pk = i
        elif tr is None or v[i] < v[tr]:
            tr = i
    if tr is not None:
        out.append((pk, tr))
    return sorted(out, key=lambda e: v[e[1]] / v[e[0]])


def corr_stats(MB, AD, spy):
    """the sleeve alone (AD) next to the momentum book (MB): daily + 21-day correlation, its average day on momentum's
    worst 5% of days, and how often it was also down over momentum's 10 deepest drops"""
    rb, rd = np.diff(MB) / MB[:-1], np.diff(AD) / AD[:-1]
    mb, md = MB[::21], AD[::21]
    worst = rb <= np.quantile(rb, 0.05)
    eps = episodes(MB)[:10]
    return dict(daily=float(np.corrcoef(rb, rd)[0, 1]),
                monthly=float(np.corrcoef(mb[1:] / mb[:-1] - 1, md[1:] / md[:-1] - 1)[0, 1]),
                on_mom_worst=float(rd[worst].mean() * 100), mom_on_worst=float(rb[worst].mean() * 100),
                dd_overlap=float(np.mean([AD[b] < AD[a] for a, b in eps]) * 100),
                spy=float(np.corrcoef(np.diff(spy) / spy[:-1], rd)[0, 1]))


def mean_row(rows, B=None):
    m = lambda k: round(float(np.mean([r[k] for r in rows])), 3)
    x = {k: m(k) for k in ("cagr", "h1", "h2", "maxdd", "sharpe", "worst_month", "up_months", "tot_expo", "max_expo",
                           "dip_expo", "dip_trades_yr", "dip_win", "dip_avg_win", "dip_avg_loss", "dip_avg_ret",
                           "dip_avg_days", "dip_in_market", "low_cash", "gave") if k in rows[0]}
    x["worst_dd"] = min(r["maxdd"] for r in rows)
    x["worst_cagr"] = min(r["cagr"] for r in rows)
    if "neg_days" in rows[0]:
        x["neg_days"] = int(sum(r["neg_days"] for r in rows))
        x["neg_runs"] = int(sum(r["neg_days"] > 0 for r in rows))
        x["r3"] = max(r.get("r3", 0.0) for r in rows)
        x["low_cash_min"] = round(min(r["low_cash"] for r in rows), 3)
        x["capped_days"] = round(float(np.mean([r["capped"] for r in rows])), 1)
        x["gave_runs"] = int(sum(r["gave"] > 0 for r in rows))
    if B:
        x["beat"] = round(100 * float(np.mean([c["cagr"] > b["cagr"] for c, b in zip(rows, B)])))
        x["worst_gap"] = round(min(c["cagr"] - b["cagr"] for c, b in zip(rows, B)), 1)
    return x


N15 = {}          # round 15's "now" row per dataset (r15_decision.json), for the cumulative risk budget


def g2(B, X, tol=(2.0, 3.0, 2.0)):
    """build spec 2.6: avg worst drop within 2 pts of B, worst timing's drop within 3, avg worst month within 2, and the
    cumulative budget vs NOW15 (D2: 3 / 4 / 2) still met"""
    N = N15.get(B.get("name")) or B
    vs = lambda R, t: (round(X["maxdd"] - R["maxdd"], 6) >= -t[0] and round(X["worst_dd"] - R["worst_dd"], 6) >= -t[1]
                       and round(X["worst_month"] - R["worst_month"], 6) >= -t[2])
    return bool(vs(B, tol) and vs(N, (3.0, 4.0, 2.0)))


def gate(B, X, X2=None, corr=None, g5=None, need=3.0):
    """section 9 on one dataset. B = live rules + bills, X = B + sleeve (both means of 20 timings), X2 = X at 2x costs"""
    g = dict(G1=bool(round(X["cagr"] - B["cagr"], 6) >= need and X["h1"] > B["h1"] and X["h2"] > B["h2"]
                     and X["beat"] >= 75),
             G2=g2(B, X), G3=bool(round(X["sharpe"] - B["sharpe"], 6) >= 0.10))
    if corr is not None:
        g["G4"] = bool(corr["daily"] <= 0.45 and corr["monthly"] <= 0.50)
    if g5 is not None:
        g["G5"] = bool(g5)
    if X2 is not None:
        g["G6"] = bool(round(X2["cagr"] - B["cagr"], 6) >= 1.5 and g2(B, X2))
    return g


def nth(k, end="-to-last"):
    """1 -> last (with end), 2 -> 2nd-to-last, 4 -> 4th"""
    if k == 1 and end:
        return "last"
    return f"{k}{'st' if k == 1 else 'nd' if k == 2 else 'rd' if k == 3 else 'th'}{end}"


def clean(o):
    """nan/inf -> None so every json file passes allow_nan=False"""
    if isinstance(o, dict):
        return {(k if isinstance(k, str) else str(k)): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return clean(o.tolist())
    if isinstance(o, (float, np.floating)):
        return float(o) if math.isfinite(o) else None
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def yn(v):
    return "-" if v is None else ("y" if v else "n")


def pool_map(fn, jobs, what):
    t0 = time.time()
    out = []
    with Pool(POOL) as pl:
        for k, r in enumerate(pl.imap_unordered(fn, jobs, chunksize=1)):
            out.append(r)
            if (k + 1) % max(1, len(jobs) // 6) == 0 or k + 1 == len(jobs):
                print(f"  {what}: {k + 1}/{len(jobs)} in {time.time() - t0:.0f}s", flush=True)
    return out, time.time() - t0


# ---------------------------------------------------------------- main

def main():
    T0 = time.time()
    names = list(T.DS)
    log(f"round 15 sleeve: second stock sleeve for the idle half ({datetime.now():%Y-%m-%d %H:%M}), {POOL} processes")
    log(f"panels: {T.DS}. live bot = scanner.PARAMS + judge top10, bil interest on. shares tested {SHARES}")
    log("survivorship: both panels use today's stock list, so long-stock results here are too rosy")
    save_arrays()
    for name in names:
        scanner.tbill_returns(T.panel(name)["C"].index)
    T._P.clear()                                       # workers load their own copy
    LD = long_data()
    log(f"long spy history {LD['dates'][0]} .. {LD['dates'][-1]} ({len(LD['dates'])} days); cash = bil total return "
        f"from mid 2007, 13-week t-bill yield before")

    # ---- stage 1: momentum (live rules) x 20 timings x 2 datasets, with and without bil interest + R2 rebuilds
    rng = np.random.default_rng(15)
    r2jobs = []
    for name in names:
        n = len(data(name)["dates"])
        ts = sorted(rng.choice(np.arange(START, n - 1), 50, replace=False).tolist())
        r2jobs += [(name, ts[k:k + 10], []) for k in range(0, 50, 10)]
        r2jobs.append((name, [], sorted(rng.choice(np.arange(START + 300, n - 1), 3, replace=False).tolist())))
    mjobs = [(name, d, ph, carry) for carry in (True, False) for name in names[::-1] for d, ph in T.OFFSETS]
    s1 = os.path.join(ARR, "stage1.pkl")
    tag = ("v2 cash/lev", T.DS, repr(sorted(NOW.items())), mjobs, r2jobs)
    old = pickle.load(open(s1, "rb")) if os.path.exists(s1) and not os.environ.get("FRESH") else None
    if old and old["tag"] == tag:                   # same panels + rules: reuse this machine's last stage 1
        res, sec = old["res"], old["sec"]
        log(f"\nstage 1 loaded from {s1} (run {old['at']}, FRESH=1 to redo)")
    else:
        res, sec = pool_map(_stage1, [("m", j) for j in mjobs] + [("r2", j) for j in r2jobs], "momentum + R2")
        with open(s1, "wb") as f:
            pickle.dump(dict(tag=tag, res=res, sec=sec, at=datetime.now().isoformat(timespec="seconds")), f)
    moms = [r for k, r in res if k == "m"]
    r2 = [r for k, r in res if k == "r2"]
    log(f"\nstage 1: {len(mjobs)} momentum backtests (production engine) + {len(r2jobs)} R2 jobs in {sec:.0f}s")
    MOM = {(m["name"], m["d"], m["ph"]): {k: m[k] for k in ("M", "expo", "cm", "cmo", "blocks", "lev")}
           for m in moms if m["carry"]}
    with open(os.path.join(ARR, "mom.pkl"), "wb") as f:
        pickle.dump(MOM, f)
    order = {o: i for i, o in enumerate(T.OFFSETS)}
    Brows = {(name, carry): [m["row"] for m in sorted((m for m in moms if m["name"] == name and m["carry"] == carry),
                                                      key=lambda m: order[(m["d"], m["ph"])])]
             for name in names for carry in (True, False)}
    Bexpo = {name: float(np.mean([m["expo_mean"] for m in moms if m["name"] == name and m["carry"]])) for name in names}
    B = {name: dict(mean_row(Brows[(name, True)]), name=name) for name in names}
    r15 = json.load(open(R15)) if os.path.exists(R15) else {}
    shipped = (r15.get("ship") or {}).get("labels")
    N15.update({n: dict(r15["now15"][n], name=n) for n in names if n in r15.get("now15", {})})
    same = {n: all(abs(B[n][k] - N15[n][k]) < 0.0051 for k in ("cagr", "maxdd", "sharpe", "worst_dd", "worst_month"))
            for n in N15}
    log(f"\nround 15 shipped: {shipped if shipped else 'nothing'} (r15_decision.json), so B = NOW15 = the live bot")
    log("B vs round 15's 'now' row (cagr, dd, shp, wDD, wMon to 2 dp): "
        + ", ".join(f"{n} {'same' if ok else 'DIFFERENT'}" for n, ok in same.items()))
    assert not shipped, "round 15 shipped something: B has to be rebuilt from it first"

    log("\n== base: the live bot (7 stocks, 0.5x, judge on), mean of 20 timings")
    for name in names:
        for carry in (True, False):
            x = mean_row(Brows[(name, carry)])
            log(f"{name:10} {'B = now + bil interest' if carry else 'now, cash earns 0 (old math)':30} cagr {x['cagr']:6.1f} "
                f"h1 {x['h1']:6.1f} h2 {x['h2']:6.1f} dd {x['maxdd']:6.1f} wDD {x['worst_dd']:6.1f} "
                f"shp {x['sharpe']:4.2f} wMon {x['worst_month']:6.1f}")
        r00 = Brows[(name, True)][order[(0, 0)]]
        log(f"{name:10} timing (0,0) check: cagr {r00['cagr']} dd {r00['maxdd']} shp {r00['sharpe']}, "
            f"avg stock share {Bexpo[name]:.2f}x")

    # ---- stage 2: every dip config alone + next to momentum (3 shares x 20 timings), placebo, R1
    q = {}
    for name in names:
        D = data(name)
        with np.errstate(invalid="ignore"):
            ok = (D["liq"][START:] <= 500) & (D["C"][START:] >= 10) & (D["C"][START:] > D["tma"][START:])
            setn = (ok & (D["rsi2"][START:] < 5)).sum(axis=1)
        q[name] = float(setn.mean() / ok.sum(axis=1).mean())
    jobs = [(name, c, FEE, SHARES, dict(alone=True)) for name in names[::-1] for c in FAMILY + EXTRAS]
    jobs += [(name, dict(BASE, placebo=s, q=q[name]), FEE, (), dict(alone=True)) for name in names for s in range(1, 6)]
    jobs += [(name, BASE, FEE, (0.0,), dict(r1=True, r3=True)) for name in names]
    res, sec = pool_map(dip_job, jobs, "dip sleeve")
    log(f"\nstage 2: {sum(len(j[3]) * 20 + bool(j[4].get('alone')) for j in jobs)} sleeve runs in {sec:.0f}s")
    R, R1 = {}, []
    for r in res:
        if 0.0 in r["combo"]:
            R1.append(r)
        else:
            R[(r["name"], r["key"], r["fee"])] = r
    r1 = len(R1) == 2 and all(x["r1"] for r in R1 for x in r["combo"][0.0])

    # ---- screen (sleeve alone), placebo, G5, finalists
    spy = {name: data(name)["spy_c"][START:] for name in names}
    plc = {name: [R[(name, ckey(dict(BASE, placebo=s, q=q[name])), FEE)]["alone"] for s in range(1, 6)] for name in names}
    plc_cagr = {name: float(np.mean([x["cagr"] for x in plc[name]])) for name in names}
    log(f"\n== screen: dip sleeve alone (0.5 of the account in dips, the rest in bil), one run per dataset")
    log(f"placebo = random entries with the same filters/exits/sizing, p = mean setups / mean eligible = "
        + ", ".join(f"{n} {q[n]:.4f}" for n in names))
    scr, bil0 = {}, {}
    for name in names:
        bil = row(bills(data(name))["M"], data(name)["dates"][START:])
        bil0[name] = bil["cagr"]
        log(f"\n-- {name}: bil alone cagr {bil['cagr']:.1f}, placebo mean {plc_cagr[name]:.1f} "
            f"(seeds {', '.join(f'{x['cagr']:.1f}' for x in plc[name])})")
        log(f"{'config':34} cagr   h1    h2    dd   shp trd/yr  win%  avgW  avgL  avgR  days inMkt  expo  -plc  G5")
        for c in FAMILY + EXTRAS:
            a = R[(name, ckey(c), FEE)]["alone"]
            g5 = a["cagr"] >= plc_cagr[name] + 4.0
            scr[(name, ckey(c))] = dict(a, g5=g5)
            log(f"{label(c):34}{a['cagr']:5.1f}{a['h1']:6.1f}{a['h2']:6.1f}{a['maxdd']:6.1f}{a['sharpe']:5.2f}"
                f"{a['dip_trades_yr']:6.0f}{a['dip_win']:6.1f}{a['dip_avg_win']:6.2f}{a['dip_avg_loss']:6.2f}"
                f"{a['dip_avg_ret']:6.2f}{a['dip_avg_days']:5.1f}{a['dip_in_market']:6.0f}{a['dip_expo']:6.2f}"
                f"{a['cagr'] - plc_cagr[name]:6.1f}  {yn(g5)}")
        for x, s in zip(plc[name], range(1, 6)):
            log(f"{'placebo seed ' + str(s):34}{x['cagr']:5.1f}{x['h1']:6.1f}{x['h2']:6.1f}{x['maxdd']:6.1f}{x['sharpe']:5.2f}"
                f"{x['dip_trades_yr']:6.0f}{x['dip_win']:6.1f}{x['dip_avg_win']:6.2f}{x['dip_avg_loss']:6.2f}"
                f"{x['dip_avg_ret']:6.2f}{x['dip_avg_days']:5.1f}{x['dip_in_market']:6.0f}{x['dip_expo']:6.2f}")
        f0 = R[(name, ckey(BASE), FEE)]["alone"]["funnel"]
        log(f"default funnel {name}: {f0}")
    # finalists (build spec 2.6, set before the run): the default, plus at most 2 one-step variants that beat the
    # default's screen sharpe on both datasets and the placebo by 4+ pts/yr on both. more than 2: the best by the
    # smaller of the two sharpe gains. split/fill tests are size and fill checks, not finalists
    ok = [c for c in FAMILY if all(scr[(n, ckey(c))]["g5"] for n in names)]
    s0 = {n: scr[(n, ckey(BASE))]["sharpe"] for n in names}
    up = [c for c in FAMILY[1:] if c in ok and all(scr[(n, ckey(c))]["sharpe"] > s0[n] for n in names)]
    up.sort(key=lambda c: -min(scr[(n, ckey(c))]["sharpe"] - s0[n] for n in names))
    fin = [BASE] + up[:2]
    log(f"\nconfigs beating the placebo by 4+ pts on both datasets: {len(ok)} of {len(FAMILY)}"
        + (f" ({'; '.join(label(c) for c in ok)})" if ok else ""))
    log(f"one-step variants that also beat the default's screen sharpe on both ({', '.join(f'{n} {s0[n]:.2f}' for n in names)}): "
        + ("; ".join(label(c) for c in up) or "none"))
    log("finalists: " + "; ".join(label(c) for c in fin) + " (the default is always one)")

    # correlation of each sleeve (alone) with the momentum book, per timing then the mean
    def corr_of(name, key, fee=FEE):
        AD = 10000.0 * np.cumprod(np.r_[1.0, 1 + R[(name, key, fee)]["alone"]["rets"]])
        cs = [corr_stats(MOM[(name, d, ph)]["M"], AD, spy[name]) for d, ph in T.OFFSETS]
        return {k: round(float(np.mean([x[k] for x in cs])), 3) for k in cs[0]}

    # ---- stage 3: finalists at 2x costs + the month-turn fallback (alone + next to momentum)
    tl = []
    for reg in (False, True):
        for tin in (-4, -3, -2, -1):
            for tout in (2, 3, 4, 5):
                c = dict(tin=tin, tout=tout, regime=reg)
                tl.append((c, sim_tom(LD, c, 1.0, None, FEE, curve=True)))
    tbil = row(bills(LD)["M"], LD["dates"][START:])
    halves = lambda A: [row(A[m], [d for d, k in zip(LD["dates"][START:], m) if k])["cagr"]
                        for m in (np.array([d < "2010" for d in LD["dates"][START:]]),
                                  np.array([d >= "2010" for d in LD["dates"][START:]]))]
    bh = halves(bills(LD)["M"])
    tom_best = sorted(tl, key=lambda x: -x[1]["sharpe"])
    tom_fin = [TOM0] + [c for c, _ in tom_best if c != TOM0][:2]
    jobs = [(name, c, 2 * FEE, SHARES, dict(alone=True)) for name in names[::-1] for c in ([BASE] + [f for f in fin if f != BASE])]
    jobs += [(name, c, f, SHARES, dict(alone=True)) for name in names[::-1] for c in tom_fin for f in (FEE, 2 * FEE)]
    res, sec = pool_map(dip_job, jobs, "2x costs + month-turn")
    for r in res:
        R[(r["name"], r["key"], r["fee"])] = r
    log(f"\nstage 3: finalists at 2x costs + month-turn sleeve, {len(jobs)} jobs in {sec:.0f}s")

    # ---- combo tables + gates
    S = {}
    def combo(name, c, s, fee=FEE):
        k = (name, ckey(c), s, fee)
        if k not in S:
            S[k] = mean_row(R[(name, ckey(c), fee)]["combo"][s], Brows[(name, True)])
        return S[k]
    CORR = {}
    for c in FAMILY + EXTRAS + tom_fin:
        for name in names:
            CORR[(name, ckey(c))] = corr_of(name, ckey(c))
    GT = {}
    for c in FAMILY + EXTRAS:
        for s in SHARES:
            for name in names:
                X2 = combo(name, c, s, 2 * FEE) if (name, ckey(c), 2 * FEE) in R else None
                GT[(name, ckey(c), s)] = gate(B[name], combo(name, c, s), X2, CORR[(name, ckey(c))],
                                              scr[(name, ckey(c))]["g5"])
    for name in names:
        log(f"\n== combo {name}: live momentum + dip sleeve, mean of 20 timings. B = cagr {B[name]['cagr']:.1f} "
            f"h1 {B[name]['h1']:.1f} h2 {B[name]['h2']:.1f} dd {B[name]['maxdd']:.1f} wDD {B[name]['worst_dd']:.1f} "
            f"wMon {B[name]['worst_month']:.1f} shp {B[name]['sharpe']:.2f}")
        log(f"{'config':34} share  cagr   +B    h1    h2    dd   wDD  wMon  shp   +B beat wGap  expo corrD corrM "
            f"neg  G1 G2 G3 G4 G5   (wGap = worst timing's cagr minus B's same timing)")
        for c in FAMILY + EXTRAS:
            cc = CORR[(name, ckey(c))]
            for s in SHARES:
                x, g = combo(name, c, s), GT[(name, ckey(c), s)]
                log(f"{label(c):34} {s:4.2f}{x['cagr']:6.1f}{x['cagr'] - B[name]['cagr']:+5.1f}{x['h1']:6.1f}{x['h2']:6.1f}"
                    f"{x['maxdd']:6.1f}{x['worst_dd']:6.1f}{x['worst_month']:6.1f}{x['sharpe']:5.2f}"
                    f"{x['sharpe'] - B[name]['sharpe']:+5.2f}{x['beat']:5.0f}{x['worst_gap']:5.1f}{x['tot_expo']:6.2f}"
                    f"{cc['daily']:6.2f}{cc['monthly']:6.2f}{x['neg_runs']:4d}   {yn(g['G1'])}  {yn(g['G2'])}  "
                    f"{yn(g['G3'])}  {yn(g['G4'])}  {yn(g['G5'])}")
    log("\n== 2x costs (0.1% a side on dip trades), default config. G6 wants +1.5 over B with G2 intact")
    for name in names:
        a2 = R[(name, ckey(BASE), 2 * FEE)]["alone"]
        log(f"{name:10} alone: cagr {a2['cagr']:.1f} (1x {scr[(name, ckey(BASE))]['cagr']:.1f}), avg trade {a2['dip_avg_ret']:+.2f}%"
            + "".join(f" | @{s}: cagr {combo(name, BASE, s, 2 * FEE)['cagr']:.1f} ({combo(name, BASE, s, 2 * FEE)['cagr'] - B[name]['cagr']:+.1f} vs B)"
                      f" dd {combo(name, BASE, s, 2 * FEE)['maxdd']:.1f} G2 {yn(g2(B[name], combo(name, BASE, s, 2 * FEE)))}"
                      for s in SHARES))
    log("\n== correlation of each sleeve (alone) with the live momentum book, mean of 20 timings")
    log(f"{'config':34}{'':10}corrD corrM  spy  dip on mom's worst 5% days (mom)  also down in mom's 10 worst drops")
    for c in FAMILY + EXTRAS + tom_fin:
        for name in names:
            cc = CORR[(name, ckey(c))]
            log(f"{label(c):34}{name:10}{cc['daily']:5.2f}{cc['monthly']:6.2f}{cc['spy']:5.2f}"
                f"{cc['on_mom_worst']:+10.3f}% ({cc['mom_on_worst']:+.3f}%){cc['dd_overlap']:22.0f}%")

    # ---- integrity checks
    r2_bad = sum(x[2] for x in r2)
    r2_diff = max(x[3] for x in r2)
    r2_cut = max((d for x in r2 for _, d in x[4]), default=0.0)
    r2_ok = r2_bad == 0 and r2_diff == 0.0 and r2_cut == 0.0
    r3_max = max(max(x.get("r3", 0.0) for rows in r["combo"].values() for x in rows) if r["combo"] else 0.0
                 for r in R.values())
    r3_max = max(r3_max, max(r["alone"]["r3"] for r in R.values() if "alone" in r),
                 max(x["r3"] for r in R1 for x in r["combo"][0.0]))
    log("\n== integrity checks")
    log(f"R1 share 0 = momentum's curve bit for bit: {'pass' if r1 else 'FAIL'} (40 runs)")
    log(f"R2 no look-ahead: {sum(x[1] for x in r2)} random days rebuilt from cut panels, {r2_bad} setup lists differ, "
        f"max number diff {r2_diff}; {sum(len(x[4]) for x in r2)} cut runs, max curve diff ${r2_cut:.6f}: "
        f"{'pass' if r2_ok else 'FAIL'}")
    log(f"R3 ledger replay: max |replay - engine| over every run ${r3_max:.6f}: {'pass' if r3_max < 1 else 'FAIL'}")
    assert r1, "R1 failed: share 0 doesn't reproduce the momentum curve"

    def r4(name, c, s):
        """R4: no day with cash under 0 in any of the 20 timings, at normal and (if run) 2x costs"""
        return all(combo(name, c, s, f)["neg_days"] == 0 for f in (FEE, 2 * FEE)
                   if (name, ckey(c), f) in R and s in R[(name, ckey(c), f)]["combo"])

    def g8(c, s):
        return bool(r1 and r2_ok and r3_max < 1 and all(r4(n, c, s) for n in names))

    neg = [(label(c), s, n) for c in FAMILY + EXTRAS for s in SHARES for n in names if combo(n, c, s)["neg_days"]]
    log(f"R4 cash never under 0: {len(neg)} config/share/dataset combos had a day under 0"
        + (": " + "; ".join(f"{a} @{s} {n}" for a, s, n in neg[:12]) + (" ..." if len(neg) > 12 else "") if neg else ""))
    if neg:
        lows = [combo(n, c, s)["low_cash_min"] for c in FAMILY + EXTRAS for s in SHARES for n in names if combo(n, c, s)["neg_days"]]
        log(f"   at shares {sorted(set(s for _, s, _ in neg))}: cash went as low as {min(lows):.2f}% of the account "
            f"(median of those combos {np.median(lows):.2f}%). counts as an R4 fail")
    for s in SHARES:
        xs = [combo(n, c, s) for c in FAMILY for n in names]
        log(f"   share {s}: momentum's resize held back by cash on {np.mean([x['capped_days'] for x in xs]):.1f} days a run "
            f"on average (max {max(x['capped_days'] for x in xs):.1f}); dips gave way to momentum at an open in "
            f"{sum(x['gave_runs'] for x in xs)} of {20 * len(xs)} runs; lowest cash {min(x['low_cash_min'] for x in xs):.3f}% "
            f"of the account (one-step family, both datasets)")

    # ---- G7 neighbors for finalists that pass everything else, then the decision
    need = [(c, s) for c in fin for s in SHARES
            if all(all(GT[(n, ckey(c), s)].get(g) for g in ("G1", "G2", "G3", "G4", "G5", "G6")) for n in names)
            and g8(c, s)]
    todo = {}
    for c, s in need:
        for nb in neighbors(c):
            if (names[0], ckey(nb), FEE) not in R or s not in R[(names[0], ckey(nb), FEE)]["combo"]:
                todo.setdefault(ckey(nb), [nb, set()])[1].add(s)
    if todo:
        jobs = [(name, nb, FEE, tuple(sorted(ss)), {}) for name in names[::-1] for nb, ss in todo.values()]
        res, sec = pool_map(dip_job, jobs, "G7 neighbors")
        for r in res:
            k = (r["name"], r["key"], r["fee"])
            if k in R:
                R[k]["combo"].update(r["combo"])
            else:
                R[k] = r
        log(f"\nG7 neighbors: {len(jobs)} extra jobs in {sec:.0f}s")

    def g7(c, s):
        ok = [all(gate(B[n], combo(n, nb, s))["G1"] and gate(B[n], combo(n, nb, s))["G2"] for n in names)
              for nb in neighbors(c)]
        return float(np.mean(ok) * 100), len(ok)

    log("\n== ship gate (section 9) for the finalists, all gates on both datasets")
    log(f"{'finalist':34} share  dataset    G1 G2 G3 G4 G5 G6 G7  G8 | 2x cagr  2x +B")
    FG = {}
    for c in fin:
        for s in SHARES:
            p7 = g7(c, s) if (c, s) in need else None
            all_ok = True
            for name in names:
                g = dict(GT[(name, ckey(c), s)])
                g["G7"] = None if p7 is None else bool(p7[0] >= 70)
                g["G8"] = g8(c, s)
                all_ok &= all(g.get(k) for k in ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"))
                x2 = combo(name, c, s, 2 * FEE)
                log(f"{label(c):34} {s:4.2f}  {name:10} " + " ".join(f"{yn(g.get(k)):2}" for k in
                    ("G1", "G2", "G3", "G4", "G5", "G6", "G7")) + f"  {yn(g['G8'])} | {x2['cagr']:7.1f} "
                    f"{x2['cagr'] - B[name]['cagr']:+6.1f}" + (f"   G7 {p7[0]:.0f}% of {p7[1]} neighbors" if p7 else ""))
                FG[(name, ckey(c), s)] = g
            FG[(ckey(c), s)] = all_ok
    # the largest share that passes every gate. two finalists at the same share: maximin, the bigger of the two
    # datasets' smaller cagr gain over B (never the best mean)
    mm = lambda c, s: min(combo(n, c, s)["cagr"] - B[n]["cagr"] for n in names)
    pick = pick0 = None
    for s in sorted(SHARES, reverse=True):
        ok = [c for c in fin if FG[(ckey(c), s)]]
        if ok and pick is None:
            pick = (max(ok, key=lambda c: mm(c, s)), s)
        ok0 = [c for c in ok if all(combo(n, c, s)["maxdd"] >= B[n]["maxdd"] for n in names)]
        if ok0 and pick0 is None:
            pick0 = (max(ok0, key=lambda c: mm(c, s)), s)
    log("\npick (within 2 pts of B's drop): " + (f"{label(pick[0])} at {pick[1]}" if pick else "none passes"))
    log("pick (zero tolerance, avg drop no deeper than B): " + (f"{label(pick0[0])} at {pick0[1]}" if pick0 else "none passes"))

    # ---- month-turn fallback
    log("\n== month-turn spy sleeve (fallback), spy alone 100% in the window, bil/t-bills otherwise, "
        f"{LD['dates'][START]} .. {LD['dates'][-1]}")
    log(f"cash alone: cagr {tbil['cagr']:.1f} (to 2009 {bh[0]:.1f}, 2010 on {bh[1]:.1f}). "
        f"spy buy and hold (price only): cagr {row(LD['spy_c'][START:], LD['dates'][START:])['cagr']:.1f}")
    log(f"{'window':34} cagr    dd  shp  inMkt  to2009 2010on beatsBil")
    TW = {}
    for c, a in tl:
        hv = halves(a["A"])
        TW[ckey(c)] = dict(a, halves=hv, beats=a["cagr"] > tbil["cagr"])
        log(f"{label(c):34}{a['cagr']:5.1f}{a['maxdd']:6.1f}{a['sharpe']:5.2f}{a['dip_in_market']:6.0f}"
            f"{hv[0]:7.1f}{hv[1]:7.1f}  {yn(TW[ckey(c)]['beats'])}")
    robust = {reg: sum(TW[ckey(c)]["beats"] for c, _ in tl if c["regime"] == reg) for reg in (False, True)}
    log(f"windows beating cash: regime off {robust[False]}/16, spy>200d only {robust[True]}/16 (need 12)")
    log("month-turn finalists: default + best 2 by sharpe: " + "; ".join(label(c) for c in tom_fin))
    log(f"{'config':34} share  dataset     cagr   +B    dd   wDD  wMon  shp   +B beat corrD corrM | G1 G2 G3 G4 G5 G6 G8 | 2x +B")
    TG = {}
    for c in tom_fin:
        g5 = all(h > b for h, b in zip(TW[ckey(c)]["halves"], bh)) and robust[c["regime"]] >= 12
        for s in SHARES:
            all_ok = True
            for name in names:
                x, x2 = combo(name, c, s), combo(name, c, s, 2 * FEE)
                g = gate(B[name], x, x2, CORR[(name, ckey(c))], g5, need=1.5)
                g["G8"] = bool(r1 and r2_ok and r3_max < 1 and x["neg_days"] == 0 and x2["neg_days"] == 0)
                all_ok &= all(g.values())
                TG[(name, ckey(c), s)] = g
                cc = CORR[(name, ckey(c))]
                log(f"{label(c):34} {s:4.2f}  {name:10}{x['cagr']:6.1f}{x['cagr'] - B[name]['cagr']:+5.1f}{x['maxdd']:6.1f}"
                    f"{x['worst_dd']:6.1f}{x['worst_month']:6.1f}{x['sharpe']:5.2f}{x['sharpe'] - B[name]['sharpe']:+5.2f}"
                    f"{x['beat']:5.0f}{cc['daily']:6.2f}{cc['monthly']:6.2f} | " + " ".join(f"{yn(g[k]):2}" for k in
                    ("G1", "G2", "G3", "G4", "G5", "G6", "G8")) + f" | {x2['cagr'] - B[name]['cagr']:+5.1f}")
            TG[(ckey(c), s)] = all_ok
    tpick = None
    for s in sorted(SHARES, reverse=True):
        ok = [c for c in tom_fin if TG[(ckey(c), s)]]
        if ok:
            tpick = (max(ok, key=lambda c: mm(c, s)), s)
            break

    # spy-only rsi(2) control (survivorship-free, not gated)
    ctl = dict(BASE, rsi=10, liq=1, shock=None, regime="off", slots=1, max_days=10 ** 6)
    a = sim(LD, ctl, 1.0, None, FEE, setups(None, LD, ctl), curve=True)
    ch = halves(a["A"])
    log(f"\ncontrol, spy only: rsi2 < 10 above its 200-day, limit at the close, out on a close above the 5-day avg: "
        f"cagr {a['cagr']:.1f} (to 2009 {ch[0]:.1f}, 2010 on {ch[1]:.1f}; cash {bh[0]:.1f} / {bh[1]:.1f}), "
        f"dd {a['maxdd']:.1f}, {a['dip_trades_yr']:.1f} trades/yr, win {a['dip_win']:.0f}% avg win {a['dip_avg_win']:.2f}% "
        f"avg loss {a['dip_avg_loss']:.2f}%, in the market {a['dip_in_market']:.0f}% of days")
    control = dict(cagr=a["cagr"], to2009=ch[0], from2010=ch[1], cash=bh, maxdd=a["maxdd"], trades_yr=a["dip_trades_yr"],
                   win=a["dip_win"], avg_win=a["dip_avg_win"], avg_loss=a["dip_avg_loss"], in_market=a["dip_in_market"])

    # ---- decision
    GO = ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8")

    def first_fail(gs):
        """first gate (in G order) that's a 'no' on either dataset. None = not reached"""
        for k in GO:
            bad = [n for n in names if gs[n].get(k) is False]
            if bad:
                return f"{k} ({', '.join(bad)})"
        return None

    def all_fails(gs):
        out = []
        for k in GO:
            bad = [n for n in names if gs[n].get(k) is False]
            if bad:
                out.append(f"{k} ({', '.join(bad)})")
        return ", ".join(out) or None

    ffd = {(ckey(c), s): first_fail({n: FG[(n, ckey(c), s)] for n in names}) for c in fin for s in SHARES}
    fft = {(ckey(c), s): first_fail({n: TG[(n, ckey(c), s)] for n in names}) for c in tom_fin for s in SHARES}
    if pick:
        dec = dict(verdict="ship", sleeve="dip", config=pick[0], share=pick[1], label=label(pick[0]))
    elif tpick:
        dec = dict(verdict="ship", sleeve="month-turn", config=tpick[0], share=tpick[1], label=label(tpick[0]))
    else:
        dec = dict(verdict="reject", sleeve=None, config=None, share=None, label="idle half stays in bil")
    log("\n== first failed gate per finalist (G order, either dataset)")
    for c in fin:
        log(f"dip {label(c):30} " + ", ".join(f"@{s}: {ffd[(ckey(c), s)] or 'passes'}" for s in SHARES))
    for c in tom_fin:
        log(f"{label(c):34} " + ", ".join(f"@{s}: {fft[(ckey(c), s)] or 'passes'}" for s in SHARES))
    if dec["sleeve"] == "dip":
        final = f"SHIP dip_share={dec['share']} ({dec['label']})"
    elif dec["sleeve"]:
        final = f"SHIP month-turn tom_share={dec['share']} ({dec['label']})"
    else:
        final = ("REJECT: " + "; ".join(f"{label(c)} @{s} {ffd[(ckey(c), s)]}" for c in fin[:1] for s in SHARES)
                 + f"; {label(tom_fin[0])} @{SHARES[0]} {fft[(ckey(tom_fin[0]), SHARES[0])]}"
                 + ". the idle half stays in bil")
    log(f"\n== decision: {final}")

    # ---- curves for the dashboard: the shipped config, or the best finalist (maximin), vs momentum alone
    if dec["sleeve"]:
        cc, cs, kind = dec["config"], dec["share"], "shipped"
    else:
        cc, cs = max([(c, s) for c in fin for s in SHARES], key=lambda x: mm(x[0], x[1]))
        kind = "best finalist by maximin cagr gain, rejected (not live)"
    res, _ = pool_map(dip_job, [(name, cc, FEE, (cs,), dict(curve=True, r3=False)) for name in names], "curves")
    curves = {}
    for r in res:
        name = r["name"]
        dates = data(name)["dates"][START:]
        mo = np.mean([MOM[(name, d, ph)]["M"] / MOM[(name, d, ph)]["M"][0] * 10000 for d, ph in T.OFFSETS], axis=0)
        cv = r["curve"][cs]
        curves[name] = dict(label=label(cc), share=cs, kind=kind, cols=["date", "momentum alone", "momentum + sleeve"],
                            points=[[dates[i], round(float(mo[i]), 2), round(float(cv[i]), 2)]
                                    for i in list(range(0, len(dates), 5)) + [len(dates) - 1]])
    log(f"curve sample ({kind}): {label(cc)} at {cs} vs momentum alone, mean of 20 timings, weekly")

    # ---- save
    def pub(c):
        return {k: v for k, v in c.items() if k != "q"}

    def params_of(c, s):
        """the config in scanner param names (spec 5.2), for whoever wires it up"""
        if "tin" in c:
            return dict(tom_share=s, tom_in=c["tin"], tom_out=c["tout"], tom_regime=c["regime"])
        return dict(dip_share=s, dip_slots=c["slots"], dip_rsi=c["rsi"], dip_trend_ma=200, dip_liquid=c["liq"],
                    dip_min_price=10.0, dip_shock=c["shock"], dip_limit=None if c["entry"] == "open" else c["entry"],
                    dip_exit_ma=int(c["exit"][2:]) if c["exit"].startswith("ma") else None,
                    dip_exit_rsi=70 if c["exit"] == "rsi70" else None, dip_max_days=c["max_days"], dip_stop=c["stop"],
                    dip_max_new=c["max_new"], dip_regime=c["regime"] != "off", dip_regime_exit=c["regime"] == "exit",
                    dip_sizing=c["sizing"], dip_fill=c["fill"], dip_shadow=True)

    nbt = (sum(len(rows) for r in R.values() for s, rows in r["combo"].items())
           + sum(1 for r in R.values() if "alone" in r) + sum(len(r["combo"][0.0]) for r in R1))
    rawkeys = ("cagr", "maxdd", "sharpe", "h1", "h2", "worst_month", "up_months", "tot_expo", "max_expo", "dip_expo",
               "dip_trades", "dip_win", "dip_avg_win", "dip_avg_loss", "dip_avg_ret", "neg_days", "low_cash", "capped",
               "gave", "r3")
    summary = dict(
        built_at=datetime.now().isoformat(timespec="seconds"), panels=T.DS, shares=SHARES, fee=FEE, sims=nbt,
        method=__doc__.split("how the two sleeves")[1].strip(),
        base={name: dict(B[name], nocarry=mean_row(Brows[(name, False)]), stock_share=Bexpo[name]) for name in names},
        base_vs_r15=dict(shipped=shipped or [], same=same, now15=N15),
        placebo=dict(q=q, cagr=plc_cagr),
        screen={label(c): {n: {k: v for k, v in scr[(n, ckey(c))].items() if k not in ("rets",)} for n in names}
                for c in FAMILY + EXTRAS},
        finalists=[label(c) for c in fin],
        combo={label(c): {str(s): {n: dict(combo(n, c, s), gates=GT.get((n, ckey(c), s)), corr=CORR[(n, ckey(c))])
                                   for n in names} for s in SHARES} for c in FAMILY + EXTRAS},
        finalist_gates={f"{label(c)} @{s}": dict({n: FG[(n, ckey(c), s)] for n in names}, all=FG[(ckey(c), s)],
                                                 first_fail=ffd[(ckey(c), s)],
                                                 at_2x={n: combo(n, c, s, 2 * FEE) for n in names})
                        for c in fin for s in SHARES},
        picks=dict(within_2pts=(label(pick[0]), pick[1]) if pick else None,
                   zero_tolerance=(label(pick0[0]), pick0[1]) if pick0 else None),
        month_turn=dict(windows={label(c): dict(cagr=a["cagr"], maxdd=a["maxdd"], sharpe=a["sharpe"],
                                                halves=TW[ckey(c)]["halves"], beats_cash=TW[ckey(c)]["beats"])
                                 for c, a in tl},
                        cash=dict(cagr=tbil["cagr"], halves=bh), robust=robust,
                        finalists={label(c): {str(s): {n: dict(combo(n, c, s), gates=TG[(n, ckey(c), s)],
                                                              at_2x=combo(n, c, s, 2 * FEE), corr=CORR[(n, ckey(c))])
                                                      for n in names} for s in SHARES} for c in tom_fin},
                        pick=(label(tpick[0]), tpick[1]) if tpick else None),
        default_2x={n: dict(alone={k: v for k, v in R[(n, ckey(BASE), 2 * FEE)]["alone"].items() if k != "rets"},
                            combo={str(s): combo(n, BASE, s, 2 * FEE) for s in SHARES}) for n in names},
        control_spy_rsi2=control,
        checks=dict(R1=r1, R2=dict(ok=r2_ok, days=sum(x[1] for x in r2), bad=r2_bad, max_diff=r2_diff, cut_runs_max_diff=r2_cut),
                    R3_max_diff=r3_max, R4_neg=[list(x) for x in neg]),
        decision=dict(dec, config=pub(dec["config"]) if dec["config"] else None, final=final),
        curves=curves, runtime_s=round(time.time() - T0))
    raw = dict(base={f"{n} {'carry' if cr else 'nocarry'}": Brows[(n, cr)] for n in names for cr in (True, False)})
    for (name, key, fee), r in R.items():
        if r.get("cfg", {}).get("placebo"):
            continue
        for s, rows in r["combo"].items():
            if s == 0.0:
                continue
            raw[f"{label(r['cfg'])} @{s} {name}" + (" 2x" if fee != FEE else "")] = \
                [dict({k: x.get(k) for k in rawkeys}, timing=list(o)) for x, o in zip(rows, T.OFFSETS)]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    jd = lambda o: o.tolist() if hasattr(o, "tolist") else str(o)
    with open(OUT, "w") as f:
        json.dump(clean(dict(summary=summary, raw=raw)), f, default=jd, allow_nan=False)

    # sleeve_decision.json: gates per config, the ship params (or none), draft RULES entries
    r1d = lambda v: round(float(v), 1)
    r2d = lambda v: round(float(v), 2)
    gates_all = {}
    for c in FAMILY + EXTRAS:
        for s in SHARES:
            k = f"{label(c)} @{s}"
            if (ckey(c), s) in FG:
                gates_all[k] = dict({n: FG[(n, ckey(c), s)] for n in names}, all=FG[(ckey(c), s)],
                                    first_fail=ffd[(ckey(c), s)], finalist=True)
            else:
                gates_all[k] = dict({n: GT[(n, ckey(c), s)] for n in names}, finalist=False)
    for c in tom_fin:
        for s in SHARES:
            gates_all[f"{label(c)} @{s}"] = dict({n: TG[(n, ckey(c), s)] for n in names}, all=TG[(ckey(c), s)],
                                                 first_fail=fft[(ckey(c), s)], finalist=True, need_g1=1.5)

    def ev(c, s):
        """real numbers, both datasets, in the RULES evidence style"""
        x = {n: combo(n, c, s) for n in names}
        a, b = names
        t = (f"At {s:.0%} of the account: all stocks {r1d(B[a]['cagr'])}% to {r1d(x[a]['cagr'])}%/yr, 600 biggest "
             f"{r1d(B[b]['cagr'])}% to {r1d(x[b]['cagr'])}%/yr (ahead in {x[a]['beat']:.0f}% / {x[b]['beat']:.0f}% of timings); "
             f"average worst drop {r1d(B[a]['maxdd'])}% to {r1d(x[a]['maxdd'])}% / {r1d(B[b]['maxdd'])}% to "
             f"{r1d(x[b]['maxdd'])}%; return per unit of risk {r2d(B[a]['sharpe'])} to {r2d(x[a]['sharpe'])} / "
             f"{B[b]['sharpe']:.2f} to {x[b]['sharpe']:.2f}.")
        t = t.replace(f"{r2d(B[a]['sharpe'])} to {r2d(x[a]['sharpe'])}", f"{B[a]['sharpe']:.2f} to {x[a]['sharpe']:.2f}")
        more = [z for z in SHARES if z != s]
        t += (" Other sizes: " + ", ".join(f"{z:.0%} {r1d(combo(a, c, z)['cagr'])}% / {r1d(combo(b, c, z)['cagr'])}%/yr "
                                           f"with drops {r1d(combo(a, c, z)['maxdd'])}% / {r1d(combo(b, c, z)['maxdd'])}%"
                                           for z in more) + ".")
        cc_ = [CORR[(n, ckey(c))] for n in names]
        t += f" Daily correlation with the momentum stocks {cc_[0]['daily']:.2f} / {cc_[1]['daily']:.2f}."
        if "tin" not in c:
            al = [scr[(n, ckey(c))] for n in names]
            t += (f" Dips alone (half the account in dips, rest in T-bills): {r1d(al[0]['cagr'])}% / {r1d(al[1]['cagr'])}%/yr vs "
                  f"{r1d(plc_cagr[a])}% / {r1d(plc_cagr[b])}% for random buys with the same filters and exits, and "
                  f"{r1d(bil0[a])}% / {r1d(bil0[b])}% for T-bills alone. Win rate "
                  f"{al[0]['dip_win']:.0f}% / {al[1]['dip_win']:.0f}% with avg win +{al[0]['dip_avg_win']:.1f}% / "
                  f"+{al[1]['dip_avg_win']:.1f}% and avg loss {al[0]['dip_avg_loss']:.1f}% / {al[1]['dip_avg_loss']:.1f}%.")
            if (a, ckey(c), 2 * FEE) in R:
                t += (f" At 2x trading costs: {r1d(combo(a, c, s, 2 * FEE)['cagr'])}% / "
                      f"{r1d(combo(b, c, s, 2 * FEE)['cagr'])}%/yr.")
        return t

    dc = dec["config"] if dec["sleeve"] == "dip" else BASE
    ds = dec["share"] if dec["sleeve"] == "dip" else max(SHARES, key=lambda s: mm(BASE, s))
    src = (f"Training round 15 sleeve, Dec 6 2026 ({nbt:,} sleeve runs next to {len(mjobs)} live-engine momentum "
           f"backtests, 20 timings x 2 datasets; ship rules set before the run in the build spec, section 2.6)")
    rules = [dict(id="r15-dip-sleeve", status="live" if dec["sleeve"] == "dip" else "dropped",
                  kept=dec["sleeve"] == "dip",
                  rule=(f"Dip sleeve for the idle half: up to {ds:.0%} of the account buys sharp 2-day dips (RSI(2) under "
                        f"{dc['rsi']}) in the {dc['liq']} most-traded stocks above their 200-day average, at or under the dip's "
                        f"close, and sells the morning after a close above the 5-day average or after {dc['max_days']} days."),
                  source=src,
                  evidence=ev(dc, ds) + (" Passed every gate." if dec["sleeve"] == "dip" else
                                         f" Failed gates: {all_fails({n: FG[(n, ckey(dc), ds)] for n in names})}. "
                                         f"No one-step variant beat random buys by 4+ points a year on both datasets. "
                                         f"The idle half stays in T-bills."))]
    tc = dec["config"] if dec["sleeve"] == "month-turn" else tom_fin[0]
    ts = dec["share"] if dec["sleeve"] == "month-turn" else max(SHARES, key=lambda s: mm(tc, s))
    rules.append(dict(id="r15-month-turn", status="live" if dec["sleeve"] == "month-turn" else "dropped",
                      kept=dec["sleeve"] == "month-turn",
                      rule=(f"Month-turn sleeve (the backup idea): {ts:.0%} of the account holds the S&P 500 (SPY) from the "
                            f"open of the {nth(-tc['tin'])} trading day of the month to the open of the {nth(tc['tout'], '')} "
                            f"trading day of the next month" + (" (only while SPY is above its 200-day)" if tc["regime"] else "")
                            + ", T-bills otherwise."),
                      source=src,
                      evidence=ev(tc, ts) + (f" On SPY since {LD['dates'][START][:4]}: {TW[ckey(tc)]['cagr']:.1f}%/yr in the window vs "
                                             f"{tbil['cagr']:.1f}% for T-bills alone; {robust[tc['regime']]} of 16 nearby "
                                             f"windows beat T-bills.")
                               + (" Passed every gate." if dec["sleeve"] == "month-turn" else
                                  f" Failed gates: {all_fails({n: TG[(n, ckey(tc), ts)] for n in names})}.")))
    decision = dict(
        built_at=summary["built_at"], round="15 sleeve",
        rules_set="build spec 2.6 (sleeve spec section 9, G2 replaced, finalist rule), coded in research/sleeve.py "
                  "before this run's results were read",
        base=dict(label="NOW15: live params + AI judge top10 + T-bill interest (round 15 shipped nothing)",
                  same_as_r15=same, **{n: {k: B[n][k] for k in ("cagr", "h1", "h2", "maxdd", "worst_dd", "worst_month",
                                                                 "sharpe")} for n in names}),
        finalists=[label(c) for c in fin], placebo_cagr=plc_cagr,
        gates=gates_all,
        checks=summary["checks"],
        picks=summary["picks"], month_turn_pick=summary["month_turn"]["pick"],
        ship=dict(sleeve=dec["sleeve"], label=dec["label"], share=dec["share"],
                  params=params_of(dec["config"], dec["share"]) if dec["sleeve"] else {}),
        final=final, rules=rules,
        caveat="backtest, today's stock list (too rosy), mean of 20 timings, includes T-bill interest")
    with open(DEC, "w") as f:
        json.dump(clean(decision), f, indent=1, default=jd, allow_nan=False)

    # sleeve_backtest.json (<= 80 kb): the shape of sleeve spec section 11, plus one summary table
    sl = lambda x, ks=("cagr", "h1", "h2", "maxdd", "worst_dd", "worst_month", "sharpe"): {k: r2d(x[k]) for k in ks if k in x}
    tests = {}
    for n in names:
        al = scr[(n, ckey(cc))] if "tin" not in cc else R[(n, ckey(cc), FEE)]["alone"]
        k5 = CORR[(n, ckey(cc))]
        tests[n] = dict(base=sl(B[n]), combo={str(s): dict(sl(combo(n, cc, s)), beat=combo(n, cc, s)["beat"],
                                                           expo=r2d(combo(n, cc, s)["tot_expo"])) for s in SHARES},
                        dip_only=sl(al, ("cagr", "h1", "h2", "maxdd", "sharpe")), dip_only_share=0.5,
                        bil_alone_cagr=r2d(bil0[n]), placebo_cagr=r2d(plc_cagr[n]),
                        corr_daily=k5["daily"], corr_monthly=k5["monthly"], on_mom_worst=k5["on_mom_worst"],
                        mom_on_worst=k5["mom_on_worst"], funnel_totals=al.get("funnel"), trades=al["dip_trades"],
                        trades_yr=r1d(al["dip_trades_yr"]), win_rate=r1d(al["dip_win"]), avg_win=r2d(al["dip_avg_win"]),
                        avg_loss=r2d(al["dip_avg_loss"]), avg_days=r1d(al["dip_avg_days"]), curves=curves[n])
    cols = ["config", "share", "data", "cagr", "vs_b", "h1", "h2", "maxdd", "worst_dd", "worst_month", "sharpe", "beat",
            "corr_d", "corr_m", "gates"]
    rows = []
    for c in FAMILY + EXTRAS + tom_fin:
        for s in SHARES:
            for n in names:
                x = combo(n, c, s)
                g = (FG if (ckey(c), s) in FG else TG if "tin" in c else GT)[(n, ckey(c), s)]
                rows.append([label(c), s, n, r1d(x["cagr"]), r1d(x["cagr"] - B[n]["cagr"]), r1d(x["h1"]), r1d(x["h2"]),
                             r1d(x["maxdd"]), r1d(x["worst_dd"]), r1d(x["worst_month"]), r2d(x["sharpe"]), int(x["beat"]),
                             r2d(CORR[(n, ckey(c))]["daily"]), r2d(CORR[(n, ckey(c))]["monthly"]),
                             "".join("-" if g.get(k) is None else "y" if g[k] else "n" for k in GO)])
    bt = dict(built_at=summary["built_at"], verdict=dec["verdict"], final=final,
              params=params_of(cc, cs), label=label(cc), share=cs, kind=kind,
              note="backtest, today's stock list (too rosy), mean of 20 timings, includes T-bill interest. "
                   "gates = G1..G8 per row (y/n, - = not reached)",
              tests=tests, table=dict(cols=cols, rows=rows))
    bt = clean(bt)
    s_ = json.dumps(bt, default=jd, allow_nan=False, separators=(",", ":"))
    if len(s_) > 80_000:                            # thin the curves until it fits
        for n in names:
            cv_ = bt["tests"][n]["curves"]
            cv_["points"] = cv_["points"][::2] + ([cv_["points"][-1]] if (len(cv_["points"]) - 1) % 2 else [])
        s_ = json.dumps(bt, default=jd, allow_nan=False, separators=(",", ":"))
    with open(BT, "w") as f:
        f.write(s_)
    log(f"\nsaved {OUT}, {DEC}, {BT} ({len(s_) / 1000:.1f} kb). total {time.time() - T0:.0f}s")


def _stage1(job):
    kind, j = job
    return kind, (mom_job(j) if kind == "m" else r2_job(j))


if __name__ == "__main__":
    main()
