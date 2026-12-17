"""Jurisdictions in one comparable form: "US-DE" for a US state, ISO 3166-1
alpha-2 ("IL", "KY") for a country - the form GLEIF uses.

Exhibit 21 says "Delaware, U.S.", "Israel", "Cayman Islands" or "BVI"; GLEIF
says "US-DE", "IL", "KY"; EDGAR says "DE". `code()` folds all of them to one
spelling so a subsidiary listed by the issuer can be recognized as the same
legal person GLEIF already declared. An unknown string returns None - never a
guess - and a comparison with None is "unknown", not "different".

Pure ASCII by project convention.
"""

import re

US_STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "FLORIDA": "FL", "GEORGIA": "GA",
    "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA",
    "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV", "NEW HAMPSHIRE": "NH",
    "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY", "NORTH CAROLINA": "NC",
    "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR", "PENNSYLVANIA": "PA",
    "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN",
    "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY", "DISTRICT OF COLUMBIA": "DC",
    "PUERTO RICO": "PR", "GUAM": "GU", "US VIRGIN ISLANDS": "VI",
}

# Canadian provinces in GLEIF's ISO 3166-2 form ("CA-ON"), because Exhibit 21
# lists a Canadian subsidiary by province more often than by country.
PROVINCES = {
    "ONTARIO": "CA-ON", "QUEBEC": "CA-QC", "BRITISH COLUMBIA": "CA-BC", "ALBERTA": "CA-AB",
    "MANITOBA": "CA-MB", "SASKATCHEWAN": "CA-SK", "NOVA SCOTIA": "CA-NS",
    "NEW BRUNSWICK": "CA-NB", "NEWFOUNDLAND AND LABRADOR": "CA-NL",
    "PRINCE EDWARD ISLAND": "CA-PE", "YUKON": "CA-YT", "NUNAVUT": "CA-NU",
    "NORTHWEST TERRITORIES": "CA-NT",
}

COUNTRIES = {
    "UNITED STATES": "US", "USA": "US", "US": "US", "UNITED STATES OF AMERICA": "US",
    "CANADA": "CA", "MEXICO": "MX", "BRAZIL": "BR", "ARGENTINA": "AR", "CHILE": "CL",
    "COLOMBIA": "CO", "PERU": "PE", "URUGUAY": "UY", "VENEZUELA": "VE", "COSTA RICA": "CR",
    "PANAMA": "PA", "GUATEMALA": "GT", "DOMINICAN REPUBLIC": "DO", "ECUADOR": "EC",
    "UNITED KINGDOM": "GB", "UK": "GB", "ENGLAND": "GB", "ENGLAND AND WALES": "GB",
    "SCOTLAND": "GB", "WALES": "GB", "NORTHERN IRELAND": "GB", "GREAT BRITAIN": "GB",
    "IRELAND": "IE", "REPUBLIC OF IRELAND": "IE", "FRANCE": "FR", "GERMANY": "DE",
    "NETHERLANDS": "NL", "THE NETHERLANDS": "NL", "BELGIUM": "BE", "LUXEMBOURG": "LU",
    "SWITZERLAND": "CH", "AUSTRIA": "AT", "ITALY": "IT", "SPAIN": "ES", "PORTUGAL": "PT",
    "DENMARK": "DK", "SWEDEN": "SE", "NORWAY": "NO", "FINLAND": "FI", "ICELAND": "IS",
    "POLAND": "PL", "CZECH REPUBLIC": "CZ", "CZECHIA": "CZ", "SLOVAKIA": "SK",
    "HUNGARY": "HU", "ROMANIA": "RO", "BULGARIA": "BG", "GREECE": "GR", "CYPRUS": "CY",
    "MALTA": "MT", "ESTONIA": "EE", "LATVIA": "LV", "LITHUANIA": "LT", "SLOVENIA": "SI",
    "CROATIA": "HR", "SERBIA": "RS", "UKRAINE": "UA", "RUSSIA": "RU",
    "RUSSIAN FEDERATION": "RU", "TURKEY": "TR", "TURKIYE": "TR", "ISRAEL": "IL",
    "UNITED ARAB EMIRATES": "AE", "UAE": "AE", "SAUDI ARABIA": "SA", "QATAR": "QA",
    "KUWAIT": "KW", "BAHRAIN": "BH", "EGYPT": "EG", "SOUTH AFRICA": "ZA", "NIGERIA": "NG",
    "KENYA": "KE", "MOROCCO": "MA", "MAURITIUS": "MU", "INDIA": "IN", "PAKISTAN": "PK",
    "CHINA": "CN", "PEOPLES REPUBLIC OF CHINA": "CN", "PRC": "CN", "HONG KONG": "HK",
    "HONG KONG SAR": "HK", "MACAU": "MO", "TAIWAN": "TW", "JAPAN": "JP", "KOREA": "KR",
    "SOUTH KOREA": "KR", "REPUBLIC OF KOREA": "KR", "SINGAPORE": "SG", "MALAYSIA": "MY",
    "THAILAND": "TH", "VIETNAM": "VN", "VIET NAM": "VN", "INDONESIA": "ID",
    "PHILIPPINES": "PH", "AUSTRALIA": "AU", "NEW ZEALAND": "NZ",
    "CAYMAN ISLANDS": "KY", "BRITISH VIRGIN ISLANDS": "VG", "BVI": "VG",
    "VIRGIN ISLANDS BRITISH": "VG", "BERMUDA": "BM", "BAHAMAS": "BS", "THE BAHAMAS": "BS",
    "BARBADOS": "BB", "JERSEY": "JE", "GUERNSEY": "GG", "ISLE OF MAN": "IM",
    "GIBRALTAR": "GI", "LIECHTENSTEIN": "LI", "MONACO": "MC", "CURACAO": "CW",
    "ARUBA": "AW", "ANGUILLA": "AI", "TURKS AND CAICOS ISLANDS": "TC", "SEYCHELLES": "SC",
    "LABUAN": "MY", "MARSHALL ISLANDS": "MH", "LIBERIA": "LR",
    # Widened after Monster's and Exxon's exhibits (2026-09-23). The COUNTRY
    # Georgia is deliberately absent: "Georgia" in a US filing is the state, and
    # a guess either way is worse than an unknown.
    "KAZAKHSTAN": "KZ", "UZBEKISTAN": "UZ", "AZERBAIJAN": "AZ", "ARMENIA": "AM",
    "BELARUS": "BY", "MOLDOVA": "MD", "NORTH MACEDONIA": "MK", "MACEDONIA": "MK",
    "ALBANIA": "AL", "BOSNIA AND HERZEGOVINA": "BA", "MONTENEGRO": "ME", "KOSOVO": "XK",
    "TRINIDAD AND TOBAGO": "TT", "TRINIDAD": "TT", "JAMAICA": "JM", "HONDURAS": "HN",
    "EL SALVADOR": "SV", "NICARAGUA": "NI", "PARAGUAY": "PY", "BOLIVIA": "BO",
    "BELIZE": "BZ", "GRENADA": "GD", "SAINT LUCIA": "LC", "ST LUCIA": "LC",
    "SAINT KITTS AND NEVIS": "KN", "ST KITTS AND NEVIS": "KN", "ANTIGUA AND BARBUDA": "AG",
    "SINT MAARTEN": "SX", "GUYANA": "GY", "SURINAME": "SR", "HAITI": "HT", "CUBA": "CU",
    "PAPUA NEW GUINEA": "PG", "PNG": "PG", "FIJI": "FJ", "NEW CALEDONIA": "NC",
    "FRENCH POLYNESIA": "PF", "SRI LANKA": "LK", "BANGLADESH": "BD", "NEPAL": "NP",
    "CAMBODIA": "KH", "MYANMAR": "MM", "LAOS": "LA", "MONGOLIA": "MN", "BRUNEI": "BN",
    "BRUNEI DARUSSALAM": "BN", "ANGOLA": "AO", "GHANA": "GH", "TANZANIA": "TZ",
    "UGANDA": "UG", "ZAMBIA": "ZM", "ZIMBABWE": "ZW", "BOTSWANA": "BW", "NAMIBIA": "NA",
    "MOZAMBIQUE": "MZ", "ESWATINI": "SZ", "SWAZILAND": "SZ", "ETHIOPIA": "ET",
    "TUNISIA": "TN", "ALGERIA": "DZ", "LIBYA": "LY", "JORDAN": "JO", "LEBANON": "LB",
    "OMAN": "OM", "IRAQ": "IQ", "IRAN": "IR", "CAMEROON": "CM", "SENEGAL": "SN",
    "COTE D IVOIRE": "CI", "IVORY COAST": "CI", "EQUATORIAL GUINEA": "GQ", "GABON": "GA",
    "CONGO": "CG", "DEMOCRATIC REPUBLIC OF THE CONGO": "CD", "CHAD": "TD", "RWANDA": "RW",
    "MADAGASCAR": "MG", "GREENLAND": "GL", "FAROE ISLANDS": "FO", "SAN MARINO": "SM",
    "ANDORRA": "AD", "VATICAN": "VA", "NORTH KOREA": "KP", "DUBAI": "AE", "ABU DHABI": "AE",
}


# USASpending writes a recipient's country in ISO 3166-1 alpha-3 ("USA", "DEU").
# Only codes seen or likely in federal recipient records; an unknown one is
# unknown (None), never a guess.
ISO3 = {
    "USA": "US", "CAN": "CA", "MEX": "MX", "BRA": "BR", "ARG": "AR", "CHL": "CL",
    "COL": "CO", "PER": "PE", "GBR": "GB", "IRL": "IE", "FRA": "FR", "DEU": "DE",
    "NLD": "NL", "BEL": "BE", "LUX": "LU", "CHE": "CH", "AUT": "AT", "ITA": "IT",
    "ESP": "ES", "PRT": "PT", "DNK": "DK", "SWE": "SE", "NOR": "NO", "FIN": "FI",
    "POL": "PL", "CZE": "CZ", "HUN": "HU", "ROU": "RO", "GRC": "GR", "TUR": "TR",
    "ISR": "IL", "ARE": "AE", "SAU": "SA", "ZAF": "ZA", "IND": "IN", "CHN": "CN",
    "HKG": "HK", "TWN": "TW", "JPN": "JP", "KOR": "KR", "SGP": "SG", "MYS": "MY",
    "THA": "TH", "VNM": "VN", "IDN": "ID", "PHL": "PH", "AUS": "AU", "NZL": "NZ",
    "RUS": "RU", "UKR": "UA", "EGY": "EG", "KEN": "KE", "NGA": "NG", "PRI": "US",
    "GUM": "US", "VIR": "US", "BMU": "BM", "CYM": "KY", "PAN": "PA", "CRI": "CR",
}


def country(value):
    """The ISO alpha-2 country of a jurisdiction ("US-DE" -> "US"), an alpha-2
    country or an alpha-3 one ("DEU" -> "DE"); None when it cannot be told."""
    if not value:
        return None
    raw = str(value).strip().upper()
    if re.fullmatch(r"[A-Z]{3}", raw):
        return ISO3.get(raw)
    c = code(raw)
    return c.split("-")[0] if c else None


def _clean(text):
    s = re.sub(r"[^A-Z0-9 ]+", " ", (text or "").upper())
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\b(U S A|U S)\b", "US", s)
    return s


def code(text):
    """'Delaware, U.S.' -> 'US-DE'; 'Israel' -> 'IL'; 'US-DE' -> 'US-DE'; else None."""
    if not text:
        return None
    raw = str(text).strip().upper()
    if re.fullmatch(r"US-[A-Z]{2}", raw):
        return raw
    # A bare two-letter code is ALWAYS an ISO country here. "IL" is Israel in
    # GLEIF and Illinois in EDGAR; guessing would file Mellanox under Illinois.
    # EDGAR's stateOfIncorporation is prefixed "US-" where it is read (spine).
    if re.fullmatch(r"[A-Z]{2}(-[A-Z0-9]{1,3})?", raw):
        return raw
    s = _clean(text)
    s = re.sub(r"^(STATE OF|COMMONWEALTH OF|REPUBLIC OF THE|REPUBLIC OF|KINGDOM OF|THE)\s+",
               "", s)
    s = re.sub(r"\s+(US|USA|UNITED STATES)$", "", s)
    s = re.sub(r"\s+CANADA$", "", s)
    if s in US_STATES:
        return "US-" + US_STATES[s]
    if s in PROVINCES:
        return PROVINCES[s]
    if s in COUNTRIES:
        return COUNTRIES[s]
    return None


def compatible(a, b):
    """True/False when both are known; None when either is unknown.

    A country and one of its own subdivisions are compatible: JPMorgan's
    Exhibit 21 says "United States" where GLEIF says "US-DE", and that is the
    same statement at two resolutions, not a contradiction."""
    ca, cb = code(a), code(b)
    if ca is None or cb is None:
        return None
    if ca == cb:
        return True
    return ca.split("-")[0] == cb.split("-")[0] and ("-" not in ca or "-" not in cb)
