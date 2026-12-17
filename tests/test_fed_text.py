"""Fed text adapter: release dates, never early.

Fixtures are real Board pages fetched 2026-11-03. Pure ASCII by project convention.
"""

import datetime as dt
import pathlib

import pytest

from kaiju import textstore
from kaiju.textsources import fed

FIX = pathlib.Path(__file__).parent / "fixtures" / "fed"
UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_minutes_carry_the_release_date_not_the_meeting_date():
    cal = fed.fomc_calendar((FIX / "fomccalendars.html").read_text())
    m = {e["key_date"]: e for e in cal if e["kind"] == "fomc_minutes"}
    oct25 = m[dt.date(2025, 10, 29)]
    assert oct25["release_date"] == dt.date(2025, 11, 19)
    assert fed.published_at(oct25, "") == dt.datetime(2025, 11, 20, 4, 59, 59, tzinfo=UTC)   # end of day ET


def test_statement_time_from_the_page():
    cal = fed.fomc_calendar((FIX / "fomccalendars.html").read_text())
    st = next(e for e in cal if e["kind"] == "fomc_statement" and e["key_date"] == dt.date(2025, 10, 29))
    when = fed.published_at(st, (FIX / "monetary20251029a.htm").read_text())
    assert when == dt.datetime(2025, 10, 29, 18, 0, tzinfo=UTC)                              # 2:00 p.m. EDT


def test_beige_book_has_thirteen_parts_per_edition():
    bb = fed.beige_book_index((FIX / "beige-book-default.htm").read_text())
    eds = {e["edition"] for e in bb}
    assert "202510" in eds and sum(1 for e in bb if e["edition"] == "202510") == 13
    assert any(e["url"].endswith("beigebook202510-st-louis.htm") for e in bb)


def test_speeches_feed_has_exact_times():
    items = fed.speeches_feed((FIX / "speeches.xml").read_text(encoding="utf-8-sig"))
    assert items and all(i["published_at"].tzinfo is not None for i in items)
    assert items[0]["url"].startswith("https://www.federalreserve.gov/newsevents/speech/")


def test_doc_row_and_rewind():
    cal = fed.fomc_calendar((FIX / "fomccalendars.html").read_text())
    st = next(e for e in cal if e["kind"] == "fomc_statement" and e["key_date"] == dt.date(2025, 10, 29))
    row = fed.doc_row(st, (FIX / "monetary20251029a.htm").read_text())
    textstore.append("documents", [row])
    assert textstore.summary("2025-10-29T17:59:59Z")["docs"] == 0
    assert textstore.summary("2025-10-29T18:00:00Z")["docs"] == 1
    import gzip
    cached = gzip.open(pathlib.Path(textstore.root()) / "cache" / "fed" / "monetary20251029a.txt.gz", "rt").read()
    assert row["entity_ids"] == ["inst:us-fed"] and "federal funds" in cached


def test_beige_book_date_comes_from_the_article_body():
    page = (FIX / "beigebook202607-boston.htm").read_text()
    when = fed.published_at({"kind": "beige_book", "url": "x"}, page)
    assert when is not None and when.date() >= dt.date(2026, 7, 15)


def test_titles_come_from_the_page_title_without_a_byte_order_mark():
    cal = fed.fomc_calendar((FIX / "fomccalendars.html").read_text())
    st = next(e for e in cal if e["kind"] == "fomc_statement" and e["key_date"] == dt.date(2025, 10, 29))
    row = fed.doc_row(st, "﻿" + (FIX / "monetary20251029a.htm").read_text())
    assert row["title"] and "﻿" not in row["title"] and "FOMC" in row["title"]


# ---- history (backfill): real fomchistoricalYYYY pages saved 2026-11-04 ----

def _hist(year):
    import gzip
    return fed.historical_entries(gzip.open(FIX / ("fomchistorical%d.htm.gz" % year), "rt").read())


def test_history_reads_every_url_scheme_with_stable_ids():
    import collections
    for year, kinds in [(2001, {"fomc_statement", "fomc_minutes", "beige_book"}),
                        (2008, {"fomc_statement", "fomc_minutes", "beige_book"}),
                        (2011, {"fomc_statement", "fomc_minutes", "beige_book"}),
                        (2020, {"fomc_statement", "fomc_minutes", "beige_book"})]:
        es = _hist(year)
        assert kinds <= {e["kind"] for e in es}, year
        slugs = [fed.slug_for(e["url"]) for e in es]
        assert len(slugs) == len(set(slugs)) and "default" not in slugs and "" not in slugs, year
    assert fed.slug_for("https://www.federalreserve.gov/fomc/minutes/20010320.htm") == "fomcminutes20010320"
    assert fed.slug_for("https://www.federalreserve.gov/fomc/beigebook/2008/20080903/default.htm") == "beigebook20080903"
    assert fed.slug_for("https://www.federalreserve.gov/boarddocs/press/general/2001/20010103/") == "press-general-20010103"
    assert fed.slug_for("https://www.federalreserve.gov/newsevents/press/monetary/20080916a.htm") == "monetary20080916a"
    # Today's slugs are unchanged.
    assert fed.slug_for("https://www.federalreserve.gov/monetarypolicy/fomcminutes20251029.htm") == "fomcminutes20251029"


def test_minutes_release_dates_err_late():
    m01 = {e["key_date"]: e for e in _hist(2001) if e["kind"] == "fomc_minutes"}
    # Where the page prints "Released <date>" beside the minutes link, that date is used.
    printed = [e for e in m01.values() if e["release_basis"] == "page"]
    assert printed and all(e["release_date"] > e["key_date"] for e in printed)
    ruled = [e for e in m01.values() if e["release_basis"] == "rule:after_next_meeting"]
    assert ruled and all(e["release_date"] > e["key_date"] for e in ruled)
    m08 = [e for e in _hist(2008) if e["kind"] == "fomc_minutes"]
    assert all(e["release_date"] - e["key_date"] == dt.timedelta(days=21) for e in m08
               if e["release_basis"] == "rule:3_weeks")


def test_beige_book_editions_carry_their_release_day():
    bb08 = [e for e in _hist(2008) if e["kind"] == "beige_book"]
    sep = next(e for e in bb08 if e["edition"] == "200809")
    assert sep["published_at"] == fed.end_of_day(dt.date(2008, 9, 3))
    bb20 = [e for e in _hist(2020) if e["kind"] == "beige_book"]
    mar = next(e for e in bb20 if e["edition"] == "202003")
    assert mar["published_at"] == fed.end_of_day(dt.date(2020, 3, 4))


def test_history_ingest_keeps_the_range_and_skips_known(tmp_path, monkeypatch):
    import gzip
    pages = {"/monetarypolicy/fomchistorical2008.htm": gzip.open(FIX / "fomchistorical2008.htm.gz", "rt").read()}
    page = "<html><title>Federal Reserve Board - X</title><body><div id=\"article\">September 16, 2008 text</div></body></html>"
    fetched = []
    def fake(u):
        fetched.append(u)
        return pages.get(u, page)
    res = fed.ingest_history(dt.date(2008, 9, 1), dt.date(2008, 9, 30), fetch=fake, log=lambda *a: None)
    kinds = res["by_kind"]
    assert kinds.get("fomc_statement", 0) >= 1 and kinds.get("beige_book", 0) == 1, res
    con = textstore.view()
    days = [r[0] for r in con.execute("SELECT published_at FROM docs").fetchall()]
    assert all(dt.datetime(2008, 9, 1, tzinfo=dt.timezone.utc) <= d <= dt.datetime(2008, 10, 1, 5, tzinfo=dt.timezone.utc)
               for d in days)
    known = {r[0] for r in con.execute("SELECT doc_id FROM docs").fetchall()}
    res2 = fed.ingest_history(dt.date(2008, 9, 1), dt.date(2008, 9, 30), known=known, fetch=fake, log=lambda *a: None)
    assert res2["new"] == 0
