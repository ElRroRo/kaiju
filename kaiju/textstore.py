"""The concept map's store: documents, mentions, nested events, themes, overrides. Built on the rules ADR 0001 already settled for numbers:

- **Parquet on disk, DuckDB only as the query engine.** Writers append Parquet
  parts; readers open an in-memory DuckDB over them and never hold a lock, so a
  reader can never make the nightly capture fail.
- **A rewind is a pure function of (store, as_of).** Everything a reader sees
  for a past date is reconstructible from what is stored.

**What each level knows about time.**

- A DOCUMENT has `published_at` (when it became public: EDGAR's acceptance time,
  a statement's release time) and `recorded_at` (when Kaiju fetched it). A
  rewind to T sees a document only if `published_at <= T`.
- Re-running an extractor appends newer rows under the same ids; views keep
  the latest recorded row per document and per mention.
- A MENTION inherits its document's `published_at`. It also records which
  extractor produced it (`extractor`, `extractor_version`), because a 2008
  filing read by a model trained in 2026 is a pseudo-real-time reading, the same
  distinction the paper draws between tier 1 and tier 2.
- An EVENT is nested: `parent_event_id` links a part (a dissent, a deal's
  financial effect) to its announcement or meeting. Membership is stored per
  mention with the time the assignment became possible (`valid_from`, the
  member mention's publication time). A rewind to T keeps only members with
  `valid_from <= T`; an event with no member left does not exist at T.
  That is only honest if the BUILDER was causal: it assigned each mention using
  earlier mentions only. Builders declare it (`causal`), and a rewind uses
  causal builds only unless asked otherwise. A batch grouping that looked at
  the whole corpus is still useful today, but it would leak hindsight into the
  past, so it is never shown for a past date by default.
- A THEME is held as dated SNAPSHOTS, each fitted on documents published up to
  its `snapshot_as_of`. A rewind to T uses the latest snapshot at or before T.
  A theme fitted on the whole corpus (BERTopic's over-time mode) would leak the
  future; the expanding-window snapshot is how avoids it.
- An OVERRIDE is the owner's correction (merge, split, rename, reject),
  `created_at` on the wall clock. Corrections are hindsight by nature, so a
  rewind to T applies only overrides created by T, unless the caller asks for
  `with_corrections=True`, in which case every answer says so.

Paths are read on every call, never at import time: the test suite learned the
hard way (tests/_tmproot.py) that import-time constants follow whichever module
was imported first.

Pure ASCII by project convention.
"""

import contextlib
import datetime as _dt
import json
import os
import sys
import threading
import time
import uuid
import weakref

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

TABLES = {
    "documents": pa.schema([
        ("doc_id", pa.string()), ("source", pa.string()), ("kind", pa.string()),
        ("url", pa.string()), ("title", pa.string()),
        ("published_at", pa.timestamp("us", tz="UTC")), ("recorded_at", pa.timestamp("us", tz="UTC")),
        ("entity_ids", pa.list_(pa.string())), ("language", pa.string()),
        ("chars", pa.int64()), ("content_hash", pa.string()), ("raw_kept", pa.bool_()),
        ("meta", pa.string()),
    ]),
    "mentions": pa.schema([
        ("mention_id", pa.string()), ("doc_id", pa.string()), ("source", pa.string()),
        ("published_at", pa.timestamp("us", tz="UTC")), ("recorded_at", pa.timestamp("us", tz="UTC")),
        ("entity_id", pa.string()), ("entity_text", pa.string()), ("entity_type", pa.string()),
        ("entity_role", pa.string()), ("counterparty", pa.string()), ("entities", pa.list_(pa.string())),
        ("what", pa.string()), ("event_type", pa.string()), ("modality", pa.string()),
        ("happened_on", pa.string()), ("effective_on", pa.string()), ("refers_to", pa.string()),
        ("condition", pa.string()), ("basis", pa.string()), ("note", pa.string()),
        ("places", pa.list_(pa.string())), ("amounts", pa.string()),
        ("macro_link", pa.string()), ("evidence", pa.string()), ("confidence", pa.string()),
        ("extractor", pa.string()), ("extractor_version", pa.string()),
    ]),
    "events": pa.schema([
        ("event_id", pa.string()), ("parent_event_id", pa.string()), ("build_id", pa.string()),
        ("title", pa.string()), ("date_start", pa.string()), ("date_end", pa.string()),
        ("event_type", pa.string()), ("caused_by", pa.string()),
        ("recorded_at", pa.timestamp("us", tz="UTC")),
    ]),
    "members": pa.schema([
        ("event_id", pa.string()), ("mention_id", pa.string()), ("build_id", pa.string()),
        ("valid_from", pa.timestamp("us", tz="UTC")),
    ]),
    "builds": pa.schema([
        ("build_id", pa.string()), ("builder", pa.string()), ("version", pa.string()),
        ("causal", pa.bool_()), ("started_at", pa.timestamp("us", tz="UTC")), ("note", pa.string()),
    ]),
    "themes": pa.schema([
        ("theme_id", pa.string()), ("snapshot_as_of", pa.timestamp("us", tz="UTC")),
        ("name", pa.string()), ("description", pa.string()), ("seeded", pa.bool_()),
        ("build_id", pa.string()),
        ("labels", pa.list_(pa.string())),
        ("activity", pa.string()),
        ("recorded_at", pa.timestamp("us", tz="UTC")),
    ]),
    "theme_members": pa.schema([
        ("theme_id", pa.string()), ("snapshot_as_of", pa.timestamp("us", tz="UTC")),
        ("concept_id", pa.string()), ("event_id", pa.string()), ("build_id", pa.string()),
        ("recorded_at", pa.timestamp("us", tz="UTC")),
    ]),
    "entities": pa.schema([
        ("entity_id", pa.string()), ("kind", pa.string()), ("name", pa.string()),
        ("aliases", pa.list_(pa.string())), ("cik", pa.string()), ("lei", pa.string()),
        ("tickers", pa.list_(pa.string())), ("exchanges", pa.list_(pa.string())),
        ("sic", pa.string()), ("sector", pa.string()), ("state_of_incorporation", pa.string()),
        ("country", pa.string()), ("addresses", pa.string()), ("source", pa.string()),
        ("recorded_at", pa.timestamp("us", tz="UTC")),
    ]),
    "overrides": pa.schema([
        ("override_id", pa.string()), ("kind", pa.string()), ("payload", pa.string()),
        ("reason", pa.string()), ("author", pa.string()),
        ("created_at", pa.timestamp("us", tz="UTC")),
    ]),
    "concepts": pa.schema([
        ("concept_id", pa.string()), ("build_id", pa.string()),
        ("born_at", pa.timestamp("us", tz="UTC")), ("label", pa.string()),
        ("recorded_at", pa.timestamp("us", tz="UTC")),
    ]),
    "concept_members": pa.schema([
        ("concept_id", pa.string()), ("mention_id", pa.string()), ("build_id", pa.string()),
        ("assigned_at", pa.timestamp("us", tz="UTC")), ("cosine", pa.float32()),
        ("recorded_at", pa.timestamp("us", tz="UTC")),
    ]),
    "concept_labels": pa.schema([
        ("concept_id", pa.string()), ("snapshot_as_of", pa.timestamp("us", tz="UTC")),
        ("build_id", pa.string()), ("label", pa.string()),
        ("top_terms", pa.list_(pa.string())), ("representative_phrases", pa.list_(pa.string())),
        ("recorded_at", pa.timestamp("us", tz="UTC")),
    ]),
}

OVERRIDE_KINDS = (
    "merge", "split", "rename", "reject",
    "concept_merge", "concept_split", "concept_rename", "concept_reject",
    "theme_merge", "theme_rename", "theme_reject",
)
MODALITIES = ("happened", "announced", "expected", "projection", "view", "pending", "denied")


def root():
    base = os.environ.get("KAIJU_DATA") or os.path.expanduser(os.path.join("~", "kaiju-data"))
    return os.path.join(base, "text")


def _now():
    return _dt.datetime.now(_dt.timezone.utc)


def _ts(v):
    """Accept datetime, date or ISO string; return an aware UTC datetime (or None)."""
    if v is None or v == "":
        return None
    if isinstance(v, _dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=_dt.timezone.utc)
    if isinstance(v, _dt.date):
        return _dt.datetime(v.year, v.month, v.day, tzinfo=_dt.timezone.utc)
    s = str(v).replace("Z", "+00:00")
    d = _dt.datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=_dt.timezone.utc)


_BATCH = []          # stack of open batches: {table: [rows]}


class batch:
    """Buffer every append inside the block and write one part per table at
    the end. Without it, a backfill of a million filings writes a million tiny
    files (found on the first real ingest: 1,680 filings, 1,680 parts)."""

    def __enter__(self):
        _BATCH.append({})
        return self

    def __exit__(self, exc_type, exc, tb):
        pending = _BATCH.pop()
        if exc_type is None:
            for table, rows in pending.items():
                _write_part(table, rows)
        return False


def append(table, rows):
    """Append rows (dicts) to one table as a new Parquet part. Returns the count.

    Unknown columns are an error, missing ones are null: a typo must fail loudly
    rather than vanish into a column nobody reads.
    """
    if table not in TABLES:
        raise ValueError("unknown table %r" % table)
    if not rows:
        return 0
    schema = TABLES[table]
    names = set(schema.names)
    cols = {n: [] for n in schema.names}
    stamp = _now()
    for r in rows:
        if "recorded_at" in names and not r.get("recorded_at"):
            # Every write is stamped: "latest row per id" (re-extraction) needs
            # an order, and two unstamped rows tie arbitrarily.
            r = dict(r, recorded_at=stamp)
        extra = set(r) - names
        if extra:
            raise ValueError("%s: unknown columns %s" % (table, sorted(extra)))
        for f in schema:
            v = r.get(f.name)
            if pa.types.is_timestamp(f.type):
                v = _ts(v)
            elif f.name in ("amounts", "payload", "meta", "addresses", "activity") and v is not None and not isinstance(v, str):
                v = json.dumps(v, sort_keys=True)
            cols[f.name].append(v)
    if _BATCH:
        _BATCH[-1].setdefault(table, []).append(pa.table(cols, schema=schema))
        return len(rows)
    _write_part(table, [pa.table(cols, schema=schema)])
    return len(rows)


def _write_part(table, tables):
    t = pa.concat_tables(tables)
    d = os.path.join(root(), table)
    os.makedirs(d, exist_ok=True)
    name = "%s-%s.parquet" % (_now().strftime("%Y%m%dT%H%M%S%f"), uuid.uuid4().hex[:8])
    # Written under a temp name, then renamed: a reader or a compaction listing
    # *.parquet never sees a half-written part, so several writers can append
    # at once (the backfills do).
    tmp = os.path.join(d, ".%s.tmp" % name)
    pq.write_table(t, tmp)
    os.replace(tmp, os.path.join(d, name))


class writer_lock:
    """An exclusive lock file in the store root. Appends need no lock (each
    writes its own part, atomically); compaction does, since two compactions
    of one table would duplicate rows. Held by the daily capture for its whole
    run and by the backfill around compaction. Blocks until free; re-entrant
    within one process."""

    _depth = 0
    _thread = threading.RLock()     # the file lock is per process; this keeps a second thread out until it is free

    def __enter__(self):
        writer_lock._thread.acquire()
        try:
            if writer_lock._depth == 0:
                from . import filelock
                os.makedirs(root(), exist_ok=True)
                writer_lock._fh = open(os.path.join(root(), ".writer.lock"), "w")
                filelock.lock(writer_lock._fh)
            writer_lock._depth += 1
        except BaseException:
            writer_lock._thread.release()
            raise
        return self

    def __exit__(self, *exc):
        try:
            writer_lock._depth -= 1
            if writer_lock._depth == 0:
                from . import filelock
                filelock.unlock(writer_lock._fh)
                writer_lock._fh.close()
        finally:
            writer_lock._thread.release()
        return False


# ---- readers and the swap -----------------------------------------------------
# A compaction writes one new file, then removes the parts it replaced. A reader that listed the parts before the
# removal and reads them after it fails on a vanished file (it crashed one on 5 December 2026), and a reader that
# lists them between the new file and the removal sees their rows twice (events are not de-duplicated). So every
# connection that reads the store's parts holds a shared lock on <root>/.read.lock for as long as it lives
# (`connect`, `view`), and the swap (the rename and the removals, about a millisecond) takes it exclusively; the
# slow rewrite runs without it. It is not .writer.lock, which the capture holds for its whole run while it reads
# (the reviewer's design review, 6 December 2026). The lock follows the connection object, not a wrapper: a wrapper is
# freed while `view().execute(...).fetchone()` is still fetching. A reader that dies loses its lock with it.

_locks = {}                                     # store root -> [lock file, connections reading it] in this process
_locks_mu = threading.RLock()
_held = weakref.WeakKeyDictionary()             # connection -> its lock's release


def _shared():
    """One shared lock per process and store, counted: this process's own idle connections must not hold off its own
    swap (a job that prunes with a connection still referenced waited out every timeout)."""
    r = os.path.realpath(root())                # one entry per store, whatever path KAIJU_DATA spells it with
    if not os.path.isdir(r):
        return None                             # no parts to protect (and no folder made by a reader)
    from . import filelock
    with _locks_mu:
        e = _locks.get(r)
        if e is None:
            fh = open(os.path.join(r, ".read.lock"), "a+")
            # the turnstile: a swap that is waiting holds .swap.lock, so a new reader waits for it instead of
            # overtaking it (macOS gave a stream of readers the shared lock for ever and the swap timed out)
            with open(os.path.join(r, ".swap.lock"), "a+") as gate:
                filelock.lock(gate, shared=True)
                filelock.lock(fh, shared=True)
            e = _locks[r] = [fh, 0]
        e[1] += 1
    return r


def _unshare(r):
    if r is None:
        return
    with _locks_mu:
        e = _locks.get(r)
        if e is None:
            return
        e[1] -= 1
        if e[1] <= 0:
            e[0].close()                        # closing the file releases the lock
            del _locks[r]


def connect():
    """duckdb.connect() for a reader of the store's parts: the read lock is held until `done(con)`, or until nothing
    refers to the connection any more. Take it BEFORE listing any part."""
    con = duckdb.connect()
    _held[con] = weakref.finalize(con, _unshare, _shared())
    return con


def done(con):
    """Close a connection from `connect` or `view` and release its read lock now."""
    try:
        con.close()
    finally:
        f = _held.pop(con, None)
        if f is not None:
            f()


@contextlib.contextmanager
def read_lock():
    """The read lock for code that reads the parts without a connection of its own."""
    r = _shared()
    try:
        yield
    finally:
        _unshare(r)


@contextlib.contextmanager
def _swap(timeout):
    """The exclusive lock for the instant of a swap, against other processes' readers. Polls rather than blocks, so a
    stream of readers cannot hold it off for ever (Linux grants a new shared lock while an exclusive one waits): after
    `timeout` seconds, TimeoutError, and the caller leaves the parts as they are. This process's own lock, if it has
    one, is upgraded and then given back. Every swap runs under the writer lock, so no other process can take the
    exclusive lock in the moment an upgrade drops the shared one. A thread of this same process in the middle of a
    query is not protected: the processes that compact (capture, backfills) read on one thread, and the server never
    compacts."""
    from . import filelock
    r = os.path.realpath(root())
    with _locks_mu:                             # this process's new readers wait the millisecond of the swap
        e = _locks.get(r)
        if e is None:
            e = _locks[r] = [open(os.path.join(r, ".read.lock"), "a+"), 0]
        # the swap counts as a holder: a connection the collector frees on this thread mid-swap runs `_unshare`
        # here (the lock is re-entrant), and must not close the file and drop the exclusive lock (the reviewer's code review)
        e[1] += 1
        fh = e[0]
        end = time.monotonic() + timeout
        gate = open(os.path.join(r, ".swap.lock"), "a+")
        filelock.lock(gate)                     # readers hold this only for an instant, on their way in
        try:
            while True:
                try:
                    filelock.lock(fh, blocking=False)
                    break
                except filelock.Busy:
                    if time.monotonic() >= end:
                        raise TimeoutError("other processes' readers held the store for %ss" % timeout)
                    time.sleep(0.025)
            yield
        finally:
            gate.close()                        # new readers may come in again
            e[1] -= 1
            if e[1] > 0:
                filelock.lock(fh, shared=True)      # back to this process's readers
            else:
                fh.close()
                del _locks[r]


def _replace_parts(d, tmp, final, parts, timeout, what):
    """Swap a rewritten file in for the parts it replaces, under the exclusive lock; False (and the parts kept) when
    readers did not let go in time."""
    try:
        with _swap(timeout):
            if tmp:                             # None: the parts only go (a prune that empties them)
                os.replace(tmp, final)
            for f in parts:
                os.remove(os.path.join(d, f))
        return True
    except TimeoutError as e:
        if tmp:
            os.remove(tmp)
        print("%s %s: skipped, %s" % (what, os.path.basename(d), e), file=sys.stderr)
        return False


def compact(table, timeout=300.0):
    """Rewrite all parts of one table as a single file (same rows, same order of arrival), under the writer lock
    (re-entrant: the backfills already hold it). Readers keep reading while it rewrites; the swap waits for them, at
    most `timeout` seconds, then leaves the parts (returns their count)."""
    with writer_lock():
        d = os.path.join(root(), table)
        parts = sorted(f for f in os.listdir(d) if f.endswith(".parquet")) if os.path.isdir(d) else []
        if len(parts) < 2:
            return len(parts)
        tmp = os.path.join(d, "_compact.tmp")
        _stream_rewrite(table, [os.path.join(d, f) for f in parts], tmp)
        final = os.path.join(d, "%s-compacted.parquet" % _now().strftime("%Y%m%dT%H%M%S%f"))
        return 1 if _replace_parts(d, tmp, final, parts, timeout, "compact") else len(parts)


_ROWS_PER_GROUP = 250_000


def _stream_rewrite(table, paths, out, keep=None):
    """Copy parts into one file in order, a few batches in memory at a time.
    `keep(batch)` returns a boolean mask. Loading whole tables took gigabytes
    once the US history was filled (2026-11-23: 3.6M documents, 5.7M events a build)."""
    import pyarrow.dataset as pds
    schema = TABLES[table]
    buf, n = [], 0
    with pq.ParquetWriter(out, schema) as w:
        for path in paths:
            for b in pds.dataset(path, schema=schema, format="parquet").to_batches(batch_size=65_536, batch_readahead=2):
                if keep is not None:
                    b = b.filter(keep(b))
                if not b.num_rows:
                    continue
                buf.append(b)
                n += b.num_rows
                if n >= _ROWS_PER_GROUP:
                    w.write_table(pa.Table.from_batches(buf, schema=schema))
                    buf, n = [], 0
        if buf:
            w.write_table(pa.Table.from_batches(buf, schema=schema))


def new_build_id(builder, version):
    return "%s-%s-%s" % (builder, version, uuid.uuid4().hex[:8])


def register_build(bid, builder, version, causal, note="", started_at=None):
    """Make a build visible. A large build calls this LAST: until then no view
    picks it, so a crash halfway never shows a half-written map."""
    append("builds", [{"build_id": bid, "builder": builder, "version": version,
                       "causal": bool(causal), "started_at": started_at or _now(), "note": note}])


def start_build(builder, version, causal, note=""):
    """Register an event/theme build and return its id. `causal` is a promise:
    every assignment used only mentions published earlier."""
    bid = new_build_id(builder, version)
    register_build(bid, builder, version, causal, note)
    return bid


_OVERRIDE_SHAPE = {
    "merge": (("into", str), ("events", list)),
    "split": (("from", str), ("mentions", list)),
    "rename": (("event", str), ("title", str)),
    "concept_merge": (("into", str), ("concepts", list)),
    "concept_split": (("from", str), ("mentions", list)),
    "concept_rename": (("concept", str), ("label", str)),
    "theme_merge": (("into", str), ("themes", list)),
}


def validate_override(kind, payload):
    """Refuse a malformed correction at write time: one bad override would
    otherwise break every later read (bug hunt 2026-11-03, finding 1)."""
    if kind not in OVERRIDE_KINDS:
        raise ValueError("override kind must be one of %s" % (OVERRIDE_KINDS,))
    if not isinstance(payload, dict):
        raise ValueError("override payload must be an object")
    if kind == "reject":
        if not (isinstance(payload.get("event"), str) or isinstance(payload.get("mention"), str)):
            raise ValueError("reject needs 'event' or 'mention'")
        return
    if kind == "concept_reject":
        if not (isinstance(payload.get("concept"), str) or isinstance(payload.get("mention"), str)):
            raise ValueError("concept_reject needs 'concept' or 'mention'")
        return
    if kind == "theme_reject":
        if not (isinstance(payload.get("theme"), str) or isinstance(payload.get("concept"), str)):
            raise ValueError("theme_reject needs 'theme' or 'concept'")
        return
    if kind == "theme_rename":
        if not isinstance(payload.get("theme"), str) or not payload.get("theme"):
            raise ValueError("theme_rename needs a non-empty 'theme'")
        lbl = payload.get("name") or payload.get("label")
        if not isinstance(lbl, str) or not lbl:
            raise ValueError("theme_rename needs a non-empty 'name' or 'label'")
        return
    for key, typ in _OVERRIDE_SHAPE[kind]:
        v = payload.get(key)
        if not isinstance(v, typ) or not v:
            raise ValueError("%s needs a non-empty '%s'" % (kind, key))
    if kind == "merge" and payload["into"] in payload["events"]:
        raise ValueError("merge 'into' must not be one of the merged events")
    if kind == "concept_merge" and payload["into"] in payload["concepts"]:
        raise ValueError("concept_merge 'into' must not be one of the merged concepts")
    if kind == "theme_merge" and payload["into"] in payload["themes"]:
        raise ValueError("theme_merge 'into' must not be one of the merged themes")


def add_override(kind, payload, reason, author="owner"):
    validate_override(kind, payload)
    oid = "O-" + uuid.uuid4().hex[:12]
    append("overrides", [{"override_id": oid, "kind": kind, "payload": payload, "reason": reason,
                          "author": author, "created_at": _now()}])
    return oid


def _glob(table):
    return os.path.join(root(), table, "*.parquet").replace("\\", "/")


def _has(table):
    d = os.path.join(root(), table)
    return os.path.isdir(d) and any(f.endswith(".parquet") for f in os.listdir(d))


DOC_LATEST = ("row_number() OVER (PARTITION BY doc_id ORDER BY recorded_at DESC NULLS LAST, "
              "published_at DESC NULLS LAST, content_hash DESC NULLS LAST) = 1")
MENTION_LATEST = ("row_number() OVER (PARTITION BY mention_id ORDER BY recorded_at DESC NULLS LAST, "
                  "published_at DESC NULLS LAST, extractor_version DESC NULLS LAST, what DESC NULLS LAST) = 1")


def view(as_of=None, with_corrections=False, causal_only=None, build_id=None, events=True, window=None,
         only_events=None, words=None, us_only=False):
    """An in-memory DuckDB connection with resolved views for one moment.

    Views: `docs`, `mentions`, `events`, `members`, `themes`, `theme_members`,
    and `event_view` (events with their visible member count). `as_of=None`
    means today. `causal_only` defaults to True for a past date and False for
    today. `build_id` pins one event build (default: the latest eligible).
    `events=False` leaves `events` and `members` empty, for a caller that only
    reads documents or mentions: loading a build takes gigabytes. `us_only` hides every document outside the alpha's
    US scope (kaiju.scope); the pages and agent tools pass it, the jobs that build the store never do.
    """
    from . import scope
    dcond, mcond = (scope.document_sql(), scope.mention_sql()) if us_only else ("TRUE", "TRUE")
    T = _ts(as_of) or _now()
    if causal_only is None:
        causal_only = as_of is not None
    con = connect()                             # holds the read lock while it lives
    con.execute("SET TimeZone='UTC'")
    for table, schema in TABLES.items():
        if _has(table):
            con.execute("CREATE VIEW raw_%s AS SELECT * FROM read_parquet('%s', union_by_name=true)" % (table, _glob(table)))
        else:
            cols = ", ".join("CAST(NULL AS %s) AS %s" % (_ddl(f.type), f.name) for f in schema)
            con.execute("CREATE VIEW raw_%s AS SELECT %s WHERE FALSE" % (table, cols))
    con.execute("CREATE TEMP TABLE asof_t AS SELECT ?::TIMESTAMPTZ AS t", [T])
    # Re-extraction appends a newer row for the same id (a corrected rule, a new
    # model); the view keeps the latest recorded row per id. That is a METHOD
    # revision, not a source revision, and it is visible in extractor_version.
    # The version is chosen BEFORE the date filter. A later row that corrects
    # `published_at` to a later day replaces the early one at every rewind;
    # filtering first let the wrong early date back in (345 documents and 437
    # mentions on 2026-11-23). Ties on recorded_at break the same way every
    # time, and toward the later publication: late, never early.
    con.execute("""CREATE VIEW docs AS SELECT * FROM (
                       SELECT * FROM raw_documents QUALIFY %s)
                   WHERE published_at <= (SELECT t FROM asof_t) AND %s""" % (DOC_LATEST, dcond))
    con.execute("""CREATE VIEW mentions AS SELECT * FROM (
                       SELECT * FROM raw_mentions QUALIFY %s)
                   WHERE published_at <= (SELECT t FROM asof_t) AND %s""" % (MENTION_LATEST, mcond))
    # Which event build to show.
    eligible = "SELECT build_id, started_at FROM raw_builds WHERE %s" % ("causal" if causal_only else "TRUE")
    if build_id:
        has_m = con.execute("SELECT 1 FROM raw_members WHERE build_id = ? LIMIT 1", [build_id]).fetchone()
        if has_m:
            con.execute("CREATE TEMP TABLE chosen AS SELECT ?::VARCHAR AS build_id", [build_id])
        else:
            con.execute("CREATE TEMP TABLE chosen AS SELECT build_id FROM (%s) WHERE build_id IN "
                        "(SELECT DISTINCT build_id FROM raw_members) ORDER BY started_at DESC LIMIT 1" % eligible)
        has_cm = con.execute("SELECT 1 FROM raw_concept_members WHERE build_id = ? LIMIT 1", [build_id]).fetchone()
        if has_cm:
            con.execute("CREATE TEMP TABLE chosen_concept AS SELECT ?::VARCHAR AS build_id", [build_id])
        else:
            con.execute("CREATE TEMP TABLE chosen_concept AS SELECT build_id FROM (%s) WHERE build_id IN "
                        "(SELECT DISTINCT build_id FROM raw_concept_members) ORDER BY started_at DESC LIMIT 1" % eligible)
        con.execute("CREATE TEMP TABLE chosen_theme AS SELECT ?::VARCHAR AS build_id", [build_id])
    else:
        con.execute("CREATE TEMP TABLE chosen AS SELECT build_id FROM (%s) WHERE build_id IN "
                    "(SELECT DISTINCT build_id FROM raw_members) ORDER BY started_at DESC LIMIT 1" % eligible)
        con.execute("CREATE TEMP TABLE chosen_concept AS SELECT build_id FROM (%s) WHERE build_id IN "
                    "(SELECT DISTINCT build_id FROM raw_concept_members) ORDER BY started_at DESC LIMIT 1" % eligible)
        con.execute("CREATE TEMP TABLE chosen_theme AS SELECT build_id FROM (%s) WHERE build_id IN "
                    "(SELECT DISTINCT build_id FROM raw_themes) ORDER BY started_at DESC LIMIT 1" % eligible)
    ov_filter = "TRUE" if with_corrections else "created_at <= (SELECT t FROM asof_t)"
    overrides = con.execute("SELECT kind, payload FROM raw_overrides WHERE %s ORDER BY created_at" % ov_filter).fetchall()
    narrowed = window is not None or only_events is not None or bool(words)
    if narrowed:
        _narrow(con, window, only_events, words, _override_events(overrides), dcond, mcond)
    con.execute("""CREATE TEMP TABLE m0 AS SELECT mb.event_id, mb.mention_id FROM raw_members mb
                   JOIN %s mn USING (mention_id)
                   WHERE %s mb.build_id IN (SELECT build_id FROM chosen) AND mb.valid_from <= (SELECT t FROM asof_t)"""
                % ("wmentions" if narrowed else "mentions", "" if events else "FALSE AND"))
    con.execute("CREATE TEMP TABLE e0 AS SELECT * FROM raw_events WHERE %s build_id IN (SELECT build_id FROM chosen) %s"
                % ("" if events else "FALSE AND", "AND event_id IN (SELECT event_id FROM w_events)" if narrowed else ""))
    con.execute("""CREATE TEMP TABLE cm0 AS
                   SELECT cm.concept_id, cm.mention_id, cm.build_id, cm.assigned_at, cm.cosine
                   FROM raw_concept_members cm
                   WHERE cm.build_id IN (SELECT build_id FROM chosen_concept)
                     AND cm.assigned_at <= (SELECT t FROM asof_t)""")
    con.execute("""CREATE TEMP TABLE c0 AS
                   SELECT c.concept_id, c.build_id, c.born_at, c.label, c.recorded_at
                   FROM raw_concepts c
                   WHERE c.build_id IN (SELECT build_id FROM chosen_concept)
                     AND c.born_at <= (SELECT t FROM asof_t)""")
    con.execute("""CREATE TEMP TABLE c_snap AS
                   SELECT max(snapshot_as_of) AS s FROM raw_concept_labels
                   WHERE snapshot_as_of <= (SELECT t FROM asof_t)
                     AND build_id IN (SELECT build_id FROM chosen_concept)""")
    con.execute("""CREATE TEMP TABLE cl0 AS
                   SELECT cl.* FROM raw_concept_labels cl
                   WHERE cl.snapshot_as_of = (SELECT s FROM c_snap)
                     AND cl.build_id IN (SELECT build_id FROM chosen_concept)""")
    con.execute("""CREATE TEMP TABLE snap AS SELECT max(snapshot_as_of) AS s FROM raw_themes
                   WHERE snapshot_as_of <= (SELECT t FROM asof_t)
                     AND (NOT EXISTS (SELECT 1 FROM chosen_theme) OR build_id IN (SELECT build_id FROM chosen_theme))""")
    con.execute("""CREATE TEMP TABLE t0 AS SELECT * FROM raw_themes
                   WHERE snapshot_as_of = (SELECT s FROM snap)
                     AND (NOT EXISTS (SELECT 1 FROM chosen_theme) OR build_id IN (SELECT build_id FROM chosen_theme))""")
    con.execute("""CREATE TEMP TABLE tm0 AS SELECT * FROM raw_theme_members
                   WHERE snapshot_as_of = (SELECT s FROM snap)
                     AND (NOT EXISTS (SELECT 1 FROM chosen_theme) OR build_id IN (SELECT build_id FROM chosen_theme))""")
    _apply_overrides(con, overrides)
    con.execute("CREATE VIEW members AS SELECT * FROM m0")
    con.execute("""CREATE VIEW events AS SELECT e.* FROM e0 e
                   WHERE e.event_id IN (SELECT event_id FROM m0)
                      OR e.event_id IN (SELECT parent_event_id FROM e0 c WHERE c.event_id IN (SELECT event_id FROM m0))""")
    con.execute("""CREATE VIEW event_view AS SELECT e.*, (SELECT count(*) FROM m0 WHERE m0.event_id = e.event_id) AS n_mentions
                   FROM events e""")
    con.execute("CREATE VIEW concept_members AS SELECT * FROM cm0 WHERE concept_id IS NOT NULL")
    con.execute("""CREATE VIEW concepts AS SELECT c.* FROM c0 c
                   WHERE c.concept_id IN (SELECT DISTINCT concept_id FROM cm0 WHERE concept_id IS NOT NULL)""")
    con.execute("""CREATE VIEW concept_view AS
                   SELECT c.*, (SELECT count(*) FROM cm0 WHERE cm0.concept_id = c.concept_id) AS n_members
                   FROM concepts c""")
    con.execute("CREATE VIEW concept_labels AS SELECT * FROM cl0 WHERE concept_id IN (SELECT concept_id FROM concepts)")
    con.execute("CREATE VIEW concept_snapshots AS SELECT * FROM concept_labels")
    con.execute("CREATE VIEW themes AS SELECT * FROM t0")
    con.execute("""CREATE VIEW theme_members AS SELECT tm.* FROM tm0 tm
                   WHERE (
                       (tm.concept_id IS NOT NULL AND tm.concept_id IN (SELECT concept_id FROM concepts))
                       OR (tm.event_id IS NOT NULL AND tm.event_id IN (SELECT event_id FROM events))
                       OR (tm.concept_id IS NULL AND tm.event_id IS NULL)
                   )""")
    con.execute("""CREATE VIEW theme_view AS
                   SELECT t.*, (SELECT count(*) FROM theme_members tm WHERE tm.theme_id = t.theme_id) AS n_members
                   FROM themes t""")
    con.execute("CREATE TEMP TABLE meta AS SELECT ? AS as_of, ? AS with_corrections, ? AS causal_only, "
                "COALESCE((SELECT build_id FROM chosen), (SELECT build_id FROM chosen_concept), (SELECT build_id FROM chosen_theme)) AS build_id",
                [T.isoformat(), with_corrections, causal_only])
    return con


def _override_events(overrides):
    """Every event id a correction names: a narrowed view must still hold them."""
    ids = set()
    for _kind, payload in overrides:
        try:
            p = json.loads(payload)
        except (ValueError, TypeError):
            continue
        for k in ("into", "from", "event", "new_event"):
            if isinstance(p.get(k), str):
                ids.add(p[k])
        ids.update(e for e in (p.get("events") or []) if isinstance(e, str))
    return sorted(ids)


def _narrow(con, window, only_events, words, also, dcond="TRUE", mcond="TRUE"):
    """The working sets of a narrowed view: `w_events` (event ids, with their parts and parents) and
    `w_ids` (every mention of those events), with `wmentions` and `wdocs` over them."""
    chosen = "build_id IN (SELECT build_id FROM chosen)"
    if only_events is not None:
        con.execute("CREATE TEMP TABLE w_seed AS SELECT unnest(?::VARCHAR[]) AS event_id", [list(only_events) + also])
    elif window is None:
        hit = " OR ".join(["contains(lower(%s), ?)"] * len(words))
        con.execute("""CREATE TEMP TABLE w_seed AS
                       SELECT event_id FROM raw_events WHERE %s AND (%s)
                       UNION SELECT event_id FROM raw_members WHERE %s AND mention_id IN
                           (SELECT mention_id FROM raw_mentions WHERE %s)
                       UNION SELECT unnest(?::VARCHAR[])"""
                    % (chosen, hit % (("title",) * len(words)), chosen, hit % (("what",) * len(words))),
                    list(words) + list(words) + [also])
    else:
        lo, hi = (None if x is None else _ts(x) for x in window)
        con.execute("""CREATE TEMP TABLE w0 AS SELECT DISTINCT mention_id FROM raw_mentions
                       WHERE (? IS NULL OR published_at >= ?) AND (? IS NULL OR published_at <= ?)""", [lo, lo, hi, hi])
        con.execute("""CREATE TEMP TABLE w_seed AS
                       SELECT DISTINCT event_id FROM raw_members
                       WHERE %s AND mention_id IN (SELECT mention_id FROM w0)
                       UNION SELECT unnest(?::VARCHAR[])""" % chosen, [also])
    # parts of a named event, and the parents of everything kept
    if only_events is not None or also:
        named = "SELECT event_id FROM w_seed" if only_events is not None else "SELECT unnest(?::VARCHAR[])"
        con.execute("INSERT INTO w_seed SELECT event_id FROM raw_events WHERE %s AND parent_event_id IN (%s)"
                    % (chosen, named), [] if only_events is not None else [also])
    con.execute("""CREATE TEMP TABLE w_events AS SELECT event_id FROM w_seed
                   UNION SELECT parent_event_id FROM raw_events
                   WHERE %s AND parent_event_id IS NOT NULL AND event_id IN (SELECT event_id FROM w_seed)""" % chosen)
    con.execute("""CREATE TEMP TABLE w_ids AS SELECT DISTINCT mention_id FROM raw_members
                   WHERE %s AND event_id IN (SELECT event_id FROM w_seed)""" % chosen)
    con.execute("""CREATE TEMP TABLE wmentions AS SELECT * FROM (
                       SELECT * FROM raw_mentions WHERE mention_id IN (SELECT mention_id FROM w_ids) QUALIFY %s)
                   WHERE published_at <= (SELECT t FROM asof_t) AND %s""" % (MENTION_LATEST, mcond))
    con.execute("""CREATE VIEW wdocs AS SELECT * FROM (
                       SELECT * FROM raw_documents WHERE doc_id IN (SELECT doc_id FROM wmentions) QUALIFY %s)
                   WHERE published_at <= (SELECT t FROM asof_t) AND %s""" % (DOC_LATEST, dcond))


def _ddl(t):
    if pa.types.is_timestamp(t):
        return "TIMESTAMPTZ"
    if pa.types.is_boolean(t):
        return "BOOLEAN"
    if pa.types.is_integer(t):
        return "BIGINT"
    if pa.types.is_floating(t):
        return "DOUBLE"
    if pa.types.is_list(t):
        return "VARCHAR[]"
    return "VARCHAR"


def _apply_overrides(con, overrides):
    """Apply the owner's corrections, in the order they were made, to the
    working tables m0 (members) and e0 (events), cm0 (concept_members), c0
    (concepts), and cl0 (concept_labels). A malformed override (written
    before validation existed) is skipped, never fatal."""
    for kind, payload in overrides:
        try:
            p = json.loads(payload)
            validate_override(kind, p)
        except (ValueError, TypeError):
            continue
        if kind == "merge":                 # {"into": E, "events": [E1, E2]}
            into = p["into"]
            if not con.execute("SELECT 1 FROM e0 WHERE event_id = ?", [into]).fetchone():
                # Merging into a NEW id: the target is created from the first
                # merged event (finding 2: it used to vanish).
                con.execute("INSERT INTO e0 SELECT ?, parent_event_id, build_id, title, date_start, date_end, "
                            "event_type, caused_by, recorded_at FROM e0 WHERE event_id = ? LIMIT 1",
                            [into, p["events"][0]])
            for e in p["events"]:
                # A parent merged into its own part must not become the part's
                # parent (finding 4): the part inherits the parent's parent.
                grand = con.execute("SELECT parent_event_id FROM e0 WHERE event_id = ?", [e]).fetchone()
                con.execute("UPDATE e0 SET parent_event_id = ? WHERE event_id = ? AND parent_event_id = ?",
                            [grand[0] if grand else None, into, e])
                con.execute("UPDATE m0 SET event_id = ? WHERE event_id = ?", [into, e])
                con.execute("UPDATE e0 SET parent_event_id = ? WHERE parent_event_id = ? AND event_id <> ?",
                            [into, e, into])
                con.execute("DELETE FROM e0 WHERE event_id = ?", [e])
        elif kind == "split":               # {"from": E, "mentions": [...], "new_event": E', "title": "..."}
            new = p.get("new_event") or ("E-split-" + uuid.uuid4().hex[:8])
            con.execute("UPDATE m0 SET event_id = ? WHERE event_id = ? AND list_contains(?, mention_id)",
                        [new, p["from"], p["mentions"]])
            if not con.execute("SELECT 1 FROM e0 WHERE event_id = ?", [new]).fetchone():
                con.execute("INSERT INTO e0 SELECT ?, parent_event_id, build_id, ?, date_start, date_end, event_type, "
                            "caused_by, recorded_at FROM e0 WHERE event_id = ?", [new, p.get("title") or "split", p["from"]])
        elif kind == "rename":              # {"event": E, "title": "..."}
            con.execute("UPDATE e0 SET title = ? WHERE event_id = ?", [p["title"], p["event"]])
        elif kind == "reject":              # {"event": E} or {"mention": M}
            if p.get("event"):
                # Rejecting an event rejects its parts too (finding 3: a parent
                # has no members of its own, so deleting members did nothing).
                ids = [p["event"]] + [r[0] for r in con.execute(
                    "SELECT event_id FROM e0 WHERE parent_event_id = ?", [p["event"]]).fetchall()]
                con.execute("DELETE FROM m0 WHERE list_contains(?, event_id)", [ids])
                con.execute("DELETE FROM e0 WHERE list_contains(?, event_id)", [ids])
            if p.get("mention"):
                con.execute("DELETE FROM m0 WHERE mention_id = ?", [p["mention"]])
        elif kind == "concept_merge":       # {"into": C, "concepts": [C1, C2]}
            into = p["into"]
            if not con.execute("SELECT 1 FROM c0 WHERE concept_id = ?", [into]).fetchone():
                con.execute("INSERT INTO c0 SELECT ?, build_id, born_at, label, recorded_at FROM c0 WHERE concept_id = ? LIMIT 1",
                            [into, p["concepts"][0]])
            for c in p["concepts"]:
                con.execute("UPDATE cm0 SET concept_id = ? WHERE concept_id = ?", [into, c])
                con.execute("DELETE FROM c0 WHERE concept_id = ?", [c])
                con.execute("DELETE FROM cl0 WHERE concept_id = ?", [c])
        elif kind == "concept_split":       # {"from": C, "mentions": [...], "new_concept": C', "label": "..."}
            new = p.get("new_concept") or ("c:split-" + uuid.uuid4().hex[:8])
            con.execute("UPDATE cm0 SET concept_id = ? WHERE concept_id = ? AND list_contains(?, mention_id)",
                        [new, p["from"], p["mentions"]])
            if not con.execute("SELECT 1 FROM c0 WHERE concept_id = ?", [new]).fetchone():
                con.execute("INSERT INTO c0 SELECT ?, build_id, born_at, ?, recorded_at FROM c0 WHERE concept_id = ?",
                            [new, p.get("label") or "split", p["from"]])
        elif kind == "concept_rename":      # {"concept": C, "label": "..."}
            con.execute("UPDATE c0 SET label = ? WHERE concept_id = ?", [p["label"], p["concept"]])
            con.execute("UPDATE cl0 SET label = ? WHERE concept_id = ?", [p["label"], p["concept"]])
        elif kind == "concept_reject":      # {"concept": C} or {"mention": M}
            if p.get("concept"):
                con.execute("DELETE FROM cm0 WHERE concept_id = ?", [p["concept"]])
                con.execute("DELETE FROM c0 WHERE concept_id = ?", [p["concept"]])
                con.execute("DELETE FROM cl0 WHERE concept_id = ?", [p["concept"]])
            if p.get("mention"):
                con.execute("DELETE FROM cm0 WHERE mention_id = ?", [p["mention"]])
        elif kind == "theme_merge":         # {"into": T, "themes": [T1, T2]}
            into = p["into"]
            if not con.execute("SELECT 1 FROM t0 WHERE theme_id = ?", [into]).fetchone():
                con.execute("CREATE TEMP TABLE _t_into AS SELECT * FROM t0 WHERE theme_id = ? LIMIT 1", [p["themes"][0]])
                con.execute("UPDATE _t_into SET theme_id = ?", [into])
                con.execute("INSERT INTO t0 SELECT * FROM _t_into")
                con.execute("DROP TABLE _t_into")
            for t_id in p["themes"]:
                con.execute("UPDATE tm0 SET theme_id = ? WHERE theme_id = ?", [into, t_id])
                con.execute("DELETE FROM t0 WHERE theme_id = ?", [t_id])
        elif kind == "theme_rename":        # {"theme": T, "name": "..."}
            lbl = p.get("name") or p.get("label")
            con.execute("UPDATE t0 SET name = ? WHERE theme_id = ?", [lbl, p["theme"]])
        elif kind == "theme_reject":        # {"theme": T} or {"concept": C}
            if p.get("theme"):
                con.execute("DELETE FROM tm0 WHERE theme_id = ?", [p["theme"]])
                con.execute("DELETE FROM t0 WHERE theme_id = ?", [p["theme"]])
            if p.get("concept"):
                con.execute("DELETE FROM tm0 WHERE concept_id = ?", [p["concept"]])
                con.execute("DELETE FROM t0 WHERE theme_id NOT IN (SELECT DISTINCT theme_id FROM tm0) AND (seeded IS NULL OR seeded = false)")


def prune_builds(keep=3, timeout=120.0, keep_for=None):
    """Drop the events, members, concepts, and labels of all but the newest
    `keep` builds per builder (`keep_for` = {builder: n} overrides it per builder). Returns the build ids dropped.

    Under the writer lock, as compact; a table whose readers do not let go within `timeout` seconds keeps its rows,
    and then the builds stay registered so the next prune drops them again (returns [] for an unfinished prune).
    Only the files that hold a dropped build's rows are rewritten: the lasting rule build's quarter files
    (eventbuild.update) are never touched, so a prune does not turn them back into one big new file."""
    with writer_lock():
        return _prune_builds(keep, timeout, keep_for or {})


def _prune_builds(keep, timeout, keep_for=None):
    keep_for = keep_for or {}
    con = view(events=False)            # the raw views are all it reads; events=True would load 7M events into RAM
    # one row per build: a lasting build registered again (eventbuild.update) has two rows and is still one build
    builds = con.execute("SELECT builder, build_id, max(started_at) AS s FROM raw_builds GROUP BY 1, 2 "
                         "ORDER BY s DESC").fetchall()
    seen, drop = {}, []
    for builder, bid, _ in builds:
        seen[builder] = seen.get(builder, 0) + 1
        if seen[builder] > keep_for.get(builder, keep):
            drop.append(bid)
    # Rows a crashed build left behind: its id names a known builder but was never registered.
    known = {b[1] for b in builds}
    stems = {b.rsplit("-", 1)[0] for b in known}
    stray = set()
    for table in ("events", "members"):
        for (bid,) in con.execute("SELECT DISTINCT build_id FROM raw_%s WHERE build_id IS NOT NULL" % table).fetchall():
            if bid not in known and bid.rsplit("-", 1)[0] in stems:
                stray.add(bid)
    done(con)
    del con
    gone = set(drop) | stray
    if not gone:
        return []
    import pyarrow.compute as pc
    values = pa.array(sorted(gone))
    whole = True
    for table in ("events", "members", "themes", "theme_members", "concepts", "concept_members", "concept_labels", "builds"):
        d = os.path.join(root(), table)
        if not _has(table):
            continue
        if table == "builds" and not whole:
            # a table above kept the dropped builds' rows: the builds stay registered, so the next prune drops them
            # again from every table (strays are only looked for in events and members; the reviewer's code review)
            print("prune builds: kept, a table above was not pruned", file=sys.stderr)
            return []
        touched, emptied = [], []
        for f in sorted(f for f in os.listdir(d) if f.endswith(".parquet")):
            ids = pq.read_table(os.path.join(d, f), columns=["build_id"]).column("build_id")
            hit = pc.sum(pc.cast(pc.is_in(ids, value_set=values), pa.int64())).as_py() or 0
            if hit == 0:
                continue
            (emptied if hit == len(ids) else touched).append(f)
        if not touched and not emptied:
            continue
        tmp = None
        if touched:
            tmp = os.path.join(d, "_prune.tmp")
            _stream_rewrite(table, [os.path.join(d, f) for f in touched], tmp,
                            keep=lambda b: pc.invert(pc.is_in(b.column("build_id"), value_set=values)))
        whole &= _replace_parts(d, tmp, os.path.join(d, "%s-pruned.parquet" % _now().strftime("%Y%m%dT%H%M%S%f")),
                                touched + emptied, timeout, "prune")
    return sorted(gone, key=lambda b: (b in stray, drop.index(b) if b in drop else 0)) if whole else []


def summary(as_of=None, **kw):
    """Counts at one moment, for health checks and the agent surface."""
    con = view(as_of, **kw)
    out = {k: con.execute("SELECT count(*) FROM %s" % k).fetchone()[0]
           for k in ("docs", "mentions", "events", "members", "themes", "concepts", "concept_members")}
    out.update(dict(zip(("as_of", "with_corrections", "causal_only", "build_id"),
                        con.execute("SELECT * FROM meta").fetchone())))
    return out
