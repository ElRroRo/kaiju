"""Fama-French 49 industries: a filer's industry by its own SIC code, and the day's 49 industry returns, known later.

The 49 are defined as sets of 4-digit SIC ranges (siccodes49.txt, copied from Kenneth French's data library), so a SEC
filer joins its industry through the SIC code it files under: a lookup, not a crosswalk. A SIC code in no range is in
no industry here (French's own files leave such firms out of the 49), and says so.

The daily returns (source `french`, IND49D_VW_*) are built from CRSP about two months after each month ends. On any
day they were not yet known, and Kaiju's store dates them by when it read them, so they never enter a test of what was
known that day (moves.py). `day()` shows them as what they are: known later. Pure ASCII.
"""
import datetime as _dt
import functools
import math
import os
import re

from . import moves

FILE = os.path.join(os.path.dirname(__file__), "siccodes49.txt")
PREFIX = "IND49D_VW_"
BASIS = ("Fama-French 49 industries (Kenneth French's data library, value-weighted daily returns from CRSP, published "
         "about two months after the month ends): known later, never part of what was known on the day")


@functools.lru_cache(maxsize=1)
def table():
    """[(number, short, name, [(lo, hi), ...])] in French's order."""
    out = []
    for line in open(FILE, encoding="ascii"):
        if line.startswith("#") or not line.strip():
            continue
        r = re.match(r"\s*(\d{4})-(\d{4})\b", line)
        if r:
            out[-1][3].append((int(r.group(1)), int(r.group(2))))
            continue
        h = re.match(r"\s*(\d+)\s+(\S+)\s+(.+?)\s*$", line)
        if h:
            out.append((int(h.group(1)), h.group(2), h.group(3), []))
    return out


def of_sic(sic):
    """(number, short, name) of the industry a 4-digit SIC code belongs to, or None."""
    try:
        s = int(str(sic or "").strip()[:4])
    except ValueError:
        return None
    if len(str(sic).strip()) < 4:
        return None
    for num, short, name, ranges in table():
        if any(lo <= s <= hi for lo, hi in ranges):
            return num, short, name
    return None


def code(short):
    """The store code of an industry's daily value-weighted return."""
    return PREFIX + re.sub(r"[^A-Za-z0-9]+", "_", short.strip()).strip("_").upper()


def _index(rows):
    """Daily percent returns -> an index level, so moves.one_scaled reads a return as a change."""
    lvl, out = 100.0, []
    for d, r in rows:
        if r is None or not math.isfinite(r) or r <= -100:
            continue
        lvl *= 1 + r / 100.0
        out.append((d, lvl))
    return out


def day(d, read=None, today=None):
    """The 49 industries on day `d`, read as known now: each one's return, its move over its usual day (z) and whether
    it was beyond chance among the 49 (own FDR control). {"day", "through", "industries": {short: {...}}, "basis"}, or
    a note when the library does not reach `d` yet."""
    if read is None:
        from . import read
    d = moves._date(d)
    today = today or _dt.date.today()
    empty = {"day": d.isoformat(), "industries": {}, "basis": BASIS}
    try:
        cat = {c["series_id"]: c for c in read.catalog(source="french", limit=100000)
               if str(c.get("source_code") or "").startswith(PREFIX)}
    except read.StoreNotReady:
        return dict(empty, through=None, note="the store holds no series yet")
    if not cat:
        return dict(empty, through=None, note="Kaiju does not hold the Fama-French daily industries")
    through = max((c.get("last_ref_date") for c in cat.values() if c.get("last_ref_date")), default=None)
    if through is not None and str(through)[:10] < d.isoformat():
        return dict(empty, through=str(through)[:10],
                    note="the Fama-French daily industries reach %s; this day is not published yet" % str(through)[:10])
    span = int((today - d).days * 252 / 365) + moves.INDUSTRY_LOOKBACK_P + moves.LOOKBACK + 60
    panel = read.panel_as_of(sorted(cat), today, max_points=max(span, 600))
    by_code = {str(c["source_code"]): sid for sid, c in cat.items()}
    out = []
    for num, short, name, _r in table():
        sid = by_code.get(code(short))
        v = panel.get(sid) if sid is not None else None
        if not v:
            continue
        rows = sorted((x, float(y)) for x, y in v.items() if x <= d and y is not None)
        if not rows or rows[-1][0] != d:
            continue
        m = moves.one_scaled(_index(rows), d, False)
        if m:
            out.append({"series_id": sid, "number": num, "short": short, "name": name, "return": rows[-1][1],
                        "z": m["z"], "p": m["p"], "largest_in": m["largest_in"], "days": m["days"]})
    if not out:
        return dict(empty, through=str(through)[:10] if through else None,
                    note="no Fama-French industry return for this day (a market holiday, or too little history)")
    for r, q in zip(out, moves._bh([r["p"] for r in out])):
        r["q"], r["significant"] = q, bool(q <= moves.Q)
    sig = sum(r["significant"] for r in out)
    note = ("%d of %d industries moved more than chance allows" % (sig, len(out)) if sig else
            "no industry moved more than chance allows; these are the largest moves")
    return {"day": d.isoformat(), "through": str(through)[:10] if through else None, "basis": BASIS, "note": note,
            "significant": sig, "looked_at": len(out), "industries": {r["short"]: r for r in out}}
