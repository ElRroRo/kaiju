"""SEC fails-to-deliver, aggregated to the whole market (batch us-events).

The SEC publishes the Continuous Net Settlement (CNS) fails-to-deliver file as
pipe-delimited text in zip files: `SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY
(FAILS)|DESCRIPTION|PRICE`, one row per security per settlement day. Verified
live 2026-11-05 on the SEC's page (`sec.gov/data/foiadocsfailsdatahtm`): 22
quarterly files `cnsp_sec_fails_2004q1.zip` .. `2009q2` (monthly text files inside),
then two files a month from July 2009 (`cnsfails200907a.zip` ..
`cnsfails202610a.zip`): 435 files in all, about 1-6 MB each. The page says:
"Starting July 2009, each month is contained in two files. The first half of a
given month is available at the end of the month. The second half of a given
month is available at about the 15th of the next month." and "We cannot
guarantee that the data will be posted by a particular date".

**Four market-level series, not one per security.** A row per security is about
3,000 rows a day, mostly tiny positions with no market meaning, and each file
stays at a stable URL: the aggregate and the link are kept, not a copy.

    SEC_FTD_SHARES      sum of QUANTITY (FAILS), all securities (shares)
    SEC_FTD_VALUE_USD   sum of QUANTITY x PRICE over rows with a numeric price (USD)
    SEC_FTD_SYMBOLS     number of securities with a fail that day (count)
    SEC_FTD_UNPRICED    rows with no numeric price (price is ".", so excluded from value)

A fails-to-deliver quantity is the **cumulative net balance of shares that
failed to deliver as of that settlement date**, not a daily flow: summing days
would double count. Each series therefore reads as a level.

**Time, per observation: a vintage.** Each day's value is stored with the date
its file was first public, never the settlement date. First-half files (days
1-15): the last day of that month. Second-half files: the 15th of the next
month. Both follow the SEC's sentence above. Quarterly files (before July
2009) have no stated schedule; their member files carry 2008-11-28 for July and
August 2008, 59 days after the quarter's end, so a quarterly file is dated **60
days after the quarter's end**. That is an assumption from one observed
timestamp (the September 2008 member was re-written on 2010-01-21), flagged in
the registry note; a rewind of the pre-2009-07 history is therefore only as
good as that assumption. Files are not revised, so nothing is marked revising.

**Integrity.** Files end with `Trailer record count N` and `Trailer total
quantity of shares Q`. When present they MUST equal the parsed row count and
quantity, or the file raises. A file that parses to zero rows raises.

Pure ASCII by project convention.
"""

import calendar
import datetime as _dt
import io
import re
import zipfile

from . import Series, adapter
from .. import net

PAGE = "https://www.sec.gov/data/foiadocsfailsdatahtm"
SITE = "https://www.sec.gov"
HEADER = "SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE"
QUARTERLY_LAG_DAYS = 60
RECENT_FILES = 3


def list_files(page_html):
    """The page's zip links -> [(kind, key, url)] oldest first, kind 'q' (quarter 2004q1..) or 'h' (half-month).
    Raises when the page names none."""
    out = {}
    for href in re.findall(r'href="([^"]+?(?:cnsp_sec_fails_\d{4}q[1-4]|cnsfails\d{6}[ab])\.zip)"', page_html):
        m = re.search(r"cnsp_sec_fails_(\d{4})q([1-4])\.zip$", href)
        if m:
            out[("q", "%s%s" % (m.group(1), m.group(2)))] = SITE + href if href.startswith("/") else href
            continue
        m = re.search(r"cnsfails(\d{6}[ab])\.zip$", href)
        out[("h", m.group(1))] = SITE + href if href.startswith("/") else href
    if not out:
        raise net.NetError("SEC fails-to-deliver page lists no zip files; the page changed")
    return [(k[0], k[1], u) for k, u in sorted(out.items(), key=lambda kv: _order(*kv[0]))]


def _order(kind, key):
    """Chronological sort key: a quarterly file by its first month, a half-month file by its month."""
    if kind == "q":
        return (int(key[:4]), (int(key[4]) - 1) * 3 + 1, "")
    return (int(key[:4]), int(key[4:6]), key[6])


def _date(s):
    return _dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def parse_text(text, label="file"):
    """One data text -> {date: {shares, value, symbols, unpriced}}. Checks the trailer when one is present."""
    # Some 2007 files end in a DOS end-of-file byte (\x1a) on a line of its own.
    lines = [l.rstrip("\r\n") for l in text.splitlines() if l.strip().strip("\x1a")]
    if not lines or lines[0].strip() != HEADER:
        raise net.NetError("FTD %s: header moved: %r" % (label, lines[0][:80] if lines else None))
    days = {}
    n = 0
    total_q = 0
    t_count = t_qty = None
    for l in lines[1:]:
        if l.startswith("Trailer record count"):
            t_count = int(l.rsplit(" ", 1)[1])
            continue
        if l.startswith("Trailer total quantity"):
            t_qty = int(l.rsplit(" ", 1)[1])
            continue
        f = l.split("|")
        if len(f) > 6:
            # The description can hold the separator ("BAM| ENTMT INC", 2004-09):
            # date|cusip|symbol|quantity|description|price, so the extra pipes
            # belong to the description.
            f = f[:4] + ["|".join(f[4:-1])] + [f[-1]]
        if len(f) != 6 or not re.fullmatch(r"\d{8}", f[0]) or not re.fullmatch(r"\d+", f[3].strip()):
            raise net.NetError("FTD %s: bad row %r" % (label, l[:100]))
        q = int(f[3])
        d = days.setdefault(_date(f[0]), {"shares": 0, "value": 0.0, "symbols": 0, "unpriced": 0})
        d["shares"] += q
        d["symbols"] += 1
        p = f[5].strip()
        if re.fullmatch(r"\d*\.?\d+", p):
            d["value"] += q * float(p)
        else:
            d["unpriced"] += 1
        n += 1
        total_q += q
    if n == 0:
        raise net.NetError("FTD %s: no data rows" % label)
    if t_count is not None and t_count != n:
        raise net.NetError("FTD %s: trailer says %d rows, parsed %d" % (label, t_count, n))
    if t_qty is not None and t_qty != total_q:
        raise net.NetError("FTD %s: trailer says %d shares, parsed %d" % (label, t_qty, total_q))
    return days


def parse_zip(body, label="zip"):
    """A zip body -> merged {date: ...} over every member text file."""
    z = zipfile.ZipFile(io.BytesIO(body))
    names = [n for n in z.namelist() if not n.endswith("/")]
    if not names:
        raise net.NetError("FTD %s: empty zip" % label)
    out = {}
    for n in names:
        out.update(parse_text(z.read(n).decode("latin-1"), label="%s:%s" % (label, n)))
    return out


def vintage_for(kind, key, day):
    """The date a day's value was first public: see the module docstring."""
    if kind == "q":
        y, q = int(key[:4]), int(key[4])
        qend = _dt.date(y, q * 3, calendar.monthrange(y, q * 3)[1])
        return qend + _dt.timedelta(days=QUARTERLY_LAG_DAYS)
    if key.endswith("a"):
        return _dt.date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])
    y, m = day.year + (day.month == 12), day.month % 12 + 1
    return _dt.date(y, m, 15)


def to_series(files):
    """[(kind, key, {date: agg}), ...] -> the four Series with per-observation vintages."""
    rows = {"SEC_FTD_SHARES": [], "SEC_FTD_VALUE_USD": [], "SEC_FTD_SYMBOLS": [], "SEC_FTD_UNPRICED": []}
    seen = set()
    for kind, key, days in files:
        for d, a in sorted(days.items()):
            if d in seen:
                continue                       # a day in two files (a month boundary): first file wins
            seen.add(d)
            v = vintage_for(kind, key, d)
            rows["SEC_FTD_SHARES"].append((d, v, float(a["shares"])))
            rows["SEC_FTD_VALUE_USD"].append((d, v, float(a["value"])))
            rows["SEC_FTD_SYMBOLS"].append((d, v, float(a["symbols"])))
            rows["SEC_FTD_UNPRICED"].append((d, v, float(a["unpriced"])))
    meta = {"SEC_FTD_SHARES": ("SEC fails-to-deliver: shares failing to deliver, all securities (net balance as of the settlement date)", "shares"),
            "SEC_FTD_VALUE_USD": ("SEC fails-to-deliver: value of fails at the reported price, all securities priced (USD)", "usd"),
            "SEC_FTD_SYMBOLS": ("SEC fails-to-deliver: number of securities with a fail", "count"),
            "SEC_FTD_UNPRICED": ("SEC fails-to-deliver: securities with a fail and no numeric price", "count")}
    return [Series(code, {}, title=meta[code][0], unit=meta[code][1], freq="D", revising=False, vintages=trip)
            for code, trip in rows.items() if trip]


@adapter("sec_ftd")
def fetch(ctx):
    page, _ = net.get(PAGE, timeout=120)
    files = list_files(page.decode("utf-8", "replace") if isinstance(page, bytes) else page)
    if not ctx.backfill:
        files = files[-RECENT_FILES:]
    parsed = []
    for kind, key, url in files:
        # Conditional GET (the SEC serves Last-Modified, verified 2026-11-05): files do not change after posting.
        body, _ = ctx.cached_get(url, timeout=300) if not ctx.backfill else net.get(url, timeout=300)
        if body is None:
            continue
        parsed.append((kind, key, parse_zip(body, label=key)))
    if not parsed:
        ctx.mark_unchanged("SEC fails-to-deliver: the %d newest files answered 304 Not Modified" % len(files))
        return
    for s in to_series(parsed):
        yield s
