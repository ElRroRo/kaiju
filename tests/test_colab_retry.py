"""Job.run waits and asks again when a GPU type is out of capacity (2026-11-10: A100 and T4 both
answered "Service Unavailable" on assign several times). The fake CLI never calls Colab.
Pure ASCII by project convention.
"""
import pytest

from kaiju import colab


def _fake(fail_new, calls):
    state = {"n": 0}

    def fake(*args, timeout=3600, check=True):
        calls.append(args)
        if args[0] == "usage":
            return "Current balance: 100.0 compute units"
        if args[0] == "new":
            state["n"] += 1
            if state["n"] <= fail_new:
                raise colab.ColabError("colab new -s failed (1): ... accelerator=T4: Service Unavailable")
        return ""
    return fake


def test_new_is_retried_on_unavailable(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(colab, "_colab", _fake(2, calls))
    monkeypatch.setattr(colab, "NEW_RETRY_WAIT", 0)
    script = tmp_path / "job.py"
    script.write_text("print('x')\n")
    job = colab.Job("t", str(script), gpu="T4", workdir=str(tmp_path))
    job.run(timeout=60)
    assert [c[0] for c in calls].count("new") == 3
    assert job.telemetry["new_retries"] == 2
    assert "exec" in [c[0] for c in calls]


def test_other_errors_are_not_retried(tmp_path, monkeypatch):
    calls = []

    def fake(*args, timeout=3600, check=True):
        calls.append(args)
        if args[0] == "usage":
            return "Current balance: 100.0 compute units"
        if args[0] == "new":
            raise colab.ColabError("colab new -s failed (1): 401 Unauthorized")
        return ""
    monkeypatch.setattr(colab, "_colab", fake)
    monkeypatch.setattr(colab, "NEW_RETRY_WAIT", 0)
    script = tmp_path / "job.py"
    script.write_text("print('x')\n")
    with pytest.raises(colab.ColabError):
        colab.Job("t", str(script), gpu="T4", workdir=str(tmp_path)).run(timeout=60)
    assert [c[0] for c in calls].count("new") == 1


def test_timed_out_exec_still_downloads_and_stops(tmp_path, monkeypatch):
    """A 4 h ModernBERT-large run timed out on 2026-11-11 and came back with nothing: a failed exec must
    still fetch whatever outputs exist on the VM, then stop the session."""
    calls = []

    def fake(*args, timeout=3600, check=True):
        calls.append(args)
        if args[0] == "usage":
            return "Current balance: 100.0 compute units"
        if args[0] == "exec":
            raise colab.ColabError("colab exec -s timed out after 60s")
        if args[0] == "download" and args[3].endswith("missing.txt"):
            raise colab.ColabError("colab download failed: no such file")
        return ""
    monkeypatch.setattr(colab, "_colab", fake)
    script = tmp_path / "job.py"
    script.write_text("print('x')\n")
    job = colab.Job("t", str(script), gpu="T4", workdir=str(tmp_path),
                    outputs={"/content/out/progress.log": str(tmp_path / "p.log"),
                             "/content/out/missing.txt": str(tmp_path / "m.txt")})
    with pytest.raises(colab.ColabError):
        job.run(timeout=60)
    names = [c[0] for c in calls]
    assert names.count("download") == 2 and "stop" in names
    assert names.index("stop") > max(i for i, n in enumerate(names) if n == "download")
    assert job.telemetry["salvaged"] == ["/content/out/progress.log"]
    assert "timed out" in job.telemetry["exec_error"]


class _FakePopen:
    """Stands in for `colab exec`: never finishes on its own (the hang seen on 2026-11-11) unless `finish`."""
    def __init__(self, finish):
        self.finish, self.returncode, self.killed = finish, None, False

    def communicate(self, timeout=None):
        if self.finish or self.killed:
            self.returncode = 0 if self.finish else -9
            return ("RESULT ok", None)
        import subprocess
        raise subprocess.TimeoutExpired("colab", timeout)

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True


def test_exec_without_heartbeat_is_abandoned_early(monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: _FakePopen(finish=False))

    def fake(*args, timeout=3600, check=True):
        if args[0] == "download":
            raise colab.ColabError("colab download failed: File or directory not found")
        return ""
    monkeypatch.setattr(colab, "_colab", fake)
    with pytest.raises(colab.NoHeartbeat):
        colab._exec_watched("s", "job.py", timeout=3600, heartbeat="/content/out/progress.log", wait=0, poll=0)


def test_exec_with_heartbeat_returns_output(monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: _FakePopen(finish=True))
    monkeypatch.setattr(colab, "_colab", lambda *a, **k: "")
    assert colab._exec_watched("s", "job.py", 3600, "/content/out/progress.log", wait=0, poll=0) == "RESULT ok"
