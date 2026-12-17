"""Offline tests for the UI read path, over a store built in a temp directory.

Fixtures only, no network - the map's testing posture. What these actually
defend is the property the whole store exists for: **a rewind must never show
more than was knowable**. Every bug found in the store so far was found by
testing rather than reading, including a same-day vintage tie that silently
returned the superseded value.

    python -m pytest tests/ -q        (or: python tests/test_read.py)
"""

import datetime as dt
import importlib
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

D1, D2, D3 = dt.date(2020, 1, 1), dt.date(2020, 2, 1), dt.date(2020, 3, 1)


def _fresh_store(root):
    """A store with one flat series and one revising series, in `root`."""
    os.environ["KAIJU_DATA"] = root
    import kaiju.store as store
    importlib.reload(store)
    con = store.connect()
    store.ingest(con, "test", "FLAT", {D1: 1.0, D2: 2.0, D3: 3.0},
                 title="flat one", unit="idx", freq="M", revising=False)
    store.ingest(con, "test", "REV", {D1: 10.0, D2: 20.0},
                 title="revising one", unit="idx", freq="M", revising=True)
    # Writes are batched per source since 2026-08-17; a caller that never
    # flushes stores nothing. export_catalog flushes too, but doing it here
    # keeps the test honest about the contract rather than relying on that.
    store.flush()
    store.export_catalog(con)
    con.close()
    import kaiju.read as read
    importlib.reload(read)
    return read


def _run():
    root = tempfile.mkdtemp(prefix="kaiju-test-")
    saved = os.environ.get("KAIJU_DATA")
    try:
        read = _fresh_store(root)

        h = read.store_health()
        assert h["catalog_present"] is True, h
        assert h["series"] == 2, h
        assert h["sources"] == ["test"], h
        assert h["obs_flat_rows"] == 3 and h["obs_rev_rows"] == 2, h
        print("ok  health reports the shape of the store")

        cat = read.catalog()
        codes = sorted(c["source_code"] for c in cat)
        assert codes == ["FLAT", "REV"], codes
        assert read.catalog(q="revis")[0]["source_code"] == "REV"
        print("ok  catalogue lists and filters")

        ids = {c["source_code"]: c["series_id"] for c in cat}

        tbl, meta = read.slice_table([ids["FLAT"]])
        assert tbl.num_rows == 3, tbl.num_rows
        assert meta["truncated"] is False
        assert tbl.column_names[:2] == ["ref_date", "series_id"]
        print("ok  flat slice returns every point")

        # The property the store exists for: earlier as_of, never more data.
        prev = 10 ** 9
        for as_of in (D3, D2, D1, dt.date(2019, 1, 1)):
            n = read.slice_table([ids["FLAT"]], as_of=as_of)[0].num_rows
            assert n <= prev, (as_of, n, prev)
            prev = n
        assert prev == 0, prev
        print("ok  rewind is monotonic and bottoms out empty")

        # A revising series ingested today was not knowable yesterday, and the
        # slice must say so rather than return a blank grid.
        yday = dt.date.today() - dt.timedelta(days=1)
        _, m = read.slice_table([ids["REV"]], as_of=yday)
        assert m["rows"] == 0, m
        assert "empty_because" in m, m
        assert m["earliest_vintage"] == dt.date.today().isoformat(), m
        print("ok  an empty rewind explains itself")

        _, m = read.slice_table([ids["FLAT"]], limit=2)
        assert m["truncated"] is True and m["rows"] == 2, m
        print("ok  truncation is reported, not silent")

        _, m = read.slice_table([ids["FLAT"]], start=D2)
        assert m["rows"] == 2, m
        _, m = read.slice_table([ids["FLAT"]], start=D2, end=D2)
        assert m["rows"] == 1, m
        print("ok  the date window filters")

        assert read.slice_table([987654])[0].num_rows == 0
        try:
            read.slice_table([])
            raise AssertionError("empty id list should raise")
        except ValueError:
            pass
        print("ok  unknown and empty selections fail cleanly")

        # A store with no catalogue must instruct, not traceback.
        read.CATALOG = os.path.join(root, "does-not-exist.parquet")
        try:
            read.catalog()
            raise AssertionError("missing catalogue should raise StoreNotReady")
        except read.StoreNotReady as e:
            assert "kaiju.snapshot" in str(e), str(e)
        print("ok  a missing catalogue gives an instruction")

        print("\nall read-path tests passed")
        return 0
    finally:
        if saved is None:
            os.environ.pop("KAIJU_DATA", None)
        else:
            os.environ["KAIJU_DATA"] = saved
        shutil.rmtree(root, ignore_errors=True)


def test_read_path():
    assert _run() == 0


if __name__ == "__main__":
    sys.exit(_run())
