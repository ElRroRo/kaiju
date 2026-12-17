"""Offline, deterministic adapter tests. No network, no store.

The map's testing posture: fixtures only, never live API calls in tests. These
exist because the ETA-539 CSV ships opaque positional column names (c1..c23), so
a column reshuffle at DOL would be invisible to any header check. The adapter
defends against that with DOL's own published arithmetic identity, and the point
of these tests is to prove the defence actually fires.

    python -m pytest tests/ -q        (or: python tests/test_sources.py)
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import sources  # noqa: E402

HEAD = ",".join('"%s"' % c for c in sources.ETA539_HEADER)

# One real row, taken verbatim from the live file 2026-08-16. c17=16996,
# c18=205263, c19=8.28 satisfies DOL's identity c19 = (c17 * 100) / c18.
ROW = ('"AK","1986-02-15",6,1986-02-08,2048,8,9,0,0,21230,400,133,0,0,'
       '3287,3331,0,0,16996,205263,8.28,7.53,109.96,"B",1985-12-29')

CLEAN = (HEAD + "\n" + ROW + "\n").encode("ascii")


def test_parses_clean_file():
    out = sources.parse_eta539(CLEAN)
    assert set(out) == {("AK", "IC"), ("AK", "CW"), ("AK", "IUR")}
    import datetime as dt
    d = dt.date(1986, 2, 15)
    assert out[("AK", "IC")][d] == 2048.0     # c3
    assert out[("AK", "CW")][d] == 21230.0    # c8
    assert out[("AK", "IUR")][d] == 8.28      # c19


def test_rejects_renamed_header():
    bad = CLEAN.replace(b'"c3"', b'"initial_claims"')
    try:
        sources.parse_eta539(bad)
    except sources.SourceError:
        return
    raise AssertionError("a renamed header was accepted silently")


def test_rejects_column_reshuffle():
    """The important one: headers still say c17,c18 but the values swapped.

    No header check can catch this. Only the identity can.
    """
    bad = CLEAN.replace(b",16996,205263,", b",205263,16996,")
    try:
        sources.parse_eta539(bad)
    except sources.SourceError as e:
        assert "identity" in str(e)
        return
    raise AssertionError("a column reshuffle was accepted silently")


def test_rejects_empty_file():
    try:
        sources.parse_eta539(b"")
    except sources.SourceError:
        return
    raise AssertionError("an empty file was accepted")


