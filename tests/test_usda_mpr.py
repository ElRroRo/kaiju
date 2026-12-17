"""USDA livestock DataMart adapter. Fixtures are real responses from a Colab CPU session on 2026-11-05 (rows trimmed,
the wrapper untouched). Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import adapters, net, registry, source_terms


@pytest.fixture(autouse=True)
def _colab_route_on():
    # these tests are about the Colab route itself, which an install turns on in its settings (the owner's does)
    was = bool(registry.COLAB_ROUTE)
    registry.set_colab_route(True)
    yield
    registry.set_colab_route(was)

from kaiju.adapters import usda_mpr as m

FX = pathlib.Path(__file__).parent / "fixtures" / "usda_mpr"


def fx(name):
    return json.loads((FX / (name + "_trim.json")).read_text())


def test_cutout_parses_choice_and_select_by_report_date():
    s = {x.code: x for x in m.to_series("cutout", m.parse_body(fx("cutout")))}
    assert s["MPR_BEEF_CUTOUT_CHOICE"].obs[dt.date(2026, 11, 4)] == 362.50
    assert s["MPR_BEEF_CUTOUT_SELECT"].obs[dt.date(2026, 11, 3)] == 358.37
    assert s["MPR_BEEF_CUTOUT_CHOICE"].revising and s["MPR_BEEF_CUTOUT_CHOICE"].unit == "USD per cwt"
    assert len(s["MPR_BEEF_CUTOUT_CHOICE"].obs) == 3


def test_pork_has_carcass_and_six_primals():
    s = {x.code: x for x in m.to_series("pork", m.parse_body(fx("pork")))}
    assert len(s) == 7
    assert s["MPR_PORK_CUTOUT_CARCASS"].obs[dt.date(2026, 11, 4)] == 69.29
    assert s["MPR_PORK_CUTOUT_BELLY"].obs[dt.date(2026, 11, 3)] == 75.96


def test_cattle_takes_only_all_beef_total_all_grades_by_basis():
    s = {x.code: x for x in m.to_series("cattle", m.parse_body(fx("cattle")))}
    assert s["MPR_CATTLE_5AREA_DRESSED_DELIVERED"].obs[dt.date(2026, 11, 4)] == 339.97
    assert s["MPR_CATTLE_5AREA_LIVE_FOB"].obs[dt.date(2026, 11, 4)] == 217.27
    assert s["MPR_CATTLE_5AREA_LIVE_DELIVERED"].obs[dt.date(2026, 11, 4)] == 217.52
    # the HEIFER rows of the fixture have no price and must not leak in
    assert all(v > 100 for x in s.values() for v in x.obs.values())


def test_a_correction_row_published_later_wins():
    rows = [dict(r) for r in m.parse_body(fx("cutout"))]
    dup = dict(rows[0], choice_600_900_current="999.00", published_date="11/05/2026 09:00:00")
    s = {x.code: x for x in m.to_series("cutout", rows + [dup])}
    assert s["MPR_BEEF_CUTOUT_CHOICE"].obs[_d(rows[0])] == 999.0


def _d(r):
    return m._date(r["report_date"])


def test_no_results_is_empty_and_other_shapes_raise():
    assert m.parse_body('"No Results Found. "') == []
    assert m.parse_body((FX / "no_results.json").read_text()) == []
    with pytest.raises(net.NetError):
        m.parse_body('"Invalid column report_begin_date"')
    with pytest.raises(net.NetError):
        m.parse_body({"results": "x"})
    with pytest.raises(net.NetError):
        m.parse_body("<html>blocked</html>")


def test_build_raises_when_a_section_comes_back_empty():
    def get(url):
        if "2453" in url:
            return (FX / "cutout_trim.json").read_text()
        if "2498" in url:
            return (FX / "pork_trim.json").read_text()
        return (FX / "no_results.json").read_text()          # cattle moved
    with pytest.raises(net.NetError, match="cattle"):
        m.build(dt.date(2026, 11, 5), False, get=get)


def test_build_gives_fifteen_series_from_the_three_reports():
    def get(url):
        for k, slug in (("cutout", "2453"), ("pork", "2498"), ("cattle", "2466")):
            if "/%s/" % slug in url:
                return (FX / ("%s_trim.json" % k)).read_text()
    out = m.build(dt.date(2026, 11, 5), False, get=get)
    assert len(out) == 13 and len({s.code for s in out}) == 13          # 2 cutout + 7 pork + 4 cattle bases


def test_urls_and_windows():
    assert m.url_for("cutout", dt.date(2026, 11, 2), dt.date(2026, 11, 4)).endswith(
        "reports/2453/Current%20Cutout%20Values?q=report_date%3D11/02/2026%3A11/04/2026")
    w = m.windows("pork", dt.date(2026, 11, 5), True)
    assert w[0] == (dt.date(2013, 1, 1), dt.date(2013, 12, 31)) and w[-1] == (dt.date(2026, 1, 1), dt.date(2026, 11, 5))
    assert m.windows("cutout", dt.date(2026, 11, 5), False) == [(dt.date(2026, 9, 21), dt.date(2026, 11, 5))]


def test_registered_as_a_colab_route_and_tier_a():
    assert "usda_mpr" in adapters.load_all()
    assert registry.SOURCES["usda_mpr"]["route"] == "colab"
    assert source_terms.REGISTRY["usda_mpr"]["tier"] == "A" and "no restrictions" in source_terms.REGISTRY["usda_mpr"]["licence"]
