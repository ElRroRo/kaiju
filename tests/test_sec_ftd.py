"""SEC fails-to-deliver adapter against trimmed REAL files (first 200 rows plus every unpriced row of
cnsfails202406b; the first 149 rows of the 2008-09 monthly file). Expected sums were computed outside Python
with awk over the fixtures. Pure ASCII by project convention.
"""

import datetime as dt
import io
import pathlib
import zipfile

import pytest

from kaiju import net
from kaiju.adapters import sec_ftd as ftd

FX = pathlib.Path(__file__).parent / "fixtures" / "sec_ftd"
NEW = (FX / "cnsfails202406b_trim.txt").read_text()
OLD = (FX / "cnsp_200809_trim.txt").read_bytes().decode("latin-1")


def test_real_fixture_sums_match_awk():
    d = ftd.parse_text(NEW)
    a = d[dt.date(2024, 6, 17)]
    assert (a["shares"], a["symbols"], a["unpriced"]) == (24725063, 255, 58)
    assert a["value"] == pytest.approx(22512330.16, abs=0.01)
    assert d[dt.date(2024, 6, 18)] == {"shares": 8160929, "value": 0.0, "symbols": 56, "unpriced": 56}


def test_crlf_monthly_file_parses_the_same_way():
    d = ftd.parse_text(OLD)
    assert list(d) == [dt.date(2008, 9, 2)]
    a = d[dt.date(2008, 9, 2)]
    assert (a["shares"], a["symbols"], a["unpriced"]) == (32092873, 149, 11)
    assert a["value"] == pytest.approx(264408479.59, abs=0.01)


def test_trailer_must_match_and_a_changed_layout_raises():
    ok = ftd.HEADER + "\n20240617|A|AAA|10|X|2.5\n20240617|B|BBB|20|Y|.\nTrailer record count 2\nTrailer total quantity of shares 30\n"
    assert ftd.parse_text(ok)[dt.date(2024, 6, 17)]["shares"] == 30
    with pytest.raises(net.NetError):
        ftd.parse_text(ok.replace("count 2", "count 3"))
    with pytest.raises(net.NetError):
        ftd.parse_text(ok.replace("shares 30", "shares 31"))
    with pytest.raises(net.NetError):
        ftd.parse_text("SETTLEMENT|CUSIP\n")
    with pytest.raises(net.NetError):
        ftd.parse_text(ftd.HEADER + "\n")
    with pytest.raises(net.NetError):
        ftd.parse_text(ftd.HEADER + "\n20240617|A|AAA|ten|X|2.5\n")


def test_zip_with_several_members_and_empty_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("cnsfails202406b", NEW)
        z.writestr("cnsp_sec_fails_200809.txt", OLD)
    d = ftd.parse_zip(buf.getvalue())
    assert dt.date(2024, 6, 17) in d and dt.date(2008, 9, 2) in d
    with pytest.raises(net.NetError):
        ftd.parse_zip(_empty_zip())


def _empty_zip():
    buf = io.BytesIO()
    zipfile.ZipFile(buf, "w").close()
    return buf.getvalue()


def test_vintages_follow_the_sec_schedule():
    assert ftd.vintage_for("h", "202406a", dt.date(2024, 6, 10)) == dt.date(2024, 6, 30)
    assert ftd.vintage_for("h", "202406b", dt.date(2024, 6, 17)) == dt.date(2024, 7, 15)
    assert ftd.vintage_for("h", "202412b", dt.date(2024, 12, 20)) == dt.date(2025, 1, 15)
    assert ftd.vintage_for("q", "20083", dt.date(2008, 9, 2)) == dt.date(2008, 11, 29)    # quarter end + 60 days


def test_series_carry_vintages_not_observations_and_a_repeated_day_keeps_the_first_file():
    s = {x.code: x for x in ftd.to_series([("h", "202406b", ftd.parse_text(NEW)), ("h", "202407a", ftd.parse_text(NEW))])}
    assert set(s) == {"SEC_FTD_SHARES", "SEC_FTD_VALUE_USD", "SEC_FTD_SYMBOLS", "SEC_FTD_UNPRICED"}
    sh = s["SEC_FTD_SHARES"]
    assert sh.obs == {} and not sh.revising and len(sh.vintages) == 9
    ref, vint, val = sh.vintages[0]
    assert (ref, vint, val) == (dt.date(2024, 6, 17), dt.date(2024, 7, 15), 24725063.0)


def test_page_listing_orders_quarterly_before_half_month_and_raises_on_an_empty_page():
    html = ('<a href="/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails200907a.zip">x</a>'
            '<a href="/files/data/frequently-requested-foia-document-fails-deliver-data/cnsp_sec_fails_2009q2.zip">x</a>'
            '<a href="/files/data/fails-deliver-data/cnsfails202406b.zip">x</a>'
            '<a href="/files/data/frequently-requested-foia-document-fails-deliver-data/cnsp_sec_fails_2004q1.zip">x</a>')
    got = ftd.list_files(html)
    assert [(k, key) for k, key, _ in got] == [("q", "20041"), ("q", "20092"), ("h", "200907a"), ("h", "202406b")]
    assert got[0][2].startswith("https://www.sec.gov/files/data/")
    with pytest.raises(net.NetError):
        ftd.list_files("<html>nothing</html>")


def test_a_description_holding_the_separator_is_read_not_refused():
    # Real row from cnsp_sec_fails_200409.txt (found on the live backfill 2026-11-05).
    from kaiju.adapters import sec_ftd
    text = sec_ftd.HEADER + "\n20040901|059361105|BFUN|84455|BAM| ENTMT INC|.\n"
    days = sec_ftd.parse_text(text)
    import datetime as _d
    assert days[_d.date(2004, 9, 1)]["shares"] == 84455


def test_a_dos_end_of_file_byte_is_not_a_row():
    # cnsp_sec_fails_200708.txt ends with '\x1a' on its own line (live backfill 2026-11-05).
    from kaiju.adapters import sec_ftd
    import datetime as _d
    text = sec_ftd.HEADER + "\n20070801|059361105|BFUN|100|X INC|1.00\n\x1a\n"
    assert sec_ftd.parse_text(text)[_d.date(2007, 8, 1)]["shares"] == 100
