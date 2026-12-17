"""The one job runner every scheduler calls: it logs, skips switched-off steps, and fails only on the main step."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import jobs, store  # noqa: E402


def _job(monkeypatch, tmp_path, steps):
    monkeypatch.setattr(store, "ROOT", str(tmp_path))
    monkeypatch.setitem(jobs.JOBS, "probe", ("a test job", steps, None))


def test_the_main_step_decides_the_exit_code_and_a_soft_step_does_not(monkeypatch, tmp_path):
    _job(monkeypatch, tmp_path, [(("-c", "raise SystemExit(3)"), "soft", None),
                                 (("-c", "print('main ran')"), "main", None)])
    assert jobs.run("probe", "test") == 0
    log = (tmp_path / "logs" / "probe.log").read_text()
    assert "trigger=test" in log and "main ran" in log and "failed (3); the job goes on" in log
    assert log.rstrip().endswith("----- exit 0 -----")
    _job(monkeypatch, tmp_path, [(("-c", "raise SystemExit(5)"), "main", None)])
    assert jobs.run("probe") == 5


def test_a_switched_off_step_is_skipped_and_said(monkeypatch, tmp_path):
    _job(monkeypatch, tmp_path, [(("-c", "raise SystemExit(9)"), "main", lambda: False)])
    assert jobs.run("probe") == 0
    assert "skipped (switched off in the settings)" in (tmp_path / "logs" / "probe.log").read_text()


def test_every_scheduled_job_has_a_runner_entry():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
    import schedule
    assert set(schedule.WHEN) == set(jobs.JOBS)


