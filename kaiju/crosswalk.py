"""NAICS to NACE, for the one join Kaiju genuinely cannot avoid.

The classification ticket settled that **Kaiju joins at the company level and
never taxonomy to taxonomy** - because ISIC to NAICS is a concordance, not a
mapping, with only 4.0% of its rows unambiguous. That rule holds for firms,
where a CIK carries its own SIC and no crosswalk is needed.

It does not reach the case here, and pretending otherwise would leave the
transmission layer empty. FRED's G.17 publishes US industrial production keyed
by **NAICS**; Eurostat FIGARO publishes the input-output structure keyed by
**NACE**. There is no company in between - an industrial production index is
not a firm - so a series either attaches to a sector node through a
classification hop or it attaches to nothing.

**What makes the hop honest is the direction and the level.** The same ticket
measured that `ISIC-4 -> NAICS-2` is **81.8% unambiguous** while
`ISIC-2 -> NAICS-2` is only 34.6%: coarsening helps on the *target* side and
destroys the join on the source side. This table does exactly that. The source
is NAICS at whatever depth FRED published (often 5 or 6 digits), and the target
is a FIGARO industry, which is a NACE division or a group of them. At that
level the manufacturing correspondence is genuinely near one-to-one.

**And where it is not, the ambiguity is preserved rather than resolved.** Three
NAICS groups straddle a FIGARO boundary and are recorded as straddling it:

    221   utilities        -> D (electricity, gas) and E36 (water supply)
    325   chemicals        -> C20 (chemicals) and C21 (pharmaceuticals)
    336   transport equip  -> C29 (motor vehicles) and C30 (other transport)

A series at one of those roots links to **both** targets with the role
`measures_partial`, so a reader sees that the attachment is a straddle rather
than a fact. Where FRED publishes the finer code - `3254` for pharmaceutical
preparations, `3361T3` for motor vehicles and parts - the finer code resolves
it and the link is a plain `measures`. This is the ticket's "weighted edge set
with the UN partial flags preserved", applied to the one hop that needs it.

Sources for the correspondence: the UN's ISIC Rev.4 - NAICS 2017 concordance
and Eurostat's NACE Rev.2 - ISIC Rev.4 correspondence (NACE is a strict
refinement of ISIC, so the ISIC leg is lossless upward). Recorded rather than
derived at runtime because the tables are static, small, and public.

Pure ASCII by project convention.
"""

# Longest prefix wins, so a finer NAICS code overrides its own root. Values are
# tuples of FIGARO industry codes; a tuple of length one is unambiguous.
NAICS_TO_NACE = {
    # -- agriculture, forestry, fishing ------------------------------------
    "111": ("A01",),
    "112": ("A01",),
    "113": ("A02",),
    "114": ("A03",),
    "115": ("A01",),
    # -- mining -------------------------------------------------------------
    "21": ("B",),
    # -- utilities ----------------------------------------------------------
    "2211": ("D",),          # electric power generation and distribution
    "2212": ("D",),          # natural gas distribution
    "2213": ("E36",),        # water, sewage and other systems
    "221": ("D", "E36"),     # straddles the boundary at 3-digit
    # -- construction -------------------------------------------------------
    "23": ("F",),
    # -- manufacturing ------------------------------------------------------
    "311": ("C10-12",),
    "312": ("C10-12",),
    "313": ("C13-15",),
    "314": ("C13-15",),
    "315": ("C13-15",),
    "316": ("C13-15",),
    "321": ("C16",),
    "322": ("C17",),
    "323": ("C18",),
    "324": ("C19",),
    "3254": ("C21",),        # pharmaceutical preparations
    "325": ("C20", "C21"),   # chemicals as a whole straddles
    "326": ("C22",),
    "327": ("C23",),
    "331": ("C24",),
    "332": ("C25",),
    "333": ("C28",),
    "334": ("C26",),
    "335": ("C27",),
    "3361": ("C29",), "3362": ("C29",), "3363": ("C29",),
    "3361T3": ("C29",),      # FRED's own notation for 3361-3363
    "3364": ("C30",), "3365": ("C30",), "3366": ("C30",), "3369": ("C30",),
    "3364T9": ("C30",),
    "336": ("C29", "C30"),   # transportation equipment as a whole straddles
    "337": ("C31-32",),
    "339": ("C31-32",),
    "33": ("C33",),          # repair and installation, only as a fallback
    # -- trade, transport, information, finance -----------------------------
    "423": ("G46",), "424": ("G46",), "425": ("G46",),
    "441": ("G45",), "4411": ("G45",), "4412": ("G45",),
    "44": ("G47",), "45": ("G47",),
    "481": ("H51",), "482": ("H49",), "483": ("H50",), "484": ("H49",),
    "486": ("H49",), "488": ("H52",), "492": ("H53",),
    "511": ("J58",), "512": ("J59_60",), "515": ("J59_60",),
    "517": ("J61",), "518": ("J62_63",), "519": ("J62_63",),
    "521": ("K64",), "522": ("K64",), "523": ("K64",),
    "524": ("K65",), "525": ("K66",),
}

# Roots that are documented straddles rather than accidents of depth.
STRADDLES = {k for k, v in NAICS_TO_NACE.items() if len(v) > 1}


def _members(code):
    """The NACE divisions a FIGARO industry code covers.

    FIGARO writes grouped industries three ways and all three appear in one
    table: a range (`C10-12`), an enumeration (`C31_32`), and a bare section
    letter (`B`, `D`, `F`). Returning `None` for the last means "the whole
    section", which is what lets a bare letter absorb anything under it.
    """
    c = code.strip().upper()
    if not c or not c[0].isalpha():
        return "", ()
    letter, rest = c[0], c[1:]
    if not rest:
        return letter, None                      # the entire section
    if "-" in rest:
        lo, hi = rest.split("-", 1)
        try:
            return letter, tuple("%02d" % n
                                 for n in range(int(lo), int(hi) + 1))
        except ValueError:
            return letter, (rest,)
    if "_" in rest:
        parts = rest.split("_")
        head = parts[0]
        # `C31_32` means 31 and 32; `L68A` is not a group at all.
        try:
            width = len(head)
            return letter, tuple([head] + ["%0*d" % (width, int(p))
                                           for p in parts[1:]])
        except ValueError:
            return letter, (rest,)
    return letter, (rest,)


def figaro_industry(nace, available):
    """Resolve a NACE code onto an industry the I-O table actually carries.

    A source's own classification is usually finer than the input-output
    table's: Eurostat publishes industrial production for `C10` while FIGARO
    aggregates food, beverages and tobacco into `C10-12`. Attaching the series
    to a `C10` node that exists but carries no edge produces a sector page with
    nothing on it - which reads as missing data rather than as a mismatch of
    granularity.

    Derived from whatever codes the graph actually holds rather than a fixed
    table, so re-running the I-O build on a differently aggregated edition
    fixes this by itself. Exact match wins; then the tightest group containing
    the code; a bare section letter only as a last resort.
    """
    if not nace:
        return None
    want = nace.strip().upper()
    if want in available:
        return want
    letter, digits = _members(want)
    if not letter:
        return None
    if digits is None:
        # A bare section letter cannot resolve *down* in general - section C
        # holds a dozen manufacturing divisions and picking one would be an
        # invention. But several NACE sections contain exactly one division:
        # D is electricity and nothing else, and `D` and `D35` are two names
        # for the same thing. Where the table offers exactly one candidate
        # inside the section, that is not a choice being made.
        inside = [c for c in available if _members(c)[0] == letter]
        return inside[0] if len(inside) == 1 else None
    best, best_size = None, None
    for cand in available:
        cl, cm = _members(cand)
        if cl != letter or cand == want:
            continue
        if cm is None:                      # the whole section
            size = 999
            covers = True
        else:
            size = len(cm)
            covers = bool(digits) and all(d in cm for d in digits)
        if covers and (best_size is None or size < best_size):
            best, best_size = cand, size
    return best


def nace_for_naics(code):
    """(targets, exact) for a NAICS code, longest prefix first.

    `exact` is False when the code only matched a straddling root, which is
    what the caller turns into `measures_partial`. Returns `((), False)` when
    nothing matches - an unmapped code stays unlinked rather than being
    attached to its nearest neighbour, because a wrong sector attachment is
    worse than none: it would put a series into somebody else's supply chain.
    """
    if not code:
        return (), False
    c = code.strip().upper()
    for n in range(len(c), 0, -1):
        hit = NAICS_TO_NACE.get(c[:n])
        if hit:
            return hit, len(hit) == 1
    return (), False
