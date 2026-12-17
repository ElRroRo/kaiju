"""GovInfo and Congress.gov (batch us-text). Both are KEY-GATED and no api.data.gov key was available, so
neither was fetched live. Fixtures are the real sample responses published by the data owners:
GPO's `samples/collections/*.json` (usgpo/api) and the Library of Congress's `bill_117.txt`
(api.congress.gov repo). The `dateIssued` branch of GovInfo (the `published` service) has no real sample
to copy and is exercised with a small DOCUMENTED-SHAPE dict, marked as such.
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import backfill, capture, settings, spine, textstore
from kaiju.textsources import apikeyed, congress, govinfo

FIX = pathlib.Path(__file__).parent / "fixtures"
CREC = json.loads((FIX / "govinfo" / "CREC-sample.json").read_text())
BILLS = json.loads((FIX / "govinfo" / "BILLS-sample.json").read_text())
CONG = json.loads((FIX / "congress" / "bill_117_sample.json").read_text())


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    settings._cache["mtime"] = None
    monkeypatch.setattr(settings, "PATH", str(tmp_path / "none.json"))        # no keys unless a test writes some


def with_key(tmp_path, monkeypatch, **keys):
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"keys": keys}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None


# ---- keys ----------------------------------------------------------------------------

def test_without_a_key_everything_skips_with_the_reason_and_writes_nothing():
    with pytest.raises(apikeyed.MissingKey) as e:
        apikeyed.key_for("govinfo")
    assert "api.data.gov" in str(e.value) and "govinfo.gov/api-signup" in str(e.value)
    assert govinfo.history(dt.date(2020, 3, 1), dt.date(2020, 3, 3))["skipped"]
    assert congress.history(dt.date(2020, 3, 1), dt.date(2020, 3, 3))["skipped"]
    status, info = backfill.day_govinfo(dt.date(2020, 3, 2), set(), {})
    assert status == "skipped" and "api.data.gov" in info["reason"]
    assert backfill.day_congress(dt.date(2020, 3, 2), set(), {})[0] == "skipped"
    assert capture.job_govinfo(dt.date(2020, 3, 2), set())[0] == "skipped"
    assert capture.job_congress(dt.date(2020, 3, 2), set())[0] == "skipped"
    assert textstore.view().execute("SELECT count(*) FROM docs").fetchone()[0] == 0


def test_demo_key_is_refused_and_specific_name_wins(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, api_data_gov="DEMO_KEY")
    with pytest.raises(apikeyed.MissingKey):
        apikeyed.key_for("congress")
    with_key(tmp_path, monkeypatch, api_data_gov="shared-key", congress="own-key")
    assert apikeyed.key_for("congress") == "own-key" and apikeyed.key_for("govinfo") == "shared-key"


# ---- govinfo -------------------------------------------------------------------------

def test_govinfo_event_types_from_package_ids():
    assert govinfo.event_type("BILLS-115hr1625enr") == "bill_enrolled"
    assert govinfo.event_type("BILLS-115hr4403rh") == "bill_reported"
    assert govinfo.event_type("BILLS-115hr5503ih") == "bill_introduced"
    assert govinfo.event_type("CREC-2018-04-02") == "congressional_record_issue"
    assert govinfo.event_type("PLAW-115publ31") == "law_enacted"


def test_govinfo_real_sample_without_dateissued_uses_last_modified_never_a_date():
    docs, ments = govinfo.rows_for(CREC["packages"])
    assert len(docs) == len(CREC["packages"]) == len(ments)
    d = docs[0]
    assert d["doc_id"] == "govinfo:CREC-2018-04-02" and d["meta"]["time_basis"] == "last_modified"
    assert d["published_at"] == dt.datetime(2018, 4, 5, 13, 4, 12, tzinfo=dt.timezone.utc)
    assert d["url"] == "https://www.govinfo.gov/app/details/CREC-2018-04-02" and d["raw_kept"] is False


def test_govinfo_dateissued_is_the_end_of_that_day_new_york():
    pkg = {"packageId": "PLAW-115publ31", "lastModified": "2018-05-01T00:00:00Z", "dateIssued": "2018-03-23",
           "title": "An act (documented-shape example, not a real response)", "docClass": "PLAW", "congress": "115"}
    docs, _ = govinfo.rows_for([pkg])
    assert docs[0]["published_at"] == dt.datetime(2018, 3, 24, 3, 59, 59, tzinfo=dt.timezone.utc)       # EDT


def test_govinfo_paging_follows_nextpage_and_dedupes_and_rejects_changed_payloads():
    p1 = {"packages": BILLS["packages"][:3], "nextPage": "https://api.govinfo.gov/published/x?offsetMark=AoE"}
    p2 = {"packages": BILLS["packages"][2:5], "nextPage": None}
    seq = iter([p1, p2])
    got = govinfo.fetch_day(dt.date(2018, 4, 13), fetch=lambda url: next(seq))
    assert [p["packageId"] for p in got] == [p["packageId"] for p in BILLS["packages"][:5]]
    with pytest.raises(ValueError):
        govinfo.fetch_day(dt.date(2018, 4, 13), fetch=lambda url: {"error": "x"})
    with pytest.raises(ValueError):
        govinfo.rows_for([{"packageId": "CREC-2018-04-02"}])


def test_govinfo_ingest_and_rewind():
    n = govinfo.ingest(CREC["packages"], index=spine.Index(spine.institution_rows()))
    assert n == len(CREC["packages"])
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='govinfo'").fetchone()[0] == n
    assert textstore.summary("2018-04-01T00:00:00Z")["docs"] == 0


def test_govinfo_day_runner_with_a_key_uses_the_fetcher(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, api_data_gov="k")
    page = {"packages": CREC["packages"][:4], "nextPage": None}
    status, info = backfill.day_govinfo(dt.date(2018, 4, 5), {"govinfo:CREC-2018-04-02"}, {}, fetch=lambda url: page)
    assert status == "ok" and info["new"] == 3


# ---- congress ------------------------------------------------------------------------

def test_congress_event_types_from_action_text():
    assert congress.event_type("Became Public Law No: 117-108.") == "law_enacted"
    assert congress.event_type("Referred to the House Committee on Financial Services.") == "bill_referred"
    assert congress.event_type("Motion to reconsider laid on the table Agreed to without objection.") == "bill_passed_chamber"
    assert congress.event_type("Presented to President.") == "bill_to_president"
    assert congress.event_type("Introduced in House") == "bill_introduced"
    assert congress.event_type("something unusual") == "bill_action"


def test_congress_time_uses_action_time_in_new_york_else_end_of_day():
    docs, ments = congress.rows_for(CONG["bills"])
    with_time = next(d for d in docs if d["meta"]["time_basis"] == "action_time_new_york")
    assert with_time["published_at"] == dt.datetime(2022, 4, 1, 16, 34, 43, tzinfo=dt.timezone.utc)      # 12:34:43 EDT
    date_only = next(d for d in docs if d["meta"]["time_basis"] == "action_date_end_of_day")
    assert date_only["published_at"] == dt.datetime(2022, 4, 2, 3, 59, 59, tzinfo=dt.timezone.utc)
    assert len(docs) == len(ments) == len(CONG["bills"])
    assert with_time["doc_id"] == "congress:117-hr-3617:2022-04-01" and with_time["title"] == "MORE Act"
    assert with_time["url"] == "https://www.congress.gov/bill/117th-congress/house-bill/3617"


def test_congress_empty_title_falls_back_to_type_and_number():
    docs, _ = congress.rows_for(CONG["bills"])
    assert next(d for d in docs if d["meta"]["number"] == "7343")["title"] == "HR 7343"


def test_congress_paging_and_changed_payload():
    calls = []

    def fetch(url):
        calls.append(url)
        i = len(calls) - 1
        return {"bills": CONG["bills"][i * 10:(i + 1) * 10], "pagination": {"count": 20}}
    got = congress.fetch_day(dt.date(2022, 4, 3), fetch=fetch)
    assert len(got) == 20 and len(calls) == 2          # offset advances by what came back
    with pytest.raises(ValueError):
        congress.fetch_day(dt.date(2022, 4, 3), fetch=lambda u: {"message": "rate limited"})
    assert "fromDateTime=2022-04-03T00%3A00%3A00Z" in calls[0] and "offset=10" in calls[1]
    assert "fromDateTime=2022-04-03T00%3A00%3A00Z" in calls[0] and "sort=updateDate+desc" in calls[0]


def test_congress_ingest_and_runner(tmp_path, monkeypatch):
    with_key(tmp_path, monkeypatch, congress="k")
    payload = {"bills": CONG["bills"], "pagination": {"count": len(CONG["bills"])}}
    status, info = backfill.day_congress(dt.date(2022, 4, 3), set(), {}, fetch=lambda url: payload)
    assert (status, info["new"]) == ("ok", len(CONG["bills"]))
    assert textstore.view().execute("SELECT count(*) FROM docs WHERE source='congress'").fetchone()[0] == len(CONG["bills"])


def test_govinfo_asks_for_one_day_with_an_exclusive_end_date():
    # Live 2026-11-05: published/D/D returns 0; published/D/D+1 returns D's packages.
    import datetime as _d
    from kaiju.textsources import govinfo
    seen = []
    def fake(url):
        seen.append(url)
        return {"count": 2, "nextPage": None, "packages": [
            {"packageId": "FR-2022-06-15", "dateIssued": "2022-06-15"},
            {"packageId": "FR-2022-06-16", "dateIssued": "2022-06-16"}]}
    out = govinfo.fetch_day(_d.date(2022, 6, 15), fetch=fake)
    assert "/published/2022-06-15/2022-06-16?" in seen[0]
    assert [p["packageId"] for p in out] == ["FR-2022-06-15"]
