"""The IMF, which is how Kaiju reaches the ~150 economies nobody else covers.

The aggregators research settled that a single SDMX client is a myth - the IMF
runs **SDMX 3.0** alongside a 2.1 surface while Eurostat, BIS, ILO and OECD are
2.1 - and that `dataservices.imf.org` **no longer resolves at all**, so every
wrapper library and tutorial written against it is dead rather than degraded.
The live host is `api.imf.org`.

It also matters more than any other single source. China has no usable direct
API, roughly 150 economies have no central bank or statistics office Kaiju can
talk to, and the founding premise is that the thing which moves the book may be
an industry trend in a country nobody had reason to watch. **One request here
returns 191 countries' consumer price indexes.**

Four things about this API were not guessable and each cost a wrong answer:

  * **A wrong key answers 200 with a complete, empty dataset.** The response
    carries today's `UPDATE_DATE` and `PUBLICATION_DATE`, the citation block,
    the contact point - and zero `Series` elements. Nothing in it says the key
    was wrong. So every fetch here asserts it got series, and an empty result
    is a **failure**, not a quiet nothing. This is the standing principle at
    its sharpest: health is structured data of the expected shape.
  * **Frequency is the LAST dimension, not the first.** Every other SDMX 2.1
    service Kaiju talks to leads with it. CPI's key is
    `COUNTRY.INDEX_TYPE.COICOP_1999.TYPE_OF_TRANSFORMATION.FREQUENCY`.
  * **Countries are ISO3.** `USA`, not `US`.
  * **The structure endpoints are not a route to the KEYS.** `codelist/...`
    returns no codes and `datastructure/IMF.STA/DSD_<flow>/latest` answers
    **204 No Content** for about half these dataflows. Every key below was
    read off the *data*, which is what the standing principle asks for anyway:
    exercise the data path, never the catalogue.

    Amended 2026-09-05, and worth the distinction: the same endpoint with
    **`?references=all`** answers 200 for six of these ten flows, codelist
    names included. That is no route to a key - it still does not tell you
    which series exist - but it is a route to what a dimension code MEANS,
    which is a different question and the one that made 3,863 titles read
    "International trade in goods, DEU, MG". See `kaiju/imfnames.py`.

**Wildcard the country; never loop it.** OECD rate-limited Kaiju for making 306
country-by-country requests where 18 would have done, and that lesson is worth
more than the incident. Each entry below is one request covering every economy
the IMF publishes for that indicator.

Pure ASCII by project convention.
"""

import datetime as _dt
import io
import xml.etree.ElementTree as ET

from . import Series, adapter
from .. import imfnames, net

BASE = "https://api.imf.org/external/sdmx/2.1/data/%s/%s?startPeriod=%s"


class Query(object):
    """One wildcard request, and what to make of the series it returns."""

    __slots__ = ("flow", "key", "start", "label", "unit", "freq", "expect")

    def __init__(self, flow, key, start, label, unit, freq, expect):
        self.flow = flow
        self.key = key
        self.start = start
        self.label = label
        self.unit = unit
        self.freq = freq
        # How many series this returned when it was verified. Not a cap: a
        # floor to notice against. A dataflow that halves overnight has changed
        # under Kaiju, and *quietly returning half* is the failure mode this
        # whole file is written around.
        self.expect = expect


# The dimensions that identify a series, in a fixed order so an identifier is
# stable across runs. IMF's own attribute order in the payload is not the key
# order and is not guaranteed, so sorting on it would let an upstream reshuffle
# rename every series in the store at once.
ID_DIMS = ("COUNTRY", "REF_AREA", "SECTOR", "INDICATOR", "INDEX_TYPE",
           "COICOP_1999", "TYPE_OF_TRANSFORMATION", "DATA_TRANSFORMATION",
           "UNIT", "FREQUENCY")

# Every entry was verified live before being added: the key was issued and the
# series counted. Recorded here with that count, so a change upstream is
# visible rather than absorbed.
VERIFIED = [
    # path            key                  start  label
    #                                             unit    freq  expect
    ("IMF.STA,CPI", ".CPI._T.IX.M", "1980",
     "Consumer price index", "index", "M", 191),
    ("IMF.STA,CPI", ".CPI._T.YOY_PCH_PA_PT.M", "1980",
     "Consumer price index, year on year", "pct", "M", 191),
    ("IMF.STA,LS", "...M", "1990",
     "Labour statistics", "index", "M", 584),
    ("IMF.STA,PPI", "...M", "1990",
     "Producer prices", "index", "M", 204),
    # National currency per US dollar. The reciprocal (`USD_XDC`) returns the
    # identical 224 series and is not stored: two representations of one fact
    # would both flag on the same day and look like corroboration.
    # A price, so a level: the scan log-changes it. v0.5.0 called the unit
    # "rate", which the transform reads as "already a rate" and differences -
    # a 10-unit move meant the same for the yen and the Kuwaiti dinar.
    ("IMF.STA,ER", ".XDC_USD.EOP_RT.M", "1980",
     "Exchange rate, national currency per US dollar, end of period",
     "ncu_per_usd", "M", 224),
    ("IMF.STA,EER", "..M", "1990",
     "Effective exchange rate", "index", "M", 244),
    ("IMF.STA,MFS_MA", "...M", "1990",
     "Monetary aggregates", "national_ccy", "M", 1007),
    ("IMF.STA,ITG", "...M", "1990",
     "International trade in goods", "index", "M", 839),
    # Three dataflows do NOT live under the IMF.STA agency and 404 there. The
    # path is part of the verified fact, not a constant.
    ("PCPS", "..USD.M", "1990",
     "Primary commodity price, US dollars", "usd", "M", 96),
    ("PCPS", "..INDEX.M", "1990",
     "Primary commodity price index", "index", "M", 122),
    ("HPD", "", "1800",
     "Historical public debt", "pct_gdp", "A", 191),
    ("FM", "", "1990",
     "Fiscal monitor", "pct_gdp", "A", 128),
]

# Deliberately excluded, and recorded so the exclusion is a decision rather
# than an oversight. Both are real data Kaiju could use; neither is worth what
# it costs a nightly job today, and both graduate the moment something asks a
# question that needs them.
EXCLUDED = {
    "IRFCL": "reserves and foreign currency liquidity: 20,079 series and "
             "**227 MB** in one response, 3.3M observations",
    "FSIC": "financial soundness indicators: 14,859 quarterly series, 54 MB",
    "IIP": "international investment position: 92,241 series in the "
           "discovery sample alone",
}

QUERIES = tuple(Query(*row) for row in VERIFIED)

# **One query, several measures.** The wildcard queries below return a series
# per TRANSFORMATION as well as per country and indicator - Ecuador's
# unemployment comes back as a rate, a year-on-year change and a
# period-on-period change - and v0.5.0 gave all of them the query's one unit
# and one title. ~1,260 percentages and percent changes were stored as
# "index", so the scan took the log-change of an unemployment rate; and three
# different series read "Labour statistics, ECU, Unemployment rate".
#
# The unit and a title suffix therefore come from the series' own
# transformation code: the segment just before the frequency, which is where
# this adapter puts it (ID_DIMS order, FREQUENCY last). Unknown codes keep the
# query's unit and get no suffix - a gap left visible, not guessed at.
MULTI_MEASURE = ("IMF.STA,LS", "IMF.STA,PPI", "IMF.STA,ITG", "IMF.STA,MFS_MA")
_FREQS = ("A", "Q", "M", "W", "D")
_PCT_CHG = {"YOY_PCH_PT": "year-on-year % change",
            "POP_PCH_PT": "period-on-period % change"}
TRANSFORMS = {
    "PT": ("pct", "percent"),
    "PE": ("persons", "persons"),
    "IX": ("index", "index"),
    "XDC": ("national_ccy", "national currency"),
    "USD": ("usd", "US dollars"),
    "EUR": ("eur", "euros"),
}
for _code, _what in _PCT_CHG.items():
    TRANSFORMS[_code] = ("pct_chg", _what)
for _basis in ("FOB", "CIF"):
    for _code, _what in _PCT_CHG.items():
        TRANSFORMS["%s_%s" % (_basis, _code)] = ("pct_chg",
                                                 "%s, %s" % (_basis, _what))
    TRANSFORMS[_basis + "_USD"] = ("usd", _basis + ", US dollars")
    TRANSFORMS[_basis + "_XDC"] = ("national_ccy",
                                   _basis + ", national currency")
    TRANSFORMS[_basis + "_IX"] = ("index", _basis + ", index")
    TRANSFORMS[_basis + "_USD_IX"] = ("index", _basis + ", US dollar index")


def measure_of(flow, parts):
    """`(unit, title_suffix)` for a multi-measure series, or None."""
    if flow not in MULTI_MEASURE or len(parts) < 2 or parts[-1] not in _FREQS:
        return None
    return TRANSFORMS.get(parts[-2])


def _period(text):
    """IMF writes `2020`, `2020-01`, `2020-Q1` and `2020-M01` in one API."""
    if not text:
        return None
    t = text.strip().upper().replace("M", "-").replace("--", "-")
    try:
        if "Q" in t:
            year, q = t.split("-Q") if "-Q" in t else t.split("Q")
            return _dt.date(int(year), (int(q) - 1) * 3 + 1, 1)
        parts = t.split("-")
        if len(parts) == 1:
            return _dt.date(int(parts[0]), 12, 31)
        if len(parts) == 2:
            return _dt.date(int(parts[0]), int(parts[1]), 1)
        return _dt.date(int(parts[0]), int(parts[1]), int(parts[2]))
    except (ValueError, TypeError):
        return None


def _parse(body):
    """StructureSpecificData into `[(dims, {date: value})]`.

    Streamed rather than loaded: the reserves dataflow answers 25 MB, and the
    whole point of wildcarding the country is that these payloads are large.
    """
    out = []
    cur, obs = None, None
    for event, el in ET.iterparse(io.BytesIO(body), events=("start", "end")):
        tag = el.tag.rsplit("}", 1)[-1]
        if event == "start" and tag == "Series":
            cur, obs = dict(el.attrib), {}
        elif event == "end" and tag == "Obs" and cur is not None:
            d = _period(el.attrib.get("TIME_PERIOD"))
            v = el.attrib.get("OBS_VALUE")
            if d is not None and v not in (None, "", "."):
                try:
                    obs[d] = float(v)
                except ValueError:
                    pass
            el.clear()
        elif event == "end" and tag == "Series":
            if cur is not None and obs:
                out.append((cur, obs))
            cur, obs = None, None
            el.clear()
    return out


# How far back an incremental run reaches, by the query's own frequency. A
# flat three-year window was wrong in a way only the nightly run could show:
# **an annual series published with a lag has nothing inside three years**, so
# HPD returned a full envelope with zero series and the adapter correctly
# called it dead. The assertion was right; the window was not.
INCREMENTAL_YEARS = {"A": 25, "Q": 6, "M": 4, "W": 3, "D": 3}


@adapter("imf")
def fetch(ctx):
    # Names before series: a dimension code with no name would otherwise be
    # written into a title and stay there, because `store.ingest` never
    # updates a title once a series exists. Conditional, so an unchanged set
    # of structures costs six 304s.
    try:
        imfnames.refresh(ctx)
    except Exception as exc:
        # A naming failure is not an ingest failure. The titles fall back to
        # raw codes, which is what they said before this existed.
        ctx.note("imf", "dimension names unavailable, titles keep raw "
                        "codes: %s" % exc)
    for q in QUERIES:
        back = INCREMENTAL_YEARS.get(q.freq, 4)
        start = q.start if ctx.backfill else str(_dt.date.today().year - back)
        body, _meta = net.get(BASE % (q.flow, q.key, start), timeout=900)
        if body is None:
            continue
        rows = _parse(body)
        if not rows:
            # The trap this adapter exists to survive. An empty result here is
            # indistinguishable from a healthy one at the HTTP layer, so it has
            # to be a loud failure or it becomes a source that silently died.
            raise net.NetError(
                "IMF %s/%s answered %d bytes with no series at all. The key no "
                "longer matches anything the dataflow publishes - this is what "
                "a dead key looks like, because the envelope is returned in "
                "full either way." % (q.flow, q.key, len(body)))
        n = 0
        for dims, obs in rows:
            parts = [dims[d] for d in ID_DIMS if dims.get(d)]
            if not parts:
                continue
            place = dims.get("COUNTRY") or dims.get("REF_AREA")
            what = dims.get("INDICATOR") or dims.get("INDEX_TYPE")
            title = imfnames.retitle(q.label, place, what, q.flow)
            unit = q.unit
            measure = measure_of(q.flow, parts)
            if measure:
                unit = measure[0]
                title = "%s, %s" % (title, measure[1])
            yield Series("%s.%s" % (q.flow, ".".join(parts)), obs,
                         title=title, unit=unit, freq=q.freq,
                         revising=True, revision_window_days=400)
            n += 1
        note = "%s %s: %d series" % (q.flow, q.key, n)
        # The floor is only meaningful against the SAME window it was measured
        # on. An incremental run legitimately sees fewer series - an economy
        # that stopped reporting two years ago is absent from a four-year
        # window and present in a forty-year one - so comparing a short window
        # against a full-history count reported a 58% collapse every single
        # night for a dataflow that had not changed at all.
        if ctx.backfill and q.expect and n < q.expect * 0.7:
            note += " (verified at %d; down %d%%)" % (
                q.expect, int(100 - 100.0 * n / q.expect))
        ctx.note("imf", note)
