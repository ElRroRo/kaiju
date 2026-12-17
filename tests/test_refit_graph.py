"""The refit's graph stage: attachment every week, the FIGARO build until it has finished once."""
import json
import os

from kaiju import refit


class _Con:
    def __init__(self, n):
        self.n = n

    def execute(self, *a):
        return self

    def fetchone(self):
        return (self.n,)

    def close(self):
        pass


def _setup(monkeypatch, tmp_path, n_edges, fail_io=False):
    from kaiju import ontology, store
    calls = []

    def tool(name, timeout):
        calls.append(name)
        if fail_io and name == "build_io_edges.py":
            raise RuntimeError("build_io_edges.py exited 1: cut off")
        return ["ok"]
    monkeypatch.setattr(refit, "_tool", tool)
    monkeypatch.setattr(store, "ROOT", str(tmp_path))
    monkeypatch.setattr(ontology, "connect", lambda: _Con(n_edges))
    return calls


def test_a_new_store_builds_the_io_table_once(monkeypatch, tmp_path):
    calls = _setup(monkeypatch, tmp_path, 0)
    refit._graph()
    assert calls == ["link_series_to_nodes.py", "build_io_edges.py"]
    assert os.path.exists(tmp_path / "io_build.json")
    calls.clear()
    refit._graph()
    assert calls == ["link_series_to_nodes.py"]


def test_an_interrupted_build_is_retried_next_week(monkeypatch, tmp_path):
    calls = _setup(monkeypatch, tmp_path, 18000, fail_io=True)
    try:
        refit._graph()
    except RuntimeError:
        pass
    assert not os.path.exists(tmp_path / "io_build.json")
    calls2 = _setup(monkeypatch, tmp_path, 18000)
    refit._graph()
    assert calls2 == ["link_series_to_nodes.py", "build_io_edges.py"]


def test_a_store_built_by_hand_is_kept(monkeypatch, tmp_path):
    calls = _setup(monkeypatch, tmp_path, 55217)
    out = refit._graph()
    assert calls == ["link_series_to_nodes.py"]
    assert "55217" in out["io"]
    assert json.load(open(tmp_path / "io_build.json"))["note"].startswith("kept")


def test_setup_reads_the_refit_failures():
    from kaiju import setup
    few = "=== refit completed WITH FAILURES ===\n\nfailed stages:\n  shocks: no shock series\n  connectedness: too few\n"
    r = setup.parse_refit(few, 1)
    assert r["state"] == "done" and "shocks" in r["why"] and "connectedness" in r["why"]
    assert setup.parse_refit("=== refit complete ===\n", 0) == {"state": "done"}
    assert setup.parse_refit("\nfailed stages:\n  graph: build_io_edges.py exited 1: x\n", 1)["state"] == "failed"
    assert setup.parse_refit("Traceback", 1)["state"] == "failed"
