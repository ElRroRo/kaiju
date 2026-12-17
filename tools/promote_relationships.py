"""Put the measured relationships into the graph, where they belong.

`kaiju/relationships.py` fits 3,837 relationships and writes them to a JSON
file. That file is not the ontology. It has no layered provenance, the
transmission panel cannot see it, the owner cannot assert against it, and
nothing can report that a measured co-movement disagrees with the structure -
which a design decision says is itself a finding.

So a fit between two economies becomes an **`exposed_to` edge carrying a
`fitted` layer**, beside the `derived` layer the input-output table puts on the
same pair. Once both are on one edge, the interesting cases state themselves:

    derived and fitted    the trade link is real and the series move together
    derived, no fitted    structurally connected, no measurable co-movement
    fitted, no derived    they move together and the table has no path for it

That third case is the one worth a reader's attention, and it was previously
impossible to notice because the two halves lived in different files.

**`exposed_to`, not `supplies_to`.** A correlation is symmetric and a supply
relationship is not. Calling a co-movement "supplies" would put a direction on
it that the statistics never established. The edge is stored once and the
traversal finds it from either end.

**A fitted layer carries the window it was fitted on**, by design, so a
rewind shows the relationship as it stood or shows none.

Usage:  python tools/promote_relationships.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import indicators, ontology, read, relationships  # noqa: E402

# Below this the pair is not worth an edge: it passed the stability gate but
# would render as a line nobody should act on.
MIN_R = 0.5


def main():
    cat = read.catalog(limit=200000)
    by_id = {c["series_id"]: c for c in cat}
    places = relationships.places_for(cat)
    fams = indicators.classify(cat)
    fits = relationships.load()
    if not fits:
        print("no relationship library - run a fit first")
        return 1

    broken = {}
    try:
        for b in relationships.breaks(fits=fits, catalogue=cat):
            broken[(b["a"], b["b"])] = b
    except Exception as e:
        print("could not compute breaks (%s); promoting fits only" % e)

    con = ontology.connect()
    made, skipped = 0, 0
    for f in fits:
        a, b = f["a"], f["b"]
        ca, cb = places.get(a), places.get(b)
        if not ca or not cb or ca == cb:
            skipped += 1
            continue
        if abs(f.get("r") or 0) < MIN_R:
            skipped += 1
            continue
        na = ontology.upsert_node(con, "country", ca, ca)
        nb = ontology.upsert_node(con, "country", cb, cb)
        if not na or not nb or na == nb:
            continue
        brk = broken.get((a, b)) or broken.get((b, a))
        detail = {
            "method": "Pearson correlation of aligned changes, resampled to "
                      "the coarser of the two calendars; a stability gate "
                      "requires the relationship to hold in both halves",
            "r": f.get("r"),
            "r_first_half": f.get("r_first_half"),
            "r_second_half": f.get("r_second_half"),
            "n": f.get("n"),
            "a_series": f.get("a_code"), "b_series": f.get("b_code"),
            # The TITLES too. The edge hangs on two country nodes whose labels
            # are the countries and nothing else, so without these the only
            # record of what actually co-moved is a source code.
            "a_title": (by_id.get(a) or {}).get("title"),
            "b_title": (by_id.get(b) or {}).get("title"),
            "a_family": fams.get(a), "b_family": fams.get(b),
            "fitted_as_of": f.get("fitted_as_of"),
            "provenance": {
                "relationship": "[MEASURED] correlation of aligned changes",
            },
            "broken_now": bool(brk),
            "verdict": (
                "measured co-movement, r=%.2f over %s periods" % (
                    f.get("r") or 0, f.get("n"))
                if not brk else
                "held at r=%.2f, now %.2f over the last %s periods - broken "
                "(empirical p=%.3f against this pair's own history)" % (
                    brk.get("r_fitted") or 0, brk.get("r_recent") or 0,
                    brk.get("recent_periods"), brk.get("p") or 1.0)),
        }
        ontology.assert_edge(
            con, na, nb, "exposed_to", "fitted", abs(f.get("r") or 0),
            basis="%s vs %s, fitted %s, n=%s"
                  % (fams.get(a) or "?", fams.get(b) or "?",
                     f.get("fitted_as_of"), f.get("n")),
            detail=json.dumps(detail))
        made += 1

    n_edges = con.execute(
        "SELECT count(*) FROM edge_layer WHERE edge_type='exposed_to' "
        "AND layer='fitted' AND superseded_at IS NULL").fetchone()[0]
    n_both = con.execute("""
        SELECT count(*) FROM edge_layer f
        WHERE f.edge_type='exposed_to' AND f.layer='fitted'
          AND f.superseded_at IS NULL
          AND EXISTS (SELECT 1 FROM edge_layer d
                      WHERE d.layer='derived' AND d.superseded_at IS NULL
                        AND ((d.source_id=f.source_id AND d.target_id=f.target_id)
                          OR (d.source_id=f.target_id AND d.target_id=f.source_id)))
        """).fetchone()[0]
    con.close()

    print("promoted %d cross-border fits into the graph (%d skipped as "
          "same-country, unplaced or weak)" % (made, skipped))
    print("%d fitted country edges live" % n_edges)
    print("%d of them also carry a DERIVED layer - the rest are measured "
          "co-movement the input-output table has no path for, which is "
          "the design's disagreement and was previously unnoticeable"
          % n_both)
    return 0


if __name__ == "__main__":
    sys.exit(main())
