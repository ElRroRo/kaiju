"""The new FDR families, against a store built to make each one answerable.

`anomaly.scan` grew a second family for consensus and then three more, and the
whole argument for `kaiju/family.py` is that four hand-rolled copies of a pool,
a step-up and a fallback would drift apart the way the three transmission
implementations did. So what is checked here is not only that each family
finds what it should - it is that each one **reports its own size, its own
verdict and its own sentence**, because a family that borrowed the main scan's
note would tell the reader that twelve thousand series tests failed to clear
when three hundred revision tests did.

Two of these tests exist because the first build shipped the bug they now
catch, and both were found by looking at output rather than at code:

  * the contradiction family scored IMF against TCMB on Turkish CPI, whose
    median historical gap is 1.9e-16 - floating-point zero, because the IMF
    number IS the TCMB number. Against a baseline of zero any difference is
    infinitely unusual, so pure float noise cleared FDR.
  * the convergence family's top hits were Guinea and Guyana, where the
    "converging" series were four IMF monetary aggregates that are near
    identical by construction. One story counted four times.

    python -m pytest tests/test_families.py -q
"""

import datetime as _dt
import os
import shutil
import sys
import tempfile

ROOT = tempfile.mkdtemp(prefix="kaiju-families-test-")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests import _tmproot                                       # noqa: E402

_tmproot.use(ROOT)

from kaiju import anomaly, family, ontology, read, store  # noqa: E402

TODAY = _dt.date(2026, 8, 28)


def _months(n, end=None):
    """`n` month-starts ending at `end`, oldest first."""
    end = end or _dt.date(2026, 8, 1)
    out, y, m = [], end.year, end.month
    for _i in range(n):
        out.append(_dt.date(y, m, 1))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(out))


def _ctx(as_of=TODAY, panel=None, series_p=None):
    """A context over whatever store exists.

    The abstraction tests do not need a catalogue at all and must not depend on
    having been run after the ones that build one - a suite whose result
    depends on file order is the failure `conftest` was written to stop.
    """
    try:
        cat = {c["series_id"]: c for c in read.catalog(limit=100000)}
    except read.StoreNotReady:
        cat = {}
    return family.Context(as_of, cat, panel or {}, series_p=series_p)


# --- the abstraction ---------------------------------------------------------

def test_a_broken_family_is_reported_broken_not_empty():
    """The rule the relationship yardstick has always had, generalised.

    "Asked and found nothing" and "could not ask" are different answers and a
    reader is entitled to tell them apart. A family that raises must not take
    the scan down and must not look like a quiet zero either.
    """
    def explode(_ctx):
        raise RuntimeError("the store fell over")

    fam = family.Family("boom", "a question", "daily", explode, lambda t: "",
                        unit="things")
    block = family.run(fam, _ctx())
    assert block["error"] is not None, block
    assert "the store fell over" in block["error"], block
    assert block["tiles"] == [], block
    assert block["fdr_significant"] is False, block


def test_each_family_reports_its_own_size_and_units():
    """A family that borrows the main scan's note misdescribes its own test."""
    def two(_ctx):
        return [{"p": 0.9, "weight": 1.0, "series_id": 1},
                {"p": 0.8, "weight": 1.0, "series_id": 2}]

    fam = family.Family("small", "a narrow question", "weekly", two,
                        lambda t: "because", unit="pairs")
    block = family.run(fam, _ctx())
    assert block["tested"] == 2, block
    assert block["unit"] == "pairs", block
    assert "2 pairs" in block["note"], block["note"]
    assert block["cadence"] == "weekly", block
    # And the sentence is the claim, on every tile it shows.
    assert all(t["why"] == "because" for t in block["tiles"]), block


def test_a_renderer_that_throws_costs_its_sentence_not_the_tile():
    def one(_ctx):
        return [{"p": 0.5, "weight": 1.0, "series_id": 1}]

    def bad_why(_t):
        raise ValueError("nope")

    fam = family.Family("r", "q", "daily", one, bad_why, unit="things")
    block = family.run(fam, _ctx())
    assert len(block["tiles"]) == 1, block
    assert "could not render" in block["tiles"][0]["why"], block


# --- the revision family -----------------------------------------------------

def _store_with_revisions():
    """One heavily revised series and one that has never been revised.

    **Every vintage is stamped explicitly, relative to this module's TODAY.**
    Letting `store.ingest` stamp the wall clock made this fixture a time bomb:
    `TODAY` is a fixed date, `read.revisions` filters `vintage_date <= as_of`,
    and so from 2026-08-29 onwards every revision here was in the reader's
    future and the fixture produced nothing at all. One test failed honestly
    and two passed vacuously over an empty pool.

    It also has to SPREAD them. `anomaly._build_revisions` needs at least
    MIN_REVISIONS restatements older than the recent window and at least one
    inside it; thirty revisions sharing a single vintage date are all
    "recent", leave no history to score against, and build no pool however
    the dates line up with today.
    """
    _tmproot.use(ROOT)
    store._primed.clear()
    store._horizon.clear()
    store._pending.clear()
    con = store.connect()
    dates = _months(60)
    # Baseline: sixty monthly points, then thirty small revisions to build a
    # revision distribution, then one large one inside the recent window.
    base = {d: 100.0 + i for i, d in enumerate(dates)}
    store.ingest(con, "t", "REVISED", base, freq="M", unit="index",
                 revising=True, vintage_date=TODAY - _dt.timedelta(days=400))
    store.flush()
    for k in range(30):
        d = dates[10 + k]
        store.ingest(con, "t", "REVISED", {d: base[d] + 0.05},
                     freq="M", unit="index", revising=True,
                     vintage_date=TODAY - _dt.timedelta(days=380 - 10 * k))
        store.flush()
    # And one restatement inside the recent window, which is the one the
    # family reports. The other thirty are the baseline it is measured on.
    last = dates[45]
    store.ingest(con, "t", "REVISED", {last: base[last] + 4.0},
                 freq="M", unit="index", revising=True,
                 vintage_date=TODAY - _dt.timedelta(days=1))
    store.flush()
    # A never-revised series, to prove eligibility is about vintages.
    store.ingest(con, "t", "FLAT", base, freq="M", unit="index",
                 revising=True, vintage_date=TODAY - _dt.timedelta(days=400))
    store.flush()
    store.export_catalog(con)
    read._con = None
    return con


def test_a_series_never_revised_produces_no_revision_tile():
    """Eligibility is the presence of a revision, not the shape of a number."""
    _store_with_revisions()
    ctx = _ctx()
    pool = anomaly._build_revisions(ctx)
    ctx.close()
    codes = {p["code"] for p in pool}
    # An empty pool would satisfy the claim below without testing it, and did
    # for a week. The revised series must actually be in there.
    assert "REVISED" in codes, codes
    assert "FLAT" not in codes, codes


def test_the_revision_family_rewinds():
    """Bitemporal or the backtest is a lie.

    Replayed before any of the revisions were made, the family must see fewer
    of them - never more, and never today's answer filtered to a past window.
    """
    _store_with_revisions()
    rows_now = read.revisions(TODAY)
    rows_then = read.revisions(_dt.date(2000, 1, 1))
    assert len(rows_then) < len(rows_now), (len(rows_then), len(rows_now))
    assert rows_then == [], rows_then


def test_a_revision_is_measured_against_that_series_own_history():
    """The whole point: a series always revised heavily is not news when it is.

    The empirical p-value has a floor of 1/(n+1), so the tile can never claim
    more evidence than the length of the revision record supports.
    """
    _store_with_revisions()
    ctx = _ctx()
    pool = anomaly._build_revisions(ctx)
    ctx.close()
    assert pool, "nothing to measure - the fixture built no revision pool"
    for p in pool:
        assert p["p"] >= 1.0 / (1.0 + p["n_baseline"]) - 1e-12, p
        assert p["n_baseline"] >= anomaly.MIN_REVISIONS, p
        # And it says which kind of restatement it was, because a dated
        # revision and a silent one are the same arithmetic and different news.
        assert p["revision_kind"] in ("published", "observed", "mixed"), p


# --- the convergence family --------------------------------------------------

def test_an_entity_with_one_series_never_converges():
    ctx = _ctx(series_p={1: 0.001})
    pool = anomaly._build_convergence(ctx)
    ctx.close()
    assert pool == [], pool


def test_convergence_needs_more_than_one_measurement_family():
    """The Guinea case: four monetary aggregates are one story, not four.

    `MIN_FAMILIES` is the gate, and it is the one thing worldmonitor's
    convergence detector gets right - three distinct event types before it
    fires. Without this the family reports collinearity as news.
    """
    assert anomaly.MIN_FAMILIES >= 2, anomaly.MIN_FAMILIES


def test_convergence_reports_entities_tested_not_series():
    """A family reporting its size in the wrong unit invites a false compare."""
    fams = [f for f in anomaly._families() if f.name == "convergence"]
    assert fams and fams[0].unit == "entities", fams


# --- the contradiction family ------------------------------------------------

def test_two_sources_republishing_one_number_are_not_a_contradiction():
    """The IMF/TCMB Turkish CPI false positive, which shipped once.

    Their median historical gap is floating-point zero because the IMF number
    IS the TCMB number. Against a baseline of zero, any difference at all
    scores as infinitely unusual - `_robust_z`'s own disease in a new family,
    and it takes the same cure: a floor tied to the series' own scale.
    """
    assert anomaly.IDENTICAL_REL > 0, anomaly.IDENTICAL_REL
    # A pair whose typical gap is float noise against a scale of ~0.27 must sit
    # below the floor, and one differing by a tenth of a point must not.
    scale = 0.27
    assert 1.9e-16 <= anomaly.IDENTICAL_REL * scale
    assert 0.1 > anomaly.IDENTICAL_REL * scale


def test_contradiction_never_adjudicates():
    """`credibility.py` refuses to pick a winner and this inherits that."""
    tile = {
        "source": "imf", "other_source": "eurostat",
        "title": "consumer price inflation, DEU", "gap": 0.4,
        "ref_date": "2026-06-01", "value": 2.1, "other_value": 1.7,
        "typical_gap": 0.05, "p_empirical": 0.02, "n_baseline": 120,
        "compared_as": "growth",
    }
    said = anomaly._why_contradiction(tile)
    assert "imf" in said and "eurostat" in said, said
    assert "does not adjudicate" in said, said
    assert "wrong" in said, said


def test_growth_comparison_is_stated_as_base_year_invariant():
    """Why two indices may be differenced at all, said on the tile itself."""
    tile = {
        "source": "a", "other_source": "b", "title": "x", "gap": 1.0,
        "ref_date": "2026-06-01", "value": 1.0, "other_value": 2.0,
        "typical_gap": 0.1, "p_empirical": 0.02, "n_baseline": 50,
        "compared_as": "growth",
    }
    assert "cancels the base year" in anomaly._why_contradiction(tile)


def teardown_module(_m):
    _tmproot.restore_real()
    shutil.rmtree(ROOT, ignore_errors=True)


def test_bh_q_is_monotone_and_within_the_threshold():
    """Tied p-values at the empirical floor once gave the first survivor q = 0.555 on a 0.10 test."""
    from kaiju.family import weighted_bh
    items = [{"p": 0.001, "weight": 1.0} for _ in range(30)] + [{"p": 0.5, "weight": 1.0} for _ in range(570)]
    out = weighted_bh(items, q=0.10)
    assert len(out) == 30
    qs = [i["q"] for i in out]
    assert all(q <= 0.10 for q in qs), qs[:3]
    assert qs == sorted(qs)
