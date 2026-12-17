"""Everything Kaiju holds about one entity, assembled and never scored.

`/api/dossier` is series-first. There has never been a page for a country, and
a country is how an investment researcher actually arrives at a question.

**This module composes. It resolves nothing itself.** That restriction is the
whole design, and it is not fastidiousness - it is the lesson the repository
already paid for. `transmission.py` exists because the same question had three
implementations that disagreed: one inside `/api/dossier` the frontend never
read, one at `/api/transmission` that it did, and a third for agents that was
thinner than both and returned layer names where the browser drew a curve. An
entity page is *precisely* the shape of thing that grows a fourth. So every
block below is a call into the module that owns that question, and where
something is missing the answer is to fix the owner, never to compute it here.

**There is no score.** A country page invites a headline number, and that slope
is exactly the one that produced worldmonitor's Country Instability Index: 40%
baseline risk plus 20% unrest plus 20% security activity plus 20% information
velocity, five hand-picked weights producing a 0-100 that cannot be checked,
cannot be wrong, and reads as authoritative. Kaiju holds better inputs than
that and would produce a more convincing version of the same unfalsifiable
thing.

What sits at the top of this page instead is the **convergence test** - which
has a p-value, a stated family, a named comparison set, and the ability to say
plainly that nothing is happening here. A test can be wrong. That is the point.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import (anomaly, calendar as _cal, chokepoints, credibility as _cred,
               ontology, read, scenario, transmission, vault)

# Node types with enough attached series to say anything. Measured on the
# store: 207 countries and 51 indicators carry eight or more series, against
# two commodities and sixteen sectors - and firms carry NONE at all, so a firm
# page would be edges with nothing underneath them.
DENSE_TYPES = ("country", "indicator", "commodity", "region", "sector")
SERIES_LIMIT = 200


def _attached(con, node_id, as_of):
    # As of the dossier's date: a closed link is not an attachment today, and
    # a link made after a rewound date was not one then.
    as_of = as_of or _dt.date.today()
    rows = con.execute(
        "SELECT series_id, role FROM series_link WHERE node_id = ? "
        "AND valid_from <= ? AND valid_to > ?",
        [node_id, as_of, as_of]).fetchall()
    return {int(sid): role for sid, role in rows}


def dossier(node_id, as_of=None, scan=None, con=None):
    """Assemble one entity. `scan` is reused when the caller already has one.

    A scan is thirty seconds cold, and the entity page needs it only to filter
    tiles to this entity. A caller that has just rendered the home screen has
    one in hand, and re-running it here would be the most expensive way
    possible to learn what is already in memory.
    """
    as_of = as_of or _dt.date.today()
    own = con is None
    con = con or ontology.connect()
    try:
        node = con.execute(
            "SELECT node_id, node_type, code, label FROM node "
            "WHERE node_id = ?", [node_id]).fetchone()
        if not node:
            return None
        _nid, ntype, code, label = node
        links = _attached(con, node_id, as_of)

        cat = {c["series_id"]: c for c in read.catalog(limit=100000)}
        series = []
        for sid, role in sorted(links.items()):
            meta = cat.get(sid)
            if not meta:
                continue
            series.append({"series_id": sid, "role": role,
                           "source": meta.get("source"),
                           "code": meta.get("source_code"),
                           "title": meta.get("title"),
                           "freq": meta.get("freq"),
                           "unit": meta.get("unit")})

        scan = scan if scan is not None else anomaly.scan(as_of=as_of)
        mine = set(links)

        # --- the test that leads the page, from the convergence family ------
        conv = None
        for t in ((scan.get("families") or {}).get("convergence") or {}).get(
                "tiles") or []:
            if t.get("node_id") == node_id:
                conv = t
                break
        conv_block = (scan.get("families") or {}).get("convergence") or {}

        # --- what moved here, from the scan already run ---------------------
        tiles = [t for t in (scan.get("tiles") or [])
                 if t.get("series_id") in mine]
        other = {}
        for name, block in (scan.get("families") or {}).items():
            if name == "convergence":
                continue
            hits = [t for t in (block.get("tiles") or [])
                    if t.get("series_id") in mine]
            if hits:
                other[name] = {"tiles": hits,
                               "fdr_significant": block.get("fdr_significant"),
                               "tested": block.get("tested"),
                               "unit": block.get("unit")}

        # --- channels, from the ONE resolver ---------------------------------
        # Seeded from this entity's series rather than resolved here. The
        # temptation to walk `edge_layer` directly from `node_id` is exactly
        # how the fourth implementation would start.
        channels = None
        if series:
            channels = transmission.for_series(con, series[0]["series_id"])
        onward = scenario.run(con, [node_id], max_depth=2, max_paths=40)

        # --- the release calendar, per series --------------------------------
        dates_by_id = read.recent_dates(sorted(mine), as_of, max_points=60)
        overdue, discontinued = [], []
        for sid, dates in dates_by_id.items():
            if not dates:
                continue
            exp = _cal.expectation(dates, as_of=as_of)
            if not exp.get("known"):
                continue
            meta = cat.get(sid) or {}
            row = {"series_id": sid, "code": meta.get("source_code"),
                   "title": meta.get("title"),
                   "last_ref_date": exp["last_ref_date"],
                   "days_late": exp["days_late"]}
            if exp.get("apparently_discontinued"):
                discontinued.append(row)
            elif exp.get("overdue"):
                overdue.append(row)
        overdue.sort(key=lambda r: -r["days_late"])
        discontinued.sort(key=lambda r: -r["days_late"])

        # --- contested series, from the module that refuses to adjudicate ----
        contested = []
        ccon = _cred.connect()
        try:
            flags = {(a["source"], a["source_code"]): a
                     for a in _cred.all_annotations(ccon)}
        finally:
            ccon.close()
        for s in series:
            f = flags.get((s["source"], s["code"]))
            if f:
                contested.append(dict(s, credibility=f))

        # --- geography, where the entity is a country ------------------------
        straits = chokepoints.for_country(code) if ntype == "country" else []

        notes = []
        try:
            notes = vault.prior_notes([label or code], limit=6)
        except Exception:
            notes = []

        return {
            "node_id": node_id,
            "node_type": ntype,
            "code": code,
            "label": label,
            "as_of": as_of.isoformat(),
            "dense_enough": ntype in DENSE_TYPES,
            "convergence": {
                "tile": conv,
                "tested": conv_block.get("tested"),
                "fdr_significant": conv_block.get("fdr_significant"),
                "said": (conv.get("why") if conv else
                         "nothing converged here this period - this entity's "
                         "series did not move together more than comparable "
                         "entities of its type did"),
            },
            "series": series[:SERIES_LIMIT],
            "n_series": len(series),
            "moved": tiles,
            "other_families": other,
            "channels": channels,
            "onward": onward,
            "calendar": {"overdue": overdue[:20],
                         "total_overdue": len(overdue),
                         "discontinued": discontinued[:20],
                         "total_discontinued": len(discontinued)},
            "contested": contested,
            "chokepoints": straits,
            "prior_notes": notes,
            "standing": (
                "this page is an assembly, not a score. Every block is "
                "produced by the module that owns that question and carries "
                "its own provenance. There is deliberately no composite "
                "number: the convergence test at the top can say nothing is "
                "happening, which a blended index cannot"),
        }
    finally:
        if own:
            con.close()


def listing(con=None, limit=400):
    """Entities worth opening a page for, densest first."""
    own = con is None
    con = con or ontology.connect()
    try:
        rows = con.execute("""
            SELECT n.node_id, n.node_type, n.code, n.label, count(sl.series_id) c
            FROM node n JOIN series_link sl ON sl.node_id = n.node_id
            WHERE n.node_type IN (%s) AND sl.valid_to > current_date
            GROUP BY 1,2,3,4 HAVING c >= 8
            ORDER BY c DESC LIMIT ?"""
            % ",".join("'%s'" % t for t in DENSE_TYPES), [limit]).fetchall()
    finally:
        if own:
            con.close()
    return [{"node_id": a, "node_type": b, "code": c, "label": d, "series": e}
            for a, b, c, d, e in rows]


_orig_dossier = dossier
