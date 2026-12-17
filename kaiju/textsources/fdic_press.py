"""FDIC press releases (`www.fdic.gov/news/press-releases/<YYYY>`). Tier A.

US federal agency publications (`www.fdic.gov/about/website-policies`, verified
2026-11-24; no restriction on FDIC's own content, `robots.txt` specifies
`Crawl-delay: 1` and allows `/news/press-releases/`). Year listing pages on
`www.fdic.gov` cover **2018 through the present** (982 releases across
2018-2026 as of 2026-11-24); earlier years return empty listings on the main
site and are reported with 0 candidates rather than failing.

**Time rule.** Listing and article pages carry a calendar date only, never a
time of day. `published_at` is 23:59:59 America/New_York on that date (late,
never early).

**Storage.** Title, permalink, publisher release type (`Joint Release` vs
`Press Release`), co-issuing agencies (when joint), short lead summary, and
gzipped full article text in `text/cache/fdic_press/`.

**Mentions by rule.** One mention per release, entity `inst:fdic`, event_type
`fdic_joint_release` or `fdic_press_release`.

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

SOURCE = "fdic_press"
BASE = "https://www.fdic.gov"
ENTITY = "inst:fdic"
ENTITY_TEXT = "Federal Deposit Insurance Corporation"
EXTRACTOR = "rule:fdic-press"
FIRST_YEAR = 2018

_BOILERPLATE = re.compile(
    r"^(for immediate release|for release|last updated\b|pr-\d+-\d+|media contact|contact\(s\)|"
    r"share on |follow the fdic|print$)",
    re.I,
)


def _clean(s):
    return re.sub(r"\s+", " ", _html.unescape(s or "").replace("\xa0", " ")).strip()


def slug_for(url):
    """Stable filename-safe slug from an FDIC press release URL."""
    path = urllib.parse.urlparse(url).path.strip("/")
    parts = [p for p in path.split("/") if p]
    tail = re.sub(r"\.html?$", "", parts[-1]) if parts else "release"
    yr = parts[-2] if len(parts) >= 2 and re.fullmatch(r"\d{4}", parts[-2]) else ""
    raw = ("%s_%s" % (yr, tail)) if yr else tail
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_")
    if len(safe) > 110:
        safe = safe[:95] + "_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
    return safe


def doc_id_for(url):
    return "fdic_press:" + slug_for(url)


def parse_year_index(page_html, year):
    """One `/news/press-releases/<YYYY>` page -> list of {url, date, title}.

    Restricts to `<article class="node node--news node-teaser">` cards whose
    link sits under `/news/press-releases/<YYYY>/`, ignoring the featured
    releases in the top navigation menu.
    """
    out, seen = [], set()
    prefix = "/news/press-releases/%d/" % year
    for m in re.finditer(r'<article[^>]*node--news[^>]*>(.*?)</article>', page_html, re.S | re.I):
        block = m.group(1)
        dm = re.search(r'<time[^>]+datetime="(\d{4}-\d{2}-\d{2})"', block)
        lm = re.search(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not (dm and lm):
            continue
        href = lm.group(1).strip()
        if not href.startswith(prefix):
            continue
        url = BASE + href
        if url in seen:
            continue
        seen.add(url)
        title = _clean(re.sub(r"<[^>]+>", " ", lm.group(2)))
        out.append({"url": url, "date": _dt.date.fromisoformat(dm.group(1)), "title": title})
    return out


def _strip_tags_paragraphs(fragment):
    fragment = re.sub(r"<script.*?</script>|<style.*?</style>|<svg.*?</svg>", " ", fragment, flags=re.S | re.I)
    fragment = re.sub(r'<div class="fdic-share.*?</div>\s*</div>', " ", fragment, flags=re.S | re.I)
    # Split on block tags so paragraphs stay separated.
    parts = re.split(r"</(?:p|div|li|h[1-6]|tr|br)\s*>|<br\s*/?>", fragment, flags=re.I)
    paras = []
    for p in parts:
        t = _clean(re.sub(r"<[^>]+>", " ", p))
        if t:
            paras.append(t)
    return paras


def parse_page(page_html):
    """One FDIC press release page -> {text, summary, joint_release, co_issuers, pr_number}."""
    art_m = re.search(r"<article[^>]*>(.*?)</article>", page_html, re.S | re.I)
    art = art_m.group(1) if art_m else page_html

    jr_m = re.search(r'<div[^>]*class="[^"]*news-joint-release[^"]*"[^>]*>(.*?)</div>', art, re.S | re.I)
    joint = bool(jr_m)
    co_issuers = []
    if jr_m:
        for line in _strip_tags_paragraphs(jr_m.group(1)):
            if line.lower() != "joint release":
                co_issuers.append(line)

    body_m = re.search(
        r'<div class="field field--name-body[^"]*"[^>]*>(.*?)</div>\s*(?:<div[^>]+news-contacts|</div>)',
        art,
        re.S | re.I,
    )
    body_html = body_m.group(1) if body_m else art
    paras = _strip_tags_paragraphs(body_html)
    # Trim trailing "Additional Resources:" or "Contact(s)" boilerplate if body_m fell back.
    clean_paras = []
    for p in paras:
        if p.startswith("Contact(s)") or p == "Media Contact":
            break
        clean_paras.append(p)
    text = "\n\n".join(clean_paras)

    # Summary: first substantive body paragraph(s), skipping release headers.
    lead = [p for p in clean_paras if not _BOILERPLATE.match(p) and len(p) > 25]
    summary = " ".join(lead[:2])[:700] if lead else text[:700]
    pr_m = re.search(r"\bPR-\d+-\d+\b", art)
    return {
        "text": text,
        "summary": summary,
        "joint_release": joint,
        "co_issuers": co_issuers,
        "pr_number": pr_m.group(0) if pr_m else None,
    }


def _cache_text(slug, text):
    path = os.path.join(textstore.root(), "cache", SOURCE, slug + ".txt.gz")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(text)
    return path


def row_for(entry, page_html, keep_text=True, recorded_at=None):
    """One listing entry + fetched HTML -> (document row, mention row)."""
    now = recorded_at or textstore._now()
    parsed = parse_page(page_html)
    slug = slug_for(entry["url"])
    did = "fdic_press:" + slug
    when = end_of_day(entry["date"])
    joint = parsed["joint_release"]
    kind = "joint_release" if joint else "press_release"
    etype = "fdic_joint_release" if joint else "fdic_press_release"
    rel_cat = "Joint Release" if joint else "Press Release"
    full_text = parsed["text"]
    if keep_text and full_text:
        _cache_text(slug, full_text)
    hashed = full_text or (entry["title"] + " " + parsed["summary"])
    meta = {
        "date": entry["date"].isoformat(),
        "release_type": rel_cat,
        "categories": [rel_cat],
        "co_issuers": parsed["co_issuers"],
        "pr_number": parsed["pr_number"],
        "summary": parsed["summary"],
        "time_basis": "end_of_day_et",
    }
    doc = {
        "doc_id": did, "source": SOURCE, "kind": kind, "url": entry["url"],
        "title": entry["title"], "published_at": when, "recorded_at": now,
        "entity_ids": [ENTITY], "language": "en", "chars": len(hashed),
        "content_hash": hashlib.sha256(hashed.encode("utf-8")).hexdigest(),
        "raw_kept": bool(keep_text and full_text), "meta": meta,
    }
    ment = eventdocs.mention_row(
        did, SOURCE, when, now, ENTITY, ENTITY_TEXT, "regulator",
        "FDIC: " + entry["title"], etype, EXTRACTOR,
        happened_on=entry["date"].isoformat(),
        evidence=parsed["summary"] or entry["title"],
        confidence="high",
    )
    return doc, ment


# ---- network (isolated) ------------------------------------------------------

def fetch_text(url):
    from .. import net
    body, _ = net.get(url)
    return body.decode("utf-8", "replace")


def history(start, end, known=(), fetch=None, keep_text=True):
    """Fill FDIC press releases in [start, end] (2018 onwards). Writes per year
    so progress survives interruption."""
    fetch = fetch or fetch_text
    known = set(known)
    first_y = max(start.year, FIRST_YEAR)
    if first_y > end.year:
        return {"listed": 0, "new": 0, "errors": 0, "first_errors": [],
                "note": "www.fdic.gov press-release index starts %d" % FIRST_YEAR}
    listed, new, errors = 0, 0, []
    for yr in range(first_y, end.year + 1):
        idx_url = "%s/news/press-releases/%d" % (BASE, yr)
        try:
            entries = parse_year_index(fetch(idx_url), yr)
        except Exception as exc:
            errors.append("%s: %s" % (idx_url, str(exc)[:120]))
            continue
        todo = [e for e in entries if start <= e["date"] <= end and doc_id_for(e["url"]) not in known]
        listed += sum(1 for e in entries if start <= e["date"] <= end)
        docs, ments = [], []
        for e in todo:
            try:
                d, m = row_for(e, fetch(e["url"]), keep_text=keep_text)
                docs.append(d)
                ments.append(m)
                known.add(d["doc_id"])
            except Exception as exc:
                errors.append("%s: %s" % (e["url"], str(exc)[:120]))
        if docs:
            new += eventdocs.ingest_rows(docs, ments)
    return {"listed": listed, "new": new, "errors": len(errors), "first_errors": errors[:5]}


def job_fdic_press(day, known, fetch=None, lookback_days=14):
    """Capture-job shape: (status, info)."""
    start = max(day - _dt.timedelta(days=lookback_days), _dt.date(FIRST_YEAR, 1, 1))
    res = history(start, day, known=known, fetch=fetch)
    status = "ok" if res["errors"] == 0 else "partial"
    return status, {"listed": res["listed"], "new": res["new"], "errors": res["errors"],
                    "first_errors": res["first_errors"]}
