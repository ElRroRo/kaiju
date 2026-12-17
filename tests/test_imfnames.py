"""What the IMF's dimension codes are allowed to become.

The titles this fixes were "International trade in goods, DEU, MG" and
"..., DEU, XG" - imports and exports, opposite signs, indistinguishable. Three
properties keep the fix honest, and two of them are failures the first build
actually shipped.

**Only the flow's own indicator codelist may be read.** A DSD carries fifty
codelists and the same token means different things in different ones. Merged,
`U` came back as "Low reliability" - an observation-status code - for a
dataflow that means "Unemployment rate" by it.

**An unknown code stays the code.** A guessed meaning is the one outcome worse
than an opaque one, and this is where it would enter.

**Position is never trusted.** Which dimensions a dataflow populates is its own
business, so the segment carrying the indicator is found by asking the
codelist, not by counting dots.

    python -m pytest tests/test_imfnames.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import imfnames                                       # noqa: E402

# A DSD carrying two codelists that both define `U`, which is the shape that
# produced the wrong answer.
DSD = """<?xml version='1.0' encoding='UTF-8'?>
<mes:Structure
  xmlns:mes="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message"
  xmlns:str="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure"
  xmlns:com="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common">
 <mes:Structures><str:Codelists>
  <str:Codelist id="CL_OBS_STATUS">
    <str:Code id="U"><com:Name>Low reliability</com:Name></str:Code>
  </str:Codelist>
  <str:Codelist id="CL_LS_INDICATOR">
    <str:Code id="U"><com:Name>Unemployment rate</com:Name></str:Code>
    <str:Code id="LF"><com:Name>Labor force</com:Name></str:Code>
  </str:Codelist>
 </str:Codelists></mes:Structures>
</mes:Structure>"""


def test_only_the_flows_own_indicator_codelist_is_read():
    """`U` means two different things in one payload. Merging them was the bug."""
    got = imfnames._parse(DSD.encode("utf-8"), "LS")
    assert got == {"U": "Unemployment rate", "LF": "Labor force"}, got
    assert "Low reliability" not in got.values()


def test_a_name_is_transliterated_because_the_store_is_ascii():
    assert imfnames._ascii(u"Curaçao") == "Curacao"
    assert imfnames._ascii(None) == ""


def test_a_known_code_resolves(monkeypatch):
    monkeypatch.setattr(imfnames, "_MEM", {"ITG": {"MG": "Imports of goods"}})
    assert imfnames.name("IMF.STA,ITG", "MG") == "Imports of goods"


def test_an_unknown_code_stays_the_code(monkeypatch):
    """The one rule that keeps this honest: never invent a meaning."""
    monkeypatch.setattr(imfnames, "_MEM", {"ITG": {}})
    assert imfnames.name("IMF.STA,ITG", "ZZZ") is None
    title = imfnames.retitle("International trade in goods", "DEU", "ZZZ",
                             "IMF.STA,ITG")
    assert title == "International trade in goods, DEU, ZZZ", title


def test_a_dead_dsd_falls_back_to_the_checked_in_table(monkeypatch):
    """FM and HPD answer 204 and are named by hand, not left opaque."""
    monkeypatch.setattr(imfnames, "_MEM", {})
    got = imfnames.name("FM", "G1_S13_POGDP_PT")
    assert got and "revenue" in got.lower(), got


def test_commodities_are_not_duplicated_here(monkeypatch):
    """PCPS routes to the table the store already carries."""
    monkeypatch.setattr(imfnames, "_MEM", {})
    assert imfnames.name("PCPS", "PGOLD") == "Gold"


def test_a_code_that_restates_its_own_label_is_dropped(monkeypatch):
    """"Consumer price index, ABW, CPI" says it twice."""
    monkeypatch.setattr(imfnames, "_MEM", {})
    got = imfnames.retitle("Consumer price index", "ABW", "CPI", "IMF.STA,CPI")
    assert got == "Consumer price index, ABW", got


def test_the_indicator_is_found_by_asking_not_by_counting(monkeypatch):
    monkeypatch.setattr(imfnames, "_MEM", {"ITG": {"MG": "Imports of goods"}})
    # Same code, dimensions in a different order. Position would get one of
    # these wrong; matching cannot.
    assert imfnames.indicator_in("IMF.STA,ITG",
                                 ["DEU", "MG", "CIF_USD", "M"]) == "MG"
    assert imfnames.indicator_in("IMF.STA,ITG",
                                 ["DEU", "CIF_USD", "MG", "M"]) == "MG"


def test_a_code_with_nothing_recognisable_names_no_indicator(monkeypatch):
    monkeypatch.setattr(imfnames, "_MEM", {"ITG": {"MG": "Imports of goods"}})
    assert imfnames.indicator_in("IMF.STA,ITG", ["DEU", "ZZZ", "M"]) is None


def test_a_304_never_empties_the_cache(monkeypatch, tmp_path):
    """An unchanged structure must not retitle the store back to codes."""
    cache = tmp_path / "imf_names.json"
    cache.write_text('{"ITG": {"MG": "Imports of goods"}}', encoding="utf-8")
    monkeypatch.setattr(imfnames, "CACHE", str(cache))
    monkeypatch.setattr(imfnames, "_MEM", None)
    monkeypatch.setattr(imfnames.net, "get", lambda *a, **k: (None, {}))
    have = imfnames.refresh()
    assert have.get("ITG", {}).get("MG") == "Imports of goods", have


def test_a_failed_fetch_keeps_what_is_on_disk(monkeypatch, tmp_path):
    cache = tmp_path / "imf_names.json"
    cache.write_text('{"ITG": {"MG": "Imports of goods"}}', encoding="utf-8")
    monkeypatch.setattr(imfnames, "CACHE", str(cache))
    monkeypatch.setattr(imfnames, "_MEM", None)

    def boom(*_a, **_k):
        raise OSError("no network")

    monkeypatch.setattr(imfnames.net, "get", boom)
    have = imfnames.refresh()
    assert have.get("ITG", {}).get("MG") == "Imports of goods", have
