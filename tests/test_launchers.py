"""Regression tests for platform launchers, AV-clean Windows batch, macOS setup, and launchd plists."""
import importlib.util
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
import types
import urllib.request
import webbrowser

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_start_bat_has_no_powershell_or_malware_triggers():
    bat_path = os.path.join(ROOT, "start.bat")
    raw = open(bat_path, "rb").read()
    # Strict CRLF line endings on every line
    assert b"\n" in raw
    stripped = raw.replace(b"\r\n", b"")
    assert b"\n" not in stripped and b"\r" not in stripped

    text = raw.decode("ascii")
    forbidden = [
        r"powershell",
        r"executionpolicy",
        r"\birm\b",
        r"\biex\b",
        r"invoke-webrequest",
        r"invoke-restmethod",
        r'start\s+""\s+/b',
    ]
    for pat in forbidden:
        assert not re.search(pat, text, re.IGNORECASE), f"start.bat matched forbidden pattern {pat!r}"
    assert 'rmdir /s /q ".venv"' in text


def test_macos_and_linux_shell_launchers():
    for name in ("start.sh", "start.command"):
        path = os.path.join(ROOT, name)
        raw = open(path, "rb").read()
        assert b"\r" not in raw, f"{name} must use LF line endings, found CR"
        if os.name != "nt":
            mode = os.stat(path).st_mode
            assert (mode & 0o111) == 0o111, f"{name} must be executable (0o755)"
        text = raw.decode("utf-8")
        # macOS ships Bash 3.2: ban Bash 4+ syntax
        for bad in ("readarray", "mapfile", "declare -A", "&>>"):
            assert bad not in text, f"{name} contains Bash 4+ construct {bad!r}"
        if os.name != "nt" and shutil.which("bash"):
            r = subprocess.run(["bash", "-n", path], capture_output=True, text=True)
            assert r.returncode == 0, f"bash -n failed on {name}: {r.stderr}"

    if os.path.isdir(os.path.join(ROOT, ".git")) and shutil.which("git"):
        r = subprocess.run(
            ["git", "-C", ROOT, "ls-files", "--stage", "start.sh", "start.command"],
            capture_output=True, text=True, check=True,
        )
        modes = [line.split()[0] for line in r.stdout.strip().splitlines()]
        assert modes == ["100755", "100755"], f"expected 100755 git modes, got {modes}"


def test_open_browser_when_ready(monkeypatch):
    from kaiju import server

    opened = []
    seen_handlers = []
    attempts = [0]

    class _Resp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass

    class _Opener:
        def open(self, url, timeout=1):
            attempts[0] += 1
            if attempts[0] == 1:
                raise OSError("not ready yet")
            return _Resp()

    def _fake_build_opener(*handlers):
        seen_handlers.extend(handlers)
        return _Opener()

    monkeypatch.setattr(urllib.request, "build_opener", _fake_build_opener)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)

    t = server._open_browser_when_ready(8899)
    t.join(timeout=5)
    assert attempts[0] == 2
    assert any(isinstance(h, urllib.request.ProxyHandler) and h.proxies == {} for h in seen_handlers)
    assert opened == ["http://127.0.0.1:8899"]


def test_main_browser_gating(monkeypatch):
    from kaiju import server, worker

    calls = []
    monkeypatch.setattr(worker, "enable", lambda: None)
    monkeypatch.setattr(server, "_open_browser_when_ready", lambda p: calls.append(p))
    monkeypatch.setattr(server, "PORT", 8899)

    fake_uvicorn = types.SimpleNamespace(run=lambda *a, **kw: None)
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)

    monkeypatch.delenv("KAIJU_OPEN_BROWSER", raising=False)
    monkeypatch.delenv("KAIJU_NO_BROWSER", raising=False)
    server.main()
    assert calls == []

    monkeypatch.setenv("KAIJU_OPEN_BROWSER", "1")
    server.main()
    assert calls == [8899]

    calls.clear()
    monkeypatch.setenv("KAIJU_NO_BROWSER", "1")
    server.main()
    assert calls == []


def test_readers_setup_uv_and_intel_mac(monkeypatch, tmp_path):
    from kaiju import readers, readers_setup, setup

    monkeypatch.setattr(readers_setup.shutil, "which", lambda name: None)
    monkeypatch.setattr(readers_setup.sys, "platform", "darwin")
    monkeypatch.setattr(readers_setup.os, "name", "posix")
    monkeypatch.setattr(
        readers_setup.os.path,
        "isfile",
        lambda p: p == "/opt/homebrew/bin/uv",
    )
    assert readers_setup._uv() == "/opt/homebrew/bin/uv"

    monkeypatch.setattr(readers_setup.os, "name", "nt")
    monkeypatch.setattr(readers_setup.sys, "platform", "win32")
    winget_uv = os.path.join(str(tmp_path), "Microsoft", "WinGet", "Links", "uv.exe")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(readers_setup.os.path, "isfile", lambda p: p == winget_uv)
    assert readers_setup._uv() == winget_uv

    pkg_dir = tmp_path / "Microsoft" / "WinGet" / "Packages" / "astral-sh.uv-x86_64"
    pkg_dir.mkdir(parents=True)
    pkg_uv = pkg_dir / "uv.exe"
    pkg_uv.write_bytes(b"")
    monkeypatch.setattr(readers_setup.os.path, "isfile", lambda p: p == str(pkg_uv))
    assert readers_setup._uv() == str(pkg_uv)

    monkeypatch.setattr(readers_setup, "_HW", {})
    monkeypatch.setattr(readers_setup.shutil, "which", lambda name: None)
    monkeypatch.setattr(readers_setup.sys, "platform", "darwin")
    monkeypatch.setattr(readers_setup.platform, "machine", lambda: "x86_64")
    hw = readers_setup.hardware()
    assert hw["supported"] is False
    assert "Intel Macs" in hw["unsupported_reason"]

    monkeypatch.setattr(readers, "mode", lambda: "local")
    assert setup._readers_wanted() is False

    with pytest.raises(RuntimeError, match="Intel Macs"):
        readers_setup._make_env()


def test_schedule_macos_plist_and_bootout(monkeypatch):
    sched_path = os.path.join(ROOT, "tools", "schedule.py")
    spec = importlib.util.spec_from_file_location("kaiju_schedule_test", sched_path)
    sched = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sched)

    monkeypatch.setattr(sched, "HOME", "/Users/A & B/kaiju")
    plist_xml = sched._plist(
        "org.kaiju.snapshot",
        ["/Users/A & B/kaiju/.venv/bin/python", "-m", "kaiju.jobs", "snapshot"],
        [{"Hour": 19, "Minute": 0}],
        True,
        "/Users/A & B/kaiju-data/logs/snapshot.log",
    )
    parsed = plistlib.loads(plist_xml.encode("utf-8"))
    assert parsed["WorkingDirectory"] == "/Users/A & B/kaiju"
    assert "/opt/homebrew/bin" in parsed["EnvironmentVariables"]["PATH"]
    assert parsed["StandardErrorPath"] == "/Users/A & B/kaiju-data/logs/snapshot.log"

    cmds = []
    monkeypatch.setattr(sched, "wanted", lambda: {"snapshot": sched.WHEN["snapshot"]})
    monkeypatch.setattr(sched, "_write", lambda *a, **kw: None)
    monkeypatch.setattr(sched, "_run", lambda cmd, dry: cmds.append(cmd))
    monkeypatch.setattr(sched.os, "getuid", lambda: 501, raising=False)
    sched.macos("install", dry=True)

    launchctl_ops = [c[1] for c in cmds if c and c[0] == "launchctl"]
    assert launchctl_ops == ["bootout", "bootstrap"]
