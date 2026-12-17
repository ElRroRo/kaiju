"""A declared theme has to reach the ranking, or declaring one is decoration.

`theme` is one of the design's eight node types and the graph holds none of
them. That is **correct**: a design decision makes the interest profile the owner's
to declare, and absent a profile reach is uniform and the ranking is purely
evidential - right on day one rather than degraded. Zero themes means nobody
has declared one, not that the feature is missing.

But "the mechanism is there, it is just unused" is exactly the claim that is
worth checking rather than asserting, because nothing else in the system would
notice if the theme path had quietly rotted. So this declares one against a
temporary config and follows it all the way to a reach weight.

A design decision's other half is checked here too: **reach can raise and never
suppress.** A series matching no theme must keep whatever weight it had, or
declaring an interest would silently bury everything else - which is the exact
failure the serendipity reserve exists to prevent.

    python -m pytest tests/test_theme.py -q
"""

import json
import os
import shutil
import sys
import tempfile

ROOT = tempfile.mkdtemp(prefix="kaiju-theme-test-")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests import _tmproot                                       # noqa: E402

_tmproot.use(ROOT)

from kaiju import ontology, profile  # noqa: E402

CONFIG = os.path.join(ROOT, "kaiju.local.json")


def _declare(themes):
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump({"profile": {"themes": themes}}, fh)
    profile.LOCAL_CONFIG = CONFIG


def _graph():
    _tmproot.use(ROOT)
    con = ontology.connect()
    node = ontology.upsert_node(con, "theme", "semiconductors",
                                "Semiconductors")
    ontology.link_series(con, 101, node, "measures")
    ontology.link_series(con, 102, node, "located_in")
    con.close()
    return node


def test_a_declared_theme_reaches_the_ranking():
    _graph()
    _declare(["semiconductors"])
    reach = profile.reach_map([{"series_id": 101}, {"series_id": 102},
                               {"series_id": 999}])
    assert reach, "a declared theme produced no reach at all"
    assert reach.get(101), "the series MEASURING the theme got no weight"
    assert reach[101] > reach.get(102, 0), (
        "measuring a theme should outweigh merely being located in it")


def test_reach_raises_and_never_suppresses():
    """A design decision. A series matching nothing must not be pushed down."""
    _graph()
    _declare(["semiconductors"])
    reach = profile.reach_map([{"series_id": 101}, {"series_id": 999}])
    unmatched = reach.get(999)
    assert unmatched is None or unmatched >= 0, (
        "an unmatched series was given a negative or suppressing weight")
    if unmatched is not None:
        assert unmatched <= reach[101]


def test_no_profile_means_uniform_reach():
    """Zero themes is the correct state, not a broken one."""
    _graph()
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump({}, fh)
    profile.LOCAL_CONFIG = CONFIG
    reach = profile.reach_map([{"series_id": 101}, {"series_id": 999}])
    assert not reach or all(v == list(reach.values())[0]
                            for v in reach.values()), (
        "with no profile declared, reach must be uniform")


def _run():
    ok = True
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_"):
            continue
        try:
            fn()
            print("PASS %s" % name)
        except AssertionError as e:
            ok = False
            print("FAIL %s: %s" % (name, e))
    return ok


if __name__ == "__main__":
    try:
        good = _run()
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    sys.exit(0 if good else 1)
