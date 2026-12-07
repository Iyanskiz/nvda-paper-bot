# checks for audit.py on the real saved state (read-only) and the cached panel. never writes the state.
#   python research/audit_check.py                       print the AU checks
#   python research/audit_check.py --write-preview PATH  also write a preview scanner.json for the site
import copy
import glob
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)

import numpy as np
import pandas as pd

import audit as A
import scanner as S

RESULTS = []


def check(name, ok, note=""):
    RESULTS.append((name, bool(ok), note))
    print(f"{'PASS' if ok else 'FAIL'} {name}: {note}")


def load():
    path = sorted(glob.glob(os.path.join(S.CACHE, "panel_5y_2057_*.pkl")))[-1]
    P = pd.read_pickle(path)
    P = {k: v.iloc[-520:] for k, v in P.items()}     # same length as the live 2y panel
    with open(S.STATE_FILE, encoding="utf-8") as f:
        st = json.load(f)                              # read only, never saved
    return P, st, os.path.basename(path)


def universe_cached():
    """the newest cached nasdaq list, filtered like scanner.universe(). no download, so the check is repeatable"""
    path = sorted(glob.glob(os.path.join(S.CACHE, "screener_*.json")))[-1]
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    num = lambda s: float(str(s).replace("$", "").replace(",", "") or 0)
    plain = [r for r in rows if r["symbol"].strip().isalpha()]
    big = [r for r in plain if num(r["marketCap"]) >= 2e9]
    out = [dict(symbol=r["symbol"].strip(), name=S._short_name(r["name"]), sector=r["sector"] or "", cap=num(r["marketCap"]))
           for r in big if num(r["lastsale"]) >= 5.0]
    pre = dict(listed=len(rows), plain=len(plain), big=len(big), universe=len(out))
    return sorted(out, key=lambda x: -x["cap"]), pre, os.path.basename(path)


def judged(P, ind, p, t):
    import judge as J
    jv = J.live_scores(P, ind, p, t)
    if not jv:
        return ind, jv
    return dict(ind, judge=pd.DataFrame({s: [v["score"]] for s, v in jv.items()}, index=[P["C"].index[t]])
                .reindex(index=P["C"].index, columns=P["C"].columns)), jv


PRE = None


def scan_now(P, ind, t, st, p, names):
    b = copy.deepcopy(st["book"])
    ranks = S.decide(b, P, ind, t, p)
    t0 = time.perf_counter()
    scan = A.scan_stocks(P, ind, t, ranks, b, p, names, getattr(S, "UNIVERSE_PRE", None) or PRE)
    return b, ranks, scan, time.perf_counter() - t0


def au_t1(scan):
    f = scan["funnel"]
    want = dict(analyzed=2057, held=4, out=[62, 1238, 84, 47, 34, 148], vetoed=[88, 0], blocked=[1, 351], entry=0)
    got = dict(analyzed=f["analyzed"], held=f["held"], out=[f["out"][k] for k in A.OUT_KEYS],
               vetoed=[f["vetoed"]["judge"], f["vetoed"]["news"]], blocked=[f["blocked"]["ban"], f["blocked"]["market"]],
               entry=f["entry"])
    print("  funnel:", json.dumps(dict(got, passed_on=f["passed_on"], ranked=f["ranked"], sum_ok=f["sum_ok"])))
    print("  lines:", scan["lines"])
    print("  note:", scan["note"])
    check("AU-T1 Dec 4-close partition", got == want and f["sum_ok"], f"sum_ok={f['sum_ok']}")


def au_t2(st, eq, prices):
    S_ = S
    led = A.ledger(st["book"]["trades"], S_.FEE, st["book"]["equity"], st["log"])
    rows = led["rows"]
    wins = [r for r in rows if r[7] > 0]
    loss = [r for r in rows if r[7] <= 0]
    real = round(sum(r[7] for r in rows), 2)
    aw = round(np.mean([r[8] for r in wins]) * 100, 1)
    al = round(np.mean([r[8] for r in loss]) * 100, 1)
    for r in rows:
        print("  ", r)
    need = ["sym", "opened", "closed", "cost", "entry", "exit", "pnl", "ret", "why", "at", "eq"]
    nonnull = all(r[A.LEDGER_COLS.index(k)] is not None for r in rows for k in need)
    m = A.money(st, eq, prices, S.PARAMS, S.bot.START_CASH)
    print("  money:", m)
    _, op = A._replay(st["book"]["trades"], S.FEE)
    eco = op.get("ECO", {}).get("real")
    check("AU-T2 ledger (D8)", (len(rows), len(wins), len(loss), real, aw, al) == (4, 1, 3, 529.75, 58.3, -7.4) and nonnull,
          f"{len(rows)} closed, {len(wins)}W/{len(loss)}L, realized {real:+.2f}, avg win {aw:+.1f}%, avg loss {al:+.1f}%, "
          f"non-null cols {nonnull}")
    check("AU-T2 ECO trim sits in unrealized", eco is not None and round(eco, 2) == -4.60, f"ECO trim {eco:+.2f}" if eco is not None else "no ECO")
    check("AU-T2 reconciliation |other| < $1", abs(m["other"]) < 1.0,
          f"other {m['other']:+.2f}, bil_drift {m['bil_drift']:+.2f}, tbill_fees {m['tbill_fees']:+.2f}")


def au_t3(st, P, ind, p):
    s2 = copy.deepcopy(st)
    t0 = time.perf_counter()
    table = A.backfill(s2, P, ind, p)
    took = time.perf_counter() - t0
    worst = max((r[4] for r in table), default=None)
    flags = {r[1]: r[A.HIST_COLS.index("bf")] for r in s2["audit_hist"]}
    check("AU-T3 backfill vs log", table and worst <= 2.0 and all(v >= 1 for v in flags.values()),
          f"{len(table)} closes, worst gap {worst}%, all flagged bf, took {took:.1f}s")
    return s2


def au_t4(st, eq, prices, p):
    view = A.publish_view(st, eq, prices, p, S.bot.START_CASH)
    raw = json.dumps(view, separators=(",", ":"), allow_nan=False)
    eqp = st["book"]["equity"]
    last = A._day(eqp[-1][0])
    full = [e for e in eqp if A._day(e[0]) == last]
    thin = [e for e in view["book"]["equity"] if A._day(e[0]) == last]
    check("AU-T4 today's view <= 200,000 B, allow_nan=False", len(raw) <= 200_000, f"{len(raw):,} B, {len(view['book']['equity'])} equity points")
    check("AU-T4 1D points identical", full == thin, f"{len(full)} points on {last}")
    # a synthetic state 3x as large: 3x the equity history, log, news, trades, top and judge
    big = copy.deepcopy(st)
    span = eqp[-1][0] - eqp[0][0] + 86400
    big["book"]["equity"] = [[e[0] - k * span, e[1], e[2]] for k in (2, 1) for e in eqp] + eqp
    big["log"] = [[x[0] - k * span, x[1], x[2]] for k in (2, 1) for x in st["log"]] + st["log"]
    big["log"] = [[x[0], x[1], "trade" if x[2] == "check" else x[2]] for x in big["log"]]
    big["news"] = {f"{s}{k}": v for k in ("", "X", "Y") for s, v in st["news"].items()}
    for n in big["news"].values():
        n["items"] = (n.get("items") or []) * 3
    big["book"]["trades"] = st["book"]["trades"] * 3
    big["top"] = st["top"] * 3
    big["judge"] = {f"{s}{k}": v for k in ("", "X", "Y") for s, v in st["judge"].items()}
    big["names"] = {f"{s}{k}": v for k in ("", "X", "Y") for s, v in st["names"].items()}
    big["px_hist"] = {"days": list(range(121)), "c": {f"S{i}": [123.4567] * 121 for i in range(60)}}
    size_state = len(json.dumps(big, default=float))
    v2 = A.publish_view(big, eq, prices, p, S.bot.START_CASH)
    raw2 = json.dumps(v2, separators=(",", ":"), allow_nan=False)
    check("AU-T4 3x synthetic <= 400,000 B", len(raw2) <= 400_000,
          f"state {size_state:,} B -> view {len(raw2):,} B, trimmed={v2.get('trimmed')}")
    # and one big enough that the guard has to fire
    big["news"] = {f"{s}{k}": v for k in range(2) for s, v in big["news"].items()}
    v3 = A.publish_view(big, eq, prices, p, S.bot.START_CASH)
    raw3 = json.dumps(v3, separators=(",", ":"), allow_nan=False)
    check("AU-T4 guard fires: <= 400,000 B with trimmed", len(raw3) <= 400_000 and v3.get("trimmed") is True,
          f"state {len(json.dumps(big, default=float)):,} B -> view {len(raw3):,} B, trimmed={v3.get('trimmed')}")
    return view


def au_t5(scan_s, st, eq, prices, p):
    s2 = copy.deepcopy(st)
    t0 = time.perf_counter()
    for _ in range(20):
        A.tick(s2, s2["book"], s2.get("news"), s2["today"]["date"], eq, p)
    tick = (time.perf_counter() - t0) / 20
    t0 = time.perf_counter()
    for _ in range(5):
        A.publish_view(s2, eq, prices, p, S.bot.START_CASH)
    pv = (time.perf_counter() - t0) / 5
    check("AU-T5 timing", scan_s < 0.1 and tick < 0.005 and pv < 0.05,
          f"phase A {scan_s * 1000:.0f} ms, tick {tick * 1000:.2f} ms, publish_view {pv * 1000:.0f} ms")


def invariants(P, ind, t, book, p, scan, ranks, label):
    F = A._frame(P, ind, t, book, p)
    first = A.first_fail(F["ok"])
    held = tuple(book["pos"])
    want = set(S.ranking(P, ind, t, p, held=held))
    got = set(first[first == ""].index)
    ok1 = got == want
    pend = {o["sym"] for o in book["pending"] if o["side"] == "BUY"}
    ent = {r[0] for r in scan["rows"] if r[6] == "ENTRY"}
    ok2 = ent == pend
    sells = {o["sym"] for o in book["pending"] if o["side"] == "SELL"}
    ok3 = {r[0] for r in scan["rows"] if r[6] in ("SWAP", "SELL")} == sells
    buy = scan["lines"]["buy"]
    banned = scan["_banned"]
    buyable = [x for x in ranks if x not in banned][: p["n"]]
    ok4 = True
    for r in scan["rows"]:
        if r[0] in held or r[0] in banned or r[0] not in ranks:
            continue
        ok4 &= ((buy is not None and r[4] >= buy) == (r[0] in buyable))
    held_bad = [r[0] for r in scan["rows"] if r[0] in held and r[6] == "HOLD" and r[0] not in want and r[7]]
    check(f"AU-T6 invariants ({label})", ok1 and ok2 and ok3 and ok4 and scan["funnel"]["sum_ok"],
          f"first-fail==ranking {ok1} ({len(got)} vs {len(want)}), ENTRY<=>BUY {ok2}, SWAP/SELL<=>SELL {ok3}, "
          f"buy line {ok4}, sum_ok {scan['funnel']['sum_ok']}, acts {dict(pd.Series([r[6] for r in scan['rows']]).value_counts())}")


def fake_held(P, ind, t, st, p, key, k=3):
    """today's 4 holdings pass everything, so the switches never bite. pretend to own a few stocks that fail only
    `key` (and that the switch would forgive), so a held stock failing that check is really tested"""
    F = A._frame(P, ind, t, dict(pos={}), p)
    ok = F["ok"]
    only = ok.index[(~ok[key]) & (ok.drop(columns=[key]).all(axis=1))]
    only = [s for s in only if s not in st["book"]["pos"]]
    if key == "jump":
        only = [s for s in only if ind["gap_dn"][s].iloc[t] < p["max_gap"]]
    if key == "ma":
        only = [s for s in only if P["C"][s].iloc[t - 1] > ind["ma"][s].iloc[t - 1]]
    only = sorted(only, key=lambda s: -float(ind["score"][s].iloc[t]))[:k]
    st2 = copy.deepcopy(st)
    for s in only:
        c = float(P["C"][s].iloc[t])
        st2["book"]["pos"][s] = dict(shares=1.0, entry=c, date="2026-11-20", high=c, stop=round(c * 0.75, 2), last=c, reason="test")
    return st2, only


def au_t6(P, ind, t, st, p, names):
    b, ranks, scan, _ = scan_now(P, ind, t, st, p, names)
    invariants(P, ind, t, b, p, scan, ranks, "live params")
    # held stocks under each switch, with and without the switch on
    for key, sw in (("jump", dict(up_jumps="hold")), ("ma", dict(ma_confirm=2)), ("judge", dict(judge_hold="keep"))):
        st2, fake = fake_held(P, ind, t, st, p, key)
        for on in (False, True):
            p2 = dict(p, **sw) if on else dict(p)
            b2, r2, sc2, _ = scan_now(P, ind, t, st2, p2, names)
            invariants(P, ind, t, b2, p2, sc2, r2, f"{sw if on else 'switch off'}, fake held {fake} failing {key}")
            rows = {r[0]: r for r in sc2["rows"]}
            shown_fail = [s for s in fake if rows[s][3] is not None and rows[s][4] < rows[s][3]]
            want = [] if on else fake        # switch on: never shown failing a check the bot ignores for it
            check(f"AU-T6 held rows follow the switch ({key}, {'on' if on else 'off'})", bool(fake) and shown_fail == want,
                  f"capped (shown failing): {shown_fail}, expected {want}, in ranking {[s for s in fake if s in r2]}")
    # a hand-made up market on a rebalance close, so ENTRY / full / wait labels show up
    ind2 = dict(ind, regime=pd.Series(True, index=ind["regime"].index))
    b3 = copy.deepcopy(st["book"])
    r3 = S.decide(b3, P, ind2, t, p, force_rebalance=True)
    sc3 = A.scan_stocks(P, ind2, t, r3, b3, p, names, None)
    sc3["kind"] = "rebalance"
    A._relabel(sc3, b3, None, p, sc3["day"], [])
    invariants(P, ind2, t, b3, p, sc3, r3, "market up + forced rebalance")
    # mid-cycle with the market up: strong stocks wait
    b4 = copy.deepcopy(st["book"])
    r4 = S.decide(b4, P, ind2, t, p)
    sc4 = A.scan_stocks(P, ind2, t, r4, b4, p, names, None)
    invariants(P, ind2, t, b4, p, sc4, r4, "market up, mid-cycle")


def au_t8():
    st = dict(start_spy=100.0, start_date="2026-01-01",
              days={"2026-01-02": [0, 101.0], "2026-01-05": [0, 99.0], "2026-01-06": [0, 102.0]},
              bil_tr={"2026-01-02": 0.0002, "2026-01-05": 0.0004, "2026-01-06": 0.0001},
              risk_hist=[["2026-01-05", 0.75, None, 0.15]], audit_e0=0.5)
    B = 10000 * (1 + 0.5 * 0.01 + 0.5 * 0.0002)
    B *= 1 + 0.75 * (99 / 101 - 1) + 0.25 * 0.0004
    B *= 1 + 0.75 * (102 / 99 - 1) + 0.25 * 0.0001
    got = A.bench_mix(st, 10000)[-1][1]
    check("AU-T8 bench_mix hand check", round(B, 2) == got, f"hand {B:.4f} -> {round(B, 2)}, code {got}")


def au_t9(st):
    v = A.publish_view(st, 0.0, {}, S.PARAMS, S.bot.START_CASH)
    n = sum(1 for x in st["book"]["trades"] if x.get("plan"))
    bf = sum(1 for x in st["book"]["trades"] if x.get("plan") and x.get("bf"))
    sl = v["audit"]["stats"]["all"]["slip"]
    check("AU-T9 slip.n == fills with a plan, backfilled flagged", sl["n"] == n and sl["bf"] == bf and n > 0,
          f"n {sl['n']} vs {n}, bf {sl['bf']}, mean {sl['mean']}, worst {sl['worst']}")


# ------------------------------------------------------------------ preview extras (until the scanner publishes them)

def bil_tr(st):
    f = sorted(glob.glob(os.path.join(S.CACHE, "tbill_BIL_*.json")))
    if not f:
        return {}
    with open(f[-1]) as fh:
        px = json.load(fh)
    d = sorted(px)
    return {b: px[b] / px[a] - 1 for a, b in zip(d, d[1:]) if b >= st["start_date"]}


def exit_facts(P, ind, t, book, p):
    out = {}
    C = P["C"]
    for s, h in book["pos"].items():
        if s not in C.columns:
            continue
        c = C[s].iloc[max(0, t - 503): t + 1].dropna().to_numpy()
        trips, peak = 0, None
        for x in c:
            peak = x if peak is None else max(peak, x)
            if x <= peak * (1 - p["trail_pct"]):
                trips += 1
                peak = x
        px, line, net = float(C[s].iloc[t]), float(ind["ma"][s].iloc[t]), h.get("stop")
        out[s] = dict(line=round(line, 2), line_room=round(px / line - 1, 4), net=round(net, 2) if net else None,
                      net_room=round(px / net - 1, 4) if net else None, net_trips_2y=trips, sessions=len(c))
    return out


def px_hist(P, t, st, ranks):
    days = list(P["C"].index[max(0, t - 120): t + 1])
    recent = [x["sym"] for x in st["book"]["trades"] if x["side"] == "SELL" and x["date"] >= days[-10]]
    full = set(st["book"]["pos"]) | {o["sym"] for o in st["book"]["pending"]} | set(recent)
    c = {}
    for s in list(full) + [x for x in ranks[:21] if x not in full]:
        n = 121 if s in full else 30
        c[s] = [A._r(v, 2) for v in P["C"][s].iloc[t - n + 1: t + 1]]
    return dict(days=days, c=c)


def write_preview(path, st, P, ind, t, ranks, scan, names, p):
    s2 = copy.deepcopy(st)
    A.backfill(s2, P, ind, p, verbose=False)
    s2["audit_scan"] = copy.deepcopy(scan)
    A.put_hist(s2, s2["audit_scan"], A._day(time.time()))
    s2["bil_tr"] = bil_tr(s2)
    if not s2.get("risk_hist"):
        tg = (s2.get("risk") or {}).get("target")
        sv = ind["spy_vol"]
        s2["risk_hist"] = [[d, tg, None, A._r(sv.loc[d]) if d in sv.index else None] for d in sorted(s2["days"])]
    s2.setdefault("exit_facts", exit_facts(P, ind, t, s2["book"], p))
    s2.setdefault("px_hist", px_hist(P, t, s2, ranks))
    prices = {s: h["last"] for s, h in s2["book"]["pos"].items()}
    eq = S.equity_of(s2["book"], prices)
    A.tick(s2, s2["book"], s2.get("news"), A._day(time.time()), eq, p)
    view = A.publish_view(s2, eq, prices, p, S.bot.START_CASH)
    base = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            base = json.load(f)
    base.update(view)
    for k in A.STATE_ONLY:
        base.pop(k, None)
    base["preview"] = dict(by="research/audit_check.py", at=int(time.time()),
                           note="built offline from the saved state for the site builders; px_hist, risk_hist and "
                                "exit_facts are made here until the scanner publishes them (risk_hist uses the saved "
                                "target for every past day)")
    raw = json.dumps(A._clean(base), separators=(",", ":"), allow_nan=False)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(raw)
    os.replace(tmp, path)
    json.loads(raw)
    check("AU-T7 preview written", True, f"{path}: {len(raw):,} B, allow_nan=False ok, keys {len(base)}")


def main():
    out = sys.argv[sys.argv.index("--write-preview") + 1] if "--write-preview" in sys.argv else None
    p = S.PARAMS
    P, st, panel = load()
    t = len(P["C"]) - 1
    print(f"panel {panel} cut to {len(P['C'])} rows, close {P['C'].index[t]}; state read-only ({len(st['book']['trades'])} fills)")
    global PRE
    uni, PRE, upath = universe_cached()
    print(f"stock list {upath}: {PRE}")
    names = {u["symbol"]: u for u in uni}
    ind = S.indicators(P, p)
    ind, jv = judged(P, ind, p, t)
    b, ranks, scan, took = scan_now(P, ind, t, st, p, names)
    au_t1(scan)
    prices = {s: h["last"] for s, h in st["book"]["pos"].items()}
    eq = S.equity_of(st["book"], prices)
    au_t2(st, eq, prices)
    s2 = au_t3(st, P, S.indicators(P, p), p)
    s2["audit_scan"] = copy.deepcopy(scan)
    A.put_hist(s2, s2["audit_scan"], st["today"]["date"])
    A.tick(s2, s2["book"], s2.get("news"), st["today"]["date"], eq, p)
    print("  skips logged on the first scan:", len(s2.get("audit_skips") or []))
    au_t4(s2, eq, prices, p)
    au_t5(took, s2, eq, prices, p)
    au_t6(P, ind, t, st, p, names)
    au_t8()
    au_t9(s2)
    if out:
        write_preview(out, st, P, ind, t, ranks, scan, names, p)
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} checks passed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
