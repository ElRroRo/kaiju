"""Crypto history beyond Bitstamp: Binance archive, Coinbase and Kraken daily candles.

Three keyless public sources, all verified live 2026-11-04 from the local machine:

**Binance** (`binance`), the public data archive `data.binance.vision` plus two
public API hosts. A universe of 20 USDT pairs (BTC, ETH, BNB, XRP, ADA, DOGE,
TRX, LINK, LTC, BCH, XLM, ETC, DOT, AVAX, SOL, UNI, ATOM, NEAR, FIL, ALGO),
chosen as large, long-lived and still listed (MATIC is excluded: it was
migrated to POL and the old pair stopped). Per pair:

    BINANCE_<SYM>USDT_CLOSE   daily close, spot, USDT
    BINANCE_<SYM>USDT_QVOL    daily quote-asset volume, spot, USDT
    BINANCE_<SYM>USDT_FUNDING perpetual-futures funding paid per UTC day, percent
                              (the sum of that day's 8-hourly rates)

Spot history comes from the archive's monthly zips (from each pair's listing,
2017-08 for BTC), funding history from the monthly zips of USD-M futures (from
2020-01; the product launched in late 2019 and the archive has no earlier
file). The archive lags a few days, so the last two calendar months and the
nightly run use the API: `data-api.binance.vision/api/v3/klines` (the market-data
host, no key) and `fapi.binance.com/fapi/v1/fundingRate`.

**The timestamp trap, found on the live archive: from January 2025 the spot
archive writes MICROSECONDS** (`1735689600000000`) where it wrote milliseconds
before (`1733011200000`). Read as milliseconds the later files date to the year
56,000. `_ts` normalises by magnitude and the tests carry a real file of each
kind.

A day still forming (today, UTC) is never stored.

**Coinbase** (`coinbase`): Exchange API `api.exchange.coinbase.com/products/
<PAIR>/candles?granularity=86400`, 300 candles a request, no key; daily from
2015. Twelve USD pairs. Rows are `[time, low, high, open, close, volume]`.
**Kraken** (`kraken`): `api.kraken.com/0/public/OHLC?interval=1440`. Kraken
returns only the latest 720 candles (about two years of days), so its history is
what it is; the older record needs the trade files, which are not taken. Ten USD
pairs. Both store the daily close (and Coinbase/Kraken base volume).

Exchange prices are not revised, so none of these is marked revising.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io
import zipfile

from . import Series, adapter
from .. import net

ARCHIVE = "https://data.binance.vision/data/"
SPOT_API = "https://data-api.binance.vision/api/v3/klines"
FAPI = "https://fapi.binance.com/fapi/v1/fundingRate"

BINANCE_BASES = ("BTC", "ETH", "BNB", "XRP", "ADA", "DOGE", "TRX", "LINK", "LTC", "BCH", "XLM", "ETC", "DOT",
                 "AVAX", "SOL", "UNI", "ATOM", "NEAR", "FIL", "ALGO")
# first month with an archive file, measured against the live archive on 2026-11-04 (see the report)
SPOT_START = {"BNB": "2017-11", "XRP": "2018-05", "ADA": "2018-04", "DOGE": "2019-07", "TRX": "2018-06",
              "LINK": "2019-01", "LTC": "2017-12", "BCH": "2019-11", "XLM": "2018-05", "ETC": "2018-06",
              "DOT": "2020-08", "AVAX": "2020-09", "SOL": "2020-08", "UNI": "2020-09", "ATOM": "2019-04",
              "NEAR": "2020-10", "FIL": "2020-10", "ALGO": "2019-06"}
FUND_START = {"BNB": "2020-02", "DOGE": "2020-07", "DOT": "2020-08", "AVAX": "2020-09", "SOL": "2020-09",
              "UNI": "2020-09", "ATOM": "2020-02", "NEAR": "2020-10", "FIL": "2020-10", "ALGO": "2020-06"}
DEFAULT_SPOT_START = "2017-08"
DEFAULT_FUND_START = "2020-01"


def _ts(t):
    """A Binance timestamp in seconds, milliseconds or microseconds -> UTC datetime."""
    t = int(t)
    if t > 10 ** 14:          # microseconds (spot archive from 2025-01)
        t //= 10 ** 6
    elif t > 10 ** 11:        # milliseconds
        t //= 10 ** 3
    return _dt.datetime.fromtimestamp(t, _dt.timezone.utc)


def parse_klines(rows, today):
    """Binance kline rows (lists or CSV fields) -> ({date: close}, {date: quote volume}), dropping today."""
    close, qvol = {}, {}
    for r in rows:
        if not r or not str(r[0]).strip().lstrip("-").isdigit():
            continue          # a header line in newer archive files
        d = _ts(r[0]).date()
        if d >= today:
            continue
        close[d] = float(r[4])
        qvol[d] = float(r[7])
    return close, qvol


def parse_klines_zip(data, today):
    zf = zipfile.ZipFile(io.BytesIO(data))
    text = zf.read(zf.namelist()[0]).decode("utf-8")
    return parse_klines(list(csv.reader(io.StringIO(text))), today)


def parse_funding_rows(events, today):
    """[(datetime, rate fraction)] -> {date: sum of the day's rates in percent}, dropping today."""
    out = {}
    for t, rate in events:
        d = t.date()
        if d >= today:
            continue
        out[d] = out.get(d, 0.0) + 100.0 * rate
    return out


def parse_funding_zip(data):
    zf = zipfile.ZipFile(io.BytesIO(data))
    text = zf.read(zf.namelist()[0]).decode("utf-8")
    ev = []
    for r in csv.reader(io.StringIO(text)):
        if not r or not r[0].strip().isdigit():
            continue
        ev.append((_ts(r[0]), float(r[2])))
    return ev


def parse_funding_api(payload):
    if not isinstance(payload, list):
        raise net.NetError("Binance fundingRate gave %r, expected a list" % (str(payload)[:80],))
    return [(_ts(x["fundingTime"]), float(x["fundingRate"])) for x in payload]


def months(first, last):
    """Inclusive 'YYYY-MM' strings."""
    y, m = int(first[:4]), int(first[5:7])
    ly, lm = int(last[:4]), int(last[5:7])
    while (y, m) <= (ly, lm):
        yield "%04d-%02d" % (y, m)
        m += 1
        if m == 13:
            y, m = y + 1, 1


def _archive(path):
    try:
        body, _ = net.get(ARCHIVE + path, timeout=120)
        return body
    except net.NetError as e:
        if e.status == 404:
            return None
        raise


def _month_minus(today, n):
    y, m = today.year, today.month - n
    while m < 1:
        y, m = y - 1, m + 12
    return "%04d-%02d" % (y, m)


def _epoch_ms(d):
    return int(_dt.datetime(d.year, d.month, d.day, tzinfo=_dt.timezone.utc).timestamp() * 1000)


@adapter("binance")
def fetch_binance(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    arch_last = _month_minus(today, 2)        # the archive is complete up to two months back
    api_from = _dt.date(int(arch_last[:4]), int(arch_last[5:7]), 1) + _dt.timedelta(days=32)
    api_from = _dt.date(api_from.year, api_from.month, 1) if ctx.backfill else today - _dt.timedelta(days=10)
    for base in BINANCE_BASES:
        sym = base + "USDT"
        close, qvol, fund = {}, {}, {}
        if ctx.backfill:
            for mo in months(SPOT_START.get(base, DEFAULT_SPOT_START), arch_last):
                body = _archive("spot/monthly/klines/%s/1d/%s-1d-%s.zip" % (sym, sym, mo))
                if body is not None:
                    c, v = parse_klines_zip(body, today)
                    close.update(c)
                    qvol.update(v)
            for mo in months(FUND_START.get(base, DEFAULT_FUND_START), arch_last):
                body = _archive("futures/um/monthly/fundingRate/%s/%s-fundingRate-%s.zip" % (sym, sym, mo))
                if body is not None:
                    fund.update(parse_funding_zip_days(body, today))
        payload, _ = net.get_json("%s?symbol=%s&interval=1d&limit=1000&startTime=%d" % (SPOT_API, sym, _epoch_ms(api_from)))
        if not isinstance(payload, list):
            raise net.NetError("Binance klines %s gave %r" % (sym, str(payload)[:80]))
        c, v = parse_klines(payload, today)
        close.update(c)
        qvol.update(v)
        fp, _ = net.get_json("%s?symbol=%s&limit=1000&startTime=%d" % (FAPI, sym, _epoch_ms(api_from)))
        fund.update(parse_funding_rows(parse_funding_api(fp), today))
        if not close:
            raise net.NetError("Binance %s: no spot candles at all" % sym)
        yield Series("BINANCE_%s_CLOSE" % sym, close, title="Binance %s spot daily close (USDT)" % sym,
                     unit="usdt", freq="D")
        yield Series("BINANCE_%s_QVOL" % sym, qvol, title="Binance %s spot daily quote volume (USDT)" % sym,
                     unit="usdt", freq="D")
        if fund:
            yield Series("BINANCE_%s_FUNDING" % sym, fund,
                         title="Binance %s USD-M perpetual funding paid per UTC day (percent, sum of 8-hourly rates)" % sym,
                         unit="pct", freq="D")


def parse_funding_zip_days(data, today):
    return parse_funding_rows(parse_funding_zip(data), today)


# ------------------------------------------------------------------- Coinbase
COINBASE = "https://api.exchange.coinbase.com/products/%s/candles?granularity=86400&start=%s&end=%s"
COINBASE_PAIRS = ("BTC", "ETH", "SOL", "XRP", "ADA", "DOGE", "LTC", "LINK", "AVAX", "DOT", "BCH", "XLM")
COINBASE_FIRST = _dt.date(2015, 7, 20)


def parse_coinbase(rows, today):
    """[[time, low, high, open, close, volume]] -> ({date: close}, {date: base volume}), dropping today."""
    close, vol = {}, {}
    for r in rows:
        d = _dt.datetime.fromtimestamp(int(r[0]), _dt.timezone.utc).date()
        if d >= today:
            continue
        close[d] = float(r[4])
        vol[d] = float(r[5])
    return close, vol


@adapter("coinbase")
def fetch_coinbase(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    start = COINBASE_FIRST if ctx.backfill else today - _dt.timedelta(days=20)
    for base in COINBASE_PAIRS:
        close, vol = {}, {}
        lo = start
        while lo < today:
            hi = min(lo + _dt.timedelta(days=299), today)
            payload, _ = net.get_json(COINBASE % (base + "-USD", lo.isoformat() + "T00:00:00Z", hi.isoformat() + "T00:00:00Z"))
            if not isinstance(payload, list):
                raise net.NetError("Coinbase %s gave %r" % (base, str(payload)[:80]))
            c, v = parse_coinbase(payload, today)
            close.update(c)
            vol.update(v)
            lo = hi + _dt.timedelta(days=1)
        if not close:
            raise net.NetError("Coinbase %s-USD: no candles from %s" % (base, start))
        yield Series("COINBASE_%s_USD_CLOSE" % base, close, title="Coinbase %s-USD daily close" % base, unit="usd", freq="D")
        yield Series("COINBASE_%s_USD_VOLUME" % base, vol, title="Coinbase %s-USD daily volume (%s)" % (base, base),
                     unit="coins", freq="D")


# --------------------------------------------------------------------- Kraken
KRAKEN = "https://api.kraken.com/0/public/OHLC?pair=%s&interval=1440"
KRAKEN_PAIRS = {"BTC": "XBTUSD", "ETH": "ETHUSD", "SOL": "SOLUSD", "XRP": "XRPUSD", "ADA": "ADAUSD",
                "DOGE": "XDGUSD", "LTC": "LTCUSD", "LINK": "LINKUSD", "DOT": "DOTUSD", "AVAX": "AVAXUSD"}


def parse_kraken(payload, today):
    """Kraken OHLC reply -> ({date: close}, {date: base volume}), dropping today. Raises on an error reply."""
    if payload.get("error"):
        raise net.NetError("Kraken OHLC error: %r" % (payload["error"],))
    res = payload.get("result") or {}
    keys = [k for k in res if k != "last"]
    if len(keys) != 1:
        raise net.NetError("Kraken OHLC result has pairs %r, expected exactly one" % keys)
    close, vol = {}, {}
    for r in res[keys[0]]:
        d = _dt.datetime.fromtimestamp(int(r[0]), _dt.timezone.utc).date()
        if d >= today:
            continue
        close[d] = float(r[4])
        vol[d] = float(r[6])
    return close, vol


@adapter("kraken")
def fetch_kraken(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    for base, pair in KRAKEN_PAIRS.items():
        payload, _ = net.get_json(KRAKEN % pair)
        close, vol = parse_kraken(payload, today)
        if not close:
            raise net.NetError("Kraken %s: no candles" % pair)
        yield Series("KRAKEN_%s_USD_CLOSE" % base, close, title="Kraken %s daily close (USD; last 720 days only)" % pair,
                     unit="usd", freq="D")
        yield Series("KRAKEN_%s_USD_VOLUME" % base, vol, title="Kraken %s daily volume (%s)" % (pair, base),
                     unit="coins", freq="D")
