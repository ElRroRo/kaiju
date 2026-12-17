"""European Parliament adopted texts (batch world-rest). Tier A.

The Open Data API v2 at `data.europarl.europa.eu/api/v2`, keyless. Licence,
quoted from the API's own OpenAPI description on 2026-11-05: "CC BY 4.0 -
Attribution 4.0 International"; its stated limit is "Maximum number of requests
500 in 5min".

**What is stored.** One document per ADOPTED TEXT (`/adopted-texts`, work type
TEXT_ADOPTED: a resolution or legislative position the plenary voted), English
title, the plenary's own sitting date, the report it adopts (`adopts`, e.g.
A-9-2020-0308) and its EuroVoc subjects. No full text: every text has a stable
address on europarl.europa.eu and the summary is the title.

**What is not stored, and why (measured 2026-11-05).** `/plenary-documents`
(committee reports, motions) lists identifiers only: the list view carries no
date, and its `sitting-date` / `sitting-date-end` filter is ignored (a March 2020
request returned A-10-2024-0001 first). Dating one needs one request per
document, so the adopted text, which names its report in `meta.adopts`, is the
unit here.

**History depth (measured, count of English adopted texts per `year`).**
2009: 1, 2010: 0, 2011: 6, 2012: 0, 2013: 1, 2014: 115, 2015: 476 and then
350 to 550 a year to 2026. So the API is thin before 2014: of the five episode
windows only 2020-03 and 2022-06 are covered (4 texts dated March 2020).

**Time (the choice).** `document_date` is the sitting day of the vote, a date.
The manifestations carry `issued`, the instant the file was put online; for
recent texts that is days after the vote (a 2020-03-26 text: 2020-03-31T12:55
+02:00). For old texts `issued` is the bulk re-import date (2024-10-29 for 2011
texts) and is useless. Rule: `published_at` is the `issued` instant when it lies
0 to 90 days after the sitting day, otherwise the END of the sitting day in
Brussels (late, never early, for the file; the vote itself was public that day).

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import urllib.parse
import zoneinfo

from . import cbcommon as cb
from .. import textstore

SOURCE = "europarl"
API = "https://data.europarl.europa.eu/api/v2/adopted-texts"
PAGE = 100
BRUSSELS = zoneinfo.ZoneInfo("Europe/Brussels")
ISSUED_WINDOW_DAYS = 90
ENTITY_TEXT = "European Parliament"


def _en(d):
    if isinstance(d, dict):
        return d.get("en")
    return d


def _issued(item):
    best = None
    for ex in item.get("is_realized_by") or []:
        if not isinstance(ex, dict):
            continue                    # a plain URI (some 2022 records)
        for m in ex.get("is_embodied_by") or []:
            if not isinstance(m, dict):
                continue
            s = _date_str(m.get("issued"))
            if s:
                t = _dt.datetime.fromisoformat(s)
                if t.tzinfo is None:
                    t = t.replace(tzinfo=BRUSSELS)
                t = t.astimezone(_dt.timezone.utc)
                best = t if best is None or t < best else best
    return best


def _date_str(v):
    """document_date / issued as a string: some 2022 records give a list
    (live backfill 2026-11-05: TypeError in fromisoformat)."""
    if isinstance(v, list):
        v = next((x for x in v if x), None)
    if isinstance(v, dict):
        v = v.get("@value") or v.get("value")
    return str(v) if v else None


def parse(payload):
    """API payload -> list of dicts. Raises on a payload without `data`, or an item without id or date."""
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError("European Parliament payload has no 'data': %r" % (list(payload or {})[:5],))
    out = []
    for it in payload["data"]:
        if not it.get("id") or not it.get("document_date"):
            raise ValueError("adopted text without id or document_date: %r" % (sorted(it)[:6],))
        title = _en(it.get("title_dcterms"))
        official = None
        for ex in it.get("is_realized_by") or []:
            # Some 2022 records list a plain URI here instead of an object
            # (live backfill 2026-11-05: AttributeError on str.get).
            if not isinstance(ex, dict):
                continue
            if str(ex.get("language", "")).endswith("/ENG"):
                title = title or _en(ex.get("title"))
                official = _en(ex.get("title_alternative"))
        out.append({"id": it["id"], "identifier": it.get("identifier"), "label": it.get("label"),
                    "date": _dt.date.fromisoformat(_date_str(it["document_date"])[:10]), "title": title or it.get("identifier") or it["id"],
                    "official_title": official, "adopts": it.get("adopts") or [], "term": it.get("parliamentary_term"),
                    "eurovoc": [x.rsplit("/", 1)[-1] for x in (it.get("is_about") or [])], "issued": _issued(it)})
    return out


def published_at(item):
    eod = cb.end_of_day(item["date"], BRUSSELS)
    iss = item["issued"]
    if iss is not None and item["date"] <= iss.astimezone(BRUSSELS).date() <= item["date"] + _dt.timedelta(days=ISSUED_WINDOW_DAYS):
        return iss
    return eod


def doc_id(item):
    return "europarl:" + item["id"].rsplit("/", 1)[-1]


def rows_for(items, recorded_at=None):
    docs, mentions = [], []
    for it in items:
        when = published_at(it)
        ident = it["id"].rsplit("/", 1)[-1]
        url = "https://www.europarl.europa.eu/doceo/document/%s_EN.html" % ident
        d = cb.doc_row(SOURCE, doc_id(it), "adopted_text", url, it["title"], when, None, None, keep_text=False,
                       recorded_at=recorded_at,
                       meta={"identifier": it["identifier"], "label": it["label"], "sitting_date": it["date"].isoformat(),
                             "official_title": it["official_title"], "adopts": it["adopts"], "term": it["term"],
                             "eurovoc": it["eurovoc"], "file_issued": it["issued"].isoformat() if it["issued"] else None,
                             "time_basis": "issued" if when != cb.end_of_day(it["date"], BRUSSELS) else "end_of_day_brussels"})
        docs.append(d)
        m = cb.mention_row(d, None, ENTITY_TEXT, "European Parliament adopted: " + it["title"], "legislative_act",
                           "rule:europarl", evidence=it["official_title"] or it["title"], happened_on=it["date"].isoformat())
        m["entity_type"] = "legislature"
        mentions.append(m)
    return docs, mentions


def ingest(items):
    docs, mentions = rows_for(items)
    return cb.store(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _get(url, fetch=None):
    if fetch is not None:
        return fetch(url)
    from .. import net
    body, meta = net.get(url, accept="application/ld+json")
    if not body:                      # HTTP 204: nothing in that window
        return {"data": []}
    return json.loads(body)


def fetch_range(start, end, fetch=None):
    out, off = [], 0
    while True:
        q = {"language": "en", "sitting-date": start.isoformat(), "sitting-date-end": end.isoformat(),
             "limit": PAGE, "offset": off, "format": "application/ld+json"}
        got = parse(_get(API + "?" + urllib.parse.urlencode(q), fetch))
        out += got
        if len(got) < PAGE:
            return out
        off += PAGE


def history(start, end, known=(), fetch=None, step_days=180):
    """Fill start..end (sitting dates). Returns counts. An empty window is a real answer (HTTP 204)."""
    items, a = [], start
    while a <= end:
        b = min(end, a + _dt.timedelta(days=step_days - 1))
        items += [i for i in fetch_range(a, b, fetch) if doc_id(i) not in known]
        a = b + _dt.timedelta(days=1)
    seen, uniq = set(), []
    for i in items:
        if i["id"] not in seen:
            seen.add(i["id"])
            uniq.append(i)
    n = ingest(uniq) if uniq else 0
    return {"new": n, "seen": len(items), "errors": [], "first": min((i["date"] for i in uniq), default=None),
            "last": max((i["date"] for i in uniq), default=None)}


def job_europarl(day, known, fetch=None, lookback_days=21):
    """Capture-job shape. Texts appear days after the vote, so the last `lookback_days` are re-read."""
    res = history(day - _dt.timedelta(days=lookback_days), day, known=known, fetch=fetch)
    return "ok", {"new": res["new"]}
