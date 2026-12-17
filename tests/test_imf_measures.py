"""The multi-measure IMF queries get each series' unit from its own code.

v0.5.0 stored ~1,260 percentages and percent changes as "index" because one
query returns several transformations and all of them took the query's unit;
the scan then took the log-change of an unemployment rate.

    python tests/test_imf_measures.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import transform  # noqa: E402
from kaiju.adapters import imf  # noqa: E402


def _m(flow, code):
    return imf.measure_of(flow, code.split("."))


def main():
    assert _m("IMF.STA,LS", "ECU.U.YOY_PCH_PT.M") == (
        "pct_chg", "year-on-year % change")
    assert _m("IMF.STA,LS", "ECU.U.PT.M")[0] == "pct"
    assert _m("IMF.STA,LS", "PRT.UP.PE.M")[0] == "persons"
    assert _m("IMF.STA,ITG", "MNE.XG.FOB_USD.M") == ("usd", "FOB, US dollars")
    assert _m("IMF.STA,ITG", "MNE.XG.CIF_POP_PCH_PT.M")[0] == "pct_chg"
    assert _m("IMF.STA,MFS_MA", "KOS.CIC.EUR.M")[0] == "eur"
    print("ok  each transformation code maps to its own unit")

    # Rates and changes are differenced, never logged; levels may be logged.
    for code in ("ECU.U.YOY_PCH_PT.M", "ECU.U.PT.M"):
        assert transform.is_rate(_m("IMF.STA,LS", code)[0]), code
    assert not transform.is_rate(_m("IMF.STA,LS", "PRT.UP.PE.M")[0])
    print("ok  the scan differences rates and changes instead of logging them")

    # Single-measure queries keep their declared unit, and unknown codes are
    # left alone rather than guessed.
    assert _m("IMF.STA,CPI", "USA.CPI._T.IX.M") is None
    assert _m("IMF.STA,LS", "ECU.U.SOMETHING_NEW.M") is None
    assert _m("IMF.STA,LS", "ECU.U.PT") is None
    print("ok  single-measure flows and unknown codes are not touched")
    print("\nall IMF measure tests passed")
    return 0


def test_imf_measures():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
