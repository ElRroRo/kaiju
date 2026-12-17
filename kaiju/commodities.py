"""Commodities as entities, and which industry produces them.

A design decision put `commodity` in the ontology as one of the eight node types, and
the graph held **none**. So a banana price and a corn harvest were series
attached to a country and nothing else - there was no thing called "bananas"
for either of them to be about, and no way for an agricultural shock to reach a
food-manufacturing industry except through a reader's head.

Two sources supply them and they meet here: the IMF's primary commodity prices
(188 series, codes like `PBANSOP`) and USDA QuickStats production and stocks
(`CORN, GRAIN - PRODUCTION, MEASURED IN BU`). One says what a commodity costs,
the other how much of it there is, and until both point at the same entity
neither can inform the other.

**Every commodity is placed in the industry that produces it**, using the same
NACE codes the input-output table uses, so a commodity inherits a whole supply
chain rather than needing one of its own. Barley belongs to `A01`, crude oil to
`B`, aluminium to `B` - and `A01` already supplies food manufacturing in
FIGARO, which is how "the corn harvest failed" reaches "food prices" without
anyone asserting a link.

**The mapping is by keyword and it is coarse on purpose.** It answers "is this
grown, mined, or drilled", which is the only question the producing industry
turns on. Anything unmatched gets no sector and keeps its price series intact -
a commodity without a production industry is still a commodity.

Pure ASCII by project convention.
"""

# IMF PCPS indicator code -> readable name. The code is the name in shorthand
# with a `P` for price in front; spelling them out is what makes an entity
# searchable by a human who thinks in bananas rather than in `PBANSOP`.
PCPS_NAMES = {
    "PALUM": "Aluminium", "PAPPLE": "Apples", "PBANSOP": "Bananas",
    "PBARL": "Barley", "PBEEF": "Beef", "PCHANA": "Chickpeas",
    "PCHROM": "Chromium", "PCOALAU": "Coal, Australian",
    "PCOALSA": "Coal, South African", "PCOBA": "Cobalt", "PCOCO": "Cocoa",
    "PCOFFOTM": "Coffee, other milds", "PCOFFROB": "Coffee, robusta",
    "PCOPP": "Copper", "PCOTTIND": "Cotton", "PCRUDE": "Crude oil",
    "PDAP": "Diammonium phosphate", "PFISH": "Fishmeal",
    "PGASO": "Gasoline", "PGNUTS": "Groundnuts", "PGOLD": "Gold",
    "PHEATOIL": "Heating oil", "PHIDE": "Hides", "PIORECR": "Iron ore",
    "PLAMB": "Lamb", "PLEAD": "Lead", "PLOGORE": "Logs",
    "PLOGSK": "Logs, SE Asia", "PMAIZMT": "Maize", "PMEAT": "Meat",
    "PNGAS": "Natural gas", "PNGASEU": "Natural gas, Europe",
    "PNGASJP": "Natural gas, Japan", "PNGASUS": "Natural gas, US",
    "PNICK": "Nickel", "POILAPSP": "Oil, average spot",
    "POLVOIL": "Olive oil", "PORANG": "Oranges", "PPALLA": "Palladium",
    "PPOIL": "Palm oil", "PPLAT": "Platinum", "PPORK": "Pork",
    "PPOULT": "Poultry", "PPROPANE": "Propane", "PRICENPQ": "Rice",
    "PROIL": "Rapeseed oil", "PRUBB": "Rubber", "PSALM": "Salmon",
    "PSAWORE": "Sawnwood", "PSHRI": "Shrimp", "PSILVER": "Silver",
    "PSMEA": "Soybean meal", "PSOIL": "Soybean oil", "PSOYB": "Soybeans",
    "PSUGAISA": "Sugar", "PSUNO": "Sunflower oil", "PTEA": "Tea",
    "PTIN": "Tin", "PTOMATO": "Tomatoes", "PURAN": "Uranium",
    "PWHEAMT": "Wheat", "PWOOLC": "Wool", "PZINC": "Zinc",
}

# Which industry produces it, in the NACE codes FIGARO uses. Coarse by design:
# the question is grown, mined or drilled, and nothing finer changes the
# supply chain a commodity inherits.
_GROWN = ("apple", "banana", "barley", "chickpea", "cocoa", "coffee",
          "cotton", "groundnut", "maize", "olive", "orange", "palm",
          "rapeseed", "rice", "rubber", "soybean", "sugar", "sunflower",
          "tea", "tomato", "wheat", "beef", "lamb", "pork", "poultry",
          "meat", "wool", "hides", "corn", "cattle", "hogs", "milk",
          "livestock")
_FISHED = ("fish", "salmon", "shrimp")
_LOGGED = ("log", "sawnwood", "timber")
_DRILLED = ("crude", "oil", "gas", "gasoline", "propane", "heating")
_MINED = ("aluminium", "chromium", "coal", "cobalt", "copper", "gold",
          "iron", "lead", "nickel", "palladium", "platinum", "silver",
          "tin", "uranium", "zinc", "phosphate")

# NACE sections, matching the input-output table's own industry codes.
CROPS_AND_LIVESTOCK = "A01"
FORESTRY = "A02"
FISHING = "A03"
MINING = "B"


def producing_sector(name):
    """The NACE industry that produces this commodity, or None.

    Order matters: "palm oil" and "soybean oil" are grown, while "crude oil"
    and "heating oil" are drilled, so the grown list is consulted first.
    """
    n = (name or "").lower()
    for word in _GROWN:
        if word in n:
            return CROPS_AND_LIVESTOCK
    for word in _FISHED:
        if word in n:
            return FISHING
    for word in _LOGGED:
        if word in n:
            return FORESTRY
    for word in _MINED:
        if word in n:
            return MINING
    for word in _DRILLED:
        if word in n:
            return MINING
    return None


def from_pcps(source_code):
    """`(code, name)` for an IMF commodity price series, or None.

    `PCPS.G001.PBANSOP.USD.M` -> `("PBANSOP", "Bananas")`. An indicator with no
    spelled-out name still becomes an entity under its own code: an unnamed
    commodity is a naming gap, not a reason to drop the thing.
    """
    parts = (source_code or "").split(".")
    if len(parts) < 3 or parts[0] != "PCPS":
        return None
    code = parts[2]
    if code in ("LMICS",):          # an index of many, not a commodity
        return None
    return code, PCPS_NAMES.get(code, code)


def from_usda(source_code):
    """`(code, name)` for a USDA series, from its own commodity prefix.

    `CORN, GRAIN - PRODUCTION, MEASURED IN BU` -> `("CORN", "Corn")`.
    """
    head = (source_code or "").split(",", 1)[0].split(" - ", 1)[0].strip()
    if not head:
        return None
    return head.upper().replace(" ", "_"), head.title()
