"""Federal Reserve Board press releases (2001 onwards). Tier A.

All Board content on `www.federalreserve.gov` is US public domain
(`federalreserve.gov/disclaimer.htm`, verified 2026-11-24). Year index pages
span three HTML schemes across 2001-present:

- 2001-2005: `/newsevents/press/all/<YYYY>all.htm` (`<li>` list, category in the
  `/boarddocs/press/<cat>/` path).
- 2006-2015: `/newsevents/pressreleases/<YYYY>all.htm` (`eventlist__time` rows
  with explicit `eventlist__press` category).
- 2016-present: `/newsevents/pressreleases/<YYYY>-press.htm` (same HTML row
  template; omits routine FOMC statements, which live on `-press-fomc.htm`).

**Overlap with `fed_text`.** Any URL already stored under `source = 'fed_text'`
(FOMC statements, FOMC minutes) is skipped, matching both by normalised URL and
by `fed.slug_for(url)` so pre-2016 URL moves do not create duplicates.

**Time rule.** Individual Board press releases state a release time such as
`For release at 6:15 p.m. EDT` (e.g. the 12 March 2023 BTFP and joint statement
releases) or `For release at 11:00 a.m. EST`. When stated, that exact New York
clock time is converted to UTC; otherwise (`For immediate release`, or off-site
regional Fed links) `published_at` is 23:59:59 America/New_York (late, never
early).

**Off-site links.** A few older index rows link to regional Reserve Bank sites
(e.g. `newyorkfed.org`, `kansascityfed.org`, `richmondfed.org`). Those are NOT
fetched (only `www.federalreserve.gov` falls under the Board disclaimer); they
are stored as listing-only rows with `raw_kept = False`.

**Kinds & mentions.** Mapped directly from the Board's own five categories:
`monetary`, `banking_regulation`, `enforcement`, `orders`, `other`. Full text
of Board pages is cached gzipped in `text/cache/fed_press/`.

Pure ASCII by project convention.
"""

import datetime as _dt
import gzip
import hashlib
import html as _html
import os
import re
import urllib.parse

from .. import textstore
from . import eventdocs, fed
from .fed import at_time, end_of_day

SOURCE = "fed_press"
BASE = "https://www.federalreserve.gov"
ENTITY = "inst:us-fed"
ENTITY_TEXT = "Federal Reserve"
EXTRACTOR = "rule:fed-press"
FIRST_YEAR = 2001

# Board category label (lower-cased) -> (kind, event_type).
CATEGORY_MAP = {
    "monetary policy": ("monetary", "fed_monetary_policy"),
    "monetary": ("monetary", "fed_monetary_policy"),
    "banking and consumer regulatory policy": ("banking_regulation", "fed_banking_regulation"),
    "bcreg": ("banking_regulation", "fed_banking_regulation"),
    "boardacts": ("banking_regulation", "fed_banking_regulation"),
    "enforcement actions": ("enforcement", "fed_enforcement"),
    "enforcement": ("enforcement", "fed_enforcement"),
    "orders on banking applications": ("orders", "fed_banking_order"),
    "orders": ("orders", "fed_banking_order"),
    "bhc": ("orders", "fed_banking_order"),
    "other announcements": ("other", "fed_other_announcement"),
    "other": ("other", "fed_other_announcement"),
    "general": ("other", "fed_other_announcement"),
}

_RELEASE_TIME = re.compile(
    r"For\s+release\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?|noon|midnight)(?:\s*(?:EDT|EST|ET))?",
    re.I,
)


def _clean(s):
    return re.sub(r"\s+", " ", _html.unescape(s or "").replace("\xa0", " ")).strip()


def _parse_mdy(s):
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", (s or "").strip())
    if m:
        return _dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    return fed._date(s)


def classify_category(raw_cat, url=""):
    """Board category string (or URL path segment) -> (kind, event_type)."""
    key = re.sub(r"\s+", " ", (raw_cat or "").strip().lower())
    if key in CATEGORY_MAP:
        return CATEGORY_MAP[key]
    m = re.search(r"/newsevents/press(?:releases)?/(monetary|bcreg|enforcement|orders|other)", url or "", re.I)
    if m:
        return CATEGORY_MAP[m.group(1).lower()]
    m = re.search(r"/boarddocs/press/([^/]+)/", url or "", re.I)
    if m and m.group(1).lower() in CATEGORY_MAP:
        return CATEGORY_MAP[m.group(1).lower()]
    return "other", "fed_other_announcement"


def year_index_url(year):
    if year <= 2005:
        return "%s/newsevents/press/all/%dall.htm" % (BASE, year)
    if year <= 2015:
        return "%s/newsevents/pressreleases/%dall.htm" % (BASE, year)
    return "%s/newsevents/pressreleases/%d-press.htm" % (BASE, year)


def is_board_url(url):
    return urllib.parse.urlparse(url).netloc.lower() in ("www.federalreserve.gov", "federalreserve.gov")


def _norm_url(url):
    u = (url or "").strip().split("#")[0]
    u = re.sub(r"^http://", "https://", u)
    u = re.sub(r"/default\.htm$", "/", u)
    return u.rstrip("/")


def slug_for(url):
    """Stable filename-safe slug for a Fed press release URL."""
    if is_board_url(url):
        s = fed.slug_for(url)
        # Preserve distinguishing path pieces for old /boarddocs/press/<cat>/<yr>/<id>/ URLs
        m = re.search(r"/boarddocs/press/([^/]+)/\d{4}/([^/]+)", url, re.I)
        if m:
            s = "press-%s-%s" % (m.group(1).lower(), m.group(2))
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_")
        if safe and safe != "default":
            return safe
    return "ext_" + hashlib.sha1(_norm_url(url).encode("utf-8")).hexdigest()[:16]


def doc_id_for(url):
    return "fed_press:" + slug_for(url)


def parse_year_index(page_html, year):
    """One year's Fed press release index -> list of {url, date, title, category, kind, event_type}."""
    out, seen = [], set()
    # Modern template (2006-present): eventlist__time + eventlist__event + eventlist__press.
    modern = list(re.finditer(
        r'<div class="col-xs-3 col-md-2 eventlist__time">\s*<time>([^<]+)</time>.*?'
        r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?'
        r"eventlist__press[^>]*>(.*?)</p>",
        page_html,
        re.S,
    ))
    if modern:
        for m in modern:
            d = _parse_mdy(m.group(1))
            href = m.group(2).strip()
            if not d or not href:
                continue
            url = href if href.startswith("http") else (BASE + href)
            if url in seen:
                continue
            seen.add(url)
            title = _clean(re.sub(r"<[^>]+>", " ", m.group(3)))
            raw_cat = _clean(re.sub(r"<[^>]+>", " ", m.group(4)))
            kind, etype = classify_category(raw_cat, url)
            out.append({
                "url": url, "date": d, "title": title,
                "category": raw_cat or kind, "kind": kind, "event_type": etype,
            })
        return out

    # Legacy template (2001-2005): <li>Month D, YYYY <div class="indent"><a href="...">Title</a></div></li>
    for m in re.finditer(r"<li>\s*([A-Z][a-z]+\s+\d{1,2},\s+\d{4})(.*?)</li>", page_html, re.S):
        d = fed._date(m.group(1))
        if not d or d.year != year:
            continue
        for am in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', m.group(2), re.S):
            href = am.group(1).strip()
            if not href.startswith("/boarddocs/press/") and not href.startswith("http"):
                continue
            url = href if href.startswith("http") else (BASE + href)
            if url in seen:
                continue
            seen.add(url)
            title = _clean(re.sub(r"<[^>]+>", " ", am.group(2)))
            cm = re.search(r"/boarddocs/press/([^/]+)/", url, re.I)
            raw_cat = cm.group(1) if cm else ""
            kind, etype = classify_category(raw_cat, url)
            out.append({
                "url": url, "date": d, "title": title,
                "category": raw_cat or kind, "kind": kind, "event_type": etype,
            })
    return out


def parse_release_time(text, release_date):
    """Extract 'For release at HH:MM a.m./p.m. EDT' -> (utc datetime, basis, matched_str)."""
    m = _RELEASE_TIME.search(text or "")
    if not m:
        return end_of_day(release_date), "end_of_day_et", None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ampm = m.group(3).lower().replace(".", "")
    if ampm == "noon":
        hour = 12
    elif ampm == "midnight":
        hour = 0
    elif ampm == "pm":
        hour = hour % 12 + 12
    elif ampm == "am":
        hour = hour % 12
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return end_of_day(release_date), "end_of_day_et", None
    return at_time(release_date, hour, minute), "release_time", _clean(m.group(0))


def _extract_body(page_html):
    cleaned = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page_html or "", flags=re.S | re.I)
    if 'id="article"' in cleaned:
        i = cleaned.find('id="article"')
        end = cleaned.find('id="lastUpdate"', i)
        chunk = cleaned[i:end] if end > i else cleaned[i:]
        # Drop the social-share dropdown inside the article heading.
        chunk = re.sub(r'<ul class="list-unstyled">.*?</ul>\s*</li>\s*</ul>', " ", chunk, flags=re.S)
    else:
        chunk = cleaned
        hr = re.search(r"<hr\b", chunk, re.I)
        if hr:
            chunk = chunk[:hr.start()]
    parts = re.split(r"</(?:p|div|li|h[1-6]|tr|td|br)\s*>|<br\s*/?>", chunk, flags=re.I)
    paras = []
    for p in parts:
        t = _clean(re.sub(r"<[^>]+>", " ", p))
        if t and not t.startswith("id=\"article\""):
            paras.append(t)
    return paras


def parse_page(page_html, release_date):
    """One Board press release page -> {published_at, time_basis, release_time_text, text, summary}."""
    paras = _extract_body(page_html)
    text = "\n\n".join(paras)
    when, basis, rel_str = parse_release_time(text[:2500], release_date)
    skip = re.compile(
        r"^(for (immediate )?release|release date:|share$|frb:\s*press release|"
        r"(january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2},\s+\d{4}$)",
        re.I,
    )
    lead = [p for p in paras if not skip.match(p) and len(p) > 35]
    # Skip the repeated headline paragraph if there is a longer body paragraph after it.
    if len(lead) >= 2 and len(lead[0]) < 220 and not lead[0].endswith("."):
        lead = lead[1:]
    summary = " ".join(lead[:2])[:700] if lead else text[:700]
    return {
        "published_at": when,
        "time_basis": basis,
        "release_time_text": rel_str,
        "text": text,
        "summary": summary,
    }


def _cache_text(slug, text):
    path = os.path.join(textstore.root(), "cache", SOURCE, slug + ".txt.gz")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(text)
    return path


def existing_fed_text_keys():
    """Normalised URLs and fed slugs already stored by `fed_text` (so we never duplicate them)."""
    con = textstore.view(events=False)
    urls = [r[0] for r in con.execute("SELECT url FROM raw_documents WHERE source = 'fed_text'").fetchall() if r[0]]
    return {_norm_url(u) for u in urls}, {fed.slug_for(u) for u in urls}


def is_in_fed_text(url, fed_urls, fed_slugs):
    if _norm_url(url) in fed_urls:
        return True
    if is_board_url(url) and fed.slug_for(url) in fed_slugs:
        return True
    if "/fomc/minutes/" in url or "/monetarypolicy/fomcminutes" in url:
        return True
    return False


def row_for(entry, page_html=None, keep_text=True, recorded_at=None):
    """One listing entry (+ optional fetched HTML) -> (document row, mention row)."""
    now = recorded_at or textstore._now()
    slug = slug_for(entry["url"])
    did = "fed_press:" + slug
    offsite = not is_board_url(entry["url"])
    if page_html and not offsite:
        parsed = parse_page(page_html, entry["date"])
        when = parsed["published_at"]
        basis = parsed["time_basis"]
        rel_str = parsed["release_time_text"]
        full_text = parsed["text"]
        summary = parsed["summary"]
    else:
        when = end_of_day(entry["date"])
        basis = "end_of_day_et"
        rel_str = None
        full_text = ""
        summary = ""
    raw_kept = bool(keep_text and full_text and not offsite)
    if raw_kept:
        _cache_text(slug, full_text)
    hashed = full_text or (entry["title"] + " " + summary)
    meta = {
        "date": entry["date"].isoformat(),
        "category": entry["category"],
        "categories": [entry["category"]] if entry.get("category") else [],
        "summary": summary,
        "time_basis": basis,
        "release_time_text": rel_str,
        "offsite": offsite,
    }
    doc = {
        "doc_id": did, "source": SOURCE, "kind": entry["kind"], "url": entry["url"],
        "title": entry["title"], "published_at": when, "recorded_at": now,
        "entity_ids": [ENTITY], "language": "en", "chars": len(hashed),
        "content_hash": hashlib.sha256(hashed.encode("utf-8")).hexdigest(),
        "raw_kept": raw_kept, "meta": meta,
    }
    ment = eventdocs.mention_row(
        did, SOURCE, when, now, ENTITY, ENTITY_TEXT, "central_bank",
        "Federal Reserve: " + entry["title"], entry["event_type"], EXTRACTOR,
        happened_on=entry["date"].isoformat(),
        evidence=summary or entry["title"],
        confidence="high",
    )
    return doc, ment


# ---- network (isolated) ------------------------------------------------------

def fetch_text(url):
    from .. import net
    body, _ = net.get(url)
    return body.decode("utf-8", "replace")


def history(start, end, known=(), fetch=None, skip_urls=None, keep_text=True):
    """Fill Fed press releases in [start, end], skipping what `fed_text` already
    stores. Writes per year so progress survives interruption."""
    fetch = fetch or fetch_text
    known = set(known)
    if skip_urls is None:
        fed_urls, fed_slugs = existing_fed_text_keys()
    else:
        fed_urls = {_norm_url(u) for u in skip_urls}
        fed_slugs = {fed.slug_for(u) for u in skip_urls if is_board_url(u)}
    first_y = max(start.year, FIRST_YEAR)
    listed, new, skipped_fed, errors = 0, 0, 0, []
    for yr in range(first_y, end.year + 1):
        idx_url = year_index_url(yr)
        try:
            entries = parse_year_index(fetch(idx_url), yr)
        except Exception as exc:
            errors.append("%s: %s" % (idx_url, str(exc)[:120]))
            continue
        docs, ments = [], []
        for e in entries:
            if not (start <= e["date"] <= end):
                continue
            listed += 1
            if is_in_fed_text(e["url"], fed_urls, fed_slugs):
                skipped_fed += 1
                continue
            if doc_id_for(e["url"]) in known:
                continue
            try:
                page = fetch(e["url"]) if is_board_url(e["url"]) else None
                d, m = row_for(e, page, keep_text=keep_text)
                docs.append(d)
                ments.append(m)
                known.add(d["doc_id"])
            except Exception as exc:
                errors.append("%s: %s" % (e["url"], str(exc)[:120]))
        if docs:
            new += eventdocs.ingest_rows(docs, ments)
    return {"listed": listed, "new": new, "skipped_fed_text": skipped_fed,
            "errors": len(errors), "first_errors": errors[:5]}


def job_fed_press(day, known, fetch=None, skip_urls=None, lookback_days=14):
    """Capture-job shape: (status, info)."""
    start = max(day - _dt.timedelta(days=lookback_days), _dt.date(FIRST_YEAR, 1, 1))
    res = history(start, day, known=known, fetch=fetch, skip_urls=skip_urls)
    status = "ok" if res["errors"] == 0 else "partial"
    return status, {"listed": res["listed"], "new": res["new"],
                    "skipped_fed_text": res["skipped_fed_text"],
                    "errors": res["errors"], "first_errors": res["first_errors"]}
