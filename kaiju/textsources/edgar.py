"""SEC EDGAR 8-Ks for the concept map: whole filings, real times, rule mentions. (wave 1). Trial 1 found two defects in the old 8-K corpus,
and this adapter exists to not repeat them:

1. **Exhibits went missing.** The August download kept the 99.x press release
   for only 7,909 of 22,386 filings, so earnings 8-Ks came through as cover
   pages. Here one request fetches the COMPLETE SUBMISSION (`<accession>.txt`),
   which carries every document of the filing, and the press releases (EX-99*)
   are read with the body.
2. **Text was cut at 20,000 characters.** Nothing is truncated here.

**Time.** The header's `<ACCEPTANCE-DATETIME>` is New York time (EDGAR runs on
Eastern time). Checked on 0001104659-25-090368: header 2025-09-16 14:47:37,
data.sec.gov `acceptanceDateTime` 2025-09-16T18:47:37Z, the same instant once
the header is read as America/New_York (EDT, UTC-4). `published_at` is that
instant in UTC.

**Mentions by rule first.** Each 8-K item code becomes one mention
(extractor `rule:8k-items`), with a fixed event type from `ITEMS`. This is the
"rules first wherever a source is structured" step of; the
distilled extractor adds the free-text mentions later.

**Storage.** The document row (metadata, link, hash) goes to the text store.
The full text goes to a processing cache (`text/cache/sec/`, gzip) so the
extractor can read it once; per the owner's rule, it may be purged after
extraction, because the filing stays at its permanent EDGAR address.

Network goes through `kaiju.net`. SEC requires a declared User-Agent with a
contact, so set `contact` in kaiju.local.json before running it live.

Pure ASCII by project convention.
"""

import datetime as _dt
import gzip
import hashlib
import html
import html.parser
import os
import re
import zoneinfo

from .. import textstore

ET = zoneinfo.ZoneInfo("America/New_York")
SOURCE = "sec_8k"
EXTRACTOR = "rule:8k-items"
EXTRACTOR_VERSION = "1"

# Form 8-K items (decimal numbering since 2004-08-23, SEC Release 33-8400).
ITEMS = {
    "1.01": ("material_agreement_entered", "Entry into a Material Definitive Agreement"),
    "1.02": ("material_agreement_terminated", "Termination of a Material Definitive Agreement"),
    "1.03": ("bankruptcy_or_receivership", "Bankruptcy or Receivership"),
    "1.04": ("mine_safety", "Mine Safety - Reporting of Shutdowns and Patterns of Violations"),
    "1.05": ("cybersecurity_incident", "Material Cybersecurity Incidents"),
    "2.01": ("acquisition_or_disposition", "Completion of Acquisition or Disposition of Assets"),
    "2.02": ("results_of_operations", "Results of Operations and Financial Condition"),
    "2.03": ("direct_financial_obligation", "Creation of a Direct Financial Obligation"),
    "2.04": ("obligation_accelerated", "Triggering Events That Accelerate or Increase a Direct Financial Obligation"),
    "2.05": ("exit_or_disposal_costs", "Costs Associated with Exit or Disposal Activities"),
    "2.06": ("material_impairment", "Material Impairments"),
    "3.01": ("listing_deficiency_or_delisting", "Notice of Delisting or Failure to Satisfy a Continued Listing Rule"),
    "3.02": ("unregistered_equity_sale", "Unregistered Sales of Equity Securities"),
    "3.03": ("security_holder_rights_modified", "Material Modification to Rights of Security Holders"),
    "4.01": ("auditor_change", "Changes in Registrant's Certifying Accountant"),
    "4.02": ("financial_statement_non_reliance", "Non-Reliance on Previously Issued Financial Statements"),
    "5.01": ("change_in_control", "Changes in Control of Registrant"),
    "5.02": ("officer_or_director_change", "Departure of Directors or Certain Officers; Election of Directors"),
    "5.03": ("charter_or_bylaw_amendment", "Amendments to Articles of Incorporation or Bylaws"),
    "5.04": ("benefit_plan_trading_suspension", "Temporary Suspension of Trading Under Registrant's Employee Benefit Plans"),
    "5.05": ("code_of_ethics_change", "Amendments to the Registrant's Code of Ethics, or Waiver of a Provision of the Code of Ethics"),
    "5.06": ("shell_company_status_change", "Change in Shell Company Status"),
    "5.07": ("shareholder_vote", "Submission of Matters to a Vote of Security Holders"),
    "5.08": ("shareholder_nominations", "Shareholder Director Nominations"),
    "6.01": ("abs_informational_material", "ABS Informational and Computational Material"),
    "6.02": ("servicer_or_trustee_change", "Change of Servicer or Trustee"),
    "6.03": ("credit_enhancement_change", "Change in Credit Enhancement or Other External Support"),
    "6.04": ("required_distribution_failure", "Failure to Make a Required Distribution"),
    "6.05": ("abs_updating_disclosure", "Securities Act Updating Disclosure"),
    "6.06": ("abs_static_pool", "Static Pool"),
    "7.01": ("regulation_fd_disclosure", "Regulation FD Disclosure"),
    "8.01": ("other_event", "Other Events"),
    "9.01": ("exhibits", "Financial Statements and Exhibits"),
}
# Header ITEM INFORMATION lines carry titles, not numbers; map them back. The
# header's wording varies from the form's (found on 1,680 real filings), so
# the variants seen are listed too.
TITLE_VARIANTS = {
    "Material Modifications to Rights of Security Holders": "3.03",
    "Cost Associated with Exit or Disposal Activities": "2.05",
    "Shareholder Nominations Pursuant to Exchange Act Rule 14a-11": "5.08",
    "Regulation FD Disclosure": "7.01",
    "Asset-Backed Securities": "6.01",
    # Section 6 header titles. The header file gives these as numbers, a complete submission as
    # titles; checked against each other on 2008Q4 and 2020Q1 (2026-11-23). 6.03 and 6.01 by the form.
    "ABS Informational and Computational Material": "6.01",
    "Change of Servicer or Trustee": "6.02",
    "Change in Credit Enhancement or Other External Support": "6.03",
    "Failure to Make a Required Distribution": "6.04",
    "Securities Act Updating Disclosure": "6.05",
    "Static Pool": "6.06",
}
TITLE_VARIANTS["Departure of Directors or Principal Officers; Election of Directors; Appointment of Principal Officers"] = "5.02"
_TITLE_TO_ITEM = {}
for _code, (_t, _title) in ITEMS.items():
    _TITLE_TO_ITEM[re.sub(r"[^a-z]", "", _title.lower())[:40]] = _code
for _title, _code in TITLE_VARIANTS.items():
    _TITLE_TO_ITEM[re.sub(r"[^a-z]", "", _title.lower())[:40]] = _code
SKIP_FOR_MENTIONS = {"9.01"}     # an exhibit list is not a happening

# Form 8-K items BEFORE 2004-08-23 (whole numbers). Item 5 "Other Events"
# carried most news; Item 9 was Regulation FD from 2000 (and earnings, before
# Item 12 arrived in March 2003); Item 7 is the exhibit list. An old item is
# never read through the decimal map: "5" is not "5.02".
OLD_ITEMS = {
    "1": ("change_in_control", "Changes in Control of Registrant"),
    "2": ("acquisition_or_disposition", "Acquisition or Disposition of Assets"),
    "3": ("bankruptcy_or_receivership", "Bankruptcy or Receivership"),
    "4": ("auditor_change", "Changes in Registrant's Certifying Accountant"),
    "5": ("other_event", "Other Events"),
    "6": ("officer_or_director_change", "Resignations of Registrant's Directors"),
    "7": ("exhibits", "Financial Statements and Exhibits"),
    "8": ("fiscal_year_change", "Change in Fiscal Year"),
    "9": ("regulation_fd_disclosure", "Regulation FD Disclosure"),
    "10": ("code_of_ethics_change", "Amendments to the Registrant's Code of Ethics"),
    "11": ("benefit_plan_trading_suspension", "Temporary Suspension of Trading Under Employee Benefit Plans"),
    "12": ("results_of_operations", "Results of Operations and Financial Condition"),
}
OLD_SKIP_FOR_MENTIONS = {"7"}
_OLD_TITLE_TO_ITEM = {re.sub(r"[^a-z]", "", t.lower())[:40]: c for c, (_e, t) in OLD_ITEMS.items()}
DECIMAL_ITEMS_FROM = _dt.date(2004, 8, 23)


def item_from_title(title, day=None):
    """A header ITEM INFORMATION title -> its item code, in the numbering in force on `day`
    (before 2004-08-23 the whole-number items). Unknown titles come back as "?<title>".
    Found 2026-11-06 on 177 of 3,000 sampled filings: old titles were never mapped, the
    2004 wording of 5.02 was missing, and an empty ITEM INFORMATION line swallowed the
    next header line."""
    t = title.strip()
    tagged = re.fullmatch(r"<ITEMS>\s*(\d\.\d\d)", t)
    if tagged:
        return tagged.group(1)          # the header prints item 1.05 (2023 on) as its tag, not a title
    key = re.sub(r"[^a-z]", "", t.lower())[:40]
    if not key:
        return None
    maps = (_OLD_TITLE_TO_ITEM, _TITLE_TO_ITEM) if day is not None and day < DECIMAL_ITEMS_FROM else (_TITLE_TO_ITEM, _OLD_TITLE_TO_ITEM)
    for m in maps:
        if key in m:
            return m[key]
    for m in maps:
        hit = next((c for k, c in m.items() if key[:25] and k.startswith(key[:25])), None)
        if hit:
            return hit
    return "?" + t


def item_meaning(code):
    """(event_type, title, era) for an item code from either numbering."""
    if "." in code:
        etype, title = ITEMS.get(code, ("unknown_item", code))
        return etype, title, "decimal"
    etype, title = OLD_ITEMS.get(code, ("unknown_item", code))
    return etype, title, "pre-2004"


def _skip_item(code):
    return code in SKIP_FOR_MENTIONS or ("." not in code and code in OLD_SKIP_FOR_MENTIONS)


class _Text(html.parser.HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "td", "th"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "ix:header", "head"):
            self.skip += 1
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "ix:header", "head") and self.skip:
            self.skip -= 1
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(raw):
    raw = raw.replace("\ufeff", "")
    if not re.search(r"<(html|body|p|div|table)\b", raw[:5000], re.I):
        return re.sub(r"[ \t]+", " ", raw).strip()
    p = _Text()
    p.feed(raw)
    t = html.unescape("".join(p.out)).replace("\xa0", " ").replace("\ufeff", "")
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def _hdr(header, field):
    m = re.search(r"^\s*%s:\s*(.+)$" % re.escape(field), header, re.M)
    return m.group(1).strip() if m else None


def parse_submission(raw):
    """A complete submission (.txt) -> dict with header facts and documents."""
    hm = re.search(r"<SEC-HEADER>(.*?)</SEC-HEADER>", raw, re.S)
    if not hm:
        raise ValueError("not an EDGAR complete submission: no <SEC-HEADER>")
    header = hm.group(1)
    acc = re.search(r"<ACCEPTANCE-DATETIME>(\d{14})", raw)
    time_basis = "acceptance"
    if acc:
        local = _dt.datetime.strptime(acc.group(1), "%Y%m%d%H%M%S").replace(tzinfo=ET)
    else:
        # Submissions before about 2002 carry no acceptance time. Then the filing
        # is public at the END of the later of FILED AS OF DATE and the date on
        # the <SEC-HEADER> line (which can be a day after it), New York time:
        # late, never early.
        dates = [_hdr(header, "FILED AS OF DATE")]
        first = re.search(r"<SEC-HEADER>[^\n]*:\s*(\d{8})", raw)
        dates.append(first.group(1) if first else None)
        dates = [x for x in dates if x and re.fullmatch(r"\d{8}", x)]
        if not dates:
            raise ValueError("no ACCEPTANCE-DATETIME and no FILED AS OF DATE")
        local = _dt.datetime.strptime(max(dates), "%Y%m%d").replace(hour=23, minute=59, second=59, tzinfo=ET)
        time_basis = "filing_date_end_of_day"
    items = []
    day = local.date()
    for line in re.findall(r"^[ \t]*ITEM INFORMATION:[ \t]*(.*)$", header, re.M):
        code = item_from_title(line, day)
        if code:
            items.append(code)
    docs = []
    for block in re.findall(r"<DOCUMENT>(.*?)</DOCUMENT>", raw, re.S):
        typ = (re.search(r"<TYPE>([^\n<]+)", block) or [None, ""])[1].strip()
        fn = (re.search(r"<FILENAME>([^\n<]+)", block) or [None, ""])[1].strip()
        body = (re.search(r"<TEXT>(.*?)</TEXT>", block, re.S) or [None, ""])[1]
        docs.append({"type": typ, "filename": fn, "raw": body})
    return {
        "accession": _hdr(header, "ACCESSION NUMBER"),
        "form": _hdr(header, "CONFORMED SUBMISSION TYPE"),
        "company": _hdr(header, "COMPANY CONFORMED NAME"),
        "cik": str(int(_hdr(header, "CENTRAL INDEX KEY") or 0)) or None,
        "sic": (re.search(r"\[(\d{4})\]", _hdr(header, "STANDARD INDUSTRIAL CLASSIFICATION") or "") or [None, None])[1],
        "state_of_incorporation": _hdr(header, "STATE OF INCORPORATION"),
        "period": _hdr(header, "CONFORMED PERIOD OF REPORT"),
        "accepted_local": local.isoformat(),
        "published_at": local.astimezone(_dt.timezone.utc),
        "time_basis": time_basis,
        "items": items,
        "documents": docs,
    }


def _tag(text, name):
    m = re.search(r"^<%s>([^\n<]*)" % re.escape(name), text, re.M)
    return m.group(1).strip() if m else None


def parse_header_sgml(raw):
    """An `.hdr.sgml` header (tag per line: `<ITEMS>5.02`) -> the same dict as
    parse_submission, with no documents.

    **Time.** `<ACCEPTANCE-DATETIME>` is New York time when present. Headers
    before about 2002 lack it; then the filing is published at the END of the
    later of its filing date and the header's own date (the first line, which
    can be a day after the filing date) in New York: late, never early."""
    if "<SEC-HEADER>" not in raw:
        raise ValueError("not an EDGAR header: no <SEC-HEADER>")
    first = re.search(r"<SEC-HEADER>[^\n]*:\s*(\d{8})", raw)
    filer = re.search(r"<FILER>(.*?)</FILER>", raw, re.S)
    co = filer.group(1) if filer else raw
    acc = _tag(raw, "ACCEPTANCE-DATETIME")
    if acc:
        local = _dt.datetime.strptime(acc, "%Y%m%d%H%M%S").replace(tzinfo=ET)
        basis = "acceptance"
    else:
        dates = [d for d in (_tag(raw, "FILING-DATE"), first.group(1) if first else None) if d]
        if not dates:
            raise ValueError("header has neither ACCEPTANCE-DATETIME nor FILING-DATE")
        day = _dt.datetime.strptime(max(dates), "%Y%m%d")
        local = day.replace(hour=23, minute=59, second=59, tzinfo=ET)
        basis = "filing_date_end_of_day"
    cik = _tag(co, "CIK")
    sic = _tag(co, "ASSIGNED-SIC")
    return {
        "accession": _tag(raw, "ACCESSION-NUMBER"),
        "form": _tag(raw, "TYPE"),
        "company": _tag(co, "CONFORMED-NAME"),
        "cik": str(int(cik)) if cik else None,
        "sic": sic if sic and sic.isdigit() else None,
        "state_of_incorporation": _tag(co, "STATE-OF-INCORPORATION"),
        "period": _tag(raw, "PERIOD"),
        "accepted_local": local.isoformat(),
        "published_at": local.astimezone(_dt.timezone.utc),
        "time_basis": basis,
        "items": [i.strip() for i in re.findall(r"^<ITEMS>([^\n<]+)", raw, re.M)],
        "documents": [],
    }


_FIRST_ITEM = re.compile(r"\bItem\s+\d\.\d\d\b", re.I)
_SIGNATURES = re.compile(r"\n\s*SIGNATURES?\s*\n", re.I)


def strip_cover(body):
    """Drop the 8-K cover page (registrant box, check marks, Section 12(b) table)
    and the signature block. Measured need: with the cover left in, every pair
    of 8-Ks embedded at cosine ~0.73, because the boilerplate dominated."""
    m = _FIRST_ITEM.search(body)
    if m and re.search(r"securities\s+and\s+exchange\s+commission", body[:m.start()], re.I):     # a line break may fall inside the name
        body = body[m.start():]
    sig = _SIGNATURES.search(body)
    if sig:
        body = body[:sig.start()]
    return body.strip()


def filing_text(sub, strip=True):
    """The 8-K body (cover page stripped) plus every EX-99* exhibit, untruncated."""
    parts = []
    for d in sub["documents"]:
        t = d["type"].upper()
        if t.startswith("8-K") or t.startswith("EX-99"):
            text = html_to_text(d["raw"])
            if strip and t.startswith("8-K"):
                text = strip_cover(text)
            parts.append("=== %s %s ===\n%s" % (d["type"], d["filename"], text))
    return "\n\n".join(parts)


def filing_url(cik, accession):
    return "https://www.sec.gov/Archives/edgar/data/%s/%s/" % (int(cik), accession.replace("-", ""))


def _cache_path(accession):
    return os.path.join(textstore.root(), "cache", "sec", accession.replace("-", "") + ".txt.gz")


def ingest_submission(raw, index=None, keep_text=True):
    """Parse one complete submission and write its document and rule mentions.

    `index` is a spine.Index (optional): the filer resolves by CIK, never by name.
    Returns the document row written.
    """
    sub = parse_submission(raw)
    if not (sub["form"] or "").startswith("8-K"):
        raise ValueError("not an 8-K: %s" % sub["form"])
    return _store(sub, filing_text(sub), index=index, keep_text=keep_text)


def ingest_header(raw, index=None, not_before=None):
    """Store one 8-K from its header file alone (`<accession>.hdr.sgml`, ~1.5 KB):
    the document row and one rule mention per item, no text. The backfill path:
    200,000 historical 8-Ks as full submissions would be tens of GB, and the
    items, filer and time are all in the header. Text is fetched later, for the
    filings a label or a reader actually needs (the owner's rule: do not
    download what can be fetched when needed)."""
    sub = parse_header_sgml(raw)
    if not (sub["form"] or "").startswith("8-K"):
        raise ValueError("not an 8-K: %s" % sub["form"])
    return _store(_floor(sub, not_before), None, index=index, keep_text=False)


def ET_START(day):
    """Midnight at the start of `day` in New York, as UTC."""
    return _dt.datetime(day.year, day.month, day.day, tzinfo=ET).astimezone(_dt.timezone.utc)


def bound_to_index_day(sub, day):
    """The publication time held to the day SEC's daily index listed it."""
    return _floor(sub, ET_START(day))


def _floor(sub, not_before):
    """A filing is never public before the day SEC's daily index lists it. One
    2001 index listed an 8-K accepted in May 2000 (found 2026-11-04); its
    acceptance time would have shown it nine months early in a rewind."""
    if not_before is None:
        return sub
    end = not_before + _dt.timedelta(days=1, seconds=-1)
    if sub["published_at"] < not_before:
        # It predates its index day: public at some point that day, so the end
        # of it (late, never early).
        sub = dict(sub, published_at=end, time_basis="index_day")
    elif sub.get("time_basis") == "filing_date_end_of_day" and sub["published_at"] > end:
        # No acceptance time, and the header's own date (a later reprocessing
        # date in 2001) ran past the day the index listed it: it was public by
        # the end of that day. Found 2026-11-05: 4,171 10-K/10-Qs and 385 8-Ks
        # of 2001 dated weeks to eight months late.
        sub = dict(sub, published_at=end, time_basis="index_day")
    return sub


def ingest_submission_metadata(raw, index=None, not_before=None):
    """A complete submission stored like a header (items, filer, time; no text):
    the fallback for filings that have no .hdr.sgml file."""
    sub = parse_submission(raw)
    if not (sub["form"] or "").startswith("8-K"):
        raise ValueError("not an 8-K: %s" % sub["form"])
    return _store(_floor(sub, not_before), None, index=index, keep_text=False)


def _store(sub, text, index=None, keep_text=True):
    doc_id = "sec:" + sub["accession"]
    entity = None
    if index is not None:
        entity, _why = index.resolve(cik=sub["cik"])
    now = textstore._now()
    if keep_text and text is not None:
        path = _cache_path(sub["accession"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(text)
    exhibits = [d["type"] for d in sub["documents"] if d["type"].upper().startswith("EX-99")]
    doc = {
        "doc_id": doc_id, "source": SOURCE, "kind": sub["form"], "url": filing_url(sub["cik"], sub["accession"]),
        "title": "%s %s (items %s)" % (sub["company"], sub["form"], ", ".join(sub["items"])),
        "published_at": sub["published_at"], "recorded_at": now,
        "entity_ids": [entity] if entity else [], "language": "en",
        "chars": len(text) if text is not None else None,
        "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest() if text is not None else None,
        "raw_kept": bool(keep_text and text is not None),
        "meta": {"cik": sub["cik"], "company": sub["company"], "sic": sub["sic"],
                 "state_of_incorporation": sub.get("state_of_incorporation"), "items": sub["items"],
                 "exhibits": exhibits, "accepted_local": sub["accepted_local"], "period": sub["period"],
                 "time_basis": sub.get("time_basis", "acceptance"), "header_only": text is None},
    }
    textstore.append("documents", [doc])
    mentions = []
    for n, code in enumerate([i for i in sub["items"] if not _skip_item(i)], 1):
        etype, title, era = item_meaning(code)
        mentions.append({
            "mention_id": "%s#item%s" % (doc_id, code), "doc_id": doc_id, "source": SOURCE,
            "published_at": sub["published_at"], "recorded_at": now,
            "entity_id": entity, "entity_text": sub["company"], "entity_type": "company", "entity_role": "subject",
            "what": "%s filed an 8-K under %sitem %s (%s)." % (sub["company"], "pre-2004 " if era == "pre-2004" else "",
                                                                code, title),
            "event_type": etype, "modality": "announced", "happened_on": None,
            "evidence": "ITEM INFORMATION: %s" % title, "confidence": "high",
            "extractor": EXTRACTOR, "extractor_version": EXTRACTOR_VERSION,
        })
    textstore.append("mentions", mentions)
    return doc


# ---- network (isolated; not used by the tests) ------------------------------

def daily_index_url(day):
    q = (day.month - 1) // 3 + 1
    return "https://www.sec.gov/Archives/edgar/daily-index/%d/QTR%d/form.%s.idx" % (day.year, q, day.strftime("%Y%m%d"))


def json_index_url(day):
    q = (day.month - 1) // 3 + 1
    return "https://www.sec.gov/Archives/edgar/daily-index/%d/QTR%d/index.%s.json" % (day.year, q, day.strftime("%Y%m%d"))


def parse_json_index(body):
    """SEC's daily JSON index (`index.YYYYMMDD.json`, a list of {cik, companyName, formType, dateFiled, fileName})
    -> 8-K and 8-K/A rows, in the form index's shape. Since 2026-12-07 it is the only per-form daily list SEC
    publishes: form.*.idx, master.*.idx and crawler.*.idx stopped after 4 December."""
    import json as _json
    rows = _json.loads(body)
    if not isinstance(rows, list):
        raise ValueError("JSON daily index is not a list: the layout changed")
    out = [{"form": r["formType"], "company": (r.get("companyName") or "").strip(), "cik": str(r["cik"]),
            "path": r["fileName"]}
           for r in rows if isinstance(r, dict) and r.get("formType") in ("8-K", "8-K/A") and r.get("fileName")]
    if rows and not any(isinstance(r, dict) and "formType" in r for r in rows):
        raise ValueError("JSON daily index has %d rows but no formType: the layout changed" % len(rows))
    return out


def list_8k(day):
    """All 8-K and 8-K/A filings EDGAR indexed on one day: (cik, company, form, path).

    A day with no index file at all is a weekend or holiday ([]). A day SEC indexed in a form Kaiju cannot read is
    an error, never an empty day: from 2026-12-07 the missing form.*.idx made every weekday look like a holiday and
    the capture stored no 8-K for a week."""
    from .. import net
    names = quarter_files(day)
    ymd = day.strftime("%Y%m%d")
    if names is not None:
        stem = "form.%s.idx" % ymd
        if stem in names:
            url = daily_index_url(day)
        elif stem + ".gz" in names:
            url = daily_index_url(day) + ".gz"
        elif "index.%s.json" % ymd in names:
            body, _ = net.get(json_index_url(day))
            return parse_json_index(body)
        elif any(ymd in n for n in names):
            raise ValueError("SEC indexed %s (%s) but in no form Kaiju reads" % (
                day, ", ".join(sorted(n for n in names if ymd in n))))
        else:
            return []                    # no index that day: a weekend or holiday
    else:
        try:
            body, _ = net.get(json_index_url(day))
            return parse_json_index(body)
        except Exception:
            url = daily_index_url(day)   # the listing and the JSON both unreadable: the old file, or its error
    body, meta = net.get(url)
    if body is None:
        return []
    if url.endswith(".gz"):
        import gzip as _gz
        body = _gz.decompress(body)
    text = body.decode("latin-1") if isinstance(body, bytes) else body
    return parse_form_index(text)


_QUARTER = {}


def quarter_files(day):
    """The file names in one quarter's daily-index folder (cached), or None when
    the listing cannot be read. Older quarters hold `.idx.gz` only (2011), and
    a day with no file is a market holiday, not an error."""
    from .. import net
    import json as _json
    q = (day.month - 1) // 3 + 1
    key = (day.year, q)
    if key not in _QUARTER:
        try:
            body, _ = net.get("https://www.sec.gov/Archives/edgar/daily-index/%d/QTR%d/index.json" % key)
            _QUARTER[key] = {x["name"] for x in _json.loads(body)["directory"]["item"]}
        except Exception:
            return None
    return _QUARTER[key]


def header_url(path):
    """edgar/data/<cik>/<accession>.txt -> that filing's .hdr.sgml URL."""
    cik, fn = path.split("/")[2], path.rsplit("/", 1)[-1]
    acc = fn.replace(".txt", "")
    return "https://www.sec.gov/Archives/edgar/data/%s/%s/%s.hdr.sgml" % (cik, acc.replace("-", ""), acc)


def fetch_header(path):
    from .. import net
    body, _ = net.get(header_url(path))
    return body.decode("latin-1") if isinstance(body, bytes) else body


def parse_form_index(text):
    """A daily form index -> 8-K and 8-K/A rows. SEC pads every line with
    trailing spaces; the first version anchored on the path and parsed none of
    them, then reported "0 filings, ok" (2026-11-04). A day with 8-K rows that
    parses to nothing is now an error, never an empty day."""
    out, raw = [], 0
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("8-K"):
            raw += 1
            m = re.match(r"^(8-K(?:/A)?)\s+(.+?)\s+(\d+)\s+(\d{8})\s+(\S+)$", line)
            if m:
                out.append({"form": m.group(1), "company": m.group(2).strip(), "cik": m.group(3), "path": m.group(5)})
    if raw and not out:
        raise ValueError("form index has %d 8-K rows but none parsed: the layout changed" % raw)
    return out


def fetch_submission(path):
    """The complete submission text for an index path (edgar/data/<cik>/<accession>.txt)."""
    from .. import net
    body, _ = net.get("https://www.sec.gov/Archives/" + path)
    return body.decode("utf-8", "replace") if isinstance(body, bytes) else body


# Before 2026-11-06 a pre-August-2004 header title was matched against the DECIMAL titles
# first, so old items were stored as the decimal item with the same title (Item 5 "Other
# Events" as 8.01). Found by the segmenter review on 13 of 15 sampled pre-2004 filings.
# Each such code maps back one to one, because it came from a title both eras share.
OLD_FROM_WRONG_DECIMAL = {"8.01": "5", "9.01": "7", "7.01": "9", "4.01": "4", "5.01": "1", "2.02": "12",
                          "1.03": "3", "2.01": "2", "5.05": "10", "5.04": "11"}


def remap_items(items, day=None):
    """Repair an item list stored before 2026-11-06's fix (see item_from_title). A "?<title>"
    is mapped again. A swallowed "ITEM INFORMATION: <title>" is read as the title it holds.
    Another header field swallowed by an empty item line ("FILED AS OF DATE: ...") is
    dropped: that empty line named no item."""
    out = []
    old_era = day is not None and day < DECIMAL_ITEMS_FROM
    for it in items or []:
        if not it.startswith("?"):
            out.append(OLD_FROM_WRONG_DECIMAL.get(it, it) if old_era else it)
            continue
        t = it[1:].strip()
        if t.upper().startswith("ITEM INFORMATION:"):
            t = t.split(":", 1)[1]
        elif re.match(r"^[A-Z][A-Z ]+:", t):
            continue
        code = item_from_title(t, day)
        if code:
            out.append(code)
    return out
