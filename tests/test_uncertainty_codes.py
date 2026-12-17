"""The code grammar the uncertainty sources have to keep, and why.

`<PLACE>.<CONCEPT>` is not a style choice. Three separate parts of the store
read a code's SHAPE, and the bare country names EPU used to carry failed all
three silently:

**A code with no dot is invisible to two yardsticks.** `anomaly._peer_group`
returns None without one and `relationships.candidate_pairs` skips the series
outright, so all 25 EPU series sat outside the cross-sectional peer test and
outside within-source pairing, and nothing said so.

**The concept has to be LAST.** `_peer_group` keys the cohort on
`code.rsplit(".", 1)[1]`, so a third segment would group every series on it -
`USA.WUI.Q` and `DEU.WUI.Q` would form a cohort called "Q".

**The place has to be an ISO3 the map can draw.** That is what lets the linker
place a series through the same generic path every other structured source
uses, instead of matching country names against a table whose keys were full
names while the codes were "US", "UK" and "Korea".

    python -m pytest tests/test_uncertainty_codes.py -q
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import anomaly, indicators, macro                     # noqa: E402

GRAMMAR = re.compile(r"^[A-Z]{3}\.[A-Z][A-Z0-9_]*$")

# The 25 that existed before the rename, in their new form.
CODES = [
    "AUS.EPU", "BRA.EPU", "CAN.EPU", "CHL.EPU", "CHN.EPU", "FRA.EPU",
    "DEU.EPU", "GRC.EPU", "IND.EPU", "IRL.EPU", "ITA.EPU", "JPN.EPU",
    "KOR.EPU", "MEX.EPU", "PAK.EPU", "RUS.EPU", "SGP.EPU", "ESP.EPU",
    "GBR.EPU", "USA.EPU", "CHN.EPU_MAINLAND", "CHN.EPU_SCMP",
    "GLB.GEPU_CURRENT", "GLB.GEPU_PPP", "USA.EPU_NEWS",
]


def test_every_code_matches_the_grammar():
    bad = [c for c in CODES if not GRAMMAR.match(c)]
    assert not bad, bad


def test_every_code_reaches_the_peers_yardstick():
    """A code with no dot is silently excluded from cross-sectional testing."""
    for code in CODES:
        assert anomaly._peer_group("epu", code), code


def test_the_headline_indices_form_one_cohort():
    """20 countries measuring the same thing must be each other's peers."""
    groups = [anomaly._peer_group("epu", c) for c in CODES]
    assert groups.count("epu:EPU") == 20, groups


def test_a_bare_country_name_reaches_neither_yardstick():
    """The state this rename ended, kept as the thing not to go back to."""
    assert anomaly._peer_group("epu", "Germany") is None
    assert anomaly._peer_group("epu", "US_NEWS") is None


def test_a_third_segment_would_group_on_the_wrong_thing():
    """Why the concept is last: `_peer_group` reads the final segment."""
    assert anomaly._peer_group("epu", "USA.WUI.Q") == "epu:Q"
    assert anomaly._peer_group("epu", "USA.WUI_Q") == "epu:WUI_Q"


def test_a_categorical_index_is_not_filed_under_sentiment():
    """Trade policy uncertainty is a claim about trade."""
    assert indicators.family("epu", "USA.TPU") == "trade"
    assert indicators.family("epu", "USA.MPU") == "rates"
    assert indicators.family("epu", "USA.REG") == "money"
    assert indicators.family("wui", "FRA.WTUI") == "trade"


def test_a_headline_index_still_is():
    assert indicators.family("epu", "DEU.EPU") == "sentiment"
    assert indicators.family("epu", "CHN.EPU_SCMP") == "sentiment"


def test_an_unknown_concept_falls_back_rather_than_returning_none():
    """The blanket mapping gave every one of these `sentiment`, so nothing
    can be classified worse than it was before."""
    assert indicators.family("epu", "ZZZ.NEWCONCEPT") == "sentiment"
    assert indicators.family("epu", "Germany") == "sentiment"


def test_the_origin_set_is_the_size_the_refit_was_costed_for():
    """~30 origins is a shock stage near an hour. 900 would be 27 hours."""
    origins = [c for c in CODES if macro._is_shock_like("epu", c)]
    assert len(origins) == 25, origins
    # And the panel that must NOT be origins, whatever else it is.
    for code in ("USA.EMV_INFECTIOUS", "FRA.WUI", "FRA.WTUI", "NGA.WPUI"):
        src = "wui" if code.split(".")[1].startswith("W") else "epu"
        assert not macro._is_shock_like(src, code), code


def test_an_origin_is_keyed_on_its_source_too():
    """The old tuple matched a bare code from any source at all."""
    assert macro._is_shock_like("fred", "NFCI")
    assert not macro._is_shock_like("imf", "NFCI")


def test_an_uncertainty_origin_never_claims_to_be_identified():
    """A newspaper count is not an FOMC surprise and may not read like one."""
    rows = macro.shock_series([
        {"series_id": 1, "source": "epu", "source_code": "USA.EPU"},
        {"series_id": 2, "source": "shocks", "source_code": "JK_MP"},
    ])
    assert "not an identified shock" in rows[1], rows[1]
    assert "not an identified shock" not in rows[2], rows[2]
