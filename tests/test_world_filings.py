"""Non-US filings: filings.xbrl.org, France info-financiere, EDINET, DART, Companies House.

Real fixtures: tests/fixtures/xbrl_org, infofin (trimmed live responses, 2026-11-04) and the real
keyless refusals under edinet, dart, companies_house. The keyed row layouts of EDINET, DART and
Companies House are written from their documentation (no key to fetch a real one) and are marked
SPEC_SAMPLE here: they test the parser against the documented shape only, not the live service.

Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import settings, spine, textstore
from kaiju.textsources import companies_house, dart, edinet, infofin, xbrl_org

FIX = pathlib.Path(__file__).parent / "fixtures"


def load(*p):
    return json.loads((FIX.joinpath(*p)).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "keys", lambda: {})


UTC = dt.timezone.utc


# ---- filings.xbrl.org ----------------------------------------------------------

def test_xbrl_one_document_per_filing_dated_by_date_added():
    page = load("xbrl_org", "filings-2024-03-20-on.json")
    rows = xbrl_org.parse(page)
    assert len(rows) == 25 and all(r["lei"] for r in rows)
    docs, ms = xbrl_org.rows_for(rows)
    assert len(docs) == len(ms) == 25
    first = docs[0]
    assert first["published_at"] == dt.datetime(2024, 3, 21, 10, 32, 16, 758607, tzinfo=UTC)
    assert first["meta"]["lei"] == rows[0]["lei"] and first["raw_kept"] is False
    assert first["url"].startswith("https://filings.xbrl.org/")


def test_xbrl_midnight_is_a_date_and_counts_as_end_of_day():
    assert xbrl_org._parse_ts("2021-05-18 00:00:00") == dt.datetime(2021, 5, 18, 23, 59, 59, tzinfo=UTC)


def test_xbrl_lei_resolves_the_entity():
    page = load("xbrl_org", "filings-2024-03-20-on.json")
    rows = xbrl_org.parse(page)
    ix = spine.Index([{"entity_id": "co:x", "name": "Whoever", "lei": rows[0]["lei"], "aliases": [], "tickers": []}])
    docs, _ = xbrl_org.rows_for(rows, index=ix)
    assert docs[0]["entity_ids"] == ["co:x"]


def test_xbrl_wrong_shape_raises_not_zero_rows():
    with pytest.raises(ValueError):
        xbrl_org.parse({"errors": [{"title": "x"}]})
    page = load("xbrl_org", "filings-2024-03-20-on.json")
    page["included"] = []
    with pytest.raises(ValueError):
        xbrl_org.parse(page)


def test_xbrl_history_pages_and_skips_known():
    page = load("xbrl_org", "filings-2024-03-20-on.json")
    page["links"] = {}
    calls = []

    def fetch(url):
        calls.append(url)
        return page
    res = xbrl_org.history(dt.date(2024, 3, 21), dt.date(2024, 3, 21), fetch=fetch)
    assert res["new"] == 25 and res["seen"] == 25 and len(calls) == 1
    known = {"xbrl:" + r["fxo_id"] for r in xbrl_org.parse(page)}
    assert xbrl_org.history(dt.date(2024, 3, 21), dt.date(2024, 3, 21), known=known, fetch=fetch)["new"] == 0
    assert textstore.view().execute("SELECT count(*) FROM raw_documents WHERE source='xbrl_org'").fetchone()[0] == 25


# ---- France ------------------------------------------------------------------

def test_infofin_inside_information_is_typed_and_lei_kept():
    page = load("infofin", "records-2024-03-20.json")
    recs = infofin.parse(page)
    docs, ms = infofin.rows_for(recs)
    assert len(docs) == len(ms) == len(recs) == 30
    inside = [m for m in ms if m["event_type"] == "inside_information"]
    assert len(inside) == 21
    assert any(d["meta"]["lei"] for d in docs)


def test_infofin_time_is_the_later_of_amf_and_issuer_clock_in_utc():
    rec = dict(load("infofin", "records-2024-03-20.json")["results"][0])
    rec["uin_dat_amf"] = "2024-03-20T06:00:00+00:00"
    rec["informationdeposee_inf_dat_emt"] = "2024-03-20T08:30:00+02:00"      # 06:30 UTC, later
    docs, _ = infofin.rows_for([rec])
    assert docs[0]["published_at"] == dt.datetime(2024, 3, 20, 6, 30, tzinfo=UTC)


def test_infofin_placeholder_year_and_missing_amf_clock():
    rec = dict(load("infofin", "records-2024-03-20.json")["results"][0])
    rec["uin_dat_mar"] = "9998-12-31T22:00:00+00:00"                  # real placeholder seen live
    docs, _ = infofin.rows_for([rec])
    assert docs[0]["published_at"].year == 2024
    rec["uin_dat_amf"] = None                                          # 16% of live rows
    rec["uin_dat_mar"] = "2024-03-20T07:00:00+00:00"
    rec["informationdeposee_inf_dat_emt"] = "2024-03-19T19:18:00+00:00"
    docs, _ = infofin.rows_for([rec])
    assert docs[0]["published_at"] == dt.datetime(2024, 3, 20, 7, 0, tzinfo=UTC)


def test_infofin_empty_or_changed_response_raises():
    with pytest.raises(ValueError):
        infofin.parse({"total_count": 5, "results": []})
    with pytest.raises(ValueError):
        infofin.parse({"error_code": "x"})
    with pytest.raises(ValueError):
        infofin._ts("2024-03-20T06:00:00")           # no offset: refuse to guess


def test_infofin_history_splits_a_window_above_the_paging_cap(monkeypatch):
    monkeypatch.setattr(infofin, "WINDOW_MAX", 50)
    page = load("infofin", "records-2024-03-20.json")

    def fetch(url):
        both = "2024-03-20" in url and "2024-03-22" in url        # the two-day window
        total = 100 if both else 30
        return {"total_count": total, "results": page["results"][:1] if "limit=1&" in url else page["results"]}
    got = infofin.fetch_range(dt.date(2024, 3, 20), dt.date(2024, 3, 21), fetch=fetch)
    assert len(got) == 60                       # split into two one-day windows of 30


# ---- key-gated ------------------------------------------------------------------

def test_edinet_keyless_refusal_raises_and_job_skips():
    with pytest.raises(PermissionError):
        edinet.parse(load("edinet", "keyless-401.json"))
    st, info = edinet.job_edinet(dt.date(2026, 11, 2), set())
    assert st == "skipped" and "key" in info["reason"]
    assert edinet.history(dt.date(2026, 11, 2), dt.date(2026, 11, 2))["skipped"]


SPEC_SAMPLE_EDINET = {
    "metadata": {"title": "x", "parameter": {"date": "2026-11-02", "type": "2"}, "resultset": {"count": 1},
                 "processDateTime": "2026-11-02 18:00", "status": "200", "message": "OK"},
    "results": [{"seqNumber": 1, "docID": "S100TEST", "edinetCode": "E00001", "secCode": "12340", "JCN": "1",
                 "filerName": "Test KK", "docTypeCode": "120", "docDescription": "Securities Report",
                 "submitDateTime": "2026-11-02 09:00", "periodEnd": "2026-03-31"}],
}


def test_edinet_spec_sample_time_is_jst_converted_to_utc():
    rows = edinet.parse(SPEC_SAMPLE_EDINET)
    docs, _ = edinet.rows_for(rows, dt.date(2026, 11, 2))
    assert docs[0]["published_at"] == dt.datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    bad = json.loads(json.dumps(SPEC_SAMPLE_EDINET))
    bad["metadata"]["resultset"]["count"] = 3
    with pytest.raises(ValueError):
        edinet.parse(bad)


def test_edinet_with_a_key_uses_the_fetch_and_stores(monkeypatch):
    monkeypatch.setattr(settings, "keys", lambda: {"edinet": "K"})
    st, info = edinet.job_edinet(dt.date(2026, 11, 2), set(), fetch=lambda url: SPEC_SAMPLE_EDINET, index=spine.Index([]))
    assert st == "ok" and info["new"] == 1


def test_dart_keyless_status_raises_and_job_skips():
    with pytest.raises(PermissionError):
        dart.parse(load("dart", "status-010.json"))
    assert dart.job_dart(dt.date(2026, 11, 2), set())[0] == "skipped"


SPEC_SAMPLE_DART = {"status": "000", "message": "ok", "page_no": 1, "page_count": 100, "total_count": 1, "total_page": 1,
                    "list": [{"corp_code": "00126380", "corp_name": "Test Co", "stock_code": "005930", "corp_cls": "Y",
                              "report_nm": "사업보고서 (2025.12)", "rcept_no": "20260310000001",
                              "flr_nm": "Test Co", "rcept_dt": "20260310", "rm": ""}]}


def test_dart_spec_sample_end_of_day_seoul_and_annual_report_type():
    rows, pages = dart.parse(SPEC_SAMPLE_DART)
    assert pages == 1
    docs, ms = dart.rows_for(rows)
    assert docs[0]["published_at"] == dt.datetime(2026, 3, 10, 14, 59, 59, tzinfo=UTC)
    assert ms[0]["event_type"] == "annual_report"
    assert dart.parse({"status": "013", "message": "no data"}) == ([], 0)
    with pytest.raises(ValueError):
        dart.parse({"status": "000", "message": "ok"})


def test_dart_history_with_key(monkeypatch):
    monkeypatch.setattr(settings, "keys", lambda: {"dart": "K"})
    res = dart.history(dt.date(2026, 3, 10), dt.date(2026, 3, 10), fetch=lambda u: SPEC_SAMPLE_DART, index=spine.Index([]))
    assert res["new"] == 1 and res["seen"] == 1


def test_companies_house_keyless_refusal_and_skip():
    with pytest.raises(PermissionError):
        companies_house.check(load("companies_house", "keyless-401.json"))
    assert companies_house.job_companies_house(dt.date(2026, 11, 2), set())[0] == "skipped"
    with pytest.raises(NotImplementedError):
        companies_house.history(dt.date(2020, 1, 1), dt.date(2020, 2, 1))


SPEC_SAMPLE_CH_EVENT = {"resource_kind": "filing-history", "resource_uri": "/company/00000006/filing-history/MzAx",
                        "resource_id": "MzAx",
                        "data": {"category": "accounts", "date": "2026-11-02", "description": "accounts-with-accounts-type-full",
                                 "transaction_id": "MzAx", "type": "AA"},
                        "event": {"timepoint": 5, "published_at": "2026-11-02T10:11:12", "type": "changed"}}


def test_companies_house_spec_sample_stream_and_history_times():
    docs, ms = companies_house.rows_from_stream([SPEC_SAMPLE_CH_EVENT])
    assert docs[0]["published_at"] == dt.datetime(2026, 11, 2, 10, 11, 12, tzinfo=UTC)
    page = {"items": [SPEC_SAMPLE_CH_EVENT["data"]], "total_count": 1}
    docs2, _ = companies_house.rows_from_history("00000006", page)
    assert docs2[0]["published_at"] == dt.datetime(2026, 11, 2, 23, 59, 59, tzinfo=UTC)      # London is UTC in November
    with pytest.raises(ValueError):
        companies_house.rows_from_history("00000006", {"total_count": 0})


def test_companies_house_stream_refusing_a_rest_key_is_a_skip_not_a_failure(monkeypatch):
    from kaiju.textsources import companies_house as ch
    monkeypatch.setattr(ch, "key", lambda: "rest-key")
    def refuse(*a, **k):
        raise OSError("HTTP Error 401: Unauthorized")
    monkeypatch.setattr(ch, "read_stream", refuse)
    st, info = ch.job_companies_house(__import__("datetime").date(2026, 11, 4), set())
    assert st == "skipped" and "STREAMING key" in info["reason"]
