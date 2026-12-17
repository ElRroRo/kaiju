"""Wikipedia current-events day pages (batch us-events). Fixtures: the real MediaWiki API answers for the revision
live 48 hours after the end of 2008-09-15 (flat list) and 2020-03-16 (categories, nested bullets).
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import textstore
from kaiju.textsources import wikipedia_events as wp

FX = pathlib.Path(__file__).parent / "fixtures" / "wikipedia_events"
P2008 = json.loads((FX / "day_2008-09-15.json").read_text())
P2020 = json.loads((FX / "day_2020-03-16.json").read_text())
D2008, D2020 = dt.date(2008, 9, 15), dt.date(2020, 3, 16)


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_items_are_dated_at_48_hours_after_the_end_of_the_utc_day():
    assert wp.cut_time(D2020) == dt.datetime(2020, 3, 18, 23, 59, 59, tzinfo=dt.timezone.utc)
    docs, _ = wp.rows_for(D2020, wp.parse_response(P2020))
    assert {d["published_at"] for d in docs} == {wp.cut_time(D2020)}
    assert wp.parse_response(P2020)[2] <= "2020-03-18T23:59:59Z"          # the revision read is not later than the cut


def test_flat_page_2008_gives_one_item_per_bullet():
    page = wp.parse_response(P2008)
    items = wp.parse_items(page[3])
    assert len(items) == 14 and all(i["category"] is None for i in items)
    hp = [i for i in items if "Hewlett-Packard" in i["text"]][0]
    assert hp["text"].startswith("Hewlett-Packard announces plans to cut 24,600 jobs.") and hp["sources"] == ["Reuters"]
    assert "[[" not in hp["text"] and "http" not in hp["text"]
    assert hp["link"] == "Hewlett-Packard"


def test_categorised_page_2020_keeps_category_and_topic_trail_and_skips_header_bullets():
    items = wp.parse_items(wp.parse_response(P2020)[3])
    cats = {i["category"] for i in items}
    assert {"Business and economy", "Sports", "Law and crime"} <= cats
    dow = [i for i in items if "closes 2,997 points" in i["text"]][0]
    assert dow["category"] == "Business and economy" and "2020 stock market crash" in " ".join(dow["topics"])
    assert not any(i["text"].startswith("Economic impact of the") for i in items)       # a header bullet, not an item


def test_rows_and_event_types():
    docs, ments = wp.rows_for(D2020, wp.parse_response(P2020))
    assert len(docs) == len(ments) and len({d["doc_id"] for d in docs}) == len(docs)
    assert all(d["url"].startswith("https://en.wikipedia.org/w/index.php?title=Portal%3ACurrent_events") or "oldid=" in d["url"] for d in docs)
    assert "news_business_and_economy" in {m["event_type"] for m in ments}
    docs8, ments8 = wp.rows_for(D2008, wp.parse_response(P2008))
    assert {m["event_type"] for m in ments8} == {"news_item"} and docs8[0]["raw_kept"] is False


def test_missing_page_and_changed_answers():
    assert wp.parse_response({"query": {"pages": [{"title": "x", "missing": True}]}}) is None
    assert wp.parse_response({"query": {"pages": [{"title": "x", "revisions": []}]}}) is None
    with pytest.raises(ValueError):
        wp.parse_response({"error": "x"})
    with pytest.raises(ValueError):
        wp.parse_items("*[[a]]\n*[[b]]\n" + "*x\n")


def test_ingest_and_rewind():
    wp.ingest(D2020, wp.parse_response(P2020))
    con = textstore.view()
    n = con.execute("SELECT count(*) FROM docs WHERE source='wikipedia_events'").fetchone()[0]
    assert n >= 30
    assert textstore.summary("2020-03-18T23:59:00Z")["docs"] == 0
    assert textstore.summary("2020-03-19T00:00:30Z")["docs"] == n


def test_history_counts_days_without_a_page_skips_known_and_stops_before_the_lag_is_over():
    def fetch(url):
        return P2008 if "2008+September+15" in url or "2008%20September%2015" in url else {
            "query": {"pages": [{"title": "x", "missing": True}]}}
    res = wp.history(D2008, D2008 + dt.timedelta(days=1), fetch=fetch)
    assert res["pages"] == 1 and res["no_page"] == 1 and res["new"] == 14 and res["errors"] == []
    known = {d["doc_id"] for d in wp.rows_for(D2008, wp.parse_response(P2008))[0]}
    assert wp.history(D2008, D2008, known=known, fetch=fetch)["new"] == 0
    assert wp.history(dt.date(2001, 6, 1), dt.date(2001, 6, 3), fetch=lambda u: 1 / 0)["no_page"] == 0     # before 2002: no request
    today = dt.datetime.now(dt.timezone.utc).date()
    assert wp.history(today, today, fetch=lambda u: 1 / 0) == {"new": 0, "pages": 0, "no_page": 0, "errors": []}
