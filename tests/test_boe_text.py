"""Bank of England speeches and MPC releases (cb-text). Fixtures are real API/RSS responses saved 2026-11-04:
speeches 2008-09 (5 results), MPC releases 2008-08..2008-12 (8 results) and the speeches RSS feed.

Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import textstore
from kaiju.textsources import boe

FX = pathlib.Path(__file__).parent / "fixtures" / "boe_text"
SPEECHES = json.loads((FX / "speeches_2008-09.json").read_text())
MPC = json.loads((FX / "mpc_2008-08_12.json").read_text())
RSS = (FX / "rss_speeches.xml").read_text()


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def fake_post(url, form):
    return SPEECHES if url == boe.NEWS_API else MPC


def test_speech_cards_parse_with_date_title_and_speaker():
    items = boe.parse_results(SPEECHES["Results"])
    assert len(items) == 5
    k = next(i for i in items if "Global Influences" in i["title"])
    assert k["date"] == dt.date(2008, 9, 25) and k["url"] == "/speech/2008/global-influences-on-uk-interest-rates"
    assert boe.speaker_of(k) == "Kate Barker"


def test_mpc_cards_are_classified_decision_and_minutes():
    items = boe.parse_results(MPC["Results"])
    assert len(items) == 8
    kinds = {boe.classify(i["url"], i["title"])[0] for i in items}
    assert kinds == {"mpc_minutes", "mpc_decision"}


def test_published_at_is_end_of_day_london_in_utc():
    docs, _ = boe.rows_for(boe.parse_results(SPEECHES["Results"]))
    d = next(x for x in docs if x["meta"]["date"] == "2008-09-25")
    assert d["published_at"] == dt.datetime(2008, 9, 25, 22, 59, 59, tzinfo=dt.timezone.utc)     # BST = UTC+1
    docs, _ = boe.rows_for(boe.parse_results(MPC["Results"]))
    n = next(x for x in docs if x["meta"]["date"] == "2008-11-06")
    assert n["published_at"] == dt.datetime(2008, 11, 6, 23, 59, 59, tzinfo=dt.timezone.utc)     # GMT


def test_history_stores_summary_and_link_only_and_dedupes_known():
    res = boe.history(dt.date(2008, 9, 1), dt.date(2008, 12, 1), post=fake_post)
    assert res["new"] == 13 and res["by_kind"] == {"speech": 5, "mpc_minutes": 4, "mpc_decision": 4}
    con = textstore.view()
    assert con.execute("SELECT count(*) FROM docs WHERE source='boe_text' AND raw_kept").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM mentions WHERE event_type='policy_rate_decision'").fetchone()[0] == 8
    assert con.execute("SELECT count(*) FROM mentions WHERE event_type='central_bank_speech'").fetchone()[0] == 5
    res2 = boe.history(dt.date(2008, 9, 1), dt.date(2008, 12, 1), post=fake_post,
                       known={boe.doc_id("/speech/2008/all-along-the-watchtower")})
    assert res2["new"] == 12


def test_empty_or_changed_listing_raises():
    with pytest.raises(ValueError):
        boe.parse_results('<div class="release-result"><p id="resultCount">5 results</p></div>')
    with pytest.raises(ValueError):
        boe.parse_results("<html>Access denied</html>")
    assert boe.parse_results('<div class="release-result"><p id="resultCount">0 results</p></div>') == []


def test_rss_gives_exact_times_including_the_z_suffix():
    items = boe.parse_rss(RSS)
    assert len(items) >= 10
    first = items[0]
    assert first["published_at"] == dt.datetime(2026, 11, 4, 11, 35, tzinfo=dt.timezone.utc)   # "Wed, 04 Nov 2026 11:35:00 Z"
    second = items[1]
    assert second["published_at"] == dt.datetime(2026, 10, 23, 9, 0, tzinfo=dt.timezone.utc)    # "10:00:00 +0100"
    with pytest.raises(ValueError):
        boe.parse_rss("<rss><channel></channel></rss>")


def test_daily_job_uses_rss_time_and_the_mpc_listing():
    status, info = boe.job_boe_text(dt.date(2026, 11, 4), set(), fetch=lambda u: RSS, post=fake_post)
    assert status == "ok" and info["new"] > 0
    con = textstore.view()
    t = con.execute("SELECT published_at FROM docs WHERE doc_id LIKE 'boe:speech_2026_november_ben-martin%'").fetchone()
    assert t[0] == dt.datetime(2026, 11, 4, 11, 35, tzinfo=dt.timezone.utc)


def test_decision_detection_separates_rate_decisions_from_speeches_posted_as_news():
    # real titles and paths from the 2001 and 2005 MPC-topic listings
    assert boe.classify("/news/2005/august/mpc-august-2005", "Bank of England Reduces Interest Rates by 0.25 Percentage Points")[0] == "mpc_decision"
    assert boe.classify("/news/2001/november/mpc-november-2001", "Bank of England reduces interest rates by 0.50% to 4.0%")[0] == "mpc_decision"
    assert boe.classify("/news/2005/september/mpc-dates-for-2006", "Monetary Policy Committee Dates for 2006")[0] == "mpc_other"
    assert boe.classify("/news/2005/september/monetary-policy-challenges-facing-a-new-mpc-membe",
                        "Monetary Policy Challenges Facing a New MPC Member - speech by David Walton")[0] == "mpc_other"
