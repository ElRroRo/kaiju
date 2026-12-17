"""Bank of England: SONIA, Bank Rate and the gilt nominal spot curve (batch world-rest). Tier B.

The Bank's Statistical Interactive Database serves CSV by series code:
`https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes&Datefrom=..&Dateto=..&SeriesCodes=<code>&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N`,
keyless (the Bank's own help text asks for no registration; the yield-curve page
says storing the data is fine "providing that the data were used according to the
conditions listed on that page", i.e. the legal page: "download, display or print
the Resources for personal use or internal use within an individual
organisation for non-commercial purposes", read 2026-11-05). Tier B, as the BoE
text source is: Kaiju sells no data, and whether a user's own use fits these terms
is theirs to judge, which is why Setup names this licence.

Series (codes checked live on 2026-11-05; the three curve codes were checked
against the Bank's own yield-curve workbook, sheet "4. spot curve", for the day
2026-10-30: 5y 4.896, 10y 5.277, 20y 5.756 equal IUDSNZC, IUDMNZC, IUDLNZC):

    BOE_SONIA          IUDSOIA  Sterling overnight index average, percent, from 1997-01-02
    BOE_BANK_RATE      IUDBEDR  Official Bank Rate, percent, daily from 1975-01-02
    BOE_GILT_SPOT_5Y   IUDSNZC  UK nominal spot (zero-coupon) yield, 5 years, percent, from 1982-01-04
    BOE_GILT_SPOT_10Y  IUDMNZC  same, 10 years, from 1982-01-04
    BOE_GILT_SPOT_20Y  IUDLNZC  same, 20 years, from 1992-02-11

The inflation (IUD?IZC) and par-yield (IUD?NPY) codes exist too and are not taken:
their maturities were not checked against the workbook.

**Revisions.** The Bank says its archive curves may be updated ("Any updates to
archive yield curve data are made available by close of business of the second
working day of each month") so the three curve series are stored as revising
with a 45-day window; SONIA and Bank Rate are not.

**Backfill vs nightly.** Backfill asks from 1970-01-01 (the database returns
from each series' own start); nightly asks for the last 45 days.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

URL = ("https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes&Datefrom=%s&Dateto=%s"
       "&SeriesCodes=%s&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N")
SERIES = (
    ("BOE_SONIA", "IUDSOIA", "Bank of England: SONIA (sterling overnight index average)", False),
    ("BOE_BANK_RATE", "IUDBEDR", "Bank of England: official Bank Rate", False),
    ("BOE_GILT_SPOT_5Y", "IUDSNZC", "Bank of England: UK gilt nominal spot yield, 5 years", True),
    ("BOE_GILT_SPOT_10Y", "IUDMNZC", "Bank of England: UK gilt nominal spot yield, 10 years", True),
    ("BOE_GILT_SPOT_20Y", "IUDLNZC", "Bank of England: UK gilt nominal spot yield, 20 years", True),
)
MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def _date(text):
    d, m, y = text.split()
    return _dt.date(int(y), MONTHS[m], int(d))


def parse(text, code):
    """IADB CSV -> {date: value}. Raises on an HTML page, a wrong header or no rows (never zero rows quietly)."""
    lines = [l.strip() for l in text.replace("\r", "").split("\n") if l.strip()]
    if not lines or lines[0].replace(" ", "") != "DATE,%s" % code:
        raise net.NetError("BoE IADB answer for %s has header %r" % (code, lines[0][:60] if lines else None))
    obs = {}
    for l in lines[1:]:
        d, _, v = l.partition(",")
        if v.strip() in ("", "n/a"):
            continue
        obs[_date(d)] = float(v)
    if not obs:
        raise net.NetError("BoE IADB gave no observations for %s" % code)
    return obs


def _stamp(d):
    return "%02d/%s/%d" % (d.day, list(MONTHS)[d.month - 1], d.year)


@adapter("boe_rates")
def fetch(ctx):
    today = _dt.date.today()
    start = _dt.date(1970, 1, 1) if ctx.backfill else today - _dt.timedelta(days=45)
    for code, iadb, title, revising in SERIES:
        body, _ = net.get(URL % (_stamp(start), _stamp(today), iadb), accept="text/csv")
        obs = parse(body.decode("utf-8", "replace"), iadb)
        yield Series(code, obs, title=title, unit="percent", freq="D", revising=revising,
                     revision_window_days=45 if revising else None)
