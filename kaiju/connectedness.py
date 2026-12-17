"""Who transmits and who receives, across the whole panel at once.

**What this answers that nothing else here does.** Every other layer estimates
one pair or one shock at a time and asks whether that edge is real. None of
them can say whether the SYSTEM is tightening - whether shocks are propagating
more freely this quarter than last - and that is usually the question a book is
actually exposed to. A static wiring diagram cannot tell you today is unusual,
and telling you today is unusual is the entire premise of Kaiju.

**Method: Diebold-Yilmaz connectedness.** Francis Diebold and Kamil Yilmaz,
"On the network topology of variance decompositions: Measuring the
connectedness of financial firms", *Journal of Econometrics* 182(1): 119-134
(2014). Fit a VAR, decompose each variable's H-step forecast error variance
into the shares attributable to every variable including itself, and read the
off-diagonal mass as a directed weighted network:

    FROM_i   how much of i's forecast error comes from everything else
    TO_j     how much of everyone else's forecast error comes from j
    NET_j    TO minus FROM - positive is a net transmitter
    TCI      the system's total connectedness, the whole off-diagonal share

**The decomposition is generalized, not Cholesky.** Pesaran and Shin (1998):
a Cholesky decomposition makes the answer depend on the order the variables
were listed in, and there is no defensible order for two hundred macro series.
The generalized version is invariant to it. The cost is that rows do not sum to
one before normalisation, which is why they are normalised.

**The VAR is elastic-net, not OLS, and it has to be.** A VAR on N series with p
lags has N^2 p coefficients: at N=150, p=2 that is 45,000, against a few
hundred monthly observations. OLS is not merely imprecise there, it is not
identified. So each equation is fitted independently under an elastic-net
penalty - Demirer, Diebold, Liu and Yilmaz, "Estimating global bank network
connectedness", *Journal of Applied Econometrics* 33(1): 1-15 (2018) - which
turns one intractable joint estimation into N tractable penalised regressions.

**It is forecastability, not causation, and the label says so on every use.**
Two series can be tightly connected here because they share a latent driver
with nothing passing between them. That is a real limitation, it is not fixable
inside the method, and it is the reason this layer sits BESIDE the local
projections rather than above them.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import os

from . import indicators, read, relationships, transform

# Forecast horizon for the variance decomposition, in periods.
HORIZON = 12
# VAR lag order. Two is the standard choice in this literature and the one the
# IMF's GFSR uses; more lags cost N^2 coefficients each.
LAGS = 2
# Panel size. Past a couple of hundred nodes the table stops being legible -
# Buchwalter, Diebold and Yilmaz (2025) exist to say so - and the clustering
# below is the answer to that rather than a larger matrix.
MAX_NODES = 150
# Minimum aligned observations before the panel can be fitted at all.
MIN_OBS = 180
# Above this correlation two nodes are one measurement twice. See
# `_duplicate`: a pegged currency puts the same series in the panel once
# per country that pegs to it.
MAX_DUPLICATE_R = 0.85
# No single indicator family may exceed this share of the panel.
MAX_FAMILY_SHARE = 0.25
# Rolling window and step, in periods, for the connectedness-over-time series.
WINDOW = 120
STEP = 3

ROOT = os.environ.get("KAIJU_DATA", os.path.expanduser(os.path.join("~", "kaiju-data")))
LIBRARY = os.path.join(ROOT, "connectedness.json")


def _standardise(col):
    n = len(col)
    if n < 2:
        return None
    mu = sum(col) / n
    var = sum((v - mu) ** 2 for v in col) / (n - 1)
    if var <= 0:
        return None
    sd = var ** 0.5
    return [(v - mu) / sd for v in col]


def _duplicate(a, b, threshold=None):
    """True when two series are the same measurement twice over.

    Stricter than the twin test the pairwise layer uses, and for a different
    reason. There, a twin costs a wasted hypothesis. Here it corrupts every
    other number in the matrix, because a variance decomposition hands a
    variable's forecast error to its own copy before it reaches anything real.
    """
    threshold = MAX_DUPLICATE_R if threshold is None else threshold
    common = sorted(set(a) & set(b))
    if len(common) < 30:
        return False
    r = relationships.pearson([a[d] for d in common], [b[d] for d in common])
    return r is not None and abs(r) >= threshold


def build_panel(as_of=None, catalogue=None, freq="M", max_nodes=MAX_NODES):
    """`(dates, matrix, ids, labels)` - a balanced standardised panel.

    Built from the indicator representatives, so the nodes of this network are
    the same objects the pairwise layer estimates between. A network whose
    nodes nothing else in the system refers to would be a second vocabulary for
    the same economy.
    """
    from . import macro

    as_of = as_of or _dt.date.today()
    cat = catalogue or read.catalog(limit=200000)
    units = {c["series_id"]: c.get("unit") for c in cat}
    by_id = {c["series_id"]: c for c in cat}
    places = relationships.places_for(cat)
    fams = indicators.classify(cat)

    ids = [c["series_id"] for c in cat
           if (c.get("freq") or "") == freq
           and places.get(c["series_id"]) and fams.get(c["series_id"])]
    pool = read.panel_as_of(ids, as_of, max_points=100000)
    reps = macro.representatives(cat, freq=freq, places=places, families=fams,
                                 panel=pool, units=units)

    # **Order by depth, not by name.** The first version sorted the groups and
    # filled the panel from the top, which is alphabetical, so it filled with
    # Albania, Argentina, Austria and stopped before it reached the economies
    # the store measures best. Depth is the defensible ranking and the one the
    # rest of the system already uses.
    depth = {}
    changed_all = {}
    for key, sids in reps.items():
        for sid in sids:
            ch = transform.changes(pool.get(sid) or {}, units.get(sid))
            if len(ch) >= MIN_OBS:
                changed_all[sid] = (key, ch)
                depth[key] = max(depth.get(key, 0), len(ch))

    ordered, round_no = [], 0
    by_depth = sorted(depth, key=lambda k: (-depth[k], k))
    while len(ordered) < max_nodes * 3:
        added = False
        for key in by_depth:
            members = [s for s in reps[key] if s in changed_all]
            if round_no < len(members):
                ordered.append((key, members[round_no]))
                added = True
        if not added:
            break
        round_no += 1

    # **A duplicate node is poison here, not merely redundant.** The first run
    # returned Benin, Burkina Faso, Comoros and Congo as the four largest net
    # transmitters with byte-identical TO, FROM and NET, because their
    # exchange rates are the CFA franc: one series entered the panel four
    # times, and a variance decomposition splits a variable's forecast error
    # among its own copies before anything else. Total connectedness came back
    # at 88.7%, which is not a finding about the world.
    #
    # **And one family cannot be allowed to become the panel.** The IMF's
    # deepest monthly series are exchange rates, one per economy, so an
    # unconstrained panel came back roughly two thirds `fx` - and a
    # connectedness table in which the FX block sends 46 to 59 percent into
    # every other block is describing its own composition, not the world. The
    # cap is the clustering argument applied at selection time rather than only
    # at display time.
    per_family = max(4, int(max_nodes * MAX_FAMILY_SHARE))
    changed, kept_series, family_count = {}, [], {}
    for key, sid in ordered:
        if len(changed) >= max_nodes:
            break
        family = key[1]
        if family_count.get(family, 0) >= per_family:
            continue
        ch = changed_all[sid][1]
        if any(_duplicate(ch, prev) for prev in kept_series):
            continue
        changed[sid] = (key, ch)
        kept_series.append(ch)
        family_count[family] = family_count.get(family, 0) + 1
    if not changed:
        return [], [], [], []

    counts = {}
    for _key, ch in changed.values():
        for d in ch:
            counts[d] = counts.get(d, 0) + 1
    need = max(2, int(0.9 * len(changed)))
    dates = sorted(d for d, n in counts.items() if n >= need)
    if len(dates) < MIN_OBS:
        # Fall back to the largest balanced block rather than returning
        # nothing: a decomposition on a ragged panel is not defined.
        need = max(2, int(0.6 * len(changed)))
        dates = sorted(d for d, n in counts.items() if n >= need)
    if len(dates) < LAGS + HORIZON + 30:
        return [], [], [], []

    cols, kept, labels = [], [], []
    for sid, (key, ch) in changed.items():
        raw = [ch[d] for d in dates if d in ch]
        if len(raw) < 0.9 * len(dates):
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
        c = by_id.get(sid) or {}
        labels.append({"series_id": sid, "place": key[0], "family": key[1],
                       "code": c.get("source_code"), "title": c.get("title")})
    if len(kept) < 5:
        return [], [], [], []
    matrix = [[cols[j][i] for j in range(len(cols))] for i in range(len(dates))]
    return dates, matrix, kept, labels


def fit_var(X, lags=LAGS, l1_ratio=0.5, alpha=None):
    """Coefficient matrices and residual covariance, equation by equation.

    Each equation is its own penalised regression, which is what makes N in the
    hundreds tractable at all. `alpha` is shared across equations so one
    variable cannot be shrunk on a different scale from its neighbour and then
    be compared with it.
    """
    import numpy as np
    from sklearn.linear_model import ElasticNet

    T, N = X.shape
    rows, targets = [], []
    for t in range(lags, T):
        rows.append(np.concatenate([X[t - l] for l in range(1, lags + 1)]))
        targets.append(X[t])
    Z = np.asarray(rows)
    Y = np.asarray(targets)
    if Z.shape[0] < lags * 2 + 5:
        return None, None
    if alpha is None:
        # A light, fixed penalty. Cross-validating per equation would multiply
        # the cost by the fold count for a choice the literature makes by hand
        # anyway, and a penalty that differs by equation is not comparable
        # across the matrix.
        alpha = 0.02
    coefs = np.zeros((N, lags * N))
    resid = np.zeros_like(Y)
    for i in range(N):
        model = ElasticNet(alpha=alpha, l1_ratio=l1_ratio, fit_intercept=True,
                           max_iter=2000, tol=1e-3)
        model.fit(Z, Y[:, i])
        coefs[i] = model.coef_
        resid[:, i] = Y[:, i] - model.predict(Z)
    sigma = np.cov(resid, rowvar=False)
    phis = [coefs[:, l * N:(l + 1) * N] for l in range(lags)]
    return phis, sigma


def _ma(phis, horizon):
    """The VAR's moving-average matrices A_0..A_{H-1}."""
    import numpy as np
    N = phis[0].shape[0]
    A = [np.eye(N)]
    for h in range(1, horizon):
        acc = np.zeros((N, N))
        for i, phi in enumerate(phis, start=1):
            if h - i >= 0:
                acc += phi @ A[h - i]
        A.append(acc)
    return A


def gfevd(phis, sigma, horizon=HORIZON):
    """The generalized forecast-error variance decomposition, row-normalised.

    Pesaran and Shin (1998). Entry `(i, j)` is the share of variable i's
    H-step forecast error variance attributable to shocks in variable j. The
    matrix is NOT symmetric, and that asymmetry is the whole point: it is what
    lets the table say who sends and who receives.
    """
    import numpy as np
    A = _ma(phis, horizon)
    N = sigma.shape[0]
    denom = np.zeros(N)
    for Ah in A:
        M = Ah @ sigma @ Ah.T
        denom += np.diag(M)
    theta = np.zeros((N, N))
    sd = np.diag(sigma).copy()
    sd[sd <= 0] = 1e-12
    for j in range(N):
        num = np.zeros(N)
        for Ah in A:
            num += (Ah @ sigma[:, j]) ** 2
        theta[:, j] = num / sd[j]
    theta = theta / np.maximum(denom, 1e-12)[:, None]
    rowsum = theta.sum(axis=1)
    rowsum[rowsum <= 0] = 1.0
    return theta / rowsum[:, None]


def measures(theta):
    """FROM, TO, NET per node and the system's total connectedness index."""
    import numpy as np
    N = theta.shape[0]
    own = np.diag(theta)
    frm = theta.sum(axis=1) - own
    to = theta.sum(axis=0) - own
    net = to - frm
    tci = 100.0 * float(frm.sum()) / N
    return {"from": (100.0 * frm).tolist(), "to": (100.0 * to).tolist(),
            "net": (100.0 * net).tolist(), "tci": tci}


def clusters(theta, labels, key="family"):
    """Connectedness aggregated into blocks, because 150x150 is not legible.

    Buchwalter, Diebold and Yilmaz, "Clustered Network Connectedness"
    (2025), make the argument this implements: a matrix that cannot be read is
    not a finding, and imposing the structure a reader already thinks in -
    indicator family, economy - is what turns it back into one.
    """
    import numpy as np
    groups = {}
    for i, lab in enumerate(labels):
        groups.setdefault(lab.get(key) or "?", []).append(i)
    names = sorted(groups)
    out = np.zeros((len(names), len(names)))
    for a, na in enumerate(names):
        for b, nb in enumerate(names):
            block = theta[np.ix_(groups[na], groups[nb])]
            out[a, b] = 100.0 * float(block.sum()) / max(len(groups[na]), 1)
    return {"names": names,
            "matrix": out.tolist(),
            "sizes": [len(groups[n]) for n in names]}


def pairs(theta, labels, limit=40, threshold=1.0):
    """The strongest directed links, thresholded so the graph is not a hairball.

    A fully connected diagram with every pairwise line drawn conveys nothing a
    reader can act on, which is why the reference implementations all threshold
    before plotting.
    """
    out = []
    for i, li in enumerate(labels):
        for j, lj in enumerate(labels):
            if i == j:
                continue
            v = 100.0 * theta[i][j] if not hasattr(theta, "shape") \
                else 100.0 * float(theta[i, j])
            if v >= threshold:
                out.append({"from": lj["code"], "to": li["code"],
                            "from_group": "%s %s" % (lj["place"], lj["family"]),
                            "to_group": "%s %s" % (li["place"], li["family"]),
                            "share": v})
    out.sort(key=lambda r: -r["share"])
    return out[:limit]


def rolling(X, dates, window=WINDOW, step=STEP, horizon=HORIZON, lags=LAGS):
    """Total connectedness over time - the object that makes this decisive.

    A single-date table cannot say whether the system is tightening, and
    "tightening" is the reading a book is actually exposed to. Estimated on a
    rolling window rather than a time-varying parameter model because the
    window is the version the cited papers report and is the one a reader can
    reason about without a filter's priors in the way.
    """
    import numpy as np
    out = []
    T = X.shape[0]
    if T < window + step:
        return out
    for end in range(window, T + 1, step):
        sub = X[end - window:end]
        phis, sigma = fit_var(np.asarray(sub), lags=lags)
        if phis is None:
            continue
        try:
            m = measures(gfevd(phis, sigma, horizon))
        except Exception:
            continue
        out.append({"date": dates[end - 1].isoformat(), "tci": m["tci"]})
    return out


def estimate(as_of=None, catalogue=None, freq="M", max_nodes=MAX_NODES,
             with_rolling=True, verbose=False):
    """The whole connectedness picture as known on `as_of`.

    Pure in `(store, as_of)` like everything else that reads the store.
    """
    import numpy as np

    as_of = as_of or _dt.date.today()
    dates, matrix, ids, labels = build_panel(as_of, catalogue, freq, max_nodes)
    if not dates:
        return {"error": ("the panel cannot support a decomposition - too few "
                          "series share a long enough balanced window"),
                "as_of": as_of.isoformat()}
    X = np.asarray(matrix, dtype=float)
    if verbose:
        print("  panel: %d nodes x %d dates (%s..%s)"
              % (X.shape[1], X.shape[0], dates[0], dates[-1]))
    phis, sigma = fit_var(X)
    if phis is None:
        return {"error": "the VAR could not be fitted on this panel",
                "as_of": as_of.isoformat()}
    theta = gfevd(phis, sigma)
    m = measures(theta)
    order = sorted(range(len(labels)), key=lambda i: -m["net"][i])
    nodes = [{
        "series_id": labels[i]["series_id"], "code": labels[i]["code"],
        "title": labels[i]["title"], "place": labels[i]["place"],
        "family": labels[i]["family"],
        "from": m["from"][i], "to": m["to"][i], "net": m["net"][i],
        "role": "transmitter" if m["net"][i] > 0 else "receiver",
    } for i in order]
    out = {
        "as_of": as_of.isoformat(), "freq": freq,
        "n_nodes": len(labels), "n_dates": len(dates),
        "window_from": dates[0].isoformat(),
        "window_to": dates[-1].isoformat(),
        "horizon": HORIZON, "lags": LAGS,
        "tci": m["tci"],
        "nodes": nodes,
        "by_family": clusters(theta, labels, "family"),
        "by_place": clusters(theta, labels, "place"),
        "pairs": pairs(theta, labels),
        "method": ("Diebold-Yilmaz (2014) connectedness from a generalized "
                   "forecast-error variance decomposition (Pesaran-Shin 1998) "
                   "at horizon %d, over an elastic-net VAR(%d) "
                   "(Demirer-Diebold-Liu-Yilmaz 2018)" % (HORIZON, LAGS)),
        "provenance": {
            "connectedness": "[MEASURED] generalized FEVD shares, in percent",
        },
        "caveat": ("This is FORECASTABILITY, not causation. Two series can be "
                   "strongly connected here because they share a latent "
                   "driver with nothing passing between them. Read it beside "
                   "the local projections, never above them."),
    }
    if with_rolling:
        series = rolling(X, dates)
        out["rolling_tci"] = series
        if series:
            now = series[-1]["tci"]
            vals = sorted(s["tci"] for s in series)
            med = vals[len(vals) // 2]
            out["rolling_note"] = (
                "total connectedness is %.1f%% against a %.1f%% median over "
                "%d rolling windows since %s"
                % (now, med, len(series), series[0]["date"]))
    return out


def save(result, path=None):
    """Write the decomposition where the surfaces can read it cheaply.

    The estimate costs half a minute over a hundred and thirty nodes, and the
    rolling series costs a multiple of that. Neither belongs inside an HTTP
    request, and the relationship library already set this precedent: compute
    on a schedule, serve from a file.
    """
    path = path or LIBRARY
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(result, fh)
    os.replace(tmp, path)
    return path


def load(path=None):
    """The last decomposition, or None. Never raises on a missing file."""
    path = path or LIBRARY
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def summary(result=None, limit=10):
    """The reader's version: what is sending, what is receiving, is it rising.

    Deliberately not the matrix. A 136x136 table is not a finding, and the
    three questions a reader actually arrives with are who transmits, who
    absorbs, and whether the system is more connected than usual.
    """
    result = result or load()
    if not result:
        return {"error": ("no decomposition stored - run "
                          "tools/build_connectedness.py")}
    nodes = result.get("nodes") or []
    return {
        "as_of": result.get("as_of"),
        "tci": result.get("tci"),
        "rolling_note": result.get("rolling_note"),
        "n_nodes": result.get("n_nodes"),
        "window_from": result.get("window_from"),
        "window_to": result.get("window_to"),
        "transmitters": nodes[:limit],
        "receivers": nodes[-limit:][::-1],
        "by_family": result.get("by_family"),
        "strongest_links": (result.get("pairs") or [])[:limit],
        "rolling_tci": result.get("rolling_tci"),
        "method": result.get("method"),
        "caveat": result.get("caveat"),
    }
