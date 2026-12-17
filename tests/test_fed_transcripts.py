"""FOMC transcripts (cb-text): the listing and the PDF's Last-Modified as the release time.
Fixtures: the real fomchistoricalYYYY pages saved 2026-11-04 (tests/fixtures/fed). The Last-Modified strings are the
values the Board's server returned for those PDFs on 2026-11-04.

Pure ASCII by project convention.
"""

import datetime as dt
import gzip
import pathlib

import pytest

from kaiju import eventbuild, textstore
from kaiju.textsources import fed

FIX = pathlib.Path(__file__).parent / "fixtures" / "fed"

LAST_MODIFIED = {2001: "Fri, 02 Aug 2013 23:31:55 GMT", 2008: "Fri, 21 Mar 2014 13:58:50 GMT",
                 2011: "Thu, 12 Jan 2017 14:59:06 GMT", 2020: "Fri, 16 Jan 2026 15:00:15 GMT"}


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def page(year):
    return gzip.open(FIX / ("fomchistorical%d.htm.gz" % year), "rt").read()


def fetch(path):
    return page(int(path.rsplit("fomchistorical", 1)[1][:4]))


def head(url):
    return LAST_MODIFIED[int(url.rsplit("FOMC", 1)[1][:4])]


def test_the_2008_page_lists_meetings_and_conference_calls():
    es = fed.transcript_entries(page(2008), 2008)
    assert len(es) == 14
    assert sum(1 for e in es if e["transcript_of"] == "confcall") == 6
    e = next(e for e in es if e["key_date"] == dt.date(2008, 9, 16))
    assert e["url"] == "https://www.federalreserve.gov/monetarypolicy/files/FOMC20080916meeting.pdf"


def test_published_at_is_the_pdfs_last_modified_not_five_years_after_the_meeting():
    e = next(e for e in fed.transcript_entries(page(2008), 2008) if e["key_date"] == dt.date(2008, 9, 16))
    row = fed.transcript_row(e, LAST_MODIFIED[2008])
    assert row["published_at"] == dt.datetime(2014, 3, 21, 13, 58, 50, tzinfo=dt.timezone.utc)
    assert row["published_at"].date() > dt.date(2013, 9, 16)       # five years later would have been early
    assert row["doc_id"] == "fed:FOMC20080916meeting" and row["raw_kept"] is False
    assert row["meta"]["release_basis"] == "http_last_modified" and row["meta"]["text_kept"] is False


def test_a_missing_last_modified_raises():
    e = fed.transcript_entries(page(2011), 2011)[0]
    with pytest.raises(ValueError):
        fed.transcript_row(e, None)


def test_ingest_selects_by_release_day_and_skips_known():
    res = fed.ingest_transcripts(dt.date(2014, 1, 1), dt.date(2014, 12, 31), fetch=fetch, head=head, years=[2001, 2008, 2011])
    assert res["listed"] == 8 + 14 + 10 and res["new"] == 14 and res["errors"] == 0
    assert res["first"].date() == res["last"].date() == dt.date(2014, 3, 21)
    again = fed.ingest_transcripts(dt.date(2014, 1, 1), dt.date(2014, 12, 31), fetch=fetch, head=head,
                                   years=[2008], known={"fed:FOMC20080916meeting"})
    assert again["new"] == 13


def test_a_failed_head_is_counted_not_swallowed():
    def bad(url):
        raise RuntimeError("boom")
    res = fed.ingest_transcripts(dt.date(2014, 1, 1), dt.date(2014, 12, 31), fetch=fetch, head=bad, years=[2008],
                                 log=lambda *a: None)
    assert res["errors"] == 14 and res["new"] == 0


def test_rewind_does_not_see_a_transcript_before_it_was_released():
    fed.ingest_transcripts(dt.date(2014, 1, 1), dt.date(2014, 12, 31), fetch=fetch, head=head, years=[2008])
    assert textstore.summary("2014-03-21T13:00:00Z")["docs"] == 0
    assert textstore.summary("2014-03-21T14:00:00Z")["docs"] == 14


def test_event_build_attaches_a_transcript_to_its_fomc_meeting():
    fed.ingest_transcripts(dt.date(2014, 1, 1), dt.date(2014, 12, 31), fetch=fetch, head=head, years=[2008])
    eventbuild.build()
    con = textstore.view()
    n = con.execute("SELECT count(*) FROM events WHERE event_id = 'E:fomc:2008-09-16'").fetchone()[0]
    assert n == 1


def test_daily_job_stores_transcripts_dated_on_or_before_the_day():
    # day.year - 6 = 2008 and - 5 = 2009; the 2009 page is not in the fixtures, so its failure is reported
    status, info = fed.job_fed_transcripts(dt.date(2014, 3, 21), set(), fetch=fetch, head=head)
    assert status == "partial" and info["new"] == 14 and info["errors"] == 1
    assert info["first_errors"][0].startswith("page 2009")
    # the day before the batch: nothing is due yet
    assert fed.job_fed_transcripts(dt.date(2014, 3, 20), set(), fetch=fetch, head=head)[1]["new"] == 0
