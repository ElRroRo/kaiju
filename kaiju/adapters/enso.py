"""NOAA CPC ENSO, as the Oceanic Nino Index.

The whole weather family is cheap because **Kaiju stores no rasters**: every
aggregate worth having already exists as a published series, and this one is a
single plain-text file back to 1950.

The channel from ENSO to global crop yields is **cited, not asserted** -
Iizumi et al. 2014, "Impacts of El Nino Southern Oscillation on the global
yields of major crops", Nature Communications 5:3712. Three further weather
channels were excluded from the registry for want of exactly this.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

URL = "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt"

# The file is keyed by overlapping three-month seasons. The convention is that
# a season is dated by its middle month, so DJF 1950 is January 1950.
SEASON_MID = {
    "DJF": 1, "JFM": 2, "FMA": 3, "MAM": 4, "AMJ": 5, "MJJ": 6,
    "JJA": 7, "JAS": 8, "ASO": 9, "SON": 10, "OND": 11, "NDJ": 12,
}


def parse_oni(text):
    """-> {"SST": {date: value}, "ANOM": {date: value}}"""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    head = lines[0].split()
    if head[:4] != ["SEAS", "YR", "TOTAL", "ANOM"]:
        raise net.NetError("ONI header changed: %r" % (head[:6],))
    sst, anom = {}, {}
    for ln in lines[1:]:
        f = ln.split()
        if len(f) != 4:
            continue
        seas, yr, total, an = f
        mon = SEASON_MID.get(seas)
        if mon is None:
            continue
        year = int(yr)
        # NDJ is centred on December of the *starting* year; DJF on January of
        # the following one. The file labels both by the year of the season's
        # middle month, so no shift is needed - but a wrong assumption here
        # would silently move every El Nino by a month.
        d = _dt.date(year, mon, 1)
        sst[d] = float(total)
        anom[d] = float(an)
    if len(anom) < 800:
        raise net.NetError("ONI returned only %d observations; expected 800+"
                           % len(anom))
    return {"SST": sst, "ANOM": anom}


@adapter("noaa_enso")
def fetch(ctx):
    text, _meta = net.get_text(URL, timeout=90)
    parsed = parse_oni(text)
    yield Series("ONI_SST", parsed["SST"],
                 title="Nino 3.4 sea surface temperature, 3-month mean",
                 unit="degC", freq="M", revising=True,
                 revision_window_days=400)
    yield Series("ONI_ANOM", parsed["ANOM"],
                 title="Oceanic Nino Index (Nino 3.4 anomaly)",
                 unit="degC", freq="M", revising=True,
                 revision_window_days=400)
