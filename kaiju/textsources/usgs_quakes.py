"""USGS significant earthquakes (batch us-events).

Keyless FDSN event API (`earthquake.usgs.gov/fdsnws/event/1/query`, GeoJSON), US
government work in the public domain. Verified live 2026-11-05 with the `count`
endpoint: 137 events of magnitude 6 or more in 2001, 154 in 1990, 121 in 2020,
and 73 in March 2011 alone (the Tohoku sequence).

**What counts as significant.** Magnitude 6 or more, **or** a PAGER impact alert
of yellow, orange or red on a smaller quake (14 such events in 2020; PAGER
alerts exist only for recent years, so 2001 has magnitude events only: its
yellow, orange and red counts are 0 in the API). Green alerts are left out.
`eventtype=earthquake` excludes explosions and quarry blasts.

**One document per event**, id `usgs:<event id>` (e.g. `usgs:official20110311054624120_30`):
title "M 9.1 - 2011 Great Tohoku Earthquake, Japan", place, magnitude, depth,
PAGER alert, tsunami flag, `sig` (USGS's significance score), felt reports, a
link to the event page. Coordinates are kept (the concept map can place it).

**Time.** The API gives the ORIGIN time (exact, UTC), not the time USGS first
published the event; M6+ events appear within minutes, but a PAGER alert can
arrive later. Kaiju therefore dates publication **24 hours after the origin
time**: late, never early. `happened_on` carries the origin date. The record's
`updated` field changes whenever USGS revises it and is not used. Magnitude and
alert are the CURRENT values at fetch time (USGS revises magnitudes), which the
text store records in `recorded_at`.

**Mentions by rule.** One per event: `earthquake` with the entity text set to the
place string; no entity id (places are not in the spine). The country is the
text after the last comma of `place`, kept in `meta.region`.

Pure ASCII by project convention.
"""

import datetime as _dt
import re
import urllib.parse

from .. import net
from . import eventdocs

SOURCE = "usgs_quakes"
API = "https://earthquake.usgs.gov/fdsnws/event/1/query"
EXTRACTOR = "rule:usgs-mag-alert"
PUBLISH_LAG = _dt.timedelta(hours=24)
QUERIES = (
    {"minmagnitude": "6"},
    {"alertlevel": "yellow", "maxmagnitude": "5.99"},
    {"alertlevel": "orange", "maxmagnitude": "5.99"},
    {"alertlevel": "red", "maxmagnitude": "5.99"},
)
MAX_EVENTS = 20000          # the API's own cap per query


def check_payload(payload):
    if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection" or "features" not in payload:
        raise ValueError("USGS payload is not a GeoJSON FeatureCollection: %r" % (list(payload or {})[:5],))
    return payload


def origin(feature):
    ms = feature["properties"].get("time")
    if not isinstance(ms, (int, float)):
        raise ValueError("USGS event %s has no origin time" % feature.get("id"))
    return _dt.datetime.fromtimestamp(ms / 1000.0, _dt.timezone.utc)


def rows_for(features, recorded_at=None):
    """GeoJSON features -> (document rows, mention rows)."""
    from .. import textstore
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for f in features:
        p = f["properties"]
        t0 = origin(f)
        when = t0 + PUBLISH_LAG
        did = "usgs:" + f["id"]
        place = (p.get("place") or "").strip()
        title = p.get("title") or ("M %s - %s" % (p.get("mag"), place))
        lon, lat, depth = (list(f.get("geometry", {}).get("coordinates") or [None, None, None]) + [None] * 3)[:3]
        region = place.rsplit(",", 1)[-1].strip() if "," in place else None
        summary = "%s; depth %s km; PAGER alert %s; tsunami flag %s" % (title, depth, p.get("alert") or "none",
                                                                       p.get("tsunami"))
        docs.append(eventdocs.doc_row(
            did, SOURCE, "earthquake", p.get("url") or ("https://earthquake.usgs.gov/earthquakes/eventpage/" + f["id"]),
            title, when, now, summary=summary,
            meta={"mag": p.get("mag"), "mag_type": p.get("magType"), "place": place, "region": region,
                  "alert": p.get("alert"), "tsunami": p.get("tsunami"), "sig": p.get("sig"), "felt": p.get("felt"),
                  "mmi": p.get("mmi"), "status": p.get("status"), "lat": lat, "lon": lon, "depth_km": depth,
                  "origin_time": t0.isoformat()}))
        mentions.append(eventdocs.mention_row(
            did, SOURCE, when, now, None, place or "unknown place", "place", title, "earthquake", EXTRACTOR,
            happened_on=t0.date().isoformat(), evidence=summary, confidence="high"))
    return docs, mentions


def ingest(features):
    docs, mentions = rows_for(features)
    return eventdocs.ingest_rows(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _url(extra, start, end):
    q = {"format": "geojson", "eventtype": "earthquake", "orderby": "time-asc",
         "starttime": start.isoformat(), "endtime": (end + _dt.timedelta(days=1)).isoformat()}
    q.update(extra)
    return API + "?" + urllib.parse.urlencode(q)


def fetch_window(start, end, fetch=None):
    """Significant events with an origin time in [start, end] (UTC days), de-duplicated across the queries."""
    fetch = fetch or (lambda url: net.get_json(url)[0])
    seen, out = set(), []
    for extra in QUERIES:
        payload = check_payload(fetch(_url(extra, start, end)))
        feats = payload["features"]
        if len(feats) >= MAX_EVENTS:
            raise ValueError("USGS %s..%s: %d events reach the API cap" % (start, end, len(feats)))
        for f in feats:
            if f["id"] not in seen:
                seen.add(f["id"])
                out.append(f)
    return out


def history(start, end, known=(), fetch=None, index=None, visible_by=None):
    """Fill [start, end] (origin days, UTC), one month at a time. Returns counts. With `visible_by`, an event
    whose dated publication (origin + 24 h) is later than that instant is left for a later run, so a stored
    document is never recorded before it counts as public."""
    known, new, seen, errors = set(known), 0, 0, []
    for a, b in eventdocs.month_chunks(start, end, days=31):
        try:
            feats = fetch_window(a, b, fetch=fetch)
        except Exception as e:
            errors.append("%s..%s: %s" % (a, b, str(e)[:120]))
            continue
        seen += len(feats)
        rows = [f for f in feats if "usgs:" + f["id"] not in known
                and (visible_by is None or origin(f) + PUBLISH_LAG <= visible_by)]
        new += ingest(rows) if rows else 0
    return {"new": new, "seen": seen, "errors": errors}


def job_usgs_quakes(day, known, fetch=None, index=None):
    """Origins from the last three UTC days that are already past their 24 h lag; the rest are left for
    tomorrow's run (ids already stored are skipped)."""
    res = history(day - _dt.timedelta(days=2), day, known=known, fetch=fetch,
                  visible_by=_dt.datetime.now(_dt.timezone.utc))
    return ("ok" if not res["errors"] else "partial"), {"new": res["new"], "seen": res["seen"],
                                                        "errors": len(res["errors"])}
