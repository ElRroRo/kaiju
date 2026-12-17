"""One answer to "what does this series transmit to", for every surface.

**There were three of these and they disagreed.** `server.py` built a
transmission block inside `/api/dossier` that the frontend never reads,
`server.py` built a richer one at `/api/transmission` that it does, and
`mcp.py` built a third for agents that is thinner than both. The agent copy
returned layer NAMES where the browser draws a curve, so an agent could not see
what a human sees, and its docstring promised fitted profiles it never
returned.

**And it answered `{}` for almost everything.** All three copies opened with

    if e["node_type"] != "sector":
        continue

which is correct for an input-output coefficient and wrong for the store, where
342 of 15,144 series reach a `supplies_to` edge. United States headline CPI -
the single most watched number the store holds - returned empty upstream, empty
downstream and a note about basis years that did not apply to it. A price index
has no supply chain, which is true, and the conclusion drawn from it was that a
price index has no transmission, which is not.

So this module resolves a series to **every** kind of channel the graph holds
and says which kind each row came from:

    supplies_to   an input-output coefficient, sourced, with a basis year
    transmits_to  a directed lagged response between macro indicators, measured
    responds_to   a response to an identified external shock, measured
    exposed_to    a symmetric co-movement, measured, and labelled as symmetric

A series that reaches none of them gets a sentence saying what it does measure
and what would have to be true for it to have a channel - never an empty
object.

Pure ASCII by project convention.
"""

import json
import re

from . import ontology, viz

# Channel kinds in the order a reader should meet them: a sourced structural
# coefficient first, then a measured directed response, then a symmetric
# co-movement, which is the weakest claim and is last on purpose.
KINDS = ("supplies_to", "transmits_to", "responds_to", "exposed_to")

# How many rows of each kind and direction to return. The browser slices to
# five; an agent is given more because it can filter, and the cap exists so a
# well-connected node cannot blow the response budget.
LIMIT = 12


def _detail(raw):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


# Which side of a stored `detail` blob is the FAR end of the row. `macro.py`
# writes the edge as `x -> y` (`transmits_to`) or `shock -> y` (`responds_to`),
# and `promote_relationships.py` writes `a -> b` (`exposed_to`), so a
# downstream row is looking at the second of each pair and an upstream row at
# the first.
_FAR = {"downstream": ("y", "b"), "upstream": ("x", "a")}
_NEAR = {"downstream": ("x", "a"), "upstream": ("y", "b")}


# FIGARO writes whose bill a coefficient is a share of, in ISO2, and it is
# the only place the direction of a supply row is spelled out.
_BILL_OWNER = re.compile(r"share of ([A-Z]{2})'s")


def _supply_sentence(direction, value, basis, places):
    """What a `supplies_to` row MEANS, in words, on the row itself.

    This channel is the one that names only a place, and correctly so: a
    country-to-country input-output coefficient is not a measurement of any
    indicator. It is a share of a whole intermediate input bill - "everything,
    in aggregate" - which is why there is no series to name, no p-value and no
    curve.

    But the reader was left to work that out from a grey basis line while the
    headline said "Austria" and a number said 0.101. The estimated channels
    put their meaning in the row; this one can too.

    The bill always belongs to the TARGET of the edge, which is the far end
    downstream and the near end upstream - so the sentence has to differ by
    direction or it states the relationship backwards.
    """
    if value is None:
        return None
    pct = "%.1f%%" % (100.0 * value)
    if direction == "downstream":
        return "takes %s of its intermediate input bill from here" % pct
    owner = None
    m = _BILL_OWNER.search(basis or "")
    if m:
        iso3 = viz.ISO2_TO_ISO3.get(m.group(1)) or m.group(1)
        owner = (places or {}).get(iso3) or iso3
    return ("supplies %s of %s's intermediate input bill"
            % (pct, owner or "this economy"))


def _about(d, kind, direction):
    """Which of the CALLER'S OWN series this row is actually about.

    A series resolves to its family group and the group resolves back to every
    series representing it, so one question can walk out of six different
    nodes at once. Six real, distinct responses to US policy uncertainty - one
    per German price series - all rendered as the same row, because the row
    only ever named the far end. They were indistinguishable on screen and
    looked like the same edge repeated six times.

    Returns None where the near side is not a series: a reader looking down
    from a shock already knows which shock they are holding.
    """
    macro_side, pair_side = _NEAR.get(direction, ("x", "a"))
    if kind == "transmits_to":
        return d.get("%s_title" % macro_side)
    if kind == "responds_to":
        # The edge is shock -> outcome, so the near side is a series only when
        # the reader is the outcome looking back at what moved it.
        return d.get("y_title") if direction == "upstream" else None
    if kind == "exposed_to":
        return d.get("%s_title" % pair_side) or d.get("%s_series" % pair_side)
    return None


def _country_names(con):
    """`{ISO3: name}` for every country node, for naming the far end of a row.

    26 of 285 country nodes carry no name beyond their own code - 21 of them
    the ISO2 duplicates the convergence family already excludes as a graph
    defect - so this is a lookup with holes, and a hole falls back to the code
    rather than inventing a country.
    """
    return {c: (l or c) for c, l in con.execute(
        "SELECT code, label FROM node WHERE node_type = 'country'").fetchall()}


def _measures(d, kind, direction, label, code, places=None):
    """What the far end of this row actually MEASURES, not just where it is.

    The information was already being written and thrown away. `macro.py`
    stores `x_title`/`y_title` on every fitted macro edge and
    `promote_relationships.py` stores `a_family`/`b_family` on every country
    co-movement - and `_row` returned `node.label`, which for a country node
    is the country and nothing else. So a reader asking what German policy
    uncertainty transmits to was answered "France", which is a place, not a
    quantity, and is the complaint this function exists to end.

    Falls back to the node label and then to the code. A row whose far end
    genuinely has no recorded measurement says the place rather than inventing
    a quantity for it.
    """
    macro_side, pair_side = _FAR.get(direction, ("y", "b"))
    if kind in ("transmits_to", "responds_to"):
        # The node label is "<place> <family> - <title>". The title alone is
        # what the reader asked for, but only when it says where it is:
        # Eurostat and IMF titles end in a country, FRED titles do not, and
        # "CPI, all urban consumers" with the place stripped off would be a
        # worse row than the one being replaced.
        title = d.get("%s_title" % macro_side)
        if title:
            place = (code or "").split(".", 1)[0]
            name = (places or {}).get(place)
            said = (place and place.upper() in title.upper()) or                    (name and name.upper() in title.upper())
            if place and len(place) <= 3 and not said:
                return "%s - %s" % (name or place, title)
            return title
    here = (places or {}).get(label) or label or code
    if kind == "exposed_to":
        fam = d.get("%s_family" % pair_side)
        if fam:
            return "%s - %s" % (here, fam)
    return here


def _text(d, field, pool):
    """The prose behind `<field>_ref`, or the inline value on an older edge."""
    if d.get(field) is not None:
        return d.get(field)
    key = d.get(field + "_ref")
    if key is None or not pool:
        return None
    raw = pool.get(key)
    if raw is None:
        return None
    if raw.startswith("{"):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def _row(code, label, value, basis, kind, direction, detail_raw, layer,
         places=None, pool=None):
    d = _detail(detail_raw) or {}
    shape = d.get("shape") or {}
    return {
        "code": code,
        "label": label,
        # What the far end measures. `label` is kept beside it rather than
        # overwritten: an agent that has been reading `label` keeps working,
        # and the two differ in a way worth being able to see.
        "measures": _measures(d, kind, direction, label, code, places),
        # Which of the caller's own series this row walked out of. Without it,
        # a group query returns rows that are genuinely different edges and
        # look identical.
        "about": (_supply_sentence(direction, value, basis, places)
                  if kind == "supplies_to" else _about(d, kind, direction)),
        "kind": kind,
        "direction": direction,
        "layer": layer,
        "value": value,
        "basis": basis,
        "reach": ontology.reach_bucket(value) if kind == "supplies_to" else None,
        # The profile, in full, for every surface. The browser draws it; an
        # agent can read the same numbers rather than a list of layer names.
        "betas": d.get("betas"),
        "p_per_horizon": d.get("p_per_horizon"),
        "n_per_horizon": d.get("n_per_horizon"),
        "horizons": d.get("horizons"),
        "onset": shape.get("onset"),
        # A design decision, amended: the peak horizon is carried as a sortable
        # handle. The sentence below remains the claim.
        "peak": shape.get("peak"),
        "decay": shape.get("decay"),
        "peak_beta": shape.get("peak_beta"),
        "sentence": shape.get("sentence"),
        "survived_fdr": d.get("survived_fdr"),
        "q": d.get("q"),
        "family_size": d.get("family_size"),
        "family_correction": d.get("family_correction"),
        "units": d.get("units"),
        "mechanical": d.get("mechanical"),
        "contemporaneous_r": d.get("contemporaneous_r"),
        "window_from": d.get("window_from"),
        "window_to": d.get("window_to"),
        "estimated_as_of": d.get("estimated_as_of"),
        # Resolved from the pool. An edge written before interning still
        # carries the prose inline, so both are read and the older one wins
        # nothing - a rewind must resolve what an edge meant when it was
        # written, whichever way it was stored.
        "method": _text(d, "method", pool),
        "provenance": _text(d, "provenance", pool),
        "proposed_by": d.get("proposed_by"),
        "verdict": d.get("verdict"),
    }


def _edges(con, node_ids, kind, limit=LIMIT, places=None, pool=None):
    """Both directions of one channel kind, off any of these nodes."""
    if not node_ids:
        return [], []
    marks = ",".join("?" for _ in node_ids)
    tbl = ontology.live_table(con)
    out = []
    for direction, mine, theirs in (("downstream", "source_id", "target_id"),
                                    ("upstream", "target_id", "source_id")):
        rows = con.execute(
            "SELECT n.code, n.label, e.value, e.basis, e.detail, e.layer "
            "FROM %s e LEFT JOIN node n ON n.node_id = e.%s "
            "WHERE e.%s IN (%s) AND e.edge_type = ? "
            "  AND e.superseded_at IS NULL "
            # A fitted edge that failed its family carries a null value and a
            # verdict. It is kept and ordered last, because "asked and found
            # nothing" is a different answer from "never asked" and the reader
            # is entitled to tell them apart.
            "ORDER BY e.value IS NULL, abs(e.value) DESC, "
            "e.source_id, e.target_id, e.layer LIMIT ?"
            % (tbl, theirs, mine, marks),
            list(node_ids) + [kind, limit]).fetchall()
        out.append([_row(c, l, v, b, kind, direction, d, y, places, pool)
                    for c, l, v, b, d, y in rows])
    return out[0], out[1]


def _expand(con, node_ids):
    """Add the representatives of any group node these ids include.

    **A group node holds no channels of its own, and that is deliberate.** The
    profile is estimated between two SERIES and the edge has to hang off the
    series or the layer loses what it was about - which is precisely the
    information the old country-collapsed edge threw away. But the reader
    almost never arrives holding a representative: `CPIAUCNS` is a twin of
    whichever series came to stand for United States prices, so it can never be
    one itself, and the complaint that started this work was `CPIAUCNS`
    returning nothing.

    So a series resolves to its group, and the group resolves to the series
    that speak for it. What the reader is shown is what their family transmits
    to, which is the true answer to "what does US inflation reach" and is a
    great deal more use than an empty object.
    """
    if not node_ids:
        return []
    marks = ",".join("?" for _ in node_ids)
    rows = con.execute(
        "SELECT source_id FROM %s WHERE target_id IN (%s) "
        "AND edge_type = 'member_of' AND superseded_at IS NULL"
        % (ontology.live_table(con), marks),
        list(node_ids)).fetchall()
    out = list(node_ids)
    for (src,) in rows:
        # Only indicator representatives. A country node is `member_of`-ed by
        # every one of its states, and pulling fifty states' channels into a
        # question about one series is the fan-out `propagate.py` already
        # refuses by name.
        if src.startswith("indicator:") and src not in out:
            out.append(src)
    return out


def for_series(con, series_id, limit=LIMIT):
    """Every channel this series reaches, by kind, with why if there are none.

    Resolves through the entity graph rather than through one node type. A
    series attached only to a country still reaches its macro indicator group,
    and a series that is not itself a representative still reaches the group it
    belongs to - which is the whole reason the group tier exists.
    """
    nodes = ontology.nodes_for_series(con, series_id)
    ids = _expand(con, [n["node_id"] for n in nodes])
    places = _country_names(con)
    pool = ontology.texts(con)
    channels, total = {}, 0
    for kind in KINDS:
        down, up = _edges(con, ids, kind, limit, places, pool)
        if down or up:
            channels[kind] = {"downstream": down, "upstream": up}
            total += len(down) + len(up)

    out = {
        "series_id": series_id,
        # Carries the LABEL now, not only the code. This is the one place the
        # reader is told how a row was reached: an input-output row about
        # Austria is on the screen because Germany-the-economy supplies
        # Austria, not because a policy-uncertainty index does, and stating
        # that once for the panel is cheaper and clearer than repeating it on
        # every row.
        "attached_to": [{"code": n["code"], "type": n["node_type"],
                         "label": n.get("label"),
                         "role": n.get("role")} for n in nodes],
        "reached_through": _reached(nodes),
        "channels": channels,
        "applies": bool(total),
        "kinds": {
            "supplies_to": ("[sourced] an input-output coefficient with a "
                            "basis year; a share of an input bill, never a "
                            "measured pass-through"),
            "transmits_to": ("[MEASURED] a directed lagged response between "
                             "macro indicators, in standard deviations, with "
                             "onset, peak and decay"),
            "responds_to": ("[MEASURED] a response to an externally identified "
                            "shock"),
            "exposed_to": ("[MEASURED] a SYMMETRIC co-movement - it carries no "
                           "direction and must not be read as one"),
        },
        "note": ("a coefficient is sourced and carries its basis year; a "
                 "profile is measured and carries its FDR verdict; the peak "
                 "horizon is a sort key and the sentence is the claim"),
    }
    if not total:
        out["note"] = _why_nothing(con, nodes)
    return out


def _reached(nodes):
    """One sentence naming what this series is attached to, in reading order.

    Country first, then the indicator family, then the series' own node -
    which is the order a channel row inherits its edges in.
    """
    if not nodes:
        return None
    order = {"country": 0, "region": 0, "sector": 1, "commodity": 1,
             "currency": 2, "indicator": 3, "shock": 4}
    seen, out = set(), []
    for n in sorted(nodes, key=lambda n: order.get(n["node_type"], 9)):
        name = n.get("label") or n["code"]
        code = n.get("code") or ""
        kind = n["node_type"]
        # An indicator node's label repeats its own group: the family node is
        # "DEU sentiment" and the series node beneath it is
        # "DEU sentiment - Economic Policy Uncertainty, Germany". Printing both
        # in full says "DEU sentiment" twice in one line.
        if kind == "indicator":
            kind = "series" if code.count(".") >= 2 else "indicator family"
            if " - " in name:
                name = name.split(" - ", 1)[1]
        if name in seen:
            continue
        seen.add(name)
        out.append("%s (%s)" % (name, kind))
    return " - ".join(out)


def _why_nothing(con, nodes):
    """The sentence a series with no channel gets instead of an empty object."""
    if not nodes:
        return ("This series is not attached to the entity graph at all, so "
                "there is nothing to transmit along. It needs a "
                "`located_in` or `measures` link before any channel can "
                "exist - run tools/link_series_to_nodes.py.")
    where = ", ".join("%s (%s)" % (n["code"], n["node_type"]) for n in nodes)
    types = {n["node_type"] for n in nodes}
    if "sector" in types:
        return ("Attached to %s, but no input-output edge reaches it - either "
                "the sector is outside the economies built so far, or no "
                "series measures the other end. Run tools/build_io_edges.py."
                % where)
    if types <= {"country", "region"}:
        return ("Attached to %s only, which places this series but does not "
                "say what it measures. A macro channel needs it to be one of "
                "the series representing an indicator family for that economy, "
                "or to belong to a family group that has been estimated - run "
                "the macro layer for this frequency." % where)
    return ("Attached to %s, and no channel of any kind has been estimated "
            "for those entities yet." % where)


def flatten(payload, kind=None, sort_by="peak"):
    """One list of rows across kinds, for a table that wants to sort by lag.

    A design decision as amended: `peak` is a handle a reader may sort and filter on,
    and the row still reads as a sentence. Rows with no surviving profile sort
    last whatever the key, because there is nothing to rank them by.
    """
    rows = []
    for k, sides in (payload.get("channels") or {}).items():
        if kind and k != kind:
            continue
        for side in ("upstream", "downstream"):
            rows.extend(sides.get(side) or [])
    def key(r):
        v = r.get(sort_by)
        if v is None:
            return (1, 0)
        return (0, -abs(v) if sort_by != "peak" else v)
    return sorted(rows, key=key)
