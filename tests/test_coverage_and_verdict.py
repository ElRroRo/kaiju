"""What the scan could not see, and whether anyone judged what it did see.

Two halves of the same honesty problem. `coverage` is the scan admitting the
question it could not ask because a source went quiet; `verdict` is the owner
admitting whether the questions it did ask were worth asking.

The property that matters most for the second one is a NEGATIVE: a verdict must
never reach a scan. A design decision makes a scan a pure function of
`(store, as_of)`, and a ranker that consulted its own past verdicts would make
`tools/backtest_scan.py` a test of a model that had already seen the answers.

    python -m pytest tests/test_coverage_and_verdict.py -q
"""

import datetime as _dt
import os
import shutil
import sys
import tempfile

ROOT = tempfile.mkdtemp(prefix="kaiju-cov-test-")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests import _tmproot                                       # noqa: E402

_tmproot.use(ROOT)

import pytest                                                    # noqa: E402

from kaiju import anomaly, entity, family, verdict                # noqa: E402


# --- coverage ----------------------------------------------------------------


@pytest.fixture
def no_arrivals(monkeypatch):
    """These tests hand `_coverage` an invented catalogue in an empty store. Since the scan judges lateness by when
    periods arrived (`calendar.arrivals`, read from the store's vintages), that read would find no store; the
    arrivals are not what these tests are about, so they get none."""
    monkeypatch.setattr(anomaly._cal, "arrivals", lambda series_ids, as_of: {})

def test_coverage_counts_a_source_that_contributed_nothing(no_arrivals):
    """A source in the catalogue but absent from the panel is a GAP, not a zero."""
    cat = {1: {"source": "alive", "unit": "pct", "freq": "M"},
           2: {"source": "silent", "unit": "pct", "freq": "M"}}
    dates = [_dt.date(2026, m, 1) for m in range(1, 9)]
    panel = {1: {d: float(i) for i, d in enumerate(dates)}}
    ctx = family.Context(_dt.date(2026, 8, 28), cat, panel)
    cov = anomaly._coverage(ctx)
    assert cov["sources_total"] == 2, cov
    assert cov["sources_seen"] == 1, cov
    assert "silent" in cov["silent"], cov
    assert "contributed nothing" in cov["said"], cov["said"]


def test_coverage_measures_lateness_per_series_not_in_days(no_arrivals):
    """A day count cannot tell an annual series from a daily one.

    That is the whole reason staleness is a share of a source's own series
    being past due against their own learned interval, rather than "this
    source has not printed in N days" - which would call every annual source
    stale every day of the year.
    """
    assert 0 < anomaly.LAGGING_SHARE <= 1.0
    assert "own learned arrival interval" in anomaly._coverage(
        family.Context(_dt.date(2026, 8, 28), {}, {}))["note"]


def test_coverage_says_so_when_everything_is_advancing(no_arrivals):
    cov = anomaly._coverage(family.Context(_dt.date(2026, 8, 28), {}, {}))
    assert "said" in cov and cov["said"], cov


# --- verdict -----------------------------------------------------------------

def _fresh_verdicts():
    _tmproot.use(ROOT)
    con = verdict.connect()
    con.execute("DELETE FROM finding_verdict")
    return con


def test_a_verdict_records_and_reads_back():
    con = _fresh_verdicts()
    try:
        verdict.record("revision", "1234", "mattered",
                       ref_date=_dt.date(2026, 8, 1),
                       scan_as_of=_dt.date(2026, 8, 28), con=con)
        rows = verdict.latest(con=con)
        assert len(rows) == 1, rows
        assert list(rows.values())[0]["verdict"] == "mattered", rows
    finally:
        con.close()


def test_an_unknown_verdict_is_refused():
    con = _fresh_verdicts()
    try:
        with pytest.raises(ValueError):
            verdict.record("revision", "1", "quite-good", con=con)
    finally:
        con.close()


def test_changing_your_mind_is_kept_not_overwritten():
    """A tile called noise in August and right in November is instructive."""
    con = _fresh_verdicts()
    try:
        verdict.record("scan", "7", "noise", con=con)
        verdict.record("scan", "7", "mattered", con=con)
        n = con.execute("SELECT count(*) FROM finding_verdict").fetchone()[0]
        assert n == 2, "history was overwritten"
        assert verdict.latest(con=con)[("scan", "7", None)]["verdict"] \
            == "mattered"
    finally:
        con.close()


def test_a_verdict_never_reaches_the_scan():
    """The property the whole backtest rests on.

    `anomaly` must not import `verdict` at all. A ranker that read its own
    past verdicts would break the design's purity in the one place it costs
    the most.
    """
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "kaiju", "anomaly.py"),
        encoding="utf-8").read()
    assert "import verdict" not in src, "the scan can see verdicts"
    assert "verdict." not in src.replace("verdicts", ""), \
        "the scan references verdicts"


def test_calibration_is_not_claimed_on_a_handful():
    """Five weights calibrated against a dozen verdicts is worse than none."""
    con = _fresh_verdicts()
    try:
        verdict.record("scan", "1", "noise", con=con)
        s = verdict.summary(con=con)
        assert s["enough_to_calibrate"] is False, s
        assert "stay uncalibrated" in s["calibration_note"], s
    finally:
        con.close()


# --- the entity page's central refusal ---------------------------------------

def test_the_entity_page_has_no_composite_score():
    """A country page is exactly where an instability index would appear.

    worldmonitor's is 40% baseline plus 20% unrest plus 20% security plus 20%
    news velocity - five hand-picked weights producing a number that cannot be
    checked and cannot be wrong. Kaiju holds better inputs and would produce a
    more convincing version of the same unfalsifiable thing, so the assertion
    is that no such field exists.
    """
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "kaiju", "entity.py"),
        encoding="utf-8").read()
    # Payload KEYS, not prose - the module talks about composite scores at
    # length in order to refuse them, and an assertion on the word would fire
    # on its own explanation.
    for banned in ('"score"', '"composite"', '"instability"', '"risk"',
                   '"index"', '"rating"'):
        assert banned + ":" not in src, banned


def test_dense_types_exclude_what_has_nothing_underneath():
    """Firms carry zero attached series, so a firm page would be empty."""
    assert "firm" not in entity.DENSE_TYPES, entity.DENSE_TYPES


def teardown_module(_m):
    _tmproot.restore_real()
    shutil.rmtree(ROOT, ignore_errors=True)
