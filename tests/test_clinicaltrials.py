"""ClinicalTrials.gov v2 (batch us-events). Fixture: real API responses for industry phase 2/3 studies first
posted on 2020-03-16 (6) and with results first posted on 2020-03-16 (6), the first 4 of each kept.
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import spine, textstore
from kaiju.textsources import clinicaltrials as ct

FIX = json.loads((pathlib.Path(__file__).parent / "fixtures" / "clinicaltrials" / "studies_trim.json").read_text())


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_published_at_is_the_end_of_the_post_date_in_new_york():
    docs, _ = ct.rows_for(FIX["registered"]["studies"], "registered")
    assert {d["published_at"] for d in docs} == {dt.datetime(2020, 3, 17, 3, 59, 59, tzinfo=dt.timezone.utc)}
    docs, _ = ct.rows_for(FIX["results"]["studies"], "results")
    assert all(d["published_at"].year >= 2020 for d in docs) and all(d["doc_id"].endswith(":results") for d in docs)


def test_rows_keep_title_sponsor_phase_conditions_and_link():
    ix = spine.Index(spine.institution_rows())
    docs, ments = ct.rows_for(FIX["registered"]["studies"], "registered", index=ix)
    assert len(docs) == len(ments) == 4
    d = docs[0]
    assert d["doc_id"] == "ctgov:NCT04308681:registered" and d["url"] == "https://clinicaltrials.gov/study/NCT04308681"
    assert d["meta"]["sponsor"] == "Bristol-Myers Squibb" and d["meta"]["phases"] == ["PHASE2"]
    assert d["meta"]["conditions"] == ["Pulmonary Fibrosis"] and d["raw_kept"] is False
    assert ments[0]["event_type"] == "clinical_trial_registered" and ments[0]["happened_on"] == "2020-03-16"


def test_month_only_dates_are_the_end_of_the_month_and_junk_raises():
    assert ct._d("2020-02") == dt.date(2020, 2, 29) and ct._d("2020-12") == dt.date(2020, 12, 31)
    with pytest.raises(ValueError):
        ct._d("March 2020")


def test_a_study_without_the_date_for_its_kind_raises():
    st = json.loads(json.dumps(FIX["registered"]["studies"][0]))
    del st["protocolSection"]["statusModule"]["resultsFirstPostDateStruct"]
    with pytest.raises(ValueError):
        ct.rows_for([st], "results")


def test_ingest_and_rewind():
    ct.ingest(FIX["registered"]["studies"], "registered")
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='clinicaltrials'").fetchone()[0] == 4
    assert textstore.summary("2020-03-17T03:00:00Z")["docs"] == 0
    assert textstore.summary("2020-03-17T04:00:00Z")["docs"] == 4


def test_fetch_window_follows_page_tokens_and_checks_the_count():
    s = FIX["registered"]["studies"]
    pages = [{"totalCount": 4, "studies": s[:2], "nextPageToken": "tok"}, {"totalCount": 4, "studies": s[2:]}]
    urls = []

    def fetch(url):
        urls.append(url)
        return pages[len(urls) - 1]
    assert len(ct.fetch_window("registered", dt.date(2020, 3, 16), dt.date(2020, 3, 16), fetch=fetch)) == 4
    assert "AREA%5BStudyFirstPostDate%5D" in urls[0] and "pageToken=tok" in urls[1] and "INDUSTRY" in urls[0]
    with pytest.raises(ValueError):
        ct.fetch_window("registered", dt.date(2020, 3, 16), dt.date(2020, 3, 16),
                        fetch=lambda u: {"totalCount": 9, "studies": s})


def test_an_empty_window_is_empty_but_a_changed_payload_raises():
    assert ct.fetch_window("results", dt.date(2020, 3, 1), dt.date(2020, 3, 1),
                           fetch=lambda u: {"totalCount": 0, "studies": []}) == []
    with pytest.raises(ValueError):
        ct.fetch_window("results", dt.date(2020, 3, 1), dt.date(2020, 3, 1), fetch=lambda u: {"error": "x"})
    with pytest.raises(ValueError):
        ct.fetch_window("results", dt.date(2020, 3, 1), dt.date(2020, 3, 1), fetch=lambda u: {"studies": []})


def test_history_skips_known_and_reports_window_errors():
    def fetch(url):
        k = "results" if "AREA%5BResultsFirstPostDate" in url else "registered"
        return {"totalCount": 4, "studies": FIX[k]["studies"]}
    day = dt.date(2020, 3, 16)
    assert ct.history(day, day, fetch=fetch)["new"] == 8
    known = {"ctgov:%s:registered" % s["protocolSection"]["identificationModule"]["nctId"] for s in FIX["registered"]["studies"]}
    assert ct.history(day, day, known=known, fetch=fetch)["new"] == 4

    def broken(url):
        raise ValueError("boom")
    res = ct.history(day, day, fetch=broken)
    assert res["new"] == 0 and len(res["errors"]) == 2
