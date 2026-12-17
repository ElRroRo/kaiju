"""Kaiju's own nowcast, and an honest statement of what it cannot reach.

The design's fourth yardstick is best-effort, and the surveys research
concluded that **Kaiju's own nowcast is the primary "consensus" signal for most
of the world**, because for roughly 150 economies the IMF WEO twice a year is
the entire free forecast literature.

**That conclusion does not survive contact with the data, and the reason is
worth recording rather than working around.** A dynamic factor model needs
monthly indicators. Kaiju holds monthly indicators for **20 economies** and
annual aggregates for **258**. The economies with no free forecast are, almost
exactly, the economies with no monthly inputs either - so the nowcast cannot
stand in where forecasts are missing. The binding constraint is *input data*,
not method, and no amount of modelling fixes it. What a DFM can do is give a
monthly activity read for the 20 economies that already have forecasts, which
is useful but is not the hole it was meant to fill.

**Method**: `statsmodels` `DynamicFactorMQ` - Banbura and Modugno's EM approach
to a dynamic factor model with arbitrary missing data, which is what makes a
ragged monthly panel usable. One common factor per country, estimated on the
standardised month-on-month growth of that country's indicators.

**It is labelled, always.** Decision 4 requires that a nowcast standing in for
absent consensus is never mistaken for a market expectation, so every value
this module returns carries `is_nowcast: True` and the model that produced it.

**Its track record is exposed**, which the map explicitly requires: the factor
is scored against the annual outturn it is meant to track, so a reader can see
how much to trust it rather than being asked to assume.

Pure ASCII by project convention.
"""

import datetime as _dt
import math

from . import read

MIN_INDICATORS = 4
MIN_MONTHS = 96
MAX_ITER = 60


def _growth(series):
    dates = sorted(series)
    out = {}
    for i in range(1, len(dates)):
        a, b = series[dates[i]], series[dates[i - 1]]
        if a and b and a > 0 and b > 0:
            out[dates[i]] = math.log(a / b)
        elif a is not None and b is not None:
            out[dates[i]] = a - b
    return out


def country_inputs(catalogue):
    """{iso2: [series_id]} of monthly indicators, by country."""
    out = {}
    for c in catalogue:
        if c["source"] != "eurostat" or (c.get("freq") or "") != "M":
            continue
        geo = c["source_code"].split(".")[-1]
        if len(geo) == 2 and geo.isalpha():
            out.setdefault(geo.upper(), []).append(c["series_id"])
    return out


def _eurostat_geo(geo):
    """The panel's own country code for an ISO3 or ISO2 code.

    The rest of Kaiju speaks ISO3; Eurostat speaks ISO2 with its own Greece
    (`EL`). v0.5.0 looked `USA` or `DEU` up in an ISO2 table and answered
    "only 0 monthly indicators" for every three-letter code.
    """
    from .viz import ISO2_TO_ISO3
    g = (geo or "").strip().upper()
    if len(g) == 3:
        back = {v: k for k, v in ISO2_TO_ISO3.items()}
        g = back.get(g, g)
    return {"GR": "EL", "GB": "UK"}.get(g, g)


def coverage(catalogue=None):
    """What the nowcast can and cannot reach, stated plainly."""
    cat = catalogue or read.catalog(limit=100000)
    inputs = country_inputs(cat)
    annual = {c["source_code"].split(".")[0] for c in cat
              if c["source"] == "worldbank"}
    usable = sorted(k for k, v in inputs.items() if len(v) >= MIN_INDICATORS)
    return {
        "economies_with_monthly_inputs": len(inputs),
        "economies_nowcastable": len(usable),
        "economies_with_annual_aggregates": len(annual),
        "countries": usable,
        "limitation": (
            "A dynamic factor model needs monthly indicators. Kaiju holds them "
            "for %d economies and annual aggregates for %d. The economies with "
            "no free forecast are very nearly the economies with no monthly "
            "inputs, so the nowcast cannot stand in where forecasts are "
            "absent - the binding constraint is input data, not method."
            % (len(inputs), len(annual))),
        "is_nowcast": True,
        "never_consensus": ("This is Kaiju's own model output. It is not a "
                            "survey, not a market expectation, and not a "
                            "consensus."),
    }


def factor_for(geo, catalogue=None, as_of=None, max_indicators=16):
    """One common activity factor for a country, or None with a reason.

    Pure in `(store, as_of)` like everything else that reads the store.
    """
    import numpy as np
    import pandas as pd
    from statsmodels.tsa.statespace.dynamic_factor_mq import DynamicFactorMQ

    as_of = as_of or _dt.date.today()
    cat = read.catalog(limit=100000) if catalogue is None else catalogue   # [] is a catalogue, not "read the store"
    panel_of = country_inputs(cat)
    code = _eurostat_geo(geo)
    inputs = panel_of.get(code, [])
    if not inputs:
        # Not "0 indicators": this economy is outside the panel the nowcast is
        # built from, and saying which panel is the useful answer.
        return {"geo": geo, "factor": None,
                "why": "no nowcast for %s: the nowcast is built from "
                       "Eurostat's monthly indicator panel, which covers %d "
                       "economies (%s)" % (geo, len(panel_of),
                                           ", ".join(sorted(panel_of)))}
    if len(inputs) < MIN_INDICATORS:
        return {"geo": geo, "factor": None,
                "why": "only %d monthly indicators; %d are needed"
                       % (len(inputs), MIN_INDICATORS)}
    inputs = inputs[:max_indicators]
    panel = read.panel_as_of(inputs, as_of)
    by_id = {c["series_id"]: c for c in cat}

    cols = {}
    for sid in inputs:
        g = _growth(panel.get(sid) or {})
        if len(g) >= MIN_MONTHS:
            cols[by_id[sid]["source_code"]] = pd.Series(
                {pd.Timestamp(d): v for d, v in g.items()})
    if len(cols) < MIN_INDICATORS:
        return {"geo": geo, "factor": None,
                "why": "only %d indicators have %d months of history"
                       % (len(cols), MIN_MONTHS)}

    df = pd.DataFrame(cols).sort_index()
    df = df.loc[df.index >= df.dropna(how="all").index[0]]
    # Standardise: a factor model over series on different scales would be
    # dominated by whichever one happens to be noisiest.
    std = df.std().replace(0, np.nan)
    z = (df - df.mean()) / std
    z = z.dropna(axis=1, how="all")
    if z.shape[1] < MIN_INDICATORS or len(z) < MIN_MONTHS:
        return {"geo": geo, "factor": None, "why": "panel too thin after "
                                                   "standardising"}
    try:
        model = DynamicFactorMQ(z, factors=1, factor_orders=2,
                                idiosyncratic_ar1=True, standardize=False)
        res = model.fit(maxiter=MAX_ITER, disp=False)
        f = res.factors.smoothed.iloc[:, 0]
    except Exception as e:
        return {"geo": geo, "factor": None,
                "why": "%s: %s" % (type(e).__name__, str(e)[:120])}

    # **Orient the factor.** A dynamic factor model is identified only up to
    # sign, so the raw factor is as likely to mean "activity down" as
    # "activity up" - and a reader shown -0.44 will read it as weakness either
    # way. Sign it so it moves with the average of its own standardised
    # inputs, which are growth rates, making "higher means expanding" true
    # rather than accidental.
    bench = z.mean(axis=1)
    aligned = pd.concat([f, bench], axis=1).dropna()
    if len(aligned) > 2:
        c = aligned.iloc[:, 0].corr(aligned.iloc[:, 1])
        if c is not None and math.isfinite(c) and c < 0:
            f = -f

    series = {d.date(): float(v) for d, v in f.items() if math.isfinite(v)}
    if not series:
        return {"geo": geo, "factor": None, "why": "the model produced no "
                                                   "usable factor"}
    latest = max(series)
    return {
        "geo": geo,
        "factor": series,
        "latest": {"ref_date": latest.isoformat(), "value": series[latest]},
        "indicators": list(z.columns),
        "n_indicators": z.shape[1],
        "n_months": len(z),
        "window_from": z.index[0].date().isoformat(),
        "window_to": z.index[-1].date().isoformat(),
        "estimated_as_of": as_of.isoformat(),
        "model": "statsmodels DynamicFactorMQ, 1 factor, order 2, "
                 "idiosyncratic AR(1); factor signed so higher means "
                 "expanding",
        "is_nowcast": True,
        "label": "Kaiju's own nowcast - not a survey, not a market "
                 "expectation, not a consensus",
    }


def track_record(geo, catalogue=None, as_of=None, factor=None):
    """How well the factor has tracked the annual outturn it stands in for.

    The map requires a nowcast's record to be exposed rather than assumed. A
    factor with no demonstrated relationship to the thing it proxies is not a
    nowcast, it is a number.
    """
    cat = read.catalog(limit=100000) if catalogue is None else catalogue   # [] is a catalogue, not "read the store"
    fac = factor or factor_for(geo, catalogue=cat, as_of=as_of)
    if not fac or not fac.get("factor"):
        return {"geo": geo, "scored": False,
                "why": (fac or {}).get("why", "no factor")}

    iso3 = ISO2_TO_ISO3.get(geo.upper())
    target = None
    for c in cat:
        if c["source"] == "worldbank" and iso3 and \
                c["source_code"] == "%s.NY_GDP_MKTP_KD_ZG" % iso3:
            target = c["series_id"]
            break
    if target is None:
        return {"geo": geo, "scored": False,
                "why": "no annual GDP growth series to score against"}

    annual = read.panel_as_of([target], as_of or _dt.date.today()).get(target) or {}
    yearly = {}
    for d, v in fac["factor"].items():
        yearly.setdefault(d.year, []).append(v)
    mean_factor = {y: sum(v) / len(v) for y, v in yearly.items() if len(v) >= 6}
    pairs = [(mean_factor[d.year], v) for d, v in annual.items()
             if d.year in mean_factor]
    if len(pairs) < 8:
        return {"geo": geo, "scored": False,
                "why": "only %d overlapping years; at least 8 are needed"
                       % len(pairs)}
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    n = len(pairs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return {"geo": geo, "scored": False, "why": "no variance to score"}
    r = sum((x - mx) * (y - my) for x, y in pairs) / math.sqrt(sxx * syy)
    return {
        "geo": geo, "scored": True, "years": n, "correlation": r,
        "target": "World Bank real GDP growth",
        "verdict": ("tracks the outturn well" if abs(r) >= 0.6 else
                    "tracks the outturn loosely" if abs(r) >= 0.35 else
                    "shows little relationship to the outturn - treat the "
                    "factor as an activity read, not a GDP proxy"),
        "is_nowcast": True,
    }


# Only the economies Kaiju actually holds monthly indicators for.
ISO2_TO_ISO3 = {
    "AT": "AUT", "BE": "BEL", "CH": "CHE", "CZ": "CZE", "DE": "DEU",
    "DK": "DNK", "EL": "GRC", "ES": "ESP", "FI": "FIN", "FR": "FRA",
    "HU": "HUN", "IE": "IRL", "IT": "ITA", "NL": "NLD", "NO": "NOR",
    "PL": "POL", "PT": "PRT", "RO": "ROU", "SE": "SWE", "TR": "TUR",
}
