"""ECB: the euro short-term rate and the euro area government yield curve (batch rates-gaps). Tier A.

The existing `ecb` source (kaiju/adapters/legacy.py, ECB_SERIES in kaiju/sources.py) holds eight series:
five FX reference rates and the AAA spot curve at 3M, 2Y and 10Y. This source adds what that one lacks and
does not repeat any of those eight keys:

    EST/B.EU000A2X2A25.WT     euro short-term rate (EUR STR), percent, from 2019-10-01
    YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_<m>   AAA-rated euro area government bonds, spot rate (Svensson),
                                           m = 1Y 5Y 7Y 20Y 30Y   (3M, 2Y, 10Y are already in `ecb`)
    YC/B.U2.EUR.4F.G_N_C.SV_C_YM.SR_<m>   all euro area government bonds, all ratings, spot rate,
                                           m = 3M 1Y 2Y 5Y 7Y 10Y 20Y 30Y

All 14 keys were fetched live on 2026-11-05 before they were listed here. The AAA curve is the safe-asset
curve and the all-issuers curve includes Italy, Spain and the rest, so the gap between them at one maturity
is the sovereign-risk premium; that is why both are taken.

Notes from the live responses:

- The Data Portal answers `format=csvdata` with a header row and quoted TITLE fields that contain commas, so
  the parser uses the csv module, not a split on commas (the legacy `sources.ecb` splits on commas, which is
  safe only for the columns it reads).
- The portal returned HTTP 504 with an HTML apology page on some calls the same afternoon; `net.get` retries,
  and the parser rejects an HTML body by checking the header, so a 200 with the wrong body is an error.
- The EUR STR key is the ECB's own published rate (`EST`, series B.EU000A2X2A25.WT); history starts when the
  ECB began publishing it.

Terms: the ECB disclaimer page, read 2026-11-05: "users of this website may make free use of the information
obtained directly from it subject to the following conditions: When such information is distributed or
reproduced, it must appear accurately and the ECB must be cited as the source." Tier A.

Pure ASCII by project convention.
"""

import csv as _csv
import datetime as _dt
import io as _io

from . import Series, adapter
from .. import net

BASE = "https://data-api.ecb.europa.eu/service/data/%s?format=csvdata%s"

AAA_MATS = ("1Y", "5Y", "7Y", "20Y", "30Y")
ALL_MATS = ("3M", "1Y", "2Y", "5Y", "7Y", "10Y", "20Y", "30Y")
_MAT_WORDS = {"3M": "3 months", "1Y": "1 year", "2Y": "2 years", "5Y": "5 years", "7Y": "7 years",
              "10Y": "10 years", "20Y": "20 years", "30Y": "30 years"}

SERIES = [("EST/B.EU000A2X2A25.WT", "ECB_ESTR", "ECB: euro short-term rate (EUR STR)")]
for _m in AAA_MATS:
    SERIES.append(("YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_" + _m, "ECB_YC_AAA_" + _m,
                   "ECB: euro area AAA government spot yield, %s" % _MAT_WORDS[_m]))
for _m in ALL_MATS:
    SERIES.append(("YC/B.U2.EUR.4F.G_N_C.SV_C_YM.SR_" + _m, "ECB_YC_ALL_" + _m,
                   "ECB: euro area all-issuers government spot yield, %s" % _MAT_WORDS[_m]))


def parse(text, key):
    """ECB csvdata -> {date: float}. Raises on a non-CSV body, a changed header, a wrong key or no rows."""
    rows = list(_csv.DictReader(_io.StringIO(text)))
    if not rows or not {"KEY", "TIME_PERIOD", "OBS_VALUE"} <= set(rows[0]):
        raise net.NetError("ECB %s: not an SDMX csvdata answer (starts %r)" % (key, text[:60]))
    want = key.replace("/", ".", 1)
    obs = {}
    for r in rows:
        if r["KEY"] != want:
            raise net.NetError("ECB %s: answer carries key %r" % (key, r["KEY"]))
        if r["OBS_VALUE"] in ("", "NaN"):
            continue
        try:
            obs[_dt.date.fromisoformat(r["TIME_PERIOD"])] = float(r["OBS_VALUE"])
        except ValueError:
            continue
    if not obs:
        raise net.NetError("ECB %s gave no usable observation" % key)
    return obs


@adapter("ecb_rates")
def fetch(ctx):
    window = "&startPeriod=1999-01-01" if ctx.backfill else "&lastNObservations=40"
    for key, code, title in SERIES:
        text, _ = net.get_text(BASE % (key, window), timeout=180)
        yield Series(code, parse(text, key), title=title, unit="percent", freq="D")
