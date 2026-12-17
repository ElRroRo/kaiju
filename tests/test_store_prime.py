"""An unreadable observation file stops the ingest; it is never read as an empty store."""
import os
import sys

import duckdb
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import store  # noqa: E402


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", str(tmp_path))
    monkeypatch.setattr(store, "_primed", {})
    monkeypatch.setattr(store, "_horizon", {})
    return tmp_path


def test_an_empty_layer_is_empty(root):
    con = duckdb.connect()
    store.prime_existing(con, "x")
    assert store._primed[("x", "obs_flat")] == {} and store._primed[("x", "obs_rev")] == {}
    store._primed.clear()
    assert store._existing(con, 1, "obs_flat") == {}


def test_a_damaged_file_is_raised_not_read_as_nothing_stored(root):
    d = root / "obs_flat" / "source=x"
    d.mkdir(parents=True)
    (d / "part-1.parquet").write_bytes(b"not a parquet file at all")
    con = duckdb.connect()
    with pytest.raises(duckdb.Error):
        store.prime_existing(con, "x")
    store._primed.clear()
    with pytest.raises(duckdb.Error):
        store._existing(con, 1, "obs_flat")
