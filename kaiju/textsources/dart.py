"""Korea: DART disclosure list, Open DART API (, batch world-filings). KEY-GATED.

`opendart.fss.or.kr/api/list.json` needs a free key (settings key name `dart`,
parameter `crtfc_key`). Measured 2026-11-04 with no key: the request is
redirected (302) to /error1.html; with a made-up key the API answers
`{"status":"010","message":"..."}` (unregistered key). `status` "000" is
success, "013" is "no data" (a valid empty day), anything else raises.

**UNVERIFIED AGAINST A LIVE KEY.** The row layout (`corp_code`, `corp_name`,
`stock_code`, `corp_cls`, `report_nm`, `rcept_no`, `flr_nm`, `rcept_dt`, `rm`;
`page_no`, `page_count` up to 100, `total_page`) is from the Open DART
documentation, not from a real keyed response; the test's row fixture is
written from it and labelled so. The keyless status-010 body in
tests/fixtures/dart is real. Daily quota: the inventory's secondary sources
say 20,000 calls a day, which is NOT confirmed (the DART page states no number
that could be read without a key).

**One document per receipt number** (`rcept_no`): filer, report name, link to
dart.fss.or.kr. No body. History: the archive is permanent, from the early
2000s per the inventory (not measured here).

**Time.** `rcept_dt` is a date only (YYYYMMDD, Korea time, KST, UTC+9, no DST):
the END of that day in Seoul, converted to UTC. Late, never early.

Pure ASCII by project convention (Korean report names are matched by escapes).
"""

import datetime as _dt
import hashlib
import urllib.parse
import zoneinfo

from .. import settings, textstore

SOURCE = "dart"
API = "https://opendart.fss.or.kr/api/list.json"
KST = zoneinfo.ZoneInfo("Asia/Seoul")
KEY_NAME = "dart"
NO_KEY = "DART needs a free API key: set keys.dart in kaiju.local.json (register at opendart.fss.or.kr)"
PAGE = 100

# annual / half-year / quarterly / material-event report names, as Korean escapes
REPORT_EVENT = [
    ("사업보고서", "annual_report"),
    ("반기보고서", "interim_report"),
    ("분기보고서", "quarterly_report"),
    ("주요사항보고서", "material_event"),
]


def key():
    return settings.keys().get(KEY_NAME) or None


def event_type(report_nm):
    for needle, etype in REPORT_EVENT:
        if needle in (report_nm or ""):
            return etype
    return "regulatory_filing"


def parse(body):
    """Response JSON -> (rows, total_page). Raises on a key/status error or a changed shape."""
    if not isinstance(body, dict) or "status" not in body:
        raise ValueError("DART body has no status: %r" % (list(body or {})[:5],))
    st = str(body["status"])
    if st == "013":
        return [], 0
    if st != "000":
        raise PermissionError("DART status %s: %s" % (st, body.get("message")))
    if "list" not in body:
        raise ValueError("DART status 000 without a list")
    rows = body["list"]
    for r in rows:
        if not r.get("rcept_no") or not r.get("rcept_dt"):
            raise ValueError("DART row without rcept_no / rcept_dt: %r" % (sorted(r)[:6],))
    return rows, int(body.get("total_page") or 1)


def rows_for(results, index=None, recorded_at=None):
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in results:
        d = _dt.datetime.strptime(r["rcept_dt"], "%Y%m%d")
        when = d.replace(hour=23, minute=59, second=59, tzinfo=KST).astimezone(_dt.timezone.utc)
        doc_id = "dart:" + r["rcept_no"]
        name = r.get("corp_name")
        ent = index.resolve(name, country="KR")[0] if index is not None else None
        title = "%s: %s" % (name, (r.get("report_nm") or "").strip())
        docs.append({
            "doc_id": doc_id, "source": SOURCE, "kind": r.get("corp_cls"),
            "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + r["rcept_no"],
            "title": title, "published_at": when, "recorded_at": now, "entity_ids": [ent] if ent else [],
            "language": "ko", "chars": len(title), "content_hash": hashlib.sha256(doc_id.encode()).hexdigest(),
            "raw_kept": False,
            "meta": {"corp_code": r.get("corp_code"), "stock_code": r.get("stock_code"),
                     "corp_cls": r.get("corp_cls"), "filer": r.get("flr_nm"), "remark": r.get("rm"),
                     "report_nm": r.get("report_nm")},
        })
        mentions.append({
            "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
            "recorded_at": now, "entity_id": ent, "entity_text": name, "entity_type": "company",
            "entity_role": "subject", "what": title[:200], "event_type": event_type(r.get("report_nm")),
            "modality": "announced", "happened_on": d.date().isoformat(), "effective_on": None,
            "macro_link": None, "evidence": title[:240], "confidence": "high",
            "extractor": "rule:dart", "extractor_version": "1",
        })
    return docs, mentions


def ingest(results, index=None):
    docs, mentions = rows_for(results, index=index)
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


def fetch_range(start, end, k, fetch=None):
    from .. import net
    out, page, total = [], 1, 1
    while page <= total:
        q = {"crtfc_key": k, "bgn_de": start.strftime("%Y%m%d"), "end_de": end.strftime("%Y%m%d"),
             "page_no": page, "page_count": PAGE}
        url = API + "?" + urllib.parse.urlencode(q)
        body = fetch(url) if fetch is not None else net.get_json(url)[0]
        rows, total = parse(body)
        out += rows
        page += 1
    return out


def history(start, end, known=(), fetch=None, index=None):
    k = key()
    if not k:
        return {"new": 0, "seen": 0, "errors": [], "skipped": NO_KEY}
    got = fetch_range(start, end, k, fetch=fetch)
    rows = [r for r in got if "dart:" + r["rcept_no"] not in known]
    return {"new": ingest(rows, index=index) if rows else 0, "seen": len(got), "errors": []}


def job_dart(day, known, fetch=None, index=None):
    if not key():
        return "skipped", {"reason": NO_KEY}
    if index is None:
        from .. import spine
        index = spine.load_index()
    res = history(day, day, known=known, fetch=fetch, index=index)
    return "ok", {"new": res["new"]}
