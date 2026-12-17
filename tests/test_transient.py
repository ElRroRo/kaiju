"""Transient upstream faults: retried once, visible, failed only after N nights.

Runs against temporary data roots, never the real store. The fake adapters and
fake capture jobs prove the LOGIC of the accounting; they say nothing about
whether any real source works.

Pure ASCII by project convention.
"""

import datetime as dt
import json
import time

import pytest

from kaiju import adapters, capture, read, settings, snapshot, transient
from tests import _tmproot


@pytest.fixture
def root(tmp_path, monkeypatch):
    _tmproot.use(str(tmp_path))
    monkeypatch.setattr(snapshot, "load_keys", lambda: {})
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"contact": "test@example.org", "sources": {}}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None
    return tmp_path


def _fake(monkeypatch, name, fn):
    adapters.load_all()
    monkeypatch.setitem(adapters.ADAPTERS, name, fn)


def _good(ctx):
    yield adapters.Series("G1", {dt.date(2026, 1, 1): 1.0}, freq="M")


def _night(monkeypatch, mod, day):
    """Make `date.today()` inside `mod` answer `day`."""
    class D(dt.date):
        @classmethod
        def today(cls):
            return day
    monkeypatch.setattr(mod._dt, "date", D)


def _report(out):
    return snapshot.report(*out[:7], transient_list=out[7])


# ---- the accounting --------------------------------------------------------------

def test_record_counts_nights_not_runs():
    st = {}
    d1 = dt.date(2026, 11, 1)
    assert transient.record(st, "ecb", "504", d1) == ("transient", 1)
    assert transient.record(st, "ecb", "504", d1) == ("transient", 1)       # same night, run twice
    assert transient.record(st, "ecb", "504", d1 + dt.timedelta(days=1)) == ("transient", 2)
    assert transient.record(st, "ecb", "504", d1 + dt.timedelta(days=2)) == ("failed", 3)
    assert transient.TRANSIENT_NIGHTS == 3
    assert transient.record(st, "ecb", None, d1 + dt.timedelta(days=3)) == ("ok", 0)
    assert transient.record(st, "ecb", "504", d1 + dt.timedelta(days=4)) == ("transient", 1)


# ---- the snapshot ----------------------------------------------------------------

def test_failure_then_same_night_retry_success_is_ok(root, monkeypatch):
    calls = {"n": 0}

    def flaky(ctx):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("HTTP Error 504: Gateway Time-out")
        yield adapters.Series("E1", {dt.date(2026, 1, 1): 2.0}, freq="M")
    _fake(monkeypatch, "fk_ecb", flaky)
    out = snapshot.run(only=["fk_ecb"])
    assert calls["n"] == 2 and not out[2] and not out[7]
    assert any("succeeded on the same-night retry" in t for _, t in out[6])
    assert _report(out) == 0


def test_persistent_failure_is_transient_not_failed_until_three_nights(root, monkeypatch, capsys):
    def down(ctx):
        raise OSError("HTTP Error 504: Gateway Time-out")
        yield
    _fake(monkeypatch, "fk_ecb", down)
    start = dt.date(2026, 11, 1)
    for i, expect in enumerate(("transient", "transient", "failed")):
        _night(monkeypatch, snapshot, start + dt.timedelta(days=i))
        out = snapshot.run(only=["fk_ecb"])
        rc = _report(out)
        text = capsys.readouterr().out
        if expect == "transient":
            assert not out[2] and len(out[7]) == 1 and rc == 0
            assert "TRANSIENT (1)" in text and "transient: retrying (night %d of 3" % (i + 1) in text
            assert "ERRORS" not in text
        else:
            assert out[2] and "failed on 3 consecutive nights" in out[2][0][1] and rc == 1
            assert "ERRORS (1)" in text
    prob = read.ingest_problems()["snapshot"]
    assert prob[0]["name"] == "fk_ecb" and prob[0]["status"] == "failed"


def test_success_resets_the_streak_and_health_clears(root, monkeypatch):
    state = {"flaky": True}

    def fn(ctx):
        if state["flaky"]:
            raise OSError("PortWatch returned no features block: Token Required")
        yield adapters.Series("P1", {dt.date(2026, 1, 1): 1.0}, freq="M")
    _fake(monkeypatch, "fk_pw", fn)
    _night(monkeypatch, snapshot, dt.date(2026, 11, 1))
    snapshot.run(only=["fk_pw"])
    assert read.ingest_problems()["snapshot"][0]["status"] == "transient: retrying"
    state["flaky"] = False
    _night(monkeypatch, snapshot, dt.date(2026, 11, 2))
    snapshot.run(only=["fk_pw"])
    assert read.ingest_problems()["snapshot"] == []


def test_missing_key_is_skipped_and_never_transient(root, monkeypatch):
    def needs_key(ctx):
        raise adapters.MissingKey("set a key")
        yield
    _fake(monkeypatch, "fk_key", needs_key)
    out = snapshot.run(only=["fk_key"])
    assert out[3] and not out[2] and not out[7]
    assert _report(out) == 0


def test_unknown_adapter_is_a_real_failure_at_once(root, monkeypatch):
    adapters.load_all()
    out = snapshot.run(only=["no_such_source_zz"])
    assert out[2] and not out[7]
    assert _report(out) == 1


def test_one_dead_source_does_not_stop_the_others(root, monkeypatch):
    def down(ctx):
        raise OSError("HTTP Error 504")
        yield
    _fake(monkeypatch, "fk_a", down)
    _fake(monkeypatch, "fk_b", _good)
    out = snapshot.run(only=["fk_a", "fk_b"])
    assert len(out[1]) == 1 and len(out[7]) == 1


# ---- the capture -----------------------------------------------------------------

def test_capture_retries_a_raising_job_once_then_reports_transient(root):
    seen = []

    def boom(day, known):
        seen.append(day)
        raise RuntimeError("EDGAR 504")
    rep = capture.run(today=dt.date(2026, 11, 3), jobs=("sec_8k",), runners={"sec_8k": boom})
    assert len(seen) == 2                                   # first try + one retry
    assert rep["sec_8k"]["status"] == "transient"
    assert "transient: retrying" in rep["sec_8k"]["reason"]
    assert capture.load_state()["sec_8k"].get("last_ok") is None     # day stays queued
    assert read.ingest_problems()["capture"][0]["name"] == "sec_8k"


def test_capture_retry_success_is_ok(root):
    n = {"c": 0}

    def flaky(day, known):
        n["c"] += 1
        if n["c"] == 1:
            raise RuntimeError("blip")
        return "ok", {"new": 1}
    rep = capture.run(today=dt.date(2026, 11, 3), jobs=("sec_8k",), runners={"sec_8k": flaky})
    assert rep["sec_8k"]["status"] == "ok"
    assert capture.load_state()["sec_8k"]["last_ok"] == "2026-11-02"


def test_capture_failed_after_three_nights_exits_nonzero(root, monkeypatch, capsys):
    def boom(day, known):
        raise RuntimeError("EDGAR down")
    monkeypatch.setitem(capture.RUNNERS, "sec_8k", boom)
    monkeypatch.setattr(capture, "run", _only_sec_8k(capture.run))
    monkeypatch.setattr(capture, "rebuild_events", lambda rep: None)
    # the streak counts New York nights, so New York's date follows each test night
    monkeypatch.setattr(capture, "today_new_york", lambda now=None: capture._dt.date.today())
    start = dt.date(2026, 11, 1)
    rcs = []
    for i in range(3):
        _night(monkeypatch, capture, start + dt.timedelta(days=i))
        rcs.append(capture._main())
    out = capsys.readouterr().out
    assert rcs == [0, 0, 1]
    assert "TRANSIENT: not counted as failed" in out and "failed on 3 consecutive nights" in out


def _only_sec_8k(real_run):
    def run(today=None, jobs=("sec_8k",), runners=None):
        return real_run(today=today, jobs=("sec_8k",), runners=runners)
    return run


def test_capture_skipped_job_never_exits_nonzero(root, monkeypatch):
    (root / "kaiju.local.json").write_text(json.dumps({"sources": {"sec_edgar": False}}))
    settings._cache["mtime"] = None
    monkeypatch.setattr(capture, "run", _only_sec_8k(capture.run))
    monkeypatch.setattr(capture, "rebuild_events", lambda rep: None)
    assert capture._main() == 0


# ---- timing and budget -----------------------------------------------------------

def test_durations_are_recorded(root):
    def slow(day, known):
        time.sleep(0.05)
        return "ok", {"new": 0}
    rep = capture.run(today=dt.date(2026, 11, 3), jobs=("sec_8k", "fed_text"),
                      runners={"sec_8k": slow, "fed_text": lambda d, k: ("ok", {})})
    st = capture.load_state()
    assert st["sec_8k"]["last_duration_seconds"] >= 0.05
    assert st["_run"]["total_seconds"] >= 0.05 and set(st["_run"]["jobs"]) == {"sec_8k", "fed_text"}
    assert rep["_run"]["total_seconds"] == st["_run"]["total_seconds"]


def test_budget_stops_a_job_cleanly_and_it_resumes(root, monkeypatch):
    monkeypatch.setitem(capture.JOB_BUDGET_SECONDS, "sec_8k", 0.05)
    filings = [{"path": "edgar/data/1/0000000000-26-%06d.txt" % i} for i in range(20)]
    stored = []

    def fetch_sub(path):
        time.sleep(0.02)
        return path

    from kaiju.textsources import edgar
    monkeypatch.setattr(edgar, "ingest_submission", lambda raw, index=None: stored.append(raw))

    def runner(day, known):
        done = {"sec:" + p.rsplit("/", 1)[-1].replace(".txt", "") for p in stored}
        return capture.job_sec_8k(day, known | done, fetch_list=lambda d: filings,
                                  fetch_sub=fetch_sub, index={})
    today = dt.date(2026, 11, 3)
    rep = capture.run(today=today, jobs=("sec_8k",), runners={"sec_8k": runner})
    first = len(stored)
    assert rep["sec_8k"]["status"] == "budget" and 0 < first < 20
    assert capture.load_state()["sec_8k"].get("last_ok") is None        # day still queued
    monkeypatch.setitem(capture.JOB_BUDGET_SECONDS, "sec_8k", 60)
    rep = capture.run(today=today, jobs=("sec_8k",), runners={"sec_8k": runner})
    assert rep["sec_8k"]["status"] == "ok" and len(stored) == 20
    assert capture.load_state()["sec_8k"]["last_ok"] == "2026-11-02"


def test_budget_is_not_a_failure_for_the_exit_code(root, monkeypatch):
    monkeypatch.setattr(capture, "run", lambda: {"sec_8k": {"status": "budget", "days": []}})
    monkeypatch.setattr(capture, "rebuild_events", lambda rep: None)
    assert capture._main() == 0


def test_budget_constants_are_documented_values():
    assert capture.JOB_BUDGET_SECONDS["sec_periodic"] == 30 * 60
    assert capture.DEFAULT_JOB_BUDGET_SECONDS == 20 * 60
