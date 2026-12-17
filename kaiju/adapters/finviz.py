"""Finviz through finvizfinance: the day's 144 industries, 11 sectors and 60 futures, read once after the US close.

**Tier C** (owner, 2026-12-04: "not just the api but the python library ... finvizfinance"; "allow whatever is
needed"). Finviz's paid API is Elite-only and out (Kaiju never pays). finvizfinance (MIT, 1.7.1) reads the free pages.
This adapter reads only paths Finviz's robots.txt leaves open (/groups, /futures), seven requests a night, three
seconds apart. Finviz licenses its data for personal use, which is the owner's build; a new install has it off.

**What it stores.** Each night, as the US close left it (ref_date = that trading day in New York):
- per industry (144) and sector (11): Change (percent per day), Rel Volume, Market Cap, Dividend, Float Short,
  Recom, Stocks, P/E, Fwd P/E, PEG, P/S, P/B, P/FCF;
- per futures contract (60): its last price (yields in percent), Finviz's front-month quote.
Finviz keeps no history for groups: Kaiju's own nightly snapshots are the history, so the industries are a plain
snapshot in the date room until 120 trading days have built up (moves.finviz_moves).

**When it reads.** Only between 16:15 and 23:59 New York time on a US trading day: earlier, Change is intraday; after
midnight, the page starts on the next session. Any other time it stores nothing and says so (its own timer runs at
17:30 New York). Pure ASCII by project convention.
"""
import datetime as _dt
import re
import time

from . import MissingKey, Series, adapter

PAUSE = 3.0
FIELDS = {          # Finviz column -> (field code, unit, scale, title words)
    "Change %": ("CHG", "pct", 100.0, "change, percent per day"),
    "Rel Volume": ("RELVOL", "ratio", 1.0, "relative volume (the day's volume over its average)"),
    "Market Cap": ("MCAP", "USD", 1.0, "market capitalisation, USD"),
    "Dividend": ("DIV", "pct", 100.0, "dividend yield, percent"),
    "Float Short": ("SHORT", "pct", 100.0, "short interest, percent of float"),
    "Recom": ("RECOM", "score", 1.0, "analyst recommendation (1 buy to 5 sell)"),
    "Stocks": ("N", "count", 1.0, "number of stocks"),
    "P/E": ("PE", "x", 1.0, "price to earnings"),
    "Fwd P/E": ("FPE", "x", 1.0, "forward price to earnings"),
    "PEG": ("PEG", "x", 1.0, "price/earnings to growth"),
    "P/S": ("PS", "x", 1.0, "price to sales"),
    "P/B": ("PB", "x", 1.0, "price to book"),
    "P/FCF": ("PFCF", "x", 1.0, "price to free cash flow"),
}
VIEWS = (("performance", "Performance"), ("overview", "Overview"), ("valuation", "Valuation"))
GROUPS = (("Industry", "IND", "Finviz industry"), ("Sector", "SEC", "Finviz sector"))


def safe(name):
    return re.sub(r"[^A-Za-z0-9]+", "_", str(name).strip()).strip("_").upper()


def code(group, name, field):
    """Store code, e.g. FV_IND_SEMICONDUCTORS_CHG."""
    return "FV_%s_%s_%s" % (group, safe(name), field)


def session_day(now=None):
    """The New York trading day whose close the pages show now, or None outside 16:15-23:59 on a trading day."""
    from zoneinfo import ZoneInfo
    from .. import bursts
    ny = (now or _dt.datetime.now(_dt.timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    if not bursts.is_trading_day(ny.date()) or (ny.hour, ny.minute) < (16, 15):
        return None
    return ny.date()


def _num(v):
    """A Finviz cell as a float, or None (the library leaves some columns as strings like '3.41%')."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v else None
    s = str(v).strip().replace(",", "")
    if not s or s in ("-", "nan"):
        return None
    pct = s.endswith("%")
    try:
        x = float(s.rstrip("%"))
    except ValueError:
        return None
    return x / 100.0 if pct else x


def group_series(frames, day):
    """{(group code, view): DataFrame} -> [Series], one per (group member, field)."""
    out = {}
    for (gcode, gname), df in frames.items():
        stem = dict((g[1], g[2]) for g in GROUPS)[gcode]
        for row in df.to_dict("records"):
            name = row.get("Name")
            if not name:
                continue
            for col, (fcode, unit, scale, words) in FIELDS.items():
                if col not in row:
                    continue
                x = _num(row[col])
                if x is None:
                    continue
                c = code(gcode, name, fcode)
                out[c] = Series(c, {day: round(x * scale, 8)}, title="%s (%s): %s" % (name, stem, words), unit=unit,
                                freq="D", revising=False)
    return list(out.values())


def future_series(df, day):
    out = []
    for row in df.to_dict("records"):
        t, label, x = row.get("ticker"), row.get("label"), _num(row.get("last"))
        if not t or x is None:
            continue
        yld = "yield" in str(label).lower()
        out.append(Series("FV_FUT_" + safe(t), {day: x}, title="%s futures, last (Finviz, %s)" % (label, t),
                          unit="percent" if yld else "price", freq="D", revising=False))
    return out


@adapter("finviz")
def fetch(ctx):
    try:
        from finvizfinance.future import Future
        from finvizfinance.group import overview, performance, valuation
    except ImportError:
        raise MissingKey("finvizfinance is not installed: pip install finvizfinance (and switch the 'finviz' source on)")
    day = session_day()
    if day is None:
        ctx.mark_unchanged("Finviz is read between 16:15 and 23:59 New York time on a trading day; not now")
        return
    views = {"performance": performance.Performance, "overview": overview.Overview, "valuation": valuation.Valuation}
    frames, first = {}, True
    for gname, gcode, _stem in GROUPS:
        for key, _label in VIEWS:
            if not first:
                time.sleep(PAUSE)
            first = False
            df = views[key]().screener_view(group=gname)
            if df is None or df.empty:
                raise RuntimeError("Finviz %s %s view came back empty" % (gname, key))
            frames[(gcode, key)] = df
    merged = {}
    for (gcode, _key), df in frames.items():
        merged.setdefault(gcode, []).append(df)
    by_group = {}
    for gcode, dfs in merged.items():
        base = dfs[0]
        for other in dfs[1:]:
            base = base.merge(other[[c for c in other.columns if c == "Name" or c not in base.columns]], on="Name", how="outer")
        by_group[(gcode, dict((g[1], g[0]) for g in GROUPS)[gcode])] = base
    series = group_series(by_group, day)
    time.sleep(PAUSE)
    series += future_series(Future().performance(timeframe="D"), day)
    n_ind = sum(1 for s in series if s.code.startswith("FV_IND_") and s.code.endswith("_CHG"))
    if n_ind < 100:
        raise RuntimeError("Finviz gave %d industries' change (expected about 144)" % n_ind)
    ctx.note("finviz", "%d series for %s: %d industries, %d futures" % (
        len(series), day, n_ind, sum(1 for s in series if s.code.startswith("FV_FUT_"))))
    for s in series:
        yield s
