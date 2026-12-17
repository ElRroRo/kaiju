"""The coverage table comes from the documents and says what is missing. Pure ASCII."""
import datetime as dt
import json
import os

import pytest

from kaiju import answer, coverage as cv, settings, textstore


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "load", lambda: {})

    def add(source, days, ents=()):
        textstore.append("documents", [{"doc_id": "%s-%s" % (source, d), "source": source, "kind": "k", "url": "u", "title": "t", "published_at": dt.datetime(*map(int, d.split("-")), 15, tzinfo=dt.timezone.utc),
                                        "entity_ids": list(ents), "language": "en", "chars": 1, "content_hash": d, "raw_kept": False, "meta": "{}"} for d in days])
    add("doj_press", ["2009-01-05", "2009-02-05", "2009-05-05"])
    add("fdic_failures", ["2009-01-05", "2009-09-05"])
    add("legislation_uk", ["2009-01-05"])
    return add


def test_the_table_lists_us_sources_with_their_gaps(store):
    rows = {r["source"]: r for r in cv.build()}
    assert set(rows) == {"doj_press", "fdic_failures"}                          # foreign text is outside the alpha
    assert rows["doj_press"]["gaps"] == ["2009-03 to 2009-04"] and rows["doj_press"]["first"] == "2009-01-05"
    assert rows["fdic_failures"]["gaps"] == []                                  # a source that speaks rarely has no gaps
    assert rows["doj_press"]["checked"] and rows["fdic_failures"]["checked"] is None


def test_a_gap_is_said_for_its_date_only(store):
    names = lambda d: [n for n, _w in cv.gaps_on(dt.date.fromisoformat(d))]
    assert names("2009-03-10") == ["Justice Department releases"] and names("2009-02-10") == []
    assert names("2008-12-01") == ["Justice Department releases"]                # before its first day
    assert "stored from" in cv.gaps_on("2008-12-01")[0][1]


def test_the_table_is_remembered_and_refreshed(store):
    one = cv.table()
    assert cv.table() == one and json.load(open(os.path.join(os.path.dirname(textstore.root()), cv.PATH)))["rows"] == one
    store("doj_press", ["2009-03-05"])
    assert {r["source"]: r for r in cv.table()}["doj_press"]["gaps"] == ["2009-04"]


def test_dates_outside_all_coverage_are_refused(monkeypatch):
    assert "starts on 2001" in cv.refuse("1999-05-05") and "not happened" in cv.refuse(dt.date(2030, 1, 1), today=dt.date(2026, 11, 25))
    assert cv.refuse("2017-05-11") is None
    with pytest.raises(answer.NotCovered):
        answer.cached("1999-05-05")
