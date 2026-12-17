"""One shape for every FDR family the scan runs.

A design decision rules that **a different question asked at a different
cadence earns its own family**, and the scan already obeyed it once: the
consensus yardstick was scored in its own Benjamini-Hochberg family because
pooling forty-one annual forecast errors into the daily scan's twelve thousand
tests would have made the yardstick invisible rather than absent, which is the
worst of both.

That block was written inline, and three more questions now want the same
treatment - revisions, entity convergence, and cross-source contradiction.
Four hand-rolled copies of a pool, a step-up, a fallback and a note is exactly
how the three transmission implementations drifted apart until one of them
returned layer names where another drew a curve. `kaiju/transmission.py` exists
because of that. This module exists so it does not happen again.

**What a family is.** A question, the cadence it is asked at, a builder that
turns the store into scored candidates, and a renderer that turns a surviving
candidate into a sentence. Everything else - the weighting, the step-up, the
fallback when nothing clears, the reporting of its own size - is the same for
all of them and lives here.

**What a family must preserve.** A design decision makes a scan a pure
function of `(store, as_of)`. A builder gets a `Context` and nothing else: no
wall clock, no ranker state, no cache. That is not tidiness. The backtest in
`tools/backtest_scan.py` replays the ranker across two years of rewind points,
and a family that consults the clock makes every one of those replays a lie.

**A family that clears nothing says so in its own words.** Borrowing the main
scan's note would tell the reader that twelve thousand series tests failed to
clear when what actually happened is that three hundred revision tests did.
Each block reports its own `tested`, its own `fdr_significant` and its own
sentence, in its own units.

Pure ASCII by project convention.
"""


def weighted_bh(items, q=0.10):
    """Weighted Benjamini-Hochberg. Returns the items that survive, with `q`.

    Genovese, Roeder & Wasserman, "False discovery control with p-value
    weighting", Biometrika 93:509-524 (2006). Weights are normalised to mean
    one and p-values divided by them before the standard step-up, which is
    conservative - so weighting cannot inflate the false-discovery rate,
    exactly the condition a design decision attached to admitting Tier 3 data
    at all.

    Moved here from `anomaly` unchanged when the second family was extracted.
    `anomaly.weighted_bh` remains a re-export, because the name is referenced
    from outside this package.
    """
    if not items:
        return []
    mean_w = sum(i["weight"] for i in items) / float(len(items))
    if mean_w <= 0:
        return []
    for i in items:
        i["p_weighted"] = min(1.0, i["p"] / (i["weight"] / mean_w))
    ordered = sorted(items, key=lambda i: i["p_weighted"])
    n = len(ordered)
    cutoff = 0
    for rank, i in enumerate(ordered, start=1):
        if i["p_weighted"] <= q * rank / n:
            cutoff = rank
    survivors = ordered[:cutoff]
    # The BH-adjusted q is the smallest p_(j) n / j over j >= rank, so it never decreases down the list and every
    # survivor's q is at most the threshold. p n / rank alone gave a tie at the p floor q = 0.555 on a 0.10 test
    # (five-episode test, 2026-12-10).
    running = 1.0
    for rank in range(cutoff, 0, -1):
        i = survivors[rank - 1]
        running = min(running, i["p_weighted"] * n / rank)
        i["q"] = min(1.0, running)
    return survivors


class Context:
    """What every family is allowed to read, and nothing else.

    The panel is the expensive part of a scan - fifteen thousand series read
    bitemporally out of Parquet - so it is built once by `anomaly.scan` and
    handed to each family rather than rebuilt per family.

    The ontology connection is opened lazily and at most once. `kaiju_meta`
    is single-writer, and a scan that opened four connections to it because it
    ran four families would be four times the contention for no benefit.
    """

    def __init__(self, as_of, catalogue, panel, latest_change=None,
                 series_p=None):
        self.as_of = as_of
        self.catalogue = catalogue
        self.panel = panel
        # {series_id: (change, ref_date, z)} from the pooled series family,
        # so a family that needs the same transform does not recompute it.
        self.latest_change = latest_change or {}
        # {series_id: empirical p} from the own-history yardstick. The
        # convergence family asks a question ABOUT those p-values, so it must
        # read the same ones the home screen was ranked on - recomputing them
        # would let the two screens disagree about the same series.
        self.series_p = series_p or {}
        # A side channel for facts a builder learns that are not findings.
        # The contradiction family discovers which source pairs are one
        # measurement republished rather than two witnesses - true, useful, and
        # not a tile. `run` copies whatever is left here onto the block.
        self.extra = {}
        self._con = None

    def note(self, family_name, **facts):
        self.extra.setdefault(family_name, {}).update(facts)

    def ontology(self):
        if self._con is None:
            from . import ontology
            self._con = ontology.connect()
        return self._con

    def close(self):
        if self._con is not None:
            try:
                self._con.close()
            finally:
                self._con = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False


class Family:
    """One question, scored in its own FDR family.

    `build(ctx)` returns candidate dicts. Each needs at minimum `p` and
    `weight`; everything else is the family's own business and is carried
    through to the tile untouched.

    `why(tile)` returns the sentence the tile reads as. A design decision as amended:
    the sentence is the claim. Sortable handles may ride along beside it, but
    the reader is shown a sentence.
    """

    def __init__(self, name, question, cadence, build, why,
                 unit="findings", show_when_empty=8):
        self.name = name
        self.question = question
        self.cadence = cadence
        self.build = build
        self.why = why
        # What `tested` counts. A family reporting "2,900 tested" without
        # saying they were entities invites the reader to compare it against
        # the series family's twelve thousand, which is not a comparison.
        self.unit = unit
        # How many to show when nothing clears. An empty screen is not a
        # useful answer and neither is a fabricated one, so the largest are
        # shown and labelled - the same posture the main scan takes.
        self.show_when_empty = show_when_empty


def run(fam, ctx, q=0.10):
    """Score one family. Never raises.

    A family that fails must not take the scan down, and must not vanish
    quietly either - the same rule the relationship yardstick has always had.
    A broken family returns a block carrying its error, so it is reported as
    broken rather than as empty. Those are different answers and the reader is
    entitled to tell them apart.
    """
    block = {
        "name": fam.name,
        "question": fam.question,
        "cadence": fam.cadence,
        "unit": fam.unit,
        "tiles": [],
        "tested": 0,
        "surviving": 0,
        "fdr_significant": False,
        "q": q,
        "family": ("scored in its own FDR family, per a design decision - %s "
                   "is a different question at a different cadence from the "
                   "daily series scan" % fam.question),
        "note": None,
        "error": None,
    }
    try:
        pool = list(fam.build(ctx) or [])
    except Exception as e:
        block["error"] = "%s: %s" % (type(e).__name__, e)
        block["note"] = ("this family could not be scored: %s"
                         % block["error"])
        return block

    block.update(ctx.extra.get(fam.name) or {})
    block["tested"] = len(pool)
    if not pool:
        block["note"] = ("nothing to test - no %s were eligible for this "
                         "family on %s" % (fam.unit, ctx.as_of.isoformat()))
        return block

    survivors = weighted_bh(pool, q=q)
    block["fdr_significant"] = bool(survivors)
    block["surviving"] = len(survivors)
    if survivors:
        tiles = survivors
    else:
        tiles = sorted(pool, key=lambda c: c["p"])[:fam.show_when_empty]
        for t in tiles:
            t["q"] = None
        block["note"] = ("nothing cleared FDR at q=%.2f over %d %s; showing "
                         "the largest, which are NOT significant"
                         % (q, len(pool), fam.unit))
    for t in tiles:
        try:
            t["why"] = fam.why(t)
        except Exception as e:
            # A renderer that throws must cost its own sentence, not the tile.
            t["why"] = "(could not render: %s: %s)" % (type(e).__name__, e)
    block["tiles"] = tiles
    return block
