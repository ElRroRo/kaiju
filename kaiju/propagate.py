"""Walk the ontology, instead of glancing one hop into it.

The transmission panel looked up `supplies_to` edges leaving a series' own
entity and stopped. That answers "what does this industry sell to", which is
one question the graph can answer and not the one the system exists for.

The owner's examples: unemployment in Colorado meaning something for US-wide
output; agricultural output in Iowa meaning something for CPI. Neither is a
single edge. Both are a **path**:

    region:US.IA  --member_of->  country:USA
    sector:US.A01 --supplies_to-> sector:US.C10-12  --supplies_to-> ...

and the graph had no `member_of` edge out of any region at all, so the first
step of every such path did not exist. One hop on one edge type was not a
narrow implementation of the design; it was a different design.

**What this does.** From the entities a series is attached to, it walks
outward across the edge types that mean "this reaches that" - containment in
either direction, and supply - and returns the **paths**, each carrying every
edge it crossed and what that edge was sourced from. Decision 7 asks the
dossier to lead with "the propagation path", and a path is what this returns.

**What it deliberately does not do.** It does not multiply coefficients along a
path and present the product as a number. Two `a_ij` values multiplied are not
a measured pass-through; they are an arithmetic operation on two structural
shares, and reporting one as an effect size is exactly the invented precision
the decision-7 amendment exists to prevent. Each hop carries its own sourced
coefficient, and the path carries its own weakest link, which is a statement
about the path rather than a forecast.

**Depth is bounded and the reason is stated on the result.** Every extra hop
multiplies plausible-looking routes, and a graph will always find a way from
anything to anything if you let it walk far enough - that is a property of
connected graphs, not a finding about the economy.

Pure ASCII by project convention.
"""

# Edge types that mean "this reaches that", and which direction is which.
# `member_of` is traversed BOTH ways on purpose: a state finding rolls up to
# its country, and a country finding pushes down to its industries.
# `priced_in` joins the walk because a currency move IS transmission: a euro
# move reaches twenty economies, and a dollar move reaches every commodity
# benchmark, which are all quoted in dollars.
TRAVERSABLE = ("supplies_to", "member_of", "priced_in")

MAX_DEPTH = 3
# Below this, a hop is not a channel. Containment hops carry no coefficient and
# are never filtered by it - Colorado is wholly part of the United States.
MIN_HOP = 0.01
# A path that fans out past this is a property of a connected graph rather than
# a finding about the economy.
MAX_PATHS = 60


# An edge as it stood on a date: written by then, and not yet superseded.
# v0.5.0 accepted `as_of` here and ignored it, so a rewound walk used edges
# written later and lost edges live then but superseded since.
_VALID = ("e.created_at < CAST(? AS DATE) + INTERVAL 1 DAY "
          "AND (e.superseded_at IS NULL "
          "OR e.superseded_at >= CAST(? AS DATE) + INTERVAL 1 DAY)")


def _pack_hop(node_id, row):
    (src, tgt, etype, layer, value, basis,
     scode, stype, slabel, tcode, ttype, tlabel) = row
    outward = src == node_id
    other = tgt if outward else src
    return {
        "to": other,
        # The type we came FROM, so a later hop can tell "up then down to a
        # sibling" from "up then down to something else entirely".
        "from_type": stype if outward else ttype,
        "code": tcode if outward else scode,
        "node_type": ttype if outward else stype,
        "label": tlabel if outward else slabel,
        "edge_type": etype,
        "layer": layer,
        "coefficient": value,
        "basis": basis,
        # `member_of` read backwards is "contains", and saying so is the
        # difference between a path a reader can follow and a list of
        # arrows.
        "direction": ("supplies" if etype == "supplies_to" and outward else
                      "is supplied by" if etype == "supplies_to" else
                      "is part of" if etype == "member_of" and outward
                      else "contains" if etype == "member_of"
                      # A measured directed response reads as one. These
                      # types are not in TRAVERSABLE by default and are
                      # only ever walked when a caller asks for them, but
                      # an unlabelled arrow in a route sentence is the
                      # thing `sentence()` exists to prevent.
                      else "transmits to" if etype == "transmits_to"
                      and outward
                      else "responds to" if etype == "transmits_to"
                      # stored `shock -> y` (macro.py): walked outward from the
                      # shock, y responds to it
                      else "is responded to by" if etype == "responds_to"
                      and outward
                      else "responds to" if etype == "responds_to"
                      else "prices in" if outward else "prices"),
    }


def _neighbours(con, node_id, as_of=None, edge_types=TRAVERSABLE):
    """One hop out, in both directions, with provenance."""
    from . import ontology
    tbl = "edge_layer" if as_of else ontology.live_table(con)
    rows = con.execute("""
        SELECT e.source_id, e.target_id, e.edge_type, e.layer, e.value,
               e.basis, sn.code, sn.node_type, sn.label,
               tn.code, tn.node_type, tn.label
        FROM %s e
        LEFT JOIN node sn ON sn.node_id = e.source_id
        LEFT JOIN node tn ON tn.node_id = e.target_id
        WHERE (e.source_id = ? OR e.target_id = ?)
          AND %s
          AND e.edge_type IN (%s)
        ORDER BY e.source_id, e.target_id, e.edge_type, e.layer
        """ % (tbl, _VALID if as_of else "e.superseded_at IS NULL",
               ", ".join("?" for _ in edge_types)),
        [node_id, node_id] + ([as_of, as_of] if as_of else []) + list(edge_types)).fetchall()
    return [_pack_hop(node_id, row) for row in rows]


_DEFAULT_NEIGHBOURS = _neighbours


def _neighbours_many(con, node_ids, as_of=None, edge_types=TRAVERSABLE):
    """Batched `_neighbours` for a whole BFS frontier in ONE query."""
    from . import ontology
    want = list(dict.fromkeys(node_ids))
    if not want:
        return {}
    if len(want) == 1 or _neighbours is not _DEFAULT_NEIGHBOURS:
        return {n: _neighbours(con, n, as_of=as_of, edge_types=edge_types) for n in want}
    tbl = "edge_layer" if as_of else ontology.live_table(con)
    marks = ",".join("?" for _ in want)
    rows = con.execute("""
        SELECT e.source_id, e.target_id, e.edge_type, e.layer, e.value,
               e.basis, sn.code, sn.node_type, sn.label,
               tn.code, tn.node_type, tn.label
        FROM %s e
        LEFT JOIN node sn ON sn.node_id = e.source_id
        LEFT JOIN node tn ON tn.node_id = e.target_id
        WHERE (e.source_id IN (%s) OR e.target_id IN (%s))
          AND %s
          AND e.edge_type IN (%s)
        ORDER BY e.source_id, e.target_id, e.edge_type, e.layer
        """ % (tbl, marks, marks, _VALID if as_of else "e.superseded_at IS NULL",
               ", ".join("?" for _ in edge_types)),
        want + want + ([as_of, as_of] if as_of else []) + list(edge_types)).fetchall()
    want_set = set(want)
    by_node = {n: [] for n in want}
    for row in rows:
        src, tgt = row[0], row[1]
        if src in want_set:
            by_node[src].append(_pack_hop(src, row))
        if tgt in want_set and tgt != src:
            by_node[tgt].append(_pack_hop(tgt, row))
    return by_node


def paths_from(con, node_ids, max_depth=MAX_DEPTH, max_paths=MAX_PATHS,
               min_hop=MIN_HOP, edge_types=TRAVERSABLE, block_seeds=True,
               as_of=None):
    """Every route out of these entities, shortest first.

    Breadth-first, so a two-hop route is always reported before a three-hop one
    and the reader sees the direct explanation before the elaborate one.

    `edge_types` defaults to `TRAVERSABLE`, which is containment and supply -
    the types that mean "this reaches that" structurally. `kaiju/scenario.py`
    widens it to include the MEASURED response types, because a walk that
    cannot cross `transmits_to` can never land on a hop that has been measured,
    and a scenario over structural edges alone returns a list of countries with
    no timing attached to any of them. That was the first build's result and it
    is why this parameter exists rather than a second copy of the walk.
    """
    start = [n for n in node_ids if n]
    if not start:
        return []
    # **Whether a seed may also be a destination.** For one series' dossier it
    # may not: a route that ends where it began is not an explanation, and
    # blocking the seeds is what stops that.
    #
    # For a scenario it must. `kaiju/scenario.py` resolves a country down to
    # every series-level indicator node underneath it and then asks what those
    # transmit to - and the answer is very often *another* indicator under the
    # same country, which is both endpoints in the seed set. With the seeds
    # blocked, every measured edge inside one economy is unreachable and the
    # walk returns nothing at all. That was the second wrong answer this
    # parameter exists to prevent.
    #
    # Dedup across paths is kept either way, so a target is still reported by
    # one route rather than by every route that reaches it.
    seen = set(start) if block_seeds else set()
    frontier = [(n, []) for n in start]
    found = []
    for _depth in range(max_depth):
        nxt = []
        nb_map = _neighbours_many(con, [node for node, _ in frontier],
                                  as_of=as_of, edge_types=edge_types)
        for node, trail in frontier:
            last = trail[-1] if trail else None
            for hop in nb_map.get(node, ()):
                # A structural hop below the floor is not a channel; a
                # containment hop has no coefficient and is never filtered.
                if (hop["edge_type"] == "supplies_to"
                        and (hop["coefficient"] or 0) < min_hop):
                    continue
                if hop["to"] in seen:
                    continue
                # **Do not walk containment up and back down to a SIBLING.**
                # From Colorado that produced Colorado -> USA -> forty-nine
                # other states, which is a tour of the graph rather than a
                # channel: Colorado tells you nothing about Alabama by both
                # being American.
                #
                # But the same shape with a different type is the whole point -
                # Colorado -> USA -> US agriculture is exactly the route the
                # ontology exists to express. So the test is on the TYPE, not
                # on the shape. Blocking the shape blocked the feature.
                if (last is not None
                        and last["edge_type"] == "member_of"
                        and hop["edge_type"] == "member_of"
                        and last["direction"] == "is part of"
                        and hop["direction"] == "contains"
                        and hop["node_type"] == last.get("from_type")):
                    continue
                # **Never descend into regions.** A country contains fifty
                # states and naming them is not a channel - it is the map read
                # aloud. Rolling UP from a state to its country is what carries
                # information, and that direction is untouched.
                if (hop["edge_type"] == "member_of"
                        and hop["direction"] == "contains"
                        and hop["node_type"] == "region"):
                    continue
                route = trail + [hop]
                found.append({
                    "target": hop["to"],
                    "code": hop["code"],
                    "node_type": hop["node_type"],
                    "label": hop["label"],
                    "hops": route,
                    "depth": len(route),
                    # The weakest structural link on the route. Stated instead
                    # of a product of coefficients, which would read as a
                    # measured pass-through and is not one.
                    "weakest": min([h["coefficient"] for h in route
                                    if h["edge_type"] == "supplies_to"
                                    and h["coefficient"] is not None]
                                   or [None]),
                    # A design decision: a suggested hop is walked, but the route it
                    # is on says so. Carried on the path rather than left for
                    # the reader to spot in the hop list.
                    "has_suggested": any(h["layer"] == "suggested"
                                         for h in route),
                    "suggested_by": [h["basis"] for h in route
                                     if h["layer"] == "suggested"],
                })
                if len(found) >= max_paths:
                    return _rank(found)
                seen.add(hop["to"])
                nxt.append((hop["to"], route))
        frontier = nxt
        if not frontier:
            break
    return _rank(found)


def _rank(found):
    """Routes that carry a supply relationship first, then shortest.

    Ranking on hop count alone put every containment hop ahead of every supply
    edge, because containment is always one hop. "This country contains this
    industry" is a fact about the graph; "this industry buys 26% of its inputs
    from that one" is a fact about the economy, and only one of them is worth
    the top of a panel.

    Amended 2026-08-18 by a design decision: a route carrying an agent's
    suggested hop sorts below every fully-sourced route, and it sorts there
    **before** `weakest` is consulted. That ordering is the whole safeguard -
    a coefficient an agent invented can then only reorder suggested routes
    among themselves, and can never lift one above a route Eurostat sourced.
    """
    def key(p):
        has_supply = any(h["edge_type"] == "supplies_to" for h in p["hops"])
        # The route itself breaks ties: without it equal routes kept the
        # order DuckDB happened to return rows in, so the same walk returned a
        # different 200 targets on two runs (found by the reference check).
        return (1 if p.get("has_suggested") else 0,      # first: no suggested route above a sourced one
                0 if has_supply else 1,
                -(p["weakest"] or 0), p["depth"],
                tuple(h.get("to") or "" for h in p["hops"]))
    return sorted(found, key=key)


def sentence(path):
    """The route in words, because an arrow list is not an explanation."""
    parts = []
    for hop in path["hops"]:
        label = hop["code"] or hop["to"]
        mark = " [SUGGESTED, not sourced]" if hop["layer"] == "suggested" else ""
        if hop["edge_type"] == "supplies_to" and hop["coefficient"] is not None:
            parts.append("%s %s (%.3f)%s"
                         % (hop["direction"], label, hop["coefficient"], mark))
        else:
            parts.append("%s %s%s" % (hop["direction"], label, mark))
    return ", which ".join(parts) if parts else ""
