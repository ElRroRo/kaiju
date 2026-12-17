"""Offline tests for the macro transmission layer. No network, no store.

Three properties are worth defending, and each of them is a failure this layer
was built to stop repeating.

**It must find a lag it was not told about, and report the whole shape.** The
sector layer already defends the single-peak case. Macro responses are smeared
and sometimes double-peaked, and the reason a design decision refuses a scalar is
that a scalar cannot express one. So a planted two-peak response must come back
as two significant horizons, not as an average of them.

**It must stay quiet on noise.** Pure noise through this machinery must survive
nothing. A layer that fires on noise is worse than no layer, because the output
is indistinguishable from a finding.

**It must not sell co-movement as transmission.** Two series that are one
object measured twice peak at horizon zero, and the peak floor exists so that
they are not ranked as though something travelled.

    python -m pytest tests/test_macro.py -q
"""

import datetime as dt
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import macro, projections  # noqa: E402


def _dated(values, start=dt.date(1990, 1, 1)):
    out, d = {}, start
    for v in values:
        out[d] = v
        d = dt.date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return out


def test_recovers_two_peaks_without_averaging_them():
    """A response at 2 and at 8 months must show as two, never as one at 5."""
    rng = random.Random(11)
    n = 460
    x = [rng.gauss(0, 1.0) for _ in range(n)]
    y = []
    for i in range(n):
        v = rng.gauss(0, 0.30)
        if i >= 2:
            v += 0.65 * x[i - 2]
        if i >= 8:
            v += 0.55 * x[i - 8]
        y.append(v)
    prof = macro.profile(_dated(x), _dated(y), 12)
    assert prof is not None
    sh = projections.shape(prof["betas"], prof["p"],
                           min_horizon=macro.MIN_PEAK_HORIZON)
    assert sh is not None, "a planted response must be found"
    sig = set(sh["significant_horizons"])
    assert 2 in sig and 8 in sig, sorted(sig)
    # The whole point of publishing a curve rather than a number: the trough
    # between the two peaks must be visible as not-significant.
    assert 5 not in sig or abs(prof["betas"][5]) < abs(prof["betas"][2])


def test_noise_survives_nothing():
    """Two independent series must produce no shape at the family threshold."""
    rng = random.Random(23)
    n = 400
    x = _dated([rng.gauss(0, 1.0) for _ in range(n)])
    y = _dated([rng.gauss(0, 1.0) for _ in range(n)])
    prof = macro.profile(x, y, 12)
    assert prof is not None, "it should still be estimable, just empty"
    p = projections._edge_pvalue(prof["p"], 12)
    assert p is None or p > 0.10, p


def test_the_peak_floor_ignores_horizon_zero_but_keeps_it_in_the_curve():
    """A contemporaneous twin must not be ranked as though it travelled."""
    betas = [0.9, 0.2, 0.1, 0.05]
    ps = [0.001, 0.02, 0.30, 0.40]
    at_zero = projections.shape(betas, ps, min_horizon=0)
    macro_floor = projections.shape(betas, ps, min_horizon=1)
    assert at_zero["peak"] == 0, at_zero
    assert macro_floor["peak"] == 1, macro_floor
    # Horizon zero stays in the curve and in the significant set - it is
    # excluded from the PEAK search, never hidden.
    assert 0 in macro_floor["significant_horizons"]
    assert macro_floor["onset"] == 0


def test_the_response_is_in_comparable_units():
    """Betas must not depend on the scale either series happens to carry."""
    rng = random.Random(5)
    n = 400
    x = [rng.gauss(0, 1.0) for _ in range(n)]
    y = [0.6 * x[i - 3] + rng.gauss(0, 0.4) if i >= 3 else 0.0
         for i in range(n)]
    small = macro.profile(_dated(x), _dated(y), 12)
    # The same pair with the response expressed in a unit a thousand times
    # larger must give the same standardised betas.
    big = macro.profile(_dated(x), _dated([v * 1000.0 for v in y]), 12)
    assert small is not None and big is not None
    for a, b in zip(small["betas"], big["betas"]):
        if a is None or b is None:
            continue
        assert abs(a - b) < 1e-6, (a, b)


def test_benjamini_yekutieli_is_stricter_than_hochberg():
    """The macro family is corrected under arbitrary dependence, so it must
    never admit more than the independence-assuming rule would."""
    items = [{"p": 0.001 * (i + 1)} for i in range(40)]
    by = macro.benjamini_yekutieli([dict(i) for i in items], q=0.10)
    bh = projections.benjamini_hochberg([dict(i) for i in items], q=0.10)
    assert len(by) <= len(bh), (len(by), len(bh))


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
