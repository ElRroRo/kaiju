"""Copy the store to Google Drive, and prove the copy is readable first.

There is no backup of any of this today. `kaiju_meta.duckdb` holds the entity
graph - every asserted edge, every canvas, every fitted profile a refit has
ever written - and losing it means losing work no re-ingest can reproduce,
because an asserted edge is the owner's own hand and a canvas is dated to when
it was written.

## The problem this has to solve, not skip

**A DuckDB file copied while something is writing it is torn, and a torn copy
looks exactly like a good one.** The server connects per request and closes,
so the file is usually free and a naive copy usually works - which is the
worst possible failure mode, because it succeeds until the night it matters.

So every copy is OPENED and QUERIED before it is sent. A file that will not
answer a row count is not a backup, and the run retries rather than shipping
it. That check is the whole reason this is a script and not one `rclone copy`.

## What is deliberately NOT sent

`kaiju.local.json` holds the user's API keys. It is excluded by name and by an
assertion, because a backup that quietly uploads credentials to cloud storage
is a worse outcome than no backup.

Observation Parquet is append-only and safe to copy directly - it is never
rewritten in place, which is the property the bitemporal store was built for.

    python tools/backup.py                 # what would be sent
    python tools/backup.py --run
    python tools/backup.py --run --keep 30

Pure ASCII by project convention.
"""

import datetime as _dt
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import store                                          # noqa: E402

# Whatever rclone is on PATH, or KAIJU_RCLONE. The Windows-only default left
# this machine without a backup from the Fedora move on: the last one on the
# remote is dated 2026-09-06.
RCLONE = os.environ.get("KAIJU_RCLONE") or shutil.which("rclone") or "rclone"
from kaiju import settings                                       # noqa: E402

# Where the off-site copy goes: an rclone remote:path from KAIJU_BACKUP_REMOTE or the `backup_remote` setting.
# With neither, there is no off-site copy and the job says so and stops (the local nightly backup still runs).
REMOTE = settings.path_setting("backup_remote", "KAIJU_BACKUP_REMOTE")
STAGING = os.path.join(store.ROOT, ".backup-staging")

# Databases need a consistency check; everything else is append-only or a
# plain export and can be copied as it lies.
DATABASES = ("kaiju_meta.duckdb", "kaiju_sync.duckdb")
FILES = ("catalog.parquet", "retired.parquet", "sources.parquet",
         "relationships.json", "connectedness.json", "imf_names.json")
TREES = ("obs_flat", "obs_rev", "restatements")

# Never. Not by pattern, not by accident. `kaiju.local.json` carries the FRED,
# EIA, USDA and TCMB keys.
NEVER = ("kaiju.local.json",)

# A table each database must be able to answer for, so "the copy opens" means
# something more than "the header parsed".
PROBE = {"kaiju_meta.duckdb": "SELECT count(*) FROM edge_layer",
         "kaiju_sync.duckdb": "SELECT count(*) FROM series"}

ATTEMPTS = 3


def verify(path, sql):
    """Open the copy read-only and make it answer. Returns a count or None."""
    import duckdb
    try:
        con = duckdb.connect(path, read_only=True)
    except Exception:
        return None
    try:
        return con.execute(sql).fetchone()[0]
    except Exception:
        return None
    finally:
        con.close()


def stage_database(name, verbose=True):
    """Copy one database and prove it reads. Retries a torn copy."""
    src = os.path.join(store.ROOT, name)
    dst = os.path.join(STAGING, name)
    if not os.path.exists(src):
        return None
    for attempt in range(1, ATTEMPTS + 1):
        shutil.copy2(src, dst)
        # The write-ahead log belongs with it: a database copied without its
        # WAL can be missing the most recent transaction, which is the one a
        # backup is most likely to be wanted for.
        for extra in (name + ".wal",):
            if os.path.exists(os.path.join(store.ROOT, extra)):
                shutil.copy2(os.path.join(store.ROOT, extra),
                             os.path.join(STAGING, extra))
        rows = verify(dst, PROBE[name])
        if rows is not None:
            if verbose:
                print("   %-22s ok, %s rows" % (name, format(rows, ",")))
            return rows
        if verbose:
            print("   %-22s unreadable on attempt %d - something was writing "
                  "it; retrying" % (name, attempt))
    return None


def stage(verbose=True):
    """Assemble a verified copy of everything worth keeping."""
    if os.path.isdir(STAGING):
        shutil.rmtree(STAGING)
    os.makedirs(STAGING)
    counts, failed = {}, []
    for name in DATABASES:
        rows = stage_database(name, verbose=verbose)
        if rows is None:
            failed.append(name)
        else:
            counts[name] = rows
    for name in FILES:
        src = os.path.join(store.ROOT, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(STAGING, name))
    for tree in TREES:
        src = os.path.join(store.ROOT, tree)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(STAGING, tree))
    for secret in NEVER:
        leaked = os.path.join(STAGING, secret)
        if os.path.exists(leaked):
            raise SystemExit("REFUSED: %s reached the staging directory. "
                             "It holds API keys and must never be sent."
                             % secret)
    return counts, failed


def size_of(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            total += os.path.getsize(os.path.join(root, f))
    return total


def send(dest, verbose=True):
    out = subprocess.run(
        [RCLONE, "copy", STAGING, dest, "--transfers", "4", "--stats", "10s"],
        capture_output=True, text=True)
    if verbose and out.stderr.strip():
        print(out.stderr.strip()[-600:])
    return out.returncode


def prune(keep, verbose=True):
    """Drop dated folders beyond `keep`. An archive nobody prunes only moves
    the problem, even with five terabytes."""
    out = subprocess.run([RCLONE, "lsf", REMOTE, "--dirs-only"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return 0
    dated = sorted(d.strip("/") for d in out.stdout.split()
                   if d.strip("/").count("-") == 2)
    drop = dated[:-keep] if keep and len(dated) > keep else []
    for d in drop:
        subprocess.run([RCLONE, "purge", "%s/%s" % (REMOTE, d)],
                       capture_output=True, text=True)
        if verbose:
            print("   pruned %s" % d)
    return len(drop)


def main(argv):
    run = "--run" in argv
    keep = 14
    if "--keep" in argv:
        keep = int(argv[argv.index("--keep") + 1])

    if not REMOTE:
        print("no off-site backup is set up (set backup_remote in the settings, or KAIJU_BACKUP_REMOTE, to an rclone "
              "remote:path); nothing to do")
        return 0
    stamp = _dt.date.today().isoformat()
    dest = "%s/%s" % (REMOTE, stamp)
    print("staging from %s" % store.ROOT)
    counts, failed = stage()
    if failed:
        print("\nREFUSED: could not get a readable copy of %s after %d "
              "attempts.\nSomething is holding it open for writing - a refit, "
              "a snapshot, or the server mid-request.\nNo backup was sent, "
              "which is the right outcome: a torn copy that uploads cleanly "
              "is worse than none." % (", ".join(failed), ATTEMPTS))
        return 1

    mb = size_of(STAGING) / 1048576.0
    print("\nstaged %.1f MB, verified readable" % mb)
    print("destination: %s" % dest)
    if not run:
        print("\nDRY RUN. Re-run with --run to send.")
        return 0

    rc = send(dest)
    if rc != 0:
        print("rclone exited %d - nothing was pruned" % rc)
        return rc
    print("sent")
    n = prune(keep)
    print("kept the last %d dated backups%s"
          % (keep, ", pruned %d" % n if n else ""))
    shutil.rmtree(STAGING, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
