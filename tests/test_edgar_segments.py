import datetime as dt
import json
import os
import pytest

from kaiju.textsources import edgar
from kaiju.textsources.edgar_segments import segments

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "edgar_segments")


def _load_fixtures():
    index_path = os.path.join(FIXTURES_DIR, "index.json")
    if not os.path.exists(index_path):
        pytest.skip("Fixtures directory not found: %s" % FIXTURES_DIR)
    with open(index_path) as f:
        return json.load(f)


def test_empty_text():
    assert segments("", dt.date(2020, 1, 1)) == []


def test_all_30_fixtures_tile_completely():
    fixtures = _load_fixtures()
    assert len(fixtures) == 30, "Expected 30 fixtures, got %d" % len(fixtures)

    for row in fixtures:
        fn = row["file"]
        path = os.path.join(FIXTURES_DIR, fn)
        with open(path) as f:
            text = f.read()
        day = dt.date.fromisoformat(row["date_filed"])
        segs = segments(text, day)

        assert len(segs) > 0, "%s returned no segments" % fn
        assert segs[0]["start"] == 0, "%s: first segment does not start at 0" % fn

        for i in range(len(segs) - 1):
            assert segs[i]["end"] == segs[i + 1]["start"], (
                "%s: gap/overlap between segment %d (%d..%d) and %d (%d..%d)"
                % (fn, i, segs[i]["start"], segs[i]["end"], i + 1, segs[i + 1]["start"], segs[i + 1]["end"])
            )

        assert segs[-1]["end"] == len(text), (
            "%s: last segment end (%d) != len(text) (%d)" % (fn, segs[-1]["end"], len(text))
        )
        assert "".join(s["text"] for s in segs) == text, "%s: concatenated segment text != input text" % fn

        # Segment types and items check
        for s in segs:
            assert s["kind"] in ("item", "exhibit", "preamble"), "%s: invalid kind %s" % (fn, s["kind"])
            if s["kind"] == "preamble":
                assert s["item"] is None, "%s: preamble has item %s" % (fn, s["item"])
            elif s["kind"] == "exhibit":
                assert s["item"] is None, "%s: exhibit has item %s" % (fn, s["item"])
                assert s["title"] is not None, "%s: exhibit has no title" % fn
            elif s["kind"] == "item":
                assert s["item"] is not None, "%s: item segment has no item code" % fn
                if day >= edgar.DECIMAL_ITEMS_FROM:
                    assert s["item"] in edgar.ITEMS, "%s: decimal item %s not in ITEMS" % (fn, s["item"])
                else:
                    assert s["item"] in edgar.OLD_ITEMS, "%s: pre-2004 item %s not in OLD_ITEMS" % (fn, s["item"])


def test_decimal_fixtures_agree_with_headers():
    fixtures = _load_fixtures()
    decimal_fixtures = [r for r in fixtures if dt.date.fromisoformat(r["date_filed"]) >= edgar.DECIMAL_ITEMS_FROM]
    assert len(decimal_fixtures) == 15, "Expected 15 decimal fixtures, got %d" % len(decimal_fixtures)

    for row in decimal_fixtures:
        fn = row["file"]
        path = os.path.join(FIXTURES_DIR, fn)
        with open(path) as f:
            text = f.read()
        day = dt.date.fromisoformat(row["date_filed"])
        segs = segments(text, day)
        seg_items = [s["item"] for s in segs if s["kind"] == "item"]
        hdr_items = edgar.remap_items(row["items"], day)
        assert set(seg_items) == set(hdr_items), (
            "%s: segment items %s != header items %s" % (fn, seg_items, hdr_items)
        )


def test_edge_case_in_sentence_item_reference_is_not_heading():
    text = (
        "=== 8-K test.htm ===\n"
        "Item 1.01 Entry into a Material Definitive Agreement.\n\n"
        "The company entered into an agreement as described in Item 2.01 above on March 1, 2020.\n"
        "Pursuant to Item 2.03 of this Current Report, further notes were issued.\n"
        "Item 2.01 was amended on March 2, 2020.\n"
    )
    segs = segments(text, dt.date(2020, 3, 1))
    items = [s["item"] for s in segs if s["kind"] == "item"]
    assert items == ["1.01"], "Expected only Item 1.01, got %s" % items


def test_edge_case_table_of_contents_is_not_heading():
    text = (
        "=== 8-K toc_test.htm ===\n"
        "TABLE OF CONTENTS\n\n"
        "Item 1.01 Entry into a Material Definitive Agreement ....... 2\n"
        "Item 2.01 Completion of Acquisition ........................ 4\n\n"
        "Item 1.01 Entry into a Material Definitive Agreement.\n\n"
        "Full text of agreement entered.\n\n"
        "Item 2.01 Completion of Acquisition or Disposition of Assets.\n\n"
        "Full text of acquisition completed.\n"
    )
    segs = segments(text, dt.date(2020, 3, 1))
    item_segs = [s for s in segs if s["kind"] == "item"]
    assert [s["item"] for s in item_segs] == ["1.01", "2.01"]
    # Check that the segment text contains the body, not just the TOC line
    assert "Full text of agreement entered" in item_segs[0]["text"]
    assert "Full text of acquisition completed" in item_segs[1]["text"]


def test_preamble_and_exhibit_structure():
    text = (
        "=== 8-K sample.htm ===\n"
        "Preamble text here before any item.\n\n"
        "Item 8.01 Other Events.\n\n"
        "Something happened.\n\n"
        "=== EX-99.1 pressrelease.htm ===\n"
        "Press release text.\n"
    )
    segs = segments(text, dt.date(2021, 5, 1))
    assert len(segs) == 3
    assert segs[0]["kind"] == "preamble"
    assert segs[0]["item"] is None
    assert "Preamble text here" in segs[0]["text"]

    assert segs[1]["kind"] == "item"
    assert segs[1]["item"] == "8.01"
    assert segs[1]["title"] == "Other Events"
    assert "Something happened." in segs[1]["text"]

    assert segs[2]["kind"] == "exhibit"
    assert segs[2]["item"] is None
    assert "EX-99.1 pressrelease.htm" in segs[2]["title"]
    assert "Press release text." in segs[2]["text"]
