"""The common cycle, so a co-movement is not mistaken for a transmission.

**This is the step without which the whole macro layer is noise**, and the
project has already proved it once. `projections.orthogonalise` records what
happened when a response was estimated without it: "peak responses of +2.5 on
technical coefficients near 0.05 - fifty times too large to be transmission -
and almost every profile peaking at horizon 0, which is the signature of a
common shock rather than something travelling along a supply chain."

That fix was written for one case and hardcoded to it. The thing removed was a
country's **total manufacturing** growth, read off the `geo.C` sector node,
which exists for a handful of European economies and is meaningless for a price
index, a policy rate, an exchange rate or a claims count. `candidate_edges`
consequently skips any edge whose country has no such aggregate, and no macro
pair could ever be identified at all.

**What replaces it.** Static principal components of the broad panel - the
standard approximate-factor model, Stock and Watson (2002) and Bai and Ng
(2002). The leading component absorbs the global cycle, and on the live panel
it alone carries 20.2% of the variance against 4.2% for the next - which is
exactly the thing that makes Swiss and Antiguan prices correlate at 0.73 on 26
observations with nothing travelling between them.

**The factor count is not picked by hand, and the two published criteria
disagree.** Bai-Ng `IC_p2` says eight on this panel; the Ahn-Horenstein (2013)
eigenvalue ratio says one, decisively. Kaiju does not adjudicate between two
published criteria - it takes whichever removes MORE and reports both, because
the two errors are not symmetric. Removing too few factors leaves the common
cycle in and manufactures transmission that is not there, which is the failure
this module exists to prevent; removing too many costs findings, which is the
honest direction to fail.

**Why static PCA and not the DFM already in the tree.** `nowcast.factor_for`
fits `DynamicFactorMQ` per country on a ragged monthly panel, which is the
right tool for *nowcasting a country* and costs an EM run each. Here the factor
is a nuisance to be projected out of thousands of pairs, it is global rather
than national, and it must be recomputed at every `as_of` a rewind asks for.
One SVD over one standardised panel is the proportionate instrument, and the
two are complements rather than rivals.

**Pure in `(store, as_of)`** like everything else that reads the store, so a
rewind removes the observations the factor was estimated on and returns the
factor as it stood.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import read, transform

# A series needs this many changes inside the window before it may inform the
# factor. A short series contributes mostly its own noise to a component.
MIN_CHANGES = 120
# A date needs this share of the panel present before it is used at all. Below
# it the "common" component is being read off whichever handful of series
# happens to start early, which is a different object wearing the same name.
MIN_COVERAGE = 0.60
# Upper bound on components considered; Bai-Ng chooses within it.
MAX_FACTORS = 8
# Lags of the factor used as controls when residualising. Matches
# `projections.LAGS` so the two stages agree how much history a control sees.
LAGS = 3


def _standardise(col):
    """Zero mean, unit variance. None for a column with no variation."""
    n = len(col)
    if n < 2:
        return None
    mu = sum(col) / n
    var = sum((v - mu) ** 2 for v in col) / (n - 1)
    if var <= 0:
        return None
    sd = var ** 0.5
    return [(v - mu) / sd for v in col]


def build_panel(as_of=None, catalogue=None, freq="M", min_obs=180,
                max_series=3000):
    """`(dates, matrix, series_ids)` - the standardised change panel.

    Balanced by construction: a date survives only if enough of the panel is
    present, and a series survives only if it covers enough of the surviving
    dates. Remaining cells are set to zero AFTER standardising, which is the
    usual treatment and means an absent cell contributes the series' own mean
    rather than a guess.
    """
    as_of = as_of or _dt.date.today()
    cat = catalogue or read.catalog(limit=200000)
    picked = [c for c in cat
              if (c.get("freq") or "") == freq
              and (c.get("n_obs") or 0) >= min_obs]
    picked.sort(key=lambda c: -(c.get("n_obs") or 0))
    picked = picked[:max_series]
    if not picked:
        return [], [], []

    ids = [c["series_id"] for c in picked]
    units = {c["series_id"]: c.get("unit") for c in picked}
    panel = read.panel_as_of(ids, as_of, max_points=100000)

    changed = {}
    for sid in ids:
        ch = transform.changes(panel.get(sid) or {}, units.get(sid))
        if len(ch) >= MIN_CHANGES:
            changed[sid] = ch
    if not changed:
        return [], [], []

    counts = {}
    for ch in changed.values():
        for d in ch:
            counts[d] = counts.get(d, 0) + 1
    need = max(1, int(MIN_COVERAGE * len(changed)))
    dates = sorted(d for d, n in counts.items() if n >= need)
    if len(dates) < MIN_CHANGES:
        return [], [], []

    cols, kept = [], []
    for sid, ch in changed.items():
        raw = [ch[d] for d in dates if d in ch]
        if len(raw) < MIN_COVERAGE * len(dates):
            continue
        std = _standardise(raw)
        if std is None:
            continue
        lookup, i = {}, 0
        for d in dates:
            if d in ch:
                lookup[d] = std[i]
                i += 1
        cols.append([lookup.get(d, 0.0) for d in dates])
        kept.append(sid)
    if not cols:
        return [], [], []
    matrix = [[cols[j][i] for j in range(len(cols))] for i in range(len(dates))]
    return dates, matrix, kept


def _bai_ng(singular, T, N, kmax):
    """Bai and Ng (2002) `IC_p2`. Returns the chosen number of factors.

    Jushan Bai and Serena Ng, "Determining the Number of Factors in Approximate
    Factor Models", *Econometrica* 70(1): 191-221 (2002).
    """
    import math
    total = sum(s * s for s in singular)
    if total <= 0:
        return 1
    penalty = ((N + T) / float(N * T)) * math.log(min(N, T))
    best_k, best_ic = 1, None
    for k in range(1, min(kmax, len(singular)) + 1):
        resid = max(total - sum(s * s for s in singular[:k]), 1e-12)
        ic = math.log(resid / float(N * T)) + k * penalty
        if best_ic is None or ic < best_ic:
            best_k, best_ic = k, ic
    return best_k


def _eigenvalue_ratio(singular, kmax):
    """Ahn and Horenstein (2013) ER estimator: argmax of successive eigenvalue
    ratios.

    Seung Ahn and Alex Horenstein, "Eigenvalue Ratio Test for the Number of
    Factors", *Econometrica* 81(3): 1203-1227 (2013). It is markedly more
    conservative than an information criterion on a panel whose idiosyncratic
    noise is heteroskedastic, which a twenty-two-source macro panel certainly
    is, and it is reported beside IC_p2 rather than instead of it.
    """
    ev = [s * s for s in singular]
    if len(ev) < 2:
        return 1
    upper = min(kmax, len(ev) - 1)
    ratios = [(ev[i] / ev[i + 1]) if ev[i + 1] > 0 else 0.0
              for i in range(upper)]
    if not ratios:
        return 1
    return max(range(len(ratios)), key=lambda i: ratios[i]) + 1


def common_factor(as_of=None, catalogue=None, freq="M", k=None):
    """The global common component of the panel, as known on `as_of`.

    Returns None when the panel cannot support one - a fact about coverage
    rather than a null result, and reported as such by callers.
    """
    import numpy as np

    dates, matrix, ids = build_panel(as_of, catalogue, freq=freq)
    if not dates:
        return None
    X = np.asarray(matrix, dtype=float)
    T, N = X.shape
    try:
        U, S, _Vt = np.linalg.svd(X, full_matrices=False)
    except Exception:
        return None
    ic_k = _bai_ng(list(S), T, N, MAX_FACTORS)
    er_k = _eigenvalue_ratio(list(S), MAX_FACTORS)
    # The two criteria routinely disagree, and on this panel they disagree
    # sharply - one dominant global component by ER, eight by IC_p2. Kaiju does
    # not adjudicate between two published criteria; it takes the one that
    # removes MORE, because the two errors here are not symmetric. Removing too
    # few factors leaves the common cycle in and manufactures transmission that
    # is not there, which is the failure this module exists to prevent.
    # Removing too many costs findings, which is the honest direction to fail.
    chosen = k or max(ic_k, er_k)
    scores = U[:, :chosen] * S[:chosen]
    total = float((S ** 2).sum()) or 1.0
    return {
        "dates": dates,
        "factors": {d: [float(v) for v in scores[i]]
                    for i, d in enumerate(dates)},
        "k": int(chosen),
        "k_bai_ng": int(ic_k),
        "k_eigenvalue_ratio": int(er_k),
        "n_series": N,
        "n_dates": T,
        "freq": freq,
        "explained": [float((S[i] ** 2) / total) for i in range(chosen)],
        "as_of": (as_of or _dt.date.today()).isoformat(),
        "method": ("static principal components of the standardised change "
                   "panel; factor count is the larger of Bai-Ng IC_p2 (2002) "
                   "and the Ahn-Horenstein (2013) eigenvalue ratio, both "
                   "reported"),
    }


def residualise(x, factor, lags=LAGS):
    """Strip the common cycle out of one series' changes.

    Regresses `x` on the contemporaneous factors and `lags` of each and returns
    the residual - the series-specific innovation, which is the object a
    propagation claim actually needs. This generalises
    `projections.orthogonalise`, which did the same against a single national
    manufacturing aggregate.

    Returns None when the overlap is too short to fit, rather than handing back
    a residual nobody should use.
    """
    import numpy as np
    import statsmodels.api as sm

    if not factor:
        return None
    fac = factor["factors"]
    dates = sorted(set(x) & set(fac))
    if len(dates) < MIN_CHANGES:
        return None
    rows, resp, keep = [], [], []
    for i, d in enumerate(dates):
        if i < lags:
            continue
        cols = list(fac[d])
        for l in range(1, lags + 1):
            cols.extend(fac[dates[i - l]])
        rows.append(cols)
        resp.append(x[d])
        keep.append(d)
    if len(resp) < MIN_CHANGES:
        return None
    X = sm.add_constant(np.asarray(rows, dtype=float), has_constant="add")
    try:
        res = sm.OLS(np.asarray(resp, dtype=float), X).fit()
    except Exception:
        return None
    return {d: float(r) for d, r in zip(keep, res.resid)}
