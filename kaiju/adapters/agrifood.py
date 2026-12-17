"""EU agri-food prices: weekly and monthly, by member state.

The European Commission's Agri-food Data Portal API (`api.tech.ec.europa.eu/agrifood`),
keyless, verified live 2026-11-03: dairy (136k records, 26 member states,
1991-2026), cereals, pigmeat, beef, poultry, sheep and goat, rice, oilseeds,
sugar, fertilisers and raw milk. Reuse follows the Commission's decision of
12 December 2011 (CC BY 4.0 for Commission content).

The endpoints share no schema, so each has a small config: which fields make
the series key (product, market, stage, class, unit), and how the period is
dated. Two traps found on the live data:

- **Prices are strings with a currency sign and, for some products, a comma
  decimal**: "EUR293,29" for cereals, "EUR533.00" for beef. `parse_price`
  handles both and refuses anything else.
- **Some units are national currency, not euro** ("national currency/100kg"
  for poultry). The unit is part of the series key and the title, so two
  currencies never share a series.

Weekly periods are keyed by the week's first day, monthly by the first of the
month (Kaiju's convention), so the flat-layer rule "visible only once the
period has ended" applies unchanged. Prices are revised occasionally, so the
series are stored as revising.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import re

from . import Series, adapter
from .. import net

BASE = "https://api.tech.ec.europa.eu/agrifood/api"
MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}

# endpoint -> (key fields, dating, title stem)
ENDPOINTS = {
    "dairy/prices": (("memberStateCode", "product", "unit"), "week", "EU dairy price"),
    "cereal/prices": (("memberStateCode", "productName", "marketName", "stageName", "unit"), "week", "EU cereal price"),
    "pigmeat/prices": (("memberStateCode", "pigClass", "unit"), "week", "EU pig carcass price"),
    "beef/prices": (("memberStateCode", "category", "productCode", "unit"), "week", "EU beef carcass price"),
    "poultry/prices": (("memberStateCode", "productName", "priceType", "unit"), "week", "EU poultry price"),
    "sheepAndGoat/prices": (("memberStateCode", "category", "marketName", "unit"), "week", "EU sheep and goat price"),
    "rice/prices": (("memberStateCode", "variety", "stage", "type", "unit"), "week", "EU rice price"),
    "oilseeds/prices": (("memberStateCode", "product", "productType", "marketStage", "market", "unit"), "week",
                        "EU oilseed price"),
    "rawMilk/prices": (("memberStateCode", "product", "unit"), "month", "EU raw milk price"),
    "fertiliser/prices": (("memberStateName", "product", "unit"), "month_name", "EU fertiliser price"),
    "sugar/prices": (("sugarRegion", "contractType", "unit"), "ym", "EU sugar price"),
}


def parse_price(v):
    """'EUR293,29' / 'EUR533.00' / 500.0078 / '500.0078' -> float. Refuses garbage."""
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,.\-]", "", str(v or ""))
    if not s:
        raise ValueError("no number in price %r" % (v,))
    if "," in s and "." in s:
        # The LAST separator is the decimal one: "1.234,56" (European) and
        # "1,234.56" (English). Bug hunt finding 8: both used to be read wrong.
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    return float(s)


def period(rec, how):
    if how == "week":
        return _dt.datetime.strptime(rec["beginDate"], "%d/%m/%Y").date(), "W"
    if how == "month":
        return _dt.date(int(rec["year"]), int(rec["month"]), 1), "M"
    if how == "month_name":
        return _dt.date(int(rec["year"]), MONTHS[rec["month"][:3]], 1), "M"
    if how == "ym":
        y, m = rec["ym"].split("/")
        return _dt.date(int(y), int(m), 1), "M"
    raise ValueError(how)


def to_series(endpoint, records):
    keys, how, stem = ENDPOINTS[endpoint]
    buckets = {}
    for r in records:
        try:
            d, freq = period(r, how)
            p = parse_price(r.get("price"))
        except (KeyError, ValueError, TypeError):
            continue
        kv = tuple(str(r.get(k) or "") for k in keys)
        b = buckets.setdefault(kv, {"obs": {}, "freq": freq})
        b["obs"][d] = p
    out = []
    for kv, b in sorted(buckets.items()):
        code = "AGRI_%s_%s" % (endpoint.split("/")[0].upper(),
                               hashlib.sha1("|".join(kv).encode()).hexdigest()[:10])
        label = ", ".join(x for x in kv[:-1] if x and x != "N.A.")
        out.append(Series(code, b["obs"], title="%s: %s (%s)" % (stem, label, kv[-1]), unit=kv[-1],
                          freq=b["freq"], revising=True, revision_window_days=90))
    return out


@adapter("agrifood")
def fetch(ctx):
    begin = _dt.date(2001, 1, 1) if ctx.backfill else _dt.date.today() - _dt.timedelta(days=120)
    produced = 0
    for endpoint in ENDPOINTS:
        payload, _ = net.get_json("%s/%s?beginDate=%s" % (BASE, endpoint, begin.strftime("%d/%m/%Y")), timeout=300)
        if not isinstance(payload, list):
            raise net.NetError("agrifood %s: expected a list, got %r" % (endpoint, type(payload).__name__))
        for s in to_series(endpoint, payload):
            produced += 1
            yield s
    if not produced:
        raise net.NetError("agrifood returned no series at all")
