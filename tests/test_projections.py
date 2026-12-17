"""Offline tests for the design's local projections. No network, no store.

The property worth defending is that the estimator **recovers a propagation
delay it was not told about**, and stays quiet when there is nothing to find.
A profile that fires on noise would be worse than no profile at all, because
it would look exactly like a finding.

    python tests/test_projections.py
"""

import datetime as dt
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import projections  # noqa: E402


def _series(values, start=dt.date(1995, 1, 1)):
    """A monthly level series from a list of growth rates."""
    out, level, d = {}, 100.0, start
    for v in values:
        level *= math.exp(v)
        out[d] = level
        d = dt.date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return out


def test_recovers_a_known_delay():
    """y responds to x with a three-month delay; the profile must find it."""
    rng = random.Random(7)
    n = 400
    x = [rng.gauss(0, 1.0) for _ in range(n)]
    lag, strength = 3, 0.8
    y = [(strength * x[i - lag] if i >= lag else 0.0) + rng.gauss(0, 0.35)
         for i in range(n)]

    prof = projections.profile_for(_series(x), _series(y))
    assert prof is not None, "estimator refused a clean 400-point pair"
    sh = projections.shape(prof["betas"], prof["p"])
    assert sh is not None, "no horizon was significant on a planted effect"
    assert sh["peak"] == lag, (
        "peak at horizon %s, planted at %s" % (sh["peak"], lag))
    assert abs(prof["betas"][lag] - strength) < 0.25, prof["betas"][lag]
    print("ok  recovers a planted 3-month delay at the right horizon")


def test_silent_on_noise():
    """Two independent series must not produce a profile."""
    rng = random.Random(11)
    n = 400
    x = [rng.gauss(0, 1.0) for _ in range(n)]
    y = [rng.gauss(0, 1.0) for _ in range(n)]
    prof = projections.profile_for(_series(x), _series(y))
    assert prof is not None
    sh = projections.shape(prof["betas"], prof["p"], alpha=0.01)
    assert sh is None, "found a response between two independent series"
    print("ok  stays silent on independent series")


def test_orthogonalise_removes_the_common_factor():
    """A sector that is pure aggregate must have no shock left."""
    rng = random.Random(3)
    n = 300
    agg = {}
    sec = {}
    d = dt.date(1995, 1, 1)
    for i in range(n):
        a = rng.gauss(0, 1.0)
        agg[d] = a
        sec[d] = 2.0 * a          # nothing sector-specific at all
        d = dt.date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    resid = projections.orthogonalise(sec, agg)
    assert resid is not None
    worst = max(abs(v) for v in resid.values())
    assert worst < 1e-6, "common factor survived orthogonalisation: %g" % worst
    print("ok  orthogonalisation leaves nothing when a sector is pure aggregate")


def test_edge_pvalue_is_conservative():
    """Within-edge correction must not reward looking at many horizons."""
    ps = [0.04] + [None] * 3 + [0.9] * 9
    p = projections._edge_pvalue(ps)
    assert p > 0.04, "picking the best horizon was not penalised"
    assert p <= 1.0
    print("ok  the edge p-value is Bonferroni-corrected across horizons")


def test_bh_controls_the_family():
    items = [{"p": p} for p in (0.001, 0.02, 0.2, 0.5, 0.9)]
    survivors = projections.benjamini_hochberg(items, q=0.10)
    assert survivors, "nothing survived a family with a clear signal"
    assert all(s["p"] <= 0.2 for s in survivors)
    assert all("q" in s for s in survivors)
    assert len(projections.benjamini_hochberg(
        [{"p": p} for p in (0.4, 0.6, 0.8)], q=0.10)) == 0
    print("ok  Benjamini-Hochberg admits signal and rejects a null family")


def test_shape_is_a_profile_not_a_lag():
    betas = [0.0, 0.1, 0.5, 0.4, 0.05]
    ps = [0.9, 0.02, 0.001, 0.01, 0.8]
    sh = projections.shape(betas, ps)
    assert sh["onset"] == 1 and sh["peak"] == 2 and sh["decay"] == 3, sh
    assert "gone by" in sh["sentence"], sh["sentence"]
    print("ok  reports onset, peak and decay rather than a single number")


def main():
    for fn in (test_recovers_a_known_delay, test_silent_on_noise,
               test_orthogonalise_removes_the_common_factor,
               test_edge_pvalue_is_conservative,
               test_bh_controls_the_family,
               test_shape_is_a_profile_not_a_lag):
        fn()
    print("\nall projection tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
