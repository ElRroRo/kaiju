"""The classification hop, tested - because it decides which supply chain a
series belongs to and gets no second opinion.

Kaiju's rule is that it never joins taxonomy to taxonomy. That rule was
reasoned about firms, where a CIK carries its own SIC; an industrial production
index is not a firm, so FRED's NAICS has to reach FIGARO's NACE or the series
attaches to nothing. What keeps it honest is direction and level - coarsen the
target, never the source - plus preserving the straddles instead of resolving
them.

The failure this guards against is not an exception. It is a series quietly
landing in the wrong industry's supply chain and being believed.

    python -m pytest tests/test_crosswalk.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import crosswalk  # noqa: E402

# The industries FIGARO's industry-by-industry table actually publishes, read
# off the live response rather than imagined.
FIGARO = [
    "A01", "A02", "A03", "B", "C10-12", "C13-15", "C16", "C17", "C18", "C19",
    "C20", "C21", "C22", "C23", "C24", "C25", "C26", "C27", "C28", "C29",
    "C30", "C31_32", "C33", "D", "D35", "E36", "E37-39", "F", "G45", "G46",
    "G47", "H49", "H50", "H51", "H52", "H53", "I", "J58", "J59_60", "J61",
    "J62_63", "K64", "K65", "K66", "L", "M69_70", "M71", "M72", "M73",
    "M74_75", "N77", "N78", "N79", "N80-82", "O84", "P85", "Q86", "Q87_88",
    "R90-92", "R93", "S94", "S95", "S96",
]


def test_exact_match_wins():
    assert crosswalk.figaro_industry("C29", FIGARO) == "C29"


def test_finer_code_resolves_into_its_group():
    for code, want in (("C10", "C10-12"), ("C11", "C10-12"), ("C12", "C10-12"),
                       ("C13", "C13-15"), ("C15", "C13-15"),
                       ("C31", "C31_32"), ("C32", "C31_32"),
                       ("J59", "J59_60"), ("M70", "M69_70"),
                       ("N81", "N80-82"), ("R91", "R90-92"),
                       ("Q88", "Q87_88")):
        got = crosswalk.figaro_industry(code, FIGARO)
        assert got == want, "%s -> %s, wanted %s" % (code, got, want)


def test_tightest_group_wins_over_the_bare_section():
    """`D` and `D35` both exist; a code inside D35 must not fall back to D."""
    assert crosswalk.figaro_industry("D35", FIGARO) == "D35"


def test_a_single_division_section_resolves_to_it():
    """NACE section D is electricity and nothing else, so `D` and `D35` name
    the same thing. The US block carries only `D35`, and refusing to step down
    left seventeen utility series unattached."""
    assert crosswalk.figaro_industry("D", ["D35", "C20", "E36"]) == "D35"


def test_a_multi_division_section_refuses_to_step_down():
    """C holds a dozen manufacturing divisions; picking one would be an
    invention, not a resolution."""
    assert crosswalk.figaro_industry(
        "C", ["C10-12", "C13-15", "C16", "D35"]) is None


def test_a_code_in_no_group_stays_unlinked():
    """Wrong is worse than absent: an unmatched code must not be attached to
    its nearest neighbour, or a series lands in somebody else's supply chain."""
    for code in ("C99", "X1", "Z", "", None):
        assert crosswalk.figaro_industry(code, FIGARO) is None, code


def test_naics_manufacturing_lands_where_it_should():
    cases = {
        "3361T3": ("C29",),        # motor vehicles, FRED's own notation
        "33611": ("C29",),
        "3364": ("C30",),          # aerospace is NOT motor vehicles
        "3254": ("C21",),          # pharmaceutical preparations
        "334": ("C26",),
        "333": ("C28",),           # machinery, not electronics
        "335": ("C27",),
        "311": ("C10-12",),
        "21": ("B",),
    }
    for naics, want in cases.items():
        got, exact = crosswalk.nace_for_naics(naics)
        assert got == want, "%s -> %s, wanted %s" % (naics, got, want)
        assert exact, "%s should be unambiguous" % naics


def test_straddles_are_preserved_not_resolved():
    for naics, want in (("336", ("C29", "C30")),
                        ("325", ("C20", "C21")),
                        ("221", ("D", "E36"))):
        got, exact = crosswalk.nace_for_naics(naics)
        assert got == want, "%s -> %s" % (naics, got)
        assert not exact, "%s is a straddle and must not claim to be exact" % naics


def test_a_finer_code_resolves_its_own_straddle():
    """3254 sits inside 325, which straddles. The finer code must win."""
    got, exact = crosswalk.nace_for_naics("3254")
    assert got == ("C21",) and exact
    got, exact = crosswalk.nace_for_naics("3361")
    assert got == ("C29",) and exact


def test_unmapped_naics_returns_nothing():
    for naics in ("999", "", None, "51999999"):
        got, exact = crosswalk.nace_for_naics(naics)
        if naics == "51999999":
            # 519 is mapped, and a longer code under it legitimately inherits.
            assert got == ("J62_63",), got
            continue
        assert got == () and not exact, naics


def _run():
    ok = True
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_"):
            continue
        try:
            fn()
            print("PASS %s" % name)
        except AssertionError as e:
            ok = False
            print("FAIL %s: %s" % (name, e))
    return ok


if __name__ == "__main__":
    sys.exit(0 if _run() else 1)
