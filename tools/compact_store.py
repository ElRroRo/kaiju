"""Compact the observation layers into one Parquet file per source.

Kaiju wrote one file per series until 2026-08-17 - 2,285 of them after a single
broad run, and ~2,600 more every night. DuckDB pays that on every read, and row
groups that small carry statistics too coarse to prune on, so ADR 0001's
"sort order plus row-group statistics serve both access patterns" was quietly
not true. Ingest now batches per source; this repairs what was already written.

**It verifies before it deletes.** Row and series counts and two exact hashes over
every column of every row must match between the old files and the new one, or
nothing is removed. The
store is the one thing here that cannot be re-derived at any price.

Usage:  python tools/compact_store.py [--dry-run]
"""

import glob
import os
import sys

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = os.environ.get("KAIJU_DATA", os.path.expanduser(os.path.join("~", "kaiju-data")))


def _fingerprint(con, pattern):
    """Row count, series count, and two exact order-free sums over a hash of every column of every row.

    Hashes, not values: floating-point addition is not associative, so re-sorting 51,912 ECB
    observations changed a sum of values in the ninth decimal. XOR alone lets identical rows cancel in
    pairs, so a plain sum of the same hashes (as HUGEINT, exact) is kept beside it. Every column is
    hashed, so a lost vintage_date or ingested_at fails the check too.
    """
    cols = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [pattern]).fetchall()]
    row = "concat_ws('|', %s)" % ", ".join("coalesce(CAST(\"%s\" AS VARCHAR), '<null>')" % c for c in cols)
    return con.execute(
        "SELECT count(*), count(DISTINCT series_id), bit_xor(hash(%s)), sum(hash(%s)::HUGEINT) "
        "FROM read_parquet(?)" % (row, row), [pattern]).fetchone()


def compact(layer, source, dry_run=False):
    d = os.path.join(ROOT, layer, "source=" + source)
    files = sorted(glob.glob(os.path.join(d, "*.parquet")))
    if len(files) < 2:
        return 0, len(files), 0
    con = duckdb.connect()
    before = _fingerprint(con, os.path.join(d, "*.parquet"))

    tables = [pq.read_table(f) for f in files]
    combined = pa.concat_tables(tables, promote_options="default")
    combined = combined.sort_by([("series_id", "ascending"),
                                 ("ref_date", "ascending")])
    tmp = os.path.join(d, ".compact-tmp.parquet")     # a dot name: never matched by *.parquet
    pq.write_table(combined, tmp, compression="zstd")

    after = _fingerprint(con, tmp)
    if before != after:
        os.remove(tmp)
        raise SystemExit(
            "REFUSING to compact %s/%s: %r before, %r after" %
            (layer, source, before, after))
    if dry_run:
        os.remove(tmp)
        return before[0], len(files), 0

    final = os.path.join(d, "part-compacted.parquet")
    os.replace(tmp, final)          # its rows include any earlier part-compacted.parquet, which this replaces
    for f in files:
        if os.path.abspath(f) != os.path.abspath(final):   # never the file just written
            os.remove(f)
    return before[0], len(files), 1


def main(dry_run=False):
    total_files = total_rows = 0
    for layer in ("obs_flat", "obs_rev", "restatements"):
        base = os.path.join(ROOT, layer)
        if not os.path.isdir(base):
            continue
        for entry in sorted(os.listdir(base)):
            if not entry.startswith("source="):
                continue
            source = entry.split("=", 1)[1]
            rows, n_files, wrote = compact(layer, source, dry_run)
            if n_files > 1:
                print("  %-12s %-14s %6d rows  %4d files -> %d"
                      % (layer, source, rows, n_files, wrote))
                total_files += n_files
                total_rows += rows
    print("%s %d files holding %d rows"
          % ("would compact" if dry_run else "compacted", total_files, total_rows))
    return 0


if __name__ == "__main__":
    sys.exit(main("--dry-run" in sys.argv))
