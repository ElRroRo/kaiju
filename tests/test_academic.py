"""Shiller and Fama-French adapters, against trimmed REAL extracts (tests/fixtures/academic).

Shiller's file is a legacy .xls that this suite cannot rewrite, so its fixture is
the sheet's own rows (as xlrd returns them) for the header block, 14 early rows,
4 mid rows and the last rows. The French fixtures are the real zips with each
table cut to its first 4 and last 3 rows. Pure ASCII by project convention.
"""

import datetime as dt
import io
import json
import pathlib
import zipfile

import pytest

from kaiju import net
from kaiju.adapters import academic

FX = pathlib.Path(__file__).parent / "fixtures" / "academic"


def _shiller():
    return {s.code: s for s in academic.parse_shiller(json.loads((FX / "shiller-data-rows.json").read_text()))}


def test_shiller_dates_year_dot_month_including_october():
    assert academic.shiller_month(1871.01) == dt.date(1871, 1, 1)
    assert academic.shiller_month(1871.1) == dt.date(1871, 10, 1)      # October is written .1
    assert academic.shiller_month(1953.09) == dt.date(1953, 9, 1)
    assert academic.shiller_month("Sept price is Sept 1st close") is None
    assert academic.shiller_month(1871.13) is None


def test_shiller_parse_real_rows():
    s = _shiller()
    assert len(s) == 17
    p = s["SHILLER_P"]
    assert p.obs[dt.date(1871, 1, 1)] == 4.44 and p.obs[dt.date(2023, 9, 1)] == pytest.approx(4515.77)
    assert dt.date(1871, 10, 1) in p.obs
    assert s["SHILLER_CAPE"].obs[dt.date(2023, 9, 1)] == pytest.approx(30.810960610791547)
    assert dt.date(1871, 1, 1) not in s["SHILLER_CAPE"].obs               # 'NA' in the file, not a number
    assert max(p.obs) == dt.date(2023, 9, 1)                                # the source stops here
    assert all(x.revising and x.freq == "M" for x in s.values())


def test_shiller_header_move_raises():
    rows = json.loads((FX / "shiller-data-rows.json").read_text())
    rows[7][4] = "Prices"
    with pytest.raises(net.NetError):
        academic.parse_shiller(rows)
    with pytest.raises(net.NetError):
        academic.parse_shiller([["nothing"]])


def _zip(name, wanted):
    return academic.parse_french((FX / name).read_bytes(), wanted)


def test_french_three_factors_monthly():
    s = {x.code: x for x in _zip("F-F_Research_Data_Factors_CSV.zip", [(None, "FF3", "Fama-French 3 factors", "M")])}
    assert set(s) == {"FF3_MKT_RF", "FF3_SMB", "FF3_HML", "FF3_RF"}
    assert s["FF3_MKT_RF"].obs[dt.date(1926, 7, 1)] == 2.89
    assert s["FF3_SMB"].obs[dt.date(1926, 7, 1)] == -2.42
    assert min(s["FF3_RF"].obs) == dt.date(1926, 7, 1)
    # the "Annual Factors" table (4-digit dates) is not mixed into the monthly series
    assert all(d.day == 1 for d in s["FF3_MKT_RF"].obs)
    assert s["FF3_MKT_RF"].revising and s["FF3_MKT_RF"].unit == "pct"


def test_french_daily_is_dated_by_day():
    s = {x.code: x for x in _zip("F-F_Research_Data_Factors_daily_CSV.zip", [(None, "FF3D", "x", "D")])}
    assert s["FF3D_MKT_RF"].obs[dt.date(1926, 7, 1)] == 0.09
    assert s["FF3D_MKT_RF"].freq == "D"


def test_french_five_factors_and_momentum():
    f5 = {x.code for x in _zip("F-F_Research_Data_5_Factors_2x3_CSV.zip", [(None, "FF5", "x", "M")])}
    assert f5 == {"FF5_MKT_RF", "FF5_SMB", "FF5_HML", "FF5_RMW", "FF5_CMA", "FF5_RF"}
    mom = _zip("F-F_Momentum_Factor_CSV.zip", [(None, "FFMOM", "x", "M")])
    assert len(mom) == 1 and mom[0].code.startswith("FFMOM_") and min(mom[0].obs).year == 1927


def test_french_industry_tables_are_found_by_title_and_weighting_is_kept_apart():
    wanted = [("Average Value Weighted Returns -- Monthly", "IND12_VW", "x", "M"),
              ("Average Equal Weighted Returns -- Monthly", "IND12_EW", "x", "M")]
    s = {x.code: x for x in _zip("12_Industry_Portfolios_CSV.zip", wanted)}
    assert len(s) == 24
    assert s["IND12_VW_NODUR"].obs[dt.date(1926, 7, 1)] == 1.44          # row "192607, 1.44, 15.58, 3.67 ..."
    assert s["IND12_VW_DURBL"].obs[dt.date(1926, 7, 1)] == 15.58
    assert s["IND12_EW_NODUR"].obs[dt.date(1926, 7, 1)] != s["IND12_VW_NODUR"].obs[dt.date(1926, 7, 1)]


def test_french_missing_values_are_skipped_not_stored():
    text = ("hdr\n\n  Average Value Weighted Returns -- Monthly\n,A,B\n"
            "192607,   1.00, -99.99\n192608, -999,   2.00\n\n")
    t = academic.tables(text)
    s = {x.code: x for x in academic.to_series(t[0], "X", "x", "M")}
    assert s["X_A"].obs == {dt.date(1926, 7, 1): 1.0}
    assert s["X_B"].obs == {dt.date(1926, 8, 1): 2.0}


def test_french_missing_table_or_changed_file_raises():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "nothing here\n")
    with pytest.raises(net.NetError):
        academic.parse_french(buf.getvalue(), [(None, "FF3", "x", "M")])
    with pytest.raises(net.NetError):
        _zip("F-F_Momentum_Factor_CSV.zip", [("Average Value Weighted Returns -- Monthly", "X", "x", "M")])
