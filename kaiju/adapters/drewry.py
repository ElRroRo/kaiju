"""Drewry World Container Index: the headline and the lanes named in the weekly commentary (batch tier-b). Tier B.

**Terms (tier B).** https://www.drewry.co.uk/terms, read 2026-11-05: "User may print off one copy, and may
download extracts, of any page(s) from the Website for his/her personal use. User must not use any part of the
Content for commercial purposes without obtaining a licence to do so from Drewry or its licensors." and
"User may use downloaded material only for User's personal, internal use." Nothing in the terms bans
automated access, and https://www.drewry.co.uk/robots.txt (read the same day) disallows only the CMS
paths, with `Crawl-delay: 10` (HOST_SPACING keeps 10 s). One polite fetch a day of a public page is
within "personal, internal use"; Kaiju sells no data, and a user's own use is theirs to judge.
Drewry's page says the full table is for registered users of the Container Freight Portal; only what the
free article prints is taken.

**What the page gives (measured 2026-11-05).** The article
`/supply-chain-advisors/supply-chain-expertise/world-container-index-assessed-by-drewry` holds the CURRENT
Thursday assessment only. The chart and the eight-lane table are Canva embeds (pictures), but the commentary
prints the headline and, each week, the lanes it discusses, in sentences such as "decreased 3% to $4,429 per
40ft container" and "rates from Shanghai to Los Angeles fell 6% to $7,514 per 40ft container".

    DREWRY_WCI_COMPOSITE          World Container Index, US$ per 40ft container
    DREWRY_WCI_<FROM>_<TO>        a lane named in the commentary (SHANGHAI_LOSANGELES, ...)

**History starts the day Kaiju first reads it.** There is no archive on the free page, so the series
accumulate one point a week from the first run: nothing for the five acceptance episodes. That is the
source's limit, stated, not worked around (the Wayback Machine and the paid portal are not used). The
nightly runs daily; an unchanged assessment date re-writes the same point.

**Failing loudly.** The headline sentence and the assessment date are mandatory: a page without them
raises (a changed layout, or a login wall), it never yields zero series quietly. A lane the commentary
does not mention that week is simply absent that week.

Pure ASCII by project convention.
"""

import datetime as _dt
import html as _html
import re

from . import Series, adapter
from .. import net

URL = "https://www.drewry.co.uk/supply-chain-advisors/supply-chain-expertise/world-container-index-assessed-by-drewry"
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
_NAME = r"[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*"


def _text(page):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S)
    t = _html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def parse(page):
    """The WCI article HTML -> (assessment date, {code: US$ per 40ft}). Raises on a missing headline or date."""
    t = _text(page)
    m = re.search(r"Our detailed assessment for \w+day,? (\d{1,2}) ([A-Z][a-z]{2})[a-z]* (\d{4})", t)
    if not m or m.group(2) not in _MONTHS:
        raise net.NetError("Drewry WCI page has no 'Our detailed assessment for <weekday>, <d> <Mon> <yyyy>' line")
    day = _dt.date(int(m.group(3)), _MONTHS[m.group(2)], int(m.group(1)))
    h = re.search(r"World Container Index \(WCI\)[^$]{0,200}?\$([\d,]+) per 40ft", t)
    if not h:
        raise net.NetError("Drewry WCI page has no headline '(WCI) ... $N per 40ft' sentence")
    out = {"DREWRY_WCI_COMPOSITE": float(h.group(1).replace(",", ""))}
    for a, b, v in re.findall(r"from (%s) to (%s)[^$]{0,60}?\$([\d,]+) per 40ft" % (_NAME, _NAME), t):
        out["DREWRY_WCI_%s_%s" % (a.replace(" ", "").upper(), b.replace(" ", "").upper())] = float(v.replace(",", ""))
    return day, out


@adapter("drewry_wci")
def fetch(ctx):
    body, _ = net.get(URL, accept="text/html")
    day, vals = parse(body.decode("utf-8", "replace"))
    if day < _dt.date.today() - _dt.timedelta(days=21):
        raise net.NetError("Drewry WCI page is stale: its assessment is dated %s" % day)
    for code, v in vals.items():
        label = "composite" if code.endswith("COMPOSITE") else "lane " + code[len("DREWRY_WCI_"):].replace("_", " to ").lower()
        yield Series(code, {day: v}, title="Drewry World Container Index, %s (US$ per 40ft container, weekly Thursday)" % label,
                     unit="usd_per_40ft", freq="W")
