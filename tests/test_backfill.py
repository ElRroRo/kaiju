"""The backfill tool (#44, #57): windows, resumable state, own bookkeeping."""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import backfill, settings, textstore
from kaiju.textsources import edgar

HDR = pathlib.Path(__file__).parent / "fixtures" / "sec"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"contact": "test@example.org", "sources": {}}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None
    yield tmp_path


def test_episode_windows_are_120_days_before_and_45_after():
    a, b = backfill.window("2008-09")
    assert a == dt.date(2008, 9, 1) - dt.timedelta(days=120) and b == dt.date(2008, 9, 30) + dt.timedelta(days=45)
    a, b = backfill.window("2001-06")
    assert (a, b) == (dt.date(2001, 2, 1), dt.date(2001, 8, 14))
    assert set(backfill.windows()) == {"2001-06", "2008-09", "2011-08", "2020-03", "2022-06"}


def _fake_list(day):
    if day == dt.date(2020, 3, 17):
        return [{"path": "edgar/data/1750/0001104659-20-034780.txt", "form": "8-K", "company": "AAR", "cik": "1750"}]
    return []


def _fake_fetch(path):
    return (HDR / "hdr_2020_aar.sgml").read_text()


def test_sec_backfill_stores_headers_resumes_and_leaves_capture_state_alone(env):
    runner = lambda d, k, c, dry_run=False: backfill.day_sec_8k(d, k, c, dry_run, _fake_list, _fake_fetch)
    ctx = {"index": None, "workers": 2}
    r = backfill.run("sec_8k", dt.date(2020, 3, 16), dt.date(2020, 3, 18), runners={"sec_8k": runner}, ctx=ctx,
                     log=lambda *a: None)
    assert r["days"] == 3 and r["new"] == 1 and r["failed_days"] == []
    assert textstore.view().execute("SELECT count(*) FROM docs WHERE source='sec_8k'").fetchone()[0] == 1
    # A second run skips every finished day and fetches nothing.
    calls = []
    def counting(path):
        calls.append(path)
        return _fake_fetch(path)
    runner2 = lambda d, k, c, dry_run=False: backfill.day_sec_8k(d, k, c, dry_run, _fake_list, counting)
    r2 = backfill.run("sec_8k", dt.date(2020, 3, 16), dt.date(2020, 3, 18), runners={"sec_8k": runner2}, ctx=ctx,
                      log=lambda *a: None)
    assert r2["skipped_done"] == 3 and calls == []
    assert not (env / "text" / "capture_state.json").exists()
    assert (env / "text" / "backfill_state.json").exists()


def test_dry_run_counts_without_writing(env):
    runner = lambda d, k, c, dry_run=False: backfill.day_sec_8k(d, k, c, dry_run, _fake_list, _fake_fetch)
    r = backfill.run("sec_8k", dt.date(2020, 3, 17), dt.date(2020, 3, 17), dry_run=True,
                     runners={"sec_8k": runner}, ctx={"index": None}, log=lambda *a: None)
    assert r["would_fetch"] == 1 and r["new"] == 0
    assert not (env / "text" / "backfill_state.json").exists()


def test_a_failed_fetch_is_recorded_and_retried(env):
    def broken(path):
        raise OSError("boom")
    runner = lambda d, k, c, dry_run=False: backfill.day_sec_8k(d, k, c, dry_run, _fake_list, broken)
    r = backfill.run("sec_8k", dt.date(2020, 3, 17), dt.date(2020, 3, 17), runners={"sec_8k": runner},
                     ctx={"index": None}, log=lambda *a: None)
    assert r["failed_days"] == ["2020-03-17"]
    runner_ok = lambda d, k, c, dry_run=False: backfill.day_sec_8k(d, k, c, dry_run, _fake_list, _fake_fetch)
    r2 = backfill.run("sec_8k", dt.date(2020, 3, 17), dt.date(2020, 3, 17), runners={"sec_8k": runner_ok},
                      ctx={"index": None}, log=lambda *a: None)
    assert r2["new"] == 1


def test_gdelt_before_the_source_existed_is_said_so():
    status, info = backfill.day_gdelt(dt.date(2008, 9, 15), set(), {})
    assert status == "before_source" and "2015" in info["reason"]


def test_coverage_counts_per_episode(env):
    edgar.ingest_header((HDR / "hdr_2001_800travel.sgml").read_text())
    cov = backfill.coverage()
    assert cov["2001-06"] == {"sec_8k": 1} and cov["2020-03"] == {}


def test_load_gdelt_records_from_a_colab_job_file(env):
    import gzip
    rec = {"gkg_id": "20200316120000-1", "date": "20200316120000", "outlet": "a.com", "url": "u",
           "title": "Stocks plunge as Fed cuts rates", "themes": ["ECON_STOCKMARKET"], "orgs": [],
           "countries_fips": ["US"], "tone": "-5", "event_type": "market_move", "copies": 3, "n_outlets": 2}
    p = env / "out.jsonl.gz"
    with gzip.open(p, "wt") as f:
        f.write(json.dumps(rec) + "\n")
    assert backfill.load_gdelt(str(p), log=lambda *a: None) == {"read": 1, "new": 1}
    assert backfill.load_gdelt(str(p), log=lambda *a: None) == {"read": 1, "new": 0}
    meta = json.loads(textstore.view().execute("SELECT meta FROM docs").fetchone()[0])
    assert meta["copies"] == 3


def test_two_backfills_saving_at_once_keep_each_others_progress(env):
    a = {"sec_8k": {"days": {"2020-03-17": {"status": "ok"}}}}
    b = {"federal_register": {"days": {"2001-02-01": {"status": "ok"}}}}
    backfill.save_state(a, "sec_8k")
    backfill.save_state(b, "federal_register")      # b never loaded a's entry
    st = backfill.load_state()
    assert set(st) == {"sec_8k", "federal_register"}


def test_merge_store_brings_rows_and_cache_once(env, monkeypatch, tmp_path_factory):
    other = tmp_path_factory.mktemp("colab")
    monkeypatch.setenv("KAIJU_DATA", str(other))
    edgar.ingest_header((HDR / "hdr_2020_aar.sgml").read_text())
    (other / "text" / "cache" / "sec_periodic").mkdir(parents=True)
    (other / "text" / "cache" / "sec_periodic" / "x.txt.gz").write_bytes(b"x")
    monkeypatch.setenv("KAIJU_DATA", str(env))
    edgar.ingest_header((HDR / "hdr_2001_800travel.sgml").read_text())
    out = backfill.merge_store(str(other / "text"), log=lambda *a: None)
    assert out == {"documents": 1, "mentions": 1, "cache_files": 1}
    assert backfill.merge_store(str(other / "text"), log=lambda *a: None)["documents"] == 0
    assert textstore.view().execute("SELECT count(*) FROM docs").fetchone()[0] == 2
    assert (env / "text" / "cache" / "sec_periodic" / "x.txt.gz").exists()


def test_a_filing_without_a_header_file_falls_back_to_the_full_submission(env):
    import pathlib
    full = (pathlib.Path(__file__).parent / "fixtures" / "edgar" / "0001104659-25-090368-trim.txt").read_text()
    def no_hdr(path):
        raise OSError("HTTP 404 for https://www.sec.gov/.../x.hdr.sgml")
    lst = lambda day: [{"path": "edgar/data/1750/0001104659-25-090368.txt", "form": "8-K", "company": "AAR", "cik": "1750"}]
    status, info = backfill.day_sec_8k(dt.date(2025, 9, 1), set(), {"index": None, "workers": 1}, False,
                                       lst, no_hdr, lambda p: full)
    assert status == "ok" and info["new"] == 1
    row = textstore.view().execute("SELECT raw_kept, chars FROM docs").fetchone()
    assert row == (False, None)


def test_a_filing_is_never_public_before_its_index_day(env):
    lst = lambda day: [{"path": "edgar/data/1750/0001104659-20-034780.txt", "form": "8-K", "company": "AAR", "cik": "1750"}]
    # The 2020-03-17 header listed on a later index day: the index day wins.
    backfill.day_sec_8k(dt.date(2020, 6, 1), set(), {"index": None, "workers": 1}, False, lst, _fake_fetch)
    pub, basis = textstore.view().execute(
        "SELECT published_at, json_extract_string(meta, '$.time_basis') FROM docs").fetchone()
    assert pub == edgar.ET_START(dt.date(2020, 6, 2)) - dt.timedelta(seconds=1) and basis == "index_day"


def test_a_filing_gone_from_edgar_is_recorded_as_missing_not_failed(env):
    def gone(path):
        raise OSError("HTTP 404 for https://www.sec.gov/Archives/" + path)
    status, info = backfill.day_sec_8k(dt.date(2020, 3, 17), set(), {"index": None, "workers": 1}, False,
                                       _fake_list, gone, gone)
    assert status == "ok" and info["missing_on_edgar"] == 1 and info["errors"] == 0
