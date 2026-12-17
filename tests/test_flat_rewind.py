"""A flat (vintage-less) series is visible in a rewind only once its period ends.

v0.5.0 showed a period-start-dated monthly index (EPU, WUI) on the first day of
the month it measures, and the query sandbox's `obs_all` showed flat rows from
after the rewind date at all. Synthetic catalogue, no store.

    python tests/test_flat_rewind.py
"""

import datetime as dt
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import duckdb  # noqa: E402

from kaiju import read  # noqa: E402


def main():
    tmp = tempfile.mkdtemp()
    cat = os.path.join(tmp, "catalog.parquet")
    con = duckdb.connect()
    con.execute("""COPY (SELECT * FROM (VALUES (1, 'D', false), (2, 'M', false),
                   (3, 'Q', false), (4, 'M', true)) t(series_id, freq, revising))
                   TO '%s' (FORMAT parquet)""" % cat.replace("\\", "/"))
    con.execute("""CREATE TABLE obs AS SELECT * FROM (VALUES
        (1, DATE '2026-08-14'), (1, DATE '2026-08-15'), (1, DATE '2026-08-16'),
        (2, DATE '2026-07-01'), (2, DATE '2026-08-01'),
        (3, DATE '2026-04-01'), (3, DATE '2026-07-01')) t(series_id, ref_date)""")
    orig = read.CATALOG
    read.CATALOG = cat
    try:
        pred = read.flat_visible(dt.date(2026, 8, 15), con)
    finally:
        read.CATALOG = orig
    seen = con.execute("SELECT series_id, max(ref_date) FROM obs WHERE %s "
                       "GROUP BY 1 ORDER BY 1" % pred).fetchall()
    assert seen == [(1, dt.date(2026, 8, 15)), (2, dt.date(2026, 7, 1)),
                    (3, dt.date(2026, 4, 1))], seen
    print("ok  daily to the day; a month and a quarter only once they ended")
    print("\nall flat rewind tests passed")
    return 0


def test_flat_rewind():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
