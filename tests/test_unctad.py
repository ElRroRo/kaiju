"""UNCTADstat maritime adapter, against rows cut from the REAL bulk files (tests/fixtures/unctad).

Each CSV keeps every row of a couple of economies or ports; the .7z is the real
download of the smallest report. Expected values were read off the raw files with
grep. Pure ASCII by project convention.
"""

import datetime as dt
import pathlib
import shutil

import pytest

from kaiju import net
from kaiju.adapters import unctad

FX = pathlib.Path(__file__).parent / "fixtures" / "unctad"


def _t(name):
    return (FX / name).read_text(encoding="utf-8")


def test_quarter_codes_are_padded_and_start_the_quarter():
    assert unctad.quarter_date("2026Q03") == dt.date(2026, 7, 1)
    assert unctad.quarter_date("2006Q01") == dt.date(2006, 1, 1)
    with pytest.raises(net.NetError):
        unctad.quarter_date("2026-Q3")


def test_lsci_economies():
    s = {x.code: x for x in unctad.parse_lsci(_t("US_LSCI.csv"))}
    assert set(s) == {"LSCI_156", "LSCI_012"}
    assert s["LSCI_156"].obs[dt.date(2026, 7, 1)] == pytest.approx(1341.96696)
    assert s["LSCI_012"].obs[dt.date(2006, 1, 1)] == pytest.approx(59.70204)
    assert s["LSCI_156"].revising and s["LSCI_156"].freq == "Q"


def test_plsci_keeps_only_big_ports():
    s = {x.code: x for x in unctad.parse_plsci(_t("US_PLSCI.csv"))}
    assert set(s) == {"PLSCI_CNSHA"}                    # Hodeidah (index ~25) is below the 100 cut
    assert s["PLSCI_CNSHA"].obs[dt.date(2026, 7, 1)] == pytest.approx(2439.09231)
    assert {x.code for x in unctad.parse_plsci(_t("US_PLSCI.csv"), min_index=10)} == {"PLSCI_CNSHA", "PLSCI_YEHOD"}


def test_seaborne_groups_get_every_cargo_countries_only_the_total():
    s = {x.code: x for x in unctad.parse_seaborne(_t("US_SeaborneTrade.csv"))}
    world = [c for c in s if c.startswith("SEABORNE_0000_")]
    assert len(world) == 9
    assert [c for c in s if c.startswith("SEABORNE_156_")] == ["SEABORNE_156_30"]
    assert s["SEABORNE_156_30"].obs[dt.date(2024, 1, 1)] == pytest.approx(3704201.453)
    assert s["SEABORNE_0000_11"].obs[dt.date(2024, 1, 1)] == pytest.approx(2042568.342)


def test_container_throughput_world_and_countries():
    s = {x.code: x for x in unctad.parse_container(_t("US_ContPortThroughput.csv"))}
    assert set(s) == {"CONTPORT_0000", "CONTPORT_156", "CONTPORT_5100"}
    assert s["CONTPORT_0000"].obs[dt.date(2024, 1, 1)] == 920300805
    assert s["CONTPORT_0000"].obs[dt.date(2010, 1, 1)] == 545520944
    assert s["CONTPORT_0000"].freq == "A"


def test_changed_columns_raise():
    with pytest.raises(net.NetError):
        unctad.parse_container("Year,Economy\n2024,0000\n")
    with pytest.raises(net.NetError):
        unctad.parse_lsci(_t("US_SeaborneTrade.csv"))


@pytest.mark.skipif(not any(shutil.which(e) for e in ("7z", "7zz", "7za")), reason="no 7z command")
def test_real_7z_download_is_extracted():
    data = (FX / "US_ContPortThroughput.csv.7z").read_bytes()
    csv_bytes = unctad.extract_7z(data, "US_ContPortThroughput.csv")
    s = {x.code: x for x in unctad.parse_container(csv_bytes.decode("utf-8-sig"))}
    assert s["CONTPORT_0000"].obs[dt.date(2024, 1, 1)] == 920300805
    assert len(s) == 202                                  # all of the real report, none cut
    with pytest.raises(net.NetError):
        unctad.extract_7z(data, "nope.csv")


def test_missing_extractor_is_a_loud_error(monkeypatch):
    monkeypatch.setattr(unctad.shutil, "which", lambda e: None)
    import sys
    monkeypatch.setitem(sys.modules, "py7zr", None)       # import py7zr -> ImportError
    with pytest.raises(net.NetError) as ei:
        unctad.extract_7z(b"7z\xbc\xaf'\x1c", "x.csv")
    assert "p7zip" in str(ei.value)


def test_with_neither_unpacker_the_error_says_what_to_install(monkeypatch):
    import shutil
    import sys
    from kaiju import net
    from kaiju.adapters import unctad
    monkeypatch.setitem(sys.modules, "py7zr", None)            # import py7zr raises ImportError
    monkeypatch.setattr(shutil, "which", lambda name: None)
    import pytest
    with pytest.raises(net.NetError, match="7z"):
        unctad.extract_7z(b"7z-bytes-not-read", "US_X.csv")
