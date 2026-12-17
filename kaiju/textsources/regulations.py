"""Regulations.gov documents: rules, proposed rules and notices by posting date (batch us-events).

KEY-GATED. Needs an api.data.gov key (`apikeyed.key_for("regulations")`: keys.regulations
or the shared keys.api_data_gov); without one every entry point raises `MissingKey`
and the runners record "skipped". Verified live 2026-11-05 that the API refuses
a call with no key: HTTP 403 `{"error": {"code": "API_KEY_MISSING", "message":
"No api_key was supplied. Get one at https://api.regulations.gov:443"}}`.

Built against the published v4 documentation (open.gsa.gov/api/regulationsgov),
NOT against a live key: the response shape below and the date filters are
unverified here. The test fixture is therefore documentation-shaped, not a real
response (stated in the test file). Limits from the documentation: 250 records a
page, at most 20 pages (5,000 records) per query, and the api.data.gov default (recalled as
1,000 requests an hour, not re-read here); Kaiju spaces calls 3.7 s (host spacing).

**What is kept.** The `documents` endpoint only (rules, proposed rules, notices,
supporting material), NOT public comments (millions, and each is a private
citizen's text). One document per Regulations.gov document id: title, type,
agency, docket, posting date, link. The text stays at the link.

**Time.** `postedDate` is a midnight-Eastern timestamp (a date in practice), so a
document counts as public at the END of that New York day: late, never early.

**Mentions by rule.** One per document; the event type comes from `documentType`
(`rule_final`, `rule_proposed`, `agency_notice`, `rule_supporting`, `rule_other`),
entity text the agency id (`SEC`, `EPA`); no entity id.

Pure ASCII by project convention.
"""

import datetime as _dt
import re
import urllib.parse

from . import eventdocs
from .apikeyed import MissingKey, get_json, key_for  # noqa: F401
from .fed import ET, end_of_day

SOURCE = "regulations"
BASE = "https://api.regulations.gov/v4/documents"
PAGE = 250
MAX_PAGES = 20
EXTRACTOR = "rule:regs-type"
TYPE_EVENT = {"rule": "rule_final", "proposed rule": "rule_proposed", "notice": "agency_notice",
              "supporting & related material": "rule_supporting"}


def event_type(doc_type):
    return TYPE_EVENT.get((doc_type or "").strip().lower(), "rule_other")


def posted_day(attrs):
    """`postedDate` ('2020-03-16T04:00:00Z') -> the New York calendar date."""
    s = attrs.get("postedDate")
    if not s:
        raise ValueError("Regulations.gov document without postedDate")
    t = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t.astimezone(ET).date()


def rows_for(records, recorded_at=None):
    from .. import textstore
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in records:
        a = r["attributes"]
        day = posted_day(a)
        when = end_of_day(day)
        did = "regs:" + r["id"]
        title = re.sub(r"\s+", " ", a.get("title") or r["id"]).strip()
        agency = a.get("agencyId") or ""
        docs.append(eventdocs.doc_row(
            did, SOURCE, "reg_" + (a.get("documentType") or "document").lower().replace(" ", "_").replace("&", "and"),
            "https://www.regulations.gov/document/" + r["id"], title, when, now, summary="",
            meta={"agency": agency, "docket": a.get("docketId"), "type": a.get("documentType"),
                  "fr_doc": a.get("frDocNumber"), "posted": day.isoformat(), "comment_end": a.get("commentEndDate")}))
        mentions.append(eventdocs.mention_row(
            did, SOURCE, when, now, None, agency, "government", "%s: %s" % (agency, title),
            event_type(a.get("documentType")), EXTRACTOR, happened_on=day.isoformat(), evidence=title,
            confidence="medium"))
    return docs, mentions


def ingest(records):
    docs, mentions = rows_for(records)
    return eventdocs.ingest_rows(docs, mentions)


def check_payload(payload):
    if not isinstance(payload, dict) or "data" not in payload or "meta" not in payload:
        raise ValueError("Regulations.gov payload has no data/meta: %r" % (list(payload or {})[:5],))
    return payload


def fetch_day(day, fetch=None):
    """Every document posted on `day` (New York), paged; checks the count against `totalElements`."""
    fetch = fetch or (lambda url: get_json("regulations", url))
    out, page, total = [], 1, None
    while True:
        q = [("filter[postedDate][ge]", day.isoformat()), ("filter[postedDate][le]", day.isoformat()),
             ("sort", "postedDate"), ("page[size]", PAGE), ("page[number]", page)]
        payload = check_payload(fetch(BASE + "?" + urllib.parse.urlencode(q)))
        total = payload["meta"].get("totalElements", total)
        out += payload["data"]
        if not payload["meta"].get("hasNextPage"):
            break
        page += 1
        if page > MAX_PAGES:
            raise ValueError("Regulations.gov %s: more than %d records; split the day" % (day, PAGE * MAX_PAGES))
    if total is not None and len(out) != int(total):
        raise ValueError("Regulations.gov %s: %d of %d documents came back" % (day, len(out), int(total)))
    return out


def history(start, end, known=(), fetch=None, index=None):
    """Fill [start, end] day by day. Raises MissingKey before any request when there is no key."""
    if fetch is None:
        key_for("regulations")
    known, new, seen, errors = set(known), 0, 0, []
    day = start
    while day <= end:
        try:
            recs = fetch_day(day, fetch=fetch)
            seen += len(recs)
            rows = [r for r in recs if "regs:" + r["id"] not in known]
            new += ingest(rows) if rows else 0
        except MissingKey:
            raise
        except Exception as e:
            errors.append("%s: %s" % (day, str(e)[:120]))
        day += _dt.timedelta(days=1)
    return {"new": new, "seen": seen, "errors": errors}


def job_regulations(day, known, fetch=None, index=None):
    try:
        res = history(day, day, known=known, fetch=fetch)
    except MissingKey as e:
        return "skipped", {"reason": str(e)}
    if res["errors"]:
        # One day was asked for, so an error means the whole day is missing. It
        # stays queued as failed ("partial" would move on and lose it), and it
        # says why: 17 runs to 2026-11-23 failed with "(no detail given)".
        return "failed", {"new": res["new"], "errors": len(res["errors"]), "first_errors": res["errors"][:5],
                          "error": res["errors"][0]}
    return "ok", {"new": res["new"], "errors": 0}
