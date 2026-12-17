"""NASA FIRMS active-fire detections, aggregated to the whole world (batch us-events).

KEY-GATED, and built WITHOUT a live response. FIRMS needs a free MAP_KEY
(firms.modaps.eosdis.nasa.gov/api/map_key). Measured 2026-11-05: the area API
with the public placeholder key answers HTTP 400 `Invalid MAP_KEY.` Without
`keys.firms` (or KAIJU_FIRMS) the adapter raises `MissingKey`, which the runner
shows as a skip with the instruction, never as a failure.

The request shape (`/api/area/csv/<KEY>/<SOURCE>/world/<DAY_RANGE>/<YYYY-MM-DD>`)
and the CSV columns (`latitude,longitude,brightness,scan,track,acq_date,
acq_time,satellite,instrument,confidence,version,bright_t31,frp,daynight`) follow
the FIRMS API documentation as recalled and are NOT verified against a live
answer; the test fixture is documentation-shaped, not a real response (stated in
the test file). The first keyed run must be read by a person.

**Aggregation: three world-level daily series**, not per detection (a day is
tens of thousands of points and the file stays at the API):

    FIRMS_MODIS_DETECTIONS            MODIS active-fire detections, all confidence (count)
    FIRMS_MODIS_DETECTIONS_HIGHCONF   those with confidence of 80 or more (count)
    FIRMS_MODIS_FRP_MW                sum of fire radiative power (megawatts)

MODIS is used because its standard-processing archive starts 2000-11-01, so it
covers all five acceptance episodes (the VIIRS archives start 2012). Recent
days come from the near-real-time product (`MODIS_NRT`), which the standard
product later REPLACES: so the series are marked revising, and `MODIS_SP` is used
for days more than 90 days old. Each day is dated by `acq_date` (UTC).

**Backfill is deliberately bounded.** A world day is a CSV of the order of
megabytes to tens of megabytes. `ctx.backfill` therefore fetches only the five
episode windows (`kaiju.backfill.windows`, clipped to the archive start), not
every day since 2000; a nightly run fetches the last 10 days in one request. Limit
from the FIRMS documentation: 5,000 transactions per 10 minutes per key.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io

from . import Series, adapter
from .. import net

BASE = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/%s/%s/world/%d/%s"
SP_FIRST = _dt.date(2000, 11, 1)
NRT_DAYS = 90
RECENT_DAYS = 10
MAX_RANGE = 5        # FIRMS: "Invalid day range. Expects [1..5]" (live answer 2026-11-05)
COLS = ("acq_date", "confidence", "frp")
# Keyless: FIRMS publishes the last 7 days of world MODIS detections as a public
# file (200, 5.2 MB, same columns as the area API, checked 2026-11-05). It keeps
# the nightly going without a MAP_KEY; history before those 7 days needs the key.
PUBLIC_7D = "https://firms.modaps.eosdis.nasa.gov/data/active_fire/modis-c6.1/csv/MODIS_C6_1_Global_7d.csv"


def parse_csv(text, label="FIRMS"):
    """CSV text -> {date: [detections, high_confidence, frp_sum]}. Raises on a changed layout or a text that
    is not a CSV (an error body such as 'Invalid MAP_KEY.')."""
    rd = csv.DictReader(io.StringIO(text))
    if not rd.fieldnames or any(c not in rd.fieldnames for c in COLS):
        raise net.NetError("%s: not the expected CSV: %r" % (label, (text or "")[:80]))
    out = {}
    for r in rd:
        try:
            d = _dt.date.fromisoformat(r["acq_date"])
            conf = float(r["confidence"])
            frp = float(r["frp"] or 0.0)
        except ValueError:
            raise net.NetError("%s: unreadable row %r" % (label, r))
        a = out.setdefault(d, [0, 0, 0.0])
        a[0] += 1
        a[1] += 1 if conf >= 80 else 0
        a[2] += frp
    return out


def to_series(days):
    def build(code, title, unit, i):
        return Series(code, {d: float(a[i]) for d, a in sorted(days.items())}, title=title, unit=unit, freq="D",
                      revising=True, revision_window_days=NRT_DAYS)
    return [build("FIRMS_MODIS_DETECTIONS", "NASA FIRMS MODIS active-fire detections, world, per day (count)", "count", 0),
            build("FIRMS_MODIS_DETECTIONS_HIGHCONF", "NASA FIRMS MODIS fire detections with confidence 80+, world, per day (count)", "count", 1),
            build("FIRMS_MODIS_FRP_MW", "NASA FIRMS MODIS fire radiative power, world, per day (MW)", "mw", 2)]


def product_for(day, today):
    return "MODIS_SP" if (today - day).days > NRT_DAYS else "MODIS_NRT"


def episode_days(today):
    from ..backfill import windows
    days = set()
    for a, b in windows().values():
        d = max(a, SP_FIRST)
        while d <= min(b, today - _dt.timedelta(days=1)):
            days.add(d)
            d += _dt.timedelta(days=1)
    return sorted(days)


def _get(url, key):
    """net.get, with the key removed from any error text (the MAP_KEY travels in the URL path)."""
    try:
        return net.get(url, timeout=300)
    except net.NetError as e:
        raise net.NetError(str(e).replace(key, "<MAP_KEY>"), status=e.status, transport=e.transport) from None


@adapter("firms")
def fetch(ctx):
    from . import MissingKey
    today = _dt.datetime.now(_dt.timezone.utc).date()
    try:
        key = ctx.key("firms")
    except MissingKey:
        key = None
    if key is not None:
        try:
            yield from _keyed(ctx, key, today)
            return
        except net.NetError as e:
            if "Invalid MAP_KEY" not in str(e) and "400" not in str(e):
                raise
            ctx.note("firms", "MAP_KEY refused (%s); using the keyless 7-day public file" % str(e)[:80])
    else:
        ctx.note("firms", "no MAP_KEY; using the keyless 7-day public file (no history before it)")
    body, _ = net.get(PUBLIC_7D, timeout=300)
    days = parse_csv(body.decode("utf-8", "replace"), label="public 7d")
    days.pop(today, None)                       # today's file is still filling
    if not days:
        raise net.NetError("FIRMS public 7-day file had no detections")
    for s_ in to_series(days):
        yield s_


def _keyed(ctx, key, today):
    merged = {}
    if ctx.backfill:
        for day in episode_days(today):
            url = BASE % (key, product_for(day, today), 1, day.isoformat())
            body, _ = _get(url, key)
            merged.update(parse_csv(body.decode("utf-8", "replace"), label=day.isoformat()))
    else:
        # The last RECENT_DAYS days in requests of at most MAX_RANGE days each.
        start = today - _dt.timedelta(days=RECENT_DAYS)
        while start < today:
            n = min(MAX_RANGE, (today - start).days)
            url = BASE % (key, "MODIS_NRT", n, start.isoformat())
            body, _ = _get(url, key)
            merged.update(parse_csv(body.decode("utf-8", "replace"), label="recent %s" % start))
            start += _dt.timedelta(days=n)
    if not merged:
        raise net.NetError("FIRMS returned no detections for the requested days")
    for s in to_series(merged):
        yield s
