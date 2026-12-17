"""Shared pieces of the central-bank text sources (ECB, BIS, BoE, BoC, RBA, Fed transcripts).

Each of those sources publishes documents whose substance is the text (a
speech, a policy statement, minutes): the text is kept gzipped under
`text/cache/<source>/` because the bulk files change and some pages move. This
module holds what they share: end-of-day timing in the issuer's own time zone,
the document and mention rows, and the cache write.

**Time rule.** `published_at` is when the public could first see the document,
in UTC. A page that gives only a date counts as published at the END of that
day (23:59:59) in the issuer's own time zone (Frankfurt for the ECB, London
for the BoE...), so a rewind sees it late, never early. Where a source gives a
time, `at_local` converts it.

Pure ASCII by project convention.
"""

import datetime as _dt
import gzip
import hashlib
import os
import re
import zoneinfo

from .. import textstore

FRANKFURT = zoneinfo.ZoneInfo("Europe/Berlin")
LONDON = zoneinfo.ZoneInfo("Europe/London")
BASEL = zoneinfo.ZoneInfo("Europe/Zurich")
OTTAWA = zoneinfo.ZoneInfo("America/Toronto")
SYDNEY = zoneinfo.ZoneInfo("Australia/Sydney")
NEW_YORK = zoneinfo.ZoneInfo("America/New_York")

_LONG = "January February March April May June July August September October November December".split()
MONTHS = {m: i for i, m in enumerate(_LONG, 1)}
MONTHS.update({m[:3]: i for i, m in enumerate(_LONG, 1)})
MONTHS["Sept"] = 9


def end_of_day(d, tz):
    return _dt.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=tz).astimezone(_dt.timezone.utc)


def at_local(d, hour, minute, tz):
    return _dt.datetime(d.year, d.month, d.day, hour, minute, tzinfo=tz).astimezone(_dt.timezone.utc)


def parse_date(text):
    """'16 September 2008', 'September 16, 2008', '2008-09-16' -> date, or None."""
    t = (text or "").strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(\d{1,2})\s+([A-Z][a-z]+)\.?\s+(\d{4})", t)
    if m and m.group(2) in MONTHS:
        return _dt.date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
    m = re.search(r"([A-Z][a-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})", t)
    if m and m.group(1) in MONTHS:
        return _dt.date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)))
    return None


def cache_text(source, slug, text):
    path = os.path.join(textstore.root(), "cache", source, slug + ".txt.gz")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(text)
    return path


def doc_row(source, doc_id, kind, url, title, published_at, entity, text, keep_text=True, meta=None,
            language="en", recorded_at=None):
    slug = doc_id.split(":", 1)[1]
    if keep_text and text:
        cache_text(source, slug, text)
    return {
        "doc_id": doc_id, "source": source, "kind": kind, "url": url, "title": title,
        "published_at": published_at, "recorded_at": recorded_at or textstore._now(),
        "entity_ids": [entity] if entity else [], "language": language,
        "chars": len(text) if text is not None else None,
        "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest() if text is not None else None,
        "raw_kept": bool(keep_text and text), "meta": meta or {},
    }


def mention_row(doc, entity, entity_text, what, event_type, extractor, evidence=None, happened_on=None):
    return {
        "mention_id": doc["doc_id"] + "#doc", "doc_id": doc["doc_id"], "source": doc["source"],
        "published_at": doc["published_at"], "recorded_at": doc["recorded_at"],
        "entity_id": entity, "entity_text": entity_text, "entity_type": "central_bank", "entity_role": "subject",
        "what": (what or "")[:200], "event_type": event_type, "modality": "announced",
        "happened_on": happened_on, "evidence": (evidence or what or "")[:240], "confidence": "high",
        "extractor": extractor, "extractor_version": "1",
    }


def store(docs, mentions):
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)
