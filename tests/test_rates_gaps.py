"""Batch rates-gaps: BIS central bank policy rates, ECB euro short-term rate and yield curve, FRED freight set.

Fixtures under tests/fixtures/{bis_cbpol,ecb_rates,fred_freight} are real responses saved 2026-11-05, trimmed to a
few days or months (BIS US daily around the March 2020 cuts; ECB EST and YC around the same weeks; FRED series
metadata and 2020 H1 observations). The BIS listing is whole: it is the 49-row monthly listing, 23 KB.
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib
import sqlite3

import pytest

from kaiju import adapters, net, registry, source_terms
from kaiju.adapters import bis, ecb_rates, fred

FIX = pathlib.Path(__file__).parent / "fixtures"


def text(*p):
    return FIX.joinpath(*p).read_text(encoding="utf-8")


# ---- BIS WS_CBPOL ------------------------------------------------------------------

def test_cbpol_listing_gives_49_economies_with_daily_titles():
    areas = bis.parse_cbpol_areas(text("bis_cbpol", "listing-monthly-last1.csv"))
    assert len(areas) == 49 and {"US", "XM", "JP", "TR", "GB"} <= set(areas)
    assert areas["US"] == "Central bank policy rates - United States - Daily - End of period"


def test_cbpol_us_daily_shows_the_two_march_2020_cuts():
    obs = bis.parse_cbpol_daily(text("bis_cbpol", "D-US-2020-03.csv"), "US")
    assert len(obs) == 20
    assert obs[dt.date(2020, 3, 3)] == 1.625 and obs[dt.date(2020, 3, 4)] == 1.125
    assert obs[dt.date(2020, 3, 15)] == 1.125 and obs[dt.date(2020, 3, 16)] == 0.125


def test_cbpol_nan_observations_are_dropped_not_stored_as_numbers():
    obs = bis.parse_cbpol_daily(text("bis_cbpol", "D-PH-nan.csv"), "PH")
    assert len(obs) == 4 and dt.date(1993, 1, 2) not in obs
    assert obs[dt.date(1993, 1, 4)] == 12.8125


def test_cbpol_wrong_body_or_wrong_economy_or_no_rows_raises():
    with pytest.raises(net.NetError):
        bis.parse_cbpol_daily("<html>504</html>", "US")
    with pytest.raises(net.NetError):
        bis.parse_cbpol_daily(text("bis_cbpol", "D-US-2020-03.csv"), "JP")             # asked for JP, got US
    with pytest.raises(net.NetError):
        bis.parse_cbpol_daily("FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\nD,PH,1993-01-01,NaN\n", "PH")   # only NaN
    only_nan = "FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\nD,HR,2022-12-30,NaN\n"
    assert bis.parse_cbpol_daily(only_nan, "HR", allow_empty=True) == {}         # nightly window of an ended series
    with pytest.raises(net.NetError):
        bis.parse_cbpol_daily("FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\n", "HR", allow_empty=True)   # no rows is still an error
    with pytest.raises(net.NetError):
        bis.parse_cbpol_areas("FREQ,REF_AREA,TITLE\nM,US, x\n")                          # too few economies
    with pytest.raises(net.NetError):
        bis.parse_cbpol_areas("a,b\n1,2\n")


def test_cbpol_adapter_yields_one_daily_series_per_economy(monkeypatch):
    listing = text("bis_cbpol", "listing-monthly-last1.csv")
    asked = []

    def get_text(url, **kw):
        asked.append(url)
        if "/M." in url:
            return listing, {"status": 200}
        area = url.split("/D.")[1].split("?")[0]
        return "FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\nD,%s,2020-03-02,1.5\n" % area, {"status": 200}
    monkeypatch.setattr(net, "get_text", get_text)
    out = list(bis.fetch_cbpol(adapters.Context(None, backfill=False)))
    assert len(out) == 49 and out[0].code.startswith("CBPOL_D_") and out[0].freq == "D" and out[0].unit == "percent"
    assert all("detail=dataonly" in u and "lastNObservations=90" in u for u in asked[1:])
    asked.clear()
    list(bis.fetch_cbpol(adapters.Context(None, backfill=True)))
    assert all("lastNObservations" not in u for u in asked[1:])


# ---- ECB EST and yield curve ------------------------------------------------------

def test_ecb_estr_values():
    obs = ecb_rates.parse(text("ecb_rates", "EST-2020-03.csv"), "EST/B.EU000A2X2A25.WT")
    assert len(obs) == 10 and obs[dt.date(2020, 3, 2)] == -0.542


def test_ecb_curve_aaa_is_below_all_issuers_at_10y():
    aaa = ecb_rates.parse(text("ecb_rates", "YC-AAA-10Y-2020-03.csv"), "YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y")
    allc = ecb_rates.parse(text("ecb_rates", "YC-ALL-10Y-2020-03.csv"), "YC/B.U2.EUR.4F.G_N_C.SV_C_YM.SR_10Y")
    assert sorted(aaa) == sorted(allc) and len(aaa) == 10
    # 9 March 2020 was the Italian-spread widening week: the all-issuers curve sits above the AAA curve.
    d = dt.date(2020, 3, 9)
    assert allc[d] > aaa[d]


def test_ecb_wrong_body_wrong_key_or_empty_raises():
    key = "EST/B.EU000A2X2A25.WT"
    with pytest.raises(net.NetError):
        ecb_rates.parse("<html lang='en'><head><title>European Central Bank</title></head>HTTP status code: 504", key)
    with pytest.raises(net.NetError):
        ecb_rates.parse(text("ecb_rates", "YC-AAA-10Y-2020-03.csv"), key)                 # a different series' answer
    header = text("ecb_rates", "EST-2020-03.csv").splitlines()[0] + "\n"
    with pytest.raises(net.NetError):
        ecb_rates.parse(header, key)


def test_ecb_adapter_series_list_does_not_repeat_the_legacy_ecb_source(monkeypatch):
    from kaiju import sources
    mine = {k for k, _, _ in ecb_rates.SERIES}
    assert len(ecb_rates.SERIES) == 14 and not (mine & set(sources.ECB_SERIES))
    bodies = {"EST": text("ecb_rates", "EST-2020-03.csv")}

    def get_text(url, **kw):
        key = url.split("/data/")[1].split("?")[0]
        if key.startswith("EST/"):
            return bodies["EST"], {"status": 200}
        t = text("ecb_rates", "YC-AAA-10Y-2020-03.csv").replace("SR_10Y", key.rsplit(".", 1)[1]).replace(
            "G_N_A", key.split(".")[4])
        return t, {"status": 200}
    monkeypatch.setattr(net, "get_text", get_text)
    out = {s.code: s for s in ecb_rates.fetch(adapters.Context(None, backfill=True))}
    assert len(out) == 14 and "ECB_ESTR" in out and "ECB_YC_ALL_3M" in out and "ECB_YC_AAA_30Y" in out
    assert out["ECB_ESTR"].obs[dt.date(2020, 3, 2)] == -0.542 and out["ECB_ESTR"].unit == "percent"


# ---- FRED freight ------------------------------------------------------------------

def test_freight_ids_and_no_overlap_with_the_spine():
    assert len(fred.FREIGHT) == 8 and not (set(fred.FREIGHT) & set(fred.SERIES))
    assert set(fred.SPINE) == set(fred.SERIES) | set(fred.FREIGHT)
    for sid in ("TSIFRGHT", "TRUCKD11", "FRGSHPUSM649NCIS", "FRGEXPUSM649NCIS"):
        assert sid in fred.FREIGHT
    for gone in ("CASSFREIGHT", "FRGSHPUSM649SCIS"):          # ids that FRED answered 400 for on 2026-11-05
        assert gone not in fred.FREIGHT


def test_freight_fixtures_match_what_the_adapter_expects():
    meta = json.loads(text("fred_freight", "TSIFRGHT-series.json"))["seriess"][0]
    assert meta["id"] == "TSIFRGHT" and meta["frequency_short"] == "M" and meta["seasonal_adjustment_short"] == "SA"
    assert fred.FREIGHT["TSIFRGHT"][2] == meta["frequency_short"]
    meta = json.loads(text("fred_freight", "FRGSHPUSM649NCIS-series.json"))["seriess"][0]
    assert meta["seasonal_adjustment_short"] == "NSA" and fred.FREIGHT["FRGSHPUSM649NCIS"][2] == "M"


def test_freight_series_are_fetched_with_the_spine(monkeypatch):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE series (series_id INTEGER, source TEXT, source_code TEXT)")
    con.execute("CREATE TABLE sync_state (series_id INTEGER, last_sync_at TEXT)")
    obs = {"TSIFRGHT": json.loads(text("fred_freight", "TSIFRGHT-obs-2020H1.json")),
           "FRGSHPUSM649NCIS": json.loads(text("fred_freight", "FRGSHPUSM649NCIS-obs-2020H1.json"))}

    def get_json(url, **kw):
        if "release/series" in url:
            return {"seriess": [], "count": 0}, {"status": 200}
        sid = url.split("series_id=")[1].split("&")[0]
        if "output_type=4" in url:
            return {"observations": []}, {"status": 200}
        return obs.get(sid, {"observations": [], "realtime_start": "2026-11-05"}), {"status": 200}
    monkeypatch.setattr(net, "get_json", get_json)
    ctx = adapters.Context(con, backfill=True, keys={"fred": "test-key"})
    out = {s.code: s for s in fred.fetch(ctx)}
    assert "TSIFRGHT" in out and "FRGSHPUSM649NCIS" in out and "GDPC1" not in out     # empty answers are skipped
    t = out["TSIFRGHT"]
    assert t.unit == "index" and t.freq == "M" and t.revising is True and len(t.obs) == 6
    assert t.obs[dt.date(2020, 1, 1)] == 135.6


# ---- registration -----------------------------------------------------------------

def test_new_sources_are_registered_with_terms_and_on_by_default():
    adapters.load_all()
    for sid in ("bis_cbpol", "ecb_rates"):
        assert sid in adapters.ADAPTERS and sid in registry.SOURCES and sid in source_terms.REGISTRY
        assert source_terms.REGISTRY[sid]["tier"] == "A" and sid not in source_terms.DEFAULT_OFF
        assert source_terms.REGISTRY[sid]["terms_quote"] and source_terms.REGISTRY[sid]["terms_url"].startswith("https://")
    assert source_terms.REGISTRY["fred"]["tier"] == "C" and "fred" in source_terms.DEFAULT_OFF
