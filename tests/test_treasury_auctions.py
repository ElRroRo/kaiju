"""Treasury auction adapter. Fixture: real FiscalData rows (auctions_query), trimmed.
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import adapters
from kaiju.adapters import treasury_auctions as T
from kaiju import net

FIX = json.loads((pathlib.Path(__file__).parent / "fixtures" / "treasury_auctions" / "auctions_trim.json").read_text())["data"]


def by_code(rows, **kw):
    return {s.code: s for s in T.to_series(rows, **kw)}


def test_a_thirteen_week_bill_is_not_filed_with_the_twenty_six_week_bill():
    # On the live feed a 13-week bill says original_security_term "26-Week" (it reopens a 26-week bill).
    s = by_code(FIX, min_obs=1)
    assert "UST_AUC_BILL_13W_YIELD" in s and "UST_AUC_BILL_26W_YIELD" in s
    d = dt.date(2026, 10, 13)
    assert d in s["UST_AUC_BILL_13W_BTC"].obs and d in s["UST_AUC_BILL_26W_BTC"].obs


def test_a_note_reopening_is_filed_under_its_original_term():
    s = by_code(FIX, min_obs=1)
    assert "UST_AUC_NOTE_10Y_YIELD" in s
    assert not any(c.startswith("UST_AUC_NOTE_9Y") for c in s)


def test_yield_conventions_and_units():
    s = by_code(FIX, min_obs=1)
    bill = s["UST_AUC_BILL_13W_YIELD"]
    row = next(r for r in FIX if r["security_term"] == "13-Week" and r["auction_date"] == "2026-10-13"
               and r["cash_management_bill_cmb"] == "No")
    assert bill.obs[dt.date(2026, 10, 13)] == float(row["high_investment_rate"]) and bill.unit == "percent"
    assert s["UST_AUC_NOTE_10Y_OFFER"].unit == "USD billions"
    assert all(v < 200 for v in s["UST_AUC_NOTE_10Y_OFFER"].obs.values())     # billions, not dollars


def test_announced_auctions_without_results_are_skipped_not_stored_as_zero():
    pending = [r for r in FIX if r["bid_to_cover_ratio"] == "null" and r["high_yield"] == "null"
               and r["high_investment_rate"] == "null"]
    assert pending, "fixture should hold announced-but-not-yet-auctioned rows"
    s = by_code(FIX, min_obs=1)
    tot = sum(len(x.obs) for x in s.values() if x.code.endswith("_BTC"))
    assert tot == len({(T.klass(r), r["security_term"] if T.klass(r) == "BILL" else r["original_security_term"],
                        r["auction_date"]) for r in FIX
                       if r["bid_to_cover_ratio"] != "null" and T.klass(r) != "CMB"})


def test_cash_management_bills_are_left_out_and_thin_series_are_dropped():
    s = by_code(FIX, min_obs=1)
    assert not any("_CMB_" in c for c in s)
    thin = by_code(FIX, min_obs=T.MIN_OBS)
    assert all(len(x.obs) >= T.MIN_OBS for x in thin.values()) and len(thin) < len(s)


def test_history_reaches_1979_in_the_dataset():
    old = [r for r in FIX if r["auction_date"] < "1980-01-10"]
    assert old and min(r["auction_date"] for r in old) == "1979-10-31"
    s = by_code(FIX, min_obs=1)
    assert min(min(x.obs) for x in s.values()) == dt.date(1979, 10, 31)


def test_empty_or_changed_payloads_raise():
    with pytest.raises(net.NetError):
        T.to_series([])
    with pytest.raises(net.NetError):
        T.to_series([r for r in FIX if r["bid_to_cover_ratio"] == "null" and r["high_yield"] == "null"
                     and r["high_investment_rate"] == "null"])
    with pytest.raises(net.NetError):
        T.term_code("overnight")


def test_registered_with_terms():
    from kaiju import registry, source_terms
    assert "treasury_auctions" in adapters.load_all()
    assert registry.SOURCES["treasury_auctions"]["access"] == "api_clean"
    assert source_terms.entry("treasury_auctions")["tier"] == "A"
