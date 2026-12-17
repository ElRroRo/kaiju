"""CourtListener: published federal and state court opinions (batch us-events).

KEY-GATED, built WITHOUT a live response. Measured without a token on 2026-11-05
(`courtlistener.com/api/rest/v4/`): the search endpoint
(`search/?q=bank&type=o&filed_after=2020-03-01&filed_before=2020-03-02`) and the
dockets endpoint (`dockets/?date_filed__gte=2020-03-16&date_filed__lte=2020-03-16`)
both answer HTTP 401 `{"detail":"Authentication credentials were not provided."}`.
So **nothing works without a token**. A free account gives an API token (sent as
`Authorization: Token <token>`). **The documented default limit is small**
(courtlistener.com/help/api/rest/, read 2026-11-05: "By default, authenticated users may
make up to 5 requests per minute, 50 requests per hour, and 125 requests per
day"), so Kaiju spaces calls 12.5 s (host spacing). A day of precedential
opinions is many pages, so a nightly run is feasible but a five-window backfill
is not (hundreds of days at tens of requests each is weeks of quota) unless the
owner gets the Free Law Project membership the page mentions. Without `keys.courtlistener` this source SKIPS
(`MissingKey`), never fails. The inventory also names CourtListener's quarterly
bulk files; those are multi-gigabyte CSV dumps of every docket and opinion and
are not built here.

The request (`type=o`, `filed_after`, `filed_before`, `stat_Precedential=on`,
cursor paging through `next`) and the result fields (`caseName`, `court`,
`court_id`, `dateFiled`, `docketNumber`, `absolute_url`, `citation`, `cluster_id`)
follow the v4 search documentation as recalled when this was written and are NOT
verified against a live answer; the test fixture is documentation-shaped. A
person must read the first keyed run.

**Scope.** Published (precedential) opinions only, the fraction a corporate
litigation signal needs; dockets are far too numerous (every federal filing) and
carry no event on their own. An opinion's parties are in `caseName`
("Acme Corp. v. Smith"); Kaiju does not split it into entities here.

**One document per opinion cluster**, id `courtlistener:<cluster_id>`: case name,
court, date filed, citation, link. The opinion text stays at CourtListener.

**Time.** `dateFiled` is the date the court filed it; CourtListener's own copy
appears when it scrapes the court, hours to days later, and years later for
backfilled archives, and the search result gives no first-seen time. Kaiju
therefore dates an opinion **7 days after the end of its filing date (New York)**:
late, never early. The 7 days is an assumption, not a measurement.

**Mentions by rule.** One per opinion: `court_opinion`, entity text the case name.

Pure ASCII by project convention.
"""

import datetime as _dt
import urllib.parse

from .. import net
from . import eventdocs
from .apikeyed import MissingKey, strict_key_for
from .fed import end_of_day

SOURCE = "courtlistener"
API = "https://www.courtlistener.com/api/rest/v4/search/"
SITE = "https://www.courtlistener.com"
LAG = _dt.timedelta(days=7)
EXTRACTOR = "rule:cl-opinion"
MAX_PAGES = 200


def check_payload(payload):
    if not isinstance(payload, dict) or "results" not in payload:
        raise ValueError("CourtListener payload has no results: %r" % (list(payload or {})[:5],))
    return payload


def rows_for(results, recorded_at=None, index=None):
    from .. import namelink, textstore
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in results:
        day = _dt.date.fromisoformat(str(r["dateFiled"])[:10])
        when = end_of_day(day) + LAG
        did = "courtlistener:%s" % r["cluster_id"]
        name = (r.get("caseName") or "").strip() or did
        cites = r.get("citation") or []
        meta = {"court": r.get("court"), "court_id": r.get("court_id"), "docket_number": r.get("docketNumber"),
                "date_filed": day.isoformat(), "citation": cites[:3] if isinstance(cites, list) else cites,
                "status": r.get("status"), "docket_id": r.get("docket_id")}
        linked = namelink.link_document(SOURCE, name, meta, index, kind="court_opinion", when=when)
        eids = linked["entity_ids"]
        ent = linked["primary_entity_id"]
        docs.append(eventdocs.doc_row(
            did, SOURCE, "court_opinion", SITE + (r.get("absolute_url") or ""), name, when, now,
            entity_ids=eids,
            summary="%s, %s" % (r.get("court") or "", "; ".join(cites[:3]) if isinstance(cites, list) else cites),
            meta=meta))
        m = eventdocs.mention_row(
            did, SOURCE, when, now, ent, name, "case", "%s (%s)" % (name, r.get("court") or ""), "court_opinion",
            EXTRACTOR, happened_on=day.isoformat(), evidence=name, confidence="medium")
        if eids:
            m["entities"] = eids
        mentions.append(m)
    return docs, mentions


def ingest(results, index=None):
    docs, mentions = rows_for(results, index=index)
    return eventdocs.ingest_rows(docs, mentions)


def fetch_day(day, fetch=None):
    """Published opinions filed on `day`, following the `next` cursor."""
    def default(url):
        return net.get_json(url, headers={"Authorization": "Token " + strict_key_for("courtlistener")})[0]
    fetch = fetch or default
    q = [("type", "o"), ("filed_after", day.isoformat()), ("filed_before", day.isoformat()),
         ("stat_Precedential", "on"), ("order_by", "dateFiled asc")]
    url, out = API + "?" + urllib.parse.urlencode(q), []
    for i in range(MAX_PAGES):
        try:
            payload = check_payload(fetch(url))
        except net.NetError as e:
            # 5 requests a minute, 50 an hour: a later page can be refused
            # (429 on page 2, live 2026-11-05). Keep what came back; the day is
            # marked partial by the caller and a later run fills the rest.
            if i > 0 and "429" in str(e):
                fetch_day.partial = True
                return out
            raise
        out += payload["results"]
        url = payload.get("next")
        if not url:
            return out
    raise ValueError("CourtListener %s: more than %d pages" % (day, MAX_PAGES))


def history(start, end, known=(), fetch=None, index=None):
    if fetch is None:
        strict_key_for("courtlistener")
    known, new, seen, errors = set(known), 0, 0, []
    day = start
    while day <= end:
        try:
            recs = fetch_day(day, fetch=fetch)
            seen += len(recs)
            rows = [r for r in recs if "courtlistener:%s" % r["cluster_id"] not in known]
            new += ingest(rows, index=index) if rows else 0
        except MissingKey:
            raise
        except Exception as e:
            errors.append("%s: %s" % (day, str(e)[:120]))
        day += _dt.timedelta(days=1)
    return {"new": new, "seen": seen, "errors": errors}


def job_courtlistener(day, known, fetch=None, index=None):
    """Opinions filed `LAG` ago are the first whose dated publication is over; today's run takes the day
    7 days back so a stored document is never recorded before it counts as public."""
    try:
        if fetch is None:
            strict_key_for("courtlistener")
        if index is None:
            from .. import spine
            index = spine.load_index()
        res = history(day - LAG, day - LAG, known=known, fetch=fetch, index=index)
    except MissingKey as e:
        return "skipped", {"reason": str(e)}
    return ("ok" if not res["errors"] else "partial"), {"new": res["new"], "errors": len(res["errors"])}
