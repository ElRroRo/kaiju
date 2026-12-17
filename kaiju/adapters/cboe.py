"""Cboe volatility and strategy index history: VIX and its family.

**Tier C, the FRED route** (owner, 2026-11-03; `source_terms.py` "cboe"). Cboe's
terms say a user "may not otherwise copy, reproduce, alter, store either in hard
copy or in an electronic retrieval system ... without Cboe's prior written
consent", so a new install has this OFF with the terms quoted and the
"Recommended for full use" mark; the owner's build has it on. The files are the
ones Cboe's own index pages link, keyless:
`https://cdn.cboe.com/api/global/us_indices/daily_prices/<SYMBOL>_History.csv`.

Two shapes, both `MM/DD/YYYY` dates, one row per trading day, the whole history
in every file (so each run re-reads ~0.5 MB for VIX, much less for the rest):

- OHLC files `DATE,OPEN,HIGH,LOW,CLOSE`: the CLOSE is stored;
- single-column files `DATE,<SYMBOL>`.

Thirty indices answered 200 on 2026-11-04 and are taken, with first dates
measured then: VIX (1990), VIX9D (2011), VIX3M (2009), VIX6M (2008), VIX1Y
(2007), VVIX (2006), SKEW (1990), VXN, RVX, OVX, GVZ (2009), VXEEM (2011), VXD
(2009), single-stock VIX for AAPL, AMZN, GS, GOOG, IBM (2011), VXEFA (2008),
the strategy indices BXM (2002), BXMD (1986), PUT (1991), CNDR (1986), DSPX
(2014), implied-correlation COR1M/3M/6M/1Y (2006), VXTLT (2004) and VXHYG
(2015). EVZ, VXST, VXV, VXMT, COR1D and VIX_Ex answered 403 and are left out.

A file that answers but whose header is not what was verified raises; a symbol
that goes missing (403/404) is reported as a note on the run, not silently
skipped (the run fails only if NO file answers), because a dead index looks exactly like a flat one.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io

from . import Series, adapter
from .. import net

MIN_ROWS = 100
URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/%s_History.csv"
SYMBOLS = {
    "VIX": "Cboe Volatility Index (VIX)", "VIX9D": "Cboe 9-day volatility index", "VIX3M": "Cboe 3-month volatility index",
    "VIX6M": "Cboe 6-month volatility index", "VIX1Y": "Cboe 1-year volatility index",
    "VVIX": "Cboe VIX of VIX index (VVIX)", "SKEW": "Cboe SKEW index", "VXN": "Cboe Nasdaq-100 volatility index (VXN)",
    "RVX": "Cboe Russell 2000 volatility index (RVX)", "OVX": "Cboe crude oil volatility index (OVX)",
    "GVZ": "Cboe gold volatility index (GVZ)", "VXEEM": "Cboe emerging markets ETF volatility index",
    "VXD": "Cboe DJIA volatility index", "VXAPL": "Cboe Apple volatility index", "VXAZN": "Cboe Amazon volatility index",
    "VXGS": "Cboe Goldman Sachs volatility index", "VXGOG": "Cboe Google volatility index",
    "VXIBM": "Cboe IBM volatility index", "VXEFA": "Cboe EFA ETF volatility index",
    "BXM": "Cboe S&P 500 BuyWrite index (BXM)", "BXMD": "Cboe S&P 500 30-delta BuyWrite index",
    "PUT": "Cboe S&P 500 PutWrite index", "CNDR": "Cboe S&P 500 Iron Condor index",
    "DSPX": "Cboe S&P 500 dispersion index", "COR1M": "Cboe 1-month implied correlation index",
    "COR3M": "Cboe 3-month implied correlation index", "COR6M": "Cboe 6-month implied correlation index",
    "COR1Y": "Cboe 1-year implied correlation index", "VXTLT": "Cboe 20+ year Treasury bond ETF volatility index",
    "VXHYG": "Cboe high yield corporate bond ETF volatility index",
}


def parse(text, symbol):
    """One Cboe history CSV -> {date: value} (CLOSE of an OHLC file, or the single column)."""
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    if not rows:
        raise net.NetError("Cboe %s: empty file" % symbol)
    head = [h.strip().upper() for h in rows[0]]
    if head == ["DATE", "OPEN", "HIGH", "LOW", "CLOSE"]:
        col = 4
    elif head == ["DATE", symbol.upper()]:
        col = 1
    else:
        raise net.NetError("Cboe %s: header changed to %r" % (symbol, rows[0]))
    out, bad = {}, 0
    for r in rows[1:]:
        if len(r) <= col or not r[0].strip():
            continue
        try:
            m, d, y = r[0].strip().split("/")
            out[_dt.date(int(y), int(m), int(d))] = float(r[col])
        except ValueError:
            bad += 1
    if len(out) < MIN_ROWS or bad > 5:
        raise net.NetError("Cboe %s: %d rows parsed, %d bad" % (symbol, len(out), bad))
    return out


@adapter("cboe")
def fetch(ctx):
    dead = []
    got = 0
    for sym, title in SYMBOLS.items():
        try:
            body, _ = net.get(URL % sym, timeout=120)
        except net.NetError as e:
            if e.status in (403, 404):
                dead.append("%s(%s)" % (sym, e.status))
                continue
            raise
        obs = parse(body.decode("utf-8-sig", "replace") if isinstance(body, bytes) else body, sym)
        got += 1
        yield Series("CBOE_" + sym, obs, title=title + ", daily close", unit="index", freq="D")
    if got == 0:
        raise net.NetError("Cboe: no index file answered (%s)" % ", ".join(dead))
    if dead:
        ctx.note("cboe", "no file for %s" % ", ".join(dead))
