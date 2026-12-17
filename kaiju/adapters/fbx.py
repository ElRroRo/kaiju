"""Freightos Baltic Index (FBX): the free weekly figures on Freightos' own pages (batch tier-b). Tier B.

**What is free (measured 2026-11-05).** https://fbx.freightos.com/ shows the global FBX ("Current FBX
$3,513.40") with a 13-week chart, and a ticker of the twelve lane indices. Each lane has its own page
(`/enterprise/terminal/fbx-01-china-to-north-america-west-coast/`...) with that lane's 13-week chart. The
chart data is embedded in the page as JSON: `window.frProductIntroChartData[...] = [{"ticker":"FBX",
"indexDate":"2026-10-30","value":3513.4}, ...]` (weekly, Fridays). The longer "historical chart" page
(/ocean-freight-rates-historical-chart/) says "To protect the underlying data, results here may vary
slightly from the actual data points" and is NOT used; the page offers a CSV only by request ("contact ...
if you're interested in a CSV version of data"). The full history needs Freightos Terminal, which is not free.

**Terms (tier B, stated honestly).** https://www.freightos.com/terms-and-conditions/ (read 2026-11-05) is an
index of Freightos' product terms and contains no clause on reading the public FBX pages; robots.txt
(same day) disallows only `/category/`, `/search/`, translated `?type=` pages, PDFs and the like, not these
pages. No licence is stated for the figures, so the licence field says "no data licence stated; free
metrics on public pages, longer history only by request or paid". Kaiju sells no data; the adapter
reads the 13 pages once a day at a polite 3-second spacing.

**History starts when Kaiju first reads it, 13 weeks back.** The page carries the last 13 index dates only;
so for the five acceptance episodes (2001-2022) this source has nothing, and it is a forward accumulator
(the FBX itself began in 2017; the FRED freight set and Drewry WCI sit beside it). Each night rewrites the
13 weeks, which are the same figures unless Freightos restated one.

    FBX_GLOBAL                       Freightos Baltic Index, US$ per 40ft container, global composite
    FBX01 ... FBX26 (12 lanes)       lane indices, US$ per 40ft container (FBX01 = China/East Asia to North
                                     America West Coast ... FBX26 = Europe to South America West Coast)

**Cross-check.** The main page's ticker shows each lane's latest value rounded to a whole dollar; the lane
page's own last chart point must equal it to within one dollar, or the adapter raises (a changed or
mixed-up page, never a quiet wrong number).

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import re

from . import Series, adapter
from .. import net

MAIN = "https://fbx.freightos.com/"
LANE_PAGE = "https://www.freightos.com/enterprise/terminal/%s/"
LANES = {
    "FBX01": ("fbx-01-china-to-north-america-west-coast", "China/East Asia to North America West Coast"),
    "FBX02": ("fbx-02-north-america-west-coast-to-china", "North America West Coast to China/East Asia"),
    "FBX03": ("fbx-03-china-to-north-america-east-coast", "China/East Asia to North America East Coast"),
    "FBX04": ("fbx-04-north-america-east-coast-to-china", "North America East Coast to China/East Asia"),
    "FBX11": ("fbx-11-china-to-northern-europe", "China/East Asia to Northern Europe"),
    "FBX12": ("fbx-12-northern-europe-to-china", "Northern Europe to China/East Asia"),
    "FBX13": ("fbx-13-china-to-mediterranean", "China/East Asia to Mediterranean"),
    "FBX14": ("fbx-14-mediterranean-to-china", "Mediterranean to China/East Asia"),
    "FBX21": ("fbx-21-north-america-east-coast-to-northern-europe", "North America East Coast to Northern Europe"),
    "FBX22": ("fbx-22-northern-europe-to-north-american-east-coast", "Northern Europe to North America East Coast"),
    "FBX24": ("fbx-24-europe-to-south-america-east-coast", "Europe to South America East Coast"),
    "FBX26": ("fbx-26-europe-to-south-america-west-coast", "Europe to South America West Coast"),
}
_CHART = re.compile(r"frProductIntroChartData\[[^\]]*\]\s*=\s*(\[.*?\]);", re.S)
_TICKER = re.compile(r"frProductIntroTickerData\[[^\]]*\]\s*=\s*(\[.*?\]);", re.S)


def parse_chart(page, ticker):
    """A page's embedded chart JSON -> {date: value} for `ticker` (e.g. 'FBX', 'FBX01'). Raises if absent or empty."""
    m = _CHART.search(page)
    if not m:
        raise net.NetError("FBX page has no embedded chart data (layout changed, or a login wall)")
    pts = json.loads(m.group(1))
    obs = {}
    for p in pts:
        if p.get("ticker") != ticker:
            raise net.NetError("FBX chart holds ticker %r, expected %r" % (p.get("ticker"), ticker))
        obs[_dt.date.fromisoformat(p["indexDate"])] = float(p["value"])
    if not obs:
        raise net.NetError("FBX chart data for %s is empty" % ticker)
    return obs


def parse_ticker(page):
    """The ticker JSON -> {label: whole-dollar value}. Raises if absent."""
    m = _TICKER.search(page)
    if not m:
        raise net.NetError("FBX page has no embedded ticker data")
    out = {}
    for p in json.loads(m.group(1)):
        out[p["label"]] = float(p["value"].replace("$", "").replace(",", ""))
    if "FBX" not in out:
        raise net.NetError("FBX ticker has no global FBX entry: %r" % sorted(out))
    return out


def _get(url):
    body, _ = net.get(url, accept="text/html")
    return body.decode("utf-8", "replace")


@adapter("fbx")
def fetch(ctx):
    main = _get(MAIN)
    ticker = parse_ticker(main)
    glob = parse_chart(main, "FBX")
    if abs(round(glob[max(glob)]) - ticker["FBX"]) > 1:
        raise net.NetError("FBX main page: chart ends at %s but the ticker says %s" % (glob[max(glob)], ticker["FBX"]))
    yield Series("FBX_GLOBAL", glob, title="Freightos Baltic Index, global composite (US$ per 40ft container, weekly)",
                 unit="usd_per_40ft", freq="W")
    for code, (slug, label) in LANES.items():
        obs = parse_chart(_get(LANE_PAGE % slug), code)
        if code in ticker and abs(round(obs[max(obs)]) - ticker[code]) > 1:
            raise net.NetError("FBX %s: lane page ends at %s but the main ticker says %s" % (code, obs[max(obs)], ticker[code]))
        yield Series(code, obs, title="Freightos Baltic Index %s, %s (US$ per 40ft container, weekly)" % (code, label),
                     unit="usd_per_40ft", freq="W")
