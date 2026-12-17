"""France: regulated information notices, AMF / DILA "info-financiere" (, batch world-filings).

The dataset `flux-amf-new-prod` on the Opendatasoft (Huwise) explore API v2.1 at
`www.info-financiere.gouv.fr`; no key. Licence, quoted from the site's home
page on 2026-11-04: "Sauf mention contraire, tous les contenus de ce site sont
sous licence etalab-2.0" (Licence Ouverte 2.0).

**What the live API answered (2026-11-04).** 533,358 records (the figure moved
between runs within the hour, 523,358 then 533,358, and an early year count
read 582 for 2010 where a later one read 14,232: the dataset is being
republished, so re-measure before trusting a count). Dated by the AMF clock the
first row is 2008-04-07 but only 2 rows precede 2008-10 (the inventory's
"2006" is the issuer clock of the rows with no AMF date). Inside-information
notices ARE here: the subtype "Informations privilegiees" (accented in the
data) holds 203,889 rows, MAR Art. 17 being its legal basis. 120,809 rows carry
no type at all.

**One document per notice.** Title, issuer, ISIN, LEI (often empty), type and
subtype, language and the link to the PDF on the DILA server. No PDF text: the
PDF is permanent at its address and is not the substance here.

**Time (the choice).** `published_at` is the LATEST of three clocks, each an
ISO string with an explicit offset and exact to the second: `uin_dat_amf` (when
the AMF received the notice), `informationdeposee_inf_dat_emt` (when the issuer
issued it) and `uin_dat_mar` (the MAR date field). That is the "late, never
early" rule: a rewind cannot see a notice before every clock says it exists.
Two defects found live on 2026-11-04 shape this:
- 86,567 of 533,358 rows (16%) have NO `uin_dat_amf` (dated 2006-02-06 to
  2024-04-02 by issuer time); for them `uin_dat_mar` and the issuer time are
  the clocks. A range query therefore matches `uin_dat_amf` in range, or
  `uin_dat_amf` null and `uin_dat_mar` in range.
- `uin_dat_mar` carries placeholder dates (9998-12-31, 8887-12-31) on some rows
  (seen on 2018-2019 and 2025 rows). Any clock later than tomorrow is dropped
  before the maximum, or the notice would be dated in the year 9998.
`timezone_uin_dat_amf` is the issuer's local offset and is kept in `meta`.

**Entity.** LEI first (24 of the 30 fixture rows have one), then name and the
country in `identificationsociete_iso_pay_ss`.

Pure ASCII by project convention.
"""

import datetime as _dt
import hashlib
import urllib.parse

from .. import textstore

SOURCE = "infofin"
API = "https://www.info-financiere.gouv.fr/api/explore/v2.1/catalog/datasets/flux-amf-new-prod/records"
PAGE = 100
WINDOW_MAX = 9000          # explore API: offset + limit must stay under 10,000

INSIDE = "Informations privil"          # prefix of the accented subtype, kept ASCII
SUBTYPE_EVENT = [
    (INSIDE, "inside_information"),
    ("Rapports financiers et d'audit annuels", "annual_report"),
    ("Rapports financiers et d'audit semestriels", "interim_report"),
    ("Information financi", "quarterly_report"),
    ("D\u00e9cision de franchissement de seuil", "threshold_crossing"),
    ("Communiqu\u00e9s publi\u00e9s en p\u00e9riode d'offre", "takeover_bid"),
    ("Total du nombre de droits de vote", "voting_rights_total"),
    ("Acquisition ou cession des actions", "buyback_disposal"),
    ("Document de r\u00e9f\u00e9rence", "annual_report"),
]


def event_type(rec):
    sub = rec.get("sous_type_d_information") or ""
    for prefix, etype in SUBTYPE_EVENT:
        if sub.startswith(prefix):
            return etype
    return "regulatory_notice"


def _ts(s, now=None):
    """ISO with offset -> UTC, or None when empty or a placeholder year (9998-12-31)."""
    if not s:
        return None
    t = _dt.datetime.fromisoformat(s)
    if t.tzinfo is None:
        raise ValueError("timestamp without offset: %r" % s)
    now = now or _dt.datetime.now(_dt.timezone.utc)
    if t > now + _dt.timedelta(days=1):
        return None
    return t.astimezone(_dt.timezone.utc)


def parse(payload):
    if not isinstance(payload, dict) or "results" not in payload:
        raise ValueError("info-financiere payload has no 'results': %r" % (list(payload or {})[:5],))
    res = payload["results"]
    if payload.get("total_count") and not res and not payload.get("_empty_page_ok"):
        raise ValueError("total_count %s but zero results" % payload["total_count"])
    for r in res:
        if not r.get("uin_idt_uin") or not (r.get("uin_dat_amf") or r.get("uin_dat_mar")
                                            or r.get("informationdeposee_inf_dat_emt")):
            raise ValueError("record without uin_idt_uin or any date: %r" % (sorted(r)[:6],))
    return res


def rows_for(records, index=None, recorded_at=None):
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in records:
        clocks = [t for t in (_ts(r.get("uin_dat_amf")), _ts(r.get("informationdeposee_inf_dat_emt")),
                              _ts(r.get("uin_dat_mar"))) if t]
        if not clocks:
            raise ValueError("%s: no usable timestamp" % r["uin_idt_uin"])
        when = max(clocks)
        doc_id = "infofin:" + r["uin_idt_uin"]
        name = r.get("identificationsociete_iso_nom_soc")
        lei = r.get("identificationsociete_iso_cd_lei")
        ent = None
        if index is not None:
            ent = index.resolve(name, lei=lei, country=r.get("identificationsociete_iso_pay_ss") or "fr")[0]
        title = r.get("informationdeposee_inf_tit_inf") or name or doc_id
        lang = {"Fran\u00e7ais": "fr", "Anglais": "en", "English": "en"}.get(
            r.get("informationdeposee_inf_lng_inf"))
        docs.append({
            "doc_id": doc_id, "source": SOURCE, "kind": r.get("sous_type_d_information") or r.get("type_d_information"),
            "url": r.get("url_de_recuperation"), "title": title, "published_at": when, "recorded_at": now,
            "entity_ids": [ent] if ent else [], "language": lang, "chars": len(title),
            "content_hash": hashlib.sha256((doc_id + title).encode()).hexdigest(), "raw_kept": False,
            "meta": {"issuer": name, "isin": r.get("identificationsociete_iso_cd_isi"), "lei": lei,
                     "type": r.get("type_d_information"), "subtype": r.get("sous_type_d_information"),
                     "type_en": r.get("type_of_information"), "subtype_en": r.get("subtype_of_information"),
                     "amf_received": r.get("uin_dat_amf"), "issued": r.get("informationdeposee_inf_dat_emt"),
                     "tz": r.get("timezone_uin_dat_amf"), "status": r.get("informationdeposee_inf_upg_inf_inf_upg_sts"),
                     "cac40": r.get("cac40")},
        })
        mentions.append({
            "mention_id": doc_id + "#doc", "doc_id": doc_id, "source": SOURCE, "published_at": when,
            "recorded_at": now, "entity_id": ent, "entity_text": name,
            "entity_type": "company", "entity_role": "subject", "what": title[:200],
            "event_type": event_type(r), "modality": "announced", "happened_on": when.date().isoformat(),
            "effective_on": None, "macro_link": None, "evidence": title[:240], "confidence": "high",
            "extractor": "rule:infofin", "extractor_version": "1",
        })
    return docs, mentions


def ingest(records, index=None):
    docs, mentions = rows_for(records, index=index)
    with textstore.batch():
        textstore.append("documents", docs)
        textstore.append("mentions", mentions)
    return len(docs)


# ---- network (isolated) ------------------------------------------------------

def _where(start, end):
    a, b = start.isoformat(), (end + _dt.timedelta(days=1)).isoformat()
    return ("(uin_dat_amf >= date'%s' AND uin_dat_amf < date'%s') OR "
            "(uin_dat_amf is null AND uin_dat_mar >= date'%s' AND uin_dat_mar < date'%s')" % (a, b, a, b))


def _get(q, fetch):
    url = API + "?" + urllib.parse.urlencode(q)
    if fetch is not None:
        return fetch(url)
    from .. import net
    return net.get_json(url)[0]


def fetch_range(start, end, fetch=None):
    """Every notice the AMF received on start..end (UTC days). Splits a range that would pass the paging cap."""
    head = _get({"where": _where(start, end), "limit": 1}, fetch)
    total = head.get("total_count")
    if total is None:
        raise ValueError("info-financiere answer has no total_count")
    if total > WINDOW_MAX:
        if start == end:
            raise ValueError("%s holds %d notices, above the paging cap" % (start, total))
        mid = start + (end - start) // 2
        return fetch_range(start, mid, fetch) + fetch_range(mid + _dt.timedelta(days=1), end, fetch)
    out, off = [], 0
    while off < total:
        page = _get({"where": _where(start, end), "order_by": "uin_idt_uin", "limit": PAGE, "offset": off}, fetch)
        got = parse(page)
        if not got:
            raise ValueError("empty page at offset %d of %d for %s..%s" % (off, total, start, end))
        out += got
        off += PAGE
    return out


def history(start, end, known=(), fetch=None, index=None):
    """Fill start..end (UTC days of AMF receipt). Returns counts."""
    got = fetch_range(start, end, fetch=fetch)
    rows = [r for r in got if "infofin:" + r["uin_idt_uin"] not in known]
    n = ingest(rows, index=index) if rows else 0
    return {"new": n, "seen": len(got), "errors": []}


def job_infofin(day, known, fetch=None, index=None):
    if index is None:
        from .. import spine
        index = spine.load_index()
    res = history(day, day, known=known, fetch=fetch, index=index)
    return "ok", {"new": res["new"]}
