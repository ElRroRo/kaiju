"""Retiring hides a series. It must never lose one.

A design decision asks for exactly two things: a retired series stops feeding
the scan, the nowcast and the relationship library, and it **stays queryable
with its history intact**. The second half is what these tests are for, because
it is the half that fails silently - a retire that quietly dropped observations
would look identical to a working one until somebody restored a series and
found a hole in it.

A design decision is why it matters: a day of history deleted is exactly as
unrecoverable as a day never accumulated, and a series that has been quiet for
two years is precisely the one whose archive nobody else is keeping.

    python -m pytest tests/test_retire.py -q

Runs against a temporary data root, never the real store.
"""

import datetime as _dt
import os
import shutil
import sys
import tempfile

ROOT = tempfile.mkdtemp(prefix="kaiju-retire-test-")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests import _tmproot                                       # noqa: E402

_tmproot.use(ROOT)

from kaiju import read, retire, store  # noqa: E402

DAY = _dt.date(2026, 1, 1)


def _seed():
    """Two series, one of which will be retired.

    Re-points the paths every time: another test module may have imported
    since, and these constants are module-level.
    """
    _tmproot.use(ROOT)
    con = store.connect()
    for code in ("KEEP", "GONE"):
        store.ingest(con, "t", code,
                     {DAY + _dt.timedelta(days=i): float(i) for i in range(30)},
                     freq="D")
    store.flush()
    store.export_catalog(con)
    con.close()
    read._retired_cache = (None, frozenset())
    return {c["source_code"]: c["series_id"]
            for c in read.catalog(limit=100, include_retired=True)}


def test_retire_hides_and_restore_returns():
    ids = _seed()
    gone = ids["GONE"]
    assert len(read.catalog(limit=100)) == 2

    retire.retire([gone], reason=retire.REASON_DISCONTINUED)
    read._retired_cache = (None, frozenset())
    visible = [c["source_code"] for c in read.catalog(limit=100)]
    assert visible == ["KEEP"], visible
    assert len(read.catalog(limit=100, include_retired=True)) == 2

    retire.restore([gone])
    read._retired_cache = (None, frozenset())
    assert len(read.catalog(limit=100)) == 2


def test_retiring_loses_no_observations():
    """The whole point. Retire, restore, and count every point back."""
    ids = _seed()
    gone = ids["GONE"]
    before = read.panel_as_of([gone], _dt.date(2027, 1, 1))
    n_before = len(before.get(gone) or {})
    assert n_before == 30, n_before

    retire.retire([gone])
    retire.restore([gone])
    read._retired_cache = (None, frozenset())

    after = read.panel_as_of([gone], _dt.date(2027, 1, 1))
    assert len(after.get(gone) or {}) == n_before
    assert after.get(gone) == before.get(gone)


def test_retirement_is_published_for_ingest():
    """Ingest cannot open the UI's database, so it reads a Parquet file. If
    that is not written, the nightly run keeps fetching what the owner
    retired - and nothing anywhere would say so."""
    ids = _seed()
    retire.retire([ids["GONE"]])
    assert os.path.isfile(retire.RETIRED_PARQUET)
    assert retire.published_ids() == {ids["GONE"]}
    retire.restore([ids["GONE"]])
    assert retire.published_ids() == set()


def test_retire_is_idempotent():
    ids = _seed()
    assert retire.retire([ids["GONE"]]) == 1
    assert retire.retire([ids["GONE"]]) == 0
    assert len(retire.retired_ids()) == 1


def test_unreadable_list_never_stops_an_ingest():
    """A design decision: the cost of ignoring the list is fetching some dead
    series; the cost of failing on it is a lost night."""
    _seed()
    with open(retire.RETIRED_PARQUET, "wb") as fh:
        fh.write(b"not a parquet file at all")
    assert retire.published_ids() == set()


def _run():
    ok = True
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_"):
            continue
        try:
            fn()
            print("PASS %s" % name)
        except AssertionError as e:
            ok = False
            print("FAIL %s: %s" % (name, e))
    return ok


if __name__ == "__main__":
    try:
        good = _run()
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    sys.exit(0 if good else 1)
