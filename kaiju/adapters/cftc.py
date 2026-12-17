"""CFTC Commitments of Traders, over Socrata.

Live and unauthenticated. Its `open_interest_all` field closed the
exchange-open-interest scope item outright - CME and ICE bulk feeds turned out
to be unnecessary, which is a rare case of a source removing work rather than
adding it.

Positioning is stored as three series per contract: open interest, and the
*net* non-commercial and commercial positions. Net rather than long and short
separately, because the gross legs move together with open interest and the
net is what carries the positioning signal.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

# Ordered DESC on purpose. Socrata applies $limit *after* $order, so ascending
# order plus a limit returns the oldest N weeks - which looks like perfectly
# good data until you read the dates and find the newest print is from 2001.
BASE = ("https://publicreporting.cftc.gov/resource/6dca-aqww.json"
        "?cftc_contract_market_code=%s"
        "&$order=report_date_as_yyyy_mm_dd%%20DESC&$limit=%d")

# Contract code -> short name. Chosen for macro reach rather than volume:
# rates, FX, energy, metals and grain.
CONTRACTS = {
    "020601": "UST_10Y",
    "020604": "UST_2Y",
    "042601": "USD_INDEX",
    "099741": "EUR_FX",
    "097741": "JPY_FX",
    "096742": "GBP_FX",
    "092741": "CHF_FX",
    "067651": "WTI_CRUDE",
    "023651": "NATGAS",
    "088691": "GOLD",
    "084691": "SILVER",
    "085692": "COPPER",
    "001602": "WHEAT_SRW",
    "005602": "CORN",
    "13874A": "SP500_E_MINI",
}

FIELDS = (("open_interest_all", "OI", "Open interest", "contracts"),
          ("noncomm_positions_long_all", None, None, None))


def _f(row, name):
    v = row.get(name)
    if v in (None, ""):
        return None
    try:
        return float(v)
    except ValueError:
        return None


@adapter("cftc")
def fetch(ctx):
    limit = 4000 if ctx.backfill else 160
    for code, short in sorted(CONTRACTS.items()):
        rows, _ = net.get_json(BASE % (code, limit), timeout=120)
        if not rows:
            # An empty array with a 200 is Socrata's way of saying the filter
            # matched nothing - a contract code that quietly changed. Loudly.
            raise net.NetError(
                "CFTC returned no rows for contract %s (%s); the market code "
                "has moved" % (code, short))
        oi, net_nc, net_c = {}, {}, {}
        for r in rows:
            raw = r.get("report_date_as_yyyy_mm_dd")
            if not raw:
                continue
            d = _dt.date.fromisoformat(raw[:10])
            v = _f(r, "open_interest_all")
            if v is not None:
                oi[d] = v
            nl, ns = (_f(r, "noncomm_positions_long_all"),
                      _f(r, "noncomm_positions_short_all"))
            if nl is not None and ns is not None:
                net_nc[d] = nl - ns
            cl, cs = (_f(r, "comm_positions_long_all"),
                      _f(r, "comm_positions_short_all"))
            if cl is not None and cs is not None:
                net_c[d] = cl - cs
        for suffix, obs, label in (
                ("OI", oi, "open interest"),
                ("NONCOMM_NET", net_nc, "non-commercial net position"),
                ("COMM_NET", net_c, "commercial net position")):
            if obs:
                yield Series("%s.%s" % (short, suffix), obs,
                             title="CFTC %s, %s" % (short, label),
                             unit="contracts", freq="W", revising=True,
                             revision_window_days=60)
