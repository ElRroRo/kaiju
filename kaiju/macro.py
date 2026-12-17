"""Directed, lagged transmission between macro indicators.

**What this replaces.** The macro layer was one number: a contemporaneous
Pearson correlation, promoted to a permanent graph edge whenever `abs(r) >=
0.5` and collapsed onto the COUNTRY pair, losing which two series it was even
about. Opening Switzerland returned Antigua and Barbuda as its fourth-strongest
macro link, on twenty-six annual observations, beside a wall of `trade vs
trade` rows at r near 0.6 that are the global trade cycle and a set of `fx vs
fx` rows that are a shared dollar leg. There was no lag, no direction, no
p-value, no multiple-testing correction and no common-factor removal.

Every one of those is a solved problem inside this repository, and the solution
was fenced into industrial production.

**The estimator is the one already here.** Jorda (2005) local projections, per
horizon, Newey-West HAC, from `projections.py` - now lag-augmented per Montiel
Olea and Plagborg-Moller (2021) so the intervals survive the persistence macro
series actually have. What changes is not the mathematics but the three things
around it.

**One: the shock is identified against the common cycle, not against
manufacturing.** `factors.residualise` projects out the global components
before anything is regressed on anything. Without it the estimate measures
co-movement, which `projections.orthogonalise` already discovered the hard way
and recorded.

**Two: both directions are estimated.** `y_{t+h}` on `x_t` is not symmetric, so
"US prices lead Japanese activity" and "Japanese activity leads US prices" are
different questions with different answers, and the layer stores them as
different edges instead of one undirected r written twice.

**Three: the family is corrected with Benjamini-Yekutieli, not
Benjamini-Hochberg.** BH is valid under independence or positive dependence.
Macro series are neither - they are heavily and arbitrarily cross-correlated,
which is why the factor step exists at all - and BY holds under arbitrary
dependence. It is the conservative direction, which is the right way to err
when the whole point of the gate is to avoid manufacturing findings.

**The hypothesis set is pre-specified, never searched.**
`relationships._representatives` already reduces the catalogue to one series
per (economy, indicator family) - the deepest one, because relevance is never a
scoping filter - and `relationships._linked_countries` already reads which
economies FIGARO says are connected. Structure proposes; statistics only tests.
That is the design's discipline, applied where it was always supposed to
apply.

**What is published is still not a scalar.** A design decision stands: onset, peak
window and decay, with the sentence as the claim. The peak horizon is carried
as a sortable field so a reader can ask "what reaches CPI at six to twelve
months", which is navigation, not the finding.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import math
import os

from . import factors, fastols, indicators, ontology, projections, read, \
    relationships, transform

# Response horizons by frequency. Twelve months is where the sector layer
# settled and the same argument holds: beyond it the regressions lose too many
# observations to say anything. Twenty-six weeks is the same half-year reach at
# weekly cadence.
HORIZONS = {"M": 12, "W": 26}
# Minimum aligned changes before a pair is testable at all.
MIN_OBS = 120
# Minimum history a series needs before it can represent its family.
MIN_HISTORY = 180
# Family-wide false discovery rate.
Q = 0.10
# How many series may speak for one (economy, family). One is right for
# cross-border pairing and far too few for an economy the store holds deeply.
PER_FAMILY = 6
# How many of those may be paired ACROSS a border. See `candidates`.
CROSS_BORDER_REPS = 1
# How many FIGARO-linked economy pairs are worth a same-family test, and
# how many of those are worth the far more expensive across-family one.
MAX_LINKED_PAIRS = 300
MAX_CROSS_FAMILY_PAIRS = 40
# Above this correlation of changes, a candidate is the same series again.
MAX_TWIN_R = 0.80
# The peak is searched from this horizon on. Zero is right for an
# input-output pass-through and wrong for macro, where a horizon-zero peak
# is the signature of a common shock rather than of something travelling.
MIN_PEAK_HORIZON = 1
# How many of a group's deepest series are scored for centrality. Bounds
# the cost on a family the store holds in the hundreds.
POOL_CAP = 250
# The families worth spending the multiple-testing budget on across borders.
# Narrowing the FAMILIES rather than the ECONOMIES is the better trade, and
# `relationships.MACRO_CORE` already made that call.
CORE = relationships.MACRO_CORE


class Writer(object):
    """Collects the graph writes an estimate implies, and applies them at once.

    **The meta database is single-writer and the server holds it per request.**
    A refit that opened it and kept it for the twenty-five minutes the estimate
    takes would fail every UI request for twenty-five minutes - and the note in
    ADR 0002 is explicit that the UI survives today "only because it connects
    and closes per request - a race, not a design". Making the refit automatic
    turns that race into a certainty, because a scheduled job runs whether or
    not somebody is looking at the screen.

    So nothing is written while the regressions run. Node ids are computed
    without the store - `ontology.node_id` is pure - and the writes are
    replayed in one pass at the end, which takes seconds. The alternative was
    to stop the server around the job, and a refit that takes the tool offline
    to update itself is not the same thing as a refit that is automatic.
    """

    # **Above this many buffered edges, spill to the store.** At today's 43
    # origins the shock stage buffers 71,073 and this never fires, so the
    # property above - nothing written while the regressions run - is exactly
    # what it was. It exists so that raising the origin set cannot exhaust
    # memory instead: an edge carries about 1.1 KB of detail, so 900 origins
    # would buffer roughly 1.7 GB before writing a single row.
    #
    # A spill is not free of the tradeoff it protects: it holds the meta
    # database for a second or two, a handful of times, instead of not at all.
    # That is the right way round - a second of contention against a refit
    # that runs the machine out of memory.
    SPILL_AT = 250000

    def __init__(self, con=None):
        self.nodes = {}
        self.links = []
        self.edges = []
        self.spilled = {"nodes": 0, "links": 0, "edges": 0}
        self.texts = {}
        self._con = con

    def node(self, node_type, code, label=None):
        nid = ontology.node_id(node_type, code)
        self.nodes.setdefault(nid, (node_type, code, label))
        return nid

    def link(self, series_id, node_id_, role):
        self.links.append((series_id, node_id_, role))

    def intern(self, text):
        """Buffer a note and return its key, without touching the store.

        The key is a content hash, so this needs no database - which is what
        lets it happen while the regressions run. The pool is written in
        `apply` alongside everything else.
        """
        if text is None:
            return None
        if not isinstance(text, str):
            text = json.dumps(text, sort_keys=True)
        key = ontology.text_key(text)
        self.texts[key] = text
        return key

    def edge(self, source_id, target_id, edge_type, layer, value,
             basis=None, detail=None):
        self.edges.append((source_id, target_id, edge_type, layer, value,
                           basis, detail))
        if len(self.edges) >= self.SPILL_AT:
            self.spill()

    def spill(self):
        """Write what is buffered and forget it. Only called above SPILL_AT.

        The buffered sizes are taken BEFORE applying, because `counts()`
        reports the running total across every spill and adding that back into
        the total would count each earlier spill again.
        """
        now = {"nodes": len(self.nodes), "links": len(self.links),
               "edges": len(self.edges)}
        self.apply(con=self._con)
        for k in self.spilled:
            self.spilled[k] += now[k]
        self.nodes, self.links, self.edges = {}, [], []
        # The text pool is NOT cleared: it is tiny, and keeping it means a
        # later spill re-writing the same key is a no-op rather than a churn.
        return now

    def counts(self):
        return {"nodes": len(self.nodes) + self.spilled["nodes"],
                "links": len(self.links) + self.spilled["links"],
                "edges": len(self.edges) + self.spilled["edges"]}

    def apply(self, con=None, verbose=False):
        """Replay everything into the store. Opens the database itself unless
        a connection is handed in."""
        own = con is None
        con = con or ontology.connect()
        try:
            # Batched, because this became the whole cost. Once the
            # regressions ran on twelve cores the shock stage still took 944
            # seconds and about 920 of them were here: two single-row
            # statements per edge, 71,073 edges, against a columnar database
            # that plans each one. Same writes, same meaning, three statements.
            ontology.put_texts(con, self.texts)
            ontology.upsert_nodes(con, list(self.nodes.values()))
            ontology.link_many(con, self.links)
            ontology.assert_edges(con, self.edges)
        finally:
            if own:
                con.close()
        if verbose:
            c = self.counts()
            print("  applied %d nodes, %d links, %d edges"
                  % (c["nodes"], c["links"], c["edges"]))
        return self.counts()


# ---------------------------------------------------------------- workers
#
# **The estimation is pure and the pairs are independent**, so the only thing
# that ever stopped this stage running on more than one core is that nobody
# had split it. It is worth splitting: the 2026-09-06 refit spent 2,739 s of
# its 3,731 in `shocks` alone.
#
# The single-writer meta database is NOT a constraint here. `Writer` buffers
# every graph write and replays it in one pass at the end, so nothing touches
# the store while the regressions run - the architecture was already shaped
# for a fan-out before there was one.
#
# **What is shipped to a worker is the constraint.** The residual series are
# dicts of date -> float, and pickling ~2,000 of them to a dozen workers is
# well over a gigabyte of Python objects. They are packed into two arrays per
# series instead - ordinals and values, about 13 MB for the whole panel - sent
# ONCE per worker as an initializer argument rather than once per task, and
# rebuilt into the same dicts on the far side. The mathematics never sees the
# difference, which is the point: `profile` is untouched.

_PANEL = {}

# **Every worker starts its own BLAS thread pool unless told not to.** Twelve
# processes on a sixteen-core machine, each opening sixteen threads, is 192
# threads fighting over 16 cores - and the designs here are 400x10, so a
# threaded BLAS was never going to help anyway.
#
# The variables are read when numpy first imports, and a spawned child imports
# fresh, so setting them in the parent around the pool's creation is what
# reaches the children. The parent imported numpy long ago and is unaffected.
_BLAS_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
              "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")


class _single_threaded_blas(object):
    """Pin child BLAS to one thread, and put the parent's environment back."""

    def __enter__(self):
        self._saved = {k: os.environ.get(k) for k in _BLAS_VARS}
        for k in _BLAS_VARS:
            os.environ[k] = "1"
        return self

    def __exit__(self, *_exc):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return False




def workers():
    """How many processes to estimate on. 0 or 1 means stay serial.

    Deliberately leaves cores free. A refit runs while the server is up and a
    machine pegged at 100% for forty minutes is a refit that took the cockpit
    down by another route.
    """
    try:
        want = int(os.environ.get("KAIJU_WORKERS", "0"))
    except ValueError:
        want = 0
    if want:
        return max(0, want)
    cpus = os.cpu_count() or 1
    return max(0, min(12, cpus - 4))


def pack(series_by_id):
    """`{id: (ordinals, values)}` - the cheap form to send across a process."""
    import numpy as np
    out = {}
    for sid, series in series_by_id.items():
        days = sorted(series)
        out[sid] = (np.fromiter((d.toordinal() for d in days),
                                dtype=np.int32, count=len(days)),
                    np.fromiter((series[d] for d in days),
                                dtype=float, count=len(days)))
    return out


def _unpack(packed):
    return {sid: {_dt.date.fromordinal(int(o)): float(v)
                  for o, v in zip(days, vals)}
            for sid, (days, vals) in packed.items()}


def _init_worker(packed, horizons):
    _PANEL["series"] = _unpack(packed)
    _PANEL["horizons"] = horizons


def _estimate_one(pair):
    """One pair, in a worker. Returns None exactly where `profile` does."""
    series = _PANEL["series"]
    x, y = series.get(pair[0]), series.get(pair[1])
    if not x or not y:
        return None
    return profile(x, y, _PANEL["horizons"])


def estimate_pairs(pairs, series_by_id, horizons, verbose=False, every=500):
    """`profile` over every `(x, y)`, on as many cores as `workers()` allows.

    Returns a list positionally aligned with `pairs`, holding None where the
    pair could not be estimated - the same answer the serial loop gave, in the
    same order. Order matters: the FDR family is built from it.

    Falls back to serial on any failure to start a pool, because a refit that
    dies because multiprocessing was unavailable is worse than a slow one.
    """
    n = workers()
    if n <= 1 or len(pairs) < 200:
        return [_serial_one(series_by_id, horizons, p) for p in pairs]
    try:
        from concurrent import futures
        packed = pack(series_by_id)
        out = [None] * len(pairs)
        done = 0
        # The workers are started lazily, by the first map, so the single-threaded BLAS environment has to hold
        # while the pool runs, not only while it is constructed.
        with _single_threaded_blas(), futures.ProcessPoolExecutor(
                max_workers=n, initializer=_init_worker,
                initargs=(packed, horizons)) as pool:
            chunk = max(1, len(pairs) // (n * 8))
            for i, prof in enumerate(pool.map(_estimate_one, pairs,
                                              chunksize=chunk)):
                out[i] = prof
                done += 1
                if verbose and done % every == 0:
                    print("    estimated %d" % done, flush=True)
        return out
    except Exception as exc:                                      # noqa: BLE001
        if verbose:
            print("    parallel estimation unavailable (%s); going serial"
                  % exc, flush=True)
        return [_serial_one(series_by_id, horizons, p) for p in pairs]


def _serial_one(series_by_id, horizons, pair):
    x, y = series_by_id.get(pair[0]), series_by_id.get(pair[1])
    if not x or not y:
        return None
    return profile(x, y, horizons)


def benjamini_yekutieli(items, q=Q):
    """BY over this family. Returns the survivors, each with its q.

    Benjamini and Yekutieli, "The control of the false discovery rate in
    multiple testing under dependency", *Annals of Statistics* 29(4): 1165-1188
    (2001). The harmonic factor is the price of not having to assume the tests
    are independent, and on a macro panel that assumption is simply false.
    """
    scored = [i for i in items if i.get("p") is not None]
    if not scored:
        return []
    ordered = sorted(scored, key=lambda i: i["p"])
    n = len(ordered)
    c_n = sum(1.0 / i for i in range(1, n + 1))
    cutoff = 0
    for rank, item in enumerate(ordered, start=1):
        if item["p"] <= q * rank / (n * c_n):
            cutoff = rank
    survivors = ordered[:cutoff]
    for rank, item in enumerate(survivors, start=1):
        item["q"] = min(1.0, item["p"] * n * c_n / rank)
    return survivors


def _standardise(vals):
    n = len(vals)
    if n < 2:
        return None
    mu = sum(vals) / n
    var = sum((v - mu) ** 2 for v in vals) / (n - 1)
    if var <= 0:
        return None
    sd = var ** 0.5
    return [(v - mu) / sd for v in vals]


def _centre(changes_by_sid):
    """The family's own common movement: the mean standardised change.

    This is a one-pass stand-in for the group's first principal component, and
    it is what "representative" is being measured against below.
    """
    counts, sums = {}, {}
    for ch in changes_by_sid.values():
        std = _standardise([ch[d] for d in sorted(ch)])
        if std is None:
            continue
        for d, v in zip(sorted(ch), std):
            sums[d] = sums.get(d, 0.0) + v
            counts[d] = counts.get(d, 0) + 1
    return {d: sums[d] / counts[d] for d in sums if counts[d] >= 2}


def _centrality(ch, centre):
    common = sorted(set(ch) & set(centre))
    if len(common) < MIN_OBS // 2:
        return -1.0
    r = relationships.pearson([ch[d] for d in common],
                              [centre[d] for d in common])
    return abs(r) if r is not None else -1.0


def _twin(a, b):
    """True when two series' changes are near-duplicates of each other."""
    common = sorted(set(a) & set(b))
    if len(common) < MIN_OBS // 2:
        return False
    r = relationships.pearson([a[d] for d in common], [b[d] for d in common])
    return r is not None and abs(r) >= MAX_TWIN_R


def representatives(catalogue, freq="M", min_history=MIN_HISTORY,
                    places=None, families=None, per_family=PER_FAMILY,
                    panel=None, units=None, pool_cap=POOL_CAP):
    """`{(ISO3, family): [series_id, ...]}` - the series that speak for each
    economy and indicator family.

    **One per family was too few.** `relationships._representatives` keeps
    exactly one, and it is right to, because its job is to make CROSS-BORDER
    pairing affordable - the United States holds 6,500 series and Japan 800,
    and pairing them wholesale is five million tests of nothing. Applied to the
    United States on its own it collapses 1,658 deep monthly series into eight
    nodes, and "US prices" then has to stand for the CPI, the PPI, import
    prices and the PCE deflator at once. The question a reader actually has -
    what reaches consumer prices, and when - cannot be asked of eight nodes.

    **Depth alone chooses badly, and this was measured rather than assumed.**
    Ranking the pool by history length picked `IPN3311A2BS` - an iron and steel
    sub-index - to stand for United States activity, and six obscure export
    commodity codes to stand for its trade, because in FRED the longest-running
    series are frequently the narrowest legacy ones. Depth says which series
    can support the estimate; it does not say which series is the family.

    **So a representative is chosen by how much it represents.** Each candidate
    is scored on its correlation with its own family's mean standardised change
    - the group's common movement - which is high for a headline aggregate by
    construction and low for a narrow component. This is not popularity:
    nothing here reads what the owner opened, and the design's rule that
    relevance is never a scoping filter is untouched. It is a statement about
    breadth, taken from the data.

    **A representative also has to add something.** The store holds the same
    series twice constantly - `CPIAUCSL` and `CPIAUCNS` are one number
    seasonally adjusted and not - and a pair of near-duplicates produces a
    beautiful, entirely circular profile at horizon zero. A candidate whose
    changes correlate above `MAX_TWIN_R` with one already chosen is dropped as
    a twin, so the kept set runs from the centre of the family outwards.
    """
    places = places if places is not None else relationships.places_for(catalogue)
    families = families if families is not None else indicators.classify(catalogue)
    pools = {}
    for c in catalogue:
        sid = c["series_id"]
        if (c.get("freq") or "") != freq:
            continue
        fam, place = families.get(sid), places.get(sid)
        if not fam or not place:
            continue
        # Depth is measured from the panel, never read off `n_obs`. See the
        # note on `deep_enough` below: that column understates the store by
        # up to 2,590 observations and does it worst on the headline series.
        held = len(panel.get(sid) or {}) if panel is not None \
            else (c.get("n_obs") or 0)
        if held < min_history:
            continue
        pools.setdefault((place, fam), []).append((held, sid))

    out = {}
    for key, members in pools.items():
        members.sort(key=lambda t: -t[0])
        if panel is None:
            out[key] = [sid for _n, sid in members[:max(1, per_family)]]
            continue
        changes = {}
        for _n, sid in members[:pool_cap]:
            ch = transform.changes(panel.get(sid) or {}, (units or {}).get(sid))
            if len(ch) >= MIN_OBS:
                changes[sid] = ch
        if not changes:
            continue
        centre = _centre(changes)
        ranked = sorted(changes,
                        key=lambda sid: -_centrality(changes[sid], centre))
        chosen, kept_changes = [], []
        for sid in ranked:
            if len(chosen) >= per_family:
                break
            if any(_twin(changes[sid], prev) for prev in kept_changes):
                continue
            chosen.append(sid)
            kept_changes.append(changes[sid])
        if chosen:
            out[key] = chosen
    return out


def candidates(reps, con=None):
    """Directed pairs worth testing, each carrying why it was proposed.

    Two structural proposals, both pre-specified elsewhere and neither
    searched:

      1. **one economy, across families** - US prices against US activity;
      2. **two economies FIGARO says are connected**, same family first and
      then
         across the macro core - US prices against Japanese activity.

    Every pair is emitted in BOTH directions, because the estimator is not
    symmetric and refusing to ask the reverse question would settle the
    direction by convention rather than by evidence.

    Pairs are never proposed WITHIN a family. Two US price indices leading each
    other is a fact about how the BLS constructs indices, not about the
    economy, and it would dominate the family with findings nobody can act on.
    """
    by_place = {}
    for (place, fam), sids in reps.items():
        by_place.setdefault(place, {})[fam] = list(sids)

    out, seen = [], set()

    def add(a, b, why):
        for src, dst in ((a, b), (b, a)):
            if src == dst or (src, dst) in seen:
                continue
            seen.add((src, dst))
            out.append({"x": src, "y": dst, "why": why})

    def cross(sa, sb, why):
        for a in sa:
            for b in sb:
                add(a, b, why)

    for _place, fams in by_place.items():
        items = sorted(fams.items())
        for i, (_fa, sa) in enumerate(items):
            for _fb, sb in items[i + 1:]:
                cross(sa, sb, "one economy, across indicator families")

    # **Cross-border pairing is where a hypothesis set turns into a sweep, and
    # this was measured.** Left open, 645 groups over 198 economies proposed
    # **85,622** directed pairs. Benjamini-Yekutieli would still have held the
    # false discovery rate - its harmonic factor over 85,622 tests is about
    # 11.9, so the effective threshold collapses and almost nothing survives -
    # but that is the wrong defence. A family of that size is not
    # pre-specified; it is every question asked at once, and the design's
    # discipline is that structure proposes a FEW hypotheses and statistics
    # tests those. Three cuts, each with a reason:
    #
    #   1. across a border, ONE series speaks for a family. That is exactly
    #      what `relationships._representatives` does and why, and the six kept
    #      within an economy exist to give the United States its detail, not to
    #      be paired against six Belgian ones.
    #   2. only the economy pairs FIGARO links most strongly. The tail of that
    #      list is a rounding error in somebody's input bill.
    #   3. the same family across a border - US prices against Japanese prices
    #      - is a hypothesis. Across families as well, over every linked pair,
    #      is the sweep, so it is spent only on the strongest links.
    linked = relationships._linked_countries(con)
    ordered = sorted(linked.items(), key=lambda kv: -kv[1])
    for rank, ((ca, cb), _w) in enumerate(ordered[:MAX_LINKED_PAIRS]):
        fa, fb = by_place.get(ca), by_place.get(cb)
        if not fa or not fb:
            continue
        for fam in set(fa) & set(fb):
            cross(fa[fam][:CROSS_BORDER_REPS], fb[fam][:CROSS_BORDER_REPS],
                  "economies FIGARO links, same indicator family")
        if rank >= MAX_CROSS_FAMILY_PAIRS:
            continue
        for name_a, sa in fa.items():
            if name_a not in CORE:
                continue
            for name_b, sb in fb.items():
                if name_b != name_a and name_b in CORE:
                    cross(sa[:CROSS_BORDER_REPS], sb[:CROSS_BORDER_REPS],
                          "economies FIGARO links, across the macro core")
    return out


def _unit_variance(ch):
    """Rescale changes to unit variance, so a beta is comparable.

    **Without this a beta is not an effect size at all.** The first run of this
    module produced coefficients of +685, because the shock was a log change in
    the CPI - of order 0.003 a month - and the response was a first difference
    of a series already expressed in percent, of order 5. The regression is
    arithmetically correct and the number is meaningless: it cannot be compared
    with the pair beside it, cannot be ranked, and reads as an enormous effect
    when it is a units mismatch.

    Standardised, `beta_h` is standard deviations of the response per standard
    deviation of the shock, which is the form every published impulse response
    comparison uses and the only form in which a table of them can be sorted.

    Arithmetically identical to the Python it replaces; `numpy` only because
    this runs once per SERIES PER PAIR, and a pure-Python mean and variance
    over four hundred points was 15% of the estimation stage on its own.
    """
    import numpy as np
    if len(ch) < 2:
        return None
    days = list(ch)
    vals = np.fromiter((ch[d] for d in days), dtype=float, count=len(days))
    var = float(vals.var(ddof=1))
    if not (var > 0):
        return None
    scaled = (vals - vals.mean()) / math.sqrt(var)
    return dict(zip(days, scaled.tolist()))


def profile(x, y, horizons):
    """The response of y to a series-specific shock in x, horizon by horizon.

    Both inputs are already transformed and already residualised - this does no
    identification of its own, on purpose, so that the one place identification
    happens is `factors.residualise` and it cannot silently differ between
    callers. Both are then put on a common scale, so the betas mean the same
    thing from one row to the next.
    """
    common = set(x) & set(y)
    if len(common) < MIN_OBS + horizons + projections.LAGS \
            + projections.LAG_AUGMENT:
        return None
    xs, ys = _unit_variance(x), _unit_variance(y)
    if xs is None or ys is None:
        return None
    got = fastols.profile(xs, ys, horizons,
                          projections.LAGS + projections.LAG_AUGMENT, MIN_OBS)
    if got is None:
        return None
    betas, ps, ns = got
    if not any(p is not None for p in ps):
        return None
    span = sorted(common)
    # The same correlation `relationships.pearson` computes, in numpy. It ran
    # over four hundred points per pair in pure Python and was, with the
    # standardisation above, most of a fifth of this stage.
    import numpy as np
    ax = np.fromiter((xs[d] for d in span), dtype=float, count=len(span))
    ay = np.fromiter((ys[d] for d in span), dtype=float, count=len(span))
    r0 = None
    if len(span) >= 3:
        cx, cy = ax - ax.mean(), ay - ay.mean()
        denom = math.sqrt(float(cx @ cx) * float(cy @ cy))
        r0 = float(cx @ cy) / denom if denom > 0 else None
    return {"betas": betas, "p": ps, "n": ns,
            "window_from": span[0].isoformat(),
            "window_to": span[-1].isoformat(),
            "n_aligned": len(common),
            "contemporaneous_r": r0,
            "units": ("standard deviations of the response per standard "
                      "deviation of the shock")}


def group_code(place, family):
    return "%s.%s" % (place, family)


def _node_for(w, by_id, places, fams, sid):
    """Upsert the `indicator` node this series speaks for, and return its id.

    The node carries the series in its code on purpose. An indicator node is
    "US prices as measured by PCEPI", not "US prices" in the abstract, and
    hiding which series it was is exactly the information the old
    country-collapsed edge threw away.
    """
    c = by_id.get(sid) or {}
    place = places.get(sid) or "?"
    fam = fams.get(sid) or "?"
    code = "%s.%s" % (group_code(place, fam), c.get("source_code") or sid)
    label = "%s %s - %s" % (place, fam, c.get("title") or c.get("source_code"))
    return w.node("indicator", code, label[:180])


def attach(w, reps, pool_ids, places, fams, by_id):
    """Wire the two tiers of indicator node, and link every series into them.

    **Why there are two tiers.** A representative is one series, and the edges
    have to hang off it or the layer loses which series it was about again. But
    the reader arrives holding a series that is usually NOT the representative:
    the complaint that started this work was `CPIAUCNS` returning nothing, and
    `CPIAUCNS` is a twin of the series that came to stand for United States
    prices, so it will never be a representative itself.

    So each `(economy, family)` gets a group node - `indicator:USA.prices` -
    every representative is `member_of` it, and every deep series in the group
    links to it. A series that is not a representative still resolves to its
    family and can be shown what its family transmits to, which is the true
    answer to "what does US inflation reach" and is a great deal more honest
    than an empty object.
    """
    groups, linked = {}, 0
    for (place, fam), sids in reps.items():
        gid = w.node("indicator", group_code(place, fam),
                     "%s %s" % (place, fam))
        groups[(place, fam)] = gid
        for sid in sids:
            nid = _node_for(w, by_id, places, fams, sid)
            w.edge(nid, gid, "member_of", "derived", 1.0,
                   basis="the series chosen to represent %s %s" % (place, fam))
            w.link(sid, nid, "measures")
            linked += 1
    for sid in pool_ids:
        key = (places.get(sid), fams.get(sid))
        gid = groups.get(key)
        if gid:
            w.link(sid, gid, "measures_partial")
            linked += 1
    return groups, linked


def estimate(as_of=None, con=None, q=Q, freq="M", limit_pairs=None,
             per_family=PER_FAMILY, verbose=False):
    """Estimate every proposed pair and write the survivors as `fitted` layers.

    Pure in `(store, as_of)`. The window each fit was estimated on is recorded,
    so a rewind refuses to show a profile that did not exist yet.
    """
    as_of = as_of or _dt.date.today()
    w = Writer()
    try:
        cat = read.catalog(limit=200000)
        by_id = {c["series_id"]: c for c in cat}
        units = {c["series_id"]: c.get("unit") for c in cat}
        places = relationships.places_for(cat)
        fams = indicators.classify(cat)

        # The pool is read before representatives are chosen, because the twin
        # test is a statement about the data rather than about the metadata.
        # **The catalogue's `n_obs` cannot be used to decide this, and that was
        # measured rather than assumed.** `CPIAUCSL` reports 70 observations
        # and holds 954, spanning 1947 to 2026; `INDPRO` reports 71 and holds
        # 1,291; `NFCI` reports 312 and holds 2,902. `store.py` already carries
        # a comment describing this failure and a partial fix, but the count it
        # writes is still scoped to the fetch window, so a series on the
        # incremental path reports its last window rather than its history -
        # and it is precisely the headline series that sit on that path. Gating
        # on it excluded the CPI, industrial production, payrolls and the
        # unemployment rate from the macro panel while admitting iron and steel
        # sub-indices, which is how this layer came to be built out of the
        # store's least important series.
        candidates_ids = [c["series_id"] for c in cat
                          if (c.get("freq") or "") == freq
                          and places.get(c["series_id"])
                          and fams.get(c["series_id"])]
        pool = read.panel_as_of(candidates_ids, as_of, max_points=100000)
        pool_ids = [sid for sid in candidates_ids
                    if len(pool.get(sid) or {}) >= MIN_HISTORY]
        if verbose:
            print("  pool: %d of %d placed+classified series hold >= %d "
                  "observations" % (len(pool_ids), len(candidates_ids),
                                    MIN_HISTORY))
        reps = representatives(cat, freq=freq, places=places, families=fams,
                               per_family=per_family, panel=pool, units=units)
        groups, linked = attach(w, reps, pool_ids, places, fams, by_id)
        if verbose:
            print("  %d group nodes, %d series links written"
                  % (len(groups), linked))
        pairs = candidates(reps, con)   # a read of the FIGARO weights only
        if limit_pairs:
            pairs = pairs[:limit_pairs]
        n_nodes = sum(len(v) for v in reps.values())
        if verbose:
            print("  %d indicator nodes over %d (economy, family) groups, "
                  "%d directed pairs" % (n_nodes, len(reps), len(pairs)))
        if not pairs:
            return {"pairs": 0, "tested": 0, "survived": 0, "written": 0,
                    "as_of": as_of.isoformat(), "freq": freq,
                    "note": ("no pair could be proposed - the panel holds no "
                             "two indicator families in one economy, and no "
                             "two linked economies, with enough history")}

        factor = factors.common_factor(as_of=as_of, catalogue=cat, freq=freq)
        if factor is None:
            return {"error": "no common factor - the panel cannot support one",
                    "as_of": as_of.isoformat()}
        if verbose:
            print("  factor: k=%d over %d series (IC_p2 %d, ER %d)"
                  % (factor["k"], factor["n_series"], factor["k_bai_ng"],
                     factor["k_eigenvalue_ratio"]))

        # Transform and residualise ONCE per series. Doing it inside the pair
        # loop would repeat the same regression thousands of times and, worse,
        # would let two pairs disagree about what the same series' shock was.
        ids = sorted({p["x"] for p in pairs} | {p["y"] for p in pairs})
        resid, dropped = {}, {"short": 0, "unidentified": 0}
        for sid in ids:
            ch = transform.changes(pool.get(sid) or {}, units.get(sid))
            if len(ch) < MIN_OBS:
                dropped["short"] += 1
                continue
            r = factors.residualise(ch, factor)
            if r is None:
                dropped["unidentified"] += 1
                continue
            resid[sid] = r
        if verbose:
            print("  %d of %d series identified (%d too short, %d "
                  "unidentifiable)" % (len(resid), len(ids), dropped["short"],
                                       dropped["unidentified"]))

        horizons = HORIZONS.get(freq, 12)
        if verbose:
            print("  %s pairs on %d worker%s"
                  % (format(len(pairs), ","), max(1, workers()),
                     "" if workers() == 1 else "s"), flush=True)
        profs = estimate_pairs([(p["x"], p["y"]) for p in pairs], resid,
                               horizons, verbose=verbose)
        tested, skipped = [], 0
        for pair, prof in zip(pairs, profs):
            if prof is None:
                skipped += 1
                continue
            pair["profile"] = prof
            pair["p"] = projections._edge_pvalue(prof["p"], horizons)
            tested.append(pair)

        survivors = benjamini_yekutieli(tested, q=q)
        won = {(s["x"], s["y"]) for s in survivors}

        written = 0
        for pair in tested:
            prof = pair["profile"]
            key = (pair["x"], pair["y"])
            sh = (projections.shape(prof["betas"], prof["p"],
                                    min_horizon=MIN_PEAK_HORIZON)
                  if key in won else None)
            src = _node_for(w, by_id, places, fams, pair["x"])
            dst = _node_for(w, by_id, places, fams, pair["y"])
            if src == dst:
                continue
            basis = ("Jorda local projections, %s %s..%s, n=%d, estimated as "
                     "of %s" % (freq, prof["window_from"], prof["window_to"],
                                prof["n_aligned"], as_of.isoformat()))
            detail = {
                # Interned: byte-identical on every edge of this run, and it
                # was 187 of the 1,108 bytes each one carried.
                "method_ref": w.intern(
                    "Jorda (2005) local projections, lag-augmented "
                    "(Montiel Olea and Plagborg-Moller 2021), "
                    "Newey-West HAC; shock identified as the residual "
                    "after projecting out %d common factors of the "
                    "%d-series panel" % (factor["k"], factor["n_series"])),
                "proposed_by": pair["why"],
                "x_series": pair["x"], "y_series": pair["y"],
                "x_title": (by_id.get(pair["x"]) or {}).get("title"),
                "y_title": (by_id.get(pair["y"]) or {}).get("title"),
                "x_code": (by_id.get(pair["x"]) or {}).get("source_code"),
                "y_code": (by_id.get(pair["y"]) or {}).get("source_code"),
                "freq": freq,
                "horizons": horizons,
                "betas": prof["betas"],
                "p_per_horizon": prof["p"],
                "n_per_horizon": prof["n"],
                "edge_p": pair["p"],
                "q": pair.get("q"),
                "survived_fdr": key in won,
                "family_size": len(tested),
                "family_q": q,
                "family_correction": "Benjamini-Yekutieli (2001)",
                "window_from": prof["window_from"],
                "window_to": prof["window_to"],
                "estimated_as_of": as_of.isoformat(),
                "shape": sh,
                "contemporaneous_r": prof.get("contemporaneous_r"),
                # Two series that already move together within the month are
                # usually one object measured twice. The pair is kept and
                # labelled rather than dropped, because an instant pass-through
                # can be real - but it is never sold as a lagged channel.
                "mechanical": bool(prof.get("contemporaneous_r") is not None
                                   and abs(prof["contemporaneous_r"])
                                   >= MAX_TWIN_R),
                "units": prof.get("units"),
                # A design decision marks provenance per number, not per panel.
                "provenance_ref": w.intern({
                    "profile": "[MEASURED] Jorda local projections",
                    "identification": ("[MEASURED] %d common factors, "
                                       "Bai-Ng IC_p2 %d / Ahn-Horenstein ER %d"
                                       % (factor["k"], factor["k_bai_ng"],
                                          factor["k_eigenvalue_ratio"])),
                    "hypothesis": "[sourced: %s]" % pair["why"],
                }),
                # A design decision, amended: the peak horizon is carried so a table
                # can be sorted and filtered by it. The sentence remains the
                # claim; this is a handle, not a finding.
                "peak_horizon": (sh or {}).get("peak"),
                "verdict": (sh["sentence"] if sh else
                            "profile not shown - estimated, did not survive "
                            "FDR (BY, q=%.2f, family: %d directed macro pairs)"
                            % (q, len(tested))),
            }
            w.edge(src, dst, "transmits_to", "fitted",
                   (sh or {}).get("peak_beta"), basis=basis,
                   detail=json.dumps(detail))
            written += 1
        if verbose:
            print("  applying to the graph...")
        applied = w.apply(con=con, verbose=verbose)
        return {"indicator_nodes": n_nodes, "groups": len(reps),
                "series_links": linked,
                "pairs": len(pairs), "identified_series": len(resid),
                "tested": len(tested), "skipped": skipped,
                "survived": len(survivors), "written": written,
                "applied": applied,
                "as_of": as_of.isoformat(), "freq": freq, "family_q": q,
                "family_correction": "Benjamini-Yekutieli",
                "factor_k": factor["k"]}
    finally:
        pass


# The sources whose series are identified shocks rather than measurements.
# `shocks` is the adapter carrying the four academic publishers; the rest are
# financial-conditions and uncertainty INDICES, which are not identified in
# anybody's paper and are labelled accordingly on every row they produce.
SHOCK_SOURCES = ("shocks",)

# **Keyed on (source, code), not on a bare code.** The old tuple matched a
# code from any source at all, so a second publisher reusing the string
# "NFCI" would have been swept in silently - and a rename of any one of them
# would have dropped it out just as silently.
SHOCK_LIKE = frozenset(
    [("fred", "NFCI"), ("fred", "ANFCI"), ("fred", "STLFSI4")]
)

# The uncertainty indices that are ORIGINS: everything else is regressed
# against them, one FDR family each.
#
# **The size of this set is the cost of the weekly refit.** Measured before
# choosing it: 11 origins against 1,819 outcomes was 13,833 tests in 845
# seconds, already the largest of the four stages. Every origin added costs
# roughly another 100 seconds once the new series widen the outcome pool, so
# a set of ~30 buys a shock stage near an hour and a refit near 75 minutes,
# and making every uncertainty series an origin - about 900 of them - would
# be a 27-hour job. The owner picked the line at ~30 with those numbers in
# front of them.
#
# What is NOT here is still fully in the store: the EMV sub-trackers and the
# whole World Uncertainty panel are ingested, placed, family-classified and
# available as outcomes, peers and relationship candidates. They are simply
# not questions the shock stage asks.
SHOCK_ORIGIN_CONCEPTS = ("EPU", "TPU", "MPU", "FPU", "REG", "HLTH", "DEF")

# The qualified variants that are headline measurements in their own right,
# named one by one. A prefix rule would have been shorter and swept in five
# more: `USA.FPU_TAXES`, `USA.FPU_SPENDING`, `USA.FPU_ENTITLEMENTS` and
# `USA.REG_FINANCIAL` are components OF an origin already on the list, and
# `USA.TPU_DAILY` is the monthly index at a different frequency. Asking the
# same question five extra times is five extra FDR families for no new
# question. The 45 EMV trackers are the same argument at nine times the size:
# two of them are headline series and the rest are its drivers.
SHOCK_ORIGIN_CODES = (
    "USA.EPU_NEWS",                       # the US news-based index
    "CHN.EPU_MAINLAND", "CHN.EPU_SCMP",   # China measured two other ways
    "GLB.GEPU_CURRENT", "GLB.GEPU_PPP",   # the two global aggregates
    "USA.EMV", "USA.EMV_POLICY",
)


def _is_shock_like(source, code):
    """Is this series an origin the rest of the store is regressed against?

    An uncertainty index is admitted by its CONCEPT MATCHED WHOLE, so a new
    country's headline EPU joins without anyone editing a list while a
    component of one does not. Anything qualified has to be named.
    """
    if (source, code) in SHOCK_LIKE:
        return True
    if source not in ("epu", "wui"):
        return False
    if code in SHOCK_ORIGIN_CODES:
        return True
    parts = (code or "").split(".")
    if len(parts) < 2:
        return False
    return parts[1] in SHOCK_ORIGIN_CONCEPTS

IDENTIFIED = {
    "GZ_EBP": ("[MEASURED] the excess bond premium is the component of the "
               "corporate spread not explained by expected default "
               "(Gilchrist-Zakrajsek 2012)"),
    "JK_MP": ("[MEASURED] high-frequency FOMC surprise, sign-restricted to "
              "separate policy from central-bank information "
              "(Jarocinski-Karadi 2020)"),
    "JK_CBI": ("[MEASURED] the central-bank INFORMATION component, which is "
               "not a policy shock and must never be read as one "
               "(Jarocinski-Karadi 2020)"),
    "BS_MPS_ORTH": ("[MEASURED] policy surprise with the "
                    "predictable-from-public-news component removed "
                    "(Bauer-Swanson 2023)"),
    "BS_MPS": ("[MEASURED] raw high-frequency policy surprise; Bauer-Swanson "
               "(2023) show this is partly the Fed responding to public data"),
    "KANZIG_OIL_NEWS": ("[MEASURED] OPEC announcement surprise, which "
                        "separates an oil SUPPLY shock from a demand-driven "
                        "price move (Kanzig 2021)"),
}


def shock_series(catalogue):
    """The series that are shocks, with how each one is identified.

    A series in here is an ORIGIN. Everything else in this module needs the
    thing that moved to already sit in the graph as an industry or an indicator
    family; a shock needs nothing, which is exactly why the layer exists.
    """
    out = {}
    for c in catalogue:
        code = c.get("source_code") or ""
        if c.get("source") in SHOCK_SOURCES:
            out[c["series_id"]] = IDENTIFIED.get(
                code, "[MEASURED] published shock series, identification per "
                      "its own paper")
        elif _is_shock_like(c.get("source"), code):
            # Honest label: an index of financial conditions is not identified
            # in anybody's paper, and calling its response causal would be
            # borrowing the credibility of the series beside it. Every
            # uncertainty index admitted above inherits exactly this sentence
            # - a newspaper-count index is not an FOMC surprise and the
            # screen must never let the two read alike.
            out[c["series_id"]] = (
                "[MEASURED] a conditions INDEX, not an identified shock - a "
                "response to it is a lead-lag relationship, not a causal one")
    return out


def estimate_shocks(as_of=None, con=None, q=Q, freq="M", verbose=False):
    """Estimate every outcome's response to every identified shock.

    **The shock is NOT residualised, and that is the whole point.** Everywhere
    else in this module both sides are endogenous, so the common factor has to
    come out of the regressor before the estimate means anything. A shock is
    constructed to be exogenous already - a surprise measured in a
    thirty-minute window around an FOMC statement cannot be caused by next
    quarter's inflation - and projecting the global factor out of it would
    remove precisely the variation that identifies it. Nor is the outcome
    residualised: a monetary or oil shock plausibly MOVES the common factor, so
    stripping the factor from the response would delete the effect being
    measured.

    **One FDR family per shock.** A different shock is a different question at
    a different cadence, so it is corrected within itself and never pooled -
    the precedent a design decision set and the consensus yardstick followed.
    """
    as_of = as_of or _dt.date.today()
    w = Writer()
    try:
        cat = read.catalog(limit=200000)
        by_id = {c["series_id"]: c for c in cat}
        units = {c["series_id"]: c.get("unit") for c in cat}
        places = relationships.places_for(cat)
        fams = indicators.classify(cat)

        shocks = shock_series(cat)
        if not shocks:
            return {"error": "no shock series in the catalogue - run the "
                             "`shocks` adapter first",
                    "as_of": as_of.isoformat()}

        candidates_ids = [c["series_id"] for c in cat
                          if (c.get("freq") or "") == freq
                          and places.get(c["series_id"])
                          and fams.get(c["series_id"])]
        pool = read.panel_as_of(candidates_ids + list(shocks), as_of,
                                max_points=100000)
        reps = representatives(cat, freq=freq, places=places, families=fams,
                               panel=pool, units=units)
        outcomes = [sid for sids in reps.values() for sid in sids]
        if verbose:
            # **Say what this is about to cost, before it costs it.** One FDR
            # family per shock over every outcome is the largest stage of the
            # refit, and the number of origins is a decision somebody made. A
            # stage that quietly grew from thirty origins to nine hundred
            # would look identical from the outside until Monday morning.
            #
            # 61 ms is measured, not guessed: 844.7 s over 13,833 tests on
            # 2026-08-27. A test is 13 horizons, so ~4.7 ms per regression -
            # against about 10 microseconds of actual arithmetic. What this
            # constant really measures is the cost of building a statsmodels
            # results object 13 times, which is why the honest way to shrink
            # this stage is fewer objects rather than a faster machine.
            tests = len(shocks) * len(outcomes)
            print("  %d shocks against %d outcome series = %s tests, "
                  "est. %d min" % (len(shocks), len(outcomes),
                                   format(tests, ","), tests * 0.0611 / 60))

        horizons = HORIZONS.get(freq, 12)
        changed = {}
        for sid in set(outcomes) | set(shocks):
            ch = transform.changes(pool.get(sid) or {}, units.get(sid))
            if len(ch) >= MIN_OBS:
                changed[sid] = ch

        written, survived_total, tested_total = 0, 0, 0

        # **Every origin's outcomes are estimated in ONE pass, then grouped.**
        # One FDR family per shock is unchanged - the grouping below rebuilds
        # exactly the per-shock families - but estimating inside the loop
        # meant standing up a process pool once per origin, and on Windows a
        # spawned pool re-imports the world. Forty-three spin-ups is a minute
        # of pure overhead for nothing.
        want = [(sh, sid) for sh in sorted(shocks) if changed.get(sh)
                for sid in outcomes if sid != sh and changed.get(sid)]
        if verbose:
            print("  %s pairs on %d worker%s"
                  % (format(len(want), ","), max(1, workers()),
                     "" if workers() == 1 else "s"), flush=True)
        by_shock = {}
        for (sh, sid), prof in zip(want, estimate_pairs(want, changed, horizons,
                                                        verbose=verbose,
                                                        every=5000)):
            if prof is None:
                continue
            by_shock.setdefault(sh, []).append(
                {"y": sid, "profile": prof,
                 "p": projections._edge_pvalue(prof["p"], horizons)})

        for shock_id, identification in sorted(shocks.items()):
            if not changed.get(shock_id):
                continue
            code = (by_id.get(shock_id) or {}).get("source_code") or shock_id
            tested = by_shock.get(shock_id) or []
            if not tested:
                continue
            survivors = benjamini_yekutieli(tested, q=q)
            won = {t["y"] for t in survivors}
            tested_total += len(tested)
            survived_total += len(survivors)
            if verbose:
                print("  %-18s %5d tested, %4d survived"
                      % (code, len(tested), len(survivors)))

            src = w.node("shock", code,
                         (by_id.get(shock_id) or {}).get("title") or code)
            w.link(shock_id, src, "measures")
            for item in tested:
                prof = item["profile"]
                sh = (projections.shape(prof["betas"], prof["p"],
                                        min_horizon=MIN_PEAK_HORIZON)
                      if item["y"] in won else None)
                dst = _node_for(w, by_id, places, fams, item["y"])
                detail = {
                    "method_ref": w.intern(
                        "Jorda (2005) local projections, lag-augmented "
                        "(Montiel Olea and Plagborg-Moller 2021), "
                        "Newey-West HAC; the regressor is an EXTERNALLY "
                        "identified shock and is deliberately not "
                        "residualised"),
                    "shock_series": shock_id, "y_series": item["y"],
                    "shock_code": code,
                    "y_title": (by_id.get(item["y"]) or {}).get("title"),
                    "freq": freq, "horizons": horizons,
                    "betas": prof["betas"],
                    "p_per_horizon": prof["p"],
                    "n_per_horizon": prof["n"],
                    "edge_p": item["p"], "q": item.get("q"),
                    "survived_fdr": item["y"] in won,
                    "family_size": len(tested), "family_q": q,
                    "family_correction": "Benjamini-Yekutieli (2001)",
                    "window_from": prof["window_from"],
                    "window_to": prof["window_to"],
                    "estimated_as_of": as_of.isoformat(),
                    "shape": sh,
                    "contemporaneous_r": prof.get("contemporaneous_r"),
                    "units": prof.get("units"),
                    "provenance_ref": w.intern({
                        "profile": "[MEASURED] Jorda local projections",
                        "identification": identification,
                    }),
                    "peak_horizon": (sh or {}).get("peak"),
                    "verdict": (sh["sentence"] if sh else
                                "profile not shown - estimated, did not "
                                "survive FDR (BY, q=%.2f, family: %d outcomes "
                                "for this shock)" % (q, len(tested))),
                }
                w.edge(
                    src, dst, "responds_to", "fitted",
                    (sh or {}).get("peak_beta"),
                    basis=("Jorda local projections against %s, %s %s..%s, "
                           "n=%d, estimated as of %s"
                           % (code, freq, prof["window_from"],
                              prof["window_to"], prof["n_aligned"],
                              as_of.isoformat())),
                    detail=json.dumps(detail))
                written += 1
        if verbose:
            print("  applying to the graph...")
        applied = w.apply(con=con, verbose=verbose)
        return {"shocks": len(shocks), "outcomes": len(outcomes),
                "tested": tested_total, "survived": survived_total,
                "written": written, "applied": applied,
                "as_of": as_of.isoformat(),
                "freq": freq, "family_q": q,
                "family_correction": "Benjamini-Yekutieli, one family per shock"}
    finally:
        pass
