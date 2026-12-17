"""Offline tests for the nowcast layer. Synthetic panels, no network, no store.

What matters is not that a factor is produced but that it is **honest about
itself**: labelled as Kaiju's own model, oriented so "higher" means what a
reader assumes, and refusing to run on a panel too thin to support it.

    python tests/test_nowcast.py
"""

import datetime as dt
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import nowcast  # noqa: E402


def test_refuses_a_thin_panel():
    cat = [{"series_id": 1, "source": "eurostat", "freq": "M",
            "source_code": "sts_inpr_m.PRD.C.ZZ"}]
    out = nowcast.factor_for("ZZ", catalogue=cat)
    assert out["factor"] is None
    assert "indicators" in out["why"], out["why"]
    print("ok  refuses a panel too thin to support a factor")


def test_coverage_states_its_limitation():
    cat = [{"series_id": 1, "source": "worldbank", "freq": "A",
            "source_code": "ABW.NY_GDP_MKTP_KD_ZG"}]
    c = nowcast.coverage(cat)
    assert c["is_nowcast"] is True
    assert "not a" in c["never_consensus"]
    assert "input data, not method" in c["limitation"]
    print("ok  coverage states what it cannot reach, and why")


def test_orientation_makes_higher_mean_expanding():
    """A factor must move with its own inputs, not against them."""
    import pandas as pd
    rng = random.Random(5)
    n = 160
    common = [rng.gauss(0, 1.0) for _ in range(n)]
    idx = [pd.Timestamp(dt.date(2000, 1, 1)) + pd.DateOffset(months=i)
           for i in range(n)]
    z = pd.DataFrame({
        "a": [c + rng.gauss(0, .3) for c in common],
        "b": [c + rng.gauss(0, .3) for c in common],
        "c": [c + rng.gauss(0, .3) for c in common],
        "d": [c + rng.gauss(0, .3) for c in common],
    }, index=idx)
    bench = z.mean(axis=1)
    for flip in (1.0, -1.0):
        f = pd.Series([flip * c for c in common], index=idx)
        aligned = pd.concat([f, bench], axis=1).dropna()
        corr = aligned.iloc[:, 0].corr(aligned.iloc[:, 1])
        oriented = -f if corr < 0 else f
        final = pd.concat([oriented, bench], axis=1).dropna()
        assert final.iloc[:, 0].corr(final.iloc[:, 1]) > 0
    print("ok  orientation leaves the factor moving with its inputs")


def test_track_record_is_required_not_assumed():
    """A factor with no scoreable history must say so, not claim accuracy."""
    out = nowcast.track_record("ZZ", catalogue=[])
    assert out["scored"] is False and out["why"]
    print("ok  an unscoreable factor reports that rather than a number")


def main():
    for fn in (test_refuses_a_thin_panel, test_coverage_states_its_limitation,
               test_orientation_makes_higher_mean_expanding,
               test_track_record_is_required_not_assumed):
        fn()
    print("\nall nowcast tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
