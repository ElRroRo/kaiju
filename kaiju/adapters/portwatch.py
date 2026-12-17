"""IMF PortWatch chokepoints: daily maritime transits, free and keyless.

The energy and physical-flow research called this its best find, and it
contradicted a standing assumption while doing so - **AIS-derived data is not
paid-vendor-only**. PortWatch is IMF, free, unauthenticated, and daily.

Kaiju has nothing else like it. Everything else in the store is a *statistic*:
compiled, revised, published weeks after the period it describes. This is a
count of ships, yesterday. When the Red Sea diversions began, the Bab el-Mandeb
transit count moved months before any trade statistic did, and a research
instrument whose fastest signal is a monthly price index cannot see that.

**Chokepoints rather than ports, deliberately.** The ports table is
5,732,440 rows across some fourteen hundred ports; the chokepoints table is
77,784 rows across **28 straits and canals** - Suez, Panama, Hormuz,
Bab el-Mandeb, Malacca, Bosporus, Gibraltar, Dover, Kerch, Magellan, Bering.
A chokepoint is where a disruption is legible; a single port mostly reports its
own weather. Ports stay available and unbuilt, which is a scope decision rather
than a limitation.

**The adapter trap, recorded by the research and still true**: the DCAT feed at
`portwatch.imf.org` lists 2,192 entries that are ArcGIS Hub **Pages, not data**.
An adapter written against the catalogue would scrape two thousand HTML pages
for what one query returns. The queryable services live on `services9`.

**The shape assertion is the table's own arithmetic**, not its headers:

    n_total    = n_container + n_dry_bulk + n_general_cargo + n_roro + n_tanker
    n_cargo    = n_total - n_tanker
    capacity_cargo = capacity - capacity_tanker

Verified live against the Suez Canal on 2023-05-20 before being relied on.
Column names here are meaningful rather than positional, so a rename would be
caught - but a *reassignment* of what a column counts would not, and these
identities are what catches that.

Pure ASCII by project convention.
"""

import datetime as _dt
import time

from . import Series, adapter
from .. import net

BASE = ("https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
        "Daily_Chokepoints_Data/FeatureServer/0/query")
PAGE = 1000                       # the service's own maxRecordCount
# In-body errors get several attempts before the source is called dead. See
# `_query`: this is the retry the transport layer cannot perform, because the
# service reports failure with a 200.
#
# **Measured 2026-10-31: about one request in four fails at random** with
# "Invalid query parameters", on queries that succeed unchanged seconds later,
# and the failures come in bursts. Four attempts inside ~21 seconds sat inside
# one burst often enough to kill the nightly four nights running (Oct 28-31).
# Eight attempts with backoff capped at a minute span ~5 minutes.
RETRIES = 8
RETRY_BACKOFF = 4.0
RETRY_BACKOFF_CAP = 60.0
# Paging needs a TOTAL order. Ordering by date alone leaves 28 chokepoints tied
# on every date, and ArcGIS does not promise the same order of tied rows on two
# requests, so a page boundary inside a date can repeat one strait and skip
# another without any error. ObjectId breaks the tie.
ORDER = "date,ObjectId"

# What Kaiju stores. The table carries every vessel class in both transits and
# deadweight capacity; these are the ones that answer a question - how much is
# moving, of what kind - without turning 28 chokepoints into four hundred
# series.
FIELDS = {
    "n_total": ("transits, all vessels", "count"),
    "n_container": ("transits, container", "count"),
    "n_dry_bulk": ("transits, dry bulk", "count"),
    "n_tanker": ("transits, tanker", "count"),
    "n_general_cargo": ("transits, general cargo", "count"),
    "capacity": ("capacity transiting, all vessels", "dwt"),
    "capacity_container": ("capacity transiting, container", "dwt"),
    "capacity_tanker": ("capacity transiting, tanker", "dwt"),
}
PULL = sorted(set(FIELDS) | {"n_roro", "n_cargo", "capacity_cargo"})

# Transits are whole ships, so the count identity is exact and is checked
# exactly. Capacity is reported rounded, and on a quiet strait a one-tonne
# rounding is a large *relative* error - the Kerch Strait misses by 1 DWT on
# about one day in a thousand. So capacity gets both an absolute and a relative
# slack, and the pair fails only when the deviation clears both.
#
# The threshold is a RATE rather than "any row", for the same reason the DOL
# check tolerates seventeen rows in five thousand: a rounding artefact must not
# take the night's ingest down, while a column reassignment - which is what
# this defends against - fails essentially every row at once. Whatever does
# fail is reported rather than absorbed.
CAPACITY_TOL_REL = 1e-4
CAPACITY_TOL_ABS = 4.0
IDENTITY_FAIL_RATE = 0.01
IDENTITY_MIN_ROWS = 200


def _query(where, offset):
    """One page, plus whether the service says there is more.

    **The page size asked for is not the page size given.** The service caps at
    its own `maxRecordCount` - 1,000 here - and quietly returns that many when
    asked for 2,000, with nothing in the response saying it did. Deciding the
    last page had been reached by `len(page) < requested` therefore stopped
    after one page and returned 36 days where 120 were asked for: a short
    answer that looks exactly like a complete one.

    `exceededTransferLimit` is the service's own statement about whether it
    truncated, which is the only thing worth believing here.
    """
    fields = ",".join(["date", "portid", "portname"] + PULL)
    url = ("%s?where=%s&outFields=%s&resultOffset=%d&resultRecordCount=%d"
           "&orderByFields=%s&f=json"
           % (BASE, where, fields, offset, PAGE, ORDER))
    # **The transport layer cannot retry this service, because it never sees a
    # failure.** ArcGIS answers 200 and puts the error in the body, so
    # `net.get`'s backoff - which triggers on status - passes a broken page
    # straight through as a success. On 2026-08-26 the nightly ingest died on a
    # single transient `{"code": 400, "Invalid query parameters"}`, and the
    # identical query succeeded on every variant tried minutes later. One flaky
    # page should not cost the night's chokepoint data; a service that is
    # genuinely broken still must, which is why this gives up rather than
    # returning short.
    last = None
    for attempt in range(RETRIES):
        doc, _ = net.get_json(url, timeout=180)
        if isinstance(doc, dict) and "features" in doc:
            rows = [f.get("attributes") or {} for f in doc["features"]]
            return rows, bool(doc.get("exceededTransferLimit")) and bool(rows)
        last = str(doc)[:200]
        if attempt + 1 < RETRIES:
            time.sleep(min(RETRY_BACKOFF_CAP, RETRY_BACKOFF * (2 ** attempt)))
    raise net.NetError(
        "PortWatch returned no features block after %d attempts at offset %d: "
        "%r" % (RETRIES, offset, last))


def _check_identities(rows):
    """Assert the table's published arithmetic. Returns (checked, failures)."""
    checked, bad = 0, []
    for r in rows:
        parts = [r.get(k) for k in ("n_container", "n_dry_bulk",
                                    "n_general_cargo", "n_roro", "n_tanker")]
        total, cargo = r.get("n_total"), r.get("n_cargo")
        if None in parts or total is None:
            continue
        checked += 1
        if sum(parts) != total:
            bad.append("n_total %s != sum of classes %s on %s/%s"
                       % (total, sum(parts), r.get("portname"), r.get("date")))
        if cargo is not None and total - (r.get("n_tanker") or 0) != cargo:
            bad.append("n_cargo %s != n_total - n_tanker on %s/%s"
                       % (cargo, r.get("portname"), r.get("date")))
        cap, capt = r.get("capacity"), r.get("capacity_tanker")
        capc = r.get("capacity_cargo")
        if None not in (cap, capt, capc) and cap:
            off = abs((cap - capt) - capc)
            if off > max(CAPACITY_TOL_ABS, float(cap) * CAPACITY_TOL_REL):
                bad.append("capacity_cargo off by %.0f on %s/%s"
                           % (off, r.get("portname"), r.get("date")))
    return checked, bad


@adapter("portwatch")
def fetch(ctx):
    since = "1900-01-01"
    if not ctx.backfill:
        # A daily AIS series is revised as late positions arrive, so the window
        # is wider than a day. Cheap either way: the whole table is 77,784 rows.
        since = (_dt.date.today() - _dt.timedelta(days=120)).isoformat()
    where = "date%20%3E%3D%20DATE%20'" + since + "'"

    rows, offset = [], 0
    while True:
        page, more = _query(where, offset)
        rows.extend(page)
        if not more:
            break
        offset += len(page)               # advance by what was GIVEN, not asked
        if offset > 400000:               # a runaway pager is a bug, not data
            raise net.NetError(
                "PortWatch paging passed 400,000 rows for a table of ~78,000; "
                "the offset parameter is being ignored")
    if not rows:
        raise net.NetError(
            "PortWatch returned zero rows since %s - the daily chokepoint "
            "table has stopped publishing, or the date filter no longer "
            "matches its format" % since)

    checked, bad = _check_identities(rows)
    if checked < min(IDENTITY_MIN_ROWS, len(rows)):
        raise net.NetError(
            "could not check PortWatch's own arithmetic on any of %d rows - "
            "the vessel-class columns are absent, so nothing here can be "
            "trusted to count what it is labelled" % len(rows))
    if bad and len(bad) > checked * IDENTITY_FAIL_RATE:
        raise net.NetError(
            "PortWatch fails its own published identities on %d of %d rows "
            "(%.1f%%, above the %.0f%% a rounding artefact can explain): %s"
            % (len(bad), checked, 100.0 * len(bad) / checked,
               100 * IDENTITY_FAIL_RATE, "; ".join(bad[:3])))
    if bad:
        ctx.note("portwatch", "identities hold on %d of %d rows; the %d that "
                              "miss do so by a rounded tonne, e.g. %s"
                 % (checked - len(bad), checked, len(bad), bad[0]))
    else:
        ctx.note("portwatch",
                 "vessel-class identities hold on all %d checked rows"
                 % checked)

    series = {}
    names = {}
    for r in rows:
        pid, day = r.get("portid"), r.get("date")
        if not pid or not day:
            continue
        try:
            d = _dt.date.fromisoformat(str(day)[:10])
        except ValueError:
            continue
        names[pid] = r.get("portname") or pid
        for field in FIELDS:
            v = r.get(field)
            if v is None:
                continue
            series.setdefault((pid, field), {})[d] = float(v)

    for (pid, field), obs in sorted(series.items()):
        label, unit = FIELDS[field]
        yield Series("%s.%s" % (pid, field), obs,
                     title="%s, %s" % (names.get(pid, pid), label),
                     unit=unit, freq="D",
                     # Late AIS positions arrive after the fact, so recent days
                     # genuinely restate. That is a revision, not a silent
                     # rewrite of history.
                     revising=True, revision_window_days=120)
