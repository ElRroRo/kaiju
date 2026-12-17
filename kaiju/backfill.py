"""History for the concept map: fill a source over a date range ().

    python -m kaiju.backfill windows                       the five episode windows
    python -m kaiju.backfill run SOURCE START END [--dry-run] [--workers N]
    python -m kaiju.backfill episodes SOURCE [--dry-run]   every episode window
    python -m kaiju.backfill status

The daily capture (`kaiju.capture`) keeps up with today; this fills the past.
It reuses each source's own ingest path, never a second parser, and keeps its
own state (`text/backfill_state.json`), so it never moves the capture's
bookkeeping. Every finished day is recorded, so a stopped run resumes where it
left off, and documents already stored are skipped by id.

**The episode windows.** The five acceptance episodes (#57) each get 120 days
before the episode month and 45 after it: enough for "what was knowable then"
on the day and for the themes that build up before it.

**Sources.**
- `sec_8k`: every 8-K and 8-K/A from SEC's daily form index, stored from its
  header file alone (`edgar.ingest_header`): items, filer and time, no text.
- `sec_periodic`: the Item 1A and MD&A sections of every 10-K, 10-K405 and
  10-Q on SEC's daily form index, from the complete submission
  (`periodic.ingest_submission`); the sections are cached gzipped.
- `govinfo`, `congress`: key-gated (api.data.gov key); "skipped" with the reason until one is set.
- `doj_press`: the day's DOJ press releases (title, teaser, link); none before 2009-01-05.
- `federal_register`: the day's issue, through the capture's own job.
- `gdelt`: headline records sampled hourly. GKG 2.1 files begin in 2015
  (`GDELT_FIRST`); an earlier day is reported as before the source existed.
- `fed_text`: FOMC statements and minutes and Beige Books for the years a
  range touches (`fed.ingest_history`).

Pure ASCII by project convention.
"""

import concurrent.futures as _cf
import datetime as _dt
import json
import os
import sys
import time

from . import textstore

EPISODES = ("2001-06", "2008-09", "2011-08", "2020-03", "2022-06")
BEFORE_DAYS, AFTER_DAYS = 120, 45
DOJ_FIRST = _dt.date(2009, 1, 5)          # oldest release the API returns (checked 2026-11-04)
GDELT_FIRST = _dt.date(2015, 2, 18)     # first GKG 2.1 files ~22:00 that day; 2015-02-01 answers 416 (checked 2026-11-04)


def window(episode):
    """'2008-09' -> (first day - 120 days, last day + 45 days)."""
    y, m = (int(x) for x in episode.split("-"))
    first = _dt.date(y, m, 1)
    nxt = _dt.date(y + (m == 12), m % 12 + 1, 1)
    return first - _dt.timedelta(days=BEFORE_DAYS), nxt - _dt.timedelta(days=1) + _dt.timedelta(days=AFTER_DAYS)


def windows():
    return {e: window(e) for e in EPISODES}


# ---- state ---------------------------------------------------------------------

def _state_path():
    return os.path.join(textstore.root(), "backfill_state.json")


def load_state():
    try:
        with open(_state_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state, source=None):
    """Write the state. With `source`, only that source's entry is replaced in
    the file as it is NOW, under a lock: two backfills (say 8-Ks and the
    Federal Register) run at once and each would otherwise overwrite the
    other's progress (found 2026-11-04: a shared temp name crashed one run)."""
    from . import filelock
    os.makedirs(textstore.root(), exist_ok=True)
    with open(_state_path() + ".lock", "w") as lk:
        filelock.lock(lk)
        if source is not None:
            current = load_state()
            current[source] = state.get(source, {})
            state = current
        tmp = "%s.%d.tmp" % (_state_path(), os.getpid())
        with open(tmp, "w") as f:
            json.dump(state, f, indent=1, sort_keys=True, default=str)
        os.replace(tmp, _state_path())


def _days(start, end):
    d = start
    while d <= end:
        yield d
        d += _dt.timedelta(days=1)


def known_ids(source=None):
    con = textstore.view(events=False)
    if source:
        return {r[0] for r in con.execute("SELECT doc_id FROM raw_documents WHERE source = ?", [source]).fetchall()}
    return {r[0] for r in con.execute("SELECT doc_id FROM raw_documents").fetchall()}


# ---- per-source day runners ----------------------------------------------------------
# Each takes (day, known, ctx) and returns (status, info). `ctx` carries the
# shared spine index and the worker count. Dry runs report what would be fetched.

def day_sec_8k(day, known, ctx, dry_run=False, list_fn=None, fetch_fn=None, full_fn=None):
    from .textsources import edgar
    list_fn = list_fn or edgar.list_8k
    fetch_fn = fetch_fn or edgar.fetch_header
    filings = list_fn(day)
    todo = [f for f in filings if "sec:" + f["path"].rsplit("/", 1)[-1].replace(".txt", "") not in known]
    if dry_run:
        return "dry_run", {"listed": len(filings), "would_fetch": len(todo)}
    raws, errors = {}, []

    def get(path):
        # Some 2001 filings have no .hdr.sgml (HTTP 404); their complete
        # submission is small then, and parse_submission reads its header.
        try:
            return "hdr", fetch_fn(path)
        except Exception as e:
            if "404" not in str(e) or full_fn is None:
                raise
            return "full", full_fn(path)

    full_fn = (edgar.fetch_submission if fetch_fn is edgar.fetch_header else None) if full_fn is None else full_fn
    missing = []
    with _cf.ThreadPoolExecutor(max_workers=ctx.get("workers", 8)) as ex:
        futs = {ex.submit(get, f["path"]): f["path"] for f in todo}
        for fut in _cf.as_completed(futs):
            try:
                raws[futs[fut]] = fut.result()
            except Exception as e:
                # Listed in the index but gone from EDGAR under every path
                # (header, flat .txt, folder): ~130 such 2001 filings. A fact
                # about the source, not a failure to retry.
                if "404" in str(e) and full_fn is not None:
                    missing.append(futs[fut])
                else:
                    errors.append("%s: %s" % (futs[fut], str(e)[:120]))
    n = 0
    with textstore.batch():
        for path in sorted(raws):
            try:
                kind, raw = raws[path]
                floor = edgar.ET_START(day)
                if kind == "hdr":
                    edgar.ingest_header(raw, index=ctx.get("index"), not_before=floor)
                else:
                    edgar.ingest_submission_metadata(raw, index=ctx.get("index"), not_before=floor)
                n += 1
            except Exception as e:
                errors.append("%s: %s" % (path, str(e)[:120]))
    return ("ok" if not errors else "partial"), {"listed": len(filings), "new": n, "errors": len(errors),
                                                 "missing_on_edgar": len(missing), "missing": missing[:20],
                                                 "first_errors": errors[:5]}


def day_sec_periodic(day, known, ctx, dry_run=False, list_fn=None, fetch_fn=None):
    """10-K, 10-K405 and 10-Q sections for one day (risk factors, MD&A). Unlike
    the 8-K backfill this needs each COMPLETE submission (the sections are in
    the body, not the header): median 0.7 MB, up to 36 MB, so results are
    ingested as they arrive instead of all being held in memory."""
    from .textsources import periodic
    list_fn = list_fn or periodic.list_periodic
    fetch_fn = fetch_fn or periodic.fetch_head
    filings = list_fn(day)
    todo = [f for f in filings if "sec:" + f["path"].rsplit("/", 1)[-1].replace(".txt", "") not in known]
    if dry_run:
        return "dry_run", {"listed": len(filings), "would_fetch": len(todo)}
    errors, n = [], 0
    with textstore.batch(), _cf.ThreadPoolExecutor(max_workers=ctx.get("workers", 8)) as ex:
        futs = {ex.submit(fetch_fn, f["path"]): f["path"] for f in todo}
        for fut in _cf.as_completed(futs):
            path = futs[fut]
            try:
                periodic.ingest_submission(fut.result(), index=ctx.get("index"),
                                           refetch=lambda p=path: periodic.fetch_submission(p), index_day=day)
                n += 1
            except Exception as e:
                errors.append("%s: %s" % (path, str(e)[:120]))
    return ("ok" if not errors else "partial"), {"listed": len(filings), "new": n, "errors": len(errors),
                                                 "first_errors": errors[:5]}


def day_federal_register(day, known, ctx, dry_run=False):
    from . import capture
    if dry_run:
        return "dry_run", {"would_fetch": 1}
    return capture.job_federal_register(day, known, index=ctx.get("index"))


def day_doj_press(day, known, ctx, dry_run=False, fetch=None):
    """DOJ press releases dated `day` (title, teaser, link). The API starts on
    2009-01-05: an earlier day is reported as before the source existed."""
    from .textsources import doj
    if day < DOJ_FIRST:
        return "before_source", {"reason": "the DOJ press-release API begins %s" % DOJ_FIRST}
    if dry_run:
        return "dry_run", {"would_fetch": 1}
    rows = [r for r in doj.fetch_day(day, fetch=fetch) if "doj:" + r["uuid"] not in known]
    n = doj.ingest(rows, index=ctx.get("index")) if rows else 0
    return "ok", {"new": n}


def _day_keyed(mod_name, day, known, ctx, dry_run, fetch, first_doc_prefix, id_of):
    from .textsources import apikeyed
    import importlib
    mod = importlib.import_module("kaiju.textsources." + mod_name)
    service = "govinfo" if mod_name == "govinfo" else "congress"
    try:
        apikeyed.key_for(service) if fetch is None else None
    except apikeyed.MissingKey as e:
        return "skipped", {"reason": str(e)}
    if dry_run:
        return "dry_run", {"would_fetch": 1}
    rows = [r for r in mod.fetch_day(day, fetch=fetch) if id_of(r) not in known]
    return "ok", {"new": mod.ingest(rows, index=ctx.get("index")) if rows else 0}


def day_govinfo(day, known, ctx, dry_run=False, fetch=None):
    """GovInfo packages issued on `day`. KEY-GATED: "skipped" with the reason until a key is configured."""
    return _day_keyed("govinfo", day, known, ctx, dry_run, fetch, "govinfo:", lambda p: "govinfo:" + p["packageId"])


def day_congress(day, known, ctx, dry_run=False, fetch=None):
    """Congress.gov bills updated on `day`. KEY-GATED. A past window returns each bill's CURRENT latest action,
    not the actions of that day; govinfo BILLS is the dated history."""
    from .textsources import congress
    return _day_keyed("congress", day, known, ctx, dry_run, fetch, "congress:",
                      lambda b: "congress:%s:%s" % (congress.bill_id(b), (b.get("latestAction") or {}).get("actionDate")))


def day_gdelt(day, known, ctx, dry_run=False, step_minutes=60):
    from .textsources import gdelt
    if day < GDELT_FIRST:
        return "before_source", {"reason": "GDELT GKG 2.1 begins %s" % GDELT_FIRST}
    if dry_run:
        return "dry_run", {"would_fetch": 24 * 60 // step_minutes}
    n = gdelt.ingest_day(day, step_minutes=step_minutes)
    return "ok", {"new": n}


def _fed_history(start, end, known, log):
    from .textsources import fed
    return fed.ingest_history(start, end, known=known, log=log)


DAY_RUNNERS = {"sec_8k": day_sec_8k, "sec_periodic": day_sec_periodic, "doj_press": day_doj_press,
               "govinfo": day_govinfo, "congress": day_congress,
               "federal_register": day_federal_register, "gdelt": day_gdelt}
# Sources filled a range at a time: name -> f(start, end, known, log) -> counts.
# The source name is the `source` column its documents carry.
def _module_history(name):
    def run_history(start, end, known, log):
        import importlib
        from . import spine
        mod = importlib.import_module("kaiju.textsources." + name)
        try:
            index = spine.load_index()
        except Exception:
            index = None
        return mod.history(start, end, known=known, index=index)
    return run_history


def _plain_history(module, func="history"):
    def run_history(start, end, known, log):
        import importlib
        return getattr(importlib.import_module("kaiju.textsources." + module), func)(start, end, known=known)
    return run_history


RANGE_RUNNERS = {"fed_text": _fed_history}
for _n in ("xbrl_org", "infofin", "edinet", "dart", "openfda", "clinicaltrials", "usitc_hts", "usgs_quakes",
           "wikipedia_events", "regulations"):
    RANGE_RUNNERS[_n] = _module_history(_n)
for _n in ("europarl", "eurlex", "ted", "legislation_uk", "statcan", "cbs_speeches", "yahoo_actions", "dart_snapshot",
           "fdic_failures", "fdic_press", "fed_press", "treasury_press", "fda_press"):
    RANGE_RUNNERS[_n] = _plain_history(_n)
RANGE_RUNNERS.update({"ecb_speeches": _plain_history("ecb"), "bis_speeches": _plain_history("bis"),
                      "boe_text": _plain_history("boe"), "boc_text": _plain_history("boc"),
                      "fed_transcripts": _plain_history("fed", "ingest_transcripts")})
# A runner whose documents carry another `source` value (for the known-id check).
SOURCE_COLUMN = {"fed_transcripts": "fed_text"}
RANGE_SOURCES = tuple(RANGE_RUNNERS)
SOURCES = tuple(DAY_RUNNERS) + RANGE_SOURCES


def _context(workers):
    from . import spine
    try:
        index = spine.load_index()
    except Exception:
        index = None
    return {"index": index, "workers": workers}


def _wait_for_capture(log=print):
    """Until the writer lock is on main, the daily capture (run from main) does
    not take it: wait while its systemd unit is running. Read-only check."""
    import shutil
    import subprocess
    if not shutil.which("systemctl"):
        return
    waited = False
    while subprocess.run(["systemctl", "--user", "is-active", "--quiet", "kaiju-capture.service"]).returncode == 0:
        if not waited:
            log("capture is running; waiting")
            waited = True
        time.sleep(30)


def run(source, start, end, dry_run=False, workers=8, runners=None, ctx=None, log=print):
    """Fill one source over [start, end]. Returns a summary dict."""
    end = min(end, _dt.date.today() - _dt.timedelta(days=1))
    if source in RANGE_SOURCES:
        return run_range(source, start, end, dry_run=dry_run, log=log)
    runner = (runners or DAY_RUNNERS)[source]
    state = load_state()
    done = state.setdefault(source, {}).setdefault("days", {})
    ctx = ctx if ctx is not None else _context(workers)
    known = known_ids(source)
    totals = {"days": 0, "skipped_done": 0, "new": 0, "errors": 0, "would_fetch": 0, "failed_days": []}
    t0 = time.time()
    for day in _days(start, end):
        key = day.isoformat()
        if not dry_run and done.get(key, {}).get("status") in ("ok", "before_source"):
            totals["skipped_done"] += 1
            continue
        try:
            if dry_run:
                status, info = runner(day, known, ctx, dry_run=True)
            else:
                if ctx.get("wait_for_capture", True) and runners is None:
                    _wait_for_capture(log)
                # No lock here: each append writes its own new part file, so
                # writers can run side by side. Only compaction (below) must be
                # alone. Holding the lock per day serialised every backfill
                # behind one long range fetch (2026-11-04).
                status, info = runner(day, known, ctx, dry_run=False)
        except Exception as e:
            status, info = "failed", {"error": "%s: %s" % (type(e).__name__, str(e)[:200])}
        totals["days"] += 1
        totals["new"] += info.get("new") or 0
        totals["errors"] += info.get("errors") or 0
        totals["would_fetch"] += info.get("would_fetch") or 0
        if status in ("failed", "partial"):
            totals["failed_days"].append(key)
        if not dry_run:
            done[key] = {"status": status, **{k: v for k, v in info.items() if k != "first_errors"},
                         **({"first_errors": info["first_errors"]} if info.get("first_errors") else {}),
                         "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
            save_state(state, source)
        log("%s %s %s %s" % (source, key, status, {k: v for k, v in info.items() if k != "first_errors"}))
    if not dry_run:
        with textstore.writer_lock():
            for table in ("documents", "mentions"):
                textstore.compact(table)
    totals["seconds"] = round(time.time() - t0, 1)
    return totals


def run_range(source, start, end, dry_run=False, log=print):
    years = list(range(start.year, end.year + 1))
    if dry_run:
        return {"years": years}
    state = load_state()
    st = state.setdefault(source, {}).setdefault("ranges", {})
    key = "%s..%s" % (start, end)
    if key in st and not st[key].get("errors"):
        log("%s %s already done: %s" % (source, key, st[key]))
        return {"skipped_done": key}
    res = RANGE_RUNNERS[source](start, end, known_ids(SOURCE_COLUMN.get(source, source)), log)
    st["%s..%s" % (start, end)] = {**{k: v for k, v in res.items() if k != "first_errors"},
                                   "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
    save_state(state, source)
    with textstore.writer_lock():
        for table in ("documents", "mentions"):
            textstore.compact(table)
    return res


def load_gdelt(path, batch=20000, log=print):
    """Store the records a Colab GDELT history job wrote (JSON lines, gzipped),
    through gdelt.rows_for, skipping ids already stored. Returns counts."""
    import gzip
    from .textsources import gdelt
    known = known_ids("gdelt")
    n_new = n_seen = 0
    buf = []

    def flush():
        nonlocal n_new
        if not buf:
            return
        docs, mentions = gdelt.rows_for(buf)
        with textstore.batch():
            textstore.append("documents", docs)
            textstore.append("mentions", mentions)
        n_new += len(docs)
        buf.clear()

    with gzip.open(path, "rt") as f:
        for line in f:
            r = json.loads(line)
            n_seen += 1
            if "gdelt:" + r["gkg_id"] in known:
                continue
            buf.append(r)
            if len(buf) >= batch:
                flush()
                log("gdelt load: %d stored" % n_new)
    flush()
    with textstore.writer_lock():
        for table in ("documents", "mentions"):
            textstore.compact(table)
    return {"read": n_seen, "new": n_new}


def merge_store(other_root, log=print, chunk=20000):
    """Merge documents, mentions and text cache from another text store (a
    `text/` folder built elsewhere, e.g. by a Colab job running this backfill)
    into this one. Rows whose doc_id is already here are skipped; cache files
    already here are kept. Returns counts."""
    import glob
    import shutil
    import pyarrow.parquet as pq
    known = known_ids()
    out = {"documents": 0, "mentions": 0, "cache_files": 0}
    new_docs = set()
    for table in ("documents", "mentions"):
        rows = []
        for part in sorted(glob.glob(os.path.join(other_root, table, "*.parquet"))):
            for r in pq.read_table(part).to_pylist():
                if r["doc_id"] in known and r["doc_id"] not in new_docs:
                    continue
                if table == "documents":
                    new_docs.add(r["doc_id"])
                rows.append(r)
                if len(rows) >= chunk:
                    out[table] += textstore.append(table, rows)
                    rows = []
        if rows:
            out[table] += textstore.append(table, rows)
        log("merge %s: %d rows" % (table, out[table]))
    for src in glob.glob(os.path.join(other_root, "cache", "*", "*")):
        dst = os.path.join(textstore.root(), os.path.relpath(src, other_root))
        if not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            out["cache_files"] += 1
    with textstore.writer_lock():
        for table in ("documents", "mentions"):
            textstore.compact(table)
    return out


def edgar_ny_start(day):
    from .textsources import edgar
    return edgar.ET_START(day)


def coverage():
    """Documents per source and episode window, read from the store."""
    con = textstore.view(events=False)
    out = {}
    for ep, (a, b) in windows().items():
        rows = con.execute(
            "SELECT source, count(*) FROM docs WHERE published_at >= ? AND published_at < ? GROUP BY source",
            # New York days, the convention every source's published_at uses:
            # a deadline day's end-of-day filings are 04:59 UTC the next day.
            [edgar_ny_start(a), edgar_ny_start(b + _dt.timedelta(days=1))]).fetchall()
        out[ep] = dict(rows)
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    dry = "--dry-run" in argv
    workers = 8
    args = []
    it = iter(argv)
    for a in it:
        if a == "--workers":
            workers = int(next(it))
        elif not a.startswith("--"):
            args.append(a)
    if not args or args[0] == "windows":
        for e, (a, b) in windows().items():
            print(e, a, b)
        return 0
    if args[0] == "status":
        print(json.dumps(coverage(), indent=1, default=str))
        return 0
    if args[0] == "run":
        src, a, b = args[1], _dt.date.fromisoformat(args[2]), _dt.date.fromisoformat(args[3])
        print(json.dumps(run(src, a, b, dry_run=dry, workers=workers), default=str))
        return 0
    if args[0] == "episodes":
        src = args[1]
        for e, (a, b) in windows().items():
            res = run(src, a, b, dry_run=dry, workers=workers)
            print("EPISODE", e, json.dumps(res, default=str), flush=True)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
