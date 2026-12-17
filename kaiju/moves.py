"""What moved on a date: the largest daily changes in the market series, against each one's own past.

A change is measured against the standard deviation of the series' own daily changes over the 252 trading days
before it, and its two-sided empirical p-value over the same days, FDR-controlled across the series looked at (the
anomaly scan's rule). Everything is read as of the date: later vintages (a split's restatement) are not used.

Industry series (the US industry funds, adapters/yahoo.INDUSTRY) are a second family (2026-12-04): tested among
themselves with their own FDR control, never mixed into the market moves, so adding them changes nothing the market
list shows. Their p-value compares the day's standardised move (change over the trailing 252-day standard deviation,
the same z) with 1,260 days of the series' own standardised moves, so a quiet year does not make every move look rare
and the smallest p-value (1/1,261) can survive FDR across many industries.
Pure ASCII by project convention.
"""
import datetime as _dt
import math
import re

from . import bursts

SOURCES = ("yahoo", "treasury", "cboe")
LOOKBACK = 252
MIN_HISTORY = 120
MAX_LAG_DAYS = 4          # Friday's value on the Tuesday after a Monday holiday
Q = 0.10
INDUSTRY_LOOKBACK_P = 1260
TICKER = re.compile(r"\(Yahoo, ([^)]+)\)")
INDUSTRY_BASIS = ("US industry funds, each tested among the industries only: the day's move over its usual day (the 252 "
                  "days before), judged against 1,260 days of the fund's own such moves")


FINVIZ_BASIS = ("Finviz's 144 industries, read by Kaiju each night after the US close (Finviz keeps no history, so "
                "Kaiju's own nightly reads are it), tested among themselves once 120 trading days have built up")


def family(c):
    """'industry' for a US industry fund (adapters/yahoo.INDUSTRY), else 'market'."""
    if c.get("source") == "yahoo":
        from .adapters import yahoo
        t = TICKER.search(c.get("title") or "")
        if t and t.group(1) in yahoo.INDUSTRY:
            return "industry"
    return "market"



def market_stamp(base=None):
    """[files, newest change] of the stored market data, so a cached answer is thrown away when a price changes. The
    store is two folders of parts per source, not two files."""
    import os
    if base is None:
        from . import textstore
        base = os.path.dirname(textstore.root())
    n = newest = 0
    for tree in ("obs_flat", "obs_rev"):
        for src in SOURCES:
            for d, _dirs, files in os.walk(os.path.join(base, tree, "source=%s" % src)):
                for f in files:
                    n += 1
                    newest = max(newest, os.stat(os.path.join(d, f)).st_mtime_ns)
    return [n, newest]


def _date(x):
    return x if isinstance(x, _dt.date) and not isinstance(x, _dt.datetime) else _dt.date.fromisoformat(str(x)[:10])


def bar_date(as_of, close_tz="America/New_York", close_hm=(16, 15)):
    """The last date whose daily bar was finished at `as_of` (a timezone-aware datetime)."""
    import zoneinfo
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=_dt.timezone.utc)
    local = as_of.astimezone(zoneinfo.ZoneInfo(close_tz))
    if close_hm == (24, 0):
        return local.date() - _dt.timedelta(days=1)
    return local.date() if (local.hour, local.minute) >= close_hm else local.date() - _dt.timedelta(days=1)


def _close_spec(cat_row, obs_dates):
    """(tz_name, (hour, minute)) at which a series' daily bar finishes."""
    code = (cat_row.get("source_code") or "").upper()
    title = (cat_row.get("title") or "").upper()
    if obs_dates and sum(1 for d in obs_dates if d.weekday() >= 5) * 10 >= len(obs_dates):
        return "UTC", (24, 0)
    if code.endswith("_USD") or "-USD)" in title:
        return "UTC", (24, 0)
    if code.endswith("_FX") or "=X)" in title:
        return "Europe/London", (24, 0)
    if code.endswith("_FUT") or "=F)" in title or "DX_Y_NYB" in code or "DX-Y.NYB" in title:
        return "America/New_York", (17, 0)
    if "IDX_MXX" in code or "^MXX)" in title:
        return "America/Mexico_City", (15, 15)
    if "IDX_BVSP" in code or "^BVSP)" in title:
        return "America/Sao_Paulo", (18, 0)
    return "America/New_York", (16, 15)


def _is_rate(unit):
    u = (unit or "").lower()
    return "percent" in u or u in ("%", "pct") or "per cent" in u


def changes(rows, rate):
    """Sorted [(date, value)] -> [(date, change)]: log change in percent, or a difference in points for rates and
    for any series that is not always positive."""
    use_log = not rate and all(v > 0 for _, v in rows)
    out = []
    for (_, a), (d, b) in zip(rows, rows[1:]):
        out.append((d, 100.0 * math.log(b / a) if use_log else b - a))
    return out, ("percent" if use_log else "points")


def shown(a, b, unit):
    """The change a reader sees: a plain percent (the log change is only for judging size), or points."""
    return 100.0 * (b / a - 1.0) if unit == "percent" else b - a


def one(rows, day, rate):
    """The move of one series on `day` (or its last value within MAX_LAG_DAYS before), or None."""
    rows = sorted((d, float(v)) for d, v in rows if d <= day and v is not None and math.isfinite(float(v)))
    if len(rows) < MIN_HISTORY + 2 or (day - rows[-1][0]).days > MAX_LAG_DAYS:
        return None
    ch, unit = changes(rows[-(LOOKBACK + 2):], rate)
    d, x = ch[-1]
    past = [c for _, c in ch[:-1]][-LOOKBACK:]
    if len(past) < MIN_HISTORY:
        return None
    sd = math.sqrt(sum(c * c for c in past) / len(past))
    if sd <= 0:
        return None
    more = sum(1 for c in past if abs(c) >= abs(x) - 1e-12)
    return {"date": rows[-1][0].isoformat(), "value": rows[-1][1], "previous": rows[-2][1],
            "change": shown(rows[-2][1], rows[-1][1], unit), "change_unit": unit, "z": x / sd,
            "p": (1 + more) / (len(past) + 1), "largest_in": len(past) if more == 0 else None, "days": len(past)}


def one_scaled(rows, day, rate, lookback_p=INDUSTRY_LOOKBACK_P):
    """Like `one`, but the p-value ranks the day's standardised move among up to `lookback_p` earlier standardised
    moves of the same series, each over its own trailing LOOKBACK days."""
    rows = sorted((d, float(v)) for d, v in rows if d <= day and v is not None and math.isfinite(float(v)))
    if len(rows) < LOOKBACK + MIN_HISTORY + 2 or (day - rows[-1][0]).days > MAX_LAG_DAYS:
        return None
    ch, unit = changes(rows[-(lookback_p + LOOKBACK + 2):], rate)
    xs = [c for _, c in ch]
    pre = [0.0]
    for x in xs:
        pre.append(pre[-1] + x * x)
    zs = []
    for i in range(LOOKBACK, len(xs)):
        sd = math.sqrt(max((pre[i] - pre[i - LOOKBACK]) / LOOKBACK, 0.0))
        zs.append(xs[i] / sd if sd > 0 else None)
    if not zs or zs[-1] is None:
        return None
    z, past = zs[-1], [v for v in zs[:-1] if v is not None][-lookback_p:]
    if len(past) < MIN_HISTORY:
        return None
    more = sum(1 for v in past if abs(v) >= abs(z) - 1e-12)
    return {"date": rows[-1][0].isoformat(), "value": rows[-1][1], "previous": rows[-2][1],
            "change": shown(rows[-2][1], rows[-1][1], unit), "change_unit": unit, "z": z,
            "p": (1 + more) / (len(past) + 1), "largest_in": len(past) if more == 0 else None, "days": len(past)}


def _pick_day(panel, as_of):
    """Latest US trading day <= as_of with data in most series that normally trade on US days."""
    valid = {}
    for sid, v in panel.items():
        ds = {d for d, val in v.items() if d <= as_of and val is not None and math.isfinite(float(val))}
        if ds:
            valid[sid] = ds
    us = [sid for sid, ds in valid.items() if sum(1 for d in ds if bursts.is_trading_day(d)) * 100 >= 85 * len(ds)]
    us_days = {d for sid in us for d in valid[sid] if bursts.is_trading_day(d)}
    if not us_days:
        return None
    latest = max(us_days)
    active = [sid for sid in us if max(valid[sid]) >= latest - _dt.timedelta(days=30)]
    for d in sorted(us_days, reverse=True):
        if sum(1 for sid in active if d in valid[sid]) * 2 > len(active):
            return d
    return None


def _bh(ps):
    m = len(ps)
    order = sorted(range(m), key=lambda i: ps[i])
    q, best = [0.0] * m, 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        best = min(best, ps[i] * m / rank)
        q[i] = best
    return q


def _trim(panel, cat, as_of_dt, as_of_date):
    if as_of_dt is None:
        return panel
    trimmed = {}
    for sid, v in panel.items():
        tz, hm = _close_spec(cat[sid], [d for d in v if d <= as_of_date])
        cut = min(bar_date(as_of_dt, tz, hm), as_of_date)
        trimmed[sid] = {d: val for d, val in v.items() if d <= cut}
    return trimmed


def _fdr(out):
    for r, q in zip(out, _bh([r["p"] for r in out])):
        r["q"] = q
        r["significant"] = bool(q <= Q)
    out.sort(key=lambda r: (-abs(r["z"]), r["series_id"]))
    return sum(r["significant"] for r in out)


def industry_moves(cat, mday, as_of_date, as_of_dt=None, top=12, read=None):
    """The industry family on market day `mday`: its own FDR control, its own note and basis."""
    empty = {"moves": [], "looked_at": 0, "significant": 0, "basis": INDUSTRY_BASIS}
    if not cat or mday is None:
        return dict(empty, note="no industry series by then")
    if read is None:
        from . import read
    panel = _trim(read.panel_as_of(sorted(cat), as_of_date, max_points=INDUSTRY_LOOKBACK_P + LOOKBACK + 60),
                  cat, as_of_dt, as_of_date)
    out = []
    for sid, v in panel.items():
        c = cat.get(sid)
        m = c and one_scaled(list(v.items()), mday, _is_rate(c.get("unit")))
        if m:
            out.append(dict(m, series_id=sid, title=c.get("title"), source=c.get("source"), unit=c.get("unit")))
    if not out:
        return dict(empty, note="too little industry history by %s to judge daily moves" % mday)
    sig = _fdr(out)
    note = "%d of %d industries moved more than chance allows" % (sig, len(out)) if sig else \
           "no industry moved more than chance allows; these are the largest moves"
    return {"moves": out[:top], "looked_at": len(out), "significant": sig, "note": note, "basis": INDUSTRY_BASIS}


def finviz_moves(mday, as_of_date, top=12, read=None):
    """Finviz's industries on market day `mday`, as Kaiju read them that night: a plain snapshot until each has
    MIN_HISTORY days, then tested among themselves (own FDR control, the market family's rule)."""
    empty = {"moves": [], "looked_at": 0, "significant": 0, "tested": False, "basis": FINVIZ_BASIS}
    if mday is None:
        return dict(empty, note="no market day")
    if read is None:
        from . import read
    cat = {c["series_id"]: c for c in read.catalog(source="finviz", limit=100000, as_of=as_of_date)
           if str(c.get("source_code") or "").startswith("FV_IND_") and str(c.get("source_code")).endswith("_CHG")}
    if not cat:
        return dict(empty, note="Kaiju had not read Finviz by then")
    panel = read.panel_as_of(sorted(cat), as_of_date, max_points=LOOKBACK + 60)
    snap, out, days = [], [], 0
    for sid, v in panel.items():
        rows = sorted((d, float(x)) for d, x in v.items() if d <= mday and x is not None and math.isfinite(float(x)))
        if not rows or rows[-1][0] != mday:
            continue
        days = max(days, len(rows))
        c = cat[sid]
        name = re.sub(r" \(Finviz industry\):.*$", "", c.get("title") or "")
        snap.append({"series_id": sid, "title": name, "change": rows[-1][1], "change_unit": "percent", "z": None,
                     "significant": False, "source": "finviz", "unit": c.get("unit")})
        lvl, idx = 100.0, []
        for d, r in rows:
            if r > -100:
                lvl *= 1 + r / 100.0
                idx.append((d, lvl))
        m = one(idx, mday, False)
        if m:
            out.append(dict(m, series_id=sid, title=name, source="finviz", unit=c.get("unit"), change=rows[-1][1]))
    if not snap:
        return dict(empty, note="Kaiju has no Finviz read for %s" % mday)
    if len(out) < len(snap) // 2:
        snap.sort(key=lambda r: (-abs(r["change"]), r["series_id"]))
        by_name = {r["title"]: {"change": r["change"], "z": None, "significant": False} for r in snap}
        return dict(empty, moves=snap[:top], looked_at=len(snap), days=days, by_name=by_name,
                    note="untested: Kaiju has read Finviz on %d trading day%s by then, the test starts at %d" % (
                        days, "" if days == 1 else "s", MIN_HISTORY + 2))
    sig = _fdr(out)
    note = "%d of %d Finviz industries moved more than chance allows" % (sig, len(out)) if sig else \
           "no Finviz industry moved more than chance allows; these are the largest moves"
    by_name = {r["title"]: {"change": r["change"], "z": r["z"], "significant": r["significant"]} for r in out}
    return {"moves": out[:top], "looked_at": len(out), "significant": sig, "tested": True, "days": days, "note": note,
            "basis": FINVIZ_BASIS, "by_name": by_name}


def moves(day, as_of=None, top=12, read=None):
    """The market day on or before `day` (a weekend shows the Friday), largest moves first. `industry` holds the
    industry family for the same market day, tested on its own."""
    if read is None:
        from . import read
    day = _date(day)
    if isinstance(as_of, _dt.datetime):
        as_of_dt = as_of if as_of.tzinfo else as_of.replace(tzinfo=_dt.timezone.utc)
        as_of_date = min(bar_date(as_of_dt), day)
    else:
        as_of_dt = None
        as_of_date = min(_date(as_of), day) if as_of is not None else day
    cat = {}
    for src in SOURCES:
        for c in read.catalog(source=src, limit=100000, as_of=as_of_date):
            if (c.get("freq") or "").upper().startswith("D"):
                cat[c["series_id"]] = c
    ind = {sid: c for sid, c in cat.items() if family(c) == "industry"}
    cat = {sid: c for sid, c in cat.items() if sid not in ind}
    nothing = industry_moves({}, None, as_of_date)
    if not cat:
        return {"day": None, "moves": [], "looked_at": 0, "note": "no daily market series in the store", "industry": nothing}
    panel = _trim(read.panel_as_of(sorted(cat), as_of_date, max_points=LOOKBACK + 60), cat, as_of_dt, as_of_date)
    mday = _pick_day(panel, as_of_date)
    if mday is None:
        return {"day": None, "moves": [], "looked_at": 0, "note": "no market values by then", "industry": nothing}
    if (as_of_date - mday).days > 5:
        return {"day": mday.isoformat(), "moves": [], "looked_at": 0, "note": "the newest market value by then is %s" % mday,
                "industry": nothing}
    industry = industry_moves(ind, mday, as_of_date, as_of_dt, top=top, read=read)
    industry["finviz"] = finviz_moves(mday, as_of_date, top=top, read=read)
    out = []
    for sid, v in panel.items():
        c = cat.get(sid)
        if c is None:
            continue
        m = one(list(v.items()), mday, _is_rate(c.get("unit")))
        if m:
            out.append(dict(m, series_id=sid, title=c.get("title"), source=c.get("source"), unit=c.get("unit")))
    if not out:
        return {"day": mday.isoformat(), "moves": [], "looked_at": 0, "significant": 0,
                "note": "too little market history by %s to judge daily moves" % mday, "industry": industry}
    sig = _fdr(out)
    note = "%d of %d series moved more than chance allows" % (sig, len(out)) if sig else \
           "no series moved more than chance allows; these are the largest moves"
    return {"day": mday.isoformat(), "moves": out[:top], "looked_at": len(out), "significant": sig, "note": note,
            "industry": industry}


def market_series(as_of=None, read=None):
    """[{series_id, title, source, unit}] the daily market series that `moves` and `series_moves` can look at."""
    if read is None:
        from . import read
    out = []
    for src in SOURCES:
        for c in read.catalog(source=src, limit=100000, as_of=as_of):
            if (c.get("freq") or "").upper().startswith("D"):
                out.append({"series_id": c["series_id"], "title": c.get("title"), "source": c.get("source"), "unit": c.get("unit")})
    return sorted(out, key=lambda c: (str(c["title"]).lower(), c["series_id"]))


def series_moves(series_id, as_of=None, top=15, read=None):
    """The largest daily moves of one market series over its whole stored past, each against its own usual day (the
    trailing 252 changes). Sizes, not a test: whether a move was more than chance among all series is on its date's page."""
    if read is None:
        from . import read
    if isinstance(as_of, _dt.datetime):
        as_of_dt = as_of if as_of.tzinfo else as_of.replace(tzinfo=_dt.timezone.utc)
        as_of_date = bar_date(as_of_dt)
    else:
        as_of_dt, as_of_date = None, _date(as_of) if as_of is not None else _dt.date.today()
    cat = {c["series_id"]: c for c in market_series(as_of_date, read=read)}
    c = cat.get(int(series_id))
    if c is None:
        raise ValueError("no daily market series %s" % series_id)
    v = read.panel_as_of([int(series_id)], as_of_date, max_points=100000).get(int(series_id)) or {}
    if as_of_dt is not None:
        cat_row = next((x for x in read.catalog(source=c["source"], limit=100000, as_of=as_of_date) if x["series_id"] == c["series_id"]), {})
        tz, hm = _close_spec(cat_row, sorted(d for d in v if d <= as_of_date))
        cut = min(bar_date(as_of_dt, tz, hm), as_of_date)
        v = {d: x for d, x in v.items() if d <= cut}
    rows = sorted((d, float(x)) for d, x in v.items() if x is not None and math.isfinite(float(x)))
    ch, unit = changes(rows, _is_rate(c["unit"]))
    level = dict(rows)
    days, sq = [d for d, _x in ch], [x * x for _d, x in ch]
    prefix = [0.0]
    for y in sq:
        prefix.append(prefix[-1] + y)
    out = []
    for i in range(MIN_HISTORY, len(ch)):
        n = min(LOOKBACK, i)
        sd = math.sqrt(max((prefix[i] - prefix[i - n]) / n, 0.0))
        if sd <= 0:
            continue
        d, x = ch[i]
        a, b = level[rows[i][0]], level[d]
        out.append({"date": d.isoformat(), "value": b, "previous": a, "change": shown(a, b, unit), "change_unit": unit, "z": x / sd})
    out.sort(key=lambda r: (-abs(r["z"]), r["date"]))
    first, last = (rows[0][0].isoformat(), rows[-1][0].isoformat()) if rows else (None, None)
    return {"series_id": c["series_id"], "title": c["title"], "source": c["source"], "unit": c["unit"], "from": first, "to": last,
            "as_of": as_of_date.isoformat(), "moves": out[:top], "looked_at": len(out),
            "note": "Compared with the series' own usual day in the year before. Sizes, not a test of chance and not a cause."}


_orig_moves = moves
