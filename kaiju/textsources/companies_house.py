"""UK: Companies House filing events (, batch world-filings). KEY-GATED.

Free key (settings key name `companies_house`), HTTP Basic with the key as the
user name and an empty password. Measured 2026-11-04 with no key: both the REST
API (`api.company-information.service.gov.uk/company/<n>`) and the streaming
API (`stream.companieshouse.gov.uk/filings`) answer 401
`{"error":"Empty Authorization header","type":"ch:service"}`; the bulk download
page (download.companieshouse.gov.uk/en_output.html) is open but its products
(the Free Company Data snapshot, monthly; accounts data) carry no filing
history, so they cannot give a filing-event timeline.

**Which product, and why.** The STREAMING `filings` feed: it covers every
company, in order, with an exact `event.published_at`, so it gives breadth that
the REST filing-history call (600 requests / 5 minutes, one company per call)
cannot. The REST `filing-history` call is kept for a named list of companies
(`rows_from_history`). Nothing here can replay the past: the stream's buffer is
short (the inventory says transient) and not measured, so HISTORY for the
episode windows is NOT available from this source; `history` raises
NotImplementedError rather than pretending.

**UNVERIFIED AGAINST A LIVE KEY.** Both layouts below are from Companies House's
developer documentation, not from a keyed response; the tests' samples are
written from it and labelled so. The keyless 401 body in
tests/fixtures/companies_house is real.

**Time.** A stream event carries `event.published_at` (ISO, no offset in the
documentation; read as UTC, which is the stream server's convention and is at
worst an hour late in British summer, never early). A REST filing-history item
has only a `date` (the filing date): the END of that day in London.

Pure ASCII by project convention.
"""

import base64
import datetime as _dt
import hashlib
import json
import zoneinfo

from .. import settings, textstore

SOURCE = "companies_house"
STREAM = "https://stream.companieshouse.gov.uk/filings"
REST = "https://api.company-information.service.gov.uk"
LONDON = zoneinfo.ZoneInfo("Europe/London")
KEY_NAME = "companies_house"
NO_KEY = ("Companies House needs a free API key: set keys.companies_house in kaiju.local.json "
          "(register at developer.company-information.service.gov.uk)")


def key():
    return settings.keys().get(KEY_NAME) or None


def auth_header(k):
    return {"Authorization": "Basic " + base64.b64encode((k + ":").encode()).decode()}


def check(body):
    """Raise on the keyless / error body instead of returning zero rows."""
    if isinstance(body, dict) and "error" in body and "items" not in body and "data" not in body:
        raise PermissionError("Companies House refused: %s (%s)" % (body.get("error"), body.get("type")))
    return body


def _row(company, item, when, now, source_note):
    tid = item.get("transaction_id") or hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:16]
    doc_id = "ch:%s:%s" % (company, tid)
    title = "Company %s: %s" % (company, item.get("description") or item.get("type") or "filing")
    doc = {
        "doc_id": doc_id, "source": SOURCE, "kind": item.get("category"),
        "url": "https://find-and-update.company-information.service.gov.uk/company/%s/filing-history/%s" % (company, tid),
        "title": title, "published_at": when, "recorded_at": now, "entity_ids": [], "language": "en",
        "chars": len(title), "content_hash": hashlib.sha256(doc_id.encode()).hexdigest(), "raw_kept": False,
        "meta": {"company_number": company, "type": item.get("type"), "category": item.get("category"),
                 "filing_date": item.get("date"), "description": item.get("description"), "via": source_note},
    }
    men = {
        "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
        "recorded_at": now, "entity_id": None, "entity_text": "company number " + company,
        "entity_type": "company", "entity_role": "subject", "what": title[:200],
        "event_type": "regulatory_filing", "modality": "announced",
        "happened_on": when.astimezone(LONDON).date().isoformat(), "effective_on": None,
        "macro_link": None, "evidence": title[:240], "confidence": "high",
        "extractor": "rule:companies_house", "extractor_version": "1",
    }
    return doc, men


def rows_from_stream(events, recorded_at=None):
    """Stream event objects (resource_kind filing-history) -> (docs, mentions)."""
    now = recorded_at or textstore._now()
    docs, mens = [], []
    for ev in events:
        check(ev)
        if ev.get("resource_kind") != "filing-history":
            continue
        company = ev["resource_uri"].split("/")[2]
        pub = ev["event"]["published_at"]
        when = _dt.datetime.fromisoformat(pub)
        when = (when if when.tzinfo else when.replace(tzinfo=_dt.timezone.utc)).astimezone(_dt.timezone.utc)
        d, m = _row(company, ev.get("data") or {}, when, now, "stream")
        docs.append(d)
        mens.append(m)
    return docs, mens


def rows_from_history(company, payload, recorded_at=None):
    """A REST `/company/<n>/filing-history` page -> (docs, mentions)."""
    now = recorded_at or textstore._now()
    check(payload)
    if "items" not in payload:
        raise ValueError("filing-history payload has no 'items'")
    docs, mens = [], []
    for it in payload["items"]:
        day = _dt.date.fromisoformat(it["date"])
        when = _dt.datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=LONDON).astimezone(_dt.timezone.utc)
        d, m = _row(company, it, when, now, "filing-history")
        docs.append(d)
        mens.append(m)
    return docs, mens


def ingest(docs, mens):
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mens)
    return len(docs)


def read_stream(seconds, k, timepoint=None, opener=None):
    """Read the filings stream for `seconds`, return (event dicts, last timepoint). Heartbeat lines are blank."""
    import time
    import urllib.request
    url = STREAM + ("?timepoint=%d" % timepoint if timepoint else "")
    req = urllib.request.Request(url, headers=dict(auth_header(k), **{"User-Agent": "kaiju"}))
    end = time.time() + seconds
    out, last = [], timepoint
    with (opener or urllib.request.urlopen)(req, timeout=30) as r:
        while time.time() < end:
            line = r.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            ev = json.loads(line)
            out.append(ev)
            last = (ev.get("event") or {}).get("timepoint", last)
    return out, last


def job_companies_house(day, known, opener=None, seconds=120):
    from .. import settings
    k = (settings.load().get("keys") or {}).get("companies_house_stream") or key()
    if not k:
        return "skipped", {"reason": NO_KEY}
    try:
        events, _ = read_stream(seconds, k, opener=opener)
    except Exception as e:
        # A REST API key is refused by the streaming service (HTTP 401, measured
        # 2026-11-05 with the owner's key: REST 200, stream 401). The stream needs
        # its own free "streaming" key from the developer hub.
        if "401" in str(e):
            return "skipped", {"reason": "the streaming API refused the key (401): it needs a Companies House "
                                         "STREAMING key, separate from the REST key; set keys.companies_house_stream"}
        raise
    docs, mens = rows_from_stream(events)
    keep = [i for i, d in enumerate(docs) if d["doc_id"] not in known]
    return "ok", {"new": ingest([docs[i] for i in keep], [mens[i] for i in keep]) if keep else 0}


def history(start, end, known=(), fetch=None, index=None):
    raise NotImplementedError("Companies House exposes no replayable history; see the module docstring")
