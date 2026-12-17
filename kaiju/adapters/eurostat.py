"""Eurostat, over SDMX 2.1's JSON-stat rendering.

The richest meso source found in either research wave: NUTS2/NUTS3 regions
crossed with NACE industry, reaching genuine 4-digit NACE. This adapter takes
the monthly layer, including **industrial production by NACE division**, which
is the meso bet actually paying out.

Also worth its place: `ei_bsco_m` consumer confidence is one of the very few
free monthly sentiment series in existence. The design's fourth
yardstick is mostly Kaiju's own nowcast precisely because PMI-class data is
paywalled worldwide - the EU and France are the exceptions.

**Trap recorded:** a geo code the dataset does not carry returns HTTP 200 with
an empty `value` block, not an error. `EA20` in `ei_bsco_m` is exactly that.
So an empty result is asserted against per dataset rather than shrugged off.
"""

import datetime as _dt

from . import Series, adapter
from .. import net, store

BASE = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
        "%s?format=JSON&lang=EN%s")

GEOS = ("DE", "FR", "IT", "ES", "NL", "BE", "AT", "PL", "SE", "FI", "IE", "PT",
        "EL", "CZ", "HU", "RO", "DK", "NO", "CH", "TR")

# NACE divisions worth a monthly series each: the manufacturing spine plus
# energy. Deliberately not every division - each one is a member of the
# anomaly scan's testing family, and a design decision makes that cost real.
NACE = ("B", "C", "D", "C10", "C13", "C17", "C19", "C20", "C21", "C24",
        "C25", "C26", "C27", "C28", "C29")

DATASETS = [
    # ei_cphi_m, not prc_hicp_manr. Found frozen 2026-08-17: prc_hicp_manr
    # still answers 200 with a plausible `updated` stamp of 2026-02-06, but
    # its data stops at 2025-12 - eight months stale while every neighbouring
    # dataset is current. A silently frozen dataset is indistinguishable from
    # a flat series, which is what the scan ignores. unit=RT12 is the
    # 12-month rate; indic carries the COICOP breakdown, so this also buys
    # inflation *by component* per country rather than headline alone.
    {"id": "ei_cphi_m", "label": "HICP, 12-month rate of change",
     "unit": "pct", "freq": "M", "filters": "&unit=RT12",
     "geo": GEOS, "window": 24},
    {"id": "ei_bsco_m", "label": "Consumer confidence indicator",
     "unit": "balance", "freq": "M", "filters": "&indic=BS-CSMCI&s_adj=SA",
     "geo": GEOS, "window": 24},
    {"id": "une_rt_m", "label": "Unemployment rate",
     "unit": "pct", "freq": "M",
     "filters": "&s_adj=SA&age=TOTAL&sex=T&unit=PC_ACT",
     "geo": GEOS, "window": 24},
    {"id": "sts_inpr_m", "label": "Industrial production index",
     "unit": "index", "freq": "M",
     "filters": ("&s_adj=SCA&unit=I21"
                 + "".join("&nace_r2=" + n for n in NACE)),
     "geo": ("DE", "FR", "IT", "ES", "PL", "NL", "SE", "CZ"), "window": 24},
]


def _period(p):
    """Eurostat periods: 2026-07 monthly, 2026Q2 quarterly, 2026 annual."""
    if len(p) == 7 and p[4] == "-":
        return _dt.date(int(p[:4]), int(p[5:7]), 1)
    if len(p) == 6 and p[4] == "Q":
        return _dt.date(int(p[:4]), int(p[5]) * 3 - 2, 1)
    if len(p) == 4 and p.isdigit():
        return _dt.date(int(p), 12, 31)
    return None


def decode_jsonstat(doc):
    """JSON-stat 2.0 -> {(dim code tuple, labels): {date: value}}.

    `value` is sparse and keyed by a *flat* row-major index over `size`, so the
    index has to be unravelled rather than zipped. Getting this backwards
    silently attaches every number to the wrong country.
    """
    ids, size = doc["id"], doc["size"]
    dims = doc["dimension"]
    order = []
    for name in ids:
        cat = dims[name]["category"]
        idx = cat["index"]
        if isinstance(idx, list):
            idx = {code: i for i, code in enumerate(idx)}
        rev = [None] * len(idx)
        for code, i in idx.items():
            rev[i] = code
        order.append((name, rev, cat.get("label") or {}))
    t_pos = ids.index("time")

    strides = [1] * len(size)
    for i in range(len(size) - 2, -1, -1):
        strides[i] = strides[i + 1] * size[i + 1]

    out = {}
    for flat, val in (doc.get("value") or {}).items():
        if val is None:
            continue
        n = int(flat)
        coords = []
        for i in range(len(size)):
            coords.append((n // strides[i]) % size[i])
        d = _period(order[t_pos][1][coords[t_pos]])
        if d is None:
            continue
        key, labels = [], []
        for i, (name, rev, lab) in enumerate(order):
            if i == t_pos:
                continue
            code = rev[coords[i]]
            key.append(code)
            labels.append(lab.get(code, code))
        out.setdefault((tuple(key), tuple(labels)), {})[d] = float(val)
    return out


# Dimensions that describe the query rather than the series, and only bloat
# the identifier if included in it.
BORING = {"freq", "unit", "s_adj", "coicop", "age", "sex"}


@adapter("eurostat")
def fetch(ctx):
    for ds in DATASETS:
        q = ds["filters"] + "".join("&geo=" + g for g in ds["geo"])
        if not ctx.backfill:
            q += "&lastTimePeriod=%d" % ds["window"]
        doc, _ = net.get_json(BASE % (ds["id"], q), timeout=180)
        series = decode_jsonstat(doc)
        if not series:
            raise net.NetError(
                "Eurostat %s returned 200 with an empty value block - the "
                "filters no longer match anything it publishes" % ds["id"])
        pub = None
        if doc.get("updated"):
            try:
                pub = _dt.date.fromisoformat(doc["updated"][:10])
            except ValueError:
                pub = None
        kw = {}
        if pub:
            kw = {"vintage_kind": store.PUBLISHED, "vintage_date": pub}
        ids = [i for i in doc["id"] if i != "time"]
        for (codes, labels), obs in sorted(series.items()):
            parts = [c for i, c in zip(ids, codes) if i not in BORING]
            names = [l for i, l in zip(ids, labels) if i not in BORING]
            yield Series("%s.%s" % (ds["id"], ".".join(parts) or "ALL"), obs,
                         title="%s, %s" % (ds["label"], ", ".join(names)),
                         unit=ds["unit"], freq=ds["freq"], revising=True,
                         revision_window_days=400, **kw)
