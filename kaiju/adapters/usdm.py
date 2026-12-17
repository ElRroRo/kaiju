"""US Drought Monitor, as a weekly state panel.

Kaiju stores no rasters. Every weather aggregate worth having already exists as
a published series, and this one is the most valuable of them because it is
**FIPS-keyed and weekly**, so it joins straight into the meso layer rather than
being a national average. Europe has no equivalent: the European Drought
Observatory is raster/GIS-only, so the US has drought by area and Europe has
pictures.

The channel to county yield is **cited, not asserted** - Kuwayama et al. 2019,
American Journal of Agricultural Economics 101(1): 0.1-1.2% yield loss per
drought week, reaching 8.0% in the worst category.

**Two traps, both found live, both silent.** The query parameters are
case-sensitive - `StartDate` works, `startdate` is ignored - and `aoi` wants a
**state FIPS code, not the postal abbreviation** its own field name suggests:
`aoi=31` returns Nebraska, `aoi=NE` returns nothing. Neither mistake produces
an error. Both produce HTTP 200 with an empty array, which is the same family
as OECD ignoring `?format=`.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

URL = ("https://usdmdataservices.unl.edu/api/StateStatistics/"
       "GetDroughtSeverityStatisticsByAreaPercent"
       "?aoi=%s&StartDate=%s&EndDate=%s&statisticsType=1")

# FIPS -> postal. The service keys on FIPS; the postal code is only for naming.
STATES = {"06": "CA", "48": "TX", "20": "KS", "31": "NE", "19": "IA",
          "17": "IL", "27": "MN", "38": "ND", "46": "SD", "40": "OK",
          "08": "CO", "30": "MT", "53": "WA", "41": "OR", "04": "AZ",
          "12": "FL", "13": "GA", "29": "MO", "05": "AR", "28": "MS"}

# D0 is "abnormally dry" and D4 "exceptional drought". D2+ is the coverage that
# maps to the yield literature; storing the whole ladder keeps that a choice
# rather than a decision baked into ingest.
LEVELS = ("D0", "D1", "D2", "D3", "D4")


def _d(s):
    return _dt.datetime.strptime(s, "%m/%d/%Y").date()


@adapter("usdm")
def fetch(ctx):
    end = _dt.date.today()
    start = _dt.date(2000, 1, 4) if ctx.backfill else end - _dt.timedelta(days=730)
    fmt = "%m/%d/%Y"
    for fips, st in sorted(STATES.items()):
        rows, _ = net.get_json(
            URL % (fips, start.strftime(fmt), end.strftime(fmt)),
            timeout=180)
        if not rows:
            raise net.NetError(
                "USDM returned an empty array for %s (FIPS %s) - check aoi is "
                "still a FIPS code and the dates are still StartDate/EndDate; "
                "both are silently ignored when wrong" % (st, fips))
        by_level = {lv: {} for lv in LEVELS}
        for r in rows:
            # Keys come back lower-camel: mapDate, validStart, d0..d4.
            raw = r.get("validStart") or r.get("mapDate")
            if not raw:
                continue
            try:
                d = (_dt.date.fromisoformat(raw[:10]) if "-" in raw[:10]
                     else _d(raw[:10]))
            except ValueError:
                continue
            for lv in LEVELS:
                v = r.get(lv.lower())
                if v in (None, ""):
                    continue
                try:
                    by_level[lv][d] = float(v)
                except (TypeError, ValueError):
                    pass
        for lv in LEVELS:
            if by_level[lv]:
                yield Series("%s.%s" % (st, lv), by_level[lv],
                             title="Share of %s in drought category %s or "
                                   "worse" % (st, lv),
                             unit="pct_area", freq="W", revising=True,
                             revision_window_days=60)
