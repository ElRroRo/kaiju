"""USITC HTS revisions (batch us-events). Fixtures: real releaseList entries (3 of 185) and the first 40 lines of
`pdftotext -layout` over the real Change Record PDFs of 2026 Rev 22, 2020 Rev 3 and the 2015 Presproc release.
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import spine, textstore
from kaiju.textsources import usitc_hts as hts

FX = pathlib.Path(__file__).parent / "fixtures" / "usitc_hts"
LIST = json.loads((FX / "releaselist_trim.json").read_text())


def text(n):
    return (FX / ("changerecord_%s.txt" % n)).read_text()


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_release_list_is_parsed_sorted_and_a_changed_layout_raises():
    rel = hts.parse_release_list(LIST)
    assert [r["name"] for r in rel] == ["Presproc", "2020HTSARev3", "2026HTSRev22"]
    assert rel[0]["start"] == dt.date(2015, 10, 7) and rel[-1]["start"] == dt.date(2026, 10, 30)
    for bad in ([], {"error": "x"}, [{"name": "a"}]):
        with pytest.raises(ValueError):
            hts.parse_release_list(bad)


def test_published_at_is_the_end_of_the_start_day_in_new_york():
    docs, _ = hts.rows_for(hts.parse_release_list(LIST))
    by = {d["meta"]["release"]: d for d in docs}
    assert by["2026HTSRev22"]["published_at"] == dt.datetime(2026, 10, 31, 3, 59, 59, tzinfo=dt.timezone.utc)   # EDT
    assert by["2020HTSARev3"]["published_at"] == dt.datetime(2020, 2, 14, 4, 59, 59, tzinfo=dt.timezone.utc)   # EST


def test_change_record_digest_reads_chapters_and_proclamation_refs():
    ch, refs = hts.digest_change_record(text("2026HTSRev22"))
    assert ch == "99" and refs == ["PP 11076"]
    ch, refs = hts.digest_change_record(text("2020HTSARev3"))
    assert ch.startswith("3, 16, 28") and ch.endswith("and 99")
    ch, refs = hts.digest_change_record(text("Presproc"))
    assert refs == ["PP 9333"]
    assert hts.digest_change_record("nothing useful here") == (None, [])


def test_rows_keep_link_and_digest_but_not_the_pdf():
    ix = spine.Index(spine.institution_rows())
    rel = hts.parse_release_list(LIST)
    dg = {"2026HTSRev22": ("99", ["PP 11076"], "read")}
    docs, ments = hts.rows_for(rel, digests=dg, index=ix)
    d = [x for x in docs if x["doc_id"] == "hts:2026HTSRev22"][0]
    assert d["url"] == "https://hts.usitc.gov/reststop/file?release=2026HTSRev22&filename=Change%20Record"
    assert d["meta"]["references"] == ["PP 11076"] and d["raw_kept"] is False and d["entity_ids"] == ["inst:us-gov"]
    assert [x for x in docs if x["doc_id"] == "hts:Presproc"][0]["meta"]["change_record"] == "not read"
    assert {m["event_type"] for m in ments} == {"tariff_schedule_revision"} and len(ments) == 3


def test_history_filters_by_start_date_skips_known_and_survives_an_unreadable_pdf():
    def pdf(url):
        raise OSError("blocked")
    res = hts.history(dt.date(2020, 1, 1), dt.date(2020, 12, 31), fetch=lambda u: LIST, fetch_pdf=pdf)
    assert res["new"] == 1 and res["seen"] == 1 and res["change_records_unread"] == 1
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='usitc_hts'").fetchone()[0] == 1
    again = hts.history(dt.date(2020, 1, 1), dt.date(2020, 12, 31), known={"hts:2020HTSARev3"},
                        fetch=lambda u: LIST, fetch_pdf=pdf)
    assert again["new"] == 0 and again["seen"] == 1
    assert hts.history(dt.date(2008, 9, 1), dt.date(2008, 9, 30), fetch=lambda u: LIST)["seen"] == 0


def test_rewind_sees_a_release_only_after_its_day_ends():
    hts.ingest(hts.parse_release_list(LIST))
    assert textstore.summary("2026-10-31T03:00:00Z")["docs"] == 2
    assert textstore.summary("2026-10-31T04:00:00Z")["docs"] == 3
