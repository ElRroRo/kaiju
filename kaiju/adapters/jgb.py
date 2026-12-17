"""Japan Ministry of Finance: JGB benchmark yields, 1974 to today (batch world-rest). Tier A-/B.

Two CSV files on `www.mof.go.jp/english/policy/jgbs/reference/interest_rate/`:
`historical/jgbcme_all.csv` (1.2 MB, 1974-09-24 to the previous business day;
the server sends ETag and Last-Modified) and `jgbcme.csv` (the current month,
447 bytes on 2026-11-05). Layout: a title line, then `Date,1Y,2Y,3Y,4Y,5Y,6Y,7Y,
8Y,9Y,10Y,15Y,20Y,25Y,30Y,40Y`, then `1974/9/24,10.327,...`; "-" is a tenor not
yet issued (the 10Y begins later than 1974). Percent, daily.

Series `MOF_JGB_<tenor>` for all fifteen tenors. Measured 2026-11-05: 13,333
lines in the historical file, last row 2026/10/30.

**Terms.** The site's footer reads "Copyright (c) Ministry of Finance Japan. All
Rights Reserved." and no separate terms page was found (the guessed
`/english/copyright.htm` is HTTP 404). No licence text allows or bars storage, so
the registry says `unstated`, as for other sources where verification found no
text. The file is an official statistical series offered for download.

**Backfill vs nightly.** Backfill reads the historical file; the nightly reads the
tiny current-month file and, in the first week of a month (when it may not yet
hold the previous month's tail), the historical file as well.

Pure ASCII by project convention.
"""

import datetime as _dt
import re

from . import Series, adapter
from .. import net

BASE = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/"
HISTORICAL = BASE + "historical/jgbcme_all.csv"
CURRENT = BASE + "jgbcme.csv"
DATE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")


def parse(text):
    """CSV text -> {tenor: {date: yield}}. Raises on a missing header, an unknown layout or no rows."""
    lines = text.replace("\r", "").split("\n")
    head = None
    out = {}
    n = 0
    for l in lines:
        cells = [c.strip().strip('"') for c in l.split(",")]
        if cells and cells[0] == "Date":
            head = cells[1:]
            out = {t: {} for t in head if t}
            continue
        m = DATE.match(cells[0]) if cells else None
        if not m:
            continue
        if head is None:
            raise net.NetError("JGB CSV has data before its 'Date,1Y,...' header")
        d = _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        n += 1
        for t, v in zip(head, cells[1:]):
            if t and v not in ("-", ""):
                out[t][d] = float(v)
    if head is None or n == 0 or not any(out.values()):
        raise net.NetError("JGB CSV has no header or no rows")
    if "10Y" not in out:
        raise net.NetError("JGB CSV has no 10Y column: %r" % (head,))
    return out


def _merge(*parts):
    out = {}
    for p in parts:
        for t, obs in p.items():
            out.setdefault(t, {}).update(obs)
    return out


@adapter("jgb")
def fetch(ctx):
    today = _dt.date.today()
    parts = []
    if ctx.backfill or today.day <= 7:
        body, _ = net.get(HISTORICAL)
        parts.append(parse(body.decode("shift_jis", "replace")))
    body, _ = net.get(CURRENT)
    parts.append(parse(body.decode("shift_jis", "replace")))
    merged = _merge(*parts)
    for tenor, obs in merged.items():
        if obs:
            yield Series("MOF_JGB_" + tenor, obs, title="Japan MOF: JGB benchmark yield, %s" % tenor,
                         unit="percent", freq="D")
