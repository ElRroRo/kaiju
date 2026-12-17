"""The academic central-bank speeches dataset (CBS), minus the BIS part (batch tier-b). Tier B.

**What it is.** The CBS Dataset of Campiglio, Deyris, Romelli and Scalisi (2025), "Warning words in a
warming world: Central bank communication and climate change", European Economic Review 178, 105101:
35,487 unique speeches from 131 central banks, January 1986 to December 2023, v1.0 (frozen: nothing
newer exists). Home page https://cbspeeches.com ; the repository README (github.com/DRomelli/cbspeeches)
says the same. The CSV (686 MB, measured 2026-11-05) is a Dropbox file linked from the home page.

**Terms (tier B).** cbspeeches.com, read 2026-11-05: "The dataset is available free of charge for
academic research and personal non-commercial use." and the README: "freely available for academic
research and personal non-commercial use ... For other uses, please contact the authors." There is
no licence file. Kaiju sells no data; a user's own use is theirs to judge (Setup names the terms). The
authors ask for the paper to be cited.

**What is taken (measured on the file, 2026-11-05).** The `Source` column says where each row came
from: `BIS` 18,045 (the BIS list, which `bis_speeches` already holds: NOT taken), `CB websites` 15,435
and `Archives` 2,007. Of those 17,442 non-BIS rows this module drops the banks that have their own full
text source (ECB: `ecb_speeches`; Bank of England: `boe_text`; Bank of Canada: `boc_text`) and keeps
the rest: 15,920 rows (15,918 distinct ids: two repeated rows) from 131 banks, 1986-01-06 to 2023-12-29, the Fed
Board and the twelve Reserve Banks among them (the Fed's own text source reads only the recent speeches feed).

**Time.** The file gives a speech DATE only, no posting time, and the scrape was made in 2023-24, so
when a page first appeared is unknown. A speech is public when it is delivered, so `published_at` is
the END of the day after the speech date, in UTC: later than the end of the speech date in every time
zone from UTC-12 to UTC+14, so a rewind sees it late, never early. Rows with `Source = Archives` (2,007)
were digitised from paper by the dataset's authors; the speech was public when delivered, but its
digital copy was not, so those rows are marked `meta.source_class = "Archives"` for the reader to
discount; the time rule is the same.

**What is kept.** Title, subtitle, speaker, role, bank, country, link and `chars` + SHA-256 of the
text. The text itself (272 MB for the 17,442 non-BIS rows) is NOT copied where the row has a link (`URL`, or
failing that `PDF`; the owner's rule: do not copy what a live query returns unchanged). The 108 rows
with NO link at all keep their text gzipped in `text/cache/cbs_speeches/`, because the
dataset is then the only copy. `meta.language` says if the text is a Microsoft translation
(`Language` other than English; the original is not stored).

**History and daily.** One CSV, no API: `history(start, end, known, fetch)` reads the CSV (downloaded
once into `text/cache/cbs_speeches/`, resumable) and stores the speeches whose `published_at` falls in
the range. There is NO daily job: the dataset ends 2023-12-31 and will not grow.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import hashlib
import os

from . import bis as _bis
from . import cbcommon as cb

SOURCE = "cbs_speeches"
HOME = "https://cbspeeches.com"
CSV_URL = ("https://www.dropbox.com/scl/fi/n2tsmswnk4ymm3zz0wteg/CBS_dataset_v1.0.csv"
           "?rlkey=sdxk6b9xpid0xe7w7s4nm6s87&dl=1")
COLUMNS = ["URL", "PDF", "Title", "Subtitle", "Date", "Authorname", "Role", "Gender", "CentralBank", "Country",
           "text", "text_original", "Filename", "Language", "Source"]
SOURCES_TAKEN = ("CB websites", "Archives")          # "BIS" rows are bis_speeches' business
# Banks whose speeches Kaiju already holds in full from the bank's own site.
HELD_ELSEWHERE = ("European Central Bank", "Bank of England", "Bank of Canada")
LAST_DATE = _dt.date(2023, 12, 31)


def published_at(day):
    """END of the day after the speech date, UTC (later than the end of `day` anywhere on Earth)."""
    nxt = day + _dt.timedelta(days=1)
    return _dt.datetime(nxt.year, nxt.month, nxt.day, 23, 59, 59, tzinfo=_dt.timezone.utc)


def check_header(header):
    if list(header) != COLUMNS:
        raise ValueError("CBS file: unexpected header %r" % (list(header)[:16],))


def iter_rows(lines):
    """An iterable of CSV text lines -> dicts of the speeches Kaiju takes. Raises on a changed layout.

    Rows from the BIS source and from banks held elsewhere are skipped. A row with an unreadable
    date raises (never skipped quietly). Yields nothing only if the file has no rows to take, which
    the caller turns into an error.
    """
    csv.field_size_limit(10 ** 9)
    rd = csv.reader(lines)
    try:
        check_header(next(rd))
    except StopIteration:
        raise ValueError("CBS file is empty")
    for n, r in enumerate(rd, 2):
        if not r:
            continue
        if len(r) != len(COLUMNS):
            raise ValueError("CBS file: line %d has %d fields, expected %d" % (n, len(r), len(COLUMNS)))
        row = dict(zip(COLUMNS, r))
        if row["Source"] not in SOURCES_TAKEN or row["CentralBank"] in HELD_ELSEWHERE:
            continue
        try:
            row["_date"] = _dt.date.fromisoformat(row["Date"][:10])
        except ValueError:
            raise ValueError("CBS file: line %d has date %r" % (n, row["Date"]))
        yield row


def doc_id(row):
    key = "|".join((row["CentralBank"], row["Date"][:10], row["Title"], row["Authorname"], row["URL"]))
    return "cbs:" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:14]


def rows_for(rows, recorded_at=None):
    docs, mentions = [], []
    for s in rows:
        url = s["URL"].strip() or s["PDF"].strip() or None
        text = s["text"] or ""
        keep = url is None and bool(text)
        eid, ename = _bis.institution_in(s["CentralBank"])
        d = cb.doc_row(SOURCE, doc_id(s), "speech", url, s["Title"].strip() or "(untitled)",
                       published_at(s["_date"]), eid, text if keep else None, keep_text=keep,
                       recorded_at=recorded_at, language="en",
                       meta={"speech_date": s["_date"].isoformat(), "author": s["Authorname"], "role": s["Role"],
                             "central_bank": s["CentralBank"], "country": s["Country"],
                             "subtitle": s["Subtitle"], "source_class": s["Source"],
                             "original_language": s["Language"], "time_basis": "speech_date+1d_end_utc"})
        d["chars"] = len(text)
        d["content_hash"] = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None
        docs.append(d)
        who = s["Authorname"] or "central banker"
        m = cb.mention_row(d, eid, ename or s["CentralBank"],
                           "%s speech by %s (%s): %s" % (s["CentralBank"], who, s["Role"] or "role n/a", s["Title"]),
                           "central_bank_speech", "rule:cbs-speech", evidence=s["Subtitle"] or s["Title"],
                           happened_on=s["_date"].isoformat())
        m["entity_type"] = "central_bank"
        mentions.append(m)
    return docs, mentions


def ingest(rows):
    docs, mentions = rows_for(rows)
    return cb.store(docs, mentions)


def history(start, end, known=(), fetch=None):
    """Store speeches whose `published_at` falls in [start, end] (UTC days). `fetch()` returns the path of
    the local CSV (default: `download()`). Returns counts. Raises when the file yields no speech at all."""
    path = (fetch or download)()
    todo, seen, in_range, total = [], set(), 0, 0
    with open(path, newline="", encoding="utf-8") as f:
        for row in iter_rows(f):
            total += 1
            day = published_at(row["_date"]).date()
            if not (start <= day <= end):
                continue
            in_range += 1
            i = doc_id(row)
            if i in known or i in seen:
                continue
            seen.add(i)
            todo.append(row)
    if not total:
        raise ValueError("CBS file has a header and no speeches Kaiju takes (layout changed?)")
    n = ingest(todo) if todo else 0
    return {"in_range": in_range, "new": n, "file_rows_taken": total, "errors": 0, "first_errors": []}


# ---- network (isolated; not used by the tests) -----------------------------------------

def cache_path():
    from .. import textstore
    return os.path.join(textstore.root(), "cache", SOURCE, "CBS_dataset_v1.0.csv")


def download(url=CSV_URL, tries=6, timeout=120):
    """Download the 686 MB CSV to the cache with Range resumption (streamed to disk, never held in memory).
    A file already there with the expected header is reused: the dataset is frozen."""
    import urllib.request
    from .. import net
    path = cache_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path) and os.path.getsize(path) > 10 ** 8:
        return path
    part = path + ".part"
    for _ in range(tries):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        hdrs = {"User-Agent": net.UA}
        if have:
            hdrs["Range"] = "bytes=%d-" % have
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=timeout) as r:
                total = int(r.headers.get("Content-Length") or 0) + (have if r.status == 206 else 0)
                mode = "ab" if r.status == 206 else "wb"
                with open(part, mode) as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
            if not total or os.path.getsize(part) >= total:
                os.replace(part, path)
                return path
        except Exception:
            continue
    raise net.NetError("incomplete download of the CBS dataset (%s)" % path, url=url)
