"""Analogue search: when has this happened before, and what followed?

The map's warning is the design constraint: **analogue search always returns a
match, which is its own trap.** A nearest neighbour exists whether or not it
means anything, so this module is built around saying "nothing here looks like
now" and around the counterweight the map asked for - *what is different this
time*.

Three things make that concrete:

  * **A distance floor.** A match beyond it is reported as no match rather than
    as the best of a bad set. The floor is expressed in the series' own units
    (normalised RMS distance), not as a rank.
  * **A null distribution.** How close is this match compared to how close
    random windows of the same series get? A match that is not unusual is
    labelled as such, using the same empirical-p discipline the scan uses.
  * **What is different.** For each analogue, the module reports which of the
    accompanying series behaved *unlike* they did then, so the reader sees the
    disanalogy rather than only the resemblance.

Method: z-normalised Euclidean distance over a fixed window - the standard
subsequence-matching distance behind the matrix profile literature (Yeh et al.,
ICDM 2016), which is also why `stumpy` is in the stack. The implementation here
is a direct scan because Kaiju's windows are short and its series are not long
enough for the approximation to matter.

Pure ASCII by project convention.
"""

import datetime as _dt
import math

from . import anomaly, read

WINDOW = 26          # periods in the query shape
FOLLOW = 26          # periods reported after each analogue
MIN_SEPARATION = 13  # matches nearer than this to each other are the same event
# Normalised distance above which a "match" is not a match. On z-normalised
# windows, sqrt(2*WINDOW) is the distance between two uncorrelated shapes, so
# this is a fraction of that.
MAX_DISTANCE_RATIO = 0.55


def _znorm(xs):
    n = len(xs)
    m = sum(xs) / n
    var = sum((x - m) ** 2 for x in xs) / n
    sd = math.sqrt(var)
    if sd <= 0:
        return None
    return [(x - m) / sd for x in xs]


def _dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def search(series_id, as_of=None, window=WINDOW, top=5, panel=None,
           freq=None, unit=None, on_changes=True):
    """Find past windows resembling the most recent one.

    Pure in `(store, as_of)`: the search never sees an observation that was not
    knowable on `as_of`, which is what stops an analogue being "found" using
    data from after the date being studied.
    """
    as_of = as_of or _dt.date.today()
    data = panel if panel is not None else read.panel_as_of([series_id], as_of)
    series = data.get(series_id) or {}
    dates = sorted(series)
    if len(dates) < window * 3:
        return {"series_id": series_id, "as_of": as_of.isoformat(),
                "matches": [],
                "note": "only %d periods of history; an analogue needs at "
                        "least %d" % (len(dates), window * 3)}
    values = [series[d] for d in dates]
    # Match on seasonally differenced changes, not levels. On levels every
    # analogue for a weekly claims series began in February - the match was
    # finding the calendar, not the episode. Differencing asks the question
    # actually intended: when did this series last *behave* like this?
    levels = values
    if on_changes:
        changes = anomaly._transform(values, freq, unit)
        if len(changes) >= window * 3:
            offset = len(dates) - len(changes)
            dates = dates[offset:]
            # Levels are kept aligned to the same dates: the *match* runs on
            # changes, but "what followed" has to be read off levels. Computing
            # it on the differenced series produced -578.9%, because it was
            # dividing by a change that happened to sit near zero.
            levels = values[offset:]
            values = changes

    query = _znorm(values[-window:])
    if query is None:
        return {"series_id": series_id, "as_of": as_of.isoformat(),
                "matches": [], "note": "the recent window is flat; nothing to "
                                       "match on"}

    scored = []
    for start in range(0, len(values) - window - FOLLOW):
        cand = _znorm(values[start:start + window])
        if cand is None:
            continue
        scored.append((_dist(query, cand), start))
    if not scored:
        return {"series_id": series_id, "as_of": as_of.isoformat(),
                "matches": [], "note": "no comparable windows"}
    scored.sort()

    # The null: how close does a *typical* window get? Used to say whether the
    # best match is actually unusual, rather than merely first.
    all_d = sorted(d for d, _ in scored)
    median_d = all_d[len(all_d) // 2]
    ceiling = MAX_DISTANCE_RATIO * math.sqrt(2.0 * window)

    matches, taken = [], []
    for d, start in scored:
        if d > ceiling:
            break
        if any(abs(start - t) < MIN_SEPARATION for t in taken):
            continue      # the same episode, found twice
        taken.append(start)
        after = levels[start + window: start + window + FOLLOW]
        base = levels[start + window - 1]
        change = None
        if after and base:
            change = (after[-1] - base) / abs(base) if base else None
        closer_than = sum(1 for x in all_d if x <= d)
        matches.append({
            "from": dates[start].isoformat(),
            "to": dates[start + window - 1].isoformat(),
            "distance": d,
            "unusualness_p": (1.0 + closer_than) / (1.0 + len(all_d)),
            "followed_by_pct": None if change is None else 100.0 * change,
            "follow_periods": len(after),
        })
        if len(matches) >= top:
            break

    note = None
    if not matches:
        note = ("nothing in %d periods of history resembles the last %d - "
                "reported as no match rather than as the closest of a bad set"
                % (len(dates), window))
    elif matches[0]["distance"] > 0.8 * median_d:
        note = ("the closest match is barely closer than a typical window, so "
                "this resemblance is weak evidence")
    return {"series_id": series_id, "as_of": as_of.isoformat(),
            "window": window, "matches": matches,
            "median_distance": median_d, "ceiling": ceiling, "note": note}


def whats_different(series_id, match_from, peers, as_of=None, window=WINDOW,
                    panel=None):
    """The counterweight: which companions behaved *unlike* they did then.

    An analogue that only shows resemblance invites the reader to assume the
    same thing is happening again. Naming what does not rhyme is the part that
    keeps the tool honest.
    """
    as_of = as_of or _dt.date.today()
    ids = [series_id] + list(peers)
    data = panel if panel is not None else read.panel_as_of(ids, as_of)
    start_date = _dt.date.fromisoformat(match_from)

    out = []
    for pid in peers:
        s = data.get(pid) or {}
        dates = sorted(s)
        if len(dates) < window * 2:
            continue
        try:
            i = dates.index(start_date)
        except ValueError:
            # Peers need not share the query's calendar exactly.
            cand = [j for j, d in enumerate(dates) if d >= start_date]
            if not cand:
                continue
            i = cand[0]
        if i + window > len(dates):
            continue
        then = [s[d] for d in dates[i:i + window]]
        now = [s[d] for d in dates[-window:]]
        zt, zn = _znorm(then), _znorm(now)
        if zt is None or zn is None:
            continue
        out.append({"series_id": pid, "distance": _dist(zt, zn)})
    out.sort(key=lambda r: -r["distance"])
    return out
