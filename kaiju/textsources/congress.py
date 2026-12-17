"""Congress.gov API v3: bills and their latest action (batch us-text).

KEY-GATED. Needs an api.data.gov key (`apikeyed.key_for("congress")`); without
one every entry point raises `MissingKey` and the runners record "skipped".
Built against the Library of Congress's documentation and its real sample output
(github.com/LibraryOfCongress/api.congress.gov, `api_client/java/sample_output/
bill_117.txt`), NOT against a live key: the live behaviour of the date filters is
unverified. Rate limit from the README: 5,000 requests an hour; Kaiju spaces
requests 0.8 s (4,500 an hour at most).

**What is kept.** One document per (bill, latest-action date): bill id, title,
latest action text and date, link. The list endpoint returns each bill's CURRENT
latest action, filtered by the day its record was updated
(`fromDateTime`/`toDateTime`). So a daily run captures the day's bill actions as
they happen, but a backfill of a past window would return only bills last
touched in that window, with their final action, not the intermediate ones. The
dated history of bill versions (introduced, reported, enrolled) therefore comes
from `govinfo` (BILLS, from 1993), not from here.

**Time.** `latestAction.actionDate` with `actionTime` (Eastern, when the House
gives one) in New York time; with a date only, the END of that day in New York.

**Mentions by rule.** The event type comes from the action text: became public
law, vetoed, presented to the President, passed a chamber, reported, referred,
introduced.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import re
import urllib.parse

from .. import textstore
from .fed import ET, end_of_day
from .apikeyed import MissingKey, get_json, key_for  # noqa: F401

SOURCE = "congress"
BASE = "https://api.congress.gov/v3"
LIMIT = 250
EXTRACTOR = "rule:congress-action"

ACTION_EVENT = [
    (r"became (public|private) law", "law_enacted"),
    (r"\bveto", "bill_vetoed"),
    (r"(presented to|signed by|approved by) (the )?president", "bill_to_president"),
    (r"\b(passed|agreed to) (in )?(the )?(house|senate)|passed/agreed to|motion to reconsider laid on the table", "bill_passed_chamber"),
    (r"reported (by|favorably|with|without)|ordered to be reported|placed on .* calendar", "bill_reported"),
    (r"^referred to|^read twice and referred", "bill_referred"),
    (r"^introduced|^sponsor introductory|^read twice", "bill_introduced"),
]


def event_type(text):
    t = (text or "").strip().lower()
    for pat, etype in ACTION_EVENT:
        if re.search(pat, t):
            return etype
    return "bill_action"


def check_payload(payload):
    if not isinstance(payload, dict) or "bills" not in payload:
        raise ValueError("Congress.gov payload has no bills: %r" % (list(payload or {})[:5],))
    return payload


def _when(bill):
    la = bill.get("latestAction") or {}
    if not la.get("actionDate"):
        raise ValueError("bill %s %s %s has no latestAction.actionDate" % (bill.get("congress"), bill.get("type"), bill.get("number")))
    d = _dt.date.fromisoformat(la["actionDate"])
    if la.get("actionTime"):
        t = _dt.time.fromisoformat(la["actionTime"])
        return _dt.datetime.combine(d, t, tzinfo=ET).astimezone(_dt.timezone.utc), "action_time_new_york"
    return end_of_day(d), "action_date_end_of_day"


def bill_id(b):
    return "%s-%s-%s" % (b["congress"], str(b["type"]).lower(), b["number"])


def rows_for(bills, index=None, recorded_at=None):
    from .. import namelink
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for b in bills:
        when, basis = _when(b)
        la = b["latestAction"]
        bid = bill_id(b)
        doc_id = "congress:%s:%s" % (bid, la["actionDate"])
        title = (b.get("title") or "").strip() or "%s %s" % (b["type"], b["number"])
        text = "%s. %s" % (title, la.get("text") or "")
        url = "https://www.congress.gov/bill/%sth-congress/%s/%s" % (b["congress"], {
            "HR": "house-bill", "S": "senate-bill", "HJRES": "house-joint-resolution", "SJRES": "senate-joint-resolution",
            "HCONRES": "house-concurrent-resolution", "SCONRES": "senate-concurrent-resolution",
            "HRES": "house-resolution", "SRES": "senate-resolution"}.get(b["type"], str(b["type"]).lower()), b["number"])
        meta = {"congress": b["congress"], "bill_type": b["type"], "number": b["number"],
                "origin_chamber": b.get("originChamber"), "latest_action": la.get("text"),
                "action_date": la["actionDate"], "update_date": b.get("updateDate"), "time_basis": basis}
        linked = namelink.link_document(SOURCE, title, meta, index, kind=str(b["type"]), when=when)
        eids = linked["entity_ids"]
        ent = linked["primary_entity_id"]
        docs.append({
            "doc_id": doc_id, "source": SOURCE, "kind": str(b["type"]), "url": url, "title": title,
            "published_at": when, "recorded_at": now, "entity_ids": eids, "language": "en",
            "chars": len(text), "content_hash": hashlib.sha256(text.encode()).hexdigest(), "raw_kept": False,
            "meta": meta,
        })
        mentions.append({
            "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
            "recorded_at": now, "entity_id": ent, "entities": eids or None,
            "entity_text": b.get("originChamber") or "US Congress",
            "entity_type": "government", "entity_role": "subject", "what": text[:200],
            "event_type": event_type(la.get("text")), "modality": "announced", "happened_on": la["actionDate"],
            "macro_link": None, "evidence": (la.get("text") or "")[:240], "confidence": "medium",
            "extractor": EXTRACTOR, "extractor_version": "1",
        })
    return docs, mentions


def ingest(bills, index=None):
    docs, mentions = rows_for(bills, index=index)
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


# ---- network (isolated; key-gated) -----------------------------------------------

def fetch_day(day, fetch=None):
    """Bills whose record was updated on `day` (UTC day), paged by offset."""
    fetch = fetch or (lambda url: get_json("congress", url))
    q = {"format": "json", "limit": LIMIT, "sort": "updateDate+desc",
         "fromDateTime": day.isoformat() + "T00:00:00Z", "toDateTime": day.isoformat() + "T23:59:59Z"}
    out, offset = [], 0
    while True:
        url = "%s/bill?%s&offset=%d" % (BASE, urllib.parse.urlencode(q, safe="+"), offset)
        payload = check_payload(fetch(url))
        out += payload["bills"]
        total = int((payload.get("pagination") or {}).get("count") or 0)
        offset += len(payload["bills"])
        if not payload["bills"] or offset >= total:
            break
    return out


def history(start, end, known=(), fetch=None, index=None):
    known = set(known)
    try:
        key_for("congress") if fetch is None else None
    except MissingKey as e:
        return {"skipped": str(e), "days": 0, "new": 0, "errors": 0}
    day, n, days, errors = start, 0, 0, []
    while day <= end:
        try:
            bills = [b for b in fetch_day(day, fetch=fetch)
                     if (b.get("latestAction") or {}).get("actionDate")
                     and "congress:%s:%s" % (bill_id(b), b["latestAction"]["actionDate"]) not in known]
            n += ingest(bills, index=index) if bills else 0
            days += 1
        except Exception as e:
            errors.append("%s: %s" % (day, str(e)[:120]))
        day += _dt.timedelta(days=1)
    return {"days": days, "new": n, "errors": len(errors), "first_errors": errors[:5]}
