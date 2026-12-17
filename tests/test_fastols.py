"""Hold the fast estimator to statsmodels, because p-values decide findings.

`kaiju/fastols.py` replaced `sm.OLS(...).fit(cov_type="HAC")` in the hot path.
That call is the reference and stays in `projections._fit_horizon` for exactly
this reason: a reimplementation that is one percent off does not look broken,
it looks like findings, right where the FDR threshold decides.

**The gates are asymmetric, on purpose.**

`p` keeps a tight RELATIVE gate, because a p-value is compared against q and
against other p-values, so what matters is its proportion.

`beta` is gated on ABSOLUTE difference. A relative gate divides by the
coefficient, and coefficients here are legitimately tiny - a real pair in the
store has beta = -0.000212, where an absolute agreement of 9.7e-14 reads as a
relative error of 4.6e-10 and fails a naive check. That is the metric being
wrong, not the arithmetic: the coefficient's own standard error is a thousand
times larger than the disagreement.

The conventions below were read off statsmodels by comparison rather than
remembered, and each one moves a real answer:

    use_correction=False    n/(n-k) shifts the standard error by 1.3%
    use_t=False             t(n-k) instead of normal shifts p by 6%
    pinv, not solve         a rank-deficient design must not raise

    python -m pytest tests/test_fastols.py -q
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import fastols, projections                           # noqa: E402

LAGS = projections.LAGS + projections.LAG_AUGMENT
HOR = projections.HORIZONS
ATOL_BETA = 1e-11
RTOL_P = 1e-10


def _reference(x, y, horizons=HOR):
    """What `profile_for` did before: statsmodels, one fit per horizon."""
    betas, ps, ns = [], [], []
    for h in range(horizons + 1):
        resp, rows, _d = projections._design(x, y, h)
        b, p = projections._fit_horizon(resp, rows, h)
        betas.append(b)
        ps.append(p)
        ns.append(len(resp))
    return betas, ps, ns


def _pair(seed, n=420, beta=0.4, lag=3):
    """A persistent pair with a planted response, which is the shape the
    estimator actually meets - white noise would not exercise the HAC."""
    import datetime as dt
    import random
    rng = random.Random(seed)
    x, y = [], []
    xv = yv = 0.0
    for i in range(n):
        xv = 0.6 * xv + rng.gauss(0, 1)
        yv = 0.5 * yv + (beta * x[i - lag] if i >= lag else 0.0) + rng.gauss(0, 1)
        x.append(xv)
        y.append(yv)
    d0 = dt.date(1980, 1, 1)
    dates = [dt.date(d0.year + (i // 12), (i % 12) + 1, 1) for i in range(n)]
    return dict(zip(dates, x)), dict(zip(dates, y))


def _agree(a, b):
    ob, op, on = a
    nb, np_, nn = b
    assert on == nn, (on[:4], nn[:4])
    worst_b = worst_p = 0.0
    compared = 0
    for h in range(len(ob)):
        assert (ob[h] is None) == (nb[h] is None), (h, ob[h], nb[h])
        if ob[h] is None:
            continue
        compared += 1
        worst_b = max(worst_b, abs(nb[h] - ob[h]))
        worst_p = max(worst_p, abs(np_[h] - op[h]) / max(abs(op[h]), 1e-300))
    return worst_b, worst_p, compared


def test_it_matches_statsmodels_on_a_planted_response():
    x, y = _pair(11)
    wb, wp, n = _agree(_reference(x, y), fastols.profile(x, y, HOR, LAGS))
    assert n > 10, n
    assert wb < ATOL_BETA, wb
    assert wp < RTOL_P, wp


def test_it_matches_across_many_seeds():
    """One pair could agree by luck; a spread of persistence cannot."""
    worst_b = worst_p = 0.0
    for seed in range(12):
        x, y = _pair(seed, beta=0.1 * (seed % 5))
        wb, wp, _n = _agree(_reference(x, y), fastols.profile(x, y, HOR, LAGS))
        worst_b = max(worst_b, wb)
        worst_p = max(worst_p, wp)
    assert worst_b < ATOL_BETA, worst_b
    assert worst_p < RTOL_P, worst_p


def test_the_design_is_the_same_one():
    """`fastols` builds every horizon at once; the reference rebuilt each.
    They must be the same matrix or nothing else here means anything."""
    import numpy as np
    x, y = _pair(3)
    X, yv, first, _n = fastols.design(x, y, LAGS)
    for h in (0, 1, 7, HOR):
        resp, rows, _d = projections._design(x, y, h)
        ref = np.column_stack([np.ones(len(rows)), np.asarray(rows, float)])
        m = X.shape[0] - h
        assert np.abs(X[:m] - ref).max() == 0.0, h
        assert np.abs(yv[first + h:first + h + m]
                      - np.asarray(resp, float)).max() == 0.0, h


def test_the_p_value_shortcut_is_exact():
    """erfc(|t|/sqrt 2) IS 2*norm.sf(|t|), and costs 0.3us against 95."""
    from scipy import stats
    for t in (0.0, 0.5, 1.96, 3.0, 8.0):
        got = math.erfc(abs(t) * fastols._RSQRT2)
        want = 2.0 * float(stats.norm.sf(abs(t)))
        assert abs(got - want) <= 1e-15 + 1e-12 * want, (t, got, want)


def test_a_short_overlap_is_refused_not_estimated():
    x, y = _pair(5, n=60)
    got = fastols.profile(x, y, HOR, LAGS)
    assert got is None or all(b is None for b in got[0]), got


def test_a_singular_design_returns_none_rather_than_raising():
    """A constant series makes the design rank-deficient. The reference
    wrapped its fit in a blanket except for the same reason."""
    import datetime as dt
    dates = [dt.date(1990, (i % 12) + 1, 1) if False else
             dt.date(1990 + i // 12, (i % 12) + 1, 1) for i in range(400)]
    flat = {d: 1.0 for d in dates}
    x, _y = _pair(9)
    x = dict(zip(dates, list(x.values())[:400]))
    got = fastols.profile(x, flat, HOR, LAGS)
    assert got is None or all(p is None or math.isfinite(p) for p in got[1])


def test_residuals_match_the_reference_orthogonalisation():
    """The cold path: `orthogonalise` and `factors.residualise` share a shape."""
    x, agg = _pair(21)
    ref = projections.orthogonalise(x, agg)
    got = fastols.residuals(x, agg, projections.LAGS, projections.MIN_OBS)
    assert (ref is None) == (got is None)
    if ref is None:
        return
    assert set(ref) == set(got)
    worst = max(abs(ref[d] - got[d]) for d in ref)
    assert worst < 1e-11, worst
