"""The CIK -> LEI rule, on REAL recorded responses (tools/record_fixtures.py).

Pure ASCII by project convention.
"""

import copy

import pytest

from kaiju.resolve import lei_match, names

import json
import pathlib

FIXTURES = pathlib.Path(__file__).parent / 'fixtures' / 'resolve'


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding='ascii'))


@pytest.mark.parametrize("a, b", [
    ("NVIDIA CORP", "NVIDIA CORPORATION"),
    ("NVIDIA CORP/CA", "NVIDIA CORPORATION"),
    ("JPMORGAN CHASE & CO", "JPMORGAN CHASE & CO."),
    ("Apple Inc.", "APPLE INC"),
    ("FOO HLDGS INC", "Foo Holdings, Incorporated"),
    ("BAR L.L.C.", "Bar LLC"),
    ("THE COCA COLA CO", "COCA-COLA COMPANY"),
])
def test_names_that_are_one_name_normalize_together(a, b):
    assert names.norm(a) == names.norm(b)


@pytest.mark.parametrize("a, b", [
    ("NVIDIA CORP", "NVIDIA INTERNATIONAL INC"),
    ("JPMORGAN CHASE & CO", "JPMORGAN CHASE HOLDINGS LLC"),
    ("APPLE INC", "APPLE OPERATIONS INTERNATIONAL LTD"),
])
def test_different_names_stay_different(a, b):
    assert names.norm(a) != names.norm(b)


@pytest.mark.parametrize("ticker, lei, geo_key", [
    ("nvda", "549300S4KLFTLO7GSQ80", "postal_code"),
    ("aapl", "HWUPKR0MPOU8FGXBT394", "postal_code"),
    ("jpm", "8I5DZWZKVSZI1NUHU748", "city"),        # GLEIF HQ 10179, EDGAR 10017
])
def test_real_issuers_resolve_on_all_three_legs(ticker, lei, geo_key):
    d = fixture("lei_%s.json" % ticker)
    assert d["submissions"]["lei"] is None          # the field #10 assumed is empty
    r = lei_match.evaluate(lei_match.edgar_facts(d["submissions"]), d["gleif_candidates"])
    assert r["status"] == "matched"
    assert r["lei"] == lei
    assert r["decision"] == "rule"
    legs = r["evidence"]["legs"]
    assert legs["name"] and legs["jurisdiction"] and legs["geo"]
    assert geo_key in legs["geo"]
    assert legs["name"]["edgar"] == d["submissions"]["name"]   # current name cited


def test_near_misses_are_rejected_not_guessed():
    d = fixture("lei_jpm.json")
    r = lei_match.evaluate(lei_match.edgar_facts(d["submissions"]), d["gleif_candidates"])
    holdings = [c for c in r["candidates"] if "HOLDINGS" in c["legal_name"]]
    assert holdings and holdings[0]["legs_missing"] == ["name"]


def test_losing_any_one_leg_resolves_nothing():
    d = fixture("lei_nvda.json")
    for mutate in ("jurisdiction", "geo", "name"):
        sub = copy.deepcopy(d["submissions"])
        if mutate == "jurisdiction":
            sub["stateOfIncorporation"] = "NV"
        elif mutate == "geo":
            for a in sub["addresses"].values():
                a["zipCode"], a["city"] = "00000", "NOWHERE"
        else:
            sub["name"], sub["formerNames"] = "SOMETHING ELSE CORP", []
        r = lei_match.evaluate(lei_match.edgar_facts(sub), d["gleif_candidates"])
        assert r["status"] == "none", mutate
        assert r["lei"] is None


def test_two_passing_candidates_is_ambiguous():
    d = fixture("lei_nvda.json")
    twin = copy.deepcopy(d["gleif_candidates"][0])
    twin["id"] = "TWIN00000000000000XX"
    r = lei_match.evaluate(lei_match.edgar_facts(d["submissions"]),
                           d["gleif_candidates"] + [twin])
    assert r["status"] == "ambiguous" and r["lei"] is None


def test_edgar_lei_field_wins_when_populated():
    d = fixture("lei_nvda.json")
    sub = dict(d["submissions"], lei="549300S4KLFTLO7GSQ80")
    r = lei_match.evaluate(lei_match.edgar_facts(sub), [])
    assert r["status"] == "matched" and r["decision"] == "source"


def test_an_unavailable_jurisdiction_is_not_a_contradicted_one():
    d = fixture("lei_nvda.json")
    sub = copy.deepcopy(d["submissions"])
    sub["stateOfIncorporation"] = ""                 # EDGAR states none (Monster's case)
    r = lei_match.evaluate(lei_match.edgar_facts(sub), d["gleif_candidates"])
    assert r["status"] == "matched" and r["lei"] == "549300S4KLFTLO7GSQ80"
    assert r["evidence"]["legs"]["jurisdiction"] == lei_match.UNAVAILABLE
    assert r["candidates"][0]["legs_unavailable"] == ["jurisdiction"]
    sub["stateOfIncorporation"] = "NV"               # a stated, different state still rejects
    assert lei_match.evaluate(lei_match.edgar_facts(sub), d["gleif_candidates"])["status"] == "none"


# --- v2 (2026-10-08): the two issuers v1 could not resolve, on real responses ---

def _v2(ticker):
    d = fixture("lei_%s.json" % ticker)
    return d, lei_match.edgar_facts(d["submissions"]), d["gleif_candidates"] + d["gleif_by_lei"]


def test_amd_fails_geo_on_a_registered_agent_address_without_wikidata():
    d, facts, cands = _v2("amd")
    r = lei_match.evaluate(facts, cands)
    assert r["status"] == "none" and r["lei"] is None
    amd = [c for c in r["candidates"] if c["lei"] == "R2I72C950HOYXII45366"][0]
    assert amd["legs_missing"] == ["geo"]           # GLEIF holds only Wilmington, DE


def test_amd_resolves_when_wikidata_stands_in_for_geo():
    d, facts, cands = _v2("amd")
    assert d["wikidata_corroboration"] == {"R2I72C950HOYXII45366": "Q128896"}
    r = lei_match.evaluate(facts, cands, d["wikidata_corroboration"])
    assert r["status"] == "matched" and r["lei"] == "R2I72C950HOYXII45366"
    assert r["decision"] == "rule" and r["evidence"]["rule"] == "gleif_match_v2"
    legs = r["evidence"]["legs"]
    assert legs["name"] and legs["jurisdiction"] == "US-DE" and legs["geo"] is None
    assert legs["wikidata"]["qid"] == "Q128896"


def test_wikidata_never_rescues_a_wrong_name_or_a_contradicted_state():
    d, facts, cands = _v2("amd")
    for mutate in ("name", "jurisdiction"):
        sub = copy.deepcopy(d["submissions"])
        if mutate == "name":
            sub["name"], sub["formerNames"] = "SOMETHING ELSE INC", []
        else:
            sub["stateOfIncorporation"] = "NV"
        r = lei_match.evaluate(lei_match.edgar_facts(sub), cands, d["wikidata_corroboration"])
        assert r["status"] == "none", mutate


def test_tsmc_name_search_misses_its_record_but_the_lei_fetch_finds_it():
    d, facts, _ = _v2("tsm")
    assert "549300KB6NK5SBD14S87" not in {c["id"] for c in d["gleif_candidates"]}
    r = lei_match.evaluate(facts, d["gleif_candidates"])
    assert r["status"] == "none"


def test_tsmc_resolves_on_its_transliterated_name_and_city_in_country():
    d, facts, cands = _v2("tsm")
    r = lei_match.evaluate(facts, cands, d["wikidata_corroboration"])
    assert r["status"] == "matched" and r["lei"] == "549300KB6NK5SBD14S87"
    legs = r["evidence"]["legs"]
    assert legs["name"]["gleif"] == "Taiwan Semiconductor Manufacturing Company Limited"
    assert legs["jurisdiction"] == lei_match.UNAVAILABLE      # EDGAR states none
    assert legs["geo"] == {"city": "HSINCHU", "country": "TW", "gleif": "legalAddress",
                           "edgar": "business"}


def test_city_in_another_country_is_not_geo():
    d, _, cands = _v2("tsm")
    sub = copy.deepcopy(d["submissions"])
    for a in sub["addresses"].values():
        a["country"] = "Japan"
    rec = [c for c in cands if c["id"] == "549300KB6NK5SBD14S87"][0]
    assert lei_match.legs(lei_match.edgar_facts(sub), rec)["geo"] is None
