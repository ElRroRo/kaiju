"""USGS significant earthquakes (batch us-events). Fixture: real FDSN GeoJSON features: the 2011-03-11 Tohoku
sequence (3), two 2020 PAGER-yellow quakes below M6 (2) and the 2001-06-23 Peru quakes (2).
Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import textstore
from kaiju.textsources import usgs_quakes as uq

FIX = json.loads((pathlib.Path(__file__).parent / "fixtures" / "usgs_quakes" / "events_trim.json").read_text())
FEATS = FIX["features"]


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_published_at_is_24_hours_after_the_origin_time_never_before():
    docs, _ = uq.rows_for(FEATS)
    tohoku = [d for d in docs if d["doc_id"] == "usgs:official20110311054624120_30"][0]
    assert tohoku["meta"]["origin_time"].startswith("2011-03-11T05:46:24")
    assert tohoku["published_at"] == dt.datetime(2011, 3, 12, 5, 46, 24, 120000, tzinfo=dt.timezone.utc)
    for d in docs:
        assert d["published_at"] - dt.datetime.fromisoformat(d["meta"]["origin_time"]) == dt.timedelta(hours=24)


def test_rows_keep_title_place_coordinates_and_alert():
    docs, ments = uq.rows_for(FEATS)
    assert len(docs) == len(ments) == 7
    t = docs[0]
    assert t["title"] == "M 9.1 - 2011 Great Tohoku Earthquake, Japan" and t["meta"]["region"] == "Japan"
    assert t["meta"]["lat"] is not None and t["url"].startswith("https://earthquake.usgs.gov/")
    yellow = [d for d in docs if d["meta"]["alert"] == "yellow"]
    assert len(yellow) == 2 and all(d["meta"]["mag"] < 6 for d in yellow)
    assert {m["event_type"] for m in ments} == {"earthquake"} and ments[0]["happened_on"] == "2011-03-11"


def test_ingest_and_rewind():
    uq.ingest(FEATS)
    assert textstore.summary("2011-03-12T05:46:00Z")["docs"] == 2          # only the 2001 Peru quakes so far
    assert textstore.summary("2011-03-12T07:00:00Z")["docs"] == 5


def test_changed_payload_and_missing_origin_time_raise():
    for bad in ({"error": "x"}, {"type": "FeatureCollection"}, []):
        with pytest.raises(ValueError):
            uq.check_payload(bad)
    f = json.loads(json.dumps(FEATS[0]))
    f["properties"]["time"] = None
    with pytest.raises(ValueError):
        uq.rows_for([f])


def test_fetch_window_runs_four_queries_and_dedups():
    urls = []

    def fetch(url):
        urls.append(url)
        return {"type": "FeatureCollection", "features": FEATS[:3] if "minmagnitude=6" in url else FEATS[:2]}
    got = uq.fetch_window(dt.date(2011, 3, 1), dt.date(2011, 3, 31), fetch=fetch)
    assert len(urls) == 4 and len(got) == 3
    assert "endtime=2011-04-01" in urls[0] and "eventtype=earthquake" in urls[0]
    with pytest.raises(ValueError):
        uq.fetch_window(dt.date(2011, 3, 1), dt.date(2011, 3, 31),
                        fetch=lambda u: {"type": "FeatureCollection", "features": [{"id": str(i)} for i in range(uq.MAX_EVENTS)]})


def test_history_skips_known_and_job_waits_for_the_lag():
    fetch = lambda u: {"type": "FeatureCollection", "features": FEATS}
    res = uq.history(dt.date(2011, 3, 1), dt.date(2011, 3, 31), fetch=fetch)
    assert res["new"] == 7 and res["errors"] == []
    known = {"usgs:" + f["id"] for f in FEATS}
    assert uq.history(dt.date(2011, 3, 1), dt.date(2011, 3, 31), known=known, fetch=fetch)["new"] == 0
    # an event whose publication would still lie in the future is not stored yet
    early = uq.history(dt.date(2011, 3, 1), dt.date(2011, 3, 31), fetch=fetch,
                       visible_by=dt.datetime(2011, 3, 11, 12, 0, tzinfo=dt.timezone.utc))
    assert early["new"] == 2          # the 2001 events only; 2011 and 2020 are not public yet
