"""Round 15's ship rules, applied mechanically to results/r15a.json + r15b.json.
The rules were written down (build spec section 2.5) before any round 15 result existed; this just codes them.

    python research/decide_r15.py          -> prints every gate, writes r15_decision.json + live_marker.json"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import train as T

HERE = T.HERE
EXPOSURE = ["spy-vol target 6%", "spy-vol target 8%", "own-vol 18%", "own-vol 22%", "own-vol 26%", "own-vol 22%, 126 days",
            "own-vol 22%, 0.4-0.75", "own-vol 22%, 0.4 if wild/down", "own-vol 22% + daily trim"]
FAMILY_OF = {l: ("spy" if l.startswith("spy") else "own") for l in EXPOSURE}
CONTROL = ["now, cash earns 0 (old math)", "ladder .8 calm/.6/.3, down .3"]
SELECTION = ["ref: no judge (r14 rules)", "holdings may jump up", "trend break = 2 closes under", "judge blocks buys only", "5 stocks"]
SIZING = ["max 25% in one stock", "bet sizes score^0.5", "score per unit of risk"]
YEARS = {"all_4y": (1255 - 260) / 252, "big600_9y": (2514 - 260) / 252}


def summarize(raw):
    out = {}
    for lab, by in raw.items():
        for name, rs in by.items():
            m = {k: float(np.mean([x[k] for x in rs])) for k in rs[0]}
            m["worst_dd"] = min(x["maxdd"] for x in rs)
            out.setdefault(lab, {})[name] = m
    return out


def main():
    a = json.load(open(os.path.join(HERE, "results", "r15a.json")))["raw"]
    b = json.load(open(os.path.join(HERE, "results", "r15b.json")))["raw"]
    assert a["now"] == b["now"], "r15b's now has to be r15a's now (P3)"
    raw = dict(a, **{k: v for k, v in b.items() if k != "now"})
    S = summarize(raw)
    F = T.frontier(raw)
    now = S["now"]
    for lab in S:   # beat_now, paired by timing
        for n in T.DS:
            S[lab][n]["beat_now"] = 100 * float(np.mean([x["cagr"] > q["cagr"] for x, q in zip(raw[lab][n], raw["now"][n])]))
    ds = list(T.DS)
    edge = lambda lab, n, k="edge": F[lab][n][k]

    def budget(lab):   # cumulative stock risk budget vs now (D2)
        return all(S[lab][n]["maxdd"] >= now[n]["maxdd"] - 3.0 and S[lab][n]["worst_dd"] >= now[n]["worst_dd"] - 4.0
                   and S[lab][n]["worst_month"] >= now[n]["worst_month"] - 2.0 for n in ds)

    def gA(lab):
        return all(edge(lab, n, k) > 0 for n in ds for k in ("edge", "edge_h1", "edge_h2"))

    def gB(lab):
        ab = [F[lab][n]["above"] for n in ds]
        return float(np.mean(ab)) >= 60 and min(ab) >= 50

    def gD(lab):
        return all(S[lab][n][k] >= now[n][k] - 0.02 for n in ds for k in ("sharpe", "h1_shp", "h2_shp"))

    rows = {}
    for lab in EXPOSURE:
        fam = [x for x in EXPOSURE if FAMILY_OF[x] == FAMILY_OF[lab] and x != lab]
        g = dict(A=gA(lab), B=gB(lab), C=budget(lab), D=gD(lab),
                 E=any(all(edge(x, n) > 0 for n in ds) for x in fam))
        rows[lab] = dict(family="exposure", gates=g)
    for lab in SELECTION:
        x = {n: S[lab][n] for n in ds}
        g = dict(cagr=all(x[n]["cagr"] > now[n]["cagr"] and x[n]["h1"] > now[n]["h1"] and x[n]["h2"] > now[n]["h2"] for n in ds),
                 beat=all(x[n]["beat_now"] >= 60 for n in ds),
                 risk=all(x[n]["maxdd"] >= now[n]["maxdd"] - 1.0 and x[n]["worst_dd"] >= now[n]["worst_dd"] - 2.0
                          and x[n]["sharpe"] >= now[n]["sharpe"] - 0.02 for n in ds),
                 budget=budget(lab))
        if lab == "5 stocks":
            g["frontier"] = all(edge(lab, n) >= 0 for n in ds)
        gain = max(x[n]["cagr"] - now[n]["cagr"] for n in ds)
        dsell = max(max(abs(x[n]["ma_sells"] - now[n]["ma_sells"]), abs(x[n]["swap_sells"] - now[n]["swap_sells"])) / YEARS[n]
                    for n in ds)
        rows[lab] = dict(family="selection", gates=g, tripwire=bool(gain > 3 and dsell < 5))
    for lab in SIZING:
        g = dict(A=gA(lab), B=gB(lab), D=gD(lab),
                 risk=all(S[lab][n]["maxdd"] >= now[n]["maxdd"] and S[lab][n]["sharpe"] >= now[n]["sharpe"] for n in ds),
                 budget=budget(lab))
        if lab in ("max 25% in one stock", "bet sizes score^0.5"):
            g["plateau"] = all(edge(x, n) > 0 for x in ("max 25% in one stock", "bet sizes score^0.5") for n in ds)
        rows[lab] = dict(family="sizing", gates=g)
    for lab in [l for l in raw if l not in rows and l not in ("now",) and l not in T.FIXED]:
        rows[lab] = dict(family="control" if lab in CONTROL else "informational (not in the 24 rows, can't ship)", gates={})

    for lab, r in rows.items():
        r["edge"] = {n: dict(full=edge(lab, n), h1=edge(lab, n, "edge_h1"), h2=edge(lab, n, "edge_h2"),
                             above=F[lab][n]["above"]) for n in ds}
        r["delta"] = {n: {k: round(S[lab][n][k] - now[n][k], 2) for k in ("cagr", "h1", "h2", "maxdd", "worst_dd", "sharpe",
                                                                          "worst_month", "expo")} for n in ds}
        r["beat_now"] = {n: round(S[lab][n]["beat_now"]) for n in ds}
        ok = bool(r["gates"]) and all(r["gates"].values()) and not r.get("tripwire")
        if lab == "score per unit of risk":
            r["verdict"] = "r16 candidate" if all(r["gates"][k] for k in ("A", "B", "D")) else "reject"
        else:
            r["verdict"] = "pass" if ok else ("n/a" if not r["gates"] else "reject")
        r["why"] = ", ".join(k for k, v in r["gates"].items() if not v) or ("tripwire" if r.get("tripwire") else "")

    passed = {f: [l for l, r in rows.items() if r["family"] == f and r["verdict"] == "pass"] for f in ("exposure", "selection", "sizing")}
    menu = {n: [dict(label=l, expo=round(S[l][n]["expo"], 2), cagr=round(S[l][n]["cagr"], 1), maxdd=round(S[l][n]["maxdd"], 1),
                     worst_dd=round(S[l][n]["worst_dd"], 1), worst_month=round(S[l][n]["worst_month"], 1),
                     sharpe=round(S[l][n]["sharpe"], 2)) for l in T.FIXED] for n in ds}
    out = dict(rules_written="build spec section 2.5, Dec 6 2026 12:16 PT, before any round 15 result existed",
               now15={n: {k: round(v, 2) for k, v in now[n].items()} for n in ds},
               tbill_effect={n: round(now[n]["cagr"] - S["now, cash earns 0 (old math)"][n]["cagr"], 2) for n in ds},
               rows=rows, passed=passed,
               ship=dict(labels=[l for f in passed.values() for l in f], params={}),
               r15c_needed=bool(passed["selection"]) or sum(map(len, passed.values())) >= 2,
               menu=menu)
    json.dump(out, open(os.path.join(HERE, "r15_decision.json"), "w"), indent=1, default=float)
    json.dump(dict(round="15a", file="r15a.log", label="now",
                   desc="half stocks / half T-bills, AI judge on, T-bill interest counted"),
              open(os.path.join(HERE, "live_marker.json"), "w"), indent=1)

    print(f"T-bill interest adds: {out['tbill_effect']} points a year to 'now'\n")
    for lab, r in rows.items():
        e = r["edge"]
        print(f"{lab:42} {r['family'][:13]:13} {r['verdict']:13} fails: {r['why'] or '-':28} "
              f"edge all {e['all_4y']['full']:+5.1f}/{e['all_4y']['h1']:+5.1f}/{e['all_4y']['h2']:+5.1f} "
              f"big {e['big600_9y']['full']:+5.1f}/{e['big600_9y']['h1']:+5.1f}/{e['big600_9y']['h2']:+5.1f}  "
              f"dCAGR {r['delta']['all_4y']['cagr']:+5.1f}/{r['delta']['big600_9y']['cagr']:+5.1f}  "
              f"dDD {r['delta']['all_4y']['maxdd']:+5.1f}/{r['delta']['big600_9y']['maxdd']:+5.1f}")
    print("\nships:", out["ship"]["labels"] or "nothing: params stay as they are, the dial becomes a menu")
    print("r15c needed:", out["r15c_needed"])
    print("\nthe dial (menu):")
    for n in ds:
        for m in menu[n]:
            print(f"  {n:10} {m['label']:26} expo {m['expo']:.2f} cagr {m['cagr']:5.1f} dd {m['maxdd']:6.1f} "
                  f"worst {m['worst_dd']:6.1f} wMon {m['worst_month']:6.1f} shp {m['sharpe']:.2f}")


if __name__ == "__main__":
    main()
