"""US Department of Justice press releases (batch us-text): title, summary and link.

Keyless JSON API (`justice.gov/api/v1/press_releases.json`), US government
public information. Verified live 2026-11-04: about 275,000 releases, 50 per
page at most (a larger `pagesize` is clamped to 50), the oldest dated
2009-01-05. **The API holds nothing before 2009**, so the 2001-06 and 2008-09
episodes have no DOJ text here; that is the source's start, not a failed fetch.

**Keep the summary and the link, not the text.** The store keeps the title, the
teaser (the opening of the release, cleaned of the API's cp1252 mojibake), the
issuing components and the permalink. The body stays at its address (the owner's
rule: do not copy what a live query returns unchanged).

**Time.** `date` is the release date as an epoch at noon UTC of that calendar
day; no time of day is given. So a release counts as published at the END of
its date, New York time: late, never early. Releases migrated in 2014-2015 have
`created` years after `date`; `date` is the truth. A few Spanish-language items
have an empty `date`; for those `created` (an exact instant) is used.
Some releases carry a `date` a few days AFTER `created`; `date` is still used
(later, so never early).

**Day filter.** `parameters[date]=<epoch of noon UTC>` returns that day's
releases exactly (checked: 39 on 2020-03-16, 0 on a Sunday). A day with more than
50 is paged with `page=`.

**Mentions by rule.** One mention per release; the event type comes from the
verbs in the title (sentenced, pleaded guilty, charged, settlement, antitrust,
sanctions), and the entity is the Department of Justice (the spine's
`inst:doj`); the issuing component (an Assistant Attorney General's division,
a U.S. Attorney's office) is kept as the entity text.

Pure ASCII by project convention.
"""

import calendar
import datetime as _dt
import hashlib
import html
import re

from .. import textstore
from .fed import end_of_day

SOURCE = "doj_press"
API = "https://www.justice.gov/api/v1/press_releases.json"
PAGESIZE = 50
EXTRACTOR = "rule:doj-title"

# Order matters: the first match wins.
TITLE_EVENT = [
    (r"\b(sanctions?|export controls?|embargo|ieepa|smuggl\w+)\b", "sanctions_enforcement"),
    (r"\b(antitrust|price[- ]fixing|bid[- ]rigging|cartel)\b", "antitrust_action"),
    (r"\b(agrees? to pay|to pay \$|settle[sd]?|settlement|false claims act|resolve[sd]?)\b", "civil_settlement"),
    (r"\b(sentenced|sentencing)\b", "criminal_sentencing"),
    (r"\b(pleads? guilty|pleaded guilty|convicted|found guilty|guilty)\b", "criminal_conviction"),
    (r"\b(indicted|indictment|charged|charges|arrested|complaint|sues|lawsuit)\b", "criminal_or_civil_charge"),
]
_C1 = {i: bytes([i]).decode("cp1252", "replace") for i in range(0x80, 0xA0)}


def clean(text):
    """Teaser text: HTML entities undone, and the C1 control characters the API
    emits for curly quotes and dashes mapped through cp1252."""
    t = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    t = "".join(_C1.get(ord(c), c) if 0x80 <= ord(c) < 0xA0 else c for c in t)
    return re.sub(r"\s+", " ", t.replace("\xa0", " ")).strip()


def event_type(title):
    for pat, etype in TITLE_EVENT:
        if re.search(pat, title or "", re.I):
            return etype
    return "doj_press_release"


def epoch_for(day):
    """The `date` value the API uses for one calendar day."""
    return calendar.timegm(_dt.datetime(day.year, day.month, day.day, 12).timetuple())


def _created(r):
    m = re.search(r'datetime="([^"]+)"', r.get("created") or "")
    return _dt.datetime.fromisoformat(m.group(1)).astimezone(_dt.timezone.utc) if m else None


def release_day(r):
    """The calendar date in `date`, or None when it is empty."""
    if str(r.get("date") or "").strip().isdigit():
        return _dt.datetime.fromtimestamp(int(r["date"]), _dt.timezone.utc).date()
    return None


def published_at(r):
    """End of the release date in New York; `created` when the date is empty."""
    created = _created(r)
    day = release_day(r)
    if day is not None:
        return end_of_day(day)
    if created is None:
        raise ValueError("DOJ release %s has neither date nor created" % r.get("uuid"))
    return created


def rows_for(results, index=None, recorded_at=None):
    """API results -> (document rows, mention rows)."""
    from .. import namelink
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in results:
        when = published_at(r)
        doc_id = "doj:" + r["uuid"]
        title = clean(r.get("title"))
        teaser = (clean(r.get("teaser")) or clean(r.get("body")))[:700]     # some releases have no teaser
        comps = [c.get("name") for c in (r.get("component") or []) if c.get("name")]
        meta = {"components": comps, "topic": r.get("topic") or None, "number": r.get("number") or None,
                "teaser": teaser, "date_epoch": r.get("date") or None}
        linked = namelink.link_document(SOURCE, title, meta, index, kind="press_release", when=when)
        if linked["meta_updates"]:
            meta.update(linked["meta_updates"])
        eids = linked["entity_ids"]
        ent = linked["primary_entity_id"]
        text = title + " " + teaser
        docs.append({
            "doc_id": doc_id, "source": SOURCE, "kind": "press_release", "url": r.get("url"),
            "title": title, "published_at": when, "recorded_at": now,
            "entity_ids": eids, "language": "es" if title[:12].lower().startswith("el ") else "en",
            "chars": len(text), "content_hash": hashlib.sha256(text.encode()).hexdigest(), "raw_kept": False,
            "meta": meta,
        })
        mentions.append({
            "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
            "recorded_at": now, "entity_id": ent, "entities": eids or None,
            "entity_text": comps[0] if comps else "Department of Justice",
            "entity_type": "government", "entity_role": "subject",
            "what": title[:200], "event_type": event_type(title), "modality": "announced",
            "happened_on": release_day(r).isoformat() if release_day(r) else None,
            "macro_link": None, "evidence": (teaser or title)[:240],
            "confidence": "medium", "extractor": EXTRACTOR, "extractor_version": "1",
        })
    return docs, mentions


def ingest(results, index=None):
    docs, mentions = rows_for(results, index=index)
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


def check_payload(payload):
    """A response without results is an error, never an empty day."""
    if not isinstance(payload, dict) or "results" not in payload or "metadata" not in payload:
        raise ValueError("DOJ payload has no results/metadata: %r" % (list(payload or {})[:5],))
    return payload


# ---- network (isolated) --------------------------------------------------------

def fetch_day(day, fetch=None):
    """Every press release dated `day`, paged. Checks the count against what came back."""
    from .. import net
    fetch = fetch or (lambda url: net.get_json(url)[0])
    out, page = [], 0
    while True:
        q = "?pagesize=%d&page=%d&parameters[date]=%d" % (PAGESIZE, page, epoch_for(day))
        payload = check_payload(fetch(API + q))
        res = payload["results"]
        out += res
        total = int(payload["metadata"]["resultset"].get("count") or 0)
        if not res or len(out) >= total:
            break
        page += 1
    if len(out) < total:
        raise ValueError("DOJ %s: %d of %d releases came back" % (day, len(out), total))
    # the API has at least one wholly blank record (2025-06-05): counted above, not a release
    return [r for r in out if any(str(v or "").strip() for v in r.values())]


def history(start, end, known=(), fetch=None, index=None):
    """Fill [start, end] day by day. Returns counts and errors."""
    known = set(known)
    day, n, errors, days = start, 0, [], 0
    while day <= end:
        try:
            rows = [r for r in fetch_day(day, fetch=fetch) if "doj:" + r["uuid"] not in known]
            n += ingest(rows, index=index) if rows else 0
            days += 1
        except Exception as e:
            errors.append("%s: %s" % (day, str(e)[:120]))
        day += _dt.timedelta(days=1)
    return {"days": days, "new": n, "errors": len(errors), "first_errors": errors[:5]}
