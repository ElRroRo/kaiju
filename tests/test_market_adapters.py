"""Market adapters: NY Fed rates and the Yahoo universe.

Offline: payloads are recorded shapes. Pure ASCII by project convention.
"""

import datetime as dt

import pytest

from kaiju import adapters, settings
from kaiju.adapters import nyfed, yahoo


def test_nyfed_parse_keeps_rate_and_volume_by_type():
    payload = {"refRates": [
        {"effectiveDate": "2026-10-30", "type": "SOFR", "percentRate": 3.95, "volumeInBillions": 3175},
        {"effectiveDate": "2026-10-29", "type": "SOFR", "percentRate": 3.94, "volumeInBillions": 3145},
        {"effectiveDate": "2026-10-30", "type": "SOFRAI", "percentRate": None}]}
    rate, vol = nyfed.parse(payload, "SOFR")
    assert rate == {dt.date(2026, 10, 30): 3.95, dt.date(2026, 10, 29): 3.94}
    assert vol[dt.date(2026, 10, 30)] == 3175.0


def test_nyfed_parse_rejects_a_changed_shape():
    from kaiju import net
    with pytest.raises(net.NetError):
        nyfed.parse({"rates": []}, "SOFR")


def test_yahoo_codes_are_store_safe_and_unique():
    codes = [yahoo.code_for(t) for t in yahoo.UNIVERSE]
    assert len(set(codes)) == len(codes)
    assert all(c.replace("_", "").isalnum() for c in codes)
    assert yahoo.code_for("^GSPC") == "YF_IDX_GSPC" and yahoo.code_for("CL=F") == "YF_CL_FUT"


def test_yahoo_frame_to_series_marks_revising_and_reports_missing():
    pd = pytest.importorskip("pandas")
    idx = pd.to_datetime(["2026-10-30", "2026-11-02"])
    cols = pd.MultiIndex.from_product([["Close", "Adj Close"], ["CL=F", "GC=F"]])
    frame = pd.DataFrame([[60.1, 4000.0, 60.1, 4000.0], [61.0, None, 61.0, None]], index=idx, columns=cols)
    series, missing = yahoo.frames_to_series(frame, ["CL=F", "GC=F", "ZZZ=F"])
    by = {s.code: s for s in series}
    assert by["YF_CL_FUT"].obs[dt.date(2026, 11, 2)] == 61.0 and by["YF_CL_FUT"].revising
    assert "ZZZ=F" in missing and len(by["YF_GC_FUT"].obs) == 1


def test_yahoo_is_tier_c_and_off_for_a_new_install(tmp_path, monkeypatch):
    import json
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"sources": {}}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None
    assert settings.source_enabled("yahoo") is False and settings.source_enabled("nyfed") is True
    adapters.load_all()
    assert "yahoo" in adapters.ADAPTERS and "nyfed" in adapters.ADAPTERS


def test_agrifood_price_strings_and_dating():
    from kaiju.adapters import agrifood
    assert agrifood.parse_price("€293,29") == 293.29
    assert agrifood.parse_price("€533.00") == 533.0
    assert agrifood.parse_price(363.0) == 363.0
    with pytest.raises(ValueError):
        agrifood.parse_price("n/a")
    recs = [{"memberStateCode": "FR", "beginDate": "19/10/2026", "endDate": "25/10/2026", "price": "€293,29",
             "unit": "TONNES", "productName": "Feed maize", "marketName": "Bordeaux", "stageName": "Delivered"},
            {"memberStateCode": "FR", "beginDate": "12/10/2026", "endDate": "18/10/2026", "price": "€290,00",
             "unit": "TONNES", "productName": "Feed maize", "marketName": "Bordeaux", "stageName": "Delivered"}]
    (s,) = agrifood.to_series("cereal/prices", recs)
    assert s.freq == "W" and s.obs[dt.date(2026, 10, 19)] == 293.29 and "Feed maize" in s.title
    (m,) = agrifood.to_series("fertiliser/prices", [{"memberStateName": "EU", "year": 2026, "month": "Sep",
                                                     "product": "K (Potash)", "price": 363.0, "unit": "€/tonne"}])
    assert m.freq == "M" and dt.date(2026, 9, 1) in m.obs


def test_pinksheet_real_workbook():
    import pathlib
    from kaiju.adapters import pinksheet
    data = (pathlib.Path(__file__).parent / "fixtures" / "pinksheet" / "CMO-Historical-Data-Monthly-2026-10.xlsx").read_bytes()
    series = pinksheet.parse_workbook(data)
    by = {s.code: s for s in series}
    assert len(series) >= 60
    brent = by["PINK_CRUDE_OIL_BRENT"]
    assert brent.obs[dt.date(1960, 1, 1)] == 1.6 and brent.freq == "M" and brent.unit == "$/bbl"
    assert any("UREA" in c or "DAP" in c for c in by)                  # fertilisers are the reason it is here
    assert "Updated on" in brent.title


def test_pinksheet_link_is_found_or_fails_loudly():
    from kaiju import net
    from kaiju.adapters import pinksheet
    html = '<a href="https://thedocs.worldbank.org/en/doc/abc-0050012026/related/CMO-Historical-Data-Monthly.xlsx">x</a>'
    assert pinksheet.current_link(html).endswith("CMO-Historical-Data-Monthly.xlsx")
    with pytest.raises(net.NetError):
        pinksheet.current_link("<html>moved</html>")


def test_bitstamp_drops_the_forming_day():
    from kaiju.adapters import crypto
    rows = [{"timestamp": "1793491200", "close": "78233.25"}, {"timestamp": "1793577600", "close": "76674.25"}]
    today = crypto._utc_day(1793577600)
    assert crypto.bitstamp_close(rows, today) == {crypto._utc_day(1793491200): 78233.25}


def test_warn_drops_superseded_versions_and_sums_by_month():
    from kaiju.adapters import warn
    text = ("hash_id,first_inserted_date,notice_date,effective_date,postal_code,company,location,jobs,is_closure,"
            "is_temporary,is_superseded,is_amendment,likely_ancestor,estimated_amendments,last_updated_date\n"
            "a,2026-01-02,2026-01-05,2026-03-01,CA,Acme,LA,100,True,,False,False,,0,2026-01-02\n"
            "b,2026-01-03,2026-01-20,2026-03-01,CA,Acme,LA,120,False,,True,True,a,1,2026-01-03\n"
            "c,2026-01-04,2026-02-01,2026-04-01,TX,Beta,Austin,50,False,,False,False,,0,2026-01-04\n")
    out = warn.aggregate(text, today=dt.date(2026, 3, 1))
    assert out["WARN_JOBS_US"][1] == {dt.date(2026, 1, 1): 100.0, dt.date(2026, 2, 1): 50.0}
    assert out["WARN_CLOSURES_US"][1] == {dt.date(2026, 1, 1): 1.0}
    with pytest.raises(Exception):
        warn.aggregate("a,b\n1,2\n")
