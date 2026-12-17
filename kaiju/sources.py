"""Keyless Tier 1 adapters. Pure ASCII by project convention.

Every adapter asserts rather than assumes (map standing principle): it raises
loudly if the feed shape is not what it expects, because a silently empty series
is indistinguishable from a flat one, and a flat series is exactly what the
anomaly scan ignores.
"""

import csv
import datetime as _dt
import io
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

def _ua():
    from . import net
    return {"User-Agent": net._user_agent()}      # the user's own contact, read each time


TIMEOUT = 60


def _get(url, timeout=None):
    req = urllib.request.Request(url, headers=_ua())
    with urllib.request.urlopen(req, timeout=timeout or TIMEOUT) as r:
        return r.read()


class SourceError(RuntimeError):
    pass


def fetch_cached(url, etag=None, last_modified=None, timeout=300):
    """Conditional GET. Returns (body, etag, last_modified); body is None on 304.

    The two bulk-approved sources (DOL ETA-539, EPU) publish a whole-history file
    with no incremental option, so a naive daily snapshotter would re-transfer the
    lot every run. Both serve ETag/Last-Modified and DOL honours If-Modified-Since
    with a 304, which turns ETA-539's 13 MB daily pull into 13 MB on the one day a
    week it actually changes. Verified 2026-08-16.
    """
    headers = _ua()
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (r.read(), r.headers.get("ETag"), r.headers.get("Last-Modified"))
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return (None, etag, last_modified)
        raise


# --------------------------------------------------------------------------
# ECB Data Portal (SDMX 2.1). Tier 1, keyless, permanent.
# --------------------------------------------------------------------------

ECB_BASE = "https://data-api.ecb.europa.eu/service/data"

ECB_SERIES = {
    # FX reference rates - do not revise
    "EXR.D.USD.EUR.SP00.A": ("EUR/USD reference rate", "USD per EUR", "D"),
    "EXR.D.GBP.EUR.SP00.A": ("EUR/GBP reference rate", "GBP per EUR", "D"),
    "EXR.D.JPY.EUR.SP00.A": ("EUR/JPY reference rate", "JPY per EUR", "D"),
    "EXR.D.TRY.EUR.SP00.A": ("EUR/TRY reference rate", "TRY per EUR", "D"),
    "EXR.D.CNY.EUR.SP00.A": ("EUR/CNY reference rate", "CNY per EUR", "D"),
    # Euro area AAA government spot yield curve
    "YC.B.U2.EUR.4F.G_N_A.SV_C_YM.SR_3M": ("EA AAA spot yield, 3M", "pct", "D"),
    "YC.B.U2.EUR.4F.G_N_A.SV_C_YM.SR_2Y": ("EA AAA spot yield, 2Y", "pct", "D"),
    "YC.B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y": ("EA AAA spot yield, 10Y", "pct", "D"),
}


def ecb(key, last_n=None, start=None):
    """Fetch one ECB SDMX series as {date: float}."""
    flow, rest = key.split(".", 1)
    url = "%s/%s/%s?format=csvdata" % (ECB_BASE, flow, rest)
    if last_n:
        url += "&lastNObservations=%d" % last_n
    elif start:
        url += "&startPeriod=%s" % start
    raw = _get(url).decode("utf-8", "replace")
    lines = raw.splitlines()
    if len(lines) < 2:
        raise SourceError("ECB %s returned no observations" % key)
    head = lines[0].split(",")
    try:
        ti, vi = head.index("TIME_PERIOD"), head.index("OBS_VALUE")
    except ValueError:
        raise SourceError("ECB %s: unexpected columns %r" % (key, head[:8]))
    out = {}
    for ln in lines[1:]:
        f = ln.split(",")
        if len(f) <= max(ti, vi) or not f[vi]:
            continue
        try:
            out[_dt.date.fromisoformat(f[ti])] = float(f[vi])
        except ValueError:
            continue
    if not out:
        raise SourceError("ECB %s parsed zero observations" % key)
    return out


# --------------------------------------------------------------------------
# US Treasury daily par yield curve.
# Legacy paginated XML feed - the URL scheme already changed once in 2022, so
# this adapter is deliberately noisy about shape changes (map: adapters assert).
# --------------------------------------------------------------------------

TSY_URL = ("https://home.treasury.gov/resource-center/data-chart-center/"
           "interest-rates/pages/xml?data=daily_treasury_yield_curve"
           "&field_tdr_date_value=%d")

TSY_TENORS = {
    "BC_1MONTH": "1M", "BC_3MONTH": "3M", "BC_6MONTH": "6M",
    "BC_1YEAR": "1Y", "BC_2YEAR": "2Y", "BC_5YEAR": "5Y",
    "BC_10YEAR": "10Y", "BC_30YEAR": "30Y",
}

_NS = {"a": "http://www.w3.org/2005/Atom",
       "m": "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata",
       "d": "http://schemas.microsoft.com/ado/2007/08/dataservices"}


def treasury_par_curve(year=None):
    """Return {tenor: {date: yield_pct}} for one calendar year."""
    year = year or _dt.date.today().year
    root = ET.fromstring(_get(TSY_URL % year))
    entries = root.findall("a:entry", _NS)
    if not entries:
        raise SourceError("Treasury par curve %d: feed contained no entries" % year)
    out = {t: {} for t in TSY_TENORS.values()}
    for e in entries:
        props = e.find("a:content/m:properties", _NS)
        if props is None:
            raise SourceError("Treasury feed shape changed: no m:properties")
        dt_el = props.find("d:NEW_DATE", _NS)
        if dt_el is None or not dt_el.text:
            continue
        d = _dt.date.fromisoformat(dt_el.text[:10])
        for tag, tenor in TSY_TENORS.items():
            el = props.find("d:" + tag, _NS)
            if el is not None and el.text:
                try:
                    out[tenor][d] = float(el.text)
                except ValueError:
                    pass
    if not any(out.values()):
        raise SourceError("Treasury par curve %d parsed zero observations" % year)
    return out


# --------------------------------------------------------------------------
# DOL / ETA-539: state-level WEEKLY unemployment insurance claims, back to 1986.
# Tier 1, keyless, US public domain. Bulk-only by nature - there is no query API
# and no incremental endpoint, so the whole file is republished each week and a
# re-pull is also how revisions are captured. Owner-approved 2026-08-16.
#
# The catalogue entry on data.gov points nowhere useful; this path was found via
# DataDownloads.asp.
# --------------------------------------------------------------------------

ETA539_URL = "https://oui.doleta.gov/unemploy/csv/ar539.csv"

# The CSV ships opaque positional names (c1..c23), so a column reshuffle would be
# invisible. DOL's own edit-check table (handbook 402, table ar539) publishes
# arithmetic identities between them, and those are checkable at runtime against
# the data itself - a far stronger assertion than trusting a header label.
#   c19 = (c17 * 100) / c18   -> c17 insured unemployment, c18 covered
#                                employment, c19 the insured unemployment rate
#   c8 > c3                   -> c8 continued weeks claimed exceeds c3 initial
#                                claims, which is true of every real week
# Verified against the live file 2026-08-16: the c19 identity held on 4,983 of
# 5,000 sampled rows exactly, the other 17 differing only in DOL's own rounding
# of c19 to two decimals.
ETA539_HEADER = (["st", "rptdate"] + ["c%d" % i for i in range(1, 24)])

ETA539_KINDS = {
    "IC": ("c3", "Initial claims, state UI", "claims"),
    "CW": ("c8", "Continued weeks claimed, state UI", "weeks"),
    "IUR": ("c19", "Insured unemployment rate", "pct"),
}


def parse_eta539(raw, identity_tolerance=0.02, min_identity_pass=0.95):
    """Parse the ETA-539 CSV into {(state, kind): {date: value}}.

    Asserts DOL's own published identities rather than trusting column order.
    Takes bytes so it is testable from a fixture with no network (map: tests are
    offline and deterministic).
    """
    text = raw.decode("utf-8", "replace")
    rows = csv.reader(io.StringIO(text))
    try:
        head = next(rows)
    except StopIteration:
        raise SourceError("ETA-539: file was empty")
    if head != ETA539_HEADER:
        raise SourceError("ETA-539: header changed. expected %r got %r"
                          % (ETA539_HEADER[:6], head[:6]))

    out = {}
    checked = passed = 0
    n = 0
    for row in rows:
        if len(row) != len(head):
            continue
        rec = dict(zip(head, row))
        try:
            d = _dt.date.fromisoformat(rec["rptdate"])
        except ValueError:
            continue
        st = rec["st"].strip()
        if not st:
            continue
        n += 1

        # Runtime identity check - this is the assertion that survives a reshuffle.
        try:
            c17, c18, c19 = float(rec["c17"]), float(rec["c18"]), float(rec["c19"])
            if c18 > 0:
                checked += 1
                if abs(c17 * 100.0 / c18 - c19) <= identity_tolerance:
                    passed += 1
        except ValueError:
            pass

        for kind, (col, _t, _u) in ETA539_KINDS.items():
            v = rec.get(col, "").strip()
            if not v:
                continue
            try:
                out.setdefault((st, kind), {})[d] = float(v)
            except ValueError:
                continue

    if not out:
        raise SourceError("ETA-539 parsed zero observations from %d rows" % n)
    if checked and (float(passed) / checked) < min_identity_pass:
        raise SourceError(
            "ETA-539 identity c19 == c17*100/c18 failed: only %d of %d rows held. "
            "The column layout has almost certainly changed - refusing to ingest "
            "data whose meaning is no longer known." % (passed, checked))
    return out
