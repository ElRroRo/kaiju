"""A job's own output may say 401 (a data source refusing a request); only the Colab CLI's own lines mean
we must sign in again. The second trial night (2026-12-10) was killed by a source's 401 line.
The fake CLI is a shell script; nothing calls Colab. Pure ASCII by project convention.
"""
import os
import stat

import pytest

from kaiju import colab


def _cli(tmp_path, lines):
    exe = tmp_path / "colab"
    body = "#!/bin/sh\n" + "".join("echo '%s'\n" % l for l in lines)
    exe.write_text(body)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


def _patch(monkeypatch, exe):
    monkeypatch.setattr(colab, "_need_cli", lambda: exe)
    monkeypatch.setattr(colab, "balance", lambda: 100.0)
    monkeypatch.setattr(colab, "check_balance", lambda floor=None: 100.0)
    monkeypatch.setattr(colab, "sessions", lambda prefix=None, timeout=90: [])


@pytest.mark.skipif(os.name == "nt", reason="the stand-in colab command is a POSIX script")
def test_a_job_line_saying_401_does_not_stop_the_job(tmp_path, monkeypatch):
    exe = _cli(tmp_path, ["[colab] Session READY (t).", "[job] started at x",
                          "[snapshot] someapi: HTTP 401 Unauthorized", "[night] done"])
    _patch(monkeypatch, exe)
    got = []
    res = colab.run_script(str(tmp_path / "job.py"), "t-1", floor=None, on_line=got.append)
    assert res["returncode"] == 0
    assert "[night] done" in got


@pytest.mark.skipif(os.name == "nt", reason="the stand-in colab command is a POSIX script")
def test_the_cli_saying_401_before_the_job_still_means_sign_in(tmp_path, monkeypatch):
    exe = _cli(tmp_path, ["[colab] Creating session 't'...", "Error: 401 Unauthorized"])
    _patch(monkeypatch, exe)
    with pytest.raises(colab.SignInNeeded):
        colab.run_script(str(tmp_path / "job.py"), "t-2", floor=None, on_line=None)


def test_a_line_number_in_a_traceback_gutter_is_not_a_sign_in_failure():
    """2026-12-16: the colab CLI crashed and its rich traceback numbered a source line 401; every request was a 200."""
    gutter = "\u2502   401 \u2502   \u2502   # Same /content prelude ..."
    assert not colab.is_auth_error(gutter)
    assert not colab.is_auth_error("\u256d\u2500 Traceback \u2500\u256e\n" + gutter + "\n\u2570\u2500\u256f")
    for real in ("colab new failed (1): 401 Unauthorized", "HTTP 401", "error: status 401", "code=401",
                 "Please enter the authorization code"):
        assert colab.is_auth_error(real), real
    assert not colab.is_auth_error("copied 401 files")
