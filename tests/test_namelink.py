"""Entity name linking: seed institutions, SEC header entities, alias index,
structured and short-text resolution, and streaming store relink.

Pure ASCII by project convention.
"""

import datetime as dt
import json

import pytest

from kaiju import namelink, spine, textstore
from kaiju.textsources import clinicaltrials, congress, courtlistener, doj, edgar, fedreg, govinfo, openfda


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def _company(cik, name, aliases=None, tickers=None, sic=None, soi="DE", country="US", biz_state=None):
    addrs = []
    if biz_state:
        addrs.append({"kind": "business", "city": "CITY", "state": biz_state, "zip": "10001", "country": country})
    return {
        "entity_id": "cik:%s" % cik,
        "kind": "company",
        "name": name,
        "aliases": [name] + list(aliases or []),
        "cik": str(cik),
        "lei": None,
        "tickers": list(tickers or []),
        "exchanges": ["NYSE"] if tickers else [],
        "sic": sic,
        "sector": spine.SIC2_LABELS.get(sic[:2]) if sic else None,
        "state_of_incorporation": soi,
        "country": country,
        "addresses": json.dumps(addrs),
        "source": "sec_edgar",
    }


def _sample_companies():
    return [
        _company("78003", "PFIZER INC", tickers=["PFE"], sic="2834", biz_state="NY"),
        _company("875320", "VERTEX PHARMACEUTICALS INC / MA", tickers=["VRTX"], sic="2834", soi="MA", biz_state="MA"),
        _company("1806837", "Vertex, Inc.", tickers=["VERX"], sic="7372", biz_state="PA"),
        _company("14272", "BRISTOL MYERS SQUIBB CO", tickers=["BMY"], sic="2834", biz_state="NJ"),
        _company("40545", "GENERAL ELECTRIC CO", tickers=["GE"], sic="3724", soi="NY", biz_state="MA"),
        _company("10456", "BAXTER INTERNATIONAL INC", tickers=["BAX"], sic="3841", biz_state="IL"),
        _company("1800", "ABBOTT LABORATORIES", tickers=["ABT"], sic="2834", soi="IL", biz_state="IL"),
        _company("72971", "WELLS FARGO & COMPANY/MN", tickers=["WFC"], sic="6021", biz_state="CA"),
        _company("19617", "JPMORGAN CHASE & CO", tickers=["JPM"], sic="6021", biz_state="NY"),
        _company("1318605", "Tesla, Inc.", aliases=["Tesla Motors, Inc."], tickers=["TSLA"], sic="3711", biz_state="TX"),
        _company("1568139", "Bio-En Holdings Corp.", aliases=["Olivia, Inc."], sic="4911", biz_state="NV"),
        _company("926844", "Fuss Brands Corp.", aliases=["SOLUTIONS, INC."], sic="5961", biz_state="NY"),
        _company("100001", "REMEDY CORP", sic="7372", biz_state="CA"),
        _company("100002", "TARGET CORP", tickers=["TGT"], sic="5331", soi="MN", biz_state="MN"),
        _company("100003", "APPLE INC", tickers=["AAPL"], sic="3571", soi="CA", biz_state="CA"),
        _company("100004", "ACME WIDGETS INC", sic="3999", soi="OH", biz_state="OH"),
        _company("100005", "ACME WIDGETS CORP", sic="3999", soi="TX", biz_state="TX"),
        {
            "entity_id": "lei:TESTGO00000000000001",
            "kind": "company",
            "name": "GO P.L.C.",
            "aliases": ["GO P.L.C."],
            "cik": None,
            "lei": "TESTGO00000000000001",
            "tickers": [],
            "exchanges": [],
            "sic": None,
            "sector": None,
            "state_of_incorporation": None,
            "country": "MT",
            "addresses": "[]",
            "source": "xbrl_org",
        },
        _company("875045", "BIOGEN INC.", aliases=["BIOGEN IDEC INC."], tickers=["BIIB"], sic="2836", biz_state="MA"),
        _company("714655", "BIOGEN IDEC MA INC", aliases=["BIOGEN INC"], sic="2836", biz_state="MA"),
        _company("1066107", "EL PASO LLC", sic="4922", biz_state="TX"),
        _company("1788882", "Root, Inc.", sic="6331", biz_state="OH"),
        _company("1325118", "PARENT CO", sic="5960", biz_state="CA"),
        _company("1455768", "Renewable Fuel Corp", sic="2860", biz_state="CA"),
        _company("93751", "STATE STREET CORP", sic="6022", biz_state="MA"),
        _company("862831", "FINANCIAL INSTITUTIONS INC", sic="6021", biz_state="NY"),
        _company("1421981", "Peer To Peer Network", sic="7373", biz_state="CA"),
        _company("797510", "ASSET BACKED SECURITIES CORP", sic="6189", biz_state="NY"),
        _company("893955", "STUDENT LOAN CORP", sic="6141", biz_state="CT"),
    ]


def _sample_subs():
    return [
        {"parent_entity_id": "cik:10456", "name": "Baxter Healthcare Corporation", "source": "declared_ring1"},
        {"parent_entity_id": "cik:1800", "name": "Abbott Diabetes Care, Inc.", "source": "declared_ring1"},
    ]


def _index():
    return spine.Index(_sample_companies() + spine.institution_rows(), subsidiaries=_sample_subs())


# ---- 1. Seed institutions survive & agency/DOJ mapping -----------------------

def test_load_index_merges_seed_institutions_and_stored_wins():
    spine.save([_company("78003", "PFIZER INC", tickers=["PFE"], sic="2834")])
    ix = spine.load_index()
    assert ix.resolve(cik="78003")[0] == "cik:78003"
    assert ix.resolve_institution("Federal Reserve System")[0] == "inst:us-fed"
    assert ix.resolve_institution("Food and Drug Administration")[0] == "inst:fda"
    assert ix.resolve_institution("Environmental Protection Agency")[0] == "inst:epa"
    assert ix.resolve_institution("Consumer Financial Protection Bureau")[0] == "inst:cfpb"
    # Stored institution row wins on entity_id
    custom_fed = dict(spine.institution_rows()[0], name="Federal Reserve Custom", aliases=["Custom Fed Alias"])
    spine.save([custom_fed])
    ix2 = spine.load_index()
    assert ix2.rows["inst:us-fed"]["name"] == "Federal Reserve Custom"
    assert ix2.resolve_institution("Custom Fed Alias")[0] == "inst:us-fed"


def test_fedreg_maps_multiple_agencies_and_presidential_doc():
    ix = _index()
    res = namelink.link_document(
        "federal_register",
        "Airworthiness Directives; General Electric Company (GE) Turbofan Engines",
        {"agencies": ["Transportation Department", "Federal Aviation Administration"], "abstract": ""},
        ix,
        kind="Rule",
    )
    assert "inst:dot" in res["entity_ids"]
    assert "cik:40545" in res["entity_ids"]
    # Multiple distinct agencies on one document
    res2 = namelink.link_document(
        "federal_register",
        "Joint Rule on Banking Capital",
        {"agencies": ["Federal Reserve System", "Federal Deposit Insurance Corporation", "Comptroller of the Currency"],
         "abstract": ""},
        ix,
        kind="Rule",
    )
    assert set(["inst:us-fed", "inst:fdic", "inst:occ"]).issubset(set(res2["entity_ids"]))


def test_doj_maps_components_and_usao_district_into_meta():
    ix = _index()
    res = namelink.link_document(
        "doj_press",
        "Baxter Healthcare Corporation Agrees to Pay $18 Million",
        {"components": ["Civil Division", "USAO - Illinois, Northern", "Antitrust Division"],
         "teaser": "Baxter Healthcare Corporation settled claims in Chicago."},
        ix,
    )
    assert "inst:doj" in res["entity_ids"]
    assert "inst:doj-civil" in res["entity_ids"]
    assert "inst:doj-antitrust" in res["entity_ids"]
    assert "inst:doj-usao" in res["entity_ids"]
    assert "cik:10456" in res["entity_ids"]
    assert res["meta_updates"]["usao_districts"] == ["Illinois, Northern"]


# ---- 2. Missing SEC filers built from stored headers (no network) ------------

def test_sec_header_entity_rows_built_without_network():
    now = dt.datetime(2020, 5, 1, 12, 0, tzinfo=dt.timezone.utc)
    textstore.append("documents", [
        {
            "doc_id": "sec:0001-19-000001", "source": "sec_8k", "kind": "8-K",
            "url": "https://sec.gov/1", "title": "OLD NAME INC 8-K",
            "published_at": dt.datetime(2019, 1, 10, 12, 0, tzinfo=dt.timezone.utc),
            "recorded_at": now, "entity_ids": [], "language": "en", "chars": 10,
            "content_hash": "a", "raw_kept": False,
            "meta": {"cik": "999001", "company": "OLD NAME INC", "sic": "2834", "state_of_incorporation": "DE"},
        },
        {
            "doc_id": "sec:0001-20-000002", "source": "sec_8k", "kind": "8-K",
            "url": "https://sec.gov/2", "title": "NEW NAME INC 8-K",
            "published_at": dt.datetime(2020, 1, 10, 12, 0, tzinfo=dt.timezone.utc),
            "recorded_at": now, "entity_ids": [], "language": "en", "chars": 10,
            "content_hash": "b", "raw_kept": False,
            "meta": {"cik": "999001", "company": "NEW NAME INC", "sic": "2834", "state_of_incorporation": "DE"},
        },
    ])
    con = textstore.view(events=False)
    rows = spine.sec_header_entity_rows(con)
    assert len(rows) == 1
    r = rows[0]
    assert r["entity_id"] == "cik:999001"
    assert r["name"] == "NEW NAME INC"
    assert set(r["aliases"]) == {"OLD NAME INC", "NEW NAME INC"}
    assert r["sic"] == "2834" and r["state_of_incorporation"] == "DE" and r["country"] == "US"
    assert r["source"] == "sec_header"


# ---- 3. Alias index: structured fields (openFDA, ClinicalTrials) -------------

def test_structured_company_resolution_and_guards():
    ix = _index()
    # Slash-space EDGAR suffix fixed: VERTEX PHARMACEUTICALS INC / MA
    assert ix.resolve_company("Vertex Pharmaceuticals Incorporated", sic_prefixes=("28", "38"))[0] == "cik:875320"
    # Suffix-stripped core for distinctive name
    assert ix.resolve_company("Pfizer", sic_prefixes=("28", "38"))[0] == "cik:78003"
    assert ix.resolve_company("Bristol-Myers Squibb", sic_prefixes=("28", "38"))[0] == "cik:14272"
    # Declared subsidiary maps to parent
    assert ix.resolve_company("Baxter Healthcare Corporation", sic_prefixes=("28", "38"))[0] == "cik:10456"
    # Current name beats former name of old pre-merger entity (Biogen)
    assert ix.resolve_company("Biogen", sic_prefixes=("28", "38"))[0] == "cik:875045"
    # Short 2-char core blocked: G.O. Corporation must NOT match GO P.L.C.
    eid, why = ix.resolve_company("G.O. Corporation", state="CA", country="United States", sic_prefixes=("28", "38"))
    assert eid is None and why.startswith("blocked_")
    # Common word + wrong industry blocked: Remedy must NOT match software REMEDY CORP on clinicaltrials
    eid, why = ix.resolve_company("Remedy", sic_prefixes=("28", "38"))
    assert eid is None and why.startswith("blocked_")
    # Ambiguous multi-company core disambiguated by state, else stays unlinked
    eid_none, why_amb = ix.resolve_company("Acme Widgets")
    assert eid_none is None and why_amb == "ambiguous:2"
    eid_oh, rule_oh = ix.resolve_company("Acme Widgets", state="OH")
    assert eid_oh == "cik:100004" and "state" in rule_oh


def test_openfda_dba_and_clinicaltrials_parent_phrases():
    ix = _index()
    res_fda = namelink.link_document(
        "openfda",
        "Baxter Healthcare Corp. - Deerfield: IV pump",
        {"firm": "Baxter Healthcare Corporation - Deerfield", "state": "IL", "country": "United States"},
        ix,
        kind="recall_device",
    )
    assert res_fda["entity_ids"] == ["cik:10456"]

    res_ct = namelink.link_document(
        "clinicaltrials",
        "Wyeth is now a wholly owned subsidiary of Pfizer: Phase 3 trial",
        {"sponsor": "Wyeth is now a wholly owned subsidiary of Pfizer", "sponsor_class": "INDUSTRY"},
        ix,
        kind="trial_registered",
    )
    assert res_ct["entity_ids"] == [] and res_ct["reasons"]["parent_phrase_undated"] == 1     # the phrase has no date


# ---- 4. Short-text extraction strict rules -----------------------------------

def test_short_text_rules_and_false_positive_guards():
    ix = _index()
    # Corporate form exact & former name
    ms, _ = namelink.extract_companies(ix, "Tesla Motors, Inc.; Grant of Petition for Temporary Exemption")
    assert [m["entity_id"] for m in ms] == ["cik:1318605"]

    # Explicit exchange ticker
    ms, _ = namelink.extract_companies(ix, "Settlement announced with bank (NYSE: JPM) today")
    assert [m["entity_id"] for m in ms] == ["cik:19617"]

    # Ticker in brackets must NOT fire on agency acronyms like (DOE) or unrelated caps
    ms, _ = namelink.extract_companies(ix, "Department of Energy (DOE) issues guidance on (GE) turbines without name")
    assert ms == []
    ms2, _ = namelink.extract_companies(ix, "Airworthiness Directives; General Electric Company (GE) Engines")
    assert [m["entity_id"] for m in ms2] == ["cik:40545"]

    # Left-boundary guard: NEVER slice inside a proper-noun company name!
    ms, rej = namelink.extract_companies(ix, "State of Texas v. Lola Olivia, Inc.")
    assert ms == []
    ms, rej = namelink.extract_companies(ix, "NO LIMIT MORTGAGE SOLUTIONS, INC. v. Smith")
    assert ms == []

    # Common word alone never links
    ms, rej = namelink.extract_companies(ix, "Target of Bank Fraud Investigation Sold Apple Cider in Ohio")
    assert ms == []

    # Multi-word distinctive core + industry signal links
    ms, _ = namelink.extract_companies(
        ix, "Wells Fargo Agrees to Pay $3 Billion to Resolve Bank Fraud Charges"
    )
    assert [m["entity_id"] for m in ms] == ["cik:72971"]

    # Multi-word core WITHOUT second signal does NOT link and is counted
    ms, rej = namelink.extract_companies(ix, "Ceremony held near Wells Fargo yesterday")
    assert ms == []
    assert rej.get("blocked_no_second_signal", 0) >= 1
    # Building/place name containing company name does NOT slice into it
    ms, _ = namelink.extract_companies(ix, "Ceremony Held Near Wells Fargo Plaza Yesterday")
    assert ms == []

    # Real-world failure-mode regressions caught on DOJ dry-run:
    # 1. City name "El Paso" in Texas USAO release must not match EL PASO LLC
    ms, _ = namelink.extract_companies(ix, "In El Paso today, a federal judge sentenced a man.", states={"TX"})
    assert ms == []
    # 2. "&" inside a longer company name must not slice to "Root Inc."
    ms, _ = namelink.extract_companies(ix, "Former CEO of Kellogg, Brown & Root Inc. sentenced")
    assert ms == []
    ms, _ = namelink.extract_companies(ix, "Employee of Kellogg Brown and Root Inc. sentenced")
    assert ms == []
    # 3. Generic "Parent Company" must not match PARENT CO
    ms, _ = namelink.extract_companies(ix, "Monitor appointed to oversee the Parent Company Volkswagen")
    assert ms == []
    # 4. Generic industry / street phrases must not match via core+industry
    ms, _ = namelink.extract_companies(ix, "Renewable Fuel Trader Pleads Guilty to Pipeline Conspiracy")
    assert ms == []
    ms, _ = namelink.extract_companies(ix, "Bank Robbery Near State Street in Ravenna")
    assert ms == []
    ms, _ = namelink.extract_companies(ix, "Man Charged with Defrauding Other Financial Institutions")
    assert ms == []
    ms, _ = namelink.extract_companies(ix, "Cyber Crime via Peer-to-Peer Network Software")
    assert ms == []
    ms, _ = namelink.extract_companies(ix, "The Dodd-Frank Act Impact on Asset-Backed Securities")
    assert ms == []
    ms, _ = namelink.extract_companies(ix, "Consumer Financial Protection Rule on Student Loan Debt")
    assert ms == []


# ---- 5. Streaming relink command (dry-run + real append, nothing deleted) ----

def test_streaming_relink_dry_run_and_apply(tmp_path):
    import sys
    import os
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    from tools import link_entities

    spine.save(_sample_companies())
    # Seed a few unlinked docs across sources
    rec_t = dt.datetime(2020, 6, 1, 12, 0, tzinfo=dt.timezone.utc)
    openfda.ingest([("drug", {
        "recall_number": "D-0001-2020", "report_date": "20200311",
        "recalling_firm": "Pfizer", "product_description": "Tablets",
        "reason_for_recall": "Labeling", "classification": "Class II",
        "status": "Ongoing", "state": "NY", "country": "United States",
    })], index=None)
    fedreg.ingest([{
        "document_number": "2020-00001", "title": "Airworthiness Directives; General Electric Company (GE) Engines",
        "type": "Rule", "publication_date": "2020-03-11",
        "agencies": [{"name": "Transportation Department"}, {"name": "Federal Aviation Administration"}],
        "html_url": "https://federalregister.gov/d/2020-00001", "abstract": "Applies to GE engines.",
    }], index=None)
    doj.ingest([{
        "uuid": "u-1", "title": "Wells Fargo Agrees to Pay $3 Billion for Bank Fraud",
        "teaser": "The bank settled fraud allegations.", "date": str(doj.epoch_for(dt.date(2020, 3, 11))),
        "url": "https://www.justice.gov/u-1", "component": [{"name": "USAO - California, Central"}],
    }], index=None)

    # Dry run writes nothing
    before_parts = len([f for f in os.listdir(os.path.join(textstore.root(), "documents")) if f.endswith(".parquet")])
    dry = link_entities.relink(dry_run=True, chunk=2, compact=False)
    after_dry_parts = len([f for f in os.listdir(os.path.join(textstore.root(), "documents")) if f.endswith(".parquet")])
    assert after_dry_parts == before_parts
    assert dry["sources"]["openfda"]["docs_changed"] == 1
    assert dry["sources"]["federal_register"]["docs_changed"] == 1
    assert dry["sources"]["doj_press"]["docs_changed"] == 1

    # Real run appends newer rows, deletes nothing, writes sample TSVs
    samples_dir = str(tmp_path / "samples")
    res = link_entities.relink(dry_run=False, chunk=2, compact=False, samples_dir=samples_dir)
    con = textstore.view(events=False)
    # Nothing deleted: raw_documents has both old and new rows
    assert con.execute("SELECT count(*) FROM raw_documents").fetchone()[0] == 6
    assert con.execute("SELECT count(*) FROM docs").fetchone()[0] == 3
    by_id = {r[0]: (r[1], json.loads(r[2])) for r in con.execute("SELECT doc_id, entity_ids, meta FROM docs").fetchall()}
    assert by_id["openfda:drug:D-0001-2020"][0] == ["cik:78003"]
    assert set(by_id["fedreg:2020-00001"][0]) == {"inst:dot", "cik:40545"}
    assert set(by_id["doj:u-1"][0]) == {"inst:doj", "inst:doj-usao", "cik:72971"}
    assert by_id["doj:u-1"][1]["usao_districts"] == ["California, Central"]
    # Mentions updated too
    m_by_id = {r[0]: (r[1], r[2]) for r in con.execute("SELECT doc_id, entity_id, entities FROM mentions").fetchall()}
    assert m_by_id["openfda:drug:D-0001-2020"][0] == "cik:78003"
    assert "cik:72971" in m_by_id["doj:u-1"][1]
    assert os.path.isfile(os.path.join(samples_dir, "openfda.tsv"))
    assert os.path.isfile(os.path.join(samples_dir, "doj_press.tsv"))


def test_a_name_is_not_an_identity_across_time():
    import datetime as dt
    from kaiju import namelink, spine
    rows = list(spine.institution_rows()) + [
        {"entity_id": "cik:1", "kind": "company", "name": "Organon & Co.", "aliases": [], "cik": "1", "lei": None, "tickers": [],
         "exchanges": [], "sic": "2834", "sector": None, "state_of_incorporation": "DE", "country": "US", "addresses": None},
    ]
    idx = spine.Index(rows)
    idx.life = {"cik:1": (dt.date(2021, 3, 1), dt.date(2023, 1, 1))}
    meta = {"firm": "Organon & Co.", "state": "NJ", "country": "United States"}

    def ids(day, m=meta):
        return namelink.link_document("openfda", "x", m, idx, kind="recall_drug", when=day)
    assert ids(dt.date(2022, 1, 1))["entity_ids"] == ["cik:1"]
    early = ids(dt.date(2009, 1, 1))
    assert early["entity_ids"] == [] and early["primary_entity_id"] is None and early["reasons"]["before_first_filing"] == 1
    assert ids(dt.date(2026, 1, 1))["entity_ids"] == ["cik:1"]                   # private now, same company
    assert namelink.out_of_time(idx, "cik:1", "company_core", dt.date(2026, 1, 1)) == "after_last_filing"
    assert namelink.out_of_time(idx, "cik:1", "cik", dt.date(1999, 1, 1)) is None
    assert namelink.out_of_time(idx, "cik:1", "company_sub_exact", dt.date(2010, 1, 1)) == "subsidiary_undated"
    assert namelink.out_of_time(idx, "cik:1", "parent_phrase:company_exact", dt.date(2022, 1, 1)) == "parent_phrase_undated"
    idx.life = {"cik:1": (dt.date(2004, 9, 1), dt.date(2023, 1, 1))}        # the store begins in 2003-04
    assert ids(dt.date(2003, 1, 1))["entity_ids"] == ["cik:1"]


def test_a_different_corporate_form_is_a_different_company_and_a_place_is_not_one():
    from kaiju import namelink
    assert namelink._form("Edwards Lifesciences, LLC") == "llc" and namelink._form("SMITH & NEPHEW PLC") == "abroad"
    assert namelink._form("Teleflex Inc.") == "corp" and namelink._form("Medtronic") is None
    assert namelink._form("Biomerieux S.A.") == "abroad" and namelink._form("Foo L.L.C.") == "llc"
    assert namelink._PLACE_HEAD.search("Highlands Rehabilitation Hospital of ")
    assert not namelink._PLACE_HEAD.search("Application of ") and not namelink._PLACE_HEAD.search("settlement with ")


def test_a_subsidiary_named_in_free_text_is_refused_before_its_list_begins():
    import datetime as dt
    from kaiju import namelink, spine
    rows = list(spine.institution_rows()) + [
        {"entity_id": "cik:1", "kind": "company", "name": "Parentco Holdings Inc", "aliases": [], "cik": "1",
         "lei": None, "tickers": [], "exchanges": [], "sic": "2834", "sector": None, "state_of_incorporation": "DE",
         "country": "US", "addresses": json.dumps([{"state": "TX"}])}]
    idx = spine.Index(rows, subsidiaries=[{"parent_entity_id": "cik:1", "name": "Zylox Therapeutics LLC"}])
    multi, _ = namelink._multi_core_map(idx)
    assert multi["ZYLOX THERAPEUTICS"] == ("cik:1", True)
    assert namelink.out_of_time(idx, "cik:1", "text_core_sub+state", dt.date(2012, 5, 1)) == "subsidiary_undated"
    found, _ = namelink.extract_companies(idx, "Agreement with Zylox Therapeutics", states={"TX"})
    assert [f["rule"] for f in found] == ["text_core_sub+state"]


def test_a_date_only_document_keeps_its_new_york_day():
    import datetime as dt
    from kaiju import namelink
    end_of_day = dt.datetime(2024, 1, 1, 4, 59)          # 31 Dec 2023, 23:59 in New York, stored in UTC
    assert namelink.ny_day(end_of_day) == dt.date(2023, 12, 31)
    assert namelink.out_of_time(None, "cik:1", "company_core_sub", end_of_day) == "subsidiary_undated"
    assert namelink.ny_day(dt.date(2020, 1, 1)) == dt.date(2020, 1, 1)


def test_a_refused_link_does_not_survive_on_the_mentions():
    from tools import link_entities
    spine.save(_sample_companies())
    openfda.ingest([("drug", {
        "recall_number": "D-0001-2020", "report_date": "20200311", "recalling_firm": "Pfizer", "product_description": "Tablets",
        "reason_for_recall": "Labeling", "classification": "Class II", "status": "Ongoing", "state": "NY", "country": "United States",
    })], index=None)
    link_entities.relink(chunk=2, compact=False)
    q = "SELECT entity_id, entities FROM mentions"
    assert textstore.view(events=False).execute(q).fetchall() == [("cik:78003", ["cik:78003"])]
    idx = spine.load_index()
    idx.life = {"cik:78003": (__import__("datetime").date(2021, 1, 1), __import__("datetime").date(2026, 1, 1))}
    link_entities.relink(chunk=2, compact=False, index=idx)
    assert textstore.view(events=False).execute(q).fetchall() == [(None, None)]
