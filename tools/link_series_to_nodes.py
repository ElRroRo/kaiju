"""Attach series to entities. The design's many-to-many attachment.

The spine is series-first and the graph is **an overlay grown by use** (locked
decision 2), so this is deliberately a small, rerunnable script rather than
something ingest does. It links what can be linked *by construction* - where a
source's own identifier already carries a country or a NACE industry - and
leaves everything else unlinked rather than guessing.

Two roles are used:
  `measures`   the series measures activity of this entity (industrial
               production of German motor vehicles measures sector DE.C29)
  `located_in` the series belongs to this place

Attachments are bitemporal, so a later reclassification adds a row rather than
rewriting one - the same reason entity IDs are immutable.

Usage:  python tools/link_series_to_nodes.py
"""

import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import (chokepoints, commodities, crosswalk,          # noqa: E402
                   currencies, ontology, read, viz)

# G.17 writes the industry code into the title, not the identifier:
#   "Industrial Production: Manufacturing: Motor Vehicles (NAICS = 3361T3)"
NAICS_IN_TITLE = re.compile(r"NAICS\s*=\s*([0-9A-Za-z\-]+)")

# The national aggregates carry no NAICS code because they *are* the roll-up,
# and one of them is load-bearing: the design's identification step needs a
# country's total-manufacturing series to strip the common cycle out of a
# sector shock. Without `US.C` attached, every American edge would be gated in
# and then skipped as unidentifiable - which looks exactly like no data.
FRED_AGGREGATES = {
    "IPMAN": ("US.C", "Industrial production, total manufacturing, US"),
}

# US states, so DOL's weekly claims panel joins the graph as regions.
US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI",
    "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN",
    "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH",
    "OK", "OR", "PA", "PR", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA",
    "VI", "WA", "WV", "WI", "WY",
}


# The roles that say "this series measures this sector". A series may hold
# several - one aggregate and several details - but only one set at a time.
SECTOR_ROLES = ("measures", "measures_partial", "measures_detail")
# `located_in` says where a series is. Normalising country nodes to ISO3 left
# the old ISO2 attachment live beside the new one, so a series was "in" both
# `US` and `USA` - which put the United States on the map twice and made its
# shade depend on how many spellings it has.
PLACE_ROLES = ("located_in",)

# Sources whose every series belongs to one country. Stated rather than parsed,
# because parsing `PAR_10Y` or `CORN, GRAIN - PRODUCTION` for a country would
# be inventing one.
WHOLE_SOURCE_COUNTRY = {
    "eia": "USA", "usda": "USA", "gsw": "USA", "ofr": "USA",
    "treasury": "USA", "cftc": "USA", "fred": "USA",
    "tcmb": "TUR", "snb": "CHE", "bundesbank": "DEU",
}

# Sources with genuinely no country, recorded so their absence from the map is
# a decision rather than an oversight. A chokepoint is not a place you can
# shade; a global credit index and an ENSO anomaly are not either.
DELIBERATELY_UNPLACED = {
    "ice_cds": "global credit indices, not national",
    "noaa_enso": "an ocean anomaly, not a country",
    "ecb": "euro-area reference rates; the area is not a map country",
}

# Sources whose codes are `<ISO3>.<CONCEPT>` and whose aggregates are not
# countries. Kept as a set rather than one string so a second uncertainty
# publisher does not need a second branch.
UNCERTAINTY_SOURCES = ("epu", "wui")

# A code prefix that is deliberately NOT a country. Counted and reported on
# its own line, because an aggregate with no place is a decision and belongs
# nowhere near the count of series that failed to find one.
#
# The old `DELIBERATELY_UNPLACED["epu_global"]` entry was keyed by a source id
# that has never existed, so it printed unconditionally and matched nothing.
NON_COUNTRY_PREFIXES = {
    "GLB": "a global aggregate, with no single country",
    "GRP": "an income-group or regional aggregate, with no single country",
}


def _map_places():
    """ISO3 codes and country names the map can actually draw.

    Read from the vendored geometry rather than hardcoded, because the only
    codes worth minting a country node for are the ones the map can shade. It
    is also what keeps the IMF's group aggregates - `G001`, `W00`, `EZB` -
    from quietly becoming countries.

    Returns the name index BOTH ways. Placing a series needs name -> code;
    naming a node that only ever had its own code needs code -> name, and
    building it here keeps the geometry file read once.
    """
    import json
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(here, "static", "vendor", "geo", "world-50m.json")
    iso3, by_name, by_code = set(), {}, {}
    try:
        doc = json.load(io.open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return iso3, by_name, by_code
    for f in doc.get("features", []):
        p = f.get("properties") or {}
        code, name = p.get("code"), p.get("name")
        if code and len(code) == 3:
            iso3.add(code)
            if name:
                by_name[name.strip().lower()] = code
                by_code[code] = name.strip()
    return iso3, by_name, by_code


def _retire_unmade(con, made, roles_tuple=SECTOR_ROLES, node_types=("sector",)):
    """Close every live attachment of these roles this run did not re-make."""
    pairs = [(int(sid), node) for sid, nodes in made.items() for node in nodes]
    con.execute("DROP TABLE IF EXISTS _made")
    con.execute("CREATE TEMP TABLE _made (series_id INTEGER, node_id VARCHAR)")
    if pairs:
        con.executemany("INSERT INTO _made VALUES (?,?)", pairs)
    roles = ", ".join("'%s'" % r for r in roles_tuple)
    types = ", ".join("'%s'" % t for t in node_types)
    # Scoped to SECTOR nodes. `measures` is also the role SNB's FX series use
    # against a `currency` node, and retiring by role alone would have quietly
    # unhooked every one of them - a linker that silently drops a whole source
    # looks exactly like a linker that worked.
    where = ("""
        role IN (%s) AND valid_to > current_date
          AND node_id IN (SELECT node_id FROM node WHERE node_type IN (%s))
          AND NOT EXISTS (SELECT 1 FROM _made m
                          WHERE m.series_id = series_link.series_id
                            AND m.node_id = series_link.node_id)"""
             % (roles, types))
    n = con.execute("SELECT count(*) FROM series_link WHERE" + where).fetchone()[0]
    con.execute("UPDATE series_link SET valid_to = current_date WHERE" + where)
    con.execute("DROP TABLE IF EXISTS _made")
    return n


MAP_ISO3, MAP_NAMES, MAP_BY_ISO3 = set(), {}, {}


def _country(con, code, label=None):
    """Mint (or find) a country node, keyed by ISO3 and nothing else.

    Two spellings of one country is two entities, and a design decision is explicit
    that an entity has one identity. ISO3 wins because it is what the map
    shades, so a node's code and its shape are the same string.
    """
    c = (code or "").strip().upper()
    if len(c) == 2:
        c = viz.ISO2_TO_ISO3.get(c) or ""
    if c not in MAP_ISO3:
        return None
    return ontology.upsert_node(con, "country", c, label or c)


# The tail of a World Bank title cut at its last comma: "Korea, Rep." became
# "Rep.", and "Hong Kong SAR, China" became "China" - which put Hong Kong and
# Macao in the graph under China's name. These are fragments, not names.
_FRAGMENTS = {"Rep.", "The", "RB", "Dem. Rep.", "Arab Rep.", "Islamic Rep.",
              "Fed. Sts.", "Fed. Rep.", "Dem. People's Rep.", "SAR"}


def _fragment(code, label):
    return (label in _FRAGMENTS or (label == "China" and code != "CHN")
            or (label.endswith(".") and len(label) < 20))


def _name_countries(con, names):
    """Give a country node its name where it only ever had its own code.

    `ontology.upsert_node` is create-once, and several call sites mint a
    country with `label=code` because that is all they hold -
    `promote_relationships.py` does it for both ends of every fitted
    co-movement. The node then keeps that label forever, so a transmission row
    reads "TWN" and a map tooltip reads "TWN -> USA".

    **Only three-letter codes are named.** The store also carries ISO2
    duplicates of about twenty European countries - a graph defect the
    convergence family already excludes by hand and which wants a migration,
    not a cosmetic pass. Naming `DE` "Germany" beside `DEU` "Germany" would
    make one defect into two identical rows in the entity picker.
    """
    rows = con.execute(
        "SELECT code, label FROM node WHERE node_type = 'country' "
        "AND length(code) = 3").fetchall()
    fixed = 0
    for code, label in rows:
        if not (label is None or label == code or _fragment(code, label)):
            continue
        name = names.get(code)
        if not name or name == code:
            continue
        con.execute("UPDATE node SET label = ? WHERE node_id = ?",
                    [name, "country:" + code])
        fixed += 1
    return fixed


def main():
    global MAP_ISO3, MAP_NAMES, MAP_BY_ISO3
    MAP_ISO3, MAP_NAMES, MAP_BY_ISO3 = _map_places()
    con = ontology.connect()
    cat = read.catalog(limit=100000)
    linked = {"sector": 0, "sector_partial": 0, "country": 0, "region": 0,
              "currency": 0}
    # An attachment to a sector that has no edges is a link to nowhere, so a
    # target is checked against the industries the I-O build actually produced
    # rather than against every node that has ever existed. A superseded basis
    # leaves its old nodes behind, and matching those would attach a series to
    # a page with nothing on it. Every unmapped or unmatched code is counted
    # and reported: a linker that silently drops half a release looks exactly
    # like a linker that worked.
    live = con.execute("""
        SELECT DISTINCT n.code FROM node n
        WHERE n.node_type = 'sector' AND EXISTS (
            SELECT 1 FROM edge_layer e
            WHERE (e.source_id = n.node_id OR e.target_id = n.node_id)
              AND e.edge_type = 'supplies_to' AND e.superseded_at IS NULL)
        """).fetchall()
    by_country = {}
    for (code,) in live:
        geo, _, ind = code.partition(".")
        if ind:
            by_country.setdefault(geo, set()).add(ind)
    unmapped, missing_node, unplaced = {}, {}, {}
    aggregates = {}
    # Many series land on one sector node: G.17 publishes 248 NAICS-coded
    # indexes that resolve onto about thirty NACE industries, so `US.C29` is
    # claimed by motor vehicles, by motor vehicle bodies and by parts at once.
    # Collected here and resolved in one pass afterwards.
    contenders = {}
    # Every sector attachment this run makes, from any source. What is not in
    # here at the end is retired.
    made = {}
    # The same, for places.
    placed = {}

    # Total manufacturing is not a routing target and must not be treated as
    # one. The I-O table has no bare `C` industry - it resolves manufacturing
    # into divisions - but the design's identification step needs each
    # country's total-manufacturing series to strip the common cycle out of a
    # sector shock. So `<geo>.C` attaches whether or not it carries an edge,
    # and requiring an edge here silently disarmed the identification for
    # every European country at once.
    AGGREGATE_NACE = {"C"}

    def target(geo, nace):
        """A sector code the graph can actually route from, or None."""
        if nace in AGGREGATE_NACE:
            return "%s.%s" % (geo, nace)
        ind = crosswalk.figaro_industry(nace, by_country.get(geo, ()))
        return "%s.%s" % (geo, ind) if ind else None

    for c in cat:
        sid, src, code = c["series_id"], c["source"], c["source_code"]

        # FRED. G.17 industrial production is the United States' sector layer,
        # and a design decision named it as the reason the response profiles
        # were affordable at all. The NAICS code lives in the title.
        # A chokepoint sits BETWEEN countries, and is placed on both shores.
        # Leaving them unplaced was literally correct and practically useless:
        # a Taiwan Strait disruption is obviously a finding about Taiwan.
        if src == "portwatch":
            for iso3 in chokepoints.countries(code):
                country = _country(con, iso3)
                if country:
                    ontology.link_series(con, sid, country, "located_in")
                    placed.setdefault(sid, set()).add(country)
                    linked["country"] += 1
            if not chokepoints.countries(code):
                unplaced[src] = unplaced.get(src, 0) + 1
            continue

        if src in WHOLE_SOURCE_COUNTRY:
            country = _country(con, WHOLE_SOURCE_COUNTRY[src])
            if country:
                ontology.link_series(con, sid, country, "located_in")
                placed.setdefault(sid, set()).add(country)
                linked["country"] += 1

        # **Commodities.** A design decision put `commodity` in the ontology and the
        # graph held none, so a banana price and a corn harvest were series
        # about a country and nothing else - there was no thing called
        # "bananas" for either to be about. Placed in the industry that
        # produces them, so a commodity inherits a whole supply chain instead
        # of needing one: A01 already supplies food manufacturing in FIGARO,
        # which is how a failed harvest reaches food prices without anyone
        # asserting a link.
        comm = None
        if src == "imf" and code.startswith("PCPS."):
            comm = commodities.from_pcps(code)
        elif src == "usda":
            comm = commodities.from_usda(code)
        if comm:
            ccode, cname = comm
            node = ontology.upsert_node(con, "commodity", ccode, cname)
            ontology.link_series(con, sid, node, "measures")
            linked["commodity"] = linked.get("commodity", 0) + 1
            nace = commodities.producing_sector(cname)
            if nace:
                # Placed in the producing industry of every economy that has
                # one, because a commodity is not national - a wheat shock is
                # a shock to wheat growers everywhere the table knows about.
                for geo in sorted(by_country):
                    if nace in by_country[geo]:
                        sect = ontology.upsert_node(
                            con, "sector", "%s.%s" % (geo, nace), None)
                        ontology.assert_edge(
                            con, node, sect, "member_of", "derived", None,
                            basis="%s is produced by industry %s"
                                  % (cname, nace))
            # Every IMF commodity benchmark is quoted in US dollars, which is
            # itself why a dollar move is a commodity story.
            usd = ontology.upsert_node(con, "currency", "USD", "US dollar")
            ontology.assert_edge(con, node, usd, "priced_in", "derived", None,
                                 basis="IMF primary commodity prices are "
                                       "quoted in US dollars")

        # IMF codes the economy as the SECOND dot-segment - `CPI.USA.CPI._T.IX.M`
        # - and mixes real economies with group aggregates like `G001` and
        # `W00`. Only codes the map can draw become country nodes; the rest
        # stay unplaced, which is honest: a fiscal aggregate for "advanced
        # economies" is not somewhere.
        if src == "imf":
            # The economy is NOT a fixed segment. Most identifiers begin with
            # the agency - `IMF.STA,CPI.AGO._T.IX.M` - so position one is
            # `STA,CPI`, while the three flows that live outside IMF.STA read
            # `FM.G001...`. Taking segment one placed almost nothing and
            # reported it as "no country the map can draw", which is a true
            # sentence about a wrong question.
            #
            # The first segment the MAP can draw is the economy. Group
            # aggregates (`G001`, `W00`, `EZB`) match nothing and stay
            # unplaced, which is right: "advanced economies" is not somewhere.
            country = None
            for part in code.split("."):
                country = _country(con, part)
                if country:
                    break
            if country:
                ontology.link_series(con, sid, country, "located_in")
                placed.setdefault(sid, set()).add(country)
                linked["country"] += 1
            else:
                unplaced[src] = unplaced.get(src, 0) + 1
            continue

        # OECD Economic Outlook leads with the economy: `AUS.CPI_YTYPCT.eo118`.
        if src == "oecd_eo":
            iso3 = code.split(".")[0].upper()
            country = _country(con, iso3)
            if country:
                ontology.link_series(con, sid, country, "located_in")
                placed.setdefault(sid, set()).add(country)
                linked["country"] += 1
            else:
                unplaced[src] = unplaced.get(src, 0) + 1
            continue

        # The uncertainty sources key on `<ISO3>.<CONCEPT>`, so they take the
        # same generic path every other structured source takes.
        #
        # **They used to key on the country NAME**, matched against a table of
        # spelling differences - and the table's keys were full names
        # ("united states", "south korea") while the codes were "US", "UK",
        # "Korea". Five series never matched anything, so the American and
        # British policy-uncertainty indices sat attached to no country at all
        # and were invisible to the map, to propagation, to convergence and to
        # transmission. The count of them was printed as a number and read by
        # nobody. An ISO3 prefix either resolves or it does not; there is no
        # spelling to get wrong.
        if src in UNCERTAINTY_SOURCES:
            head = code.split(".")[0].upper()
            # `GRP_ADV`, `GRP_AFR` and the rest are one family of aggregate,
            # so the prefix is matched before the qualifier rather than
            # listing every income group and region by hand.
            kind = head.split("_")[0]
            if kind in NON_COUNTRY_PREFIXES:
                aggregates[kind] = aggregates.get(kind, 0) + 1
                continue
            country = _country(con, head)
            if country:
                ontology.link_series(con, sid, country, "located_in")
                placed.setdefault(sid, set()).add(country)
                linked["country"] += 1
            else:
                unplaced[src] = unplaced.get(src, 0) + 1
            continue

        if src == "fred":
            agg = FRED_AGGREGATES.get(code)
            if agg:
                node = ontology.upsert_node(con, "sector", agg[0], agg[1])
                ontology.link_series(con, sid, node, "measures")
                made.setdefault(sid, set()).add(node)
                linked["sector"] += 1
                continue
            m = NAICS_IN_TITLE.search(c.get("title") or "")
            if m:
                naics = m.group(1)
                targets, exact = crosswalk.nace_for_naics(naics)
                if not targets:
                    unmapped[naics] = unmapped.get(naics, 0) + 1
                for nace in targets:
                    scode = target("US", nace)
                    if not scode:
                        key = "US." + nace
                        missing_node[key] = missing_node.get(key, 0) + 1
                        continue
                    # Which of the many series landing on one node speaks FOR
                    # the node is decided after the whole catalogue is read,
                    # not by arrival order - see the promotion pass below.
                    contenders.setdefault(scode, []).append(
                        (len(naics), sid, exact, c.get("title")))
            continue

        # Eurostat industrial production: sts_inpr_m.PRD.<nace>.<geo>
        if src == "eurostat" and code.startswith("sts_inpr_m."):
            parts = code.split(".")
            if len(parts) >= 4:
                nace, geo = parts[2], parts[3]
                country = _country(con, geo)
                if country:
                    ontology.link_series(con, sid, country, "located_in")
                    placed.setdefault(sid, set()).add(country)
                # Eurostat publishes industrial production one NACE division
                # at a time (`C10`) while the I-O table aggregates (`C10-12`).
                # Attaching to the finer code produced a sector page with no
                # edges on it, which reads as missing data rather than as a
                # difference of granularity.
                scode = target(geo, nace)
                if not scode:
                    key = "%s.%s" % (geo, nace)
                    missing_node[key] = missing_node.get(key, 0) + 1
                    continue
                node = ontology.upsert_node(con, "sector", scode,
                                            c.get("title"))
                ontology.link_series(con, sid, node, "measures")
                made.setdefault(sid, set()).add(node)
                linked["sector"] += 1
                continue

        # Eurostat everything else, and BIS: the last segment is the country.
        if src in ("eurostat", "bis") and "." in code:
            geo = code.split(".")[-1]
            if len(geo) == 2 and geo.isalpha():
                country = _country(con, geo)
                if country:
                    ontology.link_series(con, sid, country, "located_in")
                    placed.setdefault(sid, set()).add(country)
                    linked["country"] += 1
                else:
                    unplaced[src] = unplaced.get(src, 0) + 1
                continue

        # World Bank: ISO3 leads the code.
        if src == "worldbank" and "." in code:
            iso3 = code.split(".")[0]
            if len(iso3) == 3 and iso3.isalpha():
                country = _country(
                    con, iso3, label=MAP_BY_ISO3.get(iso3)
                    or (c.get("title") or "").split(", ")[-1])
                if country:
                    ontology.link_series(con, sid, country, "located_in")
                    placed.setdefault(sid, set()).add(country)
                    linked["country"] += 1
                else:
                    unplaced[src] = unplaced.get(src, 0) + 1
                continue

        # DOL and USDM: US states, as regions rather than countries.
        if src in ("dol_eta539", "usdm") and "." in code:
            st = code.split(".")[0]
            if st in US_STATES:
                region = ontology.upsert_node(con, "region", "US." + st,
                                              "US state " + st)
                ontology.link_series(con, sid, region, "located_in")
                placed.setdefault(sid, set()).add(region)
                linked["region"] += 1
                # **Containment, which the graph had none of.** Every one of
                # the 53 regions had zero edges, so a Colorado finding could
                # not roll up to the United States and therefore could not
                # reach a sector, a price or anything else. A state being part
                # of a country is a fact, not an estimate, and without it the
                # ontology can express supply chains and nothing else.
                usa = _country(con, "USA")
                if usa:
                    ontology.assert_edge(con, region, usa, "member_of",
                                         "derived", 1.0,
                                         basis="a US state is part of the "
                                               "United States")
                continue

        # SNB FX: the currency pair.
        if src == "snb" and code.startswith("FX_CHF_"):
            cur = code.rsplit("_", 1)[1]
            node = ontology.upsert_node(con, "currency", cur, cur)
            ontology.link_series(con, sid, node, "measures")
            linked["currency"] += 1

    # --- which series speaks for a sector ----------------------------------
    # `projections.candidate_edges` takes one `measures` series per node, and
    # its first version took whichever the catalogue happened to yield first.
    # That would have run the response profile for US motor vehicles off
    # whichever sub-industry sorted lowest by identifier. The node's
    # representative is the **most aggregated** series that lands on it - the
    # shortest NAICS code - which is the one that actually measures the
    # industry the I-O row describes. Everything finer stays attached as
    # `measures_detail`: still findable from the sector page, never mistaken
    # for the sector.
    for scode, rows in sorted(contenders.items()):
        rows.sort()                       # shortest NAICS, then lowest id
        for i, (_depth, sid, exact, title) in enumerate(rows):
            node = ontology.upsert_node(con, "sector", scode, title)
            if i == 0:
                role = "measures" if exact else "measures_partial"
                linked["sector" if exact else "sector_partial"] += 1
            else:
                role = "measures_detail"
                linked["sector_detail"] = linked.get("sector_detail", 0) + 1
            ontology.link_series(con, sid, node, role)
            made.setdefault(sid, set()).add(node)

    # Retire sector attachments this run did not make. Without this, a re-link
    # left the old sector attached beside the new one, equally live, so one
    # series measured two sectors at once - which is not caution, it is being
    # wrong twice. German food manufacturing sat on `DE.C10` and `DE.C10-12`
    # together after the I-O table moved to a coarser industry.
    #
    # Closed rather than deleted: the old attachment was true on the day it was
    # made, and a design decision wants a rewind to find it.
    # **What each economy prices in.** Zero `priced_in` edges existed, so a
    # euro move was a move for one currency node connected to nothing, when it
    # is really a move for twenty economies at once - the widest transmission
    # channel in Europe, absent from the graph entirely.
    n_ccy = 0
    for iso3 in sorted({n for n in by_country} | set(
            r[0] for r in con.execute(
                "SELECT code FROM node WHERE node_type='country'").fetchall())):
        ccy = currencies.for_country(iso3)
        if not ccy:
            continue
        cn = con.execute("SELECT node_id FROM node WHERE node_id=?",
                         ["country:" + iso3]).fetchone()
        if not cn:
            continue
        cur = ontology.upsert_node(con, "currency", ccy, ccy)
        ontology.assert_edge(con, cn[0], cur, "priced_in", "derived", None,
                             basis="%s prices in %s" % (iso3, ccy))
        n_ccy += 1
    linked["priced_in"] = n_ccy

    # **Every sector belongs to its economy, in ISO3.** The existing 586
    # `sector member_of country` edges pointed at the OLD ISO2 country nodes,
    # so `country:USA` had no industries at all and Iowa could roll up to the
    # United States and go no further. Normalising the country nodes fixed the
    # series links and left the edges behind - the same omission, one table
    # over.
    n_sect = 0
    for (scode,) in con.execute(
            "SELECT code FROM node WHERE node_type='sector'").fetchall():
        geo, _, ind = (scode or "").partition(".")
        if not ind:
            continue
        cn = _country(con, geo)
        if not cn:
            continue
        ontology.assert_edge(con, "sector:" + scode, cn, "member_of",
                             "derived", None,
                             basis="industry %s is part of %s" % (ind, geo))
        n_sect += 1
    # The ISO2 originals are superseded rather than deleted: they were true of
    # a node that still exists, and a design decision does not delete.
    con.execute("""
        UPDATE edge_layer SET superseded_at = now()
        WHERE edge_type = 'member_of' AND superseded_at IS NULL
          AND source_id LIKE 'sector:%'
          AND length(substr(target_id, 9)) = 2""")
    ontology.rebuild_edge_live(con)
    linked["sector_in_country"] = n_sect

    named = _name_countries(con, MAP_BY_ISO3)
    if named:
        print("named %d country nodes that carried only their own code" % named)

    closed = _retire_unmade(con, made)
    closed += _retire_unmade(con, placed, PLACE_ROLES, ("country", "region"))

    n = con.execute("SELECT count(*) FROM series_link "
                    "WHERE valid_to > current_date").fetchone()[0]
    reachable = con.execute("""
        SELECT count(DISTINCT l.series_id)
        FROM series_link l JOIN node n USING (node_id)
        WHERE n.node_type = 'sector' AND l.valid_to > current_date AND EXISTS (
            SELECT 1 FROM edge_layer e
            WHERE (e.source_id = n.node_id OR e.target_id = n.node_id)
              AND e.edge_type = 'supplies_to' AND e.superseded_at IS NULL)
        """).fetchone()[0]
    con.close()
    print("linked: %s" % linked)
    print("%d live attachments in the graph" % n)
    if closed:
        print("%d stale sector attachments retired (kept for the rewind, not "
              "deleted)" % closed)
    print("%d series can now reach a transmission path" % reachable)
    if unplaced:
        print("\nno country the map can draw (%d series) - left unplaced "
              "rather than invented:" % sum(unplaced.values()))
        for src, n in sorted(unplaced.items(), key=lambda kv: -kv[1]):
            print("  %-12s %d" % (src, n))
    if aggregates:
        print("\naggregates, deliberately not placed:")
        for head, k in sorted(aggregates.items()):
            print("  %-6s %4d  %s" % (head, k, NON_COUNTRY_PREFIXES[head]))
    if DELIBERATELY_UNPLACED:
        print("\ndeliberately unplaced: %s"
              % ", ".join("%s (%s)" % (k, v)
                          for k, v in sorted(DELIBERATELY_UNPLACED.items())))
    if unmapped:
        print("\nNAICS codes with no NACE target (%d distinct) - left unlinked "
              "rather than attached to a neighbour:" % len(unmapped))
        for code, k in sorted(unmapped.items(), key=lambda kv: -kv[1])[:15]:
            print("  %-10s %d series" % (code, k))
    if missing_node:
        print("\nCrosswalk targets absent from the graph (%d) - the I-O build "
              "does not carry these industries:" % len(missing_node))
        for code, k in sorted(missing_node.items(), key=lambda kv: -kv[1])[:15]:
            print("  %-10s %d series" % (code, k))
    return 0


if __name__ == "__main__":
    sys.exit(main())
