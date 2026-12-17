"""Wikipedia "Portal:Current events" daily pages (batch us-events).

MediaWiki API (`en.wikipedia.org/w/api.php`), keyless, text under CC BY-SA 4.0
(see source_terms). One page per UTC day, `Portal:Current events/2020 March 16`.

**How far back, measured 2026-11-05 (existence check over every day 2001-2003):**
the first daily page is **2002-01-01**, and the 2002-2003 pages are thin (585 of
1,095 days exist; most are a few hundred bytes). So the 2001-06 episode has no
page at all: the source's start, not a failed fetch. 2008-09 pages are flat bullet
lists (5.8 kB); from about 2010 they are grouped under `;Category` headings with
nested bullets.

**One document per news item** (a bullet with no sub-bullets), not per day, so
each item is its own dated event. A bullet that only introduces nested bullets
(`*[[2019-20 coronavirus pandemic]]`) is not an item; its text is kept as the
topic trail of the items below it. Kept: the plain text of the item (wiki markup
removed, at most 700 characters), the category, the topic trail, the first linked
article (the entity text), the names of the cited outlets, and a permalink to the
exact revision read (so the CC BY-SA attribution points at the page history).

**Time and vintage.** Editors add items to a day's page for hours after the day
ends, and tidy it for years (checked on 12 sample pages: 90 percent of the final
size was reached within 29 hours of the end of the UTC day on 11 of 12; the page
for 2020-03-12 is still being edited 3 years later). Reading today's text would
leak those later edits into the past. So Kaiju reads **the revision that was live
48 hours after the end of the UTC day** (`rvstart` with `rvdir=older`, one
request per day) and dates every item of it **at that instant**: late, never
early, and what the public could have read. The daily job therefore handles the
page of two days ago. Revisions of a page may still gain items after 48 hours;
those are not captured (stated limitation).

**Mentions by rule.** One per item. The event type comes from the category
(`news_business_and_economy`, `news_armed_conflicts_and_attacks`, ...; flat
pre-2010 pages get `news_item`). The entity text is the first linked article; no
entity id.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import re
import urllib.parse

from .. import net
from . import eventdocs

SOURCE = "wikipedia_events"
API = "https://en.wikipedia.org/w/api.php"
FIRST_PAGE = _dt.date(2002, 1, 1)
LAG = _dt.timedelta(hours=48)
EXTRACTOR = "rule:wp-current-events"
MIN_CHARS = 25


def page_title(day):
    return "Portal:Current events/%d %s %d" % (day.year, day.strftime("%B"), day.day)


def cut_time(day):
    """The instant whose live revision is read: 48 hours after the end of the UTC day."""
    return _dt.datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=_dt.timezone.utc) + LAG


def _strip_markup(s):
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.S)
    s = re.sub(r"<ref[^>]*?/>|<ref[^>]*>.*?</ref>", " ", s, flags=re.S)
    for _ in range(3):
        s = re.sub(r"\{\{[^{}]*\}\}", " ", s)
    srcs = [m.group(1).strip("'' ") for m in re.finditer(r"\[https?://[^\s\]]+\s+\(([^\]]*?)\)\]", s)]
    s = re.sub(r"\[https?://[^\]]*\]", " ", s)
    first_link = None
    m = re.search(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]", s)
    if m:
        first_link = m.group(1).strip()
    s = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", s)
    s = s.replace("''", "").replace("&nbsp;", " ")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip(), first_link, srcs


def parse_items(wikitext):
    """Wikitext of one day page -> list of items {text, category, topics, link, sources}. Raises when a page
    that carries bullets yields none."""
    lines = wikitext.splitlines()
    bullets = [(i, len(re.match(r"\*+", l).group(0)), l.lstrip("*").strip()) for i, l in enumerate(lines)
               if l.startswith("*")]
    cat_at = {}
    cat = None
    for i, l in enumerate(lines):
        if l.startswith(";"):
            cat = re.sub(r"\s+", " ", _strip_markup(l[1:])[0]) or None
        cat_at[i] = cat
    items, stack = [], []          # stack: (level, plain text)
    for k, (i, level, raw) in enumerate(bullets):
        while stack and stack[-1][0] >= level:
            stack.pop()
        text, link, srcs = _strip_markup(raw)
        nxt = bullets[k + 1][1] if k + 1 < len(bullets) else 0
        is_leaf = nxt <= level
        if is_leaf and len(text) >= MIN_CHARS:
            items.append({"text": text, "category": cat_at[i], "topics": [t for _, t in stack if t],
                          "link": link, "sources": srcs})
        stack.append((level, text if len(text) < 140 else ""))
    if bullets and not items:
        raise ValueError("wikipedia current events: %d bullets but no item of %d characters or more" % (len(bullets), MIN_CHARS))
    return items


def _slug(cat):
    return re.sub(r"[^a-z0-9]+", "_", (cat or "").lower()).strip("_")


def parse_response(payload):
    """The API answer for one page -> (title, revid, rev timestamp, wikitext) or None when the page does not exist.
    Raises on a changed layout."""
    if not isinstance(payload, dict) or "query" not in payload or "pages" not in payload["query"]:
        raise ValueError("MediaWiki answer has no query.pages: %r" % (list(payload or {})[:5],))
    pg = payload["query"]["pages"][0]
    if pg.get("missing"):
        return None
    revs = pg.get("revisions")
    if not revs:
        return None          # the page did not exist yet at the cut time
    r = revs[0]
    try:
        return pg["title"], r["revid"], r["timestamp"], r["slots"]["main"]["content"]
    except KeyError:
        raise ValueError("MediaWiki revision has no slots.main.content")


def rows_for(day, page, recorded_at=None):
    """(day, parsed page) -> (document rows, mention rows). The items are dated at `cut_time(day)`."""
    from .. import textstore
    now = recorded_at or textstore._now()
    title, revid, rev_ts, wikitext = page
    when = cut_time(day)
    permalink = "https://en.wikipedia.org/w/index.php?title=%s&oldid=%d" % (urllib.parse.quote(title.replace(" ", "_")), revid)
    docs, mentions, seen = [], [], set()
    for it in parse_items(wikitext):
        h = hashlib.sha1(it["text"].encode("utf-8")).hexdigest()[:12]
        did = "wpce:%s:%s" % (day.isoformat(), h)
        if did in seen:
            continue
        seen.add(did)
        label = it["text"][:200]
        docs.append(eventdocs.doc_row(
            did, SOURCE, "news_item", permalink, label, when, now, summary=it["text"],
            meta={"day": day.isoformat(), "category": it["category"], "topics": it["topics"][-3:],
                  "link": it["link"], "outlets": it["sources"][:6], "revision": revid, "revision_time": rev_ts}))
        mentions.append(eventdocs.mention_row(
            did, SOURCE, when, now, None, it["link"] or "", "topic", label,
            ("news_" + _slug(it["category"])) if it["category"] else "news_item", EXTRACTOR,
            happened_on=day.isoformat(), evidence=it["text"], confidence="low"))
    return docs, mentions


def ingest(day, page):
    docs, mentions = rows_for(day, page)
    return eventdocs.ingest_rows(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _url(day):
    q = {"action": "query", "format": "json", "formatversion": "2", "prop": "revisions", "rvslots": "main",
         "rvprop": "ids|timestamp|content", "rvlimit": "1", "rvdir": "older",
         "rvstart": cut_time(day).strftime("%Y-%m-%dT%H:%M:%SZ"), "titles": page_title(day)}
    return API + "?" + urllib.parse.urlencode(q)


def fetch_day(day, fetch=None):
    """The page as it stood 48 hours after the day ended: parsed tuple, or None when there was none."""
    fetch = fetch or (lambda url: net.get_json(url)[0])
    return parse_response(fetch(_url(day)))


def history(start, end, known=(), fetch=None, index=None):
    """Fill [start, end] (UTC days). A day with no page counts as `no_page`. Returns counts."""
    known = set(known)
    day, new, pages, no_page, errors = start, 0, 0, 0, []
    now = _dt.datetime.now(_dt.timezone.utc)
    while day <= end:
        if cut_time(day) > now:
            break                                      # its 48 h are not over yet
        if day >= FIRST_PAGE:
            try:
                page = fetch_day(day, fetch=fetch)
                if page is None:
                    no_page += 1
                else:
                    pages += 1
                    docs, mentions = rows_for(day, page)
                    keep = [i for i, d in enumerate(docs) if d["doc_id"] not in known]
                    if keep:
                        new += eventdocs.ingest_rows([docs[i] for i in keep], [mentions[i] for i in keep])
            except Exception as e:
                errors.append("%s: %s" % (day, str(e)[:120]))
        day += _dt.timedelta(days=1)
    return {"new": new, "pages": pages, "no_page": no_page, "errors": errors}


def job_wikipedia_events(day, known, fetch=None, index=None):
    """The page of the UTC day two days before `day`, the first whose 48 hours are over."""
    res = history(day - _dt.timedelta(days=2), day - _dt.timedelta(days=2), known=known, fetch=fetch)
    return ("ok" if not res["errors"] else "partial"), {"new": res["new"], "pages": res["pages"],
                                                        "errors": len(res["errors"])}
