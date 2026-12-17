"""Offline tests for Diebold-Yilmaz connectedness. No network, no store.

Two properties are worth defending, and the second was a real defect found by
running the layer rather than by reading it.

**The decomposition must find the direction of transmission.** On a system
built so that one variable drives the others and nothing drives it back, that
variable must come out as the net transmitter. A connectedness table that
cannot recover a planted sender is measuring its own arithmetic.

**A duplicated node must not be allowed to dominate.** The first live run
returned four CFA-franc countries as the largest net transmitters with
byte-identical scores, because a pegged exchange rate is one series entering
the panel once per country that pegs to it, and a variance decomposition hands
a variable's forecast error to its own copy before it reaches anything real.

    python -m pytest tests/test_connectedness.py -q
"""

import datetime as dt
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import connectedness  # noqa: E402


def _driver_system(n=300, k=5, seed=3):
    """x0 drives x1..xk-1 with a one-period lag; nothing drives x0."""
    rng = random.Random(seed)
    cols = [[rng.gauss(0, 1.0) for _ in range(n)]]
    for _j in range(1, k):
        col = [rng.gauss(0, 0.4) for _ in range(n)]
        for t in range(1, n):
            col[t] += 0.8 * cols[0][t - 1]
        cols.append(col)
    return [[cols[j][t] for j in range(k)] for t in range(n)]


def test_recovers_the_net_transmitter():
    import numpy as np
    X = np.asarray(_driver_system(), dtype=float)
    phis, sigma = connectedness.fit_var(X)
    assert phis is not None
    theta = connectedness.gfevd(phis, sigma, horizon=8)
    m = connectedness.measures(theta)
    net = m["net"]
    assert net[0] == max(net), (
        "the planted driver must be the largest net transmitter; got %r"
        % [round(v, 1) for v in net])
    assert net[0] > 0 > min(net), net


def test_rows_are_normalised_and_shares_are_bounded():
    import numpy as np
    X = np.asarray(_driver_system(), dtype=float)
    phis, sigma = connectedness.fit_var(X)
    theta = connectedness.gfevd(phis, sigma, horizon=8)
    for row in theta:
        assert abs(float(sum(row)) - 1.0) < 1e-9, float(sum(row))
        assert all(-1e-9 <= v <= 1.0 + 1e-9 for v in row)
    tci = connectedness.measures(theta)["tci"]
    assert 0.0 <= tci <= 100.0, tci


def test_a_duplicated_series_is_detected():
    """Two copies of one series must be recognised, not scored twice."""
    rng = random.Random(9)
    base, d = {}, dt.date(1990, 1, 1)
    for _i in range(200):
        base[d] = rng.gauss(0, 1.0)
        d = dt.date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    twin = {k: v * 1.0001 for k, v in base.items()}
    other = {k: rng.gauss(0, 1.0) for k in base}
    assert connectedness._duplicate(base, twin) is True
    assert connectedness._duplicate(base, other) is False


def test_clusters_aggregate_without_losing_mass():
    import numpy as np
    X = np.asarray(_driver_system(k=6), dtype=float)
    phis, sigma = connectedness.fit_var(X)
    theta = connectedness.gfevd(phis, sigma, horizon=8)
    labels = [{"series_id": i, "place": "AAA" if i < 3 else "BBB",
               "family": "prices" if i < 3 else "labour",
               "code": "S%d" % i, "title": "s%d" % i}
              for i in range(X.shape[1])]
    out = connectedness.clusters(theta, labels, "family")
    assert out["names"] == ["labour", "prices"]
    assert sum(out["sizes"]) == X.shape[1]
    # Every block row must be a percentage of that block's own rows, so the
    # whole matrix sums to 100 per row-group.
    for row in out["matrix"]:
        assert 0.0 <= sum(row) <= 100.0 + 1e-6, sum(row)


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
