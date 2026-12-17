"""USPTO granted patents as documents (batch us-events).

KEY-GATED, and built WITHOUT a live response. Findings from 2026-11-05:

- **PatentsView is gone.** `search.patentsview.org` and `data.patentsview.org` no
  longer resolve (DNS: "Name or service not known"; `bulkdata.uspto.gov` also
  fails), and the S3 download bucket answers 403 AccessDenied. `patentsview.org`
  itself now serves the USPTO Open Data Portal (ODP) page, so PatentsView's
  data and API moved to ODP.
- **ODP needs a key.** `https://api.uspto.gov/api/v1/patent/applications/search`
  answers HTTP 401 `{"message":"Unauthorized"}` with no key. The key is free
  (data.uspto.gov, ID.me sign-in) and goes in the `X-API-KEY` header.

So without `keys.uspto` this source SKIPS (`MissingKey`, "skipped"), never
fails and never returns an empty success. The request shape (`q`, `rangeFilters`,
`offset`, `limit`) and the response fields below follow the ODP "patent file
wrapper search" documentation as recalled when this was written and are **not
verified against a live answer**; the test fixture is documentation-shaped, not a
real response (stated in the test file). The first run with a key must be read by
a person before the source is trusted.

**Volume warning, not measured.** Granted utility patents run to the hundreds of
thousands a year, in weekly Tuesday batches. With a spine index, `history` keeps
only patents whose first applicant resolves to a company in the entity spine
(`only_resolved=True`); without one it keeps every patent.

**One document per granted patent**, id `uspto:<patent number>`: title, first
applicant (assignee), grant date, application number, link to the patent. Claims
and full text stay at the USPTO.

**Time.** Patents issue on Tuesdays and `grantDate` is a calendar day with no
time (the Official Gazette is out at 12:00 ET). Kaiju dates it at the END of that
New York day: late, never early.

**Mentions by rule.** One per patent: `patent_granted`, entity the first applicant.

Pure ASCII by project convention.
"""

import datetime as _dt
import re
import urllib.parse

from .. import net
from . import eventdocs
from .apikeyed import MissingKey, strict_key_for
from .fed import end_of_day

SOURCE = "uspto"
API = "https://api.uspto.gov/api/v1/patent/applications/search"
PAGE = 100
EXTRACTOR = "rule:uspto-grant"


def check_payload(payload):
    if not isinstance(payload, dict) or "patentFileWrapperDataBag" not in payload:
        raise ValueError("USPTO ODP payload has no patentFileWrapperDataBag: %r" % (list(payload or {})[:5],))
    return payload


def patent_number(rec):
    m = rec.get("applicationMetaData", {})
    n = re.sub(r"[^0-9A-Za-z]", "", str(m.get("patentNumber") or ""))
    if not n:
        raise ValueError("ODP record %s has no patentNumber" % rec.get("applicationNumberText"))
    return n


def rows_for(records, index=None, recorded_at=None, only_resolved=False):
    from .. import textstore
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in records:
        m = r["applicationMetaData"]
        num = patent_number(r)
        applicant = (m.get("firstApplicantName") or "").strip()
        ent = eventdocs.resolve_name(index, applicant, country="us")
        if only_resolved and index is not None and not ent:
            continue
        gd = m.get("grantDate")
        if not gd:
            raise ValueError("patent %s has no grantDate" % num)
        day = _dt.date.fromisoformat(gd[:10])
        when = end_of_day(day)
        did = "uspto:" + num
        title = "%s: %s" % (applicant or "unknown applicant", (m.get("inventionTitle") or num).strip())
        docs.append(eventdocs.doc_row(
            did, SOURCE, "patent_grant", "https://patents.google.com/patent/US%s" % num, title, when, now,
            entity_ids=[ent], summary=m.get("inventionTitle") or "",
            meta={"patent_number": num, "application": r.get("applicationNumberText"), "applicant": applicant,
                  "grant_date": day.isoformat(), "filing_date": m.get("filingDate"),
                  "status": m.get("applicationStatusDescriptionText")}))
        mentions.append(eventdocs.mention_row(
            did, SOURCE, when, now, ent, applicant, "company", title, "patent_granted", EXTRACTOR,
            happened_on=day.isoformat(), evidence=m.get("inventionTitle") or title, confidence="high"))
    return docs, mentions


def ingest(records, index=None, only_resolved=False):
    docs, mentions = rows_for(records, index=index, only_resolved=only_resolved)
    return eventdocs.ingest_rows(docs, mentions)


def fetch_day(day, fetch=None):
    """Every patent granted on `day` (a Tuesday; other days are empty), paged by offset."""
    def default(url):
        return net.get_json(url, headers={"X-API-KEY": strict_key_for("uspto")})[0]
    fetch = fetch or default
    out, offset = [], 0
    while True:
        q = [("q", "applicationMetaData.patentNumber:*"),
             ("rangeFilters", "applicationMetaData.grantDate %s:%s" % (day.isoformat(), day.isoformat())),
             ("offset", offset), ("limit", PAGE)]
        payload = check_payload(fetch(API + "?" + urllib.parse.urlencode(q)))
        got = payload["patentFileWrapperDataBag"]
        out += got
        total = int(payload.get("count") or 0)
        offset += PAGE
        if not got or offset >= total:
            break
    if payload.get("count") is not None and len(out) != int(payload["count"]):
        raise ValueError("USPTO %s: %d of %d patents came back" % (day, len(out), int(payload["count"])))
    return out


def history(start, end, known=(), fetch=None, index=None, only_resolved=True):
    """Fill [start, end]; only Tuesdays are asked (patents issue then). Raises MissingKey with no key."""
    if fetch is None:
        strict_key_for("uspto")
    known, new, seen, errors = set(known), 0, 0, []
    day = start
    while day <= end:
        if day.weekday() == 1:
            try:
                recs = fetch_day(day, fetch=fetch)
                seen += len(recs)
                rows = [r for r in recs if "uspto:" + patent_number(r) not in known]
                new += ingest(rows, index=index, only_resolved=only_resolved) if rows else 0
            except MissingKey:
                raise
            except Exception as e:
                errors.append("%s: %s" % (day, str(e)[:120]))
        day += _dt.timedelta(days=1)
    return {"new": new, "seen": seen, "errors": errors}


def job_uspto(day, known, fetch=None, index=None):
    if index is None and fetch is None:
        from .. import spine
        index = spine.load_index()
    try:
        res = history(day, day, known=known, fetch=fetch, index=index)
    except MissingKey as e:
        return "skipped", {"reason": str(e)}
    return ("ok" if not res["errors"] else "partial"), {"new": res["new"], "errors": len(res["errors"])}
