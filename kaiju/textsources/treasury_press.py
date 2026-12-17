"""US Department of the Treasury press releases (`home.treasury.gov`). Tier A.

`home.treasury.gov` publishes its full press-release index as static JSON
shards listed in `/news-data/press-releases/manifest.json` (verified
2026-11-24: 14,915 items back to 1979; 13,603 from 2001-01-01 through
2026-11-23). US government works (`home.treasury.gov/subfooter/privacy-policy`
and `robots.txt` `Allow: /`, verified 2026-11-24).

**Time rule (CRITICAL).** The JSON shards carry a `datetime` field (and the
HTML page carries `<time datetime="...">`), but it is NOT a safe public release
time: verified 2026-11-24 on `jy1337` (the 12 March 2023 Joint Statement by
Treasury, Federal Reserve, and FDIC), whose Fed counterpart explicitly states
`For release at 6:15 p.m. EDT` (`22:15:00Z`). Treasury's page stamps it
`2023-03-12T17:47:47-04:00` (28 minutes before embargo lift) and the JSON shard
strips the offset to `2023-03-12T17:47:47Z` (4.5 hours early). Therefore
`published_at` is ALWAYS 23:59:59 America/New_York on `date` (late, never
early), and the raw `datetime` is preserved in `meta.cms_datetime` for
provenance only.

**Storage.** When `fetch_pages=True` (the default), each release page is
fetched to extract a clean lead summary and cache full text gzipped under
`text/cache/treasury_press/`. Setting `fetch_pages=False` stores the full
index metadata from the JSON shards alone (`raw_kept = False`).

**Kinds & mentions.** Mapped from Treasury's `section` / `subcategory`:
`press_release`, `readout`, `statement_or_remarks`, `testimony`. One mention
per document, entity `inst:us-treasury`.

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
from . import eventdocs
from .fed import end_of_day

SOURCE = "treasury_press"
BASE = "https://home.treasury.gov"
MANIFEST_URL = BASE + "/news-data/press-releases/manifest.json"
ENTITY = "inst:us-treasury"
ENTITY_TEXT = "US Department of the Treasury"
EXTRACTOR = "rule:treasury-press"


def _clean(s):
    return re.sub(r"\s+", " ", _html.unescape(s or "").replace("\xa0", " ")).strip()


def slug_for(url):
    path = urllib.parse.urlparse(url).path.strip("/")
    tail = path.rsplit("/", 1)[-1] if path else "release"
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", tail).strip("_")
    if len(safe) > 110:
        safe = safe[:95] + "_" + hashlib.sha1(path.encode("utf-8")).hexdigest()[:10]
    return safe


def doc_id_for(url):
    return "treasury:" + slug_for(url)


def classify(item):
    """Treasury shard item -> (kind, event_type, categories)."""
    section = (item.get("section") or "").strip()
    sub = item.get("subcategory") or {}
    sub_slug = (sub.get("slug") or "").strip().lower()
    sub_title = (sub.get("title") or "").strip()
    cats = [c for c in (section, sub_title) if c]
    low = (sub_slug + " " + sub_title + " " + section).lower()
    if "readout" in low:
        return "readout", "treasury_readout", cats
    if "statement" in low or "remark" in low:
        return "statement_or_remarks", "treasury_statement", cats
    if "testimon" in low:
        return "testimony", "treasury_testimony", cats
    return "press_release", "treasury_press_release", cats or ["Press Releases"]


def shards_for(manifest, start, end):
    """Return shard metadata dicts whose [startYear, endYear] overlaps [start.year, end.year]."""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("shards"), list):
        raise ValueError("Treasury manifest has no shards list: %r" % (list(manifest or {})[:5],))
    out = []
    for s in manifest["shards"]:
        sy, ey = int(s["startYear"]), int(s["endYear"])
        if ey >= start.year and sy <= end.year:
            out.append(s)
    return out


def parse_page(page_html):
    """One Treasury release HTML page -> {text, summary}."""
    cleaned = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page_html or "", flags=re.S | re.I)
    # Match the news article first (mega-menu panels also use <article>).
    art_m = re.search(r"<article[^>]*data-news-date[^>]*>(.*?)</article>", cleaned, re.S | re.I)
    scope = art_m.group(1) if art_m else cleaned
    m = re.search(
        r'class="[^"]*field--name-field-news-body[^"]*"[^>]*>(.*?)</div>(?:\s*</div>)?',
        scope,
        re.S | re.I,
    )
    chunk = m.group(1) if m else scope
    parts = re.split(r"</(?:p|div|li|h[1-6]|tr|br)\s*>|<br\s*/?>", chunk, flags=re.I)
    paras = []
    for p in parts:
        t = _clean(re.sub(r"<[^>]+>", " ", p))
        if t and t != "###":
            paras.append(t)
    text = "\n\n".join(paras)
    lead = [p for p in paras if len(p) > 25]
    summary = " ".join(lead[:2])[:700] if lead else text[:700]
    return {"text": text, "summary": summary}


def _cache_text(slug, text):
    path = os.path.join(textstore.root(), "cache", SOURCE, slug + ".txt.gz")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(text)
    return path


def row_for(item, page_html=None, keep_text=True, recorded_at=None):
    """One shard item (+ optional fetched HTML) -> (document row, mention row)."""
    now = recorded_at or textstore._now()
    date_s = (item.get("date") or "").strip()
    day = _dt.date.fromisoformat(date_s)
    when = end_of_day(day)
    raw_url = (item.get("url") or "").strip()
    url = raw_url if raw_url.startswith("http") else (BASE + raw_url)
    slug = slug_for(url)
    did = "treasury:" + slug
    title = _clean(item.get("title") or slug)
    kind, etype, cats = classify(item)
    if page_html:
        parsed = parse_page(page_html)
        full_text = parsed["text"]
        summary = parsed["summary"]
    else:
        full_text = ""
        summary = _clean(item.get("description") or "")[:700]
    raw_kept = bool(keep_text and full_text)
    if raw_kept:
        _cache_text(slug, full_text)
    hashed = full_text or (title + " " + summary)
    sub = item.get("subcategory") or {}
    meta = {
        "date": day.isoformat(),
        "cms_datetime": item.get("datetime") or None,
        "section": item.get("section") or None,
        "subcategory": sub.get("title") or None,
        "subcategory_slug": sub.get("slug") or None,
        "categories": cats,
        "summary": summary,
        "time_basis": "end_of_day_et",
    }
    doc = {
        "doc_id": did, "source": SOURCE, "kind": kind, "url": url,
        "title": title, "published_at": when, "recorded_at": now,
        "entity_ids": [ENTITY], "language": "en", "chars": len(hashed),
        "content_hash": hashlib.sha256(hashed.encode("utf-8")).hexdigest(),
        "raw_kept": raw_kept, "meta": meta,
    }
    ment = eventdocs.mention_row(
        did, SOURCE, when, now, ENTITY, ENTITY_TEXT, "government",
        "US Treasury: " + title, etype, EXTRACTOR,
        happened_on=day.isoformat(),
        evidence=summary or title,
        confidence="high",
    )
    return doc, ment


# ---- network (isolated) ------------------------------------------------------

def fetch_json_url(url):
    from .. import net
    data, _ = net.get_json(url)
    return data


def fetch_html_url(url):
    from .. import net
    body, _ = net.get(url)
    return body.decode("utf-8", "replace")


def history(start, end, known=(), fetch_json=None, fetch_html=None, fetch_pages=True, keep_text=True):
    """Fill Treasury press releases in [start, end]. Writes per shard so
    progress survives interruption."""
    fetch_json = fetch_json or fetch_json_url
    fetch_html = fetch_html or fetch_html_url
    known = set(known)
    manifest = fetch_json(MANIFEST_URL)
    shards = shards_for(manifest, start, end)
    listed, new, errors = 0, 0, []
    for sh in shards:
        surl = sh["path"] if sh["path"].startswith("http") else (BASE + sh["path"])
        try:
            payload = fetch_json(surl)
        except Exception as exc:
            errors.append("%s: %s" % (surl, str(exc)[:120]))
            continue
        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            errors.append("%s: shard has no items list" % surl)
            continue
        docs, ments = [], []
        for it in items:
            ds = (it.get("date") or "").strip()
            if not ds:
                continue
            try:
                d = _dt.date.fromisoformat(ds)
            except ValueError:
                continue
            if not (start <= d <= end):
                continue
            listed += 1
            raw_url = (it.get("url") or "").strip()
            url = raw_url if raw_url.startswith("http") else (BASE + raw_url)
            if doc_id_for(url) in known:
                continue
            try:
                page = fetch_html(url) if fetch_pages else None
                doc, ment = row_for(it, page_html=page, keep_text=keep_text)
                docs.append(doc)
                ments.append(ment)
                known.add(doc["doc_id"])
            except Exception as exc:
                errors.append("%s: %s" % (url, str(exc)[:120]))
        if docs:
            new += eventdocs.ingest_rows(docs, ments)
    return {"listed": listed, "new": new, "errors": len(errors), "first_errors": errors[:5]}


def job_treasury_press(day, known, fetch_json=None, fetch_html=None, lookback_days=14):
    """Capture-job shape: (status, info)."""
    start = day - _dt.timedelta(days=lookback_days)
    res = history(start, day, known=known, fetch_json=fetch_json, fetch_html=fetch_html, fetch_pages=True)
    status = "ok" if res["errors"] == 0 else "partial"
    return status, {"listed": res["listed"], "new": res["new"], "errors": res["errors"],
                    "first_errors": res["first_errors"]}
