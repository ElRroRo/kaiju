"""Arbitrary read-only SQL over the store, in a sandbox DuckDB latches shut.

A design decision. The owner chose an unrestricted query surface over curated
tools, and the reach is the point: a join across 15,144 series with a window
function is a question no cockpit screen will ever offer, and models write SQL
well. What the decision does **not** do is take the safety on trust.

**Why a sandbox is needed at all.** A plain `SELECT` can read any file on the
machine - `SELECT * FROM read_json('...')` is a `SELECT` by every syntactic
test - and `kaiju.local.json` holds four API keys in exactly the shape a JSON
reader returns. So statement typing alone is not enough; the filesystem has to
be closed too.

**The two mechanisms, both verified against DuckDB 1.5.5 rather than assumed:**

1. `SET allowed_directories=[<store>]` then `SET enable_external_access=false`.
   Reads inside the store still work; anything outside is a `Permission Error`;
   and the latch is **one-way** - `SET enable_external_access=true` answers
   *"Cannot enable external access while database is running"* and
   `SET allowed_directories=['C:/']` answers *"Cannot change allowed_directories
   when enable_external_access is disabled"*.

2. `con.extract_statements()` types every statement in the text. Exactly one is
   admitted, and it must be a `SELECT`. That rejects `ATTACH`, `COPY`,
   `CREATE`, `LOAD`, and multi-statement injection, since `SELECT 1; DROP TABLE
   t` parses as two statements rather than one.

   **`ATTACH` is the load-bearing rejection.** It is what stops an agent
   opening `kaiju_sync.duckdb`, taking the ingest lock and killing the nightly
   run - which a design decision calls unrecoverable at any price.

**A design decision: the correct read is offered, and bypassing it is said out loud.**
`obs` is a view carrying the full bitemporal logic bound to the session's
`as_of`. `obs_flat` and `obs_rev` are the raw layers, reachable exactly as the
owner asked. A query that reads them comes back with a `vintage_warning`
derived from **the parsed statement**, via `json_serialize_sql`, rather than a
regex over the text - a regex would fire on the word in a comment and miss an
aliased CTE.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import os
import threading

import duckdb

from . import read

DEFAULT_LIMIT = 50000
MAX_LIMIT = 200000
DEFAULT_TIMEOUT_S = 30

# Statement types DuckDB reports that this module will run. Exactly one, and
# only this one. `PRAGMA` also reports as SELECT and is harmless.
_ALLOWED = ("SELECT",)

_RAW_LAYERS = ("obs_flat", "obs_rev")
# Table functions that reach the filesystem directly. Inside the sandbox they
# can only reach the store, but reaching it this way skips the vintage logic.
_RAW_FUNCTIONS = ("read_parquet", "parquet_scan", "read_csv", "read_csv_auto",
                  "read_json", "read_json_auto", "read_text", "read_blob",
                  "glob")


class QueryRefused(Exception):
    """The statement was not one this surface will run, and why."""


def _walk(node, tables, functions):
    """Collect base-table names and function names from a serialized AST."""
    if isinstance(node, dict):
        if node.get("type") == "BASE_TABLE" and node.get("table_name"):
            tables.add(node["table_name"].lower())
        # A table function appears as its own node with a function_name; a
        # scalar function call does too, which is harmless - we only match
        # against the file-reading names.
        name = node.get("function_name")
        if isinstance(name, str):
            functions.add(name.lower())
        for v in node.values():
            _walk(v, tables, functions)
    elif isinstance(node, list):
        for v in node:
            _walk(v, tables, functions)


def _parse(con, sql):
    """(statement types, base tables, functions) for one statement of SQL.

    Raises `QueryRefused` on anything this surface will not run, naming the
    reason rather than answering with a bare failure - the same discipline the
    adapters owe a dead source.
    """
    try:
        statements = con.extract_statements(sql)
    except duckdb.Error as e:
        raise QueryRefused("that is not valid SQL: %s" % e)
    if not statements:
        raise QueryRefused("no statement found")
    kinds = [s.type.name for s in statements]
    if len(statements) > 1:
        raise QueryRefused(
            "one statement per call; this text parses as %d (%s). "
            "Multi-statement text is how a write hides behind a read."
            % (len(statements), ", ".join(kinds)))
    if kinds[0] not in _ALLOWED:
        raise QueryRefused(
            "this surface runs SELECT only; that statement is %s. Writes go "
            "through the named tools so the pending queue cannot be bypassed "
            ", and ATTACH in particular would let this "
            "process take the ingest lock and stop the nightly run."
            % kinds[0])
    tables, functions = set(), set()
    try:
        ast = json.loads(con.execute("SELECT json_serialize_sql(?)",
                                     [sql]).fetchone()[0])
        if not ast.get("error"):
            _walk(ast.get("statements"), tables, functions)
    except duckdb.Error:
        # Detection is a courtesy; refusing the query because the AST could
        # not be serialised would trade a warning for an outage.
        pass
    return kinds[0], tables, functions


def _views(con, as_of):
    """Bind `catalog`, `obs`, `obs_all` and the raw layers into the session.

    `obs` carries `panel_as_of`'s exact bitemporal logic with `as_of` baked in
    as a literal, because a view cannot take a parameter. That is why a
    connection is per-call rather than pooled.
    """
    d = as_of.isoformat()
    con.execute("CREATE VIEW catalog AS SELECT * FROM read_parquet('%s')"
                % read.CATALOG.replace("\\", "/").replace("'", "''"))

    retired = os.path.join(read.ROOT, "retired.parquet")
    if os.path.isfile(retired):
        con.execute("CREATE VIEW retired AS SELECT * FROM read_parquet('%s')"
                    % retired.replace("\\", "/").replace("'", "''"))
    else:
        con.execute("CREATE VIEW retired AS "
                    "SELECT NULL::INTEGER AS series_id WHERE FALSE")

    has_rev = read._has("obs_rev")
    has_flat = read._has("obs_flat")
    if has_rev:
        con.execute("CREATE VIEW obs_rev AS SELECT * FROM read_parquet('%s', "
                    "hive_partitioning=true)" % read._glob("obs_rev"))
    if has_flat:
        con.execute("CREATE VIEW obs_flat AS SELECT * FROM read_parquet('%s', "
                    "hive_partitioning=true)" % read._glob("obs_flat"))

    # The promoted set. An `obs_flat` row for a series that has since started
    # revising is superseded, and reading it is the silent-wrong-number case
    # a design decision exists to warn about.
    promoted = ("SELECT series_id FROM read_parquet('%s') WHERE revising"
                % read.CATALOG.replace("\\", "/").replace("'", "''"))

    parts = []
    if has_rev:
        parts.append("""
            SELECT series_id, ref_date, value, vintage_date FROM (
              SELECT series_id, ref_date, value, vintage_date, row_number() OVER
                     (PARTITION BY series_id, ref_date
                      ORDER BY vintage_date DESC, ingested_at DESC) rn
              FROM obs_rev WHERE vintage_date <= DATE '%s'
            ) WHERE rn = 1""" % d)
    if has_flat:
        # No vintages and no forecasts in the flat layer, so `obs_all` must NOT
        # lift its date filter: v0.5.0 did, and a rewound query saw flat rows
        # (Treasury, GSW, FX) from after the rewind date.
        parts.append("""
            SELECT series_id, ref_date, value, NULL::DATE AS vintage_date
            FROM obs_flat WHERE series_id NOT IN (%s) AND %s""" % (
                promoted, read.flat_visible(d)))
    if not parts:
        parts.append("SELECT NULL::INTEGER AS series_id, NULL::DATE AS "
                     "ref_date, NULL::DOUBLE AS value, NULL::DATE AS "
                     "vintage_date WHERE FALSE")
    body = " UNION ALL ".join(parts)

    # Two views, and the difference is a design decision: the reference-date filter
    # is what stops tomorrow's outturn leaking into a rewind, but it also hides
    # a forecast, which legitimately refers to a period that has not happened.
    # `obs_all` lifts THAT filter and never the vintage one.
    con.execute("CREATE VIEW obs_all AS %s" % body)
    con.execute("CREATE VIEW obs AS SELECT * FROM obs_all "
                "WHERE ref_date <= DATE '%s'" % d)


def _latch(con):
    """Close the filesystem around the store. One way, by DuckDB's own rules."""
    root = os.path.abspath(read.ROOT).replace("\\", "/").replace("'", "''")
    con.execute("SET allowed_directories=['%s']" % root)
    con.execute("SET enable_external_access=false")


def _vintage_warning(con, tables, functions):
    """What to say when a query went round the `obs` view.

    Counts the promoted series rather than hand-waving, because "some rows may
    be superseded" is the kind of warning a reader learns to ignore.
    """
    raw = sorted(t for t in tables if t in _RAW_LAYERS)
    fns = sorted(f for f in functions if f in _RAW_FUNCTIONS)
    if not raw and not fns:
        return None
    try:
        n = con.execute(
            "SELECT count(*) FROM read_parquet('%s') WHERE revising"
            % read.CATALOG.replace("\\", "/").replace("'", "''")).fetchone()[0]
    except duckdb.Error:
        n = None
    what = ", ".join(raw + ["%s()" % f for f in fns])
    said = ("this query read %s directly rather than the `obs` view, so no "
            "bitemporal logic was applied to it." % what)
    if "obs_flat" in raw:
        said += (" %s series in the store are revising, and their `obs_flat` "
                 "rows are SUPERSEDED."
                 % ("%d" % n if n is not None else "Some"))
    if "obs_rev" in raw:
        said += (" `obs_rev` holds one row per (series, reference date, "
                 "vintage); without a row_number() over "
                 "(PARTITION BY series_id, ref_date ORDER BY vintage_date "
                 "DESC, ingested_at DESC) filtered at your as_of, it returns "
                 "several vintages of the same observation.")
    said += (" Results are not as-of-correct. Use `obs` unless you meant "
             "vintage archaeology.")
    return said


def run(sql, as_of=None, limit=DEFAULT_LIMIT, timeout_s=DEFAULT_TIMEOUT_S):
    """Run one read-only SELECT against the store and return rows as dicts.

    `truncated` is reported rather than silently applied, the same discipline
    `slice_table` owes its caller.
    """
    read._require_catalog()
    as_of = as_of or _dt.date.today()
    limit = max(1, min(int(limit), MAX_LIMIT))
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise QueryRefused("empty query")

    con = duckdb.connect()
    try:
        kind, tables, functions = _parse(con, text)
        _views(con, as_of)
        _latch(con)

        timer = threading.Timer(timeout_s, con.interrupt)
        timer.daemon = True
        timer.start()
        try:
            cur = con.execute("SELECT * FROM (%s\n) LIMIT %d"     # the newline: a closing -- comment
                              % (text, limit + 1))                # cannot swallow the bracket and the limit
            rows = cur.fetchall()
            cols = [c[0] for c in cur.description]
        except duckdb.InterruptException:
            raise QueryRefused(
                "query exceeded %ds and was interrupted. The store holds 8.1M "
                "observations; narrow it with a WHERE on series_id or "
                "ref_date, or aggregate." % timeout_s)
        except duckdb.Error as e:
            msg = str(e)
            if "file system operations are disabled" in msg or "Permission" in msg:
                raise QueryRefused(
                    "that path is outside the store. This session can read "
                    "%s and nothing else: %s"
                    % (read.ROOT, msg.splitlines()[0]))
            raise QueryRefused(msg.splitlines()[0])
        finally:
            timer.cancel()

        truncated = len(rows) > limit
        rows = rows[:limit]
        out = {
            "as_of": as_of.isoformat(),
            "statement": kind,
            "columns": cols,
            "row_count": len(rows),
            "truncated": truncated,
            "rows": [dict(zip(cols, r)) for r in rows],
        }
        if truncated:
            out["truncated_note"] = (
                "stopped at %d rows; there are more. Raise `limit` (max %d) "
                "or aggregate rather than assuming this is the whole answer."
                % (limit, MAX_LIMIT))
        warning = _vintage_warning(con, tables, functions)
        if warning:
            out["vintage_warning"] = warning
        return out
    finally:
        con.close()


def tables(as_of=None):
    """What this session can see, and what each thing means.

    Returned to the agent rather than left in a tool description, because a
    description is read once at connection time and this is read at the moment
    it matters.
    """
    as_of = as_of or _dt.date.today()
    return {
        "as_of": as_of.isoformat(),
        "views": {
            "catalog": "the series catalogue: series_id, source, source_code, "
                       "title, unit, freq, revising, first_seen, "
                       "last_ref_date, last_sync_at, n_obs",
            "obs": "RECOMMENDED. series_id, ref_date, value, vintage_date - "
                   "one row per (series, reference date), resolved to what "
                   "was knowable on as_of. Forecasts are excluded because "
                   "their reference date is in the future.",
            "obs_all": "`obs` with the reference-date filter lifted so "
                       "forecasts are visible. The VINTAGE filter is never "
                       "lifted: you still see only what had been published "
                       "by as_of.",
            "obs_flat": "RAW. Observations for series that have never been "
                        "revised - but rows survive here for series later "
                        "promoted to revising, and those are superseded.",
            "obs_rev": "RAW. One row per (series, reference date, vintage). "
                       "Reading it without resolving vintages returns the "
                       "same observation several times.",
            "retired": "series the owner has hidden. They keep every "
                       "observation; `catalog` still lists them.",
        },
        "rules": [
            "one statement per call, SELECT only",
            "the filesystem is closed to everything outside %s" % read.ROOT,
            "default %d rows, %d maximum, %ds timeout"
            % (DEFAULT_LIMIT, MAX_LIMIT, DEFAULT_TIMEOUT_S),
        ],
    }
