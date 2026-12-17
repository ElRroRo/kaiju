"""Which countries a maritime chokepoint sits between.

PortWatch's chokepoints were recorded as *deliberately unplaced* on the grounds
that "a strait is not a country". That is literally true and practically
unhelpful: the owner saw three Taiwan findings in the list and clicked Taiwan
on the map to find one, because the two Taiwan Strait series had no place at
all.

A chokepoint disruption is obviously a finding **about** the countries on
either side of it. Bab el-Mandeb is a story about Yemen and Djibouti; the
Taiwan Strait is a story about Taiwan and China. So they are placed - and
placed on both shores, because a strait has two.

**This is geography, not estimation.** Every entry below is the set of states
whose territory or territorial sea the passage runs between, which is a fact
that can be checked on a map rather than a judgement about economic relevance.
Where a passage is bounded by one country on both sides - Bohai, Tsugaru - that
country appears once.

The Cape of Good Hope is the awkward one and is recorded honestly: it is not a
strait at all but an open-ocean routing decision around South Africa, so South
Africa is listed as the coast it rounds rather than as a shore it passes
between.

ISO3 throughout, matching the country nodes and the map's own geometry.

Pure ASCII by project convention.
"""

LITTORAL = {
    "chokepoint1": ("EGY",),                       # Suez Canal
    "chokepoint2": ("PAN",),                       # Panama Canal
    "chokepoint3": ("TUR",),                       # Bosporus
    "chokepoint4": ("YEM", "DJI", "ERI"),          # Bab el-Mandeb
    "chokepoint5": ("MYS", "IDN", "SGP"),          # Malacca
    "chokepoint6": ("IRN", "OMN", "ARE"),          # Hormuz
    "chokepoint7": ("ZAF",),                       # Cape of Good Hope
    "chokepoint8": ("ESP", "MAR", "GIB"),          # Gibraltar
    "chokepoint9": ("GBR", "FRA"),                 # Dover
    "chokepoint10": ("DNK", "SWE"),                # Oresund
    "chokepoint11": ("TWN", "CHN"),                # Taiwan Strait
    "chokepoint12": ("KOR", "JPN"),                # Korea Strait
    "chokepoint13": ("JPN",),                      # Tsugaru
    "chokepoint14": ("PHL", "TWN"),                # Luzon
    "chokepoint15": ("IDN",),                      # Lombok
    "chokepoint16": ("IDN", "TLS"),                # Ombai
    "chokepoint17": ("CHN",),                      # Bohai
    "chokepoint18": ("AUS", "PNG"),                # Torres
    "chokepoint19": ("IDN",),                      # Sunda
    "chokepoint20": ("IDN",),                      # Makassar
    "chokepoint21": ("CHL", "ARG"),                # Magellan
    "chokepoint22": ("MEX", "CUB"),                # Yucatan Channel
    "chokepoint23": ("CUB", "HTI"),                # Windward Passage
    "chokepoint24": ("DOM", "PRI"),                # Mona Passage
    "chokepoint25": ("PHL", "MYS"),                # Balabac
    "chokepoint26": ("RUS", "USA"),                # Bering
    "chokepoint27": ("PHL",),                      # Mindoro
    "chokepoint28": ("RUS", "UKR"),                # Kerch
}


# The names were in end-of-line comments, which is where a name is invisible to
# every surface that displays one. An entity page rendering "chokepoint3" is
# the same defect as a panel showing a series id instead of a title.
NAMES = {
    "chokepoint1": "Suez Canal", "chokepoint2": "Panama Canal",
    "chokepoint3": "Bosporus", "chokepoint4": "Bab el-Mandeb",
    "chokepoint5": "Malacca Strait", "chokepoint6": "Strait of Hormuz",
    "chokepoint7": "Cape of Good Hope", "chokepoint8": "Strait of Gibraltar",
    "chokepoint9": "Strait of Dover", "chokepoint10": "Oresund",
    "chokepoint11": "Taiwan Strait", "chokepoint12": "Korea Strait",
    "chokepoint13": "Tsugaru Strait", "chokepoint14": "Luzon Strait",
    "chokepoint15": "Lombok Strait", "chokepoint16": "Ombai Strait",
    "chokepoint17": "Bohai Strait", "chokepoint18": "Torres Strait",
    "chokepoint19": "Sunda Strait", "chokepoint20": "Makassar Strait",
    "chokepoint21": "Strait of Magellan", "chokepoint22": "Yucatan Channel",
    "chokepoint23": "Windward Passage", "chokepoint24": "Mona Passage",
    "chokepoint25": "Balabac Strait", "chokepoint26": "Bering Strait",
    "chokepoint27": "Mindoro Strait", "chokepoint28": "Kerch Strait",
}


def countries(source_code):
    """The ISO3 states a PortWatch series' chokepoint runs between."""
    return LITTORAL.get((source_code or "").split(".", 1)[0], ())


def name(key):
    """The passage's actual name, for anything that shows one to a person."""
    return NAMES.get(key, key)


def for_country(iso3):
    """The chokepoints an economy sits on, read the other way round.

    The same table, inverted. It lives here rather than in the entity dossier
    because this is where the fact is recorded, and a second copy of the
    mapping in the page that displays it is how two answers to one question
    start.
    """
    iso3 = (iso3 or "").upper()
    return [{"chokepoint": key, "name": name(key),
             "shares_with": [c for c in shores if c != iso3]}
            for key, shores in sorted(LITTORAL.items())
            if iso3 in shores]
