"""Polymarket and Kalshi parsers, against REAL responses captured through a Colab CPU job
(tools/colab_predmkt_capture*.py; both hosts reset connections from the local machine in Turkey).

The fixtures are the servers' replies with the long lists cut down. Expected
values were read off the raw JSON. Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import net, source_terms
from kaiju.adapters import predmkt

FX = pathlib.Path(__file__).parent / "fixtures" / "predmkt"


def _j(name):
    return json.loads((FX / name).read_text())


def test_polymarket_markets_take_the_yes_token_from_the_json_string():
    m = predmkt.pm_markets(_j("polymarket-markets-open.json"))
    assert len(m) == 3
    mid, question, token = m[0]
    assert mid == "665374" and question == "Will the U.S. invade Iran before 2027?"
    assert token.startswith("55115078421062885512539156303747803058407616201213034911037320915726138659123")


def test_polymarket_non_binary_and_bad_shapes_are_refused():
    payload = _j("polymarket-markets-open.json")
    payload[1]["outcomes"] = '["Trump", "Biden", "Other"]'
    assert len(predmkt.pm_markets(payload)) == 2
    with pytest.raises(net.NetError):
        predmkt.pm_markets({"error": "x"})


def test_polymarket_history_is_last_point_of_each_utc_day_and_drops_today():
    h = _j("polymarket-prices-history.json")
    obs = predmkt.pm_daily(h, dt.date(2030, 1, 1))
    assert obs[dt.date(2025, 11, 6)] == 0.135 and obs[dt.date(2025, 11, 8)] == 0.12
    # t=1793750418 is 2026-11-04 00:00:18 UTC and t=1793797092 is 2026-11-04 13:00 UTC: one day, the later point wins
    assert obs[dt.date(2026, 11, 4)] == 0.135
    assert dt.date(2026, 11, 4) not in predmkt.pm_daily(h, dt.date(2026, 11, 4))
    with pytest.raises(net.NetError):
        predmkt.pm_daily({"history_x": []}, dt.date(2030, 1, 1))


def test_kalshi_events_keep_only_markets_above_the_volume_floor():
    p = _j("kalshi-events-open-KXFED.json")
    got = predmkt.kalshi_markets(p)
    assert [g[0] for g in got] == ["KXFED-26DEC-T2.75", "KXFED-26DEC-T3.00", "KXFED-26DEC-T3.25", "KXFED-26DEC-T3.50"]
    assert got[0][3] == pytest.approx(23711.95)
    assert [g[0] for g in predmkt.kalshi_markets(p, min_volume=20000)] == ["KXFED-26DEC-T2.75", "KXFED-26DEC-T3.50"]
    with pytest.raises(net.NetError):
        predmkt.kalshi_markets({"markets": []})


def test_kalshi_settled_events_have_volume_too():
    got = predmkt.kalshi_markets(_j("kalshi-events-settled-KXFED.json"), min_volume=0)
    assert len(got) == 3 and all(g[0].startswith("KXFED-") for g in got)


def test_kalshi_candles_use_the_last_traded_price_and_skip_untraded_days():
    obs = predmkt.kalshi_daily(_j("kalshi-candlesticks-KXFED.json"), dt.date(2030, 1, 1))
    # 7 candles, 3 of them with price: {} -> skipped, never filled from the bid/ask
    assert set(obs) == {dt.date(2026, 1, 7), dt.date(2026, 11, 1), dt.date(2026, 11, 2), dt.date(2026, 11, 3)}
    assert obs[dt.date(2026, 1, 7)] == 0.06 and obs[dt.date(2026, 11, 3)] == 0.01
    # the candle ending 2026-11-04 05:00 UTC is the New York day of Nov 3, and today (NY) is dropped
    assert dt.date(2026, 11, 3) not in predmkt.kalshi_daily(_j("kalshi-candlesticks-KXFED.json"), dt.date(2026, 11, 3))
    with pytest.raises(net.NetError):
        predmkt.kalshi_daily({"ticker": "x"}, dt.date(2030, 1, 1))


def test_tier_c_off_by_default_and_unreachable_note():
    for s in ("polymarket", "kalshi"):
        assert s in source_terms.DEFAULT_OFF


def test_adapter_fails_when_every_listed_market_is_empty(monkeypatch):
    def fake(url, **kw):
        if "gamma-api" in url:
            return _j("polymarket-markets-open.json"), {}
        return {"history": []}, {}
    monkeypatch.setattr(predmkt.net, "get_json", fake)

    class Ctx:
        backfill = False
    with pytest.raises(net.NetError):
        list(predmkt.fetch_polymarket(Ctx()))
