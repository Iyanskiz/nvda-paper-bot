"""builds the site into docs/: the dashboard shell, web/<BUILD_ID>/, /classic/, and docs/research/*.json.
called by scanner.py --site and the local preview. never raises: on trouble it prints a warning and leaves old files."""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

WEB_EXT = (".js", ".css")
# every file the shell can load, in load order (the shell drops tags for files that aren't built yet)
JS = ["core", "fx", "charts", "derive", "panels-live", "panels-records", "panel-chain", "panel-canvas", "tabs", "search", "gestures"]
CSS = ["term", "live", "viz"]
MARK = '/*build*/"dev"'
ROW = re.compile(r"^(.+?)\s+cagr\s+(\S+)\s+h1\s+(\S+)\s+h2\s+(\S+)\s+dd\s+(\S+)\s+wDD\s+(\S+)\s+shp\s+(\S+)\s+wMon\s+(\S+)\s+beat\s+(\S+?)%"
                 r"(?:\s+expo\s+(\S+))?(?:.*?\|\s*edge\s+(\S+)\s+h1\s+(\S+)\s+h2\s+(\S+)\s+above\s+(\S+?)%)?")
SECTION = re.compile(r"^== (\w+) \(mean of 20 timings\)")
PAST = {  # r9-r14 only ever show up as a "past rounds" table, with what was different back then
    9: "old oct 20 panels, borrowing allowed, idle cash at 0%, AI judge off",
    10: "old oct 20 panels, borrowing allowed, idle cash at 0%, AI judge off",
    11: "old oct 20 panels, borrowing allowed, idle cash at 0%, AI judge off",
    12: "old oct 20 panels, borrowing allowed, idle cash at 0%, AI judge off",
    13: "old oct 20 panels, borrowing allowed, idle cash at 0%, AI judge off",
    14: "old oct 20 panels, borrowing allowed, idle cash at 0%, AI judge off",
}
MENU_ROWS = [("fixed 0.4", 0.4), ("now", 0.5), ("fixed 0.6", 0.6), ("fixed 0.75", 0.75), ("fixed 1.0 (no borrowing)", 1.0)]


def _warn(msg):
    print(f"site_build: {msg}", file=sys.stderr)


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if v != v or v in (float("inf"), float("-inf")) else v


def _dump(obj, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, allow_nan=False, separators=(",", ":"))
    os.replace(tmp, path)


def web_files(here):
    return sorted(f for f in glob.glob(os.path.join(here, "web", "*")) if f.endswith(WEB_EXT) and os.path.isfile(f))


def build_id(here):
    h = hashlib.sha1()
    for f in web_files(here):
        h.update(os.path.basename(f).encode())
        with open(f, "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()[:8]


def render_index(html, bid, have):
    """the shell with web/ urls pointed at web/<bid>/; tags for files that don't exist yet are dropped"""
    def keep(m):
        name = m.group(2)
        return m.group(0) if name in have else ""
    html = re.sub(r'[ \t]*<(?:script|link)[^>]*?(?:src|href)="web/([^"/]*/)?([\w.-]+\.(?:js|css))"[^>]*>(?:</script>)?\n?', keep, html)
    if bid != "dev":
        html = html.replace('"web/', f'"web/{bid}/').replace('window.ISB_BUILD = "dev"', f'window.ISB_BUILD = "{bid}"')
    return html


def parse_log(path):
    """{"backtests": n, "rows": {dataset: [row, ...]}} from a research log"""
    out = {"file": os.path.basename(path), "backtests": None, "rows": {}}
    sec = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"^(\d+) backtests in", line)
            if m:
                out["backtests"] = int(m.group(1))
                continue
            m = SECTION.match(line)
            if m:
                sec = m.group(1)
                out["rows"].setdefault(sec, [])
                continue
            m = ROW.match(line.rstrip())
            if m and sec:
                g = m.groups()
                row = {"label": g[0].strip(), "cagr": _num(g[1]), "h1": _num(g[2]), "h2": _num(g[3]), "dd": _num(g[4]),
                       "wdd": _num(g[5]), "shp": _num(g[6]), "wmon": _num(g[7]), "beat": _num(g[8])}
                if g[9] is not None:
                    row["expo"] = _num(g[9])
                if g[10] is not None:
                    row.update(edge=_num(g[10]), edge_h1=_num(g[11]), edge_h2=_num(g[12]), above=_num(g[13]))
                out["rows"][sec].append(row)
    return out


def _committed(here, rel):
    try:
        r = subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=here, capture_output=True, timeout=20)
        return r.returncode == 0
    except Exception:
        return False


def _marker(here):
    try:
        with open(os.path.join(here, "research", "live_marker.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def frontier(here):
    """r15f (+ r15c) rows only. no committed r15f.log = no rows and no dial. research/exploratory/** is never read."""
    out = {"built_at": int(time.time()), "rounds": [], "live": None,
           "note": "no confirmation round has run yet, so there's no frontier or risk dial"}
    for name in ("r15f", "r15c"):
        p = os.path.join(here, "research", name + ".log")
        if not os.path.isfile(p):
            continue
        r = parse_log(p)
        r["round"] = name
        out["rounds"].append(r)
        for ds, rows in r["rows"].items():
            print(f"site_build: {name}.log {ds}: {len(rows)} rows")
    if out["rounds"]:
        out["note"] = None
    f_round = next((r for r in out["rounds"] if r["round"] == "r15f"), None)
    if f_round and _committed(here, "research/r15f.log"):
        dial = {}
        for ds, rows in f_round["rows"].items():
            pts = [r for r in rows if re.match(r"^fixed [\d.]+", r["label"]) or r["label"] == "now"]
            dial[ds] = pts
        out["dial"] = dial
    m = _marker(here)
    if m and not str(m.get("file", "")).startswith("exploratory/"):
        out["live"] = m
    return out


def frontier_counts_ok(fr):
    """the smoke step: each section has at least backtests / (sections x 20) rows"""
    ok = True
    for r in fr.get("rounds", []):
        secs = r.get("rows", {})
        if not secs or not r.get("backtests"):
            continue
        need = r["backtests"] // (len(secs) * 20)
        for ds, rows in secs.items():
            if len(rows) < need:
                _warn(f"{r['file']} {ds}: {len(rows)} rows, expected at least {need}")
                ok = False
    return ok


def menu(here):
    """the five fixed rows i picked from. exploratory: the code wasn't committed before the run"""
    p = os.path.join(here, "research", "exploratory", "r15a.log")
    if not os.path.isfile(p):
        return None
    r = parse_log(p)
    m = _marker(here) or {}
    live = m.get("label")
    rows = {}
    for ds, all_rows in r["rows"].items():
        by = {x["label"]: x for x in all_rows}
        drop = ("edge", "edge_h1", "edge_h2", "above")   # vs-"now" deltas from that run, not shown
        rows[ds] = [dict({k: v for k, v in by[lab].items() if k not in drop}, share=share, live=(lab == live),
                         shown=('fixed 0.5 (the old "now")' if lab == "now" else lab))
                    for lab, share in MENU_ROWS if lab in by]
    return {"label": "exploratory backtest, Dec 6 (code not committed first)", "file": "exploratory/r15a.log",
            "backtests": r["backtests"], "live": live, "live_desc": m.get("desc"),
            "now_note": "\"now\" was the old fixed 0.5 setting",
            "basis": "mean of 20 timings, today's stock list (too rosy), AI judge on, T-bill interest counted",
            "rows": rows}


def past_rounds(here):
    out = []
    for n, caveat in PAST.items():
        p = os.path.join(here, "research", f"r{n}.log")
        if not os.path.isfile(p):
            continue
        r = parse_log(p)
        out.append({"round": n, "file": r["file"], "backtests": r["backtests"], "caveat": caveat, "rows": r["rows"]})
    return {"rounds": out}


def judge(here):
    p = os.path.join(here, "research", "judge_rebuild.log")
    if not os.path.isfile(p):
        return None
    out, sec = {"source": "research/judge_rebuild.log", "what": "walk-forward test of the AI judge (a weak return model)",
                "datasets": {}}, None
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"^== (\w+) / (\S+)", line)
            if m:
                sec = out["datasets"].setdefault(m.group(1), {"src": m.group(2), "rows": []})
                continue
            m = re.match(r"^judge: (\d+) walk-forward fits, ready from (\S+)", line)
            if m and sec is not None:
                sec.update(fits=int(m.group(1)), ready=m.group(2))
                continue
            m = re.match(r"^\s+(.+?)\s+top-7 next-month avg ([+-][\d.]+)%\s+rank correlation ([+-][\d.]+)\s+\((\d+) test days\)", line)
            if m and sec is not None:
                sec["rows"].append({"label": m.group(1).strip(), "top7_month": _num(m.group(2)),
                                    "rank_corr": _num(m.group(3)), "days": int(m.group(4))})
    return out


def _copy_web(here, docs, bid):
    dst = os.path.join(docs, "web", bid)
    os.makedirs(dst, exist_ok=True)
    names = []
    for f in web_files(here):
        with open(f, encoding="utf-8") as fh:
            txt = fh.read()
        with open(os.path.join(dst, os.path.basename(f)), "w", encoding="utf-8", newline="") as fh:
            fh.write(txt.replace(MARK, f'/*build*/"{bid}"', 1))
        names.append(os.path.basename(f))
    _dump({"id": bid, "files": names}, os.path.join(docs, "web", "current.json"))
    # keep this build plus the previous one (site.yml carries the live one in), drop older ones
    keep = {bid}
    prev = os.environ.get("ISB_PREV_BUILD")
    if prev:
        keep.add(prev)
    for d in glob.glob(os.path.join(docs, "web", "*")):
        if os.path.isdir(d) and os.path.basename(d) not in keep and re.fullmatch(r"[0-9a-f]{8}", os.path.basename(d)):
            shutil.rmtree(d, ignore_errors=True)
    return names


def copy_site(docs: str, here: str) -> None:
    """only from scanner.py --site and the local preview. never inside a ci tick."""
    try:
        os.makedirs(docs, exist_ok=True)
        bid = build_id(here)
        names = _copy_web(here, docs, bid)
        with open(os.path.join(here, "dashboard.html"), encoding="utf-8") as f:
            shell = f.read()
        tmp = os.path.join(docs, "index.html.tmp")
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(render_index(shell, bid, set(names)))
        os.replace(tmp, os.path.join(docs, "index.html"))
        os.makedirs(os.path.join(docs, "classic"), exist_ok=True)
        if os.path.isfile(os.path.join(here, "classic.html")):
            shutil.copy(os.path.join(here, "classic.html"), os.path.join(docs, "classic", "index.html"))
        for name in ("icon-180.png", "icon-512.png", "manifest.json"):
            if os.path.isfile(os.path.join(here, name)):
                shutil.copy(os.path.join(here, name), os.path.join(docs, name))
        print(f"site_build: web/{bid}/ with {len(names)} files")
    except Exception as e:
        _warn(f"site files not rebuilt ({e!r}); the old ones stay")
    try:
        rd = os.path.join(docs, "research")
        os.makedirs(rd, exist_ok=True)
        fr = frontier(here)
        _dump(fr, os.path.join(rd, "frontier.json"))
        frontier_counts_ok(fr)
        _dump(past_rounds(here), os.path.join(rd, "past_rounds.json"))
        for name, fn in (("menu.json", menu), ("judge.json", judge)):
            obj = fn(here)
            if obj is not None:
                _dump(obj, os.path.join(rd, name))
        for name in ("crypto_backtest.json", "sleeve_backtest.json", "sleeve_decision.json"):
            src = os.path.join(here, "research", name)
            if os.path.isfile(src):
                with open(src, encoding="utf-8") as f:
                    obj = json.load(f)
                _dump(obj, os.path.join(rd, name))
        print(f"site_build: research files in {rd}")
    except Exception as e:
        _warn(f"research files not rebuilt ({e!r}); the old ones stay")


def smoke(docs, here):
    """the ci smoke check. returns a list of problems (empty = ok)"""
    bad = []
    try:
        cur = json.load(open(os.path.join(docs, "web", "current.json"), encoding="utf-8"))
        if not os.path.isfile(os.path.join(docs, "web", cur["id"], "core.js")):
            bad.append("web/<id>/core.js missing")
        if f'web/{cur["id"]}/core.js' not in open(os.path.join(docs, "index.html"), encoding="utf-8").read():
            bad.append("index.html doesn't load web/<id>/core.js")
    except Exception as e:
        bad.append(f"current.json: {e!r}")
    if not os.path.isfile(os.path.join(docs, "classic", "index.html")):
        bad.append("classic/index.html missing")
    try:
        if not frontier_counts_ok(json.load(open(os.path.join(docs, "research", "frontier.json"), encoding="utf-8"))):
            bad.append("frontier row counts")
    except Exception as e:
        bad.append(f"frontier.json: {e!r}")
    return bad


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    docs = os.path.join(here, "docs")
    if "--smoke" in sys.argv:
        problems = smoke(docs, here)
        print("\n".join(problems) or "smoke ok")
        sys.exit(1 if problems else 0)
    copy_site(docs, here)
