"""The anomaly scan: what just moved that shouldn't have.

A design decision makes this the home screen, and decision 4 gives it four
yardsticks. Two are honest today and two are not, so two are shipped:

  own_history   a series against its own past, seasonally differenced
  peers         a series against its cross-section this period
  relationship  a fit that held for years and is not holding now, gated by
                kaiju/relationships.py's stability test

  consensus     an outturn against what was projected before the year began,
                where a free forecast archive exists at all - see
                kaiju/consensus.py. It covers a minority of economies and says
                so; where there is no forecast it says nothing rather than
                substituting a model and calling it consensus.

Every tile states which yardstick produced it and which baseline it used, so a
missing yardstick is visible rather than silently absent.

**Purity: a scan is a pure function of (store, as_of).**
No wall-clock, no caches, no ranker state. Everything below reads the store as
of a date and nothing else, which is what makes a backtest of the ranker
possible at all.

Methods are established ones, per the standing principle: seasonal differencing,
a median/MAD robust z-score (Hampel), and Benjamini-Hochberg FDR control -
*weighted* BH in the form of Genovese, Roeder & Wasserman, "False discovery
control with p-value weighting", Biometrika 93:509-524 (2006), which is
conservative and so cannot inflate the false-discovery rate by weighting.

Pure ASCII by project convention.
"""

import datetime as _dt
import math
import re

from . import (calendar as _cal, consensus, credibility as _cred,
               family as _family, indicators as _indicators,
               profile as _profile, read, registry, relationships,
               transform as _tf)
from .family import Context, Family

# Minimum history before a series is allowed to generate an anomaly at all.
MIN_OBS = 24
# Periods per year, for seasonal differencing.
SEASON = {"D": 0, "W": 52, "M": 12, "Q": 4, "A": 0}
# How far back a baseline looks, in periods. Deliberately long: an empirical
# p-value cannot resolve below 1/(n+1), so a short baseline caps how much
# evidence a series is allowed to claim no matter what it does.
BASELINE = 1000

# A design decision: weights come from the `epistemic` axis, never from the
# tier. Values are a first calibration, deliberately not treated as settled -
# the map says they are an empirical question once a scan has a false-positive
# record to look at.
EPISTEMIC_WEIGHT = {"strong": 1.3, "adequate": 1.0, "consume_only": 0.7,
                    "contested": 0.5, "unvalidated": 0.4}

# Decision 6: a fixed share of the surface is permanently reserved for
# high-|z|, low-reach items. Personalisation must not be able to close the door
# the system exists to hold open.
SERENDIPITY_SHARE = 0.30

# Mirrors relationships.RECENT, for the tile text.
RECENT_LABEL = 26


def _median(xs):
    s = sorted(xs)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _mad(xs, med):
    dev = [abs(x - med) for x in xs]
    m = _median(dev)
    # 1.4826 makes MAD a consistent estimator of sigma for normal data.
    return (m or 0.0) * 1.4826


def _transform(values, freq, unit):
    """Series -> the changes an anomaly is measured on.

    Seasonal differencing where the frequency has a season, first differencing
    otherwise. Rates, spreads and balances are differenced in levels; strictly
    positive quantities in logs, so a 10% move means the same thing at any
    scale. Getting this wrong makes every large economy look calm and every
    small one hysterical.
    """
    # The one shared rule (`kaiju.transform`). This copy kept the old four-unit list after the other two copies
    # were folded in, so 2,500-odd series already in % or rates were log-differenced here and `index` was not
    # (paper audit, 2026-12-10).
    from . import transform as _xf
    return _xf.transform(values, freq, unit)


def _norm_sf(z):
    """Two-sided p-value for a standard normal. math.erfc is exact enough."""
    return math.erfc(abs(z) / math.sqrt(2.0))


# A baseline needs this many *distinct* values before it has a scale at all.
MIN_DISTINCT = 10


def _robust_z(changes):
    """(z, p, baseline_n) for the latest change against its own history.

    **The p-value is empirical, not normal.** The first version scored the
    latest change as a normal deviate and produced z = -7,942 on Puerto Rico's
    claims, because MAD collapses to nearly zero on a series that sits still
    for long stretches - and a normal p-value at that z is exactly 0.0, so
    everything cleared FDR and the ranking became a list of degenerate series.

    The empirical form asks the only question that survives fat tails and a
    collapsed scale: how often has this series moved at least this much
    before? Its floor is 1/(n+1), so no single observation can claim more
    evidence than the length of the record supports. That is a standard
    permutation-style p-value, not an invention.
    """
    if len(changes) < MIN_OBS:
        return None, None, 0
    hist = changes[-BASELINE:-1] if len(changes) > BASELINE else changes[:-1]
    if len(hist) < MIN_OBS - 1:
        return None, None, 0
    if len(set(hist)) < MIN_DISTINCT:
        # Mostly-constant history has no scale to be surprising against, and
        # pretending otherwise is where the absurd scores came from.
        return None, None, len(hist)
    med = _median(hist)
    last = changes[-1]
    if last == med:
        return None, None, len(hist)
    # Scale floor. MAD alone collapses toward zero on a series that sits still
    # between occasional jumps, and dividing by it manufactures significance
    # out of arithmetic. The floor is a fraction of the series' own typical
    # absolute move, so it scales with the series rather than being an
    # arbitrary constant.
    typical = _median([abs(h) for h in hist]) or 0.0
    sd = max(_mad(hist, med), 0.10 * typical)
    if not sd:
        return None, None, len(hist)

    dev = abs(last - med)
    at_least = sum(1 for h in hist if abs(h - med) >= dev)
    # **The empirical rate is the p-value, and it is also what the tile says.**
    # An earlier version scored FDR on the normal tail of the robust z because
    # it resolves more finely, and produced tiles reading "rose 50 sigma; a
    # move this large has happened in 9.3% of its own history" - both printed
    # side by side, one of them false. MAD collapses on a series that sits
    # still between jumps, so the normal tail manufactures evidence the record
    # plainly contradicts. Where the two disagree the record wins, and the cost
    # is that short series simply cannot claim much evidence. That is a true
    # statement about short series, not a defect.
    p_emp = (1.0 + at_least) / (1.0 + len(hist))
    z = (last - med) / sd
    return max(-50.0, min(50.0, z)), (p_emp, p_emp), len(hist)


# Moved to `kaiju/family.py` when the second family was extracted, and
# re-exported here because the name is referenced from outside this package.
# The implementation is unchanged.
weighted_bh = _family.weighted_bh


def _peer_group(source, code):
    """Peers are the same measurement across a cross-section.

    DOL's `NY.IC` and `CA.IC` are the same measurement in different places, so
    the group is the code's leaf. Series with no dotted code have no peers,
    which is a fact about the source rather than a failure.
    """
    if "." not in code:
        return None
    leaf = code.rsplit(".", 1)[1]
    return "%s:%s" % (source, leaf)


def _build_consensus(ctx):
    """Outturns against what was actually projected before the year began.

    Unchanged from the inline version it replaces, other than reading its
    inputs off the `Context` instead of off `scan`'s locals.
    """
    cat = ctx.catalogue
    pool = []
    for r in consensus.surprises(ctx.as_of, catalogue=list(cat.values())):
        meta = cat.get(r["actual_series_id"])
        if not meta:
            continue
        src = registry.SOURCES.get(meta["source"], {})
        pool.append({
            "series_id": r["actual_series_id"],
            "source": meta["source"],
            "code": meta["source_code"],
            "title": meta.get("title"),
            "unit": meta.get("unit"),
            "freq": meta.get("freq"),
            "yardstick": "consensus",
            "baseline": r["source_label"],
            "ref_date": r["ref_date"],
            "value": r["actual"],
            "forecast": r["forecast"],
            "error": r["error"],
            "z": 0.0,
            "p": r["p"],
            "p_empirical": r["p"],
            "n_baseline": r["n_history"],
            "thin_history": r["thin_history"],
            "pooled": r.get("pooled", False),
            "tier": src.get("tier", 3),
            "licence": src.get("licence", "unstated"),
            "weight": EPISTEMIC_WEIGHT.get(src.get("epistemic"), 0.8),
        })
    return pool


# How recently a restatement must have arrived to be news. A scan is daily,
# but a revision landing on a Saturday must still be visible on Monday, and a
# source that ingests weekly would otherwise be invisible to this family
# entirely.
REVISION_WINDOW_DAYS = 7
# Distinct past revisions before a series has a revision distribution at all.
# The same argument as MIN_DISTINCT: an empirical p-value cannot resolve below
# 1/(n+1), so a series revised three times cannot claim much whatever it does.
MIN_REVISIONS = 12


def _revision_size(unit, was, now):
    """One restatement, on the scale the rest of the system measures changes.

    `kaiju/transform.py` is the one place the log-versus-difference decision is
    made, and this asks it rather than deciding again - the third such copy is
    how `projections._growth` came to delete 40% of the store.

    A caveat worth stating rather than hiding: for a `diff`-kind series the
    magnitude is in levels, so a series whose level has grown a hundredfold
    would make its old revisions look small and its new ones enormous. That
    does not bite here, because `diff` is reached only for rates, shares,
    spreads and balances, whose scale is stable by construction. A growing
    level is a `log` series and is measured proportionally.
    """
    how = _tf.kind(unit, [was, now])
    if how == "log":
        if was <= 0 or now <= 0:
            return None
        return abs(math.log(now / was))
    return abs(now - was)


def _build_revisions(ctx):
    """What the store changed its mind about, against how much it usually does.

    **The question no other yardstick asks.** Revisions were visible in exactly
    one place before this - `canvas.drift`, per thesis - so a restatement to a
    print nobody had written a canvas about was invisible. `restatements/`
    catches only the narrow case of a *silent* change on a source that does not
    date its revisions, and nothing read it.

    The test is against the series' **own** distribution of past revision
    magnitudes, not an absolute threshold, for the same reason the own-history
    yardstick is empirical: a series that is always revised heavily is not news
    when it is revised heavily.
    """
    cat = ctx.catalogue
    rows = read.revisions(ctx.as_of)
    if not rows:
        return []
    cutoff = ctx.as_of - _dt.timedelta(days=REVISION_WINDOW_DAYS)

    by_series = {}
    for r in rows:
        by_series.setdefault(r["series_id"], []).append(r)

    pool = []
    for sid, events in by_series.items():
        meta = cat.get(sid)
        if not meta:
            continue
        unit = meta.get("unit")
        hist, recent = [], []
        for e in events:
            size = _revision_size(unit, e["was"], e["now"])
            if size is None or not math.isfinite(size) or size <= 0:
                continue
            (recent if e["vintage_date"] > cutoff else hist).append((size, e))
        if not recent or len(hist) < MIN_REVISIONS:
            continue
        sizes = [s for s, _e in hist]
        # The largest single point restated in the window is the claim. A sum
        # across points would let a source that restates a whole decade of
        # small corrections outrank one that materially changed last month.
        size, event = max(recent, key=lambda p: p[0])
        at_least = sum(1 for h in sizes if h >= size)
        p_emp = (1.0 + at_least) / (1.0 + len(sizes))
        refs = sorted(e["ref_date"] for _s, e in recent)
        src = registry.SOURCES.get(meta["source"], {})
        # A dated revision and a silent restatement are the same arithmetic and
        # very different news, so the tile carries which it was.
        kinds = {e["vintage_kind"] for _s, e in recent}
        pool.append({
            "series_id": sid,
            "source": meta["source"],
            "code": meta["source_code"],
            "title": meta.get("title"),
            "unit": unit,
            "freq": meta.get("freq"),
            "yardstick": "revision",
            "baseline": ("%d past revisions of this series" % len(sizes)),
            "ref_date": event["ref_date"].isoformat(),
            "value": event["now"],
            "was": event["was"],
            "revision_size": size,
            "revision_kind": ("published" if kinds == {"published"}
                              else "observed" if kinds == {"observed"}
                              else "mixed"),
            "vintage_date": event["vintage_date"].isoformat(),
            "n_points": len(recent),
            "ref_date_min": refs[0].isoformat(),
            "ref_date_max": refs[-1].isoformat(),
            "z": 0.0,
            "p": p_emp,
            "p_empirical": p_emp,
            "n_baseline": len(sizes),
            "tier": src.get("tier", 3),
            "licence": src.get("licence", "unstated"),
            "weight": EPISTEMIC_WEIGHT.get(src.get("epistemic"), 0.8),
        })
    return pool


def _why_revision(t):
    span = ("" if t["ref_date_min"] == t["ref_date_max"] else
            " spanning %s to %s" % (t["ref_date_min"], t["ref_date_max"]))
    what = {
        "published": "a revision the source dated",
        "observed": ("a SILENT restatement - this source does not date its "
                     "revisions, so the store noticed rather than being told"),
        "mixed": "both dated revisions and silent restatements",
    }[t["revision_kind"]]
    return ("restated %d point%s%s on %s (%s); %s was revised from %.4g to "
            "%.4g, and %.1f%% of this series' own %d past revisions were that "
            "large or larger"
            % (t["n_points"], "" if t["n_points"] == 1 else "s", span,
               t["vintage_date"], what, t["ref_date"], t["was"], t["value"],
               100.0 * t["p_empirical"], t["n_baseline"]))


# Attached series before an entity can be tested for convergence at all.
# Mirrors `min_peers` in the cross-section yardstick, and for the same reason:
# below it there is no share to speak of.
MIN_CONVERGENCE_MEMBERS = 8
# What counts as a member having moved. Deliberately loose - the whole point
# is that no single member need be significant.
CONVERGENCE_HIT_P = 0.10
# Comparable entities needed before an entity can be scored against its type.
MIN_COMPARABLE = 8
# How far apart in size two entities may be and still be comparable. The share
# of members that move is noisier for a small entity than a large one, so a
# country with nine series is not a fair yardstick for one with six thousand.
SIZE_BAND = 2.0
# Distinct measurement families the movers must span before the co-movement is
# a convergence rather than one story counted several times.
#
# **This gate was added after reading the first run's output.** The top hits
# were Guinea and Guyana, and in both cases the moving series were four or five
# IMF monetary aggregates - broad money, base money, currency in circulation -
# which are near-identical by construction. That is the transmission layer's
# own lesson arriving in a new place: *a horizon-0 peak in macro is usually one
# series measured twice.* It is also the single thing worldmonitor's
# convergence detector gets right, requiring three distinct event types before
# it will fire, and `kaiju/indicators.py` already holds the classification to
# do it properly.
MIN_FAMILIES = 2


def _build_convergence(ctx):
    """Many things about one entity moving at once, none of them significant.

    **The question the pooled scan cannot ask.** 12,427 pooled tests set a bar
    only broad correlated moves clear, and on 2026-08-17 nothing cleared it -
    that is a design decision working, not a defect. But 207 countries carry a median
    of 21 series each, and *a fifth of one country's series moving together* is
    a finding the series family structurally cannot report, because each of
    those series on its own is unremarkable.

    **On the combining rule, which is the whole difficulty.** Fisher and
    Stouffer both assume the child p-values are independent, and forty series
    under one country emphatically are not - the same dependence that forced
    Benjamini-Yekutieli on the macro layer. The build plan proposed a
    permutation null over entity membership. That does not survive contact with
    the problem either, and the reason is worth recording: permuting membership
    draws null sets of *uncorrelated* series, so the null is too narrow, the
    observed statistic is inflated by within-entity correlation, and the test
    over-rejects exactly where it matters most.

    **So the null is cross-sectional, which is the peers yardstick's own
    logic.** An entity's share of moving members is compared against the same
    share for other entities of the same type and comparable size. Every
    entity in that comparison carries the same kind of internal correlation, so
    the dependence is in the null as well as in the statistic instead of being
    assumed away. It is the same two-stage question the cross-section yardstick
    asks of a series: who moved unusually for themselves, in a period when
    their comparators did not.

    **Eligibility is a density gate, not a list of node types.** The plan named
    country, indicator, commodity and region. Measured on the store, only two
    commodity nodes carry eight series and sixteen sector nodes do, so a
    hardcoded list would have been wrong in both directions at once. The gate
    says what the list was trying to say.
    """
    if not ctx.series_p:
        return []
    fam_of = _indicators.classify(list(ctx.catalogue.values()))
    con = ctx.ontology()
    rows = con.execute("""
        SELECT sl.series_id, sl.node_id, n.node_type, n.code, n.label
        FROM series_link sl JOIN node n ON n.node_id = sl.node_id
        WHERE n.valid_to >= ?""", [ctx.as_of]).fetchall()

    members = {}
    meta_of = {}
    skipped_iso2 = set()
    for sid, nid, ntype, code, label in rows:
        if sid not in ctx.series_p:
            continue
        # **The ISO2/ISO3 duplication, excluded rather than merged.** The graph
        # holds 285 country nodes of which 21 are two-letter codes duplicating
        # their three-letter twin - `country:US` carries 6,056 series next to
        # `country:USA`'s 5,267, under the same label. That is the unfinished
        # half of the ISO2-to-ISO3 normalisation, which fixed `series_link` and
        # left other tables behind.
        #
        # Left in, one country is tested twice AND sits in its own comparison
        # set, which corrupts the null for every other country of its size.
        # Merging them is a migration of the owner's graph and is not a scan's
        # business, so this excludes them and says so on the block.
        if ntype == "country" and len(code or "") == 2:
            skipped_iso2.add(code)
            continue
        members.setdefault(nid, set()).add(sid)
        meta_of[nid] = (ntype, code, label)
    if skipped_iso2:
        ctx.note("convergence",
                 excluded_iso2=sorted(skipped_iso2),
                 excluded_note=(
                     "these country nodes carry two-letter codes duplicating "
                     "an existing three-letter node for the same country. "
                     "They are excluded from this family so one economy is "
                     "not tested twice and does not pollute its own "
                     "comparison set. The duplication itself is a graph "
                     "defect and wants a migration, not a scan-side rule"))

    # Stage one: every eligible entity's share of moving members.
    scored = []
    for nid, sids in members.items():
        if len(sids) < MIN_CONVERGENCE_MEMBERS:
            continue
        ps = [(s, ctx.series_p[s]) for s in sids]
        hits = [s for s, p in ps if p <= CONVERGENCE_HIT_P]
        fams = {f for f in (fam_of.get(s) for s in hits) if f}
        if len(fams) < MIN_FAMILIES:
            # One story measured several times, not several stories at once.
            continue
        scored.append({
            "node_id": nid, "n": len(ps), "k": len(hits),
            "share": len(hits) / float(len(ps)),
            "hits": hits, "ps": dict(ps), "families": sorted(fams),
        })

    by_type = {}
    for e in scored:
        by_type.setdefault(meta_of[e["node_id"]][0], []).append(e)

    cat = ctx.catalogue
    pool = []
    for e in scored:
        ntype, code, label = meta_of[e["node_id"]]
        # Comparable: same type, size within a factor, and never itself.
        lo, hi = e["n"] / SIZE_BAND, e["n"] * SIZE_BAND
        comparable = [o["share"] for o in by_type[ntype]
                      if o["node_id"] != e["node_id"] and lo <= o["n"] <= hi]
        if len(comparable) < MIN_COMPARABLE:
            # Not scored rather than scored against too little. A commodity
            # layer holding two eligible nodes cannot say which of them is
            # unusual, and saying so is the honest answer.
            continue
        at_least = sum(1 for s in comparable if s >= e["share"])
        p_emp = (1.0 + at_least) / (1.0 + len(comparable))
        # An entity has no single source, so its weight is the mean of its
        # members'. A country measured entirely by contested sources should
        # not borrow the credibility of one that is measured by strong ones.
        ws = [EPISTEMIC_WEIGHT.get(
                  registry.SOURCES.get((cat.get(s) or {}).get("source"),
                                       {}).get("epistemic"), 0.8)
              for s in e["ps"]]
        movers = sorted(e["hits"], key=lambda s: e["ps"][s])[:8]
        pool.append({
            "node_id": e["node_id"],
            "node_type": ntype,
            "code": code,
            "title": label or code,
            "yardstick": "convergence",
            "baseline": ("%d comparable %s entities of similar size"
                         % (len(comparable), ntype)),
            "ref_date": ctx.as_of.isoformat(),
            "n_members": e["n"],
            "n_moved": e["k"],
            "share": e["share"],
            "families": e["families"],
            "members": [{"series_id": s,
                         "code": (cat.get(s) or {}).get("source_code"),
                         "title": (cat.get(s) or {}).get("title"),
                         "p": e["ps"][s]} for s in movers],
            "z": 0.0,
            "p": p_emp,
            "p_empirical": p_emp,
            "n_baseline": len(comparable),
            "tier": 1,
            "licence": "derived",
            "weight": sum(ws) / float(len(ws)) if ws else 0.8,
        })
    return pool


def _why_convergence(t):
    names = ", ".join(m["code"] or str(m["series_id"])
                      for m in t["members"][:4])
    more = ("" if len(t["members"]) <= 4 else
            " and %d more" % (len(t["members"]) - 4))
    return ("%d of its %d series moved unusually at once, across %s (%s%s); "
            "only %.1f%% of %d comparable %s entities had that high a share "
            "this period. This is a JOINT claim - no single member need be "
            "significant on its own, and none of them is being reported as such"
            % (t["n_moved"], t["n_members"], " and ".join(t["families"]),
               names, more, 100.0 * t["p_empirical"], t["n_baseline"],
               t["node_type"]))


# The concepts two or more sources in this store genuinely both measure, and
# the frequency at which they can be compared without a definitional gap doing
# the talking. **Curated, and deliberately so.** The classification ticket
# measured `ISIC-2 -> NAICS-2` at 34.6% unambiguous, so a family built by
# inferring equivalence from `crosswalk.py` would be reporting the
# concordance's own noise as economic news. `consensus.CONCEPTS` establishes
# the pattern: a small hand-checked table, extended when a pair is verified.
#
# Each entry was checked against the store before being added here. Measured
# overlaps at matching frequency: CPI monthly across eurostat/fred/imf/tcmb,
# industrial production and unemployment monthly across eurostat/fred, and
# effective exchange rates monthly across imf/tcmb.
CONTRADICTION_CONCEPTS = {
    "cpi": {"label": "consumer price inflation",
            "pattern": r"consumer price|hicp", "freqs": ("M",)},
    "unemployment": {"label": "unemployment",
                     "pattern": r"unemploy", "freqs": ("M",)},
    "industrial_production": {"label": "industrial production",
                              "pattern": r"industrial production",
                              "freqs": ("M",)},
    "effective_exchange_rate": {"label": "the effective exchange rate",
                                "pattern": r"effective exchange",
                                "freqs": ("M",)},
}
# Overlapping observations before a pair has a disagreement distribution.
MIN_OVERLAP = 24
# Below this share of the series' own scale, two sources are not disagreeing -
# they are the same numbers with a rounding difference.
#
# **This gate exists because the first run shipped a false positive.** IMF and
# TCMB both carry Turkish CPI, and the IMF number IS the TCMB number: their
# median historical gap was 1.9e-16, which is floating-point zero. Against a
# baseline of zero, any difference at all is infinitely unusual, so a gap of
# 3e-05 cleared FDR and the family reported a contradiction between two series
# that are one series.
#
# This is `_robust_z`'s own disease in a new family - "MAD collapses toward
# zero on a series that sits still, and dividing by it manufactures
# significance out of arithmetic" - and it takes the same cure: a floor tied to
# the series' own scale rather than an absolute constant.
#
# A pair excluded here is not silently dropped. Two sources republishing one
# measurement is a real and useful fact about the store - it means the reader
# does not have the two independent witnesses they think they have - so it is
# reported as its own count on the family block.
IDENTICAL_REL = 1e-6


def _build_contradictions(ctx):
    """Two sources measuring the same quantity, disagreeing more than usual.

    **The place this family refuses to go.** `credibility.py` already states
    Kaiju's refusal to adjudicate between two sources, and this inherits it
    exactly: the tile reports the divergence and points at both sides. It never
    merges them, never picks a winner, and never implies one is wrong. Which of
    two official agencies is right is not a question a scan can answer, and a
    family that pretended otherwise would be worse than no family.

    **What is actually compared, and why it is not the levels.** The first
    build compared rate-kind series only, on the ground that two consumer price
    *indices* on different base years cannot be differenced without rebasing
    and rebasing is an assumption the reader did not make. That reasoning is
    right and the restriction was still wrong: measured on the store it
    eliminated the family entirely - 214 concept-country groups formed and
    **none of them had two sources**, because where a genuine cross-source pair
    exists, as for Turkish CPI across IMF and TCMB, both sides are indices.

    The fix is exact rather than approximate. A year-on-year growth rate is
    **invariant to the base year**, because the base cancels in the ratio, so
    two indices can be compared as growth without assuming anything at all.
    So a rate-kind series is compared in levels, where it is already a rate,
    and anything else is compared as its own seasonal growth, via the one
    module that owns that decision. Both sides must be the same kind, or the
    comparison is between two different questions.

    The countries come from the entity graph rather than from parsing each
    source's code format - `series_link` is the store's own join and already
    knows that `ABW.FP_CPI_TOTL_ZG` and `IMF.STA,CPI.ABW...` are both Aruba.
    """
    cat = ctx.catalogue
    con = ctx.ontology()
    country = {}
    # Links valid on the scan date only. Reading closed links too put a
    # Eurostat series in its retired ISO2 country (`country:AT`) and the IMF
    # one in `country:AUT`, so no two sources ever met and the family tested
    # nothing at all (v0.5.0: 0 pairs, every day).
    for sid, nid in con.execute(
            "SELECT series_id, node_id FROM series_link "
            "WHERE node_id LIKE 'country:%' "
            "AND valid_from <= ? AND valid_to > ?",
            [ctx.as_of, ctx.as_of]).fetchall():
        country.setdefault(sid, nid)

    groups = {}
    for sid, meta in cat.items():
        title = (meta.get("title") or "").lower()
        freq = (meta.get("freq") or "").upper()
        place = country.get(sid)
        if not place:
            continue
        # The comparison kind is part of the group key, so a rate is never
        # scored against an index dressed as one.
        how = "rate" if _tf.is_rate(meta.get("unit")) else "growth"
        for name, spec in CONTRADICTION_CONCEPTS.items():
            if freq not in spec["freqs"]:
                continue
            if re.search(spec["pattern"], title):
                groups.setdefault((name, place, freq, how), []).append(sid)
                break

    def comparable(sid, how):
        """The series on the scale two sources can honestly be differenced on."""
        raw = ctx.panel.get(sid) or {}
        if not raw:
            return {}
        if how == "rate":
            return raw
        # Seasonal growth, which cancels the base year. `transform` owns the
        # log-versus-difference decision; asking it here rather than deciding
        # again is the whole reason that module exists.
        return _tf.changes(raw, cat[sid].get("unit"),
                           freq=cat[sid].get("freq"), seasonal=True)

    pool, republished = [], []
    for (name, place, freq, how), sids in groups.items():
        # One series per source. A source carrying two spellings of the same
        # concept would otherwise be scored against itself, which is a
        # different and much less interesting question.
        per_source = {}
        for sid in sids:
            per_source.setdefault(cat[sid]["source"], sid)
        if len(per_source) < 2:
            continue
        srcs = sorted(per_source)
        for i in range(len(srcs)):
            for j in range(i + 1, len(srcs)):
                a, b = per_source[srcs[i]], per_source[srcs[j]]
                pa, pb = comparable(a, how), comparable(b, how)
                shared = sorted(set(pa) & set(pb))
                if len(shared) < MIN_OVERLAP:
                    continue
                usable = [d for d in shared
                          if pa[d] is not None and pb[d] is not None]
                gaps = [abs(pa[d] - pb[d]) for d in usable]
                if len(gaps) < MIN_OVERLAP:
                    continue
                latest, hist = gaps[-1], gaps[:-1]
                # The scale the gap has to be meaningful against, taken from
                # the two series themselves rather than from a constant.
                scale = _median([abs(pa[d]) for d in usable]
                                + [abs(pb[d]) for d in usable]) or 0.0
                typical = _median(hist) or 0.0
                if typical <= IDENTICAL_REL * scale:
                    republished.append((srcs[i], srcs[j], name,
                                        place.split(":", 1)[-1]))
                    continue
                at_least = sum(1 for g in hist if g >= latest)
                p_emp = (1.0 + at_least) / (1.0 + len(hist))
                wa = EPISTEMIC_WEIGHT.get(
                    registry.SOURCES.get(srcs[i], {}).get("epistemic"), 0.8)
                wb = EPISTEMIC_WEIGHT.get(
                    registry.SOURCES.get(srcs[j], {}).get("epistemic"), 0.8)
                d = usable[-1]                  # the date `latest` was measured on (shared may end in a gap)
                pool.append({
                    "series_id": a,
                    "pair": [a, b],
                    "source": srcs[i],
                    "other_source": srcs[j],
                    "code": cat[a]["source_code"],
                    "other_code": cat[b]["source_code"],
                    "title": "%s, %s" % (
                        CONTRADICTION_CONCEPTS[name]["label"],
                        place.split(":", 1)[-1]),
                    "unit": cat[a].get("unit"),
                    "freq": freq,
                    "concept": name,
                    "place": place.split(":", 1)[-1],
                    "compared_as": how,
                    "yardstick": "contradiction",
                    "baseline": ("%d periods where both sources printed"
                                 % len(hist)),
                    "ref_date": d.isoformat(),
                    "value": pa[d],
                    "other_value": pb[d],
                    "gap": latest,
                    "typical_gap": typical,
                    "z": 0.0,
                    "p": p_emp,
                    "p_empirical": p_emp,
                    "n_baseline": len(hist),
                    "tier": max(registry.SOURCES.get(srcs[i], {}).get("tier", 3),
                                registry.SOURCES.get(srcs[j], {}).get("tier", 3)),
                    "licence": "derived",
                    "weight": (wa + wb) / 2.0,
                })
    ctx.note("contradiction",
             republished=[{"sources": [a, b], "concept": c, "place": p}
                          for a, b, c, p in republished],
             republished_note=(
                 "these source pairs carry the same numbers to within "
                 "rounding, so they are one measurement republished rather "
                 "than two independent witnesses. They are excluded from the "
                 "test - against a baseline gap of zero any difference at all "
                 "scores as significant - and reported here because believing "
                 "you have two sources when you have one is worth knowing"))
    return pool


def _why_contradiction(t):
    scale = ("in levels, both being rates already" if t["compared_as"] == "rate"
             else "as year-on-year growth, which cancels the base year so two "
                  "indices can be compared without rebasing either")
    return ("%s and %s both measure %s. Compared %s, they differ by %.4g on "
            "%s (%.4g against %.4g) where they usually differ by %.4g; only "
            "%.1f%% of the %d periods they have both printed were this far "
            "apart. Kaiju does not adjudicate between two sources - both are "
            "named and neither is being called wrong"
            % (t["source"], t["other_source"], t["title"], scale, t["gap"],
               t["ref_date"], t["value"], t["other_value"],
               t["typical_gap"] or 0.0, 100.0 * t["p_empirical"],
               t["n_baseline"]))


# A source is lagging when this share of its series with a learned expectation
# are past due. A share rather than a day count, because a day count cannot
# tell an annual series from a daily one and would call every annual source
# stale every day of the year.
LAGGING_SHARE = 0.50
# How many of a series' most recent reference dates the expectation is learned
# from. The panel carries up to 1,200 points and the median of the last sixty
# gaps is the same answer far more cheaply.
EXPECTATION_POINTS = 60


def _stopped(ctx, sids):
    """The series among `sids` the calendar judges apparently discontinued as of the scan's date."""
    sids = [s for s in set(sids) if ctx.panel.get(s)]
    if not sids:
        return set()
    try:
        came = _cal.arrivals(sids, ctx.as_of)
    except Exception:
        return set()
    out = set()
    for sid in sids:
        dates = sorted(ctx.panel[sid])
        exp = _cal.expectation(dates[-EXPECTATION_POINTS:], as_of=ctx.as_of, arrivals=came.get(sid))
        if exp.get("known") and exp.get("apparently_discontinued"):
            out.add(sid)
    return out


def _coverage(ctx):
    """What this scan could and could not see, beside what it found.

    **The gap is a finding, not a maintenance chore.** A scan reporting that
    nothing cleared FDR while a source has not advanced in nine days is
    confidently wrong in the same way a scan without FDR is, and it is wrong in
    a way the reader cannot detect from the screen. A design decision's staleness
    test already knew how to say this; it was one nav click away, on the upkeep
    screen, where nobody reads it while looking at the home screen.

    Built from the panel the scan already holds. `calendar.overdue` runs its
    own `panel_as_of` over the whole catalogue, and paying for that a second
    time inside a scan that has the panel in hand would be forty seconds spent
    to learn what is already in memory.
    """
    by_source = {}
    # One grouped read over the vintages (~0.4 s for the whole store) so the
    # scan judges lateness by when periods arrive, as `calendar.overdue` does.
    came = _cal.arrivals(list(ctx.catalogue), ctx.as_of)
    for sid, meta in ctx.catalogue.items():
        src = meta.get("source")
        d = by_source.setdefault(src, {
            "source": src, "series": 0, "in_scan": 0, "with_expectation": 0,
            "overdue": 0, "discontinued": 0, "latest_ref_date": None})
        d["series"] += 1
        obs = ctx.panel.get(sid)
        if not obs:
            continue
        d["in_scan"] += 1
        dates = sorted(obs)
        last = dates[-1]
        if d["latest_ref_date"] is None or last > d["latest_ref_date"]:
            d["latest_ref_date"] = last
        exp = _cal.expectation(dates[-EXPECTATION_POINTS:], as_of=ctx.as_of,
                               arrivals=came.get(sid))
        if not exp.get("known"):
            continue
        d["with_expectation"] += 1
        if exp.get("apparently_discontinued"):
            d["discontinued"] += 1
        elif exp.get("overdue"):
            d["overdue"] += 1
            d.setdefault("_late", []).append(exp.get("days_late") or 0)

    rows = []
    for d in by_source.values():
        known = d["with_expectation"]
        d["overdue_share"] = (d["overdue"] / float(known)) if known else None
        # How late, not only that it is late. "Past due" on a daily series is a
        # long weekend; on a monthly one it is a missed release, and a reader
        # cannot tell those apart from a share alone.
        d["median_days_late"] = _median(d.pop("_late", [])) or None
        d["lagging"] = bool(known and d["overdue_share"] >= LAGGING_SHARE)
        if d["latest_ref_date"] is not None:
            d["latest_ref_date"] = d["latest_ref_date"].isoformat()
        rows.append(d)
    rows.sort(key=lambda r: (not r["lagging"], -(r["overdue_share"] or 0)))

    lagging = [r for r in rows if r["lagging"]]
    silent = [r for r in rows if not r["in_scan"]]
    said = "this scan saw %d of %d sources" % (
        sum(1 for r in rows if r["in_scan"]), len(rows))
    if silent:
        said += ("; %s contributed nothing to it"
                 % ", ".join(r["source"] for r in silent[:6]))
    if lagging:
        said += ("; %s past due on more than half their series by their own "
                 "rhythm, so whatever they would have said is not here"
                 % ", ".join(
                     "%s (median %s days late)"
                     % (r["source"],
                        int(r["median_days_late"])
                        if r["median_days_late"] else "?")
                     for r in lagging[:6]))
    if not silent and not lagging:
        said += ", all of them advancing normally"
    return {
        "sources": rows,
        "sources_seen": sum(1 for r in rows if r["in_scan"]),
        "sources_total": len(rows),
        "lagging": [r["source"] for r in lagging],
        "silent": [r["source"] for r in silent],
        "said": said,
        "note": ("staleness is measured per series against its own learned "
                 "arrival interval, never as a day count - a day count cannot "
                 "tell an annual series from a daily one. This is decision "
                 "19's test reported as a finding rather than as upkeep"),
    }


def _families(with_entities=True):
    """Every FDR family the scan runs beside the pooled series scan.

    Constructed per call rather than at import, so a builder defined further
    down this module is resolved by name at the point it is used and the file
    can stay in reading order.
    """
    out = [
        Family(name="consensus",
               question="an outturn against what was actually forecast",
               cadence="annual",
               build=_build_consensus, why=_why,
               unit="forecast errors"),
        Family(name="revision",
               question="a restatement against this series' own revision "
                        "history",
               cadence="whenever a source restates",
               build=_build_revisions, why=_why_revision,
               unit="revised series"),
        Family(name="contradiction",
               question="two sources measuring the same quantity and "
                        "disagreeing by more than they usually do",
               cadence="whenever both sides print",
               build=_build_contradictions, why=_why_contradiction,
               unit="source pairs"),
    ]
    if with_entities:
        out.append(
            Family(name="convergence",
                   question="many series about one entity moving at once",
                   cadence="daily",
                   build=_build_convergence, why=_why_convergence,
                   unit="entities"))
    return out


def scan(as_of=None, q=0.10, limit=60, reach=None, min_peers=8,
         with_relationships=True, with_entities=True):
    """Rank what moved. Pure in `(store, as_of)`.

    `reach` maps series_id -> 0..1 interest weight. Absent, every series has
    equal reach and the serendipity reserve simply has nothing to protect
    against yet.
    """
    as_of = as_of or _dt.date.today()
    # Rewound: only what was retired BY then is out of the scan.
    cat = {c["series_id"]: c for c in read.catalog(
        limit=100000, as_of=as_of if as_of < _dt.date.today() else None)}
    # Forecast archives (SPF, Livingston) hold vintages of forecasts and nothing else;
    # reading one as a time series is reading a forecast curve as a history. Out of
    # every yardstick, and counted so the omission is visible in the result.
    n_before = len(cat)
    cat = {sid: c for sid, c in cat.items() if not registry.is_forecast_archive(c["source"])}
    forecast_archives_excluded = n_before - len(cat)
    if reach is None:
        # Decision 6's declared profile, if there is one. Absent, reach stays
        # uniform and the ranking is purely evidential.
        try:
            reach = _profile.reach_map(list(cat.values())) or None
        except Exception:
            reach = None
    if not cat:
        return {"as_of": as_of.isoformat(), "tiles": [], "tested": 0,
                "note": "the catalogue is empty"}

    panel = read.panel_as_of(sorted(cat), as_of)

    candidates = []
    latest_change = {}
    # The own-history p of every series that had one, whether or not it went on
    # to clear anything. The convergence family asks a question ABOUT these
    # numbers and must read the same ones the home screen was ranked on, or the
    # two screens can disagree about the same series.
    series_p = {}
    for sid, series in panel.items():
        meta = cat.get(sid)
        if not meta or len(series) < MIN_OBS:
            continue
        dates = sorted(series)
        values = [series[d] for d in dates]
        changes = _transform(values, meta.get("freq"), meta.get("unit"))
        if not changes:
            continue
        z, ps, n = _robust_z(changes)
        latest_change[sid] = (changes[-1], dates[-1], z)
        if z is None or ps is None or not math.isfinite(z):
            continue
        p_fdr, p_emp = ps
        series_p[sid] = p_emp
        src = registry.SOURCES.get(meta["source"], {})
        candidates.append({
            "series_id": sid,
            "source": meta["source"],
            "code": meta["source_code"],
            "title": meta.get("title"),
            "unit": meta.get("unit"),
            "freq": meta.get("freq"),
            "yardstick": "own_history",
            "baseline": "latest revised",   # a design decision; see the note below
            "ref_date": dates[-1].isoformat(),
            "value": values[-1],
            "z": z,
            "p": p_fdr,
            "p_empirical": p_emp,
            "n_baseline": n,
            "tier": src.get("tier", 3),
            "licence": src.get("licence", "unstated"),
            "weight": EPISTEMIC_WEIGHT.get(src.get("epistemic"), 0.8),
        })

    # --- yardstick 2: the cross-section --------------------------------------
    groups = {}
    for sid, meta in cat.items():
        if sid not in latest_change:
            continue
        g = _peer_group(meta["source"], meta["source_code"])
        if g:
            groups.setdefault(g, []).append(sid)
    for g, members in groups.items():
        if len(members) < min_peers:
            continue
        # Only peers whose latest period agrees; comparing a state that has
        # reported with one that has not is a comparison of calendars.
        newest = max(latest_change[s][1] for s in members)
        # Compare each peer's move *relative to its own volatility*, not its
        # raw change. Comparing raw changes made Puerto Rico and the Virgin
        # Islands outliers against the 50 states every single week - a
        # permanent structural outlier crowding out actual news. Two-stage
        # standardisation asks the question that matters: who moved unusually
        # for themselves, in a period when their peers did not.
        cohort = [(s, latest_change[s][2]) for s in members
                  if latest_change[s][1] == newest
                  and latest_change[s][2] is not None]
        if len(cohort) < min_peers:
            continue
        vals = [c for _s, c in cohort]
        med = _median(vals)
        sd = _mad(vals, med)
        if not sd:
            continue
        for sid, ch in cohort:
            z = (ch - med) / sd
            if not math.isfinite(z) or abs(z) < 1.0:
                continue
            # Empirical against the cross-section for the same reason as the
            # own-history yardstick: peers are not normal either.
            dev = abs(ch - med)
            at_least = sum(1 for v in vals if abs(v - med) >= dev)
            p_emp_peer = (1.0 + at_least) / (1.0 + len(vals))
            p_peer = p_emp_peer
            z = max(-50.0, min(50.0, z))
            meta = cat[sid]
            src = registry.SOURCES.get(meta["source"], {})
            candidates.append({
                "series_id": sid,
                "source": meta["source"],
                "code": meta["source_code"],
                "title": meta.get("title"),
                "unit": meta.get("unit"),
                "freq": meta.get("freq"),
                "yardstick": "peers",
                "baseline": "cross-section of %d peers in %s, each standardised against its own history first" % (len(cohort), g),
                "ref_date": newest.isoformat(),
                "value": panel[sid][max(panel[sid])],
                "z": z,
                "p": p_peer,
                "p_empirical": p_emp_peer,
                "n_baseline": len(cohort),
                "tier": src.get("tier", 3),
                "licence": src.get("licence", "unstated"),
                "weight": EPISTEMIC_WEIGHT.get(src.get("epistemic"), 0.8),
            })

    # --- yardstick 3: a relationship that stopped holding --------------------
    if with_relationships:
        try:
            fits = relationships.load()
            # A design decision: a fit carries the window it was estimated on,
            # so a rewind must not borrow a fit estimated on later data. Refit
            # rather than lie about what was knowable.
            if fits and as_of < _dt.date.today():
                fits = relationships.fit_all(as_of, catalogue=list(cat.values()),
                                             panel=panel)
            # One tile per series, not per pair. Arkansas' insured
            # unemployment rate decoupled from twelve other states at once and
            # filled the screen with twelve near-identical tiles. "Decoupled
            # from twelve peers" is both one finding and a stronger one.
            best = {}
            for b in relationships.breaks(as_of, fits=fits,
                                          catalogue=list(cat.values()),
                                          panel=panel):
                cur = best.get(b["a"])
                if cur is None or b["p"] < cur["p"]:
                    b = dict(b, also_broke_with=(cur or {}).get("also_broke_with", 0)
                             + (1 if cur else 0))
                    best[b["a"]] = b
                else:
                    cur["also_broke_with"] = cur.get("also_broke_with", 0) + 1
            for b in best.values():
                meta = cat.get(b["a"])
                if not meta:
                    continue
                src = registry.SOURCES.get(meta["source"], {})
                candidates.append({
                    "series_id": b["a"],
                    "source": meta["source"],
                    "code": meta["source_code"],
                    "title": "%s vs %s" % (b["a_title"] or b["a_code"],
                                           b["b_title"] or b["b_code"]),
                    "unit": meta.get("unit"),
                    "freq": meta.get("freq"),
                    "yardstick": "relationship",
                    "baseline": ("fit r=%+.2f over %d periods, both halves "
                                 "agreeing" % (b["r_fitted"], b["n"])),
                    "ref_date": max(panel[b["a"]]).isoformat(),
                    "value": panel[b["a"]][max(panel[b["a"]])],
                    "z": b["z"],
                    "p": b["p"],
                    "p_empirical": b["p"],
                    "n_baseline": b["n_windows"],
                    "recent_periods": b["recent_periods"],
                    "also_broke_with": b.get("also_broke_with", 0),
                    "pair": [b["a_code"], b["b_code"]],
                    "r_fitted": b["r_fitted"],
                    "r_recent": b["r_recent"],
                    "tier": src.get("tier", 3),
                    "licence": src.get("licence", "unstated"),
                    "weight": EPISTEMIC_WEIGHT.get(src.get("epistemic"), 0.8),
                })
        except Exception as e:
            # A yardstick that fails must not take the scan down, but it must
            # not vanish quietly either.
            relationship_error = "%s: %s" % (type(e).__name__, e)
        else:
            relationship_error = None
    else:
        relationship_error = "not requested"

    # --- yardstick 4, and every other family ---------------------------------
    # **Its own FDR family**, exactly as a design decision rules for the I-O
    # edge family: this is a different question asked at a different cadence.
    # Pooled into the daily scan's 2,682 tests, forty-one annual forecast
    # errors could never clear the cutoff and the yardstick would be invisible
    # rather than absent - which is the worst of both.
    #
    # **That argument was never specific to consensus**, so the machinery is
    # not either. `kaiju/family.py` scores every family the same way and
    # `_families()` below is the whole list; adding a question no longer means
    # copying a pool, a step-up and a fallback into this function again.
    ctx = Context(as_of, cat, panel, latest_change, series_p)
    # A series that has stopped is not moving now: its last change can be months old (the 52-week bill, discontinued
    # in February 2001, led a June 2001 scan; five-episode test, 2026-12-10). The calendar's own test decides, the
    # same one the coverage block counts; the series stay in the catalogue and in coverage. Decided before the
    # families run, so a stopped series does not count as a moving member of an economy's convergence either.
    stopped = _stopped(ctx, [c["series_id"] for c in candidates])
    for sid in stopped:
        series_p.pop(sid, None)
    families = {}
    try:
        for fam in _families(with_entities=with_entities):
            families[fam.name] = _family.run(fam, ctx, q=q)
    finally:
        ctx.close()

    consensus_block = families.get("consensus") or {}
    consensus_block["coverage"] = consensus.coverage(
        catalogue=list(cat.values()), as_of=as_of)
    consensus_note = consensus_block.get("error")
    consensus_tiles = consensus_block.get("tiles") or []
    consensus_significant = bool(consensus_block.get("fdr_significant"))

    candidates = [c for c in candidates if c["series_id"] not in stopped]
    tested = len(candidates)
    survivors = weighted_bh(candidates, q=q)
    # An empty home screen is not a useful answer, and neither is a fabricated
    # one. When nothing clears FDR, show the largest moves and say plainly
    # that they did not clear it - the reader can then judge for themselves,
    # which is the whole posture of this system.
    fdr_significant = bool(survivors)
    if not survivors:
        mean_w = (sum(c["weight"] for c in candidates) / float(len(candidates))
                  if candidates else 1.0)
        for c in candidates:
            c["p_weighted"] = min(1.0, c["p"] / (c["weight"] / mean_w))                 if mean_w else c["p"]
            c["q"] = None
        survivors = sorted(candidates, key=lambda c: c["p_weighted"])[:limit * 3]

    # --- ranking, with the serendipity reserve held open ----------------------
    for t in survivors:
        t["reach"] = 1.0 if reach is None else float(reach.get(t["series_id"], 0.0))
        # Evidence first, size second. Ranking on |z| alone let a series with a
        # collapsed scale outrank a genuine move it had no evidence for.
        t["score"] = (-math.log10(max(t["p_weighted"], 1e-12)), abs(t["z"]))
    survivors.sort(key=lambda t: t["score"], reverse=True)

    reserved = int(round(limit * SERENDIPITY_SHARE))
    low_reach = [t for t in survivors if t["reach"] < 0.34]
    rest = [t for t in survivors if t["reach"] >= 0.34]
    tiles = []
    seen = set()
    for t in low_reach[:reserved]:
        tiles.append(t)
        seen.add(id(t))
    for t in rest + low_reach:
        if len(tiles) >= limit:
            break
        if id(t) not in seen:
            tiles.append(t)
            seen.add(id(t))
    tiles.sort(key=lambda t: t["score"], reverse=True)

    # A disputed series must carry its dispute onto the tile. Locked decision
    # 8's rule that the reader always knows which grade of source produced a
    # number applies just as much to a series whose *integrity* is contested as
    # to one that is merely Tier 3.
    try:
        ccon = _cred.connect()
        try:
            # as of today on purpose, rewound or not: each flag describes a dispute about the source that predates
            # the note (all eight were recorded on 9 September 2026), so a rewind keeps it (manual, chapter 14)
            flags = {(a["source"], a["source_code"]): a
                     for a in _cred.all_annotations(ccon)}
        finally:
            ccon.close()
    except Exception:
        flags = {}
    for t in tiles:
        t["why"] = _why(t)
        t["credibility"] = flags.get((t["source"], t["code"]))

    return {
        "as_of": as_of.isoformat(),
        "tested": tested,
        # Only findings that cleared FDR survive; the largest moves shown when none did are not survivors.
        "surviving": len(survivors) if fdr_significant else 0,
        "stopped_excluded": len(stopped),
        "shown": len(tiles),
        "forecast_archives_excluded": forecast_archives_excluded,
        "q": q,
        "fdr_significant": fdr_significant,
        "reach": {
            "configured": reach is not None,
            "reserved_share": SERENDIPITY_SHARE,
            "note": "a fixed share of this screen is reserved for high-"
                    "evidence, low-reach findings; personalisation can raise "
                    "what is already significant but can never suppress it",
        },
        # What the scan could and could not see. Sits beside `fdr_significant`
        # deliberately: "nothing cleared" and "two sources went quiet" are
        # equally part of the answer, and separating them onto different
        # screens is what let the second go unnoticed.
        "coverage": _coverage(ctx),
        # Kept as its own key as well as inside `families`, because it is the
        # same object and the frontend and the agent surface both read it here.
        "consensus": consensus_block,
        # Every family beside the pooled series scan, each carrying its own
        # size, its own verdict and its own sentence. The pooled scan is NOT
        # in here: it is the home screen, and `tiles` above is it.
        "families": families,
        "note": (None if fdr_significant else
                 "nothing cleared FDR at q=%.2f over %d tests; showing the "
                 "largest moves, which are NOT significant" % (q, tested)),
        "yardsticks_live": ["own_history", "peers"]
                           + ([] if relationship_error else ["relationship"])
                           + ([] if consensus_note else ["consensus"]),
        "yardsticks_missing": dict(
            ({"relationship": relationship_error} if relationship_error
             else {}),
            # A family that broke is reported as broken here, beside the
            # yardstick that broke, rather than being left to look empty.
            **{n: b["error"] for n, b in families.items() if b.get("error")}),
        "tiles": tiles,
    }


def _why(t):
    d = "rose" if t["z"] > 0 else "fell"
    if t["yardstick"] == "consensus":
        miss = "above" if t["error"] > 0 else "below"
        if t.get("pooled"):
            # Not this country's record: say whose it is.
            return ("came in %.2f %s the %s projected before the year began; "
                    "%.0f%% of %d misses across other countries were this "
                    "large or larger for their own typical move - this "
                    "country's own record is too short yet"
                    % (abs(t["error"]), miss, t["baseline"].split(",")[0],
                       100.0 * t["p"], t["n_baseline"]))
        thin = (" - on only %d prior errors, so this is a weak distribution"
                % t["n_baseline"]) if t.get("thin_history") else ""
        return ("came in %.2f %s the %s projected before the year began; "
                "%.0f%% of that forecaster's past errors for this series were "
                "this large or larger%s"
                % (abs(t["error"]), miss, t["baseline"].split(",")[0],
                   100.0 * t["p"], thin))
    if t["yardstick"] == "relationship":
        also = ("" if t.get("also_broke_with", 0) < 1 else
                ", and with %d other series in the same group"
                % t["also_broke_with"])
        return ("a relationship that held at r=%+.2f is running at %+.2f over "
                "the last %d periods%s; only %.1f%% of its own %d historical "
                "windows were this decoupled"
                % (t["r_fitted"], t["r_recent"], t["recent_periods"], also,
                   100.0 * t["p"], t["n_baseline"]))
    if t["yardstick"] == "own_history":
        return ("%s %.1f robust sigma; a move this large or larger has "
                "happened in %.1f%% of its own %d-period history"
                % (d, abs(t["z"]), 100.0 * t["p_empirical"], t["n_baseline"]))
    return ("%s %.1f robust sigma; %.1f%% of its %d peers moved this much "
            "or more the same period"
            % (d, abs(t["z"]), 100.0 * t["p"], t["n_baseline"]))


_orig_scan = scan
