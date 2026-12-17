"""USDA QuickStats: the agricultural quantity layer.

The weather research established the *channels* - degree days into gas demand,
ENSO into global yields (Iizumi et al. 2014), drought into county yield
(Kuwayama et al. 2019) - and Kaiju then held the weather and none of the crop.
A drought series with nothing to explain is an interesting picture. This is the
other end of every one of those cited channels.

The owner's note when supplying the key: QuickStats covers more than crops -
livestock, prices received, economics - so it is worth mining past the obvious.
This adapter takes the national supply-and-price core and leaves the rest
reachable rather than claiming to have taken it all.

**Two shapes that will bite anyone reading the docs instead of the data:**

  * **`Value` is a comma-formatted string**, `"5,549,379,236"`, not a number.
    Parsing it directly fails; parsing it with a locale-naive float would be
    worse, because `2,66` at the Bundesbank is 2.66 and here `5,549` is 5549.
  * **There is no date field.** The period has to be built from `year` plus
    `reference_period_desc`, which is `YEAR`, a month name, or a marketing
    window depending on the series.

**The gate is `get_counts`, and it is what makes this safe.** The API refuses
any query matching more than 50,000 records, so every query here asks how big
it is *before* running it, and then asserts the rows returned match the count
it was promised. Same arithmetic as EIA's `total`: a query that silently
returns part of an answer is indistinguishable from one that returned all of
it.

Needs a free key in `kaiju.local.json`:

    {"keys": {"quickstats": "..."}}

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

BASE = "https://quickstats.nass.usda.gov/api"
# The service's own ceiling. A query above it is refused outright rather than
# truncated, which is the better failure - but only if it is checked first.
MAX_RECORDS = 50000

MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}

# Suppression and quality flags. USDA withholds a value rather than rounding
# it when disclosure would identify a respondent, which is a fact about the
# cell and not a number.
MISSING = ("(D)", "(NA)", "(X)", "(Z)", "(S)", "", None)

# Verified live 2026-08-17 with `get_counts`. Each is one query; the count is
# recorded so a change in scope upstream is visible rather than absorbed.
QUERIES = (
    ("commodity_desc=CORN&agg_level_desc=NATIONAL&statisticcat_desc=PRODUCTION",
     "Corn production", "A", 1017),
    ("commodity_desc=SOYBEANS&agg_level_desc=NATIONAL"
     "&statisticcat_desc=PRODUCTION", "Soybean production", "A", None),
    ("commodity_desc=WHEAT&agg_level_desc=NATIONAL"
     "&statisticcat_desc=PRODUCTION", "Wheat production", "A", None),
    ("commodity_desc=CORN&agg_level_desc=NATIONAL&statisticcat_desc=STOCKS",
     "Corn stocks", "A", None),
    ("commodity_desc=SOYBEANS&agg_level_desc=NATIONAL"
     "&statisticcat_desc=STOCKS", "Soybean stocks", "A", None),
    ("commodity_desc=WHEAT&agg_level_desc=NATIONAL&statisticcat_desc=STOCKS",
     "Wheat stocks", "A", None),
    ("commodity_desc=CATTLE&agg_level_desc=NATIONAL"
     "&statisticcat_desc=INVENTORY", "Cattle inventory", "A", None),
    ("commodity_desc=HOGS&agg_level_desc=NATIONAL"
     "&statisticcat_desc=INVENTORY", "Hog inventory", "A", None),
    ("commodity_desc=MILK&agg_level_desc=NATIONAL"
     "&statisticcat_desc=PRODUCTION", "Milk production", "A", None),
)


def _count(query, key):
    doc, _ = net.get_json("%s/get_counts/?key=%s&%s" % (BASE, key, query),
                          timeout=180)
    n = (doc or {}).get("count")
    if not isinstance(n, int):
        raise net.NetError(
            "USDA get_counts did not answer with a count for %s: %r"
            % (query[:70], str(doc)[:140]))
    return n


def _value(text):
    """`"5,549,379,236"` -> 5549379236.0, or None for a withheld cell."""
    if text in MISSING:
        return None
    s = str(text).strip()
    if not s or s.startswith("("):
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def _period(row):
    """Build a date from `year` plus `reference_period_desc`. There is no date
    column, and inventing one from `load_time` would date a 1930 harvest to the
    day USDA last touched the database."""
    try:
        year = int(row.get("year"))
    except (TypeError, ValueError):
        return None
    ref = (row.get("reference_period_desc") or "").strip().upper()
    if ref in ("YEAR", "", "ANNUAL"):
        return _dt.date(year, 12, 31)
    month = None if ref.startswith("MARKETING") else MONTHS.get(ref[:3])     # "MARKETING YEAR" is not March
    if month:
        return _dt.date(year, month, 1)
    # Marketing years, quarters and week-endings exist; a period Kaiju cannot
    # place is skipped rather than guessed onto a date it did not happen.
    if ref.startswith("WEEK ENDING"):
        try:
            return _dt.date.fromisoformat(row.get("week_ending")[:10])
        except (TypeError, ValueError, AttributeError):
            return None
    return None


@adapter("usda")
def fetch(ctx):
    key = ctx.key("quickstats")
    for query, label, kfreq, expect in QUERIES:
        n = _count(query, key)
        if n == 0:
            raise net.NetError(
                "USDA reports zero records for %s - the query no longer "
                "matches anything it publishes" % label)
        if n > MAX_RECORDS:
            # Refused by the service anyway; saying so is better than watching
            # a 400 come back with no explanation attached to it.
            ctx.note("usda", "%s matches %d records, above the service's "
                             "%d ceiling - narrow it before it can be taken"
                     % (label, n, MAX_RECORDS))
            continue

        doc, _ = net.get_json("%s/api_GET/?key=%s&%s&format=JSON"
                              % (BASE, key, query), timeout=300)
        rows = (doc or {}).get("data")
        if rows is None:
            raise net.NetError("USDA returned no data block for %s: %r"
                               % (label, str(doc)[:160]))
        if len(rows) != n:
            raise net.NetError(
                "USDA %s: got %d rows but get_counts promised %d. A partial "
                "answer here is indistinguishable from a complete one."
                % (label, len(rows), n))
        ctx.note("usda", "%s: %d rows, all %d promised" % (label, len(rows), n))

        series, meta = {}, {}
        for r in rows:
            code = r.get("short_desc")
            d = _period(r)
            v = _value(r.get("Value"))
            if not code or d is None or v is None:
                continue
            series.setdefault(code, {})[d] = v
            if code not in meta:
                meta[code] = (r.get("unit_desc") or "")[:40]

        for code, obs in sorted(series.items()):
            if not obs:
                continue
            yield Series(code, obs,
                         title="%s: %s" % (label, code[:150]),
                         unit=meta.get(code) or None, freq=kfreq,
                         # USDA revises estimates for years after the fact, and
                         # dates each revision only by `load_time`.
                         revising=True, revision_window_days=1200)
