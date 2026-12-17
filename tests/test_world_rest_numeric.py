"""Numeric adapters of batch world-rest: Bank of England, Japan MOF JGB, USDA ERS Food Price Outlook,
Blockchain.com and mempool.space.

Fixtures under tests/fixtures/{boe_rates,jgb,ers_fpo,onchain} are real responses saved 2026-11-05, trimmed to a
few rows or days (the JGB history slice keeps the first rows of 1974, the rows around the first 10Y quote of
1986 and the last rows of October 2026). Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import adapters, net, registry, source_terms
from kaiju.adapters import boe_rates, ers_fpo, jgb, onchain

FIX = pathlib.Path(__file__).parent / "fixtures"


def text(*p):
    return FIX.joinpath(*p).read_text(encoding="utf-8", errors="replace")      # the JGB file has a Shift-JIS footer


def js(*p):
    return json.loads(text(*p))


# ---- Bank of England ---------------------------------------------------------------

def test_boe_sonia_values_and_the_march_2020_cut():
    obs = boe_rates.parse(text("boe_rates", "IUDSOIA-2020-03.csv"), "IUDSOIA")
    assert len(obs) == 9 and obs[dt.date(2020, 3, 2)] == 0.7089
    assert obs[dt.date(2020, 3, 10)] == 0.7091 and obs[dt.date(2020, 3, 11)] == 0.2092     # SONIA after the 11 March cut


def test_boe_spot_curve_5y():
    obs = boe_rates.parse(text("boe_rates", "IUDSNZC-2020-03.csv"), "IUDSNZC")
    assert obs[dt.date(2020, 3, 6)] == 0.0646 and obs[dt.date(2020, 3, 12)] == 0.1953


def test_boe_wrong_page_or_empty_series_raises():
    with pytest.raises(net.NetError):
        boe_rates.parse("<!DOCTYPE html><html><body>Error</body></html>", "IUDSOIA")
    with pytest.raises(net.NetError):
        boe_rates.parse(text("boe_rates", "IUDSOIA-2020-03.csv"), "IUDSNZC")              # the wrong column asked for
    with pytest.raises(net.NetError):
        boe_rates.parse("DATE,IUDSOIA\r\n", "IUDSOIA")                                     # header and nothing else


def test_boe_adapter_yields_five_series_and_marks_only_the_curve_revising(monkeypatch):
    bodies = {"IUDSOIA": text("boe_rates", "IUDSOIA-2020-03.csv"), "IUDSNZC": text("boe_rates", "IUDSNZC-2020-03.csv")}

    def get(url, accept=None, **kw):
        code = url.split("SeriesCodes=")[1].split("&")[0]
        body = bodies.get(code, "DATE,%s\r\n01 Mar 2020,1.0\r\n" % code)
        return body.encode(), {"status": 200}
    monkeypatch.setattr(net, "get", get)
    out = {s.code: s for s in boe_rates.fetch(adapters.Context(None, backfill=True))}
    assert sorted(out) == ["BOE_BANK_RATE", "BOE_GILT_SPOT_10Y", "BOE_GILT_SPOT_20Y", "BOE_GILT_SPOT_5Y", "BOE_SONIA"]
    assert out["BOE_SONIA"].revising is False and out["BOE_GILT_SPOT_5Y"].revising is True
    assert out["BOE_GILT_SPOT_5Y"].obs[dt.date(2020, 3, 6)] == 0.0646


# ---- Japan MOF ---------------------------------------------------------------------

def test_jgb_history_slice_tenors_start_when_issued():
    p = jgb.parse(text("jgb", "jgbcme_all-slice.csv"))
    assert sorted(p, key=lambda t: int(t[:-1])) == ["1Y", "2Y", "3Y", "4Y", "5Y", "6Y", "7Y", "8Y", "9Y", "10Y", "15Y", "20Y",
                                                    "25Y", "30Y", "40Y"]
    assert p["1Y"][dt.date(1974, 9, 24)] == 10.327
    assert min(p["10Y"]) == dt.date(1986, 7, 5) and p["10Y"][dt.date(1986, 7, 5)] == 5.103       # "-" before that
    assert p["10Y"][dt.date(2026, 10, 30)] == 2.817
    assert p["40Y"] == {dt.date(2026, 10, 27): 3.912, dt.date(2026, 10, 28): 3.974, dt.date(2026, 10, 29): 3.984,
                        dt.date(2026, 10, 30): 3.934}


def test_jgb_current_month_file_and_merge():
    cur = jgb.parse(text("jgb", "jgbcme-current.csv"))
    assert cur["10Y"] == {dt.date(2026, 11, 2): 2.817, dt.date(2026, 11, 4): 2.855}
    merged = jgb._merge(jgb.parse(text("jgb", "jgbcme_all-slice.csv")), cur)
    assert merged["10Y"][dt.date(2026, 11, 4)] == 2.855 and merged["10Y"][dt.date(1986, 7, 5)] == 5.103


def test_jgb_changed_file_raises():
    with pytest.raises(net.NetError):
        jgb.parse("<html>maintenance</html>")
    with pytest.raises(net.NetError):
        jgb.parse("Interest Rate,,\nDate,1Y,2Y\n")                       # header but no rows
    with pytest.raises(net.NetError):
        jgb.parse("Date,1Y,2Y\n2026/11/2,1.0,1.1\n")                     # no 10Y column


def test_jgb_adapter_nightly_reads_only_the_current_month(monkeypatch):
    asked = []

    def get(url, **kw):
        asked.append(url)
        return (FIX / "jgb" / "jgbcme-current.csv").read_bytes(), {"status": 200}
    monkeypatch.setattr(net, "get", get)

    class Day(dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 20)
    monkeypatch.setattr(jgb._dt, "date", Day)
    out = {s.code: s for s in jgb.fetch(adapters.Context(None, backfill=False))}
    assert asked == [jgb.CURRENT] and len(out) == 15 and out["MOF_JGB_10Y"].freq == "D"


# ---- USDA ERS ----------------------------------------------------------------------

def test_ers_link_is_read_from_the_page():
    assert ers_fpo.find_link(text("ers_fpo", "page-snippet.html")) == \
        "https://www.ers.usda.gov/media/6464/historical-consumer-price-index-cpi-forecast-series.csv"
    with pytest.raises(net.NetError):
        ers_fpo.find_link("<html>no downloads here</html>")


def test_ers_forecast_series_horizon_and_bounds():
    s = {x.code: x for x in ers_fpo.parse(text("ers_fpo", "historical-cpi-forecast-slice.csv"))}
    assert len(s) == 12                                         # 2 items x 3 attributes x 2 horizons
    assert s["ERS_FPO_ALL_FOOD_MID_H1"].obs[dt.date(2002, 7, 1)] == 1.9          # July 2002 forecast for 2003
    assert s["ERS_FPO_ALL_FOOD_LO_H0"].obs[dt.date(2008, 9, 1)] == 5.2            # September 2008 forecast for 2008
    assert s["ERS_FPO_EGGS_HI_H0"].obs[dt.date(2026, 10, 1)] == -26.7
    assert s["ERS_FPO_ALL_FOOD_MID_H1"].freq == "M" and s["ERS_FPO_ALL_FOOD_MID_H1"].unit == "percent"
    assert all(dt.date(2002, 7, 1) not in x.obs for c, x in s.items() if c.endswith("_H0"))   # no current-year forecast then


def test_ers_empty_values_are_skipped_and_odd_files_raise():
    rows = text("ers_fpo", "historical-cpi-forecast-slice.csv")
    assert rows.splitlines()[-1].endswith(',""')                                       # the real blank row is last in the slice
    with pytest.raises(net.NetError):
        ers_fpo.parse("a,b\n1,2\n")
    with pytest.raises(net.NetError):
        ers_fpo.parse(rows.replace("Midpoint of forecast interval", "Median of something", 1))


# ---- on-chain ---------------------------------------------------------------------

TODAY = dt.date(2026, 11, 5)


def test_blockchain_chart_daily_points_and_today_dropped():
    payload = js("onchain", "blockchain-hash-rate-20days.json")
    obs = onchain.parse_chart(payload, "hash-rate", today=TODAY)
    assert len(obs) == 13 and min(obs) == dt.date(2026, 10, 16) and max(obs) == dt.date(2026, 10, 28)
    assert obs[dt.date(2026, 10, 28)] == pytest.approx(1006294230.6175799)
    assert max(onchain.parse_chart(payload, "hash-rate", today=dt.date(2026, 10, 28))) == dt.date(2026, 10, 27)


def test_blockchain_wrong_payload_raises():
    payload = js("onchain", "blockchain-hash-rate-20days.json")
    with pytest.raises(net.NetError):
        onchain.parse_chart({"status": "error"}, "hash-rate", today=TODAY)
    with pytest.raises(net.NetError):
        onchain.parse_chart(dict(payload, period="minute"), "mempool-size", today=TODAY)
    with pytest.raises(net.NetError):
        onchain.parse_chart(dict(payload, values=[]), "hash-rate", today=TODAY)


def test_mempool_hashrate_difficulty_and_block_fees():
    hr, diff, adj = onchain.parse_hashrate(js("onchain", "mempool-hashrate-3m.json"), today=TODAY)
    assert len(hr) == 5 and max(hr) == dt.date(2026, 11, 4) and hr[dt.date(2026, 10, 31)] == pytest.approx(1064.675822922194)
    assert sorted(diff) == [dt.date(2026, 10, 3), dt.date(2026, 10, 16), dt.date(2026, 10, 29)]
    assert adj[dt.date(2026, 10, 16)] == pytest.approx(1.059237003326416)
    fees = onchain.parse_block_fees(js("onchain", "mempool-block-fees.json"), today=TODAY)
    assert fees[dt.date(2026, 11, 1)] == 1466054.0 and fees[dt.date(2026, 11, 4)] == pytest.approx(1642211.6666666667)
    assert onchain.parse_snapshot(js("onchain", "mempool-snapshot.json"), js("onchain", "mempool-fees-recommended.json")) == \
        (54300.0, 16.991835, 2.0)


def test_mempool_changed_answers_raise():
    with pytest.raises(net.NetError):
        onchain.parse_hashrate({"hashrates": [], "difficulty": []}, today=TODAY)
    with pytest.raises(net.NetError):
        onchain.parse_block_fees({"error": "x"}, today=TODAY)
    with pytest.raises(net.NetError):
        onchain.parse_snapshot({"nope": 1}, {"fastestFee": 1})


# ---- registration -----------------------------------------------------------------

def test_every_new_adapter_is_registered_with_terms():
    adapters.load_all()
    for sid in ("boe_rates", "jgb", "ers_fpo", "blockchain_com", "mempool_space"):
        assert sid in adapters.ADAPTERS and sid in registry.SOURCES and sid in source_terms.REGISTRY
    assert source_terms.REGISTRY["blockchain_com"]["tier"] == "C" and "blockchain_com" in source_terms.DEFAULT_OFF
    assert source_terms.REGISTRY["boe_rates"]["tier"] == "B" and "boe_rates" not in source_terms.DEFAULT_OFF
    for sid in ("europarl", "eurlex", "ted", "legislation_uk", "statcan"):
        assert source_terms.REGISTRY[sid]["tier"] == "A" and source_terms.REGISTRY[sid]["kind"] == "text"
