"""EU public procurement: large notices from TED, Tenders Electronic Daily (batch world-rest). Tier A.

The TED Search API v3, `POST https://api.ted.europa.eu/v3/notices/search`,
anonymous (no key). Licence, from the Publications Office reuse policy that TED
points to: reuse authorised, free of charge (the sentence and page are in
`source_terms.py`).

**What is stored.** One document per notice that states a total value of at
least 100 million in its own currency AND clears the per-currency floor in
`FLOOR` (a selection rule so that 100 million Swedish kronor or forints, about
a tenth of a EUR 100 m contract, is not stored as a large contract; the floors
are round numbers chosen by eye, they convert nothing and the value is stored
raw with its currency). Contract notices (`cn-*`: a tender announced) and
contract award notices (`can-*`: a contract signed) both carry the value.
Notices in a currency not in `FLOOR` are dropped and counted.

**Why a threshold at all (measured 2026-11-05).** Notices published in March:
2017 45,553; 2018 52,783; 2019 51,411; 2020 53,785; 2022 59,646; 2024 64,804,
that is 1,800 to 2,100 a day. With a stated total value of at least 100 million
(nominal, any currency) March 2020 has 647 notices; EUR-denominated notices at
or above EUR 100 m number 921 (2017), 1,095 (2018), 1,201 (2020) and 3,201
(2024) per year. That is a few a day: sensible for a concept map.

**History depth (measured).** The API holds nothing before 2016: a count for
March 2014, March 2015 and March 2016 is 0 and all of 2016 is 79,485 notices
(it starts part-way through the year). 2017 is complete (528,975). Of the five
episode windows only 2020-03 and 2022-06 are covered.

**Rate.** One burst of about 15 searches in a row drew HTTP 429 from nginx
(2026-11-05); `net.HOST_SPACING` holds this host at 2 s and `_post` backs off
on a 429.

**Time (the choice).** `publication-date` is a date with an offset
("2020-03-02+01:00"). `published_at` is the END of that day in Brussels, late
never early.

**Text.** Title (English when the notice has one, else the first language) and
buyer name; the notice's own page is the link. No notice body is stored.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import time
import urllib.error
import urllib.request
import zoneinfo

from . import cbcommon as cb

SOURCE = "ted"
API = "https://api.ted.europa.eu/v3/notices/search"
BRUSSELS = zoneinfo.ZoneInfo("Europe/Brussels")
NOMINAL_MIN = 100000000
FLOOR = {"EUR": 100e6, "GBP": 100e6, "CHF": 100e6, "USD": 100e6, "DKK": 750e6, "SEK": 1000e6, "NOK": 1000e6,
         "PLN": 450e6, "CZK": 2500e6, "HUF": 40000e6, "RON": 500e6, "BGN": 200e6}
FIELDS = ["publication-number", "publication-date", "notice-type", "notice-title", "buyer-name", "buyer-country",
          "total-value", "total-value-cur"]
PAGE = 250
MAX_PAGES = 60


def parse(payload):
    """Search answer -> list of notice dicts with a usable value. Raises on a payload with no `notices`."""
    if not isinstance(payload, dict) or "notices" not in payload:
        raise ValueError("TED answer has no 'notices': %r" % (str(payload)[:160],))
    out = []
    for n in payload["notices"]:
        if not n.get("publication-number") or not n.get("publication-date"):
            raise ValueError("TED notice without publication-number or publication-date: %r" % (sorted(n)[:6],))
        out.append(n)
    return out


def _pick(d):
    if isinstance(d, dict):
        for k in ("eng", "ENG"):
            if d.get(k):
                v = d[k]
                return (v[0] if isinstance(v, list) else v)
        for v in d.values():
            if v:
                return v[0] if isinstance(v, list) else v
        return None
    if isinstance(d, list):
        return d[0] if d else None
    return d


def _cur(n):
    c = n.get("total-value-cur")
    return (c[0] if isinstance(c, list) and c else c) or None


def keep(n):
    """True when the notice states a value that clears its currency's floor."""
    v, c = n.get("total-value"), _cur(n)
    if v is None or c not in FLOOR:
        return False
    return float(v) >= FLOOR[c]


def event_type(notice_type):
    t = (notice_type or "").lower()
    if t.startswith("can"):
        return "contract_award"
    if t.startswith("cn"):
        return "public_tender"
    return "tender_notice"


def doc_id(n):
    return "ted:" + n["publication-number"]


def _date(n):
    return _dt.date.fromisoformat(n["publication-date"][:10])


def rows_for(notices, recorded_at=None):
    docs, mentions = [], []
    for n in notices:
        d0 = _date(n)
        title = _pick(n.get("notice-title")) or n["publication-number"]
        buyer = _pick(n.get("buyer-name"))
        cur = _cur(n)
        val = float(n["total-value"])
        d = cb.doc_row(SOURCE, doc_id(n), n.get("notice-type") or "notice",
                       "https://ted.europa.eu/en/notice/%s" % n["publication-number"],
                       title, cb.end_of_day(d0, BRUSSELS), None, None, keep_text=False, recorded_at=recorded_at,
                       meta={"publication_number": n["publication-number"], "notice_type": n.get("notice-type"),
                             "buyer": buyer, "buyer_country": _pick(n.get("buyer-country")),
                             "total_value": val, "currency": cur, "publication_date": n["publication-date"],
                             "time_basis": "end_of_day_brussels"})
        docs.append(d)
        what = "%s: %s (%s %s)" % (buyer or "EU buyer", title, cur, "{:,.0f}".format(val))
        m = cb.mention_row(d, None, buyer, what, event_type(n.get("notice-type")), "rule:ted",
                           evidence=title, happened_on=d0.isoformat())
        m["entity_type"] = "government"
        mentions.append(m)
    return docs, mentions


def ingest(notices):
    docs, mentions = rows_for(notices)
    return cb.store(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _post(body, tries=4):
    from .. import net
    last = None
    for attempt in range(tries):
        net._throttle("api.ted.europa.eu")
        req = urllib.request.Request(API, data=json.dumps(body).encode(), headers={
            "User-Agent": net.UA, "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last = exc
            time.sleep(15 * (attempt + 1) if exc.code == 429 else 3 * (attempt + 1))
        except Exception as exc:
            last = exc
            time.sleep(3 * (attempt + 1))
    raise net.NetError("TED search failed: %s" % last, url=API)


def fetch_range(start, end, fetch=None):
    """Every notice published start..end with a stated nominal total value of 100 million or more."""
    fetch = fetch or _post
    q = "publication-date>=%s<=%s AND total-value>=%d" % (start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), NOMINAL_MIN)
    out, page = [], 1
    while True:
        payload = fetch({"query": q, "fields": FIELDS, "limit": PAGE, "page": page, "scope": "ALL",
                         "paginationMode": "PAGE_NUMBER"})
        got = parse(payload)
        out += got
        total = payload.get("totalNoticeCount")
        if total is None:
            raise ValueError("TED answer has no totalNoticeCount")
        if len(out) >= total or not got:
            if len(out) < total:
                raise ValueError("TED gave %d of %d notices for %s..%s" % (len(out), total, start, end))
            return out
        page += 1
        if page > MAX_PAGES:
            raise ValueError("TED range %s..%s is above the paging cap; use a shorter range" % (start, end))


def history(start, end, known=(), fetch=None, step_days=10):
    notices, a, dropped = [], start, 0
    while a <= end:
        b = min(end, a + _dt.timedelta(days=step_days - 1))
        for n in fetch_range(a, b, fetch):
            if not keep(n):
                dropped += 1
            elif doc_id(n) not in known:
                notices.append(n)
        a = b + _dt.timedelta(days=1)
    seen, uniq = set(), []
    for n in notices:
        if n["publication-number"] not in seen:
            seen.add(n["publication-number"])
            uniq.append(n)
    n_new = ingest(uniq) if uniq else 0
    return {"new": n_new, "dropped_below_floor": dropped, "errors": [],
            "first": min((_date(n) for n in uniq), default=None), "last": max((_date(n) for n in uniq), default=None)}


def job_ted(day, known, fetch=None, lookback_days=3):
    res = history(day - _dt.timedelta(days=lookback_days), day, known=known, fetch=fetch)
    return "ok", {"new": res["new"]}
