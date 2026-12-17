"""Crypto: exchange prices, implied volatility, stablecoin supply, DeFi value.

Three keyless public APIs, verified live 2026-11-03:

- **Bitstamp** daily OHLC (`/api/v2/ohlc/<pair>/`), BTC/USD back to 2011-08-22,
  the longest continuous exchange record. Close only, 1,000 days per request.
- **Deribit DVOL** (`get_volatility_index_data`), the 30-day implied volatility
  index for BTC and ETH, daily from 2021-03.
- **DefiLlama**: total stablecoin supply (USD-pegged, circulating) and total
  DeFi value locked across chains. Its site terms are personal, non-commercial
  use (tier B); Kaiju sells no data and uses the official API.

Exchange prices are not revised, but a bar for "today" is still forming, so the
newest day is dropped until it has closed (UTC midnight).

Pure ASCII by project convention.
"""

import datetime as _dt
import time

from . import Series, adapter
from .. import net

BITSTAMP_PAIRS = {"btcusd": "Bitcoin", "ethusd": "Ether", "xrpusd": "XRP", "ltcusd": "Litecoin",
                  "solusd": "Solana", "linkusd": "Chainlink", "btceur": "Bitcoin (EUR)"}
DERIBIT = ("BTC", "ETH")


def _utc_day(ts):
    return _dt.datetime.fromtimestamp(int(ts), _dt.timezone.utc).date()


def bitstamp_close(rows, today):
    """Bitstamp ohlc rows -> {date: close}, dropping the still-forming day."""
    out = {}
    for r in rows:
        d = _utc_day(r["timestamp"])
        if d < today:
            out[d] = float(r["close"])
    return out


@adapter("bitstamp")
def fetch_bitstamp(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    for pair, name in BITSTAMP_PAIRS.items():
        start = _dt.datetime(2011, 8, 1, tzinfo=_dt.timezone.utc) if ctx.backfill else \
            _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=60)
        obs = {}
        t = int(start.timestamp())
        while True:
            payload, _ = net.get_json("https://www.bitstamp.net/api/v2/ohlc/%s/?step=86400&limit=1000&start=%d" % (pair, t))
            rows = ((payload or {}).get("data") or {}).get("ohlc")
            if rows is None:
                raise net.NetError("Bitstamp %s: no data.ohlc in %r" % (pair, list(payload or {})[:4]))
            if not rows:
                break
            obs.update(bitstamp_close(rows, today))
            last = int(rows[-1]["timestamp"])
            if len(rows) < 1000 or last <= t:
                break
            t = last + 86400
        if obs:
            yield Series("BITSTAMP_" + pair.upper(), obs, title="%s, %s close (Bitstamp)" % (name, pair[-3:].upper()),
                         unit=pair[-3:].upper(), freq="D", revising=False)


@adapter("deribit")
def fetch_deribit(ctx):
    now = int(time.time() * 1000)
    start = int(_dt.datetime(2021, 3, 1, tzinfo=_dt.timezone.utc).timestamp() * 1000) if ctx.backfill else \
        now - 90 * 86400 * 1000
    today = _dt.datetime.now(_dt.timezone.utc).date()
    for cur in DERIBIT:
        obs, t_end = {}, now
        while True:
            payload, _ = net.get_json("https://www.deribit.com/api/v2/public/get_volatility_index_data?"
                                      "currency=%s&resolution=1D&start_timestamp=%d&end_timestamp=%d" % (cur, start, t_end))
            res = (payload or {}).get("result")
            if not res or "data" not in res:
                raise net.NetError("Deribit %s: unexpected payload %r" % (cur, list(payload or {})[:4]))
            for ms, _o, _h, _l, c in res["data"]:
                d = _utc_day(ms / 1000)
                if d < today:
                    obs[d] = float(c)
            cont = res.get("continuation")
            if not cont or cont >= t_end:
                break
            t_end = cont
        if obs:
            yield Series("DVOL_" + cur, obs, title="Deribit %s implied volatility index (DVOL)" % cur,
                         unit="percent", freq="D", revising=False)


@adapter("defillama")
def fetch_defillama(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    rows, _ = net.get_json("https://stablecoins.llama.fi/stablecoincharts/all")
    if not isinstance(rows, list) or not rows or "totalCirculatingUSD" not in rows[-1]:
        raise net.NetError("DefiLlama stablecoins: unexpected payload")
    obs = {}
    for r in rows:
        d = _utc_day(r["date"])
        v = (r.get("totalCirculatingUSD") or {}).get("peggedUSD")
        if v is not None and d < today:
            obs[d] = float(v) / 1e9
    yield Series("LLAMA_STABLECOINS_USD", obs, title="USD stablecoins in circulation, total (DefiLlama)",
                 unit="USD billions", freq="D", revising=True, revision_window_days=30)
    rows, _ = net.get_json("https://api.llama.fi/v2/historicalChainTvl")
    if not isinstance(rows, list) or not rows or "tvl" not in rows[-1]:
        raise net.NetError("DefiLlama TVL: unexpected payload")
    obs = {_utc_day(r["date"]): float(r["tvl"]) / 1e9 for r in rows if r.get("tvl") and _utc_day(r["date"]) < today}
    yield Series("LLAMA_DEFI_TVL", obs, title="DeFi total value locked, all chains (DefiLlama)",
                 unit="USD billions", freq="D", revising=True, revision_window_days=30)
