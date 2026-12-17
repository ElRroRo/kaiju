"""Filing text on demand: local quarter file, neighbour quarter, EDGAR fallback with a limit. Pure ASCII."""
import datetime as dt
import os

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from kaiju import filing_text as ft


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(ft.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network in tests")))


def _quarter(q, rows):
    os.makedirs(ft._base(), exist_ok=True)
    pq.write_table(pa.table({"accession": [r[0] for r in rows], "text": [r[1] for r in rows],
                             "status": ["ok" if r[1] else "error" for r in rows]}), os.path.join(ft._base(), q + ".parquet"))


def test_reads_the_quarter_file_and_reports_what_is_missing():
    _quarter("2023Q1", [("0001-23-1", "one"), ("0001-23-2", None)])
    got, missing = ft.texts([{"doc_id": "sec:0001-23-1", "cik": 1, "ny_day": dt.date(2023, 3, 10)},
                             {"doc_id": "sec:0001-23-2", "cik": 1, "ny_day": "2023-03-10"},
                             {"doc_id": "fedreg:1", "cik": None, "ny_day": dt.date(2023, 3, 10)}], fetch=False)
    assert got == {"sec:0001-23-1": "one"}
    assert missing == {"sec:0001-23-2": "not in the local files", "fedreg:1": "not an SEC filing"}


def test_a_filing_of_the_quarters_last_evening_is_in_the_file_before():
    _quarter("2022Q4", [("0001-22-9", "late")])
    _quarter("2023Q1", [("0001-23-1", "x")])
    got, missing = ft.texts([{"doc_id": "sec:0001-22-9", "cik": 1, "ny_day": dt.date(2023, 1, 3)}], fetch=False)
    assert got == {"sec:0001-22-9": "late"} and not missing


def test_edgar_is_the_last_resort_and_limited(monkeypatch):
    _quarter("2023Q2", [("0001-23-0", "x")])
    calls = []

    def edgar(row):
        calls.append(row["accession"])
        if row["accession"].endswith("3"):
            raise RuntimeError("HTTP 404")
        return "fetched"
    rows = [{"doc_id": "sec:0001-23-%d" % i, "cik": 1, "ny_day": dt.date(2023, 5, 10)} for i in range(1, 5)]
    got, missing = ft.texts(rows, edgar_limit=3, from_edgar=edgar)
    assert calls == ["0001-23-1", "0001-23-2", "0001-23-3"]
    assert set(got) == {"sec:0001-23-1", "sec:0001-23-2"}
    assert missing == {"sec:0001-23-3": "EDGAR: HTTP 404", "sec:0001-23-4": "over this call's EDGAR limit"}


def test_the_folder_stays_within_its_budget(monkeypatch):
    for i, q in enumerate(("2020Q1", "2020Q2", "2020Q3")):
        _quarter(q, [("a", "x" * 1000)])
        os.utime(os.path.join(ft._base(), q + ".parquet"), (i, i))
    size = os.path.getsize(os.path.join(ft._base(), "2020Q1.parquet"))
    monkeypatch.setattr(ft, "BUDGET_BYTES", int(size * 2.5))
    ft._trim(os.path.join(ft._base(), "2020Q1.parquet"))
    assert sorted(os.listdir(ft._base())) == ["2020Q1.parquet", "2020Q3.parquet"]


def test_max_chars_defaults_to_60k_and_can_read_up_to_120k():
    body = ("a" * 70_000) + "MARKER_PAST_60K"
    _quarter("2023Q1", [("0001-23-9", body)])
    row = [{"doc_id": "sec:0001-23-9", "cik": 1, "ny_day": dt.date(2023, 3, 10)}]
    default_got, _ = ft.texts(row, fetch=False)
    assert len(default_got["sec:0001-23-9"]) == ft.MAX_CHARS
    wide_got, _ = ft.texts(row, fetch=False, max_chars=120_000)
    assert "MARKER_PAST_60K" in wide_got["sec:0001-23-9"]


def test_two_readers_never_share_a_download_and_a_failed_one_leaves_nothing(monkeypatch):
    import os
    import threading
    import types
    gate, seen = threading.Barrier(2, timeout=10), []
    monkeypatch.setenv("KAIJU_FILING_TEXT_REMOTE", "remote:kaiju/text/8k")   # not the house default: none in public

    def copy(cmd, **k):
        seen.append(cmd[3])
        gate.wait()                                     # both downloads are under way at the same time
        with open(cmd[3], "w") as f:
            f.write("whole")
        return types.SimpleNamespace(returncode=0)
    monkeypatch.setattr(ft.subprocess, "run", copy)
    got = []
    th = [threading.Thread(target=lambda: got.append(ft.quarter_file("2019Q3"))) for _ in range(2)]
    [t.start() for t in th]
    [t.join() for t in th]
    assert len(set(seen)) == 2 and len(got) == 2 and all(open(p).read() == "whole" for p in got)
    monkeypatch.setattr(ft.subprocess, "run", lambda cmd, **k: (open(cmd[3], "w").write("ha"), types.SimpleNamespace(returncode=1))[1])
    assert ft.quarter_file("2018Q1") is None
    assert [f for f in os.listdir(os.path.dirname(got[0])) if f.endswith(".part") or f.startswith("2018Q1")] == []


COVER = ("=== 8-K a.htm ===\nUNITED STATES\nSECURITIES AND\nEXCHANGE COMMISSION\nWashington, D.C. 20549\nFORM 8-K\nCURRENT REPORT\n"
         "Date of Report: January 2, 2023\nACME CORP\n[ ] Pre-commencement communications pursuant to Rule 13e-4(c) under the Exchange Act\n"
         "Securities registered pursuant to Section 12(b) of the Act: Common Stock ACME NYSE\n")
BODY = "Item 8.01 Other Events.\nOn January 2, 2023, Acme discovered unauthorized transactions.\n\n=== EX-99.1 b.htm ===\nPress release"


def test_a_cover_left_in_the_store_is_dropped_up_to_the_first_item():
    t = ft.uncover(COVER + BODY)
    assert t.startswith("=== 8-K a.htm ===\nItem 8.01 Other Events.") and t.endswith("=== EX-99.1 b.htm ===\nPress release")


def test_text_without_a_cover_or_without_an_item_is_left_alone():
    assert ft.uncover("=== 8-K a.htm ===\n" + BODY) == "=== 8-K a.htm ===\n" + BODY
    assert ft.uncover(COVER + "No item heading at all.") == COVER + "No item heading at all."
    assert ft.uncover("") == ""


def test_an_explanatory_note_between_the_cover_and_the_first_item_is_kept():
    note = "Explanatory Note. " + "This amendment corrects the date of the earlier report and adds the audited statements. " * 12
    t = ft.uncover(COVER + note + "\n" + BODY)
    assert t.startswith("=== 8-K a.htm ===\nExplanatory Note.") and "Item 8.01" in t and "UNITED STATES" not in t


def test_the_reader_gets_the_text_without_its_cover():
    _quarter("2023Q1", [("0000000001-23-000001", COVER + BODY)])
    got, missing = ft.texts([{"doc_id": "sec:0000000001-23-000001", "cik": "1", "ny_day": dt.date(2023, 1, 3)}], fetch=False)
    assert got["sec:0000000001-23-000001"].startswith("=== 8-K a.htm ===\nItem 8.01") and not missing
