"""The relationship library, and the third yardstick: a fit that broke.

The map left this "not yet sharp enough to ticket" with four questions
attached. Answering them is what this module is:

  **How are links proposed?** Three ways, and the provenance is recorded per
  link because they are not equally trustworthy: `asserted` by the owner
  (permanent), `implied` by an input-output coefficient, and `discovered`
  statistically. Discovery is the weakest and is gated hardest.

  **What stops a decayed fit generating false alarms?** A stability gate. A
  relationship must hold in *both halves* of its history before it is allowed
  to break in the present. A fit that only ever worked in one half was never a
  relationship, and firing on it manufactures exactly the confident,
  unexplainable alert the design exists to avoid.

  **When does it refit?** Never silently. A fit carries the vintage window it
  was estimated on, and a refit creates a *new* fit rather
  than mutating the old one, so a rewind shows the fit as it stood or shows
  none.

  **How is a broken relationship distinguished from a fit that was never real?**
  That is the stability gate above, plus a minimum sample and an out-of-sample
  half. It is the whole difference between this yardstick and data dredging.

**Multiple testing is taken seriously.** Discovery over ~4,000 series is
~8 million pairs, which would produce thousands of beautiful spurious
correlations. So discovery is **not** run over the open universe: candidate
pairs must share a peer group, a country, or an asserted edge. That is the same
argument a design decision makes for gating impulse responses on the I-O
coefficient - the hypothesis must be pre-specified by structure rather than
found by search.

Methods are ordinary ones: Pearson correlation of aligned changes for the fit,
and a Fisher z-test for whether the recent window differs from the estimation
window. Nothing here is invented where a standard exists.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import math
import os

from . import indicators, read


def places_for(catalogue, as_of=None):
    """`{series_id: ISO3}` from the entity graph's `located_in` links that were still open at `as_of` (today when not
    given). Links made later are kept, as everywhere structure is read: the graph was built in August 2026.

    Returns `{}` rather than raising when the graph cannot be opened - the UI
    process owns that file, so a command-line refit while the server is up
    would otherwise fail outright instead of falling back to the structural
    grouping it had before.
    """
    try:
        from . import ontology
        con = ontology.connect()
    except Exception:
        return {}
    try:
        rows = con.execute("""
            SELECT l.series_id, n.code FROM series_link l
            JOIN node n USING (node_id)
            WHERE n.node_type = 'country' AND l.valid_to > ?
            """, [as_of or _dt.date.today()]).fetchall()
    except Exception:
        return {}
    finally:
        try:
            con.close()
        except Exception:
            pass
    return {int(sid): code for sid, code in rows}

ROOT = os.environ.get("KAIJU_DATA", os.path.expanduser(os.path.join("~", "kaiju-data")))
LIBRARY = os.path.join(ROOT, "relationships.json")

# A fit needs this many aligned observations before it is a fit at all -
# **scaled to the calendar being fitted on**. A flat sixty was five years of
# monthly data and sixty years of annual, so annual relationships were being
# refused for being annual rather than for being weak.
MIN_PAIRS = 60
MIN_PAIRS_BY_FREQ = {"D": 120, "W": 80, "M": 60, "Q": 28, "A": 20}
# Coarser wins when two calendars meet, because you cannot invent the months
# an annual series never had.
_FREQ_RANK = {"D": 0, "W": 1, "M": 2, "Q": 3, "A": 4}


def _min_pairs(freq_a, freq_b):
    coarser = max((freq_a or "M", freq_b or "M"),
                  key=lambda f: _FREQ_RANK.get((f or "M").upper(), 2))
    return MIN_PAIRS_BY_FREQ.get((coarser or "M").upper(), MIN_PAIRS)


def _period_key(d, freq):
    """The period an observation belongs to, at the given frequency."""
    f = (freq or "M").upper()
    if f == "A":
        return (d.year,)
    if f == "Q":
        return (d.year, (d.month - 1) // 3)
    if f == "M":
        return (d.year, d.month)
    return (d.year, d.month, d.day)


def _resample(series, freq):
    """Period-end value per period. The usual convention for an index or a
    stock, and the one that does not invent a within-period path."""
    out = {}
    for d in sorted(series):
        out[_period_key(d, freq)] = series[d]
    return out
# ...and this correlation, in both halves, before it is a relationship.
MIN_ABS_R = 0.45
# The recent window a break is measured over, **in periods of the pair's own
# calendar**. A flat 26 is half a year of weekly data and twenty-six YEARS of
# annual data, so an annual relationship could never have a recent window at
# all - it was being asked for more history than the series has.
RECENT = 26
RECENT_BY_FREQ = {"D": 60, "W": 26, "M": 24, "Q": 8, "A": 5}


def _recent(freq_a, freq_b):
    coarser = max((freq_a or "M", freq_b or "M"),
                  key=lambda f: _FREQ_RANK.get((f or "M").upper(), 2))
    return RECENT_BY_FREQ.get((coarser or "M").upper(), RECENT)
# How far apart the halves' correlations may be and still count as stable.
MAX_HALF_GAP = 0.35


def _align(a, b, freq_a=None, freq_b=None):
    """Aligned change series for two {date: value} maps.

    Both are resampled onto the **coarser** of the two calendars first. Without
    that step a monthly series and an annual one shared no dates at all, and
    the pair was dropped as though it had no relationship rather than no
    common calendar.
    """
    fa = (freq_a or "M").upper()
    fb = (freq_b or "M").upper()
    coarse = fa if _FREQ_RANK.get(fa, 2) >= _FREQ_RANK.get(fb, 2) else fb
    ra, rb = _resample(a, coarse), _resample(b, coarse)
    common = sorted(set(ra) & set(rb))
    if len(common) < _min_pairs(fa, fb) + 1:
        return [], []
    xs = [ra[d] for d in common]
    ys = [rb[d] for d in common]
    dx = [xs[i] - xs[i - 1] for i in range(1, len(xs))]
    dy = [ys[i] - ys[i - 1] for i in range(1, len(ys))]
    return dx, dy


def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy)


def _fisher_z(r, n):
    """Fisher's transform, with its standard error. Undefined at |r| = 1."""
    r = max(-0.999999, min(0.999999, r))
    return 0.5 * math.log((1 + r) / (1 - r)), 1.0 / math.sqrt(max(n - 3, 1))


def break_test(r_fit, n_fit, r_now, n_now):
    """Two-sided p that the recent correlation differs from the fitted one."""
    z1, se1 = _fisher_z(r_fit, n_fit)
    z2, se2 = _fisher_z(r_now, n_now)
    se = math.sqrt(se1 ** 2 + se2 ** 2)
    if se <= 0:
        return 1.0, 0.0
    z = (z1 - z2) / se
    return math.erfc(abs(z) / math.sqrt(2.0)), z


# Which families are worth crossing a border for. Ranking economy pairs by
# input-output weight and taking the top N looked prudent and was wrong: it put
# the United States and Japan below the cutoff, because the sum of `a_ij` is
# dominated by pairs with a few enormous coefficients (US-Ireland) rather than
# by economies that matter to each other broadly.
#
# Narrowing the FAMILIES instead of the ECONOMIES is the better trade. "US
# prices against Japanese activity" is a real hypothesis; "US agriculture
# against Japanese money supply" is noise wearing the same clothes, and paying
# for it in the multiple-testing budget buys nothing.
MACRO_CORE = ("prices", "activity", "rates", "trade", "fx", "labour")


def _linked_countries(con=None):
    """Economy pairs the input-output table says are actually connected.

    This is the design's discipline moved up a layer. That decision gated
    sector impulse responses on `a_ij` so the hypothesis would be
    **pre-specified by the table rather than data-mined**; the same argument
    applies to "does US inflation move Japanese activity", and until FIGARO
    landed there was no inter-country structure in the store to gate it on. So
    the rule defaulted to string matching, and nobody went back.

    Returns `{(ISO3, ISO3): weight}`, strongest first when sorted.
    """
    from . import ontology, viz
    own = con is None
    try:
        con = con or ontology.connect()
    except Exception:
        return {}
    try:
        rows = con.execute("""
            SELECT substr(source_id, 8, 2), substr(target_id, 8, 2), sum(value)
            FROM %s
            WHERE layer = 'derived' AND superseded_at IS NULL
              AND edge_type = 'supplies_to'
              AND substr(source_id, 8, 2) <> substr(target_id, 8, 2)
            GROUP BY 1, 2""" % ontology.live_table(con)).fetchall()
    except Exception:
        return {}
    finally:
        if own:
            con.close()
    # FIGARO codes economies with two letters and Kaiju's country nodes are
    # ISO3, so the two halves of the graph do not join without this.
    extra = {"UK": "GBR", "EL": "GRC"}
    out = {}
    for a, b, w in rows:
        ia = extra.get(a) or viz.ISO2_TO_ISO3.get(a)
        ib = extra.get(b) or viz.ISO2_TO_ISO3.get(b)
        if not ia or not ib or ia == ib:
            continue
        key = (ia, ib) if ia < ib else (ib, ia)
        out[key] = out.get(key, 0.0) + float(w or 0.0)
    return out


def _representatives(catalogue, places, families):
    """One series per (economy, indicator family), the deepest one.

    Collapsing to a representative is what makes crossing borders affordable:
    the United States holds 6,500 series and Japan 800, and pairing them
    wholesale is five million tests of nothing. One series per family turns
    that into a question about economies - "US prices against Japanese
    activity" - which is the question actually being asked.

    Depth decides the representative, never popularity: relevance is never a
    scoping filter, and the longest history is the one most able to say
    whether today is unusual.
    """
    best = {}
    for c in catalogue:
        sid = c["series_id"]
        fam = families.get(sid)
        place = places.get(sid)
        if not fam or not place:
            continue
        key = (place, fam)
        n = c.get("n_obs") or 0
        if key not in best or n > best[key][1]:
            best[key] = (sid, n)
    return {k: v[0] for k, v in best.items()}


def candidate_pairs(catalogue, max_per_group=40, places=None, families=None,
                    con=None):
    """Pairs worth testing at all - never the open universe.

    Three structural proposals, and the third is the one the system exists for:

      1. **the same identifier shape within a source** - the original rule,
         kept because it finds real within-source detail;
      2. **one economy across indicator families** - US prices against US
         activity, which the original rule could not express because the two
         come from different string shapes and sometimes different sources;
      3. **two economies the input-output table says are connected**, across
         families - US prices against Japanese activity.

    Testing every pair of 12,269 series would be 75 million tests returning
    thousands of lovely nonsense correlations, which is why every one of these
    is gated on structure that was published by somebody else.
    """
    pairs, seen = [], set()

    def add(a, b):
        if a == b:
            return
        key = (a, b) if a < b else (b, a)
        if key not in seen:
            seen.add(key)
            pairs.append(key)

    # 1. the original within-source grouping
    by_leaf, by_head = {}, {}
    for c in catalogue:
        code = c["source_code"]
        if "." not in code:
            continue
        head, leaf = code.split(".", 1)
        by_leaf.setdefault((c["source"], leaf), []).append(c["series_id"])
        by_head.setdefault((c["source"], head), []).append(c["series_id"])
    for group in list(by_leaf.values()) + list(by_head.values()):
        ids = sorted(group)[:max_per_group]
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                add(a, b)

    # 2 and 3 need to know where a series is and what it measures.
    if places is None or families is None:
        return pairs
    rep = _representatives(catalogue, places, families)
    if not rep:
        return pairs

    by_place = {}
    for (place, fam), sid in rep.items():
        by_place.setdefault(place, {})[fam] = sid

    # 2. one economy, across families
    for fams in by_place.values():
        ids = sorted(fams.items())
        for i, (_fa, a) in enumerate(ids):
            for _fb, b in ids[i + 1:]:
                add(a, b)

    # 3. two connected economies. Same family first - "US prices against
    # Japanese prices" - then across families for the most strongly linked,
    # because that budget is the one that has to be spent carefully.
    linked = _linked_countries(con)
    ordered = sorted(linked.items(), key=lambda kv: -kv[1])
    for (ca, cb), _w in ordered:
        fa, fb = by_place.get(ca), by_place.get(cb)
        if not fa or not fb:
            continue
        for fam in set(fa) & set(fb):
            add(fa[fam], fb[fam])
        for name_a, a in fa.items():
            if name_a not in MACRO_CORE:
                continue
            for name_b, b in fb.items():
                if name_b != name_a and name_b in MACRO_CORE:
                    add(a, b)
    return pairs


def fit_all(as_of=None, catalogue=None, panel=None, limit_pairs=40000):
    """Estimate the library as of a date. Pure in `(store, as_of)`.

    Every fit records the window it was estimated on, so a rewind can show the
    relationship as it stood then - a design decision applied to fitted
    parameters, not just to observations.
    """
    as_of = as_of or _dt.date.today()
    cat = catalogue or read.catalog(limit=200000)
    by_id = {c["series_id"]: c for c in cat}
    # Where a series is and what it measures. Without these the candidate
    # rule falls back to matching identifier strings inside one source, which
    # is how US CPI came to be untestable against anything Japanese.
    pairs = candidate_pairs(cat, places=places_for(cat, as_of=as_of),
                            families=indicators.classify(cat))[:limit_pairs]
    ids = sorted({i for p in pairs for i in p})
    data = panel if panel is not None else read.panel_as_of(ids, as_of)

    fits = []
    for a, b in pairs:
        sa, sb = data.get(a), data.get(b)
        if not sa or not sb:
            continue
        fa = (by_id[a].get("freq") or "M")
        fb = (by_id[b].get("freq") or "M")
        dx, dy = _align(sa, sb, fa, fb)
        n = len(dx)
        if n < _min_pairs(fa, fb):
            continue
        half = n // 2
        r1 = pearson(dx[:half], dy[:half])
        r2 = pearson(dx[half:], dy[half:])
        r = pearson(dx, dy)
        if r is None or r1 is None or r2 is None:
            continue
        # The stability gate. Both halves must agree that a relationship
        # exists, and roughly on its strength. This is what separates a
        # relationship from a coincidence that happened to survive one epoch.
        if abs(r1) < MIN_ABS_R or abs(r2) < MIN_ABS_R:
            continue
        if r1 * r2 < 0 or abs(abs(r1) - abs(r2)) > MAX_HALF_GAP:
            continue
        fits.append({
            "a": a, "b": b,
            "a_code": "%s/%s" % (by_id[a]["source"], by_id[a]["source_code"]),
            "b_code": "%s/%s" % (by_id[b]["source"], by_id[b]["source_code"]),
            "a_title": by_id[a].get("title"), "b_title": by_id[b].get("title"),
            "r": r, "r_first_half": r1, "r_second_half": r2, "n": n,
            "provenance": "discovered",
            "fitted_as_of": as_of.isoformat(),
        })
    return fits


def breaks(as_of=None, fits=None, catalogue=None, panel=None):
    """Relationships that held for years and are not holding now."""
    as_of = as_of or _dt.date.today()
    cat = catalogue or read.catalog(limit=200000)
    if fits is None:
        # The saved library was fitted on everything known today; a past date
        # must not test the pairs that turned out stable through today.
        fits = (load() if as_of >= _dt.date.today() else None) or fit_all(
            as_of, catalogue=cat, panel=panel)
    ids = sorted({f["a"] for f in fits} | {f["b"] for f in fits})
    data = panel if panel is not None else read.panel_as_of(ids, as_of)

    by_id = {c["series_id"]: c for c in cat}
    out = []
    for f in fits:
        sa, sb = data.get(f["a"]), data.get(f["b"])
        if not sa or not sb:
            continue
        fa = (by_id.get(f["a"], {}).get("freq") or "M")
        fb = (by_id.get(f["b"], {}).get("freq") or "M")
        recent = _recent(fa, fb)
        dx, dy = _align(sa, sb, fa, fb)
        if len(dx) < _min_pairs(fa, fb) + recent:
            continue
        r_now = pearson(dx[-recent:], dy[-recent:])
        if r_now is None:
            continue
        # The fit excludes the recent window, so the comparison is not a
        # window against a superset of itself.
        r_fit = pearson(dx[:-recent], dy[:-recent])
        if r_fit is None or abs(r_fit) < MIN_ABS_R:
            continue
        if abs(r_now) >= abs(r_fit):
            continue           # strengthened, not broken

        # **The null is the pair's own history of rolling correlations, not its
        # full-sample correlation.** A Fisher z-test against the full-sample
        # figure called 629 of 923 relationships broken - because correlation
        # between series driven by a common cycle falls *mechanically* whenever
        # that cycle is quiet, and idiosyncratic noise takes over. Every US
        # state's insured unemployment rate does this together. Firing on it
        # would flood the home screen with a statistical artefact wearing the
        # costume of a finding. Asking instead "how often has this pair been
        # this decoupled before?" prices those quiet spells in, because they
        # are already in the history.
        hist = []
        # Stepped in the pair's own periods, and by one period rather than
        # four when the series is short - an annual pair has thirty-five
        # observations, and a stride of four leaves too few windows to price
        # anything with.
        floor = _min_pairs(fa, fb)
        stride = 4 if len(dx) > 400 else 1
        for end in range(floor, len(dx) - recent, stride):
            r_w = pearson(dx[end - recent:end], dy[end - recent:end])
            if r_w is not None:
                hist.append(r_w)
        # Fewer windows than this and the empirical p cannot resolve anything
        # worth acting on: with ten windows the smallest possible p is 1/11.
        if len(hist) < 12:
            continue
        # One-sided: a relationship that decoupled, measured in the same
        # direction the fit runs.
        sign = 1.0 if r_fit >= 0 else -1.0
        at_least = sum(1 for h in hist if sign * h <= sign * r_now)
        p_emp = (1.0 + at_least) / (1.0 + len(hist))
        p_z, z = break_test(r_fit, len(dx) - recent, r_now, recent)
        out.append(dict(f, r_recent=r_now, r_fitted=r_fit,
                        p=p_emp, p_parametric=p_z, z=z,
                        n_windows=len(hist), recent_periods=recent))
    out.sort(key=lambda f: (f["p"], -abs(f["r_fitted"] - f["r_recent"])))
    return out


def save(fits, path=None):
    path = path or LIBRARY
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"fitted_at": _dt.date.today().isoformat(), "fits": fits},
                  fh)
    os.replace(tmp, path)
    return len(fits)


def load(path=None):
    try:
        with open(path or LIBRARY, encoding="utf-8") as fh:
            return (json.load(fh) or {}).get("fits") or []
    except (OSError, ValueError):
        return []
