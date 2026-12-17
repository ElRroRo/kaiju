"""FRED, and the reason it is worth a key.

ALFRED's vintage mechanism is **universal across all ~845k FRED series**, which
is the broadest bitemporal foundation available anywhere for free. But vintage
*depth* runs out exactly at the meso layer - QCEW, JOLTS state/industry, Census
CBP, BEA's 402-industry I-O and the NY Fed SCE have no API vintage path at all.
So the standing rule is **FRED for headline vintages, direct-to-source for
sub-national and sub-industry detail**, with the Fed Board's own five releases
(H.4.1, H.8, G.17, Z.1, SLOOS) as the exception because FRED mirrors them fully.

Two layers, and the difference between them is the point.

**The vintage spine** is a short hand-picked list pulled with ALFRED's
`output_type=4`, which returns *initial releases only* - each row carrying the
`realtime_start` on which that value was first published. That is what makes
the design's "surprise against first print" measurable on history Kaiju
never observed itself; everything else in the store can only accumulate it
forward.

**The release layer** enumerates whole FRED releases and takes a structurally
defined slice of each. It exists because a research instrument that holds
fifteen US series does not hold the United States. Most of all it is where the
sector layer comes from: **G.17 carries industrial production by NAICS industry
back to 1972**, which a design decision named as the reason its response
profiles were affordable at all, and which Kaiju then went a fortnight without
ingesting - leaving the entire transmission layer resting on 114 European
series.

Three rules govern the release layer, and all three are about not lying:

  * **The slice is structural, never a taste filter.** Series are selected by
    frequency, seasonal adjustment, units and FRED's own identifier scheme -
    never by popularity, and never by whether the owner is likely to care.
    Relevance is not a scoping filter (standing principle), and FRED's
    `popularity` field is exactly that filter wearing a number.
  * **A cap that binds is reported.** Every release carries a ceiling so no
    upstream reorganisation can turn one night's ingest into a hundred thousand
    requests. If a ceiling actually bites, it rides back as a note rather than
    silently truncating.
  * **Only what moved is fetched.** `release/series` hands back `last_updated`
    per series, so a nightly run compares that against the store's own
    `last_sync_at` and requests observations for the movers alone. Without it,
    six thousand series would be six thousand requests every night, for a
    release that publishes monthly.

Needs a free key in `kaiju.local.json` (gitignored):

    {"keys": {"fred": "your-key"}}

Without one this adapter reports a skip with that instruction, never a failure.
"""

import datetime as _dt

from . import Series, adapter
from .. import net, store

BASE = "https://api.stlouisfed.org/fred"
OBS = (BASE + "/series/observations"
       "?series_id=%s&api_key=%s&file_type=json%s")
# output_type=4 is ALFRED's "initial release only", and each row carries the
# `realtime_start` on which that value was first published.
FIRST = (BASE + "/series/observations"
         "?series_id=%s&api_key=%s&file_type=json&output_type=4"
         "&realtime_start=1776-07-04&realtime_end=9999-12-31%s")
LIST = (BASE + "/release/series?release_id=%d&api_key=%s&file_type=json"
        "&limit=1000&offset=%d")

# Headline US series whose vintages FRED genuinely carries. Kept short on
# purpose: this is the vintage spine, and every one of these is pulled with its
# full first-print archive on every backfill.
SERIES = {
    "GDPC1": ("Real GDP, chained 2017 dollars", "bn_usd", "Q"),
    "PAYEMS": ("Total nonfarm payrolls", "thousands", "M"),
    "UNRATE": ("Unemployment rate", "pct", "M"),
    "CPIAUCSL": ("CPI, all urban consumers", "index", "M"),
    "PCEPILFE": ("Core PCE price index", "index", "M"),
    "INDPRO": ("Industrial production index", "index", "M"),
    "HOUST": ("Housing starts", "thousands", "M"),
    "RSAFS": ("Retail sales, advance", "mn_usd", "M"),
    "DGS10": ("10-year Treasury constant maturity", "pct", "D"),
    "DFF": ("Effective federal funds rate", "pct", "D"),
    "T10Y2Y": ("10-year minus 2-year Treasury spread", "pct", "D"),
    "BAMLH0A0HYM2": ("ICE BofA US high yield option-adjusted spread", "pct", "D"),
    "NFCI": ("Chicago Fed national financial conditions index", "index", "W"),
    "STLFSI4": ("St Louis Fed financial stress index", "index", "W"),
    "SP500": ("S&P 500 index", "index", "D"),
}

# Freight and transport (batch rates-gaps). Every id below was checked against the live FRED
# `series` call on 2026-11-05 (title, frequency, adjustment, range); the guesses that did not
# exist (CASSFREIGHT, FRGSHPUSM649SCIS, FRGEXPUSM649SCIS) are not here. FRED has no
# freight *rate* index; these are volume and expenditure measures.
#   Cass Freight Index (Cass Information Systems): shipments and expenditures, NSA, from 2016.
#   BTS Transportation Services Index, freight: TSIFRGHT, SA, 2000=100.
#   ATA truck tonnage index: TRUCKD11, SA, 2015=100.
#   AAR rail carloads (SA and NSA) and intermodal containers and trailers (SA and NSA).
FREIGHT = {
    "FRGSHPUSM649NCIS": ("Cass Freight Index: shipments", "index", "M"),
    "FRGEXPUSM649NCIS": ("Cass Freight Index: expenditures", "index", "M"),
    "TSIFRGHT": ("BTS Freight Transportation Services Index", "index", "M"),
    "TRUCKD11": ("ATA truck tonnage index", "index", "M"),
    "RAILFRTCARLOADSD11": ("Rail freight carloads, seasonally adjusted", "carloads", "M"),
    "RAILFRTCARLOADS": ("Rail freight carloads, not seasonally adjusted", "carloads", "M"),
    "RAILFRTINTERMODALD11": ("Rail freight intermodal traffic, seasonally adjusted", "containers_trailers", "M"),
    "RAILFRTINTERMODAL": ("Rail freight intermodal traffic, not seasonally adjusted", "containers_trailers", "M"),
}
SPINE = dict(SERIES, **FREIGHT)


# --------------------------------------------------------------- selectors --
# Each takes one FRED metadata record and answers whether the release layer
# holds that series. They read like filters because that is all they are: a
# statement about frequency, adjustment, units and identifier shape, which are
# properties of the series rather than judgements about it.

def _sa(m):
    return (m.get("seasonal_adjustment_short") or "") in ("SA", "SAAR")


def _g17(m):
    """Industrial production indexes, monthly, seasonally adjusted.

    `IPG<naics>S` is the NAICS-coded industry family and `IPB*`/`IPX*` the
    market groups. Capacity (`CAP*`) and utilisation (`CAPUTL*`) are dropped:
    they answer a different question and would triple the family for it.
    """
    return (m["id"].startswith("IP") and m.get("frequency_short") == "M"
            and _sa(m) and (m.get("units_short") or "").startswith("Index"))


def _gdp_industry(m):
    return m.get("frequency_short") == "Q" and _sa(m)


def _h15(m):
    # Daily and weekly. The monthly and annual rows are averages of these.
    return m.get("frequency_short") in ("D", "W")


def _h8(m):
    return m.get("frequency_short") in ("W", "M") and _sa(m)


def _all(m):
    return True


def _cpi(m):
    """National CPI. `CPI*` and `CUSR*` are the national series; `CUUSA*` and
    `CUURA*` are metro areas, 2,665 monthly rows that are genuinely meso and
    genuinely a separate decision - recorded as a gap rather than taken here.
    """
    return (m.get("frequency_short") == "M"
            and (_sa(m) or m["id"].startswith(("CPI", "CUSR"))))


def _monthly_sa(m):
    return m.get("frequency_short") == "M" and _sa(m)


class Release(object):
    __slots__ = ("rid", "label", "pick", "cap", "vintages")

    def __init__(self, rid, label, pick, cap, vintages=False):
        self.rid = rid
        self.label = label
        self.pick = pick
        self.cap = cap
        # Whether to pull ALFRED first prints for this release on a backfill.
        # True where surprise-against-first-print is the question being asked
        # (real activity, prices, labour); false for the Fed's own balance
        # sheet and rate tables, which publish once and stand.
        self.vintages = vintages


# Caps are ceilings, not targets: each sits comfortably above what the selector
# returns today, so ordinary growth passes and a restructuring upstream is
# caught rather than absorbed.
RELEASES = (
    Release(13, "G.17 industrial production", _g17, 900, vintages=True),
    Release(331, "GDP by industry", _gdp_industry, 900, vintages=True),
    Release(50, "Employment situation", _monthly_sa, 1200, vintages=True),
    Release(10, "Consumer price index", _cpi, 900, vintages=True),
    Release(192, "Job openings and labor turnover", _monthly_sa, 700),
    Release(54, "Personal income and outlays", _all, 300, vintages=True),
    Release(9, "Advance retail and food services sales", _all, 300,
            vintages=True),
    Release(27, "New residential construction", _all, 300, vintages=True),
    Release(51, "International trade in goods and services", _all, 900),
    Release(18, "H.15 selected interest rates", _h15, 400),
    Release(22, "H.8 assets and liabilities of commercial banks", _h8, 1600),
    Release(20, "H.4.1 factors affecting reserve balances", _all, 1800),
    Release(191, "Senior loan officer opinion survey", _all, 900),
)

# Z.1 is the fifth Fed Board release and is deliberately absent. It carries
# **46,475 series** - one enumeration of it is larger than everything above
# combined, and a nightly ingest of it would be seven hours of requests for
# quarterly financial-accounts detail no yardstick currently reads. Recorded
# here as a decision rather than an oversight; it graduates when something in
# Kaiju asks a question that needs it.
EXCLUDED = {
    52: "Z.1 financial accounts: 46,475 quarterly series, no consumer yet",
    46: "PPI: 12,323 series; commodity detail duplicates CPI's question",
    112: "State employment: 9,014 series; DOL ETA-539 already carries weekly "
         "state labour with 40 years of history",
}

# FRED writes a missing observation as a full stop, and stamps every response
# with the real-time period it answered for.
MISSING = (None, "", ".")


def _parse_updated(s):
    """FRED's `last_updated` is `2026-08-15 08:31:02-05`. Return naive UTC."""
    if not s:
        return None
    txt = s.strip()
    off = _dt.timedelta(0)
    if len(txt) > 6 and txt[-6] in "+-" and txt[-3] == ":":
        sign = 1 if txt[-6] == "+" else -1
        off = sign * _dt.timedelta(hours=int(txt[-5:-3]), minutes=int(txt[-2:]))
        txt = txt[:-6]
    elif len(txt) > 3 and txt[-3] in "+-":
        sign = 1 if txt[-3] == "+" else -1
        off = sign * _dt.timedelta(hours=int(txt[-2:]))
        txt = txt[:-3]
    try:
        return _dt.datetime.strptime(txt.strip(), "%Y-%m-%d %H:%M:%S") - off
    except ValueError:
        return None


def _enumerate(rid, key):
    """Every series in a release, asserting the shape rather than the status."""
    out, offset = [], 0
    while True:
        doc, _ = net.get_json(LIST % (rid, key, offset), timeout=180)
        rows = (doc or {}).get("seriess")
        count = (doc or {}).get("count")
        if rows is None or not isinstance(count, int):
            raise net.NetError(
                "FRED release %d did not answer with a seriess/count block: %r"
                % (rid, str(doc)[:160]))
        out.extend(rows)
        offset += 1000
        if offset >= count or not rows:
            break
    return out


def _observations(sid, key, since_days):
    window = ""
    if since_days:
        since = _dt.date.today() - _dt.timedelta(days=since_days)
        window = "&observation_start=%s" % since.isoformat()
    doc, _ = net.get_json(OBS % (sid, key, window), timeout=120)
    rows = (doc or {}).get("observations")
    if rows is None:
        raise net.NetError("FRED returned no observations block for %s: %r"
                           % (sid, str(doc)[:140]))
    obs = {}
    for r in rows:
        v = r.get("value")
        if v in MISSING:
            continue
        try:
            obs[_dt.date.fromisoformat(r["date"])] = float(v)
        except (KeyError, ValueError):
            continue
    # FRED stamps every response with the real-time period it answered for,
    # which is a genuine publication date rather than the day Kaiju looked.
    pub = None
    if doc.get("realtime_start"):
        try:
            pub = _dt.date.fromisoformat(doc["realtime_start"])
        except ValueError:
            pub = None
    return obs, pub


def _first_prints(sid, key, since_days):
    """ALFRED initial releases. A missing archive is a coverage fact, not a
    failure - the current values are still worth storing."""
    fwin = ""
    if since_days:
        fwin = "&observation_start=%s" % (
            _dt.date.today() - _dt.timedelta(days=since_days)).isoformat()
    try:
        fdoc, _ = net.get_json(FIRST % (sid, key, fwin), timeout=180)
    except net.NetError:
        return None
    triples = []
    for r in (fdoc or {}).get("observations") or []:
        v = r.get("value")
        if v in MISSING:
            continue
        try:
            triples.append((_dt.date.fromisoformat(r["date"]),
                            _dt.date.fromisoformat(r["realtime_start"]),
                            float(v)))
        except (KeyError, ValueError):
            continue
    return triples or None


def _last_sync(ctx):
    """When Kaiju last pulled each FRED series. The mover test's other half."""
    rows = ctx.con.execute("""
        SELECT s.source_code, y.last_sync_at
        FROM series s LEFT JOIN sync_state y ON y.series_id = s.series_id
        WHERE s.source = 'fred'""").fetchall()
    return {code: at for code, at in rows}


@adapter("fred")
def fetch(ctx):
    key = ctx.key("fred")   # raises MissingKey -> runner reports a skip
    seen = _last_sync(ctx)

    # ------------------------------------------------------ the vintage spine
    for sid, (title, unit, freq) in sorted(SPINE.items()):
        obs, pub = _observations(sid, key, None if ctx.backfill else 400)
        if not obs:
            continue
        kw = {}
        if pub:
            kw = {"vintage_kind": store.PUBLISHED, "vintage_date": pub}
        # A first print, once printed, never changes - so the whole archive is
        # fetched on --backfill and only the recent window nightly. Re-pulling
        # decades every night took the run from under two minutes to six and a
        # half, for nothing.
        yield Series(sid, obs, title=title, unit=unit, freq=freq,
                     revising=True, revision_window_days=400,
                     vintages=_first_prints(sid, key,
                                            None if ctx.backfill else 800),
                     **kw)

    # ------------------------------------------------------ the release layer
    for rel in RELEASES:
        rows = _enumerate(rel.rid, key)
        chosen = [m for m in rows if m.get("id") and rel.pick(m)]
        chosen.sort(key=lambda m: m["id"])
        if len(chosen) > rel.cap:
            ctx.note("fred", "%s selected %d series, above its ceiling of %d "
                             "- taking the first %d by identifier. The release "
                             "has been restructured upstream, or the selector "
                             "is too wide."
                     % (rel.label, len(chosen), rel.cap, rel.cap))
            chosen = chosen[:rel.cap]
        for m in chosen:
            sid = m["id"]
            if sid in SPINE:
                continue                        # the spine already has it
            if not ctx.backfill:
                # Only what moved. FRED's own `last_updated` against Kaiju's
                # own `last_sync_at`; a series never seen always qualifies.
                prev = seen.get(sid)
                upd = _parse_updated(m.get("last_updated"))
                if prev is not None and upd is not None and upd <= prev:
                    continue
            obs, pub = _observations(sid, key, None if ctx.backfill else 400)
            if not obs:
                continue
            kw = {}
            if pub:
                kw = {"vintage_kind": store.PUBLISHED, "vintage_date": pub}
            vintages = None
            if rel.vintages and ctx.backfill:
                vintages = _first_prints(sid, key, None)
            yield Series(sid, obs,
                         title=(m.get("title") or sid)[:200],
                         unit=(m.get("units_short") or "")[:40] or None,
                         freq=m.get("frequency_short"),
                         revising=True, revision_window_days=400,
                         vintages=vintages, **kw)
