"""The UI's read path. Parquet only, in-memory DuckDB, never a write.

ADR 0001 gives ingest and the UI disjoint *databases*, but the series catalogue
lives in the ingest-owned `kaiju_sync.duckdb`, and DuckDB will not let a reader
hold a file its writer wants. A UI process holding that handle at 19:00 would
make the snapshotter fail, and a design decision says a day not accumulated is
unrecoverable at any price. So the snapshotter exports the catalogue to
`catalog.parquet` and this module reads Parquet only: disjoint ownership
strengthens from "different files" to "no locks at all".

Pure ASCII by project convention.
"""

import datetime as _dt
import os
import threading

import duckdb
import pyarrow as pa

ROOT = os.environ.get("KAIJU_DATA", os.path.expanduser(os.path.join("~", "kaiju-data")))
CATALOG = os.path.join(ROOT, "catalog.parquet")

_con = None
_lock = threading.Lock()


class StoreNotReady(Exception):
    """The store exists but has not been exported for reading yet."""


def _glob(subdir):
    return os.path.join(ROOT, subdir, "**", "*.parquet").replace("\\", "/")


def _has(subdir):
    for _r, _d, files in os.walk(os.path.join(ROOT, subdir)):
        if any(f.endswith(".parquet") for f in files):
            return True
    return False


def _cursor():
    """A per-call cursor off one in-memory database.

    DuckDB connections are not safe to share across threads, and uvicorn runs
    sync endpoints in a threadpool, so each call gets its own cursor.
    """
    global _con
    with _lock:
        if _con is None:
            _con = duckdb.connect()
    return _con.cursor()


def _require_catalog():
    if not os.path.isfile(CATALOG):
        raise StoreNotReady(
            "catalog.parquet is missing from %s - run `python -m kaiju.snapshot` "
            "once to export it. The UI never opens the ingest database." % ROOT)


def ingest_problems():
    """Sources and capture jobs that failed last night, and how badly.

    "transient: retrying" is a visible state, not a failure: it turns into
    "failed" only after transient.TRANSIENT_NIGHTS consecutive nights. Read from
    the small state files the nightly jobs write; never opens a database.
    """
    from . import transient
    out = {"snapshot": transient.summary(transient.load(transient.state_path("snapshot_state.json"))),
           "capture": transient.summary(transient.load(
               os.path.join(transient.state_path("text"), "capture_state.json")))}
    out["threshold_nights"] = transient.TRANSIENT_NIGHTS
    return out


def store_health():
    """What the store actually contains, for /api/health.

    Reports the shape rather than asserting it: a UI that answered 200 over an
    empty store would be telling the same lie a dead-but-200 dataflow tells.
    """
    out = {
        "data_root": ROOT,
        "catalog_present": os.path.isfile(CATALOG),
        "series": 0,
        "sources": [],
        "obs_flat_rows": 0,
        "obs_rev_rows": 0,
        "latest_ref_date": None,
    }
    out["ingest_problems"] = ingest_problems()
    if not out["catalog_present"]:
        out["hint"] = ("run `python -m kaiju.snapshot` once to export "
                       "catalog.parquet")
        return out
    cur = _cursor()
    out["series"] = cur.execute(
        "SELECT count(*) FROM read_parquet(?)", [CATALOG]).fetchone()[0]
    out["sources"] = [r[0] for r in cur.execute(
        "SELECT source FROM read_parquet(?) GROUP BY source ORDER BY 1",
        [CATALOG]).fetchall()]
    latest = None
    for sub, key in (("obs_flat", "obs_flat_rows"), ("obs_rev", "obs_rev_rows")):
        if not _has(sub):
            continue
        # `latest` means the newest OBSERVATION, not the newest reference
        # date: forecast series legitimately carry ref_dates years ahead, and
        # reporting 2027 as the store's latest data would be a plain lie on
        # the header of every screen.
        n, mx, fwd = cur.execute(
            "SELECT count(*), max(ref_date) FILTER (WHERE ref_date <= "
            "current_date), max(ref_date) FROM read_parquet(?, "
            "hive_partitioning=true)", [_glob(sub)]).fetchone()
        out[key] = n
        if mx is not None and (latest is None or mx > latest):
            latest = mx
        if fwd is not None and (out.get("_fwd") is None or fwd > out["_fwd"]):
            out["_fwd"] = fwd
    out["latest_ref_date"] = latest.isoformat() if latest else None
    fwd = out.pop("_fwd", None)
    out["furthest_forecast_date"] = fwd.isoformat() if fwd else None
    # `series` counts what the store HOLDS; the screens show what is not
    # retired. Reporting only the first made the header disagree with every
    # list under it, and reporting only the second would hide the fact that a
    # retired series still exists and can be brought back.
    gone = retired_ids()
    out["retired"] = len(gone)
    out["visible"] = max(0, out["series"] - len(gone))
    return out


# Retired series, read from `retired.parquet` rather than the UI's database,
# so this module keeps its promise never to open a file another process might
# want. Cached for the life of the process and invalidated by the file's own
# mtime, which moves exactly when somebody retires or restores something.
_retired_cache = (None, frozenset())


def retired_ids(as_of=None):
    """Series the owner has retired (by `as_of`, when given).

    A rewind must keep a series that was alive then and retired later: v0.5.0
    dropped all 2,875 retirements (made 2026-08-18) from every rewind, so a
    replay of 2024 never saw series that only died in 2025 - survivorship.
    """
    if as_of is not None:
        path = os.path.join(ROOT, "retired.parquet")
        if not os.path.isfile(path):
            return frozenset()
        d = as_of.isoformat() if hasattr(as_of, "isoformat") else str(as_of)[:10]
        return frozenset(r[0] for r in _cursor().execute(
            "SELECT series_id FROM read_parquet(?) "
            "WHERE CAST(retired_at AS DATE) <= CAST(? AS DATE)",
            [path, d]).fetchall())
    global _retired_cache
    path = os.path.join(ROOT, "retired.parquet")
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return frozenset()
    if _retired_cache[0] == stamp:
        return _retired_cache[1]
    try:
        import pyarrow.parquet as _pq
        ids = frozenset(_pq.read_table(path, columns=["series_id"])
                        ["series_id"].to_pylist())
    except Exception:
        # caught mid-write (or damaged): keep what was read last, and try again on the next call. Caching an empty
        # set here would bring every retired series back until the file changed again.
        return _retired_cache[1] if _retired_cache[1] is not None else frozenset()
    _retired_cache = (stamp, ids)
    return ids


_catalog_lock = threading.Lock()
_catalog_cache = None  # (key, rows, by_id, by_source, revising_ids, all_sources, flat_periodic)
_ID_INLINE_MAX = 500


def _catalog_data():
    """Load and cache `catalog.parquet`, keyed on path, mtime_ns and size."""
    global _catalog_cache
    _require_catalog()
    path = os.path.abspath(CATALOG)
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    cached = _catalog_cache
    if cached is not None and cached[0] == key:
        return cached
    with _catalog_lock:
        cached = _catalog_cache
        if cached is not None and cached[0] == key:
            return cached
        cur = _cursor()
        raw = cur.execute(
            "SELECT series_id, source, source_code, title, unit, freq, revising, "
            "first_seen, last_ref_date, last_sync_at, n_obs "
            "FROM read_parquet(?) ORDER BY source, source_code",
            [CATALOG]).fetchall()
        cols = [d[0] for d in cur.description]
        rows = tuple(dict(zip(cols, r)) for r in raw)
        by_id = {r["series_id"]: r for r in rows}
        by_source = {}
        revising = set()
        flat_periodic = {"W": [], "M": [], "Q": [], "A": []}
        for r in rows:
            src = r.get("source")
            by_source.setdefault(src, []).append(r)
            if r.get("revising"):
                revising.add(r["series_id"])
            else:
                fq = (r.get("freq") or "").upper()
                if fq in flat_periodic:
                    flat_periodic[fq].append(r["series_id"])
        data = (
            key,
            rows,
            by_id,
            {k: tuple(v) for k, v in by_source.items()},
            frozenset(revising),
            frozenset(s for s in by_source if s),
            {k: tuple(v) for k, v in flat_periodic.items() if v},
        )
        _catalog_cache = data
        return data


def catalog_map(include_retired=True):
    """`{series_id: row}` from the cached catalogue. Read-only; callers must not mutate values."""
    data = _catalog_data()
    if include_retired:
        return data[2]
    gone = retired_ids()
    return {k: v for k, v in data[2].items() if k not in gone}


def _to_date(v):
    if v is None:
        return None
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    return _dt.date.fromisoformat(str(v)[:10])


def _source_clause(ids):
    """Hive partition predicate `AND source IN (...)` when all `ids` map to a strict subset of sources."""
    try:
        data = _catalog_data()
    except StoreNotReady:
        return ""
    by_id, all_sources = data[2], data[5]
    srcs = set()
    for i in ids:
        row = by_id.get(i)
        if row is None or not row.get("source"):
            return ""
        srcs.add(row["source"])
    if not srcs or len(srcs) >= len(all_sources):
        return ""
    quoted = ",".join("'" + s.replace("'", "''") + "'" for s in sorted(srcs))
    return " AND source IN (%s)" % quoted


def _id_filter(cur, ids, tbl_name="_want_ids"):
    """Return `(sql_in_expr, registered_name_or_None)` avoiding giant literal SQL `IN (...)` lists."""
    if len(ids) <= _ID_INLINE_MAX:
        return "series_id IN (%s)" % ",".join(str(i) for i in ids), None
    cur.register(tbl_name, pa.table({"series_id": pa.array(ids, pa.int32())}))
    return "series_id IN (SELECT series_id FROM %s)" % tbl_name, tbl_name


def catalog(source=None, q=None, limit=2000, include_retired=False,
            as_of=None, held_by=None):
    """The series catalogue, optionally filtered by source and a text query.

    **Retired series are excluded by default.** A design decision keeps a retired
    series queryable with its history intact, which is why this is a filter
    rather than a deletion - `include_retired=True` brings them all back.
    """
    _require_catalog()
    # Keep DuckDB LIKE fallback if the query carries SQL wildcards.
    if q and ("%" in q or "_" in q):
        sql = ["SELECT series_id, source, source_code, title, unit, freq, revising, "
               "first_seen, last_ref_date, last_sync_at, n_obs "
               "FROM read_parquet(?) WHERE 1=1"]
        args = [CATALOG]
        if not include_retired:
            gone = retired_ids(as_of)
            if gone:
                sql.append("AND series_id NOT IN (%s)"
                           % ",".join(str(int(i)) for i in gone))
        if held_by is not None:
            sql.append("AND (first_seen IS NULL OR CAST(first_seen AS DATE) <= ?)")
            args.append(held_by)
        if source:
            sql.append("AND source = ?")
            args.append(source)
        sql.append("AND (lower(source_code) LIKE ? OR lower(coalesce(title,'')) LIKE ?)")
        args += ["%" + q.lower() + "%"] * 2
        sql.append("ORDER BY source, source_code LIMIT ?")
        args.append(int(limit))
        cur = _cursor()
        rows = cur.execute(" ".join(sql), args).fetchall()
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in rows]

    data = _catalog_data()
    pool = data[3].get(source, ()) if source else data[1]
    gone = frozenset() if include_retired else retired_ids(as_of)
    held_cut = _to_date(held_by) if held_by is not None else None
    ql = q.lower() if q else None
    lim = int(limit)
    out = []
    for r in pool:
        if gone and r["series_id"] in gone:
            continue
        if held_cut is not None:
            fs = _to_date(r.get("first_seen"))
            if fs is not None and fs > held_cut:
                continue
        if ql is not None:
            if ql not in (r.get("source_code") or "").lower() and ql not in (r.get("title") or "").lower():
                continue
        out.append(dict(r))
        if len(out) >= lim:
            break
    return out


def _flat_freq_join(cur, as_of, keep, tbl_name="_flat_freq"):
    """Register periodic flat series frequencies as an Arrow table when `keep` is large.

    Avoids multi-kilobyte `series_id IN (...) OR series_id NOT IN (...)` SQL strings
    while executing DuckDB's exact same `INTERVAL` visibility math as `flat_visible`.
    Returns `(join_sql, where_sql, extra_args, registered_name_or_None)`.
    """
    if len(keep) <= _ID_INLINE_MAX:
        return "", flat_visible(as_of, cur, only_ids=keep), [], None
    flat_periodic = _catalog_data()[6] if os.path.isfile(CATALOG) else {}
    want = set(keep)
    sids, freqs = [], []
    for freq, fids in flat_periodic.items():
        for i in fids:
            if i in want:
                sids.append(i)
                freqs.append(freq)
    if not sids:
        return "", "o.ref_date <= ?", [as_of], None
    cur.register(tbl_name, pa.table({
        "series_id": pa.array(sids, pa.int32()),
        "freq": pa.array(freqs, pa.string()),
    }))
    join_sql = " LEFT JOIN %s ff ON o.series_id = ff.series_id" % tbl_name
    where_sql = (
        "(CASE ff.freq "
        "WHEN 'W' THEN o.ref_date + INTERVAL 6 DAY <= ? "
        "WHEN 'M' THEN o.ref_date + INTERVAL 1 MONTH - INTERVAL 1 DAY <= ? "
        "WHEN 'Q' THEN o.ref_date + INTERVAL 3 MONTH - INTERVAL 1 DAY <= ? "
        "WHEN 'A' THEN o.ref_date + INTERVAL 1 YEAR - INTERVAL 1 DAY <= ? "
        "ELSE o.ref_date <= ? END)"
    )
    return join_sql, where_sql, [as_of, as_of, as_of, as_of, as_of], tbl_name


def panel_as_of(series_ids, as_of, max_points=1200, include_future=False):
    """{series_id: {date: value}} as known on `as_of`, for the whole catalogue.

    The anomaly scan needs every series at once, and one query per series over
    ~2,600 series would take minutes. This is the same bitemporal logic as
    `slice_table`, expressed as a single scan so it runs in one pass.
    """
    _require_catalog()
    ids = [int(s) for s in series_ids]
    if not ids:
        return {}
    cur = _cursor()
    reg = []
    try:
        id_pred, r1 = _id_filter(cur, ids, "_want_ids")
        if r1:
            reg.append(r1)
        src_clause = _source_clause(ids)
        # A forecast legitimately refers to a period that has not happened yet, so
        # the ref_date filter that stops the future leaking into a rewind also
        # hides the forecast itself. `include_future` lifts the reference-date
        # filter while keeping the VINTAGE filter absolutely intact: the caller
        # still sees only forecasts that had been published by `as_of`. The
        # leakage the rule exists to prevent is treating tomorrow's *outturn* as
        # known, not knowing what was forecast at the time.
        ref_clause = "" if include_future else " AND ref_date <= ?"
        parts, args = [], []
        if _has("obs_rev"):
            parts.append("""
                SELECT series_id, ref_date, value FROM (
                  SELECT series_id, ref_date, value, row_number() OVER
                         (PARTITION BY series_id, ref_date
                          ORDER BY vintage_date DESC, ingested_at DESC) rn
                  FROM read_parquet(?, hive_partitioning=true)
                  WHERE %s%s AND vintage_date <= ?%s
                ) WHERE rn = 1""" % (id_pred, src_clause, ref_clause))
            args += [_glob("obs_rev"), as_of]
            if not include_future:
                args.append(as_of)
        if _has("obs_flat"):
            promoted = _revising_ids(cur)
            keep = [i for i in ids if i not in promoted]
            if keep:
                flat_pred, r2 = _id_filter(cur, keep, "_want_flat_ids")
                if r2:
                    reg.append(r2)
                flat_src = _source_clause(keep)
                fjoin, fwhere, fargs, r3 = _flat_freq_join(cur, as_of, keep, "_flat_freq")
                if r3:
                    reg.append(r3)
                # The flat layer holds no forecasts, so `include_future` never lifts
                # its date filter: without vintages, that would show the future.
                parts.append("""
                    SELECT o.series_id, o.ref_date, o.value
                    FROM read_parquet(?, hive_partitioning=true) o%s
                    WHERE o.%s%s AND %s""" % (
                        fjoin, flat_pred, flat_src, fwhere))
                args.append(_glob("obs_flat"))
                args.extend(fargs)
        if not parts:
            return {}
        # Newest `max_points` per series: a robust baseline needs hundreds of
        # points, not the twenty-six thousand a daily series back to 1914 carries.
        sql = """
            SELECT series_id, ref_date, value FROM (
              SELECT series_id, ref_date, value, row_number() OVER
                     (PARTITION BY series_id ORDER BY ref_date DESC) rn
              FROM (%s)
            ) WHERE rn <= %d ORDER BY series_id, ref_date""" % (
            " UNION ALL ".join(parts), int(max_points))
        out = {}
        for sid, d, v in cur.execute(sql, args).fetchall():
            out.setdefault(sid, {})[d] = v
        return out
    finally:
        for name in reg:
            cur.unregister(name)


def recent_dates(series_ids, as_of, max_points=60):
    """`{series_id: [sorted newest <= max_points ref_dates]}` as known on `as_of`.

    Same bitemporal visibility rules as `panel_as_of`, without fetching values
    or running per-`(series_id, ref_date)` vintage tie-breaking (a date exists
    in `panel_as_of` iff at least one vintage with `vintage_date <= as_of`
    exists for it). Built for `calendar.overdue`, returning one row per series
    instead of one row per observation.
    """
    _require_catalog()
    ids = [int(s) for s in series_ids]
    if not ids:
        return {}
    cur = _cursor()
    reg = []
    try:
        id_pred, r1 = _id_filter(cur, ids, "_want_ids")
        if r1:
            reg.append(r1)
        src_clause = _source_clause(ids)
        parts, args = [], []
        if _has("obs_rev"):
            parts.append("""
                SELECT DISTINCT series_id, ref_date
                FROM read_parquet(?, hive_partitioning=true)
                WHERE %s%s AND vintage_date <= ? AND ref_date <= ?""" % (
                    id_pred, src_clause))
            args += [_glob("obs_rev"), as_of, as_of]
        if _has("obs_flat"):
            promoted = _revising_ids(cur)
            keep = [i for i in ids if i not in promoted]
            if keep:
                flat_pred, r2 = _id_filter(cur, keep, "_want_flat_ids")
                if r2:
                    reg.append(r2)
                flat_src = _source_clause(keep)
                fjoin, fwhere, fargs, r3 = _flat_freq_join(cur, as_of, keep, "_flat_freq")
                if r3:
                    reg.append(r3)
                parts.append("""
                    SELECT DISTINCT o.series_id, o.ref_date
                    FROM read_parquet(?, hive_partitioning=true) o%s
                    WHERE o.%s%s AND %s""" % (
                        fjoin, flat_pred, flat_src, fwhere))
                args.append(_glob("obs_flat"))
                args.extend(fargs)
        if not parts:
            return {}
        sql = """
            SELECT series_id, list(ref_date ORDER BY ref_date)
            FROM (
              SELECT series_id, ref_date, row_number() OVER
                     (PARTITION BY series_id ORDER BY ref_date DESC) rn
              FROM (%s)
            ) WHERE rn <= %d
            GROUP BY series_id
            ORDER BY series_id""" % (" UNION ".join(parts), int(max_points))
        return {sid: ds for sid, ds in cur.execute(sql, args).fetchall() if ds}
    finally:
        for name in reg:
            cur.unregister(name)


def arrival_dates(series_ids, as_of):
    """`{series_id: [sorted distinct arrival dates after initial ingest]}` as known on `as_of`.

    Exact SQL equivalent of `calendar.arrivals` over `vintage_map`, aggregating
    inside DuckDB so only one row per series crosses into Python instead of one
    row per `(series_id, ref_date)`.
    """
    _require_catalog()
    ids = [int(s) for s in series_ids]
    if not ids or not _has("obs_rev"):
        return {}
    cur = _cursor()
    reg = []
    try:
        id_pred, r1 = _id_filter(cur, ids, "_want_ids")
        if r1:
            reg.append(r1)
        src_clause = _source_clause(ids)
        rows = cur.execute("""
            SELECT series_id, list(min_v ORDER BY min_v)
            FROM (
              SELECT series_id, min_v
              FROM (
                SELECT series_id, min(vintage_date) AS min_v
                FROM read_parquet(?, hive_partitioning=true)
                WHERE %s%s AND vintage_date <= ?
                GROUP BY series_id, ref_date
              )
              GROUP BY series_id, min_v
            )
            GROUP BY series_id
            HAVING count(*) > 1""" % (id_pred, src_clause),
            [_glob("obs_rev"), as_of]).fetchall()
        return {sid: ds[1:] for sid, ds in rows if ds and len(ds) > 1}
    finally:
        for name in reg:
            cur.unregister(name)


def revisions(as_of, series_ids=None):
    """Every restatement the store holds, as known on `as_of`.

    One row per time a `(series, reference date)` changed value between two
    consecutive vintages, carrying the vintage that made the change, the value
    before it and the value after. That is the raw material for two different
    questions - *what was revised lately* and *how much does this series
    normally get revised* - and both come out of one pass, because the second
    is just the first read over the whole record.

    **Only `obs_rev` can answer this.** A series in `obs_flat` has exactly one
    vintage by construction, so scoring it would be measuring the absence of a
    layer rather than the presence of a revision.

    **Bitemporal like everything else.** The `vintage_date <= as_of` filter is
    what makes a rewind honest: replayed at a past date this returns the
    revisions that had actually happened by then, not today's revisions
    filtered to a past window. A design decision requires that, and the
    backtest is worthless without it.

    Measured on the store at build time: 7.6M vintage rows collapse to
    295,172 restatement events across 2,933 series in about 1.2 seconds, so
    this is a single pass and does not need to be incremental.
    """
    if not _has("obs_rev"):
        return []
    cur = _cursor()
    where, args = "", [_glob("obs_rev"), as_of]
    if series_ids is not None:
        ids = [int(s) for s in series_ids]
        if not ids:
            return []
        where = " AND series_id IN (%s)" % ",".join(str(i) for i in ids)
    # `lag` over the vintage order gives the value in force immediately
    # before each vintage, so a restatement is a row where the two differ.
    # `IS DISTINCT FROM` rather than `<>` because a value revised to or from
    # NULL is a restatement and `<>` would drop it silently.
    sql = """
        SELECT series_id, ref_date, vintage_date, vintage_kind, prev, value
        FROM (
          SELECT series_id, ref_date, vintage_date, vintage_kind, value,
                 lag(value) OVER (PARTITION BY series_id, ref_date
                                  ORDER BY vintage_date, ingested_at) AS prev
          FROM read_parquet(?, hive_partitioning=true)
          WHERE vintage_date <= ?%s
        )
        WHERE prev IS NOT NULL AND value IS DISTINCT FROM prev
        ORDER BY series_id, vintage_date""" % where
    return [{"series_id": sid, "ref_date": ref, "vintage_date": vin,
             "vintage_kind": kind, "was": was, "now": now}
            for sid, ref, vin, kind, was, now in cur.execute(sql, args).fetchall()]


def observations(series_ids, as_of=None, start=None, end=None, limit=5000,
                 include_future=False):
    """Dated values a reader can actually read. The gap the agent surface found.

    Every existing path out of the store was built for something that is not a
    reader: `slice_table` returns Arrow IPC bytes for Perspective, `viz.spark`
    returns bare floats with **no dates at all** because the tile draws a shape
    rather than reporting numbers, and `panel_as_of` returns a nested dict keyed
    for the scan's convenience. None of those is a series somebody can quote.

    So this returns `[[date, value], ...]` per series with the metadata that
    decides whether the number means anything - unit, frequency, the source's
    licence and tier, whether the source dated its own release, and the
    baseline the values are on. Same bitemporal logic as everything else:
    resolved at `as_of`, and `truncated` is reported rather than silently
    applied.
    """
    _require_catalog()
    as_of = as_of or _dt.date.today()
    ids = [int(s) for s in series_ids]
    if not ids:
        return {"as_of": as_of.isoformat(), "series": {}}
    limit = max(1, int(limit))

    panel = panel_as_of(ids, as_of, max_points=200000,
                        include_future=include_future)
    cat = {c["series_id"]: c
           for c in catalog(limit=200000, include_retired=True)}

    from . import registry
    out, truncated = {}, []
    for sid in ids:
        rows = sorted(panel.get(sid, {}).items())
        if start:
            rows = [r for r in rows if str(r[0]) >= str(start)]
        if end:
            rows = [r for r in rows if str(r[0]) <= str(end)]
        cut = len(rows) > limit
        if cut:
            # Keep the NEWEST, because a truncated tail is almost always the
            # wrong half to discard.
            rows = rows[-limit:]
            truncated.append(sid)
        m = cat.get(sid, {})
        src = registry.SOURCES.get(m.get("source"), {})
        out[str(sid)] = {
            "series_id": sid,
            "code": ("%s/%s" % (m["source"], m["source_code"])
                     if m else None),
            "title": m.get("title"),
            "unit": m.get("unit"),
            "freq": m.get("freq"),
            "revising": bool(m.get("revising")),
            "source": m.get("source"),
            "tier": registry.tier(src.get("provenance"), src.get("epistemic"))
                    if src else None,
            "licence": src.get("licence"),
            "n": len(rows),
            "obs": [[str(d), v] for d, v in rows],
        }

    res = {
        "as_of": as_of.isoformat(),
        "baseline": "latest revised as known on as_of",
        "series": out,
        "note": ("values are resolved to what was knowable on as_of; a series "
                 "marked revising carries vintages, one marked otherwise has "
                 "only ever been published once"),
    }
    if truncated:
        res["truncated"] = truncated
        res["truncated_note"] = (
            "%d series hit the %d-observation limit and were cut to their "
            "most recent values. Narrow with start/end or raise limit."
            % (len(truncated), limit))
    return res


def vintage_map(series_ids, as_of):
    """{series_id: {ref_date: earliest vintage_date}} as known on `as_of`.

    Needed to tell a *forecast* from a *backcast*. The current edition of a
    forecast archive contains both: years already past are the publisher's own
    outturns, and comparing an actual against those measures disagreement
    between two statistical agencies, not anybody's expectation.
    """
    _require_catalog()
    ids = [int(s) for s in series_ids]
    if not ids or not _has("obs_rev"):
        return {}
    cur = _cursor()
    id_pred, reg = _id_filter(cur, ids, "_want_vm_ids")
    src_clause = _source_clause(ids)
    try:
        rows = cur.execute("""
            SELECT series_id, ref_date, min(vintage_date)
            FROM read_parquet(?, hive_partitioning=true)
            WHERE %s%s AND vintage_date <= ?
            GROUP BY 1, 2""" % (id_pred, src_clause),
            [_glob("obs_rev"), as_of]).fetchall()
    finally:
        if reg:
            cur.unregister(reg)
    out = {}
    for sid, ref, vin in rows:
        out.setdefault(sid, {})[ref] = vin
    return out


# How long a period a flat series' reference date opens, by frequency.
_FLAT_PERIOD = {"W": "6 DAY", "M": "1 MONTH - INTERVAL 1 DAY",
                "Q": "3 MONTH - INTERVAL 1 DAY", "A": "1 YEAR - INTERVAL 1 DAY"}


def _flat_periodic_map(con=None):
    if not os.path.isfile(CATALOG):
        return {}
    try:
        return _catalog_data()[6]
    except Exception:
        c = con or _cursor()
        try:
            rows = c.execute(
                "SELECT series_id, freq FROM read_parquet(?) "
                "WHERE NOT revising AND freq IN ('M','Q','A','W')",
                [CATALOG]).fetchall()
        except Exception:
            return {}
        by_freq = {}
        for sid, f in rows:
            by_freq.setdefault(f, []).append(sid)
        return by_freq


def flat_visible(as_of, con=None, only_ids=None):
    """SQL predicate: an `obs_flat` row was knowable on `as_of`.

    **The flat layer has no vintages, so a rewind can only judge it by its
    reference date - and a period-start date is not knowable on that date.**
    Every flat monthly and quarterly series (EPU, WUI) is dated by the first
    day of its period, so `ref_date <= as_of` showed September's index on
    September 1st, five or six weeks before it was published, and a quarter
    before it had happened. Now a period's value is visible only once the
    period has ENDED. That is still optimistic - it ignores the publication
    lag, which the flat layer cannot know - but it is never impossible.
    A daily series keeps `ref_date <= as_of` (same-day prices and fixings).
    Conservative for a source dated by period END: visible one period late,
    never early.
    """
    d = "DATE '%s'" % (as_of.isoformat() if hasattr(as_of, "isoformat")
                       else str(as_of)[:10])
    flat_periodic = _flat_periodic_map(con)
    want = set(only_ids) if only_ids is not None else None
    terms, periodic = [], []
    for freq, ids in flat_periodic.items():
        use = [i for i in ids if want is None or i in want]
        if not use:
            continue
        idl = ",".join(str(int(i)) for i in use)
        periodic.append(idl)
        terms.append("(series_id IN (%s) AND ref_date + INTERVAL %s <= %s)"
                     % (idl, _FLAT_PERIOD[freq], d))
    if periodic:
        terms.append("(series_id NOT IN (%s) AND ref_date <= %s)"
                     % (",".join(periodic), d))
    else:
        terms.append("ref_date <= %s" % d)
    return "(" + " OR ".join(terms) + ")"


def _revising_ids(cur=None):
    return _catalog_data()[4]


def slice_table(series_ids, as_of=None, start=None, end=None, limit=250000):
    """Observations for `series_ids` as they were known on `as_of`.

    Returns `(pyarrow.Table, meta)`. `meta["truncated"]` is reported rather than
    silently applied - the same discipline the anomaly tiles owe their yardstick.

    Filters on ref_date as well as vintage_date so forward-dated observations
    cannot leak backwards into a rewind (ADR 0001).
    """
    _require_catalog()
    ids = [int(s) for s in series_ids]
    if not ids:
        raise ValueError("slice_table needs at least one series_id")
    as_of = as_of or _dt.date.today()
    cur = _cursor()
    idlist = ",".join(str(i) for i in ids)
    src_clause = _source_clause(ids)

    parts, args = [], []
    if _has("obs_rev"):
        parts.append("""
            SELECT series_id, ref_date, value FROM (
              SELECT series_id, ref_date, value, row_number() OVER
                     (PARTITION BY series_id, ref_date
                      ORDER BY vintage_date DESC, ingested_at DESC) rn
              FROM read_parquet(?, hive_partitioning=true)
              WHERE series_id IN (%s)%s AND vintage_date <= ? AND ref_date <= ?
            ) WHERE rn = 1""" % (idlist, src_clause))
        args += [_glob("obs_rev"), as_of, as_of]
    if _has("obs_flat"):
        # Rows left behind by a series promoted into the revising layer are
        # superseded, not deleted - the store is append-only. Excluding them
        # here is what stops a promoted observation being returned twice.
        promoted = _revising_ids(cur)
        keep = [i for i in ids if i not in promoted]
        if keep:
            flat_src = _source_clause(keep)
            parts.append("""
                SELECT series_id, ref_date, value
                FROM read_parquet(?, hive_partitioning=true)
                WHERE series_id IN (%s)%s AND %s""" % (
                    ",".join(str(i) for i in keep), flat_src,
                    flat_visible(as_of, cur, only_ids=keep)))
            args += [_glob("obs_flat")]

    meta = {"as_of": as_of.isoformat(), "series_requested": len(ids),
            "truncated": False, "limit": int(limit)}
    if not parts:
        return pa.table({"ref_date": pa.array([], pa.date32()),
                         "series_id": pa.array([], pa.int32()),
                         "source": pa.array([], pa.string()),
                         "source_code": pa.array([], pa.string()),
                         "code_group": pa.array([], pa.string()),
                         "code_leaf": pa.array([], pa.string()),
                         "title": pa.array([], pa.string()),
                         "unit": pa.array([], pa.string()),
                         "value": pa.array([], pa.float64())}), meta

    where = []
    if start:
        where.append("o.ref_date >= ?")
    if end:
        where.append("o.ref_date <= ?")
    tail = (" AND " + " AND ".join(where)) if where else ""

    # The catalogue join is what makes the grid legible: a bare series_id is not
    # something an analyst can pivot on. code_group/code_leaf split a dotted
    # source_code (DOL's "NY.IC" -> "NY", "IC") so a state x measure pivot is
    # available without teaching the UI anything source-specific.
    sql = """
        SELECT o.ref_date, o.series_id,
               c.source, c.source_code,
               CASE WHEN position('.' IN c.source_code) > 0
                    THEN split_part(c.source_code, '.', 1) ELSE c.source_code END
                 AS code_group,
               CASE WHEN position('.' IN c.source_code) > 0
                    THEN split_part(c.source_code, '.', 2) ELSE NULL END
                 AS code_leaf,
               c.title, c.unit, o.value
        FROM (%s) o
        JOIN read_parquet(?) c USING (series_id)
        WHERE 1=1%s
        ORDER BY o.ref_date, o.series_id
        LIMIT ?""" % (" UNION ALL ".join(parts), tail)
    qargs = list(args) + [CATALOG]
    if start:
        qargs.append(start)
    if end:
        qargs.append(end)
    qargs.append(int(limit) + 1)

    # to_arrow_table, not .arrow(): DuckDB 1.5.5 returns a RecordBatchReader
    # from the latter, which pyarrow.ipc will not write.
    tbl = cur.execute(sql, qargs).to_arrow_table()
    if tbl.num_rows > int(limit):
        tbl = tbl.slice(0, int(limit))
        meta["truncated"] = True
    meta["rows"] = tbl.num_rows

    # An empty rewind is usually correct and always confusing. A revising series
    # backfilled today has one vintage - today - so it was genuinely unknowable
    # last year, which is the "meso backtests start the day Kaiju starts
    # watching" finding made visible rather than left as a blank grid.
    if _has("obs_rev"):
        ev = cur.execute(
            "SELECT min(vintage_date) FROM read_parquet(?, hive_partitioning=true) "
            "WHERE series_id IN (%s)%s" % (idlist, src_clause), [_glob("obs_rev")]).fetchone()[0]
        meta["earliest_vintage"] = ev.isoformat() if ev else None
        if tbl.num_rows == 0 and ev is not None and as_of < ev:
            meta["empty_because"] = (
                "nothing was knowable on %s - the earliest vintage Kaiju holds "
                "for these series is %s" % (meta["as_of"], ev.isoformat()))
    return tbl, meta


_orig_panel_as_of = panel_as_of
_orig_vintage_map = vintage_map
