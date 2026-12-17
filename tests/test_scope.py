"""US text only in the alpha: every page hides foreign text, every switch restores it, no number is touched. Pure ASCII."""
import datetime as dt

import pytest

from kaiju import capture, scope, settings, textstore
from kaiju.source_terms import DEFAULT_OFF


@pytest.fixture
def us(monkeypatch):
    monkeypatch.setattr(settings, "load", lambda: {})


@pytest.fixture
def everything(monkeypatch):
    monkeypatch.setattr(settings, "load", lambda: {"text_scope": "all"})


def test_every_capture_job_is_on_one_side_or_the_other():
    unknown = [(j, s) for j, s in capture.SOURCE_OF.items() if s not in scope.CAPTURE_US and s not in scope.OTHER_TEXT]
    assert unknown == []


def test_the_alpha_pauses_foreign_jobs_and_no_us_job(us):
    paused = {j for j in capture.JOBS if scope.job_paused(capture.SOURCE_OF[j])}
    assert {"dart", "legislation_uk", "eurlex", "wikipedia_events", "infofin", "ecb_speeches"} <= paused
    assert not {"sec_8k", "fed_press", "fda_press", "federal_register", "doj_press", "bis_speeches", "usgs_quakes", "yahoo_actions",
                "sec_periodic", "congress", "courtlistener"} & paused


def test_one_switch_restores_all(everything):
    assert not [j for j in capture.JOBS if scope.job_paused(capture.SOURCE_OF[j])] and scope.visible_source("dart")


def test_a_paused_job_is_skipped_and_not_blamed(us, monkeypatch):
    state, report = {"legislation_uk": {"consecutive_failures": 4}}, {}
    monkeypatch.setattr(capture, "days_to_run", lambda j, s, t: [])
    capture._run_job("legislation_uk", dt.date(2026, 11, 25), {}, state, report, None, True)
    assert report["legislation_uk"]["status"] == "skipped" and state["legislation_uk"]["consecutive_failures"] == 0


def test_no_numeric_source_depends_on_the_text_scope(monkeypatch):
    names = ("fred", "yahoo", "cboe", "wui", "polymarket", "kalshi", "imf", "eurostat", "bis")
    for scope_value in ("us", "all"):
        monkeypatch.setattr(settings, "load", lambda: {"text_scope": scope_value, "contact": "a@b.c"})
        assert all(settings.source_enabled(s) for s in names), "a pre-v0.8 file: every numeric source runs"
    monkeypatch.setattr(settings, "load", lambda: {})
    assert [s for s in names if not settings.source_enabled(s)] == [s for s in names if s in DEFAULT_OFF]


def put(tmp, docs):
    import pyarrow as pa
    textstore.append("documents", docs)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    when = dt.datetime(2024, 3, 1, tzinfo=dt.timezone.utc)
    rows = []
    for did, src, ents in (("a", "sec_8k", []), ("b", "legislation_uk", []), ("c", "bis_speeches", ["inst:us-fed"]), ("d", "bis_speeches", [])):
        rows.append({"doc_id": did, "source": src, "kind": "k", "url": "u", "title": "T " + did, "published_at": when, "entity_ids": ents,
                     "language": "en", "chars": 5, "content_hash": did, "raw_kept": False, "meta": "{}"})
    textstore.append("documents", rows)
    textstore.append("mentions", [{"mention_id": "m" + r["doc_id"], "doc_id": r["doc_id"], "source": r["source"], "published_at": when, "what": "w " + r["doc_id"],
                                   "modality": "happened"} for r in rows])
    return tmp_path


def shown(con):
    return ({r[0] for r in con.execute("SELECT doc_id FROM docs").fetchall()}, {r[0] for r in con.execute("SELECT mention_id FROM mentions").fetchall()})


def test_the_view_hides_foreign_text_and_keeps_fed_speeches(store):
    d, m = shown(textstore.view(events=False, us_only=True))
    assert d == {"a", "c"} and m == {"ma", "mc"}
    d, m = shown(textstore.view(events=False))
    assert d == {"a", "b", "c", "d"} and m == {"ma", "mb", "mc", "md"}


def test_the_default_view_stays_whole_so_jobs_never_lose_rows():
    import inspect
    assert inspect.signature(textstore.view).parameters["us_only"].default is False


def test_health_says_which_version_and_commit_runs():
    from fastapi.testclient import TestClient
    from kaiju import server, version
    import tomllib, os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert tomllib.load(open(os.path.join(root, "pyproject.toml"), "rb"))["project"]["version"] == version.VERSION
    d = TestClient(server.app).get("/api/health").json()
    assert d["version"] == version.VERSION and "commit" in d
