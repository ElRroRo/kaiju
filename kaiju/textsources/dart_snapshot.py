"""Korea: DART disclosure list from dartlab's public snapshot, no key ( leftover, lead (b)).

`huggingface.co/datasets/eddmpython/dartlab-data` (github.com/eddmpython/dartlab) republishes the daily list of
every DART filing by a listed company as one parquet per day, `dart/allFilings/YYYYMMDD.parquet`. Measured
2026-11-05: 2,897 daily files from 2015-01-02 to 2026-11-05 (the day the check ran), the newest holding 482
filings for 2026-11-05; columns `stock_code, corp_name, rcept_dt, report_nm, rcept_no, flr_nm`. The card says
"GitHub Actions refreshes it every day" and the licence is CC BY 4.0 ("use freely and redistribute, only keep
the source (dartlab)"); the card names DART (dart.fss.or.kr) as the origin and the data is the public
disclosure list. Attribution is carried in each document's `meta.via`.

**Same documents as the keyed `dart` source.** Rows go through `dart.rows_for`, so the id is `dart:<rcept_no>`
and the source is `dart`: the keyless route and the Open DART key route fill one store without duplicates (the
runners skip ids already held). The snapshot has no `corp_code`, `corp_cls` or `rm`; those stay empty. It
covers listed companies only (every row has a `stock_code`), a narrower set than Open DART's full list.

**Time.** `rcept_dt` is a date (Korea time): the END of that day in Seoul, converted to UTC, as in `dart`.
**Honest limit:** a third party's mirror, refreshed by their schedule. A day's file can appear late and a
missing file is not proof of no filings, so a 404 is reported as "no file", never as an empty success.

Pure ASCII by project convention.
"""

import datetime as _dt

from . import dart

BASE = "https://huggingface.co/datasets/eddmpython/dartlab-data/resolve/main/dart/allFilings/%s.parquet"
VIA = "dartlab snapshot (CC BY 4.0), huggingface.co/datasets/eddmpython/dartlab-data"
COLUMNS = ("stock_code", "corp_name", "rcept_dt", "report_nm", "rcept_no", "flr_nm")


def parse_parquet(raw):
    """Bytes of one daily parquet -> list of row dicts. Raises if the columns changed."""
    import duckdb
    import tempfile
    import os
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "day.parquet")
        with open(p, "wb") as f:
            f.write(raw)
        con = duckdb.connect()
        cols = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [p]).fetchall()]
        missing = [c for c in COLUMNS if c not in cols]
        if missing:
            raise ValueError("dartlab daily file lost columns %s (has %s)" % (missing, cols))
        cur = con.execute("SELECT %s FROM read_parquet(?)" % ", ".join(COLUMNS), [p])
        return [dict(zip(COLUMNS, [None if v is None else str(v).strip() for v in r])) for r in cur.fetchall()]


def check_rows(rows, day=None):
    for r in rows:
        if not r.get("rcept_no") or not r.get("rcept_dt"):
            raise ValueError("dartlab row without rcept_no / rcept_dt: %r" % (sorted(r)[:6],))
        if day is not None and r["rcept_dt"] != day.strftime("%Y%m%d"):
            raise ValueError("dartlab file for %s holds a row dated %s" % (day, r["rcept_dt"]))
    return rows


def fetch_day(day):
    """Rows of one day's file, or None when the file does not exist (404). Network errors raise."""
    from .. import net
    try:
        raw, _ = net.get(BASE % day.strftime("%Y%m%d"), timeout=180)
    except net.NetError as e:
        if e.status == 404:
            return None
        raise
    return check_rows(parse_parquet(raw), day)


def ingest(rows, index=None):
    from .. import textstore
    docs, mentions = dart.rows_for(rows, index=index)
    for d in docs:
        d["meta"]["via"] = VIA
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


def history(start, end, known=(), fetch=None, index=None):
    """Fill [start, end] day by day from the snapshot. Weekends have no file by design; a missing weekday file
    is listed in `no_file` (not an error: DART holidays have no filings either)."""
    fetch = fetch or fetch_day
    known, new, seen, errors, no_file = set(known), 0, 0, [], []
    d = start
    while d <= end:
        if d.weekday() < 5:
            try:
                rows = fetch(d)
            except Exception as e:
                errors.append("%s: %s" % (d, str(e)[:120]))
                rows = None
            else:
                if rows is None:
                    no_file.append(d.isoformat())
                else:
                    seen += len(rows)
                    keep = [r for r in rows if "dart:" + r["rcept_no"] not in known]
                    if keep:
                        new += ingest(keep, index=index)
                        known.update("dart:" + r["rcept_no"] for r in keep)
        d += _dt.timedelta(days=1)
    return {"new": new, "seen": seen, "errors": errors, "no_file": no_file}


def job_dart_snapshot(day, known, fetch=None, index=None):
    """The day's list (and yesterday's, in case the mirror published late). Late days are picked up by the
    next run because stored ids are skipped."""
    if index is None:
        from .. import spine
        index = spine.load_index()
    res = history(day - _dt.timedelta(days=1), day, known=known, fetch=fetch, index=index)
    status = "ok" if not res["errors"] else "partial"
    return status, {"new": res["new"], "seen": res["seen"], "errors": len(res["errors"]),
                    "no_file": len(res["no_file"])}
