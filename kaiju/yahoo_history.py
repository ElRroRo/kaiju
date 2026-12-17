"""Bitemporal daily price history backfill for the Yahoo Finance universe (W2).

Usage:
    python -m kaiju.yahoo_history [--dry-run] [--start 2001-01-01]
                                  [--tickers KRE,XLF] [--force] [--no-compact]

Why a dedicated loader instead of `kaiju.snapshot --backfill`:
`kaiju/adapters/yahoo.py` fetches Yahoo's `Close` (auto_adjust=False) and lets
`store.ingest` stamp every new point with today's `vintage_date`. On a backfill
that stamps 25 years of history with today's date, so a rewind to any past
date sees nothing at all (ADR 0001).

**Bitemporal split rule.** Yahoo's `Close` is dividend-unadjusted, but it IS
retroactively split-adjusted (measured 2026-11-24 on NVDA 10:1 2024-06-10,
XLE 2:1 2025-12-05, XLF 1231:1000 2016-09-19). The v8 chart endpoint returns
`events.splits` in the same request. For each back-loaded bar on trading day `d`
with Yahoo close `c`:
  1. Un-split `c` by the product of all split ratios strictly after `d` to get
     the as-quoted close on `d`, and store it at `vintage_date = d`.
  2. For each subsequent split on ex-date `s > d`, store the restated post-split
     value at `vintage_date = s`.
Every back-loaded row carries `vintage_kind = "observed"` (never `"published"`)
and today's `ingested_at`, so it is never mistaken for a real-time archive. A
rewind before a split sees the nominal price public then; a rewind on or after
the split sees the continuous post-split series matching live Yahoo capture.
Days already held in `obs_rev` are never altered.

**Terms.** Tier C ("the FRED route", see `kaiju/source_terms.py` "yahoo"):
refuses to run unless `settings.source_enabled("yahoo")` is True. Polite: one
throttled request per ticker via `kaiju.net.get`, resumable via
`yahoo_history_state.json` in `KAIJU_DATA`.

Pure ASCII by project convention.
"""

import datetime as _dt
import glob
import json
import math
import os
import sys
import time
import urllib.parse
import zoneinfo

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import net, settings, store
from .adapters import yahoo

CHART_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/%s"
    "?period1=%d&period2=%d&interval=1d&events=div,splits"
)
DEFAULT_START = _dt.date(2001, 1, 1)
STATE_FILE = "yahoo_history_state.json"
FLUSH_EVERY = 10


def _state_path():
    return os.path.join(store.ROOT, STATE_FILE)


def load_state():
    try:
        with open(_state_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(store.ROOT, exist_ok=True)
    path = _state_path()
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _zone(name):
    """Resolve Yahoo's exchangeTimezoneName; fall back to UTC if absent."""
    if not name:
        return _dt.timezone.utc
    try:
        return zoneinfo.ZoneInfo(name)
    except Exception:
        return _dt.timezone.utc


def parse_chart(payload, ticker, start=DEFAULT_START, today=None):
    """Yahoo v8 chart JSON -> ({ref_date: close}, [(split_date, ratio), ...]).

    Dates are converted in the exchange's own timezone (Sydney ^AXJO timestamps
    sit at 23:00 UTC the previous evening during AEDT, so UTC would shift every
    bar by one day). Today's forming bar and later are dropped.
    """
    today = today or _dt.date.today()
    if not isinstance(payload, dict) or not isinstance(payload.get("chart"), dict):
        raise net.NetError("Yahoo %s: unexpected chart envelope" % ticker)
    chart = payload["chart"]
    if chart.get("error"):
        raise net.NetError("Yahoo %s: API error %r" % (ticker, chart["error"]))
    results = chart.get("result") or []
    if not results or not isinstance(results[0], dict):
        raise net.NetError("Yahoo %s: empty chart result" % ticker)
    res = results[0]
    tz = _zone((res.get("meta") or {}).get("exchangeTimezoneName"))
    timestamps = res.get("timestamp") or []
    quotes = (res.get("indicators") or {}).get("quote") or []
    if not quotes or "close" not in quotes[0]:
        raise net.NetError("Yahoo %s: missing indicators.quote.close" % ticker)
    closes_raw = quotes[0]["close"] or []

    closes = {}
    for ts, val in zip(timestamps, closes_raw):
        if ts is None or val is None:
            continue
        fval = float(val)
        if not math.isfinite(fval):
            continue
        d = _dt.datetime.fromtimestamp(int(ts), tz).date()
        if start <= d < today:
            closes[d] = fval

    splits = []
    raw_splits = (res.get("events") or {}).get("splits") or {}
    for sp in raw_splits.values():
        ts = sp.get("date")
        num = sp.get("numerator")
        den = sp.get("denominator")
        if ts is None or not num or not den:
            continue
        ratio = float(num) / float(den)
        if not math.isfinite(ratio) or ratio <= 0 or abs(ratio - 1.0) < 1e-12:
            continue
        sd = _dt.datetime.fromtimestamp(int(ts), tz).date()
        splits.append((sd, ratio))
    splits.sort(key=lambda x: x[0])
    return closes, splits


def fetch_chart(ticker, start=DEFAULT_START, today=None):
    """Fetch one ticker's full daily chart + split events in a single polite GET."""
    today = today or _dt.date.today()
    # Pad period1 by one day so UTC+10/+11 exchanges do not lose start_date.
    p1_dt = _dt.datetime(start.year, start.month, start.day, tzinfo=_dt.timezone.utc) - _dt.timedelta(days=1)
    p2_dt = _dt.datetime(today.year, today.month, today.day, tzinfo=_dt.timezone.utc) + _dt.timedelta(days=1)
    url = CHART_URL % (urllib.parse.quote(ticker, safe=""), int(p1_dt.timestamp()), int(p2_dt.timestamp()))
    body, _ = net.get(url, timeout=60)
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError as e:
        raise net.NetError("Yahoo %s: invalid JSON: %s" % (ticker, e), url=url)


def build_vintages(closes, splits, existing=None, first_seen=None, today=None):
    """Build `(ref_date, vintage_date, value)` triples for back-loaded Yahoo closes.

    `existing` maps `ref_date -> (min_vintage_date, earliest_value)` already in
    `obs_rev`. Existing dates are never altered: dates at or after `first_seen`
    are skipped untouched, and dates strictly before `first_seen` whose earliest
    stored vintage is after `ref_date` (the initial 1-month snapshot window) get
    a matching earlier vintage at `ref_date` using the store's own value so
    rewinds into that window have no gap and live views stay identical.
    """
    existing = existing or {}
    active_splits = [
        (sd, r) for sd, r in sorted(splits, key=lambda x: x[0])
        if today is None or sd < today
    ]
    triples = []
    for d in sorted(closes):
        if d in existing:
            if first_seen is not None and d < first_seen:
                min_v, val0 = existing[d]
                if min_v > d:
                    triples.append((d, d, float(val0)))
            continue
        c = float(closes[d])
        future = [(sd, r) for sd, r in active_splits if sd > d]
        if not future:
            triples.append((d, d, c))
            continue
        # Product of all splits after `d` recovers the as-quoted nominal close.
        fac = 1.0
        for _sd, r in future:
            fac *= r
        triples.append((d, d, c * fac))
        # Each subsequent split restates earlier bars to the new share scale.
        rem = fac
        for sd, r in future:
            rem /= r
            triples.append((d, sd, c * rem))
    return triples


def _existing_earliest(con, sid):
    """{ref_date: (min_vintage_date, earliest_value)} currently in obs_rev for sid."""
    if not store._has("obs_rev"):
        return {}
    try:
        rows = con.execute(
            """SELECT ref_date, vintage_date, value FROM (
                 SELECT ref_date, vintage_date, value,
                        row_number() OVER (PARTITION BY ref_date
                                           ORDER BY vintage_date ASC, ingested_at ASC) rn
                 FROM read_parquet(?, hive_partitioning=true)
                 WHERE series_id = ?
               ) WHERE rn = 1""",
            [store._glob("obs_rev"), sid]).fetchall()
    except duckdb.Error:
        return {}
    return {r[0]: (r[1], float(r[2])) for r in rows}


def _update_sync_state(con, sid, newest, total_refs):
    """Keep sync_state truthful without clobbering nightly payload_hash/last_advance_at."""
    prev = con.execute(
        "SELECT last_ref_date FROM sync_state WHERE series_id = ?", [sid]).fetchone()
    if prev is None:
        con.execute(
            "INSERT INTO sync_state (series_id, last_ref_date, last_sync_at, payload_hash, "
            "n_obs, consecutive_failures, last_error) VALUES (?, ?, now(), NULL, ?, 0, NULL)",
            [sid, newest, total_refs])
    else:
        keep_ref = prev[0] if (prev[0] is not None and (newest is None or prev[0] >= newest)) else newest
        con.execute(
            "UPDATE sync_state SET last_ref_date = ?, n_obs = ? WHERE series_id = ?",
            [keep_ref, total_refs, sid])


def compact_yahoo():
    """Compact obs_rev/source=yahoo into one sorted Parquet file, verifying row hash first."""
    d = os.path.join(store.ROOT, "obs_rev", "source=yahoo")
    files = sorted(glob.glob(os.path.join(d, "*.parquet")))
    if len(files) < 2:
        return 0, len(files)
    con = duckdb.connect()
    try:
        before = con.execute(
            "SELECT count(*), count(DISTINCT series_id), "
            "       bit_xor(hash(concat_ws('|', series_id, ref_date, vintage_date, value))) "
            "FROM read_parquet(?)", [os.path.join(d, "*.parquet")]).fetchone()
        tables = [pq.read_table(f) for f in files]
        combined = pa.concat_tables(tables, promote_options="default")
        combined = combined.sort_by([("series_id", "ascending"),
                                     ("ref_date", "ascending"),
                                     ("vintage_date", "ascending")])
        tmp = os.path.join(d, "compact-tmp.parquet")
        pq.write_table(combined, tmp, compression="zstd")
        after = con.execute(
            "SELECT count(*), count(DISTINCT series_id), "
            "       bit_xor(hash(concat_ws('|', series_id, ref_date, vintage_date, value))) "
            "FROM read_parquet(?)", [tmp]).fetchone()
        if before != after:
            os.remove(tmp)
            raise RuntimeError("REFUSING to compact obs_rev/yahoo: %r before, %r after" % (before, after))
    finally:
        con.close()
    final = os.path.join(d, "part-compacted.parquet")
    if os.path.exists(final):
        os.remove(final)
    os.replace(tmp, final)
    for f in files:
        if os.path.abspath(f) != os.path.abspath(final) and os.path.exists(f):
            os.remove(f)
    return int(before[0]), len(files)


def load(tickers=None, start=DEFAULT_START, dry_run=False, force=False,
         fetch=None, today=None, compact=True, check_enabled=True, log=print):
    """Back-load Yahoo daily history into the store at `store.ROOT`.

    Returns a summary dict with counts, per-ticker stats and any errors.
    """
    today = today or _dt.date.today()
    if check_enabled and not settings.source_enabled("yahoo"):
        log("yahoo_history: source 'yahoo' is disabled in settings (Tier C); not fetching")
        return {"disabled": True, "loaded": 0, "skipped_done": 0, "rows_added": 0, "errors": []}

    wanted = list(tickers) if tickers is not None else sorted(yahoo.UNIVERSE)
    state = load_state()
    done = state.setdefault("tickers", {})

    if dry_run:
        todo = [t for t in wanted if force or done.get(t, {}).get("status") != "ok"]
        skipped = [t for t in wanted if t not in set(todo)]
        log("yahoo_history --dry-run: %d tickers to fetch, %d already done (start=%s, store=%s)"
            % (len(todo), len(skipped), start.isoformat(), store.ROOT))
        return {"dry_run": True, "start": start.isoformat(), "store": store.ROOT,
                "would_fetch": todo, "skipped_done": len(skipped), "loaded": 0,
                "rows_added": 0, "errors": []}

    t0 = time.time()
    fetcher = fetch or fetch_chart
    con = store.connect()
    loaded = skipped_done = rows_added = 0
    errors = []
    details = {}
    since_flush = 0

    try:
        for t in wanted:
            if not force and done.get(t, {}).get("status") == "ok":
                skipped_done += 1
                continue
            code = yahoo.code_for(t)
            title = "%s, close (Yahoo, %s)" % (yahoo.UNIVERSE.get(t, t), t)
            try:
                payload = fetcher(t, start, today)
                closes, splits = parse_chart(payload, t, start=start, today=today)
            except Exception as e:
                msg = "%s: %s" % (t, str(e)[:160])
                errors.append(msg)
                done[t] = {"status": "error", "error": str(e)[:160],
                           "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
                save_state(state)
                log("yahoo_history ERROR %s" % msg)
                continue

            if not closes:
                msg = "%s: no closes in [%s, %s)" % (t, start, today)
                errors.append(msg)
                done[t] = {"status": "empty", "error": msg,
                           "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
                save_state(state)
                log("yahoo_history EMPTY %s" % msg)
                continue

            sid = store.series_id(con, "yahoo", code, title=title, unit="price",
                                  freq="D", revising=True)
            first_seen = con.execute(
                "SELECT first_seen FROM series WHERE series_id = ?", [sid]).fetchone()[0]
            existing = _existing_earliest(con, sid)
            triples = build_vintages(closes, splits, existing=existing,
                                     first_seen=first_seen, today=today)
            r = store.ingest_vintages(
                con, "yahoo", code, triples, title=title, unit="price",
                freq="D", vintage_kind=store.OBSERVED)
            total_refs = len(set(existing) | set(closes))
            newest = max(closes)
            _update_sync_state(con, sid, newest, total_refs)

            added = int(r["appended"])
            rows_added += added
            loaded += 1
            since_flush += 1
            first_d = min(closes).isoformat()
            last_d = newest.isoformat()
            info = {"status": "ok", "code": code, "first_date": first_d, "last_date": last_d,
                    "days": len(closes), "total_days": total_refs, "splits": len(splits),
                    "rows_added": added,
                    "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
            details[t] = info
            done[t] = info
            if since_flush >= FLUSH_EVERY:
                store.flush("yahoo")
                since_flush = 0
            save_state(state)
            log("yahoo_history %-12s %5d days [%s..%s] splits=%d +%d rows"
                % (t, len(closes), first_d, last_d, len(splits), added))

        store.flush("yahoo")
        compacted_rows = compacted_files = 0
        if compact and rows_added > 0:
            compacted_rows, compacted_files = compact_yahoo()
        store.export_catalog(con)
    finally:
        con.close()

    return {
        "dry_run": False,
        "start": start.isoformat(),
        "store": store.ROOT,
        "loaded": loaded,
        "skipped_done": skipped_done,
        "rows_added": rows_added,
        "compacted_rows": compacted_rows,
        "compacted_files": compacted_files,
        "errors": errors,
        "details": details,
        "seconds": round(time.time() - t0, 1),
    }


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    dry_run = "--dry-run" in argv
    force = "--force" in argv
    compact = "--no-compact" not in argv
    start = DEFAULT_START
    tickers = None
    it = iter(argv)
    for a in it:
        if a == "--start":
            start = _dt.date.fromisoformat(next(it))
        elif a == "--tickers":
            tickers = [x.strip() for x in next(it).split(",") if x.strip()]
    res = load(tickers=tickers, start=start, dry_run=dry_run, force=force, compact=compact)
    summary = {k: v for k, v in res.items() if k != "details"}
    print(json.dumps(summary, indent=2, default=str))
    if res.get("disabled"):
        return 2
    return 1 if res.get("errors") else 0


if __name__ == "__main__":
    sys.exit(main())
