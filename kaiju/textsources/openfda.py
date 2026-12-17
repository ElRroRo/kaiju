"""openFDA enforcement reports (recalls): drug, device and food (batch us-events).

Keyless JSON API (`api.fda.gov/{drug,device,food}/enforcement.json`), CC0 data.
Verified live 2026-11-05: the three endpoints each start at report_date
**2012-06-20** (so the 2001-06, 2008-09 and 2011-08 episodes have no recall text
here: that is the source's start, not a failed fetch) and held 18,076 drug,
40,450 device and 29,586 food records. Keyless limits (open.fda.gov/apis/
authentication): 240 requests a minute and 1,000 a day per IP; Kaiju asks at
most one request a second (host spacing) and one request answers up to 1,000
records, so a month of all three endpoints is about 6 requests. `skip` is
capped at 25,000, so ranges are cut into 31-day windows.

**One document per recall number** (the FDA's recall_number, e.g. D-0960-2020):
firm, product (first 160 characters in the title, the rest in `meta`), reason,
classification (Class I is the most serious), status, state and country. The
reason text stays in the document (700 characters); the full record stays at the
API and is not copied.

**Time.** `report_date` is the Wednesday of the weekly Enforcement Report in
which the FDA published the recall. No time of day is given, so a record counts
as public at the END of its report_date in New York: late, never early.
(`center_classification_date` and `recall_initiation_date` are earlier and are
NOT used as the publication time.)

**Empty is not failure, but silence is.** An empty window answers HTTP 404
`NOT_FOUND` ("No matches found!"). A single day or week can legitimately be
empty (reports are weekly); a window of 14 days or more that is empty on every
endpoint raises, because the FDA publishes every week.

**Mentions by rule.** One per recall; the event type carries the class
(`product_recall_class_i/ii/iii`), the entity is the recalling firm, resolved
by the spine only on a unique name.

Pure ASCII by project convention.
"""

import datetime as _dt
import re
import urllib.parse

from .. import net
from . import eventdocs
from .fed import end_of_day

SOURCE = "openfda"
BASE = "https://api.fda.gov/%s/enforcement.json"
KINDS = ("drug", "device", "food")
LIMIT = 1000
SKIP_MAX = 25000
EXTRACTOR = "rule:openfda-class"
FIRST_REPORT = _dt.date(2012, 6, 20)


def parse_date(s):
    """'20200311' -> date."""
    if not re.fullmatch(r"\d{8}", str(s or "")):
        raise ValueError("openFDA report_date is not YYYYMMDD: %r" % (s,))
    return _dt.date(int(s[:4]), int(s[4:6]), int(s[6:]))


def check_payload(payload):
    if not isinstance(payload, dict) or "results" not in payload or "meta" not in payload:
        raise ValueError("openFDA payload has no results/meta: %r" % (list(payload or {})[:5],))
    return payload


def event_type(rec):
    cls = (rec.get("classification") or "").strip().lower()
    m = re.fullmatch(r"class (i{1,3})", cls)
    return "product_recall_class_" + m.group(1) if m else "product_recall"


def doc_id_for(kind, rec):
    return "openfda:%s:%s" % (kind, rec["recall_number"])


def rows_for(records, index=None, recorded_at=None):
    """[(kind, record), ...] -> (document rows, mention rows)."""
    from .. import namelink, textstore
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for kind, r in records:
        when = end_of_day(parse_date(r.get("report_date")))
        did = doc_id_for(kind, r)
        firm = (r.get("recalling_firm") or "").strip()
        prod = re.sub(r"\s+", " ", r.get("product_description") or "").strip()
        reason = re.sub(r"\s+", " ", r.get("reason_for_recall") or "").strip()
        title = ("%s: %s" % (firm, prod[:160])).strip(": ")
        meta = {"firm": firm, "classification": r.get("classification"), "status": r.get("status"),
                "state": r.get("state"), "country": r.get("country"), "product_type": r.get("product_type"),
                "recall_number": r.get("recall_number"), "event_id": r.get("event_id"),
                "voluntary_mandated": r.get("voluntary_mandated"), "report_date": r.get("report_date"),
                "recall_initiation_date": r.get("recall_initiation_date"),
                "distribution": (r.get("distribution_pattern") or "")[:200]}
        linked = namelink.link_document(SOURCE, title, meta, index, kind="recall_" + kind, when=when)
        ent = linked["primary_entity_id"]
        docs.append(eventdocs.doc_row(
            did, SOURCE, "recall_" + kind,
            "https://api.fda.gov/%s/enforcement.json?search=recall_number:%s" % (kind, urllib.parse.quote('"%s"' % r["recall_number"])),
            title, when, now, entity_ids=linked["entity_ids"], summary=reason, meta=meta))
        init = r.get("recall_initiation_date")
        mentions.append(eventdocs.mention_row(
            did, SOURCE, when, now, ent, firm, "company", "%s: %s" % (firm, reason[:150]), event_type(r), EXTRACTOR,
            happened_on=parse_date(init).isoformat() if init and re.fullmatch(r"\d{8}", init) else None,
            evidence=reason or title, confidence="medium"))
    return docs, mentions


def ingest(records, index=None):
    docs, mentions = rows_for(records, index=index)
    return eventdocs.ingest_rows(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _url(kind, start, end, skip):
    q = "search=report_date:[%s+TO+%s]&limit=%d&skip=%d&sort=report_date:asc" % (
        start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), LIMIT, skip)
    return BASE % kind + "?" + q


def fetch_window(kind, start, end, fetch=None):
    """Every enforcement record of one kind with report_date in [start, end] (<= 31 days).
    Returns [] on openFDA's 404 'no matches'. Checks the count against what came back."""
    def default(url):
        return net.get_json(url)[0]
    fetch = fetch or default
    out, skip, total = [], 0, None
    while True:
        try:
            payload = check_payload(fetch(_url(kind, start, end, skip)))
        except net.NetError as e:
            if e.status == 404 and skip == 0:
                return []
            raise
        total = int(payload["meta"]["results"]["total"])
        out += payload["results"]
        skip += LIMIT
        if skip >= total or not payload["results"]:
            break
        if skip > SKIP_MAX:
            raise ValueError("openFDA %s %s..%s: %d records pass the skip cap" % (kind, start, end, total))
    if len(out) != total:
        raise ValueError("openFDA %s %s..%s: %d of %d records came back" % (kind, start, end, len(out), total))
    return out


def history(start, end, known=(), fetch=None, index=None):
    """Fill [start, end] (report dates; nothing exists before 2012-06-20). Returns counts."""
    known, new, seen, errors = set(known), 0, 0, []
    start = max(start, FIRST_REPORT)
    if start > end:
        return {"new": 0, "seen": 0, "errors": [], "note": "before_source"}
    for a, b in eventdocs.month_chunks(start, end):
        got = 0
        for kind in KINDS:
            try:
                recs = fetch_window(kind, a, b, fetch=fetch)
            except Exception as e:
                errors.append("%s %s..%s: %s" % (kind, a, b, str(e)[:120]))
                continue
            got += len(recs)
            seen += len(recs)
            rows = [(kind, r) for r in recs if doc_id_for(kind, r) not in known]
            new += ingest(rows, index=index) if rows else 0
        if got == 0 and not errors and (b - a).days >= 13:
            errors.append("%s..%s: no recall on any endpoint in %d days; the FDA reports weekly"
                          % (a, b, (b - a).days + 1))
    return {"new": new, "seen": seen, "errors": errors}


def job_openfda(day, known, fetch=None, index=None):
    """The day's enforcement records (non-empty only on report Wednesdays)."""
    if index is None:
        from .. import spine
        index = spine.load_index()
    res = history(day, day, known=known, fetch=fetch, index=index)
    return ("ok" if not res["errors"] else "partial"), {"new": res["new"], "seen": res["seen"],
                                                        "errors": len(res["errors"])}
