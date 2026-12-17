"""Where an install finds its screens, manual, tools and settings, and the `kaiju` command."""
import os

from kaiju import cli, paths, settings


def test_a_checkout_finds_everything_beside_the_package():
    assert paths.home() == paths.CHECKOUT and paths.is_checkout()
    assert os.path.isfile(os.path.join(paths.static(), "date.html"))
    assert os.path.isfile(os.path.join(paths.manual(), "00-start.md"))
    assert os.path.isfile(paths.tool("schedule.py"))


def test_a_wheel_install_finds_share_and_keeps_settings_out_of_the_code(tmp_path, monkeypatch):
    share = tmp_path / "prefix" / "share" / "kaiju-macro"
    (share / "static").mkdir(parents=True)
    monkeypatch.setattr(paths, "CHECKOUT", str(tmp_path / "site-packages"))
    monkeypatch.setattr(paths.sysconfig, "get_path", lambda name: str(tmp_path / "prefix"))
    assert paths.home() == str(share)
    monkeypatch.setattr(settings, "ROOT", str(tmp_path / "site-packages"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(paths.sys, "platform", "linux")
    assert settings._default_path() == str(tmp_path / "config" / "kaiju" / "kaiju.local.json")


def test_the_command_routes_to_jobs_and_schedule(monkeypatch, capsys):
    from kaiju import jobs
    seen = []
    monkeypatch.setattr(jobs, "main", lambda argv: seen.append(("jobs", argv)) or 0)
    monkeypatch.setattr(cli, "_schedule", lambda argv: seen.append(("schedule", argv)) or 0)
    assert cli.main(["jobs", "list"]) == 0 and cli.main(["schedule", "status"]) == 0
    assert seen == [("jobs", ["list"]), ("schedule", ["status"])]
    assert cli.main(["--help"]) == 0 and cli.main(["nonsense"]) == 2
    assert "kaiju schedule install" in capsys.readouterr().out


def test_without_the_finviz_screener_the_company_list_and_job_carry_on(monkeypatch):
    import sys
    from kaiju import companies, jobs
    import kaiju
    monkeypatch.setitem(sys.modules, "kaiju.finviz_screener", None)      # as in the public copy: not installed
    monkeypatch.delattr(kaiju, "finviz_screener", raising=False)          # an earlier test may have imported it
    monkeypatch.setattr(jobs, "_finviz_on", lambda: True)
    import importlib.util
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name, *a, **k: None if name == "kaiju.finviz_screener" else real(name, *a, **k))
    assert companies.finviz_table() == {}
    assert jobs._screener_on() is False
