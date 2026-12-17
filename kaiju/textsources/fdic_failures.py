"""FDIC failed banks from the BankFind Suite API (`api.fdic.gov/banks/failures`). Tier A.

Keyless JSON API, US federal agency public data (verified 2026-11-24: 587
failures/assistance records from 2001-01-01 through 2026-11-24). Every failed
bank is one document with `kind = "bank_failure"`, carrying bank name, CERT,
city/state, failure date, acquirer (`BIDNAME`), resolution type (`RESTYPE` /
`RESTYPE1`), and last-Call-Report assets and deposits (`QBFASSET`, `QBFDEP`,
both in thousands of dollars).

**Time rule.** `FAILDATE` is a calendar date (`M/D/YYYY`) with no time of day.
So `published_at` is 23:59:59 America/New_York on `FAILDATE` (late, never
early). Note that `BIDNAME` (acquirer), `RESDATE` (resolution date) and `COST`
are updated by the FDIC after closure (`COSTMOSTRECENTASOF`); they are stored
in `meta` with their own dates so downstream readers know they were revised
after `FAILDATE`.

**Storage.** Structured JSON record (no prose body to cache), so `raw_kept` is
False and all structured fields live in `meta` plus a short summary.

**Mentions by rule.** One mention per failure, entity `inst:fdic`, event_type
`bank_failure`.

Pure ASCII by project convention.
"""

import datetime as _dt
import re
import urllib.parse

from .. import textstore
from . import eventdocs
from .fed import end_of_day

SOURCE = "fdic_failures"
API = "https://api.fdic.gov/banks/failures"
ENTITY = "inst:fdic"
ENTITY_TEXT = "Federal Deposit Insurance Corporation"
EXTRACTOR = "rule:fdic-failure"
LIMIT = 1000
FIRST_DATE = _dt.date(2001, 1, 1)

FIELDS = (
    "ID,NAME,CERT,CITY,PSTALP,CITYST,FAILDATE,RESDATE,BIDNAME,BIDCITY,BIDSTATE,"
    "RESTYPE,RESTYPE1,CLOSCD,CHCLASS,QBFASSET,QBFDEP,COST,COSTMOSTRECENTASOF,"
    "SAVR,FIN,COMMENTS,URL"
)


def parse_date(val):
    """'3/10/2023' or '2023-03-10' -> date, or None when empty."""
    s = str(val or "").strip()
    if not s or s == "0":
        return None
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        return _dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    raise ValueError("unrecognised FDIC date: %r" % (val,))


def doc_id_for(rec):
    rid = str(rec.get("ID") or "").strip()
    if not rid:
        raise ValueError("FDIC failure record missing ID: %r" % (rec,))
    return "fdic_fail:" + rid


def _int_or_none(val):
    if val in (None, ""):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _float_or_none(val):
    if val in (None, ""):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _summary(rec, fail_date):
    """Only what was public on the day: which bank, where, and its size in the last call report before failure
    (QBFASSET, QBFDEP). The buyer, the resolution and the cost come later, so they never appear here."""
    name = (rec.get("NAME") or "").strip()
    cityst = (rec.get("CITYST") or "").strip()
    cert = rec.get("CERT")
    out = "Failed bank: %s, %s%s, on %s." % (name, cityst, " (CERT %s)" % cert if cert not in (None, "") else "",
                                             fail_date.isoformat())
    assets, deps = _int_or_none(rec.get("QBFASSET")), _int_or_none(rec.get("QBFDEP"))
    if assets is not None or deps is not None:
        out += " Last reported before failure: assets %s, deposits %s." % tuple(
            "$%s thousand" % format(v, ",") if v is not None else "n/a" for v in (assets, deps))
    return out[:700]


def rows_for(records, index=None, recorded_at=None):
    """FDIC API data dicts -> (document rows, mention rows)."""
    del index
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for rec in records:
        fail_date = parse_date(rec.get("FAILDATE"))
        if fail_date is None:
            raise ValueError("FDIC failure %s has no FAILDATE" % rec.get("ID"))
        res_date = parse_date(rec.get("RESDATE"))
        when = end_of_day(fail_date)
        did = doc_id_for(rec)
        name = (rec.get("NAME") or "").strip()
        cityst = (rec.get("CITYST") or "").strip()
        cert = _int_or_none(rec.get("CERT"))
        restype = (rec.get("RESTYPE") or "").strip() or None
        rescode = (rec.get("RESTYPE1") or "").strip() or None
        raw_url = (rec.get("URL") or "").strip()
        url = raw_url if raw_url.startswith("http") else ("%s?filters=ID:%s" % (API, rec["ID"]))
        title = "%s (%s%s)" % (name, cityst, (", CERT %s" % cert) if cert is not None else "")
        summary = _summary(rec, fail_date)
        meta = {
            "id": str(rec["ID"]),
            "bank_name": name,
            "cert": cert,
            "city": (rec.get("CITY") or "").strip() or None,
            "state": (rec.get("PSTALP") or "").strip() or None,
            "cityst": cityst or None,
            "fail_date": fail_date.isoformat(),
            "charter_class": (rec.get("CHCLASS") or "").strip() or None,
            "fund": (rec.get("SAVR") or "").strip() or None,
            "assets_thousands": _int_or_none(rec.get("QBFASSET")),
            "deposits_thousands": _int_or_none(rec.get("QBFDEP")),
            "categories": ["bank_failure"],
            "time_basis": "end_of_day_et",
            # The API's record today. SVB's buyer dates from 26 March 2023 and its cost from 2026: none of it was
            # known on the failure day, so nothing that answers a dated question may read it.
            "later": {
                "known_by": "unknown; read %s" % now.date().isoformat(),
                "res_date": res_date.isoformat() if res_date else None,
                "acquirer": (rec.get("BIDNAME") or "").strip() or None,
                "acquirer_city": (rec.get("BIDCITY") or "").strip() or None,
                "acquirer_state": (rec.get("BIDSTATE") or "").strip() or None,
                "resolution_type": restype,
                "resolution_code": rescode,
                "fin": (rec.get("FIN") or "").strip() or None,
                "cost_thousands": _float_or_none(rec.get("COST")),
                "cost_as_of": (rec.get("COSTMOSTRECENTASOF") or "").strip() or None,
                "comments": re.sub(r"\s+", " ", (rec.get("COMMENTS") or "")).strip() or None,
            },
        }
        docs.append(eventdocs.doc_row(
            did, SOURCE, "bank_failure", url, title, when, now,
            entity_ids=[ENTITY], summary=summary, meta=meta,
        ))
        mentions.append(eventdocs.mention_row(
            did, SOURCE, when, now, ENTITY, ENTITY_TEXT, "regulator",
            "Bank failure: " + title, "bank_failure", EXTRACTOR,
            happened_on=fail_date.isoformat(), evidence=summary, confidence="high",
        ))
    return docs, mentions


def ingest(records, index=None):
    docs, mentions = rows_for(records, index=index)
    return eventdocs.ingest_rows(docs, mentions)


def check_payload(payload):
    if not isinstance(payload, dict) or "data" not in payload or "meta" not in payload:
        raise ValueError("FDIC failures payload has no data/meta: %r" % (list(payload or {})[:5],))
    return payload


# ---- network (isolated) ------------------------------------------------------

def fetch_range(start, end, fetch=None):
    """Every FDIC failure with FAILDATE in [start, end], paged."""
    from .. import net
    fetch = fetch or (lambda url: net.get_json(url)[0])
    flt = "FAILDATE:[%s TO %s]" % (start.isoformat(), end.isoformat())
    out, offset = [], 0
    while True:
        q = urllib.parse.urlencode({
            "filters": flt, "fields": FIELDS,
            "sort_by": "FAILDATE", "sort_order": "ASC",
            "limit": LIMIT, "offset": offset,
        })
        payload = check_payload(fetch(API + "?" + q))
        batch = [row["data"] for row in (payload.get("data") or []) if isinstance(row, dict) and "data" in row]
        out += batch
        total = int((payload.get("meta") or {}).get("total") or 0)
        if not batch or len(out) >= total:
            break
        offset += len(batch)
    if len(out) < total:
        raise ValueError("FDIC failures %s..%s: %d of %d came back" % (start, end, len(out), total))
    return out


def history(start, end, known=(), fetch=None, index=None):
    """Fill [start, end]. Returns counts."""
    known = set(known)
    recs = fetch_range(start, end, fetch=fetch)
    todo = [r for r in recs if doc_id_for(r) not in known]
    n = ingest(todo, index=index) if todo else 0
    return {"listed": len(recs), "new": n, "errors": 0, "first_errors": []}


def job_fdic_failures(day, known, fetch=None, index=None, lookback_days=30):
    """Capture-job shape: (status, info). Looks back `lookback_days` because
    failures can be posted a few days after closure."""
    start = day - _dt.timedelta(days=lookback_days)
    recs = fetch_range(start, day, fetch=fetch)
    todo = [r for r in recs if doc_id_for(r) not in known]
    n = ingest(todo, index=index) if todo else 0
    return "ok", {"listed": len(recs), "new": n}
