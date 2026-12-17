"""Legal-name normalization for the one place organisation names are compared.

Used by the CIK-to-LEI rule (resolve.lei_match), where it is only one leg of
three. Normalization is symmetric - both sides go through the same function -
so it can only ever make two spellings of one name agree; it cannot make a
different name look like a match on its own, and the jurisdiction and address
legs are what stand between a coincidence and a resolution.

EDGAR's conformed names are upper-case, abbreviated and sometimes carry a
state suffix ("NVIDIA CORP", "NVIDIA CORP/CA"); GLEIF's are the registered
legal names ("NVIDIA CORPORATION"). The token map folds each abbreviation to
one canonical spelling.

Pure ASCII by project convention.
"""

import re
import unicodedata

# Folded to ONE spelling, whichever side it appears on.
TOKEN_MAP = {
    "CORPORATION": "CORP",
    "INCORPORATED": "INC",
    "COMPANY": "CO",
    "LIMITED": "LTD",
    "HLDGS": "HOLDINGS",
    "HLDG": "HOLDING",
    "INTL": "INTERNATIONAL",
    "GRP": "GROUP",
    "SVCS": "SERVICES",
    "MFG": "MANUFACTURING",
    "BANCORPORATION": "BANCORP",
}

# "L L C" after punctuation removal is "LLC"; likewise for the other dotted forms.
_SPACED = [("L L C", "LLC"), ("L P", "LP"), ("N V", "NV"), ("S A", "SA"), ("P L C", "PLC"),
           ("L L P", "LLP")]

_STATE_SUFFIX = re.compile(r"\s*[/\\][A-Z]{2,3}[/\\]?\s*$")


def norm(name):
    """Canonical comparison form of a legal name, or '' for nothing."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", str(name))
    s = s.encode("ascii", "ignore").decode("ascii").upper().strip()
    s = _STATE_SUFFIX.sub("", s)
    s = s.replace("&", " AND ").replace("'", "")
    s = re.sub(r"[^A-Z0-9]+", " ", s)
    s = " %s " % re.sub(r"\s+", " ", s).strip()
    for spaced, joined in _SPACED:
        s = s.replace(" %s " % spaced, " %s " % joined)
    tokens = [TOKEN_MAP.get(t, t) for t in s.split()]
    if tokens and tokens[0] == "THE" and len(tokens) > 1:
        tokens = tokens[1:]
    return " ".join(tokens)


def strip_state_suffix(name):
    """EDGAR's "/DE" or "/CA/" suffix off an upper-case name."""
    return _STATE_SUFFIX.sub("", name)


def norm_city(city):
    return norm(city)


def zip5(code):
    """First five digits of a US postal code, or None."""
    if not code:
        return None
    m = re.match(r"\s*(\d{5})", str(code))
    return m.group(1) if m else None
