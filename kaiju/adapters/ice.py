"""ICE Clear Credit end-of-day CDS settlement prices.

**How this was found, because the method matters more than the source.** The
market-data research wave recorded ICE as "Tier 2 at best, and only via browser
rendering": all three candidate pages return HTTP 200 with the same ~72 KB
hydration shell, and no public JSON endpoint was discoverable without executing
the page. That was correct - and it was also a dead end for as long as Kaiju
had no browser.

Kaiju acquired one for its own UI testing, and `browser.fetch_json_via_page`
turns the problem around: rather than guessing the endpoint, watch what the
page itself asks for. It asks for `/api/cds-settlement-prices/icc-indexes`,
which then answers a plain HTTP client perfectly well. **The general lesson is
that "no public endpoint" often means "no documented endpoint", and a browser
is a discovery tool even when it is not the fetching tool.**

This closes a gap the research recorded as absent outright: sector and
single-name credit. 189 index instruments and ~1,128 single names, daily.

**Only the latest clearing date is served.** There is no history endpoint, so
this is a design decision in its purest form - every day the snapshotter does
not run is a day of credit pricing that cannot be bought back at any price.

**Licence: internal_only.** ICE publishes these prices free to view; the
redistributable feed is the paid Markit product. Under a design decision that
is labelled and warned about at export, never blocked.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

INDEXES = "https://www.ice.com/api/cds-settlement-prices/icc-indexes"
SINGLE_NAMES = "https://www.ice.com/api/cds-settlement-prices/icc-single-names"


def _rows(url):
    rows, _ = net.get_json(url, timeout=120)
    if not isinstance(rows, list) or not rows:
        raise net.NetError("ICE %s returned no rows" % url.rsplit("/", 1)[1])
    return rows


def _price(r):
    try:
        return float(r.get("eodPrice"))
    except (TypeError, ValueError):
        return None


@adapter("ice_cds")
def fetch(ctx):
    for r in _rows(INDEXES):
        v, d = _price(r), r.get("clearingDate")
        name = r.get("instrumentName")
        if v is None or not d or not name:
            continue
        yield Series("IDX." + name, {_dt.date.fromisoformat(d[:10]): v},
                     title="ICE Clear Credit settlement price, %s" % name,
                     unit="price", freq="D", revising=False)

    for r in _rows(SINGLE_NAMES):
        v, d = _price(r), r.get("clearingDate")
        name = r.get("instrumentName")
        if v is None or not d or not name:
            continue
        # AAUK.SNRFOR.EUR.MM14.100.2031-06-20 -> ticker, seniority, currency,
        # docclause, coupon, maturity. Kept whole as the code so the identifier
        # stays the source's own, and unpacked only for the human title.
        parts = name.split(".")
        entity = r.get("name") or parts[0]
        tenor = parts[-1] if len(parts) > 5 else ""
        yield Series("SN." + name, {_dt.date.fromisoformat(d[:10]): v},
                     title="ICE CDS settlement price, %s%s"
                           % (entity, (" to " + tenor) if tenor else ""),
                     unit="price", freq="D", revising=False)
