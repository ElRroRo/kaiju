"""BIS central bankers' speeches for the concept map (cb-text batch,). Tier B.

**Terms (tier B).** https://www.bis.org/terms_conditions.htm, verified 2026-11-04:
"Users may download, display, print out, photocopy or redistribute any BIS
Material for non-commercial purposes." and, on the download page
(https://www.bis.org/speeches/central-bank/download): "Use of the content is
allowed for noncommercial purposes, and in line with the BIS terms and
conditions." Kaiju sells no data; a user's own use is theirs to judge (Setup
names the terms).

**History.** The BIS publishes a full-text extract of the speeches it
republishes "since 1996", as one zip per year (+ one 123 MB zip of all):
`https://www.bis.org/pages/download-central-bankers-speeches/speeches-<YYYY>.zip`,
each holding `speeches_<YYYY>.csv` with columns url, title, description, date,
text, author. The list says it carries no guarantee of completeness. Measured
2026-11-04: 1996 has 10 speeches, 2001 313, 2008 872, 2020 711, 2022 761, 2026
(to 22 June) 360. The server cuts large downloads short, so `download()`
resumes with Range requests and checks the zip before use.

**Time.** The `date` column is the speech date, which is not when the BIS
posted it: the BIS review code in the URL (`r090623c`) is `r` + the posting
date as yymmdd (1996-1999 -> 19yy, otherwise 20yy), and the speech can be
weeks or months older. The code can also be one day EARLIER than the page
(checked 2026-11-04 on 24 redirects: 23 equal, `r220607a` -> posted 2022-06-08).
So `published_at` = END of the day AFTER the later of (speech date, review-code
date), Basel time: late by up to two days, never early. The daily job reads
the exact `article:published_time` from the speech page instead.

**What is kept.** Title, description (who spoke, where), author and link; NOT
the text: every speech has a stable bis.org address and the full text of the
bulk file is 100+ MB, so the owner's rule (do not copy what a live query returns
unchanged) applies. `chars` and the SHA-256 of the text are kept to detect a
change. Set `KEEP_TEXT = True` to cache text gzipped in `text/cache/bis_speeches/`.

**Document ids.** Bulk rows: `bis:<review code>` (`bis:r090623c`). Daily
rows: `bis:<slug of /speeches/ URL>`. The BIS has moved every old `/review/`
page to a `/speeches/<yyyymmdd>-<slug>` address, so the two namespaces can hold
the same speech twice; run `history()` only up to the bulk file's own last date
and let the daily job take over after it.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import hashlib
import html as _html
import io
import re
import zipfile

from . import cbcommon as cb

SOURCE = "bis_speeches"
BASE = "https://www.bis.org"
LISTING = BASE + "/speeches/central-bank"
ZIP_URL = BASE + "/pages/download-central-bankers-speeches/speeches-%d.zip"
COLUMNS = ["url", "title", "description", "date", "text", "author"]
KEEP_TEXT = False
FIRST_YEAR = 1996

# Full names only (no "the Fed"): a speech is attributed to an institution only when
# its description names it in full.
INSTITUTIONS = [
    ("European Central Bank", "inst:ecb"), ("Bank of England", "inst:boe"), ("Bank of Japan", "inst:boj"),
    ("Reserve Bank of Australia", "inst:rba"), ("Bank of Canada", "inst:boc"),
    ("Federal Reserve", "inst:us-fed"), ("People's Bank of China", "inst:pboc"),
    ("Central Bank of the Republic of Turkey", "inst:tcmb"),
]


def institution_in(text):
    for name, eid in INSTITUTIONS:
        if name in (text or ""):
            return eid, name
    return None, None


def review_code(url):
    m = re.search(r"/review/(r\d{6}[a-z]*)\.", url or "")
    return m.group(1) if m else None


def code_date(code):
    m = re.match(r"r(\d{2})(\d{2})(\d{2})", code or "")
    if not m:
        return None
    yy = int(m.group(1))
    try:
        return _dt.date((1900 if yy >= 90 else 2000) + yy, int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_csv(text):
    """One year's CSV text -> list of dicts. Raises on a changed layout or no rows."""
    if text.startswith("﻿"):
        text = text[1:]
    csv.field_size_limit(10 ** 9)
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if not rows or rows[0] != COLUMNS:
        raise ValueError("BIS speeches file: unexpected header %r" % (rows[0][:7] if rows else None))
    out = []
    for n, r in enumerate(rows[1:], 2):
        if not r:
            continue
        if len(r) != 6:
            raise ValueError("BIS speeches file: line %d has %d fields, expected 6" % (n, len(r)))
        try:
            d = _dt.date.fromisoformat(r[3][:10])
        except ValueError:
            raise ValueError("BIS speeches file: line %d has date %r" % (n, r[3]))
        out.append({"url": r[0].strip().replace("http://", "https://"), "title": r[1].strip(),
                    "description": r[2].strip(), "date": d, "text": r[4], "author": r[5].strip()})
    if not out:
        raise ValueError("BIS speeches file has a header and no speeches")
    return out


def parse_zip(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    names = [n for n in z.namelist() if n.endswith(".csv")]
    if len(names) != 1:
        raise ValueError("BIS zip: expected one CSV, found %r" % z.namelist())
    return parse_csv(z.read(names[0]).decode("utf-8"))


def published_at(s):
    code = review_code(s["url"])
    posted = code_date(code)
    day = max(s["date"], posted) if posted else s["date"]
    return cb.end_of_day(day + _dt.timedelta(days=1), cb.BASEL), ("review_code+1d" if posted else "speech_date+1d")


def doc_id(s):
    code = review_code(s["url"])
    if code:
        return "bis:" + code
    return "bis:" + hashlib.sha1(s["url"].encode()).hexdigest()[:12]


def rows_for(speeches, recorded_at=None):
    docs, mentions = [], []
    for s in speeches:
        when, basis = published_at(s)
        text = s["text"] or ""
        eid, ename = institution_in(s["description"])
        d = cb.doc_row(SOURCE, doc_id(s), "speech", s["url"], s["title"] or "(untitled)", when, eid,
                       text if KEEP_TEXT else None, keep_text=KEEP_TEXT, recorded_at=recorded_at,
                       meta={"speech_date": s["date"].isoformat(), "author": s["author"],
                             "description": s["description"], "time_basis": basis})
        d["chars"] = len(text)
        d["content_hash"] = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None
        docs.append(d)
        who = s["author"] or "central banker"
        m = cb.mention_row(d, eid, ename or s["author"], "BIS-published speech by %s: %s" % (who, s["title"]),
                           "central_bank_speech", "rule:bis-speech", evidence=s["description"] or s["title"],
                           happened_on=s["date"].isoformat())
        m["entity_type"] = "central_bank" if eid else "person"
        mentions.append(m)
    return docs, mentions


def ingest(speeches):
    docs, mentions = rows_for(speeches)
    return cb.store(docs, mentions)


def history(start, end, known=(), fetch=None):
    """Store speeches the BIS posted in [start, end] (by `published_at`, UTC day).
    `fetch(year)` returns that year's zip bytes. Reads year-1 as well: a January
    posting can sit in the previous year's file. Returns counts."""
    fetch = fetch or download_year
    todo, seen, in_range, errors = [], set(), 0, []
    for year in range(max(start.year - 1, FIRST_YEAR), end.year + 1):
        try:
            speeches = parse_zip(fetch(year))
        except Exception as exc:
            errors.append("%d: %s" % (year, str(exc)[:120]))
            continue
        for s in speeches:
            when, _ = published_at(s)
            day = when.date()
            if not (start <= day <= end):
                continue
            in_range += 1
            i = doc_id(s)
            if i in known or i in seen:
                continue
            seen.add(i)
            todo.append(s)
    n = ingest(todo) if todo else 0
    return {"in_range": in_range, "new": n, "errors": len(errors), "first_errors": errors[:5]}


# ---- daily: the listing page and each new speech's page ------------------------------

def parse_listing(html):
    """The central-bank speeches listing page -> [{url, title, description, date, author}]."""
    out = []
    parts = re.split(r'<a href="(/speeches/\d{8}-[^"]+)" class="card-link">', html)
    for i in range(1, len(parts), 2):
        url, body = parts[i], parts[i + 1]
        body = body.split("</a>", 1)[0]
        title = re.search(r'card-heading">(.*?)</h5>', body, re.S)
        desc = re.search(r'card-description">(.*?)</div>', body, re.S)
        date = re.search(r'card-date[^>]*>(\d{1,2} [A-Z][a-z]+ \d{4})<', body)
        author = re.search(r'card-author__link"[^>]*>(.*?)</a>', body, re.S)
        if not (title and date):
            raise ValueError("BIS listing: card for %s lacks a title or date" % url)
        out.append({"url": BASE + url, "title": _html.unescape(title.group(1).strip()),
                    "description": _html.unescape(re.sub(r"<[^>]+>", "", desc.group(1)).strip()) if desc else "",
                    "date": cb.parse_date(date.group(1)),
                    "author": _html.unescape(author.group(1).strip()) if author else ""})
    if not out:
        raise ValueError("BIS listing page has no speech cards (layout changed or blocked)")
    return out


def page_time(html):
    """A speech page -> its exact publication time (UTC), from article:published_time."""
    m = re.search(r'property="article:published_time" content="([^"]+)"', html)
    if not m:
        raise ValueError("BIS speech page has no article:published_time")
    return _dt.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S%z").astimezone(_dt.timezone.utc)


def daily_rows(card, html, recorded_at=None):
    when = page_time(html)
    eid, ename = institution_in(card["description"])
    slug = card["url"].rsplit("/", 1)[-1]
    d = cb.doc_row(SOURCE, "bis:" + slug, "speech", card["url"], card["title"], when, eid, None, keep_text=False,
                   recorded_at=recorded_at,
                   meta={"speech_date": None, "author": card["author"], "description": card["description"],
                         "time_basis": "page_published_time", "listing_date": card["date"].isoformat()})
    m = cb.mention_row(d, eid, ename or card["author"],
                       "BIS-published speech by %s: %s" % (card["author"] or "central banker", card["title"]),
                       "central_bank_speech", "rule:bis-speech", evidence=card["description"] or card["title"],
                       happened_on=card["date"].isoformat())
    m["entity_type"] = "central_bank" if eid else "person"
    return d, m


def job_bis_speeches(day, known, fetch=None, pages=2):
    """Capture-job shape: (status, info). Reads the first `pages` listing pages and each unseen speech page."""
    fetch = fetch or fetch_text
    cards = []
    for p in range(pages):
        cards += parse_listing(fetch(LISTING + ("?page=%d" % p if p else "")))
    docs, mentions, errors = [], [], []
    for c in cards:
        if "bis:" + c["url"].rsplit("/", 1)[-1] in known or c["date"] > day:
            continue
        try:
            d, m = daily_rows(c, fetch(c["url"]))
        except Exception as exc:
            errors.append("%s: %s" % (c["url"], str(exc)[:120]))
            continue
        docs.append(d)
        mentions.append(m)
    if docs:
        cb.store(docs, mentions)
    return ("ok" if not errors else "partial"), {"listed": len(cards), "new": len(docs), "errors": len(errors),
                                                   "first_errors": errors[:5]}


# ---- network (isolated; not used by the tests) -----------------------------------------

def fetch_text(url):
    from .. import net
    body, _ = net.get(url)
    return body.decode("utf-8", "replace")


def download(url, tries=8, timeout=120):
    """Download with Range resumption: the BIS server cuts large files short."""
    import urllib.request
    from .. import net
    host = url.split("/")[2]
    buf, total = b"", None
    for _ in range(tries):
        net._throttle(host)
        hdrs = {"User-Agent": net.UA}
        if buf:
            hdrs["Range"] = "bytes=%d-" % len(buf)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=timeout) as r:
                if r.status == 200:
                    buf = b""
                if total is None:
                    total = int(r.headers.get("Content-Length") or 0) or None
                try:
                    buf += r.read()
                except Exception as exc:       # IncompleteRead: keep what arrived and resume
                    buf += getattr(exc, "partial", b"")
        except Exception:
            continue
        if total is None or len(buf) >= total:
            return buf
    raise net.NetError("incomplete download of %s: %d of %s bytes" % (url, len(buf), total), url=url)


def download_year(year):
    return download(ZIP_URL % year)
