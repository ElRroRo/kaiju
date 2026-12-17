"""Run adapters against the live sources WITHOUT touching the store.

    python tools/dry_fetch.py                 every adapter
    python tools/dry_fetch.py portwatch gsw   named adapters only

Each adapter runs exactly as the nightly would run it, except that nothing is
written and conditional GETs are sent without validators (so bulk files download
in full). Adapters that read the store to decide what to fetch (FRED) get the
sync database opened READ-ONLY; if the nightly holds its lock, they fail and
say so. For each source it prints what came back: series, observations, the
latest reference date, notes, and the error if it failed. This is the debug
harness for the sources-and-ingest ticket, and it is safe to point at a store
the nightly is using, because it never opens one for writing.
"""

import datetime as _dt
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import duckdb  # noqa: E402

from kaiju import adapters, net, store  # noqa: E402
from kaiju.snapshot import load_keys  # noqa: E402


class DryContext(adapters.Context):
    """A Context whose conditional GET forgets: no store, no validators."""

    def __init__(self, keys, con=None):
        super().__init__(con=con, backfill=False, keys=keys)

    def cached_get(self, url, **kw):
        return net.get(url, **kw)


def _latest(obs):
    dates = [d for d in obs if isinstance(d, (_dt.date, _dt.datetime))]
    return max(dates) if dates else None


def _readonly():
    try:
        return duckdb.connect(store.SYNC_DB, read_only=True)
    except duckdb.Error as e:
        print("(sync database not readable: %s)" % str(e)[:160])
        return None


def run(source_id, fn, keys, con=None):
    ctx = DryContext(keys, con)
    t0 = time.time()
    n_series = n_obs = 0
    latest, empty = None, 0
    try:
        for s in fn(ctx):
            n_series += 1
            n_obs += len(s.obs)
            if not s.obs:
                empty += 1
            d = _latest(s.obs)
            if d is not None and (latest is None or d > latest):
                latest = d
        err = None
    except adapters.MissingKey as e:
        err = "MISSING KEY: %s" % e
    except Exception as e:  # report every failure, never absorb one
        err = "%s: %s" % (type(e).__name__, str(e)[:300])
        if os.environ.get("KAIJU_DRY_TRACE"):
            traceback.print_exc()
    dt = time.time() - t0
    status = "FAIL" if err else ("UNCHANGED" if ctx.unchanged_reason else "ok")
    print("%-12s %-9s %6.1fs  series=%-6d obs=%-9d latest=%s%s"
          % (source_id, status, dt, n_series, n_obs, latest,
             "  EMPTY=%d" % empty if empty else ""))
    for _, text in ctx.notes:
        print("    note: %s" % text[:240])
    if ctx.unchanged_reason:
        print("    unchanged: %s" % ctx.unchanged_reason)
    if err:
        print("    error: %s" % err)
    sys.stdout.flush()
    return err is None


def main():
    found = adapters.load_all()
    wanted = sys.argv[1:] or sorted(found)
    unknown = [w for w in wanted if w not in found]
    if unknown:
        sys.exit("no adapter named %s; have: %s"
                 % (", ".join(unknown), ", ".join(sorted(found))))
    keys = load_keys()
    con = _readonly()
    bad = [w for w in wanted if not run(w, found[w], keys, con)]
    print("\n%d of %d adapters failed%s"
          % (len(bad), len(wanted), (": " + ", ".join(bad)) if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
