"""FAO Food Price Index adapter, against trimmed REAL workbooks (tests/fixtures/fao).

Pure ASCII by project convention.
"""

import datetime as dt
import io
import pathlib

import pytest

from kaiju import net
from kaiju.adapters import fao

FX = pathlib.Path(__file__).parent / "fixtures" / "fao"


def test_link_is_found_or_fails_loudly():
    html = '<a href="https://www.fao.org/media/docs/worldfoodsituationlibraries/wfs-library/ffpi-data-2026-10.xlsx?sfvrsn=63809b16_131">x</a>'
    assert fao.current_link(html).endswith("ffpi-data-2026-10.xlsx")
    with pytest.raises(net.NetError):
        fao.current_link("<html>moved</html>")


def test_monthly_workbook_gives_twelve_series_first_of_month():
    s = {x.code: x for x in fao.parse_monthly((FX / "ffpi-data-2026-10.xlsx").read_bytes())}
    assert len(s) == 12 and "FFPI" in s and "FFPI_SUGAR_REAL" in s
    ffpi = s["FFPI"]
    assert min(ffpi.obs) == dt.date(1990, 1, 1) and max(ffpi.obs) == dt.date(2026, 9, 1)
    assert ffpi.obs[dt.date(1990, 1, 1)] == pytest.approx(64.44420125310373)   # unrounded, not the CSV's 64.4
    assert ffpi.obs[dt.date(2026, 9, 1)] == pytest.approx(135.96288324007807)
    assert ffpi.revising and ffpi.freq == "M"
    assert s["FFPI_OILS"].obs[dt.date(2026, 9, 1)] == pytest.approx(198.62832190360692)
    assert s["FFPI_REAL"].obs[dt.date(1990, 1, 1)] == pytest.approx(77.9896220177367)


def test_annual_workbook_reaches_back_to_1961():
    a = {x.code: x for x in fao.parse_annual((FX / "food_price_index_nominal_real.xlsx").read_bytes())}
    assert min(a["FFPI_ANNUAL"].obs) == dt.date(1961, 1, 1)
    assert a["FFPI_ANNUAL"].obs[dt.date(1961, 1, 1)] == pytest.approx(20.351527128964303)
    assert a["FFPI_ANNUAL_REAL"].obs[dt.date(1962, 1, 1)] == pytest.approx(101.13998732334912)


def test_changed_header_raises_not_empty():
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "Indices_Monthly"
    wb.active.append(["Date", "Food Price Index", "Cereals", "Meat", "Dairy", "Oils", "Sugar"])   # reordered
    wb.create_sheet("Indices_Monthly_Real").append([None, "Month"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(net.NetError):
        fao.parse_monthly(buf.getvalue())
    wb2 = openpyxl.Workbook()
    wb2.active.title = "Other"
    buf2 = io.BytesIO()
    wb2.save(buf2)
    with pytest.raises(net.NetError):
        fao.parse_monthly(buf2.getvalue())
    with pytest.raises(net.NetError):
        fao.parse_annual(buf2.getvalue())
