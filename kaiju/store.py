"""Bitemporal observation store. Implements docs/adr/0001-bitemporal-store.md.

Owned by the ingest process. Writes Parquet plus its own DuckDB sync database;
never touches the UI's metadata database. Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import os

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = os.environ.get("KAIJU_DATA", os.path.expanduser(os.path.join("~", "kaiju-data")))
SYNC_DB = os.path.join(ROOT, "kaiju_sync.duckdb")

# vintage_kind
PUBLISHED = "published"   # the source dated this revision itself
OBSERVED = "observed"     # Kaiju noticed the change; true publication time unknown


def _dirs():
    for sub in ("obs_flat", "obs_rev", "restatements"):
        os.makedirs(os.path.join(ROOT, sub), exist_ok=True)


def connect():
    """Open (and if needed initialise) the ingest-owned sync database."""
    _dirs()
    con = duckdb.connect(SYNC_DB)
    con.execute("""
        CREATE TABLE IF NOT EXISTS series (
            series_id     INTEGER PRIMARY KEY,
            source        VARCHAR NOT NULL,
            source_code   VARCHAR NOT NULL,
            title         VARCHAR,
            unit          VARCHAR,
            freq          VARCHAR,
            revising      BOOLEAN NOT NULL DEFAULT FALSE,
            first_seen    DATE,
            UNIQUE (source, source_code)
        )""")
    con.execute("""
        CREATE TABLE IF NOT EXISTS sync_state (
            series_id       INTEGER PRIMARY KEY,
            last_ref_date   DATE,
            last_sync_at    TIMESTAMP,
            payload_hash    VARCHAR,
            n_obs           INTEGER,
            consecutive_failures INTEGER DEFAULT 0,
            last_error      VARCHAR
        )""")
    # When the series last gained a NEW reference period. Staleness is a
    # change-based test: "has this source gone quiet",
    # not "is the newest reference date old", because a monthly series dated
    # by period start is two months behind on the day it is published.
    try:
        con.execute("ALTER TABLE sync_state ADD COLUMN last_advance_at TIMESTAMP")
    except duckdb.Error:
        pass
    # Conditional-GET state for whole-file sources that have no incremental
    # endpoint (DOL ETA-539, EPU). Ingest-owned, so it belongs here rather than
    # in the UI's metadata database - ADR 0001, disjoint writer ownership.
    con.execute("""
        CREATE TABLE IF NOT EXISTS http_cache (
            url            VARCHAR PRIMARY KEY,
            etag           VARCHAR,
            last_modified  VARCHAR,
            fetched_at     TIMESTAMP,
            body_bytes     BIGINT
        )""")
    return con


def http_cache_get(con, url):
    """Return (etag, last_modified) previously seen for this URL, or (None, None)."""
    row = con.execute(
        "SELECT etag, last_modified FROM http_cache WHERE url=?", [url]).fetchone()
    return (row[0], row[1]) if row else (None, None)


def http_cache_put(con, url, etag, last_modified, body_bytes):
    con.execute("DELETE FROM http_cache WHERE url=?", [url])
    con.execute("INSERT INTO http_cache VALUES (?,?,?,now(),?)",
                [url, etag, last_modified, body_bytes])


def series_id(con, source, source_code, title=None, unit=None, freq=None,
              revising=False):
    """Resolve a natural key to a stable surrogate id, creating it if new."""
    row = con.execute(
        "SELECT series_id FROM series WHERE source=? AND source_code=?",
        [source, source_code]).fetchone()
    if row:
        return row[0]
    nxt = con.execute("SELECT coalesce(max(series_id),0)+1 FROM series").fetchone()[0]
    con.execute(
        "INSERT INTO series VALUES (?,?,?,?,?,?,?,?)",
        [nxt, source, source_code, title, unit, freq, revising, _dt.date.today()])
    return nxt


# Writes are batched per (source, layer) and flushed once per adapter, rather
# than once per series. Writing a file per series produced 2,285 files for one
# run and would have added ~2,600 a night: DuckDB pays that on every read, the
# row groups are far too small to prune on, and the cost grows forever. One
# file per source per run keeps the layer readable.
_pending = {}


def _write(subdir, source, table):
    """Queue a table for this source's next flush."""
    _pending.setdefault((source, subdir), []).append(table)


def flush(source=None):
    """Write queued rows out as one Parquet file per (source, layer)."""
    keys = [k for k in list(_pending)
            if source is None or k[0] == source]
    written = 0
    for key in keys:
        tables = _pending.pop(key, None)
        if not tables:
            continue
        src, subdir = key
        d = os.path.join(ROOT, subdir, "source=" + src)
        os.makedirs(d, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%dT%H%M%S%f")
        combined = pa.concat_tables(tables)
        # Sorted by series then reference date so row-group statistics can
        # actually prune - ADR 0001 chose sort order plus statistics over
        # finer partitioning, and unsorted rows would forfeit both.
        # Sort by whatever of the key columns this layer actually has. The
        # restatements layer has no ref_date - it is keyed by detected_at - so
        # a hardcoded sort key made flushing it fail after the observations
        # around it had already been written.
        keys = [(c, "ascending") for c in ("series_id", "ref_date")
                if c in combined.schema.names]
        if keys:
            combined = combined.sort_by(keys)
        pq.write_table(combined, os.path.join(d, "part-%s.parquet" % stamp),
                       compression="zstd")
        written += combined.num_rows
    return written


def _glob(subdir):
    return os.path.join(ROOT, subdir, "**", "*.parquet").replace("\\", "/")


def _empty_or_raise(subdir):
    """After a failed read: a layer with no files yet is genuinely empty; any other failure is raised.

    Reading an existing but unreadable file as "nothing stored" would make the next ingest rewrite every
    point at today's vintage and report revisions that never happened.
    """
    import glob
    if any(glob.iglob(os.path.join(ROOT, subdir, "**", "*.parquet"), recursive=True)):
        raise
    return {}


# One primed cache per (source, layer), so a run does one Parquet scan per
# source instead of one per series. Without it, ingesting 1,656 World Bank
# series meant 1,656 full scans of the observation layer, and the nightly job
# got slower every time the store grew - the cost lands on the thing locked
# a design decision says must never be missed.
_primed = {}


# How far back an incremental run primes. Every adapter's incremental window is
# far inside this - FRED asks for 400 days, USDM 730, CFTC 160 weeks - and a
# full-history prime is what a nightly run cannot afford once a source holds
# millions of points. FRED alone carries H.15 daily back to 1962; priming that
# in Python dictionaries is gigabytes for a comparison against a 400-day
# payload. `_horizon` records what was primed, and `ingest` re-reads a single
# series from Parquet when a payload reaches back past it - so the bound is a
# performance choice and never a correctness one.
PRIME_YEARS = 6
_horizon = {}


def prime_existing(con, source, full=False):
    """Load stored values for one source's series in a single pass.

    `full` primes the entire history, which is what a backfill needs and what a
    nightly run must not do.
    """
    since = None if full else (_dt.date.today()
                               - _dt.timedelta(days=365 * PRIME_YEARS))
    for subdir in ("obs_flat", "obs_rev"):
        key = (source, subdir)
        if key in _primed:
            continue
        cache = {}
        args = [_glob(subdir), source]
        clause = ""
        if since is not None:
            clause = " AND ref_date >= ?"
            args.append(since)
        try:
            if subdir == "obs_rev":
                q = """SELECT series_id, ref_date, value FROM (
                         SELECT series_id, ref_date, value, row_number() OVER
                           (PARTITION BY series_id, ref_date
                            ORDER BY vintage_date DESC, ingested_at DESC) rn
                         FROM read_parquet(?, hive_partitioning=true)
                         WHERE source = ?%s) WHERE rn = 1""" % clause
            else:
                q = ("SELECT series_id, ref_date, value FROM "
                     "read_parquet(?, hive_partitioning=true) "
                     "WHERE source = ?%s" % clause)
            for sid, d, v in con.execute(q, args).fetchall():
                cache.setdefault(sid, {})[d] = v
        except duckdb.Error:
            cache = _empty_or_raise(subdir)
        _primed[key] = cache
        _horizon[key] = since


def _cache_put(source, subdir, sid, mapping):
    """Keep the primed cache truthful after a write.

    Without this, a series promoted into the revising layer mid-run would look
    empty on the re-read and every point would be rewritten at today's vintage
    - inflating the store and reporting revisions that never happened.
    """
    cache = _primed.get((source, subdir))
    if cache is not None:
        cache.setdefault(sid, {}).update(mapping)


def _existing(con, sid, subdir, oldest=None):
    """Latest known value per ref_date for one series, or {} if nothing stored.

    `oldest` is the earliest reference date the caller is about to compare
    against. When it predates what was primed, the cache cannot answer and a
    targeted read replaces it - otherwise an observation older than the primed
    horizon would look brand new, be rewritten at today's vintage, and be
    reported as a revision that never happened.
    """
    have_layer, deep_enough = False, True
    for (src, sub), cache in _primed.items():
        if sub != subdir:
            continue
        have_layer = True
        h = _horizon.get((src, sub))
        if h is not None and oldest is not None and oldest < h:
            deep_enough = False
            continue
        if sid in cache:
            return cache[sid]
    # A primed but absent series is genuinely empty - as long as the prime went
    # back far enough to say so.
    if have_layer and deep_enough:
        return {}
    path = _glob(subdir)
    try:
        if subdir == "obs_rev":
            q = """SELECT ref_date, value FROM (
                     SELECT ref_date, value, row_number() OVER
                       (PARTITION BY ref_date ORDER BY vintage_date DESC, ingested_at DESC) rn
                     FROM read_parquet(?, hive_partitioning=true)
                     WHERE series_id = ?) WHERE rn = 1"""
        else:
            q = ("SELECT ref_date, value FROM read_parquet(?, hive_partitioning=true) "
                 "WHERE series_id = ?")
        return {r[0]: r[1] for r in con.execute(q, [path, sid]).fetchall()}
    except duckdb.Error:
        return _empty_or_raise(subdir)


def payload_hash(obs):
    h = hashlib.sha256()
    for d, v in sorted(obs.items()):
        h.update(("%s=%r;" % (d, v)).encode("ascii"))
    return h.hexdigest()[:32]


def ingest(con, source, source_code, obs, title=None, unit=None, freq=None,
           revising=False, vintage_kind=OBSERVED, revision_window_days=None,
           vintage_date=None):
    """Store one series' observations. `obs` maps date -> float.

    Returns a dict describing what happened. Only *changed* points are written -
    this is the sparse revision storage that keeps the store small (ADR 0001).
    """
    sid = series_id(con, source, source_code, title, unit, freq, revising)
    rev = con.execute("SELECT revising FROM series WHERE series_id=?",
                      [sid]).fetchone()[0]

    ph = payload_hash(obs)
    prev = con.execute(
        "SELECT payload_hash, last_ref_date, last_advance_at FROM sync_state "
        "WHERE series_id=?", [sid]).fetchone()
    newest = max(obs) if obs else None
    advanced = bool(newest and (not prev or prev[1] is None or newest > prev[1]))
    quiet_days = None
    if prev and prev[2] is not None and not advanced:
        quiet_days = (_dt.datetime.now() - prev[2]).days
    if prev and prev[0] == ph:
        con.execute("UPDATE sync_state SET last_sync_at=now() WHERE series_id=?", [sid])
        return {"series": source_code, "status": "unchanged", "appended": 0,
                "revised": 0, "restated": 0, "advanced": False,
                "quiet_days": quiet_days, "freq": freq}

    subdir = "obs_rev" if rev else "obs_flat"
    # The earliest date this payload will be compared against decides whether
    # the primed cache is deep enough to answer at all.
    oldest = min(obs) if obs else None
    have = _existing(con, sid, subdir, oldest)

    appended, revised = {}, {}
    for d, v in obs.items():
        if d not in have:
            appended[d] = v
        elif have[d] != v and not (have[d] != have[d] and v != v):     # NaN == NaN here: not a revision
            revised[d] = v

    restated = 0
    today = _dt.date.today()
    # A source that dates its own release (SNB's PublishingDate, IMF's dated
    # vintage dataflows) gives a genuinely `published` vintage. Stamping those
    # with today's date instead would throw away the one thing that makes them
    # epistemically stronger than everything else in the store.
    stamp = vintage_date or today
    if vintage_kind == PUBLISHED and vintage_date is None:
        raise ValueError(
            "vintage_kind=published needs the date the source published it; "
            "without one it is only `observed`")

    # A value change on a series declared non-revising is a silent restatement.
    # ADR 0001 makes that a one-way door: promote it into the revising layer.
    if revised and not rev:
        con.execute("UPDATE series SET revising=TRUE WHERE series_id=?", [sid])
        rev, subdir = True, "obs_rev"
        first_seen = con.execute(
            "SELECT first_seen FROM series WHERE series_id=?", [sid]).fetchone()[0]
        _migrate_to_rev(con, sid, have, first_seen or today)
        have = _existing(con, sid, subdir, oldest)

    if revised:
        cutoff = None
        if revision_window_days is not None:
            cutoff = today - _dt.timedelta(days=revision_window_days)
        # A source that dates its own revisions has no *silent* restatements
        # to report. Loading ALFRED's first prints logged 4,696 of them in one
        # run - every one a revision FRED had published openly and dated. The
        # alarm exists for a source that changes history without saying so.
        silent = {} if vintage_kind == PUBLISHED else {
            d: v for d, v in revised.items()
            if cutoff is not None and d < cutoff}
        if silent or vintage_kind == OBSERVED:
            restated = len(silent) if silent else 0
        if restated:
            _log_restatement(source, sid, silent, revised, today)

    changed = dict(appended)
    changed.update(revised)
    if changed:
        _cache_put(source, subdir, sid, changed)
        if rev:
            _write("obs_rev", source, pa.table({
                "series_id": [sid] * len(changed),
                "ref_date": list(changed.keys()),
                "vintage_date": [stamp] * len(changed),
                "value": [float(x) for x in changed.values()],
                "vintage_kind": [vintage_kind] * len(changed),
                "ingested_at": [_dt.datetime.now()] * len(changed),
            }))
        else:
            _write("obs_flat", source, pa.table({
                "series_id": [sid] * len(changed),
                "ref_date": list(changed.keys()),
                "value": [float(x) for x in changed.values()],
            }))

    # `n_obs` is what the STORE holds, not what this fetch carried. Writing
    # `len(obs)` recorded the size of the last payload, so a nightly run with a
    # 400-day window overwrote a backfilled 4,635 with 13 - and the catalogue
    # went on calling the column `n_obs`. Across the whole store that understated
    # the holdings by 40% (536,903 against 884,436 actual), on the one number a
    # reader uses to judge whether a series has enough history to mean anything.
    held = len(have) + len(appended)
    con.execute("""INSERT INTO sync_state
                   (series_id,last_ref_date,last_sync_at,payload_hash,n_obs,
                    consecutive_failures,last_error)
                   VALUES (?,?,now(),?,?,0,NULL)
                   ON CONFLICT (series_id) DO UPDATE SET
                     last_ref_date=excluded.last_ref_date,
                     last_sync_at=excluded.last_sync_at,
                     payload_hash=excluded.payload_hash,
                     n_obs=excluded.n_obs,
                     consecutive_failures=0, last_error=NULL""",
                [sid, newest, ph, held])
    if advanced:
        con.execute("UPDATE sync_state SET last_advance_at=now() "
                    "WHERE series_id=?", [sid])

    return {"series": source_code,
            "status": "new" if not prev else "updated",
            "appended": len(appended), "revised": len(revised),
            "restated": restated, "advanced": advanced,
            "quiet_days": quiet_days, "freq": freq}


def ingest_vintages(con, source, source_code, triples, title=None, unit=None,
                    freq=None, vintage_kind=PUBLISHED):
    """Store observations that carry their OWN publication date, one per point.

    ALFRED answers `output_type=4` with each observation's `realtime_start` -
    the date that value was **first published**. That is a genuinely different
    thing from everything else in the store: elsewhere Kaiju can only record
    when it *noticed* a value, and first prints can only be accumulated
    forward. Here they can be recovered for decades of history.

    `vintage_kind` defaults to `PUBLISHED` (source-archived vintages). Pass
    `OBSERVED` for back-loaded history reconstructed from a source without a
    vintage archive, so downstream code never confuses it with a real-time
    archive.

    `triples` is an iterable of `(ref_date, vintage_date, value)`.
    """
    if vintage_kind not in (PUBLISHED, OBSERVED):
        raise ValueError("vintage_kind must be %r or %r, got %r"
                         % (PUBLISHED, OBSERVED, vintage_kind))
    sid = series_id(con, source, source_code, title, unit, freq, revising=True)
    con.execute("UPDATE series SET revising=TRUE WHERE series_id=?", [sid])

    # Existing (ref, vintage) pairs, so a re-run appends nothing. The primed
    # cache holds only the latest value per ref_date, which cannot answer this.
    have = set()
    try:
        rows = con.execute(
            "SELECT ref_date, vintage_date FROM read_parquet(?, "
            "hive_partitioning=true) WHERE series_id = ?",
            [_glob("obs_rev"), sid]).fetchall()
        have = {(r[0], r[1]) for r in rows}
    except duckdb.Error:
        have = set()

    new = [(d, v, float(val)) for d, v, val in triples if (d, v) not in have]
    if new:
        now = _dt.datetime.now()
        _write("obs_rev", source, pa.table({
            "series_id": [sid] * len(new),
            "ref_date": [t[0] for t in new],
            "vintage_date": [t[1] for t in new],
            "value": [t[2] for t in new],
            "vintage_kind": [vintage_kind] * len(new),
            "ingested_at": [now] * len(new),
        }))
        for d, v, val in new:
            _cache_put(source, "obs_rev", sid, {d: val})
    return {"series": source_code, "status": "vintages",
            "appended": len(new), "revised": 0, "restated": 0,
            "advanced": False, "quiet_days": None, "freq": freq}


def _migrate_to_rev(con, sid, have, as_vintage):
    """Move an accidentally-revising series' history into the bitemporal layer.

    Stamped with the date the series was first seen, not today: these values
    were already knowable then, and stamping them today would make the rewind
    claim they did not exist. They are stamped `observed`, never `published` -
    the original first-print date is unknown, and pretending otherwise would
    fabricate real-time knowability, which a design decision exists to prevent.
    """
    if not have:
        return
    src = con.execute("SELECT source FROM series WHERE series_id=?", [sid]).fetchone()[0]
    _cache_put(src, "obs_rev", sid, have)
    _write("obs_rev", src, pa.table({
        "series_id": [sid] * len(have),
        "ref_date": list(have.keys()),
        "vintage_date": [as_vintage] * len(have),
        "value": [float(v) for v in have.values()],
        "vintage_kind": [OBSERVED] * len(have),
        "ingested_at": [_dt.datetime.now()] * len(have),
    }))


def _log_restatement(source, sid, silent, revised, today):
    ds = sorted(silent)
    _write("restatements", source, pa.table({
        "series_id": [sid],
        "detected_at": [today],
        "n_points_changed": [len(revised)],
        "ref_date_min": [min(ds)],
        "ref_date_max": [max(ds)],
        "release_seen": [False],
    }))


def _has(subdir):
    """Whether a layer has any Parquet on disk yet.

    Early in a store's life one layer is legitimately empty - `read_parquet`
    raises on an unmatched glob, so the rewind must compose only over layers
    that exist rather than assume both do.
    """
    base = os.path.join(ROOT, subdir)
    for _r, _d, files in os.walk(base):
        if any(f.endswith(".parquet") for f in files):
            return True
    return False


def world_as_of(con, as_of):
    """The world as it was known on `as_of` - ADR 0001's first-class rewind.

    Filters on ref_date as well as vintage_date so forward-dated observations
    (forecasts, forward curves) cannot leak backwards.
    """
    parts, args = [], []
    if _has("obs_rev"):
        parts.append("""
        SELECT series_id, ref_date, value FROM (
          SELECT series_id, ref_date, value, row_number() OVER
                 (PARTITION BY series_id, ref_date ORDER BY vintage_date DESC,
                         ingested_at DESC) rn
          FROM read_parquet(?, hive_partitioning=true)
          WHERE vintage_date <= ? AND ref_date <= ?) WHERE rn=1""")
        args += [_glob("obs_rev"), as_of, as_of]
    if _has("obs_flat"):
        # A series promoted into the revising layer leaves its original rows
        # behind in obs_flat - the store is append-only, so nothing is deleted.
        # Those rows are superseded, not deleted, and must be excluded here or
        # every promoted observation would be returned twice.
        promoted = [r[0] for r in con.execute(
            "SELECT series_id FROM series WHERE revising").fetchall()]
        clause = ""
        if promoted:
            clause = " AND series_id NOT IN (%s)" % ",".join(
                str(int(x)) for x in promoted)
        from . import read as _read
        parts.append("""
        SELECT series_id, ref_date, value
        FROM read_parquet(?, hive_partitioning=true)
        WHERE """ + _read.flat_visible(as_of) + clause)
        args += [_glob("obs_flat")]
    if not parts:
        return []
    return con.execute(" UNION ALL ".join(parts), args).fetchall()


CATALOG = os.path.join(ROOT, "catalog.parquet")


def _catalog_counts():
    """`{series_id: observations actually held}`, read off the Parquet layers.

    One scan of each layer rather than a query per series: the store holds
    fifteen thousand series and eight million observations, and per-series
    counting would put minutes into a nightly run that has to finish.
    """
    out = {}
    con = duckdb.connect(":memory:")
    try:
        for layer in ("obs_flat", "obs_rev"):
            path = os.path.join(ROOT, layer)
            if not os.path.isdir(path):
                continue
            try:
                rows = con.execute(
                    "SELECT series_id, count(DISTINCT ref_date) FROM "
                    "read_parquet(?, hive_partitioning=false, union_by_name=true)"
                    " GROUP BY 1",
                    [os.path.join(path, "**", "*.parquet")]).fetchall()
            except Exception:
                continue
            for sid, n in rows:
                out[int(sid)] = max(out.get(int(sid), 0), int(n))
    finally:
        con.close()
    return out


def export_catalog(con):
    """Publish the series catalogue as Parquet for the UI to read.

    The UI must never open this DuckDB file: DuckDB refuses a reader while a
    writer wants the file, so a UI holding it at 19:00 would fail the
    snapshotter, and a design decision makes a lost day unrecoverable. Written
    to a temporary file and renamed, so a reader either sees the whole previous
    catalogue or the whole new one, never a half-written file.
    """
    # Joined to sync_state so the catalogue carries `last_ref_date`. That is
    # what lets the UI compute staleness against each series' own cadence
    # without ever opening this database.
    # Safety net: publishing a catalogue that describes rows still sitting in
    # a pending buffer would be a lie the UI has no way to detect.
    flush()
    # `sync_state.n_obs` is still the size of the last FETCH WINDOW, not the
    # holding. The note at the write site describes the first half of this bug
    # and fixes it as far as one ingest call can see; the other half only
    # closes here, because only this function can see the whole store at once.
    # Measured 2026-08-26: CPIAUCSL reported 70 and holds 954, INDPRO reported
    # 71 and holds 1,291, NFCI reported 312 and holds 2,902 - all understated,
    # and all headline series, because it is the headline series that sit on
    # the incremental path. Everything downstream reads this column to decide
    # whether a series has enough history to mean anything, so understating it
    # silently demoted the most important series in the store.
    counted = _catalog_counts()
    tbl = con.execute(
        "SELECT s.series_id, s.source, s.source_code, s.title, s.unit, s.freq, "
        "       s.revising, s.first_seen, y.last_ref_date, y.last_sync_at, "
        "       y.n_obs AS n_obs_window "
        "FROM series s LEFT JOIN sync_state y USING (series_id) "
        # DuckDB 1.5.5's .arrow() yields a RecordBatchReader, not a Table.
        "ORDER BY s.series_id").to_arrow_table()
    ids = tbl.column("series_id").to_pylist()
    window = tbl.column("n_obs_window").to_pylist()
    held = [max(counted.get(i, 0), w or 0) for i, w in zip(ids, window)]
    tbl = tbl.drop_columns(["n_obs_window"])
    tbl = tbl.append_column("n_obs", pa.array(held, type=pa.int32()))
    tmp = CATALOG + ".tmp"
    pq.write_table(tbl, tmp, compression="zstd")
    os.replace(tmp, CATALOG)
    return tbl.num_rows


SOURCES_PARQUET = os.path.join(ROOT, "sources.parquet")


def export_sources(con, rows):
    """Publish the source registry beside the catalogue, for the UI to read.

    Carries the design's four axes, so the UI can show *why* a number
    should be believed - and, by design, warn at export about a licence
    without ever blocking on it.
    """
    if not rows:
        return 0
    cols = {k: [r.get(k) for r in rows] for k in rows[0]}
    tbl = pa.table(cols)
    tmp = SOURCES_PARQUET + ".tmp"
    pq.write_table(tbl, tmp, compression="zstd")
    os.replace(tmp, SOURCES_PARQUET)
    return tbl.num_rows


def summary(con):
    out = {}
    for sub in ("obs_flat", "obs_rev"):
        try:
            out[sub] = con.execute(
                "SELECT count(*), count(DISTINCT series_id) FROM "
                "read_parquet(?, hive_partitioning=true)", [_glob(sub)]).fetchone()
        except duckdb.Error:
            out[sub] = (0, 0)
    out["series"] = con.execute("SELECT count(*) FROM series").fetchone()[0]
    return out
