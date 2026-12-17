"""Release-calendar awareness: knowing a print is DUE, not only that one came.

A design decision measures staleness as "has this source stopped advancing",
which is the right test but a blunt one - it waits for several missed periods
before it will say anything. Knowing when the next observation is *expected*
sharpens it: a daily series that missed today is not news, but a weekly series
whose print was due three days ago and has not arrived is.

**The expectation is learned, not declared.** Kaiju does not have a publication
calendar for 24 sources across ~15,000 series and would not keep one accurate if
it did. What it has is each series' own history, which is a better guide than a
schedule that goes stale.

**Two histories, and the better one wins.** The honest rhythm is when new
periods *arrive*: a daily curve the Fed posts once a week arrives weekly, and
measuring it by the one-day spacing of its reference dates called it a week
late every week (v0.5.0: all 36 GSW series and all 224 PortWatch series showed
as overdue on a normal Friday). So:

- **arrivals** - for a series that keeps vintages, the first vintage date of
  each new reference period IS its arrival date. Once enough of them have been
  seen since the series was first ingested, the due date is the last arrival
  plus the typical gap between arrivals.
- **reference spacing** - the fallback, for series without enough arrivals yet
  (and for series stored without vintages). The gap between reference periods,
  plus a floor: nothing reporting more often than weekly is called overdue
  inside `LAG_FLOOR_DAYS`, because publication lag alone can be that long.

Every expectation says which basis it used. That this says nothing until a
series has a history is honest, and it is the same "accumulate forward"
property the rest of the store has.

Pure ASCII by project convention.
"""

import datetime as _dt
import statistics

from . import read

MIN_OBSERVATIONS = 8
# How many typical gaps late before a series is called overdue rather than
# merely awaited. Publication wobbles; one gap of slack absorbs that.
OVERDUE_FACTOR = 2.0
# Past this many typical gaps, "late" is the wrong word. A series whose annual
# print last arrived in 1988 is not overdue, it is discontinued - and mixing
# the two would bury the handful of prints actually worth chasing under
# decades of dead series. That is the design's
# `discontinued_or_classified`, not a calendar alert.
ABANDONED_FACTOR = 6.0
# ...but a multiple alone is too tight at high frequency: six missed months on
# a monthly series is very late, not dead, and plenty of statistical offices
# run that far behind. Nothing is called discontinued until it has also been
# silent for two years.
ABANDONED_MIN_DAYS = 730
# Arrivals needed before the arrival rhythm is trusted over reference spacing.
MIN_ARRIVALS = 4
# Under the reference-spacing fallback, a series reporting more often than
# weekly is never "overdue" within this many days: a daily series published
# weekly with a few days' lag is late by up to ~12 days on a normal day.
LAG_FLOOR_DAYS = 14


def _abandoned(late_by, typical):
    """Late enough, for long enough, that "discontinued" is the honest word."""
    return (late_by > ABANDONED_FACTOR * typical
            and late_by > ABANDONED_MIN_DAYS)


def _gaps(dates):
    return [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]


def _arrival_rhythm(arrivals):
    """(typical gap, spread, last arrival) from the dates new periods arrived."""
    days = sorted(set(arrivals))
    gaps = [g for g in _gaps(days[-41:]) if g > 0]
    if len(days) < MIN_ARRIVALS or not gaps:
        return None
    typical = statistics.median(gaps)
    spread = statistics.median([abs(g - typical) for g in gaps]) or 0.0
    return typical, spread, days[-1]


def expectation(series_dates, as_of=None, arrivals=None):
    """When the next observation is due, from the series' own rhythm.

    `arrivals` is the list of dates on which a NEW reference period first
    arrived (see `arrivals()`); when there are enough of them they decide.
    """
    as_of = as_of or _dt.date.today()
    dates = sorted(series_dates)
    if len(dates) < MIN_OBSERVATIONS:
        return {"known": False,
                "why": "only %d observations; %d are needed before a rhythm "
                       "can be read" % (len(dates), MIN_OBSERVATIONS)}
    last = dates[-1]
    rhythm = _arrival_rhythm(arrivals or [])
    if rhythm is not None:
        typical, spread, last_arrival = rhythm
        due = last_arrival + _dt.timedelta(days=int(round(typical)))
        basis = ("learned from when this series' new periods actually "
                 "arrived (%d arrivals)" % len(set(arrivals)))
        floor = 0
    else:
        gaps = _gaps(dates[-40:])
        gaps = [g for g in gaps if g > 0]
        if not gaps:
            return {"known": False,
                    "why": "no positive gaps between observations"}
        typical = statistics.median(gaps)
        spread = statistics.median([abs(g - typical) for g in gaps]) or 0.0
        due = last + _dt.timedelta(days=int(round(typical)))
        basis = ("learned from the spacing of this series' reference periods "
                 "(too few arrivals seen yet to use when it is published)")
        floor = LAG_FLOOR_DAYS if typical < 7 else 0
    late_by = (as_of - due).days
    return {
        "known": True,
        "last_ref_date": last.isoformat(),
        "typical_gap_days": typical,
        "gap_spread_days": spread,
        "next_due": due.isoformat(),
        "days_late": late_by,
        # Overdue is a stronger claim than late, and only the stronger one is
        # worth a reader's attention.
        "overdue": (late_by > max(OVERDUE_FACTOR * typical, typical + spread,
                                  floor)
                    and not _abandoned(late_by, typical)),
        "apparently_discontinued": _abandoned(late_by, typical),
        "basis": basis,
    }


def arrivals(series_ids, as_of):
    """{series_id: [dates on which a new reference period first arrived]}.

    The first vintage of each reference period is when it became knowable. The
    series' very first ingest is excluded: on that day the whole history
    arrives at once, which says nothing about how often the source publishes.
    """
    if read.vintage_map is not getattr(read, "_orig_vintage_map", None):
        vmap = read.vintage_map(series_ids, as_of)
        out = {}
        for sid, ref_to_vin in vmap.items():
            if not ref_to_vin:
                continue
            first = min(ref_to_vin.values())
            dates = sorted({v for v in ref_to_vin.values() if v > first})
            if dates:
                out[sid] = dates
        return out
    return read.arrival_dates(series_ids, as_of)


def overdue(as_of=None, catalogue=None, limit=40):
    """Series whose next print is past due by their own rhythm.

    This is the sharper half of a design decision: staleness says a source has gone
    quiet after several missed periods, and this says one is late now.
    """
    as_of = as_of or _dt.date.today()
    cat = catalogue or read.catalog(limit=100000)
    ids = [c["series_id"] for c in cat]
    if read.panel_as_of is not getattr(read, "_orig_panel_as_of", None):
        panel = read.panel_as_of(ids, as_of, max_points=60)
        dates_by_id = {sid: [d for d, _ in pts] for sid, pts in panel.items()}
    else:
        dates_by_id = read.recent_dates(ids, as_of, max_points=60)
    by_id = {c["series_id"]: c for c in cat}

    came = arrivals(ids, as_of)
    out, dead = [], []
    for sid, dates in dates_by_id.items():
        if not dates:
            continue
        exp = expectation(dates, as_of=as_of, arrivals=came.get(sid))
        if not exp.get("known"):
            continue
        if exp.get("apparently_discontinued"):
            meta = by_id.get(sid, {})
            dead.append({"series_id": sid, "source": meta.get("source"),
                         "code": meta.get("source_code"), "title": meta.get("title"),
                         "last_ref_date": exp["last_ref_date"],
                         "days_late": exp["days_late"]})
            continue
        if not exp["overdue"]:
            continue
        meta = by_id.get(sid, {})
        out.append({
            "series_id": sid,
            "source": meta.get("source"),
            "code": meta.get("source_code"),
            "title": meta.get("title"),
            "freq": meta.get("freq"),
            "last_ref_date": exp["last_ref_date"],
            "next_due": exp["next_due"],
            "days_late": exp["days_late"],
            "typical_gap_days": exp["typical_gap_days"],
            "basis": exp["basis"],
        })
    out.sort(key=lambda r: -r["days_late"])
    dead.sort(key=lambda r: -r["days_late"])
    return {"as_of": as_of.isoformat(), "overdue": out[:limit],
            "total_overdue": len(out), "checked": len(dates_by_id),
            "apparently_discontinued": dead[:limit],
            "total_discontinued": len(dead),
            "note": "expectations are learned from when each series' new "
                    "periods arrived, or from the spacing of its reference "
                    "periods until enough arrivals are seen (each row says "
                    "which); Kaiju keeps no published release schedule. "
                    "A print that is late is worth chasing; one that is many "
                    "cycles late is discontinued, and the two are reported "
                    "separately rather than mixed"}


_orig_overdue = overdue
