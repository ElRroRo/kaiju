"""DART filing list from dartlab's public snapshot (keyless). Fixture is a real day file (2026-11-04), trimmed to 8 rows.

Pure ASCII by project convention.
"""

import datetime as dt
import pathlib

import pytest

from kaiju import net, spine, textstore
from kaiju.textsources import dart, dart_snapshot as ds

FIX = pathlib.Path(__file__).parent / "fixtures" / "dart_snapshot" / "day_20261104_trim.parquet"
IX = spine.Index(spine.institution_rows())


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def rows():
    return ds.check_rows(ds.parse_parquet(FIX.read_bytes()), dt.date(2026, 11, 4))


def test_parse_real_day_file():
    r = rows()
    assert len(r) == 8 and set(r[0]) == set(ds.COLUMNS)
    assert all(x["rcept_dt"] == "20261104" and len(x["rcept_no"]) == 14 and x["rcept_no"].isdigit() for x in r)


def test_documents_are_the_same_as_the_keyed_dart_source_and_late_not_early():
    docs, mentions = dart.rows_for(rows(), index=IX)
    d = docs[0]
    assert d["doc_id"] == "dart:" + rows()[0]["rcept_no"] and d["source"] == "dart"
    # end of 2026-11-04 in Seoul is 14:59:59 UTC the same day
    assert d["published_at"] == dt.datetime(2026, 11, 4, 14, 59, 59, tzinfo=dt.timezone.utc)
    n = ds.ingest(rows(), index=IX)
    got = textstore.view().execute("SELECT count(*), min(json_extract_string(meta, '$.via')) FROM docs WHERE source='dart'").fetchone()
    assert n == 8 and got[0] == 8 and "CC BY 4.0" in got[1]


def test_changed_columns_or_a_wrong_day_raise(tmp_path):
    import duckdb
    p = tmp_path / "x.parquet"
    duckdb.connect().execute("COPY (SELECT 'a' AS foo) TO '%s' (FORMAT parquet)" % p)
    with pytest.raises(ValueError):
        ds.parse_parquet(p.read_bytes())
    with pytest.raises(ValueError):
        ds.check_rows(rows(), dt.date(2026, 11, 5))
    with pytest.raises(ValueError):
        ds.check_rows([{"rcept_no": None, "rcept_dt": "20261104"}])


def test_history_skips_weekends_reports_missing_files_and_errors():
    calls = []

    def fetch(d):
        calls.append(d)
        if d == dt.date(2026, 11, 3):
            return None                              # a holiday: no file
        if d == dt.date(2026, 11, 5):
            raise net.NetError("HTTP 500", status=500)
        return rows()
    res = ds.history(dt.date(2026, 10, 31), dt.date(2026, 11, 5), fetch=fetch, index=IX)
    assert dt.date(2026, 10, 31) not in calls and dt.date(2026, 11, 1) not in calls     # Saturday, Sunday
    assert res["no_file"] == ["2026-11-03"] and len(res["errors"]) == 1 and res["new"] == 8   # 11-02 and 11-04 share ids


def test_job_reports_partial_on_an_error_and_skips_known_ids():
    known = {"dart:" + r["rcept_no"] for r in rows()}
    status, info = ds.job_dart_snapshot(dt.date(2026, 11, 4), known, fetch=lambda d: rows(), index=IX)
    assert status == "ok" and info["new"] == 0 and info["seen"] == 16

    def boom(d):
        raise net.NetError("HTTP 500", status=500)
    status, info = ds.job_dart_snapshot(dt.date(2026, 11, 4), set(), fetch=boom, index=IX)
    assert status == "partial" and info["errors"] == 2


def test_fetch_day_maps_404_to_none(monkeypatch):
    def nf(url, **kw):
        raise net.NetError("HTTP 404", status=404)
    monkeypatch.setattr(net, "get", nf)
    assert ds.fetch_day(dt.date(2026, 10, 9)) is None
