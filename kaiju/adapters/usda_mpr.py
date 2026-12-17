"""USDA livestock mandatory price reporting (LMR) DataMart: daily beef, pork and cattle prices (lead (a)).

`mpr.datamart.ams.usda.gov/services/v1.1/reports/<slug>/<section>?q=report_date=MM/DD/YYYY:MM/DD/YYYY`, keyless
JSON from USDA AMS Market News. The home page says: "There are no restrictions on who may obtain this data or
how it may be used. However, if the data is published and identified as USDA data, it cannot be altered in any
way." (read 2026-11-05), so tier A.

**Reachability, measured 2026-11-05.** From the local machine the host resolved for one batch of requests (the
home page, the report list and one report came back 200) and then failed to resolve ("Name or service not
known") in 5 of 5 later requests and in 12 of 12 lookups five seconds apart. From a Colab CPU session every one
of the 23 requests of the first run answered 200, and every later request did too. So the registry marks this source `route: "colab"`.

**What is taken** (three sections, 13 series, USD per cwt = per 100 lb):

- `LM_XB403` National Daily Boxed Beef Cutout, section "Current Cutout Values": Choice and Select 600-900 lb
  cutout value. Measured depth: from 2004-01-05, 5,799 days with a value.
- `LM_PK602` National Daily Pork FOB Plant, section "Cutout and Primal Values": carcass and the six primals
  (loin, butt, picnic, rib, ham, belly). From 2013-01-07, 3,511 days.
- `LM_CT100` 5 Area Daily Weighted Average Direct Slaughter Cattle, negotiated, section "Detail": the weighted
  average price of ALL BEEF TYPE, total all grades, by selling basis (live FOB, live delivered, dressed FOB,
  dressed delivered). From 2019-06-25 (earlier years use a different layout in this section and are not taken).
  USDA's own note: from 2026-10-26 the report aggregates all five regions, where before it dropped a region on
  days its reporting was suppressed for confidentiality, so the level is not strictly comparable across that day.
- Not taken: the hog reports (`LM_HG201`, `LM_HG218`; their price sections were not inspected), weekly
  reports, regional cattle reports, volumes and head counts.

**Time.** An observation is dated by the row's `report_date` (the report's own date). The row also carries
`published_date`, the moment USDA released it (about 11:20 CT for the cattle report, 14:50 CT for the cutouts and
pork); for old rows it can be years later than the report date (a 2001 cutout row shows a 2004 release), which is
USDA backfilling. The adapter does not claim which trading day a report describes. Rows are revised and
corrected by USDA, so the series are stored as revising.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import urllib.parse

from . import Series, adapter
from .. import net

BASE = "https://mpr.datamart.ams.usda.gov/services/v1.1/"

# key -> (slug, section, first date, {series code: (field, selector or None, title)})
SECTIONS = {
    "cutout": (2453, "Current Cutout Values", _dt.date(2004, 1, 1), {
        "MPR_BEEF_CUTOUT_CHOICE": ("choice_600_900_current", None, "Boxed beef cutout, Choice 600-900 lb (USDA LM_XB403)"),
        "MPR_BEEF_CUTOUT_SELECT": ("select_600_900_current", None, "Boxed beef cutout, Select 600-900 lb (USDA LM_XB403)"),
    }),
    "pork": (2498, "Cutout and Primal Values", _dt.date(2013, 1, 1), {
        "MPR_PORK_CUTOUT_CARCASS": ("pork_carcass", None, "Pork cutout, carcass, FOB plant (USDA LM_PK602)"),
        "MPR_PORK_CUTOUT_LOIN": ("pork_loin", None, "Pork cutout, loin primal, FOB plant (USDA LM_PK602)"),
        "MPR_PORK_CUTOUT_BUTT": ("pork_butt", None, "Pork cutout, butt primal, FOB plant (USDA LM_PK602)"),
        "MPR_PORK_CUTOUT_PICNIC": ("pork_picnic", None, "Pork cutout, picnic primal, FOB plant (USDA LM_PK602)"),
        "MPR_PORK_CUTOUT_RIB": ("pork_rib", None, "Pork cutout, rib primal, FOB plant (USDA LM_PK602)"),
        "MPR_PORK_CUTOUT_HAM": ("pork_ham", None, "Pork cutout, ham primal, FOB plant (USDA LM_PK602)"),
        "MPR_PORK_CUTOUT_BELLY": ("pork_belly", None, "Pork cutout, belly primal, FOB plant (USDA LM_PK602)"),
    }),
    "cattle": (2466, "Detail", _dt.date(2019, 6, 1), {
        "MPR_CATTLE_5AREA_LIVE_FOB": ("weighted_avg_price", "LIVE FOB",
                                      "Negotiated direct slaughter cattle, 5-area weighted average, live FOB (USDA LM_CT100)"),
        "MPR_CATTLE_5AREA_LIVE_DELIVERED": ("weighted_avg_price", "LIVE DELIVERED",
                                            "Negotiated direct slaughter cattle, 5-area weighted average, live delivered (USDA LM_CT100)"),
        "MPR_CATTLE_5AREA_DRESSED_FOB": ("weighted_avg_price", "DRESSED FOB",
                                         "Negotiated direct slaughter cattle, 5-area weighted average, dressed FOB (USDA LM_CT100)"),
        "MPR_CATTLE_5AREA_DRESSED_DELIVERED": ("weighted_avg_price", "DRESSED DELIVERED",
                                               "Negotiated direct slaughter cattle, 5-area weighted average, dressed delivered (USDA LM_CT100)"),
    }),
}


def parse_body(body):
    """One response -> list of rows. `"No Results Found. "` (a JSON string) is a valid empty answer; anything
    else that is not the documented object raises."""
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            raise net.NetError("USDA MPR answered text that is not JSON: %r" % body[:80])
    if isinstance(body, str):
        if body.strip().startswith("No Results Found"):
            return []
        raise net.NetError("USDA MPR answered %r" % body[:120])
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        raise net.NetError("USDA MPR response has no results list: %r" % (list(body or {})[:6],))
    return body["results"]


def _num(v):
    if v is None:
        return None
    s = str(v).replace(",", "").strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        raise ValueError("USDA MPR value is not a number: %r" % (v,))


def _date(s):
    m, d, y = str(s).split("/")
    return _dt.date(int(y), int(m), int(d))


def to_series(key, rows):
    """Rows of one section -> list of Series. Where a date has more than one row for a series (a correction),
    the row published last wins."""
    slug, section, first, spec = SECTIONS[key]
    best = {code: {} for code in spec}
    for r in rows:
        try:
            d = _date(r["report_date"])
        except (KeyError, ValueError):
            raise net.NetError("USDA MPR row without a report_date: %r" % (sorted(r)[:6],))
        pub = r.get("published_date") or ""
        for code, (field, basis, _t) in spec.items():
            if basis is not None:
                if not (r.get("selling_basis_description") == basis and r.get("class_description") == "ALL BEEF TYPE"
                        and (r.get("grade_description") or "").strip() == "Total all grades"):
                    continue
            v = _num(r.get(field))
            if v is None:
                continue
            old = best[code].get(d)
            if old is None or _pubkey(pub) >= old[1]:
                best[code][d] = (v, _pubkey(pub))
    out = []
    for code, (field, basis, title) in spec.items():
        obs = {d: v for d, (v, _p) in best[code].items()}
        if obs:
            out.append(Series(code, obs, title=title, unit="USD per cwt", freq="D", revising=True,
                              revision_window_days=30))
    return out


def _pubkey(s):
    """'11/04/2026 14:52:57' -> sortable string."""
    try:
        d, t = (s.split(" ") + [""])[:2]
        m, dd, y = d.split("/")
        return "%s%s%s %s" % (y, m, dd, t)
    except ValueError:
        return ""


def url_for(key, begin, end):
    slug, section, _first, _spec = SECTIONS[key]
    q = urllib.parse.quote("report_date=%s:%s" % (begin.strftime("%m/%d/%Y"), end.strftime("%m/%d/%Y")))
    return "%sreports/%d/%s?q=%s" % (BASE, slug, urllib.parse.quote(section), q)


def windows(key, today, backfill):
    first = SECTIONS[key][2]
    if not backfill:
        return [(today - _dt.timedelta(days=45), today)]
    out, y = [], first.year
    while y <= today.year:
        out.append((max(first, _dt.date(y, 1, 1)), min(today, _dt.date(y, 12, 31))))
        y += 1
    return out


def fetch_section(key, today, backfill, get=None):
    get = get or (lambda url: net.get(url, timeout=180)[0])
    rows = []
    for a, b in windows(key, today, backfill):
        rows += parse_body(get(url_for(key, a, b)))
    return rows


def build(today, backfill, get=None):
    """All series, or raises when a section that must have recent data returns none (a moved or renamed report)."""
    out = []
    for key in SECTIONS:
        rows = fetch_section(key, today, backfill, get=get)
        series = to_series(key, rows)
        if not series:
            raise net.NetError("USDA MPR section %s returned no usable values (%d rows): the report may have moved"
                               % (key, len(rows)))
        out += series
    return out


@adapter("usda_mpr")
def fetch(ctx):
    for s in build(_dt.date.today(), bool(ctx.backfill)):
        yield s
