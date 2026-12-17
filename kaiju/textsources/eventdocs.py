"""Row builders shared by the us-events text sources (openFDA, ClinicalTrials.gov,
USITC HTS, USGS earthquakes, Wikipedia current events, USPTO, Regulations.gov,
CourtListener).

One place for the document and mention row shape so each source module holds only
its own parsing, timing and event rules. Nothing here touches the network.

Pure ASCII by project convention.
"""

import hashlib

from .. import textstore


def doc_row(doc_id, source, kind, url, title, published_at, recorded_at, entity_ids=None, language="en",
            summary="", meta=None):
    """One documents row. `summary` is hashed and counted as the stored text; the body is never kept."""
    text = (title or "") + " " + (summary or "")
    return {
        "doc_id": doc_id, "source": source, "kind": kind, "url": url, "title": title,
        "published_at": published_at, "recorded_at": recorded_at,
        "entity_ids": [e for e in (entity_ids or []) if e], "language": language,
        "chars": len(text), "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(), "raw_kept": False,
        "meta": dict(meta or {}, summary=(summary or "")[:700]),
    }


def mention_row(doc_id, source, published_at, recorded_at, entity_id, entity_text, entity_type, what,
                event_type, extractor, happened_on=None, evidence=None, confidence="medium",
                role="subject", modality="announced", version="1"):
    """One rule mention. Exactly one per document, id `<doc_id>#doc`."""
    return {
        "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": source, "published_at": published_at,
        "recorded_at": recorded_at, "entity_id": entity_id, "entity_text": entity_text,
        "entity_type": entity_type, "entity_role": role, "what": (what or "")[:200], "event_type": event_type,
        "modality": modality, "happened_on": happened_on, "effective_on": None, "macro_link": None,
        "evidence": (evidence or what or "")[:240], "confidence": confidence,
        "extractor": extractor, "extractor_version": version,
    }


def resolve_name(index, name, **hints):
    """Entity id for a company name by the spine's rules, or None. Never guesses."""
    if index is None or not name:
        return None
    return index.resolve(name, **hints)[0]


def ingest_rows(docs, mentions):
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


def month_chunks(start, end, days=31):
    """[start, end] cut into runs of at most `days` calendar days."""
    import datetime as _dt
    out, a = [], start
    while a <= end:
        b = min(end, a + _dt.timedelta(days=days - 1))
        out.append((a, b))
        a = b + _dt.timedelta(days=1)
    return out
