"""OECD Economic Outlook: the only free forecast *vintages* that exist.

The design's fourth yardstick is "versus forecast or consensus,
**best-effort only**" - real consensus (Bloomberg, Econoday, Reuters polls) is
paid, so Kaiju uses free forecasts where they exist and says so on the tile.

What makes this source matter is not the forecasts but the **archive**. The
OECD publishes each past Economic Outlook edition as its own live dataflow
(`DSD_EO_114@DF_EO_114` through `..._118`, beside the current `DSD_EO@DF_EO`).
That is directly load-bearing for a design decision: measuring surprise
against what was *actually expected at the time* rather than against a forecast
quietly revised in afterwards - the same self-flattery trap the bitemporal
store exists to prevent one layer down.

**Two traps, both recorded before this was written and both real:**
  * dataflow IDs are **compound** - a bare `DF_EO_114` 404s;
  * `?format=sdmx-json` is **silently ignored**, so content type must be
    negotiated by `Accept` header or the reply is XML with a 200 on it.

**And one found here:** the payload uses `structures` (plural) in some replies
and `structure` (singular) in others, and `TIME_PERIOD` values arrive **out of
order** - `['2026','2025','2024','2023','2027']` - so an observation index must
be mapped through the declared value list rather than assumed sequential.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

# One request per (edition, indicator) across EVERY country: the country
# position is left empty, which SDMX reads as a wildcard. Fetching country by
# country meant 306 requests for a backfill and earned a 429 from OECD - which
# is the client being a bad citizen, not the source being hostile. 18 requests
# do the same work.
BASE = ("https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD,%s,/"
        ".%s.A?startPeriod=1990")
ACCEPT = "application/vnd.sdmx.data+json;version=1.0"

# Edition -> the dataflow that froze it. The current edition is what the OECD
# believes today; the archived ones are what it believed then.
EDITIONS = [("current", "DSD_EO@DF_EO")] + [
    ("eo%d" % n, "DSD_EO_%d@DF_EO_%d" % (n, n)) for n in range(114, 119)]

INDICATORS = {
    "GDPV_ANNPCT": ("Real GDP growth, OECD Economic Outlook", "pct"),
    "CPI_YTYPCT": ("Consumer price inflation, OECD Economic Outlook", "pct"),
    "UNR": ("Unemployment rate, OECD Economic Outlook", "pct"),
}

COUNTRIES = ["DEU", "FRA", "ITA", "ESP", "GBR", "USA", "JPN", "CAN", "AUS",
             "KOR", "MEX", "TUR", "POL", "NLD", "SWE", "CHE", "OECD"]


def decode(doc):
    """SDMX-JSON -> {country: {date: value}}. Tolerates both payload shapes."""
    data = doc.get("data") or doc
    structs = data.get("structures")
    struct = structs[0] if structs else data.get("structure")
    if not struct:
        return {}
    obs_dims = struct.get("dimensions", {}).get("observation") or []
    if not obs_dims:
        return {}
    periods = [v["id"] for v in obs_dims[0].get("values", [])]
    ser_dims = struct.get("dimensions", {}).get("series") or []
    # The series key "0:2:1" indexes into each series dimension's value list,
    # so the country has to be looked up rather than parsed out of a string.
    ref_pos = None
    for i, dim in enumerate(ser_dims):
        if dim.get("id") in ("REF_AREA", "LOCATION", "COUNTRY"):
            ref_pos = i
            break
    sets = data.get("dataSets") or []
    if not sets:
        return {}
    out = {}
    for key, ser in (sets[0].get("series") or {}).items():
        country = "ALL"
        if ref_pos is not None:
            try:
                idx = int(key.split(":")[ref_pos])
                country = ser_dims[ref_pos]["values"][idx]["id"]
            except (ValueError, IndexError, KeyError):
                country = "ALL"
        obs = {}
        for idx, val in (ser.get("observations") or {}).items():
            try:
                period = periods[int(idx)]
            except (ValueError, IndexError):
                continue
            if not val or val[0] is None:
                continue
            try:
                obs[_dt.date(int(period), 12, 31)] = float(val[0])
            except (TypeError, ValueError):
                continue
        if obs:
            out[country] = obs
    return out


@adapter("oecd_eo")
def fetch(ctx):
    editions = EDITIONS if ctx.backfill else EDITIONS[:1]
    wanted = set(COUNTRIES)
    for label, flow in editions:
        for ind, (title, unit) in sorted(INDICATORS.items()):
            try:
                doc, _ = net.get_json(BASE % (flow, ind), accept=ACCEPT,
                                      timeout=240, retries=2)
            except net.NetError as e:
                if e.status in (404, 400):
                    continue        # not every edition carries every series
                if e.status == 429:
                    # A rate limit is a fact about Kaiju's behaviour, not about
                    # the source's health. Stop asking rather than retrying
                    # harder - the archived editions are frozen history and
                    # will still be there tomorrow.
                    ctx.mark_unchanged(
                        "OECD rate-limited this run; stopped after the "
                        "editions already fetched. Archived vintages will be "
                        "picked up on a later --backfill.")
                    return
                raise
            for country, obs in sorted(decode(doc).items()):
                if country not in wanted:
                    continue
                # The edition is part of the identity, not a vintage stamp on
                # one series: EO 114 and the current edition are different
                # statements about the same year, and collapsing them would
                # destroy the only free forecast archive there is.
                yield Series("%s.%s.%s" % (country, ind, label), obs,
                             title="%s, %s (%s)" % (title, country, label),
                             unit=unit, freq="A", revising=True,
                             revision_window_days=1200)
