"""Catalogue v1: publisher codes -> (code_system, code, kind, family).

Snapshot plan v2 section 4.5. The catalogue is a versioned data table, not a
branching chain of ad-hoc rules: changing it bumps CATALOGUE_VERSION, and every
derived skeleton row records the version that produced it.

Two design rules from section 4.5 hold throughout:

- Codes describe filings, kept separate from the 11 sentence groups of rule v3.
- A code that does not settle what happened stays `unspecified` (or
  `agreement_unspecified` for 1.01/1.02) and waits for a reader.

Pure ASCII by project convention.
"""

import datetime as _dt
import json
import re

from .cohorts import SIC2_LABELS
from .textsources import edgar

CATALOGUE_VERSION = "1"

# SEC Form 8-K decimal items (in force since 2004-08-23, SEC Release 33-8400,
# plus Section 6 ABS items and 1.04/1.05/5.06/5.07/5.08 added later).
SEC_8K_ITEMS = {
    "1.01": ("agreement_entered", "agreement_unspecified"),
    "1.02": ("agreement_ended", "agreement_unspecified"),
    "1.03": ("bankruptcy_or_receivership", "credit_distress"),
    "1.04": ("mine_safety", "incident"),
    "1.05": ("cyber_incident", "incident"),
    "2.01": ("acquisition_or_disposal", "deal"),
    "2.02": ("earnings_reported", "results"),
    "2.03": ("obligation_created", "financing"),
    "2.04": ("obligation_accelerated", "credit_distress"),
    "2.05": ("exit_costs", "restructuring_impairment"),
    "2.06": ("impairment", "restructuring_impairment"),
    "3.01": ("listing_notice", "listing"),
    "3.02": ("unregistered_shares_sold", "financing"),
    "3.03": ("holder_rights_changed", "shareholder_terms"),
    "4.01": ("auditor_change", "people_governance"),
    "4.02": ("non_reliance_restatement", "accounting_restatement"),
    "5.01": ("change_of_control", "deal"),
    "5.02": ("officers_and_directors", "people_governance"),
    "5.03": ("charter_changed", "shareholder_terms"),
    "5.04": ("plan_blackout", "people_governance"),
    "5.05": ("ethics_code", "people_governance"),
    "5.06": ("shell_status_ends", "deal"),
    "5.07": ("shareholder_vote", "people_governance"),
    "5.08": ("shareholder_nominations", "people_governance"),
    "6.01": ("pool_materials", "structured_pool"),
    "6.02": ("servicer_or_trustee_change", "structured_pool"),
    "6.03": ("credit_enhancement_changed", "credit_distress"),
    "6.04": ("required_payment_missed", "credit_distress"),
    "6.05": ("pool_updating_disclosure", "structured_pool"),
    "6.06": ("pool_static_data", "structured_pool"),
    "7.01": ("unspecified_disclosure", "unspecified"),
    "8.01": ("unspecified_disclosure", "unspecified"),
    "9.01": ("exhibits_only", "unspecified"),
}

# SEC Release 33-8400 concordance from pre-2004-08-23 whole-number Form 8-K
# items to their decimal successors. Emitted with code_system="sec_8k_pre2004"
# so callers can distinguish the two reporting regimes.
SEC_8K_PRE2004_MAP = {
    "1": "5.01",
    "2": "2.01",
    "3": "1.03",
    "4": "4.01",
    "5": "8.01",
    "6": "5.02",
    "7": "9.01",
    "8": "5.03",
    "9": "7.01",
    "10": "5.05",
    "11": "5.04",
    "12": "2.02",
}

# Shock codes exempt from the 1-year new-code warm-up filter (section 4.2).
SHOCK_CODES = frozenset({
    "1.03", "1.04", "1.05", "2.04", "4.02", "6.03", "6.04",
    "bank_failure", "Class I", "rule_emergency", "M7+",
})

# Direct (source, lowercase_kind) -> (code_system, code, kind, family) table.
SOURCE_KIND_TABLE = {
    "sec_periodic": {
        "10-k": ("sec_periodic", "10-K", "periodic_report", "periodic"),
        "10-k/a": ("sec_periodic", "10-K", "periodic_report", "periodic"),
        "10-q": ("sec_periodic", "10-Q", "periodic_report", "periodic"),
        "10-q/a": ("sec_periodic", "10-Q", "periodic_report", "periodic"),
    },
    "yahoo_actions": {
        "dividend": ("yahoo_actions", "dividend", "distribution", "shareholder_terms"),
        "split": ("yahoo_actions", "split", "split", "shareholder_terms"),
    },
    "clinicaltrials": {
        "trial_registered": ("clinicaltrials", "trial_registered", "trial_registered", "clinical"),
        "trial_results": ("clinicaltrials", "trial_results", "trial_results", "clinical"),
    },
    "fed_text": {
        "fomc_statement": ("fed_text", "fomc_statement", "fomc_statement", "policy_statement"),
        "fomc_minutes": ("fed_text", "fomc_minutes", "fomc_minutes", "policy_statement"),
        "fomc_transcript": ("fed_text", "fomc_transcript", "fomc_transcript", "policy_statement"),
        "beige_book": ("fed_text", "beige_book", "beige_book", "policy_statement"),
        "monetary_release": ("fed_text", "monetary_release", "monetary_release", "policy_statement"),
        "speech": ("fed_text", "speech", "speech", "policy_statement"),
        "press_release": ("fed_text", "press_release", "press_release", "policy_statement"),
    },
    "fdic_failures": {
        "bank_failure": ("fdic", "bank_failure", "bank_failure", "credit_distress"),
    },
    # the publisher's own category, as the page files it
    "fed_press": {
        "monetary": ("fed_press", "monetary", "fed_monetary_release", "policy_statement"),
        "banking_regulation": ("fed_press", "banking_regulation", "fed_regulation_release", "policy_statement"),
        "enforcement": ("fed_press", "enforcement", "fed_enforcement", "enforcement_litigation"),
        "orders": ("fed_press", "orders", "fed_order", "rulemaking_legislation"),
        "other": ("fed_press", "other", "fed_other_release", "policy_statement"),
    },
    "fdic_press": {
        "press_release": ("fdic_press", "press_release", "fdic_release", "policy_statement"),
        "joint_release": ("fdic_press", "joint_release", "fdic_joint_release", "policy_statement"),
    },
    "treasury_press": {
        "press_release": ("treasury_press", "press_release", "treasury_release", "policy_statement"),
        "readout": ("treasury_press", "readout", "treasury_readout", "policy_statement"),
        "statement_or_remarks": ("treasury_press", "statement_or_remarks", "treasury_remarks", "policy_statement"),
    },
    "fda_press": {
        "press_release": ("fda_press", "press_release", "fda_release", "policy_statement"),
        "statement": ("fda_press", "statement", "fda_statement", "policy_statement"),
        "roundup": ("fda_press", "roundup", "fda_roundup", "policy_statement"),
    },
    "fdic_failed_banks": {
        "bank_failure": ("fdic", "bank_failure", "bank_failure", "credit_distress"),
    },
    "govinfo": {
        "bills": ("govinfo", "BILLS", "bill", "rulemaking_legislation"),
        "plaw": ("govinfo", "PLAW", "public_law", "rulemaking_legislation"),
        "chrg": ("govinfo", "CHRG", "hearing", "rulemaking_legislation"),
        "crpt": ("govinfo", "CRPT", "committee_report", "rulemaking_legislation"),
        "crec": ("govinfo", "CREC", "congressional_record", "rulemaking_legislation"),
        "erp": ("govinfo", "ERP", "economic_report", "rulemaking_legislation"),
        "gaoreports": ("govinfo", "GAOREPORTS", "gao_report", "rulemaking_legislation"),
        "govpub": ("govinfo", "GOVPUB", "government_publication", "rulemaking_legislation"),
        "gpo": ("govinfo", "GPO", "government_publication", "rulemaking_legislation"),
    },
    "congress": {
        "hr": ("congress", "HR", "bill_stage", "rulemaking_legislation"),
        "s": ("congress", "S", "bill_stage", "rulemaking_legislation"),
        "hjres": ("congress", "HJRES", "bill_stage", "rulemaking_legislation"),
        "sjres": ("congress", "SJRES", "bill_stage", "rulemaking_legislation"),
        "hconres": ("congress", "HCONRES", "bill_stage", "rulemaking_legislation"),
        "sconres": ("congress", "SCONRES", "bill_stage", "rulemaking_legislation"),
        "hres": ("congress", "HRES", "bill_stage", "rulemaking_legislation"),
        "sres": ("congress", "SRES", "bill_stage", "rulemaking_legislation"),
    },
    "usitc_hts": {
        "tariff_revision": ("usitc_hts", "tariff_revision", "tariff_revision", "rulemaking_legislation"),
    },
    "regulations": {
        "reg_rule": ("regulations", "rule", "final_rule", "rulemaking_legislation"),
        "reg_proposed_rule": ("regulations", "proposed_rule", "proposed_rule", "rulemaking_legislation"),
        "reg_notice": ("regulations", "notice", "notice", "rulemaking_legislation"),
        "reg_supporting_and_related_material": ("regulations", "supporting", "supporting_material",
                                                "rulemaking_legislation"),
    },
}

# Fallback (code_system, default_code, default_kind, family) when a source has
# a uniform family or a kind not listed explicitly above.
SOURCE_DEFAULTS = {
    "sec_periodic": ("sec_periodic", None, "periodic_report", "periodic"),
    "yahoo_actions": ("yahoo_actions", None, "corporate_action", "shareholder_terms"),
    "clinicaltrials": ("clinicaltrials", None, "trial_event", "clinical"),
    "fed_text": ("fed_text", "release", "release", "policy_statement"),
    "fdic_failures": ("fdic", "bank_failure", "bank_failure", "credit_distress"),
    "fdic_failed_banks": ("fdic", "bank_failure", "bank_failure", "credit_distress"),
    "fed_press": ("fed_press", None, "fed_other_release", "policy_statement"),
    "fdic_press": ("fdic_press", None, "fdic_release", "policy_statement"),
    "treasury_press": ("treasury_press", None, "treasury_release", "policy_statement"),
    "fda_press": ("fda_press", None, "fda_release", "policy_statement"),
    "fdic_text": ("fdic_text", None, "policy_release", "policy_statement"),
    "treasury_text": ("treasury_text", None, "policy_release", "policy_statement"),
    "bis_speeches": ("bis_speeches", "speech", "speech", "policy_statement"),
    "ecb_speeches": ("ecb_speeches", "speech", "speech", "policy_statement"),
    "boe_text": ("boe_text", None, "policy_release", "policy_statement"),
    "boc_text": ("boc_text", None, "policy_release", "policy_statement"),
    "cbs_speeches": ("cbs_speeches", "speech", "speech", "policy_statement"),
    "govinfo": ("govinfo", None, "government_publication", "rulemaking_legislation"),
    "congress": ("congress", None, "bill_stage", "rulemaking_legislation"),
    "usitc_hts": ("usitc_hts", "tariff_revision", "tariff_revision", "rulemaking_legislation"),
    "regulations": ("regulations", None, "regulatory_document", "rulemaking_legislation"),
    "legislation_uk": ("legislation_uk", None, "legislation", "rulemaking_legislation"),
    "europarl": ("europarl", None, "adopted_text", "rulemaking_legislation"),
    "eurlex": ("eurlex", None, "legislation", "rulemaking_legislation"),
    "statcan": ("statcan", "release", "statistical_release", "policy_statement"),
    "dart": ("dart", "filing", "foreign_filing", "foreign_filing"),
    "edinet": ("edinet", None, "foreign_filing", "foreign_filing"),
    "infofin": ("infofin", None, "foreign_filing", "foreign_filing"),
    "companies_house": ("companies_house", None, "foreign_filing", "foreign_filing"),
    "xbrl_org": ("xbrl_org", None, "foreign_filing", "foreign_filing"),
    "ted": ("ted", None, "procurement_notice", "procurement"),
    "uspto": ("uspto", None, "patent", "patent"),
    "wikipedia_events": ("wikipedia_events", "news_item", "news_item", "commentary"),
    "gdelt": ("gdelt", "news_record", "news_record", "commentary"),
}

# Federal Register action match tables: ordered (substring, code, kind).
FEDREG_RULE_ACTIONS = (
    ("emergency", "rule_emergency", "emergency_rule"),
    ("interim", "rule_interim", "interim_final_rule"),
    ("temporary", "rule_temporary", "temporary_rule"),
)
FEDREG_NOTICE_ACTIONS = (
    ("antidumping", "notice_trade", "notice_trade_remedy"),
    ("countervailing", "notice_trade", "notice_trade_remedy"),
    ("determination", "notice_determination", "notice_determination"),
    ("meeting", "notice_meeting", "notice_meeting"),
    ("hearing", "notice_meeting", "notice_meeting"),
    ("comment", "notice_comment", "notice_comment"),
    ("30-day", "notice_comment", "notice_comment"),
    ("60-day", "notice_comment", "notice_comment"),
)
FEDREG_KIND_MAP = {
    "proposed rule": ("proposed_rule", "proposed_rule"),
    "presidential document": ("presidential_document", "presidential_action"),
    "correction": ("correction", "correction"),
}

OPENFDA_CLASS_MAP = {
    "class i": "Class I",
    "class ii": "Class II",
    "class iii": "Class III",
}
OPENFDA_KIND_MAP = {
    "recall_food": "recall_food",
    "recall_drug": "recall_drug",
    "recall_device": "recall_device",
}

USGS_MAG_BANDS = (
    (7.0, "M7+"),
    (6.0, "M6"),
    (5.0, "M5"),
)

# Standard SEC / OSHA 3-digit SIC group labels for common filing industries.
SIC3_LABELS = {
    "010": "Agricultural production - crops",
    "020": "Agricultural production - livestock",
    "100": "Metal mining",
    "104": "Gold and silver ores",
    "122": "Bituminous coal and lignite mining",
    "131": "Crude petroleum and natural gas",
    "138": "Oil and gas field services",
    "140": "Mining and quarrying of nonmetallic minerals",
    "152": "General building contractors - residential",
    "153": "Operative builders",
    "160": "Heavy construction",
    "200": "Food and kindred products",
    "208": "Beverages",
    "209": "Misc food preparations",
    "262": "Paper mills",
    "280": "Chemicals and allied products",
    "281": "Industrial inorganic chemicals",
    "282": "Plastics materials and synthetics",
    "283": "Drugs and pharmaceuticals",
    "284": "Soap, detergents and cosmetics",
    "286": "Industrial organic chemicals",
    "287": "Agricultural chemicals",
    "289": "Misc chemical products",
    "291": "Petroleum refining",
    "308": "Misc plastics products",
    "331": "Steel works and blast furnaces",
    "333": "Primary smelting of nonferrous metals",
    "344": "Fabricated structural metal products",
    "351": "Engines and turbines",
    "353": "Construction and oil field machinery",
    "355": "Special industry machinery",
    "356": "General industrial machinery",
    "357": "Computer and office equipment",
    "358": "Refrigeration and service machinery",
    "362": "Electrical industrial apparatus",
    "366": "Communications equipment",
    "367": "Electronic components and semiconductors",
    "369": "Misc electrical machinery",
    "371": "Motor vehicles and equipment",
    "372": "Aircraft and parts",
    "373": "Ship and boat building",
    "376": "Guided missiles and space vehicles",
    "381": "Search, detection and navigation instruments",
    "382": "Laboratory and measuring instruments",
    "384": "Surgical, medical and dental instruments",
    "401": "Railroads",
    "421": "Trucking and courier services",
    "440": "Water transportation",
    "441": "Deep sea foreign freight",
    "451": "Air transportation, scheduled",
    "461": "Pipelines, except natural gas",
    "481": "Telephone communications",
    "483": "Radio and television broadcasting",
    "484": "Cable and other pay television",
    "489": "Communications services, NEC",
    "491": "Electric services",
    "492": "Gas production and distribution",
    "493": "Combination electric and gas utilities",
    "494": "Water supply",
    "495": "Sanitary services",
    "499": "Cogeneration and small power producers",
    "504": "Wholesale - professional and commercial equipment",
    "506": "Wholesale - electrical goods",
    "508": "Wholesale - machinery and equipment",
    "512": "Wholesale - drugs and sundries",
    "517": "Wholesale - petroleum products",
    "531": "Department stores",
    "533": "Variety stores",
    "541": "Grocery stores",
    "550": "Auto dealers and gasoline stations",
    "565": "Family clothing stores",
    "573": "Radio, TV and consumer electronics stores",
    "581": "Eating and drinking places",
    "591": "Drug stores and proprietary stores",
    "594": "Misc shopping goods stores",
    "596": "Nonstore retailers",
    "599": "Retail stores, NEC",
    "602": "Commercial banks",
    "603": "Savings institutions",
    "609": "Functions related to depository banking",
    "611": "Federal and federally-sponsored credit agencies",
    "614": "Personal credit institutions",
    "615": "Business credit institutions",
    "616": "Mortgage bankers and brokers",
    "617": "Finance lessors",
    "618": "Asset-backed securities",
    "619": "Finance services",
    "620": "Security and commodity brokers",
    "621": "Security brokers, dealers and flotation companies",
    "622": "Commodity contracts brokers and pools",
    "628": "Investment advice and services",
    "631": "Life insurance",
    "632": "Accident and health insurance",
    "633": "Fire, marine and casualty insurance",
    "635": "Surety insurance",
    "639": "Insurance carriers, NEC",
    "641": "Insurance agents and brokers",
    "650": "Real estate",
    "651": "Real estate operators and lessors",
    "653": "Real estate agents and managers",
    "655": "Land subdividers and developers",
    "672": "Investment offices and funds",
    "677": "Blank checks (SPACs)",
    "679": "Misc investing and REITs",
    "701": "Hotels and motels",
    "720": "Personal services",
    "731": "Advertising",
    "735": "Misc equipment rental and leasing",
    "736": "Personnel supply services",
    "737": "Computer programming, data processing and software",
    "738": "Misc business services",
    "781": "Motion picture production",
    "783": "Motion picture theaters",
    "790": "Amusement and recreation services",
    "794": "Commercial sports",
    "799": "Misc amusement and recreation",
    "800": "Health services",
    "801": "Offices of doctors of medicine",
    "805": "Nursing and personal care facilities",
    "806": "Hospitals",
    "807": "Medical and dental laboratories",
    "808": "Home health care services",
    "809": "Misc health and allied services",
    "820": "Educational services",
    "871": "Engineering and architectural services",
    "873": "Research, development and testing services",
    "874": "Management and public relations services",
    "999": "Nonclassifiable establishments",
}

_DECIMAL_RE = re.compile(r"^\d+\.\d\d$")
_INT_RE = re.compile(r"^\d+$")


# The SIC manual's major groups (two digits), the fallback when neither table above names a code.
SIC_MAJOR = {
    "01": "Crop farming", "02": "Livestock farming", "07": "Agricultural services", "08": "Forestry", "09": "Fishing, hunting and trapping",
    "10": "Metal mining", "12": "Coal mining", "13": "Oil and gas extraction", "14": "Nonmetallic mineral mining",
    "15": "Building construction", "16": "Heavy construction", "17": "Special trade contractors",
    "20": "Food and kindred products", "21": "Tobacco products", "22": "Textile mill products", "23": "Apparel",
    "24": "Lumber and wood products", "25": "Furniture and fixtures", "26": "Paper and allied products",
    "27": "Printing and publishing", "28": "Chemicals and allied products", "29": "Petroleum refining",
    "30": "Rubber and plastics products", "31": "Leather products", "32": "Stone, clay, glass and concrete products",
    "33": "Primary metal industries", "34": "Fabricated metal products", "35": "Industrial machinery and computers",
    "36": "Electronic and electrical equipment", "37": "Transportation equipment", "38": "Measuring and controlling instruments",
    "39": "Miscellaneous manufacturing", "40": "Railroads", "41": "Local and suburban transit", "42": "Motor freight and warehousing",
    "43": "Postal service", "44": "Water transportation", "45": "Air transportation", "46": "Pipelines, except natural gas",
    "47": "Transportation services", "48": "Communications", "49": "Electric, gas and sanitary services",
    "50": "Wholesale trade, durable goods", "51": "Wholesale trade, nondurable goods", "52": "Building materials and garden supply",
    "53": "General merchandise stores", "54": "Food stores", "55": "Auto dealers and gasoline stations", "56": "Apparel stores",
    "57": "Home furniture and equipment stores", "58": "Eating and drinking places", "59": "Miscellaneous retail",
    "60": "Depository institutions", "61": "Nondepository credit institutions", "62": "Security and commodity brokers",
    "63": "Insurance carriers", "64": "Insurance agents and brokers", "65": "Real estate", "67": "Holding and investment offices",
    "70": "Hotels and lodging", "72": "Personal services", "73": "Business services", "75": "Auto repair and parking",
    "76": "Miscellaneous repair services", "78": "Motion pictures", "79": "Amusement and recreation", "80": "Health services",
    "81": "Legal services", "82": "Educational services", "83": "Social services", "84": "Museums and galleries",
    "86": "Membership organizations", "88": "Private households", "87": "Engineering, accounting, research and management", "89": "Services, not elsewhere classified",
    "91": "Executive, legislative and general government", "92": "Justice, public order and safety", "93": "Public finance and taxation", "94": "Human resource programs", "95": "Environmental quality and housing programs", "96": "Administration of economic programs", "97": "National security and international affairs", "99": "Nonclassifiable establishments",
}


def sic_label(sic3):
    """Human-readable label for a 3-digit SIC string (or non-SEC group key)."""
    if not sic3:
        return "Unknown"
    s = str(sic3)
    if s in SIC3_LABELS:
        return SIC3_LABELS[s]
    if len(s) >= 2 and s[:2] in SIC2_LABELS:
        return "%s (SIC %s)" % (SIC2_LABELS[s[:2]], s)
    if len(s) >= 2 and s[:2] in SIC_MAJOR:
        return "%s (SIC %s)" % (SIC_MAJOR[s[:2]], s)
    return "SIC %s" % s


def _parse_meta(meta):
    if meta is None:
        return {}
    if isinstance(meta, dict):
        return meta
    if isinstance(meta, str):
        s = meta.strip()
        if not s:
            return {}
        try:
            v = json.loads(s)
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}
    return {}


def _row(code_system, code, kind, family):
    return {"code_system": code_system, "code": code, "kind": kind, "family": family}


def _meta_day(m):
    for key in ("accepted_local", "date", "filed"):
        v = m.get(key)
        if isinstance(v, str) and len(v) >= 10:
            try:
                return _dt.date.fromisoformat(v[:10])
            except ValueError:
                pass
    return None


def _classify_sec_8k(kind, m):
    raw_items = m.get("items") or []
    if isinstance(raw_items, str):
        raw_items = [raw_items]
    day = _meta_day(m)
    if any(isinstance(x, str) and x.startswith("?") for x in raw_items):
        raw_items = edgar.remap_items(raw_items, day=day)
    elif day is not None and day < edgar.DECIMAL_ITEMS_FROM:
        raw_items = edgar.remap_items(raw_items, day=day)

    entries = []
    seen = set()
    for raw in raw_items:
        code_raw = str(raw).strip()
        if not code_raw:
            continue
        if _DECIMAL_RE.match(code_raw):
            k_name, fam = SEC_8K_ITEMS.get(code_raw, ("unknown_item", "unspecified"))
            item_row = ("sec_8k", code_raw, k_name, fam)
        elif _INT_RE.match(code_raw):
            mapped = SEC_8K_PRE2004_MAP.get(code_raw)
            if mapped is not None:
                k_name, fam = SEC_8K_ITEMS[mapped]
                item_row = ("sec_8k_pre2004", mapped, k_name, fam)
            else:
                item_row = ("sec_8k_pre2004", "pre2004:%s" % code_raw, "pre2004", "pre2004")
        else:
            item_row = ("sec_8k", code_raw, "unknown_item", "unspecified")
        if item_row not in seen:
            seen.add(item_row)
            entries.append(item_row)

    if not entries:
        return [_row("sec_8k", "no_item", "unspecified_disclosure", "unspecified")]

    # Plan 4.5: 9.01 (and pre-2004 Item 7 mapped to 9.01) is emitted ONLY when
    # it is the sole item on the filing ("8-K 9.01 alone -> exhibits_only").
    substantive = [e for e in entries if e[1] != "9.01"]
    chosen = substantive if substantive else entries
    return [_row(*e) for e in chosen]


def _classify_federal_register(kind, m):
    k_low = (kind or "").strip().lower()
    action = (m.get("action") or "").strip().lower()
    if k_low == "rule":
        for needle, code, k_name in FEDREG_RULE_ACTIONS:
            if needle in action:
                return [_row("federal_register", code, k_name, "rulemaking_legislation")]
        return [_row("federal_register", "rule_final", "final_rule", "rulemaking_legislation")]
    if k_low == "notice":
        for needle, code, k_name in FEDREG_NOTICE_ACTIONS:
            if needle in action:
                return [_row("federal_register", code, k_name, "rulemaking_legislation")]
        return [_row("federal_register", "notice", "notice", "rulemaking_legislation")]
    if k_low in FEDREG_KIND_MAP:
        code, k_name = FEDREG_KIND_MAP[k_low]
        return [_row("federal_register", code, k_name, "rulemaking_legislation")]
    return [_row("federal_register", "other", "other_document", "rulemaking_legislation")]


def _classify_openfda(kind, m):
    k_low = (kind or "").strip().lower()
    k_name = OPENFDA_KIND_MAP.get(k_low, "recall")
    cls_raw = (m.get("classification") or "").strip().lower()
    code = OPENFDA_CLASS_MAP.get(cls_raw, "Unclassified")
    return [_row("openfda", code, k_name, "product_safety")]


def _classify_doj_press(kind, m):
    raw_topics = m.get("topic") or m.get("topics") or []
    if isinstance(raw_topics, str):
        raw_topics = [raw_topics]
    names = []
    seen = set()
    for t in raw_topics:
        name = t.get("name") if isinstance(t, dict) else (str(t) if t else None)
        if name:
            name = name.strip()
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    if not names:
        return [_row("doj_topic", "general", "enforcement", "enforcement_litigation")]
    return [_row("doj_topic", n, "enforcement", "enforcement_litigation") for n in names]


def _classify_courtlistener(kind, m):
    court_id = (m.get("court_id") or "").strip() or "opinion"
    return [_row("courtlistener", court_id, "opinion", "enforcement_litigation")]


def _classify_usgs_quakes(kind, m):
    mag = m.get("mag")
    code = "earthquake"
    if mag is not None:
        try:
            mf = float(mag)
            for thresh, band in USGS_MAG_BANDS:
                if mf >= thresh:
                    code = band
                    break
        except (TypeError, ValueError):
            pass
    return [_row("usgs", code, "earthquake", "incident")]


# Dispatch table for sources whose codes live inside meta rather than kind alone.
_META_EXTRACTORS = {
    "sec_8k": _classify_sec_8k,
    "federal_register": _classify_federal_register,
    "openfda": _classify_openfda,
    "doj_press": _classify_doj_press,
    "courtlistener": _classify_courtlistener,
    "usgs_quakes": _classify_usgs_quakes,
}


def classify(source, kind, meta=None):
    """Map one document's (source, kind, meta) to catalogue v1 code records.

    Returns a non-empty list of dicts, each with keys:
    `code_system`, `code`, `kind`, `family`.
    """
    src = (source or "").strip()
    m = _parse_meta(meta)
    extractor = _META_EXTRACTORS.get(src)
    if extractor is not None:
        return extractor(kind, m)

    k_str = (kind or "").strip()
    k_low = k_str.lower()
    table = SOURCE_KIND_TABLE.get(src)
    if table is not None and k_low in table:
        return [_row(*table[k_low])]

    default = SOURCE_DEFAULTS.get(src)
    if default is not None:
        cs, code_def, kind_def, fam = default
        code = code_def if code_def is not None else (k_str or kind_def)
        return [_row(cs, code, kind_def, fam)]

    return [_row(src or "unknown", k_str or "document", k_str or "document", "other")]
