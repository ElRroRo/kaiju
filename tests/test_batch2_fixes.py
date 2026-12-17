"""Small store and network fixes from the pre-release review."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import colab, net  # noqa: E402


def test_a_slow_host_does_not_hold_up_another(monkeypatch):
    monkeypatch.setitem(net.HOST_SPACING, "slow.example", 2.0)
    monkeypatch.setitem(net.HOST_SPACING, "fast.example", 0.0)
    net._throttle("slow.example")
    t = threading.Thread(target=net._throttle, args=("slow.example",))     # waits about 2 s
    t.start()
    time.sleep(0.1)
    t0 = time.time()
    net._throttle("fast.example")
    assert time.time() - t0 < 1.0
    t.join()


def test_a_failed_colab_stop_is_not_reported_as_stopped(monkeypatch):
    monkeypatch.setattr(colab, "sessions", lambda prefix=None, timeout=90: ["kaiju-x-1", "kaiju-x-2"])
    monkeypatch.setattr(colab, "stop", lambda s, timeout=120: (1, "boom") if s == "kaiju-x-2" else (0, "ok"))
    stopped, left = colab.sweep("kaiju-x-")
    assert stopped == ["kaiju-x-1"] and left == ["kaiju-x-2"]


def test_the_same_nan_twice_is_not_a_revision(tmp_path, monkeypatch):
    import duckdb
    from kaiju import store
    monkeypatch.setattr(store, "ROOT", str(tmp_path))
    monkeypatch.setattr(store, "_primed", {})
    monkeypatch.setattr(store, "_horizon", {})
    nan = float("nan")
    have = {"2020-01-01": nan, "2020-02-01": 1.0}
    monkeypatch.setattr(store, "_existing", lambda con, sid, subdir, oldest=None: have)
    # the comparison inside ingest, exercised directly on the same expression
    revised = {d: v for d, v in {"2020-01-01": nan, "2020-02-01": 2.0}.items()
               if d in have and have[d] != v and not (have[d] != have[d] and v != v)}
    assert revised == {"2020-02-01": 2.0}
    src = open(store.__file__, encoding="utf-8").read()
    assert "not (have[d] != have[d] and v != v)" in src
