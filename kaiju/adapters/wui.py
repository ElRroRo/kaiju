"""The World Uncertainty Index: the ~150 economies nobody else measures.

Ahir, Bloom and Furceri, built by counting the word "uncertainty" and its
variants in the Economist Intelligence Unit's country reports. That method is
the point. Baker-Bloom-Davis needs a national newspaper archive with a stable
digital index, which about twenty countries have, so the `epu` source stops at
the rich world plus a handful. This one uses one publisher writing to one
template about everybody, so **it reaches economies that have no uncertainty
measure of any kind otherwise** - which is the founding premise of the store,
that the thing which moves the book may be somewhere nobody had reason to
watch.

Three workbooks, ~790 series:

    WUI_Data.xlsx      quarterly, from the 1950s. WUI for 143 countries,
                       WTUI for 143, and the global and regional aggregates
    WUI_M_dataset      MONTHLY, 71 countries since 2008: WUI, WTUI, WPUI
    WPUI_Data.xlsx     quarterly pandemic and fiscal uncertainty, 143 each

**The URL rots by design and must never be hardcoded.** Every file sits under
`/wp-content/uploads/<year>/<month>/`, and the monthly dataset carries its
release in the filename as well. A remembered URL keeps working until it
quietly does not, which is how a source dies without anyone noticing. The
adapter reads the data page and takes the link it finds there, and if the page
no longer offers one it says the page changed rather than reporting a network
problem - "assert, do not assume" applied to a link instead of a payload.

**Only the indices are taken.** Each workbook also ships the raw material -
counts of the word, counts of all words, counts of pages - and the three-
quarter moving average of an index already taken. A count is not an index, and
a smoothed copy of a series is the same measurement twice, which is what the
contradiction family exists to catch. Which tab is which comes from the
publisher's own `T0` description sheet, quoted in TABS below rather than
guessed from a column count.

**The spillover workbook is deliberately not here.** `WUSI_Data.xlsx` is eight
tabs of 142 countries each - how much of one economy's uncertainty is
attributable to each of the G7 and China. That is 1,136 bilateral numbers, and
they are EDGES between two economies rather than a series about one. Forcing
them into country series would put a directed pair in a shape that cannot
express it. Recorded as not-yet-modelled rather than skipped quietly.

Licence: **not stated anywhere on the site**, checked 2026-09-06 - no terms
page, no Creative Commons mark, no citation block. Registered `unstated`, so
a design decision labels it and warns at export rather than blocking it.

Pure ASCII by project convention.
"""

import datetime as _dt
import io
import re
import unicodedata

from . import Series, adapter
from .. import net

DATA_PAGE = "https://worlduncertaintyindex.com/data/"

# `(filename fragment, tab, concept, freq, what it is)` - the tab letters come
# from each workbook's own T0 description sheet, not from guessing at shapes.
TABS = (
    ("WUI_Data", "T1", "WUI", "Q",
     "World Uncertainty Index, global and regional aggregates"),
    ("WUI_Data", "T2", "WUI", "Q",
     "World Uncertainty Index, 143 countries from the 1950s"),
    ("WUI_Data", "T8", "WTUI", "Q",
     "World Trade Uncertainty Index, 143 countries"),
    ("WPUI_Data", "T1", "WPUI", "Q",
     "World Pandemic Uncertainty Index"),
    ("WPUI_Data", "T4", "WFUI", "Q",
     "World Fiscal Uncertainty Index"),
    ("WUI_M_dataset", "T1", "WUI_M", "M",
     "World Uncertainty Index, monthly, 71 countries since 2008"),
    ("WUI_M_dataset", "T6", "WTUI_M", "M",
     "World Trade Uncertainty Index, monthly"),
    ("WUI_M_dataset", "T7", "WPUI_M", "M",
     "World Policy Uncertainty Index, monthly"),
)

# The global and regional rows of `WUI_Data` tab T1, by the publisher's own
# column headings. `GLB` is the world and `GRP_*` an income group or region;
# `tools/link_series_to_nodes.py` treats both as deliberately unplaced rather
# than as a country it failed to find.
AGGREGATES = {
    "Global (GDP weighted average)": ("GLB.WUI", "world, GDP-weighted"),
    "Global (simple average)": ("GLB.WUI_SIMPLE", "world, simple average"),
    "Advanced economies": ("GRP_ADV.WUI", "advanced economies"),
    "Emerging economies": ("GRP_EME.WUI", "emerging economies"),
    "Low-income economies": ("GRP_LIC.WUI", "low-income economies"),
    "Africa": ("GRP_AFR.WUI", "Africa"),
    "Asia and the Pacific": ("GRP_APD.WUI", "Asia and the Pacific"),
    "Europe": ("GRP_EUR.WUI", "Europe"),
    "Middle East and Central Asia": ("GRP_MCD.WUI",
                                     "Middle East and Central Asia"),
    "Western Hemisphere": ("GRP_WHD.WUI", "Western Hemisphere"),
}

ISO3 = re.compile(r"^[A-Z]{3}$")
QUARTER = re.compile(r"^(\d{4})q([1-4])$", re.I)


def _ascii(text):
    return unicodedata.normalize("NFKD", str(text or "")).encode(
        "ascii", "ignore").decode("ascii").strip()


def _period(cell):
    """A date from either calendar this publisher writes.

    The quarterly files say `1952q1` and the monthly one ships a real
    datetime. A quarter is dated at its first month, which is what the rest of
    the store does with a quarterly print.
    """
    if isinstance(cell, _dt.datetime):
        return cell.date().replace(day=1)
    if isinstance(cell, _dt.date):
        return cell.replace(day=1)
    m = QUARTER.match(_ascii(cell))
    if not m:
        return None
    year, q = int(m.group(1)), int(m.group(2))
    if not 1900 <= year <= 2100:
        return None
    return _dt.date(year, (q - 1) * 3 + 1, 1)


def links(body):
    """Every `.xlsx` the data page offers, newest release first as it lists."""
    text = body.decode("utf-8", "replace")
    return re.findall(r'href="(https?://[^"]+\.xlsx)"', text)


def find(urls, fragment):
    for url in urls:
        if fragment in url.rsplit("/", 1)[-1]:
            return url
    return None


def _tab(raw, tab):
    """`(header, rows)` for one sheet, with the header row found rather than
    assumed: these workbooks lead several sheets with a blank spacer row."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True,
                                data_only=True)
    try:
        if tab not in wb.sheetnames:
            raise net.NetError("tab %r is gone; the workbook now has %r"
                               % (tab, wb.sheetnames))
        rows = [list(r) for r in wb[tab].iter_rows(values_only=True)]
    finally:
        wb.close()
    for i, row in enumerate(rows):
        head = [_ascii(c) for c in row]
        if head and head[0].lower() in ("year", "date"):
            return head, rows[i + 1:]
    raise net.NetError("tab %r has no year/date column" % tab)


def series_from(raw, tab, concept, freq, note):
    """One `Series` per ISO3 column, plus the aggregates where they exist."""
    head, rows = _tab(raw, tab)
    obs = {}
    for row in rows:
        when = _period(row[0] if row else None)
        if when is None:
            continue
        for i in range(1, min(len(head), len(row))):
            name, value = head[i], row[i]
            if not name or value is None or value == "":
                continue
            try:
                obs.setdefault(name, {})[when] = float(value)
            except (TypeError, ValueError):
                continue
    out = []
    for name, points in sorted(obs.items()):
        if ISO3.match(name):
            code = "%s.%s" % (name, concept)
            title = "%s, %s" % (note.split(",")[0], name)
        elif name in AGGREGATES and concept == "WUI":
            code, where = AGGREGATES[name]
            title = "%s, %s" % (note.split(",")[0], where)
        else:
            # A column that is neither a country nor a known aggregate is the
            # workbook's own commentary - a total count, a shading flag. Not
            # a series, and not guessed at.
            continue
        if len(points) < 4:
            continue
        out.append(Series(code, points, title=title, unit="index", freq=freq))
    return out


def _fetch_workbook(ctx, urls, fragment):
    url = find(urls, fragment)
    if not url:
        raise net.NetError(
            "the data page no longer links a file matching %r. The page "
            "structure changed - this is not a network failure and must not "
            "be read as one." % fragment)
    return ctx.cached_get(url, timeout=600)


@adapter("wui")
def fetch(ctx):
    """Read the page, then each workbook, each in its own try."""
    # The PAGE is fetched unconditionally, on purpose. `ctx.cached_get` would
    # 304 it once nothing new had been posted - and a workbook republished at
    # the same URL would then never be looked at again, because the only route
    # to it is a link on this page. 68 KB a night is the price of not going
    # quietly stale.
    body, _meta = net.get(DATA_PAGE, timeout=300)
    if not body:
        raise net.NetError("the WUI data page returned nothing at all")
    urls = links(body)
    if not urls:
        raise net.NetError("the WUI data page offered no .xlsx link at all")

    cache, failures, got = {}, [], 0
    for fragment, tab, concept, freq, note in TABS:
        try:
            if fragment not in cache:
                cache[fragment] = _fetch_workbook(ctx, urls, fragment)
            raw, _m = cache[fragment]
            if raw is None:                       # 304, nothing to re-read
                continue
            for series in series_from(raw, tab, concept, freq, note):
                got += 1
                yield series
        except Exception as exc:                                  # noqa: BLE001
            failures.append("%s/%s: %s: %s"
                            % (fragment, tab, type(exc).__name__, exc))
    for text in failures:
        ctx.note("wui", text)
    if not got:
        if failures:
            raise net.NetError("every WUI tab failed: %s" % "; ".join(failures))
        ctx.mark_unchanged("WUI answered 304: no workbook has moved")
