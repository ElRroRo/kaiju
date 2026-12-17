"""DOJ press releases (batch us-text). Fixture: real justice.gov API results (2020-03-16, 2009-01-05,
2011-08-08 and one release with an empty date), bodies trimmed. Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import backfill, spine, textstore
from kaiju.textsources import doj

FIX = json.loads((pathlib.Path(__file__).parent / "fixtures" / "doj" / "press_releases_trim.json").read_text())["results"]


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_published_at_is_the_end_of_the_release_date_in_new_york():
    r = next(x for x in FIX if x["date"] == str(doj.epoch_for(dt.date(2020, 3, 16))))
    assert doj.published_at(r) == dt.datetime(2020, 3, 17, 3, 59, 59, tzinfo=dt.timezone.utc)      # EDT, UTC-4
    r = next(x for x in FIX if x["date"] == str(doj.epoch_for(dt.date(2009, 1, 5))))
    assert doj.published_at(r) == dt.datetime(2009, 1, 6, 4, 59, 59, tzinfo=dt.timezone.utc)       # EST, UTC-5


def test_empty_date_falls_back_to_the_created_instant():
    r = next(x for x in FIX if not x["date"])
    when = doj.published_at(r)
    assert when.tzinfo is not None and when.year in (2014, 2015)


def test_epoch_for_matches_what_the_api_returns():
    assert doj.epoch_for(dt.date(2009, 1, 5)) == 1231156800


def test_rows_keep_title_teaser_and_link_but_not_the_body():
    ix = spine.Index(spine.institution_rows())
    docs, ments = doj.rows_for(FIX, index=ix)
    assert len(docs) == len(ments) == len(FIX)
    d = docs[0]
    assert d["doc_id"].startswith("doj:") and d["url"].startswith("https://www.justice.gov/") and d["raw_kept"] is False
    assert "inst:doj" in d["entity_ids"] and "inst:doj-usao" in d["entity_ids"] and any(x["meta"]["teaser"] for x in docs)
    assert d["meta"].get("usao_districts") == ["Kentucky, Eastern"]
    assert "body" not in d and "body" not in d["meta"]


def test_teaser_mojibake_is_repaired():
    assert doj.clean("Judge Bell\x92s long record \x96 and more") == "Judge Bell\u2019s long record \u2013 and more"
    r = next(x for x in FIX if x["uuid"] == "507fae43-85e6-45f6-aed3-94da8447f676")
    docs, _ = doj.rows_for([r])
    assert "\x92" not in docs[0]["meta"]["teaser"] and "Bell\u2019s" in docs[0]["meta"]["teaser"]


def test_event_types_from_titles():
    assert doj.event_type("Arizona Man Sentenced to 27 Years in Prison") == "criminal_sentencing"
    assert doj.event_type("Bank Agrees to Pay $5 Million to Resolve False Claims Act Allegations") == "civil_settlement"
    assert doj.event_type("Company Pleads Guilty to Price-Fixing") == "antitrust_action"
    assert doj.event_type("Attorney General Statement on the Death of a Former Attorney General") == "doj_press_release"


def test_ingest_and_rewind():
    docs, _ = doj.rows_for(FIX)
    doj.ingest(FIX)
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='doj_press'").fetchone()[0] == len(FIX)
    assert textstore.summary("2020-03-17T03:00:00Z")["docs"] < len(FIX)          # before the end of 2020-03-16 ET
    assert textstore.summary("2020-03-17T04:00:00Z")["docs"] >= 14


def test_fetch_day_pages_until_the_count_is_met_and_checks_it():
    pages = {0: {"metadata": {"resultset": {"count": "3"}}, "results": [{"uuid": "a"}, {"uuid": "b"}]},
             1: {"metadata": {"resultset": {"count": "3"}}, "results": [{"uuid": "c"}]}}
    calls = []

    def fetch(url):
        calls.append(url)
        return pages[int(url.split("page=")[1].split("&")[0])]
    assert [r["uuid"] for r in doj.fetch_day(dt.date(2020, 3, 16), fetch=fetch)] == ["a", "b", "c"]
    assert len(calls) == 2 and "parameters[date]=%d" % doj.epoch_for(dt.date(2020, 3, 16)) in calls[0]
    short = {0: {"metadata": {"resultset": {"count": "5"}}, "results": [{"uuid": "a"}]},
             1: {"metadata": {"resultset": {"count": "5"}}, "results": []}}
    with pytest.raises(ValueError):
        doj.fetch_day(dt.date(2020, 3, 16), fetch=lambda url: short[int(url.split("page=")[1].split("&")[0])])


def test_a_day_with_no_releases_is_empty_but_a_changed_payload_raises():
    empty = {"metadata": {"resultset": {"count": 0}}, "results": []}
    assert doj.fetch_day(dt.date(2012, 12, 25), fetch=lambda u: empty) == []
    with pytest.raises(ValueError):
        doj.fetch_day(dt.date(2012, 12, 25), fetch=lambda u: {"error": "maintenance"})


def test_backfill_runner_reports_before_source_dry_run_and_skips_known():
    assert backfill.day_doj_press(dt.date(2008, 9, 15), set(), {})[0] == "before_source"
    assert backfill.day_doj_press(dt.date(2020, 3, 16), set(), {}, dry_run=True) == ("dry_run", {"would_fetch": 1})
    day = dt.date(2020, 3, 16)
    rows = [r for r in FIX if r["date"] == str(doj.epoch_for(day))]
    payload = {"metadata": {"resultset": {"count": str(len(rows))}}, "results": rows}
    status, info = backfill.day_doj_press(day, {"doj:" + rows[0]["uuid"]}, {}, fetch=lambda u: payload)
    assert status == "ok" and info["new"] == len(rows) - 1


def test_a_wholly_blank_record_is_counted_but_is_not_a_release():
    blank = {"uuid": "", "title": "", "date": "", "created": "", "component": ""}
    real = {"uuid": "u", "title": "t", "date": "1749096000"}
    got = doj.fetch_day(dt.date(2025, 6, 5), fetch=lambda url: {"results": [real, blank], "metadata": {"resultset": {"count": 2}}})
    assert got == [real]
