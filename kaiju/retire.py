"""Retiring a series: getting a dead one out of the way without losing it.

A design decision split this deliberately. **Quarantine is automatic** - a
series that stops advancing drops out of the scan on its own. **Retirement is
always a human act**, because transport faults impersonate death convincingly:
`si3.bcentral.cl` fails DNS under Python while resolving for curl, and an
auto-retire rule would have killed a live source over a resolver quirk.

So this module is the human's half. It does one thing and refuses to do the
other.

**Retire is not delete, and the difference is the whole design.** Locked
a design decision says a day of history not accumulated is unrecoverable at any
price; a day of history *deleted* is exactly as unrecoverable, and a series
that has been quiet for two years is precisely the one whose archive nobody
else is keeping. So a retired series:

  * disappears from the scan, the cross-section, the relationship library, the
    nowcast, the calendar and the picker's default view;
  * stops being fetched, so a hundred dead series stop costing a hundred
    requests a night;
  * **keeps every observation it ever had**, stays queryable by id, and comes
    back in full with a single `restore`.

That is what a design decision asked for in as many words: *"stops feeding the scan,
the nowcast and the relationship library, while staying queryable with its
history intact."*

**State lives in the UI-owned metadata database**, because retiring is a user
action and must be durable the instant it is made (ADR 0001). Ingest cannot
open that file while the UI holds it, so retirement is also **published to
`retired.parquet`**, which ingest reads lock-free - the mirror of the catalogue
being exported the other way. Ownership stays disjoint by format.

Pure ASCII by project convention.
"""

import datetime as _dt
import os

import pyarrow as pa
import pyarrow.parquet as pq

from .canvas import connect as _meta_connect, run_ddl_once as _run_ddl_once
from . import read

RETIRED_PARQUET = os.path.join(read.ROOT, "retired.parquet")

# The reasons a human retires something. Free text is allowed, but these are
# the ones the bulk actions use, and naming them keeps the record answerable
# later: "why is this gone" should never be a shrug.
REASON_DISCONTINUED = "apparently discontinued"
REASON_OVERDUE = "overdue past usefulness"
REASON_MANUAL = "retired by hand"


def connect():
    con = _meta_connect()
    try:
        _run_ddl_once(con, "retired", lambda c: c.execute("""
            CREATE TABLE IF NOT EXISTS retired (
                series_id   INTEGER NOT NULL,
                reason      VARCHAR,
                note        VARCHAR,
                retired_at  TIMESTAMP NOT NULL,
                restored_at TIMESTAMP
            )"""))
    except Exception:
        con.close()
        raise
    return con


def retired_ids(con=None):
    """Every series currently retired."""
    own = con is None
    con = con or connect()
    try:
        return {r[0] for r in con.execute(
            "SELECT series_id FROM retired WHERE restored_at IS NULL"
        ).fetchall()}
    finally:
        if own:
            con.close()


def retire(series_ids, reason=REASON_MANUAL, note=None, con=None):
    """Retire a set of series. Idempotent; returns how many newly went."""
    own = con is None
    con = con or connect()
    try:
        have = retired_ids(con)
        fresh = [int(s) for s in series_ids if int(s) not in have]
        now = _dt.datetime.now()
        for sid in fresh:
            con.execute("INSERT INTO retired VALUES (?,?,?,?,NULL)",
                        [sid, reason, note, now])
        if fresh:
            publish(con)
        return len(fresh)
    finally:
        if own:
            con.close()


def restore(series_ids, con=None):
    """Bring retired series back. The reason retiring is safe to do freely."""
    own = con is None
    con = con or connect()
    try:
        ids = [int(s) for s in series_ids]
        if not ids:
            return 0
        n = con.execute(
            "SELECT count(*) FROM retired WHERE restored_at IS NULL "
            "AND series_id IN (%s)" % ",".join("?" for _ in ids),
            ids).fetchone()[0]
        con.execute(
            "UPDATE retired SET restored_at = now() WHERE restored_at IS NULL "
            "AND series_id IN (%s)" % ",".join("?" for _ in ids), ids)
        if n:
            publish(con)
        return n
    finally:
        if own:
            con.close()


def publish(con=None):
    """Write `retired.parquet` for ingest to read without taking a lock.

    Written to a temporary file and renamed, so a reader sees either the whole
    old list or the whole new one - the same discipline as the catalogue.
    """
    own = con is None
    con = con or connect()
    try:
        rows = con.execute(
            "SELECT series_id, reason, note, retired_at FROM retired "
            "WHERE restored_at IS NULL ORDER BY series_id").fetchall()
        tbl = pa.table({
            "series_id": pa.array([r[0] for r in rows], pa.int32()),
            "reason": pa.array([r[1] for r in rows], pa.string()),
            "note": pa.array([r[2] for r in rows], pa.string()),
            "retired_at": pa.array([r[3] for r in rows], pa.timestamp("us")),
        })
        tmp = RETIRED_PARQUET + ".tmp"
        pq.write_table(tbl, tmp, compression="zstd")
        os.replace(tmp, RETIRED_PARQUET)
        return tbl.num_rows
    finally:
        if own:
            con.close()


def published_ids():
    """What ingest sees. Reads the Parquet, never the database."""
    if not os.path.isfile(RETIRED_PARQUET):
        return set()
    try:
        return set(pq.read_table(RETIRED_PARQUET,
                                 columns=["series_id"])["series_id"].to_pylist())
    except Exception:
        # An unreadable retirement list must never stop an ingest: the cost of
        # ignoring it is fetching some dead series, and the cost of failing on
        # it is the design's lost night.
        return set()


def listing(con=None, catalogue=None):
    """Retired series with enough context to decide about restoring them."""
    own = con is None
    con = con or connect()
    try:
        rows = con.execute(
            "SELECT series_id, reason, note, retired_at FROM retired "
            "WHERE restored_at IS NULL ORDER BY retired_at DESC").fetchall()
        try:
            cat = {c["series_id"]: c for c in
                   (catalogue or read.catalog(limit=200000, include_retired=True))}
        except read.StoreNotReady:
            cat = {}                    # nothing stored yet: the retired rows still list, without titles
        out = []
        for sid, reason, note, at in rows:
            m = cat.get(sid, {})
            out.append({"series_id": sid, "reason": reason, "note": note,
                        "retired_at": at.isoformat() if at else None,
                        "source": m.get("source"),
                        "code": m.get("source_code"),
                        "title": m.get("title"),
                        "last_ref_date": (m.get("last_ref_date").isoformat()
                                          if m.get("last_ref_date") else None)})
        return out
    finally:
        if own:
            con.close()
