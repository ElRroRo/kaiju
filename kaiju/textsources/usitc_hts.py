"""USITC Harmonized Tariff Schedule revisions (batch us-events).

The USITC's HTS site (`hts.usitc.gov/reststop/`) is a keyless JSON service,
reachable from the local machine (the usitc.gov pages themselves answer 403 here; the
terms page could not be read, see source_terms). Verified live 2026-11-05:
`releaseList` returns **185 releases from 2015-09-10 to
2026 Revision 22 (2026-10-30)**, i.e. none for the 2001-06, 2008-09 and 2011-08
episodes: that is the API's start. 2020 has 30 and 2022 has 15.

**One document per release** (revision), id `hts:<release name>`: the release
title and description, its dated start, and a best-effort digest of its Change
Record. The Change Record is a PDF (`file?release=<name>&filename=Change%20Record`)
whose table layout changed across years, so Kaiju does NOT parse rows. It reads
only two things from the text when `pdftotext` is installed: the sentence naming
the chapters reposted, and the presidential-proclamation / executive-order
references (`PP 11076`, `EO ...`) that appear in the Source column. If the
binary is missing or the PDF will not convert, the document is still stored,
with `meta.change_record` = "not read" and the reason: the release is the event,
the digest is a bonus. The PDF itself stays at its URL and is not copied.

**Time.** `releaseStartDate` is the day the revision went live on the site (its
Change Record says "published <date>" with the same day for the previous
revision). It is a calendar day with no time, so the release counts as public at
the END of that day in New York: late, never early. (`date`/`time` is when the
revision was built internally, days earlier, and is NOT used.)

**Mentions by rule.** One per release: `tariff_schedule_revision`, entity the US
federal government (the revision implements proclamations and trade notices).

Pure ASCII by project convention.
"""

import datetime as _dt
import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse

from .. import net
from . import eventdocs
from .fed import end_of_day

SOURCE = "usitc_hts"
BASE = "https://hts.usitc.gov/reststop/"
FIRST_RELEASE = _dt.date(2015, 10, 1)
EXTRACTOR = "rule:hts-release"
_REF = re.compile(r"\b(PP|EO|Proclamation|Executive Order)\s*(?:No\.?\s*)?(\d{3,5})\b", re.I)


def _mdy(s):
    return _dt.datetime.strptime(s, "%m/%d/%Y").date()


def parse_release_list(payload):
    """releaseList -> list of dicts with a date `start`. Raises on a changed layout."""
    if not isinstance(payload, list) or not payload:
        raise ValueError("HTS releaseList is not a non-empty list")
    out = []
    for r in payload:
        if not all(k in r for k in ("name", "description", "releaseStartDate", "status")):
            raise ValueError("HTS release has no name/description/releaseStartDate/status: %r" % (list(r)[:8],))
        if not r["releaseStartDate"]:
            continue                                  # a draft with no start date is not yet public
        out.append(dict(r, start=_mdy(r["releaseStartDate"])))
    if not out:
        raise ValueError("HTS releaseList has no release with a start date")
    return sorted(out, key=lambda x: x["start"])


def digest_change_record(text):
    """Best-effort digest of a Change Record's text: (chapters sentence or None, [refs])."""
    flat = re.sub(r"\s+", " ", text or "")
    chapters = None
    m = re.search(r"(?:affected: |\b[Cc]hapters? |General Notes, chapters )(\d(?:[\d, and]*\d)?)\.", flat)
    if m:
        chapters = re.sub(r"\s+", " ", m.group(1)).strip()
    refs = []
    for kind, num in _REF.findall(flat):
        tag = "%s %s" % ("PP" if kind.lower().startswith(("pp", "proc")) else "EO", num)
        if tag not in refs:
            refs.append(tag)
    return chapters, refs[:20]


def change_record_url(name):
    return BASE + "file?release=%s&filename=%s" % (urllib.parse.quote(name), urllib.parse.quote("Change Record"))


def rows_for(releases, digests=None, index=None, recorded_at=None):
    """parsed releases (+ {name: (chapters, refs, note)}) -> (document rows, mention rows)."""
    from .. import textstore
    now = recorded_at or textstore._now()
    digests = digests or {}
    ent = eventdocs.resolve_name(index, "US federal government")
    docs, mentions = [], []
    for r in releases:
        when = end_of_day(r["start"])
        did = "hts:" + r["name"]
        chapters, refs, note = digests.get(r["name"], (None, [], "not read"))
        title = "HTS %s, effective %s" % (r.get("description") or r["name"], r["start"].isoformat())
        summary = " ".join(x for x in (
            ("Chapters: %s" % chapters) if chapters else "", ("References: %s" % ", ".join(refs)) if refs else "") if x)
        docs.append(eventdocs.doc_row(
            did, SOURCE, "tariff_revision", change_record_url(r["name"]), title, when, now, entity_ids=[ent],
            summary=summary,
            meta={"release": r["name"], "title": r.get("title"), "status": r.get("status"), "chapters": chapters,
                  "references": refs, "change_record": note, "release_start": r["start"].isoformat(),
                  "built": "%s %s" % (r.get("date"), r.get("time"))}))
        mentions.append(eventdocs.mention_row(
            did, SOURCE, when, now, ent, "US International Trade Commission", "government", title,
            "tariff_schedule_revision", EXTRACTOR, happened_on=r["start"].isoformat(),
            evidence=summary or title, confidence="high"))
    return docs, mentions


def ingest(releases, digests=None, index=None):
    docs, mentions = rows_for(releases, digests=digests, index=index)
    return eventdocs.ingest_rows(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def fetch_release_list(fetch=None):
    fetch = fetch or (lambda url: net.get_json(url)[0])
    return parse_release_list(fetch(BASE + "releaseList"))


def read_change_record(name, fetch_pdf=None):
    """(chapters, refs, note). Never raises for a missing binary or a bad PDF: the release is the event."""
    if shutil.which("pdftotext") is None and fetch_pdf is None:
        return None, [], "not read: pdftotext not installed"
    try:
        body = (fetch_pdf or (lambda u: net.get(u, timeout=120)[0]))(change_record_url(name))
        if not body or not body.startswith(b"%PDF"):
            return None, [], "not read: not a PDF"
        with tempfile.TemporaryDirectory(prefix="hts-cr-") as d:
            p = os.path.join(d, "cr.pdf")
            with open(p, "wb") as f:
                f.write(body)
            text = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, text=True, timeout=60).stdout
        chapters, refs = digest_change_record(text)
        return chapters, refs, "read"
    except Exception as e:
        return None, [], "not read: %s" % str(e)[:100]


def history(start, end, known=(), fetch=None, index=None, fetch_pdf=None):
    """Releases whose start date lies in [start, end]. Returns counts."""
    known = set(known)
    releases = fetch_release_list(fetch=fetch)
    inrange = [r for r in releases if start <= r["start"] <= end]
    new_rel = [r for r in inrange if "hts:" + r["name"] not in known]
    digests = {r["name"]: read_change_record(r["name"], fetch_pdf=fetch_pdf) for r in new_rel}
    n = ingest(new_rel, digests=digests, index=index) if new_rel else 0
    unread = sum(1 for v in digests.values() if v[2] != "read")
    return {"new": n, "seen": len(inrange), "errors": [], "change_records_unread": unread,
            "first_release": releases[0]["start"].isoformat(), "last_release": releases[-1]["start"].isoformat()}


def job_usitc_hts(day, known, fetch=None, index=None):
    if index is None:
        from .. import spine
        index = spine.load_index()
    res = history(day, day, known=known, fetch=fetch, index=index)
    return "ok", {"new": res["new"]}
