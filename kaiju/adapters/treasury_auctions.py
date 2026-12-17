"""US Treasury auction results: high yield, bid-to-cover and offering size per security and term (batch us-text).

FiscalData (`api.fiscaldata.treasury.gov`, dataset "Treasury Securities Auctions
Data", endpoint `accounting/od/auctions_query`), keyless, US government public
data; history from 1979 in the dataset's description, and 1986-12-29 is the
oldest row the API returned on 2026-11-04 (measured, see the report).

**Series.** One group per security class and original term, three series each:
`UST_AUC_<CLASS>_<TERM>_YIELD`, `_BTC` (bid-to-cover) and `_OFFER` (offering
amount, USD billions). Classes: BILL, NOTE, BOND, TIPS (inflation-indexed, the
yield is a real yield) and FRN (floating rate; the "yield" is the high discount
margin). Cash-management bills (CMB) are left out: their terms are one-off
(2 to 339 days), they are a financing tool and not a benchmark, and 70 of the
90 CMB term groups seen have fewer than 12 auctions. A series needs at least
`MIN_OBS` auctions to be stored (`to_series(rows, min_obs=...)`).

**Reopenings.** A note, bond, TIPS or FRN reopening is filed under its ORIGINAL
term (a "9-Year 10-Month" auction is the 10-Year), from `original_security_term`,
so the 10-year series is one continuous line. Bills are NOT: a 13-week bill is
a reopening of a 26-week bill, so `original_security_term` says 26-Week for
both (found on the first live run, which merged them); bills use their own
`security_term`.

**Which yield.** Notes, bonds and TIPS: `high_yield`. Bills: the
`high_investment_rate` (bond-equivalent yield; the discount rate is a different
convention). FRNs: `high_discnt_margin`.

**Dates.** The observation date is the auction date; results are public at the
auction close (11:30 ET for bills, 13:00 ET for coupons), the same day. The API
also lists announced auctions whose results are still "null"; those rows are
skipped, never stored as zero (a row needs a result: a yield or a bid-to-cover). An auction day with two auctions of the same
class and term (cash-management bills) keeps the larger offering.

**Event rows.** Not stored: an auction is a dated event, but everything an event
row would say (size, strength, a tail) is already in these series, and a
"weak auction" event is better derived from the bid-to-cover series by the
event build than stored as text.

Pure ASCII by project convention.
"""

import datetime as _dt
import re

from . import Series, adapter
from .. import net

BASE = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query"
FIELDS = ("auction_date,security_type,security_term,original_security_term,high_yield,high_investment_rate,"
          "high_discnt_margin,bid_to_cover_ratio,offering_amt,floating_rate,inflation_index_security,"
          "cash_management_bill_cmb,cusip")
PAGE = 10000
MIN_OBS = 12


def _num(v):
    """The API writes missing values as the string "null"."""
    if v is None or str(v).strip().lower() in ("null", ""):
        return None
    return float(v)


def klass(row):
    if row.get("cash_management_bill_cmb") == "Yes":
        return "CMB"
    if row.get("floating_rate") == "Yes":
        return "FRN"
    if row.get("inflation_index_security") == "Yes":
        return "TIPS"
    return (row.get("security_type") or "").upper()


def term_code(text):
    """'10-Year' -> '10Y', '2-Year 11-Month' -> '2Y11M', '13-Week' -> '13W', '42-Day' -> '42D'."""
    parts = re.findall(r"(\d+)-(Year|Month|Week|Day)", text or "")
    if not parts:
        raise net.NetError("Treasury auction term not understood: %r" % (text,))
    return "".join(n + u[0] for n, u in parts)


def yield_field(cls):
    return {"BILL": "high_investment_rate", "CMB": "high_investment_rate", "FRN": "high_discnt_margin"}.get(cls, "high_yield")


def to_series(rows, min_obs=MIN_OBS):
    """Auction rows -> list of Series. Raises on a payload that has rows but no
    result at all (the dataset changed), never returns an empty list quietly."""
    if not rows:
        raise net.NetError("Treasury auctions: no rows")
    groups = {}
    for r in rows:
        btc = _num(r.get("bid_to_cover_ratio"))
        cls = klass(r)
        if btc is None and _num(r.get(yield_field(cls))) is None:     # announced, not yet auctioned
            continue
        if cls == "CMB":
            continue
        orig = r.get("original_security_term")
        use = r.get("security_term") if cls == "BILL" or orig in (None, "null") else orig
        term = term_code(use)
        d = _dt.date.fromisoformat(r["auction_date"])
        offer = _num(r.get("offering_amt"))
        g = groups.setdefault((cls, term), {})
        if d in g and (g[d]["offer"] or 0) >= (offer or 0):
            continue
        g[d] = {"yield": _num(r.get(yield_field(cls))), "btc": btc, "offer": offer}
    if not groups:
        raise net.NetError("Treasury auctions: %d rows but none with results" % len(rows))
    out = []
    for (cls, term), g in sorted(groups.items()):
        if len(g) < min_obs:
            continue
        base = "UST_AUC_%s_%s" % (cls, term)
        name = "%s %s auction" % (term, cls)
        ycol = {"FRN": "high discount margin", "TIPS": "high real yield"}.get(cls, "high yield")
        y = {d: v["yield"] for d, v in g.items() if v["yield"] is not None}
        if y:
            out.append(Series(base + "_YIELD", y, title="US Treasury %s, %s" % (name, ycol), unit="percent", freq="D"))
        b = {d: v["btc"] for d, v in g.items() if v["btc"] is not None}
        if b:
            out.append(Series(base + "_BTC", b, title="US Treasury %s, bid-to-cover ratio" % name, unit="ratio", freq="D"))
        o = {d: v["offer"] / 1e9 for d, v in g.items() if v["offer"] is not None}
        if o:
            out.append(Series(base + "_OFFER", o, title="US Treasury %s, offering amount" % name,
                              unit="USD billions", freq="D"))
    return out


def fetch_rows():
    rows, n = [], 1
    while True:
        payload, _ = net.get_json("%s?fields=%s&sort=auction_date&page%%5Bsize%%5D=%d&page%%5Bnumber%%5D=%d"
                                  % (BASE, FIELDS, PAGE, n))
        if "data" not in (payload or {}):
            raise net.NetError("Treasury auctions payload has no data: %r" % (list(payload or {})[:5],))
        rows += payload["data"]
        total = (payload.get("meta") or {}).get("total-pages") or 1
        if n >= int(total):
            return rows
        n += 1


@adapter("treasury_auctions")
def fetch(ctx):
    series = to_series(fetch_rows())
    if len(series) < 30:
        raise net.NetError("Treasury auctions gave only %d series; expected about 90" % len(series))
    for s in series:
        yield s
