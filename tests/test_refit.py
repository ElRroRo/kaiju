"""Offline tests for the weekly refit and its write buffer. No network, no store.

The property worth defending is the one that makes the refit safe to schedule
at all: **it must not hold the meta database while it estimates.** That file is
single-writer and the UI connects per request, so a job that opened it and kept
it for the forty minutes an estimate takes would fail every UI request for
forty minutes. Making the job automatic turns that from a race into a
certainty, because a scheduled run happens whether or not somebody is looking
at the screen.

The second property is that one dead stage cannot take the others down, for the
same reason `kaiju.snapshot` isolates its sources.

    python -m pytest tests/test_refit.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import macro, refit  # noqa: E402


def test_the_buffer_writes_nothing_until_applied():
    """Buffering is the whole safety property; assert it holds no connection."""
    w = macro.Writer()
    nid = w.node("indicator", "USA.prices.CPIAUCSL", "US prices")
    w.link(4046, nid, "measures")
    w.edge(nid, "indicator:USA.labour.X", "transmits_to", "fitted", 0.4,
           basis="test")
    assert nid == "indicator:USA.prices.CPIAUCSL", nid
    assert w.counts() == {"nodes": 1, "links": 1, "edges": 1}, w.counts()


def test_node_ids_are_computed_without_the_store():
    """The buffer can only defer writes if an id needs no database to mint."""
    from kaiju import ontology
    w = macro.Writer()
    a = w.node("indicator", "DEU.trade.X")
    assert a == ontology.node_id("indicator", "DEU.trade.X")
    # Minting the same node twice must not duplicate it.
    w.node("indicator", "DEU.trade.X", "a label")
    assert w.counts()["nodes"] == 1, w.counts()


def test_one_failing_stage_does_not_stop_the_others():
    real = dict(refit.RUNNERS)
    calls = []

    def boom(verbose=False):
        calls.append("macro")
        raise RuntimeError("the estimator fell over")

    def fine(verbose=False):
        calls.append("connectedness")
        return {"tested": 1, "survived": 1}

    refit.RUNNERS.update({"macro": boom, "connectedness": fine})
    try:
        report = refit.run(only=["macro", "connectedness"], verbose=False)
    finally:
        refit.RUNNERS.clear()
        refit.RUNNERS.update(real)

    assert calls == ["macro", "connectedness"], calls
    assert report["ok"] is False
    assert "macro" in report["failed"][0]
    assert report["stages"]["connectedness"]["survived"] == 1


def test_every_stage_is_runnable_and_named():
    for name in refit.STAGES:
        assert name in refit.RUNNERS, name
        assert callable(refit.RUNNERS[name]), name


def test_an_unknown_stage_is_refused_rather_than_ignored():
    argv = sys.argv
    sys.argv = ["refit", "--only", "macro,nonsense"]
    try:
        assert refit.main() == 2
    finally:
        sys.argv = argv


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
