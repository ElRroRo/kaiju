"""SEC 13F data-set adapter against trimmed REAL SUBMISSION.tsv / SUMMARYPAGE.tsv (25 13F-HR filings plus
amendments and notices from the 2013q2 and 2023q1 files). Expected sums were computed outside Python with awk.
Pure ASCII by project convention.
"""

import datetime as dt
import io
import pathlib
import zipfile

import pytest

from kaiju import net
from kaiju.adapters import sec_13f as f13

FX = pathlib.Path(__file__).parent / "fixtures" / "sec_13f"


def make_zip(tag, drop=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in ("SUBMISSION", "SUMMARYPAGE"):
            if name not in drop:
                z.writestr(name + ".tsv", (FX / ("%s_%s.tsv" % (tag, name))).read_text())
    return buf.getvalue()


def test_2013_filings_are_aggregated_by_filing_day_and_converted_from_thousands():
    got = f13.parse_zip(make_zip("2013q2"))
    assert len(got) == 25                                         # the amendments and notices are not counted
    s = {x.code: x for x in f13.to_series(got)}
    assert s["SEC_13F_FILINGS"].obs[dt.date(2013, 5, 29)] == 6.0
    assert s["SEC_13F_POSITIONS"].obs[dt.date(2013, 5, 29)] == 1017.0
    assert s["SEC_13F_REPORTED_VALUE"].obs[dt.date(2013, 5, 29)] == 1501043 * 1000.0      # awk: 1,501,043 thousands
    assert sum(s["SEC_13F_FILINGS"].obs.values()) == 25


def test_2023_filings_are_already_in_dollars():
    s = {x.code: x for x in f13.to_series(f13.parse_zip(make_zip("2023q1")))}
    assert s["SEC_13F_FILINGS"].obs == {dt.date(2023, 1, 31): 25.0}
    assert s["SEC_13F_POSITIONS"].obs[dt.date(2023, 1, 31)] == 71529.0
    assert s["SEC_13F_REPORTED_VALUE"].obs[dt.date(2023, 1, 31)] == 28317014331.0        # awk
    assert not s["SEC_13F_FILINGS"].revising


def test_missing_member_or_moved_columns_or_no_hr_rows_raise():
    with pytest.raises(net.NetError):
        f13.parse_zip(make_zip("2013q2", drop=("SUMMARYPAGE",)))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SUBMISSION.tsv", "ACCESSION_NUMBER\tWHEN\n1\t2\n")
        z.writestr("SUMMARYPAGE.tsv", "x\n")
    with pytest.raises(net.NetError):
        f13.parse_zip(buf.getvalue())
    sub = (FX / "2013q2_SUBMISSION.tsv").read_text().replace("\t13F-HR\t", "\t13F-NT\t")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SUBMISSION.tsv", sub)
        z.writestr("SUMMARYPAGE.tsv", (FX / "2013q2_SUMMARYPAGE.tsv").read_text())
    with pytest.raises(net.NetError):
        f13.parse_zip(buf.getvalue())


def test_unreadable_totals_beyond_one_percent_raise():
    summ = (FX / "2013q2_SUMMARYPAGE.tsv").read_text().splitlines()
    bad = [summ[0]] + [l.rsplit("\t", 2)[0] + "\tabc\t" + l.rsplit("\t", 1)[1] if i % 2 else l for i, l in enumerate(summ[1:])]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SUBMISSION.tsv", (FX / "2013q2_SUBMISSION.tsv").read_text())
        z.writestr("SUMMARYPAGE.tsv", "\n".join(bad) + "\n")
    with pytest.raises(net.NetError):
        f13.parse_zip(buf.getvalue())


def test_dates_and_page_listing():
    assert f13.sec_date("31-MAY-2013") == dt.date(2013, 5, 31)
    with pytest.raises(ValueError):
        f13.sec_date("2013-05-31")
    html = ('<a href="/files/datastandardsinnovation/data/form-13f-data-sets/01jun2026-31aug2026_form13f.zip">x</a>'
            '<a href="/files/structureddata/data/form-13f-data-sets/2013q2_form13f.zip">x</a>'
            '<a href="/files/structureddata/data/form-13f-data-sets/01jan2024-29feb2024_form13f.zip">x</a>'
            '<a href="/files/structureddata/data/form-13f-data-sets/2023q4_form13f.zip">x</a>')
    got = f13.list_files(html)
    assert [u.rsplit("/", 1)[1][:8] for _, u in got] == ["2013q2_f", "2023q4_f", "01jan202", "01jun202"]
    with pytest.raises(net.NetError):
        f13.list_files("<html></html>")
    with pytest.raises(net.NetError):
        f13.list_files('<a href="/x/weird_form13f.zip">')
