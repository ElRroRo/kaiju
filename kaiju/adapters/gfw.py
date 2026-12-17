"""Global Fishing Watch: worldwide counts of vessel events per month (batch tier-b). Tier B. KEY-GATED.

**Terms (tier B).** https://globalfishingwatch.org/our-apis/documentation/docs/license-rate-limits (read
2026-11-05): "Terms of use, the CC BY-NC 4.0 noncommercial license, attribution requirements, and daily and
monthly API request limits." and "Our APIs are intended for non-commercial use." Limits: 50,000 requests a day and
1,500,000 a month; this adapter makes 5 per run. The API needs a personal token: register at
https://globalfishingwatch.org/our-apis/tokens (free, "issued instantly and do not expire"); unauthenticated
requests answer `{"error":"invalid token"}` with HTTP 401 (measured 2026-11-05 on `/v3/datasets` and
`/v3/events`). Put the token in `kaiju.local.json` as `keys.gfw` (or KAIJU_GFW). Kaiju sells no data; a
user's own use is theirs to judge, and the docs ask that Global Fishing Watch be attributed in anything published.

**BUILT WITHOUT A LIVE RESPONSE.** No token exists on this machine, so this adapter has never been run against the
real API; without the key it skips cleanly (`MissingKey`). The request and the response shape come from GFW's own
documentation (`/docs/v3/events/stats` and its Example 1, `llms-full.txt`, read 2026-11-05) and the test fixture is
that example response copied verbatim, NOT a live capture. Two things are unverified until a person reads the first
keyed run: that `timeseriesInterval` accepts `MONTH` (the documented examples use `YEAR` only), and the earliest
month with data. A run that returns an empty timeseries raises.

**What is taken.** `POST https://gateway.api.globalfishingwatch.org/v3/events/stats` with
`{"datasets": [...], "startDate", "endDate", "timeseriesInterval": "MONTH"}` and `Authorization: Bearer <token>`
returns `numEvents`, `numVessels`, `numFlags` and `timeseries: [{date, value}]`. One request per event type:

    GFW_FISHING_EVENTS_M    apparent fishing events         (public-global-fishing-events:latest)
    GFW_ENCOUNTER_EVENTS_M  encounters between vessels      (public-global-encounters-events:latest)
    GFW_LOITERING_EVENTS_M  loitering events                (public-global-loitering-events:latest)
    GFW_GAP_EVENTS_M        AIS-off ("gap") events          (public-global-gaps-events:latest)
    GFW_PORT_VISITS_M       port visits                     (public-global-port-visits-events:latest)

Each point is the month's count, dated the first of the month (the API's bucket start); the current month is
incomplete and is dropped. GFW says a lack of recorded events "does not confirm the absence of such activities":
AIS coverage changes over time, so a trend in these counts is partly a trend in satellite reception. The datasets
are `:latest`, so a re-processing by GFW restates history: the series are stored as revising with a 400-day window.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

URL = "https://gateway.api.globalfishingwatch.org/v3/events/stats"
EVENTS = (
    ("GFW_FISHING_EVENTS_M", "public-global-fishing-events:latest", "apparent fishing events"),
    ("GFW_ENCOUNTER_EVENTS_M", "public-global-encounters-events:latest", "vessel encounters"),
    ("GFW_LOITERING_EVENTS_M", "public-global-loitering-events:latest", "loitering events"),
    ("GFW_GAP_EVENTS_M", "public-global-gaps-events:latest", "AIS-off (gap) events"),
    ("GFW_PORT_VISITS_M", "public-global-port-visits-events:latest", "port visits"),
)
FIRST = "2012-01-01"


def parse(payload, first_incomplete):
    """A /v3/events/stats reply -> {first-of-month date: count}, months from `first_incomplete` on dropped.

    Raises on an error object, a missing or empty `timeseries`."""
    if not isinstance(payload, dict):
        raise net.NetError("GFW events/stats gave %r, expected an object" % (str(payload)[:80],))
    if payload.get("error") or payload.get("statusCode"):
        raise net.NetError("GFW events/stats error: %r" % (payload.get("error") or payload.get("message"),))
    ts = payload.get("timeseries")
    if not isinstance(ts, list) or not ts:
        raise net.NetError("GFW events/stats reply has no timeseries (keys %r)" % (sorted(payload)[:8],))
    out = {}
    for p in ts:
        d = _dt.date.fromisoformat(p["date"][:10])
        if d >= first_incomplete:
            continue
        out[d] = float(p["value"])
    return out


def _post(token, dataset, start, end):
    import json
    body = json.dumps({"datasets": [dataset], "startDate": start, "endDate": end, "timeseriesInterval": "MONTH"})
    raw, _ = net.get(URL, accept="application/json",
                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"}, data=body)
    return json.loads(raw.decode("utf-8"))


@adapter("gfw")
def fetch(ctx):
    token = ctx.key("gfw")                       # MissingKey -> a skip with the instruction
    today = _dt.datetime.now(_dt.timezone.utc).date()
    first_incomplete = today.replace(day=1)
    end = (first_incomplete - _dt.timedelta(days=1)).isoformat()
    start = FIRST if ctx.backfill else (first_incomplete - _dt.timedelta(days=400)).isoformat()
    got = 0
    for code, dataset, label in EVENTS:
        try:
            obs = parse(_post(token, dataset, start, end), first_incomplete)
        except net.NetError as e:
            # One dataset refusing the request (HTTP 422 on the first Colab run,
            # 2026-11-05) must not lose the others.
            ctx.note("gfw", "%s skipped: %s" % (dataset, str(e)[:120]))
            continue
        if not obs:
            ctx.note("gfw", "%s: no complete month between %s and %s" % (dataset, start, end))
            continue
        got += 1
        yield Series(code, obs, title="Global Fishing Watch: worldwide %s per month (CC BY-NC 4.0)" % label,
                     unit="count", freq="M", revising=True, revision_window_days=400)
    if not got:
        raise net.NetError("GFW: every dataset failed (see notes)")
