"""The firm and firm-cohort meso layer, from SEC's financial statement data sets.

The audit settled that this is buildable and it settled the shape of the
answer. Two of its findings are load-bearing here:

- **75.4% aggregate revenue coverage is a pooling artifact.** By SIC-2 cohort,
  operating industries run 92-99%, and every shortfall has a *correct* cause:
  banks do not report `Revenues` at all, SIC 67/62 are shells and SPACs, and
  the pharma gap is development-stage biotech. **A pre-revenue biotech
  reporting no revenue is correct data**, and a cohort median that excluded
  them would be the error. So metrics are computed **per cohort, never pooled**,
  and each carries its own coverage so a thin one is visible.
- **`filed` is a real publication date.** `prevrpt` is useless (0 everywhere),
  but the filing date across submissions gives firm fundamentals genuine
  `published` vintages back to 2009 - so the firm-cohort layer has *better*
  vintage history than the official meso layer beside it.

**The data is read-only, and this depends on the raw `sub`/`num` tables only**,
never on anyone's standardisation of them. The DuckDB connection here is
in-memory and opens those files for reading; nothing is ever written back.

Kaiju downloads the data sets itself (`python -m kaiju.fsds`). A machine that
already holds them in the same layout can point `statements_warehouse` at that
copy instead.

Pure ASCII by project convention.
"""

import os

# An existing statement warehouse, when this machine has one: its path comes
# from KAIJU_STATEMENTS_WAREHOUSE or settings. Without one, Kaiju's own copy.
from . import settings as _settings
WAREHOUSE = _settings.statements_warehouse() or ""     # at import; kept for old callers


def _warehouse():
    """An existing statement warehouse when this machine has one, else Kaiju's own copy of
    SEC's statement data sets (`python -m kaiju.fsds`). Both have the same
    layout, so every query below reads either."""
    w = _settings.statements_warehouse() or ""
    if w and os.path.isdir(w):
        return w
    from . import fsds
    return fsds.root() if fsds.held() else ""


def _source():
    from . import fsds
    if _warehouse() == fsds.root():
        return "SEC financial statement data sets, held by Kaiju (python -m kaiju.fsds)"
    return ("SEC financial statement data sets, raw sub/num tables of an existing "
            "warehouse (read-only)")


NOT_HELD = ("no SEC statement data on this machine yet: run `python -m kaiju.fsds` "
            "(one-time: about 6 GB downloaded, about 100 MB kept, roughly 20 minutes)")

# Standard US-GAAP tags only. The audit found 85.9% of *facts* come from
# standard tags, so reaching into the 94,117 custom ones buys little and costs
# comparability.
# **A metric is a family of tags, not one tag.** US-GAAP revenue tagging
# changed with ASC 606: filers used SalesRevenueNet before ~2018,
# RevenueFromContractWithCustomerExcludingAssessedTax after, and Revenues
# throughout. Asking for Revenues alone reported 25% coverage for chemicals
# and pharmaceuticals where the audit found 92-99% for operating industries -
# a measurement artifact, not a fact about the industry. This is the tag
# evolution itself, read off the raw data.
METRICS = {
    "revenue": {
        "unit": "usd",
        "tags": ["Revenues",
                 "RevenueFromContractWithCustomerExcludingAssessedTax",
                 "RevenueFromContractWithCustomerIncludingAssessedTax",
                 "SalesRevenueNet", "SalesRevenueGoodsNet"],
    },
    "net_income": {"unit": "usd", "tags": ["NetIncomeLoss"]},
    "assets": {"unit": "usd", "tags": ["Assets"]},
    "equity": {"unit": "usd",
               "tags": ["StockholdersEquity"]},
}

# SIC-2 cohorts worth naming. Deliberately not exhaustive - a cohort is only
# useful when it means something to a reader.
SIC2_LABELS = {
    "13": "Oil and gas extraction", "20": "Food products",
    "28": "Chemicals and pharmaceuticals", "35": "Industrial machinery",
    "36": "Electronic equipment", "37": "Transportation equipment",
    "38": "Instruments", "48": "Communications", "49": "Utilities",
    "50": "Wholesale durable goods", "51": "Wholesale nondurable goods",
    "53": "General merchandise stores", "54": "Food stores",
    "58": "Eating and drinking places", "60": "Depository institutions",
    "62": "Security and commodity brokers", "63": "Insurance carriers",
    "65": "Real estate", "67": "Holding and investment offices",
    "73": "Business services", "80": "Health services",
    "87": "Engineering and management services",
}

# **A filing contains prior years too.** Every 10-K restates the comparatives,
# so a value has to be tied to the period it refers to (`ddate`) rather than to
# the filing that carried it. Without that, Apple's FY2023 and FY2024 revenue
# came back identical - max() over a filing was picking whichever year in it
# was largest.
DDATE_MATCHES_FY = ("TRY_CAST(substr(CAST(n.ddate AS VARCHAR), 1, 4) AS INTEGER)"
                    " = TRY_CAST(s.fy AS INTEGER)")


def available():
    w = _warehouse()
    return bool(w) and os.path.isdir(w)


def _con():
    import duckdb
    return duckdb.connect()


def _glob(table):
    return os.path.join(_warehouse(), table, "**", "*.parquet").replace("\\", "/")


def cohort_metric(sic2, metric="revenue", start_year=2015, min_firms=5):
    """A cohort aggregate, computed only within that cohort.

    Returns the median and the *coverage* - what share of the cohort's filers
    reported the tag at all - because a median over a cohort that mostly does
    not report the metric is a number without a meaning.
    """
    if metric not in METRICS:                  # the request first: it is wrong whatever machine runs it
        return {"available": False,
                "why": "unsupported metric %r; known: %s"
                       % (metric, ", ".join(sorted(METRICS)))}
    if not available():
        return {"available": False, "why": NOT_HELD}
    tags = METRICS[metric]["tags"]
    con = _con()
    con.execute("SET enable_progress_bar=false")
    try:
        rows = con.execute("""
            WITH filers AS (
              SELECT DISTINCT s.cik, TRY_CAST(s.fy AS INTEGER) AS fy
              FROM read_parquet(?, hive_partitioning=true) s
              WHERE substr(s.sic, 1, 2) = ? AND TRY_CAST(s.fy AS INTEGER) >= ?
                AND s.form LIKE '10-K%'
            ),
            vals AS (
              SELECT s.cik, TRY_CAST(s.fy AS INTEGER) AS fy, max(n.value) AS v
              FROM read_parquet(?, hive_partitioning=true) s
              JOIN read_parquet(?, hive_partitioning=true) n USING (adsh)
              WHERE substr(s.sic, 1, 2) = ? AND TRY_CAST(s.fy AS INTEGER) >= ?
                AND s.form LIKE '10-K%'
                AND n.tag IN (SELECT unnest(?::VARCHAR[]))
                AND n.qtrs IN (0, 4) AND n.coreg IS NULL
                AND DDATE_FILTER
              GROUP BY 1, 2
            )
            SELECT f.fy,
                   count(DISTINCT f.cik)                        AS filers,
                   count(DISTINCT v.cik)                        AS reporting,
                   median(v.v)                                  AS median_value
            FROM filers f LEFT JOIN vals v USING (cik, fy)
            GROUP BY 1 ORDER BY 1""".replace(
                "DDATE_FILTER", DDATE_MATCHES_FY),
            [_glob("sub"), sic2, start_year,
             _glob("sub"), _glob("num"), sic2, start_year,
             tags]).fetchall()
    except Exception as e:
        return {"available": False,
                "why": "%s: %s" % (type(e).__name__, str(e)[:140])}
    finally:
        con.close()

    unit = METRICS[metric]["unit"]
    years = []
    for fy, filers, reporting, med in rows:
        if not filers or filers < min_firms:
            continue
        years.append({
            "fiscal_year": int(fy),
            "filers": int(filers),
            "reporting": int(reporting or 0),
            # Coverage is reported, never used to silently drop a cohort. A
            # biotech cohort at 60% is correct data about biotech.
            "coverage": (reporting or 0) / float(filers),
            "median": float(med) if med is not None else None,
        })
    return {
        "available": True,
        "sic2": sic2,
        "cohort": SIC2_LABELS.get(sic2, "SIC %s" % sic2),
        "metric": metric,
        "tags": tags,
        "unit": unit,
        "years": years,
        "note": ("computed within this cohort only - never pooled across "
                 "industries. Low coverage is usually correct: a pre-revenue "
                 "biotech reporting no revenue is data, not a gap"),
        "source": _source(),
    }


def cohorts(min_filers=25, year=2023):
    """Which SIC-2 cohorts are populated enough to mean anything."""
    if not available():
        return {"available": False, "why": NOT_HELD}
    con = _con()
    con.execute("SET enable_progress_bar=false")
    try:
        rows = con.execute("""
            SELECT substr(sic, 1, 2) AS sic2, count(DISTINCT cik) AS filers
            FROM read_parquet(?, hive_partitioning=true)
            WHERE TRY_CAST(fy AS INTEGER) = ? AND form LIKE '10-K%'
              AND sic IS NOT NULL
            GROUP BY 1 HAVING count(DISTINCT cik) >= ?
            ORDER BY 2 DESC""",
            [_glob("sub"), year, min_filers]).fetchall()
    except Exception as e:
        return {"available": False,
                "why": "%s: %s" % (type(e).__name__, str(e)[:140])}
    finally:
        con.close()
    return {"available": True, "year": year,
            "cohorts": [{"sic2": r[0], "filers": int(r[1]),
                         "label": SIC2_LABELS.get(r[0], "SIC %s" % r[0])}
                        for r in rows]}


def firm(cik, start_year=2015):
    """One filer's headline figures, straight from the raw tags."""
    if not available():
        return {"available": False, "why": NOT_HELD}
    con = _con()
    con.execute("SET enable_progress_bar=false")
    try:
        ident = con.execute(
            "SELECT any_value(name), any_value(sic) FROM "
            "read_parquet(?, hive_partitioning=true) WHERE cik = ?",
            [_glob("sub"), int(cik)]).fetchone()
        rows = con.execute("""
            SELECT TRY_CAST(s.fy AS INTEGER) AS fy, n.tag, max(n.value), max(s.filed)
            FROM read_parquet(?, hive_partitioning=true) s
            JOIN read_parquet(?, hive_partitioning=true) n USING (adsh)
            WHERE s.cik = ? AND TRY_CAST(s.fy AS INTEGER) >= ?
              AND s.form LIKE '10-K%'
              AND n.tag IN (SELECT unnest(?::VARCHAR[]))
              AND n.qtrs IN (0, 4) AND n.coreg IS NULL
              AND DDATE_FILTER
            GROUP BY 1, 2 ORDER BY 1""".replace(
                "DDATE_FILTER", DDATE_MATCHES_FY),
            [_glob("sub"), _glob("num"), int(cik), start_year,
             sorted({t for m in METRICS.values() for t in m["tags"]})]
        ).fetchall()
    except Exception as e:
        return {"available": False,
                "why": "%s: %s" % (type(e).__name__, str(e)[:140])}
    finally:
        con.close()
    out = {}
    for fy, tag, value, filed in rows:
        y = out.setdefault(int(fy), {"fiscal_year": int(fy), "metrics": {},
                                     "filed": str(filed) if filed else None})
        for metric_name, spec in METRICS.items():
            if tag in spec["tags"]:
                # First tag in the family wins, so a filer reporting both the
                # old and the new revenue tag is not counted twice.
                y["metrics"].setdefault(metric_name, float(value))
    return {"available": True, "cik": int(cik),
            "name": ident[0] if ident else None,
            "sic": ident[1] if ident else None,
            "years": [out[k] for k in sorted(out)],
            "vintage_note": "`filed` is a real publication date, so these "
                            "carry genuine published vintages back to 2009 - "
                            "better vintage history than the official meso "
                            "layer beside them"}

def cohort_firms(sic2, year=2023, limit=15):
    """The largest filers in a cohort, by total assets as filed.

    Size is measured within the cohort, never across - the audit's central
    warning. Assets rather than revenue, because revenue is exactly the metric
    some cohorts correctly do not report.
    """
    if not available():
        return []
    con = _con()
    con.execute("SET enable_progress_bar=false")
    try:
        rows = con.execute("""
            SELECT s.cik, any_value(s.name) AS name, any_value(s.sic) AS sic,
                   max(n.value) AS assets
            FROM read_parquet(?, hive_partitioning=true) s
            JOIN read_parquet(?, hive_partitioning=true) n USING (adsh)
            WHERE substr(s.sic, 1, 2) = ? AND TRY_CAST(s.fy AS INTEGER) = ?
              AND s.form LIKE '10-K%' AND n.tag = 'Assets'
              AND n.qtrs = 0 AND n.coreg IS NULL
            GROUP BY 1 ORDER BY assets DESC NULLS LAST LIMIT ?""",
            [_glob("sub"), _glob("num"), sic2, year, int(limit)]).fetchall()
    except Exception:
        return []
    finally:
        con.close()
    return [{"cik": int(r[0]), "name": r[1], "sic": r[2],
             "assets": float(r[3]) if r[3] is not None else None}
            for r in rows]
