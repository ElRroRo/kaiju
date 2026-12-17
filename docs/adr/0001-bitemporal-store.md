# ADR 0001 - The bitemporal store: schema and engine

- **Status**: accepted
- **Date**: 2026-08-16
- **Settles**: What is the bitemporal store's schema and engine (development ticket)
- **Depends on**: Which scientific Python wheels install on Python 3.14 on this machine (development ticket) (closed - DuckDB 1.5.5 and pyarrow 25.0.1 verified working on Python 3.14.3)

## The three owner decisions this ADR is built on

Taken 2026-08-16. Each was the expensive option; together they are cheaper than
they look, because they share one mechanism.

1. **Full rewind, as an explicit mode.** Rewinding to a past date takes the
   whole application back - home screen ranking, charts, dossiers, nowcasts -
   recomputed from only what was knowable that morning. It is a mode the user
   deliberately enters, and the UI is visibly altered throughout so a rewound
   screen can never be mistaken for a live one.
2. **Silent restatement is itself an event.** When a source quietly rewrites
   published history with no new release and no vintage stamp, Kaiju stores the
   change as a new vintage *and* raises it on the home screen. A statistical
   agency restating fourteen months of history without announcing it is news.
3. **Two baselines, first-print by default.** Surprise is measured against
   first prints - what the world actually saw at the time. Structural work
   (fitted relationships, cointegration, regimes, nowcasts) runs on latest
   revised data. Every tile states which basis produced it.

## The invariant that follows

> **The anomaly scan is a pure function of (store, as_of_date).**

Decision 1 is only implementable if nothing the scan depends on lives outside
the store. No cached z-scores keyed to wall-clock time, no "last seen" state in
the ranker, no model parameters fitted at an unrecorded moment. Anything the
scan reads must be reconstructible for an arbitrary past date, which means it is
either stored bitemporally or derived deterministically from data that is.

This is the single most consequential rule in Kaiju's architecture and it is
cheap to hold now and ruinous to retrofit. Fitted model parameters in particular
must carry the vintage window they were fitted on, or the rewind quietly lies.

## Engine

**DuckDB over Parquet.** Confirmed, not merely presumed: DuckDB 1.5.5 installs
and queries on this machine's Python 3.14.3, and another tool on the same machine already runs DuckDB on
the same interpreter in production.

What else was considered, and why not:

| candidate | rejected because |
|---|---|
| SQLite | row-store; the daily scan reads "the recent tail of everything", a columnar scan pattern SQLite serves badly |
| Postgres / TimescaleDB | a server process to install, run, back up and debug. The owner is not a software person and must never be handed a broken service. Fails the maintenance condition under which the runtime licence was granted |
| bare Parquet + pyarrow | no SQL; every join, as-of lookup and window function hand-rolled. DuckDB reads the same Parquet and adds the query engine for free |
| ArcticDB | drags in a storage backend and a vendor's data model for a dataset that fits in a gigabyte |
| InfluxDB / other TSDBs | server process again, and their data model has no concept of a vintage |

DuckDB reads Parquet natively, so Parquet stays the on-disk format and DuckDB is
only the query engine over it. Nothing is locked inside a proprietary file: if
DuckDB were ever abandoned, the data is still plain Parquet.

## Physical schema

### The central trick: store revisions sparsely

Naive bitemporal storage keeps a full snapshot of a series per vintage, so cost
is `observations x vintages` and a monthly series with twenty years of history
and a monthly vintage cycle explodes to 57,600 rows to hold 240 numbers.

Kaiju stores **only changed points**. A row exists in the revision layer at a
given vintage only where the value differs from what was there before. Cost
becomes `observations + revisions`, which for real macro data is roughly
`observations x 1.1`. This is what keeps the whole global universe under a
gigabyte, and it is what makes decisions 1 and 3 affordable at all.

### Tables

**`obs_rev`** - the revising layer, bitemporal.

| column | type | meaning |
|---|---|---|
| `series_id` | INT32 | internal surrogate key |
| `ref_date` | DATE | the period the number describes |
| `vintage_date` | DATE | when this value became the published truth |
| `value` | DOUBLE | |
| `vintage_kind` | ENUM | `published` / `observed` - see below |
| `ingested_at` | TIMESTAMP | write-order tiebreaker - see below |

`ingested_at` was added during implementation, and it is not cosmetic. Two rows
can legitimately share a `vintage_date`: when a series is promoted from the flat
layer into the revising layer, its migrated history and the restatement that
triggered the promotion are both stamped the same day. Ranking by `vintage_date`
alone leaves that tie to be broken arbitrarily, and the store silently returns
the *superseded* value. Every ranking of vintages therefore orders by
`(vintage_date DESC, ingested_at DESC)`.

`vintage_kind` distinguishes a vintage the *source* stamped (`published` - an
ALFRED-style archive, a dated release) from one *Kaiju* stamped because it
noticed a change (`observed`). The distinction is not cosmetic: an `observed`
vintage means the true publication moment is unknown and lies somewhere between
the previous sync and this one. Anything that reasons about real-time
knowability must respect that uncertainty rather than treating the fetch date as
a publication date.

**`obs_flat`** - series that never revise (prices, FX, exchange settlements).

| column | type |
|---|---|
| `series_id` | INT32 |
| `ref_date` | DATE |
| `value` | DOUBLE |

No vintage column at all. This is roughly 85 percent of the row count and it
pays nothing for a feature it does not use. Which layer a series lives in is a
property recorded in the catalogue, set by its adapter, and it is a one-way
door: a series discovered to revise is migrated into `obs_rev`, never the
reverse.

A view `obs` unions the two with `vintage_date` null for the flat layer, so
consumers that do not care about vintages never have to know.

### Derived tables - rebuilt, never authoritative

**`obs_first`** - the first published value per `(series_id, ref_date)`, i.e.
the row with the minimum `vintage_date`. This is the default anomaly baseline
under decision 3, and the daily scan reads it across every series, so it is
materialised rather than computed.

**`obs_latest`** - the current best value per `(series_id, ref_date)`. Read by
charts, fitted relationships and everything structural.

Both are pure derivations of `obs_rev` + `obs_flat` and can be dropped and
rebuilt at any time. They are a cache, and are treated as one.

### The first-print gap, stated honestly

Wave 1 established that the meso layer has **no vintage archive anywhere**:
QCEW, JOLTS by state and industry, Census CBP, BEA's benchmark input-output
tables. For those series `obs_first` cannot be reconstructed backwards - the
first prints of the past were never archived by anyone and cannot be bought.

Therefore the catalogue carries `first_print_observed_from`, the earliest date
Kaiju itself was watching, and the anomaly engine degrades explicitly rather
than silently:

```
  2.9z  TX private employment, QCEW        +1.4% q/q
        vs own history - LATEST-REVISED basis
        first-print basis unavailable: 3 vintages since 2026-08-16
```

A tile that cannot honour the default basis must say so. Silently substituting
latest-revised for first-print would reintroduce exactly the self-flattery that
the first-print default exists to prevent.

This is also the sharpest argument for running the snapshotter every day: every
day it is not running is a day of first prints that no amount of money can
recover later.

### `restatements` - decision 2's event log

Append-only Parquet, written by the ingest process, read by the UI.

| column | meaning |
|---|---|
| `series_id`, `detected_at` | |
| `n_points_changed`, `ref_date_min`, `ref_date_max` | the span that moved |
| `largest_delta`, `largest_delta_ref_date` | for ranking |
| `release_seen` | did the source publish anything that would explain it |
| `prev_vintage_date`, `new_vintage_date` | for the before/after view |

A restatement row is an anomaly candidate on equal footing with a statistical
one. It enters the same ranking and the same FDR family, and it renders with its
own tile treatment because its "why" is categorical rather than a z-score.

### Metadata: a separate engine role, not a separate technology

The series catalogue, the entity graph and its edges are small, heavily
traversed, and - critically - **transactionally written during research**. Locked
decision 2 says an edge asserted once is permanent and resurfaces unprompted;
that demands a durable write the instant the user asserts it, which append-only
Parquet does not give.

These live in a DuckDB database file, `kaiju_meta.duckdb`, not in Parquet. The
graph is loaded into `networkx` at process start for traversal and written back
through the database.

### Writer ownership - how single-writer DuckDB stays out of the way

DuckDB permits one writer per database file. Kaiju never contends, because the
two processes own disjoint stores:

| store | written by | read by |
|---|---|---|
| `obs_*` Parquet, `restatements` | ingest / snapshotter | both |
| `kaiju_sync.duckdb` (watermarks, ETags, schedule) | ingest only | ingest |
| `kaiju_meta.duckdb` (catalogue, graph, edges, notes) | UI only | both |

The snapshotter therefore runs headless with no dependency on the UI being up -
which is the precondition for starting it long before there is anything to look
at it with.

## Partitioning

The two read patterns genuinely conflict. The daily scan wants "the recent tail
of everything", which favours partitioning by date. The chart view wants "the
full history of one series", which favours partitioning by series.

**Kaiju partitions by neither.** The arithmetic settles it: roughly 300k series
averaging a few hundred observations is on the order of 100M rows, under a
gigabyte in compressed Parquet. DuckDB scans that with column pruning and
row-group statistics fast enough that partitioning for read speed is premature
optimisation on a dataset this size.

So partitioning serves **write isolation** instead: `source=<name>/` at the top
level, so each adapter rewrites only its own files and a failed sync can never
corrupt another source's data. Within a file, rows are sorted by
`(series_id, ref_date)`, which gives row-group min/max statistics that let
DuckDB skip most of the file for *both* access patterns without either being
privileged.

Revisit only when measured, never on suspicion.

## The rewind query

Decision 1 makes this the store's most important operation, so it is a first
class primitive, not a reconstruction.

```sql
-- the world as it was known on :as_of
CREATE OR REPLACE TEMP TABLE world_as_of AS
SELECT series_id, ref_date, value
FROM (
  SELECT series_id, ref_date, value,
         row_number() OVER (PARTITION BY series_id, ref_date
                            ORDER BY vintage_date DESC) AS rn
  FROM obs_rev
  WHERE vintage_date <= :as_of AND ref_date <= :as_of
) WHERE rn = 1
UNION ALL
SELECT series_id, ref_date, value
FROM obs_flat WHERE ref_date <= :as_of;
```

Cost is a scan of the revision layer, which is small precisely because
revisions are stored sparsely. It materialises into a temp table once on
entering rewind mode, and the entire scan then runs against `world_as_of` using
the same code path it uses against live data - which is what the purity
invariant buys.

Two conditions the rewind must respect, or it lies:

- `ref_date <= :as_of` as well as `vintage_date <= :as_of`. A series can carry a
  reference date in the future (forecasts, forward curves); those must not
  leak backwards.
- **Release timing within a day is not modelled.** Kaiju's finest resolution is
  daily (out of scope: intraday). A rewind to date D shows everything published
  on D, including releases that landed after the moment being reasoned about.
  This is a known, bounded overstatement of what was knowable and it is stated
  on the rewind banner rather than hidden.

## Incremental sync mechanics

Per-series state in `kaiju_sync.duckdb`:

| column | purpose |
|---|---|
| `series_id`, `source` | |
| `last_ref_date`, `last_sync_at` | delta call construction |
| `payload_hash` | cheap change prefilter |
| `http_etag`, `http_last_modified` | conditional requests where supported |
| `next_due_at`, `release_calendar_id` | scheduling |
| `consecutive_failures`, `backoff_until` | rate-limit governance |

The sync loop per series:

1. Conditional fetch on ETag / Last-Modified where the source supports it. A
   304 ends the work.
2. Hash the payload. Unchanged hash ends the work. This prefilter is what makes
   diffing every series daily cheap enough to do at all.
3. Diff the fetched points against `obs_latest` for that series.
4. Classify each difference:
   - **appended** beyond `last_ref_date` - ordinary new data
   - **revised** where a release was seen, or the point falls inside the
     source's documented revision window - ordinary revision, new vintage,
     `vintage_kind = published` if the source stamped it
   - **silently restated** - changed with no release and outside the documented
     window. New vintage with `vintage_kind = observed`, a row in
     `restatements`, and an anomaly candidate. This is decision 2.
5. Append changed points only. Update watermarks.

Step 4 requires two registry facts per source that the research tickets are
already collecting: whether it publishes a release calendar, and its documented
revision window. Where a source documents neither, every change outside the
last period is treated as a silent restatement - deliberately noisy in the
direction of telling the user rather than hiding from them.

## Implementation notes

Implemented in `kaiju/store.py`, with keyless Tier 1 adapters in
`kaiju/sources.py` and the runner in `kaiju/snapshot.py`. Three behaviours that
the design implied but only surfaced when built:

1. **Promotion leaves rows behind.** The store is append-only, so a series
   promoted into the revising layer still has its original rows in `obs_flat`.
   They are *superseded, not deleted*, and the rewind must exclude them or every
   promoted observation is returned twice. `world_as_of` filters them out by
   consulting the `revising` flag.
2. **Migrated history is stamped with `first_seen`, not today.** Those values
   were already knowable when the series was first seen; stamping them today
   would make the rewind claim they did not exist yet. They are always
   `observed`, never `published` - the true first-print date is unknown, and
   inventing one would fabricate real-time knowability.
3. **A layer can legitimately be empty.** `read_parquet` raises on an unmatched
   glob, so the rewind composes only over layers that exist rather than assuming
   both do. Early in the store's life, `obs_rev` is empty by definition.

## What this ADR does not settle

- **Scan-result caching.** The purity invariant forbids state outside the store,
  but it does not forbid memoising a scan keyed by `(as_of_date, store_version)`.
  Whether that is needed is a performance question, answerable only once the
  scan exists.
- **Fitted-model parameter storage.** The invariant requires that a fit carry
  the vintage window it was fitted on. Where those parameters physically live -
  and their refit cadence - belongs with the relationship library, still in the
  map's fog.
- **Backfill.** How much history to fetch, and how, without breaching the
  no-bulk-download policy. Still open on the map.
- **Retention.** Every vintage is kept forever under this design. That is
  affordable at a gigabyte and the decision should be revisited only if the
  arithmetic changes, not on principle.
