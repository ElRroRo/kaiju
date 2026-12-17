"""Finviz through finvizfinance: when it may read, how cells parse, and the industries as snapshot then test. ASCII."""
import datetime as dt
import random

import pandas as pd

from kaiju import moves
from kaiju.adapters import finviz


def test_it_reads_only_after_the_close_on_a_trading_day():
    utc = dt.timezone.utc
    assert finviz.session_day(dt.datetime(2026, 12, 4, 21, 0, tzinfo=utc)) is None          # 16:00 New York
    assert finviz.session_day(dt.datetime(2026, 12, 4, 22, 30, tzinfo=utc)) == dt.date(2026, 12, 4)
    assert finviz.session_day(dt.datetime(2026, 12, 5, 22, 30, tzinfo=utc)) is None          # Saturday
    assert finviz.session_day(dt.datetime(2026, 12, 5, 4, 30, tzinfo=utc)) == dt.date(2026, 12, 4)  # 23:30 New York
    assert finviz.session_day(dt.datetime(2026, 12, 5, 5, 30, tzinfo=utc)) is None           # 00:30, the next day


def test_cells_parse_whether_the_library_converted_them_or_not():
    assert finviz._num("3.41%") == 0.0341 and finviz._num("-") is None and finviz._num(1.5) == 1.5
    assert finviz._num(float("nan")) is None and finviz._num("1,234") == 1234.0 and finviz._num(None) is None


def test_group_rows_become_one_series_per_member_and_field_in_percent():
    df = pd.DataFrame([{"Name": "Semiconductors", "Change %": -0.0431, "P/E": 18.71, "Float Short": 0.017,
                        "Perf Week": "3.41%", "Market Cap": 1.5e12},
                       {"Name": "Banks - Regional", "Change %": 0.012, "P/E": "-", "Float Short": None}])
    got = {s.code: s for s in finviz.group_series({("IND", "Industry"): df}, dt.date(2026, 12, 3))}
    assert got["FV_IND_SEMICONDUCTORS_CHG"].obs == {dt.date(2026, 12, 3): -4.31}
    assert got["FV_IND_SEMICONDUCTORS_SHORT"].obs[dt.date(2026, 12, 3)] == 1.7 and got["FV_IND_SEMICONDUCTORS_PE"].unit == "x"
    assert "FV_IND_BANKS_REGIONAL_PE" not in got and "FV_IND_BANKS_REGIONAL_CHG" in got
    assert got["FV_IND_SEMICONDUCTORS_CHG"].title == "Semiconductors (Finviz industry): change, percent per day"


class _Read:
    def __init__(self, data):
        self.data = data

    def catalog(self, source=None, limit=0, as_of=None):
        return [{"series_id": i, "source_code": "FV_IND_X%d_CHG" % i, "source": "finviz", "unit": "pct",
                 "title": "Ind %d (Finviz industry): change, percent per day" % i} for i in self.data] if source == "finviz" else []

    def panel_as_of(self, ids, as_of, max_points=0):
        return {i: {d: v for d, v in self.data[i].items() if d <= as_of} for i in ids}


def _days(n, end):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= dt.timedelta(days=1)
    return out[::-1]


def test_finviz_industries_are_a_snapshot_until_enough_history_then_tested():
    end = dt.date(2027, 6, 4)
    r = random.Random(3)
    short = {i: {d: r.gauss(0, 1) for d in _days(5, end)} for i in range(4)}
    short[2][end] = -9.0
    s = moves.finviz_moves(end, end, read=_Read(short))
    assert not s["tested"] and s["moves"][0]["series_id"] == 2 and "untested" in s["note"] and s["days"] == 5
    long = {i: {d: r.gauss(0, 1) for d in _days(200, end)} for i in range(4)}
    long[2][end] = -9.0
    t = moves.finviz_moves(end, end, read=_Read(long))
    assert t["tested"] and t["moves"][0]["series_id"] == 2 and t["moves"][0]["significant"] and abs(t["moves"][0]["change"] + 9) < 1e-9
    assert moves.finviz_moves(end, end, read=_Read({}))["note"] == "Kaiju had not read Finviz by then"
