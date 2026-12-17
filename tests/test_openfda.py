"""openFDA enforcement reports (batch us-events). Fixture: real api.fda.gov responses for the report
of 2020-03-11 (3 records per endpoint, total 67 drug / 42 device / 19 food). Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import net, spine, textstore
from kaiju.textsources import openfda

FIX = json.loads((pathlib.Path(__file__).parent / "fixtures" / "openfda" / "enforcement_trim.json").read_text())
RECS = [(k, r) for k, p in FIX.items() for r in p["results"]]


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_published_at_is_the_end_of_the_report_date_in_new_york():
    docs, _ = openfda.rows_for(RECS)
    assert {d["published_at"] for d in docs} == {dt.datetime(2020, 3, 12, 3, 59, 59, tzinfo=dt.timezone.utc)}   # EDT


def test_rows_one_doc_and_one_mention_per_recall_number():
    ix = spine.Index(spine.institution_rows())
    docs, ments = openfda.rows_for(RECS, index=ix)
    assert len(docs) == len(ments) == 9 and len({d["doc_id"] for d in docs}) == 9
    d = docs[0]
    assert d["doc_id"].startswith("openfda:drug:D-") and d["url"].startswith("https://api.fda.gov/drug/")
    assert d["raw_kept"] is False and d["meta"]["summary"] and d["meta"]["classification"].startswith("Class")
    assert all(m["event_type"].startswith("product_recall") for m in ments)


def test_event_type_carries_the_class():
    assert openfda.event_type({"classification": "Class I"}) == "product_recall_class_i"
    assert openfda.event_type({"classification": "Class III"}) == "product_recall_class_iii"
    assert openfda.event_type({}) == "product_recall"


def test_bad_report_date_raises():
    with pytest.raises(ValueError):
        openfda.parse_date("2020-03-11")
    bad = dict(RECS[0][1], report_date="")
    with pytest.raises(ValueError):
        openfda.rows_for([("drug", bad)])


def test_ingest_and_rewind():
    openfda.ingest(RECS)
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='openfda'").fetchone()[0] == 9
    assert textstore.summary("2020-03-12T03:00:00Z")["docs"] == 0          # before the end of 2020-03-11 ET
    assert textstore.summary("2020-03-12T04:00:00Z")["docs"] == 9


def test_fetch_window_pages_and_checks_the_count():
    p = FIX["drug"]
    calls = []

    def fetch(url):
        calls.append(url)
        return {"meta": {"results": {"total": 3}}, "results": p["results"]}
    assert len(openfda.fetch_window("drug", dt.date(2020, 3, 11), dt.date(2020, 3, 11), fetch=fetch)) == 3
    assert "report_date:[20200311+TO+20200311]" in calls[0]
    with pytest.raises(ValueError):
        openfda.fetch_window("drug", dt.date(2020, 3, 11), dt.date(2020, 3, 11),
                             fetch=lambda u: {"meta": {"results": {"total": 9}}, "results": p["results"]})


def test_a_404_is_an_empty_window_but_a_changed_payload_raises():
    def nf(url):
        raise net.NetError("HTTP 404", status=404)
    assert openfda.fetch_window("food", dt.date(2020, 3, 12), dt.date(2020, 3, 13), fetch=nf) == []
    with pytest.raises(ValueError):
        openfda.fetch_window("food", dt.date(2020, 3, 12), dt.date(2020, 3, 13), fetch=lambda u: {"error": "x"})


def test_history_before_the_source_started_and_a_silent_month_raises():
    assert openfda.history(dt.date(2008, 9, 1), dt.date(2008, 9, 30))["note"] == "before_source"

    def nf(url):
        raise net.NetError("HTTP 404", status=404)
    res = openfda.history(dt.date(2020, 4, 1), dt.date(2020, 4, 30), fetch=nf)
    assert res["new"] == 0 and len(res["errors"]) == 1 and "weekly" in res["errors"][0]


def test_history_skips_known_ids():
    def fetch(url):
        kind = url.split("/")[3]
        p = FIX[kind]
        return {"meta": {"results": {"total": 3}}, "results": p["results"]}
    day = dt.date(2020, 3, 11)
    first = openfda.history(day, day, fetch=fetch)
    assert first["new"] == 9 and first["errors"] == []
    known = {"openfda:%s:%s" % (k, r["recall_number"]) for k, r in RECS}
    assert openfda.history(day, day, known=known, fetch=fetch)["new"] == 0
