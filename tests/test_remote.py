"""kaiju.remote against a fake `colab` CLI: the logic, never proof that Colab works.

A script named `colab` on PATH in a temp directory plays the CLI. It keeps its sessions and
counters in files, behaves as the scenario says (allocation failures, an expired sign-in, a VM that
dies, a source that fails) and, on `exec`, writes real dumped series so the REAL
`colab_series.replay` stores them in a temporary store. KAIJU_DATA points at a temp directory;
nothing here touches ~/kaiju-data or the network.

Pure ASCII by project convention.
"""

import json
import os
import stat
import sys

import pytest

# the stand-in colab CLI below is a script run through its #! line, which Windows cannot run; the Colab route is
# Linux and macOS only (kaiju.jobs does not schedule it on Windows)
pytestmark = pytest.mark.skipif(os.name == "nt", reason="the Colab route is Linux and macOS only")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests import _tmproot                                       # noqa: E402

from kaiju import registry, remote, snapshot, store               # noqa: E402


@pytest.fixture(autouse=True)
def _colab_route_on():
    # these tests are about the Colab route itself, which an install turns on in its settings (the owner's does)
    was = bool(registry.COLAB_ROUTE)
    registry.set_colab_route(True)
    yield
    registry.set_colab_route(was)


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET = "GFW-SECRET-TOKEN-0123456789"

FAKE = r'''#!__PY__
import json, os, sys, tarfile, datetime
sys.path.insert(0, "__REPO__")
D = os.environ["FAKE_COLAB_DIR"]
def rd(n, default):
    try: return json.load(open(os.path.join(D, n)))
    except Exception: return default
def wr(n, v): json.dump(v, open(os.path.join(D, n), "w"))
sc, st = rd("scenario.json", {}), rd("state.json", {"sessions": None, "calls": [], "count": {}})
if st["sessions"] is None: st["sessions"] = list(sc.get("sessions", []))
args = sys.argv[1:]
st["calls"].append(args)
cmd = args[0]
def nxt(key):
    n = st["count"].get(key, 0); st["count"][key] = n + 1
    seq = sc.get(key, [])
    return seq[n] if n < len(seq) else "ok"
def done(code=0, out=""):
    wr("state.json", st)
    print(out); sys.exit(code)
def sname(): return args[args.index("-s") + 1]
if cmd == "usage":
    if sc.get("usage_auth"): done(1, "Error 401 Unauthorized")
    done(0, "Current balance: %s compute units\nUsage rate: 0.00/hr" % sc.get("balance", 100.0))
if cmd == "sessions":
    if not st["sessions"]: done(0, "[colab] No active sessions found on server.")
    done(0, "\n".join("[%s] gpu-x | Hardware: CPU" % n for n in st["sessions"]))
if cmd == "new":
    r = nxt("new")
    if r != "ok": done(1, r)
    st["sessions"].append(sname()); done(0, "[colab] Session READY.")
if cmd == "stop":
    if sname() in st["sessions"]: st["sessions"].remove(sname())
    done(0, "[colab] Session terminated.")
if cmd == "install": done(0, "Installation Complete")
if cmd == "upload":
    local, remote_path = args[3], args[4]
    if remote_path.endswith("job.json"): open(os.path.join(D, "job.json"), "w").write(open(local).read())
    if remote_path.endswith("keys.json"):
        wr("keys_seen.json", json.load(open(local))); st["keys_mode"] = oct(os.stat(local).st_mode & 0o777)
    if remote_path.endswith("kaiju.tgz"):
        with tarfile.open(local) as t: st["bundle_has_remote"] = any(n == "kaiju/remote.py" for n in t.getnames())
    done(0, "uploaded")
if cmd == "exec":
    r = nxt("exec")
    if r == "auth": done(1, "Please enter the authorization code")
    if r == "die": done(1, "Kernel died: the VM was lost")
    from kaiju import colab_series
    from kaiju.adapters import Series
    job = json.load(open(os.path.join(D, "job.json")))
    out = os.path.join(D, "vm_out"); os.makedirs(out, exist_ok=True)
    lines = []
    for item in job["sources"]:
        s = item["source"]
        failing = s in sc.get("failing_sources", []) or (s in sc.get("fail_once", []) and st["count"].get("exec", 0) == 1)
        if failing:
            lines.append("FAILED " + json.dumps({"source": s, "error": "HTTPError: 500 for " + os.environ.get("X", "") + "token=" + sc.get("leak", "")}))
            continue
        d = datetime.date(2026, 1, 1)
        n, obs = colab_series.dump([Series("FAKE_%s_A" % s, {d: 1.0, d + datetime.timedelta(days=1): 2.0}, title="a", unit="x", freq="D"),
                                    Series("FAKE_%s_B" % s, {d: 5.0}, title="b", unit="x", freq="D")], os.path.join(out, s + ".jsonl"))
        lines.append("RESULT " + json.dumps({"source": s, "series": n, "observations": obs, "notes": [], "seconds": 0.1}))
    with tarfile.open(os.path.join(D, "out.tgz"), "w:gz") as t:
        for f in os.listdir(out): t.add(os.path.join(out, f), arcname=f)
    for f in os.listdir(out): os.remove(os.path.join(out, f))
    done(0, "\n".join(lines) + "\nPACKED 1")
if cmd == "download":
    import shutil
    shutil.copy(os.path.join(D, "out.tgz"), args[4]); done(0, "downloaded")
done(0, "")
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    d = tmp_path / "fake"
    d.mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "colab"
    exe.write_text(FAKE.replace("__PY__", sys.executable).replace("__REPO__", REPO))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKE_COLAB_DIR", str(d))
    root = _tmproot.use(str(tmp_path / "data"))
    monkeypatch.setattr(remote, "network_up", lambda: True)
    monkeypatch.setattr("kaiju.settings.keys", lambda: {"gfw": SECRET})
    monkeypatch.setattr("kaiju.settings.source_enabled", lambda s: True)    # switched on, as an install using the route has
    # a snapshot-like source disabled by settings must not matter: replay names the source
    class F:
        dir, data = d, root

        def scenario(self, **kw):
            (d / "scenario.json").write_text(json.dumps(kw))

        def state(self):
            return json.loads((d / "state.json").read_text())

        def calls(self, name):
            return [c for c in self.state()["calls"] if c[0] == name]
    return F()


def _state(fake):
    return remote.load_state()


def _stored(source):
    con = store.connect()
    try:
        return con.execute("SELECT count(*) FROM series WHERE source=?", [source]).fetchone()[0]
    finally:
        con.close()


def test_success_stores_all_three_sources_and_cleans_up(fake, capsys):
    fake.scenario(balance=100.0)
    code = remote.run(delays=(0, 0), sleep=lambda s: None)
    out = capsys.readouterr().out
    assert code == 0, out
    st = _state(fake)
    for s in ("gfw", "polymarket", "kalshi"):
        rec = st["sources"][s]
        assert rec["last_success"] and rec["error"] is None
        assert (rec["series"], rec["observations"]) == (2, 3)
        assert _stored(s) == 2
    assert fake.state()["sessions"] == []                      # nothing left running
    assert len(fake.calls("new")) == 1 and "--gpu" not in fake.calls("new")[0]      # one CPU session
    assert st["run"]["status"] == "ok" and st["run"]["balance_before"] == 100.0
    assert fake.state()["bundle_has_remote"] is True            # the bundle came from this checkout


def test_key_goes_to_the_vm_as_a_private_file_and_is_never_printed_or_stored(fake, capsys):
    fake.scenario(failing_sources=["gfw"], leak=SECRET)
    remote.run(delays=(), sleep=lambda s: None)
    shown = capsys.readouterr().out
    assert json.loads((fake.dir / "keys_seen.json").read_text()) == {"KAIJU_GFW": SECRET}
    assert fake.state()["keys_mode"] == "0o600"
    assert SECRET not in shown
    assert SECRET not in open(remote.state_path()).read()
    for name in os.listdir(os.path.join(fake.data, "logs")):
        assert SECRET not in open(os.path.join(fake.data, "logs", name)).read()


def test_one_adapter_failing_does_not_lose_the_others(fake):
    fake.scenario(failing_sources=["kalshi"])
    code = remote.run(delays=(0,), sleep=lambda s: None)
    st = _state(fake)
    assert code == 1
    assert st["sources"]["gfw"]["last_success"] and st["sources"]["polymarket"]["last_success"]
    assert _stored("gfw") == 2 and _stored("polymarket") == 2 and _stored("kalshi") == 0
    k = st["sources"]["kalshi"]
    assert k["kind"] == "source" and "HTTPError" in k["error"] and k["consecutive_failures"] == 1
    assert k["last_success"] is None
    assert st["run"]["attempts"] == 2           # the failing source was retried later, the others not
    assert len(fake.calls("new")) == 2
    assert fake.state()["sessions"] == []


def test_source_failing_once_is_retried_and_stored(fake):
    fake.scenario(fail_once=["polymarket"])
    code = remote.run(delays=(0,), sleep=lambda s: None)
    assert code == 0
    assert _state(fake)["sources"]["polymarket"]["error"] is None and _stored("polymarket") == 2


def test_session_creation_fails_then_recovers_on_retry(fake):
    fake.scenario(new=["400 no allocation available", "ok"])
    slept = []
    code = remote.run(delays=(600, 5400), sleep=slept.append)
    assert code == 0
    assert slept == [600]                       # one back-off, then it worked
    assert _state(fake)["run"]["attempts"] == 2
    assert all(_stored(s) == 2 for s in ("gfw", "polymarket", "kalshi"))


def test_creation_failing_every_attempt_is_a_transient_failure_not_a_crash(fake):
    fake.scenario(new=["400 no allocation"] * 5)
    code = remote.run(delays=(1, 2), sleep=lambda s: None)
    st = _state(fake)
    assert code == 1
    assert st["sources"]["kalshi"]["kind"] == "transient" and "no allocation" in st["sources"]["kalshi"]["error"]
    assert st["run"]["attempts"] == 3


def test_expired_token_is_reported_once_with_no_retry_storm(fake, capsys):
    fake.scenario(usage_auth=True)
    slept = []
    code = remote.run(delays=(600, 5400), sleep=slept.append)
    st = _state(fake)
    assert code == 2 and slept == []
    for s in ("gfw", "polymarket", "kalshi"):
        assert st["sources"][s]["kind"] == "auth"
        assert "colab sessions" in st["sources"][s]["owner_action"]
    assert fake.calls("new") == []
    assert "sign-in" in st["run"]["message"]


def test_no_network_is_waited_for_and_never_called_an_expired_sign_in(fake, monkeypatch):
    monkeypatch.setattr(remote, "network_up", lambda: False)
    fake.scenario(usage_auth=True)
    slept = []
    assert remote.run(delays=(), sleep=slept.append) == 1
    assert len(slept) == remote.NETWORK_TRIES - 1
    rec = _state(fake)["sources"]["gfw"]
    assert rec["kind"] == "transient" and "no network" in rec["error"] and "sign in" not in rec["owner_action"]
    assert fake.calls("new") == []                      # no session was asked for


def test_a_network_that_comes_back_is_used(fake, monkeypatch):
    seen = []
    monkeypatch.setattr(remote, "network_up", lambda: seen.append(1) or len(seen) > 2)
    fake.scenario()
    slept = []
    assert remote.run(delays=(), sleep=slept.append) == 0 and slept == [remote.NETWORK_PAUSE] * 2


def test_a_name_that_will_not_resolve_is_not_an_expired_sign_in():
    assert remote.classify("NameResolutionError ... Enter the authorization code") == "transient"


def test_token_expiring_mid_run_stops_retrying(fake):
    fake.scenario(exec=["auth"])
    slept = []
    code = remote.run(delays=(600, 5400), sleep=slept.append)
    assert code == 2 and slept == []
    assert _state(fake)["sources"]["gfw"]["kind"] == "auth"
    assert fake.state()["sessions"] == []        # the session it made was stopped anyway


def test_vm_dying_mid_run_is_retried_on_a_fresh_vm(fake):
    fake.scenario(exec=["die", "ok"])
    code = remote.run(delays=(0, 0), sleep=lambda s: None)
    assert code == 0
    assert len(fake.calls("new")) == 2 and fake.state()["sessions"] == []
    assert all(_stored(s) == 2 for s in ("gfw", "polymarket", "kalshi"))


def test_leftover_kaiju_session_is_stopped_and_other_sessions_are_left_alone(fake):
    fake.scenario(sessions=["kaiju-remote-old123", "kaiju-terms-ea97eb", "mso-20261105-151418-4d5b7e", "my-kaiju-notes"])
    code = remote.run(delays=(), sleep=lambda s: None)
    assert code == 0
    assert fake.state()["sessions"] == ["kaiju-terms-ea97eb", "mso-20261105-151418-4d5b7e", "my-kaiju-notes"]
    stops = [c[c.index("-s") + 1] for c in fake.calls("stop")]
    assert stops.count("kaiju-remote-old123") == 1 and "mso-20261105-151418-4d5b7e" not in stops
    assert "kaiju-terms-ea97eb" not in stops           # another Kaiju driver's session is not ours
    assert _state(fake)["run"]["leftover_sessions_stopped"] == ["kaiju-remote-old123"]


def test_low_balance_refuses_the_run(fake):
    fake.scenario(balance=12.5)
    code = remote.run(delays=(0,), sleep=lambda s: None)
    st = _state(fake)
    assert code == 2 and fake.calls("new") == []
    assert st["run"]["status"] == "refused" and "12.50" in st["run"]["message"]
    assert st["sources"]["gfw"]["kind"] == "units" and "nothing is bought" in st["sources"]["gfw"]["owner_action"]


def test_missing_key_skips_that_source_and_runs_the_rest(fake, monkeypatch):
    monkeypatch.setattr("kaiju.settings.keys", lambda: {})
    monkeypatch.delenv("KAIJU_GFW", raising=False)
    fake.scenario()
    code = remote.run(delays=(), sleep=lambda s: None)
    st = _state(fake)
    assert code == 2
    assert st["sources"]["gfw"]["kind"] == "key" and "keys.gfw" in st["sources"]["gfw"]["owner_action"]
    assert st["sources"]["kalshi"]["last_success"]
    assert not (fake.dir / "keys_seen.json").exists()


def test_snapshot_skips_routed_sources_and_reports_the_last_success(fake, monkeypatch, capsys):
    fake.scenario()
    assert remote.run(delays=()) == 0                     # fills remote_state.json
    called = []
    from kaiju import adapters
    adapters.load_all()
    for sid in registry.colab_routed():
        monkeypatch.setitem(adapters.ADAPTERS, sid, lambda ctx, sid=sid: called.append(sid) or [])
    con, results, errors, skipped, stale, unchanged, notes, _transient = snapshot.run(only=["gfw", "polymarket", "kalshi"])
    assert called == [] and errors == [] and stale == []
    text = dict(notes)
    for sid in ("gfw", "polymarket", "kalshi"):
        assert text[sid].startswith("fetched on Colab, last success 20")
    # a routed source that last succeeded too long ago is overdue (stale), still not an error
    st = remote.load_state()
    st["sources"]["kalshi"]["last_success"] = "2020-01-01T00:00:00+00:00"
    remote.save_state(st)
    _, _, errors, _, stale, _, notes, _ = snapshot.run(only=["kalshi"])
    assert errors == [] and stale and stale[0][0] == "kalshi"


def test_snapshot_repeats_a_problem_the_remote_job_could_not_heal(fake):
    fake.scenario(usage_auth=True)
    remote.run(delays=(), sleep=lambda s: None)
    _, _, errors, _, _, _, notes, _ = snapshot.run(only=["gfw"])
    assert errors == []
    joined = " ".join(t for _, t in notes)
    assert "colab sessions" in joined and "no successful remote run recorded" in joined


def test_routed_sources_are_declared_in_the_registry():
    assert registry.colab_routed() == ["gfw", "kalshi", "polymarket", "usda_mpr"]
    assert all(registry.SOURCES[s]["route"] == "colab" for s in registry.colab_routed())
    assert remote.classify("HTTP 401 Unauthorized") == "auth"
    assert remote.classify("insufficient compute units") == "units"
    assert remote.classify("timed out") == "transient"


def test_a_source_switched_off_in_settings_is_not_fetched(monkeypatch, capsys):
    from kaiju import remote, settings
    monkeypatch.setattr(settings, "source_enabled", lambda s: s != "kalshi")
    called = {}
    def fake_round(sources, *a, **k):
        called["sources"] = list(sources)
        raise SystemExit(0)
    monkeypatch.setattr(remote, "_attempt", fake_round, raising=False)
    try:
        remote.run(only=None, delays=(), sleep=lambda s: None, floor=-1)
    except SystemExit:
        pass
    except Exception:
        pass
    assert "switched off in settings, not fetched: kalshi" in capsys.readouterr().out
