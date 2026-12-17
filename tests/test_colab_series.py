"""Series round-trip through the Colab file, and replay through the runner."""

import datetime as dt

from kaiju import colab_series
from kaiju.adapters import Series


def test_series_round_trip_keeps_dates_values_and_vintages(tmp_path):
    s = Series("GFW_X", {dt.date(2020, 3, 1): 1.5, dt.date(2020, 4, 1): 2.0}, title="t", unit="u", freq="M",
               revising=True, revision_window_days=30,
               vintages={dt.date(2020, 4, 15): {dt.date(2020, 3, 1): 1.4}})
    p = tmp_path / "s.jsonl"
    assert colab_series.dump([s], p) == (1, 2)
    (back,) = list(colab_series.load(p))
    assert back.code == "GFW_X" and back.obs == s.obs and back.vintages == s.vintages
    assert back.revising is True and back.revision_window_days == 30 and back.freq == "M"
