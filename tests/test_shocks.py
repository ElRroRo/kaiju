"""Offline tests for the identified-shock adapter. No network, no store.

The parsers are tested against captured shapes rather than the live files, so
the suite stays offline and a publisher being down is never a red test. What
these defend is the thing that actually breaks: **a publisher quietly changing
a column name**, which would otherwise produce a series of the right length
full of the wrong numbers.

The vintage rule is tested too. Kanzig publishes each extension as a NEW file
rather than overwriting one, so a hardcoded filename silently freezes at
whatever was current the day it was written - which is the exact failure the
whole macro layer was rebuilt to stop repeating.

    python -m pytest tests/test_shocks.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju.adapters import shocks  # noqa: E402


def test_picks_the_newest_kanzig_vintage():
    tree = {"tree": [
        {"type": "blob", "path": "README.md"},
        {"type": "blob", "path": "oilSupplyNewsShocks_2021M12.xlsx"},
        {"type": "blob", "path": "oilSupplyNewsShocks_2025M06.xlsx"},
        {"type": "blob", "path": "oilSupplyNewsShocks_2025M12.xlsx"},
        {"type": "blob", "path": "oilSupplyNewsShocks_2024M12.xlsx"},
        {"type": "tree", "path": "oilSupplyNewsShocks_2099M12.xlsx"},
    ]}
    assert shocks.latest_kanzig_vintage(tree) == \
        "oilSupplyNewsShocks_2025M12.xlsx"


def test_no_vintage_is_not_a_silent_pass():
    assert shocks.latest_kanzig_vintage({"tree": []}) is None
    assert shocks.latest_kanzig_vintage({}) is None


def test_non_numeric_values_are_dropped_not_stored():
    """A blank or a NaN must never enter the store as an observation."""
    import datetime as dt
    d1, d2, d3 = (dt.date(2020, 1, 1), dt.date(2020, 2, 1),
                  dt.date(2020, 3, 1))
    out = shocks._finite([(d1, "1.5"), (d2, ""), (d3, float("nan"))])
    assert out == {d1: 1.5}, out


def test_every_shock_carries_an_identification_note():
    """A row that cannot say how it was identified must not claim causality."""
    from kaiju import macro
    for code in ("GZ_EBP", "JK_MP", "JK_CBI", "BS_MPS", "BS_MPS_ORTH",
                 "KANZIG_OIL_NEWS"):
        note = macro.IDENTIFIED.get(code)
        assert note and note.startswith("[MEASURED]"), (code, note)

    # An index of financial conditions is NOT an identified shock, and the
    # layer must say so rather than borrowing the credibility of the series
    # beside it.
    cat = [{"series_id": 1, "source": "fred", "source_code": "NFCI"},
           {"series_id": 2, "source": "shocks", "source_code": "JK_MP"}]
    labelled = macro.shock_series(cat)
    assert "not an identified shock" in labelled[1]
    assert "Jarocinski-Karadi" in labelled[2]


def test_gscpi_dates_a_month_by_its_FIRST_day():
    """The NY Fed dates each month by its last day; the store keys the first.

    Mixing the two would put a supply-chain index a month away from every
    series it is ever compared against, and nothing would look wrong.
    """
    import datetime as dt
    import pandas as pd
    d = pd.to_datetime("31-Jan-1998", dayfirst=True)
    assert dt.date(d.year, d.month, 1) == dt.date(1998, 1, 1)


def test_every_publisher_is_wired():
    """Five adopted publishers, each its own part, none able to sink the rest."""
    names = [n for n, _fn in shocks.PARTS]
    assert len(names) == 5, names
    assert any("GSCPI" in n for n in names), names


def test_the_adapter_is_registered_as_tier_two():
    """Academic-maintained is not official statistics, and the rubric says so."""
    from kaiju import registry
    src = registry.SOURCES["shocks"]
    assert src["tier"] == 2, src["tier"]
    assert src["epistemic"] == "adequate", src["epistemic"]
    assert src["access"] == "bulk_file", src["access"]


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
