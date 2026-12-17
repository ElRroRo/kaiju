"""The entity spine resolves by rule and never guesses.

Pure ASCII by project convention.
"""

import pytest

from kaiju import spine


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


SUB_CIPHER = {"cik": "1819989", "name": "Cipher Digital Inc.", "tickers": ["CIFR"], "exchanges": ["Nasdaq"],
              "sic": "6199", "stateOfIncorporation": "DE",
              "formerNames": [{"name": "Cipher Mining Inc."}, {"name": "Good Works Acquisition Corp."}],
              "addresses": {"business": {"city": "NEW YORK", "stateOrCountry": "NY", "zipCode": "10001"}}}
SUB_AMC = {"cik": "1514991", "name": "AMC Global Media Inc.", "tickers": ["AMCX"], "sic": "4841",
           "stateOfIncorporation": "DE", "formerNames": [{"name": "AMC Networks Inc."}],
           "addresses": {"business": {"city": "NEW YORK", "stateOrCountry": "NY", "zipCode": "10001"}}}


def rows():
    return [spine.company_from_submissions(SUB_CIPHER), spine.company_from_submissions(SUB_AMC)] + spine.institution_rows()


def test_former_names_resolve_to_the_same_cik():
    ix = spine.Index(rows())
    assert ix.resolve("Cipher Mining Inc.") == ("cik:1819989", "name_unique")
    assert ix.resolve("AMC Networks Inc.") == ("cik:1514991", "name_unique")


def test_identifiers_beat_names():
    ix = spine.Index(rows())
    assert ix.resolve("something else", cik="0001819989") == ("cik:1819989", "cik")
    assert ix.resolve(ticker="amcx") == ("cik:1514991", "ticker")


def test_institution_aliases():
    ix = spine.Index(rows())
    assert ix.resolve("FOMC")[0] == "inst:us-fed"
    assert ix.resolve("Trump administration")[0] == "inst:us-gov"
    assert ix.resolve("European Central Bank")[0] == "inst:ecb"


def test_unknown_or_ambiguous_names_stay_unresolved():
    ix = spine.Index(rows())
    assert ix.resolve("Totally Unknown Widgets LLC") == (None, "no_match")
    twin = dict(spine.company_from_submissions(SUB_AMC), entity_id="cik:999", cik="999", country="GB", tickers=[])
    ix2 = spine.Index(rows() + [twin])
    eid, why = ix2.resolve("AMC Global Media Inc.")
    assert eid is None and why.startswith("ambiguous")
    assert ix2.resolve("AMC Global Media Inc.", country="GB") == ("cik:999", "name+country")


def test_sector_and_country_from_the_filing():
    r = spine.company_from_submissions(SUB_AMC)
    assert r["country"] == "US" and r["sic"] == "4841" and r["sector"] == "Communications"


def test_save_and_reload():
    spine.save(rows())
    ix = spine.load_index()
    assert ix.resolve("Cipher Mining Inc.")[0] == "cik:1819989"


def test_seed_institutions_survive_when_only_companies_are_saved():
    spine.save([spine.company_from_submissions(SUB_CIPHER)])
    ix = spine.load_index()
    assert ix.resolve("Cipher Mining Inc.")[0] == "cik:1819989"
    assert ix.resolve_institution("Federal Reserve")[0] == "inst:us-fed"
    assert ix.resolve_institution("Department of Justice")[0] == "inst:doj"
