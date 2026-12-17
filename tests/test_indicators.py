"""What a family pattern is allowed to claim.

`family()` tests `fx` first, so a token in the `fx` pattern outranks every
other family's. The bare word `currency` sat there and swallowed everything
that merely mentions currency.

It was invisible while the IMF's titles ended in raw dimension codes. Naming
them - `CIC_OUTDCORP_MAI` becoming "Currency in circulation outside of
depository corporations" - turned 310 monetary aggregates into exchange rates
overnight, on top of 35 Federal Reserve balance-sheet items it had been
mis-filing since the pattern was written. Measured across the store: 347
series reached `fx` through that word and **not one of them was an exchange
rate**.

A family is not cosmetic. It decides which candidate pairs
`relationships.candidate_pairs` proposes and which panel a series joins in the
macro layer, so filing money as FX asks the wrong question of 347 series.

    python -m pytest tests/test_indicators.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import indicators                                     # noqa: E402


def test_money_that_mentions_currency_is_still_money():
    """The regression readable IMF titles exposed."""
    got = indicators.family(
        "imf", "IMF.STA,MFS_MA.AFG.CIC_OUTDCORP_MAI.XDC.M",
        "Monetary aggregates, AFG, Currency in circulation outside of "
        "depository corporations")
    assert got == "money", got


def test_a_balance_sheet_item_that_mentions_currency_is_not_an_exchange_rate():
    got = indicators.family(
        "fred", "RESH4MFNWW",
        "Collateralization of Currency: Holdings Against Federal Reserve "
        "Notes: U.S. Treasury, Agency Debt and MBS")
    assert got != "fx", got


def test_a_real_exchange_rate_is_still_fx():
    for title in ("Exchange rate, national currency per US dollar, end of "
                  "period, IDN",
                  "Effective exchange rate, AUS, Nominal effective exchange "
                  "rate (NEER)",
                  "EUR/USD reference rate"):
        assert indicators.family("imf", "x.y", title) == "fx", title


def test_the_swiss_way_of_writing_a_rate_is_recognised():
    """Six SNB series had no family at all: no other pattern caught
    "CNY per CHF unit"."""
    for ccy in ("CNY", "EUR", "GBP", "JPY", "TRY", "USD"):
        title = "%s per CHF unit, SNB monthly average" % ccy
        assert indicators.family("snb", "FX_CHF_%s" % ccy, title) == "fx", title


def test_a_price_index_of_trade_is_a_price():
    """Also exposed by the retitle, and correct: an import price index is a
    price measure, and only read as trade while its code said nothing."""
    got = indicators.family("imf", "IMF.STA,ITG.AUS.MPI.CIF_YOY_PCH_PT.M",
                            "International trade in goods, AUS, "
                            "Import price index")
    assert got == "prices", got


def test_goods_flows_are_still_trade():
    for what in ("Imports of goods", "Exports of goods"):
        got = indicators.family("imf", "IMF.STA,ITG.ALB.MG.CIF_USD.M",
                                "International trade in goods, ALB, %s" % what)
        assert got == "trade", (what, got)


def test_nothing_matching_is_still_none():
    """An unclassified series keeps its structural grouping and loses
    nothing, so `None` is the safe answer and must stay available."""
    assert indicators.family("fred", "ZZZ", "A thing with no family") is None
