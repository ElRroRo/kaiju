"""Hold the new estimator to the old one on real pairs from the store.

Synthetic data would not exercise the cases that matter: short overlaps,
near-singular designs, series that barely clear MIN_OBS.
"""
import os, sys, time, random, math, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kaiju import projections, read

HOR = projections.HORIZONS
LAGS = projections.LAGS + projections.LAG_AUGMENT

def old_profile(x, y):
    betas, ps, ns = [], [], []
    for h in range(HOR + 1):
        resp, rows, _d = projections._design(x, y, h)
        b, p = projections._fit_horizon(resp, rows, h)
        betas.append(b); ps.append(p); ns.append(len(resp))
    return betas, ps, ns

def main(n_pairs=400, seed=3):
    from kaiju import fastols
    rng = random.Random(seed)
    cat = read.catalog(limit=200000)
    ids = [c["series_id"] for c in cat if (c.get("freq") or "") == "M"]
    rng.shuffle(ids)
    panel = read.panel_as_of(ids[:900], dt.date.today(), max_points=100000)
    have = [s for s, v in panel.items() if v and len(v) >= 200]
    print("usable monthly series: %d" % len(have))

    worst_b = worst_p = worst_ab = 0.0
    worst_ctx = [None]*6
    checked = both_none = 0
    mismatch_none = []
    t_old = t_new = 0.0
    tried = 0
    while checked < n_pairs and tried < n_pairs * 8:
        tried += 1
        a, b = rng.sample(have, 2)
        gx = projections._growth(panel[a]); gy = projections._growth(panel[b])
        if len(set(gx) & set(gy)) < projections.MIN_OBS + HOR + LAGS:
            continue
        t0 = time.perf_counter(); ob, op, on = old_profile(gx, gy); t_old += time.perf_counter() - t0
        t0 = time.perf_counter(); got = fastols.profile(gx, gy, HOR, LAGS); t_new += time.perf_counter() - t0
        if got is None:
            mismatch_none.append((a, b, "new returned None")); continue
        nb, np_, nn = got
        if on != nn:
            mismatch_none.append((a, b, "n differs %r %r" % (on[:3], nn[:3]))); continue
        for h in range(HOR + 1):
            if (ob[h] is None) != (nb[h] is None):
                mismatch_none.append((a, b, "h=%d None differs old=%r new=%r" % (h, ob[h], nb[h])))
                continue
            if ob[h] is None:
                both_none += 1; continue
            db = abs(nb[h] - ob[h]) / max(abs(ob[h]), 1e-12)
            dp = abs(np_[h] - op[h]) / max(abs(op[h]), 1e-12)
            if db > worst_b:
                worst_b = db
                worst_ctx[:] = [a, b, h, ob[h], nb[h], abs(nb[h]-ob[h])]
            worst_p = max(worst_p, dp)
            worst_ab = max(worst_ab, abs(nb[h] - ob[h]))
        checked += 1
    print("pairs compared      : %d  (tried %d)" % (checked, tried))
    print("horizons both None  : %d" % both_none)
    print("worst rel diff beta : %.3e" % worst_b)
    print("   at pair %s h=%s old=%.6g new=%.6g abs=%.3e" % (worst_ctx[0:2], worst_ctx[2], worst_ctx[3] or 0, worst_ctx[4] or 0, worst_ctx[5] or 0))
    print("worst ABS diff beta : %.3e   (gate 1e-11)" % worst_ab)
    print("worst rel diff p    : %.3e   (gate 1e-10)" % worst_p)
    print("None/shape mismatches: %d" % len(mismatch_none))
    for m in mismatch_none[:5]: print("   ", m)
    print()
    print("old %.2f s | new %.2f s | speedup %.1fx" % (t_old, t_new, t_old / max(t_new, 1e-9)))
    ok = worst_ab < 1e-11 and worst_p < 1e-10 and not mismatch_none
    print("\n%s" % ("PASS - agrees to 1e-10" if ok else "FAIL"))
    return 0 if ok else 1

if __name__ == "__main__":
    raise SystemExit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 400))
