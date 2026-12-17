"""The batched graph writes must mean exactly what the single ones meant.

`Writer.apply` stopped calling `assert_edge` per edge because that was two
single-row statements against a columnar database, 71,073 times - about 920 of
the shock stage's 944 seconds once the regressions had been made fast. Three
statements now do the same work.

"The same work" is the whole claim, and it is not obvious:

**Supersede, never delete.** Replacing a layer has to leave the old row behind
with a `superseded_at`, because the graph keeps its own history of what it used
to believe. A batch that inserted without superseding would leave two live
layers on one edge, which every reader treats as a contradiction.

**A duplicate keeps the LAST.** Calling `assert_edge` twice on one key left the
second one live - the second call superseded the first's insert. A batch that
inserted both would break that.

**A node is create-once.** `upsert_node` never overwrites a label, so neither
may the batch.

    python -m pytest tests/test_graph_batch.py -q
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests import _tmproot                                       # noqa: E402

ROOT = tempfile.mkdtemp(prefix="kaiju-graphbatch-")
_tmproot.use(ROOT)

from kaiju import ontology                                       # noqa: E402


def _con():
    _tmproot.use(ROOT)
    con = ontology.connect()
    con.execute("DELETE FROM edge_layer")
    con.execute("DELETE FROM node")
    con.execute("DELETE FROM series_link")
    return con


def _live(con):
    return con.execute(
        "SELECT source_id, target_id, edge_type, layer, value, basis, detail "
        "FROM edge_layer WHERE superseded_at IS NULL "
        "ORDER BY source_id, target_id, edge_type, layer").fetchall()


def _all(con):
    return con.execute(
        "SELECT source_id, target_id, edge_type, layer, value, "
        "superseded_at IS NULL FROM edge_layer "
        "ORDER BY source_id, target_id, edge_type, layer, created_at"
    ).fetchall()


ROWS = [
    ("country:DEU", "country:AUT", "supplies_to", "derived", 0.10, "figaro", None),
    ("country:DEU", "country:AUT", "supplies_to", "fitted", 0.42, "jorda", "{}"),
    ("country:FRA", "country:ITA", "exposed_to", "fitted", 0.61, "corr", None),
    ("indicator:a", "indicator:b", "transmits_to", "fitted", None, "no peak", "{}"),
]


def test_a_batch_writes_what_the_single_calls_wrote():
    one = _con()
    for r in ROWS:
        ontology.assert_edge(one, r[0], r[1], r[2], r[3], r[4],
                             basis=r[5], detail=r[6])
    want = _live(one)
    one.close()

    many = _con()
    ontology.assert_edges(many, ROWS)
    got = _live(many)
    many.close()
    assert got == want, (got, want)
    assert len(got) == len(ROWS), got


def test_replacing_a_layer_supersedes_rather_than_deletes():
    con = _con()
    ontology.assert_edges(con, ROWS)
    again = [("country:DEU", "country:AUT", "supplies_to", "derived",
              0.99, "figaro 2025", None)]
    ontology.assert_edges(con, again)
    rows = _all(con)
    same = [r for r in rows if r[0] == "country:DEU" and r[3] == "derived"]
    assert len(same) == 2, same                 # the old one is still there
    assert sum(1 for r in same if r[5]) == 1, same
    live = [r for r in same if r[5]][0]
    assert live[4] == 0.99, live
    # And the OTHER layer on that same edge is untouched.
    fitted = [r for r in rows if r[0] == "country:DEU" and r[3] == "fitted"]
    assert len(fitted) == 1 and fitted[0][5], fitted
    con.close()


def test_a_duplicate_in_one_batch_keeps_the_last():
    """Calling `assert_edge` twice left the second live."""
    dupes = [
        ("indicator:x", "indicator:y", "transmits_to", "fitted", 1.0, "first", None),
        ("indicator:x", "indicator:y", "transmits_to", "fitted", 2.0, "second", None),
    ]
    one = _con()
    for r in dupes:
        ontology.assert_edge(one, r[0], r[1], r[2], r[3], r[4], basis=r[5])
    want = _live(one)
    one.close()

    many = _con()
    ontology.assert_edges(many, dupes)
    got = _live(many)
    many.close()
    assert len(got) == 1, got
    assert got[0][4] == 2.0, got
    assert [g[:5] for g in got] == [w[:5] for w in want], (got, want)


def test_an_unknown_edge_type_or_layer_is_still_refused():
    import pytest
    con = _con()
    with pytest.raises(ValueError):
        ontology.assert_edges(con, [("a", "b", "not_a_type", "fitted", 1.0,
                                     None, None)])
    with pytest.raises(ValueError):
        ontology.assert_edges(con, [("a", "b", "supplies_to", "not_a_layer",
                                     1.0, None, None)])
    # And nothing was written by the refused batch.
    assert _live(con) == []
    con.close()


def test_nodes_are_create_once_in_a_batch_too():
    con = _con()
    ontology.upsert_nodes(con, [("country", "DEU", "Germany"),
                                ("country", "FRA", "France")])
    ontology.upsert_nodes(con, [("country", "DEU", "SOMETHING ELSE")])
    rows = con.execute("SELECT node_id, label FROM node ORDER BY node_id"
                       ).fetchall()
    assert rows == [("country:DEU", "Germany"),
                    ("country:FRA", "France")], rows
    con.close()


def test_linking_twice_leaves_one_row():
    con = _con()
    ontology.link_many(con, [(1, "country:DEU", "located_in"),
                             (1, "country:DEU", "located_in"),
                             (2, "country:FRA", "measures")])
    ontology.link_many(con, [(1, "country:DEU", "located_in")])
    n = con.execute("SELECT count(*) FROM series_link").fetchone()[0]
    assert n == 2, n
    con.close()


def test_an_empty_batch_is_not_an_error():
    con = _con()
    assert ontology.assert_edges(con, []) == 0
    assert ontology.upsert_nodes(con, []) == 0
    assert ontology.link_many(con, []) == 0
    con.close()


# --- the Writer's memory bound -----------------------------------------------

def test_the_writer_spills_and_counts_each_edge_once():
    """Raising the origin set must not be able to exhaust memory.

    An edge carries ~1.1 KB of detail, so 900 shock origins would buffer about
    1.7 GB before writing a row. Above `SPILL_AT` the buffer is written and
    forgotten - and the running total must still count every edge exactly
    once, which is the part that is easy to get wrong: `counts()` reports the
    total across every spill, so adding it back in would count each earlier
    spill again.
    """
    from kaiju import macro
    _tmproot.use(ROOT)
    con = _con()
    w = macro.Writer(con=con)
    w.SPILL_AT = 10
    for i in range(35):
        w.node("indicator", "X%d" % i, "x %d" % i)
        w.edge("indicator:X%d" % i, "indicator:Y", "transmits_to", "fitted",
               float(i), basis="b%d" % i)
    assert w.spilled["edges"] == 30, w.spilled
    w.apply(con=con)
    assert w.counts()["edges"] == 35, w.counts()
    live = con.execute("SELECT count(*) FROM edge_layer "
                       "WHERE superseded_at IS NULL").fetchone()[0]
    assert live == 35, live
    nodes = con.execute("SELECT count(*) FROM node").fetchone()[0]
    assert nodes == 35, nodes
    con.close()


def test_a_writer_under_the_threshold_never_spills():
    """Today's 43 origins buffer 71,073 edges, well under the threshold, so
    nothing is written while the regressions run - exactly as before."""
    from kaiju import macro
    _tmproot.use(ROOT)
    con = _con()
    w = macro.Writer(con=con)
    for i in range(50):
        w.edge("indicator:A%d" % i, "indicator:B", "transmits_to", "fitted",
               1.0)
    assert w.spilled["edges"] == 0, w.spilled
    assert con.execute("SELECT count(*) FROM edge_layer").fetchone()[0] == 0
    con.close()


# --- interned provenance -----------------------------------------------------

def test_interning_stores_one_copy_and_reads_back_identically():
    """376 of the 1,108 bytes a fitted edge carried were the same two notes,
    repeated on every one of 71,073 edges."""
    from kaiju import macro, transmission
    _tmproot.use(ROOT)
    con = _con()
    w = macro.Writer(con=con)
    note = "Jorda (2005) local projections, Newey-West HAC"
    prov = {"profile": "[MEASURED] Jorda local projections"}
    for i in range(500):
        w.edge("indicator:S%d" % i, "indicator:T", "transmits_to", "fitted",
               1.0, detail='{"method_ref": "%s", "provenance_ref": "%s"}'
               % (w.intern(note), w.intern(prov)))
    w.apply(con=con)
    n = con.execute("SELECT count(*) FROM text_pool").fetchone()[0]
    assert n == 2, n                      # not 1,000
    pool = ontology.texts(con)
    d = {"method_ref": ontology.text_key(note)}
    assert transmission._text(d, "method", pool) == note
    # A dict comes back a dict, not a string.
    import json as _j
    d = {"provenance_ref": ontology.text_key(_j.dumps(prov, sort_keys=True))}
    assert transmission._text(d, "provenance", pool) == prov
    con.close()


def test_an_edge_written_before_interning_still_reads():
    """A rewind must resolve what an edge meant WHEN IT WAS WRITTEN."""
    from kaiju import transmission
    old = {"method": "the old inline prose", "provenance": {"a": 1}}
    assert transmission._text(old, "method", {}) == "the old inline prose"
    assert transmission._text(old, "provenance", {}) == {"a": 1}


def test_a_missing_key_is_none_rather_than_a_guess():
    from kaiju import transmission
    assert transmission._text({"method_ref": "deadbeef"}, "method", {}) is None
    assert transmission._text({}, "method", {"x": "y"}) is None
