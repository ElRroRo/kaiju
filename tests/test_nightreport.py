"""The night report: what counts as an outage, what does not, and the clean-night streak. Pure ASCII."""
import datetime as dt
import json
import os

import pytest

from kaiju import autobackup, nightreport as nr, remote, textstore, transient

NOW = dt.datetime(2026, 11, 25, 17, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
def world(tmp_path, monkeypatch):
    (tmp_path / "text").mkdir()
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(textstore, "root", lambda: str(tmp_path / "text"))
    monkeypatch.setattr(autobackup, "problem", lambda now=None: None)
    # the report's own logic, wherever it runs: the Colab route is off on Windows by design (kaiju.jobs._colab_route)
    from kaiju import jobs
    monkeypatch.setattr(jobs, "wanted", lambda name: True)
    json.dump({"run": {"finished": NOW.isoformat(), "status": "ok"}, "sources": {}}, open(remote.state_path(), "w"))
    json.dump({}, open(transient.state_path("snapshot_state.json"), "w"))
    json.dump({}, open(tmp_path / "text" / "capture_state.json", "w"))
    return tmp_path


def put(path, **kw):
    d = json.load(open(path))
    d.update(kw)
    json.dump(d, open(path, "w"))


def failing(error, n=1):
    return {"consecutive_failures": n, "last_error": error, "last_failure_day": "2026-11-25"}


def test_a_night_with_only_a_named_outage_is_clean(world):
    put(transient.state_path("snapshot_state.json"), x=failing("HTTP 503 for https://x", 18))
    r = nr.collect(now=NOW)
    assert r["clean"] and [e["name"] for e in r["outages"]] == ["x"] and r["outages"][0]["nights"] == 18
    assert "outage at the source for 18 nights" in nr.lines(r)[0]


def test_what_is_not_an_outage_needs_a_look(world):
    put(transient.state_path("snapshot_state.json"), y=failing("KeyError: 'series'"))
    r = nr.collect(now=NOW)
    assert not r["clean"] and r["look"][0]["name"] == "y"


def test_a_capture_problem_without_state_is_counted(world):
    assert not nr.collect(["skeleton: boom"], now=NOW)["clean"]
    assert nr.collect(["doj: HTTP 502 for u"], now=NOW)["clean"]


def test_missing_runs_and_backups_are_not_clean(world, monkeypatch):
    os.remove(transient.state_path("snapshot_state.json"))
    assert any(e["run"] == "snapshot" for e in nr.collect(now=NOW)["look"])
    json.dump({}, open(transient.state_path("snapshot_state.json"), "w"))
    assert nr.collect(now=NOW)["clean"]
    old = (NOW - dt.timedelta(hours=40)).isoformat()
    json.dump({"run": {"finished": old, "status": "ok"}}, open(remote.state_path(), "w"))
    assert any(e["run"] == "remote" for e in nr.collect(now=NOW)["look"])
    monkeypatch.setattr(autobackup, "problem", lambda now=None: "backup: none made yet")
    assert any(e["run"] == "backup" for e in nr.collect(now=NOW)["look"])


def test_what_needs_the_owner_needs_a_look(world):
    st = json.load(open(remote.state_path()))
    st["sources"]["gfw"] = {"owner_action": "sign in again", "consecutive_failures": 3}
    st["sources"]["kalshi"] = {"consecutive_failures": 2, "error": "HTTP 500"}
    json.dump(st, open(remote.state_path(), "w"))
    r = nr.collect(now=NOW)
    assert [e["name"] for e in r["look"]] == ["gfw"] and [e["name"] for e in r["outages"]] == ["kalshi"]


@pytest.mark.parametrize("err,out", [("HTTP 503 for https://api", True), ("The read operation timed out", True), ("HTTP Error 429", True),
                                     ("getaddrinfo failed", True), ("returned no series", False), ("ValueError: bad", False), ("", False)])
def test_outages_are_network_or_http(err, out):
    assert nr.is_outage(err) is out


def test_only_an_old_outage_is_known():
    assert nr.known_outage("HTTP 503", 18) and not nr.known_outage("HTTP 503", 3) and not nr.known_outage("KeyError", 18)


def test_the_streak_counts_back_from_the_newest_night():
    clean, bad = {"clean": True}, {"clean": False}
    assert nr.streak([("d3", clean), ("d2", clean), ("d1", bad), ("d0", clean)]) == 2
    assert nr.streak([("d1", None)]) == 0 and nr.streak([]) == 0


