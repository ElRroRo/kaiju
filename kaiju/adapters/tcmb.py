"""TCMB EVDS: Turkish macro, and the sharpest live case of assert-don't-assume.

Turkey is opportunistic in Kaiju's premise rather than core, and the Turkey
research found access thinner than assumed: **TCMB EVDS is the only real API**.
TUIK's SDMX service is alive and returns a clean 401, but its web-service
contract serves "only public institutions and entities with public status",
which a private fund is not. BDDK, TBB and the Treasury Debt Office are
bulk-only.

**The dead path succeeds and the live path fails.** This is where the standing
principle got its cleanest statement, and it was re-confirmed here on
2026-08-17 with a working key in hand:

    evds3.tcmb.gov.tr/service/evds/...     -> HTTP 200, an HTML SPA shell
    evds3.tcmb.gov.tr/igmevdsms-dis/...    -> HTTP 200, actual JSON

The documented path - the one in TCMB's own tutorial - answers 200 with a page.
The working one carries no `service/evds` segment at all. Withhold the key and
the live path says so in a typed body (`403`, *"Required request header 'key'
is not present"*), while the dead path goes on returning its 200. An adapter
that treated 2xx as health would prefer the broken path forever.

**The key is an HTTP header named `key`**, not a query parameter.

**Kaiju never adjudicates Turkish inflation.** The credibility mechanism
annotates TUIK's CPI per series with `disputed_methodology` and points at ENAG
through `credibility_alt_series` - the pairing is metadata, not a merge, and
both are shown. ENAG itself remains unreachable: its own origin TLS is broken
(HTTP 525), confirmed rather than assumed.

**`TP.TUFE1YI.T1` is the PRODUCER price index, not the consumer one.** It was
carried here as "Consumer price index, general" from 2026-08-17 to 2026-09-09,
and `excel-desk` quoted it on a row labelled TUFE. The code is a false friend:
`TUFE1YI` reads like TUFE, but EVDS's own catalogue puts it in datagroup
`bie_tufe1yi`, *Domestic Producer Price Index* - Yurt Ici UFE. The arithmetic
settles it without reference to any label. Dec-over-Dec from this series runs
25.15 / 79.89 / 97.72 / 44.22 / 28.52 for 2020-24, which are the published
Yi-UFE annuals exactly; TUFE for those years is 14.60 / 36.08 / 64.27 / 64.77
/ 44.38.

**`TP.FG.J0` stopped advancing at 2026-01 because TurkStat rebased**, and its
datagroup `bie_tukfiy4` is now marked *(Arsiv)*. The per-series retirement
guard below cannot see this: it fires only when a window returns *no* value,
and a rebased series keeps returning its last one forever. The change-based
staleness test in `kaiju.snapshot` is what catches a rebase, and it did - the
lesson is that a stale line in the nightly report is the signal, not the
absence of an error. Two live successors replaced it, both verified against
the published 31.51% year-on-year for 2026-08:

    TP.GENENDEKS.T1       bie_tukfiy2003   2003=100, CONTINUED past the rebase
    TP.TUKFIY2025.GENEL   bie_tukfiy2025   2025=100, the new headline index

`TP.GENENDEKS.T1` is the one to reason over: same base as `TP.FG.J0`, so the
history either side of the rebase is one continuous index rather than a splice.
`TP.FG.J0` stays in the list, retitled, because retiring it would discard the
vintages it already carries.

**How to check this class of question without guessing codes.** The catalogue
endpoints live on the same undocumented host as the data path, and answer the
two questions that matter - what is this series really, and has its group
stopped:

    datagroups/key=<K>&mode=0&type=json     all 678 groups, with END_DATE
    serieList/key=<K>&type=json&code=<dg>   the series inside one group

A group whose END_DATE has stopped advancing is a rebase, and the successor is
almost always a sibling group whose name carries the new base year.

Needs a free key in `kaiju.local.json`:

    {"keys": {"tcmb": "..."}}

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

# No `service/evds` segment. That is the whole finding.
BASE = "https://evds3.tcmb.gov.tr/igmevdsms-dis/"

# Verified live 2026-08-17: each returned a 200 carrying non-null values, which
# is the only test that distinguishes a live series here from a dead one.
SERIES = (
    ("TP.DK.USD.A.YTL", "US dollar buying rate", "TRY per USD", "D"),
    ("TP.DK.EUR.A.YTL", "Euro buying rate", "TRY per EUR", "D"),
    ("TP.APIFON4", "CBRT policy rate, one-week repo", "pct", "D"),
    ("TP.AB.A01", "Gross international reserves", "mn_usd", "W"),
    # The CPI. Read the module docstring before touching these four - the
    # names in this block were wrong for three weeks and a workbook quoted
    # producer prices as consumer prices because of it.
    ("TP.GENENDEKS.T1", "Consumer price index, general (2003=100)",
     "index", "M"),
    ("TP.TUKFIY2025.GENEL", "Consumer price index, general (2025=100)",
     "index", "M"),
    ("TP.FG.J0",
     "Consumer price index, general (2003=100, archived after 2026-01)",
     "index", "M"),
    # NOT the CPI. See the docstring.
    ("TP.TUFE1YI.T1", "Domestic producer price index (Yi-UFE), general",
     "index", "M"),
    ("TP.RK.T1.Y", "Real effective exchange rate", "index", "M"),
)

# Tried and refused with HTTP 400, so the codes are wrong rather than the
# series being absent. Recorded so the next attempt starts from here instead of
# guessing the same two again: TP.ODEMGZS.BDTTOPLAM (current account) and
# TP.SANAYIUR.Y1 (industrial production). Both exist in EVDS under identifiers
# that still need to be read off its own category listing.
UNRESOLVED = ("current account balance", "industrial production index")


def _date(text):
    """EVDS writes `01-01-2026`, and also `2026-1` or `01-2026` for monthly series."""
    if not text:
        return None
    t = str(text).strip()
    try:
        parts = t.split("-")
        if len(parts) == 2 and len(parts[0]) <= 2 and len(parts[1]) == 4:
            return _dt.date(int(parts[1]), int(parts[0]), 1)
        if "-" in t and len(t.split("-")[0]) == 2:
            d, m, y = t.split("-")
            return _dt.date(int(y), int(m), int(d))
        if "-" in t:
            parts = t.split("-")
            if len(parts) == 2:
                return _dt.date(int(parts[0]), int(parts[1]), 1)
            return _dt.date(int(parts[0]), int(parts[1]), int(parts[2]))
        return _dt.date(int(t), 12, 31)
    except (ValueError, TypeError):
        return None


def _number(v):
    """`12,5` (a decimal comma) and `1,234.5` (a thousands comma) both read as written."""
    s = str(v).strip()
    s = s.replace(",", "") if ("," in s and "." in s) else s.replace(",", ".")
    return float(s)


@adapter("tcmb")
def fetch(ctx):
    key = ctx.key("tcmb")
    start = "01-01-1990" if ctx.backfill else (
        _dt.date.today() - _dt.timedelta(days=400)).strftime("%d-%m-%Y")
    end = _dt.date.today().strftime("%d-%m-%Y")

    for code, title, unit, freq in SERIES:
        url = ("%sseries=%s&startDate=%s&endDate=%s&type=json"
               % (BASE, code, start, end))
        doc, _ = net.get_json(url, headers={"key": key}, timeout=180)
        items = (doc or {}).get("items")
        if items is None:
            raise net.NetError(
                "TCMB returned no items block for %s: %r. If this is an HTML "
                "body, the request went to the documented path rather than "
                "the working one - they differ only in the URL."
                % (code, str(doc)[:160]))
        field = code.replace(".", "_")
        obs = {}
        for it in items:
            d = _date(it.get("Tarih"))
            v = it.get(field)
            if d is None or v in (None, "", "null"):
                continue
            try:
                obs[d] = _number(v)
            except ValueError:
                continue
        if not obs:
            # A window of entirely null values is what a retired series looks
            # like here - the envelope still arrives, with nothing in it.
            raise net.NetError(
                "TCMB %s returned %d rows and not one value since %s; the "
                "series has been retired or renamed" % (code, len(items),
                                                        start))
        yield Series(code, obs, title="Turkey, " + title, unit=unit,
                     freq=freq, revising=True, revision_window_days=400)
