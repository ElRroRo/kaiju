"""The setup screen's back end (release list E4): saving settings, reading a download's report, the write guard,
the first-run redirect, and a first download run with a stand-in for the per-source snapshot."""

import json
import os
import stat
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from kaiju import server, settings, setup, store  # noqa: E402


@pytest.fixture
def blank(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PATH", str(tmp_path / "kaiju.local.json"))
    monkeypatch.setattr(settings, "_cache", {"mtime": None, "data": {}})
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(store, "ROOT", str(tmp_path / "data"))
    monkeypatch.setattr(store, "SYNC_DB", str(tmp_path / "data" / "kaiju_sync.duckdb"))
    monkeypatch.setattr(setup, "_RUN", setup._Run())
    return tmp_path


def test_save_merges_keys_and_switches_and_is_private(blank):
    settings.save({"keys": {"fred": " abc "}, "sources": {"fred": 1}, "contact": "a@b.c"})
    settings.save({"keys": {"eia": "e"}, "sources": {"wui": True}})
    doc = json.load(open(settings.PATH))
    assert doc["keys"] == {"fred": "abc", "eia": "e"}
    assert doc["sources"] == {"fred": True, "wui": True}
    assert doc["contact"] == "a@b.c"
    if os.name != "nt":                         # Windows keeps a user's files private by ACL, not by mode bits
        assert stat.S_IMODE(os.stat(settings.PATH).st_mode) == 0o600
    settings.save({"keys": {"fred": ""}, "contact": ""})
    doc = json.load(open(settings.PATH))
    assert doc["keys"] == {"eia": "e"} and "contact" not in doc


def test_state_never_returns_a_key(blank):
    setup.save({"keys": {"eia": "SECRET-123"}})
    s = setup.state()
    assert "SECRET-123" not in json.dumps(s)
    eia = next(r for r in s["sources"] if r["id"] == "eia")
    assert eia["key"]["saved"] is True
    # keys are named by source on the screen and stored under the name the adapter asks for
    setup.save({"keys": {"usda": "q"}})
    assert settings.keys()["quickstats"] == "q"


def test_first_save_writes_every_switch_and_terms_sources_start_off(blank):
    s = setup.save({"contact": "x@y.z"})
    assert s["configured"]
    by = {r["id"]: r for r in s["sources"]}
    assert by["fred"]["on"] is False and by["imf"]["on"] is True
    assert by["fred"]["terms_quote"]


def test_parse_reads_the_snapshot_report():
    ok = "series touched   : 12\n  changed        : 12\n"
    assert setup.parse(ok, 0, "snb") == {"state": "done", "series": 12}
    bad = "series touched   : 0\n\nERRORS (1) - a source that fails loudly is working as designed:\n  manifold       returned no series\n"
    assert setup.parse(bad, 1, "manifold") == {"state": "failed", "series": 0, "why": "returned no series"}
    skip = "series touched   : 0\n\nSKIPPED (1) - needs a key, not a failure:\n  eia            no 'eia' key. Add it\n"
    assert setup.parse(skip, 0, "eia")["state"] == "skipped"
    assert setup.parse("", 2, "x")["state"] == "failed"


def test_writes_need_the_header_and_first_run_redirects(blank):
    c = TestClient(server.app)
    assert c.post("/api/setup", json={"contact": "z"}).status_code == 403
    assert not os.path.exists(settings.PATH)
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/setup"
    assert c.post("/api/setup", json={"contact": "z"}, headers={"X-Kaiju": "setup"}).status_code == 200
    assert c.get("/", follow_redirects=False).headers["location"] == "/date"


def test_first_download_runs_each_ready_source_and_records_it(blank):
    setup.save({"sources": {sid: sid in ("snb", "noaa_enso", "eia") for sid in [r["id"] for r in setup._sources()]}})
    seen = []
    def runner(sid):
        seen.append(sid)
        return {"state": "done", "series": 3}
    setup._RUN.start(runner=runner)
    setup._RUN.thread.join(10)
    v = setup._RUN.view()
    assert v["state"] == "done"
    assert sorted(seen) == ["noaa_enso", "snb"]           # eia is on but has no key: not ready, not run
    assert all(x["state"] == "done" and x["series"] == 3 for x in v["sources"])
    assert json.load(open(os.path.join(str(blank / "data"), "logs", "first-download.json")))["state"] == "done"


def test_download_refuses_a_store_folder_kaiju_is_not_running_on(blank):
    setup.save({"data_dir": str(blank / "elsewhere")})
    with pytest.raises(RuntimeError, match="Restart Kaiju"):
        setup._RUN.start(runner=lambda sid: {"state": "done", "series": 0})


def test_the_first_download_installs_the_readers_when_they_run_here_and_are_missing(blank, monkeypatch):
    """This computer is the readers' default (owner, 11 December 2026): a new install gets them in its first download."""
    from kaiju import readers
    monkeypatch.setenv("KAIJU_READERS_MODE", "local")
    monkeypatch.setattr(readers, "local_python", lambda: None)
    setup.save({"sources": {sid: sid == "snb" for sid in [r["id"] for r in setup._sources()]}})
    seen = []
    monkeypatch.setattr(setup, "_snapshot_one", lambda sid: seen.append(sid) or {"state": "done", "series": 1})
    setup._RUN.start()
    setup._RUN.thread.join(10)
    assert seen == ["snb", "graph", "readers"]
    monkeypatch.setenv("KAIJU_READERS_MODE", "off")             # chosen elsewhere: nothing to install here
    seen.clear()
    setup._RUN.start()
    setup._RUN.thread.join(10)
    assert seen == ["snb", "graph"]


def test_a_failed_readers_install_says_so_and_where_to_retry(blank, monkeypatch):
    from kaiju import readers_setup
    def boom():
        raise RuntimeError("no network")
    monkeypatch.setattr(readers_setup, "STEPS", [("env", "env", boom)])
    monkeypatch.setattr(readers_setup, "_RUN", readers_setup._Run())
    r = setup._install_readers()
    assert r["state"] == "failed" and "no network" in r["why"] and "readers step" in r["why"]
