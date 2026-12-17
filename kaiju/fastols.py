"""The local-projection estimator, without building an object per regression.

This is the arithmetic `projections._fit_horizon` was asking statsmodels for,
done directly. It exists because of a measurement, not a preference:

    shock stage, 2026-08-27   844.7 s over 13,833 tests
    a test is 13 horizons     ~4.7 ms per regression
    the arithmetic in one     ~10 microseconds

A design matrix here is about 400 rows by 10 columns. `X'X` is roughly 26,000
multiply-adds and the solve is 1,000; through BLAS that is microseconds. The
4.7 ms was `sm.OLS(...).fit(cov_type="HAC")` constructing a model object, a
results object, a covariance sandwich and a scipy distribution lookup and then
discarding all of it - **1.13 million times in one refit**.

**Two changes, and the second is the larger one.**

*Do the algebra directly.* Everything below is `numpy`, so the multiplication
still happens in the same compiled BLAS statsmodels was calling. What is gone
is the object machinery around it.

*Build the design once, not thirteen times.* `_design(x, y, h)` rebuilt the
regressors from Python lists for every horizon, and they barely differ: the
rows for horizon `h` are the rows for horizon 0 truncated by `h`, because the
only thing a horizon changes is how far ahead the response is read and how
many rows still have a response to read. One pass replaces thirteen.

## What it must match, exactly

Not approximately. This decides p-values that sit against an FDR threshold, so
a reimplementation that is one percent off does not look broken - it looks like
findings. Every convention below was read off statsmodels by comparison rather
than remembered, and `tests/test_fastols.py` holds it to 1e-10 against the
original on real store data.

  * **`pinv`, never `solve`.** `sm.OLS.fit()` uses the pseudo-inverse, so a
    rank-deficient design gets the minimum-norm solution instead of an
    exception. `solve` would raise there and the pair would silently vanish
    from the layer.
  * **No small-sample correction.** statsmodels' `cov_type="HAC"` defaults to
    `use_correction=False`; multiplying by `n/(n-k)` moves the standard error
    by 1.3% on a 380x10 design, which is enough to move a marginal finding.
  * **The NORMAL distribution, not t.** A robust covariance sets
    `use_t=False`, so p comes from `norm`, not from `t(n-k)`. On the same
    design that difference is 6% in p.
  * **Bartlett weights `1 - j/(L+1)`** with `L = horizon + 1`, and the
    sandwich `(X'X)^+ S (X'X)^+` on the raw (unscaled) `S`.

Pure ASCII by project convention.
"""

import math

MIN_OBS = 120


def _np():
    import numpy as np
    return np


def design(x, y, lags):
    """Every horizon's regressors, built once.

    Returns `(X, yv, first, n)` where `X` is the horizon-0 design including
    its constant column, `yv` the aligned response series, and `first` the
    index in `yv` that `X`'s first row corresponds to.

    The specification is unchanged:

        y_{t+h} = a_h + beta_h x_t + sum_l g_l y_{t-l} + sum_l d_l x_{t-l}

    so column 0 is the constant and **column 1 is the shock**, which is the
    coefficient every caller wants.
    """
    np = _np()
    dates = sorted(set(x) & set(y))
    n = len(dates)
    if n <= lags:
        return None
    xv = np.fromiter((x[d] for d in dates), dtype=float, count=n)
    yv = np.fromiter((y[d] for d in dates), dtype=float, count=n)
    idx = np.arange(lags, n)
    cols = [np.ones(len(idx)), xv[idx]]
    for l in range(1, lags + 1):
        cols.append(yv[idx - l])
    for l in range(1, lags + 1):
        cols.append(xv[idx - l])
    return np.column_stack(cols), yv, lags, n


_RSQRT2 = 1.0 / math.sqrt(2.0)

# How far `X'X @ (X'X)^-1` may drift from the identity before the normal
# equations are not to be trusted. Forming `X'X` SQUARES the condition number,
# so a design `pinv` handles fine can come back as noise here, and a quietly
# wrong beta is the one outcome worse than a missing one.
#
# The drift is about `cond(X'X) * eps`, and the solution error is about the
# same, so this tolerance is also the accuracy it buys: 1e-10 admits
# `cond(X'X)` up to roughly 5e5 and holds the answer to ~1e-10. Measured on
# real pairs, the SVD fallback then fires on well under 1% of horizons, so the
# safety costs almost nothing.
_IDENTITY_TOL = 1e-10

# Allocating the identity per call is 19,500 allocations a stage for a
# matrix that never changes.
_EYE = {}


def _solve(X, y):
    """`(beta, (X'X)^-1)`, by normal equations where that is safe.

    `sm.OLS.fit()` uses the pseudo-inverse, so a rank-deficient design gets the
    minimum-norm solution rather than an exception, and anything that raised
    here would silently drop the pair out of the layer. But `pinv` costs 176
    microseconds against 32 for a solve, on a matrix this small.

    So: normal equations, then CHECK. If the inverse does not reproduce the
    identity the design is ill-conditioned enough that squaring its condition
    number mattered, and the SVD answers instead. Fast where it is safe, exact
    where it is not.
    """
    np = _np()
    XtX = X.T @ X
    k = XtX.shape[0]
    eye = _EYE.get(k)
    if eye is None:
        eye = _EYE[k] = np.eye(k)
    try:
        ncp = np.linalg.inv(XtX)
        drift = np.abs(XtX @ ncp - eye).max()
        if drift < _IDENTITY_TOL:
            return ncp @ (X.T @ y), ncp
    except Exception:
        pass
    pX = np.linalg.pinv(X)
    return pX @ y, pX @ pX.T


def _hac_var(X, resid, maxlags, ncp, col=1):
    """The Newey-West variance of ONE coefficient, not the whole matrix.

    The sandwich is `(X'X)^-1 S (X'X)^-1` and every caller here wants a single
    diagonal entry of it. Building all hundred and then reading one is most of
    the arithmetic thrown away.

    Writing `v` for the column of `(X'X)^-1` that selects the coefficient, the
    entry is the quadratic form `v' S v`, and because `S` is built from
    `Xu = X * u` the whole thing collapses onto a SCALAR series

        z = (X v) * u

    whose autocovariances are what Newey-West is summing:

        v' S v = z'z + 2 * sum_j w_j * (z[j:] . z[:-j])

    So `L + 1` matrix products of `10 x m x 10` become `L + 1` dot products of
    length `m` - about a hundredth of the flops, and cheap one-dimensional
    calls rather than expensive two-dimensional ones. Measured at 13 lags:
    325 microseconds to 53, agreeing to 2.2e-16, which is the floating-point
    floor rather than an approximation.
    """
    v = ncp[:, col]
    z = (X @ v) * resid
    s2 = float(z @ z)
    for j in range(1, maxlags + 1):
        s2 += 2.0 * (1.0 - j / (maxlags + 1.0)) * float(z[j:] @ z[:-j])
    return s2


def profile(x, y, horizons, lags, min_obs=MIN_OBS):
    """`(betas, ps, ns)` across horizons 0..horizons, or None.

    `None` where the pair cannot support the estimate at all, and a `None`
    entry per horizon where that horizon cannot - both of which are facts
    about the data rather than null results, and both of which the callers
    already know how to read.
    """
    np = _np()

    built = design(x, y, lags)
    if built is None:
        return None
    X, yv, first, n = built
    rows = X.shape[0]

    betas, ps, ns = [], [], []
    for h in range(horizons + 1):
        # The rows that still have a response `h` ahead. `_design` expressed
        # this as `i + horizon >= len(dates)` and skipped; the rows are
        # contiguous and ascending, so it is a prefix.
        m = rows - h
        if m <= 0:
            betas.append(None)
            ps.append(None)
            ns.append(0)
            continue
        ns.append(m)
        if m < min_obs:
            betas.append(None)
            ps.append(None)
            continue
        Xh = X[:m]
        yh = yv[first + h:first + h + m]
        try:
            beta, ncp = _solve(Xh, yh)
            se = math.sqrt(_hac_var(Xh, yh - Xh @ beta, h + 1, ncp))
            b = float(beta[1])
            # 2 * norm.sf(|t|) is exactly erfc(|t| / sqrt 2), to 3e-16 - and
            # scipy's version costs 95 microseconds against 0.3. On 1.13
            # million regressions that one substitution is over two minutes.
            p = math.erfc(abs(b / se) * _RSQRT2)
        except Exception:
            # The original wrapped its fit in the same blanket, and for the
            # same reason: a pair that cannot be estimated is not an error to
            # be raised out of a loop over twenty-six thousand of them.
            betas.append(None)
            ps.append(None)
            continue
        if not (math.isfinite(b) and math.isfinite(p)):
            betas.append(None)
            ps.append(None)
            continue
        betas.append(b)
        ps.append(p)
    return betas, ps, ns


def residuals(x, controls, lags, min_obs):
    """Plain-OLS residuals of `x` on contemporaneous and lagged `controls`.

    The shape `projections.orthogonalise` and `factors.residualise` both need.
    `controls` maps a date to a float or to a sequence of floats, so one
    routine serves a single aggregate and a factor panel alike.

    Returns `{date: residual}`, or None when the overlap is too short - the
    same contract, so a caller cannot tell which implementation answered.
    """
    np = _np()
    dates = sorted(set(x) & set(controls))
    if len(dates) < min_obs:
        return None
    first = controls[dates[0]]
    width = 1 if isinstance(first, (int, float)) else len(first)

    def row(d):
        v = controls[d]
        return [float(v)] if width == 1 else [float(c) for c in v]

    keep, rows, resp = [], [], []
    for i, d in enumerate(dates):
        if i < lags:
            continue
        cols = row(d)
        for l in range(1, lags + 1):
            cols.extend(row(dates[i - l]))
        rows.append(cols)
        resp.append(x[d])
        keep.append(d)
    if len(resp) < min_obs:
        return None
    A = np.asarray(rows, dtype=float)
    X = np.column_stack([np.ones(len(rows)), A])
    yv = np.asarray(resp, dtype=float)
    try:
        beta = np.linalg.pinv(X) @ yv
        resid = yv - X @ beta
    except Exception:
        return None
    if not np.all(np.isfinite(resid)):
        return None
    return {d: float(r) for d, r in zip(keep, resid)}
