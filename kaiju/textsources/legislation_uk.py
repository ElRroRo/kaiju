"""UK legislation from legislation.gov.uk (batch world-rest). Tier A.

`https://www.legislation.gov.uk/<types>/<year>/data.csv?results-count=100&page=<N>`
(the same data as the Atom `data.feed`, as CSV), keyless. Licence, from the
site's own footer on 2026-11-05: "All content is available under the Open
Government Licence v3.0 except where otherwise stated"; the licence's grant
(nationalarchives.gov.uk, same day): "You are free to: copy, publish,
distribute and transmit the Information; adapt the Information; exploit the
Information commercially and non-commercially".

**One document per item**: Acts and Measures of every UK legislature (ukpga,
ukla, asp, anaw, asc, mwa, nia, ukcm, aosp) and statutory instruments (uksi,
ssi, wsi, nisr, nisi). The site's `all` feed is NOT used: asked for 2008 it
returns 91 EU regulations ("eur") of 100, retained EU law that EUR-Lex already
supplies (the `year` query parameter on `/all/data.csv` is ignored, and a loop
over it never ends). Title and, for Acts, the long-title summary; the link is the item's own
page. No text.

**The date trap, found twice.** The feed's `PUBLISHED` is when the record was
imported into the site: 2020/1671 (an SI of December 2020) says 2023-05-17.
The item's own date is `CreationDate` (the day it was made, or received Royal
Assent). That is the date used. Measured on 2026-11-05 on the 2020 SIs the
column is empty for 369 of the 2,499 items of 2020 (15%; 0 of 3,067 in 2001).
For such an item `PUBLISHED` stands in ONLY when it falls in the item's own
legislation year (it is then the day the record went online: late, still in the
right year; `meta.made_basis` says so); an item whose `PUBLISHED` is in a later
year (an import) has no usable date and is NOT stored (`history()` reports it as
`undated`).

**Time (the choice).** `published_at` is the END of the `CreationDate` day in
London, unless `PUBLISHED` itself falls 0 to 14 days after it, in which case the
record really was put online then and that instant is used (a midnight-exact
`PUBLISHED`, as old Acts carry, is read as a date and ends that day). The item is
public once it is made and laid or assented, but not provably before; so late.

**Paging and cost.** The year filter has no date-range companion: every
request returns the whole year in 100-row pages, in no date order, so a range is
served by reading each of its years completely (measured 2026-11-05: 2001 31 pages, 3,067 items, 138 s; 2020 25 pages, 2,499
items, 175 s)
and keeping the items made inside the range. The daily job reads the current
year (and the last year in January) this way.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io

from . import cbcommon as cb

SOURCE = "legislation_uk"
TYPES = "ukpga+ukla+asp+anaw+asc+mwa+nia+uksi+ssi+wsi+nisr+nisi+ukcm+aosp"
BASE = "https://www.legislation.gov.uk/%s/%d/data.csv"
PAGE = 100
MAX_PAGES = 150
PUBLISH_LAG_DAYS = 14
ID_PREFIX = "http://www.legislation.gov.uk/id/"

KIND = {"ukpga": "act", "ukla": "act", "asp": "act", "anaw": "act", "asc": "act", "mwa": "measure", "nia": "act",
        "aosp": "act", "apgb": "act", "aep": "act", "aip": "act", "mnia": "measure",
        "uksi": "statutory_instrument", "wsi": "statutory_instrument", "ssi": "statutory_instrument",
        "nisr": "statutory_instrument", "nisi": "statutory_instrument", "ukdsi": "draft_statutory_instrument",
        "sdsi": "draft_statutory_instrument", "wdsi": "draft_statutory_instrument", "nidsr": "draft_statutory_instrument"}


def parse(text):
    """CSV text -> list of item dicts. Raises on text without the expected columns."""
    rd = csv.DictReader(io.StringIO(text))
    need = {"ID", "TITLE", "PUBLISHED", "CreationDate"}
    if not rd.fieldnames or not need <= set(rd.fieldnames):
        raise ValueError("legislation.gov.uk CSV lacks columns %s: %r" % (sorted(need), (rd.fieldnames or [])[:6]))
    out = []
    for r in rd:
        if not r.get("ID"):
            continue
        path = r["ID"][len(ID_PREFIX):] if r["ID"].startswith(ID_PREFIX) else r["ID"].split("/id/")[-1]
        pub = r["PUBLISHED"]
        out.append({"path": path, "type": path.split("/")[0], "title": (r["TITLE"] or "").strip(),
                    "summary": (r.get("SUMMARY") or "").strip() or None,
                    "created": _dt.date.fromisoformat(r["CreationDate"]) if r.get("CreationDate") else None,
                    "published": _dt.datetime.fromisoformat(pub.replace("Z", "+00:00")) if pub else None,
                    "category": r.get("CATEGORY") or None})
    return out


def made_date(item):
    """(date, basis): the item's own date, or - for an item with no CreationDate - the day the record was put
    online, but only when that falls in the item's own legislation year (an import years later is no date at all)."""
    if item["created"] is not None:
        return item["created"], "creation_date"
    p = item["published"]
    if p is not None:
        d = p.astimezone(cb.LONDON).date()
        if str(d.year) == item["path"].split("/")[1]:
            return d, "feed_published_fallback"
    return None, "undated"


def published_at(item):
    c, p = made_date(item)[0], item["published"]
    eod = cb.end_of_day(c, cb.LONDON)
    if p is not None:
        pl = p.astimezone(cb.LONDON)
        if c <= pl.date() <= c + _dt.timedelta(days=PUBLISH_LAG_DAYS):
            if p.astimezone(_dt.timezone.utc).time() == _dt.time(0, 0):
                return cb.end_of_day(pl.date(), cb.LONDON)
            return p.astimezone(_dt.timezone.utc)
    return eod


def doc_id(item):
    return "legislation_uk:" + item["path"].replace("/", "_")


def rows_for(items, recorded_at=None):
    docs, mentions = [], []
    for it in items:
        made, basis = made_date(it)
        if made is None:
            raise ValueError("%s has no usable date; filter undated items before rows_for" % it["path"])
        kind = KIND.get(it["type"], "legislation")
        when = published_at(it)
        d = cb.doc_row(SOURCE, doc_id(it), kind, "https://www.legislation.gov.uk/" + it["path"], it["title"], when,
                       None, None, keep_text=False, recorded_at=recorded_at,
                       meta={"type": it["type"], "made": made.isoformat(), "made_basis": basis, "summary": it["summary"],
                             "category": it["category"], "feed_published": it["published"].isoformat() if it["published"] else None,
                             "time_basis": "feed_published" if when != cb.end_of_day(made, cb.LONDON) else "end_of_day_london"})
        docs.append(d)
        m = cb.mention_row(d, None, "UK legislation", "UK %s: %s" % (kind.replace("_", " "), it["title"]),
                           "legislative_act", "rule:legislation_uk", evidence=it["summary"] or it["title"],
                           happened_on=made.isoformat())
        m["entity_type"] = "government"
        mentions.append(m)
    return docs, mentions


def ingest(items):
    docs, mentions = rows_for(items)
    return cb.store(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _fetch(url):
    from .. import net
    body, _ = net.get(url, accept="text/csv")
    return body.decode("utf-8", "replace")


def fetch_year(year, fetch=None):
    """Every item of the given legislation year, all pages."""
    fetch = fetch or _fetch
    out, seen = [], set()
    for page in range(1, MAX_PAGES + 1):
        rows = parse(fetch("%s?results-count=%d&page=%d" % (BASE % (TYPES, year), PAGE, page)))
        for r in rows:
            if r["path"] not in seen:
                seen.add(r["path"])
                out.append(r)
        if len(rows) < PAGE:
            return out
    raise ValueError("legislation.gov.uk year %d passed %d pages" % (year, MAX_PAGES))


def history(start, end, known=(), fetch=None):
    """Items MADE in start..end. Reads each year in full (see the module docstring)."""
    items, undated, fallback, seen = [], 0, 0, 0
    for y in range(start.year, end.year + 1):
        got = fetch_year(y, fetch)
        seen += len(got)
        for it in got:
            made, basis = made_date(it)
            if made is None:
                undated += 1
            elif start <= made <= end and doc_id(it) not in known:
                items.append(it)
                fallback += basis == "feed_published_fallback"
    n = ingest(items) if items else 0
    dates = [made_date(i)[0] for i in items]
    return {"new": n, "seen": seen, "undated": undated, "dated_by_feed_published": fallback, "errors": [],
            "first": min(dates, default=None), "last": max(dates, default=None)}


def job_legislation_uk(day, known, fetch=None, lookback_days=14):
    res = history(day - _dt.timedelta(days=lookback_days), day, known=known, fetch=fetch)
    return "ok", {"new": res["new"], "undated": res["undated"]}
