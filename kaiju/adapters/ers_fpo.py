"""USDA ERS Food Price Outlook: the department's own forecasts of food CPI inflation, every month since 2002 (batch world-rest). Tier A.

ERS publishes the Food Price Outlook (FPO) monthly with downloadable CSVs, no key.
The file used is "Historical Consumer Price Index (CPI) forecast series"
(`.../historical-consumer-price-index-cpi-forecast-series.csv`, 2.1 MB, 28,622
rows on 2026-11-05): for each of 22 food CPI items, each forecast month from
2002-07 to 2026-10 (292 months), the forecast percent change in the item's annual
CPI for the year being forecast (this year, or next year from mid-year) with its
lower bound, midpoint and upper bound.

**What this adds that Kaiju does not have (the duplication check).** The CPI food
indexes themselves are BLS data already in the store; the outcome is not new. The
*forecast* path is: what USDA expected, month by month, for each item, which is the
"expectation" half of a food-price surprise. 792 of the 28,622 rows have an empty
value (an item not yet forecast in 2002) and are skipped.

Series, 22 items x 3 attributes x 2 horizons = 132:
`ERS_FPO_<ITEM>_<MID|LO|HI>_H<0|1>`, percent, monthly. `H0` is the forecast for the
year in which the forecast was made, `H1` for the following year. The observation
date is the first day of the forecast month.

**Where the file is.** The `/media/<id>/...` number changes with releases, so the
link is read from the data-product page each run and matched by file name, the way
the Pink Sheet adapter reads its link.

**Terms.** USDA ERS data are US government works; the page's terms were not found at
the one guessed address (`/about-ers/policies-and-links`, HTTP 404), so the registry
says `unstated` rather than quote what was not read. Federal-government statistical
releases carry no copyright bar to storage.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io
import re

from . import Series, adapter
from .. import net

PAGE = "https://www.ers.usda.gov/data-products/food-price-outlook"
FILE = "historical-consumer-price-index-cpi-forecast-series.csv"
ATTR = {"Lower bound of forecast interval": "LO", "Midpoint of forecast interval": "MID",
        "Upper bound of forecast interval": "HI"}
NEED = ("Consumer Price Index item", "Month of forecast", "Year of forecast", "Year being forecast", "Attribute",
        "Forecast percent change")


def slug(item):
    return re.sub(r"[^A-Z0-9]+", "_", item.upper()).strip("_")


def find_link(page_html):
    m = re.search(r'href="(/media/\d+/%s)[^"]*"' % re.escape(FILE), page_html)
    if not m:
        raise net.NetError("ERS Food Price Outlook page has no link to %s" % FILE)
    return "https://www.ers.usda.gov" + m.group(1)


def parse(text):
    """CSV text -> list of Series. Raises on a missing column, an unknown attribute, or no rows."""
    rd = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not rd.fieldnames or any(c not in rd.fieldnames for c in NEED):
        raise net.NetError("ERS FPO CSV lacks columns %s: %r" % (NEED, (rd.fieldnames or [])[:8]))
    groups, titles, n = {}, {}, 0
    for r in rd:
        n += 1
        attr = ATTR.get(r["Attribute"])
        if attr is None:
            raise net.NetError("ERS FPO CSV has an unknown attribute %r" % r["Attribute"])
        if r["Forecast percent change"].strip() == "":
            continue
        h = int(r["Year being forecast"]) - int(r["Year of forecast"])
        if h not in (0, 1):
            raise net.NetError("ERS FPO CSV forecasts %d years ahead" % h)
        code = "ERS_FPO_%s_%s_H%d" % (slug(r["Consumer Price Index item"]), attr, h)
        d = _dt.date(int(r["Year of forecast"]), int(r["Month of forecast"]), 1)
        groups.setdefault(code, {})[d] = float(r["Forecast percent change"])
        titles[code] = "USDA ERS forecast, %s CPI, %s, %s year" % (
            r["Consumer Price Index item"], {"LO": "lower bound", "MID": "midpoint", "HI": "upper bound"}[attr],
            "current" if h == 0 else "next")
    if n == 0 or not groups:
        raise net.NetError("ERS FPO CSV has no usable rows")
    return [Series(c, groups[c], title=titles[c], unit="percent", freq="M") for c in sorted(groups)]


@adapter("ers_fpo")
def fetch(ctx):
    page, _ = net.get(PAGE)
    body, _ = net.get(find_link(page.decode("utf-8", "replace")))
    series = parse(body.decode("utf-8", "replace"))
    if len(series) < 100:
        raise net.NetError("ERS FPO gave only %d series; expected about 132" % len(series))
    for s in series:
        yield s
