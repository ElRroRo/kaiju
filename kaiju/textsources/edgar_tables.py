"""SEC EDGAR financial table extraction: finds table lines and parses structured rows.

Finds table-like lines in filing segments and parses them into rows
{label, values, start, end}, attaching header columns when present.

Pure ASCII by project convention.
"""

import re

NUMCH = set("0123456789$%(),.-")
NUMGRP = re.compile(r"\(?\$?\d[\d,.]*\)?%?")
_VAL_PAT = re.compile(r"\(?\s*\$?\s*\d[\d,.]*\s*\)?\s*%?")
_SEP_RE = re.compile(r"^[\s\-=\._]+$")
_PERIOD_WORD_RE = re.compile(
    r"\b(?:19\d\d|20\d\d|FY\d\d|Q[1-4]|Ended|Months|Weeks|December|September|March|June|Quarter|Year|Three|Six|Nine|Twelve)\b",
    re.I,
)


class TableValue(float):
    """Numeric value from a table, carrying an optional unit flag (such as '%')."""

    def __new__(cls, val, unit=None):
        obj = super().__new__(cls, val)
        obj.unit = unit
        return obj

    def __repr__(self):
        if self.unit:
            return "%s%s" % (float(self), self.unit)
        if self.is_integer():
            return str(int(self))
        return str(float(self))


def table_line(line):
    """True when a line looks like tabular data (density or number groups)."""
    s = line.strip()
    if not s:
        return False
    dense = sum(c in NUMCH for c in s if not c.isspace()) / max(1, sum(not c.isspace() for c in s))
    return dense >= 0.4 or (len(NUMGRP.findall(s)) >= 3 and "   " in line)


def _parse_val(token):
    s = token.strip()
    is_pct = "%" in s
    s = s.replace("%", "").strip()
    is_neg = False
    if s.startswith("(") and s.endswith(")"):
        is_neg = True
        s = s[1:-1].strip()
    elif s.startswith("-"):
        is_neg = True
        s = s[1:].strip()
    s = s.replace("$", "").replace(",", "").strip()
    val = float(s)
    if is_neg:
        val = -val
    return TableValue(val, unit="%" if is_pct else None)


def _parse_header_columns(line):
    s = line.strip()
    if _SEP_RE.match(s):
        return None
    tokens = s.split()
    if len(tokens) >= 2 and all(re.fullmatch(r"(?:19\d\d|20\d\d|FY\d\d)", t) for t in tokens):
        return tokens
    parts = [p.strip() for p in re.split(r"[ \t]{2,}|\t+", s) if p.strip()]
    if len(parts) >= 2:
        year_or_period = sum(bool(_PERIOD_WORD_RE.search(p)) for p in parts)
        if year_or_period >= len(parts) / 2:
            return parts
    return None


def table_rows(text):
    """Finds the table-like lines of a segment and parses them into rows:

    {label, values: [..], start, end}
    - values are numbers (parentheses negative, % kept as unit flag, $ and commas stripped)
    - a header line of years or periods above the rows is attached as 'columns' when present
    """
    rows = []
    current_columns = None

    for m in re.finditer(r"([^\r\n]*)(\r?\n|$)", text):
        line = m.group(1)
        start = m.start(1)
        end = m.end(1)
        s = line.strip()
        if not s:
            continue
        if _SEP_RE.match(s):
            continue

        hdr = _parse_header_columns(line)
        if hdr:
            current_columns = hdr
            continue

        if not table_line(line):
            if len(s) > 100 and not any(c in NUMCH for c in s):
                current_columns = None
            continue

        matches = list(_VAL_PAT.finditer(line))
        if not matches:
            continue
        first_m = matches[0]
        label_raw = line[:first_m.start()].strip()
        label = re.sub(r"[\s.:\-\u2013\u2014]+$", "", label_raw).strip()
        if not label:
            continue

        values = [_parse_val(vm.group(0)) for vm in matches]
        row = {
            "label": label,
            "values": values,
            "start": start,
            "end": end,
        }
        if current_columns:
            row["columns"] = current_columns
        rows.append(row)

    return rows
