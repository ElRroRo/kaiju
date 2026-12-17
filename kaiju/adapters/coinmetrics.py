"""Coin Metrics community network data: 20 assets x 14 metrics, daily (batch tier-b). Tier B.

**Terms (tier B).** The community API (`https://community-api.coinmetrics.io/v4`) is keyless. The
open-data repository README (https://github.com/coinmetrics/data, read 2026-11-05) says: "Data is
made available under the CC BY-NC 4.0 license." and "This data is published in the hope it will be
useful, but without any warranty." Kaiju sells no data, and
whether a user's own use is non-commercial is theirs to judge (Setup names the licence); the attribution
(Coin Metrics) goes in the series titles.

**What is taken.** The catalogue (`/v4/catalog/assets`, measured 2026-11-05) lists 6,347 assets, 3,544
of them with community daily metrics; bitcoin and ether carry 31 community metrics each. This adapter
takes 20 large, long-lived assets and the 14 community metrics that measure network activity,
valuation and exchange flows (not the bookkeeping ones such as `AssetCompletionTime`):

    PriceUSD, CapMrktCurUSD, CapMVRVCur            price, market cap, market-to-realised value
    AdrActCnt, AdrBalCnt                           active addresses, addresses with a balance
    TxCnt, TxTfrCnt                                transactions, transfers
    FeeTotNtv, IssTotUSD, SplyCur                  fees (native), issuance (USD), supply
    FlowInExUSD, FlowOutExUSD                      flows into and out of exchanges (USD)
    HashRate                                       proof-of-work assets only
    volume_reported_spot_usd_1d                    reported spot volume (USD)

Code: `CM_<ASSET>_<METRIC>` (`CM_BTC_ADRACTCNT`). An asset/metric pair the asset does not carry is
absent from the response and is simply not yielded.

**Shape of the answer.** Values are strings (full precision), a missing value is `null` or absent, and
`<metric>-status` / `<metric>-status-time` keys flag provisional ("flash") figures; those are skipped
as data. History is complete from each asset's own first block (bitcoin: 2009-01-03). The day stamp
`time` is 00:00 UTC of the day described. A day still forming (today, UTC) is never stored. Coin
Metrics re-states recent days (reorgs, `flash` -> final), so every series is revising with a
14-day window. A bad asset or metric answers HTTP 400 with an error object and raises.

Rate limit: the community API allows 10 requests per 6 seconds; HOST_SPACING keeps 0.7 s.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

URL = ("https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=%s&metrics=%s&frequency=1d"
       "&start_time=%s&end_time=%s&page_size=10000")
ASSETS = ("btc", "eth", "ltc", "xrp", "bch", "doge", "ada", "xlm", "etc", "xmr", "dash", "zec", "algo",
          "xtz", "neo", "icp", "uni", "link", "usdt", "usdc")
METRICS = ("PriceUSD", "CapMrktCurUSD", "CapMVRVCur", "AdrActCnt", "AdrBalCnt", "TxCnt", "TxTfrCnt",
           "FeeTotNtv", "IssTotUSD", "SplyCur", "FlowInExUSD", "FlowOutExUSD", "HashRate",
           "volume_reported_spot_usd_1d")
LABEL = {"PriceUSD": "reference price (USD)", "CapMrktCurUSD": "market capitalisation (USD)",
         "CapMVRVCur": "market value to realised value", "AdrActCnt": "active addresses",
         "AdrBalCnt": "addresses with a balance", "TxCnt": "transactions", "TxTfrCnt": "transfers",
         "FeeTotNtv": "total fees (native units)", "IssTotUSD": "issuance (USD)",
         "SplyCur": "current supply (native units)", "FlowInExUSD": "flow into exchanges (USD)",
         "FlowOutExUSD": "flow out of exchanges (USD)", "HashRate": "mean hash rate",
         "volume_reported_spot_usd_1d": "reported spot volume (USD)"}
UNIT = {"PriceUSD": "usd", "CapMrktCurUSD": "usd", "CapMVRVCur": "ratio", "IssTotUSD": "usd",
        "FlowInExUSD": "usd", "FlowOutExUSD": "usd", "volume_reported_spot_usd_1d": "usd",
        "HashRate": "hashes_per_s"}


def _day(stamp):
    return _dt.date.fromisoformat(stamp[:10])


def parse(payload, today):
    """A timeseries/asset-metrics reply -> ({(asset, metric): {date: float}}, next_page_url or None).

    Raises on an error object, a missing `data` list, or a non-empty reply with no readable value at all.
    Today (UTC) and later are dropped; `null` values and `<metric>-status` keys are skipped.
    """
    if not isinstance(payload, dict):
        raise net.NetError("Coin Metrics gave %r, expected an object" % (str(payload)[:80],))
    if payload.get("error"):
        raise net.NetError("Coin Metrics error: %r" % (payload["error"],))
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise net.NetError("Coin Metrics reply has no data list: keys %r" % (sorted(payload)[:6],))
    out, seen = {}, 0
    for r in rows:
        d = _day(r["time"])
        for k, v in r.items():
            if k in ("asset", "time") or "-status" in k or v is None:
                continue
            seen += 1
            if d >= today:
                continue
            out.setdefault((r["asset"], k), {})[d] = float(v)
    if rows and not seen:
        raise net.NetError("Coin Metrics returned %d rows and no value at all (layout changed?)" % len(rows))
    return out, payload.get("next_page_url")


def _title(asset, metric):
    return "Coin Metrics community: %s %s, daily (CC BY-NC 4.0)" % (asset.upper(), LABEL.get(metric, metric))


def _code(asset, metric):
    return "CM_%s_%s" % (asset.upper(), metric.upper())


@adapter("coinmetrics")
def fetch(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    start = _dt.date(2009, 1, 1) if ctx.backfill else today - _dt.timedelta(days=21)
    for asset in ASSETS:
        got = {}
        url = URL % (asset, ",".join(METRICS), start.isoformat(), today.isoformat())
        pages = 0
        while url:
            payload, _ = net.get_json(url)
            part, url = parse(payload, today)
            for k, obs in part.items():
                got.setdefault(k, {}).update(obs)
            pages += 1
            if pages > 20:
                raise net.NetError("Coin Metrics %s: more than 20 pages" % asset)
        if not got:
            raise net.NetError("Coin Metrics %s: no observations from %s" % (asset, start))
        for metric in METRICS:
            obs = got.get((asset, metric))
            if obs:
                yield Series(_code(asset, metric), obs, title=_title(asset, metric), unit=UNIT.get(metric, "count"),
                             freq="D", revising=True, revision_window_days=14)
