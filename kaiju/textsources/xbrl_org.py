"""EU annual financial reports (ESEF) from filings.xbrl.org (, batch world-filings).

Public JSON:API (`filings.xbrl.org/api/filings`), no key. Maintained by XBRL
International. Terms, quoted from https://filings.xbrl.org/docs/about on
2026-11-04: "At present, there are no restrictions on the ways that the data
can be used." Germany and Ireland are not in the repository. Measured on
2026-11-04: 27,626 filings, the first added 2021-05-18.

**One document per filing, metadata and a link, no text.** The reports are
iXBRL packages (megabytes each) and a stable URL serves them, so the store
keeps the entity, its LEI, the country, the period end and the links.

**Time (the choice).** `published_at` is `date_added`: the moment the filing
became visible on filings.xbrl.org. The API's own `published` field (the
filer's date at its national register) is null on most rows (every one of the
25 in the fixture), so it cannot be used, and the register date is earlier
than what a reader of this index could see, so using it would be early.
`date_added` carries no zone; it is read as UTC. If the server clock is in
Central Europe that reads 1-2 hours late, never early. A value at exactly
00:00:00 is a date with no time (the 2021 import rows): it counts as the END of
that day (23:59:59 UTC). The `processed` time (validation finished) is kept in
`meta`.

**Entity.** The entity identifier is the LEI; it goes to `Index.resolve(lei=)`.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import json
import urllib.parse

from .. import textstore

SOURCE = "xbrl_org"
BASE = "https://filings.xbrl.org"
API = BASE + "/api/filings"
PAGE = 1000


def _parse_ts(s):
    """'2024-03-21 10:32:16.758607' -> aware UTC datetime. A bare midnight is a date: end of day."""
    s = (s or "").strip()
    if not s:
        raise ValueError("filing has no date_added")
    t = _dt.datetime.fromisoformat(s)
    if t.hour == 0 and t.minute == 0 and t.second == 0 and t.microsecond == 0:
        t = t.replace(hour=23, minute=59, second=59)
    return t.replace(tzinfo=_dt.timezone.utc)


def parse(payload):
    """A JSON:API page -> list of flat dicts. Raises on a body that is not a filings page."""
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError("filings.xbrl.org payload has no 'data': %r" % (list(payload or {})[:5],))
    ents = {e["id"]: e["attributes"] for e in payload.get("included") or [] if e.get("type") == "entity"}
    out = []
    for f in payload["data"]:
        a = f["attributes"]
        eid = ((f.get("relationships") or {}).get("entity") or {}).get("data", {}).get("id")
        e = ents.get(eid)
        if e is None:
            raise ValueError("filing %s: entity %s not in the included block" % (f.get("id"), eid))
        out.append(dict(a, filing_id=f["id"], lei=e["identifier"], entity_name=e["name"]))
    if payload["data"] and not out:
        raise ValueError("non-empty page parsed to zero rows")
    return out


def _link(path):
    return BASE + path if path else None


def rows_for(filings, index=None, recorded_at=None):
    """Parsed filings -> (document rows, mention rows)."""
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in filings:
        when = _parse_ts(r["date_added"])
        doc_id = "xbrl:" + r["fxo_id"]
        ent = None
        if index is not None:
            ent = index.resolve(r["entity_name"], lei=r["lei"], country=r.get("country"))[0]
        title = "%s: annual financial report (ESEF), period ending %s" % (r["entity_name"], r["period_end"])
        docs.append({
            "doc_id": doc_id, "source": SOURCE, "kind": "annual_report_esef",
            "url": _link(r.get("viewer_url") or r.get("report_url")), "title": title,
            "published_at": when, "recorded_at": now, "entity_ids": [ent] if ent else [],
            "language": None, "chars": 0, "content_hash": r.get("sha256") or hashlib.sha256(title.encode()).hexdigest(),
            "raw_kept": False,
            "meta": {"lei": r["lei"], "entity_name": r["entity_name"], "country": r.get("country"),
                     "period_end": r["period_end"], "filer_published": r.get("published"),
                     "processed": r.get("processed"), "package_url": _link(r.get("package_url")),
                     "report_url": _link(r.get("report_url")), "json_url": _link(r.get("json_url")),
                     "error_count": r.get("error_count"), "warning_count": r.get("warning_count"),
                     "inconsistency_count": r.get("inconsistency_count")},
        })
        mentions.append({
            "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
            "recorded_at": now, "entity_id": ent, "entity_text": r["entity_name"],
            "entity_type": "company", "entity_role": "subject",
            "what": title[:200], "event_type": "annual_report", "modality": "announced",
            "happened_on": when.date().isoformat(), "effective_on": r["period_end"],
            "macro_link": None, "evidence": title[:240], "confidence": "high",
            "extractor": "rule:xbrl_org", "extractor_version": "1",
        })
    return docs, mentions


def ingest(filings, index=None):
    docs, mentions = rows_for(filings, index=index)
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


# ---- network (isolated) ------------------------------------------------------

def fetch_range(start, end, fetch=None):
    """Every filing added on start..end inclusive (UTC days), oldest first."""
    from .. import net
    flt = json.dumps([{"name": "date_added", "op": "ge", "val": start.isoformat()},
                      {"name": "date_added", "op": "lt", "val": (end + _dt.timedelta(days=1)).isoformat()}])
    q = {"page[size]": PAGE, "sort": "date_added", "include": "entity", "filter": flt}
    url = API + "?" + urllib.parse.urlencode(q)
    out = []
    while url:
        if fetch is None:
            payload, _ = net.get_json(url, accept="application/vnd.api+json")
        else:
            payload = fetch(url)
        out += parse(payload)
        url = (payload.get("links") or {}).get("next")
    return out


def history(start, end, known=(), fetch=None, index=None):
    """Fill start..end. Returns counts. `known` is a set of doc_ids already stored."""
    got = fetch_range(start, end, fetch=fetch)
    rows = [r for r in got if "xbrl:" + r["fxo_id"] not in known]
    n = ingest(rows, index=index) if rows else 0
    return {"new": n, "seen": len(got), "errors": []}


def job_xbrl_org(day, known, fetch=None, index=None):
    """Daily job: yesterday's and today's additions (a day is closed when it is over in UTC)."""
    if index is None:
        from .. import spine
        index = spine.load_index()
    res = history(day, day, known=known, fetch=fetch, index=index)
    return "ok", {"new": res["new"]}
