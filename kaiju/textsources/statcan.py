"""Statistics Canada, "The Daily": every release as a dated document (batch world-rest). Tier A.

`https://www150.statcan.gc.ca/n1/daily-quotidien/<YYMMDD>/dq<YYMMDD><letter>-eng.htm`,
keyless. Licence: the Statistics Canada Open Licence (sentence and page in
`source_terms.py`).

**One document per release.** Each issue of The Daily is a run of releases
`a`, `b`, `c`, ... for that day; the day's first letter missing (HTTP 404) means
no issue (a holiday), the first missing letter after that ends the issue. There
is no machine index of past days (`dq<date>-eng.htm` and the like are 404), so
the letters are probed. Saturdays and Sundays are not probed (The Daily is a
weekday bulletin); a release that ever appeared on a weekend would be missed.
Measured 2026-11-05: 2008-09-15 has releases a and b and z is 404; 2001-06-15
and 2011-08-15 and 2020-03-10 and 2026-11-04 all answer for letter a.

**Three page templates, one parser** (the fixtures hold one of each):
- 2001: `<TITLE>The Daily, Friday, June 15, 2001. Consumer Price Index</TITLE>`,
  `<META name="date">`, no description;
- 2008 to about 2015: the same `<title>` form plus `<meta name="DESCRIPTION">`;
- recent: `<h1 id="wb-cont">`, `<meta name="dcterms.description">`, `Released:`.
The title and the description (the release's own lead sentence) are kept, with the
link; no body text (the page is permanent).

**Time (the choice).** The day is read from the URL. The Daily comes out at
08:30 Eastern, but the pages carry no time, so `published_at` is the END of that
day in Toronto: late, never early. The page's own date (`<meta name="date">` /
`dcterms.issued` / "Released:") is checked against the URL and a disagreement
raises: it would mean the URL scheme changed.

**History.** Measured: 2001-06-15 is the earliest probed (exists); the
`daily-quotidien` tree is not measured earlier than that here.

Pure ASCII by project convention.
"""

import datetime as _dt
import html as _html
import re

from . import cbcommon as cb

SOURCE = "statcan"
BASE = "https://www150.statcan.gc.ca/n1/daily-quotidien/"
LETTERS = "abcdefghijklmnopqrstuvwxyz"
ENTITY_TEXT = "Statistics Canada"


def url_for(day, letter):
    ymd = day.strftime("%y%m%d")
    return "%s%s/dq%s%s-eng.htm" % (BASE, ymd, ymd, letter)


def doc_id(day, letter):
    return "statcan:%s%s" % (day.strftime("%y%m%d"), letter)


def _clean(s):
    return re.sub(r"\s+", " ", _html.unescape(s or "")).strip()


def _meta(html, *names):
    for n in names:
        m = re.search(r'<meta\s+name="%s"\s+(?:title="[^"]*"\s+)?content="([^"]*)"' % re.escape(n), html, re.I)
        if m:
            return _clean(m.group(1))
    return None


def parse(html, day):
    """One release page -> {title, summary, page_date}. Raises on a page with no title or a date that is not `day`."""
    title = None
    m = re.search(r'<h1[^>]*id="wb-cont"[^>]*>(.*?)</h1>', html, re.S | re.I)
    if m:
        title = _clean(re.sub(r"<[^>]+>", "", m.group(1)))
    if not title:
        m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
        if m:
            t = _clean(m.group(1))
            t = re.sub(r"^The Daily,\s*[A-Za-z]+,\s*[A-Za-z]+\s+\d{1,2},\s*\d{4}\.\s*", "", t)
            t = re.sub(r"^The Daily\s*—\s*", "", t)
            title = t
    if not title or title.lower() in ("the daily", ""):
        raise ValueError("The Daily page has no title")
    page_date = None
    for pat in (r'name="dcterms\.issued"[^>]*content="(\d{4}-\d{2}-\d{2})"', r'<meta name="date" content="(\d{4}-\d{2}-\d{2})"',
                r'name="DATE"\s+content="(\d{4}-\d{2}-\d{2})"', r"Released:(?:&#160;|&nbsp;|\s)*(\d{4}-\d{2}-\d{2})"):
        m = re.search(pat, html, re.I)
        if m:
            page_date = _dt.date.fromisoformat(m.group(1))
            break
    if page_date is not None and page_date != day:
        raise ValueError("The Daily page for %s says it was released %s" % (day, page_date))
    summary = _meta(html, "dcterms.description", "DESCRIPTION", "description")
    return {"title": title, "summary": summary, "page_date": page_date}


def rows_for(items, recorded_at=None):
    docs, mentions = [], []
    for it in items:
        day, letter = it["day"], it["letter"]
        d = cb.doc_row(SOURCE, doc_id(day, letter), "release", url_for(day, letter), it["title"],
                       cb.end_of_day(day, cb.OTTAWA), None, None, keep_text=False, recorded_at=recorded_at,
                       meta={"day": day.isoformat(), "letter": letter, "summary": it["summary"],
                             "page_date_seen": it["page_date"].isoformat() if it["page_date"] else None,
                             "time_basis": "end_of_day_toronto"})
        docs.append(d)
        m = cb.mention_row(d, None, ENTITY_TEXT, "Statistics Canada released: " + it["title"], "data_release",
                           "rule:statcan", evidence=it["summary"] or it["title"], happened_on=day.isoformat())
        m["entity_type"] = "agency"
        mentions.append(m)
    return docs, mentions


def ingest(items):
    docs, mentions = rows_for(items)
    return cb.store(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _fetch(url):
    """HTML text, or None on HTTP 404 (no such release)."""
    from .. import net
    try:
        body, _ = net.get(url)
    except net.NetError as exc:
        if exc.status == 404:
            return None
        raise
    return body.decode("utf-8", "replace")


def fetch_day(day, known=(), fetch=None):
    """All releases of one day not already known. [] on a day with no issue."""
    fetch = fetch or _fetch
    out = []
    for letter in LETTERS:
        if doc_id(day, letter) in known:
            continue
        html = fetch(url_for(day, letter))
        if html is None:
            break                       # the first missing letter ends the issue (or the day has none)
        info = parse(html, day)
        info.update({"day": day, "letter": letter})
        out.append(info)
    return out


def history(start, end, known=(), fetch=None):
    items, day, days_with_issue = [], start, 0
    while day <= end:
        if day.weekday() < 5:
            got = fetch_day(day, known, fetch)
            if got:
                days_with_issue += 1
            items += got
        day += _dt.timedelta(days=1)
    n = ingest(items) if items else 0
    return {"new": n, "errors": [], "days_with_new_issue": days_with_issue,
            "first": min((i["day"] for i in items), default=None), "last": max((i["day"] for i in items), default=None)}


def job_statcan(day, known, fetch=None, lookback_days=3):
    res = history(day - _dt.timedelta(days=lookback_days), day, known=known, fetch=fetch)
    return "ok", {"new": res["new"]}
