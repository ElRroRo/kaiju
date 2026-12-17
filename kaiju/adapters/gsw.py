"""The Fed's Gurkaynak-Sack-Wright zero-coupon curve, daily back to 1961.

The market-data research named this as the deepest thing on the free list: a
fitted Nelson-Siegel-Svensson term structure, **public domain**, updated daily,
running from **14 June 1961**. With the Bundesbank's Svensson parameters (which
survived the June 2026 legacy retirement, under `BBSIS`) and the Swiss
Confederation curve from SNB's `rendoblim`, it gives Kaiju **three independent
long-history term structures fitted on the same methodology family**, depending
on no single institution's platform decisions.

Depth is the point rather than a bonus. Relationship fits and analogue search
both need enough history to say whether today is unusual, and sixty-five years
of daily observations is more of it than everything else in the store put
together.

**One file, and it earns that under the design's rule.** It is 16.6 MB, which
is bulk by any reading - but the Fed serves both `ETag` and `Last-Modified`, so
Kaiju transfers it only on the days it actually changes and takes a 304 with an
empty body otherwise. That is the exact condition the owner attached when
approving DOL ETA-539: **automatic updates, and a working conditional GET.**

**The shape assertion is the source's own arithmetic, not its headers.** The
file publishes the Svensson parameters `BETA0..BETA3`, `TAU1`, `TAU2` *and* the
yields those parameters generate, so the identity

    y(n) = b0 + b1*f1(n,t1) + b2*(f1(n,t1) - e1) + b3*(f2(n,t2) - e2)

is checkable at runtime against the values themselves. A column reshuffle in a
100-column CSV is invisible to any header check and would silently relabel the
whole curve; it cannot survive this one.

Pure ASCII by project convention.
"""

import datetime as _dt
import math

from . import Series, adapter
from .. import net

URL = "https://www.federalreserve.gov/data/yield-curve-tables/feds200628.csv"

# The zero-coupon curve is the object; the forwards and par yields in the same
# file are generated from the same six parameters and would triple the series
# count without adding a fact. The parameters themselves are kept because a
# rewind of a fitted curve needs them.
TENORS = tuple(range(1, 31))
PARAMS = ("BETA0", "BETA1", "BETA2", "BETA3", "TAU1", "TAU2")

# How far a recomputed yield may sit from the published one before Kaiju stops
# believing the columns mean what they are labelled. The file carries four
# decimal places on the yields and full precision on the parameters, so the
# reconstruction is tight; 0.02pp is loose enough for rounding and far tighter
# than any reshuffle could survive.
IDENTITY_TOL = 0.02
IDENTITY_SAMPLE = 400


def _svensson(n, b0, b1, b2, b3, t1, t2):
    """The published functional form, at maturity `n` in years."""
    if not t1 or t1 <= 0:
        return None
    x1 = n / t1
    e1 = math.exp(-x1)
    f1 = (1.0 - e1) / x1
    y = b0 + b1 * f1 + b2 * (f1 - e1)
    if b3 and t2 and t2 > 0:
        x2 = n / t2
        e2 = math.exp(-x2)
        f2 = (1.0 - e2) / x2
        y += b3 * (f2 - e2)
    return y


def _rows(text):
    """The header is not the first line: the file opens with a research
    disclaimer of unfixed length, so the columns are found rather than
    assumed."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.startswith("Date,"):
            start = i
            break
    if start is None:
        raise net.NetError(
            "the GSW file has no 'Date,' header row in %d lines - its layout "
            "has changed, and guessing an offset here would relabel a curve"
            % len(lines))
    cols = lines[start].split(",")
    for line in lines[start + 1:]:
        if not line.strip():
            continue
        parts = line.split(",")
        if len(parts) != len(cols):
            continue
        yield cols, parts


def _value(row, cols, name):
    try:
        v = row[cols.index(name)]
    except ValueError:
        return None
    if v in ("", "NA", "ND", "."):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _check_identity(samples):
    """Recompute published yields from published parameters.

    Returns the worst absolute deviation seen, or None when the file did not
    carry enough complete rows to check - which is itself worth refusing on,
    because a file that cannot be checked is a file being trusted on its
    labels.
    """
    worst, checked = 0.0, 0
    for row, cols in samples:
        b = [_value(row, cols, p) for p in PARAMS]
        if any(x is None for x in b[:4]) or not b[4]:
            continue
        for n in (2, 5, 10, 30):
            pub = _value(row, cols, "SVENY%02d" % n)
            if pub is None:
                continue
            calc = _svensson(n, b[0], b[1], b[2], b[3], b[4], b[5])
            if calc is None:
                continue
            worst = max(worst, abs(calc - pub))
            checked += 1
    return worst if checked >= 40 else None


@adapter("gsw")
def fetch(ctx):
    body, _meta = ctx.cached_get(URL, timeout=600)
    if body is None:
        ctx.mark_unchanged("the Fed answered 304: the GSW file has not moved")
        return
    text = body.decode("utf-8-sig", "replace")

    parsed = list(_rows(text))
    if not parsed:
        raise net.NetError("the GSW file parsed to zero data rows")
    cols = parsed[0][0]

    # Assert the source's own arithmetic before storing a single value.
    step = max(1, len(parsed) // IDENTITY_SAMPLE)
    worst = _check_identity([(p[1], cols) for p in parsed[::step]])
    if worst is None:
        raise net.NetError(
            "could not check the Svensson identity on any sampled row - the "
            "parameter columns are missing or unparseable, so nothing here "
            "can be trusted to be the curve it is labelled")
    if worst > IDENTITY_TOL:
        raise net.NetError(
            "the GSW file fails its own Svensson identity by %.4f (tolerance "
            "%.2f): the published yields are not what the published parameters "
            "generate, which is what a column reshuffle looks like from here"
            % (worst, IDENTITY_TOL))
    ctx.note("gsw", "Svensson identity holds to %.4f pp across %d sampled days"
             % (worst, len(parsed[::step])))

    wanted = [("SVENY%02d" % n,
               "US Treasury zero-coupon yield, %d year" % n, "pct")
              for n in TENORS]
    wanted += [(p, "Svensson parameter %s, US Treasury curve" % p, "param")
               for p in PARAMS]

    series = {name: {} for name, _t, _u in wanted}
    for _cols, row in parsed:
        try:
            d = _dt.date.fromisoformat(row[0].strip())
        except ValueError:
            continue
        for name, _t, _u in wanted:
            v = _value(row, cols, name)
            if v is not None:
                series[name][d] = v

    for name, title, unit in wanted:
        obs = series[name]
        if obs:
            # A fitted curve is republished rather than revised: the Fed
            # refits the whole history when the methodology changes, so a
            # changed past value is a genuine restatement worth raising.
            yield Series(name, obs, title=title, unit=unit, freq="D")
