"""The automatic backup: copies, counts, refuses a torn database, thins only its own folders. Pure ASCII."""
import datetime as dt
import json
import os

import duckdb
import pytest

from kaiju import autobackup as ab
from kaiju import textstore


@pytest.fixture
def store(tmp_path, monkeypatch):
    data = tmp_path / "data"
    for rel in ("text/documents", "text/mentions", "obs_rev/source=x", "skeleton/codes", "filing_text/8k"):
        (data / rel).mkdir(parents=True)
    con = duckdb.connect()
    for rel, n in (("text/documents", 5), ("text/mentions", 7), ("obs_rev/source=x", 9), ("skeleton/codes", 3)):
        con.execute("COPY (SELECT i FROM range(%d) t(i)) TO '%s' (FORMAT parquet)" % (n, data / rel / "a.parquet"))
    con.close()
    for db, sql in (("kaiju_meta.duckdb", "CREATE TABLE edge_layer AS SELECT 1 AS a"), ("kaiju_sync.duckdb", "CREATE TABLE series AS SELECT 1 AS a")):
        c = duckdb.connect(str(data / db))
        c.execute(sql)
        c.close()
    (data / "filing_text/8k/big.parquet").write_bytes(b"x" * 1000)
    (data / "catalog.parquet").write_bytes(b"y")
    monkeypatch.setattr(textstore, "root", lambda: str(data / "text"))
    monkeypatch.setenv("KAIJU_BACKUPS", str(tmp_path / "auto"))
    monkeypatch.setattr(ab, "MIN_FREE", 0)        # /tmp has no copy-on-write
    return data


NOW = dt.datetime(2026, 11, 25, 19, 0)


def test_a_copy_is_verified_and_can_be_opened_again(store):
    code, line = ab.run(now=NOW)
    assert code == 0 and "2026-11-25-1900" in line
    v = ab.verify()
    assert v["ok"] and v["counts"]["documents"] == 5 and v["counts"]["kaiju_meta.duckdb"] == 1
    base = os.path.join(ab.home(), "2026-11-25-1900")
    assert os.path.exists(os.path.join(base, "catalog.parquet")) and not os.path.exists(os.path.join(base, "filing_text"))
    assert ab.problem() is None
    assert json.load(open(ab.state_path()))["last_name"] == "2026-11-25-1900"


def test_a_young_copy_is_enough_and_an_old_one_is_not(store):
    ab.run(now=NOW)
    assert "kept" in ab.run(10, now=NOW + dt.timedelta(hours=2))[1]
    assert "made" in ab.run(10, now=NOW + dt.timedelta(hours=11))[1]


def test_a_torn_database_is_refused_and_reported(store):
    with open(store / "kaiju_meta.duckdb", "wb") as f:
        f.write(b"not a database")
    code, line = ab.run(now=NOW)
    assert code == 1 and "FAILED" in line and not ab.copies()
    assert "none made yet" in ab.problem()
    assert not [n for n in os.listdir(ab.home()) if n.startswith(".new-")]


def test_a_later_change_shows_in_verify(store):
    ab.run(now=NOW)
    p = os.path.join(ab.home(), "2026-11-25-1900", "text", "documents", "a.parquet")
    duckdb.connect().execute("COPY (SELECT 1 AS i) TO '%s' (FORMAT parquet)" % p)
    assert not ab.verify()["ok"]


def test_thinning_touches_only_its_own_copies(store, monkeypatch):
    monkeypatch.setattr(ab, "KEEP", 3)
    os.makedirs(ab.home())
    for d in ("2026-09-01-1900", "2026-09-02-1900", "2026-10-01-1900", "2026-10-02-1900", "2026-10-03-1900", "2026-10-04-1900"):
        os.makedirs(os.path.join(ab.home(), d))
    os.makedirs(os.path.join(ab.home(), "my-own-copy"))
    dropped = ab.thin()
    left = sorted(os.listdir(ab.home()))
    assert dropped == ["2026-09-02-1900"]
    assert "my-own-copy" in left and "2026-09-01-1900" in left and "2026-10-04-1900" in left


def test_the_report_names_an_old_backup(store):
    ab.run(now=NOW)
    assert "hours old" in ab.problem(now=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=48))


def test_the_store_state_file_is_not_the_source_of_truth_for_a_missing_folder(store):
    assert ab.verify() == {"name": None, "ok": False, "counts": {}}
    assert ab.copies() == []


def test_two_jobs_starting_together_make_one_copy(store):
    import threading
    lines = []
    ts = [threading.Thread(target=lambda: lines.append(ab.run(10, now=NOW)[1])) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert ab.copies() == ["2026-11-25-1900"] and sum("made" in x for x in lines) == 1


def test_a_backup_folder_inside_the_store_is_refused(store, monkeypatch):
    monkeypatch.setenv("KAIJU_BACKUPS", str(store / "backups"))
    with pytest.raises(OSError, match="inside the store"):
        ab.make(NOW)
    assert not (store / "backups").exists()


def test_a_first_failure_is_recorded_even_before_the_store_folder_exists(tmp_path, monkeypatch):
    data = tmp_path / "never-made"
    monkeypatch.setattr(textstore, "root", lambda: str(data / "text"))
    ab._state(last_error="x")
    assert (data / "backup_state.json").exists()


def test_a_plain_copy_needs_only_modest_headroom(monkeypatch):
    import importlib
    monkeypatch.delenv("KAIJU_BACKUP_MIN_FREE_GB", raising=False)
    try:
        assert importlib.reload(ab).MIN_FREE == 2 * 2**30
        monkeypatch.setenv("KAIJU_BACKUP_MIN_FREE_GB", "10")
        assert importlib.reload(ab).MIN_FREE == 10 * 2**30
    finally:
        monkeypatch.delenv("KAIJU_BACKUP_MIN_FREE_GB", raising=False)
        importlib.reload(ab)


def test_a_failed_backup_step_is_logged_and_the_job_goes_on(tmp_path, monkeypatch):
    import subprocess
    from kaiju import jobs, store as st
    ran = []

    class R:
        def __init__(self, rc):
            self.returncode = rc

    def fake_run(argv, **kw):
        ran.append(argv)
        return R(3 if "kaiju.autobackup" in argv else 0)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(st, "ROOT", str(tmp_path))
    assert jobs.run("capture") == 0
    assert any("kaiju.capture" in a for a in ran)                   # the main step still ran
    assert "BACKUP: " in (tmp_path / "logs" / "capture.log").read_text()
