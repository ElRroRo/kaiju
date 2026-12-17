"""FINRA daily short-sale volume, aggregated to the whole market.

FINRA publishes one pipe-delimited file per trading day,
`https://cdn.finra.org/equity/regsho/daily/CNMSshvolYYYYMMDD.txt` (consolidated
NMS), with a row per symbol: Date|Symbol|ShortVolume|ShortExemptVolume|
TotalVolume|Market. Verified live 2026-11-04: the consolidated file exists from
**2018-08-01** (the days before it answer 403), about 11,300 symbols a day,
~400 KB. **Volumes are not always whole numbers**: from some date in 2026 the
file carries fractional shares ("612112.706754"), which an integer parse
silently turned into 10,000 bad rows on the first live run, so they are floats. Weekend and holiday files do not exist and also answer 403; that is
read as "not published", and a run in which not one weekday in its window had a
file fails loudly instead of reporting zero.

**Why four market-level series and not one per ticker.** Per symbol this would
be ~11,300 series growing by that many rows a day (28 million rows by now),
almost all of them illiquid names whose short volume is noise. The question the
concept map asks is market-wide (did shorting surge in March 2020?), and the
per-symbol file stays available at a stable URL, so the owner's rule applies:
keep the aggregate and the link, not a copy. The four series:

    FINRA_SHORT_VOLUME         sum of ShortVolume (shares)
    FINRA_SHORT_EXEMPT_VOLUME  sum of ShortExemptVolume (shares)
    FINRA_TOTAL_VOLUME         sum of TotalVolume (shares)
    FINRA_SHORT_SHARE          100 * short / total (percent)

Dated by trade date. FINRA posts each day's file by about 6 pm New York the
same evening, so a trade date is public on the day it ends; the flat layer's
"visible once the period has ended" rule is therefore not early. Files are not
revised, so the series are not marked revising.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import Series, adapter
from .. import net

BASE = "https://cdn.finra.org/equity/regsho/daily/CNMSshvol%s.txt"
FIRST_DAY = _dt.date(2018, 8, 1)
MIN_ROWS = 1000     # a real file has ~11,000 symbols
HEADER = "Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market"


def parse_day(text, day):
    """One day's file -> dict(short, exempt, total, symbols). Raises on a changed layout."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines or lines[0] != HEADER:
        raise net.NetError("FINRA short-volume header moved: %r" % (lines[0][:80] if lines else None))
    short = exempt = total = 0.0
    n = bad = 0
    want = day.strftime("%Y%m%d")
    for l in lines[1:]:
        f = l.split("|")
        try:
            if len(f) != 6 or f[0] != want:
                raise ValueError
            s, e, t = float(f[2]), float(f[3]), float(f[4])
        except ValueError:
            bad += 1
            continue
        short, exempt, total, n = short + s, exempt + e, total + t, n + 1
    if n < MIN_ROWS or bad > max(5, n // 100):
        raise net.NetError("FINRA short-volume %s: %d good rows, %d bad (expected ~11,000 good)" % (day, n, bad))
    if total <= 0 or short > total:
        raise net.NetError("FINRA short-volume %s: implausible totals short=%d total=%d" % (day, short, total))
    return {"short": short, "exempt": exempt, "total": total, "symbols": n}


def to_series(days):
    """{date: parse_day result} -> the four market-level Series."""
    def build(code, title, unit, f):
        return Series(code, {d: f(r) for d, r in sorted(days.items())}, title=title, unit=unit, freq="D")
    return [
        build("FINRA_SHORT_VOLUME", "FINRA daily short-sale volume, all symbols (shares)", "shares", lambda r: float(r["short"])),
        build("FINRA_SHORT_EXEMPT_VOLUME", "FINRA daily short-exempt volume, all symbols (shares)", "shares",
              lambda r: float(r["exempt"])),
        build("FINRA_TOTAL_VOLUME", "FINRA daily total reported volume, all symbols (shares)", "shares",
              lambda r: float(r["total"])),
        build("FINRA_SHORT_SHARE", "FINRA short-sale volume as a share of total reported volume (percent)", "pct",
              lambda r: 100.0 * r["short"] / r["total"]),
    ]


def fetch_day(day):
    """Return parse_day for `day`, or None when FINRA published no file (weekend, holiday, not yet posted)."""
    try:
        body, _ = net.get(BASE % day.strftime("%Y%m%d"), timeout=120)
    except net.NetError as e:
        if e.status in (403, 404):
            return None
        raise
    return parse_day(body.decode("utf-8", "replace") if isinstance(body, bytes) else body, day)


@adapter("finra")
def fetch(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    start = FIRST_DAY if ctx.backfill else today - _dt.timedelta(days=14)
    days, weekdays, d = {}, 0, start
    while d <= today:
        if d.weekday() < 5:
            weekdays += 1
            r = fetch_day(d)
            if r is not None:
                days[d] = r
        d += _dt.timedelta(days=1)
    if not days:
        raise net.NetError("FINRA short-volume: none of %d weekdays from %s had a file" % (weekdays, start))
    # holidays are ~4% of weekdays; far fewer files than that means FINRA moved or blocked us
    if weekdays >= 8 and len(days) < 0.8 * weekdays:
        raise net.NetError("FINRA short-volume: only %d of %d weekdays had a file" % (len(days), weekdays))
    for s in to_series(days):
        yield s
