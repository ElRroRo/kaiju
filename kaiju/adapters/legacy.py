"""The three adapters built before the adapter contract existed.

ECB, US Treasury and DOL ETA-539 still live in `kaiju/sources.py`, which works
and is tested. They are wrapped rather than rewritten: a working ingest that
has been accumulating history since 2026-08-16 is not something to rewrite for
tidiness, and a design decision makes an ingest outage expensive.

**EPU left on 2026-09-06 and that reasoning is amended, not overturned.** It
was not tidiness: this wrapper knew two workbooks and could not reach the
categorical, equity-volatility or daily-trade files, and it yielded a
spreadsheet column header as an identifier - which is why seven of its series
were attached to no country and all of them sat outside two yardsticks. It now
lives in `kaiju/adapters/epu.py` on the modern contract.
"""

import datetime as _dt

from . import Series, adapter
from .. import sources, store


@adapter("ecb")
def ecb(ctx):
    for key, (title, unit, freq) in sources.ECB_SERIES.items():
        obs = sources.ecb(key, start="1999-01-01" if ctx.backfill else None,
                          last_n=None if ctx.backfill else 40)
        yield Series(key, obs, title=title, unit=unit, freq=freq)


@adapter("treasury")
def treasury(ctx):
    years = [_dt.date.today().year]
    if ctx.backfill:
        years = list(range(2020, _dt.date.today().year + 1))
    merged = {}
    for y in years:
        for tenor, obs in sources.treasury_par_curve(y).items():
            merged.setdefault(tenor, {}).update(obs)
    for tenor, obs in sorted(merged.items()):
        if obs:
            yield Series("PAR_" + tenor, obs,
                         title="US Treasury par yield, " + tenor,
                         unit="pct", freq="D")


@adapter("dol_eta539")
def dol(ctx):
    body, _meta = ctx.cached_get(sources.ETA539_URL, timeout=300)
    if body is None:
        ctx.mark_unchanged("DOL answered 304: the weekly file has not moved")
        return
    for (st, kind), obs in sorted(sources.parse_eta539(body).items()):
        _col, title, unit = sources.ETA539_KINDS[kind]
        yield Series("%s.%s" % (st, kind), obs,
                     title="%s, %s" % (title, st), unit=unit, freq="W",
                     revising=True, revision_window_days=180)


# Kept so the module reads as a complete statement of what it wraps.
assert store.OBSERVED == "observed"
