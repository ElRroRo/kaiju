"""Offline tests for the shared change transform. No network, no store.

The property worth defending is that **a series is never silently emptied**.
The estimator this feeds used to keep a point only when both ends of the
difference were strictly positive and had no `else` branch, so a spread, a net
balance or a negative policy rate produced no observations at all and reported
no error. Six thousand of the store's fifteen thousand series carry at least
one non-positive value, and a routinely negative one lost everything.

    python -m pytest tests/test_transform.py -q
"""

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import projections, transform  # noqa: E402


def _monthly(values, start=dt.date(1995, 1, 1)):
    out, d = {}, start
    for v in values:
        out[d] = v
        d = dt.date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return out


def test_a_negative_series_survives():
    """A trade balance is negative throughout and must still produce changes."""
    balance = _monthly([-40.0 - i * 0.1 for i in range(200)])
    old = projections._growth(balance)
    new = transform.changes(balance, "Mil. of $")
    assert old == {}, "the old rule is expected to empty this series"
    assert len(new) == 199, len(new)
    assert all(abs(v + 0.1) < 1e-9 for v in new.values()), "first differences"


def test_a_series_that_crosses_zero_survives_whole():
    """A policy rate through zero must not lose the points around the crossing."""
    rate = _monthly([2.0, 1.0, 0.5, 0.0, -0.25, -0.5, -0.25, 0.0, 0.5] * 20)
    ch = transform.changes(rate, "pct")
    assert len(ch) == len(rate) - 1, (len(ch), len(rate))


def test_a_rate_is_differenced_and_an_index_is_logged():
    """The unit decides, and the two spellings of an index must agree."""
    assert transform.kind("pct", [1.0, 2.0]) == "diff"
    assert transform.kind("% Chg. at Annual Rate", [1.0, 2.0]) == "diff"
    assert transform.kind("Percentage Points", [1.0, 2.0]) == "diff"
    # The old four-item list put bare `index` on the differencing side while
    # every `Index 2017=100` spelling fell through to logs, so one economic
    # object was transformed two ways depending on which source spelled it.
    assert transform.kind("index", [100.0, 110.0]) == "log"
    assert transform.kind("Index 2017=100", [100.0, 110.0]) == "log"


def test_a_positive_series_is_unchanged_by_the_new_rule():
    """The case that already worked must keep working, to the last digit."""
    index = _monthly([100.0 * (1.003 ** i) for i in range(300)])
    old = projections._growth(index)
    new = transform.changes(index, "Index 1982-1984=100")
    assert set(old) == set(new)
    for d in old:
        assert abs(old[d] - new[d]) < 1e-12


def test_a_window_with_one_bad_point_falls_back_rather_than_dropping():
    """One non-positive value must not delete the rest of the history."""
    vals = [100.0] * 50 + [-1.0] + [100.0] * 50
    ch = transform.changes(_monthly(vals), "Mil. of $")
    assert len(ch) == 100, len(ch)


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
