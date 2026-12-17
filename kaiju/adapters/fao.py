"""FAO Food Price Index and its five sub-indices, monthly from 1990.

CC BY 4.0 (FAO database terms of use, verified 2026-11-04: "all datasets
disseminated through FAO corporate statistical databases ... are licensed under
the Creative Commons Attribution-4.0 International licence"). 2014-2016 = 100.

The index is a trade-weighted average of cereals, vegetable oils, dairy, meat
and sugar export prices. FAO publishes it on the first Friday of the month for
the month before, and revises recent months, so the series are stored as
revising.

Two files:

- the dated workbook `ffpi-data-YYYY-MM.xlsx` (name changes every month, so the
  link is read from the index page each run and the adapter fails loudly if the
  page stops naming one): sheets `Indices_Monthly` (nominal) and
  `Indices_Monthly_Real` (deflated), six columns each: Food Price Index, Meat,
  Dairy, Cereals, Oils, Sugar. The unrounded values are used, not the one-decimal
  CSV.
- the stable `food_price_index_nominal_real.xlsx`: annual headline nominal and
  real index back to **1961**, kept as two annual series because it reaches
  29 years further back than the monthly file.

Monthly dates are the first of the month (Kaiju's convention); the last row of
the monthly sheets after the latest month is empty and is skipped. The "Annual"
sheet of the monthly workbook is not used (it is derivable).

Pure ASCII by project convention.
"""

import datetime as _dt
import io
import re

from . import Series, adapter
from .. import net

PAGE = "https://www.fao.org/worldfoodsituation/foodpricesindex/en/"
ANNUAL_URL = ("https://www.fao.org/media/docs/worldfoodsituationlibraries/wfs-library/"
              "food_price_index_nominal_real.xlsx")
NAMES = ("Food Price Index", "Meat", "Dairy", "Cereals", "Oils", "Sugar")
CODES = ("FFPI", "FFPI_MEAT", "FFPI_DAIRY", "FFPI_CEREALS", "FFPI_OILS", "FFPI_SUGAR")


def current_link(html):
    m = re.search(r'https://www\.fao\.org/media/docs/worldfoodsituationlibraries/wfs-library/ffpi-data-\d{4}-\d{2}\.xlsx', html)
    if not m:
        raise net.NetError("FAO food price index page no longer links ffpi-data-YYYY-MM.xlsx")
    return m.group(0)


def _wb(data):
    import warnings
    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def _norm(x):
    x = str(x).strip()
    return x if x == "Food Price Index" else x.replace(" Price Index", "")


def _monthly(rows, date_col, first_val_col, real):
    """Rows of one monthly sheet -> {code: {date: value}} for the six indices."""
    out = {c: {} for c in CODES}
    for r in rows:
        if not r or len(r) <= first_val_col + 5:
            continue
        d = r[date_col]
        if not isinstance(d, (_dt.datetime, _dt.date)):
            continue
        for k, code in enumerate(CODES):
            v = _num(r[first_val_col + k])
            if v is not None:
                out[code][_dt.date(d.year, d.month, 1)] = v
    return out


def parse_monthly(data):
    """The dated workbook -> [Series] (six nominal + six real)."""
    wb = _wb(data)
    for need in ("Indices_Monthly", "Indices_Monthly_Real"):
        if need not in wb.sheetnames:
            raise net.NetError("FAO workbook lost its %r sheet: %r" % (need, wb.sheetnames))
    nom_rows = list(wb["Indices_Monthly"].iter_rows(values_only=True))
    real_rows = list(wb["Indices_Monthly_Real"].iter_rows(values_only=True))
    hn = next((r for r in nom_rows[:6] if r and r[0] == "Date"), None)
    hr = next((r for r in real_rows[:6] if r and r[1] == "Month"), None)
    if not hn or tuple(_norm(x) for x in hn[1:7]) != NAMES:
        raise net.NetError("FAO nominal sheet header moved: %r" % (hn,))
    if not hr or tuple(_norm(x) for x in hr[2:8]) != NAMES:
        raise net.NetError("FAO real sheet header moved: %r" % (hr,))
    out = []
    for real, rows, dcol, vcol in ((False, nom_rows, 0, 1), (True, real_rows, 1, 2)):
        for code, obs in _monthly(rows, dcol, vcol, real).items():
            name = NAMES[CODES.index(code)]
            out.append(Series(code + ("_REAL" if real else ""), obs,
                              title="FAO %s%s, 2014-2016=100" % (
                                  "Food Price Index" if code == "FFPI" else name + " price index",
                                  " (real, deflated)" if real else ""),
                              unit="index", freq="M", revising=True, revision_window_days=120))
    return out


def parse_annual(data):
    """food_price_index_nominal_real.xlsx -> annual nominal and real headline index from 1961."""
    wb = _wb(data)
    if "FFPI_Historical" not in wb.sheetnames:
        raise net.NetError("FAO annual workbook lost 'FFPI_Historical': %r" % wb.sheetnames)
    rows = list(wb["FFPI_Historical"].iter_rows(values_only=True))
    head = next((r for r in rows[:6] if r and r[0] == "Month"), None)
    if not head or head[1] != "Nominal" or head[2] != "Real":
        raise net.NetError("FAO annual sheet header moved: %r" % (head,))
    nom, real = {}, {}
    for r in rows:
        if not r or not isinstance(r[0], (int, float)) or isinstance(r[0], bool):
            continue
        y = int(r[0])
        if not 1900 < y < 2100:
            continue
        if _num(r[1]) is not None:
            nom[_dt.date(y, 1, 1)] = _num(r[1])
        if _num(r[2]) is not None:
            real[_dt.date(y, 1, 1)] = _num(r[2])
    return [Series("FFPI_ANNUAL", nom, title="FAO Food Price Index, annual average, from 1961, 2014-2016=100",
                   unit="index", freq="A", revising=True, revision_window_days=400),
            Series("FFPI_ANNUAL_REAL", real,
                   title="FAO Food Price Index, annual average, real (deflated), from 1961, 2014-2016=100",
                   unit="index", freq="A", revising=True, revision_window_days=400)]


@adapter("fao")
def fetch(ctx):
    html, _ = net.get(PAGE)
    page = html.decode("utf-8", "replace") if isinstance(html, bytes) else html
    data, _ = net.get(current_link(page), timeout=120)
    series = parse_monthly(data)
    if len(series) != 12 or min(len(s.obs) for s in series) < 400:
        raise net.NetError("FAO monthly workbook gave %d series (expected 12, 440+ months each)" % len(series))
    adata, _ = net.get(ANNUAL_URL, timeout=120)
    annual = parse_annual(adata)
    if min(len(s.obs) for s in annual) < 60:
        raise net.NetError("FAO annual workbook gave fewer than 60 years")
    for s in series + annual:
        yield s
