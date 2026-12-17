"""Philadelphia Fed forecast surveys: SPF (1968-) and Livingston (1946-).

Two of the very few free forecast ARCHIVES that exist. Both are published as
Excel workbooks on the Federal Reserve Bank of Philadelphia's site (Fed-authored
publications; terms on the survey pages, quoted in source_terms.py).

**The one rule that matters: a forecast is known on the day the survey was
released, not on the day it is about.** Each point is therefore stored as a
vintage `(ref_date = the period forecast, vintage_date = release date, value)`.
One series per (statistic, variable) then carries every survey's forecast of
every target period, and a rewind to a past day sees exactly the surveys that
had been released by then. Nothing is "revised": a later survey adds a new
vintage for the same target.

SPF (`spf`)
    * `meanLevel.xlsx`, `medianLevel.xlsx`: one sheet per variable, one row per
      survey quarter (YEAR, QUARTER), columns `X1..X6` = forecast for the
      previous quarter, the survey quarter, and the next four quarters
      (target = survey quarter + column - 2); `XA..XD` = annual-average forecast
      for the survey year and the next one to three years. Sheets `X_2..X_6`
      (derived real-rate forecasts) use the same offsets. A sheet with one
      value column (the 5- and 10-year expectations) is dated at the survey
      quarter, because its horizon is fixed ahead of the survey.
    * Release dates: `spf-release-dates.txt`, "News Release Date" per survey from
      1990 Q2. **Before 1990 Q2 the true dates are not known** (the file says
      so); those surveys are dated to the LAST day of the survey quarter. Every
      real release since 1990 fell inside its quarter (the 1990 Q2 survey, taken
      after the fact, is the lone exception), so this is late, never early.
      Delayed surveys (government shutdowns: 1996 Q1, 2013 Q4, 2019 Q1, 2026 Q1)
      carry their actual later dates.

Livingston (`livingston`)
    * `medians.xlsx`, `means.xlsx`: one sheet per variable, one row per survey
      (June and December), columns `X_ZM` forecast for the survey month (or
      quarter), `X_6M` six and `X_12M` twelve months later, `X_ZY`, `X_1Y`,
      `X_2Y` annual-average forecasts for the survey year and the next two,
      `X_10Y` ten-year growth. `X_BP`/`X_BY` are the last historical values the
      forecasters had been shown: that is data, not a forecast, and is not taken.
    * Release dates: `livingston-release-dates.xlsx`, "Exact" where known else
      "Not After" (an upper bound, so safe); the one survey with neither
      (December 1951) is dated survey month + 45 days (the longest real lag in
      the file is 42). The workbook types the 1946-1948
      survey years as 2046-2048; the parser undoes that and checks it.

Pure ASCII by project convention.
"""

import datetime as _dt
import io
import re

from . import Series, adapter
from .. import net

SPF_BASE = ("https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/"
            "survey-of-professional-forecasters/")
LIV_BASE = ("https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/livingston-survey/")
SPF_FILES = (("MEAN", SPF_BASE + "historical-data/meanLevel.xlsx"),
             ("MEDIAN", SPF_BASE + "historical-data/medianLevel.xlsx"))
SPF_DATES = SPF_BASE + "spf-release-dates.txt"
LIV_FILES = (("MEAN", LIV_BASE + "historical-data/means.xlsx"),
             ("MEDIAN", LIV_BASE + "historical-data/medians.xlsx"))
LIV_DATES = LIV_BASE + "livingston-release-dates.xlsx"


def _num(v):
    """A float, or None for '#N/A', blanks and text. A bool is not a number."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v else None
    return None


def _wb(data):
    import warnings
    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)


def _add_quarters(d, n):
    m = d.year * 12 + (d.month - 1) + 3 * n
    return _dt.date(m // 12, m % 12 + 1, 1)


def _add_months(d, n):
    m = d.year * 12 + (d.month - 1) + n
    return _dt.date(m // 12, m % 12 + 1, 1)


def _quarter_end(year, q):
    m = 3 * q
    return (_dt.date(year + (m == 12), m % 12 + 1, 1) - _dt.timedelta(days=1))


# ------------------------------------------------------------------- SPF dates
def parse_spf_dates(text):
    """spf-release-dates.txt -> {(year, quarter): news release date}.

    Lines look like `1990 Q2   8/23/90*   8/31/90*` (year given), or
    `     Q3   8/23/90   11/28/90` (year carried from the line above). The second
    date is the NEWS RELEASE date; the first is the deadline for forecasters.
    """
    out, year = {}, None
    for line in text.splitlines():
        m = re.match(r"\s*(?:(\d{4})\s+)?Q([1-4])\s+(\d{1,2}/\d{1,2}/\d{2})\W*\s+(\d{1,2}/\d{1,2}/\d{2})", line)
        if not m:
            continue
        if m.group(1):
            year = int(m.group(1))
        if year is None:
            raise net.NetError("SPF release dates: a quarter row before any year: %r" % line)
        mo, d, y = [int(x) for x in m.group(4).split("/")]
        y += 1900 if y >= 50 else 2000
        out[(year, int(m.group(2)))] = _dt.date(y, mo, d)
    if len(out) < 100:
        raise net.NetError("SPF release dates: parsed %d surveys, expected 130+" % len(out))
    return out


def spf_release(dates, year, q):
    """Release date of the (year, q) survey; pre-1990Q2 -> end of the survey quarter."""
    return dates.get((year, q)) or _quarter_end(year, q)


# ---------------------------------------------------------------------- SPF data
def _spf_cols(sheet, header):
    """header -> [(column index, kind, offset)]. kind: q (quarterly target), a (annual), s (single)."""
    out = []
    pre = sheet.upper()
    for j, h in enumerate(header):
        if j < 2 or h is None:
            continue
        h = str(h).strip()
        suf = h[len(pre):] if h.upper().startswith(pre) else h
        suf = suf.lstrip("_")
        if suf == "":
            out.append((j, "s", 0))
        elif suf.isdigit() and 1 <= int(suf) <= 6:
            out.append((j, "q", int(suf) - 2))
        elif len(suf) == 1 and suf in "ABCD":
            out.append((j, "a", "ABCD".index(suf)))
        else:
            raise net.NetError("SPF sheet %s: unrecognised column %r" % (sheet, h))
    if not out:
        raise net.NetError("SPF sheet %s: no value columns in %r" % (sheet, header))
    return out


def parse_spf(data, stat, dates):
    """One SPF workbook -> [Series] (quarterly-target, annual-target, single-horizon)."""
    wb = _wb(data)
    out = []
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        if not rows or not rows[0] or str(rows[0][0]).strip().upper() != "YEAR":
            raise net.NetError("SPF sheet %s: header moved: %r" % (ws.title, rows[0][:3] if rows else None))
        cols = _spf_cols(ws.title, rows[0])
        by = {"q": {}, "a": {}, "s": {}}
        for r in rows[1:]:
            if not r or _num(r[0]) is None or _num(r[1]) is None:
                continue
            y, q = int(r[0]), int(r[1])
            sq = _dt.date(y, 3 * q - 2, 1)
            vd = spf_release(dates, y, q)
            for j, kind, off in cols:
                v = _num(r[j]) if j < len(r) else None
                if v is None:
                    continue
                if kind == "q":
                    ref = _add_quarters(sq, off)
                elif kind == "a":
                    ref = _dt.date(y + off, 1, 1)
                else:
                    ref = sq
                # Surveys arrive oldest first, so where two surveys share a
                # release date (1990 Q2 and Q3 were both released 1990-08-31)
                # the later one wins the (target, date) slot.
                by[kind][(ref, vd)] = v
        for kind, slot in by.items():
            trip = [(k[0], k[1], v) for k, v in sorted(slot.items())]
            if not trip:
                continue
            suffix = {"q": "", "a": "_ANN", "s": ""}[kind]
            freq = {"q": "Q", "a": "A", "s": "Q"}[kind]
            what = {"q": "quarterly forecast target", "a": "annual-average forecast target",
                    "s": "fixed-horizon expectation dated at the survey quarter"}[kind]
            out.append(Series("%s_%s%s" % (stat, ws.title.upper(), suffix),
                              {},
                              title="SPF %s forecast of %s (%s; each point known at its survey release date)"
                                    % (stat.lower(), ws.title, what),
                              unit="level_or_pct", freq=freq, revising=True, vintages=trip))
    return out


# ------------------------------------------------------------- Livingston
def parse_livingston_dates(data):
    """livingston-release-dates.xlsx -> {survey month start: release date}."""
    wb = _wb(data)
    if "Dates" not in wb.sheetnames:
        raise net.NetError("Livingston release dates lost their 'Dates' sheet: %r" % wb.sheetnames)
    out = {}
    for r in wb["Dates"].iter_rows(values_only=True):
        if not r or not isinstance(r[0], _dt.datetime):
            continue
        s = r[0]
        year = s.year - 100 if s.year > 2030 else s.year      # 2046 is 1946 mistyped
        exact = r[1] if isinstance(r[1], _dt.datetime) else None
        bound = r[2] if len(r) > 2 and isinstance(r[2], _dt.datetime) else None
        rel = exact or bound
        sm = _dt.date(year, s.month, 1)
        # One survey (December 1951) has neither date in the workbook. The
        # longest lag anywhere in the file is 42 days, so survey month + 45 is
        # late, never early.
        out[sm] = rel.date() if rel else sm + _dt.timedelta(days=45)
    if len(out) < 100:
        raise net.NetError("Livingston release dates: parsed %d surveys, expected 160+" % len(out))
    bad = [k for k, v in out.items() if v < k]
    if bad:
        raise net.NetError("Livingston release date earlier than its survey month for %s" % sorted(bad)[:3])
    return out


LIV_MONTHLY = {"ZM": 0, "6M": 6, "12M": 12}
LIV_ANNUAL = {"ZY": 0, "1Y": 1, "2Y": 2}


def parse_livingston(data, stat, dates):
    """One Livingston workbook -> [Series]: monthly targets, annual targets, 10-year growth."""
    wb = _wb(data)
    out = []
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        if not rows or not rows[0] or str(rows[0][0]).strip().lower() != "date":
            raise net.NetError("Livingston sheet %s: header moved: %r" % (ws.title, rows[0][:3] if rows else None))
        pre = ws.title.upper() + "_"
        cols = []
        for j, h in enumerate(rows[0]):
            if j == 0 or h is None:
                continue
            h = str(h).strip()
            suf = h[len(pre):] if h.upper().startswith(pre) else h
            if suf in LIV_MONTHLY:
                cols.append((j, "m", LIV_MONTHLY[suf]))
            elif suf in LIV_ANNUAL:
                cols.append((j, "a", LIV_ANNUAL[suf]))
            elif suf == "10Y":
                cols.append((j, "t", 0))
            elif suf in ("BP", "BY"):
                continue            # base values: history the forecasters were shown, not a forecast
            else:
                raise net.NetError("Livingston sheet %s: unrecognised column %r" % (ws.title, h))
        by = {"m": {}, "a": {}, "t": {}}
        for r in rows[1:]:
            if not r or not isinstance(r[0], (_dt.datetime, _dt.date)):
                continue
            sm = _dt.date(r[0].year, r[0].month, 1)
            vd = dates.get(sm)
            if vd is None:
                raise net.NetError("Livingston %s survey %s has no release date" % (ws.title, sm))
            for j, kind, off in cols:
                v = _num(r[j]) if j < len(r) else None
                if v is None:
                    continue
                ref = _add_months(sm, off) if kind == "m" else (
                    _dt.date(sm.year + off, 1, 1) if kind == "a" else sm)
                by[kind][(ref, vd)] = v
        for kind, slot in by.items():
            trip = [(k[0], k[1], v) for k, v in sorted(slot.items())]
            if not trip:
                continue
            suffix = {"m": "", "a": "_ANN", "t": "_10Y"}[kind]
            freq = {"m": "M", "a": "A", "t": "M"}[kind]
            what = {"m": "month or quarter of the target (survey month, +6, +12 months)",
                    "a": "annual-average target (survey year, +1, +2)",
                    "t": "ten-year growth, dated at the survey month"}[kind]
            out.append(Series("%s_%s%s" % (stat, ws.title.upper(), suffix),
                              {},
                              title="Livingston %s forecast of %s (%s; each point known at its survey release date)"
                                    % (stat.lower(), ws.title, what),
                              unit="level_or_pct", freq=freq, revising=True, vintages=trip))
    return out


# ---------------------------------------------------------------------- network
def _check(series, floor, label):
    if len(series) < floor:
        raise net.NetError("%s gave %d series; expected at least %d" % (label, len(series), floor))
    if not any(s.vintages for s in series):
        raise net.NetError("%s gave series without vintages" % label)


@adapter("spf")
def fetch_spf(ctx):
    body, _ = net.get(SPF_DATES)
    dates = parse_spf_dates(body.decode("utf-8", "replace") if isinstance(body, bytes) else body)
    got = []
    for stat, url in SPF_FILES:
        data, _ = ctx.cached_get(url, timeout=300)
        if data is None:
            continue
        got.extend(parse_spf(data, stat, dates))
    if not got:
        ctx.mark_unchanged("SPF workbooks answered 304 Not Modified")
        return
    _check(got, 80, "SPF")
    for s in got:
        yield s


@adapter("livingston")
def fetch_livingston(ctx):
    body, _ = net.get(LIV_DATES)
    dates = parse_livingston_dates(body)
    got = []
    for stat, url in LIV_FILES:
        data, _ = ctx.cached_get(url, timeout=300)
        if data is None:
            continue
        got.extend(parse_livingston(data, stat, dates))
    if not got:
        ctx.mark_unchanged("Livingston workbooks answered 304 Not Modified")
        return
    _check(got, 40, "Livingston")
    for s in got:
        yield s
