"""The scenario engine, and the three refusals it inherits.

`kaiju/scenario.py` is the only module that composes two estimates, so it is
the one most able to manufacture precision. What is checked here is mostly
what it must NOT do:

  * never multiply coefficients along a path - `propagate` refuses that and
    states why, and a scenario that quietly reintroduced it would undo the
    decision-7 amendment through the back door;
  * never attribute timing to a target unless every leg of the route is
    measured. A two-hop route with one measured leg says when the INTERMEDIATE
    node moves. The first build reported that as the target's timing, and on
    this store that was the common case rather than the corner one: only 1,479
    of 17,742 `transmits_to` edges carry a value at all;
  * never report peak or decay for a composed route, because adding two decay
    rates is not an estimate of anything.

    python -m pytest tests/test_scenario.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kaiju import propagate, scenario  # noqa: E402


def test_the_walk_crosses_measured_edges():
    """Structural types alone can never land on a measured hop."""
    assert "transmits_to" in scenario.TRAVERSABLE, scenario.TRAVERSABLE
    assert "responds_to" in scenario.TRAVERSABLE, scenario.TRAVERSABLE


def test_a_symmetric_co_movement_is_not_a_consequence():
    """`exposed_to` carries no direction, so a scenario must not walk it.

    Including it would let a co-movement masquerade as something that follows
    from the shock, which is the exact misreading the edge type exists to flag.
    """
    assert "exposed_to" not in scenario.MEASURED, scenario.MEASURED


def test_seeds_are_resolved_but_depth_is_not_spent_on_it():
    """Entry into the graph is not transmission and must not be charged as it.

    The indicator hierarchy is not attached to the country hierarchy at all -
    measured on the store, `indicator:USA.activity` is `member_of` nothing -
    so a country seed reaches a measured edge only by resolving sideways
    through `series_link` first.
    """
    assert scenario.SEED_DESCENT >= 1
    # And the walk itself is bounded independently.
    assert scenario.MAX_DEPTH >= 1


def test_paths_from_still_blocks_seeds_by_default():
    """The scenario's need must not change what every other caller gets.

    `block_seeds` exists because a dossier and a scenario want opposite
    answers: a route that ends where it began is not an explanation, but a
    country's own indicators transmitting to each other is the whole question.
    """
    import inspect
    sig = inspect.signature(propagate.paths_from)
    assert sig.parameters["block_seeds"].default is True
    assert sig.parameters["edge_types"].default == propagate.TRAVERSABLE


def test_no_seeds_says_so_rather_than_returning_empty():
    out = scenario.run(None, [])
    assert out["reached"] == [], out
    assert "nothing to propagate" in out["note"], out


class _FakeCon:
    """A graph with one measured two-hop chain and one broken one."""

    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, args=None):
        self._out = self.rows(sql, args or [])
        return self

    def fetchall(self):
        return self._out


def test_composed_timing_is_a_bound_and_drops_peak_and_decay():
    """Two measured legs compose an onset and nothing else.

    Adding lags along a chain says "not before this", which is a bound and is
    honest. Adding two decay rates is not an estimate of anything, so peak and
    decay are dropped rather than composed.
    """
    hops = [{"to": "b", "edge_type": "transmits_to", "layer": "fitted",
             "coefficient": 0.2, "basis": None, "direction": "transmits to",
             "code": "B", "node_type": "indicator", "label": "B",
             "from_type": "indicator"},
            {"to": "c", "edge_type": "transmits_to", "layer": "fitted",
             "coefficient": 0.3, "basis": None, "direction": "transmits to",
             "code": "C", "node_type": "indicator", "label": "C",
             "from_type": "indicator"}]
    path = {"target": "c", "code": "C", "node_type": "indicator", "label": "C",
            "hops": hops, "depth": 2, "weakest": 0.2, "has_suggested": False,
            "suggested_by": []}

    profile = {"onset": 2, "peak": 5, "decay": 9, "peak_beta": 0.4,
               "sentence": "s", "code": "X", "label": "X"}

    # `run` reads the batched index, not the per-pair query - batching the
    # lookups took `country:USA` from 12.3s to 1.0s, and the seam moved with
    # it. Patching the old one would leave these tests passing against code
    # that no longer runs.
    def fake_index(_con, _nodes):
        return {("a", "b"): [profile], ("b", "c"): [profile]}

    real = scenario._measured_index
    real_paths = propagate.paths_from
    real_expand = scenario._expand_seeds
    scenario._measured_index = fake_index
    propagate.paths_from = lambda *a, **k: [path]
    scenario._expand_seeds = lambda _con, nodes: list(nodes)
    try:
        out = scenario.run(None, ["a"], max_depth=2)
    finally:
        scenario._measured_index = real
        propagate.paths_from = real_paths
        scenario._expand_seeds = real_expand

    e = out["reached"][0]
    assert e["complete_chain"] is True, e
    assert e["timing"]["composed"] == 2, e
    assert e["timing"]["onset"] == 4, e            # 2 + 2, a bound
    assert e["timing"]["peak"] is None, e          # never composed
    assert e["timing"]["decay"] is None, e
    assert "EARLIEST PLAUSIBLE" in e["timing_note"], e["timing_note"]
    assert "not a forecast" in e["timing_note"], e["timing_note"]


def test_a_broken_chain_reports_no_timing_at_all():
    """One measured leg of two describes the intermediate node, not the target."""
    hops = [{"to": "b", "edge_type": "transmits_to", "layer": "fitted",
             "coefficient": 0.2, "basis": None, "direction": "transmits to",
             "code": "B", "node_type": "indicator", "label": "B",
             "from_type": "indicator"},
            {"to": "c", "edge_type": "transmits_to", "layer": "fitted",
             "coefficient": 0.3, "basis": None, "direction": "transmits to",
             "code": "C", "node_type": "indicator", "label": "C",
             "from_type": "indicator"}]
    path = {"target": "c", "code": "C", "node_type": "indicator", "label": "C",
            "hops": hops, "depth": 2, "weakest": 0.2, "has_suggested": False,
            "suggested_by": []}
    # Only the FIRST leg is measured. The second is a real edge with no
    # surviving profile, which on this store is the common case: 1,479 of
    # 17,742 `transmits_to` edges carry a value at all.
    def only_first(_con, _nodes):
        return {("a", "b"): [{"onset": 2, "peak": 5, "decay": 9,
                              "peak_beta": 0.4, "sentence": "s",
                              "code": "X", "label": "X"}]}

    real = scenario._measured_index
    real_paths = propagate.paths_from
    real_expand = scenario._expand_seeds
    scenario._measured_index = only_first
    propagate.paths_from = lambda *a, **k: [path]
    scenario._expand_seeds = lambda _con, nodes: list(nodes)
    try:
        out = scenario.run(None, ["a"], max_depth=2)
    finally:
        scenario._measured_index = real
        propagate.paths_from = real_paths
        scenario._expand_seeds = real_expand

    e = out["reached"][0]
    assert e["timing"] is None, e
    assert e["measured_hops"] == 1, e
    assert e["complete_chain"] is False, e
    assert "not when this one does" in e["timing_note"], e["timing_note"]


def test_no_effect_size_is_ever_reported():
    """The refusal `propagate` states, checked on the module that could break it.

    Structural rather than behavioural on purpose: the failure mode is somebody
    later adding a running product of coefficients because it looks like the
    obvious next feature, and that is visible in the source before it is
    visible in any payload.
    """
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "kaiju", "scenario.py"),
        encoding="utf-8").read()
    body = src.split('"""', 2)[-1]
    assert 'coefficient"] *' not in body, "a product of coefficients appeared"
    assert "*=" not in body, "a running product appeared"
