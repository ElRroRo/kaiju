"""FINRA short-sale volume adapter, against a trimmed REAL file (first 60 symbols of 2026-01-02).

The expected sums were computed outside Python with awk over the fixture.
Pure ASCII by project convention.
"""

import datetime as dt
import pathlib

import pytest

from kaiju import net
from kaiju.adapters import finra

FX = pathlib.Path(__file__).parent / "fixtures" / "finra" / "CNMSshvol20260102.txt"
DAY = dt.date(2026, 1, 2)


def _rows(n, day="20260102", sv="1000", se="0", tv="5000"):
    return finra.HEADER + "\n" + "\n".join("%s|S%d|%s|%s|%s|Q" % (day, i, sv, se, tv) for i in range(n)) + "\n"


def test_short_file_is_refused_by_the_row_floor():
    with pytest.raises(net.NetError):
        finra.parse_day(FX.read_text(), DAY)


def test_aggregation_arithmetic_on_a_full_size_file():
    r = finra.parse_day(_rows(1200), DAY)
    assert r == {"short": 1200000.0, "exempt": 0.0, "total": 6000000.0, "symbols": 1200}


def test_real_fixture_sums_match_awk(monkeypatch):
    monkeypatch.setattr(finra, "MIN_ROWS", 10)
    r = finra.parse_day(FX.read_text(), DAY)
    assert (r["short"], r["exempt"], r["total"], r["symbols"]) == (33472110, 251619, 75517635, 60)


def test_fractional_shares_are_accepted():
    r = finra.parse_day(_rows(1100, sv="612112.706754", tv="916370.059438"), DAY)
    assert r["short"] == pytest.approx(1100 * 612112.706754)


def test_series_are_market_level_and_share_is_a_percentage():
    s = {x.code: x for x in finra.to_series({DAY: {"short": 30.0, "exempt": 1.0, "total": 100.0, "symbols": 5000}})}
    assert set(s) == {"FINRA_SHORT_VOLUME", "FINRA_SHORT_EXEMPT_VOLUME", "FINRA_TOTAL_VOLUME", "FINRA_SHORT_SHARE"}
    assert s["FINRA_SHORT_SHARE"].obs == {DAY: 30.0}
    assert not s["FINRA_SHORT_SHARE"].revising


def test_changed_layout_raises():
    with pytest.raises(net.NetError):
        finra.parse_day("<html>moved</html>", DAY)
    with pytest.raises(net.NetError):
        finra.parse_day(finra.HEADER + "\n", DAY)                       # header only
    with pytest.raises(net.NetError):
        finra.parse_day(_rows(1200, day="20260105"), DAY)               # file is for another day
    with pytest.raises(net.NetError):
        finra.parse_day(_rows(1200, sv="9000", tv="5000"), DAY)         # short > total


def test_fetch_day_reads_403_as_not_published(monkeypatch):
    def boom(url, **kw):
        raise net.NetError("HTTP 403", status=403, url=url)
    monkeypatch.setattr(finra.net, "get", boom)
    assert finra.fetch_day(DAY) is None


def test_adapter_fails_loudly_when_no_file_exists(monkeypatch):
    def boom(url, **kw):
        raise net.NetError("HTTP 403", status=403, url=url)
    monkeypatch.setattr(finra.net, "get", boom)

    class Ctx:
        backfill = False
    with pytest.raises(net.NetError):
        list(finra.fetch(Ctx()))


def test_real_fractional_share_file(monkeypatch):
    # 2026-10-21 is a real file whose volumes carry fractional shares (first 20 symbols)
    monkeypatch.setattr(finra, "MIN_ROWS", 10)
    text = (FX.parent / "CNMSshvol20261021.txt").read_text()
    r = finra.parse_day(text, dt.date(2026, 10, 21))
    assert r["symbols"] == 20
    assert r["short"] == pytest.approx(19015193.431906)       # awk's answer
    assert r["total"] == pytest.approx(46431863.697595)
