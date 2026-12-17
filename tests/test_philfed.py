"""Philadelphia Fed SPF and Livingston adapters, against trimmed REAL workbooks.

Fixtures under tests/fixtures/philfed/ are the published files cut down to a
few sheets and rows (values untouched). Pure ASCII by project convention.
"""

import datetime as dt
import pathlib

import pytest

from kaiju import net
from kaiju.adapters import philfed

FX = pathlib.Path(__file__).parent / "fixtures" / "philfed"


def _dates():
    return philfed.parse_spf_dates((FX / "spf-release-dates.txt").read_text())


def test_spf_release_dates_use_the_news_release_not_the_deadline():
    d = _dates()
    assert d[(1990, 4)] == dt.date(1990, 11, 28)
    assert d[(2019, 1)] == dt.date(2019, 3, 22)      # shutdown-delayed
    assert d[(2026, 1)] == dt.date(2026, 3, 6)


def test_spf_before_1990q2_is_dated_to_the_end_of_the_survey_quarter():
    d = _dates()
    assert (1989, 4) not in d
    assert philfed.spf_release(d, 1989, 4) == dt.date(1989, 12, 31)
    assert philfed.spf_release(d, 1968, 4) == dt.date(1968, 12, 31)
    assert philfed.spf_release(d, 1990, 3) == dt.date(1990, 8, 31)


def test_spf_parse_vintages_are_known_at_release_not_at_target():
    s = {x.code: x for x in philfed.parse_spf((FX / "spf-meanLevel.xlsx").read_bytes(), "MEAN", _dates())}
    ngdp = s["MEAN_NGDP"]
    assert ngdp.revising and ngdp.obs == {}
    # every forecast is released on or after the start of its survey quarter,
    # and the earliest survey is 1968 Q4
    assert min(v[1] for v in ngdp.vintages) == dt.date(1968, 12, 31)
    # the 1990 Q2 and Q3 surveys share the release date 1990-08-31; the later
    # (Q3, which forecasts 1990 Q2 .. 1991 Q3) owns each (target, date) slot
    third = {r: v for r, vd, v in ngdp.vintages if vd == dt.date(1990, 8, 31)}
    assert max(third) == dt.date(1991, 7, 1)
    assert len([1 for r, vd, v in ngdp.vintages if vd == dt.date(1990, 8, 31) and r == dt.date(1990, 7, 1)]) == 1
    # the same target carries several vintages, one per survey that forecast it
    q = [vd for r, vd, v in ngdp.vintages if r == dt.date(1991, 1, 1)]
    assert len(q) >= 2 and len(set(q)) == len(q)
    # the real 1968 Q4 survey values the Philadelphia Fed published
    first = {r: v for r, vd, v in ngdp.vintages if vd == dt.date(1968, 12, 31)}
    assert first[dt.date(1968, 10, 1)] == pytest.approx(884.7816)


def test_spf_annual_and_single_value_sheets_get_their_own_series():
    s = {x.code: x for x in philfed.parse_spf((FX / "spf-meanLevel.xlsx").read_bytes(), "MEAN", _dates())}
    assert "MEAN_UNEMP_ANN" in s and "MEAN_CPI5YR" in s and "MEAN_RR1_TBILL_PGDP" in s
    ann = s["MEAN_UNEMP_ANN"]
    assert all(r.month == 1 and r.day == 1 for r, _, _ in ann.vintages)
    # a single-column expectation is dated at its survey quarter
    five = s["MEAN_CPI5YR"]
    assert all(r.month in (1, 4, 7, 10) for r, _, _ in five.vintages)
    # '#N/A' cells are skipped, not stored as numbers
    assert all(isinstance(v, float) for s_ in s.values() for _, _, v in s_.vintages)


def test_spf_changed_shape_raises():
    import openpyxl
    import io
    wb = openpyxl.Workbook()
    wb.active.title = "NGDP"
    wb.active.append(["Quarter", "Year", "NGDP1"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(net.NetError):
        philfed.parse_spf(buf.getvalue(), "MEAN", _dates())
    with pytest.raises(net.NetError):
        philfed.parse_spf_dates("<html>moved</html>")


def test_livingston_dates_guard_against_a_truncated_file():
    with pytest.raises(net.NetError):
        philfed.parse_livingston_dates((FX / "livingston-release-dates.xlsx").read_bytes())


def _liv_dates(monkeypatch):
    import openpyxl
    import io
    wb = openpyxl.load_workbook(FX / "livingston-release-dates.xlsx")
    ws = wb["Dates"]
    # pad with distinct dummy surveys so the full-file guard (100+) passes
    for i in range(110):
        y, m = 1960 + i // 2, 6 if i % 2 == 0 else 12
        ws.append([dt.datetime(y, m, 1) if y < 2030 else dt.datetime(2029, m, 1),
                   dt.datetime(y, m, 20) if y < 2030 else dt.datetime(2029, m, 20), "#N/A"])
    buf = io.BytesIO()
    wb.save(buf)
    return philfed.parse_livingston_dates(buf.getvalue())


def test_livingston_release_dates(monkeypatch):
    d = _liv_dates(monkeypatch)
    assert d[dt.date(1946, 6, 1)] == dt.date(1946, 7, 1)          # 2046 in the file
    assert d[dt.date(1946, 12, 1)] == dt.date(1947, 1, 3)
    assert d[dt.date(1951, 12, 1)] == dt.date(1951, 12, 1) + dt.timedelta(days=45)   # no date in the file
    assert d[dt.date(2026, 6, 1)] == dt.date(2026, 6, 24)         # exact


def test_livingston_parse_targets_and_vintages(monkeypatch):
    d = _liv_dates(monkeypatch)
    s = {x.code: x for x in philfed.parse_livingston((FX / "livingston-medians.xlsx").read_bytes(), "MEDIAN", d)}
    assert {"MEDIAN_CPI", "MEDIAN_CPI_ANN", "MEDIAN_CPI_10Y"} <= set(s)
    cpi = s["MEDIAN_CPI"]
    # the survey of 2026-06 targets 2026-06 (ZM), 2026-12 (6M) and 2027-06 (12M)
    june = {r: v for r, vd, v in cpi.vintages if vd == dt.date(2026, 6, 24)}
    assert set(june) == {dt.date(2026, 6, 1), dt.date(2026, 12, 1), dt.date(2027, 6, 1)}
    # base values (BP, BY) are not forecasts and are not taken
    assert all(vd >= dt.date(1946, 7, 1) for _, vd, _ in cpi.vintages)


def test_livingston_missing_release_date_raises(monkeypatch):
    d = _liv_dates(monkeypatch)
    d.pop(dt.date(2026, 6, 1))
    with pytest.raises(net.NetError):
        philfed.parse_livingston((FX / "livingston-medians.xlsx").read_bytes(), "MEDIAN", d)


def test_empty_result_raises():
    with pytest.raises(net.NetError):
        philfed._check([], 40, "x")
