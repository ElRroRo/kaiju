"""What a transmission row is allowed to say.

The owner's complaint was one sentence: "whenever I open a transmission
mechanism, I'm unsure exactly what of that country the main indicator
transmits to". It turned out to be three separate defects, and these are the
three that would have caught them.

**A row must name a measured quantity, not only a place.** `_row` returned the
far node's `label`, and for a country-to-country co-movement that label is the
country and nothing else - so "what does German policy uncertainty transmit
to" was answered "France". The families were being written into the edge's
`detail` and thrown away on the read path.

**A row must say which of the CALLER'S OWN series it walked out of.** A series
resolves to its family group and the group resolves back to every series
representing it, so one question walks out of several nodes at once. Six real,
distinct responses to US policy uncertainty - one per German price series -
rendered as six identical rows.

**A title with no place in it must keep its place.** Eurostat and IMF titles
end in a country and FRED titles do not, so stripping the node label's
"<place> <family> - " prefix is right for one and loses the country for the
other.

    python -m pytest tests/test_transmission.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import transmission                                   # noqa: E402

PLACES = {"DEU": "Germany", "FRA": "France", "BEL": "Belgium", "USA": "United States"}

# What `macro.py` actually writes on a fitted macro edge.
MACRO = {"x_title": "Economic Policy Uncertainty, Germany",
         "y_title": "HICP, 12-month rate of change, Total, Belgium",
         "x_code": "Germany", "y_code": "ei_cphi_m.TOTAL.BE"}

# What `promote_relationships.py` writes on a country co-movement.
PAIR = {"a_series": "IMF.STA,EER.DEU.NEER_IX_RY2010_ACW.M",
        "b_series": "IMF.STA,CPI.FRA.CPI._T.IX.M",
        "a_family": "fx", "b_family": "prices"}


def _measures(d, kind, direction, label, code):
    return transmission._measures(d, kind, direction, label, code, PLACES)


def test_a_country_row_names_what_co_moved_not_only_where():
    """The purest form of the complaint: the row said "France" and stopped."""
    got = _measures(PAIR, "exposed_to", "downstream", "France", "FRA")
    assert got == "France - prices", got
    back = _measures(PAIR, "exposed_to", "upstream", "Germany", "DEU")
    assert back == "Germany - fx", back


def test_a_row_with_no_recorded_family_says_the_place_rather_than_inventing_one():
    """A gap is reported as a gap. Naming a quantity Kaiju does not hold would
    be the one failure worse than saying too little."""
    got = _measures({}, "exposed_to", "downstream", "France", "FRA")
    assert got == "France", got


def test_a_fitted_macro_row_names_the_series_at_the_far_end():
    down = _measures(MACRO, "transmits_to", "downstream", "BEL prices - x", "BEL.prices.ei")
    assert down == MACRO["y_title"], down
    up = _measures(MACRO, "transmits_to", "upstream", "DEU sentiment - y", "DEU.sentiment.Germany")
    assert up == MACRO["x_title"], up


def test_a_title_that_does_not_name_its_country_keeps_the_country():
    """FRED titles carry no place. Stripping "USA prices - " off
    "CPI, all urban consumers" would lose the only thing saying where it is."""
    d = {"y_title": "CPI, all urban consumers"}
    got = _measures(d, "transmits_to", "downstream", "USA prices - CPI", "USA.prices.CPIAUCSL")
    assert got.startswith("United States"), got
    assert "CPI, all urban consumers" in got, got


def test_a_title_that_already_names_its_country_is_not_prefixed_twice():
    d = {"y_title": "HICP, 12-month rate of change, Total, Germany"}
    got = _measures(d, "transmits_to", "downstream", "DEU prices - x", "DEU.prices.ei")
    assert got == d["y_title"], got
    iso = {"y_title": "International trade in goods, DEU, MG"}
    got = _measures(iso, "transmits_to", "downstream", "DEU trade - x", "DEU.trade.IMF")
    assert got == iso["y_title"], got


def test_rows_off_one_group_query_are_told_apart():
    """Two genuinely different edges must not render as the same row.

    Both of these are a German series responding to US policy uncertainty.
    They are different German series, and before `about` existed the screen
    had no way to say so.
    """
    a = transmission._about({"y_title": "Economic Policy Uncertainty, Germany"},
                            "responds_to", "upstream")
    b = transmission._about({"y_title": "Consumer confidence indicator, Germany"},
                            "responds_to", "upstream")
    assert a and b and a != b, (a, b)


def test_looking_out_from_a_shock_needs_no_disambiguator():
    """The reader holding the shock already knows which shock it is."""
    assert transmission._about({"y_title": "x"}, "responds_to", "downstream") is None


def test_the_panel_says_how_the_series_was_reached():
    """An input-output row about Austria is on screen because Germany-the-
    economy supplies Austria, not because a policy-uncertainty index does."""
    said = transmission._reached([
        {"node_type": "country", "code": "DEU", "label": "Germany"},
        {"node_type": "indicator", "code": "DEU.sentiment", "label": "DEU sentiment"},
        {"node_type": "indicator", "code": "DEU.sentiment.Germany",
         "label": "DEU sentiment - Economic Policy Uncertainty, Germany"},
    ])
    assert said.startswith("Germany (country)"), said
    assert "(indicator family)" in said and "(series)" in said, said
    # And it says "DEU sentiment" once, not twice.
    assert said.count("DEU sentiment") == 1, said


def test_a_series_attached_to_nothing_gets_a_sentence_not_a_blank():
    assert transmission._reached([]) is None


# --- the structural channel, which names a place because that is what it is --

def test_a_supply_row_says_what_the_number_means():
    """`supplies_to` is the one channel with no indicator to name, correctly:
    a country-to-country input-output coefficient is a share of a whole
    intermediate input bill, not a measurement of anything. The row can still
    say so rather than leaving it to a grey basis line."""
    basis = "Eurostat FIGARO 2024, share of AT's intermediate input bill"
    down = transmission._supply_sentence("downstream", 0.10122, basis, PLACES)
    assert down == "takes 10.1% of its intermediate input bill from here", down


def test_a_supply_row_states_the_direction_the_right_way_round():
    """The bill belongs to the TARGET - the far end downstream, the near end
    upstream - so one sentence for both would state it backwards half the
    time."""
    basis = "Eurostat FIGARO 2024, share of DE's intermediate input bill"
    up = transmission._supply_sentence("upstream", 0.01488, basis, PLACES)
    assert up == "supplies 1.5% of Germany's intermediate input bill", up


def test_a_supply_row_with_an_unreadable_basis_still_says_something_true():
    got = transmission._supply_sentence("upstream", 0.02, "no bill named", {})
    assert got == "supplies 2.0% of this economy's intermediate input bill", got
    assert transmission._supply_sentence("upstream", None, "", {}) is None
