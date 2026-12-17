"""Merge a text store that was filled elsewhere into this one, a few batches in memory at a time.

    KAIJU_DATA=<kaiju-data> python tools/merge_text_store.py <repo>/text [--dry-run]

Only documents whose doc_id is not here yet are added, with their mentions and cached text. Existing rows are
never touched, so a rerun adds nothing. Events and builds are not merged (the rule build is made again here),
and neither are entities, corrections or concepts. The backfill state (which days are done) is merged per
source: a day done there is done here. `backfill.merge_store` does the same through Python dicts, which took
too much memory at 3M documents. Back up the target first. Pure ASCII.
"""
import glob
import json
import os
import shutil
import sys

import pyarrow as pa
import pyarrow.dataset as pds
import pyarrow.parquet as pq

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kaiju import backfill, textstore  # noqa: E402

DONE = ("ok", "before_source")


def _ids(root, table="documents"):
    out = set()
    for part in sorted(glob.glob(os.path.join(root, table, "*.parquet"))):
        out.update(pq.read_table(part, columns=["doc_id"])["doc_id"].to_pylist())
    return out


def _copy_new(other, table, keep_ids, dry_run):
    """Append the rows of `table` whose doc_id is in `keep_ids` as one new part. Returns the row count."""
    schema = textstore.TABLES[table]
    d = os.path.join(textstore.root(), table)
    os.makedirs(d, exist_ok=True)
    name = "%s-merged.parquet" % textstore._now().strftime("%Y%m%dT%H%M%S%f")
    tmp, n, w, buf, held = os.path.join(d, ".%s.tmp" % name), 0, None, [], 0
    try:
        for part in sorted(glob.glob(os.path.join(other, table, "*.parquet"))):
            for b in pds.dataset(part, schema=schema, format="parquet").to_batches(batch_size=65_536, batch_readahead=2):
                b = b.filter(pa.array([x in keep_ids for x in b.column("doc_id").to_pylist()], pa.bool_()))
                n += b.num_rows
                if not b.num_rows or dry_run:
                    continue
                buf.append(b)
                held += b.num_rows
                if held >= 250_000:
                    w = w or pq.ParquetWriter(tmp, schema)
                    w.write_table(pa.Table.from_batches(buf, schema=schema))
                    buf, held = [], 0
        if buf:
            w = w or pq.ParquetWriter(tmp, schema)
            w.write_table(pa.Table.from_batches(buf, schema=schema))
    except BaseException:
        if w is not None:
            w.close()
            os.remove(tmp)
        raise
    if w is not None:
        w.close()
        os.replace(tmp, os.path.join(d, name))
    return n


def _copy_cache(other, dry_run):
    n = 0
    for src in glob.iglob(os.path.join(other, "cache", "*", "*")):
        dst = os.path.join(textstore.root(), os.path.relpath(src, other))
        if not os.path.exists(dst):
            n += 1
            if not dry_run:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
    return n


def merge_state(here, there):
    """Days and ranges finished there count as finished here; a day done here is never undone."""
    out = json.loads(json.dumps(here))
    for source, st in there.items():
        mine = out.setdefault(source, {})
        for kind in ("days", "ranges"):
            for key, rec in (st.get(kind) or {}).items():
                old = mine.setdefault(kind, {}).get(key)
                if kind == "days":
                    better = old is None or (old.get("status") not in DONE and rec.get("status") in DONE)
                else:
                    better = old is None or (old.get("errors") and not rec.get("errors"))
                if better:
                    mine[kind][key] = rec
    return out


def merge(other, dry_run=False, log=print):
    if os.path.realpath(other) == os.path.realpath(textstore.root()):
        raise SystemExit("source and target are the same store")
    with textstore.writer_lock():
        known = _ids(textstore.root())
        new = _ids(other) - known
        log("here %d documents, there %d new" % (len(known), len(new)))
        out = {"new_documents": len(new)}
        # mentions first: a reader that sees a document without its mentions would be wrong for a moment, while
        # mentions without a document are simply not joined
        # ... and a run that died between the two left whole mention parts behind: they are not copied twice
        wanted = {"mentions": new - _ids(textstore.root(), "mentions"), "documents": new}
        for table in ("mentions", "documents"):
            out[table + "_rows"] = _copy_new(other, table, wanted[table], dry_run) if wanted[table] else 0
            log("%s: %d rows" % (table, out[table + "_rows"]))
        out["cache_files"] = _copy_cache(other, dry_run)
        if not dry_run:
            path = os.path.join(other, "backfill_state.json")
            if os.path.exists(path):
                with open(path) as f:
                    there = json.load(f)
                state = merge_state(backfill.load_state(), there)
                for source in there:
                    backfill.save_state(state, source)
    return out


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__)
        return 2
    print(json.dumps(merge(args[0], dry_run="--dry-run" in argv)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
