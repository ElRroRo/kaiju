"""Bank of England speeches and Monetary Policy Committee releases (cb-text batch). Tier B.

**Terms (tier B).** https://www.bankofengland.co.uk/legal, verified 2026-11-04:
"You may ... download, display or print the Resources for personal use or internal
use within an individual organisation for non-commercial purposes." and "The Bank
typically grants permission for non-commercial re-use of the Resources, particularly
in an academic or education context." Kaiju sells no data; a user's own use is
theirs to judge (Setup names the terms).
Because the text is the Bank's copyright, only the title, speaker, date and link are
stored (no copy of the speech or the minutes); every page has a permanent address.

**Where the lists come from.** The site's own listing pages call two JSON endpoints
(found in https://www.bankofengland.co.uk/scripts/boe.min.js), both POST, both
returning the result cards as an HTML fragment:
- `/_api/News/RefreshPagedNewsList` with the speeches news type
  (`f949c64a4c88448b9e269d10080b0987`) and a DateFrom/DateTo window: every speech.
- `/_api/Search/RefreshContentPageSearchList` with the page type and taxonomies of
  https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/monetary-policy-summary-and-minutes:
  MPC news releases (the rate decisions), monetary policy summaries and minutes.
The IDs are copied from that page's script block, so they are the ones the site itself uses.
Daily, `https://www.bankofengland.co.uk/rss/speeches` (20 newest, exact pubDate) is read
as well; the two share document ids (`boe:<path>`), so a speech is stored once.

**Time.** The listing cards give a date only, so `published_at` is the END of that
day, London time (23:59:59 Europe/London) in UTC: late, never early. (MPC decisions
are announced at noon London; end of day is the price of not assuming that for 2001.)
The RSS gives a time; where it does, that is used.

Pure ASCII by project convention.
"""

import datetime as _dt
import email.utils
import html as _html
import json
import re
import urllib.parse

from . import cbcommon as cb

SOURCE = "boe_text"
BASE = "https://www.bankofengland.co.uk"
NEWS_API = BASE + "/_api/News/RefreshPagedNewsList"
SEARCH_API = BASE + "/_api/Search/RefreshContentPageSearchList"
RSS_SPEECHES = BASE + "/rss/speeches"
DATASOURCE_ID = "{CE377CC8-BFBC-418B-B4D9-DBC1C64774A8}"
SPEECH_TYPE = "f949c64a4c88448b9e269d10080b0987"
MPC_TYPE = "09f8960ebc384e3589da5349744916ae"
MPC_TAXONOMIES = ["36308a372d1e44ee94e6b5915796c531", "bdad2410fe554128b9f7d680d1066e43",
                  "eb7acc623d7e4af88cb3a581a1ae1ea7"]
ENTITY = "inst:boe"
PAGE_SIZE = 30

CARD = re.compile(r'<a href="(/[^"]+)" class="release[^"]*"\s*>(.*?)</a>', re.S)


def classify(url, title=""):
    """(kind, event_type) from the URL path and the card title."""
    if url.startswith("/speech/"):
        return "speech", "central_bank_speech"
    if url.startswith("/minutes/"):
        return "mpc_minutes", "policy_rate_decision"
    if url.startswith("/monetary-policy-summary-and-minutes/"):
        return "mpc_summary", "policy_rate_decision"
    if url.startswith("/news/") and is_decision(url, title):
        return "mpc_decision", "policy_rate_decision"
    return "mpc_other", "other"


DECISION_TITLE = re.compile(r"(maintains|reduces|raises|increases|cuts|lowers|holds|keeps).{0,40}(interest rates|bank rate)",
                            re.I)


def is_decision(url, title):
    """An MPC rate-decision news release: `/news/<yyyy>/<month>/mpc-...` (not the dates notice) or a
    title such as 'Bank of England Reduces Bank Rate by 1.5 Percentage Points to 3%'."""
    if re.search(r"/news/\d{4}/[a-z]+/mpc-(?!dates)", url):
        return True
    return bool(DECISION_TITLE.search(title or ""))


def result_count(fragment):
    m = re.search(r'id="resultCount"[^>]*>\s*([\d,]+)\s+result', fragment)
    return int(m.group(1).replace(",", "")) if m else None


def parse_results(fragment, first_page=True):
    """An API result fragment -> list of {url, tag, date, title}. On the first page, raises if it
    claims results and gives none (a later page past the end legitimately has no cards)."""
    out = []
    for url, body in CARD.findall(fragment):
        d = re.search(r'datetime="(\d{4}-\d{2}-\d{2})', body)
        t = re.search(r'<h3 itemprop="name" class="list[^"]*">(.*?)</h3>', body, re.S)
        tag = re.search(r'release-tag">(.*?)</div>', body, re.S)
        if not (d and t):
            raise ValueError("BoE listing card for %s has no date or title" % url)
        out.append({"url": url, "date": _dt.date.fromisoformat(d.group(1)),
                    "title": _html.unescape(re.sub(r"\s+", " ", t.group(1)).strip()),
                    "tag": _html.unescape(re.sub(r"<[^>]+>", "", tag.group(1)).strip()) if tag else ""})
    m = re.search(r'id="resultCount"[^>]*>\s*([\d,]+)\s+result', fragment)
    if first_page and not out and m and int(m.group(1).replace(",", "")) > 0:
        raise ValueError("BoE listing says %s results but no cards parsed (layout changed?)" % m.group(1))
    if first_page and not out and not m and "release-result" not in fragment and "NumResults" not in fragment:
        raise ValueError("BoE listing fragment has neither results nor a result count")
    return out


def speaker_of(item):
    m = re.search(r"//\s*(.+)$", item["tag"])
    if m and item["url"].startswith("/speech/"):
        return m.group(1).strip()
    m = re.search(r"speech by (.+)$", item["title"], re.I)
    return m.group(1).strip() if m else None


def doc_id(path):
    return "boe:" + path.strip("/").replace("/", "_")


def rows_for(items, recorded_at=None):
    docs, mentions = [], []
    for it in items:
        kind, etype = classify(it["url"], it["title"])
        when = it.get("published_at") or cb.end_of_day(it["date"], cb.LONDON)
        who = speaker_of(it) if kind == "speech" else None
        d = cb.doc_row(SOURCE, doc_id(it["url"]), kind, BASE + it["url"], it["title"], when, ENTITY, None,
                       keep_text=False, recorded_at=recorded_at,
                       meta={"date": it["date"].isoformat(), "tag": it["tag"], "speaker": who,
                             "description": it.get("description"),
                             "time_basis": it.get("time_basis", "end_of_day_london")})
        docs.append(d)
        what = ("Bank of England speech by %s: %s" % (who, it["title"])) if who else ("Bank of England: " + it["title"])
        mentions.append(cb.mention_row(d, ENTITY, "Bank of England", what, etype, "rule:boe-listing",
                                       evidence=it.get("description") or it["title"],
                                       happened_on=it["date"].isoformat()))
    return docs, mentions


def ingest(items):
    docs, mentions = rows_for(items)
    return cb.store(docs, mentions)


# ---- history ------------------------------------------------------------------------

def speeches_form(start, end, page):
    return [("SearchTerm", ""), ("Id", DATASOURCE_ID), ("PageSize", PAGE_SIZE), ("NewsTypes[]", SPEECH_TYPE),
            ("Taxonomies[]", ""), ("Page", page), ("Direction", 1),
            ("DateFrom", start.isoformat()), ("DateTo", (end + _dt.timedelta(days=1)).isoformat()),
            ("Grid", "false"), ("InfiniteScrolling", "false")]


MPC_TOPIC = "b39ffeb3121f464796507d53cc78e1ec"      # the "Monetary Policy Committee (MPC)" topic refiner
MPC_KINDS = ("mpc_decision", "mpc_minutes", "mpc_summary")


def mpc_topic_form(start, end, page):
    """The news listing filtered by the MPC topic: reaches the 2001-2005 rate decisions, which the
    summary-and-minutes listing does not hold."""
    return [("SearchTerm", ""), ("Id", DATASOURCE_ID), ("PageSize", PAGE_SIZE), ("Taxonomies[]", MPC_TOPIC),
            ("Page", page), ("Direction", 1), ("DateFrom", start.isoformat()),
            ("DateTo", (end + _dt.timedelta(days=1)).isoformat()), ("Grid", "false"), ("InfiniteScrolling", "false")]


def mpc_form(start, end, page):
    f = [("SearchTerm", ""), ("Id", DATASOURCE_ID), ("PageSize", 40), ("ReleaseTypes[]", MPC_TYPE)]
    f += [("Taxonomies[]", t) for t in MPC_TAXONOMIES]
    f += [("Page", page), ("OrderBy", 4), ("DateFrom", start.isoformat()),
          ("DateTo", (end + _dt.timedelta(days=1)).isoformat()), ("ShowResultImage", 0)]
    return f


def _pages(post, url, form_fn, start, end, size, max_pages=200):
    items, page = [], 1
    while page <= max_pages:
        payload = post(url, form_fn(start, end, page))
        if page == 1 and str(payload.get("NumResults")) == "0":
            return items                   # the Search API's own count says nothing matches
        got = parse_results(payload["Results"], first_page=(page == 1))
        items += got
        total = payload.get("NumResults")
        if total is None:
            total = result_count(payload["Results"])
        if total is not None and len(items) >= int(total):
            return items
        if len(got) < size:
            if total is not None and len(items) < int(total):
                raise ValueError("BoE listing %s..%s: page %d ended at %d of %s results"
                                 % (start, end, page, len(items), total))
            return items
        page += 1
    raise ValueError("BoE listing: more than %d pages for %s..%s" % (max_pages, start, end))


def history(start, end, known=(), post=None, step_months=12):
    """Store BoE speeches and MPC releases dated in [start, end] that are not known.
    `post(url, form)` returns the decoded JSON. Windows of `step_months` keep each
    query small. Returns counts per kind."""
    post = post or post_form
    items, seen = [], set()
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        a = max(start, _dt.date(y, m, 1))
        nm = m + step_months
        ny, nm = y + (nm - 1) // 12, (nm - 1) % 12 + 1
        b = min(end, _dt.date(ny, nm, 1) - _dt.timedelta(days=1))
        for url, fn, size, only in ((NEWS_API, speeches_form, PAGE_SIZE, None), (SEARCH_API, mpc_form, 40, None),
                                    (NEWS_API, mpc_topic_form, PAGE_SIZE, MPC_KINDS)):
            for it in _pages(post, url, fn, a, b, size):
                if only and classify(it["url"], it["title"])[0] not in only:
                    continue
                if it["url"] not in seen and doc_id(it["url"]) not in known:
                    seen.add(it["url"])
                    items.append(it)
        y, m = ny, nm
    n = ingest(items) if items else 0
    by_kind = {}
    for it in items:
        k = classify(it["url"], it["title"])[0]
        by_kind[k] = by_kind.get(k, 0) + 1
    return {"new": n, "errors": 0, "by_kind": by_kind,
            "first": min((i["date"] for i in items), default=None),
            "last": max((i["date"] for i in items), default=None)}


# ---- daily ---------------------------------------------------------------------------

def parse_rss(xml):
    """The speeches RSS -> items with exact times. Raises on a feed with no items."""
    out = []
    for item in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def tag(t):
            m = re.search(r"<%s>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</%s>" % (t, t), item, re.S)
            return _html.unescape(m.group(1).strip()) if m else None
        link, pub = tag("link"), tag("pubDate")
        if not (link and pub):
            raise ValueError("BoE RSS item lacks link or pubDate")
        when = email.utils.parsedate_to_datetime(re.sub(r"\sZ$", " +0000", pub))
        if when.tzinfo is None:
            when = when.replace(tzinfo=_dt.timezone.utc)
        when = when.astimezone(_dt.timezone.utc)
        path = urllib.parse.urlparse(link).path
        title = tag("title") or path
        out.append({"url": path, "date": when.astimezone(cb.LONDON).date(), "published_at": when,
                    "title": title, "tag": "Speech", "description": tag("description"),
                    "time_basis": "rss_pubDate"})
    if not out:
        raise ValueError("BoE speeches RSS has no items")
    return out


def job_boe_text(day, known, fetch=None, post=None, lookback_days=14):
    """Capture-job shape: (status, info). RSS for speeches (exact times) plus the MPC listing for the last days."""
    fetch = fetch or fetch_text
    post = post or post_form
    items = [i for i in parse_rss(fetch(RSS_SPEECHES)) if i["date"] <= day]
    got = _pages(post, SEARCH_API, mpc_form, day - _dt.timedelta(days=lookback_days), day, 40)
    items += [i for i in got if i["date"] <= day]
    todo, seen = [], set()
    for it in items:
        i = doc_id(it["url"])
        if i in known or i in seen:
            continue
        seen.add(i)
        todo.append(it)
    n = ingest(todo) if todo else 0
    return "ok", {"new": n, "listed": len(items)}


# ---- network (isolated; not used by the tests) --------------------------------------------

def fetch_text(url):
    from .. import net
    body, _ = net.get(url)
    return body.decode("utf-8", "replace")


def post_form(url, form, tries=3):
    """POST an AJAX form like the site's own script does; returns the decoded JSON."""
    import time
    import urllib.request
    from .. import net
    data = urllib.parse.urlencode([(k, v) for k, v in form if v != ""]).encode()
    last = None
    for attempt in range(tries):
        net._throttle(url.split("/")[2])
        req = urllib.request.Request(url, data=data, headers={
            "User-Agent": net.UA, "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                payload = json.loads(r.read().decode("utf-8"))
            if "Results" not in payload:
                raise net.NetError("BoE API payload has no Results: %r" % list(payload)[:5], url=url)
            return payload
        except Exception as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise net.NetError("BoE API %s failed: %s" % (url, last), url=url)
