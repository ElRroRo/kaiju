"""FDA press announcements (`www.fda.gov/news-events/press-announcements`). Tier A.

"Unless otherwise noted, the contents of the FDA website ... are not copyrighted. They are in the public domain"
(fda.gov website policies, verified 2026-11-24). robots.txt asks every crawler for 30 seconds between requests; the
network layer keeps that for www.fda.gov.

**Where it comes from.** New releases: the press-release RSS feed (the last 20). The live site lists about three
years. Older releases are read from the Internet Archive's copies (web.archive.org) of FDA's own pages, 2004 on.
FDA's own archive at wayback.archive-it.org is not used: its robots.txt disallows it.

**Time rule.** `published_at` is 23:59:59 America/New_York on the release's own "For Immediate Release" date (late,
never early). A page without that date is not stored. A stated date up to a week after the archive's own copy of the
page is a typing error or an embargo date: the copy's day is used (`meta.time_basis` "archive_copy", `meta.stated_date`). An archived page is the text as the archive saw it on
`meta.text_as_of`, which can be later than the release and may carry FDA's own later edits.

**Storage.** Title, permalink, release type as the page labels it, a short lead, and the gzipped text in
`text/cache/fda_press/`. English only.

**Mentions by rule.** One mention per release, entity `inst:fda`, event_type by release type.

Pure ASCII by project convention.
"""

import datetime as _dt
import email.utils
import gzip
import hashlib
import html as _html
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET

from .. import textstore
from . import eventdocs
from .fed import end_of_day

SOURCE = "fda_press"
BASE = "https://www.fda.gov"
RSS = BASE + "/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml"
LISTING = BASE + "/news-events/fda-newsroom/press-announcements"
ENTITY = "inst:fda"
ENTITY_TEXT = "Food and Drug Administration"
EXTRACTOR = "rule:fda-press"
MAX_LIST_PAGES = 60
GENERIC = {"User-Agent": "research-client/1.0"}      # neither site asks for a contact: name no person and no project

MONTHS = {m: i + 1 for i, m in enumerate("january february march april may june july august september october november december".split())}
_DATE = r"(?:(?:Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?)\s*\d{1,2}\s*[.,]?\s*\d{4}"   # also "Feb.9, 2010" and "Sept. 16. 2010", as FDA typed them
NEAR = 60               # the date stands right after the release line; further away it is a date in the news itself
_ENGLISH = re.compile(r"\b(?:the|of|and|to|for|in|is|that|with|are|has|from|by|on)\b", re.I)
_GAP = r"(?:\s|&nbsp;|\xa0|<[^<>]{0,200}>)+"
# the release line, also when tags or odd spaces split it; a Commissioner's statement has "Date:" instead
_RELEASE = re.compile("for%simmediate%srelease|commissioner%sstatement(?=.{0,900}?\\bdate:)" % (_GAP, _GAP, _GAP), re.I | re.S)
_STATEMENT_DATE = re.compile(r"\bdate:" + _GAP, re.I)
# A page's own furniture, never the release
_FURNITURE = re.compile(
    r"^(for immediate release|fda news release|news release|release|(?:media|consumer|trade|press) inqu|inquiries|media:|consumer:|\S+@\S+$|"
    r"related information|content current as of|espa.ol|\d{3}-\d{3}-\d{4}|888-info-fda|follow the fda|subscribe|share$|tweet$|linkedin$|"
    r"pin it$|email$|print$|page last updated|rss feed for fda news)", re.I)
_PHONE = re.compile(r"\b\d{3}[-.]\d{3}[-.]\d{4}\b")
# everything after one of these lines is the page's end matter
_END = re.compile(r"^(media inquiries|consumer inquiries|inquiries:?|related information|content current as of|page last updated|"
                  r"for more information:?$|rss feed for fda news|# ?# ?#|###)", re.I)


def _clean(s):
    return re.sub(r"\s+", " ", _html.unescape(s or "").replace("\xa0", " ")).strip()


def parse_date(s):
    """'Jan. 28, 2009', 'January 28, 2009' -> date, or None."""
    m = re.search(r"([A-Za-z]+)\.?\s*(\d{1,2})\s*[.,]?\s*(\d{4})", s or "")
    if not m:
        return None
    mon = next((i for k, i in MONTHS.items() if k.startswith(m.group(1).lower()[:3])), None)
    try:
        return _dt.date(int(m.group(3)), mon, int(m.group(2))) if mon else None
    except ValueError:
        return None


def slug_for(url):
    """The release's id: the old site's ucm number, or the new site's page name."""
    path = urllib.parse.unquote(urllib.parse.urlparse(url).path).rstrip("/")
    tail = path.rsplit("/", 1)[-1].lower()
    m = re.fullmatch(r"(ucm\d+)\.html?", tail)
    if m:
        return m.group(1)
    safe = re.sub(r"[^a-z0-9._-]+", "_", tail).strip("_")
    return safe if len(safe) <= 110 else safe[:95] + "_" + hashlib.sha1(safe.encode("utf-8")).hexdigest()[:10]


def doc_id_for(url):
    return SOURCE + ":" + slug_for(url)


def parse_rss(xml_text):
    """The feed -> [{url, title, date}]. The date is the feed's New York date and only says what to fetch."""
    out = []
    for it in ET.fromstring(xml_text.lstrip("\ufeff").encode("utf-8")).iter("item"):
        url = (it.findtext("link") or "").strip().replace("http://", "https://")
        pub = email.utils.parsedate_tz(it.findtext("pubDate") or "")
        if "/press-announcements/" in url and pub:
            out.append({"url": url, "title": _clean(it.findtext("title")), "date": _dt.date(*pub[:3])})
    return out


def parse_listing(page_html):
    """One page of the live press-announcement list -> [{url, title, date}]."""
    out = []
    for m in re.finditer(r'<a href="(/news-events/press-announcements/[^"]+)">\s*<time datetime="[^"]+">([^<]+)</time>\s*-?\s*(.*?)</a>',
                         page_html, re.S):
        d = parse_date(m.group(2))
        if d:
            out.append({"url": BASE + m.group(1), "title": _clean(re.sub(r"<[^>]+>", " ", m.group(3))), "date": d})
    return out


def _paragraphs(fragment):
    fragment = re.sub(r"<(script|style|svg|noscript)\b.*?</\1>|<!--.*?-->", " ", fragment, flags=re.S | re.I)
    out = []
    for p in re.split(r"</(?:p|div|li|h[1-6]|tr|td|dt|dd|ul)\s*>|<br\s*/?>|<(?:p|li|h[1-6])\b[^>]*>", fragment, flags=re.I):
        t = _clean(re.sub(r"<[^>]+>", " ", p or ""))
        if t:
            out.append(t)
    return out


def parse_page(page_html):
    """A release page of any of the three site generations -> {title, date, release_type, text, summary}, or None when
    it is not a dated release."""
    flat = re.sub(r"<!--.*?-->", " ", page_html, flags=re.S)
    rel = _RELEASE.search(flat)
    if not rel:
        return None
    if rel.group(0).lower().startswith("commissioner"):
        rel = _STATEMENT_DATE.search(flat, rel.end())
        if not rel:
            return None
    after = re.search(_DATE, _clean(re.sub(r"<[^>]*>", " ", flat[rel.end():rel.end() + 1500])))
    d = parse_date(after.group(0)) if after and after.start() <= NEAR else None
    if d is None:
        return None
    tm = re.search(r"<title[^>]*>(.*?)</title>", flat, re.S | re.I)
    title = re.sub(r"\s*\|\s*FDA$|^(?:Press Announcements|FDA Newsroom)\s*(?:>|&gt;)\s*", "", _clean(tm.group(1) if tm else ""))
    kind = re.search(r'class="(?:content-type-label|release-type)[^"]*"[^>]*>(.*?)</p>', flat, re.S | re.I)
    label = _clean(re.sub(r"<[^>]+>", " ", kind.group(1))) if kind else "FDA News Release"
    label = (re.match(r"(?:FDA )?(?:News Release|Press Release|Statement|In Brief|Roundup)\b", label, re.I) or [label[:60]])[0]     # 2014 pages: the title follows
    body = flat[rel.end():]
    end = re.search(r"<footer\b|id=\"footer|<h2[^>]*>\s*Inquiries|id=\"pagetools_bottom", body, re.I)
    paras, want = [], _paragraphs(body[:end.start()] if end else body)
    for p in want:
        if _END.match(p) and sum(map(len, paras)) > 300:    # the oldest layout puts its contacts box first
            break
        if _FURNITURE.match(p) or len(p) < 4 or p == title or len(p) < 30 and parse_date(p) == d or len(p) < 70 and _PHONE.search(p):
            continue
        paras.append(p)
    if not title and paras:                     # an empty <title>: the release's own heading comes first in the body
        title = paras.pop(0)[:300]
    text = "\n\n".join(paras)
    lead = [p for p in paras if len(p) > 60]
    return {"title": title, "date": d, "release_type": label, "text": text, "summary": " ".join(lead[:2])[:700]}


def is_english(title, text):
    """Translations share the address space; they are not a second event. English pages have at least 9% of these words
    and translations under 3% (6,222 archived pages); text in another script keeps the English names it quotes."""
    t = title + " " + text[:1500]
    w = re.findall(r"[^\W\d_]+", t)
    if sum(ord(c) > 591 for c in t) > 0.2 * len(t):
        return False
    return len(w) < 8 or len(_ENGLISH.findall(t)) >= 0.05 * len(w)


def _kind(label, title=""):
    low = label.lower()
    if re.match(r"fda (?:roundup|in brief|consumer health information update)", title, re.I):
        return "roundup"
    return "statement" if "statement" in low else "roundup" if "roundup" in low or "in brief" in low else "press_release"


def row_for(url, page_html, keep_text=True, recorded_at=None, text_as_of=None):
    """A fetched page -> (document row, mention row), or None when it is not a dated English release."""
    p = parse_page(page_html)
    if p is None or not p["title"] or not is_english(p["title"], p["text"]):
        return None
    now, stated = recorded_at or textstore._now(), None
    if text_as_of:                              # it was public when the archive copied it, whatever the page says
        copied = _dt.datetime.strptime(text_as_of[:8], "%Y%m%d").date()
        if copied < p["date"] <= copied + _dt.timedelta(days=7):
            stated, p["date"] = p["date"].isoformat(), copied
    slug, did, when, kind = slug_for(url), doc_id_for(url), end_of_day(p["date"]), _kind(p["release_type"], p["title"])
    if keep_text and p["text"]:
        path = os.path.join(textstore.root(), "cache", SOURCE, slug + ".txt.gz")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(p["text"])
    hashed = p["text"] or (p["title"] + " " + p["summary"])
    doc = {"doc_id": did, "source": SOURCE, "kind": kind, "url": url, "title": p["title"], "published_at": when, "recorded_at": now,
           "entity_ids": [ENTITY], "language": "en", "chars": len(hashed),
           "content_hash": hashlib.sha256(hashed.encode("utf-8")).hexdigest(), "raw_kept": bool(keep_text and p["text"]),
           "meta": {"date": p["date"].isoformat(), "release_type": p["release_type"], "summary": p["summary"],
                    "time_basis": "archive_copy" if stated else "end_of_day_et", "text_as_of": text_as_of,
                    **({"stated_date": stated} if stated else {})}}
    ment = eventdocs.mention_row(did, SOURCE, when, now, ENTITY, ENTITY_TEXT, "regulator", "FDA: " + p["title"], "fda_" + kind,
                                 EXTRACTOR, happened_on=p["date"].isoformat(), evidence=p["summary"] or p["title"], confidence="high")
    return doc, ment


def same_release(title, date):
    """Two addresses of one release (the old site's and the new one's) share this key."""
    return date, re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


# ---- network (isolated) ------------------------------------------------------

def fetch_text(url):
    from .. import net
    body, _ = net.get(url, headers=GENERIC)
    return body.decode("utf-8", "replace")


def _store(entries, known, fetch, keep_text, errors):
    docs, ments, other = [], [], 0
    for e in entries:
        try:
            r = row_for(e["url"], fetch(e["url"]), keep_text=keep_text)
        except Exception as exc:
            errors.append("%s: %s" % (e["url"], str(exc)[:120]))
            continue
        if r is None:
            other += 1
            continue
        docs.append(r[0])
        ments.append(r[1])
        known.add(r[0]["doc_id"])
    return (eventdocs.ingest_rows(docs, ments) if docs else 0), other


def history(start, end, known=(), fetch=None, keep_text=True):
    """Releases the live site still lists, dated in [start, end]. Older ones: tools/fda_archive.py."""
    fetch, known = fetch or fetch_text, set(known)
    entries, errors, seen = [], [], set()
    for n in range(MAX_LIST_PAGES):
        try:
            page = parse_listing(fetch(LISTING + ("?page=%d" % n if n else "")))
        except Exception as exc:
            errors.append("listing %d: %s" % (n, str(exc)[:120]))
            break
        fresh = [e for e in page if e["url"] not in seen]
        if not fresh:
            break
        seen |= {e["url"] for e in fresh}
        entries += [e for e in fresh if start <= e["date"] <= end]
        if max(e["date"] for e in fresh) < start:
            break
    todo = [e for e in entries if doc_id_for(e["url"]) not in known]
    new, other = _store(todo, known, fetch, keep_text, errors)
    return {"listed": len(entries), "new": new, "not_releases": other, "errors": len(errors), "first_errors": errors[:5]}


def job_fda_press(day, known, fetch=None, lookback_days=14):
    """Capture-job shape: (status, info). One feed request, then one page per new release."""
    fetch, known, errors = fetch or fetch_text, set(known), []
    entries = [e for e in parse_rss(fetch(RSS)) if day - _dt.timedelta(days=lookback_days) <= e["date"] <= day]
    todo = [e for e in entries if doc_id_for(e["url"]) not in known]
    new, other = _store(todo, known, fetch, True, errors)
    return ("ok" if not errors else "partial"), {"listed": len(entries), "new": new, "not_releases": other, "errors": len(errors),
                                                 "first_errors": errors[:5]}
