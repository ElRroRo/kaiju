"""ECB speeches (cb-text). Fixture: the real bulk CSV, trimmed to six rows (one per acceptance episode
plus one with no text), contents cut to 1,200 characters.

Pure ASCII by project convention.
"""

import datetime as dt
import gzip
import os
import pathlib

import pytest

from kaiju import textstore
from kaiju.textsources import ecb

FIX = (pathlib.Path(__file__).parent / "fixtures" / "ecb_speeches" / "all_ECB_speeches_trim.csv").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_parse_reads_every_row_with_its_date_and_speaker():
    rows = ecb.parse(FIX)
    assert len(rows) == 6
    t = next(r for r in rows if r["date"] == dt.date(2008, 9, 30) and "Trichet" in r["speakers"])
    assert t["title"].startswith("Some lessons") and len(t["text"]) > 500


def test_published_at_is_end_of_day_frankfurt_in_utc():
    docs, ms = ecb.rows_for(ecb.parse(FIX))
    d = next(x for x in docs if x["meta"]["date"] == "2008-09-30")
    assert d["published_at"] == dt.datetime(2008, 9, 30, 21, 59, 59, tzinfo=dt.timezone.utc)   # CEST = UTC+2
    w = next(x for x in docs if x["meta"]["date"] == "2020-03-02")
    assert w["published_at"] == dt.datetime(2020, 3, 2, 22, 59, 59, tzinfo=dt.timezone.utc)    # CET = UTC+1


def test_text_is_cached_and_a_speech_without_text_is_kept_as_metadata_only():
    ecb.ingest(ecb.parse(FIX))
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='ecb_speeches'").fetchone()[0] == 6
    assert con.execute("SELECT count(*) FROM mentions WHERE event_type='central_bank_speech'").fetchone()[0] == 6
    kept = con.execute("SELECT doc_id FROM docs WHERE raw_kept").fetchall()
    empty = con.execute("SELECT count(*) FROM docs WHERE NOT raw_kept").fetchone()[0]
    assert len(kept) + empty == 6 and empty >= 1
    path = os.path.join(textstore.root(), "cache", "ecb_speeches", kept[0][0].split(":")[1] + ".txt.gz")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        assert len(f.read()) > 100


def test_a_rewind_before_the_day_ends_does_not_see_the_speech():
    ecb.ingest(ecb.parse(FIX))
    n_before = textstore.summary("2008-09-30T21:00:00Z")["docs"]
    n_after = textstore.summary("2008-09-30T22:00:00Z")["docs"]
    assert n_after == n_before + 1


def test_history_filters_the_range_and_skips_known_ids():
    res = ecb.history(dt.date(2008, 1, 1), dt.date(2011, 12, 31), fetch=lambda: FIX)
    assert res["in_range"] == 2 and res["new"] == 2 and res["in_file"] == 6
    known = {ecb.doc_id(s) for s in ecb.parse(FIX)}
    assert ecb.history(dt.date(2008, 1, 1), dt.date(2011, 12, 31), known=known, fetch=lambda: FIX)["new"] == 0


def test_a_changed_or_empty_file_raises():
    with pytest.raises(ValueError):
        ecb.parse("")
    with pytest.raises(ValueError):
        ecb.parse("date|speakers|title|subtitle|contents\r\n")
    with pytest.raises(ValueError):
        ecb.parse("<html>blocked</html>")
    with pytest.raises(ValueError):
        ecb.parse("date|speakers|title|subtitle|contents\r\n2008-09-30|a|b\r\n")


def test_daily_job_takes_only_speeches_up_to_the_day():
    status, info = ecb.job_ecb_speeches(dt.date(2011, 8, 31), set(), fetch=lambda: FIX)
    assert status == "ok" and info["new"] == 3
