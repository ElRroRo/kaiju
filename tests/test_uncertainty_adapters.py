"""The two uncertainty adapters, offline. No network, no store.

Four properties, each of them a failure the old ingest either shipped or was
one workbook away from shipping.

**Row order means nothing.** The all-country file ships oldest-first and the US
one newest-first. A parser that assumed either would silently drop half of one
of them, which is the shape of failure this store cannot see from the outside.

**Every code the publisher gives has to be one Kaiju recognises.** The old
ingest used the spreadsheet's column header as the identifier, so "US" and
"UK" were identifiers - and nothing downstream could place them. A column the
map cannot resolve is now reported, never invented.

**The headline index is not ingested twice.** The categorical workbook
republishes the news-based US index that the all-country workbook already
carries. Two copies of one measurement flag on the same day and read as
corroboration.

**One dead workbook must not take the other four down.** An uncaught exception
in an adapter kills that source's whole night.

    python -m pytest tests/test_uncertainty_adapters.py -q
"""

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju.adapters import epu                                   # noqa: E402


def test_a_month_is_parsed_from_whatever_the_sheet_holds():
    """Moved from tests/test_sources.py when the parser did."""
    assert epu._month(2026, 7) == dt.date(2026, 7, 1)
    assert epu._month("1997", "1") == dt.date(1997, 1, 1)
    assert epu._month(1997.0, 1.0) == dt.date(1997, 1, 1)
    assert epu._month(None, 3) is None
    assert epu._month(2026, 13) is None
    assert epu._month("junk", 1) is None


def test_every_all_country_column_maps_to_a_placeable_code():
    """`<ISO3>.<CONCEPT>`, so the linker places it through the generic path."""
    import re
    for header, code in epu.COUNTRY_CODES.items():
        assert re.match(r"^[A-Z]{3}\.[A-Z][A-Z0-9_]*$", code), (header, code)


def test_the_three_chinese_columns_are_three_codes_on_one_country():
    codes = {epu.COUNTRY_CODES[h] for h in
             ("China", "SCMP China", "Mainland China")}
    assert codes == {"CHN.EPU", "CHN.EPU_SCMP", "CHN.EPU_MAINLAND"}, codes
    # And the unqualified column is the headline, not a variant.
    assert epu.COUNTRY_CODES["China"] == "CHN.EPU"


def test_no_two_columns_claim_the_same_code():
    seen = {}
    for header, code in epu.COUNTRY_CODES.items():
        assert code not in seen, (code, seen.get(code), header)
        seen[code] = header


def test_the_republished_headline_is_skipped_by_name():
    """It is in the categorical workbook and already in the store."""
    assert epu.SKIP_CATEGORY not in epu.CATEGORIES
    assert epu.SKIP_CATEGORY.startswith("1. Economic Policy Uncertainty")


def test_the_categorical_codes_land_in_their_own_families():
    from kaiju import indicators
    want = {"USA.TPU": "trade", "USA.MPU": "rates", "USA.REG": "money",
            "USA.FPU": "activity", "USA.HLTH": "sentiment"}
    have = {c for c, _t in epu.CATEGORIES.values()}
    for code, family in want.items():
        assert code in have, code
        assert indicators.family("epu", code) == family, code


def test_an_emv_slug_is_derived_from_the_publishers_own_heading():
    assert epu.emv_slug("Infectious Disease EMV Tracker") == \
        "USA.EMV_INFECTIOUS_DISEASE"
    assert epu.emv_slug("Petroleum Markets EMV Tracker") == \
        "USA.EMV_PETROLEUM_MARKETS"
    # "Macro - Inflation EMV Indicator" loses the shared words, not the sense.
    assert epu.emv_slug("Macro  Inflation EMV Indicator") == \
        "USA.EMV_INFLATION"


def test_an_emv_slug_is_a_legal_code():
    import re
    for header in ("Trade Policy EMV Tracker",
                   "Lawsuit and Tort Reform, Supreme Court Decisions EMV Tracker",
                   "Government-Sponsored Enterprises EMV Tracker"):
        code = epu.emv_slug(header)
        assert re.match(r"^[A-Z]{3}\.[A-Z][A-Z0-9_]*$", code), (header, code)


def test_only_the_two_headline_emv_series_are_shock_origins():
    """45 trackers exist; two of them are questions the refit asks."""
    from kaiju import macro
    assert macro._is_shock_like("epu", "USA.EMV")
    assert macro._is_shock_like("epu", "USA.EMV_POLICY")
    assert not macro._is_shock_like("epu", epu.emv_slug("Trade Policy EMV Tracker"))


def test_a_wide_sheet_is_read_regardless_of_row_order():
    rows = [("Year", "Month", "US", "UK"),
            (2026, 3, 3.0, 30.0),
            (1985, 1, 1.0, 10.0),
            (2000, 6, 2.0, None)]
    got = _wide_from_rows(rows)
    assert got["US"] == {dt.date(2026, 3, 1): 3.0, dt.date(1985, 1, 1): 1.0,
                         dt.date(2000, 6, 1): 2.0}, got["US"]
    # A blank cell is absent, not zero.
    assert dt.date(2000, 6, 1) not in got["UK"], got["UK"]


def _wide_from_rows(rows):
    """`epu._wide` without the workbook, by monkeypatching its only input."""
    import kaiju.adapters.epu as mod
    real = mod._sheet
    mod._sheet = lambda _raw, sheet=None: [list(r) for r in rows]
    try:
        return mod._wide(b"")
    finally:
        mod._sheet = real


def test_a_sheet_that_is_not_year_month_led_is_refused():
    import pytest
    with pytest.raises(Exception) as e:
        _wide_from_rows([("Date", "Value"), ("2026-01", 1.0)])
    assert "Year/Month" in str(e.value), str(e.value)


def test_one_dead_workbook_does_not_take_the_others_down():
    """Only a run in which every part failed is a failure."""
    class Ctx(object):
        notes = []

        def note(self, _src, text):
            self.notes.append(text)

        def mark_unchanged(self, _r):
            pass

    ctx = Ctx()
    good = lambda _c: [object()]                                 # noqa: E731

    def bad(_c):
        raise ValueError("the publisher moved the page")

    real = epu.PARTS
    epu.PARTS = (("good", good), ("bad", bad))
    try:
        got = list(epu.fetch(ctx))
    finally:
        epu.PARTS = real
    assert len(got) == 1, got
    assert any("the publisher moved the page" in n for n in ctx.notes), ctx.notes


def test_every_part_failing_is_a_failure():
    class Ctx(object):
        def note(self, _s, _t):
            pass

        def mark_unchanged(self, _r):
            raise AssertionError("a total failure must not read as unchanged")

    def bad(_c):
        raise ValueError("gone")

    real = epu.PARTS
    epu.PARTS = (("a", bad), ("b", bad))
    try:
        import pytest
        with pytest.raises(Exception) as e:
            list(epu.fetch(Ctx()))
        assert "every EPU workbook failed" in str(e.value), str(e.value)
    finally:
        epu.PARTS = real


# --- the World Uncertainty Index ---------------------------------------------

def test_a_wui_quarter_and_a_wui_month_both_parse():
    """One publisher, two calendars: the quarterly files say `1952q1` and the
    monthly one ships a real datetime."""
    from kaiju.adapters import wui
    assert wui._period("1952q1") == dt.date(1952, 1, 1)
    assert wui._period("2026Q4") == dt.date(2026, 10, 1)
    assert wui._period(dt.datetime(2008, 3, 1)) == dt.date(2008, 3, 1)
    assert wui._period("not a date") is None
    assert wui._period("1952q5") is None


def test_the_wui_url_is_discovered_not_remembered():
    """Every link embeds its release month, so a hardcoded one rots."""
    from kaiju.adapters import wui
    page = (b'<a href="https://x/wp-content/uploads/2026/07/WUI_Data.xlsx">a</a>'
            b'<a href="https://x/wp-content/uploads/2026/08/'
            b'WUI_M_dataset_2026_07.xlsx">b</a>')
    urls = wui.links(page)
    assert len(urls) == 2, urls
    assert wui.find(urls, "WUI_M_dataset").endswith("WUI_M_dataset_2026_07.xlsx")
    assert wui.find(urls, "WPUI_Data") is None


def test_a_page_that_stopped_offering_a_file_says_so():
    """"The page changed" and "the network failed" are different answers."""
    import pytest
    from kaiju.adapters import wui

    class Ctx(object):
        def cached_get(self, *_a, **_k):
            raise AssertionError("must not fetch when there is no link")

    with pytest.raises(Exception) as e:
        wui._fetch_workbook(Ctx(), ["https://x/OTHER.xlsx"], "WUI_Data")
    assert "page structure changed" in str(e.value).lower() or \
        "structure changed" in str(e.value).lower(), str(e.value)


def test_only_indices_are_taken_never_the_counts_behind_them():
    """Each workbook also ships word counts, page counts and a smoothed copy
    of an index already taken. A count is not an index."""
    from kaiju.adapters import wui
    taken = {(f, t) for f, t, _c, _q, _n in wui.TABS}
    assert ("WUI_Data", "T3") not in taken      # count of the word
    assert ("WUI_Data", "T4") not in taken      # count of all words
    assert ("WUI_Data", "T5") not in taken      # count of pages
    assert ("WUI_Data", "T6") not in taken      # 3-quarter moving average
    assert ("WUI_Data", "T2") in taken          # the index itself


def test_the_whole_wui_panel_is_an_outcome_not_an_origin():
    """~790 series, none of them a shock stage question."""
    from kaiju import macro
    for code in ("FRA.WUI", "NGA.WTUI", "IND.WPUI", "BRA.WFUI", "AUS.WUI_M",
                 "GLB.WUI", "GRP_ADV.WUI"):
        assert not macro._is_shock_like("wui", code), code
