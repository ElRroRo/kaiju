"""World Bank indicators - the globally-comparable annual spine.

Not SDMX, and one request per indicator returns every economy, so **global
coverage is nearly free here**. That matters for the founding premise: the
thing that moves the book may be an industry trend in a country nobody had
reason to watch, and a store that only holds the G7 cannot ever surface it.

The response's metadata block carries `lastupdated`, a real publication date,
so these land as `vintage_kind = published`. World Bank data revises heavily -
back years move as national accounts are rebased - which is exactly what the
bitemporal layer is for.
"""

import datetime as _dt

from . import Series, adapter
from .. import net, store

URL = ("https://api.worldbank.org/v2/country/all/indicator/%s"
       "?format=json&per_page=25000")

INDICATORS = {
    "NY.GDP.MKTP.KD.ZG": ("GDP growth", "pct"),
    "NY.GDP.PCAP.KD": ("GDP per capita, constant USD", "usd"),
    "FP.CPI.TOTL.ZG": ("Inflation, consumer prices", "pct"),
    "SL.UEM.TOTL.ZS": ("Unemployment rate, modelled ILO", "pct"),
    "BN.CAB.XOKA.GD.ZS": ("Current account balance, share of GDP", "pct"),
    "NE.EXP.GNFS.KD.ZG": ("Exports of goods and services, growth", "pct"),
    "GC.DOD.TOTL.GD.ZS": ("Central government debt, share of GDP", "pct"),
    "FR.INR.LEND": ("Lending interest rate", "pct"),
}


@adapter("worldbank")
def fetch(ctx):
    for ind, (label, unit) in sorted(INDICATORS.items()):
        payload, _ = net.get_json(URL % ind, timeout=180)
        if not isinstance(payload, list) or len(payload) < 2:
            # The World Bank reports its own errors *inside* a 200 body, as a
            # one-element list holding a message. Status codes say nothing.
            raise net.NetError("World Bank returned no data block for %s: %r"
                               % (ind, str(payload)[:160]))
        meta, rows = payload[0], payload[1] or []
        pub = None
        if meta.get("lastupdated"):
            try:
                pub = _dt.date.fromisoformat(meta["lastupdated"])
            except ValueError:
                pub = None
        by_country = {}
        for r in rows:
            if r.get("value") is None:
                continue
            iso = r.get("countryiso3code") or ""
            if not iso:
                continue
            try:
                year = int(r["date"])
            except (KeyError, TypeError, ValueError):
                continue
            name = (r.get("country") or {}).get("value") or iso
            by_country.setdefault((iso, name), {})[
                _dt.date(year, 12, 31)] = float(r["value"])
        kw = {}
        if pub:
            kw = {"vintage_kind": store.PUBLISHED, "vintage_date": pub}
        short = ind.replace(".", "_")
        for (iso, name), obs in sorted(by_country.items()):
            yield Series("%s.%s" % (iso, short), obs,
                         title="%s, %s" % (label, name), unit=unit, freq="A",
                         revising=True, revision_window_days=3650, **kw)
