"""Bank of Canada feeds (cb-text). Fixtures are real RSS 1.0 pages saved 2026-11-04, trimmed to a few items:
speeches page 100 (April 2012), press-releases page 30 (Oct-Dec 2015), mpr page 1 (2026).

Pure ASCII by project convention.
"""

import datetime as dt
import pathlib

import pytest

from kaiju import textstore
from kaiju.textsources import boc

FX = pathlib.Path(__file__).parent / "fixtures" / "boc_text"
SPEECHES = (FX / "speeches_p100.xml").read_text(encoding="utf-8")
PRESS = (FX / "press-releases_p30.xml").read_text(encoding="utf-8")
MPR = (FX / "mpr_p1.xml").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_feed_parses_items_and_ignores_the_channel_date():
    items = boc.parse_feed(PRESS)
    assert len(items) == 6 and items[0]["stamp"].startswith("2015-12-04")
    with pytest.raises(ValueError):
        boc.parse_feed("<html>Access denied</html>")


def test_only_rate_announcements_are_kept_from_the_press_release_feed():
    docs, ms, skipped = boc.rows_for(boc.parse_feed(PRESS), "press-releases")
    assert len(docs) == 2 and skipped == 4
    assert {d["meta"]["description"][:35] for d in docs} == {"The Bank of Canada today announced "}
    assert all(m["event_type"] == "policy_rate_decision" for m in ms)
    assert boc.is_rate_announcement("Bank of Canada Publishes 2016 Schedule for Policy Interest Rate Announcements", "x") is False
    assert boc.is_rate_announcement("anything", "https://www.bankofcanada.ca/2013/05/fad-press-release-2013-05-29/") is True


def test_feed_clock_is_read_as_ottawa_local_time_not_utc():
    # the 2015-12-02 fixed announcement date release is made at 10:00 Ottawa; the feed stamps it 10:00:13+00:00
    docs, _, _ = boc.rows_for(boc.parse_feed(PRESS), "press-releases")
    d = next(x for x in docs if x["meta"]["feed_stamp"].startswith("2015-12-02"))
    assert d["published_at"] == dt.datetime(2015, 12, 2, 15, 0, 13, tzinfo=dt.timezone.utc)      # EST = UTC-5
    assert d["meta"]["time_basis"] == "feed_local_clock"


def test_a_midnight_stamp_is_a_date_only_and_becomes_end_of_day_ottawa():
    when, basis = boc.local_to_utc("1995-03-30T00:00:33+00:00")
    assert basis == "end_of_day_ottawa" and when == dt.datetime(1995, 3, 31, 4, 59, 59, tzinfo=dt.timezone.utc)


def test_speeches_skip_recordings_and_store_link_not_text():
    items = boc.parse_feed(SPEECHES)
    assert len(items) == 4
    boc.ingest(items, "speeches")
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='boc_text'").fetchone()[0] == 2     # Audio + Video dropped
    assert con.execute("SELECT count(*) FROM docs WHERE raw_kept").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM mentions WHERE event_type='central_bank_speech'").fetchone()[0] == 2


def test_history_pages_newest_first_and_stops_at_the_start_date():
    pages = {1: PRESS}

    def fetch(url):
        page = int(url.rsplit("=", 1)[1])
        return pages[page]                       # a second request would KeyError: paging must stop on page 1

    res = boc.history(dt.date(2015, 12, 1), dt.date(2015, 12, 31), fetch=fetch, feeds=("press-releases",))
    # the page ends 2015-10-12 < start, so paging stops; only 12-02 is a rate announcement in range
    assert res["by_feed"] == {"press-releases": 1} and res["skipped_press_releases"] == 1   # the 12-04 student competition
    known = {boc.doc_id("https://www.bankofcanada.ca/2015/12/fad-press-release-2015-12-02/")}
    assert boc.history(dt.date(2015, 12, 1), dt.date(2015, 12, 31), known=known, fetch=fetch,
                       feeds=("press-releases",))["new"] == 0


def test_daily_job_takes_mpr_and_reports_a_broken_feed():
    def fetch(url):
        if "/mpr/" in url:
            return MPR
        if "/press-releases/" in url:
            return PRESS
        return "<html>blocked</html>"

    status, info = boc.job_boc_text(dt.date(2026, 11, 4), set(), fetch=fetch)
    assert status == "partial" and info["errors"] == 2          # speeches and summary-of-deliberations "blocked"
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE kind='monetary_policy_report'").fetchone()[0] == 3
