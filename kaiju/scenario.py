"""Drive the graph, instead of reading it.

`propagate.paths_from` walks the ontology and `transmission.for_series`
resolves what a series reaches, and neither can be *asked a question*. You
cannot say "this node takes a shock" and get back an ordered, dated list of
what follows. The pieces were all there; the verb was missing.

**What this returns is a timeline, never a magnitude.** That restriction is
inherited, not invented. `propagate` already refuses to multiply coefficients
along a path and states the reason on itself: two `a_ij` values multiplied are
an arithmetic operation on two structural shares, not a measured pass-through,
and reporting the product as an effect size is exactly the invented precision
the decision-7 amendment exists to prevent. Nothing here relaxes that.

What a scenario legitimately adds is *when*. Onset, peak and decay are
**measured** by the macro transmission layer against a common factor, so an
ordering in time is a real claim where an effect size would not be. Even then
the composition is labelled:

  * **one measured hop** - the profile is reported verbatim. It is an estimate
    the refit produced and carries its own FDR verdict.
  * **more than one** - the onsets are added and the result is reported as
    `earliest_plausible` with `composed` set to the number of profiles behind
    it. Adding lags along a chain says "not before this", which is a bound and
    is honest; it is not a point forecast and is never presented as one.
  * **no measured hop at all** - no timing is reported. The path is returned as
    structure only, saying a channel exists and that nobody has measured it.

**A shock has no size here and that is deliberate.** The caller names a node,
not a number. Kaiju has no basis for turning "oil supply falls 10%" into a
response in an arbitrary downstream series - that would need an estimated
elasticity per pair, which is the thing the store does not have and cannot
honestly invent. What it has is direction, ordering and provenance.

Pure ASCII by project convention.
"""

from . import ontology, propagate, transmission

# Channel kinds carrying a measured, DIRECTED response. `exposed_to` is
# excluded on purpose: it is a symmetric co-movement, it carries no direction,
# and a scenario is a directional question. Including it would let a
# co-movement masquerade as a consequence.
MEASURED = ("transmits_to", "responds_to")

# **The walk crosses measured edges only, and the structural hops are spent
# getting to them instead.**
#
# The first build walked `propagate.TRAVERSABLE` and returned twelve reached
# countries with no timing on any of them. The reason is structural: a measured
# profile hangs off the SERIES-level indicator node, and the graph nests those
# two `member_of` levels below a country -
#
#     country:USA  <-  indicator:USA.activity  <-  indicator:USA.activity.IPMAN
#
# so a two-hop budget seeded at a country is entirely consumed arriving at a
# node that has any measured edge at all, and never crosses one. Widening
# `TRAVERSABLE` did not fix it either: breadth-first discovery fills `max_paths`
# with structural neighbours before reaching the first measured hop.
#
# So entry and transmission are separated. Descending into the graph is seed
# RESOLUTION and is not charged to the depth budget; `max_depth` then measures
# what it is supposed to measure, which is how far a shock travels. Every path
# this returns crosses a measured edge by construction.
#
# "What channels exist at all, measured or not" is a different question and
# `transmission.for_series` already answers it. This module does not duplicate
# that answer - which is the mistake that produced three transmission
# implementations.
TRAVERSABLE = MEASURED

# How far down the containment hierarchy a seed is resolved before the walk
# starts. Two levels is exactly country -> family group -> series-level node.
SEED_DESCENT = 2

MAX_DEPTH = 2
MAX_PATHS = 40


def _expand_seeds(con, nodes):
    """Resolve seeds to the nodes that actually carry measured channels.

    **The indicator hierarchy is not attached to the country hierarchy, and
    that is the whole difficulty.** Measured on the store: the 116 `member_of`
    edges into `country:USA` are 53 regions and 63 sectors, and
    `indicator:USA.activity` is `member_of` *nothing*. The `USA` in an
    indicator node's code is a naming convention, not an edge, so no amount of
    walking containment gets from a country to its indicators.

    What does connect them is `series_link`: one series is attached to
    `country:USA` and to `indicator:USA.activity.IPMAN` alike. Two nodes that
    describe the same series are describing the same subject, so that is the
    honest join - and it is the store's own, the same one the contradiction
    family uses to know that two codes are both Aruba.

    Containment is then descended *within* the indicator hierarchy, because a
    family group is where a reader lands and a series-level node is where the
    profile hangs.
    """
    out = list(nodes)

    # Sideways, through the series the seeds and the indicators share.
    marks = ",".join("?" for _ in nodes)
    rows = con.execute(
        "SELECT DISTINCT b.node_id FROM series_link a JOIN series_link b "
        "  ON b.series_id = a.series_id "
        "WHERE a.node_id IN (%s) AND b.node_id LIKE 'indicator:%%' "
        "AND a.valid_to > current_date AND b.valid_to > current_date "
        "ORDER BY b.node_id" % marks,
        list(nodes)).fetchall()
    for (nid,) in rows:
        if nid not in out:
            out.append(nid)

    # Then downwards, family group -> the series-level nodes beneath it.
    frontier = list(out)
    for _level in range(SEED_DESCENT):
        if not frontier:
            break
        marks = ",".join("?" for _ in frontier)
        rows = con.execute(
            "SELECT source_id FROM %s WHERE target_id IN (%s) "
            "AND edge_type = 'member_of' AND superseded_at IS NULL "
            "ORDER BY source_id"
            % (ontology.live_table(con), marks),
            list(frontier)).fetchall()
        nxt = []
        for (src,) in rows:
            # Indicators only. A country is `member_of`-ed by every one of its
            # states, and pulling fifty regions into a question about one
            # economy is the fan-out `propagate` already refuses by name.
            if src.startswith("indicator:") and src not in out:
                out.append(src)
                nxt.append(src)
        frontier = nxt
    return out


def _measured_between(con, source_id, target_id):
    """Directed measured profiles from one node to another, if any exist."""
    rows = con.execute(
        "SELECT n.code, n.label, e.value, e.basis, e.detail, e.layer, "
        "       e.edge_type "
        "FROM %s e LEFT JOIN node n ON n.node_id = e.target_id "
        "WHERE e.source_id = ? AND e.target_id = ? "
        "  AND e.superseded_at IS NULL AND e.edge_type IN (%s)"
        % (ontology.live_table(con), ",".join("'%s'" % k for k in MEASURED)),
        [source_id, target_id]).fetchall()
    return _rows_to_profiles(rows)


def _rows_to_profiles(rows):
    out = []
    for code, label, value, basis, detail, layer, etype in rows:
        row = transmission._row(code, label, value, basis, etype,
                                "downstream", detail, layer)
        # A fitted edge that failed its family carries a null value and a
        # verdict. It is kept by `transmission` because "asked and found
        # nothing" differs from "never asked", and for the same reason it is
        # kept here - but it cannot contribute timing it does not have.
        if row.get("onset") is not None:
            out.append(row)
    return out


def _measured_index(con, node_ids):
    """`{(source, target): [profile, ...]}` for a whole walk, in ONE query.

    **This exists because the per-hop version was the entire cost of a
    scenario.** Resolving a first hop's origin means asking which of the seeds
    actually has an edge to it, and with 56 seeds and 40 paths that was up to
    2,240 round trips - measured at 12.3 seconds for `country:USA`, against
    0.6s to resolve the seeds and 0.1s for everything else in the page.

    One query over the same node set answers all of them from memory.
    """
    ids = [n for n in node_ids if n]
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = con.execute(
        "SELECT e.source_id, e.target_id, n.code, n.label, e.value, e.basis, "
        "       e.detail, e.layer, e.edge_type "
        "FROM %s e LEFT JOIN node n ON n.node_id = e.target_id "
        "WHERE e.source_id IN (%s) AND e.target_id IN (%s) "
        "  AND e.superseded_at IS NULL "
        "  AND e.edge_type IN (%s) "
        "ORDER BY e.source_id, e.target_id, e.edge_type, e.layer"
        % (ontology.live_table(con), marks, marks, ",".join("'%s'" % k for k in MEASURED)),
        ids + ids).fetchall()
    out = {}
    for src, tgt, code, label, value, basis, detail, layer, etype in rows:
        profiles = _rows_to_profiles(
            [(code, label, value, basis, detail, layer, etype)])
        if profiles:
            out.setdefault((src, tgt), []).extend(profiles)
    return out


def run(con, seeds, max_depth=MAX_DEPTH, max_paths=MAX_PATHS):
    """Seed a shock at these nodes and return what follows, soonest first.

    `seeds` are node ids. The walk, its depth bound and its refusal to tour the
    graph all belong to `propagate`; this adds the measured timing and the
    labelling of how far that timing has been composed.
    """
    seeds = [s for s in seeds if s]
    if not seeds:
        return {"seeds": [], "reached": [], "note":
                "no seed nodes were given, so there is nothing to propagate"}

    given = list(seeds)
    seeds = _expand_seeds(con, seeds)
    paths = propagate.paths_from(con, seeds, max_depth=max_depth,
                                 max_paths=max_paths,
                                 edge_types=TRAVERSABLE, block_seeds=False)
    # Every measured edge leaving any seed or any node a path touches, in one
    # query. See `_measured_index` on why this is not done per hop.
    touched = list(seeds)
    for p in paths:
        for hop in p["hops"]:
            if hop["to"] not in touched:
                touched.append(hop["to"])
    index = _measured_index(con, touched)

    reached = []
    for p in paths:
        # Reconstruct each hop's origin. Every hop after the first leaves
        # wherever the previous one landed, but `paths_from` does not record
        # WHICH seed a path started from, so the first hop is resolved by
        # asking which seed actually has an edge to it. With one seed that is
        # the seed; with several it is the one the walk could have used.
        profiles, cursor = [], None
        for idx, hop in enumerate(p["hops"]):
            if idx == 0:
                found = []
                for s in seeds:
                    found = index.get((s, hop["to"])) or []
                    if found:
                        break
            else:
                found = index.get((cursor, hop["to"])) or []
            if found:
                # The strongest measured profile on this hop. Sorting by
                # absolute peak beta picks the channel the estimate is most
                # confident about, not the one that happens to be first.
                found.sort(key=lambda r: -abs(r.get("peak_beta") or 0.0))
                profiles.append(found[0])
            cursor = hop["to"]

        onsets = [r["onset"] for r in profiles if r.get("onset") is not None]
        # **Timing belongs to the target only when every leg of the route is
        # measured.** A two-hop route A -> B -> C whose first leg is measured
        # and whose second is not describes when B moves, and reporting it
        # against C silently attributes B's timing to a node nobody has
        # measured the arrival at. Measured on the store this is the common
        # case rather than the corner one: only 1,479 of 17,742 `transmits_to`
        # edges carry a value at all - the rest are fits that failed their
        # family - so most multi-hop routes have exactly one measured leg.
        complete = len(onsets) == len(p["hops"])
        composed = len(onsets) if complete else 0
        entry = {
            "target": p["target"],
            "code": p["code"],
            "node_type": p["node_type"],
            "label": p["label"],
            "depth": p["depth"],
            "route": propagate.sentence(p),
            "hops": p["hops"],
            "weakest": p["weakest"],
            "has_suggested": p.get("has_suggested"),
            "suggested_by": p.get("suggested_by"),
            # How many legs were measured, and whether they form an unbroken
            # chain to the target. A route can have measured legs and still
            # carry no timing, and the reader is entitled to see both facts.
            "measured_hops": len(profiles),
            "complete_chain": complete,
            "profiles": profiles,
        }
        if composed == 0:
            entry["timing"] = None
            entry["timing_note"] = (
                "a channel exists and nobody has measured its timing, so none "
                "is reported"
                if not profiles else
                "%d of this route's %d legs are measured and the rest are not, "
                "so no timing is reported: the measured legs say when an "
                "intermediate node moves, which is not when this one does"
                % (len(profiles), len(p["hops"])))
        elif composed == 1:
            r = profiles[0]
            entry["timing"] = {"onset": r["onset"], "peak": r["peak"],
                               "decay": r["decay"], "composed": 1}
            entry["timing_note"] = r.get("sentence") or (
                "one measured profile, reported as estimated")
        else:
            entry["timing"] = {"onset": sum(onsets), "peak": None,
                               "decay": None, "composed": composed}
            entry["timing_note"] = (
                "composed from %d measured profiles, so this is the EARLIEST "
                "PLAUSIBLE onset - a bound saying 'not before this', not a "
                "forecast. Peak and decay are not composed at all, because "
                "adding two decay rates is not an estimate of anything"
                % composed)
        reached.append(entry)

    # Soonest first, and everything unmeasured after everything measured - the
    # same posture `transmission.flatten` takes, for the same reason: there is
    # nothing to rank an unmeasured route by.
    def key(e):
        t = e.get("timing")
        return (0, t["onset"]) if t else (1, e["depth"])
    reached.sort(key=key)

    measured = sum(1 for e in reached if e.get("timing"))
    return {
        "seeds": given,
        "seeds_resolved": len(seeds),
        "seeds_note": ("seeds are resolved down the containment hierarchy to "
                       "the series-level nodes that actually carry measured "
                       "channels; that descent is not charged to the depth "
                       "budget, so `max_depth` measures transmission rather "
                       "than the cost of getting into the graph"),
        "reached": reached,
        "measured": measured,
        "unmeasured": len(reached) - measured,
        "max_depth": max_depth,
        "note": ("ordering is by measured onset where one exists. No effect "
                 "SIZE is reported at any depth: a shock has no magnitude "
                 "here, because turning one into a downstream response would "
                 "need a per-pair elasticity the store does not hold. "
                 "Coefficients are never multiplied along a path"),
        "depth_note": ("bounded at %d hops - every extra hop multiplies "
                       "plausible-looking routes, and a connected graph will "
                       "always find a way from anything to anything if it is "
                       "allowed to walk far enough" % max_depth),
    }


def for_series(con, series_ids, **kw):
    """The same engine, seeded from series rather than from nodes.

    What a canvas has is anchors, and what the graph has is entities, so the
    hop between them belongs here rather than in every caller.
    """
    seeds = []
    for sid in series_ids or []:
        for n in ontology.nodes_for_series(con, sid):
            if n["node_id"] not in seeds:
                seeds.append(n["node_id"])
    if not seeds:
        return {"seeds": [], "reached": [], "measured": 0, "unmeasured": 0,
                "note": ("none of these series is attached to the entity "
                         "graph, so there is nothing to propagate along. They "
                         "need a `located_in` or `measures` link first - run "
                         "tools/link_series_to_nodes.py")}
    return run(con, seeds, **kw)
