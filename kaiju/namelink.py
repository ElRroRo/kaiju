"""Link structured names and short text to Kaiju's entity spine.

Every link is produced by an explicit rule and recorded with its rule name;
ambiguous or unconfirmed names stay unlinked and are counted by reason.

Rules in strength order:
1. Identifier (`cik`, `lei`): exact registry id on SEC / EU filings.
2. Institution mapping (`inst_agency`, `inst_doj_component`, `inst_source`,
   `inst_collection`, `inst_presidential`): Federal Register agencies, DOJ
   components (with USAO districts stored in meta), Congress/GovInfo.
3. Structured company fields (`openfda` firm, `clinicaltrials` industry
   sponsor): exact normalised current/former/declared-subsidiary name, DBA and
   site-suffix splits, explicit parent phrases, then guarded suffix-stripped
   core with common-word, length and industry/state checks.
4. Short text (`doj_press` title/teaser, `federal_register` title/abstract,
   `courtlistener` case name, `govinfo`/`congress` title):
   - explicit exchange ticker (`text_ticker_exch`), e.g. `(NYSE: JPM)`;
   - parenthetical ticker confirmed by the immediately preceding company name
     (`text_ticker_paren`), e.g. `General Electric Company (GE)`;
   - corporate-form anchored name (`text_corp_curr`, `text_corp_form`,
     `text_corp_sub`) with a strict left-boundary guard so a longer company
     name is never sliced into an unrelated suffix;
   - multi-word distinctive company core paired with a second signal: matching
     SIC sector (`text_core+industry`) or non-DE business state (`text_core+state`).

Pure functions, zero network, pure ASCII by project convention.
"""

import collections
import datetime as _dt
import re
import zoneinfo

from . import spine
from .resolve import jurisdictions

# Domain SIC-2 prefixes for structured sources and Federal Register agencies.
OPENFDA_SIC = {
    "recall_drug": ("28", "51", "59", "80", "87"),
    "recall_device": ("28", "35", "36", "38", "50", "51", "59", "80", "87"),
    "recall_food": ("01", "02", "20", "28", "51", "53", "54", "58", "59"),
}
OPENFDA_SIC_ALL = ("01", "02", "20", "28", "35", "36", "38", "50", "51", "53", "54", "58", "59", "80", "87")
CLINICALTRIALS_SIC = ("28", "38", "50", "51", "59", "80", "87")

AGENCY_SIC = {
    "inst:fda": ("20", "28", "38", "51", "59", "80"),
    "inst:hhs": ("28", "38", "51", "59", "63", "80"),
    "inst:ferc": ("13", "29", "49"),
    "inst:doe": ("12", "13", "29", "36", "49"),
    "inst:nrc": ("49",),
    "inst:dot": ("37", "40", "42", "44", "45"),
    "inst:sec": ("60", "61", "62", "63", "64", "65", "67"),
    "inst:fdic": ("60", "61", "67"),
    "inst:occ": ("60", "61", "67"),
    "inst:cfpb": ("60", "61", "62", "63", "64", "67"),
    "inst:cftc": ("60", "62", "67"),
    "inst:us-fed": ("60", "61", "62", "67"),
    "inst:fhfa": ("60", "61", "65", "67"),
    "inst:ncua": ("60", "61"),
    "inst:fcc": ("48",),
    "inst:epa": ("12", "13", "28", "29", "33", "37", "49"),
    "inst:usda": ("01", "02", "07", "20", "51", "54"),
    "inst:doj-enrd": ("10", "12", "13", "28", "29", "33", "49"),
}

# Text-level industry cues -> compatible SIC-2 prefixes for second-signal confirmation.
INDUSTRY_PATTERNS = [
    (re.compile(r"\b(bank|banking|mortgage|loan|lender|credit|broker|securities|trading|"
                r"insider trading|hedge fund|investment|fiduciary|forex|libor|money laundering|"
                r"bank secrecy|foreclosure|brokerage|depositor)\b", re.I),
     ("60", "61", "62", "67")),
    (re.compile(r"\b(insur\w+|policyholder|underwrit\w+|health plan|medicare|medicaid)\b", re.I),
     ("63", "64", "80")),
    (re.compile(r"\b(drug|pharma\w+|fda|biotech|clinical trial|vaccine|prescription|opioid|"
                r"misbrand\w+|medical device|hospital|healthcare|health care|pharmacy|kickback)\b", re.I),
     ("28", "38", "50", "51", "59", "80")),
    (re.compile(r"\b(airline|airways|aviation|aircraft|airplanes?|faa|turbofan|turboprop|"
                r"aerospace|flight|airport)\b", re.I),
     ("37", "45")),
    (re.compile(r"\b(railroad|railway|freight|locomotive|trucking|shipping|maritime|"
                r"automaker|automobile|vehicle|motor|fuel economy|auto parts)\b", re.I),
     ("37", "40", "42", "44", "55")),
    (re.compile(r"\b(pipeline|natural gas|electric|utility|nuclear|power plant|ferc|"
                r"refiner\w+|oilfield|petroleum|coal|solar|wind|clean air|clean water|"
                r"superfund|liquefaction|lng)\b", re.I),
     ("12", "13", "29", "49")),
    (re.compile(r"\b(telecom\w+|wireless|broadband|fcc|cable|broadcast|satellite|spectrum)\b", re.I),
     ("48",)),
    (re.compile(r"\b(software|cyber|data breach|semiconductor|chip|cloud|internet|platform|"
                r"social media)\b", re.I),
     ("35", "36", "73")),
    (re.compile(r"\b(food|meat|poultry|usda|grocery|supermarket|restaurant|retailer|retail store)\b", re.I),
     ("20", "51", "53", "54", "58", "59")),
]

# Single-word cores too generic to match via corporate-form extraction in prose.
GENERIC_SINGLE = set(spine.COMMON_CORE_WORDS) | {
    "ADVISORS", "AFFILIATE", "AFFILIATES", "AIRLINES", "AIRWAYS", "ASSOCIATES", "BANK",
    "BRANDS", "BROADCASTING", "CHEMICAL", "CHEMICALS", "CLINICAL", "COMMUNICATIONS",
    "CONSTRUCTION", "CONSULTING", "CONTRACTING", "COPPER", "CREDIT", "DEFENSE",
    "DENTAL", "DEVELOPMENT", "DIAGNOSTIC", "DIAGNOSTICS", "DIGITAL", "DISTRIBUTION",
    "ELECTRIC", "ENGINEERING", "ENTERPRISES", "ENTERTAINMENT", "EQUIPMENT", "FINANCE",
    "FINANCIAL", "FINANCING", "FOUNDATION", "FUEL", "FUELS", "GAMING", "GLASS",
    "GROCERY", "HOSPITAL", "HOTEL", "HOTELS", "INDUSTRIES", "INSTITUTE", "INVESTMENT",
    "INVESTMENTS", "LEASING", "LENDING", "LOGISTICS", "MANAGEMENT", "MANUFACTURING",
    "MARKETING", "MEDIA", "METAL", "METALS", "MINERAL", "MINERALS", "MINING", "MORTGAGE",
    "MOTORS", "NETWORKS", "NUCLEAR", "OPERATING", "OPTICAL", "PAPER", "PARENT",
    "PETROLEUM", "PHARMACEUTICALS", "PHARMACY", "PIPELINE", "PLASTIC", "PLASTICS",
    "PRECISION", "PRODUCTS", "PROPERTIES", "PUBLISHING", "RAILROAD", "RAILWAY", "REALTY",
    "RENEWABLE", "RESORT", "RESORTS", "RESOURCES", "RESTAURANT", "RETAIL", "SHIPPING",
    "SOFTWARE", "SPORTS", "STORES", "SUBSIDIARY", "SUPPLY", "SURGICAL", "TECHNOLOGIES",
    "TECHNOLOGY", "TELEPHONE", "TEXTILE", "TEXTILES", "THERAPEUTICS", "TIMBER",
    "TRADING", "TRANSPORT", "TRUCKING", "UTILITY", "UTILITIES", "VENTURES", "WHOLESALE",
}

# Tokens considered generic/geographic when checking whether a 2+ word core has
# at least one distinctive company word for non-corp-form short-text matching.
COMMON_MULTI_TOKENS = (
    GENERIC_SINGLE
    | set(jurisdictions.US_STATES.keys())
    | set(jurisdictions.COUNTRIES.keys())
    | {"THE", "OF", "AND", "IN", "FOR", "TO", "ON", "AT", "BY", "WITH", "A", "AN",
       "US", "USA", "UNITED", "STATES", "BANKS", "BANKING", "BANCORP", "SAVINGS",
       "FUNDS", "HEALTHCARE", "PHARMACEUTICAL", "DRUG", "CHILDREN", "SENIOR",
       "CITY", "COUNTY", "PARISH", "TOWN", "VILLAGE", "BOROUGH", "MUNICIPAL",
       "METROPOLITAN", "INTERSTATE", "CONTINENTAL", "MERCHANT", "BUSINESS", "SMALL",
       "CORPORATE", "SPECIAL", "ASSOCIATED", "CONSOLIDATED", "INTEGRATED", "CLEAN",
       "REAL", "ESTATE", "CORP", "INC", "CO", "LTD", "LLC", "PLC",
       "INSTITUTION", "INSTITUTIONS", "NETWORK", "PEER", "PEERS",
       "ASSET", "ASSETS", "BACKED", "SECURITIES", "STUDENT", "LOANS", "CONSUMER",
       "HOUSING", "BONDS", "BOND", "DEBT", "DERIVATIVES", "FUTURES", "OPTIONS",
       "COMMODITY", "COMMODITIES",
       # Street, building and geographic place words (prevents "State Street", "El Paso")
       "STREET", "AVENUE", "ROAD", "BOULEVARD", "LANE", "DRIVE", "PLAZA", "PARK",
       "PLACE", "COURT", "CENTER", "CENTRE", "TOWER", "BUILDING", "MALL", "STATION",
       "AIRPORT", "PORT", "CAPE", "BEACH", "SPRINGS", "FALLS", "HILLS", "HILL",
       "CREEK", "POINT", "VIEW", "RIDGE", "WOODS", "GROVE", "HEIGHTS", "GARDENS",
       "MEADOWS", "FIELDS", "FOREST", "DESERT", "CANYON", "PLAINS", "ARBOR",
       "EL", "LA", "LAS", "LOS", "SAN", "SANTA", "SANTO", "SAINT", "ST", "FORT", "FT",
       "MOUNT", "MT", "DEL", "PASO", "JOSE", "DIEGO", "ANTONIO", "FRANCISCO",
       "ANGELES", "VEGAS", "ORLEANS", "WORTH", "LAUDERDALE", "WAYNE", "RAPIDS",
       "BATON", "DES", "MOINES", "BOCA", "RATON", "PALM", "SALT", "LITTLE", "BIG",
       "LONG", "SHORT", "UPPER", "LOWER", "INNER", "OUTER", "DOWNTOWN", "UPTOWN",
       "MIDTOWN", "CEDAR", "SIOUX", "CHAPEL", "MYRTLE", "NEWPORT", "WICHITA",
       # Commodity / industry nouns (prevents "Renewable Fuel", "Natural Gas", etc.)
       "CARBON", "HYDRO", "THERMAL", "BIOFUEL", "ETHANOL", "DIESEL", "GASOLINE",
       "PROPANE", "COAL", "URANIUM", "LITHIUM", "BATTERY", "SEMICONDUCTOR",
       "INTERNET", "WIRELESS", "BROADBAND", "TELECOM", "SATELLITE", "CABLE",
       "CYBER", "CLOUD", "ROBOTICS", "AUTOMOTIVE", "AEROSPACE", "AVIATION",
       "MARITIME", "FREIGHT", "RAIL", "TRANSIT", "WASTE", "RECYCLING",
       "ENVIRONMENTAL", "AGRICULTURE", "AGRICULTURAL", "FARM", "FARMS", "RANCH",
       "DAIRY", "MEAT", "POULTRY", "SEAFOOD", "BEVERAGE", "BEVERAGES", "BREWING",
       "SPIRITS", "TOBACCO", "CANNABIS", "APPAREL", "FOOTWEAR", "FURNITURE",
       "LUMBER", "PACKAGING", "RUBBER", "CEMENT", "CONCRETE", "AGGREGATES",
       "ALUMINUM", "TITANIUM", "NICKEL", "ZINC"}
)

# Capitalised words allowed immediately to the left of a corporate-form company
# name in Title-Case headlines without indicating we sliced mid-name.
BOUNDARY_WORDS = {
    "THE", "A", "AN", "OF", "FOR", "IN", "ON", "AT", "TO", "BY", "FROM", "WITH",
    "AND", "OR", "AS", "AGAINST", "BETWEEN", "ABOUT", "OVER", "UNDER", "INTO",
    "THROUGH", "DURING", "BEFORE", "AFTER", "THAT", "THIS", "WHICH", "INCLUDING",
    "REGARDING", "CONCERNING", "RELATING", "SUCH", "CERTAIN", "FORMER", "OTHER",
    "VARIOUS", "MATTER", "RE", "EX", "PARTE", "VS", "V", "INVOLVING", "TARGETING",
    "DEFRAUD", "DEFRAUDING", "COMPANY", "CORPORATION", "FIRM", "BANK", "MAKER",
    "MANUFACTURER", "INSURER", "RETAILER", "UTILITY", "OPERATOR", "SUPPLIER",
    "CONTRACTOR", "DEFENDANT", "PLAINTIFF", "PETITIONER", "RESPONDENT", "APPELLANT",
    "APPELLEE", "DEBTOR", "NOTICE", "ORDER", "APPROVAL", "APPLICATION", "PETITION",
    "COMPLAINT", "INDICTMENT", "SETTLEMENT", "AGREEMENT", "MERGER", "ACQUISITION",
    "TAKEOVER", "SALE", "PURCHASE", "FILING", "ACTION", "CASE", "SUIT", "LAWSUIT",
    "CHARGES", "SUES", "SUED", "FINED", "PAY", "PAYS", "AGREES", "AGREED", "PLEADS",
    "PLEAD", "PLEADED", "SENTENCED", "CONVICTED", "CHARGED", "INDICTED", "SETTLES",
    "SETTLED", "RESOLVES", "RESOLVED", "DIRECTIVES", "CONDITIONS", "EXEMPTION",
    "WAIVER", "AMENDMENT", "LICENSE", "PERMIT", "TARIFF", "RATE", "RATES",
    "SUBSIDIARY", "SUBSIDIARIES", "AFFILIATE", "AFFILIATES", "EXECUTIVE", "EMPLOYEE",
    "OFFICER", "DIRECTOR", "OWNER", "CEO", "CFO", "PRESIDENT", "CHAIRMAN", "FOUNDER",
    "MANAGER", "TRADER", "BROKER", "AGENT", "ATTORNEY", "LAWYER", "PHARMACIST",
    "DOCTOR", "PHYSICIAN", "PROHIBITING", "PROHIBIT", "AUTHORIZING", "DIRECTING",
    "REQUIRING", "ESTABLISHING", "KNOWN", "FORMERLY", "DOING", "BUSINESS", "CALLED",
    "NAMED", "OWNED", "OPERATED", "CONTROLLED", "ACQUIRED", "MERGED", "BOUGHT",
    "SOLD", "BOTH", "ALSO", "AMONG", "USING", "VIA", "RECALL", "RECALLS",
}

# Corporate-form anchor regex: short 2-3 letter forms without dots (LP, AG, NA,
# NV, SA, FSB) require uppercase so ordinary lowercase prose never triggers them.
_CORP_ANCHOR = re.compile(
    r"\b(?:"
    r"Inc\.?|Incorporated|Corp\.?|Corporation|L\.L\.C\.?|LLC|Ltd\.?|Limited|"
    r"P\.L\.C\.?|PLC|L\.L\.P\.?|LLP|L\.P\.|N\.A\.|N\.V\.|S\.A\.|GmbH|"
    r"Co\.|Company|Bancorp(?:oration)?|F\.S\.B\.?"
    r"|(?-i:LP|AG|NA|NV|SA|FSB)"
    r")(?=$|[\s,;:\)\]\-\'/])",
    re.I,
)
_SEG_SPLIT = re.compile(
    r"[;:\(\)\[\]\?\!\n]"
    r"|(?<!\b[A-Z])(?<!\bSt)(?<!\bMt)(?<!\bMr)(?<!\bMs)(?<!\bDr)"
    r"(?<!\bCo)(?<!\bInc)(?<!\bCorp)(?<!\bLtd)(?<!\bNo)(?<!\bU\.S)\.\s+"
    r"|\s+v\.?\s+|\s+vs\.?\s+",
    re.I,
)
_EXCH_TICKER = re.compile(
    r"[\(\[]\s*(?:NYSE(?:\s+American)?|NASDAQ|Nasdaq|AMEX|OTC(?:QX|QB|BB)?)\s*[:\-]\s*"
    r"([A-Z]{1,5}(?:[.-][A-Z])?)\s*[\)\]]"
)
_PAREN_TICKER = re.compile(r"[\(\[]\s*([A-Z]{2,5})\s*[\)\]]")
_CAP_RUN = re.compile(
    r"\b[A-Z][A-Za-z0-9&'.-]*(?:\s+(?:of|the|and|&|for|[A-Z][A-Za-z0-9&'.-]*)){1,5}\b"
)

# Structured-field cleanup patterns (openFDA firm, ClinicalTrials sponsor).
_DBA_SPLIT = re.compile(r"\b(?:d/?b/?a|doing\s+business\s+as)\b", re.I)
_CT_SUB_OF = re.compile(r"\b(?:wholly\s+owned\s+)?subsidiary\s+of\s+(.+)$", re.I)
_CT_TO_FORM = re.compile(r"\bto\s+form\s+(.+)$", re.I)
_CT_A_CO = re.compile(r",\s*a\s+([A-Z][A-Za-z0-9&\s.-]{2,40}?)\s+Company\s*$", re.I)

# Full US state names for extracting state hints from USAO districts / courts.
_STATE_NAME_PAT = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(jurisdictions.US_STATES, key=len, reverse=True)) + r")\b",
    re.I,
)
_US_STATES_SET = set(jurisdictions.US_STATES.values())


def _multi_core_map(index):
    """Lazily build and cache `(core_map, first_bigrams)` for unique, non-generic 2+ word company cores on `index`:
    core -> (entity, whether the core is a declared subsidiary's and not the company's own name)."""
    cached = getattr(index, "_namelink_multi_cores", None)
    if cached is not None:
        return cached
    out = {}
    first_bigrams = set()
    for table, is_sub in ((index.by_core_curr, False), (index.by_core_sub, True)):
        for core_str, eids in table.items():
            if core_str in out or len(eids) != 1:
                continue
            toks = core_str.split()
            if len(toks) < 2:
                continue
            if not any(t not in COMMON_MULTI_TOKENS and len(t) >= 4 for t in toks):
                continue
            eid = next(iter(eids))
            if index.entity_sic.get(eid) or index.entity_geo_states.get(eid):
                out[core_str] = (eid, is_sub)
                first_bigrams.add((toks[0], toks[1]))
    res = (out, first_bigrams)
    index._namelink_multi_cores = res
    return res


def states_in_text(text):
    """Return set of 2-letter US state codes named in `text` (full state names)."""
    if not text:
        return set()
    out = set()
    for m in _STATE_NAME_PAT.finditer(text):
        code = jurisdictions.US_STATES.get(m.group(1).upper())
        if code:
            out.add(code)
    return out


def sic_prefixes_in_text(text):
    """Return set of SIC-2 prefixes implied by industry terms in `text`."""
    if not text:
        return set()
    out = set()
    for pat, prefs in INDUSTRY_PATTERNS:
        if pat.search(text):
            out.update(prefs)
    return out


# Words that can appear inside multi-word company names (e.g. Bank of America).
_INNER_CONNECTORS = {"OF", "THE", "AND", "&", "FOR", "IN", "ON", "AT", "BY", "TO"}
_NAME_NOUNS = {"BANK", "COMPANY", "CORPORATION", "FIRM", "TRUST", "ESTATE", "INSURER", "UTILITY"}

# Words that break Title-Case runs cleanly into candidate company spans.
_RUN_BREAKERS = (BOUNDARY_WORDS - _INNER_CONNECTORS - _NAME_NOUNS) | {
    "RECALLS", "ANNOUNCES", "ANNOUNCED", "FILES", "FILED", "ENTERS", "ENTERED",
    "ORDERED", "ADMITS", "ADMITTED", "FACES", "FACING", "RECEIVES", "RECEIVED",
    "OBTAINS", "OBTAINED", "SEEKS", "SOUGHT", "JOINS", "JOINED", "REQUIRES",
    "REQUIRED", "GRANTS", "GRANTED", "APPROVES", "APPROVED", "DENIES", "DENIED",
    "WITHDRAWS", "WITHDREW", "ISSUES", "ISSUED", "RELEASES", "RELEASED",
    "REMAINS", "BECOMES", "BECAME", "ACQUIRES", "MERGES", "SELLS", "BUYS",
    "NEAR", "HELD", "CEREMONY", "YESTERDAY", "TODAY", "MONDAY", "TUESDAY",
    "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY",
}


_STRIP_CHARS = ".,;:!?\"'()[]{}-/"
_LOC_PRE = re.compile(r"\b(?:in|at|of|from|near|to)\s+$", re.I)
_LOC_POST = re.compile(r"^\s*(?:,\s*[A-Z][a-zA-Z.]+|\s+[-]{1,2}\s|" + "[\u2013\u2014]" + r")")


def _cap_candidate_spans(text):
    """Yield `(span, start, end)` for clean capitalized multi-word spans from
    `text`, splitting Title-Case headlines at verb/role boundaries without
    slicing inside proper names."""
    for m in _CAP_RUN.finditer(text):
        run = m.group(0)
        base = m.start()
        toks = run.split()
        cur = []
        cur_start = base
        pos = 0
        for tok in toks:
            idx = run.find(tok, pos)
            pos = idx + len(tok)
            clean = tok.strip(_STRIP_CHARS)
            if clean.upper() in _RUN_BREAKERS:
                if len(cur) >= 2:
                    yield " ".join(cur), cur_start, base + idx
                cur = []
            else:
                if not cur:
                    cur_start = base + idx
                cur.append(tok)
        if len(cur) >= 2:
            yield " ".join(cur), cur_start, m.end()


def _add_match(found, index, eid, rule, span):
    if eid not in found:
        found[eid] = {
            "entity_id": eid,
            "rule": rule,
            "span": span.strip(),
            "name": index.rows[eid].get("name"),
        }


_NON_ALNUM = re.compile(r"[^A-Z0-9]+")


def extract_companies(index, text, states=None, sic_prefixes=None, detect_text_states=False):
    """Find company mentions inside short text using strict precision rules.

    Returns `(matches, rejected_reasons)`:
    - `matches`: list of `{"entity_id", "rule", "span", "name"}` (unique by id)
    - `rejected_reasons`: `collections.Counter` of unlinked candidate reasons.
    """
    reasons = collections.Counter()
    if index is None or not text:
        return [], reasons
    found = {}
    base_states = {s.upper() for s in (states or ()) if s and s.upper() in _US_STATES_SET and s.upper() != "DE"}
    base_sics = set(sic_prefixes or ())
    lazy = {"sics": None, "states": None}

    def get_sics():
        if lazy["sics"] is None:
            lazy["sics"] = base_sics | sic_prefixes_in_text(text)
        return lazy["sics"]

    def get_states():
        if lazy["states"] is None:
            if detect_text_states:
                lazy["states"] = base_states | (states_in_text(text) - {"DE"})
            else:
                lazy["states"] = base_states
        return lazy["states"]

    # 1-2. Ticker in brackets (only scan regexes when a bracket is present)
    if "(" in text or "[" in text:
        for m in _EXCH_TICKER.finditer(text):
            tk = m.group(1).upper()
            cands = index.by_ticker.get(tk)
            if not cands:
                reasons["ticker_no_match"] += 1
            elif len(cands) == 1:
                _add_match(found, index, next(iter(cands)), "text_ticker_exch", m.group(0))
            else:
                reasons["ambiguous_ticker:%d" % len(cands)] += 1

        for m in _PAREN_TICKER.finditer(text):
            tk = m.group(1).upper()
            cands = index.by_ticker.get(tk)
            if not cands or len(cands) != 1:
                continue
            eid = next(iter(cands))
            if eid in found:
                continue
            pre_raw = text[max(0, m.start() - 80):m.start()]
            pre_key = spine._key(pre_raw)
            pre_core = spine._core(pre_key)
            ec = spine._core(index.rows[eid].get("name"))
            if ec and len(ec) >= 4 and (pre_key.endswith(ec) or pre_core.endswith(ec)):
                nwords = len(ec.split()) + 1
                pre_toks = pre_raw.split()
                span = (" ".join(pre_toks[-nwords:]) + " " + m.group(0)).strip()
                _add_match(found, index, eid, "text_ticker_paren", span)

    # 3. Corporate-form anchored extraction with strict left-boundary guard
    for m in _CORP_ANCHOR.finditer(text):
        pre = text[max(0, m.start() - 120):m.end()]
        seg = _SEG_SPLIT.split(pre)[-1].strip()
        toks = seg.split()
        if len(toks) < 2:
            continue
        matched = False
        for L in range(min(8, len(toks)), 1, -1):
            cand_toks = toks[-L:]
            if L < len(toks):
                prev_tok = toks[-L - 1]
                # Never slice after "&" or "and" joining proper nouns (e.g. "Kellogg, Brown & Root Inc.")
                if prev_tok == "&":
                    continue
                if prev_tok.upper() == "AND" and L + 1 < len(toks):
                    pp = toks[-L - 2].strip(_STRIP_CHARS)
                    if pp and pp[0].isupper() and pp.upper() not in BOUNDARY_WORDS and len(cand_toks) <= 2:
                        continue
                prev_clean = prev_tok.strip(_STRIP_CHARS)
                if (prev_clean and prev_clean[0].isupper()
                        and prev_clean.upper() not in BOUNDARY_WORDS
                        and not prev_tok.endswith((",", ";", ":", "-", "--"))):
                    continue
            lead_clean = cand_toks[0].strip(_STRIP_CHARS)
            if not lead_clean or not (lead_clean[0].isupper() or lead_clean[0].isdigit()):
                continue
            if lead_clean.upper() in BOUNDARY_WORDS and lead_clean.upper() != "THE":
                continue
            if _PLACE_HEAD.search(" ".join(toks[:-L]) + " "):       # "Hospital of El Paso, LLC" is not El Paso LLC
                continue
            cand = " ".join(cand_toks)
            k = spine._key(cand)
            c = spine._core(k)
            if not c or len(c) < 3:
                reasons["blocked_short"] += 1
                continue
            if len(c.split()) == 1 and c in GENERIC_SINGLE:
                reasons["blocked_generic"] += 1
                continue
            for table, rule in (
                (index.by_comp_curr, "text_corp_curr"),
                (index.by_comp_form, "text_corp_form"),
                (index.by_comp_sub, "text_corp_sub"),
            ):
                cands = table.get(k)
                if not cands:
                    continue
                if len(cands) == 1:
                    _add_match(found, index, next(iter(cands)), rule, cand)
                    matched = True
                    break
                gs = get_states()
                eid, why = index._narrow_company(
                    cands,
                    state=next(iter(gs), None) if len(gs) == 1 else None,
                    sic_prefixes=get_sics() or None,
                )
                if eid:
                    _add_match(found, index, eid, "%s+%s" % (rule, why), cand)
                    matched = True
                    break
                reasons[why] += 1
                matched = True
                break
            if matched:
                break

    # 4. Multi-word distinctive core + second signal (industry or non-DE state)
    multi, first_bigrams = _multi_core_map(index)
    for span, s_start, s_end in _cap_candidate_spans(text):
        stoks = span.split()
        while stoks and stoks[0].upper() in _INNER_CONNECTORS and stoks[0].upper() != "THE":
            stoks.pop(0)
        while stoks and stoks[-1].upper() in _INNER_CONNECTORS:
            stoks.pop()
        if len(stoks) < 2:
            continue
        # Fast 2-word prefix filter avoids normalisation on ~99% of spans.
        lead_idx = 1 if stoks[0].upper() == "THE" and len(stoks) > 2 else 0
        t0, t1 = stoks[lead_idx], stoks[lead_idx + 1]
        if "-" not in t0 and "&" not in t0 and "-" not in t1 and "&" not in t1:
            b0 = t0.replace(".", "").strip(_STRIP_CHARS).upper()
            b1 = t1.replace(".", "").strip(_STRIP_CHARS).upper()
            if (b0, b1) not in first_bigrams and len(b0) > 1 and len(b1) > 1:
                continue
        clean_span = " ".join(stoks)
        c = spine._core(clean_span)
        eid, is_sub = multi.get(c) or (None, False)
        if not eid or eid in found:
            continue
        tag = "text_core_sub" if is_sub else "text_core"
        esic = index.entity_sic.get(eid, "")
        estates = index.entity_geo_states.get(eid, set())
        sics = get_sics()
        if sics and esic and esic[:2] in sics:
            _add_match(found, index, eid, tag + "+industry", clean_span)
        else:
            gs = get_states()
            if gs and estates and (gs & estates):
                # Do not treat a geographic dateline/location ("in El Paso", "El Paso, TX") as a company.
                pre_ctx = text[max(0, s_start - 10):s_start]
                post_ctx = text[s_end:s_end + 16]
                if _LOC_PRE.search(pre_ctx) or _LOC_POST.match(post_ctx):
                    reasons["blocked_location_context"] += 1
                else:
                    _add_match(found, index, eid, tag + "+state", clean_span)
            else:
                reasons["blocked_no_second_signal"] += 1

    return list(found.values()), reasons


def _resolve_openfda_firm(index, firm, state=None, country=None, kind=None):
    """Structured openFDA recalling_firm resolution with DBA and site-suffix fallbacks."""
    sics = OPENFDA_SIC.get(kind, OPENFDA_SIC_ALL)
    eid, rule = index.resolve_company(firm, state=state, country=country, sic_prefixes=sics)
    if eid:
        return eid, rule
    # "X LLC dba Y" -> try legal name X, then trade name Y
    if _DBA_SPLIT.search(firm or ""):
        for part in _DBA_SPLIT.split(firm):
            part = part.strip(" ,;-")
            if not part:
                continue
            eid2, rule2 = index.resolve_company(part, state=state, country=country, sic_prefixes=sics)
            if eid2:
                return eid2, "dba:" + rule2
    # "MEDLINE INDUSTRIES, LP - Northfield" -> strip trailing site after " - "
    if " - " in (firm or ""):
        head = firm.split(" - ", 1)[0].strip()
        if head and spine._trailing_legal_form(head):
            eid2, rule2 = index.resolve_company(head, state=state, country=country, sic_prefixes=sics)
            if eid2:
                return eid2, "site:" + rule2
    return None, rule


def _resolve_ct_sponsor(index, sponsor):
    """Structured ClinicalTrials industry sponsor resolution with explicit parent-phrase fallback."""
    eid, rule = index.resolve_company(sponsor, country="us", sic_prefixes=CLINICALTRIALS_SIC)
    if eid:
        return eid, rule
    # Explicit sponsor parent/merger declarations written by the sponsor itself
    for pat in (_CT_SUB_OF, _CT_TO_FORM, _CT_A_CO):
        m = pat.search(sponsor or "")
        if not m:
            continue
        parent = m.group(1).strip(" .;,")
        if parent:
            eid2, rule2 = index.resolve_company(parent, country="us", sic_prefixes=CLINICALTRIALS_SIC)
            if eid2:
                return eid2, "parent_phrase:" + rule2
    return None, rule


def _append_unique(links, seen, eid, rule, span):
    if eid and eid not in seen:
        seen.add(eid)
        links.append((eid, rule, span))


_PLACE_HEAD = re.compile(r"\b(hospital|bank|clinic|center|centre|university|college|institute|school|church|city|county|"
                         r"state|port|diocese|rehabilitation|authority|club|museum|academy)\s+(of|at|in|for)\s+$", re.I)

_FORMS = {"corp": {"INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY"},
          "llc": {"LLC", "LP", "LLP", "LLLP"},
          "abroad": {"PLC", "SA", "AG", "NV", "SE", "LTD", "LIMITED", "GMBH", "SPA", "AB", "ASA", "OYJ", "BV", "KG", "KK"}}


def _form(name):
    """The family of a name's corporate form, or None. "Edwards Lifesciences, LLC" -> "llc"."""
    toks = re.sub(r"[^A-Z0-9 ]", "", re.sub(r"\.(?=[A-Z])", "", (name or "").upper().replace(".", ". ").replace(". ", "."))).split()
    for t in reversed(toks[1:]):
        for fam, forms in _FORMS.items():
            if t in forms:
                return fam
    return None


_NY = zoneinfo.ZoneInfo("America/New_York")
SUB_FROM = _dt.date(2024, 1, 1)     # the subsidiary list is read from 2026 filings: it says nothing about earlier years
LIFE_FROM = _dt.date(2005, 6, 1)    # the SEC text store starts in 2003-04: an earlier first filing is not a birth date
LIFE_TAIL = _dt.timedelta(days=550)


def ny_day(when):
    """The New York day of a stored time (UTC). A date-only document is stored at the end of its New York day, which is
    already the next day in UTC."""
    if not isinstance(when, _dt.datetime):
        return when
    t = when if when.tzinfo else when.replace(tzinfo=_dt.timezone.utc)
    return t.astimezone(_NY).date()


def out_of_time(index, eid, rule, when):
    """Why a link made by NAME is refused for a document of `when`, or None. A name is not an identity across time:
    "Organon" in 2009 is not the company spun off in 2021. Links by registry id or institution are never refused."""
    if rule in ("cik", "lei") or rule.startswith("inst_"):
        return None
    if rule.startswith("parent_phrase"):
        return "parent_phrase_undated"          # the registry rewrites the sponsor's name; the phrase has no date
    if when is None:
        return None
    day = ny_day(when)
    if "_sub" in rule and day < SUB_FROM:
        return "subsidiary_undated"
    first, last = (getattr(index, "life", None) or {}).get(eid, (None, None))
    if first is not None and first >= LIFE_FROM and day < first:
        return "before_first_filing"
    # a private or acquired company keeps its name, so an exact name still names it; a shortened one no longer does
    if last is not None and day > last + LIFE_TAIL and "core" in rule:
        return "after_last_filing"
    return None


def link_document(source, title, meta, index, kind=None, when=None):
    """_link_document, less the links by name that the document's own date refuses (out_of_time)."""
    res = _link_document(source, title, meta, index, kind=kind)
    if index is None or not res["links"]:
        return res
    keep = []
    for eid, rule, span in res["links"]:
        why = out_of_time(index, eid, rule, when)
        if not why and ("company_core" in rule or "text_core" in rule):
            a, b = _form(span), _form((index.rows.get(eid) or {}).get("name"))
            if a and b and a != b:          # a subsidiary and its parent share the core and differ in the form
                why = "other_corporate_form"
        if why:
            res["reasons"][why] += 1
        else:
            keep.append((eid, rule, span))
    if len(keep) != len(res["links"]):
        res["links"] = keep
        res["entity_ids"] = [eid for eid, _, _ in keep]
        if res["primary_entity_id"] not in res["entity_ids"]:
            res["primary_entity_id"] = res["entity_ids"][0] if keep else None
    return res


def _link_document(source, title, meta, index, kind=None):
    """Resolve all institutions and companies for one stored document.

    Pure function shared by live source adapters and bulk store relinking.
    Returns:
      {
        "entity_ids": [eid, ...],
        "primary_entity_id": eid or None,
        "links": [(eid, rule, span), ...],
        "reasons": Counter,
        "meta_updates": dict,
      }
    """
    meta = meta or {}
    links, seen = [], set()
    reasons = collections.Counter()
    meta_updates = {}
    primary = None

    if index is None:
        return {"entity_ids": [], "primary_entity_id": None, "links": [], "reasons": reasons, "meta_updates": {}}

    if source in ("sec_8k", "sec_periodic"):
        cik = meta.get("cik")
        if cik:
            eid, rule = index.resolve(cik=cik)
            if eid:
                _append_unique(links, seen, eid, rule, meta.get("company") or str(cik))
                primary = eid
            else:
                reasons[rule] += 1

    elif source in ("infofin", "xbrl_org"):
        lei = (meta.get("lei") or "").strip().upper()
        issuer = (meta.get("issuer") or meta.get("entity_name") or "").strip()
        country = meta.get("country") or ("FR" if source == "infofin" else None)
        eid, rule = (None, "no_match")
        if lei:
            eid, rule = index.resolve(lei=lei)
        if not eid and issuer:
            eid, rule = index.resolve_company(issuer, country=country)
        if eid:
            _append_unique(links, seen, eid, rule, issuer or lei)
            primary = eid
        elif lei or issuer:
            reasons[rule] += 1

    elif source == "openfda":
        firm = (meta.get("firm") or "").strip()
        if firm:
            eid, rule = _resolve_openfda_firm(
                index, firm, state=meta.get("state"), country=meta.get("country"), kind=kind
            )
            if eid:
                _append_unique(links, seen, eid, rule, firm)
                primary = eid
            else:
                reasons[rule] += 1

    elif source == "clinicaltrials":
        sponsor = (meta.get("sponsor") or "").strip()
        if sponsor and meta.get("sponsor_class") == "INDUSTRY":
            eid, rule = _resolve_ct_sponsor(index, sponsor)
            if eid:
                _append_unique(links, seen, eid, rule, sponsor)
                primary = eid
            else:
                reasons[rule] += 1

    elif source == "doj_press":
        doj_id = "inst:doj" if "inst:doj" in index.rows else index.resolve_institution("Department of Justice")[0]
        if doj_id:
            _append_unique(links, seen, doj_id, "inst_source", "Department of Justice")
            primary = doj_id
        districts = []
        states = set()
        sics = set()
        for comp in meta.get("components") or ():
            eid, dist = spine.resolve_doj_component(index, comp)
            if eid:
                _append_unique(links, seen, eid, "inst_doj_component", comp)
                if eid in AGENCY_SIC:
                    sics.update(AGENCY_SIC[eid])
            if dist:
                districts.append(dist)
                states.update(states_in_text(dist))
        if districts:
            uniq_d = sorted(set(districts))
            if meta.get("usao_districts") != uniq_d:
                meta_updates["usao_districts"] = uniq_d
        text = "%s ; %s" % (title or "", meta.get("teaser") or "")
        ms, rej = extract_companies(index, text, states=states, sic_prefixes=sics)
        reasons.update(rej)
        for m in ms:
            _append_unique(links, seen, m["entity_id"], m["rule"], m["span"])

    elif source == "federal_register":
        sics = set()
        for ag in meta.get("agencies") or ():
            if not ag:
                continue
            eid, rule = index.resolve_institution(ag)
            if eid:
                _append_unique(links, seen, eid, "inst_agency", ag)
                if primary is None:
                    primary = eid
                if eid in AGENCY_SIC:
                    sics.update(AGENCY_SIC[eid])
            else:
                reasons["agency_unmapped"] += 1
        if kind == "Presidential Document":
            gov_id = "inst:us-gov" if "inst:us-gov" in index.rows else index.resolve_institution("White House")[0]
            if gov_id:
                _append_unique(links, seen, gov_id, "inst_presidential", "Executive Office of the President")
                if primary is None:
                    primary = gov_id
        text = "%s ; %s" % (title or "", meta.get("abstract") or "")
        ms, rej = extract_companies(index, text, sic_prefixes=sics, detect_text_states=True)
        reasons.update(rej)
        for m in ms:
            _append_unique(links, seen, m["entity_id"], m["rule"], m["span"])
            if primary is None:
                primary = m["entity_id"]

    elif source == "govinfo":
        coll = (meta.get("collection") or kind or "").upper()
        if coll == "GAOREPORTS":
            inst_id = "inst:gao" if "inst:gao" in index.rows else None
        elif coll == "ERP":
            inst_id = "inst:us-gov" if "inst:us-gov" in index.rows else None
        else:
            inst_id = "inst:us-congress" if "inst:us-congress" in index.rows else None
        if inst_id:
            _append_unique(links, seen, inst_id, "inst_collection", coll or "US Congress")
            primary = inst_id
        ms, rej = extract_companies(index, title or "")
        reasons.update(rej)
        for m in ms:
            _append_unique(links, seen, m["entity_id"], m["rule"], m["span"])

    elif source == "congress":
        inst_id = "inst:us-congress" if "inst:us-congress" in index.rows else None
        if inst_id:
            _append_unique(links, seen, inst_id, "inst_source", "US Congress")
            primary = inst_id
        ms, rej = extract_companies(index, title or "")
        reasons.update(rej)
        for m in ms:
            _append_unique(links, seen, m["entity_id"], m["rule"], m["span"])

    elif source == "courtlistener":
        court_states = states_in_text(meta.get("court") or "")
        ms, rej = extract_companies(index, title or "", states=court_states)
        reasons.update(rej)
        for m in ms:
            _append_unique(links, seen, m["entity_id"], m["rule"], m["span"])
            if primary is None:
                primary = m["entity_id"]

    elif source == "usitc_hts":
        gov_id = "inst:us-gov" if "inst:us-gov" in index.rows else None
        itc_id = "inst:usitc" if "inst:usitc" in index.rows else None
        if gov_id:
            _append_unique(links, seen, gov_id, "inst_source", "US federal government")
            primary = gov_id
        if itc_id:
            _append_unique(links, seen, itc_id, "inst_source", "US International Trade Commission")
            if primary is None:
                primary = itc_id

    return {
        "entity_ids": [eid for eid, _, _ in links],
        "primary_entity_id": primary,
        "links": links,
        "reasons": reasons,
        "meta_updates": meta_updates,
    }
