"""EDGAR 8-K adapter: whole filings, real times, rule mentions.

Fixture: the real header and 8-K body of AAR Corp 0001104659-25-090368, plus a
synthetic EX-99.1 to prove exhibits are read. Pure ASCII by project convention.
"""

import datetime as dt
import gzip
import pathlib

import pytest

from kaiju import spine, textstore
from kaiju.textsources import edgar

FIX = (pathlib.Path(__file__).parent / "fixtures" / "edgar" / "0001104659-25-090368-trim.txt").read_text()


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_acceptance_time_is_new_york_time_converted_to_utc():
    sub = edgar.parse_submission(FIX)
    # data.sec.gov says 2025-09-16T18:47:37Z for this accession.
    assert sub["published_at"] == dt.datetime(2025, 9, 16, 18, 47, 37, tzinfo=dt.timezone.utc)
    assert sub["cik"] == "1750" and sub["sic"] == "3720" and sub["form"] == "8-K"


def test_items_map_to_codes():
    assert edgar.parse_submission(FIX)["items"] == ["5.07", "9.01"]


def test_exhibits_are_read_with_the_body_untruncated():
    sub = edgar.parse_submission(FIX)
    text = edgar.filing_text(sub)
    assert "=== EX-99.1" in text and "approved the plan" in text and "&amp;" not in text
    assert "Submission of Matters to a Vote" in text


def test_ingest_writes_document_rule_mentions_and_cache():
    ix = spine.Index([spine.company_from_submissions({"cik": "1750", "name": "AAR CORP", "sic": "3720",
                                                      "stateOfIncorporation": "DE"})])
    doc = edgar.ingest_submission(FIX, index=ix)
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs").fetchone()[0] == 1
    rows = con.execute("SELECT event_type, entity_id, modality FROM mentions").fetchall()
    assert rows == [("shareholder_vote", "cik:1750", "announced")]          # 9.01 is not a happening
    assert doc["entity_ids"] == ["cik:1750"]
    cache = pathlib.Path(textstore.root()) / "cache" / "sec" / "000110465925090368.txt.gz"
    assert "approved the plan" in gzip.open(cache, "rt").read()
    # A rewind to before acceptance sees nothing.
    assert textstore.summary("2025-09-16T18:47:36Z")["docs"] == 0


def test_rejects_non_8k_and_garbage():
    with pytest.raises(ValueError):
        edgar.parse_submission("<html>not edgar</html>")
    with pytest.raises(ValueError):
        edgar.ingest_submission(FIX.replace("CONFORMED SUBMISSION TYPE:\t8-K", "CONFORMED SUBMISSION TYPE:\t10-K"))


def test_daily_index_url():
    assert edgar.daily_index_url(dt.date(2025, 10, 29)).endswith("/2025/QTR4/form.20251029.idx")


def test_cover_page_and_signatures_are_stripped():
    sub = edgar.parse_submission(FIX)
    text = edgar.filing_text(sub)
    body = text.split("=== EX-99.1")[0]
    assert "emerging growth company" not in body.lower() and "check mark" not in body.lower()
    assert "Item 5.07" in body and "annual meeting" in body.lower()
    assert len(edgar.filing_text(sub, strip=False)) > len(text)


def test_form_index_lines_with_trailing_spaces_parse():
    # SEC pads each line; found live on the 2026-11-03 index (0 of ~300 parsed).
    text = ("Form Type   Company Name   CIK   Date Filed  File Name\n" + "-" * 40 + "\n"
            "1-A              Nextchip Inc.                     2155037     20261103    edgar/data/2155037/0002155037-26-000001.txt   \n"
            "8-K              22nd Century Group, Inc.          1347858     20261103    edgar/data/1347858/0001493152-26-049700.txt                              \n"
            "8-K/A            ACADIA REALTY TRUST               899629      20261103    edgar/data/899629/0001193125-26-445570.txt  \n")
    rows = edgar.parse_form_index(text)
    assert [(r["form"], r["cik"]) for r in rows] == [("8-K", "1347858"), ("8-K/A", "899629")]
    assert rows[0]["path"] == "edgar/data/1347858/0001493152-26-049700.txt"


def test_form_index_that_parses_to_nothing_is_an_error():
    import pytest
    with pytest.raises(ValueError):
        edgar.parse_form_index("8-K|garbled|layout\n")


# ---- header-only path (backfill), real .hdr.sgml files fetched 2026-11-04 ----

HDR = pathlib.Path(__file__).parent / "fixtures" / "sec"


def test_header_with_acceptance_time_converts_new_york_to_utc():
    sub = edgar.parse_header_sgml((HDR / "hdr_2020_aar.sgml").read_text())
    assert sub["accession"] == "0001104659-20-034780" and sub["cik"] == "1750" and sub["form"] == "8-K"
    assert sub["items"] == ["5.02", "9.01"] and sub["time_basis"] == "acceptance"
    # 16:40:47 New York on 2020-03-17 is daylight time (from 8 March): UTC-4.
    assert sub["published_at"] == dt.datetime(2020, 3, 17, 20, 40, 47, tzinfo=dt.timezone.utc)


def test_old_header_without_acceptance_is_published_late_never_early():
    sub = edgar.parse_header_sgml((HDR / "hdr_2001_800travel.sgml").read_text())
    assert sub["items"] == ["5", "7"] and sub["time_basis"] == "filing_date_end_of_day"
    # Filing date 2001-06-12, header dated 2001-06-13: the later day, end of day in New York.
    assert sub["published_at"] == dt.datetime(2001, 6, 14, 3, 59, 59, tzinfo=dt.timezone.utc)


def test_old_items_never_go_through_the_decimal_map():
    assert edgar.item_meaning("5") == ("other_event", "Other Events", "pre-2004")
    assert edgar.item_meaning("5.02")[0] == "officer_or_director_change"
    assert edgar.item_meaning("12")[0] == "results_of_operations"


def test_header_ingest_writes_one_mention_per_real_item_and_no_text():
    edgar.ingest_header((HDR / "hdr_2001_800travel.sgml").read_text())
    edgar.ingest_header((HDR / "hdr_2020_aar.sgml").read_text())
    con = textstore.view()
    docs = con.execute("SELECT doc_id, raw_kept, chars FROM docs ORDER BY doc_id").fetchall()
    assert docs == [("sec:0000950144-01-503456", False, None), ("sec:0001104659-20-034780", False, None)]
    ms = con.execute("SELECT mention_id, event_type FROM mentions ORDER BY mention_id").fetchall()
    # Item 7 (old exhibits) and 9.01 (new exhibits) are not happenings.
    assert ms == [("sec:0000950144-01-503456#item5", "other_event"),
                  ("sec:0001104659-20-034780#item5.02", "officer_or_director_change")]


def test_header_url_from_index_path():
    assert edgar.header_url("edgar/data/1750/0001104659-20-034780.txt") == (
        "https://www.sec.gov/Archives/edgar/data/1750/000110465920034780/0001104659-20-034780.hdr.sgml")


def test_a_header_date_past_the_index_day_is_held_to_the_index_day():
    sub = edgar.parse_header_sgml((HDR / "hdr_2001_800travel.sgml").read_text())
    # Header dated 2001-06-13; suppose the index listed it on 2001-06-12.
    out = edgar.bound_to_index_day(sub, dt.date(2001, 6, 12))
    assert out["published_at"] == edgar.ET_START(dt.date(2001, 6, 13)) - dt.timedelta(seconds=1)
    assert out["time_basis"] == "index_day"
    # An acceptance time inside the index day is left alone.
    acc = edgar.parse_header_sgml((HDR / "hdr_2020_aar.sgml").read_text())
    assert edgar.bound_to_index_day(acc, dt.date(2020, 3, 17))["published_at"] == acc["published_at"]


def test_the_cover_is_stripped_when_a_line_break_falls_inside_the_secs_name():
    from kaiju.textsources.edgar import strip_cover
    body = "UNITED STATES\nSECURITIES AND\nEXCHANGE COMMISSION\nFORM 8-K\nItem 8.01 Other Events.\nSomething happened."
    assert strip_cover(body) == "Item 8.01 Other Events.\nSomething happened."
