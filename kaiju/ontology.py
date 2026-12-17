"""The entity graph. A design decision, implemented.

**Ten node types, each earned by closed work**: country, region, sector, firm,
firm_cohort, commodity, currency, theme, indicator and shock. Two things are deliberately *not*
nodes: `instrument` and `policy_rate` are **series, not entities** - making them
both would give one thing two identities and a permanent synchronisation
problem - and `institution` is a **source attribute** the registry already
holds.

**One edge per relationship, keyed `(source, target, edge_type)`, with layered
provenance.** Three layers, and they are not ranked:

    derived    an input-output coefficient, carrying its basis year
    fitted     a decision-20 response profile, carrying its vintage window
    asserted   the owner's own claim, permanent

**Layers may disagree, and the disagreement is itself a finding** - "the I-O
table says this link is strong, but the fitted profile failed FDR" is worth
surfacing, not resolving. Retraction is **supersede, never delete**.

**Entity IDs are immutable and bitemporal.** A change mints a *successor* plus a
typed succession edge (`acquired_by`, `reclassified_as`). This is forced by
a design decision rather than chosen: mutating an entity in place would let a
rewind show AMD holding Xilinx's 2021 history, which is a world that never
existed. Snapshots were rejected because their cost is O(snapshots x graph)
rather than O(changes) - the same argument as sparse revision storage.

**Series attach many-to-many with a role, and the attachment is itself
bitemporal**, so a series can be reclassified without rewriting history.

Stored in the UI-owned `kaiju_meta.duckdb`, because an asserted edge must be
durable the instant it is made (ADR 0001). Ingest never opens this file.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import re

import duckdb

from .canvas import connect as _meta_connect, run_ddl_once as _run_ddl_once

# `indicator` is a measured macro quantity for one economy - "US prices",
# "Japanese activity" - and is the node a macro transmission is actually
# between. The graph carried country nodes and sector nodes and nothing in
# the middle, so a fitted macro relationship had to be collapsed onto the
# COUNTRY pair to be stored at all, which is how Switzerland came to be joined
# to Antigua and Barbuda by a correlation between two price indices with the
# identity of both series thrown away.
NODE_TYPES = ("country", "region", "sector", "firm", "firm_cohort",
              "commodity", "currency", "theme", "indicator", "shock")

# `transmits_to` is directed and lagged, and that is the whole reason it is not
# `exposed_to`. `exposed_to` carries a symmetric correlation and the comment
# that put it there says so - "a correlation is symmetric and a supply
# relationship is not". A local projection of y_{t+h} on x_t is not symmetric,
# so the direction it establishes is real and gets its own edge type rather
# than being stored twice under a name that disclaims it.
EDGE_TYPES = ("supplies_to", "competes_with", "exposed_to", "acquired_by",
              "reclassified_as", "member_of", "priced_in", "transmits_to",
              "responds_to")

# A design decision added the fourth. `asserted` means one thing and one thing
# only - a person who runs a book staked their name on it, permanently, per
# decision 2 - and that is precisely what an agent cannot mean. Mixing model
# output into it would spend the layer's whole value silently, and a rewind a
# year later would show the owner believing things they never believed.
LAYERS = ("derived", "fitted", "asserted", "suggested")

FAR = _dt.date(9999, 12, 31)


def live_table(con):
    """The live-edges table (`edge_live`) when synced on `con`, else `edge_layer`.

    `edge_layer` keeps every historical and superseded edge intact for rewind.
    `edge_live` is a derived table holding only the `superseded_at IS NULL`
    rows (currently ~8% of `edge_layer`), maintained automatically on every
    edge write and verified when the database opens.
    """
    return getattr(con, "_live_edges", "edge_layer")


def _has_edge_live(con):
    if getattr(con, "_live_edges", None) == "edge_live":
        return True
    try:
        row = con.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_name = 'edge_live' LIMIT 1").fetchone()
        return bool(row)
    except Exception:
        return False


def _edge_layer_sig(con):
    return con.execute(
        "SELECT count(*), count(*) FILTER (WHERE superseded_at IS NULL), "
        "max(created_at), max(superseded_at), "
        "CAST(COALESCE(bit_xor(hash(source_id, target_id, edge_type, layer, value)) "
        "FILTER (WHERE superseded_at IS NULL), 0) AS VARCHAR) "
        "FROM edge_layer").fetchone()


def _ensure_edge_live_tables(con):
    con.execute("""
        CREATE TABLE IF NOT EXISTS edge_live (
            source_id     VARCHAR NOT NULL,
            target_id     VARCHAR NOT NULL,
            edge_type     VARCHAR NOT NULL,
            layer         VARCHAR NOT NULL,
            value         DOUBLE,
            basis         VARCHAR,
            created_at    TIMESTAMP,
            superseded_at TIMESTAMP,
            detail        VARCHAR
        )""")
    con.execute("""
        CREATE TABLE IF NOT EXISTS _edge_live_meta (
            total_rows     BIGINT,
            live_rows      BIGINT,
            max_created    TIMESTAMP,
            max_superseded TIMESTAMP,
            live_hash      VARCHAR
        )""")
    cols = {r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = '_edge_live_meta'").fetchall()}
    if "live_hash" not in cols:
        con.execute("ALTER TABLE _edge_live_meta ADD COLUMN live_hash VARCHAR")


def _sync_edge_live_meta(con):
    sig = _edge_layer_sig(con)
    con.execute("DELETE FROM _edge_live_meta")
    con.execute("INSERT INTO _edge_live_meta VALUES (?,?,?,?,?)", list(sig))


def rebuild_edge_live(con):
    """Rebuild the derived `edge_live` table verbatim from `edge_layer`."""
    _ensure_edge_live_tables(con)
    con.execute("DELETE FROM edge_live")
    con.execute("""
        INSERT INTO edge_live (source_id, target_id, edge_type, layer,
                               value, basis, created_at, superseded_at, detail)
        SELECT source_id, target_id, edge_type, layer,
               value, basis, created_at, superseded_at, detail
        FROM edge_layer
        WHERE superseded_at IS NULL
        ORDER BY source_id, edge_type, target_id""")
    _sync_edge_live_meta(con)


def ensure_edge_live(con):
    """Ensure `edge_live` exists and matches `edge_layer`'s live rows."""
    _ensure_edge_live_tables(con)
    sig = _edge_layer_sig(con)
    cur = con.execute(
        "SELECT total_rows, live_rows, max_created, max_superseded, live_hash "
        "FROM _edge_live_meta LIMIT 1").fetchone()
    if cur != sig:
        rebuild_edge_live(con)


def _init_schema(con):
    con.execute("""
        CREATE TABLE IF NOT EXISTS node (
            node_id    VARCHAR PRIMARY KEY,
            node_type  VARCHAR NOT NULL,
            code       VARCHAR NOT NULL,
            label      VARCHAR,
            valid_from DATE NOT NULL,
            valid_to   DATE NOT NULL,
            created_at TIMESTAMP
        )""")
    con.execute("""
        CREATE TABLE IF NOT EXISTS edge_layer (
            source_id     VARCHAR NOT NULL,
            target_id     VARCHAR NOT NULL,
            edge_type     VARCHAR NOT NULL,
            layer         VARCHAR NOT NULL,
            value         DOUBLE,
            basis         VARCHAR,      -- basis year, vintage window, or owner
            created_at    TIMESTAMP,
            superseded_at TIMESTAMP      -- retraction is supersession
        )""")
    # A fitted layer is not one number. The design's response profile is
    # a whole horizon-by-horizon curve with its bands, its vintage window and
    # its verdict, so `value` carries the headline (the peak) and `detail`
    # carries the object. Collapsing it to a scalar would be reintroducing the
    # very "lag" the decision exists to refuse.
    try:
        con.execute("ALTER TABLE edge_layer ADD COLUMN detail VARCHAR")
    except duckdb.Error:
        pass
    # **Provenance prose, stored once instead of on every edge.** The method
    # note and the provenance block are byte-identical across every edge one
    # estimation run produces - 376 of the 1,108 bytes a fitted edge carried,
    # repeated 71,073 times in one stage. They are interned by content hash
    # and the edge keeps the key.
    #
    # In the STORE, not in the code: a rewind has to resolve what an edge
    # meant when it was written, and a constant in a module that someone edits
    # next year would quietly re-describe old edges.
    con.execute("""
        CREATE TABLE IF NOT EXISTS text_pool (
            key  VARCHAR PRIMARY KEY,
            text VARCHAR NOT NULL
        )""")
    con.execute("""
        CREATE TABLE IF NOT EXISTS series_link (
            series_id  INTEGER NOT NULL,
            node_id    VARCHAR NOT NULL,
            role       VARCHAR NOT NULL,
            valid_from DATE NOT NULL,
            valid_to   DATE NOT NULL
        )""")
    ensure_edge_live(con)


def connect():
    con = _meta_connect()
    try:
        _run_ddl_once(con, "ontology", _init_schema)
        con._live_edges = "edge_live"
    except Exception:
        con.close()
        raise
    return con


def text_key(text):
    """A stable content key. Pure, so it needs no database to compute -
    which is what lets `macro.Writer` intern while it buffers and write the
    pool only when it applies."""
    import hashlib
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def put_texts(con, pool):
    """Store interned texts. `pool` is `{key: text}`; existing keys are kept."""
    if not pool:
        return 0
    import pyarrow as pa
    keys = list(pool)
    con.register("_fresh_texts", pa.table({
        "key": pa.array(keys, pa.string()),
        "text": pa.array([pool[k] for k in keys], pa.string())}))
    try:
        con.execute("""
            INSERT INTO text_pool
            SELECT f.key, f.text FROM (
                SELECT DISTINCT key, text FROM _fresh_texts) f
            WHERE NOT EXISTS (
                SELECT 1 FROM text_pool t WHERE t.key = f.key)""")
    finally:
        con.unregister("_fresh_texts")
    return len(keys)


def texts(con):
    """The whole pool as `{key: text}`. Small - one row per distinct note."""
    return {k: v for k, v in
            con.execute("SELECT key, text FROM text_pool").fetchall()}


def node_id(node_type, code, minted=None):
    """Stable, readable, and immutable once minted."""
    if node_type not in NODE_TYPES:
        raise ValueError("unknown node type %r; the known ones are %s"
                         % (node_type, ", ".join(NODE_TYPES)))
    base = "%s:%s" % (node_type, code)
    return base if not minted else "%s@%s" % (base, minted.isoformat())


def upsert_node(con, node_type, code, label=None, valid_from=None):
    nid = node_id(node_type, code)
    row = con.execute("SELECT node_id FROM node WHERE node_id=?",
                      [nid]).fetchone()
    if row:
        return nid
    con.execute("INSERT INTO node VALUES (?,?,?,?,?,?,now())",
                [nid, node_type, code, label,
                 valid_from or _dt.date(1900, 1, 1), FAR])
    return nid


def succeed(con, old_id, new_type, new_code, edge_type, label=None,
            when=None):
    """Retire an entity into a successor, keeping both and linking them.

    Never mutates the old node. A rewind must still find the world as it was,
    which is the whole reason identity is immutable here.
    """
    if edge_type not in ("acquired_by", "reclassified_as"):
        raise ValueError("succession must be acquired_by or reclassified_as")
    when = when or _dt.date.today()
    new_id = node_id(new_type, new_code, minted=when)
    con.execute("INSERT INTO node VALUES (?,?,?,?,?,?,now())",
                [new_id, new_type, new_code, label, when, FAR])
    con.execute("UPDATE node SET valid_to=? WHERE node_id=?", [when, old_id])
    assert_edge(con, old_id, new_id, edge_type, "asserted", None,
                basis="succession on %s" % when.isoformat(), con_owned=True)
    return new_id


def assert_edge(con, source_id, target_id, edge_type, layer, value,
                basis=None, con_owned=False, detail=None):
    """Add or replace one *layer* of one edge. The other layers are untouched.

    Replacing supersedes rather than deletes, so the graph keeps its own
    history of what it used to believe.
    """
    if edge_type not in EDGE_TYPES:
        raise ValueError("unknown edge type %r" % edge_type)
    if layer not in LAYERS:
        raise ValueError("unknown layer %r; the three are %s"
                         % (layer, ", ".join(LAYERS)))
    ts = con.execute("SELECT now()").fetchone()[0]
    con.execute(
        "UPDATE edge_layer SET superseded_at=? WHERE source_id=? AND "
        "target_id=? AND edge_type=? AND layer=? AND superseded_at IS NULL",
        [ts, source_id, target_id, edge_type, layer])
    # Columns named explicitly: this table gained `detail` after the fact, and
    # a positional INSERT breaks silently the moment a column is added.
    con.execute(
        "INSERT INTO edge_layer (source_id, target_id, edge_type, layer, "
        "value, basis, created_at, superseded_at, detail) "
        "VALUES (?,?,?,?,?,?,?,NULL,?)",
        [source_id, target_id, edge_type, layer, value, basis, ts, detail])
    if _has_edge_live(con):
        con.execute(
            "DELETE FROM edge_live WHERE source_id=? AND target_id=? "
            "AND edge_type=? AND layer=?",
            [source_id, target_id, edge_type, layer])
        con.execute(
            "INSERT INTO edge_live (source_id, target_id, edge_type, layer, "
            "value, basis, created_at, superseded_at, detail) "
            "VALUES (?,?,?,?,?,?,?,NULL,?)",
            [source_id, target_id, edge_type, layer, value, basis, ts, detail])
        _sync_edge_live_meta(con)


def upsert_nodes(con, rows):
    """`upsert_node` for many. `rows` is `(node_type, code, label)`.

    Create-once, like the single version: a node already present keeps the
    label it was minted with, so this cannot quietly rewrite an entity.
    """
    import pyarrow as pa

    if not rows:
        return 0
    keyed = {}
    for node_type, code, label in rows:
        keyed[node_id(node_type, code)] = (node_type, code, label)
    ids = list(keyed)
    fresh = pa.table({
        "node_id": pa.array(ids, pa.string()),
        "node_type": pa.array([keyed[i][0] for i in ids], pa.string()),
        "code": pa.array([keyed[i][1] for i in ids], pa.string()),
        "label": pa.array([keyed[i][2] for i in ids], pa.string()),
    })
    con.register("_fresh_nodes", fresh)
    try:
        con.execute("""
            INSERT INTO node
            SELECT f.node_id, f.node_type, f.code, f.label, ?, ?, now()
            FROM _fresh_nodes f
            WHERE NOT EXISTS (SELECT 1 FROM node n WHERE n.node_id = f.node_id)
            """, [_dt.date(1900, 1, 1), FAR])
    finally:
        con.unregister("_fresh_nodes")
    return len(ids)


def link_many(con, rows):
    """`link_series` for many. `rows` is `(series_id, node_id, role)`."""
    import pyarrow as pa

    if not rows:
        return 0
    keyed = {(int(a), b, c): None for a, b, c in rows}
    keys = list(keyed)
    fresh = pa.table({
        "series_id": pa.array([k[0] for k in keys], pa.int32()),
        "node_id": pa.array([k[1] for k in keys], pa.string()),
        "role": pa.array([k[2] for k in keys], pa.string()),
    })
    con.register("_fresh_links", fresh)
    try:
        con.execute("""
            DELETE FROM series_link WHERE EXISTS (
                SELECT 1 FROM _fresh_links f
                WHERE f.series_id = series_link.series_id
                  AND f.node_id = series_link.node_id
                  AND f.role = series_link.role)""")
        con.execute("""
            INSERT INTO series_link
            SELECT series_id, node_id, role, ?, ? FROM _fresh_links""",
            [_dt.date(1900, 1, 1), FAR])
    finally:
        con.unregister("_fresh_links")
    return len(keys)


def assert_edges(con, rows):
    """`assert_edge` for many at once, with the same meaning and 3 statements.

    **The estimation stopped being the expensive part.** Once the regressions
    ran on twelve cores the shock stage still took 944 seconds, of which about
    920 were this: `assert_edge` issues an UPDATE and an INSERT per edge, so
    71,073 edges is 142,146 single-row statements against a columnar database
    that is built for the opposite. DuckDB plans each one.

    Batched it is: register the new rows once, supersede everything they
    replace in one UPDATE, insert them in one INSERT.

    `rows` is `(source_id, target_id, edge_type, layer, value, basis, detail)`.

    **Duplicates keep the LAST**, because that is what calling `assert_edge`
    twice on one key did - the second call superseded the first's insert. A
    batch that inserted both would leave two live layers on one edge, which
    every reader treats as a contradiction.
    """
    import pyarrow as pa

    if not rows:
        return 0
    keyed = {}
    for row in rows:
        if row[2] not in EDGE_TYPES:
            raise ValueError("unknown edge type %r" % (row[2],))
        if row[3] not in LAYERS:
            raise ValueError("unknown layer %r; the three are %s"
                             % (row[3], ", ".join(LAYERS)))
        keyed[(row[0], row[1], row[2], row[3])] = row
    final = list(keyed.values())

    fresh = pa.table({
        "source_id": pa.array([r[0] for r in final], pa.string()),
        "target_id": pa.array([r[1] for r in final], pa.string()),
        "edge_type": pa.array([r[2] for r in final], pa.string()),
        "layer": pa.array([r[3] for r in final], pa.string()),
        "value": pa.array([None if r[4] is None else float(r[4])
                           for r in final], pa.float64()),
        "basis": pa.array([r[5] for r in final], pa.string()),
        "detail": pa.array([r[6] for r in final], pa.string()),
    })
    con.register("_fresh_edges", fresh)
    try:
        ts = con.execute("SELECT now()").fetchone()[0]
        con.execute("""
            UPDATE edge_layer SET superseded_at = ?
            WHERE superseded_at IS NULL AND EXISTS (
                SELECT 1 FROM _fresh_edges f
                WHERE f.source_id = edge_layer.source_id
                  AND f.target_id = edge_layer.target_id
                  AND f.edge_type = edge_layer.edge_type
                  AND f.layer = edge_layer.layer)""", [ts])
        con.execute("""
            INSERT INTO edge_layer (source_id, target_id, edge_type, layer,
                                    value, basis, created_at, superseded_at,
                                    detail)
            SELECT source_id, target_id, edge_type, layer, value, basis,
                   ?, NULL, detail
            FROM _fresh_edges""", [ts])
        if _has_edge_live(con):
            con.execute("""
                DELETE FROM edge_live
                WHERE EXISTS (
                    SELECT 1 FROM _fresh_edges f
                    WHERE f.source_id = edge_live.source_id
                      AND f.target_id = edge_live.target_id
                      AND f.edge_type = edge_live.edge_type
                      AND f.layer = edge_live.layer)""")
            con.execute("""
                INSERT INTO edge_live (source_id, target_id, edge_type, layer,
                                       value, basis, created_at, superseded_at,
                                       detail)
                SELECT source_id, target_id, edge_type, layer, value, basis,
                       ?, NULL, detail
                FROM _fresh_edges""", [ts])
            _sync_edge_live_meta(con)
    finally:
        con.unregister("_fresh_edges")
    return len(final)


def link_series(con, series_id, node_id_, role, valid_from=None):
    con.execute(
        "DELETE FROM series_link WHERE series_id=? AND node_id=? AND role=?",
        [int(series_id), node_id_, role])
    con.execute("INSERT INTO series_link VALUES (?,?,?,?,?)",
                [int(series_id), node_id_, role,
                 valid_from or _dt.date(1900, 1, 1), FAR])


def close_links(con, series_id, roles, keep, when=None):
    """Retire attachments this series no longer has, without deleting them.

    A design decision makes an attachment bitemporal so a reclassification adds a row
    rather than rewriting one - but nothing was ever closing the old row, so a
    re-linked series ended up attached to **both** sectors at once, equally
    live. German food manufacturing sat on `DE.C10` and `DE.C10-12` together
    after the I-O table moved to a coarser industry, and a graph that says a
    series measures two sectors is not more careful than one that says it
    measures one: it is wrong, twice.

    Closing rather than deleting keeps the rewind honest - the old attachment
    was true on the day it was made, and a rewound screen should find it.
    """
    when = when or _dt.date.today()
    if not roles:
        return 0
    args = [when, int(series_id)]
    sql = ("UPDATE series_link SET valid_to = ? WHERE series_id = ? "
           "AND valid_to = ? AND role IN (%s)"
           % ", ".join("?" for _ in roles))
    args.append(FAR)
    args.extend(roles)
    if keep:
        sql += " AND node_id NOT IN (%s)" % ", ".join("?" for _ in keep)
        args.extend(keep)
    before = con.execute(
        "SELECT count(*) FROM series_link WHERE series_id = ? AND valid_to = ?",
        [int(series_id), FAR]).fetchone()[0]
    con.execute(sql, args)
    after = con.execute(
        "SELECT count(*) FROM series_link WHERE series_id = ? AND valid_to = ?",
        [int(series_id), FAR]).fetchone()[0]
    return before - after


def nodes_for_series(con, series_id, as_of=None):
    """The entities a series is attached to, as the attachment stood on a date.

    Filtered on validity rather than taking every row: a series whose sector
    was reclassified keeps the old attachment for the rewind, and returning
    both would put one series on two sector pages at once.
    """
    as_of = as_of or _dt.date.today()
    rows = con.execute(
        "SELECT n.node_id, n.node_type, n.code, n.label, l.role "
        "FROM series_link l JOIN node n USING (node_id) "
        "WHERE l.series_id = ? AND l.valid_from <= ? AND l.valid_to > ?",
        [int(series_id), as_of, as_of]).fetchall()
    return [{"node_id": r[0], "node_type": r[1], "code": r[2], "label": r[3],
             "role": r[4]} for r in rows]


def edges_from(con, node_id_, edge_type="supplies_to", limit=12):
    """Live layers of every edge leaving this node, strongest first.

    Layers are returned side by side rather than collapsed into a number,
    because **a disagreement between them is a finding**, and a single figure
    would hide exactly the case worth seeing.
    """
    tbl = live_table(con)
    rows = con.execute("""
        SELECT e.target_id, e.edge_type, e.layer, e.value, e.basis,
               n.label, n.code, e.detail
        FROM %s e LEFT JOIN node n ON n.node_id = e.target_id
        WHERE e.source_id = ? AND e.edge_type = ? AND e.superseded_at IS NULL
        ORDER BY e.value DESC NULLS LAST""" % tbl,
        [node_id_, edge_type]).fetchall()
    by_target = {}
    for tgt, etype, layer, value, basis, label, code, detail in rows:
        d = by_target.setdefault(tgt, {"target_id": tgt, "edge_type": etype,
                                       "label": label, "code": code,
                                       "layers": {}})
        entry = {"value": value, "basis": basis}
        if detail:
            try:
                entry["detail"] = json.loads(detail)
            except ValueError:
                entry["detail"] = None
        d["layers"][layer] = entry
    # The owner's own claims lead. An asserted edge usually carries no
    # coefficient, so sorting on the derived value alone buried it beneath
    # every negligible computed edge - which is the opposite of the design's
    # "resurfaces unprompted".
    # ...and an edge that exists ONLY because an agent suggested it sorts last,
    # by design. The owner's claims lead, sourced structure follows, and
    # a model's guess never displaces either.
    def _key(d):
        only_suggested = set(d["layers"]) == {"suggested"}
        return (0 if "asserted" in d["layers"] else 1,
                1 if only_suggested else 0,
                -(d["layers"].get("derived", {}).get("value") or 0))
    out = sorted(by_target.values(), key=_key)
    for d in out:
        d["disagreement"] = _disagreement(d["layers"])
    return out[:limit]


def assert_owner_edge(con, source_id, target_id, edge_type, note=None,
                      strength=None, when=None):
    """Record the owner's own claim about a link. A design decision's third layer.

    Permanent by design, which is the point: an asserted edge outlives the
    session that made it and shows up every time either end is opened, without
    anyone having to remember it. Asserting the same edge again replaces the
    note and supersedes the previous claim rather than duplicating it.
    """
    if source_id == target_id:
        raise ValueError("an entity cannot be asserted to supply itself")
    for nid in (source_id, target_id):
        if not con.execute("SELECT 1 FROM node WHERE node_id = ?",
                           [nid]).fetchone():
            raise ValueError("no such entity: %s" % nid)
    when = when or _dt.date.today()
    basis = "asserted by the owner on %s" % when.isoformat()
    assert_edge(con, source_id, target_id, edge_type, "asserted",
                strength, basis=basis,
                detail=json.dumps({"note": note or "",
                                   "asserted_on": when.isoformat()}))
    return {"source_id": source_id, "target_id": target_id,
            "edge_type": edge_type, "basis": basis, "note": note}


def suggest_edge(con, source_id, target_id, edge_type, author, note=None,
                 strength=None, when=None):
    """Record an *agent's* claim about a link. The design's fourth layer.

    Deliberately not `assert_owner_edge` with a different string in it. The
    separation is the decision: `asserted` carries the owner's name and is
    permanent, and the design's disagreement finding reads "the input-output
    table says strong, but *you* said weak" - the same sentence with a language
    model in it is not the same evidence.

    Direct rather than queued, by design: this layer already *is*
    quarantine. Like every edge, a suggestion is later superseded, never
    deleted, so the record keeps who suggested what and when.
    """
    if source_id == target_id:
        raise ValueError("an entity cannot be suggested to supply itself")
    for nid in (source_id, target_id):
        if not con.execute("SELECT 1 FROM node WHERE node_id = ?",
                           [nid]).fetchone():
            raise ValueError("no such entity: %s" % nid)
    when = when or _dt.date.today()
    basis = "suggested by %s on %s" % (author, when.isoformat())
    assert_edge(con, source_id, target_id, edge_type, "suggested",
                strength, basis=basis,
                detail=json.dumps({"note": note or "", "author": author,
                                   "suggested_on": when.isoformat()}))
    return {"source_id": source_id, "target_id": target_id,
            "edge_type": edge_type, "layer": "suggested", "basis": basis,
            "note": note, "author": author,
            "note_on_ranking": "walked by propagate, marked, and ranked below "
                               "every fully-sourced route"}


def promote_suggested(con, source_id, target_id, edge_type, when=None):
    """Turn an agent's suggestion into the owner's own claim.

    A human act by design, which is why the MCP surface can only *queue*
    it. The suggestion is superseded rather than deleted, so the record still
    shows that an agent got there first and on what date.
    """
    row = con.execute(
        "SELECT value, detail FROM edge_layer WHERE source_id=? AND "
        "target_id=? AND edge_type=? AND layer='suggested' "
        "AND superseded_at IS NULL", [source_id, target_id, edge_type]
    ).fetchone()
    if not row:
        raise ValueError("no live suggested edge to promote")
    value, detail = row
    try:
        d = json.loads(detail) if detail else {}
    except ValueError:
        d = {}
    con.execute(
        "UPDATE edge_layer SET superseded_at=now() WHERE source_id=? AND "
        "target_id=? AND edge_type=? AND layer='suggested' "
        "AND superseded_at IS NULL", [source_id, target_id, edge_type])
    if _has_edge_live(con):
        con.execute(
            "DELETE FROM edge_live WHERE source_id=? AND target_id=? "
            "AND edge_type=? AND layer='suggested'",
            [source_id, target_id, edge_type])
        _sync_edge_live_meta(con)
    note = d.get("note") or ""
    who = d.get("author") or "an agent"
    promoted_note = ("%s (promoted from a suggestion by %s)"
                     % (note, who)).strip()
    return assert_owner_edge(con, source_id, target_id, edge_type,
                             note=promoted_note, strength=value, when=when)


def suggested_edges(con, limit=200, include_superseded=False):
    """Every live agent suggestion, newest first."""
    tbl = "edge_layer" if include_superseded else live_table(con)
    where = "" if include_superseded else " AND e.superseded_at IS NULL"
    rows = con.execute("""
        SELECT e.source_id, e.target_id, e.edge_type, e.value, e.basis,
               e.detail, e.created_at, e.superseded_at,
               sn.code, sn.label, tn.code, tn.label
        FROM %s e
        LEFT JOIN node sn ON sn.node_id = e.source_id
        LEFT JOIN node tn ON tn.node_id = e.target_id
        WHERE e.layer = 'suggested'%s
        ORDER BY e.created_at DESC LIMIT ?""" % (tbl, where), [int(limit)]).fetchall()
    out = []
    for (src, tgt, etype, val, basis, detail, made, gone,
         scode, slabel, tcode, tlabel) in rows:
        try:
            d = json.loads(detail) if detail else {}
        except ValueError:
            d = {}
        out.append({"source_id": src, "target_id": tgt, "edge_type": etype,
                    "strength": val, "basis": basis, "note": d.get("note"),
                    "author": d.get("author"),
                    "source_code": scode, "source_label": slabel,
                    "target_code": tcode, "target_label": tlabel,
                    "suggested_at": made.isoformat() if made else None,
                    "superseded_at": gone.isoformat() if gone else None})
    return out


def retract(con, source_id, target_id, edge_type):
    """Withdraw an assertion. **Supersede, never delete** - a design decision.

    A withdrawn claim stays visible under rewind, because the owner did believe
    it on the day they said so, and a graph that quietly forgets that cannot be
    audited against the reasoning it supported.
    """
    n = con.execute(
        "SELECT count(*) FROM edge_layer WHERE source_id=? AND target_id=? "
        "AND edge_type=? AND layer='asserted' AND superseded_at IS NULL",
        [source_id, target_id, edge_type]).fetchone()[0]
    con.execute(
        "UPDATE edge_layer SET superseded_at=now() WHERE source_id=? AND "
        "target_id=? AND edge_type=? AND layer='asserted' "
        "AND superseded_at IS NULL",
        [source_id, target_id, edge_type])
    if _has_edge_live(con):
        con.execute(
            "DELETE FROM edge_live WHERE source_id=? AND target_id=? "
            "AND edge_type=? AND layer='asserted'",
            [source_id, target_id, edge_type])
        _sync_edge_live_meta(con)
    return n


def asserted_edges(con, limit=200, include_retracted=False):
    """Every claim the owner has made, newest first."""
    tbl = "edge_layer" if include_retracted else live_table(con)
    where = "" if include_retracted else " AND e.superseded_at IS NULL"
    rows = con.execute("""
        SELECT e.source_id, e.target_id, e.edge_type, e.value, e.basis,
               e.detail, e.created_at, e.superseded_at,
               sn.code, sn.label, tn.code, tn.label
        FROM %s e
        LEFT JOIN node sn ON sn.node_id = e.source_id
        LEFT JOIN node tn ON tn.node_id = e.target_id
        WHERE e.layer = 'asserted' AND e.edge_type <> 'member_of'%s
        ORDER BY e.created_at DESC LIMIT ?""" % (tbl, where), [int(limit)]).fetchall()
    out = []
    for (src, tgt, etype, val, basis, detail, made, gone,
         scode, slabel, tcode, tlabel) in rows:
        try:
            d = json.loads(detail) if detail else {}
        except ValueError:
            d = {}
        out.append({"source_id": src, "target_id": tgt, "edge_type": etype,
                    "strength": val, "basis": basis, "note": d.get("note"),
                    "source_code": scode, "source_label": slabel,
                    "target_code": tcode, "target_label": tlabel,
                    "asserted_at": made.isoformat() if made else None,
                    "retracted_at": gone.isoformat() if gone else None})
    return out


def _disagreement(layers):
    """State when the layers do not tell the same story.

    A design decision calls this a finding in its own right - "the I-O table says
    strong, the fitted profile failed FDR" is information, not an error to be
    reconciled away. The owner's own claim is a third opinion in that argument,
    and the cases where it stands alone or is contradicted are the ones worth
    saying out loud.
    """
    d = layers.get("derived", {}).get("value")
    f = layers.get("fitted", {}).get("value")
    # a coefficient is never quoted without the year of the table it comes from
    basis = layers.get("derived", {}).get("basis")
    year = re.search(r"(19|20)\d\d", str(basis or ""))
    aij = "a_ij %%.4f%s" % (", %s table" % year.group(0) if year else "")
    a = "asserted" in layers
    s = "suggested" in layers
    if a and d is None:
        return ("you asserted this link; the input-output table carries no "
                "path for it")
    if a and d is not None and d < 0.01:
        return ("you asserted this link, but the input-output table makes it "
                "negligible (" + aij % d + ")")
    # A design decision's layer joins the argument, and it joins it *weakly*. The
    # wording never says "you", because the whole point of the fourth layer is
    # that the owner did not say this.
    if s and d is None and f is None:
        return ("an agent suggests this link; the input-output table carries "
                "no path for it and no response profile was fitted")
    if s and d is not None and d < 0.01:
        return ("an agent suggests this link, but the input-output table "
                "makes it negligible (" + aij % d + ")")
    if s and f is not None and f:
        return ("an agent suggests this link and a measured response does "
                "survive testing, which is corroboration rather than proof")
    if d is None or f is None:
        return None
    if d >= 0.05 and (f is None or f == 0):
        return ("structurally important but no measured response survived "
                "testing")
    if d < 0.01 and f:
        return "measured response without a structural path to explain it"
    return None


def reach_bucket(coefficient):
    """A design decision, as amended: a sourced coefficient and a *qualitative*
    reach bucket - never an invented numeric lag."""
    if coefficient is None:
        return "unknown"
    if coefficient >= 0.10:
        return "dominant input"
    if coefficient >= 0.03:
        return "material"
    if coefficient >= 0.01:
        return "minor"
    return "negligible"

def search(con, q, node_types=None, limit=40):
    """Find entities by code or label, so the graph is navigable, not only
    joinable.

    The catalogue already answers "which series mention this"; this answers
    "which *things* does Kaiju know about", which is the question that leads
    somewhere - an entity has edges, and a series does not.
    """
    q = (q or "").strip().lower()
    if not q:
        return []
    sql = ["SELECT node_id, node_type, code, label, valid_to FROM node "
           "WHERE (lower(code) LIKE ? OR lower(coalesce(label, '')) LIKE ?)"]
    args = ["%" + q + "%", "%" + q + "%"]
    if node_types:
        sql.append("AND node_type IN (%s)"
                   % ", ".join("?" for _ in node_types))
        args.extend(node_types)
    sql.append("ORDER BY node_type, code LIMIT ?")
    args.append(int(limit))
    rows = con.execute(" ".join(sql), args).fetchall()

    tbl = live_table(con)
    out = []
    for node_id, node_type, code, label, valid_to in rows:
        counts = con.execute(
            "SELECT count(*) FROM %s WHERE (source_id = ? OR "
            "target_id = ?) AND superseded_at IS NULL" % tbl, [node_id, node_id]
        ).fetchone()[0]
        series = con.execute(
            "SELECT count(*) FROM series_link WHERE node_id = ? "
            "AND valid_to > current_date",
            [node_id]).fetchone()[0]
        out.append({
            "node_id": node_id, "node_type": node_type, "code": code,
            "label": label,
            "edges": int(counts), "series": int(series),
            # A superseded entity is still findable, because a rewind must be
            # able to land on it - but it says so.
            "retired": bool(valid_to and valid_to < FAR),
        })
    return out


def neighbourhood(con, node_id_, limit=25, series_limit=50):
    """Everything one hop from an entity, in both directions.

    **`limit` used to apply to the edges and to nothing else.** Opening
    `country:USA` returned 347 KB across 21,240 lines - fifteen edges and an
    unpaginated list of 5,267 series - which is past the agent surface's
    response cap, so the tool could not be read at all by the client it exists
    for. The series list is now capped and says how many it did not show.

    **And the fifteen edges were the fifteen least useful ones.** The order was
    `e.value DESC`, and a `member_of` containment edge carries the value 1.0
    while an input-output coefficient is a share of an input bill and carries
    0.04. So containment sorted above every real coefficient, and the
    neighbourhood of the United States was fifteen states in alphabetical
    order, with the macro and supply-chain edges below the cut and invisible.

    Edges are now ordered by what they tell a reader: the owner's own assertion
    first, then a measured fit, then a sourced coefficient, with containment
    last because "Colorado is part of the United States" is true, constant, and
    never the answer to a question anybody asked the graph.
    """
    tbl = live_table(con)
    rows = con.execute("""
        SELECT e.source_id, e.target_id, e.edge_type, e.layer, e.value,
               e.basis, sn.label, tn.label
        FROM %s e
        LEFT JOIN node sn ON sn.node_id = e.source_id
        LEFT JOIN node tn ON tn.node_id = e.target_id
        WHERE (e.source_id = ? OR e.target_id = ?)
          AND e.superseded_at IS NULL
        ORDER BY
          CASE e.layer WHEN 'asserted' THEN 0 WHEN 'fitted' THEN 1
                       WHEN 'derived' THEN 2 ELSE 3 END,
          CASE e.edge_type WHEN 'member_of' THEN 1 ELSE 0 END,
          abs(e.value) DESC NULLS LAST
        LIMIT ?""" % tbl,
        [node_id_, node_id_, int(limit)]).fetchall()
    node = con.execute(
        "SELECT node_id, node_type, code, label FROM node WHERE node_id = ?",
        [node_id_]).fetchone()
    total_edges = con.execute(
        "SELECT count(*) FROM %s WHERE (source_id = ? OR target_id = ?)"
        " AND superseded_at IS NULL" % tbl, [node_id_, node_id_]).fetchone()[0]
    edges = []
    for src, tgt, etype, layer, value, basis, slab, tlab in rows:
        other = tgt if src == node_id_ else src
        edges.append({
            "direction": "out" if src == node_id_ else "in",
            "other_id": other,
            "other_label": (tlab if src == node_id_ else slab),
            "edge_type": etype, "layer": layer, "value": value,
            "basis": basis,
        })
    n_series = con.execute(
        "SELECT count(*) FROM series_link WHERE node_id = ? "
        "AND valid_to > current_date",
        [node_id_]).fetchone()[0]
    series = [{"series_id": r[0], "role": r[1]} for r in con.execute(
        "SELECT series_id, role FROM series_link WHERE node_id = ? "
        "AND valid_to > current_date ORDER BY series_id LIMIT ?",
        [node_id_, int(series_limit)]).fetchall()]
    out = {
        "node": ({"node_id": node[0], "node_type": node[1], "code": node[2],
                  "label": node[3]} if node else None),
        "edges": edges, "series": series,
        "edges_total": total_edges, "series_total": n_series,
    }
    # Truncation is reported in the payload, never silent - the same rule
    # `/api/slice.arrow` follows for its row cap.
    if total_edges > len(edges) or n_series > len(series):
        out["truncated"] = (
            "showing %d of %d edges (most informative first: asserted, then "
            "fitted, then sourced, with containment last) and %d of %d series"
            % (len(edges), total_edges, len(series), n_series))
    return out


# ---------------------------------------------------------------- the write journal
#
# **Why.** The nightly refit can run on a Colab machine against a copy of this database, but the local machine
# holds the real one and keeps writing to it (canvases, assertions, retirements) while the copy is away. Copying
# the cloud's database back would erase those writes. So the cloud records every graph write it makes, as the
# call and its arguments, and the local machine replays the same calls against its own database: the same functions,
# the same arguments, so the same rows (only the wall-clock `created_at` / `superseded_at` differ, as they would
# had the refit run on the local machine that minute).
#
# Set KAIJU_META_JOURNAL to a file path to record. Only the outermost call is recorded (assert_owner_edge calls
# assert_edge; replaying both would write twice), and only after it returned without an error.

import functools as _functools
import os as _os
import threading as _threading

JOURNAL_ENV = "KAIJU_META_JOURNAL"
JOURNALED = ("put_texts", "upsert_node", "succeed", "assert_edge", "upsert_nodes", "link_many", "assert_edges",
             "link_series", "close_links", "assert_owner_edge", "suggest_edge", "promote_suggested", "retract")
_DEPTH = _threading.local()
_ORIGINAL = {}


def _enc(o):
    if isinstance(o, _dt.datetime):
        return {"$dt": o.isoformat()}
    if isinstance(o, _dt.date):
        return {"$d": o.isoformat()}
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    if hasattr(o, "item") and callable(o.item):        # numpy scalars
        return o.item()
    if hasattr(o, "tolist") and callable(o.tolist):    # numpy arrays
        return o.tolist()
    raise TypeError("cannot journal a %s" % type(o).__name__)


def _dec(o):
    if isinstance(o, dict):
        if len(o) == 1 and "$dt" in o:
            return _dt.datetime.fromisoformat(o["$dt"])
        if len(o) == 1 and "$d" in o:
            return _dt.date.fromisoformat(o["$d"])
        return {k: _dec(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_dec(v) for v in o]
    return o


def _journaled(fn):
    name = fn.__name__
    _ORIGINAL[name] = fn

    @_functools.wraps(fn)
    def wrapper(con, *args, **kwargs):
        depth = getattr(_DEPTH, "n", 0)
        _DEPTH.n = depth + 1
        try:
            out = fn(con, *args, **kwargs)
        finally:
            _DEPTH.n = depth
        path = _os.environ.get(JOURNAL_ENV)
        if path and depth == 0:
            line = json.dumps({"fn": name, "args": list(args), "kwargs": kwargs,
                               "day": _dt.date.today().isoformat()}, default=_enc)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        return out
    return wrapper


for _name in JOURNALED:
    globals()[_name] = _journaled(globals()[_name])


class _Clock:
    """Stands in for the `datetime` module during a replay, so a write that defaults to today (succeed's `when`,
    a link's `valid_from`) gets the day it was recorded, not the day it is replayed."""

    def __init__(self, day):
        real = _REAL_DT

        class _Date(real.date):
            @classmethod
            def today(cls):
                return day
        self.date = _Date
        self.datetime, self.timedelta, self.timezone = real.datetime, real.timedelta, real.timezone


_REAL_DT = _dt


def replay(con, path):
    """Apply a journal recorded elsewhere to `con`, in order. Returns the number of calls replayed.

    Nothing is recorded while replaying, even with KAIJU_META_JOURNAL set."""
    global _dt
    n = 0
    saved = _os.environ.pop(JOURNAL_ENV, None)
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                call = json.loads(line)
                if call["fn"] not in _ORIGINAL:
                    raise ValueError("journal names an unknown write: %r" % call["fn"])
                if call.get("day"):
                    _dt = _Clock(_REAL_DT.date.fromisoformat(call["day"]))
                try:
                    globals()[call["fn"]](con, *_dec(call["args"]), **_dec(call["kwargs"]))
                finally:
                    _dt = _REAL_DT
                n += 1
    finally:
        _dt = _REAL_DT
        if saved is not None:
            _os.environ[JOURNAL_ENV] = saved
    return n
