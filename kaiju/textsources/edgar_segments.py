"""SEC EDGAR 8-K document segmenter: cuts filings into document order segments.

Each segment is {kind, item, title, start, end, text}:
- kind is 'item', 'exhibit' or 'preamble'
- item is a code in the numbering in force on date_filed (decimal from 2004-08-23,
  OLD_ITEMS whole numbers before), or None
- title is the item or exhibit title, or None
- start and end are character offsets into input text (tiling with no gaps/overlaps)
- text is the exact substring text[start:end]

Pure ASCII by project convention.
"""

import datetime as _dt
import re
from . import edgar

_HEADING_RE = re.compile(
    r"(?:^|\n)[ \t]*(item\b(?:\s*[\r\n]+\s*|[ \t]+)(\d+(?:\.\d+)?|\d+)([^\n]*))",
    re.I,
)

_SENTENCE_FOLLOW_RE = re.compile(
    r"^\s*(?:above|below|herein|hereof|hereunder|of\s+Form\s+8-K|of\s+this|shall|was|is|are|were|has|have|had|pursuant)\b",
    re.I,
)

_TOC_LINE_RE = re.compile(r"(?:\.{2,}\s*\d+|\s{3,}\d+)\s*$")
_NARRATIVE_START_RE = re.compile(r"^(?:on\s+[A-Z]|the\s+company|pursuant|in\s+accordance)", re.I)


def segments(text, date_filed):
    """Takes one stored filing text and returns a list of segments in document order.

    The segments tile the input with no gaps and no overlaps. Text before the
    first heading is preamble; each EX-99 block is one exhibit segment.
    """
    if not text:
        return []

    if isinstance(date_filed, str):
        day = _dt.date.fromisoformat(date_filed[:10])
    elif isinstance(date_filed, _dt.datetime):
        day = date_filed.date()
    elif isinstance(date_filed, _dt.date):
        day = date_filed
    else:
        raise TypeError("date_filed must be str, date, or datetime")

    is_decimal = day >= edgar.DECIMAL_ITEMS_FROM
    allowed_items = set(edgar.ITEMS.keys()) if is_decimal else set(edgar.OLD_ITEMS.keys())

    # 1. Document block boundaries
    doc_matches = list(re.finditer(r"^=== ([^\n]+) ===", text, re.M))
    exhibit_starts = [m.start() for m in doc_matches if m.group(1).upper().startswith("EX-99")]
    first_exhibit = exhibit_starts[0] if exhibit_starts else len(text)

    k_text = text[:first_exhibit]

    # 2. Find Item headings in 8-K block
    raw_matches = []
    for m in _HEADING_RE.finditer(k_text):
        full = m.group(0)
        item_offset = m.start() + (len(full) - len(full.lstrip("\r\n")))
        raw_num = m.group(2)
        rest = m.group(3)

        if is_decimal:
            if "." in raw_num:
                p = raw_num.split(".")
                code = "%d.%02d" % (int(p[0]), int(p[1]))
            else:
                code = None
        else:
            if "." in raw_num:
                code = None
            else:
                code = str(int(raw_num))

        if not code or code not in allowed_items:
            continue

        if _SENTENCE_FOLLOW_RE.search(rest):
            continue

        raw_matches.append((item_offset, code, rest))

    # Filter out Table of Contents entries if items are repeated or look like TOC lines
    code_counts = {}
    for offset, code, rest in raw_matches:
        code_counts[code] = code_counts.get(code, 0) + 1

    filtered = []
    for offset, code, rest in raw_matches:
        if code_counts[code] > 1:
            before = k_text[:offset]
            if "table of contents" in before.lower() and _TOC_LINE_RE.search(rest):
                continue
            if _TOC_LINE_RE.search(rest):
                continue
        filtered.append((offset, code, rest))

    # If duplicates still exist, keep the later occurrence (where body text is)
    if len(filtered) > len(set(c for _, c, _ in filtered)):
        seen = {}
        for idx, (offset, code, rest) in enumerate(filtered):
            seen[code] = idx
        filtered = [item for idx, item in enumerate(filtered) if seen[item[1]] == idx]

    segs = []
    if filtered:
        first_h = filtered[0][0]
        if first_h > 0:
            segs.append({
                "kind": "preamble",
                "item": None,
                "title": None,
                "start": 0,
                "end": first_h,
                "text": text[0:first_h],
            })
        for idx, (h_start, code, rest) in enumerate(filtered):
            h_end = filtered[idx + 1][0] if idx + 1 < len(filtered) else first_exhibit
            clean_rest = re.sub(r"^[\s.:\-\u2013\u2014]+|[\s.:\-\u2013\u2014]+$", "", rest)
            if clean_rest:
                title = clean_rest
            else:
                lines = [l.strip() for l in k_text[h_start:h_end].splitlines() if l.strip()]
                if len(lines) > 1 and len(lines[1]) < 150 and not _NARRATIVE_START_RE.match(lines[1]):
                    title = re.sub(r"^[\s.:\-\u2013\u2014]+|[\s.:\-\u2013\u2014]+$", "", lines[1])
                else:
                    title = edgar.item_meaning(code)[1]
            segs.append({
                "kind": "item",
                "item": code,
                "title": title,
                "start": h_start,
                "end": h_end,
                "text": text[h_start:h_end],
            })
    else:
        segs.append({
            "kind": "preamble",
            "item": None,
            "title": None,
            "start": 0,
            "end": first_exhibit,
            "text": text[0:first_exhibit],
        })

    # 3. Exhibits
    for idx, ex_m in enumerate(doc_matches):
        if not ex_m.group(1).upper().startswith("EX-99"):
            continue
        ex_start = ex_m.start()
        next_doc = next((m.start() for m in doc_matches if m.start() > ex_start), len(text))
        segs.append({
            "kind": "exhibit",
            "item": None,
            "title": ex_m.group(1).strip(),
            "start": ex_start,
            "end": next_doc,
            "text": text[ex_start:next_doc],
        })

    return segs
