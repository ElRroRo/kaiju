"""Populate the entity graph's `derived` layer from Eurostat FIGARO.

A design decision settled that **coefficients yes, lags no**. It also recorded
that "OECD ICIO and Eurostat FIGARO are Tier 1 and live-queryable, so no
bulk-download exception is needed". **Half of that is wrong, and finding out
which half is what this file is now built on.**

  * **OECD ICIO is not a live dataflow.** `sdmx.oecd.org` publishes TiVA 2025 -
    five dataflows of *derived indicators* computed from ICIO - and nothing
    else. The ICIO matrix itself is a bulk file. Verified 2026-08-17 by
    enumerating all 1,546 OECD dataflows: no ICIO among them.
  * **Eurostat FIGARO is live, and it is inter-country.** `naio_10_fcp_ii4`
    (industry by industry, 2022 onwards) answers a plain keyless HTTP request
    and covers **50 economies plus a rest-of-world residual** - the United
    States, China, Japan, Korea, India, Brazil, Mexico, Russia, Turkey and
    South Africa among them.

That difference is the whole point of this rewrite. The first version used
`naio_10_cp1700`, Eurostat's *national* symmetric table, and reached nine
European countries. So the entire transmission layer rested on 114 European
series, the United States - Kaiju's primary market - had no sector graph at
all, and 84 of 4,335 series could show a transmission path. FIGARO fixes the
coverage and three other things with it:

  * **Cross-border edges become expressible.** A national table can only say
    "German basic metals supply German motor vehicles". FIGARO says "German
    basic metals supply *US* motor vehicles", which is the global propagation
    the premise is about and which the old build could not represent at all.
  * **No country gets refused for a missing total.** The old builder read total
    output from a `P1` row and skipped four countries that had none, plus the
    Netherlands outright. FIGARO's industry-by-industry table carries its value
    added rows, so **total output is the column sum** - an identity, available
    for every column, rather than a row that may or may not be published.
  * **The basis year moves from 2021 to 2024.** Decision 7's amendment requires
    the basis year on the tile precisely because it lags; three years less lag
    is three years less of it.

The coefficient is the ordinary technical one, `a_ij = z_ij / x_j`, where `x_j`
is the column sum. It is import-inclusive by construction here, which is the
right reading for an inter-country table: the flow being described genuinely
does run through the origin country.

The shape trap that survives from the old builder, because it is a property of
Eurostat rather than of the dataset: **`ind_ava` is the supplying industry and
`ind_use` the using one.** Reading them the other way transposes the entire
world economy, and a transposed input-output matrix is still a matrix.

Usage:  python tools/build_io_edges.py [--countries US,DE,CN] [--year 2024]
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import net, ontology                                  # noqa: E402

URL = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
       "naio_10_fcp_ii4?format=JSON&lang=EN&time=%d&c_dest=%s")

# FIGARO's own economy list, read off the data rather than assumed. `WRL_REST`
# is the rest-of-world residual and is a real supplier - a US industry buying
# from it is a genuine exposure - but it is not a place, so it can supply and
# can never be a destination.
COUNTRIES = [
    "AT", "AU", "BE", "BG", "BR", "CA", "CH", "CN", "CY", "CZ", "DE", "DK",
    "EE", "EL", "ES", "FI", "FR", "HR", "HU", "ID", "IE", "IN", "IT", "JP",
    "KR", "LT", "LU", "LV", "MT", "MX", "NL", "NO", "PL", "PT", "RO", "RU",
    "SA", "SE", "SI", "SK", "TR", "UK", "US", "ZA", "AL", "AR", "DOM", "ME",
    "MK", "RS",
]
YEAR = 2024

# Rows of the table that are not industries: value added and the two direct
# purchase adjustments. They belong in the column sum - they are part of what
# the industry paid for - but nothing supplies *from* them.
NOT_A_SUPPLIER = {"B2A3G", "D1", "D21X31", "D29X39", "OP_RES", "OP_NRES"}
# Columns that are final demand rather than production. An industry's technical
# coefficient is defined against output, and final demand has none.
FINAL_DEMAND_PREFIX = ("P3", "P5", "P6", "P7")
NOT_AN_INDUSTRY = {"U", "TOTAL"}

# Below this an edge is noise: it adds a row to the graph and a reach bucket
# reading "negligible" without ever informing anything.
MIN_COEFFICIENT = 0.005
# Below this share of an economy's whole input bill, a trading partner is not
# a transmission channel worth drawing. Deliberately looser than the sector
# floor: a country supplying 1% of everything another country buys is a real
# exposure, where a single industry pair at 1% is noise.
MIN_COUNTRY_SHARE = 0.01


def _iso3(figaro_code):
    """FIGARO's two-letter economy code as the ISO3 the graph and map use."""
    from kaiju import viz
    extra = {"UK": "GBR", "EL": "GRC", "WRL_REST": None, "DOM": "DOM"}
    if figaro_code in extra:
        return extra[figaro_code]
    return viz.ISO2_TO_ISO3.get(figaro_code)


def _decode(doc):
    """JSON-stat 2.0 into `{(dim -> code): value}` plus the label lookups.

    Eurostat ships a flat row-major index that has to be unravelled against the
    declared dimension sizes; there is no per-cell key in the payload.
    """
    ids = doc["id"]
    size = doc["size"]
    strides = [1] * len(size)
    for i in range(len(size) - 2, -1, -1):
        strides[i] = strides[i + 1] * size[i + 1]
    rev, labels = [], {}
    for name in ids:
        cat = doc["dimension"][name]["category"]
        index = cat["index"]
        if isinstance(index, dict):
            order = [None] * len(index)
            for code, pos in index.items():
                order[pos] = code
        else:
            order = list(index)
        rev.append(order)
        labels[name] = cat.get("label") or {}
    cells = {}
    for flat, val in doc["value"].items():
        if val is None:
            continue
        n = int(flat)
        key = tuple(rev[i][(n // strides[i]) % size[i]]
                    for i in range(len(size)))
        cells[key] = float(val)
    return ids, cells, labels


def _is_industry(code):
    return (code not in NOT_AN_INDUSTRY
            and not code.startswith(FINAL_DEMAND_PREFIX))


def build(countries=COUNTRIES, year=YEAR, min_coefficient=MIN_COEFFICIENT):
    con = ontology.connect()
    total_edges, done, refused = 0, [], []
    n_country = 0

    for dest in countries:
        try:
            doc, _ = net.get_json(URL % (year, dest), timeout=600)
        except net.NetError as e:
            refused.append((dest, str(e)[:90]))
            print("  %-5s FAILED %s" % (dest, str(e)[:90]))
            continue
        ids, cells, labels = _decode(doc)
        pos = {name: i for i, name in enumerate(ids)}
        i_ava, i_use, i_orig = pos["ind_ava"], pos["ind_use"], pos["c_orig"]

        # Total output of using industry j is the column sum: every row of the
        # table, every origin, including the value added rows. This is an
        # identity of the table rather than a published row, which is why no
        # country can be refused for want of it.
        output = {}
        for key, val in cells.items():
            use = key[i_use]
            if _is_industry(use):
                output[use] = output.get(use, 0.0) + val
        if not output:
            refused.append((dest, "no industry columns in the response"))
            print("  %-5s REFUSED - no industry columns" % dest)
            continue

        # Assert the source's arithmetic rather than its labels. Intermediate
        # consumption cannot exceed output at basic prices: if it does, either
        # the axes are transposed or the column sum is not what it claims. A
        # transposed matrix is still a matrix and would fail no header check.
        inter = {}
        for key, val in cells.items():
            use, ava = key[i_use], key[i_ava]
            if _is_industry(use) and ava not in NOT_A_SUPPLIER:
                inter[use] = inter.get(use, 0.0) + val
        bad = [j for j, x in output.items()
               if x <= 0 or inter.get(j, 0.0) > x * 1.001]
        if len(bad) > max(2, 0.05 * len(output)):
            refused.append((dest, "%d of %d industries fail the identity "
                                  "0 < intermediate consumption <= output"
                            % (len(bad), len(output))))
            print("  %-5s REFUSED - identity fails on %d of %d industries"
                  % (dest, len(bad), len(output)))
            continue

        # ---- the macro layer, from the same payload -----------------------
        # Country-level linkage: the share of everything B buys as an
        # intermediate input that comes from A. Computed here rather than by
        # summing the sector coefficients, because a sum of per-industry
        # ratios is an average of ratios and describes nothing.
        from_origin, all_inputs = {}, 0.0
        for key, val in cells.items():
            ava, use, orig = key[i_ava], key[i_use], key[i_orig]
            if ava in NOT_A_SUPPLIER or not _is_industry(use):
                continue
            all_inputs += val
            from_origin[orig] = from_origin.get(orig, 0.0) + val
        # Written in two batches per economy (`upsert_nodes`, `assert_edges`), with the meaning of the single
        # calls they replace: the first label a node is seen with wins (create-once), and a repeated edge keeps
        # the last value. One statement per edge took over 40 minutes for 50 economies on a new install.
        nodes, edges = {}, []

        def node(node_type, code, label):
            nid = ontology.node_id(node_type, code)
            nodes.setdefault(nid, (node_type, code, label))
            return nid

        if all_inputs > 0:
            iso_dest = _iso3(dest)
            tgt_c = node("country", iso_dest, dest) if iso_dest else None
            for orig, val in sorted(from_origin.items()):
                if orig == dest:
                    continue          # an economy supplying itself is not news
                share = val / all_inputs
                if share < MIN_COUNTRY_SHARE:
                    continue
                iso_orig = _iso3(orig)
                if not iso_orig:
                    continue          # WRL_REST is a residual, not a place
                src_c = node("country", iso_orig, orig)
                if not src_c or not tgt_c or src_c == tgt_c:
                    continue
                edges.append((src_c, tgt_c, "supplies_to", "derived", share,
                              "Eurostat FIGARO %d, share of %s's intermediate "
                              "input bill" % (year, dest), None))
                n_country += 1

        n_edges = 0
        for key, val in cells.items():
            ava, use, orig = key[i_ava], key[i_use], key[i_orig]
            if ava in NOT_A_SUPPLIER or not _is_industry(use):
                continue
            x = output.get(use) or 0.0
            if x <= 0:
                continue
            a = val / x
            if a < min_coefficient:
                continue
            src = node("sector", "%s.%s" % (orig, ava),
                       labels["ind_ava"].get(ava, ava))
            tgt = node("sector", "%s.%s" % (dest, use),
                       labels["ind_use"].get(use, use))
            edges.append((src, tgt, "supplies_to", "derived", a,
                          "Eurostat FIGARO %d" % year, None))
            n_edges += 1
        ontology.upsert_nodes(con, list(nodes.values()))
        ontology.assert_edges(con, edges)
        total_edges += n_edges
        done.append(dest)
        print("  %-5s %5d edges from %d industry columns"
              % (dest, n_edges, len(output)))

    # Supersede whatever basis was here before. `assert_edge` only supersedes
    # the exact edge it rewrites, so an edge the previous basis carried and
    # this one does not would stay live - and the graph would hold a 2021
    # product-by-product coefficient beside a 2024 industry-by-industry one
    # with nothing on either saying they were computed differently. A design decision
    # says retraction is supersession, so they are marked, not deleted, and a
    # rewind still finds them.
    basis = "Eurostat FIGARO %d" % year
    if done:
        stale = con.execute(
            "SELECT count(*) FROM edge_layer WHERE layer='derived' "
            "AND superseded_at IS NULL AND basis IS DISTINCT FROM ? "
            "AND split_part(substr(target_id, 8), '.', 1) IN (%s)"
            % ", ".join("?" for _ in done), [basis] + list(done)).fetchone()[0]
        con.execute(
            "UPDATE edge_layer SET superseded_at=now() WHERE layer='derived' "
            "AND superseded_at IS NULL AND basis IS DISTINCT FROM ? "
            "AND split_part(substr(target_id, 8), '.', 1) IN (%s)"
            % ", ".join("?" for _ in done), [basis] + list(done))
        ontology.rebuild_edge_live(con)
        if stale:
            print("superseded %d edges on an earlier basis, for the %d "
                  "economies rebuilt here" % (stale, len(done)))

    print("\n%d derived SECTOR edges across %d destination economies, basis %d"
          % (total_edges, len(done), year))
    print("%d derived COUNTRY edges - the macro layer, which the graph had "
          "none of" % n_country)
    if refused:
        print("refused (%d), and why - never silently:" % len(refused))
        for code, why in refused:
            print("  %-5s %s" % (code, why))
    return total_edges


def main(argv):
    countries, year = COUNTRIES, YEAR
    if "--countries" in argv:
        countries = argv[argv.index("--countries") + 1].split(",")
    if "--year" in argv:
        year = int(argv[argv.index("--year") + 1])
    print("Eurostat FIGARO naio_10_fcp_ii4, industry by industry, %d" % year)
    build(countries, year)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
