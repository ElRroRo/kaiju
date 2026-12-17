"""SEC Form 13F data sets, aggregated to the whole market by filing date (batch us-events).

The SEC's "Form 13F Data Sets" page
(`sec.gov/data-research/sec-markets-data/form-13f-data-sets`) offers zip files of
the 13F-HR filings made in each period: quarterly files `2013q2_form13f.zip` ..
`2023q4_form13f.zip`, then rolling three-month files (`01jan2024-29feb2024_...`
.. `01jun2026-31aug2026_form13f.zip`). Verified live 2026-11-05: 54 files from
2013 Q2, about 50-100 MB each (the holdings table `INFOTABLE.tsv` is most of that;
Kaiju does not read it). Each zip holds `SUBMISSION.tsv` (accession, filing date,
type, filer CIK, period of report) and `SUMMARYPAGE.tsv` (the filer's own totals:
`TABLEENTRYTOTAL` positions and `TABLEVALUETOTAL` market value).

**Aggregation, and what is not stored.** No per-holding and no per-filer rows are
stored. For each FILING DATE, over original `13F-HR` filings only (amendments
`13F-HR/A` and notices `13F-NT` excluded so a position is not counted twice):

    SEC_13F_FILINGS          number of 13F-HR filings made that day (count)
    SEC_13F_POSITIONS        sum of TABLEENTRYTOTAL, the positions those filings report (count)
    SEC_13F_REPORTED_VALUE   sum of TABLEVALUETOTAL, the market value they report (USD)

This is the filing flow the market sees around the 45-day deadlines (mid
February, May, August, November): how much institutional reporting lands and how
large it is. It is NOT a measure of institutional ownership at a date: the same
position reappears each quarter. The per-filing totals are the filers' own;
the data set carries no per-holding detail here.

**Units.** The data-set readme: "Starting on January 3, 2023, market value is
reported rounded to the nearest dollar. Previously, market value was reported
in thousands." Filings dated before 2023-01-03 are multiplied by 1,000 so the
series is in dollars throughout.

**Time.** A filing is public on EDGAR the day it is filed (`FILING_DATE`, a
calendar day), so each observation is dated by its filing day: the flat layer
shows a day only once it has ended, which is late, never early. The data-set
files themselves appear later (the SEC posts them after each period) but the
filings they list were public on EDGAR on those days. Values are never revised
by the data set. Late-filed old periods (a 2010 period filed in 2013) land on
their real filing day.

**Integrity.** A zip with no `SUBMISSION.tsv` or `SUMMARYPAGE.tsv`, a changed
header, no 13F-HR row, or more than 1 percent of rows whose totals are not
integers, raises. The same accession in two zips is counted once.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io
import re
import zipfile

from . import Series, adapter
from .. import net

PAGE = "https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets"
SITE = "https://www.sec.gov"
DOLLARS_FROM = _dt.date(2023, 1, 3)
RECENT_FILES = 2
_MON = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
SUB_COLS = ("ACCESSION_NUMBER", "FILING_DATE", "SUBMISSIONTYPE")
SUM_COLS = ("ACCESSION_NUMBER", "TABLEENTRYTOTAL", "TABLEVALUETOTAL")


def sec_date(s):
    """'31-MAY-2013' -> date."""
    m = re.fullmatch(r"(\d{1,2})-([A-Z]{3})-(\d{4})", (s or "").strip().upper())
    if not m or m.group(2) not in _MON:
        raise ValueError("13F date not understood: %r" % (s,))
    return _dt.date(int(m.group(3)), _MON[m.group(2)], int(m.group(1)))


def list_files(page_html):
    """The page's data-set zip links -> [(sort key, url)] oldest first. Raises when it names none."""
    out = {}
    for href in re.findall(r'href="([^"]+?_form13f\.zip)"', page_html):
        name = href.rsplit("/", 1)[-1]
        m = re.match(r"(\d{4})q([1-4])_form13f\.zip$", name)
        if m:
            key = (int(m.group(1)), (int(m.group(2)) - 1) * 3 + 1)
        else:
            m = re.match(r"(\d{2})([a-z]{3})(\d{4})-\d{2}[a-z]{3}\d{4}_form13f\.zip$", name)
            if not m:
                raise net.NetError("13F data-set file name not understood: %s" % name)
            key = (int(m.group(3)), _MON[m.group(2).upper()])
        out[key] = SITE + href if href.startswith("/") else href
    if not out:
        raise net.NetError("SEC 13F data-set page lists no zip files; the page changed")
    return [(k, out[k]) for k in sorted(out)]


def _read_tsv(z, name, need):
    members = {n.rsplit("/", 1)[-1].upper(): n for n in z.namelist()}
    if name not in members:
        raise net.NetError("13F zip has no %s (has %s)" % (name, sorted(members)[:6]))
    rd = csv.DictReader(io.TextIOWrapper(z.open(members[name]), encoding="utf-8", errors="replace", newline=""),
                        delimiter="\t", quoting=csv.QUOTE_NONE)
    if not rd.fieldnames or any(c not in rd.fieldnames for c in need):
        raise net.NetError("13F %s columns moved: %r" % (name, rd.fieldnames))
    return rd


def parse_zip(body, label="zip"):
    """A zip body -> {accession: (filing_date, entries, value_usd)} for original 13F-HR filings."""
    z = zipfile.ZipFile(io.BytesIO(body))
    subs = {}
    for r in _read_tsv(z, "SUBMISSION.TSV", SUB_COLS):
        if r["SUBMISSIONTYPE"] == "13F-HR":
            subs[r["ACCESSION_NUMBER"]] = sec_date(r["FILING_DATE"])
    if not subs:
        raise net.NetError("13F %s: no 13F-HR submission" % label)
    out, bad, n = {}, 0, 0
    for r in _read_tsv(z, "SUMMARYPAGE.TSV", SUM_COLS):
        d = subs.get(r["ACCESSION_NUMBER"])
        if d is None:
            continue
        n += 1
        try:
            entries, value = int(r["TABLEENTRYTOTAL"]), int(r["TABLEVALUETOTAL"])
        except ValueError:
            bad += 1
            continue
        out[r["ACCESSION_NUMBER"]] = (d, entries, value if d >= DOLLARS_FROM else value * 1000)
    if not out or bad > max(3, n // 100):
        raise net.NetError("13F %s: %d summary rows for 13F-HR, %d unreadable" % (label, n, bad))
    return out


def to_series(filings):
    """{accession: (date, entries, value_usd)} -> the three Series, one observation per filing day."""
    by = {}
    for d, entries, value in filings.values():
        a = by.setdefault(d, [0, 0, 0])
        a[0] += 1
        a[1] += entries
        a[2] += value
    def build(code, title, unit, i):
        return Series(code, {d: float(a[i]) for d, a in sorted(by.items())}, title=title, unit=unit, freq="D")
    return [build("SEC_13F_FILINGS", "SEC 13F-HR filings made per day (original filings)", "count", 0),
            build("SEC_13F_POSITIONS", "Positions reported in the 13F-HR filings made that day (sum of TABLEENTRYTOTAL)", "count", 1),
            build("SEC_13F_REPORTED_VALUE", "Market value reported in the 13F-HR filings made that day (USD; sum of TABLEVALUETOTAL)", "usd", 2)]


@adapter("sec_13f")
def fetch(ctx):
    page, _ = net.get(PAGE, timeout=120)
    files = list_files(page.decode("utf-8", "replace") if isinstance(page, bytes) else page)
    if not ctx.backfill:
        files = files[-RECENT_FILES:]
    merged = {}
    for key, url in files:
        # Conditional GET (the SEC serves Last-Modified, verified 2026-11-05): a nightly run moves a 50-100 MB
        # file only on the day the SEC replaces it.
        body, _ = ctx.cached_get(url, timeout=600) if not ctx.backfill else net.get(url, timeout=600)
        if body is None:
            continue
        for acc, v in parse_zip(body, label="%s-%02d" % key).items():
            merged.setdefault(acc, v)
    if not merged:
        ctx.mark_unchanged("SEC 13F data sets: the %d newest files answered 304 Not Modified" % len(files))
        return
    for s in to_series(merged):
        yield s
