"""EEX primary-market auctions of EU emission allowances (EUA): clearing price, volume and cover ratio (batch tier-b). Tier B.

**Terms (tier B).** https://www.eex.com/en/disclaimer (read 2026-11-05), "Website and content copyright":
"Neither this website nor the contents made available therein ... may be copied, reprinted, published,
transmitted, transferred, disseminated or distributed in any manner without the prior written approval of
EEX AG. However, the preparation of a single copy for exclusive personal, non-commercial use by downloading
onto an individual personal computer (including permanent or temporary saving on said PC ...) ... [is]
expressly permitted ... Any commercial use shall only be permitted with the express written approval of EEX
AG." The files themselves are public downloads (no login) at `https://public.eex-group.com/eex/eua-auction-report/`
(the "EU ETS auctions" page links the same folder); robots.txt for eex.com disallows nothing. Kaiju sells no data;
a user's own use is theirs to judge (Setup names the terms).

**Source.** One workbook per year, `emission-spot-primary-market-auction-report-<YYYY>-data.xls` (2017-2019)
or `.xlsx` (2020 onward), measured 2026-11-05: 2017 to 2026, the 2026 file last modified 2026-11-05 11:02.
The folder starts at 2017; the auctions run since 2012, so the 2008-09 and 2011-08 acceptance episodes are not
covered (stated, not worked around). One row per auction: date, time (local), contract (`T3PA` = EUA, `EAA3` =
aviation allowances, skipped), `Zone` (`EU` for the common platform, `DE` and `PL` for the German and Polish
national auctions, `XI` for Northern Ireland), price, volume, cover ratio, number of bidders... The xls layout
(2017-2019) has no `Status` column; from 2020 a row with a status other than `successful` is skipped.

**Series (zone EU, DE, PL; contract T3PA):**

    EEX_EUA_<ZONE>_PRICE     auction clearing price, EUR per tCO2
    EEX_EUA_<ZONE>_VOLUME    auction volume, tCO2
    EEX_EUA_<ZONE>_COVER     cover ratio (bids / volume)
    EEX_EUA_<ZONE>_BIDDERS   total number of bidders

The observation date is the auction date (the result is public within minutes: the 2026-11-05 11:02 file
update carries the 11:00 auction). Parsing needs xlrd for .xls and openpyxl for .xlsx (both in the house venv).

Pure ASCII by project convention.
"""

import datetime as _dt
import io

from . import Series, adapter
from .. import net

BASE = "https://public.eex-group.com/eex/eua-auction-report/emission-spot-primary-market-auction-report-%d-data.%s"
FIRST_YEAR = 2017
ZONES = ("EU", "DE", "PL")
CONTRACT = "T3PA"
COLUMNS = {"PRICE": "Auction Price €/tCO2", "VOLUME": "Auction Volume tCO2", "COVER": "Cover Ratio",
           "BIDDERS": "Total Number of Bidders"}


def ext_for(year):
    return "xls" if year <= 2019 else "xlsx"


def _rows(data, ext):
    if ext == "xls":
        import xlrd
        book = xlrd.open_workbook(file_contents=data)
        sh = book.sheet_by_index(0)
        out = []
        for i in range(sh.nrows):
            row = []
            for c in range(sh.ncols):
                cell = sh.cell(i, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                else:
                    row.append(cell.value)
            out.append(row)
        return out, book.datemode
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
    return [list(r) for r in ws.iter_rows(values_only=True)], None


def _date(v, datemode):
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    if isinstance(v, (int, float)) and datemode is not None:
        import xlrd
        return xlrd.xldate_as_datetime(v, datemode).date()
    return None


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    return None


def parse(data, ext):
    """A yearly workbook -> {series code: {date: value}}. Raises on a missing header or no EUA auction row."""
    rows, datemode = _rows(data, ext)
    hdr = None
    for i, r in enumerate(rows):
        if "Date" in [str(c).strip() for c in r]:
            hdr = i
            break
    if hdr is None:
        raise net.NetError("EEX auction workbook has no 'Date' header row (layout changed?)")
    h = [str(c).strip().replace("\n", " ") for c in rows[hdr]]
    for need in ("Date", "Contract", COLUMNS["PRICE"], COLUMNS["VOLUME"]):
        if need not in h:
            raise net.NetError("EEX auction workbook lacks column %r: %r" % (need, h[:12]))
    out, n = {}, 0
    for r in rows[hdr + 1:]:
        d = dict(zip(h, r))
        day = _date(d.get("Date"), datemode)
        if day is None or str(d.get("Contract", "")).strip() != CONTRACT:
            continue
        if "Status" in d and str(d["Status"]).strip().lower() != "successful":
            continue
        zone = str(d.get("Zone") or d.get("Country") or "").strip()
        if zone not in ZONES:
            continue
        price = _num(d.get(COLUMNS["PRICE"]))
        if price is None:
            continue
        n += 1
        for key, col in COLUMNS.items():
            v = _num(d.get(col))
            if v is not None:
                out.setdefault("EEX_EUA_%s_%s" % (zone, key), {})[day] = v
    if not n:
        raise net.NetError("EEX auction workbook has no successful %s auction in zones %s" % (CONTRACT, ZONES))
    return out


_TITLE = {"PRICE": "clearing price (EUR per tCO2)", "VOLUME": "volume (tCO2)", "COVER": "cover ratio",
          "BIDDERS": "number of bidders"}
_UNIT = {"PRICE": "eur_per_tco2", "VOLUME": "tco2", "COVER": "ratio", "BIDDERS": "count"}


@adapter("eex")
def fetch(ctx):
    today = _dt.datetime.now(_dt.timezone.utc).date()
    years = range(FIRST_YEAR, today.year + 1) if ctx.backfill else sorted({today.year, (today - _dt.timedelta(days=45)).year})
    merged = {}
    for y in years:
        body, _ = net.get(BASE % (y, ext_for(y)))
        for code, obs in parse(body, ext_for(y)).items():
            merged.setdefault(code, {}).update(obs)
    for code in sorted(merged):
        _, _, zone, key = code.split("_")
        yield Series(code, merged[code], title="EEX primary auction of EU allowances, zone %s: %s" % (zone, _TITLE[key]),
                     unit=_UNIT[key], freq="D")
