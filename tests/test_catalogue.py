import json

from kaiju import catalogue


def test_catalogue_version_is_one():
    assert catalogue.CATALOGUE_VERSION == "1"


def test_sec_8k_decimal_items_follow_plan_45():
    assert catalogue.classify("sec_8k", "8-K", {"items": ["2.02", "9.01"]}) == [
        {"code_system": "sec_8k", "code": "2.02", "kind": "earnings_reported", "family": "results"}
    ]
    assert catalogue.classify("sec_8k", "8-K", {"items": ["4.02"]}) == [
        {"code_system": "sec_8k", "code": "4.02", "kind": "non_reliance_restatement",
         "family": "accounting_restatement"}
    ]
    assert catalogue.classify("sec_8k", "8-K", {"items": ["1.03", "2.04"]}) == [
        {"code_system": "sec_8k", "code": "1.03", "kind": "bankruptcy_or_receivership", "family": "credit_distress"},
        {"code_system": "sec_8k", "code": "2.04", "kind": "obligation_accelerated", "family": "credit_distress"},
    ]
    assert catalogue.classify("sec_8k", "8-K", {"items": ["1.01", "1.02"]}) == [
        {"code_system": "sec_8k", "code": "1.01", "kind": "agreement_entered", "family": "agreement_unspecified"},
        {"code_system": "sec_8k", "code": "1.02", "kind": "agreement_ended", "family": "agreement_unspecified"},
    ]
    assert catalogue.classify("sec_8k", "8-K", {"items": ["6.03", "6.04", "6.01", "6.06"]}) == [
        {"code_system": "sec_8k", "code": "6.03", "kind": "credit_enhancement_changed", "family": "credit_distress"},
        {"code_system": "sec_8k", "code": "6.04", "kind": "required_payment_missed", "family": "credit_distress"},
        {"code_system": "sec_8k", "code": "6.01", "kind": "pool_materials", "family": "structured_pool"},
        {"code_system": "sec_8k", "code": "6.06", "kind": "pool_static_data", "family": "structured_pool"},
    ]
    assert catalogue.classify("sec_8k", "8-K", {"items": ["7.01", "8.01"]}) == [
        {"code_system": "sec_8k", "code": "7.01", "kind": "unspecified_disclosure", "family": "unspecified"},
        {"code_system": "sec_8k", "code": "8.01", "kind": "unspecified_disclosure", "family": "unspecified"},
    ]


def test_sec_8k_901_alone_and_empty_items():
    assert catalogue.classify("sec_8k", "8-K", {"items": ["9.01"]}) == [
        {"code_system": "sec_8k", "code": "9.01", "kind": "exhibits_only", "family": "unspecified"}
    ]
    assert catalogue.classify("sec_8k", "8-K", {"items": []}) == [
        {"code_system": "sec_8k", "code": "no_item", "kind": "unspecified_disclosure", "family": "unspecified"}
    ]


def test_sec_8k_pre2004_mapping_and_unmapped():
    got = catalogue.classify("sec_8k", "8-K", {"items": ["3", "7"], "accepted_local": "2002-05-01T12:00:00-04:00"})
    assert got == [
        {"code_system": "sec_8k_pre2004", "code": "1.03", "kind": "bankruptcy_or_receivership",
         "family": "credit_distress"}
    ]
    got_only7 = catalogue.classify("sec_8k", "8-K", {"items": ["7"], "accepted_local": "2002-05-01T12:00:00-04:00"})
    assert got_only7 == [
        {"code_system": "sec_8k_pre2004", "code": "9.01", "kind": "exhibits_only", "family": "unspecified"}
    ]
    got_unmapped = catalogue.classify("sec_8k", "8-K", {"items": ["15"], "accepted_local": "2002-05-01T12:00:00-04:00"})
    assert got_unmapped == [
        {"code_system": "sec_8k_pre2004", "code": "pre2004:15", "kind": "pre2004", "family": "pre2004"}
    ]


def test_meta_accepts_json_string():
    raw = json.dumps({"items": ["1.05"]})
    assert catalogue.classify("sec_8k", "8-K", raw) == [
        {"code_system": "sec_8k", "code": "1.05", "kind": "cyber_incident", "family": "incident"}
    ]


def test_non_sec_us_sources():
    assert catalogue.classify("federal_register", "Rule", {"action": "Interim final rule."}) == [
        {"code_system": "federal_register", "code": "rule_interim", "kind": "interim_final_rule",
         "family": "rulemaking_legislation"}
    ]
    assert catalogue.classify("federal_register", "Rule", {"action": "Emergency rule."}) == [
        {"code_system": "federal_register", "code": "rule_emergency", "kind": "emergency_rule",
         "family": "rulemaking_legislation"}
    ]
    assert catalogue.classify("federal_register", "Notice", {"action": "Notice of meeting."}) == [
        {"code_system": "federal_register", "code": "notice_meeting", "kind": "notice_meeting",
         "family": "rulemaking_legislation"}
    ]
    assert catalogue.classify("federal_register", "Presidential Document", {}) == [
        {"code_system": "federal_register", "code": "presidential_document", "kind": "presidential_action",
         "family": "rulemaking_legislation"}
    ]
    assert catalogue.classify("openfda", "recall_drug", {"classification": "Class I"}) == [
        {"code_system": "openfda", "code": "Class I", "kind": "recall_drug", "family": "product_safety"}
    ]
    assert catalogue.classify("doj_press", "press_release",
                              {"topic": [{"name": "Antitrust", "uuid": "1"}, {"name": "Financial Fraud", "uuid": "2"}]}) == [
        {"code_system": "doj_topic", "code": "Antitrust", "kind": "enforcement", "family": "enforcement_litigation"},
        {"code_system": "doj_topic", "code": "Financial Fraud", "kind": "enforcement", "family": "enforcement_litigation"},
    ]
    assert catalogue.classify("clinicaltrials", "trial_results", {}) == [
        {"code_system": "clinicaltrials", "code": "trial_results", "kind": "trial_results", "family": "clinical"}
    ]
    assert catalogue.classify("fed_text", "fomc_statement", {}) == [
        {"code_system": "fed_text", "code": "fomc_statement", "kind": "fomc_statement", "family": "policy_statement"}
    ]
    assert catalogue.classify("fdic_failures", "bank_failure", {}) == [
        {"code_system": "fdic", "code": "bank_failure", "kind": "bank_failure", "family": "credit_distress"}
    ]
    assert catalogue.classify("usgs_quakes", "earthquake", {"mag": 7.4}) == [
        {"code_system": "usgs", "code": "M7+", "kind": "earthquake", "family": "incident"}
    ]
    assert catalogue.classify("sec_periodic", "10-K", {}) == [
        {"code_system": "sec_periodic", "code": "10-K", "kind": "periodic_report", "family": "periodic"}
    ]
    assert catalogue.classify("yahoo_actions", "dividend", {}) == [
        {"code_system": "yahoo_actions", "code": "dividend", "kind": "distribution", "family": "shareholder_terms"}
    ]
    assert catalogue.classify("usitc_hts", "tariff_revision", {}) == [
        {"code_system": "usitc_hts", "code": "tariff_revision", "kind": "tariff_revision",
         "family": "rulemaking_legislation"}
    ]
    assert catalogue.classify("regulations", "reg_proposed_rule", {}) == [
        {"code_system": "regulations", "code": "proposed_rule", "kind": "proposed_rule",
         "family": "rulemaking_legislation"}
    ]
    assert catalogue.classify("courtlistener", "court_opinion", {"court_id": "scotus"}) == [
        {"code_system": "courtlistener", "code": "scotus", "kind": "opinion", "family": "enforcement_litigation"}
    ]


def test_every_8k_item_in_edgar_has_catalogue_entry():
    from kaiju.textsources import edgar
    for code in edgar.ITEMS:
        assert code in catalogue.SEC_8K_ITEMS
    for old_code in edgar.OLD_ITEMS:
        assert old_code in catalogue.SEC_8K_PRE2004_MAP
