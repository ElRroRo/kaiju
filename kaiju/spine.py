"""The entity spine: who a mention is about, by identifier, never by spelling., snapshot plan 4.7. Trial 1 showed why this has to exist
before any source adapter: the text said "Cipher Mining" where EDGAR says
"Cipher Digital", the registry still said "AMC Global Media" for AMC Networks,
a shell's 8-K named "Bed Bath & Beyond, Inc." and GDELT wrote "Trump" and
"the Trump administration" for one actor. A mention is attached to an entity
only on a rule (an identifier, or a name plus a second leg), and otherwise
stays an unresolved mention, visible and never guessed.

The name, address and CIK-to-LEI rules live in `kaiju/resolve/`. This module adds what Kaiju needs on top:

- companies from EDGAR: CIK, tickers, SIC and its Kaiju sector label, state of
  incorporation, business address, former names, and the country node;
- header-only company rows from stored SEC filings (`sec_header_entity_rows`)
  when a CIK has not yet been fetched from data.sec.gov;
- institutions from a seed list (`SEED_INSTITUTIONS`): central banks, US
  regulatory agencies, cabinet departments, DOJ divisions and US Attorneys;
- declared parent-subsidiary aliases loaded read-only from a free local source
  (e.g. Exhibit 21 subsidiaries or GLEIF parent rows);
- `resolve`, `resolve_institution`, `resolve_company`: exact identifier wins;
  else exact normalised name; else declared subsidiary; else distinctive core
  guarded by common-word, length, state/country and industry checks. Anything
  ambiguous stays unlinked and returns a reason code.

Pure functions where possible, so the rules are tested offline; network calls
are isolated in `fetch_*` and go through `kaiju.net` (SEC requires a declared
contact: set `contact` in kaiju.local.json).

Pure ASCII by project convention.
"""

import collections
import json
import os
import re

from . import settings as _settings
from . import textstore
from .resolve import jurisdictions, lei_match, names, org_match

# SIC-2 labels, the same cohorts kaiju.cohorts names (a firm joins Kaiju's
# sectors by its own SIC: "join at the company level, never taxonomy to
# taxonomy").
try:
    from .cohorts import SIC2_LABELS
except Exception:  # pragma: no cover
    SIC2_LABELS = {}

# Institutions every source mentions. Aliases are matched after _key().
SEED_INSTITUTIONS = [
    {"entity_id": "inst:us-fed", "kind": "central_bank", "name": "Federal Reserve", "country": "US",
     "aliases": ["Federal Reserve", "Federal Reserve Board", "Federal Reserve System",
                 "Board of Governors of the Federal Reserve System", "Board of Governors of the Federal Reserve",
                 "the Fed", "Fed", "FOMC", "Federal Open Market Committee", "the Committee"]},
    {"entity_id": "inst:ecb", "kind": "central_bank", "name": "European Central Bank", "country": "EU",
     "aliases": ["European Central Bank", "ECB", "Eurosystem"]},
    {"entity_id": "inst:boe", "kind": "central_bank", "name": "Bank of England", "country": "GB",
     "aliases": ["Bank of England", "BoE", "MPC", "Monetary Policy Committee"]},
    {"entity_id": "inst:boj", "kind": "central_bank", "name": "Bank of Japan", "country": "JP",
     "aliases": ["Bank of Japan", "BoJ", "BOJ"]},
    {"entity_id": "inst:rba", "kind": "central_bank", "name": "Reserve Bank of Australia", "country": "AU",
     "aliases": ["Reserve Bank of Australia", "RBA"]},
    {"entity_id": "inst:boc", "kind": "central_bank", "name": "Bank of Canada", "country": "CA",
     "aliases": ["Bank of Canada", "BoC"]},
    {"entity_id": "inst:tcmb", "kind": "central_bank", "name": "Central Bank of the Republic of Turkey", "country": "TR",
     "aliases": ["Central Bank of the Republic of Turkey", "CBRT", "TCMB", "Turkiye Cumhuriyet Merkez Bankasi"]},
    {"entity_id": "inst:pboc", "kind": "central_bank", "name": "People's Bank of China", "country": "CN",
     "aliases": ["People's Bank of China", "PBOC", "PBoC"]},
    {"entity_id": "inst:us-gov", "kind": "government", "name": "US federal government", "country": "US",
     "aliases": ["US government", "U.S. government", "federal government", "US federal government",
                 "Executive Office of the President", "Office of the President",
                 "Trump administration", "White House", "the administration"]},
    {"entity_id": "inst:us-congress", "kind": "legislature", "name": "US Congress", "country": "US",
     "aliases": ["Congress", "US Congress", "U.S. Congress", "Senate", "House of Representatives"]},
    {"entity_id": "inst:us-treasury", "kind": "government", "name": "US Treasury", "country": "US",
     "aliases": ["Treasury", "US Treasury", "U.S. Treasury", "Treasury Department", "Department of the Treasury",
                 "U.S. Department of the Treasury", "Fiscal Service", "Bureau of the Fiscal Service",
                 "Public Debt Bureau", "United States Mint", "Alcohol and Tobacco Tax and Trade Bureau",
                 "Thrift Supervision Office", "Office of Thrift Supervision",
                 "Financial Crimes Enforcement Network", "FinCEN",
                 "Community Development Financial Institutions Fund"]},
    {"entity_id": "inst:irs", "kind": "agency", "name": "Internal Revenue Service", "country": "US",
     "aliases": ["Internal Revenue Service", "IRS"]},
    {"entity_id": "inst:ofac", "kind": "regulator", "name": "Office of Foreign Assets Control", "country": "US",
     "aliases": ["Office of Foreign Assets Control", "Foreign Assets Control Office", "OFAC"]},
    {"entity_id": "inst:sec", "kind": "regulator", "name": "US Securities and Exchange Commission", "country": "US",
     "aliases": ["SEC", "Securities and Exchange Commission", "U.S. Securities and Exchange Commission"]},
    {"entity_id": "inst:cftc", "kind": "regulator", "name": "Commodity Futures Trading Commission", "country": "US",
     "aliases": ["CFTC", "Commodity Futures Trading Commission"]},
    {"entity_id": "inst:fdic", "kind": "regulator", "name": "Federal Deposit Insurance Corporation", "country": "US",
     "aliases": ["FDIC", "Federal Deposit Insurance Corporation"]},
    {"entity_id": "inst:occ", "kind": "regulator", "name": "Office of the Comptroller of the Currency", "country": "US",
     "aliases": ["OCC", "Comptroller of the Currency", "Office of the Comptroller of the Currency"]},
    {"entity_id": "inst:cfpb", "kind": "regulator", "name": "Consumer Financial Protection Bureau", "country": "US",
     "aliases": ["CFPB", "Consumer Financial Protection Bureau", "Bureau of Consumer Financial Protection"]},
    {"entity_id": "inst:fhfa", "kind": "regulator", "name": "Federal Housing Finance Agency", "country": "US",
     "aliases": ["FHFA", "Federal Housing Finance Agency", "Federal Housing Finance Board"]},
    {"entity_id": "inst:ncua", "kind": "regulator", "name": "National Credit Union Administration", "country": "US",
     "aliases": ["NCUA", "National Credit Union Administration"]},
    {"entity_id": "inst:ffiec", "kind": "regulator", "name": "Federal Financial Institutions Examination Council", "country": "US",
     "aliases": ["FFIEC", "Federal Financial Institutions Examination Council"]},
    {"entity_id": "inst:doj", "kind": "government", "name": "US Department of Justice", "country": "US",
     "aliases": ["DOJ", "Department of Justice", "Justice Department", "U.S. Department of Justice",
                 "Office of the Attorney General", "Office of the Deputy Attorney General",
                 "Office of the Associate Attorney General", "Office of Public Affairs",
                 "Office of the Solicitor General", "Office of Legal Counsel", "Office of Legal Policy",
                 "Office of Legislative Affairs", "Office of Information Policy",
                 "Office of the Inspector General", "Office of the Pardon Attorney",
                 "Justice Management Division", "Justice Programs Office", "Office of Justice Programs (OJP)",
                 "Bureau of Justice Assistance (OJP)", "Bureau of Justice Statistics (OJP)",
                 "National Institute of Justice (OJP)", "Office for Victims of Crime (OJP)",
                 "Office of Juvenile Justice and Delinquency Prevention (OJJDP)",
                 "Office on Violence Against Women", "Community Oriented Policing Services (COPS)",
                 "Community Relations Service", "Office for Access to Justice", "Office of Tribal Justice",
                 "Executive Office for Immigration Review", "U.S. Trustee Program",
                 "U.S. Parole Commission", "Parole Commission", "Federal Bureau of Prisons (BOP)",
                 "U.S. Marshals Service", "Asset Forfeiture Program",
                 "Organized Crime Drug Enforcement Task Forces", "Interpol Washington",
                 "National Fraud Enforcement Division", "Office of Foreign Litigation",
                 "Office of Sex Offender Sentencing, Monitoring, Apprehending, Registering, and Tracking - SMART (OJP)"]},
    {"entity_id": "inst:doj-usao", "kind": "government", "name": "US Attorneys Offices", "country": "US",
     "aliases": ["U.S. Attorneys", "U.S. Attorneys (USAO)", "United States Attorneys", "USAO"]},
    {"entity_id": "inst:doj-antitrust", "kind": "regulator", "name": "DOJ Antitrust Division", "country": "US",
     "aliases": ["Antitrust Division", "DOJ Antitrust Division"]},
    {"entity_id": "inst:doj-criminal", "kind": "government", "name": "DOJ Criminal Division", "country": "US",
     "aliases": ["Criminal Division", "DOJ Criminal Division"]},
    {"entity_id": "inst:doj-civil", "kind": "government", "name": "DOJ Civil Division", "country": "US",
     "aliases": ["Civil Division", "DOJ Civil Division"]},
    {"entity_id": "inst:doj-civil-rights", "kind": "government", "name": "DOJ Civil Rights Division", "country": "US",
     "aliases": ["Civil Rights Division", "DOJ Civil Rights Division"]},
    {"entity_id": "inst:doj-tax", "kind": "government", "name": "DOJ Tax Division", "country": "US",
     "aliases": ["Tax Division", "DOJ Tax Division"]},
    {"entity_id": "inst:doj-enrd", "kind": "government", "name": "DOJ Environment and Natural Resources Division", "country": "US",
     "aliases": ["Energy and Natural Resources Division", "Environment and Natural Resources Division", "ENRD"]},
    {"entity_id": "inst:doj-nsd", "kind": "government", "name": "DOJ National Security Division", "country": "US",
     "aliases": ["National Security Division", "National Security Division (NSD)"]},
    {"entity_id": "inst:fbi", "kind": "agency", "name": "Federal Bureau of Investigation", "country": "US",
     "aliases": ["FBI", "Federal Bureau of Investigation", "Federal Bureau of Investigation (FBI)",
                 "Criminal Investigative Division (FBI)", "Cyber Division (FBI)", "Science and Technology Branch (FBI)"]},
    {"entity_id": "inst:dea", "kind": "agency", "name": "Drug Enforcement Administration", "country": "US",
     "aliases": ["DEA", "Drug Enforcement Administration", "Drug Enforcement Administration (DEA)",
                 "Diversion Control Program (DEA)"]},
    {"entity_id": "inst:atf", "kind": "agency", "name": "Bureau of Alcohol, Tobacco, Firearms and Explosives", "country": "US",
     "aliases": ["ATF", "Bureau of Alcohol, Tobacco, Firearms and Explosives",
                 "Bureau of Alcohol, Tobacco, Firearms and Explosives (ATF)",
                 "Alcohol, Tobacco, Firearms, and Explosives Bureau"]},
    {"entity_id": "inst:ftc", "kind": "regulator", "name": "US Federal Trade Commission", "country": "US",
     "aliases": ["FTC", "Federal Trade Commission"]},
    {"entity_id": "inst:fcc", "kind": "regulator", "name": "Federal Communications Commission", "country": "US",
     "aliases": ["FCC", "Federal Communications Commission"]},
    {"entity_id": "inst:fda", "kind": "regulator", "name": "Food and Drug Administration", "country": "US",
     "aliases": ["FDA", "Food and Drug Administration", "U.S. Food and Drug Administration"]},
    {"entity_id": "inst:hhs", "kind": "government", "name": "US Department of Health and Human Services", "country": "US",
     "aliases": ["HHS", "Health and Human Services Department", "Department of Health and Human Services",
                 "National Institutes of Health", "NIH", "Centers for Disease Control and Prevention", "CDC",
                 "Centers for Medicare & Medicaid Services", "CMS", "Children and Families Administration",
                 "Health Resources and Services Administration", "Substance Abuse and Mental Health Services Administration",
                 "Agency for Healthcare Research and Quality", "Indian Health Service",
                 "Community Living Administration", "Agency for Toxic Substances and Disease Registry"]},
    {"entity_id": "inst:epa", "kind": "regulator", "name": "Environmental Protection Agency", "country": "US",
     "aliases": ["EPA", "Environmental Protection Agency", "U.S. Environmental Protection Agency"]},
    {"entity_id": "inst:dot", "kind": "government", "name": "US Department of Transportation", "country": "US",
     "aliases": ["DOT", "Transportation Department", "Department of Transportation",
                 "Federal Aviation Administration", "FAA", "Federal Highway Administration",
                 "Federal Motor Carrier Safety Administration", "National Highway Traffic Safety Administration",
                 "NHTSA", "Maritime Administration", "Federal Railroad Administration",
                 "Federal Transit Administration", "Pipeline and Hazardous Materials Safety Administration",
                 "Surface Transportation Board", "Research and Special Programs Administration"]},
    {"entity_id": "inst:ferc", "kind": "regulator", "name": "Federal Energy Regulatory Commission", "country": "US",
     "aliases": ["FERC", "Federal Energy Regulatory Commission"]},
    {"entity_id": "inst:doe", "kind": "government", "name": "US Department of Energy", "country": "US",
     "aliases": ["DOE", "Energy Department", "Department of Energy",
                 "Energy Efficiency and Renewable Energy Office", "Energy Information Administration", "EIA",
                 "Western Area Power Administration"]},
    {"entity_id": "inst:nrc", "kind": "regulator", "name": "Nuclear Regulatory Commission", "country": "US",
     "aliases": ["NRC", "Nuclear Regulatory Commission"]},
    {"entity_id": "inst:usda", "kind": "government", "name": "US Department of Agriculture", "country": "US",
     "aliases": ["USDA", "Agriculture Department", "Department of Agriculture", "Forest Service",
                 "Agricultural Marketing Service", "Animal and Plant Health Inspection Service",
                 "Food and Nutrition Service", "Rural Utilities Service", "Food Safety and Inspection Service",
                 "Rural Housing Service", "Natural Resources Conservation Service", "Commodity Credit Corporation",
                 "Farm Service Agency", "Rural Business-Cooperative Service",
                 "Grain Inspection, Packers and Stockyards Administration", "Foreign Agricultural Service",
                 "National Agricultural Statistics Service", "Agricultural Research Service",
                 "Federal Crop Insurance Corporation"]},
    {"entity_id": "inst:commerce", "kind": "government", "name": "US Department of Commerce", "country": "US",
     "aliases": ["Commerce Department", "Department of Commerce", "International Trade Administration",
                 "National Oceanic and Atmospheric Administration", "NOAA", "Patent and Trademark Office", "USPTO",
                 "National Institute of Standards and Technology", "NIST", "Census Bureau", "Bureau of the Census",
                 "Economic Development Administration", "National Telecommunications and Information Administration",
                 "NTIA", "Economic Analysis Bureau", "Bureau of Economic Analysis", "BEA",
                 "Foreign-Trade Zones Board", "Committee for the Implementation of Textile Agreements"]},
    {"entity_id": "inst:bis-commerce", "kind": "regulator", "name": "Bureau of Industry and Security", "country": "US",
     "aliases": ["Bureau of Industry and Security", "Industry and Security Bureau", "Commerce BIS"]},
    {"entity_id": "inst:ustr", "kind": "government", "name": "Office of the US Trade Representative", "country": "US",
     "aliases": ["USTR", "Office of the United States Trade Representative",
                 "Trade Representative, Office of United States", "United States Trade Representative"]},
    {"entity_id": "inst:usitc", "kind": "agency", "name": "US International Trade Commission", "country": "US",
     "aliases": ["USITC", "International Trade Commission", "U.S. International Trade Commission"]},
    {"entity_id": "inst:dol", "kind": "government", "name": "US Department of Labor", "country": "US",
     "aliases": ["DOL", "Labor Department", "Department of Labor", "Employment and Training Administration",
                 "Occupational Safety and Health Administration", "OSHA",
                 "Mine Safety and Health Administration", "MSHA", "Employee Benefits Security Administration",
                 "Workers' Compensation Programs Office", "Employment Standards Administration",
                 "Wage and Hour Division"]},
    {"entity_id": "inst:bls", "kind": "agency", "name": "US Bureau of Labor Statistics", "country": "US",
     "aliases": ["BLS", "Bureau of Labor Statistics", "Labor Statistics Bureau"]},
    {"entity_id": "inst:dhs", "kind": "government", "name": "US Department of Homeland Security", "country": "US",
     "aliases": ["DHS", "Homeland Security Department", "Department of Homeland Security", "Coast Guard",
                 "Federal Emergency Management Agency", "FEMA", "U.S. Customs and Border Protection",
                 "Customs and Border Protection Bureau", "Customs Service",
                 "U.S. Citizenship and Immigration Services", "Transportation Security Administration", "TSA",
                 "U.S. Immigration and Customs Enforcement", "Immigration and Naturalization Service"]},
    {"entity_id": "inst:dod", "kind": "government", "name": "US Department of Defense", "country": "US",
     "aliases": ["DOD", "Defense Department", "Department of Defense", "Army Department", "Navy Department",
                 "Air Force Department", "Engineers Corps", "Defense Acquisition Regulations System"]},
    {"entity_id": "inst:doi", "kind": "government", "name": "US Department of the Interior", "country": "US",
     "aliases": ["Interior Department", "Department of the Interior", "National Park Service",
                 "Land Management Bureau", "Fish and Wildlife Service", "Indian Affairs Bureau",
                 "Surface Mining Reclamation and Enforcement Office", "Reclamation Bureau",
                 "Geological Survey", "USGS", "Minerals Management Service",
                 "Ocean Energy Management Bureau", "Safety and Environmental Enforcement Bureau"]},
    {"entity_id": "inst:state", "kind": "government", "name": "US Department of State", "country": "US",
     "aliases": ["State Department", "Department of State"]},
    {"entity_id": "inst:hud", "kind": "government", "name": "US Department of Housing and Urban Development", "country": "US",
     "aliases": ["HUD", "Housing and Urban Development Department", "Department of Housing and Urban Development"]},
    {"entity_id": "inst:ed", "kind": "government", "name": "US Department of Education", "country": "US",
     "aliases": ["Education Department", "Department of Education"]},
    {"entity_id": "inst:va", "kind": "government", "name": "US Department of Veterans Affairs", "country": "US",
     "aliases": ["Veterans Affairs Department", "Department of Veterans Affairs"]},
    {"entity_id": "inst:sba", "kind": "agency", "name": "Small Business Administration", "country": "US",
     "aliases": ["SBA", "Small Business Administration"]},
    {"entity_id": "inst:ssa", "kind": "agency", "name": "Social Security Administration", "country": "US",
     "aliases": ["SSA", "Social Security Administration"]},
    {"entity_id": "inst:nasa", "kind": "agency", "name": "National Aeronautics and Space Administration", "country": "US",
     "aliases": ["NASA", "National Aeronautics and Space Administration"]},
    {"entity_id": "inst:usps", "kind": "agency", "name": "US Postal Service", "country": "US",
     "aliases": ["USPS", "Postal Service", "United States Postal Service", "Postal Regulatory Commission"]},
    {"entity_id": "inst:gsa", "kind": "agency", "name": "General Services Administration", "country": "US",
     "aliases": ["GSA", "General Services Administration"]},
    {"entity_id": "inst:cpsc", "kind": "regulator", "name": "Consumer Product Safety Commission", "country": "US",
     "aliases": ["CPSC", "Consumer Product Safety Commission"]},
    {"entity_id": "inst:fmc", "kind": "regulator", "name": "Federal Maritime Commission", "country": "US",
     "aliases": ["FMC", "Federal Maritime Commission"]},
    {"entity_id": "inst:eeoc", "kind": "agency", "name": "Equal Employment Opportunity Commission", "country": "US",
     "aliases": ["EEOC", "Equal Employment Opportunity Commission"]},
    {"entity_id": "inst:nlrb", "kind": "regulator", "name": "National Labor Relations Board", "country": "US",
     "aliases": ["NLRB", "National Labor Relations Board"]},
    {"entity_id": "inst:fec", "kind": "regulator", "name": "Federal Election Commission", "country": "US",
     "aliases": ["FEC", "Federal Election Commission"]},
    {"entity_id": "inst:opm", "kind": "agency", "name": "Office of Personnel Management", "country": "US",
     "aliases": ["OPM", "Office of Personnel Management", "Personnel Management Office"]},
    {"entity_id": "inst:omb", "kind": "agency", "name": "Office of Management and Budget", "country": "US",
     "aliases": ["OMB", "Office of Management and Budget", "Management and Budget Office"]},
    {"entity_id": "inst:exim", "kind": "agency", "name": "Export-Import Bank of the United States", "country": "US",
     "aliases": ["Export-Import Bank", "Export-Import Bank of the United States"]},
    {"entity_id": "inst:pbgc", "kind": "agency", "name": "Pension Benefit Guaranty Corporation", "country": "US",
     "aliases": ["PBGC", "Pension Benefit Guaranty Corporation"]},
    {"entity_id": "inst:ntsb", "kind": "agency", "name": "National Transportation Safety Board", "country": "US",
     "aliases": ["NTSB", "National Transportation Safety Board"]},
    {"entity_id": "inst:nsf", "kind": "agency", "name": "National Science Foundation", "country": "US",
     "aliases": ["NSF", "National Science Foundation"]},
    {"entity_id": "inst:gao", "kind": "agency", "name": "Government Accountability Office", "country": "US",
     "aliases": ["GAO", "Government Accountability Office", "General Accounting Office"]},
    {"entity_id": "inst:opec", "kind": "other", "name": "OPEC", "country": None,
     "aliases": ["OPEC", "OPEC+", "Organization of the Petroleum Exporting Countries"]},
    {"entity_id": "inst:imf", "kind": "other", "name": "International Monetary Fund", "country": None,
     "aliases": ["IMF", "International Monetary Fund"]},
]

# Trailing EDGAR disambiguators: "/DE", "/DE/", "/ MA", "/NEW/", "/", "//".
_EDGAR_SLASH = re.compile(r"\s*[/\\]\s*(?:[A-Z]{2,3}|NEW|OLD|ADR|FI)?\s*[/\\]?\s*$", re.I)
_ET_AL = re.compile(r"\bET\s+AL\.?\s*$", re.I)

# True legal-form tokens only (never GROUP, HOLDINGS or BANK).
_LEGAL_FORMS = set(org_match.LEGAL_FORMS) | {
    "LLLP", "PLLC", "SARL", "SAS", "SPA", "SRL", "PTY", "PTE", "BHD", "OYJ", "KGAA",
}
_FOREIGN_FORMS = {"GMBH", "AG", "SARL", "SAS", "BV", "NV", "SPA", "SRL", "OYJ", "PTY", "PTE", "BHD", "KGAA"}

# Common single English words / surnames / generic business words that must
# never resolve a bare suffix-stripped core without industry/state confirmation.
COMMON_CORE_WORDS = {
    "ACTIVE", "ADVANCED", "ALLIANCE", "ALLIED", "ALPHA", "AMERICA", "AMERICAN", "ANCHOR",
    "APEX", "APPLE", "APPLIED", "ARROW", "ATLANTIC", "ATLAS", "BEACON", "BEST", "BETA",
    "BIO", "BLACK", "BLOCK", "BLUE", "BOSTON", "BRIDGE", "BRIGHT", "CAPITAL", "CARE",
    "CASH", "CATALYST", "CENTRAL", "CENTURY", "CHARTER", "CHASE", "CITIZENS", "CLEAR",
    "COAST", "COASTAL", "COMMERCIAL", "COMMON", "COMMUNITY", "COMPASS", "CORE", "CROWN",
    "DATA", "DELTA", "DIRECT", "DISCOVERY", "DYNAMIC", "EAGLE", "EAST", "EASTERN", "EDGE",
    "ELEMENT", "ENERGY", "ENTERPRISE", "EQUITY", "EXPRESS", "FAMILY", "FEDERAL", "FIDELITY",
    "FIFTH", "FIRST", "FOOD", "FOODS", "FORD", "FOUR", "FRANKLIN", "FREEDOM", "FRESH",
    "FRONTIER", "FUND", "FUTURE", "GAP", "GAS", "GENERAL", "GLOBAL", "GOLD", "GOLDEN",
    "GRAND", "GREAT", "GREEN", "GROUP", "GUARD", "HAMILTON", "HARBOR", "HARMONY", "HEALTH",
    "HEALTHY", "HERITAGE", "HIGH", "HOLDING", "HOLDINGS", "HOME", "HORIZON", "HOUSE",
    "IMPERIAL", "INDEPENDENT", "INDUSTRIAL", "INSURANCE", "INTEGRITY", "INTERNATIONAL",
    "IRON", "ISLAND", "JACKSON", "KEY", "KEYSTONE", "LAKE", "LIBERTY", "LIFE", "LINCOLN",
    "LION", "LOAN", "MADISON", "MAGIC", "MARS", "MARSHALL", "MATCH", "MATRIX", "MAX",
    "MEDICAL", "MERCURY", "MERIDIAN", "METRO", "MIDWEST", "MODERN", "MONEY", "MONROE",
    "MORGAN", "MOUNTAIN", "MUTUAL", "NATIONAL", "NATURAL", "NEW", "NEXT", "NORTH",
    "NORTHERN", "OIL", "OLD", "OMEGA", "ONE", "ORACLE", "ORGANIC", "PACIFIC", "PARAMOUNT",
    "PARTNERS", "PATRIOT", "PEAK", "PEOPLE", "PHARMA", "PHOENIX", "PINNACLE", "PIONEER",
    "PLUS", "POWER", "PREMIER", "PRIME", "PRINCIPAL", "PRIVATE", "PRO", "PROGRESSIVE",
    "PUBLIC", "PURE", "QUALITY", "QUANTUM", "RED", "REGIONAL", "RELIABLE", "REMEDY",
    "REPUBLIC", "RIVER", "ROCK", "ROYAL", "SATURN", "SECOND", "SECURITY", "SELECT",
    "SERVICES", "SHELL", "SHIELD", "SIGMA", "SILVER", "SMART", "SNAP", "SOLAR", "SOLUTIONS",
    "SOUTH", "SOUTHERN", "SPECTRUM", "SPIRIT", "SQUARE", "STANDARD", "STANLEY", "STAR",
    "STATE", "STEEL", "STERLING", "STONE", "SUMMIT", "SUN", "SUPERIOR", "SUPREME", "SYSTEMS",
    "TARGET", "TECH", "THIRD", "THREE", "TITAN", "TOP", "TRAVELERS", "TRUE", "TRUST",
    "TWO", "UNION", "UNITED", "UNITY", "UNIVERSAL", "VALLEY", "VANGUARD", "VENTURE",
    "VENUS", "VERTEX", "VISA", "VISION", "VITAL", "WATER", "WELLS", "WEST", "WESTERN",
    "WHITE", "ZOOM",
}

_US_STATE_CODES = set(jurisdictions.US_STATES.values())


def _key(text):
    """Canonical comparison key: strips EDGAR slash suffixes and ET AL, then
    applies the legal-name normalisation (`resolve.names`), trailing-article fold and
    single-letter squash."""
    if not text:
        return ""
    s = str(text).strip()
    while True:
        s2 = _EDGAR_SLASH.sub("", s).strip()
        if s2 == s:
            break
        s = s2
    s = _ET_AL.sub("", s).strip()
    return org_match.squash(org_match.fold(names.norm(s))).strip()


def _core(text):
    """Suffix-stripped distinctive core of a name (trailing legal forms only)."""
    toks = _key(text).split()
    while toks and toks[-1] in _LEGAL_FORMS:
        toks.pop()
    return " ".join(toks)


def _trailing_legal_form(text):
    """The final legal-form token of a raw name (if any), for mismatch checks."""
    toks = _key(text).split()
    if toks and toks[-1] in _LEGAL_FORMS:
        return toks[-1]
    return None


def _entity_states(row):
    """Set of 2-letter US state codes from business/mailing addresses and non-DE SOI."""
    out = set()
    try:
        addrs = json.loads(row.get("addresses") or "[]") if isinstance(row.get("addresses"), str) else (row.get("addresses") or [])
    except Exception:
        addrs = []
    for a in addrs:
        st = (a.get("state") or "").strip().upper()
        if st in _US_STATE_CODES:
            out.add(st)
    soi = (row.get("state_of_incorporation") or "").strip().upper()
    if soi in _US_STATE_CODES:
        out.add(soi)
    return out


def _entity_geo_states(row):
    """US states useful for geographic disambiguation: business/mailing address
    states, plus state_of_incorporation ONLY when not DE (65%+ of US public
    companies incorporate in Delaware regardless of where they operate)."""
    out = set()
    try:
        addrs = json.loads(row.get("addresses") or "[]") if isinstance(row.get("addresses"), str) else (row.get("addresses") or [])
    except Exception:
        addrs = []
    for a in addrs:
        st = (a.get("state") or "").strip().upper()
        if st in _US_STATE_CODES:
            out.add(st)
    soi = (row.get("state_of_incorporation") or "").strip().upper()
    if soi in _US_STATE_CODES and soi != "DE":
        out.add(soi)
    return out


def company_from_submissions(sub, tickers=None, exchanges=None):
    """One EDGAR submissions record -> one entity row (pure)."""
    facts = lei_match.edgar_facts(sub)
    sic = str(sub.get("sic") or "").strip()
    soi = facts["state_of_incorporation"]
    biz = next((a for a in facts["addresses"] if a["kind"] == "business"), None)
    country = (biz or {}).get("country") or ("US" if soi and len(soi) == 2 and not soi.isdigit() else None)
    cik = str(int(sub.get("cik"))) if sub.get("cik") else None
    return {
        "entity_id": "cik:%s" % cik, "kind": "company", "name": sub.get("name"),
        "aliases": facts["names"], "cik": cik, "lei": facts["lei"],
        "tickers": list(tickers or sub.get("tickers") or []),
        "exchanges": list(exchanges or sub.get("exchanges") or []),
        "sic": sic or None, "sector": SIC2_LABELS.get(sic[:2]) if sic else None,
        "state_of_incorporation": soi or None, "country": country,
        "addresses": json.dumps(facts["addresses"], sort_keys=True), "source": "sec_edgar",
    }


def sec_header_entity_rows(con, known_ids=None):
    """Build company entity rows from stored SEC 8-K / periodic headers for
    CIKs not yet in `known_ids`. Zero network; marks `source='sec_header'` so
    a later SEC submissions fetch can enrich them with full addresses, tickers
    and former names."""
    if known_ids is None:
        try:
            known_ids = {r[0] for r in con.execute("SELECT DISTINCT entity_id FROM raw_entities").fetchall()}
        except Exception:
            known_ids = set()
    q = """
        SELECT json_extract_string(meta, '$.cik') AS cik,
               arg_max(json_extract_string(meta, '$.company'), published_at) AS name,
               list(DISTINCT json_extract_string(meta, '$.company')) AS aliases,
               arg_max(json_extract_string(meta, '$.sic'), published_at) AS sic,
               arg_max(json_extract_string(meta, '$.state_of_incorporation'), published_at) AS soi
        FROM docs
        WHERE source IN ('sec_8k', 'sec_periodic')
          AND json_extract_string(meta, '$.cik') IS NOT NULL
        GROUP BY 1
    """
    out = []
    for cik_raw, name, aliases, sic, soi in con.execute(q).fetchall():
        try:
            cik = str(int(str(cik_raw).strip()))
        except Exception:
            continue
        eid = "cik:" + cik
        if eid in known_ids:
            continue
        clean_aliases = sorted({a.strip() for a in (aliases or []) if a and a.strip()})
        latest_name = (name or "").strip() or (clean_aliases[0] if clean_aliases else None)
        if not latest_name:
            continue
        sic_clean = (sic or "").strip() or None
        soi_clean = (soi or "").strip().upper() or None
        country = "US" if soi_clean in _US_STATE_CODES else None
        out.append({
            "entity_id": eid,
            "kind": "company",
            "name": latest_name,
            "aliases": clean_aliases,
            "cik": cik,
            "lei": None,
            "tickers": [],
            "exchanges": [],
            "sic": sic_clean,
            "sector": SIC2_LABELS.get(sic_clean[:2]) if sic_clean else None,
            "state_of_incorporation": soi_clean,
            "country": country,
            "addresses": "[]",
            "source": "sec_header",
        })
    return out


def institution_rows():
    return [dict(r, cik=None, lei=None, tickers=[], exchanges=[], sic=None, sector=None,
                 state_of_incorporation=None, addresses=None, source="seed") for r in SEED_INSTITUTIONS]


def load_subsidiaries(path=None):
    """Load declared parent-subsidiary pairs from a local free source, read-only.

    Checks (in order): explicit `path`, `<KAIJU_DATA>/text/subsidiaries.json`,
    or the unlocked DuckDB named by the `subsidiaries_db` setting (ring-1 Exhibit 21 /
    GLEIF edges in an entity-graph layout: edge, node_identifier, node_name). Returns a list of `{"parent_entity_id", "name", "source"}`
    dicts; returns [] if absent or locked.
    """
    candidates = [path] if path else [
        os.path.join(textstore.root(), "subsidiaries.json"),
        _settings.subsidiaries_db(),
    ]
    for p in candidates:
        if not p or not os.path.isfile(p):
            continue
        if p.endswith(".json"):
            try:
                data = json.load(open(p, encoding="utf-8"))
                return list(data.get("rows") if isinstance(data, dict) else data)
            except Exception:
                return []
        if p.endswith(".duckdb"):
            try:
                import duckdb
                c = duckdb.connect(p, read_only=True)
                try:
                    q = """
                        SELECT DISTINCT si.value, en.name, e.relation
                        FROM edge e
                        JOIN node_identifier si ON si.node_id = e.subject_node
                             AND si.scheme = 'cik' AND si.observed_to IS NULL
                        JOIN node_name en ON en.node_id = e.entity_node
                             AND en.observed_to IS NULL
                        WHERE e.ring = 1 AND e.observed_to IS NULL
                          AND en.name IS NOT NULL AND en.name != ''
                    """
                    out = []
                    for cik, name, rel in c.execute(q).fetchall():
                        try:
                            pid = "cik:%d" % int(cik)
                        except Exception:
                            continue
                        out.append({"parent_entity_id": pid, "name": name, "source": rel or "declared_ring1"})
                    return out
                finally:
                    c.close()
            except Exception:
                return []
    return []


# DOJ component prefix -> division entity_id (for sub-sections like "Criminal - Fraud Section").
_DOJ_PREFIX = (
    ("CRIMINAL -", "inst:doj-criminal"),
    ("CIVIL RIGHTS -", "inst:doj-civil-rights"),
    ("CIVIL -", "inst:doj-civil"),
    ("ENRD -", "inst:doj-enrd"),
)


def resolve_doj_component(index, component):
    """Map one DOJ `component` string to `(entity_id, usao_district_or_None)`.

    All 94 U.S. Attorney's Offices map to the single institution `inst:doj-usao`
    with the district name kept for `meta["usao_districts"]`.
    """
    raw = (component or "").strip()
    if not raw:
        return None, None
    up = raw.upper()
    if up.startswith("USAO -") or up.startswith("USAO-"):
        district = raw.split("-", 1)[1].strip()
        return ("inst:doj-usao" if "inst:doj-usao" in index.rows else None), (district or None)
    for pref, eid in _DOJ_PREFIX:
        if up.startswith(pref):
            return (eid if eid in index.rows else None), None
    eid, _why = index.resolve_institution(raw)
    return eid, None


class Index:
    """An in-memory lookup over entity rows: identifiers, institutions, company
    current/former/subsidiary aliases, suffix-stripped cores, and context metadata."""

    def __init__(self, rows, subsidiaries=None):
        self.rows = {r["entity_id"]: r for r in rows}
        self.by_cik = {str(int(r["cik"])): r["entity_id"] for r in rows if r.get("cik")}
        self.by_lei = {r["lei"]: r["entity_id"] for r in rows if r.get("lei")}
        self.by_ticker = collections.defaultdict(set)
        self.by_name = collections.defaultdict(set)
        self.by_inst = collections.defaultdict(set)
        self.by_comp_curr = collections.defaultdict(set)
        self.by_comp_form = collections.defaultdict(set)
        self.by_comp_sub = collections.defaultdict(set)
        self.by_core_curr = collections.defaultdict(set)
        self.by_core_form = collections.defaultdict(set)
        self.by_core_sub = collections.defaultdict(set)
        self.entity_states = {}
        self.entity_geo_states = {}
        self.entity_sic = {}
        self.entity_country = {}

        for r in self.rows.values():
            eid = r["entity_id"]
            is_company = r.get("kind") == "company"
            for t in r.get("tickers") or []:
                if t:
                    self.by_ticker[t.upper()].add(eid)
            all_names = [r.get("name")] + list(r.get("aliases") or [])
            for a in all_names:
                k = _key(a)
                if k:
                    self.by_name[k].add(eid)
                    if not is_company:
                        self.by_inst[k].add(eid)
            if is_company:
                self.entity_states[eid] = _entity_states(r)
                self.entity_geo_states[eid] = _entity_geo_states(r)
                self.entity_sic[eid] = (r.get("sic") or "").strip()
                self.entity_country[eid] = (r.get("country") or "").strip().upper() or None
                kn = _key(r.get("name"))
                if kn:
                    self.by_comp_curr[kn].add(eid)
                    cn = _core(kn)
                    if cn:
                        self.by_core_curr[cn].add(eid)
                for a in r.get("aliases") or []:
                    ka = _key(a)
                    if ka and ka != kn:
                        self.by_comp_form[ka].add(eid)
                        ca = _core(ka)
                        if ca and ca != _core(kn):
                            self.by_core_form[ca].add(eid)

        for sub in subsidiaries or ():
            pid = sub.get("parent_entity_id")
            if pid not in self.rows:
                continue
            ks = _key(sub.get("name"))
            if ks:
                self.by_comp_sub[ks].add(pid)
                cs = _core(ks)
                if cs:
                    self.by_core_sub[cs].add(pid)

    def resolve(self, text=None, cik=None, lei=None, ticker=None, country=None):
        """Return (entity_id, rule) or (None, reason). Never guesses."""
        if cik and str(int(cik)) in self.by_cik:
            return self.by_cik[str(int(cik))], "cik"
        if lei and lei in self.by_lei:
            return self.by_lei[lei], "lei"
        if ticker and len(self.by_ticker.get(ticker.upper(), ())) == 1:
            return next(iter(self.by_ticker[ticker.upper()])), "ticker"
        cands = self.by_name.get(_key(text), set()) if text else set()
        if len(cands) == 1:
            return next(iter(cands)), "name_unique"
        if len(cands) > 1 and country:
            want = jurisdictions.country(country)
            narrowed = [c for c in cands if self.rows[c].get("country") == want]
            if len(narrowed) == 1:
                return narrowed[0], "name+country"
        if not cands:
            return None, "no_match"
        return None, "ambiguous:%d" % len(cands)

    def resolve_institution(self, name):
        """Resolve an agency / central bank / government name strictly among
        institution rows (never collides with companies)."""
        k = _key(name)
        if not k:
            return None, "no_match"
        cands = self.by_inst.get(k, set())
        if len(cands) == 1:
            return next(iter(cands)), "inst_exact"
        if not cands:
            return None, "no_match"
        return None, "ambiguous:%d" % len(cands)

    def _narrow_company(self, cands, state=None, country=None, sic_prefixes=None):
        """Disambiguate multiple candidate company ids using state, industry,
        or country. Never guesses if still ambiguous."""
        pool = list(cands)
        if state:
            st = state.strip().upper()
            if len(st) > 2:
                st = jurisdictions.US_STATES.get(st, st)
            if st in _US_STATE_CODES:
                hit = [c for c in pool if st in self.entity_states.get(c, ())]
                if len(hit) == 1:
                    return hit[0], "state"
                if hit:
                    pool = hit
        if sic_prefixes:
            hit = [c for c in pool if self.entity_sic.get(c, "")[:2] in sic_prefixes]
            if len(hit) == 1:
                return hit[0], "industry"
            if hit:
                pool = hit
        if country:
            want = jurisdictions.country(country)
            if want:
                hit = [c for c in pool if self.entity_country.get(c) == want]
                if len(hit) == 1:
                    return hit[0], "country"
        # Prefer cik over lei when both represent the exact same issuer
        ciks = [c for c in pool if c.startswith("cik:")]
        leis = [c for c in pool if c.startswith("lei:")]
        if len(ciks) == 1 and leis and len(ciks) + len(leis) == len(pool):
            return ciks[0], "cik_over_lei"
        return None, "ambiguous:%d" % len(pool)

    def _core_ok(self, raw_name, core_str, eid, state=None, country=None, sic_prefixes=None):
        """Guard suffix-stripped core matches against short strings, common
        English words, and cross-industry/foreign legal-form collisions."""
        toks = core_str.split()
        if not toks:
            return False, "blocked_short"
        if len(toks) == 1:
            w = toks[0]
            has_digit = any(ch.isdigit() for ch in w)
            if len(w) < 4 and not (has_digit and len(w) >= 2):
                return False, "blocked_short"
            if w in COMMON_CORE_WORDS:
                # Common single word requires industry OR non-DE state confirmation
                esic = self.entity_sic.get(eid, "")
                ind_ok = bool(sic_prefixes and esic and esic[:2] in sic_prefixes)
                st_ok = False
                if state:
                    st = state.strip().upper()
                    st = jurisdictions.US_STATES.get(st, st) if len(st) > 2 else st
                    st_ok = st in self.entity_geo_states.get(eid, ())
                if not (ind_ok or st_ok):
                    return False, "blocked_common"
            # When the legal form changed (or is absent) on a 1-word core and the
            # entity has a known SIC that contradicts the source's domain, reject.
            esic = self.entity_sic.get(eid, "")
            if sic_prefixes and esic and esic[:2] not in sic_prefixes:
                raw_form = _trailing_legal_form(raw_name)
                ent_form = _trailing_legal_form(self.rows[eid].get("name"))
                if raw_form != ent_form or raw_form in _FOREIGN_FORMS:
                    return False, "blocked_industry_mismatch"
        else:
            if len(core_str) < 4:
                return False, "blocked_short"
            if all(t in COMMON_CORE_WORDS for t in toks):
                esic = self.entity_sic.get(eid, "")
                if not (sic_prefixes and esic and esic[:2] in sic_prefixes):
                    return False, "blocked_common"
        return True, "ok"

    def resolve_company(self, name, state=None, country=None, sic_prefixes=None):
        """Resolve a structured company name (openFDA firm, ClinicalTrials
        sponsor, court party) strictly among companies.

        Tier order: exact current name -> exact former name -> exact declared
        subsidiary -> suffix-stripped core (current -> former -> subsidiary),
        narrowed by state / industry / country when multiple entities collide.
        """
        k = _key(name)
        if not k:
            return None, "no_match"

        # Tiers 1-3: exact normalised name (current, former, declared subsidiary)
        for table, tag in (
            (self.by_comp_curr, "company_exact"),
            (self.by_comp_form, "company_former_exact"),
            (self.by_comp_sub, "company_sub_exact"),
        ):
            cands = table.get(k)
            if not cands:
                continue
            if len(cands) == 1:
                return next(iter(cands)), tag
            eid, why = self._narrow_company(cands, state=state, country=country, sic_prefixes=sic_prefixes)
            if eid:
                return eid, "%s+%s" % (tag, why)
            return None, why

        # Tiers 4-6: suffix-stripped core (guarded)
        c = _core(k)
        if not c:
            return None, "no_match"
        for table, tag in (
            (self.by_core_curr, "company_core"),
            (self.by_core_form, "company_core_former"),
            (self.by_core_sub, "company_core_sub"),
        ):
            cands = table.get(c)
            if not cands:
                continue
            if len(cands) == 1:
                eid = next(iter(cands))
                ok, reason = self._core_ok(name, c, eid, state=state, country=country, sic_prefixes=sic_prefixes)
                return (eid, tag) if ok else (None, reason)
            eid, why = self._narrow_company(cands, state=state, country=country, sic_prefixes=sic_prefixes)
            if eid:
                ok, reason = self._core_ok(name, c, eid, state=state, country=country, sic_prefixes=sic_prefixes)
                return (eid, "%s+%s" % (tag, why)) if ok else (None, reason)
            return None, why

        return None, "no_match"


def save(rows):
    """Write entity rows to the text store's `entities` table."""
    out = []
    for r in rows:
        r = dict(r)
        r["recorded_at"] = textstore._now()
        out.append(r)
    return textstore.append("entities", out)


def filing_life(con):
    """entity_id -> (first, last) day it filed with the SEC, from the stored filings."""
    try:
        from . import namelink
        return {e: (namelink.ny_day(a), namelink.ny_day(b)) for e, a, b in con.execute(
            """SELECT entity_ids[1], min(published_at), max(published_at) FROM raw_documents
               WHERE source IN ('sec_8k', 'sec_periodic') AND len(entity_ids) > 0 AND entity_ids[1] LIKE 'cik:%'
               GROUP BY 1""").fetchall()}
    except Exception:
        return {}


def load_index(subsidiaries=None):
    """Load the entity index: merges seed institutions with stored entity rows
    (stored rows win on entity_id) so agencies survive once companies exist."""
    con = textstore.view(events=False)
    try:
        cols = [c[0] for c in con.execute("DESCRIBE raw_entities").fetchall()]
        rows = [dict(zip(cols, t)) for t in con.execute(
            "SELECT * FROM raw_entities QUALIFY row_number() OVER (PARTITION BY entity_id ORDER BY recorded_at DESC) = 1").fetchall()]
    except Exception:
        rows = []
    life = filing_life(con)
    merged = {r["entity_id"]: r for r in institution_rows()}
    for r in rows:
        merged[r["entity_id"]] = r
    subs = load_subsidiaries() if subsidiaries is None else subsidiaries
    index = Index(list(merged.values()), subsidiaries=subs)
    index.life = life
    return index


# ---- network (isolated; not used by the tests) ------------------------------

TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK%010d.json"


def fetch_company_tickers():
    """Every listed SEC filer with ticker and exchange (one small file)."""
    from . import net
    data, _ = net.get_json(TICKERS_URL)
    f = data["fields"]
    return [dict(zip(f, row)) for row in data["data"]]


def fetch_submissions(cik):
    from . import net
    data, _ = net.get_json(SUBMISSIONS_URL % int(cik))
    return data
