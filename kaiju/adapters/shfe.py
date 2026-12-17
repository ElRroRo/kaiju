"""Shanghai Futures Exchange: daily settlement, volume and open interest by product (batch tier-b). Tier B.

**Terms (tier B).** https://www.shfe.com.cn/disclaimer/ ("Copyright statement", dated 2013-12-10, read
2026-11-05), clause 3, in the Chinese original: any organisation or person may, "on the premise of obeying
Chinese law and this statement ... browse and download the site's content for non-commercial purposes"
(`基于非商业目的浏览、下载本网站的内容`); without written permission nobody may "for the purpose of selling
to others for profit" (`以向他人出售牟利为目的`) use any of the content, "including copying, downloading, storing,
... by hard copy or electronic scraping systems" (`通过硬拷贝或电子抓取系统`...). The ban is on use for resale; Kaiju
sells no data, and its licence lets nobody charge for Kaiju itself. Stated, not assumed: the exchange also says
(clause 1) that the intellectual property in market statistics is its own.

**Source.** The page's own data feed, `https://www.shfe.cn/data/tradedata/future/dailydata/kx<YYYYMMDD>.dat`
(the file the "Daily data" page loads; `www.shfe.com.cn` serves the same content), JSON with
`o_curinstrument`: one row per contract (`PRODUCTID` such as `cu_f`, `DELIVERYMONTH` `2611`, prices,
`SETTLEMENTPRICE`, `VOLUME`, `OPENINTEREST`) plus `小计` (subtotal) rows and a `总计` (grand total) row,
which are skipped. A holiday has no file (HTTP 404); the adapter treats 404 as "not a trading day" and any
other failure as an error. Measured 2026-11-05: files exist from 2002-01-07 (38 contract rows: copper,
aluminium, rubber), 2008-09-16 has 76, 2020-03-16 has 237, 2026-01-05 has 331. The set of products grew
(zinc and gold and fuel oil by 2008-09, crude oil in 2018...). robots.txt is a 404.

**Series (per product `PRODUCTID` minus `_f`, upper case, e.g. CU):**

    SHFE_<P>_SETTLE   settlement price of the contract with the largest open interest that day (the "dominant
                      contract"), exchange units (CNY per tonne, per kg for gold...). It ROLLS: when the
                      dominant month changes the series jumps by the spread between months. Not a continuous
                      futures price.
    SHFE_<P>_VOLUME   volume summed over all contract months, lots
    SHFE_<P>_OI       open interest summed over all contract months, lots

The TAS products (`..._tas`) are skipped. A product needs a numeric settlement price on the day to appear.

**Backfill.** Walks every weekday from 2002-01-07 to yesterday, 0.5 s apart (about 6,900 requests, about an
hour); nightly reads the last 10 days. The most recent day is the day before today (UTC): the file for a day
is published after the Shanghai close.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import re

from . import Series, adapter
from .. import net

URL = "https://www.shfe.cn/data/tradedata/future/dailydata/kx%s.dat"
FIRST_DAY = _dt.date(2002, 1, 7)
_MONTH = re.compile(r"^\d{4}$")


def _num(v):
    if v is None or str(v).strip() == "":
        return None
    try:
        return float(v)
    except ValueError:
        return None


def parse_day(body):
    """One kx file -> {product: (settle of the largest-OI contract, total volume, total open interest)}.

    Raises on an undecodable file, a missing `o_curinstrument`, or a file with rows but not one usable product."""
    try:
        d = json.loads(body.decode("utf-8-sig"))
    except ValueError as e:
        raise net.NetError("SHFE daily file is not JSON: %s" % e)
    rows = d.get("o_curinstrument")
    if not isinstance(rows, list):
        raise net.NetError("SHFE daily file has no o_curinstrument list: keys %r" % sorted(d)[:8])
    prod = {}
    for r in rows:
        pid = str(r.get("PRODUCTID", "")).strip()
        if not pid.endswith("_f") or not _MONTH.match(str(r.get("DELIVERYMONTH", "")).strip()):
            continue                       # subtotal, grand total, TAS and non-futures rows
        settle, vol, oi = _num(r.get("SETTLEMENTPRICE")), _num(r.get("VOLUME")) or 0.0, _num(r.get("OPENINTEREST")) or 0.0
        if settle is None:
            continue
        p = prod.setdefault(pid[:-2].upper(), {"best": None, "vol": 0.0, "oi": 0.0})
        p["vol"] += vol
        p["oi"] += oi
        if p["best"] is None or oi > p["best"][0]:
            p["best"] = (oi, settle)
    if rows and not prod:
        raise net.NetError("SHFE daily file has %d rows and no usable futures product (layout changed?)" % len(rows))
    return {k: (v["best"][1], v["vol"], v["oi"]) for k, v in prod.items()}


def _days(start, end):
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += _dt.timedelta(days=1)


@adapter("shfe")
def fetch(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    end = today - _dt.timedelta(days=1)
    start = FIRST_DAY if ctx.backfill else end - _dt.timedelta(days=10)
    if ctx.backfill:
        # The whole archive (~6,900 daily files from a slow host) ran past
        # 3.5 hours at ~10 files a minute on 2026-11-05; a backfill covers the
        # episode windows and the last year, and the nightly accumulates on.
        from ..backfill import windows
        spans = [(max(a, FIRST_DAY), min(b, end)) for a, b in windows().values()]
        spans.append((end - _dt.timedelta(days=365), end))
        days = sorted({d for a, b in spans if a <= b for d in _days(a, b)})
    else:
        days = list(_days(start, end))
    settle, vol, oi = {}, {}, {}
    n_files = 0
    for d in days:
        try:
            body, _ = net.get(URL % d.strftime("%Y%m%d"), accept="application/json")
        except net.NetError as e:
            if e.status == 404:
                continue                   # a holiday: no file
            raise
        n_files += 1
        for p, (s, v, o) in parse_day(body).items():
            settle.setdefault(p, {})[d] = s
            vol.setdefault(p, {})[d] = v
            oi.setdefault(p, {})[d] = o
    if not n_files:
        raise net.NetError("SHFE: no daily file at all in the %d days asked for" % len(days))
    for p in sorted(settle):
        yield Series("SHFE_%s_SETTLE" % p, settle[p], title="SHFE %s futures, settlement price of the largest-open-interest contract (exchange units; rolls)" % p,
                     unit="cny", freq="D")
        yield Series("SHFE_%s_VOLUME" % p, vol[p], title="SHFE %s futures, volume summed over contract months (lots)" % p,
                     unit="lots", freq="D")
        yield Series("SHFE_%s_OI" % p, oi[p], title="SHFE %s futures, open interest summed over contract months (lots)" % p,
                     unit="lots", freq="D")
