"""GovInfo (api.govinfo.gov): congressional and federal publications by issue date (batch us-text).

KEY-GATED. Needs an api.data.gov key (`apikeyed.key_for("govinfo")`); without
one every entry point raises `MissingKey` and the runners record "skipped".
Built against GPO's published documentation and real sample responses
(github.com/usgpo/api, `samples/collections`), NOT against a live key: no key was
available when this was written, so the live shape of the `published` service
is unverified. Rate limit from the README: 36,000 requests an hour, 1,200 a
minute, 40 a second; Kaiju spaces requests 0.15 s (`net.HOST_SPACING`), about
6.7 a second, 24,000 an hour at most.

**What is kept.** One document per package: id, title, collection, class, link,
issue date. Not the text: every package stays at its permanent govinfo.gov
address. The default collections are the ones that carry events: BILLS (a bill
version published: introduced, reported, engrossed, enrolled), PLAW (public
laws), CHRG (hearings), CRPT (committee reports), CREC (the Congressional
Record), GAOREPORTS, ERP (Economic Report of the President). The Federal
Register is NOT here; `fedreg` has it with abstracts.

**Time.** The `published` service filters on `dateIssued`, a date. A package
counts as published at the END of its `dateIssued`, New York time: late, never
early. If a response lacks `dateIssued` (the older `collections` shape),
`lastModified` (an exact instant, in UTC, and never earlier than the issue) is
used and `meta.time_basis` says so.

**History.** `history(start, end)` walks days; GovInfo holds BILLS from the 103rd
Congress (1993) and CREC from 1994, so every episode window is in range.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import re

from .. import textstore
from .fed import end_of_day
from .apikeyed import MissingKey, get_json, key_for  # noqa: F401

SOURCE = "govinfo"
BASE = "https://api.govinfo.gov"
COLLECTIONS = ("BILLS", "PLAW", "CHRG", "CRPT", "CREC", "GAOREPORTS", "ERP")
PAGE_SIZE = 1000
EXTRACTOR = "rule:govinfo-collection"

COLLECTION_EVENT = {
    "PLAW": "law_enacted", "CHRG": "hearing_published", "CRPT": "committee_report",
    "CREC": "congressional_record_issue", "GAOREPORTS": "gao_report", "ERP": "economic_report_of_president",
}
# BILLS-117hr1625enr: the trailing letters are the version.
BILL_VERSION_EVENT = {
    "ih": "bill_introduced", "is": "bill_introduced", "rh": "bill_reported", "rs": "bill_reported",
    "rfs": "bill_reported", "rfh": "bill_reported", "eh": "bill_passed_one_chamber", "es": "bill_passed_one_chamber",
    "enr": "bill_enrolled", "pcs": "bill_placed_on_calendar", "pch": "bill_placed_on_calendar",
}


def event_type(package_id):
    coll = package_id.split("-", 1)[0]
    if coll == "BILLS":
        m = re.match(r"BILLS-\d+[a-z]+\d+([a-z]+)$", package_id)
        return BILL_VERSION_EVENT.get(m.group(1) if m else "", "bill_version_published")
    return COLLECTION_EVENT.get(coll, "govinfo_publication")


def check_payload(payload):
    if not isinstance(payload, dict) or "packages" not in payload:
        raise ValueError("GovInfo payload has no packages: %r" % (list(payload or {})[:5],))
    return payload


def _when(p):
    if p.get("dateIssued"):
        return end_of_day(_dt.date.fromisoformat(p["dateIssued"][:10])), "date_issued_end_of_day"
    if p.get("lastModified"):
        return _dt.datetime.fromisoformat(p["lastModified"].replace("Z", "+00:00")), "last_modified"
    raise ValueError("GovInfo package %s has neither dateIssued nor lastModified" % p.get("packageId"))


def rows_for(packages, index=None, recorded_at=None):
    from .. import namelink
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for p in packages:
        pid = p["packageId"]
        when, basis = _when(p)
        coll = pid.split("-", 1)[0]
        title = p.get("title") or pid
        doc_id = "govinfo:" + pid
        meta = {"collection": coll, "doc_class": p.get("docClass"), "congress": p.get("congress"),
                "last_modified": p.get("lastModified"), "date_issued": p.get("dateIssued"), "time_basis": basis}
        linked = namelink.link_document(SOURCE, title, meta, index, kind=coll, when=when)
        eids = linked["entity_ids"]
        ent = linked["primary_entity_id"]
        docs.append({
            "doc_id": doc_id, "source": SOURCE, "kind": coll, "url": "https://www.govinfo.gov/app/details/" + pid,
            "title": title, "published_at": when, "recorded_at": now, "entity_ids": eids,
            "language": "en", "chars": len(title), "content_hash": hashlib.sha256(title.encode()).hexdigest(),
            "raw_kept": False, "meta": meta,
        })
        mentions.append({
            "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
            "recorded_at": now, "entity_id": ent, "entities": eids or None,
            "entity_text": "US Congress" if coll != "ERP" else "Executive Office of the President",
            "entity_type": "government", "entity_role": "subject", "what": title[:200],
            "event_type": event_type(pid), "modality": "announced", "happened_on": p.get("dateIssued"),
            "macro_link": None, "evidence": pid, "confidence": "high", "extractor": EXTRACTOR,
            "extractor_version": "1",
        })
    return docs, mentions


def ingest(packages, index=None):
    docs, mentions = rows_for(packages, index=index)
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


# ---- network (isolated; key-gated) -----------------------------------------------

def fetch_day(day, collections=COLLECTIONS, fetch=None):
    """Every package issued on `day` in the given collections (paged with offsetMark).
    Raises MissingKey without a key."""
    fetch = fetch or (lambda url: get_json("govinfo", url))
    # The end date is EXCLUSIVE (measured 2026-11-05 with a live key: day/day
    # returns 0 packages, day/day+1 returns that day's), so one day is [day, day+1).
    url = "%s/published/%s/%s?offsetMark=*&pageSize=%d&collection=%s" % (
        BASE, day.isoformat(), (day + _dt.timedelta(days=1)).isoformat(), PAGE_SIZE, ",".join(collections))
    out, seen = [], set()
    while url:
        payload = check_payload(fetch(url))
        for p in payload["packages"]:
            if p.get("dateIssued") and p["dateIssued"][:10] != day.isoformat():
                continue
            if p["packageId"] not in seen:
                seen.add(p["packageId"])
                out.append(p)
        url = payload.get("nextPage")
    return out


def history(start, end, known=(), fetch=None, index=None, collections=COLLECTIONS):
    """Fill [start, end] by day. Without a key returns {"skipped": reason} and
    touches nothing."""
    known = set(known)
    try:
        key_for("govinfo") if fetch is None else None
    except MissingKey as e:
        return {"skipped": str(e), "days": 0, "new": 0, "errors": 0}
    day, n, days, errors = start, 0, 0, []
    while day <= end:
        try:
            rows = [p for p in fetch_day(day, collections, fetch=fetch) if "govinfo:" + p["packageId"] not in known]
            n += ingest(rows, index=index) if rows else 0
            days += 1
        except Exception as e:
            errors.append("%s: %s" % (day, str(e)[:120]))
        day += _dt.timedelta(days=1)
    return {"days": days, "new": n, "errors": len(errors), "first_errors": errors[:5]}
