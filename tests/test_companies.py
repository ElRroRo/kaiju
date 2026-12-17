"""Listed companies: SEC tickers joined to Nasdaq's list by ticker, with the name check visible. Pure ASCII."""
from kaiju import companies


def test_the_join_says_when_only_the_ticker_agrees():
    sec = [{"cik": 1045810, "name": "NVIDIA CORP", "ticker": "NVDA", "exchange": "Nasdaq"},
           {"cik": 1, "name": "FingerMotion, Inc.", "ticker": "BFLR", "exchange": "Nasdaq"},
           {"cik": 2, "name": "Berkshire Hathaway Inc", "ticker": "BRK-B", "exchange": "NYSE"},
           {"cik": 3, "name": "No Listing Corp", "ticker": "NOPE", "exchange": None}]
    nas = [{"symbol": "NVDA", "name": "NVIDIA Corporation Common Stock", "sector": "Technology", "industry": "Semiconductors",
            "marketCap": "3626327000000.00", "country": "United States"},
           {"symbol": "BFLR", "name": "BlueFlare Inc. Common Stock", "sector": "", "marketCap": "0", "country": ""},
           {"symbol": "BRK/B", "name": "Berkshire Hathaway Inc. Class B", "sector": "Finance", "marketCap": "1,000,000,000,000"}]
    rows = {r["ticker"]: r for r in companies.join(sec, nas)}
    assert rows["NVDA"]["match"] == "ticker and name" and rows["NVDA"]["market_cap"] == 3626327000000.0
    assert rows["BFLR"]["match"] == "ticker only" and rows["BFLR"]["market_cap"] is None and rows["BFLR"]["sector"] is None
    assert rows["BRK-B"]["match"] == "ticker and name" and rows["BRK-B"]["market_cap"] == 1e12 and rows["BRK-B"]["cik"] == "2"
    assert rows["NOPE"]["match"] is None and rows["NOPE"]["sector"] is None


def test_a_snapshot_is_written_only_when_the_table_changed(tmp_path, monkeypatch):
    from kaiju import settings, spine
    monkeypatch.setattr(settings, "contact", lambda: "someone@example.org")
    monkeypatch.setattr(companies, "root", lambda: str(tmp_path))
    monkeypatch.setattr(spine, "fetch_company_tickers", lambda: [{"cik": 7, "name": "Acme Inc", "ticker": "ACME", "exchange": "NYSE"}])
    monkeypatch.setattr(companies, "fetch_nasdaq", lambda: [{"symbol": "ACME", "name": "Acme Inc. Common Stock", "marketCap": "5"}])
    import datetime as dt
    a = companies.refresh(today=dt.date(2026, 12, 4))
    b = companies.refresh(today=dt.date(2026, 12, 5))
    assert a["written"].endswith("2026-12-04.parquet") and b["written"] is None and b["same_as"] == "2026-12-04.parquet"
    got, on = companies.of_ciks(["7", "8"])
    assert on == "2026-12-04" and list(got) == ["7"] and got["7"]["market_cap"] == 5.0
