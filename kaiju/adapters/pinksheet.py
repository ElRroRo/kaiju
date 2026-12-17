"""World Bank commodity prices, the "Pink Sheet": ~70 monthly prices from 1960.

CC BY 4.0 (World Bank summary terms of use, verified 2026-11-03), monthly from
1960M01. It overlaps the IMF's primary commodity prices but adds fertilisers
(DAP, TSP, urea, potassium chloride, phosphate rock), more coal and gas
benchmarks, and seven more decades of history for some series.

**The download link changes every month** (its document id carries the
release), so the adapter reads the current link from the commodity-markets
page each run and fails loudly if the page stops naming one.

Layout (verified 2026-11-03): sheet "Monthly Prices", names on row 5, units on
row 6, one row per month from row 7 ("1960M01"); missing values are an
ellipsis character. The sheet's "Updated on ..." line is kept in the title so a
stale download is visible.

Prices are monthly averages and are revised when the World Bank revises its
sources, so they are stored as revising.

Pure ASCII by project convention.
"""

import datetime as _dt
import io
import re

from . import Series, adapter
from .. import net

PAGE = "https://www.worldbank.org/en/research/commodity-markets"


def current_link(html):
    m = re.search(r'https?://[^"\']*CMO-Historical-Data-Monthly\.xlsx', html)
    if not m:
        raise net.NetError("World Bank commodity page no longer links CMO-Historical-Data-Monthly.xlsx")
    return m.group(0)


def code_for(name):
    return "PINK_" + re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:60]


def parse_workbook(data):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    if "Monthly Prices" not in wb.sheetnames:
        raise net.NetError("Pink Sheet lost its 'Monthly Prices' sheet: %r" % wb.sheetnames)
    rows = list(wb["Monthly Prices"].iter_rows(values_only=True))
    updated = next((str(r[0]) for r in rows[:6] if r and r[0] and str(r[0]).startswith("Updated")), "")
    names, units = rows[4], rows[5]
    if not names or not names[1] or "Crude" not in str(names[1]):
        raise net.NetError("Pink Sheet header moved: row 5 starts %r" % (names[:3] if names else None,))
    cols = {}
    for r in rows[6:]:
        if not r or not r[0]:
            continue
        m = re.fullmatch(r"(\d{4})M(\d{2})", str(r[0]).strip())
        if not m:
            continue
        d = _dt.date(int(m.group(1)), int(m.group(2)), 1)
        for j in range(1, len(r)):
            v = r[j]
            if isinstance(v, (int, float)):
                cols.setdefault(j, {})[d] = float(v)
    out = []
    for j, obs in sorted(cols.items()):
        name = str(names[j]).replace("*", "").strip()
        unit = str(units[j] or "").strip("() ")
        out.append(Series(code_for(name), obs, title="%s (World Bank Pink Sheet; %s)" % (name, updated),
                          unit=unit, freq="M", revising=True, revision_window_days=120))
    return out


@adapter("pinksheet")
def fetch(ctx):
    html, _ = net.get(PAGE)
    page = html.decode("utf-8", "replace") if isinstance(html, bytes) else html
    data, _ = net.get(current_link(page), timeout=300)
    series = parse_workbook(data)
    if len(series) < 40:
        raise net.NetError("Pink Sheet gave only %d series; expected about 70" % len(series))
    for s in series:
        yield s
