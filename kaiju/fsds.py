"""SEC's Financial Statement Data Sets, kept locally for the company cohorts.

SEC publishes one zip per quarter (2009q2 onwards) holding every XBRL
financial statement filed in it: `sub.txt` (one row per filing) and `num.txt`
(every number in it). Kaiju keeps all of `sub` and, of `num`, only the rows the
cohort layer reads: the tags in `cohorts.METRICS`, undimensioned (no
`segments`). A quarter is 60-125 MB to download and about 3 MB on disk.

Layout (an existing warehouse in the same layout can stand in, see `cohorts`):

    <data>/fsds/sub/year=YYYY/YYYYqN.parquet
    <data>/fsds/num/year=YYYY/YYYYqN.parquet
    <data>/fsds/_manifest.json      what was fetched, when, and its Last-Modified

SEC answers automated requests only when they name a contact (its fair-access
policy); without `contact` in settings every request gets 403, so the download
refuses to start and says why.

    python -m kaiju.fsds              fetch every quarter not yet held
    python -m kaiju.fsds --since 2015q1
    python -m kaiju.fsds --refresh    also re-fetch quarters SEC has republished
    python -m kaiju.fsds --status
"""
import argparse
import datetime as dt
import io
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
import zipfile

from . import net, settings, store

URL = "https://www.sec.gov/files/dera/data/financial-statement-data-sets/%s.zip"
FIRST = "2009q2"

# The columns `cohorts` and anything after it may read. The same names and types
# as SEC's own tables, so one query serves any copy in this layout.
SUB_COLS = [("adsh", "str"), ("cik", "int"), ("name", "str"), ("sic", "str"),
            ("countryba", "str"), ("stprba", "str"), ("fye", "int"),
            ("form", "str"), ("period", "int"), ("fy", "str"), ("fp", "str"),
            ("filed", "int"), ("accepted", "ts"), ("prevrpt", "int"),
            ("detail", "int"), ("nciks", "int"), ("afs", "str"), ("wksi", "int")]
NUM_COLS = [("adsh", "str"), ("tag", "str"), ("version", "str"),
            ("ddate", "str"), ("qtrs", "int"), ("uom", "str"),
            ("segments", "str"), ("coreg", "str"), ("value", "float")]


def root():
    return os.path.join(store.ROOT, "fsds")


def tags():
    from .cohorts import METRICS
    return sorted({t for m in METRICS.values() for t in m["tags"]})


def quarter_list(since=FIRST, today=None):
    """Every quarter from `since` to the last one that has ended."""
    today = today or dt.date.today()
    y, q = int(since[:4]), int(since[-1])
    last_y, last_q = today.year, (today.month - 1) // 3      # the quarter before this one
    if last_q == 0:
        last_y, last_q = last_y - 1, 4
    out = []
    while (y, q) <= (last_y, last_q):
        out.append("%dq%d" % (y, q))
        y, q = (y + 1, 1) if q == 4 else (y, q + 1)
    return out


def _manifest_path():
    return os.path.join(root(), "_manifest.json")


def manifest():
    try:
        with open(_manifest_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_manifest(m):
    os.makedirs(root(), exist_ok=True)
    tmp = _manifest_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(m, f, indent=1, sort_keys=True)
    os.replace(tmp, _manifest_path())


def held():
    """True when at least one quarter is on disk."""
    return bool(manifest())


def _cast(kind, v):
    if v == "":
        return None
    try:
        if kind == "int":
            return int(float(v))
        if kind == "float":
            return float(v)
        if kind == "ts":
            return dt.datetime.strptime(v[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return v


def _table(rows, cols):
    import pyarrow as pa
    types = {"str": pa.string(), "int": pa.int64(), "float": pa.float64(),
             "ts": pa.timestamp("ns")}
    data = {name: [r[i] for r in rows] for i, (name, _) in enumerate(cols)}
    return pa.table({name: pa.array(data[name], type=types[kind])
                     for name, kind in cols})


def _read(member, cols, keep=None):
    """Rows of one tab-separated member, cast to `cols`; `keep(fields)` filters."""
    out = []
    head = None
    for line in io.TextIOWrapper(member, encoding="utf-8", errors="replace"):
        f = line.rstrip("\r\n").split("\t")
        if head is None:
            head = {name: i for i, name in enumerate(f)}
            missing = [c for c, _ in cols if c not in head]
            if missing:
                raise ValueError("SEC changed the file layout: no %s" % ", ".join(missing))
            idx = [(head[c], k) for c, k in cols]
            continue
        if keep is not None and not keep(f, head):
            continue
        out.append([_cast(k, f[i]) if i < len(f) else None for i, k in idx])
    return out


def convert(zip_path, quarter):
    """One downloaded zip -> the two parquet files. Returns row counts."""
    import pyarrow.parquet as pq
    wanted = set(tags())

    def keep_num(f, h):
        return (len(f) > h["segments"] and f[h["tag"]] in wanted
                and not f[h["segments"]])

    with zipfile.ZipFile(zip_path) as z:
        with z.open("sub.txt") as m:
            sub = _read(m, SUB_COLS)
        with z.open("num.txt") as m:
            num = _read(m, NUM_COLS, keep_num)
    year = quarter[:4]
    for name, rows, cols in (("sub", sub, SUB_COLS), ("num", num, NUM_COLS)):
        d = os.path.join(root(), name, "year=%s" % year)
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, "%s.parquet.tmp" % quarter)
        pq.write_table(_table(rows, cols), tmp)
        os.replace(tmp, os.path.join(d, "%s.parquet" % quarter))
    return len(sub), len(num)


def _request(url, method="GET"):
    return urllib.request.Request(url, method=method,
                                  headers={"User-Agent": net.UA})


def _last_modified(quarter):
    net._throttle("www.sec.gov")
    try:
        with urllib.request.urlopen(_request(URL % quarter, "HEAD"), timeout=60) as r:
            return r.headers.get("Last-Modified")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def fetch(quarter):
    """Download and convert one quarter. Returns its manifest entry, or None
    when SEC has not published it (404)."""
    tmpdir = os.path.join(root(), "_tmp")
    os.makedirs(tmpdir, exist_ok=True)
    zpath = os.path.join(tmpdir, quarter + ".zip")
    net._throttle("www.sec.gov")
    try:
        with urllib.request.urlopen(_request(URL % quarter), timeout=300) as r, \
                open(zpath, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
            lm = r.headers.get("Last-Modified")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    try:
        size = os.path.getsize(zpath)
        n_sub, n_num = convert(zpath, quarter)
    finally:
        try:
            os.remove(zpath)
        except OSError:
            pass
    return {"last_modified": lm, "zip_bytes": size, "sub_rows": n_sub,
            "num_rows": n_num, "tags": tags(),
            "fetched": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


def run(since=FIRST, refresh=False, log=print):
    """Fetch what is missing (and, with `refresh`, what SEC has republished)."""
    if not settings.contact():
        raise RuntimeError("SEC refuses automated requests that do not name a contact "
                           "(403). Set a contact in Kaiju's setup screen, then run this again.")
    m = manifest()
    want = quarter_list(since)
    done = failed = 0
    for q in want:
        if q in m and m[q].get("tags") == tags():
            if not refresh:
                continue
            try:
                lm = _last_modified(q)
            except (urllib.error.URLError, OSError) as e:
                log("%s: could not check (%s); kept" % (q, e))
                continue
            if lm == m[q].get("last_modified"):
                continue
            log("%s: SEC republished it (%s); fetching again" % (q, lm))
        t = time.time()
        try:
            entry = fetch(q)
        except (urllib.error.URLError, OSError, ValueError, zipfile.BadZipFile) as e:
            failed += 1
            log("%s: FAILED %s: %s" % (q, type(e).__name__, str(e)[:160]))
            continue
        if entry is None:
            log("%s: not published yet" % q)
            continue
        m[q] = entry
        _save_manifest(m)
        done += 1
        log("%s: %d filings, %d figures kept, %.0f MB downloaded, %.0f s"
            % (q, entry["sub_rows"], entry["num_rows"], entry["zip_bytes"] / 1e6,
               time.time() - t))
    return {"fetched": done, "failed": failed, "held": len(m)}


def status():
    m = manifest()
    qs = sorted(m)
    return {"held": len(qs), "first": qs[0] if qs else None,
            "last": qs[-1] if qs else None,
            "missing": [q for q in quarter_list() if q not in m],
            "root": root()}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m kaiju.fsds", description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", default=FIRST, help="first quarter, e.g. 2015q1 (default %s)" % FIRST)
    ap.add_argument("--refresh", action="store_true", help="re-fetch quarters SEC has republished")
    ap.add_argument("--status", action="store_true", help="what is held; fetch nothing")
    a = ap.parse_args(argv)
    if a.status:
        print(json.dumps(status(), indent=1))
        return 0
    try:
        r = run(a.since, a.refresh)
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 2
    print("fetched %(fetched)d, failed %(failed)d, held %(held)d" % r)
    return 1 if r["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
