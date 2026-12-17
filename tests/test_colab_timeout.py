"""Job.run must hand `colab exec` its real time limit.

`colab exec` gives up after 30 s unless told otherwise; any script longer than
that failed with "Timeout waiting for reply" while still running on the VM
(found 2026-11-04 on a Polymarket/Kalshi run and a USDA probe). The fake CLI here
records the arguments and never calls Colab or spends a unit.
Pure ASCII by project convention.
"""

from kaiju import colab


def test_exec_gets_the_job_timeout(tmp_path, monkeypatch):
    calls = []

    def fake(*args, timeout=3600, check=True):
        calls.append((args, timeout))
        if args[0] == "usage":
            return "Current balance: 100.0 compute units"
        return ""

    monkeypatch.setattr(colab, "_colab", fake)
    script = tmp_path / "job.py"
    script.write_text("print('x')\n")
    job = colab.Job("t", str(script), gpu=None, workdir=str(tmp_path))
    job.run(timeout=900)
    execs = [c for c in calls if c[0][0] == "exec"]
    assert len(execs) == 1
    args, outer = execs[0]
    assert "--timeout" in args and args[args.index("--timeout") + 1] == "900"
    assert outer > 900                       # the subprocess limit is looser than the CLI's own
    assert ("stop" in [c[0][0] for c in calls])      # the session is stopped whatever happens
    assert not any("--gpu" in c[0] for c in calls if c[0][0] == "new")      # gpu=None -> CPU
