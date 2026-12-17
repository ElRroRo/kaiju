"""How a series becomes the changes every estimator actually works on.

**This existed three times and disagreed with itself.** `anomaly._transform`
decided log-versus-level from the unit string, `nowcast._growth` fell back to a
first difference when a value was not positive, and `projections._growth` had
no fallback at all - it kept a point only when `a > 0 and b > 0`, with no
`else` branch, so a non-positive observation was silently dropped rather than
differenced.

Measured on the store: **6,040 of 15,144 series carry at least one non-positive
observation.** For a series that is only occasionally negative that is a hole;
for a spread, a net balance, a negative policy rate or anything already
expressed as a change, it deletes the series. That is the single reason the
local-projection machinery could not be pointed at macro variables, and it
failed silently, which is worse than failing.

**The unit vocabulary was also too small to work.** The catalogue's `unit` is
free text carried straight from twenty-two sources and is spelled twenty-odd
ways. The old four-item list `("pct", "balance", "pct_area", "index")` missed
`%`, `Rate`, `rate`, `Percentage Points`, `% Chg.`, `% Chg. at Annual Rate`,
`% Chg. from Preceding Period` and `pct_gdp` - 2,500-odd series that are
already rates or already changes, and were being log-differenced as though they
were levels.

**One correction of substance.** The old list put bare `index` on the
level-difference side while every `Index 2017=100`-style spelling fell through
to logs, so the same economic object was transformed two different ways
depending on which source spelled the unit. The module's own stated rule -
*"strictly positive quantities in logs, so a 10% move means the same thing at
any scale"* - says an index belongs in logs. It now goes there, and the two
spellings agree.

Pure ASCII by project convention.
"""

import math
import re

# Periods per year, for seasonal differencing. Zero means the frequency has no
# season worth differencing out and a first difference is used instead.
SEASON = {"D": 0, "W": 52, "M": 12, "Q": 4, "A": 0}

# Units whose values are ALREADY a rate, a share, a spread, a signed balance or
# a change. Differencing these in levels is the only thing that means anything:
# the log of a negative policy rate does not exist, and the log-change of an
# inflation rate is not an economic quantity anybody wants.
_RATE_UNIT = re.compile(
    r"^\s*(pct|%|rate|balance|param)\s*$"
    r"|^\s*pct_"
    r"|%\s*chg"
    r"|percentage\s*point"
    r"|^\s*deg[cf]\s*$",
    re.I)


def is_rate(unit):
    """True when the unit says the values are already a rate, share or change.

    Decided on the unit string alone, so it is a property of the series rather
    than of the window being looked at. Whether a log is *arithmetically*
    possible is a separate question, answered per-window by `kind`.
    """
    return bool(_RATE_UNIT.search(unit or ""))


def kind(unit, values):
    """`"log"` or `"diff"` for this series over this window.

    Two independent reasons to difference in levels, and either is sufficient:
    the unit says the numbers are already a rate or a change, or the window
    contains a value a logarithm cannot take. The second test is per-window on
    purpose - a series that is positive throughout its history and dips below
    zero once is not two different series, and switching transform mid-window
    would put a fictitious jump in the changes.
    """
    if is_rate(unit):
        return "diff"
    for v in values:
        if v is None or v <= 0:
            return "diff"
    return "log"


def lag_for(freq, seasonal=True):
    """Periods to difference over: the season where there is one, else one."""
    if not seasonal:
        return 1
    return SEASON.get((freq or "").upper(), 0) or 1


def transform(values, freq, unit, seasonal=True):
    """Ordered values -> the changes an estimator is measured on.

    The list form, for callers that already hold values in order and do not
    need to know which date each change belongs to.
    """
    lag = lag_for(freq, seasonal)
    if len(values) <= lag:
        return []
    how = kind(unit, values)
    out = []
    for i in range(lag, len(values)):
        a, b = values[i], values[i - lag]
        if a is None or b is None:
            continue
        out.append(math.log(a / b) if how == "log" else a - b)
    return out


def changes(series, unit, freq=None, seasonal=False):
    """`{date: value}` -> `{date: change}`, keyed by the LATER date.

    The dated form, which is what anything aligning two series needs. Defaults
    to a first difference rather than a seasonal one, because a local
    projection controls for the outcome's own lags and differencing out a
    season as well would remove variation the regression is entitled to use.

    A gap in the dates is not interpolated. The change is taken between
    adjacent OBSERVATIONS, and a caller that needs a regular calendar has to
    resample before getting here - guessing across a hole would manufacture the
    very smoothness a response profile is trying to measure.
    """
    dates = sorted(series)
    if len(dates) <= 1:
        return {}
    how = kind(unit, [series[d] for d in dates])
    lag = lag_for(freq, seasonal)
    if len(dates) <= lag:
        return {}
    out = {}
    for i in range(lag, len(dates)):
        a, b = series[dates[i]], series[dates[i - lag]]
        if a is None or b is None:
            continue
        if how == "log":
            if a <= 0 or b <= 0:
                continue
            out[dates[i]] = math.log(a / b)
        else:
            out[dates[i]] = a - b
    return out
