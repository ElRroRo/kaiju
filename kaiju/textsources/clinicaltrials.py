"""ClinicalTrials.gov API v2: study registrations and results postings (batch us-events).

Keyless JSON API (`clinicaltrials.gov/api/v2/studies`), a US National Library of
Medicine service. Verified live 2026-11-05.

**Scope, measured.** All sponsors would be 2,956 registrations in March 2020
alone, mostly academic. Kaiju keeps **industry-sponsored phase 2 or phase 3**
studies: 148 registrations and 115 results postings in March 2020, 283
registrations in September 2008 (counts from `totalCount`). Industry sponsors
are companies the entity spine can resolve; that is the part the concept map
can use. `SCOPES` also offers `"all"`, which a caller must choose on purpose.
The registry reaches back past the episodes (26 registrations in June 2001).

**Two documents per study, at most.** `ctgov:<NCT>:registered` is dated by
`studyFirstPostDate` (when the record first went public) and
`ctgov:<NCT>:results` by `resultsFirstPostDate`. Each date never moves, so a
re-run finds the same ids. Later edits to a record (`lastUpdatePostDate`) are
NOT events here.

**Time.** Both dates are calendar days with no time: public at the END of the
day in New York, late, never early.

**Kept.** Title, a 700-character opening of the brief summary, sponsor,
phase(s), conditions, status, link. The record itself stays at
`clinicaltrials.gov/study/<NCT>` and is not copied.

**Mentions by rule.** One per document: `clinical_trial_registered` or
`clinical_trial_results_posted`, entity = the lead sponsor.

Pure ASCII by project convention.
"""

import datetime as _dt
import re
import urllib.parse

from .. import net
from . import eventdocs
from .fed import end_of_day

SOURCE = "clinicaltrials"
API = "https://clinicaltrials.gov/api/v2/studies"
PAGE = 1000
EXTRACTOR = "rule:ctgov-date"
FIELDS = ("NCTId,BriefTitle,LeadSponsorName,LeadSponsorClass,Phase,Condition,OverallStatus,StudyType,"
          "StudyFirstPostDate,ResultsFirstPostDate,BriefSummary")
SCOPES = {
    "industry_p23": " AND AREA[LeadSponsorClass]INDUSTRY AND (AREA[Phase]PHASE2 OR AREA[Phase]PHASE3)",
    "all": "",
}
DATE_FIELD = {"registered": "StudyFirstPostDate", "results": "ResultsFirstPostDate"}


def _d(s):
    """'2020-03-09' (or '2020-03') -> date; a month-only value is the last day of that month (late, never early)."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s or ""):
        return _dt.date.fromisoformat(s)
    if re.fullmatch(r"\d{4}-\d{2}", s or ""):
        y, m = int(s[:4]), int(s[5:])
        return (_dt.date(y + (m == 12), m % 12 + 1, 1)) - _dt.timedelta(days=1)
    raise ValueError("ClinicalTrials.gov date not understood: %r" % (s,))


def check_payload(payload):
    if not isinstance(payload, dict) or "studies" not in payload:
        raise ValueError("ClinicalTrials.gov payload has no studies: %r" % (list(payload or {})[:5],))
    return payload


def study_fields(st):
    """One API study -> a flat dict of what is kept."""
    p = st["protocolSection"]
    ident, status = p["identificationModule"], p.get("statusModule", {})
    sp = p.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {})
    return {
        "nct": ident["nctId"], "title": ident.get("briefTitle") or ident["nctId"],
        "sponsor": sp.get("name"), "sponsor_class": sp.get("class"),
        "phases": p.get("designModule", {}).get("phases") or [],
        "conditions": (p.get("conditionsModule", {}).get("conditions") or [])[:8],
        "status": status.get("overallStatus"), "type": p.get("designModule", {}).get("studyType"),
        "first_post": (status.get("studyFirstPostDateStruct") or {}).get("date"),
        "results_post": (status.get("resultsFirstPostDateStruct") or {}).get("date"),
        "summary": re.sub(r"\s+", " ", p.get("descriptionModule", {}).get("briefSummary") or "").strip(),
    }


def rows_for(studies, kind, index=None, recorded_at=None):
    """API studies of one kind ('registered' or 'results') -> (document rows, mention rows)."""
    from .. import namelink, textstore
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for st in studies:
        f = study_fields(st)
        date_s = f["first_post"] if kind == "registered" else f["results_post"]
        if not date_s:
            raise ValueError("%s has no %s date" % (f["nct"], DATE_FIELD[kind]))
        when = end_of_day(_d(date_s))
        did = "ctgov:%s:%s" % (f["nct"], kind)
        verb = "registered" if kind == "registered" else "results posted"
        title = "%s: %s" % (f["sponsor"] or "unknown sponsor", f["title"])
        meta = {"nct": f["nct"], "sponsor": f["sponsor"], "sponsor_class": f["sponsor_class"],
                "phases": f["phases"], "conditions": f["conditions"], "status": f["status"],
                "study_type": f["type"], "date": date_s}
        linked = namelink.link_document(SOURCE, title, meta, index, kind="trial_" + kind, when=when)
        ent = linked["primary_entity_id"]
        docs.append(eventdocs.doc_row(
            did, SOURCE, "trial_" + kind, "https://clinicaltrials.gov/study/" + f["nct"], title, when, now,
            entity_ids=linked["entity_ids"], summary=f["summary"], meta=meta))
        mentions.append(eventdocs.mention_row(
            did, SOURCE, when, now, ent, f["sponsor"] or "", "company",
            "%s (%s): trial %s - %s" % (f["sponsor"], "/".join(f["phases"]) or "n/a", verb, f["title"]),
            "clinical_trial_registered" if kind == "registered" else "clinical_trial_results_posted", EXTRACTOR,
            happened_on=_d(date_s).isoformat(), evidence=", ".join(f["conditions"]) or f["title"],
            confidence="high"))
    return docs, mentions


def ingest(studies, kind, index=None):
    docs, mentions = rows_for(studies, kind, index=index)
    return eventdocs.ingest_rows(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _advanced(kind, start, end, scope):
    return "AREA[%s]RANGE[%s,%s]%s" % (DATE_FIELD[kind], start.isoformat(), end.isoformat(), SCOPES[scope])


def fetch_window(kind, start, end, scope="industry_p23", fetch=None):
    """Every study whose first-post (or results-first-post) date lies in [start, end]. Pages by
    nextPageToken and checks the count against `totalCount`."""
    def default(url):
        return net.get_json(url)[0]
    fetch = fetch or default
    out, token, total = [], None, None
    while True:
        q = {"pageSize": PAGE, "countTotal": "true", "fields": FIELDS,
             "filter.advanced": _advanced(kind, start, end, scope)}
        if token:
            q["pageToken"] = token
        payload = check_payload(fetch(API + "?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)))
        if total is None:
            if "totalCount" not in payload:
                raise ValueError("ClinicalTrials.gov answer has no totalCount")
            total = int(payload["totalCount"])
        out += payload["studies"]
        token = payload.get("nextPageToken")
        if not token:
            break
    if len(out) != total:
        raise ValueError("ClinicalTrials.gov %s %s..%s: %d of %d studies came back" % (kind, start, end, len(out), total))
    return out


def history(start, end, known=(), fetch=None, index=None, scope="industry_p23"):
    """Fill [start, end]. Windows are one month at most. Returns counts."""
    known, new, seen, errors = set(known), 0, 0, []
    for a, b in eventdocs.month_chunks(start, end, days=31):
        for kind in ("registered", "results"):
            try:
                studies = fetch_window(kind, a, b, scope=scope, fetch=fetch)
            except Exception as e:
                errors.append("%s %s..%s: %s" % (kind, a, b, str(e)[:120]))
                continue
            seen += len(studies)
            rows = [s for s in studies if "ctgov:%s:%s" % (s["protocolSection"]["identificationModule"]["nctId"], kind) not in known]
            new += ingest(rows, kind, index=index) if rows else 0
    return {"new": new, "seen": seen, "errors": errors}


def job_clinicaltrials(day, known, fetch=None, index=None):
    """The day's registrations and results postings (industry phase 2/3)."""
    if index is None:
        from .. import spine
        index = spine.load_index()
    res = history(day, day, known=known, fetch=fetch, index=index)
    return ("ok" if not res["errors"] else "partial"), {"new": res["new"], "seen": res["seen"],
                                                        "errors": len(res["errors"])}
