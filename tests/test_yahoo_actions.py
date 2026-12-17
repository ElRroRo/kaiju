"""Yahoo dividends and splits as dated events, and "explain" showing them ( leftover).

Fixture `tests/fixtures/yahoo_actions/actions_trim.json` is real yfinance output (XLE, AAPL, ^GSPC), fetched
2026-11-05 and trimmed. Pure ASCII by project convention.
"""

import datetime as dt
import json
import pathlib

import pytest

from kaiju import eventbuild, explain, textstore
from kaiju.textsources import yahoo_actions as ya

FX = json.loads((pathlib.Path(__file__).parent / "fixtures" / "yahoo_actions" / "actions_trim.json").read_text())


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))


def test_dividends_become_ex_dividend_documents_published_at_the_end_of_the_ex_date():
    docs, mentions = ya.rows_for("XLE", FX["XLE"])
    assert len(docs) == len(FX["XLE"]) == 5 and all(m["event_type"] == "ex_dividend" for m in mentions)
    d = docs[0]
    ex = dt.date.fromisoformat(FX["XLE"][0]["date"][:10])
    assert d["meta"]["ex_date"] == ex.isoformat() and d["meta"]["ticker"] == "XLE"
    assert d["meta"]["series_code"] == "YF_XLE"
    # Late, never early: 23:59:59 New York on the ex-date, in UTC, so on the next UTC day at the earliest.
    assert d["published_at"].date() >= ex and d["published_at"].hour in (4, 5) and d["published_at"].date() > ex
    assert mentions[0]["happened_on"] == ex.isoformat()


def test_splits_carry_a_ratio_and_only_the_split_days_become_split_events():
    docs, mentions = ya.rows_for("AAPL", FX["AAPL"])
    splits = [d for d in docs if d["kind"] == "split"]
    assert [d["meta"]["ratio"] for d in splits] == ["2:1", "2:1", "2:1", "7:1", "4:1"]
    assert {m["event_type"] for m in mentions} == {"ex_dividend", "stock_split"}
    assert len(docs) == 7


def test_split_ratio_formats():
    assert ya._ratio(4.0) == "4:1" and ya._ratio(0.5) == "1:2" and ya._ratio(1.5) == "3:2"


def test_an_index_with_no_actions_gives_no_rows_but_a_bad_shape_raises():
    assert ya.rows_for("^GSPC", FX["^GSPC"]) == ([], [])
    with pytest.raises(ValueError):
        ya.rows_for("XLE", {"error": "rate limited"})
    with pytest.raises(ValueError):
        ya.rows_for("XLE", [{"when": "2020-01-01"}])


def test_history_skips_known_ids_and_reports_errors_and_an_all_empty_response():
    fetch = lambda t: FX.get(t, [])
    res = ya.history(dt.date(1980, 1, 1), dt.date(2026, 11, 1), fetch=fetch, tickers=["XLE", "AAPL", "^GSPC"])
    assert res["new"] == 12 and res["errors"] == []
    known = {r[0] for r in textstore.view().execute("SELECT doc_id FROM docs").fetchall()}
    again = ya.history(dt.date(1980, 1, 1), dt.date(2026, 11, 1), known=known, fetch=fetch, tickers=["XLE", "AAPL"])
    assert again["new"] == 0 and again["seen"] == 12

    def boom(t):
        raise RuntimeError("HTTP 429")
    assert "429" in ya.history(dt.date(2020, 1, 1), dt.date(2020, 2, 1), fetch=boom, tickers=["XLE"])["errors"][0]
    empty = ya.history(dt.date(2020, 1, 1), dt.date(2020, 2, 1), fetch=lambda t: [],
                       tickers=["A", "B", "C", "D", "E", "F"])
    assert "changed" in empty["errors"][0]


def test_history_leaves_an_action_whose_ex_date_has_not_ended_yet():
    recs = [{"date": "2026-11-05T00:00:00-05:00", "dividend": 0.4, "split": 0.0}]
    before = dt.datetime(2026, 11, 5, 12, 0, tzinfo=dt.timezone.utc)      # 07:00 New York, ex-date still running
    r = ya.history(dt.date(2026, 11, 1), dt.date(2026, 11, 5), fetch=lambda t: recs, tickers=["XLE"], visible_by=before)
    assert r["new"] == 0 and r["seen"] == 1
    after = dt.datetime(2026, 11, 6, 6, 0, tzinfo=dt.timezone.utc)
    r = ya.history(dt.date(2026, 11, 1), dt.date(2026, 11, 5), fetch=lambda t: recs, tickers=["XLE"], visible_by=after)
    assert r["new"] == 1


def test_job_reports_ok_and_runs_for_the_yahoo_switch():
    from kaiju import capture
    status, info = ya.job_yahoo_actions(dt.date(2026, 9, 25), set(), fetch=lambda t: FX.get(t, []), tickers=["XLE"])
    assert status == "ok" and info["new"] == 0       # the fixture's XLE rows are 2022-12..2023-12, outside the window
    assert capture.SOURCE_OF["yahoo_actions"] == "yahoo"


def test_explain_shows_the_ex_dividend_on_the_move_day_and_nothing_after_it():
    docs, mentions = ya.rows_for("XLE", FX["XLE"])
    ex = dt.date.fromisoformat(FX["XLE"][1]["date"][:10])
    ya.ingest("XLE", FX["XLE"])
    eventbuild.build()
    title = "Energy Select Sector SPDR, close (Yahoo, XLE)"
    r = explain.explain(title, ex, countries=["US"], window_days=5)
    acts = r["corporate_actions"]
    assert [a["ex_date"] for a in acts][-1] == ex.isoformat()
    on = [a for a in acts if a["on_move_day"]]
    assert len(on) == 1 and on[0]["action"] == "dividend" and on[0]["amount_per_share"] == FX["XLE"][1]["dividend"]
    # The previous day's move: the ex-date is still in the future, so nothing is shown.
    day_before = ex - dt.timedelta(days=1)
    assert all(a["ex_date"] <= day_before.isoformat() for a in
               explain.explain(title, day_before, window_days=5)["corporate_actions"])
    # A series that is not a Yahoo price, or another ticker, shows none.
    assert explain.explain("Industrial production index", ex)["corporate_actions"] == []
    assert explain.explain("Technology Select Sector SPDR, close (Yahoo, XLK)", ex)["corporate_actions"] == []
    # An ex-dividend is not offered as a "cause" among the ranked events for a price move.
    assert not any(e["event_type"] == "ex_dividend" for e in r["events"])


def test_explain_shows_a_split_for_a_stock_series():
    ya.ingest("AAPL", FX["AAPL"])
    r = explain.explain("Apple, close (Yahoo, AAPL)", dt.date(2020, 8, 31), window_days=3)
    s = [a for a in r["corporate_actions"] if a["action"] == "split"]
    assert len(s) == 1 and s[0]["split_ratio"] == "4:1" and s[0]["on_move_day"]
