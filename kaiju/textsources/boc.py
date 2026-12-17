"""Bank of Canada speeches, rate announcements and Monetary Policy Reports (cb-text batch). Tier A.

**Terms.** https://www.bankofcanada.ca/terms/ (section 1, verified 2026-11-04): "the
Bank permits you to freely use, copy, distribute and transmit its website content
under the following terms: 1.1. Attribution You must attribute the Bank of Canada as
the source of the content, and indicate if changes were made." Open, so tier A.
The pages have permanent addresses, so title, description and link are stored, not
a copy of the text.

**Where the lists come from.** The Bank's WordPress site serves one RSS 1.0 (RDF) feed
per content type, 10 items a page, with `?paged=N` reaching the whole archive:
`https://www.bankofcanada.ca/content_type/<type>/feed/?paged=N`. Measured 2026-11-04:
`speeches` 138 pages back to 1995-03, `press-releases` 83 pages back to 1991-02,
`mpr` and `summary-of-deliberations` (from February 2023) also paged. Each item has
`dc:date`, title, link, a description (for a rate decision: its first paragraph) and,
for a speech, the speaker (`cb:nameAsWritten`).

**Which press releases.** The press-release feed is mostly appointments and awards.
Only rate announcements are kept (`is_rate_announcement`): the URL contains
`fad-press-release` (the fixed announcement date releases) or the title names the
overnight rate or Bank Rate, minus schedules and consultations. The skipped count is
returned.

**Time.** `dc:date` carries a "+00:00" offset but is the site's LOCAL clock: the
fixed-announcement-date release of 2015-12-02, made at 10:00 Ottawa time, is stamped
`10:00:13+00:00`. So the clock time is read as America/Toronto time (a shift of 4-5
hours LATER than reading it as UTC: late, never early). A time of 00:00 (the legacy
posts carry `00:00:33`) is a date only and becomes the END of that day, Ottawa time.

**Document ids.** `boc:<path>`, e.g. `boc:2015_12_fad-press-release-2015-12-02`.

Pure ASCII by project convention.
"""

import datetime as _dt
import html as _html
import re
import urllib.parse

from . import cbcommon as cb

SOURCE = "boc_text"
BASE = "https://www.bankofcanada.ca"
FEED = BASE + "/content_type/%s/feed/?paged=%d"
FEEDS = {"speeches": "central_bank_speech", "press-releases": "policy_rate_decision",
         "mpr": "forward_guidance", "summary-of-deliberations": "forward_guidance"}
KIND = {"speeches": "speech", "press-releases": "rate_announcement", "mpr": "monetary_policy_report",
        "summary-of-deliberations": "summary_of_deliberations"}
ENTITY = "inst:boc"
RATE_TITLE = re.compile(r"\b(overnight rate|Bank Rate|policy interest rate|key policy rate)\b", re.I)
NOT_RATE = re.compile(r"schedule|consultation|publishes|survey|appoint", re.I)

ITEM = re.compile(r'<item rdf:about="([^"]+)">(.*?)</item>', re.S)


def _tag(body, name):
    m = re.search(r"<%s>(.*?)</%s>" % (name, name), body, re.S)
    return _html.unescape(re.sub(r"\s+", " ", m.group(1)).strip()) if m else None


def is_rate_announcement(title, url):
    if "fad-press-release" in (url or ""):
        return True
    return bool(RATE_TITLE.search(title or "")) and not NOT_RATE.search(title or "")


def local_to_utc(stamp):
    """'2015-12-02T10:00:13+00:00' (really Ottawa local clock) -> (UTC datetime, basis)."""
    d = _dt.datetime.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")
    if d.hour == 0 and d.minute == 0:
        return cb.end_of_day(d.date(), cb.OTTAWA), "end_of_day_ottawa"
    return d.replace(tzinfo=cb.OTTAWA).astimezone(_dt.timezone.utc), "feed_local_clock"


def parse_feed(xml):
    """One feed page -> list of items. Raises on a page that is not the feed (blocked, changed)."""
    if "<rdf:RDF" not in xml[:2000]:
        raise ValueError("Bank of Canada feed: not an RDF feed (starts %r)" % xml[:80])
    out = []
    for url, body in ITEM.findall(xml):
        stamp = _tag(body, "dc:date")
        if not stamp:
            raise ValueError("Bank of Canada feed item %s has no dc:date" % url)
        out.append({"url": url, "title": _tag(body, "title") or url, "description": _tag(body, "description"),
                    "stamp": stamp, "speaker": _tag(body, "cb:nameAsWritten")})
    return out


def doc_id(url):
    path = urllib.parse.urlparse(url).path.strip("/")
    return "boc:" + path.replace("/", "_")


def rows_for(items, feed, recorded_at=None):
    """Feed items of one content type -> (documents, mentions, skipped)."""
    docs, mentions, skipped = [], [], 0
    for it in items:
        if feed == "press-releases" and not is_rate_announcement(it["title"], it["url"]):
            skipped += 1
            continue
        if feed == "speeches" and re.search(r"\((Audio|Video)\)\s*$", it["title"]):
            skipped += 1           # the recording of a speech already listed under its own title
            continue
        when, basis = local_to_utc(it["stamp"])
        d = cb.doc_row(SOURCE, doc_id(it["url"]), KIND[feed], it["url"], it["title"], when, ENTITY, None,
                       keep_text=False, recorded_at=recorded_at,
                       meta={"feed": feed, "speaker": it["speaker"], "description": it["description"],
                             "feed_stamp": it["stamp"], "time_basis": basis})
        docs.append(d)
        who = it["speaker"]
        what = ("Bank of Canada speech by %s: %s" % (who, it["title"])) if (who and feed == "speeches") else \
               ("Bank of Canada: " + it["title"])
        mentions.append(cb.mention_row(d, ENTITY, "Bank of Canada", what, FEEDS[feed], "rule:boc-feed",
                                       evidence=it["description"] or it["title"],
                                       happened_on=it["stamp"][:10]))
    return docs, mentions, skipped


def ingest(items, feed):
    docs, mentions, skipped = rows_for(items, feed)
    return cb.store(docs, mentions), skipped


def history(start, end, known=(), fetch=None, feeds=tuple(FEEDS), max_pages=300):
    """Store items dated in [start, end] (Ottawa day of the feed stamp) that are not known.
    Feeds are newest first, so paging stops at the first page that ends before `start`.
    `fetch(url)` returns the feed text. Returns counts per feed."""
    fetch = fetch or fetch_text
    out = {"new": 0, "errors": 0, "by_feed": {}, "skipped_press_releases": 0}
    for feed in feeds:
        todo, page, seen = [], 1, set()
        while page <= max_pages:
            try:
                items = parse_feed(fetch(FEED % (feed, page)))
            except _NotFound:
                break                      # paged past the last page
            if not items:
                break
            for it in items:
                day = _dt.date.fromisoformat(it["stamp"][:10])
                if start <= day <= end and doc_id(it["url"]) not in known and doc_id(it["url"]) not in seen:
                    seen.add(doc_id(it["url"]))     # a post can sit on two pages while the archive shifts
                    todo.append(it)
            if _dt.date.fromisoformat(items[-1]["stamp"][:10]) < start:
                break
            page += 1
        else:
            raise ValueError("Bank of Canada feed %s: more than %d pages" % (feed, max_pages))
        n, skipped = ingest(todo, feed) if todo else (0, 0)
        out["by_feed"][feed] = n
        out["new"] += n
        out["skipped_press_releases"] += skipped
    return out


def job_boc_text(day, known, fetch=None):
    """Capture-job shape: (status, info). Page 1 of each feed, items stamped on or before `day`."""
    fetch = fetch or fetch_text
    new, errors = 0, []
    for feed in FEEDS:
        try:
            items = [i for i in parse_feed(fetch(FEED % (feed, 1)))
                     if i["stamp"][:10] <= day.isoformat() and doc_id(i["url"]) not in known]
        except Exception as exc:
            errors.append("%s: %s" % (feed, str(exc)[:120]))
            continue
        if items:
            new += ingest(items, feed)[0]
    return ("ok" if not errors else "partial"), {"new": new, "errors": len(errors), "first_errors": errors[:5]}


# ---- network (isolated; not used by the tests) ---------------------------------------

class _NotFound(Exception):
    pass


def fetch_text(url):
    from .. import net
    try:
        body, _ = net.get(url, retries=2)
    except net.NetError as exc:
        if exc.status == 404:
            raise _NotFound(url)
        raise
    return body.decode("utf-8", "replace")
