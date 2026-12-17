"""What text is stored, per US source, computed from the store.

Nothing here is written by hand except `CHECKED`: which source was compared with its publisher's own list, when, and over
which years. First and last day, documents and gap months come from the documents themselves, so the table cannot drift.
A month with no document is a gap only for a source that normally publishes every month (`DENSE`); a source that speaks
rarely (a bank failure, a tariff revision) has empty months that are facts. Pure ASCII.
"""
import datetime as _dt
import glob
import json
import os

from . import scope, textstore

NAMES = {"sec_8k": "SEC 8-K", "sec_periodic": "SEC 10-K and 10-Q", "federal_register": "Federal Register", "govinfo": "GovInfo",
         "doj_press": "Justice Department releases", "openfda": "FDA recalls", "clinicaltrials": "Clinical trials", "treasury_press": "Treasury releases",
         "fed_press": "Federal Reserve releases", "fda_press": "FDA releases", "congress": "Congress bills", "courtlistener": "Court cases",
         "fdic_press": "FDIC releases", "fed_text": "FOMC texts", "fdic_failures": "FDIC bank failures", "usgs_quakes": "Earthquakes",
         "yahoo_actions": "Company actions (dividends, splits)", "usitc_hts": "Tariff schedule", "regulations": "Regulations.gov",
         "bis_speeches": "Fed speeches (BIS list)"}
DENSE = ("sec_8k", "sec_periodic", "federal_register", "govinfo", "doj_press", "openfda", "clinicaltrials", "treasury_press", "fed_press", "fda_press",
         "congress", "courtlistener", "fdic_press", "usgs_quakes")
FIRST_DAY = _dt.date(2001, 1, 1)
CHECKED = {
    "sec_8k": "against the SEC's own index, 2004-08-23 to 2026: 4 filings missing of 1,770,237",
    "federal_register": "8 sampled quarters: 6 exact, two short by 3 and 1 documents",
    "doj_press": "2009 to 2026, no failed day",
    "fda_press": "FDA's yearly lists 2004 to 2017 (first 50 each): 680 of 700 stored, the other 20 explained; 2018 to 2022 not checked",
}
PATH = "coverage.json"


def _months(a, b):
    y, k = int(a[:4]), int(a[5:7])
    out = []
    while "%04d-%02d" % (y, k) <= b:
        out.append("%04d-%02d" % (y, k))
        k += 1
        if k > 12:
            y, k = y + 1, 1
    return out


def _ranges(months):
    """["2001-02 to 2001-04", "2009-07"] from sorted months."""
    out, start, prev = [], None, None
    for m in months:
        if prev is not None and _months(prev, m)[:2] == [prev, m]:
            prev = m
            continue
        if start:
            out.append(start if start == prev else "%s to %s" % (start, prev))
        start = prev = m
    if start:
        out.append(start if start == prev else "%s to %s" % (start, prev))
    return out


def _stamp(root):
    d = os.path.join(root, "documents")
    return [os.stat(d).st_mtime_ns if os.path.isdir(d) else 0, len(glob.glob(os.path.join(d, "*.parquet")))]


def build():
    """The table, from the documents as stored now."""
    root = textstore.root()
    con = textstore.connect()                   # the read lock before the parts are listed
    fs = glob.glob(os.path.join(root, "documents", "**", "*.parquet"), recursive=True)
    out = []
    if not fs:
        textstore.done(con)
        return out
    try:
        con.execute("SET memory_limit='2GB'")
        con.execute("SET TimeZone='America/New_York'")
        # one row a document: the newest version's date, so a corrected date does not count it twice
        rows = con.execute("SELECT source, strftime(pub, '%%Y-%%m'), count(*), min(pub)::DATE, max(pub)::DATE FROM "
                           "(SELECT doc_id, any_value(source) AS source, max_by(published_at, recorded_at) AS pub, max_by(entity_ids, recorded_at) AS entity_ids "
                           "FROM read_parquet(?, union_by_name=true) GROUP BY doc_id) WHERE %s GROUP BY 1, 2" % scope.document_sql(), [fs]).fetchall()
    finally:
        textstore.done(con)
    by = {}
    for s, m, n, lo, hi in rows:
        e = by.setdefault(s, {"months": {}, "lo": lo, "hi": hi})
        e["months"][m] = n
        e["lo"], e["hi"] = min(e["lo"], lo), max(e["hi"], hi)
    for s, e in by.items():
        have = sorted(e["months"])
        gaps = [m for m in _months(have[0], have[-1]) if m not in e["months"]] if s in DENSE else []
        out.append({"source": s, "name": NAMES.get(s, s), "documents": sum(e["months"].values()), "first": e["lo"].isoformat(), "last": e["hi"].isoformat(),
                    "gaps": _ranges(gaps), "gap_months": len(gaps), "checked": CHECKED.get(s), "dense": s in DENSE,
                    "no_text": s == "sec_8k"})
    out.sort(key=lambda r: (-r["documents"], r["source"]))
    return out


def table():
    """`build()`, remembered while the documents are unchanged."""
    root = textstore.root()
    path = os.path.join(os.path.dirname(root), PATH)
    st = _stamp(root)
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("stamp") == st and d.get("scope") == scope.text_scope():
            return d["rows"]
    except (OSError, ValueError):
        pass
    rows = build()
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"stamp": st, "scope": scope.text_scope(), "rows": rows}, f)
    os.replace(tmp, path)
    return rows


def gaps_on(day, rows=None):
    """[(name, why)] US sources with nothing stored for a date's month, so silence from them is not evidence."""
    day = day if isinstance(day, _dt.date) else _dt.date.fromisoformat(str(day)[:10])
    month = day.strftime("%Y-%m")
    out = []
    for r in (table() if rows is None else rows):
        if not r["dense"]:
            continue
        lo, hi = _dt.date.fromisoformat(r["first"]), _dt.date.fromisoformat(r["last"])
        if day < lo:
            out.append((r["name"], "stored from %s" % r["first"]))
        elif day > hi + _dt.timedelta(days=45):
            out.append((r["name"], "stored to %s" % r["last"]))
        else:
            for g in r["gaps"]:
                a, _, b = g.partition(" to ")
                if a <= month <= (b or a):
                    out.append((r["name"], "nothing stored in %s" % g))
                    break
    return out


def refuse(day, today=None):
    """Why a date cannot be answered at all, or None."""
    day = day if isinstance(day, _dt.date) else _dt.date.fromisoformat(str(day)[:10])
    today = today or _dt.datetime.now(_dt.timezone.utc).date()
    if day < FIRST_DAY:
        return "Kaiju's US text starts on %s, so it cannot answer for %s." % (FIRST_DAY, day)
    if day > today:
        return "%s has not happened yet." % day
    return None
