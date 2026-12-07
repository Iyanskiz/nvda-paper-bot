# the decision audit: what the bot looked at, what it skipped and why, every closed trade, and where the money is.
# reporting only, it never changes a trade. scanner.py calls it inside try/except
import bisect
import json
import math
import re
import time
from datetime import datetime, timedelta
from fractions import Fraction
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET = ZoneInfo("America/New_York")
CAP = 50.0          # display convention: a stock that fails a check shows at most 50, far under both lines

CHECKS = [
    dict(k="history", label="Enough history", unit="days", op=">=", grp="setup", on="all", src="scanner.indicators", rule_id="base-rank"),
    dict(k="trend", label="Uptrend", unit="score", op=">", grp="setup", on="all", src="scanner.ranking", rule_id="base-rank"),
    dict(k="ma", label="Above its 100-day average", unit="pct", op=">", grp="setup", on="all", src="scanner.ranking, scanner.decide", rule_id="base-uptrend-filters"),
    dict(k="jump", label="No one-day spike", unit="pct", op="<", grp="setup", on="all", src="scanner.ranking", rule_id="base-liquidity-jump", rule_ids=["base-liquidity-jump", "r12-jump-25"]),
    dict(k="high", label="Near its 52-week high", unit="ratio", op=">=", grp="setup", on="all", src="scanner.ranking", rule_id="base-uptrend-filters"),
    dict(k="liq", label="Liquid", unit="usd_m", op=">=", grp="setup", on="all", src="scanner.ranking", rule_id="base-liquidity-jump"),
    dict(k="judge", label="AI judge", unit="pctile", op=">=", grp="signal", on="all", src="judge.live_scores, scanner.ranking", rule_id="r13-judge-veto"),
    dict(k="news", label="News + SEC filings", unit="verdict", op="not in", grp="safety", on="all", src="news.check, scanner.live_tick", rule_id="news-check"),
    dict(k="ban", label="No rebuy ban", unit="date", op="none", grp="account", on="new", src="scanner._sell, scanner.decide", rule_id="exit-ma-ban"),
    dict(k="market", label="Market trend", unit="pct", op=">", grp="account", on="new", src="scanner.decide", rule_id="regime-200d"),
    dict(k="rank", label="Rank", unit="rank", op="<=", grp="rank", on="all", src="scanner.decide", rule_id="hold-7-rebalance"),
    dict(k="net", label="Safety net", unit="pct", op=">", grp="exit", on="held", src="scanner.check_stops, scanner.mark", rule_id="safety-net-25"),
]
KEYS = [c["k"] for c in CHECKS]
OUT_KEYS = KEYS[:6]
ACTS = {"ENTRY": "buy planned/filled", "HOLD": "keep", "SWAP": "sell to fund a stronger stock", "SELL": "sell",
        "SKIP": "not bought", "VETO": "blocked by the AI judge or news"}
WHYS = {"history": "too little price history", "trend": "not in an uptrend", "ma": "below its 100-day average",
        "jump": "a 25%+ one-day move lately", "high": "too far below its 52-week high", "liq": "too thinly traded",
        "judge": "the AI judge rates it in the worst 20%", "news": "news red flag or warning",
        "ban": "rebuy ban after a broken trend", "market": "S&P 500 under its 200-day average: no new buys",
        "wait": "strong, waits for the rebalance or a swap", "full": "strong, but no free slot",
        "rank": "below the buy line", "noprice": "no live price for 30 min"}
EXITS = {"ma": "closed below its 100-day average", "rebal": "out of the top 14 at a rebalance",
         "swap": "swapped for a stronger stock", "net": "safety net", "news": "news red flag",
         "newsprice": "bad news + 5% drop vs the market", "other": "other"}
HIST_COLS = ["day", "id", "t", "kind", "mkt", "analyzed", "held", "history", "trend", "ma", "jump", "high", "liq",
             "judge", "news", "ban", "market", "entry", "wait", "full", "rank", "buy_line", "keep_line",
             "buys", "sells", "checks", "eq", "bf", "scans", "ranked", "logged"]
SKIP_COLS = ["t", "day", "sym", "act", "why", "s", "rank", "note"]
ROW_COLS = ["sym", "name", "px", "s", "d", "rank", "act", "why", "note", "v", "x", "g90", "r2", "w"]
LEDGER_COLS = ["sym", "opened", "closed", "days", "cost", "entry", "exit", "pnl", "ret", "why", "at", "eq", "slip", "bf"]
NEWS_CODE = dict(veto="v", caution="c", positive="p", neutral="n", unknown="u")
STATE_ONLY = ("audit_scan", "audit_hist", "audit_skips", "audit_skips_n", "audit_last", "audit_seen", "audit_tdays",
              "audit_e0", "audit_error", "tbill_paid", "payouts", "payout_last", "payout_check", "tbill_fees",
              "tbill_moves", "bil_sh", "bil_tr", "sleeve_vol_now", "shadow_books", "_universe")


def _S():
    import scanner     # lazy: scanner imports this module's caller, and --site never needs lightgbm
    return scanner


def _r(v, k=4):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v, k) if math.isfinite(v) else None


def _clean(o):
    """json-safe copy: nan/inf -> null, numpy -> python"""
    t = type(o)
    if t is float:
        return o if math.isfinite(o) else None
    if o is None or t in (int, str, bool):
        return o
    if t is dict:
        return {k: _clean(v) for k, v in o.items()}
    if t in (list, tuple):
        return [_clean(v) for v in o]
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, (np.floating, float)):
        return _clean(float(o))
    if isinstance(o, (np.ndarray, pd.Series)):
        return [_clean(v) for v in o.tolist()]
    return o


def _px(prices, sym, last):
    v = (prices or {}).get(sym)
    return v if v is not None and math.isfinite(v) else last


def _day(ts):
    return datetime.fromtimestamp(ts, ET).date().isoformat()


def _news(nv, sym):
    v = (nv or {}).get(sym)
    return v.get("verdict") if isinstance(v, dict) else v


def _name(names, sym):
    n = (names or {}).get(sym)
    return ((n.get("name") if isinstance(n, dict) else n) or "")[:28]


def target_of(p, st=None):
    """the stock share the rules aim for: fixed when every level of the ladder is the same, else the live target"""
    lv = {round(float(x[1]), 4) for x in (p.get("vol_lev") or [])}
    if p.get("vol_lev") and p.get("down_lev") is not None:
        lv.add(round(float(p["down_lev"]), 4))
    if len(lv) == 1 and not p.get("risk_target"):
        return lv.pop()
    tg = ((st or {}).get("risk") or {}).get("target")
    return _r(tg, 4) if tg is not None else (_r(p.get("leverage"), 4) if not lv else min(lv))


def split_words(e):
    """0.75 -> ('3/4 stocks, 1/4 T-bills', '75/25 mix'), named from the number"""
    if e is None:
        return None, None
    f = Fraction(e).limit_denominator(20)
    a = f"{f.numerator}/{f.denominator}" if 0 < f < 1 else str(int(f))
    b = 1 - f
    words = f"{a} stocks, {b.numerator}/{b.denominator} T-bills" if 0 < f < 1 else f"{float(e):.0%} stocks"
    return words, f"{round(e * 100)}/{round((1 - e) * 100)} mix"


def checks_for(p):
    """the 12 checks with their thresholds and rule text read from the live params"""
    n, w = p["n"], p["window"]
    keep_mid, keep_reb = n * p.get("mid_rank", p["exit_rank"]), n * p["exit_rank"]
    rule = dict(
        history=(f"200+ trading days of prices ({w} for the trend, 200 for the 52-week high, {p['ma']} for the average)", 200),
        trend=(f"{w}-day trend score (yearly pace x smoothness) above 0", 0),
        ma=(f"close above the {p['ma']}-day average; a holding that closes below is sold next open", 0),
        jump=(f"no {p['max_gap']:.0%}+ move in a single day in the last {w} days", p["max_gap"]),
        high=(f"at least {p['near_high']:.0%} of its 52-week high", p["near_high"]),
        liq=(f"${p['min_dollar_vol'] / 1e6:,.0f}M+ traded a day (20-day average)", p["min_dollar_vol"] / 1e6),
        judge=(f"not in the worst {p.get('judge_veto') or 0:.0%} of passing stocks (a weak return model, see its measured numbers)",
               p.get("judge_veto")),
        news=("no red flag (veto) or warning (caution); read for holdings, planned buys and the top 15", ["veto", "caution"]),
        ban=(f"not sold on a broken trend or safety net in the last {p.get('cooldown_days')} days", None),
        market=(f"S&P 500 above its {p['regime_ma']}-day average (new buys only)", 0),
        rank=(f"top {n} to buy at a rebalance; a holding stays while in the top {keep_mid} (top {keep_reb} on rebalance days)", n),
        net=(f"a holding is sold the moment it falls {p.get('trail_pct') or 0:.0%} under its best close since buying", 0),
    )
    out = []
    for c in CHECKS:
        txt, thr = rule[c["k"]]
        out.append(dict(c, rule=txt, thr=thr))
    return out


def whys_for(p):
    return dict(WHYS, ma=f"below its {p['ma']}-day average", jump=f"a {p['max_gap']:.0%}+ one-day move lately",
                judge=f"the AI judge rates it in the worst {p.get('judge_veto') or 0:.0%}",
                market=f"S&P 500 under its {p['regime_ma']}-day average: no new buys")


def exits_for(p):
    return dict(EXITS, rebal=f"out of the top {p['n'] * p['exit_rank']} at a rebalance",
                swap=f"dropped out of the top {p['n'] * p.get('mid_rank', p['exit_rank'])}: swapped for a stronger stock",
                net=f"safety net ({p.get('trail_pct') or 0:.0%} under its best close)")


def exit_kind(reason):
    r = reason or ""
    return ("net" if "safety net" in r else "ma" if "below its" in r else "swap" if "dropped out of the top" in r
            else "rebal" if "fell out of the top" in r else "news" if r.startswith("news veto") else
            "newsprice" if "confirmed by the price" in r else "other")


def trade_cat(x):
    side = x.get("side")
    if side == "BUY":
        return "swap_in" if "replacing" in (x.get("reason") or "") else "entry"
    return {"ADD": "add", "TRIM": "trim"}.get(side) or exit_kind(x.get("reason"))


def is_rebalance_day(date, p):
    d = datetime.fromisoformat(date)
    return d.weekday() == p["rebalance_day"] and (p.get("every_weeks", 1) == 1 or
                                                  d.isocalendar()[1] % p["every_weeks"] == p.get("phase", 0) % p["every_weeks"])


def why_text(key, x, p, rank=None, next_reb=None):
    """short reason (<= 80 chars) for a skip, from the stock's own numbers"""
    x = x or [None] * 12
    f = lambda v, fmt: (fmt.format(v) if v is not None else "?")
    if key == "history":
        return f"only {x[0]} days of prices (needs 200)"
    if key == "trend":
        return "not in an uptrend" + (f" (trend score {x[1]:.2f})" if x[1] is not None else "")
    if key == "ma":
        return f"{f(-x[2] if x[2] is not None else None, '{:.1%}')} below its {p['ma']}-day average"
    if key == "jump":
        return f"moved {f(x[3], '{:.0%}')} in one day lately (limit {p['max_gap']:.0%})"
    if key == "high":
        return f"{f(1 - x[4] if x[4] is not None else None, '{:.0%}')} under its 52-week high (limit {1 - p['near_high']:.0%})"
    if key == "liq":
        return f"${f(x[5], '{:,.0f}')}M traded a day (needs ${p['min_dollar_vol'] / 1e6:,.0f}M)"
    if key == "judge":
        return f"AI judge percentile {f(x[6], '{:.2f}')} (blocks under {p.get('judge_veto') or 0:.2f})"
    if key == "news":
        return "news red flag" if x[7] == "v" else "news warning"
    if key == "ban":
        return f"rebuy ban until {x[8]}" if x[8] else "rebuy ban"
    if key == "market":
        return f"S&P 500 below its {p['regime_ma']}-day average: no new buys"
    when = f"the {_mday(next_reb)} rebalance" if next_reb else "the rebalance"
    if key == "wait":
        return f"#{rank}: strong, buys wait for {when} or a swap"
    if key == "full":
        return f"#{rank}: strong, but no free slot"
    if key == "rank":
        return f"#{rank}: below the buy line" if rank else "below the buy line"
    if key == "noprice":
        return "gave up after 30 minutes without a live price"
    return WHYS.get(key, key)


def _mday(d):
    dt = datetime.fromisoformat(d)
    return f"{dt:%b} {dt.day}"


# ------------------------------------------------------------------ phase A: the morning scan

def _frame(P, ind, t, book, p):
    """every check for every priced stock, vectorized, with the same held-stock switches as scanner.ranking()"""
    S = _S()
    Crow = P["C"].iloc[t]
    cols = [c for c in Crow.index if c != "SPY"]
    C = Crow.reindex(cols).astype(float)
    g = lambda k: ind[k].iloc[t].reindex(cols).astype(float)
    sc, ma, gap, hi, dv = g("score"), g("ma"), g("gap"), g("hi"), g("dvol")
    jud = ind["judge"].iloc[t].reindex(cols).astype(float) if "judge" in ind else pd.Series(np.nan, index=cols)
    held = [s for s in book["pos"] if s in C.index]
    ok_ma, ok_gap, x_gap = C > ma, gap < p["max_gap"], gap.copy()
    if held and p.get("up_jumps") == "hold" and "gap_dn" in ind:       # same as ranking(): only a big drop counts
        gd = ind["gap_dn"].iloc[t].reindex(held).astype(float)
        ok_gap[held], x_gap[held] = gd < p["max_gap"], gd
    if held and p.get("ma_confirm", 1) > 1:
        ok_ma[held] = ~S._under_ma(P, ind, t, held, p["ma_confirm"]).reindex(held).astype(bool)
    if "judge" in ind and p.get("judge_veto"):
        ok_j = ~(jud < p["judge_veto"])
        if p.get("judge_hold") == "keep" and held:
            ok_j[held] = True
    else:
        ok_j = pd.Series(True, index=cols)
    priced = np.isfinite(C)
    ok = pd.DataFrame({"history": np.isfinite(sc) & np.isfinite(hi) & np.isfinite(ma), "trend": sc > 0, "ma": ok_ma,
                       "jump": ok_gap, "high": C >= p["near_high"] * hi, "liq": dv >= p["min_dollar_vol"],
                       "judge": ok_j})[priced]
    return dict(C=C, sc=sc, ma=ma, gap=x_gap, hi=hi, dv=dv, jud=jud, ok=ok, held=held)


def first_fail(ok, keys=KEYS[:7]):
    first = pd.Series("", index=ok.index, dtype=object)
    for k in reversed(keys):
        first[~ok[k].to_numpy(bool)] = k
    return first


def scan_stocks(P, ind, t, ranks, book, p, names, pre):
    """phase A, once per scan: the 12 checks for every stock, the funnel, the two lines, and ~60-80 rows worth showing.
    call it right after decide() so the planned orders are in book["pending"]"""
    S = _S()
    date = P["C"].index[t]
    F = _frame(P, ind, t, book, p)
    C, sc, ok = F["C"], F["sc"], F["ok"]
    idx = ok.index
    held = set(F["held"]) & set(idx)
    banned = {s: d for s, d in (book.get("banned") or {}).items() if d > date}
    ok_ban = pd.Series(~idx.isin(list(banned)), index=idx)
    regime = bool(ind["regime"].iloc[t])
    first = first_fail(ok)
    nh = ~idx.isin(list(held))
    first_nb = first.copy()
    first_nb[(first == "") & ~ok_ban.to_numpy(bool) & nh] = "ban"
    good = np.isfinite(sc[idx])
    s = (sc[idx][good].rank(pct=True, method="first") * 100).round(2)
    rank_of = {x: i for i, x in enumerate(ranks, 1)}
    reb = is_rebalance_day(date, p) or (book.get("pending_w") is not None and not book.get("pending_why"))
    keep_rank = p["n"] * (p["exit_rank"] if reb else p.get("mid_rank", p["exit_rank"]))
    days = P["C"].iloc[: t + 1].notna().sum().reindex(idx)
    win = p["window"]
    g90 = C / P["C"].iloc[t - win + 1].reindex(C.index) - 1 if t >= win else C * np.nan
    r2 = ind["r2"].iloc[t].reindex(C.index)
    eq = book["cash"] + sum(h["shares"] * (C.get(x) if np.isfinite(C.get(x, np.nan)) else h["last"])
                            for x, h in book["pos"].items())
    pk = book.get("parked")
    eq += pk["shares"] * pk["last"] if pk else 0.0
    lev = book.get("pending_lev") or p.get("lev_now") or target_of(p)
    pend = {o["sym"]: o for o in book.get("pending", [])}

    # base funnel: every non-held stock that won't get a row (its label can't change during the day)
    pick = list(ranks[:40]) + sorted(held) + [o["sym"] for o in book.get("pending", [])]
    nfail = (~ok).sum(axis=1)
    one = nfail[(nfail == 1) & nh].index
    pick += list(s[s.index.isin(one)].sort_values(ascending=False).index[:20])
    keep_s = float(s[ranks[keep_rank - 1]]) if len(ranks) >= keep_rank and ranks[keep_rank - 1] in s.index else None
    pick += [x for x in banned if x in s.index and keep_s is not None and s[x] >= keep_s]
    seen, order = set(), []
    for x in pick:
        if x in idx and x not in seen:
            seen.add(x)
            order.append(x)
    base_mask = nh & ~idx.isin(order)
    fb = first_nb[base_mask]
    passing = (fb == "")
    base = dict(out={k: int((fb == k).sum()) for k in OUT_KEYS}, judge=int((fb == "judge").sum()),
                ban=int((fb == "ban").sum()), market=0 if regime else int(passing.sum()),
                rank=int(passing.sum()) if regime else 0)

    def xs_of(x, st_=None):
        return [int(days[x]), _r(sc[x], 3), _r(C[x] / F["ma"][x] - 1), _r(F["gap"][x]), _r(C[x] / F["hi"][x], 3),
                _r(F["dv"][x] / 1e6, 0), _r(F["jud"][x], 3), None, banned.get(x), None, rank_of.get(x),
                _r(C[x] / st_ - 1) if st_ else None]

    rows, meta = [], {}
    for x in order:
        h = x in held
        st_ = book["pos"][x].get("stop") if h else None
        jv = F["jud"][x]
        xs = xs_of(x, st_)
        v = "".join("1" if ok.at[x, k] else "0" for k in OUT_KEYS)
        v += "-" if not np.isfinite(jv) else ("1" if ok.at[x, "judge"] else "0")
        v += "?" + ("-" if h else ("1" if x not in banned else "0")) + ("-" if h else ("1" if regime else "0"))
        v += "0" + ("-" if not h else ("?" if st_ is None else ("1" if C[x] > st_ else "0")))
        w = None
        if h:
            w = _r(book["pos"][x]["shares"] * C[x] / eq) if eq > 0 else None
        elif x in pend and pend[x]["side"] == "BUY":
            o = pend[x]
            pw = (book.get("pending_w") or {}).get(x)
            w = _r(pw * lev) if pw is not None else (_r(o["value"] / eq) if o.get("value") and eq > 0 else None)
        meta[x] = [h, first[x] if h else first_nb[x]]
        rows.append([x, _name(names, x), _r(C[x], 2), float(s[x]) if x in s.index else None, None, rank_of.get(x),
                     "", "", "", v, xs, _r(g90[x]), _r(r2[x], 2), w])
    top = [[x, float(s[x])] for x in ranks[:60] if x in s.index]
    strong = []
    if keep_s is not None:
        cand = s[(s >= keep_s) & s.index.isin(idx[nh])].sort_values(ascending=False)
        for x in cand.index:
            if x in meta:
                continue        # rows get their label in _relabel
            f = first_nb[x]
            act = "VETO" if f == "judge" else "SKIP"
            why = f or ("market" if not regime else "rank")
            strong.append([x, act, why, float(s[x]), rank_of.get(x), why_text(why, xs_of(x), p, rank=rank_of.get(x))])
    spy, sma = float(P["C"]["SPY"].iloc[t]), float(ind["spy_ma"].iloc[t])
    tgt = target_of(p)
    scan = dict(
        id=date, day=datetime.now(ET).date().isoformat(), t=int(time.time()), kind="rebalance" if reb else "mid",
        next_rebalance=S.next_rebalance(date, p), keep_rank=keep_rank,
        market=dict(ok=regime, spy=_r(spy, 2), ma200=_r(sma, 2), gap=_r(spy / sma - 1)),
        sizing=dict(exposure=tgt, split=split_words(tgt)[0], cap=p.get("weight_cap"), band=p.get("band"), n=p["n"],
                    weight=p.get("weight")),
        pre=pre or None,
        funnel=dict(analyzed=int(len(idx)), held=len(held), ranked=len(ranks),
                    fails={k: int((~ok[k]).sum()) for k in KEYS[:7]}),
        held=sorted(held), cols=ROW_COLS, rows=rows,
        _base=base, _meta=meta, _top=top, _strong=strong, _syms=list(idx), _tdays=list(P["C"].index[max(0, t - 70): t + 1]),
        _banned=banned)
    _relabel(scan, book, None, p, scan["day"], book.get("trades", []))
    return scan


def _relabel(scan, book, nv, p, day, trades):
    """labels from what the bot really did: pending orders, fills since the scan, news. recounts the funnel"""
    pend = {}
    for o in book.get("pending", []):
        pend.setdefault(o["sym"], o)
    filled = {}
    for x in trades:
        if x.get("date") == day and x["side"] in ("BUY", "SELL"):
            filled[x["sym"]] = x
    regime = scan["market"]["ok"]
    meta = scan["_meta"]
    bad_news = {x for x in meta if _news(nv, x) in ("veto", "caution")}
    banned = scan.get("_banned") or {}
    buyable = [x for x, _ in scan["_top"] if x not in banned and x not in bad_news]
    sv = dict(scan["_top"])
    n, kr = p["n"], scan["keep_rank"]
    buy = sv[buyable[n - 1]] if len(buyable) >= n else None
    ranked = [x for x, _ in scan["_top"]]
    keep = sv[ranked[kr - 1]] if len(ranked) >= kr else None
    scan["lines"] = dict(buy=buy, buy_sym=buyable[n - 1] if buy is not None else None, buy_rank=n,
                         keep=keep, keep_sym=ranked[kr - 1] if keep is not None else None, keep_rank=kr, cap=CAP)
    reb = scan["kind"] == "rebalance"
    selling = {x for x, o in pend.items() if o["side"] == "SELL"} | {x for x, o in filled.items() if o["side"] == "SELL"}
    held_n = len(scan["held"])
    free = max(0, n - (held_n - len(selling & set(scan["held"]))))
    scan["slots"] = dict(n=n, held=held_n, selling=len(selling & set(scan["held"])), free=free)
    f = dict(out=dict(scan["_base"]["out"]), vetoed=dict(judge=scan["_base"]["judge"], news=0),
             blocked=dict(ban=scan["_base"]["ban"], market=scan["_base"]["market"]), entry=0,
             passed_on=dict(wait=0, full=0, rank=scan["_base"]["rank"]))
    read = 0
    for r in scan["rows"]:
        sym, x = r[0], r[10]
        h, fst = meta[sym]
        verdict = _news(nv, sym)
        if verdict:
            read += 1
        x[7] = NEWS_CODE.get(verdict) if verdict else None
        v = list(r[9])
        v[7] = "?" if not verdict else ("0" if verdict in ("veto", "caution") else "1")
        rk = r[5]
        s = r[3]
        o = pend.get(sym) or filled.get(sym)
        note = ""
        if h:
            v[10] = "1" if rk and rk <= kr else "0"
            if o and o["side"] == "SELL":
                act = "SWAP" if "dropped out of the top" in (o.get("reason") or "") else "SELL"
                why, note = exit_kind(o.get("reason")), (o.get("reason") or "")[:80]
            else:
                act, why = "HOLD", ""
                mid_k, reb_k = n * p.get("mid_rank", p["exit_rank"]), n * p["exit_rank"]
                if not rk:
                    note = "outside the ranking" + (f": {why_text(fst, x, p)}" if fst else "")
                elif rk <= reb_k or reb:
                    note = f"#{rk}: holds"
                else:
                    nr = scan.get("next_rebalance")
                    note = f"#{rk}: holds (top {mid_k}); needs top {reb_k} at the {_mday(nr) if nr else ''} rebalance"
            fails = bool(fst) or v[7] == "0" or v[11] == "0"
        else:
            v[10] = "1" if (buy is not None and s is not None and s >= buy and sym not in bad_news and not fst) else "0"
            if o and o["side"] == "BUY":
                act, why, note = "ENTRY", "", (o.get("reason") or "")[:80]
                f["entry"] += 1
            elif fst in OUT_KEYS:
                act, why = "SKIP", fst
                f["out"][fst] += 1
            elif fst == "judge":
                act, why = "VETO", "judge"
                f["vetoed"]["judge"] += 1
            elif sym in bad_news:
                act, why = "VETO", "news"
                f["vetoed"]["news"] += 1
            elif fst == "ban":
                act, why = "SKIP", "ban"
                f["blocked"]["ban"] += 1
            elif not regime:
                act, why = "SKIP", "market"
                f["blocked"]["market"] += 1
            elif buy is not None and s is not None and s >= buy:
                act, why = "SKIP", ("full" if reb else "wait")
                f["passed_on"][why] += 1
            else:
                act, why = "SKIP", "rank"
                f["passed_on"]["rank"] += 1
            if act != "ENTRY":
                note = why_text(why, x, p, rank=rk, next_reb=scan.get("next_rebalance"))
            fails = bool(fst) or v[7] == "0"
        r[4] = s if s is None or not fails else min(s, CAP)
        r[6], r[7], r[8], r[9] = act, why, note, "".join(v)
    fu = scan["funnel"]
    fu.update(f, news_read=read)
    total = (fu["held"] + sum(f["out"].values()) + sum(f["vetoed"].values()) + sum(f["blocked"].values())
             + f["entry"] + sum(f["passed_on"].values()))
    fu["sum_ok"] = total == fu["analyzed"]
    bl = f["blocked"]
    why_b = ", ".join(t for t in ([("market trend down" if bl["market"] else "")] +
                                  [f"{bl['ban']} rebuy ban{'s' if bl['ban'] != 1 else ''}" if bl["ban"] else ""]) if t)
    scan["note"] = (f"Scanned {fu['analyzed']:,} stocks: {sum(f['out'].values()):,} filtered out, "
                    f"{f['vetoed']['judge']:,} vetoed by the AI judge"
                    + (f", {f['vetoed']['news']} by news" if f["vetoed"]["news"] else "")
                    + f", {sum(bl.values()):,} blocked" + (f" ({why_b})" if why_b else "")
                    + f", {sum(f['passed_on'].values()):,} passed on, {fu['held']} held, {f['entry']} bought.")
    return scan


# ------------------------------------------------------------------ history, skips, backfill

def _hist_row(scan, day, bf=0, logged=None, eq=None, checks=None, buys=0, sells=0, scans=1):
    f = scan["funnel"]
    ln = scan.get("lines") or {}
    return [day, scan["id"], scan["t"], scan["kind"], 1 if scan["market"]["ok"] else 0, f["analyzed"], f["held"],
            *[f["out"][k] for k in OUT_KEYS], f["vetoed"]["judge"], f["vetoed"]["news"], f["blocked"]["ban"],
            f["blocked"]["market"], f["entry"], f["passed_on"]["wait"], f["passed_on"]["full"], f["passed_on"]["rank"],
            ln.get("buy"), ln.get("keep"), buys, sells, checks, eq, bf, scans, f["ranked"], logged]


def put_hist(st, scan, today, log_skips=True):
    """one history row per close (a rescan of the same close replaces it), plus the strong-skip log"""
    scan["day"] = today
    H = st.setdefault("audit_hist", [])
    i = HIST_COLS.index
    old = next((r for r in H if r[1] == scan["id"]), None)
    row = _hist_row(scan, today, scans=(old[i("scans")] or 1) + 1 if old else 1)
    if old:
        H[H.index(old)] = row
    else:
        H.append(row)
        H.sort(key=lambda r: r[1])
    syms = scan.pop("_syms", None)
    if syms:
        st["audit_seen"] = sorted(set(st.get("audit_seen") or []) | set(syms))
    td = scan.pop("_tdays", None)
    if td:
        since = st.get("start_date") or ""   # start_date is the first close it used; sessions come after it
        st["audit_tdays"] = sorted(set(st.get("audit_tdays") or []) | {d for d in td if d > since})
    if st.get("audit_e0") is None:
        st["audit_e0"] = ((st.get("risk") or {}).get("target"))   # the stock share in force before risk_hist began
    if not log_skips:
        return
    last = st.setdefault("audit_last", {})
    cut = (datetime.fromisoformat(today) - timedelta(days=30)).date().isoformat()
    for k in [k for k, v in last.items() if v[1] < cut]:
        del last[k]
    keep_s = (scan.get("lines") or {}).get("keep")
    cand = [r for r in scan["rows"] if not scan["_meta"][r[0]][0] and r[6] in ("SKIP", "VETO")
            and keep_s is not None and r[3] is not None and r[3] >= keep_s]
    ev = [[r[0], r[6], r[7], r[3], r[5], r[8]] for r in cand] + [list(e) for e in scan.get("_strong", [])]
    ev.sort(key=lambda e: -(e[3] or 0))
    n = 0
    for sym, act, why, s, rk, note in ev:
        if n >= 40:
            break
        if (last.get(sym) or [None])[0] == why:
            continue
        skip(st, sym, act, why, note, s, rk)
        last[sym] = [why, today]
        n += 1


def skip(st, sym, act, why, note="", s=None, rank=None):
    """one entry in the skipped-setup log (newest last in state, newest first in the view)"""
    now = int(time.time())
    st.setdefault("audit_skips", []).append([now, _day(now), sym, act, why, s, rank, (note or "")[:80]])
    st["audit_skips"] = st["audit_skips"][-400:]
    st["audit_skips_n"] = st.get("audit_skips_n", 0) + 1


def tick(st, book, nv, today, eq, p):
    """phase B, every run: relabel the rows from news/orders/fills, recount the funnel, update today's history row.
    never raises"""
    try:
        scan = st.get("audit_scan")
        if not scan:
            return
        _relabel(scan, book, nv, p, scan.get("day") or today, book.get("trades", []))
        H = st.get("audit_hist") or []
        old = next((r for r in H if r[1] == scan["id"]), None)
        if old is None:
            return
        i = HIST_COLS.index
        tr = [x for x in book.get("trades", []) if x.get("date") == old[0]]
        row = _hist_row(scan, old[0], bf=old[i("bf")], logged=old[i("logged")], eq=_r(eq, 2) if old[0] == today else old[i("eq")],
                        checks=st.get("checks_today") if old[0] == today else old[i("checks")],
                        buys=sum(x["side"] in ("BUY", "ADD") for x in tr), sells=sum(x["side"] in ("SELL", "TRIM") for x in tr),
                        scans=old[i("scans")])
        row[i("t")] = old[i("t")]
        H[H.index(old)] = row
        st.pop("audit_error", None)
    except Exception as e:      # reporting must never stop a trade
        st["audit_error"] = f"{type(e).__name__}: {e}"[:200]
        if st.get("audit_scan"):
            st["audit_scan"].setdefault("funnel", {})["sum_ok"] = False


def _rebuild_book(trades, day, p):
    """holdings and rebuy bans as they were before `day`'s open, replayed from the fills"""
    pos, banned = {}, {}
    for x in trades:
        if x["date"] >= day:
            break
        s, sh, px = x["sym"], x["shares"], x["price"]
        if x["side"] == "BUY":
            pos[s] = dict(shares=sh, entry=px, date=x["date"], last=px)
        elif x["side"] == "ADD" and s in pos:
            h = pos[s]
            h["entry"] = (h["entry"] * h["shares"] + px * sh) / (h["shares"] + sh)
            h["shares"] += sh
        elif x["side"] == "TRIM" and s in pos:
            pos[s]["shares"] -= sh
        elif x["side"] == "SELL":
            pos.pop(s, None)
            r, cd = x.get("reason") or "", p.get("cooldown_days")
            if "safety net" in r and p.get("stop_ban_days"):
                cd = p["stop_ban_days"]
            if cd and ("below" in r or "safety net" in r):
                banned[s] = "9999-12-31" if cd == "forever" else (datetime.fromisoformat(x["date"]) + timedelta(days=cd)).date().isoformat()
    return dict(cash=0.0, pos=pos, pending=[], banned=banned, trades=[])


def backfill(st, P, ind, p, verbose=True):
    """one time: rebuild a history row for every scan in the log since the start, from the saved prices.
    news is unknown for those (null), rows are flagged bf. also backfills each fill's plan close and account value"""
    S = _S()
    dates = list(P["C"].index)
    trades = st["book"].get("trades", [])
    scans = {}
    for ts, msg, *_ in st.get("log", []):
        m = re.match(r"Scanned (\d+) stocks \((\d+) passed", msg)
        if not m:
            continue
        dt = datetime.fromtimestamp(ts, ET)
        day = dt.date().isoformat()
        k = bisect.bisect_right(dates, day) if dt.hour >= 16 else bisect.bisect_left(dates, day)
        if k == 0:
            continue
        close = dates[k - 1]
        sc = scans.get(close)
        scans[close] = dict(day=day, t=int(ts), logged=int(m.group(2)), n=(sc["n"] + 1) if sc else 1)
    ts_ = [dates.index(c) for c in sorted(scans)]
    J = None
    if ts_:
        try:
            import judge as J
            rows = {}
            for t in ts_:
                jv = J.live_scores(P, ind, p, t) or {}
                rows[dates[t]] = {s: v["score"] for s, v in jv.items()}
            ind = dict(ind, judge=pd.DataFrame.from_dict(rows, orient="index").reindex(index=P["C"].index, columns=P["C"].columns))
        except Exception as e:
            print(f"audit backfill: judge unavailable ({type(e).__name__}), rows without it")
            J = None
    table = []
    H = st.setdefault("audit_hist", [])
    have = {r[1] for r in H}
    for t in ts_:
        close = dates[t]
        info = scans[close]
        b = _rebuild_book(trades, info["day"], p)
        ranks = S.ranking(P, ind, t, p, held=tuple(b["pos"]))
        scan = scan_stocks(P, ind, t, ranks, b, p, {}, None)
        scan["t"] = info["t"]
        _relabel(scan, b, None, p, info["day"], trades)
        gap = abs(len(ranks) - info["logged"]) / max(info["logged"], 1)
        tr = [x for x in trades if x["date"] == info["day"]]
        row = _hist_row(scan, info["day"], bf=2 if gap > 0.02 else 1, logged=info["logged"],
                        eq=_r((st.get("days", {}).get(info["day"]) or [None])[0], 2), checks=None,
                        buys=sum(x["side"] in ("BUY", "ADD") for x in tr), sells=sum(x["side"] in ("SELL", "TRIM") for x in tr),
                        scans=info["n"])
        if close not in have:
            H.append(row)
        st["audit_seen"] = sorted(set(st.get("audit_seen") or []) | set(scan["_syms"]))
        st["audit_tdays"] = sorted(set(st.get("audit_tdays") or []) |
                                   {d for d in scan["_tdays"] if d > (st.get("start_date") or "")})
        table.append([info["day"], close, len(ranks), info["logged"], round(gap * 100, 1)])
    H.sort(key=lambda r: r[1])
    # plan = the close the decision used, account value right after each old fill (both flagged bf)
    eqp = st["book"].get("equity") or []
    eq_t = [e[0] for e in eqp]
    C = P["C"]
    for x in trades:
        if x.get("plan") is None:
            k = bisect.bisect_left(dates, x["date"])
            if k and x["sym"] in C.columns and np.isfinite(C[x["sym"]].iloc[k - 1]):
                x["plan"], x["bf"] = round(float(C[x["sym"]].iloc[k - 1]), 4), 1
        if x.get("eq") is None and x.get("at") and eqp:
            k = bisect.bisect_left(eq_t, x["at"])
            if k < len(eqp):
                x["eq"], x["bf"] = eqp[k][1], 1
    if st.get("audit_e0") is None:
        st["audit_e0"] = (st.get("risk") or {}).get("target")
    if verbose:
        print("audit backfill (scan day, close, ranked now, logged, gap %):")
        for r in table:
            print("  ", *r)
    return table


# ------------------------------------------------------------------ ledger, money, stats

def _replay(trades, fee, equity=None, log=None):
    """closed round trips (D8): first BUY to the SELL that empties it, adds and trims included.
    returns (rows, open trips)"""
    op, out = {}, []
    eq_t = [e[0] for e in equity] if equity else []
    log_t = {}
    for ts, msg, *_ in (log or []):
        m = re.match(r"SELL ([\w.\-]+):", msg)
        if m:
            log_t.setdefault(m.group(1), []).append(ts)
    for x in trades:
        s, sh, px, side = x["sym"], x["shares"], x["price"], x["side"]
        sl = None
        if x.get("plan"):
            sl = (px / x["plan"] - 1) if side in ("BUY", "ADD") else (1 - px / x["plan"])
        if side == "BUY" or (side == "ADD" and s not in op):
            op[s] = dict(opened=x["date"], shares=sh, entry=px, cost=sh * px * (1 + fee), real=0.0,
                         xsh=0.0, xval=0.0, slips=[], bf=0)
        elif side == "ADD":
            o = op[s]
            o["entry"] = (o["entry"] * o["shares"] + px * sh) / (o["shares"] + sh)
            o["shares"] += sh
            o["cost"] += sh * px * (1 + fee)
        elif side == "TRIM" and s in op:
            o = op[s]
            o["real"] += sh * (px * (1 - fee) - o["entry"] * (1 + fee))
            o["shares"] -= sh
            o["xsh"] += sh
            o["xval"] += sh * px
        elif side == "SELL" and s in op:
            o = op.pop(s)
            pnl = (x["pnl"] if x.get("pnl") is not None else sh * (px * (1 - fee) - o["entry"] * (1 + fee))) + o["real"]
            o["xsh"] += sh
            o["xval"] += sh * px
            bf = o["bf"]
            at = x.get("at")
            if not at:
                hit = [v for v in log_t.get(s, []) if _day(v) == x["date"]]
                if hit:
                    at, bf = hit[0], 1
            eq = x.get("eq")
            if x.get("bf"):
                bf = 1
            if eq is None and at and eq_t:
                k = bisect.bisect_left(eq_t, at)
                if k < len(equity):
                    eq, bf = equity[k][1], 1
            if sl is not None:
                o["slips"].append(sl)
            days = (datetime.fromisoformat(x["date"]) - datetime.fromisoformat(o["opened"])).days
            out.append([s, o["opened"], x["date"], days, round(o["cost"], 2), round(o["entry"], 4),
                        round(o["xval"] / o["xsh"], 4), round(pnl, 2), round(pnl / o["cost"], 4) if o["cost"] else None,
                        exit_kind(x.get("reason")), at, _r(eq, 2), _r(np.mean(o["slips"])) if o["slips"] else None, bf])
            continue
        if sl is not None and s in op:
            op[s]["slips"].append(sl)
        if x.get("bf") and s in op:
            op[s]["bf"] = 1
    return out, op


def ledger(trades, fee, equity=None, log=None):
    """the one closed-trade ledger (D8). generic: anything with BUY/ADD/TRIM/SELL fills can use it"""
    rows, _ = _replay(trades, fee, equity, log)
    return dict(cols=LEDGER_COLS, rows=rows, n=len(rows))


def _moves(st):
    """t-bill moves [t, dollars, fee_rate]; rebuilt from the log the same way scanner does when the state has none"""
    mv = st.get("tbill_moves")
    if mv is None:
        mv = []
        for t_, msg, *_ in st.get("log", []):
            m = re.match(r"(Moved|Parked|Took back) \$([\d,]+\.\d\d)", msg)
            if m and "T-bills" in msg:
                mv.append([t_, (1 if m.group(1) == "Parked" else -1) * float(m.group(2).replace(",", "")), 0.0005])
    return [[m[0], m[1], m[2] if len(m) > 2 and m[2] is not None else 0.0005] for m in mv]


def bench_mix(st, start_cash, e0=None):
    """same money in a target-exposure mix: e x S&P 500 + the rest in BIL, rebalanced daily.
    returns [[day, value]] over st.days (dark days compound across the gap)"""
    days = st.get("days") or {}
    rh = sorted(st.get("risk_hist") or [], key=lambda r: r[0])
    rd = [r[0] for r in rh]
    btr = st.get("bil_tr") or {}
    if isinstance(btr, list):
        btr = {d: r for d, r in btr}
    bdays = sorted(btr)
    e0 = e0 if e0 is not None else st.get("audit_e0")
    B, prev_spy, prev_d, out = float(start_cash), st.get("start_spy"), st.get("start_date") or "", []
    if not prev_spy:
        return []
    for d in sorted(days):
        spy = days[d][1]
        if not spy:
            continue
        k = bisect.bisect_right(rd, d)
        e = rh[k - 1][1] if k else e0
        if e is None:
            return []
        b = 1.0
        for x in bdays[bisect.bisect_right(bdays, prev_d): bisect.bisect_right(bdays, d)]:
            v = btr[x]
            if v is not None and math.isfinite(v):
                b *= 1 + v
        B *= 1 + e * (spy / prev_spy - 1) + (1 - e) * (b - 1)
        out.append([d, round(B, 2)])
        prev_spy, prev_d = spy, d
    return out


def mix_parts(st):
    """[[from_day, stock share]] for each stretch the mix benchmark used"""
    rh = sorted(st.get("risk_hist") or [], key=lambda r: r[0])
    segs, prev = [], None
    for d, e in [(st.get("start_date"), st.get("audit_e0"))] + [(r[0], r[1]) for r in rh]:
        if e is not None and e != prev:
            segs.append([d, e])
            prev = e
    return segs


def money(st, eq, prices, p, start_cash, rows=None, op=None):
    """everything adds up to the account: realized + open + t-bill income + t-bill fees + bil drift + other"""
    S = _S()
    fee = S.FEE
    book = st["book"]
    if rows is None:
        rows, op = _replay(book.get("trades", []), fee)
    realized = sum(r[7] for r in rows)
    unreal = 0.0
    for s, h in book.get("pos", {}).items():
        o = (op or {}).get(s)
        px = _px(prices, s, h["last"])
        if o:
            unreal += h["shares"] * px + o["xval"] * (1 - fee) - o["cost"]
        else:
            unreal += h["shares"] * (px - h["entry"] * (1 + fee))
    sl = book.get("parked")
    pv = sl["shares"] * _px(prices, sl["sym"], sl["last"]) if sl else 0.0
    vin, fees = 0.0, 0.0
    for t_, d, F in _moves(st):
        v = d / (1 + F) if d > 0 else d / (1 - F)
        vin += v
        fees += abs(v - d)
    drift = pv - vin
    income = float(st.get("tbill_paid") or 0.0)
    total = eq - start_cash
    other = total - (realized + unreal + income - fees + drift)
    return dict(realized=round(realized, 2), unrealized=round(unreal, 2), tbill_income=round(income, 2),
                tbill_fees=round(-fees, 2), bil_drift=round(drift, 2), other=round(other, 2), total=round(total, 2),
                ok=abs(other) < 1.0, unrealized_note="open positions, incl. trims taken")


def _session(points, tdays):
    """trading days with no market-hours check (dark) or only part of the session (partial)"""
    by = {}
    for t_, *_ in points:
        dt = datetime.fromtimestamp(t_, ET)
        if (9, 30) <= (dt.hour, dt.minute) < (16, 0):
            d = dt.date().isoformat()
            a = by.get(d)
            m = dt.hour * 60 + dt.minute
            by[d] = [min(a[0], m), max(a[1], m)] if a else [m, m]
    dark = [d for d in tdays if d not in by]
    partial = [d for d in tdays if d in by and (by[d][0] > 10 * 60 + 30 or by[d][1] < 12 * 60 + 30)]
    return dark, partial


def stats(st, eq, prices, p, start_cash, now=None):
    S = _S()
    book = st["book"]
    trades = book.get("trades", [])
    rows, op = _replay(trades, S.FEE, book.get("equity"), st.get("log"))
    H = st.get("audit_hist") or []
    i = HIST_COLS.index
    col = lambda k: sum((r[i(k)] or 0) for r in H)
    wins = [r for r in rows if r[7] > 0]
    loss = [r for r in rows if r[7] <= 0]
    avg = lambda rs: round(float(np.mean([r[8] for r in rs])) * 100, 1) if rs else None
    fills = {k: sum(x["side"] == k for x in trades) for k in ("BUY", "SELL", "TRIM", "ADD")}
    ex = {}
    for r in rows:
        e = ex.setdefault(r[9], dict(n=0, pnl=0.0, rets=[]))
        e["n"] += 1
        e["pnl"] += r[7]
        e["rets"].append(r[8])
    exits = {k: dict(n=v["n"], pnl=round(v["pnl"], 2), avg=round(float(np.mean(v["rets"])) * 100, 1)) for k, v in ex.items()}
    sl = [(x["price"] / x["plan"] - 1) if x["side"] in ("BUY", "ADD") else (1 - x["price"] / x["plan"])
          for x in trades if x.get("plan")]
    pnl = money(st, eq, prices, p, start_cash, rows, op)
    days = st.get("days") or {}
    spy_now = (prices or {}).get("SPY") or (book.get("equity") or [[0, 0, None]])[-1][2] or \
        (days[max(days)][1] if days else None)
    same = round(start_cash * spy_now / st["start_spy"], 2) if spy_now and st.get("start_spy") else None
    mix = bench_mix(st, start_cash)
    mixd = dict(mix)
    dark, partial = _session(book.get("equity") or [], st.get("audit_tdays") or [])
    path = [[st.get("start_date"), round(start_cash, 2), round(start_cash, 2), round(start_cash, 2)]]
    wk = {}
    for d in sorted(days):
        wk[datetime.fromisoformat(d).isocalendar()[:2]] = d
    for d in sorted(wk.values()):
        sp = days[d][1]
        path.append([d, days[d][0], round(start_cash * sp / st["start_spy"], 2) if sp and st.get("start_spy") else None,
                     mixd.get(d)])
    if days:
        last = max(days)
        path[-1] = [last, round(eq, 2), same, mixd.get(last)]
    tgt = target_of(p, st)
    words, mname = split_words(tgt)
    used = sorted({r[1] for r in st.get("risk_hist") or [] if r[1] is not None} |
                  ({st.get("audit_e0")} if st.get("audit_e0") is not None else set()))
    segs = mix_parts(st)
    if segs:   # named from the shares it really used, so a change along the way shows up in the name
        mname = " then ".join(f"{round(e * 100)}/{round((1 - e) * 100)}" for _, e in segs) + " mix"
    al = dict(since=st.get("start_date"), closes=len(H), scans=col("scans"), backfilled=sum(1 for r in H if r[i("bf")]),
              dark=dark, partial=partial, stock_days=col("analyzed"), distinct=len(st.get("audit_seen") or []),
              out=sum(col(k) for k in OUT_KEYS), vetoed=col("judge") + col("news"), blocked=col("ban") + col("market"),
              passed_on=col("wait") + col("full") + col("rank"), entry=col("entry"), held=col("held"),
              fills=fills, closed=len(rows), wins=len(wins), losses=len(loss),
              win_rate=round(len(wins) / len(rows) * 100, 1) if rows else None, avg_win=avg(wins), avg_loss=avg(loss),
              pnl=pnl, equity=round(eq, 2), bench_same=same, bench_mix=mix[-1][1] if mix else None,
              mix=dict(label=mname, split=words, target=tgt, targets_used=used, parts=segs,
                       how="target stock share x S&P 500 + the rest in T-bills (BIL), rebalanced daily, "
                           "using the share that applied each day"),
              balance_path=path, exits=exits,
              slip=dict(n=len(sl), mean=_r(np.mean(sl)) if sl else None, worst=_r(max(sl)) if sl else None,
                        bf=sum(1 for x in trades if x.get("plan") and x.get("bf")),
                        note="fill vs the close the decision used (overnight move + spread); + = worse for the bot"))
    # today: the latest session
    T = st.get("today") or {}
    tday = T.get("date") or (max(days) if days else None)
    scan = st.get("audit_scan") or {}
    f = scan.get("funnel") or {}
    tr = [x for x in trades if x.get("date") == tday]
    trows = [r for r in rows if r[2] == tday]
    tw, tl = [r for r in trows if r[7] > 0], [r for r in trows if r[7] <= 0]
    pts = [e for e in (book.get("equity") or []) if _day(e[0]) == tday] if tday else []
    prev = [e for e in (book.get("equity") or []) if tday and _day(e[0]) < tday]
    tp = ([[prev[-1][0], prev[-1][1]]] if prev else []) + ([[pts[0][0], pts[0][1]]] if pts else [])
    for h in range(10, 17):
        hit = next((e for e in pts if datetime.fromtimestamp(e[0], ET).hour >= h), None)
        if hit and [hit[0], hit[1]] not in tp:
            tp.append([hit[0], hit[1]])
    if pts and [pts[-1][0], pts[-1][1]] not in tp:
        tp.append([pts[-1][0], pts[-1][1]])
    btr = st.get("bil_tr") or {}
    if isinstance(btr, list):
        btr = dict(btr)
    rh = sorted(st.get("risk_hist") or [], key=lambda r: r[0])
    e_t = next((r[1] for r in reversed(rh) if tday and r[0] <= tday), st.get("audit_e0"))
    spct = T.get("spy_pct")
    mpct = (e_t * spct + (1 - e_t) * (btr.get(tday) or 0.0)) if (spct is not None and e_t is not None) else None
    today = dict(day=tday, id=scan.get("id"), analyzed=f.get("analyzed"), out=sum((f.get("out") or {}).values()),
                 vetoed=sum((f.get("vetoed") or {}).values()), blocked=sum((f.get("blocked") or {}).values()),
                 held=f.get("held"), entry=f.get("entry"), passed_on=sum((f.get("passed_on") or {}).values()),
                 fills={k: sum(x["side"] == k for x in tr) for k in ("BUY", "SELL", "TRIM", "ADD")},
                 closed=len(trows), wins=len(tw), losses=len(tl), realized=round(sum(r[7] for r in trows), 2),
                 avg_win=avg(tw), avg_loss=avg(tl), exits={k: sum(r[9] == k for r in trows) for k in {r[9] for r in trows}},
                 path=tp[:9], checks=st.get("checks_today"), rescanned=(st.get("rescan") or {}).get("scanned"),
                 pnl=T.get("pnl"), pct=T.get("pct"), spy_pct=spct, mix_pct=_r(mpct, 5))
    return dict(today=today, all=al), dict(cols=LEDGER_COLS, rows=rows, n=len(rows))


# ------------------------------------------------------------------ the published view

def thin_equity(points, level=0):
    """latest session at full 30 s, the 7 days before at 5 min, older hourly, last point always kept.
    level 1/2 (size guard): older than 7 days / everything before the latest session -> 1 a day"""
    if len(points) < 3:
        return list(points)
    last = datetime.fromtimestamp(points[-1][0], ET)
    day0 = int(datetime(last.year, last.month, last.day, tzinfo=ET).timestamp())
    wk = day0 - 7 * 86400
    out, lastb = [], None
    for e in points[:-1]:
        t_ = e[0]
        if t_ >= day0:
            out.append(e)
            continue
        if level >= 2 or (level >= 1 and t_ < wk):
            b = ("d", _day(t_))
            if b == lastb:
                out[-1] = e      # newest point of each day
                continue
        else:
            step = 300 if t_ >= wk else 3600
            b = (step, t_ // step)
            if b == lastb:
                continue
        out.append(e)
        lastb = b
    out.append(points[-1])
    return out


def publish_view(st, eq, prices, p, start_cash):
    """the whole scanner.json: state minus the state-only keys, thinned, plus the audit envelope. json-safe, <= 400 KB"""
    S = _S()
    now = st.get("updated_at") or int(time.time())
    book = st["book"]
    v = {k: val for k, val in st.items() if k not in STATE_ONLY}
    trades = []
    entry = {}
    for x in book.get("trades", []):
        y = dict(x)
        y["cat"] = trade_cat(x)
        s = x["sym"]
        if x["side"] == "BUY":
            entry[s] = [x["price"], x["shares"]]
        elif x["side"] == "ADD" and s in entry:
            e = entry[s]
            entry[s] = [(e[0] * e[1] + x["price"] * x["shares"]) / (e[1] + x["shares"]), e[1] + x["shares"]]
        elif x["side"] == "TRIM" and s in entry:
            en = entry[s][0]
            y.setdefault("pnl", round(x["shares"] * (x["price"] * (1 - S.FEE) - en * (1 + S.FEE)), 2))
            y.setdefault("ret", round(x["price"] / en - 1, 4))
            entry[s][1] -= x["shares"]
        elif x["side"] == "SELL":
            entry.pop(s, None)
        if x.get("plan"):
            y["slip"] = _r((x["price"] / x["plan"] - 1) if x["side"] in ("BUY", "ADD") else (1 - x["price"] / x["plan"]))
        trades.append(y)
    stt, led = stats(st, eq, prices, p, start_cash, now)
    scan = st.get("audit_scan")
    scan_v = {k: val for k, val in scan.items() if not k.startswith("_")} if scan else None
    if scan_v is not None:
        scan_v["rows"] = [r[:10] + [list(r[10])] + r[11:] for r in scan["rows"]]
    H = st.get("audit_hist") or []
    sk = st.get("audit_skips") or []
    audit = dict(v=1, bot="stocks", unit="stock", chain=True,
                 basis=f"Paper money. Decisions use the last close; fills use the live quote at the open; trading cost "
                       f"modeled at {S.FEE:.2%} a side ({S.PARK_FEE:.2%} for T-bill moves).",
                 checks=checks_for(p), acts=ACTS, whys=whys_for(p), exits=exits_for(p), scan=scan_v, stats=stt, ledger=led,
                 skips=dict(cols=SKIP_COLS, rows=sk[::-1][:100], n=st.get("audit_skips_n", len(sk))),
                 hist=dict(cols=HIST_COLS, rows=H[-60:], n=len(H)),
                 error=st.get("audit_error"))
    sl = book.get("parked")
    mv = _moves(st)
    tb = dict(sym=(sl or {}).get("sym") or p.get("park"), shares=_r(sl["shares"]) if sl else 0.0,
              value=_r(sl["shares"] * _px(prices, sl["sym"], sl["last"]), 2) if sl else 0.0,
              paid=_r(st.get("tbill_paid") or 0.0, 2), fees=-stt["all"]["pnl"]["tbill_fees"], last_ex=st.get("payout_last"),
              payouts=(st.get("payouts") or [])[-24:], moves=mv[-100:])
    cut = now - 3 * 86400
    log = st.get("log") or []
    tlog = [x for x in log if x[2] not in ("check", "alert") or x[0] >= cut][-300:]
    pos = set(book.get("pos", {}))

    def news_cut(k):
        lim = lambda s: k if k <= 3 else (10 if s in pos else k)
        return {s: (dict(n, items=(n.get("items") or [])[: lim(s)]) if isinstance(n, dict) else n)
                for s, n in (st.get("news") or {}).items()}

    def build(level, logn, newsk):
        b = dict(book, equity=thin_equity(book.get("equity") or [], level), trades=trades)
        out = dict(v, book=b, log=tlog[-logn:], news=news_cut(newsk), audit=audit, tbill=tb,
                   equity_now=round(eq, 2), start_cash=start_cash, params=p,
                   spy_now=(prices or {}).get("SPY"), prices={s: _r(x) for s, x in (prices or {}).items()},
                   equity_n=st.get("equity_n", len(book.get("equity") or [])), log_n=len(log),
                   risk_hist=(st.get("risk_hist") or [])[-300:] if st.get("risk_hist") is not None else None)
        if out["risk_hist"] is None:
            out.pop("risk_hist")
        return _clean(out)

    out = build(0, 300, 6)
    size = len(json.dumps(out, separators=(",", ":"), allow_nan=False))
    if size > 400_000:
        for lv in (1, 2, 3):
            out = build(min(lv, 2), 150, 3)
            if lv == 3:     # last resort: news only for holdings, planned orders and the top 15
                want = pos | {o["sym"] for o in book.get("pending", [])} | {r.get("sym") for r in (st.get("top") or [])[:15]}
                out["news"] = {s: n for s, n in out["news"].items() if s in want}
            out["trimmed"] = True
            size = len(json.dumps(out, separators=(",", ":"), allow_nan=False))
            if size <= 400_000:
                break
    return out
