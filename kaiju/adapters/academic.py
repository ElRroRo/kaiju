"""Two long academic equity datasets: Shiller (1871-) and Fama-French (1926-).

**Shiller** (`shiller`): Robert Shiller's "U.S. Stock Markets 1871-Present and
CAPE Ratio", `http://www.econ.yale.edu/~shiller/data/ie_data.xls`, the monthly
S&P composite price, dividends and earnings, CPI, 10-year yield, the cyclically
adjusted P/E and the real total-return series behind "Irrational Exuberance".
**The file on Yale's server stopped at 2023-09** (verified live 2026-11-04: the
last data row is 2023.09, and the file's own metadata says last saved
2023-09-17). The history is the value; the source's registry entry says
"frozen", and the nightly staleness check will report it quiet. The workbook is
a legacy OLE2 `.xls`, so it needs `xlrd` in the venv (as the NY Fed GSCPI does);
without it the adapter fails with that message, never with zero rows.
Dates are written `1871.01` (year.month) and `1871.1` means October; the parser
rounds the fraction to a month. Price series are month averages of daily closes
except the last month (its note says "Sept price is Sept 1st close").

**Fama-French** (`french`): Kenneth French's data library at Dartmouth
(`mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/*.zip`), CRSP-based and
re-estimated whenever CRSP is, so every series is revising. Files:
three factors monthly and daily (Mkt-RF, SMB, HML, RF), five factors monthly,
momentum (UMD), and the 12 and 49 industry portfolios (value- and equal-weighted
monthly return). All returns are percent per period, missing = -99.99 / -999
(skipped, never stored as a number). Monthly rows are dated the first of the
month, daily rows by day. A file holds several tables (monthly, annual, number
of firms ...); only the monthly or daily return tables are taken, found by their
title line and header, and a file in which an expected table is missing raises.

Pure ASCII by project convention.
"""

import datetime as _dt
import io
import re
import zipfile

from . import Series, adapter
from .. import net

# --------------------------------------------------------------------- Shiller
SHILLER_URL = "http://www.econ.yale.edu/~shiller/data/ie_data.xls"
# column -> (code, title, unit); position is asserted against the header row
SHILLER_COLS = {
    1: ("P", "S&P composite price", "index"),
    2: ("D", "S&P composite dividends, annualised", "usd"),
    3: ("E", "S&P composite earnings, annualised", "usd"),
    4: ("CPI", "US consumer price index (Shiller splice)", "index"),
    6: ("GS10", "10-year government bond yield, Shiller splice", "pct"),
    7: ("REAL_PRICE", "S&P composite real price", "index"),
    8: ("REAL_DIVIDEND", "S&P composite real dividends", "usd"),
    9: ("REAL_TR_PRICE", "S&P composite real total-return price", "index"),
    10: ("REAL_EARNINGS", "S&P composite real earnings", "usd"),
    12: ("CAPE", "Cyclically adjusted P/E (CAPE, P/E10)", "ratio"),
    14: ("TR_CAPE", "Cyclically adjusted total-return P/E", "ratio"),
    16: ("EXCESS_CAPE_YIELD", "Excess CAPE yield", "ratio"),
    17: ("BOND_RETURN_MONTHLY", "Monthly total bond return (gross)", "ratio"),
    18: ("REAL_BOND_TR", "Real total bond return index", "index"),
    19: ("STOCK_REAL_RETURN_10Y", "10-year annualised stock real return", "ratio"),
    20: ("BOND_REAL_RETURN_10Y", "10-year annualised bond real return", "ratio"),
    21: ("EXCESS_REAL_RETURN_10Y", "Real 10-year excess annualised return", "ratio"),
}
SHILLER_HEADERS = {1: "P", 2: "D", 3: "E", 4: "CPI", 6: "Rate GS10", 7: "Price", 8: "Dividend", 9: "Price",
                   10: "Earnings", 12: "CAPE", 14: "TR CAPE", 16: "Yield", 17: "Returns", 18: "Returns"}


def shiller_month(x):
    """1871.01 -> 1871-01-01; 1871.1 -> 1871-10-01. None if it is not a year.month number."""
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return None
    y = int(x)
    m = int(round((x - y) * 100))
    if not (1800 < y < 2200 and 1 <= m <= 12):
        return None
    return _dt.date(y, m, 1)


def parse_shiller(rows):
    """Rows (lists) of the 'Data' sheet -> [Series]. Raises if the header moved."""
    hdr = next((i for i, r in enumerate(rows[:20]) if r and str(r[0]).strip() == "Date"), None)
    if hdr is None:
        raise net.NetError("Shiller sheet has no 'Date' header row in its first 20 rows")
    for c, want in SHILLER_HEADERS.items():
        have = str(rows[hdr][c]).strip() if len(rows[hdr]) > c else ""
        if have != want:
            raise net.NetError("Shiller column %d header is %r, expected %r" % (c, have, want))
    cols = {c: {} for c in SHILLER_COLS}
    for r in rows[hdr + 1:]:
        d = shiller_month(r[0]) if r else None
        if d is None:
            continue
        for c in SHILLER_COLS:
            v = r[c] if len(r) > c else None
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
                cols[c][d] = float(v)
    out = []
    for c, (code, title, unit) in SHILLER_COLS.items():
        if cols[c]:
            out.append(Series("SHILLER_" + code, cols[c], title="%s (Shiller, monthly from 1871)" % title,
                              unit=unit, freq="M", revising=True, revision_window_days=800))
    return out


def sheet_rows(data):
    try:
        import xlrd
    except ImportError:
        raise net.NetError("Shiller ie_data.xls is a legacy OLE2 .xls and needs `xlrd` in the venv "
                           "(the NY Fed GSCPI needs it too)")
    ws = xlrd.open_workbook(file_contents=data).sheet_by_name("Data")
    return [ws.row_values(r) for r in range(ws.nrows)]


@adapter("shiller")
def fetch_shiller(ctx):
    data, _ = ctx.cached_get(SHILLER_URL, timeout=180)
    if data is None:
        ctx.mark_unchanged("Shiller ie_data.xls answered 304 Not Modified")
        return
    series = parse_shiller(sheet_rows(data))
    if len(series) < 15 or max(len(s.obs) for s in series) < 1700:
        raise net.NetError("Shiller gave %d series, longest %d months; expected 17 and 1,800+"
                           % (len(series), max(len(s.obs) for s in series) if series else 0))
    for s in series:
        yield s


# ---------------------------------------------------------------- Fama-French
FF_BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
MISSING = (-99.99, -999.0, -999)


def _safe(name):
    return re.sub(r"[^A-Za-z0-9]+", "_", name.strip()).strip("_").upper()


def tables(text):
    """A French CSV -> [(title, [column names], {date: [values]})] for each table.

    A table starts at a header line beginning with a comma. Its title is the
    nearest preceding non-numeric line that is not itself a header (empty for
    the factor files, whose first table has none). Rows run until the first
    blank or non-data line. 6-digit dates are months, 8-digit are days, 4-digit
    are years (annual tables).
    """
    lines = text.splitlines()
    out = []
    i = 0
    while i < len(lines):
        if lines[i].startswith(","):
            cols = [c.strip() for c in lines[i].split(",")[1:]]
            title = ""
            j = i - 1
            while j >= 0 and not lines[j].strip():
                j -= 1
            if j >= 0 and not lines[j].startswith(",") and not re.match(r"\s*\d", lines[j]):
                title = lines[j].strip()
            rows = {}
            k = i + 1
            while k < len(lines) and re.match(r"\s*\d{4,8}\s*,", lines[k]):
                f = [x.strip() for x in lines[k].split(",")]
                rows[f[0]] = f[1:]
                k += 1
            out.append((title, cols, rows))
            i = k
        else:
            i += 1
    return out


def _date(tok):
    if len(tok) == 6:
        return _dt.date(int(tok[:4]), int(tok[4:]), 1)
    if len(tok) == 8:
        return _dt.date(int(tok[:4]), int(tok[4:6]), int(tok[6:]))
    return None          # annual tables: not taken


def to_series(table, prefix, title_stem, freq):
    """One parsed table -> [Series], one per column."""
    title, cols, rows = table
    out = []
    for k, col in enumerate(cols):
        obs = {}
        for tok, vals in rows.items():
            d = _date(tok)
            if d is None or k >= len(vals):
                continue
            try:
                v = float(vals[k])
            except ValueError:
                continue
            if v in MISSING:
                continue
            obs[d] = v
        if obs:
            out.append(Series("%s_%s" % (prefix, _safe(col)), obs,
                              title="%s: %s (percent per %s, Fama-French data library)" % (
                                  title_stem, col, "day" if freq == "D" else "month"),
                              unit="pct", freq=freq, revising=True, revision_window_days=800))
    return out


# file -> list of (table title substring or None for the first table, prefix, title stem, freq)
FRENCH_FILES = (
    ("F-F_Research_Data_Factors_CSV.zip", [(None, "FF3", "Fama-French 3 factors", "M")]),
    ("F-F_Research_Data_Factors_daily_CSV.zip", [(None, "FF3D", "Fama-French 3 factors, daily", "D")]),
    ("F-F_Research_Data_5_Factors_2x3_CSV.zip", [(None, "FF5", "Fama-French 5 factors (2x3)", "M")]),
    ("F-F_Momentum_Factor_CSV.zip", [(None, "FFMOM", "Momentum factor", "M")]),
    ("12_Industry_Portfolios_CSV.zip", [("Average Value Weighted Returns -- Monthly", "IND12_VW", "12 industry portfolios, value-weighted", "M"),
                                        ("Average Equal Weighted Returns -- Monthly", "IND12_EW", "12 industry portfolios, equal-weighted", "M")]),
    ("49_Industry_Portfolios_CSV.zip", [("Average Value Weighted Returns -- Monthly", "IND49_VW", "49 industry portfolios, value-weighted", "M"),
                                        ("Average Equal Weighted Returns -- Monthly", "IND49_EW", "49 industry portfolios, equal-weighted", "M")]),
    # daily, value-weighted (2026-12-04): the date room's "known later" industry layer (kaiju/ff49.py). French builds it
    # from CRSP about two months after the month ends, so on any day it was not yet known.
    ("49_Industry_Portfolios_daily_CSV.zip", [("Average Value Weighted Returns -- Daily", "IND49D_VW", "49 industry portfolios, value-weighted, daily", "D")]),
)


def parse_french(zbytes, wanted):
    """One zip -> [Series] for the wanted tables. Raises if a wanted table is missing."""
    zf = zipfile.ZipFile(io.BytesIO(zbytes))
    text = zf.read(zf.namelist()[0]).decode("latin-1")
    tabs = tables(text)
    out = []
    for want, prefix, stem, freq in wanted:
        if want is None:
            pick = tabs[0] if tabs else None
        else:
            pick = next((t for t in tabs if want.lower() in t[0].lower()), None)
        if not pick or not pick[2]:
            raise net.NetError("French file lacks the table %r (tables: %r)" % (want, [t[0] for t in tabs][:8]))
        got = to_series(pick, prefix, stem, freq)
        if not got:
            raise net.NetError("French table %r gave no series" % want)
        out.extend(got)
    return out


@adapter("french")
def fetch_french(ctx):
    got, unchanged = [], 0
    for fname, wanted in FRENCH_FILES:
        data, _ = ctx.cached_get(FF_BASE + fname, timeout=180)
        if data is None:
            unchanged += 1
            continue
        got.extend(parse_french(data, wanted))
    if not got:
        ctx.mark_unchanged("all %d French files answered 304 Not Modified" % unchanged)
        return
    for s in got:
        yield s
