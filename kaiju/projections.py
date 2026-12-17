"""A design decision: propagation timing as a measured response profile.

**A lag is the wrong object.** Propagation through an input-output network is a
*distributed response*, not a delay. So this reports onset, peak window and
decay - "shows up within a month, bites hardest at 3-4, gone by 6" - because a
scalar cannot express *when it is over*, which is frequently the
decision-relevant part, and cannot reveal a smeared or double-peaked response
at all.

**Method: Jorda local projections.** Oscar Jorda, "Estimation and Inference of
Impulse Responses by Local Projections", *American Economic Review* 95(1):
161-182 (2005). Each horizon is a separate regression, which gives per-horizon
inference directly and is more robust to misspecification than a VAR - which is
exactly why it produces the profile-with-bands this decision renders. Standard
errors are Newey-West HAC, because the overlapping horizons induce serial
correlation by construction.

**The I-O coefficient is the prior, and that is the whole gate.** Only edges
whose `a_ij` already clears a threshold are tested, so the hypothesis is
pre-specified by the input-output table rather than found by search. That
collapses the family from millions of sector pairs to a few hundred. This is
the same argument the relationship library makes for its candidate pairs, and
it is what separates this from data dredging.

**Its own FDR family.** An I-O propagation test is a different question at a
different cadence from the daily anomaly scan, so it is corrected within
itself, never pooled - the precedent this decision set and that the consensus
yardstick later followed.

**When it fails, it says so.** An edge that is tested and does not survive gets
a recorded verdict, not silence, so the panel can state
"profile not shown - estimated, did not survive FDR" rather than looking as
though nothing was ever asked.

**The fit carries its vintage window**, so a rewind shows
the profile as it stood then or shows none.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import math

from . import fastols, ontology, read

# Horizons in months. Twelve is enough to see a response end; beyond that the
# regressions lose too many observations to say anything.
HORIZONS = 12
# Lags of both series used as controls.
LAGS = 3
# One extra lag beyond the controls the specification calls for. Montiel Olea
# and Plagborg-Moller, "Local Projection Inference Is Simpler and More Robust
# Than You Think", *Econometrica* 89(4): 1789-1823 (2021), show that a single
# augmenting lag is what makes the ordinary Newey-West interval below valid
# under persistence and at long horizons - which macro series are and macro
# horizons are, so this is not optional once the estimator leaves industrial
# production. It is a nuisance regressor: never read, never reported.
LAG_AUGMENT = 1
# Minimum aligned observations before an edge is testable at all. The map calls
# for a minimum-n floor; this is it.
MIN_OBS = 120
# The gate: only I-O edges at least this strong are hypotheses.
MIN_COEFFICIENT = 0.01
# Family-wide false discovery rate.
Q = 0.10


def _growth(series):
    """Monthly log growth. Industrial production is strictly positive."""
    dates = sorted(series)
    out = {}
    for i in range(1, len(dates)):
        a, b = series[dates[i]], series[dates[i - 1]]
        if a and b and a > 0 and b > 0:
            out[dates[i]] = math.log(a / b)
    return out


def orthogonalise(x, aggregate, lags=LAGS):
    """Strip the common national cycle out of a sector's growth.

    **Without this the estimate is not a propagation effect at all.** Two
    sectors in the same country share a calendar, working-day effects and the
    entire macro cycle, so regressing one on the other measures co-movement.
    The first run of this module made that plain: peak responses of +2.5 on
    technical coefficients near 0.05 - fifty times too large to be transmission
    - and almost every profile peaking at horizon 0, which is the signature of
    a common shock rather than something travelling along a supply chain.

    What is left after removing contemporaneous and lagged total-manufacturing
    growth is the **sector-specific** innovation, which is the object a
    propagation claim actually needs.
    """
    import numpy as np
    import statsmodels.api as sm

    dates = sorted(set(x) & set(aggregate))
    if len(dates) < MIN_OBS:
        return None
    rows, resp, keep = [], [], []
    for i, d in enumerate(dates):
        if i < lags:
            continue
        cols = [aggregate[d]]
        for l in range(1, lags + 1):
            cols.append(aggregate[dates[i - l]])
        rows.append(cols)
        resp.append(x[d])
        keep.append(d)
    if len(resp) < MIN_OBS:
        return None
    X = sm.add_constant(np.asarray(rows, dtype=float), has_constant="add")
    try:
        res = sm.OLS(np.asarray(resp, dtype=float), X).fit()
    except Exception:
        return None
    return {d: float(r) for d, r in zip(keep, res.resid)}


def _design(x, y, horizon, lags=None):
    """Rows of (response, [shock, lagged controls...]) for one horizon.

    The specification is the ordinary one:

        y_{t+h} = a_h + beta_h * x_t + sum_l g_l y_{t-l} + sum_l d_l x_{t-l}

    `beta_h` is the impulse response at horizon h. Controls are included so the
    coefficient is not just picking up the fact that both series trend together.
    """
    lags = LAGS + LAG_AUGMENT if lags is None else lags
    dates = sorted(set(x) & set(y))
    idx = {d: i for i, d in enumerate(dates)}
    rows, resp = [], []
    for d in dates:
        i = idx[d]
        if i < lags or i + horizon >= len(dates):
            continue
        cols = [x[d]]
        for l in range(1, lags + 1):
            cols.append(y[dates[i - l]])
        for l in range(1, lags + 1):
            cols.append(x[dates[i - l]])
        rows.append(cols)
        resp.append(y[dates[i + horizon]])
    return resp, rows, dates


def _fit_horizon(resp, rows, horizon):
    """(beta, p) for the shock coefficient, with Newey-West HAC errors."""
    import numpy as np
    import statsmodels.api as sm

    if len(resp) < MIN_OBS:
        return None, None
    X = sm.add_constant(np.asarray(rows, dtype=float), has_constant="add")
    yv = np.asarray(resp, dtype=float)
    try:
        # HAC with maxlags = h + 1: overlapping horizons make the residuals
        # serially correlated by construction, so plain OLS errors would
        # overstate the evidence at exactly the horizons that matter.
        res = sm.OLS(yv, X).fit(cov_type="HAC",
                                cov_kwds={"maxlags": horizon + 1})
    except Exception:
        return None, None
    # Column 1 is the shock; column 0 is the constant.
    beta = float(res.params[1])
    p = float(res.pvalues[1])
    if not (math.isfinite(beta) and math.isfinite(p)):
        return None, None
    return beta, p


def profile_for(x_series, y_series, horizons=HORIZONS, aggregate_series=None):
    """The response of y to a *sector-specific* shock in x, horizon by horizon.

    Returns None when the pair cannot support the estimate at all - too few
    aligned observations is a fact about the data, not a null result.
    """
    x, y = _growth(x_series), _growth(y_series)
    if aggregate_series:
        agg = _growth(aggregate_series)
        ident = orthogonalise(x, agg)
        if ident is None:
            return None
        x = ident
    common = set(x) & set(y)
    if len(common) < MIN_OBS + horizons + LAGS + LAG_AUGMENT:
        return None
    # `fastols` is the same arithmetic without a statsmodels object per
    # regression, and `tests/test_fastols.py` holds it to the reference above
    # on real store pairs. `_design` and `_fit_horizon` stay as that reference.
    got = fastols.profile(x, y, horizons, LAGS + LAG_AUGMENT, MIN_OBS)
    if got is None:
        return None
    betas, ps, ns = got
    if not any(p is not None for p in ps):
        return None
    span = sorted(common)
    return {"betas": betas, "p": ps, "n": ns,
            "window_from": span[0].isoformat(),
            "window_to": span[-1].isoformat(),
            "n_aligned": len(common)}


def _edge_pvalue(ps, horizons=HORIZONS):
    """One p-value for the edge, conservative and free of selection bias.

    Taking the best horizon and reporting its p-value would be picking the
    winner after the race. A within-edge Bonferroni over the horizons tested
    is conservative, which is the right direction to err when the whole point
    of the gate is to avoid manufacturing findings.
    """
    live = [p for p in ps if p is not None]
    if not live:
        return None
    return min(1.0, min(live) * len(live))


def shape(betas, ps, alpha=0.10, min_horizon=0, unit="month"):
    """Onset, peak window and decay - never a scalar lag.

    `min_horizon` excludes the leading horizons from the PEAK search without
    hiding them from the curve. The sector layer leaves it at zero, where an
    input-output pass-through inside one month is a real and expected finding.
    The macro layer raises it to one, because two macro series that peak at
    horizon zero are usually one economic object measured twice - the retail
    price of gasoline and the fuel component of the CPI - and calling that
    transmission is the failure this whole gate exists to prevent.
    """
    sig = [i for i, p in enumerate(ps)
           if p is not None and p <= alpha and betas[i] is not None]
    if not sig:
        return None
    ranked = [i for i in sig if i >= min_horizon] or sig
    peak = max(ranked, key=lambda i: abs(betas[i]))
    return {
        "onset": min(sig),
        "peak": peak,
        "peak_beta": betas[peak],
        "decay": max(sig),
        "significant_horizons": sig,
        "sentence": _sentence(min(sig), peak, max(sig), unit=unit),
    }


PERIOD = {"D": "day", "W": "week", "M": "month", "Q": "quarter", "A": "year"}


def _sentence(onset, peak, decay, unit="month"):
    """Horizons are counted in the series' own periods, so the words follow its frequency."""
    def m(n):
        return "%d %s%s" % (n, unit, "" if n == 1 else "s")
    if onset == 0:
        head = "shows up within the %s" % unit
    else:
        head = "shows up after %s" % m(onset)
    return "%s, bites hardest at %s, gone by %s" % (head, m(peak), m(decay))


def benjamini_hochberg(items, q=Q):
    """Plain BH over this family. Returns the survivors, each with its q."""
    scored = [i for i in items if i.get("p") is not None]
    if not scored:
        return []
    ordered = sorted(scored, key=lambda i: i["p"])
    n = len(ordered)
    cutoff = 0
    for rank, i in enumerate(ordered, start=1):
        if i["p"] <= q * rank / n:
            cutoff = rank
    survivors = ordered[:cutoff]
    for rank, i in enumerate(survivors, start=1):
        i["q"] = min(1.0, i["p"] * n / rank)
    return survivors


def candidate_edges(con, min_coefficient=MIN_COEFFICIENT, as_of=None):
    """I-O edges strong enough to be a hypothesis, with a series on both ends.

    Structure proposes; statistics only tests. An edge with no measured series
    at one end is untestable, which is a coverage fact rather than a failure.
    """
    # Live attachments only. A reclassified series keeps its old attachment so
    # a rewind can find it, and taking both would let a sector be represented
    # by a series that no longer measures it.
    measured = {}
    for node, sid in con.execute(
            "SELECT node_id, series_id FROM series_link "
            "WHERE role = 'measures' AND valid_to > ?",
            [as_of or _dt.date.today()]).fetchall():         # live at the estimate's date
        measured.setdefault(node, sid)
    rows = con.execute(
        "SELECT source_id, target_id, value, basis FROM %s "
        "WHERE edge_type='supplies_to' AND layer='derived' "
        "AND superseded_at IS NULL AND value >= ?" % ontology.live_table(con),
        [float(min_coefficient)]).fetchall()
    # The national total-manufacturing series per country, used to identify a
    # sector-specific shock. An edge whose country has no aggregate cannot be
    # identified, and is left untested rather than estimated badly.
    aggregate = {}
    for node, sid in measured.items():
        code = node.split(":", 1)[1] if ":" in node else node
        if "." in code:
            geo, nace = code.split(".", 1)
            if nace == "C":
                aggregate[geo] = sid

    out = []
    for src, tgt, a, basis in rows:
        if src not in measured or tgt not in measured or src == tgt:
            continue
        # The shock lives at the *source* end, so it is the supplier's own
        # national cycle that has to come out of it. On a cross-border edge -
        # Mexican motor vehicles into American ones - that is Mexico's
        # aggregate, not America's, and taking the target's would leave the
        # supplier's cycle in the regressor.
        geo = src.split(":", 1)[1].split(".", 1)[0]
        agg = aggregate.get(geo)
        if agg is None or agg in (measured[src], measured[tgt]):
            # Orthogonalising a sector against an aggregate that *is* that
            # sector would remove the shock itself.
            continue
        out.append({"source_id": src, "target_id": tgt, "a_ij": a,
                    "a_basis": basis,
                    "x_series": measured[src], "y_series": measured[tgt],
                    "aggregate_series": agg, "geo": geo})
    return out


def estimate(as_of=None, con=None, q=Q, min_coefficient=MIN_COEFFICIENT,
             verbose=False):
    """Estimate every gated edge and write the survivors as `fitted` layers.

    Pure in `(store, as_of)` like everything else that reads the store, and the
    window it was estimated on is recorded on each fit so a rewind can refuse
    to show a profile that did not exist yet.
    """
    as_of = as_of or _dt.date.today()
    own = con is None
    con = con or ontology.connect()
    try:
        cands = candidate_edges(con, min_coefficient, as_of=as_of)
        freq = {c["series_id"]: c.get("freq") for c in read.catalog(limit=200000, include_retired=True)}
        ids = sorted({c["x_series"] for c in cands} |
                     {c["y_series"] for c in cands} |
                     {c["aggregate_series"] for c in cands})
        panel = read.panel_as_of(ids, as_of)

        tested, skipped = [], 0
        for c in cands:
            xs = panel.get(c["x_series"]) or {}
            ys = panel.get(c["y_series"]) or {}
            prof = profile_for(xs, ys,
                               aggregate_series=panel.get(c["aggregate_series"]))
            if prof is None:
                skipped += 1
                continue
            c["profile"] = prof
            c["p"] = _edge_pvalue(prof["p"])
            tested.append(c)
            if verbose and len(tested) % 25 == 0:
                print("  estimated %d" % len(tested))

        survivors = benjamini_hochberg(tested, q=q)
        surviving_ids = {(s["source_id"], s["target_id"]) for s in survivors}

        written = 0
        for c in tested:
            key = (c["source_id"], c["target_id"])
            prof = c["profile"]
            unit = PERIOD.get(freq.get(c["y_series"]), "month")
            sh = shape(prof["betas"], prof["p"], unit=unit) if key in surviving_ids else None
            basis = ("Jorda local projections, " + {"month": "monthly", "quarter": "quarterly", "week": "weekly",
                                                    "day": "daily", "year": "annual"}[unit] + " %s..%s, n=%d, "
                     "estimated as of %s" % (prof["window_from"],
                                             prof["window_to"],
                                             prof["n_aligned"],
                                             as_of.isoformat()))
            detail = {
                "method": "Jorda (2005) local projections, Newey-West HAC; "
                          "shock identified as the sector-specific residual "
                          "after removing national total-manufacturing growth",
                "a_ij": c["a_ij"],
                "horizons": HORIZONS,
                "betas": prof["betas"],
                "p_per_horizon": prof["p"],
                "n_per_horizon": prof["n"],
                "edge_p": c["p"],
                "q": c.get("q"),
                "survived_fdr": key in surviving_ids,
                "family_size": len(tested),
                "family_q": q,
                "window_from": prof["window_from"],
                "window_to": prof["window_to"],
                "estimated_as_of": as_of.isoformat(),
                "shape": sh,
                # A design decision: provenance marked inline, per number.
                # A design decision marks provenance per number, not per
                # panel, and the coefficient's source is read off the edge
                # itself rather than restated here - the I-O basis moved from
                # a national Eurostat table to inter-country FIGARO once
                # already, and a hardcoded string would have gone on claiming
                # the old one.
                "provenance": {
                    "a_ij": "[sourced: %s]" % (c.get("a_basis") or
                                               "input-output table"),
                    "profile": "[MEASURED] Jorda local projections",
                },
                "verdict": (sh["sentence"] if sh else
                            "profile not shown - estimated, did not survive "
                            "FDR (q=%.2f, family: %d IO edges)"
                            % (q, len(tested))),
            }
            ontology.assert_edge(
                con, c["source_id"], c["target_id"], "supplies_to", "fitted",
                (sh or {}).get("peak_beta"), basis=basis,
                detail=json.dumps(detail))
            written += 1
        return {"gated": len(cands), "tested": len(tested),
                "too_short": skipped, "survived": len(survivors),
                "written": written, "as_of": as_of.isoformat(),
                "family_q": q, "min_coefficient": min_coefficient}
    finally:
        if own:
            con.close()
