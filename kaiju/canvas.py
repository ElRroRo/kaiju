"""The canvas: a thesis that is a rewind anchor, not a note.

A design decision, implemented. The reasoning that made it a decision is worth
restating because it dictates the shape of this module: **"live versus frozen"
is a false choice, because the store is bitemporal.** A thesis carries the
`as_of` it was written on and defaults to what its author actually saw; one
toggle re-runs every panel on today's data; and Kaiju states the drift -
including the case that matters most, where a print has since been revised and
*the thesis rested on a number that no longer exists*.

Always-live would render a thesis silently unfalsifiable: the prose says one
thing, the chart says another, and a reader cannot tell whether the author was
wrong or the data moved underneath them. Always-frozen would throw away a
re-runnable object Kaiju already has.

**Storage.** Canvases live in the UI-owned metadata database, because an
asserted thing must be durable instantly (ADR 0001). Ingest never touches it,
so the writer-ownership split holds: ingest owns Parquet and `kaiju_sync`, the
UI owns `kaiju_meta`.

**The vault projection** is in `kaiju/vault.py`: Kaiju writes only its own
subtree, and reads the rest read-only.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import os
import threading
import uuid

import duckdb

from . import read

ROOT = os.environ.get("KAIJU_DATA", os.path.expanduser(os.path.join("~", "kaiju-data")))
META_DB = os.path.join(ROOT, "kaiju_meta.duckdb")

# Ref-counted per-path connection pool for `kaiju_meta.duckdb`.
#
# Concurrent FastAPI requests used to call `duckdb.connect(META_DB)` in
# parallel across worker threads, hitting DuckDB's `Unique file handle
# conflict: Cannot attach "kaiju_meta"` error (observed on /canvases).
# Sharing ONE underlying connection per path with a per-call `.cursor()`
# prevents the conflict while still closing the database file immediately
# when the last active caller closes, so out-of-process writers (`refit`,
# `autobackup`, `backup`, `sync`) are never blocked by an idle server.
_POOL_LOCK = threading.RLock()
_POOL = {}  # abs_path -> {"con": duckdb.DuckDBPyConnection, "refs": int, "ddl": set}


class _MetaCursor:
    """Thread-safe cursor wrapper that releases the shared meta connection on close."""

    def __init__(self, cur, path):
        self._cur = cur
        self._db_path = path
        self._closed = False
        self._live_edges = "edge_layer"

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._cur.close()
        finally:
            _release(self._db_path)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._cur, name)


def _release(path):
    with _POOL_LOCK:
        entry = _POOL.get(path)
        if not entry:
            return
        entry["refs"] -= 1
        if entry["refs"] <= 0:
            _POOL.pop(path, None)
            try:
                entry["con"].close()
            except Exception:
                pass


def run_ddl_once(con, key, fn):
    """Run `fn(con)` at most once per open shared connection under the pool lock.

    Prevents concurrent threads from racing on `CREATE TABLE IF NOT EXISTS` or
    `edge_live` sync when several requests arrive at once.
    """
    path = getattr(con, "_db_path", None)
    if path is None:
        fn(con)
        return
    with _POOL_LOCK:
        entry = _POOL.get(path)
        if entry is None:
            fn(con)
            return
        if key in entry["ddl"]:
            return
        fn(con)
        entry["ddl"].add(key)


def connect():
    """The UI-owned metadata database. Ingest must never open this."""
    os.makedirs(ROOT, exist_ok=True)
    path = os.path.abspath(META_DB)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _POOL_LOCK:
        entry = _POOL.get(path)
        if entry is None:
            raw = duckdb.connect(path)
            entry = {"con": raw, "refs": 0, "ddl": set()}
            _POOL[path] = entry
        entry["refs"] += 1
        cur = _MetaCursor(entry["con"].cursor(), path)
    try:
        run_ddl_once(cur, "canvas", lambda c: c.execute("""
            CREATE TABLE IF NOT EXISTS canvas (
                canvas_id   VARCHAR PRIMARY KEY,
                title       VARCHAR,
                prose       VARCHAR,
                as_of       DATE NOT NULL,
                series_ids  VARCHAR NOT NULL,   -- JSON list
                created_at  TIMESTAMP,
                updated_at  TIMESTAMP,
                published_at TIMESTAMP
            )"""))
    except Exception:
        cur.close()
        raise
    return cur


def create(title, series_ids, as_of=None, prose="", con=None):
    own = con is None
    con = con or connect()
    try:
        cid = uuid.uuid4().hex[:12]
        con.execute(
            "INSERT INTO canvas VALUES (?,?,?,?,?,now(),now(),NULL)",
            [cid, title, prose, as_of or _dt.date.today(),
             json.dumps(sorted(int(s) for s in series_ids))])
        return cid
    finally:
        if own:
            con.close()


def get(canvas_id, con=None):
    own = con is None
    con = con or connect()
    try:
        row = con.execute(
            "SELECT canvas_id, title, prose, as_of, series_ids, created_at, "
            "updated_at, published_at FROM canvas WHERE canvas_id=?",
            [canvas_id]).fetchone()
        if not row:
            return None
        return {"canvas_id": row[0], "title": row[1], "prose": row[2],
                "as_of": row[3].isoformat(), "series_ids": json.loads(row[4]),
                "created_at": str(row[5]), "updated_at": str(row[6]),
                "published_at": str(row[7]) if row[7] else None}
    finally:
        if own:
            con.close()


def listing(con=None):
    own = con is None
    con = con or connect()
    try:
        rows = con.execute(
            "SELECT canvas_id, title, as_of, updated_at, published_at "
            "FROM canvas ORDER BY updated_at DESC").fetchall()
        return [{"canvas_id": r[0], "title": r[1], "as_of": r[2].isoformat(),
                 "updated_at": str(r[3]),
                 "published_at": str(r[4]) if r[4] else None} for r in rows]
    finally:
        if own:
            con.close()


def mark_published(canvas_id, con=None):
    """Record that the canvas was written to the vault, so the screen still knows after a reload."""
    own = con is None
    con = con or connect()
    try:
        con.execute("UPDATE canvas SET published_at=now() WHERE canvas_id=?", [canvas_id])
        return get(canvas_id, con=con)
    finally:
        if own:
            con.close()


def update(canvas_id, title=None, prose=None, series_ids=None, con=None):
    own = con is None
    con = con or connect()
    try:
        cur = get(canvas_id, con=con)
        if not cur:
            return None
        con.execute(
            "UPDATE canvas SET title=?, prose=?, series_ids=?, updated_at=now() "
            "WHERE canvas_id=?",
            [title if title is not None else cur["title"],
             prose if prose is not None else cur["prose"],
             json.dumps(sorted(int(s) for s in
                               (series_ids if series_ids is not None
                                else cur["series_ids"]))),
             canvas_id])
        return get(canvas_id, con=con)
    finally:
        if own:
            con.close()


def falsify(canvas_id, con=None, max_depth=2, max_paths=60):
    """What would have to move, and when, if this thesis is right.

    **The gap this closes.** `drift` says what has changed *under* a thesis,
    which is backward-looking. Nothing in a canvas says what the thesis
    predicts, so a canvas cannot be wrong - it can only be drifted-upon. That
    makes it the one object in Kaiju held to a lower evidentiary standard than
    everything around it, which is exactly backwards for the object that
    carries the owner's own claim.

    So: seed the scenario engine at this canvas' anchors and return the series
    the measured transmission layer says should move, ordered by measured
    onset. The list is dated, so it can be checked later against what actually
    happened rather than argued about.

    **This is not a forecast and the payload says so throughout.** It carries
    no effect sizes - `kaiju/scenario.py` refuses to compose those, for the
    reason `propagate` states - and it is not a claim that the thesis is
    right. It is the list of places to look if it is.
    """
    own = con is None
    con = con or connect()
    try:
        c = get(canvas_id, con=con)
    finally:
        if own:
            con.close()
    if not c:
        return None

    from . import ontology, scenario
    ocon = ontology.connect()
    try:
        out = scenario.for_series(ocon, c["series_ids"], max_depth=max_depth,
                                  max_paths=max_paths)
    finally:
        ocon.close()

    out.update({
        "canvas_id": canvas_id,
        "title": c["title"],
        "as_of": c["as_of"],
        "generated_on": _dt.date.today().isoformat(),
        "anchors": c["series_ids"],
        "headline": (
            "nothing measured leads anywhere from this thesis' anchors, so it "
            "cannot be falsified from the transmission layer yet"
            if not out.get("measured") else
            "%d measured channel%s lead%s away from this thesis' anchors; if "
            "it is right, these are where it should show first"
            % (out["measured"], "" if out["measured"] == 1 else "s",
               "s" if out["measured"] == 1 else "")),
        "standing": ("this is a watch list, not a forecast. It carries no "
                     "effect sizes and makes no claim that the thesis is "
                     "correct - only that these are the series the measured "
                     "layer says would move first if it were"),
    })
    return out


def drift(canvas_id, con=None, today=None):
    """What has changed under this thesis since it was written.

    This is the whole point of a design decision. Three things are reported and they
    are not the same kind of fact:

      `revised`  a value the author saw has since been restated. **This is the
                 case that matters most** - the thesis may rest on a number
                 that no longer exists.
      `new`      periods that have arrived since. Ordinary, but it is what
                 makes the live view differ from the frozen one.
      `moved`    how far the latest value has travelled since the as_of.

    A thesis whose numbers were silently updated under it would be
    unfalsifiable, which is precisely what always-live rendering would have
    produced.
    """
    own = con is None
    con = con or connect()
    try:
        c = get(canvas_id, con=con)
    finally:
        if own:
            con.close()
    if not c:
        return None

    as_of = _dt.date.fromisoformat(c["as_of"])
    ids = c["series_ids"]
    then = read.panel_as_of(ids, as_of)
    today = today or _dt.date.today()   # a rewound page reads 'now' as of its own date
    now = read.panel_as_of(ids, today)
    cat = {x["series_id"]: x for x in read.catalog(limit=100000)}

    out = []
    for sid in ids:
        a, b = then.get(sid) or {}, now.get(sid) or {}
        meta = cat.get(sid, {})
        revised = []
        for d, v in a.items():
            if d in b and b[d] != v:
                revised.append({"ref_date": d.isoformat(), "was": v,
                                "now": b[d]})
        new = sorted(set(b) - set(a))
        latest_then = max(a) if a else None
        latest_now = max(b) if b else None
        out.append({
            "series_id": sid,
            "code": "%s/%s" % (meta.get("source"), meta.get("source_code")),
            "title": meta.get("title"),
            "revised": sorted(revised, key=lambda r: r["ref_date"])[-10:],
            "n_revised": len(revised),
            "n_new_periods": len(new),
            "latest_then": (None if latest_then is None else
                            {"ref_date": latest_then.isoformat(),
                             "value": a[latest_then]}),
            "latest_now": (None if latest_now is None else
                           {"ref_date": latest_now.isoformat(),
                            "value": b[latest_now]}),
        })

    total_revised = sum(s["n_revised"] for s in out)
    return {
        "canvas_id": canvas_id,
        "as_of": c["as_of"],
        "today": today.isoformat(),
        "series": out,
        "total_revised": total_revised,
        "headline": (
            "nothing this thesis rested on has been revised"
            if total_revised == 0 else
            "%d observation%s this thesis rested on %s since been revised"
            % (total_revised, "" if total_revised == 1 else "s",
               "has" if total_revised == 1 else "have")),
    }
