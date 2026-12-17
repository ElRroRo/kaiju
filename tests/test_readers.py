"""Kaiju's own readers (kaiju/readers.py, kaiju/reader_worker.py): the modes, the settings, and the local worker run
for real against a stand-in `laya` and `torch`, so no graphics card, model or network is needed. Pure ASCII."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from kaiju import readers, settings

FAKE_AGENT = r'''
import json, os

class _Model:
    def half(self):
        os.environ["FAKE_HALF"] = "1"
        return self


class Agent:
    def __init__(self, path, device=None, token=None, subfolder=None):
        self.path, self.device, self.model = path, device, _Model()
        log = os.environ.get("FAKE_LOADS")
        if log:
            with open(log, "a") as f:
                f.write(os.path.basename(path) + "\n")

    def system_one(self, state, questions):
        if os.environ.get("FAKE_FD1"):
            os.write(1, b"7")                   # what a C library printing to stdout would do, mid-read
        (qid, q), = questions.items()
        text = json.dumps(state, sort_keys=True)
        marker = os.environ.get("FAKE_MARKER")
        if "CRASH_ONCE" in text and marker and not os.path.exists(marker):
            open(marker, "w").close()
            os._exit(3)
        if "FAIL" in text:
            raise RuntimeError("fake model failure")
        p = 0.9 if "cyber" in text else 0.1
        if os.path.basename(self.path) == "typed-decisions":
            p = p / 2
        return {"answers": {qid: {"noul": p}}}
'''

FAKE_TORCH = '''
class _Cuda:
    @staticmethod
    def is_available():
        return False

cuda = _Cuda()

class backends:
    pass
'''


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    for v in ("KAIJU_READER_8K_URL", "KAIJU_READER_SG_URL", "KAIJU_READERS_MODE", "KAIJU_READERS_PYTHON",
              "KAIJU_MODELS_DIR", "KAIJU_READERS_DEVICE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("KAIJU_READERS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "PATH", str(tmp_path / "kaiju.local.json"))
    settings._cache["mtime"] = None
    yield
    readers.shutdown()
    settings._cache["mtime"] = None


@pytest.fixture
def local(tmp_path, monkeypatch):
    fake = tmp_path / "fake"
    (fake / "laya").mkdir(parents=True)
    (fake / "laya" / "__init__.py").write_text("")
    (fake / "laya" / "agent.py").write_text(FAKE_AGENT)
    (fake / "torch").mkdir()
    (fake / "torch" / "__init__.py").write_text(FAKE_TORCH)
    models = tmp_path / "models"
    for sub in ("kaiju-distill-1", os.path.join("typed-decisions", "typed-decisions")):
        (models / sub).mkdir(parents=True)
        (models / sub / "model.safetensors").write_text("")
    monkeypatch.setenv("PYTHONPATH", str(fake))
    monkeypatch.setenv("KAIJU_READERS_PYTHON", sys.executable)
    monkeypatch.setenv("KAIJU_MODELS_DIR", str(models))
    monkeypatch.setenv("KAIJU_READERS_MODE", "local")
    monkeypatch.setenv("FAKE_LOADS", str(tmp_path / "loads.txt"))
    monkeypatch.setenv("FAKE_MARKER", str(tmp_path / "crashed"))
    monkeypatch.setattr(readers, "DRAIN_S", 0.0)
    return tmp_path


ITEMS = [("a", {"text": "a cyber attack on the company"}), ("b", {"text": "the annual meeting is on May 15"})]


def test_truncate_state_is_laya_serves():
    from kaiju import reader_worker as w
    assert w.truncate_state({"text": "short", "id": "x"}) == ({"text": "short", "id": "x"}, False)
    long = "y" * 3000
    out, cut = w.truncate_state({"ticker": "ABC", "text": long})
    assert cut and out["ticker"] == "ABC" and out["text"] == long[:2600 - 3] + " [...truncated]"
    out, cut = w.truncate_state({"a": "z" * 2570, "b": "w" * 2700})         # 30 left: under 41, the field is dropped
    assert cut and out == {"a": "z" * 2570, "b": ""}


def test_the_mode_comes_from_the_environment_then_settings_and_is_local_when_never_chosen(monkeypatch):
    assert readers.mode() == "local"
    settings.save({"readers": {"mode": "off"}})
    assert readers.mode() == "off"
    monkeypatch.setenv("KAIJU_READERS_MODE", "local")
    assert readers.mode() == "local"
    monkeypatch.delenv("KAIJU_READERS_MODE")
    monkeypatch.setenv("KAIJU_READER_8K_URL", "http://127.0.0.1:9")
    assert readers.mode() == "http"


def test_the_readers_block_merges_key_by_key_and_refuses_unknown_values():
    settings.save({"readers": {"mode": "local", "device": "cpu"}})
    settings.save({"readers": {"mode": "off"}})
    assert settings.load()["readers"] == {"mode": "off", "device": "cpu"}
    settings.save({"readers": {"device": ""}})
    assert settings.load()["readers"] == {"mode": "off"}
    with pytest.raises(ValueError):
        settings.save({"readers": {"mode": "hub"}})
    with pytest.raises(ValueError):
        settings.save({"readers": {"device": "tpu"}})


def test_off_starts_nothing_and_says_why(monkeypatch):
    settings.save({"readers": {"mode": "off"}})
    monkeypatch.setattr(readers.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("started")))
    assert readers.expected_checkpoint("8k") is None and "off" in readers.why_unavailable()
    with pytest.raises(readers.ReaderUnavailable, match="off"):
        readers.decide_noul("8k", ITEMS, "Q?", "serious")
    assert readers.decide_noul("8k", [], "Q?", "serious") == ({}, "kaiju-distill-1")


def test_local_without_an_install_is_not_offered(monkeypatch, tmp_path):
    monkeypatch.setenv("KAIJU_READERS_MODE", "local")
    monkeypatch.setenv("KAIJU_READERS_PYTHON", str(tmp_path / "no-such-python"))
    assert readers.expected_checkpoint("8k") is None and "not installed" in readers.why_unavailable()
    with pytest.raises(readers.ReaderUnavailable, match="not installed"):
        readers.decide_noul("8k", ITEMS, "Q?", "serious")


def test_checking_the_checkpoint_never_starts_a_reader(local, monkeypatch):
    monkeypatch.setattr(readers.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("started")))
    assert readers.expected_checkpoint("8k") == "kaiju-distill-1"
    assert readers.expected_checkpoint("smallgroup") == "typed-decisions"


def test_local_reads_both_and_stops_once_nothing_is_reading(local):
    got, cp = readers.decide_noul("8k", ITEMS, "Is it serious?", "serious")
    assert got == {"a": 0.9, "b": 0.1} and cp == "kaiju-distill-1"
    for _ in range(50):                        # DRAIN_S is 0 here: stopped as the call returns
        if readers._LOCAL._proc is None:
            break
        time.sleep(0.05)
    assert readers._LOCAL._proc is None and readers.status()["state"] == "idle"
    got, cp = readers.decide_noul("smallgroup", ITEMS, "Same news?", "news")
    assert got == {"a": 0.45, "b": 0.05} and cp == "typed-decisions"


def test_one_process_serves_a_whole_scope_and_one_model_at_a_time_on_a_small_card(local):
    with readers.session_scope():
        readers.decide_noul("8k", ITEMS, "Q?", "serious")
        pid = readers._LOCAL._proc.pid
        readers.decide_noul("smallgroup", ITEMS, "Q?", "news")
        readers.decide_noul("8k", ITEMS, "Q?", "serious")
        assert readers._LOCAL._proc.pid == pid
    assert readers._LOCAL._proc is None
    loads = open(local / "loads.txt").read().split()
    assert loads == ["kaiju-distill-1", "typed-decisions", "kaiju-distill-1"]     # CPU: the other one unloaded first


def test_a_drain_keeps_the_reader_up_for_the_next_day(local, monkeypatch):
    monkeypatch.setattr(readers, "DRAIN_S", 0.5)
    readers.decide_noul("8k", ITEMS, "Q?", "serious")
    pid = readers._LOCAL._proc.pid
    readers.decide_noul("8k", ITEMS[:1], "Q?", "serious")              # within the drain: the same process
    assert readers._LOCAL._proc.pid == pid
    time.sleep(1.2)
    assert readers._LOCAL._proc is None


def test_a_worker_that_dies_is_restarted_once(local):
    got, _ = readers.decide_noul("8k", [("a", {"text": "cyber CRASH_ONCE"})], "Q?", "serious")
    assert got == {"a": 0.9} and os.path.exists(local / "crashed")


def test_a_failing_model_says_so_and_the_next_call_still_works(local):
    with pytest.raises(readers.ReaderUnavailable, match="fake model failure"):
        readers.decide_noul("8k", [("a", {"text": "FAIL"})], "Q?", "serious")
    assert readers.decide_noul("8k", ITEMS, "Q?", "serious")[0] == {"a": 0.9, "b": 0.1}


def test_progress_and_chunks_on_a_busy_day(local, monkeypatch):
    monkeypatch.setattr(readers, "CHUNK", 3)
    items = [("d%d" % i, {"text": "cyber" if i % 2 else "routine"}) for i in range(8)]
    got, _ = readers.decide_noul("8k", items, "Q?", "serious")
    assert got == {"d%d" % i: (0.9 if i % 2 else 0.1) for i in range(8)}
    s = readers.status()
    assert s["mode"] == "local" and "expected_s" in s


def test_the_8k_reading_never_asks_the_hub(local, monkeypatch, tmp_path):
    import datetime as dt
    import urllib.request
    from kaiju import laya8k
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    monkeypatch.setattr(laya8k.filing_text, "texts", lambda rows, **k: ({r["doc_id"]: "cyber attack" for r in rows}, None))
    rows = [{"doc_id": "sec:1", "source": "sec_8k"}, {"doc_id": "sec:2", "source": "sec_8k"}]
    day = dt.date(2024, 1, 8)
    assert laya8k.scores(day, rows, fetch=False) == {"sec:1": 0.9, "sec:2": 0.9}
    with open(laya8k._path(day)) as f:
        assert json.load(f)["checkpoint"] == "kaiju-distill-1"
    monkeypatch.setattr(readers, "decide_noul", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read again")))
    assert laya8k.scores(day, rows, fetch=False) == {"sec:1": 0.9, "sec:2": 0.9}     # kept: nothing started


def test_a_day_read_in_part_while_the_readers_were_off_is_built_again_once_they_can_run(monkeypatch):
    from kaiju import preload
    monkeypatch.setattr(preload, "daygraph_stamp", lambda d: {"laya8k_cp": "kaiju-distill-1", "smallgroup_cp": None})
    monkeypatch.setattr(preload, "_read_envelope", lambda *a: {"read_note": "Small groups of companies were not read"})
    live = {"laya8k": None, "smallgroup": None}
    monkeypatch.setattr(preload, "_live_checkpoint", lambda name, fn: live[name])
    assert preload.load_daygraph("2026-12-08") is not None               # still off: the preloaded day stands
    live.update(laya8k="kaiju-distill-1", smallgroup="typed-decisions")
    assert preload.load_daygraph("2026-12-08") is None                   # readers on: read the day again
    monkeypatch.setattr(preload, "_read_envelope", lambda *a: {"read_note": None})
    assert preload.load_daygraph("2026-12-08") is not None


def test_the_server_stops_the_readers_when_it_stops(monkeypatch):
    from fastapi.testclient import TestClient
    from kaiju import server
    stopped = []
    monkeypatch.setattr(readers, "shutdown", lambda: stopped.append(1))
    with TestClient(server.app) as c:
        s = c.get("/api/readers/status").json()
        assert s["mode"] == "local" and s["state"] in ("idle", "stopping")     # never chosen: the default
    assert stopped == [1]


def test_setup_saves_the_reader_mode_and_refuses_what_it_does_not_know(monkeypatch):
    from fastapi.testclient import TestClient
    from kaiju import server
    c = TestClient(server.app)
    assert c.post("/api/setup", json={"readers": {"mode": "colab"}}).status_code == 403          # no header
    r = c.post("/api/setup", json={"readers": {"mode": "off"}}, headers={"X-Kaiju": "setup"})
    assert r.status_code == 200 and r.json()["readers"]["mode"] == "off" and r.json()["readers"]["chosen"]
    assert settings.load()["readers"] == {"mode": "off"}
    r = c.post("/api/setup", json={"readers": {"mode": "hub"}}, headers={"X-Kaiju": "setup"})
    assert r.status_code == 400 and settings.load()["readers"] == {"mode": "off"}
    st = c.get("/api/setup").json()["readers"]
    assert set(st) >= {"mode", "chosen", "hardware", "local", "prepare", "status"} and "colab" not in st
    assert set(st["local"]["models"]) == {"8k", "smallgroup"}


def test_the_local_install_runs_its_steps_in_order_and_stops_at_a_failure():
    from kaiju import readers_setup
    run = readers_setup._Run()
    seen = []

    def boom():
        raise RuntimeError("no network")

    run.start([("a", "first", lambda: seen.append("a")), ("b", "second", boom), ("c", "third", lambda: seen.append("c"))])
    run.thread.join(10)
    v = run.view()
    assert seen == ["a"] and v["state"] == "failed"
    assert [x["state"] for x in v["steps"]] == ["done", "failed", "skipped"] and "no network" in v["steps"][1]["why"]
    run2 = readers_setup._Run()                                    # a reload reads it back from the file
    assert run2.view()["state"] == "failed"



def test_a_drain_timer_that_was_replaced_does_not_stop_the_reader(monkeypatch):
    stopped = []
    monkeypatch.setattr(readers, "_stop_all", lambda force=False, gen=None: stopped.append(force))
    readers._TIMER[0] = object()                 # a newer drain timer is the current one
    try:
        t = threading.Thread(target=readers._drained)   # the old timer, which woke after it was cancelled
        t.start()
        t.join(5)
        assert stopped == []
    finally:
        readers._TIMER[0] = None


def test_a_stray_line_on_the_answers_pipe_is_skipped():
    import io
    import queue
    b = readers.LocalBackend()

    class P:
        stdin = io.StringIO()
    b._proc, b._lines = P(), queue.Queue()
    for line in ("42\n", "null\n", "[1]\n", json.dumps({"id": 1, "ok": True, "scores": {}}) + "\n"):
        b._lines.put(line)
    assert b._request({"cmd": "ping"}, 0, 0)["ok"] is True


def test_output_a_library_writes_straight_to_the_pipe_never_reaches_the_answers(local):
    """The stand-in model writes to file descriptor 1 with no newline, as a C library printing would: every line on the
    answers pipe must still be whole JSON (before 11 December the stray bytes were glued to the next answer)."""
    env = dict(os.environ, FAKE_FD1="1", KAIJU_MODELS_DIR=os.environ["KAIJU_MODELS_DIR"], HF_HUB_OFFLINE="1")
    req = [{"cmd": "score", "id": 1, "reader": "8k", "question": "q", "qname": "serious", "items": ITEMS},
           {"cmd": "quit", "id": 2}]
    r = subprocess.run([sys.executable, "-u", readers.WORKER], input="".join(json.dumps(x) + "\n" for x in req),
                       capture_output=True, text=True, env=env, timeout=60)
    lines = r.stdout.splitlines()
    assert lines and all(isinstance(json.loads(ln), dict) for ln in lines)
    assert json.loads(lines[-2])["scores"] == {"a": 0.9, "b": 0.1}
    assert "7" in r.stderr                       # it went to the log instead


def test_a_half_built_reader_environment_does_not_count_as_installed(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_READERS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("KAIJU_READERS_PYTHON", raising=False)
    monkeypatch.setattr(readers.importlib.util, "find_spec", lambda n: None)
    py = readers._venv_python()
    os.makedirs(os.path.dirname(py))
    open(py, "w").close()
    assert readers.local_python() is None
    with open(readers.venv_ready_file(), "w") as f:
        f.write("{}")
    assert readers.local_python() == py


def test_a_stop_decided_before_a_later_lease_is_skipped(monkeypatch):
    """The reviewer's second check, 11 December: a drain's stop that arrives after another read came and went must not stop
    the reader that read's own drain is still keeping warm."""
    calls = []

    class B:
        name = "stand-in"

        def stop(self, gen=None):
            if not readers._stale(gen):
                calls.append(gen)

        def halt(self):
            pass
    monkeypatch.setattr(readers, "_LOCAL", B())
    old = readers._GEN[0]
    with readers.session_scope(drain_s=60):          # a later read, whose drain is now pending
        pass
    try:
        readers._stop_all(gen=old)                   # the earlier drain's stop, arriving late
        assert calls == []
        readers._stop_all(gen=readers._GEN[0])       # the current drain's own stop does stop
        assert len(calls) == 1
    finally:
        if readers._TIMER[0] is not None:
            readers._TIMER[0].cancel()
            readers._TIMER[0] = None


def test_the_torch_pin_is_the_listed_version_not_the_one_torch_reports(tmp_path, monkeypatch):
    """Live on the local machine, 11 Dec: PyPI's Linux CUDA wheel is listed as 2.15.0 but reports 2.15.0+cu132, and the
    constraint written from the reported one made laya uninstallable."""
    from kaiju import readers_setup
    (tmp_path / "torch").mkdir()
    (tmp_path / "torch" / "__init__.py").write_text("__version__ = '2.15.0+cu132'\n")
    (tmp_path / "torch-2.15.0.dist-info").mkdir()
    (tmp_path / "torch-2.15.0.dist-info" / "METADATA").write_text("Metadata-Version: 2.1\nName: torch\nVersion: 2.15.0\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path / "data"))
    assert readers_setup.torch_pin(sys.executable) == "2.15.0"


def test_uv_is_found_where_start_bat_puts_it(tmp_path, monkeypatch):
    """start.bat installs %USERPROFILE%\\.local\\bin\\uv.exe and never puts it on the server's PATH."""
    from kaiju import readers_setup
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    (tmp_path / ".local" / "bin" / "uv.exe").write_text("")
    monkeypatch.setattr(readers_setup.shutil, "which", lambda name: None)
    monkeypatch.setattr(readers_setup.os.path, "expanduser", lambda p: p.replace("~", str(tmp_path), 1))
    assert os.path.normpath(readers_setup._uv()) == str(tmp_path / ".local" / "bin" / "uv.exe")


def test_an_old_settings_file_with_the_colab_mode_reads_as_local(monkeypatch):
    """The Colab mode was archived on 2026-12-17: a file that still says it loads without error and acts as local."""
    settings.save({"readers": {"mode": "local"}})
    with open(settings.PATH, encoding="utf-8") as f:
        cur = json.load(f)
    cur["readers"] = {"mode": "colab", "colab_gpu": "T4"}
    cur["cloud_nightly"] = True                                   # a removed key from the cloud nights
    with open(settings.PATH, "w", encoding="utf-8") as f:
        json.dump(cur, f)
    monkeypatch.delenv("KAIJU_READERS_MODE", raising=False)
    settings._cache["mtime"] = None
    assert settings.load()["readers"]["mode"] == "colab"          # read as stored, no error
    assert readers.mode() == "local"
    assert readers.why_unavailable() in (None, "Kaiju's readers are not installed on this computer (Setup, Filing readers).")


def test_setup_refuses_to_save_the_colab_mode():
    from fastapi.testclient import TestClient
    from kaiju import server
    c = TestClient(server.app)
    before = dict(settings.load().get("readers") or {})
    r = c.post("/api/setup", json={"readers": {"mode": "colab"}}, headers={"X-Kaiju": "setup"})
    assert r.status_code == 400
    assert dict(settings.load().get("readers") or {}) == before
    with pytest.raises(ValueError):
        settings.save({"readers": {"mode": "colab"}})
