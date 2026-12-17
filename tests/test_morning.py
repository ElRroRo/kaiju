"""The morning list: which day it is about, what it stores, and that a failed list never hides a capture. Pure ASCII."""
import datetime as dt
import json

import pytest

from kaiju import answer, dayreader, morning

U = dt.timezone.utc


@pytest.fixture(autouse=True)
def _no_reader(monkeypatch):
    monkeypatch.setattr(dayreader, "cached", lambda day: {"stories": [], "releases": []})


def test_the_last_complete_trading_day():
    at = lambda *a: morning.last_complete_day(dt.datetime(*a, tzinfo=U))
    assert at(2026, 11, 24, 16, 30) == dt.date(2026, 11, 23)            # 11:30 New York on Tuesday: Monday
    assert at(2026, 11, 23, 16, 30) == dt.date(2026, 11, 20)            # Monday noon: Friday
    assert at(2026, 11, 25, 4, 0) == dt.date(2026, 11, 24)              # 23:00 New York: that evening is in
    assert at(2026, 11, 27, 16, 30) == dt.date(2026, 11, 25)            # the day after Thanksgiving


def test_a_morning_is_stored_with_the_nights_problems(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    a = {"day": "2019-06-14", "as_of": "x", "significant": True, "not_covered": ["doj_topic"], "moves": {"day": "2019-06-14", "significant": 3},
         "stories": [{"subject": ["silicon valley bank", "deposits"], "members": [{"what": "burst"}]}]}
    monkeypatch.setattr(answer, "cached", lambda day, top: a)
    path, line = morning.build("2019-06-14", problems=["doj: timeout"])
    d = json.load(open(path))
    assert d["problems"] == ["doj: timeout"] and d["answer"]["stories"][0]["subject"][0] == "silicon valley bank"
    assert "silicon valley bank" in line and "3 market series" in line and "doj_topic" in line and "1 problems" in line
    assert morning.stored() == [("2019-06-14", ["doj: timeout"])]
    a["significant"], a["stories"] = False, []
    assert "nothing unusual" in morning.build("2019-06-17")[1]
    assert [d for d, _ in morning.stored()] == ["2019-06-17", "2019-06-14"]


def test_zero_looked_at_markets_does_not_claim_zero_moved(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    a = {"day": "2019-06-14", "as_of": "x", "significant": False, "not_covered": [],
         "moves": {"day": "2019-06-14", "looked_at": 0, "note": "too little market history by 2019-06-14 to judge daily moves"},
         "stories": []}
    monkeypatch.setattr(answer, "cached", lambda day, top: a)
    _, line = morning.build("2019-06-14")
    assert "0 market series moved" not in line
    assert "no market series checked" in line


def test_new_wording_that_stands_out_leads_and_a_failed_reader_is_a_problem(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    a = {"day": "2019-06-14", "as_of": "x", "significant": False, "not_covered": [], "moves": {}, "stories": []}
    monkeypatch.setattr(answer, "cached", lambda day, top: a)
    monkeypatch.setattr(dayreader, "cached", lambda day: {"stories": [{"significant": True, "phrases": ["tax cuts", "x"]}], "releases": []})
    assert "tax cuts" in morning.build("2019-06-14")[1]

    def broken(day):
        raise RuntimeError("no text")
    monkeypatch.setattr(dayreader, "cached", broken)
    path, line = morning.build("2019-06-14")
    assert "1 problems" in line and json.load(open(path))["reader"] is None
