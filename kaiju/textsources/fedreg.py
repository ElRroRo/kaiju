"""The Federal Register: US rules, proposed rules, notices, presidential documents (#50).

Keyless JSON API (`federalregister.gov/api/v1`), US public domain, verified
2026-11-03. Every executive order, tariff action, final and proposed rule and
agency notice is here, from 1994.

**Keep the summary, fetch the rest when asked.** The store keeps each
document's title, abstract, agencies, topics and permalink; the full text stays
at its permanent federalregister.gov address (the owner's rule: do not
download what a live query gives back unchanged).

**Time.** The issue is dated by `publication_date`; a document is on public
inspection a day earlier, but not every one, and the inspection time is not in
these fields. So a document counts as published at the END of its publication
date, New York time. A rewind may see it a few hours late, never early.

**Mentions by rule.** One mention per document: the event type comes from the
document type and a few unambiguous words (a "tariff" or "duties" title is a
tariff change; "sanctions" a sanctions action), and the agency resolves to an
institution where the spine knows it.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import re

from .. import textstore
from .fed import end_of_day

SOURCE = "federal_register"
API = "https://www.federalregister.gov/api/v1/documents.json"
FIELDS = ("document_number", "title", "type", "publication_date", "agencies", "html_url", "abstract",
          "effective_on", "significant", "topics", "action", "executive_order_number")
TYPE_EVENT = {"Rule": "regulation_final", "Proposed Rule": "regulation_proposed",
              "Presidential Document": "executive_action", "Notice": "regulatory_notice"}
WORD_EVENT = [
    # Anti-dumping and countervailing notices are routine (dozens a week): their
    # own type, so they do not crowd out a real tariff change. "Customs" alone
    # is not a tariff ("Immigration and Customs Enforcement" matched it).
    (r"\b(antidumping|anti-dumping|countervailing)\b", "trade_remedy"),
    (r"\b(tariffs?|duties)\b", "tariff_change"),
    (r"\bsanctions?\b|\bblocking property\b", "sanctions"),
    (r"\bexport controls?\b|\bentity list\b", "export_control"),
    (r"\bemergency\b", "national_emergency"),
]


# Who may change a trade tariff. FERC's "Electronic Tariff Filings" are utility
# rate sheets, not trade tariffs (found on the April 2025 backfill).
TARIFF_ISSUERS = ("Executive Office of the President", "Office of the United States Trade Representative",
                  "Trade Representative, Office of United States", "U.S. Customs and Border Protection",
                  "Customs and Border Protection Bureau", "International Trade Administration")


def event_type(doc):
    t = (doc.get("title") or "") + " " + (doc.get("action") or "")
    # Paperwork Reduction Act notices are about forms, never policy.
    if re.match(r"\s*(Agency Information Collection Activities|Information Collection)", doc.get("title") or "", re.I):
        return "paperwork_notice"
    agencies = " ".join((a.get("name") or a.get("raw_name") or "") for a in (doc.get("agencies") or []) if a)
    for pat, etype in WORD_EVENT:
        if re.search(pat, t, re.I):
            if etype == "tariff_change" and not (doc.get("type") == "Presidential Document"
                                                 or any(x.lower() in agencies.lower() for x in TARIFF_ISSUERS)):
                continue
            return etype
    return TYPE_EVENT.get(doc.get("type"), "other")


def rows_for(results, index=None, recorded_at=None):
    """API results -> (document rows, mention rows)."""
    from .. import namelink
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in results:
        pub = _dt.date.fromisoformat(r["publication_date"])
        when = end_of_day(pub)
        doc_id = "fedreg:" + r["document_number"]
        agencies = [a.get("name") or a.get("raw_name") for a in (r.get("agencies") or []) if a]
        meta = {"agencies": agencies, "topics": r.get("topics") or [], "action": r.get("action"),
                "effective_on": r.get("effective_on"), "significant": r.get("significant"),
                "executive_order_number": r.get("executive_order_number"), "abstract": r.get("abstract")}
        linked = namelink.link_document(SOURCE, r.get("title"), meta, index, kind=r.get("type"), when=when)
        eids = linked["entity_ids"]
        ent = linked["primary_entity_id"]
        text = " ".join(x for x in (r.get("title"), r.get("abstract")) if x)
        docs.append({
            "doc_id": doc_id, "source": SOURCE, "kind": r.get("type"), "url": r.get("html_url"),
            "title": r.get("title"), "published_at": when, "recorded_at": now,
            "entity_ids": eids, "language": "en", "chars": len(text),
            "content_hash": hashlib.sha256(text.encode()).hexdigest(), "raw_kept": False,
            "meta": meta,
        })
        what = (r.get("title") or "")[:200]
        mentions.append({
            "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
            "recorded_at": now, "entity_id": ent, "entities": eids or None,
            "entity_text": agencies[0] if agencies else None,
            "entity_type": "government", "entity_role": "subject",
            "what": what, "event_type": event_type(r),
            "modality": "pending" if r.get("type") == "Proposed Rule" else "announced",
            "happened_on": r["publication_date"], "effective_on": r.get("effective_on"),
            "macro_link": None, "evidence": (r.get("abstract") or r.get("title") or "")[:240],
            "confidence": "high", "extractor": "rule:fedreg", "extractor_version": "3",
        })
    return docs, mentions


def ingest(results, index=None):
    docs, mentions = rows_for(results, index=index)
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


# ---- network (isolated) ------------------------------------------------------

def fetch_day(day, per_page=1000):
    """Every document in one day's issue (paginated)."""
    from .. import net
    import urllib.parse
    q = [("per_page", per_page), ("conditions[publication_date][is]", day.isoformat()), ("order", "oldest")]
    q += [("fields[]", f) for f in FIELDS]
    url = API + "?" + urllib.parse.urlencode(q)
    out = []
    while url:
        payload, _ = net.get_json(url)
        if "results" not in (payload or {}) and (payload or {}).get("count") != 0:
            raise net.NetError("Federal Register payload has no results: %r" % (list(payload or {})[:5],))
        out += payload.get("results") or []
        url = payload.get("next_page_url")
    return out
