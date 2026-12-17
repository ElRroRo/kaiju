"""What a series measures, coarsely, so two sources can be compared at all.

The relationship library proposed candidate pairs by matching **string segments
of a source code**, within a single source. That worked when Kaiju had two
sources. With twenty-two it meant US CPI (FRED `CPIAUCSL`) could never be
tested against anything Japanese (IMF), because the rule never crossed a
source - and `CPIAUCSL` was skipped entirely, because it has no dot in it.

Measured before rewriting: **0 cross-source candidate pairs** out of 28,018,
and **5,222 series excluded** for the shape of their identifier.

That is a string-matching gate standing in for a structural one, and the whole
premise of the system is that the thing which moves the book may be an industry
trend in a country nobody had reason to watch. A gate that cannot cross a
country cannot see that.

**This module is a classification, and says so.** It sorts a series into one of
a few broad families by its source, code and title. It is not an ontology of
economic measurement, it does not pretend that two CPIs are the same
construction, and it returns `None` rather than guessing when nothing matches -
an unclassified series keeps the old structural grouping and loses nothing.

The families are deliberately few and deliberately coarse. Their only job is to
let structure propose a hypothesis - "US prices against Japanese activity" -
which the statistics then has to earn against the pair's own history.

Pure ASCII by project convention.
"""

import re

FAMILIES = (
    "prices",       # CPI, PPI, deflators, commodity prices
    "activity",     # industrial production, GDP, output
    "labour",       # employment, unemployment, claims, vacancies
    "rates",        # policy rates, yields, spreads
    "fx",           # exchange rates, effective rates
    "trade",        # exports, imports, shipping
    "money",        # aggregates, credit, reserves
    "sentiment",    # uncertainty and survey indices
    "energy",       # stocks, storage, production of fuels
    "agriculture",  # crops and livestock
)

# Matched against the lowercased title first, because a title says what a
# series IS while an identifier says where it came from. Order matters: the
# first family whose pattern matches wins, so the more specific ones lead.
_TITLE = [
    # **`currency` alone was too greedy, and readable titles exposed it.**
    # `fx` is tested first, so the bare word swallowed every series that
    # merely mentions currency: 35 Federal Reserve balance-sheet items
    # ("Collateralization of Currency", "Treasury Currency Outstanding") were
    # already filed as exchange rates, and giving the IMF's monetary
    # aggregates their real names added 310 more - "Currency in circulation
    # outside of depository corporations" is money, not FX. Measured across
    # the store: 347 series reached `fx` through this word and NOT ONE of
    # them was an exchange rate.
    #
    # Two shapes are added for the opposite reason - each is unmistakably an
    # exchange rate that NO pattern caught, so the series had no family at
    # all. The SNB writes "CNY per CHF unit" and the ECB writes "EUR/USD
    # reference rate"; fourteen genuine FX series between them.
    ("fx", r"exchange rate|effective exchange|per us dollar|per euro|"
           r"currency per|per unit of currency|per [a-z]{3} unit|"
           r"\b[a-z]{3}/[a-z]{3}\b"),
    # Short words carry boundaries: "repo" sat inside "report", "import" inside "important", "corn" inside "corner".
    ("rates", r"yield|interest rate|policy rate|\brepos?\b|repurchase|treasury|bond|spread|"
              r"libor|sofr|federal funds|zero-coupon|svensson"),
    ("labour", r"employe|employment|unemploy|payroll|claims|jobless|"
               r"job opening|hires|labou?r|wage|earnings"),
    ("prices", r"consumer price|producer price|price index|inflation|"
               r"deflator|\bcpi|cpi\b|\bppi|ppi\b|hicp"),
    ("energy", r"petroleum|crude|gasoline|natural gas|refin|heating oil|"
               r"distillate|electric|storage"),
    ("agriculture", r"\bcorn\b|soybean|wheat|cattle|hogs|milk|grain|\bcrops?\b|"
                    r"livestock"),
    ("trade", r"\bexport|exports?\b|\bimports?\b|trade in goods|trade balance|port call|"
              r"transit|chokepoint|shipping"),
    ("money", r"monetary|money supply|\bm[123]\b|reserves|credit|deposits|"
              r"bank asset|liabilit"),
    ("activity", r"industrial production|gross domestic product|real gdp|"
                 r"output|capacity|housing start|retail sales|"
                 r"value added"),
    ("sentiment", r"uncertainty|sentiment|confidence|expectation|"
                  r"diffusion|survey|stress|financial condition"),
]

# A few sources are single-family by construction, which is a fact about the
# source rather than a guess about the series.
_BY_SOURCE = {
    "eia": "energy",
    "usda": "agriculture",
    "portwatch": "trade",
    "ice_cds": "rates",
    "gsw": "rates",
    "treasury": "rates",
    "noaa_enso": None,          # a climate index is none of these
}

_COMPILED = [(fam, re.compile(pat)) for fam, pat in _TITLE]

# The uncertainty publishers, whose codes are `<PLACE>.<CONCEPT>`.
UNCERTAINTY_SOURCES = ("epu", "wui")

# **A per-series family, because a blanket one was wrong.** `_BY_SOURCE`
# short-circuits before the title is ever read, so `_BY_SOURCE["epu"] =
# "sentiment"` forced every series this publisher will ever produce into one
# family. Trade policy uncertainty is a claim about TRADE and monetary policy
# uncertainty a claim about RATES; filing both under sentiment would put them
# in the wrong candidate pool and pair them against the wrong things.
_UNCERTAINTY_FAMILY = {
    "EPU": "sentiment",       # economic policy uncertainty, the headline
    "GEPU": "sentiment",      # the global aggregate of it
    "TPU": "trade",           # trade policy: tariffs, quotas, protectionism
    "MPU": "rates",           # monetary policy: rate targets, QE and QT
    "FPU": "activity",        # fiscal policy and taxation
    "REG": "money",           # financial and business regulation
    "HLTH": "sentiment",
    "DEF": "sentiment",
    "EMV": "sentiment",       # equity market volatility trackers
    "WUI": "sentiment",       # world uncertainty index
    "WTUI": "trade",          # world TRADE uncertainty
    "WPUI": "sentiment",      # world pandemic uncertainty
    "WFUI": "activity",       # world fiscal uncertainty
    "WUSI": "sentiment",      # uncertainty spillover
}


def _uncertainty_family(source_code):
    """The family behind an `<PLACE>.<CONCEPT>` uncertainty code.

    The concept is the segment after the place, and a qualified variant keeps
    its parent's family - `CHN.EPU_SCMP` is still economic policy uncertainty
    measured a second way, not a different quantity.

    An unrecognised concept, or a code with no dot at all, falls back to
    `sentiment` - which is exactly what the blanket mapping gave every one of
    these before, so this cannot classify anything worse than it was.
    """
    parts = (source_code or "").split(".")
    if len(parts) < 2:
        return "sentiment"
    concept = parts[1].split("_")[0]
    return _UNCERTAINTY_FAMILY.get(concept, "sentiment")


def family(source, source_code, title=None):
    """The broad family a series belongs to, or None when nothing matches.

    `None` is a real answer and the common safe one: an unclassified series
    keeps whatever structural grouping it already had, so this can only ever
    add candidate pairs, never remove them.
    """
    if source in UNCERTAINTY_SOURCES:
        return _uncertainty_family(source_code)
    if source in _BY_SOURCE:
        fam = _BY_SOURCE[source]
        if fam is not None or source == "noaa_enso":
            return fam
    text = ("%s %s" % (title or "", source_code or "")).lower()
    for fam, pat in _COMPILED:
        if pat.search(text):
            return fam
    return None


def classify(catalogue):
    """`{series_id: family}` for everything that classifies."""
    out = {}
    for c in catalogue:
        fam = family(c.get("source"), c.get("source_code"), c.get("title"))
        if fam:
            out[c["series_id"]] = fam
    return out
