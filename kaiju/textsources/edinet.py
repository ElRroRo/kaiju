"""Japan: EDINET disclosure document lists, API v2 (, batch world-filings). KEY-GATED.

`api.edinet-fsa.go.jp/api/v2/documents.json?date=YYYY-MM-DD&type=2` needs a
free subscription key (settings key name `edinet`). Without one the API
answers HTTP 200 with a JSON body `{"StatusCode": 401, "message": "Access
denied due to invalid subscription key..."}` (measured 2026-11-04, both
`type=1` and `type=2`): the HTTP status is NOT the signal, the body is. So
`parse` raises on any body whose StatusCode / metadata.status is not 200
rather than returning zero rows.

**UNVERIFIED AGAINST A LIVE KEY.** The row layout below follows EDINET's API
specification (v2); no real response with documents could be fetched without a
key, so the test fixture for the row shape is written from the specification
and is labelled so. The keyless 401 body in tests/fixtures/edinet is real.
The first run with a key must be checked against that spec before trust.

**One document per filing**: filer, EDINET code, securities code, form,
description and the API link. No document body (a ZIP/PDF per `docID`, fetched
on request with `/documents/{docID}?type=2`). EDINET keeps about ten years.

**Time.** `submitDateTime` is "YYYY-MM-DD HH:MM" in Japan time (JST, UTC+9, no
DST), exact to the minute; converted to UTC. A row without it counts at the
END of its list date, JST.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import urllib.parse
import zoneinfo

from .. import settings, textstore

SOURCE = "edinet"
API = "https://api.edinet-fsa.go.jp/api/v2/documents.json"
JST = zoneinfo.ZoneInfo("Asia/Tokyo")
KEY_NAME = "edinet"
NO_KEY = "EDINET needs a free subscription key: set keys.edinet in kaiju.local.json (register at api-portal.edinet-fsa.go.jp)"


def key():
    return settings.keys().get(KEY_NAME) or None


def parse(body):
    """Response JSON -> list of result dicts. Raises on an auth/error body or a changed shape."""
    if not isinstance(body, dict):
        raise ValueError("EDINET body is not an object")
    if "StatusCode" in body and body["StatusCode"] != 200:
        raise PermissionError("EDINET refused: %s %s" % (body.get("StatusCode"), body.get("message")))
    meta = body.get("metadata")
    if not isinstance(meta, dict) or "results" not in body:
        raise ValueError("EDINET body has no metadata/results: %r" % (list(body)[:5],))
    if str(meta.get("status")) != "200":
        raise ValueError("EDINET metadata status %s: %s" % (meta.get("status"), meta.get("message")))
    res = body["results"] or []
    n = (meta.get("resultset") or {}).get("count")
    if n is not None and n != len(res):
        raise ValueError("EDINET resultset.count %s but %d results" % (n, len(res)))
    return [r for r in res if r.get("docID")]


def rows_for(results, list_date, index=None, recorded_at=None):
    now = recorded_at or textstore._now()
    eod = _dt.datetime(list_date.year, list_date.month, list_date.day, 23, 59, 59, tzinfo=JST)
    docs, mentions = [], []
    for r in results:
        if r.get("submitDateTime"):
            when = _dt.datetime.strptime(r["submitDateTime"], "%Y-%m-%d %H:%M").replace(tzinfo=JST)
        else:
            when = eod
        when = when.astimezone(_dt.timezone.utc)
        doc_id = "edinet:" + r["docID"]
        name = r.get("filerName")
        ent = index.resolve(name, country="JP")[0] if index is not None else None
        title = "%s: %s" % (name, r.get("docDescription") or r.get("docTypeCode") or "filing")
        docs.append({
            "doc_id": doc_id, "source": SOURCE, "kind": r.get("docTypeCode"),
            "url": "https://api.edinet-fsa.go.jp/api/v2/documents/%s?type=2" % r["docID"],
            "title": title, "published_at": when, "recorded_at": now, "entity_ids": [ent] if ent else [],
            "language": "ja", "chars": len(title), "content_hash": hashlib.sha256(doc_id.encode()).hexdigest(),
            "raw_kept": False,
            "meta": {"edinet_code": r.get("edinetCode"), "sec_code": r.get("secCode"), "jcn": r.get("JCN"),
                     "form_code": r.get("formCode"), "ordinance_code": r.get("ordinanceCode"),
                     "period_start": r.get("periodStart"), "period_end": r.get("periodEnd"),
                     "withdrawal": r.get("withdrawalStatus"), "xbrl": r.get("xbrlFlag"), "pdf": r.get("pdfFlag")},
        })
        mentions.append({
            "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
            "recorded_at": now, "entity_id": ent, "entity_text": name, "entity_type": "company",
            "entity_role": "subject", "what": title[:200], "event_type": "regulatory_filing",
            "modality": "announced", "happened_on": when.astimezone(JST).date().isoformat(),
            "effective_on": None, "macro_link": None, "evidence": title[:240], "confidence": "high",
            "extractor": "rule:edinet", "extractor_version": "1",
        })
    return docs, mentions


def ingest(results, list_date, index=None):
    docs, mentions = rows_for(results, list_date, index=index)
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


def fetch_day(day, k, fetch=None):
    url = API + "?" + urllib.parse.urlencode({"date": day.isoformat(), "type": 2, "Subscription-Key": k})
    if fetch is not None:
        return parse(fetch(url))
    from .. import net
    return parse(net.get_json(url)[0])


def job_edinet(day, known, fetch=None, index=None):
    k = key()
    if not k:
        return "skipped", {"reason": NO_KEY}
    if index is None:
        from .. import spine
        index = spine.load_index()
    results = [r for r in fetch_day(day, k, fetch=fetch) if "edinet:" + r["docID"] not in known]
    return "ok", {"new": ingest(results, day, index=index) if results else 0}


def history(start, end, known=(), fetch=None, index=None):
    """One list call per calendar day (weekends return empty lists). Skips cleanly with no key."""
    k = key()
    if not k:
        return {"new": 0, "seen": 0, "errors": [], "skipped": NO_KEY}
    new = seen = 0
    errors = []
    d = start
    while d <= end:
        try:
            got = fetch_day(d, k, fetch=fetch)
            seen += len(got)
            rows = [r for r in got if "edinet:" + r["docID"] not in known]
            new += ingest(rows, d, index=index) if rows else 0
        except PermissionError:
            raise
        except Exception as e:      # one bad day must not stop the range
            errors.append("%s: %s" % (d, e))
        d += _dt.timedelta(days=1)
    return {"new": new, "seen": seen, "errors": errors}
