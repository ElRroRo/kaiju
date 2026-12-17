"""The daily snapshotter: run every adapter, store what came back, report.

A design decision: meso vintages and option chains have no free history, so
history can only be accumulated forward. Every day this is not running is a day
that cannot be recovered at any price. It runs headless, with no dependency on
any UI existing - see ADR 0001's disjoint writer ownership.

The runner owns storage, error accounting and reporting; adapters own fetching
and asserting. **One dead source must never take the night's ingest down**, so
every adapter is isolated: it fails, it is reported, and the run continues.

Usage:
    python -m kaiju.snapshot                 run once, print a report
    python -m kaiju.snapshot --backfill      pull deep history where cheap
    python -m kaiju.snapshot --only ecb,bis  run named adapters only
"""

import datetime as _dt
import json
import os
import sys
import time
import traceback

from . import adapters, registry, retire, store, transient

STATE_FILE = "snapshot_state.json"

LOCAL_CONFIG = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "kaiju.local.json")


def load_keys():
    """Keys live in a gitignored file, never in the repo and never in code."""
    from . import settings
    return settings.keys()


# A design decision: staleness is measured against each series' OWN cadence,
# never an absolute number of days - five missed prints for a daily series, three
# for weekly, two for monthly. Generous multiples, because a source that is
# merely late must not be called dead.
MISSED_PRINTS = {"D": (5, 1), "W": (3, 7), "M": (2, 31), "Q": (2, 92),
                 "A": (2, 366)}


def staleness(result):
    """Why this series looks to have gone quiet, or None.

    **Change-based, not reference-based.** The first version of this compared
    the newest reference date to today and called 554 of 772 series stale -
    because a monthly series dated by period start is two months behind on the
    day it is published, and lag is not silence. What a design decision actually
    asks is whether the source has *stopped advancing*, so the test is the
    time since this series last gained a new reference period. That signal
    accumulates forward, exactly like the vintages themselves.
    """
    if result.get("n_fetched") == 0:
        return "the fetch returned no observations at all"
    quiet = result.get("quiet_days")
    if quiet is None:
        return None
    rule = MISSED_PRINTS.get((result.get("freq") or "").upper())
    if not rule:
        return None
    misses, days = rule
    # Publication lag on top of the cadence: a monthly print can legitimately
    # arrive six weeks after its period, so silence must clear both.
    allowed = misses * days + {1: 4, 7: 10, 31: 45, 92: 75, 366: 120}[days]
    if quiet > allowed:
        return ("no new period in %d days, past a %s series' allowance of %d"
                % (quiet, result.get("freq"), allowed))
    return None


# How long the nightly job will wait for another writer to finish before giving
# up. DuckDB allows exactly one writer, so a backfill running at 19:00 makes the
# scheduled run fail on the lock - which is a clean failure and still a lost
# night, and a design decision says a lost night is unrecoverable at any price.
# A backfill is minutes to a couple of hours; waiting is strictly better than
# failing, and the wait is reported so it is never mistaken for a fast run.
LOCK_WAIT_SECONDS = 45 * 60
LOCK_POLL_SECONDS = 30


def _connect_waiting(report=None):
    """Open the ingest database, waiting out another writer rather than dying."""
    deadline = time.time() + LOCK_WAIT_SECONDS
    waited = 0
    while True:
        try:
            con = store.connect()
            if waited and report is not None:
                report.append(
                    ("ingest", "waited %d minutes for another writer to "
                               "release the store before starting"
                     % (waited // 60)))
            return con
        except Exception as e:
            # Only a lock is worth waiting on. A missing directory or a corrupt
            # file will not fix itself, and retrying for 45 minutes would turn
            # a clear failure into a silent one.
            if "used by another process" not in str(e) and \
                    "Conflicting lock" not in str(e):
                raise
            if time.time() >= deadline:
                raise
            time.sleep(LOCK_POLL_SECONDS)
            waited += LOCK_POLL_SECONDS


def run(backfill=False, only=None, include_colab=False):
    """`include_colab` is for `colab_series.replay` only: the local machine never fetches a
    Colab-routed source itself (kaiju/remote.py does, on a VM)."""
    notes = []
    con = _connect_waiting(notes)
    adapters.load_all()
    ctx = adapters.Context(con, backfill=backfill, keys=load_keys())
    ctx.notes.extend(notes)     # anything learned before the adapters ran

    results, errors, skipped, stale, unchanged = [], [], [], [], []
    transient_list = []
    names = sorted(adapters.ADAPTERS)
    if only:
        names = [n for n in names if n in set(only)]
        missing = set(only) - set(adapters.ADAPTERS)
        for m in sorted(missing):
            errors.append((m, "no such adapter"))

    # Sources that cannot be reached from this machine are fetched on Colab by kaiju.remote. The
    # nightly does not call them: it says when they last arrived, which is neither a failure nor a
    # reason to stay silent (a problem the remote job could not heal is repeated here).
    remote_names = [n for n in names if n in registry.COLAB_ROUTE]
    if remote_names and not include_colab:
        names = [n for n in names if n not in registry.COLAB_ROUTE]
        from . import remote
        state = remote.load_state()
        for n in remote_names:
            line, overdue, problem = remote.describe(n, state)
            ctx.note(n, line)
            if overdue:
                stale.append((n, overdue))
            if problem:
                ctx.note(n, problem)

    # Retired series stop being fetched. A hundred dead series is a hundred
    # requests a night for data nobody will look at, and the owner has already
    # said these are gone. Read from Parquet, never from the UI's database.
    gone = retire.published_ids()
    gone_codes = set()
    if gone:
        gone_codes = {r[0] for r in con.execute(
            "SELECT source || '\t' || source_code FROM series "
            "WHERE series_id IN (%s)"
            % ",".join(str(int(i)) for i in gone)).fetchall()}
        # ctx.notes, not the local list: that one was already copied into the
        # context above, so appending to it here reached nobody - the skip
        # happened and said nothing, which is the shape of bug this whole
        # reporting channel exists to prevent.
        ctx.note("ingest", "%d retired series are not being fetched"
                 % len(gone))

    # Sources switched off in settings are not fetched, and the report says so:
    # a source that stops arriving must never look like one that died.
    from . import settings
    off = [n for n in names if not settings.source_enabled(n)]
    if off and not only:
        names = [n for n in names if n not in off]
        ctx.note("ingest", "switched off in settings, not fetched: %s"
                 % ", ".join(off))

    def attempt(source_id):
        """Fetch and store one source. Returns its error text, or None.

        Skips (a missing key) and unchanged notes are recorded here; a fetch
        error is returned so the caller can retry it once later (transient.py).
        """
        fn = adapters.ADAPTERS[source_id]
        meta = registry.SOURCES.get(source_id, {})
        n_before = len(results)
        ctx.unchanged_reason = None
        err = None
        # A backfill compares against the whole history, so it primes the whole
        # history. A nightly run compares against a few hundred days and must
        # not, or FRED's daily series back to 1962 land in memory every night.
        store.prime_existing(con, source_id, full=backfill)
        try:
            for s in fn(ctx):
                if gone_codes and (source_id + "\t" + s.code) in gone_codes:
                    continue
                if s.vintages:
                    results.append(store.ingest_vintages(
                        con, source_id, s.code, s.vintages, title=s.title,
                        unit=s.unit, freq=s.freq))
                r = store.ingest(
                    con, source_id, s.code, s.obs, title=s.title, unit=s.unit,
                    freq=s.freq, revising=s.revising,
                    vintage_kind=s.vintage_kind, vintage_date=s.vintage_date,
                    revision_window_days=s.revision_window_days)
                # What this FETCH carried, which is a different question
                # from how much history the store holds. They shared the
                # name `n_obs` and the store's copy lost - a 400-day
                # window overwrote a backfilled 4,635 with 13. Two
                # meanings, two names.
                r["n_fetched"] = len(s.obs)
                results.append(r)
                why = staleness(r)
                if why:
                    stale.append(("%s/%s" % (source_id, s.code), why))
            if len(results) == n_before and ctx.unchanged_reason:
                unchanged.append((source_id, ctx.unchanged_reason))
            elif len(results) == n_before and meta.get("cadence") != "as_needed":
                # An adapter that returns nothing at all is indistinguishable
                # from a dead source, which is exactly what a design decision wants
                # surfaced rather than shrugged off.
                err = "returned no series"
        except adapters.MissingKey as e:
            # Not a failure. A source that needs a credential nobody has
            # supplied should say so once, clearly, and get out of the way.
            skipped.append((source_id, str(e)))
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, e)
        finally:
            # Flush even on failure: a source that died halfway still fetched
            # real observations, and a design decision says a day of history
            # is not recoverable at any price.
            try:
                store.flush(source_id)
            except Exception as e:
                errors.append((source_id + " flush", repr(e)))
        return err

    failed_first = []
    ok_sources = []
    for source_id in names:
        err = attempt(source_id)
        if err is None:
            ok_sources.append(source_id)
        else:
            failed_first.append((source_id, err))

    # One retry, after everything else has run, so a server that hiccuped has
    # had the rest of the night's work to recover in.
    fetch_errors = []
    if failed_first:
        if transient.RETRY_PAUSE_SECONDS:
            time.sleep(transient.RETRY_PAUSE_SECONDS)
        for source_id, first in failed_first:
            err = attempt(source_id)
            if err is None:
                ok_sources.append(source_id)
                ctx.note(source_id, "failed once (%s), succeeded on the same-night retry"
                         % first[:100])
            else:
                fetch_errors.append((source_id, err))

    # Nights-in-a-row accounting. A source counts as failed only after
    # TRANSIENT_NIGHTS consecutive failing nights; until then it is visible
    # as "transient: retrying", never hidden and never counted as failed.
    spath = transient.state_path(STATE_FILE)
    tstate = transient.load(spath)
    today = _dt.date.today()
    for source_id in ok_sources:
        transient.record(tstate, source_id, None, today)
    for source_id, err in fetch_errors:
        status, n = transient.record(tstate, source_id, err, today)
        if status == "failed":
            errors.append((source_id, "failed on %d consecutive nights: %s" % (n, err)))
        else:
            transient_list.append((source_id, "%s; %s" % (transient.describe(n), err)))
    try:
        transient.save(spath, tstate)
    except OSError as e:
        errors.append(("ingest state", repr(e)))

    try:
        store.export_catalog(con)
        store.export_sources(con, registry.summary_rows())
    except Exception as e:
        errors.append(("export", repr(e)))

    return con, results, errors, skipped, stale, unchanged, ctx.notes, transient_list


def report(con, results, errors, skipped, stale=(), unchanged=(), notes=(), transient_list=()):
    ch = [r for r in results if r["status"] != "unchanged"]
    print("series touched   : %d" % len(results))
    print("  changed        : %d" % len(ch))
    print("  unchanged      : %d" % (len(results) - len(ch)))
    print("points appended  : %d" % sum(r["appended"] for r in results))
    print("points revised   : %d" % sum(r["revised"] for r in results))
    print("restatements     : %d" % sum(r["restated"] for r in results))
    s = store.summary(con)
    print("store: %d series | obs_flat %s rows/%s series | obs_rev %s rows/%s series"
          % (s["series"], s["obs_flat"][0], s["obs_flat"][1],
             s["obs_rev"][0], s["obs_rev"][1]))
    if unchanged:
        for name, why in unchanged:
            print("  %-14s %s" % (name, why))
    if notes:
        print("\nNOTES (%d) - neither a series nor a failure:" % len(notes))
        for name, text in notes:
            print("  %-14s %s" % (name, text))
    if skipped:
        print("\nSKIPPED (%d) - needs a key, not a failure:" % len(skipped))
        for name, why in skipped:
            print("  %-14s %s" % (name, why[:150]))
    if stale:
        print("\nSTALE (%d) - measured against each series' own cadence "
              "; a candidate for quarantine, not for trust:"
              % len(stale))
        for name, why in list(stale)[:20]:
            print("  %-30s %s" % (name[:30], why))
        if len(stale) > 20:
            print("  ... and %d more" % (len(stale) - 20))
    if transient_list:
        print("\nTRANSIENT (%d) - failed twice tonight, not yet failed on %d nights "
              "running; visible here and in /api/health, not counted as failed:"
              % (len(transient_list), transient.TRANSIENT_NIGHTS))
        for name, why in transient_list:
            print("  %-14s %s" % (name, why[:200]))
    if errors:
        print("\nERRORS (%d) - a source that fails loudly is working as designed:"
              % len(errors))
        for name, err in errors:
            print("  %-14s %s" % (name, err[:150]))
    return 1 if errors else 0


def main():
    argv = sys.argv[1:]
    only = None
    if "--only" in argv:
        only = argv[argv.index("--only") + 1].split(",")
    try:
        con, results, errors, skipped, stale, unchanged, notes, transient_list = run(
            backfill="--backfill" in argv, only=only)
    except Exception:
        traceback.print_exc()
        return 2
    print("run at %s" % _dt.datetime.now().isoformat(timespec="seconds"))
    return report(con, results, errors, skipped, stale, unchanged, notes, transient_list)


if __name__ == "__main__":
    sys.exit(main())
