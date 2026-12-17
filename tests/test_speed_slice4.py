"""Slice 4 tests: unified kaiju/colab.py runner (colab run auto-teardown,
SignInNeeded fast-fail, BalanceTooLow floor guard, 503 retry backoff, 400
NoCapacity, VMLost silence watchdog, prefix-scoped session sweep, secret
scrubbing, and pack_script self-contained dry-run).

Cross-platform (Linux, macOS, Windows): mocks `subprocess` / `colab.cli_path`
directly without relying on POSIX shebangs. Pure ASCII by project convention.
"""
import io
import json
import os
import subprocess
import sys
import time

import pytest

from kaiju import colab


class _FakeProc:
    """Minimal Popen stand-in streaming a sequence of lines (or hanging)."""

    def __init__(self, lines, returncode=0, hang_after=None):
        self._lines = list(lines)
        self.returncode = returncode
        self._hang_after = hang_after
        self.killed = False
        self.stdout = self._iter_lines()

    def _iter_lines(self):
        for i, ln in enumerate(self._lines):
            yield ln + "\n"
            if self._hang_after is not None and i + 1 >= self._hang_after:
                while not self.killed:
                    time.sleep(0.02)
                return

    def kill(self):
        self.killed = True
        if self.returncode == 0:
            self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def _fake_completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(["colab"], returncode, stdout, stderr)


def test_signin_needed_fast_fail_and_dns_not_auth(monkeypatch, tmp_path):
    monkeypatch.setattr(colab, "cli_path", lambda: "/fake/colab")

    # 401 on usage raises SignInNeeded immediately
    monkeypatch.setattr(
        subprocess, "run",
        lambda *a, **k: _fake_completed(stderr="HTTP 401 Unauthorized", returncode=1),
    )
    with pytest.raises(colab.SignInNeeded):
        colab.usage()

    # DNS failure is NOT misclassified as SignInNeeded
    assert not colab.is_auth_error("Temporary failure in name resolution while sign in")
    assert colab.is_auth_error("Please enter the authorization code")

    # Auth prompt during `colab run` kills proc and raises SignInNeeded with zero retries
    def fake_run(cmd, **kw):
        if cmd[1] == "usage":
            return _fake_completed("Current balance: 100.00 compute units\nUsage rate: 0.00/hr\n")
        if cmd[1] == "sessions":
            return _fake_completed("[colab] No active sessions found on server.\n")
        return _fake_completed()

    procs = []
    def fake_popen(cmd, **kw):
        p = _FakeProc(["Please enter the authorization code:"], returncode=1)
        procs.append(p)
        return p

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    script = str(tmp_path / "job.py")
    open(script, "w").write("print('hi')\n")
    with pytest.raises(colab.SignInNeeded):
        colab.run_script(script, "kaiju-nightly-auth1", sleep=lambda _: None)
    assert len(procs) == 1 and procs[0].killed


def test_balance_floor_refuses_before_launching(monkeypatch, tmp_path):
    monkeypatch.setattr(colab, "cli_path", lambda: "/fake/colab")
    monkeypatch.setattr(
        subprocess, "run",
        lambda *a, **k: _fake_completed("Current balance: 12.50 compute units\nUsage rate: 0.00/hr\n"),
    )
    launched = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: launched.append(a))
    script = str(tmp_path / "job.py")
    open(script, "w").write("print('hi')\n")
    with pytest.raises(colab.BalanceTooLow):
        colab.run_script(script, "kaiju-nightly-low", floor=20.0)
    assert launched == []


def test_503_retry_backoff_400_refusal_and_secret_scrubbing(monkeypatch, tmp_path):
    monkeypatch.setattr(colab, "cli_path", lambda: "/fake/colab")
    balances = iter([100.0, 99.85])
    secret = "SUPER-SECRET-TOKEN-999"

    def fake_run(cmd, **kw):
        if cmd[1] == "usage":
            b = next(balances, 99.85)
            return _fake_completed("Current balance: %.2f compute units\nUsage rate: 0.00/hr\n" % b)
        if cmd[1] == "sessions":
            return _fake_completed("[colab] No active sessions found on server.\n")
        return _fake_completed()

    attempts = {"n": 0}
    def fake_popen(cmd, **kw):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            return _FakeProc(["HTTP 503 Service Unavailable"], returncode=1)
        return _FakeProc([
            "[job] started at 2026-12-09",
            "leaked=" + secret,
            "[job] done",
        ], returncode=0)

    sleeps = []
    waits = []
    seen_lines = []
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    script = str(tmp_path / "job.py")
    open(script, "w").write("print('ok')\n")
    tel_path = str(tmp_path / "tel.json")
    res = colab.run_script(
        script,
        "kaiju-nightly-r1",
        gpu="T4",
        on_line=seen_lines.append,
        on_wait=lambda a, d: waits.append((a, d)),
        sleep=sleeps.append,
        backoff=(10, 20, 40),
        secrets=[secret],
        telemetry_path=tel_path,
    )
    assert res["returncode"] == 0
    assert attempts["n"] == 3
    assert sleeps == [10, 20] and waits == [(1, 10), (2, 20)]
    assert secret not in res["stdout"]
    assert all(secret not in l for l in seen_lines)
    tel = json.loads(open(tel_path, encoding="utf-8").read())
    assert tel["balance_before"] == 100.0 and tel["balance_after"] == 99.85
    assert abs(tel["units_used"] - 0.15) < 1e-6
    assert tel["retries_503"] == 2
    assert secret not in open(tel_path, encoding="utf-8").read()

    # Pre-start 400 raises NoCapacity without retry
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: _FakeProc(["HTTP 400 Bad Request"], returncode=1))
    with pytest.raises(colab.NoCapacity):
        colab.run_script(script, "kaiju-nightly-400", gpu="A100", sleep=lambda _: None)


def test_vm_lost_silence_watchdog(monkeypatch, tmp_path):
    monkeypatch.setattr(colab, "cli_path", lambda: "/fake/colab")

    def fake_run(cmd, **kw):
        if cmd[1] == "usage":
            return _fake_completed("Current balance: 100.00 compute units\nUsage rate: 0.00/hr\n")
        if cmd[1] == "sessions":
            # Session is gone from Colab!
            return _fake_completed("[colab] No active sessions found on server.\n")
        return _fake_completed()

    proc_ref = []
    def fake_popen(cmd, **kw):
        p = _FakeProc(["[job] started at 2026-12-09"], returncode=0, hang_after=1)
        proc_ref.append(p)
        return p

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    script = str(tmp_path / "job.py")
    open(script, "w").write("print('hang')\n")

    with pytest.raises(colab.VMLost):
        colab.run_script(
            script,
            "kaiju-nightly-lost1",
            silence_check_s=0.15,
            on_line=None,
            sleep=lambda _: None,
        )
    assert proc_ref and proc_ref[0].killed


def test_prefix_scoped_sessions_and_sweep_isolation(monkeypatch):
    monkeypatch.setattr(colab, "cli_path", lambda: "/fake/colab")
    active = [
        "kaiju-nightly-abc",
        "kaiju-nightly-other",
        "kaiju-remote-123",
        "kaiju-terms-999",
        "mso-a100-1",
    ]
    stopped_cmds = []

    def fake_run(cmd, **kw):
        if cmd[1] == "sessions":
            out = "\n".join("[%s] vm | Hardware: CPU" % s for s in active)
            return _fake_completed(out)
        if cmd[1] == "stop":
            sname = cmd[cmd.index("-s") + 1]
            stopped_cmds.append(sname)
            if sname in active:
                active.remove(sname)
            return _fake_completed("[colab] Session terminated.")
        return _fake_completed()

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert colab.sessions(prefix="kaiju-nightly-") == ["kaiju-nightly-abc", "kaiju-nightly-other"]
    stopped, left = colab.sweep(prefix="kaiju-nightly-", names=["kaiju-nightly-abc"])
    assert stopped == ["kaiju-nightly-abc"]
    assert left == ["kaiju-nightly-other"]
    assert stopped_cmds == ["kaiju-nightly-abc"]
    # Unrelated prefixes and concurrent runs untouched
    assert "kaiju-nightly-other" in active
    assert "kaiju-remote-123" in active
    assert "kaiju-terms-999" in active
    assert "mso-a100-1" in active

    with pytest.raises(ValueError):
        colab.sweep(prefix="")


def test_pack_script_local_dry_run(tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("hello-pack", encoding="utf-8")
    out_script = str(tmp_path / "packed_job.py")
    body = (
        "import kaiju\n"
        "txt = open('note.txt').read().strip()\n"
        "print('PACK_OK', txt, hasattr(kaiju, '__path__'), flush=True)\n"
    )
    sz = colab.pack_script(
        out_script,
        body,
        files={"note.txt": str(note)},
        packages=(),
        include_kaiju=True,
    )
    assert sz > 1000
    env = dict(os.environ, KAIJU_SKIP_INSTALL="1")
    r = subprocess.run([sys.executable, out_script], capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "[job] started at " in r.stdout
    assert "PACK_OK hello-pack True" in r.stdout
