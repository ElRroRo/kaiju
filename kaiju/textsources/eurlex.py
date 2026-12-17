"""EU Official Journal L-series acts from the Publications Office SPARQL endpoint (batch world-rest). Tier A.

`https://publications.europa.eu/webapi/rdf/sparql`, keyless (the CELLAR triple
store behind EUR-Lex). Terms: the Publications Office reuse policy (Commission
A design decision11/833/EU, "reuse is authorised ... free of charge"); see
`source_terms.py` for the sentence and the page it was read from.

**What is stored.** One document per regulation, directive or decision (CELEX
sector 3, type letters R, L, D, exact `3YYYYTNNNN` numbers) published in an
Official Journal L issue, with its English title, its CELEX id, the date of the
act and the OJ issue. Corrigenda (CELEX `...(01)`) are left out: they are not
new acts. No text: every act has a stable address
(`https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:<celex>`).

**Volume, measured 2026-11-05.** Acts (corrigenda excluded) published in
OJ-L issues of September 2008: 158, of March 2020: 123, none without an
English title. (Before the corrigenda filter the raw rows were 206 and 263,
and 421 / 231 / 390 for 2001-06 / 2011-08 / 2022-06.) A SPARQL request for a
month answers in 1 to 1.6 s. Everything is kept; most
are routine (tariff quotas, standard import values), the map's own selection
decides what matters.

**Time (the choice).** The date a person could first read the act is the OJ
issue's `publication_general_date_publication`; the act's own date
(`work_date_document`, the signing day) is earlier and is kept in `meta`.
`published_at` is the END of the OJ publication day in Brussels: late, never early.

**Titles.** If an act ever has no English expression title in the store, the
title is "<kind> <celex>" and `meta.title_missing` is true; `history()` counts them.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import re
import urllib.parse
import zoneinfo

from . import cbcommon as cb

SOURCE = "eurlex"
ENDPOINT = "https://publications.europa.eu/webapi/rdf/sparql"
BRUSSELS = zoneinfo.ZoneInfo("Europe/Brussels")
PAGE = 2000
CELEX_ACT = re.compile(r"^3\d{4}[RLD]\d{4}$")
ENGLISH = "http://publications.europa.eu/resource/authority/language/ENG"
OJ_L = "http://publications.europa.eu/resource/authority/document-collection/OJ-L"

KIND = (("REG", "regulation"), ("DIR", "directive"), ("DEC", "decision"))


def query(start, end, offset=0):
    return """PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
SELECT ?celex ?date ?pub ?type ?title ?oj WHERE {
  ?w cdm:resource_legal_id_celex ?celex .
  ?w cdm:work_date_document ?date .
  ?w cdm:work_has_resource-type ?type .
  ?w cdm:resource_legal_published_in_official-journal ?oj .
  ?oj cdm:publication_general_date_publication ?pub .
  ?oj cdm:official-journal_part_of_collection_document <%s> .
  FILTER (?pub >= "%s"^^xsd:date && ?pub <= "%s"^^xsd:date)
  FILTER (regex(str(?celex), "^3[0-9]{4}[RLD][0-9]{4}$"))
  OPTIONAL { ?e cdm:expression_belongs_to_work ?w . ?e cdm:expression_uses_language <%s> . ?e cdm:expression_title ?title }
} ORDER BY ?pub ?celex LIMIT %d OFFSET %d""" % (OJ_L, start.isoformat(), end.isoformat(), ENGLISH, PAGE, offset)


def parse(payload):
    """SPARQL JSON -> list of act dicts (one per CELEX). Raises on a payload that is not SPARQL results."""
    try:
        bindings = payload["results"]["bindings"]
    except (TypeError, KeyError):
        raise ValueError("EUR-Lex SPARQL answer has no results.bindings: %r" % (str(payload)[:120],))
    out = {}
    for b in bindings:
        celex = b["celex"]["value"]
        if not CELEX_ACT.match(celex):
            continue
        title = re.sub(r"\s+", " ", b["title"]["value"]).strip() if "title" in b else None
        cur = out.get(celex)
        if cur is None or (title and not cur["title"]):
            out[celex] = {"celex": celex, "date": _dt.date.fromisoformat(b["date"]["value"]),
                          "pub": _dt.date.fromisoformat(b["pub"]["value"]),
                          "type": b["type"]["value"].rsplit("/", 1)[-1], "title": title,
                          "oj": b["oj"]["value"].rsplit("/", 1)[-1] if "oj" in b else None}
    return sorted(out.values(), key=lambda a: (a["pub"], a["celex"]))


def kind_of(rtype):
    for prefix, name in KIND:
        if rtype.startswith(prefix):
            return name
    return "act"


def doc_id(act):
    return "eurlex:" + act["celex"]


def rows_for(acts, recorded_at=None):
    docs, mentions = [], []
    for a in acts:
        kind = kind_of(a["type"])
        title = a["title"] or ("%s %s" % (kind.capitalize(), a["celex"]))
        when = cb.end_of_day(a["pub"], BRUSSELS)
        url = "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:" + a["celex"]
        d = cb.doc_row(SOURCE, doc_id(a), kind, url, title, when, None, None, keep_text=False, recorded_at=recorded_at,
                       meta={"celex": a["celex"], "resource_type": a["type"], "act_date": a["date"].isoformat(),
                             "oj_publication": a["pub"].isoformat(), "oj_cellar": a["oj"], "title_missing": a["title"] is None,
                             "time_basis": "end_of_day_brussels"})
        docs.append(d)
        m = cb.mention_row(d, None, "European Union", "EU %s published: %s" % (kind, title), "legislative_act",
                           "rule:eurlex", evidence=title, happened_on=a["pub"].isoformat())
        m["entity_type"] = "government"
        mentions.append(m)
    return docs, mentions


def ingest(acts):
    docs, mentions = rows_for(acts)
    return cb.store(docs, mentions)


# ---- network (isolated) ---------------------------------------------------------

def _run(q, fetch=None):
    if fetch is not None:
        return fetch(q)
    from .. import net
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": q, "format": "application/sparql-results+json"})
    body, _meta = net.get(url, accept="application/sparql-results+json")
    return json.loads(body)


def fetch_range(start, end, fetch=None):
    """Every act published in OJ-L issues dated start..end."""
    out, off = [], 0
    while True:
        payload = _run(query(start, end, off), fetch)
        rows = len(payload["results"]["bindings"]) if isinstance(payload, dict) and "results" in payload else 0
        out += parse(payload)
        if rows < PAGE:
            return out
        off += PAGE


def history(start, end, known=(), fetch=None, step_days=31):
    acts, a = [], start
    while a <= end:
        b = min(end, a + _dt.timedelta(days=step_days - 1))
        acts += [x for x in fetch_range(a, b, fetch) if doc_id(x) not in known]
        a = b + _dt.timedelta(days=1)
    n = ingest(acts) if acts else 0
    return {"new": n, "seen": len(acts), "errors": [], "title_missing": sum(1 for x in acts if not x["title"]),
            "first": min((x["pub"] for x in acts), default=None), "last": max((x["pub"] for x in acts), default=None)}


def job_eurlex(day, known, fetch=None, lookback_days=7):
    res = history(day - _dt.timedelta(days=lookback_days), day, known=known, fetch=fetch)
    return "ok", {"new": res["new"]}
