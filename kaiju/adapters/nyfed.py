"""New York Fed reference rates: SOFR, EFFR, OBFR, TGCR, BGCR.

Tier A in `source_terms`: the New York Fed's terms grant a licence to "Access
the Content, manually or through an automated process" and to "Download,
store, and use Content in any format" (verified 2026-11-03). So these come
straight from the publisher, not through FRED, and a new install has them on.

Each rate gives its percent rate and its volume. The API marks revisions with
`revisionIndicator`, so the series are stored as revising with a short window.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

BASE = "https://markets.newyorkfed.org/api/rates"
RATES = {
    "SOFR": ("secured/sofr", "Secured Overnight Financing Rate (SOFR)", _dt.date(2018, 4, 2)),
    "TGCR": ("secured/tgcr", "Tri-Party General Collateral Rate (TGCR)", _dt.date(2018, 4, 2)),
    "BGCR": ("secured/bgcr", "Broad General Collateral Rate (BGCR)", _dt.date(2018, 4, 2)),
    "EFFR": ("unsecured/effr", "Effective Federal Funds Rate (EFFR)", _dt.date(2000, 7, 3)),
    "OBFR": ("unsecured/obfr", "Overnight Bank Funding Rate (OBFR)", _dt.date(2016, 3, 1)),
}


def parse(payload, kind):
    """refRates JSON -> ({date: rate}, {date: volume_bn}); asserts the shape."""
    rows = (payload or {}).get("refRates")
    if rows is None:
        raise net.NetError("NY Fed payload has no refRates: %r" % (list(payload or {})[:5],))
    rate, vol = {}, {}
    for r in rows:
        if r.get("type") != kind or r.get("percentRate") is None:
            continue
        d = _dt.date.fromisoformat(r["effectiveDate"])
        rate[d] = float(r["percentRate"])
        if r.get("volumeInBillions") is not None:
            vol[d] = float(r["volumeInBillions"])
    return rate, vol


@adapter("nyfed")
def fetch(ctx):
    today = _dt.date.today()
    for kind, (path, title, first) in RATES.items():
        start = first if ctx.backfill else today - _dt.timedelta(days=45)
        rate, vol = {}, {}
        y = start
        while y <= today:                     # one request per year keeps responses small
            end = min(_dt.date(y.year, 12, 31), today)
            payload, _ = net.get_json("%s/%s/search.json?startDate=%s&endDate=%s" % (BASE, path, y, end))
            r, v = parse(payload, kind)
            rate.update(r)
            vol.update(v)
            y = _dt.date(y.year + 1, 1, 1)
        if not rate:
            raise net.NetError("NY Fed %s returned no observations from %s" % (kind, start))
        yield Series(kind, rate, title=title, unit="percent", freq="D", revising=True, revision_window_days=10)
        if vol:
            yield Series(kind + "_VOL", vol, title=title + ", volume", unit="USD billions", freq="D",
                         revising=True, revision_window_days=10)
