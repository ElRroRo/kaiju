"""Shapes for the screen: sparklines, and where in the world the scan lit up.

Two rules govern what belongs here, because a research instrument earns nothing
from decoration:

**A visual has to answer a question a number cannot.** A sparkline does: "fell
9.2 sigma" tells you the size of a move and nothing about whether the series
was already trending, spiking, or dead flat before it. The reader currently has
to click through to find that out.

**The map is navigation, not scenery.** Kaiju exists because you cannot know in
advance which part of the world economy matters to your book. A ranked list of
120 findings buries that; a choropleth answers *where* in one glance and lets
the reader filter to a country by clicking it. It is driven entirely by the
scan's own output - it has nothing of its own to say, and if the scan is empty
the map is empty.

Neither of these re-runs the scan. The page holds the scan result already, so
it passes the series ids back and these endpoints do the cheap part.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import ontology, read

SPARK_POINTS = 48

# The store carries countries under both conventions: World Bank and the OECD
# Economic Outlook use ISO3, while Eurostat and BIS use ISO2. The map needs one,
# so ISO2 is lifted to ISO3 for the economies Kaiju actually holds. An unmapped
# code is left alone rather than guessed at - a wrong country on a map is worse
# than a blank one.
ISO2_TO_ISO3 = {
    "AT": "AUT", "BE": "BEL", "BG": "BGR", "CH": "CHE", "CN": "CHN",
    "CY": "CYP", "CZ": "CZE", "DE": "DEU", "DK": "DNK", "EE": "EST",
    "EL": "GRC", "ES": "ESP", "FI": "FIN", "FR": "FRA", "GB": "GBR",
    "HR": "HRV", "HU": "HUN", "IE": "IRL", "IN": "IND", "IT": "ITA",
    "JP": "JPN", "KR": "KOR", "LT": "LTU", "LU": "LUX", "LV": "LVA",
    "MT": "MLT", "MX": "MEX", "NL": "NLD", "NO": "NOR", "PL": "POL",
    "PT": "PRT", "RO": "ROU", "SE": "SWE", "SI": "SVN", "SK": "SVK",
    "TR": "TUR", "US": "USA", "BR": "BRA", "CA": "CAN", "AU": "AUS",
    "XM": "EUZ",
}


def spark(series_ids, as_of=None, points=SPARK_POINTS):
    """{series_id: [values]} - the tail of each series, for an inline shape.

    Levels, not changes: the sparkline exists to show the reader what the
    series has been doing, and a differenced sparkline shows what the scan
    already said in words.
    """
    as_of = as_of or _dt.date.today()
    ids = [int(s) for s in series_ids][:400]
    if not ids:
        return {}
    panel = read.panel_as_of(ids, as_of, max_points=points * 3)
    out = {}
    for sid, series in panel.items():
        if not series:
            continue
        tail = [series[d] for d in sorted(series)][-points:]
        if len(tail) >= 4:
            out[sid] = tail
    return out


def dated(series_ids, as_of=None, points=120):
    """{series_id: [[date, value], ...]} - the last `points` observations with their dates."""
    as_of = as_of or _dt.date.today()
    ids = [int(s) for s in series_ids][:200]
    if not ids:
        return {}
    panel = read.panel_as_of(ids, as_of, max_points=points)
    return {sid: [[d.isoformat() if hasattr(d, "isoformat") else str(d), v] for d, v in sorted(series.items())][-points:]
            for sid, series in panel.items() if series}


def geo(series_ids, node_ids=None, con=None):
    """Where the given findings are, as ISO3 countries and US state codes.

    Resolved through the entity graph's `located_in` and `measures` links, so a
    country only lights up if a series is genuinely attached to it. Series with
    no place - a global commodity, an exchange rate pair - are counted as
    `unplaced` rather than dropped, because a map that quietly loses a third of
    the findings is worse than no map.

    `node_ids` carries the findings that are ABOUT AN ENTITY rather than about
    a series - convergence is the whole family - and they are counted **once
    each**, not once per member. A convergence tile saying sixteen Guyanese
    series moved together is one finding about Guyana; shading the country by
    sixteen would let the family that reports in entities outvote the one that
    reports in series. Their key in `series` is the node id itself, so the page
    filters them by the same click that filters everything else.
    """
    ids = [int(s) for s in series_ids]
    nodes = [str(n) for n in (node_ids or []) if n]
    if not ids and not nodes:
        return {"countries": {}, "regions": {}, "series": {}, "unplaced": 0}
    own = con is None
    con = con or ontology.connect()
    try:
        rows = []
        if ids:
            rows = con.execute(
                "SELECT l.series_id, n.node_type, n.code "
                "FROM series_link l JOIN node n USING (node_id) "
                "WHERE l.series_id IN (%s) AND n.node_type IN ('country', 'region') "
                "AND l.valid_from <= current_date AND l.valid_to > current_date"
                % ",".join(str(i) for i in ids)).fetchall()
        node_rows = []
        if nodes:
            node_rows = con.execute(
                "SELECT node_id, node_type, code FROM node "
                "WHERE node_id IN (%s) AND node_type IN ('country', 'region')"
                % ",".join("?" for _ in nodes), nodes).fetchall()
    finally:
        if own:
            con.close()

    countries, regions, placed = {}, {}, set()
    per_series = {}

    def _place(key, node_type, code):
        """One finding, at one place. Returns True if it landed anywhere."""
        if node_type == "country":
            iso3 = code if len(code) == 3 else ISO2_TO_ISO3.get(code.upper())
            if not iso3:
                return False
            countries[iso3] = countries.get(iso3, 0) + 1
            per_series.setdefault(key, []).append(iso3)
            return True
        if node_type == "region" and code.startswith("US."):
            st = code.split(".", 1)[1]
            regions[st] = regions.get(st, 0) + 1
            # **A US state finding is also a United States finding.** Without
            # this rollup the world map stayed dark over America while most of
            # the findings on the screen were state-level claims - the map was
            # quietly answering a different question from the list beside it.
            countries["USA"] = countries.get("USA", 0) + 1
            per_series.setdefault(key, []).extend([st, "USA"])
            return True
        return False

    for sid, node_type, code in rows:
        if _place(sid, node_type, code):
            placed.add(sid)
    for node_id, node_type, code in node_rows:
        _place(node_id, node_type, code)

    return {"countries": countries, "regions": regions,
            # Per-finding places, so the page can filter by clicking a country
            # without asking the server once per tile.
            "series": {str(k): sorted(set(vv)) for k, vv in per_series.items()},
            "nodes_placed": sorted(set(str(r[0]) for r in node_rows)),
            "unplaced": len([i for i in ids if i not in placed])}


_orig_spark = spark
