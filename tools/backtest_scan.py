"""Replay the ranker across the past and score what it surfaced.

The README says rewind "is the only way a backtest of the anomaly ranker can be
honest", and then there was no backtest. This is it.

**Why this is a batch stage and not a route.** A cold scan is about fifty
seconds and every distinct `as_of` is a cache miss, so replaying two years
daily is roughly ten hours. At weekly rewind points it is about 104 scans -
call it ninety minutes - which is a stage the Sunday refit can carry and a web
request never could.

**What honest means here.** `anomaly.scan` is pure in `(store, as_of)` by
a design decision, so replaying it at a past date re-runs the whole ranking on
what was knowable that morning rather than filtering today's answer. That
property is the entire reason this is worth running; if any family ever starts
consulting the wall clock, every number below silently becomes a lie.

**What is scored.** For each tile the ranker surfaced on a past date, whether
the series went on to move unusually in the periods that followed. The base
rate is known by construction - the own-history yardstick's p-value is
empirical, so a threshold of 0.10 means "in the most extreme tenth of this
series' own history" - which gives a null to compare against instead of a
number floating free.

**What is deliberately NOT scored.** Whether a finding made money, whether it
was "important", or anything else needing a judgement the store does not hold.
Those live in `kaiju/verdict.py`, where a human writes them down, and this
reports them alongside rather than inventing them.

    python tools/backtest_scan.py                    # 104 weekly points
    python tools/backtest_scan.py --weeks 26         # shorter
    python tools/backtest_scan.py --step 28          # monthly instead

Pure ASCII by project convention.
"""

import argparse
import datetime as _dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import anomaly, read, transform, verdict  # noqa: E402

# How far after a tile to look for the move it was supposed to precede.
HORIZON = 3
# What counts as the series having moved unusually afterwards: the same
# empirical threshold the scan itself uses, so the null is known.
HIT_P = 0.10
OUT = os.path.join(os.environ.get("KAIJU_DATA", os.path.expanduser(os.path.join("~", "kaiju-data"))),
                   "backtest.json")


def _empirical_rank(values, freq, unit):
    """Where the last change sits in its own history, as a share.

    The same question `_robust_z` asks, and deliberately the same answer: how
    often has this series moved at least this much before.
    """
    changes = transform.transform(values, freq, unit)
    if len(changes) < 24:
        return None
    hist, last = changes[:-1], changes[-1]
    med = sorted(hist)[len(hist) // 2]
    dev = abs(last - med)
    at_least = sum(1 for h in hist if abs(h - med) >= dev)
    return (1.0 + at_least) / (1.0 + len(hist))


def _followed_through(sid, as_of, cat, outcomes, horizon=HORIZON):
    """Did this series move unusually in the periods after `as_of`?

    Read at today's vintage on purpose: the question is what actually happened
    next, and the answer is allowed to use information that arrived later. It
    is the *ranking* that must be vintage-correct, not the outcome it is being
    scored against.

    `outcomes` is today's panel for the whole catalogue, fetched once by the
    caller. Querying per tile instead cost sixty round trips per rewind point -
    six thousand over a full run - to re-read a panel that never changes
    between points.
    """
    meta = cat.get(sid)
    if not meta:
        return None
    obs = outcomes.get(sid) or {}
    after = sorted(d for d in obs if d > as_of)
    if not after:
        return None
    best = None
    for cut in after[:horizon]:
        upto = sorted(d for d in obs if d <= cut)
        if len(upto) < 25:
            continue
        p = _empirical_rank([obs[d] for d in upto], meta.get("freq"),
                            meta.get("unit"))
        if p is not None and (best is None or p < best):
            best = p
    return best


def run(weeks=104, step=7, q=0.10, limit=60, verbose=True):
    today = _dt.date.today()
    points = [today - _dt.timedelta(days=step * (i + 1)) for i in range(weeks)]
    points.reverse()

    cat = {c["series_id"]: c for c in read.catalog(limit=100000)}
    judged = verdict.latest()
    # Today's panel once, not once per tile per point. The outcome side of the
    # test does not move as the rewind point moves.
    if verbose:
        print("reading outcome panel for %d series..." % len(cat), flush=True)
    outcomes = read.panel_as_of(sorted(cat), _dt.date.today())

    rows, started = [], time.time()
    for i, as_of in enumerate(points, start=1):
        t0 = time.time()
        try:
            scan = anomaly.scan(as_of=as_of, q=q, limit=limit)
        except Exception as e:
            rows.append({"as_of": as_of.isoformat(),
                         "error": "%s: %s" % (type(e).__name__, e)})
            continue
        tiles = scan.get("tiles") or []
        hits = tested = 0
        for t in tiles:
            sid = t.get("series_id")
            if sid is None:
                continue
            p = _followed_through(sid, as_of, cat, outcomes)
            if p is None:
                continue
            tested += 1
            if p <= HIT_P:
                hits += 1
        rows.append({
            "as_of": as_of.isoformat(),
            "fdr_significant": scan.get("fdr_significant"),
            "tested": scan.get("tested"),
            "surfaced": len(tiles),
            "scored": tested,
            "followed_through": hits,
            "hit_rate": (hits / float(tested)) if tested else None,
            "families": {n: {"tested": b.get("tested"),
                             "fdr_significant": b.get("fdr_significant")}
                         for n, b in (scan.get("families") or {}).items()},
            "seconds": round(time.time() - t0, 1),
        })
        if verbose:
            r = rows[-1]
            print("%3d/%d  %s  surfaced %3d  scored %3d  followed %3d  "
                  "rate %s  %.0fs"
                  % (i, len(points), r["as_of"], r["surfaced"], r["scored"],
                     r["followed_through"],
                     ("%.2f" % r["hit_rate"]) if r["hit_rate"] is not None
                     else "  - ", r["seconds"]), flush=True)

    scored = [r for r in rows if r.get("hit_rate") is not None]
    n_scored = sum(r["scored"] for r in scored)
    overall = (sum(r["followed_through"] for r in scored)
               / float(n_scored)) if n_scored else None
    # A tile surfaced last week has almost no "after" to be scored against, so
    # a short run scores a handful of tiles and reports a lift built on noise.
    # Say so on the result rather than letting the number travel alone.
    enough = n_scored >= 200
    out = {
        "generated_on": today.isoformat(),
        "points": len(rows),
        "step_days": step,
        "horizon_periods": HORIZON,
        "hit_threshold": HIT_P,
        "base_rate": HIT_P,
        "overall_hit_rate": overall,
        "lift": (overall / HIT_P) if overall else None,
        "tiles_scored": n_scored,
        "enough_to_read": enough,
        "enough_note": (
            None if enough else
            "only %d tiles could be scored, which is far too few to read a "
            "lift from - a tile surfaced recently has almost no history after "
            "it to be judged against, so a short run scores almost nothing. "
            "Run more points, further back, before believing this number"
            % n_scored),
        "verdicts_recorded": len(judged),
        "rows": rows,
        "reading": (
            "`base_rate` is what the threshold means by construction: an "
            "empirical p of 0.10 is the most extreme tenth of a series' own "
            "history, so a ranker with no skill scores 0.10. `lift` above 1 "
            "means the tiles it surfaced were followed by unusual moves more "
            "often than chance. It is NOT a claim that those moves were "
            "profitable, foreseeable or important - only that something "
            "happened next"),
        "caveat": (
            "one horizon, one threshold and one definition of a hit. This "
            "measures whether the ranker points at series that keep moving, "
            "which is a necessary property and not a sufficient one. Human "
            "verdicts in kaiju/verdict.py are the other half and there are "
            "%d of them" % len(judged)),
        "elapsed_seconds": round(time.time() - started, 1),
    }
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--weeks", type=int, default=104,
                    help="how many rewind points (default 104)")
    ap.add_argument("--step", type=int, default=7,
                    help="days between points (default 7)")
    ap.add_argument("--q", type=float, default=0.10)
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    out = run(weeks=a.weeks, step=a.step, q=a.q, limit=a.limit)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print("\npoints           : %d" % out["points"])
    print("overall hit rate : %s" % (
        "%.3f" % out["overall_hit_rate"] if out["overall_hit_rate"] else "n/a"))
    print("base rate        : %.3f" % out["base_rate"])
    print("lift             : %s" % (
        "%.2fx" % out["lift"] if out["lift"] else "n/a"))
    print("tiles scored     : %d%s" % (
        out["tiles_scored"], "" if out["enough_to_read"] else "  <- TOO FEW"))
    if out["enough_note"]:
        print("                   %s" % out["enough_note"])
    print("human verdicts   : %d" % out["verdicts_recorded"])
    print("elapsed          : %.0fs" % out["elapsed_seconds"])
    print("written          : %s" % a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
