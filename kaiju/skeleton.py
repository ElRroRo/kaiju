"""Per-quarter code skeleton built from the text store's latest document rows.

Snapshot plan v2 section 4.1. Each calendar quarter (by New York publication
date, because 7.1% of 8-Ks fall on another UTC date) is stored as one
deterministic Parquet file under `<KAIJU_DATA>/skeleton/codes/<YYYYQn>.parquet`
alongside a narrow daily entity-cell cube under `<KAIJU_DATA>/skeleton/cube/`
for fast burst scanning.

Every read obeys replay strictly: rows are filtered by `published_at <= as_of`
in UTC, never by quarter alone. Rebuilding a quarter produces a byte-identical
file regardless of input Parquet part order.

Paths are read from KAIJU_DATA on every call, never cached at import time.

Pure ASCII by project convention.
"""

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import tempfile
import zoneinfo

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from . import catalogue, textstore

ET = zoneinfo.ZoneInfo("America/New_York")

CODES_SCHEMA = pa.schema([
    ("doc_id", pa.string()),
    ("source", pa.string()),
    ("code_system", pa.string()),
    ("code", pa.string()),
    ("kind", pa.string()),
    ("family", pa.string()),
    ("entity", pa.string()),
    ("company", pa.string()),
    ("cik", pa.string()),
    ("sic", pa.string()),
    ("published_at", pa.timestamp("us", tz="UTC")),
    ("ny_day", pa.date32()),
    ("time_basis", pa.string()),
    ("catalogue_version", pa.string()),
])

# Narrow daily distinct-entity cube used by bursts.py. Carrying min_published_at
# makes `min_published_at <= as_of` logically equivalent to "entity had at least
# one filing in this cell on this day by as_of", so replay stays exact down to
# the microsecond without scanning wide code tables across 5 years.
CUBE_SCHEMA = pa.schema([
    ("ny_day", pa.date32()),
    ("source", pa.string()),
    ("code_system", pa.string()),
    ("cell_group", pa.string()),
    ("code", pa.string()),
    ("kind", pa.string()),
    ("family", pa.string()),
    ("entity_key", pa.string()),
    ("min_published_at", pa.timestamp("us", tz="UTC")),
])

BURST_SOURCES = frozenset({
    "sec_8k", "federal_register", "openfda", "doj_press",
    "fdic_failures", "fdic_failed_banks", "fed_press", "fdic_press", "treasury_press",
})

# Sources whose burst measures one office's publication schedule, not many independent voices: thirty templated notices of
# one agency are one voice, like the batches of the day reader. They are shown, and never raise an alarm by themselves.
OFFICE_SOURCES = frozenset({"federal_register", "doj_press", "fed_press", "fdic_press", "treasury_press"})

_WS_RE = re.compile(r"\s+")
_PARQUET_OPTS = {
    "compression": "zstd",
    "compression_level": 3,
    "use_dictionary": True,
    "write_statistics": True,
    "row_group_size": 100_000,
    "version": "2.6",
}
_FLUSH_ROWS = 4_000


def _data_root():
    return os.environ.get("KAIJU_DATA") or os.path.expanduser(os.path.join("~", "kaiju-data"))


def root():
    return os.path.join(_data_root(), "skeleton")


def codes_dir():
    return os.path.join(root(), "codes")


def cube_dir():
    return os.path.join(root(), "cube")


def quarter_path(quarter):
    return os.path.join(codes_dir(), "%s.parquet" % quarter)


def cube_path(quarter):
    return os.path.join(cube_dir(), "%s.parquet" % quarter)


def xbrl_assets_path():
    return os.path.join(root(), "xbrl_assets.parquet")


def build_xbrl_assets():
    """Extract a compact point-in-time (cik, filed, assets) table from
    `kaiju.cohorts` raw SEC `sub`/`num` parquet (strictly read-only).

    Used by `kaiju.bursts` to weight rare single-firm events by point-in-time
    size in milliseconds instead of scanning 68 quarters of XBRL `num` files
    on every query. Returns row count, or 0 when `cohorts` is unavailable.
    """
    from . import cohorts
    if not cohorts.available():
        return 0
    con = cohorts._con()
    con.execute("SET enable_progress_bar=false")
    try:
        tbl = con.execute("""
            SELECT s.cik::BIGINT AS cik, s.filed::INTEGER AS filed, max(n.value)::DOUBLE AS assets
            FROM read_parquet(?, hive_partitioning=true) s
            JOIN read_parquet(?, hive_partitioning=true) n USING (adsh)
            WHERE s.form IN ('10-K', '10-Q', '10-K/A', '10-Q/A')
              AND n.tag = 'Assets'
              AND n.qtrs = 0
              AND n.coreg IS NULL
              AND n.value > 0
            GROUP BY 1, 2
            ORDER BY 1, 2
        """, [cohorts._glob("sub"), cohorts._glob("num")]).to_arrow_table()
    finally:
        con.close()
    _write_deterministic_parquet(tbl, xbrl_assets_path())
    return tbl.num_rows


def quarter_of(day):
    """Return 'YYYYQn' for a calendar date."""
    if isinstance(day, _dt.datetime):
        day = ny_date(day)
    elif isinstance(day, str):
        day = _dt.date.fromisoformat(day[:10])
    return "%04dQ%d" % (day.year, (day.month - 1) // 3 + 1)


def ny_date(ts):
    """UTC datetime -> New York calendar date."""
    t = textstore._ts(ts)
    return t.astimezone(ET).date()


def end_of_ny_day(day):
    """End of a New York calendar date (23:59:59.999999 ET) as aware UTC."""
    if isinstance(day, str):
        day = _dt.date.fromisoformat(day[:10])
    return _dt.datetime(day.year, day.month, day.day, 23, 59, 59, 999999, tzinfo=ET).astimezone(_dt.timezone.utc)


def _as_of_utc(as_of):
    """Coerce date/datetime/ISO string to aware UTC. Bare dates -> end of NY day."""
    if as_of is None:
        return None
    if isinstance(as_of, _dt.datetime):
        return as_of.astimezone(_dt.timezone.utc) if as_of.tzinfo else as_of.replace(tzinfo=_dt.timezone.utc)
    if isinstance(as_of, _dt.date):
        return end_of_ny_day(as_of)
    s = str(as_of).strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return end_of_ny_day(_dt.date.fromisoformat(s))
    return textstore._ts(s)


def _clean_str(val):
    if val is None:
        return None
    s = _WS_RE.sub(" ", str(val)).strip()
    return s if s else None


def _norm_cik(val):
    s = _clean_str(val)
    if not s:
        return None
    if s.isdigit():
        return str(int(s))
    return s


def _norm_sic(val):
    s = _clean_str(val)
    if not s:
        return None
    if s.isdigit():
        n = int(s)
        if 0 < n <= 9999:
            return "%04d" % n
    return None


def _extract_company(source, m):
    if source in ("sec_8k", "sec_periodic"):
        return _clean_str(m.get("company"))
    if source == "openfda":
        return _clean_str(m.get("firm"))
    if source == "clinicaltrials":
        return _clean_str(m.get("sponsor"))
    if source == "federal_register":
        agencies = m.get("agencies")
        if isinstance(agencies, list) and agencies:
            # Last agency in the list is the most specific issuing bureau
            # (e.g. ["Transportation Department", "Federal Aviation Administration"]).
            return _clean_str(agencies[-1])
        return _clean_str(m.get("agency"))
    if source == "regulations":
        return _clean_str(m.get("agency"))
    if source == "doj_press":
        comps = m.get("components")
        if isinstance(comps, list) and comps:
            return _clean_str(comps[0])
        return "Department of Justice"
    if source == "courtlistener":
        return _clean_str(m.get("court"))
    if source == "yahoo_actions":
        return _clean_str(m.get("ticker"))
    if source == "usgs_quakes":
        return _clean_str(m.get("place") or m.get("region"))
    if source in ("fed_text", "fed_press"):
        return "Federal Reserve"
    if source == "fdic_press":
        return "FDIC"
    if source == "treasury_press":
        return "Treasury Department"
    if source == "fda_press":
        return "FDA"
    if source in ("fdic_failures", "fdic_failed_banks"):
        return _clean_str(m.get("bank_name") or m.get("institution") or m.get("company"))
    return _clean_str(m.get("company") or m.get("firm") or m.get("agency") or m.get("speaker"))


def _cell_group_and_entity(source, kind, company, cik, sic, doc_id):
    """Map a skeleton row to (cell_group, entity_key) for the burst cube."""
    if source == "sec_8k":
        if not sic:
            return None, None
        return sic[:3], (cik or doc_id)
    if source == "federal_register":
        ag = company or "Unknown agency"
        return "fedreg:%s" % ag, doc_id
    if source == "openfda":
        # Count distinct recalling firms per product class so a single firm
        # recalling 40 SKU sizes on one day counts as 1 firm, not 40.
        firm_key = company.lower() if company else doc_id
        return "fda:%s" % (kind or "recall"), firm_key
    if source == "doj_press":
        return "doj", doc_id
    if source in ("fdic_failures", "fdic_failed_banks"):
        return "fdic", doc_id
    if source in ("fed_press", "fdic_press", "treasury_press"):
        return source, doc_id
    return None, None


def _parse_meta(meta):
    if not meta:
        return {}
    if isinstance(meta, dict):
        return meta
    if isinstance(meta, str):
        try:
            v = json.loads(meta)
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}
    return {}


def _empty_cols():
    return {f.name: [] for f in CODES_SCHEMA}


def _write_deterministic_parquet(table, out_path):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = os.path.join(os.path.dirname(out_path), ".%s.tmp.%d" % (os.path.basename(out_path), os.getpid()))
    try:
        pq.write_table(table, tmp, **_PARQUET_OPTS)
        os.replace(tmp, out_path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _finalize_quarter(qtr, spill_path):
    """Sort one quarter's rows deterministically and write both codes and cube."""
    if spill_path and os.path.exists(spill_path):
        tbl = pq.read_table(spill_path, schema=CODES_SCHEMA)
    else:
        tbl = pa.Table.from_pydict(_empty_cols(), schema=CODES_SCHEMA)

    if tbl.num_rows > 1:
        tbl = tbl.sort_by([
            ("ny_day", "ascending"),
            ("published_at", "ascending"),
            ("doc_id", "ascending"),
            ("code_system", "ascending"),
            ("code", "ascending"),
            ("kind", "ascending"),
            ("family", "ascending"),
        ])

    _write_deterministic_parquet(tbl, quarter_path(qtr))

    # Build the companion daily entity-cell cube for this quarter.
    cube_map = {}
    if tbl.num_rows > 0:
        d_col = tbl.column("ny_day").to_pylist()
        s_col = tbl.column("source").to_pylist()
        cs_col = tbl.column("code_system").to_pylist()
        c_col = tbl.column("code").to_pylist()
        k_col = tbl.column("kind").to_pylist()
        f_col = tbl.column("family").to_pylist()
        co_col = tbl.column("company").to_pylist()
        cik_col = tbl.column("cik").to_pylist()
        sic_col = tbl.column("sic").to_pylist()
        id_col = tbl.column("doc_id").to_pylist()
        ts_col = tbl.column("published_at").to_pylist()
        for i in range(tbl.num_rows):
            src = s_col[i]
            if src not in BURST_SOURCES:
                continue
            cg, ek = _cell_group_and_entity(src, k_col[i], co_col[i], cik_col[i], sic_col[i], id_col[i])
            if cg is None:
                continue
            key = (d_col[i], src, cs_col[i], cg, c_col[i], k_col[i], f_col[i], ek)
            ts = ts_col[i]
            prev = cube_map.get(key)
            if prev is None or ts < prev:
                cube_map[key] = ts

    cube_cols = {f.name: [] for f in CUBE_SCHEMA}
    for key in sorted(cube_map):
        ny_d, src, cs, cg, code, k_name, fam, ek = key
        cube_cols["ny_day"].append(ny_d)
        cube_cols["source"].append(src)
        cube_cols["code_system"].append(cs)
        cube_cols["cell_group"].append(cg)
        cube_cols["code"].append(code)
        cube_cols["kind"].append(k_name)
        cube_cols["family"].append(fam)
        cube_cols["entity_key"].append(ek)
        cube_cols["min_published_at"].append(cube_map[key])

    cube_tbl = pa.Table.from_pydict(cube_cols, schema=CUBE_SCHEMA)
    _write_deterministic_parquet(cube_tbl, cube_path(qtr))
    return tbl.num_rows


def _open_duckdb(tmp_dir, mem_limit="512MB"):
    con = textstore.connect()                   # reads the documents parts: holds the store's read lock
    con.execute("SET TimeZone='UTC'")
    con.execute("SET memory_limit='%s'" % mem_limit)
    con.execute("SET threads=2")
    con.execute("SET preserve_insertion_order=false")
    con.execute("SET enable_progress_bar=false")
    con.execute("SET temp_directory=?", [tmp_dir])
    return con


def build(quarters=None):
    """Build per-quarter skeleton code files and companion burst cubes.

    Streams latest-version document rows (`textstore.DOC_LATEST`) in bounded
    memory. When `quarters` is given (iterable of 'YYYYQn' strings), only those
    quarters are rewritten; otherwise every quarter present in the document
    store is built. Returns summary dict with quarters, docs, rows, and
    catalogue_version.
    """
    if not textstore._has("documents"):
        out_qs = sorted(set(quarters)) if quarters else []
        for q in out_qs:
            _finalize_quarter(q, None)
        return {"quarters": out_qs, "docs": 0, "rows": 0, "catalogue_version": catalogue.CATALOGUE_VERSION}

    target_quarters = sorted(set(quarters)) if quarters is not None else None
    os.makedirs(codes_dir(), exist_ok=True)
    os.makedirs(cube_dir(), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix=".build-", dir=root())

    writers = {}
    spill_paths = {}
    buffers = {}
    docs_seen = 0

    def _flush(qtr):
        buf = buffers.get(qtr)
        if not buf or not buf["doc_id"]:
            return
        tbl = pa.Table.from_pydict(buf, schema=CODES_SCHEMA)
        if qtr not in writers:
            sp = os.path.join(tmp_dir, "%s.spill.parquet" % qtr)
            spill_paths[qtr] = sp
            writers[qtr] = pq.ParquetWriter(sp, CODES_SCHEMA, compression="snappy")
        writers[qtr].write_table(tbl)
        buffers[qtr] = _empty_cols()

    con = _open_duckdb(tmp_dir)
    try:
        doc_glob = textstore._glob("documents")
        if target_quarters is not None:
            # Resolve DOC_LATEST on lightweight columns first (excluding wide
            # meta JSON strings from the window buffer) so a nightly quarter
            # rebuild stays well under 1 GB RAM even at 3.6M+ documents.
            sql = """
                WITH win AS (
                    SELECT filename, file_row_number,
                           strftime(timezone('America/New_York', published_at), '%%Y')
                             || 'Q' || CAST(quarter(timezone('America/New_York', published_at)) AS VARCHAR) AS qtr
                    FROM read_parquet(?, union_by_name=true, filename=true, file_row_number=true)
                    WHERE published_at IS NOT NULL
                    QUALIFY %s
                ),
                picked AS (
                    SELECT filename, file_row_number, qtr
                    FROM win
                    WHERE qtr IN (SELECT unnest(?::VARCHAR[]))
                )
                SELECT d.doc_id, d.source, d.kind,
                       CASE WHEN d.entity_ids IS NOT NULL AND len(d.entity_ids) > 0
                            THEN d.entity_ids[1] ELSE NULL END AS entity,
                       d.published_at,
                       CAST(timezone('America/New_York', d.published_at) AS DATE) AS ny_day,
                       p.qtr,
                       d.meta
                FROM read_parquet(?, union_by_name=true, filename=true, file_row_number=true) d
                JOIN picked p USING (filename, file_row_number)
            """ % textstore.DOC_LATEST
            params = [doc_glob, target_quarters, doc_glob]
        else:
            sql = """
                WITH latest AS (
                    SELECT doc_id, source, kind, entity_ids, published_at, meta
                    FROM read_parquet(?, union_by_name=true)
                    WHERE published_at IS NOT NULL
                    QUALIFY %s
                )
                SELECT doc_id, source, kind,
                       CASE WHEN entity_ids IS NOT NULL AND len(entity_ids) > 0
                            THEN entity_ids[1] ELSE NULL END AS entity,
                       published_at,
                       CAST(timezone('America/New_York', published_at) AS DATE) AS ny_day,
                       strftime(timezone('America/New_York', published_at), '%%Y')
                         || 'Q' || CAST(quarter(timezone('America/New_York', published_at)) AS VARCHAR) AS qtr,
                       meta
                FROM latest
            """ % textstore.DOC_LATEST
            params = [doc_glob]

        cur = con.execute(sql, params)
        cat_ver = catalogue.CATALOGUE_VERSION
        reader = cur.to_arrow_reader(batch_size=50_000)
        for rec in reader:
            n = rec.num_rows
            if not n:
                continue
            doc_ids = rec.column(0).to_pylist()
            sources = rec.column(1).to_pylist()
            kinds = rec.column(2).to_pylist()
            entities = rec.column(3).to_pylist()
            pubs = rec.column(4).to_pylist()
            ny_days = rec.column(5).to_pylist()
            qtrs = rec.column(6).to_pylist()
            metas = rec.column(7).to_pylist()
            docs_seen += n
            for i in range(n):
                src = sources[i]
                m = _parse_meta(metas[i])
                codes = catalogue.classify(src, kinds[i], m)
                comp = _extract_company(src, m)
                cik = _norm_cik(m.get("cik"))
                sic = _norm_sic(m.get("sic"))
                tb = _clean_str(m.get("time_basis") or m.get("release_basis")) or "published_at"
                qtr = qtrs[i]
                buf = buffers.get(qtr)
                if buf is None:
                    buf = _empty_cols()
                    buffers[qtr] = buf
                did = doc_ids[i]
                ent = entities[i]
                pub = pubs[i]
                nd = ny_days[i]
                for c in codes:
                    buf["doc_id"].append(did)
                    buf["source"].append(src)
                    buf["code_system"].append(c["code_system"])
                    buf["code"].append(c["code"])
                    buf["kind"].append(c["kind"])
                    buf["family"].append(c["family"])
                    buf["entity"].append(ent)
                    buf["company"].append(comp)
                    buf["cik"].append(cik)
                    buf["sic"].append(sic)
                    buf["published_at"].append(pub)
                    buf["ny_day"].append(nd)
                    buf["time_basis"].append(tb)
                    buf["catalogue_version"].append(cat_ver)
                if len(buf["doc_id"]) >= _FLUSH_ROWS:
                    _flush(qtr)

        for qtr in list(buffers):
            _flush(qtr)
        for w in writers.values():
            w.close()
        writers.clear()
        textstore.done(con)       # and its read lock
        con = None

        all_quarters = sorted(set(spill_paths) | set(target_quarters or ()))
        total_rows = 0
        for qtr in all_quarters:
            total_rows += _finalize_quarter(qtr, spill_paths.get(qtr))

        return {
            "quarters": all_quarters,
            "docs": docs_seen,
            "rows": total_rows,
            "catalogue_version": cat_ver,
        }
    finally:
        for w in writers.values():
            try:
                w.close()
            except Exception:
                pass
        if con is not None:
            try:
                textstore.done(con)       # and its read lock
            except Exception:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)


def touched(since_recorded_at):
    """NY publication quarters affected by any document recorded after `since_recorded_at`.

    Includes ALL quarters across every stored version of each touched doc_id, so
    a document re-dated from one quarter to another triggers a rebuild of both
    its old quarter and its new quarter.
    """
    if not textstore._has("documents"):
        return []
    ts = _as_of_utc(since_recorded_at)
    con = textstore.connect()                   # reads the documents parts
    con.execute("SET TimeZone='UTC'")
    con.execute("SET enable_progress_bar=false")
    try:
        rows = con.execute("""
            WITH hit AS (
                SELECT DISTINCT doc_id
                FROM read_parquet(?, union_by_name=true)
                WHERE recorded_at > ?
            )
            SELECT DISTINCT
                strftime(timezone('America/New_York', d.published_at), '%Y')
                  || 'Q' || CAST(quarter(timezone('America/New_York', d.published_at)) AS VARCHAR) AS qtr
            FROM read_parquet(?, union_by_name=true) d
            JOIN hit h USING (doc_id)
            WHERE d.published_at IS NOT NULL
            ORDER BY 1
        """, [textstore._glob("documents"), ts, textstore._glob("documents")]).fetchall()
    finally:
        textstore.done(con)       # and its read lock
    return [r[0] for r in rows]


def available_quarters(subdir="codes"):
    """Sorted list of built 'YYYYQn' quarters on disk."""
    d = codes_dir() if subdir == "codes" else cube_dir()
    if not os.path.isdir(d):
        return []
    out = []
    for fn in os.listdir(d):
        if fn.endswith(".parquet") and not fn.startswith("."):
            out.append(fn[:-8])
    return sorted(out)


def quarters_between(start_day, end_day):
    """All 'YYYYQn' strings overlapping [start_day, end_day] inclusive."""
    if isinstance(start_day, str):
        start_day = _dt.date.fromisoformat(start_day[:10])
    if isinstance(end_day, str):
        end_day = _dt.date.fromisoformat(end_day[:10])
    if start_day > end_day:
        return []
    y, q = start_day.year, (start_day.month - 1) // 3 + 1
    ey, eq = end_day.year, (end_day.month - 1) // 3 + 1
    out = []
    while (y, q) <= (ey, eq):
        out.append("%04dQ%d" % (y, q))
        q += 1
        if q > 4:
            q = 1
            y += 1
    return out


def read_codes(start_day=None, end_day=None, as_of=None, sources=None, code_systems=None):
    """Read skeleton code rows with strict replay (`published_at <= as_of`).

    Opens only quarter files overlapping the requested range and at or before
    `as_of`. Returns a PyArrow Table matching CODES_SCHEMA.
    """
    as_of_ts = _as_of_utc(as_of)
    avail = available_quarters("codes")
    if not avail:
        return pa.Table.from_pydict(_empty_cols(), schema=CODES_SCHEMA)

    q_lo = quarter_of(start_day) if start_day is not None else avail[0]
    q_hi = quarter_of(end_day) if end_day is not None else avail[-1]
    if as_of_ts is not None:
        q_as = quarter_of(ny_date(as_of_ts))
        if q_as < q_hi:
            q_hi = q_as
    chosen = [quarter_path(q) for q in avail if q_lo <= q <= q_hi]
    if not chosen:
        return pa.Table.from_pydict(_empty_cols(), schema=CODES_SCHEMA)

    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    con.execute("SET enable_progress_bar=false")
    try:
        where = ["1=1"]
        params = [chosen]
        if start_day is not None:
            sd = _dt.date.fromisoformat(start_day[:10]) if isinstance(start_day, str) else start_day
            where.append("ny_day >= ?")
            params.append(sd)
        if end_day is not None:
            ed = _dt.date.fromisoformat(end_day[:10]) if isinstance(end_day, str) else end_day
            where.append("ny_day <= ?")
            params.append(ed)
        if as_of_ts is not None:
            where.append("published_at <= ?")
            params.append(as_of_ts)
        if sources:
            where.append("source IN (SELECT unnest(?::VARCHAR[]))")
            params.append(list(sources))
        if code_systems:
            where.append("code_system IN (SELECT unnest(?::VARCHAR[]))")
            params.append(list(code_systems))
        sql = "SELECT * FROM read_parquet(?) WHERE " + " AND ".join(where)
        sql += " ORDER BY ny_day, published_at, doc_id, code_system, code"
        tbl = con.execute(sql, params).to_arrow_table()
    finally:
        con.close()
    return tbl.cast(CODES_SCHEMA)


def rows(start_day, end_day, as_of, code_system=None, code=None, source=None, doc_ids=None):
    """Code rows as dicts, each with its burst `cell` (see bursts), for the answer page. Same replay rule."""
    tbl = read_codes(start_day, end_day, as_of, sources=[source] if source else None,
                     code_systems=[code_system] if code_system else None)
    if code is not None:
        import pyarrow.compute as pc
        tbl = tbl.filter(pc.equal(tbl.column("code"), code))
    if doc_ids is not None:
        import pyarrow.compute as pc
        tbl = tbl.filter(pc.is_in(tbl.column("doc_id"), value_set=pa.array(sorted(doc_ids), pa.string())))
    out = []
    for r in tbl.to_pylist():
        cg, _ek = _cell_group_and_entity(r["source"], r["kind"], r["company"], r["cik"], r["sic"], r["doc_id"])
        r["cell"] = "%s|%s|%s" % (r["source"], cg, r["code"]) if cg is not None else None
        out.append(r)
    return out


def status():
    """Summary of built skeleton quarters, row counts, and versions."""
    qs = available_quarters("codes")
    if not qs:
        return {"quarters": 0, "rows": 0, "min_quarter": None, "max_quarter": None,
                "catalogue_versions": [], "cube_quarters": len(available_quarters("cube"))}
    paths = [quarter_path(q) for q in qs]
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    try:
        row = con.execute("""
            SELECT count(*) AS n, min(ny_day), max(ny_day),
                   list(DISTINCT catalogue_version)
            FROM read_parquet(?)
        """, [paths]).fetchone()
    finally:
        con.close()
    return {
        "quarters": len(qs),
        "rows": int(row[0] or 0),
        "min_quarter": qs[0],
        "max_quarter": qs[-1],
        "min_day": row[1].isoformat() if row[1] else None,
        "max_day": row[2].isoformat() if row[2] else None,
        "catalogue_versions": sorted(v for v in (row[3] or []) if v is not None),
        "cube_quarters": len(available_quarters("cube")),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m kaiju.skeleton",
                                 description="Build or inspect per-quarter code skeleton files.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_build = sub.add_parser("build", help="Build per-quarter skeleton files from textstore documents.")
    p_build.add_argument("--quarters", nargs="*", default=None,
                         help="Specific YYYYQn quarters to rebuild (default: all).")
    p_build.add_argument("--since", default=None,
                         help="Rebuild only quarters touched after this ISO recorded_at timestamp.")
    sub.add_parser("status", help="Show skeleton coverage and row counts.")
    args = ap.parse_args(argv)

    if args.cmd == "build":
        qs = args.quarters
        bad = [q for q in qs or [] if len(q) != 6 or not q[:4].isdigit() or q[4] != "Q" or q[5] not in "1234"]
        if bad:
            ap.error("a quarter is named like 2023Q1, not %s" % ", ".join(bad))
        if args.since:
            qs = touched(args.since)
            if not qs:
                print(json.dumps({"quarters": [], "docs": 0, "rows": 0,
                                  "catalogue_version": catalogue.CATALOGUE_VERSION}))
                return 0
        res = build(quarters=qs)
        if qs is None or not os.path.exists(xbrl_assets_path()):
            res["xbrl_assets_rows"] = build_xbrl_assets()
        print(json.dumps(res))
        return 0
    if args.cmd == "status":
        print(json.dumps(status(), indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
