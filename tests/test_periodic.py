"""10-K / 10-Q sections (batch us-text). Fixtures are REAL filings, trimmed: a 2001 HTML
10-Q, a 1998 plain-text 10-Q, a 2001 10-K whose MD&A is in Exhibit 13, a 2001 10-K with
no Item 7 at all, and 2008 and 2022 10-Ks and a 2022 10-Q. Pure ASCII by project convention.
"""

import datetime as dt
import gzip
import pathlib

import pytest

from kaiju import backfill, textstore
from kaiju.textsources import edgar, periodic

FIX = pathlib.Path(__file__).parent / "fixtures" / "periodic"


def load(name):
    with gzip.open(FIX / (name + ".txt.gz"), "rt", encoding="utf-8") as f:
        return f.read()


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def secs(name):
    return periodic.extract(edgar.parse_submission(load(name)))


def test_2001_html_10q_has_mdna_and_no_risk_factors_item_yet():
    s = secs("q2001_html")
    assert s["2"]["status"] == "found" and s["2"]["chars"] > 2000
    assert s["2"]["text"].lower().startswith("item 2")
    assert s["1A"]["status"] == "missing"             # Item 1A did not exist in 10-Qs until 2005


def test_pre_2001_plain_text_10q():
    s = secs("q1998_plain")
    assert s["2"]["status"] == "found"
    assert "management" in s["2"]["text"][:200].lower()


def test_10k_mdna_in_exhibit_13_is_read_from_the_exhibit():
    s = secs("k405_2001_ex13")
    assert s["7"]["route"] == "ex13" and s["7"]["status"] == "found" and s["7"]["chars"] > 10000


def test_2008_and_2022_10k_sections_are_found_and_do_not_leak_into_the_next_item():
    for name in ("k2008", "k2022"):
        s = secs(name)
        assert s["1A"]["status"] == "found" and s["7"]["status"] == "found", name
        assert "quantitative and qualitative disclosures about market risk" not in s["7"]["text"][100:].lower()


def test_2022_10q_has_both_sections():
    s = secs("q2022")
    assert s["2"]["status"] == "found" and s["1A"]["status"] == "found"


def test_a_filing_without_the_item_reports_missing_not_an_error():
    s = secs("k2001_no_item7")
    assert s["7"]["status"] == "missing" and s["7"]["text"] == ""


def test_table_of_contents_is_not_taken_for_the_section():
    s = secs("k2008")
    first_lines = s["7"]["text"].split("\n", 2)
    assert s["7"]["chars"] > 5000 and len(first_lines) > 1


def test_old_filings_are_published_at_the_end_of_the_filing_day_new_york():
    sub = edgar.parse_submission(load("q2001_html"))
    assert sub["time_basis"] == "filing_date_end_of_day"
    assert sub["published_at"] == dt.datetime(2001, 8, 16, 3, 59, 59, tzinfo=dt.timezone.utc)
    # FILED AS OF DATE 20010814, but the header line is dated 20010815: the later day, end of day, EDT
    new = edgar.parse_submission(load("k2008"))
    assert new["time_basis"] == "acceptance"
    assert new["published_at"].tzinfo is not None and new["accepted_local"].endswith(("-04:00", "-05:00"))


def test_ingest_writes_document_cache_and_a_rewind_before_publication_sees_nothing():
    doc = periodic.ingest_submission(load("k2008"))
    con = textstore.view()
    row = con.execute("SELECT source, kind FROM docs").fetchall()
    assert row == [("sec_periodic", "10-K")]
    cache = pathlib.Path(textstore.root()) / "cache" / "sec_periodic" / (doc["doc_id"][4:].replace("-", "") + ".txt.gz")
    text = gzip.open(cache, "rt", encoding="utf-8").read()
    assert "=== Item 1A Risk Factors ===" in text and "=== Item 7 MD&A ===" in text
    assert doc["meta"]["sections"]["1A"]["status"] == "found"
    before = (doc["published_at"] - dt.timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert textstore.summary(before)["docs"] == 0


def test_a_filing_with_no_sections_is_still_stored_so_a_rerun_skips_it():
    doc = periodic.ingest_submission(load("k2001_no_item7"))
    assert doc["raw_kept"] is False and doc["chars"] == 0
    assert textstore.view().execute("SELECT count(*) FROM docs").fetchone()[0] == 1


def test_amendments_and_other_forms_are_refused():
    with pytest.raises(ValueError):
        periodic.ingest_submission(load("k2008").replace("CONFORMED SUBMISSION TYPE:\t10-K", "CONFORMED SUBMISSION TYPE:\t10-K/A"))
    with pytest.raises(ValueError):
        periodic.extract({"form": "8-K", "documents": [], "accession": "x"})


def test_form_index_parses_real_padded_lines_and_only_the_stored_forms():
    text = (FIX / "form.20220301.idx").read_text(encoding="latin-1")
    rows = periodic.parse_form_index(text)
    assert len(rows) > 30 and {r["form"] for r in rows} == {"10-K"} and rows[0]["path"].startswith("edgar/data/")
    assert rows[0]["company"] == "22nd Century Group, Inc."


def test_a_changed_index_layout_raises_instead_of_returning_an_empty_day():
    with pytest.raises(ValueError):
        periodic.parse_form_index("10-K  garbled line with no cik or path\n10-Q another one\n")
    assert periodic.parse_form_index("8-K  Somebody  123  20220301  edgar/data/123/0001-22-1.txt\n") == []


def test_backfill_day_runner_dry_run_and_ingest_with_stub_network():
    idx = (FIX / "form.20220301.idx").read_text(encoding="latin-1")
    rows = periodic.parse_form_index(idx)[:2]
    import datetime
    day = datetime.date(2022, 3, 1)
    status, info = backfill.day_sec_periodic(day, set(), {}, dry_run=True, list_fn=lambda d: rows)
    assert (status, info) == ("dry_run", {"listed": 2, "would_fetch": 2})
    known = {"sec:" + rows[0]["path"].rsplit("/", 1)[-1].replace(".txt", "")}
    status, info = backfill.day_sec_periodic(day, known, {}, dry_run=True, list_fn=lambda d: rows)
    assert info["would_fetch"] == 1
    status, info = backfill.day_sec_periodic(day, set(), {"workers": 2}, list_fn=lambda d: rows,
                                             fetch_fn=lambda p: load("k2008"))
    # the same accession twice would collide in a real store; the stub serves one file for two
    # paths, so both parse: that proves the runner wires fetch -> ingest, nothing more.
    assert status == "ok" and info["new"] == 2 and info["errors"] == 0


def test_head_only_filing_with_mdna_in_an_exhibit_triggers_one_refetch_of_the_full_submission():
    full = load("k405_2001_ex13")
    i = full.index("<DOCUMENT>", full.index("</DOCUMENT>"))
    head = full[:i]                                    # header + the form itself, no EX-13
    calls = []
    doc = periodic.ingest_submission(head, refetch=lambda: calls.append(1) or full)
    assert calls == [1] and doc["meta"]["sections"]["7"]["route"] == "ex13"
    # a filing that needs no exhibit never refetches
    calls.clear()
    periodic.ingest_submission(load("k2008"), refetch=lambda: calls.append(1) or load("k2008"))
    assert calls == []
