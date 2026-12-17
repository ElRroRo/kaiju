"""ECB speeches for the concept map (cb-text batch,).

The ECB publishes ONE file of every speech since 1997: a pipe-delimited CSV
(`date|speakers|title|subtitle|contents`, UTF-8, CRLF) at
https://www.ecb.europa.eu/press/key/shared/data/all_ECB_speeches.csv, linked from
https://www.ecb.europa.eu/press/key/html/downloads.en.html ("Speeches dataset ...
Download all speeches (CSV file), last update: 01 November 2026"). Measured
2026-11-04: 3,086 speeches, 1997-02-07 to 2026-10-30; 172 have no text.

**What the file does not have.** No URL and no time of day per speech. The
document row therefore links the dataset page, and carries the date, speakers
and title in `meta`. Because the bulk file is replaced monthly and a speech has
no permanent address in it, the text IS the substance and is kept (gzipped in
`text/cache/ecb_speeches/`).

**Time.** The file gives a date only, so `published_at` is the END of that
day, Frankfurt time (23:59:59 Europe/Berlin), converted to UTC: a rewind sees
a speech late, never early. A speech given and posted at 10:00 is therefore
visible about 14 hours later than the public could have read it; that is the
price of not guessing.

**Document id.** `ecb:<sha1(date|speakers|title)[:12]>`; no two rows of the
2026-11-04 file share that key (checked).

**Daily.** `job_ecb_speeches` re-reads the file with a conditional GET
(If-Modified-Since / ETag kept in `text/ecb_speeches_state.json`), so a day on
which the ECB has not replaced the file costs one 304 and no download.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import hashlib
import io
import json
import os

from .. import textstore
from . import cbcommon as cb

SOURCE = "ecb_speeches"
URL = "https://www.ecb.europa.eu/press/key/shared/data/all_ECB_speeches.csv"
PAGE = "https://www.ecb.europa.eu/press/key/html/downloads.en.html"
COLUMNS = ["date", "speakers", "title", "subtitle", "contents"]
ENTITY = "inst:ecb"
FIRST_SPEECH = _dt.date(1997, 2, 7)


def parse(text):
    """The CSV text -> list of dicts. Raises on a changed layout or an empty file."""
    if text.startswith("﻿"):
        text = text[1:]
    csv.field_size_limit(10 ** 9)
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter="|", quoting=csv.QUOTE_NONE))
    if not rows or rows[0] != COLUMNS:
        raise ValueError("ECB speeches file: unexpected header %r" % (rows[0][:6] if rows else None))
    out = []
    for n, r in enumerate(rows[1:], 2):
        if not r:
            continue
        if len(r) != 5:
            raise ValueError("ECB speeches file: line %d has %d fields, expected 5" % (n, len(r)))
        try:
            d = _dt.date.fromisoformat(r[0])
        except ValueError:
            raise ValueError("ECB speeches file: line %d has date %r" % (n, r[0]))
        out.append({"date": d, "speakers": r[1].strip(), "title": r[2].strip(), "subtitle": r[3].strip(),
                    "text": " ".join(r[4].split())})
    if not out:
        raise ValueError("ECB speeches file has a header and no speeches")
    return out


def doc_id(s):
    key = "%s|%s|%s" % (s["date"].isoformat(), s["speakers"], s["title"])
    return "ecb:" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def rows_for(speeches, recorded_at=None):
    """Parsed speeches -> (document rows, mention rows)."""
    docs, mentions = [], []
    for s in speeches:
        when = cb.end_of_day(s["date"], cb.FRANKFURT)
        title = s["title"] or "(untitled)"
        d = cb.doc_row(SOURCE, doc_id(s), "speech", PAGE, title, when, ENTITY, s["text"] or None,
                       keep_text=bool(s["text"]), recorded_at=recorded_at,
                       meta={"date": s["date"].isoformat(), "speakers": s["speakers"], "subtitle": s["subtitle"],
                             "time_basis": "end_of_day_frankfurt", "has_text": bool(s["text"]), "dataset": URL})
        docs.append(d)
        who = s["speakers"] or "ECB"
        mentions.append(cb.mention_row(d, ENTITY, "European Central Bank",
                                       "ECB speech by %s: %s" % (who, title), "central_bank_speech",
                                       "rule:ecb-speech", evidence=s["subtitle"] or title,
                                       happened_on=s["date"].isoformat()))
    return docs, mentions


def ingest(speeches):
    docs, mentions = rows_for(speeches)
    return cb.store(docs, mentions)


def history(start, end, known=(), fetch=None):
    """Store every speech dated in [start, end] that is not already known.
    `fetch()` returns the CSV text. Returns counts. The file starts 1997-02-07."""
    fetch = fetch or fetch_csv
    speeches = parse(fetch())
    inrange = [s for s in speeches if start <= s["date"] <= end]
    todo = [s for s in inrange if doc_id(s) not in known]
    n = ingest(todo) if todo else 0
    return {"in_file": len(speeches), "in_range": len(inrange), "new": n, "errors": 0,
            "first": min((s["date"] for s in inrange), default=None),
            "last": max((s["date"] for s in inrange), default=None)}


# ---- daily ------------------------------------------------------------------------

def _state_path():
    return os.path.join(textstore.root(), "ecb_speeches_state.json")


def _load_state():
    try:
        with open(_state_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def job_ecb_speeches(day, known, fetch=None):
    """Capture-job shape: (status, info). Speeches dated after `day` are left for later."""
    state = _load_state()
    if fetch is None:
        body, meta = fetch_csv_conditional(state.get("etag"), state.get("last_modified"))
        if body is None:
            return "ok", {"new": 0, "not_modified": True}
        text = body
    else:
        text, meta = fetch(), {}
    speeches = [s for s in parse(text) if s["date"] <= day and doc_id(s) not in known]
    n = ingest(speeches) if speeches else 0
    if meta:
        os.makedirs(textstore.root(), exist_ok=True)
        tmp = _state_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"etag": meta.get("etag"), "last_modified": meta.get("last_modified")}, f)
        os.replace(tmp, _state_path())          # a crash mid-write never leaves a torn state file
    return "ok", {"new": n}


# ---- network (isolated; not used by the tests) ---------------------------------------

def fetch_csv():
    from .. import net
    body, _ = net.get(URL, timeout=300)
    return body.decode("utf-8", "replace")


def fetch_csv_conditional(etag=None, last_modified=None):
    from .. import net
    body, meta = net.get(URL, timeout=300, etag=etag, last_modified=last_modified)
    return (body.decode("utf-8", "replace") if body is not None else None), meta
