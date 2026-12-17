"""US Energy Information Administration: the physical energy layer.

The energy research adopted twenty sources and this is the one that carries the
numbers that actually move a barrel - the Weekly Petroleum Status Report's
stocks, the weekly natural gas storage figure, and the spot prices those two
argue with. Nothing in Kaiju covered energy *quantities* at all before this;
the store held prices of everything and inventories of nothing.

It also gives the design's consensus yardstick a second free forecast archive
in the Short-Term Energy Outlook, which is monthly rather than the OECD's
semi-annual - and the surveys research found that a monthly scan has no free
consensus between semi-annual releases for most of the world.

**The cap is the trap here, and EIA is honest about it.** Every response
carries `total`, the number of rows matching the query, and returns at most
5,000 of them along with a `warnings` block saying so. So the shape assertion
is arithmetic rather than a header check: **after paging, Kaiju must hold
exactly `total` rows.** Fewer means the pager stopped early, which is the same
failure PortWatch's ArcGIS service produces by a different route - a short
answer that looks exactly like a complete one.

Needs a free key in `kaiju.local.json`:

    {"keys": {"eia": "..."}}

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

BASE = "https://api.eia.gov/v2"
PAGE = 5000


class Route(object):
    __slots__ = ("path", "freq", "kfreq", "label", "expect")

    def __init__(self, path, freq, kfreq, label, expect):
        self.path = path
        self.freq = freq          # EIA's frequency parameter
        self.kfreq = kfreq        # Kaiju's frequency code
        self.label = label
        self.expect = expect      # rows seen when this was verified


# Verified live 2026-08-17, with the row count each returned. Chosen for what
# they answer rather than for size: stocks and storage are the weekly physical
# balance, spot prices are what that balance is priced into.
ROUTES = (
    Route("petroleum/stoc/wstk", "weekly", "W",
          "US petroleum stocks", 54834),
    Route("natural-gas/stor/wkly", "weekly", "W",
          "US natural gas storage", 6936),
    Route("petroleum/pri/spt", "weekly", "W",
          "Petroleum spot price", 19017),
)

# Excluded deliberately, and recorded so the reasoning is not re-derived.
# Both are real data; neither is worth its size for a question Kaiju currently
# asks, and both graduate the moment one does.
EXCLUDED = {
    "petroleum/sum/sndw": "773,987 rows - the full weekly supply and "
                          "disposition matrix, where stocks are the part that "
                          "moves a price",
    "total-energy": "564,241 rows of the Monthly Energy Review, most of it "
                    "annual history already covered elsewhere",
    "electricity/rto/region-data": "hourly, and Kaiju's finest resolution is "
                                   "daily by design",
}

MISSING = (None, "", ".", "Not Available", "NA", "w", "W")


def _page(route, start, offset, key):
    url = ("%s/%s/data/?api_key=%s&frequency=%s&data[0]=value"
           "&sort[0][column]=period&sort[0][direction]=asc"
           "&offset=%d&length=%d&start=%s"
           % (BASE, route.path, key, route.freq, offset, PAGE, start))
    doc, _ = net.get_json(url, timeout=240)
    resp = (doc or {}).get("response")
    if not isinstance(resp, dict) or "data" not in resp:
        # EIA reports failure inside a 200 body, so the status line says
        # nothing about whether this worked.
        raise net.NetError("EIA %s did not answer with a response/data block: "
                           "%r" % (route.path, str(doc)[:180]))
    # `total` comes back as a STRING, which is worth stating rather than
    # quietly coercing: `len(rows) >= total` then compares an int to a str and
    # raises, and the obvious "fix" of dropping the comparison would have
    # removed the only check that catches a short page.
    total = resp.get("total")
    try:
        total = int(total)
    except (TypeError, ValueError):
        total = None
    return resp.get("data") or [], total


@adapter("eia")
def fetch(ctx):
    key = ctx.key("eia")
    for route in ROUTES:
        start = "1900-01-01"
        if not ctx.backfill:
            start = (_dt.date.today() - _dt.timedelta(days=200)).isoformat()

        rows, offset, total = [], 0, None
        while True:
            page, total = _page(route, start, offset, key)
            rows.extend(page)
            if not page or len(rows) >= (total or 0):
                break
            offset += len(page)
            if offset > 2000000:
                raise net.NetError(
                    "EIA %s paging passed two million rows; the offset "
                    "parameter is being ignored" % route.path)

        # The assertion this adapter exists for. EIA states how many rows match
        # and hands back at most 5,000 at a time, so a pager that stops early
        # produces a plausible, complete-looking, wrong answer.
        if total is None:
            raise net.NetError(
                "EIA %s returned no `total`, so there is no way to tell a "
                "complete answer from a truncated one" % route.path)
        if len(rows) != total:
            raise net.NetError(
                "EIA %s: paged %d rows but the service says %d match. The "
                "pager stopped early, which looks exactly like complete data."
                % (route.path, len(rows), total))
        if not rows:
            raise net.NetError(
                "EIA %s returned zero rows since %s - the route has stopped "
                "publishing, or its frequency no longer exists"
                % (route.path, start))
        ctx.note("eia", "%s: %d rows, all %d the service reported"
                 % (route.path, len(rows), total))

        series, meta = {}, {}
        for r in rows:
            code = r.get("series")
            val = r.get("value")
            per = r.get("period")
            if not code or not per or val in MISSING:
                continue
            try:
                d = _dt.date.fromisoformat(str(per)[:10])
            except ValueError:
                continue
            try:
                series.setdefault(code, {})[d] = float(val)
            except (TypeError, ValueError):
                continue
            if code not in meta:
                meta[code] = (r.get("series-description") or code,
                              (r.get("units") or "")[:40])

        for code, obs in sorted(series.items()):
            title, unit = meta.get(code, (code, ""))
            yield Series(code, obs,
                         title="%s: %s" % (route.label, title[:150]),
                         unit=unit or None, freq=route.kfreq,
                         # EIA revises recent weeks as survey responses land.
                         revising=True, revision_window_days=200)
