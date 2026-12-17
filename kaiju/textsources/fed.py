"""Federal Reserve text for the concept map: FOMC, Beige Book, speeches.

What trial 1 taught about the Fed's own pages:

- **Minutes are published about three weeks after the meeting.** The URL and
  the page carry the MEETING date; the release date is on the FOMC calendar as
  "(Released <date>)". `published_at` uses the release, or a rewind would see
  minutes three weeks early.
- **The Beige Book has a summary and twelve district parts**, each its own page
  (`beigebook<YYYYMM>-<district>.htm`); the bare `beigebook<YYYYMM>.htm` is an
  "About" page with no findings.
- **Statements say "For release at 2:00 p.m. EDT/EST"** on the meeting's last
  day. That time is used when the page states it.

**Time rule for date-only documents:** a document known only by its date is
treated as published at the END of that day, New York time (23:59:59). A
rewind may then see it a little late, never early.

All Board content is US public domain (`source_terms`: fed_text, tier A).
Pages are permanent, so only the document row and a processing-cache copy of
the text are kept (read once, keep what was extracted).

Pure ASCII by project convention.
"""

import datetime as _dt
import gzip
import hashlib
import os
import re
import zoneinfo
from email.utils import parsedate_to_datetime

from .. import textstore
from .edgar import html_to_text

ET = zoneinfo.ZoneInfo("America/New_York")
BASE = "https://www.federalreserve.gov"
SOURCE = "fed_text"
DISTRICTS = ("summary", "boston", "new-york", "philadelphia", "cleveland", "richmond", "atlanta",
             "chicago", "st-louis", "minneapolis", "kansas-city", "dallas", "san-francisco")
MONTHS = {m: i for i, m in enumerate(("January February March April May June July August September "
                                      "October November December").split(), 1)}


def _date(text):
    m = re.search(r"([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})", text or "")
    if not m or m.group(1) not in MONTHS:
        return None
    return _dt.date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)))


def end_of_day(d):
    return _dt.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=ET).astimezone(_dt.timezone.utc)


def at_time(d, hour, minute=0):
    return _dt.datetime(d.year, d.month, d.day, hour, minute, tzinfo=ET).astimezone(_dt.timezone.utc)


def fomc_calendar(html):
    """The FOMC calendar page -> statements and minutes with release dates."""
    plain = re.sub(r"<[^>]+>", " ", html)
    out = []
    for path, ymd in sorted(set(re.findall(r'(/newsevents/pressreleases/monetary(\d{8})a\.htm)', html))):
        d = _dt.datetime.strptime(ymd, "%Y%m%d").date()
        out.append({"kind": "fomc_statement", "url": BASE + path, "key_date": d, "release_date": d})
    for path, ymd in sorted(set(re.findall(r'(/monetarypolicy/fomcminutes(\d{8})\.htm)', html))):
        d = _dt.datetime.strptime(ymd, "%Y%m%d").date()
        i = html.find("fomcminutes%s.htm" % ymd)
        rel = re.search(r"Released\s+([A-Z][a-z]+ \d{1,2}, \d{4})", re.sub(r"<[^>]+>", " ", html[i:i + 600]))
        out.append({"kind": "fomc_minutes", "url": BASE + path, "key_date": d,
                    "release_date": _date(rel.group(1)) if rel else None})
    del plain
    return out


def beige_book_index(html):
    """The Beige Book index page -> one entry per (edition, part)."""
    out = []
    for ym in sorted(set(re.findall(r"beigebook(\d{6})\.htm", html))):
        for dist in DISTRICTS:
            out.append({"kind": "beige_book", "district": dist, "edition": ym,
                        "url": "%s/monetarypolicy/beigebook%s-%s.htm" % (BASE, ym, dist)})
    return out


def speeches_feed(xml):
    """The speeches RSS -> items with their exact publication times."""
    out = []
    for item in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def tag(t):
            m = re.search(r"<%s>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</%s>" % (t, t), item, re.S)
            return m.group(1).strip() if m else None
        link, pub = tag("link"), tag("pubDate")
        out.append({"kind": "speech", "url": link, "title": tag("title"), "description": tag("description"),
                    "published_at": parsedate_to_datetime(pub).astimezone(_dt.timezone.utc) if pub else None})
    return out


def published_at(entry, page_html):
    """The moment a Fed document became public, by the rules in the docstring."""
    if entry.get("published_at"):
        return entry["published_at"]
    text = html_to_text(page_html)
    if entry["kind"] == "fomc_statement":
        m = re.search(r"For release at (\d{1,2}):(\d{2}) (a|p)\.m\.", text)
        d = entry["release_date"]
        if m:
            h = int(m.group(1)) % 12 + (12 if m.group(3) == "p" else 0)
            return at_time(d, h, int(m.group(2)))
        return end_of_day(d)
    if entry["kind"] == "fomc_minutes":
        return end_of_day(entry["release_date"]) if entry.get("release_date") else None
    # Beige Book parts and speeches: the first date in the ARTICLE body. The
    # page's navigation comes first and carries no date (first live run: every
    # 2026 Beige Book part failed on the first 3,000 characters of the text).
    # The Board's pages carry "Last Update: <date>" (2026-07 Beige Book parts:
    # July 15, 2026, the release day). A later edit can only move it LATER, the
    # safe direction for a rewind. Otherwise the first full date in the article.
    lu = re.search(r"Last Update:\s*([A-Z][a-z]+ \d{1,2}, \d{4})", text)
    if lu:
        return end_of_day(_date(lu.group(1)))
    i = page_html.find('id="article"')
    body = re.sub(r"<[^>]+>", " ", page_html[i:i + 4000]) if i >= 0 else text[:3000]
    d = _date(body)
    return end_of_day(d) if d else None


_SLUG_RULES = [
    # Older URL schemes end in a bare date or "default"; give them the same
    # shape as today's slugs so ids never collide across eras.
    (r"/fomc/minutes/(\d{8})\.htm", r"fomcminutes\1"),
    (r"/boarddocs/press/(\w+)/\d{4}/(\d{8})/?(?:default\.htm)?$", r"press-\1-\2"),
    (r"/newsevents/press/monetary/(\d{8}[a-z])\.htm", r"monetary\1"),
    (r"/fomc/beigebook/\d{4}/(\d{8})/(?:default\.htm)?$", r"beigebook\1"),
]


def slug_for(url):
    """The document id's tail for a Board URL, stable across URL schemes."""
    path = url.split("#")[0]
    for pat, rep in _SLUG_RULES:
        m = re.search(pat, path)
        if m:
            return m.expand(rep)
    return re.sub(r"\.(htm|pdf)$", "", path.rstrip("/").rsplit("/", 1)[-1])


def doc_row(entry, page_html, keep_text=True):
    text = html_to_text(page_html)
    when = published_at(entry, page_html)
    if when is None:
        raise ValueError("no publication date for %s" % entry["url"])
    slug = slug_for(entry["url"])
    doc_id = "fed:" + slug
    if keep_text:
        path = os.path.join(textstore.root(), "cache", "fed", slug + ".txt.gz")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(text)
    # The page's <title> ("Federal Reserve Board - Federal Reserve issues FOMC
    # statement"); the first text line was a byte-order mark on live pages.
    tm = re.search(r"<title>(.*?)</title>", page_html or "", re.S | re.I)
    page_title = re.sub(r"\s+", " ", tm.group(1)).replace("\ufeff", "").strip() if tm else ""
    page_title = re.sub(r"^Federal Reserve Board\s*-\s*", "", page_title)
    title = entry.get("title") or page_title or next((l for l in text.splitlines() if l.strip()), slug)[:200]
    return {
        "doc_id": doc_id, "source": SOURCE, "kind": entry["kind"], "url": entry["url"], "title": title,
        "published_at": when, "recorded_at": textstore._now(), "entity_ids": ["inst:us-fed"],
        "language": "en", "chars": len(text), "content_hash": hashlib.sha256(text.encode()).hexdigest(),
        "raw_kept": keep_text,
        "meta": {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in entry.items()
                 if k in ("key_date", "release_date", "district", "edition", "description")},
    }


# ---- history (backfill, #57) ------------------------------------------------------

MINUTES_THREE_WEEKS_FROM = _dt.date(2004, 12, 14)   # minutes 3 weeks after the meeting from here on


def historical_entries(html):
    """One year's FOMC historical page (fomchistoricalYYYY.htm) -> statements,
    minutes and Beige Book editions, across the URL schemes of 1996-2020.

    Minutes release dates come from "Released <date>" beside the link when the
    page prints it. Otherwise by the Fed's own rule, chosen to err LATE: from
    December 2004 three weeks after the meeting; before that, three days after
    the next meeting (they were released a few days after it)."""
    out, seen = [], set()

    def add(e):
        if e["url"] not in seen:
            seen.add(e["url"])
            out.append(e)

    for m in re.finditer(r'href="((?:/newsevents/pressreleases/monetary|/newsevents/press/monetary/)(\d{8})([a-z])\.htm)"',
                         html):
        d = _dt.datetime.strptime(m.group(2), "%Y%m%d").date()
        add({"kind": "fomc_statement" if m.group(3) == "a" else "monetary_release", "url": BASE + m.group(1),
             "key_date": d, "release_date": d})
    for m in re.finditer(r'href="(/boarddocs/press/(?:general|monetary)/\d{4}/(\d{8})/?(?:default\.htm)?)"', html):
        d = _dt.datetime.strptime(m.group(2), "%Y%m%d").date()
        add({"kind": "fomc_statement", "url": BASE + m.group(1), "key_date": d, "release_date": d})

    minutes = []
    for m in re.finditer(r'href="((?:/fomc/minutes/|/monetarypolicy/fomcminutes)(\d{8})\.htm)(?:#[^"]*)?"', html):
        d = _dt.datetime.strptime(m.group(2), "%Y%m%d").date()
        near = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html[m.end():m.end() + 300]))
        rel = re.search(r"Released\s+([A-Z][a-z]+ \d{1,2}, \d{4})", near)
        minutes.append({"kind": "fomc_minutes", "url": BASE + m.group(1), "key_date": d,
                        "release_date": _date(rel.group(1)) if rel else None,
                        "release_basis": "page" if rel else None})
    minutes = list({e["url"]: e for e in minutes}.values())
    minutes.sort(key=lambda e: e["key_date"])
    for i, e in enumerate(minutes):
        if e["release_date"]:
            continue
        if e["key_date"] >= MINUTES_THREE_WEEKS_FROM:
            e["release_date"], e["release_basis"] = e["key_date"] + _dt.timedelta(days=21), "rule:3_weeks"
        elif i + 1 < len(minutes):
            e["release_date"] = minutes[i + 1]["key_date"] + _dt.timedelta(days=3)
            e["release_basis"] = "rule:after_next_meeting"
        # the year's last pre-2005 minutes: the next meeting is on next year's page; left undated and skipped
    for e in minutes:
        if e["release_date"]:
            add(e)

    pdf_dates = {d[:6]: d for d in re.findall(r"(?:fullreport|BeigeBook_)(\d{8})\.pdf", html)}
    for m in re.finditer(r'href="(/fomc/beigebook/\d{4}/(\d{8})/default\.htm)"', html):
        d = _dt.datetime.strptime(m.group(2), "%Y%m%d").date()
        add({"kind": "beige_book", "url": BASE + m.group(1), "edition": m.group(2)[:6], "district": "summary",
             "published_at": end_of_day(d)})
    for m in re.finditer(r'href="(/monetarypolicy/(?:beigebook/)?beigebook(\d{6,8})\.htm)"', html):
        code = m.group(2)
        full = code if len(code) == 8 else pdf_dates.get(code)
        e = {"kind": "beige_book", "url": BASE + m.group(1), "edition": code[:6], "district": "summary"}
        if full:
            e["published_at"] = end_of_day(_dt.datetime.strptime(full, "%Y%m%d").date())
        add(e)
    return out


def _release_day(e):
    if e.get("published_at"):
        return e["published_at"].astimezone(ET).date()
    return e.get("release_date")


def ingest_history(start, end, known=(), fetch=None, log=print):
    """Store the Fed's FOMC statements, minutes and Beige Books published in
    [start, end]. Years up to 2020 come from the historical pages; later years
    from the current calendar (fomc_calendar) and the Beige Book index (each
    edition's summary page). Returns counts."""
    fetch = fetch or globals()["fetch"]
    entries = []
    for year in range(start.year, end.year + 1):
        if year <= 2020:
            entries += historical_entries(fetch("/monetarypolicy/fomchistorical%d.htm" % year))
        else:
            cal = fetch("/monetarypolicy/fomccalendars.htm")
            entries += [e for e in fomc_calendar(cal) if e["key_date"].year == year]
            for ym in sorted(set(re.findall(r"beigebook(%d\d{2})\.htm" % year,
                                            fetch("/monetarypolicy/publications/beige-book-default.htm")))):
                entries.append({"kind": "beige_book", "url": "%s/monetarypolicy/beigebook%s.htm" % (BASE, ym),
                                "edition": ym, "district": "summary"})
    entries = list({e["url"]: e for e in entries}.values())
    todo = []
    for e in entries:
        day = _release_day(e)
        if day is not None and not (start <= day <= end):
            continue
        if "fed:" + slug_for(e["url"]) in known:
            continue
        todo.append(e)
    rows, errors = [], []
    for e in todo:
        try:
            row = doc_row(e, fetch(e["url"]))
            if row["published_at"].astimezone(ET).date() > end or row["published_at"].astimezone(ET).date() < start:
                continue                 # an undated edition whose page date fell outside the range
            if e.get("release_basis"):
                row["meta"]["release_basis"] = e["release_basis"]
            rows.append(row)
        except Exception as exc:
            errors.append("%s: %s" % (e["url"], str(exc)[:120]))
            log("fed history: %s %s" % (e["url"], exc))
    textstore.append("documents", rows)
    by_kind = {}
    for r in rows:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    return {"candidates": len(todo), "new": len(rows), "errors": len(errors), "by_kind": by_kind,
            "first_errors": errors[:5]}


# ---- network (isolated; not used by the tests) ------------------------------

def fetch(path_or_url):
    from .. import net
    url = path_or_url if path_or_url.startswith("http") else BASE + path_or_url
    body, _ = net.get(url)
    return body.decode("utf-8", "replace") if isinstance(body, bytes) else body


def ingest(entries, since=None):
    """Fetch and store every entry published on or after `since` (a date)."""
    rows = []
    for e in entries:
        if since and e.get("release_date") and e["release_date"] < since:
            continue
        try:
            rows.append(doc_row(e, fetch(e["url"])))
        except Exception as exc:        # a missing page is reported, never silently skipped
            rows.append(None)
            print("fed: %s %s" % (e["url"], exc))
    rows = [r for r in rows if r]
    textstore.append("documents", rows)
    return rows


# ---- FOMC transcripts (cb-text batch) ----------------------------------------------
#
# The Board publishes each meeting's (and each conference call's) transcript as a
# PDF only: /monetarypolicy/files/FOMC<YYYYMMDD>meeting.pdf or ...confcall.pdf,
# linked from the year's historical page (fomchistorical<YYYY>.htm, 1996-2020) or
# fomccalendars.htm (later years). There is no HTML or text version (a .htm and a
# .txt twin both answer 404, checked 2026-11-04), and the venv has no PDF reader, so
# only the listing and metadata are stored: link, meeting date, kind. Text is NOT
# kept (`raw_kept` False); the PDF is permanent and `pdftotext` (poppler, present on
# this machine) can read one on demand.
#
# **Release date.** The Board's pages print a release date for minutes ("Released
# Oct 7, 2008") but none for transcripts, and state no rule more precise than the
# FOMC's five-year lag. The only physical evidence per file is the HTTP
# Last-Modified of the PDF, so that is `published_at` (exact time, UTC). Measured
# 2026-11-04 on the Board's server, one batch per year of meetings:
#   meetings of 2008 -> Fri 21 Mar 2014 13:58-13:59 GMT
#   meetings of 2011 -> Thu 12 Jan 2017 14:57-14:59 GMT
#   meetings of 2019 -> Fri 10 Jan 2025 15:00-15:01 GMT
#   meetings of 2020 -> Fri 16 Jan 2026 15:00-15:01 GMT
# i.e. in recent years the whole year is released together in the second or third
# week of January, six calendar years later. Older batches (1996, 2001: Fri 2 Aug
# 2013) carry the date of a later re-upload, so for them Last-Modified is an UPPER
# bound on the release (late, never early). "Five years after the meeting" is NOT the
# rule: it would be early by 4 to 12 months.

TRANSCRIPT_FIRST_YEAR = 1996      # the first historical page


def transcript_entries(html, year):
    """A year's historical page (or the calendar page) -> transcript entries for that year's meetings."""
    out = []
    pat = r'href="(/monetarypolicy/files/FOMC(%d\d{4})(meeting|confcall)\.pdf)"' % year
    for path, ymd, what in sorted(set(re.findall(pat, html))):
        d = _dt.datetime.strptime(ymd, "%Y%m%d").date()
        out.append({"kind": "fomc_transcript", "url": BASE + path, "key_date": d, "transcript_of": what})
    return out


def transcript_row(entry, last_modified, recorded_at=None):
    """An entry plus the PDF's HTTP Last-Modified header -> document row (no text)."""
    if not last_modified:
        raise ValueError("no Last-Modified for %s" % entry["url"])
    when = parsedate_to_datetime(last_modified).astimezone(_dt.timezone.utc)
    d = entry["key_date"]
    what = "conference call" if entry["transcript_of"] == "confcall" else "meeting"
    return {
        "doc_id": "fed:" + slug_for(entry["url"]), "source": SOURCE, "kind": "fomc_transcript", "url": entry["url"],
        "title": "FOMC %s transcript, %s" % (what, d.strftime("%d %B %Y").lstrip("0")),
        "published_at": when, "recorded_at": recorded_at or textstore._now(), "entity_ids": ["inst:us-fed"],
        "language": "en", "chars": None, "content_hash": None, "raw_kept": False,
        "meta": {"key_date": d.isoformat(), "transcript_of": entry["transcript_of"],
                 "release_basis": "http_last_modified", "last_modified": last_modified, "format": "pdf",
                 "text_kept": False},
    }


def _transcript_page(year, fetch, cal):
    if year <= 2020:
        return fetch("/monetarypolicy/fomchistorical%d.htm" % year), cal
    cal = cal or fetch("/monetarypolicy/fomccalendars.htm")
    return cal, cal


def ingest_transcripts(start, end, known=(), fetch=None, head=None, years=None, log=print):
    """Store the transcripts the Board RELEASED in [start, end] (by Last-Modified, UTC day),
    listing only. `fetch(path)` returns a page's HTML; `head(url)` returns Last-Modified.
    Meeting years scanned: `years`, else every year from 1996 to end.year - 5 (releases lag
    the meeting by 5-6 years; old batches were re-uploaded in 2013, so no lower bound
    beyond the first page). Returns counts."""
    fetch = fetch or globals()["fetch"]
    head = head or head_last_modified
    years = years or range(TRANSCRIPT_FIRST_YEAR, end.year - 4)
    rows, errors, listed, cal = [], [], 0, None
    for year in years:
        html, cal = _transcript_page(year, fetch, cal)
        entries = transcript_entries(html, year)
        listed += len(entries)
        for e in entries:
            if "fed:" + slug_for(e["url"]) in known:
                continue
            try:
                row = transcript_row(e, head(e["url"]))
            except Exception as exc:
                errors.append("%s: %s" % (e["url"], str(exc)[:120]))
                log("fed transcripts: %s %s" % (e["url"], exc))
                continue
            if start <= row["published_at"].date() <= end:
                rows.append(row)
    textstore.append("documents", rows)
    return {"listed": listed, "new": len(rows), "errors": len(errors), "first_errors": errors[:5],
            "first": min((r["published_at"] for r in rows), default=None),
            "last": max((r["published_at"] for r in rows), default=None)}


def job_fed_transcripts(day, known, fetch=None, head=None):
    """Capture-job shape. The Board releases a year's transcripts in one January batch, so
    this scans the meeting years that can be due (day.year - 6 and - 5) and stores any
    transcript whose file is dated on or before `day`."""
    fetch = fetch or globals()["fetch"]
    head = head or head_last_modified
    rows, errors, cal = [], [], None
    for year in (day.year - 6, day.year - 5):
        if year < TRANSCRIPT_FIRST_YEAR:
            continue
        try:
            html, cal = _transcript_page(year, fetch, cal)
        except Exception as exc:         # one year's page failing must not hide the other
            errors.append("page %d: %s" % (year, str(exc)[:120]))
            continue
        for e in transcript_entries(html, year):
            if "fed:" + slug_for(e["url"]) in known:
                continue
            try:
                row = transcript_row(e, head(e["url"]))
            except Exception as exc:
                errors.append("%s: %s" % (e["url"], str(exc)[:120]))
                continue
            if row["published_at"].date() <= day:
                rows.append(row)
    textstore.append("documents", rows)
    return ("ok" if not errors else "partial"), {"new": len(rows), "errors": len(errors), "first_errors": errors[:5]}


def head_last_modified(url):
    import urllib.request
    from .. import net
    net._throttle(url.split("/")[2])
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": net.UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.headers.get("Last-Modified")
    except Exception as exc:
        raise net.NetError("HEAD %s failed: %s" % (url, exc), url=url, transport=True)
