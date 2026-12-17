"""Binance archive/API, Coinbase and Kraken parsers, against REAL responses (tests/fixtures/crypto).

Expected values were read off the raw files with awk/unzip, not from the parsers.
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import net
from kaiju.adapters import cryptohist as ch

FX = pathlib.Path(__file__).parent / "fixtures" / "crypto"
FAR = dt.date(2030, 1, 1)            # "today" far in the future: nothing is dropped as still forming


def _zip(name):
    return (FX / name).read_bytes()


def test_timestamp_units_are_normalised():
    # seconds, milliseconds and microseconds of the same instant (2025-01-01 00:00 UTC)
    assert ch._ts(1735689600) == ch._ts(1735689600000) == ch._ts(1735689600000000)
    assert ch._ts(1735689600000000).date() == dt.date(2025, 1, 1)


def test_spot_archive_milliseconds_2017():
    close, qvol = ch.parse_klines_zip(_zip("spot-BTCUSDT-1d-2017-08.zip"), FAR)
    assert min(close) == dt.date(2017, 8, 17) and len(close) == 15
    assert close[dt.date(2017, 8, 17)] == 4285.08
    assert close[dt.date(2017, 8, 18)] == 4108.37
    assert qvol[dt.date(2017, 8, 18)] == pytest.approx(5086958.30617151)


def test_spot_archive_microseconds_2025_is_not_dated_to_the_year_56000():
    close, _ = ch.parse_klines_zip(_zip("spot-BTCUSDT-1d-2025-01.zip"), FAR)
    assert min(close) == dt.date(2025, 1, 1) and max(close) == dt.date(2025, 1, 31)
    assert close[dt.date(2025, 1, 1)] == 94591.79
    before, _ = ch.parse_klines_zip(_zip("spot-BTCUSDT-1d-2024-12.zip"), FAR)
    assert before[dt.date(2024, 12, 1)] == 97185.18


def test_today_is_never_stored():
    close, _ = ch.parse_klines_zip(_zip("spot-BTCUSDT-1d-2025-01.zip"), dt.date(2025, 1, 31))
    assert max(close) == dt.date(2025, 1, 30)


def test_api_klines_real_rows():
    rows = json.loads((FX / "api-klines-BTCUSDT.json").read_text())
    close, qvol = ch.parse_klines(rows, dt.date(2026, 11, 4))          # drops the bar still forming
    assert len(close) == len(rows) - 1 and max(close) == dt.date(2026, 11, 3)
    assert qvol[dt.date(2026, 11, 3)] > 1e8


def test_funding_archive_daily_sum_matches_awk():
    ev = ch.parse_funding_zip(_zip("fund-BTCUSDT-2026-10.zip"))
    assert len(ev) == 93
    days = ch.parse_funding_rows(ev, FAR)
    assert len(days) == 31
    assert days[dt.date(2026, 10, 1)] == pytest.approx(0.019529)       # awk: three events, sum x 100


def test_funding_api_real_rows():
    payload = json.loads((FX / "api-fundingRate-BTCUSDT.json").read_text())
    ev = ch.parse_funding_api(payload)
    assert len(ev) == 7 and ev[0][1] == pytest.approx(0.00008758)
    with pytest.raises(net.NetError):
        ch.parse_funding_api({"code": -1121, "msg": "Invalid symbol."})


def test_coinbase_real_candles_order_and_columns():
    rows = json.loads((FX / "coinbase-BTC-USD.json").read_text())
    close, vol = ch.parse_coinbase(rows, dt.date(2026, 11, 4))
    assert max(close) == dt.date(2026, 11, 3)
    # row [time, low, high, open, close, volume]: 1793664000 = 2026-11-03, close 77336.75
    assert close[dt.date(2026, 11, 3)] == 77336.75 and vol[dt.date(2026, 11, 3)] == pytest.approx(6274.72005413)


def test_kraken_real_ohlc_and_error_reply():
    p = json.loads((FX / "kraken-XBTUSD.json").read_text())
    close, vol = ch.parse_kraken(p, dt.date(2030, 1, 1))
    assert len(close) == 7 and min(close) == dt.date(2024, 11, 14)
    assert close[dt.date(2024, 11, 14)] == 87313.2                       # the row's 5th field (close), not the vwap
    with pytest.raises(net.NetError):
        ch.parse_kraken({"error": ["EQuery:Unknown asset pair"], "result": {}}, FAR)
    with pytest.raises(net.NetError):
        ch.parse_kraken({"error": [], "result": {"a": [], "b": [], "last": 1}}, FAR)


def test_months_inclusive():
    assert list(ch.months("2024-11", "2025-02")) == ["2024-11", "2024-12", "2025-01", "2025-02"]
