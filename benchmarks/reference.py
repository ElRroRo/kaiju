"""Freeze, and later check, known-good Kaiju outputs at a fixed rewind date.

    python benchmarks/reference.py --freeze     write benchmarks/reference/
    python benchmarks/reference.py              check today's code against it

The v1.0 rebuild must reproduce what the debugged v0.5.0 computes. A rewind
date is the right anchor because the store is bitemporal: what was knowable on
2026-10-15 does not change when tomorrow's data arrives, with one honest
exception - the flat (vintage-less) layer can still gain rows dated on or
before the anchor when a source posts late. So:

- EXACT where the store guarantees it: propagation paths (edges as they
  stood), nowcast factors (revising Eurostat inputs, deterministic EM), the
  scan's family structure (which families exist, each with its own verdict).
- TOLERANT where late flat rows can move it: the scan's tested/surviving
  counts and the overlap of its top tiles.
- Timings are recorded from the freezing run and checked at 3x, because a
  rebuild that is three times slower is a regression worth seeing.

Reads the store only; never writes it. Pure ASCII by project convention.
"""

import datetime as _dt
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import anomaly, nowcast, ontology, propagate  # noqa: E402

AS_OF = _dt.date(2026, 10, 15)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reference")
PATH = os.path.join(OUT, "reference-%s.json" % AS_OF.isoformat())
SEEDS = ["country:DEU", "country:JPN", "indicator:USA.labour"]
NOWCAST = ["DEU", "FRA", "ITA"]
TOP = 20

TOL = {
    "scan_tested_rel": 0.01,       # +-1% series tested
    "family_tested_rel": 0.05,     # +-5% per family
    "surviving_abs": 3,            # or +-10%, whichever is larger
    "surviving_rel": 0.10,
    "top_overlap": 0.70,           # share of the top tiles that must recur
    "nowcast_abs": 1e-6,
    "timing_factor": 3.0,
}


def _scan():
    t0 = time.time()
    d = anomaly.scan(as_of=AS_OF, limit=60)
    secs = time.time() - t0
    fam = {k: {"tested": v.get("tested"), "surviving": v.get("surviving"),
               "fdr_significant": v.get("fdr_significant")}
           for k, v in (d.get("families") or {}).items()}
    return {"tested": d.get("tested"), "surviving": d.get("surviving"),
            "fdr_significant": d.get("fdr_significant"),
            "families": fam,
            "top": [t.get("series_id") for t in (d.get("tiles") or [])[:TOP]],
            "coverage_said": (d.get("coverage") or {}).get("said")}, secs


def _paths():
    con = ontology.connect()
    try:
        out = {}
        for seed in SEEDS:
            ps = propagate.paths_from(con, [seed], max_depth=2, max_paths=200,
                                      as_of=AS_OF.isoformat())
            out[seed] = sorted({p.get("to") or (p.get("hops") or [{}])[-1]
                                .get("to") for p in ps} - {None})
        return out
    finally:
        con.close()


def _nowcasts():
    out = {}
    for geo in NOWCAST:
        f = nowcast.factor_for(geo, as_of=AS_OF)
        out[geo] = {"latest": f.get("latest"), "n_indicators":
                    f.get("n_indicators"), "window_to": f.get("window_to")}
    return out


def _cold_start():
    """Seconds from an empty port to /api/health answering, if measurable."""
    try:
        t0 = time.time()
        urllib.request.urlopen("http://127.0.0.1:8791/api/health", timeout=5)
        return {"warm_health_s": round(time.time() - t0, 3)}
    except Exception as e:
        return {"warm_health_s": None, "why": str(e)[:120]}


def build():
    scan, scan_s = _scan()
    t0 = time.time()
    paths = _paths()
    paths_s = time.time() - t0
    t0 = time.time()
    now = _nowcasts()
    now_s = time.time() - t0
    return {
        "as_of": AS_OF.isoformat(),
        "frozen_on": _dt.date.today().isoformat(),
        "code": os.popen("git -C %s rev-parse --short HEAD"
                         % os.path.dirname(OUT)).read().strip(),
        "scan": scan, "paths": paths, "nowcasts": now,
        "timings_s": {"scan": round(scan_s, 1), "paths": round(paths_s, 1),
                      "nowcasts": round(now_s, 1), **_cold_start()},
        "tolerances": TOL,
    }


def _rel(a, b):
    return abs(a - b) / max(1.0, abs(b))


def check(ref, cur):
    fails = []

    def want(ok, what):
        print("  %s  %s" % ("ok  " if ok else "FAIL", what))
        if not ok:
            fails.append(what)

    rs, cs = ref["scan"], cur["scan"]
    want(_rel(cs["tested"], rs["tested"]) <= TOL["scan_tested_rel"],
         "scan tested %s vs %s" % (cs["tested"], rs["tested"]))
    lim = max(TOL["surviving_abs"], TOL["surviving_rel"] * rs["surviving"])
    want(abs(cs["surviving"] - rs["surviving"]) <= lim,
         "scan surviving %s vs %s" % (cs["surviving"], rs["surviving"]))
    want(cs["fdr_significant"] == rs["fdr_significant"],
         "scan fdr_significant %s" % cs["fdr_significant"])
    want(sorted(cs["families"]) == sorted(rs["families"]),
         "the same scan families exist")
    for k, v in rs["families"].items():
        c = cs["families"].get(k) or {}
        want(c.get("tested") is not None and
             _rel(c["tested"], v["tested"]) <= TOL["family_tested_rel"],
             "family %s tested %s vs %s" % (k, c.get("tested"), v["tested"]))
    top = set(rs["top"])
    overlap = len(top & set(cs["top"])) / float(len(top) or 1)
    want(overlap >= TOL["top_overlap"],
         "top-%d tiles overlap %.0f%%" % (TOP, 100 * overlap))
    for seed, targets in ref["paths"].items():
        want(cur["paths"].get(seed) == targets,
             "paths from %s: %d targets, exact" % (seed, len(targets)))
    for geo, v in ref["nowcasts"].items():
        c = cur["nowcasts"].get(geo) or {}
        rv, cv = v.get("latest") or {}, c.get("latest") or {}
        same = (rv.get("ref_date") == cv.get("ref_date") and
                (rv.get("value") is None) == (cv.get("value") is None) and
                (rv.get("value") is None or
                 abs(cv["value"] - rv["value"]) <= TOL["nowcast_abs"]))
        want(same, "nowcast %s latest %s %s vs %s %s"
             % (geo, cv.get("ref_date"), cv.get("value"),
                rv.get("ref_date"), rv.get("value")))
    for k in ("scan", "paths", "nowcasts"):
        r, c = ref["timings_s"][k], cur["timings_s"][k]
        want(c <= TOL["timing_factor"] * max(r, 1.0),
             "%s took %.1fs (reference %.1fs)" % (k, c, r))
    return fails


def main(argv):
    cur = build()
    if "--freeze" in argv:
        os.makedirs(OUT, exist_ok=True)
        with open(PATH, "w", encoding="utf-8") as f:
            json.dump(cur, f, indent=1, default=str)
        print("froze %s (code %s)" % (PATH, cur["code"]))
        print(json.dumps({k: cur[k] for k in ("timings_s",)}, default=str))
        return 0
    with open(PATH, encoding="utf-8") as f:
        ref = json.load(f)
    print("checking against %s (frozen %s on code %s)"
          % (os.path.basename(PATH), ref["frozen_on"], ref["code"]))
    fails = check(ref, cur)
    print("\n%s" % ("PASS" if not fails else "%d FAILED" % len(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
