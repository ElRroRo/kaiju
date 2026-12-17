"""Baker, Bloom and Davis: policy uncertainty, and the categories under it.

The old ingest lived in `kaiju/sources.py` behind the `legacy.py` wrapper and
knew two workbooks. That wrapper's docstring says these were "wrapped rather
than rewritten" because a working ingest is not something to rewrite for
tidiness, and that reasoning is **amended here rather than overturned**: this
is not tidiness. The categorical and equity-volatility workbooks cannot be
reached through a wrapper that knows two files, and the `<PLACE>.<CONCEPT>`
code the rest of the graph needs cannot come out of a parser that yields
spreadsheet column headers. ECB, Treasury and DOL stay wrapped.

**The codes are structured, and that is load-bearing rather than tidy.** The
old ones were bare country names, and three separate parts of the store read a
code's shape: `anomaly._peer_group` and `relationships.candidate_pairs` both
skip a code with no dot, and `tools/link_series_to_nodes.py` places a series
by the ISO3 in front of it. Under the old names, all 25 series were outside
both yardsticks and seven of them - the American and British headline indices
among them - were attached to no country at all. See
`tools/rename_series.py`, which moved the existing ones in place.

Five workbooks, each in its own try. A publisher who reorganises one page must
not take the other four down with it, which is the pattern `adapters/shocks.py`
established for its five publishers.

Tier 1 by the registry's rubric - reputable non-official with a real
validation literature - CC BY 4.0, bulk-file exception approved 2026-08-16 and
extended to the categorical, EMV and daily trade files on 2026-09-06. Every
file is small: the largest is 283 KB and they move monthly.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io
import re
import unicodedata

from . import Series, adapter
from .. import net

BASE = "https://www.policyuncertainty.com/media/"
ALL_COUNTRY = BASE + "All_Country_Data.xlsx"
US_NEWS = BASE + "US_Policy_Uncertainty_Data.xlsx"
CATEGORICAL = BASE + "Categorical_EPU_Data.xlsx"
EMV = BASE + "EMV_Data.xlsx"
DAILY_TPU = "https://policyuncertainty.com/media/All_Daily_TPU_Data.csv"

# The all-country workbook's column headers, as the publisher writes them,
# mapped to a code. Two of the three Chinese columns are alternative
# measurements of the same country and keep their qualifier; the unqualified
# one is the headline.
COUNTRY_CODES = {
    "Australia": "AUS.EPU", "Brazil": "BRA.EPU", "Canada": "CAN.EPU",
    "Chile": "CHL.EPU", "China": "CHN.EPU", "France": "FRA.EPU",
    "Germany": "DEU.EPU", "Greece": "GRC.EPU", "India": "IND.EPU",
    "Ireland": "IRL.EPU", "Italy": "ITA.EPU", "Japan": "JPN.EPU",
    "Korea": "KOR.EPU", "Mexico": "MEX.EPU", "Pakistan": "PAK.EPU",
    "Russia": "RUS.EPU", "Spain": "ESP.EPU", "Singapore": "SGP.EPU",
    "UK": "GBR.EPU", "US": "USA.EPU",
    "SCMP China": "CHN.EPU_SCMP", "Mainland China": "CHN.EPU_MAINLAND",
    "GEPU_current": "GLB.GEPU_CURRENT", "GEPU_ppp": "GLB.GEPU_PPP",
}

TITLES = {
    "GLB.GEPU_CURRENT": "Global economic policy uncertainty, current-price "
                        "GDP weights",
    "GLB.GEPU_PPP": "Global economic policy uncertainty, PPP-adjusted GDP "
                    "weights",
    "CHN.EPU_SCMP": "Economic policy uncertainty, China, South China Morning "
                    "Post measure",
    "CHN.EPU_MAINLAND": "Economic policy uncertainty, China, mainland "
                        "newspaper measure",
}

# The categorical workbook, by the publisher's own column headings.
#
# Its first column is the news-based headline index, which the all-country
# workbook already publishes as `USA.EPU`. It is DELIBERATELY NOT INGESTED: two
# copies of one measurement would flag on the same day and read as
# corroboration, which is exactly the trap the contradiction family exists to
# name.
CATEGORIES = {
    "2. Monetary policy": ("USA.MPU", "Monetary policy uncertainty, US"),
    "Fiscal Policy (Taxes OR Spending)": (
        "USA.FPU", "Fiscal policy uncertainty, US"),
    "3. Taxes": ("USA.FPU_TAXES", "Tax policy uncertainty, US"),
    "4. Government spending": (
        "USA.FPU_SPENDING", "Government spending uncertainty, US"),
    "5. Health care": ("USA.HLTH", "Health care policy uncertainty, US"),
    "6. National security": (
        "USA.DEF", "National security policy uncertainty, US"),
    "7. Entitlement programs": (
        "USA.FPU_ENTITLEMENTS", "Entitlement programme uncertainty, US"),
    "8. Regulation": ("USA.REG", "Regulatory policy uncertainty, US"),
    "Financial Regulation": (
        "USA.REG_FINANCIAL", "Financial regulation uncertainty, US"),
    "9. Trade policy": ("USA.TPU", "Trade policy uncertainty, US"),
    "10. Sovereign debt, currency crises": (
        "USA.DEBT", "Sovereign debt and currency crisis uncertainty, US"),
}

SKIP_CATEGORY = "1. Economic Policy Uncertainty"

# The two EMV columns that are headline series rather than one driver of it.
EMV_HEADLINE = {
    "Overall EMV Tracker": ("USA.EMV", "Equity market volatility tracker, US"),
    "Policy-Related EMV Tracker": (
        "USA.EMV_POLICY", "Equity market volatility tracker, US, "
                          "policy-related"),
}


def _ascii(text):
    return unicodedata.normalize("NFKD", str(text or "")).encode(
        "ascii", "ignore").decode("ascii").strip()


def emv_slug(header):
    """`USA.EMV_<SLUG>` from the publisher's own column heading.

    Derived mechanically rather than hand-mapped, because there are 45 of them
    and a hand table would drift the first time one is renamed. The heading is
    stripped of the words every column shares, then uppercased.
    """
    text = _ascii(header)
    text = re.sub(r"\s*EMV\s*(Tracker|Index|Indicator)\s*$", "", text,
                  flags=re.I)
    text = re.sub(r"^Macro\s*[-]*\s*", "", text, flags=re.I)
    slug = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper()
    return "USA.EMV_" + slug if slug else None


def _month(year, month):
    try:
        y, m = int(float(year)), int(float(month))
    except (TypeError, ValueError):
        return None
    if not (1900 <= y <= 2100 and 1 <= m <= 12):
        return None
    return _dt.date(y, m, 1)


def _sheet(raw, sheet=None):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True,
                                data_only=True)
    try:
        ws = wb[sheet] if sheet else wb[wb.sheetnames[0]]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()


def _wide(raw, sheet=None):
    """`{column header: {date: value}}` from a Year/Month-led workbook.

    Never relies on row order: the all-country file ships oldest-first and the
    US one newest-first, and a parser that assumed either would silently drop
    half of one of them.
    """
    rows = _sheet(raw, sheet)
    if not rows:
        raise net.NetError("workbook was empty")
    head = [_ascii(c) for c in rows[0]]
    if len(head) < 3 or head[0].lower() != "year" or head[1].lower() != "month":
        raise net.NetError("expected Year/Month first, got %r" % head[:4])
    out = {}
    for r in rows[1:]:
        if len(r) < 3:
            continue
        d = _month(r[0], r[1])
        if d is None:
            continue
        for i in range(2, min(len(head), len(r))):
            name, v = head[i], r[i]
            if not name or v is None or v == "":
                continue
            try:
                out.setdefault(name, {})[d] = float(v)
            except (TypeError, ValueError):
                continue
    if not out:
        raise net.NetError("parsed zero observations")
    return out


def fetch_headline(ctx):
    body, _meta = ctx.cached_get(ALL_COUNTRY, timeout=300)
    if body is None:
        return []
    out = []
    for header, obs in sorted(_wide(body).items()):
        code = COUNTRY_CODES.get(header)
        if not code:
            # A new country appearing upstream is a finding, not a series to
            # invent an ISO3 for. It is reported and skipped.
            ctx.note("epu", "unmapped all-country column %r - add it to "
                            "COUNTRY_CODES" % header)
            continue
        title = TITLES.get(code) or ("Economic policy uncertainty, %s"
                                     % header)
        out.append(Series(code, obs, title=title, unit="index", freq="M"))
    return out


def fetch_us_news(ctx):
    body, _meta = ctx.cached_get(US_NEWS, timeout=300)
    if body is None:
        return []
    rows = _sheet(body, sheet="Main News Index")
    if not rows:
        raise net.NetError("US workbook: 'Main News Index' sheet was empty")
    head = [_ascii(c) for c in rows[0]]
    if len(head) < 3 or head[0].lower() != "year" or head[1].lower() != "month":
        raise net.NetError("US workbook: expected Year/Month first, got %r"
                           % head[:4])
    obs = {}
    for r in rows[1:]:
        if len(r) < 3:
            continue
        d = _month(r[0], r[1])
        if d is None:
            continue
        try:
            obs[d] = float(r[2])
        except (TypeError, ValueError):
            continue
    if not obs:
        raise net.NetError("US workbook parsed zero observations")
    return [Series("USA.EPU_NEWS", obs,
                   title="Economic policy uncertainty, US, news-based",
                   unit="index", freq="M")]


def fetch_categorical(ctx):
    body, _meta = ctx.cached_get(CATEGORICAL, timeout=300)
    if body is None:
        return []
    wide = _wide(body)
    out = []
    for header, obs in sorted(wide.items()):
        if header == SKIP_CATEGORY:
            continue
        known = CATEGORIES.get(header)
        if not known:
            ctx.note("epu", "unmapped categorical column %r" % header)
            continue
        code, title = known
        out.append(Series(code, obs, title=title, unit="index", freq="M"))
    if not out:
        raise net.NetError("categorical workbook matched no known column")
    return out


def fetch_emv(ctx):
    body, _meta = ctx.cached_get(EMV, timeout=300)
    if body is None:
        return []
    out, seen = [], set()
    for header, obs in sorted(_wide(body).items()):
        known = EMV_HEADLINE.get(_ascii(header))
        if known:
            code, title = known
        else:
            code = emv_slug(header)
            title = "Equity market volatility tracker, US, %s" % _ascii(header)
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(Series(code, obs, title=title, unit="index", freq="M"))
    if not out:
        raise net.NetError("EMV workbook parsed no trackers")
    return out


def fetch_daily_tpu(ctx):
    """The only DAILY series this publisher has, and the reason to take it.

    Everything else here is monthly, which means a trade-policy shock is
    visible about three weeks after it happens. This one is visible the next
    morning.
    """
    body, _meta = ctx.cached_get(DAILY_TPU, timeout=300)
    if body is None:
        return []
    text = body.decode("utf-8", "replace")
    reader = csv.DictReader(io.StringIO(text))
    want = ("day", "month", "year", "daily_tpu_index")
    if not reader.fieldnames or [f.strip() for f in reader.fieldnames] != list(want):
        raise net.NetError("daily TPU: expected %r, got %r"
                           % (want, reader.fieldnames))
    obs = {}
    for row in reader:
        try:
            d = _dt.date(int(row["year"]), int(row["month"]), int(row["day"]))
            obs[d] = float(row["daily_tpu_index"])
        except (TypeError, ValueError):
            continue
    if not obs:
        raise net.NetError("daily TPU parsed zero observations")
    return [Series("USA.TPU_DAILY", obs,
                   title="Trade policy uncertainty, US, daily",
                   unit="index", freq="D")]


PARTS = (
    ("all-country headline", fetch_headline),
    ("US news-based", fetch_us_news),
    ("categorical", fetch_categorical),
    ("equity market volatility", fetch_emv),
    ("daily trade policy", fetch_daily_tpu),
)


@adapter("epu")
def fetch(ctx):
    """Five workbooks, each isolated.

    An uncaught exception anywhere in an adapter kills that source's whole
    night, so a page the publisher reorganised must not cost the other four.
    Only a run in which EVERY part failed is a failure.
    """
    failures, got = [], 0
    for name, part in PARTS:
        try:
            for series in part(ctx):
                got += 1
                yield series
        except Exception as exc:                              # noqa: BLE001
            failures.append("%s: %s: %s" % (name, type(exc).__name__, exc))
    for text in failures:
        ctx.note("epu", text)
    if not got:
        if failures:
            raise net.NetError("every EPU workbook failed: %s"
                               % "; ".join(failures))
        ctx.mark_unchanged("EPU answered 304: no workbook has moved")
