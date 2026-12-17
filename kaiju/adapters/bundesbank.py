"""Bundesbank BBSIS: the Svensson-derived German zero-coupon curve.

These series survived the 30 June 2026 retirement of the legacy time-series
database, whose front end is now a hard 404. With the Fed's GSW curve back to
1961 and the SNB's Confederation yields, Kaiju holds **three independent
long-history fitted term structures on the same methodology family**, so no
single institution's platform decision can take the curve layer out.

Two shapes to respect, neither guessable from the endpoint:
  * the payload is **German-locale CSV** - semicolon separated, comma decimal
    separator, metadata rows before the data;
  * it carries a **`Stand vom`** timestamp, which is a real publication date,
    so these land as `vintage_kind = published`.
"""

import datetime as _dt

from . import Series, adapter
from .. import net, store

URL = ("https://api.statistiken.bundesbank.de/rest/data/BBSIS/"
       "D.I.ZAR.ZI.EUR.S1311.B.A604.%s.R.A.A._Z._Z.A"
       "?format=csv%s")

MATURITIES = [("R01XX", 1), ("R02XX", 2), ("R03XX", 3), ("R05XX", 5),
              ("R07XX", 7), ("R10XX", 10), ("R15XX", 15), ("R20XX", 20),
              ("R30XX", 30)]


def parse_bbk_csv(text):
    """-> (stand_vom_date or None, {date: value})"""
    obs, stand = {}, None
    for ln in text.replace("\r\n", "\n").split("\n"):
        f = ln.split(";")
        if not f:
            continue
        if f[0] == "Stand vom" and len(f) > 1 and f[1].strip():
            try:
                stand = _dt.datetime.strptime(
                    f[1].strip()[:10], "%d.%m.%Y").date()
            except ValueError:
                stand = None
        if len(f) < 2 or len(f[0]) != 10 or f[0][4] != "-":
            continue
        raw = f[1].strip().strip('"')
        if not raw or raw == ".":
            continue
        try:
            # German decimal comma. Reading this as a thousands separator
            # would turn 2,66% into 266%, which is exactly the kind of error
            # that looks like a regime change to an anomaly scan.
            obs[_dt.date.fromisoformat(f[0])] = float(raw.replace(",", "."))
        except ValueError:
            continue
    return stand, obs


@adapter("bundesbank")
def fetch(ctx):
    for key, years in MATURITIES:
        window = "" if ctx.backfill else "&lastNObservations=60"
        text, _ = net.get_text(URL % (key, window), timeout=120)
        stand, obs = parse_bbk_csv(text)
        if not obs:
            raise net.NetError(
                "BBSIS %s returned no observations - the key space moved" % key)
        kw = {}
        if stand:
            kw = {"vintage_kind": store.PUBLISHED, "vintage_date": stand}
        yield Series("DE_ZERO_%dY" % years, obs,
                     title="German government zero-coupon yield, %d year "
                           "(Svensson-derived)" % years,
                     unit="pct", freq="D", revising=True,
                     revision_window_days=30, **kw)
