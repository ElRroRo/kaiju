"""The text of stored documents, fetched only when a question needs it (snapshot plan 4.3).

The store keeps an 8-K's company, time and item codes, not its words. The words come from, in order:

1. the text cache and the nightly capture's queue, which hold the newest filings;
2. quarter files (one per quarter by filing date) in `<data>/filing_text/8k/`. Where they come from is a setting:
   `filing_text_remote` (or KAIJU_FILING_TEXT_REMOTE), an rclone remote:path holding `<quarter>.parquet` files.
   With it set, a missing quarter is downloaded once and kept, within a size budget that holds them all (the least
   recently used file goes first; it can be fetched again). With it unset, nothing is downloaded;
3. a filing in neither is fetched from EDGAR, at most `edgar_limit` a call.

`texts()` says which documents it could not read: a missing text is reported, never an empty one. Text is only
used to describe filings already chosen by date and code, so it adds nothing a rewind should not see.
Pure ASCII by project convention.
"""
import datetime as _dt
import glob
import gzip
import os
import re
import subprocess
import threading

from . import textstore


def remote():
    """The rclone remote:path that holds the quarter files, or None (then quarters are only read from disk)."""
    from . import settings
    return settings.path_setting("filing_text_remote", "KAIJU_FILING_TEXT_REMOTE")


# Every quarter since 2001 is 17 GiB (104 files on 3 December 2026) and grows by about 0.7 GiB a year. At 6 GiB a
# question in a quarter not on disk waited 60 to 75 s for its download (alpha 1, D3), and the budget threw quarters
# out again; so all of them are kept, and `tools/prefetch_8k_text.sh` fetches the missing ones once.
BUDGET_BYTES = 24 * 2**30
FETCH_TIMEOUT = 900
MAX_CHARS = 60_000          # the opening of a filing; what a reader of the answer page is shown comes from here


def _base():
    return os.path.join(os.environ.get("KAIJU_DATA") or os.path.expanduser("~/kaiju-data"), "filing_text", "8k")


def quarter_of(day):
    return "%dQ%d" % (day.year, (day.month - 1) // 3 + 1)


def _trim(keep):
    """Drop least recently used quarter files until the folder fits the budget; never the one just used."""
    files = [(os.path.getmtime(p), os.path.getsize(p), p) for p in glob.glob(os.path.join(_base(), "*.parquet"))]
    total = sum(s for _, s, _ in files)
    for _, size, p in sorted(files):
        if total <= BUDGET_BYTES:
            break
        if p != keep:
            try:
                os.remove(p)
            except OSError:         # open in another reader (Windows refuses to delete an open file): next time
                continue
            total -= size


def quarter_file(q, fetch=True):
    """Local path of one quarter's 8-K text, downloaded from `remote()` when needed; None when it cannot be had."""
    path = os.path.join(_base(), q + ".parquet")
    if os.path.exists(path):
        os.utime(path)
        return path
    src = remote()
    if not fetch or not src:
        return None
    os.makedirs(_base(), exist_ok=True)
    tmp = "%s.%d.%d.part" % (path, os.getpid(), threading.get_ident())     # its own: two readers may want the same quarter at once
    try:
        r = subprocess.run(["rclone", "copyto", "%s/%s.parquet" % (src, q), tmp], capture_output=True, text=True,
                           timeout=FETCH_TIMEOUT)
        if r.returncode or not os.path.exists(tmp):
            return None
        try:
            os.replace(tmp, path)
        except OSError:
            # Windows will not replace a file another reader has open: that reader's copy is the same quarter
            if not os.path.exists(path):
                raise
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    _trim(path)
    return path


_ITEM = re.compile(r"\bItem\s+(?:\d\.\d\d|\d{1,2})\b", re.I)
_COVER = re.compile(r"securities\s+and\s+exchange\s+commission|form\s+8-k\b|current\s+report", re.I)
_COVER_END = re.compile(r"13e-4\s*\(c\)\)?|emerging growth company[^\n]*|section 13\(a\) of the exchange act[^\n]*|"
                        r"registered pursuant to section 12\(b\)[^\n]*", re.I)
COVER_ROOM = 6000           # read this much more than asked, so a stripped cover does not shorten the text
COVER_GAP = 800             # the first Item follows the cover's last check box this closely, or what lies between is kept


def uncover(t):
    """An 8-K whose cover page is still in the stored text (about one in six of 2023Q1: the collector's check missed the
    SEC's name when a line break fell inside it) loses the part of its first section before the first Item, when that
    part reads as a cover. Anything else is returned as it is."""
    if not t:
        return t
    start = t.find("\n") + 1 if t.startswith("=== ") else 0
    nxt = t.find("\n=== ", start)
    first = t[start:nxt if nxt >= 0 else len(t)]
    m = _ITEM.search(first)
    if not m or not m.start() or not _COVER.search(first[:m.start()]):
        return t
    ends = list(_COVER_END.finditer(first, 0, m.start()))
    if ends:                                         # cut at the Item only when nothing but the cover comes before it
        cut = m.start() if m.start() - ends[-1].end() <= COVER_GAP else ends[-1].end()
    elif m.start() <= 4000:
        cut = m.start()
    else:
        return t
    return t[:start] + first[cut:].lstrip() + (t[nxt:] if nxt >= 0 else "")


def _from_parquet(path, accessions, max_chars=MAX_CHARS):
    import duckdb
    con = duckdb.connect()
    con.execute("SET memory_limit='2GB'")
    rows = con.execute("SELECT accession, left(text, %d) FROM read_parquet(?) WHERE status = 'ok' AND accession IN "
                       "(SELECT unnest(?::VARCHAR[])) AND text IS NOT NULL" % int(max_chars), [path, sorted(accessions)]).fetchall()
    con.close()
    return dict(rows)


def _from_cache(accession, max_chars=MAX_CHARS):
    from .textsources import edgar
    p = edgar._cache_path(accession)
    if not os.path.exists(p):
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return f.read(int(max_chars))


def _from_edgar(row, max_chars=MAX_CHARS):
    from .textsources import edgar
    path = "edgar/data/%s/%s.txt" % (int(row["cik"]), row["accession"])
    sub = edgar.parse_submission(edgar.fetch_submission(path))
    return edgar.filing_text(sub)[:int(max_chars)]


def texts(filings, edgar_limit=60, fetch=True, from_edgar=None, max_chars=MAX_CHARS):
    """`filings`: rows with doc_id, cik and ny_day (a date). Returns ({doc_id: text}, {doc_id: reason not read}).
    Only 8-Ks have filing text here; any other document is reported as not a filing."""
    out, missing, by_q = {}, {}, {}
    for r in filings:
        doc = r["doc_id"]
        if not doc.startswith("sec:"):
            missing[doc] = "not an SEC filing"
            continue
        acc = doc[4:]
        t = _from_cache(acc, max_chars=max_chars + COVER_ROOM)
        if t is not None:
            out[doc] = uncover(t)[:max_chars]
            continue
        day = r["ny_day"] if isinstance(r["ny_day"], _dt.date) else _dt.date.fromisoformat(str(r["ny_day"])[:10])
        by_q.setdefault(quarter_of(day), {})[acc] = dict(r, accession=acc, day=day)
    left = {}
    for q, want in sorted(by_q.items()):
        path = quarter_file(q, fetch=fetch)
        got = _from_parquet(path, want, max_chars=max_chars + COVER_ROOM) if path else {}
        for acc, row in want.items():
            if acc in got:
                out["sec:" + acc] = uncover(got[acc])[:max_chars]
            else:
                left[acc] = row
    # The Drive files go by filing date, the store by publication day: a filing accepted on the evening of a
    # quarter's last day sits in the file before.
    for acc, row in list(left.items()):
        first = _dt.date(row["day"].year, 3 * ((row["day"].month - 1) // 3) + 1, 1)
        if (row["day"] - first).days <= 5:
            path = quarter_file(quarter_of(first - _dt.timedelta(days=1)), fetch=fetch)
            got = _from_parquet(path, [acc], max_chars=max_chars + COVER_ROOM) if path else {}
            if acc in got:
                out["sec:" + acc] = uncover(got[acc])[:max_chars]
                del left[acc]
    n = 0
    for acc, row in sorted(left.items()):
        doc = "sec:" + acc
        if not fetch or n >= edgar_limit:
            missing[doc] = "not in the local files" if not fetch else "over this call's EDGAR limit"
            continue
        n += 1
        try:
            out[doc] = from_edgar(row) if from_edgar else _from_edgar(row, max_chars=max_chars)
        except Exception as e:
            missing[doc] = "EDGAR: %s" % str(e)[:120]
    return out, missing
