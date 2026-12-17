"""Which currency an economy prices in, so a currency move can reach it.

The graph held six currency nodes, all from one Swiss source, and **zero
`priced_in` edges** - an edge type that has existed in the schema since the
ontology was built and had never once been used. Meanwhile 224 IMF exchange
rates and 244 effective rates sat attached to countries and to nothing else.

The consequence is easiest to see with the euro: a move in EUR is a move for
twenty economies at once, and the graph could not say so. That is not a
subtlety. It is the single widest transmission channel in Europe and it did
not exist.

Yields are deliberately absent here, and that is a design decision rather than an
omission: `instrument` and `policy_rate` are **series, not nodes**, because
making the ECB deposit rate both would give one thing two identities and a
permanent synchronisation problem. A yield reaches the graph through the
country that issues it.

**This is a lookup of published fact**, checkable against any central bank's
front page, not an estimate. Economies whose currency is not listed simply get
no `priced_in` edge.

Pure ASCII by project convention.
"""

# The euro area, which is the entry that earns this whole module.
_EURO = ("AUT", "BEL", "HRV", "CYP", "EST", "FIN", "FRA", "DEU", "GRC",
         "IRL", "ITA", "LVA", "LTU", "LUX", "MLT", "NLD", "PRT", "SVK",
         "SVN", "ESP")

COUNTRY_CURRENCY = {c: "EUR" for c in _EURO}
COUNTRY_CURRENCY.update({
    "USA": "USD", "GBR": "GBP", "JPN": "JPY", "CHE": "CHF", "CHN": "CNY",
    "CAN": "CAD", "AUS": "AUD", "NZL": "NZD", "SWE": "SEK", "NOR": "NOK",
    "DNK": "DKK", "POL": "PLN", "CZE": "CZK", "HUN": "HUF", "ROU": "RON",
    "BGR": "BGN", "TUR": "TRY", "RUS": "RUB", "IND": "INR", "BRA": "BRL",
    "MEX": "MXN", "KOR": "KRW", "IDN": "IDR", "ZAF": "ZAR", "SAU": "SAR",
    "ARE": "AED", "ARG": "ARS", "CHL": "CLP", "COL": "COP", "PER": "PEN",
    "MYS": "MYR", "THA": "THB", "PHL": "PHP", "VNM": "VND", "SGP": "SGD",
    "HKG": "HKD", "TWN": "TWD", "ISR": "ILS", "EGY": "EGP", "NGA": "NGN",
    "PAK": "PKR", "BGD": "BDT", "UKR": "UAH", "KAZ": "KZT", "ISL": "ISK",
})

# What the world's commodity benchmarks are quoted in. The IMF's primary
# commodity prices are all US dollars, which is itself the reason a dollar move
# is a commodity story.
COMMODITY_CURRENCY = "USD"


def for_country(iso3):
    """The currency this economy prices in, or None if it is not recorded."""
    return COUNTRY_CURRENCY.get((iso3 or "").upper())
