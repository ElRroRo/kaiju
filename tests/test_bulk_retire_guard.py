"""A bulk retirement must say what it is, on the server: the typed word used to be checked only in the page."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from kaiju import server  # noqa: E402


def test_bulk_retire_without_the_word_is_refused_before_anything_is_written():
    c = TestClient(server.app, headers={"X-Kaiju": "ui"})
    ids = list(range(-1, -1 - (server.BULK_RETIRE + 1), -1))   # ids no series has; refused before any write
    r = c.post("/api/retire", json={"series_ids": ids})
    assert r.status_code == 409 and "acknowledge" in r.text
    r = c.post("/api/retire", json={"series_ids": ids, "acknowledge": "ok"})
    assert r.status_code == 409


def test_the_catalogue_can_be_cut_to_what_kaiju_held_by_a_day(tmp_path):
    import datetime as dt
    import pyarrow as pa
    import pyarrow.parquet as pq
    from kaiju import read
    from tests import _tmproot
    _tmproot.use(str(tmp_path / "data"))
    try:
        pq.write_table(pa.table({
            "series_id": pa.array([1, 2], pa.int32()), "source": ["x", "x"], "source_code": ["OLD", "NEW"],
            "title": ["held early", "held late"], "unit": ["i", "i"], "freq": ["M", "M"], "revising": [False, False],
            "first_seen": ["1990-01-01T00:00:00", "2026-08-20T00:00:00"], "last_ref_date": ["2026-01-01"] * 2,
            "last_sync_at": ["2026-01-01"] * 2, "n_obs": pa.array([1, 1], pa.int32())}), read.CATALOG)
        assert {r["source_code"] for r in read.catalog(limit=10)} == {"OLD", "NEW"}
        assert [r["source_code"] for r in read.catalog(limit=10, held_by=dt.date(2000, 1, 1))] == ["OLD"]
    finally:
        _tmproot.restore_real()
