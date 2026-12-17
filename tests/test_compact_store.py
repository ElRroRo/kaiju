"""tools/compact_store.py keeps every row, run after run (a second run used to delete its own output)."""
import datetime as dt
import importlib.util
import os

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _tool(root, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(root))
    spec = importlib.util.spec_from_file_location("compact_store_t", os.path.join(HERE, "tools", "compact_store.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.ROOT = str(root)
    return mod


def _part(d, name, sid, days, vintage):
    pq.write_table(pa.table({
        "series_id": [sid] * len(days),
        "ref_date": [dt.date(2020, 1, x) for x in days],
        "value": [float(x) for x in days],
        "vintage_date": [vintage] * len(days)}), os.path.join(d, name))


def _rows(d):
    return sorted(tuple(r.values()) for f in os.listdir(d) if f.endswith(".parquet")
                  for r in pq.read_table(os.path.join(d, f)).to_pylist())


def test_a_second_compaction_keeps_the_first_ones_rows(tmp_path, monkeypatch):
    d = tmp_path / "obs_rev" / "source=x"
    d.mkdir(parents=True)
    _part(d, "a.parquet", 1, [1, 2], dt.date(2020, 2, 1))
    _part(d, "b.parquet", 2, [1, 2, 3], dt.date(2020, 2, 1))
    mod = _tool(tmp_path, monkeypatch)
    want = _rows(d)
    assert mod.compact("obs_rev", "x")[2] == 1
    assert os.listdir(d) == ["part-compacted.parquet"] and _rows(d) == want
    _part(d, "c.parquet", 3, [4], dt.date(2020, 3, 1))
    want = _rows(d)
    assert mod.compact("obs_rev", "x")[2] == 1
    assert os.listdir(d) == ["part-compacted.parquet"] and _rows(d) == want and len(want) == 6


def test_the_fingerprint_sees_vintages_and_duplicate_pairs(tmp_path, monkeypatch):
    import duckdb
    d = tmp_path / "obs_rev" / "source=x"
    d.mkdir(parents=True)
    mod = _tool(tmp_path, monkeypatch)
    con = duckdb.connect()
    _part(d, "a.parquet", 1, [1], dt.date(2020, 2, 1))
    one = mod._fingerprint(con, str(d / "a.parquet"))
    _part(d, "a.parquet", 1, [1], dt.date(2020, 3, 1))                      # same value, other vintage
    assert mod._fingerprint(con, str(d / "a.parquet")) != one
    _part(d, "a.parquet", 1, [1, 1, 2, 2], dt.date(2020, 2, 1))             # pairs XOR to nothing
    _part(d, "b.parquet", 1, [5, 5, 6, 6], dt.date(2020, 2, 1))
    fa, fb = mod._fingerprint(con, str(d / "a.parquet")), mod._fingerprint(con, str(d / "b.parquet"))
    assert fa[2] == fb[2] == 0 and fa[3] != fb[3]
