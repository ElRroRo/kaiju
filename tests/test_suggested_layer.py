"""An agent's guess is walked, marked, and cannot outrank sourced structure.

A design decision lets a `suggested` edge into `propagate`'s traversal, which
is the whole reason the layer is useful - the Netherlands has no `P1` row, so
`tools/build_io_edges.py` refuses it and **no `derived` edge will ever exist
there**. A layer that could not be walked would have nothing to say about
exactly the economies the input-output table cannot reach.

The safeguard is the ordering of the sort key, not the size of the number: the
`has_suggested` term sits **ahead of** `-weakest`, so a coefficient an agent
invented can only reorder suggested routes among themselves. That claim is
worth proving rather than asserting, because it is one term's position in a
tuple and a later edit could move it without anything else noticing.

The other half of a design decision is checked here too: a suggestion must never be
readable as the owner's own claim. `asserted_edges()` is what the cockpit shows
under "your claims", and a suggestion appearing there would silently spend the
one thing that layer is for.

    python -m pytest tests/test_suggested_layer.py -q
"""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import _tmproot                                       # noqa: E402

ROOT = os.path.join(tempfile.gettempdir(), "kaiju-test-suggested")    # used by the fixture, not at import

from kaiju import ontology, propagate                            # noqa: E402


def _fresh():
    shutil.rmtree(ROOT, ignore_errors=True)
    os.makedirs(ROOT, exist_ok=True)
    _tmproot.use(ROOT)
    return ontology.connect()


def _graph(con):
    """One sourced route and one suggested route out of the same node.

    The suggested edge deliberately carries the LARGER coefficient, because
    that is the case the sort key has to survive: if `-weakest` were consulted
    before `has_suggested`, the agent's 0.40 would come first.
    """
    for code in ("NL_C26", "NL_C28", "TW_C26"):
        ontology.upsert_node(con, "sector", code, label=code)
    src = ontology.node_id("sector", "NL_C26")
    sourced = ontology.node_id("sector", "NL_C28")
    guessed = ontology.node_id("sector", "TW_C26")
    ontology.assert_edge(con, src, sourced, "supplies_to", "derived", 0.11,
                         basis="Eurostat naio_10_cp1700 2020")
    ontology.suggest_edge(con, src, guessed, "supplies_to",
                          author="claude-code (self-reported: claude-opus-5)",
                          strength=0.40, note="ASML customer concentration")
    return src, sourced, guessed


def test_suggested_route_is_walked_but_never_outranks_sourced():
    con = _fresh()
    try:
        src, sourced, guessed = _graph(con)
        paths = propagate.paths_from(con, [src], max_depth=1)
        targets = [p["target"] for p in paths]

        # Walked at all - the design's reason for existing.
        assert guessed in targets, (
            "a suggested edge was not traversed; the layer cannot reach the "
            "economies the input-output table refuses")

        # ...and ranked last, despite carrying the bigger coefficient.
        assert targets.index(sourced) < targets.index(guessed), (
            "an agent's 0.40 outranked Eurostat's 0.11 - the has_suggested "
            "term is no longer ahead of -weakest in _rank's key")

        by_target = {p["target"]: p for p in paths}
        assert by_target[guessed]["has_suggested"] is True
        assert by_target[sourced]["has_suggested"] is False
        assert by_target[guessed]["suggested_by"], (
            "a suggested route must carry who suggested it")

        # The words say so too. A reader of the sentence must not have to
        # cross-reference a boolean elsewhere in the payload.
        assert "SUGGESTED" in propagate.sentence(by_target[guessed])
        assert "SUGGESTED" not in propagate.sentence(by_target[sourced])
    finally:
        con.close()


def test_a_suggestion_is_not_an_owner_assertion():
    con = _fresh()
    try:
        _graph(con)
        assert ontology.asserted_edges(con) == [], (
            "a suggested edge surfaced as one of the owner's own claims - "
            "the design's whole point is that those cannot be confused")
        rows = ontology.suggested_edges(con)
        assert len(rows) == 1
        assert rows[0]["basis"].startswith("suggested by claude-code")
        assert "the owner" not in rows[0]["basis"]
    finally:
        con.close()


def test_promotion_supersedes_the_suggestion_and_credits_it():
    con = _fresh()
    try:
        src, _sourced, guessed = _graph(con)
        out = ontology.promote_suggested(con, src, guessed, "supplies_to")

        assert out["basis"].startswith("asserted by the owner"), (
            "promotion must produce the owner's claim, not a relabelled "
            "suggestion")
        assert ontology.suggested_edges(con) == [], (
            "the suggestion should be superseded once promoted")
        # Superseded, never deleted - a design decision. The record still shows an
        # agent got there first.
        history = ontology.suggested_edges(con, include_superseded=True)
        assert len(history) == 1
        assert history[0]["superseded_at"] is not None

        claims = ontology.asserted_edges(con)
        assert len(claims) == 1
        assert "promoted from a suggestion" in (claims[0]["note"] or "")
    finally:
        con.close()


def test_disagreement_never_says_you_about_a_suggestion():
    con = _fresh()
    try:
        src, _sourced, _guessed = _graph(con)
        rows = ontology.edges_from(con, src, "supplies_to")
        by_code = {r["code"]: r for r in rows}
        said = by_code["TW_C26"]["disagreement"] or ""
        assert "an agent suggests" in said
        assert "you asserted" not in said

        # An edge that exists only because an agent suggested it sorts last in
        # the dossier's own list, not just in propagate's.
        assert [r["code"] for r in rows] == ["NL_C28", "TW_C26"]
    finally:
        con.close()
