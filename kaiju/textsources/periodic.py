"""SEC 10-K and 10-Q sections for the concept map: risk factors and MD&A (#50 wave, batch us-text).

What is kept: only the sections that carry the story, not the whole filing.

- 10-K / 10-K405: **Item 1A Risk Factors** (exists from fiscal years ending
  after 1 Dec 2005) and **Item 7 MD&A**.
- 10-Q: **Item 2 MD&A** (Part I) and **Item 1A Risk Factors** (Part II, from
  2005). Before those years the section does not exist; that is "absent in
  that era", not a failed extraction, and the measurement reports it so.

**One source, `sec_periodic`, with `kind` = the form** (10-K, 10-K405, 10-Q).
The sections of a 10-K and a 10-Q are the same kind of text (an issuer's own
account of its risks and results) and are read by the same extractor later;
one source keeps one backfill state, one terms entry and one cache folder,
while `kind` still lets a query separate the forms.

**One submission parser.** `edgar.parse_submission` reads the complete
submission (header, every document); this module only adds the section finder
on top of `edgar.html_to_text`. Amendments (10-K/A, 10-Q/A) and the small
business forms (10-KSB, 10-QSB) are not stored: amendments are mostly
exhibit-only or Part III, and 10-KSB has a different item layout.

**Sections.** The finder works on text, not tags, so one routine reads the
pre-2001 plain-text filings and the HTML and inline-XBRL ones. For each
section it lists every line that starts like the section heading (so the table
of contents counts as a candidate) and pairs each with the NEAREST following
line that starts like the next item's heading; the longest pair wins. A table
of contents entry is paired with the very next table entry and so is short; a
cross-reference inside prose does not start a line. When a 10-K's Item 7 only
points to the annual report (Exhibit 13, common before 2005), the MD&A is read
from the EX-13 document instead (`route` = "ex13").

**Time.** Same as 8-Ks: the header's acceptance time (New York) in UTC; before
about 2002 headers have none, and the filing counts as published at the END of
its filing date in New York (late, never early; `meta.time_basis` says which).

**Download size.** `fetch_head` stops at the end of the first document (the form
itself) instead of pulling the complete submission; `ingest_submission(refetch=)`
falls back to the full file only when the MD&A is incorporated from an annual
report exhibit.

**Storage.** The document row (form, filer, period, link, hash and a per-section
report) goes to the text store. The extracted sections go gzipped to
`text/cache/sec_periodic/<accession>.txt.gz`. They are kept because the
extraction needs the whole multi-megabyte submission (median 0.7 MB, up to
36 MB measured) while the sections are a few percent of it; the filing itself
stays at its permanent EDGAR address.

Pure ASCII by project convention.
"""

import gzip
import hashlib
import os
import re

from .. import textstore
from . import edgar

SOURCE = "sec_periodic"
FORMS = ("10-K", "10-K405", "10-Q")
MAX_SECTION = 700000        # characters; a longer section is cut and flagged
SHORT = 200                 # body shorter than this is reported as "short"

_PREFIX = r"^[ \t>*|]*(?:part[ \t]+[iv]+[\s,.:;\-\u2013\u2014]*)?item\s{0,8}"
_SEP = r"[\s.:;\-\u2013\u2014()]*"
_MGMT = r"management\W{0,2}s?\s+(?:discussion|narrative)"


def _start(num, title):
    return re.compile(_PREFIX + num + r"\b" + _SEP + title, re.I | re.M)


def _end(*nums):
    return re.compile(_PREFIX + r"(?:%s)\b" % "|".join(nums), re.I | re.M)


# section id -> (label, start pattern, end pattern)
SPECS = {
    "10-K": {
        "1A": ("Item 1A Risk Factors", _start("1a", r"risk\s+factors"), _end("1b", "1c", "2")),
        "7": ("Item 7 MD&A", _start("7", _MGMT), _end("7a", "8")),
    },
    "10-Q": {
        "2": ("Item 2 MD&A", _start("2", _MGMT), _end("3", "4", "5", "6")),
        "1A": ("Item 1A Risk Factors", _start("1a", r"risk\s+factors"), _end("2", "3", "4", "5", "6")),
    },
}
SPECS["10-K405"] = SPECS["10-K"]

# Annual-report MD&A (Exhibit 13): the heading is not an item.
_EX13_START = re.compile(r"^[ \t>*|]*" + _MGMT + r"[^\n]{0,80}$", re.I | re.M)
_EX13_END = re.compile(r"^[ \t>*|]*(?:report[ \t]+of[ \t]+(?:independent|management|the[ \t]+independent)|"
                       r"independent[ \t]+(?:auditors|accountants|registered)|"
                       r"consolidated[ \t]+(?:balance[ \t]+sheets?|statements?[ \t]+of)|"
                       r"selected[ \t]+(?:consolidated[ \t]+)?financial)", re.I | re.M)
_BARE_MGMT = re.compile(r"^[ \t>*|]*" + _MGMT + r"[^\n]{0,80}$", re.I | re.M)
_BARE_RISK = re.compile(r"^[ \t>*|]*risk[ \t]+factors[ \t.:]*$", re.I | re.M)
_END_BARE_RISK = re.compile(_PREFIX + r"(?:1b|1c|2|3|4|5|6)\b|^[ \t>*|]*(?:unresolved[ \t]+staff[ \t]+comments|"
                            r"properties|legal[ \t]+proceedings)[ \t.:]*$", re.I | re.M)
_BY_REF = re.compile(r"incorporated\s+(?:herein\s+)?by\s+reference|set\s+forth\s+(?:in|under)|"
                     r"contained\s+in\s+the\s+(?:annual|company)|see\s+(?:the\s+)?(?:annual|exhibit)", re.I)


def _pairs(text, start, end):
    """(start_index, end_index) for every heading-like start, each with the
    nearest following end heading (or the end of the text)."""
    ends = [m.start() for m in end.finditer(text)]
    out, j = [], 0
    for m in start.finditer(text):
        while j < len(ends) and ends[j] <= m.end():
            j += 1
        out.append((m.start(), ends[j] if j < len(ends) else len(text)))
    return out


def find_section(text, start, end):
    """The longest heading-to-next-heading span, or None. The heading line is
    kept as the first line of the span."""
    pairs = _pairs(text, start, end)
    if not pairs:
        return None
    a, b = max(pairs, key=lambda p: p[1] - p[0])
    return text[a:b].strip()


def _body_len(span):
    """Characters after the heading line itself."""
    parts = span.split("\n", 1)
    return len(parts[1].strip()) if len(parts) > 1 else 0


def _ex13_mdna(exhibits):
    best = None
    for raw in exhibits:
        text = edgar.html_to_text(raw)
        for a, b in _pairs(text, _EX13_START, _EX13_END):
            if best is None or b - a > len(best):
                best = text[a:b].strip()
    return best


def main_document(sub):
    """The filing's own document: the one whose TYPE is the form."""
    for d in sub["documents"]:
        if d["type"].upper() == (sub["form"] or "").upper():
            return d
    return None


def extract(sub):
    """Parsed submission -> {section id: {label, status, text, chars, route}}.

    status: found (a body of SHORT characters or more), short (a heading with a
    short body, e.g. "no material changes" or "not required"), missing (no
    heading found). Never raises for a missing section; raises ValueError when
    the filing has no main document at all.
    """
    form = (sub["form"] or "").upper()
    if form not in SPECS:
        raise ValueError("not a 10-K or 10-Q: %s" % sub["form"])
    doc = main_document(sub)
    if doc is None:
        raise ValueError("no %s document in submission %s" % (form, sub.get("accession")))
    text = edgar.html_to_text(doc["raw"])
    text = re.sub(r"^\s*<PAGE>.*$", "", text, flags=re.M)
    out = {}
    for sec, (label, start, end) in SPECS[form].items():
        span, route = find_section(text, start, end), "main"
        needs_exhibit = False
        if sec in ("7", "2") and (span is None or _body_len(span) < SHORT):
            # Some filings head the section "Management's Discussion and Analysis"
            # with no item number at all.
            alt = find_section(text, _BARE_MGMT, end)
            if alt and (span is None or len(alt) > len(span)):
                span, route = alt, "bare_heading"
        if sec == "1A" and (span is None or _body_len(span) < SHORT) and sub["published_at"].year >= 2006:
            # A bare "Risk Factors" heading with no item number. Only where Item 1A
            # exists (rule effective for fiscal years ending after 1 Dec 2005):
            # earlier, a "Risk Factors" heading is a voluntary part of Item 1.
            alt = find_section(text, _BARE_RISK, _END_BARE_RISK)
            if alt and (span is None or len(alt) > len(span)):
                span, route = alt, "bare_heading"
        if sec == "7" and (span is None or (_body_len(span) < 3000 and _BY_REF.search(span or ""))):
            needs_exhibit = not any(d["type"].upper().startswith("EX-13") for d in sub["documents"])
            alt = _ex13_mdna([d["raw"] for d in sub["documents"] if d["type"].upper().startswith("EX-13")])
            if alt and (span is None or len(alt) > len(span)):
                span, route = alt, "ex13"
        if span is None:
            out[sec] = {"label": label, "status": "missing", "text": "", "chars": 0, "route": None, "cut": False,
                        "needs_exhibit": needs_exhibit}
            continue
        cut = len(span) > MAX_SECTION
        if cut:
            span = span[:MAX_SECTION]
        body = _body_len(span)
        out[sec] = {"label": label, "status": "found" if body >= SHORT else "short", "text": span,
                    "chars": len(span), "route": route, "cut": cut, "needs_exhibit": needs_exhibit}
    return out


def sections_text(secs):
    return "\n\n".join("=== %s ===\n%s" % (s["label"], s["text"]) for s in secs.values() if s["text"])


def report(secs):
    return {k: {"status": v["status"], "chars": v["chars"], "route": v["route"], "cut": v["cut"]}
            for k, v in secs.items()}


def _cache_path(accession):
    return os.path.join(textstore.root(), "cache", SOURCE, accession.replace("-", "") + ".txt.gz")


def rows_for(sub, secs, entity=None, recorded_at=None):
    """Parsed submission and its sections -> the document row."""
    text = sections_text(secs)
    now = recorded_at or textstore._now()
    return {
        "doc_id": "sec:" + sub["accession"], "source": SOURCE, "kind": sub["form"],
        "url": edgar.filing_url(sub["cik"], sub["accession"]),
        "title": "%s %s%s" % (sub["company"], sub["form"],
                              " for period %s" % sub["period"] if sub.get("period") else ""),
        "published_at": sub["published_at"], "recorded_at": now,
        "entity_ids": [entity] if entity else [], "language": "en",
        "chars": len(text), "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None,
        "raw_kept": bool(text),
        "meta": {"cik": sub["cik"], "company": sub["company"], "sic": sub["sic"], "period": sub["period"],
                 "accepted_local": sub["accepted_local"], "time_basis": sub.get("time_basis", "acceptance"),
                 "sections": report(secs)},
    }


def ingest_submission(raw, index=None, refetch=None, index_day=None):
    """Parse one submission, extract its sections, write the document row and
    the gzipped sections. A filing none of whose sections was found is still
    stored (its meta says so) so a rerun does not fetch it again.

    `raw` may be only the head of the submission (header and first document,
    from `fetch_head`). When the MD&A then looks like it lives in an annual
    report exhibit (EX-13) that was not in `raw`, `refetch()` is called once
    for the complete submission and the filing is read again.
    Returns the document row."""
    sub = edgar.parse_submission(raw)
    if (sub["form"] or "").upper() not in SPECS:
        raise ValueError("not a 10-K or 10-Q: %s" % sub["form"])
    secs = extract(sub)
    if refetch is not None and any(v.get("needs_exhibit") for v in secs.values()):
        sub = edgar.parse_submission(refetch())
        secs = extract(sub)
    if index_day is not None:
        sub = edgar.bound_to_index_day(sub, index_day)
    entity = None
    if index is not None:
        entity, _why = index.resolve(cik=sub["cik"])
    doc = rows_for(sub, secs, entity=entity)
    text = sections_text(secs)
    if text:
        path = _cache_path(sub["accession"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(text)
    textstore.append("documents", [doc])
    return doc


# ---- network (isolated; not used by the tests) ------------------------------

def list_periodic(day):
    """All 10-K, 10-K405 and 10-Q filings EDGAR indexed on one day:
    (cik, company, form, path). Reuses the 8-K listing's file lookup."""
    from .. import net
    names = edgar.quarter_files(day)
    stem = "form.%s.idx" % day.strftime("%Y%m%d")
    url = edgar.daily_index_url(day)
    if names is not None:
        if stem in names:
            pass
        elif stem + ".gz" in names:
            url += ".gz"
        else:
            return []
    body, _meta = net.get(url)
    if body is None:
        return []
    if url.endswith(".gz"):
        body = gzip.decompress(body)
    return parse_form_index(body.decode("latin-1") if isinstance(body, bytes) else body)


def parse_form_index(text):
    """Daily form index -> rows for the stored forms. Same trailing-space layout
    as the 8-K parser; a day with matching rows that parses to nothing raises."""
    out, raw = [], 0
    for line in text.splitlines():
        line = line.strip()
        first = line.split(None, 1)[0] if line else ""
        if first in FORMS:
            raw += 1
            m = re.match(r"^(\S+)\s+(.+?)\s+(\d+)\s+(\d{8})\s+(\S+)$", line)
            if m:
                out.append({"form": m.group(1), "company": m.group(2).strip(), "cik": m.group(3), "path": m.group(5)})
    if raw and not out:
        raise ValueError("form index has %d 10-K/10-Q rows but none parsed: the layout changed" % raw)
    return out


def fetch_head(path, limit=80 * 1024 * 1024):
    """Header plus the FIRST document of a submission, stopping the download at
    its closing tag. The form itself is always the first document (checked on
    140 real filings), and the exhibits and XBRL behind it are 3 to 5 times
    larger for filings after 2012 (mean complete submission 12.8 MB in 2022
    against 3.0 MB for the form). Same host spacing and User-Agent as
    `net.get`; the connection is closed once the first document ends."""
    import time
    import urllib.error
    import urllib.request
    import zlib
    from .. import net
    url = "https://www.sec.gov/Archives/" + path
    delay, last = 2.0, None
    for attempt in range(4):
        net._throttle("www.sec.gov")
        req = urllib.request.Request(url, headers={"User-Agent": net.UA, "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                gz = r.headers.get("Content-Encoding") == "gzip"
                dec = zlib.decompressobj(16 + zlib.MAX_WBITS) if gz else None
                buf = b""
                while len(buf) < limit:
                    chunk = r.read(262144)
                    if not chunk:
                        break
                    buf += dec.decompress(chunk) if dec else chunk
                    if b"</DOCUMENT>" in buf:
                        break
                i = buf.find(b"</DOCUMENT>")
                if i < 0:
                    raise net.NetError("no closing </DOCUMENT> in the first %d bytes of %s" % (len(buf), url), url=url)
                return buf[:i + len(b"</DOCUMENT>")].decode("utf-8", "replace") + "\n"
        except urllib.error.HTTPError as e:
            last = net.NetError("HTTP %d for %s" % (e.code, url), status=e.code, url=url)
            if e.code < 500 and e.code != 429:
                raise last
        except (urllib.error.URLError, OSError, zlib.error) as e:
            last = net.NetError("%s for %s" % (type(e).__name__, url), transport=True, url=url)
        time.sleep(delay)
        delay *= 2
    raise last


def fetch_submission(path):
    """The complete submission for an index path. Large filings: 240 s timeout."""
    from .. import net
    body, _meta = net.get("https://www.sec.gov/Archives/" + path, timeout=240)
    return body.decode("utf-8", "replace") if isinstance(body, bytes) else body
