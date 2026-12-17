"""Rule-built events for structured sources: the causal baseline ().

Before any learned grouper exists, structured sources already say what belongs
together, and saying so by rule is exact:

- **An 8-K is one event** (the announcement), and each item code is one of its
  PARTS (nested events, owner 2026-11-03).
- **An FOMC meeting is one event**: its statement and, three weeks later, its
  minutes are members, each from its own publication time.
- **A Beige Book edition is one event**; each district report is a part.
- **Any other document is its own event** (a Federal Register order).

Every assignment here depends only on facts known when each document was
published (the accession, the meeting date printed on the page, the edition),
so the build is CAUSAL and a rewind may show it. Free-text grouping across
sources (a headline and a statement about the same decision) is the learned
grouper's job, later.

Documents that carry no extracted mentions yet (Fed pages before extraction)
get one document-level mention (`extractor = rule:document`), so membership
is still per mention, as the store requires.

Pure ASCII by project convention.
"""

import json
import datetime as _dt
import os
import sys

from . import textstore

BUILDER, VERSION = "rule-structured", "1"


KIND_EVENT = {"fomc_statement": "policy_rate_decision", "fomc_minutes": "policy_rate_decision",
              "fomc_transcript": "policy_rate_decision", "beige_book": "regional_conditions", "speech": "other",
              "10-K": "periodic_report", "10-K405": "periodic_report", "10-Q": "periodic_report"}


def _doc_mentions(con):
    """Document-level mentions for documents that have none, from any source
    (Fed pages; 10-K/10-Q sections, which carry text but no rule mentions):
    membership is per mention, so a document without one never becomes an
    event (found 2026-11-05: 24,441 10-K/10-Qs invisible to the map)."""
    con.execute("CREATE TEMP TABLE unmentioned AS SELECT DISTINCT doc_id FROM raw_documents "
                "WHERE doc_id NOT IN (SELECT doc_id FROM raw_mentions WHERE doc_id IS NOT NULL)")
    rows = con.execute("""
        SELECT doc_id, source, kind, published_at, title, entity_ids, json_extract_string(meta, '$.company')
        FROM (SELECT * FROM raw_documents WHERE doc_id IN (SELECT doc_id FROM unmentioned) QUALIFY %s)
        WHERE published_at <= (SELECT t FROM asof_t)""" % textstore.DOC_LATEST).fetchall()
    out = []
    for doc_id, source, kind, pub, title, ents, company in rows:
        fed = source == "fed_text"
        ent = "inst:us-fed" if fed else ((list(ents) or [None])[0] if ents is not None else None)
        out.append({"mention_id": doc_id + "#doc", "doc_id": doc_id, "source": source, "published_at": pub,
                    "recorded_at": textstore._now(), "entity_id": ent,
                    "entity_text": "Federal Reserve" if fed else (company or None),
                    "entity_type": "central_bank" if fed else ("company" if company else None),
                    "entity_role": "subject",
                    "what": ("Federal Reserve published: %s" if fed else "%s") % (title or doc_id)[:180],
                    "event_type": KIND_EVENT.get(kind, "other"),
                    "modality": "announced", "evidence": (title or "")[:200], "confidence": "high",
                    "extractor": "rule:document", "extractor_version": "2"})
    return out


class _Out:
    """Event and member rows, written to the store a chunk at a time."""

    CHUNK = 100_000

    def __init__(self, bid):
        self.bid, self.ev, self.mb, self.n_events, self.n_members = bid, [], [], 0, 0

    def event(self, seen, eid, title, date, etype, parent=None):
        """Add an event once. `seen` holds the ids of the group being read (one filing, or one source)."""
        if eid not in seen:
            seen.add(eid)
            self.ev.append({"event_id": eid, "parent_event_id": parent, "build_id": self.bid, "title": title,
                            "date_start": date, "date_end": date, "event_type": etype})
        return eid

    def member(self, eid, mid, pub):
        self.mb.append({"event_id": eid, "mention_id": mid, "build_id": self.bid, "valid_from": pub})

    def flush(self, force=False):
        for name, table in (("ev", "events"), ("mb", "members")):
            rows = getattr(self, name)
            if rows and (force or len(rows) >= self.CHUNK):
                n = textstore.append(table, rows)
                setattr(self, "n_" + table, getattr(self, "n_" + table) + n)
                setattr(self, name, [])


def _rows(con, sql):
    cur = con.execute(sql)
    while True:
        chunk = cur.fetchmany(20_000)
        if not chunk:
            return
        yield from chunk


def build():
    """Write one causal rule build over everything in the store, under the text writer lock. Returns counts."""
    with textstore.writer_lock():         # re-entrant: a caller already holding it (the capture) goes straight in
        return _build()


def _build():
    """Write one causal rule build over everything in the store. Returns counts.

    Documents are read in doc_id order and the rows written as they come, so the
    memory needed does not grow with the history (it was 9 GB at 3.2M documents
    on 2026-11-23). The build is registered last: a run that dies halfway leaves
    rows no view picks, and `prune_builds` removes them."""
    import tempfile
    # spill to disk under the store, never /tmp: /tmp is RAM on this laptop, and 1.1 GB of spill there helped get
    # four background jobs killed for low memory on 2026-12-05
    os.makedirs(textstore.root(), exist_ok=True)                  # an empty store has no text folder yet
    with tempfile.TemporaryDirectory(prefix=".build-events-", dir=textstore.root()) as tmp:
        def connect():
            con = textstore.view(events=False)
            con.execute("SET memory_limit='3GB'")
            con.execute("SET temp_directory='%s'" % tmp)
            return con

        con = connect()
        extra = _doc_mentions(con)
        textstore.done(con)       # and its read lock
        n_extra = len(extra)
        if extra:
            textstore.append("mentions", extra)
        del extra
        con = connect()
        started = textstore._now()
        bid = textstore.new_build_id(BUILDER, VERSION)
        out = _Out(bid)
        _generate(con, out)
        out.flush(force=True)
        textstore.done(con)       # and its read lock
        textstore.register_build(bid, BUILDER, VERSION, causal=True, started_at=started, note=NOTE)
    return {"build_id": bid, "events": out.n_events, "members": out.n_members, "doc_mentions_added": n_extra}


NOTE = "8-K = event, items = parts; FOMC meeting = event; Beige Book edition = event"


def _generate(con, out):
    """Every event and member row of one rule build, handed to `out` in a fixed order (the same rows every time
    for the same store: ids are built from accessions, meeting dates and editions, never counters)."""
    import hashlib as _h
    from .textsources import gdelt as _gd
    con.execute("""CREATE TEMP TABLE dm AS
        SELECT d.doc_id, d.source, d.kind, d.title, d.published_at AS pub, m.mention_id, m.event_type, m.extractor,
               CASE WHEN d.source = 'fed_text' THEN d.meta END AS meta
        FROM docs d JOIN mentions m USING (doc_id)""")

    # 8-Ks: the filing is the event, items are parts.
    doc, seen = None, set()
    for doc_id, title, pub, mid, etype in _rows(con, """
            SELECT doc_id, title, pub, mention_id, event_type FROM dm
            WHERE source = 'sec_8k' AND extractor = 'rule:8k-items' ORDER BY doc_id, mention_id"""):
        if doc_id != doc:
            out.flush()
            doc, seen = doc_id, set()
        day = pub.date().isoformat()
        parent = out.event(seen, "E:" + doc_id, title, day, "corporate_announcement")
        part = out.event(seen, "E:%s:%s" % (doc_id, etype),
                         "%s: %s" % (title.split(" (items")[0], etype.replace("_", " ")), day, etype, parent=parent)
        out.member(part, mid, pub)

    # 8-Ks with no item codes (header-only filings the items rule could not read) carry
    # only the document-level mention; each is its own event, so no stored 8-K is left
    # out of the build (the 2026-11-05 audit found 3,517 such mentions in no member).
    doc, seen = None, set()
    for doc_id, title, pub, mid in _rows(con, """
            SELECT doc_id, title, pub, mention_id FROM dm
            WHERE source = 'sec_8k' AND extractor = 'rule:document'
              AND doc_id NOT IN (SELECT doc_id FROM dm WHERE extractor = 'rule:8k-items')
            ORDER BY doc_id, mention_id"""):
        if doc_id != doc:
            out.flush()
            doc, seen = doc_id, set()
        out.member(out.event(seen, "E:" + doc_id, (title or doc_id)[:200], pub.date().isoformat(),
                             "corporate_announcement"), mid, pub)

    # Fed: FOMC meetings and Beige Book editions.
    seen = set()
    for doc_id, kind, pub, meta, mid in _rows(con, """
            SELECT doc_id, kind, pub, meta, mention_id FROM dm
            WHERE source = 'fed_text' ORDER BY pub, doc_id, mention_id"""):
        meta = json.loads(meta or "{}")
        if kind in ("fomc_statement", "fomc_minutes", "fomc_transcript") and meta.get("key_date"):
            eid = out.event(seen, "E:fomc:" + meta["key_date"], "FOMC meeting %s" % meta["key_date"],
                            meta["key_date"], "policy_rate_decision")
        elif kind == "beige_book" and meta.get("edition"):
            date = "%s-%s" % (meta["edition"][:4], meta["edition"][4:])
            parent = out.event(seen, "E:beigebook:" + meta["edition"], "Beige Book %s" % meta["edition"], date,
                               "regional_conditions")
            eid = out.event(seen, "E:beigebook:%s:%s" % (meta["edition"], meta.get("district")),
                            "Beige Book %s, %s" % (meta["edition"], meta.get("district")), date,
                            "regional_conditions", parent=parent)
        else:
            eid = out.event(seen, "E:" + doc_id, "Fed: " + doc_id, pub.date().isoformat(), "other")
        out.member(eid, mid, pub)
        out.flush()

    # GDELT: syndicated copies of one headline on one day are one event (the key
    # is the headline itself, known at publication, so this stays causal);
    # holdings-churn spam is left out.
    seen = set()
    for doc_id, title, pub, mid, etype in _rows(con, """
            SELECT doc_id, title, pub, mention_id, event_type FROM dm
            WHERE source = 'gdelt' ORDER BY pub, doc_id, mention_id"""):
        if _gd.is_spam(title):
            continue
        key = _h.sha1(_gd.title_key(title).encode()).hexdigest()[:12]
        day = pub.date().isoformat()
        out.member(out.event(seen, "E:gdelt:%s:%s" % (day, key), (title or doc_id)[:200], day, etype or "other"),
                   mid, pub)
        out.flush()

    # Every other source: one document, one event (a Federal Register order).
    # Cross-source merging is the learned grouper's job.
    doc, seen = None, set()
    for doc_id, title, pub, mid, etype in _rows(con, """
            SELECT doc_id, title, pub, mention_id, event_type FROM dm
            WHERE source NOT IN ('sec_8k', 'fed_text', 'gdelt') ORDER BY doc_id, mention_id"""):
        if doc_id != doc:
            out.flush()
            doc, seen = doc_id, set()
        out.member(out.event(seen, "E:" + doc_id, (title or doc_id)[:200], pub.date().isoformat(), etype or "other"),
                   mid, pub)


# ---- the lasting build, one file per quarter (2026-12-10) ----------------------
# `build` writes a whole new copy of every event each night (7.0M events, 5.0M members: 0.9 GB of Parquet), so a
# store synced from the cloud downloaded all of it every night. `update` computes exactly the same rows, but keeps
# ONE build id for good and stores it as one file per calendar quarter, rewriting only the quarters whose rows
# changed: a normal night rewrites the current quarter, about 10 MB. What a reader sees is the same rows as a fresh
# `build` (test_eventbuild_update), except `recorded_at` on an event, which now says when its quarter was last
# rewritten (no reader uses it for rule builds).

PART_SUFFIX = ".parquet"
_DIGEST_KEY = b"kaiju_digest"


def _part_name(bid, quarter):
    return "%s.%s%s" % (bid, quarter, PART_SUFFIX)


def _parse_part(name):
    """(build id, quarter) for a quarter file of a lasting rule build, else None."""
    import re
    m = re.match(r"^(%s-%s-[0-9a-f]{8})\.(\d{4}Q[1-4]|undated)\.parquet$" % (BUILDER, VERSION), name)
    return (m.group(1), m.group(2)) if m else None


_QUARTER = {
    # date_start is text: 'YYYY-MM-DD', or 'YYYY-MM' for a Beige Book edition
    "events": ("CASE WHEN regexp_matches(coalesce(date_start, ''), '^[0-9]{4}-(0[1-9]|1[0-2])') THEN substr(date_start, 1, 4) "
               "|| 'Q' || CAST((CAST(substr(date_start, 6, 2) AS INTEGER) + 2) // 3 AS VARCHAR) ELSE 'undated' END"),
    "members": ("CASE WHEN valid_from IS NULL THEN 'undated' ELSE CAST(year(valid_from) AS VARCHAR) || 'Q' "
                "|| CAST(quarter(valid_from) AS VARCHAR) END"),
}
_ORDER = {"events": ["event_id"], "members": ["event_id", "mention_id"]}


class _Spill(_Out):
    """Rows to two Parquet files on disk instead of the store, for `update` to split by quarter."""

    def __init__(self, bid, tmp):
        import pyarrow.parquet as pq
        super().__init__(bid)
        self.paths = {t: os.path.join(tmp, "%s.parquet" % t) for t in ("events", "members")}
        self.w = {t: pq.ParquetWriter(p, textstore.TABLES[t]) for t, p in self.paths.items()}

    def flush(self, force=False):
        import pyarrow as pa
        for name, table in (("ev", "events"), ("mb", "members")):
            rows = getattr(self, name)
            if rows and (force or len(rows) >= self.CHUNK):
                if table == "members":
                    rows = [dict(r, valid_from=textstore._ts(r["valid_from"])) for r in rows]
                self.w[table].write_table(pa.Table.from_pylist(rows, schema=textstore.TABLES[table]))
                setattr(self, "n_" + table, getattr(self, "n_" + table) + len(rows))
                setattr(self, name, [])

    def close(self):
        for w in self.w.values():
            w.close()


def _digest(t):
    """A digest of a quarter's rows that does not depend on when they were written or how they are chunked:
    the rows as CSV (sorted, recorded_at left out)."""
    import hashlib
    import io
    import pyarrow.csv as pcsv
    if "recorded_at" in t.column_names:
        t = t.drop_columns(["recorded_at"])
    buf = io.BytesIO()
    pcsv.write_csv(t, buf)
    return hashlib.sha256(buf.getvalue()).hexdigest().encode()


def _lasting_build(con):
    """(build id, registered) of the lasting build of this builder version, from the quarter files on disk, or
    (None, False). Files of a build that was never registered are what a first run that died left behind (each file
    is whole: written under a temp name, then renamed); the next run carries on with them."""
    ids = set()
    for table in ("events", "members"):
        d = os.path.join(textstore.root(), table)
        ids |= {p[0] for p in map(_parse_part, os.listdir(d) if os.path.isdir(d) else []) if p}
    if not ids:
        return None, False
    rows = con.execute("SELECT build_id, max(started_at) FROM raw_builds WHERE list_contains(?, build_id) "
                       "GROUP BY 1 ORDER BY 2 DESC", [sorted(ids)]).fetchall()
    return (rows[0][0], True) if rows else (max(ids), False)


def has_lasting_build():
    """True when a registered lasting build of this builder version is on disk (else `update` is due even on a
    night with nothing new: the first run replaces the old nightly copies)."""
    con = textstore.view(events=False)
    try:
        return _lasting_build(con)[1]
    finally:
        textstore.done(con)


def update(timeout=300.0):
    """Bring the lasting rule build up to date with the store, rewriting only the quarters that changed. Same
    rows as `build`; returns its counts plus `parts_written`, `parts_removed` and `new_build`.

    The rows are computed in full every time (about 15 minutes for 7M events), so nothing depends on knowing what
    changed: a corrected document, a re-extracted mention or a late filing all show up as a changed quarter. Under
    the writer lock; the files are swapped in under the read lock's exclusive side, like a compaction, so a reader
    never sees half a night. If readers hold the store past `timeout`, nothing is swapped and the next run retries.
    A new build id (the first run, or a new builder version) is registered only after its files are in place: a
    run that dies before that leaves files no view picks, and `prune_builds` removes them."""
    import tempfile
    import duckdb
    import pyarrow as pa
    import pyarrow.parquet as pq
    os.makedirs(textstore.root(), exist_ok=True)
    with textstore.writer_lock(), tempfile.TemporaryDirectory(prefix=".build-events-", dir=textstore.root()) as tmp:
        def connect():
            con = textstore.view(events=False)
            con.execute("SET memory_limit='3GB'")
            con.execute("SET temp_directory='%s'" % tmp)
            return con

        con = connect()
        extra = _doc_mentions(con)
        textstore.done(con)
        n_extra = len(extra)
        if extra:
            textstore.append("mentions", extra)
        del extra
        con = connect()
        bid, registered = _lasting_build(con)
        new_build = not registered
        if bid is None:
            bid = textstore.new_build_id(BUILDER, VERSION)
        out = _Spill(bid, tmp)
        try:
            _generate(con, out)
            out.flush(force=True)
        finally:
            out.close()
        textstore.done(con)
        now = textstore._now()

        split = duckdb.connect()
        split.execute("SET TimeZone='UTC'")
        split.execute("SET memory_limit='3GB'")
        split.execute("SET temp_directory='%s'" % tmp)
        writes, removes = [], []
        for table in ("events", "members"):
            d = os.path.join(textstore.root(), table)
            os.makedirs(d, exist_ok=True)
            pdir = os.path.join(tmp, "q-" + table)
            split.execute("COPY (SELECT *, %s AS _q FROM read_parquet('%s')) TO '%s' (FORMAT parquet, PARTITION_BY (_q))"
                          % (_QUARTER[table], out.paths[table].replace("'", "''"), pdir.replace("'", "''")))
            fresh = set()
            for sub in sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []:
                q = sub.split("=", 1)[1]
                fresh.add(q)
                files = sorted(os.path.join(pdir, sub, f) for f in os.listdir(os.path.join(pdir, sub)))
                t = pa.concat_tables([pq.read_table(f) for f in files])
                t = t.select(textstore.TABLES[table].names).cast(textstore.TABLES[table])
                t = t.sort_by([(c, "ascending") for c in _ORDER[table]]).combine_chunks()
                digest = _digest(t)
                final = os.path.join(d, _part_name(bid, q))
                if os.path.exists(final):
                    meta = pq.read_schema(final).metadata or {}
                    if meta.get(_DIGEST_KEY) == digest:
                        continue
                if "recorded_at" in t.column_names:
                    t = t.set_column(t.column_names.index("recorded_at"), "recorded_at",
                                     pa.array([now] * t.num_rows, type=textstore.TABLES[table].field("recorded_at").type))
                t = t.replace_schema_metadata({_DIGEST_KEY: digest})
                part = os.path.join(d, ".%s.tmp" % _part_name(bid, q))
                # zstd: a third of the default's size at the same read speed (measured 2026-12-10: 186 MB for all
                # quarters against 667 MB; the date page's window read 1.5 s either way)
                pq.write_table(t, part, compression="zstd")
                writes.append((part, final))
            for f in os.listdir(d):
                p = _parse_part(f)
                if p and p[0] == bid and p[1] not in fresh:
                    removes.append(os.path.join(d, f))
        split.close()
        try:
            with textstore._swap(timeout):
                for part, final in writes:
                    os.replace(part, final)
                for f in removes:
                    os.remove(f)
        except TimeoutError as e:
            for part, _ in writes:
                if os.path.exists(part):
                    os.remove(part)
            print("events update: nothing swapped, %s" % e, file=sys.stderr)
            return {"build_id": bid, "events": out.n_events, "members": out.n_members, "doc_mentions_added": n_extra,
                    "parts_written": 0, "parts_removed": 0, "new_build": new_build, "swapped": False}
        con = textstore.view(events=False)
        newer = con.execute("SELECT max(started_at) FROM raw_builds WHERE build_id <> ? AND build_id IN "
                            "(SELECT DISTINCT build_id FROM raw_members)", [bid]).fetchone()[0]
        ours = con.execute("SELECT max(started_at) FROM raw_builds WHERE build_id = ?", [bid]).fetchone()[0]
        textstore.done(con)
        if new_build or (newer is not None and (ours is None or newer >= ours)):
            # first registration, or another build (a manual `build`, the learned grouper) became the newest:
            # registering again makes this one the build every view shows, as each night's fresh build did. Stamped
            # after the newer one, not at the start of this run, which a build begun meanwhile would outrank
            # (the review: pruning then removed this build's files).
            stamp = textstore._now()
            if newer is not None and stamp <= newer:
                stamp = newer + _dt.timedelta(microseconds=1)
            textstore.register_build(bid, BUILDER, VERSION, causal=True, started_at=stamp, note=NOTE)
    return {"build_id": bid, "events": out.n_events, "members": out.n_members, "doc_mentions_added": n_extra,
            "parts_written": len(writes), "parts_removed": len(removes), "new_build": new_build, "swapped": True}
